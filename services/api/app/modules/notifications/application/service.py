"""Application service for persistent in-app user notifications."""

from __future__ import annotations

import uuid
from collections.abc import Callable

from app.core.errors import NotFoundError
from app.core.uow import AsyncUnitOfWork, SqlAlchemyUnitOfWork
from app.modules.notifications.domain.schemas import (
    NotificationItemResponse,
    NotificationListResponse,
    NotificationReadAllResponse,
)
from app.modules.notifications.infrastructure.models import Notification
from app.modules.notifications.infrastructure.notification_repository import (
    InAppNotificationRepository,
)


def _to_notification_response(row: Notification) -> NotificationItemResponse:
    return NotificationItemResponse(
        id=row.id,
        notification_type=row.notification_type,
        title=row.title,
        body=row.body,
        entity_type=row.entity_type,
        entity_id=row.entity_id,
        is_read=row.is_read,
        read_at=row.read_at,
        created_at=row.created_at,
    )


class NotificationService:
    """Self-scoped user in-app notification inbox service."""

    def __init__(self, *, uow_factory: Callable[[], SqlAlchemyUnitOfWork] | None = None) -> None:
        self._uow_factory = uow_factory or AsyncUnitOfWork

    async def list_mine(
        self,
        *,
        user_id: uuid.UUID,
        unread_only: bool = False,
        limit: int = 30,
        offset: int = 0,
    ) -> NotificationListResponse:
        async with self._uow_factory() as uow:
            repo = InAppNotificationRepository(uow.repo_session)
            rows, unread_count, total = await repo.list_for_user(
                user_id=user_id,
                unread_only=unread_only,
                limit=limit,
                offset=offset,
            )
            return NotificationListResponse(
                items=[_to_notification_response(r) for r in rows],
                unread_count=unread_count,
                total=total,
                limit=limit,
                offset=offset,
            )

    async def mark_read(
        self, *, user_id: uuid.UUID, notification_id: uuid.UUID
    ) -> NotificationItemResponse:
        now = InAppNotificationRepository.utc_now()
        async with self._uow_factory() as uow:
            repo = InAppNotificationRepository(uow.repo_session)
            row = await repo.get_for_user(notification_id=notification_id, user_id=user_id)
            if row is None:
                raise NotFoundError("Notification not found.")
            if not row.is_read:
                row.is_read = True
                row.read_at = now
                await uow.flush()
            result = _to_notification_response(row)
            await uow.commit()
            return result

    async def mark_all_read(self, *, user_id: uuid.UUID) -> NotificationReadAllResponse:
        now = InAppNotificationRepository.utc_now()
        async with self._uow_factory() as uow:
            repo = InAppNotificationRepository(uow.repo_session)
            count = await repo.mark_all_read(user_id=user_id, read_at=now)
            await uow.commit()
            return NotificationReadAllResponse(marked_count=count)


_notification_service = NotificationService()


def get_notification_service_dep() -> NotificationService:
    return _notification_service
