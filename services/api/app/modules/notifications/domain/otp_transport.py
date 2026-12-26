"""Abstract OtpTransport contract and typed dispatch failure classifications."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class OtpDispatchResult:
    """Confirmed HTTP acceptance result from an OtpTransport provider."""

    provider_request_id: str | None
    accepted: bool = True


class OtpTransportError(Exception):
    """Base error raised by OtpTransport adapters (never leaks OTP or authkey)."""


class OtpTransportPreSendError(OtpTransportError):
    """Unambiguous pre-send or pre-acceptance error (`ConnectTimeout`, TLS, `400`/`401`/`403`).

    Financial budget reservation can be refunded cleanly; no SMS left the server.
    """


class OtpTransportAmbiguousError(OtpTransportError):
    """Uncertain upstream acceptance (`ReadTimeout`, mid-stream drop, `5xx`).

    SMS may already have been queued/dispatched by provider: NEVER auto-resend.
    """


class OtpTransport(Protocol):
    """Pluggable SMS OTP transport interface isolating provider HTTP mechanics."""

    async def send_otp(
        self,
        *,
        phone_e164: str,
        otp_code: str,
        ttl_seconds: int,
        request_id: str | None = None,
    ) -> OtpDispatchResult: ...
