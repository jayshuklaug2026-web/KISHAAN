"""Tests for configuration URL normalization and production secret guards."""

import pytest
from pydantic import ValidationError

from app.core.config import Settings


def test_render_database_url_normalization() -> None:
    s1 = Settings(database_url="postgres://user:pass@db.internal:5432/kishaan")
    s2 = Settings(database_url="postgresql://user:pass@db.internal:5432/kishaan")
    assert s1.database_url == "postgresql+asyncpg://user:pass@db.internal:5432/kishaan"
    assert s2.database_url == "postgresql+asyncpg://user:pass@db.internal:5432/kishaan"


def test_render_ml_hostport_normalization() -> None:
    settings = Settings(ml_service_url="kishaan-ml:10000")
    assert settings.ml_service_url == "http://kishaan-ml:10000"


def test_production_rejects_default_secrets() -> None:
    with pytest.raises(ValidationError):
        Settings(app_env="production")
