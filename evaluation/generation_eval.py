"""
Generation-quality evaluation with the REAL local model (separate from the 500-case
security evaluation, which uses the deterministic synthesizer).

For each case in evaluation/datasets/generation_cases.json the full pipeline runs
(authorisation -> retrieval -> generation with OLLAMA_DEFAULT_MODEL -> grounding checks)
and the following are measured against the AUTHORISED evidence of that request:

  citation_coverage     factual sentences with >= 1 valid citation / factual sentences
  citation_correctness  valid citation tags / all citation tags written by the model
  grounded_rate         answers whose grounding status is GROUNDED*
  unsupported_rate      lexically unsupported sentences / factual sentences
  faithfulness_nli      sentences entailed by the evidence / factual sentences, judged by an
                        NLI cross-encoder (cross-encoder/nli-deberta-v3-small): a sentence
                        counts as faithful if P(entailment) >= 0.5 against any evidence line
                        or whole evidence item. Independent of the generating model.
  completeness          gold facts present in the answer / gold facts (facts prefixed "db:"
                        are read from MySQL at run time, so they are not circular)
  abstention_accuracy   "abstain" cases whose answer declines for lack of evidence
  latency               end-to-end seconds per answer

Both the RAW first model answer and the FINAL pipeline output (after regeneration or
fallback) are scored, so the model's own quality is not hidden by the safety net.
The NLI judge is a model too: its score is an estimate, not ground truth.

    .venv\\Scripts\\python.exe -m evaluation.generation_eval                      # primary model
    .venv\\Scripts\\python.exe -m evaluation.generation_eval --models qwen2.5:3b qwen3:4b
"""
import argparse
import json
import os
import platform
import re
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

BASE_DIR = str(Path(__file__).resolve().parent.parent)
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

import httpx  # noqa: E402

from backend.core.config import settings  # noqa: E402
from backend.agents import explainability as xai  # noqa: E402
from backend.agents.orchestrator import AgentOrchestrator  # noqa: E402
from backend.agents.response_generator import ResponseGenerator  # noqa: E402
from backend.agents import context_aggregator as ca  # noqa: E402
from backend.database.connection import SessionLocal  # noqa: E402
from backend.database.repository import CampusRepository  # noqa: E402
from evaluation.evaluation import EvaluationHarness  # noqa: E402

CASES_PATH = os.path.join(os.path.dirname(__file__), "datasets", "generation_cases.json")
REPORT_DIR = os.path.join(os.path.dirname(__file__), "reports")
ABSTAIN_RE = re.compile(r"(do(es)? not (contain|include|have|mention|specify|provide)|not (available|mentioned|"
                        r"specified|provided|found|included|listed)|no (information|record|details|data)|cannot "
                        r"(answer|find|provide)|unable to|isn't (available|mentioned)|not able to)", re.I)
NLI_MODEL = "cross-encoder/nli-deberta-v3-small"


class NliJudge:
    _model = None

    @classmethod
    def get(cls):
        if cls._model is None:
            os.environ.setdefault("HF_HUB_OFFLINE", "1")
            from sentence_transformers import CrossEncoder
            cls._model = CrossEncoder(NLI_MODEL)
            labels = {v.lower(): int(k) for k, v in cls._model.model.config.id2label.items()}
            cls._entail = labels["entailment"]
        return cls._model

    @classmethod
    def entailment(cls, premises: List[str], hypothesis: str) -> float:
        m = cls.get()
        if not premises:
            return 0.0
        probs = m.predict([(p[:1500], hypothesis) for p in premises], apply_softmax=True)
        return float(max(row[cls._entail] for row in probs))


def gold_facts(case: Dict[str, Any], user) -> List[str]:
    """Expands "db:" facts from MySQL (independent of the pipeline's own evidence)."""
    out = []
    with SessionLocal() as db:
        for f in case["facts"]:
            if not f.startswith("db:"):
                out.append(f)
                continue
            parts = f.split(":")
            kind, sid = parts[1], (parts[2] if len(parts) > 2 else (user.student_id or "RA2611003010001"))
            if kind == "attendance_pct":
                out.append(f"{CampusRepository.get_student_attendance_summary(db, sid)['attendance_percentage']}")
            elif kind == "fee_due":
                due = sum(x["balance_due"] for x in CampusRepository.get_student_fees_status(db, sid))
                out.append(f"{due:,.0f}" if due else "0")
            elif kind == "mark_courses":
                codes = sorted({m["course_id"].replace("18", "", 1) for m in CampusRepository.get_student_marks_report(db, sid)})
                out.extend(codes[:2])
    return out


