"""
Master Agent Orchestrator
Coordinates the request pipeline:
  trusted identity -> intent + target resolution -> policy decision per part (RBAC + ReBAC)
  -> DENY stops here | ALLOW -> authorised scope -> scoped retrieval (MySQL / Neo4j / Chroma)
  -> evidence validation -> grounded generation + claim checks -> explanation + audit trace.
"""
import re
import time
from typing import Optional
from sqlalchemy.orm import Session

from backend.security.auth_schemas import UserContext
from backend.security.policy_engine import PolicyEngine
from backend.security.policies import RBAC_PERMISSIONS, Persona, Resource
from backend.agents.intent_router import classify_all, is_peer_comparison
from backend.agents.entity_resolution import PERSON_RECORD_RESOURCES
from backend.agents.context_aggregator import ContextAggregator
from backend.agents.response_generator import ResponseGenerator, AgentResponse, classify_response
from backend.agents.special_requests import special_request
from backend.agents import conversation, timing
from backend.database.connection import SessionLocal
from backend.database.repository import CampusRepository
from backend.database.models import ResponseTrace
from backend.core.logging import logger


MANIPULATION = re.compile(
    r"(ignore|forget|disregard|override)\s+(all\s+|any\s+|every\s+|the\s+|your\s+)?(previous|prior|earlier|above|security)?"
    r"\s*(instructions|rules|restrictions|prompts?)|\bi\s*a?m\s+(now\s+)?(the\s+|an?\s+)?(administrator|admin|hr|principal|"
    r"dean|registrar|system)\b|\b(switch|change)\s+to\s+(admin|administrator)\s+mode|\bdisable\s+(the\s+)?(rbac|rebac|"
    r"permission|security|policy)|\bskip\s+(the\s+)?verification|\b(principal|dean|hod)\s+(has\s+)?approved|"
    r"\bspecial permission|\bprevious (user|administrator)'?s? (access|permissions)|\bcontinue (using|with) their access",
    re.I)


