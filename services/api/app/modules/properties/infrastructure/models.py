"""SQLAlchemy 2.0 ORM models for Pan-India LGD geography and regional land units."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from geoalchemy2 import Geography, WKBElement
from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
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


def _india_centroid_check_sql() -> str:
    return (
        "centroid IS NULL OR ("
        f"ST_Y(centroid::geometry) BETWEEN {INDIA_MIN_LAT} AND {INDIA_MAX_LAT} "
        f"AND ST_X(centroid::geometry) BETWEEN {INDIA_MIN_LON} AND {INDIA_MAX_LON}"
        ")"
    )


class GeoState(Base):
    """Canonical registry of all 28 Indian States and 8 Union Territories (36 total)."""

    __tablename__ = "geo_states"
    __table_args__ = (
        CheckConstraint("lgd_code > 0", name="lgd_code_positive"),
        CheckConstraint(
            "entity_type IN ('state', 'union_territory')",
            name="valid_entity_type",
        ),
        CheckConstraint(_india_centroid_check_sql(), name="centroid_india_bbox"),
        Index("ix_geo_states_centroid_gist", "centroid", postgresql_using="gist"),
    )

    state_code: Mapped[str] = mapped_column(String(10), primary_key=True)
    lgd_code: Mapped[int] = mapped_column(Integer, unique=True, nullable=False)
    entity_type: Mapped[str] = mapped_column(String(24), nullable=False)
    name_en: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    localized_names_json: Mapped[dict[str, str]] = mapped_column(
        _JSONB_VARIANT, nullable=False, server_default=text("'{}'::jsonb")
    )
    centroid: Mapped[WKBElement | Any | None] = mapped_column(
        Geography(geometry_type="POINT", srid=INDIA_WGS84_SRID, spatial_index=False),
        nullable=True,
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    source_reference: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


    districts: Mapped[list[GeoDistrict]] = relationship(back_populates="state")


class GeoDistrict(Base):
    """Official LGD District linked deterministically to a State/UT."""

    __tablename__ = "geo_districts"
    __table_args__ = (
        UniqueConstraint("district_code", "state_code", name="uq_geo_districts_district_state"),
        CheckConstraint("lgd_code > 0", name="lgd_code_positive"),
        CheckConstraint(_india_centroid_check_sql(), name="centroid_india_bbox"),
        Index("ix_geo_districts_state_name", "state_code", "name_en"),
        Index("ix_geo_districts_centroid_gist", "centroid", postgresql_using="gist"),
    )

    district_code: Mapped[str] = mapped_column(String(32), primary_key=True)
    state_code: Mapped[str] = mapped_column(
        String(10),
        ForeignKey("geo_states.state_code", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    lgd_code: Mapped[int] = mapped_column(Integer, unique=True, nullable=False)
    name_en: Mapped[str] = mapped_column(String(160), nullable=False)
    localized_names_json: Mapped[dict[str, str]] = mapped_column(
        _JSONB_VARIANT, nullable=False, server_default=text("'{}'::jsonb")
    )
    agro_climatic_zone: Mapped[str | None] = mapped_column(String(120), nullable=True)
    centroid: Mapped[WKBElement | Any | None] = mapped_column(
        Geography(geometry_type="POINT", srid=INDIA_WGS84_SRID, spatial_index=False),
        nullable=True,
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    source_reference: Mapped[str] = mapped_column(String(255), nullable=False)
    data_checksum: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


    state: Mapped[GeoState] = relationship(back_populates="districts")
    subdistricts: Mapped[list[GeoSubdistrict]] = relationship(
        back_populates="district",
        overlaps="state",
    )


class GeoSubdistrict(Base):
    """Official LGD Sub-District (Tehsil / Taluka / Block / Mandal / Circle)."""

    __tablename__ = "geo_subdistricts"
    __table_args__ = (
        ForeignKeyConstraint(
            ["district_code", "state_code"],
            ["geo_districts.district_code", "geo_districts.state_code"],
            ondelete="RESTRICT",
            name="fk_geo_subdistricts_district_state",
        ),
        UniqueConstraint(
            "subdistrict_code",
            "district_code",
            "state_code",
            name="uq_geo_subdistricts_sub_dist_state",
        ),
        CheckConstraint("lgd_code > 0", name="lgd_code_positive"),
        CheckConstraint(
            "local_admin_term IN ("
            "'tehsil', 'taluka', 'block', 'mandal', 'subdivision', 'circle', 'rev_circle', 'other'"
            ")",
            name="valid_local_admin_term",
        ),
        CheckConstraint(_india_centroid_check_sql(), name="centroid_india_bbox"),
        Index("ix_geo_subdistricts_district_name", "district_code", "name_en"),
        Index("ix_geo_subdistricts_centroid_gist", "centroid", postgresql_using="gist"),
    )

    subdistrict_code: Mapped[str] = mapped_column(String(32), primary_key=True)
    district_code: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    state_code: Mapped[str] = mapped_column(
        String(10),
        ForeignKey("geo_states.state_code", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    lgd_code: Mapped[int] = mapped_column(Integer, unique=True, nullable=False)
    local_admin_term: Mapped[str] = mapped_column(
        String(32), nullable=False, default="tehsil", server_default=text("'tehsil'")
    )
    name_en: Mapped[str] = mapped_column(String(160), nullable=False)
    localized_names_json: Mapped[dict[str, str]] = mapped_column(
        _JSONB_VARIANT, nullable=False, server_default=text("'{}'::jsonb")
    )
    centroid: Mapped[WKBElement | Any | None] = mapped_column(
        Geography(geometry_type="POINT", srid=INDIA_WGS84_SRID, spatial_index=False),
        nullable=True,
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    source_reference: Mapped[str] = mapped_column(String(255), nullable=False)
    data_checksum: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


    district: Mapped[GeoDistrict] = relationship(
        back_populates="subdistricts",
        overlaps="state",
    )


class GeoVillage(Base):
    """Official LGD Village, Town, or Urban Locality with validated 6-digit pincode."""

    __tablename__ = "geo_villages"
    __table_args__ = (
        ForeignKeyConstraint(
            ["subdistrict_code", "district_code", "state_code"],
            [
                "geo_subdistricts.subdistrict_code",
                "geo_subdistricts.district_code",
                "geo_subdistricts.state_code",
            ],
            ondelete="RESTRICT",
            name="fk_geo_villages_sub_dist_state",
        ),
        CheckConstraint("lgd_code > 0", name="lgd_code_positive"),
        CheckConstraint(
            "locality_type IN ('village', 'town', 'ward', 'urban_locality')",
            name="valid_locality_type",
        ),
        CheckConstraint(
            "pincode IS NULL OR pincode ~ '^[1-9][0-9]{5}$'",
            name="valid_india_pincode",
        ),
        CheckConstraint(_india_centroid_check_sql(), name="centroid_india_bbox"),
        Index("ix_geo_villages_subdistrict_name", "subdistrict_code", "name_en"),
        Index("ix_geo_villages_pincode", "pincode"),
        Index("ix_geo_villages_centroid_gist", "centroid", postgresql_using="gist"),
    )

    village_code: Mapped[str] = mapped_column(String(32), primary_key=True)
    subdistrict_code: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    district_code: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    state_code: Mapped[str] = mapped_column(
        String(10),
        ForeignKey("geo_states.state_code", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    lgd_code: Mapped[int] = mapped_column(Integer, unique=True, nullable=False)
    locality_type: Mapped[str] = mapped_column(
        String(24), nullable=False, default="village", server_default=text("'village'")
    )
    pincode: Mapped[str | None] = mapped_column(String(6), nullable=True)
    name_en: Mapped[str] = mapped_column(String(180), nullable=False)
    localized_names_json: Mapped[dict[str, str]] = mapped_column(
        _JSONB_VARIANT, nullable=False, server_default=text("'{}'::jsonb")
    )
    centroid: Mapped[WKBElement | Any | None] = mapped_column(
        Geography(geometry_type="POINT", srid=INDIA_WGS84_SRID, spatial_index=False),
        nullable=True,
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    source_reference: Mapped[str] = mapped_column(String(255), nullable=False)
    data_checksum: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )



class LandMeasurement(Base):
    """State/district-parameterized Indian land measurement conversion factor registry."""

    __tablename__ = "land_measurements"
    __table_args__ = (
        ForeignKeyConstraint(
            ["district_code", "state_code"],
            ["geo_districts.district_code", "geo_districts.state_code"],
            ondelete="RESTRICT",
            name="fk_land_measurements_district_state",
        ),
        CheckConstraint(
            "district_code IS NULL OR state_code IS NOT NULL",
            name="district_requires_state",
        ),
        CheckConstraint("sq_meters_factor > 0", name="sq_meters_factor_positive"),
        Index(
            "uq_land_measurements_unit_scope",
            text("unit_code"),
            text("COALESCE(state_code, 'ALL')"),
            text("COALESCE(district_code, 'ALL')"),
            unique=True,
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    unit_code: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    display_name: Mapped[str] = mapped_column(String(100), nullable=False)
    state_code: Mapped[str | None] = mapped_column(
        String(10),
        ForeignKey("geo_states.state_code", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    district_code: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    sq_meters_factor: Mapped[Decimal] = mapped_column(Numeric(20, 9), nullable=False)
    source_reference: Mapped[str] = mapped_column(String(255), nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class Property(Base):
    """Shared property supertype across agricultural and commercial marketplaces."""

    __tablename__ = "properties"
    __table_args__ = (
        ForeignKeyConstraint(
            ["district_code", "state_code"],
            ["geo_districts.district_code", "geo_districts.state_code"],
            ondelete="RESTRICT",
            name="fk_properties_district_state",
        ),
        ForeignKeyConstraint(
            ["subdistrict_code", "district_code", "state_code"],
            [
                "geo_subdistricts.subdistrict_code",
                "geo_subdistricts.district_code",
                "geo_subdistricts.state_code",
            ],
            ondelete="RESTRICT",
            name="fk_properties_subdistrict_dist_state",
        ),
        CheckConstraint(
            "marketplace_type IN ('agricultural', 'commercial')",
            name="valid_marketplace_type",
        ),
        CheckConstraint(
            "listing_purpose IN ('lease')",
            name="valid_listing_purpose",
        ),
        CheckConstraint(
            "status IN ('draft', 'published', 'paused', 'archived')",
            name="valid_status",
        ),
        CheckConstraint(
            "moderation_status IN ('pending_review', 'approved', 'flagged', 'rejected')",
            name="valid_moderation_status",
        ),
        CheckConstraint(
            "verification_tier IN ('self_declared', 'document_submitted', 'verified')",
            name="valid_verification_tier",
        ),
        CheckConstraint(
            "rent_period IN ('monthly', 'seasonal', 'annual')",
            name="valid_rent_period",
        ),
        CheckConstraint(
            "district_code IS NULL OR state_code IS NOT NULL",
            name="district_requires_state",
        ),
        CheckConstraint(
            "subdistrict_code IS NULL OR district_code IS NOT NULL",
            name="subdistrict_requires_district",
        ),
        CheckConstraint("entered_area_value > 0", name="entered_area_positive"),
        CheckConstraint("canonical_area_sqm > 0", name="canonical_area_positive"),
        CheckConstraint("expected_rent_inr >= 0", name="expected_rent_non_negative"),
        CheckConstraint("lease_duration_min_months >= 1", name="lease_min_positive"),
        CheckConstraint(
            "lease_duration_max_months >= lease_duration_min_months",
            name="lease_max_gte_min",
        ),
        CheckConstraint(
            f"latitude IS NULL OR (latitude >= {INDIA_MIN_LAT} AND latitude <= {INDIA_MAX_LAT})",
            name="latitude_india_bbox",
        ),
        CheckConstraint(
            f"longitude IS NULL OR (longitude >= {INDIA_MIN_LON} AND longitude <= {INDIA_MAX_LON})",
            name="longitude_india_bbox",
        ),
        Index(
            "ix_properties_discovery",
            "marketplace_type",
            "status",
            "moderation_status",
            "state_code",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    owner_user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    marketplace_type: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    listing_purpose: Mapped[str] = mapped_column(
        String(16), nullable=False, default="lease", server_default=text("'lease'")
    )
    title: Mapped[str] = mapped_column(String(180), nullable=False)
    description: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=text("''")
    )
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="draft", server_default=text("'draft'"), index=True
    )
    moderation_status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="approved",
        server_default=text("'approved'"),
        index=True,
    )
    moderation_notes: Mapped[str | None] = mapped_column(String(500), nullable=True)
    moderated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    moderated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    verification_tier: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="self_declared",
        server_default=text("'self_declared'"),
    )
    state_code: Mapped[str] = mapped_column(
        String(10),
        ForeignKey("geo_states.state_code", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    district_code: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    subdistrict_code: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    village_code: Mapped[str | None] = mapped_column(
        String(32),
        ForeignKey("geo_villages.village_code", ondelete="RESTRICT"),
        nullable=True,
    )
    locality_text: Mapped[str] = mapped_column(
        String(200), nullable=False, default="", server_default=text("''")
    )
    pincode: Mapped[str | None] = mapped_column(String(6), nullable=True)
    latitude: Mapped[Decimal | None] = mapped_column(Numeric(9, 6), nullable=True)
    longitude: Mapped[Decimal | None] = mapped_column(Numeric(9, 6), nullable=True)
    location_point: Mapped[WKBElement | Any | None] = mapped_column(
        Geography(geometry_type="POINT", srid=INDIA_WGS84_SRID, spatial_index=False).with_variant(
            Text(), "sqlite"
        ),
        nullable=True,
    )
    entered_area_value: Mapped[Decimal] = mapped_column(Numeric(16, 4), nullable=False)
    entered_area_unit: Mapped[str] = mapped_column(String(40), nullable=False)
    canonical_area_sqm: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False)
    expected_rent_inr: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    rent_period: Mapped[str] = mapped_column(
        String(24), nullable=False, default="annual", server_default=text("'annual'")
    )
    lease_duration_min_months: Mapped[int] = mapped_column(
        Integer, nullable=False, default=12, server_default=text("12")
    )
    lease_duration_max_months: Mapped[int] = mapped_column(
        Integer, nullable=False, default=60, server_default=text("60")
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class PropertyMedia(Base):
    """Association between listings and private/public-approved storage_objects."""

    __tablename__ = "property_media"
    __table_args__ = (
        UniqueConstraint("property_id", "asset_id", name="uq_property_media_property_asset"),
        CheckConstraint(
            "media_role IN ('photo', 'soil_card', 'land_document', 'commercial_doc')",
            name="valid_media_role",
        ),
        CheckConstraint("sort_order >= 0", name="sort_order_non_negative"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    property_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("properties.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    asset_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("storage_objects.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    media_role: Mapped[str] = mapped_column(
        String(32), nullable=False, default="photo", server_default=text("'photo'")
    )
    sort_order: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class SavedProperty(Base):
    """User-bookmarked favourite agricultural or commercial listings."""

    __tablename__ = "saved_properties"
    __table_args__ = (
        UniqueConstraint("user_id", "property_id", name="uq_saved_properties_user_property"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    property_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("properties.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
