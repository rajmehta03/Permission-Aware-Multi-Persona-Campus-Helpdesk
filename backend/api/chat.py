"""
Chat & Policy Governance API Endpoints (Phase 10)
Exposes authenticated chat messaging and governance audit logging.
"""
from typing import Optional, List, Dict, Any
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.api.responses import APIResponse
from backend.core.logging import logger
from backend.security.auth_schemas import UserContext
from backend.security.authentication import get_current_user
from backend.agents.orchestrator import AgentOrchestrator
from backend.agents.response_generator import AgentResponse
from backend.database.connection import SessionLocal
from backend.database.models import AuditLog
from backend.security.policies import Resource
from backend.security.policy_engine import PolicyEngine
from backend.security.rate_limit import chat_limit, sensitive_limit


router = APIRouter(prefix="/api/chat", tags=["Chat & Agent Orchestration"])
audit_router = APIRouter(prefix="/api/audit", tags=["Governance & Auditing"])


class ChatMessageRequest(BaseModel):
    model_config = {"extra": "forbid"}  # no persona / role / user fields can be smuggled in
    message: str = Field(..., min_length=1, max_length=2000, description="Natural language campus inquiry")
    conversation_id: Optional[str] = Field(None, pattern=r"^[A-Za-z0-9_-]{1,64}$",
                                           description="Client conversation id (follow-ups); scoped to the caller")


@router.post("/message", response_model=APIResponse[AgentResponse])
def send_chat_message(
    req: ChatMessageRequest,
    current_user: UserContext = Depends(chat_limit())
) -> APIResponse[AgentResponse]:
    """
    Submits an inquiry to the permission-aware multi-persona agent harness.
    Enforces authorization before protected retrieval. The turn is stored in the caller's
    own conversation (created if needed); someone else's conversation id gets a 404.
    """
    from backend.agents import conversation as conv_memory
    from backend.database import conversation_store as store
    with SessionLocal() as db:
        try:
            conv = store.ensure_for_message(db, req.conversation_id, current_user)
        except store.ConversationNotFound:
            raise HTTPException(status_code=404, detail="Conversation not found.")
        conv_id = conv.conversation_id
        # After a restart the in-memory follow-up context is empty: restore identifiers only.
        conv_memory.seed(current_user.user_id, conv_id, store.last_memory(db, conv))
    try:
        response = AgentOrchestrator.process_query(
            query=req.message,
            user=current_user,
            conversation_id=conv_id,
        )
    except Exception as e:
        logger.error(f"Query orchestration failed for user '{current_user.user_id}': {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Query orchestration failed. See server logs for details.")
    response.conversation_id = conv_id
    try:
        memory = conv_memory.recall(current_user.user_id, conv_id)
        with SessionLocal() as db:
            conv = store.get_owned(db, conv_id, current_user, action="WRITE")
            store.append_turn(db, conv, current_user, req.message, response,
                              memory={k: v for k, v in memory.items() if k in ("student", "course", "resource")})
    except Exception as e:
        logger.error(f"Could not store conversation turn: {type(e).__name__}: {e}")
    return APIResponse(
        success=True,
        data=response,
        message="Query processed successfully" if not response.is_refusal else "Access denied by institutional policy"
    )


@audit_router.get("/verify")
def verify_audit_chain(current_user: UserContext = Depends(sensitive_limit())):
    """Recomputes the audit HMAC hash chains and reports any broken link (SYSTEM duty)."""
    from backend.security.audit_integrity import verify_chain
    with SessionLocal() as db:
        decision = PolicyEngine.evaluate(user=current_user, resource=Resource.AUDIT_LOGS.value,
                                         target_identifier="audit_chain", db=db)
        if not decision.is_allowed:
            raise HTTPException(status_code=403,
                                detail=f"Access denied by policy ({decision.reason_code}). Decision ID: {decision.decision_id}")
        report = verify_chain(db)
    return APIResponse(success=True, data=report,
                       message="Audit chain intact" if report["valid"] else "Audit chain BROKEN")


@audit_router.get("/logs")
def get_audit_trail_logs(
    limit: int = Query(50, ge=1, le=500),
    persona_filter: Optional[str] = Query(None, pattern=r"^(Student|Faculty|Parent|Administrator|Visitor)$"),
    current_user: UserContext = Depends(sensitive_limit())
):
    """
    Retrieves policy decision audit logs for the Administrator Governance Dashboard.
    Strictly restricted to users with Administrator persona.
    """
    with SessionLocal() as db:
        # Audit logs need the SYSTEM duty, decided (and itself audited) by the policy engine.
        decision = PolicyEngine.evaluate(user=current_user, resource=Resource.AUDIT_LOGS.value, db=db)
        if not decision.is_allowed:
            raise HTTPException(
                status_code=403,
                detail=f"Access denied by policy ({decision.reason_code}). Decision ID: {decision.decision_id}"
            )

        query = db.query(AuditLog)
        if persona_filter:
            query = query.filter(AuditLog.persona == persona_filter)
        logs = query.order_by(AuditLog.audit_id.desc()).limit(limit).all()

        return APIResponse(
            success=True,
            data=[
                {
                    "audit_id": l.audit_id,
                    "decision_id": l.decision_id,
                    "user_id": l.user_id,
                    "persona": l.persona,
                    "requested_action": l.requested_action,
                    "requested_resource": l.requested_resource,
                    "target_identifier": l.target_identifier,
                    "decision": l.decision,
                    "reason_code": l.reason_code,
                    "scope_predicate": l.scope_predicate,
                    "execution_latency_ms": l.execution_latency_ms,
                    "retrieved_evidence_ids": l.retrieved_evidence_ids,
                    "row_hash": l.row_hash,
                    "timestamp": l.timestamp.isoformat() if l.timestamp else None
                }
                for l in logs
            ],
            message=f"Retrieved {len(logs)} audit log records."
        )
