"""
Context Aggregator (Hybrid GraphRAG evidence assembly)

Fuses authorised evidence from the three stores, each with one responsibility:
  * MySQL    (RELATIONAL_DB)    structured institutional records, scope-restricted SQL
  * Neo4j    (KNOWLEDGE_GRAPH)  live relationship traversal (multi-hop, bounded)
  * ChromaDB (VECTOR_DOCUMENT)  semantic search over institutional documents,
                                visibility-filtered INSIDE the query, then re-ranked

Order of operations for one request part:
  PolicyDecision (ALLOW) -> AuthorizedScope -> scoped retrieval per store ->
  evidence-scope validation -> formatted context with citation anchors.
A DENY decision returns immediately: no store is queried and nothing reaches the LLM.
"""
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.core.config import settings
from backend.core.logging import logger
from backend.security.auth_schemas import UserContext
from backend.security.policy_engine import PolicyDecision, PolicyEngine
from backend.security.policies import Resource, Persona
from backend.security.scope import AuthorizedScope, ScopeError
from backend.agents.intent_router import IntentResult
from backend.database.repository import CampusRepository
from backend.retrieval.graph_retriever import CampusGraphRetriever, GraphUnavailable, GraphResult
from backend.retrieval.vector_retriever import CampusVectorRetriever
from backend.agents.response_policies import policy_for, summarize_marks
from backend.agents import timing
import re
import time

STUDENT_RECORDS = (Resource.STUDENT_ATTENDANCE.value, Resource.STUDENT_MARKS.value, Resource.STUDENT_FEES.value,
                   Resource.STUDENT_TIMETABLE.value, Resource.STUDENT_PROFILE.value)


# Resources answered entirely from MySQL / Neo4j: no document search (it only added noise).
NO_DOCUMENT_RESOURCES = {
    Resource.STUDENT_TIMETABLE.value, Resource.STUDENT_PROFILE.value, Resource.TEACHING_SCHEDULE.value,
    Resource.FACULTY_ROSTER.value, Resource.FACULTY_PROFILE.value, Resource.PAYROLL.value, Resource.PAYROLL_SUMMARY.value,
    Resource.SYSTEM_HEALTH.value, Resource.AUDIT_LOGS.value, Resource.DEPARTMENT_STATISTICS.value,
    Resource.MY_ACCESS.value, Resource.USER_ACCOUNTS.value, Resource.DATA_INSPECTION.value,
}
# Document categories that match a routed topic get a re-ranking boost (never a filter).
PREFERRED_CATEGORIES = {
    Resource.ADMISSIONS_INFO.value: {"ADMISSIONS"},
    Resource.HOSTEL_RULES.value: {"HOSTEL"},
    Resource.EXAM_REGULATIONS.value: {"EXAM_REGULATION"},
    Resource.FACULTY_CIRCULARS.value: {"CIRCULAR"},
}

_RESOURCE_LABELS = {
    Resource.STUDENT_ATTENDANCE.value: "attendance", Resource.STUDENT_MARKS.value: "marks",
    Resource.STUDENT_FEES.value: "fee status", Resource.STUDENT_TIMETABLE.value: "class timetable",
    Resource.STUDENT_PROFILE.value: "academic profile and enrolled courses",
    Resource.FACULTY_ROSTER.value: "course rosters", Resource.TEACHING_SCHEDULE.value: "teaching timetable",
    Resource.FACULTY_CIRCULARS.value: "faculty-only circulars", Resource.FACULTY_PROFILE.value: "faculty profile",
    Resource.DEPARTMENT_STATISTICS.value: "anonymised department statistics", Resource.AUDIT_LOGS.value: "audit logs",
    Resource.SYSTEM_HEALTH.value: "system health", Resource.PAYROLL.value: "payroll",
    Resource.DATA_INSPECTION.value: "the data inspection console", Resource.USER_ACCOUNTS.value: "password-reset requests",
}


def access_summary(db: Session, user: UserContext) -> str:
    """What the caller may access, from the same permission tables the policy engine uses."""
    from backend.security.policies import (RBAC_PERMISSIONS, ADMIN_BASELINE_RESOURCES, ADMIN_DUTY_RESOURCES,
                                           ADMIN_TARGET_REQUIRED)
    p = user.persona
    lines = [f"Access summary for your {p} account:",
             "- Everyone: public documents (admissions, handbook, examination regulations, hostel rules, campus guide)."]
    label = lambda r: _RESOURCE_LABELS.get(r, r)
    if p == Persona.STUDENT.value:
        lines.append("- Your own records only: " + ", ".join(label(r) for r in sorted(RBAC_PERMISSIONS[p])) + ".")
        lines.append("- Not available to you: other students' records, faculty-only circulars, payroll, audit logs.")
    elif p == Persona.PARENT.value:
        lines.append("- Your verified linked child only: " + ", ".join(label(r) for r in sorted(RBAC_PERMISSIONS[p]))
                     + " (marks as per-course summaries).")
        lines.append("- Not available to you: any other student's records, faculty or administrative records.")
    elif p == Persona.FACULTY.value:
        lines.append("- Your own: teaching timetable, profile and payroll.")
        lines.append("- Courses you teach (your sections only): rosters, attendance and marks; one named student "
                     "only if they are in one of your sections.")
        lines.append("- Faculty-only circulars and anonymised department statistics.")
        lines.append("- Not available to you: other courses, other faculty members' payroll, fees, audit logs.")
    elif p == Persona.ADMINISTRATOR.value:
        duties = sorted(PolicyEngine.get_admin_duties(db, user.user_id))
        lines.append(f"- Your duty grants (from admin_duty_grants): {', '.join(duties) if duties else 'none'}.")
        lines.append("- Every administrator: " + ", ".join(label(r) for r in sorted(ADMIN_BASELINE_RESOURCES)) + ".")
        for d in duties:
            res = sorted(ADMIN_DUTY_RESOURCES.get(d, set()))
            named = [label(r) for r in res if r in ADMIN_TARGET_REQUIRED]
            other = [label(r) for r in res if r not in ADMIN_TARGET_REQUIRED]
            parts = []
            if other:
                parts.append(", ".join(other))
            if named:
                example = ("a faculty id such as FAC_CSE_101" if Resource.PAYROLL.value in res
                           else "a register number such as RA2611003010001")
                parts.append(", ".join(named) + f" for one named person per request ({example})")
            lines.append(f"- {d} duty: " + "; ".join(parts) + ".")
        if not duties:
            lines.append("- No person-level records: you have no duty grant beyond the anonymised baseline.")
    else:
        lines.append("- Guests can see public information only; personal and administrative records are not available.")
    return "\n".join(lines)


