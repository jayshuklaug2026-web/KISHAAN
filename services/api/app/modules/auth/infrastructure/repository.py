"""Commit-free SQLAlchemy repositories for refresh tokens and authentication audit logs."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import select, text, update

from app.core.uow import BaseRepository
from app.modules.auth.infrastructure.models import AuthAuditLog, RefreshToken


class RefreshTokenRepository(BaseRepository):
    """Repository managing single-use rotating refresh tokens inside family locks."""

    async def get_family_id_by_hash(self, token_hash: str) -> uuid.UUID | None:
        return await self.session.scalar(
            select(RefreshToken.family_id).where(RefreshToken.token_hash == token_hash)
        )

    async def acquire_family_lock(self, family_id: uuid.UUID) -> None:
        """Serialize rotations and family revocations under PostgreSQL advisory lock."""
        if self.session.dialect_name == "postgresql":
            await self.session.execute(
                text(
                    "SELECT pg_advisory_xact_lock("
                    "hashtextextended(:family_lock_key, 0)"
                    ")"
                ),
                {"family_lock_key": f"rt_family:{family_id}"},
            )

    async def get_by_hash_for_update(self, token_hash: str) -> RefreshToken | None:
        stmt = select(RefreshToken).where(RefreshToken.token_hash == token_hash)
        if self.session.dialect_name == "postgresql":
            stmt = stmt.with_for_update()
        return await self.session.scalar(stmt)

    async def create_token(self, token: RefreshToken) -> RefreshToken:
        self.session.add(token)
        await self.session.flush()
        return token

    async def mark_used_and_replaced(
        self,
        *,
        token_id: uuid.UUID,
        used_at: datetime,
        replaced_by_token_id: uuid.UUID,
    ) -> None:
        await self.session.execute(
            update(RefreshToken)
            .where(RefreshToken.id == token_id)
            .values(used_at=used_at, replaced_by_token_id=replaced_by_token_id)
        )

    async def revoke_family(
        self,
        *,
        family_id: uuid.UUID,
        revoked_at: datetime,
        revoked_reason: str,
    ) -> int:
        result = await self.session.execute(
            update(RefreshToken)
            .where(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=revoked_at, revoked_reason=revoked_reason)
        )
        return int(getattr(result, "rowcount", 0) or 0)

    async def revoke_all_for_user(
        self,
        *,
        user_id: uuid.UUID,
        revoked_at: datetime,
        revoked_reason: str,
    ) -> int:
        result = await self.session.execute(
            update(RefreshToken)
            .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=revoked_at, revoked_reason=revoked_reason)
        )
        return int(getattr(result, "rowcount", 0) or 0)


class AuthAuditRepository(BaseRepository):
    """Repository for writing structured security/auth audit records (commit-free)."""

    async def record(
        self,
        *,
        event_type: str,
        outcome: str,
        user_id: uuid.UUID | None = None,
        phone_masked: str | None = None,
        ip_hash: str | None = None,
        request_id: str | None = None,
        detail: dict[str, Any] | None = None,
    ) -> AuthAuditLog:
        entry = AuthAuditLog(
            id=uuid.uuid4(),
            user_id=user_id,
            event_type=event_type,
            outcome=outcome,
            phone_masked=phone_masked,
            ip_hash=ip_hash,
            request_id=request_id,
            detail_json=detail or {},
        )
        self.session.add(entry)
        await self.session.flush()
        return entry
