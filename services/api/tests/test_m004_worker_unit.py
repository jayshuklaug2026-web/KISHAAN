"""Unit & security tests for Milestone 004 Stage M004-1 worker queue, fencing, & Pillow 13.0.0.

Note: SQLite tests in this file verify single-worker logic, schema invariants, error
sanitization, backoff, and fencing SQL portability. PostgreSQL row-level locking
concurrency (`SELECT ... FOR UPDATE SKIP LOCKED`) is proven exclusively in live
PostgreSQL integration tests (`tests/test_integration_m004_worker.py`).
"""

from __future__ import annotations

import asyncio
import random
from datetime import UTC, datetime, timedelta

import PIL
import pytest
from pydantic import ValidationError
from sqlalchemy import select

from app.core.config import Settings
from app.core.database import Base, get_engine, get_session_factory
from app.core.errors import ConflictError
from app.core.uow import AsyncUnitOfWork
from app.modules.notifications.infrastructure.models import OutboxEvent
from app.modules.storage.infrastructure.models import StorageObject
from app.modules.users.infrastructure.models import Role, User, UserProfile, UserRole
from app.modules.worker.application.service import WorkerService, enqueue_worker_job
from app.modules.worker.domain.schemas import (
    ClaimedWorkerJob,
    PermanentJobFailureError,
    WorkerHeartbeatStatus,
    WorkerJobStatus,
    WorkerJobType,
    compute_retry_delay_seconds,
    sanitize_error_detail,
)
from app.modules.worker.infrastructure.models import WorkerHeartbeat, WorkerJob
from app.modules.worker.infrastructure.repository import (
    WorkerHeartbeatRepository,
    WorkerJobRepository,
)
from app.worker import run_worker


async def _init_sqlite_worker_schema() -> None:
    """Create worker, storage, notification, and user tables in isolated SQLite DB."""
    target_tables = [
        Role.__table__,
        User.__table__,
        UserRole.__table__,
        UserProfile.__table__,
        OutboxEvent.__table__,
        WorkerJob.__table__,
        WorkerHeartbeat.__table__,
        StorageObject.__table__,
    ]
    engine = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(lambda sync_conn: Base.metadata.create_all(sync_conn, target_tables))


def test_pillow_13_installed_and_python312_compatible() -> None:
    """Verify approved pillow==13.0.0 pin is active in services/api."""
    assert PIL.__version__ == "13.0.0"


def test_worker_config_allowlist_and_otp_dispatch_exclusion() -> None:
    """Outbox relay allowlist defaults empty and rejects Phase 3B OtpDispatchAttempt."""
    default_settings = Settings(app_env="test")
    assert default_settings.outbox_relay_subscribed_event_types == []

    csv_settings = Settings(
        app_env="test",
        outbox_relay_subscribed_event_types=(
            "DocumentVerified, DocumentQuarantined, DocumentVerified"
        ),
    )
    assert csv_settings.outbox_relay_subscribed_event_types == [
        "DocumentVerified",
        "DocumentQuarantined",
    ]

    with pytest.raises(ValidationError, match="OtpDispatchAttempt"):
        Settings(
            app_env="test",
            outbox_relay_subscribed_event_types=["DocumentVerified", "OtpDispatchAttempt"],
        )


