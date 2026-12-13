"""
Private, persistent conversation history: ownership, persistence across logout and restart,
rename / search / clear / delete, guest isolation, and re-authorisation of stored answers.

Answers are produced in BENCHMARK_MODE (deterministic evidence synthesiser) so these tests
exercise the real policy engine, MySQL and history store without waiting on the LLM.
"""
import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.agents import conversation as conv_memory
from backend.database.connection import SessionLocal
from backend.database.models import AdminDutyGrant, AuditLog, Conversation, ConversationMessage


@pytest.fixture(autouse=True)
def _deterministic_answers(monkeypatch):
    monkeypatch.setenv("BENCHMARK_MODE", "1")


@pytest.fixture
def client():
    return TestClient(app)


def _h(client, email, password):
    tok = client.post("/api/auth/login", json={"email": email, "password": password}).json()["data"]["access_token"]
    return {"Authorization": f"Bearer {tok}"}


def _guest(client):
    return {"Authorization": f"Bearer {client.post('/api/auth/guest').json()['data']['access_token']}"}


def _ask(client, h, message, conversation_id=None):
    body = {"message": message}
    if conversation_id:
        body["conversation_id"] = conversation_id
    return client.post("/api/chat/message", json=body, headers=h)


@pytest.fixture
def student(client):
    return _h(client, "student1@srmist.edu.in", "StudentPass123!")


@pytest.fixture
def other_student(client):
    return _h(client, "student2@srmist.edu.in", "StudentPass123!")


@pytest.fixture
def cleanup():
    ids = []
    yield ids
    with SessionLocal() as db:
        for cid in ids:
            db.query(ConversationMessage).filter(ConversationMessage.conversation_id == cid).delete()
            db.query(Conversation).filter(Conversation.conversation_id == cid).delete()
        db.commit()


def test_chat_creates_owned_conversation_with_ordered_messages(client, student, cleanup):
    r = _ask(client, student, "What is my attendance percentage?")
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    cid = data["conversation_id"]
    cleanup.append(cid)
    assert data["sources"] and data["sources"][0]["label"] and data["sources"][0]["excerpt"]
    assert "authorizations" not in data  # policy internals stay server-side

    _ask(client, student, "What is the minimum attendance requirement?", cid)
    conv = client.get(f"/api/conversations/{cid}", headers=student).json()["data"]
    assert conv["title"].lower().startswith("what is my attendance")
    msgs = conv["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant", "user", "assistant"]
    assert [m["seq"] for m in msgs] == [1, 2, 3, 4]
    assert all(m["created_at"] and m["historical"] for m in msgs)
    assert msgs[1]["sources"] and msgs[1]["explanation"]["policy_decision"] == "ALLOW"
    assert msgs[1]["access_revalidated"] is True and msgs[1]["withheld"] is False


def test_other_user_cannot_read_rename_delete_or_post_into_conversation(client, student, other_student, cleanup):
    cid = _ask(client, student, "Show my marks").json()["data"]["conversation_id"]
    cleanup.append(cid)
    assert client.get(f"/api/conversations/{cid}", headers=other_student).status_code == 404
    assert client.patch(f"/api/conversations/{cid}", json={"title": "mine now"}, headers=other_student).status_code == 404
    assert client.delete(f"/api/conversations/{cid}", headers=other_student).status_code == 404
    assert client.delete(f"/api/conversations/{cid}/messages", headers=other_student).status_code == 404
    assert _ask(client, other_student, "and the marks?", cid).status_code == 404
    assert all(c["conversation_id"] != cid for c in
               client.get("/api/conversations", headers=other_student).json()["data"])
    # Same response as an id that does not exist (no existence oracle) ...
    missing = client.get("/api/conversations/doesnotexist123", headers=other_student)
    assert missing.status_code == 404 and missing.json()["message"] == "Conversation not found."
    # ... and the owner's conversation is untouched.
    conv = client.get(f"/api/conversations/{cid}", headers=student).json()["data"]
    assert len(conv["messages"]) == 2 and conv["title"] != "mine now"
    # The cross-user attempts are audited as denials.
    with SessionLocal() as db:
        n = db.query(AuditLog).filter(AuditLog.requested_resource == "conversation_history",
                                      AuditLog.target_identifier == cid, AuditLog.decision == "DENY").count()
    assert n >= 5


def test_cross_persona_history_isolation(client, student, cleanup):
    cid = _ask(client, student, "Show my fee status").json()["data"]["conversation_id"]
    cleanup.append(cid)
    for email, pw in [("parent1@gmail.com", "ParentPass123!"), ("faculty1@srmist.edu.in", "FacultyPass123!"),
                      ("admin1@srmist.edu.in", "AdminPass123!")]:
        h = _h(client, email, pw)
        assert client.get(f"/api/conversations/{cid}", headers=h).status_code == 404
    assert client.get(f"/api/conversations/{cid}", headers=_guest(client)).status_code == 404


