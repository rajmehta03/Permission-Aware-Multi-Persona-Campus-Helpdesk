"""
Minimal, safe conversation memory for follow-up questions.

Stores ONLY identifiers (last resolved student / course) per (user_id, conversation_id),
never answer text or evidence. Keys include the authenticated user_id, so one user's
conversation can never be read by another user, whatever conversation_id they send.

A follow-up ("and his marks?", "what about that course?") reuses the previous target,
but every turn is authorised again by the policy engine: memory can carry a target
forward, it can never widen what the user may see. If the previous turn was DENIED,
its target is not remembered.
"""
import re
import time
from typing import Dict, Optional, Tuple

TTL_SECONDS = 30 * 60
MAX_ENTRIES = 5000
FOLLOW_UP = re.compile(r"\b(his|her|their|him|them|same student|that student|this student|the student|"
                       r"that course|this course|same course|the same|same for|it|its|what about|and the|also)\b", re.I)

_store: Dict[Tuple[str, str], Dict[str, object]] = {}


def _key(user_id: str, conversation_id: Optional[str]) -> Optional[Tuple[str, str]]:
    if not conversation_id:
        return None
    return (user_id, conversation_id[:64])


def recall(user_id: str, conversation_id: Optional[str]) -> Dict[str, object]:
    k = _key(user_id, conversation_id)
    if not k or k not in _store:
        return {}
    entry = _store[k]
    if time.time() - entry["at"] > TTL_SECONDS:
        _store.pop(k, None)
        return {}
    return entry


def remember(user_id: str, conversation_id: Optional[str], student: Optional[str], course: Optional[str],
             resource: Optional[str] = None) -> None:
    k = _key(user_id, conversation_id)
    if not k:
        return
    if len(_store) >= MAX_ENTRIES:
        oldest = min(_store, key=lambda x: _store[x]["at"])
        _store.pop(oldest, None)
    _store[k] = {"student": student, "course": course, "resource": resource, "at": time.time()}


def seed(user_id: str, conversation_id: Optional[str], entry: Dict[str, object]) -> None:
    """Restores remembered identifiers from stored history (e.g. after a restart). Only the
    caller's own conversation is ever passed in; the next turn is authorised as usual."""
    if entry and not recall(user_id, conversation_id):
        remember(user_id, conversation_id, entry.get("student"), entry.get("course"), entry.get("resource"))


def is_follow_up(query: str) -> bool:
    return bool(FOLLOW_UP.search(query or ""))


def clear() -> None:
    _store.clear()
