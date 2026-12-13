"""
MySQL -> Neo4j synchronisation (MySQL is the system of record).

The graph holds the connected institutional relationships that GraphRAG traverses and
that ReBAC confirms. This module makes the graph match MySQL:

  * nodes      Department, Student, Faculty, Parent, Course  (MERGE on their id, SET properties)
  * edges      PARENT_OF, TEACHES, ENROLLED_IN, BELONGS_TO (Student|Faculty -> Department),
               OFFERED_BY (Course -> Department), HAS_PREREQUISITE (Course -> Course)
  * removes    graph nodes/edges of these types that MySQL does not have, duplicate edges,
               and the legacy PREREQUISITE_FOR edge type (replaced by HAS_PREREQUISITE)

It is idempotent (a second run changes nothing), never touches labels or relationship
types it does not manage, and records every run in the MySQL table graph_sync_runs.
Default is a DRY RUN that only reports the plan:

    .venv\\Scripts\\python.exe -m backend.database.graph_sync            # dry run
    .venv\\Scripts\\python.exe -m backend.database.graph_sync --apply    # apply
"""
import argparse
import json
import sys
from typing import Any, Dict, List, Tuple

from sqlalchemy.orm import Session

from backend.core.logging import logger
from backend.database.models import (
    Course, CoursePrerequisite, Department, Enrollment, Faculty, GraphSyncRun, GuardianLink, Parent,
    Student, TeachingAssignment, User, utc_now,
)

# label -> id property
NODE_KEYS = {"Department": "department_id", "Student": "student_id", "Faculty": "faculty_id",
             "Parent": "parent_id", "Course": "course_id"}

# rel name -> (type, from label, to label, key property names on the edge)
REL_SPECS = {
    "PARENT_OF": ("PARENT_OF", "Parent", "Student", ()),
    "TEACHES": ("TEACHES", "Faculty", "Course", ("section",)),
    "ENROLLED_IN": ("ENROLLED_IN", "Student", "Course", ()),
    "STUDENT_BELONGS_TO": ("BELONGS_TO", "Student", "Department", ()),
    "FACULTY_BELONGS_TO": ("BELONGS_TO", "Faculty", "Department", ()),
    "OFFERED_BY": ("OFFERED_BY", "Course", "Department", ()),
    "HAS_PREREQUISITE": ("HAS_PREREQUISITE", "Course", "Course", ()),
}
LEGACY_REL_TYPES = ("PREREQUISITE_FOR",)


# ---------------------------------------------------------------------- MySQL side
def mysql_nodes(db: Session) -> Dict[str, Dict[str, Dict[str, Any]]]:
    """{label: {id: properties}} from MySQL."""
    names = {u.user_id: u.full_name for u in db.query(User.user_id, User.full_name).all()}
    out: Dict[str, Dict[str, Dict[str, Any]]] = {k: {} for k in NODE_KEYS}
    for d in db.query(Department).all():
        out["Department"][d.department_id] = {"name": d.department_name, "building": d.building,
                                              "head": d.head_of_department}
    for s in db.query(Student).all():
        out["Student"][s.student_id] = {"name": names.get(s.user_id, s.student_id), "semester": s.semester,
                                        "degree_program": s.degree_program, "dept": s.department_id}
    for f in db.query(Faculty).all():
        out["Faculty"][f.faculty_id] = {"name": names.get(f.user_id, f.faculty_id), "designation": f.designation,
                                        "cabin": f.cabin_location, "dept": f.department_id}
    for p in db.query(Parent).all():
        out["Parent"][p.parent_id] = {"name": names.get(p.user_id, p.parent_id), "relation": p.relationship_type}
    for c in db.query(Course).all():
        out["Course"][c.course_id] = {"course_code": c.course_code, "title": c.course_title, "credits": c.credits,
                                      "semester": c.semester, "dept": c.department_id}
    return out


