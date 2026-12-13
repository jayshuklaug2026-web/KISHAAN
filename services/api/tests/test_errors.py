"""Tests for RFC 9457 Problem Details error handling."""

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel

from app.core.errors import (
    PROBLEM_JSON_MEDIA_TYPE,
    UnsupportedUnitError,
    register_exception_handlers,
)
from app.core.middleware import RequestContextMiddleware


class _SamplePayload(BaseModel):
    area_value: float


@pytest.mark.asyncio
async def test_domain_error_returns_rfc9457_problem_json() -> None:
    app = FastAPI()
    app.add_middleware(RequestContextMiddleware)
    register_exception_handlers(app)

    @app.get("/raise-unit-error")
    async def _raise() -> None:
        raise UnsupportedUnitError("District context is required for bigha conversion.")

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get("/raise-unit-error", headers={"X-Request-ID": "req-err-1"})

    assert response.status_code == 422
    assert response.headers["content-type"].startswith(PROBLEM_JSON_MEDIA_TYPE)
    payload = response.json()
    assert payload["title"] == "Unsupported Land Measurement Unit"
    assert payload["status"] == 422
    assert payload["request_id"] == "req-err-1"
    assert "District context" in payload["detail"]


@pytest.mark.asyncio
async def test_validation_error_returns_problem_json() -> None:
    app = FastAPI()
    app.add_middleware(RequestContextMiddleware)
    register_exception_handlers(app)

    @app.post("/validate")
    async def _validate(body: _SamplePayload) -> dict[str, float]:
        return {"area_value": body.area_value}

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.post("/validate", json={"area_value": "not-a-number"})

    assert response.status_code == 422
    assert response.headers["content-type"].startswith(PROBLEM_JSON_MEDIA_TYPE)
    payload = response.json()
    assert payload["title"] == "Request Validation Failed"
    assert isinstance(payload["errors"], list)
    assert len(payload["errors"]) == 1
