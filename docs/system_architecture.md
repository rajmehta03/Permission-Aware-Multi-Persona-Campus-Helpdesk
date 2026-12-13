# System Architecture

Responsible AI-Based Multi-Persona Campus Helpdesk with Permission-Aware Hybrid GraphRAG.
This page is the overview. For details see [high_level_design.md](high_level_design.md) and
[low_level_design.md](low_level_design.md).

## 1. Architecture at a glance

```
 Streamlit UI (frontend/app.py)            MCP client (optional)
   chat · explanations · governance           │ stdio, session token
   dashboard · graph/DB/vector explorers      ▼
        │ HTTPS-less localhost, Bearer JWT   backend/mcp/server.py (MCP SDK, 8 tools)
        ▼                                      │ same policy engine + aggregator
 FastAPI backend (backend/main.py) ◄───────────┘
   auth · chat · audit · governance · data consoles · vector API · health
        │
        ▼
 ┌──────────────────────────── Agent harness (backend/agents) ───────────────────────────┐
 │ 1 identity (JWT + MySQL)  2 intent + entity resolution (DB-backed, deterministic)      │
 │ 3 PolicyEngine: input validation → RBAC → ReBAC (MySQL, confirmed in Neo4j) → decision │
 │      DENY ──► refusal + explanation + audit (no retrieval, no LLM)                     │
 │      ALLOW ─► AuthorizedScope                                                          │
 │ 4 ContextAggregator (scoped):                                                          │
 │      MySQL  structured records (ORM, bound params)                                     │
 │      Neo4j  live multi-hop Cypher (fixed catalogue, ≤3 hops, READ tx)                  │
 │      Chroma embeddinggemma vectors, visibility filter in query → top-8 → cross-encoder │
 │    → evidence validation against scope                                                 │
 │ 5 ResponseGenerator: qwen2.5:3b via Ollama → claim/citation checks → regenerate once   │
 │      → else verified-evidence fallback; Ollama down → deterministic synthesizer       │
 │ 6 Explanation object + response trace + HMAC-chained audit                             │
 └────────────────────────────────────────────────────────────────────────────────────────┘
        │                │                    │                  │
     MySQL 8         Neo4j 2026.x         ChromaDB 1.5        Ollama 0.40
  (system of record)  (relationships)   (documents)      qwen2.5:3b · embeddinggemma
        ▲                │
        └── graph_sync ──┘  (MySQL → Neo4j, idempotent; consistency checker)

 Offline: OWL 2 ontology (knowledge/ontology) validated against MySQL + Neo4j with rdflib.
 Offline: evaluation (500-case security, Qwen generation quality, red-team).
```

## 2. Responsibilities

| Component | Responsibility | Not responsible for |
|---|---|---|
| Python policy engine | The only authorisation authority (RBAC + ReBAC + duties) | Retrieval, wording |
| MySQL | System of record for people, courses, enrolments, attendance, marks, fees, timetables, payroll, duties, audit | Multi-hop traversal for answers |
| Neo4j | Connected relationships for GraphRAG evidence and ReBAC confirmation | Being a source of access on its own (MySQL is checked first) |
| ChromaDB | Semantic retrieval of institutional documents with visibility and version metadata | Personal records |
| Qwen2.5:3b (Ollama) | Phrasing answers from authorised evidence | Deciding access, retrieving data |
| OWL ontology | Formal domain model, validated against the stores | Live request decisions (not in the pipeline) |
| MCP server | Exposing the same permission-aware capabilities as tools | Its own authorisation (it calls the policy engine) |

## 3. Key design decisions

1. **Authorise before retrieval.** The decision comes first. Retrievers take a scope built
   from the decision, not free identifiers.
2. **Fail closed.** Unknown resource → deny. Malformed id → deny. Unreadable deny-list →
   reject the token. Neo4j down in strict mode → deny ReBAC. No embedding model → no
   documents. Ollama down → evidence shown verbatim (authorised requests only).
3. **No silent substitutes.** If Neo4j is down, graph evidence is omitted and a note says so.
   The old in-memory copy and hard-coded prerequisites were removed.
4. **One embedding model per collection.** Collections are named and tagged by
   provider/model/measured dimension/version and rebuilt when the corpus changes.
5. **Explain, don't decorate.** Confidence components are computed from evidence and claim
   checks, and their limitations are stated.

Architecture decision records: `docs/decisions/`.
