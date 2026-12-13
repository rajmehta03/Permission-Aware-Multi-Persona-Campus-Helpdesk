"""
Audit-log integrity: an HMAC hash chain over policy decisions and released evidence.

Every audit row stores prev_hash and row_hash, where
    row_hash = HMAC-SHA256(key, prev_hash || canonical_json(immutable decision fields))
and the evidence a decision released is written as its own append-only, chained row in
audit_evidence. verify_chain() recomputes both chains and reports the first broken link,
so editing, deleting or re-ordering a row is detectable.

Why HMAC (not a bare hash): someone with write access to MySQL could otherwise rewrite
the whole chain consistently. The key (AUDIT_HMAC_KEY, or a key derived from SECRET_KEY)
lives in the application's .env, not in the database.

Limitations (documented): an attacker holding BOTH database write access and the HMAC
key can forge a consistent chain; truncating the newest rows is detected only against
the chain head table (which the same DB user can also write). Database-level protection
(triggers that reject UPDATE/DELETE, created by an administrator with
database/harden_audit.py) closes the casual-tampering path for the app's own DB user.
"""
import hashlib
import hmac
import json
from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import inspect, text
from sqlalchemy.orm import Session

from backend.core.config import settings
from backend.core.logging import logger

GENESIS = "0" * 64
CHAIN_AUDIT, CHAIN_EVIDENCE = 1, 2
HASHED_FIELDS = ("decision_id", "user_id", "persona", "requested_action", "requested_resource",
                 "target_identifier", "decision", "reason_code", "scope_predicate", "execution_latency_ms",
                 "timestamp")
_schema_ready = False


def _key() -> bytes:
    k = getattr(settings, "AUDIT_HMAC_KEY", None) or ""
    if not k:
        k = hashlib.sha256(("audit-chain-v1:" + settings.SECRET_KEY).encode()).hexdigest()
    return k.encode()


def _ts(v: Any) -> Any:
    if isinstance(v, datetime):
        return v.replace(tzinfo=None, microsecond=0).isoformat()
    return v


def canonical(fields: Dict[str, Any]) -> str:
    return json.dumps({k: _ts(fields.get(k)) for k in sorted(fields)}, sort_keys=True, separators=(",", ":"),
                      default=str)


def chain_hash(prev_hash: str, payload: str) -> str:
    return hmac.new(_key(), (prev_hash + "|" + payload).encode(), hashlib.sha256).hexdigest()


def audit_payload(row) -> str:
    return canonical({f: getattr(row, f) if not isinstance(row, dict) else row.get(f) for f in HASHED_FIELDS})


def evidence_payload(decision_id: str, evidence_ids: List[str]) -> str:
    return canonical({"decision_id": decision_id, "evidence_ids": list(evidence_ids)})


# ---------------------------------------------------------------------- schema
def ensure_schema(engine) -> None:
    """Adds the hash columns to an existing audit_logs table and creates the chain tables.
    Additive only (ALTER TABLE ... ADD COLUMN); never drops or rewrites data."""
    global _schema_ready
    if _schema_ready:
        return
    from backend.database.connection import Base
    import backend.database.models  # noqa: F401
    Base.metadata.create_all(bind=engine)
    cols = {c["name"] for c in inspect(engine).get_columns("audit_logs")}
    with engine.begin() as conn:
        for name in ("prev_hash", "row_hash"):
            if name not in cols:
                conn.execute(text(f"ALTER TABLE audit_logs ADD COLUMN {name} VARCHAR(64) NULL"))
                logger.info(f"audit_logs: added column {name}")
    _schema_ready = True


def _head(db: Session, chain: int):
    from backend.database.models import AuditChainHead
    q = db.query(AuditChainHead).filter(AuditChainHead.chain_id == chain)
    try:
        q = q.with_for_update()  # serialise writers so the chain stays linear
    except Exception:
        pass
    head = q.first()
    if head is None:
        head = AuditChainHead(chain_id=chain, last_hash=GENESIS, length=0)
        db.add(head)
        db.flush()
    return head


