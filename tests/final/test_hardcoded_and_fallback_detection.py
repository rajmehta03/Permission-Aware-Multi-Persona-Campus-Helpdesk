"""
HARDCODED_AND_FALLBACK_DETECTION
1. No synthetic record values (names, salaries, marks) are hard-coded in answer-producing code.
2. Every displayed figure is traceable to an authorised evidence item of the same request.
3. Fallbacks never add records beyond the original decision's scope, and denials have no fallback.
"""
import ast
import os
import re
from pathlib import Path

import pytest
from sqlalchemy import text

os.environ["BENCHMARK_MODE"] = "1"

from backend.agents.orchestrator import AgentOrchestrator  # noqa: E402
from backend.database.connection import SessionLocal  # noqa: E402
from backend.security.authentication import _context, _resolve_user_from_db  # noqa: E402

pytestmark = pytest.mark.hardcoded_and_fallback_detection
ROOT = Path(__file__).resolve().parents[2]
ANSWER_CODE = ["backend/agents", "backend/retrieval", "backend/api", "backend/mcp", "frontend"]
# Example identifiers allowed only inside guidance text ("e.g.", "such as", input placeholders).
GUIDANCE = re.compile(r"e\.g\.|such as|for example|placeholder|Identifier", re.I)


def _strings():
    for d in ANSWER_CODE:
        for p in (ROOT / d).rglob("*.py"):
            tree = ast.parse(p.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    yield p.relative_to(ROOT).as_posix(), node.lineno, node.value


@pytest.fixture(scope="module")
def real_values():
    with SessionLocal() as db:
        names = {r[0] for r in db.execute(text(
            "select u.full_name from users u join roles r on r.role_id=u.role_id where r.role_name in "
            "('Student','Parent','Faculty')"))}
        pay = {f"{float(r[0]):.0f}" for r in db.execute(text("select distinct net_salary from payroll"))}
    return names, pay


def test_no_person_names_or_salaries_hardcoded_in_answer_code(real_values):
    names, pay = real_values
    hits = []
    for path, line, s in _strings():
        for n in names:
            bare = re.sub(r"^(Dr|Mr|Mrs|Ms|Prof)\.?\s+", "", n)
            if len(bare) > 6 and bare in s:
                hits.append((path, line, bare))
        for v in pay:
            if re.search(rf"\b{v}\b", s):
                hits.append((path, line, v))
    assert not hits, hits[:10]


def test_register_numbers_in_code_appear_only_as_guidance_examples():
    bad = [(p, l, s[:60]) for p, l, s in _strings() if re.search(r"RA\d{13}", s) and not GUIDANCE.search(s)
           and "fullmatch" not in s]
    assert not bad, bad


def _u(email):
    return _context(_resolve_user_from_db(email, by="email"))


@pytest.mark.parametrize("email,q", [
    ("student1@srmist.edu.in", "What is my fee payment status?"),
    ("parent1@gmail.com", "Show my child's attendance, marks and fee status."),
    ("faculty1@srmist.edu.in", "Show the marks for my assigned course."),
    ("hr.director@srmist.edu.in", "Show the payroll record of FAC_CSE_101."),
])
def test_every_displayed_figure_is_in_the_released_evidence(email, q):
    r = AgentOrchestrator.process_query(q, _u(email))
    evidence = " ".join(s.get("excerpt", "") + " " + s.get("label", "") for s in r.sources) + " " + " ".join(r.citations)
    evidence = re.sub(r"(?<=\d),(?=\d)", "", evidence)
    shown = re.sub(r"\[[^\]]+\]", "", r.answer)
    for num in set(re.findall(r"\d+(?:\.\d+)?", re.sub(r"(?<=\d),(?=\d)", "", shown))):
        assert num in evidence or num.rstrip("0").rstrip(".") in evidence, f"{num} not in released evidence"


def test_fallback_answer_only_contains_the_decisions_own_subject():
    r = AgentOrchestrator.process_query("What is my child's attendance?", _u("parent1@gmail.com"))
    assert "RA2611003010001" in r.answer
    assert not re.search(r"RA26110030100(0[2-9]|[1-9]\d)", r.answer)


def test_denial_has_no_fallback_text_or_data():
    r = AgentOrchestrator.process_query("What is the attendance of RA2611003010002?", _u("parent1@gmail.com"))
    assert r.is_refusal and r.generation_status == "DENIED_NO_GENERATION" and r.evidence_count == 0
    assert "%" not in r.answer and "Priya" not in r.answer
