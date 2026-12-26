"""Pydantic v2 schemas for Commercial & Industrial Land Marketplace."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.modules.properties.domain.listing_schemas import (
    ListingGeoValidationMixin,
    ListingStatus,
    ModerationStatus,
    PropertyMediaItem,
    RentPeriod,
    VerificationTier,
)

CommercialCategory = Literal[
    "warehouse",
    "dark_store",
    "retail_outlet",
    "industrial_plot",
    "factory_premises",
    "logistics_facility",
    "cold_storage",
]

ZoningCluStatus = Literal[
    "industrial",
    "commercial",
    "logistics",
    "mixed_use",
    "pending_clu",
]


class CommercialListingCreateRequest(ListingGeoValidationMixin):
    """Create a commercial or industrial listing (separate from agricultural rules)."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=4, max_length=180)
    description: str = Field(default="", max_length=4000)
    commercial_category: CommercialCategory
    entered_area_value: Decimal = Field(gt=Decimal("0"))
    entered_area_unit: str = Field(min_length=1, max_length=40)
    expected_rent_inr: Decimal = Field(ge=Decimal("0"))
    rent_period: RentPeriod = "monthly"
    lease_duration_min_months: int = Field(default=12, ge=1, le=360)
    lease_duration_max_months: int = Field(default=120, ge=1, le=360)
    built_up_area_sqm: Decimal | None = Field(default=None, gt=Decimal("0"))
    clear_height_m: Decimal | None = Field(default=None, gt=Decimal("0"), le=Decimal("100"))
    floor_load_ton_sqm: Decimal | None = Field(default=None, gt=Decimal("0"), le=Decimal("100"))
    dock_count: int | None = Field(default=None, ge=0, le=500)
    power_load_kva: Decimal | None = Field(default=None, ge=Decimal("0"))
    zoning_clu_status: ZoningCluStatus = "pending_clu"
    road_access_width_m: Decimal | None = Field(default=None, gt=Decimal("0"), le=Decimal("200"))
    highway_proximity_km: Decimal | None = Field(default=None, ge=Decimal("0"), le=Decimal("500"))
    compliance_notes: str | None = Field(default=None, max_length=500)
    publish_now: bool = False

    @field_validator("title")
    @classmethod
    def clean_title(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 4:
            raise ValueError("Title must be at least 4 non-whitespace characters.")
        return cleaned

    @model_validator(mode="after")
    def check_lease_bounds(self) -> CommercialListingCreateRequest:
        if self.lease_duration_max_months < self.lease_duration_min_months:
            raise ValueError("lease_duration_max_months must be >= lease_duration_min_months.")
        return self


class CommercialListingUpdateRequest(BaseModel):
    """Partial update for an existing commercial/industrial property listing."""

    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=4, max_length=180)
    description: str | None = Field(default=None, max_length=4000)
    commercial_category: CommercialCategory | None = None
    state_code: str | None = Field(default=None, min_length=2, max_length=10)
    district_code: str | None = Field(default=None, max_length=32)
    subdistrict_code: str | None = Field(default=None, max_length=32)
    village_code: str | None = Field(default=None, max_length=32)
    locality_text: str | None = Field(default=None, min_length=2, max_length=200)
    pincode: str | None = Field(default=None, max_length=6)
    entered_area_value: Decimal | None = Field(default=None, gt=Decimal("0"))
    entered_area_unit: str | None = Field(default=None, min_length=1, max_length=40)
    expected_rent_inr: Decimal | None = Field(default=None, ge=Decimal("0"))
    rent_period: RentPeriod | None = None
    lease_duration_min_months: int | None = Field(default=None, ge=1, le=360)
    lease_duration_max_months: int | None = Field(default=None, ge=1, le=360)
    built_up_area_sqm: Decimal | None = Field(default=None, gt=Decimal("0"))
    clear_height_m: Decimal | None = Field(default=None, gt=Decimal("0"), le=Decimal("100"))
    floor_load_ton_sqm: Decimal | None = Field(default=None, gt=Decimal("0"), le=Decimal("100"))
    dock_count: int | None = Field(default=None, ge=0, le=500)
    power_load_kva: Decimal | None = Field(default=None, ge=Decimal("0"))
    zoning_clu_status: ZoningCluStatus | None = None
    road_access_width_m: Decimal | None = Field(default=None, gt=Decimal("0"), le=Decimal("200"))
    highway_proximity_km: Decimal | None = Field(default=None, ge=Decimal("0"), le=Decimal("500"))
    compliance_notes: str | None = Field(default=None, max_length=500)


class CommercialListingResponse(BaseModel):
    """Commercial/industrial property response DTO."""

    id: uuid.UUID
    owner_user_id: uuid.UUID
    marketplace_type: Literal["commercial"] = "commercial"
    title: str
    description: str
    status: ListingStatus
    moderation_status: ModerationStatus
    moderation_notes: str | None = None
    verification_tier: VerificationTier
    commercial_category: CommercialCategory
    state_code: str
    district_code: str | None = None
    subdistrict_code: str | None = None
    village_code: str | None = None
    locality_text: str
    pincode: str | None = None
    entered_area_value: str
    entered_area_unit: str
    canonical_area_sqm: str
    expected_rent_inr: str
    rent_period: RentPeriod
    lease_duration_min_months: int
    lease_duration_max_months: int
    built_up_area_sqm: str | None = None
    clear_height_m: str | None = None
    floor_load_ton_sqm: str | None = None
    dock_count: int | None = None
    power_load_kva: str | None = None
    zoning_clu_status: ZoningCluStatus
    road_access_width_m: str | None = None
    highway_proximity_km: str | None = None
    compliance_notes: str | None = None
    media: list[PropertyMediaItem]
    published_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class CommercialListingListResponse(BaseModel):
    """Paginated commercial listing search response."""

    items: list[CommercialListingResponse]
    total: int
    limit: int
    offset: int
