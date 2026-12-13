"""
Authorised retrieval scope.

An AuthorizedScope is derived ONLY from an ALLOW PolicyDecision produced by the policy
engine. Retrievers (Neo4j graph, MySQL repository calls, MCP tools) take a scope object
instead of free identifiers, so the subject they read is the subject the policy engine
approved. Retrievers validate that the scope fits the query; they never decide access.

The scope predicate is written by the policy engine itself (trusted), never by the user.
"""
import re
from typing import Optional

from pydantic import BaseModel, ConfigDict

from backend.security.auth_schemas import UserContext
from backend.security.policies import Persona, Resource

_KEY = re.compile(r"\b(student_id|faculty_id|course_id|department_id|duty) = '([^']+)'")


class ScopeError(PermissionError):
    """A retriever was called without a scope that covers the requested subject."""


class AuthorizedScope(BaseModel):
    model_config = ConfigDict(frozen=True)

    decision_id: str
    user_id: str
    persona: str
    resource: str
    reason_code: str
    student_id: Optional[str] = None
    faculty_id: Optional[str] = None
    course_id: Optional[str] = None
    department_id: Optional[str] = None
    duty: Optional[str] = None
    predicate: Optional[str] = None

    @classmethod
    def from_decision(cls, decision, user: UserContext) -> "AuthorizedScope":
        """Builds the scope of an ALLOW decision. Raises ScopeError for DENY."""
        if not getattr(decision, "is_allowed", False):
            raise ScopeError(f"No retrieval scope for a {decision.decision} decision")
        found = dict(_KEY.findall(decision.scope_predicate or ""))
        student = found.get("student_id")
        if not student and decision.resolved_target and decision.requested_resource in (
                Resource.STUDENT_ATTENDANCE.value, Resource.STUDENT_MARKS.value, Resource.STUDENT_FEES.value,
                Resource.STUDENT_TIMETABLE.value, Resource.STUDENT_PROFILE.value) \
                and user.persona != Persona.FACULTY.value:
            student = decision.resolved_target
        faculty = found.get("faculty_id")
        if user.persona == Persona.FACULTY.value and not faculty:
            faculty = user.faculty_id  # a faculty member's own scope
        return cls(
            decision_id=decision.decision_id, user_id=user.user_id, persona=user.persona,
            resource=decision.requested_resource, reason_code=decision.reason_code,
            student_id=student, faculty_id=faculty, course_id=found.get("course_id"),
            department_id=found.get("department_id"), duty=found.get("duty"),
            predicate=decision.scope_predicate,
        )

    def require(self, field: str, value: Optional[str] = None) -> str:
        """Returns the scoped value of `field`; if `value` is given it must match."""
        scoped = getattr(self, field, None)
        if not scoped:
            raise ScopeError(f"Scope {self.decision_id} does not cover a {field}")
        if value is not None and value != scoped:
            raise ScopeError(f"Scope {self.decision_id} covers {field}={scoped}, not {value}")
        return scoped
