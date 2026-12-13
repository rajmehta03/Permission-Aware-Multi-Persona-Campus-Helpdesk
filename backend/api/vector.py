"""
Vector Store API Endpoints
Lets the frontend search and browse ChromaDB chunks through the API instead of
importing backend code. The persona always comes from the caller's verified token,
never from a client-supplied field, so FACULTY_ONLY chunks stay hidden from others.
"""
from typing import Any, Dict, List

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from backend.api.responses import APIResponse
from backend.core.logging import logger
from backend.retrieval.vector_retriever import CampusVectorRetriever
from backend.security.auth_schemas import UserContext
from backend.security.authentication import get_current_user
from backend.database.connection import SessionLocal
from backend.security.policy_engine import PolicyEngine


def _faculty_docs_allowed(user: UserContext) -> bool:
    with SessionLocal() as db:
        return PolicyEngine.can_read_faculty_documents(db, user)

router = APIRouter(prefix="/api/vector", tags=["Vector Store"])


class VectorSearchRequest(BaseModel):
    # Deliberately no "persona" field: the server decides it from the token.
    query: str = Field(..., min_length=1, max_length=500)
    top_k: int = Field(default=3, ge=1, le=6)


@router.post("/search", response_model=APIResponse[List[Dict[str, Any]]])
def vector_search(req: VectorSearchRequest, current_user: UserContext = Depends(get_current_user)):
    try:
        results = CampusVectorRetriever.search(
            query=req.query, caller_persona=current_user.persona, top_k=req.top_k,
            faculty_docs_allowed=_faculty_docs_allowed(current_user),
        )
    except Exception as e:
        logger.error(f"Vector search failed: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Vector search failed")
    return APIResponse(
        success=True,
        message=f"Retrieved {len(results)} chunk(s) visible to persona {current_user.persona}",
        data=results,
    )


@router.get("/chunks", response_model=APIResponse[List[Dict[str, Any]]])
def list_vector_chunks(current_user: UserContext = Depends(get_current_user)):
    try:
        chunks = CampusVectorRetriever.list_chunks(current_user.persona, _faculty_docs_allowed(current_user))
    except Exception as e:
        logger.error(f"Listing vector chunks failed: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Vector store unavailable")
    return APIResponse(
        success=True,
        message=f"{len(chunks)} chunk(s) visible to persona {current_user.persona}",
        data=chunks,
    )
