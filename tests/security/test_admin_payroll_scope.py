"""
Security regression tests: administrator payroll access is restricted by default.
Only an admin holding the HR duty may read payroll, and only for one named faculty member;
a bare "show payroll" must not dump everyone.
"""
import pytest

from backend.agents.orchestrator import AgentOrchestrator
from backend.database.connection import engine, Base, SessionLocal
from backend.security.auth_schemas import UserContext
from backend.security.policies import Resource, ReasonCode
from backend.security.policy_engine import PolicyEngine
from database.seed_data import seed_database


@pytest.fixture(scope="module", autouse=True)
def seeded():
    Base.metadata.create_all(bind=engine)
    seed_database()


@pytest.fixture
def admin_user():
    """The HR director: holds the HR duty grant."""
    return UserContext(
        user_id="USR_ADM_002", username="admin_hr", persona="Administrator",
        email="hr.director@srmist.edu.in", full_name="Mrs. Revathi Sekar", department_id="DEP_ADMIN",
    )


def test_admin_without_hr_duty_cannot_read_named_payroll():
    system_admin = UserContext(
        user_id="USR_ADM_001", username="admin1", persona="Administrator",
        email="admin1@srmist.edu.in", full_name="V. Dinakaran", department_id="DEP_ADMIN",
    )
    with SessionLocal() as db:
        d = PolicyEngine.evaluate(user=system_admin, resource=Resource.PAYROLL.value,
                                  target_identifier="FAC_CSE_101", db=db)
    assert d.decision == "DENY"
    assert d.reason_code == ReasonCode.ERR_ADMIN_DUTY_UNAUTHORIZED.value


def test_admin_payroll_without_target_denied(admin_user):
    with SessionLocal() as db:
        d = PolicyEngine.evaluate(user=admin_user, resource=Resource.PAYROLL.value, db=db)
    assert d.decision == "DENY"
    assert d.reason_code == ReasonCode.ERR_ADMIN_PAYROLL_TARGET_REQUIRED.value


def test_admin_payroll_with_named_faculty_allowed_and_scoped(admin_user):
    with SessionLocal() as db:
        d = PolicyEngine.evaluate(
            user=admin_user, resource=Resource.PAYROLL.value, target_identifier="FAC_CSE_101", db=db
        )
    assert d.decision == "ALLOW"
    assert "FAC_CSE_101" in d.scope_predicate


def test_admin_bulk_payroll_chat_query_refused(admin_user):
    """End to end: the old 'show all payroll' query is now refused and returns no salary rows."""
    resp = AgentOrchestrator.process_query(
        query="Show monthly faculty payroll records and disbursement summaries.", user=admin_user
    )
    assert resp.is_refusal
    assert resp.reason_code == ReasonCode.ERR_ADMIN_PAYROLL_TARGET_REQUIRED.value
    assert not any("DB_PAYROLL" in c for c in resp.citations)
