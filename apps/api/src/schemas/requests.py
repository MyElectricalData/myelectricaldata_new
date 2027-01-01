import re
from typing import Optional

from pydantic import BaseModel, EmailStr, Field, field_validator


class UserCreate(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=8)
    turnstile_token: Optional[str] = None

    @field_validator("password")
    @classmethod
    def validate_password_strength(cls, v: str) -> str:
        """Validate password meets security requirements.

        Requirements:
        - Minimum 8 characters (enforced by Field)
        - At least one uppercase letter
        - At least one lowercase letter
        - At least one digit
        """
        if not re.search(r"[A-Z]", v):
            raise ValueError("Password must contain at least one uppercase letter")
        if not re.search(r"[a-z]", v):
            raise ValueError("Password must contain at least one lowercase letter")
        if not re.search(r"\d", v):
            raise ValueError("Password must contain at least one digit")
        return v


class UserLogin(BaseModel):
    email: EmailStr
    password: str


class AdminUserCreate(BaseModel):
    """Admin-only: créer un compte dont le propriétaire choisira le mot de passe (MED-336)."""
    email: EmailStr
    role_id: Optional[str] = None


class PDLCreate(BaseModel):
    usage_point_id: str = Field(..., min_length=14, max_length=14, pattern=r"^\d{14}$")
    name: Optional[str] = Field(None, max_length=100)


class AdminPDLCreate(BaseModel):
    """Admin-only: rattacher à un compte un PDL dont le consentement existe chez Enedis (MED-210).

    Le consentement est vérifié par une lecture du contrat ; skip_consent_check la rend facultative
    (Enedis indisponible, cas connu), sans lever le contrôle d'unicité du PRM.
    """
    user_email: EmailStr
    usage_point_id: str = Field(..., min_length=14, max_length=14, pattern=r"^\d{14}$")
    name: Optional[str] = Field(None, max_length=100)
    skip_consent_check: bool = False


class OAuthCallbackRequest(BaseModel):
    code: str
    state: Optional[str] = None


class RoleCreate(BaseModel):
    """Create a new role"""
    name: str = Field(..., min_length=2, max_length=50, pattern=r"^[a-z][a-z0-9_]*$")
    display_name: str = Field(..., min_length=2, max_length=100)
    description: Optional[str] = Field(None, max_length=500)
    permission_ids: list[str] = Field(default_factory=list)


class RoleUpdate(BaseModel):
    """Update an existing role"""
    display_name: Optional[str] = Field(None, min_length=2, max_length=100)
    description: Optional[str] = Field(None, max_length=500)
    permission_ids: Optional[list[str]] = None