MAX_PROMPT_ROWS_PER_SOURCE = 15


def prompt_view(content: str) -> str:
    """What the model sees of one evidence item. Long class lists (60-student sections) made the
    prompt too large for CPU inference within the timeout (measured: 120 s timeouts), so only the
    first rows are sent; the summary lines at the top cover every row, and the full item stays in
    the evidence panel and in the claim checks."""
    lines = content.splitlines()
    if len(lines) <= MAX_PROMPT_ROWS_PER_SOURCE:
        return content
    keep = lines[:MAX_PROMPT_ROWS_PER_SOURCE]
    return "\n".join(keep + [f"... {len(lines) - len(keep)} more rows not shown here (the summary above covers "
                             f"all rows; the full list is in the supporting evidence)"])


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class EvidenceItem(BaseModel):
    """One unit of authorised evidence. Every field needed to trace it to its source."""
    source_type: str              # "RELATIONAL_DB", "KNOWLEDGE_GRAPH", "VECTOR_DOCUMENT"
    citation_tag: str             # the citation id the answer must use, e.g. [DB_MARKS#RA...]
    title: str
    content: str
    metadata: Dict[str, Any] = Field(default_factory=dict)
    source_store: str = ""        # mysql | neo4j | chromadb
    source_id: str = ""           # record subject / graph query / chunk id
    resource_type: str = ""       # the policy resource this evidence answers
    authorized_scope: str = ""    # decision id + scope predicate that released it
    retrieval_score: Optional[float] = None   # similarity / re-rank score (documents only)
    rank: Optional[int] = None
    relationship_paths: List[str] = Field(default_factory=list)
    retrieved_at: str = Field(default_factory=_now)


class AggregatedContext(BaseModel):
    is_authorized: bool
    policy_decision: PolicyDecision
    evidence_items: List[EvidenceItem] = Field(default_factory=list)
    formatted_prompt_context: str = ""
    citations: List[str] = Field(default_factory=list)
    notes: List[str] = Field(default_factory=list)          # e.g. "graph evidence unavailable"
    denied_parts: List[Dict[str, str]] = Field(default_factory=list)
    scope_summary: Optional[str] = None


