"""Shared pytest fixtures for KISHAAN API unit and integration tests."""

from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import get_settings
from app.core.database import dispose_engine
from app.main import create_app


@pytest.fixture(autouse=True)
async def _configure_test_env(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path_factory: pytest.TempPathFactory,
) -> AsyncIterator[None]:
    """Use isolated SQLite for unit tests; never override DATABASE_URL for integration tests."""
    is_integration = request.node.get_closest_marker("integration") is not None
    if not is_integration:
        db_file = tmp_path_factory.mktemp("kishaan_test") / "test.db"
        monkeypatch.setenv("APP_ENV", "test")
        monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file.as_posix()}")

    get_settings.cache_clear()
    await dispose_engine()
    yield
    await dispose_engine()
    get_settings.cache_clear()


@pytest.fixture
async def api_client() -> AsyncIterator[AsyncClient]:
    """Yield an AsyncClient wired directly to the FastAPI ASGI app."""
    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client
