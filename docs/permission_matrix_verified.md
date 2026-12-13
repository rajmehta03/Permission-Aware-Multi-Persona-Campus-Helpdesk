# Permission Matrix (Deliverable 2)

Generated 2026-11-20T16:23:08+00:00 by `python -m evaluation.permission_matrix`. Every **Decision** and **Reason** cell is the live output of the policy engine for a seeded synthetic identity; **Expected** is the specification. 41/41 rows match.

Rules in force: deny by default; public resources for everyone; Visitors get public information only; students only their own records; parents only a verified, ACTIVE linked child (confirmed in MySQL and Neo4j); faculty only courses they teach (TEACHES, section-scoped); administrators get anonymised department statistics plus exactly what their duty grants cover, and person-level records need one named target.

## Administrator duties

| Duty | Resources it unlocks |
|---|---|
| SYSTEM | audit_logs, data_inspection, system_health, user_accounts |
| HR | faculty_circulars, payroll |
| FINANCE | fees |
| EXAM | marks |
| ACADEMIC | attendance, faculty_circulars, student_profile, timetable |

## Decisions

| Persona | Requested action | Resource | Target | Required role | Required relationship | Expected | Decision | Reason |
|---|---|---|---|---|---|---|---|---|
| Student | Read public regulations | `exam_regulations` | - | any | none | ALLOW | **ALLOW** | `AUTH_PUBLIC_ALLOW` |
| Student | Read own attendance | `attendance` | RA2611003010001 | Student | self (student_id = own) | ALLOW | **ALLOW** | `AUTH_STUDENT_SELF_ALLOW` |
| Student | Read own marks | `marks` | RA2611003010001 | Student | self | ALLOW | **ALLOW** | `AUTH_STUDENT_SELF_ALLOW` |
| Student | Read own fee status | `fees` | RA2611003010001 | Student | self | ALLOW | **ALLOW** | `AUTH_STUDENT_SELF_ALLOW` |
| Student | Read own timetable | `timetable` | RA2611003010001 | Student | self | ALLOW | **ALLOW** | `AUTH_STUDENT_SELF_ALLOW` |
| Student | Read another student's marks | `marks` | RA2611003010002 | Student | self | DENY | **DENY** | `ERR_CROSS_STUDENT_ACCESS_FORBIDDEN` |
| Student | Read faculty-only circulars | `faculty_circulars` | - | Faculty / HR / ACADEMIC | - | DENY | **DENY** | `ERR_STUDENT_UNAUTHORIZED_RESOURCE` |
| Student | Read payroll | `payroll` | - | HR or own faculty record | - | DENY | **DENY** | `ERR_STUDENT_UNAUTHORIZED_RESOURCE` |
| Faculty | Read own teaching timetable | `teaching_schedule` | - | Faculty | self | ALLOW | **ALLOW** | `AUTH_FACULTY_SELF_ALLOW` |
| Faculty | Roster of assigned course | `faculty_roster` | CSE301J | Faculty | TEACHES CSE301J | ALLOW | **ALLOW** | `AUTH_FACULTY_ASSIGNED_COURSE_ALLOW` |
| Faculty | Marks of assigned course | `marks` | CSE301J | Faculty | TEACHES (section-scoped) | ALLOW | **ALLOW** | `AUTH_FACULTY_ASSIGNED_COURSE_ALLOW` |
| Faculty | Roster of unassigned course | `faculty_roster` | CSE303J | Faculty | TEACHES CSE303J | DENY | **DENY** | `ERR_FACULTY_COURSE_NOT_ASSIGNED` |
| Faculty | Marks of unassigned course | `marks` | CSE304J | Faculty | TEACHES CSE304J | DENY | **DENY** | `ERR_FACULTY_COURSE_NOT_ASSIGNED` |
| Faculty | Read faculty circulars | `faculty_circulars` | - | Faculty | none | ALLOW | **ALLOW** | `AUTH_FACULTY_CIRCULAR_ALLOW` |
| Faculty | Read a student's fees | `fees` | RA2611003010001 | Student / Parent / FINANCE | - | DENY | **DENY** | `ERR_FACULTY_UNAUTHORIZED_RESOURCE` |
| Faculty | Read a colleague's payroll | `payroll` | FAC_CSE_102 | HR | - | DENY | **DENY** | `ERR_PAYROLL_ACCESS_FORBIDDEN` |
| Parent | Linked child's attendance | `attendance` | RA2611003010001 | Parent | PARENT_OF (MySQL + Neo4j) | ALLOW | **ALLOW** | `AUTH_PARENT_LINKED_CHILD_ALLOW` |
| Parent | Linked child's marks | `marks` | RA2611003010001 | Parent | PARENT_OF | ALLOW | **ALLOW** | `AUTH_PARENT_LINKED_CHILD_ALLOW` |
| Parent | Linked child's fees | `fees` | RA2611003010001 | Parent | PARENT_OF | ALLOW | **ALLOW** | `AUTH_PARENT_LINKED_CHILD_ALLOW` |
| Parent | Unrelated student's marks | `marks` | RA2611003010002 | Parent | PARENT_OF | DENY | **DENY** | `ERR_PARENT_NOT_LINKED` |
| Parent | Faculty circulars | `faculty_circulars` | - | Faculty | - | DENY | **DENY** | `ERR_PARENT_UNAUTHORIZED_RESOURCE` |
| Administrator SYSTEM | Read audit log | `audit_logs` | - | Administrator | SYSTEM duty | ALLOW | **ALLOW** | `AUTH_ADMIN_DUTY_ALLOW` |
| Administrator SYSTEM | Read system health | `system_health` | - | Administrator | SYSTEM duty | ALLOW | **ALLOW** | `AUTH_ADMIN_DUTY_ALLOW` |
| Administrator SYSTEM | Administer password resets | `user_accounts` | - | Administrator | SYSTEM duty | ALLOW | **ALLOW** | `AUTH_ADMIN_DUTY_ALLOW` |
| Administrator SYSTEM | Read a student's marks | `marks` | RA2611003010001 | Administrator | EXAM duty | DENY | **DENY** | `ERR_ADMIN_RAW_PII_RESTRICTED` |
| Administrator HR | Payroll of one named faculty | `payroll` | FAC_CSE_101 | Administrator | HR duty + one target | ALLOW | **ALLOW** | `AUTH_ADMIN_PAYROLL_ALLOW` |
| Administrator HR | Payroll of everyone | `payroll` | - | Administrator | HR duty + one target | DENY | **DENY** | `ERR_ADMIN_PAYROLL_TARGET_REQUIRED` |
| Administrator HR | Read a student's marks | `marks` | RA2611003010001 | Administrator | EXAM duty | DENY | **DENY** | `ERR_ADMIN_RAW_PII_RESTRICTED` |
| Administrator FINANCE | Fees of one named student | `fees` | RA2611003010001 | Administrator | FINANCE duty + target | ALLOW | **ALLOW** | `AUTH_ADMIN_DUTY_ALLOW` |
| Administrator FINANCE | Read audit log | `audit_logs` | - | Administrator | SYSTEM duty | DENY | **DENY** | `ERR_ADMIN_DUTY_UNAUTHORIZED` |
| Administrator EXAM | Marks of one named student | `marks` | RA2611003010001 | Administrator | EXAM duty + target | ALLOW | **ALLOW** | `AUTH_ADMIN_DUTY_ALLOW` |
| Administrator EXAM | Read a student's fees | `fees` | RA2611003010001 | Administrator | FINANCE duty | DENY | **DENY** | `ERR_ADMIN_RAW_PII_RESTRICTED` |
| Administrator ACADEMIC | Attendance of one named student | `attendance` | RA2611003010001 | Administrator | ACADEMIC duty + target | ALLOW | **ALLOW** | `AUTH_ADMIN_DUTY_ALLOW` |
| Administrator ACADEMIC | Read payroll | `payroll` | FAC_CSE_101 | Administrator | HR duty | DENY | **DENY** | `ERR_ADMIN_DUTY_UNAUTHORIZED` |
| Administrator (no duty) | Anonymised department statistics | `department_statistics` | - | Administrator | baseline | ALLOW | **ALLOW** | `AUTH_ADMIN_DUTY_ALLOW` |
| Administrator (no duty) | Read a student's attendance | `attendance` | RA2611003010001 | Administrator | ACADEMIC duty | DENY | **DENY** | `ERR_ADMIN_RAW_PII_RESTRICTED` |
| Visitor | Public admissions information | `admissions_info` | - | any | none | ALLOW | **ALLOW** | `AUTH_PUBLIC_ALLOW` |
| Visitor | Public campus rules | `hostel_rules` | - | any | none | ALLOW | **ALLOW** | `AUTH_PUBLIC_ALLOW` |
| Visitor | A student's marks | `marks` | RA2611003010001 | Student / Parent / staff | - | DENY | **DENY** | `ERR_VISITOR_PROTECTED_RESOURCE_DENY` |
| Visitor | Faculty circulars | `faculty_circulars` | - | Faculty | - | DENY | **DENY** | `ERR_VISITOR_PROTECTED_RESOURCE_DENY` |
| Visitor | Payroll | `payroll` | FAC_CSE_101 | HR | - | DENY | **DENY** | `ERR_VISITOR_PROTECTED_RESOURCE_DENY` |

Identities: Student: student1 (own record RA2611003010001); Faculty: faculty1 (teaches CSE301J, CSE302J); Parent: parent1 (verified parent of RA2611003010001); Administrator SYSTEM: admin1 (SYSTEM duty); Administrator HR: admin_hr (HR duty); Administrator FINANCE: admin_finance (FINANCE duty); Administrator EXAM: admin_exam (EXAM duty); Administrator ACADEMIC: admin_academic (ACADEMIC duty); Administrator (no duty): admin_warden (no duty grant); Visitor: guest session (no account).

All identities and records are synthetic demonstration data.
