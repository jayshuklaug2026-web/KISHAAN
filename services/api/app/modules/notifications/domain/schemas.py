"""Pydantic v2 schemas for persistent in-app notifications."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel

NotificationType = Literal[
    "enquiry_received",
    "enquiry_updated",
    "listing_moderated",
    "verification_updated",
    "system",
]


class NotificationItemResponse(BaseModel):
    """Sanitized in-app notification row."""

    id: uuid.UUID
    notification_type: NotificationType
    title: str
    body: str
    entity_type: str | None = None
    entity_id: str | None = None
    is_read: bool
    read_at: datetime | None = None
    created_at: datetime


class NotificationListResponse(BaseModel):
    """Paginated notification inbox response with unread badge counter."""

    items: list[NotificationItemResponse]
    unread_count: int
    total: int
    limit: int
    offset: int


class NotificationReadAllResponse(BaseModel):
    """Bulk mark-read result."""

    marked_count: int
