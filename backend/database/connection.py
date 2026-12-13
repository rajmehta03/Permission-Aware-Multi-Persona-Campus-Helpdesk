"""
Database Connection Manager
Provides unified connection pooling for Relational (MySQL/SQLite) and Neo4j Graph DBs.
"""
import logging
import socket
from typing import Generator, Dict, Any
from sqlalchemy import create_engine, text
from sqlalchemy.orm import declarative_base, sessionmaker, Session
from neo4j import GraphDatabase, Driver
from backend.core.config import settings
from backend.core.logging import logger

Base = declarative_base()

# The Neo4j driver logs server notifications (e.g. 'relationship type does not exist yet')
# as warnings; they are not errors for this app.
logging.getLogger("neo4j").setLevel(logging.ERROR)


def _is_port_open(host: str, port: int, timeout: float = 0.5) -> bool:
    """Fast non-blocking socket test to check if a service is actively listening."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except (socket.timeout, ConnectionRefusedError, OSError):
        return False


# ------------------------------------------------------------------------------
# 1. Relational Engine Initialization (MySQL with SQLite Auto-Fallback)
# ------------------------------------------------------------------------------
_engine = None
_active_db_type = "unknown"
_fallback_reason: str | None = None


def init_relational_engine():
    global _engine, _active_db_type, _fallback_reason
    if _engine is not None:
        return _engine
    mysql_error = None

    # Check if MySQL port is actively listening before connecting
    if _is_port_open(settings.MYSQL_HOST, settings.MYSQL_PORT, timeout=0.5):
        mysql_url = settings.mysql_connection_url
        try:
            candidate_engine = create_engine(
                mysql_url,
                pool_pre_ping=True,
                pool_recycle=3600,
                connect_args={"connect_timeout": 2}
            )
            with candidate_engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            _engine = candidate_engine
            _active_db_type = "mysql"
            logger.info(f"Connected successfully to MySQL at {settings.MYSQL_HOST}:{settings.MYSQL_PORT}")
            return _engine
        except Exception as e:
            # Keep only the driver's message (never the URL, which holds the password)
            mysql_error = getattr(e, "orig", e)
            mysql_error = f"{type(mysql_error).__name__}: {mysql_error}"
            logger.error(f"MySQL connection failed: {mysql_error}")
    else:
        mysql_error = f"MySQL not listening on {settings.MYSQL_HOST}:{settings.MYSQL_PORT}"
        logger.error(mysql_error)

    # Fallback to local SQLite only if explicitly allowed, and never silently
    if settings.USE_SQLITE_FALLBACK:
        sqlite_url = settings.sqlite_connection_url
        _fallback_reason = mysql_error
        logger.error(
            "\n" + "!" * 78 + "\n"
            "!! USING SQLITE FALLBACK - MySQL is NOT in use. Data here is a local copy.\n"
            f"!! Reason: {mysql_error}\n"
            "!! Fix MySQL (database/setup_mysql.py) or set USE_SQLITE_FALLBACK=False.\n"
            + "!" * 78
        )
        _engine = create_engine(
            sqlite_url,
            connect_args={"check_same_thread": False}
        )
        _active_db_type = "sqlite"
        return _engine

    raise ConnectionError(
        f"Cannot connect to MySQL ({mysql_error}) and USE_SQLITE_FALLBACK is off. "
        "Start MySQL / run database/setup_mysql.py, or enable the fallback for offline demos."
    )


engine = init_relational_engine()
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a managed database session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def check_db_health() -> Dict[str, Any]:
    """Checks relational database health and returns status dict."""
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        result = {
            "status": "healthy" if _active_db_type == "mysql" else "degraded",
            "dialect": _active_db_type,
            "connected": True,
            "fallback_active": _active_db_type == "sqlite",
        }
        if _fallback_reason:
            result["warning"] = "SQLite fallback in use; MySQL is not the active database."
        return result
    except Exception as err:
        return {
            "status": "unhealthy",
            "dialect": _active_db_type,
            "connected": False,
            "error": str(err)
        }


# ------------------------------------------------------------------------------
# 2. Neo4j Graph Database Driver
# ------------------------------------------------------------------------------
_neo4j_driver: Driver | None = None


def get_neo4j_driver() -> Driver | None:
    global _neo4j_driver
    # Checked on every call, also when a driver is cached: if Neo4j went down after start-up the
    # caller gets None at once (fail fast, then fail closed) instead of ~45 s of driver retries
    # (measured 2026-11-21 with Neo4j stopped).
    if not _is_port_open("127.0.0.1", 7687, timeout=0.5):
        return None
    if _neo4j_driver is not None:
        return _neo4j_driver

    try:
        _neo4j_driver = GraphDatabase.driver(
            settings.NEO4J_URI,
            auth=(settings.NEO4J_USER, settings.NEO4J_PASSWORD),
            connection_timeout=2.0,
            max_transaction_retry_time=3.0,
        )
        return _neo4j_driver
    except Exception as e:
        logger.warning(f"Failed to initialize Neo4j driver: {e}")
        return None


def check_neo4j_health() -> Dict[str, Any]:
    """Checks Neo4j server connectivity without blocking."""
    if not _is_port_open("127.0.0.1", 7687, timeout=0.5):
        return {
            "status": "offline",
            "connected": False,
            "error": "Neo4j service not active on bolt://127.0.0.1:7687"
        }

    driver = get_neo4j_driver()
    if driver is None:
        return {"status": "unhealthy", "connected": False, "error": "Driver uninitialized"}
    try:
        driver.verify_connectivity()
        return {"status": "healthy", "connected": True, "uri": settings.NEO4J_URI}
    except Exception as e:
        return {"status": "unhealthy", "connected": False, "error": str(e)}
