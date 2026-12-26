"""Ephemeral local FastAPI + SQLite + FakeR2 test server for Stage 3D-5 Playwright E2E.

Does NOT modify backend source files; wires real KISHAAN FastAPI routers, Argon2id,
JWT signing, HttpOnly cookie rotation, CSRF guards, RBAC, and SQLAlchemy UoW over an
isolated temporary SQLite DB and safe in-memory R2/Redis E2E adapters.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import sys
import tempfile
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

# Isolate environment cleanly before importing services/api/app
_REPO_ROOT = Path(__file__).resolve().parents[3]
_API_ROOT = _REPO_ROOT / "services" / "api"
if str(_API_ROOT) not in sys.path:
    sys.path.insert(0, str(_API_ROOT))

_TMP_DIR = tempfile.TemporaryDirectory(prefix="kishaan_pw_e2e_", ignore_cleanup_errors=True)
_DB_PATH = (Path(_TMP_DIR.name) / "e2e.db").as_posix()

os.environ["APP_ENV"] = "local"
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_DB_PATH}"
os.environ["COOKIE_SECURE"] = "false"
os.environ["CORS_ORIGINS"] = '["http://127.0.0.1:3108","http://localhost:3108"]'
os.environ["TRUSTED_PROXY_CIDRS"] = '["127.0.0.1/32"]'
os.environ["TRUSTED_PROXY_COUNT"] = "1"
os.environ["OBJECT_STORAGE_ENABLED"] = "true"
os.environ["OTP_DELIVERY_ENABLED"] = "false"
os.environ["JWT_SECRET_KEY"] = "e2e-only-local-playwright-secret-key-32-chars"

import uvicorn  # noqa: E402
from fastapi import HTTPException, Request  # noqa: E402
from sqlalchemy import event, text  # noqa: E402
from sqlalchemy import inspect as sa_inspect  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402
from sqlalchemy.orm.attributes import set_committed_value  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.core.database import Base, get_engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.core.uow import AsyncUnitOfWork  # noqa: E402
from app.main import create_app  # noqa: E402
from app.modules.admin.infrastructure.models import AdministrativeRecord  # noqa: E402
from app.modules.agricultural.infrastructure.models import (  # noqa: E402
    AgriculturalCrop,
    AgriculturalProperty,
    AgriScheme,
    CropRequirement,
)
from app.modules.auth import router as auth_router_mod  # noqa: E402
from app.modules.auth.application.service import AuthService  # noqa: E402
from app.modules.auth.infrastructure.models import AuthAuditLog, RefreshToken  # noqa: E402
from app.modules.auth.infrastructure.redis_security import RedisSecurityStore  # noqa: E402
from app.modules.commercial.infrastructure.models import CommercialProperty  # noqa: E402
from app.modules.enquiries.infrastructure.models import PropertyEnquiry  # noqa: E402
from app.modules.notifications.infrastructure.models import (  # noqa: E402
    Notification,
    OutboxEvent,
)
from app.modules.properties.infrastructure.models import (  # noqa: E402
    Property,
    PropertyMedia,
    SavedProperty,
)
from app.modules.storage.application.service import (  # noqa: E402
    StorageService,
    get_storage_service_dep,
)
from app.modules.storage.domain.policies import sha256_hex_to_base64  # noqa: E402
from app.modules.storage.domain.storage_client import (  # noqa: E402
    ObjectHeadMetadata,
    PresignedUploadData,
    PutObjectMetadata,
)
from app.modules.storage.infrastructure.models import (  # noqa: E402
    StorageAccessLog,
    StorageObject,
)
from app.modules.storage.infrastructure.rate_limiter import StorageRateLimiter  # noqa: E402
from app.modules.users.infrastructure.models import (  # noqa: E402
    CANONICAL_ROLE_CODES,
    Role,
    User,
    UserProfile,
    UserRole,
)
from app.modules.worker.domain.schemas import (  # noqa: E402
    WorkerHeartbeatStatus,
    WorkerJobStatus,
    WorkerJobType,
)
from app.modules.worker.infrastructure.models import WorkerHeartbeat, WorkerJob  # noqa: E402


class _E2EInMemoryRedis(RedisSecurityStore):
    def __init__(self) -> None:
        super().__init__(client=None)
        self._windows: dict[str, list[int]] = {}
        self._failures: dict[str, int] = {}
        self._locks: set[str] = set()

    def reset_rate_limits(self) -> None:
        self._windows.clear()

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
        return 900 if account_hash in self._locks else 0

    async def record_login_failure(self, account_hash: str) -> int:
        val = self._failures.get(account_hash, 0) + 1
        self._failures[account_hash] = val
        if val >= 20:
            self._locks.add(account_hash)
        return val

    async def clear_login_failures(self, account_hash: str) -> None:
        self._failures.pop(account_hash, None)
        self._locks.discard(account_hash)


class _E2EStorageRateLimiter(StorageRateLimiter):
    def __init__(self) -> None:
        super().__init__(client=None)

    async def enforce_upload_limits(self, *, user_id: uuid.UUID, ip_hash: str) -> None:
        del user_id, ip_hash

    async def enforce_download_limit(self, *, user_id: uuid.UUID) -> None:
        del user_id


class _E2EFakeR2Client:
    """In-memory ObjectStorageClient minting https://r2-e2e.kishaan.test presigned URLs."""

    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], tuple[bytes, str, str | None]] = {}

    def put_raw(self, *, bucket: str, key: str, data: bytes) -> None:
        etag = hashlib.md5(data, usedforsecurity=False).hexdigest()
        b64 = sha256_hex_to_base64(hashlib.sha256(data).hexdigest())
        self.objects[(bucket, key)] = (data, etag, b64)

    def generate_presigned_put(
        self,
        *,
        bucket: str,
        key: str,
        content_type: str,
        expires_in_seconds: int,
        checksum_sha256_b64: str | None = None,
    ) -> PresignedUploadData:
        headers: dict[str, str] = {"Content-Type": content_type}
        if checksum_sha256_b64 is not None:
            headers["x-amz-checksum-sha256"] = checksum_sha256_b64
        url = (
            f"https://r2-e2e.kishaan.test/{bucket}/{key}"
            f"?X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Expires={expires_in_seconds}"
            "&X-Amz-Signature=e2esig"
        )
        return PresignedUploadData(upload_url=url, required_headers=headers)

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
        return (
            f"https://r2-e2e.kishaan.test/{bucket}/{key}"
            f"?X-Amz-Expires={expires_in_seconds}&X-Amz-Signature=e2eget"
        )

    async def head_object(self, *, bucket: str, key: str) -> ObjectHeadMetadata | None:
        item = self.objects.get((bucket, key))
        if item is None:
            return None
        data, etag, b64 = item
        return ObjectHeadMetadata(
            content_length=len(data),
            etag=etag,
            checksum_sha256_b64=b64,
        )

    async def get_object_range(
        self,
        *,
        bucket: str,
        key: str,
        byte_start: int = 0,
        byte_end: int = 8191,
    ) -> bytes:
        item = self.objects.get((bucket, key))
        if item is None:
            return b""
        return item[0][byte_start : byte_end + 1]

    async def get_object_stream(
        self,
        *,
        bucket: str,
        key: str,
        max_bytes: int,
        chunk_size: int = 65_536,
    ) -> AsyncIterator[bytes]:
        from app.core.errors import DomainValidationError, NotFoundError

        item = self.objects.get((bucket, key))
        if item is None:
            raise NotFoundError("Missing E2E storage object.")
        total = 0
        for offset in range(0, len(item[0]), chunk_size):
            piece = item[0][offset : offset + chunk_size]
            total += len(piece)
            if total > max_bytes:
                raise DomainValidationError("Streamed object exceeded max_bytes.")
            yield piece

    async def copy_object(
        self,
        *,
        bucket: str,
        source_key: str,
        dest_key: str,
        expected_etag: str,
        checksum_algorithm: str | None = None,
    ) -> None:
        del checksum_algorithm
        src = self.objects[(bucket, source_key)]
        assert src[1] == expected_etag
        self.objects[(bucket, dest_key)] = src

    async def put_object(
        self,
        *,
        bucket: str,
        key: str,
        source_key: str | None = None,
        data: bytes,
        content_type: str,
        checksum_sha256_b64: str | None = None,
    ) -> PutObjectMetadata:
        del source_key, content_type
        etag = hashlib.md5(data, usedforsecurity=False).hexdigest()
        b64 = checksum_sha256_b64 or sha256_hex_to_base64(hashlib.sha256(data).hexdigest())
        self.objects[(bucket, key)] = (data, etag, b64)
        return PutObjectMetadata(
            content_length=len(data),
            etag=etag,
            checksum_sha256_b64=b64,
        )

    async def delete_object(self, *, bucket: str, key: str) -> None:
        self.objects.pop((bucket, key), None)


