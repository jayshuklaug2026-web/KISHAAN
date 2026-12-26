"""SQLAlchemy repositories for Pan-India LGD geographic tables (commit-free)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from geoalchemy2.functions import ST_Distance, ST_DWithin
from sqlalchemy import Select, func, select

from app.core.uow import BaseRepository
from app.modules.properties.domain.geo import format_point_wkt
from app.modules.properties.infrastructure.models import (
    GeoDistrict,
    GeoState,
    GeoSubdistrict,
    GeoVillage,
)


class GeoRepository(BaseRepository):
    """Repository for Pan-India States/UTs, Districts, Subdistricts, and Villages.

    Inherits BaseRepository: strictly prohibited from calling commit() or rollback().
    """

    async def list_states(self, *, active_only: bool = True) -> Sequence[GeoState]:
        stmt: Select[tuple[GeoState]] = select(GeoState).order_by(GeoState.state_code)
        if active_only:
            stmt = stmt.where(GeoState.is_active.is_(True))
        return list((await self.session.scalars(stmt)).all())

    async def get_state_by_code(self, state_code: str) -> GeoState | None:
        return await self.session.scalar(
            select(GeoState).where(GeoState.state_code == state_code.upper())
        )

    async def get_district_by_code(self, district_code: str) -> GeoDistrict | None:
        return await self.session.scalar(
            select(GeoDistrict).where(GeoDistrict.district_code == district_code)
        )

    async def get_subdistrict_by_code(self, subdistrict_code: str) -> GeoSubdistrict | None:
        return await self.session.scalar(
            select(GeoSubdistrict).where(GeoSubdistrict.subdistrict_code == subdistrict_code)
        )

    async def get_state_by_lgd(self, lgd_code: int) -> GeoState | None:
        return await self.session.scalar(select(GeoState).where(GeoState.lgd_code == lgd_code))

    async def get_district_by_lgd(self, lgd_code: int) -> GeoDistrict | None:
        return await self.session.scalar(
            select(GeoDistrict).where(GeoDistrict.lgd_code == lgd_code)
        )

    async def get_subdistrict_by_lgd(self, lgd_code: int) -> GeoSubdistrict | None:
        return await self.session.scalar(
            select(GeoSubdistrict).where(GeoSubdistrict.lgd_code == lgd_code)
        )

    async def get_village_by_lgd(self, lgd_code: int) -> GeoVillage | None:
        return await self.session.scalar(
            select(GeoVillage).where(GeoVillage.lgd_code == lgd_code)
        )

    async def list_districts_by_state(self, state_code: str) -> Sequence[GeoDistrict]:
        stmt = (
            select(GeoDistrict)
            .where(GeoDistrict.state_code == state_code.upper())
            .order_by(GeoDistrict.name_en)
        )
        return list((await self.session.scalars(stmt)).all())

    async def list_active_districts_by_state(self, state_code: str) -> Sequence[GeoDistrict]:
        stmt = (
            select(GeoDistrict)
            .where(GeoDistrict.state_code == state_code.upper())
            .where(GeoDistrict.is_active.is_(True))
            .order_by(GeoDistrict.name_en)
        )
        return list((await self.session.scalars(stmt)).all())

    async def list_subdistricts_by_district(self, district_code: str) -> Sequence[GeoSubdistrict]:
        stmt = (
            select(GeoSubdistrict)
            .where(GeoSubdistrict.district_code == district_code)
            .order_by(GeoSubdistrict.name_en)
        )
        return list((await self.session.scalars(stmt)).all())

    async def list_subdistricts_paginated(
        self,
        district_code: str,
        *,
        q: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[Sequence[GeoSubdistrict], int]:
        """List active subdistricts with escaped prefix search and pagination."""
        base = (
            select(GeoSubdistrict)
            .where(GeoSubdistrict.district_code == district_code)
            .where(GeoSubdistrict.is_active.is_(True))
        )
        if q is not None and q.strip():
            escaped = (
                q.strip()
                .replace("\\", "\\\\")
                .replace("%", "\\%")
                .replace("_", "\\_")
            )
            base = base.where(GeoSubdistrict.name_en.ilike(f"{escaped}%", escape="\\"))

        count_stmt = select(func.count()).select_from(base.subquery())
        total_val = await self.session.scalar(count_stmt)
        total = int(total_val or 0)
        stmt = base.order_by(GeoSubdistrict.name_en).limit(limit).offset(offset)
        rows = list((await self.session.scalars(stmt)).all())
        return rows, total

    async def list_villages_by_subdistrict(self, subdistrict_code: str) -> Sequence[GeoVillage]:
        stmt = (
            select(GeoVillage)
            .where(GeoVillage.subdistrict_code == subdistrict_code)
            .order_by(GeoVillage.name_en)
        )
        return list((await self.session.scalars(stmt)).all())

    async def list_villages_paginated(
        self,
        subdistrict_code: str,
        *,
        q: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[Sequence[GeoVillage], int]:
        """List active villages with escaped prefix search and pagination."""
        base = (
            select(GeoVillage)
            .where(GeoVillage.subdistrict_code == subdistrict_code)
            .where(GeoVillage.is_active.is_(True))
        )
        if q is not None and q.strip():
            escaped = (
                q.strip()
                .replace("\\", "\\\\")
                .replace("%", "\\%")
                .replace("_", "\\_")
            )
            base = base.where(GeoVillage.name_en.ilike(f"{escaped}%", escape="\\"))

        count_stmt = select(func.count()).select_from(base.subquery())
        total_val = await self.session.scalar(count_stmt)
        total = int(total_val or 0)
        stmt = base.order_by(GeoVillage.name_en).limit(limit).offset(offset)
        rows = list((await self.session.scalars(stmt)).all())
        return rows, total

    async def find_villages_within_radius(
        self,
        *,
        lat: float,
        lon: float,
        radius_meters: float,
        limit: int = 20,
    ) -> list[tuple[GeoVillage, float]]:
        """Execute PostGIS ST_DWithin + ST_Distance spherical search in SRID 4326."""
        target_point = func.ST_GeogFromText(format_point_wkt(lat, lon))
        distance_expr = ST_Distance(GeoVillage.centroid, target_point).label("distance_m")
        stmt = (
            select(GeoVillage, distance_expr)
            .where(GeoVillage.is_active.is_(True))
            .where(GeoVillage.centroid.is_not(None))
            .where(ST_DWithin(GeoVillage.centroid, target_point, radius_meters))
            .order_by(distance_expr.asc())
            .limit(limit)
        )
        rows = (await self.session.execute(stmt)).all()
        return [(row[0], float(row[1])) for row in rows]

    async def add_district(self, district: GeoDistrict) -> GeoDistrict:
        self.session.add(district)
        await self.session.flush([district])
        return district

    async def add_subdistrict(self, subdistrict: GeoSubdistrict) -> GeoSubdistrict:
        self.session.add(subdistrict)
        await self.session.flush([subdistrict])
        return subdistrict

    async def add_village(self, village: GeoVillage) -> GeoVillage:
        self.session.add(village)
        await self.session.flush([village])
        return village

    async def count_hierarchy(self) -> dict[str, int]:
        """Return exact row counts for states, districts, subdistricts, and villages."""
        counts: dict[str, int] = {}
        entities: tuple[tuple[str, type[Any]], ...] = (
            ("geo_states", GeoState),
            ("geo_districts", GeoDistrict),
            ("geo_subdistricts", GeoSubdistrict),
            ("geo_villages", GeoVillage),
        )
        for name, model in entities:
            val = await self.session.scalar(select(func.count()).select_from(model))
            counts[name] = int(val or 0)
        return counts
