"""Application service executing DB-backed state/district land conversions."""

from __future__ import annotations

from app.core.uow import AbstractUnitOfWork
from app.modules.properties.domain.land_units import (
    ConversionResult,
    DecimalInput,
    LandUnitRegistry,
    UnitDefinition,
)
from app.modules.properties.infrastructure.land_unit_repository import LandUnitRepository


class LandMeasurementService:
    """Loads persisted state/district units inside a UoW and converts accurately."""

    def __init__(self, uow: AbstractUnitOfWork) -> None:
        self._uow = uow

    async def load_registry(self) -> LandUnitRegistry:
        """Build a LandUnitRegistry strictly from active persisted DB rows."""
        repo = LandUnitRepository(self._uow.repo_session)
        definitions = await repo.list_active_definitions()
        return LandUnitRegistry(definitions)

    async def convert(
        self,
        value: DecimalInput,
        from_unit: str,
        to_unit: str,
        *,
        state_code: str | None = None,
        district_code: str | None = None,
        precision: int = 6,
    ) -> ConversionResult:
        """Convert between registered land units using persisted DB factors."""
        registry = await self.load_registry()
        return registry.convert(
            value,
            from_unit,
            to_unit,
            state_code=state_code,
            district_code=district_code,
            precision=precision,
        )

    async def list_supported_units(
        self, *, state_code: str | None = None, district_code: str | None = None
    ) -> tuple[UnitDefinition, ...]:
        """List active effective unit definitions for the given jurisdiction."""
        registry = await self.load_registry()
        return tuple(
            registry.list_supported_units(state_code=state_code, district_code=district_code)
        )
