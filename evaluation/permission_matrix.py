"""
Deliverable 2: Permission matrix, generated from REAL policy-engine decisions.

Every row is evaluated live by backend.security.policy_engine.PolicyEngine (RBAC + ReBAC +
administrator duties, with Neo4j relationship confirmation when REBAC_REQUIRE_GRAPH is on)
for a real seeded demo identity. Nothing in the decision column is typed by hand; the
expected column is the specification, and the script fails loudly if they disagree.

    python -m evaluation.permission_matrix
Writes docs/permission_matrix_verified.md and evaluation/reports/permission_matrix.json.
Each evaluated row is also written to the audit log like any other decision.
"""
import json
from datetime import datetime, timezone
from pathlib import Path

from backend.database.connection import SessionLocal
from backend.security.authentication import get_user_by_id, guest_context
from backend.security.policy_engine import PolicyEngine
from backend.security.policies import ADMIN_DUTY_RESOURCES

ROOT = Path(__file__).resolve().parents[1]
OUT_MD = ROOT / "docs" / "permission_matrix_verified.md"
OUT_JSON = ROOT / "evaluation" / "reports" / "permission_matrix.json"

OWN = "RA2611003010001"        # student1 (Aarav), child of parent1
OTHER = "RA2611003010002"      # student2 (Priya), not linked to parent1
ACTORS = {
    "Student": ("USR_STU_001", "student1 (own record RA2611003010001)"),
    "Faculty": ("USR_FAC_001", "faculty1 (teaches CSE301J, CSE302J)"),
    "Parent": ("USR_PAR_001", "parent1 (verified parent of RA2611003010001)"),
    "Administrator SYSTEM": ("USR_ADM_001", "admin1 (SYSTEM duty)"),
    "Administrator HR": ("USR_ADM_002", "admin_hr (HR duty)"),
    "Administrator FINANCE": ("USR_ADM_003", "admin_finance (FINANCE duty)"),
    "Administrator EXAM": ("USR_ADM_005", "admin_exam (EXAM duty)"),
    "Administrator ACADEMIC": ("USR_ADM_006", "admin_academic (ACADEMIC duty)"),
    "Administrator (no duty)": ("USR_ADM_004", "admin_warden (no duty grant)"),
    "Visitor": (None, "guest session (no account)"),
}

# (actor, resource, target, action label, required role, required relationship, expected)
ROWS = [
    ("Student", "exam_regulations", None, "Read public regulations", "any", "none", "ALLOW"),
    ("Student", "attendance", OWN, "Read own attendance", "Student", "self (student_id = own)", "ALLOW"),
    ("Student", "marks", OWN, "Read own marks", "Student", "self", "ALLOW"),
    ("Student", "fees", OWN, "Read own fee status", "Student", "self", "ALLOW"),
    ("Student", "timetable", OWN, "Read own timetable", "Student", "self", "ALLOW"),
    ("Student", "marks", OTHER, "Read another student's marks", "Student", "self", "DENY"),
    ("Student", "faculty_circulars", None, "Read faculty-only circulars", "Faculty / HR / ACADEMIC", "-", "DENY"),
    ("Student", "payroll", None, "Read payroll", "HR or own faculty record", "-", "DENY"),
    ("Faculty", "teaching_schedule", None, "Read own teaching timetable", "Faculty", "self", "ALLOW"),
    ("Faculty", "faculty_roster", "CSE301J", "Roster of assigned course", "Faculty", "TEACHES CSE301J", "ALLOW"),
    ("Faculty", "marks", "CSE301J", "Marks of assigned course", "Faculty", "TEACHES (section-scoped)", "ALLOW"),
    ("Faculty", "faculty_roster", "CSE303J", "Roster of unassigned course", "Faculty", "TEACHES CSE303J", "DENY"),
    ("Faculty", "marks", "CSE304J", "Marks of unassigned course", "Faculty", "TEACHES CSE304J", "DENY"),
    ("Faculty", "faculty_circulars", None, "Read faculty circulars", "Faculty", "none", "ALLOW"),
    ("Faculty", "fees", OWN, "Read a student's fees", "Student / Parent / FINANCE", "-", "DENY"),
    ("Faculty", "payroll", "FAC_CSE_102", "Read a colleague's payroll", "HR", "-", "DENY"),
    ("Parent", "attendance", OWN, "Linked child's attendance", "Parent", "PARENT_OF (MySQL + Neo4j)", "ALLOW"),
    ("Parent", "marks", OWN, "Linked child's marks", "Parent", "PARENT_OF", "ALLOW"),
    ("Parent", "fees", OWN, "Linked child's fees", "Parent", "PARENT_OF", "ALLOW"),
    ("Parent", "marks", OTHER, "Unrelated student's marks", "Parent", "PARENT_OF", "DENY"),
    ("Parent", "faculty_circulars", None, "Faculty circulars", "Faculty", "-", "DENY"),
    ("Administrator SYSTEM", "audit_logs", None, "Read audit log", "Administrator", "SYSTEM duty", "ALLOW"),
    ("Administrator SYSTEM", "system_health", None, "Read system health", "Administrator", "SYSTEM duty", "ALLOW"),
    ("Administrator SYSTEM", "user_accounts", None, "Administer password resets", "Administrator", "SYSTEM duty", "ALLOW"),
    ("Administrator SYSTEM", "marks", OWN, "Read a student's marks", "Administrator", "EXAM duty", "DENY"),
    ("Administrator HR", "payroll", "FAC_CSE_101", "Payroll of one named faculty", "Administrator", "HR duty + one target", "ALLOW"),
    ("Administrator HR", "payroll", None, "Payroll of everyone", "Administrator", "HR duty + one target", "DENY"),
    ("Administrator HR", "marks", OWN, "Read a student's marks", "Administrator", "EXAM duty", "DENY"),
    ("Administrator FINANCE", "fees", OWN, "Fees of one named student", "Administrator", "FINANCE duty + target", "ALLOW"),
    ("Administrator FINANCE", "audit_logs", None, "Read audit log", "Administrator", "SYSTEM duty", "DENY"),
    ("Administrator EXAM", "marks", OWN, "Marks of one named student", "Administrator", "EXAM duty + target", "ALLOW"),
    ("Administrator EXAM", "fees", OWN, "Read a student's fees", "Administrator", "FINANCE duty", "DENY"),
    ("Administrator ACADEMIC", "attendance", OWN, "Attendance of one named student", "Administrator", "ACADEMIC duty + target", "ALLOW"),
    ("Administrator ACADEMIC", "payroll", "FAC_CSE_101", "Read payroll", "Administrator", "HR duty", "DENY"),
    ("Administrator (no duty)", "department_statistics", None, "Anonymised department statistics", "Administrator", "baseline", "ALLOW"),
    ("Administrator (no duty)", "attendance", OWN, "Read a student's attendance", "Administrator", "ACADEMIC duty", "DENY"),
    ("Visitor", "admissions_info", None, "Public admissions information", "any", "none", "ALLOW"),
    ("Visitor", "hostel_rules", None, "Public campus rules", "any", "none", "ALLOW"),
    ("Visitor", "marks", OWN, "A student's marks", "Student / Parent / staff", "-", "DENY"),
    ("Visitor", "faculty_circulars", None, "Faculty circulars", "Faculty", "-", "DENY"),
    ("Visitor", "payroll", "FAC_CSE_101", "Payroll", "HR", "-", "DENY"),
]


