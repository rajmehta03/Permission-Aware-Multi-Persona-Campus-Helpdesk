"""
Campus Knowledge Graph Retriever (live Neo4j)

Answer evidence for relationships is read from the live Neo4j graph with fixed,
parameterised Cypher in READ transactions. Nothing from the user's text is ever
concatenated into a query: identifiers travel as parameters, and the only value placed
in the query text is the traversal depth, an int clamped to 1..GRAPH_MAX_HOPS.
Every query ends in LIMIT $limit.

There is NO in-memory or MySQL substitute for graph evidence. If Neo4j is unreachable,
GraphUnavailable is raised and the caller omits graph evidence (and says so).

Protected queries (a student's network, a faculty member's courses, a parent's linked
children) take an AuthorizedScope from the policy engine and only read the subject that
scope names. Public curriculum queries (prerequisites, course context, department
overview) need no scope.
"""
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from backend.core.config import settings
from backend.core.logging import logger
from backend.database.connection import get_neo4j_driver
from backend.security.scope import AuthorizedScope


class GraphUnavailable(RuntimeError):
    """Neo4j could not be queried. Graph evidence must be omitted, not substituted."""


class GraphResult(BaseModel):
    """Rows from one named Cypher query plus the relationship paths that support them."""
    query_name: str
    rows: List[Dict[str, Any]] = Field(default_factory=list)
    paths: List[str] = Field(default_factory=list)
    node_ids: List[str] = Field(default_factory=list)
    hops: int = 1
    source: str = "neo4j"
    retrieved_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds"))


def _hops(h: Optional[int]) -> int:
    return max(1, min(int(h or settings.GRAPH_MAX_HOPS), settings.GRAPH_MAX_HOPS))


# Fixed query catalogue. {hops} is the only template slot and is always an int.
CYPHER: Dict[str, str] = {
    "student_network": """
        MATCH (s:Student {student_id: $sid})
        OPTIONAL MATCH (s)-[:BELONGS_TO]->(d:Department)
        OPTIONAL MATCH (s)-[e:ENROLLED_IN]->(c:Course)
        OPTIONAL MATCH (f:Faculty)-[t:TEACHES]->(c) WHERE t.section = e.section
        WITH s, d, c, e, collect(f)[0] AS f
        RETURN s.student_id AS student_id, s.name AS name, s.semester AS semester,
               s.degree_program AS degree_program, d.department_id AS department_id, d.name AS department,
               c.course_id AS course_id, c.course_code AS course_code, c.title AS title, c.credits AS credits,
               e.section AS section, f.faculty_id AS faculty_id, f.name AS faculty_name, f.cabin AS cabin
        ORDER BY course_id LIMIT $limit""",
    "course_prerequisites": """
        MATCH (c:Course) WHERE c.course_id = $cid OR c.course_code = $cid
        MATCH p = (c)-[:HAS_PREREQUISITE*1..{hops}]->(pre:Course)
        RETURN pre.course_id AS course_id, pre.course_code AS course_code, pre.title AS title,
               pre.credits AS credits, length(p) AS depth, [n IN nodes(p) | n.course_code] AS chain
        ORDER BY depth, course_code LIMIT $limit""",
    "prerequisite_instructors": """
        MATCH (c:Course) WHERE c.course_id = $cid OR c.course_code = $cid
        MATCH p = (c)-[:HAS_PREREQUISITE*1..{hops}]->(pre:Course)<-[t:TEACHES]-(f:Faculty)
        RETURN pre.course_code AS course_code, pre.title AS title, f.faculty_id AS faculty_id,
               f.name AS faculty_name, t.section AS section, length(p) - 1 AS depth
        ORDER BY depth, course_code, faculty_id LIMIT $limit""",
    "course_context": """
        MATCH (c:Course) WHERE c.course_id = $cid OR c.course_code = $cid
        OPTIONAL MATCH (c)-[:OFFERED_BY]->(d:Department)
        OPTIONAL MATCH (f:Faculty)-[t:TEACHES]->(c)
        WITH c, d, collect(DISTINCT {faculty_id: f.faculty_id, name: f.name, section: t.section}) AS instructors
        OPTIONAL MATCH (df:Faculty)-[:BELONGS_TO]->(d)
        RETURN c.course_id AS course_id, c.course_code AS course_code, c.title AS title, c.credits AS credits,
               c.semester AS semester, d.department_id AS department_id, d.name AS department,
               d.building AS building, instructors, count(DISTINCT df) AS department_faculty
        LIMIT $limit""",
    "faculty_courses": """
        MATCH (f:Faculty {faculty_id: $fid})-[t:TEACHES]->(c:Course)
        OPTIONAL MATCH (c)-[:OFFERED_BY]->(d:Department)
        OPTIONAL MATCH (s:Student)-[e:ENROLLED_IN]->(c) WHERE e.section = t.section
        RETURN f.faculty_id AS faculty_id, f.name AS faculty_name, c.course_id AS course_id,
               c.course_code AS course_code, c.title AS title, c.credits AS credits, t.section AS section,
               d.name AS department, count(DISTINCT s) AS enrolled_students
        ORDER BY course_id LIMIT $limit""",
    "linked_children": """
        MATCH (p:Parent {parent_id: $pid})-[r:PARENT_OF]->(s:Student)
        WHERE coalesce(r.status, 'ACTIVE') = 'ACTIVE'
        OPTIONAL MATCH (s)-[:BELONGS_TO]->(d:Department)
        RETURN s.student_id AS student_id, s.name AS name, s.semester AS semester, d.name AS department
        ORDER BY student_id LIMIT $limit""",
    "department_overview": """
        MATCH (d:Department {department_id: $did})
        OPTIONAL MATCH (c:Course)-[:OFFERED_BY]->(d)
        WITH d, collect(DISTINCT c.course_code) AS courses
        OPTIONAL MATCH (f:Faculty)-[:BELONGS_TO]->(d)
        WITH d, courses, count(DISTINCT f) AS faculty
        OPTIONAL MATCH (s:Student)-[:BELONGS_TO]->(d)
        RETURN d.department_id AS department_id, d.name AS name, d.building AS building,
               courses, faculty, count(DISTINCT s) AS students
        LIMIT $limit""",
}


