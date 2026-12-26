"""Pydantic schemas and PII-free validation rules for administrative operations."""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.errors import DomainValidationError

_EMAIL_IN_TEXT_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE_IN_TEXT_RE = re.compile(r"(?:\+?91[\s-]?)?[6-9][0-9]{9}\b|\b[0-9]{12}\b")
_CANONICAL_UUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
_FORBIDDEN_AUDIT_KEYS = frozenset(
    {
        "phone",
        "phone_e164",
        "mobile",
        "email",
        "full_name",
        "name",
        "aadhaar",
        "pan",
        "password",
        "otp",
        "token",
    }
)


def _contains_raw_pii_text(value: str) -> bool:
    """Detect raw emails, Indian mobile numbers, or 12-digit numbers outside canonical UUIDs."""
    if _EMAIL_IN_TEXT_RE.search(value):
        return True
    without_uuids = _CANONICAL_UUID_RE.sub(" ", value)
    return bool(_PHONE_IN_TEXT_RE.search(without_uuids))


def assert_no_raw_pii_in_text(text_value: str) -> str:
    """Reject raw phone numbers, Aadhaar-like digits, or emails in append-only reasons."""
    cleaned = text_value.strip()
    if len(cleaned) < 5:
        raise DomainValidationError("Audit reason must be at least 5 non-whitespace characters.")
    if _contains_raw_pii_text(cleaned):
        raise DomainValidationError(
            "Direct PII (email/phone/12-digit numbers) is prohibited in append-only audit reasons."
        )
    return cleaned


def assert_no_raw_pii_in_mapping(payload: dict[str, Any]) -> dict[str, Any]:
    """Ensure append-only audit JSON snapshots contain UUIDs/codes only, never raw PII."""
    for key, val in payload.items():
        if key.lower() in _FORBIDDEN_AUDIT_KEYS:
            raise DomainValidationError(
                f"Direct PII key '{key}' is prohibited inside administrative_records JSON."
            )
        if isinstance(val, str) and _contains_raw_pii_text(val):
            raise DomainValidationError(
                "Direct PII values are prohibited inside administrative_records JSON snapshots."
            )
    return payload


class AdminRoleMutationRequest(BaseModel):
    """Payload to grant or revoke a role for a user with mandatory non-PII reason."""

    action: Literal["grant", "revoke"]
    role_code: Literal["farmer", "landowner", "business", "verifier", "admin"]
    reason: str = Field(min_length=5, max_length=500)


class AdminRoleMutationResponse(BaseModel):
    """Result of an audited role grant/revocation."""

    user_id: uuid.UUID
    action: Literal["grant", "revoke"]
    role_code: str
    roles: list[str]
    audit_record_id: uuid.UUID


class AdministrativeRecordResponse(BaseModel):
    """Read-only representation of an append-only administrative_records row."""

    id: uuid.UUID
    actor_user_id: uuid.UUID
    action: str
    target_entity: str
    target_id: str
    reason: str
    before_state_json: dict[str, Any]
    after_state_json: dict[str, Any]
    request_id: str | None = None
    created_at: datetime


class AdministrativeAuditListResponse(BaseModel):
    """Paginated administrative audit ledger response."""

    items: list[AdministrativeRecordResponse]
    limit: int
    offset: int


class WorkerQueueCountsResponse(BaseModel):
    """Aggregate counts across canonical worker_jobs lifecycle statuses."""

    model_config = ConfigDict(extra="forbid")

    queued: int
    leased: int
    succeeded: int
    failed: int
    dead_letter: int
    cancelled: int
    total: int


class WorkerHeartbeatSummaryResponse(BaseModel):
    """Sanitized worker heartbeat state without credentials or internal infrastructure URLs."""

    model_config = ConfigDict(extra="forbid")

    worker_id: str
    status: str
    effective_status: str
    is_stale: bool
    started_at: datetime
    last_heartbeat_at: datetime
    last_reconcile_at: datetime | None = None
    av_engine_version: str | None = None
    av_signature_date: datetime | None = None
    av_freshness_ok: bool
    inflight_jobs: int
    version: str


class AdminWorkerHealthResponse(BaseModel):
    """Administrator worker-health summary distinguishing healthy, degraded, and unavailable."""

    model_config = ConfigDict(extra="forbid")

    overall_status: Literal["healthy", "degraded", "unavailable"]
    observed_at: datetime
    stale_after_seconds: int
    av_max_signature_age_hours: int
    queue_counts: WorkerQueueCountsResponse
    workers: list[WorkerHeartbeatSummaryResponse]


