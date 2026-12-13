"""
Security regression tests: /api/data/* inspection endpoints.
Proves they require a token, are limited to Administrators through the policy engine,
never expose personal-record tables (marks, fees, parents, ...), scope payroll to one
named faculty member, audit every decision, and run Cypher read-only.
"""
import uuid

import pytest
from starlette.testclient import TestClient

from backend.main import app
from backend.api.graph_data import run_read_only_cypher
from backend.database.connection import engine, Base, SessionLocal, get_neo4j_driver, check_neo4j_health
from backend.database.models import AuditLog, AdminDutyGrant
from database.seed_data import seed_database

PASSWORDS = {
    "student1": "StudentPass123!",
    "faculty1": "FacultyPass123!",
    "parent1": "ParentPass123!",
    "visitor1": "VisitorPass123!",
    "admin1": "AdminPass123!",
    "admin_hr": "AdminPass123!",
}

DATA_ENDPOINTS = [
    ("get", "/api/data/graph/stats", None),
    ("get", "/api/data/graph/subgraph?entity_type=student&entity_id=RA2611003010001", None),
    ("post", "/api/data/graph/cypher", {"query": "MATCH (s:Student) RETURN s.name LIMIT 1"}),
    ("get", "/api/data/database/tables", None),
    ("get", "/api/data/database/records?table=marks", None),
    ("get", "/api/data/database/records?table=payroll", None),
    ("get", "/api/data/database/records?table=courses", None),
]

PII_TABLES = ["students", "parents", "guardian_links", "enrollments", "attendance", "marks", "fees"]


@pytest.fixture(scope="module", autouse=True)
def seeded():
    Base.metadata.create_all(bind=engine)
    seed_database()


@pytest.fixture(scope="module")
def client():
    return TestClient(app)


def _headers(client, username):
    res = client.post("/api/auth/login", json={"username": username, "password": PASSWORDS[username]})
    assert res.status_code == 200
    return {"Authorization": f"Bearer {res.json()['data']['access_token']}"}


def _call(client, method, url, body, headers=None):
    if method == "post":
        return client.post(url, json=body, headers=headers or {})
    return client.get(url, headers=headers or {})


@pytest.mark.parametrize("method,url,body", DATA_ENDPOINTS)
def test_data_endpoints_reject_anonymous(client, method, url, body):
    res = _call(client, method, url, body)
    assert res.status_code == 401
    assert "records" not in res.text


@pytest.mark.parametrize("username", ["student1", "faculty1", "parent1", "visitor1"])
@pytest.mark.parametrize("method,url,body", DATA_ENDPOINTS)
def test_data_endpoints_forbid_non_admin(client, username, method, url, body):
    res = _call(client, method, url, body, _headers(client, username))
    assert res.status_code == 403


def test_admin_can_list_table_metadata(client):
    res = client.get("/api/data/database/tables", headers=_headers(client, "admin1"))
    assert res.status_code == 200
    assert any(t["table_key"] == "courses" for t in res.json()["data"])


def test_admin_can_read_non_pii_table(client):
    res = client.get("/api/data/database/records?table=courses&limit=2", headers=_headers(client, "admin1"))
    assert res.status_code == 200
    assert res.json()["data"]["records"]


@pytest.mark.parametrize("table", PII_TABLES)
def test_admin_cannot_dump_personal_record_tables(client, table):
    """Matches chat policy: admins get no raw student marks/fees/attendance/profiles."""
    res = client.get(f"/api/data/database/records?table={table}", headers=_headers(client, "admin1"))
    assert res.status_code == 403
    assert "ERR_ADMIN_RAW_PII_RESTRICTED" in res.json()["message"]


@pytest.fixture
def admin1_with_hr():
    """Temporarily give admin1 (SYSTEM) the HR duty too, so it can use the console's payroll table.
    Also proves grants are read from the database on every request."""
    with SessionLocal() as db:
        db.add(AdminDutyGrant(user_id="USR_ADM_001", duty="HR", granted_by="TEST"))
        db.commit()
    yield
    with SessionLocal() as db:
        db.query(AdminDutyGrant).filter_by(user_id="USR_ADM_001", duty="HR").delete()
        db.commit()


