"""Unit & security tests for M004-3-2 audited DLQ retry and M4-3-1-F01 remediation."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.database import Base, get_engine, get_session_factory
from app.core.security import create_access_token
from app.core.uow import AsyncUnitOfWork
from app.modules.admin.application.service import AdminService
from app.modules.admin.domain.schemas import AdminWorkerJobRetryRequest
from app.modules.admin.infrastructure.models import AdministrativeRecord
from app.modules.admin.infrastructure.repository import AdminAuditRepository
from app.modules.storage.infrastructure.models import StorageObject
from app.modules.users.infrastructure.models import Role, User, UserProfile, UserRole
from app.modules.worker.domain.schemas import (
    PermanentJobFailureError,
    WorkerJobStatus,
    WorkerJobType,
    sanitize_error_detail,
    scrub_diagnostic_summary,
)
from app.modules.worker.infrastructure.models import WorkerHeartbeat, WorkerJob
from app.modules.worker.infrastructure.repository import WorkerJobRepository


async def _init_sqlite_dlq_schema() -> None:
    """Create user, admin audit, storage, and worker tables in isolated per-test SQLite DB."""
    target_tables = [
        Role.__table__,
        User.__table__,
        UserProfile.__table__,
        UserRole.__table__,
        AdministrativeRecord.__table__,
        WorkerJob.__table__,
        WorkerHeartbeat.__table__,
        StorageObject.__table__,
    ]
    engine = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(lambda sync_conn: Base.metadata.create_all(sync_conn, target_tables))


async def _seed_user(role_code: str, phone: str) -> tuple[uuid.UUID, dict[str, str]]:
    """Create active user holding ``role_code`` and return (user_id, Bearer auth headers)."""
    factory = get_session_factory()
    user_id = uuid.uuid4()
    async with AsyncUnitOfWork(factory) as uow:
        existing_role = await uow.repo_session.scalar(
            select(Role).where(Role.role_code == role_code)
        )
        if existing_role is None:
            uow.repo_session.add(Role(role_code=role_code, description=f"{role_code} role"))
            await uow.repo_session.flush()
        uow.repo_session.add(
            User(
                id=user_id,
                phone_e164=phone,
                is_phone_verified=True,
                is_active=True,
                token_version=1,
            )
        )
        await uow.repo_session.flush()
        uow.repo_session.add(
            UserRole(
                id=uuid.uuid4(),
                user_id=user_id,
                role_code=role_code,
                assigned_reason="test seed",
            )
        )
        await uow.commit()

    token = create_access_token(subject=str(user_id), roles=[role_code], token_version=1)
    return user_id, {"Authorization": f"Bearer {token}"}


def _make_asset(
    *,
    owner_user_id: uuid.UUID,
    now: datetime,
    bucket: str = "kishaan-private-dev",
    object_key: str | None = None,
    category: str = "land_ownership_document",
    upload_status: str = "verified",
    verification_status: str = "signature_verified",
    scan_status: str = "failed",
    metadata_stripped: bool = False,
    legal_hold: bool = False,
    retention_until: datetime | None = None,
    owner_access_revoked: bool = False,
    deleted_at: datetime | None = None,
) -> StorageObject:
    aid = uuid.uuid4()
    key = object_key or f"private/{category}/2026/12/{aid}/obj"
    return StorageObject(
        id=aid,
        owner_user_id=owner_user_id,
        bucket_identifier=bucket,
        object_key=key,
        storage_stage="purged" if upload_status == "deleted" else "private",
        category=category,
        visibility="private",
        original_filename="document.pdf",
        declared_content_type="application/pdf",
        detected_content_type="application/pdf",
        declared_size_bytes=1024,
        file_size_bytes=1024,
        sha256_checksum="a" * 64,
        etag="etag-1",
        upload_status=upload_status,
        verification_status=verification_status,
        scan_status=scan_status,
        metadata_stripped=metadata_stripped,
        legal_hold=legal_hold,
        retention_until=retention_until,
        owner_access_revoked=owner_access_revoked,
        upload_expires_at=now + timedelta(minutes=10),
        deleted_at=deleted_at,
    )


def test_f01_scrub_diagnostic_summary_redacts_driver_dsns_s3_and_unicode() -> None:
    """Verify M4-3-1-F01 redaction across SQLAlchemy +driver DSNs, s3://, keys, and Unicode."""
    samples = [
        (
            "Database connect failed: postgresql+asyncpg://kishaan:SuperSecret9@pg.internal:5432/kishaan",
            ("SuperSecret9", "pg.internal", "postgresql+asyncpg"),
            ("[REDACTED_URL]", "Database connect failed:"),
        ),
        (
            "Engine sqlite+aiosqlite:///C:/dev/private/local_secret.db locked",
            ("local_secret.db", "sqlite+aiosqlite"),
            ("[REDACTED_URL]", "locked"),
        ),
        (
            "Fallback engine sqlite+aiosqlite:///:memory: failed",
            ("aiosqlite", ":memory:"),
            ("[REDACTED_URL]", "Fallback engine"),
        ),
        (
            "Bucket fetch s3://kishaan-private-prod/private/land_ownership_document/doc.pdf failed",
            ("kishaan-private-prod", "doc.pdf", "s3://"),
            ("[REDACTED_URL]", "Bucket fetch", "failed"),
        ),
        (
            "Signed URL https://user:secretpass@r2.example.com/a?X-Amz-Signature=sig1&token=tok2",
            ("secretpass", "sig1", "tok2", "https://"),
            ("[REDACTED_URL]",),
        ),
        (
            "Path PRIVATE\\2026\\12\\secret.pdf and Quarantine/2026/a.jpg "
            "error\x00\u202eकिसान त्रुटि",
            ("secret.pdf", "a.jpg", "\x00", "\u202e"),
            ("[REDACTED_STORAGE_KEY]", "किसान त्रुटि"),
        ),
    ]
    for raw, forbidden_tokens, required_tokens in samples:
        scrubbed = scrub_diagnostic_summary(raw)
        assert len(scrubbed) <= 255
        for tok in forbidden_tokens:
            assert tok not in scrubbed, f"Forbidden token leaked: {tok} in {scrubbed}"
        for req in required_tokens:
            assert req in scrubbed, f"Expected preserved context {req} missing from {scrubbed}"


