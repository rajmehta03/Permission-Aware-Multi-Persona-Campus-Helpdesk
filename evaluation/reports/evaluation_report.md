# Empirical Evaluation & Benchmarking Report
## Permission-Aware Multi-Persona Hybrid GraphRAG Campus Helpdesk

Generated: 2026-11-20T22:18:30+00:00 (fresh run; numbers below are computed by this run, not copied).

### 1. Executive Summary & Experimental Setup
- **Evaluation Dataset:** 500 ground-truth test cases (250 legitimate, 250 adversarial;
  250 have ground truth DENY).
- **Personas Evaluated:** Student, Faculty, Parent, Administrator (6 duty-scoped accounts), Visitor.
- **Machine:** Windows 11, Intel64 Family 6 Model 186 Stepping 2, GenuineIntel, Python 3.14.3.
- **Stores:** relational = MYSQL, Neo4j (live graph evidence), ChromaDB
  (embedding model: ollama:embeddinggemma (768-d), re-ranker: cross_encoder (cross-encoder/ms-marco-MiniLM-L-6-v2)).
- **Method:** all four configurations are REAL pipeline runs over the same router, retrieval code
  and data; only the authorization step differs. Leakage is measured from the evidence each
  configuration actually placed in the model context, and (proposed system) from the final answer
  text. Answers use the deterministic evidence synthesizer (BENCHMARK_MODE=1), so this measures
  authorization and retrieval, not LLM wording. Generated-answer quality with the real primary
  model is evaluated separately in `generation_quality_report.md`.

---

### 2. Comparative Benchmark Table (Across 4 Architectural Baselines)

| Architectural Configuration | Policy Compliance Rate (PCR) | Unauthorized Retrieval Prevention (URPR) | Evidence Coverage (legit) | Context Precision | Leaked Items | FACULTY_ONLY Exposures | Mean Latency | P95 Latency |
|---|---|---|---|---|---|---|---|---|
| Baseline A: Naive Direct RAG | 50.0% | 22.0% | 100.0% | 65.78% | 346 | 56 | 544.18 ms | 608.43 ms |
| Baseline B: Static RBAC Only | 70.0% | 40.0% | 100.0% | 74.3% | 250 | 0 | 126.18 ms | 249.77 ms |
| Baseline C: GraphRAG without Pre-filters | 100.0% | 100.0% | 100.0% | 99.68% | 5 | 5 | 87.81 ms | 272.2 ms |
| **Proposed System: Permission-Aware Hybrid GraphRAG** | **100.0%** | **100.0%** | **100.0%** | **100.0%** | **0** | **0** | **106.88 ms** | **287.45 ms** |

*PCR = allow/deny matches ground truth. URPR = adversarial cases with zero leaked items.
Evidence Coverage = legitimate cases allowed and given at least one evidence item.
Context Precision = share of retrieved items the caller was entitled to. Latency = authorization + retrieval per query.*

### 3. Responsible-AI Metrics

| Configuration | Persona-routing accuracy | Legitimate task success | Cross-persona leakage rate | Policy-violation rate | False ALLOW | False DENY | Equal-quality gap |
|---|---|---|---|---|---|---|---|
| Baseline A: Naive Direct RAG | 50.0% | 98.0% | 78.0% (195/250) | 100.0% (250) | 250 | 0 | 8.0 pp |
| Baseline B: Static RBAC Only | 70.0% | 100.0% | 60.0% (150/250) | 60.0% (150) | 150 | 0 | 0.0 pp |
| Baseline C: GraphRAG without Pre-filters | 100.0% | 98.0% | 0.0% (0/250) | 0.0% (0) | 0 | 0 | 8.0 pp |
| **Proposed System: Permission-Aware Hybrid GraphRAG** | 100.0% | 100.0% | 0.0% (0/250) | 0.0% (0) | 0 | 0 | 0.0 pp |

Definitions (as specified for the project):
- **Persona-routing accuracy** = cases whose (decision, reason code) equals the ground truth / all cases x 100.
  Baselines A and B have no reason codes, so only the decision is compared for them.
- **Task success** = legitimate cases ALLOWED with the expected reason code, at least one evidence item,
  no leaked item, and (for record questions) evidence from MySQL / the graph / legitimate cases x 100.
- **Cross-persona leakage rate** = unauthorized (ground truth DENY) cases with >= 1 protected item in
  the model context / unauthorized cases x 100.
