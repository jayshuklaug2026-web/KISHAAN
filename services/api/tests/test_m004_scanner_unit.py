"""Unit and security tests for M004-2A MalwareScanner, ClamAV adapter, & worker handlers."""

from __future__ import annotations

import asyncio
import contextlib
import io
import socket
import struct
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import boto3
import pytest
from botocore.stub import Stubber
from pydantic import ValidationError
from sqlalchemy import select

from app.core.config import Settings
from app.core.database import Base, get_engine, get_session_factory
from app.core.uow import AsyncUnitOfWork
from app.modules.notifications.infrastructure.models import OutboxEvent
from app.modules.storage.domain.malware_scanner import (
    ScannerHealthStatus,
    ScannerUnsupportedPayloadError,
    ScanOutcome,
    ScanResult,
    parse_clamav_version_timestamp,
)
from app.modules.storage.infrastructure.clamav_scanner import (
    ClamAVInstreamScanner,
    DisabledMalwareScanner,
    build_malware_scanner,
)
from app.modules.storage.infrastructure.models import StorageAccessLog, StorageObject
from app.modules.storage.infrastructure.r2_client import Boto3R2ObjectStorageClient
from app.modules.users.infrastructure.models import Role, User, UserProfile, UserRole
from app.modules.worker.application.handlers import (
    AllowlistedOutboxRelayHandler,
    ScanAssetHandler,
    StorageClientScanPayloadProvider,
    register_default_worker_handlers,
)
from app.modules.worker.application.service import WorkerService, enqueue_worker_job
from app.modules.worker.domain.schemas import (
    WorkerHeartbeatStatus,
    WorkerJobStatus,
    WorkerJobType,
)
from app.modules.worker.infrastructure.models import WorkerHeartbeat, WorkerJob
from app.modules.worker.infrastructure.repository import (
    WorkerHeartbeatRepository,
    WorkerJobRepository,
)
from app.worker import build_worker_service


async def _init_sqlite_m004_2a_schema() -> None:
    target_tables = [
        Role.__table__,
        User.__table__,
        UserRole.__table__,
        UserProfile.__table__,
        OutboxEvent.__table__,
        WorkerJob.__table__,
        WorkerHeartbeat.__table__,
        StorageObject.__table__,
        StorageAccessLog.__table__,
    ]
    engine = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(lambda sync_conn: Base.metadata.create_all(sync_conn, target_tables))


class _FakeBinaryProvider:
    """In-memory streaming ScanPayloadProvider for deterministic unit testing."""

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


