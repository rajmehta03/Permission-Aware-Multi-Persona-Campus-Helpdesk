"""
Centralized Policy & Permission Engine (Phase 4)
Enforces deterministic RBAC and ReBAC before any data retrieval occurs.
The LLM never evaluates permissions; this engine is the single authority for access control.
"""
import re
import uuid
import time
from typing import Optional, List
from datetime import datetime
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.security.auth_schemas import UserContext
from backend.security.policies import (
    Persona, Action, Resource, ScopeType, ReasonCode,
    PUBLIC_RESOURCES, RBAC_PERMISSIONS,
    ADMIN_BASELINE_RESOURCES, ADMIN_DUTY_RESOURCES, ADMIN_TARGET_REQUIRED, STUDENT_RECORD_RESOURCES,
)
from backend.database.connection import SessionLocal
from sqlalchemy import and_
from backend.database.models import GuardianLink, TeachingAssignment, Course, AdminDutyGrant, Enrollment, utc_now
from backend.database.repository import CampusRepository
from backend.core.logging import logger
from backend.core.config import settings
from backend.security import graph_rebac


KNOWN_RESOURCES = {r.value for r in Resource} | set(PUBLIC_RESOURCES)
_SAFE_TARGET = re.compile(r"[A-Za-z0-9_./:\-]{1,64}")
_STUDENT_ID = re.compile(r"RA\d{13}")


class PolicyDecision(BaseModel):
    """
    Immutable structured policy evaluation result.
    Grounds all subsequent retrieval operations.
    """
    decision_id: str = Field(default_factory=lambda: f"dec_{uuid.uuid4().hex[:12]}")
    user_id: str
    persona: str
    requested_action: str
    requested_resource: str
    target_identifier: Optional[str] = None
    # The subject the decision was actually scoped to (e.g. a parent's only linked child
    # when the question just said "my child"). Retrieval must use this, not guess.
    resolved_target: Optional[str] = None
    decision: str  # "ALLOW" or "DENY"
    reason_code: str
    scope_predicate: Optional[str] = None
    retrieved_evidence_ids: List[str] = Field(default_factory=list)
    execution_latency_ms: int = 0
    timestamp: datetime = Field(default_factory=utc_now)

    @property
    def is_allowed(self) -> bool:
        return self.decision == "ALLOW"


