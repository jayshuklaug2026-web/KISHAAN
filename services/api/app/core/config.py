"""Application configuration validated via Pydantic Settings."""

import ipaddress
import json
import re
from functools import lru_cache
from typing import Annotated, Any, Literal
from urllib.parse import urlparse

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

_DEV_DEFAULT_SECRET = "replace-with-local-dev-secret-at-least-32-chars"  # noqa: S105
_DEV_DEFAULT_ML_TOKEN = "replace-with-local-internal-token"  # noqa: S105
_DNS_LABEL_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")


def assert_safe_private_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> None:
    """Reject global, unspecified, loopback, link-local, multicast, reserved, or non-private IPs."""
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        assert_safe_private_ip(ip_obj.ipv4_mapped)
        return
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.is_site_local:
        raise ValueError("CLAMAV_HOST must not target deprecated IPv6 site-local addresses.")
    if (
        ip_obj.is_global
        or ip_obj.is_unspecified
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or not ip_obj.is_private
    ):
        raise ValueError(
            "CLAMAV_HOST must target a private RFC1918/RFC4193 destination "
            "(never public, loopback, link-local, unspecified, multicast, or reserved IPs)."
        )


def validate_private_clamav_target(value: Any, *, allow_empty: bool = False) -> str:
    """Validate CLAMAV_HOST syntax and ensure literal IP targets are strictly private."""
    if value is None:
        if allow_empty:
            return ""
        raise ValueError("CLAMAV_HOST must not be blank.")
    raw = str(value)
    if raw == "":
        if allow_empty:
            return ""
        raise ValueError("CLAMAV_HOST must not be blank.")
    cleaned = raw.strip()
    if not cleaned:
        raise ValueError("CLAMAV_HOST must not be blank whitespace.")

    if (
        "://" in cleaned
        or any(
            ch in cleaned
            for ch in ("/", "\\", "?", "#", "@", "[", "]", "%", " ", "\t", "\n", "\r")
        )
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned)
    ):
        raise ValueError(
            "CLAMAV_HOST must be an internal hostname or private IP "
            "(no URL schemes, paths, queries, fragments, credentials, or whitespace)."
        )

    try:
        ip_obj = ipaddress.ip_address(cleaned)
    except ValueError:
        pass
    else:
        assert_safe_private_ip(ip_obj)
        return str(ip_obj)

    if ":" in cleaned:
        raise ValueError(
            "CLAMAV_HOST must not include an embedded port suffix or invalid IPv6 colons; "
            "use CLAMAV_PORT instead."
        )

    lowered = cleaned.lower()
    if (
        lowered == "localhost"
        or lowered.endswith(".localhost")
        or lowered in {"ip6-localhost", "ip6-loopback"}
    ):
        raise ValueError("CLAMAV_HOST must not target loopback hostnames.")

    if len(cleaned) > 253 or cleaned.startswith(".") or cleaned.endswith(".") or ".." in cleaned:
        raise ValueError("CLAMAV_HOST hostname syntax is invalid.")

    labels = cleaned.split(".")
    if any(not _DNS_LABEL_RE.match(lbl) for lbl in labels):
        raise ValueError("CLAMAV_HOST contains invalid DNS hostname labels.")

    last_label = labels[-1].lower()
    if last_label.isdigit() or (len(labels) == 1 and re.fullmatch(r"0x[0-9a-f]+", last_label)):
        raise ValueError(
            "CLAMAV_HOST must not use malformed or numeric/hex IP representations."
        )

    return cleaned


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
    jwt_signing_keys: Annotated[dict[str, str], NoDecode] = Field(default_factory=dict)
    jwt_active_kid: str = ""
    jwt_algorithm: str = "HS256"
    jwt_issuer: str = "kishaan-api"
    jwt_audience: str = "kishaan-clients"
    jwt_access_token_expire_minutes: int = Field(default=15, ge=1, le=1440)
    refresh_token_expire_days: int = Field(default=30, ge=1, le=90)
    refresh_cookie_name: str = "kishaan_refresh"
    cookie_secure: bool | None = None
    trusted_proxy_count: int = Field(default=0, ge=0, le=10)
    trusted_proxy_cidrs: Annotated[list[str], NoDecode] = Field(default_factory=list)
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:3000"]
    )

    # MSG91 / OTP Policy
    otp_delivery_enabled: bool = True
    msg91_auth_key: str = ""
    msg91_template_id: str = ""
    msg91_sender_id: str = ""
    msg91_base_url: str = "https://control.msg91.com/api/v5/otp"
    otp_daily_budget_limit: int = Field(default=1000, ge=1, le=1_000_000)
    otp_ttl_seconds: int = Field(default=300, ge=60, le=900)
    otp_cooldown_seconds: int = Field(default=60, ge=10, le=300)
    otp_max_attempts: int = Field(default=5, ge=1, le=10)
    otp_lockout_seconds: int = Field(default=900, ge=60, le=86400)
    auth_audit_retention_days: int = Field(default=365, ge=30, le=3650)

    # Isolated AI/ML Service Contract
    ml_service_url: str = "http://localhost:8001"
    ml_internal_token: str = _DEV_DEFAULT_ML_TOKEN
    ml_request_timeout_seconds: float = Field(default=2.0, gt=0.1, le=30.0)

    # Object Storage (S3 / Cloudflare R2)
    object_storage_enabled: bool = False
    object_storage_endpoint: str = ""
    object_storage_region: str = "auto"
    object_storage_access_key_id: str = ""
    object_storage_secret_access_key: str = ""
    storage_bucket_public: str = "kishaan-public-dev"
    storage_bucket_private: str = "kishaan-private-dev"
    object_storage_upload_url_ttl_seconds: int = Field(default=300, ge=60, le=600)
    object_storage_download_url_ttl_seconds: int = Field(default=90, ge=30, le=300)
    object_storage_quota_max_assets: int = Field(default=100, ge=1, le=100_000)
    object_storage_quota_max_bytes: int = Field(
        default=524_288_000, ge=1_048_576, le=107_374_182_400
    )

    # Background Worker & Document Security Pipeline (kishaan-worker)
    worker_poll_interval_seconds: float = Field(default=2.0, gt=0.05, le=60.0)
    worker_concurrency: int = Field(default=4, ge=1, le=32)
    worker_job_timeout_seconds: float = Field(default=60.0, ge=1.0, le=600.0)
    worker_lease_seconds: int = Field(default=90, ge=5, le=1800)
    worker_max_attempts: int = Field(default=5, ge=1, le=20)
    worker_retry_base_seconds: float = Field(default=5.0, ge=0.0, le=300.0)
    worker_retry_max_seconds: float = Field(default=300.0, ge=1.0, le=3600.0)
    worker_heartbeat_interval_seconds: float = Field(default=15.0, ge=1.0, le=300.0)
    worker_shutdown_drain_seconds: float = Field(default=15.0, ge=0.5, le=120.0)
    outbox_relay_subscribed_event_types: Annotated[list[str], NoDecode] = Field(
        default_factory=list
    )
    outbox_relay_batch_size: int = Field(default=50, ge=1, le=500)
    worker_reconcile_interval_seconds: float = Field(default=300.0, ge=5.0, le=86400.0)
    av_max_signature_age_hours: int = Field(default=72, ge=1, le=720)
    clamav_enabled: bool = False
    clamav_host: str = ""
    clamav_port: int = Field(default=3310, ge=1, le=65535)
    clamav_connect_timeout_seconds: float = Field(default=3.0, gt=0.1, le=30.0)
    clamav_scan_timeout_seconds: float = Field(default=30.0, ge=1.0, le=300.0)
    av_scan_concurrency: int = Field(default=2, ge=1, le=16)
    image_sanitize_concurrency: int = Field(default=1, ge=1, le=4)
    image_max_pixels: int = Field(default=16_000_000, ge=1_000_000, le=25_000_000)
    image_max_dimension: int = Field(default=8_192, ge=256, le=16_384)
    image_sanitize_timeout_seconds: float = Field(default=20.0, gt=0.5, le=120.0)
    # Technical opt-in only; superseded-original deletion ALSO requires verified formal DPO proof
    dpo_retention_policy_approved: bool = False
    dpo_retention_approval_reference: str = ""
    dpo_retention_approved_at: str = ""
    dpo_retention_approved_by_role: str = ""
    dpo_retention_policy_sha256: str = ""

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

    @field_validator("jwt_signing_keys", mode="before")
    @classmethod
    def parse_jwt_signing_keys(cls, value: Any) -> dict[str, str]:
        """Parse JWT_SIGNING_KEYS from dict, JSON object string, or comma-separated kid=secret."""
        if not value:
            return {}
        raw_map: dict[str, str]
        if isinstance(value, dict):
            raw_map = {str(k).strip(): str(v) for k, v in value.items()}
        elif isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return {}
            if stripped.startswith("{"):
                try:
                    decoded = json.loads(stripped)
                except json.JSONDecodeError as exc:
                    raise ValueError("JWT_SIGNING_KEYS JSON object is malformed.") from exc
                if not isinstance(decoded, dict):
                    raise ValueError("JWT_SIGNING_KEYS must decode to a JSON object.")
                raw_map = {str(k).strip(): str(v) for k, v in decoded.items()}
            else:
                raw_map = {}
                for pair in stripped.split(","):
                    part = pair.strip()
                    if not part:
                        continue
                    if "=" not in part:
                        raise ValueError(
                            "JWT_SIGNING_KEYS entries must follow 'kid=secret' or JSON object."
                        )
                    kid, secret = part.split("=", 1)
                    raw_map[kid.strip()] = secret.strip()
        else:
            raise ValueError("JWT_SIGNING_KEYS must be a dict or string.")

        for kid, secret in raw_map.items():
            if not kid:
                raise ValueError("JWT signing key ID (kid) must not be empty.")
            if not secret:
                raise ValueError(f"JWT signing secret for kid '{kid}' must not be empty.")
        return raw_map

    @field_validator("trusted_proxy_cidrs", mode="before")
    @classmethod
    def parse_trusted_proxy_cidrs(cls, value: Any) -> list[str]:
        """Parse optional comma-separated or JSON list of trusted proxy IPv4/IPv6 CIDRs."""
        if not value:
            return []
        raw_items: list[str]
        if isinstance(value, list):
            raw_items = [str(item).strip() for item in value if str(item).strip()]
        elif isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return []
            if stripped.startswith("["):
                decoded = json.loads(stripped)
                if not isinstance(decoded, list):
                    raise ValueError("TRUSTED_PROXY_CIDRS JSON value must be a list.")
                raw_items = [str(item).strip() for item in decoded if str(item).strip()]
            else:
                raw_items = [item.strip() for item in stripped.split(",") if item.strip()]
        else:
            raise ValueError("TRUSTED_PROXY_CIDRS must be a list or comma-separated string.")
        for cidr in raw_items:
            ipaddress.ip_network(cidr, strict=False)
        return raw_items

    @field_validator("outbox_relay_subscribed_event_types", mode="before")
    @classmethod
    def parse_outbox_relay_subscribed_event_types(cls, value: Any) -> list[str]:
        """Parse allowlisted outbox relay event types and forbid Phase 3B auth SMS rows."""
        if not value:
            return []
        raw_items: list[str]
        if isinstance(value, list):
            raw_items = [str(item).strip() for item in value if str(item).strip()]
        elif isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return []
            if stripped.startswith("["):
                decoded = json.loads(stripped)
                if not isinstance(decoded, list):
                    raise ValueError(
                        "OUTBOX_RELAY_SUBSCRIBED_EVENT_TYPES JSON value must be a list."
                    )
                raw_items = [str(item).strip() for item in decoded if str(item).strip()]
            else:
                raw_items = [item.strip() for item in stripped.split(",") if item.strip()]
        else:
            raise ValueError(
                "OUTBOX_RELAY_SUBSCRIBED_EVENT_TYPES must be a list or comma-separated string."
            )

        deduped = list(dict.fromkeys(raw_items))
        if "OtpDispatchAttempt" in deduped:
            raise ValueError(
                "OtpDispatchAttempt is owned exclusively by Phase 3B AuthService and cannot be "
                "added to OUTBOX_RELAY_SUBSCRIBED_EVENT_TYPES."
            )
        return deduped

    @field_validator("clamav_host", mode="before")
    @classmethod
    def validate_private_clamav_host(cls, value: Any) -> str:
        """Ensure CLAMAV_HOST is a private TCP hostname/IP and never a public/loopback URL."""
        return validate_private_clamav_target(value, allow_empty=True)

    @model_validator(mode="after")
    def validate_production_secrets(self) -> "Settings":
        """Reject insecure placeholder secrets and invalid multi-key configs."""
        if self.app_env == "test" and "database_url" not in self.model_fields_set:
            self.database_url = (
                "postgresql+asyncpg://kishaan:kishaan_dev_password@localhost:5432/kishaan_test"
            )

        if self.jwt_active_kid and self.jwt_signing_keys and (
            self.jwt_active_kid not in self.jwt_signing_keys
        ):
            raise ValueError("JWT_ACTIVE_KID must reference a key inside JWT_SIGNING_KEYS.")

        if self.jwt_signing_keys:
            for kid, secret in self.jwt_signing_keys.items():
                if self.app_env in {"staging", "production"} and (
                    secret == _DEV_DEFAULT_SECRET or len(secret) < 32
                ):
                    raise ValueError(
                        f"JWT signing secret for kid '{kid}' must be >=32 chars in staging/prod."
                    )

        if self.app_env in {"staging", "production"}:
            has_valid_keyring = bool(self.jwt_signing_keys)
            if not has_valid_keyring and (
                self.jwt_secret_key == _DEV_DEFAULT_SECRET or len(self.jwt_secret_key) < 32
            ):
                raise ValueError(
                    "JWT_SECRET_KEY or JWT_SIGNING_KEYS must be >=32 chars in staging/production."
                )
            if self.ml_internal_token == _DEV_DEFAULT_ML_TOKEN:
                raise ValueError(
                    "ML_INTERNAL_TOKEN must be overridden in staging/production."
                )
            if self.trusted_proxy_count > 0 and not self.trusted_proxy_cidrs:
                raise ValueError(
                    "TRUSTED_PROXY_CIDRS must be configured when TRUSTED_PROXY_COUNT > 0 "
                    "in staging/production."
                )

        endpoint_lower = self.object_storage_endpoint.strip().lower()
        if "r2.cloudflarestorage.com" in endpoint_lower:
            if self.object_storage_region.strip() != "auto":
                raise ValueError(
                    "OBJECT_STORAGE_REGION must be 'auto' when using Cloudflare R2 endpoints."
                )
            if self.app_env in {"staging", "production"} and not endpoint_lower.startswith(
                "https://"
            ):
                raise ValueError(
                    "OBJECT_STORAGE_ENDPOINT must use https:// in staging/production."
                )

        if self.object_storage_enabled and self.app_env in {"staging", "production"}:
            if not endpoint_lower.startswith("https://"):
                raise ValueError(
                    "OBJECT_STORAGE_ENDPOINT (https://...) is required when "
                    "OBJECT_STORAGE_ENABLED=true in staging/production."
                )
            if (
                not self.object_storage_access_key_id.strip()
                or not self.object_storage_secret_access_key.strip()
                or not self.storage_bucket_private.strip()
            ):
                raise ValueError(
                    "R2 access credentials and STORAGE_BUCKET_PRIVATE are required when "
                    "OBJECT_STORAGE_ENABLED=true in staging/production."
                )

        if self.clamav_enabled and not self.clamav_host.strip():
            raise ValueError("CLAMAV_HOST must be configured when CLAMAV_ENABLED=true.")

        if self.dpo_retention_policy_approved and self.app_env in {"staging", "production"}:
            from app.modules.storage.domain.policies import parse_dpo_approval_metadata

            if (
                parse_dpo_approval_metadata(
                    approval_reference=self.dpo_retention_approval_reference,
                    approved_at_raw=self.dpo_retention_approved_at,
                    approved_by_role=self.dpo_retention_approved_by_role,
                    policy_sha256=self.dpo_retention_policy_sha256,
                )
                is None
            ):
                raise ValueError(
                    "DPO_RETENTION_POLICY_APPROVED=true requires complete verified DPO metadata "
                    "(DPO_RETENTION_APPROVAL_REFERENCE, ISO-8601 UTC DPO_RETENTION_APPROVED_AT, "
                    "DPO_RETENTION_APPROVED_BY_ROLE, and 64-hex DPO_RETENTION_POLICY_SHA256) "
                    "in staging/production."
                )
        return self

    @property
    def is_cookie_secure(self) -> bool:
        """Return whether Secure cookie attribute should be enabled."""
        if self.cookie_secure is not None:
            return self.cookie_secure
        return self.app_env in {"staging", "production"}

    def get_jwt_keyring(self) -> tuple[str, dict[str, str]]:
        """Return (active_kid, kid -> secret mapping) for HS256 signing & verification."""
        if self.jwt_signing_keys:
            active_kid = self.jwt_active_kid or next(iter(self.jwt_signing_keys))
            return active_kid, dict(self.jwt_signing_keys)
        return "default", {"default": self.jwt_secret_key}


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()
