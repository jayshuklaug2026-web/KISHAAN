"""Commit-free SQLAlchemy repository for append-only administrative audit records."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import select

from app.core.uow import BaseRepository
from app.modules.admin.infrastructure.models import AdministrativeRecord


class AdminAuditRepository(BaseRepository):
    """Repository for append-only administrative_records (UPDATE/DELETE blocked at DB)."""

    async def append_record(
        self,
        *,
        actor_user_id: uuid.UUID,
        action: str,
        target_entity: str,
        target_id: str,
        reason: str,
        before_state: dict[str, Any] | None = None,
        after_state: dict[str, Any] | None = None,
        request_id: str | None = None,
    ) -> AdministrativeRecord:
        record = AdministrativeRecord(
            id=uuid.uuid4(),
            actor_user_id=actor_user_id,
            action=action,
            target_entity=target_entity,
            target_id=target_id,
            reason=reason,
            before_state_json=before_state or {},
            after_state_json=after_state or {},
            request_id=request_id,
        )
        self.session.add(record)
        await self.session.flush()
        return record

    async def list_records(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        action: str | None = None,
        actor_user_id: uuid.UUID | None = None,
        target_id: str | None = None,
    ) -> Sequence[AdministrativeRecord]:
        stmt = (
            select(AdministrativeRecord)
            .order_by(AdministrativeRecord.created_at.desc(), AdministrativeRecord.id.desc())
            .limit(limit)
            .offset(offset)
        )
        if action is not None:
            stmt = stmt.where(AdministrativeRecord.action == action)
        if actor_user_id is not None:
            stmt = stmt.where(AdministrativeRecord.actor_user_id == actor_user_id)
        if target_id is not None:
            stmt = stmt.where(AdministrativeRecord.target_id == target_id)
        return list((await self.session.scalars(stmt)).all())