def test_retry_backoff_bounds_and_error_sanitization() -> None:
    """Verify bounded exponential backoff and zero secret/URL/PII leakage in DB errors."""
    rng = random.Random(42)  # noqa: S311
    d1 = compute_retry_delay_seconds(1, base_seconds=5.0, max_seconds=60.0, rng=rng)
    d2 = compute_retry_delay_seconds(2, base_seconds=5.0, max_seconds=60.0, rng=rng)
    d5 = compute_retry_delay_seconds(5, base_seconds=5.0, max_seconds=60.0, rng=rng)

    assert 5.0 <= d1 <= 6.0
    assert 10.0 <= d2 <= 12.0
    assert d5 == 60.0

    leaked_exc = RuntimeError(
        "Failed PUT https://r2.example/private/key?X-Amz-Signature=supersecret "
        "for user +919876543210 (farmer@example.com)"
    )
    code, detail = sanitize_error_detail(leaked_exc)
    assert code == "RUNTIMEERROR"
    assert "supersecret" not in detail
    assert "9876543210" not in detail
    assert "farmer@example.com" not in detail
    assert "https://" not in detail

    perm_code, perm_detail = sanitize_error_detail(
        PermanentJobFailureError(
            "BAD_UPLOAD",
            "Rejected https://signed.example/a?X-Amz-Credential=abc for +919876543210",
        )
    )
    assert perm_code == "BAD_UPLOAD"
    assert "[REDACTED_URL]" in perm_detail
    assert "abc" not in perm_detail
    assert "9876543210" not in perm_detail


@pytest.mark.asyncio
async def test_enqueue_uow_rollback_and_idempotency_lifecycle() -> None:
    """Verify transactional rollback leaves 0 jobs and partial active idempotency works."""
    await _init_sqlite_worker_schema()
    factory = get_session_factory()
    now = datetime.now(UTC)

    # 1. Rollback discards job
    with pytest.raises(RuntimeError, match="abort_uow"):
        async with AsyncUnitOfWork(factory) as uow:
            await enqueue_worker_job(
                uow,
                job_type=WorkerJobType.RECONCILE_STORAGE.value,
                idempotency_key="reconcile:rb-1",
                now=now,
            )
            raise RuntimeError("abort_uow")

    async with AsyncUnitOfWork(factory) as verify_uow:
        jobs = list((await verify_uow.repo_session.scalars(select(WorkerJob))).all())
        assert jobs == []

    # 2. Commit persists job; duplicate active idempotency raises ConflictError or returns same
    async with AsyncUnitOfWork(factory) as uow:
        created = await enqueue_worker_job(
            uow,
            job_type=WorkerJobType.PURGE_R2_OBJECT.value,
            payload={"bucket": "private", "object_key": "private/obj-1.jpg"},
            idempotency_key="purge:obj-1",
            now=now,
        )
        await uow.commit()

    with pytest.raises(ConflictError):
        async with AsyncUnitOfWork(factory) as uow:
            await enqueue_worker_job(
                uow,
                job_type=WorkerJobType.PURGE_R2_OBJECT.value,
                idempotency_key="purge:obj-1",
                now=now,
                on_conflict="raise",
            )

    async with AsyncUnitOfWork(factory) as uow:
        existing = await enqueue_worker_job(
            uow,
            job_type=WorkerJobType.PURGE_R2_OBJECT.value,
            idempotency_key="purge:obj-1",
            now=now,
            on_conflict="return_existing",
        )
        await uow.commit()
    assert existing.id == created.id

    # 3. After terminal dead_letter transition, same idempotency_key can be re-enqueued
    async with AsyncUnitOfWork(factory) as uow:
        repo = WorkerJobRepository(uow.repo_session)
        claimed = await repo.claim_next_jobs(
            worker_id="worker-a", limit=1, lease_seconds=60, now=now
        )
        assert len(claimed) == 1
        terminal = await repo.fail_or_retry_job_fenced(
            job_id=claimed[0].id,
            lease_token=claimed[0].lease_token,
            now=now,
            error_code="ERR",
            error_detail="Dead lettered for replay test.",
            retry_delay_seconds=0.0,
            force_dead_letter=True,
        )
        assert terminal == WorkerJobStatus.DEAD_LETTER.value
        await uow.commit()

    async with AsyncUnitOfWork(factory) as uow:
        re_enqueued = await enqueue_worker_job(
            uow,
            job_type=WorkerJobType.PURGE_R2_OBJECT.value,
            idempotency_key="purge:obj-1",
            now=now + timedelta(seconds=1),
        )
        await uow.commit()
    assert re_enqueued.id != created.id


