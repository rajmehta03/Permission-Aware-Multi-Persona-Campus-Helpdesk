"""
Phase 6 evidence: actual qwen2.5:3b inference and live store usage, measured through the running
API. Writes evaluation/acceptance/qwen_and_stores.json (or the file given). SYNTHETIC DATA.

    .venv\\Scripts\\python.exe -m evaluation.acceptance.verify_qwen_and_stores [OUT.json] [--neo4j-down]
"""
import json
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import httpx  # noqa: E402

from backend.core.config import settings  # noqa: E402
from evaluation.acceptance.supplementary import login, trace  # noqa: E402

API = "http://127.0.0.1:8000"
HERE = Path(__file__).parent
QUERIES = [
    ("student", "What is my attendance percentage?", "MySQL"),
    ("student", "Who teaches my course?", "Neo4j + MySQL"),
    ("guest", "What are the hostel curfew rules?", "ChromaDB"),
    ("student", "Am I eligible to write the end-semester exams based on my attendance?", "MySQL + ChromaDB (hybrid)"),
    ("guest", "What are the prerequisites of CSE308J and who teaches them?", "Neo4j multi-hop"),
    ("parent", "How is my child performing academically?", "MySQL (ReBAC via MySQL + Neo4j)"),
    ("admin_hr", "Who earns more, FAC_CSE_101 or FAC_CSE_102?", "MySQL (two authorised parts)"),
    ("faculty", "Which students have attendance below 75%?", "MySQL (computed, no model)"),
    ("student", "Show the marks of RA2611003010002.", "denied (no store, no model)"),
]
NEO4J_DOWN = [
    ("parent", "What is my child's attendance?", "expect DENY ERR_RELATIONSHIP_GRAPH_UNAVAILABLE"),
    ("faculty", "Show the marks of my CSE301J section.", "expect DENY ERR_RELATIONSHIP_GRAPH_UNAVAILABLE"),
    ("student", "What is my attendance percentage?", "expect ALLOW (own record; graph evidence omitted)"),
]


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    down = "--neo4j-down" in sys.argv
    out = Path(args[0]) if args else HERE / ("neo4j_down.json" if down else "qwen_and_stores.json")
    res = {"configured_model": settings.OLLAMA_DEFAULT_MODEL, "queries": []}
    with httpx.Client(timeout=900) as c:
        res["ollama_tags"] = [m["name"] for m in c.get(f"{settings.OLLAMA_BASE_URL}/api/tags").json().get("models", [])]
        res["ollama_loaded"] = [m["name"] for m in c.get(f"{settings.OLLAMA_BASE_URL}/api/ps").json().get("models", [])]
        res["health"] = c.get(f"{API}/api/health").json().get("data")
        auth = []
        for _ in range(5):
            t0 = time.perf_counter()
            login(c, "student")
            auth.append(round((time.perf_counter() - t0) * 1000))
        res["auth_ms"] = {"samples": auth, "median": statistics.median(auth)}
        tokens = {}
        for who, q, note in (NEO4J_DOWN if down else QUERIES):
            tokens.setdefault(who, login(c, who))
            t0 = time.perf_counter()
            r = c.post(f"{API}/api/chat/message", headers={"Authorization": f"Bearer {tokens[who]}"},
                       json={"message": q}).json().get("data") or {}
            res["queries"].append({
                "who": who, "q": q, "expected": note, "wall_ms": round((time.perf_counter() - t0) * 1000),
                "reason_code": r.get("reason_code"), "outcome": r.get("outcome"), "response_source": r.get("response_source"),
                "generation_status": r.get("generation_status"), "grounding_status": r.get("grounding_status"),
                "stores": sorted({s.get("store") for s in (r.get("explanation") or {}).get("retrieved_sources") or []}),
                "citations": r.get("citations"), "llm_calls": r.get("llm_calls"), "timings": r.get("timings"),
                "trace": trace(r), "answer_start": (r.get("answer") or "")[:300]})
            q_ = res["queries"][-1]
            calls = q_["llm_calls"] or []
            print(f"{q_['outcome']:<16} {q_['response_source']:<26} {q_['wall_ms'] / 1000:6.1f}s calls={len(calls)} "
                  f"reported={[x.get('model_reported_by_ollama') for x in calls]} stores={q_['stores']} | {q}", flush=True)
    out.write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