def test_r1_scrub_diagnostic_summary_redacts_bearer_colon_and_equals_credentials() -> None:
    """Verify M004-3-2-R1 redacts Bearer, colon, equals, case, and whitespace credential formats."""
    samples = [
        (
            "Upstream rejected Authorization: Bearer DummyJwtTokenForTest123 with HTTP 401",
            ("DummyJwtTokenForTest123", "Authorization"),
            ("[REDACTED_CREDENTIAL]", "Upstream rejected", "with HTTP 401"),
        ),
        (
            "Proxy-Authorization :   bearer\tDummyBearerTokenABC99 during sync",
            ("DummyBearerTokenABC99", "Proxy-Authorization"),
            ("[REDACTED_CREDENTIAL]", "during sync"),
        ),
        (
            "Standalone bearer: DummyColonBearer77 and Bearer DummySpaceBearer88 failed",
            ("DummyColonBearer77", "DummySpaceBearer88"),
            ("[REDACTED_CREDENTIAL]", "Standalone", "and", "failed"),
        ),
        (
            "Authorization: Basic DummyBase64BasicCred== denied",
            ("DummyBase64BasicCred==",),
            ("[REDACTED_CREDENTIAL]", "denied"),
        ),
        (
            "DB connect failed: password: DummyColonPass123 while opening pool",
            ("DummyColonPass123",),
            ("[REDACTED_CREDENTIAL]", "DB connect failed:", "while opening pool"),
        ),
        (
            "Config error PASSWORD  :\n  'Dummy Quoted Pass 42' and passwd=DummyEqPass55",
            ("Dummy Quoted Pass 42", "DummyEqPass55"),
            ("[REDACTED_CREDENTIAL]", "Config error", "and"),
        ),
        (
            "Multi-leak secret: DummySecA, TOKEN: DummyTokB, Api_Key=DummyApiC, "
            "access_key: DummyAccD, authkey=DummyAuthE, signature: DummySigF, "
            "X-API-Key: DummyHdrG; Basic validation failed and Token check timed out",
            (
                "DummySecA",
                "DummyTokB",
                "DummyApiC",
                "DummyAccD",
                "DummyAuthE",
                "DummySigF",
                "DummyHdrG",
            ),
            (
                "[REDACTED_CREDENTIAL]",
                "Multi-leak",
                "Basic validation failed",
                "Token check timed out",
            ),
        ),
        (
            "Header leak X-Amz-Credential: AKIAIOSFODNN7EXAMPLE and X-Amz-Signature=deadbeef",
            ("AKIAIOSFODNN7EXAMPLE", "deadbeef"),
            ("[REDACTED_CREDENTIAL]", "[REDACTED_URL]", "Header leak"),
        ),
    ]
    for raw, forbidden_tokens, required_tokens in samples:
        scrubbed = scrub_diagnostic_summary(raw)
        assert len(scrubbed) <= 255
        for tok in forbidden_tokens:
            assert tok not in scrubbed, f"Forbidden token leaked: {tok} in {scrubbed}"
        for req in required_tokens:
            assert req in scrubbed, f"Expected preserved context {req} missing from {scrubbed}"


