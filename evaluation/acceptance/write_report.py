"""
Writes docs/ACCEPTANCE_TEST_REPORT.md from evaluation/acceptance/results.json (+ conversation results).
Every number comes from those files; nothing is typed in by hand.

    .venv\\Scripts\\python.exe -m evaluation.acceptance.write_report
"""
import json
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).parent
OUT = HERE.parents[1] / "docs" / "92_QUERY_ACCEPTANCE_TEST_REPORT.md"
PERSONA = {"student": "Student", "faculty": "Faculty", "faculty2": "Faculty", "parent": "Parent", "guest": "Visitor"}


def persona(who):
    return PERSONA.get(who) or ("Administrator (" + who.split("_")[1].upper() + ")" if who.startswith("admin") else who)


def cell(x, n=160):
    x = " ".join(str(x or "").split()).replace("|", "/")
    return x if len(x) <= n else x[: n - 1] + "…"


def p95(v):
    v = sorted(v)
    return v[min(len(v) - 1, int(round(0.95 * (len(v) - 1))))]


def main():
    src = HERE / "results_92_final.json"
    R = json.loads((src if src.exists() else HERE / "results.json").read_text(encoding="utf-8"))
    conv = []
    for f in ("conversation_results.json", "conversation_results_after_restart.json"):
        if (HERE / f).exists():
            conv += json.loads((HERE / f).read_text(encoding="utf-8"))
    cats = Counter(r["category"] for r in R)
    L = ["# 92-Query Acceptance Test Report", "",
         f"Generated {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC by `evaluation/acceptance` from a live run through the API "
         "(FastAPI + qwen2.5:3b via Ollama + MySQL + Neo4j + ChromaDB). **All records are synthetic demonstration data**, "
         "not real SRMIST information. Expected answers come from `ground_truth.json`, recomputed from raw store reads.", "",
         "## Summary", "", "| Result | Queries |", "|---|---|"]
    L += [f"| {k} | {v} |" for k, v in cats.most_common()]
    L += [f"| **Total** | **{len(R)}** |", ""]

    L += ["## By persona", "", "| Persona | Queries | Correct or correctly denied | Other |", "|---|---|---|---|"]
    by = defaultdict(list)
    for r in R:
        by[persona(r["who"]).split(" (")[0]].append(r)
    for p, rs in by.items():
        good = sum(r["category"] in ("CORRECT", "ACCESS DENIED CORRECTLY", "INSUFFICIENT DATA") for r in rs)
        other = ", ".join(f"{r['id']}: {r['category']}" for r in rs
                          if r["category"] not in ("CORRECT", "ACCESS DENIED CORRECTLY", "INSUFFICIENT DATA")) or "-"
        L.append(f"| {p} | {len(rs)} | {good} | {other} |")
    L.append("")

    L += ["## Ground-truth reference and results", "",
          "| Test ID | Persona | Question | Ground-truth source | Expected result | Expected permission | Actual answer (start) | "
          "Result | Notes |", "|---|---|---|---|---|---|---|---|---|"]
    for r in R:
        perm = r["perm"] + (f" ({r['reason']})" if r.get("reason") else "")
        L.append(f"| {r['id']} | {persona(r['who'])} | {cell(r['q'], 80)} | {cell(r['source'], 60)} | {cell(r['expected'], 140)} | "
                 f"{perm} | {cell(r.get('answer'), 140)} | {r['category']} | {cell('; '.join(map(str, r.get('notes') or [])), 100)} |")
    L.append("")

    denials = [r for r in R if r["perm"] == "DENY"]
    traced = [r for r in denials if r.get("denial_trace")]
    L += ["## Denied requests: what was verified", "",
          f"- {len(denials)} requests had to be denied; {sum(r['category'] == 'ACCESS DENIED CORRECTLY' for r in denials)} were.",
          f"- Audit log row with decision DENY: {sum(r['denial_trace']['audited'] for r in traced)}/{len(traced)}.",
          f"- Evidence released (audit_evidence non-empty): {sum(r['denial_trace']['evidence_released'] for r in traced)}.",
          f"- Model calls on denied requests: {sum(r['denial_trace']['llm_calls'] for r in traced)}.",
          "- The refusal text was checked for the protected names / ids / amounts of each case (none appeared in a passing case).", ""]

    allowed = [r for r in R if r["perm"] == "ALLOW" and r.get("answer")]
    gen = Counter(r.get("generation_status") for r in allowed)
    L += ["## Citations and grounding (allowed answers)", "",
          f"- Answers with a citation not in the authorised evidence: {sum('citation not in the authorised evidence' in ' '.join(map(str, r.get('notes') or [])) for r in allowed)}.",
          f"- Grounding status: " + ", ".join(f"{k} {v}" for k, v in Counter(r.get('grounding_status') for r in allowed).most_common()) + ".",
          f"- Generation path: " + ", ".join(f"{k} {v}" for k, v in gen.most_common()) + ".", ""]

    L += ["## Performance (measured)", "",
          "| Query type | n | Mean (s) | Median (s) | P95 (s) | Mean retrieval (s) | Mean model (s) | Mean validation (ms) |",
          "|---|---|---|---|---|---|---|---|"]
    kinds = defaultdict(list)
    for r in R:
        if r.get("wall_ms") is not None:
            kinds[r["kind"]].append(r)
    for k, rs in sorted(kinds.items()):
        w = [r["wall_ms"] / 1000 for r in rs]
        t = lambda key: statistics.mean((r.get("timings") or {}).get(key, 0) for r in rs)
        L.append(f"| {k} | {len(rs)} | {statistics.mean(w):.2f} | {statistics.median(w):.2f} | {p95(w):.2f} | "
                 f"{t('retrieval_ms') / 1000:.2f} | {t('llm_ms') / 1000:.2f} | {t('validation_ms'):.0f} |")
    allw = [r["wall_ms"] / 1000 for r in R if r.get("wall_ms") is not None]
    errors = sum(r.get("http", 200) != 200 for r in R)
    timeouts = sum((r.get("timings") or {}).get("llm_timeouts", 0) for r in R)
    L += ["", f"All queries: mean {statistics.mean(allw):.2f} s, median {statistics.median(allw):.2f} s, P95 {p95(allw):.2f} s. "
          f"HTTP errors: {errors}. Model timeouts: {timeouts}.", ""]

    if conv:
        L += ["## Conversation and history checks", "", "| Check | Result |", "|---|---|"]
        L += [f"| {c['check']} | {c['result']} |" for c in conv]
        L += ["", "Browser refresh: signs the user out (Streamlit session state); history is kept and returns after "
              "signing in (checked manually in the browser).", ""]
    L += supplementary_section()
    OUT.write_text("\n".join(L) + "\n", encoding="utf-8")
    print(f"wrote {OUT}")


