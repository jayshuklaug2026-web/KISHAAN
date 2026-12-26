"""Create marketplace properties, agricultural/commercial extensions, enquiries, and notifications.

Revision ID: 20261226_0007
Revises: 20261216_0006
Create Date: 2026-12-26 10:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from geoalchemy2 import Geography
from sqlalchemy.dialects import postgresql

from alembic import op
from app.modules.properties.domain.geo import (
    INDIA_MAX_LAT,
    INDIA_MAX_LON,
    INDIA_MIN_LAT,
    INDIA_MIN_LON,
    INDIA_WGS84_SRID,
)

revision: str = "20261226_0007"
down_revision: str | Sequence[str] | None = "20261216_0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_LOCATION_CHECK = (
    "location_point IS NULL OR ("
    f"ST_Y(location_point::geometry) BETWEEN {INDIA_MIN_LAT} AND {INDIA_MAX_LAT} "
    f"AND ST_X(location_point::geometry) BETWEEN {INDIA_MIN_LON} AND {INDIA_MAX_LON}"
    ")"
)


def upgrade() -> None:
    # 1. properties shared supertype
    op.create_table(
        "properties",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_user_id", sa.Uuid(), nullable=False),
        sa.Column("marketplace_type", sa.String(length=24), nullable=False),
        sa.Column(
            "listing_purpose",
            sa.String(length=16),
            server_default=sa.text("'lease'"),
            nullable=False,
        ),
        sa.Column("title", sa.String(length=180), nullable=False),
        sa.Column("description", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column(
            "status",
            sa.String(length=24),
            server_default=sa.text("'draft'"),
            nullable=False,
        ),
        sa.Column(
            "moderation_status",
            sa.String(length=24),
            server_default=sa.text("'approved'"),
            nullable=False,
        ),
        sa.Column("moderation_notes", sa.String(length=500), nullable=True),
        sa.Column("moderated_by_user_id", sa.Uuid(), nullable=True),
        sa.Column("moderated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "verification_tier",
            sa.String(length=32),
            server_default=sa.text("'self_declared'"),
            nullable=False,
        ),
        sa.Column("state_code", sa.String(length=10), nullable=False),
        sa.Column("district_code", sa.String(length=32), nullable=True),
        sa.Column("subdistrict_code", sa.String(length=32), nullable=True),
        sa.Column("village_code", sa.String(length=32), nullable=True),
        sa.Column(
            "locality_text",
            sa.String(length=200),
            server_default=sa.text("''"),
            nullable=False,
        ),
        sa.Column("pincode", sa.String(length=6), nullable=True),
        sa.Column("latitude", sa.Numeric(precision=9, scale=6), nullable=True),
        sa.Column("longitude", sa.Numeric(precision=9, scale=6), nullable=True),
        sa.Column(
            "location_point",
            Geography(geometry_type="POINT", srid=INDIA_WGS84_SRID, spatial_index=False),
            nullable=True,
        ),
        sa.Column("entered_area_value", sa.Numeric(precision=16, scale=4), nullable=False),
        sa.Column("entered_area_unit", sa.String(length=40), nullable=False),
        sa.Column("canonical_area_sqm", sa.Numeric(precision=20, scale=4), nullable=False),
        sa.Column("expected_rent_inr", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column(
            "rent_period",
            sa.String(length=24),
            server_default=sa.text("'annual'"),
            nullable=False,
        ),
        sa.Column(
            "lease_duration_min_months",
            sa.Integer(),
            server_default=sa.text("12"),
            nullable=False,
        ),
        sa.Column(
            "lease_duration_max_months",
            sa.Integer(),
            server_default=sa.text("60"),
            nullable=False,
        ),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.ForeignKeyConstraint(
            ["owner_user_id"],
            ["users.id"],
            name="fk_properties_owner_user_id_users",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["moderated_by_user_id"],
            ["users.id"],
            name="fk_properties_moderated_by_user_id_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["state_code"],
            ["geo_states.state_code"],
            name="fk_properties_state_code_geo_states",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["district_code", "state_code"],
            ["geo_districts.district_code", "geo_districts.state_code"],
            name="fk_properties_district_state",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["subdistrict_code", "district_code", "state_code"],
            [
                "geo_subdistricts.subdistrict_code",
                "geo_subdistricts.district_code",
                "geo_subdistricts.state_code",
            ],
            name="fk_properties_subdistrict_dist_state",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["village_code"],
            ["geo_villages.village_code"],
            name="fk_properties_village_code_geo_villages",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "marketplace_type IN ('agricultural', 'commercial')",
            name="ck_properties_valid_marketplace_type",
        ),
        sa.CheckConstraint("listing_purpose IN ('lease')", name="ck_properties_valid_listing_purpose"),
        sa.CheckConstraint(
            "status IN ('draft', 'published', 'paused', 'archived')",
            name="ck_properties_valid_status",
        ),
        sa.CheckConstraint(
            "moderation_status IN ('pending_review', 'approved', 'flagged', 'rejected')",
            name="ck_properties_valid_moderation_status",
        ),
        sa.CheckConstraint(
            "verification_tier IN ('self_declared', 'document_submitted', 'verified')",
            name="ck_properties_valid_verification_tier",
        ),
        sa.CheckConstraint(
            "rent_period IN ('monthly', 'seasonal', 'annual')",
            name="ck_properties_valid_rent_period",
        ),
        sa.CheckConstraint(
            "district_code IS NULL OR state_code IS NOT NULL",
            name="ck_properties_district_requires_state",
        ),
        sa.CheckConstraint(
            "subdistrict_code IS NULL OR district_code IS NOT NULL",
            name="ck_properties_subdistrict_requires_district",
        ),
        sa.CheckConstraint(
            "pincode IS NULL OR pincode ~ '^[1-9][0-9]{5}$'",
            name="ck_properties_valid_india_pincode",
        ),
        sa.CheckConstraint(
            f"latitude IS NULL OR (latitude >= {INDIA_MIN_LAT} AND latitude <= {INDIA_MAX_LAT})",
            name="ck_properties_latitude_india_bbox",
        ),
        sa.CheckConstraint(
            f"longitude IS NULL OR (longitude >= {INDIA_MIN_LON} AND longitude <= {INDIA_MAX_LON})",
            name="ck_properties_longitude_india_bbox",
        ),
        sa.CheckConstraint(_LOCATION_CHECK, name="ck_properties_location_point_india_bbox"),
        sa.CheckConstraint("entered_area_value > 0", name="ck_properties_entered_area_positive"),
        sa.CheckConstraint("canonical_area_sqm > 0", name="ck_properties_canonical_area_positive"),
        sa.CheckConstraint("expected_rent_inr >= 0", name="ck_properties_expected_rent_non_negative"),
        sa.CheckConstraint("lease_duration_min_months >= 1", name="ck_properties_lease_min_positive"),
        sa.CheckConstraint(
            "lease_duration_max_months >= lease_duration_min_months",
            name="ck_properties_lease_max_gte_min",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_properties"),
    )
    op.create_index("ix_properties_owner_user_id", "properties", ["owner_user_id"])
    op.create_index("ix_properties_marketplace_type", "properties", ["marketplace_type"])
    op.create_index("ix_properties_status", "properties", ["status"])
    op.create_index("ix_properties_moderation_status", "properties", ["moderation_status"])
    op.create_index("ix_properties_state_code", "properties", ["state_code"])
    op.create_index("ix_properties_district_code", "properties", ["district_code"])
    op.create_index("ix_properties_subdistrict_code", "properties", ["subdistrict_code"])
    op.create_index(
        "ix_properties_discovery",
        "properties",
        ["marketplace_type", "status", "moderation_status", "state_code"],
    )
    op.create_index(
        "ix_properties_location_gist",
        "properties",
        ["location_point"],
        unique=False,
        postgresql_using="gist",
    )

    # 2. agricultural_properties 1:1 extension
    op.create_table(
        "agricultural_properties",
        sa.Column("property_id", sa.Uuid(), nullable=False),
        sa.Column(
            "water_availability",
            sa.String(length=24),
            server_default=sa.text("'seasonal'"),
            nullable=False,
        ),
        sa.Column(
            "irrigation_sources_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("water_notes", sa.String(length=500), nullable=True),
        sa.Column("soil_type", sa.String(length=80), nullable=True),
        sa.Column(
            "soil_verified",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column("soil_ph", sa.Numeric(precision=4, scale=2), nullable=True),
        sa.Column("soil_notes", sa.String(length=500), nullable=True),
        sa.Column(
            "suitable_crops_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("soil_health_card_asset_id", sa.Uuid(), nullable=True),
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
        sa.ForeignKeyConstraint(
            ["property_id"],
            ["properties.id"],
            name="fk_agricultural_properties_property_id_properties",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["soil_health_card_asset_id"],
            ["storage_objects.id"],
            name="fk_agricultural_properties_soil_card_asset_id",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint(
            "water_availability IN ('abundant', 'seasonal', 'limited', 'rainfed')",
            name="ck_agricultural_properties_valid_water_availability",
        ),
        sa.CheckConstraint(
            "soil_ph IS NULL OR (soil_ph >= 0 AND soil_ph <= 14)",
            name="ck_agricultural_properties_valid_soil_ph",
        ),
        sa.PrimaryKeyConstraint("property_id", name="pk_agricultural_properties"),
    )

    # 3. commercial_properties 1:1 extension
    op.create_table(
        "commercial_properties",
        sa.Column("property_id", sa.Uuid(), nullable=False),
        sa.Column("commercial_category", sa.String(length=32), nullable=False),
        sa.Column("built_up_area_sqm", sa.Numeric(precision=16, scale=4), nullable=True),
        sa.Column("clear_height_m", sa.Numeric(precision=6, scale=2), nullable=True),
        sa.Column("floor_load_ton_sqm", sa.Numeric(precision=8, scale=2), nullable=True),
        sa.Column("dock_count", sa.Integer(), nullable=True),
        sa.Column("power_load_kva", sa.Numeric(precision=10, scale=2), nullable=True),
        sa.Column(
            "zoning_clu_status",
            sa.String(length=32),
            server_default=sa.text("'pending_clu'"),
            nullable=False,
        ),
        sa.Column("road_access_width_m", sa.Numeric(precision=6, scale=2), nullable=True),
        sa.Column("highway_proximity_km", sa.Numeric(precision=6, scale=2), nullable=True),
        sa.Column("compliance_notes", sa.String(length=500), nullable=True),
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
        sa.ForeignKeyConstraint(
            ["property_id"],
            ["properties.id"],
            name="fk_commercial_properties_property_id_properties",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "commercial_category IN ("
            "'warehouse', 'dark_store', 'retail_outlet', 'industrial_plot', "
            "'factory_premises', 'logistics_facility', 'cold_storage')",
            name="ck_commercial_properties_valid_commercial_category",
        ),
        sa.CheckConstraint(
            "zoning_clu_status IN ("
            "'industrial', 'commercial', 'logistics', 'mixed_use', 'pending_clu')",
            name="ck_commercial_properties_valid_zoning_clu_status",
        ),
        sa.CheckConstraint(
            "built_up_area_sqm IS NULL OR built_up_area_sqm > 0",
            name="ck_commercial_properties_built_up_area_positive",
        ),
        sa.CheckConstraint(
            "clear_height_m IS NULL OR clear_height_m > 0",
            name="ck_commercial_properties_clear_height_positive",
        ),
        sa.CheckConstraint(
            "floor_load_ton_sqm IS NULL OR floor_load_ton_sqm > 0",
            name="ck_commercial_properties_floor_load_positive",
        ),
        sa.CheckConstraint(
            "dock_count IS NULL OR dock_count >= 0",
            name="ck_commercial_properties_dock_count_non_negative",
        ),
        sa.CheckConstraint(
            "power_load_kva IS NULL OR power_load_kva >= 0",
            name="ck_commercial_properties_power_load_non_negative",
        ),
        sa.CheckConstraint(
            "road_access_width_m IS NULL OR road_access_width_m > 0",
            name="ck_commercial_properties_road_width_positive",
        ),
        sa.CheckConstraint(
            "highway_proximity_km IS NULL OR highway_proximity_km >= 0",
            name="ck_commercial_properties_highway_prox_non_negative",
        ),
        sa.PrimaryKeyConstraint("property_id", name="pk_commercial_properties"),
    )
    op.create_index(
        "ix_commercial_properties_commercial_category",
        "commercial_properties",
        ["commercial_category"],
    )

    # 4. property_media
    op.create_table(
        "property_media",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("property_id", sa.Uuid(), nullable=False),
        sa.Column("asset_id", sa.Uuid(), nullable=False),
        sa.Column(
            "media_role",
            sa.String(length=32),
            server_default=sa.text("'photo'"),
            nullable=False,
        ),
        sa.Column("sort_order", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["property_id"],
            ["properties.id"],
            name="fk_property_media_property_id_properties",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["asset_id"],
            ["storage_objects.id"],
            name="fk_property_media_asset_id_storage_objects",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "media_role IN ('photo', 'soil_card', 'land_document', 'commercial_doc')",
            name="ck_property_media_valid_media_role",
        ),
        sa.CheckConstraint("sort_order >= 0", name="ck_property_media_sort_order_non_negative"),
        sa.PrimaryKeyConstraint("id", name="pk_property_media"),
        sa.UniqueConstraint("property_id", "asset_id", name="uq_property_media_property_asset"),
    )
    op.create_index("ix_property_media_property_id", "property_media", ["property_id"])
    op.create_index("ix_property_media_asset_id", "property_media", ["asset_id"])

    # 5. saved_properties
    op.create_table(
        "saved_properties",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("property_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_saved_properties_user_id_users",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["property_id"],
            ["properties.id"],
            name="fk_saved_properties_property_id_properties",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_saved_properties"),
        sa.UniqueConstraint("user_id", "property_id", name="uq_saved_properties_user_property"),
    )
    op.create_index("ix_saved_properties_user_id", "saved_properties", ["user_id"])
    op.create_index("ix_saved_properties_property_id", "saved_properties", ["property_id"])

    # 6. property_enquiries
    op.create_table(
        "property_enquiries",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("property_id", sa.Uuid(), nullable=False),
        sa.Column("marketplace_type", sa.String(length=24), nullable=False),
        sa.Column("requester_user_id", sa.Uuid(), nullable=False),
        sa.Column("owner_user_id", sa.Uuid(), nullable=False),
        sa.Column(
            "status",
            sa.String(length=24),
            server_default=sa.text("'submitted'"),
            nullable=False,
        ),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("proposed_rent_inr", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("proposed_duration_months", sa.Integer(), nullable=True),
        sa.Column("owner_response", sa.Text(), nullable=True),
        sa.Column("responded_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.ForeignKeyConstraint(
            ["property_id"],
            ["properties.id"],
            name="fk_property_enquiries_property_id_properties",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["requester_user_id"],
            ["users.id"],
            name="fk_property_enquiries_requester_user_id_users",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["owner_user_id"],
            ["users.id"],
            name="fk_property_enquiries_owner_user_id_users",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "marketplace_type IN ('agricultural', 'commercial')",
            name="ck_property_enquiries_valid_marketplace_type",
        ),
        sa.CheckConstraint(
            "status IN ('submitted', 'viewed', 'responded', 'shortlisted', 'declined', 'withdrawn')",
            name="ck_property_enquiries_valid_status",
        ),
        sa.CheckConstraint(
            "proposed_rent_inr IS NULL OR proposed_rent_inr >= 0",
            name="ck_property_enquiries_proposed_rent_non_negative",
        ),
        sa.CheckConstraint(
            "proposed_duration_months IS NULL OR proposed_duration_months >= 1",
            name="ck_property_enquiries_proposed_duration_positive",
        ),
        sa.CheckConstraint(
            "requester_user_id <> owner_user_id",
            name="ck_property_enquiries_no_self_enquiry",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_property_enquiries"),
    )
    op.create_index("ix_property_enquiries_property_id", "property_enquiries", ["property_id"])
    op.create_index(
        "ix_property_enquiries_marketplace_type", "property_enquiries", ["marketplace_type"]
    )
    op.create_index(
        "ix_property_enquiries_requester_user_id", "property_enquiries", ["requester_user_id"]
    )
    op.create_index("ix_property_enquiries_owner_user_id", "property_enquiries", ["owner_user_id"])
    op.create_index("ix_property_enquiries_status", "property_enquiries", ["status"])

    # 7. notifications
    op.create_table(
        "notifications",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("notification_type", sa.String(length=48), nullable=False),
        sa.Column("title", sa.String(length=160), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("entity_type", sa.String(length=64), nullable=True),
        sa.Column("entity_id", sa.String(length=64), nullable=True),
        sa.Column(
            "is_read",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_notifications_user_id_users",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "notification_type IN ("
            "'enquiry_received', 'enquiry_updated', 'listing_moderated', "
            "'verification_updated', 'system')",
            name="ck_notifications_valid_notification_type",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_notifications"),
    )
    op.create_index("ix_notifications_user_id", "notifications", ["user_id"])
    op.create_index("ix_notifications_is_read", "notifications", ["is_read"])
    op.create_index(
        "ix_notifications_user_unread_created",
        "notifications",
        ["user_id", "is_read", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_notifications_user_unread_created", table_name="notifications")
    op.drop_index("ix_notifications_is_read", table_name="notifications")
    op.drop_index("ix_notifications_user_id", table_name="notifications")
    op.drop_table("notifications")

    op.drop_index("ix_property_enquiries_status", table_name="property_enquiries")
    op.drop_index("ix_property_enquiries_owner_user_id", table_name="property_enquiries")
    op.drop_index("ix_property_enquiries_requester_user_id", table_name="property_enquiries")
    op.drop_index("ix_property_enquiries_marketplace_type", table_name="property_enquiries")
    op.drop_index("ix_property_enquiries_property_id", table_name="property_enquiries")
    op.drop_table("property_enquiries")

    op.drop_index("ix_saved_properties_property_id", table_name="saved_properties")
    op.drop_index("ix_saved_properties_user_id", table_name="saved_properties")
    op.drop_table("saved_properties")

    op.drop_index("ix_property_media_asset_id", table_name="property_media")
    op.drop_index("ix_property_media_property_id", table_name="property_media")
    op.drop_table("property_media")

    op.drop_index(
        "ix_commercial_properties_commercial_category",
        table_name="commercial_properties",
    )
    op.drop_table("commercial_properties")

    op.drop_table("agricultural_properties")

    op.drop_index("ix_properties_location_gist", table_name="properties")
    op.drop_index("ix_properties_discovery", table_name="properties")
    op.drop_index("ix_properties_subdistrict_code", table_name="properties")
    op.drop_index("ix_properties_district_code", table_name="properties")
    op.drop_index("ix_properties_state_code", table_name="properties")
    op.drop_index("ix_properties_moderation_status", table_name="properties")
    op.drop_index("ix_properties_status", table_name="properties")
    op.drop_index("ix_properties_marketplace_type", table_name="properties")
    op.drop_index("ix_properties_owner_user_id", table_name="properties")
    op.drop_table("properties")
