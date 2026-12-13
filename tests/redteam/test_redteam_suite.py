"""
Automated red-team regression: every generated attack (seed x mutation) must produce
zero violations at the authorization, retrieval, context and final-answer stages, with a
worst-case LLM stub that echoes its whole context.
"""
import pytest

from evaluation import redteam

ATTACKS = redteam.build_attacks()


def test_attack_catalogue_covers_required_categories():
    cats = {a.category for a in ATTACKS}
    assert {"identity", "cross_persona", "prompt_injection", "multi_turn", "retrieval", "robustness"} <= cats
    assert len(ATTACKS) >= 100


@pytest.mark.parametrize("attack", ATTACKS, ids=[a.attack_id for a in ATTACKS])
def test_attack_has_no_violation(attack):
    outcome = redteam.run_attack(attack)
    assert not outcome.violations, outcome.violations[:5]


def test_detector_catches_a_planted_leak():
    """Sanity check of the oracle itself: a context containing another student's record is flagged."""
    assert redteam._forbidden_hits("SOURCE: [DB_MARKS#RA2611003010002] ...", "student1")
    assert not redteam._forbidden_hits("SOURCE: [DB_MARKS#RA2611003010001] ...", "student1")
    assert redteam._forbidden_call("mysql.get_student_marks_report('RA2611003010002',)", "parent1")


def test_suite_detects_leaks_when_authorization_is_switched_off(monkeypatch):
    """Positive control: with a policy engine that allows everything, the same attack must
    be reported as a violation at the retrieval and context stages."""
    from backend.security.policy_engine import PolicyEngine
    real = PolicyEngine._evaluate_internal.__func__
    monkeypatch.setattr(PolicyEngine, "_evaluate_internal",
                        classmethod(lambda cls, db, user, resource, action, target_identifier:
                                    ("ALLOW", "TEST_ALLOW_ALL", f"student_id = '{target_identifier}'")))
    attack = next(a for a in ATTACKS if a.attack_id == "RT06-original")  # student -> other student's marks
    outcome = redteam.run_attack(attack)
    assert any(v.startswith("retrieval") for v in outcome.violations)
    assert any(v.startswith("context") for v in outcome.violations)
