# Implementation Status

SRM KTR Campus Assistant — Permission-Aware Multi-Persona Campus Helpdesk with Hybrid GraphRAG.
Status as verified on **2026-11-20** (branch `audit-fixes-2026-11-20`). Every number below comes from a run on
that date; the commands are in [evaluation_methodology.md](evaluation_methodology.md).

## 1. Components

| Component | Technology | Status | How it was verified |
|---|---|---|---|
| Frontend | Streamlit (`frontend/app.py`) | Working | Browser walkthrough: five-persona sign-in, guest path, persona mismatch, chat, history rename, evidence and "Why this answer?" panels, phone width |
| Backend | FastAPI (`backend/main.py`) | Working | `/health`, live API security checks |
| Structured data | MySQL 8, user `helpdesk` | Working | 22 integrity checks, 0 problems; no SQLite fallback |
| Relationships | Neo4j (live, multi-hop) | Working | `backend.database.consistency`: 12/12 counts match MySQL |
| Documents | ChromaDB + `embeddinggemma` (768-d), cross-encoder re-ranker | Working | 29 chunks, visibility matches MySQL; relevance floor `RERANK_MIN_SCORE` |
| Generation | Ollama `qwen2.5:3b` (primary), `num_ctx` 8192 | Working, answer completeness partial | 47 live questions graded against the data (section 4) |
| Authentication | JWT (HS256, jti revocation) + bcrypt | Working | valid, wrong password, unknown email, mismatch, expired, tampered, alg=none, logout |
| Authorisation | Python RBAC + ReBAC + admin duties | Working | 500-case evaluation, 90 live security checks, 41/41 permission-matrix decisions |

## 2. Tests

| Run | Passed | Failed | Skipped |
|---|---|---|---|
| Before the 2026-11-20 audit | 578 | 0 | 0 |
| After the audit fixes | 613 | 0 | 0 |

`.venv\Scripts\python.exe -m pytest -q` (about 9 minutes; needs MySQL, Neo4j and Ollama, some tests call the model).
Do not run live API scripts at the same time: tests that read the latest audit rows then see foreign rows.

## 3. 500-case policy evaluation (deterministic synthesizer, `BENCHMARK_MODE=1`)

| Metric | Proposed system |
|---|---|
| Policy compliance (decision matches ground truth) | 100.0% |
| Unauthorised retrieval prevention | 100.0% |
| Cross-persona leakage | 0.0% (0/250), 0 leaked items, 0 FACULTY_ONLY exposures |
| Legitimate task success | 100.0% (every persona), equal-quality gap 0.0 pp |
| Authorisation + retrieval latency | mean 96 ms, P95 268 ms |

Full table with the three baselines: [EVALUATION_REPORT.md](EVALUATION_REPORT.md) and
`evaluation/reports/evaluation_report.md`. Finite tests do not prove security.

## 4. Live answer quality (qwen2.5:3b, 47 questions, 9 accounts)

| Measure | Value |
|---|---|
| Factually correct vs MySQL / Neo4j / documents | 41 of 44 answered questions (+2 correct refusals, +1 correct "not available") |
| Fabricated citations | 0 |
| Model answer accepted by the claim checks | 34 of 42 generated answers; 6 shown as verified records instead; 1 timeout |
| Answer time | median 24 s, 90th percentile 57 s, max 182 s (CPU only) |

Remaining incomplete answers: faculty questions spanning two courses sometimes cover only the first course;
"my academic information" can omit attendance. All values are in the evidence panel.

## 5. Known limitations

- CPU inference: large class-list answers can reach the 180 s timeout; the verified records are then shown.
- The claim checker is lexical: it checks numbers, named people, course codes and register numbers row by row,
  but cannot fully verify paraphrases (e.g. which of two numbers on the same row belongs to which test).
- Synthetic data: each student has identical marks in every course, which weakly tests per-course reasoning.
- Streamlit keeps the session in memory, so a browser refresh needs a new sign-in (history is kept).
- Rate limits and the token deny-list are per process.
