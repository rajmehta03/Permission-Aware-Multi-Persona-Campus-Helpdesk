"""
#6 Relationship checks are confirmed in Neo4j as well as MySQL.
- Both agree           -> ALLOW, scope predicate says verified_by = 'mysql+neo4j'
- Stores disagree      -> DENY ERR_RELATIONSHIP_STORES_DISAGREE (fail closed)
- Graph unreachable    -> MySQL decides ('mysql_only'), or DENY in strict mode
"""
import pytest

import backend.security.policy_engine as pe
from backend.database.connection import engine, Base, SessionLocal, check_neo4j_health
from backend.security import graph_rebac
from backend.security.auth_schemas import UserContext
from backend.security.policies import ReasonCode, Resource
from backend.security.policy_engine import PolicyEngine
from database.seed_data import seed_database

PARENT = UserContext(user_id="USR_PAR_001", username="parent1", persona="Parent", email="p@gmail.com",
                     full_name="Suresh Sharma", parent_id="PAR_001")
FACULTY = UserContext(user_id="USR_FAC_001", username="faculty1", persona="Faculty", email="f@srmist.edu.in",
                      full_name="Dr. K. Aravamudhan", faculty_id="FAC_CSE_101", department_id="DEP_CSE")
neo4j_live = pytest.mark.skipif(not check_neo4j_health().get("connected"), reason="Live Neo4j not reachable")


@pytest.fixture(scope="module", autouse=True)
def seeded():
    Base.metadata.create_all(bind=engine)
    seed_database()


def parent_decision(target="RA2611003010001"):
    with SessionLocal() as db:
        return PolicyEngine.evaluate(user=PARENT, resource=Resource.STUDENT_MARKS.value, target_identifier=target, db=db)


def faculty_decision(course="CSE301J"):
    with SessionLocal() as db:
        return PolicyEngine.evaluate(user=FACULTY, resource=Resource.STUDENT_MARKS.value, target_identifier=course, db=db)


@neo4j_live
def test_live_graph_confirms_real_edges_and_rejects_fake_ones():
    assert graph_rebac.graph_parent_of("PAR_001", "RA2611003010001") is True
    assert graph_rebac.graph_parent_of("PAR_001", "RA2611003010002") is False
    assert graph_rebac.graph_teaches("FAC_CSE_101", "CSE301J") is True
    assert graph_rebac.graph_teaches("FAC_CSE_101", "CSE303J") is False


@neo4j_live
def test_parent_decision_verified_in_both_stores():
    d = parent_decision()
    assert d.decision == "ALLOW"
    assert "verified_by = 'mysql+neo4j'" in d.scope_predicate


@neo4j_live
def test_faculty_decision_verified_in_both_stores():
    d = faculty_decision()
    assert d.decision == "ALLOW"
    assert "verified_by = 'mysql+neo4j'" in d.scope_predicate


@pytest.mark.parametrize("which", ["parent", "faculty"])
def test_stores_disagree_denies(monkeypatch, which):
    monkeypatch.setattr(graph_rebac, "graph_parent_of", lambda *a: False)
    monkeypatch.setattr(graph_rebac, "graph_teaches", lambda *a: False)
    d = parent_decision() if which == "parent" else faculty_decision()
    assert d.decision == "DENY"
    assert d.reason_code == ReasonCode.ERR_RELATIONSHIP_STORES_DISAGREE.value


def test_graph_unavailable_falls_back_to_mysql(monkeypatch):
    monkeypatch.setattr(graph_rebac, "graph_parent_of", lambda *a: None)
    monkeypatch.setattr(pe.settings, "REBAC_REQUIRE_GRAPH", False)
    d = parent_decision()
    assert d.decision == "ALLOW"
    assert "verified_by = 'mysql_only'" in d.scope_predicate


def test_graph_unavailable_denies_in_strict_mode(monkeypatch):
    monkeypatch.setattr(graph_rebac, "graph_parent_of", lambda *a: None)
    monkeypatch.setattr(pe.settings, "REBAC_REQUIRE_GRAPH", True)
    d = parent_decision()
    assert d.decision == "DENY"
    assert d.reason_code == ReasonCode.ERR_RELATIONSHIP_GRAPH_UNAVAILABLE.value


def test_graph_cannot_grant_what_mysql_denies(monkeypatch):
    """The graph only confirms: a graph edge with no MySQL link never allows."""
    monkeypatch.setattr(graph_rebac, "graph_parent_of", lambda *a: True)
    d = parent_decision("RA2611003010002")
    assert d.decision == "DENY"
    assert d.reason_code == ReasonCode.ERR_PARENT_NOT_LINKED.value
