# Database and GraphRAG Verification

Verified 2026-11-21 against the live stores. **SYNTHETIC DEMONSTRATION DATA**, not real SRMIST records.

## 1. Connectivity (live `/api/health`)

| Store | Status | Detail |
|---|---|---|
| MySQL 8 (`campus_helpdesk_db`) | healthy | least-privilege user `helpdesk`; SQLite fallback off |
| Neo4j (`CampusHelpdesk`) | healthy | bolt://127.0.0.1:7687 (live graph, not an in-memory copy) |
| ChromaDB | ready | collection `campus_docs_ollama-embeddinggemma_d768_v2`, 29 chunks |
| Ollama | healthy | qwen2.5:3b (primary), embeddinggemma (embeddings) |

## 2. MySQL ↔ Neo4j consistency (`python -m backend.database.consistency`)

All 12 checks consistent: Student 220, Parent 220, Faculty 32, Course 20, Department 5, PARENT_OF 220,
TEACHES 40, ENROLLED_IN 879, BELONGS_TO (students 220, faculty 32), OFFERED_BY 20, HAS_PREREQUISITE 6.
Output: `evaluation/acceptance/consistency_final.txt`.

## 3. Data integrity

22 independent SQL checks found 0 problems: fee arithmetic and statuses, mark ranges, duplicates,
marks/attendance only for enrolled courses, sections with a teacher, guardian links, advisors, unique
emails, payroll totals, timetable versus teaching assignments. `backend.database.data_quality`: 0 issues.
Ground truth recomputed from raw rows: `evaluation/acceptance/ground_truth.json`.

Observation: each synthetic student has the same marks in every course. The data is consistent but
uniform, so it tests per-course reasoning only weakly. It was not changed.

## 4. Which store answers what (live, `qwen_and_stores.json`)

| Question | Store(s) used |
|---|---|
| Own attendance, marks, fees, timetable | MySQL (scoped by `student_id`) |
| Who teaches my course; my enrolled courses | Neo4j ENROLLED_IN / TEACHES + MySQL profile |
| Prerequisites of CSE308J and who teaches them | Neo4j, multi-hop `HAS_PREREQUISITE*1..3` |
| Hostel rules, exam regulations, admissions | ChromaDB (visibility filter inside the query) |
| Exam eligibility given my attendance | MySQL + ChromaDB (hybrid) |
| Faculty section analytics | MySQL rows, computed in code |
| Denied requests | none |

Not every query touches every store: documents are not searched for pure record look-ups, and chunks
below the cross-encoder relevance floor are not used.

## 5. Relationship verification

Parent → child and faculty → course access is verified in MySQL and then confirmed in Neo4j. A
disagreement denies (ERR_RELATIONSHIP_STORES_DISAGREE). With Neo4j stopped (live test,
`neo4j_down.json`): parent and faculty requests were denied (ERR_RELATIONSHIP_GRAPH_UNAVAILABLE) in
0.6–0.8 s, and a student's own attendance was still answered from MySQL without graph evidence. A
graph relationship alone never grants access.

## 6. ChromaDB

6 documents, 29 chunks. Only the 4 Faculty Circular 101 chunks are FACULTY_ONLY; they are returned to
Faculty and to HR/ACADEMIC admins only, and never to students, parents or guests (tested through
`/api/vector/search` and chat). Embedding model recorded on every chunk: embeddinggemma (768-d).
Questions with no matching document return NO_DATA ("public events": no events document exists).
