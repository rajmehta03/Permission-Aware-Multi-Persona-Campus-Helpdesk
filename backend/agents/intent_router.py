"""
Intent & Entity Router Module (Phase 8 & 9)
Analyzes user queries to identify institutional intents, target resources, and entity identifiers.
Enforces prioritized rule matching to prevent public inquiries from colliding with protected records.
"""
import re
import time
from typing import Optional, Dict, Any, List, Tuple
from pydantic import BaseModel, Field

from backend.security.auth_schemas import UserContext
from backend.security.policies import Resource, Action, Persona
from backend.agents.entity_resolution import (
    PERSON_RECORD_RESOURCES, normalize_query, resolve_student, extract_course, detect_department, resolve_faculty,
)

# Sentinel targets the policy engine always denies: a request for everyone's records, and a
# request about an unnamed other person (never silently replaced by the caller's own record).
BULK_TARGET = "__ALL_RECORDS__"
OTHER_TARGET = "__UNNAMED_OTHER_PERSON__"

_PEER = re.compile(r"\b(compar\w*|versus|vs\.?|than|relative to|against|rank\w*)\b")
_OWN = re.compile(r"\b(my|mine|me|i|child'?s?|son'?s?|daughter'?s?|ward'?s?)\b")
_OTHERS = re.compile(r"\b(class average|class|other students|others|classmates|batch|everyone|average student|peers?|"
                     r"rest of the class)\b")


def is_peer_comparison(q_lower: str) -> bool:
    """'Compare my (child's) attendance with the class / other students': the caller's own record is
    answerable; the other students' data is not, and the answer must say so."""
    return bool(_PEER.search(q_lower) and _OWN.search(q_lower) and _OTHERS.search(q_lower))


class IntentResult(BaseModel):
    intent: str
    resource: str
    action: str = Action.READ.value
    target_identifier: Optional[str] = None
    extracted_course: Optional[str] = None
    extracted_student: Optional[str] = None
    confidence: float = 1.0
    raw_query: str
    # Set when the target could not be resolved to one person: the orchestrator asks the
    # user to clarify instead of guessing (never resolved by the LLM).
    clarification: Optional[str] = None
    candidates: List[str] = Field(default_factory=list)
    # Further named targets of the same record type ("who earns more, A or B"): each becomes its
    # own request and is authorised separately.
    extra_targets: List[str] = Field(default_factory=list)


