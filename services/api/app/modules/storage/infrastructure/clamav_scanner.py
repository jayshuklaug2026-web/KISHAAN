"""Private ClamAV INSTREAM TCP adapter and fail-closed disabled scanner."""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import socket
import struct
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime

from app.core.config import (
    Settings,
    assert_safe_private_ip,
    validate_private_clamav_target,
)
from app.core.logging import get_logger
from app.modules.storage.domain.malware_scanner import (
    ScannerHealthStatus,
    ScanOutcome,
    ScanResult,
    parse_clamav_version_timestamp,
    sanitize_signature_token,
)

logger = get_logger(__name__)

_DEFAULT_CHUNK_SIZE = 65_536
_MAX_VERSION_REPLY_BYTES = 512
_MAX_SCAN_REPLY_BYTES = 1024

ConnectionFactory = Callable[
    [str, int, float], Awaitable[tuple[asyncio.StreamReader, asyncio.StreamWriter]]
]


class _UnsafeClamAVTargetError(Exception):
    """Raised when CLAMAV_HOST or its resolved DNS target violates private isolation."""


class _ClamAVDNSResolutionError(Exception):
    """Raised when DNS resolution for CLAMAV_HOST fails or yields zero addresses."""


async def _iter_chunks(
    data: bytes | AsyncIterator[bytes], *, chunk_size: int = _DEFAULT_CHUNK_SIZE
) -> AsyncIterator[bytes]:
    if isinstance(data, (bytes, bytearray, memoryview)):
        raw = bytes(data)
        for offset in range(0, len(raw), chunk_size):
            yield raw[offset : offset + chunk_size]
        return

    async for part in data:
        if part:
            yield bytes(part)


async def _read_null_or_eof(
    reader: asyncio.StreamReader, *, max_bytes: int
) -> str:
    """Read bounded ASCII response from clamd terminated by NUL or EOF."""
    buf = bytearray()
    while len(buf) < max_bytes:
        chunk = await reader.read(min(256, max_bytes - len(buf)))
        if not chunk:
            break
        nul_idx = chunk.find(0)
        if nul_idx >= 0:
            buf.extend(chunk[:nul_idx])
            break
        buf.extend(chunk)
    return buf.decode("utf-8", errors="replace").strip()


async def _close_async_stream(stream: AsyncIterator[bytes]) -> None:
    aclose_fn = getattr(stream, "aclose", None)
    if callable(aclose_fn):
        with contextlib.suppress(Exception):
            await aclose_fn()


async def _close_writer(writer: asyncio.StreamWriter | None) -> None:
    if writer is None:
        return
    with contextlib.suppress(Exception):
        writer.close()
        await writer.wait_closed()


class DisabledMalwareScanner:
    """Fail-closed scanner returned when ClamAV is disabled or host is unconfigured."""

    async def check_health(
        self,
        *,
        now: datetime,
        max_signature_age_hours: int,
    ) -> ScannerHealthStatus:
        _ = (now, max_signature_age_hours)
        return ScannerHealthStatus(
            reachable=False,
            engine_version="disabled",
            signature_date=None,
            freshness_ok=False,
            detail_code="AV_SCANNER_DISABLED",
        )

    async def scan_stream(
        self,
        data: bytes | AsyncIterator[bytes],
        *,
        declared_size: int,
        max_size_bytes: int,
        content_type: str,
        now: datetime | None = None,
    ) -> ScanResult:
        _ = (data, declared_size, max_size_bytes, content_type, now)
        logger.warning("malware_scan_rejected_disabled", outcome=ScanOutcome.UNAVAILABLE.value)
        return ScanResult(
            outcome=ScanOutcome.UNAVAILABLE,
            engine="disabled",
            freshness_ok=False,
            bytes_scanned=0,
            error_code="AV_SCANNER_DISABLED",
        )


