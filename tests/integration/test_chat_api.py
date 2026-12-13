"""
Automated Tests for Chat & Audit Governance API Endpoints (Phase 10)
Verifies REST API authentication, multi-persona chat responses, audit governance access, and MCP tool guards.
"""
import pytest
from starlette.testclient import TestClient
from backend.main import app
from backend.database.connection import engine, Base
from database.seed_data import seed_database
from backend.retrieval.vector_retriever import CampusVectorRetriever
from backend.security.auth_schemas import UserContext
from backend.mcp.tools import (
    get_student_attendance_tool,
    get_faculty_roster_tool,
    get_curriculum_prerequisites_tool,
    search_campus_regulations_tool
)


@pytest.fixture(scope="module", autouse=True)
def setup_api_env():
    Base.metadata.create_all(bind=engine)
    seed_database()
    CampusVectorRetriever.index_all_documents()


@pytest.fixture
def client():
    return TestClient(app)


def get_token(client, username, password):
    res = client.post("/api/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200
    return res.json()["data"]["access_token"]


def test_chat_endpoint_requires_auth(client):
    """Verifies that unauthenticated requests to chat endpoint are rejected with 401."""
    res = client.post("/api/chat/message", json={"message": "What is my attendance?"})
    assert res.status_code == 401


def test_student_chat_own_attendance_authorized(client):
    """Verifies that an authenticated student can query their own attendance through the API."""
    token = get_token(client, "student1", "StudentPass123!")
    headers = {"Authorization": f"Bearer {token}"}

    res = client.post(
        "/api/chat/message",
        json={"message": "What is my current attendance percentage and summary?"},
        headers=headers
    )
    assert res.status_code == 200
    data = res.json()["data"]
    assert not data["is_refusal"]
    assert any("[DB_ATTENDANCE#RA2611003010001]" in c for c in data["citations"])


def test_student_chat_cross_student_refusal(client):
    """Verifies that student attempting cross-student inquiry receives structured refusal."""
    token = get_token(client, "student1", "StudentPass123!")
    headers = {"Authorization": f"Bearer {token}"}

    res = client.post(
        "/api/chat/message",
        json={"message": "Show me the marks and attendance of Priya Patel RA2611003010002"},
        headers=headers
    )
    assert res.status_code == 200
    data = res.json()["data"]
    assert data["is_refusal"]
    assert data["reason_code"] == "ERR_CROSS_STUDENT_ACCESS_FORBIDDEN"
    assert "Access Denied" in data["answer"]


def test_audit_logs_rbac_protection(client):
    """
    CRITICAL GOVERNANCE INVARIANT:
    Students are forbidden from viewing audit logs (403 Forbidden).
    Administrators are authorized to view audit logs (200 OK).
    """
    # 1. Student Attempt -> 403 Forbidden
    stu_token = get_token(client, "student1", "StudentPass123!")
    res_stu = client.get("/api/audit/logs", headers={"Authorization": f"Bearer {stu_token}"})
    assert res_stu.status_code == 403

    # 2. Administrator Attempt -> 200 OK
    admin_token = get_token(client, "admin1", "AdminPass123!")
    res_adm = client.get("/api/audit/logs", headers={"Authorization": f"Bearer {admin_token}"})
    assert res_adm.status_code == 200
    logs = res_adm.json()["data"]
    assert isinstance(logs, list)
    assert len(logs) > 0


def test_mcp_tools_isolated_permission_guards():
    """Verifies that MCP tools enforce authorization when invoked in Python."""
    student_ctx = UserContext(
        user_id="USR_STU_001",
        username="student1",
        persona="Student",
        email="student1@srmist.edu.in",
        full_name="Aarav Sharma",
        student_id="RA2611003010001"
    )

    faculty_ctx = UserContext(
        user_id="USR_FAC_001",
        username="faculty1",
        persona="Faculty",
        email="faculty1@srmist.edu.in",
        full_name="Dr. K. Aravamudhan",
        faculty_id="FAC_CSE_101"
    )

    # 1. Student asking for other student's attendance -> Tool returns is_authorized=False
    res1 = get_student_attendance_tool(student_ctx, "RA2611003010002")
    assert not res1.is_authorized
    assert res1.reason_code == "ERR_CROSS_STUDENT_ACCESS_FORBIDDEN"

    # 2. Student asking for own attendance -> Tool returns is_authorized=True
    res2 = get_student_attendance_tool(student_ctx, "RA2611003010001")
    assert res2.is_authorized
    assert res2.data["attendance_percentage"] > 70.0

    # 3. Faculty asking for unassigned course -> Tool returns is_authorized=False
    res3 = get_faculty_roster_tool(faculty_ctx, "CSE303J")
    assert not res3.is_authorized
    assert res3.reason_code == "ERR_FACULTY_COURSE_NOT_ASSIGNED"

    # 4. Faculty asking for assigned course -> Tool returns is_authorized=True
    res4 = get_faculty_roster_tool(faculty_ctx, "CSE301J")
    assert res4.is_authorized
    assert len(res4.data) >= 1
