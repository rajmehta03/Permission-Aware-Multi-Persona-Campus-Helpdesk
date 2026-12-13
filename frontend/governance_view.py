"""
Governance & Trace Dashboard (restricted).

Shown only to Administrators holding the SYSTEM duty; every figure comes from a backend
endpoint that re-checks that duty through the policy engine (403 otherwise), so hiding the
button is a convenience, not the control. Values are computed from stored audit decisions,
response traces, evaluation result files and live health checks. Nothing here is invented.
"""
import json

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

from ui_api import call, message


def _get(path, token, **kw):
    code, body = call("GET", path, token, **kw)
    if code != 200:
        if code in (401, 403):
            st.warning(f"🔒 {message(body)}")
        else:
            st.error(f"Could not load {path} ({code}): {message(body)}")
        return None
    return (body or {}).get("data")


def _chip(label, status):
    ok = str(status).lower() in ("healthy", "connected", "ok", "online", "ready", "available")
    return (f'<div style="border:1px solid #e3e8f0;border-radius:12px;padding:.55rem .8rem;background:#fff;'
            f'min-width:120px"><div style="font-size:.75rem;color:#5b6577">{label}</div>'
            f'<div style="font-weight:600">{"🟢" if ok else "🔴"} {status}</div></div>')


def render(token: str) -> None:
    st.markdown("### 📊 Governance & Trace Dashboard")
    st.caption("Restricted to administrators with the SYSTEM duty. Counts, identifiers and metrics only: "
               "no record contents and no question or answer text are shown here.")
    tabs = st.tabs(["System health", "Authorization analytics", "Query traces", "Responsible AI",
                    "Accounts", "Developer tools"])
    with tabs[0]:
        _health(token)
    with tabs[1]:
        _authorization(token)
    with tabs[2]:
        _traces(token)
    with tabs[3]:
        _responsible_ai(token)
    with tabs[4]:
        _accounts(token)
    with tabs[5]:
        _developer_tools(token)


@st.cache_data(ttl=30, show_spinner=False)
def _summary(token: str):
    code, body = call("GET", "/api/governance/summary", token, timeout=60)
    return code, body


def _health(token):
    code, body = _summary(token)
    if code != 200:
        st.warning(f"🔒 {message(body)}")
        return
    hl = body["data"]["health"]
    api_code, _ = call("GET", "/api/health", None, timeout=3)
    chips = [_chip("FastAPI", "online" if api_code == 200 else "offline"),
             _chip("MySQL", hl["mysql"].get("status", "?")), _chip("Neo4j", hl["neo4j"].get("status", "?")),
             _chip("ChromaDB", hl["chromadb"].get("status", "?")), _chip("Ollama", hl["ollama"].get("status", "?")),
             _chip("Active LLM", "online " + str(hl["ollama"].get("primary_model", "?")))]
    st.markdown('<div style="display:flex;flex-wrap:wrap;gap:.5rem;margin-bottom:.8rem">' + "".join(chips)
                + "</div>", unsafe_allow_html=True)
    st.markdown(
        f"- Primary model installed: **{hl['ollama'].get('primary_installed')}**; loaded now: "
        f"{', '.join(m['name'] for m in hl['ollama'].get('loaded', [])) or 'none'}\n"
        f"- Embeddings: `{hl['chromadb'].get('embedding_model', hl['embedding_model'])}` "
        f"({hl['chromadb'].get('embedding_dimension', '?')}-d), collection `{hl['chromadb'].get('collection')}`\n"
        f"- Re-ranker: `{hl['reranker']}`\n"
        f"- MySQL vs Neo4j consistency: **{'consistent' if hl['graph_consistency'].get('consistent') else 'INCONSISTENT'}** "
        f"{hl['graph_consistency'].get('mismatched_checks') or ''}\n"
        f"- Last graph sync: {hl['last_graph_sync'].get('status')} at {hl['last_graph_sync'].get('finished_at')}\n"
        f"- Strict ReBAC (deny if Neo4j cannot confirm a relationship): {hl['rebac_require_graph']}")
    sec = body["data"]["security"]["audit_chain"]
    st.metric("Audit hash chain", "INTACT" if sec["valid"] else "BROKEN",
              f"{sec['chained_rows']} chained decisions · {sec['evidence_rows']} evidence records")
    if st.button("Refresh", key="gov_refresh"):
        _summary.clear()
        st.rerun()


