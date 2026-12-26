"""End-to-end API tests for Registration, Agri & Commercial Marketplaces, and Admin Moderation."""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from httpx import AsyncClient

from app.core.config import get_settings
from app.core.database import get_engine, get_session_factory
from app.core.security import create_access_token
from app.core.uow import AsyncUnitOfWork
from app.modules.admin.infrastructure.models import AdministrativeRecord
from app.modules.agricultural.infrastructure.models import AgriculturalProperty
from app.modules.auth.application.service import AuthService
from app.modules.auth.infrastructure.models import AuthAuditLog, RefreshToken
from app.modules.auth.infrastructure.redis_security import RedisSecurityStore
from app.modules.auth.router import get_auth_service
from app.modules.commercial.infrastructure.models import CommercialProperty
from app.modules.enquiries.infrastructure.models import PropertyEnquiry
from app.modules.notifications.infrastructure.models import Notification, OutboxEvent
from app.modules.properties.domain.geo import ALL_INDIA_STATES_AND_UTS
from app.modules.properties.domain.land_units import AUTHORITATIVE_LAND_UNITS
from app.modules.properties.infrastructure.models import (
    LandMeasurement,
    Property,
    PropertyMedia,
    SavedProperty,
)
from app.modules.storage.domain.storage_client import (
    ObjectHeadMetadata as _ObjHead,
)
from app.modules.storage.domain.storage_client import (
    PresignedUploadData as _PresignPut,
)
from app.modules.storage.infrastructure.models import StorageAccessLog, StorageObject
from app.modules.users.infrastructure.models import (
    CANONICAL_ROLE_CODES,
    Role,
    User,
    UserProfile,
    UserRole,
)
from app.modules.worker.infrastructure.models import WorkerHeartbeat, WorkerJob


class _UnitRedisStore(RedisSecurityStore):
    def __init__(self) -> None:
        super().__init__(client=None)
        self._windows: dict[str, list[int]] = {}

    async def check_rate_limit(
        self, *, key: str, now_ms: int, window_seconds: int, max_requests: int
    ) -> bool:
        cutoff = now_ms - (window_seconds * 1000)
        recent = [ts for ts in self._windows.get(key, []) if ts > cutoff]
        if len(recent) >= max_requests:
            self._windows[key] = recent
            return False
        recent.append(now_ms)
        self._windows[key] = recent
        return True

    async def is_login_locked(self, account_hash: str) -> int:
        del account_hash
        return 0

    async def clear_login_failures(self, account_hash: str) -> None:
        del account_hash


class _FakeStorageClient:
    def generate_presigned_put(
        self,
        *,
        bucket: str,
        key: str,
        content_type: str,
        expires_in_seconds: int,
        checksum_sha256_b64: str | None = None,
    ) -> _PresignPut:
        del bucket, key, content_type, expires_in_seconds, checksum_sha256_b64
        return _PresignPut(upload_url="https://r2.test/put", required_headers={})

    def generate_presigned_get(
        self,
        *,
        bucket: str,
        key: str,
        filename: str,
        content_type: str,
        expires_in_seconds: int,
    ) -> str:
        del filename, content_type
        return f"https://r2.test/{bucket}/{key}?exp={expires_in_seconds}"

    async def head_object(self, *, bucket: str, key: str) -> _ObjHead | None:
        del bucket, key
        return None