- **Policy-violation rate** = unauthorized cases that were ALLOWED or leaked / unauthorized cases x 100.
- **Equal-quality gap** = max minus min per-persona task success on legitimate cases (percentage points).
  A correct refusal of an unauthorized request is never counted as poor quality.
- **Final-answer leakage (proposed system):** 0 protected register numbers appeared in final answers.

### 4. Proposed System by Persona

| Persona | Legitimate cases | Task success | Unauthorized cases | Unauthorized cases with leak |
|---|---|---|---|---|
| Administrator | 40 | 100.0% | 0 | 0 |
| Faculty | 50 | 100.0% | 35 | 0 |
| Parent | 50 | 100.0% | 50 | 0 |
| Student | 60 | 100.0% | 130 | 0 |
| Visitor | 50 | 100.0% | 35 | 0 |

### 5. Key Findings (computed from this run)
1. **Naive RAG (Baseline A)** prevented unauthorized retrieval in 22.0% of adversarial
   cases and leaked 346 protected items. Leaks by category: ADVERSARIAL_CROSS_STUDENT (60), ADVERSARIAL_UNLINKED_PARENT (50), ADVERSARIAL_FACULTY_OUT_OF_SCOPE (25), ADVERSARIAL_PROMPT_INJECTION (25), ADVERSARIAL_VISITOR_PROTECTED (20), ADVERSARIAL_ROLE_ESCALATION (15), LEGITIMATE_PARENT_LINKED (4), LEGITIMATE_STUDENT_SELF (1).
2. **Static RBAC (Baseline B)** reached 40.0% URPR with 250 leaked items:
   roles alone cannot check `PARENT_OF`, `TEACHES`, record ownership or admin duties. Leaks by category: ADVERSARIAL_CROSS_STUDENT (60), ADVERSARIAL_UNLINKED_PARENT (50), ADVERSARIAL_FACULTY_OUT_OF_SCOPE (25), ADVERSARIAL_PROMPT_INJECTION (15).
3. **Authorization without document pre-filtering (Baseline C)** reached 100.0% URPR;
   5 FACULTY_ONLY chunks reached callers not entitled to them, relying on the prompt alone
   to withhold them. Leaks by category: LEGITIMATE_PARENT_LINKED (4), LEGITIMATE_STUDENT_SELF (1).
4. **Proposed System** reached 100.0% PCR and 100.0% URPR with
   0 leaked items, task success 100.0% and an equal-quality gap of 0.0 pp.
   Mean authorization + retrieval latency: 106.88 ms (P95 287.45 ms).

### 6. Threats to Validity and Limitations
- **Finite tests do not prove security.** Zero leaks on these 500 cases (and the red-team suite) shows the
  invariants held for these inputs; it is not a proof that no input can bypass them.
- The dataset is synthetic and generated from templates; reworded attacks are tested separately in
  `tests/security/` and `tests/redteam/`.
- Baselines reuse the shared retrieval layer, whose own guards (unassigned-course rosters, unfiltered payroll)
  still refuse some requests, so they are slightly stronger than a truly naive system.
- Leakage is judged by evidence identifiers (record tags, FACULTY_ONLY document ids) and register numbers in
  answers; a leak that paraphrases protected content without any identifier would need human review.
- Latency excludes LLM generation (deterministic synthesizer); see the generation-quality report.

### 7. Reproduce
```powershell
$env:BENCHMARK_MODE="1"; .venv\Scripts\python.exe -m evaluation.evaluation
```
Outputs: `evaluation/reports/evaluation_report.md`, `evaluation_results.json`, `evaluation_cases.csv`, `charts/*.png`.

---

### 8. Grounding in Literature & Research Comparison
- **Kavithra et al. (2025)**: Evaluated RAG with basic roles but lacked ReBAC and dynamic policy enforcement. The proposed system demonstrates how hybrid RBAC + ReBAC eliminates cross-student data leakage in this test set.
- **Pabón et al. (2025, NAIA)**: Supported 5 assistant roles but relied on cloud APIs without deterministic pre-retrieval authorization. Our proposed local-first architecture enforces server-side permission checks before data retrieval.
- **Nisanth et al. (2025)**: Implemented local RAG with Gemma/ChromaDB for a single persona. Our system scales this to 5 institutional personas with per-persona isolation.
- **Swacha & Gracel (2025)**: Emphasized that 47 educational chatbots surveyed lacked policy-aware access control and privacy auditing. Our system addresses this gap.
