"""Security primitives: Argon2id hashing, password policy, SHA-256 tokens & kid JWTs."""

from __future__ import annotations

import hashlib
import re
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

import jwt
from pwdlib import PasswordHash

from app.core.config import get_settings
from app.core.errors import DomainValidationError, UnauthorizedError

_password_hasher = PasswordHash.recommended()

# Pre-computed Argon2id dummy hash so login on unknown accounts equalizes timing safely.
DUMMY_ARGON2_HASH: str = _password_hasher.hash("dummy-timing-equalizer-never-matches-2026!")

_LETTER_RE = re.compile(r"[A-Za-z]")
_DIGIT_OR_SYMBOL_RE = re.compile(r"[^A-Za-z\s]")


class TokenVerifier(Protocol):
    """Protocol abstracting access-token verification for future asymmetric/JWKS plug-in."""

    def verify_access_token(self, token: str) -> dict[str, Any]: ...


def validate_password_strength(
    password: str,
    *,
    phone_e164: str | None = None,
    email: str | None = None,
) -> str:
    """Validate password complexity (`12-128` chars, letter + digit/symbol, no identity leaks)."""
    if not isinstance(password, str) or password != password.strip() and not password.strip():
        raise DomainValidationError("Password must not be empty or whitespace only.")
    if len(password) < 12 or len(password) > 128:
        raise DomainValidationError("Password length must be between 12 and 128 characters.")
    if password.strip() == "":
        raise DomainValidationError("Password must not be whitespace only.")
    if _LETTER_RE.search(password) is None or _DIGIT_OR_SYMBOL_RE.search(password) is None:
        raise DomainValidationError(
            "Password must contain at least one letter and at least one digit or symbol."
        )

    lower_pw = password.lower()
    if phone_e164:
        digits_full = phone_e164.lstrip("+").lower()
        digits_local = digits_full[-10:] if len(digits_full) >= 10 else digits_full
        if digits_local and digits_local in lower_pw:
            raise DomainValidationError("Password must not contain your phone number.")
    if email:
        normalized_email = email.strip().lower()
        local_part = normalized_email.split("@", 1)[0]
        if normalized_email in lower_pw or (len(local_part) >= 4 and local_part in lower_pw):
            raise DomainValidationError("Password must not contain your email address.")
    return password


def normalize_email(email: str) -> str:
    """Trim whitespace and lowercase email; enforce structural `@` format."""
    cleaned = email.strip().lower()
    if (
        not cleaned
        or len(cleaned) > 255
        or " " in cleaned
        or cleaned.count("@") != 1
    ):
        raise DomainValidationError("Invalid email address format.")
    local, domain = cleaned.split("@", 1)
    if (
        not local
        or not domain
        or "." not in domain
        or domain.startswith(".")
        or domain.endswith(".")
    ):
        raise DomainValidationError("Invalid email domain format.")
    return cleaned


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _password_hasher.hash(plain_password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against a stored Argon2id hash."""
    try:
        return _password_hasher.verify(plain_password, password_hash)
    except Exception:
        return False


def generate_opaque_token(nbytes: int = 32) -> str:
    """Generate a high-entropy URL-safe opaque token (e.g. refresh token)."""
    return secrets.token_urlsafe(nbytes)


def hash_token_sha256(raw_value: str) -> str:
    """Compute hex SHA-256 digest (used for refresh tokens, IPs, UAs, idempotency keys)."""
    return hashlib.sha256(raw_value.encode("utf-8")).hexdigest()


def mask_phone_e164(phone_e164: str) -> str:
    """Mask mobile number preserving country prefix and last 4 digits (`+91******3210`)."""
    if len(phone_e164) <= 7:
        return "***"
    return f"{phone_e164[:3]}******{phone_e164[-4:]}"


def create_access_token(
    subject: str,
    roles: list[str] | None = None,
    *,
    token_version: int = 1,
    jti: str | None = None,
) -> str:
    """Issue a short-lived signed JWT access token with `kid`, `jti`, `ver`, `iss`, and `aud`."""
    settings = get_settings()
    active_kid, keyring = settings.get_jwt_keyring()
    signing_secret = keyring[active_kid]
    now = datetime.now(UTC)
    expire = now + timedelta(minutes=settings.jwt_access_token_expire_minutes)
    payload: dict[str, Any] = {
        "sub": subject,
        "roles": roles or [],
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "iat": int(now.timestamp()),
        "exp": int(expire.timestamp()),
        "jti": jti or str(uuid.uuid4()),
        "ver": token_version,
        "type": "access",
    }
    headers = {"kid": active_kid}
    return jwt.encode(payload, signing_secret, algorithm=settings.jwt_algorithm, headers=headers)


class Hs256MultiKeyVerifier:
    """Multi-key HS256 verifier supporting zero-downtime `kid` rotation."""

    def verify_access_token(self, token: str) -> dict[str, Any]:
        settings = get_settings()
        _, keyring = settings.get_jwt_keyring()

        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as exc:
            raise UnauthorizedError("Malformed authentication token header.") from exc

        kid = header.get("kid")
        if kid is not None:
            secret = keyring.get(str(kid))
            if secret is None:
                raise UnauthorizedError("Unknown or retired token signing key.")
            candidate_secrets = [secret]
        else:
            # Backward-safe only for single default secret without multi-key rotation
            candidate_secrets = (
                [settings.jwt_secret_key]
                if not settings.jwt_signing_keys
                else list(keyring.values())
            )

        last_exc: Exception | None = None
        payload: dict[str, Any] | None = None
        for secret in candidate_secrets:
            try:
                payload = jwt.decode(
                    token,
                    secret,
                    algorithms=[settings.jwt_algorithm],
                    issuer=settings.jwt_issuer,
                    audience=settings.jwt_audience,
                    options={"require": ["exp", "iat", "sub", "iss", "aud", "type", "jti", "ver"]},
                )
                break
            except jwt.PyJWTError as exc:
                last_exc = exc

        if payload is None:
            raise UnauthorizedError("Invalid or expired authentication token.") from last_exc

        if (
            payload.get("type") != "access"
            or not payload.get("sub")
            or not payload.get("jti")
            or not isinstance(payload.get("ver"), int)
        ):
            raise UnauthorizedError("Invalid authentication token claims.")
        return payload


_default_verifier: TokenVerifier = Hs256MultiKeyVerifier()


def verify_access_token(token: str) -> dict[str, Any]:
    """Verify an access token via the active TokenVerifier implementation."""
    return _default_verifier.verify_access_token(token)


def decode_access_token(token: str) -> dict[str, Any]:
    """Decode and validate an access token (signature, exp, iss, aud, jti, ver, type)."""
    return verify_access_token(token)