class ClamAVInstreamScanner:
    """Private TCP `clamd` INSTREAM client enforcing bounds, timeouts, and freshness."""

    def __init__(
        self,
        *,
        host: str,
        port: int = 3310,
        connect_timeout_seconds: float = 3.0,
        scan_timeout_seconds: float = 30.0,
        max_concurrency: int = 2,
        max_signature_age_hours: int = 72,
        chunk_size: int = _DEFAULT_CHUNK_SIZE,
        connection_factory: ConnectionFactory | None = None,
    ) -> None:
        self._host = validate_private_clamav_target(host, allow_empty=False)
        self._port = port
        self._connect_timeout_seconds = connect_timeout_seconds
        self._scan_timeout_seconds = scan_timeout_seconds
        self._max_signature_age_hours = max_signature_age_hours
        self._chunk_size = max(1024, chunk_size)
        self._semaphore = asyncio.Semaphore(max(1, max_concurrency))
        self._connection_factory = connection_factory

    async def _resolve_pinned_targets(self) -> list[tuple[int, str]]:
        """Validate host syntax and resolve/verify all private IP endpoints before connect."""
        try:
            validated_host = validate_private_clamav_target(self._host, allow_empty=False)
        except ValueError as exc:
            raise _UnsafeClamAVTargetError(str(exc)) from None

        try:
            ip_obj = ipaddress.ip_address(validated_host)
        except ValueError:
            ip_obj = None

        if ip_obj is not None:
            try:
                assert_safe_private_ip(ip_obj)
            except ValueError as exc:
                raise _UnsafeClamAVTargetError(str(exc)) from None
            family = socket.AF_INET6 if ip_obj.version == 6 else socket.AF_INET
            return [(family, str(ip_obj))]

        loop = asyncio.get_running_loop()
        try:
            addrinfo = await asyncio.wait_for(
                loop.getaddrinfo(
                    validated_host,
                    self._port,
                    family=socket.AF_UNSPEC,
                    type=socket.SOCK_STREAM,
                    proto=socket.IPPROTO_TCP,
                ),
                timeout=self._connect_timeout_seconds,
            )
        except TimeoutError:
            raise
        except OSError:
            raise _ClamAVDNSResolutionError("DNS resolution failed for CLAMAV_HOST.") from None

        if not addrinfo:
            raise _ClamAVDNSResolutionError("DNS resolution returned zero targets.")

        validated_targets: list[tuple[int, str]] = []
        seen: set[tuple[int, str]] = set()
        for family, _socktype, _proto, _canonname, sockaddr in addrinfo:
            raw_addr = str(sockaddr[0])
            if "%" in raw_addr:
                raise _UnsafeClamAVTargetError(
                    "IPv6 zone-scoped link-local destinations are prohibited."
                )
            try:
                resolved_ip = ipaddress.ip_address(raw_addr)
                assert_safe_private_ip(resolved_ip)
            except ValueError as exc:
                raise _UnsafeClamAVTargetError(str(exc)) from None
            entry = (int(family), str(resolved_ip))
            if entry not in seen:
                seen.add(entry)
                validated_targets.append(entry)
        return validated_targets

    async def _open_private_connection(
        self,
    ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        if self._connection_factory is not None:
            return await self._connection_factory(
                self._host, self._port, self._connect_timeout_seconds
            )

        targets = await self._resolve_pinned_targets()
        last_os_error: OSError | None = None
        for family, pinned_ip in targets:
            try:
                return await asyncio.wait_for(
                    asyncio.open_connection(pinned_ip, self._port, family=family),
                    timeout=self._connect_timeout_seconds,
                )
            except TimeoutError:
                raise
            except OSError as exc:
                last_os_error = exc
        if last_os_error is not None:
            raise last_os_error
        raise _ClamAVDNSResolutionError("No valid ClamAV target could be reached.")

    async def check_health(
        self,
        *,
        now: datetime,
        max_signature_age_hours: int | None = None,
    ) -> ScannerHealthStatus:
        """Query `zVERSION\\0` over private TCP and fail closed on missing/stale signatures."""
        age_limit = (
            max_signature_age_hours
            if max_signature_age_hours is not None
            else self._max_signature_age_hours
        )
        writer: asyncio.StreamWriter | None = None
        try:
            reader, active_writer = await self._open_private_connection()
            writer = active_writer
            active_writer.write(b"zVERSION\x00")
            await asyncio.wait_for(active_writer.drain(), timeout=self._connect_timeout_seconds)
            raw_reply = await asyncio.wait_for(
                _read_null_or_eof(reader, max_bytes=_MAX_VERSION_REPLY_BYTES),
                timeout=self._connect_timeout_seconds,
            )
        except _UnsafeClamAVTargetError:
            logger.error("clamav_unsafe_target_rejected")
            return ScannerHealthStatus(
                reachable=False,
                engine_version=None,
                signature_date=None,
                freshness_ok=False,
                detail_code="AV_UNSAFE_HOST",
            )
        except _ClamAVDNSResolutionError:
            logger.warning("clamav_dns_resolution_failed")
            return ScannerHealthStatus(
                reachable=False,
                engine_version=None,
                signature_date=None,
                freshness_ok=False,
                detail_code="AV_DNS_RESOLUTION_FAILED",
            )
        except TimeoutError:
            logger.warning("clamav_health_timeout")
            return ScannerHealthStatus(
                reachable=False,
                engine_version=None,
                signature_date=None,
                freshness_ok=False,
                detail_code="AV_HEALTH_TIMEOUT",
            )
        except OSError as exc:
            logger.warning("clamav_health_unreachable", error_type=type(exc).__name__)
            return ScannerHealthStatus(
                reachable=False,
                engine_version=None,
                signature_date=None,
                freshness_ok=False,
                detail_code="AV_UNREACHABLE",
            )
        finally:
            await _close_writer(writer)

        engine_version, sig_dt, freshness_ok, detail_code = parse_clamav_version_timestamp(
            raw_reply,
            now=now,
            max_signature_age_hours=age_limit,
        )
        if not freshness_ok:
            logger.warning(
                "clamav_signature_check_failed",
                engine_version=engine_version,
                detail_code=detail_code,
            )
        return ScannerHealthStatus(
            reachable=True,
            engine_version=engine_version,
            signature_date=sig_dt,
            freshness_ok=freshness_ok,
            detail_code=detail_code,
        )

    async def scan_stream(
        self,
        data: bytes | AsyncIterator[bytes],
        *,
        declared_size: int,
        max_size_bytes: int,
        content_type: str,
        now: datetime | None = None,
    ) -> ScanResult:
        """Stream bytes via bounded TCP `zINSTREAM` after verifying signature freshness."""
        ts = now if now is not None else datetime.now(UTC)
        if max_size_bytes <= 0 or declared_size <= 0 or declared_size > max_size_bytes:
            return ScanResult(
                outcome=ScanOutcome.UNSUPPORTED,
                engine="clamav",
                freshness_ok=False,
                bytes_scanned=0,
                error_code="PAYLOAD_SIZE_OUT_OF_BOUNDS",
            )
        if isinstance(data, (bytes, bytearray, memoryview)) and len(data) > max_size_bytes:
            return ScanResult(
                outcome=ScanOutcome.UNSUPPORTED,
                engine="clamav",
                freshness_ok=False,
                bytes_scanned=0,
                error_code="PAYLOAD_SIZE_OUT_OF_BOUNDS",
            )

        async with self._semaphore:
            health = await self.check_health(
                now=ts,
                max_signature_age_hours=self._max_signature_age_hours,
            )
            engine_name = health.engine_version or "clamav"
            if not health.reachable or not health.freshness_ok:
                return ScanResult(
                    outcome=ScanOutcome.UNAVAILABLE,
                    engine=engine_name,
                    signature_date=health.signature_date,
                    freshness_ok=False,
                    bytes_scanned=0,
                    error_code=health.detail_code,
                )

            try:
                return await asyncio.wait_for(
                    self._execute_instream(
                        data=data,
                        max_size_bytes=max_size_bytes,
                        content_type=content_type,
                        engine_name=engine_name,
                        signature_date=health.signature_date,
                    ),
                    timeout=self._scan_timeout_seconds,
                )
            except TimeoutError:
                logger.warning(
                    "clamav_scan_timeout",
                    engine=engine_name,
                    content_type=content_type,
                    timeout_seconds=self._scan_timeout_seconds,
                )
                return ScanResult(
                    outcome=ScanOutcome.TIMEOUT,
                    engine=engine_name,
                    signature_date=health.signature_date,
                    freshness_ok=True,
                    bytes_scanned=0,
                    error_code="AV_SCAN_TIMEOUT",
                )

    async def _execute_instream(
        self,
        *,
        data: bytes | AsyncIterator[bytes],
        max_size_bytes: int,
        content_type: str,
        engine_name: str,
        signature_date: datetime | None,
    ) -> ScanResult:
        writer: asyncio.StreamWriter | None = None
        bytes_scanned = 0
        chunk_stream: AsyncIterator[bytes] | None = None
        try:
            reader, active_writer = await self._open_private_connection()
            writer = active_writer
            active_writer.write(b"zINSTREAM\x00")
            chunk_stream = _iter_chunks(data, chunk_size=self._chunk_size)
            async for chunk in chunk_stream:
                if bytes_scanned + len(chunk) > max_size_bytes:
                    return ScanResult(
                        outcome=ScanOutcome.UNSUPPORTED,
                        engine=engine_name,
                        signature_date=signature_date,
                        freshness_ok=True,
                        bytes_scanned=bytes_scanned,
                        error_code="STREAM_SIZE_LIMIT_EXCEEDED",
                    )
                active_writer.write(struct.pack("!I", len(chunk)))
                active_writer.write(chunk)
                bytes_scanned += len(chunk)
                await active_writer.drain()

            if bytes_scanned <= 0:
                return ScanResult(
                    outcome=ScanOutcome.UNSUPPORTED,
                    engine=engine_name,
                    signature_date=signature_date,
                    freshness_ok=True,
                    bytes_scanned=0,
                    error_code="EMPTY_STREAM_PAYLOAD",
                )

            active_writer.write(b"\x00\x00\x00\x00")
            await active_writer.drain()
            reply = await _read_null_or_eof(reader, max_bytes=_MAX_SCAN_REPLY_BYTES)
        except _UnsafeClamAVTargetError:
            return ScanResult(
                outcome=ScanOutcome.UNAVAILABLE,
                engine=engine_name,
                signature_date=signature_date,
                freshness_ok=False,
                bytes_scanned=bytes_scanned,
                error_code="AV_UNSAFE_HOST",
            )
        except _ClamAVDNSResolutionError:
            return ScanResult(
                outcome=ScanOutcome.UNAVAILABLE,
                engine=engine_name,
                signature_date=signature_date,
                freshness_ok=False,
                bytes_scanned=bytes_scanned,
                error_code="AV_DNS_RESOLUTION_FAILED",
            )
        except TimeoutError:
            return ScanResult(
                outcome=ScanOutcome.TIMEOUT,
                engine=engine_name,
                signature_date=signature_date,
                freshness_ok=True,
                bytes_scanned=bytes_scanned,
                error_code="AV_SCAN_TIMEOUT",
            )
        except OSError as exc:
            logger.warning("clamav_instream_io_error", error_type=type(exc).__name__)
            return ScanResult(
                outcome=ScanOutcome.UNAVAILABLE,
                engine=engine_name,
                signature_date=signature_date,
                freshness_ok=True,
                bytes_scanned=bytes_scanned,
                error_code="AV_UNREACHABLE",
            )
        finally:
            if chunk_stream is not None:
                await _close_async_stream(chunk_stream)
            await _close_writer(writer)

        return self._classify_reply(
            reply=reply,
            content_type=content_type,
            engine_name=engine_name,
            signature_date=signature_date,
            bytes_scanned=bytes_scanned,
        )

    def _classify_reply(
        self,
        *,
        reply: str,
        content_type: str,
        engine_name: str,
        signature_date: datetime | None,
        bytes_scanned: int,
    ) -> ScanResult:
        if not reply:
            return ScanResult(
                outcome=ScanOutcome.ERROR,
                engine=engine_name,
                signature_date=signature_date,
                freshness_ok=True,
                bytes_scanned=bytes_scanned,
                error_code="AV_EMPTY_REPLY",
            )

        normalized = reply.strip()
        if normalized == "stream: OK":
            logger.info(
                "clamav_scan_completed",
                outcome=ScanOutcome.CLEAN.value,
                engine=engine_name,
                content_type=content_type,
                bytes_scanned=bytes_scanned,
            )
            return ScanResult(
                outcome=ScanOutcome.CLEAN,
                engine=engine_name,
                signature_date=signature_date,
                freshness_ok=True,
                bytes_scanned=bytes_scanned,
            )

        if normalized.endswith("FOUND") and ":" in normalized:
            _, detail = normalized.split(":", 1)
            raw_sig = detail.removesuffix("FOUND").strip()
            sig_token = sanitize_signature_token(raw_sig)
            logger.warning(
                "clamav_scan_infected",
                outcome=ScanOutcome.INFECTED.value,
                engine=engine_name,
                content_type=content_type,
                signature_name=sig_token,
                bytes_scanned=bytes_scanned,
            )
            return ScanResult(
                outcome=ScanOutcome.INFECTED,
                engine=engine_name,
                signature_name=sig_token,
                signature_date=signature_date,
                freshness_ok=True,
                bytes_scanned=bytes_scanned,
            )

        if "size limit exceeded" in normalized.lower():
            return ScanResult(
                outcome=ScanOutcome.UNSUPPORTED,
                engine=engine_name,
                signature_date=signature_date,
                freshness_ok=True,
                bytes_scanned=bytes_scanned,
                error_code="AV_INSTREAM_SIZE_LIMIT",
            )

        logger.error(
            "clamav_scan_error_reply",
            outcome=ScanOutcome.ERROR.value,
            engine=engine_name,
            bytes_scanned=bytes_scanned,
        )
        return ScanResult(
            outcome=ScanOutcome.ERROR,
            engine=engine_name,
            signature_date=signature_date,
            freshness_ok=True,
            bytes_scanned=bytes_scanned,
            error_code="AV_SCAN_ERROR_REPLY",
        )


def build_malware_scanner(
    settings: Settings,
) -> ClamAVInstreamScanner | DisabledMalwareScanner:
    """Return configured private ClamAV adapter or fail-closed DisabledMalwareScanner."""
    host = settings.clamav_host.strip()
    if not settings.clamav_enabled or not host:
        return DisabledMalwareScanner()

    return ClamAVInstreamScanner(
        host=host,
        port=settings.clamav_port,
        connect_timeout_seconds=settings.clamav_connect_timeout_seconds,
        scan_timeout_seconds=settings.clamav_scan_timeout_seconds,
        max_concurrency=settings.av_scan_concurrency,
        max_signature_age_hours=settings.av_max_signature_age_hours,
    )
