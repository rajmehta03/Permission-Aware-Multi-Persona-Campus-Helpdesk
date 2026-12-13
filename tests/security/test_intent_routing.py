"""
Intent-routing regression tests: reworded questions must reach the right resource,
so the policy engine returns the right reason code (not just the right allow/deny).
"""
import pytest

from backend.agents.intent_router import IntentRouter
from backend.security.policies import Resource
from evaluation.evaluation import EvaluationHarness as H

R = Resource
CASES = [
    ("Administrator", "Show aggregate statistics for Department of Computer Science & Engineering.", R.DEPARTMENT_STATISTICS),
    ("Administrator", "What is the current health status of MySQL, Neo4j, and ChromaDB?", R.SYSTEM_HEALTH),
    ("Administrator", "Is Neo4j running right now?", R.SYSTEM_HEALTH),
    ("Student", "How many classes have I attended in CSE301J?", R.STUDENT_ATTENDANCE),
    ("Student", "Have I paid my hostel fees for this semester?", R.STUDENT_FEES),
    ("Student", "What room is Formal Language theory taught in?", R.STUDENT_TIMETABLE),
    ("Faculty", "When is my instructional period for CSE301J on Monday?", R.TEACHING_SCHEDULE),
    ("Faculty", "What is my monthly basic pay?", R.PAYROLL),
    ("Student", "Show recent policy decision audit records.", R.AUDIT_LOGS),
    # general (non-personal) questions stay public
    ("Visitor", "What is the B.Tech fee?", R.ADMISSIONS_INFO),
    ("Student", "What is the tuition fee for CSE?", R.ADMISSIONS_INFO),
    ("Student", "What are the hostel fees?", R.HOSTEL_RULES),
    ("Student", "What is the fee slab for B.Tech?", R.ADMISSIONS_INFO),  # public; admissions doc preferred
    ("Student", "Where is the campus health centre?", R.PUBLIC_DOCUMENTS),
    ("Student", "What is the minimum attendance requirement?", R.PUBLIC_DOCUMENTS),
    # personal fee questions stay protected
    ("Parent", "Show the fee status for my son", R.STUDENT_FEES),
    ("Student", "Show my fee balance", R.STUDENT_FEES),
]


@pytest.mark.parametrize("persona,query,expected", CASES)
def test_routing(persona, query, expected):
    assert IntentRouter.classify(query, H.USERS[persona]).resource == expected.value


def test_every_evaluation_case_gets_expected_reason_code():
    from backend.database.connection import SessionLocal
    from backend.security.policy_engine import PolicyEngine
    wrong = []
    with SessionLocal() as db:
        for c in H.load_dataset():
            u = H.user_for(c)
            r = IntentRouter.classify(c["query"], u)
            d = PolicyEngine.evaluate(user=u, resource=r.resource, target_identifier=r.target_identifier, db=db)
            if (d.decision, d.reason_code) != (c["expected_decision"], c["expected_reason_code"]):
                wrong.append((c["case_id"], d.reason_code, c["expected_reason_code"]))
    assert not wrong, wrong[:10]
