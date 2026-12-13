# Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| Backend exits with `SECRET_KEY is missing, a placeholder, or shorter than 32 characters` | `.env` not configured | generate a key (see setup guide) and put it in `.env` |
| `Cannot connect to MySQL ... USE_SQLITE_FALLBACK is off` | MySQL service stopped or wrong credentials | `Start-Service MYSQL80`; re-run `database\setup_mysql.py` if credentials changed |
| Parent or faculty questions denied with `ERR_RELATIONSHIP_GRAPH_UNAVAILABLE` | Neo4j stopped and `REBAC_REQUIRE_GRAPH=True` | start the DBMS in Neo4j Desktop (intended fail-closed behaviour) |
| Denied with `ERR_RELATIONSHIP_STORES_DISAGREE` | Neo4j is missing an edge MySQL has | `python -m backend.database.graph_sync --apply`, then `python -m backend.database.consistency` |
| Answers have no `[GRAPH_...]` evidence and the note says Neo4j unreachable | Neo4j down | start Neo4j; graph evidence is never substituted |
| No document evidence at all | Ollama or `embeddinggemma` not available (vector search fails closed) | `ollama pull embeddinggemma`; check `ollama list` |
| Answers say "verified records are shown directly" | Qwen's answer failed the grounding check twice (intended), or Ollama is down (`DETERMINISTIC_OLLAMA_UNAVAILABLE`) | check `ollama ps`; see the explanation panel for the generation status |
| First answer very slow | model and cross-encoder loading | ask one warm-up question |
| HTTP 429 on login | 5 failed attempts for that username (or 20 from that IP) in 5 minutes | wait 5 minutes (intended) |
| HTTP 401 right after logout | token revoked (intended) | log in again |
| Governance dashboard says "Access restricted" | the logged-in admin lacks the SYSTEM duty | use `admin1` |
| `Audit hash chain BROKEN` | an audit row was edited or deleted outside the app | investigate; `GET /api/audit/verify` names the first broken row |
| `seed_data.py --force` fails on audit_logs | audit triggers installed | `database\harden_audit.py --drop`, reseed, re-run `harden_audit.py` |
| Cross-encoder or NLI model download fails offline | first run needs Hugging Face once | run once with internet; or set `RERANKER=lexical` |
| Chroma collection rebuilt on start | documents, model or chunker changed (intended) | none |
| Tests hit 429 | a test sends many requests within one minute | `tests/conftest.py` resets windows per test; do not disable limits |
