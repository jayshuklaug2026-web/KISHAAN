"""Properties, Pan-India Geography (/geo/*), and Land Units (/land-units/*) routers."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Path, Query, Request, Response, status

from app.core.config import get_settings
from app.core.logging import request_id_ctx
from app.core.security import hash_token_sha256
from app.modules._scaffold import build_module_router
from app.modules.auth.application.dependencies import AuthenticatedUser, CurrentUserDep
from app.modules.auth.domain.security_helpers import extract_client_ip
from app.modules.properties.application.geo_service import (
    GeoQueryService,
    LandUnitQueryService,
    get_geo_service_dep,
    get_land_unit_service_dep,
)
from app.modules.properties.application.property_service import (
    PropertySharedService,
    get_property_shared_service_dep,
)
from app.modules.properties.domain.listing_schemas import (
    PropertyMediaAttachRequest,
    PropertyMediaItem,
    PropertyMediaViewUrlResponse,
    SavedPropertyListResponse,
    SaveStateResponse,
)
from app.modules.properties.domain.schemas import (
    GeoDistrictListResponse,
    GeoNearbyVillageListResponse,
    GeoStateListResponse,
    GeoSubdistrictListResponse,
    GeoVillageListResponse,
    LandUnitConvertRequest,
    LandUnitConvertResponse,
    LandUnitListResponse,
)

_properties_status_router = build_module_router(
    prefix="/properties",
    tag="Properties",
    module_name="properties",
    milestone="foundation_002",
)

geo_router = APIRouter(prefix="/geo", tags=["Geography"])
land_units_router = APIRouter(prefix="/land-units", tags=["Land Units"])

_GeoServiceDep = Annotated[GeoQueryService, Depends(get_geo_service_dep)]
_LandUnitServiceDep = Annotated[LandUnitQueryService, Depends(get_land_unit_service_dep)]
_PropertyServiceDep = Annotated[PropertySharedService, Depends(get_property_shared_service_dep)]

_StateCodePath = Annotated[str, Path(pattern=r"^[A-Za-z0-9_-]{2,10}$")]
_GeoCodePath = Annotated[str, Path(pattern=r"^[A-Za-z0-9_-]{2,32}$")]


@_properties_status_router.get("/saved", response_model=SavedPropertyListResponse)
async def list_saved_properties(
    current_user: CurrentUserDep,
    service: _PropertyServiceDep,
) -> SavedPropertyListResponse:
    """List published properties bookmarked by the authenticated user."""
    return await service.list_saved(user_id=current_user.user_id)


@_properties_status_router.post("/{property_id}/save", response_model=SaveStateResponse)
async def save_property_listing(
    property_id: uuid.UUID,
    current_user: CurrentUserDep,
    service: _PropertyServiceDep,
) -> SaveStateResponse:
    """Bookmark a published agricultural or commercial property."""
    return await service.save_property(user_id=current_user.user_id, property_id=property_id)


@_properties_status_router.delete(
    "/{property_id}/save", status_code=status.HTTP_204_NO_CONTENT
)
async def unsave_property_listing(
    property_id: uuid.UUID,
    current_user: CurrentUserDep,
    service: _PropertyServiceDep,
) -> None:
    """Remove a property bookmark."""
    await service.unsave_property(user_id=current_user.user_id, property_id=property_id)


@_properties_status_router.post(
    "/{property_id}/media",
    response_model=PropertyMediaItem,
    status_code=status.HTTP_201_CREATED,
)
async def attach_property_media(
    property_id: uuid.UUID,
    payload: PropertyMediaAttachRequest,
    current_user: CurrentUserDep,
    service: _PropertyServiceDep,
) -> PropertyMediaItem:
    """Attach an owner's uploaded storage asset to a property listing."""
    return await service.attach_media(
        actor_user_id=current_user.user_id,
        actor_roles=current_user.roles,
        property_id=property_id,
        payload=payload,
    )


@_properties_status_router.delete(
    "/{property_id}/media/{media_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def detach_property_media(
    property_id: uuid.UUID,
    media_id: uuid.UUID,
    current_user: CurrentUserDep,
    service: _PropertyServiceDep,
) -> None:
    """Detach an attached media reference from a property listing."""
    await service.detach_media(
        actor_user_id=current_user.user_id,
        actor_roles=current_user.roles,
        property_id=property_id,
        media_id=media_id,
    )


