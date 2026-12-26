"""Commit-free SQLAlchemy repository for Property Enquiries."""

from __future__ import annotations

import uuid

from sqlalchemy import func, select

from app.core.uow import BaseRepository
from app.modules.enquiries.infrastructure.models import PropertyEnquiry
from app.modules.properties.infrastructure.models import Property


class EnquiryRepository(BaseRepository):
    """Repository managing property_enquiries joined with Property metadata."""

    async def add_enquiry(self, enquiry: PropertyEnquiry) -> PropertyEnquiry:
        self.session.add(enquiry)
        await self.session.flush()
        return enquiry

    async def get_by_id_with_property(
        self, enquiry_id: uuid.UUID, *, for_update: bool = False
    ) -> tuple[PropertyEnquiry, Property] | None:
        stmt = (
            select(PropertyEnquiry, Property)
            .join(Property, Property.id == PropertyEnquiry.property_id)
            .where(PropertyEnquiry.id == enquiry_id)
        )
        if for_update:
            stmt = stmt.with_for_update()
        row = (await self.session.execute(stmt)).first()
        return (row[0], row[1]) if row is not None else None

    async def list_for_requester(
        self, *, requester_user_id: uuid.UUID, limit: int = 50, offset: int = 0
    ) -> tuple[list[tuple[PropertyEnquiry, Property]], int]:
        base = (
            select(PropertyEnquiry, Property)
            .join(Property, Property.id == PropertyEnquiry.property_id)
            .where(PropertyEnquiry.requester_user_id == requester_user_id)
        )
        total = int(
            (
                await self.session.execute(select(func.count()).select_from(base.subquery()))
            ).scalar_one()
            or 0
        )
        rows = [
            (r[0], r[1])
            for r in (
                await self.session.execute(
                    base.order_by(PropertyEnquiry.created_at.desc(), PropertyEnquiry.id.desc())
                    .limit(limit)
                    .offset(offset)
                )
            ).all()
        ]
        return rows, total

    async def list_for_owner(
        self, *, owner_user_id: uuid.UUID, limit: int = 50, offset: int = 0
    ) -> tuple[list[tuple[PropertyEnquiry, Property]], int]:
        base = (
            select(PropertyEnquiry, Property)
            .join(Property, Property.id == PropertyEnquiry.property_id)
            .where(PropertyEnquiry.owner_user_id == owner_user_id)
        )
        total = int(
            (
                await self.session.execute(select(func.count()).select_from(base.subquery()))
            ).scalar_one()
            or 0
        )
        rows = [
            (r[0], r[1])
            for r in (
                await self.session.execute(
                    base.order_by(PropertyEnquiry.created_at.desc(), PropertyEnquiry.id.desc())
                    .limit(limit)
                    .offset(offset)
                )
            ).all()
        ]
        return rows, total
