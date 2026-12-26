"""Tests for CORS_ORIGINS parsing, validation, preflight, and credentialed requests."""

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError

from app.core.config import Settings, get_settings
from app.main import create_app


def test_cors_single_origin_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CORS_ORIGINS", "https://kishaan.in")
    settings = Settings()
    assert settings.cors_origins == ["https://kishaan.in"]


def test_cors_multiple_comma_separated_origins_from_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CORS_ORIGINS", "https://kishaan.in, https://admin.kishaan.in/")
    settings = Settings()
    assert settings.cors_origins == ["https://kishaan.in", "https://admin.kishaan.in"]


def test_cors_json_array_origins_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(
        "CORS_ORIGINS", '["https://kishaan.in", "http://localhost:3000"]'
    )
    settings = Settings()
    assert settings.cors_origins == ["https://kishaan.in", "http://localhost:3000"]


@pytest.mark.parametrize(
    "invalid_origins",
    [
        "",
        "   ",
        "*",
        "https://kishaan.in,*",
        "not-a-url",
        "ftp://kishaan.in",
        "https://kishaan.in/api",
        "https://kishaan.in?a=1",
        "[malformed-json",
        '{"origin": "https://kishaan.in"}',
    ],
)
def test_cors_invalid_origin_rejected(
    monkeypatch: pytest.MonkeyPatch, invalid_origins: str
) -> None:
    monkeypatch.setenv("CORS_ORIGINS", invalid_origins)
    with pytest.raises(ValidationError):
        Settings()


@pytest.mark.asyncio
async def test_cors_preflight_and_credential_enabled_requests(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CORS_ORIGINS", "https://kishaan.in,https://app.kishaan.in")
    get_settings.cache_clear()
    app = create_app()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as c:
        # Allowed origin preflight with explicit allowed headers
        preflight_ok = await c.options(
            "/health/live",
            headers={
                "Origin": "https://kishaan.in",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": (
                    "Authorization, Content-Type, X-Admin-Reason, X-Request-ID"
                ),
            },
        )
        assert preflight_ok.status_code == 200
        assert preflight_ok.headers["access-control-allow-origin"] == "https://kishaan.in"
        assert preflight_ok.headers["access-control-allow-credentials"] == "true"
        allowed_headers = preflight_ok.headers["access-control-allow-headers"].lower()
        assert "*" not in allowed_headers
        assert "authorization" in allowed_headers
        assert "x-admin-reason" in allowed_headers
        assert "x-request-id" in allowed_headers

        # Disallowed header in preflight must fail
        preflight_bad_header = await c.options(
            "/health/live",
            headers={
                "Origin": "https://kishaan.in",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "X-Disallowed-Header",
            },
        )
        assert preflight_bad_header.status_code == 400

        # Disallowed origin must not receive ACAO header
        preflight_bad_origin = await c.options(
            "/health/live",
            headers={
                "Origin": "https://evil.example.com",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert "access-control-allow-origin" not in preflight_bad_origin.headers

        # Actual credential-enabled GET request
        actual = await c.get(
            "/health/live",
            headers={"Origin": "https://app.kishaan.in", "Cookie": "refresh_token=dummy"},
        )
        assert actual.status_code == 200
        assert actual.headers["access-control-allow-origin"] == "https://app.kishaan.in"
        assert actual.headers["access-control-allow-credentials"] == "true"
        exposed_headers = actual.headers["access-control-expose-headers"].lower()
        assert "x-request-id" in exposed_headers
        assert "retry-after" in exposed_headers
