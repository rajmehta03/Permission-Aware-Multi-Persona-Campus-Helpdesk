"""
Security regression tests: vector-store access and Streamlit gating.
- /api/vector/* needs a token and takes the persona from it (no client-chosen persona).
- FACULTY_ONLY chunks never reach Student/Parent/Visitor.
- The Streamlit app talks to data only through the API and gates inspection tabs.
"""
import ast
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from backend.main import app
from backend.retrieval.vector_retriever import CampusVectorRetriever

FRONTEND = Path(__file__).resolve().parents[2] / "frontend" / "app.py"
PASSWORDS = {
    "student1": "StudentPass123!",
    "faculty1": "FacultyPass123!",
    "parent1": "ParentPass123!",
    "visitor1": "VisitorPass123!",
    "admin1": "AdminPass123!",
}
CIRCULAR_QUERY = "staff appraisal protocol API indicators"


@pytest.fixture(scope="module", autouse=True)
def indexed():
    CampusVectorRetriever.index_all_documents()


@pytest.fixture(scope="module")
def client():
    return TestClient(app)


def _headers(client, username):
    res = client.post("/api/auth/login", json={"username": username, "password": PASSWORDS[username]})
    return {"Authorization": f"Bearer {res.json()['data']['access_token']}"}


@pytest.mark.parametrize("method,url", [("post", "/api/vector/search"), ("get", "/api/vector/chunks")])
def test_vector_endpoints_require_auth(client, method, url):
    res = client.post(url, json={"query": "x"}) if method == "post" else client.get(url)
    assert res.status_code == 401


@pytest.mark.parametrize("username", ["student1", "parent1", "visitor1"])
def test_non_faculty_never_see_faculty_only_chunks(client, username):
    h = _headers(client, username)
    chunks = client.get("/api/vector/chunks", headers=h).json()["data"]
    assert chunks and all(c["visibility"] == "PUBLIC" for c in chunks)
    hits = client.post("/api/vector/search", json={"query": CIRCULAR_QUERY, "top_k": 6}, headers=h).json()["data"]
    assert all(r["visibility"] == "PUBLIC" for r in hits)


def test_client_supplied_persona_is_ignored(client):
    """A visitor sending persona=Faculty in the body still gets PUBLIC-only results."""
    h = _headers(client, "visitor1")
    res = client.post("/api/vector/search",
                      json={"query": CIRCULAR_QUERY, "top_k": 6, "persona": "Faculty", "caller_persona": "Faculty"},
                      headers=h)
    assert res.status_code == 200
    assert all(r["visibility"] == "PUBLIC" for r in res.json()["data"])


def test_faculty_can_see_faculty_only_chunks(client):
    chunks = client.get("/api/vector/chunks", headers=_headers(client, "faculty1")).json()["data"]
    assert any(c["visibility"] == "FACULTY_ONLY" for c in chunks)


# ---------------------------------------------------------------- frontend checks
FRONTEND_DIR = FRONTEND.parent
FRONTEND_FILES = sorted(FRONTEND_DIR.glob("*.py"))


def _src(name="app.py"):
    return (FRONTEND_DIR / name).read_text(encoding="utf-8")


def test_frontend_does_not_import_backend_code():
    """The UI must go through the API so server-side auth and policy always apply."""
    assert FRONTEND_FILES
    for f in FRONTEND_FILES:
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom):
                assert not (node.module or "").startswith("backend"), f"{f.name} imports {node.module}"
            if isinstance(node, ast.Import):
                assert not any(a.name.startswith("backend") for a in node.names), f.name


def test_frontend_has_no_persona_picker_or_stored_credentials():
    for f in FRONTEND_FILES:
        src = f.read_text(encoding="utf-8")
        assert "Select Requesting Persona" not in src and "caller_persona" not in src
        assert "PERSONA_PRESETS" not in src, f"{f.name} still has the demo identity switcher"
        for pw in ("StudentPass123!", "FacultyPass123!", "ParentPass123!", "AdminPass123!", "VisitorPass123!"):
            assert pw not in src, f"{f.name} contains a password"
    # Login sends only email + password; there is no role selector.
    app_src = _src()
    assert 'json={"email": email, "password": password, "expected_persona": choice}' in app_src
    assert "/api/auth/guest" in app_src
    # Exactly five persona choices, and the pills are gone.
    assert 'PERSONA_CHOICES = ["Student", "Faculty", "Parent", "Administrator", "Visitor (Guest)"]' in app_src
    assert "persona-pill" not in app_src


def test_frontend_gates_governance_and_explorers_to_system_admin():
    src = _src()
    assert 'u.get("persona") == "Administrator" and "SYSTEM" in (u.get("admin_duties") or [])' in src
    assert 'S.view == "governance" and is_system_admin()' in src
    # The technical explorers only exist in the governance module (reached only as above).
    assert "/api/data/database" not in src and "/api/data/graph" not in src
    assert "/api/data/database" in _src("governance_view.py")
