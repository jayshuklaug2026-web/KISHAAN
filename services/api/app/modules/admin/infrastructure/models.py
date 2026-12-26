"""SQLAlchemy 2.0 ORM model for append-only administrative audit records."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import JSON, CheckConstraint, DateTime, ForeignKey, String, Uuid, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base

_JSONB_VARIANT = JSON().with_variant(JSONB(), "postgresql")


class AdministrativeRecord(Base):
    """Append-only administrative ledger protected at PostgreSQL trigger level."""

    __tablename__ = "administrative_records"
    __table_args__ = (
        CheckConstraint("length(trim(reason)) >= 5", name="reason_min_length"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    actor_user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    action: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    target_entity: Mapped[str] = mapped_column(String(64), nullable=False)
    target_id: Mapped[str] = mapped_column(String(64), nullable=False)
    reason: Mapped[str] = mapped_column(String(500), nullable=False)
    before_state_json: Mapped[dict[str, Any]] = mapped_column(
        _JSONB_VARIANT, nullable=False, default=dict
    )
    after_state_json: Mapped[dict[str, Any]] = mapped_column(
        _JSONB_VARIANT, nullable=False, default=dict
    )
    request_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