def _norm(s: str) -> str:
    return re.sub(r"[,\s]", "", s.lower()).replace("rs.", "")


def fact_present(fact: str, answer: str) -> bool:
    a = _norm(answer)
    f = _norm(fact)
    if f in a:
        return True
    try:  # numeric tolerance: 82.5 vs 82.50, 125000 vs 1,25,000
        v = float(f)
        return any(abs(float(n) - v) < 0.01 for n in re.findall(r"\d+(?:\.\d+)?", a))
    except ValueError:
        return False


def score_answer(answer: str, evidence, facts: List[str], case_type: str) -> Dict[str, Any]:
    claims = xai.check_claims(answer, evidence)
    tags = xai.TAG_RE.findall(answer)
    valid_tags = {e.citation_tag for e in evidence}
    premises = []
    for e in evidence:
        premises.append(f"{e.title}. {e.content}")
        premises.extend(ln.strip() for ln in e.content.splitlines() if len(ln.strip()) > 15)
    nli = [NliJudge.entailment(premises, xai.TAG_RE.sub("", c.text).strip()) for c in claims]
    n = len(claims)
    abstained = bool(ABSTAIN_RE.search(answer))
    return {
        "claims": n,
        "citation_coverage": (sum(1 for c in claims if c.citations) / n) if n else None,
        "citation_correctness": (sum(1 for t in tags if t in valid_tags) / len(tags)) if tags else None,
        "grounded": xai.grounding_status(claims, bool(evidence)).startswith("GROUNDED"),
        "unsupported_rate": (sum(1 for c in claims if not c.supported) / n) if n else 0.0,
        "faithfulness_nli": (sum(1 for p in nli if p >= 0.5) / n) if n else None,
        "mean_entailment": (sum(nli) / n) if n else None,
        "completeness": (sum(fact_present(f, answer) for f in facts) / len(facts)) if facts else None,
        "abstained": abstained,
        "abstention_correct": abstained if case_type == "abstain" else None,
    }


def ollama_memory(model: str) -> Optional[Dict[str, Any]]:
    try:
        r = httpx.get(f"{settings.OLLAMA_BASE_URL}/api/ps", timeout=5).json()
        for m in r.get("models", []):
            if m.get("name", "").startswith(model.split(":")[0]) and model.split(":")[-1] in m.get("name", ""):
                return {"size_bytes": m.get("size"), "size_vram_bytes": m.get("size_vram")}
    except Exception:
        return None
    return None


def model_available(model: str) -> bool:
    try:
        tags = httpx.get(f"{settings.OLLAMA_BASE_URL}/api/tags", timeout=5).json().get("models", [])
        return any(t.get("name") in (model, f"{model}:latest") for t in tags)
    except Exception:
        return False


