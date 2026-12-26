"""Pydantic v2 request and response schemas for Cloudflare R2 object storage."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class StorageUploadInitiateRequest(BaseModel):
    """Request to allocate an initiated private upload session targeting quarantine/."""

    category: str = Field(min_length=3, max_length=48)
    declared_content_type: str = Field(min_length=3, max_length=128)
    declared_size_bytes: int = Field(gt=0)
    original_filename: str = Field(min_length=1, max_length=255)
    declared_sha256: str | None = Field(default=None, min_length=64, max_length=64)


class StorageUploadInitiateResponse(BaseModel):
    """Presigned single-part PUT session details (omits forbidden browser Content-Length)."""

    asset_id: uuid.UUID
    category: str
    upload_status: str
    upload_url: str
    http_method: Literal["PUT"] = "PUT"
    required_headers: dict[str, str]
    expires_at: datetime


class StorageAssetResponse(BaseModel):
    """Sanitized storage asset metadata (never leaks internal object_key or signed URLs)."""

    asset_id: uuid.UUID
    owner_user_id: uuid.UUID
    category: str
    storage_stage: str
    visibility: str
    original_filename: str
    declared_content_type: str
    detected_content_type: str | None = None
    declared_size_bytes: int
    file_size_bytes: int | None = None
    sha256_checksum: str | None = None
    upload_status: str
    verification_status: str
    scan_status: str
    metadata_stripped: bool = False
    legal_hold: bool
    retention_until: datetime | None = None
    uploaded_at: datetime | None = None
    verified_at: datetime | None = None
    created_at: datetime


class StorageAssetListResponse(BaseModel):
    """Paginated owner asset listing."""

    items: list[StorageAssetResponse]
    limit: int
    offset: int
    total: int


class StorageDownloadUrlResponse(BaseModel):
    """Short-lived attachment download URL (90s default TTL)."""

    asset_id: uuid.UUID
    download_url: str
    expires_in_seconds: int
    expires_at: datetime
    content_disposition: Literal["attachment"] = "attachment"


class AdminStorageQuarantineRequest(BaseModel):
    """Admin quarantine or release request with mandatory non-PII reason."""

    action: Literal["quarantine", "release"]
    reason: str = Field(min_length=5, max_length=500)

    @field_validator("reason")
    @classmethod
    def trim_reason(cls, value: str) -> str:
        return value.strip()


class AdminStorageQuarantineResponse(BaseModel):
    """Result of admin quarantine/release mutation with residual TTL disclosure."""

    asset_id: uuid.UUID
    verification_status: str
    audit_record_id: uuid.UUID
    residual_url_note: str


class AdminStorageDeleteRequest(BaseModel):
    """Admin forced delete request with mandatory reason and optional retention override."""

    reason: str = Field(min_length=5, max_length=500)
    override_retention: bool = False

    @field_validator("reason")
    @classmethod
    def trim_reason(cls, value: str) -> str:
        return value.strip()