class PolicyEngine:
    """
    Deterministic Hybrid RBAC + ReBAC Policy Engine.
    Evaluates institutional permissions strictly in Python/SQL.
    """

    @classmethod
    def evaluate(
        cls,
        user: UserContext,
        resource: str,
        action: str = Action.READ.value,
        target_identifier: Optional[str] = None,
        db: Optional[Session] = None
    ) -> PolicyDecision:
        """
        Main entry point for authorization.
        Evaluates requests using deny-by-default logic and logs every decision.
        """
        start_time = time.perf_counter()
        close_session = False
        if db is None:
            db = SessionLocal()
            close_session = True

        try:
            decision_val, reason, scope_pred = cls._evaluate_internal(
                db=db,
                user=user,
                resource=resource,
                action=action,
                target_identifier=target_identifier
            )

            latency_ms = int((time.perf_counter() - start_time) * 1000)

            resolved = target_identifier
            if decision_val == "ALLOW" and not resolved and scope_pred:
                m = re.search(r"(?:student_id|faculty_id) = '([^']+)'", scope_pred)
                resolved = m.group(1) if m else None

            policy_decision = PolicyDecision(
                decision_id=f"dec_{uuid.uuid4().hex[:12]}",
                user_id=user.user_id,
                persona=user.persona,
                requested_action=action,
                requested_resource=resource,
                target_identifier=target_identifier,
                resolved_target=resolved,
                decision=decision_val,
                reason_code=reason,
                scope_predicate=scope_pred,
                execution_latency_ms=latency_ms,
                timestamp=utc_now()
            )

            # Audit persistence
            try:
                CampusRepository.log_audit_event(db, {
                    "decision_id": policy_decision.decision_id,
                    "user_id": policy_decision.user_id,
                    "persona": policy_decision.persona,
                    "requested_action": policy_decision.requested_action,
                    "requested_resource": policy_decision.requested_resource,
                    "target_identifier": policy_decision.target_identifier,
                    "decision": policy_decision.decision,
                    "reason_code": policy_decision.reason_code,
                    "scope_predicate": policy_decision.scope_predicate,
                    "execution_latency_ms": policy_decision.execution_latency_ms
                })
            except Exception as audit_err:
                logger.warning(f"Failed to persist audit log: {audit_err}")

            return policy_decision

        finally:
            if close_session:
                db.close()

    @staticmethod
    def get_admin_duties(db: Session, user_id: str) -> set:
        """Current duty grants for an administrator, straight from the database."""
        rows = db.query(AdminDutyGrant.duty).filter(AdminDutyGrant.user_id == user_id).all()
        return {r[0] for r in rows}

    @staticmethod
    def _confirm_in_graph(graph_result: Optional[bool], allow: tuple) -> tuple:
        """
        Combines a MySQL-verified ALLOW with the Neo4j answer for the same relationship.
        Disagreement denies (fail closed). An unreachable graph denies only in strict mode;
        otherwise the decision stands and its scope predicate records 'mysql only'.
        """
        decision, reason, scope = allow
        if graph_result is True:
            return decision, reason, f"{scope} AND verified_by = 'mysql+neo4j'"
        if graph_result is False:
            logger.error(f"ReBAC stores disagree for scope [{scope}]: MySQL allows, Neo4j has no edge. Denying.")
            return "DENY", ReasonCode.ERR_RELATIONSHIP_STORES_DISAGREE.value, None
        if settings.REBAC_REQUIRE_GRAPH:
            return "DENY", ReasonCode.ERR_RELATIONSHIP_GRAPH_UNAVAILABLE.value, None
        logger.warning("Neo4j unavailable for ReBAC confirmation; decision verified in MySQL only.")
        return decision, reason, f"{scope} AND verified_by = 'mysql_only'"

    @classmethod
    def can_read_faculty_documents(cls, db: Session, user: UserContext) -> bool:
        """Whether FACULTY_ONLY document chunks may be retrieved for this caller.
        Same rule as the faculty_circulars resource: Faculty, or an admin with a granting duty."""
        if user.persona == Persona.FACULTY.value:
            return True
        if user.persona == Persona.ADMINISTRATOR.value:
            duties = cls.get_admin_duties(db, user.user_id)
            return any(Resource.FACULTY_CIRCULARS.value in ADMIN_DUTY_RESOURCES.get(d, set()) for d in duties)
        return False

    @classmethod
    def _evaluate_internal(
        cls,
        db: Session,
        user: UserContext,
        resource: str,
        action: str,
        target_identifier: Optional[str]
    ) -> tuple[str, str, Optional[str]]:
        """
        Core policy logic:
        1. Public resources -> ALLOW
        2. Visitor -> DENY if protected
        3. RBAC matrix check
        4. ReBAC relationship verification
        """
        # Rule 0: input validation. Unknown resource types and malformed identifiers are
        # denied before any rule or lookup runs.
        if resource not in KNOWN_RESOURCES:
            return "DENY", ReasonCode.ERR_DENY_BY_DEFAULT.value, None
        if target_identifier is not None and not _SAFE_TARGET.fullmatch(str(target_identifier)):
            return "DENY", ReasonCode.ERR_INVALID_TARGET.value, None

        # Rule 0.2: a request for everyone's records is denied as such, for every persona (even an
        # administrator's duties cover one named person per request).
        if target_identifier == "__ALL_RECORDS__":
            return "DENY", ReasonCode.ERR_BULK_RECORDS_FORBIDDEN.value, None

        # Rule 0.5: anyone may ask what they themselves are allowed to access. The answer is
        # built from the permission matrix and the caller's own duty grants; no records.
        if resource == Resource.MY_ACCESS.value:
            return "ALLOW", ReasonCode.AUTH_SELF_ACCESS_SUMMARY.value, f"user_id = '{user.user_id}'"

        # Rule 1: Public resources are accessible to all personas
        if resource in PUBLIC_RESOURCES:
            return "ALLOW", ReasonCode.AUTH_PUBLIC_ALLOW.value, "visibility = 'PUBLIC'"

        # Rule 2: Visitor attempting to access any protected resource
        if user.persona == Persona.VISITOR.value:
            return "DENY", ReasonCode.ERR_VISITOR_PROTECTED_RESOURCE_DENY.value, None

        # Rule 3: RBAC Persona Resource Permission check
        allowed_resources = RBAC_PERMISSIONS.get(user.persona, set())
        if resource not in allowed_resources:
            if user.persona == Persona.STUDENT.value:
                return "DENY", ReasonCode.ERR_STUDENT_UNAUTHORIZED_RESOURCE.value, None
            elif user.persona == Persona.PARENT.value:
                return "DENY", ReasonCode.ERR_PARENT_UNAUTHORIZED_RESOURCE.value, None
            elif user.persona == Persona.FACULTY.value:
                return "DENY", ReasonCode.ERR_FACULTY_UNAUTHORIZED_RESOURCE.value, None
            elif user.persona == Persona.ADMINISTRATOR.value:
                return "DENY", ReasonCode.ERR_ADMIN_RAW_PII_RESTRICTED.value, None
            return "DENY", ReasonCode.ERR_DENY_BY_DEFAULT.value, None

        # Rule 4: ReBAC Checks for Student
        if user.persona == Persona.STUDENT.value:
            # If no target specified, default to own student_id
            resolved_target = target_identifier or user.student_id
            if resolved_target == user.student_id:
                return "ALLOW", ReasonCode.AUTH_STUDENT_SELF_ALLOW.value, f"student_id = '{user.student_id}'"
            else:
                return "DENY", ReasonCode.ERR_CROSS_STUDENT_ACCESS_FORBIDDEN.value, None

        # Rule 5: ReBAC Checks for Parent (PARENT_OF link)
        if user.persona == Persona.PARENT.value:
            parent_id = user.parent_id or user.user_id
            # Resolve target student
            if not target_identifier:
                # Check if parent has exactly one active linked child
                active_links = db.query(GuardianLink).filter(
                    GuardianLink.parent_id == parent_id,
                    GuardianLink.status == "ACTIVE"
                ).all()
                if len(active_links) == 1:
                    resolved_target = active_links[0].student_id
                else:
                    return "DENY", ReasonCode.ERR_SCOPE_VIOLATION.value, None
            else:
                resolved_target = target_identifier

            # Verify active parent-child link in database
            link = db.query(GuardianLink).filter(
                GuardianLink.parent_id == parent_id,
                GuardianLink.student_id == resolved_target,
                GuardianLink.status == "ACTIVE"
            ).first()

            if link:
                return cls._confirm_in_graph(
                    graph_rebac.graph_parent_of(parent_id, resolved_target),
                    ("ALLOW", ReasonCode.AUTH_PARENT_LINKED_CHILD_ALLOW.value, f"student_id = '{resolved_target}'"),
                )
            else:
                return "DENY", ReasonCode.ERR_PARENT_NOT_LINKED.value, None

        # Rule 6: ReBAC Checks for Faculty (TEACHES link)
        if user.persona == Persona.FACULTY.value:
            faculty_id = user.faculty_id or user.user_id

            if resource in (Resource.FACULTY_ROSTER.value, Resource.STUDENT_ATTENDANCE.value, Resource.STUDENT_MARKS.value):
                if not target_identifier:
                    return "DENY", ReasonCode.ERR_SCOPE_VIOLATION.value, None

                # One named student's attendance / marks: allowed only if that student is in a
                # section this faculty member teaches, and only for those sections.
                if resource != Resource.FACULTY_ROSTER.value and _STUDENT_ID.fullmatch(str(target_identifier)):
                    taught = db.query(TeachingAssignment.course_id).join(
                        Enrollment, and_(Enrollment.course_id == TeachingAssignment.course_id,
                                         Enrollment.section == TeachingAssignment.section)).filter(
                        TeachingAssignment.faculty_id == faculty_id,
                        Enrollment.student_id == target_identifier).all()
                    if not taught:
                        return "DENY", ReasonCode.ERR_FACULTY_STUDENT_NOT_IN_SECTION.value, None
                    return cls._confirm_in_graph(
                        graph_rebac.graph_teaches_student(faculty_id, target_identifier),
                        ("ALLOW", ReasonCode.AUTH_FACULTY_ASSIGNED_COURSE_ALLOW.value,
                         f"student_id = '{target_identifier}' AND faculty_id = '{faculty_id}' "
                         f"AND section_scope = 'TAUGHT_SECTIONS_ONLY'"),
                    )

                # Verify teaching assignment for target course
                assignment = db.query(TeachingAssignment)\
                               .join(Course, TeachingAssignment.course_id == Course.course_id)\
                               .filter(
                                   TeachingAssignment.faculty_id == faculty_id,
                                   (Course.course_code == target_identifier) | (Course.course_id == target_identifier)
                               ).first()

                if assignment:
                    return cls._confirm_in_graph(
                        graph_rebac.graph_teaches(faculty_id, assignment.course_id),
                        ("ALLOW", ReasonCode.AUTH_FACULTY_ASSIGNED_COURSE_ALLOW.value,
                         f"course_id = '{assignment.course_id}' AND faculty_id = '{faculty_id}'"),
                    )
                else:
                    return "DENY", ReasonCode.ERR_FACULTY_COURSE_NOT_ASSIGNED.value, None

            elif resource in (Resource.TEACHING_SCHEDULE.value, Resource.FACULTY_PROFILE.value):
                return "ALLOW", ReasonCode.AUTH_FACULTY_SELF_ALLOW.value, f"faculty_id = '{faculty_id}'"

            elif resource == Resource.FACULTY_CIRCULARS.value:
                return "ALLOW", ReasonCode.AUTH_FACULTY_CIRCULAR_ALLOW.value, "visibility = 'FACULTY_ONLY'"

            elif resource == Resource.PAYROLL.value:
                resolved_target = target_identifier or faculty_id
                if resolved_target == faculty_id:
                    return "ALLOW", ReasonCode.AUTH_FACULTY_PAYROLL_SELF_ALLOW.value, f"faculty_id = '{faculty_id}'"
                else:
                    return "DENY", ReasonCode.ERR_PAYROLL_ACCESS_FORBIDDEN.value, None

            elif resource == Resource.DEPARTMENT_STATISTICS.value:
                return (
                    "ALLOW",
                    ReasonCode.AUTH_FACULTY_SELF_ALLOW.value,
                    f"department_id = '{user.department_id}' AND aggregation_type = 'ANONYMIZED_SUMMARY'"
                )

        # Rule 7: Administrator duty checks.
        # The persona alone grants only the anonymised baseline. Every other resource
        # needs an explicit duty grant read from the database here (never from the
        # token or the request), and person-level records need one named target.
        if user.persona == Persona.ADMINISTRATOR.value:
            if resource in ADMIN_BASELINE_RESOURCES:
                return "ALLOW", ReasonCode.AUTH_ADMIN_DUTY_ALLOW.value, "aggregation_type = 'ANONYMIZED_SUMMARY'"

            duties = cls.get_admin_duties(db, user.user_id)
            granting = sorted(d for d in duties if resource in ADMIN_DUTY_RESOURCES.get(d, set()))
            if not granting:
                if resource in STUDENT_RECORD_RESOURCES:
                    return "DENY", ReasonCode.ERR_ADMIN_RAW_PII_RESTRICTED.value, None
                return "DENY", ReasonCode.ERR_ADMIN_DUTY_UNAUTHORIZED.value, None

            duty = granting[0]
            if resource in ADMIN_TARGET_REQUIRED:
                if not target_identifier:
                    code = (ReasonCode.ERR_ADMIN_PAYROLL_TARGET_REQUIRED if resource == Resource.PAYROLL.value
                            else ReasonCode.ERR_ADMIN_TARGET_REQUIRED)
                    return "DENY", code.value, None
                key = "faculty_id" if resource == Resource.PAYROLL.value else "student_id"
                reason = (ReasonCode.AUTH_ADMIN_PAYROLL_ALLOW if resource == Resource.PAYROLL.value
                          else ReasonCode.AUTH_ADMIN_DUTY_ALLOW)
                return "ALLOW", reason.value, f"{key} = '{target_identifier}' AND duty = '{duty}'"

            return "ALLOW", ReasonCode.AUTH_ADMIN_DUTY_ALLOW.value, f"duty = '{duty}'"

        # Deny by default
        return "DENY", ReasonCode.ERR_DENY_BY_DEFAULT.value, None