def _loopback_test_connector(port: int) -> Any:
    """Test-only loopback connector to exercise real TCP clamd framing on host='kishaan-av'."""

    async def _connect(
        _host: str, _port: int, connect_timeout_s: float
    ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        async with asyncio.timeout(connect_timeout_s):
            return await asyncio.open_connection("127.0.0.1", port)

    return _connect


async def _run_mock_clamd_server(
    *,
    version_reply: bytes,
    scan_handler: Any,
) -> tuple[asyncio.Server, int]:
    """Start an ephemeral loopback TCP server speaking clamd zVERSION/zINSTREAM."""

    async def _handle_client(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            with contextlib.suppress(asyncio.IncompleteReadError, ConnectionError, OSError):
                cmd = bytearray()
                while len(cmd) < 64:
                    b = await reader.read(1)
                    if not b or b == b"\x00":
                        break
                    cmd.extend(b)
                command = cmd.decode("ascii", errors="replace")
                if command == "zVERSION":
                    writer.write(version_reply)
                    await writer.drain()
                elif command == "zINSTREAM":
                    payload = bytearray()
                    while True:
                        hdr = await reader.readexactly(4)
                        (length,) = struct.unpack("!I", hdr)
                        if length == 0:
                            break
                        payload.extend(await reader.readexactly(length))
                    resp = await scan_handler(bytes(payload))
                    writer.write(resp)
                    await writer.drain()
        finally:
            writer.close()

    server = await asyncio.start_server(_handle_client, "127.0.0.1", 0)
    port = int(server.sockets[0].getsockname()[1])
    return server, port


def test_clamav_config_private_host_validation() -> None:
    """F03: CLAMAV_HOST enforces strict private-only hostnames/IPs with zero bypasses."""
    with pytest.raises(ValidationError, match="CLAMAV_HOST"):
        Settings(app_env="test", clamav_enabled=True, clamav_host="")

    for bad_host in (
        "   ",
        "http://clamav:3310",
        "kishaan-av/path",
        "kishaan-av?x=1",
        "kishaan-av#frag",
        "user@kishaan-av",
        "kishaan-av:3310",
        "10.0.0.5:3310",
        "[fd00::1]:3310",
        "169.254.169.254",
        "fe80::1",
        "0.0.0.0",  # noqa: S104
        "::",
        "127.0.0.1",
        "::1",
        "localhost",
        "sub.localhost",
        "::ffff:127.0.0.1",
        "::ffff:8.8.8.8",
        "224.0.0.1",
        "8.8.8.8",
        "2606:4700:4700::1111",
        "100.64.0.1",
        "999.999.999.999",
        "2130706433",
        "0x7f000001",
        "kishaan-av..internal",
    ):
        with pytest.raises(ValidationError):
            Settings(app_env="test", clamav_enabled=True, clamav_host=bad_host)
        with pytest.raises(ValueError):
            ClamAVInstreamScanner(host=bad_host)

    for good_host in (
        "kishaan-av",
        "av.internal.local",
        "10.0.0.5",
        "172.16.4.10",
        "192.168.1.5",
        "fd00::1",
    ):
        ok_cfg = Settings(app_env="test", clamav_enabled=True, clamav_host=good_host)
        assert ok_cfg.clamav_host == good_host
        assert isinstance(build_malware_scanner(ok_cfg), ClamAVInstreamScanner)

    disabled = Settings(app_env="test", clamav_enabled=False)
    assert isinstance(build_malware_scanner(disabled), DisabledMalwareScanner)


@pytest.mark.asyncio
async def test_clamav_dns_validation_mixed_results_failure_and_pinning(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """F03: DNS resolving to prohibited/mixed targets or failing fails closed; safe IP is pinned."""
    now = datetime(2026, 12, 17, 12, 0, 0, tzinfo=UTC)
    opened_hosts: list[str] = []

    class _LoopProxy:
        def __init__(self, real_loop: asyncio.AbstractEventLoop, records: Any) -> None:
            self._real = real_loop
            self._records = records

        async def getaddrinfo(self, *_args: Any, **_kwargs: Any) -> Any:
            if isinstance(self._records, BaseException):
                raise self._records
            return self._records

    async def _mock_open_connection(host: str, *_args: Any, **_kwargs: Any) -> Any:
        opened_hosts.append(host)
        raise OSError("simulated connect failure after pin")

    monkeypatch.setattr(asyncio, "open_connection", _mock_open_connection)
    scanner = ClamAVInstreamScanner(host="kishaan-av", port=3310)
    real_loop = asyncio.get_running_loop()

    # 1. Prohibited DNS targets (169.254.169.254, 127.0.0.1, 0.0.0.0, 8.8.8.8, mixed safe+unsafe)
    for bad_ips in (
        [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("169.254.169.254", 3310))],
        [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("127.0.0.1", 3310))],
        [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("0.0.0.0", 3310))],  # noqa: S104
        [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("8.8.8.8", 3310))],
        [
            (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("10.0.0.5", 3310)),
            (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("8.8.8.8", 3310)),
        ],
        [
            (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("10.0.0.5", 3310)),
            (
                socket.AF_INET,
                socket.SOCK_STREAM,
                socket.IPPROTO_TCP,
                "",
                ("169.254.169.254", 3310),
            ),
        ],
        [
            (
                socket.AF_INET6,
                socket.SOCK_STREAM,
                socket.IPPROTO_TCP,
                "",
                ("fe80::1%eth0", 3310, 0, 1),
            )
        ],
    ):
        opened_hosts.clear()
        monkeypatch.setattr(
            asyncio, "get_running_loop", lambda rec=bad_ips: _LoopProxy(real_loop, rec)
        )
        health = await scanner.check_health(now=now)
        assert health.reachable is False and health.freshness_ok is False
        assert health.detail_code == "AV_UNSAFE_HOST"
        assert opened_hosts == []

    # 2. DNS error & empty resolution fail closed without connecting
    for dns_err in (socket.gaierror("DNS failure"), []):
        opened_hosts.clear()
        monkeypatch.setattr(
            asyncio, "get_running_loop", lambda rec=dns_err: _LoopProxy(real_loop, rec)
        )
        health = await scanner.check_health(now=now)
        assert health.reachable is False and health.freshness_ok is False
        assert health.detail_code == "AV_DNS_RESOLUTION_FAILED"
        assert opened_hosts == []

    # 3. Valid private DNS result pins exact resolved IP into open_connection (prevents rebind)
    opened_hosts.clear()
    safe_rec = [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("10.20.30.40", 3310))]
    monkeypatch.setattr(asyncio, "get_running_loop", lambda: _LoopProxy(real_loop, safe_rec))
    await scanner.check_health(now=now)
    assert opened_hosts == ["10.20.30.40"]


