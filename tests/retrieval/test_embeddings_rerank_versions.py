"""
Embedding consistency, collection metadata, re-ranking safety and document versioning.
"""
import pytest

from backend.core.config import settings
from backend.retrieval import vector_retriever as vr, reranker, embeddings
from backend.retrieval.vector_retriever import CampusVectorRetriever as V, document_currency

CIRCULAR_Q = "confidential faculty appraisal indicators publication targets"


@pytest.fixture(scope="module")
def collection():
    try:
        return V.get_collection()
    except embeddings.EmbeddingUnavailable:
        pytest.skip("embedding model unavailable")


def test_collection_metadata_records_model_and_measured_dimension(collection):
    meta = collection.metadata
    emb = embeddings.get_embedder()
    assert meta["embedding_model"] == emb.model
    assert meta["embedding_dimension"] == emb.dimension == len(emb.embed_query("probe"))
    assert meta["collection_version"] == settings.VECTOR_COLLECTION_VERSION
    assert emb.identity in collection.name and f"_d{emb.dimension}_" in collection.name


def test_index_and_query_use_the_same_embedder(collection, monkeypatch):
    emb = embeddings.get_embedder()
    seen = []
    real = type(emb).embed

    def spy(self, texts):
        seen.append(self.identity)
        return real(self, texts)

    monkeypatch.setattr(type(emb), "embed", spy)
    embeddings.cached_query_embedding.cache_clear()
    V.search("hostel curfew time", "Visitor", top_k=2)
    # the query was embedded by the same embedder that built (and names) the collection
    assert set(seen) == {emb.identity}
    assert collection.metadata["embedding_model"] == emb.model and emb.identity in collection.name


def test_every_chunk_has_trace_metadata(collection):
    for c in V.list_chunks("Faculty"):
        for key in ("doc_id", "chunk_id", "section", "version", "effective_date", "visibility"):
            assert c.get(key) not in (None, ""), (key, c["chunk_id"])


def test_reranker_only_receives_filtered_candidates(collection, monkeypatch):
    received = []
    real = reranker.rerank
    monkeypatch.setattr(reranker, "rerank", lambda q, cands, final_k, strategy=None, **kw:
                        received.extend(cands) or real(q, cands, final_k, strategy, **kw))
    out = V.search(CIRCULAR_Q, "Student", top_k=3)
    assert received, "re-ranker was not called"
    assert all(c["visibility"] == "PUBLIC" for c in received)
    assert all(c["doc_id"] != "DOC_ADMIN_CIRCULAR_101" for c in out)
    assert len(received) <= settings.RETRIEVAL_CANDIDATES_K


def test_reranker_never_adds_items():
    cands = [{"chunk_id": f"c{i}", "content": f"text {i} attendance", "distance": 0.5} for i in range(5)]
    for strategy in ("lexical", "none"):
        out = reranker.rerank("attendance", cands, final_k=3, strategy=strategy)
        assert len(out) == 3 and {o["chunk_id"] for o in out} <= {c["chunk_id"] for c in cands}
        assert [o["final_rank"] for o in out] == [1, 2, 3]


def test_search_returns_scores_and_candidate_pool(collection):
    out = V.search("What is the minimum attendance required?", "Student", top_k=3)
    assert out and out[0]["doc_id"] == "DOC_HANDBOOK_2026"
    assert all("rerank_score" in o and "similarity" in o and o["candidate_pool"] >= len(out) for o in out)


def test_superseded_versions_are_marked_not_current():
    reg = {
        "a_2025.txt": {"doc_id": "DOC_A_2025", "family": "A", "effective_date": "2025-07-01"},
        "a_2026.txt": {"doc_id": "DOC_A_2026", "family": "A", "effective_date": "2026-07-01"},
        "b.txt": {"doc_id": "DOC_B", "family": "B", "effective_date": "2026-01-01", "status": "SUPERSEDED"},
    }
    cur = document_currency(reg)
    assert cur["DOC_A_2026"]["is_current"] and not cur["DOC_A_2025"]["is_current"]
    assert cur["DOC_A_2025"]["superseded_by"] == "DOC_A_2026"
    assert not cur["DOC_B"]["is_current"]


def test_search_filter_excludes_superseded_by_default():
    f = V.search_filter("Student")
    assert {"is_current": True} in f["$and"] and {"visibility": "PUBLIC"} in f["$and"]


def test_embedding_outage_fails_closed(monkeypatch):
    def boom(*a, **k):
        raise embeddings.EmbeddingUnavailable("down")
    monkeypatch.setattr(vr, "cached_query_embedding", boom)
    assert V.search("anything", "Faculty") == []


def test_registry_visibility_matches_mysql_document_index():
    from backend.database.connection import SessionLocal
    from backend.database.models import InstitutionalDocument
    with SessionLocal() as db:
        rows = {d.document_id: d.visibility for d in db.query(InstitutionalDocument).all()}
    for meta in vr.DOC_METADATA_REGISTRY.values():
        assert rows.get(meta["doc_id"]) == meta["visibility"], meta["doc_id"]