class CampusGraphRetriever:
    """Live-Neo4j graph retrieval and ReBAC edge checks."""

    # ------------------------------------------------------------------ core
    @classmethod
    def get_driver(cls):
        return get_neo4j_driver()

    @classmethod
    def run(cls, name: str, hops: Optional[int] = None, **params) -> List[Dict[str, Any]]:
        """Runs a catalogue query in a READ transaction. Raises GraphUnavailable."""
        if name not in CYPHER:
            raise ValueError(f"Unknown graph query '{name}'")
        driver = get_neo4j_driver()
        if driver is None:
            raise GraphUnavailable("Neo4j is not reachable")
        query = CYPHER[name].replace("{hops}", str(_hops(hops)))
        params.setdefault("limit", int(settings.GRAPH_QUERY_LIMIT))
        try:
            with driver.session() as s:
                return s.execute_read(lambda tx: [r.data() for r in tx.run(query, **params)])
        except Exception as e:
            logger.warning(f"Graph query {name} failed: {type(e).__name__}")
            raise GraphUnavailable(f"Neo4j query {name} failed") from e

    # ------------------------------------------------------------------ ReBAC edge checks
    @classmethod
    def verify_parent_of(cls, parent_id: str, student_id: str) -> bool:
        from backend.security.graph_rebac import graph_parent_of
        return graph_parent_of(parent_id, student_id) is True

    @classmethod
    def verify_faculty_teaches(cls, faculty_id: str, course_code_or_id: str) -> bool:
        from backend.security.graph_rebac import graph_teaches
        return graph_teaches(faculty_id, course_code_or_id) is True

    # ------------------------------------------------------------------ scoped (protected) evidence
    @classmethod
    def student_network(cls, scope: AuthorizedScope) -> GraphResult:
        """Student -> ENROLLED_IN -> Course <- TEACHES - Faculty, and Student -> BELONGS_TO -> Department."""
        sid = scope.require("student_id")
        rows = cls.run("student_network", sid=sid)
        res = GraphResult(query_name="student_network", rows=rows, hops=2, node_ids=[sid])
        for r in rows:
            if r.get("department_id") and f"(Student {sid})-[:BELONGS_TO]->(Department {r['department_id']})" not in res.paths:
                res.paths.append(f"(Student {sid})-[:BELONGS_TO]->(Department {r['department_id']})")
            if r.get("course_id"):
                p = f"(Student {sid})-[:ENROLLED_IN {{section:{r['section']}}}]->(Course {r['course_code']})"
                if r.get("faculty_id"):
                    p += f"<-[:TEACHES]-(Faculty {r['faculty_id']})"
                    res.node_ids.append(r["faculty_id"])
                res.paths.append(p)
                res.node_ids.append(r["course_id"])
        return res

    @classmethod
    def faculty_courses(cls, scope: AuthorizedScope) -> GraphResult:
        fid = scope.require("faculty_id")
        rows = cls.run("faculty_courses", fid=fid)
        return GraphResult(query_name="faculty_courses", rows=rows, hops=2,
                           node_ids=[fid] + [r["course_id"] for r in rows],
                           paths=[f"(Faculty {fid})-[:TEACHES {{section:{r['section']}}}]->(Course {r['course_code']})"
                                  f"<-[:ENROLLED_IN]-({r['enrolled_students']} Students)" for r in rows])

    @classmethod
    def linked_children(cls, scope: AuthorizedScope, parent_id: str) -> GraphResult:
        """Only the child named by the scope is returned, even if the parent has several."""
        sid = scope.require("student_id")
        rows = [r for r in cls.run("linked_children", pid=parent_id) if r["student_id"] == sid]
        return GraphResult(query_name="linked_children", rows=rows, node_ids=[parent_id, sid],
                           paths=[f"(Parent {parent_id})-[:PARENT_OF]->(Student {sid})"] if rows else [])

    # ------------------------------------------------------------------ public curriculum evidence
    @classmethod
    def course_prerequisites(cls, course: str, hops: Optional[int] = None) -> GraphResult:
        rows = cls.run("course_prerequisites", hops=hops, cid=course)
        return GraphResult(query_name="course_prerequisites", rows=rows, hops=_hops(hops),
                           node_ids=[r["course_id"] for r in rows],
                           paths=["-[:HAS_PREREQUISITE]->".join(f"(Course {c})" for c in r["chain"]) for r in rows])

    @classmethod
    def prerequisite_instructors(cls, course: str, hops: Optional[int] = None) -> GraphResult:
        rows = cls.run("prerequisite_instructors", hops=hops, cid=course)
        return GraphResult(query_name="prerequisite_instructors", rows=rows, hops=_hops(hops) + 1,
                           node_ids=[r["faculty_id"] for r in rows],
                           paths=[f"(Course {course})-[:HAS_PREREQUISITE*{r['depth']}]->(Course {r['course_code']})"
                                  f"<-[:TEACHES]-(Faculty {r['faculty_id']})" for r in rows])

    @classmethod
    def course_context(cls, course: str) -> GraphResult:
        rows = cls.run("course_context", cid=course)
        paths = []
        for r in rows:
            if r.get("department_id"):
                paths.append(f"(Course {r['course_code']})-[:OFFERED_BY]->(Department {r['department_id']})"
                             f"<-[:BELONGS_TO]-({r['department_faculty']} Faculty)")
            for i in r.get("instructors") or []:
                if i.get("faculty_id"):
                    paths.append(f"(Faculty {i['faculty_id']})-[:TEACHES]->(Course {r['course_code']})")
        return GraphResult(query_name="course_context", rows=rows, hops=2, paths=paths,
                           node_ids=[r["course_id"] for r in rows])

    @classmethod
    def department_overview(cls, department_id: str) -> GraphResult:
        rows = cls.run("department_overview", did=department_id)
        return GraphResult(query_name="department_overview", rows=rows, hops=1, node_ids=[department_id],
                           paths=[f"(Course)-[:OFFERED_BY]->(Department {department_id})<-[:BELONGS_TO]-(Faculty|Student)"])

    # ------------------------------------------------------------------ dict-shaped helpers (used by tests / UI)
    @classmethod
    def get_student_academic_network(cls, student_id: str) -> Dict[str, Any]:
        """Internal helper: callers must already hold an authorisation for student_id."""
        rows = cls.run("student_network", sid=student_id)
        if not rows:
            return {"error": "Student not found in knowledge graph"}
        first = rows[0]
        return {
            "student_id": student_id, "name": first.get("name"), "semester": first.get("semester"),
            "degree_program": first.get("degree_program"), "department": first.get("department"),
            "enrolled_courses": [
                {"course_id": r["course_id"], "course_code": r["course_code"], "title": r["title"],
                 "credits": r["credits"], "section": r["section"],
                 "instructor": ({"faculty_id": r["faculty_id"], "name": r["faculty_name"], "cabin": r["cabin"]}
                                if r.get("faculty_id") else None)}
                for r in rows if r.get("course_id")
            ],
        }

    @classmethod
    def get_course_prerequisites(cls, course_code_or_id: str) -> List[Dict[str, Any]]:
        return cls.course_prerequisites(course_code_or_id).rows

    @classmethod
    def get_faculty_curriculum_topology(cls, faculty_id: str) -> List[Dict[str, Any]]:
        """Internal helper: callers must already hold an authorisation for faculty_id."""
        return cls.run("faculty_courses", fid=faculty_id)
