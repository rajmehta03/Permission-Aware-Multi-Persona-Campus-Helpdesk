# Deployment Guide (faculty demonstration)

The demo runs on one Windows laptop, with every service bound to localhost. Follow
[setup_guide.md](setup_guide.md) once, then do the steps below before each demonstration.

## 1. Demo configuration (`.env`)

| Setting | Demo value | Why |
|---|---|---|
| `DEBUG` | `False` | hides Swagger and ReDoc; no reload |
| `REBAC_REQUIRE_GRAPH` | `True` | parent/faculty access is denied if Neo4j cannot confirm the relationship |
| `OLLAMA_DEFAULT_MODEL` | `qwen2.5:3b` | primary model (do not change) |
| `EMBEDDING_PROVIDER` / `OLLAMA_EMBEDDING_MODEL` | `ollama` / `embeddinggemma` | document embeddings |
| `RERANKER` | `cross_encoder` | re-ranking of authorised candidates |
| `RATE_LIMIT_ENABLED` | `True` | brute force and abuse protection |
| `CORS_ORIGINS` | `["http://localhost:8501","http://127.0.0.1:8501"]` | explicit origins only |
| `USE_SQLITE_FALLBACK` | `False` | MySQL must be the active store |

## 2. Pre-demo checklist

1. MySQL service running:
   ```powershell
   Get-Service MYSQL80
   ```
2. Start the "CampusHelpdesk" DBMS in Neo4j Desktop.
3. Ollama running and models present:
   ```powershell
   ollama list
   ```
4. Graph in sync:
   ```powershell
   .venv\Scripts\python.exe -m backend.database.consistency
   ```
   If it says INCONSISTENT, run:
   ```powershell
   .venv\Scripts\python.exe -m backend.database.graph_sync --apply
   ```
5. Start the backend, then the frontend, each in its own terminal:
   ```powershell
   .venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
   ```
   ```powershell
   .venv\Scripts\python.exe -m streamlit run frontend\app.py --server.port 8501
   ```
6. Warm the model with one question as `visitor1`. The first answer loads Qwen and the
   re-ranker and takes longer.
7. Log in as `admin1` and open the governance dashboard. Every health tile should be green
   and the audit chain should read INTACT.

## 3. Optional: MCP server

```powershell
$env:CAMPUS_HELPDESK_TOKEN = "<access_token from POST /api/auth/login>"
.venv\Scripts\python.exe -m backend.mcp.server
```

The server speaks MCP over stdio, so point an MCP client at this command. Every tool call
re-checks the token and the policy engine.

## 4. Docker

Docker Compose is **not** used. Native Windows MySQL, Neo4j Desktop and Ollama already work
reliably on the demo laptop, and adding containers would change a working setup just before a
demonstration. A compose file for MySQL and Neo4j is listed as future work.

## 5. Limitations of this deployment

- Single process, localhost only, no TLS.
- Rate limits are per process.
- CPU inference takes about 15–40 s per generated answer. Refusals are immediate.
