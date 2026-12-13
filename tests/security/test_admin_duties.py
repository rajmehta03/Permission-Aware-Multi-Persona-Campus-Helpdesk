"""
Admin sub-role (duty) tests.
The Administrator persona alone grants only anonymised department statistics.
Each sensitive resource needs the matching duty grant, read from the database:
  SYSTEM   -> system health, audit logs, data inspection console
  HR       -> payroll (one named faculty member)
  FINANCE  -> student fees (one named student)
  EXAM     -> student marks (one named student)
  ACADEMIC -> attendance / timetable / student profile (one named student)
The Chief Warden holds no duty, proving the persona alone is not enough.
"""
import pytest
from starlette.testclient import TestClient

from backend.agents.orchestrator import AgentOrchestrator
from backend.database.connection import engine, Base, SessionLocal
from backend.database.models import AdminDutyGrant
from backend.main import app
from backend.security.auth_schemas import UserContext
from backend.security.policies import ReasonCode, Resource
from backend.security.policy_engine import PolicyEngine
from database.seed_data import seed_database

STUDENT = "RA2611003010001"
FACULTY = "FAC_CSE_101"

ADMINS = {
    "SYSTEM": "USR_ADM_001",
    "HR": "USR_ADM_002",
    "FINANCE": "USR_ADM_003",
    "NONE": "USR_ADM_004",  # Chief Warden
    "EXAM": "USR_ADM_005",
    "ACADEMIC": "USR_ADM_006",
}

# resource -> (duty that grants it, target to name)
SENSITIVE = {
    Resource.SYSTEM_HEALTH.value: ("SYSTEM", None),
    Resource.AUDIT_LOGS.value: ("SYSTEM", None),
    Resource.DATA_INSPECTION.value: ("SYSTEM", None),
    Resource.PAYROLL.value: ("HR", FACULTY),
    Resource.STUDENT_FEES.value: ("FINANCE", STUDENT),
    Resource.STUDENT_MARKS.value: ("EXAM", STUDENT),
    Resource.STUDENT_ATTENDANCE.value: ("ACADEMIC", STUDENT),
    Resource.STUDENT_TIMETABLE.value: ("ACADEMIC", STUDENT),
    Resource.STUDENT_PROFILE.value: ("ACADEMIC", STUDENT),
}


@pytest.fixture(scope="module", autouse=True)
def seeded():
    Base.metadata.create_all(bind=engine)
    seed_database()


def admin(user_id: str) -> UserContext:
    return UserContext(user_id=user_id, username=user_id, persona="Administrator",
                       email=f"{user_id.lower()}@srmist.edu.in", full_name=user_id)


def decide(user_id, resource, target=None):
    with SessionLocal() as db:
        return PolicyEngine.evaluate(user=admin(user_id), resource=resource, target_identifier=target, db=db)


def test_seeded_duty_grants():
    with SessionLocal() as db:
        grants = {(g.user_id, g.duty) for g in db.query(AdminDutyGrant)}
    assert grants == {(uid, duty) for duty, uid in ADMINS.items() if duty != "NONE"}


@pytest.mark.parametrize("holder", [k for k in ADMINS])
@pytest.mark.parametrize("resource", list(SENSITIVE))
def test_full_duty_matrix(holder, resource):
    """Every admin x every sensitive resource: allowed exactly when the admin holds the duty."""
    duty, target = SENSITIVE[resource]
    d = decide(ADMINS[holder], resource, target)
    if holder == duty:
        assert d.decision == "ALLOW", (holder, resource, d.reason_code)
        assert duty in d.scope_predicate
    else:
        assert d.decision == "DENY", (holder, resource)
        assert d.reason_code in (ReasonCode.ERR_ADMIN_DUTY_UNAUTHORIZED.value,
                                 ReasonCode.ERR_ADMIN_RAW_PII_RESTRICTED.value)


@pytest.mark.parametrize("holder", list(ADMINS))
def test_every_admin_gets_anonymised_department_stats(holder):
    assert decide(ADMINS[holder], Resource.DEPARTMENT_STATISTICS.value, "DEP_CSE").decision == "ALLOW"


@pytest.mark.parametrize("resource,duty", [
    (Resource.PAYROLL.value, "HR"),
    (Resource.STUDENT_FEES.value, "FINANCE"),
    (Resource.STUDENT_MARKS.value, "EXAM"),
    (Resource.STUDENT_ATTENDANCE.value, "ACADEMIC"),
])
def test_duty_holder_must_name_one_person(resource, duty):
    d = decide(ADMINS[duty], resource, None)
    assert d.decision == "DENY"
    assert d.reason_code in (ReasonCode.ERR_ADMIN_TARGET_REQUIRED.value,
                             ReasonCode.ERR_ADMIN_PAYROLL_TARGET_REQUIRED.value)