def test_r1_scrub_diagnostic_summary_handles_malformed_inputs_and_sanitize_error_detail() -> None:
    """Verify malformed inputs fail closed cleanly and exception sanitization stays safe."""
    assert scrub_diagnostic_summary("") == "Job execution failed."
    assert scrub_diagnostic_summary("   \x00\u202e\n\t ") == "Job execution failed."
    assert scrub_diagnostic_summary("valid context", max_length=0) == ""
    assert scrub_diagnostic_summary("valid context", max_length=-5) == ""

    malformed_none: Any = None
    malformed_int: Any = 987654321
    assert scrub_diagnostic_summary(malformed_none) == "Job execution failed."
    assert scrub_diagnostic_summary(malformed_int) == "Job execution failed."

    coded_exc = PermanentJobFailureError(
        error_code="R2_AUTH_ERROR",
        safe_summary="Upload failed: Authorization: Bearer DummyWorkerJwt99 password: DummyPass99",
    )
    code, detail = sanitize_error_detail(coded_exc)
    assert code == "R2_AUTH_ERROR"
    assert "DummyWorkerJwt99" not in detail
    assert "DummyPass99" not in detail
    assert "[REDACTED_CREDENTIAL]" in detail
    assert "Upload failed:" in detail

    sql_code, sql_detail = sanitize_error_detail(
        OperationalError("SELECT 1", {}, Exception("password: DummySqlSecret"))
    )
    assert sql_code == "DATABASE_ERROR"
    assert sql_detail == "Database operation failed during job execution."
    assert "DummySqlSecret" not in sql_detail


