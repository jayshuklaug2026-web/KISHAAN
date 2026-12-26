"""Live PostgreSQL 16 + PostGIS 3.4 + Redis 7 Phase 3B integration tests (no SQLite/mocks)."""

from __future__ import annotations

import asyncio
import hmac as stdlib_hmac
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
from app.core.database import dispose_engine, get_session_factory
from app.core.errors import ConflictError, TooManyRequestsError
from app.core.security import hash_token_sha256
from app.core.uow import AsyncUnitOfWork
from app.main import create_app
from app.modules.admin.infrastructure.models import AdministrativeRecord
from app.modules.auth.application.service import AuthService
from app.modules.auth.domain.schemas import OtpVerifyPayload
from app.modules.auth.infrastructure.models import AuthAuditLog, RefreshToken
from app.modules.auth.infrastructure.redis_security import RedisSecurityStore
from app.modules.notifications.domain.otp_transport import OtpDispatchResult
from app.modules.properties.infrastructure.models import GeoDistrict, GeoState, LandMeasurement
from app.modules.users.infrastructure.models import Role, User
from scripts.bootstrap_admin import BootstrapOptions, run_bootstrap

_ALEMBIC_INI = Path(__file__).resolve().parents[1] / "alembic.ini"


@pytest.mark.integration
@pytest.mark.asyncio
async def test_migration_0003_isolated_roundtrip_roles_and_append_only_trigger(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify isolated 0001->0002->0003->0002->0003 roundtrip and Phase 3A preservation."""
    base_url = get_settings().database_url
    assert base_url.startswith("postgresql+asyncpg://")

    parsed = make_url(base_url)
    temp_db = f"kishaan_mig3b_{uuid.uuid4().hex[:10]}"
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
        await asyncio.to_thread(command.upgrade, cfg, "20261213_0002")
        await asyncio.to_thread(command.upgrade, cfg, "20261213_0003")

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
                expected = {
                    "users",
                    "roles",
                    "user_roles",
                    "user_profiles",
                    "refresh_tokens",
                    "auth_audit_logs",
                    "administrative_records",
                    "outbox_events",
                }
                assert expected.issubset(tables)

                roles = set((await conn.scalars(select(Role.role_code))).all())
                assert roles == {"farmer", "landowner", "business", "verifier", "admin"}

            # Test lowercase functional unique index & append-only trigger
                actor_id = uuid.uuid4()
                rec_id = uuid.uuid4()
                async with iso_engine.begin() as conn:
                    await conn.execute(
                        text(
                            "INSERT INTO users "
                            "(id, email, is_phone_verified, is_active, token_version) "
                            "VALUES (:uid, 'TrigTest@Kishaan.in', true, true, 1)"
                        ),
                        {"uid": actor_id},
                    )
                    await conn.execute(
                        text(
                            "INSERT INTO administrative_records "
                            "(id, actor_user_id, action, target_entity, target_id, reason) "
                            "VALUES (:rid, :uid, 'bootstrap_initial_admin', 'user', :tid, "
                            "'initial system bootstrap audit')"
                        ),
                        {"rid": rec_id, "uid": actor_id, "tid": str(actor_id)},
                    )

                with pytest.raises(DBAPIError):
                    async with iso_engine.begin() as conn:
                        await conn.execute(
                            text(
                                "INSERT INTO users "
                                "(id, email, is_phone_verified, is_active, token_version) "
                                "VALUES (:uid, 'trigtest@kishaan.in', true, true, 1)"
                            ),
                            {"uid": uuid.uuid4()},
                        )

                with pytest.raises(DBAPIError):
                    async with iso_engine.begin() as conn:
                        await conn.execute(
                            text("UPDATE administrative_records SET reason = 'tampered reason'"),
                        )

                with pytest.raises(DBAPIError):
                    async with iso_engine.begin() as conn:
                        await conn.execute(
                            text("DELETE FROM administrative_records"),
                        )
        finally:
            await iso_engine.dispose()

        # Downgrade 0003 -> 0002 cleanly preserving Phase 3A data
        await asyncio.to_thread(command.downgrade, cfg, "20261213_0002")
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
                assert "users" not in tables
                assert "administrative_records" not in tables
                assert await conn.scalar(select(func.count()).select_from(GeoState)) == 36
                assert await conn.scalar(select(func.count()).select_from(LandMeasurement)) == 34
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
async def isolated_phase3b_env(
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[None]:
    """Provision an isolated PostgreSQL DB at head (0003) + clean live Redis 7 keys."""
    base_url = get_settings().database_url
    assert base_url.startswith("postgresql+asyncpg://")

    parsed = make_url(base_url)
    temp_db = f"kishaan_it3b_{uuid.uuid4().hex[:10]}"
    admin_url = parsed.set(database="postgres").render_as_string(hide_password=False)
    isolated_url = parsed.set(database=temp_db).render_as_string(hide_password=False)

    admin_engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        async with admin_engine.connect() as conn:
            await conn.execute(text(f'CREATE DATABASE "{temp_db}"'))

        monkeypatch.setenv("DATABASE_URL", isolated_url)
        monkeypatch.setenv("CORS_ORIGINS", "http://localhost:3000,https://kishaan.in")
        get_settings.cache_clear()
        await dispose_engine()

        cfg = Config(str(_ALEMBIC_INI))
        await asyncio.to_thread(command.upgrade, cfg, "head")

        # Flush live Redis auth/otp keys before & after isolated run
        redis = redis_from_url(get_settings().redis_url, decode_responses=True)
        try:
            async for key in redis.scan_iter("*"):
                if str(key).startswith(("otp:", "rl:")):
                    await redis.delete(key)
        finally:
            await redis.aclose()

        yield
    finally:
        redis = redis_from_url(get_settings().redis_url, decode_responses=True)
        try:
            async for key in redis.scan_iter("*"):
                if str(key).startswith(("otp:", "rl:")):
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
async def test_live_redis7_otp_request_inflight_5way_verify_and_lockout(
    isolated_phase3b_env: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exercise live Redis 7 Hash Lua scripts, TTL EXPIRE, try/finally unlock, and 5-way race."""
    del isolated_phase3b_env
    captured_otps: list[str] = []

    class _CapturingTransport:
        async def send_otp(
            self,
            *,
            phone_e164: str,
            otp_code: str,
            ttl_seconds: int,
            request_id: str | None = None,
        ) -> OtpDispatchResult:
            del phone_e164, ttl_seconds
            captured_otps.append(otp_code)
            await asyncio.sleep(0.08)
            return OtpDispatchResult(provider_request_id=f"mock-{request_id}", accepted=True)

    auth_svc = AuthService(otp_transport=_CapturingTransport())

    # 1. Parallel otp:request -> strictly 1 dispatches, concurrent duplicate gets 409 Retry-After: 2
    async def _req(rid: str) -> str:
        try:
            await auth_svc.request_otp(
                raw_phone="+919811112222",
                client_ip="198.51.100.20",
                idempotency_key=None,
                request_id=rid,
            )
            return "202"
        except ConflictError as exc:
            assert exc.headers == {"Retry-After": "2"}
            return "409"

    outcomes = await asyncio.gather(_req("r1"), _req("r2"))
    assert outcomes.count("202") == 1
    assert outcomes.count("409") == 1
    assert len(captured_otps) == 1

    # Verify ZSET rate-limit keys carry positive TTL in Redis 7 (`S2-05`)
    settings = get_settings()
    rclient = redis_from_url(settings.redis_url, decode_responses=True)
    try:
        phone_hash = hash_token_sha256("+919811112222")
        assert await rclient.ttl(f"rl:otp:phone:{phone_hash}") > 0
        assert await rclient.ttl(f"otp:chal:{phone_hash}") > 0
        assert await rclient.ttl(f"otp:cd:{phone_hash}") > 0
    finally:
        await rclient.aclose()

    # 2. Verify owner-safe try/finally vlock release if compare_digest raises unexpectedly (`T3-04`)
    def _boom(*_a: object) -> bool:
        raise RuntimeError("injected compare_digest crash")

    monkeypatch.setattr(stdlib_hmac, "compare_digest", _boom)
    with pytest.raises(RuntimeError, match="injected"):
        await auth_svc.verify_otp_and_login(
            payload=OtpVerifyPayload(phone_e164="+919811112222", otp_code=captured_otps[0]),
            client_ip="198.51.100.20",
            user_agent="pytest",
            request_id="req-boom",
        )
    monkeypatch.undo()

    # Check vlock released immediately -> 5-way concurrent valid OTP succeeds strictly ONCE (`200`)
    async def _verify_race(i: int) -> str:
        try:
            await auth_svc.verify_otp_and_login(
                payload=OtpVerifyPayload(phone_e164="+919811112222", otp_code=captured_otps[0]),
                client_ip="198.51.100.20",
                user_agent="pytest",
                request_id=f"vr-{i}",
            )
            return "200"
        except ConflictError:
            return "409"
        except Exception:
            return "401"

    race_res = await asyncio.gather(*(_verify_race(i) for i in range(5)))
    assert race_res.count("200") == 1
    assert all(code in {"401", "409"} for code in race_res if code != "200")

    # 3. 5 invalid attempts on fresh OTP lock out on 5th failure -> 429 (`900s`)
    captured_otps.clear()
    await auth_svc.request_otp(
        raw_phone="+919822223333",
        client_ip="198.51.100.21",
        idempotency_key=None,
        request_id="req-lock-setup",
    )
    wrong_otp = "000000" if captured_otps[0] != "000000" else "999999"
    for attempt_no in range(1, 5):
        with pytest.raises(Exception) as exc:
            await auth_svc.verify_otp_and_login(
                payload=OtpVerifyPayload(phone_e164="+919822223333", otp_code=wrong_otp),
                client_ip="198.51.100.21",
                user_agent="pytest",
                request_id=f"bad-{attempt_no}",
            )
        assert exc.value.__class__.__name__ == "UnauthorizedError"

    with pytest.raises(TooManyRequestsError) as lock_exc:
        await auth_svc.verify_otp_and_login(
            payload=OtpVerifyPayload(phone_e164="+919822223333", otp_code=wrong_otp),
            client_ip="198.51.100.21",
            user_agent="pytest",
            request_id="bad-5-lock",
        )
    assert lock_exc.value.headers is not None
    assert int(lock_exc.value.headers["Retry-After"]) >= 800

    # Verify failed-auth persisted rows exist in live PostgreSQL auth_audit_logs
    async with AsyncUnitOfWork(get_session_factory()) as uow:
        locked_cnt = await uow.scalar(
            select(func.count())
            .select_from(AuthAuditLog)
            .where(AuthAuditLog.event_type == "otp_locked_out")
        )
        assert int(locked_cnt or 0) >= 1


@pytest.mark.integration
@pytest.mark.asyncio
async def test_live_postgres_zero_grace_5way_refresh_csrf_and_revocation(
    isolated_phase3b_env: None,
) -> None:
    """Verify pg_advisory_xact_lock 5-way refresh race (`1/5 200`, `4/5 401` family revoked)."""
    del isolated_phase3b_env
    settings = get_settings()
    redis_client = redis_from_url(settings.redis_url, decode_responses=True)
    try:
        # Store challenge directly via RedisSecurityStore so test stays fast & deterministic
        store = RedisSecurityStore(client=redis_client)
        salt = uuid.uuid4().hex
        otp = "654321"
        p_hash = hash_token_sha256("+919833334444")
        await store.store_otp_challenge(
            phone_hash=p_hash,
            salt=salt,
            expected_hash=hash_token_sha256(f"{salt}:{otp}"),
            ttl_seconds=300,
        )
    finally:
        await redis_client.aclose()

    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        verify_resp = await client.post(
            "/api/v1/auth/otp/verify",
            json={"phone_e164": "+919833334444", "otp_code": "654321"},
        )
        assert verify_resp.status_code == 200
        t1_cookie = verify_resp.cookies.get(settings.refresh_cookie_name)
        assert t1_cookie

        # CSRF checks must reject missing/cross-site Origin even in test (`S2-06`)
        cookie_hdr = f"{settings.refresh_cookie_name}={t1_cookie}"
        no_origin = await client.post(
            "/api/v1/auth/refresh",
            headers={"Cookie": cookie_hdr},
        )
        assert no_origin.status_code == 403
        cross_site = await client.post(
            "/api/v1/auth/refresh",
            headers={
                "Origin": "https://kishaan.in",
                "Sec-Fetch-Site": "cross-site",
                "Cookie": cookie_hdr,
            },
        )
        assert cross_site.status_code == 403

        # 5-way simultaneous refresh using T1 against live PostgreSQL advisory lock
        async def _fire_refresh() -> tuple[int, str | None]:
            resp = await client.post(
                "/api/v1/auth/refresh",
                headers={
                    "Origin": "https://kishaan.in",
                    "Sec-Fetch-Site": "same-site",
                    "Cookie": cookie_hdr,
                },
            )
            return resp.status_code, resp.cookies.get(settings.refresh_cookie_name)

        results = await asyncio.gather(*(_fire_refresh() for _ in range(5)))
        statuses = [s for s, _ in results]
        assert statuses.count(200) == 1
        assert statuses.count(401) == 4

        # Winner's successor T2 MUST also be revoked now because concurrent reuse revoked family_id!
        successor_cookies = [c for s, c in results if s == 200 and c]
        assert len(successor_cookies) == 1
        after_reuse = await client.post(
            "/api/v1/auth/refresh",
            headers={
                "Origin": "https://kishaan.in",
                "Sec-Fetch-Site": "same-site",
                "Cookie": f"{settings.refresh_cookie_name}={successor_cookies[0]}",
            },
        )
        assert after_reuse.status_code == 401

        async with AsyncUnitOfWork(get_session_factory()) as uow:
            revoked_tokens = list(
                (await uow.scalars(select(RefreshToken))).all()
            )
            assert len(revoked_tokens) == 2
            assert all(tok.revoked_at is not None for tok in revoked_tokens)
            assert any(tok.revoked_reason == "reuse_detected" for tok in revoked_tokens)


@pytest.mark.integration
@pytest.mark.asyncio
async def test_live_users_pan_india_rbac_last_admin_dpdp_withdraw_and_bootstrap(
    isolated_phase3b_env: None,
) -> None:
    """Exercise concurrent bootstrap, promote, Pan-India FK profile, last-admin, DPDP erasure."""
    del isolated_phase3b_env

    # 1. Concurrent admin bootstrap lock test (`S2-04`, `T3-05`)
    opts = BootstrapOptions(
        email="root.admin@kishaan.in",
        password="BootstrapStrong#2026!",
        full_name="Root Administrator",
        reason="initial_system_bootstrap",
    )
    boot_codes = await asyncio.gather(run_bootstrap(opts), run_bootstrap(opts))
    assert sorted(boot_codes) == [0, 2]

    # Seed official Pune district (490) for Pan-India geo validation
    async with AsyncUnitOfWork(get_session_factory()) as uow:
        uow.session.add(
            GeoDistrict(
                district_code="IN-LGD-D-490",
                state_code="IN-MH",
                lgd_code=490,
                name_en="Pune",
                source_reference="lgdirectory.gov.in",
            )
        )
        await uow.commit()

    # Load root admin ID
    async with AsyncUnitOfWork(get_session_factory()) as uow:
        admin_user = await uow.scalar(select(User).where(User.email == "root.admin@kishaan.in"))
        assert admin_user is not None
        admin_id = admin_user.id

    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # Login as root admin
        admin_login = await client.post(
            "/api/v1/auth/login",
            json={"identifier": "root.admin@kishaan.in", "password": "BootstrapStrong#2026!"},
        )
        assert admin_login.status_code == 200
        admin_jwt = admin_login.json()["access_token"]
        admin_headers = {"Authorization": f"Bearer {admin_jwt}"}

        # Last-admin demotion blocked (`422`)
        demote_res = await client.post(
            f"/api/v1/admin/users/{admin_id}/roles",
            headers=admin_headers,
            json={"action": "revoke", "role_code": "admin", "reason": "test last admin guard"},
        )
        assert demote_res.status_code == 422

        # Register normal user via OTP & Redis
        redis_client = redis_from_url(get_settings().redis_url, decode_responses=True)
        try:
            store = RedisSecurityStore(client=redis_client)
            salt = uuid.uuid4().hex
            await store.store_otp_challenge(
                phone_hash=hash_token_sha256("+919844445555"),
                salt=salt,
                expected_hash=hash_token_sha256(f"{salt}:112233"),
                ttl_seconds=300,
            )
        finally:
            await redis_client.aclose()

        farmer_verify = await client.post(
            "/api/v1/auth/otp/verify",
            json={
                "phone_e164": "+919844445555",
                "otp_code": "112233",
                "dpdp_consent_version": "v2.0",
                "preferred_language": "mr",
            },
        )
        assert farmer_verify.status_code == 200
        farmer_id = uuid.UUID(farmer_verify.json()["user_id"])
        farmer_headers = {"Authorization": f"Bearer {farmer_verify.json()['access_token']}"}

        # Non-admin blocked from admin endpoints (`403`)
        forb = await client.get("/api/v1/admin/audit-logs", headers=farmer_headers)
        assert forb.status_code == 403

        # Pan-India profile PATCH across 28+8 (Maharashtra + Pune works; wrong state blocked `422`)
        bad_geo = await client.patch(
            "/api/v1/users/me",
            headers=farmer_headers,
            json={"state_code": "IN-LA", "district_code": "IN-LGD-D-490"},
        )
        assert bad_geo.status_code == 422

        ok_geo = await client.patch(
            "/api/v1/users/me",
            headers=farmer_headers,
            json={
                "full_name": "Kishaan Farmer",
                "state_code": "IN-MH",
                "district_code": "IN-LGD-D-490",
                "pincode": "411001",
            },
        )
        assert ok_geo.status_code == 200
        assert ok_geo.json()["state_code"] == "IN-MH"

        # Promote existing user safely using explicit CLI --force-grant --mode promote-existing
        promo_exit = await run_bootstrap(
            BootstrapOptions(
                force_grant=True,
                mode="promote-existing",
                target_user_id=farmer_id,
                actor_user_id=admin_id,
                reason="Verified regional administrator promotion",
            )
        )
        assert promo_exit == 0

        # Audit logs list via admin API
        audits = await client.get("/api/v1/admin/audit-logs", headers=admin_headers)
        assert audits.status_code == 200
        assert len(audits.json()["items"]) >= 2

        # Password provisioning + login + logout (`204` clears cookie & revokes family)
        pwd_set = await client.post(
            "/api/v1/auth/password",
            headers=farmer_headers,
            json={"new_password": "FarmerStrong#2026!"},
        )
        assert pwd_set.status_code == 204
        # Password update increments token_version, invalidating pre-change JWT
        stale_me = await client.get("/api/v1/users/me", headers=farmer_headers)
        assert stale_me.status_code == 401

        pwd_login = await client.post(
            "/api/v1/auth/login",
            json={"identifier": "+919844445555", "password": "FarmerStrong#2026!"},
        )
        assert pwd_login.status_code == 200
        fresh_farmer_headers = {"Authorization": f"Bearer {pwd_login.json()['access_token']}"}
        cookie_name = get_settings().refresh_cookie_name
        login_rt = pwd_login.cookies.get(cookie_name)
        assert login_rt
        logout_res = await client.post(
            "/api/v1/auth/logout",
            headers={
                "Origin": "https://kishaan.in",
                "Sec-Fetch-Site": "same-site",
                "Cookie": f"{cookie_name}={login_rt}",
            },
        )
        assert logout_res.status_code == 204
        post_logout_refresh = await client.post(
            "/api/v1/auth/refresh",
            headers={
                "Origin": "https://kishaan.in",
                "Sec-Fetch-Site": "same-site",
                "Cookie": f"{cookie_name}={login_rt}",
            },
        )
        assert post_logout_refresh.status_code == 401

        # DPDP consent withdrawal -> anonymizes PII, revokes tokens, retains audit FK
        withdraw_res = await client.post(
            "/api/v1/users/me/withdraw-consent", headers=fresh_farmer_headers
        )
        assert withdraw_res.status_code == 200
        assert withdraw_res.json()["status"] == "anonymized"

        # Token revoked cleanly (token_version incremented + anonymized_at set -> 401)
        after_withdraw = await client.get("/api/v1/users/me", headers=fresh_farmer_headers)
        assert after_withdraw.status_code == 401

        async with AsyncUnitOfWork(get_session_factory()) as uow:
            erased_user = await uow.scalar(select(User).where(User.id == farmer_id))
            assert erased_user is not None
            assert erased_user.phone_e164 is None
            assert erased_user.anonymized_at is not None
            audit_rows = list(
                (
                    await uow.scalars(
                        select(AdministrativeRecord).where(
                            AdministrativeRecord.actor_user_id == farmer_id
                        )
                    )
                ).all()
            )
            assert len(audit_rows) == 1
