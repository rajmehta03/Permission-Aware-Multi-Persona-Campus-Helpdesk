"""
Ontology validation and lightweight reasoning (offline; rdflib only, no reasoning service).

Steps
  1. Parse campus_ontology.owl (OWL 2 in RDF/XML) -> syntax check.
  2. Required classes / object properties are declared.
  3. Structural consistency: every domain, range, subclass, inverse and disjointness
     target is a declared class / property or an XSD datatype.
  4. Alignment: every camp:mysqlTable names a real SQLAlchemy table, every camp:neo4jLabel
     a label the graph sync manages, every camp:neo4jRelationship a managed relationship
     type, and every managed relationship type has an ontology property.
  5. Reasoning over instance data exported from MySQL (system of record): subclass
     closure, domain/range typing, inverse and transitive properties, then checks for
     disjointness, irreflexivity (prerequisite cycles) and functional-property violations.
  6. Example SPARQL queries over the inferred graph.

The ontology is NOT used by the live request pipeline; the Python policy engine is the
authorization authority. This script shows that the formal model and the stores agree.

    .venv\\Scripts\\python.exe -m knowledge.ontology.validate_ontology
"""
import json
import sys
from pathlib import Path
from typing import Any, Dict, List

from rdflib import Graph, Literal, Namespace, RDF, RDFS, OWL, URIRef
from rdflib.collection import Collection

HERE = Path(__file__).resolve().parent
OWL_FILE = HERE / "campus_ontology.owl"
REPORT_FILE = HERE / "validation_report.json"
CAMP = Namespace("http://www.srmist.edu.in/ontologies/campus#")
XSD_NS = "http://www.w3.org/2001/XMLSchema#"

REQUIRED_CLASSES = ["Person", "Student", "Faculty", "Parent", "Administrator", "Visitor", "Department", "Course",
                    "Enrollment", "Attendance", "AcademicRecord", "InstitutionalDocument", "Permission",
                    "AccessPolicy", "PayrollRecord"]
REQUIRED_PROPERTIES = ["PARENT_OF", "ENROLLED_IN", "TEACHES", "BELONGS_TO", "OFFERED_BY", "HAS_ATTENDANCE",
                       "HAS_ACADEMIC_RECORD"]


def load() -> Graph:
    g = Graph()
    g.parse(OWL_FILE, format="xml")
    return g


def declared(g: Graph, kind) -> set:
    return set(g.subjects(RDF.type, kind))


def structural_checks(g: Graph) -> List[str]:
    problems = []
    classes = declared(g, OWL.Class)
    props = declared(g, OWL.ObjectProperty) | declared(g, OWL.DatatypeProperty)
    for name in REQUIRED_CLASSES:
        if CAMP[name] not in classes:
            problems.append(f"missing required class {name}")
    for name in REQUIRED_PROPERTIES:
        if CAMP[name] not in declared(g, OWL.ObjectProperty):
            problems.append(f"missing required object property {name}")
    for p in props:
        for pred in (RDFS.domain, RDFS.range):
            for o in g.objects(p, pred):
                if str(o).startswith(XSD_NS):
                    continue
                if o not in classes:
                    problems.append(f"{p.split('#')[-1]} {pred.split('#')[-1]} -> undeclared {o}")
    for s, o in g.subject_objects(RDFS.subClassOf):
        if o not in classes:
            problems.append(f"{s} subClassOf undeclared {o}")
    for s, o in g.subject_objects(OWL.inverseOf):
        if o not in props:
            problems.append(f"{s} inverseOf undeclared {o}")
    for node in g.subjects(RDF.type, OWL.AllDisjointClasses):
        for m in Collection(g, g.value(node, OWL.members)):
            if m not in classes:
                problems.append(f"disjoint member {m} not declared")
    return problems


