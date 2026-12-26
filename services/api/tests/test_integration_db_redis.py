"""Integration tests requiring live PostgreSQL+PostGIS and Redis services."""

from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from httpx import AsyncClient
from redis.asyncio import from_url as redis_from_url
from sqlalchemy import text

from app.core.config import get_settings
from app.core.database import get_engine

_ALEMBIC_INI = Path(__file__).resolve().parents[1] / "alembic.ini"


@pytest.mark.integration
@pytest.mark.asyncio
async def test_postgres_postgis_connectivity_and_alembic_baseline() -> None:
    """Verify real PostgreSQL+PostGIS connection and Alembic schema is at repository head."""
    settings = get_settings()
    assert settings.database_url.startswith("postgresql+asyncpg://")

    script_dir = ScriptDirectory.from_config(Config(str(_ALEMBIC_INI)))
    heads = script_dir.get_heads()
    assert len(heads) == 1
    expected_head = script_dir.get_current_head()
    assert expected_head is not None
    ancestors = {rev.revision for rev in script_dir.walk_revisions(head=expected_head)}
    assert "20261216_0006" in ancestors

    engine = get_engine()
    async with engine.connect() as conn:
        assert (await conn.execute(text("SELECT 1"))).scalar_one() == 1
        postgis_version = (await conn.execute(text("SELECT PostGIS_Version()"))).scalar_one()
        assert isinstance(postgis_version, str) and len(postgis_version) > 0

        alembic_rev = (
            await conn.execute(text("SELECT version_num FROM alembic_version"))
        ).scalar_one()
        assert alembic_rev == expected_head


@pytest.mark.integration
@pytest.mark.asyncio
async def test_redis_connectivity_independently() -> None:
    """Verify live Redis service responds to PING independently of PostgreSQL."""
    settings = get_settings()
    client = redis_from_url(settings.redis_url)
    try:
        pong = await client.ping()
        assert pong is True
    finally:
        await client.aclose()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_readiness_endpoint_against_live_postgres_and_redis(
    api_client: AsyncClient,
) -> None:
    """Verify /health/ready against live PostgreSQL+PostGIS and Redis without mocks."""
    response = await api_client.get("/health/ready")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ready"
    assert body["checks"]["database"].startswith("postgresql+postgis:")
    assert body["checks"]["redis"] == "redis:ok"
