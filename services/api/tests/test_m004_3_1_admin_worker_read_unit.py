"""Unit & security tests for M004-3-1 read-only admin worker-health & worker-jobs APIs."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.core.database import Base, get_engine, get_session_factory
from app.core.security import create_access_token
from app.core.uow import AsyncUnitOfWork
from app.modules.users.infrastructure.models import Role, User, UserProfile, UserRole
from app.modules.worker.domain.schemas import WorkerHeartbeatStatus, WorkerJobStatus, WorkerJobType
from app.modules.worker.infrastructure.models import WorkerHeartbeat, WorkerJob
from app.modules.worker.infrastructure.repository import (
    WorkerHeartbeatRepository,
    WorkerJobRepository,
)


async def _init_sqlite_admin_worker_schema() -> None:
    """Create minimal user + worker tables in isolated per-test SQLite DB."""
    target_tables = [
        Role.__table__,
        User.__table__,
        UserProfile.__table__,
        UserRole.__table__,
        WorkerJob.__table__,
        WorkerHeartbeat.__table__,
    ]
    engine = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(lambda sync_conn: Base.metadata.create_all(sync_conn, target_tables))


async def _seed_user_with_role(role_code: str, phone: str) -> tuple[uuid.UUID, dict[str, str]]:
    """Create an active user holding ``role_code`` and return (user_id, auth_headers)."""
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

    token = create_access_token(
        subject=str(user_id),
        roles=[role_code],
        token_version=1,
    )
    return user_id, {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_worker_read_repositories_remain_readonly_and_bounded() -> None:
    """Verify count_by_status, list_jobs_for_admin, and list_heartbeats semantics."""
    await _init_sqlite_admin_worker_schema()
    factory = get_session_factory()
    now = datetime.now(UTC)

    async with AsyncUnitOfWork(factory) as uow:
        hb_repo = WorkerHeartbeatRepository(uow.repo_session)
        job_repo = WorkerJobRepository(uow.repo_session)
        assert await hb_repo.list_heartbeats() == []
        empty_counts = await job_repo.count_by_status()
        assert all(empty_counts[s.value] == 0 for s in WorkerJobStatus)

        await hb_repo.upsert_heartbeat(
            worker_id="w-older",
            started_at=now - timedelta(minutes=20),
            now=now - timedelta(minutes=5),
            inflight_jobs=0,
            version="0.1.0",
            status=WorkerHeartbeatStatus.HEALTHY,
            av_freshness_ok=True,
        )
        await hb_repo.upsert_heartbeat(
            worker_id="w-newer",
            started_at=now - timedelta(minutes=10),
            now=now,
            inflight_jobs=2,
            version="0.1.0",
            status=WorkerHeartbeatStatus.HEALTHY,
            av_freshness_ok=True,
        )
        for idx in range(3):
            await job_repo.enqueue_job(
                job_type=WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,
                payload={"asset_id": str(uuid.uuid4())},
                idempotency_key=f"scan:repo-{idx}",
                request_id=f"req-{idx}",
                now=now + timedelta(seconds=idx),
            )
        await uow.commit()

    async with AsyncUnitOfWork(factory) as uow:
        hb_repo = WorkerHeartbeatRepository(uow.repo_session)
        job_repo = WorkerJobRepository(uow.repo_session)

        hbs = await hb_repo.list_heartbeats(limit=1)
        assert [h.worker_id for h in hbs] == ["w-newer"]

        counts = await job_repo.count_by_status()
        assert counts["queued"] == 3
        assert counts["leased"] == 0

        page1, total = await job_repo.list_jobs_for_admin(
            status="queued",
            job_type=WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,
            limit=2,
            offset=0,
        )
        assert total == 3
        assert len(page1) == 2
        assert [j.request_id for j in page1] == ["req-2", "req-1"]

        page2, total2 = await job_repo.list_jobs_for_admin(
            status="queued",
            job_type=WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,
            limit=2,
            offset=2,
        )
        assert total2 == 3
        assert [j.request_id for j in page2] == ["req-0"]


@pytest.mark.asyncio
async def test_admin_worker_endpoints_enforce_auth_and_rbac(
    api_client: AsyncClient,
) -> None:
    """Reject unauthenticated, revoked, and non-admin callers on worker-health/worker-jobs."""
    await _init_sqlite_admin_worker_schema()
    _, farmer_headers = await _seed_user_with_role("farmer", "+919800000101")
    _, verifier_headers = await _seed_user_with_role("verifier", "+919800000102")
    admin_id, admin_headers = await _seed_user_with_role("admin", "+919800000103")

    for endpoint in ("/api/v1/admin/worker-health", "/api/v1/admin/worker-jobs"):
        assert (await api_client.get(endpoint)).status_code == 401
        assert (await api_client.get(endpoint, headers=farmer_headers)).status_code == 403
        assert (await api_client.get(endpoint, headers=verifier_headers)).status_code == 403
        assert (await api_client.get(endpoint, headers=admin_headers)).status_code == 200

    # Revoke admin token via token_version increment -> 401 fail-closed
    factory = get_session_factory()
    async with AsyncUnitOfWork(factory) as uow:
        admin_user = await uow.repo_session.get(User, admin_id)
        assert admin_user is not None
        admin_user.token_version += 1
        await uow.commit()

    assert (
        await api_client.get("/api/v1/admin/worker-health", headers=admin_headers)
    ).status_code == 401
    assert (
        await api_client.get("/api/v1/admin/worker-jobs", headers=admin_headers)
    ).status_code == 401


@pytest.mark.asyncio
async def test_worker_health_distinguishes_missing_stale_degraded_and_healthy(
    api_client: AsyncClient,
) -> None:
    """Verify missing, stale, un-fresh AV, DLQ backlog, and healthy worker-health states."""
    await _init_sqlite_admin_worker_schema()
    _, admin_headers = await _seed_user_with_role("admin", "+919800000104")
    factory = get_session_factory()

    # 1. Missing heartbeats -> unavailable (fail-closed)
    r_empty = await api_client.get("/api/v1/admin/worker-health", headers=admin_headers)
    assert r_empty.status_code == 200
    assert r_empty.headers["cache-control"] == "no-store, private"
    b_empty = r_empty.json()
    assert b_empty["overall_status"] == "unavailable"
    assert b_empty["workers"] == []
    assert b_empty["queue_counts"]["total"] == 0

    now = datetime.now(UTC)
    # 2. Stale heartbeat marked status='healthy' -> still reported stale & unavailable
    async with AsyncUnitOfWork(factory) as uow:
        hb_repo = WorkerHeartbeatRepository(uow.repo_session)
        await hb_repo.upsert_heartbeat(
            worker_id="worker-stale-1",
            started_at=now - timedelta(hours=2),
            now=now - timedelta(minutes=10),
            inflight_jobs=1,
            version="0.1.0",
            status=WorkerHeartbeatStatus.HEALTHY,
            av_engine_version="ClamAV 1.4.1",
            av_signature_date=now - timedelta(hours=2),
            av_freshness_ok=True,
        )
        await uow.commit()

    r_stale = await api_client.get("/api/v1/admin/worker-health", headers=admin_headers)
    assert r_stale.status_code == 200
    b_stale = r_stale.json()
    assert b_stale["overall_status"] == "unavailable"
    assert b_stale["workers"][0]["is_stale"] is True
    assert b_stale["workers"][0]["effective_status"] == "stale"

    # 3. Fresh worker with av_freshness_ok=False -> degraded (and stale crashed worker cleared)
    async with AsyncUnitOfWork(factory) as uow:
        hb_repo = WorkerHeartbeatRepository(uow.repo_session)
        await hb_repo.upsert_heartbeat(
            worker_id="worker-stale-1",
            started_at=now - timedelta(hours=2),
            now=now - timedelta(minutes=10),
            inflight_jobs=0,
            version="0.1.0",
            status=WorkerHeartbeatStatus.STOPPED,
            av_freshness_ok=False,
        )
        await hb_repo.upsert_heartbeat(
            worker_id="worker-active-1",
            started_at=now - timedelta(minutes=5),
            now=now,
            inflight_jobs=1,
            version="0.1.0",
            status=WorkerHeartbeatStatus.HEALTHY,
            av_engine_version="disabled",
            av_signature_date=None,
            av_freshness_ok=False,
        )
        await uow.commit()

    r_av_bad = await api_client.get("/api/v1/admin/worker-health", headers=admin_headers)
    assert r_av_bad.status_code == 200
    assert r_av_bad.json()["overall_status"] == "degraded"

    # 4. Fresh healthy worker with av_freshness_ok=True + 0 DLQ -> healthy (historical stopped ok)
    async with AsyncUnitOfWork(factory) as uow:
        hb_repo = WorkerHeartbeatRepository(uow.repo_session)
        await hb_repo.upsert_heartbeat(
            worker_id="worker-active-1",
            started_at=now - timedelta(minutes=5),
            now=now,
            inflight_jobs=0,
            version="0.1.0",
            status=WorkerHeartbeatStatus.HEALTHY,
            av_engine_version="ClamAV 1.4.1",
            av_signature_date=now - timedelta(hours=1),
            av_freshness_ok=True,
        )
        await uow.commit()

    r_healthy = await api_client.get("/api/v1/admin/worker-health", headers=admin_headers)
    assert r_healthy.status_code == 200
    b_healthy = r_healthy.json()
    assert b_healthy["overall_status"] == "healthy"
    assert len(b_healthy["workers"]) == 2
    assert any(
        w["worker_id"] == "worker-active-1" and not w["is_stale"]
        for w in b_healthy["workers"]
    )

    # 5. Presence of dead_letter job degrades overall_status even with fresh healthy worker
    async with AsyncUnitOfWork(factory) as uow:
        uow.repo_session.add(
            WorkerJob(
                id=uuid.uuid4(),
                job_type=WorkerJobType.PURGE_R2_OBJECT.value,
                status=WorkerJobStatus.DEAD_LETTER.value,
                payload_json={"bucket": "private", "object_key": "private/a"},
                attempts=5,
                max_attempts=5,
                available_at=now,
                completed_at=now,
            )
        )
        await uow.commit()

    r_dlq = await api_client.get("/api/v1/admin/worker-health", headers=admin_headers)
    assert r_dlq.status_code == 200
    assert r_dlq.json()["overall_status"] == "degraded"
    assert r_dlq.json()["queue_counts"]["dead_letter"] == 1


@pytest.mark.asyncio
async def test_worker_jobs_excludes_sensitive_fields_and_validates_filters(
    api_client: AsyncClient,
) -> None:
    """Verify strict field exclusion, scrubbing, pagination bounds, and invalid filter 422s."""
    await _init_sqlite_admin_worker_schema()
    _, admin_headers = await _seed_user_with_role("admin", "+919800000105")
    factory = get_session_factory()
    now = datetime.now(UTC)
    asset_id = uuid.uuid4()
    lease_secret_uuid = uuid.uuid4()
    purge_id = uuid.uuid4()
    scan_id = uuid.uuid4()

    async with AsyncUnitOfWork(factory) as uow:
        uow.repo_session.add(
            WorkerJob(
                id=purge_id,
                job_type=WorkerJobType.PURGE_R2_OBJECT.value,
                status=WorkerJobStatus.DEAD_LETTER.value,
                idempotency_key=(
                    "purge:kishaan-private-secret:private/land_ownership_document/secret-doc.pdf"
                ),
                payload_json={
                    "bucket": "kishaan-private-secret",
                    "object_key": "private/land_ownership_document/2026/12/secret-doc.pdf",
                    "asset_id": str(asset_id),
                    "reason": "dpdp_consent_withdrawn",
                    "expected_etag": "etag-internal-value",
                    "original_filename": "aadhaar_owner_scan.pdf",
                    "presigned_url": "https://r2.example.com/private/doc?X-Amz-Signature=topsecret",
                    "custom_secret": "sk_live_999",
                },
                priority=100,
                attempts=5,
                max_attempts=5,
                available_at=now,
                lease_token=lease_secret_uuid,
                worker_id="worker-host-1",
                last_error_code="STORAGE_DELETE_FAILED",
                last_error_detail=(
                    "PUT https://bucket.r2.dev/private/secret?X-Amz-Signature=leak "
                    "for +919876543210 (farmer@example.com) on private/crop_farm_photo/a.jpg"
                ),
                request_id="req-dlq-001",
                created_at=now - timedelta(minutes=2),
                updated_at=now,
                completed_at=now,
            )
        )
        uow.repo_session.add(
            WorkerJob(
                id=scan_id,
                job_type=WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,
                status=WorkerJobStatus.QUEUED.value,
                idempotency_key="scan:asset-2:etag-1",
                payload_json={"asset_id": "not-a-valid-uuid", "expected_etag": "etag-1"},
                attempts=0,
                max_attempts=5,
                available_at=now - timedelta(minutes=1),
                request_id="req-scan-002",
                created_at=now - timedelta(minutes=3),
                updated_at=now - timedelta(minutes=1),
            )
        )
        await uow.commit()

    resp = await api_client.get(
        "/api/v1/admin/worker-jobs?status=dead_letter&limit=10&offset=0",
        headers=admin_headers,
    )
    assert resp.status_code == 200
    assert resp.headers["cache-control"] == "no-store, private"
    raw_text = resp.text
    for forbidden in (
        "payload_json",
        "kishaan-private-secret",
        "object_key",
        "secret-doc.pdf",
        "expected_etag",
        "etag-internal-value",
        "idempotency_key",
        "lease_token",
        str(lease_secret_uuid),
        "original_filename",
        "aadhaar_owner_scan.pdf",
        "topsecret",
        "X-Amz-Signature",
        "custom_secret",
        "sk_live_999",
        "9876543210",
        "farmer@example.com",
        "https://",
        "private/crop_farm_photo/a.jpg",
    ):
        assert forbidden not in raw_text, f"Sensitive marker leaked: {forbidden}"

    data = resp.json()
    assert data["total"] == 1
    assert data["limit"] == 10
    assert data["offset"] == 0
    item = data["items"][0]
    assert item["id"] == str(purge_id)
    assert item["target_asset_id"] == str(asset_id)
    assert item["purge_reason"] == "dpdp_consent_withdrawn"
    assert item["retryable"] is True
    assert "[REDACTED_URL]" in item["last_error_detail"]
    assert "[REDACTED_STORAGE_KEY]" in item["last_error_detail"]

    # Pagination & filter on all jobs verifies non-retryable and malformed asset_id ignored safely
    all_resp = await api_client.get(
        "/api/v1/admin/worker-jobs?limit=1&offset=1",
        headers=admin_headers,
    )
    assert all_resp.status_code == 200
    all_data = all_resp.json()
    assert all_data["total"] == 2
    assert len(all_data["items"]) == 1
    assert all_data["items"][0]["id"] == str(scan_id)
    assert all_data["items"][0]["target_asset_id"] is None
    assert all_data["items"][0]["purge_reason"] is None
    assert all_data["items"][0]["retryable"] is False

    # Request ID filter works cleanly
    req_resp = await api_client.get(
        "/api/v1/admin/worker-jobs?request_id=req-scan-002",
        headers=admin_headers,
    )
    assert req_resp.status_code == 200
    assert req_resp.json()["total"] == 1

    # Invalid filters & out-of-range pagination strictly rejected (422)
    for invalid_query in (
        "status=bogus",
        "job_type=drop_table",
        "request_id=bad%20space",
        "limit=0",
        "limit=101",
        "offset=-1",
    ):
        bad = await api_client.get(
            f"/api/v1/admin/worker-jobs?{invalid_query}",
            headers=admin_headers,
        )
        assert bad.status_code == 422, f"Expected 422 for {invalid_query}, got {bad.status_code}"
        assert "SELECT" not in bad.text and "sqlite" not in bad.text.lower()


@pytest.mark.asyncio
async def test_admin_worker_endpoints_sanitize_unexpected_db_errors(
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unexpected database failures never leak SQL or DSN secrets."""
    await _init_sqlite_admin_worker_schema()
    _, admin_headers = await _seed_user_with_role("admin", "+919800000106")

    from sqlalchemy.exc import OperationalError

    async def _sqla_boom(*_args: object, **_kwargs: object) -> object:
        raise OperationalError(
            "SELECT * FROM worker_jobs WHERE secret_col='x'",
            {},
            Exception("postgresql+asyncpg://admin:SecretDSNPass123@db.internal:5432/kishaan"),
        )

    monkeypatch.setattr(WorkerHeartbeatRepository, "list_heartbeats", _sqla_boom)
    monkeypatch.setattr(WorkerJobRepository, "list_jobs_for_admin", _sqla_boom)

    res_health = await api_client.get("/api/v1/admin/worker-health", headers=admin_headers)
    assert res_health.status_code == 503
    body_health = json.loads(res_health.text)
    assert body_health["status"] == 503
    assert "SecretDSNPass123" not in res_health.text
    assert "SELECT" not in res_health.text

    res_jobs = await api_client.get("/api/v1/admin/worker-jobs", headers=admin_headers)
    assert res_jobs.status_code == 503
    body_jobs = json.loads(res_jobs.text)
    assert body_jobs["status"] == 503
    assert "SecretDSNPass123" not in res_jobs.text
    assert "SELECT" not in res_jobs.text
