# Project Master Brief

**Responsible AI-Based Multi-Persona Campus Helpdesk with Permission-Aware Hybrid GraphRAG**
SRM Institute of Science and Technology · Department of Computer Science and Engineering ·
Responsible Artificial Intelligence · 2026–2027

## Research question

> Can a single local-first campus assistant serve five personas while enforcing
> authorization before protected retrieval, grounding every answer in authorized evidence,
> and producing auditable policy decisions without unnecessarily degrading legitimate answer
> quality?

## The system in one paragraph

A FastAPI + Streamlit application serves Students, Faculty, Parents, Administrators (scoped
by SYSTEM / HR / FINANCE / EXAM / ACADEMIC duties) and Visitors. Identity comes only from a
verified JWT. A deterministic Python policy engine (RBAC + ReBAC, deny by default) decides
every request part before anything is retrieved. An allowed request releases scoped evidence
from three stores:
- MySQL (structured records)
- live Neo4j (multi-hop relationship paths)
- ChromaDB (embeddinggemma vectors, filtered inside the query and re-ranked by a cross-encoder)

The local `qwen2.5:3b` model (Ollama) writes the answer from that evidence only. The answer
is checked claim by claim, then explained (policy reason, scope, sources, defined confidence)
and audited in an HMAC hash chain. A governance dashboard, three evaluations (500-case
security, real-model generation quality, 157-attack red team), a real MCP server and an OWL 2
ontology complete the project.

## Fixed technology decisions

| Component | Technology |
|---|---|
| Primary LLM | qwen2.5:3b via Ollama (qwen3:4b only as a benchmark) |
| Embeddings | embeddinggemma via Ollama (768-d, measured) |
| Re-ranker | cross-encoder/ms-marco-MiniLM-L-6-v2 (CPU) |
| Backend / frontend | Python FastAPI / Streamlit |
| Stores | MySQL 8 (system of record), Neo4j, ChromaDB |
| Auth | JWT (HS256, jti revocation) + bcrypt |
| Authorisation | Python policy engine (RBAC + ReBAC + admin duties) |
| Ontology | OWL 2 (RDF/XML), validated with rdflib |
| Tools | MCP Python SDK 2.x (`MCPServer`) |
| Tests | pytest |

## Where to look

| Need | Document |
|---|---|
| Architecture | [system_architecture.md](system_architecture.md), [high_level_design.md](high_level_design.md), [low_level_design.md](low_level_design.md) |
| Security | [security_model.md](security_model.md), [permission_matrix.md](permission_matrix.md) |
| Data | [database_design.md](database_design.md), [neo4j_graph_design.md](neo4j_graph_design.md), [ontology_design.md](ontology_design.md) |
| Retrieval and answers | [hybrid_graphrag_design.md](hybrid_graphrag_design.md), [explainability_design.md](explainability_design.md) |
| Evaluation | [evaluation_methodology.md](evaluation_methodology.md), `evaluation/reports/` |
| Status | [implementation_status.md](implementation_status.md), [PROJECT_STATUS_REPORT.md](PROJECT_STATUS_REPORT.md) |
| Running it | [setup_guide.md](setup_guide.md), [deployment_guide.md](deployment_guide.md), [troubleshooting.md](troubleshooting.md) |
| Demo | [faculty_demo_guide.md](faculty_demo_guide.md) |
| Limits | [limitations_and_future_work.md](limitations_and_future_work.md) |
| Final report | [FINAL_TECHNICAL_REPORT.md](FINAL_TECHNICAL_REPORT.md) |

All data is synthetic. No real SRM student information is used.
