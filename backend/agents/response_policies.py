"""
Per-Persona Response Policies (#7)
Authorization decides WHAT may be retrieved. Response policies decide HOW it is
presented to each persona. They are enforced in two layers:
  1. Evidence shaping (deterministic): e.g. parents receive per-course summaries,
     not the raw assessment-by-assessment marks sheet, so the LLM never sees it.
  2. Prompt rules: tone, level of detail and what to point the user to.
"""
from collections import defaultdict
from typing import Any, Dict, List

from pydantic import BaseModel

from backend.security.policies import Persona


class ResponsePolicy(BaseModel):
    name: str
    detail_level: str          # "full", "summary", "course_scoped", "minimum_necessary", "public_only"
    max_tokens: int
    instructions: str


RESPONSE_POLICIES: Dict[str, ResponsePolicy] = {
    Persona.STUDENT.value: ResponsePolicy(
        name="STUDENT_SELF_SERVICE", detail_level="full", max_tokens=384,
        instructions=(
            "Audience: the student themself. Be clear and supportive. You may list their own "
            "per-assessment marks and per-course attendance. If attendance is below 75%, point out "
            "the eligibility rule and suggest contacting their faculty advisor."
        ),
    ),
    Persona.PARENT.value: ResponsePolicy(
        name="PARENT_SUMMARY", detail_level="summary", max_tokens=384,
        instructions=(
            "Audience: a verified parent or guardian. Give a short, plain-language SUMMARY of their "
            "child's progress (overall and per-course percentages, fee status). Do not reproduce "
            "assessment-by-assessment mark sheets. Suggest contacting the faculty advisor for detail."
        ),
    ),
    Persona.FACULTY.value: ResponsePolicy(
        name="FACULTY_COURSE_SCOPED", detail_level="course_scoped", max_tokens=400,
        instructions=(
            "Audience: a faculty member. Be concise and professional; a compact list or table is fine. "
            "Talk only about the course and section named in the evidence. Remind them that student "
            "records are confidential when listing individual students."
        ),
    ),
    Persona.ADMINISTRATOR.value: ResponsePolicy(
        name="ADMIN_MINIMUM_NECESSARY", detail_level="minimum_necessary", max_tokens=384,
        instructions=(
            "Audience: an administrator acting under a specific duty. Be formal and factual. Report "
            "only what the evidence contains for the named subject, with no commentary about other "
            "people. When the request is about one named person, say which person the figures are for."
        ),
    ),
    Persona.VISITOR.value: ResponsePolicy(
        name="VISITOR_PUBLIC", detail_level="public_only", max_tokens=384,
        instructions=(
            "Audience: a member of the public. Be welcoming and answer only from public documents. "
            "For anything personal or account-specific, direct them to the SRMIST admissions office."
        ),
    ),
}


def policy_for(persona: str) -> ResponsePolicy:
    return RESPONSE_POLICIES.get(persona, RESPONSE_POLICIES[Persona.VISITOR.value])


def summarize_marks(student_id: str, marks: List[Dict[str, Any]]) -> str:
    """Per-course averages instead of a raw assessment-level mark sheet (parent view)."""
    by_course = defaultdict(lambda: {"title": "", "got": 0.0, "max": 0.0, "n": 0})
    for m in marks:
        c = by_course[m["course_id"]]
        c["title"] = m.get("course_title", "")
        c["got"] += m["marks_obtained"]
        c["max"] += m["maximum_marks"]
        c["n"] += 1
    lines = [f"Academic progress summary for {student_id} (per-course averages, parent view):"]
    for cid, c in sorted(by_course.items()):
        pct = round(c["got"] / c["max"] * 100, 1) if c["max"] else 0.0
        band = "good standing" if pct >= 60 else "needs attention"
        lines.append(f"- {cid} ({c['title']}): average {pct}% across {c['n']} assessment(s) - {band}")
    if not by_course:
        lines.append("- No assessment records yet.")
    return "\n".join(lines)
