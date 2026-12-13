"""
Versioned schema migrations (MySQL 8 and the SQLite fallback).

`Base.metadata.create_all` creates missing TABLES but never changes an existing one, so
column additions to tables that already hold data are done here. Each migration runs
once, is idempotent (it checks the live schema first), never drops anything, and is
recorded in `schema_migrations`.

Run explicitly:   python -m backend.database.migrations          (apply pending)
                  python -m backend.database.migrations --status (list)
The API also applies pending migrations at startup.
"""
import argparse
from typing import Callable, List, Tuple

from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

from backend.core.logging import logger


def _has_column(engine: Engine, table: str, column: str) -> bool:
    return column in {c["name"] for c in inspect(engine).get_columns(table)}


def _m_2026_11_19_01_user_password_columns(engine: Engine) -> None:
    """users.must_change_password and users.password_changed_at (session invalidation)."""
    with engine.begin() as conn:
        if not _has_column(engine, "users", "must_change_password"):
            conn.execute(text("ALTER TABLE users ADD COLUMN must_change_password BOOLEAN NOT NULL DEFAULT 0"))
        if not _has_column(engine, "users", "password_changed_at"):
            conn.execute(text("ALTER TABLE users ADD COLUMN password_changed_at DATETIME NULL"))


def _m_2026_11_19_02_conversation_tables(engine: Engine) -> None:
    """conversations, conversation_messages and password_reset_requests (new tables)."""
    from backend.database.connection import Base
    from backend.database import models
    Base.metadata.create_all(bind=engine, tables=[
        models.Conversation.__table__, models.ConversationMessage.__table__,
        models.PasswordResetRequest.__table__,
    ])


def _m_2026_11_19_03_audit_logs_user_fk(engine: Engine) -> None:
    """audit_logs.user_id: drop the foreign key to users so guest-session decisions
    (subject GUEST_..., no users row) are audited like every other decision. No data change;
    the column stays NOT NULL and indexed, and the HMAC chain already covers it."""
    insp = inspect(engine)
    fks = [fk for fk in insp.get_foreign_keys("audit_logs") if fk.get("referred_table") == "users"]
    if engine.dialect.name == "mysql":
        with engine.begin() as conn:
            for fk in fks:
                if fk.get("name"):
                    conn.execute(text(f"ALTER TABLE audit_logs DROP FOREIGN KEY `{fk['name']}`"))
            idx = {i["name"] for i in inspect(engine).get_indexes("audit_logs")}
            if not any("user_id" in (i or "") for i in idx):
                conn.execute(text("CREATE INDEX ix_audit_logs_user_id ON audit_logs (user_id)"))
    # SQLite does not enforce foreign keys unless PRAGMA foreign_keys=ON (the app never sets it).


MIGRATIONS: List[Tuple[str, str, Callable[[Engine], None]]] = [
    ("2026_11_19_01", "users: must_change_password, password_changed_at", _m_2026_11_19_01_user_password_columns),
    ("2026_11_19_02", "conversation history and password reset request tables", _m_2026_11_19_02_conversation_tables),
    ("2026_11_19_03", "audit_logs.user_id: drop FK to users (audit guest sessions)", _m_2026_11_19_03_audit_logs_user_fk),
]


def applied_versions(engine: Engine) -> set:
    from backend.database.models import SchemaMigration
    SchemaMigration.__table__.create(bind=engine, checkfirst=True)
    with engine.connect() as conn:
        return {r[0] for r in conn.execute(text("SELECT version FROM schema_migrations"))}


def run_pending(engine: Engine) -> List[str]:
    """Applies every migration not yet recorded. Returns the versions applied now."""
    done = applied_versions(engine)
    applied = []
    for version, description, fn in MIGRATIONS:
        if version in done:
            continue
        fn(engine)
        with engine.begin() as conn:
            conn.execute(text("INSERT INTO schema_migrations (version, description, applied_at) "
                              "VALUES (:v, :d, CURRENT_TIMESTAMP)"), {"v": version, "d": description})
        logger.info(f"Applied schema migration {version}: {description}")
        applied.append(version)
    return applied


def main() -> None:
    from backend.database.connection import engine
    ap = argparse.ArgumentParser(description="Apply versioned schema migrations")
    ap.add_argument("--status", action="store_true", help="list migrations and whether each is applied")
    args = ap.parse_args()
    if args.status:
        done = applied_versions(engine)
        for v, d, _ in MIGRATIONS:
            print(f"{'applied' if v in done else 'PENDING'}  {v}  {d}")
        return
    applied = run_pending(engine)
    print(f"Applied: {applied}" if applied else "Schema is up to date.")


if __name__ == "__main__":
    main()
