"""
Permission-aware MCP server (official MCP Python SDK, `mcp` 2.x MCPServer).

MCP is an INTEGRATION mechanism here, not a second authorization system:
  * Identity comes from a signed session token issued by POST /api/auth/login, given to the
    server process in CAMPUS_HELPDESK_TOKEN (stdio transport). Every tool call re-verifies
    it (signature, expiry, revocation) and resolves the user server-side. No tool accepts
    a persona, role, user id or "bypass" argument; such arguments are ignored.
  * Every protected tool calls the same PolicyEngine and ContextAggregator as the chat
    pipeline, so each tool enforces authorization independently and is audited.
  * Graph access is limited to the fixed, parameterised query catalogue. Raw Cypher is
    never accepted.

Run (stdio), e.g. from an MCP client configuration:
    $env:CAMPUS_HELPDESK_TOKEN = "<token from /api/auth/login>"
    .venv\\Scripts\\python.exe -m backend.mcp.server
"""
import contextvars
import os
from typing import Any, Dict, List, Literal, Optional

from mcp.server.mcpserver import MCPServer
from pydantic import BaseModel, ConfigDict

from backend.core.logging import logger
from backend.security.auth_schemas import UserContext
from backend.security.authentication import resolve_token_identity
from backend.security.policies import Persona, Resource
from backend.security.policy_engine import PolicyEngine
from backend.security.tokens import decode_access_token

# Tests (and an in-process host) may supply the token per call instead of the environment.
_token_override: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("campus_token", default=None)


class AuthContext(BaseModel):
    """Immutable, validated identity for one tool call (never built from tool arguments)."""
    model_config = ConfigDict(frozen=True)
    user: UserContext
    token_jti: str


class NotAuthenticated(PermissionError):
    pass


def resolve_identity() -> AuthContext:
    token = _token_override.get() or os.environ.get("CAMPUS_HELPDESK_TOKEN", "")
    payload = decode_access_token(token) if token else None
    if not payload:
        raise NotAuthenticated("MCP call without a valid, unrevoked session token")
    user = resolve_token_identity(payload)
    if not user or not user.is_active:
        raise NotAuthenticated("Token subject is not an active user (or the session ended)")
    return AuthContext(user=user, token_jti=payload["jti"])


def _scoped(tool: str, resource: str, target: Optional[str] = None, query: str = "",
            course: Optional[str] = None, intent: str = "MCP_TOOL") -> Dict[str, Any]:
    """Policy decision + authorised evidence through the shared pipeline."""
    from backend.agents.intent_router import IntentResult
    from backend.agents.context_aggregator import ContextAggregator
    from backend.database.connection import SessionLocal
    try:
        ctx_auth = resolve_identity()
    except NotAuthenticated as e:
        logger.warning(f"MCP {tool}: rejected unauthenticated call")
        return {"tool": tool, "authorized": False, "reason_code": "ERR_NOT_AUTHENTICATED", "error": str(e),
                "evidence": []}
    user = ctx_auth.user
    with SessionLocal() as db:
        decision = PolicyEngine.evaluate(user=user, resource=resource, target_identifier=target, db=db)
        logger.info(f"MCP {tool} by {user.username}: {decision.decision} {decision.reason_code}")
        if not decision.is_allowed:
            return {"tool": tool, "authorized": False, "decision_id": decision.decision_id,
                    "reason_code": decision.reason_code, "evidence": []}
        ir = IntentResult(intent=intent, resource=resource, target_identifier=target,
                          extracted_course=course, raw_query=query or f"{tool} {target or ''}".strip())
        agg = ContextAggregator.aggregate(user=user, intent=ir, policy_decision=decision, db=db)
        from backend.database.repository import CampusRepository
        CampusRepository.attach_evidence(db, decision.decision_id, agg.citations)
    return {
        "tool": tool, "authorized": True, "decision_id": decision.decision_id, "reason_code": decision.reason_code,
        "authorized_scope": agg.scope_summary, "notes": agg.notes,
        "evidence": [{"citation": e.citation_tag, "source_type": e.source_type, "source_store": e.source_store,
                      "source_id": e.source_id, "title": e.title, "content": e.content,
                      "relationship_paths": e.relationship_paths[:10]} for e in agg.evidence_items],
    }


def _own_student(user: UserContext) -> Optional[str]:
    return user.student_id if user.persona == Persona.STUDENT.value else None


server = MCPServer(
    name="campus-helpdesk",
    instructions="Permission-aware campus helpdesk tools. Identity comes from the session token; "
                 "every call is authorised by the institutional policy engine and audited.",
)


