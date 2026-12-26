"""Commit-free SQLAlchemy repository for users, roles, profiles, and geo checks."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import func, select, text, update
from sqlalchemy.orm import selectinload

from app.core.uow import BaseRepository
from app.modules.properties.infrastructure.models import GeoDistrict, GeoState
from app.modules.users.infrastructure.models import Role, User, UserProfile, UserRole


class UserRepository(BaseRepository):
    """Repository for User, Role, UserRole, and UserProfile entities (commit-free)."""

    async def acquire_bootstrap_lock(self) -> None:
        """Acquire transaction-scoped advisory lock serializing admin bootstrap on PostgreSQL."""
        if self.session.dialect_name == "postgresql":
            await self.session.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended('kishaan_bootstrap_admin', 0))")
            )

    async def get_by_id(self, user_id: uuid.UUID) -> User | None:
        return await self.session.scalar(select(User).where(User.id == user_id))

    async def get_by_id_with_roles(self, user_id: uuid.UUID) -> User | None:
        stmt = (
            select(User)
            .options(selectinload(User.roles), selectinload(User.profile))
            .where(User.id == user_id)
        )
        return await self.session.scalar(stmt)

    async def get_by_phone(self, phone_e164: str) -> User | None:
        return await self.session.scalar(
            select(User)
            .options(selectinload(User.roles), selectinload(User.profile))
            .where(User.phone_e164 == phone_e164)
        )

    async def get_by_normalized_email(self, email: str) -> User | None:
        normalized = email.strip().lower()
        return await self.session.scalar(
            select(User)
            .options(selectinload(User.roles), selectinload(User.profile))
            .where(func.lower(User.email) == normalized)
        )

    async def get_role(self, role_code: str) -> Role | None:
        return await self.session.scalar(select(Role).where(Role.role_code == role_code))

    async def list_role_codes(self, user_id: uuid.UUID) -> list[str]:
        stmt = (
            select(UserRole.role_code)
            .where(UserRole.user_id == user_id)
            .order_by(UserRole.role_code)
        )
        return list((await self.session.scalars(stmt)).all())

    async def has_active_admin(self) -> bool:
        stmt = (
            select(UserRole.id)
            .join(User, User.id == UserRole.user_id)
            .where(
                UserRole.role_code == "admin",
                User.is_active.is_(True),
                User.anonymized_at.is_(None),
            )
            .limit(1)
        )
        return (await self.session.scalar(stmt)) is not None

    async def count_active_admins(self) -> int:
        stmt = (
            select(func.count(UserRole.id))
            .join(User, User.id == UserRole.user_id)
            .where(
                UserRole.role_code == "admin",
                User.is_active.is_(True),
                User.anonymized_at.is_(None),
            )
        )
        count = await self.session.scalar(stmt)
        return int(count or 0)

    async def add_user(self, user: User) -> User:
        self.session.add(user)
        await self.session.flush()
        return user

    async def add_profile(self, profile: UserProfile) -> UserProfile:
        self.session.add(profile)
        await self.session.flush()
        return profile

    async def get_profile(self, user_id: uuid.UUID) -> UserProfile | None:
        return await self.session.scalar(
            select(UserProfile).where(UserProfile.user_id == user_id)
        )

    async def assign_role(
        self,
        *,
        user_id: uuid.UUID,
        role_code: str,
        assigned_by: uuid.UUID | None,
        assigned_reason: str,
    ) -> UserRole:
        assignment = UserRole(
            id=uuid.uuid4(),
            user_id=user_id,
            role_code=role_code,
            assigned_by=assigned_by,
            assigned_reason=assigned_reason,
        )
        self.session.add(assignment)
        await self.session.flush()
        return assignment

    async def revoke_role(self, *, user_id: uuid.UUID, role_code: str) -> UserRole | None:
        existing = await self.session.scalar(
            select(UserRole).where(UserRole.user_id == user_id, UserRole.role_code == role_code)
        )
        if existing is None:
            return None
        await self.session.delete(existing)
        await self.session.flush()
        return existing

    async def increment_token_version(self, user_id: uuid.UUID) -> None:
        await self.session.execute(
            update(User)
            .where(User.id == user_id)
            .values(token_version=User.token_version + 1)
        )

    async def clear_avatar_reference(
        self, *, user_id: uuid.UUID, asset_id: uuid.UUID
    ) -> None:
        """Detach avatar_asset_id on user_profiles if pointing to the deleted/quarantined asset."""
        await self.session.execute(
            update(UserProfile)
            .where(
                UserProfile.user_id == user_id,
                UserProfile.avatar_asset_id == asset_id,
            )
            .values(avatar_asset_id=None)
        )

    async def anonymize_identity(self, *, user_id: uuid.UUID, withdrawn_at: datetime) -> None:
        """Erase PII on users & user_profiles while retaining users.id UUID shell."""
        await self.session.execute(
            update(User)
            .where(User.id == user_id)
            .values(
                phone_e164=None,
                email=None,
                password_hash=None,
                is_phone_verified=False,
                is_active=False,
                anonymized_at=withdrawn_at,
                deleted_at=withdrawn_at,
                token_version=User.token_version + 1,
            )
        )
        await self.session.execute(
            update(UserProfile)
            .where(UserProfile.user_id == user_id)
            .values(
                full_name="[ERASED]",
                state_code=None,
                district_code=None,
                pincode=None,
                avatar_asset_id=None,
                dpdp_withdrawn_at=withdrawn_at,
            )
        )
        await self.session.flush()

    async def state_exists(self, state_code: str) -> bool:
        found = await self.session.scalar(
            select(GeoState.state_code).where(GeoState.state_code == state_code.upper())
        )
        return found is not None

    async def district_exists_in_state(self, *, district_code: str, state_code: str) -> bool:
        found = await self.session.scalar(
            select(GeoDistrict.district_code).where(
                GeoDistrict.district_code == district_code,
                GeoDistrict.state_code == state_code.upper(),
            )
        )
        return found is not None
