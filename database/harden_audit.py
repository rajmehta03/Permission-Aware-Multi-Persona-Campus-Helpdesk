"""
Database-level audit protection (run once by a MySQL administrator).

Creates triggers so that, for EVERY database user including the app's own 'helpdesk' user:
  * audit_logs rows cannot be deleted;
  * a sealed audit_logs row cannot be changed, except filling retrieved_evidence_ids
    once (NULL -> value), which the app does after retrieval;
  * audit_evidence rows (the hash-chained evidence record) cannot be changed or deleted.
Together with the HMAC hash chain (backend/security/audit_integrity.py) this makes the
audit trail append-only in practice. Run it in a terminal:

    .venv\\Scripts\\python.exe database\\harden_audit.py            # create triggers
    .venv\\Scripts\\python.exe database\\harden_audit.py --drop     # remove (maintenance only)

It asks for a MySQL admin login with hidden input; that password is never stored or printed.
Note: database/seed_data.py --force reseeding deletes audit rows, so it needs --drop first.
"""
import argparse
import getpass
import sys
from pathlib import Path

import pymysql
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
GUARDED = ("decision_id", "user_id", "persona", "requested_action", "requested_resource", "target_identifier",
           "decision", "reason_code", "scope_predicate", "execution_latency_ms", "timestamp", "prev_hash", "row_hash")

TRIGGERS = {
    "trg_audit_logs_no_delete": """
        CREATE TRIGGER trg_audit_logs_no_delete BEFORE DELETE ON audit_logs FOR EACH ROW
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'audit_logs is append-only'""",
    "trg_audit_logs_no_update": """
        CREATE TRIGGER trg_audit_logs_no_update BEFORE UPDATE ON audit_logs FOR EACH ROW
        BEGIN
          IF NOT (OLD.retrieved_evidence_ids IS NULL AND {unchanged}) THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'sealed audit_logs rows cannot be modified';
          END IF;
        END""".replace("{unchanged}", " AND ".join(f"NEW.`{c}` <=> OLD.`{c}`" for c in GUARDED)),
    "trg_audit_evidence_no_update": """
        CREATE TRIGGER trg_audit_evidence_no_update BEFORE UPDATE ON audit_evidence FOR EACH ROW
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'audit_evidence is append-only'""",
    "trg_audit_evidence_no_delete": """
        CREATE TRIGGER trg_audit_evidence_no_delete BEFORE DELETE ON audit_evidence FOR EACH ROW
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'audit_evidence is append-only'""",
}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--drop", action="store_true", help="remove the triggers (maintenance / reseeding)")
    args = ap.parse_args(argv)
    env = dotenv_values(ROOT / ".env")
    host, port = env.get("MYSQL_HOST") or "127.0.0.1", int(env.get("MYSQL_PORT") or 3306)
    database = env.get("MYSQL_DATABASE") or "campus_helpdesk_db"
    admin = input("MySQL admin username [root]: ").strip() or "root"
    pw = getpass.getpass(f"Password for {admin} (hidden, not stored): ")
    try:
        conn = pymysql.connect(host=host, port=port, user=admin, password=pw, database=database, autocommit=True)
    except pymysql.MySQLError as e:
        print(f"Could not log in: {e.args[-1] if e.args else e}")
        return 1
    finally:
        pw = None
    with conn.cursor() as cur:
        for name, ddl in TRIGGERS.items():
            cur.execute(f"DROP TRIGGER IF EXISTS `{name}`")
            if not args.drop:
                cur.execute(ddl)
        cur.execute("SELECT TRIGGER_NAME FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA = %s", (database,))
        print("Audit triggers now present:", [r[0] for r in cur.fetchall()])
    conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
