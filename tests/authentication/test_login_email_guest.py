"""
Email + password login, guest sessions, password change / administrator-assisted reset,
and session invalidation. Runs against the live database (MySQL in the demo setup).
"""
import time

import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.database.connection import SessionLocal
from backend.database.models import User, PasswordResetRequest
from backend.security.passwords import hash_password, verify_password
from backend.security.tokens import create_access_token

PERSONA_LOGINS = [
    ("student1@srmist.edu.in", "StudentPass123!", "Student"),
    ("faculty1@srmist.edu.in", "FacultyPass123!", "Faculty"),
    ("parent1@gmail.com", "ParentPass123!", "Parent"),
    ("admin1@srmist.edu.in", "AdminPass123!", "Administrator"),
]
SPARE = "student120@srmist.edu.in"  # account used for password-change tests (restored after)


@pytest.fixture
def client():
    return TestClient(app)


def _login(client, email, password):
    return client.post("/api/auth/login", json={"email": email, "password": password})


@pytest.mark.parametrize("email,password,persona", PERSONA_LOGINS)
def test_email_login_resolves_persona_from_database(client, email, password, persona):
    r = _login(client, email, password)
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["persona"] == persona and data["email"] == email and data["is_guest"] is False
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {data['access_token']}"}).json()["data"]
    assert me["persona"] == persona


def test_email_login_is_case_insensitive(client):
    assert _login(client, "Student1@SRMIST.edu.in", "StudentPass123!").status_code == 200


def test_login_cannot_claim_a_persona(client):
    r = client.post("/api/auth/login", json={"email": "student1@srmist.edu.in", "password": "StudentPass123!",
                                             "persona": "Administrator"})
    assert r.status_code == 422


def test_login_needs_exactly_one_identifier(client):
    assert client.post("/api/auth/login", json={"password": "StudentPass123!"}).status_code == 422
    assert client.post("/api/auth/login", json={"email": "student1@srmist.edu.in", "username": "student1",
                                                "password": "StudentPass123!"}).status_code == 422


def test_wrong_password_and_unknown_email_get_the_same_message(client):
    a = _login(client, "student1@srmist.edu.in", "WrongPassword9!")
    b = _login(client, "nobody.here@srmist.edu.in", "WrongPassword9!")
    assert a.status_code == b.status_code == 401
    assert a.json()["message"] == b.json()["message"] == "Incorrect email or password."


def test_login_response_never_contains_password_hash(client):
    body = _login(client, "student1@srmist.edu.in", "StudentPass123!").text
    assert "$2b$" not in body and "password_hash" not in body


def test_guest_session_is_visitor_with_public_scope(client):
    r = client.post("/api/auth/guest")
    assert r.status_code == 200
    data = r.json()["data"]
    assert data["persona"] == "Visitor" and data["is_guest"] is True and data["user_id"].startswith("GUEST_")
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {data['access_token']}"}).json()["data"]
    assert me["persona"] == "Visitor" and me["scopes"] == ["public_info"] and me["is_guest"] is True


def test_two_guest_sessions_have_different_identities(client):
    a = client.post("/api/auth/guest").json()["data"]["user_id"]
    b = client.post("/api/auth/guest").json()["data"]["user_id"]
    assert a != b


def test_forged_guest_claim_cannot_impersonate_a_user(client):
    # A guest-flagged token whose subject is a real user id is rejected (needs the signing key anyway).
    tok = create_access_token({"sub": "USR_ADM_001", "guest": True})
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {tok}"}).status_code == 401
    # A non-guest token with a guest subject is rejected too.
    tok2 = create_access_token({"sub": "GUEST_" + "a" * 32})
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {tok2}"}).status_code == 401


def test_guest_cannot_change_password(client):
    tok = client.post("/api/auth/guest").json()["data"]["access_token"]
    r = client.post("/api/auth/change-password", headers={"Authorization": f"Bearer {tok}"},
                    json={"current_password": "x", "new_password": "Whatever-Pass1!"})
    assert r.status_code == 403


def test_logout_revokes_token(client):
    tok = _login(client, "student1@srmist.edu.in", "StudentPass123!").json()["data"]["access_token"]
    h = {"Authorization": f"Bearer {tok}"}
    assert client.post("/api/auth/logout", headers=h).status_code == 200
    assert client.get("/api/auth/me", headers=h).status_code == 401


@pytest.fixture
def spare_account():
    with SessionLocal() as db:
        row = db.query(User).filter(User.email == SPARE).first()
        saved = (row.password_hash, row.must_change_password, row.password_changed_at)
    yield SPARE
    with SessionLocal() as db:
        row = db.query(User).filter(User.email == SPARE).first()
        row.password_hash, row.must_change_password, row.password_changed_at = saved
        db.query(PasswordResetRequest).filter(PasswordResetRequest.user_id == row.user_id).delete()
        db.commit()


def test_change_password_ends_older_sessions(client, spare_account):
    old = _login(client, spare_account, "StudentPass123!").json()["data"]["access_token"]
    other = _login(client, spare_account, "StudentPass123!").json()["data"]["access_token"]
    time.sleep(1.1)  # token iat has one-second resolution
    r = client.post("/api/auth/change-password", headers={"Authorization": f"Bearer {old}"},
                    json={"current_password": "StudentPass123!", "new_password": "Fresh-Campus-42!"})
    assert r.status_code == 200, r.text
    fresh = r.json()["data"]["access_token"]
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {other}"}).status_code == 401
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {fresh}"}).status_code == 200
    assert _login(client, spare_account, "StudentPass123!").status_code == 401
    assert _login(client, spare_account, "Fresh-Campus-42!").status_code == 200
    with SessionLocal() as db:
        stored = db.query(User).filter(User.email == spare_account).first().password_hash
    assert stored.startswith("$2") and "Fresh-Campus-42!" not in stored