class ContextAggregator:
    """Combines multi-store knowledge into a unified, evidence-grounded prompt context."""

    @classmethod
    def aggregate(
        cls,
        user: UserContext,
        intent: IntentResult,
        policy_decision: PolicyDecision,
        db: Session,
        faculty_docs_override: Optional[bool] = None,
    ) -> AggregatedContext:
        if not policy_decision.is_allowed:
            return AggregatedContext(
                is_authorized=False, policy_decision=policy_decision, evidence_items=[],
                formatted_prompt_context="[ACCESS DENIED BY POLICY ENGINE]", citations=[],
            )

        scope = AuthorizedScope.from_decision(policy_decision, user)
        scope_label = f"{policy_decision.decision_id}: {policy_decision.scope_predicate or 'PUBLIC'}"
        evidence: List[EvidenceItem] = []
        notes: List[str] = []
        res = policy_decision.requested_resource

        def add(source_type, tag, title, content, metadata=None, store="", source_id="", **extra):
            evidence.append(EvidenceItem(source_type=source_type, citation_tag=tag, title=title,
                                         content=content.strip(), metadata=metadata or {}, source_store=store,
                                         source_id=source_id, resource_type=res, authorized_scope=scope_label,
                                         **extra))

        # ---------------------------------------------------------------- 1. MySQL
        _t_stage = time.perf_counter()
        target_student = scope.student_id if res in STUDENT_RECORDS else None
        if target_student is None and res in STUDENT_RECORDS and user.persona != Persona.FACULTY.value:
            target_student = policy_decision.resolved_target or policy_decision.target_identifier or user.student_id
        faculty_course_view = user.persona == Persona.FACULTY.value and res in (
            Resource.STUDENT_MARKS.value, Resource.STUDENT_ATTENDANCE.value)

        if faculty_course_view and scope.student_id:
            # One named student, limited to the sections this faculty member teaches (the policy
            # engine verified the student is enrolled in at least one of them).
            student = scope.student_id
            is_marks = res == Resource.STUDENT_MARKS.value
            lines, trows = [], []
            for code in CampusRepository.get_faculty_course_codes(db, scope.faculty_id):
                rows = (CampusRepository.get_course_marks_for_faculty(db, scope.faculty_id, code) if is_marks
                        else CampusRepository.get_course_attendance_for_faculty(db, scope.faculty_id, code))
                for r in rows:
                    if r["student_id"] != student:
                        continue
                    if is_marks:
                        lines.append(f"- {code}: {r['assessment_type']} {r['marks_obtained']}/{r['maximum_marks']} "
                                     f"({r['percentage']}%)")
                        trows.append([code, r["assessment_type"], f"{r['marks_obtained']}/{r['maximum_marks']}",
                                      f"{r['percentage']}%"])
                    else:
                        lines.append(f"- {code}: {r['attended']}/{r['total_classes']} classes ({r['percentage']}%)")
                        trows.append([code, f"{r['attended']}/{r['total_classes']}", f"{r['percentage']}%"])
            kind = "Assessment marks" if is_marks else "Attendance"
            content = (f"{kind} of {student} in the courses you teach (your sections only; other courses are not "
                       f"shown):\n" + ("\n".join(lines) if lines else "No records found in your sections."))
            tag = f"[DB_{'COURSE_MARKS' if is_marks else 'COURSE_ATTENDANCE'}#{student}]"
            cols = ["Course", "Assessment", "Marks", "Percentage"] if is_marks else ["Course", "Classes attended", "Attendance"]
            add("RELATIONAL_DB", tag, f"{kind} in Your Sections (student-scoped)", content,
                {"student_id": student, "rows": len(lines),
                 "table": {"heading": f"{kind} of {student} (your sections only)", "columns": cols, "rows": trows,
                           "summary": []}}, "mysql", student)

        elif faculty_course_view:
            # Faculty were authorised for a COURSE (TEACHES verified); never treat it as a student id.
            course = policy_decision.target_identifier
            # Compact layout (summary first, one line per student): a 60-student section used to
            # overflow the model's context window, which then claimed there were no marks.
            if res == Resource.STUDENT_MARKS.value:
                rows = CampusRepository.get_course_marks_for_faculty(db, user.faculty_id, course)
                content = f"Assessment marks for {course}, your section only (instructor {user.faculty_id}):\n"
                by_test: Dict[str, List[dict]] = {}
                by_student: Dict[str, List[dict]] = {}
                for r in rows:
                    by_test.setdefault(r["assessment_type"], []).append(r)
                    by_student.setdefault(f"{r['student_id']} {r['student_name']}", []).append(r)
                for test, rs in by_test.items():
                    pcts = [x["percentage"] for x in rs]
                    content += (f"Summary {test}: {len(rs)} students, class average {round(sum(pcts) / len(pcts), 1)}%, "
                                f"highest {max(x['marks_obtained'] for x in rs)}/{rs[0]['maximum_marks']}, "
                                f"lowest {min(x['marks_obtained'] for x in rs)}/{rs[0]['maximum_marks']}\n")
                for who, rs in by_student.items():
                    content += f"- {who}: " + ", ".join(f"{x['assessment_type']} {x['marks_obtained']}/"
                                                        f"{x['maximum_marks']}" for x in rs) + "\n"
                tests = list(by_test)
                table = {"heading": f"{course} marks, section {rows[0]['section'] if rows else '-'}",
                         "columns": ["Register number", "Name"] + tests,
                         "rows": [who.split(" ", 1) + [next((f"{x['marks_obtained']}/{x['maximum_marks']}" for x in rs
                                                             if x["assessment_type"] == t), "-") for t in tests]
                                  for who, rs in by_student.items()],
                         "summary": [ln[len("Summary "):] for ln in content.splitlines() if ln.startswith("Summary ")]}
                tag, title = f"[DB_COURSE_MARKS#{course}]", "Assigned Course Marks (section-scoped)"
            else:
                rows = CampusRepository.get_course_attendance_for_faculty(db, user.faculty_id, course)
                content = f"Attendance for {course}, your section only (instructor {user.faculty_id}):\n"
                have = {r["student_id"] for r in rows}
                # Enrolled in this (taught) section but with no attendance rows at all.
                missing = [[s["student_id"], s["student_name"]]
                           for s in CampusRepository.get_faculty_assigned_roster(db, user.faculty_id, course)
                           if s["student_id"] not in have]
                if rows:
                    pcts = [r["percentage"] for r in rows]
                    low = [r for r in rows if r["percentage"] < 75]
                    content += (f"Summary: {len(rows)} students, class average {round(sum(pcts) / len(pcts), 1)}%, "
                                f"{len(low)} below the 75% requirement, {len(missing)} with no attendance records\n")
                for r in rows:
                    content += (f"- {r['student_id']} {r['student_name']}: {r['attended']}/{r['total_classes']} "
                                f"classes ({r['percentage']}%)\n")
                table = {"heading": f"{course} attendance, section {rows[0]['section'] if rows else '-'}",
                         "columns": ["Register number", "Name", "Classes attended", "Attendance"],
                         "rows": [[r["student_id"], r["student_name"], f"{r['attended']}/{r['total_classes']}",
                                   f"{r['percentage']}%"] for r in rows],
                         "missing": missing, "kind": "attendance", "course": course,
                         "summary": [ln[len("Summary: "):] for ln in content.splitlines() if ln.startswith("Summary: ")]}
                tag, title = f"[DB_COURSE_ATTENDANCE#{course}]", "Assigned Course Attendance (section-scoped)"
            if not rows:
                content += "No records found for your assigned section.\n"
            add("RELATIONAL_DB", tag, title, content, {"course": course, "rows": len(rows), "table": table},
                "mysql", course)

        elif res == Resource.STUDENT_ATTENDANCE.value and target_student:
            att = CampusRepository.get_student_attendance_summary(db, target_student)
            content = (
                f"Student Attendance Summary for {target_student}:\n"
                f"- Total Sessions Conducted: {att['total_sessions']}\n"
                f"- Present Classes: {att['present_count']}\n"
                f"- Absent Classes: {att['absent_count']}\n"
                f"- On-Duty (OD) Classes: {att['od_count']}\n"
                f"- Classes Attended (present + on-duty): {att['attended_count']}\n"
                f"- Overall Attendance Percentage: {att['attendance_percentage']}% "
                f"({att['attended_count']} of {att['total_sessions']})\n"
                "Course-wise attendance:"
            )
            for cb in att["course_breakdown"]:
                content += (f"\n- {cb['course_code']} {cb['course_title']}: {cb['attended_classes']} of "
                            f"{cb['total_classes']} classes attended ({cb['percentage']}%)")
            add("RELATIONAL_DB", f"[DB_ATTENDANCE#{target_student}]", "Verified Student Attendance Record", content,
                {"student_id": target_student, "percentage": att['attendance_percentage']}, "mysql", target_student)

        elif res == Resource.STUDENT_MARKS.value and target_student:
            marks = CampusRepository.get_student_marks_report(db, target_student)
            if policy_for(user.persona).detail_level == "summary":
                content = summarize_marks(target_student, marks)  # parents: per-course averages only
            else:
                content = f"Verified Assessment Marks for {target_student}:\n"
                for m in marks:
                    asst = m.get('assessment_type') or m.get('assessment', 'Assessment')
                    content += (f"- {m['course_id']} ({m['course_title']}): {asst} - {m['marks_obtained']}/"
                                f"{m['maximum_marks']} ({m['percentage']}%)\n")
            add("RELATIONAL_DB", f"[DB_MARKS#{target_student}]", "Official Course Assessment Marks", content,
                {"student_id": target_student, "marks_count": len(marks)}, "mysql", target_student)

        elif res == Resource.STUDENT_FEES.value and target_student:
            fee_items = CampusRepository.get_student_fees_status(db, target_student)
            total_invoiced = sum(f["total_amount"] for f in fee_items)
            total_paid = sum(f["paid_amount"] for f in fee_items)
            total_due = sum(f["balance_due"] for f in fee_items)
            content = (
                f"Institutional Fee Status for {target_student}:\n"
                f"- Total Invoiced Amount: Rs. {total_invoiced:.2f}\n"
                f"- Total Paid Amount: Rs. {total_paid:.2f}\n"
                f"- Outstanding Due Amount: Rs. {total_due:.2f}\n"
                f"- Breakdown by Category:\n"
            )
            for item in fee_items:
                content += (f"  * {item['fee_category']}: Total Rs. {item['total_amount']:.2f} (Paid: Rs. "
                            f"{item['paid_amount']:.2f}, Due: Rs. {item['balance_due']:.2f}, Status: "
                            f"{item['payment_status']}, Due Date: {item['due_date']})\n")
            add("RELATIONAL_DB", f"[DB_FEES#{target_student}]", "Student Financial & Fee Ledger", content,
                {"student_id": target_student, "due": total_due}, "mysql", target_student)

        elif res == Resource.STUDENT_TIMETABLE.value and target_student:
            slots = CampusRepository.get_student_timetable(db, target_student)
            content = f"Weekly Class Timetable for {target_student} (own sections only):\n"
            for s in slots:
                content += (f"- {s['day']} {s['start'][:5]}-{s['end'][:5]}: {s['course_code']} {s['course_title']} "
                            f"in {s['classroom']} ({s['faculty']})\n")
            if not slots:
                content += "No timetable slots are recorded for this student's sections.\n"
            add("RELATIONAL_DB", f"[DB_TIMETABLE#{target_student}]", "Student Class Timetable", content,
                {"student_id": target_student, "slots": len(slots)}, "mysql", target_student)

        elif res == Resource.STUDENT_PROFILE.value and target_student:
            prof = CampusRepository.get_student_profile(db, target_student)
            if prof:
                content = (f"Academic Profile for {target_student}:\n- Name: {prof['name']}\n"
                           f"- Programme: {prof['degree_program']}, Semester {prof['semester']} ({prof['academic_year']})\n"
                           f"- Department: {prof['department']}\n- Faculty Advisor: {prof['advisor'] or 'not assigned'}")
                add("RELATIONAL_DB", f"[DB_PROFILE#{target_student}]", "Student Academic Profile", content,
                    {"student_id": target_student}, "mysql", target_student)

        elif res == Resource.TEACHING_SCHEDULE.value and scope.faculty_id:
            slots = CampusRepository.get_faculty_timetable(db, scope.faculty_id)
            content = f"Teaching Timetable for {scope.faculty_id}:\n"
            for s in slots:
                content += (f"- {s['day']} {s['start'][:5]}-{s['end'][:5]}: {s['course_code']} {s['course_title']} "
                            f"section {s['section']} in {s['classroom']}\n")
            if not slots:
                content += "No teaching slots recorded.\n"
            add("RELATIONAL_DB", f"[DB_TEACHING_SCHEDULE#{scope.faculty_id}]", "Faculty Teaching Timetable", content,
                {"faculty_id": scope.faculty_id, "slots": len(slots)}, "mysql", scope.faculty_id)

        elif res == Resource.FACULTY_ROSTER.value:
            course = intent.extracted_course or policy_decision.target_identifier
            roster = CampusRepository.get_faculty_assigned_roster(db, user.faculty_id, course) if course else []
            content = f"Enrolled Student Roster for Course {course} (Instructor: {user.faculty_id}):\n"
            if roster:
                content += (f"Summary: {len(roster)} students enrolled in your section {roster[0]['section']} "
                            f"(semester {roster[0]['semester']})\n")
            for r in roster:
                content += f"- {r['student_id']} {r['student_name']}\n"
            table = {"heading": f"{course} roster" + (f", section {roster[0]['section']}" if roster else ""),
                     "columns": ["Register number", "Name"],
                     "rows": [[r["student_id"], r["student_name"]] for r in roster],
                     "summary": [f"{len(roster)} students enrolled in your section"]}
            add("RELATIONAL_DB", f"[DB_ROSTER#{course}]", "Assigned Course Enrolled Roster", content,
                {"course_code": course, "enrolled_count": len(roster), "table": table}, "mysql", str(course))

        elif res == Resource.DEPARTMENT_STATISTICS.value:
            # A named department, the caller's own department, or (no department named) every
            # department; never a silent default department.
            dept = cls._department_for(db, user, intent, scope)
            names = CampusRepository.department_ids(db)
            for d in ([dept] if dept else sorted(names)):
                stats = CampusRepository.get_department_statistics(db, d)
                content = (
                    f"Aggregated Statistics for Department of {names.get(d, d)} ({d}):\n"
                    f"- Total Active Enrolled Students: {stats['total_students']}\n"
                    f"- Total Faculty Members: {stats['total_faculty']}\n"
                    f"- Active Courses Offered: {stats['active_courses']}\n"
                    f"- Classification: Anonymized Institutional Summary"
                )
                add("RELATIONAL_DB", f"[DB_DEPT_STATS#{d}]", "Departmental Aggregate Metrics", content, stats,
                    "mysql", d)

        elif res == Resource.AUDIT_LOGS.value:
            # Governance metadata only (identifiers, decisions, reason codes); never record contents.
            from backend.database.models import AuditLog
            from sqlalchemy import func as _f
            totals = dict(db.query(AuditLog.decision, _f.count(AuditLog.audit_id)).group_by(AuditLog.decision).all())
            only_denied = bool(re.search(r"\b(denied|deny|denials|refused|blocked|rejected)\b", intent.raw_query, re.I))
            # The audit query that served this request must not be the newest "denied" row shown.
            recent_q = db.query(AuditLog).filter(AuditLog.decision_id != policy_decision.decision_id)
            if only_denied:
                recent_q = recent_q.filter(AuditLog.decision == "DENY")
            recent = recent_q.order_by(AuditLog.audit_id.desc()).limit(10).all()
            content = (f"Policy decision audit log summary:\n- Total decisions recorded: {sum(totals.values())}\n"
                       f"- ALLOW decisions: {totals.get('ALLOW', 0)}\n- DENY decisions: {totals.get('DENY', 0)}\n"
                       + ("Most recent DENIED decisions:" if only_denied else "Most recent decisions:"))
            for a in recent:
                when = a.timestamp.strftime("%Y-%m-%d %H:%M") if a.timestamp else "-"
                content += (f"\n- {when} UTC: {a.persona} requested {a.requested_resource}: {a.decision} "
                            f"({a.reason_code}), decision {a.decision_id}")
            add("RELATIONAL_DB", "[DB_AUDIT_LOG#recent]", "Policy Decision Audit Log", content,
                {"rows": len(recent)}, "mysql", "audit_logs")

        elif res == Resource.SYSTEM_HEALTH.value:
            from backend.database.connection import check_db_health, check_neo4j_health
            mysql_h, neo_h = check_db_health(), check_neo4j_health()
            content = (f"Live system health check:\n- MySQL: {mysql_h.get('status')} ({mysql_h.get('dialect', 'mysql')})\n"
                       f"- Neo4j knowledge graph: {neo_h.get('status')}\n"
                       f"- Primary language model: {settings.OLLAMA_DEFAULT_MODEL} via Ollama\n"
                       f"- Embedding model: {settings.OLLAMA_EMBEDDING_MODEL}\n"
                       f"- Strict relationship verification in Neo4j: {settings.REBAC_REQUIRE_GRAPH}")
            add("RELATIONAL_DB", "[SYS_HEALTH#live]", "Live System Health Check", content,
                {"mysql": mysql_h.get("status"), "neo4j": neo_h.get("status")}, "mysql", "system_health")

        elif res == Resource.MY_ACCESS.value:
            content = access_summary(db, user)
            add("RELATIONAL_DB", f"[POLICY_ACCESS#{user.user_id}]", "Your Access Permissions (policy engine)", content,
                {"user_id": user.user_id}, "mysql", user.user_id)

        elif res == Resource.PAYROLL_SUMMARY.value:
            # Anonymised: average net salary per designation over each faculty member's latest month;
            # designations with fewer than 3 people are suppressed (they would identify individuals).
            from sqlalchemy import text as _t
            rows = db.execute(_t(
                "select f.designation, count(*) n, avg(p.net_salary) avg_net, min(p.net_salary) lo, max(p.net_salary) hi "
                "from faculty f join payroll p on p.faculty_id=f.faculty_id "
                "where p.payroll_id = (select max(p2.payroll_id) from payroll p2 where p2.faculty_id=f.faculty_id) "
                "group by f.designation order by f.designation")).fetchall()
            lines = []
            for d, n, avg_net, lo, hi in rows:
                if n >= 3:
                    lines.append(f"- {d}: {n} faculty members, average net salary Rs. {float(avg_net):,.2f} per month "
                                 f"(range Rs. {float(lo):,.2f} to Rs. {float(hi):,.2f})")
                else:
                    lines.append(f"- {d}: fewer than 3 faculty members, figures withheld to protect individuals")
            content = ("Anonymised payroll summary by designation (latest month per faculty member):\n"
                       + ("\n".join(lines) if lines else "No payroll records found."))
            add("RELATIONAL_DB", "[DB_PAYROLL_SUMMARY#designation]", "Payroll Summary by Designation (anonymised)",
                content, {"groups": len(rows)}, "mysql", "payroll_summary")

        elif res == Resource.PAYROLL.value:
            target_fac = policy_decision.target_identifier if user.persona == Persona.ADMINISTRATOR.value else user.faculty_id
            if not target_fac:
                raise PermissionError("Payroll retrieval requires a specific faculty_id")  # never unfiltered
            payroll_items = CampusRepository.get_payroll_records(db, target_fac)
            if payroll_items:
                content = f"Official Institutional Payroll Records (Target: {target_fac}):\n"
                for p in payroll_items[:10]:
                    content += (f"- Faculty: {p['faculty_name']} ({p['faculty_id']}) - {p['designation']}: Basic "
                                f"Rs.{p['basic_pay']}, Net Salary Rs.{p['net_salary']} ({p['month']}, Status: "
                                f"{p['payment_status']})\n")
            else:
                content = "No payroll records found for the authorized scope."
            add("RELATIONAL_DB", f"[DB_PAYROLL#{target_fac}]", "Verified Faculty Payroll Records", content,
                {"payroll_count": len(payroll_items), "faculty_id": target_fac}, "mysql", target_fac)

        timing.add("mysql_ms", int((time.perf_counter() - _t_stage) * 1000))
        _t_stage = time.perf_counter()
        # ---------------------------------------------------------------- 2. Neo4j (live)
        try:
            cls._graph_evidence(user, intent, policy_decision, scope, target_student, db, add)
        except GraphUnavailable:
            notes.append("Knowledge-graph evidence unavailable (Neo4j unreachable); answered without it.")
        except ScopeError as e:
            logger.error(f"Graph retrieval refused, scope mismatch: {e}")
            notes.append("Graph evidence withheld: scope mismatch.")

        timing.add("neo4j_ms", int((time.perf_counter() - _t_stage) * 1000))
        _t_stage = time.perf_counter()
        # ---------------------------------------------------------------- 3. ChromaDB (pre-filtered)
        docs_allowed = (faculty_docs_override if faculty_docs_override is not None
                        else PolicyEngine.can_read_faculty_documents(db, user))
        # Documents are searched only where they can help: record look-ups such as a
        # timetable, payroll or system health are answered from their own store.
        doc_chunks = [] if res in NO_DOCUMENT_RESOURCES else CampusVectorRetriever.search(
            query=intent.raw_query, caller_persona=user.persona, top_k=settings.RETRIEVAL_FINAL_K,
            # The override exists only so the evaluation can measure a baseline WITHOUT
            # pre-filtering; production callers never pass it.
            faculty_docs_allowed=docs_allowed,
            prefer_categories=PREFERRED_CATEGORIES.get(res),
        )
        for chunk in doc_chunks:
            add("VECTOR_DOCUMENT", chunk["citation_tag"], chunk["title"], chunk["content"],
                {"doc_id": chunk["doc_id"], "chunk_id": chunk["chunk_id"], "visibility": chunk["visibility"],
                 "section": chunk.get("section"), "version": chunk.get("version"),
                 "effective_date": chunk.get("effective_date"), "similarity": chunk.get("similarity"),
                 "rerank_method": chunk.get("rerank_method"), "candidate_pool": chunk.get("candidate_pool"),
                 "embedding_model": chunk.get("embedding_model")},
                "chromadb", chunk["chunk_id"], retrieval_score=chunk.get("rerank_score"), rank=chunk.get("final_rank"))

        timing.add("chroma_ms", int((time.perf_counter() - _t_stage) * 1000))
        # ---------------------------------------------------------------- 4. validate + format
        if faculty_docs_override is None:
            evidence = cls.validate_evidence(evidence, scope, docs_allowed)
        prompt_lines = ["--- VERIFIED INSTITUTIONAL EVIDENCE ---"]
        for item in evidence:
            prompt_lines.append(f"\nSOURCE: {item.citation_tag} ({item.title})")
            prompt_lines.append(prompt_view(item.content))
        for n in notes:
            prompt_lines.append(f"\nSYSTEM NOTE: {n}")
        prompt_lines.append("\n--- END EVIDENCE ---")

        return AggregatedContext(
            is_authorized=True, policy_decision=policy_decision, evidence_items=evidence,
            formatted_prompt_context="\n".join(prompt_lines), citations=[e.citation_tag for e in evidence],
            notes=notes, scope_summary=scope_label,
        )

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _department_for(db: Session, user: UserContext, intent: IntentResult, scope: AuthorizedScope) -> str:
        known = CampusRepository.department_ids(db)
        if scope.department_id in known:
            return scope.department_id
        if intent.target_identifier in known:
            return intent.target_identifier
        if user.persona == Persona.FACULTY.value and user.department_id in known:
            return user.department_id
        return None  # no department named: all departments

    @classmethod
    def _graph_evidence(cls, user, intent, decision, scope, target_student, db, add) -> None:
        """Live Neo4j evidence for the approved scope only."""
        res = decision.requested_resource

        def emit(tag, title, result: GraphResult, content: str):
            add("KNOWLEDGE_GRAPH", tag, title, content,
                {"query": result.query_name, "hops": result.hops, "node_ids": result.node_ids[:20],
                 "rows": len(result.rows)},
                "neo4j", result.query_name, relationship_paths=result.paths[:20])

        # (a) a student's academic network: Student-ENROLLED_IN->Course<-TEACHES-Faculty, ->Department
        # Not for faculty: a faculty member's view of a student is limited to their own sections.
        my_course_codes: List[str] = []
        if target_student and user.persona != Persona.FACULTY.value and res in (
                Resource.STUDENT_ATTENDANCE.value, Resource.STUDENT_MARKS.value,
                Resource.STUDENT_TIMETABLE.value, Resource.STUDENT_PROFILE.value):
            g = CampusGraphRetriever.student_network(scope)
            courses = [r for r in g.rows if r.get("course_id")]
            my_course_codes = [r["course_code"] for r in courses]
            if courses:
                dept = courses[0].get("department") or "unknown department"
                content = f"Academic Graph Topology for {target_student} ({dept}):\n"
                for r in courses:
                    teacher = (f", Instructor: {r['faculty_name']} ({r['cabin']})" if r.get("faculty_id")
                               else ", Instructor: not recorded for this section")
                    content += (f"- Course: {r['course_code']} - {r['title']} (Credits: {r['credits']}, "
                                f"Section: {r['section']}{teacher})\n")
                emit(f"[GRAPH_ACADEMIC_NETWORK#{target_student}]", "Student Academic Curriculum Graph (Neo4j)", g,
                     content)

        # (b) a faculty member's own courses with section sizes
        if user.persona == Persona.FACULTY.value and scope.faculty_id and res in (
                Resource.TEACHING_SCHEDULE.value, Resource.FACULTY_ROSTER.value, Resource.FACULTY_PROFILE.value):
            g = CampusGraphRetriever.faculty_courses(scope)
            my_course_codes = [r["course_code"] for r in g.rows]
            if g.rows:
                content = f"Teaching Assignments Graph for {scope.faculty_id}:\n" + "".join(
                    f"- {r['course_code']} {r['title']} section {r['section']} ({r['department']}): "
                    f"{r['enrolled_students']} enrolled students\n" for r in g.rows)
                emit(f"[GRAPH_FACULTY_COURSES#{scope.faculty_id}]", "Faculty Teaching Graph (Neo4j)", g, content)

        # (c0) "prerequisites for my course(s)": each of the caller's own / child's / taught courses
        if intent.intent == "QUERY_MY_COURSE_PREREQUISITES" and my_course_codes:
            lines, paths, nodes, hops = [], [], [], 0
            for code in dict.fromkeys(my_course_codes):
                pre = CampusGraphRetriever.course_prerequisites(code)
                direct = [r for r in pre.rows if r["depth"] == 1]
                indirect = [r for r in pre.rows if r["depth"] > 1]
                if not pre.rows:
                    lines.append(f"- {code}: no prerequisites recorded in the curriculum graph")
                    continue
                lines.append(f"- {code}: requires " + ", ".join(f"{r['course_code']} ({r['title']})" for r in direct)
                             + ("" if not indirect else "; indirectly also " +
                                ", ".join(f"{r['course_code']} ({r['title']})" for r in indirect)))
                paths += pre.paths
                nodes += pre.node_ids
                hops = max(hops, pre.hops)
            g = GraphResult(query_name="course_prerequisites (per own course)", rows=[{} for _ in lines],
                            paths=paths, node_ids=nodes, hops=hops)
            emit(f"[GRAPH_MY_PREREQUISITES#{scope.student_id or scope.faculty_id}]",
                 "Prerequisites of Your Courses (Neo4j)", g,
                 "Curriculum prerequisites for each of these courses:\n" + "\n".join(lines))

        # (c) public curriculum relationships for a named course (multi-hop)
        course = intent.extracted_course
        if course:
            pre = CampusGraphRetriever.course_prerequisites(course)
            if pre.rows:
                content = f"Curriculum Graph Prerequisites for {course} (up to {pre.hops} hops):\n"
                for r in pre.rows:
                    kind = "Mandatory Prerequisite" if r["depth"] == 1 else f"Indirect Prerequisite (depth {r['depth']})"
                    content += (f"- {kind}: {r['course_code']} - {r['title']} ({r['credits']} credits); chain: "
                                f"{' -> '.join(r['chain'])}\n")
                try:
                    inst = CampusGraphRetriever.prerequisite_instructors(course)
                    if inst.rows:
                        content += "Instructors teaching these prerequisites:\n" + "".join(
                            f"- {r['course_code']}: {r['faculty_name']} (section {r['section']})\n" for r in inst.rows)
                        pre.paths.extend(inst.paths)
                except GraphUnavailable:
                    pass
                emit(f"[GRAPH_PREREQUISITE#{course}]", "Course Curriculum Prerequisites (Neo4j)", pre, content)
            if intent.intent in ("QUERY_COURSE_INFO", "QUERY_CURRICULUM_PREREQUISITE"):
                ctx = CampusGraphRetriever.course_context(course)
                for r in ctx.rows:
                    instructors = ", ".join(f"{i['name']} (section {i['section']})"
                                            for i in r.get("instructors") or [] if i.get("faculty_id")) or "none recorded"
                    content = (f"Course {r['course_code']} - {r['title']} ({r['credits']} credits, semester {r['semester']}):\n"
                               f"- Offered by: {r['department'] or 'unknown'} ({r['department_id']}), {r['building']}\n"
                               f"- Instructors: {instructors}\n"
                               f"- Faculty members in the offering department: {r['department_faculty']}")
                    emit(f"[GRAPH_COURSE_CONTEXT#{course}]", "Course-Department-Faculty Graph (Neo4j)", ctx, content)

        # (d) anonymised department overview
        dept = cls._department_for(db, user, intent, scope) if res == Resource.DEPARTMENT_STATISTICS.value else None
        if dept:  # graph overview for one named department (not for the all-departments summary)
            g = CampusGraphRetriever.department_overview(dept)
            for r in g.rows:
                content = (f"Department graph for {r['name']} ({dept}), {r['building']}:\n"
                           f"- Courses offered (OFFERED_BY): {', '.join(r['courses'])}\n"
                           f"- Faculty (BELONGS_TO): {r['faculty']}\n- Students (BELONGS_TO): {r['students']}")
                emit(f"[GRAPH_DEPARTMENT#{dept}]", "Department Relationship Graph (Neo4j)", g, content)

    @staticmethod
    def validate_evidence(evidence: List[EvidenceItem], scope: AuthorizedScope,
                          docs_allowed: bool) -> List[EvidenceItem]:
        """Defence in depth: every item must belong to the approved scope. Items that do not
        are dropped (and logged); this should never trigger in a correct pipeline."""
        kept = []
        for e in evidence:
            ok = True
            sid = e.metadata.get("student_id")
            if sid and scope.student_id and sid != scope.student_id:
                ok = False
            if e.source_type == "VECTOR_DOCUMENT":
                vis = e.metadata.get("visibility")
                ok = ok and (vis == "PUBLIC" or (vis == "FACULTY_ONLY" and docs_allowed))
            if e.citation_tag.startswith("[GRAPH_ACADEMIC_NETWORK#") and scope.student_id \
                    and not e.citation_tag.endswith(f"#{scope.student_id}]"):
                ok = False
            if ok:
                kept.append(e)
            else:
                logger.error(f"Evidence {e.citation_tag} outside scope {scope.decision_id}; dropped.")
        return kept


