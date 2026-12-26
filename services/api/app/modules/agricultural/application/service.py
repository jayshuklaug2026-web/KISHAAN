"""Application service for provenance-strict Pan-India Agricultural Reference queries."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta

from sqlalchemy.exc import SQLAlchemyError

from app.core.errors import ExternalServiceUnavailableError, NotFoundError
from app.core.logging import get_logger
from app.core.uow import AsyncUnitOfWork, SqlAlchemyUnitOfWork
from app.modules.agricultural.domain.schemas import (
    AgriculturalCropItem,
    AgriculturalCropListResponse,
    AgriSchemeItem,
    AgriSchemeListResponse,
    CropCalendarItem,
    CropCalendarListResponse,
    CropRequirementDTO,
    DataStatus,
    MandiMarketItem,
    MandiMarketListResponse,
    MandiPriceListResponse,
    MandiPriceSnapshotItem,
    WeatherObservationItem,
    WeatherResponse,
)
from app.modules.agricultural.infrastructure.repository import AgriculturalRepository

logger = get_logger(__name__)


def _ensure_utc(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


class AgriculturalReferenceService:
    """Read-only agricultural intelligence service returning honest availability states."""

    def __init__(
        self,
        *,
        uow_factory: Callable[[], SqlAlchemyUnitOfWork] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._uow_factory = uow_factory or AsyncUnitOfWork
        self._clock = clock or (lambda: datetime.now(UTC))

    async def list_crops(
        self,
        *,
        crop_category: str | None = None,
        season: str | None = None,
        q: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> AgriculturalCropListResponse:
        try:
            async with self._uow_factory() as uow:
                repo = AgriculturalRepository(uow.repo_session)
                rows, total = await repo.list_crops(
                    crop_category=crop_category,
                    season=season,
                    q=q,
                    limit=limit,
                    offset=offset,
                )
                items = [
                    AgriculturalCropItem(
                        id=row.id,
                        crop_code=row.crop_code,
                        common_name_en=row.common_name_en,
                        localized_names_json=dict(row.localized_names_json),
                        crop_category=row.crop_category,
                        primary_seasons=list(row.primary_seasons),
                        data_source=row.data_source,
                        source_reference=row.source_reference,
                        is_verified=row.is_verified,
                        requirements=[
                            CropRequirementDTO(
                                id=req.id,
                                ph_min=req.ph_min,
                                ph_max=req.ph_max,
                                temp_min_c=req.temp_min_c,
                                temp_max_c=req.temp_max_c,
                                rainfall_min_mm=req.rainfall_min_mm,
                                rainfall_max_mm=req.rainfall_max_mm,
                                preferred_soil_textures=list(req.preferred_soil_textures),
                                water_intensity=req.water_intensity,
                                source_reference=req.source_reference,
                            )
                            for req in row.requirements
                        ],
                    )
                    for row in rows
                ]
        except SQLAlchemyError as exc:
            logger.warning("agri_list_crops_failed", error=type(exc).__name__)
            raise ExternalServiceUnavailableError(
                "Agricultural crop reference store is temporarily unavailable."
            ) from exc

        status: DataStatus = "available" if (items or total > 0) else "unavailable"
        if items:
            msg = f"Loaded {len(items)} verified ICAR-aligned crop catalog records."
        elif total > 0:
            msg = f"0 crop catalog records on this page ({total} matching records overall)."
        else:
            msg = "Official ICAR crop taxonomy dataset has not been ingested yet."
        return AgriculturalCropListResponse(
            data_status=status,
            message=msg,
            items=items,
            total=total,
            limit=limit,
            offset=offset,
        )

    async def list_crop_calendars(
        self,
        *,
        state_code: str,
        district_code: str | None = None,
        season: str | None = None,
        crop_code: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> CropCalendarListResponse:
        normalized_state = state_code.strip().upper()
        try:
            async with self._uow_factory() as uow:
                repo = AgriculturalRepository(uow.repo_session)
                if not await repo.state_exists(normalized_state):
                    raise NotFoundError(f"Unknown Indian state/UT code: '{normalized_state}'.")
                pairs, total = await repo.list_crop_calendars(
                    state_code=normalized_state,
                    district_code=district_code,
                    season=season,
                    crop_code=crop_code,
                    limit=limit,
                    offset=offset,
                )
                items = [
                    CropCalendarItem(
                        id=cal.id,
                        crop_id=crop.id,
                        crop_code=crop.crop_code,
                        crop_name_en=crop.common_name_en,
                        state_code=cal.state_code,
                        district_code=cal.district_code,
                        season=cal.season,
                        sowing_start_month=cal.sowing_start_month,
                        sowing_end_month=cal.sowing_end_month,
                        harvest_start_month=cal.harvest_start_month,
                        harvest_end_month=cal.harvest_end_month,
                        soil_notes=cal.soil_notes,
                        source_reference=cal.source_reference,
                    )
                    for cal, crop in pairs
                ]
        except NotFoundError:
            raise
        except SQLAlchemyError as exc:
            logger.warning("agri_list_calendars_failed", error=type(exc).__name__)
            raise ExternalServiceUnavailableError(
                "Agricultural crop calendar store is temporarily unavailable."
            ) from exc

        status: DataStatus = "available" if items else "unavailable"
        msg = (
            f"Verified crop calendars returned for {normalized_state}."
            if items
            else f"No verified crop calendar data ingested for {normalized_state} yet."
        )
        return CropCalendarListResponse(
            data_status=status,
            state_code=normalized_state,
            message=msg,
            items=items,
            total=total,
            limit=limit,
            offset=offset,
        )

    async def list_mandis(
        self,
        *,
        state_code: str | None = None,
        district_code: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> MandiMarketListResponse:
        try:
            async with self._uow_factory() as uow:
                repo = AgriculturalRepository(uow.repo_session)
                rows, total = await repo.list_mandis(
                    state_code=state_code,
                    district_code=district_code,
                    limit=limit,
                    offset=offset,
                )
                items = [
                    MandiMarketItem(
                        id=row.id,
                        state_code=row.state_code,
                        district_code=row.district_code,
                        apmc_code=row.apmc_code,
                        market_name=row.market_name,
                        data_source=row.data_source,
                        source_reference=row.source_reference,
                    )
                    for row in rows
                ]
        except SQLAlchemyError as exc:
            logger.warning("agri_list_mandis_failed", error=type(exc).__name__)
            raise ExternalServiceUnavailableError(
                "Agricultural mandi directory is temporarily unavailable."
            ) from exc

        status: DataStatus = "available" if items else "unavailable"
        msg = (
            f"Loaded {len(items)} regulated APMC/eNAM mandi markets."
            if items
            else "No verified APMC/eNAM mandi market directory records ingested yet."
        )
        return MandiMarketListResponse(
            data_status=status,
            message=msg,
            items=items,
            total=total,
            limit=limit,
            offset=offset,
        )

    async def list_mandi_prices(
        self,
        *,
        state_code: str | None = None,
        district_code: str | None = None,
        commodity: str | None = None,
        arrival_date: date | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> MandiPriceListResponse:
        try:
            async with self._uow_factory() as uow:
                repo = AgriculturalRepository(uow.repo_session)
                pairs, total = await repo.list_mandi_prices(
                    state_code=state_code,
                    district_code=district_code,
                    commodity=commodity,
                    arrival_date=arrival_date,
                    limit=limit,
                    offset=offset,
                )
                items = [
                    MandiPriceSnapshotItem(
                        id=snap.id,
                        mandi_id=mandi.id,
                        market_name=mandi.market_name,
                        state_code=mandi.state_code,
                        district_code=mandi.district_code,
                        crop_id=snap.crop_id,
                        commodity_raw_name=snap.commodity_raw_name,
                        variety=snap.variety,
                        arrival_date=snap.arrival_date,
                        min_price_inr_quintal=snap.min_price_inr_quintal,
                        modal_price_inr_quintal=snap.modal_price_inr_quintal,
                        max_price_inr_quintal=snap.max_price_inr_quintal,
                        data_source=snap.data_source,
                        source_reference=snap.source_reference,
                        ingested_at=snap.ingested_at,
                    )
                    for snap, mandi in pairs
                ]
        except SQLAlchemyError as exc:
            logger.warning("agri_list_mandi_prices_failed", error=type(exc).__name__)
            raise ExternalServiceUnavailableError(
                "Mandi price snapshot store is temporarily unavailable."
            ) from exc

        now = self._clock()
        if not items:
            status: DataStatus = "unavailable"
            msg = "No verified eNAM/Agmarknet mandi price snapshots exist for this query yet."
        else:
            newest = max(_ensure_utc(item.ingested_at) for item in items)
            if newest < now - timedelta(days=7):
                status = "stale"
                msg = "Returned historical mandi snapshots older than 7 days (marked stale)."
            else:
                status = "available"
                msg = f"Loaded {len(items)} verified mandi price snapshots."
        return MandiPriceListResponse(
            data_status=status,
            message=msg,
            items=items,
            total=total,
            limit=limit,
            offset=offset,
        )

    async def list_weather(
        self,
        *,
        state_code: str,
        district_code: str,
        subdistrict_code: str | None = None,
    ) -> WeatherResponse:
        normalized_state = state_code.strip().upper()
        try:
            async with self._uow_factory() as uow:
                repo = AgriculturalRepository(uow.repo_session)
                rows = await repo.list_weather(
                    state_code=normalized_state,
                    district_code=district_code,
                    subdistrict_code=subdistrict_code,
                )
                items = [
                    WeatherObservationItem(
                        id=row.id,
                        state_code=row.state_code,
                        district_code=row.district_code,
                        subdistrict_code=row.subdistrict_code,
                        forecast_date=row.forecast_date,
                        provider=row.provider,
                        temp_min_c=row.temp_min_c,
                        temp_max_c=row.temp_max_c,
                        rainfall_mm=row.rainfall_mm,
                        humidity_pct=row.humidity_pct,
                        wind_kmph=row.wind_kmph,
                        advisory_flags_json=dict(row.advisory_flags_json),
                        source_reference=row.source_reference,
                        observed_at=row.observed_at,
                        valid_until=row.valid_until,
                    )
                    for row in rows
                ]
        except SQLAlchemyError as exc:
            logger.warning("agri_list_weather_failed", error=type(exc).__name__)
            raise ExternalServiceUnavailableError(
                "Agricultural weather reference store is temporarily unavailable."
            ) from exc

        now = self._clock()
        if not items:
            status: DataStatus = "unavailable"
            msg = "No verified IMD/meteorological weather observations exist for this district yet."
        elif all(_ensure_utc(item.valid_until) < now for item in items):
            status = "stale"
            msg = "Returned weather records have passed valid_until freshness threshold (stale)."
        else:
            status = "available"
            msg = f"Loaded {len(items)} verified district weather observations."
        return WeatherResponse(
            data_status=status,
            state_code=normalized_state,
            district_code=district_code,
            message=msg,
            items=items,
            total=len(items),
        )

    async def list_schemes(
        self,
        *,
        state_code: str | None = None,
        benefit_category: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> AgriSchemeListResponse:
        try:
            async with self._uow_factory() as uow:
                repo = AgriculturalRepository(uow.repo_session)
                rows, total = await repo.list_schemes(
                    state_code=state_code,
                    benefit_category=benefit_category,
                    limit=limit,
                    offset=offset,
                )
                items = [
                    AgriSchemeItem(
                        id=row.id,
                        scheme_code=row.scheme_code,
                        scope=row.scope,
                        state_code=row.state_code,
                        title_en=row.title_en,
                        localized_titles_json=dict(row.localized_titles_json),
                        summary_en=row.summary_en,
                        localized_summaries_json=dict(row.localized_summaries_json),
                        benefit_category=row.benefit_category,
                        eligibility_criteria_json=dict(row.eligibility_criteria_json),
                        official_portal_url=row.official_portal_url,
                        last_verified_at=row.last_verified_at,
                    )
                    for row in rows
                ]
        except SQLAlchemyError as exc:
            logger.warning("agri_list_schemes_failed", error=type(exc).__name__)
            raise ExternalServiceUnavailableError(
                "Agricultural schemes registry is temporarily unavailable."
            ) from exc

        status: DataStatus = "available" if items else "unavailable"
        msg = (
            f"Loaded {len(items)} verified government agricultural scheme records."
            if items
            else "No verified Central or State agricultural welfare scheme records ingested yet."
        )
        return AgriSchemeListResponse(
            data_status=status,
            message=msg,
            items=items,
            total=total,
            limit=limit,
            offset=offset,
        )


def get_agri_service_dep() -> AgriculturalReferenceService:
    """FastAPI dependency provider for AgriculturalReferenceService."""
    return AgriculturalReferenceService()
