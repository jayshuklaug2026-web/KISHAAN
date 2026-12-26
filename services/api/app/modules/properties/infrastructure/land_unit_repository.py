"""SQLAlchemy repository for state/district land_measurements (commit-free)."""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import select

from app.core.uow import BaseRepository
from app.modules.properties.domain.land_units import UnitDefinition
from app.modules.properties.infrastructure.models import LandMeasurement


class LandUnitRepository(BaseRepository):
    """Repository exposing authoritative persisted Indian land unit rules."""

    async def list_active_definitions(self) -> Sequence[UnitDefinition]:
        stmt = (
            select(LandMeasurement)
            .where(LandMeasurement.is_active.is_(True))
            .order_by(LandMeasurement.unit_code, LandMeasurement.state_code)
        )
        rows = (await self.session.scalars(stmt)).all()
        return [
            UnitDefinition(
                unit_code=row.unit_code,
                display_name=row.display_name,
                sq_meters_factor=row.sq_meters_factor,
                source_reference=row.source_reference,
                state_code=row.state_code,
                district_code=row.district_code,
                notes=row.notes,
                is_active=row.is_active,
            )
            for row in rows
        ]

    async def add_definition(self, record: LandMeasurement) -> LandMeasurement:
        self.session.add(record)
        await self.session.flush([record])
        return record
