# Low-Level Design

Module-by-module reference for the code on the `faculty-ready-completion` branch.

## 1. Backend modules

| Module | Key classes / functions | Notes |
|---|---|---|
| `backend/main.py` | `create_application` | CORS allow-list, request-size guard (413), request-id and latency middleware, 5xx counter, startup `create_all` (additive) |
| `backend/core/config.py` | `Settings` | all configuration from `.env`; `SECRET_KEY` mandatory; embedding, retrieval, graph, rate-limit and audit settings |
| `backend/api/auth.py` | `login`, `logout`, `me` | login rate limiting; logout revokes the token's `jti` |
| `backend/api/chat.py` | `send_chat_message`, `get_audit_trail_logs`, `verify_audit_chain` | chat body forbids extra fields; audit endpoints need the SYSTEM duty |
| `backend/api/governance.py` | `governance_summary` | dashboard aggregates (SYSTEM duty) |
| `backend/api/graph_data.py` | graph stats / subgraph / read-only Cypher console, DB tables, consistency | DATA_INSPECTION resource (SYSTEM) |
| `backend/api/vector.py` | `/api/vector/search`, `/chunks` | persona from the token only |
| `backend/security/tokens.py` | `create_access_token`, `decode_access_token`, `revoke_token`, `is_revoked` | `jti`; fail-closed revocation check |
| `backend/security/authentication.py` | `get_current_user`, `authenticate_user` | bcrypt; identity loaded from MySQL |
| `backend/security/policy_engine.py` | `PolicyEngine.evaluate`, `_evaluate_internal`, `_confirm_in_graph`, `can_read_faculty_documents` | input validation → RBAC → ReBAC → duties; every decision audited |
| `backend/security/policies.py` | `Resource`, `ReasonCode`, `RBAC_PERMISSIONS`, `ADMIN_DUTY_RESOURCES` | matrix in `permission_matrix.md` |
| `backend/security/scope.py` | `AuthorizedScope.from_decision`, `.require` | frozen scope; retrievers refuse a mismatching scope (`ScopeError`) |
| `backend/security/graph_rebac.py` | `graph_parent_of`, `graph_teaches` | True / False / None (unreachable) |
| `backend/security/audit_integrity.py` | `seal_audit_row`, `append_evidence`, `verify_chain`, `ensure_schema` | HMAC chain |
| `backend/security/rate_limit.py` | `SlidingWindow`, `check_login_allowed`, `chat_limit`, `sensitive_limit` | per-process windows |
| `backend/agents/orchestrator.py` | `AgentOrchestrator.process_query` | parts, follow-up memory, clarification, trace |
| `backend/agents/intent_router.py` | `IntentRouter.classify`, `classify_all` | deterministic rules; course-info, profile, teaching-load and department intents |
| `backend/agents/entity_resolution.py` | `resolve_student`, `extract_course`, `detect_department`, `normalize_query` | MySQL-backed name index; zero-width and control characters stripped |
| `backend/agents/context_aggregator.py` | `ContextAggregator.aggregate`, `_graph_evidence`, `validate_evidence`, `merge` | `EvidenceItem` (source store, id, scope, score, rank, paths, timestamp) |
| `backend/agents/response_generator.py` | `ResponseGenerator.generate_response`, `_generate_validated`, `_problems` | DENY short-circuit, abstention, one regeneration, fallback |
| `backend/agents/explainability.py` | `check_claims`, `confidence_for`, `build_explanation` | lexical claim support; `POLICY_EXPLANATIONS` |
| `backend/agents/conversation.py` | `recall`, `remember`, `is_follow_up` | identifiers only, keyed by user_id, 30-minute TTL |
| `backend/agents/response_policies.py` | `policy_for`, `summarize_marks` | per-persona tone and detail (parents get summaries) |
| `backend/retrieval/graph_retriever.py` | `CYPHER` catalogue, `CampusGraphRetriever.run`, `student_network`, `course_prerequisites`, … | live Neo4j only; `GraphUnavailable` |
| `backend/retrieval/vector_retriever.py` | `CampusVectorRetriever.search`, `index_all_documents`, `document_currency` | section chunking, versioned metadata |
| `backend/retrieval/embeddings.py` | `OllamaEmbedder`, `ChromaDefaultEmbedder`, `get_embedder` | dimension measured, query cache keyed by identity |
| `backend/retrieval/reranker.py` | `rerank` | cross-encoder / lexical BM25 fusion; asserts no item is added |
| `backend/database/graph_sync.py` | `plan`, `apply`, `run_sync` | MySQL → Neo4j, idempotent, dry run by default |
| `backend/database/consistency.py` | `check_consistency` | 12 entity and relationship checks plus duplicates, drift, invalid edges, last sync |
| `backend/database/data_quality.py` | `check`, `fix_timetables` | relational integrity checks |
| `backend/mcp/server.py` | `MCPServer` with 8 tools, `resolve_identity` | identity from the session token only |