_SQLITE_SPATIAL_COMPAT_DDL = (
    """
    CREATE TABLE IF NOT EXISTS geo_states (
        state_code VARCHAR(10) PRIMARY KEY,
        lgd_code INTEGER UNIQUE NOT NULL,
        entity_type VARCHAR(24) NOT NULL,
        name_en VARCHAR(120) UNIQUE NOT NULL,
        localized_names_json TEXT NOT NULL DEFAULT '{}',
        centroid TEXT NULL,
        is_active BOOLEAN NOT NULL DEFAULT 1,
        source_reference VARCHAR(255) NOT NULL,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS geo_districts (
        district_code VARCHAR(32) PRIMARY KEY,
        state_code VARCHAR(10) NOT NULL REFERENCES geo_states(state_code),
        lgd_code INTEGER UNIQUE NOT NULL,
        name_en VARCHAR(160) NOT NULL,
        localized_names_json TEXT NOT NULL DEFAULT '{}',
        agro_climatic_zone VARCHAR(120) NULL,
        centroid TEXT NULL,
        is_active BOOLEAN NOT NULL DEFAULT 1,
        source_reference VARCHAR(255) NOT NULL,
        data_checksum VARCHAR(64) NULL,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS geo_subdistricts (
        subdistrict_code VARCHAR(32) PRIMARY KEY,
        district_code VARCHAR(32) NOT NULL,
        state_code VARCHAR(10) NOT NULL,
        lgd_code INTEGER UNIQUE NOT NULL,
        local_admin_term VARCHAR(32) NOT NULL DEFAULT 'tehsil',
        name_en VARCHAR(160) NOT NULL,
        localized_names_json TEXT NOT NULL DEFAULT '{}',
        centroid TEXT NULL,
        is_active BOOLEAN NOT NULL DEFAULT 1,
        source_reference VARCHAR(255) NOT NULL,
        data_checksum VARCHAR(64) NULL,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS geo_villages (
        village_code VARCHAR(32) PRIMARY KEY,
        subdistrict_code VARCHAR(32) NOT NULL,
        district_code VARCHAR(32) NOT NULL,
        state_code VARCHAR(10) NOT NULL,
        lgd_code INTEGER UNIQUE NOT NULL,
        locality_type VARCHAR(24) NOT NULL DEFAULT 'village',
        pincode VARCHAR(6) NULL,
        name_en VARCHAR(180) NOT NULL,
        localized_names_json TEXT NOT NULL DEFAULT '{}',
        centroid TEXT NULL,
        is_active BOOLEAN NOT NULL DEFAULT 1,
        source_reference VARCHAR(255) NOT NULL,
        data_checksum VARCHAR(64) NULL,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS land_measurements (
        id TEXT PRIMARY KEY,
        unit_code VARCHAR(40) NOT NULL,
        display_name VARCHAR(100) NOT NULL,
        state_code VARCHAR(10) NULL,
        district_code VARCHAR(32) NULL,
        sq_meters_factor NUMERIC(20, 9) NOT NULL,
        source_reference VARCHAR(255) NOT NULL,
        notes TEXT NULL,
        is_active BOOLEAN NOT NULL DEFAULT 1,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS mandi_markets (
        id TEXT PRIMARY KEY,
        state_code VARCHAR(10) NOT NULL,
        district_code VARCHAR(32) NOT NULL,
        apmc_code VARCHAR(64) UNIQUE NOT NULL,
        market_name VARCHAR(200) NOT NULL,
        location TEXT NULL,
        data_source VARCHAR(160) NOT NULL,
        source_reference VARCHAR(255) NOT NULL,
        is_active BOOLEAN NOT NULL DEFAULT 1,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS mandi_price_snapshots (
        id TEXT PRIMARY KEY,
        mandi_id TEXT NOT NULL,
        crop_id TEXT NULL,
        commodity_raw_name VARCHAR(160) NOT NULL,
        variety VARCHAR(160) NULL,
        arrival_date DATE NOT NULL,
        min_price_inr_quintal NUMERIC(12, 2) NOT NULL,
        modal_price_inr_quintal NUMERIC(12, 2) NOT NULL,
        max_price_inr_quintal NUMERIC(12, 2) NOT NULL,
        data_source VARCHAR(160) NOT NULL,
        source_reference VARCHAR(255) NOT NULL,
        ingested_at DATETIME NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS weather_observations_forecasts (
        id TEXT PRIMARY KEY,
        state_code VARCHAR(10) NOT NULL,
        district_code VARCHAR(32) NOT NULL,
        subdistrict_code VARCHAR(32) NULL,
        forecast_date DATE NOT NULL,
        provider VARCHAR(120) NOT NULL,
        temp_min_c NUMERIC(5, 2) NULL,
        temp_max_c NUMERIC(5, 2) NULL,
        rainfall_mm NUMERIC(8, 2) NULL,
        humidity_pct NUMERIC(5, 2) NULL,
        wind_kmph NUMERIC(6, 2) NULL,
        advisory_flags_json TEXT NOT NULL DEFAULT '{}',
        source_reference VARCHAR(255) NOT NULL,
        observed_at DATETIME NOT NULL,
        valid_until DATETIME NOT NULL
    )
    """,
)