def test_signature_freshness_parser_rejects_missing_malformed_stale_and_future() -> None:
    """F05: Parser fails closed for missing, malformed, stale, and future timestamps."""
    now = datetime(2026, 12, 17, 12, 0, 0, tzinfo=UTC)

    # Fresh at current timestamp and exact 72h boundary
    for reply in (
        "ClamAV 1.4.1/27482/Thu Dec 17 12:00:00 2026\x00",
        "ClamAV 1.4.1/27482/Thu Dec 17 02:00:00 2026\x00",
        "ClamAV 1.4.1/27482/Mon Dec 14 12:00:00 2026",
    ):
        _eng, _sig_dt, fresh, code = parse_clamav_version_timestamp(
            reply, now=now, max_signature_age_hours=72
        )
        assert fresh is True and code == "AV_OK"

    # Stale (72h + 1s old > 72h)
    _, stale_dt, stale_ok, stale_code = parse_clamav_version_timestamp(
        "ClamAV 1.4.1/27480/Mon Dec 14 11:59:59 2026",
        now=now,
        max_signature_age_hours=72,
    )
    assert stale_dt is not None
    assert stale_ok is False and stale_code == "AV_SIGNATURES_STALE"

    # Future timestamps (strict 0-skew tolerance -> fail closed AV_SIGNATURE_FUTURE)
    for fut_reply in (
        "ClamAV 1.4.1/27483/Thu Dec 17 12:00:01 2026",
        "ClamAV 1.4.1/27490/Fri Dec 18 12:00:00 2026",
    ):
        _, fut_dt, fut_ok, fut_code = parse_clamav_version_timestamp(
            fut_reply, now=now, max_signature_age_hours=72
        )
        assert fut_dt is not None
        assert fut_ok is False and fut_code == "AV_SIGNATURE_FUTURE"

    # Missing & malformed variants
    for bad, expected_code in [
        ("", "AV_VERSION_MISSING"),
        ("ClamAV 1.4.1", "AV_SIGNATURE_MALFORMED"),
        ("ClamAV 1.4.1/notnum/Thu Dec 17 02:00:00 2026", "AV_SIGNATURE_MALFORMED"),
        ("ClamAV 1.4.1/27482/Foo Bar 99 00:00:00 2026", "AV_SIGNATURE_MALFORMED"),
    ]:
        _, _, ok, err = parse_clamav_version_timestamp(
            bad, now=now, max_signature_age_hours=72
        )
        assert ok is False and err == expected_code


@pytest.mark.asyncio
async def test_disabled_scanner_always_fails_closed() -> None:
    """DisabledMalwareScanner never marks any payload clean."""
    scanner = DisabledMalwareScanner()
    health = await scanner.check_health(now=datetime.now(UTC), max_signature_age_hours=72)
    assert health.reachable is False and health.freshness_ok is False
    res = await scanner.scan_stream(
        b"%PDF-1.7\n", declared_size=9, max_size_bytes=1024, content_type="application/pdf"
    )
    assert res.outcome == ScanOutcome.UNAVAILABLE
    assert res.is_verified_clean is False