class AdminWorkerJobSummaryResponse(BaseModel):
    """Strictly projected worker-job summary excluding payloads, storage keys, tokens, and PII."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    job_type: str
    status: str
    priority: int
    attempts: int
    max_attempts: int
    available_at: datetime
    locked_until: datetime | None = None
    worker_id: str | None = None
    last_error_code: str | None = None
    last_error_detail: str | None = None
    request_id: str | None = None
    target_asset_id: uuid.UUID | None = None
    purge_reason: str | None = None
    retryable: bool
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None = None


class AdminWorkerJobListResponse(BaseModel):
    """Paginated, read-only administrator worker-job summary response."""

    model_config = ConfigDict(extra="forbid")

    items: list[AdminWorkerJobSummaryResponse]
    limit: int
    offset: int
    total: int


class AdminWorkerJobRetryRequest(BaseModel):
    """Audited administrator request to retry an eligible failed or dead-letter worker job."""

    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=5, max_length=500)


class AdminWorkerJobRetryResponse(BaseModel):
    """Result of an audited worker-job requeue bound to an immutable audit record."""

    model_config = ConfigDict(extra="forbid")

    job: AdminWorkerJobSummaryResponse
    audit_record_id: uuid.UUID


class AdminUserSummaryResponse(BaseModel):
    """Sanitized user governance summary (masked identifiers only)."""

    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    phone_masked: str | None = None
    email_domain: str | None = None
    is_active: bool
    is_phone_verified: bool
    roles: list[str]
    state_code: str | None = None
    preferred_language: str
    created_at: datetime


class AdminUserListResponse(BaseModel):
    """Paginated user management directory response."""

    items: list[AdminUserSummaryResponse]
    total: int
    limit: int
    offset: int


class AdminUserStatusRequest(BaseModel):
    """Activate or suspend a user account with mandatory audited reason."""

    model_config = ConfigDict(extra="forbid")

    is_active: bool
    reason: str = Field(min_length=5, max_length=500)


class AdminUserStatusResponse(BaseModel):
    """Result of audited user activation/suspension."""

    user_id: uuid.UUID
    is_active: bool
    audit_record_id: uuid.UUID


class AdminListingSummaryResponse(BaseModel):
    """Administrative summary for agricultural or commercial property moderation."""

    id: uuid.UUID
    owner_user_id: uuid.UUID
    marketplace_type: Literal["agricultural", "commercial"]
    title: str
    status: str
    moderation_status: str
    moderation_notes: str | None = None
    verification_tier: str
    state_code: str
    locality_text: str
    expected_rent_inr: str
    rent_period: str
    created_at: datetime
    updated_at: datetime


class AdminListingListResponse(BaseModel):
    """Paginated moderation queue listing response."""

    items: list[AdminListingSummaryResponse]
    total: int
    limit: int
    offset: int


class AdminListingModerateRequest(BaseModel):
    """Moderation and verification-tier decision with mandatory non-PII reason."""

    model_config = ConfigDict(extra="forbid")

    moderation_status: Literal["approved", "flagged", "rejected", "pending_review"]
    verification_tier: Literal["self_declared", "document_submitted", "verified"] | None = None
    reason: str = Field(min_length=5, max_length=500)


class AdminListingModerateResponse(BaseModel):
    """Audited moderation outcome."""

    listing: AdminListingSummaryResponse
    audit_record_id: uuid.UUID


class AdminStorageAssetSummaryResponse(BaseModel):
    """Privacy-preserving admin queue summary for storage verification & quarantine."""

    asset_id: uuid.UUID
    owner_user_id: uuid.UUID
    category: str
    storage_stage: str
    visibility: str
    upload_status: str
    verification_status: str
    scan_status: str
    metadata_stripped: bool
    legal_hold: bool
    created_at: datetime


class AdminStorageAssetListResponse(BaseModel):
    """Paginated storage assets moderation queue."""

    items: list[AdminStorageAssetSummaryResponse]
    total: int
    limit: int
    offset: int


class AdminStorageVisibilityRequest(BaseModel):
    """Promote/revoke clean photo visibility with mandatory non-PII reason."""

    model_config = ConfigDict(extra="forbid")

    visibility: Literal["private", "public_approved"]
    reason: str = Field(min_length=5, max_length=500)


class AdminStorageVisibilityResponse(BaseModel):
    """Audited visibility change outcome."""

    asset_id: uuid.UUID
    visibility: str
    audit_record_id: uuid.UUID