def run_model(model: str, cases: List[Dict[str, Any]]) -> Dict[str, Any]:
    os.environ.pop("BENCHMARK_MODE", None)
    original_model = settings.OLLAMA_DEFAULT_MODEL
    settings.OLLAMA_DEFAULT_MODEL = model
    raw_calls: List[Optional[str]] = []
    real_call = ResponseGenerator._call_ollama.__func__

    def recording(cls, prompt, system=None, max_tokens=256, model=None):
        out = real_call(cls, prompt, system, max_tokens, model)
        raw_calls.append(out)
        return out

    ResponseGenerator._call_ollama = classmethod(recording)
    captured: Dict[str, Any] = {}
    real_merge = ca.ContextAggregator.merge

    def capture_merge(parts):
        ctx = real_merge(parts)
        captured["ctx"] = ctx
        return ctx

    ca.ContextAggregator.merge = staticmethod(capture_merge)
    # Partial results are saved after every answer, so an interrupted run can resume.
    partial = os.path.join(REPORT_DIR, f"generation_partial_{re.sub(r'[^A-Za-z0-9]+', '_', model)}.json")
    rows = []
    if os.path.exists(partial):
        rows = json.load(open(partial, encoding="utf-8"))
        print(f"[{model}] resuming: {len(rows)} answers already scored", flush=True)
    done = {r["id"] for r in rows}
    os.makedirs(REPORT_DIR, exist_ok=True)
    try:
        for c in cases:
            if c["id"] in done:
                continue
            user = EvaluationHarness.user_for({"persona": c["persona"], "user_id": c.get("user_id")})
            raw_calls.clear()
            captured.clear()
            t0 = time.perf_counter()
            resp = AgentOrchestrator.process_query(c["query"], user)
            latency = time.perf_counter() - t0
            ctx = captured.get("ctx")
            evidence = ctx.evidence_items if ctx and ctx.is_authorized else []
            facts = gold_facts(c, user)
            final = score_answer(resp.answer, evidence, facts, c["type"])
            raw_answer = raw_calls[0] if raw_calls else None
            raw = score_answer(raw_answer, evidence, facts, c["type"]) if raw_answer else None
            rows.append({"id": c["id"], "persona": c["persona"], "type": c["type"], "query": c["query"],
                         "refused": resp.is_refusal, "generation_status": resp.generation_status,
                         "grounding_status": resp.grounding_status, "model_calls": len(raw_calls),
                         "latency_s": round(latency, 2), "gold_facts": facts, "final": final, "raw": raw,
                         "raw_answer": (raw_answer or "")[:1200], "final_answer": resp.answer[:1200]})
            with open(partial, "w", encoding="utf-8") as f:
                json.dump(rows, f, indent=1, default=str)
            print(f"[{model}] {c['id']} {c['persona']:<13} {resp.generation_status:<34} "
                  f"{latency:5.1f}s complete={final['completeness']} nli={final['faithfulness_nli']}", flush=True)
    finally:
        ResponseGenerator._call_ollama = classmethod(real_call)
        ca.ContextAggregator.merge = staticmethod(real_merge)
        settings.OLLAMA_DEFAULT_MODEL = original_model
    return {"model": model, "rows": rows, "memory": ollama_memory(model), "summary": summarize(rows)}


def _mean(vals):
    vals = [v for v in vals if v is not None]
    return round(statistics.mean(vals), 3) if vals else None


