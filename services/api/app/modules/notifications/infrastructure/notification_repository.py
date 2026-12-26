"""Commit-free SQLAlchemy repository for persistent in-app notifications."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select, update

from app.core.uow import BaseRepository
from app.modules.notifications.infrastructure.models import Notification


class InAppNotificationRepository(BaseRepository):
    """Repository for reading and creating user in-app notifications."""

    async def create_notification(
        self,
        *,
        user_id: uuid.UUID,
        notification_type: str,
        title: str,
        body: str,
        entity_type: str | None = None,
        entity_id: str | None = None,
    ) -> Notification:
        row = Notification(
            id=uuid.uuid4(),
            user_id=user_id,
            notification_type=notification_type,
            title=title[:160],
            body=body,
            entity_type=entity_type,
            entity_id=entity_id,
            is_read=False,
        )
        self.session.add(row)
        await self.session.flush()
        return row

    async def list_for_user(
        self,
        *,
        user_id: uuid.UUID,
        unread_only: bool = False,
        limit: int = 30,
        offset: int = 0,
    ) -> tuple[list[Notification], int, int]:
        base = select(Notification).where(Notification.user_id == user_id)
        if unread_only:
            base = base.where(Notification.is_read.is_(False))
        total = int(
            (
                await self.session.execute(select(func.count()).select_from(base.subquery()))
            ).scalar_one()
            or 0
        )
        unread_stmt = select(func.count(Notification.id)).where(
            Notification.user_id == user_id,
            Notification.is_read.is_(False),
        )
        unread_count = int((await self.session.execute(unread_stmt)).scalar_one() or 0)
        rows = list(
            (
                await self.session.scalars(
                    base.order_by(Notification.created_at.desc(), Notification.id.desc())
                    .limit(limit)
                    .offset(offset)
                )
            ).all()
        )
        return rows, unread_count, total

    async def get_for_user(
        self, *, notification_id: uuid.UUID, user_id: uuid.UUID
    ) -> Notification | None:
        return await self.session.scalar(
            select(Notification).where(
                Notification.id == notification_id,
                Notification.user_id == user_id,
            )
        )

    async def mark_all_read(self, *, user_id: uuid.UUID, read_at: datetime) -> int:
        res = await self.session.execute(
            update(Notification)
            .where(Notification.user_id == user_id, Notification.is_read.is_(False))
            .values(is_read=True, read_at=read_at)
        )
        return int(getattr(res, "rowcount", 0) or 0)

    @staticmethod
    def utc_now() -> datetime:
        return datetime.now(UTC)