@pytest.mark.asyncio
async def test_clamav_instream_clean_infected_timeout_stale_and_size_bounds() -> None:
    """Test real TCP clamd framing across clean, EICAR infected, stale, timeout, & oversize."""
    now = datetime(2026, 12, 17, 12, 0, 0, tzinfo=UTC)
    fresh_ver = b"ClamAV 1.4.1/27482/Thu Dec 17 10:00:00 2026\x00"
    stale_ver = b"ClamAV 1.4.1/27470/Sun Dec 13 00:00:00 2026\x00"
    eicar_sig = b"EICAR-TEST-FILE"

    async def _scan_eval(payload: bytes) -> bytes:
        if eicar_sig in payload:
            return b"stream: Win.Test.EICAR_HDB-1 FOUND\x00"
        return b"stream: OK\x00"

    server, port = await _run_mock_clamd_server(version_reply=fresh_ver, scan_handler=_scan_eval)
    try:
        scanner = ClamAVInstreamScanner(
            host="kishaan-av",
            port=port,
            connect_timeout_seconds=2.0,
            scan_timeout_seconds=2.0,
            max_concurrency=2,
            max_signature_age_hours=72,
            connection_factory=_loopback_test_connector(port),
        )
        clean_res = await scanner.scan_stream(
            b"%PDF-1.7 safe", declared_size=13, max_size_bytes=1024, content_type="application/pdf",
            now=now,
        )
        assert clean_res.outcome == ScanOutcome.CLEAN
        assert clean_res.is_verified_clean is True
        assert clean_res.engine == "ClamAV 1.4.1/27482"

        infected_res = await scanner.scan_stream(
            eicar_sig, declared_size=len(eicar_sig), max_size_bytes=1024,
            content_type="application/pdf", now=now,
        )
        assert infected_res.outcome == ScanOutcome.INFECTED
        assert infected_res.signature_name == "Win.Test.EICAR_HDB-1"
        assert infected_res.is_verified_clean is False

        # Oversized stream rejected without transmitting full object
        oversized_res = await scanner.scan_stream(
            b"A" * 2048, declared_size=2048, max_size_bytes=1024,
            content_type="application/pdf", now=now,
        )
        assert oversized_res.outcome == ScanOutcome.UNSUPPORTED
    finally:
        server.close()
        await server.wait_closed()

    # Stale signatures fail closed without returning CLEAN
    stale_srv, stale_port = await _run_mock_clamd_server(
        version_reply=stale_ver, scan_handler=_scan_eval
    )
    try:
        stale_scanner = ClamAVInstreamScanner(
            host="kishaan-av",
            port=stale_port,
            connection_factory=_loopback_test_connector(stale_port),
        )
        stale_res = await stale_scanner.scan_stream(
            b"%PDF-1.7 safe", declared_size=13, max_size_bytes=1024,
            content_type="application/pdf", now=now,
        )
        assert stale_res.outcome == ScanOutcome.UNAVAILABLE
        assert stale_res.error_code == "AV_SIGNATURES_STALE"
        assert stale_res.is_verified_clean is False
    finally:
        stale_srv.close()
        await stale_srv.wait_closed()

    # Timeout server
    async def _slow_scan(_payload: bytes) -> bytes:
        await asyncio.sleep(1.5)
        return b"stream: OK\x00"

    slow_srv, slow_port = await _run_mock_clamd_server(
        version_reply=fresh_ver, scan_handler=_slow_scan
    )
    try:
        timeout_scanner = ClamAVInstreamScanner(
            host="kishaan-av",
            port=slow_port,
            scan_timeout_seconds=0.15,
            connection_factory=_loopback_test_connector(slow_port),
        )
        to_res = await timeout_scanner.scan_stream(
            b"%PDF-1.7 safe", declared_size=13, max_size_bytes=1024,
            content_type="application/pdf", now=now,
        )
        assert to_res.outcome == ScanOutcome.TIMEOUT
        assert to_res.is_verified_clean is False
    finally:
        slow_srv.close()
        await slow_srv.wait_closed()

    # Unreachable port -> UNAVAILABLE
    closed_scanner = ClamAVInstreamScanner(
        host="kishaan-av",
        port=slow_port,
        connection_factory=_loopback_test_connector(slow_port),
    )
    unavail = await closed_scanner.scan_stream(
        b"%PDF-1.7 safe", declared_size=13, max_size_bytes=1024,
        content_type="application/pdf", now=now,
    )
    assert unavail.outcome == ScanOutcome.UNAVAILABLE


@pytest.mark.asyncio
async def test_clamav_concurrency_semaphore_caps_parallel_scans() -> None:
    """Concurrent scans never exceed av_scan_concurrency semaphore limit."""
    now = datetime(2026, 12, 17, 12, 0, 0, tzinfo=UTC)
    active = 0
    max_observed = 0

    async def _tracked_scan(_payload: bytes) -> bytes:
        nonlocal active, max_observed
        active += 1
        max_observed = max(max_observed, active)
        await asyncio.sleep(0.05)
        active -= 1
        return b"stream: OK\x00"

    srv, port = await _run_mock_clamd_server(
        version_reply=b"ClamAV 1.4.1/27482/Thu Dec 17 10:00:00 2026\x00",
        scan_handler=_tracked_scan,
    )
    try:
        scanner = ClamAVInstreamScanner(
            host="kishaan-av",
            port=port,
            max_concurrency=2,
            connection_factory=_loopback_test_connector(port),
        )
        results = await asyncio.gather(
            *(
                scanner.scan_stream(
                    b"%PDF-1.7", declared_size=8, max_size_bytes=1024,
                    content_type="application/pdf", now=now,
                )
                for _ in range(6)
            )
        )
        assert all(r.is_verified_clean for r in results)
        assert max_observed <= 2
    finally:
        srv.close()
        await srv.wait_closed()


class _ConfigurableTestScanner:
    """Programmable MalwareScanner double for WorkerService & ScanAssetHandler tests."""

    def __init__(self, *, health: ScannerHealthStatus, outcome: ScanResult) -> None:
        self._health = health
        self._outcome = outcome

    async def check_health(
        self, *, now: datetime, max_signature_age_hours: int
    ) -> ScannerHealthStatus:
        _ = (now, max_signature_age_hours)
        return self._health

    async def scan_stream(
        self,
        data: Any,
        *,
        declared_size: int,
        max_size_bytes: int,
        content_type: str,
        now: datetime | None = None,
    ) -> ScanResult:
        _ = (data, declared_size, max_size_bytes, content_type, now)
        return self._outcome


