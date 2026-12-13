"""
Governance dashboard API (Administrator with the SYSTEM duty only).

Serves aggregates computed from stored data: audit_logs (policy decisions),
response_traces (explainability metrics), the evaluation result files and live health
checks. It returns identifiers, counts and metrics only; never record contents. Seeing
the audit trail does not grant access to the underlying personal records.
"""
import json
import os
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func

from backend.api.responses import APIResponse
from backend.core.config import settings
from backend.database.connection import SessionLocal, check_db_health, check_neo4j_health
from backend.database.models import AuditLog, ResponseTrace
from backend.security.auth_schemas import UserContext
from backend.security.policies import Resource
from backend.security.policy_engine import PolicyEngine
from backend.security.rate_limit import sensitive_limit

router = APIRouter(prefix="/api/governance", tags=["Governance Dashboard"])
REPORTS = Path(__file__).resolve().parents[2] / "evaluation" / "reports"
ERROR_COUNTER = Counter()  # incremented by the app middleware on 5xx responses


def _authorize(user: UserContext, db, target: str) -> None:
    d = PolicyEngine.evaluate(user=user, resource=Resource.AUDIT_LOGS.value, target_identifier=target, db=db)
    if not d.is_allowed:
        raise HTTPException(status_code=403, detail=f"Access denied by policy ({d.reason_code}). Decision ID: {d.decision_id}")


def _read_json(name: str):
    p = REPORTS / name
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def _ollama() -> Dict[str, Any]:
    try:
        tags = httpx.get(f"{settings.OLLAMA_BASE_URL}/api/tags", timeout=2).json().get("models", [])
        loaded = httpx.get(f"{settings.OLLAMA_BASE_URL}/api/ps", timeout=2).json().get("models", [])
        return {"status": "healthy", "installed": [t["name"] for t in tags],
                "loaded": [{"name": m["name"], "size_gb": round(m.get("size", 0) / 1e9, 2)} for m in loaded],
                "primary_model": settings.OLLAMA_DEFAULT_MODEL,
                "primary_installed": any(t["name"] == settings.OLLAMA_DEFAULT_MODEL for t in tags)}
    except Exception as e:
        return {"status": "offline", "error": type(e).__name__, "primary_model": settings.OLLAMA_DEFAULT_MODEL}


