"""Tests for PII redaction in structured logs and core security helpers."""

import logging
from datetime import UTC, datetime, timedelta

import jwt
import pytest

from app.core.config import get_settings
from app.core.errors import UnauthorizedError
from app.core.logging import REDACTED_VALUE, redact_pii_processor
from app.core.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)


def test_pii_redaction_processor_masks_nested_fields() -> None:
    logger = logging.getLogger("test")
    event = {
        "event": "auth_attempt",
        "phone_e164": "+919876543210",
        "otp": "123456",
        "nested": {"aadhaar_number": "1234-5678-9012", "safe": "visible"},
    }
    redacted = redact_pii_processor(logger, "info", event)
    assert redacted["phone_e164"] == REDACTED_VALUE
    assert redacted["otp"] == REDACTED_VALUE
    assert redacted["nested"]["aadhaar_number"] == REDACTED_VALUE
    assert redacted["nested"]["safe"] == "visible"


def test_argon2_password_and_jwt_roundtrip() -> None:
    hashed = hash_password("KishaanStrongPass!2026")
    assert hashed != "KishaanStrongPass!2026"
    assert verify_password("KishaanStrongPass!2026", hashed) is True
    assert verify_password("WrongPassword", hashed) is False

    token = create_access_token(subject="user-uuid-1", roles=["farmer"])
    claims = decode_access_token(token)
    assert claims["sub"] == "user-uuid-1"
    assert claims["roles"] == ["farmer"]
    assert claims["iss"] == "kishaan-api"
    assert claims["aud"] == "kishaan-clients"


def test_jwt_rejects_wrong_issuer_or_audience() -> None:
    settings = get_settings()
    now = datetime.now(UTC)
    base_claims = {
        "sub": "user-uuid-1",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=10)).timestamp()),
        "type": "access",
    }

    bad_iss = jwt.encode(
        {**base_claims, "iss": "wrong-issuer", "aud": settings.jwt_audience},
        settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm,
    )
    with pytest.raises(UnauthorizedError):
        decode_access_token(bad_iss)

    bad_aud = jwt.encode(
        {**base_claims, "iss": settings.jwt_issuer, "aud": "wrong-audience"},
        settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm,
    )
    with pytest.raises(UnauthorizedError):
        decode_access_token(bad_aud)

    missing_aud = jwt.encode(
        {**base_claims, "iss": settings.jwt_issuer},
        settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm,
    )
    with pytest.raises(UnauthorizedError):
        decode_access_token(missing_aud)
