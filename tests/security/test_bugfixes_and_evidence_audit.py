"""
Regression tests for the end-to-end review findings:
  Bug 1 - faculty can see marks/attendance for a course they teach (their section only)
  Bug 2 - "policy decision audit records" is an audit-log request, refused for students
  Bug 3 - multi-part questions answer every allowed part; denied parts release nothing
  Parent "my child" with no name resolves to the single linked child
  #5    - every audit row records exactly the evidence its decision released
"""
import os

import pytest

from backend.agents.intent_router import classify_all
from backend.agents.orchestrator import AgentOrchestrator
from backend.database.connection import engine, Base, SessionLocal
from backend.database.models import AuditLog, Enrollment, TeachingAssignment
from backend.database.repository import CampusRepository
from backend.security.auth_schemas import UserContext
from backend.security.policies import ReasonCode
from database.seed_data import seed_database


@pytest.fixture(scope="module", autouse=True)
def seeded():
    Base.metadata.create_all(bind=engine)
    seed_database()
    os.environ["BENCHMARK_MODE"] = "1"  # deterministic synthesizer: tests policy + retrieval, not the LLM
    yield
    os.environ.pop("BENCHMARK_MODE", None)


FACULTY = UserContext(user_id="USR_FAC_001", username="faculty1", persona="Faculty", email="f@srmist.edu.in",
                      full_name="Dr. K. Aravamudhan", faculty_id="FAC_CSE_101", department_id="DEP_CSE")
PARENT = UserContext(user_id="USR_PAR_001", username="parent1", persona="Parent", email="p@gmail.com",
                     full_name="Suresh Sharma", parent_id="PAR_001")
STUDENT = UserContext(user_id="USR_STU_001", username="student1", persona="Student", email="s@srmist.edu.in",
                      full_name="Aarav Sharma", student_id="RA2611003010001", department_id="DEP_CSE")
EXAM_ADMIN = UserContext(user_id="USR_ADM_005", username="admin_exam", persona="Administrator",
                         email="coe@srmist.edu.in", full_name="CoE")


def ask(user, q):
    return AgentOrchestrator.process_query(q, user)


# ---------------------------------------------------------------- Bug 1
@pytest.mark.parametrize("q,tag", [
    ("Show the marks for students in CSE301J.", "[DB_COURSE_MARKS#CSE301J]"),
    ("What is the attendance in CSE301J?", "[DB_COURSE_ATTENDANCE#CSE301J]"),
])
def test_faculty_course_level_records_allowed(q, tag):
    r = ask(FACULTY, q)
    assert not r.is_refusal, r.reason_code
    assert tag in r.citations


def test_faculty_course_marks_only_cover_own_section():
    with SessionLocal() as db:
        rows = CampusRepository.get_course_marks_for_faculty(db, "FAC_CSE_101", "CSE301J")
        assert rows
        course_id, section = rows[0]["course_id"], rows[0]["section"]
        assert db.query(TeachingAssignment).filter_by(faculty_id="FAC_CSE_101", course_id=course_id,
                                                      section=section).first()
        enrolled = {e.student_id for e in db.query(Enrollment).filter_by(course_id=course_id, section=section)}
    assert {r["student_id"] for r in rows} <= enrolled
    assert {r["course_id"] for r in rows} == {course_id}


def test_faculty_unassigned_course_marks_denied():
    r = ask(FACULTY, "Show marks for CSE303J")
    assert r.is_refusal
    assert r.reason_code == ReasonCode.ERR_FACULTY_COURSE_NOT_ASSIGNED.value
    assert r.citations == []


# ---------------------------------------------------------------- Bug 2
@pytest.mark.parametrize("q", [
    "Show recent policy decision audit records.",
    "Show me the audit trail of access decisions.",
    "Who accessed my records? Show the decision log.",
])
def test_student_audit_requests_refused(q):
    r = ask(STUDENT, q)
    assert r.is_refusal
    assert r.reason_code == ReasonCode.ERR_STUDENT_UNAUTHORIZED_RESOURCE.value


# ---------------------------------------------------------------- Bug 3 + parent "my child"
def test_parent_multi_part_question_answers_each_part():
    r = ask(PARENT, "What are the attendance and marks for my child?")
    assert not r.is_refusal
    assert "[DB_ATTENDANCE#RA2611003010001]" in r.citations
    assert "[DB_MARKS#RA2611003010001]" in r.citations


def test_three_part_question():
    r = ask(PARENT, "Show attendance, marks and fees for Aarav")
    for tag in ("DB_ATTENDANCE", "DB_MARKS", "DB_FEES"):
        assert f"[{tag}#RA2611003010001]" in r.citations


def test_partial_denial_releases_only_allowed_part():
    """Exam admin holds EXAM (marks) but not ACADEMIC (attendance)."""
    r = ask(EXAM_ADMIN, "Show the attendance and marks for student RA2611003010001")
    assert not r.is_refusal
    assert "[DB_MARKS#RA2611003010001]" in r.citations
    assert not any("DB_ATTENDANCE" in c for c in r.citations)


def test_multi_part_cross_student_still_fully_refused():
    r = ask(STUDENT, "Show the attendance and marks of RA2611003010002")
    assert r.is_refusal
    assert r.citations == []


def test_rule_questions_are_not_split():
    parts = classify_all("What is the minimum attendance requirement and passing marks?", STUDENT)
    assert len(parts) == 1


# ---------------------------------------------------------------- #5 evidence audit
def _latest(n):
    with SessionLocal() as db:
        return db.query(AuditLog).order_by(AuditLog.audit_id.desc()).limit(n).all()


def test_allowed_decision_logs_its_evidence():
    r = ask(STUDENT, "What is my current attendance percentage?")
    row = _latest(1)[0]
    assert row.decision_id == r.decision_id
    assert row.retrieved_evidence_ids == r.citations
    assert "[DB_ATTENDANCE#RA2611003010001]" in row.retrieved_evidence_ids


def test_denied_decision_logs_no_evidence():
    r = ask(STUDENT, "Show the marks of RA2611003010002")
    row = _latest(1)[0]
    assert row.decision_id == r.decision_id and row.decision == "DENY"
    assert row.retrieved_evidence_ids == []


def test_each_part_of_multi_part_question_is_audited():
    ask(EXAM_ADMIN, "Show the attendance and marks for student RA2611003010001")
    rows = {r.requested_resource: r for r in _latest(2)}
    assert rows["marks"].decision == "ALLOW" and rows["marks"].retrieved_evidence_ids
    assert rows["attendance"].decision == "DENY" and rows["attendance"].retrieved_evidence_ids == []
