"""Shared application helpers for property geography, land-unit conversion, and media checks."""

from __future__ import annotations

import math
import uuid
from decimal import Decimal

from sqlalchemy import select

from app.core.errors import ConflictError, DomainValidationError, ForbiddenError
from app.core.uow import AbstractUnitOfWork
from app.modules.properties.application.land_unit_service import LandMeasurementService
from app.modules.properties.domain.geo import format_point_wkt
from app.modules.properties.domain.listing_schemas import PropertyMediaItem
from app.modules.properties.infrastructure.models import (
    GeoDistrict,
    GeoState,
    GeoSubdistrict,
    GeoVillage,
    Property,
    PropertyMedia,
)
from app.modules.storage.application.service import (
    assert_asset_eligible_for_access,
    is_image_asset,
)
from app.modules.storage.infrastructure.models import StorageObject

_PHOTO_CATEGORIES: frozenset[str] = frozenset({"crop_farm_photo", "general_attachment"})
_DOC_CATEGORIES: frozenset[str] = frozenset(
    {
        "land_ownership_document",
        "agricultural_document",
        "application_supporting_document",
        "general_attachment",
    }
)


async def validate_geo_hierarchy(
    uow: AbstractUnitOfWork,
    *,
    state_code: str,
    district_code: str | None,
    subdistrict_code: str | None,
    village_code: str | None,
) -> None:
    """Validate selected LGD state/district/subdistrict/village references against DB."""
    state = await uow.repo_session.scalar(
        select(GeoState.state_code).where(
            GeoState.state_code == state_code, GeoState.is_active.is_(True)
        )
    )
    if state is None:
        raise DomainValidationError(f"Unknown or inactive state_code '{state_code}'.")

    if district_code is not None:
        dist = await uow.repo_session.scalar(
            select(GeoDistrict.district_code).where(
                GeoDistrict.district_code == district_code,
                GeoDistrict.state_code == state_code,
                GeoDistrict.is_active.is_(True),
            )
        )
        if dist is None:
            raise DomainValidationError(
                f"District '{district_code}' is not registered under state '{state_code}'."
            )

    if subdistrict_code is not None:
        if district_code is None:
            raise DomainValidationError("district_code is required with subdistrict_code.")
        sub = await uow.repo_session.scalar(
            select(GeoSubdistrict.subdistrict_code).where(
                GeoSubdistrict.subdistrict_code == subdistrict_code,
                GeoSubdistrict.district_code == district_code,
                GeoSubdistrict.state_code == state_code,
                GeoSubdistrict.is_active.is_(True),
            )
        )
        if sub is None:
            raise DomainValidationError(
                f"Subdistrict '{subdistrict_code}' is not in district '{district_code}'."
            )

    if village_code is not None:
        if subdistrict_code is None or district_code is None:
            raise DomainValidationError("subdistrict_code is required with village_code.")
        vil = await uow.repo_session.scalar(
            select(GeoVillage.village_code).where(
                GeoVillage.village_code == village_code,
                GeoVillage.subdistrict_code == subdistrict_code,
                GeoVillage.district_code == district_code,
                GeoVillage.state_code == state_code,
                GeoVillage.is_active.is_(True),
            )
        )
        if vil is None:
            raise DomainValidationError(
                f"Village '{village_code}' is not in subdistrict '{subdistrict_code}'."
            )


async def convert_entered_area_to_sqm(
    uow: AbstractUnitOfWork,
    *,
    entered_area_value: Decimal,
    entered_area_unit: str,
    state_code: str,
    district_code: str | None,
) -> tuple[str, Decimal]:
    """Convert entered area into canonical square metres using state/district land units."""
    service = LandMeasurementService(uow)
    normalized_unit = entered_area_unit.strip().lower()
    result = await service.convert(
        entered_area_value,
        normalized_unit,
        "sq_m",
        state_code=state_code,
        district_code=district_code,
        precision=4,
    )
    if result.output_value <= Decimal("0"):
        raise DomainValidationError("Converted land area must be greater than zero.")
    return normalized_unit, result.output_value


