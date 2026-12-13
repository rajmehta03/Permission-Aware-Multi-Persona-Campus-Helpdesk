"""
Password Security & Hashing Module
Implements secure password hashing and verification using direct bcrypt.
"""
import bcrypt


def hash_password(password: str) -> str:
    """Hashes a plaintext password securely using bcrypt (with 72-byte safe truncation)."""
    pwd_bytes = password.encode("utf-8")[:72]
    salt = bcrypt.gensalt()
    return bcrypt.hashpw(pwd_bytes, salt).decode("utf-8")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verifies a plaintext password against a stored bcrypt hash."""
    try:
        pwd_bytes = plain_password.encode("utf-8")[:72]
        return bcrypt.checkpw(pwd_bytes, hashed_password.encode("utf-8"))
    except Exception:
        return False
