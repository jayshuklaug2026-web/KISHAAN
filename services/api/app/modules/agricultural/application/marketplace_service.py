"""Application service for Agricultural Land Marketplace CRUD, search, and compare."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal

from app.core.errors import ConflictError, DomainValidationError, ForbiddenError, NotFoundError
from app.core.uow import AsyncUnitOfWork, SqlAlchemyUnitOfWork
from app.modules.agricultural.domain.listing_schemas import (
    AgriListingCompareResponse,
    AgriListingCreateRequest,
    AgriListingListResponse,
    AgriListingResponse,
    AgriListingUpdateRequest,
)
from app.modules.agricultural.infrastructure.listing_repository import AgriMarketplaceRepository
from app.modules.agricultural.infrastructure.models import AgriculturalProperty
from app.modules.properties.application.listing_helpers import (
    build_location_point_value,
    convert_entered_area_to_sqm,
    haversine_km,
    is_listing_publicly_visible,
    serialize_property_media,
    validate_geo_hierarchy,
)
from app.modules.properties.domain.geo import validate_india_coordinates
from app.modules.properties.infrastructure.listing_repository import PropertyRepository
from app.modules.properties.infrastructure.models import Property, PropertyMedia
from app.modules.storage.infrastructure.models import StorageObject
from app.modules.storage.infrastructure.repository import StorageRepository


def _to_agri_response(
    prop: Property,
    agri: AgriculturalProperty,
    *,
    media: list[tuple[PropertyMedia, StorageObject]] | None = None,
    include_private_media: bool = False,
) -> AgriListingResponse:
    return AgriListingResponse(
        id=prop.id,
        owner_user_id=prop.owner_user_id,
        title=prop.title,
        description=prop.description,
        status=prop.status,
        moderation_status=prop.moderation_status,
        moderation_notes=prop.moderation_notes,
        verification_tier=prop.verification_tier,
        state_code=prop.state_code,
        district_code=prop.district_code,
        subdistrict_code=prop.subdistrict_code,
        village_code=prop.village_code,
        locality_text=prop.locality_text,
        pincode=prop.pincode,
        latitude=prop.latitude,
        longitude=prop.longitude,
        entered_area_value=str(prop.entered_area_value),
        entered_area_unit=prop.entered_area_unit,
        canonical_area_sqm=str(prop.canonical_area_sqm),
        expected_rent_inr=str(prop.expected_rent_inr),
        rent_period=prop.rent_period,
        lease_duration_min_months=prop.lease_duration_min_months,
        lease_duration_max_months=prop.lease_duration_max_months,
        water_availability=agri.water_availability,
        irrigation_sources=list(agri.irrigation_sources_json or []),
        water_notes=agri.water_notes,
        soil_type=agri.soil_type,
        soil_verified=bool(agri.soil_verified),
        soil_ph=str(agri.soil_ph) if agri.soil_ph is not None else None,
        soil_notes=agri.soil_notes,
        suitable_crops=list(agri.suitable_crops_json or []),
        soil_health_card_asset_id=(
            agri.soil_health_card_asset_id if include_private_media else None
        ),
        media=serialize_property_media(media or [], include_private=include_private_media),
        published_at=prop.published_at,
        created_at=prop.created_at,
        updated_at=prop.updated_at,
    )


class AgriMarketplaceService:
    """Orchestrates agricultural land listings with state-scoped land conversions."""

    def __init__(self, *, uow_factory: Callable[[], SqlAlchemyUnitOfWork] | None = None) -> None:
        self._uow_factory = uow_factory or AsyncUnitOfWork

    async def create_listing(
        self, *, owner_user_id: uuid.UUID, payload: AgriListingCreateRequest
    ) -> AgriListingResponse:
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

            verification_tier = "self_declared"
            if payload.soil_health_card_asset_id is not None:
                storage_repo = StorageRepository(uow.repo_session)
                asset = await storage_repo.get_by_id(payload.soil_health_card_asset_id)
                if asset is None or asset.owner_user_id != owner_user_id:
                    raise ForbiddenError("Soil Health Card asset is not owned by the caller.")
                if asset.deleted_at is not None or asset.owner_access_revoked:
                    raise DomainValidationError("Soil Health Card asset is no longer active.")
                if asset.verification_status == "quarantined" or asset.scan_status == "infected":
                    raise ForbiddenError("Quarantined or infected asset cannot be linked.")
                verification_tier = "document_submitted"

            loc_val = build_location_point_value(
                dialect_name=uow.repo_session.dialect_name,
                latitude=payload.latitude,
                longitude=payload.longitude,
            )
            prop = Property(
                id=uuid.uuid4(),
                owner_user_id=owner_user_id,
                marketplace_type="agricultural",
                listing_purpose="lease",
                title=payload.title,
                description=payload.description.strip(),
                status="published" if payload.publish_now else "draft",
                moderation_status="approved",
                verification_tier=verification_tier,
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
            agri = AgriculturalProperty(
                property_id=prop.id,
                water_availability=payload.water_availability,
                irrigation_sources_json=list(payload.irrigation_sources),
                water_notes=payload.water_notes.strip() if payload.water_notes else None,
                soil_type=payload.soil_type.strip() if payload.soil_type else None,
                soil_verified=bool(payload.soil_verified),
                soil_ph=payload.soil_ph,
                soil_notes=payload.soil_notes.strip() if payload.soil_notes else None,
                suitable_crops_json=list(payload.suitable_crops),
                soil_health_card_asset_id=payload.soil_health_card_asset_id,
            )
            prop_repo = PropertyRepository(uow.repo_session)
            agri_repo = AgriMarketplaceRepository(uow.repo_session)
            await prop_repo.add_property(prop)
            await agri_repo.add_agricultural_extension(agri)
            await uow.flush()
            result = _to_agri_response(prop, agri, include_private_media=True)
            await uow.commit()
            return result

    async def list_mine(
        self, *, owner_user_id: uuid.UUID, limit: int = 50, offset: int = 0
    ) -> AgriListingListResponse:
        async with self._uow_factory() as uow:
            agri_repo = AgriMarketplaceRepository(uow.repo_session)
            prop_repo = PropertyRepository(uow.repo_session)
            rows, total = await agri_repo.list_for_owner(
                owner_user_id=owner_user_id, limit=limit, offset=offset
            )
            media_map = await prop_repo.list_media_for_properties([p.id for p, _ in rows])
            items = [
                _to_agri_response(
                    p, a, media=media_map.get(p.id, []), include_private_media=True
                )
                for p, a in rows
            ]
            return AgriListingListResponse(items=items, total=total, limit=limit, offset=offset)

    async def get_listing(
        self,
        *,
        property_id: uuid.UUID,
        actor_user_id: uuid.UUID | None,
        actor_roles: frozenset[str],
    ) -> AgriListingResponse:
        is_admin = "admin" in actor_roles
        async with self._uow_factory() as uow:
            agri_repo = AgriMarketplaceRepository(uow.repo_session)
            prop_repo = PropertyRepository(uow.repo_session)
            pair = await agri_repo.get_by_id(property_id)
            if pair is None:
                raise NotFoundError("Agricultural listing not found.")
            prop, agri = pair
            is_owner = actor_user_id is not None and prop.owner_user_id == actor_user_id
            if not is_listing_publicly_visible(prop) and not is_owner and not is_admin:
                raise NotFoundError("Agricultural listing not found.")
            media_map = await prop_repo.list_media_for_properties([prop.id])
            return _to_agri_response(
                prop,
                agri,
                media=media_map.get(prop.id, []),
                include_private_media=is_owner or is_admin,
            )

    async def update_listing(
        self,
        *,
        property_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        actor_roles: frozenset[str],
        payload: AgriListingUpdateRequest,
    ) -> AgriListingResponse:
        is_admin = "admin" in actor_roles
        async with self._uow_factory() as uow:
            agri_repo = AgriMarketplaceRepository(uow.repo_session)
            prop_repo = PropertyRepository(uow.repo_session)
            pair = await agri_repo.get_by_id(property_id, for_update=True)
            if pair is None:
                raise NotFoundError("Agricultural listing not found.")
            prop, agri = pair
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

            next_area_val = (
                payload.entered_area_value
                if payload.entered_area_value is not None
                else prop.entered_area_value
            )
            next_area_unit = (
                payload.entered_area_unit
                if payload.entered_area_unit is not None
                else prop.entered_area_unit
            )
            unit_code, area_sqm = await convert_entered_area_to_sqm(
                uow,
                entered_area_value=next_area_val,
                entered_area_unit=next_area_unit,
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
            if "latitude" in payload.model_fields_set or "longitude" in payload.model_fields_set:
                lat = (
                    payload.latitude if "latitude" in payload.model_fields_set else prop.latitude
                )
                lon = (
                    payload.longitude
                    if "longitude" in payload.model_fields_set
                    else prop.longitude
                )
                if (lat is None) != (lon is None):
                    raise DomainValidationError("latitude and longitude must be set together.")
                if lat is not None and lon is not None and not validate_india_coordinates(
                    float(lat), float(lon)
                ):
                    raise DomainValidationError("Coordinates fall outside Indian bounds.")
                prop.latitude = lat
                prop.longitude = lon
                prop.location_point = build_location_point_value(
                    dialect_name=uow.repo_session.dialect_name, latitude=lat, longitude=lon
                )
            prop.entered_area_value = next_area_val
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

            if payload.water_availability is not None:
                agri.water_availability = payload.water_availability
            if payload.irrigation_sources is not None:
                agri.irrigation_sources_json = list(payload.irrigation_sources)
            if "water_notes" in payload.model_fields_set:
                agri.water_notes = payload.water_notes
            if "soil_type" in payload.model_fields_set:
                agri.soil_type = payload.soil_type
            if payload.soil_verified is not None:
                agri.soil_verified = payload.soil_verified
            if "soil_ph" in payload.model_fields_set:
                agri.soil_ph = payload.soil_ph
            if "soil_notes" in payload.model_fields_set:
                agri.soil_notes = payload.soil_notes
            if payload.suitable_crops is not None:
                agri.suitable_crops_json = [c.strip() for c in payload.suitable_crops if c.strip()]
            now_upd = datetime.now(UTC)
            prop.updated_at = now_upd
            agri.updated_at = now_upd

            media_map = await prop_repo.list_media_for_properties([prop.id])
            await uow.flush()
            result = _to_agri_response(
                prop, agri, media=media_map.get(prop.id, []), include_private_media=True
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
    ) -> AgriListingResponse:
        is_admin = "admin" in actor_roles
        now = datetime.now(UTC)
        async with self._uow_factory() as uow:
            agri_repo = AgriMarketplaceRepository(uow.repo_session)
            prop_repo = PropertyRepository(uow.repo_session)
            pair = await agri_repo.get_by_id(property_id, for_update=True)
            if pair is None:
                raise NotFoundError("Agricultural listing not found.")
            prop, agri = pair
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
            result = _to_agri_response(
                prop, agri, media=media_map.get(prop.id, []), include_private_media=True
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
            agri_repo = AgriMarketplaceRepository(uow.repo_session)
            pair = await agri_repo.get_by_id(property_id, for_update=True)
            if pair is None:
                raise NotFoundError("Agricultural listing not found.")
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
        min_area_sqm: Decimal | None = None,
        max_area_sqm: Decimal | None = None,
        min_rent_inr: Decimal | None = None,
        max_rent_inr: Decimal | None = None,
        rent_period: str | None = None,
        min_lease_months: int | None = None,
        max_lease_months: int | None = None,
        water_availability: str | None = None,
        lat: float | None = None,
        lon: float | None = None,
        radius_km: float | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> AgriListingListResponse:
        if (lat is None) != (lon is None):
            raise DomainValidationError("Both lat and lon are required for spatial search.")
        if lat is not None and lon is not None and not validate_india_coordinates(lat, lon):
            raise DomainValidationError("Spatial coordinates fall outside Indian bounds.")

        async with self._uow_factory() as uow:
            agri_repo = AgriMarketplaceRepository(uow.repo_session)
            prop_repo = PropertyRepository(uow.repo_session)
            rows, total = await agri_repo.search_published(
                state_code=state_code,
                district_code=district_code,
                q=q,
                min_area_sqm=min_area_sqm,
                max_area_sqm=max_area_sqm,
                min_rent_inr=min_rent_inr,
                max_rent_inr=max_rent_inr,
                rent_period=rent_period,
                min_lease_months=min_lease_months,
                max_lease_months=max_lease_months,
                water_availability=water_availability,
                lat=lat,
                lon=lon,
                radius_km=radius_km if lat is not None else None,
                limit=limit,
                offset=offset,
            )
            if (
                uow.repo_session.dialect_name != "postgresql"
                and lat is not None
                and lon is not None
                and radius_km is not None
            ):
                filtered = [
                    (p, a)
                    for p, a in rows
                    if p.latitude is not None
                    and p.longitude is not None
                    and haversine_km(lat, lon, float(p.latitude), float(p.longitude))
                    <= radius_km
                ]
                total = len(filtered)
                rows = filtered[offset : offset + limit]

            media_map = await prop_repo.list_media_for_properties([p.id for p, _ in rows])
            items = [
                _to_agri_response(
                    p, a, media=media_map.get(p.id, []), include_private_media=False
                )
                for p, a in rows
            ]
            return AgriListingListResponse(items=items, total=total, limit=limit, offset=offset)

    async def compare_listings(self, *, ids: list[uuid.UUID]) -> AgriListingCompareResponse:
        deduped = list(dict.fromkeys(ids))[:4]
        if len(deduped) < 1:
            return AgriListingCompareResponse(items=[], total=0)
        async with self._uow_factory() as uow:
            agri_repo = AgriMarketplaceRepository(uow.repo_session)
            prop_repo = PropertyRepository(uow.repo_session)
            rows = await agri_repo.get_many_published(deduped)
            by_id = {p.id: (p, a) for p, a in rows}
            ordered = [by_id[pid] for pid in deduped if pid in by_id]
            media_map = await prop_repo.list_media_for_properties([p.id for p, _ in ordered])
            items = [
                _to_agri_response(
                    p, a, media=media_map.get(p.id, []), include_private_media=False
                )
                for p, a in ordered
            ]
            return AgriListingCompareResponse(items=items, total=len(items))


_agri_marketplace_service = AgriMarketplaceService()


def get_agri_marketplace_service_dep() -> AgriMarketplaceService:
    return _agri_marketplace_service
