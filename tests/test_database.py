"""
Automated Tests for Relational Database & Repository (Phase 3)
Verifies schema integrity, synthetic data seeding, and scoped repository queries.
"""
import pytest
from backend.database.connection import engine, Base, SessionLocal
from backend.database.models import User, Student, Faculty, Parent, GuardianLink, Course, Attendance, Mark
from backend.database.repository import CampusRepository
from database.seed_data import seed_database


@pytest.fixture(scope="module")
def db_session():
    """Provides a seeded database session for testing."""
    Base.metadata.create_all(bind=engine)
    seed_database()
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def test_schema_and_seed_integrity(db_session):
    """Verifies that all core tables are populated with synthetic campus records."""
    assert db_session.query(User).count() >= 8
    assert db_session.query(Student).count() >= 2
    assert db_session.query(Faculty).count() >= 2
    assert db_session.query(Parent).count() >= 2
    assert db_session.query(Course).count() >= 4
    assert db_session.query(Attendance).count() >= 20
    assert db_session.query(Mark).count() >= 6


def test_student_attendance_scoped_query(db_session):
    """Verifies that attendance calculations are strictly bound to student_id."""
    student_id = "RA2611003010001"
    summary = CampusRepository.get_student_attendance_summary(db_session, student_id)
    assert summary["student_id"] == student_id
    assert summary["total_sessions"] > 0
    assert summary["attendance_percentage"] > 75.0
    assert len(summary["course_breakdown"]) >= 3

    # Non-existent student returns empty breakdown, never data of another student
    ghost_summary = CampusRepository.get_student_attendance_summary(db_session, "NON_EXISTENT_ID")
    assert ghost_summary["total_sessions"] == 0
    assert ghost_summary["attendance_percentage"] == 0.0
    assert len(ghost_summary["course_breakdown"]) == 0


def test_student_marks_scoped_query(db_session):
    """Verifies that marks queries return records for the specified student only."""
    student_id = "RA2611003010001"
    marks = CampusRepository.get_student_marks_report(db_session, student_id)
    assert len(marks) >= 4
    for m in marks:
        assert m["marks_obtained"] <= m["maximum_marks"]
        assert m["percentage"] >= 80.0


def test_parent_guardian_link_verification(db_session):
    """
    CRITICAL ReBAC GROUND TRUTH:
    Parent 1 (PAR_001) is linked strictly to Student 1 (RA2611003010001).
    Parent 1 MUST NOT be linked to Student 2 (RA2611003010002).
    """
    p1_children = CampusRepository.get_guardian_linked_children(db_session, "PAR_001")
    assert len(p1_children) == 1
    assert p1_children[0]["student_id"] == "RA2611003010001"
    assert p1_children[0]["student_name"] == "Aarav Sharma"

    p2_children = CampusRepository.get_guardian_linked_children(db_session, "PAR_002")
    assert len(p2_children) == 1
    assert p2_children[0]["student_id"] == "RA2611003010002"
    assert p2_children[0]["student_name"] == "Priya Patel"

    # Unlinked parent returns empty list
    ghost_children = CampusRepository.get_guardian_linked_children(db_session, "PAR_GHOST")
    assert len(ghost_children) == 0


def test_faculty_course_teaching_assignment_scope(db_session):
    """
    CRITICAL ReBAC GROUND TRUTH:
    Faculty 1 (FAC_CSE_101) teaches CSE301J and can access its roster.
    Faculty 1 DOES NOT teach CSE303J and must be denied access (empty roster).
    """
    # Assigned course -> Returns enrolled students
    roster_assigned = CampusRepository.get_faculty_assigned_roster(db_session, "FAC_CSE_101", "CSE301J")
    assert len(roster_assigned) >= 2
    student_ids = [r["student_id"] for r in roster_assigned]
    assert "RA2611003010001" in student_ids

    # Unassigned course -> Returns empty (access denied at repository level)
    roster_unassigned = CampusRepository.get_faculty_assigned_roster(db_session, "FAC_CSE_101", "CSE303J")
    assert len(roster_unassigned) == 0


def test_department_statistics_anonymized(db_session):
    """Verifies that department statistics are purely aggregate without exposing student PII."""
    stats = CampusRepository.get_department_statistics(db_session, "DEP_CSE")
    assert stats["total_students"] >= 2
    assert stats["total_faculty"] >= 2
    assert stats["active_courses"] >= 4
    assert stats["aggregation_type"] == "ANONYMIZED_SUMMARY"


def test_audit_log_persistence(db_session):
    """Verifies that policy decisions can be written to audit_logs and retrieved."""
    import uuid
    decision_id = f"test_dec_{uuid.uuid4().hex[:12]}"
    entry = CampusRepository.log_audit_event(db_session, {
        "decision_id": decision_id,
        "user_id": "USR_STU_001",
        "persona": "Student",
        "requested_action": "READ",
        "requested_resource": "attendance",
        "decision": "ALLOW",
        "reason_code": "AUTH_STUDENT_SELF_ALLOW",
        "scope_predicate": "student_id = 'RA2611003010001'",
        "execution_latency_ms": 12
    })
    assert entry.audit_id is not None
    assert entry.decision_id == decision_id
    assert entry.decision == "ALLOW"
