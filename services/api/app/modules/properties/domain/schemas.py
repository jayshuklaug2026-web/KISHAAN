"""Pydantic schemas for Pan-India geography and land-measurement endpoints."""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from app.modules.properties.domain.geo import VALID_LOCAL_ADMIN_TERMS, VALID_LOCALITY_TYPES

_CODE_PATTERN = re.compile(r"^[A-Za-z0-9_-]{2,32}$")
_STATE_CODE_PATTERN = re.compile(r"^[A-Za-z0-9_-]{2,10}$")

LocalAdminTerm = Literal[
    "tehsil",
    "taluka",
    "block",
    "mandal",
    "subdivision",
    "circle",
    "rev_circle",
    "other",
]

LocalityType = Literal["village", "town", "ward", "urban_locality"]


def validate_state_code_str(value: str) -> str:
    """Validate and uppercase an ISO 3166-2:IN state/UT code."""
    cleaned = value.strip().upper()
    if _STATE_CODE_PATTERN.match(cleaned) is None:
        raise ValueError("state_code must be 2-10 alphanumeric/hyphen/underscore characters.")
    return cleaned


def validate_geo_code_str(value: str, field_name: str = "code") -> str:
    """Validate a canonical LGD district/subdistrict code."""
    cleaned = value.strip()
    if _CODE_PATTERN.match(cleaned) is None:
        raise ValueError(
            f"{field_name} must be 2-32 alphanumeric/hyphen/underscore characters."
        )
    return cleaned


class GeoStateItem(BaseModel):
    """Canonical Indian State or Union Territory response DTO."""

    state_code: str
    lgd_code: int
    entity_type: Literal["state", "union_territory"]
    name_en: str
    localized_names_json: dict[str, str]
    source_reference: str


class GeoStateListResponse(BaseModel):
    """List response for Pan-India states and UTs."""

    items: list[GeoStateItem]
    total: int


class GeoDistrictItem(BaseModel):
    """LGD District response DTO."""

    district_code: str
    state_code: str
    lgd_code: int
    name_en: str
    localized_names_json: dict[str, str]
    agro_climatic_zone: str | None = None
    source_reference: str


class GeoDistrictListResponse(BaseModel):
    """List response for districts within a State/UT."""

    state_code: str
    items: list[GeoDistrictItem]
    total: int


class GeoSubdistrictItem(BaseModel):
    """LGD Sub-District response DTO preserving canonical local admin terms."""

    subdistrict_code: str
    district_code: str
    state_code: str
    lgd_code: int
    local_admin_term: LocalAdminTerm
    name_en: str
    localized_names_json: dict[str, str]
    source_reference: str

    @field_validator("local_admin_term")
    @classmethod
    def check_local_admin_term(cls, val: str) -> str:
        if val not in VALID_LOCAL_ADMIN_TERMS:
            raise ValueError(f"Unsupported local_admin_term: {val}")
        return val


class GeoSubdistrictListResponse(BaseModel):
    """Paginated subdistrict list response."""

    district_code: str
    items: list[GeoSubdistrictItem]
    total: int
    limit: int
    offset: int


class GeoVillageItem(BaseModel):
    """LGD Village/Town/Ward response DTO."""

    village_code: str
    subdistrict_code: str
    district_code: str
    state_code: str
    lgd_code: int
    locality_type: LocalityType
    pincode: str | None = None
    name_en: str
    localized_names_json: dict[str, str]
    source_reference: str

    @field_validator("locality_type")
    @classmethod
    def check_locality_type(cls, val: str) -> str:
        if val not in VALID_LOCALITY_TYPES:
            raise ValueError(f"Unsupported locality_type: {val}")
        return val


class GeoVillageListResponse(BaseModel):
    """Paginated village list response."""

    subdistrict_code: str
    items: list[GeoVillageItem]
    total: int
    limit: int
    offset: int


class GeoNearbyVillageItem(GeoVillageItem):
    """Village search hit with PostGIS spherical distance in metres."""

    distance_meters: float


class GeoNearbyVillageListResponse(BaseModel):
    """PostGIS nearby villages search response."""

    lat: float
    lon: float
    radius_km: float
    items: list[GeoNearbyVillageItem]
    total: int


class LandUnitItem(BaseModel):
    """Authoritative regional or standard land measurement definition."""

    unit_code: str
    display_name: str
    state_code: str | None = None
    district_code: str | None = None
    sq_meters_factor: str
    source_reference: str
    notes: str | None = None


class LandUnitListResponse(BaseModel):
    """Supported land units response scoped by optional state/district."""

    state_code: str | None = None
    district_code: str | None = None
    items: list[LandUnitItem]
    total: int


class LandUnitConvertRequest(BaseModel):
    """Request payload for exact Decimal area conversion."""

    value: str | int | Decimal = Field(
        ...,
        description="Positive numeric area represented as exact string, int, or Decimal.",
    )
    from_unit: str = Field(..., min_length=1, max_length=40)
    to_unit: str = Field(..., min_length=1, max_length=40)
    state_code: str | None = Field(default=None, max_length=10)
    district_code: str | None = Field(default=None, max_length=32)
    precision: int = Field(default=6, ge=0, le=12)

    @field_validator("value", mode="before")
    @classmethod
    def reject_boolean_and_float(cls, raw: Any) -> Any:
        if isinstance(raw, bool):
            raise ValueError("value cannot be a boolean.")
        if isinstance(raw, float):
            raise ValueError("Pass exact decimal values as strings or integers, not float.")
        return raw

    @field_validator("state_code")
    @classmethod
    def normalize_state_code(cls, val: str | None) -> str | None:
        if val is None or not val.strip():
            return None
        return validate_state_code_str(val)

    @field_validator("district_code")
    @classmethod
    def normalize_district_code(cls, val: str | None) -> str | None:
        if val is None or not val.strip():
            return None
        return validate_geo_code_str(val, "district_code")


class LandUnitConvertResponse(BaseModel):
    """Exact Decimal land unit conversion output with unit provenance."""

    input_value: str
    output_value: str
    canonical_sq_meters: str
    from_unit: LandUnitItem
    to_unit: LandUnitItem