def build_location_point_value(
    *,
    dialect_name: str,
    latitude: Decimal | None,
    longitude: Decimal | None,
) -> str | None:
    """Format WKT geography point for PostgreSQL or readable WKT string for SQLite tests."""
    if latitude is None or longitude is None:
        return None
    wkt = format_point_wkt(float(latitude), float(longitude))
    if dialect_name == "postgresql":
        return wkt
    return wkt


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Compute spherical distance in kilometres between two WGS84 coordinates."""
    r_km = 6371.0
    d_lat = math.radians(lat2 - lat1)
    d_lon = math.radians(lon2 - lon1)
    a = (
        math.sin(d_lat / 2) ** 2
        + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(d_lon / 2) ** 2
    )
    return 2 * r_km * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1 - a)))


def assert_asset_attachable_to_property(
    asset: StorageObject | None,
    *,
    owner_user_id: uuid.UUID,
    media_role: str,
) -> StorageObject:
    """Verify ownership, active status, category, and non-quarantined state before attaching."""
    if asset is None:
        raise DomainValidationError("Referenced storage asset does not exist.")
    if asset.owner_user_id != owner_user_id:
        raise ForbiddenError("Cannot attach another user's storage asset to your listing.")
    if (
        asset.deleted_at is not None
        or asset.upload_status == "deleted"
        or asset.owner_access_revoked
    ):
        raise DomainValidationError("Deleted or revoked storage assets cannot be attached.")
    if asset.verification_status == "quarantined" or asset.scan_status == "infected":
        raise ForbiddenError("Quarantined or infected storage assets cannot be attached.")

    if media_role == "photo":
        if asset.category not in _PHOTO_CATEGORIES:
            raise DomainValidationError(
                "Listing photos must use 'crop_farm_photo' or 'general_attachment' storage assets."
            )
    elif asset.category not in _DOC_CATEGORIES:
        raise DomainValidationError(
            "Property documents must use an approved document storage category."
        )
    return asset


def is_asset_publicly_displayable(asset: StorageObject) -> bool:
    """Return True strictly when an asset is clean, sanitized, verified, and public_approved."""
    if asset.deleted_at is not None or asset.owner_access_revoked:
        return False
    if asset.storage_stage != "private" or asset.visibility != "public_approved":
        return False
    try:
        assert_asset_eligible_for_access(asset, conflict_on_pending=False)
    except (ConflictError, DomainValidationError, ForbiddenError):
        return False
    return True


def is_image_or_doc_asset(asset: StorageObject) -> bool:
    return is_image_asset(asset)


def serialize_property_media(
    media_rows: list[tuple[PropertyMedia, StorageObject]],
    *,
    include_private: bool,
) -> list[PropertyMediaItem]:
    """Serialize listing media safely; non-owners never see private/unscanned/quarantined items."""
    out: list[PropertyMediaItem] = []
    for media, asset in media_rows:
        if asset.deleted_at is not None or asset.owner_access_revoked:
            continue
        public_ok = media.media_role == "photo" and is_asset_publicly_displayable(asset)
        if not include_private and not public_ok:
            continue
        out.append(
            PropertyMediaItem(
                id=media.id,
                asset_id=asset.id,
                media_role=media.media_role,
                sort_order=media.sort_order,
                upload_status=asset.upload_status,
                verification_status=asset.verification_status,
                scan_status=asset.scan_status,
                visibility=asset.visibility,
                metadata_stripped=bool(asset.metadata_stripped),
                public_viewable=public_ok,
                created_at=media.created_at,
            )
        )
    return out


def is_listing_publicly_visible(prop: Property) -> bool:
    """Return True only for active, published, moderation-approved listings."""
    return (
        prop.deleted_at is None
        and prop.status == "published"
        and prop.moderation_status == "approved"
    )