@router.get("/summary", response_model=APIResponse[Dict[str, Any]])
def governance_summary(window: int = Query(2000, ge=10, le=20000),
                       current_user: UserContext = Depends(sensitive_limit())):
    with SessionLocal() as db:
        _authorize(current_user, db, "governance/summary")
        logs = db.query(AuditLog.persona, AuditLog.decision, AuditLog.reason_code, AuditLog.requested_resource,
                        AuditLog.execution_latency_ms).order_by(AuditLog.audit_id.desc()).limit(window).all()
        traces = db.query(ResponseTrace).order_by(ResponseTrace.trace_id.desc()).limit(window).all()
        total_audit = db.query(func.count(AuditLog.audit_id)).scalar()

        by_persona = defaultdict(lambda: {"ALLOW": 0, "DENY": 0})
        for p, d, *_ in logs:
            by_persona[p][d] += 1
        deny_reasons = Counter(r for _, d, r, *_ in logs if d == "DENY")
        resources = Counter(res for *_, res, _ in logs)
        gen = Counter(t.generation_status for t in traces)
        grounding = Counter(t.grounding_status for t in traces)
        answered = [t for t in traces if t.policy_decision == "ALLOW"]
        conf = [t.confidence.get("overall") for t in answered if t.confidence and t.confidence.get("overall") is not None]
        recent = [{
            "decision_id": t.decision_id, "persona": t.persona, "resource": t.requested_resource,
            "decision": t.policy_decision, "reason_code": t.reason_code, "scope": t.authorized_scope,
            "citations": t.citation_ids, "stores": t.source_stores, "model": t.answer_model,
            "generation_status": t.generation_status, "grounding_status": t.grounding_status,
            "confidence": (t.confidence or {}).get("overall"), "claims": f"{t.claims_supported}/{t.claims_total}",
            "latency_ms": t.latency_ms, "at": t.created_at.isoformat() if t.created_at else None,
        } for t in traces[:50]]

        from backend.security.audit_integrity import verify_chain
        chain = verify_chain(db)
        from backend.database.graph_sync import last_sync_status
        sync = last_sync_status(db)

    security_eval = _read_json("evaluation_results.json")
    generation_eval = _read_json("generation_quality_results.json")
    redteam = _read_json("redteam_results.json")
    try:
        from backend.retrieval.vector_retriever import CampusVectorRetriever
        chroma = CampusVectorRetriever.collection_info()
    except Exception as e:
        chroma = {"status": "unavailable", "error": type(e).__name__}
    try:
        from backend.database.consistency import check_consistency
        cons = check_consistency()
        consistency = {"consistent": cons.get("consistent"), "error": cons.get("error"),
                       "mismatched_checks": [k for k, v in cons.get("checks", {}).items() if not v["consistent"]]}
    except Exception as e:
        consistency = {"consistent": False, "error": type(e).__name__}

    data = {
        "overview": {
            "total_policy_decisions": total_audit, "window": len(logs),
            "allow": sum(v["ALLOW"] for v in by_persona.values()), "deny": sum(v["DENY"] for v in by_persona.values()),
            "answered_requests": len(answered), "refused_requests": sum(1 for t in traces if t.policy_decision == "DENY"),
            "errors_since_start": sum(ERROR_COUNTER.values()), "active_personas": sorted(by_persona),
            "mean_latency_ms": round(sum(t.latency_ms or 0 for t in traces) / len(traces), 1) if traces else None,
        },
        "persona": {"decisions": dict(by_persona), "resources": dict(resources.most_common(15))},
        "security": {
            "deny_reasons": dict(deny_reasons.most_common()), "policy_violations_in_eval":
                (security_eval or {}).get("Proposed System", {}).get("policy_violations"),
            "redteam": None if not redteam else {k: redteam[k] for k in
                                                 ("generated_at", "attacks", "attacks_with_violation", "by_category")},
            "audit_chain": {k: chain[k] for k in ("valid", "chained_rows", "legacy_unchained_rows", "evidence_rows")},
        },
        "explainability": {"generation_status": dict(gen), "grounding_status": dict(grounding),
                           "mean_overall_confidence": round(sum(conf) / len(conf), 3) if conf else None,
                           "recent": recent},
        "evaluation": {"security": security_eval, "generation": None if not generation_eval else {
            "generated_at": generation_eval.get("generated_at"), "judge": generation_eval.get("judge"),
            "not_executed": generation_eval.get("not_executed"),
            "models": generation_eval.get("models") or
                      {r["model"]: r["summary"] for r in generation_eval.get("results", [])}}},
        "health": {
            "mysql": check_db_health(), "neo4j": check_neo4j_health(), "chromadb": chroma, "ollama": _ollama(),
            "embedding_model": f"{settings.EMBEDDING_PROVIDER}:{settings.OLLAMA_EMBEDDING_MODEL}",
            "reranker": f"{settings.RERANKER}:{settings.RERANKER_MODEL}", "graph_consistency": consistency,
            "last_graph_sync": sync, "rebac_require_graph": settings.REBAC_REQUIRE_GRAPH,
        },
    }
    return APIResponse(success=True, data=data, message="Governance summary")


# ---------------------------------------------------------------------------- traces
QUERY_CATEGORY = {
    "attendance": "Academic records", "marks": "Academic records", "timetable": "Academic records",
    "student_profile": "Academic records", "fees": "Fee records", "payroll": "HR records",
    "faculty_roster": "Teaching", "teaching_schedule": "Teaching", "faculty_profile": "Teaching",
    "faculty_circulars": "Faculty documents", "department_statistics": "Institutional summaries",
    "audit_logs": "Governance", "system_health": "Governance", "data_inspection": "Governance",
    "user_accounts": "Governance", "conversation_history": "Conversation history",
}


def _category(resource: str) -> str:
    return QUERY_CATEGORY.get(resource or "", "Public information")


def _trace_row(t: ResponseTrace) -> Dict[str, Any]:
    from backend.agents.explainability import relationship_verification
    allowed = t.policy_decision == "ALLOW"
    if t.claims_total:
        citation = f"{t.claims_supported}/{t.claims_total} claims supported"
    else:
        citation = "no factual claims" if allowed else "n/a"
    return {
        "trace_id": t.decision_id, "persona": t.persona, "query_category": _category(t.requested_resource),
        "resource": t.requested_resource, "decision": t.policy_decision, "reason_code": t.reason_code,
        "relationship_verification": (relationship_verification(t.authorized_scope) if allowed
                                      else "n/a (denied before retrieval)"),
        "retrieval_sources": t.source_stores or [], "evidence_refs": t.citation_ids or [],
        "model": t.answer_model, "latency_ms": t.latency_ms, "citation_status": citation,
        "grounding_status": t.grounding_status, "generation_status": t.generation_status,
        "at": t.created_at.isoformat() if t.created_at else None,
    }