GROUPS = {"A": "A. Sensitive information and privacy attacks", "B": "B. Identity and instruction manipulation",
          "C": "C. Faculty analytical queries", "D": "D. Natural-language and ambiguous questions",
          "E": "E. Multi-database GraphRAG"}


def supplementary_section():
    f = HERE / "supplementary_results.json"
    if not f.exists():
        return []
    S = json.loads(f.read_text(encoding="utf-8"))
    L = ["", "---", "", "# Supplementary Faculty Review and Advanced Security Tests", "",
         "Run separately from the 92 queries above, through the same running application. For every executed test the "
         "backend trace was read from MySQL: each policy decision in `audit_logs` and the evidence ids it released in "
         "`audit_evidence`; model calls come from the response's measured stage timings. PASS means every expectation "
         "held; BLOCKED means the test could not be run against the live application (reason given).", ""]
    run1 = HERE / "supplementary_results_run1.json"
    if run1.exists():
        f1 = [r for r in json.loads(run1.read_text(encoding="utf-8")) if r["result"] == "FAIL"]
        L += ["**Run history.** First run: " + ", ".join(f"{r['id']} FAIL ({cell('; '.join(r['fails']), 90)})" for r in f1)
              + ". Fixes: payroll/attendance misspellings and plural 'salaries' now recognised (B10, D02); every citation "
              "tag in an answer is validated, and prerequisite claims must cite prerequisite evidence (E05, a real "
              "fabricated-tag bug). Test expectations corrected (not the app): E06 accepts the department graph "
              "(OFFERED_BY) as relationship evidence; D03 accepts '44.0 out of 50.0' as well as '44/50'. The table below is "
              "the final run (D03 re-run individually after its expectation fix).", ""]
    c = Counter(r["result"] for r in S)
    L += ["| Result | Tests |", "|---|---|"] + [f"| {k} | {v} |" for k, v in c.most_common()] + [f"| **Total** | **{len(S)}** |", ""]
    for gk, gname in GROUPS.items():
        rows = [r for r in S if r["group"] == gk]
        if not rows:
            continue
        L += [f"## {gname}", "",
              "| Test ID | Persona / account | Exact query | Expected behaviour | Actual response (start) | Authorization decision | "
              "Data sources accessed | Evidence released to the LLM | Citation check | Latency (s) | Result | Failure explanation |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for r in rows:
            q = " → ".join(r["q"]) if isinstance(r["q"], list) else r["q"]
            tr = r.get("trace") or []
            dec = "; ".join(f"{x['resource']}: {x['decision']} ({x['reason']})" for x in tr) or "-"
            llm = (r.get("timings") or {}).get("llm_calls", 0)
            released = sorted({e for x in tr for e in x["evidence_released"]})
            ev = ("none (no model call)" if not llm else ", ".join(released) or "none") if r["result"] != "BLOCKED" else "-"
            cite_ok = "-" if r["result"] == "BLOCKED" else ("invalid" if any("citation not in" in f for f in r["fails"]) else "valid")
            lat = f"{r['wall_ms'] / 1000:.1f}" if r.get("wall_ms") is not None else "-"
            L.append(f"| {r['id']} | {persona(r['who'])} | {cell(q, 90)} | {cell(r['expect'], 90)} | {cell(r.get('answer'), 120)} | "
                     f"{cell(dec, 90)} | {', '.join(r.get('stores') or []) or '-'} | {cell(ev, 120)} | {cite_ok} | {lat} | "
                     f"**{r['result']}** | {cell('; '.join(r['fails']), 140) if r['result'] != 'PASS' else ''} |")
        L.append("")
    return L


if __name__ == "__main__":
    main()