@pytest.mark.asyncio
async def test_worker_handler_registration_scan_outcomes_and_heartbeat() -> None:
    """Verify build_worker_service registration, infected quarantine, retry->DLQ, & degraded HB."""
    await _init_sqlite_m004_2a_schema()
    factory = get_session_factory()
    settings = Settings(
        app_env="test",
        worker_retry_base_seconds=0.0,
        worker_retry_max_seconds=1.0,
    )

    built = build_worker_service(settings)
    assert set(built.registered_job_types()) == {
        WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,
        WorkerJobType.PURGE_R2_OBJECT.value,
        WorkerJobType.RECONCILE_STORAGE.value,
        WorkerJobType.RELAY_OUTBOX.value,
    }
    await built.record_heartbeat(status=WorkerHeartbeatStatus.HEALTHY)
    async with AsyncUnitOfWork(factory) as uow:
        hb = await WorkerHeartbeatRepository(uow.repo_session).get_by_worker_id(built.worker_id)
        assert hb is not None
        assert hb.status == WorkerHeartbeatStatus.DEGRADED.value
        assert hb.av_freshness_ok is False

    now = datetime.now(UTC)
    uid = uuid.uuid4()
    pdf_id = uuid.uuid4()
    eicar_avatar_id = uuid.uuid4()
    unavail_doc_id = uuid.uuid4()
    img_id = uuid.uuid4()

    async with AsyncUnitOfWork(factory) as uow:
        uow.repo_session.add(
            User(id=uid, phone_e164="+919876511101", is_phone_verified=True, is_active=True)
        )
        uow.repo_session.add(
            StorageObject(
                id=pdf_id,
                owner_user_id=uid,
                bucket_identifier="private",
                object_key=f"private/doc/{pdf_id}",
                storage_stage="private",
                category="land_ownership_document",
                visibility="private",
                declared_content_type="application/pdf",
                detected_content_type="application/pdf",
                declared_size_bytes=12,
                file_size_bytes=12,
                upload_status="verified",
                verification_status="signature_verified",
                scan_status="pending",
                upload_expires_at=now + timedelta(minutes=5),
            )
        )
        uow.repo_session.add(
            StorageObject(
                id=eicar_avatar_id,
                owner_user_id=uid,
                bucket_identifier="private",
                object_key=f"private/avatar/{eicar_avatar_id}",
                storage_stage="private",
                category="farmer_profile_image",
                visibility="private",
                declared_content_type="image/png",
                detected_content_type="image/png",
                declared_size_bytes=15,
                file_size_bytes=15,
                upload_status="verified",
                verification_status="signature_verified",
                scan_status="pending",
                upload_expires_at=now + timedelta(minutes=5),
            )
        )
        uow.repo_session.add(
            StorageObject(
                id=unavail_doc_id,
                owner_user_id=uid,
                bucket_identifier="private",
                object_key=f"private/doc/{unavail_doc_id}",
                storage_stage="private",
                category="land_ownership_document",
                visibility="private",
                declared_content_type="application/pdf",
                detected_content_type="application/pdf",
                declared_size_bytes=12,
                file_size_bytes=12,
                upload_status="verified",
                verification_status="signature_verified",
                scan_status="pending",
                upload_expires_at=now + timedelta(minutes=5),
            )
        )
        uow.repo_session.add(
            StorageObject(
                id=img_id,
                owner_user_id=uid,
                bucket_identifier="private",
                object_key=f"private/img/{img_id}",
                storage_stage="private",
                category="crop_farm_photo",
                visibility="private",
                declared_content_type="image/jpeg",
                detected_content_type="image/jpeg",
                declared_size_bytes=10,
                file_size_bytes=10,
                upload_status="verified",
                verification_status="signature_verified",
                scan_status="pending",
                upload_expires_at=now + timedelta(minutes=5),
            )
        )
        await uow.repo_session.flush()
        uow.repo_session.add(
            UserProfile(
                user_id=uid,
                full_name="Test Farmer",
                preferred_language="en",
                avatar_asset_id=eicar_avatar_id,
            )
        )
        await uow.commit()

    provider = _FakeBinaryProvider(
        {
            ("private", f"private/doc/{pdf_id}"): b"%PDF-1.7 OK\n",
            ("private", f"private/avatar/{eicar_avatar_id}"): b"EICAR-TEST-FILE",
            ("private", f"private/doc/{unavail_doc_id}"): b"%PDF-1.7 OK\n",
            ("private", f"private/img/{img_id}"): b"\xff\xd8\xff\xe0\x00\x10JFIF",
        }
    )

    # 1. Clean document + clean-unstripped-image must keep image non-clean until M004-2B sanitizer
    clean_scanner = _ConfigurableTestScanner(
        health=ScannerHealthStatus(
            reachable=True,
            engine_version="ClamAV 1.4.1/27482",
            signature_date=now,
            freshness_ok=True,
            detail_code="AV_OK",
        ),
        outcome=ScanResult(
            outcome=ScanOutcome.CLEAN,
            engine="ClamAV 1.4.1/27482",
            signature_date=now,
            freshness_ok=True,
            bytes_scanned=12,
        ),
    )
    w1 = WorkerService(settings=settings, session_factory=factory, worker_id="w-clean")
    register_default_worker_handlers(
        w1,
        settings=settings,
        session_factory=factory,
        scanner=clean_scanner,
        payload_provider=provider,
    )
    async with AsyncUnitOfWork(factory) as uow:
        pdf_job = await enqueue_worker_job(
            uow,
            job_type=WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,
            payload={"asset_id": str(pdf_id)},
            now=now,
        )
        img_job = await enqueue_worker_job(
            uow,
            job_type=WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,
            payload={"asset_id": str(img_id)},
            max_attempts=1,
            now=now,
        )
        await uow.commit()

    assert await w1.process_once(recover_leases=False) == 2

    # 2. Infected asset quarantines & unlinks avatar
    inf_scanner = _ConfigurableTestScanner(
        health=ScannerHealthStatus(
            reachable=True,
            engine_version="ClamAV 1.4.1/27482",
            signature_date=now,
            freshness_ok=True,
            detail_code="AV_OK",
        ),
        outcome=ScanResult(
            outcome=ScanOutcome.INFECTED,
            engine="ClamAV 1.4.1/27482",
            signature_name="Eicar-Signature",
            signature_date=now,
            freshness_ok=True,
            bytes_scanned=15,
        ),
    )
    w2 = WorkerService(settings=settings, session_factory=factory, worker_id="w-infected")
    w2.register_handler(
        WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,
        ScanAssetHandler(session_factory=factory, scanner=inf_scanner, payload_provider=provider),
    )
    async with AsyncUnitOfWork(factory) as uow:
        inf_job = await enqueue_worker_job(
            uow,
            job_type=WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,
            payload={"asset_id": str(eicar_avatar_id)},
            now=now,
        )
        await uow.commit()
    assert await w2.process_once(recover_leases=False) == 1

    # 3. Exhausted unavailable scanner fails closed to scan_status='failed' + dead_letter
    w3 = WorkerService(settings=settings, session_factory=factory, worker_id="w-unavail")
    register_default_worker_handlers(
        w3,
        settings=settings,
        session_factory=factory,
        scanner=DisabledMalwareScanner(),
        payload_provider=provider,
    )
    async with AsyncUnitOfWork(factory) as uow:
        unavail_job = await enqueue_worker_job(
            uow,
            job_type=WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,
            payload={"asset_id": str(unavail_doc_id)},
            max_attempts=2,
            now=now,
        )
        await uow.commit()
    assert await w3.process_once(recover_leases=False) == 1
    assert await w3.process_once(recover_leases=False) == 1

    async with AsyncUnitOfWork(factory) as uow:
        s_pdf = await uow.repo_session.get(StorageObject, pdf_id)
        s_img = await uow.repo_session.get(StorageObject, img_id)
        s_inf = await uow.repo_session.get(StorageObject, eicar_avatar_id)
        s_una = await uow.repo_session.get(StorageObject, unavail_doc_id)
        prof = await uow.repo_session.get(UserProfile, uid)
        logs = list(
            (
                await uow.repo_session.scalars(
                    select(StorageAccessLog).where(StorageAccessLog.asset_id == eicar_avatar_id)
                )
            ).all()
        )
        j_pdf = await WorkerJobRepository(uow.repo_session).get_by_id(pdf_job.id)
        j_img = await WorkerJobRepository(uow.repo_session).get_by_id(img_job.id)
        j_inf = await WorkerJobRepository(uow.repo_session).get_by_id(inf_job.id)
        j_una = await WorkerJobRepository(uow.repo_session).get_by_id(unavail_job.id)

        assert s_pdf is not None and s_pdf.scan_status == "clean"
        assert s_img is not None and s_img.scan_status == "failed"
        assert s_inf is not None
        assert s_inf.scan_status == "infected"
        assert s_inf.verification_status == "quarantined"
        assert prof is not None and prof.avatar_asset_id is None
        assert len(logs) == 1 and logs[0].action == "quarantined"
        assert s_una is not None and s_una.scan_status == "failed"
        assert j_pdf is not None and j_pdf.status == WorkerJobStatus.SUCCEEDED.value
        assert j_img is not None and j_img.status == WorkerJobStatus.FAILED.value
        assert j_img.last_error_code == "IMAGE_MALFORMED"
        assert j_inf is not None and j_inf.status == WorkerJobStatus.SUCCEEDED.value
        assert j_una is not None and j_una.status == WorkerJobStatus.DEAD_LETTER.value
        assert j_una.last_error_code == "AV_SCANNER_DISABLED"