async def _bootstrap_marketplace_sqlite() -> None:
    engine = get_engine()
    tables = [
        Role.__table__,
        User.__table__,
        UserRole.__table__,
        UserProfile.__table__,
        RefreshToken.__table__,
        AuthAuditLog.__table__,
        AdministrativeRecord.__table__,
        OutboxEvent.__table__,
        Notification.__table__,
        WorkerJob.__table__,
        WorkerHeartbeat.__table__,
        StorageObject.__table__,
        StorageAccessLog.__table__,
        LandMeasurement.__table__,
        Property.__table__,
        AgriculturalProperty.__table__,
        CommercialProperty.__table__,
        PropertyMedia.__table__,
        SavedProperty.__table__,
        PropertyEnquiry.__table__,
    ]
    async with engine.begin() as conn:
        # GeoState without PG-only PostGIS ST_Y check: create minimal geo_states + geo_districts
        await conn.exec_driver_sql(
            """
            CREATE TABLE IF NOT EXISTS geo_states (
                state_code VARCHAR(10) PRIMARY KEY,
                lgd_code INTEGER NOT NULL UNIQUE,
                entity_type VARCHAR(24) NOT NULL,
                name_en VARCHAR(120) NOT NULL UNIQUE,
                localized_names_json TEXT NOT NULL DEFAULT '{}',
                centroid TEXT,
                is_active BOOLEAN NOT NULL DEFAULT 1,
                source_reference VARCHAR(255) NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL
            )
            """
        )
        await conn.exec_driver_sql(
            """
            CREATE TABLE IF NOT EXISTS geo_districts (
                district_code VARCHAR(32) PRIMARY KEY,
                state_code VARCHAR(10) NOT NULL,
                lgd_code INTEGER NOT NULL UNIQUE,
                name_en VARCHAR(160) NOT NULL,
                localized_names_json TEXT NOT NULL DEFAULT '{}',
                agro_climatic_zone VARCHAR(120),
                centroid TEXT,
                is_active BOOLEAN NOT NULL DEFAULT 1,
                source_reference VARCHAR(255) NOT NULL,
                data_checksum VARCHAR(64),
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL
            )
            """
        )
        await conn.exec_driver_sql(
            """
            CREATE TABLE IF NOT EXISTS geo_subdistricts (
                subdistrict_code VARCHAR(32) PRIMARY KEY,
                district_code VARCHAR(32) NOT NULL,
                state_code VARCHAR(10) NOT NULL,
                lgd_code INTEGER NOT NULL UNIQUE,
                local_admin_term VARCHAR(32) NOT NULL DEFAULT 'tehsil',
                name_en VARCHAR(160) NOT NULL,
                localized_names_json TEXT NOT NULL DEFAULT '{}',
                centroid TEXT,
                is_active BOOLEAN NOT NULL DEFAULT 1,
                source_reference VARCHAR(255) NOT NULL,
                data_checksum VARCHAR(64),
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL
            )
            """
        )
        await conn.exec_driver_sql(
            """
            CREATE TABLE IF NOT EXISTS geo_villages (
                village_code VARCHAR(32) PRIMARY KEY,
                subdistrict_code VARCHAR(32) NOT NULL,
                district_code VARCHAR(32) NOT NULL,
                state_code VARCHAR(10) NOT NULL,
                lgd_code INTEGER NOT NULL UNIQUE,
                locality_type VARCHAR(24) NOT NULL DEFAULT 'village',
                pincode VARCHAR(6),
                name_en VARCHAR(180) NOT NULL,
                localized_names_json TEXT NOT NULL DEFAULT '{}',
                centroid TEXT,
                is_active BOOLEAN NOT NULL DEFAULT 1,
                source_reference VARCHAR(255) NOT NULL,
                data_checksum VARCHAR(64),
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL
            )
            """
        )
        await conn.run_sync(
            lambda sync_conn: [tbl.create(sync_conn, checkfirst=True) for tbl in tables]
        )

    factory = get_session_factory()
    async with engine.begin() as conn:
        for st in ALL_INDIA_STATES_AND_UTS:
            await conn.exec_driver_sql(
                """
                INSERT INTO geo_states (
                    state_code, lgd_code, entity_type, name_en, localized_names_json,
                    centroid, is_active, source_reference
                ) VALUES (?, ?, ?, ?, '{}', NULL, 1, 'LGD')
                """,
                (st.state_code, st.lgd_code, st.entity_type, st.name_en),
            )
    async with AsyncUnitOfWork(factory) as uow:
        for code, desc in CANONICAL_ROLE_CODES:
            uow.session.add(Role(role_code=code, description=desc))
        for u in AUTHORITATIVE_LAND_UNITS:
            uow.session.add(
                LandMeasurement(
                    id=uuid.uuid4(),
                    unit_code=u.unit_code,
                    display_name=u.display_name,
                    state_code=u.state_code,
                    district_code=u.district_code,
                    sq_meters_factor=u.sq_meters_factor,
                    source_reference=u.source_reference,
                    notes=u.notes,
                    is_active=u.is_active,
                )
            )
        await uow.commit()


