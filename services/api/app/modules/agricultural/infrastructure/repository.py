"""Commit-free SQLAlchemy repository for provenance-strict agricultural reference queries."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import Any

from sqlalchemy import Select, exists, func, or_, select
from sqlalchemy.orm import selectinload

from app.core.uow import BaseRepository
from app.modules.agricultural.infrastructure.models import (
    AgriculturalCrop,
    AgriScheme,
    MandiMarket,
    MandiPriceSnapshot,
    StateCropCalendar,
    WeatherObservationForecast,
)
from app.modules.properties.infrastructure.models import GeoState


def _escape_like(value: str) -> str:
    return value.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class AgriculturalRepository(BaseRepository):
    """Repository reading verified crop, calendar, mandi, weather, and scheme data."""

    async def _count_rows(self, base: Select[Any]) -> int:
        count_stmt: Select[tuple[int]] = select(func.count()).select_from(base.subquery())
        total_val = await self.session.scalar(count_stmt)
        return int(total_val or 0)

    async def state_exists(self, state_code: str) -> bool:
        found = await self.session.scalar(
            select(GeoState.state_code).where(
                GeoState.state_code == state_code.upper(),
                GeoState.is_active.is_(True),
            )
        )
        return found is not None

    async def list_crops(
        self,
        *,
        crop_category: str | None = None,
        season: str | None = None,
        q: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[Sequence[AgriculturalCrop], int]:
        base: Select[tuple[AgriculturalCrop]] = select(AgriculturalCrop).where(
            AgriculturalCrop.is_verified.is_(True)
        )
        if crop_category:
            base = base.where(AgriculturalCrop.crop_category == crop_category)
        if season and season.strip():
            normalized_season = season.strip().lower()
            dialect_name = getattr(self.session, "dialect_name", "postgresql")
            tv_fn = (
                func.jsonb_array_elements_text
                if dialect_name == "postgresql"
                else func.json_each
            )
            season_elem = (
                tv_fn(AgriculturalCrop.primary_seasons).table_valued("value").alias("season_elem")
            )
            base = base.where(
                exists(
                    select(1)
                    .select_from(season_elem)
                    .where(func.lower(season_elem.c.value) == normalized_season)
                )
            )
        if q and q.strip():
            esc = _escape_like(q)
            base = base.where(AgriculturalCrop.common_name_en.ilike(f"%{esc}%", escape="\\"))

        total = await self._count_rows(base)
        stmt = (
            base.options(selectinload(AgriculturalCrop.requirements))
            .order_by(AgriculturalCrop.common_name_en, AgriculturalCrop.crop_code)
            .limit(limit)
            .offset(offset)
        )
        rows = list((await self.session.scalars(stmt)).all())
        return rows, total

    async def list_crop_calendars(
        self,
        *,
        state_code: str,
        district_code: str | None = None,
        season: str | None = None,
        crop_code: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[Sequence[tuple[StateCropCalendar, AgriculturalCrop]], int]:
        base = (
            select(StateCropCalendar, AgriculturalCrop)
            .join(AgriculturalCrop, AgriculturalCrop.id == StateCropCalendar.crop_id)
            .where(StateCropCalendar.state_code == state_code.upper())
        )
        if district_code:
            base = base.where(
                or_(
                    StateCropCalendar.district_code == district_code,
                    StateCropCalendar.district_code.is_(None),
                )
            )
        if season:
            base = base.where(StateCropCalendar.season == season)
        if crop_code:
            base = base.where(AgriculturalCrop.crop_code == crop_code)

        total = await self._count_rows(base)
        stmt = (
            base.order_by(StateCropCalendar.season, AgriculturalCrop.common_name_en)
            .limit(limit)
            .offset(offset)
        )
        result = await self.session.execute(stmt)
        pairs = [(row[0], row[1]) for row in result.all()]
        return pairs, total

    async def list_mandis(
        self,
        *,
        state_code: str | None = None,
        district_code: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[Sequence[MandiMarket], int]:
        base = select(MandiMarket).where(MandiMarket.is_active.is_(True))
        if state_code:
            base = base.where(MandiMarket.state_code == state_code.upper())
        if district_code:
            base = base.where(MandiMarket.district_code == district_code)

        total = await self._count_rows(base)
        stmt = base.order_by(MandiMarket.market_name).limit(limit).offset(offset)
        return list((await self.session.scalars(stmt)).all()), total

    async def list_mandi_prices(
        self,
        *,
        state_code: str | None = None,
        district_code: str | None = None,
        commodity: str | None = None,
        arrival_date: date | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[Sequence[tuple[MandiPriceSnapshot, MandiMarket]], int]:
        base = (
            select(MandiPriceSnapshot, MandiMarket)
            .join(MandiMarket, MandiMarket.id == MandiPriceSnapshot.mandi_id)
            .where(MandiMarket.is_active.is_(True))
        )
        if state_code:
            base = base.where(MandiMarket.state_code == state_code.upper())
        if district_code:
            base = base.where(MandiMarket.district_code == district_code)
        if commodity and commodity.strip():
            esc = _escape_like(commodity)
            base = base.where(
                MandiPriceSnapshot.commodity_raw_name.ilike(f"%{esc}%", escape="\\")
            )
        if arrival_date is not None:
            base = base.where(MandiPriceSnapshot.arrival_date == arrival_date)

        total = await self._count_rows(base)
        stmt = (
            base.order_by(MandiPriceSnapshot.arrival_date.desc(), MandiMarket.market_name)
            .limit(limit)
            .offset(offset)
        )
        result = await self.session.execute(stmt)
        return [(row[0], row[1]) for row in result.all()], total

    async def list_weather(
        self,
        *,
        state_code: str,
        district_code: str,
        subdistrict_code: str | None = None,
    ) -> Sequence[WeatherObservationForecast]:
        stmt = select(WeatherObservationForecast).where(
            WeatherObservationForecast.state_code == state_code.upper(),
            WeatherObservationForecast.district_code == district_code,
        )
        if subdistrict_code:
            stmt = stmt.where(
                or_(
                    WeatherObservationForecast.subdistrict_code == subdistrict_code,
                    WeatherObservationForecast.subdistrict_code.is_(None),
                )
            )
        stmt = stmt.order_by(
            WeatherObservationForecast.forecast_date.asc(),
            WeatherObservationForecast.observed_at.desc(),
        )
        return list((await self.session.scalars(stmt)).all())

    async def list_schemes(
        self,
        *,
        state_code: str | None = None,
        benefit_category: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[Sequence[AgriScheme], int]:
        base = select(AgriScheme).where(AgriScheme.is_active.is_(True))
        if state_code:
            upper_state = state_code.upper()
            base = base.where(
                or_(
                    AgriScheme.scope == "central_all_india",
                    AgriScheme.state_code == upper_state,
                )
            )
        if benefit_category:
            base = base.where(AgriScheme.benefit_category == benefit_category)

        total = await self._count_rows(base)
        stmt = base.order_by(AgriScheme.scope, AgriScheme.title_en).limit(limit).offset(offset)
        return list((await self.session.scalars(stmt)).all()), total