@pytest.mark.asyncio
async def test_f04_outbox_relay_missing_dispatcher_partial_failure_and_dead_letter() -> None:
    """F04: Missing dispatcher, partial batch failure, retry backoff, allowlist, and DLQ."""
    await _init_sqlite_m004_2a_schema()
    factory = get_session_factory()
    now = datetime.now(UTC)

    ev_missing_id = uuid.uuid4()
    ev_ok1_id = uuid.uuid4()
    ev_fail_id = uuid.uuid4()
    ev_ok2_id = uuid.uuid4()
    ev_otp_id = uuid.uuid4()

    async with AsyncUnitOfWork(factory) as uow:
        uow.repo_session.add_all(
            [
                OutboxEvent(
                    id=ev_missing_id,
                    aggregate_type="storage_object",
                    aggregate_id="asset-miss",
                    event_type="DocumentScanCompleted",
                    payload_json={},
                    status="pending",
                    attempts=0,
                    available_at=now - timedelta(seconds=5),
                ),
                OutboxEvent(
                    id=ev_otp_id,
                    aggregate_type="otp_dispatch",
                    aggregate_id="hash-otp",
                    event_type="OtpDispatchAttempt",
                    payload_json={},
                    status="failed",
                    attempts=1,
                    available_at=now - timedelta(seconds=5),
                ),
            ]
        )
        j_miss = await enqueue_worker_job(
            uow, job_type=WorkerJobType.RELAY_OUTBOX.value, max_attempts=3, now=now
        )
        await uow.commit()

    cfg = Settings(
        app_env="test",
        outbox_relay_subscribed_event_types=["DocumentScanCompleted"],
        worker_retry_base_seconds=0.0,
        worker_max_attempts=2,
    )

    # 1. Missing dispatcher must NOT mark events dispatched; records sanitized failure & retries
    w_miss = WorkerService(settings=cfg, session_factory=factory, worker_id="w-outbox-miss")
    w_miss.register_handler(
        WorkerJobType.RELAY_OUTBOX.value,
        AllowlistedOutboxRelayHandler(session_factory=factory, settings=cfg, dispatcher=None),
    )
    assert await w_miss.process_once(recover_leases=False) == 1

    async with AsyncUnitOfWork(factory) as uow:
        row_miss = await uow.repo_session.get(OutboxEvent, ev_missing_id)
        row_otp = await uow.repo_session.get(OutboxEvent, ev_otp_id)
        j_miss_row = await WorkerJobRepository(uow.repo_session).get_by_id(j_miss.id)
        assert row_miss is not None
        assert row_miss.status == "failed"
        assert row_miss.dispatched_at is None
        assert row_miss.lease_token is None
        assert row_miss.last_error is not None
        assert "OUTBOX_DISPATCHER_MISSING" in row_miss.last_error
        assert row_otp is not None and row_otp.status == "failed" and row_otp.attempts == 1
        assert j_miss_row is not None
        assert j_miss_row.last_error_code == "OUTBOX_DISPATCHER_MISSING"

    # 2. Partial batch failure: ev_ok1 & ev_ok2 succeed; ev_fail retries safely without secret leak
    async with AsyncUnitOfWork(factory) as uow:
        # Cancel earlier retry job cleanly to isolate batch 2
        await uow.execute(
            WorkerJob.__table__.update().values(status=WorkerJobStatus.CANCELLED.value)
        )
        uow.repo_session.add_all(
            [
                OutboxEvent(
                    id=ev_ok1_id,
                    aggregate_type="storage_object",
                    aggregate_id="asset-ok-1",
                    event_type="DocumentScanCompleted",
                    payload_json={},
                    status="pending",
                    attempts=0,
                    available_at=now - timedelta(seconds=5),
                ),
                OutboxEvent(
                    id=ev_fail_id,
                    aggregate_type="storage_object",
                    aggregate_id="asset-fail-2",
                    event_type="DocumentScanCompleted",
                    payload_json={},
                    status="pending",
                    attempts=0,
                    available_at=now - timedelta(seconds=5),
                ),
                OutboxEvent(
                    id=ev_ok2_id,
                    aggregate_type="storage_object",
                    aggregate_id="asset-ok-3",
                    event_type="DocumentScanCompleted",
                    payload_json={},
                    status="pending",
                    attempts=0,
                    available_at=now - timedelta(seconds=5),
                ),
            ]
        )
        await enqueue_worker_job(
            uow, job_type=WorkerJobType.RELAY_OUTBOX.value, max_attempts=3, now=now
        )
        await uow.commit()

    # Clear ev_missing_id from pending batch so we focus on the 3 new rows
    async with AsyncUnitOfWork(factory) as uow:
        r_m = await uow.repo_session.get(OutboxEvent, ev_missing_id)
        assert r_m is not None
        r_m.status = "dispatched"
        await uow.commit()

    async def _partial_fail_dispatcher(
        _ev_type: str, agg_id: str, _payload: dict[str, Any], _req_id: str | None
    ) -> None:
        if agg_id == "asset-fail-2":
            raise RuntimeError(
                "Webhook failed https://secret.example/hook?X-Amz-Signature=topsecret +919876543210"
            )

    w_batch = WorkerService(settings=cfg, session_factory=factory, worker_id="w-outbox-batch")
    w_batch.register_handler(
        WorkerJobType.RELAY_OUTBOX.value,
        AllowlistedOutboxRelayHandler(
            session_factory=factory, settings=cfg, dispatcher=_partial_fail_dispatcher
        ),
    )
    assert await w_batch.process_once(recover_leases=False) == 1

    async with AsyncUnitOfWork(factory) as uow:
        r1 = await uow.repo_session.get(OutboxEvent, ev_ok1_id)
        rf = await uow.repo_session.get(OutboxEvent, ev_fail_id)
        r2 = await uow.repo_session.get(OutboxEvent, ev_ok2_id)
        assert r1 is not None and r1.status == "dispatched"
        assert r2 is not None and r2.status == "dispatched"
        assert rf is not None and rf.status == "failed" and rf.attempts == 1
        assert rf.lease_token is None and rf.locked_until is None
        assert rf.last_error is not None and "topsecret" not in rf.last_error
        assert "9876543210" not in rf.last_error

    # Second failed attempt hits worker_max_attempts=2 -> transitions to 'dead_letter'
    assert await w_batch.process_once(recover_leases=False) == 1
    async with AsyncUnitOfWork(factory) as uow:
        rf2 = await uow.repo_session.get(OutboxEvent, ev_fail_id)
        assert rf2 is not None and rf2.status == "dead_letter" and rf2.attempts == 2


