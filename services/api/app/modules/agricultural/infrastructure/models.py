"""SQLAlchemy 2.0 ORM models for provenance-strict Pan-India Agricultural Reference data."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from geoalchemy2 import Geography, WKBElement
from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.modules.properties.domain.geo import (
    INDIA_MAX_LAT,
    INDIA_MAX_LON,
    INDIA_MIN_LAT,
    INDIA_MIN_LON,
    INDIA_WGS84_SRID,
)

_JSONB_VARIANT = JSON().with_variant(JSONB(), "postgresql")


def _india_mandi_location_check_sql() -> str:
    return (
        "location IS NULL OR ("
        f"ST_Y(location::geometry) BETWEEN {INDIA_MIN_LAT} AND {INDIA_MAX_LAT} "
        f"AND ST_X(location::geometry) BETWEEN {INDIA_MIN_LON} AND {INDIA_MAX_LON}"
        ")"
    )


class AgriculturalCrop(Base):
    """Canonical ICAR-aligned crop taxonomy."""

    __tablename__ = "agricultural_crops"
    __table_args__ = (
        CheckConstraint(
            "crop_category IN ('cereal', 'pulse', 'oilseed', 'horticulture', "
            "'cash_crop', 'spice', 'fodder', 'other')",
            name="valid_crop_category",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    crop_code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    common_name_en: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    localized_names_json: Mapped[dict[str, str]] = mapped_column(
        _JSONB_VARIANT, nullable=False, default=dict
    )
    crop_category: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    primary_seasons: Mapped[list[str]] = mapped_column(
        _JSONB_VARIANT, nullable=False, default=list
    )
    data_source: Mapped[str] = mapped_column(String(160), nullable=False)
    source_reference: Mapped[str] = mapped_column(String(255), nullable=False)
    is_verified: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


    requirements: Mapped[list[CropRequirement]] = relationship(
        back_populates="crop", cascade="all, delete-orphan"
    )


class CropRequirement(Base):
    """Agronomic growth tolerances per crop."""

    __tablename__ = "crop_requirements"
    __table_args__ = (
        CheckConstraint("ph_min IS NULL OR (ph_min >= 0 AND ph_min <= 14)", name="ph_min_bounds"),
        CheckConstraint("ph_max IS NULL OR (ph_max >= 0 AND ph_max <= 14)", name="ph_max_bounds"),
        CheckConstraint(
            "ph_min IS NULL OR ph_max IS NULL OR ph_min <= ph_max",
            name="ph_order",
        ),
        CheckConstraint(
            "temp_min_c IS NULL OR temp_max_c IS NULL OR temp_min_c <= temp_max_c",
            name="temp_order",
        ),
        CheckConstraint(
            "rainfall_min_mm IS NULL OR rainfall_min_mm >= 0",
            name="rainfall_min_nonneg",
        ),
        CheckConstraint(
            "rainfall_max_mm IS NULL OR rainfall_max_mm >= 0",
            name="rainfall_max_nonneg",
        ),
        CheckConstraint(
            "rainfall_min_mm IS NULL OR rainfall_max_mm IS NULL "
            "OR rainfall_min_mm <= rainfall_max_mm",
            name="rainfall_order",
        ),
        CheckConstraint(
            "water_intensity IN ('low', 'medium', 'high')",
            name="valid_water_intensity",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    crop_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("agricultural_crops.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    ph_min: Mapped[Decimal | None] = mapped_column(Numeric(4, 2), nullable=True)
    ph_max: Mapped[Decimal | None] = mapped_column(Numeric(4, 2), nullable=True)
    temp_min_c: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    temp_max_c: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    rainfall_min_mm: Mapped[Decimal | None] = mapped_column(Numeric(8, 2), nullable=True)
    rainfall_max_mm: Mapped[Decimal | None] = mapped_column(Numeric(8, 2), nullable=True)
    preferred_soil_textures: Mapped[list[str]] = mapped_column(
        _JSONB_VARIANT, nullable=False, default=list
    )
    water_intensity: Mapped[str] = mapped_column(String(16), nullable=False)
    source_reference: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


    crop: Mapped[AgriculturalCrop] = relationship(back_populates="requirements")


class StateCropCalendar(Base):
    """State/district sowing & harvesting windows allowing cross-year Rabi months."""

    __tablename__ = "state_crop_calendars"
    __table_args__ = (
        ForeignKeyConstraint(
            ["district_code", "state_code"],
            ["geo_districts.district_code", "geo_districts.state_code"],
            ondelete="RESTRICT",
            name="fk_state_crop_calendars_district_state",
        ),
        CheckConstraint(
            "season IN ('kharif', 'rabi', 'zaid', 'perennial')",
            name="valid_season",
        ),
        CheckConstraint(
            "sowing_start_month BETWEEN 1 AND 12 AND sowing_end_month BETWEEN 1 AND 12",
            name="sowing_months_valid",
        ),
        CheckConstraint(
            "harvest_start_month BETWEEN 1 AND 12 AND harvest_end_month BETWEEN 1 AND 12",
            name="harvest_months_valid",
        ),
        Index(
            "uq_state_crop_calendars_scope",
            text("crop_id"),
            text("state_code"),
            text("COALESCE(district_code, 'ALL')"),
            text("season"),
            unique=True,
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    crop_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("agricultural_crops.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    state_code: Mapped[str] = mapped_column(
        String(10),
        ForeignKey("geo_states.state_code", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    district_code: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    season: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    sowing_start_month: Mapped[int] = mapped_column(Integer, nullable=False)
    sowing_end_month: Mapped[int] = mapped_column(Integer, nullable=False)
    harvest_start_month: Mapped[int] = mapped_column(Integer, nullable=False)
    harvest_end_month: Mapped[int] = mapped_column(Integer, nullable=False)
    soil_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_reference: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    crop: Mapped[AgriculturalCrop] = relationship()


class MandiMarket(Base):
    """Regulated APMC / eNAM agricultural market registry."""

    __tablename__ = "mandi_markets"
    __table_args__ = (
        ForeignKeyConstraint(
            ["district_code", "state_code"],
            ["geo_districts.district_code", "geo_districts.state_code"],
            ondelete="RESTRICT",
            name="fk_mandi_markets_district_state",
        ),
        CheckConstraint(_india_mandi_location_check_sql(), name="location_india_bbox"),
        Index("ix_mandi_markets_location_gist", "location", postgresql_using="gist"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    state_code: Mapped[str] = mapped_column(
        String(10),
        ForeignKey("geo_states.state_code", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    district_code: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    apmc_code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    market_name: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    location: Mapped[WKBElement | Any | None] = mapped_column(
        Geography(geometry_type="POINT", srid=INDIA_WGS84_SRID, spatial_index=False),
        nullable=True,
    )
    data_source: Mapped[str] = mapped_column(String(160), nullable=False)
    source_reference: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )



class MandiPriceSnapshot(Base):
    """Official APMC / eNAM mandi commodity arrival & modal price snapshot."""

    __tablename__ = "mandi_price_snapshots"
    __table_args__ = (
        CheckConstraint(
            "min_price_inr_quintal >= 0 AND modal_price_inr_quintal >= 0 "
            "AND max_price_inr_quintal >= 0",
            name="prices_non_negative",
        ),
        CheckConstraint(
            "min_price_inr_quintal <= modal_price_inr_quintal "
            "AND modal_price_inr_quintal <= max_price_inr_quintal",
            name="price_band_order",
        ),
        Index(
            "uq_mandi_price_snapshots_key",
            text("mandi_id"),
            text("commodity_raw_name"),
            text("COALESCE(variety, 'STANDARD')"),
            text("arrival_date"),
            unique=True,
        ),
        Index("ix_mandi_price_snapshots_mandi_arrival", "mandi_id", "arrival_date"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    mandi_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("mandi_markets.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    crop_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("agricultural_crops.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    commodity_raw_name: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    variety: Mapped[str | None] = mapped_column(String(160), nullable=True)
    arrival_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    min_price_inr_quintal: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    modal_price_inr_quintal: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    max_price_inr_quintal: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    data_source: Mapped[str] = mapped_column(String(160), nullable=False)
    source_reference: Mapped[str] = mapped_column(String(255), nullable=False)
    ingested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    mandi: Mapped[MandiMarket] = relationship()


class WeatherObservationForecast(Base):
    """District/subdistrict weather record anchored strictly to 3-col geo_subdistricts FK."""

    __tablename__ = "weather_observations_forecasts"
    __table_args__ = (
        ForeignKeyConstraint(
            ["district_code", "state_code"],
            ["geo_districts.district_code", "geo_districts.state_code"],
            ondelete="RESTRICT",
            name="fk_weather_obs_district_state",
        ),
        ForeignKeyConstraint(
            ["subdistrict_code", "district_code", "state_code"],
            [
                "geo_subdistricts.subdistrict_code",
                "geo_subdistricts.district_code",
                "geo_subdistricts.state_code",
            ],
            ondelete="RESTRICT",
            name="fk_weather_obs_subdistrict_district_state",
        ),
        CheckConstraint(
            "rainfall_mm IS NULL OR rainfall_mm >= 0",
            name="rainfall_non_negative",
        ),
        CheckConstraint(
            "humidity_pct IS NULL OR (humidity_pct >= 0 AND humidity_pct <= 100)",
            name="humidity_percent_bounds",
        ),
        CheckConstraint(
            "wind_kmph IS NULL OR wind_kmph >= 0",
            name="wind_non_negative",
        ),
        CheckConstraint(
            "temp_min_c IS NULL OR temp_max_c IS NULL OR temp_min_c <= temp_max_c",
            name="weather_temp_order",
        ),
        Index(
            "uq_weather_obs_scope",
            text("district_code"),
            text("COALESCE(subdistrict_code, 'ALL')"),
            text("forecast_date"),
            text("provider"),
            unique=True,
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    state_code: Mapped[str] = mapped_column(
        String(10),
        ForeignKey("geo_states.state_code", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    district_code: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    subdistrict_code: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    forecast_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    provider: Mapped[str] = mapped_column(String(120), nullable=False)
    temp_min_c: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    temp_max_c: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    rainfall_mm: Mapped[Decimal | None] = mapped_column(Numeric(8, 2), nullable=True)
    humidity_pct: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    wind_kmph: Mapped[Decimal | None] = mapped_column(Numeric(6, 2), nullable=True)
    advisory_flags_json: Mapped[dict[str, Any]] = mapped_column(
        _JSONB_VARIANT, nullable=False, default=dict
    )
    source_reference: Mapped[str] = mapped_column(String(255), nullable=False)
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    valid_until: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class AgriScheme(Base):
    """Official Central & 28+8 State agricultural subsidy/insurance/credit scheme registry."""

    __tablename__ = "agri_schemes"
    __table_args__ = (
        CheckConstraint(
            "scope IN ('central_all_india', 'state_specific')",
            name="valid_scope",
        ),
        CheckConstraint(
            "scope = 'central_all_india' OR state_code IS NOT NULL",
            name="state_required_when_state_specific",
        ),
        CheckConstraint(
            "benefit_category IN ('subsidy', 'insurance', 'credit', 'irrigation', "
            "'soil_health', 'equipment', 'market_linkage')",
            name="valid_benefit_category",
        ),
        CheckConstraint(
            "official_portal_url LIKE 'https://%'",
            name="https_portal_required",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    scheme_code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    scope: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    state_code: Mapped[str | None] = mapped_column(
        String(10),
        ForeignKey("geo_states.state_code", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    title_en: Mapped[str] = mapped_column(String(255), nullable=False)
    localized_titles_json: Mapped[dict[str, str]] = mapped_column(
        _JSONB_VARIANT, nullable=False, default=dict
    )
    summary_en: Mapped[str] = mapped_column(Text, nullable=False)
    localized_summaries_json: Mapped[dict[str, str]] = mapped_column(
        _JSONB_VARIANT, nullable=False, default=dict
    )
    benefit_category: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    eligibility_criteria_json: Mapped[dict[str, Any]] = mapped_column(
        _JSONB_VARIANT, nullable=False, default=dict
    )
    official_portal_url: Mapped[str] = mapped_column(String(512), nullable=False)
    last_verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class AgriculturalProperty(Base):
    """Agricultural marketplace extension of a shared Property record (1:1)."""

    __tablename__ = "agricultural_properties"
    __table_args__ = (
        CheckConstraint(
            "water_availability IN ('abundant', 'seasonal', 'limited', 'rainfed')",
            name="valid_water_availability",
        ),
        CheckConstraint(
            "soil_ph IS NULL OR (soil_ph >= 0 AND soil_ph <= 14)",
            name="valid_soil_ph",
        ),
    )

    property_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("properties.id", ondelete="CASCADE"),
        primary_key=True,
    )
    water_availability: Mapped[str] = mapped_column(
        String(24), nullable=False, default="seasonal", server_default=text("'seasonal'")
    )
    irrigation_sources_json: Mapped[list[str]] = mapped_column(
        _JSONB_VARIANT, nullable=False, default=list
    )
    water_notes: Mapped[str | None] = mapped_column(String(500), nullable=True)
    soil_type: Mapped[str | None] = mapped_column(String(80), nullable=True)
    soil_verified: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    soil_ph: Mapped[Decimal | None] = mapped_column(Numeric(4, 2), nullable=True)
    soil_notes: Mapped[str | None] = mapped_column(String(500), nullable=True)
    suitable_crops_json: Mapped[list[str]] = mapped_column(
        _JSONB_VARIANT, nullable=False, default=list
    )
    soil_health_card_asset_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("storage_objects.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
