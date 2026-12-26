"""Phase 3B security, crypto, transport, failure-injection, and policy unit tests."""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import jwt
import pytest
from pydantic import ValidationError
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import ResponseError
from sqlalchemy.exc import OperationalError

from app.core.config import Settings, get_settings
from app.core.errors import (
    ConflictError,
    DomainValidationError,
    ExternalServiceUnavailableError,
    ForbiddenError,
    TooManyRequestsError,
    UnauthorizedError,
)
from app.core.logging import REDACTED_VALUE, redact_pii_processor
from app.core.security import (
    create_access_token,
    hash_password,
    normalize_email,
    validate_password_strength,
    verify_access_token,
)
from app.core.uow import AsyncUnitOfWork
from app.modules.admin.application.service import AdminService
from app.modules.admin.domain.schemas import (
    AdminRoleMutationRequest,
    assert_no_raw_pii_in_mapping,
    assert_no_raw_pii_in_text,
)
from app.modules.auth.application.dependencies import get_current_user
from app.modules.auth.application.service import AuthService
from app.modules.auth.domain.security_helpers import (
    extract_client_ip,
    validate_csrf_headers,
    validate_india_mobile_e164,
)
from app.modules.auth.infrastructure.redis_security import (
    RedisSecurityStore,
    evaluate_memory_thresholds,
)
from app.modules.notifications.domain.otp_transport import (
    OtpDispatchResult,
    OtpTransportAmbiguousError,
    OtpTransportPreSendError,
)
from app.modules.notifications.infrastructure.models import OutboxEvent
from app.modules.notifications.infrastructure.msg91_transport import (
    DisabledOrTestOtpTransport,
    Msg91OtpTransport,
    build_otp_transport,
)
from app.modules.users.application.service import UserProfileService


class _FakeAsyncRequest:
    def __init__(
        self,
        *,
        peer_host: str = "198.51.100.1",
        headers: dict[str, str] | None = None,
    ) -> None:
        self.client = type("_Client", (), {"host": peer_host})()
        self.headers = headers or {}


class _InMemoryRedisStore(RedisSecurityStore):
    """Lightweight deterministic in-memory store for isolated unit failure-injection tests."""

    def __init__(self) -> None:
        super().__init__(client=None)
        self.rate_counts: dict[str, int] = {}
        self.budget: dict[str, int] = {}
        self.challenges: dict[str, dict[str, str]] = {}
        self.cooldowns: dict[str, int] = {}
        self.idemp: dict[str, str] = {}
        self.inflight: dict[str, str] = {}
        self.reconcile: dict[str, str] = {}
        self.locks: dict[str, int] = {}
        self.fail_post_uow2_exc: Exception | None = None

    async def check_rate_limit(
        self, *, key: str, now_ms: int, window_seconds: int, max_requests: int
    ) -> bool:
        del now_ms, window_seconds
        cnt = self.rate_counts.get(key, 0)
        if cnt >= max_requests:
            return False
        self.rate_counts[key] = cnt + 1
        return True

    async def check_otp_lock_and_cooldown(self, phone_hash: str) -> tuple[str | None, int]:
        if phone_hash in self.locks:
            return "LOCKED", self.locks[phone_hash]
        if phone_hash in self.cooldowns:
            return "COOLDOWN", self.cooldowns[phone_hash]
        return None, 0

    async def get_idempotency_status(self, idemp_hash: str) -> str | None:
        return self.idemp.get(idemp_hash)

    async def set_idempotency_status(
        self, idemp_hash: str, status_value: str, ttl_seconds: int = 60
    ) -> None:
        del ttl_seconds
        if self.fail_post_uow2_exc is not None:
            raise self.fail_post_uow2_exc
        self.idemp[idemp_hash] = status_value

    async def acquire_inflight(self, phone_hash: str, ttl_seconds: int = 10) -> str | None:
        del ttl_seconds
        if phone_hash in self.inflight:
            return None
        tok = uuid.uuid4().hex
        self.inflight[phone_hash] = tok
        return tok

    async def release_inflight(self, phone_hash: str, token: str) -> None:
        if self.inflight.get(phone_hash) == token:
            self.inflight.pop(phone_hash, None)

    async def reserve_daily_budget(self, date_str: str, daily_limit: int) -> bool:
        cur = self.budget.get(date_str, 0)
        if cur >= daily_limit:
            return False
        self.budget[date_str] = cur + 1
        return True

    async def refund_daily_budget(self, date_str: str) -> None:
        cur = self.budget.get(date_str, 0)
        if cur > 0:
            self.budget[date_str] = cur - 1

    async def store_otp_challenge(
        self, *, phone_hash: str, salt: str, expected_hash: str, ttl_seconds: int
    ) -> None:
        del ttl_seconds
        self.challenges[phone_hash] = {
            "salt": salt,
            "expected_hash": expected_hash,
            "attempts": "0",
        }

    async def delete_otp_challenge(self, phone_hash: str) -> None:
        self.challenges.pop(phone_hash, None)

    async def set_cooldown(self, phone_hash: str, cooldown_seconds: int) -> None:
        if self.fail_post_uow2_exc is not None:
            raise self.fail_post_uow2_exc
        self.cooldowns[phone_hash] = cooldown_seconds

    async def set_reconcile_telemetry(self, request_id: str, status_tag: str) -> None:
        self.reconcile[request_id] = status_tag