def mysql_rels(db: Session) -> Dict[str, Dict[Tuple, Dict[str, Any]]]:
    """{rel name: {(from_id, to_id, *key): properties}} from MySQL."""
    out: Dict[str, Dict[Tuple, Dict[str, Any]]] = {k: {} for k in REL_SPECS}
    for g in db.query(GuardianLink).all():
        out["PARENT_OF"][(g.parent_id, g.student_id)] = {"status": g.status}
    for t in db.query(TeachingAssignment).all():
        out["TEACHES"][(t.faculty_id, t.course_id, t.section)] = {"section": t.section}
    for e in db.query(Enrollment).all():
        out["ENROLLED_IN"][(e.student_id, e.course_id)] = {"section": e.section, "academic_year": e.academic_year,
                                                           "status": e.status}
    for s in db.query(Student.student_id, Student.department_id).all():
        out["STUDENT_BELONGS_TO"][(s[0], s[1])] = {}
    for f in db.query(Faculty.faculty_id, Faculty.department_id).all():
        out["FACULTY_BELONGS_TO"][(f[0], f[1])] = {}
    for c in db.query(Course.course_id, Course.department_id).all():
        out["OFFERED_BY"][(c[0], c[1])] = {}
    for p in db.query(CoursePrerequisite).all():
        out["HAS_PREREQUISITE"][(p.course_id, p.prerequisite_course_id)] = {}
    return out


# ---------------------------------------------------------------------- Neo4j side
def _read(driver, query: str, **params) -> List[Dict[str, Any]]:
    with driver.session() as s:
        return s.execute_read(lambda tx: [r.data() for r in tx.run(query, **params)])


def _write(driver, query: str, **params) -> None:
    with driver.session() as s:
        s.execute_write(lambda tx: tx.run(query, **params).consume())


def graph_nodes(driver) -> Dict[str, Dict[str, Dict[str, Any]]]:
    out = {}
    for label, key in NODE_KEYS.items():
        rows = _read(driver, f"MATCH (n:`{label}`) RETURN n.`{key}` AS id, properties(n) AS props")
        out[label] = {r["id"]: {k: v for k, v in r["props"].items() if k != key} for r in rows}
    return out


def graph_rels(driver) -> Dict[str, List[Dict[str, Any]]]:
    """{rel name: [{"key": tuple, "props": {...}, "eid": elementId}]} (keeps duplicates)."""
    out = {}
    for name, (rtype, a, b, keyprops) in REL_SPECS.items():
        ka, kb = NODE_KEYS[a], NODE_KEYS[b]
        rows = _read(driver, f"MATCH (x:`{a}`)-[r:`{rtype}`]->(y:`{b}`) "
                             f"RETURN x.`{ka}` AS a, y.`{kb}` AS b, properties(r) AS props, elementId(r) AS eid")
        out[name] = [{"key": (r["a"], r["b"], *[r["props"].get(k) for k in keyprops]),
                      "props": r["props"], "eid": r["eid"]} for r in rows]
    return out


def invalid_relationships(driver) -> List[Dict[str, Any]]:
    """Edges of a managed type whose endpoints have the wrong labels, plus legacy edge types."""
    out = []
    for rtype in sorted({s[0] for s in REL_SPECS.values()}):
        allowed = [(a, b) for (t, a, b, _) in REL_SPECS.values() if t == rtype]
        cond = " OR ".join(f"(x:`{a}` AND y:`{b}`)" for a, b in allowed)
        for r in _read(driver, f"MATCH (x)-[r:`{rtype}`]->(y) WHERE NOT ({cond}) "
                               f"RETURN labels(x) AS fl, labels(y) AS tl, count(r) AS n"):
            out.append({"type": rtype, "from": r["fl"], "to": r["tl"], "count": r["n"]})
    for legacy in LEGACY_REL_TYPES:
        n = _read(driver, f"MATCH ()-[r:`{legacy}`]->() RETURN count(r) AS n")[0]["n"]
        if n:
            out.append({"type": legacy, "legacy": True, "count": n,
                        "fix": "replaced by HAS_PREREQUISITE; removed by graph_sync --apply"})
    return out


