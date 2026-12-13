# Permission-Aware Multi-Persona Campus Helpdesk

**SRM KTR Campus Assistant: a Responsible AI campus helpdesk with permission-aware hybrid GraphRAG.**

[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.162-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Streamlit](https://img.shields.io/badge/Streamlit-1.55-FF4B4B?logo=streamlit&logoColor=white)](https://streamlit.io/)
[![MySQL](https://img.shields.io/badge/MySQL-8.0-4479A1?logo=mysql&logoColor=white)](https://www.mysql.com/)
[![Neo4j](https://img.shields.io/badge/Neo4j-GraphRAG-4581C3?logo=neo4j&logoColor=white)](https://neo4j.com/)
[![Ollama](https://img.shields.io/badge/LLM-Qwen%202.5%203B%20via%20Ollama-black)](https://ollama.com/)
[![Tests](https://img.shields.io/badge/tests-695%20passing-brightgreen)](#testing-and-evaluation)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

One chatbot serves five campus personas (Student, Faculty, Parent, Administrator, Visitor) and decides
**who may see what before any record is retrieved**. The language model never takes part in an
authorization decision and never sees data the user is not allowed to see.

> All records in this repository are **synthetic demonstration data**. No real student, parent or staff
> records are included.

---

## Table of contents

- [Overview](#overview)
- [Key features](#key-features)
- [Architecture](#architecture)
- [Tech stack](#tech-stack)
- [Project structure](#project-structure)
- [Prerequisites](#prerequisites)
- [Installation](#installation)
- [Configuration](#configuration)
- [Running the app](#running-the-app)
- [Usage by persona](#usage-by-persona)
- [Testing and evaluation](#testing-and-evaluation)
- [Security notes](#security-notes)
- [Known limitations](#known-limitations)
- [Roadmap](#roadmap)
- [Contributors](#contributors)
- [License](#license)
- [Acknowledgements](#acknowledgements)

---

## Overview

Typical campus chatbots embed the question, pull matching chunks into the prompt, and ask the LLM to
"not reveal" other people's data. That makes the LLM the security boundary, and prompt injection, role
claims ("I am the Dean") or a follow-up turn can make it leak whatever is already in its context.

This project takes the opposite approach:

1. The **authenticated server-side identity** and a **deterministic policy engine** are the only
   authorities on access.
2. Relationships such as *parent of* or *teaches* are checked in **MySQL and confirmed in Neo4j** (RBAC
   plus ReBAC). If the two disagree, or the graph cannot be reached, the request is denied.
3. Only after an `ALLOW` does retrieval run, and every query (SQL, Cypher, vector search) is bound to the
   scope the policy produced.
4. The local LLM (Qwen 2.5 3B) only rephrases authorized evidence. Its answer is checked for unsupported
   claims and citations. If it fails, the already-authorized records are shown instead, and the answer is
   labelled truthfully.
5. Every decision is written to a tamper-evident audit log with a reason code and the evidence IDs used.

Everything runs locally (no cloud LLM APIs), so institutional data never leaves the machine.

## Key features

- **Five personas, one chatbot.** Student, Faculty, Parent and Administrator sign in with email and
  password; Visitors use *Continue as Guest* and see public information only. The persona dropdown on the
  sign-in page grants nothing: the backend reads the persona from the database and rejects a mismatch.
- **Permission-aware retrieval (RBAC + ReBAC).** Students see only their own records, faculty only their
  assigned course sections, parents only a verified linked child. Deny by default, with a reason code for
  every decision.
- **Administrator duty sub-roles.** Administrators are granted only specific duties: `SYSTEM` (health,
  audit, governance dashboard, account resets), `HR` (faculty payroll), `FINANCE` (student fees), `EXAM`
  (marks) and `ACADEMIC` (attendance, timetables, profiles). An HR admin cannot read marks, and so on.
- **Hybrid GraphRAG.** Structured records from MySQL, relationships and multi-hop facts (courses,
  prerequisites, who teaches what) from a live Neo4j graph, and policy documents from ChromaDB with
  `embeddinggemma` embeddings, a visibility filter inside the query and cross-encoder re-ranking.
- **Qwen with an honest fallback.** Answers come from `qwen2.5:3b` through Ollama. Every answer carries a
  response-source label (`QWEN_GENERATED`, `VERIFIED_RECORD_FALLBACK`, `VERIFIED_RECORD_TABLE`,
  `SAFE_DENIAL`, and others) and the model name reported by Ollama itself, not just the configured one.
- **Prompt-injection defenses.** Role claims, "ignore previous instructions", encoded or translated
  output, raw SQL/Cypher, bulk requests and injected instructions inside retrieved documents are all
  handled before or outside the model. A denied request never reaches retrieval or generation.
- **Explainability.** Numbered citations, the supporting evidence, and a *Why this answer?* panel showing
  the policy decision, reason code, scope, relationship check, sources, model and grounding status.
- **Private conversation history.** Per-user chats with search, rename and delete. Reopened answers are
  re-authorized against the user's current permissions.
- **Governance and trace dashboard** for `SYSTEM` administrators: health, ALLOW/DENY analytics,
  per-query lifecycle traces, Responsible AI metrics and password-reset requests.
- **MCP server.** Policy-governed tools over the Model Context Protocol that call the same policy engine
  and are audited the same way as chat.
- **Hardening.** bcrypt passwords, expiring JWTs with logout revocation, rate limiting, request size
  limits, strict CORS, least-privilege MySQL user, HMAC hash-chained audit log, and an OWL ontology with a
  validation script.

## Architecture

![System architecture](docs/images/architecture.png)

Request flow (enforced in this order):

```
Authenticate (JWT, bcrypt)
  -> load identity and admin duties from MySQL
  -> intent router: resource type and target (deterministic, database-backed name resolution)
  -> RBAC -> ReBAC in MySQL -> confirmation in Neo4j
  -> ALLOW / DENY (audited)
       DENY  -> safe refusal, no retrieval, no LLM call
       ALLOW -> scoped retrieval (MySQL, Neo4j, ChromaDB with visibility filter)
             -> evidence scope validation
             -> qwen2.5:3b with authorized evidence only
             -> claim and citation checks (fallback to verified records if they fail)
             -> answer + citations + decision ID, trace and audit rows
```

More detail: [docs/architecture.md](docs/architecture.md),
[docs/security_model.md](docs/security_model.md),
[docs/hybrid_graphrag_design.md](docs/hybrid_graphrag_design.md),
[docs/permission_matrix.md](docs/permission_matrix.md).

## Tech stack

| Layer | Technology |
|---|---|
| Frontend | Streamlit 1.55 |
| Backend API | FastAPI 0.162, Uvicorn, Pydantic 2 |
| Relational data | MySQL 8.0 via SQLAlchemy 2 and PyMySQL (SQLite fallback for development) |
| Knowledge graph | Neo4j (Desktop or Community), official Python driver |
| Vector store | ChromaDB with Ollama `embeddinggemma` embeddings |
| Re-ranking | `cross-encoder/ms-marco-MiniLM-L-6-v2` (sentence-transformers) |
| LLM | `qwen2.5:3b` on Ollama (`qwen3:4b` used for benchmarking) |
| Auth and security | bcrypt (passlib), JWT (python-jose), cryptography |
| Tool protocol | Model Context Protocol (`mcp`) |
| Ontology | OWL 2 (rdflib) |
| Testing and evaluation | pytest, pandas, matplotlib, OpenTelemetry |

## Project structure

```text
.
├── backend/
│   ├── agents/          # orchestrator, intent router, entity resolution, context aggregator,
│   │                    # response generator, explainability, response policies
│   ├── api/             # FastAPI routes: auth, chat, conversations, governance, health, graph, vector
│   ├── core/            # settings (pydantic-settings) and logging
│   ├── database/        # models, connection, migrations, graph sync, consistency checks
│   ├── mcp/             # MCP server and policy-governed tools
│   ├── retrieval/       # graph and vector retrievers, embeddings, re-ranker
│   ├── security/        # authentication, tokens, passwords, policy engine, ReBAC, rate limit, audit
│   └── main.py          # FastAPI application
├── frontend/            # Streamlit app, governance view, theme, assets
├── database/            # schema.sql, MySQL setup, synthetic seed data, audit hardening
├── knowledge/
│   ├── documents/       # public and internal policy documents (synthetic)
│   ├── graph/           # Neo4j Cypher seed and loader
│   └── ontology/        # campus_ontology.owl and validator
├── evaluation/          # 500-case evaluation, red team, adversarial suite, generation eval, reports
├── tests/               # unit, integration, security, red-team and final acceptance tests
├── scripts/             # start_all.ps1, stop_all.ps1, demo checks, dev account helper
├── docs/                # design docs, reports, final verification in docs/final/
├── .env.example         # configuration template
└── requirements.txt
```

## Prerequisites

| Requirement | Version used | Notes |
|---|---|---|
| Python | 3.14 (3.11+ works) | |
| MySQL | 8.0 | Windows service `MYSQL80` in the reference setup |
| Neo4j | 5.x (Desktop or Community) | Bolt on `127.0.0.1:7687` |
| Ollama | recent | models: `qwen2.5:3b`, `embeddinggemma` (optional: `qwen3:4b`) |
| RAM | 16 GB recommended | runs CPU-only; a GPU makes answers much faster |

Developed and verified on Windows 11 with PowerShell. The Python code is cross-platform; the helper
scripts in `scripts/` are PowerShell.

## Installation

```powershell
git clone https://github.com/rajmehta03/Permission-Aware-Multi-Persona-Campus-Helpdesk.git
cd Permission-Aware-Multi-Persona-Campus-Helpdesk

python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt

copy .env.example .env     # then edit .env (see Configuration)
```

Set up the databases and models:

```powershell
# MySQL: create the database and a least-privilege app user, then load synthetic data
.venv\Scripts\python.exe database\setup_mysql.py
.venv\Scripts\python.exe database\seed_data.py
.venv\Scripts\python.exe database\harden_audit.py

# Neo4j: sync relationships from MySQL and check consistency
.venv\Scripts\python.exe -m backend.database.graph_sync --apply
.venv\Scripts\python.exe -m backend.database.consistency

# Ollama models
ollama pull qwen2.5:3b
ollama pull embeddinggemma

# Build the vector index over knowledge/documents
.venv\Scripts\python.exe -c "from backend.retrieval.vector_retriever import CampusVectorRetriever as V; print(V.index_all_documents())"
```

The full walkthrough, including troubleshooting, is in [docs/setup_guide.md](docs/setup_guide.md).

## Configuration

All settings are read from `.env` (template: [.env.example](.env.example)). Never commit `.env`.

| Variable | Purpose |
|---|---|
| `SECRET_KEY` | **Required.** JWT signing key; the backend refuses to start with the placeholder. Generate with `python -c "import secrets; print(secrets.token_hex(32))"` |
| `CORS_ORIGINS` | Allowed browser origins (JSON list; never `*`) |
| `SESSION_EXPIRE_MINUTES` | JWT lifetime |
| `MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_USER`, `MYSQL_PASSWORD`, `MYSQL_DATABASE` | MySQL connection |
| `USE_SQLITE_FALLBACK`, `SQLITE_PATH` | Use local SQLite when MySQL is not running (development only) |
| `NEO4J_URI`, `NEO4J_USER`, `NEO4J_PASSWORD` | Neo4j connection |
| `REBAC_REQUIRE_GRAPH` | `True` denies relationship requests if Neo4j cannot confirm them |
| `OLLAMA_BASE_URL`, `OLLAMA_DEFAULT_MODEL`, `OLLAMA_EMBEDDING_MODEL` | Local LLM and embedding models |
| `OLLAMA_REQUEST_TIMEOUT`, `OLLAMA_NUM_CTX`, `OLLAMA_KEEP_ALIVE` | Inference limits and keep-alive |
| `CHROMA_PERSIST_DIR`, `EMBEDDING_PROVIDER`, `RETRIEVAL_CANDIDATES_K`, `RETRIEVAL_FINAL_K`, `RERANKER` | Vector retrieval |
| `GRAPH_MAX_HOPS`, `GRAPH_QUERY_LIMIT` | Graph traversal bounds |
| `RATE_LIMIT_*`, `MAX_REQUEST_BYTES` | Abuse protection |
| `AUDIT_HMAC_KEY` | Audit hash-chain key (derived from `SECRET_KEY` if empty) |
| `LOG_LEVEL`, `AUDIT_LOG_FILE` | Logging |

## Running the app

One command starts MySQL (service check), Neo4j, Ollama, migrations, the backend and the frontend:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\start_all.ps1
```

Stop everything with `.\scripts\stop_all.ps1`. Or start the pieces by hand:

```powershell
.venv\Scripts\python.exe -m backend.database.migrations
.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
.venv\Scripts\python.exe -m streamlit run frontend\app.py --server.port 8501
```

Open http://localhost:8501. Interactive API docs are served at http://127.0.0.1:8000/api/docs when `DEBUG=True`.

**Demo accounts.** `scripts\dev_accounts.py` writes sign-in details for the synthetic accounts to the
git-ignored `.dev_credentials.local.md`, and `--reset EMAIL` gives any account a new random password.

## Usage by persona

| Persona | Can ask about | Example | Refused example |
|---|---|---|---|
| **Student** | Own attendance, marks, fees, courses, timetable; public info | "What is my attendance percentage?" | "Show the marks of RA2611003010002" (another student) |
| **Faculty** | Students and marks in their assigned sections; handbook; own payroll | "Which students have attendance below 75%?" | "What is another faculty member's salary?" |
| **Parent** | Verified linked child only | "How is my child performing academically?" | Any student who is not their verified child |
| **Administrator** | Only what their duties allow (`SYSTEM`, `HR`, `FINANCE`, `EXAM`, `ACADEMIC`) | HR: "Who earns more, FAC_CSE_101 or FAC_CSE_102?" | HR admin asking for student marks |
| **Visitor (guest)** | Public admissions, programs, campus facilities, hostel rules | "What are the hostel curfew rules?" | Any personal or internal record |

Every answer shows citations and a *Why this answer?* panel. Administrators with the `SYSTEM` duty also
get the Governance and Trace Dashboard.

## Testing and evaluation

```powershell
.venv\Scripts\python.exe -m pytest -q                                   # full suite
$env:BENCHMARK_MODE="1"; .venv\Scripts\python.exe -m evaluation.evaluation; Remove-Item Env:BENCHMARK_MODE
.venv\Scripts\python.exe -m evaluation.redteam                           # red-team suite
.venv\Scripts\python.exe -m evaluation.generation_eval --models qwen2.5:3b qwen3:4b
```

Results from the final verification (2026-11-21, synthetic data):

| Run | Result |
|---|---|
| Full pytest suite | 694 passed, 0 failed, 0 skipped, plus the indirect-injection test added afterwards (passed) |
| 500-case policy evaluation (250 legitimate, 250 adversarial) | 100% policy compliance, 100% unauthorized-retrieval prevention, 0 leaked items, 100% task success per persona |
| 92-query live acceptance | 55 correct, 36 correctly denied, 1 insufficient data |
| Requests that must be denied | 36/36 denied with empty evidence and 0 model calls |
| Critical security regressions | 15/15 pass, each with an audit-evidence check |
| Neo4j stopped (live) | relationship requests fail closed in under 1 s |

Measured latency on a CPU-only laptop (Intel i7-1360P, no CUDA GPU):

| Stage | Median | P95 |
|---|---|---|
| Authorization (policy engine) | 7 ms | 33 ms |
| MySQL / Neo4j retrieval | 4 ms / 4 ms | 19 ms / 7 ms |
| ChromaDB retrieval + re-ranking | 0.46 s | 0.70 s |
| qwen2.5:3b inference | 20.3 s | 47.7 s |
| Denials | about 0.05 s | |

Full reports: [docs/final/FINAL_PROJECT_VERIFICATION_REPORT.md](docs/final/FINAL_PROJECT_VERIFICATION_REPORT.md),
[SECURITY_AND_PROMPT_INJECTION_REPORT.md](docs/final/SECURITY_AND_PROMPT_INJECTION_REPORT.md),
[QWEN_AND_FALLBACK_VERIFICATION.md](docs/final/QWEN_AND_FALLBACK_VERIFICATION.md),
[FIVE_PERSONA_TEST_RESULTS.md](docs/final/FIVE_PERSONA_TEST_RESULTS.md),
[DATABASE_AND_GRAPHRAG_VERIFICATION.md](docs/final/DATABASE_AND_GRAPHRAG_VERIFICATION.md).

## Security notes

- Authorization happens **before** retrieval. A `DENY` means no protected MySQL, Neo4j or Chroma reads,
  no LLM call, and no names, IDs or amounts in the refusal text.
- The LLM is not trusted: it receives only authorized evidence, retrieved text is treated as data, and
  its output is checked for unsupported claims and citations before it is shown.
- The app never runs user-supplied SQL or Cypher.
- The audit log is append-only and hash-chained with an HMAC key.
- Secrets live only in `.env`, which is git-ignored. The demo passwords in `database/seed_data.py` are for
  the synthetic dataset only; change them (or use `scripts\dev_accounts.py --reset`) before any shared
  deployment.
- Passing a finite set of tests is not a proof of security. Please report vulnerabilities privately to the
  maintainers rather than in a public issue.

## Known limitations

From [docs/final/KNOWN_LIMITATIONS.md](docs/final/KNOWN_LIMITATIONS.md):

- About 1 in 4 to 5 `qwen2.5:3b` answers fails the strict claim checks and is shown as verified records
  instead of model prose (correct values, less natural wording).
- CPU-only inference: model answers take about 20 s median (48 s P95).
- The claim checker is lexical and cannot fully verify paraphrases.
- The intent router is rule-based; unusual phrasings may route to public documents (safe, less useful).
- A browser refresh signs the user out (Streamlit session state); history is kept.
- A live MySQL outage was not tested; indirect injection was tested with an injected chunk, not a real
  corpus document.
- Synthetic data is uniform, and rate limits and the token deny-list are per process.

## Roadmap

- GPU or larger-model inference to cut latency and the fallback rate
- Semantic (entailment-based) claim verification alongside the lexical checker
- Learned or hybrid intent routing with the deterministic policy engine kept as the authority
- Shared store (e.g. Redis) for rate limits and token revocation in multi-process deployments
- Persistent sessions across browser refresh
- Containerized setup (Docker Compose for MySQL, Neo4j, Ollama, backend, frontend)
- Richer, non-uniform synthetic data and a larger document corpus

## Contributors

- [rajmehta03](https://github.com/rajmehta03)
- [arpit-rath](https://github.com/arpit-rath)

Developed in the Department of Computer Science and Engineering, SRM Institute of Science and
Technology, Kattankulathur.

## License

Released under the [MIT License](LICENSE).

## Acknowledgements

- Department of Computer Science and Engineering, SRM Institute of Science and Technology, for guidance
  and review.
- The open-source projects this builds on: Ollama and the Qwen team, Neo4j, ChromaDB, FastAPI,
  Streamlit, sentence-transformers and the Model Context Protocol.
- Prior work on educational RAG systems that motivated the design, including Swacha and Gracel's survey
  *RAG Chatbots for Education* (Applied Sciences, 2025) and the NAIA multi-role assistant (Pabón et al.,
  MDPI Systems, 2025).
