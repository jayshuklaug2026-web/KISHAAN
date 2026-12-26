"""SQLAlchemy 2.0 ORM models for Users, Roles, UserRoles, and Pan-India UserProfiles."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.modules.storage.infrastructure import models as _storage_models  # noqa: F401

CANONICAL_ROLE_CODES: tuple[tuple[str, str], ...] = (
    ("farmer", "Agricultural producer, cultivator, or farmer account"),
    ("landowner", "Agricultural or commercial/industrial land owner"),
    ("business", "Commercial/industrial enterprise or agri-business buyer"),
    ("verifier", "Authorized field/document verification officer"),
    ("admin", "Platform system administrator"),
)


class Role(Base):
    """Canonical RBAC role catalog seeded by Migration 0003."""

    __tablename__ = "roles"

    role_code: Mapped[str] = mapped_column(String(32), primary_key=True)
    description: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class User(Base):
    """Platform identity root supporting OTP/password auth and DPDP PII anonymization."""

    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(
            "anonymized_at IS NOT NULL OR phone_e164 IS NOT NULL OR email IS NOT NULL",
            name="identity_or_anonymized",
        ),
        Index(
            "uq_users_email_lower",
            func.lower(text("email")),
            unique=True,
            postgresql_where=text("email IS NOT NULL"),
            sqlite_where=text("email IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    phone_e164: Mapped[str | None] = mapped_column(String(16), unique=True, nullable=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    is_phone_verified: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    token_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    anonymized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    profile: Mapped[UserProfile | None] = relationship(
        back_populates="user", uselist=False, cascade="all, delete-orphan"
    )
    roles: Mapped[list[UserRole]] = relationship(
        foreign_keys="UserRole.user_id",
        back_populates="user",
        cascade="all, delete-orphan",
    )


class UserRole(Base):
    """Many-to-many RBAC role assignments with actor attribution and reason."""

    __tablename__ = "user_roles"
    __table_args__ = (UniqueConstraint("user_id", "role_code", name="uq_user_roles_user_role"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    role_code: Mapped[str] = mapped_column(
        String(32),
        ForeignKey("roles.role_code", ondelete="RESTRICT"),
        nullable=False,
    )
    assigned_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    assigned_reason: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    user: Mapped[User] = relationship(foreign_keys=[user_id], back_populates="roles")


class UserProfile(Base):
    """Pan-India user profile referencing 28+8 geo_states/geo_districts and DPDP consent."""

    __tablename__ = "user_profiles"
    __table_args__ = (
        ForeignKeyConstraint(
            ["district_code", "state_code"],
            ["geo_districts.district_code", "geo_districts.state_code"],
            ondelete="RESTRICT",
            name="fk_user_profiles_district_state_geo_districts",
        ),
        CheckConstraint(
            "district_code IS NULL OR state_code IS NOT NULL",
            name="district_requires_state",
        ),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    full_name: Mapped[str] = mapped_column(
        String(160), nullable=False, default="", server_default=text("''")
    )
    preferred_language: Mapped[str] = mapped_column(
        String(16), nullable=False, default="en", server_default=text("'en'")
    )
    state_code: Mapped[str | None] = mapped_column(
        String(10),
        ForeignKey("geo_states.state_code", ondelete="RESTRICT"),
        nullable=True,
    )
    district_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    pincode: Mapped[str | None] = mapped_column(String(6), nullable=True)
    avatar_asset_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey(
            "storage_objects.id",
            ondelete="SET NULL",
            name="fk_user_profiles_avatar_asset_id_storage_objects",
        ),
        nullable=True,
    )
    dpdp_consent_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    dpdp_consented_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    dpdp_withdrawn_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    user: Mapped[User] = relationship(back_populates="profile")