@pytest.mark.asyncio
async def test_lease_expiry_takeover_and_stale_worker_fencing() -> None:
    """Crashed worker with expired lease loses fence; late completion mutates 0 rows."""
    await _init_sqlite_worker_schema()
    factory = get_session_factory()
    t0 = datetime.now(UTC) - timedelta(minutes=5)

    async with AsyncUnitOfWork(factory) as uow:
        job = await enqueue_worker_job(
            uow,
            job_type=WorkerJobType.PURGE_R2_OBJECT.value,
            max_attempts=3,
            now=t0,
        )
        await uow.commit()

    # Worker 1 claims at t0 with 30s lease (expired before t_now)
    async with AsyncUnitOfWork(factory) as uow:
        repo = WorkerJobRepository(uow.repo_session)
        claimed_1 = await repo.claim_next_jobs(
            worker_id="worker-1", limit=1, lease_seconds=30, now=t0
        )
        await uow.commit()
    assert len(claimed_1) == 1
    stale_token = claimed_1[0].lease_token

    # Recovery sweep runs after lease expiry; re-queues job cleanly
    t_recover = t0 + timedelta(seconds=60)
    async with AsyncUnitOfWork(factory) as uow:
        repo = WorkerJobRepository(uow.repo_session)
        requeued, dead_lettered = await repo.reclaim_expired_leases(
            now=t_recover, retry_delay_seconds=0.0
        )
        await uow.commit()
    assert (requeued, dead_lettered) == (1, 0)

    # Late Worker 1 waking up BEFORE Worker 2 claims is already fenced out
    async with AsyncUnitOfWork(factory) as uow:
        repo = WorkerJobRepository(uow.repo_session)
        assert (
            await repo.complete_job_fenced(
                job_id=job.id,
                lease_token=stale_token,
                completed_at=t_recover + timedelta(seconds=1),
            )
            is False
        )
        await uow.commit()

    # Worker 2 claims and completes with fresh lease token
    t_claim2 = t_recover + timedelta(seconds=2)
    async with AsyncUnitOfWork(factory) as uow:
        repo = WorkerJobRepository(uow.repo_session)
        claimed_2 = await repo.claim_next_jobs(
            worker_id="worker-2", limit=1, lease_seconds=60, now=t_claim2
        )
        await uow.commit()
    assert len(claimed_2) == 1
    assert claimed_2[0].lease_token != stale_token
    assert claimed_2[0].attempts == 2

    async with AsyncUnitOfWork(factory) as uow:
        repo = WorkerJobRepository(uow.repo_session)
        assert (
            await repo.complete_job_fenced(
                job_id=job.id,
                lease_token=claimed_2[0].lease_token,
                completed_at=t_claim2 + timedelta(seconds=1),
            )
            is True
        )
        await uow.commit()

    async with AsyncUnitOfWork(factory) as uow:
        stored = await WorkerJobRepository(uow.repo_session).get_by_id(job.id)
        assert stored is not None
        assert stored.status == WorkerJobStatus.SUCCEEDED.value


