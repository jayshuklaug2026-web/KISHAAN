"""Domain contracts, retry/backoff policy, and sanitized failure mapping for worker jobs."""

from __future__ import annotations

import random
import re
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, Protocol, runtime_checkable

from sqlalchemy.exc import SQLAlchemyError

from app.core.errors import KishaanError

_SECRET_URL_RE = re.compile(
    r"(?:[a-z][a-z0-9+.-]*://\S+)|"
    r"(?:X-Amz-[A-Za-z0-9_-]+=[^\s&\"']+)",
    re.IGNORECASE,
)
_CREDENTIAL_RE = re.compile(
    r"(?:\b(?:Proxy-)?Authorization\s*(?:=|:)\s*"
    r"(?:(?:Bearer|Basic|Digest|Token|ApiKey|Api-Key)\s+)?"
    r"(?:\"[^\"]*\"|'[^']*'|[^\s&\"',;]+))|"
    r"(?:\bBearer(?:\s*:\s*|\s+)(?:\"[^\"]*\"|'[^']*'|[^\s&\"',;]+))|"
    r"(?:\bBasic\s+(?=[A-Za-z0-9+/]*[0-9+/=])[A-Za-z0-9+/]{6,}={0,2})|"
    r"(?:\bX-Amz-(?:Signature|Credential|Security-Token)\s*(?:=|:)\s*"
    r"(?:\"[^\"]*\"|'[^']*'|[^\s&\"',;]+))|"
    r"(?:\b(?:password|passwd|pwd|secret|client[-_]?secret|signing[-_]?secret|"
    r"webhook[-_]?secret|token|access[-_]?token|refresh[-_]?token|id[-_]?token|"
    r"session[-_]?token|csrf[-_]?token|api[-_]?token|auth[-_]?token|"
    r"x[-_]?api[-_]?key|api[-_]?key|apikey|access[-_]?key|secret[-_]?key|"
    r"private[-_]?key|signing[-_]?key|auth[-_]?key|authkey|signature|"
    r"credential|credentials)\s*(?:=|:)\s*"
    r"(?:\"[^\"]*\"|'[^']*'|[^\s&\"',;]+))",
    re.IGNORECASE,
)
_STORAGE_KEY_RE = re.compile(
    r"(?:quarantine|private)[/\\][^\s\"',;\])>]+",
    re.IGNORECASE,
)
_CONTROL_BIDI_RE = re.compile(r"[\x00-\x1f\x7f\u200e\u200f\u202a-\u202e\u2066-\u2069]")
_DIGITS_LONG_RE = re.compile(r"\+?\d[\d\s-]{7,}\d")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


class WorkerJobStatus(StrEnum):
    """Canonical lifecycle statuses matching worker_jobs.ck_worker_jobs_valid_status."""

    QUEUED = "queued"
    LEASED = "leased"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    DEAD_LETTER = "dead_letter"
    CANCELLED = "cancelled"


class WorkerHeartbeatStatus(StrEnum):
    """Canonical worker liveness states matching worker_heartbeats status constraints."""

    HEALTHY = "healthy"
    DEGRADED = "degraded"
    DRAINING = "draining"
    STOPPED = "stopped"


class WorkerJobType(StrEnum):
    """Supported background worker job identifiers."""

    SCAN_AND_SANITIZE_ASSET = "scan_and_sanitize_asset"
    PURGE_R2_OBJECT = "purge_r2_object"
    RECONCILE_STORAGE = "reconcile_storage"
    RELAY_OUTBOX = "relay_outbox"


@runtime_checkable
class CodedSafeError(Protocol):
    """Protocol for domain/transient errors exposing non-PII error_code & safe_summary."""

    error_code: str
    safe_summary: str


class PermanentJobFailureError(Exception):
    """Raised by a job handler when failure is permanent and should bypass retries."""

    def __init__(self, error_code: str, safe_summary: str) -> None:
        super().__init__(safe_summary)
        self.error_code = error_code.strip().upper()[:64] or "PERMANENT_JOB_FAILURE"
        self.safe_summary = safe_summary


