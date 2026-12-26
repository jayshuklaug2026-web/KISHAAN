"""Pydantic request and response contracts for authentication endpoints."""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, Field


class EmailRegisterPayload(BaseModel):
    """Self-service account registration with Email + Argon2id password and role."""

    email: str = Field(min_length=5, max_length=255)
    password: str = Field(min_length=12, max_length=128)
    full_name: str = Field(min_length=1, max_length=160)
    onboarding_role: Literal["farmer", "landowner", "business"] = "farmer"
    dpdp_consent_version: str = Field(default="v1.0", min_length=1, max_length=32)
    preferred_language: str = Field(default="en", min_length=2, max_length=16)


class AuthCapabilitiesResponse(BaseModel):
    """Truthful runtime authentication channel availability (no fake OTP claims)."""

    otp_sms_available: bool
    otp_sms_notice: str
    password_registration_enabled: bool = True
    password_login_enabled: bool = True


class OtpRequestPayload(BaseModel):
    """Request body for triggering mobile OTP delivery."""

    phone_e164: str = Field(min_length=10, max_length=16)


class OtpRequestResponse(BaseModel):
    """Uniform anti-enumeration response returned upon accepted OTP initiation."""

    message: str = (
        "If the phone number is eligible, a verification code dispatch has been initiated."
    )


class OtpVerifyPayload(BaseModel):
    """Request body for single-use OTP verification and signup/login."""

    phone_e164: str = Field(min_length=10, max_length=16)
    otp_code: str = Field(pattern=r"^[0-9]{6}$")
    dpdp_consent_version: str = Field(default="v1.0", min_length=1, max_length=32)
    preferred_language: str = Field(default="en", min_length=2, max_length=16)


class PasswordLoginPayload(BaseModel):
    """Login request using email or phone + Argon2id-verified password."""

    identifier: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=1, max_length=128)


class SetPasswordPayload(BaseModel):
    """Authenticated request for setting or updating account password."""

    new_password: str = Field(min_length=12, max_length=128)


class AuthTokenResponse(BaseModel):
    """Short-lived access token response paired with HttpOnly refresh cookie."""

    access_token: str
    token_type: str = "bearer"  # noqa: S105
    expires_in_seconds: int
    user_id: uuid.UUID
    roles: list[str]