async def _init_sqlite_phase3b_schema() -> None:
    """Create Phase 3B tables inside per-test isolated SQLite DB (skipping PostGIS DDL)."""
    from app.core.database import Base, get_engine
    from app.modules.admin.infrastructure.models import AdministrativeRecord
    from app.modules.auth.infrastructure.models import AuthAuditLog, RefreshToken
    from app.modules.notifications.infrastructure.models import OutboxEvent
    from app.modules.users.infrastructure.models import Role, User, UserProfile, UserRole

    target_tables = [
        Role.__table__,
        User.__table__,
        UserRole.__table__,
        UserProfile.__table__,
        RefreshToken.__table__,
        AuthAuditLog.__table__,
        AdministrativeRecord.__table__,
        OutboxEvent.__table__,
    ]
    engine = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(lambda sync_conn: Base.metadata.create_all(sync_conn, target_tables))


def test_jwt_multi_key_kid_rotation_and_mandatory_claims(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify HS256 kid rotation works with locked PyJWT and enforces jti/ver."""
    k1 = "k1-very-strong-production-secret-32-chars!"
    k2 = "k2-rotated-strong-secret-at-least-32-chars!"
    monkeypatch.setenv("JWT_SIGNING_KEYS", f'{{"k1":"{k1}","k2":"{k2}"}}')
    monkeypatch.setenv("JWT_ACTIVE_KID", "k1")
    get_settings.cache_clear()

    tok_k1 = create_access_token("user-1", ["farmer"], token_version=3)
    claims_1 = verify_access_token(tok_k1)
    assert claims_1["ver"] == 3
    assert claims_1["jti"]
    assert jwt.get_unverified_header(tok_k1)["kid"] == "k1"

    # Rotate active signing key to k2 while keeping k1 in keyring
    monkeypatch.setenv("JWT_ACTIVE_KID", "k2")
    get_settings.cache_clear()
    tok_k2 = create_access_token("user-1", ["farmer"], token_version=3)
    assert jwt.get_unverified_header(tok_k2)["kid"] == "k2"
    assert verify_access_token(tok_k1)["sub"] == "user-1"
    assert verify_access_token(tok_k2)["sub"] == "user-1"

    # Retire k1 from keyring -> k1 token immediately rejected
    monkeypatch.setenv("JWT_SIGNING_KEYS", f'{{"k2":"{k2}"}}')
    get_settings.cache_clear()
    with pytest.raises(UnauthorizedError):
        verify_access_token(tok_k1)
    assert verify_access_token(tok_k2)["sub"] == "user-1"

    # Missing jti / ver claims rejected
    now = datetime.now(UTC)
    for drop_key in ("jti", "ver"):
        bad_claims: dict[str, Any] = {
            "sub": "user-1",
            "iss": "kishaan-api",
            "aud": "kishaan-clients",
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=5)).timestamp()),
            "type": "access",
            "jti": "j1",
            "ver": 1,
        }
        bad_claims.pop(drop_key)
        malformed = jwt.encode(bad_claims, k2, algorithm="HS256", headers={"kid": "k2"})
        with pytest.raises(UnauthorizedError):
            verify_access_token(malformed)


def test_password_complexity_and_email_normalization() -> None:
    """Enforce 12-128 chars, structural mix, no phone/email leaks, and lowercase emails."""
    with pytest.raises(DomainValidationError):
        validate_password_strength("Short1!")
    with pytest.raises(DomainValidationError):
        validate_password_strength("A" * 129 + "1")
    with pytest.raises(DomainValidationError):
        validate_password_strength("onlyletterslowercasenodigits")
    with pytest.raises(DomainValidationError):
        validate_password_strength("Kishaan9876543210!", phone_e164="+919876543210")
    with pytest.raises(DomainValidationError):
        validate_password_strength(
            "Myramesh.kumarPass!2026", email="ramesh.kumar@kishaan.in"
        )
    assert (
        validate_password_strength(
            "Tr4ctorHarvest#2026",
            phone_e164="+919876543210",
            email="ramesh@kishaan.in",
        )
        == "Tr4ctorHarvest#2026"
    )
    assert normalize_email("  Ramesh.K@Kishaan.IN ") == "ramesh.k@kishaan.in"
    with pytest.raises(DomainValidationError):
        normalize_email("invalid-email")
    assert validate_india_mobile_e164("+919876543210") == "+919876543210"
    with pytest.raises(DomainValidationError):
        validate_india_mobile_e164("+911234567890")  # Cannot start with 1
    assert hash_password("Tr4ctorHarvest#2026").startswith("$argon2id$")


def test_csrf_enforced_unconditionally_in_test_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify Origin + Sec-Fetch-Site validation never bypasses in `test` env."""
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("CORS_ORIGINS", "https://kishaan.in")
    get_settings.cache_clear()
    settings = get_settings()

    req_ok: Any = _FakeAsyncRequest(
        headers={"Origin": "https://kishaan.in", "Sec-Fetch-Site": "same-site"}
    )
    validate_csrf_headers(req_ok, settings)

    for bad_headers in [
        {},  # missing Origin
        {"Origin": "https://evil.example"},
        {"Origin": "https://kishaan.in", "Sec-Fetch-Site": "cross-site"},
    ]:
        bad_req: Any = _FakeAsyncRequest(headers=bad_headers)
        with pytest.raises(ForbiddenError):
            validate_csrf_headers(bad_req, settings)


def test_trusted_proxy_ip_extraction_defeats_xff_spoofing() -> None:
    """Verify CIDR-enforced proxy extraction resists XFF/X-Real-IP spoofing and bad counts."""
    # Empty CIDR configuration always fails closed to socket peer (even when count > 0)
    s0 = Settings(trusted_proxy_count=0, trusted_proxy_cidrs=[])
    s_empty_cidr = Settings(trusted_proxy_count=1, trusted_proxy_cidrs=[])
    req_untrusted_peer: Any = _FakeAsyncRequest(
        peer_host="203.0.113.50",
        headers={"X-Forwarded-For": "1.2.3.4, 5.6.7.8", "X-Real-IP": "198.51.100.200"},
    )
    assert extract_client_ip(req_untrusted_peer, s0) == "203.0.113.50"
    assert extract_client_ip(req_untrusted_peer, s_empty_cidr) == "203.0.113.50"

    # Untrusted peer cannot spoof XFF or X-Real-IP even when CIDR & count are configured
    s1_cidr = Settings(trusted_proxy_count=1, trusted_proxy_cidrs=["10.0.0.0/8"])
    assert extract_client_ip(req_untrusted_peer, s1_cidr) == "203.0.113.50"

    # Trusted proxy peer with single hop extracts rightmost client IP & ignores left-most spoof
    req_trusted_1hop: Any = _FakeAsyncRequest(
        peer_host="10.0.0.2",
        headers={"X-Forwarded-For": "1.2.3.4, 5.6.7.8", "X-Real-IP": "198.51.100.200"},
    )
    assert extract_client_ip(req_trusted_1hop, s1_cidr) == "5.6.7.8"

    # Invalid IP in XFF fails safely to peer IP
    req_malformed: Any = _FakeAsyncRequest(
        peer_host="10.0.0.2",
        headers={"X-Forwarded-For": "not-an-ip"},
    )
    assert extract_client_ip(req_malformed, s1_cidr) == "10.0.0.2"

    # Multiple forwarding hops with CIDR-only (count=0) and exact count=2
    s_cidr = Settings(trusted_proxy_cidrs=["10.0.0.0/8"])
    s2_cidr = Settings(trusted_proxy_count=2, trusted_proxy_cidrs=["10.0.0.0/8"])
    req_multi_hop: Any = _FakeAsyncRequest(
        peer_host="10.0.0.2",
        headers={"X-Forwarded-For": "9.9.9.9, 198.51.100.77, 10.0.0.9"},
    )
    assert extract_client_ip(req_multi_hop, s_cidr) == "198.51.100.77"
    assert extract_client_ip(req_multi_hop, s2_cidr) == "198.51.100.77"

    # Incorrect proxy count (count=1 on 2-proxy chain, or count=3 on short chain) fails safely
    assert extract_client_ip(req_multi_hop, s1_cidr) == "10.0.0.2"
    s3_cidr = Settings(trusted_proxy_count=3, trusted_proxy_cidrs=["10.0.0.0/8"])
    assert extract_client_ip(req_multi_hop, s3_cidr) == "10.0.0.2"

    # Malformed trailing hop, missing/empty XFF, and malformed peer fall back safely
    req_bad_suffix: Any = _FakeAsyncRequest(
        peer_host="10.0.0.2",
        headers={"X-Forwarded-For": "198.51.100.77, not-an-ip"},
    )
    assert extract_client_ip(req_bad_suffix, s2_cidr) == "10.0.0.2"
    req_missing_xff: Any = _FakeAsyncRequest(peer_host="10.0.0.2", headers={})
    assert extract_client_ip(req_missing_xff, s1_cidr) == "10.0.0.2"
    req_empty_xff: Any = _FakeAsyncRequest(
        peer_host="10.0.0.2", headers={"X-Forwarded-For": " , , "}
    )
    assert extract_client_ip(req_empty_xff, s1_cidr) == "10.0.0.2"
    req_bad_peer: Any = _FakeAsyncRequest(
        peer_host="bad-peer", headers={"X-Forwarded-For": "198.51.100.77"}
    )
    assert extract_client_ip(req_bad_peer, s1_cidr) == "127.0.0.1"

    # BFF cookie path stays scoped to /api/v1/auth
    from starlette.responses import Response as StarletteResponse

    cookie_res = StarletteResponse()
    from app.modules.auth.application.service import set_refresh_cookie

    prod_settings = Settings(
        app_env="production",
        jwt_signing_keys={"k1": "a" * 32},
        ml_internal_token="m" * 32,
    )
    set_refresh_cookie(
        cookie_res,
        "dummy-refresh-token",
        prod_settings,
    )
    set_cookie_hdr = cookie_res.headers["set-cookie"]
    assert "Path=/api/v1/auth" in set_cookie_hdr
    assert "HttpOnly" in set_cookie_hdr
    assert "SameSite=lax" in set_cookie_hdr
    assert "Secure" in set_cookie_hdr


def test_sensitive_keys_and_admin_pii_ban() -> None:
    """Verify new Phase 3B secrets redact in logs and raw PII is rejected in audit reasons."""
    event = redact_pii_processor(
        logging.getLogger("test"),
        "info",
        {
            "msg91_auth_key": "secret-key",
            "otp_hash": "abcd",
            "kishaan_refresh": "tok",
            "bootstrap_admin_password": "pw",
            "jwt_signing_keys": {"k1": "sec"},
            "safe_id": "123",
        },
    )
    assert event["msg91_auth_key"] == REDACTED_VALUE
    assert event["otp_hash"] == REDACTED_VALUE
    assert event["kishaan_refresh"] == REDACTED_VALUE
    assert event["bootstrap_admin_password"] == REDACTED_VALUE
    assert event["jwt_signing_keys"] == REDACTED_VALUE
    assert event["safe_id"] == "123"

    with pytest.raises(DomainValidationError):
        assert_no_raw_pii_in_text("Granted admin to farmer@kishaan.in")
    with pytest.raises(DomainValidationError):
        assert_no_raw_pii_in_text("Granted role for +919876543210")
    assert assert_no_raw_pii_in_text("Operational verifier assignment") == (
        "Operational verifier assignment"
    )


def test_redis_memory_thresholds_and_oom_failure_responses() -> None:
    """Verify 70%/85%/100% memory alarms calibrated for 256MB Starter & 503 OOM fail-closed."""
    assert evaluate_memory_thresholds(100 * 1024 * 1024, 256 * 1024 * 1024).level == "ok"
    assert evaluate_memory_thresholds(180 * 1024 * 1024, 256 * 1024 * 1024).level == "warning"
    assert evaluate_memory_thresholds(220 * 1024 * 1024, 256 * 1024 * 1024).level == "critical"
    assert evaluate_memory_thresholds(256 * 1024 * 1024, 256 * 1024 * 1024).level == "oom"


async def test_msg91_transport_timeout_and_fail_closed_classifications() -> None:
    """Verify kill switch, missing prod creds, pre-send 4xx/connect vs ReadTimeout ambiguity."""
    prod_missing = Settings(
        app_env="production",
        jwt_secret_key="p" * 40,
        ml_internal_token="m" * 32,
        otp_delivery_enabled=True,
    )
    assert isinstance(build_otp_transport(prod_missing), DisabledOrTestOtpTransport)
    with pytest.raises(ExternalServiceUnavailableError):
        await build_otp_transport(prod_missing).send_otp(
            phone_e164="+919876543210", otp_code="123456", ttl_seconds=300
        )

    async def _handler_connect_timeout(_req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("connect timed out")

    async def _handler_read_timeout(_req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("read timed out")

    async def _handler_bad_401(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"message": "invalid authkey"})

    async def _handler_502(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(502, text="bad gateway")

    async def _handler_ok(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"type": "success", "request_id": "msg91-req-99"})

    for handler, expected_exc in [
        (_handler_connect_timeout, OtpTransportPreSendError),
        (_handler_bad_401, OtpTransportPreSendError),
        (_handler_read_timeout, OtpTransportAmbiguousError),
        (_handler_502, OtpTransportAmbiguousError),
    ]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            adapter = Msg91OtpTransport(
                auth_key="ak",
                template_id="tpl",
                sender_id="KSHNIN",
                http_client=client,
            )
            with pytest.raises(expected_exc):
                await adapter.send_otp(
                    phone_e164="+919876543210", otp_code="123456", ttl_seconds=300
                )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler_ok)) as client:
        adapter = Msg91OtpTransport(
            auth_key="ak", template_id="tpl", sender_id="KSHNIN", http_client=client
        )
        ok_res = await adapter.send_otp(
            phone_e164="+919876543210", otp_code="123456", ttl_seconds=300
        )
        assert ok_res.provider_request_id == "msg91-req-99"


