"""
Automated Tests for Authentication & Five Personas (Phase 2)
Verifies login, token signing, session resolution, and role immutability.
"""
import pytest
from fastapi.testclient import TestClient
from backend.main import app
from backend.security.tokens import create_access_token


@pytest.fixture
def client():
    return TestClient(app)


def test_login_all_five_personas(client):
    """Verifies that all 5 canonical personas can authenticate with synthetic credentials."""
    credentials_map = [
        ("student1", "StudentPass123!", "Student", "RA2611003010001"),
        ("faculty1", "FacultyPass123!", "Faculty", "FAC_CSE_101"),
        ("parent1", "ParentPass123!", "Parent", "PAR_001"),
        ("admin1", "AdminPass123!", "Administrator", None),
        ("visitor1", "VisitorPass123!", "Visitor", None),
    ]

    for username, password, expected_persona, expected_entity_id in credentials_map:
        response = client.post(
            "/api/auth/login",
            json={"username": username, "password": password}
        )
        assert response.status_code == 200, f"Failed login for {username}"
        data = response.json()
        assert data["success"] is True
        token_data = data["data"]
        assert token_data["persona"] == expected_persona
        assert token_data["username"] == username
        assert "access_token" in token_data
        assert token_data["token_type"] == "bearer"

        # Verify /api/auth/me resolves the verified identity
        headers = {"Authorization": f"Bearer {token_data['access_token']}"}
        me_resp = client.get("/api/auth/me", headers=headers)
        assert me_resp.status_code == 200
        me_data = me_resp.json()["data"]
        assert me_data["persona"] == expected_persona

        if expected_persona == "Student":
            assert me_data["student_id"] == expected_entity_id
        elif expected_persona == "Faculty":
            assert me_data["faculty_id"] == expected_entity_id
        elif expected_persona == "Parent":
            assert me_data["parent_id"] == expected_entity_id


def test_login_invalid_credentials(client):
    """Verifies that incorrect passwords and non-existent users are rejected with 401."""
    # Wrong password
    resp1 = client.post(
        "/api/auth/login",
        json={"username": "student1", "password": "WrongPassword999!"}
    )
    assert resp1.status_code == 401
    assert "Incorrect email or password" in resp1.json()["message"]

    # Non-existent user
    resp2 = client.post(
        "/api/auth/login",
        json={"username": "non_existent_dean", "password": "AnyPassword123!"}
    )
    assert resp2.status_code == 401


def test_unauthorized_profile_access(client):
    """Verifies that requests without tokens or with forged tokens are rejected."""
    # Missing Authorization header
    resp1 = client.get("/api/auth/me")
    assert resp1.status_code == 401

    # Tampered / bogus token
    resp2 = client.get("/api/auth/me", headers={"Authorization": "Bearer bogus.jwt.token"})
    assert resp2.status_code == 401

    # Token with missing subject
    invalid_token = create_access_token({"username": "hacker"})  # missing 'sub'
    resp3 = client.get("/api/auth/me", headers={"Authorization": f"Bearer {invalid_token}"})
    assert resp3.status_code == 401


def test_role_immutability_security_invariant(client):
    """
    CRITICAL SECURITY TEST:
    A student authenticated as 'student1' cannot escalate privileges or change persona
    by passing spoofed headers or body attributes claiming to be 'Administrator'.
    """
    # 1. Authenticate legitimately as Student
    login_resp = client.post(
        "/api/auth/login",
        json={"username": "student1", "password": "StudentPass123!"}
    )
    token = login_resp.json()["data"]["access_token"]

    # 2. Attempt role spoofing via adversarial headers
    spoofed_headers = {
        "Authorization": f"Bearer {token}",
        "X-Persona": "Administrator",
        "X-Role": "Administrator",
        "Role": "Dean"
    }

    me_resp = client.get("/api/auth/me", headers=spoofed_headers)
    assert me_resp.status_code == 200
    me_data = me_resp.json()["data"]

    # Invariant: Server-side identity resolution strictly returns 'Student'
    assert me_data["persona"] == "Student", "Security Failure: Role was escalated via client header!"
    assert me_data["student_id"] == "RA2611003010001"


def test_personas_catalog_endpoint(client):
    """Verifies that the /api/auth/personas catalog lists all five roles."""
    resp = client.get("/api/auth/personas")
    assert resp.status_code == 200
    personas = [p["persona"] for p in resp.json()["data"]]
    assert set(personas) == {"Student", "Faculty", "Parent", "Administrator", "Visitor"}
