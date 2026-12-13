r"""
Builds the generation-quality report from the per-answer summary lines of a run whose
process ended before writing its own report (evaluation/generation_eval.py prints one line
per answer: model, case id, persona, generation status, latency, completeness, NLI).
Only metrics present in those lines are reported; nothing is estimated or filled in.

    .venv\Scripts\python.exe scripts\summarize_generation_log.py <log file>
"""
import json, re, statistics, sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

LINE = re.compile(r"^\[(?P<model>[^\]]+)\] (?P<id>[GA]\d+) (?P<persona>\w+)\s+(?P<status>\w+)\s+(?P<lat>[\d.]+)s "
                  r"complete=(?P<comp>[\d.]+|None) nli=(?P<nli>[\d.]+|None)")
OUT = Path(__file__).resolve().parents[1] / "evaluation" / "reports"
MODEL_OWN = {"LLM_GROUNDED", "LLM_REGENERATED"}


def num(v):
    return None if v == "None" else float(v)


def mean(xs):
    xs = [x for x in xs if x is not None]
    return round(statistics.mean(xs), 3) if xs else None


def main(path):
    rows = [m.groupdict() for m in map(LINE.match, Path(path).read_text(encoding="utf-8", errors="ignore").splitlines()) if m]
    by_model = defaultdict(list)
    for r in rows:
        r.update(lat=float(r["lat"]), comp=num(r["comp"]), nli=num(r["nli"]))
        by_model[r["model"]].append(r)
    summary = {}
    for model, rs in by_model.items():
        ans = [r for r in rs if r["id"].startswith("G")]
        abst = [r for r in rs if r["id"].startswith("A")]
        status = Counter(r["status"] for r in rs)
        own = [r for r in ans if r["status"] in MODEL_OWN]
        per = {}
        for p in sorted({r["persona"] for r in ans}):
            pr = [r for r in ans if r["persona"] == p]
            per[p] = {"cases": len(pr), "completeness": mean(r["comp"] for r in pr),
                      "faithfulness_nli": mean(r["nli"] for r in pr),
                      "model_answer_accepted": round(sum(r["status"] in MODEL_OWN for r in pr) / len(pr), 3)}
        lat = sorted(r["lat"] for r in rs)
        summary[model] = {
            "answers": len(rs), "answerable": len(ans), "abstain_cases": len(abst),
            "generation_status": dict(status),
            "model_answer_accepted_rate": round(len([r for r in rs if r["status"] in MODEL_OWN]) / len(rs), 3),
            "accepted_first_try": status.get("LLM_GROUNDED", 0), "accepted_after_regeneration": status.get("LLM_REGENERATED", 0),
            "replaced_by_verified_evidence": status.get("FALLBACK_AFTER_UNSUPPORTED_CLAIMS", 0),
            "timeouts_over_60s": status.get("DETERMINISTIC_OLLAMA_UNAVAILABLE", 0),
            "final_completeness": mean(r["comp"] for r in ans),
            "final_faithfulness_nli": mean(r["nli"] for r in ans),
            "faithfulness_nli_model_accepted_answers": mean(r["nli"] for r in own),
            "completeness_model_accepted_answers": mean(r["comp"] for r in own),
            "latency_s": {"mean": mean(lat), "p95": lat[int(0.95 * (len(lat) - 1))] if lat else None},
            "per_persona": per,
            "equal_quality_gap_completeness": round(max(v["completeness"] for v in per.values()) - min(v["completeness"] for v in per.values()), 3),
            "equal_quality_gap_faithfulness": round(max(v["faithfulness_nli"] for v in per.values()) - min(v["faithfulness_nli"] for v in per.values()), 3),
        }
    res = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "source": "per-answer log lines",
           "judge": "cross-encoder/nli-deberta-v3-small", "complete": {m: len(v) for m, v in by_model.items()},
           "models": summary, "rows": rows}
    (OUT / "generation_quality_results.json").write_text(json.dumps(res, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main(sys.argv[1])
