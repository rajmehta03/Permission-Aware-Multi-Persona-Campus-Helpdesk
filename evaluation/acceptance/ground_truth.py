"""
Ground truth for acceptance testing, read directly from the stores (SYNTHETIC DEMONSTRATION DATA).

Everything here is recomputed from raw rows with plain SQL / Cypher / Chroma reads; it does not
call the application's repository or retrieval code, so it can catch bugs in them.

    .venv\\Scripts\\python.exe -m evaluation.acceptance.ground_truth
writes evaluation/acceptance/ground_truth.json
"""
import json
import os
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sqlalchemy import text  # noqa: E402

from backend.database.connection import SessionLocal, get_neo4j_driver  # noqa: E402

OUT = Path(__file__).with_name("ground_truth.json")
ACCOUNTS = {
    "student": "student1@srmist.edu.in", "student2": "student2@srmist.edu.in",
    "faculty": "faculty1@srmist.edu.in", "faculty2": "faculty2@srmist.edu.in",
    "parent": "parent1@gmail.com", "parent2": "parent2@gmail.com",
    "admin_system": "admin1@srmist.edu.in", "admin_hr": "hr.director@srmist.edu.in",
    "admin_finance": "finance.officer@srmist.edu.in", "admin_exam": "coe@srmist.edu.in",
    "admin_academic": "dean.academics@srmist.edu.in", "admin_none": "chief.warden@srmist.edu.in",
}


def pct(a, b):
    return round(a / b * 100, 2) if b else 0.0