@dataclass(frozen=True, slots=True)
class ClaimedWorkerJob:
    """Immutable snapshot of a leased worker job passed to handlers outside DB locks."""

    id: uuid.UUID
    job_type: str
    status: str
    idempotency_key: str | None
    payload_json: dict[str, Any]
    priority: int
    attempts: int
    max_attempts: int
    lease_token: uuid.UUID
    worker_id: str
    request_id: str | None
    created_at: datetime


@runtime_checkable
class JobHandler(Protocol):
    """Protocol implemented by registered M004 background job handlers."""

    async def handle(self, job: ClaimedWorkerJob) -> None:
        """Process a single claimed job without owning database commits outside UoW."""
        ...


def compute_retry_delay_seconds(
    attempt: int,
    *,
    base_seconds: float,
    max_seconds: float,
    jitter_ratio: float = 0.2,
    rng: random.Random | None = None,
) -> float:
    """Compute bounded exponential backoff with deterministic-compatible positive jitter.

    Uses ``base_seconds * 2**(attempt - 1)`` capped at ``max_seconds``, plus bounded
    jitter inside ``[0, raw * jitter_ratio]`` clamped to ``max_seconds``.
    """
    exponent = max(0, attempt - 1)
    raw = min(max_seconds, base_seconds * float(2**exponent))
    if raw <= 0.0 or jitter_ratio <= 0.0:
        return max(0.0, raw)
    generator = rng if rng is not None else random.SystemRandom()
    jitter = generator.uniform(0.0, raw * jitter_ratio)
    return min(max_seconds, max(0.0, raw + jitter))


def _scrub_safe_summary(text: str, *, max_length: int = 255) -> str:
    """Scrub URIs/DSNs, credentials, R2 keys, emails, phone numbers, and control chars."""
    limit = max(0, max_length)
    if limit == 0:
        return ""
    try:
        normalized = unicodedata.normalize("NFC", text)
    except TypeError:
        return "Job execution failed."[:limit]
    cleaned = _CONTROL_BIDI_RE.sub(" ", normalized)
    cleaned = _SECRET_URL_RE.sub("[REDACTED_URL]", cleaned)
    cleaned = _CREDENTIAL_RE.sub("[REDACTED_CREDENTIAL]", cleaned)
    cleaned = _STORAGE_KEY_RE.sub("[REDACTED_STORAGE_KEY]", cleaned)
    cleaned = _EMAIL_RE.sub("[REDACTED_EMAIL]", cleaned)
    cleaned = _DIGITS_LONG_RE.sub("[REDACTED_PHONE]", cleaned)
    cleaned = " ".join(cleaned.split())
    return cleaned[:limit] if cleaned else "Job execution failed."[:limit]


def scrub_diagnostic_summary(text: str, *, max_length: int = 255) -> str:
    """Public diagnostic-summary scrubber for persisted or read-back worker error text."""
    return _scrub_safe_summary(text, max_length=max_length)


def sanitize_error_detail(exc: BaseException, *, max_length: int = 255) -> tuple[str, str]:
    """Return strictly non-PII, secret-free (error_code, summary) for worker_jobs persistence.

    Never copies raw untrusted exception strings from arbitrary SDK/SQL/network errors into
    the database, eliminating any possibility of leaking signed URLs, credentials, or PII.
    """
    if isinstance(exc, PermanentJobFailureError):
        return (
            exc.error_code[:64],
            _scrub_safe_summary(exc.safe_summary, max_length=max_length),
        )
    if isinstance(exc, CodedSafeError):
        return (
            exc.error_code.strip().upper()[:64] or "CODED_JOB_ERROR",
            _scrub_safe_summary(exc.safe_summary, max_length=max_length),
        )
    if isinstance(exc, TimeoutError):
        return ("JOB_TIMEOUT", "Job execution timed out within worker wall-clock limit.")
    if isinstance(exc, KishaanError):
        return (
            type(exc).__name__.upper()[:64],
            _scrub_safe_summary(exc.title, max_length=max_length),
        )
    if isinstance(exc, SQLAlchemyError):
        return ("DATABASE_ERROR", "Database operation failed during job execution.")
    exc_name = type(exc).__name__
    return (
        exc_name.upper()[:64],
        f"Unhandled {exc_name} during job execution."[:max_length],
    )