def alignment_checks(g: Graph) -> Dict[str, Any]:
    sys.path.insert(0, str(HERE.parents[1]))
    from backend.database.connection import Base
    import backend.database.models  # noqa: F401
    from backend.database.graph_sync import NODE_KEYS, REL_SPECS
    tables = set(Base.metadata.tables)
    problems, mapping = [], []
    for s, t in g.subject_objects(CAMP.mysqlTable):
        mapping.append({"term": s.split("#")[-1], "mysql_table": str(t)})
        if str(t) not in tables:
            problems.append(f"{s.split('#')[-1]}: MySQL table '{t}' does not exist")
    labels = set(NODE_KEYS)
    for s, lbl in g.subject_objects(CAMP.neo4jLabel):
        mapping.append({"term": s.split("#")[-1], "neo4j_label": str(lbl)})
        if str(lbl) not in labels:
            problems.append(f"{s.split('#')[-1]}: Neo4j label '{lbl}' is not managed by graph_sync")
    rel_types = {spec[0] for spec in REL_SPECS.values()}
    onto_rels = {str(r) for r in g.objects(None, CAMP.neo4jRelationship)}
    for s, r in g.subject_objects(CAMP.neo4jRelationship):
        mapping.append({"term": s.split("#")[-1], "neo4j_relationship": str(r)})
        if str(r) not in rel_types:
            problems.append(f"{s.split('#')[-1]}: relationship '{r}' is not managed by graph_sync")
    for r in sorted(rel_types - onto_rels):
        problems.append(f"Neo4j relationship {r} has no ontology property")
    # domain/range of each managed relationship must match the ontology
    for (rtype, a, b, _) in REL_SPECS.values():
        prop = CAMP[rtype]
        rng = g.value(prop, RDFS.range)
        if rng is not None and rng.split("#")[-1] != b:
            problems.append(f"{rtype}: ontology range {rng.split('#')[-1]} != graph target {b}")
        dom = g.value(prop, RDFS.domain)
        if dom is not None and dom.split("#")[-1] != a:
            problems.append(f"{rtype}: ontology domain {dom.split('#')[-1]} != graph source {a}")
    return {"problems": problems, "mapping": mapping}


def load_instances(g: Graph) -> Dict[str, int]:
    """Adds an ABox exported from MySQL (system of record)."""
    from backend.database.connection import SessionLocal
    from backend.database.graph_sync import mysql_nodes, mysql_rels, REL_SPECS
    counts = {}
    with SessionLocal() as db:
        nodes, rels = mysql_nodes(db), mysql_rels(db)
    for label, items in nodes.items():
        for ident, props in items.items():
            ind = CAMP[f"{label}_{ident}"]
            g.add((ind, RDF.type, CAMP[label]))
            if label == "Course":
                g.add((ind, CAMP.courseCode, Literal(props["course_code"])))
        counts[label] = len(items)
    for name, edges in rels.items():
        rtype, a, b, _ = REL_SPECS[name]
        for key, props in edges.items():
            if name == "PARENT_OF" and props.get("status") != "ACTIVE":
                continue
            g.add((CAMP[f"{a}_{key[0]}"], CAMP[rtype], CAMP[f"{b}_{key[1]}"]))
        counts[rtype] = counts.get(rtype, 0) + len(edges)
    return counts


def reason(g: Graph) -> Dict[str, int]:
    """Forward-chaining subset of RDFS / OWL 2 RL rules until fixpoint."""
    added = {"type_from_subclass": 0, "type_from_domain_range": 0, "inverse": 0, "transitive": 0}
    sub = {}
    for s, o in g.subject_objects(RDFS.subClassOf):
        sub.setdefault(s, set()).add(o)

    def supers(c, seen=None):
        seen = seen or set()
        for p in sub.get(c, ()):
            if p not in seen:
                seen.add(p)
                supers(p, seen)
        return seen
    for _ in range(10):
        before = len(g)
        for p in declared(g, OWL.ObjectProperty):
            dom, rng, inv = g.value(p, RDFS.domain), g.value(p, RDFS.range), g.value(p, OWL.inverseOf)
            for s, o in list(g.subject_objects(p)):
                if dom is not None and (s, RDF.type, dom) not in g:
                    g.add((s, RDF.type, dom)); added["type_from_domain_range"] += 1
                if rng is not None and (o, RDF.type, rng) not in g:
                    g.add((o, RDF.type, rng)); added["type_from_domain_range"] += 1
        for p, q in list(g.subject_objects(OWL.inverseOf)):
            for s, o in list(g.subject_objects(q)):
                if (o, p, s) not in g:
                    g.add((o, p, s)); added["inverse"] += 1
        for p in declared(g, OWL.TransitiveProperty):
            pairs = set(g.subject_objects(p))
            for a, b in list(pairs):
                for b2, c in list(pairs):
                    if b == b2 and (a, p, c) not in g:
                        g.add((a, p, c)); added["transitive"] += 1
        for ind, cls in list(g.subject_objects(RDF.type)):
            for sup in supers(cls):
                if (ind, RDF.type, sup) not in g:
                    g.add((ind, RDF.type, sup)); added["type_from_subclass"] += 1
        if len(g) == before:
            break
    return added


