"""Commit-free SQLAlchemy repositories for PostgreSQL worker_jobs and worker_heartbeats."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any, Literal

from sqlalchemy import func, select, text, update
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.engine import CursorResult

from app.core.errors import ConflictError, DomainValidationError
from app.core.uow import BaseRepository
from app.modules.worker.domain.schemas import (
    ClaimedWorkerJob,
    WorkerHeartbeatStatus,
    WorkerJobStatus,
)
from app.modules.worker.infrastructure.models import WorkerHeartbeat, WorkerJob

_ACTIVE_IDEMP_WHERE = text(
    "idempotency_key IS NOT NULL AND status IN ('queued', 'leased', 'succeeded')"
)


class WorkerJobRepository(BaseRepository):
    """Repository for worker_jobs with SKIP LOCKED claiming, lease fencing, and recovery."""

    async def enqueue_job(
        self,
        *,
        job_type: str,
        payload: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
        priority: int = 100,
        max_attempts: int = 5,
        available_at: datetime | None = None,
        request_id: str | None = None,
        now: datetime,
        on_conflict: Literal["raise", "return_existing"] = "raise",
    ) -> WorkerJob:
        """Persist a new queued job within the caller's active AsyncUnitOfWork."""
        cleaned_key = idempotency_key.strip() if idempotency_key is not None else None
        if cleaned_key == "":
            raise DomainValidationError("idempotency_key must not be blank when provided.")

        scheduled_at = available_at if available_at is not None else now
        job_payload = dict(payload) if payload is not None else {}

        if on_conflict == "return_existing" and cleaned_key is not None:
            new_id = uuid.uuid4()
            values: dict[str, Any] = {
                "id": new_id,
                "job_type": job_type,
                "status": WorkerJobStatus.QUEUED.value,
                "idempotency_key": cleaned_key,
                "payload_json": job_payload,
                "priority": priority,
                "attempts": 0,
                "max_attempts": max_attempts,
                "available_at": scheduled_at,
                "request_id": request_id,
                "created_at": now,
                "updated_at": now,
            }
            if self.session.dialect_name == "postgresql":
                pg_stmt = (
                    postgresql.insert(WorkerJob)
                    .values(**values)
                    .on_conflict_do_nothing(
                        index_elements=["idempotency_key"],
                        index_where=_ACTIVE_IDEMP_WHERE,
                    )
                    .returning(WorkerJob.id)
                )
                inserted_id = (await self.session.execute(pg_stmt)).scalar_one_or_none()
            else:
                sq_stmt = (
                    sqlite.insert(WorkerJob)
                    .values(**values)
                    .on_conflict_do_nothing(
                        index_elements=["idempotency_key"],
                        index_where=_ACTIVE_IDEMP_WHERE,
                    )
                    .returning(WorkerJob.id)
                )
                inserted_id = (await self.session.execute(sq_stmt)).scalar_one_or_none()

            if inserted_id is not None:
                created = await self.get_by_id(inserted_id)
                if created is not None:
                    return created

            existing = await self.get_active_by_idempotency_key(cleaned_key)
            if existing is None:  # pragma: no cover - extreme concurrent race fallback
                raise ConflictError("Active worker job with this idempotency_key already exists.")
            return existing

        job = WorkerJob(
            id=uuid.uuid4(),
            job_type=job_type,
            status=WorkerJobStatus.QUEUED.value,
            idempotency_key=cleaned_key,
            payload_json=job_payload,
            priority=priority,
            attempts=0,
            max_attempts=max_attempts,
            available_at=scheduled_at,
            request_id=request_id,
            created_at=now,
            updated_at=now,
        )
        self.session.add(job)
        await self.session.flush()
        return job

    async def get_by_id(
        self, job_id: uuid.UUID, *, populate_existing: bool = False
    ) -> WorkerJob | None:
        stmt = select(WorkerJob).where(WorkerJob.id == job_id)
        if populate_existing:
            stmt = stmt.execution_options(populate_existing=True)
        return await self.session.scalar(stmt)

    async def get_by_id_for_update(self, job_id: uuid.UUID) -> WorkerJob | None:
        """Lock a single worker_jobs row using SELECT ... FOR UPDATE within caller's UoW."""
        stmt = select(WorkerJob).where(WorkerJob.id == job_id).with_for_update()
        return await self.session.scalar(stmt)

    async def has_active_job_of_type(self, *, job_type: str) -> bool:
        """Return True if a job of ``job_type`` is currently queued or leased."""
        stmt = (
            select(WorkerJob.id)
            .where(
                WorkerJob.job_type == job_type,
                WorkerJob.status.in_(
                    (WorkerJobStatus.QUEUED.value, WorkerJobStatus.LEASED.value)
                ),
            )
            .limit(1)
        )
        return (await self.session.scalar(stmt)) is not None

    async def get_active_by_idempotency_key(
        self, idempotency_key: str
    ) -> WorkerJob | None:
        stmt = select(WorkerJob).where(
            WorkerJob.idempotency_key == idempotency_key,
            WorkerJob.status.in_(
                (
                    WorkerJobStatus.QUEUED.value,
                    WorkerJobStatus.LEASED.value,
                    WorkerJobStatus.SUCCEEDED.value,
                )
            ),
        )
        return await self.session.scalar(stmt)

    async def claim_next_jobs(
        self,
        *,
        worker_id: str,
        limit: int,
        lease_seconds: int,
        now: datetime,
        job_types: Sequence[str] | None = None,
    ) -> list[ClaimedWorkerJob]:
        """Atomically claim due queued jobs via PostgreSQL FOR UPDATE SKIP LOCKED.

        SQLite unit tests bypass row-locking at the SQL engine level; concurrent PG safety
        is strictly verified in live PostgreSQL integration tests.
        """
        if limit <= 0:
            return []

        filters = [
            WorkerJob.status == WorkerJobStatus.QUEUED.value,
            WorkerJob.available_at <= now,
            WorkerJob.attempts < WorkerJob.max_attempts,
        ]
        if job_types is not None:
            if not job_types:
                return []
            filters.append(WorkerJob.job_type.in_(tuple(job_types)))

        stmt = (
            select(WorkerJob)
            .where(*filters)
            .order_by(
                WorkerJob.priority.asc(),
                WorkerJob.available_at.asc(),
                WorkerJob.created_at.asc(),
            )
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        rows = list((await self.session.scalars(stmt)).all())
        if not rows:
            return []

        locked_until = now + timedelta(seconds=lease_seconds)
        claimed: list[ClaimedWorkerJob] = []
        for job in rows:
            token = uuid.uuid4()
            job.status = WorkerJobStatus.LEASED.value
            job.attempts = job.attempts + 1
            job.locked_until = locked_until
            job.lease_token = token
            job.worker_id = worker_id
            job.updated_at = now
            claimed.append(
                ClaimedWorkerJob(
                    id=job.id,
                    job_type=job.job_type,
                    status=job.status,
                    idempotency_key=job.idempotency_key,
                    payload_json=dict(job.payload_json),
                    priority=job.priority,
                    attempts=job.attempts,
                    max_attempts=job.max_attempts,
                    lease_token=token,
                    worker_id=worker_id,
                    request_id=job.request_id,
                    created_at=job.created_at,
                )
            )
        await self.session.flush()
        return claimed

    async def complete_job_fenced(
        self,
        *,
        job_id: uuid.UUID,
        lease_token: uuid.UUID,
        completed_at: datetime,
    ) -> bool:
        """Mark a leased job succeeded only if the fencing lease_token still matches."""
        stmt = (
            update(WorkerJob)
            .where(
                WorkerJob.id == job_id,
                WorkerJob.status == WorkerJobStatus.LEASED.value,
                WorkerJob.lease_token == lease_token,
            )
            .values(
                status=WorkerJobStatus.SUCCEEDED.value,
                locked_until=None,
                lease_token=None,
                completed_at=completed_at,
                last_error_code=None,
                last_error_detail=None,
                updated_at=completed_at,
            )
        )
        res = await self.session.execute(stmt)
        assert isinstance(res, CursorResult)
        return res.rowcount == 1

    async def fail_or_retry_job_fenced(
        self,
        *,
        job_id: uuid.UUID,
        lease_token: uuid.UUID,
        now: datetime,
        error_code: str,
        error_detail: str,
        retry_delay_seconds: float,
        force_dead_letter: bool = False,
        permanent_fail: bool = False,
    ) -> str | None:
        """Transition a fenced leased job to retry (queued), dead_letter, or terminal failed."""
        stmt = (
            select(WorkerJob)
            .where(
                WorkerJob.id == job_id,
                WorkerJob.status == WorkerJobStatus.LEASED.value,
                WorkerJob.lease_token == lease_token,
            )
            .with_for_update()
        )
        job = await self.session.scalar(stmt)
        if job is None:
            return None

        if permanent_fail:
            next_status = WorkerJobStatus.FAILED.value
            job.completed_at = now
        elif force_dead_letter or job.attempts >= job.max_attempts:
            next_status = WorkerJobStatus.DEAD_LETTER.value
            job.completed_at = now
        else:
            next_status = WorkerJobStatus.QUEUED.value
            job.available_at = now + timedelta(seconds=retry_delay_seconds)

        job.status = next_status
        job.locked_until = None
        job.lease_token = None
        job.worker_id = None
        job.last_error_code = error_code[:64]
        job.last_error_detail = error_detail[:255]
        job.updated_at = now
        await self.session.flush()
        return next_status

    async def reclaim_expired_leases(
        self,
        *,
        now: datetime,
        limit: int = 100,
        retry_delay_seconds: float = 5.0,
    ) -> tuple[int, int]:
        """Recover expired worker leases by re-queueing or moving exhausted jobs to DLQ.

        Always clears the stale ``lease_token`` so late completion by a crashed worker is fenced.
        """
        stmt = (
            select(WorkerJob)
            .where(
                WorkerJob.status == WorkerJobStatus.LEASED.value,
                WorkerJob.locked_until.is_not(None),
                WorkerJob.locked_until < now,
            )
            .order_by(WorkerJob.locked_until.asc())
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        expired_rows = list((await self.session.scalars(stmt)).all())
        if not expired_rows:
            return 0, 0

        requeued = 0
        dead_lettered = 0
        for job in expired_rows:
            if job.attempts >= job.max_attempts:
                job.status = WorkerJobStatus.DEAD_LETTER.value
                job.completed_at = now
                job.last_error_code = "LEASE_EXPIRED_MAX_ATTEMPTS"
                job.last_error_detail = "Worker lease expired after reaching maximum attempts."
                dead_lettered += 1
            else:
                job.status = WorkerJobStatus.QUEUED.value
                job.available_at = now + timedelta(seconds=retry_delay_seconds)
                job.last_error_code = "LEASE_EXPIRED"
                job.last_error_detail = "Worker lease expired before completion; re-queued."
                requeued += 1

            job.locked_until = None
            job.lease_token = None
            job.worker_id = None
            job.updated_at = now

        await self.session.flush()
        return requeued, dead_lettered

    async def cancel_queued_by_idempotency_prefix(
        self, *, key_prefix: str, now: datetime
    ) -> int:
        """Cancel queued jobs matching an idempotency prefix within caller's AsyncUnitOfWork."""
        stmt = (
            update(WorkerJob)
            .where(
                WorkerJob.status == WorkerJobStatus.QUEUED.value,
                WorkerJob.idempotency_key.like(f"{key_prefix}%"),
            )
            .values(
                status=WorkerJobStatus.CANCELLED.value,
                completed_at=now,
                updated_at=now,
            )
        )
        res = await self.session.execute(stmt)
        assert isinstance(res, CursorResult)
        return int(res.rowcount or 0)

    async def complete_queued_by_idempotency_key(
        self, *, idempotency_key: str, completed_at: datetime
    ) -> bool:
        """Mark a still-queued job succeeded after immediate post-commit completion."""
        stmt = (
            update(WorkerJob)
            .where(
                WorkerJob.status == WorkerJobStatus.QUEUED.value,
                WorkerJob.idempotency_key == idempotency_key,
            )
            .values(
                status=WorkerJobStatus.SUCCEEDED.value,
                completed_at=completed_at,
                updated_at=completed_at,
            )
        )
        res = await self.session.execute(stmt)
        assert isinstance(res, CursorResult)
        return res.rowcount == 1

    async def cancel_by_idempotency_key(
        self, *, idempotency_key: str, now: datetime
    ) -> bool:
        """Cancel a queued job matching exact idempotency_key inside caller's UoW."""
        stmt = (
            update(WorkerJob)
            .where(
                WorkerJob.status == WorkerJobStatus.QUEUED.value,
                WorkerJob.idempotency_key == idempotency_key,
            )
            .values(
                status=WorkerJobStatus.CANCELLED.value,
                completed_at=now,
                updated_at=now,
            )
        )
        res = await self.session.execute(stmt)
        assert isinstance(res, CursorResult)
        return res.rowcount == 1

    async def reschedule_queued_now_by_idempotency_key(
        self,
        *,
        idempotency_key: str,
        now: datetime,
        payload: dict[str, Any] | None = None,
    ) -> bool:
        """Make a delayed queued job immediately eligible (available_at=now)."""
        values: dict[str, Any] = {
            "available_at": now,
            "updated_at": now,
        }
        if payload is not None:
            values["payload_json"] = dict(payload)
        stmt = (
            update(WorkerJob)
            .where(
                WorkerJob.status == WorkerJobStatus.QUEUED.value,
                WorkerJob.idempotency_key == idempotency_key,
            )
            .values(**values)
        )
        res = await self.session.execute(stmt)
        assert isinstance(res, CursorResult)
        return res.rowcount == 1

    async def count_by_status(self) -> dict[str, int]:
        """Return read-only SQL aggregate counts for each canonical WorkerJobStatus."""
        counts: dict[str, int] = {status.value: 0 for status in WorkerJobStatus}
        stmt = select(WorkerJob.status, func.count(WorkerJob.id)).group_by(WorkerJob.status)
        rows = (await self.session.execute(stmt)).all()
        for row_status, row_count in rows:
            if row_status in counts:
                counts[str(row_status)] = int(row_count or 0)
        return counts

    async def list_jobs_for_admin(
        self,
        *,
        status: str | None = None,
        job_type: str | None = None,
        request_id: str | None = None,
        limit: int = 25,
        offset: int = 0,
    ) -> tuple[list[WorkerJob], int]:
        """Read-only bounded, deterministically ordered worker_jobs query for admin APIs."""
        bounded_limit = min(100, max(1, limit))
        bounded_offset = max(0, offset)
        filters = []
        if status is not None:
            filters.append(WorkerJob.status == status)
        if job_type is not None:
            filters.append(WorkerJob.job_type == job_type)
        if request_id is not None:
            filters.append(WorkerJob.request_id == request_id)

        total_stmt = select(func.count()).select_from(WorkerJob).where(*filters)
        total_val = await self.session.scalar(total_stmt)
        total = int(total_val or 0)
        if total == 0:
            return [], 0

        stmt = (
            select(WorkerJob)
            .where(*filters)
            .order_by(
                WorkerJob.updated_at.desc(),
                WorkerJob.created_at.desc(),
                WorkerJob.id.desc(),
            )
            .limit(bounded_limit)
            .offset(bounded_offset)
        )
        rows = list((await self.session.scalars(stmt)).all())
        return rows, total

    async def requeue_terminal_job_cas(
        self,
        *,
        job_id: uuid.UUID,
        expected_status: str,
        now: datetime,
        request_id: str | None,
    ) -> bool:
        """Fenced CAS requeue from dead_letter/failed to queued preserving retry limits."""
        stmt = (
            update(WorkerJob)
            .where(
                WorkerJob.id == job_id,
                WorkerJob.status == expected_status,
                WorkerJob.status.in_(
                    (WorkerJobStatus.DEAD_LETTER.value, WorkerJobStatus.FAILED.value)
                ),
            )
            .values(
                status=WorkerJobStatus.QUEUED.value,
                attempts=0,
                available_at=now,
                locked_until=None,
                lease_token=None,
                worker_id=None,
                completed_at=None,
                last_error_code=None,
                last_error_detail=None,
                request_id=request_id,
                updated_at=now,
            )
        )
        res = await self.session.execute(stmt)
        assert isinstance(res, CursorResult)
        return res.rowcount == 1


class WorkerHeartbeatRepository(BaseRepository):
    """Dialect-portable upsert repository for PostgreSQL worker_heartbeats."""

    async def upsert_heartbeat(
        self,
        *,
        worker_id: str,
        started_at: datetime,
        now: datetime,
        inflight_jobs: int,
        version: str,
        status: WorkerHeartbeatStatus | str,
        last_reconcile_at: datetime | None = None,
        av_engine_version: str | None = None,
        av_signature_date: datetime | None = None,
        av_freshness_ok: bool = False,
    ) -> None:
        status_str = status.value if isinstance(status, WorkerHeartbeatStatus) else status
        values: dict[str, Any] = {
            "worker_id": worker_id,
            "started_at": started_at,
            "last_heartbeat_at": now,
            "last_reconcile_at": last_reconcile_at,
            "av_engine_version": av_engine_version,
            "av_signature_date": av_signature_date,
            "av_freshness_ok": av_freshness_ok,
            "inflight_jobs": max(0, inflight_jobs),
            "version": version,
            "status": status_str,
        }
        update_fields: dict[str, Any] = {
            "last_heartbeat_at": now,
            "av_freshness_ok": av_freshness_ok,
            "inflight_jobs": max(0, inflight_jobs),
            "version": version,
            "status": status_str,
        }
        if last_reconcile_at is not None:
            update_fields["last_reconcile_at"] = last_reconcile_at
        if av_engine_version is not None:
            update_fields["av_engine_version"] = av_engine_version
        if av_signature_date is not None:
            update_fields["av_signature_date"] = av_signature_date

        if self.session.dialect_name == "postgresql":
            pg_stmt = (
                postgresql.insert(WorkerHeartbeat)
                .values(**values)
                .on_conflict_do_update(
                    index_elements=["worker_id"],
                    set_=update_fields,
                )
            )
            await self.session.execute(pg_stmt)
        else:
            sq_stmt = (
                sqlite.insert(WorkerHeartbeat)
                .values(**values)
                .on_conflict_do_update(
                    index_elements=["worker_id"],
                    set_=update_fields,
                )
            )
            await self.session.execute(sq_stmt)

    async def get_by_worker_id(self, worker_id: str) -> WorkerHeartbeat | None:
        return await self.session.scalar(
            select(WorkerHeartbeat).where(WorkerHeartbeat.worker_id == worker_id)
        )

    async def list_heartbeats(self, *, limit: int = 100) -> list[WorkerHeartbeat]:
        """Read-only deterministic listing of recorded worker heartbeats (bounded)."""
        bounded_limit = min(100, max(1, limit))
        stmt = (
            select(WorkerHeartbeat)
            .order_by(
                WorkerHeartbeat.last_heartbeat_at.desc(),
                WorkerHeartbeat.worker_id.asc(),
            )
            .limit(bounded_limit)
        )
        return list((await self.session.scalars(stmt)).all())