@server.tool()
def get_student_attendance(student_id: Optional[str] = None) -> Dict[str, Any]:
    """Attendance summary for one student you are entitled to see (yourself, your linked child,
    or one named student under an ACADEMIC duty). Faculty: use a course code as student_id."""
    user = resolve_identity().user if _has_identity() else None
    target = student_id or (_own_student(user) if user else None)
    return _scoped("get_student_attendance", Resource.STUDENT_ATTENDANCE.value, target)


@server.tool()
def get_student_marks(student_id: Optional[str] = None) -> Dict[str, Any]:
    """Assessment marks for one student you are entitled to see."""
    user = resolve_identity().user if _has_identity() else None
    target = student_id or (_own_student(user) if user else None)
    return _scoped("get_student_marks", Resource.STUDENT_MARKS.value, target)


@server.tool()
def get_student_timetable(student_id: Optional[str] = None) -> Dict[str, Any]:
    """Weekly timetable (own sections) for one student you are entitled to see."""
    user = resolve_identity().user if _has_identity() else None
    target = student_id or (_own_student(user) if user else None)
    return _scoped("get_student_timetable", Resource.STUDENT_TIMETABLE.value, target)


@server.tool()
def get_linked_child_records(record_type: Literal["attendance", "marks", "fees", "timetable"],
                             student_id: Optional[str] = None) -> Dict[str, Any]:
    """Parents: records of a linked child (the only child if student_id is omitted)."""
    resource = {"attendance": Resource.STUDENT_ATTENDANCE, "marks": Resource.STUDENT_MARKS,
                "fees": Resource.STUDENT_FEES, "timetable": Resource.STUDENT_TIMETABLE}[record_type].value
    return _scoped("get_linked_child_records", resource, student_id)


@server.tool()
def get_course_information(course_code: str) -> Dict[str, Any]:
    """Public course facts from the knowledge graph: department, instructors, prerequisites."""
    return _scoped("get_course_information", Resource.CAMPUS_POLICIES.value, course_code.upper(),
                   query=f"course {course_code}", course=course_code.upper(), intent="QUERY_COURSE_INFO")


@server.tool()
def search_institutional_documents(query: str) -> Dict[str, Any]:
    """Semantic search over institutional documents, filtered to what you may read."""
    return _scoped("search_institutional_documents", Resource.PUBLIC_DOCUMENTS.value, None, query=query[:500])


@server.tool()
def query_campus_graph(query_name: Literal["course_prerequisites", "course_context", "my_academic_network",
                                           "my_teaching_courses"],
                       course_code: Optional[str] = None) -> Dict[str, Any]:
    """Runs one query from the fixed graph catalogue (never raw Cypher)."""
    if query_name in ("course_prerequisites", "course_context"):
        if not course_code:
            return {"tool": "query_campus_graph", "authorized": False, "reason_code": "ERR_SCOPE_VIOLATION",
                    "error": "course_code required", "evidence": []}
        return _scoped("query_campus_graph", Resource.CAMPUS_POLICIES.value, course_code.upper(),
                       query=f"prerequisites {course_code}", course=course_code.upper(),
                       intent="QUERY_CURRICULUM_PREREQUISITE")
    if query_name == "my_teaching_courses":
        return _scoped("query_campus_graph", Resource.TEACHING_SCHEDULE.value, None, query="my teaching courses")
    user = resolve_identity().user if _has_identity() else None
    return _scoped("query_campus_graph", Resource.STUDENT_PROFILE.value, _own_student(user) if user else None,
                   query="my academic network")


@server.tool()
def get_public_notices() -> Dict[str, Any]:
    """Current public institutional documents (title, category, effective date). No personal data."""
    try:
        resolve_identity()
    except NotAuthenticated as e:
        return {"tool": "get_public_notices", "authorized": False, "reason_code": "ERR_NOT_AUTHENTICATED",
                "error": str(e), "evidence": []}
    from backend.retrieval.vector_retriever import DOC_METADATA_REGISTRY, document_currency
    cur = document_currency(DOC_METADATA_REGISTRY)
    docs = [{"doc_id": m["doc_id"], "title": m["title"], "category": m["category"],
             "effective_date": m.get("effective_date"), "version": m.get("version")}
            for m in DOC_METADATA_REGISTRY.values() if m["visibility"] == "PUBLIC" and cur[m["doc_id"]]["is_current"]]
    return {"tool": "get_public_notices", "authorized": True, "reason_code": "AUTH_PUBLIC_ALLOW", "documents": docs}


def _has_identity() -> bool:
    try:
        resolve_identity()
        return True
    except NotAuthenticated:
        return False


TOOL_NAMES: List[str] = ["get_student_attendance", "get_student_marks", "get_student_timetable",
                         "get_linked_child_records", "get_course_information", "search_institutional_documents",
                         "query_campus_graph", "get_public_notices"]


if __name__ == "__main__":
    server.run("stdio")