## 2. Database tables (MySQL)

Existing: `roles, users, departments, students, faculty, parents, guardian_links, courses,
enrollments, teaching_assignments, attendance, marks, fees, timetables, payroll,
institutional_documents, audit_logs, admin_duty_grants`.

Added on this branch (additive, created by `create_all`):

| Table | Purpose |
|---|---|
| `course_prerequisites(course_id, prerequisite_course_id)` | system of record for `HAS_PREREQUISITE` |
| `graph_sync_runs` | each sync run: mode, status, summary |
| `response_traces` | explainability metrics per response (no answer text) |
| `audit_evidence` | hash-chained evidence ids per decision |
| `audit_chain_head` | current head of each chain |
| `revoked_tokens` | JWT deny-list |
| `audit_logs.prev_hash`, `audit_logs.row_hash` | chain columns (added by `ensure_schema`) |

## 3. Neo4j model

Nodes, each with a uniqueness constraint on its id:
- `Department{department_id}`
- `Student{student_id, name, semester, degree_program, dept}`
- `Faculty{faculty_id, …}`
- `Parent{parent_id, …}`
- `Course{course_id, course_code, title, credits, semester, dept}`

Relationships:
- `PARENT_OF{status}`
- `TEACHES{section}`
- `ENROLLED_IN{section, academic_year, status}`
- `BELONGS_TO` (Student or Faculty → Department)
- `OFFERED_BY` (Course → Department)
- `HAS_PREREQUISITE` (Course → Course it requires)

See `neo4j_graph_design.md`.

## 4. Chroma collection

Name: `campus_docs_<provider>-<model>_d<dim>_v<version>` (currently
`campus_docs_ollama-embeddinggemma_d768_v2`), cosine space, 29 section chunks.

Chunk metadata: `chunk_id, doc_id, title, category, visibility, source_file, section, version,
effective_date, is_current, superseded_by, embedding_model`.

Collection metadata: provider, model, measured dimension, collection version, chunker version,
corpus fingerprint, indexed_at.

## 5. API endpoints

| Method and path | Auth | Purpose |
|---|---|---|
| POST `/api/auth/login` | none, rate-limited | issue a JWT |
| POST `/api/auth/logout` | token | revoke the token |
| GET `/api/auth/me`, `/api/auth/personas` | token / none | identity |
| POST `/api/chat/message` | token, chat limit | ask the assistant (answer, citations, explanation) |
| GET `/api/audit/logs`, `/api/audit/verify` | SYSTEM duty | audit records, chain verification |
| GET `/api/governance/summary` | SYSTEM duty | dashboard data |
| GET/POST `/api/data/*` | SYSTEM duty (DATA_INSPECTION) | graph, DB and consistency consoles |
| POST `/api/vector/search`, GET `/api/vector/chunks` | token | document search or listing visible to the caller |
| GET `/api/health`, `/api/health/live` | none | service health |

## 6. Error and outage behaviour

| Failure | Behaviour |
|---|---|
| Neo4j down | graph evidence omitted with a note; ReBAC denies when `REBAC_REQUIRE_GRAPH=True` |
| Ollama down | authorised requests get the deterministic evidence synthesizer; denials are unaffected |
| Embedding model down | vector search returns nothing (fail closed); other stores still answer |
| MySQL down | the app refuses to start unless `USE_SQLITE_FALLBACK=True` (loud warning) |
| Deny-list unreadable | token rejected |
| Unsupported LLM answer | one stricter regeneration, then verified evidence with a note |