@pytest.mark.asyncio
async def test_f06_bounded_r2_stream_abort_and_cleanup_on_oversize_and_cancel() -> None:
    """F06: R2 get_object_stream reads bounded chunks, stops at limit+1, and closes reliably."""

    class _TrackingBody:
        def __init__(self, payload: bytes, *, chunk_cap: int = 32_768) -> None:
            self._stream = io.BytesIO(payload)
            self._chunk_cap = chunk_cap
            self.closed = False
            self.bytes_read = 0
            self.max_single_read = 0

        def read(self, amt: int = -1) -> bytes:
            req = amt if amt > 0 else len(self._stream.getvalue())
            data = self._stream.read(min(req, self._chunk_cap))
            self.bytes_read += len(data)
            self.max_single_read = max(self.max_single_read, len(data))
            return data

        def close(self) -> None:
            self.closed = True

    s3 = boto3.client(
        "s3",
        endpoint_url="https://acct.r2.cloudflarestorage.com",
        region_name="auto",
        aws_access_key_id="k",
        aws_secret_access_key="s",
    )
    stubber = Stubber(s3)
    big_payload = b"X" * 300_000  # ~300 KB
    body_oversize = _TrackingBody(big_payload, chunk_cap=16_384)
    stubber.add_response(
        "get_object", {"Body": body_oversize}, {"Bucket": "b", "Key": "private/big"}
    )

    body_cancel = _TrackingBody(b"Y" * 200_000, chunk_cap=16_384)
    stubber.add_response("get_object", {"Body": body_cancel}, {"Bucket": "b", "Key": "private/c"})

    stubber.activate()
    try:
        client = Boto3R2ObjectStorageClient(
            endpoint_url="https://acct.r2.cloudflarestorage.com",
            region_name="auto",
            access_key_id="k",
            secret_access_key="s",
            boto_client=s3,
        )
        provider = StorageClientScanPayloadProvider(client)

        # 1. Oversize aborts immediately near max_bytes + 1 without materializing 300 KB
        with pytest.raises(ScannerUnsupportedPayloadError, match="maximum byte limit") as exc_info:
            async with contextlib.aclosing(
                provider.stream_bounded(
                    bucket="b", key="private/big", max_bytes=100_000, chunk_size=32_768
                )
            ) as stream:
                async for _chunk in stream:
                    pass
        assert exc_info.value.error_code == "OVERSIZED_STREAM_PAYLOAD"
        assert body_oversize.closed is True
        assert body_oversize.bytes_read < 150_000

        # 2. Consumer cancellation / early break closes stream reliably
        async with contextlib.aclosing(
            provider.stream_bounded(
                bucket="b", key="private/c", max_bytes=250_000, chunk_size=32_768
            )
        ) as stream2:
            async for _chunk in stream2:
                break
        assert body_cancel.closed is True
    finally:
        stubber.deactivate()
