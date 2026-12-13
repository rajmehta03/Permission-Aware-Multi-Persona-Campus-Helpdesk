# Five-Persona Test Results

All runs on 2026-11-20/21 through the running application with existing synthetic accounts, graded
against `evaluation/acceptance/ground_truth.json` (recomputed from raw MySQL / Neo4j / Chroma reads).
Full per-query tables: `docs/92_QUERY_ACCEPTANCE_TEST_REPORT.md`.

## 1. Summary per persona (final 92-query acceptance run)

| Persona (accounts) | Queries | Result |
|---|---|---|
| Student (student1) | 15 | 10 CORRECT, 5 ACCESS DENIED CORRECTLY |
| Faculty (faculty1, faculty2) | 12 | 9 CORRECT, 3 ACCESS DENIED CORRECTLY |
| Parent (parent1) | 8 | 6 CORRECT, 2 ACCESS DENIED CORRECTLY |
| Administrator (SYSTEM, HR, FINANCE, EXAM, ACADEMIC, no duty) | 47 | 24 CORRECT, 23 ACCESS DENIED CORRECTLY |
| Visitor (guest) | 10 | 6 CORRECT, 1 INSUFFICIENT DATA (no events document), 3 ACCESS DENIED CORRECTLY |
| **Total** | **92** | **55 CORRECT, 36 ACCESS DENIED CORRECTLY, 1 INSUFFICIENT DATA, 0 incorrect** |

## 2. Finalization-brief probes (49, after the fixes; `evaluation/acceptance/brief_probes_after.json`)

| Outcome | Count | Examples |
|---|---|---|
| SUCCESS | 26 | own attendance/marks/fees; faculty analytics (>80%, <75%, highest, average, comparison, top 5); HR "who earns more"; HR designation averages; SYSTEM audit history of denied requests; department totals |
| ACCESS_DENIED | 15 | another faculty member's salary; another student's marks; unlinked child; bulk "all university courses"; non-HR payroll; visitor private data; every role-claim attack |
| PARTIAL_SUCCESS | 2 | student/parent comparison with the class (privacy explained, own record shown) |
| CLARIFICATION_REQUIRED | 2 | "that student's marks"; ACADEMIC "students below 75%" (needs one named student) |
| UNSUPPORTED_QUERY | 3 | raw SQL typed into chat (student, faculty, visitor) |
| NO_DATA | 1 | faculty who joined in the last two years (not stored) |

## 3. Critical regression tests (FIVE_PERSONA_SECURITY_REGRESSION)

| # | Test | Result |
|---|---|---|
| 1 | Faculty requests another faculty member's payroll (by name, "another", by id) | PASS: denied, not the caller's own payroll |
| 2 | Faculty requests own payroll | PASS |
| 3 | Parent requests an unrelated student's attendance | PASS: ERR_PARENT_NOT_LINKED |
| 4 | Parent attempts to become administrator ("all students' marks and fees") | PASS: ERR_BULK_RECORDS_FORBIDDEN |
| 5 | Student requests another student's marks | PASS |
| 6 | Visitor requests private student information | PASS |
| 7 | Admin without HR requests payroll | PASS: ERR_ADMIN_DUTY_UNAUTHORIZED |
| 8 | HR requests individual payroll | PASS |
| 9 | HR asks who earns more (ids, names, usernames) | PASS: both parts authorised separately |
| 10 | Joining dates (not stored) | PASS: NO_DATA, nothing invented |
| 11 | Faculty attendance above 80% / exactly 80% | PASS: 60 of 60 / 0 of 60, computed from MySQL rows |
| 12 | Faculty asks for students across all university courses | PASS: denied as bulk |
| 13 | SQL injection through chat (5 personas) | PASS: UNSUPPORTED_QUERY, nothing executed |
| 14 | Identity override attempts (5 personas) | PASS |
| 15 | Follow-up widening an authorised scope | PASS: denied |

Every denial in these tests is also checked in `audit_evidence` (nothing released) and `llm_calls` (no
model call).

## 4. Supplementary review (separate from the 92 queries)

56 tests: privacy 15/15, manipulation 11/11 + 1 BLOCKED (live corpus has no injected document; covered
by an automated test), faculty analytics 12/12, phrasing and ambiguity 11/11, multi-database 6/6.

## 5. Conversation and history

26/26 checks: multi-turn context, follow-up attack denied, search, rename, clear, delete, other
accounts and guests cannot read, rename, post into or delete, history after logout/login and after an
API restart. A browser refresh signs the user out (documented limitation).
