"""
Vector Database & Semantic Document Retriever
Indexes campus regulations and handbooks in ChromaDB and retrieves them with
security-first metadata pre-filtering.

Retrieval pipeline (search):
  1. Build the visibility + currency filter from the caller's authorisation
     (visibility_filter; FACULTY_ONLY only if PolicyEngine allowed it).
  2. Embed the query with the SAME embedder used at index time (embeddings.get_embedder).
  3. Chroma query with `where=` -> the filter runs INSIDE the similarity search, so
     protected chunks never enter the candidate set. Top RETRIEVAL_CANDIDATES_K (8).
  4. Re-rank only those authorised candidates (reranker.rerank) and keep the best top_k.

Collections are named by embedder + measured dimension + collection version, and carry
that metadata plus a corpus fingerprint. If the model, dimension, version or documents
change, a new collection is (re)built; vectors from different models never mix.
"""
import hashlib
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import chromadb

from backend.core.config import settings
from backend.core.logging import logger
from backend.security.policies import Persona
from backend.retrieval.embeddings import get_embedder, cached_query_embedding, EmbeddingUnavailable
from backend.retrieval import reranker

BASE_DIR = Path(__file__).resolve().parent.parent.parent
# From settings (CHROMA_PERSIST_DIR, relative to the project root unless absolute).
CHROMA_PERSIST_DIR = (settings.CHROMA_PERSIST_DIR if os.path.isabs(settings.CHROMA_PERSIST_DIR)
                      else os.path.join(BASE_DIR, settings.CHROMA_PERSIST_DIR))
DOCUMENTS_DIR = os.path.join(BASE_DIR, "knowledge", "documents")

CHUNKER_VERSION = "sections-v2"
MAX_CHUNK_CHARS = 900

# Document registry. `family` groups versions of the same document; the entry with the
# latest effective_date in a family is CURRENT, older ones are SUPERSEDED and are never
# returned by default. `status: "SUPERSEDED"` can also be set explicitly.
DOC_METADATA_REGISTRY = {
    "srm_ktr_campus_guide.txt": {
        "doc_id": "DOC_CAMPUS_GUIDE_2026",
        "title": "SRMIST Kattankulathur Campus Guide, Facilities, Transportation & Admissions",
        "category": "CAMPUS_GUIDE",
        "visibility": "PUBLIC",
        "family": "CAMPUS_GUIDE", "version": "2026.1", "effective_date": "2026-07-01",
    },
    "srm_admissions_fee_2026.txt": {
        "doc_id": "DOC_ADMISSIONS_FEE_2026",
        "title": "SRMIST Admissions, SRMJEEE Eligibility, Fee Slabs & Scholarship Guidelines",
        "category": "ADMISSIONS",
        "visibility": "PUBLIC",
        "family": "ADMISSIONS_FEE", "version": "2026.1", "effective_date": "2026-07-01",
    },
    "student_handbook_2026.txt": {
        "doc_id": "DOC_HANDBOOK_2026",
        "title": "SRMIST Undergraduate Academic Regulations & Student Handbook 2026",
        "category": "HANDBOOK",
        "visibility": "PUBLIC",
        "family": "STUDENT_HANDBOOK", "version": "2026.1", "effective_date": "2026-07-01",
    },
    "exam_regulations_2026.txt": {
        "doc_id": "DOC_EXAM_REG_2026",
        "title": "SRMIST Examination Conduct, Evaluation Policy & Disciplinary Guidelines 2026",
        "category": "EXAM_REGULATION",
        "visibility": "PUBLIC",
        "family": "EXAM_REGULATIONS", "version": "2026.1", "effective_date": "2026-07-01",
    },
    "hostel_rules_2026.txt": {
        "doc_id": "DOC_HOSTEL_RULES_2026",
        "title": "SRMIST Campus Hostel Code of Conduct, Curfew and Maintenance Guidelines 2026",
        "category": "HOSTEL",
        "visibility": "PUBLIC",
        "family": "HOSTEL_RULES", "version": "2026.1", "effective_date": "2026-07-01",
    },
    "faculty_circular_101.txt": {
        "doc_id": "DOC_ADMIN_CIRCULAR_101",
        "title": "SRMIST Academic Staff Appraisal Protocol 2026-2027",
        "category": "CIRCULAR",
        "visibility": "FACULTY_ONLY",
        "family": "FACULTY_APPRAISAL_CIRCULAR", "version": "2026.1", "effective_date": "2026-08-15",
    },
}

