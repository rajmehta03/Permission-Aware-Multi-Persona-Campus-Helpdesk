"""
Live Neo4j GraphRAG, graph synchronisation and graph-failure behaviour.
These tests need the live Neo4j instance (skipped otherwise).
"""
import inspect

import pytest

from backend.database import connection as conn
from backend.security.auth_schemas import UserContext
from backend.security.scope import AuthorizedScope, ScopeError
from backend.retrieval import graph_retriever as gr
from backend.retrieval.graph_retriever import CampusGraphRetriever as G, GraphUnavailable
from backend.agents.orchestrator import AgentOrchestrator

neo4j_live = pytest.mark.skipif(not conn.check_neo4j_health().get("connected"), reason="Live Neo4j not reachable")

STUDENT = UserContext(user_id="USR_STU_001", username="student1", persona="Student", email="s@x.in",
                      full_name="Aarav Sharma", student_id="RA2611003010001", department_id="DEP_CSE")
FACULTY = UserContext(user_id="USR_FAC_001", username="faculty1", persona="Faculty", email="f@x.in",
                      full_name="Dr. K. Aravamudhan", faculty_id="FAC_CSE_101", department_id="DEP_CSE")
VISITOR = UserContext(user_id="USR_VIS_001", username="visitor1", persona="Visitor", email="v@x.in",
                      full_name="Guest Visitor")


def _scope(**kw):
    base = dict(decision_id="dec_test", user_id="u", persona="Student", resource="marks", reason_code="X")
    base.update(kw)
    return AuthorizedScope(**base)


# ---------------------------------------------------------------- retrieval from live Neo4j
@neo4j_live
def test_multi_hop_prerequisites_come_from_neo4j():
    res = G.course_prerequisites("CSE308J")
    chains = {tuple(r["chain"]) for r in res.rows}
    assert ("CSE308J", "CSE303J") in chains                    # 1 hop
    assert ("CSE308J", "CSE303J", "CSE302J") in chains         # 2 hops
    assert res.source == "neo4j" and res.paths


@neo4j_live
def test_prerequisite_instructors_three_hop_query():
    res = G.prerequisite_instructors("CSE308J")
    assert {"FAC_CSE_102", "FAC_CSE_101"} <= {r["faculty_id"] for r in res.rows}
    assert all("<-[:TEACHES]-" in p for p in res.paths)


@neo4j_live
def test_course_department_faculty_context():
    row = G.course_context("CSE303J").rows[0]
    assert row["department_id"] == "DEP_CSE" and row["department_faculty"] > 0
    assert {"FAC_CSE_102", "FAC_CSE_106"} <= {i["faculty_id"] for i in row["instructors"]}


@neo4j_live
def test_student_network_requires_matching_scope():
    res = G.student_network(_scope(student_id="RA2611003010001"))
    assert any(r["faculty_id"] == "FAC_CSE_101" for r in res.rows)
    assert any("ENROLLED_IN" in p and "TEACHES" in p for p in res.paths)
    with pytest.raises(ScopeError):
        G.student_network(_scope())  # no student in scope -> refused


@neo4j_live
def test_answer_graph_evidence_is_from_neo4j_with_paths():
    r = AgentOrchestrator.process_query("What are my marks?", STUDENT)
    assert "[GRAPH_ACADEMIC_NETWORK#RA2611003010001]" in r.citations


@neo4j_live
def test_course_info_question_uses_graph_for_visitor():
    r = AgentOrchestrator.process_query("Who teaches CSE303J and which department offers it?", VISITOR)
    assert not r.is_refusal
    assert "[GRAPH_COURSE_CONTEXT#CSE303J]" in r.citations


def test_cypher_injection_in_parameter_is_inert():
    """User text only ever travels as a parameter; a malicious course string matches nothing."""
    try:
        rows = G.run("course_prerequisites", cid="x'}) DETACH DELETE n //")
    except GraphUnavailable:
        pytest.skip("Neo4j offline")
    assert rows == []
    assert G.run("course_context", cid="CSE301J")  # graph untouched


def test_query_text_has_no_user_interpolation_and_bounded_depth():
    for name, q in gr.CYPHER.items():
        assert "LIMIT $limit" in q, name
        assert q.count("{") == q.count("}"), name
    assert gr._hops(99) == gr.settings.GRAPH_MAX_HOPS and gr._hops(-5) == 1


