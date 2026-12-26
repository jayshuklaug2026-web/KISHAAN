"""SQLAlchemy 2.0 ORM models for Cloudflare R2 storage objects and access logs."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Uuid,
    desc,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.modules.worker.infrastructure import models as _worker_models  # noqa: F401

_JSONB_VARIANT = JSON().with_variant(JSONB(), "postgresql")


class StorageObject(Base):
    """Authoritative metadata and upload lifecycle state for private R2 assets."""

    __tablename__ = "storage_objects"
    __table_args__ = (
        CheckConstraint(
            "category IN ("
            "'farmer_profile_image', 'land_ownership_document', 'agricultural_document', "
            "'identity_verification_evidence', 'crop_farm_photo', "
            "'application_supporting_document', 'general_attachment')",
            name="valid_category",
        ),
        CheckConstraint(
            "storage_stage IN ('quarantine', 'private', 'purged')",
            name="valid_storage_stage",
        ),
        CheckConstraint(
            "visibility IN ('private', 'public_approved')",
            name="valid_visibility",
        ),
        CheckConstraint(
            "upload_status IN ("
            "'initiated', 'verifying', 'verified', 'failed', 'expired', 'deleted')",
            name="valid_upload_status",
        ),
        CheckConstraint(
            "verification_status IN ("
            "'pending', 'signature_verified', 'signature_rejected', "
            "'admin_verified', 'quarantined')",
            name="valid_verification_status",
        ),
        CheckConstraint(
            "scan_status IN ('not_scanned', 'pending', 'clean', 'infected', 'failed')",
            name="valid_scan_status",
        ),
        CheckConstraint("declared_size_bytes > 0", name="declared_size_positive"),
        CheckConstraint(
            "file_size_bytes IS NULL OR file_size_bytes > 0",
            name="file_size_positive",
        ),
        CheckConstraint(
            "(upload_status != 'verifying') OR "
            "(verifying_until IS NOT NULL AND verifying_lease_token IS NOT NULL)",
            name="verifying_lease_invariant",
        ),
        Index(
            "ix_storage_objects_owner_created",
            "owner_user_id",
            desc("created_at"),
            desc("id"),
        ),
        Index(
            "ix_storage_objects_quota_active",
            "owner_user_id",
            "upload_status",
            "upload_expires_at",
        ),
        Index(
            "ix_storage_objects_cleanup_sweep",
            "upload_status",
            "upload_expires_at",
        ),
        Index(
            "ix_storage_objects_purge_pending",
            "r2_purge_pending",
            postgresql_where=text("r2_purge_pending IS TRUE"),
            sqlite_where=text("r2_purge_pending = 1"),
        ),
        Index(
            "uq_storage_objects_owner_idemp",
            "owner_user_id",
            "idempotency_key_hash",
            unique=True,
            postgresql_where=text("idempotency_key_hash IS NOT NULL"),
            sqlite_where=text("idempotency_key_hash IS NOT NULL"),
        ),
        Index("ix_storage_objects_last_scan_job_id", "last_scan_job_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    owner_user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    bucket_identifier: Mapped[str] = mapped_column(String(64), nullable=False)
    object_key: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    storage_stage: Mapped[str] = mapped_column(
        String(24), nullable=False, default="quarantine", server_default=text("'quarantine'")
    )
    category: Mapped[str] = mapped_column(String(48), nullable=False)
    visibility: Mapped[str] = mapped_column(
        String(24), nullable=False, default="private", server_default=text("'private'")
    )
    original_filename: Mapped[str] = mapped_column(
        String(255), nullable=False, default="", server_default=text("''")
    )
    declared_content_type: Mapped[str] = mapped_column(String(128), nullable=False)
    detected_content_type: Mapped[str | None] = mapped_column(String(128), nullable=True)
    declared_size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    file_size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    declared_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    sha256_checksum: Mapped[str | None] = mapped_column(String(64), nullable=True)
    etag: Mapped[str | None] = mapped_column(String(128), nullable=True)
    upload_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="initiated", server_default=text("'initiated'")
    )
    verification_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="pending", server_default=text("'pending'")
    )
    scan_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="not_scanned", server_default=text("'not_scanned'")
    )
    metadata_stripped: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    scan_completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    scan_engine: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_scan_job_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey(
            "worker_jobs.id",
            ondelete="SET NULL",
            name="fk_storage_objects_last_scan_job_id_worker_jobs",
        ),
        nullable=True,
    )
    legal_hold: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    owner_access_revoked: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    r2_purge_pending: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    idempotency_key_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    request_payload_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    upload_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    verifying_lease_token: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), nullable=True
    )
    verifying_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    uploaded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    retention_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class StorageAccessLog(Base):
    """Operational and security access audit trail for R2 asset interactions."""

    __tablename__ = "storage_access_logs"
    __table_args__ = (
        CheckConstraint(
            "action IN ("
            "'upload_initiated', 'upload_completed', 'upload_cancelled', 'download_signed', "
            "'metadata_viewed', 'deleted', 'access_denied', 'quarantined', "
            "'quarantine_released', 'admin_verified')",
            name="valid_action",
        ),
        CheckConstraint(
            "outcome IN ('succeeded', 'rejected', 'failed')",
            name="valid_outcome",
        ),
        Index("ix_storage_access_logs_asset_created", "asset_id", desc("created_at")),
        Index("ix_storage_access_logs_actor_user_id", "actor_user_id"),
        Index("ix_storage_access_logs_request_id", "request_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    asset_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("storage_objects.id", ondelete="CASCADE"),
        nullable=False,
    )
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    action: Mapped[str] = mapped_column(String(48), nullable=False)
    outcome: Mapped[str] = mapped_column(String(24), nullable=False)
    ip_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    request_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    detail_json: Mapped[dict[str, Any]] = mapped_column(
        _JSONB_VARIANT, nullable=False, default=dict
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