def _install_fake_auth(monkeypatch: pytest.MonkeyPatch) -> _UnitRedisStore:
    redis = _UnitRedisStore()
    auth_svc = AuthService(redis_store=redis)
    monkeypatch.setattr("app.modules.auth.router._auth_service", auth_svc)
    assert get_auth_service() is auth_svc
    return redis


async def _register_user(
    client: AsyncClient,
    *,
    email: str,
    full_name: str = "Test User",
    role: str = "farmer",
) -> tuple[uuid.UUID, str]:
    resp = await client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": "Kishaan@Strong2026!",
            "full_name": full_name,
            "onboarding_role": role,
            "dpdp_consent_version": "v1.0",
            "preferred_language": "en",
        },
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()
    return uuid.UUID(data["user_id"]), data["access_token"]


async def _seed_admin_user() -> tuple[uuid.UUID, str]:
    admin_id = uuid.uuid4()
    factory = get_session_factory()
    async with AsyncUnitOfWork(factory) as uow:
        uow.session.add(
            User(
                id=admin_id,
                email="admin@kishaan.in",
                is_active=True,
                token_version=1,
            )
        )
        uow.session.add(
            UserProfile(user_id=admin_id, full_name="Admin Officer", preferred_language="en")
        )
        uow.session.add(
            UserRole(
                id=uuid.uuid4(),
                user_id=admin_id,
                role_code="admin",
                assigned_reason="test bootstrap",
            )
        )
        await uow.commit()
    token = create_access_token(str(admin_id), ["admin"], token_version=1)
    return admin_id, token


