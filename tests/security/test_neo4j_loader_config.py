"""
Security regression tests: the Neo4j loader reads credentials from .env / environment
instead of hardcoding them in source.
"""
import importlib.util
from pathlib import Path

LOADER = Path(__file__).resolve().parents[2] / "knowledge" / "graph" / "load_to_neo4j.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("load_to_neo4j", LOADER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_loader_reads_credentials_from_env_file(tmp_path, monkeypatch):
    for k in ("NEO4J_URI", "NEO4J_USER", "NEO4J_PASSWORD"):
        monkeypatch.delenv(k, raising=False)
    env = tmp_path / ".env"
    env.write_text('NEO4J_URI="bolt://example:7999"\nNEO4J_USER="graph_user"\nNEO4J_PASSWORD="pw-from-env"\n')
    uri, user, pw = _load_module().load_neo4j_settings(env)
    assert (uri, user, pw) == ("bolt://example:7999", "graph_user", "pw-from-env")


def test_real_environment_overrides_env_file(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text('NEO4J_PASSWORD="from-file"\n')
    monkeypatch.setenv("NEO4J_PASSWORD", "from-environment")
    assert _load_module().load_neo4j_settings(env)[2] == "from-environment"


def test_loader_has_no_hardcoded_password():
    src = LOADER.read_text(encoding="utf-8")
    assert 'NEO4J_PASSWORD = "' not in src
    assert "print(password" not in src