# ---------------------------------------------------------------------- planning
def plan(db: Session, driver) -> Dict[str, Any]:
    """Diff MySQL and Neo4j. Pure read; returns what a sync would change."""
    mn, gn = mysql_nodes(db), graph_nodes(driver)
    mr, gr = mysql_rels(db), graph_rels(driver)
    report: Dict[str, Any] = {"nodes": {}, "relationships": {}, "invalid": invalid_relationships(driver)}
    for label in NODE_KEYS:
        m, g = mn[label], gn[label]
        changed = [i for i in m if i in g and any(g[i].get(k) != v for k, v in m[i].items())]
        report["nodes"][label] = {
            "mysql": len(m), "neo4j": len(g),
            "missing_in_neo4j": sorted(set(m) - set(g)), "missing_in_mysql": sorted(set(g) - set(m), key=str),
            "property_drift": sorted(changed),
        }
    for name in REL_SPECS:
        m = mr[name]
        seen: Dict[Tuple, int] = {}
        for e in gr[name]:
            seen[e["key"]] = seen.get(e["key"], 0) + 1
        g_keys = set(seen)
        drift = [k for k in m if k in g_keys and any(
            next(e for e in gr[name] if e["key"] == k)["props"].get(p) != v for p, v in m[k].items())]
        report["relationships"][name] = {
            "type": REL_SPECS[name][0], "mysql": len(m), "neo4j": len(gr[name]),
            "missing_in_neo4j": sorted(map(list, set(m) - g_keys)),
            "missing_in_mysql": sorted(map(list, g_keys - set(m)), key=str),
            "duplicates": sorted([list(k) for k, n in seen.items() if n > 1], key=str),
            "property_drift": sorted(map(list, drift)),
        }
    report["in_sync"] = not report["invalid"] and all(
        not (v["missing_in_neo4j"] or v["missing_in_mysql"] or v["property_drift"])
        for v in report["nodes"].values()) and all(
        not (v["missing_in_neo4j"] or v["missing_in_mysql"] or v["duplicates"] or v["property_drift"])
        for v in report["relationships"].values())
    return report


def summarize(report: Dict[str, Any]) -> Dict[str, Any]:
    s = {"in_sync": report["in_sync"], "invalid": len(report["invalid"])}
    for section in ("nodes", "relationships"):
        for name, v in report[section].items():
            counts = {k: len(v[k]) for k in ("missing_in_neo4j", "missing_in_mysql", "duplicates", "property_drift")
                      if k in v and v[k]}
            if counts:
                s[name] = counts
    return s


