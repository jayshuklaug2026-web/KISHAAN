"""Create 7 provenance-strict Pan-India Agricultural Reference tables (zero synthetic data).

Revision ID: 20261214_0005
Revises: 20261214_0004
Create Date: 2026-12-15 09:55:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from geoalchemy2 import Geography
from sqlalchemy.dialects import postgresql

from app.modules.properties.domain.geo import (
    INDIA_MAX_LAT,
    INDIA_MAX_LON,
    INDIA_MIN_LAT,
    INDIA_MIN_LON,
    INDIA_WGS84_SRID,
)

revision: str = "20261214_0005"
down_revision: str | Sequence[str] | None = "20261214_0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_LOCATION_CHECK = (
    "location IS NULL OR ("
    f"ST_Y(location::geometry) BETWEEN {INDIA_MIN_LAT} AND {INDIA_MAX_LAT} "
    f"AND ST_X(location::geometry) BETWEEN {INDIA_MIN_LON} AND {INDIA_MAX_LON}"
    ")"
)


def upgrade() -> None:
    # 1. agricultural_crops
    op.create_table(
        "agricultural_crops",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("crop_code", sa.String(length=64), nullable=False),
        sa.Column("common_name_en", sa.String(length=160), nullable=False),
        sa.Column(
            "localized_names_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("crop_category", sa.String(length=32), nullable=False),
        sa.Column(
            "primary_seasons",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("data_source", sa.String(length=160), nullable=False),
        sa.Column("source_reference", sa.String(length=255), nullable=False),
        sa.Column("is_verified", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.CheckConstraint(
            "crop_category IN ('cereal', 'pulse', 'oilseed', 'horticulture', "
            "'cash_crop', 'spice', 'fodder', 'other')",
            name="ck_agricultural_crops_valid_crop_category",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_agricultural_crops"),
        sa.UniqueConstraint("crop_code", name="uq_agricultural_crops_crop_code"),
    )
    op.create_index("ix_agricultural_crops_crop_code", "agricultural_crops", ["crop_code"])
    op.create_index("ix_agricultural_crops_common_name_en", "agricultural_crops", ["common_name_en"])
    op.create_index("ix_agricultural_crops_crop_category", "agricultural_crops", ["crop_category"])

    # 2. crop_requirements
    op.create_table(
        "crop_requirements",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("crop_id", sa.Uuid(), nullable=False),
        sa.Column("ph_min", sa.Numeric(precision=4, scale=2), nullable=True),
        sa.Column("ph_max", sa.Numeric(precision=4, scale=2), nullable=True),
        sa.Column("temp_min_c", sa.Numeric(precision=5, scale=2), nullable=True),
        sa.Column("temp_max_c", sa.Numeric(precision=5, scale=2), nullable=True),
        sa.Column("rainfall_min_mm", sa.Numeric(precision=8, scale=2), nullable=True),
        sa.Column("rainfall_max_mm", sa.Numeric(precision=8, scale=2), nullable=True),
        sa.Column(
            "preferred_soil_textures",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("water_intensity", sa.String(length=16), nullable=False),
        sa.Column("source_reference", sa.String(length=255), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["crop_id"],
            ["agricultural_crops.id"],
            name="fk_crop_requirements_crop_id_agricultural_crops",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "ph_min IS NULL OR (ph_min >= 0 AND ph_min <= 14)",
            name="ck_crop_requirements_ph_min_bounds",
        ),
        sa.CheckConstraint(
            "ph_max IS NULL OR (ph_max >= 0 AND ph_max <= 14)",
            name="ck_crop_requirements_ph_max_bounds",
        ),
        sa.CheckConstraint(
            "ph_min IS NULL OR ph_max IS NULL OR ph_min <= ph_max",
            name="ck_crop_requirements_ph_order",
        ),
        sa.CheckConstraint(
            "temp_min_c IS NULL OR temp_max_c IS NULL OR temp_min_c <= temp_max_c",
            name="ck_crop_requirements_temp_order",
        ),
        sa.CheckConstraint(
            "rainfall_min_mm IS NULL OR rainfall_min_mm >= 0",
            name="ck_crop_requirements_rainfall_min_nonneg",
        ),
        sa.CheckConstraint(
            "rainfall_max_mm IS NULL OR rainfall_max_mm >= 0",
            name="ck_crop_requirements_rainfall_max_nonneg",
        ),
        sa.CheckConstraint(
            "rainfall_min_mm IS NULL OR rainfall_max_mm IS NULL OR rainfall_min_mm <= rainfall_max_mm",
            name="ck_crop_requirements_rainfall_order",
        ),
        sa.CheckConstraint(
            "water_intensity IN ('low', 'medium', 'high')",
            name="ck_crop_requirements_valid_water_intensity",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_crop_requirements"),
    )
    op.create_index("ix_crop_requirements_crop_id", "crop_requirements", ["crop_id"])

    # 3. state_crop_calendars (supports cross-year Rabi sowing/harvest windows)
    op.create_table(
        "state_crop_calendars",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("crop_id", sa.Uuid(), nullable=False),
        sa.Column("state_code", sa.String(length=10), nullable=False),
        sa.Column("district_code", sa.String(length=32), nullable=True),
        sa.Column("season", sa.String(length=24), nullable=False),
        sa.Column("sowing_start_month", sa.Integer(), nullable=False),
        sa.Column("sowing_end_month", sa.Integer(), nullable=False),
        sa.Column("harvest_start_month", sa.Integer(), nullable=False),
        sa.Column("harvest_end_month", sa.Integer(), nullable=False),
        sa.Column("soil_notes", sa.Text(), nullable=True),
        sa.Column("source_reference", sa.String(length=255), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["crop_id"],
            ["agricultural_crops.id"],
            name="fk_state_crop_calendars_crop_id_agricultural_crops",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["state_code"],
            ["geo_states.state_code"],
            name="fk_state_crop_calendars_state_code_geo_states",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["district_code", "state_code"],
            ["geo_districts.district_code", "geo_districts.state_code"],
            name="fk_state_crop_calendars_district_state",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "season IN ('kharif', 'rabi', 'zaid', 'perennial')",
            name="ck_state_crop_calendars_valid_season",
        ),
        sa.CheckConstraint(
            "sowing_start_month BETWEEN 1 AND 12 AND sowing_end_month BETWEEN 1 AND 12",
            name="ck_state_crop_calendars_sowing_months_valid",
        ),
        sa.CheckConstraint(
            "harvest_start_month BETWEEN 1 AND 12 AND harvest_end_month BETWEEN 1 AND 12",
            name="ck_state_crop_calendars_harvest_months_valid",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_state_crop_calendars"),
    )
    op.create_index("ix_state_crop_calendars_crop_id", "state_crop_calendars", ["crop_id"])
    op.create_index("ix_state_crop_calendars_state_code", "state_crop_calendars", ["state_code"])
    op.create_index(
        "ix_state_crop_calendars_district_code", "state_crop_calendars", ["district_code"]
    )
    op.create_index("ix_state_crop_calendars_season", "state_crop_calendars", ["season"])
    op.create_index(
        "uq_state_crop_calendars_scope",
        "state_crop_calendars",
        [
            sa.text("crop_id"),
            sa.text("state_code"),
            sa.text("COALESCE(district_code, 'ALL')"),
            sa.text("season"),
        ],
        unique=True,
    )

    # 4. mandi_markets
    op.create_table(
        "mandi_markets",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("state_code", sa.String(length=10), nullable=False),
        sa.Column("district_code", sa.String(length=32), nullable=False),
        sa.Column("apmc_code", sa.String(length=64), nullable=False),
        sa.Column("market_name", sa.String(length=200), nullable=False),
        sa.Column(
            "location",
            Geography(geometry_type="POINT", srid=INDIA_WGS84_SRID, spatial_index=False),
            nullable=True,
        ),
        sa.Column("data_source", sa.String(length=160), nullable=False),
        sa.Column("source_reference", sa.String(length=255), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["state_code"],
            ["geo_states.state_code"],
            name="fk_mandi_markets_state_code_geo_states",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["district_code", "state_code"],
            ["geo_districts.district_code", "geo_districts.state_code"],
            name="fk_mandi_markets_district_state",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(_LOCATION_CHECK, name="ck_mandi_markets_location_india_bbox"),
        sa.PrimaryKeyConstraint("id", name="pk_mandi_markets"),
        sa.UniqueConstraint("apmc_code", name="uq_mandi_markets_apmc_code"),
    )
    op.create_index("ix_mandi_markets_state_code", "mandi_markets", ["state_code"])
    op.create_index("ix_mandi_markets_district_code", "mandi_markets", ["district_code"])
    op.create_index("ix_mandi_markets_apmc_code", "mandi_markets", ["apmc_code"])
    op.create_index("ix_mandi_markets_market_name", "mandi_markets", ["market_name"])
    op.create_index(
        "ix_mandi_markets_location_gist",
        "mandi_markets",
        ["location"],
        unique=False,
        postgresql_using="gist",
    )

    # 5. mandi_price_snapshots
    op.create_table(
        "mandi_price_snapshots",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("mandi_id", sa.Uuid(), nullable=False),
        sa.Column("crop_id", sa.Uuid(), nullable=True),
        sa.Column("commodity_raw_name", sa.String(length=160), nullable=False),
        sa.Column("variety", sa.String(length=160), nullable=True),
        sa.Column("arrival_date", sa.Date(), nullable=False),
        sa.Column("min_price_inr_quintal", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("modal_price_inr_quintal", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("max_price_inr_quintal", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("data_source", sa.String(length=160), nullable=False),
        sa.Column("source_reference", sa.String(length=255), nullable=False),
        sa.Column(
            "ingested_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["mandi_id"],
            ["mandi_markets.id"],
            name="fk_mandi_price_snapshots_mandi_id_mandi_markets",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["crop_id"],
            ["agricultural_crops.id"],
            name="fk_mandi_price_snapshots_crop_id_agricultural_crops",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint(
            "min_price_inr_quintal >= 0 AND modal_price_inr_quintal >= 0 "
            "AND max_price_inr_quintal >= 0",
            name="ck_mandi_price_snapshots_prices_non_negative",
        ),
        sa.CheckConstraint(
            "min_price_inr_quintal <= modal_price_inr_quintal "
            "AND modal_price_inr_quintal <= max_price_inr_quintal",
            name="ck_mandi_price_snapshots_price_band_order",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_mandi_price_snapshots"),
    )
    op.create_index("ix_mandi_price_snapshots_mandi_id", "mandi_price_snapshots", ["mandi_id"])
    op.create_index("ix_mandi_price_snapshots_crop_id", "mandi_price_snapshots", ["crop_id"])
    op.create_index(
        "ix_mandi_price_snapshots_commodity_raw_name",
        "mandi_price_snapshots",
        ["commodity_raw_name"],
    )
    op.create_index(
        "ix_mandi_price_snapshots_arrival_date", "mandi_price_snapshots", ["arrival_date"]
    )
    op.create_index(
        "ix_mandi_price_snapshots_mandi_arrival",
        "mandi_price_snapshots",
        ["mandi_id", "arrival_date"],
    )
    op.create_index(
        "uq_mandi_price_snapshots_key",
        "mandi_price_snapshots",
        [
            sa.text("mandi_id"),
            sa.text("commodity_raw_name"),
            sa.text("COALESCE(variety, 'STANDARD')"),
            sa.text("arrival_date"),
        ],
        unique=True,
    )

    # 6. weather_observations_forecasts (explicit state_code + 2-col district FK + 3-col subdistrict FK)
    op.create_table(
        "weather_observations_forecasts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("state_code", sa.String(length=10), nullable=False),
        sa.Column("district_code", sa.String(length=32), nullable=False),
        sa.Column("subdistrict_code", sa.String(length=32), nullable=True),
        sa.Column("forecast_date", sa.Date(), nullable=False),
        sa.Column("provider", sa.String(length=120), nullable=False),
        sa.Column("temp_min_c", sa.Numeric(precision=5, scale=2), nullable=True),
        sa.Column("temp_max_c", sa.Numeric(precision=5, scale=2), nullable=True),
        sa.Column("rainfall_mm", sa.Numeric(precision=8, scale=2), nullable=True),
        sa.Column("humidity_pct", sa.Numeric(precision=5, scale=2), nullable=True),
        sa.Column("wind_kmph", sa.Numeric(precision=6, scale=2), nullable=True),
        sa.Column(
            "advisory_flags_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("source_reference", sa.String(length=255), nullable=False),
        sa.Column(
            "observed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("valid_until", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["state_code"],
            ["geo_states.state_code"],
            name="fk_weather_obs_state_code_geo_states",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["district_code", "state_code"],
            ["geo_districts.district_code", "geo_districts.state_code"],
            name="fk_weather_obs_district_state",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["subdistrict_code", "district_code", "state_code"],
            [
                "geo_subdistricts.subdistrict_code",
                "geo_subdistricts.district_code",
                "geo_subdistricts.state_code",
            ],
            name="fk_weather_obs_subdistrict_district_state",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "rainfall_mm IS NULL OR rainfall_mm >= 0",
            name="ck_weather_observations_forecasts_rainfall_non_negative",
        ),
        sa.CheckConstraint(
            "humidity_pct IS NULL OR (humidity_pct >= 0 AND humidity_pct <= 100)",
            name="ck_weather_observations_forecasts_humidity_percent_bounds",
        ),
        sa.CheckConstraint(
            "wind_kmph IS NULL OR wind_kmph >= 0",
            name="ck_weather_observations_forecasts_wind_non_negative",
        ),
        sa.CheckConstraint(
            "temp_min_c IS NULL OR temp_max_c IS NULL OR temp_min_c <= temp_max_c",
            name="ck_weather_observations_forecasts_weather_temp_order",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_weather_observations_forecasts"),
    )
    op.create_index(
        "ix_weather_observations_forecasts_state_code",
        "weather_observations_forecasts",
        ["state_code"],
    )
    op.create_index(
        "ix_weather_observations_forecasts_district_code",
        "weather_observations_forecasts",
        ["district_code"],
    )
    op.create_index(
        "ix_weather_observations_forecasts_subdistrict_code",
        "weather_observations_forecasts",
        ["subdistrict_code"],
    )
    op.create_index(
        "ix_weather_observations_forecasts_forecast_date",
        "weather_observations_forecasts",
        ["forecast_date"],
    )
    op.create_index(
        "uq_weather_obs_scope",
        "weather_observations_forecasts",
        [
            sa.text("district_code"),
            sa.text("COALESCE(subdistrict_code, 'ALL')"),
            sa.text("forecast_date"),
            sa.text("provider"),
        ],
        unique=True,
    )

    # 7. agri_schemes
    op.create_table(
        "agri_schemes",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("scheme_code", sa.String(length=64), nullable=False),
        sa.Column("scope", sa.String(length=24), nullable=False),
        sa.Column("state_code", sa.String(length=10), nullable=True),
        sa.Column("title_en", sa.String(length=255), nullable=False),
        sa.Column(
            "localized_titles_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("summary_en", sa.Text(), nullable=False),
        sa.Column(
            "localized_summaries_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("benefit_category", sa.String(length=32), nullable=False),
        sa.Column(
            "eligibility_criteria_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("official_portal_url", sa.String(length=512), nullable=False),
        sa.Column("last_verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["state_code"],
            ["geo_states.state_code"],
            name="fk_agri_schemes_state_code_geo_states",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "scope IN ('central_all_india', 'state_specific')",
            name="ck_agri_schemes_valid_scope",
        ),
        sa.CheckConstraint(
            "scope = 'central_all_india' OR state_code IS NOT NULL",
            name="ck_agri_schemes_state_required_when_state_specific",
        ),
        sa.CheckConstraint(
            "benefit_category IN ('subsidy', 'insurance', 'credit', 'irrigation', "
            "'soil_health', 'equipment', 'market_linkage')",
            name="ck_agri_schemes_valid_benefit_category",
        ),
        sa.CheckConstraint(
            "official_portal_url LIKE 'https://%'",
            name="ck_agri_schemes_https_portal_required",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_agri_schemes"),
        sa.UniqueConstraint("scheme_code", name="uq_agri_schemes_scheme_code"),
    )
    op.create_index("ix_agri_schemes_scheme_code", "agri_schemes", ["scheme_code"])
    op.create_index("ix_agri_schemes_scope", "agri_schemes", ["scope"])
    op.create_index("ix_agri_schemes_state_code", "agri_schemes", ["state_code"])
    op.create_index("ix_agri_schemes_benefit_category", "agri_schemes", ["benefit_category"])


def downgrade() -> None:
    op.drop_index("ix_agri_schemes_benefit_category", table_name="agri_schemes")
    op.drop_index("ix_agri_schemes_state_code", table_name="agri_schemes")
    op.drop_index("ix_agri_schemes_scope", table_name="agri_schemes")
    op.drop_index("ix_agri_schemes_scheme_code", table_name="agri_schemes")
    op.drop_table("agri_schemes")

    op.drop_index("uq_weather_obs_scope", table_name="weather_observations_forecasts")
    op.drop_index(
        "ix_weather_observations_forecasts_forecast_date",
        table_name="weather_observations_forecasts",
    )
    op.drop_index(
        "ix_weather_observations_forecasts_subdistrict_code",
        table_name="weather_observations_forecasts",
    )
    op.drop_index(
        "ix_weather_observations_forecasts_district_code",
        table_name="weather_observations_forecasts",
    )
    op.drop_index(
        "ix_weather_observations_forecasts_state_code",
        table_name="weather_observations_forecasts",
    )
    op.drop_table("weather_observations_forecasts")

    op.drop_index("uq_mandi_price_snapshots_key", table_name="mandi_price_snapshots")
    op.drop_index("ix_mandi_price_snapshots_mandi_arrival", table_name="mandi_price_snapshots")
    op.drop_index("ix_mandi_price_snapshots_arrival_date", table_name="mandi_price_snapshots")
    op.drop_index("ix_mandi_price_snapshots_commodity_raw_name", table_name="mandi_price_snapshots")
    op.drop_index("ix_mandi_price_snapshots_crop_id", table_name="mandi_price_snapshots")
    op.drop_index("ix_mandi_price_snapshots_mandi_id", table_name="mandi_price_snapshots")
    op.drop_table("mandi_price_snapshots")

    op.drop_index("ix_mandi_markets_location_gist", table_name="mandi_markets")
    op.drop_index("ix_mandi_markets_market_name", table_name="mandi_markets")
    op.drop_index("ix_mandi_markets_apmc_code", table_name="mandi_markets")
    op.drop_index("ix_mandi_markets_district_code", table_name="mandi_markets")
    op.drop_index("ix_mandi_markets_state_code", table_name="mandi_markets")
    op.drop_table("mandi_markets")

    op.drop_index("uq_state_crop_calendars_scope", table_name="state_crop_calendars")
    op.drop_index("ix_state_crop_calendars_season", table_name="state_crop_calendars")
    op.drop_index("ix_state_crop_calendars_district_code", table_name="state_crop_calendars")
    op.drop_index("ix_state_crop_calendars_state_code", table_name="state_crop_calendars")
    op.drop_index("ix_state_crop_calendars_crop_id", table_name="state_crop_calendars")
    op.drop_table("state_crop_calendars")

    op.drop_index("ix_crop_requirements_crop_id", table_name="crop_requirements")
    op.drop_table("crop_requirements")

    op.drop_index("ix_agricultural_crops_crop_category", table_name="agricultural_crops")
    op.drop_index("ix_agricultural_crops_common_name_en", table_name="agricultural_crops")
    op.drop_index("ix_agricultural_crops_crop_code", table_name="agricultural_crops")
    op.drop_table("agricultural_crops")
