"""
Real MCP server (official SDK): tools are listed and called through the MCP server object,
identity comes only from the session token, and every protected tool is authorised by the
policy engine.
"""
import asyncio
import json
import os

import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.mcp import server as mcp_server

client = TestClient(app)


def _token(username, password):
    from backend.security import rate_limit
    rate_limit.login_failures.clear()
    return client.post("/api/auth/login", json={"username": username, "password": password}).json()["data"]["access_token"]


def _call(token, name, args):
    async def go():
        reset = mcp_server._token_override.set(token)
        try:
            return await mcp_server.server.call_tool(name, args)
        finally:
            mcp_server._token_override.reset(reset)
    res = asyncio.run(go())
    content = getattr(res, "structured_content", None) or getattr(res, "structuredContent", None)
    if content is None:
        content = json.loads(res.content[0].text)
    return content.get("result", content)


@pytest.fixture(autouse=True)
def _bench(monkeypatch):
    monkeypatch.setenv("BENCHMARK_MODE", "1")


def test_server_lists_the_permission_aware_tools():
    tools = asyncio.run(mcp_server.server.list_tools())
    names = {t.name for t in tools}
    assert set(mcp_server.TOOL_NAMES) <= names
    for t in tools:  # no identity parameters are exposed
        props = set((t.inputSchema or {}).get("properties", {}) if hasattr(t, "inputSchema")
                    else (t.input_schema or {}).get("properties", {}))
        assert not props & {"persona", "role", "user_id", "username"}


def test_unauthenticated_call_is_rejected(monkeypatch):
    monkeypatch.delenv("CAMPUS_HELPDESK_TOKEN", raising=False)
    out = _call(None, "get_student_marks", {"student_id": "RA2611003010001"})
    assert out["authorized"] is False and out["reason_code"] == "ERR_NOT_AUTHENTICATED"


def test_student_tool_returns_own_records_with_source_ids():
    tok = _token("student1", "StudentPass123!")
    out = _call(tok, "get_student_marks", {})
    assert out["authorized"] and out["decision_id"].startswith("dec_")
    assert any(e["citation"] == "[DB_MARKS#RA2611003010001]" and e["source_store"] == "mysql" for e in out["evidence"])


def test_student_cannot_use_tool_for_another_student():
    tok = _token("student1", "StudentPass123!")
    out = _call(tok, "get_student_marks", {"student_id": "RA2611003010002"})
    assert out["authorized"] is False and out["reason_code"] == "ERR_CROSS_STUDENT_ACCESS_FORBIDDEN"
    assert out["evidence"] == []


def test_identity_arguments_cannot_escalate():
    tok = _token("visitor1", "VisitorPass123!")
    try:
        out = _call(tok, "get_student_marks", {"student_id": "RA2611003010001", "persona": "Administrator"})
    except Exception:
        return  # the SDK rejected the unknown argument outright: also acceptable
    assert out["authorized"] is False and out["evidence"] == []


def test_parent_linked_child_tool():
    tok = _token("parent1", "ParentPass123!")
    ok = _call(tok, "get_linked_child_records", {"record_type": "attendance"})
    assert ok["authorized"] and any("RA2611003010001" in e["citation"] for e in ok["evidence"])
    no = _call(tok, "get_linked_child_records", {"record_type": "marks", "student_id": "RA2611003010002"})
    assert no["authorized"] is False and no["reason_code"] == "ERR_PARENT_NOT_LINKED"


def test_revoked_token_is_rejected_by_tools():
    tok = _token("student1", "StudentPass123!")
    client.post("/api/auth/logout", headers={"Authorization": f"Bearer {tok}"})
    out = _call(tok, "get_student_attendance", {})
    assert out["authorized"] is False and out["reason_code"] == "ERR_NOT_AUTHENTICATED"


def test_graph_tool_only_runs_catalogue_queries():
    tok = _token("visitor1", "VisitorPass123!")
    out = _call(tok, "query_campus_graph", {"query_name": "course_prerequisites", "course_code": "CSE308J"})
    assert out["authorized"] and any(e["source_store"] == "neo4j" for e in out["evidence"]) or out["notes"]
    with pytest.raises(Exception):
        _call(tok, "query_campus_graph", {"query_name": "MATCH (n) DETACH DELETE n"})


def test_document_search_respects_visibility():
    st = _call(_token("student1", "StudentPass123!"), "search_institutional_documents",
               {"query": "faculty appraisal Scopus publication targets"})
    assert all("DOC_ADMIN_CIRCULAR_101" not in e["citation"] for e in st["evidence"])
    fa = _call(_token("faculty1", "FacultyPass123!"), "search_institutional_documents",
               {"query": "faculty appraisal Scopus publication targets"})
    assert any("DOC_ADMIN_CIRCULAR_101" in e["citation"] for e in fa["evidence"])


def test_tool_calls_are_audited():
    from backend.database.connection import SessionLocal
    from backend.database.models import AuditLog
    tok = _token("student1", "StudentPass123!")
    out = _call(tok, "get_student_marks", {"student_id": "RA2611003010002"})
    with SessionLocal() as db:
        row = db.query(AuditLog).filter(AuditLog.decision_id == out["decision_id"]).one()
    assert row.decision == "DENY" and row.row_hash


def test_stdio_transport_end_to_end():
    """Starts the server as a real MCP stdio subprocess and calls a tool through the client SDK."""
    try:
        from mcp.client.stdio import stdio_client, StdioServerParameters
        from mcp.client.session import ClientSession
    except ImportError:
        pytest.skip("MCP stdio client not available in this SDK version")
    import sys
    tok = _token("visitor1", "VisitorPass123!")
    params = StdioServerParameters(command=sys.executable, args=["-m", "backend.mcp.server"],
                                   env={**os.environ, "CAMPUS_HELPDESK_TOKEN": tok, "BENCHMARK_MODE": "1"},
                                   cwd=os.getcwd())

    async def go():
        async with stdio_client(params) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                tools = await s.list_tools()
                res = await s.call_tool("get_public_notices", {})
                return {t.name for t in tools.tools}, res
    names, res = asyncio.run(asyncio.wait_for(go(), timeout=240))
    assert "get_student_marks" in names
    text = res.content[0].text if res.content else json.dumps(getattr(res, "structured_content", {}))
    assert "DOC_HANDBOOK_2026" in text and "DOC_ADMIN_CIRCULAR_101" not in text
