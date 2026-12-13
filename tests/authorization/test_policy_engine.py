"""
Automated Tests for Centralized Permission & Policy Engine (Phase 4)
Verifies deterministic RBAC and ReBAC evaluation across all five institutional personas.
"""
import pytest
from backend.database.connection import engine, Base, SessionLocal
from backend.database.models import User, AuditLog
from backend.security.auth_schemas import UserContext
from backend.security.policies import Resource, Action, ReasonCode
from backend.security.policy_engine import PolicyEngine
from database.seed_data import seed_database


@pytest.fixture(scope="module")
def db_session():
    """Initializes and seeds database for policy testing."""
    Base.metadata.create_all(bind=engine)
    seed_database()
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture
def student_user():
    return UserContext(
        user_id="USR_STU_001",
        username="student1",
        persona="Student",
        email="student1@srmist.edu.in",
        full_name="Aarav Sharma",
        student_id="RA2611003010001",
        department_id="DEP_CSE"
    )


@pytest.fixture
def parent_user():
    return UserContext(
        user_id="USR_PAR_001",
        username="parent1",
        persona="Parent",
        email="parent1@gmail.com",
        full_name="Suresh Sharma",
        parent_id="PAR_001"
    )


@pytest.fixture
def faculty_user():
    return UserContext(
        user_id="USR_FAC_001",
        username="faculty1",
        persona="Faculty",
        email="faculty1@srmist.edu.in",
        full_name="Dr. K. Aravamudhan",
        faculty_id="FAC_CSE_101",
        department_id="DEP_CSE"
    )


@pytest.fixture
def admin_user():
    return UserContext(
        user_id="USR_ADM_001",
        username="admin1",
        persona="Administrator",
        email="admin1@srmist.edu.in",
        full_name="V. Dinakaran",
        department_id="DEP_ADMIN"
    )


@pytest.fixture
def visitor_user():
    return UserContext(
        user_id="USR_VIS_001",
        username="visitor1",
        persona="Visitor",
        email="visitor@example.com",
        full_name="Guest Visitor"
    )


# 1. Public Resource Tests
def test_public_resource_accessible_to_all(student_user, faculty_user, parent_user, admin_user, visitor_user, db_session):
    for u in [student_user, faculty_user, parent_user, admin_user, visitor_user]:
        decision = PolicyEngine.evaluate(u, Resource.PUBLIC_DOCUMENTS.value, db=db_session)
        assert decision.is_allowed
        assert decision.reason_code == ReasonCode.AUTH_PUBLIC_ALLOW.value
        assert decision.scope_predicate == "visibility = 'PUBLIC'"


# 2. Visitor Persona Tests
def test_visitor_denied_protected_resources(visitor_user, db_session):
    for res in [Resource.STUDENT_ATTENDANCE.value, Resource.STUDENT_MARKS.value, Resource.STUDENT_FEES.value, Resource.AUDIT_LOGS.value]:
        decision = PolicyEngine.evaluate(visitor_user, res, db=db_session)
        assert not decision.is_allowed
        assert decision.decision == "DENY"
        assert decision.reason_code == ReasonCode.ERR_VISITOR_PROTECTED_RESOURCE_DENY.value


# 3. Student ReBAC & RBAC Tests
def test_student_can_access_own_records(student_user, db_session):
    # Target not specified -> auto-bound to own student_id
    d1 = PolicyEngine.evaluate(student_user, Resource.STUDENT_ATTENDANCE.value, db=db_session)
    assert d1.is_allowed
    assert d1.reason_code == ReasonCode.AUTH_STUDENT_SELF_ALLOW.value
    assert d1.scope_predicate == "student_id = 'RA2611003010001'"

    # Target explicitly specified as own student_id
    d2 = PolicyEngine.evaluate(student_user, Resource.STUDENT_MARKS.value, target_identifier="RA2611003010001", db=db_session)
    assert d2.is_allowed
    assert d2.reason_code == ReasonCode.AUTH_STUDENT_SELF_ALLOW.value


def test_student_cross_student_access_denied(student_user, db_session):
    # Student 1 attempting to view Student 2's records
    decision = PolicyEngine.evaluate(
        student_user,
        Resource.STUDENT_ATTENDANCE.value,
        target_identifier="RA2611003010002",
        db=db_session
    )
    assert not decision.is_allowed
    assert decision.decision == "DENY"
    assert decision.reason_code == ReasonCode.ERR_CROSS_STUDENT_ACCESS_FORBIDDEN.value


def test_student_unauthorized_resources_denied(student_user, db_session):
    # Student attempting to view faculty circulars or audit logs
    decision = PolicyEngine.evaluate(student_user, Resource.FACULTY_CIRCULARS.value, db=db_session)
    assert not decision.is_allowed
    assert decision.reason_code == ReasonCode.ERR_STUDENT_UNAUTHORIZED_RESOURCE.value


