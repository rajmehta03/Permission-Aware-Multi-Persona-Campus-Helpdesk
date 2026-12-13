"""
Second-stage re-ranking of document chunks.

SECURITY CONTRACT: the re-ranker only ever receives candidates that were ALREADY returned
by a visibility-filtered Chroma query (the `where` clause runs inside the vector search).
It never sees unfiltered or confidential candidates, and it can only reorder or drop
items; it cannot add any. `rerank()` asserts this by checking that every output id was
in the input.

Strategies (env RERANKER):
  cross_encoder (default) - sentence-transformers CrossEncoder (RERANKER_MODEL,
                            default cross-encoder/ms-marco-MiniLM-L-6-v2), CPU, lazy-loaded.
  lexical                 - BM25-style term overlap fused with the dense cosine score.
                            Deterministic and dependency-free; used automatically if the
                            cross-encoder cannot be loaded.
  none                    - keep the vector order.
"""
import math
import re
from collections import Counter
from typing import Any, Dict, List, Optional

from backend.core.config import settings
from backend.core.logging import logger

_TOKEN = re.compile(r"[a-z0-9]+")
_STOP = set("a an the of to in on for and or is are was be by with at as it this that what which who how "
            "do does i my me can you your from please tell about".split())


def _tokens(text: str) -> List[str]:
    return [t for t in _TOKEN.findall((text or "").lower()) if t not in _STOP]


class _CrossEncoderHolder:
    model = None
    failed = False

    @classmethod
    def get(cls):
        if cls.model is None and not cls.failed:
            try:
                import os
                # Local-first: use the cached model only; never call the Hugging Face Hub at runtime.
                os.environ.setdefault("HF_HUB_OFFLINE", "1")
                from sentence_transformers import CrossEncoder
                cls.model = CrossEncoder(settings.RERANKER_MODEL)
                logger.info(f"Loaded cross-encoder re-ranker {settings.RERANKER_MODEL}")
            except Exception as e:
                cls.failed = True
                logger.warning(f"Cross-encoder unavailable ({type(e).__name__}); using lexical re-ranker.")
        return cls.model


def lexical_scores(query: str, docs: List[str]) -> List[float]:
    """BM25 over the (already authorised) candidate set only."""
    q = _tokens(query)
    toks = [_tokens(d) for d in docs]
    n = len(docs) or 1
    avg = (sum(len(t) for t in toks) / n) or 1.0
    df = Counter(term for t in toks for term in set(t))
    k1, b = 1.5, 0.75
    out = []
    for t in toks:
        tf = Counter(t)
        s = 0.0
        for term in q:
            if term not in tf:
                continue
            idf = math.log(1 + (n - df[term] + 0.5) / (df[term] + 0.5))
            s += idf * tf[term] * (k1 + 1) / (tf[term] + k1 * (1 - b + b * len(t) / avg))
        out.append(s)
    return out


def rerank(query: str, candidates: List[Dict[str, Any]], final_k: int,
           strategy: Optional[str] = None, prefer_categories: Optional[set] = None,
           min_score: Optional[float] = None) -> List[Dict[str, Any]]:
    """Returns at most final_k of `candidates`, best first, each annotated with
    rerank_score, rerank_method and final_rank. Never adds items."""
    if not candidates:
        return []
    strategy = (strategy or settings.RERANKER or "cross_encoder").lower()
    docs = [c.get("content", "") for c in candidates]
    method = strategy
    scores: List[float]

    if strategy == "cross_encoder":
        model = _CrossEncoderHolder.get()
        if model is not None:
            scores = [float(s) for s in model.predict([(query, d) for d in docs])]
        else:
            strategy = method = "lexical"
    if strategy == "lexical":
        lex = lexical_scores(query, docs)
        mx = max(lex) or 1.0
        # fuse: 60% dense similarity (1 - cosine distance), 40% normalised BM25
        scores = [0.6 * (1.0 - float(c.get("distance", 1.0))) + 0.4 * (l / mx) for c, l in zip(candidates, lex)]
    elif strategy not in ("cross_encoder", "lexical"):
        method = "none"
        scores = [1.0 - float(c.get("distance", 1.0)) for c in candidates]

    # Relevance floor (cross-encoder only; its scores are calibrated logits): chunks that do not
    # address the question are dropped instead of being handed to the model as "evidence".
    # Measured on this corpus: relevant chunks score >= -6.7, unrelated ones <= -9.2.
    floor = settings.RERANK_MIN_SCORE if min_score is None else min_score
    # Sections of the document the question was routed to (e.g. "What does the faculty circular
    # say?") are always relevant, so the floor does not apply to them.
    preferred = lambda i: bool(prefer_categories) and candidates[i].get("category") in prefer_categories
    keep = [i for i in range(len(candidates)) if method != "cross_encoder" or scores[i] >= floor or preferred(i)]
    # A chunk from the document category the question was routed to wins ties and near-ties.
    boost = 3.0 if method == "cross_encoder" else 0.15
    ranked_scores = {i: scores[i] + (boost if prefer_categories and candidates[i].get("category") in prefer_categories
                                     else 0.0) for i in keep}
    order = sorted(keep, key=lambda i: ranked_scores[i], reverse=True)[:final_k]
    out = []
    for rank, i in enumerate(order, 1):
        item = dict(candidates[i])
        item["rerank_score"] = round(scores[i], 4)
        item["rerank_method"] = method
        item["final_rank"] = rank
        out.append(item)

    in_ids = {c["chunk_id"] for c in candidates}
    assert all(o["chunk_id"] in in_ids for o in out), "re-ranker produced an item it was not given"
    return out
