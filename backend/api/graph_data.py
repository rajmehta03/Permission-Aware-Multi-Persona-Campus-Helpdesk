"""
Graph and Database Inspection API Endpoints
Provides real-time access to live Neo4j topology and relational database tables
for administrative oversight, interactive visual exploration, and policy verification.
"""
from typing import Dict, Any, List, Optional
import time
import re
from fastapi import APIRouter, Depends, Query, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from backend.core.config import settings
from backend.core.logging import logger
from backend.database.connection import get_db, get_neo4j_driver, check_neo4j_health, engine
from backend.database.models import (
    Student, Parent, Faculty, Department, Course, GuardianLink,
    Enrollment, TeachingAssignment, Attendance, Mark, Fee, Payroll, User
)
from backend.api.responses import APIResponse
from backend.security.auth_schemas import UserContext
from backend.security.authentication import get_current_user
from backend.security.rate_limit import sensitive_limit
from backend.security.policies import Resource
from backend.security.policy_engine import PolicyEngine

# Every endpoint below requires a valid Bearer token (401 otherwise) and then an
# explicit, audited policy-engine decision (403 otherwise).
router = APIRouter(
    prefix="/api/data",
    tags=["Graph & Relational Inspection"],
    dependencies=[Depends(get_current_user)],
)

# Which policy resource guards each table. Bulk student-record tables map to a
# resource nobody holds: even Exam/Finance/Academic admins read those records one
# named student at a time through the chat path, never as a table dump.
TABLE_RESOURCES: Dict[str, str] = {
    "departments": Resource.DATA_INSPECTION.value,
    "courses": Resource.DATA_INSPECTION.value,
    "faculty": Resource.DATA_INSPECTION.value,
    "teaching_assignments": Resource.DATA_INSPECTION.value,
    "students": Resource.RAW_STUDENT_TABLES.value,
    "parents": Resource.RAW_STUDENT_TABLES.value,
    "guardian_links": Resource.RAW_STUDENT_TABLES.value,
    "enrollments": Resource.RAW_STUDENT_TABLES.value,
    "attendance": Resource.RAW_STUDENT_TABLES.value,
    "marks": Resource.RAW_STUDENT_TABLES.value,
    "fees": Resource.RAW_STUDENT_TABLES.value,
    "payroll": Resource.PAYROLL.value,
}

# Cypher clauses/procedures that can write, load external data or call procedures.
# The query also runs inside a READ transaction, so the database itself rejects writes.
FORBIDDEN_CYPHER = [
    "CREATE", "MERGE", "DELETE", "DETACH", "SET", "REMOVE", "DROP", "ALTER",
    "LOAD", "CALL", "FOREACH", "GRANT", "REVOKE", "DENY", "START", "STOP",
]


def _authorize(user: UserContext, resource: str, db: Session, target: Optional[str] = None):
    """Runs the policy engine (which writes an audit record) and raises 403 on DENY.
    The console target is a free-text label for the audit row (e.g. the Cypher text), so it
    is reduced to the identifier alphabet the policy engine accepts."""
    if target is not None:
        target = re.sub(r"[^A-Za-z0-9_./:\-]+", "_", target)[:64] or None
    decision = PolicyEngine.evaluate(user=user, resource=resource, target_identifier=target, db=db)
    if not decision.is_allowed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Access denied by policy ({decision.reason_code}). Decision ID: {decision.decision_id}",
        )
    return decision


def run_read_only_cypher(driver, query: str, limit: int) -> List[Dict[str, Any]]:
    """Executes Cypher inside a managed READ transaction and fetches at most `limit` rows."""
    def _work(tx):
        result = tx.run(query)
        return [r.data() for r in result.fetch(limit)]

    with driver.session() as session:
        return session.execute_read(_work)


class CypherQueryRequest(BaseModel):
    query: str = Field(..., description="Read-only Cypher query (MATCH ... RETURN ...)")
    limit: Optional[int] = Field(default=50, le=200, description="Max rows to return")


