# ADR 0002: Local Vector Store Selection — ChromaDB vs. FAISS

## Status
Accepted (with Extensible Abstraction Interface)

## Context
The Hybrid GraphRAG architecture requires a local vector database to index and semantically retrieve unstructured university documents, such as academic regulations, student handbooks, hostel guidelines, and departmental circulars. 

Crucially, **Axiom 2 (Authorization Precedence)** mandates that vector search must support **index-level metadata pre-filtering** (e.g., `visibility = 'PUBLIC'`, or `access_scope IN ('STUDENT_ALL', 'FACULTY_ALL')`). If a vector database cannot enforce strict boolean metadata filters *before* computing distance metrics, unauthorized document chunks could be selected in top-$k$ candidate sets.

We compared the two leading local options: **ChromaDB** and **FAISS (Facebook AI Similarity Search)**.

---

## Comparative Analysis

| Evaluation Dimension | ChromaDB | FAISS | Architectural Impact |
|---|---|---|---|
| **Metadata Filtering** | Native, rich pre-filtering (`$and`, `$or`, `$in`, `$eq`). | Lacks native document metadata engine; requires external ID-to-metadata mapping. | **Decisive**: ChromaDB natively enforces access scope filters at the index query layer. |
| **Persistence** | Embedded SQLite + DuckDB/Parquet; zero-config local directory persistence. | File-based index binary (`.index`); metadata must be persisted separately in SQLite. | ChromaDB offers unified chunk and embedding storage out of the box. |
| **Windows Compatibility**| Pure Python / Wheels (`pip install chromadb`); seamless on Windows 11. | `faiss-cpu` available on Windows, but C++ builds can have compiler dependencies. | ChromaDB installs reliably in Python 3.10+ on Windows. |
| **Memory Footprint** | ~150–300 MB RAM for 1,000–10,000 document chunks. | Extremely lightweight (~50–100 MB RAM). | Both fit comfortably within the 16 GB laptop RAM budget. |
| **Search Latency** | 5–15 ms for typical institutional corpora (< 100K chunks). | 1–3 ms (highly optimized C++ vector routines). | Latency difference is negligible compared to LLM generation time (1–3 seconds). |
| **Prior Literature** | Successfully demonstrated in educational RAG (Paper 3, Nisanth et al., 2025). | Used in large-scale billion-vector retrieval. | Aligns with local educational research findings. |

---

## Decision

1. **Primary Selection**: We select **ChromaDB** as the default local vector database. Its native metadata pre-filtering engine allows the Policy Engine to enforce `visibility` and `access_scope` filters directly inside the index retrieval query without writing complex secondary filter layers.
2. **Architectural Abstraction**: To avoid vendor lock-in, the system accesses vector storage through an abstract Python interface (`BaseVectorRetriever`). If indexing requirements grow to millions of vectors where FAISS C++ performance is required, the underlying engine can be swapped without touching the Policy Engine or Agent Harness.

---

## Consequences

### Positive
- Strict metadata pre-filtering prevents unauthorized document chunks from ever appearing in nearest-neighbor candidates.
- Zero external daemon required; runs in-process or via lightweight local HTTP client.
- Simple local persistence in `knowledge/embeddings/`.

### Negative
- Slightly higher memory overhead compared to bare C++ FAISS index.