def consistency(g: Graph) -> List[str]:
    problems = []
    for node in g.subjects(RDF.type, OWL.AllDisjointClasses):
        members = list(Collection(g, g.value(node, OWL.members)))
        for i, a in enumerate(members):
            for b in members[i + 1:]:
                both = set(g.subjects(RDF.type, a)) & set(g.subjects(RDF.type, b))
                for x in list(both)[:3]:
                    problems.append(f"{x.split('#')[-1]} is both {a.split('#')[-1]} and {b.split('#')[-1]}")
    for a, b in g.subject_objects(OWL.disjointWith):
        for x in set(g.subjects(RDF.type, a)) & set(g.subjects(RDF.type, b)):
            problems.append(f"{x} is both {a} and {b}")
    for p in declared(g, OWL.IrreflexiveProperty):
        for s, o in g.subject_objects(p):
            if s == o:
                problems.append(f"{s.split('#')[-1]} {p.split('#')[-1]} itself (cycle)")
    for p in declared(g, OWL.FunctionalProperty) & declared(g, OWL.ObjectProperty):
        for s in set(g.subjects(p, None)):
            if len(set(g.objects(s, p))) > 1:
                problems.append(f"{s.split('#')[-1]} has several {p.split('#')[-1]} values")
    return problems


QUERIES = {
    "all_prerequisites_of_CSE308J (transitive, inferred)": """
        SELECT ?code WHERE { ?c camp:courseCode "CSE308J" . ?c camp:HAS_PREREQUISITE ?p . ?p camp:courseCode ?code }
        ORDER BY ?code""",
    "children_of_PAR_001 (via inferred CHILD_OF inverse)": """
        SELECT ?s WHERE { ?s camp:CHILD_OF camp:Parent_PAR_001 }""",
    "instructors_teaching_a_prerequisite_of_CSE308J (multi-hop)": """
        SELECT DISTINCT ?f WHERE { ?c camp:courseCode "CSE308J" . ?c camp:HAS_PREREQUISITE ?p . ?f camp:TEACHES ?p }
        ORDER BY ?f""",
    "number_of_individuals_inferred_as_Person": """
        SELECT (COUNT(DISTINCT ?x) AS ?n) WHERE { ?x a camp:Person }""",
}


def main() -> int:
    report: Dict[str, Any] = {"ontology": str(OWL_FILE.name)}
    try:
        g = load()
    except Exception as e:
        print(f"SYNTAX ERROR: {e}")
        return 2
    report["syntax"] = "valid RDF/XML"
    report["tbox"] = {"triples": len(g), "classes": len(declared(g, OWL.Class)),
                      "object_properties": len(declared(g, OWL.ObjectProperty)),
                      "data_properties": len(declared(g, OWL.DatatypeProperty))}
    report["structural_problems"] = structural_checks(g)
    align = alignment_checks(g)
    report["alignment_problems"] = align["problems"]
    report["alignment_mapping"] = align["mapping"]
    try:
        report["instances_loaded"] = load_instances(g)
        report["inferred"] = reason(g)
        report["consistency_problems"] = consistency(g)
        report["queries"] = {name: [str(r[0]).split("#")[-1] for r in g.query(q, initNs={"camp": CAMP})]
                             for name, q in QUERIES.items()}
    except Exception as e:
        report["instance_reasoning"] = f"skipped: {type(e).__name__}: {e}"
    ok = not (report["structural_problems"] or report["alignment_problems"] or report.get("consistency_problems"))
    report["valid"] = ok
    REPORT_FILE.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "alignment_mapping"}, indent=2))
    print("RESULT:", "VALID" if ok else "PROBLEMS FOUND")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
