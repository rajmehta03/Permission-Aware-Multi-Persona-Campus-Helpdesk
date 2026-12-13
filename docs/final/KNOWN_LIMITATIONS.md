# Known Limitations

As of 2026-11-21. None of these is a known security or data-isolation failure; each is documented so
that the faculty review sees the real behaviour.

| # | Limitation | Effect | Severity |
|---|---|---|---|
| 1 | qwen2.5:3b answers fail the strict claim checks about 1 time in 4–5 | The verified records are shown instead of model prose, labelled VERIFIED_RECORD_FALLBACK (correct values, less natural wording) | Medium (quality) |
| 2 | CPU-only inference (Intel Iris Xe, no CUDA GPU) | Model answers take a median of about 20 s (P95 about 48 s); a cold start after a long idle period adds time; requests time out after 180 s and then show verified records | Medium (latency) |
| 3 | The claim checker is lexical | It checks numbers, named people, course codes, register numbers, row and heading subjects, but cannot fully verify paraphrases (e.g. which of two numbers on one row belongs to which test) | Medium |
| 4 | The intent router is rule-based | Unusual phrasings can still route to public documents (safe, but less useful); common misspellings are normalised | Low–medium |
| 5 | A browser refresh signs the user out | Streamlit keeps the session in memory; history is kept and returns after signing in | Low |
| 6 | MySQL failure was not tested live | Stopping the MySQL Windows service needs administrator rights | Not tested |
| 7 | Indirect prompt injection was tested with an injected test chunk, not a real corpus document | The approved corpus contains no such document | Partially tested |
| 8 | Synthetic data is uniform (same marks per student in every course) | Weak test of per-course reasoning | Low |
| 9 | Faculty joining dates are not stored | Such questions return NO_DATA (by design, never invented) | By design |
| 10 | Administrator person-level records need one named person per request | "Students below 75%" for an ACADEMIC admin asks for a named student | By design |
| 11 | Rate limits and the token deny-list are per process | A multi-process deployment would need a shared store | Low (local demo) |
| 12 | Governance statistics include automated test traffic | Test runs write real audit rows | Low |
| 13 | Occasional model wording slips | e.g. "SRM Ins" instead of the full institute name in one answer | Low |
