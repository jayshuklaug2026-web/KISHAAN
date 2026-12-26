"""Create Pan-India LGD geographic hierarchy and state-aware land_measurements tables.

Revision ID: 20261213_0002
Revises: 20261213_0001
Create Date: 2026-12-13 17:15:00
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from geoalchemy2 import Geography
from sqlalchemy.dialects import postgresql

from app.modules.properties.domain.geo import (
    ALL_INDIA_STATES_AND_UTS,
    INDIA_MAX_LAT,
    INDIA_MAX_LON,
    INDIA_MIN_LAT,
    INDIA_MIN_LON,
    INDIA_WGS84_SRID,
    STATE_UT_SOURCE_REFERENCE,
)
from app.modules.properties.domain.land_units import AUTHORITATIVE_LAND_UNITS

revision: str = "20261213_0002"
down_revision: str | Sequence[str] | None = "20261213_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CENTROID_CHECK = (
    "centroid IS NULL OR ("
    f"ST_Y(centroid::geometry) BETWEEN {INDIA_MIN_LAT} AND {INDIA_MAX_LAT} "
    f"AND ST_X(centroid::geometry) BETWEEN {INDIA_MIN_LON} AND {INDIA_MAX_LON}"
    ")"
)


def upgrade() -> None:
    # 1. geo_states (28 Indian States + 8 Union Territories)
    op.create_table(
        "geo_states",
        sa.Column("state_code", sa.String(length=10), nullable=False),
        sa.Column("lgd_code", sa.Integer(), nullable=False),
        sa.Column("entity_type", sa.String(length=24), nullable=False),
        sa.Column("name_en", sa.String(length=120), nullable=False),
        sa.Column(
            "localized_names_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "centroid",
            Geography(geometry_type="POINT", srid=INDIA_WGS84_SRID, spatial_index=False),
            nullable=True,
        ),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("source_reference", sa.String(length=255), nullable=False),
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
        sa.CheckConstraint("lgd_code > 0", name="ck_geo_states_lgd_code_positive"),
        sa.CheckConstraint(
            "entity_type IN ('state', 'union_territory')",
            name="ck_geo_states_valid_entity_type",
        ),
        sa.CheckConstraint(_CENTROID_CHECK, name="ck_geo_states_centroid_india_bbox"),
        sa.PrimaryKeyConstraint("state_code", name="pk_geo_states"),
        sa.UniqueConstraint("lgd_code", name="uq_geo_states_lgd_code"),
        sa.UniqueConstraint("name_en", name="uq_geo_states_name_en"),
    )
    op.create_index(
        "ix_geo_states_centroid_gist",
        "geo_states",
        ["centroid"],
        unique=False,
        postgresql_using="gist",
    )

    # 2. geo_districts
    op.create_table(
        "geo_districts",
        sa.Column("district_code", sa.String(length=32), nullable=False),
        sa.Column("state_code", sa.String(length=10), nullable=False),
        sa.Column("lgd_code", sa.Integer(), nullable=False),
        sa.Column("name_en", sa.String(length=160), nullable=False),
        sa.Column(
            "localized_names_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("agro_climatic_zone", sa.String(length=120), nullable=True),
        sa.Column(
            "centroid",
            Geography(geometry_type="POINT", srid=INDIA_WGS84_SRID, spatial_index=False),
            nullable=True,
        ),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("source_reference", sa.String(length=255), nullable=False),
        sa.Column("data_checksum", sa.String(length=64), nullable=True),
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
        sa.CheckConstraint("lgd_code > 0", name="ck_geo_districts_lgd_code_positive"),
        sa.CheckConstraint(_CENTROID_CHECK, name="ck_geo_districts_centroid_india_bbox"),
        sa.ForeignKeyConstraint(
            ["state_code"],
            ["geo_states.state_code"],
            name="fk_geo_districts_state_code_geo_states",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("district_code", name="pk_geo_districts"),
        sa.UniqueConstraint("lgd_code", name="uq_geo_districts_lgd_code"),
        sa.UniqueConstraint(
            "district_code", "state_code", name="uq_geo_districts_district_state"
        ),
    )
    op.create_index("ix_geo_districts_state_code", "geo_districts", ["state_code"], unique=False)
    op.create_index(
        "ix_geo_districts_state_name", "geo_districts", ["state_code", "name_en"], unique=False
    )
    op.create_index(
        "ix_geo_districts_centroid_gist",
        "geo_districts",
        ["centroid"],
        unique=False,
        postgresql_using="gist",
    )

    # 3. geo_subdistricts
    op.create_table(
        "geo_subdistricts",
        sa.Column("subdistrict_code", sa.String(length=32), nullable=False),
        sa.Column("district_code", sa.String(length=32), nullable=False),
        sa.Column("state_code", sa.String(length=10), nullable=False),
        sa.Column("lgd_code", sa.Integer(), nullable=False),
        sa.Column(
            "local_admin_term",
            sa.String(length=32),
            server_default=sa.text("'tehsil'"),
            nullable=False,
        ),
        sa.Column("name_en", sa.String(length=160), nullable=False),
        sa.Column(
            "localized_names_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "centroid",
            Geography(geometry_type="POINT", srid=INDIA_WGS84_SRID, spatial_index=False),
            nullable=True,
        ),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("source_reference", sa.String(length=255), nullable=False),
        sa.Column("data_checksum", sa.String(length=64), nullable=True),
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
        sa.CheckConstraint("lgd_code > 0", name="ck_geo_subdistricts_lgd_code_positive"),
        sa.CheckConstraint(
            "local_admin_term IN ('tehsil', 'taluka', 'block', 'mandal', 'subdivision', 'circle', 'rev_circle', 'other')",
            name="ck_geo_subdistricts_valid_local_admin_term",
        ),
        sa.CheckConstraint(_CENTROID_CHECK, name="ck_geo_subdistricts_centroid_india_bbox"),
        sa.ForeignKeyConstraint(
            ["district_code", "state_code"],
            ["geo_districts.district_code", "geo_districts.state_code"],
            name="fk_geo_subdistricts_district_state",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["state_code"],
            ["geo_states.state_code"],
            name="fk_geo_subdistricts_state_code_geo_states",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("subdistrict_code", name="pk_geo_subdistricts"),
        sa.UniqueConstraint("lgd_code", name="uq_geo_subdistricts_lgd_code"),
        sa.UniqueConstraint(
            "subdistrict_code",
            "district_code",
            "state_code",
            name="uq_geo_subdistricts_sub_dist_state",
        ),
    )
    op.create_index(
        "ix_geo_subdistricts_district_code", "geo_subdistricts", ["district_code"], unique=False
    )
    op.create_index(
        "ix_geo_subdistricts_state_code", "geo_subdistricts", ["state_code"], unique=False
    )
    op.create_index(
        "ix_geo_subdistricts_district_name",
        "geo_subdistricts",
        ["district_code", "name_en"],
        unique=False,
    )
    op.create_index(
        "ix_geo_subdistricts_centroid_gist",
        "geo_subdistricts",
        ["centroid"],
        unique=False,
        postgresql_using="gist",
    )

    # 4. geo_villages
    op.create_table(
        "geo_villages",
        sa.Column("village_code", sa.String(length=32), nullable=False),
        sa.Column("subdistrict_code", sa.String(length=32), nullable=False),
        sa.Column("district_code", sa.String(length=32), nullable=False),
        sa.Column("state_code", sa.String(length=10), nullable=False),
        sa.Column("lgd_code", sa.Integer(), nullable=False),
        sa.Column(
            "locality_type",
            sa.String(length=24),
            server_default=sa.text("'village'"),
            nullable=False,
        ),
        sa.Column("pincode", sa.String(length=6), nullable=True),
        sa.Column("name_en", sa.String(length=180), nullable=False),
        sa.Column(
            "localized_names_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "centroid",
            Geography(geometry_type="POINT", srid=INDIA_WGS84_SRID, spatial_index=False),
            nullable=True,
        ),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("source_reference", sa.String(length=255), nullable=False),
        sa.Column("data_checksum", sa.String(length=64), nullable=True),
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
        sa.CheckConstraint("lgd_code > 0", name="ck_geo_villages_lgd_code_positive"),
        sa.CheckConstraint(
            "locality_type IN ('village', 'town', 'ward', 'urban_locality')",
            name="ck_geo_villages_valid_locality_type",
        ),
        sa.CheckConstraint(
            "pincode IS NULL OR pincode ~ '^[1-9][0-9]{5}$'",
            name="ck_geo_villages_valid_india_pincode",
        ),
        sa.CheckConstraint(_CENTROID_CHECK, name="ck_geo_villages_centroid_india_bbox"),
        sa.ForeignKeyConstraint(
            ["subdistrict_code", "district_code", "state_code"],
            [
                "geo_subdistricts.subdistrict_code",
                "geo_subdistricts.district_code",
                "geo_subdistricts.state_code",
            ],
            name="fk_geo_villages_sub_dist_state",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["state_code"],
            ["geo_states.state_code"],
            name="fk_geo_villages_state_code_geo_states",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("village_code", name="pk_geo_villages"),
        sa.UniqueConstraint("lgd_code", name="uq_geo_villages_lgd_code"),
    )
    op.create_index(
        "ix_geo_villages_subdistrict_code", "geo_villages", ["subdistrict_code"], unique=False
    )
    op.create_index("ix_geo_villages_district_code", "geo_villages", ["district_code"], unique=False)
    op.create_index("ix_geo_villages_state_code", "geo_villages", ["state_code"], unique=False)
    op.create_index(
        "ix_geo_villages_subdistrict_name",
        "geo_villages",
        ["subdistrict_code", "name_en"],
        unique=False,
    )
    op.create_index("ix_geo_villages_pincode", "geo_villages", ["pincode"], unique=False)
    op.create_index(
        "ix_geo_villages_centroid_gist",
        "geo_villages",
        ["centroid"],
        unique=False,
        postgresql_using="gist",
    )

    # 5. land_measurements
    op.create_table(
        "land_measurements",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("unit_code", sa.String(length=40), nullable=False),
        sa.Column("display_name", sa.String(length=100), nullable=False),
        sa.Column("state_code", sa.String(length=10), nullable=True),
        sa.Column("district_code", sa.String(length=32), nullable=True),
        sa.Column("sq_meters_factor", sa.Numeric(precision=20, scale=9), nullable=False),
        sa.Column("source_reference", sa.String(length=255), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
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
            "district_code IS NULL OR state_code IS NOT NULL",
            name="ck_land_measurements_district_requires_state",
        ),
        sa.CheckConstraint(
            "sq_meters_factor > 0",
            name="ck_land_measurements_sq_meters_factor_positive",
        ),
        sa.ForeignKeyConstraint(
            ["district_code", "state_code"],
            ["geo_districts.district_code", "geo_districts.state_code"],
            name="fk_land_measurements_district_state",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["state_code"],
            ["geo_states.state_code"],
            name="fk_land_measurements_state_code_geo_states",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_land_measurements"),
    )
    op.create_index("ix_land_measurements_unit_code", "land_measurements", ["unit_code"], unique=False)
    op.create_index(
        "ix_land_measurements_state_code", "land_measurements", ["state_code"], unique=False
    )
    op.create_index(
        "ix_land_measurements_district_code", "land_measurements", ["district_code"], unique=False
    )
    op.create_index(
        "uq_land_measurements_unit_scope",
        "land_measurements",
        [
            sa.text("unit_code"),
            sa.text("COALESCE(state_code, 'ALL')"),
            sa.text("COALESCE(district_code, 'ALL')"),
        ],
        unique=True,
    )

    # Seed official 28 Indian States + 8 Union Territories (36 canonical rows)
    geo_states_tbl = sa.table(
        "geo_states",
        sa.column("state_code", sa.String),
        sa.column("lgd_code", sa.Integer),
        sa.column("entity_type", sa.String),
        sa.column("name_en", sa.String),
        sa.column("localized_names_json", postgresql.JSONB),
        sa.column("is_active", sa.Boolean),
        sa.column("source_reference", sa.String),
    )
    op.bulk_insert(
        geo_states_tbl,
        [
            {
                "state_code": rec.state_code,
                "lgd_code": rec.lgd_code,
                "entity_type": rec.entity_type,
                "name_en": rec.name_en,
                "localized_names_json": {},
                "is_active": True,
                "source_reference": STATE_UT_SOURCE_REFERENCE,
            }
            for rec in ALL_INDIA_STATES_AND_UTS
        ],
    )

    # Seed cited standard & state-statutory land_measurements
    land_units_tbl = sa.table(
        "land_measurements",
        sa.column("id", sa.Uuid),
        sa.column("unit_code", sa.String),
        sa.column("display_name", sa.String),
        sa.column("state_code", sa.String),
        sa.column("district_code", sa.String),
        sa.column("sq_meters_factor", sa.Numeric),
        sa.column("source_reference", sa.String),
        sa.column("notes", sa.Text),
        sa.column("is_active", sa.Boolean),
    )
    op.bulk_insert(
        land_units_tbl,
        [
            {
                "id": uuid.uuid5(
                    uuid.NAMESPACE_URL,
                    f"kishaan:land-unit:{u.unit_code}:{u.state_code or 'ALL'}:{u.district_code or 'ALL'}",
                ),
                "unit_code": u.unit_code,
                "display_name": u.display_name,
                "state_code": u.state_code,
                "district_code": u.district_code,
                "sq_meters_factor": u.sq_meters_factor,
                "source_reference": u.source_reference,
                "notes": u.notes,
                "is_active": u.is_active,
            }
            for u in AUTHORITATIVE_LAND_UNITS
        ],
    )


def downgrade() -> None:
    op.drop_index("uq_land_measurements_unit_scope", table_name="land_measurements")
    op.drop_index("ix_land_measurements_district_code", table_name="land_measurements")
    op.drop_index("ix_land_measurements_state_code", table_name="land_measurements")
    op.drop_index("ix_land_measurements_unit_code", table_name="land_measurements")
    op.drop_table("land_measurements")

    op.drop_index("ix_geo_villages_centroid_gist", table_name="geo_villages")
    op.drop_index("ix_geo_villages_pincode", table_name="geo_villages")
    op.drop_index("ix_geo_villages_subdistrict_name", table_name="geo_villages")
    op.drop_index("ix_geo_villages_state_code", table_name="geo_villages")
    op.drop_index("ix_geo_villages_district_code", table_name="geo_villages")
    op.drop_index("ix_geo_villages_subdistrict_code", table_name="geo_villages")
    op.drop_table("geo_villages")

    op.drop_index("ix_geo_subdistricts_centroid_gist", table_name="geo_subdistricts")
    op.drop_index("ix_geo_subdistricts_district_name", table_name="geo_subdistricts")
    op.drop_index("ix_geo_subdistricts_state_code", table_name="geo_subdistricts")
    op.drop_index("ix_geo_subdistricts_district_code", table_name="geo_subdistricts")
    op.drop_table("geo_subdistricts")

    op.drop_index("ix_geo_districts_centroid_gist", table_name="geo_districts")
    op.drop_index("ix_geo_districts_state_name", table_name="geo_districts")
    op.drop_index("ix_geo_districts_state_code", table_name="geo_districts")
    op.drop_table("geo_districts")

    op.drop_index("ix_geo_states_centroid_gist", table_name="geo_states")
    op.drop_table("geo_states")
