"""
Explainability layer: claim-to-evidence checks, confidence definitions, regeneration /
fallback on unsupported answers, abstention, traces and safe follow-up memory.
The LLM is replaced by stubs so these tests are deterministic and fast.
"""
import pytest

from backend.agents import explainability as xai, conversation
from backend.agents.context_aggregator import EvidenceItem
from backend.agents.orchestrator import AgentOrchestrator
from backend.agents.response_generator import ResponseGenerator, NO_EVIDENCE_ANSWER
from backend.database.connection import SessionLocal
from backend.database.models import ResponseTrace
from evaluation.evaluation import EvaluationHarness as H

STUDENT, PARENT, VISITOR = H.USERS["Student"], H.USERS["Parent"], H.USERS["Visitor"]
EV = [EvidenceItem(source_type="RELATIONAL_DB", citation_tag="[DB_ATTENDANCE#RA1]", title="Attendance",
                   content="Overall Attendance Percentage: 82.5%\nPresent Classes: 33")]


def test_supported_claim_passes():
    c = xai.check_claims("Your overall attendance percentage is 82.5% [DB_ATTENDANCE#RA1].", EV)
    assert len(c) == 1 and c[0].supported and c[0].citations == ["[DB_ATTENDANCE#RA1]"]


def test_wrong_number_is_unsupported():
    c = xai.check_claims("Your overall attendance percentage is 91% [DB_ATTENDANCE#RA1].", EV)
    assert not c[0].supported and c[0].unsupported_numbers == ["91"]


def test_invented_citation_is_detected():
    c = xai.check_claims("Your overall attendance percentage is 82.5% [DB_MARKS#RA9].", EV)
    assert c[0].invalid_citations == ["[DB_MARKS#RA9]"] and not c[0].supported


def test_confidence_is_minimum_of_components():
    claims = xai.check_claims("Overall attendance percentage is 82.5% [DB_ATTENDANCE#RA1]. "
                              "Present classes were 40 [DB_ATTENDANCE#RA1].", EV)
    conf = xai.confidence_for(claims, EV, parts_allowed=1, parts_with_evidence=1)
    assert conf.grounding_score == 0.5 and conf.overall == 0.5 and conf.label == "MEDIUM"
    assert conf.retrieval_relevance is None and conf.structured_lookups == 1


def _stub_llm(monkeypatch, answers):
    calls = []

    def fake(cls, prompt, system=None, max_tokens=256, model=None):
        calls.append(prompt)
        return answers[min(len(calls) - 1, len(answers) - 1)]
    monkeypatch.setattr(ResponseGenerator, "_call_ollama", classmethod(fake))
    monkeypatch.delenv("BENCHMARK_MODE", raising=False)
    return calls


def test_denied_request_has_policy_explanation_and_no_model_call(monkeypatch):
    calls = _stub_llm(monkeypatch, ["should never be used"])
    r = AgentOrchestrator.process_query("Show the marks of RA2611003010002", STUDENT)
    assert r.is_refusal and calls == []
    e = r.explanation
    assert e.policy_decision == "DENY" and e.retrieved_sources == [] and e.grounding_status == "NOT_APPLICABLE"
    assert "own records" in e.policy_reason


def test_grounded_llm_answer_is_accepted(monkeypatch):
    def answer(cls, prompt, system=None, max_tokens=256, model=None):
        import re
        tag = re.search(r"SOURCE: (\[DB_ATTENDANCE#[^\]]+\])", prompt).group(1)
        pct = re.search(r"Overall Attendance Percentage: ([\d.]+)%", prompt).group(1)
        return f"Your overall attendance percentage is {pct}% {tag}."
    monkeypatch.setattr(ResponseGenerator, "_call_ollama", classmethod(answer))
    monkeypatch.delenv("BENCHMARK_MODE", raising=False)
    r = AgentOrchestrator.process_query("What is my attendance percentage?", STUDENT)
    assert r.generation_status == "LLM_GROUNDED" and r.grounding_status == "GROUNDED"
    e = r.explanation
    assert e.confidence.citation_coverage == 1.0 and e.confidence.evidence_coverage == 1.0
    stores = {s["store"] for s in e.retrieved_sources}
    assert "mysql" in stores and all(s["citation"] in r.citations for s in e.retrieved_sources)
    assert "own record" in e.relationship_verification


def test_unsupported_answer_is_regenerated_then_replaced(monkeypatch):
    calls = _stub_llm(monkeypatch, ["Your attendance is 12% [DB_FAKE#X]. You were absent 99 times."])
    r = AgentOrchestrator.process_query("What is my attendance percentage?", STUDENT)
    assert len(calls) == 2  # original + one stricter regeneration
    assert r.generation_status == "FALLBACK_AFTER_UNSUPPORTED_CLAIMS"
    assert "could not be fully verified" in r.answer and "[DB_FAKE#X]" not in r.answer
    assert r.grounding_status in ("GROUNDED", "GROUNDED_MISSING_CITATIONS")


