"""
Core Configuration Module
Loads and validates application settings using Pydantic Settings.
"""
from pathlib import Path
from typing import List, Optional
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Placeholder values that must never be accepted as a real signing key.
_INSECURE_SECRET_KEYS = {
    "replace-this-with-a-secure-random-64-character-hex-key",
    "dev-insecure-test-key-for-local-testing-only-1234567890",
    "changeme",
    "secret",
}
_MIN_SECRET_KEY_LENGTH = 32


class Settings(BaseSettings):
    # Application Info
    APP_NAME: str = "SRM KTR Campus Assistant"
    APP_ENV: str = "development"
    DEBUG: bool = False
    API_HOST: str = "127.0.0.1"
    API_PORT: int = 8000

    # Security & Tokens
    # No default on purpose: the app refuses to start without a real key (fail closed).
    SECRET_KEY: str
    ALGORITHM: str = "HS256"
    SESSION_EXPIRE_MINUTES: int = 120

    # CORS: explicit origins only (never "*" together with credentials).
    # Set as a JSON list in .env, e.g. CORS_ORIGINS=["http://localhost:8501"]
    CORS_ORIGINS: List[str] = ["http://localhost:8501", "http://127.0.0.1:8501"]

    # MySQL Database Settings
    MYSQL_HOST: str = "127.0.0.1"
    MYSQL_PORT: int = 3306
    MYSQL_USER: str = "root"
    MYSQL_PASSWORD: str = ""
    MYSQL_DATABASE: str = "campus_helpdesk_db"

    # Database Fallback
    # Off by default: MySQL is the system of record. Turn on only for offline demos;
    # when it kicks in, the app logs an error banner and /api/health reports it.
    USE_SQLITE_FALLBACK: bool = False
    SQLITE_PATH: str = "database/campus_helpdesk.db"

    # ReBAC graph confirmation: relationships verified in MySQL are re-checked in Neo4j.
    # A disagreement always denies. If True, an unreachable graph also denies (strict).
    REBAC_REQUIRE_GRAPH: bool = False

    # Neo4j Graph Database
    NEO4J_URI: str = "bolt://127.0.0.1:7687"
    NEO4J_USER: str = "neo4j"
    NEO4J_PASSWORD: str = "password"

    # Local LLM Runtime (Ollama)
    OLLAMA_BASE_URL: str = "http://127.0.0.1:11434"
    OLLAMA_DEFAULT_MODEL: str = "qwen2.5:3b"
    OLLAMA_BENCHMARK_MODEL: str = "qwen3:4b"   # comparison model for evaluation.generation_eval only
    OLLAMA_EMBEDDING_MODEL: str = "embeddinggemma"
    OLLAMA_REQUEST_TIMEOUT: int = 180   # CPU inference of section-level answers can exceed 120 s
    # Context window passed to Ollama as num_ctx on every generation call.
    # How long Ollama keeps models loaded after a request (default 5m caused 15-25 s cold starts).
    OLLAMA_KEEP_ALIVE: str = "30m"
    OLLAMA_NUM_CTX: int = 8192   # 4096 truncated large section records (measured 2026-11-20)

    # Vector Database
    VECTOR_STORE_TYPE: str = "chroma"
    CHROMA_PERSIST_DIR: str = "knowledge/embeddings/chroma_db"   # read by vector_retriever
    # Embeddings: "ollama" uses OLLAMA_EMBEDDING_MODEL; "chroma_default" uses all-MiniLM-L6-v2.
    EMBEDDING_PROVIDER: str = "ollama"
    VECTOR_COLLECTION_VERSION: str = "2"
    # Retrieval: authorised top-K candidates, then re-rank down to the final evidence set.
    RETRIEVAL_CANDIDATES_K: int = 8
    RETRIEVAL_FINAL_K: int = 3
    RERANKER: str = "cross_encoder"          # cross_encoder | lexical | none
    RERANKER_MODEL: str = "cross-encoder/ms-marco-MiniLM-L-6-v2"
    # Cross-encoder relevance floor: chunks scoring below it are not used as evidence.
    RERANK_MIN_SCORE: float = -8.0

    # Rate limiting (in-process sliding windows)
    RATE_LIMIT_ENABLED: bool = True
    RATE_LIMIT_LOGIN_WINDOW_SECONDS: int = 300
    RATE_LIMIT_LOGIN_FAILURES_PER_USER: int = 5
    RATE_LIMIT_LOGIN_FAILURES_PER_IP: int = 20
    RATE_LIMIT_CHAT_PER_MINUTE: int = 30
    RATE_LIMIT_SENSITIVE_PER_MINUTE: int = 60
    RATE_LIMIT_HISTORY_PER_MINUTE: int = 240   # conversation list/open/rename (UI reruns often)
    MAX_REQUEST_BYTES: int = 65536

    # Audit chain key. If empty, a key is derived from SECRET_KEY.
    AUDIT_HMAC_KEY: str = ""

    # Graph evidence: answers read relationships from live Neo4j. If the graph is down,
    # graph evidence is omitted (never substituted from another store).
    GRAPH_MAX_HOPS: int = 3
    GRAPH_QUERY_LIMIT: int = 50

    # Logging & Observability
    LOG_LEVEL: str = "INFO"
    AUDIT_LOG_FILE: str = "logs/audit_decision.log"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore"
    )

    @field_validator("SECRET_KEY")
    @classmethod
    def _secret_key_must_be_strong(cls, v: str) -> str:
        v = (v or "").strip()
        if not v or v in _INSECURE_SECRET_KEYS or len(v) < _MIN_SECRET_KEY_LENGTH:
            raise ValueError(
                "SECRET_KEY is missing, a placeholder, or shorter than "
                f"{_MIN_SECRET_KEY_LENGTH} characters. Generate one with: "
                "python -c \"import secrets; print(secrets.token_hex(32))\" and put it in .env"
            )
        return v

    @field_validator("CORS_ORIGINS")
    @classmethod
    def _no_wildcard_origin(cls, v: List[str]) -> List[str]:
        if any(o.strip() == "*" for o in v):
            raise ValueError("CORS_ORIGINS must list explicit origins; '*' is not allowed with credentials.")
        return v

    @property
    def mysql_connection_url(self) -> str:
        """Returns standard MySQL SQLAlchemy URL."""
        if self.MYSQL_PASSWORD:
            return f"mysql+pymysql://{self.MYSQL_USER}:{self.MYSQL_PASSWORD}@{self.MYSQL_HOST}:{self.MYSQL_PORT}/{self.MYSQL_DATABASE}"
        return f"mysql+pymysql://{self.MYSQL_USER}@{self.MYSQL_HOST}:{self.MYSQL_PORT}/{self.MYSQL_DATABASE}"

    @property
    def sqlite_connection_url(self) -> str:
        """Returns SQLite SQLAlchemy URL."""
        db_path = Path(self.SQLITE_PATH)
        db_path.parent.mkdir(parents=True, exist_ok=True)
        return f"sqlite:///{db_path.as_posix()}"


# Global Singleton Settings Instance
settings = Settings()
