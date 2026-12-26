"""Pydantic v2 schemas for Agricultural Land Marketplace CRUD, search, and compare."""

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

WaterAvailability = Literal["abundant", "seasonal", "limited", "rainfed"]
IrrigationSource = Literal[
    "borewell", "canal", "drip", "sprinkler", "river_pond", "rainfed", "open_well"
]


class AgriListingCreateRequest(ListingGeoValidationMixin):
    """Create a new agricultural land listing owned by the authenticated landowner."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=4, max_length=180)
    description: str = Field(default="", max_length=4000)
    entered_area_value: Decimal = Field(gt=Decimal("0"))
    entered_area_unit: str = Field(min_length=1, max_length=40)
    expected_rent_inr: Decimal = Field(ge=Decimal("0"))
    rent_period: RentPeriod = "annual"
    lease_duration_min_months: int = Field(default=12, ge=1, le=360)
    lease_duration_max_months: int = Field(default=60, ge=1, le=360)
    water_availability: WaterAvailability = "seasonal"
    irrigation_sources: list[IrrigationSource] = Field(default_factory=list, max_length=7)
    water_notes: str | None = Field(default=None, max_length=500)
    soil_type: str | None = Field(default=None, max_length=80)
    soil_verified: bool = False
    soil_ph: Decimal | None = Field(default=None, ge=Decimal("0"), le=Decimal("14"))
    soil_notes: str | None = Field(default=None, max_length=500)
    suitable_crops: list[str] = Field(default_factory=list, max_length=12)
    soil_health_card_asset_id: uuid.UUID | None = None
    publish_now: bool = False

    @field_validator("title")
    @classmethod
    def clean_title(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 4:
            raise ValueError("Title must be at least 4 non-whitespace characters.")
        return cleaned

    @field_validator("suitable_crops")
    @classmethod
    def clean_crops(cls, value: list[str]) -> list[str]:
        return [item.strip() for item in value if item.strip()][:12]

    @model_validator(mode="after")
    def check_lease_bounds(self) -> AgriListingCreateRequest:
        if self.lease_duration_max_months < self.lease_duration_min_months:
            raise ValueError("lease_duration_max_months must be >= lease_duration_min_months.")
        return self


class AgriListingUpdateRequest(BaseModel):
    """Partial update for an existing landowner agricultural listing."""

    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=4, max_length=180)
    description: str | None = Field(default=None, max_length=4000)
    state_code: str | None = Field(default=None, min_length=2, max_length=10)
    district_code: str | None = Field(default=None, max_length=32)
    subdistrict_code: str | None = Field(default=None, max_length=32)
    village_code: str | None = Field(default=None, max_length=32)
    locality_text: str | None = Field(default=None, min_length=2, max_length=200)
    pincode: str | None = Field(default=None, max_length=6)
    latitude: Decimal | None = None
    longitude: Decimal | None = None
    entered_area_value: Decimal | None = Field(default=None, gt=Decimal("0"))
    entered_area_unit: str | None = Field(default=None, min_length=1, max_length=40)
    expected_rent_inr: Decimal | None = Field(default=None, ge=Decimal("0"))
    rent_period: RentPeriod | None = None
    lease_duration_min_months: int | None = Field(default=None, ge=1, le=360)
    lease_duration_max_months: int | None = Field(default=None, ge=1, le=360)
    water_availability: WaterAvailability | None = None
    irrigation_sources: list[IrrigationSource] | None = Field(default=None, max_length=7)
    water_notes: str | None = Field(default=None, max_length=500)
    soil_type: str | None = Field(default=None, max_length=80)
    soil_verified: bool | None = None
    soil_ph: Decimal | None = Field(default=None, ge=Decimal("0"), le=Decimal("14"))
    soil_notes: str | None = Field(default=None, max_length=500)
    suitable_crops: list[str] | None = Field(default=None, max_length=12)
    soil_health_card_asset_id: uuid.UUID | None = None


class AgriListingResponse(BaseModel):
    """Agricultural listing representation returned for browse, detail, and owner views."""

    id: uuid.UUID
    owner_user_id: uuid.UUID
    marketplace_type: Literal["agricultural"] = "agricultural"
    title: str
    description: str
    status: ListingStatus
    moderation_status: ModerationStatus
    moderation_notes: str | None = None
    verification_tier: VerificationTier
    state_code: str
    district_code: str | None = None
    subdistrict_code: str | None = None
    village_code: str | None = None
    locality_text: str
    pincode: str | None = None
    latitude: Decimal | None = None
    longitude: Decimal | None = None
    entered_area_value: str
    entered_area_unit: str
    canonical_area_sqm: str
    expected_rent_inr: str
    rent_period: RentPeriod
    lease_duration_min_months: int
    lease_duration_max_months: int
    water_availability: WaterAvailability
    irrigation_sources: list[str]
    water_notes: str | None = None
    soil_type: str | None = None
    soil_verified: bool
    soil_ph: str | None = None
    soil_notes: str | None = None
    suitable_crops: list[str]
    soil_health_card_asset_id: uuid.UUID | None = None
    media: list[PropertyMediaItem]
    published_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class AgriListingListResponse(BaseModel):
    """Paginated agricultural listing search/browse response."""

    items: list[AgriListingResponse]
    total: int
    limit: int
    offset: int


class AgriListingCompareResponse(BaseModel):
    """Side-by-side comparison of up to 4 published agricultural listings."""

    items: list[AgriListingResponse]
    total: int
