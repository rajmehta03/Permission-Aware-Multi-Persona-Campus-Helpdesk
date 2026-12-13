"""
One-time MySQL setup for the Campus Helpdesk.

Creates the application database and a dedicated least-privilege user, then writes
the new credentials into .env. Run it yourself in a terminal:

    .venv\\Scripts\\python.exe database\\setup_mysql.py

It asks for a MySQL admin login (e.g. root) with hidden input. That password is used
once and is never stored or printed. The generated app password goes only into .env.
Re-running it is safe: it rotates the app user's password.
"""
import getpass
import os
import re
import secrets
import sys
from pathlib import Path

import pymysql
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
ENV_PATH = ROOT / ".env"
APP_USER = "helpdesk"
# Only what the app needs inside its own database: CRUD plus schema creation
# (SQLAlchemy create_all). No DROP, no GRANT, nothing outside this database.
APP_PRIVILEGES = "SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, INDEX, REFERENCES"
APP_HOSTS = ("localhost", "127.0.0.1")


def update_env(path: Path, values: dict) -> None:
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    for key, val in values.items():
        line = f'{key}="{val}"' if not isinstance(val, bool) else f"{key}={val}"
        pattern = re.compile(rf"(?m)^{re.escape(key)}=.*$")
        if pattern.search(text):
            text = pattern.sub(lambda _m: line, text, count=1)
        else:
            text = text.rstrip("\n") + "\n" + line + "\n"
    path.write_text(text, encoding="utf-8")


def main() -> int:
    env = dotenv_values(ENV_PATH) if ENV_PATH.exists() else {}
    host = env.get("MYSQL_HOST") or "127.0.0.1"
    port = int(env.get("MYSQL_PORT") or 3306)
    database = env.get("MYSQL_DATABASE") or "campus_helpdesk_db"
    if not re.fullmatch(r"[A-Za-z0-9_]+", database):
        print(f"Refusing unusual database name: {database!r}")
        return 1

    print(f"MySQL server: {host}:{port}  |  database to create: {database}  |  app user: {APP_USER}")
    admin_user = input("MySQL admin username [root]: ").strip() or "root"
    admin_pw = getpass.getpass(f"Password for {admin_user} (hidden, not stored): ")

    try:
        conn = pymysql.connect(host=host, port=port, user=admin_user, password=admin_pw, autocommit=True)
    except pymysql.MySQLError as e:
        print(f"Could not log in as {admin_user}: {e.args[-1] if e.args else e}")
        return 1
    finally:
        admin_pw = None  # drop the reference as soon as possible

    app_pw = secrets.token_urlsafe(24)
    with conn.cursor() as cur:
        cur.execute(f"CREATE DATABASE IF NOT EXISTS `{database}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")
        for h in APP_HOSTS:
            cur.execute("CREATE USER IF NOT EXISTS %s@%s IDENTIFIED BY %s", (APP_USER, h, app_pw))
            cur.execute("ALTER USER %s@%s IDENTIFIED BY %s", (APP_USER, h, app_pw))
            cur.execute(f"REVOKE ALL PRIVILEGES, GRANT OPTION FROM %s@%s", (APP_USER, h))
            cur.execute(f"GRANT {APP_PRIVILEGES} ON `{database}`.* TO %s@%s", (APP_USER, h))
        cur.execute("FLUSH PRIVILEGES")
    conn.close()

    # Prove the new login works before touching .env
    test = pymysql.connect(host=host, port=port, user=APP_USER, password=app_pw, database=database)
    test.close()

    update_env(ENV_PATH, {
        "MYSQL_HOST": host,
        "MYSQL_PORT": str(port),
        "MYSQL_USER": APP_USER,
        "MYSQL_PASSWORD": app_pw,
        "MYSQL_DATABASE": database,
        "USE_SQLITE_FALLBACK": False,
    })
    print(f"Done. User '{APP_USER}' can only use database '{database}'. New credentials saved to .env.")
    print("SQLite fallback is now disabled. You can close this terminal.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