def _merge_contexts(parts: List[AggregatedContext]) -> AggregatedContext:
    """
    Combines the contexts of a multi-part question. Allowed parts contribute evidence;
    denied parts contribute only a note naming what was refused and why (no data).
    If every part is denied, the first denial is returned unchanged (a normal refusal).
    """
    if len(parts) == 1:
        return parts[0]
    allowed = [p for p in parts if p.is_authorized]
    denied = [p for p in parts if not p.is_authorized]
    if not allowed:
        return parts[0]

    evidence, seen, notes = [], set(), []
    for p in allowed:
        notes.extend(n for n in p.notes if n not in notes)
        for item in p.evidence_items:
            if item.citation_tag not in seen:
                seen.add(item.citation_tag)
                evidence.append(item)

    lines = ["--- VERIFIED INSTITUTIONAL EVIDENCE ---"]
    for item in evidence:
        lines.append(f"\nSOURCE: {item.citation_tag} ({item.title})")
        lines.append(prompt_view(item.content))
    for d in denied:
        pd = d.policy_decision
        lines.append(f"\nPOLICY NOTE: the part of the question about '{pd.requested_resource}' was DENIED "
                     f"({pd.reason_code}). Say that this part cannot be shared. Do not guess it.")
    for n in notes:
        lines.append(f"\nSYSTEM NOTE: {n}")
    lines.append("\n--- END EVIDENCE ---")

    return AggregatedContext(
        is_authorized=True,
        policy_decision=allowed[0].policy_decision,
        evidence_items=evidence,
        formatted_prompt_context="\n".join(lines),
        citations=[e.citation_tag for e in evidence],
        notes=notes,
        denied_parts=[{"resource": d.policy_decision.requested_resource, "reason_code": d.policy_decision.reason_code,
                       "decision_id": d.policy_decision.decision_id} for d in denied],
        scope_summary="; ".join(p.scope_summary or "" for p in allowed),
    )


ContextAggregator.merge = staticmethod(_merge_contexts)
