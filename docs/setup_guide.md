# Setup Guide (Windows)

The supported setup is native Windows. MySQL 8 runs as a service, Neo4j runs under Neo4j
Desktop, and Ollama runs locally. Docker is not required. Run every command from the project
folder in PowerShell.

## 1. Prerequisites

| Tool | Version used | Check |
|---|---|---|
| Python | 3.14 (a 3.11+ venv works) | `python --version` |
| MySQL Server | 8.0 (service `MYSQL80`) | `Get-Service MYSQL80` |
| Neo4j Desktop | 2.x, with a DBMS named e.g. "CampusHelpdesk", bolt 7687 | start it in Neo4j Desktop |
| Ollama | 0.40+ | `ollama --version` |
| Java | Temurin 25 (only for Neo4j) | `java -version` |

## 2. Python environment

```powershell
python -m venv .venv
```
```powershell
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## 3. Configuration

```powershell
Copy-Item .env.example .env
```
```powershell
.venv\Scripts\python.exe -c "import secrets; print(secrets.token_hex(32))"
```

Put the generated value in `.env` as `SECRET_KEY`, and set `NEO4J_PASSWORD` to your Neo4j
password. Never commit `.env` (it is git-ignored).

## 4. Database

```powershell
.venv\Scripts\python.exe database\setup_mysql.py
```

This asks for the MySQL root password (hidden, not stored), creates `campus_helpdesk_db` and
the least-privilege user `helpdesk`, and writes those credentials into `.env`.

```powershell
.venv\Scripts\python.exe database\seed_data.py
```

This loads the synthetic dataset. It skips if the data already exists; `--force` wipes and reseeds.

Optional, MySQL administrator only: append-only audit triggers.

```powershell
.venv\Scripts\python.exe database\harden_audit.py
```

## 5. Neo4j synchronisation

```powershell
.venv\Scripts\python.exe -m backend.database.graph_sync --apply
```
```powershell
.venv\Scripts\python.exe -m backend.database.consistency
```

## 6. Models and document index

```powershell
ollama pull qwen2.5:3b
```
```powershell
ollama pull embeddinggemma
```
```powershell
ollama pull qwen3:4b
```

The last one is optional (benchmark only).

```powershell
.venv\Scripts\python.exe -c "from backend.retrieval.vector_retriever import CampusVectorRetriever as V; print(V.index_all_documents()); print(V.collection_info())"
```

On first use the re-ranker and the NLI judge download two small models from Hugging Face:
`cross-encoder/ms-marco-MiniLM-L-6-v2` (about 90 MB) and `cross-encoder/nli-deberta-v3-small`
(about 570 MB). After that they load offline.

## 7. Model verification

```powershell
ollama list
```
```powershell
.venv\Scripts\python.exe knowledge\ontology\validate_ontology.py
```

## 8. Run

The backend and frontend each need their own terminal:

```powershell
.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```
```powershell
.venv\Scripts\python.exe -m streamlit run frontend\app.py --server.port 8501
```

Open http://localhost:8501.

## 9. Tests and evaluation

```powershell
.venv\Scripts\python.exe -m pytest -q
```
```powershell
$env:BENCHMARK_MODE="1"; .venv\Scripts\python.exe -m evaluation.evaluation; Remove-Item Env:BENCHMARK_MODE
```
```powershell
.venv\Scripts\python.exe -m evaluation.generation_eval --models qwen2.5:3b qwen3:4b
```
```powershell
.venv\Scripts\python.exe -m evaluation.redteam
```

The full test suite needs MySQL, Neo4j and Ollama running. It takes roughly 30–60 minutes
on a CPU-only laptop, because some tests generate real answers.