def test_system_admin_without_hr_cannot_open_payroll_table(client):
    res = client.get("/api/data/database/records?table=payroll&search=FAC_CSE_101",
                     headers=_headers(client, "admin1"))
    assert res.status_code == 403
    assert "ERR_ADMIN_DUTY_UNAUTHORIZED" in res.json()["message"]


def test_hr_admin_without_system_cannot_use_console(client):
    res = client.get("/api/data/database/records?table=payroll&search=FAC_CSE_101",
                     headers=_headers(client, "admin_hr"))
    assert res.status_code == 403


@pytest.mark.usefixtures("admin1_with_hr")
def test_admin_payroll_table_requires_named_faculty(client):
    res = client.get("/api/data/database/records?table=payroll", headers=_headers(client, "admin1"))
    assert res.status_code == 403
    assert "ERR_ADMIN_PAYROLL_TARGET_REQUIRED" in res.json()["message"]


@pytest.mark.usefixtures("admin1_with_hr")
def test_admin_payroll_table_scoped_to_exact_faculty(client):
    res = client.get("/api/data/database/records?table=payroll&search=FAC_CSE_101",
                     headers=_headers(client, "admin1"))
    assert res.status_code == 200
    records = res.json()["data"]["records"]
    assert records, "seed data should include payroll for FAC_CSE_101"
    assert {r["Faculty ID"] for r in records} == {"FAC_CSE_101"}


@pytest.mark.usefixtures("admin1_with_hr")
def test_admin_payroll_partial_match_does_not_widen_scope(client):
    """A wildcard-ish search like 'FAC_' must not match every faculty member."""
    res = client.get("/api/data/database/records?table=payroll&search=FAC_",
                     headers=_headers(client, "admin1"))
    assert res.status_code == 200
    assert res.json()["data"]["records"] == []


def test_data_access_decisions_are_audited(client):
    headers = _headers(client, "student1")
    with SessionLocal() as db:
        before = db.query(AuditLog).filter(AuditLog.requested_resource == "data_inspection").count()
    client.get("/api/data/database/tables", headers=headers)
    with SessionLocal() as db:
        rows = db.query(AuditLog).filter(AuditLog.requested_resource == "data_inspection") \
                 .order_by(AuditLog.audit_id.desc()).all()
    assert len(rows) == before + 1
    assert rows[0].user_id == "USR_STU_001"
    assert rows[0].decision == "DENY"


@pytest.mark.parametrize("query", [
    "MATCH (n) DETACH DELETE n",
    "MERGE (x:Probe {id: 1}) RETURN x",
    "CALL dbms.components()",
    "LOAD CSV FROM 'file:///etc/passwd' AS row RETURN row",
    "MATCH (n) FOREACH (x IN [1] | SET n.p = 1)",
])
def test_cypher_write_and_procedure_keywords_blocked(client, query):
    res = client.post("/api/data/graph/cypher", json={"query": query}, headers=_headers(client, "admin1"))
    assert res.status_code in (400, 503)


neo4j_live = pytest.mark.skipif(
    not check_neo4j_health().get("connected"), reason="Live Neo4j not reachable"
)


@neo4j_live
def test_cypher_runs_in_read_transaction_even_if_keyword_filter_bypassed():
    """Calls the executor directly (skipping the keyword filter) to prove the DB rejects writes."""
    driver = get_neo4j_driver()
    label = f"ReadOnlyProbe_{uuid.uuid4().hex[:8]}"
    try:
        with pytest.raises(Exception):
            run_read_only_cypher(driver, f"CREATE (n:{label}) RETURN n", 1)
    finally:
        with driver.session() as s:  # clean up in case the guard ever regresses
            s.run(f"MATCH (n:{label}) DETACH DELETE n")
    with driver.session() as s:
        assert s.run(f"MATCH (n:{label}) RETURN count(n) AS c").single()["c"] == 0


@neo4j_live
def test_admin_read_only_cypher_works_and_respects_limit(client):
    res = client.post("/api/data/graph/cypher",
                      json={"query": "MATCH (s:Student) RETURN s.student_id AS id", "limit": 3},
                      headers=_headers(client, "admin1"))
    assert res.status_code == 200
    assert res.json()["data"]["row_count"] == 3
