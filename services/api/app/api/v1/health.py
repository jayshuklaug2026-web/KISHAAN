"""Liveness and readiness probes for KISHAAN API."""

import asyncio

from fastapi import APIRouter, Response, status
from pydantic import BaseModel

from app.core.config import get_settings
from app.core.database import check_database_health
from app.core.redis import check_redis_health

router = APIRouter(prefix="/health", tags=["Health"])


class HealthLiveResponse(BaseModel):
    """Process liveness response payload."""

    status: str
    service: str
    version: str
    environment: str


class HealthReadyResponse(BaseModel):
    """Dependency readiness response payload."""

    status: str
    service: str
    checks: dict[str, str]


@router.get("/live", response_model=HealthLiveResponse, status_code=status.HTTP_200_OK)
async def liveness() -> HealthLiveResponse:
    """Return 200 if the FastAPI process is responsive."""
    settings = get_settings()
    return HealthLiveResponse(
        status="ok",
        service="kishaan-api",
        version=settings.app_version,
        environment=settings.app_env,
    )


@router.get("/ready", response_model=HealthReadyResponse)
async def readiness(response: Response) -> HealthReadyResponse:
    """Verify PostgreSQL/PostGIS and Redis connectivity independently."""
    (db_ok, db_detail), (redis_ok, redis_detail) = await asyncio.gather(
        check_database_health(),
        check_redis_health(),
    )
    checks = {"database": db_detail, "redis": redis_detail}

    if not db_ok or not redis_ok:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return HealthReadyResponse(status="degraded", service="kishaan-api", checks=checks)

    return HealthReadyResponse(status="ready", service="kishaan-api", checks=checks)
