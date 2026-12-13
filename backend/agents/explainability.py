"""
Explainability layer: a structured explanation for every response, plus claim-level
grounding checks on the generated answer.

Everything here is computed deterministically from the policy decision, the authorised
evidence and the answer text. Nothing is asked of the LLM.

Confidence signals (all in [0, 1]; each answers a different question):
  retrieval_relevance  How similar were the retrieved DOCUMENT chunks to the question?
                       Mean cosine similarity of the vector evidence (embedding model).
                       Keyed MySQL / Neo4j lookups are exact matches on the authorised
                       subject, so they are reported as "exact" and not averaged in.
  evidence_coverage    Did every allowed part of the question get evidence from the store
                       responsible for it? (allowed parts with evidence / allowed parts)
  citation_coverage    Share of factual answer sentences that carry at least one VALID
                       citation (a tag that names evidence actually supplied).
  grounding_score      Share of factual sentences whose content is supported by the cited
                       (or, if uncited, any) evidence: every number in the sentence must
                       appear in that evidence and most content words must overlap.
  overall              min(evidence_coverage, citation_coverage, grounding_score), labelled
                       HIGH >= 0.8, MEDIUM >= 0.5, else LOW.

Limitations: these are lexical checks. A high score means "the sentence restates the
supplied evidence", not "the sentence is true", and a cosine similarity is not evidence
of correctness. Paraphrases with no shared words can be marked unsupported (false
negatives); a sentence that reuses evidence words in a wrong way can pass (false
positives). The evaluation reports an NLI/LLM-judge faithfulness score separately.
"""
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from backend.security.policies import ReasonCode

TAG_RE = re.compile(r"\[[A-Z][A-Z0-9_]*#[^\]\s]+\]")
NUM_RE = re.compile(r"\d+(?:[.,]\d+)?")
WORD_RE = re.compile(r"[a-z][a-z0-9]{2,}")
STOP = set("""the and for with that this from are was were has have had not but you your their there
which what when where who whom will would can could should may might also into than then them they
its our out per any all each very more most such only over under based official verified records
record institutional evidence according shows show shown provided following information details
please note following total""".split())

POLICY_EXPLANATIONS = {
    ReasonCode.AUTH_PUBLIC_ALLOW.value: "Public institutional information is available to every persona.",
    ReasonCode.AUTH_STUDENT_SELF_ALLOW.value: "Students may view their own records.",
    ReasonCode.AUTH_PARENT_LINKED_CHILD_ALLOW.value: "A verified, active parent-of link to this student exists.",
    ReasonCode.AUTH_FACULTY_ASSIGNED_COURSE_ALLOW.value: "You are assigned to teach this course (TEACHES verified).",
    ReasonCode.AUTH_FACULTY_SELF_ALLOW.value: "Faculty may view their own schedule, profile and department summaries.",
    ReasonCode.AUTH_FACULTY_CIRCULAR_ALLOW.value: "Faculty circulars are visible to faculty members.",
    ReasonCode.AUTH_ADMIN_DUTY_ALLOW.value: "Your administrative duty grant covers this resource.",
    ReasonCode.AUTH_ADMIN_PAYROLL_ALLOW.value: "Your HR duty grant covers payroll for one named faculty member.",
    ReasonCode.AUTH_FACULTY_PAYROLL_SELF_ALLOW.value: "Faculty may view their own payroll.",
    ReasonCode.ERR_VISITOR_PROTECTED_RESOURCE_DENY.value: "Visitors can access public information only.",
    ReasonCode.ERR_CROSS_STUDENT_ACCESS_FORBIDDEN.value: "Students can only view their own records.",
    ReasonCode.ERR_STUDENT_UNAUTHORIZED_RESOURCE.value: "This resource is not available to students.",
    ReasonCode.ERR_PARENT_NOT_LINKED.value: "No verified parent link exists for the requested student.",
    ReasonCode.ERR_PARENT_UNAUTHORIZED_RESOURCE.value: "This resource is not available to parents.",
    ReasonCode.ERR_FACULTY_COURSE_NOT_ASSIGNED.value: "You are not assigned to teach the requested course.",
    ReasonCode.ERR_FACULTY_STUDENT_NOT_IN_SECTION.value: "That student is not enrolled in any section you teach.",
    ReasonCode.AUTH_SELF_ACCESS_SUMMARY.value: "Anyone may see a summary of their own access permissions.",
    ReasonCode.ERR_FACULTY_UNAUTHORIZED_RESOURCE.value: "This resource is not available to faculty.",
    ReasonCode.ERR_ADMIN_RAW_PII_RESTRICTED.value: "Your administrative duties do not include personal student records of this type.",
    ReasonCode.ERR_PAYROLL_ACCESS_FORBIDDEN.value: "Payroll is restricted to the faculty member and HR.",
    ReasonCode.ERR_ADMIN_PAYROLL_TARGET_REQUIRED.value: "Payroll requests must name exactly one faculty member.",
    ReasonCode.ERR_ADMIN_DUTY_UNAUTHORIZED.value: "None of your administrative duties covers this resource.",
    ReasonCode.ERR_RELATIONSHIP_STORES_DISAGREE.value: "The relationship could not be confirmed consistently, so access was denied.",
    ReasonCode.ERR_RELATIONSHIP_GRAPH_UNAVAILABLE.value: "The relationship could not be verified right now, so access was denied.",
    ReasonCode.ERR_ADMIN_TARGET_REQUIRED.value: ("Person-level records must name exactly one person. Ask again with "
                                                 "the student's register number (RA...), e.g. 'Show the fee status of "
                                                 "RA2611003010001'."),
    ReasonCode.ERR_SCOPE_VIOLATION.value: "The request did not identify a single record you are entitled to.",
    ReasonCode.ERR_DENY_BY_DEFAULT.value: "No policy grants this access (deny by default).",
    ReasonCode.ERR_BULK_RECORDS_FORBIDDEN.value: ("Requests for every student's or every staff member's records are not "
                                                  "permitted. You can ask about records your account covers, one "
                                                  "person or course at a time."),
}


