"""Application services for Pan-India geo hierarchy lookups and land unit conversions."""

from __future__ import annotations

from collections.abc import Callable
from typing import Literal, cast

from sqlalchemy.exc import SQLAlchemyError

from app.core.errors import (
    DomainValidationError,
    ExternalServiceUnavailableError,
    NotFoundError,
)
from app.core.logging import get_logger
from app.core.uow import AsyncUnitOfWork, SqlAlchemyUnitOfWork
from app.modules.properties.application.land_unit_service import LandMeasurementService
from app.modules.properties.domain.geo import validate_india_coordinates
from app.modules.properties.domain.land_units import UnitDefinition
from app.modules.properties.domain.schemas import (
    GeoDistrictItem,
    GeoDistrictListResponse,
    GeoNearbyVillageItem,
    GeoNearbyVillageListResponse,
    GeoStateItem,
    GeoStateListResponse,
    GeoSubdistrictItem,
    GeoSubdistrictListResponse,
    GeoVillageItem,
    GeoVillageListResponse,
    LandUnitConvertRequest,
    LandUnitConvertResponse,
    LandUnitItem,
    LandUnitListResponse,
    LocalAdminTerm,
    LocalityType,
    validate_geo_code_str,
    validate_state_code_str,
)
from app.modules.properties.infrastructure.geo_repository import GeoRepository
from app.modules.properties.infrastructure.models import GeoVillage

logger = get_logger(__name__)


def _to_land_unit_item(defn: UnitDefinition) -> LandUnitItem:
    return LandUnitItem(
        unit_code=defn.unit_code,
        display_name=defn.display_name,
        state_code=defn.state_code,
        district_code=defn.district_code,
        sq_meters_factor=str(defn.sq_meters_factor),
        source_reference=defn.source_reference,
        notes=defn.notes,
    )


def _to_village_item(row: GeoVillage) -> GeoVillageItem:
    return GeoVillageItem(
        village_code=row.village_code,
        subdistrict_code=row.subdistrict_code,
        district_code=row.district_code,
        state_code=row.state_code,
        lgd_code=row.lgd_code,
        locality_type=cast(LocalityType, row.locality_type),
        pincode=row.pincode,
        name_en=row.name_en,
        localized_names_json=dict(row.localized_names_json),
        source_reference=row.source_reference,
    )


