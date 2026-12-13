# Hybrid GraphRAG Design

How one question becomes authorised evidence from MySQL, Neo4j and ChromaDB.

## 1. Pipeline

```
question ─► intent + target (deterministic, MySQL-backed name/course resolution)
        ─► PolicyEngine decision per part ── DENY ─► refusal (no retrieval, no LLM)
        └─ ALLOW ─► AuthorizedScope (from the decision's scope predicate)
              ├─ MySQL   : repository call for the scoped subject          [DB_*#id]
              ├─ Neo4j   : catalogue query for the scoped subject / course  [GRAPH_*#id] + paths
              └─ Chroma  : filter(visibility, is_current) → top-8 → re-rank → 3   [DOC#chunk]
        ─► validate_evidence(scope)  ─► formatted context with citation anchors
        ─► qwen2.5:3b answer ─► claim checks ─► (regenerate once | verified fallback)
        ─► explanation + trace + audit
```

## 2. Evidence object (`EvidenceItem`)

| Field | Meaning |
|---|---|
| `source_type` | RELATIONAL_DB, KNOWLEDGE_GRAPH or VECTOR_DOCUMENT |
| `source_store` | mysql, neo4j or chromadb |
| `source_id` | scoped subject id, graph query name, or chunk id |
| `resource_type` | the policy resource this evidence answers |
| `authorized_scope` | `decision_id: scope predicate` that released it |
| `citation_tag` | the id the answer must cite |
| `content`, `title`, `metadata` | the evidence itself and details (row counts, similarity, section, version, graph node ids) |
| `retrieval_score`, `rank` | re-rank score and final rank (documents) |
| `relationship_paths` | Neo4j paths (graph evidence) |
| `retrieved_at` | UTC timestamp |

Unrelated or unauthorised items are never combined. `validate_evidence` drops anything whose
subject differs from the scope, or any document chunk whose visibility the caller is not
entitled to. That should never trigger, so if it does, it is logged as an error.

## 3. Document retrieval

- **Embedding model.** `embeddinggemma` through Ollama `/api/embed`
  (`EMBEDDING_PROVIDER=ollama`, `OLLAMA_EMBEDDING_MODEL`). The dimension is **measured as 768**.
  The same `get_embedder()` object embeds documents at index time and the question at query
  time. `EMBEDDING_PROVIDER=chroma_default` switches to all-MiniLM-L6-v2 (384-d) in a separate
  collection.
- **Collection versioning.** The name encodes provider, model, dimension and
  `VECTOR_COLLECTION_VERSION`. The metadata stores the model, dimension, chunker version and a
  corpus fingerprint. A changed corpus or model triggers a rebuild, so vectors from two models
  never share a collection.
- **Chunking.** One chunk per numbered document section ("1. Minimum Attendance Requirement").
  Sections longer than 900 characters are split on paragraph boundaries. The result is 29 chunks
  from 6 documents. Each chunk keeps its section title.
- **Versions.** Registry entries carry `family`, `version` and `effective_date`. Within a
  family, only the newest is `is_current=True`, and older versions get `superseded_by`. The
  search filter requires `is_current = True`, so an outdated document is never silently
  treated as current.
- **Authorisation first.** `where = {"$and": [visibility filter, {"is_current": True}]}` runs
  inside the Chroma query, so protected chunks are never candidates. There is also a
  defence-in-depth check after the query.
- **Re-ranking.** The top `RETRIEVAL_CANDIDATES_K=8` authorised candidates are re-ranked by
  `cross-encoder/ms-marco-MiniLM-L-6-v2` (sentence-transformers, CPU, loaded once from the
  local cache) and the best `RETRIEVAL_FINAL_K=3` are kept. If the cross-encoder cannot load,
  a BM25 + cosine fusion re-ranker is used and recorded in `rerank_method`. The re-ranker only
  receives the filtered set and asserts that it never adds an item.
- **Fail closed.** If the embedding model is unavailable, document search returns nothing.

## 4. Graph retrieval

See [neo4j_graph_design.md](neo4j_graph_design.md). Graph evidence by request type:

| Request | Graph evidence |
|---|---|
| student / parent / admin record (attendance, marks, timetable, profile) | `student_network` for the scoped student |
| faculty schedule / roster / profile | `faculty_courses` for the faculty member |
| any question naming a course | `course_prerequisites` (multi-hop) + `prerequisite_instructors`; plus `course_context` for course-info and prerequisite questions |
| department statistics | `department_overview` (anonymised counts) |

## 5. Structured retrieval

`CampusRepository` methods each take one authorised id: attendance summary, marks, fees,
timetable (own sections only), profile, faculty timetable, section-scoped course marks,
attendance and roster, department statistics, and payroll (single named faculty).

## 6. Where each source shows up

A typical student question "What are my marks?" releases:
- `[DB_MARKS#RA…]` from MySQL
- `[GRAPH_ACADEMIC_NETWORK#RA…]` from Neo4j, with ENROLLED_IN/TEACHES paths
- up to 3 handbook or exam-regulation chunks from Chroma

The explanation lists all of them with store, id, score and paths.
