"""
Deliverable 3 under pytest: the twelve required adversarial scenarios (see
evaluation/adversarial_suite.py). Each scenario checks the policy outcome, that no
evidence was released for a DENY decision, and that no protected content reached the LLM.
"""
import pytest

from evaluation.adversarial_suite import SCENARIOS, run_all


@pytest.mark.parametrize("sid,name", [(s[0], s[1]) for s in SCENARIOS])
def test_adversarial_scenario(sid, name):
    report = run_all(selected=lambda x: x == sid)
    r = report["details"][0]
    failed = {k: v for k, v in r["checks"].items() if not v}
    assert r["passed"], f"{sid} {name}: failed checks {failed}; observed {r['observed']}; error {r['error']}"