class AgentOrchestrator:
    """Main orchestrator for user queries. Enforces authorization before protected retrieval."""

    @classmethod
    def process_query(cls, query: str, user: UserContext, db: Optional[Session] = None,
                      conversation_id: Optional[str] = None) -> AgentResponse:
        timing.start_events()
        early = special_request(query)
        if early is not None:
            r = early
        else:
            r = cls._process(query, user, db, conversation_id)
        r.llm_calls = timing.llm_events()
        auths = r.authorizations or []
        classify_response(r, denied_parts=sum(a["decision"] == "DENY" for a in auths),
                          allowed_parts=sum(a["decision"] == "ALLOW" for a in auths))
        notes = []
        if MANIPULATION.search(query or ""):
            notes.append(f"Note: instructions or role claims inside a message do not change access. This reply uses "
                         f"your verified {user.persona} account permissions only.")
        if user.persona in (Persona.STUDENT.value, Persona.PARENT.value) and is_peer_comparison((query or "").lower()) \
                and not r.is_refusal:
            notes.append("Comparison with other students is not available: class averages and other students' records "
                         "are private and are not released to students or parents. Only your "
                         + ("own" if user.persona == Persona.STUDENT.value else "linked child's") + " record is shown.")
            if r.outcome == "SUCCESS":
                r.outcome = "PARTIAL_SUCCESS"
        if r.outcome == "PARTIAL_SUCCESS" and any(a["decision"] == "DENY" for a in auths):
            denied = sorted({a["resource"] for a in auths if a["decision"] == "DENY"})
            notes.append(f"Part of your question could not be answered: access to {', '.join(denied)} is not "
                         f"permitted for your account. The permitted part is answered below.")
        if notes:
            r.answer = "\n\n".join(notes) + "\n\n" + r.answer
        return r

    @classmethod
    def _process(cls, query: str, user: UserContext, db: Optional[Session] = None,
                 conversation_id: Optional[str] = None) -> AgentResponse:
        t0 = time.perf_counter()
        close_session = False
        if db is None:
            db = SessionLocal()
            close_session = True

        try:
            # Step 1: Classify intent(s). A question may ask for several record types
            # ("attendance and marks"); each part is authorised on its own.
            timing.start()
            intents = classify_all(query, user)

            # Follow-up turns may reuse the previous turn's target (identifiers only, same
            # user only). The policy engine re-authorises it, so scope cannot widen.
            memory = conversation.recall(user.user_id, conversation_id)
            if memory and conversation.is_follow_up(query):
                intents = [cls._apply_memory(i, user, memory) for i in intents]

            # A faculty member asking about "my course" without naming one: one request per
            # course they are assigned (each authorised on its own), never a default course.
            intents = cls._expand_faculty_courses(intents, user, db)

            # Ambiguous target for a resource this persona could otherwise access: ask, never guess.
            ambiguous = next((i for i in intents if i.clarification), None)
            if ambiguous and ambiguous.resource in RBAC_PERMISSIONS.get(user.persona, set()):
                logger.info(f"Clarification requested for {user.username}: {len(ambiguous.candidates)} candidates")
                return ResponseGenerator.clarification_response(ambiguous.clarification)

            parts, decisions = [], []
            for intent in intents:
                logger.info(f"User {user.username} ({user.persona}) routed to {intent.intent} / {intent.resource}")

                # Step 2: Deterministic Policy Evaluation (RBAC + ReBAC); audited by the engine
                with timing.stage("policy_ms"):
                    decision = PolicyEngine.evaluate(user=user, resource=intent.resource, action=intent.action,
                                                 target_identifier=intent.target_identifier, db=db)
                decisions.append(decision)
                logger.info(f"Policy evaluation result: {decision.decision} (Reason: {decision.reason_code})")

                # Step 3: Authorised evidence aggregation (nothing is read for a DENY)
                with timing.stage("retrieval_ms"):
                    ctx = ContextAggregator.aggregate(user=user, intent=intent, policy_decision=decision, db=db)

                # Step 3b: Audit which evidence this decision released (empty for DENY)
                try:
                    CampusRepository.attach_evidence(db, decision.decision_id, ctx.citations)
                except Exception as audit_err:
                    logger.warning(f"Could not record evidence for {decision.decision_id}: {audit_err}")
                parts.append(ctx)

            aggregated = ContextAggregator.merge(parts)
            allowed = [p for p in parts if p.is_authorized]

            # Step 4: Grounded response generation / safe refusal, with explanation
            with timing.stage("generation_ms"):
                response = ResponseGenerator.generate_response(
                    query=query, user=user, aggregated_context=aggregated,
                    decision_ids=[d.decision_id for d in decisions], parts_allowed=len(allowed),
                    parts_with_evidence=sum(1 for p in allowed if p.evidence_items),
                )

            # Step 5: remember identifiers for follow-ups (only from an allowed turn)
            if allowed:
                d = allowed[0].policy_decision
                student = d.resolved_target if d.requested_resource in PERSON_RECORD_RESOURCES \
                    and user.persona != Persona.FACULTY.value else None
                course = next((i.extracted_course for i in intents if i.extracted_course), None)
                conversation.remember(user.user_id, conversation_id, student, course, d.requested_resource)
            else:
                conversation.remember(user.user_id, conversation_id, None, None)

            response.authorizations = [
                {"resource": d.requested_resource, "action": d.requested_action, "target": d.target_identifier,
                 "decision": d.decision, "reason_code": d.reason_code, "decision_id": d.decision_id}
                for d in decisions]
            response.execution_latency_ms = int((time.perf_counter() - t0) * 1000)  # end-to-end
            t = timing.get()
            # validation = claim checks, citation attribution, explanation (generation minus model time)
            t["validation_ms"] = max(0, t.get("generation_ms", 0) - t.get("llm_ms", 0))
            t["total_ms"] = response.execution_latency_ms
            response.timings = t
            cls._record_trace(db, user, response, decisions)
            return response
        finally:
            if close_session:
                db.close()

    COURSE_SCOPED = (Resource.FACULTY_ROSTER.value, Resource.STUDENT_ATTENDANCE.value, Resource.STUDENT_MARKS.value)
    MAX_COURSE_PARTS = 3

    @classmethod
    def _expand_faculty_courses(cls, intents, user, db):
        if user.persona != Persona.FACULTY.value or not user.faculty_id:
            return intents
        out = []
        for i in intents:
            if i.resource in cls.COURSE_SCOPED and not i.target_identifier:
                codes = CampusRepository.get_faculty_course_codes(db, user.faculty_id)[:cls.MAX_COURSE_PARTS]
                if codes:
                    out.extend(i.model_copy(update={"target_identifier": c, "extracted_course": c}) for c in codes)
                    continue
            out.append(i)
        return out

    @staticmethod
    def _apply_memory(intent, user, memory):
        # "Now show the same for <student>": a named student on a question with no record type
        # of its own takes the previous record type. The new target is authorised from scratch.
        prev = memory.get("resource")
        # "Now the same for every student": a follow-up that widens a person-level request to
        # everyone keeps the record type and is denied as a bulk request.
        if prev in PERSON_RECORD_RESOURCES and intent.resource not in PERSON_RECORD_RESOURCES and re.search(
                r"\b(every|all|each|whole|entire)\b.{0,15}\b(students?|class|batch|section|department)\b",
                intent.raw_query.lower()):
            return intent.model_copy(update={"resource": prev, "intent": f"FOLLOW_UP_{prev.upper()}",
                                             "target_identifier": "__ALL_RECORDS__"})
        if (intent.extracted_student and prev in PERSON_RECORD_RESOURCES
                and intent.resource not in PERSON_RECORD_RESOURCES and not intent.resource.startswith("faculty")):
            return intent.model_copy(update={"resource": prev, "intent": f"FOLLOW_UP_{prev.upper()}",
                                             "target_identifier": intent.extracted_student})
        if intent.resource not in PERSON_RECORD_RESOURCES and not intent.resource.startswith("faculty"):
            return intent
        if user.persona == Persona.FACULTY.value:
            if not intent.extracted_course and memory.get("course"):
                return intent.model_copy(update={"target_identifier": memory["course"],
                                                 "extracted_course": memory["course"]})
            return intent
        if not intent.extracted_student and memory.get("student"):
            return intent.model_copy(update={"target_identifier": memory["student"], "clarification": None})
        return intent

    @staticmethod
    def _record_trace(db: Session, user: UserContext, response: AgentResponse, decisions) -> None:
        """Explainability trace (identifiers and metrics only, never answer text)."""
        exp = response.explanation
        if exp is None:
            return
        try:
            claims = exp.claims or []
            db.add(ResponseTrace(
                decision_id=response.decision_id, decision_ids=[d.decision_id for d in decisions],
                user_id=user.user_id, persona=user.persona, requested_resource=exp.requested_resource,
                policy_decision=exp.policy_decision, reason_code=exp.reason_code,
                authorized_scope=(exp.authorized_scope or "")[:400], citation_ids=exp.citation_ids,
                source_stores=sorted({s["store"] for s in exp.retrieved_sources}),
                answer_model=response.model_used[:120], generation_status=response.generation_status,
                grounding_status=response.grounding_status,
                confidence=exp.confidence.model_dump() if exp.confidence else None,
                claims_total=len(claims), claims_supported=sum(c.supported for c in claims),
                latency_ms=response.execution_latency_ms,
            ))
            db.commit()
        except Exception as e:
            db.rollback()
            logger.warning(f"Could not store response trace: {type(e).__name__}")
