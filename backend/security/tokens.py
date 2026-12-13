"""
Token Management Module
Signed JWT session tokens with a unique id (jti) so a session can be revoked.

Revocation: logout writes the token's jti to revoked_tokens; every authenticated request
checks it (deny-list). Tokens without a jti are rejected.
"""
import uuid
from datetime import datetime, timedelta, timezone
from typing import Dict, Any, Optional

from jose import jwt, JWTError, ExpiredSignatureError

from backend.core.config import settings
from backend.core.logging import logger


def create_access_token(data: Dict[str, Any], expires_delta: Optional[timedelta] = None) -> str:
    """Encodes a payload dictionary into a signed JWT with exp, iat and a random jti."""
    to_encode = data.copy()
    now = datetime.now(timezone.utc)
    expire = now + (expires_delta or timedelta(minutes=settings.SESSION_EXPIRE_MINUTES))
    to_encode.update({"exp": expire, "iat": now, "jti": uuid.uuid4().hex})
    return jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def decode_access_token(token: str) -> Optional[Dict[str, Any]]:
    """Decodes and validates a signed JWT. Returns the payload if valid and not revoked."""
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
    except ExpiredSignatureError:
        logger.warning("Rejected expired access token")
        return None
    except JWTError as e:
        logger.warning(f"Rejected invalid access token: {type(e).__name__}")
        return None
    jti = payload.get("jti")
    if not jti:
        logger.warning("Rejected access token without jti")
        return None
    if is_revoked(jti):
        logger.warning("Rejected revoked access token")
        return None
    return payload


def revoke_token(payload: Dict[str, Any]) -> None:
    """Adds the token's jti to the deny-list until it would have expired anyway."""
    from backend.database.connection import SessionLocal
    from backend.database.models import RevokedToken
    exp = datetime.fromtimestamp(int(payload["exp"]), tz=timezone.utc).replace(tzinfo=None)
    with SessionLocal() as db:
        if db.get(RevokedToken, payload["jti"]) is None:
            db.add(RevokedToken(jti=payload["jti"], user_id=str(payload.get("sub")), expires_at=exp))
            # housekeeping: forget entries whose tokens have expired
            db.query(RevokedToken).filter(RevokedToken.expires_at < datetime.utcnow()).delete()
            db.commit()


def is_revoked(jti: str) -> bool:
    """Fails closed: if the deny-list cannot be read, the token is treated as revoked."""
    try:
        from backend.database.connection import SessionLocal
        from backend.database.models import RevokedToken
        with SessionLocal() as db:
            return db.get(RevokedToken, jti) is not None
    except Exception as e:
        logger.error(f"Token revocation check failed ({type(e).__name__}); rejecting token.")
        return True