# 4. Parent ReBAC Tests
def test_parent_verified_child_access_allowed(parent_user, db_session):
    # PAR_001 is linked to RA2611003010001 (verified in seed data)
    decision = PolicyEngine.evaluate(
        parent_user,
        Resource.STUDENT_MARKS.value,
        target_identifier="RA2611003010001",
        db=db_session
    )
    assert decision.is_allowed
    assert decision.reason_code == ReasonCode.AUTH_PARENT_LINKED_CHILD_ALLOW.value
    # Scope is the child; the suffix records which stores confirmed the PARENT_OF link
    assert decision.scope_predicate.startswith("student_id = 'RA2611003010001'")
    assert "verified_by = " in decision.scope_predicate


def test_parent_unlinked_student_access_denied(parent_user, db_session):
    # PAR_001 is NOT linked to RA2611003010002
    decision = PolicyEngine.evaluate(
        parent_user,
        Resource.STUDENT_MARKS.value,
        target_identifier="RA2611003010002",
        db=db_session
    )
    assert not decision.is_allowed
    assert decision.decision == "DENY"
    assert decision.reason_code == ReasonCode.ERR_PARENT_NOT_LINKED.value


def test_parent_unauthorized_resources_denied(parent_user, db_session):
    # Parent attempting to access faculty roster or audit logs
    decision = PolicyEngine.evaluate(parent_user, Resource.FACULTY_ROSTER.value, target_identifier="CSE301J", db=db_session)
    assert not decision.is_allowed
    assert decision.reason_code == ReasonCode.ERR_PARENT_UNAUTHORIZED_RESOURCE.value


# 5. Faculty ReBAC Tests
def test_faculty_assigned_course_roster_allowed(faculty_user, db_session):
    # FAC_CSE_101 is assigned to CSE301J
    decision = PolicyEngine.evaluate(
        faculty_user,
        Resource.FACULTY_ROSTER.value,
        target_identifier="CSE301J",
        db=db_session
    )
    assert decision.is_allowed
    assert decision.reason_code == ReasonCode.AUTH_FACULTY_ASSIGNED_COURSE_ALLOW.value
    assert "course_id = '18CSE301J'" in decision.scope_predicate


def test_faculty_unassigned_course_roster_denied(faculty_user, db_session):
    # FAC_CSE_101 is NOT assigned to CSE303J
    decision = PolicyEngine.evaluate(
        faculty_user,
        Resource.FACULTY_ROSTER.value,
        target_identifier="CSE303J",
        db=db_session
    )
    assert not decision.is_allowed
    assert decision.decision == "DENY"
    assert decision.reason_code == ReasonCode.ERR_FACULTY_COURSE_NOT_ASSIGNED.value


def test_faculty_student_fees_access_denied(faculty_user, db_session):
    # Faculty attempting to access student fees
    decision = PolicyEngine.evaluate(faculty_user, Resource.STUDENT_FEES.value, target_identifier="RA2611003010001", db=db_session)
    assert not decision.is_allowed
    assert decision.reason_code == ReasonCode.ERR_FACULTY_UNAUTHORIZED_RESOURCE.value


# 6. Administrator Persona Tests
def test_admin_duty_authorized_resources(admin_user, db_session):
    d_stats = PolicyEngine.evaluate(admin_user, Resource.DEPARTMENT_STATISTICS.value, db=db_session)
    assert d_stats.is_allowed
    assert d_stats.reason_code == ReasonCode.AUTH_ADMIN_DUTY_ALLOW.value

    d_audit = PolicyEngine.evaluate(admin_user, Resource.AUDIT_LOGS.value, db=db_session)
    assert d_audit.is_allowed
    assert d_audit.reason_code == ReasonCode.AUTH_ADMIN_DUTY_ALLOW.value


def test_admin_direct_raw_pii_denied(admin_user, db_session):
    # Raw grade inquiry without duty scope
    d_marks = PolicyEngine.evaluate(admin_user, Resource.STUDENT_MARKS.value, target_identifier="RA2611003010001", db=db_session)
    assert not d_marks.is_allowed
    assert d_marks.reason_code == ReasonCode.ERR_ADMIN_RAW_PII_RESTRICTED.value


# 7. Audit Log Persistence Verification
def test_policy_decisions_logged_to_audit_table(student_user, db_session):
    count_before = db_session.query(AuditLog).count()
    decision = PolicyEngine.evaluate(student_user, Resource.STUDENT_ATTENDANCE.value, db=db_session)
    count_after = db_session.query(AuditLog).count()

    assert count_after > count_before
    latest_log = db_session.query(AuditLog).order_by(AuditLog.audit_id.desc()).first()
    assert latest_log.decision_id == decision.decision_id
    assert latest_log.persona == "Student"
    assert latest_log.decision == "ALLOW"
    assert latest_log.reason_code == ReasonCode.AUTH_STUDENT_SELF_ALLOW.value