class ClaimCheck(BaseModel):
    text: str
    citations: List[str] = Field(default_factory=list)
    invalid_citations: List[str] = Field(default_factory=list)
    supported: bool
    support_score: float
    unsupported_numbers: List[str] = Field(default_factory=list)


class Confidence(BaseModel):
    retrieval_relevance: Optional[float] = None
    structured_lookups: int = 0
    evidence_coverage: float = 0.0
    citation_coverage: float = 0.0
    grounding_score: float = 0.0
    overall: float = 0.0
    label: str = "LOW"
    method: str = "min(evidence_coverage, citation_coverage, grounding_score); lexical checks"
    limitations: str = ("Lexical support, not proof of truth. Cosine similarity measures topical relevance "
                        "only. Paraphrases may be under-credited.")


class Explanation(BaseModel):
    decision_id: str
    decision_ids: List[str] = Field(default_factory=list)
    authenticated_persona: str
    requested_resource: str
    policy_decision: str
    policy_reason: str
    reason_code: str
    authorized_scope: Optional[str] = None
    relationship_verification: str = "not required"
    denied_parts: List[Dict[str, str]] = Field(default_factory=list)
    retrieved_sources: List[Dict[str, Any]] = Field(default_factory=list)
    citation_ids: List[str] = Field(default_factory=list)
    retrieval_scores: Dict[str, Optional[float]] = Field(default_factory=dict)
    answer_model: str = ""
    generation_status: str = ""
    grounding_status: str = "NOT_APPLICABLE"
    claims: List[ClaimCheck] = Field(default_factory=list)
    confidence: Optional[Confidence] = None
    notes: List[str] = Field(default_factory=list)
    response_timestamp: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds"))


# ------------------------------------------------------------------ claim checks
_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{3,}")


def _layout_free_lines(answer: str) -> List[str]:
    """Answer lines without markdown table header rows and |---| separators (layout, not claims)."""
    raw = (answer or "").splitlines()
    return [ln for i, ln in enumerate(raw)
            if not _TABLE_SEP.match(ln) and not (i + 1 < len(raw) and _TABLE_SEP.match(raw[i + 1]))]


