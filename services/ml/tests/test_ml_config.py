"""Tests for ML service configuration and staging/production secret validation."""

import pytest
from pydantic import ValidationError

from app.config import MLSettings


def test_local_and_test_preserve_safe_dev_default() -> None:
    local_cfg = MLSettings(app_env="local")
    test_cfg = MLSettings(app_env="test")
    assert local_cfg.ml_internal_token == "replace-with-local-internal-token"
    assert test_cfg.ml_internal_token == "replace-with-local-internal-token"


@pytest.mark.parametrize("env", ["staging", "production"])
def test_non_dev_rejects_default_placeholder_token(env: str) -> None:
    with pytest.raises(ValidationError, match="ML_INTERNAL_TOKEN"):
        MLSettings(app_env=env)  # type: ignore[arg-type]


@pytest.mark.parametrize("env", ["staging", "production"])
@pytest.mark.parametrize("bad_token", ["", "short-token", "a" * 31])
def test_non_dev_rejects_weak_or_empty_token(env: str, bad_token: str) -> None:
    with pytest.raises(ValidationError, match="ML_INTERNAL_TOKEN"):
        MLSettings(app_env=env, ml_internal_token=bad_token)  # type: ignore[arg-type]


@pytest.mark.parametrize("env", ["staging", "production"])
def test_non_dev_accepts_strong_token(env: str) -> None:
    strong_token = "ksh_ml_prod_token_9f8a7b6c5d4e3f2a1b0c9d8e7f6a"
    cfg = MLSettings(app_env=env, ml_internal_token=strong_token)  # type: ignore[arg-type]
    assert cfg.ml_internal_token == strong_token