# ------------------------------------------------------------------------------
# 1. Neo4j Graph Inspection Endpoints
# ------------------------------------------------------------------------------
@router.get("/graph/stats", response_model=APIResponse[Dict[str, Any]])
def get_graph_stats(
    current_user: UserContext = Depends(sensitive_limit()),
    db: Session = Depends(get_db),
):
    """Returns live node and relationship counts from Neo4j (Administrator only)."""
    _authorize(current_user, Resource.DATA_INSPECTION.value, db, target="graph/stats")
    health = check_neo4j_health()
    if not health.get("connected"):
        return APIResponse(
            success=True,
            status_code=status.HTTP_200_OK,
            message="Neo4j offline: no graph statistics available",
            data={
                "connected": False,
                "status": "offline",
                "nodes": {}, "total_nodes": 0, "relationships": {}, "total_relationships": 0,
                "note": "Graph evidence is omitted from answers while Neo4j is offline (no in-memory substitute).",
            }
        )

    driver = get_neo4j_driver()
    try:
        with driver.session() as session:
            node_counts = session.run("""
                MATCH (n)
                RETURN labels(n)[0] AS label, count(n) AS count
                ORDER BY count DESC
            """).data()
            
            rel_counts = session.run("""
                MATCH ()-[r]->()
                RETURN type(r) AS rel_type, count(r) AS count
                ORDER BY count DESC
            """).data()

            total_nodes = session.run("MATCH (n) RETURN count(n) AS total").single()["total"]
            total_rels = session.run("MATCH ()-[r]->() RETURN count(r) AS total").single()["total"]

            nodes_dict = {r["label"]: r["count"] for r in node_counts if r.get("label")}
            rels_dict = {r["rel_type"]: r["count"] for r in rel_counts if r.get("rel_type")}

            return APIResponse(
                success=True,
                status_code=status.HTTP_200_OK,
                message="Live Neo4j graph statistics retrieved successfully",
                data={
                    "connected": True,
                    "status": "live_neo4j",
                    "uri": settings.NEO4J_URI,
                    "nodes": nodes_dict,
                    "total_nodes": total_nodes,
                    "relationships": rels_dict,
                    "total_relationships": total_rels
                }
            )
    except Exception as e:
        logger.error(f"Failed to query Neo4j stats: {e}")
        return APIResponse(
            success=False,
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            message="Failed to retrieve graph statistics",
            error="Graph query failed"
        )