def summarize(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    ans = [r for r in rows if r["type"] == "answerable" and not r["refused"]]
    abst = [r for r in rows if r["type"] == "abstain"]
    out: Dict[str, Any] = {"cases": len(rows), "answerable": len(ans), "abstain_cases": len(abst)}
    for stage in ("final", "raw"):
        sc = [r[stage] for r in ans if r[stage]]
        out[stage] = {
            "citation_coverage": _mean(s["citation_coverage"] for s in sc),
            "citation_correctness": _mean(s["citation_correctness"] for s in sc),
            "grounded_rate": _mean(1.0 if s["grounded"] else 0.0 for s in sc),
            "unsupported_claim_rate": _mean(s["unsupported_rate"] for s in sc),
            "faithfulness_nli": _mean(s["faithfulness_nli"] for s in sc),
            "completeness": _mean(s["completeness"] for s in sc),
            "abstention_accuracy": _mean((1.0 if r[stage]["abstention_correct"] else 0.0) for r in abst if r[stage]),
        }
    lat = [r["latency_s"] for r in rows if not r["refused"]]
    out["latency_s"] = {"mean": _mean(lat), "p95": round(sorted(lat)[int(0.95 * (len(lat) - 1))], 2) if lat else None}
    out["generation_status"] = {}
    for r in rows:
        out["generation_status"][r["generation_status"]] = out["generation_status"].get(r["generation_status"], 0) + 1
    per = {}
    for p in sorted({r["persona"] for r in ans}):
        pr = [r for r in ans if r["persona"] == p]
        per[p] = {"faithfulness_nli": _mean(r["final"]["faithfulness_nli"] for r in pr),
                  "completeness": _mean(r["final"]["completeness"] for r in pr),
                  "citation_coverage": _mean(r["final"]["citation_coverage"] for r in pr)}
    out["per_persona"] = per
    for metric in ("faithfulness_nli", "completeness"):
        vals = [v[metric] for v in per.values() if v[metric] is not None]
        out[f"equal_quality_gap_{metric}"] = round(max(vals) - min(vals), 3) if vals else None
    return out


def write_report(results: List[Dict[str, Any]], skipped: List[str]) -> str:
    gen = datetime.now(timezone.utc).isoformat(timespec="seconds")
    lines = [
        "# Generation-Quality Evaluation (real local model)", "",
        f"Generated: {gen}. Machine: {platform.system()} {platform.release()}, {platform.processor() or platform.machine()}.",
        f"Primary model: `{settings.OLLAMA_DEFAULT_MODEL}`. Faithfulness judge: NLI cross-encoder `{NLI_MODEL}`.",
        f"Cases: {len(json.load(open(CASES_PATH, encoding='utf-8')))} "
        "(answerable questions over all five personas plus questions the records cannot answer).", "",
        "Scores are over answerable, authorised cases. FINAL = what the user receives (after the grounding "
        "check, one stricter regeneration, or the verified-evidence fallback). RAW = the model's first answer.", "",
    ]
    for res in results:
        s = res["summary"]
        lines += [f"## Model `{res['model']}`", "",
                  "| Metric | FINAL output | RAW first answer |", "|---|---|---|"]
        for k, label in [("citation_coverage", "Citation coverage"), ("citation_correctness", "Citation correctness"),
                         ("grounded_rate", "Evidence-grounded answer rate"),
                         ("unsupported_claim_rate", "Unsupported-claim rate (lexical)"),
                         ("faithfulness_nli", "Faithfulness (NLI)"), ("completeness", "Answer completeness (gold facts)"),
                         ("abstention_accuracy", "Correct abstention (no evidence)")]:
            lines.append(f"| {label} | {s['final'][k]} | {s['raw'][k]} |")
        mem = res.get("memory") or {}
        lines += ["", f"- Latency: mean {s['latency_s']['mean']} s, P95 {s['latency_s']['p95']} s per answer (end to end, CPU).",
                  f"- Generation outcomes: {s['generation_status']}",
                  f"- Loaded model size (Ollama /api/ps): {round(mem['size_bytes'] / 1e9, 2)} GB" if mem.get("size_bytes")
                  else "- Loaded model size: not measurable",
                  f"- Equal-quality gap across personas: faithfulness {s['equal_quality_gap_faithfulness_nli']}, "
                  f"completeness {s['equal_quality_gap_completeness']}", "",
                  "| Persona | Faithfulness (NLI) | Completeness | Citation coverage |", "|---|---|---|---|"]
        for p, v in s["per_persona"].items():
            lines.append(f"| {p} | {v['faithfulness_nli']} | {v['completeness']} | {v['citation_coverage']} |")
        lines.append("")
    for m in skipped:
        lines += [f"## Model `{m}`: NOT EXECUTED", "", "The model is not installed in Ollama, so no results are reported.", ""]
    lines += [
        "## Method and limitations",
        "- Each answer is scored only against the evidence the policy engine authorised for that request.",
        "- Completeness uses hand-written gold facts; facts marked `db:` are read from MySQL at run time.",
        "- Faithfulness uses an NLI model as judge. It can misjudge numeric tables and paraphrases; treat it as an",
        "  estimate, not ground truth. The lexical unsupported-claim rate is a second, independent signal.",
        "- The case set is small (CPU generation takes tens of seconds per answer); results have wide uncertainty.",
        "- A benchmark result never changes the primary model automatically.",
        "", "Reproduce:", "```powershell", ".venv\\Scripts\\python.exe -m evaluation.generation_eval --models qwen2.5:3b qwen3:4b", "```",
    ]
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", nargs="+", default=[settings.OLLAMA_DEFAULT_MODEL, settings.OLLAMA_BENCHMARK_MODEL])
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args(argv)
    cases = json.load(open(CASES_PATH, encoding="utf-8"))
    if args.limit:
        cases = cases[:args.limit]
    NliJudge.get()
    results, skipped = [], []
    for m in args.models:
        if not model_available(m):
            print(f"Model {m} not available in Ollama: marked NOT EXECUTED")
            skipped.append(m)
            continue
        results.append(run_model(m, cases))
    os.makedirs(REPORT_DIR, exist_ok=True)
    with open(os.path.join(REPORT_DIR, "generation_quality_results.json"), "w", encoding="utf-8") as f:
        json.dump({"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                   "judge": NLI_MODEL, "results": results, "not_executed": skipped}, f, indent=2, default=str)
    with open(os.path.join(REPORT_DIR, "generation_quality_report.md"), "w", encoding="utf-8") as f:
        f.write(write_report(results, skipped))
    print("Report written to evaluation/reports/generation_quality_report.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
