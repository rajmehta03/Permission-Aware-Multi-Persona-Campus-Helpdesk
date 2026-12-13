"""
Relational <-> Graph Consistency Check
The policy engine verifies relationships (parent-of, teaches) in the relational DB,
while GraphRAG reads them from Neo4j. If the two stores disagree, the assistant could
explain or retrieve along a relationship the policy engine never approved. This module
compares the entities and relationships both stores must agree on.

Run from the project root:
    .venv\\Scripts\\python.exe -m backend.database.consistency
Exit code 0 = consistent, 1 = mismatches found, 2 = a store is unreachable.
"""
import sys
from typing import Any, Dict, Iterable, Set, Tuple

from sqlalchemy.orm import Session

from backend.database.models import (
    Course, CoursePrerequisite, Department, Enrollment, Faculty, GuardianLink, Parent, Student, TeachingAssignment,
)

# name -> (Neo4j Cypher returning a single column `k` (or `a`,`b` for pairs))
GRAPH_QUERIES: Dict[str, str] = {
    "Student": "MATCH (n:Student) RETURN n.student_id AS k",
    "Parent": "MATCH (n:Parent) RETURN n.parent_id AS k",
    "Faculty": "MATCH (n:Faculty) RETURN n.faculty_id AS k",
    "Course": "MATCH (n:Course) RETURN n.course_id AS k",
    "Department": "MATCH (n:Department) RETURN n.department_id AS k",
    "PARENT_OF (active)":
        "MATCH (p:Parent)-[r:PARENT_OF]->(s:Student) WHERE coalesce(r.status,'ACTIVE') = 'ACTIVE' "
        "RETURN p.parent_id AS a, s.student_id AS b",
    "TEACHES": "MATCH (f:Faculty)-[:TEACHES]->(c:Course) RETURN f.faculty_id AS a, c.course_id AS b",
    "ENROLLED_IN": "MATCH (s:Student)-[:ENROLLED_IN]->(c:Course) RETURN s.student_id AS a, c.course_id AS b",
    "BELONGS_TO (student)": "MATCH (s:Student)-[:BELONGS_TO]->(d:Department) RETURN s.student_id AS a, d.department_id AS b",
    "BELONGS_TO (faculty)": "MATCH (f:Faculty)-[:BELONGS_TO]->(d:Department) RETURN f.faculty_id AS a, d.department_id AS b",
    "OFFERED_BY": "MATCH (c:Course)-[:OFFERED_BY]->(d:Department) RETURN c.course_id AS a, d.department_id AS b",
    "HAS_PREREQUISITE": "MATCH (c:Course)-[:HAS_PREREQUISITE]->(p:Course) RETURN c.course_id AS a, p.course_id AS b",
}


def relational_snapshot(db: Session) -> Dict[str, Set[Any]]:
    """Reads the comparable entity ids and relationship pairs from the relational DB."""
    def ids(col) -> Set[str]:
        return {r[0] for r in db.query(col).all()}

    def pairs(a, b, *filters) -> Set[Tuple[str, str]]:
        q = db.query(a, b)
        for f in filters:
            q = q.filter(f)
        return {(x, y) for x, y in q.all()}

    return {
        "Student": ids(Student.student_id),
        "Parent": ids(Parent.parent_id),
        "Faculty": ids(Faculty.faculty_id),
        "Course": ids(Course.course_id),
        "Department": ids(Department.department_id),
        "PARENT_OF (active)": pairs(GuardianLink.parent_id, GuardianLink.student_id, GuardianLink.status == "ACTIVE"),
        "TEACHES": pairs(TeachingAssignment.faculty_id, TeachingAssignment.course_id),
        "ENROLLED_IN": pairs(Enrollment.student_id, Enrollment.course_id),
        "BELONGS_TO (student)": pairs(Student.student_id, Student.department_id),
        "BELONGS_TO (faculty)": pairs(Faculty.faculty_id, Faculty.department_id),
        "OFFERED_BY": pairs(Course.course_id, Course.department_id),
        "HAS_PREREQUISITE": pairs(CoursePrerequisite.course_id, CoursePrerequisite.prerequisite_course_id),
    }