async def _init_e2e_database() -> dict[str, str]:
    @event.listens_for(Session, "loaded_as_persistent")
    def _sqlite_attach_utc(_session: Session, instance: object) -> None:
        mapper = sa_inspect(type(instance)).mapper
        for col_attr in mapper.column_attrs:
            val = getattr(instance, col_attr.key, None)
            if isinstance(val, datetime) and val.tzinfo is None:
                set_committed_value(instance, col_attr.key, val.replace(tzinfo=UTC))

    db_url = get_settings().database_url
    if (
        not db_url.startswith("sqlite+aiosqlite:///")
        or "kishaan_pw_e2e_" not in db_url
        or "kishaan_recovery_20261222" in db_url
        or "postgresql" in db_url.lower()
    ):
        raise RuntimeError("Unsafe database URL rejected by E2E isolation guard.")

    target_tables = [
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
        AgriculturalCrop.__table__,
        CropRequirement.__table__,
        AgriScheme.__table__,
        Property.__table__,
        AgriculturalProperty.__table__,
        CommercialProperty.__table__,
        PropertyMedia.__table__,
        SavedProperty.__table__,
        PropertyEnquiry.__table__,
    ]
    engine = get_engine()

    @event.listens_for(engine.sync_engine, "connect")
    def _register_sqlite_spatial_shims(dbapi_conn: Any, _record: Any) -> None:
        for fn_name in ("AsBinary", "ST_AsBinary", "AsEWKB", "ST_AsEWKB"):
            dbapi_conn.create_function(fn_name, 1, lambda val: val)

    async with engine.begin() as conn:
        await conn.run_sync(lambda sync_conn: Base.metadata.create_all(sync_conn, target_tables))
        for ddl in _SQLITE_SPATIAL_COMPAT_DDL:
            await conn.execute(text(ddl))

    farmer_id = uuid.UUID("11111111-1111-4111-8111-abcdef111111")
    admin_id = uuid.UUID("22222222-2222-4222-8222-abcdef222222")
    erasure_user_id = uuid.UUID("33333333-3333-4333-8333-abcdef333333")

    async with AsyncUnitOfWork() as uow:
        for role_code, desc in CANONICAL_ROLE_CODES:
            uow.repo_session.add(Role(role_code=role_code, description=desc))

        for uid, email, pwd, name, role in (
            (farmer_id, "e2e-farmer@kishaan.test", "FarmerPass!2026", "Ramesh E2E", "farmer"),
            (admin_id, "e2e-admin@kishaan.test", "AdminPass!2026", "Admin E2E", "admin"),
            (erasure_user_id, "e2e-erase@kishaan.test", "ErasePass!2026", "DPDP Test", "farmer"),
        ):
            uow.repo_session.add(
                User(
                    id=uid,
                    email=email,
                    password_hash=hash_password(pwd),
                    is_phone_verified=True,
                    is_active=True,
                )
            )
            uow.repo_session.add(UserProfile(user_id=uid, full_name=name, preferred_language="en"))
            uow.repo_session.add(
                UserRole(
                    id=uuid.uuid4(),
                    user_id=uid,
                    role_code=role,
                    assigned_by=None,
                    assigned_reason="Playwright E2E test fixture",
                )
            )

        uow.repo_session.add(
            AdministrativeRecord(
                id=uuid.uuid4(),
                actor_user_id=admin_id,
                action="role_grant",
                target_entity="user",
                target_id=str(farmer_id),
                reason="Initial E2E governance baseline fixture",
                before_state_json={"roles": ["farmer"]},
                after_state_json={"roles": ["farmer"]},
                request_id="e2e-seed-1",
            )
        )

        # Canonical Geo States & Districts (non-PostGIS SQLite compat)
        for code, lgd, etype, name_en, loc in (
            ("IN-MH", 27, "state", "Maharashtra", json.dumps({"en": "Maharashtra", "mr": "महाराष्ट्र"})),
            ("IN-UP", 9, "state", "Uttar Pradesh", json.dumps({"en": "Uttar Pradesh", "hi": "उत्तर प्रदेश"})),
            ("IN-JK", 1, "union_territory", "Jammu and Kashmir", json.dumps({"en": "Jammu and Kashmir", "ur": "جموں و کشمیر"})),
        ):
            await uow.execute(
                text(
                    "INSERT INTO geo_states (state_code, lgd_code, entity_type, name_en, localized_names_json, is_active, source_reference) "
                    "VALUES (:code, :lgd, :etype, :name, :loc, 1, 'LGD Official Registry')"
                ),
                {"code": code, "lgd": lgd, "etype": etype, "name": name_en, "loc": loc},
            )

        for dcode, scode, lgd, name_en, loc in (
            ("IN-LGD-D-490", "IN-MH", 490, "Pune", json.dumps({"en": "Pune"})),
            ("IN-LGD-D-10", "IN-JK", 10, "Srinagar", json.dumps({"en": "Srinagar", "ur": "سری نگر"})),
        ):
            await uow.execute(
                text(
                    "INSERT INTO geo_districts (district_code, state_code, lgd_code, name_en, localized_names_json, is_active, source_reference) "
                    "VALUES (:dcode, :scode, :lgd, :name, :loc, 1, 'LGD Official Registry')"
                ),
                {"dcode": dcode, "scode": scode, "lgd": lgd, "name": name_en, "loc": loc},
            )

        # Land measurements
        for unit_code, display, scode, factor, src in (
            ("sq_m", "Square Metre", None, Decimal("1.000000000"), "SI Statutory Standard"),
            ("hectare", "Hectare", None, Decimal("10000"), "SI Statutory Standard"),
            ("acre", "Acre", None, Decimal("4046.8564224"), "Survey of India"),
            ("sq_ft", "Square Foot", None, Decimal("0.09290304"), "SI Statutory Standard"),
            ("pucca_bigha", "Pucca Bigha (Uttar Pradesh)", "IN-UP", Decimal("2529.285264"), "UP Revenue Code"),
            ("bigha", "Bigha (Maharashtra)", "IN-MH", Decimal("1618.742569"), "Maharashtra Revenue Code"),
        ):
            await uow.execute(
                text(
                    "INSERT INTO land_measurements (id, unit_code, display_name, state_code, district_code, sq_meters_factor, source_reference, is_active) "
                    "VALUES (:id, :u, :d, :s, NULL, :f, :src, 1)"
                ),
                {"id": uuid.uuid4().hex, "u": unit_code, "d": display, "s": scode, "f": str(factor), "src": src},
            )

        await uow.commit()

    return {"farmer_id": str(farmer_id), "admin_id": str(admin_id), "erasure_user_id": str(erasure_user_id)}