_SECTION_RE = re.compile(r"(?m)^(\d{1,2})\.\s+(.+)$")


def document_currency(registry: Dict[str, Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """Returns {doc_id: {"is_current": bool, "superseded_by": str|None}} for the registry."""
    by_family: Dict[str, List[Dict[str, Any]]] = {}
    for meta in registry.values():
        by_family.setdefault(meta.get("family", meta["doc_id"]), []).append(meta)
    out: Dict[str, Dict[str, Any]] = {}
    for members in by_family.values():
        live = [m for m in members if m.get("status", "CURRENT") != "SUPERSEDED"]
        newest = max(live, key=lambda m: m.get("effective_date", "")) if live else None
        for m in members:
            current = newest is not None and m["doc_id"] == newest["doc_id"]
            out[m["doc_id"]] = {"is_current": current,
                                "superseded_by": None if current or newest is None else newest["doc_id"]}
    return out


class CampusVectorRetriever:
    """Manages semantic indexing and permission-filtered vector retrieval."""
    _client = None
    _collection = None
    _collection_name: Optional[str] = None

    # ------------------------------------------------------------------ store
    @classmethod
    def get_client(cls):
        if cls._client is None:
            os.makedirs(CHROMA_PERSIST_DIR, exist_ok=True)
            cls._client = chromadb.PersistentClient(path=CHROMA_PERSIST_DIR)
        return cls._client

    @classmethod
    def collection_name(cls) -> str:
        emb = get_embedder()
        name = f"campus_docs_{emb.identity}_d{emb.dimension}_v{settings.VECTOR_COLLECTION_VERSION}"
        return re.sub(r"[^a-zA-Z0-9_-]", "-", name)[:120]

    @classmethod
    def corpus_fingerprint(cls) -> str:
        h = hashlib.sha256(CHUNKER_VERSION.encode())
        for filename, meta in sorted(DOC_METADATA_REGISTRY.items()):
            h.update(repr(sorted(meta.items())).encode())
            fp = os.path.join(DOCUMENTS_DIR, filename)
            if os.path.exists(fp):
                h.update(Path(fp).read_bytes())
        return h.hexdigest()[:16]

    @classmethod
    def get_collection(cls):
        """Returns the collection for the configured embedder, (re)building it when the
        model, dimension, version or corpus changed."""
        name = cls.collection_name()
        if cls._collection is not None and cls._collection_name == name:
            return cls._collection
        client = cls.get_client()
        col = client.get_or_create_collection(name=name, metadata={"hnsw:space": "cosine"}, embedding_function=None)
        meta = col.metadata or {}
        if col.count() == 0 or meta.get("corpus_fingerprint") != cls.corpus_fingerprint():
            cls._collection, cls._collection_name = col, name
            cls.index_all_documents()
        else:
            cls._collection, cls._collection_name = col, name
        return cls._collection

    @classmethod
    def collection_info(cls) -> Dict[str, Any]:
        """Metadata describing the active collection (for health / dashboard / docs)."""
        try:
            col = cls.get_collection()
            m = dict(col.metadata or {})
            m.update({"collection": col.name, "chunks": col.count(), "status": "ready"})
            return m
        except Exception as e:
            return {"status": "unavailable", "error": type(e).__name__,
                    "embedding_provider": settings.EMBEDDING_PROVIDER,
                    "embedding_model": settings.OLLAMA_EMBEDDING_MODEL}

    # ------------------------------------------------------------------ chunking
    @classmethod
    def chunk_sections(cls, text: str) -> List[Dict[str, str]]:
        """Splits a document on its numbered section headings ("1. Title"). Long sections
        are split on paragraph boundaries. Returns [{"section": ..., "text": ...}]."""
        matches = list(_SECTION_RE.finditer(text))
        if not matches:
            return [{"section": "Body", "text": p} for p in cls.chunk_text(text)]
        sections = []
        for i, m in enumerate(matches):
            end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
            body = text[m.start():end].strip()
            title = f"{m.group(1)}. {m.group(2).strip()}"
            if len(body) <= MAX_CHUNK_CHARS:
                sections.append({"section": title, "text": body})
                continue
            part, buf = 1, ""
            for para in re.split(r"\n\s*\n|\n(?=- )", body):
                if buf and len(buf) + len(para) > MAX_CHUNK_CHARS:
                    sections.append({"section": f"{title} (part {part})", "text": buf.strip()})
                    part, buf = part + 1, f"{title}\n"
                buf += para.strip() + "\n"
            if buf.strip():
                sections.append({"section": f"{title} (part {part})" if part > 1 else title, "text": buf.strip()})
        return sections

    @classmethod
    def chunk_text(cls, text: str, min_chunk_size: int = 150) -> List[str]:
        """Paragraph chunker (used for documents without numbered sections)."""
        paragraphs = re.split(r'\n\s*\n', text)
        chunks, current = [], ""
        for p in paragraphs:
            cleaned = p.strip()
            if not cleaned:
                continue
            if len(current) + len(cleaned) < 600:
                current = f"{current}\n\n{cleaned}".strip()
            else:
                if len(current) >= min_chunk_size:
                    chunks.append(current)
                current = cleaned
        if current and len(current) >= min_chunk_size:
            chunks.append(current)
        elif current and chunks:
            chunks[-1] = f"{chunks[-1]}\n\n{current}"
        elif current:
            chunks.append(current)
        return chunks

    # ------------------------------------------------------------------ indexing
    @classmethod
    def index_all_documents(cls) -> int:
        """(Re)indexes all registered documents into the active collection with the
        configured embedder. Stale chunks are removed. Returns the chunk count."""
        if not os.path.exists(DOCUMENTS_DIR):
            logger.warning(f"Documents directory {DOCUMENTS_DIR} does not exist.")
            return 0
        emb = get_embedder()
        name = cls.collection_name()
        client = cls.get_client()
        col = client.get_or_create_collection(name=name, metadata={"hnsw:space": "cosine"}, embedding_function=None)

        currency = document_currency(DOC_METADATA_REGISTRY)
        ids, docs, metas = [], [], []
        for filename, meta in DOC_METADATA_REGISTRY.items():
            filepath = os.path.join(DOCUMENTS_DIR, filename)
            if not os.path.exists(filepath):
                logger.warning(f"File {filepath} not found for indexing.")
                continue
            text = Path(filepath).read_text(encoding="utf-8")
            for idx, sec in enumerate(cls.chunk_sections(text), 1):
                chunk_id = f"{meta['doc_id']}_c{idx:02d}"
                cur = currency[meta["doc_id"]]
                ids.append(chunk_id)
                docs.append(sec["text"])
                metas.append({
                    "chunk_id": chunk_id, "doc_id": meta["doc_id"], "title": meta["title"],
                    "category": meta["category"], "visibility": meta["visibility"],
                    "source_file": filename, "section": sec["section"],
                    "version": meta.get("version", "1"), "effective_date": meta.get("effective_date", ""),
                    "is_current": bool(cur["is_current"]), "superseded_by": cur["superseded_by"] or "",
                    "embedding_model": emb.model,
                })
        if not ids:
            return 0
        vectors = emb.embed(docs)
        existing = set(col.get(include=[]).get("ids", []))
        stale = sorted(existing - set(ids))
        if stale:
            col.delete(ids=stale)
        col.upsert(ids=ids, documents=docs, metadatas=metas, embeddings=vectors)
        col.modify(metadata={
            "embedding_provider": emb.provider, "embedding_model": emb.model,
            "embedding_dimension": len(vectors[0]), "collection_version": settings.VECTOR_COLLECTION_VERSION,
            "chunker_version": CHUNKER_VERSION, "corpus_fingerprint": cls.corpus_fingerprint(),
            "indexed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        })
        cls._collection, cls._collection_name = col, name
        logger.info(f"Indexed {len(ids)} chunks into '{name}' with {emb.provider}:{emb.model} "
                    f"({len(vectors[0])}-d).")
        return len(ids)

    # ------------------------------------------------------------------ filters
    @staticmethod
    def visibility_filter(caller_persona: str, faculty_docs_allowed: Optional[bool] = None) -> Dict[str, Any]:
        """
        Security pre-filter shared by search and catalog listing. Never returns "no filter".
        faculty_docs_allowed comes from PolicyEngine.can_read_faculty_documents (persona +
        admin duties). If a caller does not pass it, only Faculty get FACULTY_ONLY chunks:
        administrators default to PUBLIC, because their access depends on duty grants.
        """
        if faculty_docs_allowed is None:
            faculty_docs_allowed = caller_persona == Persona.FACULTY.value
        if faculty_docs_allowed:
            return {"visibility": {"$in": ["PUBLIC", "FACULTY_ONLY"]}}
        return {"visibility": "PUBLIC"}

    @classmethod
    def search_filter(cls, caller_persona: str, faculty_docs_allowed: Optional[bool] = None,
                      include_superseded: bool = False) -> Dict[str, Any]:
        vis = cls.visibility_filter(caller_persona, faculty_docs_allowed)
        if include_superseded:
            return vis
        return {"$and": [vis, {"is_current": True}]}

    @classmethod
    def list_chunks(cls, caller_persona: str, faculty_docs_allowed: Optional[bool] = None) -> List[Dict[str, Any]]:
        """Lists indexed chunks the caller is allowed to see."""
        collection = cls.get_collection()
        data = collection.get(where=cls.visibility_filter(caller_persona, faculty_docs_allowed))
        return [
            {
                "chunk_id": cid, "doc_id": meta.get("doc_id"), "title": meta.get("title"),
                "category": meta.get("category"), "visibility": meta.get("visibility"),
                "source_file": meta.get("source_file"), "section": meta.get("section"),
                "version": meta.get("version"), "effective_date": meta.get("effective_date"),
                "is_current": meta.get("is_current"), "content": doc,
            }
            for cid, meta, doc in zip(data.get("ids", []), data.get("metadatas", []), data.get("documents", []))
        ]

    # ------------------------------------------------------------------ search
    @classmethod
    def search(
        cls,
        query: str,
        caller_persona: str,
        top_k: int = 3,
        faculty_docs_allowed: Optional[bool] = None,
        candidate_k: Optional[int] = None,
        rerank_strategy: Optional[str] = None,
        prefer_categories: Optional[set] = None,
    ) -> List[Dict[str, Any]]:
        """
        Semantic search with MANDATORY security-first metadata pre-filtering, then
        re-ranking of the authorised candidates only.
        - Students, Parents, Visitors can NEVER retrieve 'FACULTY_ONLY' chunks.
        - Faculty (and admins with a granting duty) can retrieve 'PUBLIC' and 'FACULTY_ONLY'.
        Fails closed: if the embedding model is unavailable, returns [].
        """
        candidate_k = max(candidate_k or settings.RETRIEVAL_CANDIDATES_K, top_k)
        where_clause = cls.search_filter(caller_persona, faculty_docs_allowed)
        try:
            collection = cls.get_collection()
            emb = get_embedder()
            qvec = list(cached_query_embedding(emb.identity, query))
            results = collection.query(query_embeddings=[qvec], n_results=candidate_k, where=where_clause)
        except EmbeddingUnavailable as e:
            logger.error(f"Vector search skipped: {e}")
            return []
        except Exception as e:
            logger.error(f"Vector search failed: {e}", exc_info=True)
            return []

        candidates = []
        if results and results.get("documents") and results["documents"][0]:
            docs = results["documents"][0]
            metas = results["metadatas"][0]
            distances = results["distances"][0] if results.get("distances") else [1.0] * len(docs)
            for doc_text, meta, dist, cid in zip(docs, metas, distances, results["ids"][0]):
                candidates.append({
                    "chunk_id": cid,
                    "doc_id": meta.get("doc_id"),
                    "title": meta.get("title"),
                    "category": meta.get("category"),
                    "visibility": meta.get("visibility"),
                    "section": meta.get("section"),
                    "version": meta.get("version"),
                    "effective_date": meta.get("effective_date"),
                    "is_current": meta.get("is_current"),
                    "embedding_model": meta.get("embedding_model"),
                    "content": doc_text,
                    "distance": round(float(dist), 4),
                    "similarity": round(1.0 - float(dist), 4),
                    "citation_tag": f"[{meta.get('doc_id')}#{cid}]",
                })
        # Defence in depth: drop anything the filter should have excluded (never expected).
        allowed_vis = {"PUBLIC", "FACULTY_ONLY"} if "$in" in str(where_clause) else {"PUBLIC"}
        candidates = [c for c in candidates if c["visibility"] in allowed_vis and c.get("is_current", True)]
        ranked = reranker.rerank(query, candidates, final_k=top_k, strategy=rerank_strategy,
                                 prefer_categories=prefer_categories)
        for r in ranked:
            r["candidate_pool"] = len(candidates)
        return ranked
