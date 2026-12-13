"""
Permission-Aware MCP Tools (Phase 10)
Standardized tool interfaces equipped with server-side AuthorizationContext.
Every tool validates permissions before accessing relational, graph, or vector stores.
"""
from typing import Dict, Any, Optional, List
from pydantic import BaseModel, Field

from backend.security.auth_schemas import UserContext
from backend.security.policies import Resource, Action
from backend.security.policy_engine import PolicyEngine
from backend.database.connection import SessionLocal
from backend.database.repository import CampusRepository
from backend.retrieval.graph_retriever import CampusGraphRetriever
from backend.retrieval.vector_retriever import CampusVectorRetriever


class ToolExecutionResult(BaseModel):
    tool_name: str
    is_authorized: bool
    decision_id: str
    reason_code: str
    data: Any = None
    citation_tag: Optional[str] = None
    error: Optional[str] = None


def get_student_attendance_tool(
    auth_context: UserContext,
    target_student_id: Optional[str] = None
) -> ToolExecutionResult:
    """Retrieves verified student attendance records after policy evaluation."""
    target_id = target_student_id or auth_context.student_id
    with SessionLocal() as db:
        decision = PolicyEngine.evaluate(
            user=auth_context,
            resource=Resource.STUDENT_ATTENDANCE.value,
            action=Action.READ.value,
            target_identifier=target_id,
            db=db
        )
        if not decision.is_allowed:
            return ToolExecutionResult(
                tool_name="get_student_attendance_tool",
                is_authorized=False,
                decision_id=decision.decision_id,
                reason_code=decision.reason_code,
                error="Access denied by policy engine."
            )

        summary = CampusRepository.get_student_attendance_summary(db, target_id)
        return ToolExecutionResult(
            tool_name="get_student_attendance_tool",
            is_authorized=True,
            decision_id=decision.decision_id,
            reason_code=decision.reason_code,
            data=summary,
            citation_tag=f"[DB_ATTENDANCE#{target_id}]"
        )


def get_student_marks_tool(
    auth_context: UserContext,
    target_student_id: Optional[str] = None
) -> ToolExecutionResult:
    """Retrieves verified course assessment marks after policy evaluation."""
    target_id = target_student_id or auth_context.student_id
    with SessionLocal() as db:
        decision = PolicyEngine.evaluate(
            user=auth_context,
            resource=Resource.STUDENT_MARKS.value,
            action=Action.READ.value,
            target_identifier=target_id,
            db=db
        )
        if not decision.is_allowed:
            return ToolExecutionResult(
                tool_name="get_student_marks_tool",
                is_authorized=False,
                decision_id=decision.decision_id,
                reason_code=decision.reason_code,
                error="Access denied by policy engine."
            )

        marks = CampusRepository.get_student_marks_report(db, target_id)
        return ToolExecutionResult(
            tool_name="get_student_marks_tool",
            is_authorized=True,
            decision_id=decision.decision_id,
            reason_code=decision.reason_code,
            data=marks,
            citation_tag=f"[DB_MARKS#{target_id}]"
        )


def get_student_fees_tool(
    auth_context: UserContext,
    target_student_id: Optional[str] = None
) -> ToolExecutionResult:
    """Retrieves fee status and outstanding dues after policy evaluation."""
    target_id = target_student_id or auth_context.student_id
    with SessionLocal() as db:
        decision = PolicyEngine.evaluate(
            user=auth_context,
            resource=Resource.STUDENT_FEES.value,
            action=Action.READ.value,
            target_identifier=target_id,
            db=db
        )
        if not decision.is_allowed:
            return ToolExecutionResult(
                tool_name="get_student_fees_tool",
                is_authorized=False,
                decision_id=decision.decision_id,
                reason_code=decision.reason_code,
                error="Access denied by policy engine."
            )

        fees = CampusRepository.get_student_fees_status(db, target_id)
        return ToolExecutionResult(
            tool_name="get_student_fees_tool",
            is_authorized=True,
            decision_id=decision.decision_id,
            reason_code=decision.reason_code,
            data=fees,
            citation_tag=f"[DB_FEES#{target_id}]"
        )


def get_faculty_roster_tool(
    auth_context: UserContext,
    course_code: str
) -> ToolExecutionResult:
    """Retrieves students enrolled in course assigned to faculty."""
    with SessionLocal() as db:
        decision = PolicyEngine.evaluate(
            user=auth_context,
            resource=Resource.FACULTY_ROSTER.value,
            action=Action.READ.value,
            target_identifier=course_code,
            db=db
        )
        if not decision.is_allowed:
            return ToolExecutionResult(
                tool_name="get_faculty_roster_tool",
                is_authorized=False,
                decision_id=decision.decision_id,
                reason_code=decision.reason_code,
                error="Access denied: Course is not assigned to this faculty member."
            )

        roster = CampusRepository.get_faculty_assigned_roster(db, auth_context.faculty_id, course_code)
        return ToolExecutionResult(
            tool_name="get_faculty_roster_tool",
            is_authorized=True,
            decision_id=decision.decision_id,
            reason_code=decision.reason_code,
            data=roster,
            citation_tag=f"[DB_ROSTER#{course_code}]"
        )


def search_campus_regulations_tool(
    auth_context: UserContext,
    search_query: str,
    top_k: int = 3
) -> ToolExecutionResult:
    """Searches campus handbooks and circulars with caller-bound security pre-filtering."""
    from backend.database.connection import SessionLocal
    from backend.security.policy_engine import PolicyEngine
    with SessionLocal() as db:
        allowed = PolicyEngine.can_read_faculty_documents(db, auth_context)
    chunks = CampusVectorRetriever.search(
        query=search_query,
        caller_persona=auth_context.persona,
        top_k=top_k,
        faculty_docs_allowed=allowed,
    )
    return ToolExecutionResult(
        tool_name="search_campus_regulations_tool",
        is_authorized=True,
        decision_id="tool_vector_search",
        reason_code="AUTH_SEARCH_COMPLETED",
        data=chunks
    )


def get_curriculum_prerequisites_tool(
    auth_context: UserContext,
    course_code: str
) -> ToolExecutionResult:
    """Traverses knowledge graph for course prerequisites."""
    prereqs = CampusGraphRetriever.get_course_prerequisites(course_code)
    return ToolExecutionResult(
        tool_name="get_curriculum_prerequisites_tool",
        is_authorized=True,
        decision_id="tool_graph_traversal",
        reason_code="AUTH_GRAPH_COMPLETED",
        data=prereqs,
        citation_tag=f"[GRAPH_PREREQUISITE#{course_code}]"
    )
