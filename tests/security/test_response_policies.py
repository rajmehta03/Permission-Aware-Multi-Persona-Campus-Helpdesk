"""
#7 Per-persona response policies.
Parents get per-course summaries (raw mark sheets never reach the model);
students get full detail; every persona gets its own prompt rules.
"""
import os
import re

import pytest

from backend.agents.orchestrator import AgentOrchestrator
from backend.agents.response_generator import ResponseGenerator
from backend.agents.response_policies import RESPONSE_POLICIES, policy_for, summarize_marks
from backend.database.connection import engine, Base
from backend.security.auth_schemas import UserContext
from backend.security.policies import Persona
from database.seed_data import seed_database

RAW_ROW = re.compile(r"(Cycle Test \d|Model Exam\w*|Semester Exam\w*) - \d+(\.\d+)?/\d+")

PARENT = UserContext(user_id="USR_PAR_001", username="parent1", persona="Parent", email="p@gmail.com",
                     full_name="Suresh Sharma", parent_id="PAR_001")
STUDENT = UserContext(user_id="USR_STU_001", username="student1", persona="Student", email="s@srmist.edu.in",
                      full_name="Aarav Sharma", student_id="RA2611003010001", department_id="DEP_CSE")


@pytest.fixture(scope="module", autouse=True)
def seeded():
    Base.metadata.create_all(bind=engine)
    seed_database()
    os.environ["BENCHMARK_MODE"] = "1"
    yield
    os.environ.pop("BENCHMARK_MODE", None)


def test_every_persona_has_a_policy():
    assert set(RESPONSE_POLICIES) == {p.value for p in Persona}


@pytest.mark.parametrize("persona", [p.value for p in Persona])
def test_system_prompt_carries_persona_rules(persona):
    prompt = ResponseGenerator.system_prompt_for(persona)
    assert policy_for(persona).name in prompt
    assert "ONLY the provided verified institutional evidence" in prompt  # base rules kept


def test_parent_sees_summary_not_raw_mark_sheet():
    r = AgentOrchestrator.process_query("What are the marks for my child?", PARENT)
    assert not r.is_refusal
    assert r.response_policy == "PARENT_SUMMARY"
    assert "per-course averages" in r.answer
    # assessment-level rows ("Cycle Test 1 - 44.0/50.0") are not released to parents
    assert not RAW_ROW.search(r.answer)


def test_student_sees_full_detail():
    r = AgentOrchestrator.process_query("What are my marks?", STUDENT)
    assert r.response_policy == "STUDENT_SELF_SERVICE"
    assert RAW_ROW.search(r.answer)


def test_summary_math():
    marks = [{"course_id": "C1", "course_title": "T", "marks_obtained": 40.0, "maximum_marks": 50.0},
             {"course_id": "C1", "course_title": "T", "marks_obtained": 20.0, "maximum_marks": 50.0}]
    out = summarize_marks("S1", marks)
    assert "average 60.0% across 2 assessment(s)" in out
