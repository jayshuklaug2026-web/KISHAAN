"""Application service for Commercial & Industrial Land Marketplace."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal

from app.core.errors import ConflictError, DomainValidationError, ForbiddenError, NotFoundError
from app.core.uow import AsyncUnitOfWork, SqlAlchemyUnitOfWork
from app.modules.commercial.domain.schemas import (
    CommercialListingCreateRequest,
    CommercialListingListResponse,
    CommercialListingResponse,
    CommercialListingUpdateRequest,
)
from app.modules.commercial.infrastructure.models import CommercialProperty
from app.modules.commercial.infrastructure.repository import CommercialMarketplaceRepository
from app.modules.properties.application.listing_helpers import (
    build_location_point_value,
    convert_entered_area_to_sqm,
    is_listing_publicly_visible,
    serialize_property_media,
    validate_geo_hierarchy,
)
from app.modules.properties.infrastructure.listing_repository import PropertyRepository
from app.modules.properties.infrastructure.models import Property, PropertyMedia
from app.modules.storage.infrastructure.models import StorageObject


def _to_comm_response(
    prop: Property,
    comm: CommercialProperty,
    *,
    media: list[tuple[PropertyMedia, StorageObject]] | None = None,
    include_private_media: bool = False,
) -> CommercialListingResponse:
    return CommercialListingResponse(
        id=prop.id,
        owner_user_id=prop.owner_user_id,
        title=prop.title,
        description=prop.description,
        status=prop.status,
        moderation_status=prop.moderation_status,
        moderation_notes=prop.moderation_notes,
        verification_tier=prop.verification_tier,
        commercial_category=comm.commercial_category,
        state_code=prop.state_code,
        district_code=prop.district_code,
        subdistrict_code=prop.subdistrict_code,
        village_code=prop.village_code,
        locality_text=prop.locality_text,
        pincode=prop.pincode,
        entered_area_value=str(prop.entered_area_value),
        entered_area_unit=prop.entered_area_unit,
        canonical_area_sqm=str(prop.canonical_area_sqm),
        expected_rent_inr=str(prop.expected_rent_inr),
        rent_period=prop.rent_period,
        lease_duration_min_months=prop.lease_duration_min_months,
        lease_duration_max_months=prop.lease_duration_max_months,
        built_up_area_sqm=str(comm.built_up_area_sqm) if comm.built_up_area_sqm else None,
        clear_height_m=str(comm.clear_height_m) if comm.clear_height_m else None,
        floor_load_ton_sqm=str(comm.floor_load_ton_sqm) if comm.floor_load_ton_sqm else None,
        dock_count=comm.dock_count,
        power_load_kva=str(comm.power_load_kva) if comm.power_load_kva is not None else None,
        zoning_clu_status=comm.zoning_clu_status,
        road_access_width_m=str(comm.road_access_width_m) if comm.road_access_width_m else None,
        highway_proximity_km=(
            str(comm.highway_proximity_km) if comm.highway_proximity_km is not None else None
        ),
        compliance_notes=comm.compliance_notes,
        media=serialize_property_media(media or [], include_private=include_private_media),
        published_at=prop.published_at,
        created_at=prop.created_at,
        updated_at=prop.updated_at,
    )


class CommercialMarketplaceService:
    """Orchestrates commercial/industrial listings separate from agricultural policies."""

    def __init__(self, *, uow_factory: Callable[[], SqlAlchemyUnitOfWork] | None = None) -> None:
        self._uow_factory = uow_factory or AsyncUnitOfWork

    async def create_listing(
        self, *, owner_user_id: uuid.UUID, payload: CommercialListingCreateRequest
    ) -> CommercialListingResponse:
        now = datetime.now(UTC)
        async with self._uow_factory() as uow:
            await validate_geo_hierarchy(
                uow,
                state_code=payload.state_code,
                district_code=payload.district_code,
                subdistrict_code=payload.subdistrict_code,
                village_code=payload.village_code,
            )
            unit_code, area_sqm = await convert_entered_area_to_sqm(
                uow,
                entered_area_value=payload.entered_area_value,
                entered_area_unit=payload.entered_area_unit,
                state_code=payload.state_code,
                district_code=payload.district_code,
            )
            loc_val = build_location_point_value(
                dialect_name=uow.repo_session.dialect_name,
                latitude=payload.latitude,
                longitude=payload.longitude,
            )
            prop = Property(
                id=uuid.uuid4(),
                owner_user_id=owner_user_id,
                marketplace_type="commercial",
                listing_purpose="lease",
                title=payload.title,
                description=payload.description.strip(),
                status="published" if payload.publish_now else "draft",
                moderation_status="approved",
                verification_tier="self_declared",
                state_code=payload.state_code,
                district_code=payload.district_code,
                subdistrict_code=payload.subdistrict_code,
                village_code=payload.village_code,
                locality_text=payload.locality_text,
                pincode=payload.pincode,
                latitude=payload.latitude,
                longitude=payload.longitude,
                location_point=loc_val,
                entered_area_value=payload.entered_area_value,
                entered_area_unit=unit_code,
                canonical_area_sqm=area_sqm,
                expected_rent_inr=payload.expected_rent_inr,
                rent_period=payload.rent_period,
                lease_duration_min_months=payload.lease_duration_min_months,
                lease_duration_max_months=payload.lease_duration_max_months,
                published_at=now if payload.publish_now else None,
            )
            comm = CommercialProperty(
                property_id=prop.id,
                commercial_category=payload.commercial_category,
                built_up_area_sqm=payload.built_up_area_sqm,
                clear_height_m=payload.clear_height_m,
                floor_load_ton_sqm=payload.floor_load_ton_sqm,
                dock_count=payload.dock_count,
                power_load_kva=payload.power_load_kva,
                zoning_clu_status=payload.zoning_clu_status,
                road_access_width_m=payload.road_access_width_m,
                highway_proximity_km=payload.highway_proximity_km,
                compliance_notes=(
                    payload.compliance_notes.strip() if payload.compliance_notes else None
                ),
            )
            await PropertyRepository(uow.repo_session).add_property(prop)
            await CommercialMarketplaceRepository(uow.repo_session).add_commercial_extension(comm)
            await uow.flush()
            result = _to_comm_response(prop, comm, include_private_media=True)
            await uow.commit()
            return result

    async def list_mine(
        self, *, owner_user_id: uuid.UUID, limit: int = 50, offset: int = 0
    ) -> CommercialListingListResponse:
        async with self._uow_factory() as uow:
            comm_repo = CommercialMarketplaceRepository(uow.repo_session)
            prop_repo = PropertyRepository(uow.repo_session)
            rows, total = await comm_repo.list_for_owner(
                owner_user_id=owner_user_id, limit=limit, offset=offset
            )
            media_map = await prop_repo.list_media_for_properties([p.id for p, _ in rows])
            items = [
                _to_comm_response(
                    p, c, media=media_map.get(p.id, []), include_private_media=True
                )
                for p, c in rows
            ]
            return CommercialListingListResponse(
                items=items, total=total, limit=limit, offset=offset
            )

    async def get_listing(
        self,
        *,
        property_id: uuid.UUID,
        actor_user_id: uuid.UUID | None,
        actor_roles: frozenset[str],
    ) -> CommercialListingResponse:
        is_admin = "admin" in actor_roles
        async with self._uow_factory() as uow:
            comm_repo = CommercialMarketplaceRepository(uow.repo_session)
            prop_repo = PropertyRepository(uow.repo_session)
            pair = await comm_repo.get_by_id(property_id)
            if pair is None:
                raise NotFoundError("Commercial listing not found.")
            prop, comm = pair
            is_owner = actor_user_id is not None and prop.owner_user_id == actor_user_id
            if not is_listing_publicly_visible(prop) and not is_owner and not is_admin:
                raise NotFoundError("Commercial listing not found.")
            media_map = await prop_repo.list_media_for_properties([prop.id])
            return _to_comm_response(
                prop,
                comm,
                media=media_map.get(prop.id, []),
                include_private_media=is_owner or is_admin,
            )

    async def update_listing(
        self,
        *,
        property_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        actor_roles: frozenset[str],
        payload: CommercialListingUpdateRequest,
    ) -> CommercialListingResponse:
        is_admin = "admin" in actor_roles
        async with self._uow_factory() as uow:
            comm_repo = CommercialMarketplaceRepository(uow.repo_session)
            prop_repo = PropertyRepository(uow.repo_session)
            pair = await comm_repo.get_by_id(property_id, for_update=True)
            if pair is None:
                raise NotFoundError("Commercial listing not found.")
            prop, comm = pair
            if prop.owner_user_id != actor_user_id and not is_admin:
                raise ForbiddenError("Only the listing owner may update this listing.")

            next_state = (
                payload.state_code.strip().upper() if payload.state_code else prop.state_code
            )
            next_dist = (
                payload.district_code
                if "district_code" in payload.model_fields_set
                else prop.district_code
            )
            next_sub = (
                payload.subdistrict_code
                if "subdistrict_code" in payload.model_fields_set
                else prop.subdistrict_code
            )
            next_vil = (
                payload.village_code
                if "village_code" in payload.model_fields_set
                else prop.village_code
            )
            await validate_geo_hierarchy(
                uow,
                state_code=next_state,
                district_code=next_dist,
                subdistrict_code=next_sub,
                village_code=next_vil,
            )
            next_val = payload.entered_area_value or prop.entered_area_value
            next_unit = payload.entered_area_unit or prop.entered_area_unit
            unit_code, area_sqm = await convert_entered_area_to_sqm(
                uow,
                entered_area_value=next_val,
                entered_area_unit=next_unit,
                state_code=next_state,
                district_code=next_dist,
            )
            if payload.title is not None:
                prop.title = payload.title.strip()
            if payload.description is not None:
                prop.description = payload.description.strip()
            prop.state_code = next_state
            prop.district_code = next_dist
            prop.subdistrict_code = next_sub
            prop.village_code = next_vil
            if payload.locality_text is not None:
                prop.locality_text = payload.locality_text.strip()
            if "pincode" in payload.model_fields_set:
                prop.pincode = payload.pincode
            prop.entered_area_value = next_val
            prop.entered_area_unit = unit_code
            prop.canonical_area_sqm = area_sqm
            if payload.expected_rent_inr is not None:
                prop.expected_rent_inr = payload.expected_rent_inr
            if payload.rent_period is not None:
                prop.rent_period = payload.rent_period
            if payload.lease_duration_min_months is not None:
                prop.lease_duration_min_months = payload.lease_duration_min_months
            if payload.lease_duration_max_months is not None:
                prop.lease_duration_max_months = payload.lease_duration_max_months
            if prop.lease_duration_max_months < prop.lease_duration_min_months:
                raise DomainValidationError(
                    "lease_duration_max_months must be >= lease_duration_min_months."
                )

            if payload.commercial_category is not None:
                comm.commercial_category = payload.commercial_category
            for field_name in (
                "built_up_area_sqm",
                "clear_height_m",
                "floor_load_ton_sqm",
                "dock_count",
                "power_load_kva",
                "road_access_width_m",
                "highway_proximity_km",
                "compliance_notes",
            ):
                if field_name in payload.model_fields_set:
                    setattr(comm, field_name, getattr(payload, field_name))
            if payload.zoning_clu_status is not None:
                comm.zoning_clu_status = payload.zoning_clu_status
            now_upd = datetime.now(UTC)
            prop.updated_at = now_upd
            comm.updated_at = now_upd

            media_map = await prop_repo.list_media_for_properties([prop.id])
            await uow.flush()
            result = _to_comm_response(
                prop, comm, media=media_map.get(prop.id, []), include_private_media=True
            )
            await uow.commit()
            return result

    async def set_publish_state(
        self,
        *,
        property_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        actor_roles: frozenset[str],
        publish: bool,
    ) -> CommercialListingResponse:
        is_admin = "admin" in actor_roles
        now = datetime.now(UTC)
        async with self._uow_factory() as uow:
            comm_repo = CommercialMarketplaceRepository(uow.repo_session)
            prop_repo = PropertyRepository(uow.repo_session)
            pair = await comm_repo.get_by_id(property_id, for_update=True)
            if pair is None:
                raise NotFoundError("Commercial listing not found.")
            prop, comm = pair
            if prop.owner_user_id != actor_user_id and not is_admin:
                raise ForbiddenError("Only the listing owner may change publish status.")
            if publish:
                if prop.moderation_status == "rejected":
                    raise ConflictError(
                        "Listing was rejected by moderation and cannot be published."
                    )
                prop.status = "published"
                prop.published_at = prop.published_at or now
            else:
                prop.status = "paused"
            prop.updated_at = now
            media_map = await prop_repo.list_media_for_properties([prop.id])
            await uow.flush()
            result = _to_comm_response(
                prop, comm, media=media_map.get(prop.id, []), include_private_media=True
            )
            await uow.commit()
            return result

    async def delete_listing(
        self,
        *,
        property_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        actor_roles: frozenset[str],
    ) -> None:
        is_admin = "admin" in actor_roles
        now = datetime.now(UTC)
        async with self._uow_factory() as uow:
            comm_repo = CommercialMarketplaceRepository(uow.repo_session)
            pair = await comm_repo.get_by_id(property_id, for_update=True)
            if pair is None:
                raise NotFoundError("Commercial listing not found.")
            prop, _ = pair
            if prop.owner_user_id != actor_user_id and not is_admin:
                raise ForbiddenError("Only the listing owner may delete this listing.")
            prop.status = "archived"
            prop.deleted_at = now
            await uow.commit()

    async def search_listings(
        self,
        *,
        state_code: str | None = None,
        district_code: str | None = None,
        q: str | None = None,
        commercial_category: str | None = None,
        zoning_clu_status: str | None = None,
        min_area_sqm: Decimal | None = None,
        max_area_sqm: Decimal | None = None,
        max_rent_inr: Decimal | None = None,
        min_clear_height_m: Decimal | None = None,
        min_power_kva: Decimal | None = None,
        min_dock_count: int | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> CommercialListingListResponse:
        async with self._uow_factory() as uow:
            comm_repo = CommercialMarketplaceRepository(uow.repo_session)
            prop_repo = PropertyRepository(uow.repo_session)
            rows, total = await comm_repo.search_published(
                state_code=state_code,
                district_code=district_code,
                q=q,
                commercial_category=commercial_category,
                zoning_clu_status=zoning_clu_status,
                min_area_sqm=min_area_sqm,
                max_area_sqm=max_area_sqm,
                max_rent_inr=max_rent_inr,
                min_clear_height_m=min_clear_height_m,
                min_power_kva=min_power_kva,
                min_dock_count=min_dock_count,
                limit=limit,
                offset=offset,
            )
            media_map = await prop_repo.list_media_for_properties([p.id for p, _ in rows])
            items = [
                _to_comm_response(
                    p, c, media=media_map.get(p.id, []), include_private_media=False
                )
                for p, c in rows
            ]
            return CommercialListingListResponse(
                items=items, total=total, limit=limit, offset=offset
            )


_comm_service = CommercialMarketplaceService()


def get_commercial_marketplace_service_dep() -> CommercialMarketplaceService:
    return _comm_service