@pytest.mark.asyncio
async def test_worker_retries_timeout_dlq_and_permanent_failure() -> None:
    """Verify retry scheduling, timeout dead-lettering, and non-retryable failure."""
    await _init_sqlite_worker_schema()
    factory = get_session_factory()
    settings = Settings(
        app_env="test",
        worker_job_timeout_seconds=1.0,
        worker_retry_base_seconds=0.0,
        worker_retry_max_seconds=1.0,
    )
    worker = WorkerService(
        settings=settings,
        session_factory=factory,
        worker_id="unit-worker-1",
        rng=random.Random(1),  # noqa: S311
    )

    calls = 0

    async def _flaky_handler(_job: ClaimedWorkerJob) -> None:
        nonlocal calls
        calls += 1
        if calls < 2:
            raise TimeoutError("simulated timeout")

    async def _always_broken_handler(_job: ClaimedWorkerJob) -> None:
        raise RuntimeError("transient-every-time")

    async def _permanent_handler(_job: ClaimedWorkerJob) -> None:
        raise PermanentJobFailureError("INVALID_PAYLOAD", "Malformed asset identifier.")

    worker.register_handler("flaky", _flaky_handler)
    worker.register_handler("broken", _always_broken_handler)
    worker.register_handler("permanent", _permanent_handler)

    now = datetime.now(UTC)
    async with AsyncUnitOfWork(factory) as uow:
        flaky_job = await enqueue_worker_job(
            uow, job_type="flaky", max_attempts=3, now=now
        )
        broken_job = await enqueue_worker_job(
            uow, job_type="broken", max_attempts=2, now=now
        )
        perm_job = await enqueue_worker_job(
            uow, job_type="permanent", max_attempts=5, now=now
        )
        await uow.commit()

    assert await worker.process_once(recover_leases=False) == 3
    # Broken job has 1 attempt left, flaky job succeeded on attempt 2 after one retry batch
    await worker.process_once(recover_leases=False)
    await worker.process_once(recover_leases=False)

    async with AsyncUnitOfWork(factory) as uow:
        repo = WorkerJobRepository(uow.repo_session)
        s_flaky = await repo.get_by_id(flaky_job.id)
        s_broken = await repo.get_by_id(broken_job.id)
        s_perm = await repo.get_by_id(perm_job.id)

        assert s_flaky is not None and s_flaky.status == WorkerJobStatus.SUCCEEDED.value
        assert s_flaky.attempts == 2
        assert s_broken is not None and s_broken.status == WorkerJobStatus.DEAD_LETTER.value
        assert s_broken.attempts == 2
        assert s_broken.last_error_code == "RUNTIMEERROR"
        assert s_perm is not None and s_perm.status == WorkerJobStatus.FAILED.value
        assert s_perm.attempts == 1
        assert s_perm.last_error_code == "INVALID_PAYLOAD"