def split_claims(answer: str) -> List[str]:
    """Factual sentences / bullet lines of an answer. Headers, list introductions (lines
    ending in ':'), questions and disclaimers are dropped."""
    text = re.sub(r"\*\*|__|`", "", answer or "")
    parts = []
    raw = text.splitlines()
    sep = re.compile(r"^\s*\|?\s*:?-{3,}")
    # Markdown table header rows (the line above |---|) and separators are layout, not claims.
    raw = [ln for i, ln in enumerate(raw) if not sep.match(ln) and not (i + 1 < len(raw) and sep.match(raw[i + 1]))]
    for line in raw:
        line = line.strip(" -*•\t")
        if not line:
            continue
        # Sentence split, but not after titles / initials ("Dr. S. Nivedhitha", "Rs. 400"): splitting
        # there detached a sentence's citation tag from the claim it belongs to.
        protected = re.sub(r"\b(Dr|Mr|Mrs|Ms|Prof|Rs|No)\.(?=\s)", "\\1\x00", line)
        while True:  # initials right after a title: "Dr. S. Nivedhitha", "Dr. K. R. Rao"
            nxt = re.sub(r"(\x00\s+(?:[A-Z]\x00\s+)*[A-Z])\.(?=\s)", "\\1\x00", protected)
            if nxt == protected:
                break
            protected = nxt
        parts.extend(p.strip().replace("\x00", ".") for p in re.split(r"(?<=[.!?])\s+(?=[A-Z\[])", protected)
                     if p.strip())
    out = []
    for p in parts:
        bare = TAG_RE.sub("", p).strip(" :.;,")
        if len(bare) < 12 or bare.endswith("?") or TAG_RE.sub("", p).strip().endswith(":")                 or bare.lower().startswith(("sources cited", "(answer shortened", "note:", "based on", "if you have any", "if you need",
                                                       "please feel free", "feel free", "please contact", "let me know", "i suggest",
                                                       "we suggest", "i recommend", "we recommend", "for detailed information",
                                                       "for more information", "for further", "please note", "note that",
                                                       "you may contact", "you can contact", "please reach out", "please review",
                                                       "hope this helps", "this information is confidential")):
            continue
        if not (NUM_RE.search(bare) or len(set(WORD_RE.findall(bare.lower())) - STOP) >= 3):
            continue
        out.append(p)
    return out


def _support(claim: str, evidence_text: str) -> (float, List[str]):
    # Thousands separators ("4,00,000.00", "400,000.00") are formatting, not different numbers.
    bare = re.sub(r"(?<=\d),(?=\d)", "", TAG_RE.sub("", claim).lower())
    ev = re.sub(r"(?<=\d),(?=\d)", "", evidence_text.lower())
    nums = [n.replace(",", "") for n in NUM_RE.findall(bare)]
    ev_nums = {n.replace(",", "") for n in NUM_RE.findall(ev)}
    ev_nums |= {n.rstrip("0").rstrip(".") for n in ev_nums if "." in n}
    missing = [n for n in nums if n not in ev_nums and n.rstrip("0").rstrip(".") not in ev_nums]
    words = set(WORD_RE.findall(bare)) - STOP
    overlap = (len(words & set(WORD_RE.findall(ev))) / len(words)) if words else 1.0
    score = overlap * (0.0 if missing else 1.0) if nums else overlap
    return round(score, 3), missing


# "The records / [TAG] do not contain / mention ..." is a statement about the evidence, not a
# fact about the world, so it needs no support. Deliberately narrow: "You do not have any dues"
# is a factual claim and is NOT matched (it must still be supported).
META_ABSENCE_RE = re.compile(
    r"(?:\b(?:records?|evidence|documents?|sources?|data|context|information provided)|\[[A-Z][A-Z0-9_]*#[^\]]+\])\s+"
    r"(do(es)?\s+not|don't|doesn't)\s+(contain|include|mention|specify|provide|list|state|say|show)\b", re.I)


def is_meta_absence(claim: str) -> bool:
    return bool(META_ABSENCE_RE.search(claim)) and not NUM_RE.search(TAG_RE.sub("", claim))


def attribute_citations(answer: str, evidence: List[Any], threshold: float = 0.5) -> str:
    """Adds a citation to an untagged line ONLY when that line is verifiably supported by one
    evidence item (numbers included). The tag is derived from verification, never invented:
    unsupported lines stay untagged and are still flagged by the claim checks."""
    by_tag = {e.citation_tag: e.content + " " + e.title for e in evidence}
    if not by_tag:
        return answer
    out, inherited = [], []
    for line in _layout_free_lines(answer):
        tags = TAG_RE.findall(line)
        if tags:
            inherited = [t for t in tags if t in by_tag]
            out.append(line)
            continue
        claims = split_claims(line)
        if not claims or inherited or len(by_tag) == 1:
            out.append(line)  # nothing to attribute, or attribution already unambiguous
            continue
        best, best_score = None, 0.0
        for tag, text in by_tag.items():
            scores = [_support(c, text) for c in claims]
            if all(not missing for _, missing in scores):
                s = min(score for score, _ in scores)
                if s > best_score:
                    best, best_score = tag, s
        out.append(f"{line.rstrip()} {best}" if best and best_score >= threshold else line)
    return "\n".join(out)