async def _optional_user_from_header(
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


@_properties_status_router.get(
    "/{property_id}/media/{media_id}/view-url",
    response_model=PropertyMediaViewUrlResponse,
)
async def get_property_media_view_url(
    property_id: uuid.UUID,
    media_id: uuid.UUID,
    request: Request,
    response: Response,
    service: _PropertyServiceDep,
    maybe_user: Annotated[AuthenticatedUser | None, Depends(_optional_user_from_header)],
) -> PropertyMediaViewUrlResponse:
    """Mint short-lived presigned view URL enforcing fail-closed scan + public_approved rules."""
    response.headers["Cache-Control"] = "no-store, private"
    ip_hash = hash_token_sha256(extract_client_ip(request, get_settings()))
    return await service.get_media_view_url(
        property_id=property_id,
        media_id=media_id,
        actor_user_id=maybe_user.user_id if maybe_user is not None else None,
        actor_roles=maybe_user.roles if maybe_user is not None else frozenset(),
        ip_hash=ip_hash,
        request_id=request_id_ctx.get(),
    )


@geo_router.get("/states", response_model=GeoStateListResponse)
async def list_states(
    service: _GeoServiceDep,
    active_only: bool = True,
) -> GeoStateListResponse:
    """List canonical Pan-India 28 States and 8 Union Territories."""
    return await service.list_states(active_only=active_only)


@geo_router.get(
    "/states/{state_code}/districts",
    response_model=GeoDistrictListResponse,
)
async def list_districts_for_state(
    state_code: _StateCodePath,
    service: _GeoServiceDep,
) -> GeoDistrictListResponse:
    """List active LGD districts for a given ISO State/UT code."""
    return await service.list_districts(state_code)


@geo_router.get(
    "/districts/{district_code}/subdistricts",
    response_model=GeoSubdistrictListResponse,
)
async def list_subdistricts_for_district(
    district_code: _GeoCodePath,
    service: _GeoServiceDep,
    q: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> GeoSubdistrictListResponse:
    """List paginated active subdistricts (Tehsil/Taluka/Block/Mandal/Circle)."""
    return await service.list_subdistricts(
        district_code,
        q=q,
        limit=limit,
        offset=offset,
    )


@geo_router.get(
    "/subdistricts/{subdistrict_code}/villages",
    response_model=GeoVillageListResponse,
)
async def list_villages_for_subdistrict(
    subdistrict_code: _GeoCodePath,
    service: _GeoServiceDep,
    q: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> GeoVillageListResponse:
    """List paginated active villages/towns/wards within a subdistrict."""
    return await service.list_villages(
        subdistrict_code,
        q=q,
        limit=limit,
        offset=offset,
    )


@geo_router.get(
    "/villages/nearby",
    response_model=GeoNearbyVillageListResponse,
)
async def find_nearby_villages(
    service: _GeoServiceDep,
    lat: float = Query(..., ge=6.0, le=38.0),
    lon: float = Query(..., ge=68.0, le=98.0),
    radius_km: float = Query(default=10.0, ge=0.5, le=50.0),
    limit: int = Query(default=20, ge=1, le=20),
) -> GeoNearbyVillageListResponse:
    """Find Pan-India villages within radius_km using PostGIS ST_DWithin."""
    return await service.find_nearby_villages(
        lat=lat,
        lon=lon,
        radius_km=radius_km,
        limit=limit,
    )


@land_units_router.get("", response_model=LandUnitListResponse)
async def list_land_units(
    service: _LandUnitServiceDep,
    state_code: str | None = Query(default=None, pattern=r"^[A-Za-z0-9_-]{2,10}$"),
    district_code: str | None = Query(default=None, pattern=r"^[A-Za-z0-9_-]{2,32}$"),
) -> LandUnitListResponse:
    """List active Pan-India and regional Indian land units for an optional scope."""
    return await service.list_units(state_code=state_code, district_code=district_code)


@land_units_router.post("/convert", response_model=LandUnitConvertResponse)
async def convert_land_units(
    payload: LandUnitConvertRequest,
    service: _LandUnitServiceDep,
) -> LandUnitConvertResponse:
    """Convert land area accurately between persisted units with full provenance."""
    return await service.convert_units(payload)


router = APIRouter()
router.include_router(_properties_status_router)
router.include_router(geo_router)
router.include_router(land_units_router)
