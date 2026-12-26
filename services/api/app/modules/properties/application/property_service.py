"""Application service for saved properties and fail-closed property media access."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from app.core.config import Settings, get_settings
from app.core.errors import (
    ConflictError,
    ExternalServiceUnavailableError,
    ForbiddenError,
    NotFoundError,
)
from app.core.uow import AsyncUnitOfWork, SqlAlchemyUnitOfWork
from app.modules.properties.application.listing_helpers import (
    assert_asset_attachable_to_property,
    is_asset_publicly_displayable,
    is_listing_publicly_visible,
    serialize_property_media,
)
from app.modules.properties.domain.listing_schemas import (
    PropertyMediaAttachRequest,
    PropertyMediaItem,
    PropertyMediaViewUrlResponse,
    SavedPropertyItem,
    SavedPropertyListResponse,
    SaveStateResponse,
)
from app.modules.properties.infrastructure.listing_repository import PropertyRepository
from app.modules.properties.infrastructure.models import PropertyMedia, SavedProperty
from app.modules.storage.application.service import assert_asset_eligible_for_access
from app.modules.storage.domain.storage_client import ObjectStorageClient
from app.modules.storage.infrastructure.r2_client import (
    DisabledR2ObjectStorageClient,
    build_r2_storage_client,
)
from app.modules.storage.infrastructure.repository import (
    StorageAccessLogRepository,
    StorageRepository,
)


class PropertySharedService:
    """Orchestrates cross-vertical saved listings and fail-closed property media access."""

    def __init__(
        self,
        *,
        uow_factory: Callable[[], SqlAlchemyUnitOfWork] | None = None,
        client_factory: Callable[[Settings], ObjectStorageClient] | None = None,
    ) -> None:
        self._uow_factory = uow_factory or AsyncUnitOfWork
        self._client_factory = client_factory or build_r2_storage_client

    async def save_property(
        self, *, user_id: uuid.UUID, property_id: uuid.UUID
    ) -> SaveStateResponse:
        async with self._uow_factory() as uow:
            repo = PropertyRepository(uow.repo_session)
            prop = await repo.get_by_id(property_id)
            if prop is None or not is_listing_publicly_visible(prop):
                raise NotFoundError("Published property listing not found.")
            existing = await repo.get_saved_entry(user_id=user_id, property_id=property_id)
            if existing is None:
                await repo.add_saved_entry(
                    SavedProperty(id=uuid.uuid4(), user_id=user_id, property_id=property_id)
                )
                await uow.commit()
            return SaveStateResponse(property_id=property_id, saved=True)

    async def unsave_property(self, *, user_id: uuid.UUID, property_id: uuid.UUID) -> None:
        async with self._uow_factory() as uow:
            repo = PropertyRepository(uow.repo_session)
            existing = await repo.get_saved_entry(user_id=user_id, property_id=property_id)
            if existing is not None:
                await repo.delete_saved_entry(existing)
                await uow.commit()

    async def list_saved(self, *, user_id: uuid.UUID) -> SavedPropertyListResponse:
        async with self._uow_factory() as uow:
            repo = PropertyRepository(uow.repo_session)
            rows = await repo.list_saved_properties(user_id=user_id)
            items = [
                SavedPropertyItem(
                    property_id=prop.id,
                    marketplace_type=prop.marketplace_type,
                    title=prop.title,
                    status=prop.status,
                    moderation_status=prop.moderation_status,
                    verification_tier=prop.verification_tier,
                    state_code=prop.state_code,
                    district_code=prop.district_code,
                    locality_text=prop.locality_text,
                    entered_area_value=str(prop.entered_area_value),
                    entered_area_unit=prop.entered_area_unit,
                    canonical_area_sqm=str(prop.canonical_area_sqm),
                    expected_rent_inr=str(prop.expected_rent_inr),
                    rent_period=prop.rent_period,
                    lease_duration_min_months=prop.lease_duration_min_months,
                    lease_duration_max_months=prop.lease_duration_max_months,
                    saved_at=saved.created_at,
                )
                for saved, prop in rows
                if is_listing_publicly_visible(prop)
            ]
            return SavedPropertyListResponse(items=items, total=len(items))

    async def attach_media(
        self,
        *,
        actor_user_id: uuid.UUID,
        actor_roles: frozenset[str],
        property_id: uuid.UUID,
        payload: PropertyMediaAttachRequest,
    ) -> PropertyMediaItem:
        is_admin = "admin" in actor_roles
        async with self._uow_factory() as uow:
            prop_repo = PropertyRepository(uow.repo_session)
            storage_repo = StorageRepository(uow.repo_session)

            prop = await prop_repo.get_by_id_for_update(property_id)
            if prop is None:
                raise NotFoundError("Property listing not found.")
            if prop.owner_user_id != actor_user_id and not is_admin:
                raise ForbiddenError("Only the property owner may attach media.")

            asset = await storage_repo.get_by_id(payload.asset_id)
            checked_asset = assert_asset_attachable_to_property(
                asset,
                owner_user_id=prop.owner_user_id,
                media_role=payload.media_role,
            )

            existing = await prop_repo.get_media_by_asset(
                property_id=property_id, asset_id=payload.asset_id
            )
            if existing is not None:
                raise ConflictError("Storage asset is already attached to this property.")

            media = await prop_repo.add_media(
                PropertyMedia(
                    id=uuid.uuid4(),
                    property_id=property_id,
                    asset_id=checked_asset.id,
                    media_role=payload.media_role,
                    sort_order=payload.sort_order,
                )
            )
            if (
                payload.media_role in {"land_document", "soil_card", "commercial_doc"}
                and prop.verification_tier == "self_declared"
            ):
                prop.verification_tier = "document_submitted"
            item = serialize_property_media([(media, checked_asset)], include_private=True)[0]
            await uow.commit()
            return item

    async def detach_media(
        self,
        *,
        actor_user_id: uuid.UUID,
        actor_roles: frozenset[str],
        property_id: uuid.UUID,
        media_id: uuid.UUID,
    ) -> None:
        is_admin = "admin" in actor_roles
        async with self._uow_factory() as uow:
            prop_repo = PropertyRepository(uow.repo_session)
            prop = await prop_repo.get_by_id_for_update(property_id)
            if prop is None:
                raise NotFoundError("Property listing not found.")
            if prop.owner_user_id != actor_user_id and not is_admin:
                raise ForbiddenError("Only the property owner may remove media.")
            pair = await prop_repo.get_media_item(property_id=property_id, media_id=media_id)
            if pair is None:
                raise NotFoundError("Property media attachment not found.")
            await prop_repo.delete_media(pair[0])
            await uow.commit()

    async def get_media_view_url(
        self,
        *,
        property_id: uuid.UUID,
        media_id: uuid.UUID,
        actor_user_id: uuid.UUID | None,
        actor_roles: frozenset[str],
        ip_hash: str,
        request_id: str | None,
    ) -> PropertyMediaViewUrlResponse:
        settings = get_settings()
        client = self._client_factory(settings)
        if not settings.object_storage_enabled or isinstance(client, DisabledR2ObjectStorageClient):
            raise ExternalServiceUnavailableError(
                "Object storage is disabled or not configured in this environment."
            )

        is_admin = "admin" in actor_roles
        ttl = settings.object_storage_download_url_ttl_seconds
        now = datetime.now(UTC)

        async with self._uow_factory() as uow:
            prop_repo = PropertyRepository(uow.repo_session)
            audit_repo = StorageAccessLogRepository(uow.repo_session)

            prop = await prop_repo.get_by_id(property_id)
            if prop is None:
                raise NotFoundError("Property listing not found.")
            pair = await prop_repo.get_media_item(property_id=property_id, media_id=media_id)
            if pair is None:
                raise NotFoundError("Property media attachment not found.")
            media, asset = pair

            is_owner = actor_user_id is not None and prop.owner_user_id == actor_user_id
            if not is_owner and not is_admin:
                if not is_listing_publicly_visible(prop):
                    raise NotFoundError("Property listing not found.")
                if media.media_role != "photo" or not is_asset_publicly_displayable(asset):
                    raise ForbiddenError(
                        "Media asset is private, unscanned, or not approved for public viewing."
                    )

            assert_asset_eligible_for_access(asset, conflict_on_pending=True)
            await audit_repo.record(
                asset_id=asset.id,
                actor_user_id=actor_user_id,
                action="download_signed",
                outcome="succeeded",
                ip_hash=ip_hash,
                request_id=request_id,
                detail={"property_id": str(property_id), "media_role": media.media_role},
            )
            bucket = asset.bucket_identifier
            object_key = asset.object_key
            resolved_asset_id = asset.id
            content_type = asset.detected_content_type or asset.declared_content_type
            await uow.commit()

        url = client.generate_presigned_get(
            bucket=bucket,
            key=object_key,
            filename="property-media",
            content_type=content_type,
            expires_in_seconds=ttl,
        )
        return PropertyMediaViewUrlResponse(
            property_id=property_id,
            media_id=media_id,
            asset_id=resolved_asset_id,
            download_url=url,
            expires_in_seconds=ttl,
            expires_at=now + timedelta(seconds=ttl),
        )


_shared_service = PropertySharedService()


def get_property_shared_service_dep() -> PropertySharedService:
    return _shared_service
