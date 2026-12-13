"""
Automated Tests for Core Backend Foundation (Phase 1)
Tests API startup, health-check endpoints, error handlers, and middleware.
"""
import pytest
from fastapi.testclient import TestClient
from backend.main import app


@pytest.fixture
def client():
    return TestClient(app)


def test_root_endpoint(client):
    """Verifies that the root endpoint returns 200 and institutional metadata."""
    response = client.get("/")
    assert response.status_code == 200
    data = response.json()
    assert data["success"] is True
    assert data["status_code"] == 200
    assert "SRM Institute of Science and Technology" in data["data"]["institution"]
    assert "X-Request-ID" in response.headers
    assert "X-Process-Time-MS" in response.headers


def test_liveness_probe(client):
    """Verifies that /api/health/live returns operational status."""
    response = client.get("/api/health/live")
    assert response.status_code == 200
    data = response.json()
    assert data["success"] is True
    assert data["data"]["alive"] is True


def test_full_health_check(client):
    """Verifies that the full health check inspects relational DB, Neo4j, and Ollama."""
    response = client.get("/api/health")
    # Status code is 200 if relational DB connects (SQLite fallback enabled)
    assert response.status_code in (200, 503)
    data = response.json()
    assert "relational_db" in data["data"]
    assert "graph_db" in data["data"]
    assert "local_llm_runtime" in data["data"]
    assert data["data"]["relational_db"]["connected"] is True


def test_custom_request_id_propagation(client):
    """Verifies that client-supplied X-Request-ID is preserved in response headers."""
    custom_id = "test-req-12345"
    response = client.get("/", headers={"X-Request-ID": custom_id})
    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == custom_id


def test_404_error_envelope(client):
    """Verifies that 404 errors return a standardized APIResponse envelope."""
    response = client.get("/api/non-existent-endpoint")
    assert response.status_code == 404
    data = response.json()
    assert data["success"] is False
    assert data["status_code"] == 404
    assert data["message"] == "Not Found"
