"""Live PostgreSQL 16 + PostGIS 3.4 + Redis 7 Phase 3C integration tests (no SQLite)."""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from redis.asyncio import from_url as redis_from_url
from sqlalchemy import func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from alembic import command
from app.core.config import get_settings
from app.core.database import dispose_engine
from app.core.security import create_access_token, hash_token_sha256
from app.core.uow import AsyncUnitOfWork
from app.main import create_app
from app.modules.admin.infrastructure.models import AdministrativeRecord
from app.modules.properties.infrastructure.models import GeoState, LandMeasurement
from app.modules.storage.application.service import StorageService, get_storage_service_dep
from app.modules.storage.infrastructure.models import StorageObject
from app.modules.storage.infrastructure.rate_limiter import StorageRateLimiter
from app.modules.users.application.service import UserProfileService, get_user_profile_service_dep
from app.modules.users.infrastructure.models import Role, User, UserProfile, UserRole
from tests.test_phase_3c_unit_storage import (
    FakeR2StorageClient,
    _valid_pdf_bytes,
    _valid_png_bytes,
)

_ALEMBIC_INI = Path(__file__).resolve().parents[1] / "alembic.ini"


@pytest.mark.integration
@pytest.mark.asyncio
async def test_migration_0004_isolated_roundtrip_and_avatar_fk_set_null(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify isolated 0003->0004->0003->0004 roundtrip, constraints, and ON DELETE SET NULL."""
    base_url = get_settings().database_url
    assert base_url.startswith("postgresql+asyncpg://")

    parsed = make_url(base_url)
    temp_db = f"kishaan_mig3c_{uuid.uuid4().hex[:10]}"
    admin_url = parsed.set(database="postgres").render_as_string(hide_password=False)
    isolated_url = parsed.set(database=temp_db).render_as_string(hide_password=False)

    admin_engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        async with admin_engine.connect() as conn:
            await conn.execute(text(f'CREATE DATABASE "{temp_db}"'))

        monkeypatch.setenv("DATABASE_URL", isolated_url)
        get_settings.cache_clear()
        await dispose_engine()

        cfg = Config(str(_ALEMBIC_INI))
        await asyncio.to_thread(command.upgrade, cfg, "20261213_0003")
        await asyncio.to_thread(command.upgrade, cfg, "20261214_0004")

        iso_engine = create_async_engine(isolated_url)
        try:
            async with iso_engine.connect() as conn:
                tables = set(
                    (
                        await conn.scalars(
                            text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
                        )
                    ).all()
                )
                assert {"storage_objects", "storage_access_logs"}.issubset(tables)

                indexes = set(
                    (
                        await conn.scalars(
                            text(
                                "SELECT indexname FROM pg_indexes "
                                "WHERE tablename = 'storage_objects'"
                            )
                        )
                    ).all()
                )
                assert {
                    "ix_storage_objects_owner_created",
                    "ix_storage_objects_quota_active",
                    "ix_storage_objects_cleanup_sweep",
                    "ix_storage_objects_purge_pending",
                    "uq_storage_objects_owner_idemp",
                }.issubset(indexes)

            # Verify partial unique idempotency index & ON DELETE SET NULL on avatar_asset_id
            uid = uuid.uuid4()
            aid1 = uuid.uuid4()
            aid2 = uuid.uuid4()
            async with iso_engine.begin() as conn:
                await conn.execute(
                    text(
                        "INSERT INTO users "
                        "(id, email, is_phone_verified, is_active, token_version) "
                        "VALUES (:uid, 'pg3c@kishaan.in', true, true, 1)"
                    ),
                    {"uid": uid},
                )
                await conn.execute(
                    text(
                        "INSERT INTO storage_objects "
                        "(id, owner_user_id, bucket_identifier, object_key, category, "
                        "declared_content_type, declared_size_bytes, idempotency_key_hash, "
                        "upload_expires_at) VALUES "
                        "(:aid, :uid, 'kishaan-private-dev', 'private/a1', 'farmer_profile_image', "
                        "'image/png', 100, 'hash-same', now() + interval '5 minutes')"
                    ),
                    {"aid": aid1, "uid": uid},
                )
                await conn.execute(
                    text(
                        "INSERT INTO user_profiles (user_id, full_name, preferred_language, "
                        "avatar_asset_id) VALUES (:uid, 'A', 'en', :aid)"
                    ),
                    {"uid": uid, "aid": aid1},
                )

            # Duplicate non-null (owner_user_id, idempotency_key_hash) rejected by PG partial index
            with pytest.raises(DBAPIError):
                async with iso_engine.begin() as conn:
                    await conn.execute(
                        text(
                            "INSERT INTO storage_objects "
                            "(id, owner_user_id, bucket_identifier, object_key, category, "
                            "declared_content_type, declared_size_bytes, idempotency_key_hash, "
                            "upload_expires_at) VALUES "
                            "(:aid, :uid, 'kishaan-private-dev', 'private/a2', "
                            "'farmer_profile_image', 'image/png', 100, 'hash-same', "
                            "now() + interval '5 minutes')"
                        ),
                        {"aid": aid2, "uid": uid},
                    )

            # Deleting storage_objects row triggers ON DELETE SET NULL on avatar_asset_id
            async with iso_engine.begin() as conn:
                await conn.execute(
                    text("DELETE FROM storage_objects WHERE id = :aid"), {"aid": aid1}
                )
            async with iso_engine.connect() as conn:
                avatar = await conn.scalar(
                    text("SELECT avatar_asset_id FROM user_profiles WHERE user_id = :uid"),
                    {"uid": uid},
                )
                assert avatar is None
        finally:
            await iso_engine.dispose()

        # Downgrade 0004 -> 0003 cleanly preserving Phase 3A & 3B data
        await asyncio.to_thread(command.downgrade, cfg, "20261213_0003")
        iso_engine = create_async_engine(isolated_url)
        try:
            async with iso_engine.connect() as conn:
                tables = set(
                    (
                        await conn.scalars(
                            text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
                        )
                    ).all()
                )
                assert "storage_objects" not in tables
                assert "storage_access_logs" not in tables
                assert await conn.scalar(select(func.count()).select_from(GeoState)) == 36
                assert await conn.scalar(select(func.count()).select_from(LandMeasurement)) == 34
                assert await conn.scalar(select(func.count()).select_from(Role)) == 5
        finally:
            await iso_engine.dispose()

        # Re-upgrade cleanly back to head
        await asyncio.to_thread(command.upgrade, cfg, "head")
    finally:
        await dispose_engine()
        get_settings.cache_clear()
        async with admin_engine.connect() as conn:
            await conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = :db AND pid <> pg_backend_pid()"
                ),
                {"db": temp_db},
            )
            await conn.execute(text(f'DROP DATABASE IF EXISTS "{temp_db}"'))
        await admin_engine.dispose()


@pytest.fixture
async def isolated_phase3c_env(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[None]:
    """Provision isolated PostgreSQL 16 + PostGIS 3.4 at 0004 head + clean Redis 7 keys."""
    base_url = get_settings().database_url
    assert base_url.startswith("postgresql+asyncpg://")

    parsed = make_url(base_url)
    temp_db = f"kishaan_it3c_{uuid.uuid4().hex[:10]}"
    admin_url = parsed.set(database="postgres").render_as_string(hide_password=False)
    isolated_url = parsed.set(database=temp_db).render_as_string(hide_password=False)

    admin_engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        async with admin_engine.connect() as conn:
            await conn.execute(text(f'CREATE DATABASE "{temp_db}"'))

        monkeypatch.setenv("DATABASE_URL", isolated_url)
        get_settings.cache_clear()
        await dispose_engine()

        cfg = Config(str(_ALEMBIC_INI))
        await asyncio.to_thread(command.upgrade, cfg, "head")

        redis = redis_from_url(get_settings().redis_url, decode_responses=True)
        try:
            async for key in redis.scan_iter("*"):
                if str(key).startswith(("rl:storage:", "otp:", "rl:")):
                    await redis.delete(key)
        finally:
            await redis.aclose()

        yield
    finally:
        redis = redis_from_url(get_settings().redis_url, decode_responses=True)
        try:
            async for key in redis.scan_iter("*"):
                if str(key).startswith(("rl:storage:", "otp:", "rl:")):
                    await redis.delete(key)
        finally:
            await redis.aclose()
        await dispose_engine()
        get_settings.cache_clear()
        async with admin_engine.connect() as conn:
            await conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = :db AND pid <> pg_backend_pid()"
                ),
                {"db": temp_db},
            )
            await conn.execute(text(f'DROP DATABASE IF EXISTS "{temp_db}"'))
        await admin_engine.dispose()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_live_pg_for_update_advisory_quota_redis_zset_and_dpdp(
    isolated_phase3c_env: None,
) -> None:
    """Exercise live PG SELECT FOR UPDATE concurrency, advisory quota, Redis 7 ZSET, and DPDP."""
    del isolated_phase3c_env
    uid = uuid.uuid4()
    async with AsyncUnitOfWork() as uow:
        uow.repo_session.add(
            User(
                id=uid,
                phone_e164="+919822223333",
                is_phone_verified=True,
                is_active=True,
                token_version=1,
            )
        )
        uow.repo_session.add(
            UserProfile(user_id=uid, full_name="Live PG Farmer", preferred_language="mr")
        )
        uow.repo_session.add(
            UserRole(
                id=uuid.uuid4(),
                user_id=uid,
                role_code="farmer",
                assigned_by=uid,
                assigned_reason="integration test farmer",
            )
        )
        await uow.commit()
    token = create_access_token(str(uid), ["farmer"], token_version=1)

    fake_r2 = FakeR2StorageClient()
    app = create_app()
    real_limiter = StorageRateLimiter()
    storage_svc = StorageService(storage_client=fake_r2, rate_limiter=real_limiter)
    user_svc = UserProfileService(storage_client=fake_r2)
    app.dependency_overrides[get_storage_service_dep] = lambda: storage_svc
    app.dependency_overrides[get_user_profile_service_dep] = lambda: user_svc

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        # 1. Initiate upload -> real Redis 7 ZSET keys created with positive TTL
        init_resp = await c.post(
            "/api/v1/storage/uploads",
            json={
                "category": "farmer_profile_image",
                "declared_content_type": "image/png",
                "declared_size_bytes": len(_valid_png_bytes()),
                "original_filename": "pg_avatar.png",
            },
            headers={"Authorization": f"Bearer {token}"},
        )
        assert init_resp.status_code == 201
        avatar_id = init_resp.json()["asset_id"]
        put_info = fake_r2.put_calls[-1]
        fake_r2.seed_object(
            bucket=put_info["bucket"], key=put_info["key"], data=_valid_png_bytes()
        )

        # Verify live Redis 7 rate limit keys (both per-user and per-IP ZSETs) have TTL > 0
        ip_hash = hash_token_sha256("127.0.0.1")
        rclient = redis_from_url(get_settings().redis_url, decode_responses=True)
        try:
            assert await rclient.ttl(f"rl:storage:up:user:{uid}") > 0
            assert await rclient.ttl(f"rl:storage:up:ip:{ip_hash}") > 0
        finally:
            await rclient.aclose()

        # 2. Live PostgreSQL SELECT FOR UPDATE 5-way concurrent /complete race
        fake_r2.head_delay_seconds = 0.08
        race = await asyncio.gather(
            *[
                c.post(
                    f"/api/v1/storage/uploads/{avatar_id}/complete",
                    headers={"Authorization": f"Bearer {token}"},
                )
                for _ in range(5)
            ]
        )
        fake_r2.head_delay_seconds = 0.0
        assert [r.status_code for r in race].count(200) == 1
        assert [r.status_code for r in race].count(409) == 4
        for r in race:
            if r.status_code == 409:
                assert r.headers.get("Retry-After") == "2"

        # Unscanned/unstripped image must be rejected for avatar (422) & download (409)
        assert (
            await c.patch(
                "/api/v1/users/me",
                json={"avatar_asset_id": avatar_id},
                headers={"Authorization": f"Bearer {token}"},
            )
        ).status_code == 422
        assert (
            await c.get(
                f"/api/v1/storage/assets/{avatar_id}/download-url",
                headers={"Authorization": f"Bearer {token}"},
            )
        ).status_code == 409

        # Advance PG asset through clean scan + sanitized state, then verify download & avatar
        async with AsyncUnitOfWork() as uow:
            await uow.execute(
                text(
                    "UPDATE storage_objects SET scan_status = 'clean', metadata_stripped = true "
                    "WHERE id = :aid"
                ),
                {"aid": uuid.UUID(avatar_id)},
            )
            await uow.commit()

        # Link verified, clean, sanitized avatar + get download-url (checks Redis dl ZSET)
        assert (
            await c.patch(
                "/api/v1/users/me",
                json={"avatar_asset_id": avatar_id},
                headers={"Authorization": f"Bearer {token}"},
            )
        ).status_code == 200
        dl_resp = await c.get(
            f"/api/v1/storage/assets/{avatar_id}/download-url",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert dl_resp.status_code == 200
        rclient = redis_from_url(get_settings().redis_url, decode_responses=True)
        try:
            assert await rclient.ttl(f"rl:storage:dl:user:{uid}") > 0
        finally:
            await rclient.aclose()

        # 3. Advisory lock quota serialization under concurrent upload burst (max_assets=3)
        os.environ["OBJECT_STORAGE_QUOTA_MAX_ASSETS"] = "3"
        get_settings.cache_clear()
        try:
            burst = await asyncio.gather(
                *[
                    c.post(
                        "/api/v1/storage/uploads",
                        json={
                            "category": "land_ownership_document",
                            "declared_content_type": "application/pdf",
                            "declared_size_bytes": len(_valid_pdf_bytes("1.7")),
                            "original_filename": f"deed_{idx}.pdf",
                        },
                        headers={"Authorization": f"Bearer {token}"},
                    )
                    for idx in range(5)
                ]
            )
            statuses = [r.status_code for r in burst]
            # 1 avatar already active -> strictly 2 new succeed (total=3), 3 rejected 403
            assert statuses.count(201) == 2
            assert statuses.count(403) == 3

            # Put one new upload on legal_hold -> verify DPDP withdraw-consent on PG 16
            held_resp = next(r for r in burst if r.status_code == 201)
            held_uuid = uuid.UUID(held_resp.json()["asset_id"])
            held_put = next(
                p for p in fake_r2.put_calls if held_uuid.hex in p["key"]
            )
            fake_r2.seed_object(
                bucket=held_put["bucket"], key=held_put["key"], data=_valid_pdf_bytes("1.7")
            )
            assert (
                await c.post(
                    f"/api/v1/storage/uploads/{held_uuid}/complete",
                    headers={"Authorization": f"Bearer {token}"},
                )
            ).status_code == 200
        finally:
            os.environ.pop("OBJECT_STORAGE_QUOTA_MAX_ASSETS", None)
            get_settings.cache_clear()

        async with AsyncUnitOfWork() as uow:
            row = await uow.repo_session.get(StorageObject, held_uuid)
            assert row is not None
            row.legal_hold = True
            await uow.commit()

        assert (
            await c.post(
                "/api/v1/users/me/withdraw-consent",
                headers={"Authorization": f"Bearer {token}"},
            )
        ).status_code == 200

    async with AsyncUnitOfWork() as uow:
        held_after = await uow.repo_session.get(StorageObject, held_uuid)
        assert held_after is not None
        assert held_after.owner_access_revoked is True
        assert held_after.original_filename == "[ERASED]"
        av_after = await uow.repo_session.get(StorageObject, uuid.UUID(avatar_id))
        assert av_after is not None and av_after.upload_status == "deleted"
        records = list(
            (
                await uow.repo_session.scalars(
                    select(AdministrativeRecord).where(AdministrativeRecord.target_id == str(uid))
                )
            ).all()
        )
        assert len(records) >= 1
