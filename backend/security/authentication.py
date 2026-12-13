"""
Authentication Service & Dependency Injection
Validates credentials against MySQL, resolves the trusted server-side identity, and
issues / checks session tokens.

Identity and persona come ONLY from database records (users -> roles, plus the student /
faculty / parent profile rows). Nothing the client sends can choose a persona: the login
body accepts an email (or legacy username) and a password, nothing else.

Visitors do not need an account: /api/auth/guest issues a signed guest session token whose
subject is a random GUEST_... id. A guest identity is always the Visitor persona with the
public scope only, and owns only the conversations created under that guest token.

No credentials live in this module. Demo accounts are seeded by database/seed_data.py and
documented in the git-ignored .dev_credentials.local.md (scripts/dev_accounts.py).
"""
import secrets
from datetime import datetime, timezone
from typing import Optional

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials

from backend.core.logging import logger
from backend.security.passwords import verify_password, hash_password
from backend.security.tokens import decode_access_token
from backend.security.auth_schemas import UserContext, LoginRequest

# Standard Bearer token handler
security_scheme = HTTPBearer(auto_error=False)

GUEST_PREFIX = "GUEST_"
# A fixed dummy hash so an unknown email costs the same bcrypt work as a wrong password
# (no user-enumeration by timing).
_DUMMY_HASH = hash_password(secrets.token_hex(16))

_PERSONA_SCOPES = {
    "Student": ["own_records"],
    "Faculty": ["assigned_courses", "department_records"],
    "Parent": ["linked_child_records"],
    "Administrator": ["administrative_audit", "system_health"],
    "Visitor": [],
}


def _attach_admin_duties(user: UserContext) -> UserContext:
    """Adds an administrator's duty grants to the identity for display (e.g. /auth/me).
    Authorization never relies on this copy: the policy engine re-reads the grants."""
    if user.persona != "Administrator":
        return user
    try:
        from backend.database.connection import SessionLocal
        from backend.database.models import AdminDutyGrant
        with SessionLocal() as db:
            rows = db.query(AdminDutyGrant.duty).filter(AdminDutyGrant.user_id == user.user_id).all()
        user.admin_duties = sorted(r[0] for r in rows)
    except Exception as e:
        logger.warning(f"Could not load admin duties for {user.user_id}: {e}")
    return user


def _resolve_user_from_db(key: str, by: str = "username") -> Optional[dict]:
    """Resolves an institutional user record from the database by user_id, username or email."""
    from sqlalchemy import func
    try:
        from backend.database.connection import SessionLocal
        from backend.database.models import User, Student, Faculty, Parent
        with SessionLocal() as db:
            q = db.query(User)
            if by == "id":
                user = q.filter(User.user_id == key).first()
            elif by == "email":
                user = q.filter(func.lower(User.email) == key.strip().lower()).first()
            else:
                user = q.filter(User.username == key).first()
            if not user:
                return None

            persona = user.role.role_name if user.role else "Visitor"
            student = db.query(Student).filter(Student.user_id == user.user_id).first()
            faculty = db.query(Faculty).filter(Faculty.user_id == user.user_id).first()
            parent = db.query(Parent).filter(Parent.user_id == user.user_id).first()

            dept_id = None
            if student:
                dept_id = student.department_id
            elif faculty:
                dept_id = faculty.department_id
            elif persona == "Administrator":
                dept_id = "DEP_ADMIN"

            return {
                "user_id": user.user_id,
                "username": user.username,
                "password_hash": user.password_hash,
                "persona": persona,
                "email": user.email,
                "full_name": user.full_name,
                "student_id": student.student_id if student else None,
                "faculty_id": faculty.faculty_id if faculty else None,
                "parent_id": parent.parent_id if parent else None,
                "department_id": dept_id,
                "scopes": _PERSONA_SCOPES.get(persona, []) + ["public_info"],
                "is_active": bool(user.is_active),
                "must_change_password": bool(getattr(user, "must_change_password", False)),
                "password_changed_at": getattr(user, "password_changed_at", None),
            }
    except Exception as e:
        logger.error(f"Error resolving user from database: {type(e).__name__}: {e}")
        return None


def _context(data: dict) -> UserContext:
    return _attach_admin_duties(UserContext(
        user_id=data["user_id"], username=data["username"], persona=data["persona"],
        email=data["email"], full_name=data["full_name"], student_id=data.get("student_id"),
        faculty_id=data.get("faculty_id"), parent_id=data.get("parent_id"),
        department_id=data.get("department_id"), scopes=data.get("scopes", []),
        is_active=data.get("is_active", True), must_change_password=data.get("must_change_password", False),
    ))


