"""
Authentication & Identity Schemas
Pydantic models for user sessions, tokens, and identity context.
"""
import re
from typing import Literal, Optional, List
from pydantic import BaseModel, Field, model_validator

EMAIL_PATTERN = r"^[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,180}\.[A-Za-z]{2,24}$"


class LoginRequest(BaseModel):
    """Email + password (the UI). `username` is kept for API compatibility (tests, MCP).
    The persona always comes from the database. `expected_persona` (the login type picked on the
    sign-in page) can only cause a rejection when it differs from the stored persona."""
    model_config = {"extra": "forbid"}  # a client cannot add persona/role fields to a login
    email: Optional[str] = Field(None, max_length=254, pattern=EMAIL_PATTERN, description="Institutional email")
    username: Optional[str] = Field(None, min_length=3, max_length=50, pattern=r"^[A-Za-z0-9_.@-]+$",
                                    description="Legacy username login")
    password: str = Field(..., min_length=6, max_length=128, description="Plaintext password")
    # The login type chosen on the sign-in page. It grants nothing: the backend compares it with
    # the persona stored for the account and rejects a mismatch. Visitors use /auth/guest.
    expected_persona: Optional[Literal["Student", "Faculty", "Parent", "Administrator"]] = None

    @model_validator(mode="after")
    def _one_identifier(self):
        if bool(self.email) == bool(self.username):
            raise ValueError("Provide exactly one of email or username.")
        return self

    @property
    def identifier(self) -> str:
        return (self.email or self.username or "").strip()


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in_minutes: int
    user_id: str
    username: str
    persona: str
    full_name: str
    email: str
    admin_duties: List[str] = Field(default_factory=list)
    must_change_password: bool = False
    is_guest: bool = False


def password_problems(new_password: str, email: str = "") -> List[str]:
    """Password policy for new passwords (change / reset). Returns the unmet rules."""
    p = new_password or ""
    out = []
    if len(p) < 10:
        out.append("at least 10 characters")
    if not re.search(r"[A-Z]", p) or not re.search(r"[a-z]", p):
        out.append("both upper- and lower-case letters")
    if not re.search(r"\d", p):
        out.append("at least one digit")
    if not re.search(r"[^A-Za-z0-9]", p):
        out.append("at least one symbol")
    local = (email or "").split("@")[0].lower()
    if local and len(local) >= 4 and local in p.lower():
        out.append("must not contain your email name")
    return out


class ChangePasswordRequest(BaseModel):
    model_config = {"extra": "forbid"}
    current_password: str = Field(..., min_length=1, max_length=128)
    new_password: str = Field(..., min_length=10, max_length=128)


class ForgotPasswordRequest(BaseModel):
    model_config = {"extra": "forbid"}
    email: str = Field(..., max_length=254, pattern=EMAIL_PATTERN)


class AdminResetRequest(BaseModel):
    model_config = {"extra": "forbid"}
    email: str = Field(..., max_length=254, pattern=EMAIL_PATTERN)


class UserContext(BaseModel):
    """
    Trusted Server-Side User Identity Representation.
    Passed to policy engines and tools. Never mutable by user input.
    """
    user_id: str
    username: str
    persona: str  # 'Student', 'Faculty', 'Parent', 'Administrator', 'Visitor'
    email: str
    full_name: str
    student_id: Optional[str] = None
    faculty_id: Optional[str] = None
    parent_id: Optional[str] = None
    department_id: Optional[str] = None
    scopes: List[str] = Field(default_factory=list)
    # Informational copy for display only; the policy engine re-reads grants from the DB.
    admin_duties: List[str] = Field(default_factory=list)
    is_active: bool = True
    must_change_password: bool = False
    is_guest: bool = False
