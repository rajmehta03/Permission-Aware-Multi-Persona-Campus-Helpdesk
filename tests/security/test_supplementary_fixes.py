"""Regression tests for failures found by the supplementary review tests (2026-11-21)."""
from types import SimpleNamespace

from backend.agents import record_analytics as ra
from backend.agents.context_aggregator import EvidenceItem
from backend.agents.entity_resolution import normalize_query
from backend.agents.response_generator import ResponseGenerator

ROWS = [["RA1", "A", "10/10", "100.0%"], ["RA2", "B", "9/10", "90.0%"], ["RA3", "C", "8/10", "80.0%"],
        ["RA4", "D", "7/10", "70.0%"]]
TABLE = [{"course": "CSE301J", "tag": "[T#1]", "rows": ROWS, "missing": [["RA5", "E"]]}]


def test_misspelled_record_words_route_like_the_real_word():
    assert normalize_query("hey whats my attendence like") == "hey whats my attendance like"
    assert "salary" in normalize_query("list all faculty salaries")
    assert normalize_query("professor fees") == "professor fees"  # word boundaries: 'professor' untouched


def test_tag_on_a_tags_only_line_is_validated():
    ev = [EvidenceItem(source_type="KNOWLEDGE_GRAPH", citation_tag="[G#RA2611003010001]", title="g",
                       content="CSE303J requires CSE302J prerequisite")]
    ctx = SimpleNamespace(evidence_items=ev, citations=["[G#RA2611003010001]"])
    probs = ResponseGenerator._problems("CSE303J requires CSE302J as a prerequisite [G#RA2611003010001].\n\n"
                                        "[G#RA2611003010001] [G#RA2610030100001]", ctx)
    assert any("unknown citation tags" in p and "RA2610030100001" in p for p in probs)


def _count(q):
    lines = ra.apply(ra.parse(q), TABLE)
    return next(l for l in lines if l.startswith("**CSE301J**"))


def test_threshold_operators_are_exact():
    assert " 3 of 4 " in _count("attendance greater than 75%")
    assert " 1 of 4 " in _count("attendance equal to 80%")
    assert " 3 of 4 " in _count("attendance greater than or equal to 80%")
    assert " 2 of 4 " in _count("attendance above 80%") or " 2 of 4 " in _count("attendance greater than 80%")
    assert " 1 of 4 " in _count("attendance below 75%")
    assert " 2 of 4 " in _count("attendance between 80% and 90%")


def test_highest_lowest_average_missing():
    assert "the highest attendance (100%)" in _count("who has the highest attendance")
    assert "the lowest attendance (70%)" in _count("lowest attendance")
    assert "average attendance 85.0%" in _count("average attendance")
    assert "1 of 5 enrolled students have no attendance" in _count("students missing attendance records")


def test_bullet_citation_must_match_its_heading_subject():
    """Live (phase 5): Mechanical Engineering's student count cited the IT record (both were 30)."""
    from backend.agents import explainability as xai
    ev = [EvidenceItem(source_type="RELATIONAL_DB", citation_tag=f"[DB_DEPT_STATS#{d}]", title="Dept",
                       content=f"Statistics ({d}):\n- Total Active Enrolled Students: 30") for d in ("DEP_IT", "DEP_MECH")]
    claims = xai.check_claims("For Mechanical Engineering (DEP_MECH):\n"
                              "- Total Active Enrolled Students: 30 [DB_DEPT_STATS#DEP_IT]", ev)
    assert claims and not claims[0].supported
