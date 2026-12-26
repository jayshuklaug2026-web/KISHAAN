"""Agricultural marketplace and Pan-India provenance-strict reference API router."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Query, status

from app.modules._scaffold import ModuleStatusResponse
from app.modules.agricultural.application.marketplace_service import (
    AgriMarketplaceService,
    get_agri_marketplace_service_dep,
)
from app.modules.agricultural.application.service import (
    AgriculturalReferenceService,
    get_agri_service_dep,
)
from app.modules.agricultural.domain.listing_schemas import (
    AgriListingCompareResponse,
    AgriListingCreateRequest,
    AgriListingListResponse,
    AgriListingResponse,
    AgriListingUpdateRequest,
    WaterAvailability,
)
from app.modules.agricultural.domain.schemas import (
    AgriculturalCropListResponse,
    AgriSchemeListResponse,
    CropCalendarListResponse,
    MandiMarketListResponse,
    MandiPriceListResponse,
    WeatherResponse,
)
from app.modules.auth.application.dependencies import AuthenticatedUser, require_roles

router = APIRouter(prefix="/agricultural", tags=["Agricultural Marketplace"])
_AgriServiceDep = Annotated[AgriculturalReferenceService, Depends(get_agri_service_dep)]
_AgriMarketDep = Annotated[AgriMarketplaceService, Depends(get_agri_marketplace_service_dep)]
_LandownerDep = Annotated[AuthenticatedUser, Depends(require_roles("landowner", "admin"))]


async def _optional_agri_user(
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
) -> AuthenticatedUser | None:
    if not authorization or not authorization.lower().startswith("bearer "):
        return None
    from fastapi.security import HTTPAuthorizationCredentials

    from app.modules.auth.application.dependencies import get_current_user

    token = authorization.split(" ", 1)[1].strip()
    if not token:
        return None
    return await get_current_user(HTTPAuthorizationCredentials(scheme="Bearer", credentials=token))

_CropCategory = Literal[
    "cereal", "pulse", "oilseed", "horticulture", "cash_crop", "spice", "fodder", "other"
]
_Season = Literal["kharif", "rabi", "zaid", "perennial"]
_BenefitCategory = Literal[
    "subsidy", "insurance", "credit", "irrigation", "soil_health", "equipment", "market_linkage"
]


@router.get("/_status", response_model=ModuleStatusResponse)
async def module_status() -> ModuleStatusResponse:
    """Module readiness endpoint preserved from foundation baseline."""
    return ModuleStatusResponse(
        module="agricultural",
        status="initialized",
        milestone="phase_3d",
    )


@router.get("/crops", response_model=AgriculturalCropListResponse)
async def list_agricultural_crops(
    service: _AgriServiceDep,
    crop_category: _CropCategory | None = None,
    season: _Season | None = None,
    q: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> AgriculturalCropListResponse:
    """List verified ICAR-aligned crops with explicit data_status."""
    return await service.list_crops(
        crop_category=crop_category,
        season=season,
        q=q,
        limit=limit,
        offset=offset,
    )


@router.get("/crop-calendars", response_model=CropCalendarListResponse)
async def list_crop_calendars(
    service: _AgriServiceDep,
    state_code: str = Query(min_length=2, max_length=10, pattern=r"^[A-Za-z0-9_-]{2,10}$"),
    district_code: str | None = Query(default=None, min_length=2, max_length=32),
    season: _Season | None = None,
    crop_code: str | None = Query(default=None, max_length=64),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> CropCalendarListResponse:
    """Return State/District sowing & harvesting windows (`404` on unknown state_code)."""
    return await service.list_crop_calendars(
        state_code=state_code,
        district_code=district_code,
        season=season,
        crop_code=crop_code,
        limit=limit,
        offset=offset,
    )


_StateCodeQuery = Query(
    default=None,
    min_length=2,
    max_length=10,
    pattern=r"^[A-Za-z0-9_-]{2,10}$",
)


@router.get("/mandis", response_model=MandiMarketListResponse)
async def list_mandi_markets(
    service: _AgriServiceDep,
    state_code: str | None = _StateCodeQuery,
    district_code: str | None = Query(default=None, min_length=2, max_length=32),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> MandiMarketListResponse:
    """List verified regulated APMC / eNAM mandi markets."""
    return await service.list_mandis(
        state_code=state_code,
        district_code=district_code,
        limit=limit,
        offset=offset,
    )


@router.get("/mandis/prices", response_model=MandiPriceListResponse)
async def list_mandi_prices(
    service: _AgriServiceDep,
    state_code: str | None = _StateCodeQuery,
    district_code: str | None = Query(default=None, min_length=2, max_length=32),
    commodity: str | None = Query(default=None, max_length=100),
    arrival_date: date | None = None,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> MandiPriceListResponse:
    """List verified eNAM/Agmarknet mandi commodity price snapshots."""
    return await service.list_mandi_prices(
        state_code=state_code,
        district_code=district_code,
        commodity=commodity,
        arrival_date=arrival_date,
        limit=limit,
        offset=offset,
    )


@router.get("/weather", response_model=WeatherResponse)
async def list_district_weather(
    service: _AgriServiceDep,
    state_code: str = Query(min_length=2, max_length=10, pattern=r"^[A-Za-z0-9_-]{2,10}$"),
    district_code: str = Query(min_length=2, max_length=32, pattern=r"^[A-Za-z0-9_-]{2,32}$"),
    subdistrict_code: str | None = Query(default=None, min_length=2, max_length=32),
) -> WeatherResponse:
    """Return verified district/subdistrict weather with `available`/`stale`/`unavailable` flag."""
    return await service.list_weather(
        state_code=state_code,
        district_code=district_code,
        subdistrict_code=subdistrict_code,
    )


@router.get("/schemes", response_model=AgriSchemeListResponse)
async def list_agricultural_schemes(
    service: _AgriServiceDep,
    state_code: str | None = _StateCodeQuery,
    benefit_category: _BenefitCategory | None = None,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> AgriSchemeListResponse:
    """List verified Central + State agricultural welfare schemes with eligibility disclaimer."""
    return await service.list_schemes(
        state_code=state_code,
        benefit_category=benefit_category,
        limit=limit,
        offset=offset,
    )


@router.get("/listings", response_model=AgriListingListResponse)
async def search_agricultural_listings(
    service: _AgriMarketDep,
    state_code: str | None = _StateCodeQuery,
    district_code: Annotated[str | None, Query(min_length=2, max_length=32)] = None,
    q: Annotated[str | None, Query(max_length=120)] = None,
    min_area_sqm: Annotated[Decimal | None, Query(gt=0)] = None,
    max_area_sqm: Annotated[Decimal | None, Query(gt=0)] = None,
    min_rent_inr: Annotated[Decimal | None, Query(ge=0)] = None,
    max_rent_inr: Annotated[Decimal | None, Query(ge=0)] = None,
    rent_period: Literal["monthly", "seasonal", "annual"] | None = None,
    min_lease_months: Annotated[int | None, Query(ge=1, le=360)] = None,
    max_lease_months: Annotated[int | None, Query(ge=1, le=360)] = None,
    water_availability: WaterAvailability | None = None,
    lat: Annotated[float | None, Query(ge=6.0, le=38.0)] = None,
    lon: Annotated[float | None, Query(ge=68.0, le=98.0)] = None,
    radius_km: Annotated[float | None, Query(ge=0.5, le=200.0)] = 25.0,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> AgriListingListResponse:
    """Browse and filter published agricultural land listings (real DB records only)."""
    return await service.search_listings(
        state_code=state_code,
        district_code=district_code,
        q=q,
        min_area_sqm=min_area_sqm,
        max_area_sqm=max_area_sqm,
        min_rent_inr=min_rent_inr,
        max_rent_inr=max_rent_inr,
        rent_period=rent_period,
        min_lease_months=min_lease_months,
        max_lease_months=max_lease_months,
        water_availability=water_availability,
        lat=lat,
        lon=lon,
        radius_km=radius_km if lat is not None and lon is not None else None,
        limit=limit,
        offset=offset,
    )


@router.get("/listings/compare", response_model=AgriListingCompareResponse)
async def compare_agricultural_listings(
    service: _AgriMarketDep,
    ids: Annotated[list[uuid.UUID], Query(min_length=1, max_length=4)],
) -> AgriListingCompareResponse:
    """Compare up to 4 published agricultural land listings side-by-side."""
    return await service.compare_listings(ids=ids)


@router.get("/listings/mine", response_model=AgriListingListResponse)
async def list_my_agricultural_listings(
    current_user: _LandownerDep,
    service: _AgriMarketDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> AgriListingListResponse:
    """List agricultural listings owned by the authenticated landowner."""
    return await service.list_mine(
        owner_user_id=current_user.user_id, limit=limit, offset=offset
    )


@router.get("/listings/{property_id}", response_model=AgriListingResponse)
async def get_agricultural_listing_detail(
    property_id: uuid.UUID,
    service: _AgriMarketDep,
    maybe_user: Annotated[AuthenticatedUser | None, Depends(_optional_agri_user)],
) -> AgriListingResponse:
    """Retrieve complete agricultural listing details (owner sees drafts; public sees published)."""
    return await service.get_listing(
        property_id=property_id,
        actor_user_id=maybe_user.user_id if maybe_user is not None else None,
        actor_roles=maybe_user.roles if maybe_user is not None else frozenset(),
    )


@router.post(
    "/listings",
    response_model=AgriListingResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_agricultural_listing(
    payload: AgriListingCreateRequest,
    current_user: _LandownerDep,
    service: _AgriMarketDep,
) -> AgriListingResponse:
    """Create a new agricultural land listing with state-scoped unit conversion."""
    return await service.create_listing(owner_user_id=current_user.user_id, payload=payload)


@router.patch("/listings/{property_id}", response_model=AgriListingResponse)
async def update_agricultural_listing(
    property_id: uuid.UUID,
    payload: AgriListingUpdateRequest,
    current_user: _LandownerDep,
    service: _AgriMarketDep,
) -> AgriListingResponse:
    """Update an owned agricultural land listing."""
    return await service.update_listing(
        property_id=property_id,
        actor_user_id=current_user.user_id,
        actor_roles=current_user.roles,
        payload=payload,
    )


@router.post("/listings/{property_id}/publish", response_model=AgriListingResponse)
async def publish_agricultural_listing(
    property_id: uuid.UUID,
    current_user: _LandownerDep,
    service: _AgriMarketDep,
) -> AgriListingResponse:
    """Publish a draft or paused agricultural listing."""
    return await service.set_publish_state(
        property_id=property_id,
        actor_user_id=current_user.user_id,
        actor_roles=current_user.roles,
        publish=True,
    )


@router.post("/listings/{property_id}/pause", response_model=AgriListingResponse)
async def pause_agricultural_listing(
    property_id: uuid.UUID,
    current_user: _LandownerDep,
    service: _AgriMarketDep,
) -> AgriListingResponse:
    """Unpublish/pause a published agricultural listing."""
    return await service.set_publish_state(
        property_id=property_id,
        actor_user_id=current_user.user_id,
        actor_roles=current_user.roles,
        publish=False,
    )


@router.delete("/listings/{property_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_agricultural_listing(
    property_id: uuid.UUID,
    current_user: _LandownerDep,
    service: _AgriMarketDep,
) -> None:
    """Archive/delete an owned agricultural listing."""
    await service.delete_listing(
        property_id=property_id,
        actor_user_id=current_user.user_id,
        actor_roles=current_user.roles,
    )