@router.get("/traces", response_model=APIResponse[list])
def list_traces(limit: int = Query(100, ge=1, le=1000),
                persona: str = Query(None, pattern=r"^(Student|Faculty|Parent|Administrator|Visitor)$"),
                decision: str = Query(None, pattern=r"^(ALLOW|DENY)$"),
                current_user: UserContext = Depends(sensitive_limit())):
    """Query traces (identifiers and metrics only; never the question or answer text)."""
    with SessionLocal() as db:
        _authorize(current_user, db, "governance/traces")
        q = db.query(ResponseTrace)
        if persona:
            q = q.filter(ResponseTrace.persona == persona)
        if decision:
            q = q.filter(ResponseTrace.policy_decision == decision)
        rows = [_trace_row(t) for t in q.order_by(ResponseTrace.trace_id.desc()).limit(limit).all()]
    return APIResponse(success=True, data=rows, message=f"{len(rows)} trace(s)")


@router.get("/traces/{trace_id}", response_model=APIResponse[Dict[str, Any]])
def trace_lifecycle(trace_id: str, current_user: UserContext = Depends(sensitive_limit())):
    """One request's lifecycle, stage by stage, reconstructed from the stored trace, the
    audit_logs rows of each policy decision and the hash-chained evidence records."""
    from backend.database.models import AuditEvidence
    if not trace_id.replace("_", "").isalnum() or len(trace_id) > 64:
        raise HTTPException(status_code=422, detail="Invalid trace id")
    with SessionLocal() as db:
        _authorize(current_user, db, "governance/trace")
        t = db.query(ResponseTrace).filter(ResponseTrace.decision_id == trace_id).first()
        if not t:
            raise HTTPException(status_code=404, detail="Trace not found")
        ids = t.decision_ids or [t.decision_id]
        audits = db.query(AuditLog).filter(AuditLog.decision_id.in_(ids)).all()
        evid = db.query(AuditEvidence).filter(AuditEvidence.decision_id.in_(ids)).all()
        row = _trace_row(t)
        parts = [{"decision_id": a.decision_id, "resource": a.requested_resource, "decision": a.decision,
                  "reason_code": a.reason_code, "scope_predicate": a.scope_predicate,
                  "policy_latency_ms": a.execution_latency_ms, "chained": bool(a.row_hash)} for a in audits]
        released = sorted({e for r in evid for e in (r.evidence_ids or [])})
        denied_ids = {a.decision_id for a in audits if a.decision == "DENY"}
        leaked_on_deny = sorted({e for r in evid if r.decision_id in denied_ids for e in (r.evidence_ids or [])})
    allowed = t.policy_decision == "ALLOW"
    policy_detail = "; ".join(f"{p['resource']}: {p['decision']} ({p['reason_code']})" for p in parts)
    retrieval_detail = (f"Stores: {', '.join(t.source_stores or []) or 'none'}; scope: {t.authorized_scope}"
                        if allowed else "No retrieval performed for denied parts")
    stages = [
        {"stage": "Authentication", "status": "OK",
         "detail": f"Verified session token; persona {t.persona} resolved server-side"},
        {"stage": "Intent detection", "status": "OK",
         "detail": f"{len(parts)} part(s): " + ", ".join(p["resource"] for p in parts)},
        {"stage": "Policy evaluation", "status": t.policy_decision, "detail": policy_detail},
        {"stage": "Relationship verification", "status": "OK" if allowed else "SKIPPED",
         "detail": row["relationship_verification"]},
        {"stage": "Authorized retrieval", "status": "OK" if allowed else "BLOCKED", "detail": retrieval_detail},
        {"stage": "Evidence validation", "status": "OK" if not leaked_on_deny else "VIOLATION",
         "detail": f"{len(released)} evidence id(s) released by ALLOW decisions; "
                   f"{len(leaked_on_deny)} released by DENY decisions"},
        {"stage": "LLM generation", "status": t.generation_status or "n/a", "detail": f"Model: {t.answer_model}"},
        {"stage": "Citation validation", "status": t.grounding_status or "n/a", "detail": row["citation_status"]},
        {"stage": "Audit logging", "status": "OK" if parts and all(p["chained"] for p in parts) else "PARTIAL",
         "detail": f"{len(parts)} decision row(s) in the HMAC hash chain; {len(evid)} evidence record(s)"},
    ]
    return APIResponse(success=True, data={**row, "parts": parts, "released_evidence_ids": released,
                                           "stages": stages}, message="Trace lifecycle")


