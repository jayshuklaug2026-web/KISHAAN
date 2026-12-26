"""Notifications API router (in-app notifications + module readiness)."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.modules._scaffold import ModuleStatusResponse
from app.modules.auth.application.dependencies import CurrentUserDep
from app.modules.notifications.application.service import (
    NotificationService,
    get_notification_service_dep,
)
from app.modules.notifications.domain.schemas import (
    NotificationItemResponse,
    NotificationListResponse,
    NotificationReadAllResponse,
)

router = APIRouter(prefix="/notifications", tags=["Notifications"])
_NotifDep = Annotated[NotificationService, Depends(get_notification_service_dep)]


@router.get("/_status", response_model=ModuleStatusResponse)
async def module_status() -> ModuleStatusResponse:
    """Module readiness endpoint preserved from foundation baseline."""
    return ModuleStatusResponse(
        module="notifications",
        status="initialized",
        milestone="marketplace_v1",
    )


@router.get("", response_model=NotificationListResponse)
async def list_my_notifications(
    current_user: CurrentUserDep,
    service: _NotifDep,
    unread_only: bool = False,
    limit: int = Query(default=30, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> NotificationListResponse:
    """List in-app notifications for the authenticated user."""
    return await service.list_mine(
        user_id=current_user.user_id,
        unread_only=unread_only,
        limit=limit,
        offset=offset,
    )


@router.post("/read-all", response_model=NotificationReadAllResponse)
async def mark_all_notifications_read(
    current_user: CurrentUserDep,
    service: _NotifDep,
) -> NotificationReadAllResponse:
    """Mark all unread notifications as read."""
    return await service.mark_all_read(user_id=current_user.user_id)


@router.post("/{notification_id}/read", response_model=NotificationItemResponse)
async def mark_notification_read(
    notification_id: uuid.UUID,
    current_user: CurrentUserDep,
    service: _NotifDep,
) -> NotificationItemResponse:
    """Mark one notification as read."""
    return await service.mark_read(
        user_id=current_user.user_id,
        notification_id=notification_id,
    )
