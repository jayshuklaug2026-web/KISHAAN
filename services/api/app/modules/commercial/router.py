"""Commercial & industrial marketplace API router."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, status

from app.modules._scaffold import ModuleStatusResponse
from app.modules.auth.application.dependencies import AuthenticatedUser, require_roles
from app.modules.commercial.application.service import (
    CommercialMarketplaceService,
    get_commercial_marketplace_service_dep,
)
from app.modules.commercial.domain.schemas import (
    CommercialCategory,
    CommercialListingCreateRequest,
    CommercialListingListResponse,
    CommercialListingResponse,
    CommercialListingUpdateRequest,
    ZoningCluStatus,
)

router = APIRouter(prefix="/commercial", tags=["Commercial Marketplace"])
_CommDep = Annotated[
    CommercialMarketplaceService, Depends(get_commercial_marketplace_service_dep)
]
_CommercialOwnerDep = Annotated[
    AuthenticatedUser, Depends(require_roles("landowner", "business", "admin"))
]


async def _optional_comm_user(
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


@router.get("/_status", response_model=ModuleStatusResponse)
async def module_status() -> ModuleStatusResponse:
    """Module readiness endpoint preserved from foundation baseline."""
    return ModuleStatusResponse(
        module="commercial",
        status="initialized",
        milestone="marketplace_v1",
    )


@router.get("/listings", response_model=CommercialListingListResponse)
async def search_commercial_listings(
    service: _CommDep,
    state_code: Annotated[str | None, Query(min_length=2, max_length=10)] = None,
    district_code: Annotated[str | None, Query(min_length=2, max_length=32)] = None,
    q: Annotated[str | None, Query(max_length=120)] = None,
    commercial_category: CommercialCategory | None = None,
    zoning_clu_status: ZoningCluStatus | None = None,
    min_area_sqm: Annotated[Decimal | None, Query(gt=0)] = None,
    max_area_sqm: Annotated[Decimal | None, Query(gt=0)] = None,
    max_rent_inr: Annotated[Decimal | None, Query(ge=0)] = None,
    min_clear_height_m: Annotated[Decimal | None, Query(gt=0)] = None,
    min_power_kva: Annotated[Decimal | None, Query(ge=0)] = None,
    min_dock_count: Annotated[int | None, Query(ge=0)] = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> CommercialListingListResponse:
    """Browse published commercial and industrial properties (strictly separate vertical)."""
    return await service.search_listings(
        state_code=state_code,
        district_code=district_code,
        q=q,
        commercial_category=commercial_category,
        zoning_clu_status=zoning_clu_status,
        min_area_sqm=min_area_sqm,
        max_area_sqm=max_area_sqm,
        max_rent_inr=max_rent_inr,
        min_clear_height_m=min_clear_height_m,
        min_power_kva=min_power_kva,
        min_dock_count=min_dock_count,
        limit=limit,
        offset=offset,
    )


@router.get("/listings/mine", response_model=CommercialListingListResponse)
async def list_my_commercial_listings(
    current_user: _CommercialOwnerDep,
    service: _CommDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> CommercialListingListResponse:
    """List commercial properties owned by the authenticated user."""
    return await service.list_mine(
        owner_user_id=current_user.user_id, limit=limit, offset=offset
    )


@router.get("/listings/{property_id}", response_model=CommercialListingResponse)
async def get_commercial_listing_detail(
    property_id: uuid.UUID,
    service: _CommDep,
    maybe_user: Annotated[AuthenticatedUser | None, Depends(_optional_comm_user)],
) -> CommercialListingResponse:
    """Retrieve commercial property details."""
    return await service.get_listing(
        property_id=property_id,
        actor_user_id=maybe_user.user_id if maybe_user is not None else None,
        actor_roles=maybe_user.roles if maybe_user is not None else frozenset(),
    )


@router.post(
    "/listings",
    response_model=CommercialListingResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_commercial_listing(
    payload: CommercialListingCreateRequest,
    current_user: _CommercialOwnerDep,
    service: _CommDep,
) -> CommercialListingResponse:
    """Create a commercial/industrial listing."""
    return await service.create_listing(owner_user_id=current_user.user_id, payload=payload)


@router.patch("/listings/{property_id}", response_model=CommercialListingResponse)
async def update_commercial_listing(
    property_id: uuid.UUID,
    payload: CommercialListingUpdateRequest,
    current_user: _CommercialOwnerDep,
    service: _CommDep,
) -> CommercialListingResponse:
    """Update an owned commercial listing."""
    return await service.update_listing(
        property_id=property_id,
        actor_user_id=current_user.user_id,
        actor_roles=current_user.roles,
        payload=payload,
    )


@router.post("/listings/{property_id}/publish", response_model=CommercialListingResponse)
async def publish_commercial_listing(
    property_id: uuid.UUID,
    current_user: _CommercialOwnerDep,
    service: _CommDep,
) -> CommercialListingResponse:
    """Publish a draft/paused commercial listing."""
    return await service.set_publish_state(
        property_id=property_id,
        actor_user_id=current_user.user_id,
        actor_roles=current_user.roles,
        publish=True,
    )


@router.post("/listings/{property_id}/pause", response_model=CommercialListingResponse)
async def pause_commercial_listing(
    property_id: uuid.UUID,
    current_user: _CommercialOwnerDep,
    service: _CommDep,
) -> CommercialListingResponse:
    """Pause/unpublish a commercial listing."""
    return await service.set_publish_state(
        property_id=property_id,
        actor_user_id=current_user.user_id,
        actor_roles=current_user.roles,
        publish=False,
    )


@router.delete("/listings/{property_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_commercial_listing(
    property_id: uuid.UUID,
    current_user: _CommercialOwnerDep,
    service: _CommDep,
) -> None:
    """Archive/delete an owned commercial listing."""
    await service.delete_listing(
        property_id=property_id,
        actor_user_id=current_user.user_id,
        actor_roles=current_user.roles,
    )