async def test_otp_request_uow1_uow2_budget_zset_and_t4_02_failure_injections() -> None:
    """Exercise all PostgreSQL-first dispatch failure-injection scenarios cleanly."""
    await _init_sqlite_phase3b_schema()
    redis = _InMemoryRedisStore()
    calls = 0

    class _StubTransport:
        def __init__(self, outcome: str | Exception) -> None:
            self.outcome = outcome

        async def send_otp(
            self, *, phone_e164: str, otp_code: str, ttl_seconds: int, request_id: str | None = None
        ) -> OtpDispatchResult:
            nonlocal calls
            del phone_e164, otp_code, ttl_seconds, request_id
            calls += 1
            if isinstance(self.outcome, Exception):
                raise self.outcome
            return OtpDispatchResult(provider_request_id=self.outcome, accepted=True)

    # 1. ConnectTimeout -> refund financial budget ONLY, KEEP ZSET quotas (repeat bursts hit 429)
    svc_connect_fail = AuthService(
        redis_store=redis,
        otp_transport=_StubTransport(OtpTransportPreSendError("connect_timeout")),
    )
    for _ in range(3):
        with pytest.raises(ExternalServiceUnavailableError):
            await svc_connect_fail.request_otp(
                raw_phone="+919876543210",
                client_ip="198.51.100.10",
                idempotency_key=None,
                request_id="req-ct",
            )
    today_key = datetime.now(UTC).strftime("%Y-%m-%d")
    assert redis.budget[today_key] == 0  # Financial budget refunded
    assert len(redis.challenges) == 0  # Challenge cleaned
    assert len(redis.cooldowns) == 0  # Non-punitive cooldown skipped
    # 4th attempt immediately hits 429 because ZSET abuse quotas were NOT refunded!
    with pytest.raises(TooManyRequestsError):
        await svc_connect_fail.request_otp(
            raw_phone="+919876543210",
            client_ip="198.51.100.10",
            idempotency_key=None,
            request_id="req-ct-4",
        )

    # 2. ReadTimeout -> ambiguous: preserves challenge + budget + protective 60s cooldown
    svc_ambig = AuthService(
        redis_store=redis,
        otp_transport=_StubTransport(OtpTransportAmbiguousError("read_timeout")),
    )
    calls_before_ambig = calls
    with pytest.raises(ExternalServiceUnavailableError) as exc_info:
        await svc_ambig.request_otp(
            raw_phone="+919876543211",
            client_ip="198.51.100.11",
            idempotency_key=None,
            request_id="req-rt",
        )
    assert exc_info.value.headers == {"Retry-After": "60"}
    assert calls == calls_before_ambig + 1
    assert redis.budget[today_key] == 1  # Budget NOT refunded on ambiguous send
    assert len(redis.challenges) == 1  # Challenge preserved so user can verify if SMS arrived
    assert len(redis.cooldowns) == 1  # Protective 60s cooldown enforced

    # 3. Post-200 Redis OOM & Redis network failure after UoW #2 commits (`T4-02`)
    for exc_to_inject in [
        ResponseError("OOM command not allowed when used memory > 'maxmemory'"),
        RedisConnectionError("redis connection dropped"),
    ]:
        redis_clean = _InMemoryRedisStore()
        redis_clean.fail_post_uow2_exc = exc_to_inject
        svc_ok = AuthService(
            redis_store=redis_clean,
            otp_transport=_StubTransport("msg91-ok-123"),
        )
        req_id = f"req-post-{uuid.uuid4().hex[:6]}"
        res = await svc_ok.request_otp(
            raw_phone="+919876543212",
            client_ip="198.51.100.12",
            idempotency_key="idem-k",
            request_id=req_id,
        )
        assert "eligible" in res.message
        # Durable DB row MUST stay 'dispatched' (never marked 'failed')
        async with AsyncUnitOfWork() as check_uow:
            from sqlalchemy import select

            row = await check_uow.scalar(
                select(OutboxEvent).where(OutboxEvent.request_id == req_id)
            )
            assert row is not None
            assert row.status == "dispatched"

    # 4. PostgreSQL UoW #2 failure after MSG91 200 -> keeps UoW #1 'dispatching' & returns 202
    redis_uow2_fail = _InMemoryRedisStore()
    svc_uow2_fail = AuthService(
        redis_store=redis_uow2_fail,
        otp_transport=_StubTransport("msg91-ok-uow2-fail"),
    )

    async def _broken_update(*_a: Any, **_kw: Any) -> bool:
        return False

    svc_uow2_fail._update_outbox_after_dispatch = _broken_update  # type: ignore[method-assign]
    res_uow2 = await svc_uow2_fail.request_otp(
        raw_phone="+919876543213",
        client_ip="198.51.100.13",
        idempotency_key=None,
        request_id="req-uow2-down",
    )
    assert "eligible" in res_uow2.message
    assert redis_uow2_fail.reconcile["req-uow2-down"] == "dispatched_uow2_pending"
    async with AsyncUnitOfWork() as check_uow:
        from sqlalchemy import select

        row = await check_uow.scalar(
            select(OutboxEvent).where(OutboxEvent.request_id == "req-uow2-down")
        )
        assert row is not None
        assert row.status == "dispatching"

    # 5. Concurrent otp:inflight lock held -> returns 409 Conflict with Retry-After: 2 (`T4-03`)
    from app.core.security import hash_token_sha256

    p_hash = hash_token_sha256("+919876543214")
    redis_uow2_fail.inflight[p_hash] = "held-token"
    with pytest.raises(ConflictError) as inflight_exc:
        await svc_uow2_fail.request_otp(
            raw_phone="+919876543214",
            client_ip="198.51.100.14",
            idempotency_key=None,
            request_id="req-inflight",
        )
    assert inflight_exc.value.headers == {"Retry-After": "2"}

    # 6. Pre-dispatch DB UoW #1 outage -> 503 with ZERO SMS sent, cleans chal/budget, keeps ZSET
    redis_uow1_down = _InMemoryRedisStore()
    calls_before_uow1 = calls

    async def _fail_uow1_commit(*_a: Any, **_kw: Any) -> None:
        raise OperationalError("INSERT", {}, Exception("pg down"))

    orig_commit = AsyncUnitOfWork.commit
    AsyncUnitOfWork.commit = _fail_uow1_commit  # type: ignore[method-assign]
    try:
        svc_uow1_down = AuthService(
            redis_store=redis_uow1_down, otp_transport=_StubTransport("never-called")
        )
        with pytest.raises(ExternalServiceUnavailableError):
            await svc_uow1_down.request_otp(
                raw_phone="+919876543215",
                client_ip="198.51.100.15",
                idempotency_key=None,
                request_id="req-uow1-down",
            )
        assert calls == calls_before_uow1  # Zero MSG91 HTTP calls made!
        assert len(redis_uow1_down.challenges) == 0
        assert redis_uow1_down.budget[today_key] == 0
        assert redis_uow1_down.rate_counts  # ZSET abuse quotas kept!
    finally:
        AsyncUnitOfWork.commit = orig_commit  # type: ignore[method-assign]

    # 7. Simulated crash between UoW #2 commit and Redis cooldown -> PG dispatched intact & released
    class _CrashAfterUow2(RuntimeError):
        pass

    redis_crash = _InMemoryRedisStore()
    redis_crash.fail_post_uow2_exc = _CrashAfterUow2("simulated crash post-UoW2")
    svc_crash = AuthService(redis_store=redis_crash, otp_transport=_StubTransport("msg91-crash-ok"))
    res_crash = await svc_crash.request_otp(
        raw_phone="+919876543216",
        client_ip="198.51.100.16",
        idempotency_key=None,
        request_id="req-crash-between",
    )
    assert "eligible" in res_crash.message
    assert len(redis_crash.inflight) == 0
    async with AsyncUnitOfWork() as check_uow:
        from sqlalchemy import select

        row = await check_uow.scalar(
            select(OutboxEvent).where(OutboxEvent.request_id == "req-crash-between")
        )
        assert row is not None
        assert row.status == "dispatched"


