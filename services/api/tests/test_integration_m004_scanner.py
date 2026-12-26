"""Live PostgreSQL 16 integration tests for M004-2A scanner handlers, fencing, & outbox."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import select, text

from app.core.config import Settings
from app.core.database import get_session_factory
from app.core.uow import AsyncUnitOfWork
from app.modules.notifications.infrastructure.models import OutboxEvent
from app.modules.notifications.infrastructure.repository import OutboxRepository
from app.modules.storage.domain.malware_scanner import (
    ScannerHealthStatus,
    ScannerUnsupportedPayloadError,
    ScanOutcome,
    ScanResult,
)
from app.modules.storage.infrastructure.models import StorageAccessLog, StorageObject
from app.modules.users.infrastructure.models import User, UserProfile
from app.modules.worker.application.handlers import (
    AllowlistedOutboxRelayHandler,
    ScanAssetHandler,
)
from app.modules.worker.application.service import WorkerService, enqueue_worker_job
from app.modules.worker.domain.schemas import (
    WorkerHeartbeatStatus,
    WorkerJobStatus,
    WorkerJobType,
)
from app.modules.worker.infrastructure.repository import (
    WorkerHeartbeatRepository,
    WorkerJobRepository,
)


class _PGPayloadProvider:
    def __init__(self, blobs: dict[tuple[str, str], bytes]) -> None:
        self._blobs = blobs

    async def stream_bounded(
        self, *, bucket: str, key: str, max_bytes: int, chunk_size: int = 65_536
    ) -> AsyncIterator[bytes]:
        data = self._blobs[(bucket, key)]
        total = 0
        for offset in range(0, len(data), chunk_size):
            piece = data[offset : offset + chunk_size]
            total += len(piece)
            if total > max_bytes:
                raise ScannerUnsupportedPayloadError(
                    "OVERSIZED_STREAM_PAYLOAD",
                    "Streamed object exceeded category maximum byte limit.",
                )
            yield piece


class _PGFakeScanner:
    def __init__(self, *, infected_marker: bytes = b"EICAR") -> None:
        self._marker = infected_marker

    async def check_health(
        self, *, now: datetime, max_signature_age_hours: int
    ) -> ScannerHealthStatus:
        _ = max_signature_age_hours
        return ScannerHealthStatus(
            reachable=True,
            engine_version="ClamAV 1.4.1/27482",
            signature_date=now,
            freshness_ok=True,
            detail_code="AV_OK",
        )

    async def scan_stream(
        self,
        data: Any,
        *,
        declared_size: int,
        max_size_bytes: int,
        content_type: str,
        now: datetime | None = None,
    ) -> ScanResult:
        _ = (declared_size, max_size_bytes, content_type)
        ts = now if now is not None else datetime.now(UTC)
        if isinstance(data, (bytes, bytearray, memoryview)):
            raw = bytes(data)
        else:
            buf = bytearray()
            async for chunk in data:
                buf.extend(chunk)
            raw = bytes(buf)
        if self._marker in raw:
            return ScanResult(
                outcome=ScanOutcome.INFECTED,
                engine="ClamAV 1.4.1/27482",
                signature_name="Eicar-Test",
                signature_date=ts,
                freshness_ok=True,
                bytes_scanned=len(raw),
            )
        return ScanResult(
            outcome=ScanOutcome.CLEAN,
            engine="ClamAV 1.4.1/27482",
            signature_date=ts,
            freshness_ok=True,
            bytes_scanned=len(raw),
        )


@pytest.mark.integration
@pytest.mark.asyncio
async def test_pg_concurrent_scan_quarantine_avatar_unlink_and_av_heartbeat() -> None:
    """Verify multi-worker PG scan execution, infected quarantine avatar unlink, & AV HB."""
    factory = get_session_factory()
    settings = Settings(app_env="test", worker_retry_base_seconds=0.0)
    now = datetime.now(UTC)
    uid = uuid.uuid4()
    infected_id = uuid.uuid4()
    clean_ids = [uuid.uuid4() for _ in range(4)]
    worker_ids = [f"pg-scan-w-{i}-{uuid.uuid4().hex[:6]}" for i in range(4)]

    blobs: dict[tuple[str, str], bytes] = {
        ("private", f"private/avatar/{infected_id}"): b"EICAR-MALWARE-PAYLOAD"
    }
    for cid in clean_ids:
        blobs[("private", f"private/doc/{cid}")] = b"%PDF-1.7 valid doc\n"

    provider = _PGPayloadProvider(blobs)
    scanner = _PGFakeScanner()

    job_ids: list[uuid.UUID] = []
    async with AsyncUnitOfWork(factory) as uow:
        uow.repo_session.add(
            User(
                id=uid,
                phone_e164=f"+9198{uid.int % 100000000:08d}",
                is_phone_verified=True,
                is_active=True,
            )
        )
        await uow.repo_session.flush()
        for aid, cat, mime, key in [
            (infected_id, "farmer_profile_image", "image/png", f"private/avatar/{infected_id}"),
            *[
                (cid, "land_ownership_document", "application/pdf", f"private/doc/{cid}")
                for cid in clean_ids
            ],
        ]:
            uow.repo_session.add(
                StorageObject(
                    id=aid,
                    owner_user_id=uid,
                    bucket_identifier="private",
                    object_key=key,
                    storage_stage="private",
                    category=cat,
                    visibility="private",
                    declared_content_type=mime,
                    detected_content_type=mime,
                    declared_size_bytes=20,
                    file_size_bytes=20,
                    upload_status="verified",
                    verification_status="signature_verified",
                    scan_status="pending",
                    upload_expires_at=now + timedelta(minutes=10),
                )
            )
        await uow.repo_session.flush()
        uow.repo_session.add(
            UserProfile(
                user_id=uid,
                full_name="PG Scan User",
                preferred_language="en",
                avatar_asset_id=infected_id,
            )
        )
        for aid in [infected_id, *clean_ids]:
            job = await enqueue_worker_job(
                uow,
                job_type=WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,
                payload={"asset_id": str(aid)},
                idempotency_key=f"scan:{aid}:{uuid.uuid4().hex[:8]}",
                now=now,
            )
            job_ids.append(job.id)
        await uow.commit()

    workers = [
        WorkerService(settings=settings, session_factory=factory, worker_id=wid, scanner=scanner)
        for wid in worker_ids
    ]
    for w in workers:
        w.register_handler(
            WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,
            ScanAssetHandler(session_factory=factory, scanner=scanner, payload_provider=provider),
        )

    try:
        # Record AV heartbeat + race 4 concurrent workers over PG FOR UPDATE SKIP LOCKED
        await workers[0].record_heartbeat(status=WorkerHeartbeatStatus.HEALTHY, now=now)
        await asyncio.gather(
            *(w.process_once(recover_leases=False) for w in workers)
        )
        # Drain any straggler if workers claimed in batch=1..2
        await workers[0].process_once(recover_leases=False)

        async with AsyncUnitOfWork(factory) as uow:
            inf_obj = await uow.repo_session.get(StorageObject, infected_id)
            prof = await uow.repo_session.get(UserProfile, uid)
            hb = await WorkerHeartbeatRepository(uow.repo_session).get_by_worker_id(worker_ids[0])
            logs = list(
                (
                    await uow.repo_session.scalars(
                        select(StorageAccessLog).where(StorageAccessLog.asset_id == infected_id)
                    )
                ).all()
            )
            assert inf_obj is not None
            assert inf_obj.scan_status == "infected"
            assert inf_obj.verification_status == "quarantined"
            assert inf_obj.scan_engine == "ClamAV 1.4.1/27482"
            assert prof is not None and prof.avatar_asset_id is None
            assert len(logs) == 1 and logs[0].action == "quarantined"
            assert hb is not None
            assert hb.status == WorkerHeartbeatStatus.HEALTHY.value
            assert hb.av_freshness_ok is True
            assert hb.av_engine_version == "ClamAV 1.4.1/27482"

            for cid in clean_ids:
                c_obj = await uow.repo_session.get(StorageObject, cid)
                assert c_obj is not None and c_obj.scan_status == "clean"
            for jid in job_ids:
                job_row = await WorkerJobRepository(uow.repo_session).get_by_id(jid)
                assert job_row is not None and job_row.status == WorkerJobStatus.SUCCEEDED.value
    finally:
        async with AsyncUnitOfWork(factory) as uow:
            await uow.repo_session.execute(
                text("DELETE FROM storage_objects WHERE owner_user_id = :uid"), {"uid": uid}
            )
            await uow.repo_session.execute(
                text("DELETE FROM users WHERE id = :uid"), {"uid": uid}
            )
            await uow.repo_session.execute(
                text("DELETE FROM worker_jobs WHERE id = ANY(:ids)"), {"ids": job_ids}
            )
            await uow.repo_session.execute(
                text("DELETE FROM worker_heartbeats WHERE worker_id = ANY(:wids)"),
                {"wids": worker_ids},
            )
            await uow.commit()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_pg_outbox_relay_allowlist_preserves_phase3b_auth_rows() -> None:
    """AllowlistedOutboxRelayHandler relays subscribed events & leaves OtpDispatchAttempt."""
    factory = get_session_factory()
    now = datetime.now(UTC)
    auth_id = uuid.uuid4()
    sub_id = uuid.uuid4()
    unsub_id = uuid.uuid4()
    relay_job_id = uuid.uuid4()

    dispatched: list[tuple[str, str]] = []

    async def _dispatch(
        event_type: str, aggregate_id: str, _payload: dict[str, Any], _req_id: str | None
    ) -> None:
        dispatched.append((event_type, aggregate_id))

    settings = Settings(
        app_env="test",
        outbox_relay_subscribed_event_types=["DocumentScanCompleted"],
    )

    async with AsyncUnitOfWork(factory) as uow:
        uow.repo_session.add_all(
            [
                OutboxEvent(
                    id=auth_id,
                    aggregate_type="otp_dispatch",
                    aggregate_id="hash-auth",
                    event_type="OtpDispatchAttempt",
                    payload_json={"state": "failed"},
                    status="failed",
                    attempts=1,
                    available_at=now - timedelta(minutes=1),
                ),
                OutboxEvent(
                    id=unsub_id,
                    aggregate_type="user",
                    aggregate_id="usr-1",
                    event_type="UserRoleUpdated",
                    payload_json={},
                    status="pending",
                    attempts=1,
                    available_at=now - timedelta(minutes=1),
                ),
                OutboxEvent(
                    id=sub_id,
                    aggregate_type="storage_object",
                    aggregate_id="asset-99",
                    event_type="DocumentScanCompleted",
                    payload_json={"scan_status": "clean"},
                    status="pending",
                    attempts=1,
                    available_at=now - timedelta(minutes=1),
                ),
            ]
        )
        job = await enqueue_worker_job(
            uow,
            job_type=WorkerJobType.RELAY_OUTBOX.value,
            now=now,
        )
        relay_job_id = job.id
        await uow.commit()

    worker = WorkerService(settings=settings, session_factory=factory, worker_id="pg-outbox-w")
    worker.register_handler(
        WorkerJobType.RELAY_OUTBOX.value,
        AllowlistedOutboxRelayHandler(
            session_factory=factory, settings=settings, dispatcher=_dispatch
        ),
    )

    try:
        assert await worker.process_once(recover_leases=False) == 1
        assert dispatched == [("DocumentScanCompleted", "asset-99")]

        async with AsyncUnitOfWork(factory) as uow:
            r_auth = await uow.repo_session.get(OutboxEvent, auth_id)
            r_unsub = await uow.repo_session.get(OutboxEvent, unsub_id)
            r_sub = await uow.repo_session.get(OutboxEvent, sub_id)
            assert r_auth is not None and r_auth.status == "failed" and r_auth.attempts == 1
            assert r_unsub is not None and r_unsub.status == "pending" and r_unsub.attempts == 1
            assert r_sub is not None and r_sub.status == "dispatched"
    finally:
        async with AsyncUnitOfWork(factory) as uow:
            await uow.repo_session.execute(
                text("DELETE FROM outbox_events WHERE id = ANY(:ids)"),
                {"ids": [auth_id, sub_id, unsub_id]},
            )
            await uow.repo_session.execute(
                text("DELETE FROM worker_jobs WHERE id = :jid"), {"jid": relay_job_id}
            )
            await uow.commit()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_pg_outbox_relay_fencing_partial_failure_dlq_and_duplicate_workers() -> None:
    """F04 PG: Concurrency, stale lease fencing, missing dispatcher, partial fail, and DLQ."""
    factory = get_session_factory()
    now = datetime.now(UTC)
    ev_stale_id = uuid.uuid4()
    ev_ok_id = uuid.uuid4()
    ev_fail_id = uuid.uuid4()
    ev_otp_id = uuid.uuid4()
    job_ids: list[uuid.UUID] = []

    try:
        # 1. Seed events in PG: allowlisted stale-lease target + OtpDispatchAttempt guard
        async with AsyncUnitOfWork(factory) as uow:
            uow.repo_session.add_all(
                [
                    OutboxEvent(
                        id=ev_stale_id,
                        aggregate_type="storage_object",
                        aggregate_id="pg-stale",
                        event_type="DocumentScanCompleted",
                        payload_json={},
                        status="pending",
                        attempts=0,
                        available_at=now - timedelta(minutes=2),
                    ),
                    OutboxEvent(
                        id=ev_otp_id,
                        aggregate_type="otp_dispatch",
                        aggregate_id="pg-otp",
                        event_type="OtpDispatchAttempt",
                        payload_json={},
                        status="failed",
                        attempts=1,
                        available_at=now - timedelta(minutes=2),
                    ),
                ]
            )
            await uow.commit()

        # Worker A claims with 1s expired lease; Worker B re-claims -> A's stale token fenced out
        async with AsyncUnitOfWork(factory) as uow:
            claimed_a = await OutboxRepository(uow.repo_session).claim_allowlisted_pending(
                allowlist=["DocumentScanCompleted"],
                limit=5,
                lease_seconds=1,
                now=now - timedelta(seconds=10),
            )
            await uow.commit()
        assert len(claimed_a) == 1
        token_a = claimed_a[0][1]

        # Concurrent Worker B & C race SKIP LOCKED on expired lease -> strictly 1 claims
        async def _race_claim() -> list[tuple[uuid.UUID, uuid.UUID]]:
            async with AsyncUnitOfWork(factory) as uow:
                rows = await OutboxRepository(uow.repo_session).claim_allowlisted_pending(
                    allowlist=["DocumentScanCompleted"],
                    limit=5,
                    lease_seconds=30,
                    now=now,
                )
                await uow.commit()
                return [(r.id, tok) for r, tok in rows]

        r1, r2 = await asyncio.gather(_race_claim(), _race_claim())
        assert len(r1) + len(r2) == 1
        token_b = (r1 or r2)[0][1]
        assert token_b != token_a

        # Stale Worker A attempt to fail or complete MUST return None/False
        async with AsyncUnitOfWork(factory) as uow:
            repo = OutboxRepository(uow.repo_session)
            assert (
                await repo.fail_or_retry_relayed_fenced(
                    event_id=ev_stale_id,
                    lease_token=token_a,
                    now=now,
                    error_detail="STALE_ERR",
                    retry_delay_seconds=0.0,
                )
                is None
            )
            assert (
                await repo.complete_relayed_fenced(
                    event_id=ev_stale_id,
                    lease_token=token_a,
                    now=now,
                )
                is False
            )
            # Worker B succeeds cleanly
            assert (
                await repo.complete_relayed_fenced(
                    event_id=ev_stale_id,
                    lease_token=token_b,
                    now=now,
                )
                is True
            )
            await uow.commit()

        # 2. Missing dispatcher + partial batch failure + retry->dead_letter
        async with AsyncUnitOfWork(factory) as uow:
            uow.repo_session.add_all(
                [
                    OutboxEvent(
                        id=ev_ok_id,
                        aggregate_type="storage_object",
                        aggregate_id="pg-ok",
                        event_type="DocumentScanCompleted",
                        payload_json={},
                        status="pending",
                        attempts=0,
                        available_at=now - timedelta(seconds=10),
                    ),
                    OutboxEvent(
                        id=ev_fail_id,
                        aggregate_type="storage_object",
                        aggregate_id="pg-fail",
                        event_type="DocumentScanCompleted",
                        payload_json={},
                        status="pending",
                        attempts=0,
                        available_at=now - timedelta(seconds=10),
                    ),
                ]
            )
            j1 = await enqueue_worker_job(
                uow, job_type=WorkerJobType.RELAY_OUTBOX.value, max_attempts=5, now=now
            )
            job_ids.append(j1.id)
            await uow.commit()

        cfg = Settings(
            app_env="test",
            outbox_relay_subscribed_event_types=["DocumentScanCompleted"],
            worker_retry_base_seconds=0.0,
            worker_max_attempts=2,
        )

        # Missing dispatcher leaves both failed (never dispatched)
        w_miss = WorkerService(settings=cfg, session_factory=factory, worker_id="pg-ob-miss")
        w_miss.register_handler(
            WorkerJobType.RELAY_OUTBOX.value,
            AllowlistedOutboxRelayHandler(session_factory=factory, settings=cfg, dispatcher=None),
        )
        assert await w_miss.process_once(recover_leases=False) == 1

        async def _pg_partial_dispatch(
            _ev: str, agg_id: str, _p: dict[str, Any], _req: str | None
        ) -> None:
            if agg_id == "pg-fail":
                raise RuntimeError("Downstream webhook 500")

        w_disp = WorkerService(settings=cfg, session_factory=factory, worker_id="pg-ob-disp")
        w_disp.register_handler(
            WorkerJobType.RELAY_OUTBOX.value,
            AllowlistedOutboxRelayHandler(
                session_factory=factory, settings=cfg, dispatcher=_pg_partial_dispatch
            ),
        )
        assert await w_disp.process_once(recover_leases=False) == 1

        async with AsyncUnitOfWork(factory) as uow:
            ok_row = await uow.repo_session.get(OutboxEvent, ev_ok_id)
            fail_row = await uow.repo_session.get(OutboxEvent, ev_fail_id)
            otp_row = await uow.repo_session.get(OutboxEvent, ev_otp_id)
            assert ok_row is not None and ok_row.status == "dispatched"
            assert fail_row is not None
            assert fail_row.status == "dead_letter"
            assert fail_row.attempts == 2
            assert otp_row is not None and otp_row.status == "failed" and otp_row.attempts == 1
    finally:
        async with AsyncUnitOfWork(factory) as uow:
            await uow.repo_session.execute(
                text("DELETE FROM outbox_events WHERE id = ANY(:ids)"),
                {"ids": [ev_stale_id, ev_ok_id, ev_fail_id, ev_otp_id]},
            )
            if job_ids:
                await uow.repo_session.execute(
                    text("DELETE FROM worker_jobs WHERE id = ANY(:ids)"), {"ids": job_ids}
                )
            await uow.commit()
