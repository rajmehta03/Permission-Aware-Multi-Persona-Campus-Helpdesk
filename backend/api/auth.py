"""
Authentication API Endpoints
Login (email + password), guest sessions, logout, password change, administrator-assisted
password reset, and identity inspection.
"""
import secrets
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import func

from backend.core.config import settings
from backend.core.logging import logger
from backend.api.responses import APIResponse
from backend.security.auth_schemas import (
    LoginRequest, TokenResponse, UserContext, ChangePasswordRequest, ForgotPasswordRequest,
    AdminResetRequest, password_problems,
)
from backend.security.authentication import (
    authenticate_user, get_current_user, get_registered_user, security_scheme, new_guest_id,
    guest_context,
)
from backend.security.passwords import hash_password, verify_password
from backend.security.policies import Resource
from backend.security.tokens import create_access_token, decode_access_token, revoke_token
from backend.security import rate_limit

router = APIRouter(prefix="/auth", tags=["Authentication & Identity"])

GENERIC_FORGOT_MESSAGE = ("If an account exists for that email, a password reset request has been sent to the "
                          "system administrator, who will issue a temporary password through an official channel.")


def _token_response(user: UserContext, guest: bool = False) -> TokenResponse:
    payload = {"sub": user.user_id, "persona": user.persona}
    if guest:
        payload["guest"] = True
    return TokenResponse(
        access_token=create_access_token(payload), token_type="bearer",
        expires_in_minutes=settings.SESSION_EXPIRE_MINUTES, user_id=user.user_id, username=user.username,
        persona=user.persona, full_name=user.full_name, email=user.email, admin_duties=user.admin_duties,
        must_change_password=user.must_change_password, is_guest=guest,
    )


@router.post("/login", response_model=APIResponse[TokenResponse])
async def login(credentials: LoginRequest, request: Request):
    """
    Verifies an institutional email (or legacy username) and password and issues a signed JWT.
    The persona is resolved server-side from the database. Repeated failures lock the
    account identifier / client IP for a while (HTTP 429).
    """
    ip = rate_limit.client_ip(request)
    ident = credentials.identifier
    rate_limit.check_login_allowed(ident, ip)
    user = authenticate_user(credentials)
    if not user:
        rate_limit.record_login_failure(ident, ip)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if credentials.expected_persona and credentials.expected_persona != user.persona:
        # Correct password, wrong login type: refuse (counts as a failure, so it cannot be used to probe).
        rate_limit.record_login_failure(ident, ip)
        logger.warning(f"Login for {user.user_id} refused: selected persona does not match the account.")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"This account is not registered as a {credentials.expected_persona} account. "
                   "Choose the persona that matches your account.",
        )
    rate_limit.record_login_success(ident)
    logger.info(f"User {user.user_id} authenticated with persona '{user.persona}'.")
    return APIResponse(success=True, status_code=status.HTTP_200_OK,
                       message=f"Welcome {user.full_name}! Authenticated as {user.persona}.",
                       data=_token_response(user))


@router.post("/guest", response_model=APIResponse[TokenResponse])
async def guest_session(request: Request):
    """
    Starts a guest (Visitor) session without an account. The token's subject is a random
    guest id, so a guest only ever sees the conversations created under this session.
    """
    rate_limit.check_guest_allowed(rate_limit.client_ip(request))
    user = guest_context(new_guest_id())
    return APIResponse(success=True, status_code=status.HTTP_200_OK,
                       message="Guest session started (Visitor: public information only).",
                       data=_token_response(user, guest=True))


@router.get("/me", response_model=APIResponse[UserContext])
async def get_current_profile(current_user: UserContext = Depends(get_current_user)):
    """Returns the trusted, verified profile of the authenticated user."""
    return APIResponse(success=True, status_code=status.HTTP_200_OK,
                       message="Active session identity resolved", data=current_user)


@router.post("/logout", response_model=APIResponse[dict])
async def logout(
    current_user: UserContext = Depends(get_current_user),
    auth: Optional[HTTPAuthorizationCredentials] = Depends(security_scheme),
):
    """
    Logs out by revoking the presented token (its jti goes on the deny-list).
    The same token is rejected on every later request, before it expires.
    """
    payload = decode_access_token(auth.credentials)
    if payload:
        revoke_token(payload)
    logger.info(f"User {current_user.user_id} logged out; token revoked.")
    return APIResponse(success=True, status_code=status.HTTP_200_OK, message="Logged out successfully",
                       data={"user_id": current_user.user_id, "session_cleared": True, "token_revoked": True})


@router.post("/change-password", response_model=APIResponse[TokenResponse])
async def change_password(
    req: ChangePasswordRequest,
    request: Request,
    current_user: UserContext = Depends(get_registered_user),
    auth: Optional[HTTPAuthorizationCredentials] = Depends(security_scheme),
):
    """
    Changes the signed-in user's password. Every session issued before the change is ended
    (tokens older than password_changed_at are rejected); a fresh token is returned.
    """
    from backend.database.connection import SessionLocal
    from backend.database.models import User
    ip = rate_limit.client_ip(request)
    rate_limit.check_login_allowed(current_user.user_id, ip)
    problems = password_problems(req.new_password, current_user.email)
    if req.new_password == req.current_password:
        problems.append("must differ from the current password")
    with SessionLocal() as db:
        row = db.get(User, current_user.user_id)
        if not row or not verify_password(req.current_password, row.password_hash):
            rate_limit.record_login_failure(current_user.user_id, ip)
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Current password is incorrect.")
        if problems:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                                detail="New password does not meet the policy: " + "; ".join(problems) + ".")
        row.password_hash = hash_password(req.new_password)
        row.password_changed_at = datetime.utcnow().replace(microsecond=0)
        row.must_change_password = False
        db.commit()
    payload = decode_access_token(auth.credentials) if auth else None
    if payload:
        revoke_token(payload)
    current_user.must_change_password = False
    logger.info(f"Password changed for {current_user.user_id}; older sessions ended.")
    return APIResponse(success=True, status_code=status.HTTP_200_OK,
                       message="Password changed. Other sessions have been signed out.",
                       data=_token_response(current_user))