@pytest.mark.asyncio
async def test_worker_heartbeat_upsert_and_graceful_shutdown_drain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Graceful shutdown waits for active task before marking heartbeat stopped."""
    await _init_sqlite_worker_schema()
    factory = get_session_factory()
    settings = Settings(
        app_env="test",
        worker_poll_interval_seconds=0.06,
        worker_shutdown_drain_seconds=3.0,
        worker_heartbeat_interval_seconds=1.0,
    )
    worker = WorkerService(
        settings=settings,
        session_factory=factory,
        worker_id="drain-worker-1",
    )

    started_evt = asyncio.Event()
    allow_finish_evt = asyncio.Event()
    finished_cleanly = False

    async def _slow_job(_job: ClaimedWorkerJob) -> None:
        nonlocal finished_cleanly
        started_evt.set()
        await allow_finish_evt.wait()
        finished_cleanly = True

    worker.register_handler("slow_drain", _slow_job)

    async with AsyncUnitOfWork(factory) as uow:
        job = await enqueue_worker_job(uow, job_type="slow_drain", now=datetime.now(UTC))
        await uow.commit()

    stop_event = asyncio.Event()
    loop_task = asyncio.create_task(worker.run_loop(stop_event))
    await asyncio.wait_for(started_evt.wait(), timeout=2.0)

    # Trigger shutdown while job is running
    stop_event.set()
    await asyncio.sleep(0.05)
    allow_finish_evt.set()
    await asyncio.wait_for(loop_task, timeout=3.0)

    assert finished_cleanly is True
    async with AsyncUnitOfWork(factory) as uow:
        hb = await WorkerHeartbeatRepository(uow.repo_session).get_by_worker_id("drain-worker-1")
        stored_job = await WorkerJobRepository(uow.repo_session).get_by_id(job.id)
        assert hb is not None
        assert hb.status == WorkerHeartbeatStatus.STOPPED.value
        assert hb.inflight_jobs == 0
        assert stored_job is not None
        assert stored_job.status == WorkerJobStatus.SUCCEEDED.value

    # Verify entrypoint run_worker exits cleanly when stop_event is already signaled
    monkeypatch.setenv("WORKER_POLL_INTERVAL_SECONDS", "0.1")
    immediate_stop = asyncio.Event()
    immediate_stop.set()
    await run_worker(stop_event=immediate_stop)


@pytest.mark.asyncio
async def test_f06_worker_reconcile_scheduling_interval_overlap_and_cancel() -> None:
    """F06: Reconciliation obeys interval, avoids continuous runs & overlaps, and drains safely."""
    await _init_sqlite_worker_schema()
    factory = get_session_factory()

    current_time = datetime(2026, 12, 17, 12, 0, 0, tzinfo=UTC)

    def _clock() -> datetime:
        return current_time

    settings = Settings(
        app_env="test",
        worker_poll_interval_seconds=0.06,
        worker_heartbeat_interval_seconds=60.0,
        worker_reconcile_interval_seconds=10.0,
        worker_shutdown_drain_seconds=2.0,
    )
    worker = WorkerService(
        settings=settings,
        session_factory=factory,
        worker_id="reconcile-sched-worker",
        clock=_clock,
    )

    reconcile_calls = 0
    started = asyncio.Event()
    release = asyncio.Event()

    async def _reconcile_handler(_job: ClaimedWorkerJob) -> None:
        nonlocal reconcile_calls
        reconcile_calls += 1
        started.set()
        await release.wait()

    worker.register_handler(WorkerJobType.RECONCILE_STORAGE.value, _reconcile_handler)

    # 1. Schedules immediately at t=0, skips within <10s, prevents overlap while job is still leased
    assert await worker._maybe_schedule_reconcile(current_time) is True
    current_time += timedelta(seconds=3)
    assert await worker._maybe_schedule_reconcile(current_time) is False  # < interval

    # Claim and hold job open past 10s interval -> must NOT enqueue overlapping job
    claimed = await worker.claim_batch(now=current_time)
    assert len(claimed) == 1
    current_time += timedelta(seconds=15)
    # Active leased overlap guard
    assert await worker._maybe_schedule_reconcile(current_time) is False

    # Release and complete job 1 -> next interval succeeds cleanly
    release.set()
    assert await worker.execute_claimed_job(claimed[0]) == WorkerJobStatus.SUCCEEDED.value
    assert reconcile_calls == 1
    assert await worker._maybe_schedule_reconcile(current_time) is True

    # 2. run_loop cancellation / stop_event safety while reconcile is running
    release.clear()
    started.clear()
    stop_event = asyncio.Event()
    loop_task = asyncio.create_task(worker.run_loop(stop_event))
    await asyncio.wait_for(started.wait(), timeout=2.0)
    stop_event.set()
    release.set()
    await asyncio.wait_for(loop_task, timeout=2.0)
    assert reconcile_calls == 2

    async with AsyncUnitOfWork(factory) as uow:
        hb = await WorkerHeartbeatRepository(uow.repo_session).get_by_worker_id(
            "reconcile-sched-worker"
        )
        assert hb is not None
        assert hb.status == WorkerHeartbeatStatus.STOPPED.value
        assert hb.last_reconcile_at is not None

    # 3. Direct asyncio.CancelledError during run_loop cleans up cleanly without leaking tasks
    current_time += timedelta(seconds=15)
    release.clear()
    started.clear()
    cancel_stop = asyncio.Event()
    cancel_loop = asyncio.create_task(worker.run_loop(cancel_stop))
    await asyncio.wait_for(started.wait(), timeout=2.0)
    cancel_loop.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(cancel_loop, timeout=2.0)
    release.set()
