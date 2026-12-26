"""Commit-free SQLAlchemy repository for Agricultural Marketplace listings."""

from __future__ import annotations

import uuid
from decimal import Decimal

from geoalchemy2.functions import ST_DWithin
from sqlalchemy import Select, func, or_, select

from app.core.uow import BaseRepository
from app.modules.agricultural.infrastructure.models import AgriculturalProperty
from app.modules.properties.domain.geo import format_point_wkt
from app.modules.properties.infrastructure.models import Property


class AgriMarketplaceRepository(BaseRepository):
    """Repository managing joined Property + AgriculturalProperty rows."""

    async def get_by_id(
        self, property_id: uuid.UUID, *, for_update: bool = False
    ) -> tuple[Property, AgriculturalProperty] | None:
        stmt: Select[tuple[Property, AgriculturalProperty]] = (
            select(Property, AgriculturalProperty)
            .join(AgriculturalProperty, AgriculturalProperty.property_id == Property.id)
            .where(
                Property.id == property_id,
                Property.marketplace_type == "agricultural",
                Property.deleted_at.is_(None),
            )
        )
        if for_update:
            stmt = stmt.with_for_update()
        row = (await self.session.execute(stmt)).first()
        return (row[0], row[1]) if row is not None else None

    async def add_agricultural_extension(
        self, agri: AgriculturalProperty
    ) -> AgriculturalProperty:
        self.session.add(agri)
        await self.session.flush()
        return agri

    async def list_for_owner(
        self, *, owner_user_id: uuid.UUID, limit: int = 50, offset: int = 0
    ) -> tuple[list[tuple[Property, AgriculturalProperty]], int]:
        base = (
            select(Property, AgriculturalProperty)
            .join(AgriculturalProperty, AgriculturalProperty.property_id == Property.id)
            .where(
                Property.marketplace_type == "agricultural",
                Property.owner_user_id == owner_user_id,
                Property.deleted_at.is_(None),
            )
        )
        count_stmt = select(func.count()).select_from(base.subquery())
        total = int((await self.session.execute(count_stmt)).scalar_one() or 0)
        stmt = base.order_by(Property.updated_at.desc(), Property.id.desc()).limit(limit).offset(
            offset
        )
        rows = [(r[0], r[1]) for r in (await self.session.execute(stmt)).all()]
        return rows, total

    async def search_published(
        self,
        *,
        state_code: str | None = None,
        district_code: str | None = None,
        q: str | None = None,
        min_area_sqm: Decimal | None = None,
        max_area_sqm: Decimal | None = None,
        min_rent_inr: Decimal | None = None,
        max_rent_inr: Decimal | None = None,
        rent_period: str | None = None,
        min_lease_months: int | None = None,
        max_lease_months: int | None = None,
        water_availability: str | None = None,
        lat: float | None = None,
        lon: float | None = None,
        radius_km: float | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[tuple[Property, AgriculturalProperty]], int]:
        stmt = (
            select(Property, AgriculturalProperty)
            .join(AgriculturalProperty, AgriculturalProperty.property_id == Property.id)
            .where(
                Property.marketplace_type == "agricultural",
                Property.status == "published",
                Property.moderation_status == "approved",
                Property.deleted_at.is_(None),
            )
        )
        if state_code:
            stmt = stmt.where(Property.state_code == state_code.upper())
        if district_code:
            stmt = stmt.where(Property.district_code == district_code)
        if q and q.strip():
            escaped = q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            pattern = f"%{escaped}%"
            stmt = stmt.where(
                or_(
                    Property.title.ilike(pattern, escape="\\"),
                    Property.description.ilike(pattern, escape="\\"),
                    Property.locality_text.ilike(pattern, escape="\\"),
                )
            )
        if min_area_sqm is not None:
            stmt = stmt.where(Property.canonical_area_sqm >= min_area_sqm)
        if max_area_sqm is not None:
            stmt = stmt.where(Property.canonical_area_sqm <= max_area_sqm)
        if min_rent_inr is not None:
            stmt = stmt.where(Property.expected_rent_inr >= min_rent_inr)
        if max_rent_inr is not None:
            stmt = stmt.where(Property.expected_rent_inr <= max_rent_inr)
        if rent_period:
            stmt = stmt.where(Property.rent_period == rent_period)
        if min_lease_months is not None:
            stmt = stmt.where(Property.lease_duration_max_months >= min_lease_months)
        if max_lease_months is not None:
            stmt = stmt.where(Property.lease_duration_min_months <= max_lease_months)
        if water_availability:
            stmt = stmt.where(AgriculturalProperty.water_availability == water_availability)

        use_pg_spatial = (
            self.session.dialect_name == "postgresql"
            and lat is not None
            and lon is not None
            and radius_km is not None
        )
        if use_pg_spatial and lat is not None and lon is not None and radius_km is not None:
            point_wkt = format_point_wkt(lat, lon)
            stmt = stmt.where(
                Property.location_point.is_not(None),
                ST_DWithin(
                    Property.location_point,
                    func.ST_GeogFromText(point_wkt),
                    radius_km * 1000.0,
                ),
            )

        stmt = stmt.order_by(Property.published_at.desc(), Property.created_at.desc())
        if (
            self.session.dialect_name != "postgresql"
            and lat is not None
            and lon is not None
            and radius_km is not None
        ):
            # Haversine filtering applied in service layer for SQLite unit tests
            rows = [(r[0], r[1]) for r in (await self.session.execute(stmt)).all()]
            return rows, len(rows)

        count_stmt = select(func.count()).select_from(stmt.subquery())
        total = int((await self.session.execute(count_stmt)).scalar_one() or 0)
        paged = [
            (r[0], r[1])
            for r in (await self.session.execute(stmt.limit(limit).offset(offset))).all()
        ]
        return paged, total

    async def get_many_published(
        self, property_ids: list[uuid.UUID]
    ) -> list[tuple[Property, AgriculturalProperty]]:
        if not property_ids:
            return []
        stmt = (
            select(Property, AgriculturalProperty)
            .join(AgriculturalProperty, AgriculturalProperty.property_id == Property.id)
            .where(
                Property.id.in_(property_ids),
                Property.marketplace_type == "agricultural",
                Property.status == "published",
                Property.moderation_status == "approved",
                Property.deleted_at.is_(None),
            )
        )
        return [(r[0], r[1]) for r in (await self.session.execute(stmt)).all()]
