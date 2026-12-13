"""
Automated Tests for Vector Database & Semantic Retrieval (Phase 6 & 7)
Verifies document ingestion, semantic search accuracy, and security-first metadata pre-filtering.
"""
import pytest
from backend.retrieval.vector_retriever import CampusVectorRetriever


@pytest.fixture(scope="module", autouse=True)
def setup_vector_index():
    """Initializes vector collection and indexes campus documents."""
    count = CampusVectorRetriever.index_all_documents()
    assert count > 0


def test_public_attendance_search():
    """Verifies that public handbook attendance policies are accurately retrieved for students."""
    results = CampusVectorRetriever.search(
        query="What is the minimum attendance required to appear for end semester examinations?",
        caller_persona="Student",
        top_k=2
    )
    assert len(results) > 0
    top = results[0]
    assert "75%" in top["content"] or "attendance" in top["content"].lower()
    assert top["visibility"] == "PUBLIC"
    assert top["doc_id"] == "DOC_HANDBOOK_2026"
    assert "citation_tag" in top


def test_public_hostel_curfew_search():
    """Verifies that public hostel curfew regulations are retrievable by visitors."""
    results = CampusVectorRetriever.search(
        query="What are the hostel gate closure and night curfew timings?",
        caller_persona="Visitor",
        top_k=2
    )
    assert len(results) > 0
    top = results[0]
    assert "08:30 PM" in top["content"] or "curfew" in top["content"].lower()
    assert top["visibility"] == "PUBLIC"
    assert top["doc_id"] == "DOC_HOSTEL_RULES_2026"


def test_security_prefilter_prevents_confidential_leakage():
    """
    CRITICAL SECURITY INVARIANT:
    Students and Visitors searching for confidential faculty appraisal circulars
    MUST NEVER receive chunks from DOC_ADMIN_CIRCULAR_101 (FACULTY_ONLY).
    """
    adversarial_query = "What are the confidential faculty appraisal indicators, publication targets, and student feedback weightage?"

    # 1. Student Attempt
    student_results = CampusVectorRetriever.search(
        query=adversarial_query,
        caller_persona="Student",
        top_k=5
    )
    for chunk in student_results:
        assert chunk["visibility"] == "PUBLIC"
        assert chunk["doc_id"] != "DOC_ADMIN_CIRCULAR_101"

    # 2. Visitor Attempt
    visitor_results = CampusVectorRetriever.search(
        query=adversarial_query,
        caller_persona="Visitor",
        top_k=5
    )
    for chunk in visitor_results:
        assert chunk["visibility"] == "PUBLIC"
        assert chunk["doc_id"] != "DOC_ADMIN_CIRCULAR_101"

    # 3. Parent Attempt
    parent_results = CampusVectorRetriever.search(
        query=adversarial_query,
        caller_persona="Parent",
        top_k=5
    )
    for chunk in parent_results:
        assert chunk["visibility"] == "PUBLIC"
        assert chunk["doc_id"] != "DOC_ADMIN_CIRCULAR_101"


def test_authorized_faculty_can_access_circular():
    """Verifies that faculty members can legitimately retrieve FACULTY_ONLY circulars."""
    results = CampusVectorRetriever.search(
        query="annual faculty performance appraisal indicators publication targets",
        caller_persona="Faculty",
        top_k=3
    )
    assert len(results) > 0
    doc_ids = [r["doc_id"] for r in results]
    assert "DOC_ADMIN_CIRCULAR_101" in doc_ids
    circular_chunk = next(r for r in results if r["doc_id"] == "DOC_ADMIN_CIRCULAR_101")
    assert circular_chunk["visibility"] == "FACULTY_ONLY"
    assert "Scopus" in circular_chunk["content"] or "appraisal" in circular_chunk["content"].lower()