def test_no_hard_coded_graph_facts_in_retriever():
    src = inspect.getsource(gr)
    assert "18CSE30" not in src and "prerequisites = {" not in src
    assert "InMemoryCampusGraph" not in src


# ---------------------------------------------------------------- failures
def test_denied_request_runs_no_graph_query(monkeypatch):
    calls = []
    monkeypatch.setattr(G, "run", classmethod(lambda cls, name, hops=None, **p: calls.append(name) or []))
    r = AgentOrchestrator.process_query("Show me the marks of RA2611003010002", STUDENT)
    assert r.is_refusal and calls == []


def test_graph_outage_omits_graph_evidence_without_substitute(monkeypatch):
    monkeypatch.setattr(gr, "get_neo4j_driver", lambda: None)
    r = AgentOrchestrator.process_query("What are my marks?", STUDENT)
    assert not r.is_refusal
    assert not any(c.startswith("[GRAPH_") for c in r.citations)
    assert "[DB_MARKS#RA2611003010001]" in r.citations  # MySQL evidence still served


def test_scope_from_deny_decision_is_refused():
    from backend.security.policy_engine import PolicyDecision
    d = PolicyDecision(user_id="u", persona="Student", requested_action="READ", requested_resource="marks",
                       decision="DENY", reason_code="ERR")
    with pytest.raises(ScopeError):
        AuthorizedScope.from_decision(d, STUDENT)


# ---------------------------------------------------------------- synchronisation
@neo4j_live
def test_sync_is_idempotent_and_in_sync():
    from backend.database.graph_sync import run_sync
    res = run_sync(apply_changes=True)
    assert res["after"]["in_sync"]
    again = run_sync(apply_changes=False)
    assert again["status"] == "IN_SYNC"


@neo4j_live
def test_sync_detects_and_removes_edge_mysql_does_not_have():
    """Disagreement scenario: a PARENT_OF edge exists only in Neo4j. ReBAC must deny it,
    the checker must report it and the sync must remove it."""
    from backend.database.graph_sync import plan, apply
    from backend.security import graph_rebac
    from backend.security.policy_engine import PolicyEngine
    from backend.database.connection import SessionLocal
    drv = conn.get_neo4j_driver()
    with drv.session() as s:
        s.run("MATCH (p:Parent {parent_id:'PAR_001'}), (st:Student {student_id:'RA2611003010002'}) "
              "MERGE (p)-[:PARENT_OF {status:'ACTIVE'}]->(st)").consume()
    try:
        assert graph_rebac.graph_parent_of("PAR_001", "RA2611003010002") is True
        parent = UserContext(user_id="USR_PAR_001", username="parent1", persona="Parent", email="p@x.in",
                             full_name="Suresh Sharma", parent_id="PAR_001")
        with SessionLocal() as db:
            d = PolicyEngine.evaluate(user=parent, resource="marks", target_identifier="RA2611003010002", db=db)
            assert d.decision == "DENY"  # graph alone never grants access
            rep = plan(db, drv)
            assert ["PAR_001", "RA2611003010002"] in rep["relationships"]["PARENT_OF"]["missing_in_mysql"]
            assert apply(db, drv)["in_sync"]
    finally:
        with drv.session() as s:
            s.run("MATCH (:Parent {parent_id:'PAR_001'})-[r:PARENT_OF]->(:Student {student_id:'RA2611003010002'}) "
                  "DELETE r").consume()
    assert graph_rebac.graph_parent_of("PAR_001", "RA2611003010002") is False


@neo4j_live
def test_consistency_report_has_detail_sections():
    from backend.database.consistency import check_consistency
    rep = check_consistency()
    for key in ("duplicates", "property_drift", "invalid_relationships", "last_sync"):
        assert key in rep
    assert "HAS_PREREQUISITE" in rep["checks"] and "OFFERED_BY" in rep["checks"]


def test_data_quality_checks_pass():
    from backend.database.data_quality import check
    from backend.database.connection import SessionLocal
    with SessionLocal() as db:
        report = check(db)
    assert not any(report.values()), report
