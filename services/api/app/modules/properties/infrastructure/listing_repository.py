"""Commit-free SQLAlchemy repository for shared properties, media, and saved listings."""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import select

from app.core.uow import BaseRepository
from app.modules.properties.infrastructure.models import Property, PropertyMedia, SavedProperty
from app.modules.storage.infrastructure.models import StorageObject


class PropertyRepository(BaseRepository):
    """Repository for shared properties, property media, and saved bookmarks."""

    async def get_by_id(
        self, property_id: uuid.UUID, *, include_deleted: bool = False
    ) -> Property | None:
        stmt = select(Property).where(Property.id == property_id)
        if not include_deleted:
            stmt = stmt.where(Property.deleted_at.is_(None))
        return await self.session.scalar(stmt)

    async def get_by_id_for_update(
        self, property_id: uuid.UUID, *, include_deleted: bool = False
    ) -> Property | None:
        stmt = select(Property).where(Property.id == property_id).with_for_update()
        if not include_deleted:
            stmt = stmt.where(Property.deleted_at.is_(None))
        return await self.session.scalar(stmt)

    async def add_property(self, prop: Property) -> Property:
        self.session.add(prop)
        await self.session.flush()
        return prop

    async def list_media_for_properties(
        self, property_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, list[tuple[PropertyMedia, StorageObject]]]:
        if not property_ids:
            return {}
        stmt = (
            select(PropertyMedia, StorageObject)
            .join(StorageObject, StorageObject.id == PropertyMedia.asset_id)
            .where(PropertyMedia.property_id.in_(list(property_ids)))
            .order_by(PropertyMedia.sort_order.asc(), PropertyMedia.created_at.asc())
        )
        rows = (await self.session.execute(stmt)).all()
        grouped: dict[uuid.UUID, list[tuple[PropertyMedia, StorageObject]]] = {
            pid: [] for pid in property_ids
        }
        for media, asset in rows:
            grouped.setdefault(media.property_id, []).append((media, asset))
        return grouped

    async def get_media_item(
        self, *, property_id: uuid.UUID, media_id: uuid.UUID
    ) -> tuple[PropertyMedia, StorageObject] | None:
        stmt = (
            select(PropertyMedia, StorageObject)
            .join(StorageObject, StorageObject.id == PropertyMedia.asset_id)
            .where(PropertyMedia.property_id == property_id, PropertyMedia.id == media_id)
        )
        row = (await self.session.execute(stmt)).first()
        if row is None:
            return None
        return row[0], row[1]

    async def get_media_by_asset(
        self, *, property_id: uuid.UUID, asset_id: uuid.UUID
    ) -> PropertyMedia | None:
        return await self.session.scalar(
            select(PropertyMedia).where(
                PropertyMedia.property_id == property_id,
                PropertyMedia.asset_id == asset_id,
            )
        )

    async def add_media(self, media: PropertyMedia) -> PropertyMedia:
        self.session.add(media)
        await self.session.flush()
        return media

    async def delete_media(self, media: PropertyMedia) -> None:
        await self.session.delete(media)
        await self.session.flush()

    async def get_saved_entry(
        self, *, user_id: uuid.UUID, property_id: uuid.UUID
    ) -> SavedProperty | None:
        return await self.session.scalar(
            select(SavedProperty).where(
                SavedProperty.user_id == user_id,
                SavedProperty.property_id == property_id,
            )
        )

    async def add_saved_entry(self, entry: SavedProperty) -> SavedProperty:
        self.session.add(entry)
        await self.session.flush()
        return entry

    async def delete_saved_entry(self, entry: SavedProperty) -> None:
        await self.session.delete(entry)
        await self.session.flush()

    async def list_saved_properties(
        self, *, user_id: uuid.UUID
    ) -> list[tuple[SavedProperty, Property]]:
        stmt = (
            select(SavedProperty, Property)
            .join(Property, Property.id == SavedProperty.property_id)
            .where(
                SavedProperty.user_id == user_id,
                Property.deleted_at.is_(None),
            )
            .order_by(SavedProperty.created_at.desc())
        )
        return [(row[0], row[1]) for row in (await self.session.execute(stmt)).all()]
