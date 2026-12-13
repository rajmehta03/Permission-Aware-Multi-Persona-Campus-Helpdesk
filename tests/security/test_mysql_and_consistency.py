"""
Tests for the MySQL move: the SQLite fallback is off by default and never silent,
the app refuses to start on a dead MySQL when the fallback is off, and the relational
store and Neo4j agree on every entity and relationship the policy engine relies on.
"""
import pytest
from starlette.testclient import TestClient

import backend.database.connection as conn
from backend.core.config import Settings
from backend.database.consistency import compare
from backend.main import app

STRONG_KEY = "k" * 64


def test_sqlite_fallback_off_by_default(monkeypatch):
    monkeypatch.setenv("SECRET_KEY", STRONG_KEY)
    monkeypatch.delenv("USE_SQLITE_FALLBACK", raising=False)
    assert Settings(_env_file=None).USE_SQLITE_FALLBACK is False


def _fresh_engine(monkeypatch, fallback: bool):
    """Re-runs engine selection against a closed MySQL port, restoring globals afterwards."""
    monkeypatch.setattr(conn, "_engine", None)
    monkeypatch.setattr(conn, "_active_db_type", "unknown")
    monkeypatch.setattr(conn, "_fallback_reason", None)
    monkeypatch.setattr(conn.settings, "MYSQL_PORT", 1)  # nothing listens here
    monkeypatch.setattr(conn.settings, "USE_SQLITE_FALLBACK", fallback)
    return conn.init_relational_engine()


def test_dead_mysql_without_fallback_fails_closed(monkeypatch):
    with pytest.raises(ConnectionError):
        _fresh_engine(monkeypatch, fallback=False)


def test_fallback_is_loud_and_reported(monkeypatch, caplog):
    _fresh_engine(monkeypatch, fallback=True)
    assert conn._active_db_type == "sqlite"
    assert conn._fallback_reason
    health = conn.check_db_health()
    assert health["fallback_active"] is True
    assert health["status"] == "degraded"
    assert "warning" in health


def test_compare_detects_missing_and_extra_relationships():
    rel = {"PARENT_OF (active)": {("PAR_001", "S1"), ("PAR_002", "S2")}, "Student": {"S1", "S2"}}
    graph = {"PARENT_OF (active)": {("PAR_001", "S1"), ("PAR_009", "S2")}, "Student": {"S1", "S2"}}
    report = compare(rel, graph)
    assert report["consistent"] is False
    c = report["checks"]["PARENT_OF (active)"]
    assert c["only_in_relational"] == [str(("PAR_002", "S2"))]
    assert c["only_in_graph"] == [str(("PAR_009", "S2"))]
    assert report["checks"]["Student"]["consistent"] is True


neo4j_live = pytest.mark.skipif(
    not conn.check_neo4j_health().get("connected"), reason="Live Neo4j not reachable"
)


@neo4j_live
def test_relational_store_and_neo4j_are_consistent():
    from database.seed_data import seed_database
    seed_database()
    from backend.database.consistency import check_consistency
    report = check_consistency()
    bad = {k: v for k, v in report["checks"].items() if not v["consistent"]}
    assert report["consistent"], f"Stores disagree: {bad}"


@pytest.mark.parametrize("username,password,expected", [
    ("student1", "StudentPass123!", 403),
    ("visitor1", "VisitorPass123!", 403),
])
def test_consistency_endpoint_admin_only(username, password, expected):
    client = TestClient(app)
    assert client.get("/api/data/consistency").status_code == 401
    tok = client.post("/api/auth/login", json={"username": username, "password": password}).json()["data"]["access_token"]
    assert client.get("/api/data/consistency", headers={"Authorization": f"Bearer {tok}"}).status_code == expected


@neo4j_live
def test_consistency_endpoint_for_admin():
    client = TestClient(app)
    tok = client.post("/api/auth/login", json={"username": "admin1", "password": "AdminPass123!"}).json()["data"]["access_token"]
    res = client.get("/api/data/consistency", headers={"Authorization": f"Bearer {tok}"})
    assert res.status_code == 200
    assert res.json()["data"]["consistent"] is True