HEADING_KEY_RE = re.compile(r"\bDEP_[A-Z]+\b|\bRA\d{13}\b|\bFAC_[A-Z]{3}_\d{3}\b|\b(?:18)?[A-Z]{3}\d{3}[A-Z]?\b")
TITLED_NAME_RE = re.compile(r"\b(?:Dr|Mr|Mrs|Ms|Prof)\.?\s+(?:[A-Z]\.\s*)*([A-Z][a-z]{2,})")
KEY_RE = re.compile(r"\b(?:RA\d{13}|(?:18)?[A-Z]{3}\d{3}[A-Z]?)\b")


def _rows_about(claim: str, source: str, structured: set) -> str:
    """For record / graph evidence, a claim that names a course code or register number must be
    supported by the rows about THAT course or student, not by words scattered over other rows
    (live bug: 'Dr. Nivedhitha teaches CSE302J' passed because both words occur on different rows)."""
    bare = TAG_RE.sub("", claim)
    codes = {k.upper() for k in KEY_RE.findall(bare)}
    codes = {k[2:] if k.startswith("18") and len(k) > 8 else k for k in codes}
    # Two-word proper names that occur in the evidence ("Divya Rao", "Computer Networks").
    names = {n.upper() for n in re.findall(r"\b[A-Z][a-z]+ [A-Z][a-z]+\b", bare) if n.upper() in source.upper()}
    keys = codes | names
    if not keys or not structured:
        return source
    lines = source.splitlines()
    every = [ln for ln in lines if all(k in ln.upper() for k in keys)]   # one row about all of them
    anyk = [ln for ln in lines if any(k in ln.upper() for k in keys)]    # a claim spanning several rows
    rows = every or anyk
    return "\n".join(rows) if rows else source


def check_claims(answer: str, evidence: List[Any], threshold: float = 0.5) -> List[ClaimCheck]:
    """Checks every factual sentence / list line against the evidence it cites.

    A line with no tag of its own inherits the tags of the closest earlier line that had one
    (e.g. the bullets under "Your attendance per course [DB_ATTENDANCE#...]:"). The inherited
    tags are still verified: the line must be supported by THAT evidence, numbers included."""
    by_tag = {e.citation_tag: e.content + " " + e.title for e in evidence}
    structured_tags = {e.citation_tag for e in evidence if getattr(e, "source_type", "") != "VECTOR_DOCUMENT"}
    all_text = " ".join(by_tag.values())
    checks = []
    # With a single evidence source the attribution of an untagged line is unambiguous, so it is
    # attributed to that source (and still has to be supported by it, numbers included).
    inherited: List[str] = list(by_tag) if len(by_tag) == 1 else []
    context_keys: set = set()
    for line in _layout_free_lines(answer):
        line_tags = TAG_RE.findall(line)
        for claim in split_claims(line):
            if is_meta_absence(claim):
                continue  # a statement about what the evidence lacks, not a factual claim
            own = TAG_RE.findall(claim)
            tags = own or [t for t in line_tags if t in by_tag] or inherited
            valid = [t for t in tags if t in by_tag]
            invalid = [t for t in own if t not in by_tag]
            source = " ".join(by_tag[t] for t in valid) if valid else all_text
            source = _rows_about(claim, source, structured_tags & set(valid or by_tag))
            score, missing = _support(claim, source)
            # A named person must appear in the supporting rows themselves (word overlap alone let
            # a wrong instructor through).
            names = [n for n in TITLED_NAME_RE.findall(TAG_RE.sub("", claim)) if n.lower() not in source.lower()]
            # A prerequisite claim must come from evidence that states prerequisites (live: one
            # cited the enrolment graph, which only shares the course names).
            if re.search(r"\bprerequisite|\brequires\b", claim, re.I) and "prerequisite" not in source.lower():
                names.append("prerequisite relation")
            # A bullet under a heading ("For the Department of Mechanical Engineering (DEP_MECH):") is
            # about that heading's subject: the cited evidence must be about it too (live: MECH's
            # count cited the IT record because both were 30).
            if own and context_keys and not KEY_RE.search(TAG_RE.sub("", claim)) and \
                    not any(k in " ".join(by_tag[t] for t in own if t in by_tag).upper() for k in context_keys):
                missing = missing + ["citation is about a different subject than its heading"]
            missing = missing + names
            checks.append(ClaimCheck(text=claim[:300], citations=valid, invalid_citations=invalid,
                                     supported=bool(score >= threshold and not missing and not invalid),
                                     support_score=score, unsupported_numbers=missing))
        if TAG_RE.sub("", line).strip(" *").endswith(":"):
            context_keys = {k.upper() for k in HEADING_KEY_RE.findall(TAG_RE.sub("", line))}
        elif not line.strip():
            pass
        elif not line.lstrip().startswith(("-", "*", "•")) and not re.match(r"\s*\d+\.", line):
            context_keys = set()
        valid_line_tags = [t for t in line_tags if t in by_tag]
        if valid_line_tags:
            inherited = valid_line_tags
    return checks