def authenticate_user(credentials: LoginRequest) -> Optional[UserContext]:
    """
    Verifies an email (or legacy username) and password against the users table.
    Returns the trusted UserContext on success, None on any failure (one generic outcome,
    so the response never reveals whether the account exists).
    """
    ident = credentials.identifier
    by = "email" if "@" in ident else "username"
    user_data = _resolve_user_from_db(ident, by=by)

    if not user_data:
        verify_password(credentials.password, _DUMMY_HASH)  # equalise timing
        logger.warning("Authentication failed: unknown account.")
        return None
    if not verify_password(credentials.password, user_data["password_hash"]):
        logger.warning(f"Authentication failed: incorrect password for user_id {user_data['user_id']}.")
        return None
    if not user_data.get("is_active", True):
        logger.warning(f"Authentication failed: account {user_data['user_id']} is disabled.")
        return None
    return _context(user_data)


def get_user_by_id(user_id: str) -> Optional[UserContext]:
    """Retrieves the trusted user context for a database user_id."""
    data = _resolve_user_from_db(user_id, by="id")
    return _context(data) if data else None


def guest_context(guest_id: str) -> UserContext:
    """The identity behind a guest session token: always Visitor, public scope only."""
    return UserContext(
        user_id=guest_id, username="guest", persona="Visitor", email="guest@session.local",
        full_name="Guest Visitor", scopes=["public_info"], is_active=True, is_guest=True,
    )


def new_guest_id() -> str:
    return GUEST_PREFIX + secrets.token_hex(16)


def _issued_before_password_change(payload: dict, changed: Optional[datetime]) -> bool:
    """True if the token predates the account's last password change (session ended)."""
    if not changed:
        return False
    iat = payload.get("iat")
    if iat is None:
        return True
    issued = datetime.fromtimestamp(int(iat), tz=timezone.utc).replace(tzinfo=None)
    return issued < changed.replace(microsecond=0)


def resolve_token_identity(payload: Optional[dict]) -> Optional[UserContext]:
    """Maps a decoded, unrevoked token payload to a trusted identity (or None)."""
    if not payload:
        return None
    sub = payload.get("sub")
    if not sub:
        return None
    if payload.get("guest") is True:
        # Guest tokens carry no database identity; their subject must be a guest id.
        return guest_context(sub) if str(sub).startswith(GUEST_PREFIX) else None
    if str(sub).startswith(GUEST_PREFIX):
        return None
    data = _resolve_user_from_db(sub, by="id")
    if not data or not data.get("is_active", True):
        return None
    if _issued_before_password_change(payload, data.get("password_changed_at")):
        logger.warning(f"Rejected token issued before the last password change for {sub}.")
        return None
    return _context(data)


async def get_current_user(
    auth: Optional[HTTPAuthorizationCredentials] = Depends(security_scheme)
) -> UserContext:
    """
    FastAPI dependency: resolves the trusted server-side identity from the bearer token.
    The persona always comes from the database (or the guest rule), never from the client.
    """
    if not auth or not auth.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required: Missing Bearer token.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    payload = decode_access_token(auth.credentials)
    if not payload:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired authentication token.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not payload.get("sub"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Malformed token: Missing subject identifier.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user = resolve_token_identity(payload)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session is no longer valid. Please sign in again.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


async def get_registered_user(current_user: UserContext = Depends(get_current_user)) -> UserContext:
    """Like get_current_user, but refuses guest sessions (account-only endpoints)."""
    if current_user.is_guest:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="This action needs a signed-in account.")
    return current_user


async def get_optional_user(
    auth: Optional[HTTPAuthorizationCredentials] = Depends(security_scheme)
) -> UserContext:
    """
    Resolves the authenticated user if a valid token is present, otherwise an anonymous Visitor.
    """
    if auth and auth.credentials:
        user = resolve_token_identity(decode_access_token(auth.credentials))
        if user:
            return user

    return UserContext(
        user_id="ANONYMOUS_VISITOR",
        username="visitor_guest",
        persona="Visitor",
        email="visitor@campus.guest",
        full_name="Anonymous Visitor",
        scopes=["public_info"],
        is_active=True,
        is_guest=True,
    )
