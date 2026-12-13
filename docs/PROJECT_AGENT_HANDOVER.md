# Engineering Handover

Concise handover for the next engineer or agent. It reflects the `faculty-ready-completion`
branch (2026-11-19). For the full picture, start with [PROJECT_MASTER_BRIEF.md](PROJECT_MASTER_BRIEF.md).

## 1. Invariant

**Authorization before protected retrieval.** Identity comes from the verified JWT and MySQL,
never from chat text. The Python policy engine is the only authority. A DENY means no
retrieval and no LLM call. An ALLOW produces an `AuthorizedScope`, and every retriever reads
only that scope. The LLM sees authorised evidence only.

## 2. Environment (developer laptop)

- **OS and runtime:** Windows 11, Python 3.14 venv (`.venv`), 16 GB RAM, CPU only.
- **MySQL 8:** service `MYSQL80`, database `campus_helpdesk_db`, app user `helpdesk`
  (least privilege, created by `database/setup_mysql.py`).
- **Neo4j:** Desktop DBMS "CampusHelpdesk", bolt 7687. Do not touch the user's other DBMS
  ("ResumeGraph").
- **Ollama:** `qwen2.5:3b` (primary), `embeddinggemma`, `qwen3:4b` (benchmark).
- **Hugging Face cache:** `cross-encoder/ms-marco-MiniLM-L-6-v2` (re-ranker) and
  `cross-encoder/nli-deberta-v3-small` (evaluation judge). Both load offline.
- **Demo `.env`:** `DEBUG=False`, `REBAC_REQUIRE_GRAPH=True`.

## 3. Where things are

| Area | Code |
|---|---|
| Policy | `backend/security/policy_engine.py`, `policies.py`, `scope.py`, `graph_rebac.py` |
| Pipeline | `backend/agents/orchestrator.py` → `intent_router.py` / `entity_resolution.py` → `context_aggregator.py` → `response_generator.py` → `explainability.py` |
| Retrieval | `backend/retrieval/graph_retriever.py` (live Neo4j), `vector_retriever.py` + `embeddings.py` + `reranker.py` |
| Data sync and quality | `backend/database/graph_sync.py`, `consistency.py`, `data_quality.py` |
| Security hardening | `backend/security/tokens.py` (jti revocation), `rate_limit.py`, `audit_integrity.py`, `database/harden_audit.py` |
| APIs | `backend/api/*.py` (`governance.py` = dashboard data) |
| MCP | `backend/mcp/server.py` (real SDK server). `backend/mcp/tools.py` holds the older plain functions, kept for compatibility |
| UI | `frontend/app.py` |
| Ontology | `knowledge/ontology/campus_ontology.owl`, `validate_ontology.py` |
| Evaluation | `evaluation/evaluation.py`, `generation_eval.py`, `redteam.py`; outputs in `evaluation/reports/` |
| Demo check | `scripts/verify_demo.py` |

## 4. Gotchas

- `database/seed_data.py` only wipes data with `--force`. Audit triggers (if installed) block
  that; run `harden_audit.py --drop` first.
- New tables are created by SQLAlchemy `create_all` at startup. The audit hash columns are
  added by `audit_integrity.ensure_schema` (additive `ALTER TABLE`).
- The audit chain started on 2026-11-19. Older rows are reported as "legacy, unchained" and
  are not a failure.
- Running uvicorn/Streamlit servers keep old code until restarted.
- The full pytest run needs MySQL, Neo4j and Ollama, and some tests call the real model.
  `tests/conftest.py` resets rate-limit windows per test.
- The intent router is deterministic. When adding phrases, re-run
  `tests/security/test_intent_routing.py::test_every_evaluation_case_gets_expected_reason_code`.

## 5. Current results

See [implementation_status.md](implementation_status.md) for the latest test counts and
evaluation numbers. All numbers there are produced by commands listed in
[evaluation_methodology.md](evaluation_methodology.md).
