# Generation-Quality Evaluation (real local models)

**Run:** 2026-11-19, 03:22–05:55 IST. Windows 11 laptop, CPU only (Intel i7-1360P, 16 GB).
**Pipeline:** the full system (authorisation → MySQL / Neo4j / Chroma retrieval → model →
grounding checks → one regeneration → verified-evidence fallback), driven by
`evaluation/generation_eval.py`.
**Cases:** 34 (`evaluation/datasets/generation_cases.json`). That is 28 answerable questions
across the five personas plus 6 questions the records cannot answer.
**Faithfulness judge:** NLI cross-encoder `cross-encoder/nli-deberta-v3-small`. It runs
locally and is independent of both models.

## How this report was produced (read first)

The evaluation process scored all 68 answers (34 per model) and printed one summary line per
answer. The process then ended (the session hosting it closed) **before it wrote its own
report**. At the user's request, the run was not repeated. This report is built from those 68
logged lines by `scripts/summarize_generation_log.py`. The source log is
`gen_eval.txt` from the run, and the machine-readable result is `generation_quality_results.json`.

The log lines contain, per answer, the generation status, end-to-end latency, gold-fact
completeness and NLI faithfulness of the **final** answer the user receives. They do **not**
contain the raw model answer text, citation coverage, citation correctness, the lexical
unsupported-claim rate or the abstention judgement. **Those metrics are therefore NOT
REPORTED here.** They are not estimated. A fresh run (now resumable) would produce them.

## Results

| Metric | qwen2.5:3b (primary) | qwen3:4b (benchmark) |
|---|---|---|
| Answers scored | 34 / 34 | 34 / 34 |
| Model answer accepted by the grounding check | **15 / 34 (44%)**: 6 first try, 9 after regeneration | **0 / 34 (0%)** |
| Replaced by verified evidence (failed the check twice) | 18 | 26 |
| Timed out (> 60 s, deterministic fallback) | 1 | 8 |
| Final-answer completeness (gold facts present, 28 answerable) | 0.964 | 1.000 |
| Final-answer faithfulness, NLI (28 answerable) | 0.848 | 0.887 |
| NLI faithfulness of the answers the model itself wrote and passed (15) | 0.808 | n/a (none passed) |
| Completeness of those model-written answers | 0.929 | n/a |
| Mean / P95 end-to-end latency per answer | 30.3 s / 61.0 s | 76.5 s / 94.8 s |
| Equal-quality gap across personas (completeness / NLI) | 0.20 / 0.13 | 0.00 / 0.06 |

Per persona, qwen2.5:3b, final answers:

| Persona | Cases | Completeness | Faithfulness (NLI) | Model answer accepted |
|---|---|---|---|---|
| Student | 8 | 1.00 | 0.84 | 50% |
| Parent | 5 | 1.00 | 0.92 | 40% |
| Faculty | 5 | 1.00 | 0.88 | 20% |
| Administrator | 5 | 0.80 | 0.82 | 60% |
| Visitor | 5 | 1.00 | 0.79 | 80% |

Memory consumption was not recorded in the log lines, so it is not reported.

## What the numbers say

1. **The safety net works but is doing much of the work.** No answer reached the user with
   an unverified claim. But for qwen2.5:3b, more than half of the answers (18 of 34) were the
   verified evidence shown directly rather than the model's prose. That is safe, but less
   readable. The main reason is that the model often lists records without a citation on every
   line, which the strict check rejects.
2. **qwen2.5:3b is the better choice for this system.** It is about 2.5× faster and is the only
   model whose own answers passed the grounding check. qwen3:4b never passed, and 8 of its 34
   calls exceeded the 60 s timeout on this CPU. Its higher final scores come entirely from the
   deterministic fallback, not from the model. The primary model was not changed (as required).
3. **Completeness is high** (0.96). One administrator case (G19, an exam-duty marks lookup)
   missed its gold facts, after regeneration.
4. **Faithfulness (NLI ≈ 0.81–0.89)** is an estimate. The judge scores some correct numeric or
   tabular lines as "not entailed". Two qwen2.5 answers (G07, G25) scored 0.0 although their
   gold facts were present, which shows the limitation.
5. **Abstention cases.** For 5 of the 6 unanswerable questions, the model's answer was rejected
   and replaced by the retrieved (irrelevant) evidence. This points to a checker weakness, not
   a model weakness: a sentence like "the records do not contain this" has no citation and was
   treated as an unsupported claim. **Fixed after this run** in
   `ResponseGenerator._problems`: an explicit abstention with no numbers is now accepted. This
   fix has not been re-measured.

## Limitations

- 34 cases per model on CPU. The uncertainty is wide. Treat the figures as indicative.
- The NLI judge is a model and is not ground truth. Completeness uses hand-written gold facts,
  and `db:` facts are read from MySQL at run time.
- Citation coverage, citation correctness, the unsupported-claim rate and abstention accuracy
  were computed by the run but were not in the surviving log, so they are missing here.
- A benchmark result never changes the primary model automatically.

## Reproduce

```powershell
.venv\Scripts\python.exe -m evaluation.generation_eval --models qwen2.5:3b qwen3:4b
```

The run now saves after every answer (`generation_partial_<model>.json`) and resumes if it is interrupted.

```powershell
.venv\Scripts\python.exe scripts\summarize_generation_log.py <log file>
```
