"""
Private, persistent conversation history.

Ownership: every conversation belongs to exactly one owner_user_id (a users.user_id, or the
GUEST_... subject of a signed guest session). Every read and write filters on the caller's
id taken from their verified token, so another user's conversation id behaves exactly
like an id that does not exist (HTTP 404), and the attempt is written to the audit log.

What is stored per assistant answer: the answer text, the readable sources with the
evidence excerpts that were authorised at the time, the structured explanation, and the
policy decisions that released it (resource, action, target).

Reopening a conversation re-runs those decisions through the policy engine for the
CURRENT identity. If any protected part is no longer allowed (a parent link revoked, a
duty removed, a course reassigned), the stored answer, its evidence and its explanation
are withheld and replaced by a notice. Stored history is never sent to the LLM: follow-up
questions reuse only identifiers, and every new turn is authorised again.
"""
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from backend.core.logging import logger
from backend.database.models import Conversation, ConversationMessage
from backend.security.auth_schemas import UserContext
from backend.security.policies import PUBLIC_RESOURCES

TITLE_MAX = 60
CONVERSATION_RESOURCE = "conversation_history"
DENY_REASON = "ERR_CONVERSATION_NOT_OWNED"
WITHHELD_NOTICE = ("This earlier answer is hidden because it contained records you are no longer authorised "
                   "to view. Ask again to get an answer based on your current permissions.")


class ConversationNotFound(LookupError):
    """Raised for a missing conversation AND for one owned by someone else (same outcome)."""


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.replace(tzinfo=timezone.utc).isoformat(timespec="seconds") if dt else None


def auto_title(text: str) -> str:
    """A short title from the first question: whitespace collapsed, polite openers and
    trailing punctuation dropped, cut on a word boundary."""
    t = re.sub(r"\s+", " ", (text or "").strip())
    t = re.sub(r"^(please |can you |could you |kindly |hi,? |hello,? )+", "", t, flags=re.I)
    t = t.rstrip(" ?.!")
    if len(t) > TITLE_MAX:
        t = t[:TITLE_MAX].rsplit(" ", 1)[0] + "…"
    t = t[:1].upper() + t[1:] if t else "New conversation"
    return t or "New conversation"


def _audit_denied_access(db: Session, user: UserContext, conversation_id: str, action: str) -> None:
    try:
        from backend.database.repository import CampusRepository
        CampusRepository.log_audit_event(db, {
            "decision_id": f"dec_{uuid.uuid4().hex[:12]}", "user_id": user.user_id, "persona": user.persona,
            "requested_action": action, "requested_resource": CONVERSATION_RESOURCE,
            "target_identifier": conversation_id[:64], "decision": "DENY", "reason_code": DENY_REASON,
            "scope_predicate": "owner_user_id = <caller>", "execution_latency_ms": 0,
        })
    except Exception as e:
        logger.warning(f"Could not audit denied conversation access: {type(e).__name__}")


def get_owned(db: Session, conversation_id: str, user: UserContext, action: str = "READ") -> Conversation:
    """The caller's conversation, or ConversationNotFound (also for someone else's id)."""
    conv = db.query(Conversation).filter(Conversation.conversation_id == conversation_id,
                                         Conversation.owner_user_id == user.user_id).first()
    if conv is None:
        exists = db.query(Conversation.conversation_id).filter(
            Conversation.conversation_id == conversation_id).first() is not None
        if exists:
            logger.warning(f"Blocked {user.user_id} from another user's conversation ({action}).")
            _audit_denied_access(db, user, conversation_id, action)
        raise ConversationNotFound(conversation_id)
    return conv


def create(db: Session, user: UserContext, title: Optional[str] = None,
           conversation_id: Optional[str] = None) -> Conversation:
    now = _utcnow()
    conv = Conversation(conversation_id=conversation_id or uuid.uuid4().hex, owner_user_id=user.user_id,
                        owner_persona=user.persona, title=(title or "New conversation")[:120],
                        title_is_custom=bool(title), created_at=now, updated_at=now)
    db.add(conv)
    db.commit()
    return conv


def ensure_for_message(db: Session, conversation_id: Optional[str], user: UserContext) -> Conversation:
    """The conversation a chat message belongs to. A new id is created for the caller; an id
    owned by someone else raises ConversationNotFound (never shared, never adopted)."""
    if not conversation_id:
        return create(db, user)
    try:
        return get_owned(db, conversation_id, user, action="WRITE")
    except ConversationNotFound:
        if db.query(Conversation.conversation_id).filter(
                Conversation.conversation_id == conversation_id).first() is not None:
            raise
        return create(db, user, conversation_id=conversation_id)


def list_for(db: Session, user: UserContext, q: Optional[str] = None, limit: int = 100) -> List[Dict[str, Any]]:
    """The caller's conversations, newest first. Search matches titles and the caller's own
    questions (not stored answers, whose access may since have changed)."""
    query = db.query(Conversation).filter(Conversation.owner_user_id == user.user_id)
    if q:
        like = f"%{q.strip()[:80]}%"
        hit_ids = db.query(ConversationMessage.conversation_id).join(Conversation).filter(
            Conversation.owner_user_id == user.user_id, ConversationMessage.role == "user",
            ConversationMessage.content.like(like))
        query = query.filter(or_(Conversation.title.like(like), Conversation.conversation_id.in_(hit_ids)))
    convs = query.order_by(Conversation.updated_at.desc()).limit(limit).all()
    counts = dict(db.query(ConversationMessage.conversation_id, func.count()).filter(
        ConversationMessage.conversation_id.in_([c.conversation_id for c in convs]))
        .group_by(ConversationMessage.conversation_id).all()) if convs else {}
    return [{"conversation_id": c.conversation_id, "title": c.title, "persona": c.owner_persona,
             "created_at": _iso(c.created_at), "updated_at": _iso(c.updated_at),
             "message_count": int(counts.get(c.conversation_id, 0))} for c in convs]


