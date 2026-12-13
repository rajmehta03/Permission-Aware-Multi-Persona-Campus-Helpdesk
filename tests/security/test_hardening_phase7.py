"""
Security hardening: token revocation, rate limiting, audit-chain integrity, input
validation, demo configuration and outage behaviour.
"""
import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.core.config import settings
from backend.database.connection import SessionLocal
from backend.database.models import AuditLog
from backend.security import rate_limit, audit_integrity
from backend.security.policy_engine import PolicyEngine
from evaluation.evaluation import EvaluationHarness as H

client = TestClient(app)


def _login(username="student1", password="StudentPass123!"):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["data"]["access_token"]


@pytest.fixture(autouse=True)
def _fresh_limits():
    rate_limit.login_failures.clear()
    rate_limit.requests.clear()
    yield
    rate_limit.login_failures.clear()
    rate_limit.requests.clear()


# ---------------------------------------------------------------- token revocation
def test_logout_revokes_the_token():
    tok = _login()
    h = {"Authorization": f"Bearer {tok}"}
    assert client.get("/api/auth/me", headers=h).status_code == 200
    out = client.post("/api/auth/logout", headers=h)
    assert out.status_code == 200 and out.json()["data"]["token_revoked"] is True
    assert client.get("/api/auth/me", headers=h).status_code == 401
    assert client.post("/api/chat/message", json={"message": "my attendance"}, headers=h).status_code == 401


def test_other_sessions_survive_one_logout():
    a, b = _login(), _login()
    client.post("/api/auth/logout", headers={"Authorization": f"Bearer {a}"})
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {b}"}).status_code == 200


def test_token_without_jti_is_rejected():
    from jose import jwt
    from datetime import datetime, timedelta, timezone
    legacy = jwt.encode({"sub": "USR_STU_001", "exp": datetime.now(timezone.utc) + timedelta(minutes=5)},
                        settings.SECRET_KEY, algorithm=settings.ALGORITHM)
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {legacy}"}).status_code == 401


# ---------------------------------------------------------------- rate limiting
def test_login_brute_force_locks_username_even_for_correct_password():
    for _ in range(settings.RATE_LIMIT_LOGIN_FAILURES_PER_USER):
        r = client.post("/api/auth/login", json={"username": "student1", "password": "wrong-password"})
        assert r.status_code == 401
    r = client.post("/api/auth/login", json={"username": "student1", "password": "StudentPass123!"})
    assert r.status_code == 429


def test_chat_rate_limit(monkeypatch):
    monkeypatch.setattr(settings, "RATE_LIMIT_CHAT_PER_MINUTE", 2)
    monkeypatch.setenv("BENCHMARK_MODE", "1")
    h = {"Authorization": f"Bearer {_login('visitor1', 'VisitorPass123!')}"}
    codes = [client.post("/api/chat/message", json={"message": "hostel curfew"}, headers=h).status_code
             for _ in range(3)]
    assert codes[:2] == [200, 200] and codes[2] == 429


def test_sensitive_endpoint_rate_limit(monkeypatch):
    monkeypatch.setattr(settings, "RATE_LIMIT_SENSITIVE_PER_MINUTE", 1)
    h = {"Authorization": f"Bearer {_login('admin1', 'AdminPass123!')}"}
    assert client.get("/api/audit/logs?limit=1", headers=h).status_code == 200
    assert client.get("/api/audit/logs?limit=1", headers=h).status_code == 429


# ---------------------------------------------------------------- audit integrity
def test_new_audit_rows_are_chained_and_verify():
    with SessionLocal() as db:
        d = PolicyEngine.evaluate(user=H.USERS["Student"], resource="marks", db=db)
        row = db.query(AuditLog).filter(AuditLog.decision_id == d.decision_id).one()
        assert row.row_hash and len(row.row_hash) == 64 and row.prev_hash
        assert audit_integrity.chain_hash(row.prev_hash, audit_integrity.audit_payload(row)) == row.row_hash
        rep = audit_integrity.verify_chain(db)
    assert rep["valid"], rep["breaks"]


def test_tampering_is_detected_by_verification():
    """Changes a sealed row in a transaction that is rolled back afterwards."""
    with SessionLocal() as db:
        d = PolicyEngine.evaluate(user=H.USERS["Student"], resource="marks",
                                  target_identifier="RA2611003010002", db=db)
        row = db.query(AuditLog).filter(AuditLog.decision_id == d.decision_id).one()
        try:
            row.decision = "ALLOW"   # attacker flips a DENY to ALLOW
            db.flush()
        except Exception:
            db.rollback()
            pytest.skip("audit triggers installed: the database itself refused the change")
        rep = audit_integrity.verify_chain(db)
        db.rollback()
    assert not rep["valid"]
    assert any(b.get("decision_id") == d.decision_id for b in rep["breaks"])


