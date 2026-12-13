"""
Development-only demo account helper.

Writes the demo sign-in details to .dev_credentials.local.md in the project root. That file
is git-ignored and must never be committed. The seeded demo accounts use the development
passwords from database/seed_data.py; this script checks each one against the stored bcrypt
hash, so the file only lists passwords that actually work.

    python scripts/dev_accounts.py                    # (re)write the credentials file
    python scripts/dev_accounts.py --reset EMAIL      # give one account a new random password
                                                      # (works for administrators too)

Synthetic data only: every account, name and record is generated demo data.
"""
import argparse
import secrets
import string
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import func  # noqa: E402

from backend.database.connection import SessionLocal  # noqa: E402
from backend.database.models import User, AdminDutyGrant  # noqa: E402
from backend.security.passwords import hash_password, verify_password  # noqa: E402

OUT = ROOT / ".dev_credentials.local.md"
SEED_DEV_PASSWORDS = {  # development passwords set by database/seed_data.py
    "Student": "StudentPass123!", "Faculty": "FacultyPass123!", "Parent": "ParentPass123!",
    "Administrator": "AdminPass123!", "Visitor": "VisitorPass123!",
}
DEMO_USERNAMES = ["student1", "student2", "faculty1", "faculty2", "parent1", "parent2",
                  "admin1", "admin_hr", "admin_finance", "admin_exam", "admin_academic", "admin_warden"]
OVERRIDES = ROOT / ".dev_credentials.overrides.local"  # passwords set with --reset (git-ignored)


def _overrides() -> dict:
    out = {}
    if OVERRIDES.exists():
        for line in OVERRIDES.read_text(encoding="utf-8").splitlines():
            if "\t" in line:
                k, v = line.split("\t", 1)
                out[k] = v
    return out


def _random_password() -> str:
    alphabet = string.ascii_letters + string.digits
    core = "".join(secrets.choice(alphabet) for _ in range(12))
    return f"Dev-{core}9#"


def reset(email: str) -> None:
    pw = _random_password()
    with SessionLocal() as db:
        row = db.query(User).filter(func.lower(User.email) == email.lower()).first()
        if not row:
            sys.exit(f"No account with email {email}")
        row.password_hash = hash_password(pw)
        row.must_change_password = False
        row.password_changed_at = datetime.utcnow().replace(microsecond=0)
        db.commit()
    ov = _overrides()
    ov[email.lower()] = pw
    OVERRIDES.write_text("".join(f"{k}\t{v}\n" for k, v in ov.items()), encoding="utf-8")
    print(f"New password set for {email}; existing sessions for it are ended.")


def write_file() -> None:
    ov = _overrides()
    rows = []
    with SessionLocal() as db:
        for uname in DEMO_USERNAMES:
            u = db.query(User).filter(User.username == uname).first()
            if not u:
                continue
            persona = u.role.role_name if u.role else "?"
            duties = ", ".join(sorted(d[0] for d in db.query(AdminDutyGrant.duty)
                                      .filter(AdminDutyGrant.user_id == u.user_id))) or "-"
            candidates = [ov.get(u.email.lower()), SEED_DEV_PASSWORDS.get(persona)]
            pw = next((c for c in candidates if c and verify_password(c, u.password_hash)), None)
            rows.append((persona, u.email, u.full_name, duties if persona == "Administrator" else "",
                         pw or "(changed; run --reset for a new one)"))
    lines = [
        "# Demo sign-in details (development only, DO NOT COMMIT)",
        "",
        f"Generated {datetime.now():%Y-%m-%d %H:%M} by scripts/dev_accounts.py. All accounts and records are synthetic.",
        "Visitors need no account: use **Continue as Guest** on the sign-in page.",
        "",
        "| Persona | Email | Name | Admin duties | Password |",
        "|---|---|---|---|---|",
    ] + [f"| {p} | {e} | {n} | {d} | `{pw}` |" for p, e, n, d, pw in rows] + [
        "",
        "Other seeded accounts follow the same pattern (studentN@srmist.edu.in, facultyN@srmist.edu.in, "
        "parentN@gmail.com) with the persona's development password.",
        "A new random password for any account: `python scripts/dev_accounts.py --reset EMAIL`.",
    ]
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Wrote {OUT.name} ({len(rows)} accounts). It is git-ignored; keep it local.")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--reset", metavar="EMAIL", help="set a new random password for this account")
    a = ap.parse_args()
    if a.reset:
        reset(a.reset)
    write_file()