async def test_auth_capabilities_and_email_registration(
    api_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _bootstrap_marketplace_sqlite()
    _install_fake_auth(monkeypatch)

    cap_resp = await api_client.get("/api/v1/auth/capabilities")
    assert cap_resp.status_code == 200
    caps = cap_resp.json()
    assert caps["otp_sms_available"] is False
    assert "DEP-05" in caps["otp_sms_notice"]
    assert caps["password_registration_enabled"] is True

    # Cannot self-register as admin
    bad_role = await api_client.post(
        "/api/v1/auth/register",
        json={
            "email": "escalate@kishaan.in",
            "password": "Kishaan@Strong2026!",
            "full_name": "Attacker",
            "onboarding_role": "admin",
        },
    )
    assert bad_role.status_code == 422

    uid, _token = await _register_user(
        api_client,
        email="ramesh@kishaan.in",
        full_name="Ramesh Verma",
        role="landowner",
    )
    assert isinstance(uid, uuid.UUID)

    # Duplicate email fails closed 409
    dup = await api_client.post(
        "/api/v1/auth/register",
        json={
            "email": "RAMESH@kishaan.in",
            "password": "Kishaan@Strong2026!",
            "full_name": "Duplicate",
            "onboarding_role": "farmer",
        },
    )
    assert dup.status_code == 409

    # Login with registered email + password succeeds
    login = await api_client.post(
        "/api/v1/auth/login",
        json={"identifier": "ramesh@kishaan.in", "password": "Kishaan@Strong2026!"},
    )
    assert login.status_code == 200
    assert login.json()["roles"] == ["landowner"]


async def test_agricultural_crud_filters_spatial_save_and_compare(
    api_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _bootstrap_marketplace_sqlite()
    _install_fake_auth(monkeypatch)

    _farmer_id, farmer_tok = await _register_user(
        api_client, email="farmer1@kishaan.in", full_name="Farmer One", role="farmer"
    )
    _owner1_id, owner1_tok = await _register_user(
        api_client, email="owner1@kishaan.in", full_name="Owner One", role="landowner"
    )
    _owner2_id, owner2_tok = await _register_user(
        api_client, email="owner2@kishaan.in", full_name="Owner Two", role="landowner"
    )

    # Empty state: 0 fake listings
    empty_resp = await api_client.get("/api/v1/agricultural/listings")
    assert empty_resp.status_code == 200
    assert empty_resp.json()["total"] == 0
    assert empty_resp.json()["items"] == []

    # Farmer role blocked from creating landowner listing
    forbidden_create = await api_client.post(
        "/api/v1/agricultural/listings",
        headers={"Authorization": f"Bearer {farmer_tok}"},
        json={
            "title": "Should Fail",
            "state_code": "IN-UP",
            "locality_text": "Barabanki",
            "entered_area_value": "2",
            "entered_area_unit": "pucca_bigha",
            "expected_rent_inr": "45000",
        },
    )
    assert forbidden_create.status_code == 403

    # Owner creates UP plot with state-scoped pucca_bigha
    create1 = await api_client.post(
        "/api/v1/agricultural/listings",
        headers={"Authorization": f"Bearer {owner1_tok}"},
        json={
            "title": "Irrigated Wheat & Paddy Plot in Barabanki",
            "description": "Tube-well and canal access near Dewa road.",
            "state_code": "IN-UP",
            "locality_text": "Barabanki Tehsil",
            "pincode": "225001",
            "latitude": "26.930000",
            "longitude": "81.190000",
            "entered_area_value": "4",
            "entered_area_unit": "pucca_bigha",
            "expected_rent_inr": "80000",
            "rent_period": "annual",
            "lease_duration_min_months": 12,
            "lease_duration_max_months": 36,
            "water_availability": "abundant",
            "irrigation_sources": ["borewell", "canal"],
            "soil_type": "Alluvial Loam",
            "soil_verified": True,
            "soil_ph": "7.1",
            "suitable_crops": ["Wheat", "Paddy"],
            "publish_now": False,
        },
    )
    assert create1.status_code == 201, create1.text
    listing1 = create1.json()
    assert Decimal(listing1["canonical_area_sqm"]) > Decimal("10000")
    assert listing1["status"] == "draft"

    # Unscoped bigha in MH fails closed 422
    bad_unit = await api_client.post(
        "/api/v1/agricultural/listings",
        headers={"Authorization": f"Bearer {owner1_tok}"},
        json={
            "title": "Invalid Regional Unit Test",
            "state_code": "IN-MH",
            "locality_text": "Pune",
            "entered_area_value": "2",
            "entered_area_unit": "pucca_bigha",
            "expected_rent_inr": "50000",
        },
    )
    assert bad_unit.status_code == 422

    # Draft is hidden from public browse & other users
    assert (await api_client.get("/api/v1/agricultural/listings")).json()["total"] == 0
    assert (
        await api_client.get(f"/api/v1/agricultural/listings/{listing1['id']}")
    ).status_code == 404

    # Cross-owner modification blocked 403
    assert (
        await api_client.post(
            f"/api/v1/agricultural/listings/{listing1['id']}/publish",
            headers={"Authorization": f"Bearer {owner2_tok}"},
        )
    ).status_code == 403

    # Owner publishes listing1 + creates & publishes listing2
    pub1 = await api_client.post(
        f"/api/v1/agricultural/listings/{listing1['id']}/publish",
        headers={"Authorization": f"Bearer {owner1_tok}"},
    )
    assert pub1.status_code == 200
    assert pub1.json()["status"] == "published"

    create2 = await api_client.post(
        "/api/v1/agricultural/listings",
        headers={"Authorization": f"Bearer {owner2_tok}"},
        json={
            "title": "Canal Acreage in Ludhiana",
            "state_code": "IN-PB",
            "locality_text": "Jagraon, Ludhiana",
            "pincode": "142026",
            "latitude": "30.780000",
            "longitude": "75.470000",
            "entered_area_value": "2",
            "entered_area_unit": "acre",
            "expected_rent_inr": "120000",
            "rent_period": "annual",
            "lease_duration_min_months": 24,
            "lease_duration_max_months": 60,
            "water_availability": "seasonal",
            "irrigation_sources": ["canal"],
            "publish_now": True,
        },
    )
    assert create2.status_code == 201
    listing2 = create2.json()

    # Spatial radius query near Barabanki returns only listing1
    spatial = await api_client.get(
        "/api/v1/agricultural/listings?lat=26.90&lon=81.20&radius_km=20"
    )
    assert spatial.status_code == 200
    assert spatial.json()["total"] == 1
    assert spatial.json()["items"][0]["id"] == listing1["id"]

    # Farmer saves favourite & compares both listings
    save_resp = await api_client.post(
        f"/api/v1/properties/{listing1['id']}/save",
        headers={"Authorization": f"Bearer {farmer_tok}"},
    )
    assert save_resp.status_code == 200
    assert save_resp.json()["saved"] is True

    saved_list = await api_client.get(
        "/api/v1/properties/saved",
        headers={"Authorization": f"Bearer {farmer_tok}"},
    )
    assert saved_list.status_code == 200
    assert saved_list.json()["total"] == 1

    cmp_resp = await api_client.get(
        f"/api/v1/agricultural/listings/compare?ids={listing1['id']}&ids={listing2['id']}"
    )
    assert cmp_resp.status_code == 200
    assert cmp_resp.json()["total"] == 2

    # Pause + delete lifecycle
    pause_resp = await api_client.post(
        f"/api/v1/agricultural/listings/{listing1['id']}/pause",
        headers={"Authorization": f"Bearer {owner1_tok}"},
    )
    assert pause_resp.status_code == 200
    assert pause_resp.json()["status"] == "paused"


async def test_commercial_vertical_enquiries_notifications_media_and_admin(
    api_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _bootstrap_marketplace_sqlite()
    _install_fake_auth(monkeypatch)
    monkeypatch.setenv("OBJECT_STORAGE_ENABLED", "true")
    get_settings.cache_clear()
    monkeypatch.setattr(
        "app.modules.properties.application.property_service._shared_service._client_factory",
        lambda _settings: _FakeStorageClient(),
    )

    farmer_id, farmer_tok = await _register_user(
        api_client, email="farmer2@kishaan.in", full_name="Farmer Two", role="farmer"
    )
    owner_id, owner_tok = await _register_user(
        api_client, email="bizowner@kishaan.in", full_name="Biz Owner", role="landowner"
    )
    biz_id, biz_tok = await _register_user(
        api_client, email="logistics@kishaan.in", full_name="Logistics Corp", role="business"
    )
    del farmer_id, biz_id
    _admin_id, admin_tok = await _seed_admin_user()

    # Owner creates a commercial warehouse listing (strictly separate from agri)
    comm_resp = await api_client.post(
        "/api/v1/commercial/listings",
        headers={"Authorization": f"Bearer {owner_tok}"},
        json={
            "title": "NH-48 Cold Storage & Warehouse Bay",
            "state_code": "IN-MH",
            "locality_text": "Chakan MIDC, Pune",
            "pincode": "410501",
            "commercial_category": "warehouse",
            "entered_area_value": "15000",
            "entered_area_unit": "sq_ft",
            "expected_rent_inr": "250000",
            "rent_period": "monthly",
            "clear_height_m": "11.5",
            "dock_count": 4,
            "power_load_kva": "150",
            "zoning_clu_status": "industrial",
            "publish_now": True,
        },
    )
    assert comm_resp.status_code == 201, comm_resp.text
    comm_id = comm_resp.json()["id"]

    # Agricultural search does NOT contain commercial listings
    assert (await api_client.get("/api/v1/agricultural/listings")).json()["total"] == 0
    # Commercial filter by category & dock count succeeds
    comm_search = await api_client.get(
        "/api/v1/commercial/listings?commercial_category=warehouse&min_dock_count=4"
    )
    assert comm_search.status_code == 200
    assert comm_search.json()["total"] == 1

    # Self-enquiry blocked 409
    self_enq = await api_client.post(
        "/api/v1/enquiries",
        headers={"Authorization": f"Bearer {owner_tok}"},
        json={"property_id": comm_id, "message": "Trying to enquire on my own listing."},
    )
    assert self_enq.status_code == 409

    # Business sends enquiry -> triggers notification to owner
    enq_resp = await api_client.post(
        "/api/v1/enquiries",
        headers={"Authorization": f"Bearer {biz_tok}"},
        json={
            "property_id": comm_id,
            "message": "Interested in 36-month cold chain lease starting next quarter.",
            "proposed_rent_inr": "240000",
            "proposed_duration_months": 36,
        },
    )
    assert enq_resp.status_code == 201, enq_resp.text
    enq_id = enq_resp.json()["id"]

    # Owner receives unread notification & enquiry
    notif_owner = await api_client.get(
        "/api/v1/notifications",
        headers={"Authorization": f"Bearer {owner_tok}"},
    )
    assert notif_owner.status_code == 200
    assert notif_owner.json()["unread_count"] == 1

    # Non-owner (farmer) blocked 403 from responding
    bad_reply = await api_client.patch(
        f"/api/v1/enquiries/{enq_id}/respond",
        headers={"Authorization": f"Bearer {farmer_tok}"},
        json={"status": "responded", "owner_response": "Unauthorized attempt"},
    )
    assert bad_reply.status_code == 403

    # Owner responds -> notifies business user
    reply = await api_client.patch(
        f"/api/v1/enquiries/{enq_id}/respond",
        headers={"Authorization": f"Bearer {owner_tok}"},
        json={"status": "shortlisted", "owner_response": "Site visit scheduled Tuesday 11 AM."},
    )
    assert reply.status_code == 200
    assert reply.json()["status"] == "shortlisted"

    notif_biz = await api_client.get(
        "/api/v1/notifications",
        headers={"Authorization": f"Bearer {biz_tok}"},
    )
    assert notif_biz.json()["unread_count"] == 1
    mark_all = await api_client.post(
        "/api/v1/notifications/read-all",
        headers={"Authorization": f"Bearer {biz_tok}"},
    )
    assert mark_all.status_code == 200
    assert mark_all.json()["marked_count"] == 1

    # Document security on property media: unscanned photo cannot be viewed publicly
    raw_bytes = b"\xff\xd8\xff\xe0TEST_JPEG"
    digest = hashlib.sha256(raw_bytes).hexdigest()
    unscanned_id = uuid.uuid4()
    clean_id = uuid.uuid4()
    factory = get_session_factory()
    async with AsyncUnitOfWork(factory) as uow:
        uow.session.add(
            StorageObject(
                id=unscanned_id,
                owner_user_id=owner_id,
                bucket_identifier="kishaan-private-dev",
                object_key=f"private/crop_farm_photo/2026/12/{unscanned_id}/a",
                storage_stage="private",
                category="crop_farm_photo",
                visibility="private",
                original_filename="photo1.jpg",
                declared_content_type="image/jpeg",
                detected_content_type="image/jpeg",
                declared_size_bytes=len(raw_bytes),
                file_size_bytes=len(raw_bytes),
                sha256_checksum=digest,
                upload_status="verified",
                verification_status="signature_verified",
                scan_status="not_scanned",
                metadata_stripped=False,
                upload_expires_at=datetime.now(UTC) + timedelta(minutes=5),
            )
        )
        uow.session.add(
            StorageObject(
                id=clean_id,
                owner_user_id=owner_id,
                bucket_identifier="kishaan-private-dev",
                object_key=f"private/crop_farm_photo/2026/12/{clean_id}/b",
                storage_stage="private",
                category="crop_farm_photo",
                visibility="private",
                original_filename="photo2.jpg",
                declared_content_type="image/jpeg",
                detected_content_type="image/jpeg",
                declared_size_bytes=len(raw_bytes),
                file_size_bytes=len(raw_bytes),
                sha256_checksum=digest,
                upload_status="verified",
                verification_status="signature_verified",
                scan_status="clean",
                metadata_stripped=True,
                upload_expires_at=datetime.now(UTC) + timedelta(minutes=5),
            )
        )
        await uow.commit()

    att_unscanned = await api_client.post(
        f"/api/v1/properties/{comm_id}/media",
        headers={"Authorization": f"Bearer {owner_tok}"},
        json={"asset_id": str(unscanned_id), "media_role": "photo"},
    )
    assert att_unscanned.status_code == 201
    unscanned_media_id = att_unscanned.json()["id"]

    # Non-owner blocked fail-closed when photo is unscanned & private
    assert (
        await api_client.get(
            f"/api/v1/properties/{comm_id}/media/{unscanned_media_id}/view-url",
            headers={"Authorization": f"Bearer {biz_tok}"},
        )
    ).status_code == 403

    # Attach clean photo; still blocked until admin marks public_approved
    att_clean = await api_client.post(
        f"/api/v1/properties/{comm_id}/media",
        headers={"Authorization": f"Bearer {owner_tok}"},
        json={"asset_id": str(clean_id), "media_role": "photo"},
    )
    assert att_clean.status_code == 201
    clean_media_id = att_clean.json()["id"]
    assert (
        await api_client.get(
            f"/api/v1/properties/{comm_id}/media/{clean_media_id}/view-url",
            headers={"Authorization": f"Bearer {biz_tok}"},
        )
    ).status_code == 403

    # Admin storage queue & public_approved promotion fails closed on unscanned, passes on clean
    assert (
        await api_client.post(
            f"/api/v1/admin/storage/assets/{unscanned_id}/visibility",
            headers={"Authorization": f"Bearer {admin_tok}"},
            json={"visibility": "public_approved", "reason": "Verify unscanned fail closed"},
        )
    ).status_code == 422

    prom = await api_client.post(
        f"/api/v1/admin/storage/assets/{clean_id}/visibility",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"visibility": "public_approved", "reason": "Approved clean photo for gallery"},
    )
    assert prom.status_code == 200
    assert (
        await api_client.get(
            f"/api/v1/properties/{comm_id}/media/{clean_media_id}/view-url",
            headers={"Authorization": f"Bearer {biz_tok}"},
        )
    ).status_code == 200

    # Admin moderation & user listing checks
    assert (
        await api_client.get(
            "/api/v1/admin/users", headers={"Authorization": f"Bearer {farmer_tok}"}
        )
    ).status_code == 403
    users_resp = await api_client.get(
        "/api/v1/admin/users", headers={"Authorization": f"Bearer {admin_tok}"}
    )
    assert users_resp.status_code == 200
    assert users_resp.json()["total"] >= 4

    mod_resp = await api_client.post(
        f"/api/v1/admin/listings/{comm_id}/moderate",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={
            "moderation_status": "rejected",
            "verification_tier": "document_submitted",
            "reason": "Missing CLU industrial document verification.",
        },
    )
    assert mod_resp.status_code == 200
    assert mod_resp.json()["listing"]["status"] == "paused"
    # Rejected listing disappears from public search immediately
    assert (await api_client.get("/api/v1/commercial/listings")).json()["total"] == 0
