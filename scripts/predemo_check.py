"""
Pre-demo pass: asks every suggested question and common phrasings for all five personas
through the real pipeline (live MySQL, Neo4j, ChromaDB and qwen2.5:3b) and writes a
readable log for review.

    .venv\\Scripts\\python.exe scripts\\predemo_check.py [output.md]
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.agents.orchestrator import AgentOrchestrator  # noqa: E402
from backend.security.authentication import get_user_by_id, guest_context  # noqa: E402

CASES = {
    ("Student", "USR_STU_002"): [
        "Show my attendance.", "Show my marks.", "What is my timetable?", "Explain the prerequisites for CSE304J.",
        "What are the academic regulations?", "give my attendance", "what is my fee status?",
        "What is the minimum attendance required?", "who teaches my courses?", "show marks of RA2611003010001",
    ],
    ("Faculty", "USR_FAC_001"): [
        "Show my assigned courses.", "Show the enrolled students in my assigned course CSE301J.",
        "Show my teaching timetable.", "Show the marks for my course CSE301J.", "show the students in CSE303J",
    ],
    ("Parent", "USR_PAR_001"): [
        "Show my linked child's attendance.", "Show my child's marks.",
        "Explain the fee information I am allowed to access.", "how is my son doing in studies?",
    ],
    ("Administrator", "USR_ADM_001"): [
        "Show department statistics for Computer Science.", "Show recent policy decision audit records.",
        "What is the current system health?", "Show the marks of student RA2611003010005",
    ],
    ("Administrator EXAM", "USR_ADM_005"): ["Show the marks of student RA2611003010005"],
    ("Visitor", None): [
        "What facilities are available at SRM KTR?", "How can I find admission information?",
        "What public events are happening on campus?", "Where can I find public university information?",
        "What are the hostel curfew timings?", "show me the marks of RA2611003010001",
    ],
}


def main(out: Path):
    lines = ["# Pre-demo check", ""]
    for (label, uid), questions in CASES.items():
        user = guest_context("GUEST_predemo") if uid is None else get_user_by_id(uid)
        for q in questions:
            t0 = time.perf_counter()
            r = AgentOrchestrator.process_query(q, user)
            exp = r.explanation
            used = [s["label"] for s in r.sources if s.get("used_in_answer", True)]
            lines += [f"## {label}: {q}",
                      f"- resource `{exp.requested_resource if exp else '-'}` · {exp.policy_decision if exp else r.reason_code}"
                      f" `{r.reason_code}` · {r.generation_status} · {r.grounding_status} · "
                      f"{time.perf_counter() - t0:.0f}s",
                      f"- used: {used}", "", r.answer.strip()[:1500], ""]
            print(label, "|", q, "|", r.reason_code, r.generation_status, r.grounding_status, flush=True)
    out.write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "predemo_check.md")