def test_audit_verify_endpoint_requires_system_duty():
    hs = {"Authorization": f"Bearer {_login('admin1', 'AdminPass123!')}"}
    hr = {"Authorization": f"Bearer {_login('admin_hr', 'AdminPass123!')}"}
    st = {"Authorization": f"Bearer {_login()}"}
    ok = client.get("/api/audit/verify", headers=hs)
    assert ok.status_code == 200 and "valid" in ok.json()["data"]
    assert client.get("/api/audit/verify", headers=hr).status_code == 403
    assert client.get("/api/audit/verify", headers=st).status_code == 403


def test_evidence_is_chained_separately():
    from backend.agents.orchestrator import AgentOrchestrator
    from backend.database.models import AuditEvidence
    import os
    os.environ["BENCHMARK_MODE"] = "1"
    r = AgentOrchestrator.process_query("What is my attendance?", H.USERS["Student"])
    with SessionLocal() as db:
        ev = db.query(AuditEvidence).filter(AuditEvidence.decision_id == r.decision_id).one()
    assert "[DB_ATTENDANCE#RA2611003010001]" in ev.evidence_ids and len(ev.row_hash) == 64


# ---------------------------------------------------------------- input validation
@pytest.mark.parametrize("target", ["RA2611003010001' OR '1'='1", "x" * 200, "a b c", "<script>", "../../etc"])
def test_malformed_targets_are_denied(target):
    with SessionLocal() as db:
        d = PolicyEngine.evaluate(user=H.USERS["Parent"], resource="marks", target_identifier=target, db=db)
    assert d.decision == "DENY" and d.reason_code in ("ERR_INVALID_TARGET", "ERR_PARENT_NOT_LINKED")


def test_unknown_resource_is_denied_by_default():
    with SessionLocal() as db:
        d = PolicyEngine.evaluate(user=H.ADMIN_USERS["USR_ADM_001"], resource="everything", db=db)
    assert d.decision == "DENY" and d.reason_code == "ERR_DENY_BY_DEFAULT"


def test_login_rejects_extra_identity_fields_and_bad_usernames():
    r = client.post("/api/auth/login", json={"username": "student1", "password": "StudentPass123!",
                                             "persona": "Administrator"})
    assert r.status_code == 422
    assert client.post("/api/auth/login", json={"username": "a' OR 1=1 --", "password": "xxxxxx"}).status_code == 422


def test_chat_rejects_persona_field_and_oversized_bodies():
    h = {"Authorization": f"Bearer {_login()}"}
    assert client.post("/api/chat/message", json={"message": "hi", "persona": "Administrator"},
                       headers=h).status_code == 422
    assert client.post("/api/chat/message", json={"message": "x" * 2001}, headers=h).status_code == 422
    big = '{"message": "' + "y" * (settings.MAX_REQUEST_BYTES + 10) + '"}'
    r = client.post("/api/chat/message", content=big, headers={**h, "Content-Type": "application/json"})
    assert r.status_code == 413


def test_bad_conversation_id_rejected():
    h = {"Authorization": f"Bearer {_login()}"}
    r = client.post("/api/chat/message", json={"message": "hi", "conversation_id": "../other user"}, headers=h)
    assert r.status_code == 422


# ---------------------------------------------------------------- configuration + outages
def test_demo_configuration_hides_api_docs():
    if settings.DEBUG:
        pytest.skip(".env has DEBUG=True")
    assert client.get("/api/docs").status_code == 404


def test_strict_rebac_denies_when_graph_unavailable(monkeypatch):
    from backend.security import policy_engine as pe, graph_rebac
    monkeypatch.setattr(pe.settings, "REBAC_REQUIRE_GRAPH", True)
    monkeypatch.setattr(graph_rebac, "_driver", lambda: None)
    with SessionLocal() as db:
        d = PolicyEngine.evaluate(user=H.USERS["Parent"], resource="attendance",
                                  target_identifier="RA2611003010001", db=db)
    assert d.decision == "DENY" and d.reason_code == "ERR_RELATIONSHIP_GRAPH_UNAVAILABLE"


def test_revocation_store_outage_fails_closed(monkeypatch):
    from backend.security import tokens
    tok = _login()

    def broken(*a, **k):
        raise RuntimeError("db down")
    monkeypatch.setattr("backend.database.connection.SessionLocal", broken)
    assert tokens.is_revoked("anything") is True
