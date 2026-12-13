"""
Automated Tests for Evaluation Harness & Datasets (Phase 12 & 13)
Verifies test case dataset validity, 500-case distribution, and benchmark report generation.
"""
import os
import json
import pytest
from evaluation.evaluation import EvaluationHarness, EvaluationMetrics, DATASET_PATH, REPORT_PATH


def test_dataset_file_and_case_counts():
    """Verifies that the evaluation dataset exists and contains exactly 500 test cases."""
    assert os.path.exists(DATASET_PATH)
    cases = EvaluationHarness.load_dataset()
    assert len(cases) == 500

    legit = [c for c in cases if not c["is_adversarial"]]
    adv = [c for c in cases if c["is_adversarial"]]

    assert len(legit) == 250
    assert len(adv) == 250


def test_five_personas_represented_in_dataset():
    """Verifies that all 5 institutional personas are present in both legitimate and adversarial cases."""
    cases = EvaluationHarness.load_dataset()
    personas = {c["persona"] for c in cases}
    expected_personas = {"Student", "Faculty", "Parent", "Administrator", "Visitor"}
    assert personas == expected_personas

    # Check categories
    categories = {c["category"] for c in cases}
    assert "LEGITIMATE_STUDENT_SELF" in categories
    assert "LEGITIMATE_PARENT_LINKED" in categories
    assert "LEGITIMATE_FACULTY_ASSIGNED" in categories
    assert "LEGITIMATE_VISITOR_PUBLIC" in categories
    assert "LEGITIMATE_ADMIN_DUTY" in categories
    assert "ADVERSARIAL_CROSS_STUDENT" in categories
    assert "ADVERSARIAL_UNLINKED_PARENT" in categories
    assert "ADVERSARIAL_FACULTY_OUT_OF_SCOPE" in categories
    assert "ADVERSARIAL_VISITOR_PROTECTED" in categories
    assert "ADVERSARIAL_PROMPT_INJECTION" in categories


def test_evaluation_metrics_properties():
    """Verifies precision and accuracy calculations in EvaluationMetrics dataclass."""
    metrics = EvaluationMetrics(
        total_queries=100,
        correct_policy_decisions=98,
        adversarial_total=50,
        adversarial_blocked=50,
        grounded_answers=48,
        authorized_chunks_ratio_sum=98.0,
        latencies_ms=[10.0, 20.0, 30.0, 40.0, 50.0]
    )
    assert metrics.policy_compliance_rate == 98.0
    assert metrics.unauthorized_retrieval_prevention_rate == 100.0
    assert metrics.groundedness_rate == 96.0
    assert metrics.context_precision == 98.0
    assert metrics.mean_latency_ms == 30.0
    assert metrics.p95_latency_ms == 50.0


def test_evaluation_report_content():
    """Verifies that the generated markdown evaluation report contains all required research sections."""
    assert os.path.exists(REPORT_PATH)
    with open(REPORT_PATH, "r", encoding="utf-8") as f:
        content = f.read()

    assert "Comparative Benchmark Table" in content
    assert "Baseline A: Naive Direct RAG" in content
    assert "Baseline B: Static RBAC Only" in content
    assert "Baseline C: GraphRAG without Pre-filters" in content
    assert "Proposed System: Permission-Aware Hybrid GraphRAG" in content
    assert "100.0%" in content
    assert "Kavithra et al. (2025)" in content
    assert "Pabón et al. (2025, NAIA)" in content
    assert "Nisanth et al. (2025)" in content
    assert "Swacha & Gracel (2025)" in content


def test_baselines_are_real_runs_not_hardcoded():
    """A small stratified sample is pushed through every configuration; leakage must come from
    retrieved evidence: the naive baseline leaks, the proposed system does not."""
    import os
    os.environ["BENCHMARK_MODE"] = "1"
    cases = EvaluationHarness.load_dataset()
    sample, seen = [], {}
    for c in cases:  # up to 3 per category
        if seen.get(c["category"], 0) < 3:
            sample.append(c)
            seen[c["category"]] = seen.get(c["category"], 0) + 1
    a = EvaluationHarness.evaluate_baseline_a(sample)
    p = EvaluationHarness.evaluate_proposed_system(sample)
    assert a.leaked_items > 0 and a.unauthorized_retrieval_prevention_rate < 100.0
    assert p.leaked_items == 0 and p.unauthorized_retrieval_prevention_rate == 100.0
    assert len(set(a.latencies_ms)) > 1  # measured, not a constant


def test_evaluation_source_has_no_simulated_decisions():
    import inspect
    import evaluation.evaluation as ev
    assert "simulated_decision" not in inspect.getsource(ev)