def graph_snapshot(driver) -> Dict[str, Set[Any]]:
    """Reads the same ids / pairs from Neo4j (read transactions only)."""
    def run(query: str) -> Iterable[Dict[str, Any]]:
        with driver.session() as s:
            return s.execute_read(lambda tx: [r.data() for r in tx.run(query)])

    out: Dict[str, Set[Any]] = {}
    for name, query in GRAPH_QUERIES.items():
        rows = run(query)
        out[name] = {(r["a"], r["b"]) for r in rows} if " AS a" in query else {r["k"] for r in rows}
    return out


def compare(relational: Dict[str, Set[Any]], graph: Dict[str, Set[Any]], sample: int = 5) -> Dict[str, Any]:
    """Diffs two snapshots. Pure function, so it is easy to unit test."""
    report: Dict[str, Any] = {"consistent": True, "checks": {}}
    for name in relational:
        rel, gr = relational[name], graph.get(name, set())
        only_rel, only_graph = rel - gr, gr - rel
        ok = not only_rel and not only_graph
        report["checks"][name] = {
            "relational": len(rel),
            "graph": len(gr),
            "consistent": ok,
            "only_in_relational": sorted(map(str, only_rel))[:sample],
            "only_in_graph": sorted(map(str, only_graph))[:sample],
        }
        report["consistent"] &= ok
    return report


def check_consistency() -> Dict[str, Any]:
    from backend.database.connection import SessionLocal, get_neo4j_driver, _active_db_type
    driver = get_neo4j_driver()
    if driver is None:
        return {"consistent": False, "error": "Neo4j unreachable", "relational_dialect": _active_db_type}
    from backend.database import graph_sync
    with SessionLocal() as db:
        report = compare(relational_snapshot(db), graph_snapshot(driver))
        # Deeper checks: duplicate edges, property drift, wrongly-typed / legacy edges
        detail = graph_sync.plan(db, driver)
        report["duplicates"] = {k: v["duplicates"][:5] for k, v in detail["relationships"].items() if v["duplicates"]}
        report["property_drift"] = {
            k: len(v["property_drift"]) for sec in ("nodes", "relationships")
            for k, v in detail[sec].items() if v["property_drift"]}
        report["invalid_relationships"] = detail["invalid"]
        report["last_sync"] = graph_sync.last_sync_status(db)
    report["consistent"] = bool(report["consistent"] and detail["in_sync"])
    report["remedy"] = None if report["consistent"] else (
        r"Run: .venv\Scripts\python.exe -m backend.database.graph_sync --apply  (MySQL is the system of record)")
    report["relational_dialect"] = _active_db_type
    return report


def main() -> int:
    report = check_consistency()
    if "error" in report:
        print(f"Cannot check: {report['error']}")
        return 2
    print(f"Relational store: {report['relational_dialect'].upper()}  vs  Neo4j")
    for name, c in report["checks"].items():
        mark = "OK " if c["consistent"] else "MISMATCH"
        print(f"  [{mark}] {name:<20} relational={c['relational']:<5} graph={c['graph']:<5}")
        if not c["consistent"]:
            print(f"        only in relational: {c['only_in_relational']}")
            print(f"        only in graph:      {c['only_in_graph']}")
    for key in ("duplicates", "property_drift", "invalid_relationships"):
        if report.get(key):
            print(f"  [MISMATCH] {key}: {report[key]}")
    ls = report.get("last_sync", {})
    print(f"Last graph sync: run {ls.get('run_id')} {ls.get('mode')} {ls.get('status')} at {ls.get('finished_at')}")
    if report.get("remedy"):
        print("Remedy:", report["remedy"])
    print("RESULT:", "CONSISTENT" if report["consistent"] else "INCONSISTENT")
    return 0 if report["consistent"] else 1


if __name__ == "__main__":
    sys.exit(main())
