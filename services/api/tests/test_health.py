"""Tests for liveness, readiness (Postgres + Redis), middleware headers, and module routes."""

import pytest
from httpx import AsyncClient

from app.core.config import get_settings
from app.core.redis import check_redis_health


@pytest.mark.asyncio
async def test_liveness_probe(api_client: AsyncClient) -> None:
    response = await api_client.get("/health/live", headers={"X-Request-ID": "req-test-123"})
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["service"] == "kishaan-api"
    assert response.headers["X-Request-ID"] == "req-test-123"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert "default-src 'none'" in response.headers["Content-Security-Policy"]
    assert "Strict-Transport-Security" not in response.headers


@pytest.mark.asyncio
async def test_hsts_set_only_in_production_https(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from httpx import ASGITransport

    from app.main import create_app

    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("JWT_SECRET_KEY", "prod-secret-key-at-least-32-chars-long")
    monkeypatch.setenv("ML_INTERNAL_TOKEN", "prod-ml-token-at-least-32-chars-long")
    get_settings.cache_clear()

    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="https://api.kishaan.in") as c:
        resp = await c.get("/health/live", headers={"X-Forwarded-Proto": "https"})
    assert resp.status_code == 200
    assert resp.headers["Strict-Transport-Security"] == "max-age=31536000; includeSubDomains"


@pytest.mark.asyncio
async def test_readiness_probe_ok(
    api_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _healthy_redis() -> tuple[bool, str]:
        return True, "redis:ok"

    monkeypatch.setattr("app.api.v1.health.check_redis_health", _healthy_redis)
    response = await api_client.get("/health/ready")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ready"
    assert "database" in body["checks"]
    assert body["checks"]["redis"] == "redis:ok"


@pytest.mark.asyncio
async def test_readiness_probe_degraded_when_db_unreachable(
    api_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _failing_db() -> tuple[bool, str]:
        return False, "error:ConnectionRefusedError"

    async def _healthy_redis() -> tuple[bool, str]:
        return True, "redis:ok"

    monkeypatch.setattr("app.api.v1.health.check_database_health", _failing_db)
    monkeypatch.setattr("app.api.v1.health.check_redis_health", _healthy_redis)
    response = await api_client.get("/health/ready")
    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "degraded"
    assert body["checks"]["database"] == "error:ConnectionRefusedError"
    assert body["checks"]["redis"] == "redis:ok"


@pytest.mark.asyncio
async def test_readiness_probe_degraded_when_redis_unreachable(
    api_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _failing_redis() -> tuple[bool, str]:
        return False, "error:ConnectionError"

    monkeypatch.setattr("app.api.v1.health.check_redis_health", _failing_redis)
    response = await api_client.get("/health/ready")
    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "degraded"
    assert body["checks"]["redis"] == "error:ConnectionError"


@pytest.mark.asyncio
async def test_check_redis_health_timeout_and_no_credential_leak(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret_pw = "SuperSecretRedisPass123"
    monkeypatch.setenv("REDIS_URL", f"redis://:{secret_pw}@127.0.0.1:6399/0")
    get_settings.cache_clear()

    class _SlowFakeRedis:
        async def ping(self) -> bool:
            raise TimeoutError("simulated timeout")

        async def aclose(self) -> None:
            return None

    monkeypatch.setattr("app.core.redis.redis_from_url", lambda *_a, **_kw: _SlowFakeRedis())
    ok, detail = await check_redis_health(timeout_seconds=0.1)
    assert ok is False
    assert detail == "error:TimeoutError"
    assert secret_pw not in detail


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("path", "expected_module"),
    [
        ("/api/v1/auth/_status", "auth"),
        ("/api/v1/users/_status", "users"),
        ("/api/v1/properties/_status", "properties"),
        ("/api/v1/agricultural/_status", "agricultural"),
        ("/api/v1/commercial/_status", "commercial"),
        ("/api/v1/enquiries/_status", "enquiries"),
        ("/api/v1/leases/_status", "leases"),
        ("/api/v1/payments/_status", "payments"),
        ("/api/v1/verification/_status", "verification"),
        ("/api/v1/notifications/_status", "notifications"),
        ("/api/v1/ai/_status", "ai_gateway"),
        ("/api/v1/admin/_status", "admin"),
        ("/api/v1/storage/_status", "storage"),
    ],
)
async def test_all_bounded_context_routers_mounted(
    api_client: AsyncClient, path: str, expected_module: str
) -> None:
    response = await api_client.get(path)
    assert response.status_code == 200
    assert response.json()["module"] == expected_module
