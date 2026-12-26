"""Commit-free SQLAlchemy repository for Commercial & Industrial Marketplace listings."""

from __future__ import annotations

import uuid
from decimal import Decimal

from sqlalchemy import Select, func, or_, select

from app.core.uow import BaseRepository
from app.modules.commercial.infrastructure.models import CommercialProperty
from app.modules.properties.infrastructure.models import Property


class CommercialMarketplaceRepository(BaseRepository):
    """Repository managing joined Property + CommercialProperty rows."""

    async def get_by_id(
        self, property_id: uuid.UUID, *, for_update: bool = False
    ) -> tuple[Property, CommercialProperty] | None:
        stmt: Select[tuple[Property, CommercialProperty]] = (
            select(Property, CommercialProperty)
            .join(CommercialProperty, CommercialProperty.property_id == Property.id)
            .where(
                Property.id == property_id,
                Property.marketplace_type == "commercial",
                Property.deleted_at.is_(None),
            )
        )
        if for_update:
            stmt = stmt.with_for_update()
        row = (await self.session.execute(stmt)).first()
        return (row[0], row[1]) if row is not None else None

    async def add_commercial_extension(
        self, comm: CommercialProperty
    ) -> CommercialProperty:
        self.session.add(comm)
        await self.session.flush()
        return comm

    async def list_for_owner(
        self, *, owner_user_id: uuid.UUID, limit: int = 50, offset: int = 0
    ) -> tuple[list[tuple[Property, CommercialProperty]], int]:
        base = (
            select(Property, CommercialProperty)
            .join(CommercialProperty, CommercialProperty.property_id == Property.id)
            .where(
                Property.marketplace_type == "commercial",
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
        commercial_category: str | None = None,
        zoning_clu_status: str | None = None,
        min_area_sqm: Decimal | None = None,
        max_area_sqm: Decimal | None = None,
        max_rent_inr: Decimal | None = None,
        min_clear_height_m: Decimal | None = None,
        min_power_kva: Decimal | None = None,
        min_dock_count: int | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[tuple[Property, CommercialProperty]], int]:
        stmt = (
            select(Property, CommercialProperty)
            .join(CommercialProperty, CommercialProperty.property_id == Property.id)
            .where(
                Property.marketplace_type == "commercial",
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
        if commercial_category:
            stmt = stmt.where(CommercialProperty.commercial_category == commercial_category)
        if zoning_clu_status:
            stmt = stmt.where(CommercialProperty.zoning_clu_status == zoning_clu_status)
        if min_area_sqm is not None:
            stmt = stmt.where(Property.canonical_area_sqm >= min_area_sqm)
        if max_area_sqm is not None:
            stmt = stmt.where(Property.canonical_area_sqm <= max_area_sqm)
        if max_rent_inr is not None:
            stmt = stmt.where(Property.expected_rent_inr <= max_rent_inr)
        if min_clear_height_m is not None:
            stmt = stmt.where(CommercialProperty.clear_height_m >= min_clear_height_m)
        if min_power_kva is not None:
            stmt = stmt.where(CommercialProperty.power_load_kva >= min_power_kva)
        if min_dock_count is not None:
            stmt = stmt.where(CommercialProperty.dock_count >= min_dock_count)

        count_stmt = select(func.count()).select_from(stmt.subquery())
        total = int((await self.session.execute(count_stmt)).scalar_one() or 0)
        paged = [
            (r[0], r[1])
            for r in (
                await self.session.execute(
                    stmt.order_by(Property.published_at.desc(), Property.created_at.desc())
                    .limit(limit)
                    .offset(offset)
                )
            ).all()
        ]
        return paged, total