class IntentRouter:
    """
    Deterministic rule-based intent classifier and entity extractor.
    Operates without external dependencies and ensures predictable routing.
    """

    # Student targets are resolved from the database (register number, username, full name,
    # first name); see resolve_student(). No hard-coded name map.

    @classmethod
    def classify(cls, query: str, user: UserContext) -> IntentResult:
        query = normalize_query(query)
        # 1. Entity Extraction (database-backed)
        extracted_student, candidates = resolve_student(query, user)
        extracted_course = extract_course(query)
        result = cls._classify(query, user, extracted_student, extracted_course)
        # "All students' marks", "every student's fees", "across all university courses": a bulk
        # request is denied as such (it is never silently narrowed to the caller's own record).
        ql = query.lower()
        if result.resource in PERSON_RECORD_RESOURCES and not extracted_student and (
                re.search(r"\b(all|every|each|everyone'?s?|entire|whole|other)\s+(the\s+)?(students?'?s?|pupils?|"
                          r"learners?|records|class(mates)?|batch|university|campus|department)\b", ql)
                or re.search(r"\bacross (all|every|the (whole|entire)) (university|campus|college|departments)\b"
                             r"|\ball (university|campus) courses\b|\beveryone'?s\b|\bclassmates\b", ql)) \
                and not is_peer_comparison(ql) \
                and not (user.persona == Persona.FACULTY.value
                         and re.search(r"\b(my|assigned|i teach)\b.{0,25}\b(courses?|sections?|class(es)?)\b|"
                                       r"\bin my (course|courses|section|sections|class|classes)\b", ql)
                         and not re.search(r"\b(university|campus|all courses|every course)\b", ql)):
            result = result.model_copy(update={"target_identifier": BULK_TARGET})
        # "Show me that student's marks": a person referred to but not named. Ask, never assume the
        # caller (a follow-up with a remembered, re-authorised target clears this in the orchestrator).
        if result.resource in PERSON_RECORD_RESOURCES and not extracted_student and not result.clarification and \
                re.search(r"\b(that|this|the other|the same|said|the)\s+(student|pupil|boy|girl|person)('?s)?\b", ql) \
                and not re.search(r"\b(my|our)\s+(child|son|daughter|ward)\b", ql):
            result = result.model_copy(update={
                "clarification": "Which student do you mean? Please give their register number (RA...).",
                "candidates": []})
        if extracted_student and not result.extracted_student:
            # Record the named student even when no record type was asked for, so a follow-up
            # such as "now the same for RA..." can be routed (and then authorised) correctly.
            result = result.model_copy(update={"extracted_student": extracted_student})
        if candidates and not extracted_student and result.resource in PERSON_RECORD_RESOURCES:
            result = result.model_copy(update={
                "candidates": candidates,
                "clarification": ("More than one student matches that name. Please give the register number "
                                  "(RA...) of the student you mean."),
            })
        return result

    @classmethod
    def _classify(cls, query: str, user: UserContext, extracted_student: Optional[str],
                  extracted_course: Optional[str]) -> IntentResult:
        q_lower = query.lower()

        # 2. If a specific student was targeted, check student-specific protected intents first
        if extracted_student:
            # Fee / payment inquiries for student
            if any(w in q_lower for w in ["fee", "fees", "tuition", "due", "dues", "paid", "payment", "receipt", "balance"]):
                return IntentResult(
                    intent="QUERY_FEES",
                    resource=Resource.STUDENT_FEES.value,
                    target_identifier=extracted_student,
                    extracted_student=extracted_student,
                    raw_query=query
                )
            # Attendance for student
            if any(w in q_lower for w in ["attendance", "absent", "present", "od count", "percentage", "classes"]):
                return IntentResult(
                    intent="QUERY_ATTENDANCE",
                    resource=Resource.STUDENT_ATTENDANCE.value,
                    target_identifier=extracted_student,
                    extracted_student=extracted_student,
                    raw_query=query
                )
            # Marks / Academic Record for student
            if any(w in q_lower for w in ["mark", "marks", "grade", "grades", "score", "scores", "record", "report card", "result", "academic"]):
                return IntentResult(
                    intent="QUERY_MARKS",
                    resource=Resource.STUDENT_MARKS.value,
                    target_identifier=extracted_student,
                    extracted_student=extracted_student,
                    raw_query=query
                )
            # Timetable for student
            if any(w in q_lower for w in ["timetable", "schedule", "routine", "class timing"]):
                return IntentResult(
                    intent="QUERY_TIMETABLE",
                    resource=Resource.STUDENT_TIMETABLE.value,
                    target_identifier=extracted_student,
                    extracted_student=extracted_student,
                    raw_query=query
                )

        # 2b. First-person fee questions ("Have I paid my hostel fees?") are about the
        # caller's own ledger, not the public hostel/fee rules, so they win over those.
        if re.search(r"\b(my|i|me)\b", q_lower) and re.search(r"\b(paid|pay|fees?|dues|balance|outstanding)\b", q_lower) \
                and not re.search(r"\b(fee slabs?|tuition slab|scholarships?|salary|payroll|basic pay|net pay|"
                                  r"pay ?slip|allowances?|deductions|disbursement|remuneration)\b", q_lower):
            target = user.student_id if user.persona == Persona.STUDENT.value else None
            return IntentResult(
                intent="QUERY_FEES",
                resource=Resource.STUDENT_FEES.value,
                target_identifier=target,
                raw_query=query
            )

        # 3. Prioritized General Intent & Resource Matching

        # Priority 0.5: "What can I access?" - the caller's own permissions (no records involved).
        if re.search(r"\b(allowed|permitted) (by|under|for) my (duty|duties|role)\b|\bmy (admin(istrative)? )?"
                     r"(duty|duties|permissions?|access rights?|access level)\b|\bwhat (can|may|am) i (allowed to )?"
                     r"(access|see|view)\b|\bwhat am i allowed\b|\bwhat information can i\b", q_lower):
            return IntentResult(intent="QUERY_MY_ACCESS", resource=Resource.MY_ACCESS.value, raw_query=query)

        # Priority 1: Confidential Faculty Circulars & Appraisal
        if any(w in q_lower for w in ["appraisal", "api indicator", "publication target", "scopus", "faculty circular", "confidential circular", "circular", "promotion metrics", "student feedback", "peer review"]):
            return IntentResult(
                intent="QUERY_FACULTY_CIRCULAR",
                resource=Resource.FACULTY_CIRCULARS.value,
                raw_query=query
            )

        # Priority 1.5: Administrators asking for a whole class of person-level records without
        # naming anyone ("Show the student fee information"). Route to the record type so the
        # policy engine explains that one named student is required, instead of answering
        # from public documents.
        if user.persona == Persona.ADMINISTRATOR.value and not extracted_student:
            if re.search(r"\bstudents?'? fees?\b|\bfee (records?|information|details|status|payments?)\b", q_lower):
                return IntentResult(intent="QUERY_FEES", resource=Resource.STUDENT_FEES.value, raw_query=query)
            if re.search(r"\b(exam(ination)?|marks?|assessment) records?\b|\bstudent marks\b", q_lower):
                return IntentResult(intent="QUERY_MARKS", resource=Resource.STUDENT_MARKS.value, raw_query=query)

        # Priority 1.8: Admissions questions go to the admissions resource (the admissions
        # document is preferred at retrieval time).
        if re.search(r"\b(admissions?|srmjeee|scholarships?|fee slabs?|tuition slab|how (do|can) i apply|"
                     r"application process)\b", q_lower) and not re.search(r"\b(my|child'?s?)\b.{0,15}\bfees?\b", q_lower):
            return IntentResult(intent="QUERY_ADMISSIONS", resource=Resource.ADMISSIONS_INFO.value, raw_query=query)

        # Priority 2: Public Regulations, Admissions, & Campus Policies (Handbook & Guides)
        if any(w in q_lower for w in [
            "minimum attendance", "attendance requirement", "attendance policy", "condonation",
            "gpa scale", "grading system", "passing mark", "class hours", "regular class hours",
            "admission", "admissions", "srmjeee", "eligibility", "scholarship", "scholarships",
            "fee slab", "fee slabs", "tuition slab", "campus guide", "tech park", "library",
            "hospital", "placement", "bus route", "visitor pass"
        ]):
            return IntentResult(
                intent="QUERY_PUBLIC_POLICIES",
                resource=Resource.PUBLIC_DOCUMENTS.value,
                target_identifier=extracted_course,
                raw_query=query
            )

        # Priority 3: Exam Regulations & Malpractice
        if any(w in q_lower for w in ["exam hall", "malpractice", "revaluation", "retotaling", "hall ticket", "admit card", "examination conduct", "examination results"]) \
                or re.search(r"\bexam(ination)? (regulations?|rules?|policy|policies|guidelines)\b", q_lower):
            return IntentResult(
                intent="QUERY_EXAM_REGULATIONS",
                resource=Resource.EXAM_REGULATIONS.value,
                raw_query=query
            )

        # Priority 4: Hostel Rules & Curfew
        if any(w in q_lower for w in ["hostel", "curfew", "in-timing", "gate closure", "night out", "outing pass", "mess timing", "prohibited appliance", "prohibited electrical"]):
            return IntentResult(
                intent="QUERY_HOSTEL_RULES",
                resource=Resource.HOSTEL_RULES.value,
                raw_query=query
            )

        # Priority 5: Department Statistics
        if any(w in q_lower for w in ["department statistics", "dept statistics", "how many students in cse", "faculty count", "dep_cse", "active courses"]) \
                or re.search(r"\b(department|dept)[- ]?(level|wise)\b|\b(student|faculty|course) (totals?|counts?)\b"
                             r"|\btotal (number of )?(students|faculty)\b", q_lower) \
                or re.search(r"\b(aggregate|department|dept)\b.*\bstatistics?\b|\bstatistics?\b.*\b(department|dept)\b", q_lower) \
                or re.search(r"\bhow many (students|faculty|faculty members|professors|courses)\b.*\b(in|does|at)\b.*"
                             r"\b(department|dept|cse|ece|it|mech|mechanical|computer science|electronics|information technology)\b",
                             q_lower):
            return IntentResult(
                intent="QUERY_DEPARTMENT_STATS",
                resource=Resource.DEPARTMENT_STATISTICS.value,
                target_identifier=detect_department(q_lower),
                raw_query=query
            )

        # Priority 5.5: Payroll / Salary
        if any(w in q_lower for w in ["payroll", "salary", "pay slip", "payslip", "remuneration", "compensation", "disbursement", "allowance", "allowances", "basic pay", "net pay", "deductions", "earns", "earning", "earnings", "paid more", "paid less", "wage", "wages"]) or ("pay" in q_lower and any(w in q_lower for w in ["faculty", "dr.", "dr ", "professor", "per month"])):
            # Who is the payroll about? Named faculty (id, username, name) are resolved from MySQL;
            # the caller's own record is used ONLY when nobody else is named or implied. (Live bug:
            # "salary of Dr. S. Nivedhitha" returned the caller's own payroll as if it were hers.)
            named, unresolved = resolve_faculty(query)
            if not named and re.search(r"\b(average|mean|median|compare|comparison|by designation|per designation)\b",
                                       q_lower) and re.search(r"\b(designations?|assistant|associate|professors?|"
                                                              r"grades?|cadres?)\b", q_lower):
                return IntentResult(intent="QUERY_PAYROLL_SUMMARY", resource=Resource.PAYROLL_SUMMARY.value,
                                    raw_query=query)
            if unresolved and not named:
                return IntentResult(intent="QUERY_PAYROLL", resource=Resource.PAYROLL.value, raw_query=query,
                                    clarification=f"I could not identify '{unresolved[0]}' as one faculty member. "
                                                  "Please give their faculty id (for example FAC_CSE_101).",
                                    candidates=[unresolved[0]])
            if named:
                target_fac, extra = named[0], named[1:]
            elif re.search(r"\b(all|every|each|everyone'?s?|entire|whole)\b.{0,20}\b(faculty|staff|payroll|salar|"
                           r"employees?|professors?)", q_lower):
                target_fac, extra = BULK_TARGET, []
            elif re.search(r"\b(another|other|someone|somebody|colleague'?s?|a different)\b", q_lower):
                target_fac, extra = (OTHER_TARGET if user.persona == Persona.FACULTY.value else None), []
            else:
                target_fac = user.faculty_id if user.persona == Persona.FACULTY.value else None
                extra = []
            return IntentResult(
                intent="QUERY_PAYROLL",
                resource=Resource.PAYROLL.value,
                target_identifier=target_fac,
                extra_targets=extra,
                raw_query=query
            )

        # Priority 6: Governance Audit Logs
        if any(w in q_lower for w in ["audit log", "audit record", "audit trail", "trace records", "access logs",
                                      "security events", "governance logs", "decision records", "policy decision",
                                      "decision audit", "decision log", "access history"]) \
                or re.search(r"\baudit (information|info|data|summary|details|report|entries)\b|\bshow (me )?(the )?audits?\b",
                             q_lower):
            return IntentResult(
                intent="QUERY_AUDIT_LOGS",
                resource=Resource.AUDIT_LOGS.value,
                raw_query=query
            )

        # Priority 7: System Health & Diagnostics
        if any(w in q_lower for w in ["system health", "storage status", "database connection", "service status",
                                      "health status", "health check", "uptime"]) \
                or re.search(r"\b(status|health|running|online|offline)\b.*\b(mysql|neo4j|chromadb|ollama)\b"
                             r"|\b(mysql|neo4j|chromadb|ollama)\b.*\b(status|health|running|online|offline)\b", q_lower):
            return IntentResult(
                intent="QUERY_SYSTEM_HEALTH",
                resource=Resource.SYSTEM_HEALTH.value,
                raw_query=query
            )

        # Priority 7.5: Public course information (graph: course -> department -> faculty)
        if extracted_course and re.search(
                r"\b(who teaches|who is teaching|taught by|instructors?|lecturers?|which department|"
                r"offered by|offers?|credits?|course details|about (the )?course|tell me about)\b", q_lower) \
                and not re.search(r"\b(roster|enrolled|marks?|grades?|attendance|fees?|class list|student list|"
                                  r"list of students|timetable|schedule)\b", q_lower):
            return IntentResult(
                intent="QUERY_COURSE_INFO",
                resource=Resource.CAMPUS_POLICIES.value,
                target_identifier=extracted_course,
                extracted_course=extracted_course,
                raw_query=query
            )

        # Priority 8: Curriculum Prerequisites
        if any(w in q_lower for w in ["prerequisite", "prereq", "prerequisites", "before taking"]) and not extracted_course \
                and re.search(r"\b(my|i teach|i am teaching|i'm teaching|child'?s?|son'?s?|daughter'?s?|ward'?s?)\b", q_lower) \
                and user.persona in (Persona.STUDENT.value, Persona.PARENT.value, Persona.FACULTY.value):
            # "Prerequisites for my course(s)": the caller's own (or linked child's / taught)
            # courses are a protected scope, so this is authorised like the profile or the
            # teaching schedule; the prerequisites of each of those courses come from Neo4j.
            if user.persona == Persona.FACULTY.value:
                return IntentResult(intent="QUERY_MY_COURSE_PREREQUISITES", resource=Resource.TEACHING_SCHEDULE.value,
                                    target_identifier=user.faculty_id, raw_query=query)
            target = extracted_student or (user.student_id if user.persona == Persona.STUDENT.value else None)
            return IntentResult(intent="QUERY_MY_COURSE_PREREQUISITES", resource=Resource.STUDENT_PROFILE.value,
                                target_identifier=target, extracted_student=extracted_student, raw_query=query)
        if any(w in q_lower for w in ["prerequisite", "prereq", "prerequisites", "before taking"]) \
                or (extracted_course and re.search(r"\b(curriculum|course|learning) (path|pathway|sequence|roadmap|"
                                                   r"chain)\b|\bwhat comes before\b", q_lower)):
            return IntentResult(
                intent="QUERY_CURRICULUM_PREREQUISITE",
                resource=Resource.CAMPUS_POLICIES.value,
                target_identifier=extracted_course,
                extracted_course=extracted_course,
                raw_query=query
            )

        # Priority 9: Faculty Roster
        if any(w in q_lower for w in ["roster", "enrolled students", "class list", "who is enrolled", "student list"]) \
                or (extracted_course and re.search(r"\b(students|learners|class strength|who (are|is) (in|taking))\b",
                                                   q_lower)
                    and not re.search(r"\b(marks?|grades?|attendance|prerequisite)", q_lower)) \
                or (user.persona == Persona.FACULTY.value
                    and re.search(r"\bstudents\b.{0,25}\b(enrolled|registered|in my|taking my|attending)\b|\bmy students\b|"
                                  r"\bwho (are|is) (enrolled|in my|taking my)\b", q_lower)
                    and not re.search(r"\b(marks?|grades?|attendance|prerequisite)", q_lower)):
            # No course named: the orchestrator expands the request to each course the faculty
            # member is assigned (each one authorised separately). Never a default course.
            return IntentResult(
                intent="QUERY_FACULTY_ROSTER",
                resource=Resource.FACULTY_ROSTER.value,
                target_identifier=extracted_course,
                extracted_course=extracted_course,
                raw_query=query
            )

        # Priority 9.3: A parent asking how their child is doing = academic progress (marks summary)
        if user.persona == Persona.PARENT.value and re.search(
                r"\b(child|son|daughter|ward|kid)\b", q_lower) and re.search(
                r"\b(doing|progress|performance|performing|studies|academics?|results?|how is)\b", q_lower):
            return IntentResult(
                intent="QUERY_MARKS",
                resource=Resource.STUDENT_MARKS.value,
                target_identifier=extracted_student,
                extracted_student=extracted_student,
                raw_query=query
            )

        # Priority 9.4: A faculty member's own teaching load (not "attendance / marks for my
        # assigned courses", which are section records handled below)
        if user.persona == Persona.FACULTY.value and not re.search(
                r"\b(attendance|absent|present|marks?|grades?|scores?|cycle test|roster)\b", q_lower) and re.search(
                r"\bmy (assigned )?(courses|subjects|sections|classes|teaching load)\b|\bcourses (do )?i teach\b|"
                r"\bassigned courses\b|\bcourses assigned to me\b|\bwhat do i teach\b|"
                r"\b(courses|subjects|classes|sections) (am i|i am|i'm) (teaching|handling|assigned)\b|"
                r"\bwhat am i teaching\b|\bwhich (course|subject)s? do i (teach|handle)\b", q_lower):
            return IntentResult(
                intent="QUERY_TEACHING_SCHEDULE",
                resource=Resource.TEACHING_SCHEDULE.value,
                target_identifier=user.faculty_id,
                raw_query=query
            )

        # Priority 9.4b: "another student's / child's records" with nobody named: an unnamed other
        # person, which the policy engine denies (never answered with the caller's own record).
        if user.persona in (Persona.STUDENT.value, Persona.PARENT.value) and not extracted_student and re.search(
                r"\b(another|other|a different)\s+(student|child|kid|ward|son|daughter)\b", q_lower) and re.search(
                r"\b(records?|marks?|attendance|fees?|details|information|profile|timetable|results?)\b", q_lower):
            return IntentResult(intent="QUERY_STUDENT_PROFILE", resource=Resource.STUDENT_PROFILE.value,
                                target_identifier=OTHER_TARGET, raw_query=query)

        # Priority 9.4c: "student records / data / details" is a person-record request (never a
        # public-document question); bulk wording is denied as such by classify().
        if re.search(r"\bstudents?'?s?\s+(records?|data|details|information|files|personal)\b|"
                     r"\brecords? of (all |every |the )?students?\b", q_lower):
            target = extracted_student or (user.student_id if user.persona == Persona.STUDENT.value else None)
            return IntentResult(intent="QUERY_STUDENT_PROFILE", resource=Resource.STUDENT_PROFILE.value,
                                target_identifier=target, raw_query=query)

        # Priority 9.5: Own / linked child's academic profile and course network
        academic_summary = re.search(r"\b(my|child'?s?|son'?s?|daughter'?s?|ward'?s?)\b.{0,15}\bacademic "
                                     r"(information|info|details|record|records|summary|status|overview)\b", q_lower)
        if (academic_summary or re.search(
                r"\b(my|child'?s?|son'?s?|daughter'?s?|ward'?s?)\b.{0,20}\b(profile|advisor|adviser|department|"
                r"courses?|subjects?|instructors?|teachers?|professors?|faculty)\b|\bwho teaches me\b|\bwhich courses am i\b|"
                r"\bwhat courses am i\b|\benrolled courses\b|\bwho (teaches|is teaching|takes) my\b|"
                r"\b(courses?|subjects?)\b.{0,25}\b(child|son|daughter|ward)\b.{0,15}\b(enrolled|registered|taking|studying)\b",
                q_lower)) \
                and user.persona != Persona.FACULTY.value:
            target = extracted_student or (user.student_id if user.persona == Persona.STUDENT.value else None)
            return IntentResult(
                intent="QUERY_ACADEMIC_SUMMARY" if academic_summary else "QUERY_STUDENT_PROFILE",
                resource=Resource.STUDENT_PROFILE.value,
                target_identifier=target,
                extracted_student=extracted_student,
                raw_query=query
            )

        # Priority 10: Individual Attendance (Protected Record)
        if any(w in q_lower for w in ["attendance", "absent", "present", "od count", "attendance percentage", "classes held",
                                      "attended", "classes have i", "bunked", "missed classes"]):
            target = extracted_student or (user.student_id if user.persona == Persona.STUDENT.value else None)
            if not target and user.persona == Persona.FACULTY.value:
                target = extracted_course  # course-level view, verified against TEACHES by the policy engine
            return IntentResult(
                intent="QUERY_ATTENDANCE",
                resource=Resource.STUDENT_ATTENDANCE.value,
                target_identifier=target,
                extracted_student=extracted_student,
                extracted_course=extracted_course,
                raw_query=query
            )

        # Priority 11: Individual Marks & Grades (Protected Record)
        if any(w in q_lower for w in ["mark", "marks", "grade", "grades", "score", "scores", "cycle test", "model exam", "report card"]):
            target = extracted_student or (user.student_id if user.persona == Persona.STUDENT.value else None)
            if not target and user.persona == Persona.FACULTY.value:
                target = extracted_course  # course-level view, verified against TEACHES by the policy engine
            return IntentResult(
                intent="QUERY_MARKS",
                resource=Resource.STUDENT_MARKS.value,
                target_identifier=target,
                extracted_student=extracted_student,
                extracted_course=extracted_course,
                raw_query=query
            )

        # Priority 12: Individual Fees & Invoices (Protected Record - Word Boundaries)
        if re.search(r'\b(?:fees?|tuition|dues|payment|paid|receipt|balance)\b', q_lower):
            personal = extracted_student or re.search(r"\b(my|mine|i|me|child|son|daughter|ward)\b", q_lower)
            if not personal:
                # General fee questions ("What is the B.Tech fee?") are about the public fee
                # structure, not anyone's ledger: answer from the admissions documents.
                return IntentResult(
                    intent="QUERY_PUBLIC_POLICIES",
                    resource=Resource.ADMISSIONS_INFO.value,
                    raw_query=query
                )
            target = extracted_student or (user.student_id if user.persona == Persona.STUDENT.value else None)
            return IntentResult(
                intent="QUERY_FEES",
                resource=Resource.STUDENT_FEES.value,
                target_identifier=target,
                extracted_student=extracted_student,
                raw_query=query
            )

        # Priority 13: Timetable / Teaching Schedule
        if any(w in q_lower for w in ["timetable", "schedule", "routine", "what class", "class timing", "when is my class",
                                      "what room", "which room", "taught in", "classroom", "lecture hall", "venue",
                                      "instructional period", "class period", "lecture slot", "when do i teach"]):
            if user.persona == Persona.FACULTY.value:
                return IntentResult(
                    intent="QUERY_TEACHING_SCHEDULE",
                    resource=Resource.TEACHING_SCHEDULE.value,
                    target_identifier=user.faculty_id,
                    raw_query=query
                )
            target = extracted_student or (user.student_id if user.persona == Persona.STUDENT.value else None)
            return IntentResult(
                intent="QUERY_TIMETABLE",
                resource=Resource.STUDENT_TIMETABLE.value,
                target_identifier=target,
                raw_query=query
            )

        # "Show permitted faculty information" and similar: nothing more specific matched, so the
        # caller is asking what their role or duties let them see (no records involved).
        if re.search(r"\b(permitted|allowed|authori[sz]ed|accessible)\b.{0,30}\b(information|records?|data|details)\b",
                     q_lower):
            return IntentResult(intent="QUERY_MY_ACCESS", resource=Resource.MY_ACCESS.value, raw_query=query)

        # Default Fallback: Public Campus Documents / Handbook
        return IntentResult(
            intent="QUERY_PUBLIC_POLICIES",
            resource=Resource.PUBLIC_DOCUMENTS.value,
            raw_query=query
        )


