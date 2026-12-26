"""SQLAlchemy 2.0 ORM models for commercial and industrial property listings."""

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
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base

COMMERCIAL_CATEGORIES: tuple[str, ...] = (
    "warehouse",
    "dark_store",
    "retail_outlet",
    "industrial_plot",
    "factory_premises",
    "logistics_facility",
    "cold_storage",
)

ZONING_CLU_STATUSES: tuple[str, ...] = (
    "industrial",
    "commercial",
    "logistics",
    "mixed_use",
    "pending_clu",
)


class CommercialProperty(Base):
    """Commercial & industrial marketplace extension of a shared Property record (1:1)."""

    __tablename__ = "commercial_properties"
    __table_args__ = (
        CheckConstraint(
            "commercial_category IN ("
            "'warehouse', 'dark_store', 'retail_outlet', 'industrial_plot', "
            "'factory_premises', 'logistics_facility', 'cold_storage')",
            name="valid_commercial_category",
        ),
        CheckConstraint(
            "zoning_clu_status IN ("
            "'industrial', 'commercial', 'logistics', 'mixed_use', 'pending_clu')",
            name="valid_zoning_clu_status",
        ),
        CheckConstraint(
            "built_up_area_sqm IS NULL OR built_up_area_sqm > 0",
            name="built_up_area_positive",
        ),
        CheckConstraint(
            "clear_height_m IS NULL OR clear_height_m > 0",
            name="clear_height_positive",
        ),
        CheckConstraint(
            "floor_load_ton_sqm IS NULL OR floor_load_ton_sqm > 0",
            name="floor_load_positive",
        ),
        CheckConstraint(
            "dock_count IS NULL OR dock_count >= 0",
            name="dock_count_non_negative",
        ),
        CheckConstraint(
            "power_load_kva IS NULL OR power_load_kva >= 0",
            name="power_load_non_negative",
        ),
        CheckConstraint(
            "road_access_width_m IS NULL OR road_access_width_m > 0",
            name="road_width_positive",
        ),
        CheckConstraint(
            "highway_proximity_km IS NULL OR highway_proximity_km >= 0",
            name="highway_prox_non_negative",
        ),
    )

    property_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("properties.id", ondelete="CASCADE"),
        primary_key=True,
    )
    commercial_category: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    built_up_area_sqm: Mapped[Decimal | None] = mapped_column(Numeric(16, 4), nullable=True)
    clear_height_m: Mapped[Decimal | None] = mapped_column(Numeric(6, 2), nullable=True)
    floor_load_ton_sqm: Mapped[Decimal | None] = mapped_column(Numeric(8, 2), nullable=True)
    dock_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    power_load_kva: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    zoning_clu_status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="pending_clu",
        server_default=text("'pending_clu'"),
    )
    road_access_width_m: Mapped[Decimal | None] = mapped_column(Numeric(6, 2), nullable=True)
    highway_proximity_km: Mapped[Decimal | None] = mapped_column(Numeric(6, 2), nullable=True)
    compliance_notes: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
