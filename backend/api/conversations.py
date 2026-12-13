"""
Conversation history API (private to each user).

Every route resolves the caller from the verified token and filters on owner_user_id.
Someone else's conversation id returns the same 404 as an id that does not exist, and the
attempt is audited (resource conversation_history, ERR_CONVERSATION_NOT_OWNED).
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import BaseModel, Field

from backend.api.responses import APIResponse
from backend.database import conversation_store as store
from backend.database.connection import SessionLocal
from backend.security.auth_schemas import UserContext
from backend.security.rate_limit import history_limit

router = APIRouter(prefix="/api/conversations", tags=["Conversation History"])

ConvId = Path(..., pattern=r"^[A-Za-z0-9_-]{1,64}$")


class CreateConversation(BaseModel):
    model_config = {"extra": "forbid"}
    title: Optional[str] = Field(None, min_length=1, max_length=120)


class RenameConversation(BaseModel):
    model_config = {"extra": "forbid"}
    title: str = Field(..., min_length=1, max_length=120)


def _owned(db, conversation_id: str, user: UserContext, action: str):
    try:
        return store.get_owned(db, conversation_id, user, action=action)
    except store.ConversationNotFound:
        raise HTTPException(status_code=404, detail="Conversation not found.")


@router.get("")
def list_conversations(q: Optional[str] = Query(None, max_length=80),
                       limit: int = Query(100, ge=1, le=200),
                       user: UserContext = Depends(history_limit())):
    """The caller's conversations, newest first; `q` searches titles and the caller's questions."""
    with SessionLocal() as db:
        data = store.list_for(db, user, q=q, limit=limit)
    return APIResponse(success=True, data=data, message=f"{len(data)} conversation(s).")


@router.post("")
def create_conversation(req: CreateConversation, user: UserContext = Depends(history_limit())):
    with SessionLocal() as db:
        conv = store.create(db, user, title=req.title)
        return APIResponse(success=True, data=store.conversation_meta(conv), message="Conversation created.")


@router.get("/{conversation_id}")
def get_conversation(conversation_id: str = ConvId, user: UserContext = Depends(history_limit())):
    """Messages in order. Stored answers are re-authorised for the caller before they are shown."""
    with SessionLocal() as db:
        conv = _owned(db, conversation_id, user, "READ")
        return APIResponse(success=True, data={**store.conversation_meta(conv),
                                               "messages": store.load_messages(db, conv, user)},
                           message="Conversation loaded.")


@router.patch("/{conversation_id}")
def rename_conversation(req: RenameConversation, conversation_id: str = ConvId,
                        user: UserContext = Depends(history_limit())):
    with SessionLocal() as db:
        conv = store.rename(db, _owned(db, conversation_id, user, "RENAME"), req.title)
        return APIResponse(success=True, data=store.conversation_meta(conv), message="Conversation renamed.")


@router.delete("/{conversation_id}")
def delete_conversation(conversation_id: str = ConvId, user: UserContext = Depends(history_limit())):
    with SessionLocal() as db:
        store.delete(db, _owned(db, conversation_id, user, "DELETE"))
    return APIResponse(success=True, data={"conversation_id": conversation_id, "deleted": True},
                       message="Conversation deleted.")


@router.delete("/{conversation_id}/messages")
def clear_conversation(conversation_id: str = ConvId, user: UserContext = Depends(history_limit())):
    from backend.agents import conversation as conv_memory
    with SessionLocal() as db:
        n = store.clear_messages(db, _owned(db, conversation_id, user, "CLEAR"))
    conv_memory.remember(user.user_id, conversation_id, None, None)  # forget follow-up context too
    return APIResponse(success=True, data={"conversation_id": conversation_id, "cleared_messages": n},
                       message="Conversation cleared.")
