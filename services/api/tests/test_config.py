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


def test_r2_endpoint_requires_auto_region_and_prod_secrets() -> None:
    with pytest.raises(ValidationError):
        Settings(
            object_storage_endpoint="https://acct123.r2.cloudflarestorage.com",
            object_storage_region="ap-south-1",
        )

    with pytest.raises(ValidationError):
        Settings(
            app_env="production",
            jwt_secret_key="prod-secret-key-at-least-32-chars-long",
            ml_internal_token="prod-ml-token-at-least-32-chars-long",
            object_storage_enabled=True,
            object_storage_endpoint="https://acct123.r2.cloudflarestorage.com",
            object_storage_region="auto",
        )

    valid = Settings(
        app_env="staging",
        jwt_secret_key="staging-secret-key-at-least-32-chars",
        ml_internal_token="staging-ml-token-at-least-32-chars",
        object_storage_enabled=True,
        object_storage_endpoint="https://acct123.r2.cloudflarestorage.com",
        object_storage_region="auto",
        object_storage_access_key_id="r2-key-id",
        object_storage_secret_access_key="r2-secret-key",
        storage_bucket_private="kishaan-private-staging",
    )
    assert valid.object_storage_region == "auto"


def test_trusted_proxy_cidr_and_production_trust_validation() -> None:
    with pytest.raises(ValidationError):
        Settings(trusted_proxy_cidrs=["not-a-valid-cidr"])

    with pytest.raises(ValidationError):
        Settings(
            app_env="production",
            jwt_secret_key="prod-secret-key-at-least-32-chars-long",
            ml_internal_token="prod-ml-token-at-least-32-chars-long",
            trusted_proxy_count=1,
            trusted_proxy_cidrs=[],
        )

    valid_proxy = Settings(
        app_env="production",
        jwt_secret_key="prod-secret-key-at-least-32-chars-long",
        ml_internal_token="prod-ml-token-at-least-32-chars-long",
        trusted_proxy_count=1,
        trusted_proxy_cidrs=["10.0.0.0/8"],
    )
    assert valid_proxy.trusted_proxy_cidrs == ["10.0.0.0/8"]


def test_render_blueprint_enforces_noeviction_security_redis_and_no_app_cache() -> None:
    """Verify UD-3D-05: Render kishaan-redis uses noeviction with zero app cache consumers."""
    from pathlib import Path

    import yaml

    render_yaml_path = Path(__file__).resolve().parents[3] / "infra" / "render.yaml"
    blueprint = yaml.safe_load(render_yaml_path.read_text(encoding="utf-8"))
    services = {svc["name"]: svc for svc in blueprint["services"]}

    redis_svc = services["kishaan-redis"]
    assert redis_svc["type"] == "keyvalue"
    assert redis_svc["maxmemoryPolicy"] == "noeviction"
    assert services["kishaan-api"]["type"] == "pserv"

    # Confirm reference modules (properties, agricultural) never touch security Redis
    app_modules = Path(__file__).resolve().parents[1] / "app" / "modules"
    for ref_mod in ("properties", "agricultural"):
        for py_file in (app_modules / ref_mod).rglob("*.py"):
            src = py_file.read_text(encoding="utf-8")
            assert "redis" not in src.lower(), f"App reference module {py_file} must not use Redis"


def test_dpo_retention_flag_requires_structured_evidence_and_never_self_authorizes() -> None:
    """Verify R1-AUD-02: env flag alone cannot pass prod config or authorize runtime purge."""
    from app.modules.storage.domain.policies import is_superseded_original_purge_authorized

    # Staging/production rejects DPO_RETENTION_POLICY_APPROVED=true without valid metadata
    for bad_kwargs in (
        {},
        {"dpo_retention_approval_reference": "todo", "dpo_retention_approved_at": "2026-12-22Z"},
        {
            "dpo_retention_approval_reference": "VALID-REF-1234",
            "dpo_retention_approved_at": "2026-12-22T10:00:00",  # missing timezone!
            "dpo_retention_approved_by_role": "DPO",
            "dpo_retention_policy_sha256": "a" * 64,
        },
        {
            "dpo_retention_approval_reference": "VALID-REF-1234",
            "dpo_retention_approved_at": "2026-12-22T10:00:00Z",
            "dpo_retention_approved_by_role": "DPO",
            "dpo_retention_policy_sha256": "not-sha256",
        },
    ):
        with pytest.raises(ValidationError):
            Settings(
                app_env="production",
                jwt_secret_key="prod-secret-key-at-least-32-chars-long",
                ml_internal_token="prod-ml-token-at-least-32-chars-long",
                dpo_retention_policy_approved=True,
                **bad_kwargs,
            )

    # Even with complete metadata in Settings, empty formal registry keeps purge blocked
    complete_settings = Settings(
        app_env="production",
        jwt_secret_key="prod-secret-key-at-least-32-chars-long",
        ml_internal_token="prod-ml-token-at-least-32-chars-long",
        dpo_retention_policy_approved=True,
        dpo_retention_approval_reference="TEST-ONLY-DPO-2026-001",
        dpo_retention_approved_at="2026-12-22T10:00:00Z",
        dpo_retention_approved_by_role="DPO",
        dpo_retention_policy_sha256="b" * 64,
    )
    assert (
        is_superseded_original_purge_authorized(
            technical_flag_enabled=complete_settings.dpo_retention_policy_approved,
            approval_reference=complete_settings.dpo_retention_approval_reference,
            approved_at_raw=complete_settings.dpo_retention_approved_at,
            approved_by_role=complete_settings.dpo_retention_approved_by_role,
            policy_sha256=complete_settings.dpo_retention_policy_sha256,
        )
        is False
    )
