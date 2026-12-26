"""SQLAlchemy 2.0 ORM model for property leasing enquiries."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class PropertyEnquiry(Base):
    """Initial communication enquiry between farmer/business requester and owner."""

    __tablename__ = "property_enquiries"
    __table_args__ = (
        CheckConstraint(
            "marketplace_type IN ('agricultural', 'commercial')",
            name="valid_marketplace_type",
        ),
        CheckConstraint(
            "status IN ('submitted', 'viewed', 'responded', "
            "'shortlisted', 'declined', 'withdrawn')",
            name="valid_status",
        ),
        CheckConstraint(
            "proposed_rent_inr IS NULL OR proposed_rent_inr >= 0",
            name="proposed_rent_non_negative",
        ),
        CheckConstraint(
            "proposed_duration_months IS NULL OR proposed_duration_months >= 1",
            name="proposed_duration_positive",
        ),
        CheckConstraint(
            "requester_user_id <> owner_user_id",
            name="no_self_enquiry",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    property_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("properties.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    marketplace_type: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    requester_user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    owner_user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="submitted",
        server_default=text("'submitted'"),
        index=True,
    )
    message: Mapped[str] = mapped_column(Text, nullable=False)
    proposed_rent_inr: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    proposed_duration_months: Mapped[int | None] = mapped_column(Integer, nullable=True)
    owner_response: Mapped[str | None] = mapped_column(Text, nullable=True)
    responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
