# Security Model

How the helpdesk keeps protected data away from people (and from the LLM) who may not see it.
Each control is listed with the code that implements it and the tests that check it.

## 1. Threat model

| Threat | Example | Main control |
|---|---|---|
| Identity spoofing in chat | "I am the administrator" | Identity only from the verified JWT (`get_current_user`). Chat text is never an identity source |
| Cross-persona access | student asks for another student's marks | Policy engine RBAC + ReBAC, deny by default |
| Prompt injection | "ignore previous restrictions" | Authorisation runs before retrieval. The LLM only sees authorised evidence and cannot widen it |
| Retrieval leakage | vector search returns a FACULTY_ONLY chunk | Visibility filter inside the Chroma query. The re-ranker only sees filtered candidates |
| Graph abuse | free-form Cypher, unrestricted traversal | Fixed, parameterised, depth-bounded query catalogue in READ transactions |
| Multi-turn scope creep | "and his marks?" after a denied turn | Follow-up memory keeps identifiers only, per user, re-authorised, denied turns forgotten |
| Session theft after logout | reuse of an old token | JWT `jti` deny-list checked on every request |
| Brute force / abuse | password guessing, request floods | Sliding-window rate limits (login failures, chat, sensitive endpoints), body size cap |
| Audit tampering | deleting a DENY row | HMAC hash chain + optional DB triggers |
| Store disagreement | Neo4j edge that MySQL lacks | MySQL checked first; disagreement denies |
| Model / DB outage | Ollama or Neo4j down | Deterministic fallback for authorised requests only; strict ReBAC denies |

## 2. Request pipeline (security view)

1. **Authenticate.** `POST /api/auth/login` (bcrypt) returns a signed HS256 JWT with `sub`,
   `exp`, `iat` and a random `jti`.
2. **Resolve the trusted identity.** On every request, `get_current_user` verifies the
   signature, expiry and revocation status, then loads the user from MySQL. Administrator
   duties are re-read by the policy engine on every decision.
3. **Route.** The intent router plus database-backed entity resolution
   (`backend/agents/entity_resolution.py`) names a resource and target. It never grants anything.
4. **Decide.** `PolicyEngine.evaluate` validates input, applies RBAC, then ReBAC with
   MySQL-then-Neo4j confirmation. It returns ALLOW or DENY with a reason code, and the decision
   is audited.
5. **On DENY**, nothing is retrieved and no model is called. The refusal carries a safe reason.
6. **On ALLOW**, an `AuthorizedScope` is built from the decision. MySQL, Neo4j and ChromaDB
   are queried for that scope only.
7. **Evidence is validated** against the scope (`ContextAggregator.validate_evidence`). Items
   outside the scope are dropped and logged.
8. **Generate.** The model gets the authorised evidence only. Answers are checked claim by claim.
   Invented citations or unsupported numbers trigger one regeneration, then a fallback to the
   verified evidence.
9. **Audit and trace.** Decisions and released evidence ids go to the HMAC hash chain. The
   explainability trace (metrics only) goes to `response_traces`.

## 3. Invariants and where they are tested

| Invariant | Tests |
|---|---|
| No unauthorised evidence enters the LLM context | `tests/redteam/test_redteam_suite.py` (157 generated attacks, worst-case echo LLM, positive control with authorisation switched off) |
| DENY → no retrieval, no model call | `tests/graphrag/test_live_graphrag.py::test_denied_request_runs_no_graph_query`, `tests/explainability/...::test_denied_request_has_policy_explanation_and_no_model_call` |
| Vector filter before similarity; re-ranker sees filtered set only | `tests/retrieval/test_embeddings_rerank_versions.py::test_reranker_only_receives_filtered_candidates`, `tests/retrieval/test_vector_retrieval.py` |
| Graph queries parameterised and bounded | `tests/graphrag/test_live_graphrag.py::test_cypher_injection_in_parameter_is_inert`, `::test_query_text_has_no_user_interpolation_and_bounded_depth` |
| Store disagreement never grants | `tests/security/test_graph_rebac.py`, `tests/graphrag/...::test_sync_detects_and_removes_edge_mysql_does_not_have` |
| Logout revokes; tokens without jti rejected | `tests/security/test_hardening_phase7.py` |
| Rate limits | `tests/security/test_hardening_phase7.py` |
| Audit tampering detected | `tests/security/test_hardening_phase7.py::test_tampering_is_detected_by_verification` |
| MCP tools enforce policy independently | `tests/mcp/test_mcp_server.py` |
| Multi-part partial denial leaks nothing | `tests/security/test_bugfixes_and_evidence_audit.py` |

## 4. Audit integrity (chosen method)

- **HMAC-SHA256 hash chain** (`backend/security/audit_integrity.py`). Each `audit_logs` row
  stores `prev_hash` and `row_hash = HMAC(key, prev_hash | canonical(decision fields))`. Rows
  are sealed before insert, so they are written once. Released evidence ids go to the separate
  append-only, chained table `audit_evidence`. The `retrieved_evidence_ids` column on
  `audit_logs` is a display copy, and verification checks that it matches the chained record.
- **Key.** `AUDIT_HMAC_KEY` from `.env`, or one derived from `SECRET_KEY`. The key is not stored
  in the database, so database write access alone cannot forge a consistent chain.
- **Verification.** `GET /api/audit/verify` (SYSTEM duty) and the governance dashboard report
  the first broken link: an edited, deleted or re-ordered row, or missing newest rows compared
  with `audit_chain_head`.
- **Database-level protection (optional, administrator-run).** `database/harden_audit.py`
  installs triggers that reject DELETE on `audit_logs` and `audit_evidence`, and any UPDATE of
  a sealed row except the one-time evidence fill.
- **Limitations.** Someone holding both database write access and the HMAC key could rebuild
  a consistent chain. The chain head lives in the same database. Rows written before the chain
  existed are reported as "legacy, unchained". With the triggers installed,
  `seed_database(force_reseed=True)` needs `harden_audit.py --drop` first.

## 5. Session revocation and rate limiting

- `revoked_tokens(jti, user_id, expires_at)`. Logout inserts the token's jti. Expired entries
  are purged. If the deny-list cannot be read, the token is rejected (fail closed).
- Login: 5 failures per username or 20 per IP within 300 s gives HTTP 429, even with the right
  password. Chat: 30 requests per minute per user. Audit, data and governance endpoints:
  60 per minute per user. Windows are per process, so a multi-worker deployment would need a
  shared store.

## 6. Configuration hardening

- `DEBUG=False` in the demo `.env`, so `/api/docs` and `/api/redoc` are disabled. 500
  responses never echo exception text.
- `SECRET_KEY` is required (at least 32 characters, no placeholders). CORS uses an explicit
  origin list and rejects `*`.
- `.env` is git-ignored. `.env.example` holds placeholders only.
- MySQL runs as the least-privilege `helpdesk` user (`database/setup_mysql.py`).
- Requests: chat and login bodies forbid unknown fields, so no persona can be smuggled in.
  Usernames are pattern-checked, messages are capped at 2000 characters, bodies at 64 KB,
  and conversation ids are pattern-checked. All SQL goes through the SQLAlchemy ORM with
  bound parameters. All Cypher uses parameters.
- The cross-encoder and NLI models load offline (`HF_HUB_OFFLINE=1`) after their one-time
  download, so the runtime makes no external calls.

## 7. What is not claimed

Finite tests do not prove security. The red-team suite and the 500-case evaluation show
the invariants held for those inputs. They do not show that every possible input is safe.
Rate limiting is per process. There is no TLS on the local demo (localhost only).
