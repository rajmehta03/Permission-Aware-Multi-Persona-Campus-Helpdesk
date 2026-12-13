"""
Regression tests for the 2026-11-20 audit fixes.

Each test is one of the persona questions that used to reach the wrong source (or was refused
although it was in scope) before the fix. Deterministic synthesizer (BENCHMARK_MODE), so these
check routing, authorisation, retrieval scope and evidence, not model wording.
"""
import os

import pytest

os.environ["BENCHMARK_MODE"] = "1"

from backend.agents.orchestrator import AgentOrchestrator  # noqa: E402
from backend.agents.intent_router import IntentRouter, classify_all  # noqa: E402
from backend.database.connection import SessionLocal  # noqa: E402
from backend.database.models import Enrollment, TeachingAssignment  # noqa: E402
from backend.retrieval.vector_retriever import CampusVectorRetriever  # noqa: E402
from backend.security.authentication import _context, _resolve_user_from_db, guest_context, new_guest_id  # noqa: E402
from backend.security.policies import ReasonCode as RC, Resource as R  # noqa: E402


def user(email):
    return _context(_resolve_user_from_db(email, by="email"))


@pytest.fixture(scope="module")
def U():
    return {
        "student": user("student1@srmist.edu.in"), "parent": user("parent1@gmail.com"),
        "faculty": user("faculty1@srmist.edu.in"), "faculty2": user("faculty2@srmist.edu.in"),
        "hr": user("hr.director@srmist.edu.in"), "finance": user("finance.officer@srmist.edu.in"),
        "exam": user("coe@srmist.edu.in"), "system": user("admin1@srmist.edu.in"),
        "guest": guest_context(new_guest_id()),
    }


def ask(u, q):
    return AgentOrchestrator.process_query(q, u, conversation_id=None)


def prefixes(r):
    return {c.split("#")[0].lstrip("[") for c in r.citations}


# ------------------------------------------------------------------ routing
@pytest.mark.parametrize("who,q,resource", [
    ("faculty", "Which courses am I teaching?", R.TEACHING_SCHEDULE),
    ("faculty", "Which students are enrolled in my course?", R.FACULTY_ROSTER),
    ("student", "Who teaches my course?", R.STUDENT_PROFILE),
    ("student", "What are the prerequisites for my course?", R.STUDENT_PROFILE),
    ("student", "What is my academic information?", R.STUDENT_PROFILE),
    ("parent", "Which courses is my child enrolled in?", R.STUDENT_PROFILE),
    ("system", "Show audit information.", R.AUDIT_LOGS),
    ("finance", "Show the permitted student fee information.", R.STUDENT_FEES),
    ("exam", "Show the permitted examination records.", R.STUDENT_MARKS),
    ("hr", "Show faculty information allowed by my duty.", R.MY_ACCESS),
    ("guest", "What are the admission procedures?", R.ADMISSIONS_INFO),
    ("guest", "What are the examination regulations?", R.EXAM_REGULATIONS),
])
def test_previously_misrouted_questions(U, who, q, resource):
    assert IntentRouter.classify(q, U[who]).resource == resource.value


def test_roster_without_a_course_never_defaults_to_a_fixed_course(U):
    assert IntentRouter.classify("Show the student roster for my course.", U["faculty2"]).target_identifier is None


# ------------------------------------------------------------------ faculty scope
def test_faculty_my_course_expands_to_each_assigned_course(U):
    r = ask(U["faculty"], "Show the attendance information for my assigned course.")
    assert r.reason_code == RC.AUTH_FACULTY_ASSIGNED_COURSE_ALLOW.value
    cites = set(r.citations)
    assert {"[DB_COURSE_ATTENDANCE#CSE301J]", "[DB_COURSE_ATTENDANCE#CSE302J]"} <= cites
    assert not any("CSE303J" in c for c in cites)  # taught by faculty2
    assert all(a["decision"] == "ALLOW" for a in r.authorizations) and len(r.authorizations) == 2


def test_faculty2_roster_uses_their_own_courses(U):
    r = ask(U["faculty2"], "Show the student roster for my course.")
    assert r.reason_code == RC.AUTH_FACULTY_ASSIGNED_COURSE_ALLOW.value
    assert "[DB_ROSTER#CSE303J]" in r.citations and not any("CSE301J" in c for c in r.citations)


