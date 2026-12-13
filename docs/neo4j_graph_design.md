# Neo4j Graph Design

Neo4j holds the connected institutional relationships. It is **derived from MySQL** (the
system of record) by `backend/database/graph_sync.py`. Two parts of the system use it:

1. **GraphRAG answer evidence.** Live Cypher in `backend/retrieval/graph_retriever.py`.
2. **ReBAC confirmation.** `backend/security/graph_rebac.py` re-checks PARENT_OF and TEACHES
   edges that MySQL has already verified.

## 1. Schema

| Label | Key (unique constraint) | Properties |
|---|---|---|
| Department | department_id | name, building, head |
| Student | student_id | name, semester, degree_program, dept |
| Faculty | faculty_id | name, designation, cabin, dept |
| Parent | parent_id | name, relation |
| Course | course_id | course_code, title, credits, semester, dept |

| Relationship | From → To | Properties | MySQL source |
|---|---|---|---|
| PARENT_OF | Parent → Student | status | guardian_links |
| TEACHES | Faculty → Course | section | teaching_assignments |
| ENROLLED_IN | Student → Course | section, academic_year, status | enrollments |
| BELONGS_TO | Student → Department, Faculty → Department | | students.department_id, faculty.department_id |
| OFFERED_BY | Course → Department | | courses.department_id |
| HAS_PREREQUISITE | Course → required Course | | course_prerequisites |

The old `PREREQUISITE_FOR` edge type had the confusing direction "course → its prerequisite".
It is replaced by `HAS_PREREQUISITE`, and the sync removes the old edges.

Live counts after sync (2026-11-19): 497 nodes (220 Student, 220 Parent, 32 Faculty, 20
Course, 5 Department) and 1,417 relationships (879 ENROLLED_IN, 220 PARENT_OF, 252
BELONGS_TO, 40 TEACHES, 20 OFFERED_BY, 6 HAS_PREREQUISITE).

## 2. Query catalogue (answer evidence)

All queries are fixed strings with `$parameters`, run in READ transactions, and end in
`LIMIT $limit` (`GRAPH_QUERY_LIMIT`, default 50). The only templated value is the traversal
depth, an integer clamped to 1..`GRAPH_MAX_HOPS` (default 3). User text is never
concatenated into Cypher.

| Name | Pattern | Hops | Scope needed |
|---|---|---|---|
| student_network | `(Student)-[:ENROLLED_IN]->(Course)<-[:TEACHES {same section}]-(Faculty)`, `(Student)-[:BELONGS_TO]->(Department)` | 2 | `AuthorizedScope.student_id` |
| faculty_courses | `(Faculty)-[:TEACHES]->(Course)<-[:ENROLLED_IN {same section}]-(Student)` counts, `(Course)-[:OFFERED_BY]->(Department)` | 2 | `AuthorizedScope.faculty_id` |
| linked_children | `(Parent)-[:PARENT_OF {ACTIVE}]->(Student)` filtered to the scoped child | 1 | scoped student |
| course_prerequisites | `(Course)-[:HAS_PREREQUISITE*1..h]->(Course)` with the chain | ≤3 | public |
| prerequisite_instructors | `(Course)-[:HAS_PREREQUISITE*1..h]->(pre)<-[:TEACHES]-(Faculty)` | ≤4 | public |
| course_context | `(Course)-[:OFFERED_BY]->(Department)<-[:BELONGS_TO]-(Faculty)`, `(Faculty)-[:TEACHES]->(Course)` | 2 | public |
| department_overview | anonymised counts over OFFERED_BY / BELONGS_TO | 1 | department statistics decision |

The order is always policy engine → scope → Neo4j query → evidence validation → aggregation.
For a DENY, no graph query runs (`tests/graphrag/test_live_graphrag.py::test_denied_request_runs_no_graph_query`).

Example (multi-hop, from a live run):
`(Course CSE308J)-[:HAS_PREREQUISITE]->(Course CSE303J)-[:HAS_PREREQUISITE]->(Course CSE302J)`,
then `CSE302J <-[:TEACHES]- FAC_CSE_101, FAC_CSE_105`.

## 3. Failure behaviour

- Neo4j unreachable → `GraphUnavailable` → no graph evidence, and the explanation notes it.
  No MySQL or in-memory substitute is used for answers.
- ReBAC: an edge missing in Neo4j while MySQL allows → DENY (`ERR_RELATIONSHIP_STORES_DISAGREE`).
  Neo4j down with `REBAC_REQUIRE_GRAPH=True` → DENY.

## 4. Synchronisation and consistency

```powershell
.venv\Scripts\python.exe -m backend.database.graph_sync            # dry run: report the plan
.venv\Scripts\python.exe -m backend.database.graph_sync --apply    # make Neo4j match MySQL
.venv\Scripts\python.exe -m backend.database.consistency           # 12 checks + duplicates, drift, invalid edges, last sync
```

- MERGE on node keys with uniqueness constraints, `SET n += props`.
- Relationships are MERGEd per key. Edges MySQL does not have, duplicates, wrongly-typed
  endpoints and legacy edge types are removed.
- Idempotent: a second run reports `IN_SYNC` (tested).
- Every run is recorded in MySQL `graph_sync_runs` (mode, status, before/after summary).
- Labels and relationship types the sync does not manage are never touched.

`knowledge/graph/init_graph.cypher` and `load_to_neo4j.py` are kept for a first, empty-database
load. After that, `graph_sync` is the supported path.
