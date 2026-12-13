"""
Relational data-quality checks (inside MySQL, before anything is synced to Neo4j).

Checks
  timetable_teacher_mismatch   timetable slot taught by someone other than the teaching assignment
  section_without_timetable    a taught (course, section) with no timetable slot
  enrollment_without_teacher   a student enrolled in a section nobody teaches
  orphan_guardian_links        guardian link to a missing parent/student
  prerequisite_cycles          a course that (transitively) requires itself

    .venv\\Scripts\\python.exe -m backend.database.data_quality          # report
    .venv\\Scripts\\python.exe -m backend.database.data_quality --fix    # repair timetables

`--fix` only repairs timetables from teaching_assignments (the authoritative table for
who teaches what): it re-points mismatched slots and adds missing section slots.
"""
import argparse
import json
import sys
from datetime import time
from typing import Any, Dict, List

from sqlalchemy.orm import Session

from backend.database.models import (
    CoursePrerequisite, Enrollment, GuardianLink, Parent, Student, TeachingAssignment, Timetable,
)


def check(db: Session) -> Dict[str, List[Any]]:
    teach = {(t.course_id, t.section): t.faculty_id for t in db.query(TeachingAssignment).all()}
    slots = db.query(Timetable).all()
    slot_keys = {(s.course_id, s.section) for s in slots}
    out: Dict[str, List[Any]] = {
        "timetable_teacher_mismatch": [
            {"course_id": s.course_id, "section": s.section, "timetable_faculty": s.faculty_id,
             "assigned_faculty": teach.get((s.course_id, s.section))}
            for s in slots if teach.get((s.course_id, s.section)) != s.faculty_id],
        "section_without_timetable": sorted([list(k) for k in teach if k not in slot_keys]),
        "enrollment_without_teacher": sorted({(e.course_id, e.section) for e in db.query(Enrollment).all()
                                              if (e.course_id, e.section) not in teach}),
    }
    students = {r[0] for r in db.query(Student.student_id).all()}
    parents = {r[0] for r in db.query(Parent.parent_id).all()}
    out["orphan_guardian_links"] = [[g.parent_id, g.student_id] for g in db.query(GuardianLink).all()
                                    if g.parent_id not in parents or g.student_id not in students]
    graph: Dict[str, List[str]] = {}
    for p in db.query(CoursePrerequisite).all():
        graph.setdefault(p.course_id, []).append(p.prerequisite_course_id)
    cycles = []
    for start in graph:
        stack, seen = list(graph[start]), set()
        while stack:
            n = stack.pop()
            if n == start:
                cycles.append(start)
                break
            if n not in seen:
                seen.add(n)
                stack.extend(graph.get(n, []))
    out["prerequisite_cycles"] = sorted(cycles)
    return out


def fix_timetables(db: Session) -> Dict[str, int]:
    teach = {(t.course_id, t.section): t.faculty_id for t in db.query(TeachingAssignment).all()}
    repointed = added = 0
    by_course: Dict[str, Timetable] = {}
    for s in db.query(Timetable).all():
        by_course.setdefault(s.course_id, s)
        want = teach.get((s.course_id, s.section))
        if want and s.faculty_id != want:
            s.faculty_id = want
            repointed += 1
    existing = {(s.course_id, s.section) for s in db.query(Timetable).all()}
    for (cid, sec), fid in sorted(teach.items()):
        if (cid, sec) in existing:
            continue
        ref = by_course.get(cid)
        start, end = (ref.period_start, ref.period_end) if ref else (time(14, 25), time(15, 15))
        db.add(Timetable(course_id=cid, section=sec, faculty_id=fid,
                         day_of_week="FRIDAY" if not ref or ref.day_of_week != "FRIDAY" else "THURSDAY",
                         period_start=start, period_end=end,
                         classroom=(ref.classroom + "B") if ref else "TBA"))
        added += 1
    db.commit()
    return {"repointed": repointed, "added": added}


def main(argv=None) -> int:
    from backend.database.connection import SessionLocal
    ap = argparse.ArgumentParser()
    ap.add_argument("--fix", action="store_true")
    args = ap.parse_args(argv)
    with SessionLocal() as db:
        if args.fix:
            print("Fixed:", fix_timetables(db))
        report = check(db)
    print(json.dumps({k: (len(v), v[:5]) for k, v in report.items()}, indent=2, default=str))
    return 0 if not any(report.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