def build_e2e_app() -> Any:
    fake_r2 = _E2EFakeR2Client()
    e2e_redis = _E2EInMemoryRedis()
    app = create_app()
    auth_router_mod._auth_service = AuthService(redis_store=e2e_redis)
    storage_service = StorageService(
        client_factory=lambda _s: fake_r2,
        rate_limiter=_E2EStorageRateLimiter(),
    )
    app.dependency_overrides[get_storage_service_dep] = lambda: storage_service

    @app.post("/__e2e__/r2-put/{bucket}/{key:path}")
    async def _e2e_r2_put(bucket: str, key: str, request: Request) -> dict[str, Any]:
        body = await request.body()
        fake_r2.put_raw(bucket=bucket, key=key, data=body)
        return {"stored_bytes": len(body), "bucket": bucket, "key": key}

    @app.post("/__e2e__/scan-clean/{asset_id}")
    async def _e2e_scan_clean(asset_id: uuid.UUID) -> dict[str, str]:
        async with AsyncUnitOfWork() as uow:
            row = await uow.repo_session.get(StorageObject, asset_id)
            if row is not None:
                row.scan_status = "clean"
                row.scan_engine = "e2e-clean-stub"
                row.scan_completed_at = datetime.now(UTC)
            await uow.commit()
        return {"asset_id": str(asset_id), "scan_status": "clean"}

    @app.post("/__e2e__/agri-fixtures")
    async def _e2e_toggle_agri_fixtures(request: Request) -> dict[str, str]:
        payload = await request.json()
        mode = str(payload.get("mode", "empty"))
        now = datetime.now(UTC)
        async with AsyncUnitOfWork() as uow:
            await uow.execute(text("DELETE FROM mandi_price_snapshots"))
            await uow.execute(text("DELETE FROM mandi_markets"))
            await uow.execute(text("DELETE FROM weather_observations_forecasts"))
            await uow.execute(text("DELETE FROM agri_schemes"))
            if mode == "populated":
                mandi_id = uuid.uuid4().hex
                await uow.execute(
                    text(
                        "INSERT INTO mandi_markets (id, state_code, district_code, apmc_code, market_name, data_source, source_reference, is_active) "
                        "VALUES (:id, 'IN-JK', 'IN-LGD-D-10', 'APMC-SGR-01', 'Parimpora Mandi', 'eNAM', 'agmarknet.gov.in', 1)"
                    ),
                    {"id": mandi_id},
                )
                await uow.execute(
                    text(
                        "INSERT INTO mandi_price_snapshots (id, mandi_id, crop_id, commodity_raw_name, variety, arrival_date, min_price_inr_quintal, modal_price_inr_quintal, max_price_inr_quintal, data_source, source_reference, ingested_at) "
                        "VALUES (:id, :mid, NULL, 'Apple', 'Delicious', :adate, 3200.00, 4100.00, 4900.00, 'eNAM', 'agmarknet.gov.in/2026-12-14', :ing)"
                    ),
                    {
                        "id": uuid.uuid4().hex,
                        "mid": mandi_id,
                        "adate": date(2026, 12, 14).isoformat(),
                        "ing": now.isoformat(),
                    },
                )
                await uow.execute(
                    text(
                        "INSERT INTO weather_observations_forecasts (id, state_code, district_code, subdistrict_code, forecast_date, provider, temp_min_c, temp_max_c, rainfall_mm, humidity_pct, advisory_flags_json, source_reference, observed_at, valid_until) "
                        "VALUES (:id, 'IN-JK', 'IN-LGD-D-10', NULL, :fdate, 'IMD_AGRI', 1.50, 9.00, 2.40, 72.00, '{}', 'IMD GKMS Bulletin Srinagar', :obs, :val)"
                    ),
                    {
                        "id": uuid.uuid4().hex,
                        "fdate": date(2026, 12, 14).isoformat(),
                        "obs": (now - timedelta(hours=36)).isoformat(),
                        "val": (now - timedelta(hours=1)).isoformat(),
                    },
                )
                uow.repo_session.add(
                    AgriScheme(
                        id=uuid.uuid4(),
                        scheme_code="PM-KISAN",
                        scope="central_all_india",
                        state_code=None,
                        title_en="PM-KISAN Samman Nidhi",
                        localized_titles_json={"ur": "پی ایم کسان سمان ندھی"},
                        summary_en="Direct income support.",
                        localized_summaries_json={},
                        benefit_category="credit",
                        eligibility_criteria_json={},
                        official_portal_url="https://pmkisan.gov.in/Home",
                        last_verified_at=now,
                        is_active=True,
                    )
                )
            await uow.commit()
        return {"mode": mode}

    @app.post("/__e2e__/worker-fixtures")
    async def _e2e_seed_worker_fixtures(request: Request) -> dict[str, Any]:
        settings = get_settings()
        if settings.app_env != "local" or "kishaan_pw_e2e_" not in settings.database_url:
            raise HTTPException(status_code=403, detail="E2E fixture endpoint disabled.")

        payload = await request.json()
        e2e_redis.reset_rate_limits()
        preset = str(payload.get("preset", "empty"))
        allowed_presets = frozenset(
            {"empty", "healthy", "degraded", "mixed_health", "jobs_matrix", "retry_suite"}
        )
        if preset not in allowed_presets:
            raise HTTPException(status_code=422, detail="Unsupported worker fixture preset.")

        now = datetime.now(UTC)
        farmer_id = uuid.UUID("11111111-1111-4111-8111-abcdef111111")
        worker_ids: list[str] = []
        job_ids: dict[str, str] = {}
        asset_ids: dict[str, str] = {}

        async with AsyncUnitOfWork() as uow:
            # Clear prior synthetic worker and fixture storage rows cleanly
            await uow.execute(
                text(
                    "UPDATE storage_objects SET last_scan_job_id = NULL "
                    "WHERE last_scan_job_id IS NOT NULL"
                )
            )
            await uow.execute(text("DELETE FROM worker_jobs"))
            await uow.execute(text("DELETE FROM worker_heartbeats"))
            await uow.execute(
                text(
                    "DELETE FROM storage_objects WHERE bucket_identifier = 'kishaan-e2e-private'"
                )
            )
            await uow.execute(
                text(
                    "DELETE FROM administrative_records "
                    "WHERE request_id IS NULL OR request_id != 'e2e-seed-1'"
                )
            )

            def _make_storage_asset(
                *,
                label: str,
                upload_status: str = "verified",
                verification_status: str = "signature_verified",
                scan_status: str = "failed",
                owner_access_revoked: bool = False,
                deleted_at: datetime | None = None,
                legal_hold: bool = False,
                metadata_stripped: bool = False,
            ) -> uuid.UUID:
                aid = uuid.uuid4()
                asset_ids[label] = str(aid)
                uow.repo_session.add(
                    StorageObject(
                        id=aid,
                        owner_user_id=farmer_id,
                        bucket_identifier="kishaan-e2e-private",
                        object_key=f"quarantine/{farmer_id}/{aid}",
                        storage_stage="quarantine" if upload_status != "deleted" else "purged",
                        category="land_ownership_document",
                        visibility="private",
                        original_filename=f"e2e-{label}.pdf",
                        declared_content_type="application/pdf",
                        detected_content_type="application/pdf",
                        declared_size_bytes=1024,
                        file_size_bytes=1024 if upload_status == "verified" else None,
                        upload_status=upload_status,
                        verification_status=verification_status,
                        scan_status=scan_status,
                        metadata_stripped=metadata_stripped,
                        legal_hold=legal_hold,
                        owner_access_revoked=owner_access_revoked,
                        upload_expires_at=now + timedelta(hours=1),
                        uploaded_at=now - timedelta(minutes=5)
                        if upload_status == "verified"
                        else None,
                        verified_at=now - timedelta(minutes=4)
                        if upload_status == "verified"
                        else None,
                        deleted_at=deleted_at,
                    )
                )
                return aid

            if preset in {"healthy", "degraded", "mixed_health"}:
                if preset in {"healthy", "mixed_health"}:
                    wid = "worker-e2e-healthy-1"
                    worker_ids.append(wid)
                    uow.repo_session.add(
                        WorkerHeartbeat(
                            worker_id=wid,
                            started_at=now - timedelta(hours=2),
                            last_heartbeat_at=now - timedelta(seconds=5),
                            last_reconcile_at=now - timedelta(minutes=3),
                            av_engine_version="ClamAV 1.4.2-e2e",
                            av_signature_date=now - timedelta(hours=2),
                            av_freshness_ok=True,
                            inflight_jobs=1,
                            version="0.4.0-e2e",
                            status=WorkerHeartbeatStatus.HEALTHY.value,
                        )
                    )
                if preset in {"degraded", "mixed_health"}:
                    wid_deg = "worker-e2e-degraded-2"
                    worker_ids.append(wid_deg)
                    uow.repo_session.add(
                        WorkerHeartbeat(
                            worker_id=wid_deg,
                            started_at=now - timedelta(hours=3),
                            last_heartbeat_at=now - timedelta(seconds=10),
                            av_engine_version="ClamAV 1.4.2-e2e",
                            av_signature_date=now - timedelta(hours=48),
                            av_freshness_ok=False,
                            inflight_jobs=0,
                            version="0.4.0-e2e",
                            status=WorkerHeartbeatStatus.DEGRADED.value,
                        )
                    )
                if preset == "mixed_health":
                    wid_stale = "worker-e2e-stale-3"
                    worker_ids.append(wid_stale)
                    uow.repo_session.add(
                        WorkerHeartbeat(
                            worker_id=wid_stale,
                            started_at=now - timedelta(hours=6),
                            last_heartbeat_at=now - timedelta(hours=1),
                            av_engine_version="ClamAV 1.4.2-e2e",
                            av_signature_date=now - timedelta(hours=2),
                            av_freshness_ok=True,
                            inflight_jobs=0,
                            version="0.4.0-e2e",
                            status=WorkerHeartbeatStatus.HEALTHY.value,
                        )
                    )

            elif preset == "jobs_matrix":
                wid = "worker-e2e-jobs-1"
                worker_ids.append(wid)
                uow.repo_session.add(
                    WorkerHeartbeat(
                        worker_id=wid,
                        started_at=now - timedelta(hours=1),
                        last_heartbeat_at=now - timedelta(seconds=4),
                        av_engine_version="ClamAV 1.4.2-e2e",
                        av_signature_date=now - timedelta(hours=1),
                        av_freshness_ok=True,
                        inflight_jobs=2,
                        version="0.4.0-e2e",
                        status=WorkerHeartbeatStatus.HEALTHY.value,
                    )
                )
                # Bounded deterministic matrix of 28 jobs (> 25 page limit) for filtering/pagination
                for idx in range(28):
                    jid = uuid.uuid4()
                    created = now - timedelta(minutes=30 - idx)
                    if idx == 27:
                        aid = _make_storage_asset(label="matrix_dlq", scan_status="failed")
                        jtype = WorkerJobType.SCAN_AND_SANITIZE_ASSET.value
                        jstatus = WorkerJobStatus.DEAD_LETTER.value
                        key = f"matrix_dlq_{idx}"
                        jpayload: dict[str, Any] = {
                            "asset_id": str(aid),
                            "bucket": "secret-internal-bucket-leak-check",
                            "object_key": "private/top-secret-key-leak-check.pdf",
                        }
                        err_code = "AV_SCAN_TIMEOUT"
                        err_detail = (
                            "Scanner timeout on https://r2-e2e.kishaan.test/leak?X-Amz-Signature=deadbeef "
                            "Authorization: Bearer topsecretjwt123"
                        )
                    elif idx in {25, 26}:
                        jtype = WorkerJobType.PURGE_R2_OBJECT.value
                        jstatus = WorkerJobStatus.DEAD_LETTER.value
                        key = f"matrix_purge_dlq_{idx}"
                        jpayload = {
                            "bucket": "kishaan-e2e-private",
                            "object_key": f"quarantine/{farmer_id}/orphan-{idx}",
                            "reason": "superseded_original",
                            "asset_id": str(uuid.uuid4()),
                        }
                        err_code = "DPO_PENDING"
                        err_detail = "Purge blocked pending formal approval"
                    elif idx in {22, 23, 24}:
                        jtype = WorkerJobType.RELAY_OUTBOX.value
                        jstatus = WorkerJobStatus.QUEUED.value
                        key = f"matrix_queued_{idx}"
                        jpayload = {"outbox_id": str(uuid.uuid4())}
                        err_code = None
                        err_detail = None
                    else:
                        jtype = WorkerJobType.SCAN_AND_SANITIZE_ASSET.value
                        jstatus = WorkerJobStatus.SUCCEEDED.value
                        key = f"matrix_succeeded_{idx}"
                        jpayload = {"asset_id": str(uuid.uuid4())}
                        err_code = None
                        err_detail = None

                    job_ids[key] = str(jid)
                    uow.repo_session.add(
                        WorkerJob(
                            id=jid,
                            job_type=jtype,
                            status=jstatus,
                            idempotency_key=f"e2e-matrix-{idx}",
                            payload_json=jpayload,
                            priority=100,
                            attempts=5 if jstatus == WorkerJobStatus.DEAD_LETTER.value else 1,
                            max_attempts=5,
                            available_at=created,
                            worker_id=wid if jstatus == WorkerJobStatus.SUCCEEDED.value else None,
                            last_error_code=err_code,
                            last_error_detail=err_detail,
                            request_id=f"req-matrix-{idx}",
                            completed_at=created
                            if jstatus == WorkerJobStatus.SUCCEEDED.value
                            else None,
                            created_at=created,
                            updated_at=created,
                        )
                    )

            elif preset == "retry_suite":
                wid = "worker-e2e-retry-1"
                worker_ids.append(wid)
                uow.repo_session.add(
                    WorkerHeartbeat(
                        worker_id=wid,
                        started_at=now - timedelta(hours=1),
                        last_heartbeat_at=now - timedelta(seconds=5),
                        av_engine_version="ClamAV 1.4.2-e2e",
                        av_signature_date=now - timedelta(hours=1),
                        av_freshness_ok=True,
                        inflight_jobs=0,
                        version="0.4.0-e2e",
                        status=WorkerHeartbeatStatus.HEALTHY.value,
                    )
                )

                eligible_asset_id = _make_storage_asset(label="eligible", scan_status="failed")
                deleted_asset_id = _make_storage_asset(
                    label="deleted",
                    upload_status="deleted",
                    scan_status="failed",
                    deleted_at=now - timedelta(minutes=2),
                )
                unverified_asset_id = _make_storage_asset(
                    label="unverified",
                    upload_status="initiated",
                    verification_status="pending",
                    scan_status="failed",
                )
                revoked_asset_id = _make_storage_asset(
                    label="revoked",
                    scan_status="failed",
                    owner_access_revoked=True,
                )
                infected_asset_id = _make_storage_asset(
                    label="infected",
                    verification_status="quarantined",
                    scan_status="infected",
                )
                clean_asset_id = _make_storage_asset(
                    label="already_clean",
                    scan_status="clean",
                )
                purge_orphan_asset_id = uuid.uuid4()
                asset_ids["purge_dpo"] = str(purge_orphan_asset_id)

                retry_specs: list[tuple[str, str, str, dict[str, Any], str | None, str | None, int]] = [
                    (
                        "eligible_dlq",
                        WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,
                        WorkerJobStatus.DEAD_LETTER.value,
                        {"asset_id": str(eligible_asset_id)},
                        "AV_TIMEOUT",
                        "Transient scanner timeout",
                        10,
                    ),
                    (
                        "deleted_dlq",
                        WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,
                        WorkerJobStatus.DEAD_LETTER.value,
                        {"asset_id": str(deleted_asset_id)},
                        "SCAN_FAILED",
                        "Deleted object candidate",
                        9,
                    ),
                    (
                        "unverified_dlq",
                        WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,
                        WorkerJobStatus.DEAD_LETTER.value,
                        {"asset_id": str(unverified_asset_id)},
                        "SCAN_FAILED",
                        "Unverified object candidate",
                        8,
                    ),
                    (
                        "revoked_dlq",
                        WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,
                        WorkerJobStatus.DEAD_LETTER.value,
                        {"asset_id": str(revoked_asset_id)},
                        "SCAN_FAILED",
                        "Revoked consent candidate",
                        7,
                    ),
                    (
                        "infected_dlq",
                        WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,
                        WorkerJobStatus.DEAD_LETTER.value,
                        {"asset_id": str(infected_asset_id)},
                        "MALWARE_DETECTED",
                        "Quarantined threat candidate",
                        6,
                    ),
                    (
                        "clean_dlq",
                        WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,
                        WorkerJobStatus.DEAD_LETTER.value,
                        {"asset_id": str(clean_asset_id)},
                        "SCAN_STALE",
                        "Already clean candidate",
                        5,
                    ),
                    (
                        "purge_dpo_dlq",
                        WorkerJobType.PURGE_R2_OBJECT.value,
                        WorkerJobStatus.DEAD_LETTER.value,
                        {
                            "bucket": "kishaan-e2e-private",
                            "object_key": f"private/{farmer_id}/superseded-orig",
                            "reason": "superseded_original",
                            "asset_id": str(purge_orphan_asset_id),
                        },
                        "DPO_APPROVAL_REQUIRED",
                        "Missing formal DPO approval",
                        4,
                    ),
                    (
                        "queued_ineligible",
                        WorkerJobType.RELAY_OUTBOX.value,
                        WorkerJobStatus.QUEUED.value,
                        {"outbox_id": str(uuid.uuid4())},
                        None,
                        None,
                        3,
                    ),
                ]

                for label, jtype, jstatus, jpayload, err_code, err_detail, age_min in retry_specs:
                    jid = uuid.uuid4()
                    job_ids[label] = str(jid)
                    ts = now - timedelta(minutes=age_min)
                    uow.repo_session.add(
                        WorkerJob(
                            id=jid,
                            job_type=jtype,
                            status=jstatus,
                            idempotency_key=f"e2e-retry-{label}",
                            payload_json=jpayload,
                            priority=100,
                            attempts=5 if jstatus == WorkerJobStatus.DEAD_LETTER.value else 0,
                            max_attempts=5,
                            available_at=ts,
                            last_error_code=err_code,
                            last_error_detail=err_detail,
                            request_id=f"req-{label}",
                            created_at=ts,
                            updated_at=ts,
                        )
                    )

            await uow.commit()

        return {
            "preset": preset,
            "worker_ids": worker_ids,
            "job_ids": job_ids,
            "asset_ids": asset_ids,
        }

    return app


e2e_app = build_e2e_app()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8108)
    args = parser.parse_args()
    asyncio.run(_init_e2e_database())
    uvicorn.run(e2e_app, host="127.0.0.1", port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
