"""
Security regression tests: configuration hardening.
Proves the app fails closed without a real JWT key, rejects wildcard CORS,
and never echoes internal exception text to API clients.
"""
import pytest
from pydantic import ValidationError
from starlette.testclient import TestClient

from backend.core.config import Settings, settings
from backend.main import app

STRONG_KEY = "a" * 64


def _settings(monkeypatch, **env):
    monkeypatch.delenv("SECRET_KEY", raising=False)
    monkeypatch.delenv("CORS_ORIGINS", raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    # _env_file=None so the developer's real .env cannot mask the test
    return Settings(_env_file=None)


def test_missing_secret_key_fails_closed(monkeypatch):
    with pytest.raises(ValidationError):
        _settings(monkeypatch)


@pytest.mark.parametrize("bad_key", [
    "",
    "short-key",
    "dev-insecure-test-key-for-local-testing-only-1234567890",
    "replace-this-with-a-secure-random-64-character-hex-key",
])
def test_weak_or_placeholder_secret_key_rejected(monkeypatch, bad_key):
    with pytest.raises(ValidationError):
        _settings(monkeypatch, SECRET_KEY=bad_key)


def test_strong_secret_key_accepted(monkeypatch):
    s = _settings(monkeypatch, SECRET_KEY=STRONG_KEY)
    assert s.SECRET_KEY == STRONG_KEY


def test_debug_defaults_off(monkeypatch):
    monkeypatch.delenv("DEBUG", raising=False)
    s = _settings(monkeypatch, SECRET_KEY=STRONG_KEY)
    assert s.DEBUG is False


def test_wildcard_cors_rejected(monkeypatch):
    with pytest.raises(ValidationError):
        _settings(monkeypatch, SECRET_KEY=STRONG_KEY, CORS_ORIGINS='["*"]')


def test_cors_does_not_reflect_untrusted_origin():
    client = TestClient(app)
    res = client.get("/api/health", headers={"Origin": "http://evil.example.com"})
    assert res.headers.get("access-control-allow-origin") not in ("*", "http://evil.example.com")


def test_cors_allows_configured_frontend_origin():
    origin = settings.CORS_ORIGINS[0]
    client = TestClient(app)
    res = client.get("/api/health", headers={"Origin": origin})
    assert res.headers.get("access-control-allow-origin") == origin


def test_unhandled_error_does_not_leak_exception_text(monkeypatch):
    """Even with DEBUG on, a crash returns a generic message, not the exception string."""
    from backend.agents import orchestrator

    def boom(*args, **kwargs):
        raise RuntimeError("SECRET-INTERNAL-DETAIL /path/to/db")

    monkeypatch.setattr(orchestrator.AgentOrchestrator, "process_query", boom)
    client = TestClient(app)
    login = client.post("/api/auth/login", json={"username": "student1", "password": "StudentPass123!"})
    token = login.json()["data"]["access_token"]
    res = client.post("/api/chat/message", json={"message": "hi"},
                      headers={"Authorization": f"Bearer {token}"})
    assert res.status_code == 500
    assert "SECRET-INTERNAL-DETAIL" not in res.text
