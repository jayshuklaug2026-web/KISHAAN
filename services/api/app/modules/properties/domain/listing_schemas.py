"""Shared Pydantic schemas for properties, saved listings, and media attachments."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.modules.properties.domain.geo import INDIA_PINCODE_PATTERN, validate_india_coordinates

RentPeriod = Literal["monthly", "seasonal", "annual"]
ListingStatus = Literal["draft", "published", "paused", "archived"]
ModerationStatus = Literal["pending_review", "approved", "flagged", "rejected"]
VerificationTier = Literal["self_declared", "document_submitted", "verified"]
MediaRole = Literal["photo", "soil_card", "land_document", "commercial_doc"]


def validate_optional_india_pincode(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if INDIA_PINCODE_PATTERN.match(cleaned) is None:
        raise ValueError("PIN code must be a valid 6-digit Indian postal code.")
    return cleaned


def validate_optional_lat_lon(
    latitude: Decimal | None, longitude: Decimal | None
) -> tuple[Decimal | None, Decimal | None]:
    if latitude is None and longitude is None:
        return None, None
    if latitude is None or longitude is None:
        raise ValueError("Both latitude and longitude must be provided together.")
    if not validate_india_coordinates(float(latitude), float(longitude)):
        raise ValueError("Coordinates must fall within verified Indian geographic boundaries.")
    return latitude, longitude


class PropertyMediaItem(BaseModel):
    """Sanitized media reference attached to a property listing."""

    id: uuid.UUID
    asset_id: uuid.UUID
    media_role: MediaRole
    sort_order: int
    upload_status: str
    verification_status: str
    scan_status: str
    visibility: str
    metadata_stripped: bool
    public_viewable: bool
    created_at: datetime


class PropertyMediaAttachRequest(BaseModel):
    """Attach an owner's uploaded storage asset to a property listing."""

    model_config = ConfigDict(extra="forbid")

    asset_id: uuid.UUID
    media_role: MediaRole = "photo"
    sort_order: int = Field(default=0, ge=0, le=100)


class PropertyMediaViewUrlResponse(BaseModel):
    """Short-lived view/download URL minted after fail-closed security verification."""

    property_id: uuid.UUID
    media_id: uuid.UUID
    asset_id: uuid.UUID
    download_url: str
    expires_in_seconds: int
    expires_at: datetime


class SavedPropertyItem(BaseModel):
    """Saved listing summary for user shortlist / bookmarks."""

    property_id: uuid.UUID
    marketplace_type: Literal["agricultural", "commercial"]
    title: str
    status: ListingStatus
    moderation_status: ModerationStatus
    verification_tier: VerificationTier
    state_code: str
    district_code: str | None = None
    locality_text: str
    entered_area_value: str
    entered_area_unit: str
    canonical_area_sqm: str
    expected_rent_inr: str
    rent_period: RentPeriod
    lease_duration_min_months: int
    lease_duration_max_months: int
    saved_at: datetime


class SavedPropertyListResponse(BaseModel):
    """List of saved properties for the authenticated user."""

    items: list[SavedPropertyItem]
    total: int


class SaveStateResponse(BaseModel):
    """Confirmation of favourite save toggle."""

    property_id: uuid.UUID
    saved: bool


class ListingGeoValidationMixin(BaseModel):
    """Reusable strict Pan-India geographic and leasing validation mixin."""

    state_code: str = Field(min_length=2, max_length=10)
    district_code: str | None = Field(default=None, max_length=32)
    subdistrict_code: str | None = Field(default=None, max_length=32)
    village_code: str | None = Field(default=None, max_length=32)
    locality_text: str = Field(min_length=2, max_length=200)
    pincode: str | None = Field(default=None, max_length=6)
    latitude: Decimal | None = None
    longitude: Decimal | None = None

    @field_validator("state_code")
    @classmethod
    def clean_state(cls, value: str) -> str:
        return value.strip().upper()

    @field_validator("district_code", "subdistrict_code", "village_code")
    @classmethod
    def clean_optional_code(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @field_validator("locality_text")
    @classmethod
    def clean_locality(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Locality / village / area description must be at least 2 chars.")
        return cleaned

    @field_validator("pincode")
    @classmethod
    def clean_pincode(cls, value: str | None) -> str | None:
        return validate_optional_india_pincode(value)

    @model_validator(mode="after")
    def check_coordinates_and_hierarchy(self) -> ListingGeoValidationMixin:
        validate_optional_lat_lon(self.latitude, self.longitude)
        if self.subdistrict_code is not None and self.district_code is None:
            raise ValueError("district_code is required when subdistrict_code is specified.")
        if self.village_code is not None and self.subdistrict_code is None:
            raise ValueError("subdistrict_code is required when village_code is specified.")
        return self
