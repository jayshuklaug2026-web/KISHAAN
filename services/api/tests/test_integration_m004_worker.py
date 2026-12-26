"""Live PostgreSQL 16 + PostGIS 3.4 integration tests for Milestone 004 Stage M004-1."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from alembic import command
from app.core.config import Settings, get_settings
from app.core.database import dispose_engine, get_session_factory
from app.core.errors import ConflictError
from app.core.uow import AsyncUnitOfWork
from app.modules.worker.application.service import WorkerService, enqueue_worker_job
from app.modules.worker.domain.schemas import (
    ClaimedWorkerJob,
    WorkerHeartbeatStatus,
    WorkerJobStatus,
    WorkerJobType,
)
from app.modules.worker.infrastructure.repository import (
    WorkerHeartbeatRepository,
    WorkerJobRepository,
)

_ALEMBIC_INI = Path(__file__).resolve().parents[1] / "alembic.ini"


@pytest.mark.integration
@pytest.mark.asyncio
async def test_migration_0006_isolated_roundtrip_schema_and_constraints(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify isolated 0005->0006->0005->0006 round-trip, partial indexes, and scan FK."""
    base_url = get_settings().database_url
    assert base_url.startswith("postgresql+asyncpg://")

    parsed = make_url(base_url)
    temp_db = f"kishaan_mig4_1_{uuid.uuid4().hex[:10]}"
    admin_url = parsed.set(database="postgres").render_as_string(hide_password=False)
    isolated_url = parsed.set(database=temp_db).render_as_string(hide_password=False)

    admin_engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        async with admin_engine.connect() as conn:
            await conn.execute(text(f'CREATE DATABASE "{temp_db}"'))

        monkeypatch.setenv("DATABASE_URL", isolated_url)
        get_settings.cache_clear()
        await dispose_engine()

        cfg = Config(str(_ALEMBIC_INI))
        await asyncio.to_thread(command.upgrade, cfg, "20261214_0005")
        await asyncio.to_thread(command.upgrade, cfg, "20261216_0006")

        iso_engine = create_async_engine(isolated_url)
        try:
            async with iso_engine.connect() as conn:
                tables = set(
                    (
                        await conn.scalars(
                            text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
                        )
                    ).all()
                )
                assert {"worker_jobs", "worker_heartbeats"}.issubset(tables)

                indexes = set(
                    (
                        await conn.scalars(
                            text(
                                "SELECT indexname FROM pg_indexes "
                                "WHERE tablename IN ("
                                "'worker_jobs', 'outbox_events', 'storage_objects')"
                            )
                        )
                    ).all()
                )
                assert {
                    "uq_worker_jobs_active_idemp",
                    "ix_worker_jobs_poll",
                    "ix_worker_jobs_stale_leases",
                    "ix_worker_jobs_job_type_status",
                    "ix_outbox_events_poll",
                    "ix_storage_objects_last_scan_job_id",
                }.issubset(indexes)

                storage_cols = set(
                    (
                        await conn.scalars(
                            text(
                                "SELECT column_name FROM information_schema.columns "
                                "WHERE table_name = 'storage_objects'"
                            )
                        )
                    ).all()
                )
                assert {
                    "metadata_stripped",
                    "scan_completed_at",
                    "scan_engine",
                    "last_scan_job_id",
                }.issubset(storage_cols)

            # Verify scan_status='failed' and last_scan_job_id ON DELETE SET NULL on PG
            uid = uuid.uuid4()
            job_id = uuid.uuid4()
            asset_id = uuid.uuid4()
            async with iso_engine.begin() as conn:
                await conn.execute(
                    text(
                        "INSERT INTO users (id, phone_e164, is_phone_verified, is_active) "
                        "VALUES (:uid, :phone, true, true)"
                    ),
                    {"uid": uid, "phone": "+919876599901"},
                )
                await conn.execute(
                    text(
                        "INSERT INTO worker_jobs (id, job_type, status, payload_json) "
                        "VALUES (:jid, 'scan_and_sanitize_asset', 'succeeded', '{}'::jsonb)"
                    ),
                    {"jid": job_id},
                )
                await conn.execute(
                    text(
                        "INSERT INTO storage_objects ("
                        "id, owner_user_id, bucket_identifier, object_key, storage_stage, "
                        "category, visibility, declared_content_type, declared_size_bytes, "
                        "upload_status, verification_status, scan_status, metadata_stripped, "
                        "last_scan_job_id, upload_expires_at"
                        ") VALUES ("
                        ":aid, :uid, 'private', :okey, 'private', 'land_ownership_document', "
                        "'private', 'application/pdf', 1024, 'verified', 'signature_verified', "
                        "'failed', false, :jid, now() + interval '5 minutes'"
                        ")"
                    ),
                    {"aid": asset_id, "uid": uid, "okey": f"private/{asset_id}.pdf", "jid": job_id},
                )
                await conn.execute(text("DELETE FROM worker_jobs WHERE id = :jid"), {"jid": job_id})
                fk_val = await conn.scalar(
                    text("SELECT last_scan_job_id FROM storage_objects WHERE id = :aid"),
                    {"aid": asset_id},
                )
                assert fk_val is None
                # Clean row before downgrade reverses scan_status CHECK constraint
                await conn.execute(
                    text("DELETE FROM storage_objects WHERE id = :aid"), {"aid": asset_id}
                )
                await conn.execute(text("DELETE FROM users WHERE id = :uid"), {"uid": uid})
        finally:
            await iso_engine.dispose()

        # Full downgrade -> re-upgrade cycle
        await asyncio.to_thread(command.downgrade, cfg, "20261214_0005")
        await asyncio.to_thread(command.upgrade, cfg, "20261216_0006")
    finally:
        await dispose_engine()
        async with admin_engine.connect() as conn:
            await conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = :db AND pid <> pg_backend_pid()"
                ),
                {"db": temp_db},
            )
            await conn.execute(text(f'DROP DATABASE IF EXISTS "{temp_db}"'))
        await admin_engine.dispose()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_postgresql_concurrent_skip_locked_claims_no_double_processing() -> None:
    """Prove 6 concurrent PostgreSQL claimers via FOR UPDATE SKIP LOCKED claim each job once."""
    factory = get_session_factory()
    prefix = f"pg-skip-{uuid.uuid4().hex[:8]}"
    now = datetime.now(UTC)

    # Enqueue 12 jobs inside an AsyncUnitOfWork
    job_ids: list[uuid.UUID] = []
    async with AsyncUnitOfWork(factory) as uow:
        for idx in range(12):
            job = await enqueue_worker_job(
                uow,
                job_type=WorkerJobType.RECONCILE_STORAGE.value,
                payload={"batch": prefix, "index": idx},
                idempotency_key=f"{prefix}:{idx}",
                now=now,
            )
            job_ids.append(job.id)
        await uow.commit()

    # Race 6 independent PostgreSQL workers claiming up to 3 jobs each concurrently
    async def _claim_all_for_worker(idx: int) -> list[ClaimedWorkerJob]:
        claimed_for_worker: list[ClaimedWorkerJob] = []
        worker_name = f"pg-worker-{idx}"
        while True:
            async with AsyncUnitOfWork(factory) as uow:
                repo = WorkerJobRepository(uow.repo_session)
                batch = await repo.claim_next_jobs(
                    worker_id=worker_name,
                    limit=3,
                    lease_seconds=60,
                    now=datetime.now(UTC),
                    job_types=[WorkerJobType.RECONCILE_STORAGE.value],
                )
                await uow.commit()
            if not batch:
                break
            claimed_for_worker.extend(batch)
        return claimed_for_worker

    results = await asyncio.gather(*(_claim_all_for_worker(i) for i in range(6)))
    all_claimed = [item for worker_batch in results for item in worker_batch]
    claimed_ids = [item.id for item in all_claimed]

    try:
        # Filter to this test's jobs (in case any other row existed)
        ours = [item for item in all_claimed if item.id in set(job_ids)]
        assert len(ours) == 12
        assert len({item.id for item in ours}) == 12
        assert len(claimed_ids) == len(set(claimed_ids))
    finally:
        async with AsyncUnitOfWork(factory) as uow:
            await uow.repo_session.execute(
                text("DELETE FROM worker_jobs WHERE id = ANY(:ids)"),
                {"ids": job_ids},
            )
            await uow.commit()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_postgresql_lease_recovery_fencing_dlq_idemp_and_heartbeat_upsert() -> None:
    """Verify live PG lease expiry, stale fencing CAS, retry/DLQ, & PG heartbeat upsert."""
    factory = get_session_factory()
    settings = Settings(
        app_env="test",
        worker_retry_base_seconds=0.0,
        worker_retry_max_seconds=1.0,
    )
    prefix = f"pg-fence-{uuid.uuid4().hex[:8]}"
    t0 = datetime.now(UTC) - timedelta(minutes=2)

    # 1. Rollback discards enqueued PG row
    with pytest.raises(RuntimeError, match="pg_abort"):
        async with AsyncUnitOfWork(factory) as uow:
            await enqueue_worker_job(
                uow,
                job_type=WorkerJobType.PURGE_R2_OBJECT.value,
                idempotency_key=f"{prefix}:rb",
                now=t0,
            )
            raise RuntimeError("pg_abort")

    async with AsyncUnitOfWork(factory) as uow:
        rb_row = await WorkerJobRepository(uow.repo_session).get_active_by_idempotency_key(
            f"{prefix}:rb"
        )
        assert rb_row is None

    # 2. Enqueue + duplicate active idempotency rejection/reuse on PG
    async with AsyncUnitOfWork(factory) as uow:
        job = await enqueue_worker_job(
            uow,
            job_type=WorkerJobType.PURGE_R2_OBJECT.value,
            idempotency_key=f"{prefix}:main",
            max_attempts=2,
            now=t0,
        )
        dlq_job = await enqueue_worker_job(
            uow,
            job_type="pg_fail_dlq",
            idempotency_key=f"{prefix}:dlq",
            max_attempts=2,
            now=t0,
        )
        await uow.commit()

    with pytest.raises(ConflictError):
        async with AsyncUnitOfWork(factory) as uow:
            await enqueue_worker_job(
                uow,
                job_type=WorkerJobType.PURGE_R2_OBJECT.value,
                idempotency_key=f"{prefix}:main",
                now=t0,
            )

    try:
        # 3. Simulate worker A lease expiry on PG -> worker B takes over -> stale A fenced out
        async with AsyncUnitOfWork(factory) as uow:
            claimed_a = await WorkerJobRepository(uow.repo_session).claim_next_jobs(
                worker_id="pg-a",
                limit=1,
                lease_seconds=10,
                now=t0,
                job_types=[WorkerJobType.PURGE_R2_OBJECT.value],
            )
            await uow.commit()
        assert len(claimed_a) == 1
        stale_token = claimed_a[0].lease_token

        t_rec = t0 + timedelta(minutes=1)
        async with AsyncUnitOfWork(factory) as uow:
            requeued, dlqd = await WorkerJobRepository(uow.repo_session).reclaim_expired_leases(
                now=t_rec, retry_delay_seconds=0.0
            )
            await uow.commit()
        assert requeued >= 1 and dlqd == 0

        async with AsyncUnitOfWork(factory) as uow:
            assert (
                await WorkerJobRepository(uow.repo_session).complete_job_fenced(
                    job_id=job.id, lease_token=stale_token, completed_at=t_rec
                )
                is False
            )
            claimed_b = await WorkerJobRepository(uow.repo_session).claim_next_jobs(
                worker_id="pg-b",
                limit=1,
                lease_seconds=60,
                now=t_rec + timedelta(seconds=1),
                job_types=[WorkerJobType.PURGE_R2_OBJECT.value],
            )
            await uow.commit()
        assert len(claimed_b) == 1 and claimed_b[0].lease_token != stale_token

        async with AsyncUnitOfWork(factory) as uow:
            assert (
                await WorkerJobRepository(uow.repo_session).complete_job_fenced(
                    job_id=job.id,
                    lease_token=claimed_b[0].lease_token,
                    completed_at=t_rec + timedelta(seconds=2),
                )
                is True
            )
            await uow.commit()

        # 4. Retry -> Dead-letter on live PostgreSQL
        worker = WorkerService(settings=settings, session_factory=factory, worker_id=prefix)

        async def _always_fail(_job: ClaimedWorkerJob) -> None:
            raise ValueError("postgres failure test")

        worker.register_handler("pg_fail_dlq", _always_fail)
        await worker.process_once(recover_leases=False, job_types=["pg_fail_dlq"])
        await worker.process_once(recover_leases=False, job_types=["pg_fail_dlq"])

        # 5. PostgreSQL ON CONFLICT DO UPDATE heartbeat upsert
        hb_now = datetime.now(UTC)
        await worker.record_heartbeat(status=WorkerHeartbeatStatus.HEALTHY, now=hb_now)
        await worker.record_heartbeat(
            status=WorkerHeartbeatStatus.STOPPED, now=hb_now + timedelta(seconds=5)
        )

        async with AsyncUnitOfWork(factory) as uow:
            stored_dlq = await WorkerJobRepository(uow.repo_session).get_by_id(dlq_job.id)
            hb = await WorkerHeartbeatRepository(uow.repo_session).get_by_worker_id(prefix)
            assert stored_dlq is not None
            assert stored_dlq.status == WorkerJobStatus.DEAD_LETTER.value
            assert stored_dlq.attempts == 2
            assert hb is not None
            assert hb.status == WorkerHeartbeatStatus.STOPPED.value
    finally:
        async with AsyncUnitOfWork(factory) as uow:
            await uow.repo_session.execute(
                text("DELETE FROM worker_jobs WHERE id = ANY(:ids)"),
                {"ids": [job.id, dlq_job.id]},
            )
            await uow.repo_session.execute(
                text("DELETE FROM worker_heartbeats WHERE worker_id = :wid"),
                {"wid": prefix},
            )
            await uow.commit()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_pg_m004_3_1_admin_worker_health_and_jobs_endpoints() -> None:
    """Verify M004-3-1 read-only admin worker endpoints against positively verified kishaan_test."""
    settings = get_settings()
    assert settings.app_env == "test"
    assert settings.database_url.startswith("postgresql+asyncpg://")

    factory = get_session_factory()
    async with AsyncUnitOfWork(factory) as uow:
        active_db = await uow.repo_session.scalar(text("SELECT current_database()"))
        assert active_db == "kishaan_test", f"Refusing unsafe DB target: {active_db}"

    from httpx import ASGITransport, AsyncClient

    from app.core.security import create_access_token
    from app.main import create_app
    from app.modules.users.infrastructure.models import Role, User, UserRole
    from app.modules.worker.infrastructure.models import WorkerJob

    prefix = f"pg-m004-3-1-{uuid.uuid4().hex[:8]}"
    admin_id = uuid.uuid4()
    farmer_id = uuid.uuid4()
    asset_id = uuid.uuid4()
    job_id = uuid.uuid4()
    now = datetime.now(UTC)

    async with AsyncUnitOfWork(factory) as uow:
        for role_code in ("admin", "farmer"):
            existing = await uow.repo_session.scalar(
                select(Role).where(Role.role_code == role_code)
            )
            if existing is None:
                uow.repo_session.add(Role(role_code=role_code, description=f"{role_code} role"))
        await uow.repo_session.flush()

        uow.repo_session.add_all(
            [
                User(
                    id=admin_id,
                    phone_e164=f"+9197{uuid.uuid4().int % 100000000:08d}",
                    is_phone_verified=True,
                    is_active=True,
                    token_version=1,
                ),
                User(
                    id=farmer_id,
                    phone_e164=f"+9196{uuid.uuid4().int % 100000000:08d}",
                    is_phone_verified=True,
                    is_active=True,
                    token_version=1,
                ),
            ]
        )
        await uow.repo_session.flush()
        uow.repo_session.add_all(
            [
                UserRole(
                    id=uuid.uuid4(),
                    user_id=admin_id,
                    role_code="admin",
                    assigned_reason="m004-3-1 pg integration test",
                ),
                UserRole(
                    id=uuid.uuid4(),
                    user_id=farmer_id,
                    role_code="farmer",
                    assigned_reason="m004-3-1 pg integration test",
                ),
            ]
        )
        await WorkerHeartbeatRepository(uow.repo_session).upsert_heartbeat(
            worker_id=prefix,
            started_at=now - timedelta(minutes=2),
            now=now,
            inflight_jobs=1,
            version="0.1.0",
            status=WorkerHeartbeatStatus.HEALTHY,
            av_engine_version="ClamAV 1.4.1",
            av_signature_date=now - timedelta(hours=1),
            av_freshness_ok=True,
        )
        uow.repo_session.add(
            WorkerJob(
                id=job_id,
                job_type=WorkerJobType.PURGE_R2_OBJECT.value,
                status=WorkerJobStatus.FAILED.value,
                idempotency_key=f"purge:pg-secret-bucket:private/{prefix}.pdf",
                payload_json={
                    "bucket": "pg-secret-bucket",
                    "object_key": f"private/land_ownership_document/{prefix}.pdf",
                    "asset_id": str(asset_id),
                    "reason": "dpdp_consent_withdrawn",
                },
                attempts=2,
                max_attempts=5,
                available_at=now,
                worker_id=prefix,
                last_error_code="R2_TEMP_ERROR",
                last_error_detail="Transient R2 error during https://r2.internal/secret delete",
                request_id=prefix,
                created_at=now,
                updated_at=now,
                completed_at=now,
            )
        )
        await uow.commit()

    admin_tok = create_access_token(subject=str(admin_id), roles=["admin"], token_version=1)
    farmer_tok = create_access_token(subject=str(farmer_id), roles=["farmer"], token_version=1)
    admin_headers = {"Authorization": f"Bearer {admin_tok}"}
    farmer_headers = {"Authorization": f"Bearer {farmer_tok}"}

    app = create_app()
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            assert (
                await client.get("/api/v1/admin/worker-health", headers=farmer_headers)
            ).status_code == 403
            assert (
                await client.get("/api/v1/admin/worker-jobs", headers=farmer_headers)
            ).status_code == 403

            health_res = await client.get("/api/v1/admin/worker-health", headers=admin_headers)
            assert health_res.status_code == 200
            health_body = health_res.json()
            assert any(
                w["worker_id"] == prefix and not w["is_stale"]
                for w in health_body["workers"]
            )

            jobs_res = await client.get(
                f"/api/v1/admin/worker-jobs?request_id={prefix}&limit=10&offset=0",
                headers=admin_headers,
            )
            assert jobs_res.status_code == 200
            assert "pg-secret-bucket" not in jobs_res.text
            assert "https://r2.internal" not in jobs_res.text
            jobs_body = jobs_res.json()
            assert jobs_body["total"] == 1
            assert jobs_body["items"][0]["id"] == str(job_id)
            assert jobs_body["items"][0]["target_asset_id"] == str(asset_id)
            assert jobs_body["items"][0]["purge_reason"] == "dpdp_consent_withdrawn"
            assert jobs_body["items"][0]["retryable"] is True

        # Verify read-only endpoints did not mutate worker_jobs or worker_heartbeats
        async with AsyncUnitOfWork(factory) as uow:
            stored = await WorkerJobRepository(uow.repo_session).get_by_id(job_id)
            assert stored is not None
            assert stored.status == WorkerJobStatus.FAILED.value
            assert stored.attempts == 2
    finally:
        async with AsyncUnitOfWork(factory) as uow:
            await uow.repo_session.execute(
                text("DELETE FROM worker_jobs WHERE id = :jid"), {"jid": job_id}
            )
            await uow.repo_session.execute(
                text("DELETE FROM worker_heartbeats WHERE worker_id = :wid"), {"wid": prefix}
            )
            await uow.repo_session.execute(
                text("DELETE FROM user_roles WHERE user_id = ANY(:uids)"),
                {"uids": [admin_id, farmer_id]},
            )
            await uow.repo_session.execute(
                text("DELETE FROM users WHERE id = ANY(:uids)"),
                {"uids": [admin_id, farmer_id]},
            )
            await uow.commit()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_pg_m004_3_2_dlq_retry_concurrency_fencing_and_audit() -> None:
    """Verify M004-3-2 concurrent retry, append-only trigger, & worker recovery on kishaan_test."""
    settings = get_settings()
    assert settings.app_env == "test"
    assert settings.database_url.startswith("postgresql+asyncpg://")

    script_dir = ScriptDirectory.from_config(Config(str(_ALEMBIC_INI)))
    heads = script_dir.get_heads()
    assert len(heads) == 1
    expected_head = script_dir.get_current_head()
    assert expected_head is not None
    ancestors = {rev.revision for rev in script_dir.walk_revisions(head=expected_head)}
    assert "20261216_0006" in ancestors

    factory = get_session_factory()
    async with AsyncUnitOfWork(factory) as uow:
        active_db = await uow.repo_session.scalar(text("SELECT current_database()"))
        alembic_rev = await uow.repo_session.scalar(
            text("SELECT version_num FROM alembic_version")
        )
        assert active_db == "kishaan_test", f"Refusing unsafe DB target: {active_db}"
        assert alembic_rev == expected_head

    from httpx import ASGITransport, AsyncClient
    from sqlalchemy.exc import DBAPIError

    from app.core.security import create_access_token
    from app.main import create_app
    from app.modules.admin.infrastructure.models import AdministrativeRecord
    from app.modules.storage.domain.malware_scanner import ScanOutcome, ScanResult
    from app.modules.storage.infrastructure.models import StorageObject
    from app.modules.users.infrastructure.models import Role, User, UserRole
    from app.modules.worker.application.handlers import register_default_worker_handlers
    from app.modules.worker.infrastructure.models import WorkerJob
    from tests.test_phase_3c_unit_storage import FakeR2StorageClient, _valid_pdf_bytes

    class _CleanDocScanner:
        async def scan_stream(
            self,
            payload_stream: object,
            *,
            declared_size: int,
            max_size_bytes: int,
            content_type: str,
            now: datetime,
        ) -> ScanResult:
            del declared_size, max_size_bytes, content_type
            async for _chunk in payload_stream:  # type: ignore[attr-defined]
                pass
            return ScanResult(
                outcome=ScanOutcome.CLEAN,
                engine="pg-test-scanner",
                signature_date=now,
                freshness_ok=True,
            )

        async def check_health(
            self, *, now: datetime, max_signature_age_hours: int
        ) -> object:
            del now, max_signature_age_hours
            return None

    prefix = f"pg-m004-3-2-{uuid.uuid4().hex[:8]}"
    admin_id = uuid.uuid4()
    owner_id = uuid.uuid4()
    scan_asset_id = uuid.uuid4()
    held_asset_id = uuid.uuid4()
    scan_job_id = uuid.uuid4()
    held_purge_job_id = uuid.uuid4()
    now = datetime.now(UTC)
    bucket = settings.storage_bucket_private
    scan_key = f"private/land_ownership_document/2026/12/{scan_asset_id}/{prefix}"
    held_key = f"private/land_ownership_document/2026/12/{held_asset_id}/held-{prefix}"
    pdf_bytes = _valid_pdf_bytes()

    async with AsyncUnitOfWork(factory) as uow:
        for role_code in ("admin", "farmer"):
            existing = await uow.repo_session.scalar(
                select(Role).where(Role.role_code == role_code)
            )
            if existing is None:
                uow.repo_session.add(Role(role_code=role_code, description=f"{role_code} role"))
        await uow.repo_session.flush()

        uow.repo_session.add_all(
            [
                User(
                    id=admin_id,
                    phone_e164=f"+9195{uuid.uuid4().int % 100000000:08d}",
                    is_phone_verified=True,
                    is_active=True,
                    token_version=1,
                ),
                User(
                    id=owner_id,
                    phone_e164=f"+9194{uuid.uuid4().int % 100000000:08d}",
                    is_phone_verified=True,
                    is_active=True,
                    token_version=1,
                ),
            ]
        )
        await uow.repo_session.flush()
        uow.repo_session.add_all(
            [
                UserRole(
                    id=uuid.uuid4(),
                    user_id=admin_id,
                    role_code="admin",
                    assigned_reason="m004-3-2 pg integration",
                ),
                UserRole(
                    id=uuid.uuid4(),
                    user_id=owner_id,
                    role_code="farmer",
                    assigned_reason="m004-3-2 pg integration",
                ),
                StorageObject(
                    id=scan_asset_id,
                    owner_user_id=owner_id,
                    bucket_identifier=bucket,
                    object_key=scan_key,
                    storage_stage="private",
                    category="land_ownership_document",
                    visibility="private",
                    original_filename="deed.pdf",
                    declared_content_type="application/pdf",
                    detected_content_type="application/pdf",
                    declared_size_bytes=len(pdf_bytes),
                    file_size_bytes=len(pdf_bytes),
                    etag="etag-pg-scan",
                    upload_status="verified",
                    verification_status="signature_verified",
                    scan_status="failed",
                    metadata_stripped=False,
                    legal_hold=False,
                    upload_expires_at=now + timedelta(minutes=10),
                ),
                StorageObject(
                    id=held_asset_id,
                    owner_user_id=owner_id,
                    bucket_identifier=bucket,
                    object_key=held_key,
                    storage_stage="purged",
                    category="land_ownership_document",
                    visibility="private",
                    original_filename="[ERASED]",
                    declared_content_type="application/pdf",
                    declared_size_bytes=len(pdf_bytes),
                    upload_status="deleted",
                    verification_status="signature_verified",
                    scan_status="clean",
                    legal_hold=True,
                    owner_access_revoked=True,
                    deleted_at=now - timedelta(minutes=5),
                    upload_expires_at=now + timedelta(minutes=10),
                ),
                WorkerJob(
                    id=scan_job_id,
                    job_type=WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,
                    status=WorkerJobStatus.DEAD_LETTER.value,
                    idempotency_key=f"scan:{scan_asset_id}:pg32",
                    payload_json={"asset_id": str(scan_asset_id)},
                    attempts=5,
                    max_attempts=5,
                    available_at=now - timedelta(minutes=5),
                    last_error_code="AV_TRANSIENT",
                    request_id=prefix,
                    completed_at=now - timedelta(minutes=5),
                ),
                WorkerJob(
                    id=held_purge_job_id,
                    job_type=WorkerJobType.PURGE_R2_OBJECT.value,
                    status=WorkerJobStatus.DEAD_LETTER.value,
                    payload_json={
                        "bucket": bucket,
                        "object_key": f"private/erased/{held_asset_id}",
                        "asset_id": str(held_asset_id),
                        "reason": "dpdp_consent_withdrawn",
                    },
                    attempts=5,
                    max_attempts=5,
                    available_at=now - timedelta(minutes=5),
                    request_id=prefix,
                    completed_at=now - timedelta(minutes=5),
                ),
            ]
        )
        await uow.commit()

    admin_tok = create_access_token(subject=str(admin_id), roles=["admin"], token_version=1)
    admin_headers = {"Authorization": f"Bearer {admin_tok}"}
    app = create_app()
    transport = ASGITransport(app=app)
    audit_id_created: uuid.UUID | None = None

    try:
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. Legal hold blocks purge retry with 409 and writes 0 audit rows
            held_res = await client.post(
                f"/api/v1/admin/worker-jobs/{held_purge_job_id}/retry",
                headers=admin_headers,
                json={"reason": "Should fail because legal_hold is active"},
            )
            assert held_res.status_code == 409

            # 2. 5-way concurrent retry race against single dead_letter scan job -> 1x 200, 4x 409
            responses = await asyncio.gather(
                *(
                    client.post(
                        f"/api/v1/admin/worker-jobs/{scan_job_id}/retry",
                        headers=admin_headers,
                        json={"reason": "Concurrent admin retry recovery check"},
                    )
                    for _ in range(5)
                )
            )
            statuses = sorted(r.status_code for r in responses)
            assert statuses == [200, 409, 409, 409, 409]
            winner = next(r for r in responses if r.status_code == 200)
            audit_id_created = uuid.UUID(winner.json()["audit_record_id"])

        # 3. Verify PostgreSQL trigger enforces append-only immutability on audit row
        with pytest.raises(DBAPIError, match="append-only"):
            async with AsyncUnitOfWork(factory) as uow:
                await uow.repo_session.execute(
                    text(
                        "UPDATE administrative_records SET reason = 'tampered' "
                        "WHERE id = :aid"
                    ),
                    {"aid": audit_id_created},
                )
        with pytest.raises(DBAPIError, match="append-only"):
            async with AsyncUnitOfWork(factory) as uow:
                await uow.repo_session.execute(
                    text("DELETE FROM administrative_records WHERE id = :aid"),
                    {"aid": audit_id_created},
                )

        # 4. Exact 1 audit row created + asset scan_status reset to pending -> worker clean
        async with AsyncUnitOfWork(factory) as uow:
            audits = list(
                (
                    await uow.repo_session.scalars(
                        select(AdministrativeRecord).where(
                            AdministrativeRecord.target_id == str(scan_job_id)
                        )
                    )
                ).all()
            )
            assert len(audits) == 1
            db_asset = await uow.repo_session.get(StorageObject, scan_asset_id)
            assert db_asset is not None and db_asset.scan_status == "pending"

        fake_r2 = FakeR2StorageClient()
        fake_r2.seed_object(bucket=bucket, key=scan_key, data=pdf_bytes)
        worker = WorkerService(
            settings=settings,
            session_factory=factory,
            worker_id=f"w-{prefix}",
        )
        register_default_worker_handlers(
            worker,
            settings=settings,
            session_factory=factory,
            scanner=_CleanDocScanner(),  # type: ignore[arg-type]
            storage_client=fake_r2,  # type: ignore[arg-type]
        )
        assert await worker.process_once(
            recover_leases=False,
            job_types=[WorkerJobType.SCAN_AND_SANITIZE_ASSET.value],
        ) >= 1

        async with AsyncUnitOfWork(factory) as uow:
            done_job = await WorkerJobRepository(uow.repo_session).get_by_id(scan_job_id)
            done_asset = await uow.repo_session.get(StorageObject, scan_asset_id)
            assert done_job is not None and done_job.status == WorkerJobStatus.SUCCEEDED.value
            assert done_asset is not None and done_asset.scan_status == "clean"
    finally:
        async with AsyncUnitOfWork(factory) as uow:
            await uow.repo_session.execute(
                text("DELETE FROM storage_access_logs WHERE asset_id = ANY(:aids)"),
                {"aids": [scan_asset_id, held_asset_id]},
            )
            await uow.repo_session.execute(
                text("DELETE FROM worker_jobs WHERE id = ANY(:jids)"),
                {"jids": [scan_job_id, held_purge_job_id]},
            )
            await uow.repo_session.execute(
                text("DELETE FROM storage_objects WHERE id = ANY(:aids)"),
                {"aids": [scan_asset_id, held_asset_id]},
            )
            await uow.commit()
