"""Create Cloudflare R2 storage_objects, storage_access_logs, and user avatar FK.

Revision ID: 20261214_0004
Revises: 20261213_0003
Create Date: 2026-12-14 09:30:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "20261214_0004"
down_revision: str | Sequence[str] | None = "20261213_0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "storage_objects",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_user_id", sa.Uuid(), nullable=False),
        sa.Column("bucket_identifier", sa.String(length=64), nullable=False),
        sa.Column("object_key", sa.String(length=255), nullable=False),
        sa.Column(
            "storage_stage",
            sa.String(length=24),
            server_default=sa.text("'quarantine'"),
            nullable=False,
        ),
        sa.Column("category", sa.String(length=48), nullable=False),
        sa.Column(
            "visibility",
            sa.String(length=24),
            server_default=sa.text("'private'"),
            nullable=False,
        ),
        sa.Column(
            "original_filename",
            sa.String(length=255),
            server_default=sa.text("''"),
            nullable=False,
        ),
        sa.Column("declared_content_type", sa.String(length=128), nullable=False),
        sa.Column("detected_content_type", sa.String(length=128), nullable=True),
        sa.Column("declared_size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("file_size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("declared_sha256", sa.String(length=64), nullable=True),
        sa.Column("sha256_checksum", sa.String(length=64), nullable=True),
        sa.Column("etag", sa.String(length=128), nullable=True),
        sa.Column(
            "upload_status",
            sa.String(length=24),
            server_default=sa.text("'initiated'"),
            nullable=False,
        ),
        sa.Column(
            "verification_status",
            sa.String(length=32),
            server_default=sa.text("'pending'"),
            nullable=False,
        ),
        sa.Column(
            "scan_status",
            sa.String(length=24),
            server_default=sa.text("'not_scanned'"),
            nullable=False,
        ),
        sa.Column(
            "legal_hold",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column(
            "owner_access_revoked",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column(
            "r2_purge_pending",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column("idempotency_key_hash", sa.String(length=64), nullable=True),
        sa.Column("request_payload_hash", sa.String(length=64), nullable=True),
        sa.Column("upload_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("verifying_lease_token", sa.Uuid(), nullable=True),
        sa.Column("verifying_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("uploaded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retention_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "category IN ("
            "'farmer_profile_image', 'land_ownership_document', 'agricultural_document', "
            "'identity_verification_evidence', 'crop_farm_photo', "
            "'application_supporting_document', 'general_attachment')",
            name="ck_storage_objects_valid_category",
        ),
        sa.CheckConstraint(
            "storage_stage IN ('quarantine', 'private', 'purged')",
            name="ck_storage_objects_valid_storage_stage",
        ),
        sa.CheckConstraint(
            "visibility IN ('private', 'public_approved')",
            name="ck_storage_objects_valid_visibility",
        ),
        sa.CheckConstraint(
            "upload_status IN ("
            "'initiated', 'verifying', 'verified', 'failed', 'expired', 'deleted')",
            name="ck_storage_objects_valid_upload_status",
        ),
        sa.CheckConstraint(
            "verification_status IN ("
            "'pending', 'signature_verified', 'signature_rejected', "
            "'admin_verified', 'quarantined')",
            name="ck_storage_objects_valid_verification_status",
        ),
        sa.CheckConstraint(
            "scan_status IN ('not_scanned', 'pending', 'clean', 'infected')",
            name="ck_storage_objects_valid_scan_status",
        ),
        sa.CheckConstraint(
            "declared_size_bytes > 0",
            name="ck_storage_objects_declared_size_positive",
        ),
        sa.CheckConstraint(
            "file_size_bytes IS NULL OR file_size_bytes > 0",
            name="ck_storage_objects_file_size_positive",
        ),
        sa.CheckConstraint(
            "(upload_status != 'verifying') OR "
            "(verifying_until IS NOT NULL AND verifying_lease_token IS NOT NULL)",
            name="ck_storage_objects_verifying_lease_invariant",
        ),
        sa.ForeignKeyConstraint(
            ["owner_user_id"],
            ["users.id"],
            name="fk_storage_objects_owner_user_id_users",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_storage_objects"),
        sa.UniqueConstraint("object_key", name="uq_storage_objects_object_key"),
    )
    op.create_index(
        "ix_storage_objects_owner_created",
        "storage_objects",
        ["owner_user_id", sa.text("created_at DESC"), sa.text("id DESC")],
        unique=False,
    )
    op.create_index(
        "ix_storage_objects_quota_active",
        "storage_objects",
        ["owner_user_id", "upload_status", "upload_expires_at"],
        unique=False,
    )
    op.create_index(
        "ix_storage_objects_cleanup_sweep",
        "storage_objects",
        ["upload_status", "upload_expires_at"],
        unique=False,
    )
    op.create_index(
        "ix_storage_objects_purge_pending",
        "storage_objects",
        ["r2_purge_pending"],
        unique=False,
        postgresql_where=sa.text("r2_purge_pending IS TRUE"),
    )
    op.create_index(
        "uq_storage_objects_owner_idemp",
        "storage_objects",
        ["owner_user_id", "idempotency_key_hash"],
        unique=True,
        postgresql_where=sa.text("idempotency_key_hash IS NOT NULL"),
    )

    op.create_table(
        "storage_access_logs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("asset_id", sa.Uuid(), nullable=False),
        sa.Column("actor_user_id", sa.Uuid(), nullable=True),
        sa.Column("action", sa.String(length=48), nullable=False),
        sa.Column("outcome", sa.String(length=24), nullable=False),
        sa.Column("ip_hash", sa.String(length=64), nullable=True),
        sa.Column("request_id", sa.String(length=64), nullable=True),
        sa.Column(
            "detail_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "action IN ("
            "'upload_initiated', 'upload_completed', 'upload_cancelled', 'download_signed', "
            "'metadata_viewed', 'deleted', 'access_denied', 'quarantined', "
            "'quarantine_released', 'admin_verified')",
            name="ck_storage_access_logs_valid_action",
        ),
        sa.CheckConstraint(
            "outcome IN ('succeeded', 'rejected', 'failed')",
            name="ck_storage_access_logs_valid_outcome",
        ),
        sa.ForeignKeyConstraint(
            ["asset_id"],
            ["storage_objects.id"],
            name="fk_storage_access_logs_asset_id_storage_objects",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"],
            ["users.id"],
            name="fk_storage_access_logs_actor_user_id_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_storage_access_logs"),
    )
    op.create_index(
        "ix_storage_access_logs_asset_created",
        "storage_access_logs",
        ["asset_id", sa.text("created_at DESC")],
        unique=False,
    )
    op.create_index(
        "ix_storage_access_logs_actor_user_id",
        "storage_access_logs",
        ["actor_user_id"],
        unique=False,
    )
    op.create_index(
        "ix_storage_access_logs_request_id",
        "storage_access_logs",
        ["request_id"],
        unique=False,
    )

    # Wire deferred FK on user_profiles.avatar_asset_id created in 20261213_0003
    op.create_foreign_key(
        "fk_user_profiles_avatar_asset_id_storage_objects",
        "user_profiles",
        "storage_objects",
        ["avatar_asset_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(
        "fk_user_profiles_avatar_asset_id_storage_objects",
        "user_profiles",
        type_="foreignkey",
    )

    op.drop_index("ix_storage_access_logs_request_id", table_name="storage_access_logs")
    op.drop_index("ix_storage_access_logs_actor_user_id", table_name="storage_access_logs")
    op.drop_index("ix_storage_access_logs_asset_created", table_name="storage_access_logs")
    op.drop_table("storage_access_logs")

    op.drop_index("uq_storage_objects_owner_idemp", table_name="storage_objects")
    op.drop_index("ix_storage_objects_purge_pending", table_name="storage_objects")
    op.drop_index("ix_storage_objects_cleanup_sweep", table_name="storage_objects")
    op.drop_index("ix_storage_objects_quota_active", table_name="storage_objects")
    op.drop_index("ix_storage_objects_owner_created", table_name="storage_objects")
    op.drop_table("storage_objects")
