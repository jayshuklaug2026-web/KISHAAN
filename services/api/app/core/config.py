"""Application configuration validated via Pydantic Settings."""

import json
from functools import lru_cache
from typing import Annotated, Any, Literal
from urllib.parse import urlparse

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

_DEV_DEFAULT_SECRET = "replace-with-local-dev-secret-at-least-32-chars"  # noqa: S105
_DEV_DEFAULT_ML_TOKEN = "replace-with-local-internal-token"  # noqa: S105


def _validate_origin_url(origin: str) -> str:
    """Validate that a CORS origin is a concrete http(s) origin without wildcards."""
    cleaned = origin.strip().rstrip("/")
    if not cleaned or cleaned == "*":
        raise ValueError("CORS origin must not be empty or wildcard '*'.")
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError(f"Invalid CORS origin URL: '{origin}'.")
    if parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
        raise ValueError(f"CORS origin must not contain paths or query strings: '{origin}'.")
    return f"{parsed.scheme}://{parsed.netloc}"


class Settings(BaseSettings):
    """Typed runtime settings for the KISHAAN Modular Monolith API."""

    model_config = SettingsConfigDict(
        env_file=(".env", "../../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_env: Literal["local", "test", "staging", "production"] = "local"
    app_name: str = "KISHAAN API"
    app_version: str = "0.1.0"
    api_v1_prefix: str = "/api/v1"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    # Database (PostgreSQL + PostGIS)
    database_url: str = Field(
        default="postgresql+asyncpg://kishaan:kishaan_dev_password@localhost:5432/kishaan",
        description="Async SQLAlchemy connection URL.",
    )
    database_pool_size: int = Field(default=10, ge=1, le=100)
    database_max_overflow: int = Field(default=20, ge=0, le=100)
    database_echo: bool = False

    # Redis
    redis_url: str = "redis://localhost:6379/0"

    # Security & JWT
    jwt_secret_key: str = _DEV_DEFAULT_SECRET
    jwt_algorithm: str = "HS256"
    jwt_issuer: str = "kishaan-api"
    jwt_audience: str = "kishaan-clients"
    jwt_access_token_expire_minutes: int = Field(default=15, ge=1, le=1440)
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:3000"]
    )

    # Isolated AI/ML Service Contract
    ml_service_url: str = "http://localhost:8001"
    ml_internal_token: str = _DEV_DEFAULT_ML_TOKEN
    ml_request_timeout_seconds: float = Field(default=2.0, gt=0.1, le=30.0)

    # Object Storage (S3 / Cloudflare R2)
    object_storage_endpoint: str = ""
    object_storage_region: str = "ap-south-1"
    storage_bucket_public: str = "kishaan-public-dev"
    storage_bucket_private: str = "kishaan-private-dev"

    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_cors_origins(cls, value: Any) -> list[str]:
        """Accept either JSON-array or comma-separated CORS_ORIGINS and validate URLs."""
        raw_items: list[str]
        if isinstance(value, list):
            raw_items = [str(item) for item in value]
        elif isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                raise ValueError("CORS_ORIGINS must contain at least one valid origin.")
            if stripped.startswith("["):
                try:
                    decoded = json.loads(stripped)
                except json.JSONDecodeError as exc:
                    raise ValueError("CORS_ORIGINS JSON array is malformed.") from exc
                if not isinstance(decoded, list):
                    raise ValueError("CORS_ORIGINS JSON value must be a list of origin strings.")
                raw_items = [str(item) for item in decoded]
            else:
                raw_items = [part for part in stripped.split(",") if part.strip()]
        else:
            raise ValueError("CORS_ORIGINS must be a list or comma-separated/JSON string.")

        if not raw_items:
            raise ValueError("CORS_ORIGINS must contain at least one valid origin.")

        return [_validate_origin_url(item) for item in raw_items]

    @field_validator("database_url", mode="before")
    @classmethod
    def normalize_database_url(cls, value: str) -> str:
        """Convert Render-style postgres:// or postgresql:// URLs to postgresql+asyncpg://."""
        if isinstance(value, str):
            if value.startswith("postgres://"):
                return "postgresql+asyncpg://" + value.removeprefix("postgres://")
            if value.startswith("postgresql://"):
                return "postgresql+asyncpg://" + value.removeprefix("postgresql://")
        return value

    @field_validator("ml_service_url", mode="before")
    @classmethod
    def normalize_ml_service_url(cls, value: str) -> str:
        """Ensure private host:port values from Render include an HTTP scheme."""
        if isinstance(value, str) and value and not value.startswith(("http://", "https://")):
            return f"http://{value}"
        return value

    @model_validator(mode="after")
    def validate_production_secrets(self) -> "Settings":
        """Reject insecure placeholder secrets in staging or production."""
        if self.app_env in {"staging", "production"}:
            if self.jwt_secret_key == _DEV_DEFAULT_SECRET or len(self.jwt_secret_key) < 32:
                raise ValueError(
                    "JWT_SECRET_KEY must be set to a strong >=32 char secret in staging/production."
                )
            if self.ml_internal_token == _DEV_DEFAULT_ML_TOKEN:
                raise ValueError(
                    "ML_INTERNAL_TOKEN must be overridden in staging/production."
                )
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()