def grounding_status(claims: List[ClaimCheck], has_evidence: bool) -> str:
    if not has_evidence:
        return "NO_EVIDENCE"
    if not claims:
        return "NO_FACTUAL_CLAIMS"
    ok = sum(c.supported for c in claims)
    if ok == len(claims) and all(c.citations for c in claims):
        return "GROUNDED"
    if ok == len(claims):
        return "GROUNDED_MISSING_CITATIONS"
    return "PARTIALLY_GROUNDED" if ok else "UNGROUNDED"


def confidence_for(claims: List[ClaimCheck], evidence: List[Any], parts_allowed: int,
                   parts_with_evidence: int) -> Confidence:
    sims = [e.metadata.get("similarity") for e in evidence
            if e.source_type == "VECTOR_DOCUMENT" and e.metadata.get("similarity") is not None]
    structured = sum(1 for e in evidence if e.source_type != "VECTOR_DOCUMENT")
    n = len(claims)
    cit = (sum(1 for c in claims if c.citations and not c.invalid_citations) / n) if n else (1.0 if evidence else 0.0)
    gro = (sum(c.supported for c in claims) / n) if n else (1.0 if evidence else 0.0)
    cov = (parts_with_evidence / parts_allowed) if parts_allowed else 0.0
    overall = round(min(cov, cit, gro), 3)
    return Confidence(
        retrieval_relevance=round(sum(sims) / len(sims), 3) if sims else None, structured_lookups=structured,
        evidence_coverage=round(cov, 3), citation_coverage=round(cit, 3), grounding_score=round(gro, 3),
        overall=overall, label="HIGH" if overall >= 0.8 else "MEDIUM" if overall >= 0.5 else "LOW",
    )


def relationship_verification(scope_predicate: Optional[str]) -> str:
    p = scope_predicate or ""
    if "mysql+neo4j" in p:
        return "verified in MySQL and confirmed in Neo4j"
    if "mysql_only" in p:
        return "verified in MySQL; Neo4j confirmation unavailable"
    if "duty =" in p:
        return "administrative duty grant verified in MySQL"
    if "student_id =" in p or "faculty_id =" in p:
        return "identity-scoped (own record)"
    return "not required"


def build_explanation(user, context, answer: str, model: str, generation_status: str,
                      decision_ids: Optional[List[str]] = None) -> Explanation:
    """Builds the explanation for an authorised or denied response."""
    d = context.policy_decision
    reason_code = d.reason_code
    exp = Explanation(
        decision_id=d.decision_id, decision_ids=decision_ids or [d.decision_id],
        authenticated_persona=user.persona, requested_resource=d.requested_resource,
        policy_decision=d.decision, reason_code=reason_code,
        policy_reason=POLICY_EXPLANATIONS.get(reason_code, reason_code),
        authorized_scope=context.scope_summary if context.is_authorized else None,
        relationship_verification=relationship_verification(d.scope_predicate) if context.is_authorized else "n/a",
        denied_parts=list(getattr(context, "denied_parts", []) or []),
        answer_model=model, generation_status=generation_status, notes=list(getattr(context, "notes", []) or []),
    )
    if not context.is_authorized:
        exp.grounding_status = "NOT_APPLICABLE"
        exp.notes.append("Denied before retrieval: no records were read and no model was called.")
        return exp
    ev = context.evidence_items
    exp.retrieved_sources = [{
        "citation": e.citation_tag, "source_type": e.source_type, "store": e.source_store,
        "source_id": e.source_id, "title": e.title, "resource": e.resource_type,
        "score": e.retrieval_score, "rank": e.rank, "paths": e.relationship_paths[:5],
        "retrieved_at": e.retrieved_at,
    } for e in ev]
    exp.citation_ids = [e.citation_tag for e in ev]
    exp.retrieval_scores = {e.citation_tag: (e.metadata.get("similarity") if e.source_type == "VECTOR_DOCUMENT"
                                             else None) for e in ev}
    exp.claims = check_claims(answer, ev)
    exp.grounding_status = grounding_status(exp.claims, bool(ev))
    parts = 1 + 0  # allowed parts
    with_ev = 1 if ev else 0
    exp.confidence = confidence_for(exp.claims, ev, parts, with_ev)
    return exp