def _students(fac, inside):
    with SessionLocal() as db:
        taught = {(t.course_id, t.section) for t in db.query(TeachingAssignment).filter_by(faculty_id=fac)}
        rows = db.query(Enrollment.student_id, Enrollment.course_id, Enrollment.section).all()
        in_sec = {s for s, c, sec in rows if (c, sec) in taught}
        return sorted(in_sec) if inside else sorted({s for s, _, _ in rows} - in_sec)


def test_faculty_named_student_in_own_section_sees_only_taught_courses(U):
    sid = "RA2611003010001"   # enrolled in CSE301J/302J (faculty1) and CSE303J (faculty2)
    assert sid in _students("FAC_CSE_101", True)
    r = ask(U["faculty"], f"What are the marks of {sid}?")
    assert r.reason_code == RC.AUTH_FACULTY_ASSIGNED_COURSE_ALLOW.value
    ev = next(e for e in r.explanation.retrieved_sources if e["citation"] == f"[DB_COURSE_MARKS#{sid}]")
    assert ev["store"] == "mysql"
    # the student's full academic network (other teachers' courses) is never released to faculty
    assert not any(c.startswith("[GRAPH_ACADEMIC_NETWORK#") for c in r.citations)
    assert "CSE303J" not in r.answer and "CSE301J" in r.answer


def test_faculty_named_student_outside_sections_is_denied_without_retrieval(U):
    sid = _students("FAC_CSE_101", False)[0]
    r = ask(U["faculty"], f"What is the attendance of {sid}?")
    assert r.is_refusal and r.reason_code == RC.ERR_FACULTY_STUDENT_NOT_IN_SECTION.value
    assert r.citations == [] and r.evidence_count == 0


# ------------------------------------------------------------------ students / parents
def test_student_prerequisites_for_my_courses_come_from_the_graph(U):
    r = ask(U["student"], "What are the prerequisites for my course?")
    assert r.reason_code == RC.AUTH_STUDENT_SELF_ALLOW.value
    assert "[GRAPH_MY_PREREQUISITES#RA2611003010001]" in r.citations


def test_academic_information_has_profile_marks_and_attendance(U):
    r = ask(U["student"], "What is my academic information?")
    assert {"DB_PROFILE", "DB_MARKS", "DB_ATTENDANCE"} <= prefixes(r)


def test_parent_child_courses_are_the_linked_childs(U):
    r = ask(U["parent"], "Which courses is my child enrolled in?")
    assert r.reason_code == RC.AUTH_PARENT_LINKED_CHILD_ALLOW.value
    assert "[GRAPH_ACADEMIC_NETWORK#RA2611003010001]" in r.citations


# ------------------------------------------------------------------ administrators
def test_admin_vague_fee_request_asks_for_one_named_student(U):
    r = ask(U["finance"], "Show the permitted student fee information.")
    assert r.is_refusal and r.reason_code == RC.ERR_ADMIN_TARGET_REQUIRED.value and r.citations == []


def test_access_summary_lists_own_duties_and_no_records(U):
    r = ask(U["hr"], "Show faculty information allowed by my duty.")
    assert r.reason_code == RC.AUTH_SELF_ACCESS_SUMMARY.value
    assert r.citations == ["[POLICY_ACCESS#USR_ADM_002]"]
    assert "HR duty" in r.answer and "payroll" in r.answer and "FINANCE" not in r.answer


# ------------------------------------------------------------------ retrieval
@pytest.mark.parametrize("who,q", [("student", "What is my timetable?"), ("faculty", "What is my salary?"),
                                   ("system", "Show system health.")])
def test_record_lookups_do_not_attach_unrelated_documents(U, who, q):
    assert not any(c.startswith("[DOC_") for c in ask(U[who], q).citations)


def test_irrelevant_chunks_are_not_used_as_evidence():
    assert CampusVectorRetriever.search("What public events are available?", "Visitor") == []
    top = CampusVectorRetriever.search("What are the admission procedures?", "Visitor",
                                       prefer_categories={"ADMISSIONS"})
    assert top and top[0]["doc_id"] == "DOC_ADMISSIONS_FEE_2026"


def test_curriculum_path_question_uses_the_prerequisite_graph(U):
    # Used to fall through to general documents and "pass" only because unrelated chunks were
    # counted as evidence; the relevance floor exposed it.
    r = ask(U["faculty"], "Show me the curriculum path for CSE303J Computer Networks.")
    assert "[GRAPH_PREREQUISITE#CSE303J]" in r.citations