def test_guest_history_is_per_guest_session(client, student, cleanup):
    g1, g2 = _guest(client), _guest(client)
    cid = _ask(client, g1, "What are the hostel curfew timings?").json()["data"]["conversation_id"]
    cleanup.append(cid)
    assert [c["conversation_id"] for c in client.get("/api/conversations", headers=g1).json()["data"]] == [cid]
    assert client.get(f"/api/conversations/{cid}", headers=g2).status_code == 404
    assert client.get(f"/api/conversations/{cid}", headers=student).status_code == 404
    assert all(c["conversation_id"] != cid for c in client.get("/api/conversations", headers=student).json()["data"])


def test_history_survives_logout_and_login(client, cleanup):
    h = _h(client, "student1@srmist.edu.in", "StudentPass123!")
    cid = _ask(client, h, "What is my timetable?").json()["data"]["conversation_id"]
    cleanup.append(cid)
    assert client.post("/api/auth/logout", headers=h).status_code == 200
    assert client.get("/api/conversations", headers=h).status_code == 401
    h2 = _h(client, "student1@srmist.edu.in", "StudentPass123!")
    assert cid in [c["conversation_id"] for c in client.get("/api/conversations", headers=h2).json()["data"]]
    assert len(client.get(f"/api/conversations/{cid}", headers=h2).json()["data"]["messages"]) == 2


def test_rename_search_clear_delete(client, student, cleanup):
    cid = _ask(client, student, "Explain the prerequisites for CSE304J").json()["data"]["conversation_id"]
    cleanup.append(cid)
    assert client.patch(f"/api/conversations/{cid}", json={"title": "OS prerequisites"},
                        headers=student).json()["data"]["title"] == "OS prerequisites"
    by_title = client.get("/api/conversations", params={"q": "OS prereq"}, headers=student).json()["data"]
    by_question = client.get("/api/conversations", params={"q": "CSE304J"}, headers=student).json()["data"]
    assert cid in [c["conversation_id"] for c in by_title] and cid in [c["conversation_id"] for c in by_question]
    # A later message keeps the custom title.
    _ask(client, student, "And for CSE301J?", cid)
    assert client.get(f"/api/conversations/{cid}", headers=student).json()["data"]["title"] == "OS prerequisites"
    assert client.delete(f"/api/conversations/{cid}/messages", headers=student).json()["data"]["cleared_messages"] == 4
    assert client.get(f"/api/conversations/{cid}", headers=student).json()["data"]["messages"] == []
    assert client.delete(f"/api/conversations/{cid}", headers=student).status_code == 200
    assert client.get(f"/api/conversations/{cid}", headers=student).status_code == 404


def test_new_conversation_endpoint_and_bad_ids(client, student, cleanup):
    r = client.post("/api/conversations", json={}, headers=student)
    cid = r.json()["data"]["conversation_id"]
    cleanup.append(cid)
    assert r.json()["data"]["title"] == "New conversation"
    assert client.post("/api/conversations", json={"owner_user_id": "USR_STU_002"}, headers=student).status_code == 422
    assert client.get("/api/conversations/..%2Fx", headers=student).status_code in (404, 422)


def test_stored_answer_is_withheld_after_permission_is_revoked(client, cleanup):
    """Controller of Exams (EXAM duty) reads one student's marks; the duty is then removed.
    Reopening the conversation must not show the stored marks or their evidence."""
    h = _h(client, "coe@srmist.edu.in", "AdminPass123!")
    r = _ask(client, h, "Show the marks of student RA2611003010005")
    data = r.json()["data"]
    cid = data["conversation_id"]
    cleanup.append(cid)
    assert data["is_refusal"] is False and data["sources"], data["answer"][:200]
    stored_answer = data["answer"]

    with SessionLocal() as db:
        grant = db.query(AdminDutyGrant).filter(AdminDutyGrant.user_id == "USR_ADM_005",
                                                AdminDutyGrant.duty == "EXAM").first()
        saved = {c.name: getattr(grant, c.name) for c in AdminDutyGrant.__table__.columns}
        db.delete(grant)
        db.commit()
    try:
        msgs = client.get(f"/api/conversations/{cid}", headers=h).json()["data"]["messages"]
        ans = msgs[1]
        assert ans["withheld"] is True and ans["sources"] == [] and ans["explanation"] is None
        assert stored_answer not in ans["content"] and "no longer authorised" in ans["content"]
        assert msgs[0]["content"] == "Show the marks of student RA2611003010005"  # own question stays
    finally:
        with SessionLocal() as db:
            db.add(AdminDutyGrant(**saved))
            db.commit()
    # With the duty restored the stored answer is shown again.
    again = client.get(f"/api/conversations/{cid}", headers=h).json()["data"]["messages"][1]
    assert again["withheld"] is False and again["content"] == stored_answer


def test_follow_up_context_survives_restart_and_is_reauthorised(client, cleanup):
    h = _h(client, "parent1@gmail.com", "ParentPass123!")
    first = _ask(client, h, "What is Aarav's attendance?").json()["data"]
    cid = first["conversation_id"]
    cleanup.append(cid)
    conv_memory.clear()  # simulate an API restart: in-memory follow-up context is gone
    follow = _ask(client, h, "And what about his marks?", cid).json()["data"]
    assert follow["is_refusal"] is False
    assert follow["explanation"]["requested_resource"] == "marks"
    assert any("RA2611003010001" in s["citation"] or "RA2611003010001" in (s.get("reference") or "")
               for s in follow["sources"])