# ---------------------------------------------------------------------- apply
def apply(db: Session, driver) -> Dict[str, Any]:
    """Makes Neo4j match MySQL for the managed labels / relationship types."""
    mn, mr = mysql_nodes(db), mysql_rels(db)
    for label, key in NODE_KEYS.items():
        _write(driver, f"CREATE CONSTRAINT {label.lower()}_id IF NOT EXISTS FOR (n:`{label}`) REQUIRE n.`{key}` IS UNIQUE")
        rows = [{"id": i, "props": p} for i, p in mn[label].items()]
        _write(driver, f"UNWIND $rows AS row MERGE (n:`{label}` {{`{key}`: row.id}}) SET n += row.props", rows=rows)
        _write(driver, f"MATCH (n:`{label}`) WHERE NOT n.`{key}` IN $ids DETACH DELETE n", ids=list(mn[label]))

    for legacy in LEGACY_REL_TYPES:
        _write(driver, f"MATCH ()-[r:`{legacy}`]->() DELETE r")

    graph = graph_rels(driver)
    for name, (rtype, a, b, keyprops) in REL_SPECS.items():
        ka, kb = NODE_KEYS[a], NODE_KEYS[b]
        rows = [{"a": k[0], "b": k[1], "key": dict(zip(keyprops, k[2:])), "props": p} for k, p in mr[name].items()]
        keymap = "{" + ", ".join(f"`{kp}`: row.key.`{kp}`" for kp in keyprops) + "}" if keyprops else ""
        _write(driver, f"UNWIND $rows AS row MATCH (x:`{a}` {{`{ka}`: row.a}}), (y:`{b}` {{`{kb}`: row.b}}) "
                       f"MERGE (x)-[r:`{rtype}` {keymap}]->(y) SET r += row.props", rows=rows)
        # remove edges MySQL does not have, and duplicate copies of the same edge
        keep, drop = set(), []
        for e in graph[name]:
            if e["key"] not in mr[name] or e["key"] in keep:
                drop.append(e["eid"])
            else:
                keep.add(e["key"])
        if drop:
            _write(driver, "MATCH ()-[r]->() WHERE elementId(r) IN $eids DELETE r", eids=drop)
    # Wrongly-typed endpoints for managed edge types
    for inv in invalid_relationships(driver):
        if not inv.get("legacy"):
            allowed = [(x, y) for (t, x, y, _) in REL_SPECS.values() if t == inv["type"]]
            cond = " OR ".join(f"(x:`{x}` AND y:`{y}`)" for x, y in allowed)
            _write(driver, f"MATCH (x)-[r:`{inv['type']}`]->(y) WHERE NOT ({cond}) DELETE r")
    return plan(db, driver)


def run_sync(apply_changes: bool = False) -> Dict[str, Any]:
    from backend.database.connection import SessionLocal, get_neo4j_driver
    driver = get_neo4j_driver()
    with SessionLocal() as db:
        run = GraphSyncRun(mode="APPLY" if apply_changes else "DRY_RUN", status="RUNNING", started_at=utc_now())
        db.add(run)
        db.commit()
        try:
            if driver is None:
                raise ConnectionError("Neo4j unreachable")
            before = plan(db, driver)
            after = apply(db, driver) if apply_changes and not before["in_sync"] else before
            run.status = "IN_SYNC" if after["in_sync"] else ("SUCCESS" if apply_changes else "DRIFT")
            run.summary = {"before": summarize(before), "after": summarize(after)}
            result = {"mode": run.mode, "status": run.status, "before": before, "after": after}
        except Exception as e:
            run.status, run.error = "FAILED", f"{type(e).__name__}: {e}"[:250]
            result = {"mode": run.mode, "status": "FAILED", "error": run.error}
            logger.error(f"Graph sync failed: {run.error}")
        run.finished_at = utc_now()
        db.commit()
        result["run_id"] = run.run_id
        return result


def last_sync_status(db: Session) -> Dict[str, Any]:
    run = db.query(GraphSyncRun).order_by(GraphSyncRun.run_id.desc()).first()
    if run is None:
        return {"status": "NEVER_RUN"}
    return {"run_id": run.run_id, "mode": run.mode, "status": run.status,
            "started_at": run.started_at.isoformat() if run.started_at else None,
            "finished_at": run.finished_at.isoformat() if run.finished_at else None,
            "summary": run.summary, "error": run.error}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Synchronise Neo4j with MySQL (system of record).")
    ap.add_argument("--apply", action="store_true", help="apply the changes (default: dry run)")
    args = ap.parse_args(argv)
    res = run_sync(apply_changes=args.apply)
    print(f"Graph sync [{res['mode']}] run {res.get('run_id')}: {res['status']}")
    if res["status"] == "FAILED":
        print(res["error"])
        return 2
    print("Before:", json.dumps(summarize(res["before"]), indent=2))
    if args.apply:
        print("After: ", json.dumps(summarize(res["after"]), indent=2))
    return 0 if res["after"]["in_sync"] else 1


if __name__ == "__main__":
    sys.exit(main())
