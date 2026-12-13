"""Configuration for the isolated KISHAAN ML inference service."""

from functools import lru_cache
from typing import Literal

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_DEV_DEFAULT_ML_TOKEN = "replace-with-local-internal-token"  # noqa: S105


class MLSettings(BaseSettings):
    """Settings for the private AI/ML and BHASHINI NLP service."""

    model_config = SettingsConfigDict(
        env_file=(".env", "../../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_env: Literal["local", "test", "staging", "production"] = "local"
    service_name: str = "kishaan-ml"
    service_version: str = "0.1.0"
    ml_internal_token: str = _DEV_DEFAULT_ML_TOKEN
    bhashini_base_url: str = "https://dhruva-api.bhashini.gov.in"

    @model_validator(mode="after")
    def validate_production_secrets(self) -> "MLSettings":
        """Reject placeholder or weak internal service tokens in staging/production."""
        if self.app_env in {"staging", "production"} and (
            self.ml_internal_token == _DEV_DEFAULT_ML_TOKEN
            or len(self.ml_internal_token) < 32
        ):
            raise ValueError(
                "ML_INTERNAL_TOKEN must be set to a strong >=32 char secret in staging/production."
            )
        return self


@lru_cache(maxsize=1)
def get_ml_settings() -> MLSettings:
    """Return cached ML service settings."""
    return MLSettings()