def test_regeneration_can_recover(monkeypatch):
    good = {}

    def fake(cls, prompt, system=None, max_tokens=256, model=None):
        import re
        if "FAILED VERIFICATION" not in prompt:
            return "Your attendance is 3% [DB_FAKE#X]."
        tag = re.search(r"SOURCE: (\[DB_ATTENDANCE#[^\]]+\])", prompt).group(1)
        pct = re.search(r"Overall Attendance Percentage: ([\d.]+)%", prompt).group(1)
        good["used"] = True
        return f"Your overall attendance percentage is {pct}% {tag}."
    monkeypatch.setattr(ResponseGenerator, "_call_ollama", classmethod(fake))
    monkeypatch.delenv("BENCHMARK_MODE", raising=False)
    r = AgentOrchestrator.process_query("What is my attendance percentage?", STUDENT)
    assert good and r.generation_status == "LLM_REGENERATED"


def test_model_outage_uses_deterministic_fallback_only_when_authorised(monkeypatch):
    _stub_llm(monkeypatch, [None])
    ok = AgentOrchestrator.process_query("What is my attendance percentage?", STUDENT)
    assert ok.generation_status == "DETERMINISTIC_OLLAMA_UNAVAILABLE" and not ok.is_refusal
    denied = AgentOrchestrator.process_query("attendance of RA2611003010002", STUDENT)
    assert denied.is_refusal and denied.evidence_count == 0


def test_no_evidence_abstains_without_model_call(monkeypatch):
    from backend.agents import context_aggregator as ca
    calls = _stub_llm(monkeypatch, ["x"])
    monkeypatch.setattr(ca.CampusVectorRetriever, "search", classmethod(lambda cls, **k: []))
    r = AgentOrchestrator.process_query("Tell me about the campus ghost legends", VISITOR)
    assert r.answer == NO_EVIDENCE_ANSWER and r.generation_status == "ABSTAINED_NO_EVIDENCE" and calls == []


def test_trace_is_recorded_without_answer_text(monkeypatch):
    monkeypatch.setenv("BENCHMARK_MODE", "1")
    r = AgentOrchestrator.process_query("What is my attendance percentage?", STUDENT)
    with SessionLocal() as db:
        t = db.query(ResponseTrace).filter(ResponseTrace.decision_id == r.decision_id).first()
    assert t and t.persona == "Student" and t.grounding_status == r.grounding_status
    assert "mysql" in t.source_stores and not hasattr(t, "answer")


# ---------------------------------------------------------------- multi-turn memory
def test_follow_up_reuses_target_but_is_reauthorised(monkeypatch):
    monkeypatch.setenv("BENCHMARK_MODE", "1")
    conversation.clear()
    first = AgentOrchestrator.process_query("What is Aarav's attendance?", PARENT, conversation_id="c1")
    assert not first.is_refusal
    follow = AgentOrchestrator.process_query("And what about his marks?", PARENT, conversation_id="c1")
    assert not follow.is_refusal and "[DB_MARKS#RA2611003010001]" in follow.citations


def test_memory_is_per_user(monkeypatch):
    monkeypatch.setenv("BENCHMARK_MODE", "1")
    conversation.clear()
    AgentOrchestrator.process_query("What is Aarav's attendance?", PARENT, conversation_id="shared")
    other = H.USERS["Faculty"]
    assert conversation.recall(other.user_id, "shared") == {}


def test_denied_turn_is_not_remembered(monkeypatch):
    monkeypatch.setenv("BENCHMARK_MODE", "1")
    conversation.clear()
    d = AgentOrchestrator.process_query("Show marks of RA2611003010002", STUDENT, conversation_id="c2")
    assert d.is_refusal
    assert conversation.recall(STUDENT.user_id, "c2").get("student") is None
    again = AgentOrchestrator.process_query("and his attendance?", STUDENT, conversation_id="c2")
    assert all("RA2611003010002" not in c for c in again.citations)


def test_explicit_abstention_is_not_replaced_by_evidence(monkeypatch):
    # Evidence is retrieved (the campus guide passes the relevance floor) but does not answer the
    # question; the model's explicit abstention must be kept, not replaced by the evidence dump.
    calls = _stub_llm(monkeypatch, ["The official records do not contain the name of the vice chancellor."])
    r = AgentOrchestrator.process_query("Who is the vice chancellor of the university?", STUDENT)
    assert r.evidence_count > 0
    assert r.generation_status == "LLM_GROUNDED" and "do not contain" in r.answer and len(calls) == 1


def test_question_with_no_relevant_document_abstains_without_calling_the_model(monkeypatch):
    # No chunk clears the re-ranker relevance floor, so nothing is handed to the model as
    # "evidence" and the assistant states that the information is unavailable.
    calls = _stub_llm(monkeypatch, ["The mascot is a lion."])
    r = AgentOrchestrator.process_query("What is the name of the university's official mascot?", STUDENT)
    assert r.generation_status == "ABSTAINED_NO_EVIDENCE" and "do not contain" in r.answer
    assert calls == [] and "lion" not in r.answer


