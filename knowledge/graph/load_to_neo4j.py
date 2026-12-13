"""
Script to parse and load knowledge/graph/init_graph.cypher into live Neo4j instance.
Reads NEO4J_URI / NEO4J_USER / NEO4J_PASSWORD from the project's .env (real
environment variables take precedence) and executes constraints, node creation,
and relationship creation.
"""
import os
import sys
import re
from pathlib import Path
from typing import Optional, Tuple
from dotenv import load_dotenv
from neo4j import GraphDatabase

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CYPHER_FILE = Path(__file__).resolve().parent / "init_graph.cypher"


def load_neo4j_settings(env_file: Optional[Path] = None) -> Tuple[str, str, str]:
    """Returns (uri, user, password) from the environment / .env. Never hardcoded."""
    load_dotenv(env_file or PROJECT_ROOT / ".env", override=False)
    uri = os.getenv("NEO4J_URI", "bolt://127.0.0.1:7687")
    user = os.getenv("NEO4J_USER", "neo4j")
    password = os.getenv("NEO4J_PASSWORD", "")
    return uri, user, password


def load_cypher_to_neo4j():
    if not CYPHER_FILE.exists():
        print(f"Error: Cypher file not found at {CYPHER_FILE}")
        sys.exit(1)

    uri, user, password = load_neo4j_settings()
    print(f"Connecting to Neo4j at {uri} as '{user}'...")  # password is never printed
    # Empty password means the local instance runs with auth disabled.
    driver = GraphDatabase.driver(uri, auth=(user, password) if password else None)
    
    try:
        driver.verify_connectivity()
        print("Connected successfully to Neo4j!")
    except Exception as e:
        print(f"Connection failed: {e}")
        sys.exit(1)

    content = CYPHER_FILE.read_text(encoding="utf-8")
    
    statements = []
    current_stmt = []
    
    for line in content.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("//"):
            continue
        current_stmt.append(line)
        if stripped.endswith(";"):
            stmt_text = "\n".join(current_stmt).strip()
            if stmt_text.endswith(";"):
                stmt_text = stmt_text[:-1].strip()
            if stmt_text:
                statements.append(stmt_text)
            current_stmt = []

    print(f"Total Cypher statements to execute: {len(statements)}")

    success_count = 0
    error_count = 0

    with driver.session() as session:
        for i, stmt in enumerate(statements, 1):
            try:
                session.run(stmt)
                success_count += 1
                if i % 300 == 0 or i == len(statements):
                    print(f"Executed {i}/{len(statements)} statements...")
            except Exception as e:
                if "An equivalent constraint already exists" in str(e):
                    success_count += 1
                else:
                    print(f"Warning on statement {i}: {e}\nStmt snippet: {stmt[:100]}...")
                    error_count += 1

    print("\n" + "="*50)
    print(f"Ingestion Complete! Success: {success_count}, Errors: {error_count}")

    with driver.session() as session:
        node_counts = session.run("""
            MATCH (n)
            RETURN labels(n)[0] AS label, count(n) AS count
            ORDER BY count DESC
        """).data()
        
        rel_counts = session.run("""
            MATCH ()-[r]->()
            RETURN type(r) AS rel_type, count(r) AS count
            ORDER BY count DESC
        """).data()

        total_nodes = session.run("MATCH (n) RETURN count(n) AS total").single()["total"]
        total_rels = session.run("MATCH ()-[r]->() RETURN count(r) AS total").single()["total"]

        print(f"\n[NEO4J VERIFICATION]")
        print(f"Total Nodes: {total_nodes}")
        for r in node_counts:
            print(f"  * {r['label']}: {r['count']}")

        print(f"\nTotal Relationships: {total_rels}")
        for r in rel_counts:
            print(f"  * {r['rel_type']}: {r['count']}")
    print("="*50)

    driver.close()

if __name__ == "__main__":
    load_cypher_to_neo4j()
