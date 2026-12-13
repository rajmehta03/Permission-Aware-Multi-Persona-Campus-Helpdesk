# High-Level Design

## 1. Personas and what they can do

| Persona | Typical questions | Data reachable (after authorisation) |
|---|---|---|
| Student | my attendance, marks, fees, timetable, advisor, prerequisites | own records; public documents; public course graph |
| Parent | my child's attendance / marks summary / fees | linked child's records (marks as per-course summary) |
| Faculty | my section's marks / attendance / roster, my courses, appraisal circular | assigned course sections, own payroll, FACULTY_ONLY documents, own department summary |
| Administrator | depends on duty (SYSTEM/HR/FINANCE/EXAM/ACADEMIC) | one named person's record for that duty; anonymised summaries; audit/governance with SYSTEM |
| Visitor | admissions, fees structure, hostel rules, who teaches a course | public documents and public course graph |

## 2. Main flows

**Answered request (ALLOW).**
1. The UI posts `{message, conversation_id}` with the Bearer token.
2. The FastAPI dependency chain runs: rate limit → token verification and revocation check
   → user loaded from MySQL.
3. The orchestrator classifies the question into one or more parts.
4. The policy engine decides each part and audits it.
5. For each allowed part, the aggregator fetches MySQL records, Neo4j paths and Chroma chunks
   for the scope, then validates them.
6. Qwen writes an answer with citation tags. The claim checker validates it.
7. The response returns the answer, citations and explanation. A trace row is written.

**Refused request (DENY).** Steps 1–4, then an immediate refusal with a plain-language reason.
No store is queried for that part and no model is called.

**Multi-part request.** Each part is decided separately. Allowed parts contribute evidence.
Denied parts contribute only a "cannot be shared" note.

**Ambiguous target.** If a staff user names a first name shared by several students, the
system asks for the register number. Nothing is retrieved.

## 3. Hybrid retrieval responsibilities

| Store | Used for | Query style | Evidence tag |
|---|---|---|---|
| MySQL | attendance, marks, fees, timetable, profile, roster, payroll, department stats | SQLAlchemy ORM, bound to the scoped id | `[DB_*#id]` |
| Neo4j | student network (enrolments, instructors, department), multi-hop prerequisites and their instructors, course→department→faculty, faculty courses, department overview | fixed Cypher catalogue, parameters, ≤3 hops, LIMIT | `[GRAPH_*#id]` with relationship paths |
| ChromaDB | regulations, handbook, admissions, hostel, campus guide, faculty circular | embeddinggemma query vector, `where` visibility + current-version filter, top-8, cross-encoder re-rank to 3 | `[DOC_ID#chunk_id]` |

## 4. Governance and evaluation

- **Governance dashboard** (SYSTEM duty) sections:
  - A: overview
  - B: personas
  - C: security (denial reasons, audit chain status, red-team results)
  - D: explainability (grounding and generation outcomes, recent explanations)
  - E: evaluation (4 baselines, generation quality)
  - F: health (MySQL / Neo4j / Chroma / Ollama, models, embedding, consistency, last sync)
- **Evaluations**:
  - `evaluation/evaluation.py`: 500 cases, 4 configurations
  - `evaluation/generation_eval.py`: real Qwen answers, NLI faithfulness
  - `evaluation/redteam.py`: 157 generated attacks, 4 stages

## 5. Deployment shape

A single Windows laptop runs:
- MySQL 8 as a Windows service
- Neo4j Desktop (instance "CampusHelpdesk", bolt 7687)
- Ollama, with qwen2.5:3b, embeddinggemma and optionally qwen3:4b
- uvicorn for the API on :8000
- Streamlit for the UI on :8501

Everything binds to localhost. See `deployment_guide.md`.