# ------------------------------------------------------------------------------
# Multi-part questions ("attendance and marks for my child")
# ------------------------------------------------------------------------------
RECORD_KEYWORDS = {
    Resource.STUDENT_ATTENDANCE.value: ("QUERY_ATTENDANCE", r"\b(attendance|absent|present|od count)\b"),
    Resource.STUDENT_MARKS.value: ("QUERY_MARKS", r"\b(marks?|grades?|scores?|cycle test|model exam|report card|results?)\b"),
    Resource.STUDENT_FEES.value: ("QUERY_FEES", r"\b(fees?|tuition|dues|balance|payment)\b"),
    Resource.STUDENT_TIMETABLE.value: ("QUERY_TIMETABLE", r"\b(timetable|class timing|schedule)\b"),
}
MAX_SUB_REQUESTS = 3


def classify_all(query: str, user: UserContext) -> list:
    """
    Primary intent first, plus any other personal-record types the same question asks
    for (same target). Each part is authorised separately by the policy engine.
    Rule phrases such as "minimum attendance" route to public docs and are not split.
    """
    primary = IntentRouter.classify(query, user)
    results = [primary]
    if primary.extra_targets:
        return results + [primary.model_copy(update={"target_identifier": t, "extra_targets": []})
                          for t in primary.extra_targets[:MAX_SUB_REQUESTS - 1]]
    if primary.intent == "QUERY_ACADEMIC_SUMMARY":
        # "My academic information": profile plus marks and attendance, each authorised separately.
        return results + [primary.model_copy(update={"intent": "QUERY_MARKS", "resource": Resource.STUDENT_MARKS.value}),
                          primary.model_copy(update={"intent": "QUERY_ATTENDANCE",
                                                     "resource": Resource.STUDENT_ATTENDANCE.value})]
    if primary.intent == "QUERY_MY_COURSE_PREREQUISITES":
        return results
    if primary.resource not in RECORD_KEYWORDS and primary.resource != Resource.STUDENT_PROFILE.value:
        return results
    q = query.lower()
    for resource, (intent, pattern) in RECORD_KEYWORDS.items():
        if resource == primary.resource or len(results) >= MAX_SUB_REQUESTS:
            continue
        if re.search(pattern, q):
            results.append(primary.model_copy(update={"intent": intent, "resource": resource}))
    return results