@router.post("/forgot-password", response_model=APIResponse[dict])
async def forgot_password(req: ForgotPasswordRequest, request: Request):
    """
    Administrator-assisted reset: records a reset request for the SYSTEM administrator.
    The reply is identical whether or not the email exists (no account enumeration).
    """
    from backend.database.connection import SessionLocal
    from backend.database.models import User, PasswordResetRequest
    rate_limit.check_guest_allowed(rate_limit.client_ip(request), kind="forgot", per_minute=5)
    with SessionLocal() as db:
        row = db.query(User).filter(func.lower(User.email) == req.email.strip().lower()).first()
        if row is not None:
            open_req = db.query(PasswordResetRequest).filter(PasswordResetRequest.user_id == row.user_id,
                                                            PasswordResetRequest.status == "OPEN").first()
            if open_req is None:
                db.add(PasswordResetRequest(user_id=row.user_id, status="OPEN"))
                db.commit()
    return APIResponse(success=True, status_code=status.HTTP_200_OK, message=GENERIC_FORGOT_MESSAGE,
                       data={"submitted": True})


def _authorize_account_admin(user: UserContext, db, target: str = None):
    from backend.security.policy_engine import PolicyEngine
    d = PolicyEngine.evaluate(user=user, resource=Resource.USER_ACCOUNTS.value, target_identifier=target, db=db)
    if not d.is_allowed:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail=f"Access denied by policy ({d.reason_code}). Decision ID: {d.decision_id}")


@router.get("/admin/reset-requests", response_model=APIResponse[list])
async def list_reset_requests(current_user: UserContext = Depends(rate_limit.sensitive_limit())):
    """Open password reset requests (Administrator with the SYSTEM duty)."""
    from backend.database.connection import SessionLocal
    from backend.database.models import User, PasswordResetRequest
    with SessionLocal() as db:
        _authorize_account_admin(current_user, db)
        rows = (db.query(PasswordResetRequest, User).join(User, User.user_id == PasswordResetRequest.user_id)
                .filter(PasswordResetRequest.status == "OPEN")
                .order_by(PasswordResetRequest.requested_at.desc()).limit(100).all())
        data = [{"request_id": r.request_id, "email": u.email, "full_name": u.full_name,
                 "persona": u.role.role_name if u.role else None,
                 "requested_at": r.requested_at.isoformat() if r.requested_at else None} for r, u in rows]
    return APIResponse(success=True, data=data, message=f"{len(data)} open reset request(s).")


@router.post("/admin/reset-password", response_model=APIResponse[dict])
async def admin_reset_password(req: AdminResetRequest,
                               current_user: UserContext = Depends(rate_limit.sensitive_limit())):
    """
    Administrator-assisted reset (SYSTEM duty). Issues a one-time temporary password that the
    user must change at next sign-in, and ends that user's existing sessions. Administrator
    accounts cannot be reset here (that would let one duty take over another); use
    scripts/dev_accounts.py on the server for those.
    """
    from backend.database.connection import SessionLocal
    from backend.database.models import User, PasswordResetRequest
    with SessionLocal() as db:
        _authorize_account_admin(current_user, db, target="password_reset")
        row = db.query(User).filter(func.lower(User.email) == req.email.strip().lower()).first()
        if row is None:
            raise HTTPException(status_code=404, detail="No account with that email.")
        if row.role and row.role.role_name == "Administrator":
            raise HTTPException(status_code=403, detail="Administrator accounts cannot be reset from the dashboard.")
        temp = "Tmp-" + secrets.token_urlsafe(9) + "7!"
        row.password_hash = hash_password(temp)
        row.must_change_password = True
        row.password_changed_at = datetime.utcnow().replace(microsecond=0)
        now = datetime.utcnow()
        for r in db.query(PasswordResetRequest).filter(PasswordResetRequest.user_id == row.user_id,
                                                       PasswordResetRequest.status == "OPEN"):
            r.status, r.resolved_by, r.resolved_at = "RESOLVED", current_user.user_id, now
        db.commit()
        logger.info(f"Administrator {current_user.user_id} reset the password of {row.user_id}.")
    return APIResponse(success=True, message="Temporary password issued. Share it with the user through an "
                                             "official channel; it must be changed at first sign-in.",
                       data={"email": req.email, "temporary_password": temp, "must_change_password": True})


@router.get("/personas", response_model=APIResponse[list])
async def list_supported_personas():
    """Returns the five canonical institutional personas supported by the campus helpdesk."""
    personas = [
        {"persona": "Student", "description": "Own attendance, marks, timetable, enrolled courses and fee status.",
         "sign_in": "email + password"},
        {"persona": "Faculty", "description": "Own profile and timetable, assigned courses and their enrolled students.",
         "sign_in": "email + password"},
        {"persona": "Parent", "description": "Permitted records of a verified linked child.",
         "sign_in": "email + password"},
        {"persona": "Administrator", "description": "Only what the administrator's duties (SYSTEM, HR, FINANCE, "
                                                    "EXAM, ACADEMIC) cover.", "sign_in": "email + password"},
        {"persona": "Visitor", "description": "Public admissions, facilities, events and institutional information.",
         "sign_in": "guest access (no account)"},
    ]
    return APIResponse(success=True, status_code=status.HTTP_200_OK, message="Supported institutional personas",
                       data=personas)
