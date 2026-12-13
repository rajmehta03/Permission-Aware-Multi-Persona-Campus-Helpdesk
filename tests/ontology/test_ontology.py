"""OWL ontology: syntax, required terms, alignment with MySQL/Neo4j, and reasoning checks."""
import sys
from pathlib import Path

from rdflib import RDF

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "knowledge" / "ontology"))
import validate_ontology as vo  # noqa: E402


def test_ontology_parses_and_has_required_terms():
    g = vo.load()
    assert vo.structural_checks(g) == []


def test_ontology_aligns_with_mysql_and_graph_sync():
    res = vo.alignment_checks(vo.load())
    assert res["problems"] == []
    terms = {m["term"] for m in res["mapping"]}
    assert {"Student", "PARENT_OF", "HAS_PREREQUISITE", "PayrollRecord"} <= terms


def test_reasoning_infers_transitive_prerequisites_and_inverse():
    g = vo.load()
    vo.load_instances(g)
    vo.reason(g)
    assert vo.consistency(g) == []
    c308 = vo.CAMP["Course_18CSE308J"]
    assert (c308, vo.CAMP.HAS_PREREQUISITE, vo.CAMP["Course_18CSE302J"]) in g  # inferred (2 hops)
    assert (vo.CAMP["Student_RA2611003010001"], vo.CAMP.CHILD_OF, vo.CAMP["Parent_PAR_001"]) in g
    assert (vo.CAMP["Student_RA2611003010001"], RDF.type, vo.CAMP.Person) in g


def test_reasoner_detects_disjointness_and_cycles():
    g = vo.load()
    x = vo.CAMP["Someone"]
    g.add((x, RDF.type, vo.CAMP.Student))
    g.add((x, RDF.type, vo.CAMP.Faculty))
    a, b = vo.CAMP["Course_A"], vo.CAMP["Course_B"]
    g.add((a, vo.CAMP.HAS_PREREQUISITE, b))
    g.add((b, vo.CAMP.HAS_PREREQUISITE, a))
    vo.reason(g)
    problems = vo.consistency(g)
    assert any("both Student and Faculty" in p for p in problems)
    assert any("HAS_PREREQUISITE itself" in p for p in problems)
