"""
Automated Tests for Campus Knowledge Graph Retriever (Phase 5)
Verifies ReBAC graph verification, academic network discovery, and curriculum path traversals.
"""
import pytest
from backend.retrieval.graph_retriever import CampusGraphRetriever


def test_parent_of_rebac_verification():
    """
    CRITICAL ReBAC GROUND TRUTH:
    PAR_001 is linked to RA2611003010001.
    PAR_001 MUST NOT be linked to RA2611003010002.
    """
    assert CampusGraphRetriever.verify_parent_of("PAR_001", "RA2611003010001") is True
    assert CampusGraphRetriever.verify_parent_of("PAR_001", "RA2611003010002") is False

    assert CampusGraphRetriever.verify_parent_of("PAR_002", "RA2611003010002") is True
    assert CampusGraphRetriever.verify_parent_of("PAR_002", "RA2611003010001") is False

    assert CampusGraphRetriever.verify_parent_of("PAR_GHOST", "RA2611003010001") is False


def test_faculty_teaches_rebac_verification():
    """
    CRITICAL ReBAC GROUND TRUTH:
    FAC_CSE_101 teaches CSE301J and CSE302J.
    FAC_CSE_101 DOES NOT teach CSE303J or CSE304J.
    """
    # By course code
    assert CampusGraphRetriever.verify_faculty_teaches("FAC_CSE_101", "CSE301J") is True
    assert CampusGraphRetriever.verify_faculty_teaches("FAC_CSE_101", "CSE302J") is True
    assert CampusGraphRetriever.verify_faculty_teaches("FAC_CSE_101", "CSE303J") is False

    # By course ID
    assert CampusGraphRetriever.verify_faculty_teaches("FAC_CSE_101", "18CSE301J") is True
    assert CampusGraphRetriever.verify_faculty_teaches("FAC_CSE_102", "18CSE303J") is True
    assert CampusGraphRetriever.verify_faculty_teaches("FAC_CSE_102", "18CSE301J") is False

    assert CampusGraphRetriever.verify_faculty_teaches("FAC_GHOST", "CSE301J") is False


def test_student_academic_network_traversal():
    """Verifies multi-hop graph traversal for a student's enrolled courses and faculty."""
    network = CampusGraphRetriever.get_student_academic_network("RA2611003010001")
    assert network["student_id"] == "RA2611003010001"
    assert network["name"] == "Aarav Sharma"
    assert network["department"] == "Computer Science & Engineering"
    assert len(network["enrolled_courses"]) == 3

    # Check course codes
    codes = [c["course_code"] for c in network["enrolled_courses"]]
    assert "CSE301J" in codes
    assert "CSE302J" in codes
    assert "CSE303J" in codes

    # Check instructor metadata attached via graph edge
    cse301 = next(c for c in network["enrolled_courses"] if c["course_code"] == "CSE301J")
    assert cse301["instructor"]["faculty_id"] == "FAC_CSE_101"
    assert cse301["instructor"]["cabin"] == "TP-704"


def test_course_prerequisites_traversal():
    """Verifies curriculum topology traversals."""
    # CSE304J requires CSE301J
    prereqs = CampusGraphRetriever.get_course_prerequisites("CSE304J")
    assert len(prereqs) == 1
    assert prereqs[0]["course_code"] == "CSE301J"

    # CSE301J has no prerequisites
    no_prereqs = CampusGraphRetriever.get_course_prerequisites("CSE301J")
    assert len(no_prereqs) == 0


def test_faculty_curriculum_topology():
    """Verifies faculty teaching assignments and enrolled student counts."""
    topology = CampusGraphRetriever.get_faculty_curriculum_topology("FAC_CSE_101")
    assert len(topology) == 2
    for t in topology:
        assert t["enrolled_students"] >= 1
