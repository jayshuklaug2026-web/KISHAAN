"""Pydantic v2 response schemas and provenance status types for Agricultural Reference API."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field

DataStatus = Literal["available", "stale", "unavailable"]


class CropRequirementDTO(BaseModel):
    """Agronomic soil, temperature, and rainfall tolerances for a crop."""

    id: uuid.UUID
    ph_min: Decimal | None = None
    ph_max: Decimal | None = None
    temp_min_c: Decimal | None = None
    temp_max_c: Decimal | None = None
    rainfall_min_mm: Decimal | None = None
    rainfall_max_mm: Decimal | None = None
    preferred_soil_textures: list[str]
    water_intensity: str
    source_reference: str


class AgriculturalCropItem(BaseModel):
    """ICAR-aligned agricultural crop catalog record."""

    id: uuid.UUID
    crop_code: str
    common_name_en: str
    localized_names_json: dict[str, str]
    crop_category: str
    primary_seasons: list[str]
    data_source: str
    source_reference: str
    is_verified: bool
    requirements: list[CropRequirementDTO] = Field(default_factory=list)


class AgriculturalCropListResponse(BaseModel):
    """Provenance-annotated crop catalog response."""

    data_status: DataStatus
    message: str
    items: list[AgriculturalCropItem]
    total: int
    limit: int
    offset: int


class CropCalendarItem(BaseModel):
    """State/district sowing & harvesting window preserving wrap-around Rabi seasons."""

    id: uuid.UUID
    crop_id: uuid.UUID
    crop_code: str
    crop_name_en: str
    state_code: str
    district_code: str | None = None
    season: str
    sowing_start_month: int
    sowing_end_month: int
    harvest_start_month: int
    harvest_end_month: int
    soil_notes: str | None = None
    source_reference: str


class CropCalendarListResponse(BaseModel):
    """Provenance-annotated state crop calendar response."""

    data_status: DataStatus
    state_code: str
    message: str
    items: list[CropCalendarItem]
    total: int
    limit: int
    offset: int


class MandiMarketItem(BaseModel):
    """Verified APMC / eNAM regulated mandi market entry."""

    id: uuid.UUID
    state_code: str
    district_code: str
    apmc_code: str
    market_name: str
    data_source: str
    source_reference: str


class MandiMarketListResponse(BaseModel):
    """Provenance-annotated regulated mandi market list."""

    data_status: DataStatus
    message: str
    items: list[MandiMarketItem]
    total: int
    limit: int
    offset: int


class MandiPriceSnapshotItem(BaseModel):
    """Verified daily APMC / eNAM mandi commodity price snapshot."""

    id: uuid.UUID
    mandi_id: uuid.UUID
    market_name: str
    state_code: str
    district_code: str
    crop_id: uuid.UUID | None = None
    commodity_raw_name: str
    variety: str | None = None
    arrival_date: date
    min_price_inr_quintal: Decimal
    modal_price_inr_quintal: Decimal
    max_price_inr_quintal: Decimal
    data_source: str
    source_reference: str
    ingested_at: datetime


class MandiPriceListResponse(BaseModel):
    """Provenance-annotated mandi price response (never returns fabricated rates)."""

    data_status: DataStatus
    message: str
    items: list[MandiPriceSnapshotItem]
    total: int
    limit: int
    offset: int


class WeatherObservationItem(BaseModel):
    """District/subdistrict meteorological observation or forecast with explicit freshness."""

    id: uuid.UUID
    state_code: str
    district_code: str
    subdistrict_code: str | None = None
    forecast_date: date
    provider: str
    temp_min_c: Decimal | None = None
    temp_max_c: Decimal | None = None
    rainfall_mm: Decimal | None = None
    humidity_pct: Decimal | None = None
    wind_kmph: Decimal | None = None
    advisory_flags_json: dict[str, Any]
    source_reference: str
    observed_at: datetime
    valid_until: datetime


class WeatherResponse(BaseModel):
    """Provenance-annotated weather response (`available`, `stale`, or `unavailable`)."""

    data_status: DataStatus
    state_code: str
    district_code: str
    message: str
    items: list[WeatherObservationItem]
    total: int


class AgriSchemeItem(BaseModel):
    """Government central/state agricultural welfare scheme referencing official portal."""

    id: uuid.UUID
    scheme_code: str
    scope: str
    state_code: str | None = None
    title_en: str
    localized_titles_json: dict[str, str]
    summary_en: str
    localized_summaries_json: dict[str, str]
    benefit_category: str
    eligibility_criteria_json: dict[str, Any]
    official_portal_url: str
    last_verified_at: datetime | None = None


class AgriSchemeListResponse(BaseModel):
    """Provenance-annotated agricultural schemes response with eligibility disclaimer."""

    data_status: DataStatus
    disclaimer: str = (
        "Indicative public scheme summary only. Verify current eligibility and apply strictly "
        "through the linked official government portal."
    )
    message: str
    items: list[AgriSchemeItem]
    total: int
    limit: int
    offset: int