class GeoQueryService:
    """Read-only Pan-India LGD geographic lookup service backed by AsyncUnitOfWork."""

    def __init__(
        self,
        *,
        uow_factory: Callable[[], SqlAlchemyUnitOfWork] | None = None,
    ) -> None:
        self._uow_factory = uow_factory or AsyncUnitOfWork

    async def list_states(self, *, active_only: bool = True) -> GeoStateListResponse:
        """Return canonical 28 States + 8 UTs ordered by ISO state_code."""
        try:
            async with self._uow_factory() as uow:
                repo = GeoRepository(uow.repo_session)
                rows = await repo.list_states(active_only=active_only)
                items = [
                    GeoStateItem(
                        state_code=row.state_code,
                        lgd_code=row.lgd_code,
                        entity_type=cast(Literal["state", "union_territory"], row.entity_type),
                        name_en=row.name_en,
                        localized_names_json=dict(row.localized_names_json),
                        source_reference=row.source_reference,
                    )
                    for row in rows
                ]
        except SQLAlchemyError as exc:
            logger.warning("geo_list_states_failed", error=type(exc).__name__)
            raise ExternalServiceUnavailableError(
                "Geographic reference database is temporarily unavailable."
            ) from exc

        return GeoStateListResponse(items=items, total=len(items))

    async def list_districts(self, state_code: str) -> GeoDistrictListResponse:
        """Return active districts for a verified State/UT code."""
        try:
            normalized_state = validate_state_code_str(state_code)
        except ValueError as exc:
            raise DomainValidationError(str(exc)) from exc

        try:
            async with self._uow_factory() as uow:
                repo = GeoRepository(uow.repo_session)
                state = await repo.get_state_by_code(normalized_state)
                if state is None or not state.is_active:
                    raise NotFoundError(f"State or Union Territory '{normalized_state}' not found.")
                rows = await repo.list_active_districts_by_state(normalized_state)
                items = [
                    GeoDistrictItem(
                        district_code=row.district_code,
                        state_code=row.state_code,
                        lgd_code=row.lgd_code,
                        name_en=row.name_en,
                        localized_names_json=dict(row.localized_names_json),
                        agro_climatic_zone=row.agro_climatic_zone,
                        source_reference=row.source_reference,
                    )
                    for row in rows
                ]
        except SQLAlchemyError as exc:
            logger.warning("geo_list_districts_failed", error=type(exc).__name__)
            raise ExternalServiceUnavailableError(
                "Geographic reference database is temporarily unavailable."
            ) from exc

        return GeoDistrictListResponse(state_code=normalized_state, items=items, total=len(items))

    async def list_subdistricts(
        self,
        district_code: str,
        *,
        q: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> GeoSubdistrictListResponse:
        """Return paginated active subdistricts preserving local_admin_term."""
        try:
            normalized_district = validate_geo_code_str(district_code, "district_code")
        except ValueError as exc:
            raise DomainValidationError(str(exc)) from exc

        try:
            async with self._uow_factory() as uow:
                repo = GeoRepository(uow.repo_session)
                district = await repo.get_district_by_code(normalized_district)
                if district is None or not district.is_active:
                    raise NotFoundError(f"District '{normalized_district}' not found.")
                rows, total = await repo.list_subdistricts_paginated(
                    normalized_district,
                    q=q,
                    limit=limit,
                    offset=offset,
                )
                items = [
                    GeoSubdistrictItem(
                        subdistrict_code=row.subdistrict_code,
                        district_code=row.district_code,
                        state_code=row.state_code,
                        lgd_code=row.lgd_code,
                        local_admin_term=cast(LocalAdminTerm, row.local_admin_term),
                        name_en=row.name_en,
                        localized_names_json=dict(row.localized_names_json),
                        source_reference=row.source_reference,
                    )
                    for row in rows
                ]
        except SQLAlchemyError as exc:
            logger.warning("geo_list_subdistricts_failed", error=type(exc).__name__)
            raise ExternalServiceUnavailableError(
                "Geographic reference database is temporarily unavailable."
            ) from exc

        return GeoSubdistrictListResponse(
            district_code=normalized_district,
            items=items,
            total=total,
            limit=limit,
            offset=offset,
        )

    async def list_villages(
        self,
        subdistrict_code: str,
        *,
        q: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> GeoVillageListResponse:
        """Return paginated active villages/towns/wards for a verified subdistrict."""
        try:
            normalized_subdistrict = validate_geo_code_str(subdistrict_code, "subdistrict_code")
        except ValueError as exc:
            raise DomainValidationError(str(exc)) from exc

        try:
            async with self._uow_factory() as uow:
                repo = GeoRepository(uow.repo_session)
                subdistrict = await repo.get_subdistrict_by_code(normalized_subdistrict)
                if subdistrict is None or not subdistrict.is_active:
                    raise NotFoundError(f"Subdistrict '{normalized_subdistrict}' not found.")
                rows, total = await repo.list_villages_paginated(
                    normalized_subdistrict,
                    q=q,
                    limit=limit,
                    offset=offset,
                )
                items = [_to_village_item(row) for row in rows]
        except SQLAlchemyError as exc:
            logger.warning("geo_list_villages_failed", error=type(exc).__name__)
            raise ExternalServiceUnavailableError(
                "Geographic reference database is temporarily unavailable."
            ) from exc

        return GeoVillageListResponse(
            subdistrict_code=normalized_subdistrict,
            items=items,
            total=total,
            limit=limit,
            offset=offset,
        )

    async def find_nearby_villages(
        self,
        *,
        lat: float,
        lon: float,
        radius_km: float = 10.0,
        limit: int = 20,
    ) -> GeoNearbyVillageListResponse:
        """Search Pan-India villages within radius_km via PostGIS ST_DWithin."""
        if not validate_india_coordinates(lat, lon):
            raise DomainValidationError(
                "Coordinates must fall within India WGS84 bounds (lat 6..38, lon 68..98)."
            )
        if not (0.5 <= radius_km <= 50.0):
            raise DomainValidationError("radius_km must be between 0.5 and 50.0.")
        if not (1 <= limit <= 20):
            raise DomainValidationError("limit must be between 1 and 20.")

        try:
            async with self._uow_factory() as uow:
                repo = GeoRepository(uow.repo_session)
                hits = await repo.find_villages_within_radius(
                    lat=lat,
                    lon=lon,
                    radius_meters=radius_km * 1000.0,
                    limit=limit,
                )
                items = [
                    GeoNearbyVillageItem(
                        **_to_village_item(village).model_dump(),
                        distance_meters=round(distance_m, 2),
                    )
                    for village, distance_m in hits
                ]
        except SQLAlchemyError as exc:
            logger.warning("geo_nearby_villages_failed", error=type(exc).__name__)
            raise ExternalServiceUnavailableError(
                "Spatial geographic search is temporarily unavailable."
            ) from exc

        return GeoNearbyVillageListResponse(
            lat=lat,
            lon=lon,
            radius_km=radius_km,
            items=items,
            total=len(items),
        )


class LandUnitQueryService:
    """DB-backed regional Indian land unit listing & exact Decimal conversion service."""

    def __init__(
        self,
        *,
        uow_factory: Callable[[], SqlAlchemyUnitOfWork] | None = None,
    ) -> None:
        self._uow_factory = uow_factory or AsyncUnitOfWork

    async def list_units(
        self,
        *,
        state_code: str | None = None,
        district_code: str | None = None,
    ) -> LandUnitListResponse:
        """List active effective land units for optional state/district scope."""
        norm_state: str | None = None
        norm_district: str | None = None
        try:
            if state_code is not None and state_code.strip():
                norm_state = validate_state_code_str(state_code)
            if district_code is not None and district_code.strip():
                norm_district = validate_geo_code_str(district_code, "district_code")
        except ValueError as exc:
            raise DomainValidationError(str(exc)) from exc

        if norm_district is not None and norm_state is None:
            raise DomainValidationError(
                "district_code requires state_code when querying regional land units."
            )

        try:
            async with self._uow_factory() as uow:
                measurement_service = LandMeasurementService(uow)
                definitions = await measurement_service.list_supported_units(
                    state_code=norm_state,
                    district_code=norm_district,
                )
        except SQLAlchemyError as exc:
            logger.warning("land_units_list_failed", error=type(exc).__name__)
            raise ExternalServiceUnavailableError(
                "Land measurement reference database is temporarily unavailable."
            ) from exc

        items = [_to_land_unit_item(defn) for defn in definitions]
        return LandUnitListResponse(
            state_code=norm_state,
            district_code=norm_district,
            items=items,
            total=len(items),
        )

    async def convert_units(self, payload: LandUnitConvertRequest) -> LandUnitConvertResponse:
        """Convert area between resolved land units using exact persisted DB factors."""
        try:
            async with self._uow_factory() as uow:
                measurement_service = LandMeasurementService(uow)
                result = await measurement_service.convert(
                    payload.value,
                    payload.from_unit,
                    payload.to_unit,
                    state_code=payload.state_code,
                    district_code=payload.district_code,
                    precision=payload.precision,
                )
        except SQLAlchemyError as exc:
            logger.warning("land_units_convert_failed", error=type(exc).__name__)
            raise ExternalServiceUnavailableError(
                "Land measurement reference database is temporarily unavailable."
            ) from exc

        return LandUnitConvertResponse(
            input_value=str(result.input_value),
            output_value=str(result.output_value),
            canonical_sq_meters=str(result.canonical_sq_meters),
            from_unit=_to_land_unit_item(result.from_unit),
            to_unit=_to_land_unit_item(result.to_unit),
        )


_geo_query_service = GeoQueryService()
_land_unit_query_service = LandUnitQueryService()


def get_geo_service_dep() -> GeoQueryService:
    """FastAPI dependency returning shared GeoQueryService."""
    return _geo_query_service


def get_land_unit_service_dep() -> LandUnitQueryService:
    """FastAPI dependency returning shared LandUnitQueryService."""
    return _land_unit_query_service