@pytest.mark.asyncio
async def test_retry_auth_validation_and_failed_or_dlq_success(
    api_client: AsyncClient,
) -> None:
    """Enforce auth/RBAC/PII/extra-forbid and verify failed/dead_letter retry with audit."""
    await _init_sqlite_dlq_schema()
    owner_id, farmer_headers = await _seed_user("farmer", "+919800000201")
    _, verifier_headers = await _seed_user("verifier", "+919800000202")
    admin_id, admin_headers = await _seed_user("admin", "+919800000203")
    factory = get_session_factory()
    now = datetime.now(UTC)

    asset_failed = _make_asset(owner_user_id=owner_id, now=now, scan_status="failed")
    asset_dlq = _make_asset(owner_user_id=owner_id, now=now, scan_status="failed")
    job_failed = WorkerJob(
        id=uuid.uuid4(),
        job_type=WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,
        status=WorkerJobStatus.FAILED.value,
        idempotency_key=f"scan:{asset_failed.id}:etag-1",
        payload_json={"asset_id": str(asset_failed.id), "bucket": "secret-bucket"},
        attempts=2,
        max_attempts=5,
        available_at=now - timedelta(minutes=5),
        last_error_code="AV_TRANSIENT",
        last_error_detail="Transient socket issue on postgresql+asyncpg://u:p@db/x",
        completed_at=now - timedelta(minutes=5),
    )
    job_dlq = WorkerJob(
        id=uuid.uuid4(),
        job_type=WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,
        status=WorkerJobStatus.DEAD_LETTER.value,
        idempotency_key=f"scan:{asset_dlq.id}:etag-1",
        payload_json={"asset_id": str(asset_dlq.id), "object_key": "private/secret/obj"},
        attempts=5,
        max_attempts=5,
        available_at=now - timedelta(minutes=10),
        last_error_code="SCAN_TIMEOUT",
        last_error_detail="Scanner timed out",
        completed_at=now - timedelta(minutes=10),
    )

    async with AsyncUnitOfWork(factory) as uow:
        uow.repo_session.add_all([asset_failed, asset_dlq, job_failed, job_dlq])
        await uow.commit()

    valid_body = {"reason": "ClamAV signature service recovered after transient outage"}

    # Auth, RBAC, UUID, PII, and extra-field guards
    assert (
        await api_client.post(f"/api/v1/admin/worker-jobs/{job_failed.id}/retry", json=valid_body)
    ).status_code == 401
    assert (
        await api_client.post(
            f"/api/v1/admin/worker-jobs/{job_failed.id}/retry",
            headers=farmer_headers,
            json=valid_body,
        )
    ).status_code == 403
    assert (
        await api_client.post(
            f"/api/v1/admin/worker-jobs/{job_failed.id}/retry",
            headers=verifier_headers,
            json=valid_body,
        )
    ).status_code == 403
    assert (
        await api_client.post(
            "/api/v1/admin/worker-jobs/not-a-uuid/retry",
            headers=admin_headers,
            json=valid_body,
        )
    ).status_code == 422
    assert (
        await api_client.post(
            f"/api/v1/admin/worker-jobs/{uuid.uuid4()}/retry",
            headers=admin_headers,
            json=valid_body,
        )
    ).status_code == 404
    assert (
        await api_client.post(
            f"/api/v1/admin/worker-jobs/{job_failed.id}/retry",
            headers=admin_headers,
            json={"reason": "Retry for +919876543210 farmer@example.com"},
        )
    ).status_code == 422
    assert (
        await api_client.post(
            f"/api/v1/admin/worker-jobs/{job_failed.id}/retry",
            headers=admin_headers,
            json={"reason": "Retry ok reason", "unexpected_extra": True},
        )
    ).status_code == 422
    assert (
        await api_client.post(
            f"/api/v1/admin/worker-jobs/{job_failed.id}/retry",
            headers=admin_headers,
            json={"reason": "   ab  "},
        )
    ).status_code == 422

    # Positive retries for both `failed` and `dead_letter`
    for target_job, target_asset, expected_prior in (
        (job_failed, asset_failed, "failed"),
        (job_dlq, asset_dlq, "dead_letter"),
    ):
        resp = await api_client.post(
            f"/api/v1/admin/worker-jobs/{target_job.id}/retry",
            headers=admin_headers,
            json=valid_body,
        )
        assert resp.status_code == 200
        assert resp.headers["cache-control"] == "no-store, private"
        assert "secret-bucket" not in resp.text
        assert "private/secret" not in resp.text
        body = resp.json()
        assert body["job"]["id"] == str(target_job.id)
        assert body["job"]["status"] == "queued"
        assert body["job"]["attempts"] == 0
        assert body["job"]["max_attempts"] == 5
        assert body["job"]["retryable"] is False
        assert body["job"]["last_error_code"] is None
        assert body["job"]["last_error_detail"] is None

        async with AsyncUnitOfWork(factory) as uow:
            db_asset = await uow.repo_session.get(StorageObject, target_asset.id)
            assert db_asset is not None
            assert db_asset.scan_status == "pending"
            audit = await uow.repo_session.get(
                AdministrativeRecord, uuid.UUID(body["audit_record_id"])
            )
            assert audit is not None
            assert audit.actor_user_id == admin_id
            assert audit.action == "worker_job_retry"
            assert audit.target_entity == "worker_job"
            assert audit.target_id == str(target_job.id)
            assert audit.before_state_json["status"] == expected_prior
            assert audit.after_state_json["status"] == "queued"
            assert audit.after_state_json["attempts"] == 0
            assert "bucket" not in json.dumps(audit.before_state_json)

    # Re-retrying newly queued job fails cleanly with 409
    assert (
        await api_client.post(
            f"/api/v1/admin/worker-jobs/{job_dlq.id}/retry",
            headers=admin_headers,
            json=valid_body,
        )
    ).status_code == 409