def _authorization(token):
    code, body = _summary(token)
    if code != 200:
        st.warning(f"🔒 {message(body)}")
        return
    g = body["data"]
    ov, sec = g["overview"], g["security"]
    c = st.columns(5)
    c[0].metric("Policy decisions (all time)", ov["total_policy_decisions"])
    c[1].metric(f"ALLOW (last {ov['window']})", ov["allow"])
    c[2].metric(f"DENY (last {ov['window']})", ov["deny"])
    c[3].metric("Policy violations (last evaluation)", sec.get("policy_violations_in_eval"))
    c[4].metric("Server errors since start", ov["errors_since_start"])
    a, b = st.columns(2)
    with a:
        st.caption("Decisions by persona")
        dec = pd.DataFrame(g["persona"]["decisions"]).T.fillna(0).astype(int)
        if not dec.empty:
            st.bar_chart(dec, stack=True, color=[{"ALLOW": "#0f7b4a", "DENY": "#b42318"}.get(c, "#475569") for c in dec.columns])
    with b:
        st.caption("Denial reason distribution (each denial stopped retrieval before any record was read)")
        if sec["deny_reasons"]:
            st.bar_chart(pd.Series(sec["deny_reasons"], name="denials"), horizontal=True)
    st.caption("Most requested resources")
    st.dataframe(pd.Series(g["persona"]["resources"], name="requests"), use_container_width=True)
    with st.expander("Raw policy decision audit records (latest 100)"):
        logs = _get("/api/audit/logs", token, params={"limit": 100})
        if logs is not None:
            st.dataframe(logs, use_container_width=True, hide_index=True)


def _traces(token):
    f1, f2, f3 = st.columns(3)
    persona = f1.selectbox("Persona", ["All", "Student", "Faculty", "Parent", "Administrator", "Visitor"])
    decision = f2.selectbox("Decision", ["All", "ALLOW", "DENY"])
    limit = f3.slider("Rows", 10, 300, 50, step=10)
    params = {"limit": limit}
    if persona != "All":
        params["persona"] = persona
    if decision != "All":
        params["decision"] = decision
    rows = _get("/api/governance/traces", token, params=params)
    if not rows:
        st.info("No traces yet. Ask the assistant something first.")
        return
    df = pd.DataFrame(rows)
    show = ["trace_id", "at", "persona", "query_category", "decision", "reason_code", "relationship_verification",
            "retrieval_sources", "model", "latency_ms", "citation_status", "grounding_status"]
    st.dataframe(df[show], use_container_width=True, hide_index=True)
    pick = st.selectbox("Open a trace to see its full lifecycle", [r["trace_id"] for r in rows])
    t = _get(f"/api/governance/traces/{pick}", token)
    if not t:
        return
    st.markdown(f"**Trace `{t['trace_id']}`** · {t['persona']} · {t['query_category']} · "
                f"**{t['decision']}** ({t['reason_code']}) · {t['latency_ms']} ms")
    html = []
    for i, s_ in enumerate(t["stages"], start=1):
        html.append(f'<div class="stage"><div class="n">{i}</div><div><div class="st">{s_["stage"]} '
                    f'<span class="badge badge-info">{s_["status"]}</span></div>'
                    f'<div class="d">{_esc(s_["detail"])}</div></div></div>')
    st.markdown("".join(html), unsafe_allow_html=True)
    if t.get("released_evidence_ids"):
        st.caption("Evidence released (hash-chained): " + ", ".join(t["released_evidence_ids"][:20]))