async def test_redis_oom_and_outage_fail_closed_and_audit_failure_503(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify Redis OOM fails closed 503 and DB audit errors fail closed 503."""
    await _init_sqlite_phase3b_schema()

    class _OomClient:
        async def eval(self, *_args: Any, **_kwargs: Any) -> Any:
            raise ResponseError("OOM command not allowed when used memory > 'maxmemory'")

        async def ttl(self, *_args: Any, **_kwargs: Any) -> int:
            raise RedisConnectionError("connection lost")

    oom_store = RedisSecurityStore(client=_OomClient())  # type: ignore[arg-type]
    with pytest.raises(ExternalServiceUnavailableError):
        await oom_store.check_rate_limit(
            key="rl:test", now_ms=1000, window_seconds=60, max_requests=3
        )
    with pytest.raises(ExternalServiceUnavailableError):
        await oom_store.verify_and_consume_otp(phone_hash="abc", otp_code="123456")

    # Seed real user + verifier role first so failure hits commit(), not 404 lookup
    from app.modules.users.infrastructure.models import Role, User

    target_uid = uuid.UUID("11111111-1111-4111-8111-111111111111")
    actor_uid = uuid.UUID("22222222-2222-4222-8222-222222222222")
    async with AsyncUnitOfWork() as seed_uow:
        seed_uow.session.add(Role(role_code="verifier", description="Verifier"))
        seed_uow.session.add(User(id=target_uid, phone_e164="+919876543299", is_active=True))
        seed_uow.session.add(User(id=actor_uid, email="admin@kishaan.in", is_active=True))
        await seed_uow.commit()

    # Security audit failure during withdraw_consent or role change fails closed 503
    async def _fail_commit(*_a: Any, **_kw: Any) -> None:
        raise OperationalError("SELECT 1", {}, Exception("db down"))

    monkeypatch.setattr(AsyncUnitOfWork, "commit", _fail_commit)
    with pytest.raises(ExternalServiceUnavailableError):
        await AdminService().mutate_user_role(
            actor_user_id=actor_uid,
            target_user_id=target_uid,
            payload=AdminRoleMutationRequest(
                action="grant", role_code="verifier", reason="audit persistence test"
            ),
            request_id="req-audit-fail",
        )
    with pytest.raises(ExternalServiceUnavailableError):
        await UserProfileService().withdraw_consent(
            user_id=target_uid, request_id="req-withdraw-fail"
        )


async def test_missing_bearer_raises_401() -> None:
    """Verify get_current_user rejects missing Bearer headers with 401."""
    with pytest.raises(UnauthorizedError):
        await get_current_user(None)


async def test_production_settings_validation() -> None:
    """Verify production/staging keyring & secret checks reject weak keys cleanly."""
    with pytest.raises(ValidationError):
        Settings(
            app_env="production",
            jwt_signing_keys={"k1": "short"},
            ml_internal_token="m" * 32,
        )
    ok = Settings(
        app_env="production",
        jwt_signing_keys={"k1": "a" * 32, "k2": "b" * 32},
        jwt_active_kid="k2",
        ml_internal_token="m" * 32,
    )
    assert ok.get_jwt_keyring()[0] == "k2"
    assert ok.is_cookie_secure is True


def test_audit_pii_validator_allows_all_digit_suffix_uuid_and_rejects_raw_pii() -> None:
    """F07: Canonical UUIDs with 12-digit tails pass; raw 10/12-digit numbers fail closed."""
    digit_tail_uuid = "14638d8d-b4ed-446e-9192-747285494499"
    second_uuid = "98765432-1012-4abc-8def-123456789012"

    assert assert_no_raw_pii_in_mapping(
        {"user_id": digit_tail_uuid, "actor_id": second_uuid}
    ) == {"user_id": digit_tail_uuid, "actor_id": second_uuid}
    assert (
        assert_no_raw_pii_in_text(f"Role audit for target {digit_tail_uuid}")
        == f"Role audit for target {digit_tail_uuid}"
    )

    for bad_text in (
        "9876543210",
        "Call +91 9876543210 for details",
        f"User {digit_tail_uuid} phone +919876543210",
        "Aadhaar 747285494499 exposed",
        "Contact farmer@kishaan.in",
    ):
        with pytest.raises(DomainValidationError):
            assert_no_raw_pii_in_text(bad_text)

    with pytest.raises(DomainValidationError):
        assert_no_raw_pii_in_mapping({"user_id": digit_tail_uuid, "note": "747285494499"})

    with pytest.raises(DomainValidationError):
        assert_no_raw_pii_in_mapping({"phone": "safe_token_only"})
