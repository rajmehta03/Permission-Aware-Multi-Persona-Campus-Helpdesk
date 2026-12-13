"""
Graph-side ReBAC verification (Neo4j).
The policy engine verifies relationships in MySQL (system of record) and then asks
Neo4j to confirm the same edge. Each function returns:
  True  -> the edge exists in the graph
  False -> the graph is reachable and the edge does NOT exist (stores disagree)
  None  -> the graph could not be asked (offline / error)
Queries run in READ transactions with parameters only.
"""
from typing import Optional

from backend.core.logging import logger


def _driver():
    from backend.database.connection import get_neo4j_driver
    return get_neo4j_driver()


def _exists(query: str, **params) -> Optional[bool]:
    driver = _driver()
    if driver is None:
        return None
    try:
        with driver.session() as s:
            return bool(s.execute_read(lambda tx: tx.run(query, **params).single()["ok"]))
    except Exception as e:
        logger.warning(f"Graph ReBAC check unavailable: {e}")
        return None


def graph_parent_of(parent_id: str, student_id: str) -> Optional[bool]:
    return _exists(
        "OPTIONAL MATCH (p:Parent {parent_id: $pid})-[r:PARENT_OF]->(s:Student {student_id: $sid}) "
        "WHERE coalesce(r.status, 'ACTIVE') = 'ACTIVE' RETURN count(r) > 0 AS ok",
        pid=parent_id, sid=student_id,
    )


def graph_teaches_student(faculty_id: str, student_id: str) -> Optional[bool]:
    """Faculty teaches a course the student is enrolled in (same section where recorded)."""
    return _exists(
        "OPTIONAL MATCH (f:Faculty {faculty_id: $fid})-[t:TEACHES]->(c:Course)<-[e:ENROLLED_IN]-"
        "(s:Student {student_id: $sid}) WHERE t.section IS NULL OR e.section IS NULL OR t.section = e.section "
        "RETURN count(c) > 0 AS ok",
        fid=faculty_id, sid=student_id,
    )


def graph_teaches(faculty_id: str, course: str) -> Optional[bool]:
    return _exists(
        "OPTIONAL MATCH (f:Faculty {faculty_id: $fid})-[r:TEACHES]->(c:Course) "
        "WHERE c.course_id = $course OR c.course_code = $course RETURN count(r) > 0 AS ok",
        fid=faculty_id, course=course,
    )