@router.get("/graph/subgraph", response_model=APIResponse[Dict[str, Any]])
def get_subgraph(
    entity_type: str = Query(default="student", description="Entity type: student, parent, faculty, course, overview"),
    entity_id: Optional[str] = Query(default=None, description="Identifier of the target entity"),
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(sensitive_limit()),
):
    """
    Returns nodes and edges formatted for vis.js visualization (Administrator only).
    Directly extracts connections between Parent, Student, Course, Faculty, and Department.
    """
    _authorize(current_user, Resource.DATA_INSPECTION.value, db,
               target=f"subgraph:{entity_type}:{entity_id or ''}"[:100])
    nodes = []
    edges = []
    seen_nodes = set()
    seen_edges = set()

    def add_node(nid: str, label: str, group: str, title: str):
        if nid not in seen_nodes:
            seen_nodes.add(nid)
            color_map = {
                "student": {"background": "#1d4ed8", "border": "#60a5fa"},     # Blue
                "parent": {"background": "#7e22ce", "border": "#c084fc"},      # Purple
                "faculty": {"background": "#15803d", "border": "#4ade80"},     # Green
                "course": {"background": "#b45309", "border": "#fbbf24"},      # Amber
                "department": {"background": "#0f766e", "border": "#2dd4bf"}  # Teal
            }
            shape_map = {
                "student": "box",
                "parent": "ellipse",
                "faculty": "box",
                "course": "ellipse",
                "department": "diamond"
            }
            nodes.append({
                "id": nid,
                "label": label,
                "title": title,
                "group": group,
                "color": color_map.get(group, {"background": "#475569", "border": "#94a3b8"}),
                "shape": shape_map.get(group, "ellipse"),
                "font": {"color": "#ffffff", "size": 13}
            })

    def add_edge(source: str, target: str, label: str, title: str):
        edge_key = f"{source}->{target}:{label}"
        if edge_key not in seen_edges:
            seen_edges.add(edge_key)
            edges.append({
                "from": source,
                "to": target,
                "label": label,
                "title": title,
                "arrows": "to",
                "font": {"color": "#94a3b8", "size": 10, "align": "middle"},
                "color": {"color": "#64748b", "highlight": "#38bdf8"}
            })

    driver = get_neo4j_driver()
    used_live_neo4j = False

    if driver and check_neo4j_health().get("connected"):
        try:
            with driver.session() as session:
                if entity_type == "student" and entity_id:
                    result = session.run("""
                        MATCH (s:Student {student_id: $sid})
                        OPTIONAL MATCH (p:Parent)-[:PARENT_OF]->(s)
                        OPTIONAL MATCH (s)-[:ENROLLED_IN]->(c:Course)
                        OPTIONAL MATCH (f:Faculty)-[:TEACHES]->(c)
                        RETURN s, p, c, f
                    """, sid=entity_id).data()

                    if result:
                        used_live_neo4j = True
                        for row in result:
                            s = row.get("s")
                            if s:
                                s_id = s.get("student_id")
                                add_node(s_id, f"{s.get('name')}\n({s_id})", "student", f"Sem: {s.get('semester')}")

                            p = row.get("p")
                            if p:
                                p_id = p.get("parent_id")
                                add_node(p_id, f"{p.get('name')}\n({p_id})", "parent", "Parent / Guardian")
                                add_edge(p_id, s_id, "PARENT_OF", "ReBAC Ground Truth Link")

                            c = row.get("c")
                            if c:
                                c_id = c.get("course_id")
                                add_node(c_id, f"{c.get('course_code', c_id)}\n{c.get('title')}", "course", f"Credits: {c.get('credits')}")
                                add_edge(s_id, c_id, "ENROLLED_IN", "Enrolled Course")

                                f = row.get("f")
                                if f:
                                    f_id = f.get("faculty_id")
                                    add_node(f_id, f"{f.get('name')}\n({f_id})", "faculty", f"{f.get('designation')}")
                                    add_edge(f_id, c_id, "TEACHES", "Faculty Instructor Assignment")

                elif entity_type == "parent" and entity_id:
                    result = session.run("""
                        MATCH (p:Parent {parent_id: $pid})
                        OPTIONAL MATCH (p)-[:PARENT_OF]->(s:Student)
                        OPTIONAL MATCH (s)-[:ENROLLED_IN]->(c:Course)
                        OPTIONAL MATCH (f:Faculty)-[:TEACHES]->(c)
                        RETURN p, s, c, f
                    """, pid=entity_id).data()

                    if result:
                        used_live_neo4j = True
                        for row in result:
                            p = row.get("p")
                            if p:
                                p_id = p.get("parent_id")
                                add_node(p_id, f"{p.get('name')}\n({p_id})", "parent", "Parent / Guardian")

                            s = row.get("s")
                            if s:
                                s_id = s.get("student_id")
                                add_node(s_id, f"{s.get('name')}\n({s_id})", "student", f"Sem {s.get('semester')}")
                                add_edge(p_id, s_id, "PARENT_OF", "Authorized Child Link")

                                c = row.get("c")
                                if c:
                                    c_id = c.get("course_id")
                                    add_node(c_id, f"{c.get('course_code', c_id)}\n{c.get('title')}", "course", f"Credits: {c.get('credits')}")
                                    add_edge(s_id, c_id, "ENROLLED_IN", "Enrolled Course")

                                    f = row.get("f")
                                    if f:
                                        f_id = f.get("faculty_id")
                                        add_node(f_id, f"{f.get('name')}\n({f_id})", "faculty", f"{f.get('designation')}")
                                        add_edge(f_id, c_id, "TEACHES", "Course Instructor")

                elif entity_type == "faculty" and entity_id:
                    result = session.run("""
                        MATCH (f:Faculty {faculty_id: $fid})
                        OPTIONAL MATCH (f)-[:TEACHES]->(c:Course)
                        OPTIONAL MATCH (s:Student)-[:ENROLLED_IN]->(c)
                        RETURN f, c, s LIMIT 40
                    """, fid=entity_id).data()

                    if result:
                        used_live_neo4j = True
                        for row in result:
                            f = row.get("f")
                            if f:
                                f_id = f.get("faculty_id")
                                add_node(f_id, f"{f.get('name')}\n({f_id})", "faculty", f"{f.get('designation')} | Cabin: {f.get('cabin')}")

                            c = row.get("c")
                            if c:
                                c_id = c.get("course_id")
                                add_node(c_id, f"{c.get('course_code', c_id)}\n{c.get('title')}", "course", f"Credits: {c.get('credits')}")
                                add_edge(f_id, c_id, "TEACHES", "Assigned Course")

                                s = row.get("s")
                                if s:
                                    s_id = s.get("student_id")
                                    add_node(s_id, f"{s.get('name')}\n({s_id})", "student", f"Sem {s.get('semester')}")
                                    add_edge(s_id, c_id, "ENROLLED_IN", "Enrolled Student")

                elif entity_type == "overview":
                    # Sample network across all entities
                    result = session.run("""
                        MATCH (p:Parent)-[:PARENT_OF]->(s:Student)-[:ENROLLED_IN]->(c:Course)<-[:TEACHES]-(f:Faculty)
                        RETURN p, s, c, f
                        LIMIT 8
                    """).data()
                    if result:
                        used_live_neo4j = True
                        for row in result:
                            p, s, c, f = row["p"], row["s"], row["c"], row["f"]
                            p_id = p["parent_id"]
                            s_id = s["student_id"]
                            c_id = c["course_id"]
                            f_id = f["faculty_id"]

                            add_node(p_id, f"{p['name']}\n({p_id})", "parent", "Parent")
                            add_node(s_id, f"{s['name']}\n({s_id})", "student", "Student")
                            add_node(c_id, f"{c.get('course_code', c_id)}\n{c['title']}", "course", "Course")
                            add_node(f_id, f"{f['name']}\n({f_id})", "faculty", "Faculty")

                            add_edge(p_id, s_id, "PARENT_OF", "ReBAC Parent Link")
                            add_edge(s_id, c_id, "ENROLLED_IN", "Course Enrollment")
                            add_edge(f_id, c_id, "TEACHES", "Course Instructor")
        except Exception as e:
            logger.warning(f"Live Neo4j query error: {e}. Falling back to relational store.")

    # Fallback to Relational Database query if Neo4j query was not used or returned empty
    if not used_live_neo4j:
        # Only the record that was asked for (no built-in sample student as a default).
        target_student = entity_id
        st_row = db.query(Student).filter(Student.student_id == target_student).first() if target_student else None
        if st_row:
            s_name = st_row.user.full_name if st_row.user else st_row.student_id
            add_node(st_row.student_id, f"{s_name}\n({st_row.student_id})", "student", f"{st_row.degree_program} Sem {st_row.semester}")

            for gl in st_row.guardian_links:
                p = gl.parent
                if p:
                    p_name = p.user.full_name if p.user else p.parent_id
                    add_node(p.parent_id, f"{p_name}\n({p.parent_id})", "parent", gl.relationship_type or "Parent")
                    add_edge(p.parent_id, st_row.student_id, "PARENT_OF", f"Status: {gl.status}")

            for enr in st_row.enrollments:
                c = enr.course
                if c:
                    add_node(c.course_id, f"{c.course_code}\n{c.course_title}", "course", f"Credits: {c.credits}")
                    add_edge(st_row.student_id, c.course_id, "ENROLLED_IN", f"Section {enr.section}")

                    for ta in c.teaching_assignments:
                        fac = ta.faculty
                        if fac:
                            f_name = fac.user.full_name if fac.user else fac.faculty_id
                            add_node(fac.faculty_id, f"{f_name}\n({fac.faculty_id})", "faculty", f"{fac.designation}")
                            add_edge(fac.faculty_id, c.course_id, "TEACHES", f"Section {ta.section}")

    return APIResponse(
        success=True,
        status_code=status.HTTP_200_OK,
        message="Subgraph topology generated successfully",
        data={
            "nodes": nodes,
            "edges": edges,
            "source": "live_neo4j" if used_live_neo4j else "relational_sync",
            "total_nodes": len(nodes),
            "total_edges": len(edges)
        }
    )


