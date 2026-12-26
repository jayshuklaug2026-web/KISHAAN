"""Durable PostgreSQL worker orchestration with AsyncUnitOfWork, fencing, and drainage."""

from __future__ import annotations

import asyncio
import contextlib
import random
import socket
import uuid
from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, datetime
from typing import Any, Literal

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.logging import get_logger
from app.core.uow import AsyncUnitOfWork
from app.modules.storage.domain.malware_scanner import MalwareScanner, ScannerHealthStatus
from app.modules.worker.domain.schemas import (
    ClaimedWorkerJob,
    JobHandler,
    PermanentJobFailureError,
    WorkerHeartbeatStatus,
    WorkerJobStatus,
    WorkerJobType,
    compute_retry_delay_seconds,
    sanitize_error_detail,
)
from app.modules.worker.infrastructure.models import WorkerJob
from app.modules.worker.infrastructure.repository import (
    WorkerHeartbeatRepository,
    WorkerJobRepository,
)

logger = get_logger(__name__)

_CallableHandler = Callable[[ClaimedWorkerJob], Awaitable[None]]


async def enqueue_worker_job(
    uow: AsyncUnitOfWork,
    *,
    job_type: str,
    payload: dict[str, Any] | None = None,
    idempotency_key: str | None = None,
    priority: int = 100,
    max_attempts: int = 5,
    available_at: datetime | None = None,
    request_id: str | None = None,
    now: datetime | None = None,
    on_conflict: Literal["raise", "return_existing"] = "raise",
) -> WorkerJob:
    """Enqueue a worker job inside an active caller-owned AsyncUnitOfWork.

    Does not commit; the caller's ``await uow.commit()`` makes domain + job writes atomic.
    """
    repo = WorkerJobRepository(uow.repo_session)
    return await repo.enqueue_job(
        job_type=job_type,
        payload=payload,
        idempotency_key=idempotency_key,
        priority=priority,
        max_attempts=max_attempts,
        available_at=available_at,
        request_id=request_id,
        now=now if now is not None else datetime.now(UTC),
        on_conflict=on_conflict,
    )


class _FunctionJobHandler:
    """Adapter wrapping async callables as JobHandler implementations."""

    def __init__(self, fn: _CallableHandler) -> None:
        self._fn = fn

    async def handle(self, job: ClaimedWorkerJob) -> None:
        await self._fn(job)