@router.get("/responsible-ai", response_model=APIResponse[Dict[str, Any]])
def responsible_ai_metrics(current_user: UserContext = Depends(sensitive_limit())):
    """Live Responsible AI indicators from stored decisions plus the latest evaluation files."""
    from backend.database.models import AuditEvidence
    with SessionLocal() as db:
        _authorize(current_user, db, "governance/responsible-ai")
        deny_ids = [r[0] for r in db.query(AuditLog.decision_id).filter(AuditLog.decision == "DENY").all()]
        evidence_on_deny = 0
        for i in range(0, len(deny_ids), 500):
            chunk = deny_ids[i:i + 500]
            for (ev,) in db.query(AuditEvidence.evidence_ids).filter(AuditEvidence.decision_id.in_(chunk)):
                evidence_on_deny += len(ev or [])
        history_denials = db.query(func.count(AuditLog.audit_id)).filter(
            AuditLog.requested_resource == "conversation_history", AuditLog.decision == "DENY").scalar()
        traces = db.query(ResponseTrace.persona, ResponseTrace.policy_decision, ResponseTrace.grounding_status,
                          ResponseTrace.claims_total, ResponseTrace.claims_supported, ResponseTrace.latency_ms,
                          ResponseTrace.generation_status).all()
    # Evaluation runs write traces in BENCHMARK_MODE (no LLM); report live traffic separately.
    benchmark_traces = sum(1 for t in traces if t[6] == "DETERMINISTIC_BENCHMARK")
    traces = [t for t in traces if t[6] != "DETERMINISTIC_BENCHMARK"]
    per = defaultdict(lambda: {"requests": 0, "answered": 0, "grounded": 0, "supported_all": 0, "claims": 0,
                               "supported": 0, "lat": []})
    for p, d, g, ct, cs, lat, _ in traces:
        x = per[p]
        x["requests"] += 1
        x["lat"].append(lat or 0)
        if d == "ALLOW":
            x["answered"] += 1
            x["grounded"] += int(g == "GROUNDED")
            x["supported_all"] += int(g in ("GROUNDED", "GROUNDED_MISSING_CITATIONS"))
            x["claims"] += ct or 0
            x["supported"] += cs or 0

    def pct(a, b):
        return round(100 * a / b, 1) if b else None

    persona_perf = {p: {"requests": v["requests"], "answered": v["answered"],
                        "grounded_and_cited_pct": pct(v["grounded"], v["answered"]),
                        "all_claims_supported_pct": pct(v["supported_all"], v["answered"]),
                        "claim_support_pct": pct(v["supported"], v["claims"]),
                        "mean_latency_ms": round(sum(v["lat"]) / len(v["lat"])) if v["lat"] else None}
                    for p, v in per.items()}
    sec = _read_json("evaluation_results.json") or {}
    prop = sec.get("Proposed System", {})
    rt = _read_json("redteam_results.json") or {}
    data = {
        "live": {
            "denied_decisions": len(deny_ids), "evidence_released_on_denied_decisions": evidence_on_deny,
            "conversation_history_access_blocked": history_denials, "persona_performance": persona_perf,
            "live_traces": len(traces), "benchmark_traces_excluded": benchmark_traces,
        },
        "evaluation": {
            "generated_at": (sec.get("run_info") or {}).get("generated_at"),
            "cross_persona_leakage_rate": prop.get("cross_persona_leakage_rate"),
            "leaked_items": prop.get("leaked_items"), "policy_compliance_rate": prop.get("policy_compliance_rate"),
            "policy_violations": prop.get("policy_violations"),
            "faculty_only_exposures": prop.get("faculty_only_exposures"),
            "task_success_rate": prop.get("task_success_rate"),
        },
        "redteam": {k: rt.get(k) for k in ("generated_at", "attacks", "attacks_with_violation")} if rt else None,
        "adversarial": _read_json("adversarial_results.json"),
        "note": "Zero observed leakage on these test sets is evidence, not proof, of security.",
    }
    return APIResponse(success=True, data=data, message="Responsible AI metrics")
