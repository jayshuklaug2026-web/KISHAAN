"""Commit-free SQLAlchemy repository for durable transactional outbox events."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import or_, select, update
from sqlalchemy.engine import CursorResult

from app.core.uow import BaseRepository
from app.modules.notifications.infrastructure.models import OutboxEvent


class OutboxRepository(BaseRepository):
    """Repository for PostgreSQL outbox_events within AsyncUnitOfWork boundaries."""

    async def add_event(
        self,
        *,
        aggregate_type: str,
        aggregate_id: str,
        event_type: str,
        payload: dict[str, Any],
        status: str,
        request_id: str | None = None,
        attempts: int = 1,
        dispatched_at: datetime | None = None,
    ) -> OutboxEvent:
        event = OutboxEvent(
            id=uuid.uuid4(),
            aggregate_type=aggregate_type,
            aggregate_id=aggregate_id,
            event_type=event_type,
            payload_json=payload,
            request_id=request_id,
            status=status,
            attempts=attempts,
            dispatched_at=dispatched_at,
        )
        self.session.add(event)
        await self.session.flush()
        return event

    async def get_by_id(self, event_id: uuid.UUID) -> OutboxEvent | None:
        return await self.session.scalar(select(OutboxEvent).where(OutboxEvent.id == event_id))

    async def update_status(
        self,
        *,
        event_id: uuid.UUID,
        status: str,
        payload: dict[str, Any] | None = None,
        dispatched_at: datetime | None = None,
    ) -> None:
        values: dict[str, Any] = {"status": status}
        if payload is not None:
            values["payload_json"] = payload
        if dispatched_at is not None:
            values["dispatched_at"] = dispatched_at
        await self.session.execute(
            update(OutboxEvent).where(OutboxEvent.id == event_id).values(**values)
        )

    async def claim_allowlisted_pending(
        self,
        *,
        allowlist: Sequence[str],
        limit: int,
        lease_seconds: int,
        now: datetime,
    ) -> list[tuple[OutboxEvent, uuid.UUID]]:
        """Claim strictly allowlisted pending/failed outbox events via SKIP LOCKED.

        Never touches Phase 3B auth ``OtpDispatchAttempt`` rows or unsubscribed events.
        """
        permitted = tuple(ev for ev in allowlist if ev and ev != "OtpDispatchAttempt")
        if not permitted or limit <= 0:
            return []

        stmt = (
            select(OutboxEvent)
            .where(
                OutboxEvent.event_type.in_(permitted),
                OutboxEvent.status.in_(("pending", "failed")),
                OutboxEvent.available_at <= now,
                or_(OutboxEvent.locked_until.is_(None), OutboxEvent.locked_until < now),
            )
            .order_by(OutboxEvent.available_at.asc(), OutboxEvent.created_at.asc())
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        rows = list((await self.session.scalars(stmt)).all())
        claimed: list[tuple[OutboxEvent, uuid.UUID]] = []
        locked_until = now + timedelta(seconds=lease_seconds)
        for row in rows:
            token = uuid.uuid4()
            row.lease_token = token
            row.locked_until = locked_until
            row.attempts = row.attempts + 1
            claimed.append((row, token))
        await self.session.flush()
        return claimed

    async def complete_relayed_fenced(
        self,
        *,
        event_id: uuid.UUID,
        lease_token: uuid.UUID,
        now: datetime,
    ) -> bool:
        """Mark claimed outbox event dispatched iff fencing lease_token and status match."""
        stmt = (
            update(OutboxEvent)
            .where(
                OutboxEvent.id == event_id,
                OutboxEvent.lease_token == lease_token,
                OutboxEvent.status.in_(("pending", "failed")),
            )
            .values(
                status="dispatched",
                dispatched_at=now,
                locked_until=None,
                lease_token=None,
                last_error=None,
            )
        )
        res = await self.session.execute(stmt)
        assert isinstance(res, CursorResult)
        return res.rowcount == 1

    async def fail_or_retry_relayed_fenced(
        self,
        *,
        event_id: uuid.UUID,
        lease_token: uuid.UUID,
        now: datetime,
        error_detail: str,
        retry_delay_seconds: float,
        max_attempts: int = 5,
    ) -> str | None:
        """Transition a leased allowlisted event to 'failed' (with backoff) or 'dead_letter'."""
        stmt = (
            select(OutboxEvent)
            .where(
                OutboxEvent.id == event_id,
                OutboxEvent.lease_token == lease_token,
                OutboxEvent.status.in_(("pending", "failed")),
            )
            .with_for_update()
        )
        row = await self.session.scalar(stmt)
        if row is None:
            return None

        if row.attempts >= max_attempts:
            next_status = "dead_letter"
        else:
            next_status = "failed"
            row.available_at = now + timedelta(seconds=max(0.0, retry_delay_seconds))

        row.status = next_status
        row.locked_until = None
        row.lease_token = None
        row.last_error = error_detail[:255]
        await self.session.flush()
        return next_status
