"""
Store Inspection Utility (CLI Tool)
Permission-Aware Campus Helpdesk with Hybrid GraphRAG
SRM Institute of Science and Technology - Department of Computer Science & Engineering

Usage:
    python -m backend.retrieval.inspect_stores
    python -m backend.retrieval.inspect_stores --chroma
    python -m backend.retrieval.inspect_stores --graph
"""
import sys
import os
from pathlib import Path

# Ensure UTF-8 output for Windows console
if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if sys.stderr and hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

# Add project root to path
BASE_DIR = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(BASE_DIR))

import chromadb
from backend.retrieval.graph_retriever import CampusGraphRetriever
from backend.retrieval.vector_retriever import CHROMA_PERSIST_DIR, CampusVectorRetriever


def inspect_chromadb():
    print("=" * 70)
    print("📚 CHROMADB VECTOR STORE INSPECTION")
    print("=" * 70)
    print(f"Physical Path: {CHROMA_PERSIST_DIR}")
    sqlite_file = os.path.join(CHROMA_PERSIST_DIR, "chroma.sqlite3")
    print(f"SQLite Metadata DB: {sqlite_file} (Exists: {os.path.exists(sqlite_file)})")

    client = chromadb.PersistentClient(path=CHROMA_PERSIST_DIR)
    collections = client.list_collections()
    print(f"Collections Found: {[c.name for c in collections]}")

    if not collections:
        print("No collections found in ChromaDB.")
        return

    col = CampusVectorRetriever.get_collection()
    print(f"Active collection: {col.name}  metadata: {col.metadata}")
    count = col.count()
    print(f"Total Document Chunks Indexed: {count}")
    print("-" * 70)

    data = col.get()
    ids = data.get("ids", [])
    metas = data.get("metadatas", [])
    docs = data.get("documents", [])

    public_chunks = sum(1 for m in metas if m.get("visibility") == "PUBLIC")
    faculty_chunks = sum(1 for m in metas if m.get("visibility") == "FACULTY_ONLY")
    print(f"Security Scope Breakdown: {public_chunks} PUBLIC, {faculty_chunks} FACULTY_ONLY")
    print("-" * 70)

    for i, (cid, meta, doc) in enumerate(zip(ids, metas, docs)):
        vis = meta.get("visibility", "UNKNOWN")
        vis_tag = "[PUBLIC]" if vis == "PUBLIC" else "[FACULTY_ONLY (CONFIDENTIAL)]"
        title = meta.get("title", "Untitled")
        category = meta.get("category", "General")
        preview = doc.strip().replace("\n", " ")[:120]
        print(f"[{i+1:02d}] {cid:<26} {vis_tag:<28} | {category}")
        print(f"     Title  : {title}")
        print(f"     Preview: {preview}...")
        print()


def inspect_graph():
    print("=" * 70)
    print("🕸️ NEO4J KNOWLEDGE GRAPH INSPECTION")
    print("=" * 70)
    cypher_file = os.path.join(BASE_DIR, "knowledge", "graph", "init_graph.cypher")
    print(f"Cypher Seed File: {cypher_file} (Exists: {os.path.exists(cypher_file)})")

    driver = CampusGraphRetriever.get_driver()
    if driver:
        print("🟢 Status: Connected to Live Neo4j Bolt Instance (bolt://127.0.0.1:7687)")
        try:
            with driver.session() as session:
                node_res = session.run("MATCH (n) RETURN labels(n)[0] AS label, count(n) AS count").data()
                print("Live Neo4j Node Counts:")
                for r in node_res:
                    print(f"  - {r['label']}: {r['count']}")

                rel_res = session.run("MATCH ()-[r]->() RETURN type(r) AS rel_type, count(r) AS count").data()
                print("Live Neo4j Relationship Counts:")
                for r in rel_res:
                    print(f"  - {r['rel_type']}: {r['count']}")
        except Exception as e:
            print(f"Error querying live Neo4j: {e}")
    else:
        print("Status: Neo4j is offline (bolt 7687). There is no in-memory substitute;")
        print("graph evidence is omitted from answers until Neo4j is running again.")

    print("\n" + "=" * 70)
    print("NEO4J DESKTOP VIEWING INSTRUCTIONS:")
    print("1. Open Neo4j Desktop -> Start your local DBMS.")
    print("2. Open Neo4j Browser at: http://localhost:7474")
    print(r"3. Refresh the graph from MySQL: .venv\Scripts\python.exe -m backend.database.graph_sync --apply")
    print("4. Visualize the entire graph using Cypher query:")
    print("   MATCH (n)-[r]->(m) RETURN n, r, m;")
    print("=" * 70)


def main():
    args = sys.argv[1:]
    if "--chroma" in args:
        inspect_chromadb()
    elif "--graph" in args:
        inspect_graph()
    else:
        inspect_graph()
        print("\n")
        inspect_chromadb()


if __name__ == "__main__":
    main()
