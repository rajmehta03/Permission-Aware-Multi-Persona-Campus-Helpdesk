"""
Every suggestion chip the UI offers a persona must be authorised for that persona and reach a
resource that matches its words (a chip that is refused, or answered from the wrong source, is a
broken button). Chips are read from frontend/app.py without importing Streamlit.
"""
import ast
from pathlib import Path

import pytest

from backend.agents.intent_router import classify_all
from backend.security.authentication import _context, _resolve_user_from_db, guest_context, new_guest_id
from backend.security.policy_engine import PolicyEngine

APP = Path(__file__).resolve().parents[2] / "frontend" / "app.py"
ACCOUNTS = {"Student": "student1@srmist.edu.in", "Faculty": "faculty1@srmist.edu.in", "Parent": "parent1@gmail.com",
            "Administrator": "admin1@srmist.edu.in"}
SYSTEM_CHIPS = ["What is the current system health?", "Show recent policy decision audit records."]


def _dict(name):
    tree = ast.parse(APP.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == name for t in node.targets):
            return ast.literal_eval(node.value)
    raise AssertionError(name)


def _user(persona):
    return guest_context(new_guest_id()) if persona == "Visitor" else _context(_resolve_user_from_db(ACCOUNTS[persona], by="email"))


CASES = [(p, q) for p, qs in _dict("SUGGESTIONS").items() for q in qs] + [("Administrator", q) for q in SYSTEM_CHIPS]


@pytest.mark.parametrize("persona,chip", CASES)
def test_every_suggestion_chip_is_allowed_for_its_persona(persona, chip):
    u = _user(persona)
    for intent in classify_all(chip, u):
        target = intent.target_identifier
        if persona == "Faculty" and intent.resource in ("faculty_roster", "attendance", "marks") and not target:
            target = "CSE301J"  # the orchestrator expands "my courses" to the caller's assignments
        d = PolicyEngine.evaluate(user=u, resource=intent.resource, target_identifier=target)
        assert d.is_allowed, f"{persona} chip '{chip}' -> {intent.resource}: {d.reason_code}"


@pytest.mark.parametrize("chip,resource", [
    ("Show the attendance for my assigned courses.", "attendance"),
    ("Which students are enrolled in my courses?", "faculty_roster"),
    ("Show my assigned courses.", "teaching_schedule"),
])
def test_faculty_chips_reach_the_matching_record(chip, resource):
    assert classify_all(chip, _user("Faculty"))[0].resource == resource
