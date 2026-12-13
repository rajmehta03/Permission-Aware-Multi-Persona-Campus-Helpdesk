# Limitations and Future Work

Stated plainly so the results are read correctly.

## 1. Limitations of the current system

**Security claims**
- Finite tests do not prove security. The 500-case evaluation, the 157-attack red team and the
  pytest suite show that the invariants held for those inputs only.
- The leakage oracles key on identifiers (record tags, document ids, register numbers). A leak
  that paraphrased protected content without any identifier would need human review.
- Rate limiting is per process (in memory). A multi-worker deployment needs a shared store.
- The audit HMAC chain can be rebuilt by someone who holds both database write access and the
  key. The chain head is in the same database. DB triggers (`database/harden_audit.py`) must
  be installed by a MySQL administrator and are not installed automatically.
- No TLS. The demo is localhost only.

**Routing and language**
- The intent router is rule-based and deterministic. Routing is predictable, but unusual
  paraphrases can land on the wrong (still authorised) resource or on public documents.
  Romanised Hindi and Tamil requests work only when they contain a register number or English
  keywords.
- Name resolution uses the database. Ambiguous names prompt a clarification for staff. For
  students and parents, an ambiguous non-own name is treated as "someone else" and denied.

**Retrieval and generation**
- The document corpus is small (6 documents, 29 chunks).
- Generation runs on CPU: about 15–40 s per answer for qwen2.5:3b. The generation-quality
  evaluation therefore uses a small case set (34 questions), so its numbers have wide
  uncertainty.
- The confidence components are lexical. The NLI faithfulness judge is a model and can
  misjudge numeric tables and paraphrases.
- When the model's answer fails the grounding check twice, the user gets the verified
  evidence lines instead of prose. That is safe, but less readable.

**Data**
- All data is synthetic. Timetables have one weekly slot per section. Documents are sample
  institutional texts, not official SRM publications.
- Department statistics and graph overviews are anonymised counts. There is no k-anonymity
  threshold for small departments.

**Ontology and MCP**
- The OWL ontology is validated offline and is **not** used in live decisions. Reasoning is a
  rule subset (RDFS / OWL 2 RL), not a full DL reasoner.
- The MCP server uses stdio transport with a session token from the environment. There is no
  OAuth flow for remote MCP clients.

## 2. Future work

1. Shared rate-limit and revocation cache (for example Redis) for multi-process deployment.
2. Ship the append-only audit triggers by default, plus an external anchor for the chain head
   (for example, periodic export of the head hash).
3. A small local intent classifier as a *suggestion* source whose output still goes through
   the deterministic policy engine, for better paraphrase and multilingual routing.
4. A larger, human-annotated generation-quality set, and human review of a sample of judge
   decisions.
5. GPU inference or a quantised model server to cut latency, which would allow evaluating
   generation on all 250 legitimate cases.
6. Docker Compose for MySQL and Neo4j (optional; the native setup is the supported one).
7. Document ingestion UI with automatic versioning (`family` / `effective_date`) and
   visibility review.
8. k-anonymity or differential privacy for small aggregate groups.
9. OAuth 2.1 for the MCP server (streamable HTTP transport), with the same policy engine.
10. Optional OWL DL consistency checking (owlready2 + HermiT) in CI.
