# Final Project Verification Report

**SRM KTR Campus Assistant: Permission-Aware Multi-Persona Campus Helpdesk with Hybrid GraphRAG.**
Verified 2026-11-21 on branch `audit-fixes-2026-11-20` (13 commits on top of `faculty-ready-completion`,
not merged). All records are **synthetic demonstration data**.

## Final acceptance decision: **ACCEPTED WITH LIMITATIONS**

No critical security, authorisation, data-integrity or retrieval-isolation failure remains in any test
that was run. Non-critical limitations are listed in [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md):
mainly model-answer fallback frequency, CPU latency, a lexical claim checker, and two items not tested
live (MySQL outage; injection from a real corpus document).

## 1. Component status

| Component | Status | Evidence |
|---|---|---|
| Streamlit frontend (common chatbot, five-persona sign-in, guest) | PASS | browser review, phase 7 |
| FastAPI backend | PASS | live API runs |
| MySQL 8 | PASS | health, 22 integrity checks |
| Neo4j (live, ReBAC confirmation, multi-hop) | PASS | 12/12 consistency, Neo4j-down fail-closed test |
| ChromaDB + embeddinggemma | PASS | visibility filtering, relevance floor |
| Ollama + qwen2.5:3b (primary) | PASS | model name reported by Ollama in every call |
| JWT + bcrypt | PASS | login, expiry, tampering, logout tests |
| RBAC / ReBAC / admin duties | PASS | 500-case evaluation, 15 critical regressions |
| Answer quality | PARTIALLY IMPLEMENTED | 55/55 correct allowed answers in the 92-query run, but about 1 in 4–5 model answers falls back to verified records |
| Response latency on CPU | PARTIALLY IMPLEMENTED | median about 20 s for model answers |
| MySQL outage handling | NOT TESTED | needs administrator rights |

## 2. Test results (actual)

| Run | Result |
|---|---|
| Full pytest suite | 694 passed, 0 failed, 0 skipped (7 min 20 s), plus the indirect-injection test added afterwards: passed |
| Named groups (`tests/final`) | 52 passed: FIVE_PERSONA_SECURITY_REGRESSION, QWEN_ACTUAL_INFERENCE_VERIFICATION, HARDCODED_AND_FALLBACK_DETECTION, NATURAL_LANGUAGE_AND_COMPLEX_QUERY_TESTING |
| 500-case policy evaluation | 100% compliance, 100% unauthorised-retrieval prevention, 0 leaked items, task success 100% for every persona |
| 92-query live acceptance | 55 CORRECT, 36 ACCESS DENIED CORRECTLY, 1 INSUFFICIENT DATA |
| Supplementary review (56) | 55 PASS, 1 BLOCKED |
| Brief probes (49, after fixes) | all as intended (see FIVE_PERSONA_TEST_RESULTS.md) |
| Conversation and history | 26/26 |

## 3. Bugs found and fixed in the finalization brief

| Bug | Root cause | Files |
|---|---|---|
| Faculty asking for another faculty member's salary received their own payroll | unresolved names defaulted to the caller | `intent_router.py`, `entity_resolution.py` |
| Bulk requests ("all students", "all university courses") silently narrowed to own records | no bulk-scope concept | `intent_router.py`, `policy_engine.py`, `policies.py`, `orchestrator.py` |
| HR "who earns more" and designation averages unanswered or refused | "earns" not routed; one target per request; no aggregate resource | `intent_router.py`, `context_aggregator.py`, `policies.py` |
| Joining-date questions given a generic answer | field not stored, no honest handler | `special_requests.py` |
| Raw SQL in chat answered with the caller's own data | no detection | `special_requests.py` |
| Class comparisons answered silently with own record | no privacy explanation | `orchestrator.py`, `intent_router.py` |
| "That student's marks" became the caller's own marks | no clarification | `intent_router.py`, `orchestrator.py` |
| "Top five by attendance" showed every tied student as "highest" | no ranking | `record_analytics.py` |
| No truthful answer-source label; "Authorised" on non-answers | missing classification | `response_generator.py`, `orchestrator.py`, `frontend/app.py` |
| No proof of the model that actually ran | configured name only | `response_generator.py`, `timing.py` |
| Target-required requests labelled "Access Denied" | single refusal headline | `response_generator.py`, `frontend/app.py` |
| A bullet cited another department's record (same number) | citations not tied to headings | `explainability.py` |
| Neo4j down: 45 s per request | cached driver retries | `database/connection.py` |
| Department totals defaulted to CSE; admin explorer pre-filled a sample student | hard-coded defaults | `context_aggregator.py`, `intent_router.py`, `api/graph_data.py`, `frontend/governance_view.py` |
| No per-store timings | not instrumented | `context_aggregator.py`, `timing.py` |

Earlier rounds (routing gaps, faculty course scope, relevance filtering, context overflow, claim
checker, backend tables, attendance double count, misspellings, citation validation, truncation) are
recorded in `docs/92_QUERY_ACCEPTANCE_TEST_REPORT.md`, `docs/implementation_status.md` and the commit log.

## 4. Performance (measured, 53–58 live answers)

| Stage | Median | P95 |
|---|---|---|
| Authentication (login) | 0.19 s | 0.31 s (5 samples) |
| Authorisation (policy engine) | 7 ms | 33 ms |
| MySQL retrieval | 4 ms | 19 ms |
| Neo4j retrieval | 4 ms | 7 ms |
| ChromaDB retrieval + re-ranking | 0.46 s | 0.70 s |
| qwen2.5:3b inference (answers that used the model) | 20.3 s | 47.7 s |
| Validation (claim and citation checks) | 3 ms | 23 ms |
| Total, answers that used the model | 20.4 s | 48.3 s |
| Denials / computed tables | about 0.05 s / under 1 s | |

The bottleneck is CPU inference. A startup warm-up and a 30-minute model keep-alive remove the 15–25 s
cold-start penalty measured earlier.

## 5. Readiness

| Use | Status |
|---|---|
| Local demonstration | PASS |
| Faculty evaluation | PASS, with the documented limitations |
| Security evaluation | PASS (finite tests; not a proof of security) |
| Research evaluation | PARTIALLY IMPLEMENTED: real, reproducible metrics; conclusions limited by fallback rate, CPU latency and uniform synthetic data |

## 6. Related reports

[FIVE_PERSONA_TEST_RESULTS.md](FIVE_PERSONA_TEST_RESULTS.md) ·
[QWEN_AND_FALLBACK_VERIFICATION.md](QWEN_AND_FALLBACK_VERIFICATION.md) ·
[SECURITY_AND_PROMPT_INJECTION_REPORT.md](SECURITY_AND_PROMPT_INJECTION_REPORT.md) ·
[DATABASE_AND_GRAPHRAG_VERIFICATION.md](DATABASE_AND_GRAPHRAG_VERIFICATION.md) ·
[KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md)
