"""Add worker_jobs, worker_heartbeats, storage scan columns, and outbox lease/poll index.

Revision ID: 20261216_0006
Revises: 20261214_0005
Create Date: 2026-12-16 11:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "20261216_0006"
down_revision: str | Sequence[str] | None = "20261214_0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. worker_jobs durable PostgreSQL queue
    op.create_table(
        "worker_jobs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("job_type", sa.String(length=64), nullable=False),
        sa.Column(
            "status",
            sa.String(length=24),
            server_default=sa.text("'queued'"),
            nullable=False,
        ),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column(
            "payload_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "priority",
            sa.Integer(),
            server_default=sa.text("100"),
            nullable=False,
        ),
        sa.Column(
            "attempts",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "max_attempts",
            sa.Integer(),
            server_default=sa.text("5"),
            nullable=False,
        ),
        sa.Column(
            "available_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lease_token", sa.Uuid(), nullable=True),
        sa.Column("worker_id", sa.String(length=128), nullable=True),
        sa.Column("last_error_code", sa.String(length=64), nullable=True),
        sa.Column("last_error_detail", sa.String(length=255), nullable=True),
        sa.Column("request_id", sa.String(length=64), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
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
            "status IN ('queued', 'leased', 'succeeded', 'failed', 'dead_letter', 'cancelled')",
            name="ck_worker_jobs_valid_status",
        ),
        sa.CheckConstraint(
            "attempts >= 0",
            name="ck_worker_jobs_attempts_non_negative",
        ),
        sa.CheckConstraint(
            "max_attempts >= 1",
            name="ck_worker_jobs_max_attempts_positive",
        ),
        sa.CheckConstraint(
            "(status != 'leased') OR "
            "(locked_until IS NOT NULL AND lease_token IS NOT NULL AND worker_id IS NOT NULL)",
            name="ck_worker_jobs_leased_invariant",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_worker_jobs"),
    )
    op.create_index(
        "uq_worker_jobs_active_idemp",
        "worker_jobs",
        ["idempotency_key"],
        unique=True,
        postgresql_where=sa.text(
            "idempotency_key IS NOT NULL AND status IN ('queued', 'leased', 'succeeded')"
        ),
    )
    op.create_index(
        "ix_worker_jobs_poll",
        "worker_jobs",
        ["status", "available_at", "priority", "created_at"],
        unique=False,
        postgresql_where=sa.text("status = 'queued'"),
    )
    op.create_index(
        "ix_worker_jobs_stale_leases",
        "worker_jobs",
        ["locked_until"],
        unique=False,
        postgresql_where=sa.text("status = 'leased'"),
    )
    op.create_index(
        "ix_worker_jobs_job_type_status",
        "worker_jobs",
        ["job_type", "status"],
        unique=False,
    )

    # 2. worker_heartbeats liveness & AV freshness table
    op.create_table(
        "worker_heartbeats",
        sa.Column("worker_id", sa.String(length=128), nullable=False),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "last_heartbeat_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("last_reconcile_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("av_engine_version", sa.String(length=128), nullable=True),
        sa.Column("av_signature_date", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "av_freshness_ok",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column(
            "inflight_jobs",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("version", sa.String(length=64), nullable=False),
        sa.Column(
            "status",
            sa.String(length=24),
            server_default=sa.text("'healthy'"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('healthy', 'degraded', 'draining', 'stopped')",
            name="ck_worker_heartbeats_valid_status",
        ),
        sa.CheckConstraint(
            "inflight_jobs >= 0",
            name="ck_worker_heartbeats_inflight_non_negative",
        ),
        sa.PrimaryKeyConstraint("worker_id", name="pk_worker_heartbeats"),
    )

    # 3. storage_objects additive scan & sanitization columns
    op.drop_constraint(
        "ck_storage_objects_valid_scan_status",
        "storage_objects",
        type_="check",
    )
    op.create_check_constraint(
        "ck_storage_objects_valid_scan_status",
        "storage_objects",
        "scan_status IN ('not_scanned', 'pending', 'clean', 'infected', 'failed')",
    )
    op.add_column(
        "storage_objects",
        sa.Column(
            "metadata_stripped",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )
    op.add_column(
        "storage_objects",
        sa.Column("scan_completed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "storage_objects",
        sa.Column("scan_engine", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "storage_objects",
        sa.Column("last_scan_job_id", sa.Uuid(), nullable=True),
    )
    op.create_foreign_key(
        "fk_storage_objects_last_scan_job_id_worker_jobs",
        "storage_objects",
        "worker_jobs",
        ["last_scan_job_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_storage_objects_last_scan_job_id",
        "storage_objects",
        ["last_scan_job_id"],
        unique=False,
    )

    # 4. outbox_events worker lease & allowlisted polling index
    op.add_column(
        "outbox_events",
        sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "outbox_events",
        sa.Column("lease_token", sa.Uuid(), nullable=True),
    )
    op.add_column(
        "outbox_events",
        sa.Column("last_error", sa.String(length=255), nullable=True),
    )
    op.create_index(
        "ix_outbox_events_poll",
        "outbox_events",
        ["event_type", "status", "available_at"],
        unique=False,
        postgresql_where=sa.text("status IN ('pending', 'failed')"),
    )


def downgrade() -> None:
    op.drop_index("ix_outbox_events_poll", table_name="outbox_events")
    op.drop_column("outbox_events", "last_error")
    op.drop_column("outbox_events", "lease_token")
    op.drop_column("outbox_events", "locked_until")

    op.drop_index("ix_storage_objects_last_scan_job_id", table_name="storage_objects")
    op.drop_constraint(
        "fk_storage_objects_last_scan_job_id_worker_jobs",
        "storage_objects",
        type_="foreignkey",
    )
    op.drop_column("storage_objects", "last_scan_job_id")
    op.drop_column("storage_objects", "scan_engine")
    op.drop_column("storage_objects", "scan_completed_at")
    op.drop_column("storage_objects", "metadata_stripped")
    op.drop_constraint(
        "ck_storage_objects_valid_scan_status",
        "storage_objects",
        type_="check",
    )
    op.create_check_constraint(
        "ck_storage_objects_valid_scan_status",
        "storage_objects",
        "scan_status IN ('not_scanned', 'pending', 'clean', 'infected')",
    )

    op.drop_table("worker_heartbeats")

    op.drop_index("ix_worker_jobs_job_type_status", table_name="worker_jobs")
    op.drop_index("ix_worker_jobs_stale_leases", table_name="worker_jobs")
    op.drop_index("ix_worker_jobs_poll", table_name="worker_jobs")
    op.drop_index("uq_worker_jobs_active_idemp", table_name="worker_jobs")
    op.drop_table("worker_jobs")