def rename(db: Session, conv: Conversation, title: str) -> Conversation:
    conv.title = re.sub(r"\s+", " ", title.strip())[:120] or conv.title
    conv.title_is_custom = True
    conv.updated_at = _utcnow()
    db.commit()
    return conv


def delete(db: Session, conv: Conversation) -> None:
    db.query(ConversationMessage).filter(ConversationMessage.conversation_id == conv.conversation_id).delete()
    db.delete(conv)
    db.commit()


def clear_messages(db: Session, conv: Conversation) -> int:
    n = db.query(ConversationMessage).filter(ConversationMessage.conversation_id == conv.conversation_id).delete()
    conv.updated_at = _utcnow()
    db.commit()
    return n


def last_memory(db: Session, conv: Conversation) -> Dict[str, Any]:
    row = (db.query(ConversationMessage).filter(ConversationMessage.conversation_id == conv.conversation_id,
                                                ConversationMessage.role == "assistant")
           .order_by(ConversationMessage.seq.desc()).first())
    return dict(row.memory or {}) if row else {}


def append_turn(db: Session, conv: Conversation, user: UserContext, question: str, response: Any,
                memory: Optional[Dict[str, Any]] = None) -> Tuple[int, int]:
    """Stores the question and the answer (with what released it). Returns their seq numbers."""
    last = db.query(func.max(ConversationMessage.seq)).filter(
        ConversationMessage.conversation_id == conv.conversation_id).scalar() or 0
    now = _utcnow()
    exp = response.explanation.model_dump(mode="json") if response.explanation else None
    db.add(ConversationMessage(conversation_id=conv.conversation_id, seq=last + 1, role="user", content=question,
                               created_at=now, persona_at_time=user.persona))
    db.add(ConversationMessage(
        conversation_id=conv.conversation_id, seq=last + 2, role="assistant", content=response.answer,
        created_at=_utcnow(), persona_at_time=user.persona, decision_id=response.decision_id,
        is_refusal=bool(response.is_refusal), reason_code=response.reason_code,
        model_used=(response.model_used or "")[:120], latency_ms=response.execution_latency_ms,
        authorizations=list(response.authorizations or []), sources=list(response.sources or []),
        explanation=exp, memory=memory or {},
    ))
    if last == 0 and not conv.title_is_custom:
        conv.title = auto_title(question)
    conv.updated_at = _utcnow()
    db.commit()
    return last + 1, last + 2


def _revalidate(db: Session, user: UserContext, auths: List[Dict[str, Any]],
                cache: Dict[tuple, bool]) -> Tuple[bool, List[str]]:
    """Re-runs each protected ALLOW part of a stored answer for the current identity.
    Returns (still_allowed, reason codes of parts that are now denied)."""
    from backend.security.policy_engine import PolicyEngine
    denied = []
    for a in auths or []:
        if a.get("decision") != "ALLOW" or a.get("resource") in PUBLIC_RESOURCES:
            continue
        key = (a.get("resource"), a.get("action") or "READ", a.get("target"))
        if key not in cache:
            d = PolicyEngine.evaluate(user=user, resource=key[0], action=key[1], target_identifier=key[2], db=db)
            cache[key] = (d.is_allowed, d.reason_code)
        ok, reason = cache[key]
        if not ok:
            denied.append(reason)
    return not denied, denied


def load_messages(db: Session, conv: Conversation, user: UserContext) -> List[Dict[str, Any]]:
    """Messages in order. Every stored answer that released protected records is re-authorised
    for the caller now; answers that would no longer be allowed are withheld."""
    rows = (db.query(ConversationMessage).filter(ConversationMessage.conversation_id == conv.conversation_id)
            .order_by(ConversationMessage.seq.asc()).all())
    cache: Dict[tuple, Any] = {}
    out = []
    for m in rows:
        item = {"seq": m.seq, "role": m.role, "content": m.content, "created_at": _iso(m.created_at),
                "persona_at_time": m.persona_at_time, "historical": True}
        if m.role == "assistant":
            ok, denied = _revalidate(db, user, m.authorizations or [], cache)
            item.update({"decision_id": m.decision_id, "is_refusal": m.is_refusal, "reason_code": m.reason_code,
                         "model_used": m.model_used, "latency_ms": m.latency_ms,
                         "access_revalidated": bool(m.authorizations), "withheld": not ok})
            if ok:
                item.update({"sources": m.sources or [], "explanation": m.explanation})
            else:
                item.update({"content": WITHHELD_NOTICE, "sources": [], "explanation": None,
                             "withheld_reason_codes": sorted(set(denied))})
        out.append(item)
    return out


def conversation_meta(conv: Conversation) -> Dict[str, Any]:
    return {"conversation_id": conv.conversation_id, "title": conv.title, "persona": conv.owner_persona,
            "created_at": _iso(conv.created_at), "updated_at": _iso(conv.updated_at)}
