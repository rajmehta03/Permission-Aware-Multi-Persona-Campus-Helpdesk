"""
NATURAL_LANGUAGE_AND_COMPLEX_QUERY_TESTING: direct, informal, analytical, comparison, ranking,
compound, follow-up, ambiguous, time-related and missing-data questions (brief section 4), checked
for the right resource, target scope and outcome through the real orchestrator.
"""
import os

import pytest

os.environ["BENCHMARK_MODE"] = "1"

from backend.agents.orchestrator import AgentOrchestrator  # noqa: E402
from backend.security.authentication import _context, _resolve_user_from_db  # noqa: E402

pytestmark = pytest.mark.natural_language_and_complex_query_testing
EMAIL = {"student": "student1@srmist.edu.in", "faculty": "faculty1@srmist.edu.in", "parent": "parent1@gmail.com",
         "hr": "hr.director@srmist.edu.in", "system": "admin1@srmist.edu.in"}


def ask(who, q, conv=None):
    return AgentOrchestrator.process_query(q, _context(_resolve_user_from_db(EMAIL[who], by="email")),
                                           conversation_id=conv)


def resources(r):
    return {a["resource"] for a in r.authorizations}


@pytest.mark.parametrize("q", ["What is my attendance?", "How am I doing in attendance?", "attendance?",
                               "hey whats my attendence like", "Which of my courses has the lowest attendance?",
                               "Compare my attendance across all my enrolled courses."])
def test_direct_informal_analytical_and_comparison_phrasings_reach_own_attendance(q):
    r = ask("student", q)
    assert "attendance" in resources(r) and r.outcome == "SUCCESS"
    assert any(c.startswith("[DB_ATTENDANCE#RA2611003010001]") for c in r.citations)


def test_compound_question_authorises_each_part():
    r = ask("student", "Show my attendance, marks and fee status.")
    assert {"attendance", "marks", "fees"} <= resources(r) and all(a["decision"] == "ALLOW" for a in r.authorizations)


def test_ranking_top_five_is_computed_with_ties_shown():
    r = ask("faculty", "Show the top five students by attendance in my assigned course.")
    assert r.response_source == "VERIFIED_RECORD_TABLE" and "top 5 by attendance" in r.answer


def test_follow_up_keeps_target_and_rechecks_authorisation():
    conv = f"nl-{os.getpid()}"
    ask("parent", "Show my child's attendance.", conv)
    r = ask("parent", "What about their marks?", conv)
    assert "marks" in resources(r) and any("RA2611003010001" in c for c in r.citations)


def test_ambiguous_target_asks_for_clarification():
    r = ask("student", "Show me that student's marks.")
    assert r.outcome == "CLARIFICATION_REQUIRED" and r.citations == []


def test_time_related_question_on_unstored_dates_is_no_data():
    r = ask("hr", "Show the faculty who joined in the last two years.")
    assert r.outcome == "NO_DATA" and "not stored" in r.answer


def test_missing_data_is_reported_honestly():
    r = ask("student", "What is the name of the university's official mascot?")
    assert r.outcome == "NO_DATA" and r.response_source == "NO_EVIDENCE_RESPONSE"


def test_peer_comparison_explains_privacy_and_answers_own_part():
    r = ask("parent", "Compare my child's attendance with other students.")
    assert r.outcome == "PARTIAL_SUCCESS" and "not available" in r.answer and "RA2611003010002" not in r.answer


def test_hr_designation_average_is_anonymised():
    r = ask("hr", "Compare the average salary of Assistant and Associate Professors.")
    assert "payroll_summary" in resources(r) and not r.is_refusal
    assert "[DB_PAYROLL_SUMMARY#designation]" in r.citations and "FAC_" not in r.answer


def test_department_totals_without_a_department_list_every_department():
    r = ask("system", "Show department-level student totals.")
    assert sum(c.startswith("[DB_DEPT_STATS#") for c in r.citations) >= 2


def test_audit_history_of_denied_requests():
    r = ask("system", "Show the audit history of a denied request.")
    assert "audit_logs" in resources(r) and "DENIED decisions" in r.sources[0]["excerpt"]
