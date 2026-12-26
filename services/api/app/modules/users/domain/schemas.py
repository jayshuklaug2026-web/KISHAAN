"""Pydantic schemas and language/PIN rules for Pan-India user profiles and DPDP rights."""

from __future__ import annotations

import re
import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

# English + 22 Scheduled Indian Languages (Eighth Schedule, Constitution of India)
ALLOWED_LANGUAGES: frozenset[str] = frozenset(
    {
        "en",
        "as",
        "bn",
        "brx",
        "doi",
        "gu",
        "hi",
        "kn",
        "ks",
        "kok",
        "mai",
        "ml",
        "mni",
        "mr",
        "ne",
        "or",
        "pa",
        "sa",
        "sat",
        "sd",
        "ta",
        "te",
        "ur",
    }
)

INDIA_PIN_RE = re.compile(r"^[1-9][0-9]{5}$")
ONBOARDING_ALLOWED_ROLES: frozenset[str] = frozenset({"farmer", "landowner", "business"})
ONBOARDING_FORBIDDEN_ROLES: frozenset[str] = frozenset({"verifier", "admin"})


class UserMeResponse(BaseModel):
    """Self-scoped authenticated user profile representation."""

    user_id: uuid.UUID
    phone_masked: str | None = None
    email: str | None = None
    is_phone_verified: bool
    is_active: bool
    roles: list[str]
    full_name: str
    preferred_language: str
    state_code: str | None = None
    district_code: str | None = None
    pincode: str | None = None
    avatar_asset_id: uuid.UUID | None = None
    dpdp_consent_version: str | None = None
    dpdp_consented_at: datetime | None = None
    dpdp_withdrawn_at: datetime | None = None
    created_at: datetime


class UserMeUpdateRequest(BaseModel):
    """Allowed self-service updates on /api/v1/users/me."""

    full_name: str | None = Field(default=None, min_length=1, max_length=160)
    preferred_language: str | None = Field(default=None, min_length=2, max_length=16)
    state_code: str | None = Field(default=None, min_length=3, max_length=10)
    district_code: str | None = Field(default=None, min_length=2, max_length=32)
    pincode: str | None = Field(default=None, min_length=6, max_length=6)
    avatar_asset_id: uuid.UUID | None = None
    dpdp_consent_version: str | None = Field(default=None, min_length=1, max_length=32)

    @field_validator("full_name")
    @classmethod
    def clean_full_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("full_name must not be blank.")
        return cleaned

    @field_validator("preferred_language")
    @classmethod
    def validate_language(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().lower()
        if cleaned not in ALLOWED_LANGUAGES:
            raise ValueError("Unsupported preferred_language code.")
        return cleaned

    @field_validator("state_code")
    @classmethod
    def normalize_state_code(cls, value: str | None) -> str | None:
        return value.strip().upper() if value is not None else None

    @field_validator("pincode")
    @classmethod
    def validate_pincode(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if INDIA_PIN_RE.match(cleaned) is None:
            raise ValueError("Invalid Indian 6-digit PIN code.")
        return cleaned


class OnboardingRoleUpdateRequest(BaseModel):
    """Self-service marketplace onboarding role selection (UD-3D-04 Option B)."""

    model_config = ConfigDict(extra="forbid")

    role_code: str = Field(min_length=1, max_length=32)

    @field_validator("role_code")
    @classmethod
    def normalize_role_code(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if not cleaned:
            raise ValueError("role_code must not be blank.")
        return cleaned


class WithdrawConsentResponse(BaseModel):
    """Response confirming DPDP consent withdrawal and PII erasure."""

    user_id: uuid.UUID
    status: str = "anonymized"
    withdrawn_at: datetime