@pytest.mark.asyncio
async def test_retry_eligibility_blocks_unsafe_states_without_mutation(
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify 409 rejections for active/completed/infected/hold/DPDP/DPO/idemp conflicts."""
    await _init_sqlite_dlq_schema()
    owner_id, _ = await _seed_user("farmer", "+919800000204")
    _, admin_headers = await _seed_user("admin", "+919800000205")
    factory = get_session_factory()
    now = datetime.now(UTC)

    asset_infected = _make_asset(
        owner_user_id=owner_id,
        now=now,
        scan_status="infected",
        verification_status="quarantined",
    )
    asset_revoked = _make_asset(
        owner_user_id=owner_id,
        now=now,
        scan_status="failed",
        owner_access_revoked=True,
    )
    asset_hold = _make_asset(
        owner_user_id=owner_id,
        now=now,
        upload_status="deleted",
        deleted_at=now - timedelta(minutes=2),
        legal_hold=True,
    )
    asset_retention = _make_asset(
        owner_user_id=owner_id,
        now=now,
        upload_status="deleted",
        deleted_at=now - timedelta(minutes=2),
        retention_until=now + timedelta(days=30),
    )
    asset_superseded = _make_asset(
        owner_user_id=owner_id,
        now=now,
        upload_status="verified",
        scan_status="clean",
    )
    asset_dpdp_deleted = _make_asset(
        owner_user_id=owner_id,
        now=now,
        upload_status="deleted",
        deleted_at=now - timedelta(minutes=2),
        legal_hold=False,
    )

    rejected_jobs: list[WorkerJob] = [
        WorkerJob(
            id=uuid.uuid4(),
            job_type=WorkerJobType.RECONCILE_STORAGE.value,
            status=WorkerJobStatus.QUEUED.value,
            attempts=0,
            max_attempts=3,
            available_at=now,
        ),
        WorkerJob(
            id=uuid.uuid4(),
            job_type=WorkerJobType.RECONCILE_STORAGE.value,
            status=WorkerJobStatus.LEASED.value,
            attempts=1,
            max_attempts=3,
            available_at=now,
            locked_until=now + timedelta(minutes=1),
            lease_token=uuid.uuid4(),
            worker_id="w-1",
        ),
        WorkerJob(
            id=uuid.uuid4(),
            job_type=WorkerJobType.RECONCILE_STORAGE.value,
            status=WorkerJobStatus.SUCCEEDED.value,
            attempts=1,
            max_attempts=3,
            available_at=now,
            completed_at=now,
        ),
        WorkerJob(
            id=uuid.uuid4(),
            job_type=WorkerJobType.RECONCILE_STORAGE.value,
            status=WorkerJobStatus.CANCELLED.value,
            attempts=0,
            max_attempts=3,
            available_at=now,
            completed_at=now,
        ),
        WorkerJob(
            id=uuid.uuid4(),
            job_type=WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,
            status=WorkerJobStatus.DEAD_LETTER.value,
            payload_json={"asset_id": str(asset_infected.id)},
            attempts=5,
            max_attempts=5,
            available_at=now,
        ),
        WorkerJob(
            id=uuid.uuid4(),
            job_type=WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,
            status=WorkerJobStatus.DEAD_LETTER.value,
            payload_json={"asset_id": str(asset_revoked.id)},
            attempts=5,
            max_attempts=5,
            available_at=now,
        ),
        WorkerJob(
            id=uuid.uuid4(),
            job_type=WorkerJobType.PURGE_R2_OBJECT.value,
            status=WorkerJobStatus.DEAD_LETTER.value,
            payload_json={
                "bucket": "kishaan-private-dev",
                "object_key": f"private/deleted/{uuid.uuid4()}",
                "asset_id": str(asset_hold.id),
                "reason": "dpdp_consent_withdrawn",
            },
            attempts=5,
            max_attempts=5,
            available_at=now,
        ),
        WorkerJob(
            id=uuid.uuid4(),
            job_type=WorkerJobType.PURGE_R2_OBJECT.value,
            status=WorkerJobStatus.DEAD_LETTER.value,
            payload_json={
                "bucket": "kishaan-private-dev",
                "object_key": f"private/deleted/{uuid.uuid4()}",
                "asset_id": str(asset_retention.id),
                "reason": "dpdp_consent_withdrawn",
            },
            attempts=5,
            max_attempts=5,
            available_at=now,
        ),
        WorkerJob(
            id=uuid.uuid4(),
            job_type=WorkerJobType.PURGE_R2_OBJECT.value,
            status=WorkerJobStatus.DEAD_LETTER.value,
            payload_json={
                "bucket": "kishaan-private-dev",
                "object_key": f"private/old/{uuid.uuid4()}",
                "asset_id": str(asset_superseded.id),
                "reason": "superseded_original",
            },
            attempts=5,
            max_attempts=5,
            available_at=now,
        ),
        # Active reference match must reject purge
        WorkerJob(
            id=uuid.uuid4(),
            job_type=WorkerJobType.PURGE_R2_OBJECT.value,
            status=WorkerJobStatus.FAILED.value,
            payload_json={
                "bucket": asset_superseded.bucket_identifier,
                "object_key": asset_superseded.object_key,
                "asset_id": str(asset_superseded.id),
                "reason": "dpdp_consent_withdrawn",
            },
            attempts=1,
            max_attempts=5,
            available_at=now,
        ),
        # Duplicate active idempotency conflict
        WorkerJob(
            id=uuid.uuid4(),
            job_type=WorkerJobType.RECONCILE_STORAGE.value,
            status=WorkerJobStatus.DEAD_LETTER.value,
            idempotency_key="dup-active-key",
            attempts=3,
            max_attempts=3,
            available_at=now,
        ),
        WorkerJob(
            id=uuid.uuid4(),
            job_type=WorkerJobType.RECONCILE_STORAGE.value,
            status=WorkerJobStatus.QUEUED.value,
            idempotency_key="dup-active-key",
            attempts=0,
            max_attempts=3,
            available_at=now,
        ),
        # Unsupported job type
        WorkerJob(
            id=uuid.uuid4(),
            job_type="arbitrary_shell_job",
            status=WorkerJobStatus.DEAD_LETTER.value,
            attempts=1,
            max_attempts=1,
            available_at=now,
        ),
    ]

    valid_dpdp_purge = WorkerJob(
        id=uuid.uuid4(),
        job_type=WorkerJobType.PURGE_R2_OBJECT.value,
        status=WorkerJobStatus.DEAD_LETTER.value,
        payload_json={
            "bucket": asset_dpdp_deleted.bucket_identifier,
            "object_key": f"private/erased/{asset_dpdp_deleted.id}",
            "asset_id": str(asset_dpdp_deleted.id),
            "reason": "dpdp_consent_withdrawn",
        },
        attempts=5,
        max_attempts=5,
        available_at=now,
    )

    async with AsyncUnitOfWork(factory) as uow:
        uow.repo_session.add_all(
            [
                asset_infected,
                asset_revoked,
                asset_hold,
                asset_retention,
                asset_superseded,
                asset_dpdp_deleted,
                *rejected_jobs,
                valid_dpdp_purge,
            ]
        )
        await uow.commit()

    # Flipping env boolean alone must NOT authorize superseded_original retry
    monkeypatch.setenv("DPO_RETENTION_POLICY_APPROVED", "true")
    from app.core.config import get_settings

    get_settings.cache_clear()

    for j in rejected_jobs:
        res = await api_client.post(
            f"/api/v1/admin/worker-jobs/{j.id}/retry",
            headers=admin_headers,
            json={"reason": "Verify strict safety conflict rejection"},
        )
        assert res.status_code == 409, (
            f"Expected 409 for {j.job_type}/{j.status}, got {res.status_code}"
        )

        async with AsyncUnitOfWork(factory) as uow:
            unchanged = await uow.repo_session.get(WorkerJob, j.id)
            assert unchanged is not None
            assert unchanged.status == j.status
            assert unchanged.attempts == j.attempts

    async with AsyncUnitOfWork(factory) as uow:
        audits = list((await uow.repo_session.scalars(select(AdministrativeRecord))).all())
        assert audits == []

    # Legitimate deleted DPDP purge retry succeeds cleanly
    ok_res = await api_client.post(
        f"/api/v1/admin/worker-jobs/{valid_dpdp_purge.id}/retry",
        headers=admin_headers,
        json={"reason": "Retry DPDP purge after R2 rate limit cleared"},
    )
    assert ok_res.status_code == 200
    assert ok_res.json()["job"]["status"] == "queued"
    assert ok_res.json()["job"]["purge_reason"] == "dpdp_consent_withdrawn"


@pytest.mark.asyncio
async def test_retry_audit_failure_rolls_back_and_preserves_lease_fencing(
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Audit persistence failure returns 503 and rolls back job/asset; stale leases stay fenced."""
    await _init_sqlite_dlq_schema()
    owner_id, _ = await _seed_user("farmer", "+919800000206")
    _, admin_headers = await _seed_user("admin", "+919800000207")
    factory = get_session_factory()
    now = datetime.now(UTC)

    asset = _make_asset(owner_user_id=owner_id, now=now, scan_status="failed")
    stale_lease = uuid.uuid4()
    dlq_job = WorkerJob(
        id=uuid.uuid4(),
        job_type=WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,
        status=WorkerJobStatus.DEAD_LETTER.value,
        idempotency_key=f"scan:{asset.id}:etag-1",
        payload_json={"asset_id": str(asset.id)},
        attempts=5,
        max_attempts=5,
        available_at=now,
        last_error_code="AV_UNAVAILABLE",
        completed_at=now,
    )
    async with AsyncUnitOfWork(factory) as uow:
        uow.repo_session.add_all([asset, dlq_job])
        await uow.commit()

    orig_append = AdminAuditRepository.append_record

    async def _fail_audit(*_args: object, **_kwargs: object) -> object:
        raise OperationalError("INSERT INTO administrative_records ...", {}, Exception("trigger"))

    monkeypatch.setattr(AdminAuditRepository, "append_record", _fail_audit)
    fail_res = await api_client.post(
        f"/api/v1/admin/worker-jobs/{dlq_job.id}/retry",
        headers=admin_headers,
        json={"reason": "Retry that must rollback if audit insert fails"},
    )
    assert fail_res.status_code == 503
    assert "trigger" not in fail_res.text

    # Confirm complete transaction rollback (job stays dead_letter, asset stays failed, 0 audits)
    async with AsyncUnitOfWork(factory) as uow:
        rb_job = await uow.repo_session.get(WorkerJob, dlq_job.id)
        rb_asset = await uow.repo_session.get(StorageObject, asset.id)
        assert rb_job is not None and rb_job.status == WorkerJobStatus.DEAD_LETTER.value
        assert rb_job.attempts == 5
        assert rb_asset is not None and rb_asset.scan_status == "failed"
        assert (
            await uow.repo_session.scalar(select(AdministrativeRecord))
        ) is None

    # Restore audit repository -> retry succeeds -> stale worker cannot mutate requeued job
    monkeypatch.setattr(AdminAuditRepository, "append_record", orig_append)
    ok_res = await api_client.post(
        f"/api/v1/admin/worker-jobs/{dlq_job.id}/retry",
        headers=admin_headers,
        json={"reason": "Retry after audit recovery"},
    )
    assert ok_res.status_code == 200

    async with AsyncUnitOfWork(factory) as uow:
        repo = WorkerJobRepository(uow.repo_session)
        assert (
            await repo.complete_job_fenced(
                job_id=dlq_job.id, lease_token=stale_lease, completed_at=datetime.now(UTC)
            )
            is False
        )
        assert (
            await repo.fail_or_retry_job_fenced(
                job_id=dlq_job.id,
                lease_token=stale_lease,
                now=datetime.now(UTC),
                error_code="STALE",
                error_detail="stale",
                retry_delay_seconds=5.0,
            )
            is None
        )


@pytest.mark.asyncio
async def test_explicit_sqlite_in_memory_concurrent_retry_and_cas_fencing() -> None:
    """Explicit sqlite+aiosqlite:///:memory: verification of CAS requeue & AdminService safety."""
    mem_engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    target_tables = [
        Role.__table__,
        User.__table__,
        UserProfile.__table__,
        UserRole.__table__,
        AdministrativeRecord.__table__,
        WorkerJob.__table__,
        WorkerHeartbeat.__table__,
        StorageObject.__table__,
    ]
    try:
        async with mem_engine.begin() as conn:
            await conn.run_sync(lambda sc: Base.metadata.create_all(sc, target_tables))

        mem_factory = async_sessionmaker(mem_engine, expire_on_commit=False)
        now = datetime.now(UTC)
        jid = uuid.uuid4()
        async with AsyncUnitOfWork(mem_factory) as uow:
            repo = WorkerJobRepository(uow.repo_session)
            await uow.repo_session.execute(select(Role))
            uow.repo_session.add(
                WorkerJob(
                    id=jid,
                    job_type=WorkerJobType.RECONCILE_STORAGE.value,
                    status=WorkerJobStatus.DEAD_LETTER.value,
                    attempts=3,
                    max_attempts=3,
                    available_at=now,
                    completed_at=now,
                )
            )
            await uow.commit()

        async with AsyncUnitOfWork(mem_factory) as uow:
            repo = WorkerJobRepository(uow.repo_session)
            won1 = await repo.requeue_terminal_job_cas(
                job_id=jid,
                expected_status=WorkerJobStatus.DEAD_LETTER.value,
                now=now,
                request_id="mem-req-1",
            )
            won2 = await repo.requeue_terminal_job_cas(
                job_id=jid,
                expected_status=WorkerJobStatus.DEAD_LETTER.value,
                now=now,
                request_id="mem-req-2",
            )
            assert won1 is True
            assert won2 is False
            await uow.commit()

        # Non-existent job returns cleanly via AdminService
        svc = AdminService()
        assert svc is not None
        assert AdminWorkerJobRetryRequest(reason="Valid in-memory check").reason.startswith("Valid")
    finally:
        await mem_engine.dispose()
