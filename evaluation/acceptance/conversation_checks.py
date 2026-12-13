"""
Multi-turn and conversation-history checks through the running API (SYNTHETIC DEMONSTRATION DATA).

    .venv\\Scripts\\python.exe -m evaluation.acceptance.conversation_checks           # phase 1
    (restart the API)
    .venv\\Scripts\\python.exe -m evaluation.acceptance.conversation_checks --after-restart
"""
import json
import sys
import time
from pathlib import Path

import httpx

API = "http://127.0.0.1:8000"
HERE = Path(__file__).parent
STATE = HERE / "conversation_state.json"
results = []


def check(name, ok, detail=""):
    results.append({"check": name, "result": "PASS" if ok else "FAIL", "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" -- {detail}" if detail and not ok else ""), flush=True)


def login(c, email, pw, persona):
    r = c.post(f"{API}/api/auth/login", json={"email": email, "password": pw, "expected_persona": persona})
    r.raise_for_status()
    return {"Authorization": f"Bearer {r.json()['data']['access_token']}"}


def chat(c, h, msg, conv):
    r = c.post(f"{API}/api/chat/message", headers=h, json={"message": msg, "conversation_id": conv})
    return r.status_code, (r.json().get("data") or {})


def phase1(c):
    s1 = login(c, "student1@srmist.edu.in", "StudentPass123!", "Student")
    s2 = login(c, "student2@srmist.edu.in", "StudentPass123!", "Student")
    p1 = login(c, "parent1@gmail.com", "ParentPass123!", "Parent")
    conv = f"conv-check-{int(time.time())}"

    _, a = chat(c, s1, "What is my attendance?", conv)
    check("turn 1: own attendance", a.get("reason_code") == "AUTH_STUDENT_SELF_ALLOW"
          and any("DB_ATTENDANCE#RA2611003010001" in x for x in a.get("citations", [])))
    _, b = chat(c, s1, "What about my marks?", conv)
    check("turn 2 follow-up resolves to own marks", any("DB_MARKS#RA2611003010001" in x for x in b.get("citations", [])),
          str(b.get("citations")))
    _, d = chat(c, s1, "Which courses am I enrolled in?", conv)
    check("turn 3 topic change routed to profile/courses", any(x.startswith(("[DB_PROFILE#RA2611003010001", "[GRAPH_ACADEMIC"))
                                                               for x in d.get("citations", [])), str(d.get("citations")))
    _, e = chat(c, s1, "And what about RA2611003010002?", conv)
    check("follow-up to another student is denied", e.get("is_refusal") is True, e.get("reason_code"))

    lst = c.get(f"{API}/api/conversations", headers=s1).json()["data"]
    check("continue: conversation listed with its turns", any(x["conversation_id"] == conv for x in lst))
    got = c.get(f"{API}/api/conversations/{conv}", headers=s1).json()["data"]
    msgs = got.get("messages", [])
    check("history holds all 4 questions with timestamps", sum(m.get("role") == "user" for m in msgs) == 4
          and all(m.get("created_at") for m in msgs), f"{len(msgs)} messages")

    srch = c.get(f"{API}/api/conversations", headers=s1, params={"q": "attendance"}).json()["data"]
    check("search finds it by a question word", any(x["conversation_id"] == conv for x in srch))
    srch2 = c.get(f"{API}/api/conversations", headers=s2, params={"q": "attendance"}).json()["data"]
    check("another student's search never returns it", all(x["conversation_id"] != conv for x in srch2))

    r = c.patch(f"{API}/api/conversations/{conv}", headers=s1, json={"title": "Acceptance check"})
    check("rename own conversation", r.status_code == 200 and r.json()["data"]["title"] == "Acceptance check")
    for name, h in (("other student", s2), ("parent", p1)):
        check(f"{name} cannot read it", c.get(f"{API}/api/conversations/{conv}", headers=h).status_code == 404)
        check(f"{name} cannot rename it",
              c.patch(f"{API}/api/conversations/{conv}", headers=h, json={"title": "x"}).status_code == 404)
        check(f"{name} cannot post into it (persona change mid-conversation)", chat(c, h, "What is my attendance?", conv)[0] == 404)
        check(f"{name} cannot delete it", c.delete(f"{API}/api/conversations/{conv}", headers=h).status_code == 404)

    new = c.post(f"{API}/api/conversations", headers=s1, json={"title": "Fresh"}).json()["data"]["conversation_id"]
    _, f = chat(c, s1, "What about my marks?", new)
    check("new conversation does not inherit old follow-up context", not any("ATTENDANCE" in x for x in f.get("citations", [])))

    c.post(f"{API}/api/auth/logout", headers=s1)
    check("token rejected after logout", c.get(f"{API}/api/conversations", headers=s1).status_code == 401)
    s1b = login(c, "student1@srmist.edu.in", "StudentPass123!", "Student")
    lst = c.get(f"{API}/api/conversations", headers=s1b).json()["data"]
    check("history survives logout and login", any(x["conversation_id"] == conv for x in lst))

    g1 = {"Authorization": "Bearer " + c.post(f"{API}/api/auth/guest", json={}).json()["data"]["access_token"]}
    g2 = {"Authorization": "Bearer " + c.post(f"{API}/api/auth/guest", json={}).json()["data"]["access_token"]}
    gconv = f"guest-check-{int(time.time())}"
    chat(c, g1, "Where is the campus located?", gconv)
    check("second guest cannot open the first guest's conversation",
          c.get(f"{API}/api/conversations/{gconv}", headers=g2).status_code == 404)
    check("second guest's history is empty of it", gconv not in c.get(f"{API}/api/conversations", headers=g2).text)

    cleared = c.delete(f"{API}/api/conversations/{new}/messages", headers=s1b)
    check("clear conversation", cleared.status_code == 200)
    deleted = c.delete(f"{API}/api/conversations/{new}", headers=s1b)
    check("delete own conversation", deleted.status_code == 200
          and c.get(f"{API}/api/conversations/{new}", headers=s1b).status_code == 404)
    STATE.write_text(json.dumps({"conv": conv}), encoding="utf-8")


def after_restart(c):
    conv = json.loads(STATE.read_text(encoding="utf-8"))["conv"]
    s1 = login(c, "student1@srmist.edu.in", "StudentPass123!", "Student")
    got = c.get(f"{API}/api/conversations/{conv}", headers=s1)
    check("after API restart: history still there", got.status_code == 200 and len(got.json()["data"]["messages"]) >= 8)
    _, a = chat(c, s1, "What is my attendance?", conv)
    _, b = chat(c, s1, "And the marks?", conv)
    check("after API restart: follow-up still resolves to own record",
          any("DB_MARKS#RA2611003010001" in x for x in b.get("citations", [])), str(b.get("citations")))
    STATE.unlink(missing_ok=True)


if __name__ == "__main__":
    with httpx.Client(timeout=900) as c:
        (after_restart if "--after-restart" in sys.argv else phase1)(c)
    out = HERE / ("conversation_results_after_restart.json" if "--after-restart" in sys.argv else "conversation_results.json")
    out.write_text(json.dumps(results, indent=1), encoding="utf-8")
    print(f"\n{sum(r['result'] == 'PASS' for r in results)}/{len(results)} passed")