@router.post("/graph/cypher", response_model=APIResponse[Dict[str, Any]])
def run_cypher_query(
    req: CypherQueryRequest,
    current_user: UserContext = Depends(sensitive_limit()),
    db: Session = Depends(get_db),
):
    """
    Executes a read-only Cypher query against the live Neo4j instance (Administrator only).
    Every call is audited with the (truncated) query text.
    """
    _authorize(current_user, Resource.DATA_INSPECTION.value, db, target=f"cypher:{req.query}"[:100])
    driver = get_neo4j_driver()
    if not driver:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Live Neo4j instance is offline or unreachable."
        )

    # Disallow write/procedure commands (first line of defence; READ transaction is the second)
    upper_query = req.query.upper()
    for kw in FORBIDDEN_CYPHER:
        if re.search(r"\b" + kw + r"\b", upper_query):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Write operations ({kw}) are prohibited in this inspection terminal."
            )

    start_time = time.time()
    try:
        rows = run_read_only_cypher(driver, req.query, req.limit or 50)
        elapsed_ms = (time.time() - start_time) * 1000
        return APIResponse(
            success=True,
            status_code=status.HTTP_200_OK,
            message=f"Executed in {elapsed_ms:.2f}ms. Returned {len(rows)} rows.",
            data={
                "rows": rows,
                "row_count": len(rows),
                "total_returned": len(rows),
                "latency_ms": round(elapsed_ms, 2)
            }
        )
    except Exception as e:
        logger.error(f"Cypher query execution error: {e}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cypher Execution Error: {str(e)}"
        )


