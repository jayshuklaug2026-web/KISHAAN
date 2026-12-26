"""Structured JSON logging with request correlation IDs and PII redaction."""

import logging
import re
import sys
from contextvars import ContextVar
from typing import Any

import structlog
from structlog.types import EventDict, Processor, WrappedLogger

request_id_ctx: ContextVar[str | None] = ContextVar("request_id", default=None)

REDACTED_VALUE = "[REDACTED]"
SENSITIVE_KEYS = frozenset(
    {
        "password",
        "password_hash",
        "otp",
        "token",
        "access_token",
        "refresh_token",
        "authorization",
        "x-internal-service-token",
        "aadhaar",
        "aadhaar_number",
        "pan",
        "pan_number",
        "gstin",
        "phone",
        "phone_e164",
        "secret",
        "jwt_secret_key",
        "jwt_signing_keys",
        "ml_internal_token",
        "msg91_auth_key",
        "authkey",
        "otp_hash",
        "otp_salt",
        "token_hash",
        "kishaan_refresh",
        "cookie",
        "set-cookie",
        "bootstrap_admin_password",
        "presigned_url",
        "download_url",
        "upload_url",
        "x-amz-signature",
        "x-amz-credential",
        "x-amz-security-token",
        "object_storage_access_key_id",
        "object_storage_secret_access_key",
    }
)

_SIGNED_URL_PARAM_RE = re.compile(
    r"(X-Amz-(?:Signature|Credential|Security-Token)=)([^&\s]+)",
    re.IGNORECASE,
)


def _scrub_value(value: Any) -> Any:
    """Recursively mask sensitive keys and signed URL credentials inside strings/dicts/lists."""
    if isinstance(value, dict):
        return {
            k: REDACTED_VALUE if str(k).lower() in SENSITIVE_KEYS else _scrub_value(v)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_scrub_value(item) for item in value]
    if isinstance(value, str) and "x-amz-" in value.lower():
        return _SIGNED_URL_PARAM_RE.sub(rf"\1{REDACTED_VALUE}", value)
    return value


def redact_pii_processor(
    _logger: WrappedLogger, _method_name: str, event_dict: EventDict
) -> EventDict:
    """Redact sensitive PII, credentials, and tokens before log emission."""
    for key in list(event_dict.keys()):
        if key.lower() in SENSITIVE_KEYS:
            event_dict[key] = REDACTED_VALUE
        else:
            event_dict[key] = _scrub_value(event_dict[key])
    return event_dict


def inject_request_context(
    _logger: WrappedLogger, _method_name: str, event_dict: EventDict
) -> EventDict:
    """Attach active request_id and service identifier to each log event."""
    req_id = request_id_ctx.get()
    if req_id is not None:
        event_dict.setdefault("request_id", req_id)
    event_dict.setdefault("service", "kishaan-api")
    return event_dict


def configure_logging(log_level: str = "INFO") -> None:
    """Configure stdlib logging and structlog JSON processors."""
    shared_processors: list[Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        inject_request_context,
        redact_pii_processor,
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
    ]

    structlog.configure(
        processors=[
            *shared_processors,
            structlog.processors.JSONRenderer(),
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )

    logging.basicConfig(
        format="%(message)s",
        stream=sys.stdout,
        level=getattr(logging, log_level.upper(), logging.INFO),
        force=True,
    )


def get_logger(name: str) -> structlog.stdlib.BoundLogger:
    """Return a structured logger bound to module name."""
    return structlog.get_logger(name)  # type: ignore[no-any-return]