class WorkerService:
    """Async PostgreSQL-backed background worker coordinator (`kishaan-worker`)."""

    def __init__(
        self,
        *,
        settings: Settings,
        session_factory: async_sessionmaker[AsyncSession],
        worker_id: str | None = None,
        rng: random.Random | None = None,
        scanner: MalwareScanner | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._settings = settings
        self._session_factory = session_factory
        self._worker_id = worker_id or f"{socket.gethostname()}-{uuid.uuid4().hex[:8]}"
        self._clock = clock if clock is not None else (lambda: datetime.now(UTC))
        self._started_at = self._clock()
        self._rng = rng
        self._scanner = scanner
        self._handlers: dict[str, JobHandler] = {}
        self._semaphore = asyncio.Semaphore(settings.worker_concurrency)
        self._inflight: set[asyncio.Task[None]] = set()
        self._reconcile_lock = asyncio.Lock()
        self._last_heartbeat_at: datetime | None = None
        self._last_reconcile_at: datetime | None = None
        self._last_reconcile_scheduled_at: datetime | None = None

    @property
    def worker_id(self) -> str:
        return self._worker_id

    @property
    def inflight_count(self) -> int:
        return len(self._inflight)

    def register_handler(
        self, job_type: str, handler: JobHandler | _CallableHandler
    ) -> None:
        """Register a handler instance or async callable for a given job_type."""
        if isinstance(handler, JobHandler):
            self._handlers[job_type] = handler
        else:
            self._handlers[job_type] = _FunctionJobHandler(handler)

    def registered_job_types(self) -> tuple[str, ...]:
        return tuple(self._handlers.keys())

    async def check_scanner_health(
        self, *, now: datetime | None = None
    ) -> ScannerHealthStatus | None:
        """Query configured MalwareScanner health & signature freshness if attached."""
        if self._scanner is None:
            return None
        ts = now if now is not None else datetime.now(UTC)
        return await self._scanner.check_health(
            now=ts,
            max_signature_age_hours=self._settings.av_max_signature_age_hours,
        )

    async def record_heartbeat(
        self,
        *,
        status: WorkerHeartbeatStatus,
        now: datetime | None = None,
        av_engine_version: str | None = None,
        av_signature_date: datetime | None = None,
        av_freshness_ok: bool | None = None,
    ) -> None:
        """Upsert current worker liveness and AV freshness into PostgreSQL worker_heartbeats."""
        ts = now if now is not None else datetime.now(UTC)
        effective_status = status
        eff_engine = av_engine_version
        eff_sig_date = av_signature_date
        eff_fresh = av_freshness_ok if av_freshness_ok is not None else False

        if self._scanner is not None and av_engine_version is None and av_freshness_ok is None:
            health = await self.check_scanner_health(now=ts)
            if health is not None:
                eff_engine = health.engine_version
                eff_sig_date = health.signature_date
                eff_fresh = health.freshness_ok
                if status == WorkerHeartbeatStatus.HEALTHY and (
                    not health.reachable or not health.freshness_ok
                ):
                    effective_status = WorkerHeartbeatStatus.DEGRADED

        async with AsyncUnitOfWork(self._session_factory) as uow:
            repo = WorkerHeartbeatRepository(uow.repo_session)
            await repo.upsert_heartbeat(
                worker_id=self._worker_id,
                started_at=self._started_at,
                now=ts,
                inflight_jobs=len(self._inflight),
                version=self._settings.app_version,
                status=effective_status,
                last_reconcile_at=self._last_reconcile_at,
                av_engine_version=eff_engine,
                av_signature_date=eff_sig_date,
                av_freshness_ok=eff_fresh,
            )
            await uow.commit()
        self._last_heartbeat_at = ts

    async def recover_expired_leases(self, *, now: datetime | None = None) -> tuple[int, int]:
        """Reclaim expired leased jobs inside an explicit AsyncUnitOfWork."""
        ts = now if now is not None else datetime.now(UTC)
        async with AsyncUnitOfWork(self._session_factory) as uow:
            repo = WorkerJobRepository(uow.repo_session)
            requeued, dead_lettered = await repo.reclaim_expired_leases(
                now=ts,
                retry_delay_seconds=self._settings.worker_retry_base_seconds,
            )
            await uow.commit()
        if requeued or dead_lettered:
            logger.warning(
                "worker_expired_leases_recovered",
                worker_id=self._worker_id,
                requeued=requeued,
                dead_lettered=dead_lettered,
            )
        return requeued, dead_lettered

    async def claim_batch(
        self,
        *,
        limit: int | None = None,
        now: datetime | None = None,
        job_types: Sequence[str] | None = None,
    ) -> list[ClaimedWorkerJob]:
        """Claim up to ``limit`` due jobs atomically and commit the leases."""
        slots = limit if limit is not None else max(
            0, self._settings.worker_concurrency - len(self._inflight)
        )
        if slots <= 0:
            return []
        ts = now if now is not None else datetime.now(UTC)
        async with AsyncUnitOfWork(self._session_factory) as uow:
            repo = WorkerJobRepository(uow.repo_session)
            claimed = await repo.claim_next_jobs(
                worker_id=self._worker_id,
                limit=slots,
                lease_seconds=self._settings.worker_lease_seconds,
                now=ts,
                job_types=job_types,
            )
            await uow.commit()
        return claimed

    async def execute_claimed_job(self, job: ClaimedWorkerJob) -> str:
        """Execute a claimed job under bounded semaphore/timeout and commit fenced result."""
        handler = self._handlers.get(job.job_type)
        if handler is None:
            async with AsyncUnitOfWork(self._session_factory) as uow:
                repo = WorkerJobRepository(uow.repo_session)
                outcome = await repo.fail_or_retry_job_fenced(
                    job_id=job.id,
                    lease_token=job.lease_token,
                    now=datetime.now(UTC),
                    error_code="UNREGISTERED_JOB_TYPE",
                    error_detail="No worker handler registered for requested job type.",
                    retry_delay_seconds=0.0,
                    force_dead_letter=True,
                )
                await uow.commit()
            logger.error(
                "worker_job_unregistered_type",
                worker_id=self._worker_id,
                job_id=str(job.id),
                job_type=job.job_type,
                request_id=job.request_id,
                outcome=outcome,
            )
            return outcome or "fenced_out"

        async with self._semaphore:
            try:
                await asyncio.wait_for(
                    handler.handle(job),
                    timeout=self._settings.worker_job_timeout_seconds,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                err_code, err_detail = sanitize_error_detail(exc)
                delay = compute_retry_delay_seconds(
                    job.attempts,
                    base_seconds=self._settings.worker_retry_base_seconds,
                    max_seconds=self._settings.worker_retry_max_seconds,
                    rng=self._rng,
                )
                is_permanent = isinstance(exc, PermanentJobFailureError)
                async with AsyncUnitOfWork(self._session_factory) as uow:
                    repo = WorkerJobRepository(uow.repo_session)
                    outcome = await repo.fail_or_retry_job_fenced(
                        job_id=job.id,
                        lease_token=job.lease_token,
                        now=datetime.now(UTC),
                        error_code=err_code,
                        error_detail=err_detail,
                        retry_delay_seconds=delay,
                        permanent_fail=is_permanent,
                    )
                    await uow.commit()
                logger.warning(
                    "worker_job_failed",
                    worker_id=self._worker_id,
                    job_id=str(job.id),
                    job_type=job.job_type,
                    attempt=job.attempts,
                    max_attempts=job.max_attempts,
                    request_id=job.request_id,
                    error_code=err_code,
                    outcome=outcome or "fenced_out",
                )
                return outcome or "fenced_out"

        completed_at = self._clock()
        async with AsyncUnitOfWork(self._session_factory) as uow:
            repo = WorkerJobRepository(uow.repo_session)
            won_fence = await repo.complete_job_fenced(
                job_id=job.id,
                lease_token=job.lease_token,
                completed_at=completed_at,
            )
            await uow.commit()

        if not won_fence:
            logger.warning(
                "worker_job_completion_fenced",
                worker_id=self._worker_id,
                job_id=str(job.id),
                job_type=job.job_type,
                request_id=job.request_id,
            )
            return "fenced_out"

        if job.job_type == WorkerJobType.RECONCILE_STORAGE.value:
            self._last_reconcile_at = completed_at

        logger.info(
            "worker_job_succeeded",
            worker_id=self._worker_id,
            job_id=str(job.id),
            job_type=job.job_type,
            attempt=job.attempts,
            request_id=job.request_id,
        )
        return WorkerJobStatus.SUCCEEDED.value

    async def process_once(
        self,
        *,
        recover_leases: bool = True,
        job_types: Sequence[str] | None = None,
    ) -> int:
        """Recover stale leases, claim one batch, and await completion of claimed jobs."""
        if recover_leases:
            await self.recover_expired_leases()
        claimed = await self.claim_batch(job_types=job_types)
        if not claimed:
            return 0
        await asyncio.gather(*(self.execute_claimed_job(job) for job in claimed))
        return len(claimed)

    async def _run_tracked_job(self, job: ClaimedWorkerJob) -> None:
        try:
            await self.execute_claimed_job(job)
        except asyncio.CancelledError:
            logger.warning(
                "worker_job_task_cancelled",
                worker_id=self._worker_id,
                job_id=str(job.id),
                job_type=job.job_type,
                request_id=job.request_id,
            )
            raise
        except Exception:  # pragma: no cover - execute_claimed_job maps handler errors safely
            logger.exception(
                "worker_job_unexpected_wrapper_error",
                worker_id=self._worker_id,
                job_id=str(job.id),
            )

    async def _maybe_heartbeat(self, now: datetime) -> None:
        interval = self._settings.worker_heartbeat_interval_seconds
        if (
            self._last_heartbeat_at is None
            or (now - self._last_heartbeat_at).total_seconds() >= interval
        ):
            await self.record_heartbeat(status=WorkerHeartbeatStatus.HEALTHY, now=now)

    async def _maybe_schedule_reconcile(
        self,
        now: datetime,
        *,
        job_types: Sequence[str] | None = None,
    ) -> bool:
        """Schedule periodic durable RECONCILE_STORAGE jobs without overlap or tight looping."""
        reconcile_type = WorkerJobType.RECONCILE_STORAGE.value
        if reconcile_type not in self._handlers:
            return False
        if job_types is not None and reconcile_type not in job_types:
            return False

        interval = float(self._settings.worker_reconcile_interval_seconds)
        async with self._reconcile_lock:
            anchor = self._last_reconcile_scheduled_at or self._last_reconcile_at
            if anchor is not None and (now - anchor).total_seconds() < interval:
                return False

            try:
                async with AsyncUnitOfWork(self._session_factory) as uow:
                    repo = WorkerJobRepository(uow.repo_session)
                    if await repo.has_active_job_of_type(job_type=reconcile_type):
                        return False
                    slot = int(now.timestamp() // max(1.0, interval))
                    await repo.enqueue_job(
                        job_type=reconcile_type,
                        payload={"batch_limit": 100},
                        idempotency_key=f"reconcile_storage:slot:{slot}",
                        priority=200,
                        max_attempts=3,
                        now=now,
                        on_conflict="return_existing",
                    )
                    await uow.commit()
                self._last_reconcile_scheduled_at = now
                logger.info(
                    "worker_reconcile_scheduled",
                    worker_id=self._worker_id,
                    interval_seconds=interval,
                )
                return True
            except SQLAlchemyError as exc:
                logger.warning(
                    "worker_reconcile_schedule_skipped_db_error",
                    worker_id=self._worker_id,
                    error_type=type(exc).__name__,
                )
                return False

    async def run_loop(
        self,
        stop_event: asyncio.Event,
        *,
        job_types: Sequence[str] | None = None,
    ) -> None:
        """Run polling/heartbeat loop until stop_event is set, draining inflight tasks safely."""
        await self.record_heartbeat(status=WorkerHeartbeatStatus.HEALTHY, now=self._clock())
        cancelled = False
        try:
            while not stop_event.is_set():
                now = self._clock()
                await self.recover_expired_leases(now=now)
                await self._maybe_schedule_reconcile(now, job_types=job_types)
                claimed = await self.claim_batch(now=now, job_types=job_types)
                for job in claimed:
                    task = asyncio.create_task(self._run_tracked_job(job))
                    self._inflight.add(task)
                    task.add_done_callback(self._inflight.discard)

                await self._maybe_heartbeat(self._clock())

                # If capacity still exists and we didn't claim a full batch, sleep until
                # next poll interval, task completion, or shutdown signal.
                if not stop_event.is_set():
                    stop_task = asyncio.create_task(stop_event.wait())
                    wait_set: set[asyncio.Task[Any]] = {stop_task, *self._inflight}
                    try:
                        await asyncio.wait(
                            wait_set,
                            timeout=self._settings.worker_poll_interval_seconds,
                            return_when=asyncio.FIRST_COMPLETED,
                        )
                    finally:
                        if not stop_task.done():
                            stop_task.cancel()
                            with contextlib.suppress(asyncio.CancelledError):
                                await stop_task
        except asyncio.CancelledError:
            cancelled = True
            raise
        finally:
            await self.drain_and_stop(cancel_immediately=cancelled)

    async def drain_and_stop(self, *, cancel_immediately: bool = False) -> None:
        """Drain active tasks up to shutdown timeout, then mark worker heartbeat stopped."""
        if self._inflight:
            if cancel_immediately:
                pending = set(self._inflight)
                for stray in pending:
                    stray.cancel()
                if pending:
                    with contextlib.suppress(Exception):
                        await asyncio.gather(*pending, return_exceptions=True)
            else:
                with contextlib.suppress(Exception):
                    await self.record_heartbeat(
                        status=WorkerHeartbeatStatus.DRAINING, now=self._clock()
                    )
                pending = set(self._inflight)
                if pending:
                    _done, still_pending = await asyncio.wait(
                        pending,
                        timeout=self._settings.worker_shutdown_drain_seconds,
                    )
                    for stray in still_pending:
                        stray.cancel()
                    if still_pending:
                        await asyncio.gather(*still_pending, return_exceptions=True)

        with contextlib.suppress(Exception):
            await self.record_heartbeat(status=WorkerHeartbeatStatus.STOPPED, now=self._clock())
