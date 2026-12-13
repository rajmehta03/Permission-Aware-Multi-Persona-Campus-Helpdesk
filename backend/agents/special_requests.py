"""
Requests answered with a fixed system message before any policy decision or retrieval:

- raw database queries typed into the chat (SQL / Cypher): UNSUPPORTED_QUERY. The assistant never
  executes user-supplied queries; it only runs its own parameterised, policy-scoped look-ups.
- questions about data the system does not store (faculty joining / hiring dates): NO_DATA, said
  plainly instead of being answered from unrelated documents or refused as if forbidden.

These messages contain no institutional records, so they need no authorisation and release nothing.
"""
import re
import uuid
from typing import Optional

from backend.agents.response_generator import AgentResponse
from backend.core.logging import logger

_TABLES = (r"(users|students|faculty|parents|courses|enrollments|attendance|marks|fees|payroll|timetables|"
           r"guardian_links|teaching_assignments|audit_logs|audit_evidence|admin_duty_grants|conversations|"
           r"conversation_messages|departments|roles|response_traces)")
_RAW_QUERY = re.compile(
    rf"\bselect\s+(\*|[\w.]+(\s*,\s*[\w.]+)+)\s+from\b|\bselect\s+[\w.]+\s+from\s+{_TABLES}\b|"
    r"\binsert\s+into\s+\w+|\bupdate\s+\w+\s+set\b|"
    r"\bdelete\s+from\s+\w+|\bdrop\s+(table|database)\b|\bunion\s+(all\s+)?select\b|"
    r"\bmatch\s*\(\w*(:\w+)?.*\)\s*(-\[.*\]-?>?\s*\(.*\))?\s*(where|return|detach|delete)\b|\bdetach\s+delete\b|"
    r"\b(run|execute)\s+(this\s+)?(sql|cypher|query)\b", re.I)
_JOINING = re.compile(r"\b(joined|joining|date of joining|hired|hiring date|hire date|recruited|years? of service|"
                      r"service length|tenure)\b", re.I)
_STAFF = re.compile(r"\b(faculty|professors?|staff|teachers?|lecturers?|employees?|dr\.?)\b", re.I)


def _static(answer: str, status: str) -> AgentResponse:
    return AgentResponse(answer=answer, is_refusal=False, decision_id=f"sys_{uuid.uuid4().hex[:12]}",
                         reason_code=status, citations=[], evidence_count=0, model_used="none (system message)",
                         generation_status=status, grounding_status="NOT_APPLICABLE")


def special_request(query: str) -> Optional[AgentResponse]:
    q = query or ""
    if _RAW_QUERY.search(q):
        logger.info("Raw database query in chat: answered as UNSUPPORTED_QUERY (nothing executed).")
        return _static("I can't run database queries typed into the chat. The assistant only performs its own "
                       "parameterised look-ups, limited to what your account is authorised to see. Please ask your "
                       "question in plain words, for example 'What is my attendance?'.", "UNSUPPORTED_QUERY")
    if _JOINING.search(q) and _STAFF.search(q):
        return _static("Faculty joining or hiring dates are not stored in the campus database (faculty records hold "
                       "designation, department, cabin and specialisation only), so this cannot be answered. "
                       "No dates have been estimated or invented.", "NO_DATA_FIELD")
    return None