def seal_audit_row(db: Session, row) -> None:
    """Sets prev_hash/row_hash on a new (not yet inserted) audit row and advances the head."""
    head = _head(db, CHAIN_AUDIT)
    row.prev_hash = head.last_hash
    row.row_hash = chain_hash(head.last_hash, audit_payload(row))
    head.last_hash, head.length, head.last_ref = row.row_hash, head.length + 1, row.decision_id


def append_evidence(db: Session, decision_id: str, evidence_ids: List[str]) -> None:
    from backend.database.models import AuditEvidence
    head = _head(db, CHAIN_EVIDENCE)
    payload = evidence_payload(decision_id, evidence_ids)
    h = chain_hash(head.last_hash, payload)
    db.add(AuditEvidence(decision_id=decision_id, evidence_ids=list(evidence_ids), prev_hash=head.last_hash, row_hash=h))
    head.last_hash, head.length, head.last_ref = h, head.length + 1, decision_id


# ---------------------------------------------------------------------- verification
def verify_chain(db: Session, limit_breaks: int = 10) -> Dict[str, Any]:
    from backend.database.models import AuditLog, AuditEvidence, AuditChainHead
    report: Dict[str, Any] = {"valid": True, "breaks": []}

    rows = db.query(AuditLog).order_by(AuditLog.audit_id).all()
    legacy = [r for r in rows if not r.row_hash]
    chained = [r for r in rows if r.row_hash]
    prev = GENESIS
    for r in chained:
        problem = None
        if r.prev_hash != prev:
            problem = "link broken (row deleted, inserted or re-ordered before this one)"
        elif chain_hash(r.prev_hash, audit_payload(r)) != r.row_hash:
            problem = "content changed after it was written"
        if problem:
            report["breaks"].append({"chain": "audit_logs", "audit_id": r.audit_id, "decision_id": r.decision_id,
                                     "problem": problem})
        prev = r.row_hash
    report.update(audit_rows=len(rows), chained_rows=len(chained), legacy_unchained_rows=len(legacy))
    if legacy and chained and legacy[-1].audit_id > chained[0].audit_id:
        report["breaks"].append({"chain": "audit_logs", "problem": "unchained row inserted after chain start",
                                 "audit_id": legacy[-1].audit_id})

    heads = {h.chain_id: h for h in db.query(AuditChainHead).all()}
    h = heads.get(CHAIN_AUDIT)
    if chained and h and (h.last_hash != prev or h.length != len(chained)):
        report["breaks"].append({"chain": "audit_logs", "problem": "newest rows missing (head does not match)"})

    ev = db.query(AuditEvidence).order_by(AuditEvidence.evidence_row_id).all()
    prev = GENESIS
    latest: Dict[str, List[str]] = {}
    for e in ev:
        if e.prev_hash != prev or chain_hash(e.prev_hash, evidence_payload(e.decision_id, e.evidence_ids or [])) != e.row_hash:
            report["breaks"].append({"chain": "audit_evidence", "decision_id": e.decision_id,
                                     "problem": "evidence record altered, removed or re-ordered"})
        prev = e.row_hash
        latest[e.decision_id] = list(e.evidence_ids or [])
    he = heads.get(CHAIN_EVIDENCE)
    if ev and he and (he.last_hash != prev or he.length != len(ev)):
        report["breaks"].append({"chain": "audit_evidence", "problem": "newest evidence rows missing"})
    # the convenience copy on audit_logs must match the chained evidence record
    for r in chained:
        if r.decision_id in latest and list(r.retrieved_evidence_ids or []) != latest[r.decision_id]:
            report["breaks"].append({"chain": "audit_logs", "audit_id": r.audit_id,
                                     "problem": "retrieved_evidence_ids differs from the chained evidence record"})
    report["evidence_rows"] = len(ev)
    report["valid"] = not report["breaks"]
    report["breaks"] = report["breaks"][:limit_breaks]
    report["method"] = "HMAC-SHA256 hash chain (audit_logs + audit_evidence)"
    return report
