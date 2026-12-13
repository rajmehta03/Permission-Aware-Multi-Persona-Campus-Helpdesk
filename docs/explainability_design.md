# Explainability Design

Every chat response carries an `explanation` object (`backend/agents/explainability.py`).
The Streamlit chat shows it under "Why this answer?". The governance dashboard shows recent
ones. The four elements the faculty planning report asked for map as follows:

| Requirement | Where |
|---|---|
| Retrieval evidence | `retrieved_sources` (citation, store, source id, title, score, rank, graph paths, timestamp), `citation_ids` |
| Confidence information | `confidence` (four separate components with defined meaning; see below) |
| Policy justification | `policy_decision`, `reason_code`, `policy_reason` (plain language), `authorized_scope`, `relationship_verification`, `denied_parts` |
| Traceability | `decision_id`, `decision_ids` (one per part), `answer_model`, `generation_status`, `grounding_status`, `response_timestamp`, plus the audit row and `response_traces` row |

## 1. Explanation fields

`decision_id`, `decision_ids`, `authenticated_persona`, `requested_resource`, `policy_decision`,
`policy_reason`, `reason_code`, `authorized_scope`, `relationship_verification`, `denied_parts`,
`retrieved_sources`, `citation_ids`, `retrieval_scores`, `answer_model`, `generation_status`,
`grounding_status`, `claims`, `confidence`, `notes`, `response_timestamp`.

Denials show the reason in plain language (for example "No verified parent link exists for the
requested student."). They never show another person's data or internal predicates.

## 2. Claim-to-evidence validation

1. The answer is split into factual sentences and bullet lines. Headers, questions and
   disclaimers are dropped.
2. **Citation presence.** The sentence carries a `[TAG#id]`.
3. **Citation validity.** Every tag names evidence that was actually supplied. Invented tags
   are flagged.
4. **Citation-to-source match.** Every number in the sentence must appear in the cited
   evidence, and at least 50% of its content words must occur there. If the sentence has no
   citation, it is checked against all supplied evidence.
5. **Unsupported claims and missing evidence.** These give `grounding_status` UNGROUNDED or
   PARTIALLY_GROUNDED. NO_EVIDENCE is also possible.

Handling: if the model's answer has invalid citations, unsupported sentences, or mostly
uncited sentences, it is regenerated once with the problems listed and the allowed tags
spelled out. If it still fails, the user receives the verified evidence lines themselves with
a transparent note (`FALLBACK_AFTER_UNSUPPORTED_CLAIMS`). Citations are never invented by the
system.

## 3. Confidence (defined, not invented)

| Component | Definition |
|---|---|
| retrieval_relevance | mean cosine similarity (embeddinggemma) of the document evidence. Keyed MySQL/Neo4j lookups are exact matches on the authorised subject and are counted separately as `structured_lookups` |
| evidence_coverage | allowed request parts that received evidence / allowed parts |
| citation_coverage | factual sentences with ≥1 valid citation / factual sentences |
| grounding_score | factual sentences supported by their cited evidence / factual sentences |
| overall | **min**(evidence_coverage, citation_coverage, grounding_score); HIGH ≥ 0.8, MEDIUM ≥ 0.5, else LOW |

Limitations, stated in the UI and in the object: these are lexical checks. A high score means
the answer restates authorised evidence, not that it is factually true. Cosine similarity
measures topical relevance only. Paraphrases with few shared words can be under-credited. The
generation evaluation reports an NLI-based faithfulness score as an independent signal.

## 4. Generation and grounding statuses

| generation_status | Meaning |
|---|---|
| DENIED_NO_GENERATION | policy denied; no model call |
| ABSTAINED_NO_EVIDENCE | allowed but nothing relevant authorised; no model call |
| LLM_GROUNDED | the model's first answer passed the checks |
| LLM_REGENERATED | the second, stricter answer passed |
| FALLBACK_AFTER_UNSUPPORTED_CLAIMS | both answers failed; verified evidence shown instead |
| DETERMINISTIC_OLLAMA_UNAVAILABLE | model offline; verified evidence shown (authorised requests only) |
| DETERMINISTIC_BENCHMARK | security benchmark mode |
| CLARIFICATION | ambiguous target; the user is asked to clarify |

`grounding_status` values: GROUNDED, GROUNDED_MISSING_CITATIONS, PARTIALLY_GROUNDED,
UNGROUNDED, NO_EVIDENCE, NO_FACTUAL_CLAIMS, NOT_APPLICABLE.

Tests: `tests/explainability/test_explainability.py` (14 tests covering checks, confidence,
regeneration, fallback, abstention, outage, traces and follow-up memory).