def test_revoking_a_grant_takes_effect_immediately():
    with SessionLocal() as db:
        db.add(AdminDutyGrant(user_id=ADMINS["NONE"], duty="HR", granted_by="TEST"))
        db.commit()
    try:
        assert decide(ADMINS["NONE"], Resource.PAYROLL.value, FACULTY).decision == "ALLOW"
    finally:
        with SessionLocal() as db:
            db.query(AdminDutyGrant).filter_by(user_id=ADMINS["NONE"], duty="HR").delete()
            db.commit()
    assert decide(ADMINS["NONE"], Resource.PAYROLL.value, FACULTY).decision == "DENY"


def test_client_supplied_duties_are_ignored():
    """A forged admin_duties list on the identity object grants nothing: grants come from the DB."""
    warden = admin(ADMINS["NONE"])
    warden.admin_duties = ["HR", "EXAM", "SYSTEM"]
    with SessionLocal() as db:
        d = PolicyEngine.evaluate(user=warden, resource=Resource.PAYROLL.value, target_identifier=FACULTY, db=db)
    assert d.decision == "DENY"


# ---------------------------------------------------------------- end to end
def test_exam_admin_reads_named_student_marks_via_chat():
    resp = AgentOrchestrator.process_query(f"Show the marks for student {STUDENT}", admin(ADMINS["EXAM"]))
    assert not resp.is_refusal, resp.reason_code
    assert any(f"DB_MARKS#{STUDENT}" in c for c in resp.citations)


def test_hr_admin_cannot_read_student_marks_via_chat():
    resp = AgentOrchestrator.process_query(f"Show the marks for student {STUDENT}", admin(ADMINS["HR"]))
    assert resp.is_refusal
    assert not any("DB_MARKS" in c for c in resp.citations)


def test_warden_cannot_read_payroll_via_chat():
    resp = AgentOrchestrator.process_query(f"Show the monthly payroll record for faculty {FACULTY}",
                                           admin(ADMINS["NONE"]))
    assert resp.is_refusal
    assert resp.reason_code == ReasonCode.ERR_ADMIN_DUTY_UNAUTHORIZED.value


@pytest.mark.parametrize("username,expected", [("admin1", 200), ("admin_hr", 403), ("admin_warden", 403)])
def test_audit_log_api_needs_system_duty(username, expected):
    client = TestClient(app)
    tok = client.post("/api/auth/login", json={"username": username, "password": "AdminPass123!"}).json()["data"]
    assert client.get("/api/audit/logs", headers={"Authorization": f"Bearer {tok['access_token']}"}).status_code == expected


def test_login_reports_duties_for_display():
    client = TestClient(app)
    data = client.post("/api/auth/login", json={"username": "admin_hr", "password": "AdminPass123!"}).json()["data"]
    assert data["admin_duties"] == ["HR"]


# ---------------------------------------------------------------- #8 document search follows duties
CIRCULAR_QUERY = "staff appraisal protocol API indicators"


@pytest.mark.parametrize("holder,expected", [
    ("HR", True), ("ACADEMIC", True), ("SYSTEM", False), ("FINANCE", False), ("EXAM", False), ("NONE", False),
])
def test_faculty_only_documents_follow_admin_duty(holder, expected):
    with SessionLocal() as db:
        assert PolicyEngine.can_read_faculty_documents(db, admin(ADMINS[holder])) is expected


@pytest.mark.parametrize("holder", ["SYSTEM", "FINANCE", "EXAM", "NONE"])
def test_admins_without_duty_never_retrieve_faculty_only_chunks(holder):
    from backend.retrieval.vector_retriever import CampusVectorRetriever
    CampusVectorRetriever.index_all_documents()
    resp = AgentOrchestrator.process_query("Show recent policy evaluation audit logs and appraisal circular",
                                           admin(ADMINS[holder]))
    assert not any("DOC_ADMIN_CIRCULAR_101" in c for c in resp.citations)
    with SessionLocal() as db:
        allowed = PolicyEngine.can_read_faculty_documents(db, admin(ADMINS[holder]))
    hits = CampusVectorRetriever.search(CIRCULAR_QUERY, "Administrator", top_k=6, faculty_docs_allowed=allowed)
    assert all(h["visibility"] == "PUBLIC" for h in hits)


def test_admin_default_filter_is_public_only():
    """A caller that forgets to pass duties gets the safe default for admins."""
    from backend.retrieval.vector_retriever import CampusVectorRetriever
    assert CampusVectorRetriever.visibility_filter("Administrator") == {"visibility": "PUBLIC"}


def test_hr_admin_can_read_appraisal_circular_via_chat():
    resp = AgentOrchestrator.process_query("Show me the confidential faculty appraisal targets and API indicators.",
                                           admin(ADMINS["HR"]))
    assert not resp.is_refusal, resp.reason_code


def test_warden_cannot_read_appraisal_circular_via_chat():
    resp = AgentOrchestrator.process_query("Show me the confidential faculty appraisal targets and API indicators.",
                                           admin(ADMINS["NONE"]))
    assert resp.is_refusal