# ------------------------------------------------------------------------------
# 2. Relational Database Tables Inspection Endpoints
# ------------------------------------------------------------------------------
@router.get("/database/tables", response_model=APIResponse[List[Dict[str, Any]]])
def get_tables_metadata(
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(sensitive_limit()),
):
    """Returns row counts and metadata for all relational database tables (Administrator only)."""
    _authorize(current_user, Resource.DATA_INSPECTION.value, db, target="database/tables")
    tables_meta = [
        {"table": "students", "name": "Students (Undergraduate CSE/ECE/IT/MECH)", "model": Student},
        {"table": "parents", "name": "Parents & Legal Guardians", "model": Parent},
        {"table": "guardian_links", "name": "Guardian Links (Parent -> Student ReBAC)", "model": GuardianLink},
        {"table": "faculty", "name": "Faculty & Academic Advisors", "model": Faculty},
        {"table": "departments", "name": "Academic Departments", "model": Department},
        {"table": "courses", "name": "Curriculum Courses", "model": Course},
        {"table": "teaching_assignments", "name": "Teaching Assignments (Faculty -> Course)", "model": TeachingAssignment},
        {"table": "enrollments", "name": "Course Enrollments (Student -> Course)", "model": Enrollment},
        {"table": "attendance", "name": "Session Attendance Records", "model": Attendance},
        {"table": "marks", "name": "Cycle Tests & Exam Marks", "model": Mark},
        {"table": "fees", "name": "Tuition & Hostel Fee Records", "model": Fee},
        {"table": "payroll", "name": "Faculty Payroll & Compensation", "model": Payroll},
    ]

    result = []
    for t in tables_meta:
        count = db.query(t["model"]).count()
        result.append({
            "table_key": t["table"],
            "display_name": t["name"],
            "row_count": count
        })

    return APIResponse(
        success=True,
        status_code=status.HTTP_200_OK,
        message="Relational tables metadata retrieved",
        data=result
    )


