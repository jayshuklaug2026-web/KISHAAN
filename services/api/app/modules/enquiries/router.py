"""Enquiries API router for agricultural and commercial property leasing workflows."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from app.core.logging import request_id_ctx
from app.modules._scaffold import ModuleStatusResponse
from app.modules.auth.application.dependencies import CurrentUserDep
from app.modules.enquiries.application.service import EnquiryService, get_enquiry_service_dep
from app.modules.enquiries.domain.schemas import (
    EnquiryCreateRequest,
    EnquiryItemResponse,
    EnquiryListResponse,
    EnquiryRespondRequest,
)

router = APIRouter(prefix="/enquiries", tags=["Enquiries"])
_EnquiryDep = Annotated[EnquiryService, Depends(get_enquiry_service_dep)]


@router.get("/_status", response_model=ModuleStatusResponse)
async def module_status() -> ModuleStatusResponse:
    """Module readiness endpoint preserved from foundation baseline."""
    return ModuleStatusResponse(
        module="enquiries",
        status="initialized",
        milestone="marketplace_v1",
    )


@router.post("", response_model=EnquiryItemResponse, status_code=status.HTTP_201_CREATED)
async def submit_property_enquiry(
    payload: EnquiryCreateRequest,
    current_user: CurrentUserDep,
    service: _EnquiryDep,
) -> EnquiryItemResponse:
    """Submit an initial leasing enquiry on a published property (not a legal lease)."""
    return await service.create_enquiry(
        requester_user_id=current_user.user_id,
        payload=payload,
        request_id=request_id_ctx.get(),
    )


@router.get("/sent", response_model=EnquiryListResponse)
async def list_sent_enquiries(
    current_user: CurrentUserDep,
    service: _EnquiryDep,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> EnquiryListResponse:
    """List enquiries submitted by the authenticated farmer/business user."""
    return await service.list_sent(
        requester_user_id=current_user.user_id, limit=limit, offset=offset
    )


@router.get("/received", response_model=EnquiryListResponse)
async def list_received_enquiries(
    current_user: CurrentUserDep,
    service: _EnquiryDep,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> EnquiryListResponse:
    """List enquiries received by the authenticated property owner."""
    return await service.list_received(
        owner_user_id=current_user.user_id, limit=limit, offset=offset
    )


@router.patch("/{enquiry_id}/respond", response_model=EnquiryItemResponse)
async def respond_to_enquiry(
    enquiry_id: uuid.UUID,
    payload: EnquiryRespondRequest,
    current_user: CurrentUserDep,
    service: _EnquiryDep,
) -> EnquiryItemResponse:
    """Allow the listing owner to respond, shortlist, or decline an enquiry."""
    return await service.respond_to_enquiry(
        enquiry_id=enquiry_id,
        actor_user_id=current_user.user_id,
        payload=payload,
        request_id=request_id_ctx.get(),
    )


@router.post("/{enquiry_id}/withdraw", response_model=EnquiryItemResponse)
async def withdraw_enquiry(
    enquiry_id: uuid.UUID,
    current_user: CurrentUserDep,
    service: _EnquiryDep,
) -> EnquiryItemResponse:
    """Allow the enquiry sender to withdraw an active enquiry."""
    return await service.withdraw_enquiry(
        enquiry_id=enquiry_id,
        actor_user_id=current_user.user_id,
    )