def test_change_password_enforces_policy(client, spare_account):
    tok = _login(client, spare_account, "StudentPass123!").json()["data"]["access_token"]
    r = client.post("/api/auth/change-password", headers={"Authorization": f"Bearer {tok}"},
                    json={"current_password": "StudentPass123!", "new_password": "alllowercase"})
    assert r.status_code == 400 and "policy" in r.json()["message"]
    r = client.post("/api/auth/change-password", headers={"Authorization": f"Bearer {tok}"},
                    json={"current_password": "wrong-one", "new_password": "Fresh-Campus-42!"})
    assert r.status_code == 400


def test_forgot_password_is_generic_and_admin_reset_works(client, spare_account):
    a = client.post("/api/auth/forgot-password", json={"email": spare_account})
    b = client.post("/api/auth/forgot-password", json={"email": "no.such.person@srmist.edu.in"})
    assert a.status_code == b.status_code == 200 and a.json()["message"] == b.json()["message"]

    # Only a SYSTEM administrator can see and resolve requests.
    exam = _login(client, "coe@srmist.edu.in", "AdminPass123!").json()["data"]["access_token"]
    assert client.get("/api/auth/admin/reset-requests", headers={"Authorization": f"Bearer {exam}"}).status_code == 403
    stu = _login(client, "student1@srmist.edu.in", "StudentPass123!").json()["data"]["access_token"]
    assert client.post("/api/auth/admin/reset-password", headers={"Authorization": f"Bearer {stu}"},
                       json={"email": spare_account}).status_code == 403

    sysadm = {"Authorization": f"Bearer {_login(client, 'admin1@srmist.edu.in', 'AdminPass123!').json()['data']['access_token']}"}
    reqs = client.get("/api/auth/admin/reset-requests", headers=sysadm).json()["data"]
    assert any(r["email"] == spare_account for r in reqs)
    # Administrators cannot be reset from the dashboard (no duty takeover).
    assert client.post("/api/auth/admin/reset-password", headers=sysadm,
                       json={"email": "hr.director@srmist.edu.in"}).status_code == 403
    time.sleep(1.1)
    r = client.post("/api/auth/admin/reset-password", headers=sysadm, json={"email": spare_account})
    assert r.status_code == 200
    temp = r.json()["data"]["temporary_password"]
    login = _login(client, spare_account, temp)
    assert login.status_code == 200 and login.json()["data"]["must_change_password"] is True
    assert not any(x["email"] == spare_account
                   for x in client.get("/api/auth/admin/reset-requests", headers=sysadm).json()["data"])


def test_passwords_are_bcrypt_hashed():
    h = hash_password("Example-Pass-1!")
    assert h.startswith("$2b$") and verify_password("Example-Pass-1!", h) and not verify_password("x", h)


# ---------------------------------------------------------------- persona dropdown on the sign-in page
@pytest.mark.parametrize("email,password,persona", PERSONA_LOGINS)
def test_selected_persona_matching_the_account_signs_in(client, email, password, persona):
    r = client.post("/api/auth/login", json={"email": email, "password": password, "expected_persona": persona})
    assert r.status_code == 200 and r.json()["data"]["persona"] == persona


@pytest.mark.parametrize("email,password,actual,chosen", [
    ("student1@srmist.edu.in", "StudentPass123!", "Student", "Administrator"),
    ("student1@srmist.edu.in", "StudentPass123!", "Student", "Faculty"),
    ("parent1@gmail.com", "ParentPass123!", "Parent", "Student"),
    ("faculty1@srmist.edu.in", "FacultyPass123!", "Faculty", "Administrator"),
    ("admin1@srmist.edu.in", "AdminPass123!", "Administrator", "Student"),
])
def test_persona_mismatch_is_rejected_and_issues_no_token(client, email, password, actual, chosen):
    r = client.post("/api/auth/login", json={"email": email, "password": password, "expected_persona": chosen})
    assert r.status_code == 403
    assert "access_token" not in r.text and f"not registered as a {chosen}" in r.json()["message"]


def test_selected_persona_cannot_be_visitor_or_unknown(client):
    for bad in ("Visitor", "Visitor (Guest)", "SuperAdmin", "administrator"):
        r = client.post("/api/auth/login", json={"email": "student1@srmist.edu.in", "password": "StudentPass123!",
                                                 "expected_persona": bad})
        assert r.status_code == 422, bad


def test_wrong_password_with_persona_still_generic_401(client):
    r = client.post("/api/auth/login", json={"email": "student1@srmist.edu.in", "password": "WrongPass99!",
                                             "expected_persona": "Student"})
    assert r.status_code == 401 and r.json()["message"] == "Incorrect email or password."


def test_tampered_token_persona_claim_is_ignored(client):
    """The token's persona claim is informational; identity is re-read from the database."""
    tok = create_access_token({"sub": "USR_STU_001", "persona": "Administrator"})
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {tok}"}).json()["data"]
    assert me["persona"] == "Student"
    r = client.get("/api/governance/summary", headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 403