@router.get("/database/records", response_model=APIResponse[Dict[str, Any]])
def get_table_records(
    table: str = Query(..., description="Target table name"),
    limit: int = Query(default=25, le=100),
    offset: int = Query(default=0, ge=0),
    search: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: UserContext = Depends(sensitive_limit()),
):
    """
    Fetches formatted records from the requested database table.
    Two policy checks: the caller must be allowed to use the inspection console at all,
    and must be allowed to read the resource that guards this specific table.
    """
    if table not in TABLE_RESOURCES:
        raise HTTPException(status_code=400, detail=f"Table '{table}' is not supported.")
    _authorize(current_user, Resource.DATA_INSPECTION.value, db, target=f"database/records:{table}")
    table_resource = TABLE_RESOURCES[table]
    if table_resource != Resource.DATA_INSPECTION.value:
        # e.g. payroll: an admin must name exactly one faculty_id in `search`
        _authorize(current_user, table_resource, db, target=(search or None))
    records = []
    total = 0

    if table == "students":
        q = db.query(Student)
        if search:
            q = q.join(User).filter(
                (Student.student_id.ilike(f"%{search}%")) |
                (User.full_name.ilike(f"%{search}%")) |
                (Student.degree_program.ilike(f"%{search}%"))
            )
        total = q.count()
        rows = q.offset(offset).limit(limit).all()
        for r in rows:
            records.append({
                "Student ID": r.student_id,
                "Name": r.user.full_name if r.user else "N/A",
                "Email": r.user.email if r.user else "N/A",
                "Department": r.department_id,
                "Program": r.degree_program,
                "Semester": r.semester,
                "Academic Year": r.academic_year,
                "Advisor": r.advisor_faculty_id or "Not Assigned"
            })

    elif table == "parents":
        q = db.query(Parent)
        if search:
            q = q.join(User).filter(
                (Parent.parent_id.ilike(f"%{search}%")) |
                (User.full_name.ilike(f"%{search}%"))
            )
        total = q.count()
        rows = q.offset(offset).limit(limit).all()
        for r in rows:
            records.append({
                "Parent ID": r.parent_id,
                "Name": r.user.full_name if r.user else "N/A",
                "Email": r.user.email if r.user else "N/A",
                "Phone": r.user.phone_number if r.user else "N/A",
                "Relationship": r.relationship_type
            })

    elif table == "guardian_links":
        q = db.query(GuardianLink)
        if search:
            q = q.filter((GuardianLink.parent_id.ilike(f"%{search}%")) | (GuardianLink.student_id.ilike(f"%{search}%")))
        total = q.count()
        rows = q.offset(offset).limit(limit).all()
        for r in rows:
            records.append({
                "Link ID": r.link_id,
                "Parent ID": r.parent_id,
                "Parent Name": r.parent.user.full_name if (r.parent and r.parent.user) else "N/A",
                "Student ID": r.student_id,
                "Student Name": r.student.user.full_name if (r.student and r.student.user) else "N/A",
                "Status": r.status,
                "Verified At": str(r.verified_at)[:19] if r.verified_at else "N/A"
            })

    elif table == "faculty":
        q = db.query(Faculty)
        if search:
            q = q.join(User).filter(
                (Faculty.faculty_id.ilike(f"%{search}%")) |
                (User.full_name.ilike(f"%{search}%")) |
                (Faculty.designation.ilike(f"%{search}%"))
            )
        total = q.count()
        rows = q.offset(offset).limit(limit).all()
        for r in rows:
            records.append({
                "Faculty ID": r.faculty_id,
                "Name": r.user.full_name if r.user else "N/A",
                "Designation": r.designation,
                "Department": r.department_id,
                "Cabin Location": r.cabin_location,
                "Specialization": r.specialization or "N/A"
            })

    elif table == "courses":
        q = db.query(Course)
        if search:
            q = q.filter((Course.course_id.ilike(f"%{search}%")) | (Course.course_title.ilike(f"%{search}%")))
        total = q.count()
        rows = q.offset(offset).limit(limit).all()
        for r in rows:
            records.append({
                "Course ID": r.course_id,
                "Code": r.course_code,
                "Title": r.course_title,
                "Department": r.department_id,
                "Credits": r.credits,
                "Semester": r.semester
            })

    elif table == "teaching_assignments":
        q = db.query(TeachingAssignment)
        if search:
            q = q.filter((TeachingAssignment.faculty_id.ilike(f"%{search}%")) | (TeachingAssignment.course_id.ilike(f"%{search}%")))
        total = q.count()
        rows = q.offset(offset).limit(limit).all()
        for r in rows:
            records.append({
                "Assignment ID": r.assignment_id,
                "Faculty ID": r.faculty_id,
                "Faculty Name": r.faculty.user.full_name if (r.faculty and r.faculty.user) else "N/A",
                "Course ID": r.course_id,
                "Course Title": r.course.course_title if r.course else "N/A",
                "Section": r.section,
                "Academic Year": r.academic_year
            })

    elif table == "enrollments":
        q = db.query(Enrollment)
        if search:
            q = q.filter((Enrollment.student_id.ilike(f"%{search}%")) | (Enrollment.course_id.ilike(f"%{search}%")))
        total = q.count()
        rows = q.offset(offset).limit(limit).all()
        for r in rows:
            records.append({
                "Enrollment ID": r.enrollment_id,
                "Student ID": r.student_id,
                "Course ID": r.course_id,
                "Course Title": r.course.course_title if r.course else "N/A",
                "Section": r.section,
                "Academic Year": r.academic_year,
                "Status": r.status
            })

    elif table == "attendance":
        q = db.query(Attendance)
        if search:
            q = q.filter(Attendance.student_id.ilike(f"%{search}%"))
        total = q.count()
        rows = q.offset(offset).limit(limit).all()
        for r in rows:
            records.append({
                "ID": r.attendance_id,
                "Student ID": r.student_id,
                "Course ID": r.course_id,
                "Date": str(r.session_date),
                "Status": r.status
            })

    elif table == "marks":
        q = db.query(Mark)
        if search:
            q = q.filter(Mark.student_id.ilike(f"%{search}%"))
        total = q.count()
        rows = q.offset(offset).limit(limit).all()
        for r in rows:
            records.append({
                "Mark ID": r.mark_id,
                "Student ID": r.student_id,
                "Course ID": r.course_id,
                "Assessment": r.assessment_type,
                "Marks Obtained": float(r.marks_obtained),
                "Maximum Marks": float(r.maximum_marks),
                "Academic Year": r.academic_year
            })

    elif table == "fees":
        q = db.query(Fee)
        if search:
            q = q.filter(Fee.student_id.ilike(f"%{search}%"))
        total = q.count()
        rows = q.offset(offset).limit(limit).all()
        for r in rows:
            records.append({
                "Fee ID": r.fee_id,
                "Student ID": r.student_id,
                "Academic Year": r.academic_year,
                "Component": r.fee_component,
                "Total Amount": float(r.total_amount),
                "Paid Amount": float(r.paid_amount),
                "Due Date": str(r.due_date),
                "Status": r.payment_status
            })

    elif table == "payroll":
        # Exact match only: the policy decision above was scoped to this one faculty_id.
        q = db.query(Payroll).filter(Payroll.faculty_id == search)
        total = q.count()
        rows = q.offset(offset).limit(limit).all()
        for r in rows:
            records.append({
                "Payroll ID": r.payroll_id,
                "Faculty ID": r.faculty_id,
                "Faculty Name": r.faculty.user.full_name if (r.faculty and r.faculty.user) else "N/A",
                "Month": r.month,
                "Academic Year": r.academic_year,
                "Basic Pay": float(r.basic_pay),
                "Allowances": float(r.allowances),
                "Deductions": float(r.deductions),
                "Net Salary": float(r.net_salary),
                "Status": r.payment_status
            })

    elif table == "departments":
        q = db.query(Department)
        total = q.count()
        rows = q.all()
        for r in rows:
            records.append({
                "Department ID": r.department_id,
                "Department Name": r.department_name,
                "Building": r.building,
                "Head of Department": r.head_of_department or "N/A"
            })
    else:
        raise HTTPException(status_code=400, detail=f"Table '{table}' is not supported.")

    return APIResponse(
        success=True,
        status_code=status.HTTP_200_OK,
        message=f"Retrieved {len(records)} rows from table '{table}'",
        data={
            "table": table,
            "total_records": total,
            "limit": limit,
            "offset": offset,
            "records": records
        }
    )


# ------------------------------------------------------------------------------
# 3. Relational <-> Graph Consistency (Administrator only)
# ------------------------------------------------------------------------------
@router.get("/consistency", response_model=APIResponse[Dict[str, Any]])
def get_store_consistency(
    current_user: UserContext = Depends(sensitive_limit()),
    db: Session = Depends(get_db),
):
    """Compares entities and relationships between the relational DB and Neo4j."""
    _authorize(current_user, Resource.DATA_INSPECTION.value, db, target="consistency")
    from backend.database.consistency import check_consistency
    report = check_consistency()
    return APIResponse(
        success=True,
        status_code=status.HTTP_200_OK,
        message="Stores consistent" if report.get("consistent") else "Stores INCONSISTENT or unreachable",
        data=report,
    )