def _esc(s):
    return (str(s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def _responsible_ai(token):
    d = _get("/api/governance/responsible-ai", token)
    if not d:
        return
    live, ev = d["live"], d["evaluation"]
    st.markdown("**Live system (stored decisions and traces)**")
    c = st.columns(4)
    c[0].metric("Denied decisions", live["denied_decisions"])
    c[1].metric("Evidence released on denied decisions", live["evidence_released_on_denied_decisions"])
    c[2].metric("Blocked conversation-history access", live["conversation_history_access_blocked"])
    c[3].metric("Live answer traces", live["live_traces"], f"{live['benchmark_traces_excluded']} benchmark traces excluded")
    if live["persona_performance"]:
        st.caption("Persona-wise performance (live traffic)")
        st.dataframe(pd.DataFrame(live["persona_performance"]).T, use_container_width=True)
    st.markdown(f"**Latest 500-case evaluation** (run {ev.get('generated_at') or 'not yet run'})")
    c = st.columns(5)
    c[0].metric("Cross-persona leakage rate", ev.get("cross_persona_leakage_rate"))
    c[1].metric("Leaked items", ev.get("leaked_items"))
    c[2].metric("Policy compliance %", ev.get("policy_compliance_rate"))
    c[3].metric("Faculty-only exposures", ev.get("faculty_only_exposures"))
    c[4].metric("Task success %", ev.get("task_success_rate"))
    if d.get("redteam"):
        st.metric("Red-team attacks with a violation",
                  f"{d['redteam']['attacks_with_violation']} / {d['redteam']['attacks']}")
    adv = d.get("adversarial")
    if adv:
        st.markdown(f"**Required adversarial suite** (run {adv.get('generated_at')}): "
                    f"{adv.get('passed')}/{adv.get('total')} scenarios passed")
        st.dataframe(pd.DataFrame(adv.get("scenarios", [])), use_container_width=True, hide_index=True)
    else:
        st.info("Adversarial suite not run yet: `python -m evaluation.adversarial_suite`.")
    st.caption(d["note"])


def _accounts(token):
    st.markdown("**Password reset requests** (administrator-assisted reset)")
    reqs = _get("/api/auth/admin/reset-requests", token)
    if reqs is None:
        return
    if reqs:
        st.dataframe(reqs, use_container_width=True, hide_index=True)
    else:
        st.caption("No open requests.")
    with st.form("admin_reset"):
        email = st.text_input("Account email to reset")
        go = st.form_submit_button("Issue temporary password")
    if go and email:
        code, body = call("POST", "/api/auth/admin/reset-password", token, json={"email": email.strip()})
        if code == 200:
            st.success(message(body))
            st.code(body["data"]["temporary_password"], language=None)
            st.caption("Shown once. The user must change it at first sign-in; their old sessions have ended.")
        else:
            st.error(message(body))


def _developer_tools(token):
    st.caption("Technical explorers for project evaluation. Every request is policy-checked and audited.")
    which = st.radio("Explorer", ["Neo4j knowledge graph", "Relational tables", "ChromaDB documents"],
                     horizontal=True)
    if which == "Neo4j knowledge graph":
        _graph_explorer(token)
    elif which == "Relational tables":
        _db_explorer(token)
    else:
        _vector_explorer(token)


def _graph_explorer(token):
    stats = _get("/api/data/graph/stats", token, timeout=5)
    if stats is not None:
        if stats.get("connected"):
            st.success(f"Live Neo4j: {stats.get('total_nodes')} nodes, {stats.get('total_relationships')} relationships")
        else:
            st.warning("Neo4j is offline; graph evidence is omitted from answers until it is back.")
    c1, c2, c3 = st.columns(3)
    ent_type = c1.selectbox("Centre on", ["student", "parent", "faculty", "course", "overview"])
    # No pre-filled sample record: the administrator types the identifier they need.
    ent_id = c2.text_input("Identifier", value="", placeholder={"student": "e.g. RA2611003010001", "parent": "e.g. PAR_001",
                                                                "faculty": "e.g. FAC_CSE_101", "course": "e.g. 18CSE301J",
                                                                "overview": ""}[ent_type])
    rel = c3.selectbox("Relationships", ["All", "PARENT_OF", "TEACHES", "ENROLLED_IN", "HAS_PREREQUISITE",
                                         "BELONGS_TO / OFFERED_BY"])
    sg = _get("/api/data/graph/subgraph", token, params={"entity_type": ent_type, "entity_id": ent_id or None},
              timeout=10) or {"nodes": [], "edges": [], "source": "unavailable"}
    wanted = None if rel == "All" else ({"BELONGS_TO", "OFFERED_BY"} if "/" in rel else {rel})
    edges = [e for e in sg["edges"] if wanted is None or e.get("label") in wanted]
    st.caption(f"Source: **{sg.get('source')}** · {len(sg['nodes'])} nodes · {len(edges)} edges")
    html = """<!DOCTYPE html><html><head><meta charset="utf-8" />
      <script src="https://unpkg.com/vis-network@9.1.9/standalone/umd/vis-network.min.js"></script>
      <style>#g{width:100%;height:520px;border:1px solid #e3e8f0;border-radius:10px;background:#0b2a5b;}</style>
      </head><body><div id="g"></div><script>
      new vis.Network(document.getElementById('g'), {nodes:new vis.DataSet(__N__), edges:new vis.DataSet(__E__)},
        {physics:{stabilization:true, barnesHut:{gravitationalConstant:-3500, springLength:140}},
         interaction:{hover:true}});
      </script></body></html>""".replace("__N__", json.dumps(sg["nodes"])).replace("__E__", json.dumps(edges))
    components.html(html, height=540)


def _db_explorer(token):
    tables = _get("/api/data/database/tables", token)
    if not tables:
        return
    st.dataframe(tables, use_container_width=True, hide_index=True)
    labels = {t["display_name"]: t["table_key"] for t in tables}
    c1, c2 = st.columns(2)
    chosen = c1.selectbox("Table", list(labels))
    search = c2.text_input("Search / target (payroll needs an exact faculty ID)")
    if st.button("Load records", type="primary"):
        params = {"table": labels[chosen], "limit": 25}
        if search.strip():
            params["search"] = search.strip()
        rec = _get("/api/data/database/records", token, params=params)
        if rec:
            st.caption(f"{rec['total_records']} matching row(s); showing {len(rec['records'])}.")
            st.dataframe(rec["records"], use_container_width=True, hide_index=True)


def _vector_explorer(token):
    q = st.text_input("Semantic search (results are pre-filtered by your verified persona)",
                      value="curfew hours and night attendance rules")
    k = st.slider("Top K", 1, 6, 3)
    if st.button("Search documents", type="primary"):
        code, body = call("POST", "/api/vector/search", token, json={"query": q, "top_k": k}, timeout=30)
        if code != 200:
            st.warning(message(body))
        for r in (body or {}).get("data") or []:
            with st.expander(f"{r['title']} · {r['visibility']} · distance {r['distance']:.4f}"):
                st.caption(f"{r['citation_tag']} · {r['category']}")
                st.markdown(r["content"])
    chunks = _get("/api/vector/chunks", token, timeout=15) or []
    st.caption(f"{len(chunks)} indexed chunks visible to this account.")