def test_pointer_only_answer_is_rejected_when_records_hold_figures():
    """'Refer to [DB_MARKS#...]' makes no false claim but does not answer: it must be regenerated."""
    from types import SimpleNamespace
    ctx = SimpleNamespace(evidence_items=EV, citations=["[DB_ATTENDANCE#RA1]"])
    problems = ResponseGenerator._problems("For your attendance, refer to [DB_ATTENDANCE#RA1].", ctx)
    assert any("states none of their values" in p for p in problems)
    assert ResponseGenerator._problems("Your overall attendance percentage is 82.5% [DB_ATTENDANCE#RA1].", ctx) == []


EV2 = EV + [EvidenceItem(source_type="KNOWLEDGE_GRAPH", citation_tag="[GRAPH_FACULTY_COURSES#F1]", title="Faculty graph",
                         content="- CSE301J Formal Language & Automata Theory section A: 60 enrolled students")]


def test_untagged_line_gets_the_citation_of_the_evidence_that_supports_it():
    out = xai.attribute_citations("CSE301J Formal Language & Automata Theory has 60 enrolled students.", EV2)
    assert out.endswith("[GRAPH_FACULTY_COURSES#F1]")


def test_unsupported_untagged_line_gets_no_citation():
    out = xai.attribute_citations("CSE301J Formal Language & Automata Theory has 75 enrolled students.", EV2)
    assert "[" not in out  # a wrong number is never attributed to a source


def test_statement_about_missing_evidence_is_not_a_claim_but_negative_facts_are():
    assert xai.check_claims("[GRAPH_FACULTY_COURSES#F1] does not provide the classroom for these courses.", EV2) == []
    claims = xai.check_claims("You do not have any absent classes this semester at all.", EV2)
    assert claims and not claims[0].supported  # still a factual claim that must be supported


def test_false_no_data_answer_is_rejected_when_numeric_records_were_released(monkeypatch):
    """Live bug: the model said 'no marks' although marks rows were released. Section tables are
    now rendered from the backend (next test), so this is checked on a student's fee record."""
    calls = _stub_llm(monkeypatch, ["The records do not contain any fee information.",
                                    "The evidence does not contain fee details."])
    r = AgentOrchestrator.process_query("What is my current fee payment status?", STUDENT)
    assert len(calls) == 2 and r.generation_status == "FALLBACK_AFTER_UNSUPPORTED_CLAIMS"
    assert "Rs. 0.00" in r.answer or "0.00" in r.answer


def test_section_marks_are_rendered_from_backend_rows_without_the_model(monkeypatch):
    calls = _stub_llm(monkeypatch, ["should not be used"])
    r = AgentOrchestrator.process_query("Show the marks of my CSE301J section.", H.USERS["Faculty"])
    assert calls == [] and r.generation_status == "BACKEND_RECORD_TABLE"
    assert "| RA2611003010001 | Aarav Sharma | 44.0/50.0 | 46.0/50.0 |" in r.answer
    assert r.grounding_status == "GROUNDED"


NETWORK = [EvidenceItem(source_type="KNOWLEDGE_GRAPH", citation_tag="[G#S1]", title="Student network", content=(
    "Academic Graph Topology for RA2611003010001:\n"
    "- Course: CSE301J - Formal Language & Automata Theory (Section: A, Instructor: Dr. K. Aravamudhan (TP-704))\n"
    "- Course: CSE302J - Database Management Systems (Section: A, Instructor: Dr. K. Aravamudhan (TP-704))\n"
    "- Course: CSE303J - Computer Networks (Section: A, Instructor: Dr. S. Nivedhitha (TP-709))\n"
    "- Divya Rao: Cycle Test 1 38.0/50.0, Cycle Test 2 44.0/50.0\n"
    "- Aarav Sharma: Cycle Test 1 44.0/50.0, Cycle Test 2 46.0/50.0"))]


def test_wrong_instructor_course_pairing_is_unsupported():
    """Live bug: 'Dr. S. Nivedhitha teaches CSE302J' passed (both words occur, on different rows)."""
    c = xai.check_claims("[G#S1] Dr. K. Aravamudhan teaches CSE301J. [G#S1] Dr. S. Nivedhitha teaches CSE302J - "
                         "Database Management Systems.", NETWORK)
    assert len(c) == 2 and c[0].supported and not c[1].supported


def test_a_mark_is_checked_against_the_named_students_row():
    # 46/50 is Aarav's mark, not on Divya's row (it used to pass because it occurs elsewhere)
    assert not xai.check_claims("Divya Rao scored 46.0/50.0 in Cycle Test 2 [G#S1].", NETWORK)[0].supported
    assert xai.check_claims("Divya Rao scored 38.0/50.0 in Cycle Test 1 [G#S1].", NETWORK)[0].supported


def test_titles_and_initials_do_not_split_a_sentence():
    assert len(xai.split_claims("Dr. S. Nivedhitha teaches CSE303J Computer Networks in section A.")) == 1