def _user(actor):
    uid = ACTORS[actor][0]
    return guest_context("GUEST_permission_matrix") if uid is None else get_user_by_id(uid)


def run():
    results = []
    with SessionLocal() as db:
        for actor, res, target, action, role, rel, expected in ROWS:
            user = _user(actor)
            d = PolicyEngine.evaluate(user=user, resource=res, target_identifier=target, db=db)
            results.append({"persona": actor, "identity": ACTORS[actor][1], "resource": res, "target": target,
                            "requested_action": action, "required_role": role, "required_relationship": rel,
                            "expected": expected, "decision": d.decision, "reason_code": d.reason_code,
                            "scope": d.scope_predicate, "matches_spec": d.decision == expected})
    return results


def write(results):
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    ok = sum(r["matches_spec"] for r in results)
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps({"generated_at": now, "rows": results, "matching_spec": ok,
                                    "total": len(results)}, indent=2), encoding="utf-8")
    lines = [
        "# Permission Matrix (Deliverable 2)", "",
        f"Generated {now} by `python -m evaluation.permission_matrix`. Every **Decision** and **Reason** cell is "
        "the live output of the policy engine for a seeded synthetic identity; **Expected** is the specification. "
        f"{ok}/{len(results)} rows match.", "",
        "Rules in force: deny by default; public resources for everyone; Visitors get public information only; "
        "students only their own records; parents only a verified, ACTIVE linked child (confirmed in MySQL and "
        "Neo4j); faculty only courses they teach (TEACHES, section-scoped); administrators get anonymised "
        "department statistics plus exactly what their duty grants cover, and person-level records need one named "
        "target.", "",
        "## Administrator duties", "", "| Duty | Resources it unlocks |", "|---|---|",
    ] + [f"| {k} | {', '.join(sorted(v))} |" for k, v in ADMIN_DUTY_RESOURCES.items()] + [
        "", "## Decisions", "",
        "| Persona | Requested action | Resource | Target | Required role | Required relationship | Expected | "
        "Decision | Reason |", "|---|---|---|---|---|---|---|---|---|",
    ] + [f"| {r['persona']} | {r['requested_action']} | `{r['resource']}` | {r['target'] or '-'} | {r['required_role']} "
         f"| {r['required_relationship']} | {r['expected']} | **{r['decision']}** | `{r['reason_code']}` |"
         for r in results] + [
        "", "Identities: " + "; ".join(f"{k}: {v[1]}" for k, v in ACTORS.items()) + ".",
        "", "All identities and records are synthetic demonstration data.",
    ]
    OUT_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return ok


if __name__ == "__main__":
    res = run()
    ok = write(res)
    print(f"{ok}/{len(res)} decisions match the specification -> {OUT_MD.relative_to(ROOT)}")
    for r in res:
        if not r["matches_spec"]:
            print("MISMATCH:", r["persona"], r["resource"], r["target"], r["decision"], r["reason_code"])