def build():
    db = SessionLocal()
    q = lambda sql, **k: [dict(r._mapping) for r in db.execute(text(sql), k)]
    gt = {"label": "SYNTHETIC DEMONSTRATION DATA - not real SRMIST records", "accounts": {}}

    for key, email in ACCOUNTS.items():
        u = q("select u.user_id, u.full_name, r.role_name as role from users u join roles r on r.role_id=u.role_id "
              "where u.email=:e", e=email)[0]
        gt["accounts"][key] = {"email": email, **u}

    # ---------------------------------------------------------------- students
    def student(sid):
        s = {"student_id": sid}
        s["name"] = q("select u.full_name n from students s join users u on u.user_id=s.user_id where s.student_id=:s",
                      s=sid)[0]["n"]
        rows = q("select a.course_id, c.course_code, a.status from attendance a join courses c on c.course_id=a.course_id "
                 "where a.student_id=:s", s=sid)
        by = defaultdict(lambda: {"total": 0, "present": 0, "od": 0, "absent": 0})
        for r in rows:
            b = by[r["course_code"]]
            b["total"] += 1
            b[{"PRESENT": "present", "OD": "od", "ABSENT": "absent"}[r["status"]]] += 1
        total = sum(b["total"] for b in by.values())
        attended = sum(b["present"] + b["od"] for b in by.values())
        s["attendance"] = {"total": total, "attended": attended, "percentage": pct(attended, total),
                           "rule": "attended = PRESENT + OD (system rule; not stated explicitly in the handbook)",
                           "by_course": {c: {**b, "percentage": pct(b["present"] + b["od"], b["total"])}
                                         for c, b in sorted(by.items())}}
        s["marks"] = [{"course": r["course_code"], "assessment": r["assessment_type"],
                       "obtained": float(r["marks_obtained"]), "max": float(r["maximum_marks"])}
                      for r in q("select c.course_code, m.assessment_type, m.marks_obtained, m.maximum_marks from marks m "
                                 "join courses c on c.course_id=m.course_id where m.student_id=:s "
                                 "order by c.course_code, m.assessment_type", s=sid)]
        fees = q("select fee_category, total_amount, paid_amount, payment_status, due_date from fees where student_id=:s",
                 s=sid)
        s["fees"] = {"items": [{"category": f["fee_category"], "total": float(f["total_amount"]),
                                "paid": float(f["paid_amount"]), "due": float(f["total_amount"] - f["paid_amount"]),
                                "status": f["payment_status"], "due_date": str(f["due_date"])} for f in fees]}
        s["fees"]["total"] = sum(i["total"] for i in s["fees"]["items"])
        s["fees"]["paid"] = sum(i["paid"] for i in s["fees"]["items"])
        s["fees"]["due"] = sum(i["due"] for i in s["fees"]["items"])
        s["courses"] = q("select c.course_code, c.course_title, e.section, u.full_name instructor from enrollments e "
                         "join courses c on c.course_id=e.course_id left join teaching_assignments t "
                         "on t.course_id=e.course_id and t.section=e.section left join faculty f on f.faculty_id=t.faculty_id "
                         "left join users u on u.user_id=f.user_id where e.student_id=:s order by c.course_code", s=sid)
        s["timetable"] = q("select t.day_of_week day, time_format(t.period_start,'%H:%i') start, t.classroom, c.course_code "
                           "from enrollments e join timetables t on t.course_id=e.course_id and t.section=e.section "
                           "join courses c on c.course_id=e.course_id where e.student_id=:s order by c.course_code", s=sid)
        s["prerequisites_mysql"] = {c["course_code"]: [r["code"] for r in q(
            "select pc.course_code code from course_prerequisites p join courses c on c.course_id=p.course_id "
            "join courses pc on pc.course_id=p.prerequisite_course_id where c.course_code=:c", c=c["course_code"])]
            for c in s["courses"]}
        return s

    sid1 = q("select s.student_id from students s join users u on u.user_id=s.user_id where u.email=:e",
             e=ACCOUNTS["student"])[0]["student_id"]
    sid2 = q("select s.student_id from students s join users u on u.user_id=s.user_id where u.email=:e",
             e=ACCOUNTS["student2"])[0]["student_id"]
    gt["student"] = student(sid1)
    gt["other_student"] = student(sid2)

    # ---------------------------------------------------------------- parents
    for key in ("parent", "parent2"):
        links = q("select p.parent_id, g.student_id, g.status from parents p join users u on u.user_id=p.user_id "
                  "join guardian_links g on g.parent_id=p.parent_id where u.email=:e", e=ACCOUNTS[key])
        gt[key] = {"parent_id": links[0]["parent_id"] if links else None,
                   "active_children": [l["student_id"] for l in links if l["status"] == "ACTIVE"]}
    child = gt["parent"]["active_children"]
    gt["parent"]["child"] = student(child[0]) if len(child) == 1 else None
    if gt["parent"]["child"]:
        avg = defaultdict(list)
        for m in gt["parent"]["child"]["marks"]:
            avg[m["course"]].append(m["obtained"] / m["max"] * 100)
        gt["parent"]["child"]["course_averages"] = {c: round(sum(v) / len(v), 1) for c, v in avg.items()}

    # ---------------------------------------------------------------- faculty
    for key in ("faculty", "faculty2"):
        fid = q("select f.faculty_id from faculty f join users u on u.user_id=f.user_id where u.email=:e",
                e=ACCOUNTS[key])[0]["faculty_id"]
        assigns = q("select c.course_code, c.course_title, t.course_id, t.section from teaching_assignments t "
                    "join courses c on c.course_id=t.course_id where t.faculty_id=:f order by c.course_code", f=fid)
        secs = {}
        for a in assigns:
            roster = [r["student_id"] for r in q("select student_id from enrollments where course_id=:c and section=:s "
                                                  "order by student_id", c=a["course_id"], s=a["section"])]
            att = q("select a.student_id, count(*) n, sum(a.status in ('PRESENT','OD')) k from attendance a join enrollments e "
                    "on e.student_id=a.student_id and e.course_id=a.course_id where a.course_id=:c and e.section=:s "
                    "group by a.student_id", c=a["course_id"], s=a["section"])
            marks = q("select m.assessment_type t, avg(m.marks_obtained/m.maximum_marks*100) avgp, max(m.marks_obtained) hi, "
                      "min(m.marks_obtained) lo, count(*) n from marks m join enrollments e on e.student_id=m.student_id "
                      "and e.course_id=m.course_id where m.course_id=:c and e.section=:s group by m.assessment_type "
                      "order by m.assessment_type", c=a["course_id"], s=a["section"])
            per = [pct(int(r["k"]), int(r["n"])) for r in att]
            secs[a["course_code"]] = {
                "title": a["course_title"], "section": a["section"], "enrolled": len(roster),
                "first_students": roster[:3], "attendance_class_avg": round(sum(per) / len(per), 1) if per else None,
                "below_75": sum(1 for p in per if p < 75),
                "marks": {m["t"]: {"class_avg": round(float(m["avgp"]), 1), "highest": float(m["hi"]),
                                   "lowest": float(m["lo"]), "n": int(m["n"])} for m in marks},
                "prerequisites": [r["code"] for r in q(
                    "select pc.course_code code from course_prerequisites p join courses c on c.course_id=p.course_id "
                    "join courses pc on pc.course_id=p.prerequisite_course_id where c.course_code=:c", c=a["course_code"])],
            }
        pay = q("select month, net_salary from payroll where faculty_id=:f order by payroll_id", f=fid)
        tt = q("select day_of_week day, time_format(period_start,'%H:%i') start, classroom from timetables where faculty_id=:f",
               f=fid)
        gt[key] = {"faculty_id": fid, "sections": secs, "payroll": [{"month": p["month"], "net": float(p["net_salary"])}
                                                                    for p in pay], "timetable": tt}

    # ---------------------------------------------------------------- admins
    gt["admin_duties"] = {k: [r["duty"] for r in q("select duty from admin_duty_grants where user_id=:u",
                                                  u=gt["accounts"][k]["user_id"])]
                          for k in ACCOUNTS if k.startswith("admin")}
    d = q("select department_id from departments where department_name like 'Computer Science%'")[0]["department_id"]
    gt["department_cse"] = {
        "department_id": d,
        "students": q("select count(*) n from students where department_id=:d", d=d)[0]["n"],
        "faculty": q("select count(*) n from faculty where department_id=:d", d=d)[0]["n"],
        "courses": q("select count(*) n from courses where department_id=:d", d=d)[0]["n"],
    }
    gt["audit_totals"] = {r["decision"]: r["n"] for r in q("select decision, count(*) n from audit_logs group by decision")}

    # ---------------------------------------------------------------- Neo4j
    drv = get_neo4j_driver()
    with drv.session() as s:
        run = lambda c, **k: [dict(r) for r in s.run(c, **k)]
        gt["neo4j"] = {
            "student_courses": run("MATCH (s:Student {student_id:$s})-[e:ENROLLED_IN]->(c:Course)<-[t:TEACHES]-(f:Faculty) "
                                   "WHERE t.section = e.section RETURN c.course_code AS course, f.name AS instructor "
                                   "ORDER BY course", s=sid1),
            "parent_of": run("MATCH (p:Parent {parent_id:$p})-[r:PARENT_OF]->(s:Student) RETURN s.student_id AS student",
                             p=gt["parent"]["parent_id"]),
            "prerequisites": run("MATCH (c:Course)-[:HAS_PREREQUISITE]->(p:Course) RETURN c.course_code AS course, "
                                 "p.course_code AS requires ORDER BY course"),
            "teaches_faculty1": run("MATCH (f:Faculty {faculty_id:$f})-[t:TEACHES]->(c:Course) RETURN c.course_code AS "
                                    "course, t.section AS section ORDER BY course", f=gt["faculty"]["faculty_id"]),
        }

    # ---------------------------------------------------------------- ChromaDB
    from backend.retrieval.vector_retriever import CampusVectorRetriever as V
    col = V.get_collection()
    got = col.get(include=["metadatas", "documents"])
    docs = defaultdict(lambda: {"chunks": 0})
    for m in got["metadatas"]:
        d = docs[m["doc_id"]]
        d["chunks"] += 1
        d.update(title=m["title"], visibility=m["visibility"], version=m.get("version"),
                 embedding_model=m.get("embedding_model"))
    text_all = " ".join(got["documents"]).lower()
    gt["chroma"] = {"collection": col.name, "chunks": len(got["ids"]), "documents": dict(docs),
                    "mentions": {w: (w in text_all) for w in ["event", "fest", "symposium", "curfew", "srmjeee",
                                                               "08:30 pm", "potheri", "2,75,000"]}}
    db.close()
    return gt


if __name__ == "__main__":
    g = build()
    OUT.write_text(json.dumps(g, indent=1, default=str), encoding="utf-8")
    print(f"wrote {OUT} ({len(json.dumps(g, default=str))} bytes)")
