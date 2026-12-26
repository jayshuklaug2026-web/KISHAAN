"""M004 worker job handlers and registration helpers for malware scanning and maintenance."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from pathlib import PurePosixPath
from typing import Any, Protocol

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.errors import DomainValidationError, ExternalServiceUnavailableError, NotFoundError
from app.core.logging import get_logger
from app.core.uow import AsyncUnitOfWork
from app.modules.notifications.infrastructure.repository import OutboxRepository
from app.modules.storage.application.service import StorageService
from app.modules.storage.domain.image_sanitizer import ImageSanitizationError, ImageSanitizer
from app.modules.storage.domain.malware_scanner import (
    MalwareScanner,
    ScannerTransientError,
    ScannerUnsupportedPayloadError,
    ScanOutcome,
)
from app.modules.storage.domain.policies import (
    CATEGORY_POLICIES,
    generate_private_dest_key,
    is_superseded_original_purge_authorized,
    make_purge_job_idempotency_key,
)
from app.modules.storage.domain.storage_client import ObjectStorageClient
from app.modules.storage.infrastructure.image_sanitizer import (
    PillowImageSanitizer,
    build_image_sanitizer,
)
from app.modules.storage.infrastructure.r2_client import (
    DisabledR2ObjectStorageClient,
    build_r2_storage_client,
)
from app.modules.storage.infrastructure.repository import (
    StorageAccessLogRepository,
    StorageRepository,
)
from app.modules.users.infrastructure.repository import UserRepository
from app.modules.worker.application.service import WorkerService
from app.modules.worker.domain.schemas import (
    ClaimedWorkerJob,
    PermanentJobFailureError,
    WorkerJobType,
    compute_retry_delay_seconds,
    sanitize_error_detail,
)
from app.modules.worker.infrastructure.repository import WorkerJobRepository

logger = get_logger(__name__)

OutboxDispatcherFn = Callable[[str, str, dict[str, Any], str | None], Awaitable[None]]


class OutboxRelayTransientError(Exception):
    """Coded non-PII transient failure raised when outbox relay fails closed."""

    def __init__(self, error_code: str, safe_summary: str) -> None:
        super().__init__(safe_summary)
        self.error_code = error_code.strip().upper()[:64] or "OUTBOX_RELAY_FAILED"
        self.safe_summary = safe_summary


class ScanPayloadProvider(Protocol):
    """Bounded chunk stream reader used by malware-scan handlers without full-memory buffering."""

    def stream_bounded(
        self, *, bucket: str, key: str, max_bytes: int, chunk_size: int = 65_536
    ) -> AsyncIterator[bytes]:
        """Stream chunks up to ``max_bytes`` and abort immediately if exceeded."""
        ...


async def _close_stream_if_possible(stream: AsyncIterator[bytes]) -> None:
    aclose_fn = getattr(stream, "aclose", None)
    if callable(aclose_fn):
        with contextlib.suppress(Exception):
            await aclose_fn()


class StorageClientScanPayloadProvider:
    """Default ScanPayloadProvider backed by ObjectStorageClient.get_object_stream."""

    def __init__(self, client: ObjectStorageClient) -> None:
        self._client = client

    async def stream_bounded(
        self, *, bucket: str, key: str, max_bytes: int, chunk_size: int = 65_536
    ) -> AsyncIterator[bytes]:
        if isinstance(self._client, DisabledR2ObjectStorageClient):
            raise ScannerTransientError(
                "STORAGE_CLIENT_DISABLED",
                "Object storage client is disabled or unconfigured.",
            )
        stream: AsyncIterator[bytes] | None = None
        try:
            stream = self._client.get_object_stream(
                bucket=bucket,
                key=key,
                max_bytes=max_bytes,
                chunk_size=chunk_size,
            )
            async for chunk in stream:
                yield chunk
        except NotFoundError:
            raise PermanentJobFailureError(
                "STORAGE_OBJECT_MISSING",
                "Target storage object was missing during malware scan.",
            ) from None
        except DomainValidationError:
            raise ScannerUnsupportedPayloadError(
                "OVERSIZED_STREAM_PAYLOAD",
                "Streamed object exceeded category maximum byte limit.",
            ) from None
        except ExternalServiceUnavailableError:
            raise ScannerTransientError(
                "STORAGE_READ_UNAVAILABLE",
                "Object storage could not be reached for malware scanning.",
            ) from None
        finally:
            if stream is not None:
                await _close_stream_if_possible(stream)

    async def read_bounded(
        self, *, bucket: str, key: str, max_bytes: int
    ) -> bytes:
        """Collect bounded stream chunks for callers needing contiguous bytes <= max_bytes."""
        buf = bytearray()
        bounded_stream = self.stream_bounded(bucket=bucket, key=key, max_bytes=max_bytes)
        try:
            async for chunk in bounded_stream:
                if len(buf) + len(chunk) > max_bytes:
                    raise ScannerUnsupportedPayloadError(
                        "OVERSIZED_STREAM_PAYLOAD",
                        "Streamed object exceeded category maximum byte limit.",
                    )
                buf.extend(chunk)
        finally:
            await _close_stream_if_possible(bounded_stream)
        return bytes(buf)


class ImageSanitizeTransientError(Exception):
    """Coded non-PII retryable error raised on image sanitization timeouts."""

    def __init__(self, error_code: str, safe_summary: str) -> None:
        super().__init__(safe_summary)
        self.error_code = error_code.strip().upper()[:64] or "IMAGE_SANITIZE_TRANSIENT"
        self.safe_summary = safe_summary


_IMAGE_CATEGORIES: frozenset[str] = frozenset({"farmer_profile_image", "crop_farm_photo"})


def _is_image_payload(*, content_type: str, category: str) -> bool:
    return content_type.strip().lower().startswith("image/") or category in _IMAGE_CATEGORIES


async def _read_bounded_stream(stream: AsyncIterator[bytes], *, max_bytes: int) -> bytes:
    """Materialize strictly bounded <=max_bytes stream payload with deterministic close."""
    buf = bytearray()
    try:
        async for chunk in stream:
            if len(buf) + len(chunk) > max_bytes:
                raise ScannerUnsupportedPayloadError(
                    "OVERSIZED_STREAM_PAYLOAD",
                    "Streamed object exceeded category maximum byte limit.",
                )
            buf.extend(chunk)
    finally:
        await _close_stream_if_possible(stream)
    return bytes(buf)


class ScanAssetHandler:
    """Malware scanning and Pillow image-sanitization handler with fenced CAS & durable purge."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        scanner: MalwareScanner,
        payload_provider: ScanPayloadProvider,
        storage_client: ObjectStorageClient | None = None,
        image_sanitizer: ImageSanitizer | None = None,
        image_sanitizer_enabled: bool = True,
        max_purge_attempts: int = 5,
        dpo_retention_policy_approved: bool = False,
        dpo_formal_authorization_verified: bool = False,
        lease_safety_delay_seconds: int = 120,
    ) -> None:
        self._session_factory = session_factory
        self._scanner = scanner
        self._payload_provider = payload_provider
        self._storage_client = storage_client
        self._image_sanitizer_enabled = image_sanitizer_enabled
        self._image_sanitizer: ImageSanitizer | None = (
            image_sanitizer
            if image_sanitizer is not None
            else (PillowImageSanitizer() if image_sanitizer_enabled else None)
        )
        self._max_purge_attempts = max(1, max_purge_attempts)
        self._dpo_retention_policy_approved = dpo_retention_policy_approved
        self._dpo_formal_authorization_verified = dpo_formal_authorization_verified
        self._superseded_original_purge_authorized = bool(
            dpo_retention_policy_approved and dpo_formal_authorization_verified
        )
        self._lease_safety_delay_seconds = max(30, lease_safety_delay_seconds)

    async def handle(self, job: ClaimedWorkerJob) -> None:
        raw_asset_id = job.payload_json.get("asset_id")
        try:
            asset_id = uuid.UUID(str(raw_asset_id))
        except (ValueError, TypeError):
            raise PermanentJobFailureError(
                "INVALID_SCAN_PAYLOAD",
                "Worker scan job payload is missing a valid asset_id UUID.",
            ) from None

        async with AsyncUnitOfWork(self._session_factory) as uow:
            storage_repo = StorageRepository(uow.repo_session)
            asset = await storage_repo.get_by_id(asset_id)
            if asset is None or asset.deleted_at is not None or asset.upload_status == "deleted":
                logger.info(
                    "worker_scan_skipped_deleted",
                    job_id=str(job.id),
                    asset_id=str(asset_id),
                    request_id=job.request_id,
                )
                return
            if asset.owner_access_revoked:
                logger.info(
                    "worker_scan_skipped_revoked",
                    job_id=str(job.id),
                    asset_id=str(asset_id),
                    request_id=job.request_id,
                )
                return
            if asset.upload_status != "verified":
                raise PermanentJobFailureError(
                    "ASSET_NOT_VERIFIED",
                    "Storage asset upload_status is not verified for malware scanning.",
                )
            if asset.scan_status == "infected" or asset.verification_status == "quarantined":
                return

            category = asset.category
            content_type = asset.detected_content_type or asset.declared_content_type
            is_image = _is_image_payload(content_type=content_type, category=category)
            if asset.scan_status == "clean" and (not is_image or asset.metadata_stripped):
                return

            bucket = asset.bucket_identifier
            pre_sanitized_key = asset.object_key
            owner_user_id = asset.owner_user_id
            declared_size = asset.file_size_bytes or asset.declared_size_bytes
            expected_sha256 = asset.sha256_checksum
            expected_etag = asset.etag

        policy = CATEGORY_POLICIES.get(category)
        if policy is None:
            await self._mark_failed_if_verified(
                asset_id=asset_id, scan_engine="policy", job_id=job.id
            )
            raise PermanentJobFailureError(
                "UNSUPPORTED_ASSET_CATEGORY",
                "Storage asset category is outside active scan policies.",
            )

        if declared_size <= 0 or declared_size > policy.max_size_bytes:
            await self._mark_failed_if_verified(
                asset_id=asset_id, scan_engine="policy", job_id=job.id
            )
            raise ScannerUnsupportedPayloadError(
                "OVERSIZED_STORAGE_ASSET",
                "Storage asset size exceeds category scan limit.",
            )

        now = datetime.now(UTC)
        payload_stream = self._payload_provider.stream_bounded(
            bucket=bucket,
            key=pre_sanitized_key,
            max_bytes=policy.max_size_bytes,
        )
        try:
            result = await self._scanner.scan_stream(
                payload_stream,
                declared_size=declared_size,
                max_size_bytes=policy.max_size_bytes,
                content_type=content_type,
                now=now,
            )
        except (ScannerUnsupportedPayloadError, PermanentJobFailureError):
            await self._mark_failed_if_verified(
                asset_id=asset_id, scan_engine="storage_read", job_id=job.id
            )
            raise
        except ScannerTransientError:
            if job.attempts >= job.max_attempts:
                await self._mark_failed_if_verified(
                    asset_id=asset_id, scan_engine="storage_read", job_id=job.id
                )
            raise
        finally:
            await _close_stream_if_possible(payload_stream)

        if result.outcome == ScanOutcome.INFECTED:
            async with AsyncUnitOfWork(self._session_factory) as uow:
                storage_repo = StorageRepository(uow.repo_session)
                user_repo = UserRepository(uow.repo_session)
                log_repo = StorageAccessLogRepository(uow.repo_session)
                won = await storage_repo.cas_mark_scan_infected(
                    asset_id=asset_id,
                    scan_engine=result.engine,
                    scan_job_id=job.id,
                    now=now,
                )
                if won:
                    await user_repo.clear_avatar_reference(
                        user_id=owner_user_id, asset_id=asset_id
                    )
                    await log_repo.record(
                        asset_id=asset_id,
                        actor_user_id=None,
                        action="quarantined",
                        outcome="succeeded",
                        request_id=job.request_id,
                        detail={
                            "scan_engine": result.engine,
                            "signature": result.signature_name,
                            "job_id": str(job.id),
                        },
                    )
                await uow.commit()
            logger.warning(
                "worker_asset_quarantined_infected",
                job_id=str(job.id),
                asset_id=str(asset_id),
                request_id=job.request_id,
                scan_engine=result.engine,
                signature=result.signature_name,
                cas_won=won,
            )
            return

        if result.outcome == ScanOutcome.UNSUPPORTED:
            await self._mark_failed_if_verified(
                asset_id=asset_id, scan_engine=result.engine, job_id=job.id
            )
            raise ScannerUnsupportedPayloadError(
                result.error_code or "SCAN_UNSUPPORTED_PAYLOAD",
                "Uploaded asset cannot be processed by malware scanner.",
            )

        if not result.is_verified_clean:
            if job.attempts >= job.max_attempts:
                await self._mark_failed_if_verified(
                    asset_id=asset_id, scan_engine=result.engine, job_id=job.id
                )
            raise ScannerTransientError(
                result.error_code or f"SCAN_{result.outcome.value.upper()}",
                "Malware scan failed closed; asset remains inaccessible pending healthy scan.",
            )

        if not is_image:
            async with AsyncUnitOfWork(self._session_factory) as uow:
                storage_repo = StorageRepository(uow.repo_session)
                won = await storage_repo.cas_mark_scan_clean(
                    asset_id=asset_id,
                    scan_engine=result.engine,
                    scan_job_id=job.id,
                    now=now,
                    expected_etag=expected_etag,
                )
                await uow.commit()

            logger.info(
                "worker_asset_scan_clean",
                job_id=str(job.id),
                asset_id=str(asset_id),
                request_id=job.request_id,
                scan_engine=result.engine,
                cas_won=won,
            )
            return

        if not self._image_sanitizer_enabled or self._image_sanitizer is None:
            if job.attempts >= job.max_attempts:
                await self._mark_failed_if_verified(
                    asset_id=asset_id, scan_engine=result.engine, job_id=job.id
                )
            raise ScannerTransientError(
                "IMAGE_SANITIZER_PENDING",
                "Image sanitization pipeline required before marking image clean.",
            )

        if not await self._is_asset_eligible_for_sanitization(
            asset_id=asset_id, expected_etag=expected_etag
        ):
            logger.info(
                "worker_image_aborted_before_sanitize",
                job_id=str(job.id),
                asset_id=str(asset_id),
                request_id=job.request_id,
            )
            return

        image_stream = self._payload_provider.stream_bounded(
            bucket=bucket,
            key=pre_sanitized_key,
            max_bytes=policy.max_size_bytes,
        )
        try:
            raw_bytes = await _read_bounded_stream(image_stream, max_bytes=policy.max_size_bytes)
        except (ScannerUnsupportedPayloadError, PermanentJobFailureError):
            await self._mark_failed_if_verified(
                asset_id=asset_id, scan_engine="storage_read", job_id=job.id
            )
            raise
        except ScannerTransientError:
            if job.attempts >= job.max_attempts:
                await self._mark_failed_if_verified(
                    asset_id=asset_id, scan_engine="storage_read", job_id=job.id
                )
            raise

        if not raw_bytes:
            await self._mark_failed_if_verified(
                asset_id=asset_id, scan_engine="pillow", job_id=job.id
            )
            raise PermanentJobFailureError(
                "EMPTY_IMAGE_PAYLOAD",
                "Image payload read from storage was empty.",
            )

        if expected_sha256 is not None and hashlib.sha256(raw_bytes).hexdigest() != expected_sha256:
            del raw_bytes
            await self._mark_failed_if_verified(
                asset_id=asset_id, scan_engine="pillow", job_id=job.id
            )
            raise PermanentJobFailureError(
                "IMAGE_INTEGRITY_MISMATCH",
                "Stored image checksum changed unexpectedly prior to sanitization.",
            )

        try:
            sanitized = await self._image_sanitizer.sanitize(
                raw_bytes,
                expected_content_type=content_type,
                max_size_bytes=policy.max_size_bytes,
            )
        except ImageSanitizationError as exc:
            if exc.permanent:
                await self._mark_failed_if_verified(
                    asset_id=asset_id, scan_engine="pillow", job_id=job.id
                )
                raise PermanentJobFailureError(exc.error_code, exc.safe_summary) from None
            if job.attempts >= job.max_attempts:
                await self._mark_failed_if_verified(
                    asset_id=asset_id, scan_engine="pillow", job_id=job.id
                )
            raise ImageSanitizeTransientError(exc.error_code, exc.safe_summary) from None
        finally:
            del raw_bytes

        if not sanitized.verified_clean_metadata:
            await self._mark_failed_if_verified(
                asset_id=asset_id, scan_engine="pillow", job_id=job.id
            )
            raise PermanentJobFailureError(
                "IMAGE_METADATA_VERIFICATION_FAILED",
                "Sanitized image output was not verified clean of metadata.",
            )

        if not await self._is_asset_eligible_for_sanitization(
            asset_id=asset_id, expected_etag=expected_etag
        ):
            del sanitized
            logger.info(
                "worker_image_aborted_before_put",
                job_id=str(job.id),
                asset_id=str(asset_id),
                request_id=job.request_id,
            )
            return

        if self._storage_client is None or isinstance(
            self._storage_client, DisabledR2ObjectStorageClient
        ):
            del sanitized
            if job.attempts >= job.max_attempts:
                await self._mark_failed_if_verified(
                    asset_id=asset_id, scan_engine=result.engine, job_id=job.id
                )
            raise ScannerTransientError(
                "STORAGE_CLIENT_DISABLED",
                "Object storage client is disabled or unconfigured for sanitized write.",
            )

        dest_base = generate_private_dest_key(
            category=category, now=now, asset_id=asset_id, lease_token=job.lease_token
        )
        sanitized_key = f"{dest_base}-clean"
        sanitized_purge_idemp = make_purge_job_idempotency_key(bucket, sanitized_key)
        safety_payload: dict[str, Any] = {
            "bucket": bucket,
            "object_key": sanitized_key,
            "asset_id": str(asset_id),
            "reason": "aborted_sanitized_cleanup",
        }
        # Pre-register delayed durable cleanup BEFORE put_object so crashes/kills never leak R2 keys
        async with AsyncUnitOfWork(self._session_factory) as uow:
            worker_repo = WorkerJobRepository(uow.repo_session)
            await worker_repo.enqueue_job(
                job_type=WorkerJobType.PURGE_R2_OBJECT.value,
                payload=safety_payload,
                idempotency_key=sanitized_purge_idemp,
                max_attempts=self._max_purge_attempts,
                available_at=now + timedelta(seconds=self._lease_safety_delay_seconds),
                request_id=job.request_id,
                now=now,
                on_conflict="return_existing",
            )
            await uow.commit()

        try:
            put_meta = await self._storage_client.put_object(
                bucket=bucket,
                key=sanitized_key,
                source_key=pre_sanitized_key,
                data=sanitized.data,
                content_type=sanitized.content_type,
                checksum_sha256_b64=sanitized.sha256_b64,
            )
        except (DomainValidationError, ExternalServiceUnavailableError):
            await self._cleanup_orphaned_sanitized_key(
                bucket=bucket,
                sanitized_key=sanitized_key,
                sanitized_purge_idemp=sanitized_purge_idemp,
                asset_id=asset_id,
                request_id=job.request_id,
            )
            if job.attempts >= job.max_attempts:
                await self._mark_failed_if_verified(
                    asset_id=asset_id, scan_engine=result.engine, job_id=job.id
                )
            raise ScannerTransientError(
                "STORAGE_WRITE_UNAVAILABLE",
                "Could not persist sanitized image to private storage.",
            ) from None
        except BaseException:
            await self._cleanup_orphaned_sanitized_key(
                bucket=bucket,
                sanitized_key=sanitized_key,
                sanitized_purge_idemp=sanitized_purge_idemp,
                asset_id=asset_id,
                request_id=job.request_id,
            )
            raise

        sanitized_sha256 = sanitized.sha256_hex
        sanitized_size = put_meta.content_length
        sanitized_etag = put_meta.etag
        del sanitized

        uow_committed = False
        won = False
        original_held = False
        purge_target_key: str | None = None
        purge_idemp: str | None = None
        try:
            async with AsyncUnitOfWork(self._session_factory) as uow:
                storage_repo = StorageRepository(uow.repo_session)
                worker_repo = WorkerJobRepository(uow.repo_session)
                won = await storage_repo.cas_mark_image_clean_and_sanitized(
                    asset_id=asset_id,
                    sanitized_key=sanitized_key,
                    file_size_bytes=sanitized_size,
                    sha256_checksum=sanitized_sha256,
                    etag=sanitized_etag,
                    expected_etag=expected_etag,
                    scan_engine=result.engine,
                    scan_job_id=job.id,
                    now=now,
                )
                if won:
                    # Cancel pre-put sanitized safety net atomically inside winning commit
                    await worker_repo.cancel_by_idempotency_key(
                        idempotency_key=sanitized_purge_idemp,
                        now=now,
                    )
                    asset_after = await storage_repo.get_by_id(asset_id)
                    ret_until = asset_after.retention_until if asset_after is not None else None
                    if ret_until is not None and ret_until.tzinfo is None:
                        ret_until = ret_until.replace(tzinfo=UTC)
                    original_held = bool(
                        asset_after is not None
                        and (
                            asset_after.legal_hold
                            or (ret_until is not None and ret_until > now)
                        )
                    )
                    if self._superseded_original_purge_authorized and not original_held:
                        purge_target_key = pre_sanitized_key
                        purge_idemp = make_purge_job_idempotency_key(bucket, pre_sanitized_key)
                        await worker_repo.enqueue_job(
                            job_type=WorkerJobType.PURGE_R2_OBJECT.value,
                            payload={
                                "bucket": bucket,
                                "object_key": pre_sanitized_key,
                                "asset_id": str(asset_id),
                                "reason": "superseded_original",
                            },
                            idempotency_key=purge_idemp,
                            max_attempts=self._max_purge_attempts,
                            request_id=job.request_id,
                            now=now,
                            on_conflict="return_existing",
                        )
                else:
                    purge_target_key = sanitized_key
                    purge_idemp = sanitized_purge_idemp
                    lost_payload: dict[str, Any] = {
                        "bucket": bucket,
                        "object_key": sanitized_key,
                        "asset_id": str(asset_id),
                        "reason": "cas_lost_unused_sanitized",
                    }
                    rescheduled = await worker_repo.reschedule_queued_now_by_idempotency_key(
                        idempotency_key=sanitized_purge_idemp,
                        now=now,
                        payload=lost_payload,
                    )
                    if not rescheduled:
                        await worker_repo.enqueue_job(
                            job_type=WorkerJobType.PURGE_R2_OBJECT.value,
                            payload=lost_payload,
                            idempotency_key=sanitized_purge_idemp,
                            max_attempts=self._max_purge_attempts,
                            request_id=job.request_id,
                            now=now,
                            on_conflict="return_existing",
                        )
                await uow.commit()
                uow_committed = True
        except BaseException:
            if not uow_committed:
                await self._cleanup_orphaned_sanitized_key(
                    bucket=bucket,
                    sanitized_key=sanitized_key,
                    sanitized_purge_idemp=sanitized_purge_idemp,
                    asset_id=asset_id,
                    request_id=job.request_id,
                )
            raise

        if purge_target_key is not None and purge_idemp is not None:
            await self._best_effort_immediate_purge(
                bucket=bucket,
                object_key=purge_target_key,
                purge_idemp=purge_idemp,
                asset_id=asset_id,
            )
        elif won:
            logger.info(
                "worker_original_purge_gated",
                job_id=str(job.id),
                asset_id=str(asset_id),
                request_id=job.request_id,
                dpo_approved=self._dpo_retention_policy_approved,
                dpo_verified=self._dpo_formal_authorization_verified,
                held=original_held,
            )

        logger.info(
            "worker_image_sanitized_and_verified" if won else "worker_image_cas_lost_purged",
            job_id=str(job.id),
            asset_id=str(asset_id),
            request_id=job.request_id,
            scan_engine=result.engine,
            cas_won=won,
            size_bytes=sanitized_size,
        )

    async def _is_asset_eligible_for_sanitization(
        self, *, asset_id: uuid.UUID, expected_etag: str | None
    ) -> bool:
        async with AsyncUnitOfWork(self._session_factory) as uow:
            repo = StorageRepository(uow.repo_session)
            current = await repo.get_by_id(asset_id)
            if (
                current is None
                or current.deleted_at is not None
                or current.upload_status != "verified"
                or current.owner_access_revoked
                or current.verification_status == "quarantined"
                or current.scan_status not in {"pending", "not_scanned"}
            ):
                return False
            return not (expected_etag is not None and current.etag != expected_etag)

    async def _cleanup_orphaned_sanitized_key(
        self,
        *,
        bucket: str,
        sanitized_key: str,
        sanitized_purge_idemp: str,
        asset_id: uuid.UUID,
        request_id: str | None,
    ) -> None:
        """Cancellation-shielded cleanup ensuring orphaned sanitized keys always purge durably."""

        async def _execute_cleanup() -> None:
            deleted_direct = False
            if self._storage_client is not None and not isinstance(
                self._storage_client, DisabledR2ObjectStorageClient
            ):
                with contextlib.suppress(BaseException):
                    await asyncio.wait_for(
                        self._storage_client.delete_object(bucket=bucket, key=sanitized_key),
                        timeout=2.0,
                    )
                    deleted_direct = True

            now_cleanup = datetime.now(UTC)
            with contextlib.suppress(SQLAlchemyError, TimeoutError):
                async with AsyncUnitOfWork(self._session_factory) as uow:
                    worker_repo = WorkerJobRepository(uow.repo_session)
                    if deleted_direct:
                        await worker_repo.complete_queued_by_idempotency_key(
                            idempotency_key=sanitized_purge_idemp,
                            completed_at=now_cleanup,
                        )
                    else:
                        fallback_payload: dict[str, Any] = {
                            "bucket": bucket,
                            "object_key": sanitized_key,
                            "asset_id": str(asset_id),
                            "reason": "aborted_sanitized_cleanup",
                        }
                        rescheduled = await worker_repo.reschedule_queued_now_by_idempotency_key(
                            idempotency_key=sanitized_purge_idemp,
                            now=now_cleanup,
                            payload=fallback_payload,
                        )
                        if not rescheduled:
                            await worker_repo.enqueue_job(
                                job_type=WorkerJobType.PURGE_R2_OBJECT.value,
                                payload=fallback_payload,
                                idempotency_key=sanitized_purge_idemp,
                                max_attempts=self._max_purge_attempts,
                                request_id=request_id,
                                now=now_cleanup,
                                on_conflict="return_existing",
                            )
                    await uow.commit()

        cleanup_task = asyncio.ensure_future(_execute_cleanup())
        while not cleanup_task.done():
            with contextlib.suppress(asyncio.CancelledError):
                await asyncio.shield(cleanup_task)

    async def _best_effort_immediate_purge(
        self,
        *,
        bucket: str,
        object_key: str,
        purge_idemp: str,
        asset_id: uuid.UUID,
    ) -> None:
        if self._storage_client is None or isinstance(
            self._storage_client, DisabledR2ObjectStorageClient
        ):
            return
        try:
            await self._storage_client.delete_object(bucket=bucket, key=object_key)
        except ExternalServiceUnavailableError:
            logger.warning("worker_purge_deferred_to_job", asset_id=str(asset_id))
            return

        with contextlib.suppress(SQLAlchemyError):
            async with AsyncUnitOfWork(self._session_factory) as uow:
                worker_repo = WorkerJobRepository(uow.repo_session)
                await worker_repo.complete_queued_by_idempotency_key(
                    idempotency_key=purge_idemp,
                    completed_at=datetime.now(UTC),
                )
                await uow.commit()

    async def _mark_failed_if_verified(
        self,
        *,
        asset_id: uuid.UUID,
        scan_engine: str,
        job_id: uuid.UUID,
    ) -> None:
        async with AsyncUnitOfWork(self._session_factory) as uow:
            storage_repo = StorageRepository(uow.repo_session)
            await storage_repo.cas_mark_scan_failed(
                asset_id=asset_id,
                scan_engine=scan_engine,
                scan_job_id=job_id,
                now=datetime.now(UTC),
            )
            await uow.commit()


_SCRATCH_CLEANUP_REASONS: frozenset[str] = frozenset(
    {"cas_lost_unused_sanitized", "aborted_sanitized_cleanup"}
)
_ASSET_LINKED_PURGE_REASONS: frozenset[str] = frozenset(
    {"superseded_original", "dpdp_consent_withdrawn"}
)


class PurgeR2ObjectHandler:
    """Durable, ownership- and retention-checked R2 object deletion handler."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        storage_client: ObjectStorageClient,
        dpo_retention_policy_approved: bool = False,
        dpo_formal_authorization_verified: bool = False,
    ) -> None:
        self._session_factory = session_factory
        self._storage_client = storage_client
        self._dpo_retention_policy_approved = dpo_retention_policy_approved
        self._dpo_formal_authorization_verified = dpo_formal_authorization_verified
        self._superseded_original_purge_authorized = bool(
            dpo_retention_policy_approved and dpo_formal_authorization_verified
        )

    async def handle(self, job: ClaimedWorkerJob) -> None:
        bucket = job.payload_json.get("bucket")
        object_key = job.payload_json.get("object_key")
        raw_reason = job.payload_json.get("reason")
        if raw_reason is not None and not isinstance(raw_reason, str):
            raise PermanentJobFailureError(
                "UNAPPROVED_PURGE_REASON",
                "Purge reason must be an authorized string reason code.",
            )
        reason = raw_reason if isinstance(raw_reason, str) else ""
        if (
            not isinstance(bucket, str)
            or not bucket.strip()
            or not isinstance(object_key, str)
            or not object_key.startswith(("quarantine/", "private/"))
            or ".." in PurePosixPath(object_key).parts
        ):
            raise PermanentJobFailureError(
                "INVALID_PURGE_PAYLOAD",
                "Purge job payload must reference a valid scoped storage bucket and object_key.",
            )

        raw_asset_id = job.payload_json.get("asset_id")
        asset_id: uuid.UUID | None = None
        if raw_asset_id is not None:
            if isinstance(raw_asset_id, uuid.UUID):
                asset_id = raw_asset_id
            elif (
                isinstance(raw_asset_id, str)
                and raw_asset_id != ""
                and raw_asset_id == raw_asset_id.strip()
            ):
                try:
                    asset_id = uuid.UUID(raw_asset_id)
                except ValueError:
                    raise PermanentJobFailureError(
                        "INVALID_PURGE_PAYLOAD",
                        "Purge job payload asset_id must be a valid UUID.",
                    ) from None
            else:
                raise PermanentJobFailureError(
                    "INVALID_PURGE_PAYLOAD",
                    "Purge job payload asset_id must be a valid UUID.",
                )

        if reason == "superseded_original" and not self._superseded_original_purge_authorized:
            raise PermanentJobFailureError(
                "DPO_RETENTION_APPROVAL_REQUIRED",
                "Superseded original deletion requires verified formal DPO retention approval.",
            )

        is_unused_sanitized_cleanup = reason in _SCRATCH_CLEANUP_REASONS
        if is_unused_sanitized_cleanup and not (
            object_key.startswith("private/") and object_key.endswith("-clean")
        ):
            raise PermanentJobFailureError(
                "INVALID_PURGE_PAYLOAD",
                "Unused sanitized cleanup only applies to private *-clean artifacts.",
            )

        now = datetime.now(UTC)
        async with AsyncUnitOfWork(self._session_factory) as uow:
            storage_repo = StorageRepository(uow.repo_session)
            if await storage_repo.has_active_object_reference(
                bucket=bucket, object_key=object_key
            ):
                raise PermanentJobFailureError(
                    "ACTIVE_OBJECT_PROTECTED",
                    "Refusing to delete R2 object still referenced by an active storage record.",
                )

            if not is_unused_sanitized_cleanup:
                if asset_id is not None:
                    asset_row = await storage_repo.get_by_id(asset_id)
                    if asset_row is not None:
                        # Legal hold NEVER bypassed by any purge reason (including overrides)
                        if asset_row.legal_hold:
                            raise PermanentJobFailureError(
                                "ASSET_UNDER_LEGAL_OR_RETENTION_HOLD",
                                "Refusing purge while asset holds active legal_hold.",
                            )
                        ret_until = asset_row.retention_until
                        if ret_until is not None and ret_until.tzinfo is None:
                            ret_until = ret_until.replace(tzinfo=UTC)
                        if ret_until is not None and ret_until > now:
                            raise PermanentJobFailureError(
                                "ASSET_UNDER_LEGAL_OR_RETENTION_HOLD",
                                "Refusing purge while asset holds active retention.",
                            )

                if reason not in _ASSET_LINKED_PURGE_REASONS:
                    raise PermanentJobFailureError(
                        "UNAPPROVED_PURGE_REASON",
                        "Purge reason is not authorized without separate governance specification.",
                    )

                if asset_id is None:
                    raise PermanentJobFailureError(
                        "INVALID_PURGE_PAYLOAD",
                        "Asset-linked object purge requires a valid asset_id UUID.",
                    )

        if isinstance(self._storage_client, DisabledR2ObjectStorageClient):
            raise ExternalServiceUnavailableError(
                "Object storage client is disabled or unavailable during purge."
            )

        await self._storage_client.delete_object(bucket=bucket, key=object_key)

        if asset_id is not None:
            with contextlib.suppress(SQLAlchemyError):
                async with AsyncUnitOfWork(self._session_factory) as uow:
                    storage_repo = StorageRepository(uow.repo_session)
                    asset = await storage_repo.get_by_id_for_update(asset_id)
                    if (
                        asset is not None
                        and asset.bucket_identifier == bucket
                        and asset.object_key == object_key
                        and asset.upload_status in {"deleted", "failed", "expired"}
                        and asset.r2_purge_pending
                    ):
                        asset.r2_purge_pending = False
                        asset.updated_at = datetime.now(UTC)
                        await uow.commit()

        logger.info(
            "worker_r2_object_purged",
            job_id=str(job.id),
            asset_id=str(asset_id) if asset_id is not None else None,
            request_id=job.request_id,
        )


class ReconcileStorageHandler:
    """Job handler invoking idempotent StorageService.reconcile_storage()."""

    def __init__(self, storage_service: StorageService) -> None:
        self._storage_service = storage_service

    async def handle(self, job: ClaimedWorkerJob) -> None:
        raw_limit = job.payload_json.get("batch_limit", 100)
        batch_limit = int(raw_limit) if isinstance(raw_limit, int) and raw_limit > 0 else 100
        summary = await self._storage_service.reconcile_storage(batch_limit=min(500, batch_limit))
        logger.info(
            "worker_reconcile_storage_completed",
            job_id=str(job.id),
            expired_count=summary.expired_count,
            purge_retried=summary.purge_retried,
            purge_succeeded=summary.purge_succeeded,
            purge_failed=summary.purge_failed,
        )


class AllowlistedOutboxRelayHandler:
    """Relay strictly allowlisted outbox_events, never touching Phase 3B auth SMS rows."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        dispatcher: OutboxDispatcherFn | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings
        self._dispatcher = dispatcher

    async def _release_unprocessed(
        self,
        pending: dict[uuid.UUID, tuple[uuid.UUID, int]],
        *,
        error_detail: str,
        delay_seconds: float | None = None,
    ) -> None:
        if not pending:
            return
        now = datetime.now(UTC)
        for event_id, (token, attempts) in list(pending.items()):
            delay = (
                delay_seconds
                if delay_seconds is not None
                else compute_retry_delay_seconds(
                    attempts,
                    base_seconds=self._settings.worker_retry_base_seconds,
                    max_seconds=self._settings.worker_retry_max_seconds,
                )
            )
            with contextlib.suppress(Exception):
                async with AsyncUnitOfWork(self._session_factory) as uow:
                    repo = OutboxRepository(uow.repo_session)
                    await repo.fail_or_retry_relayed_fenced(
                        event_id=event_id,
                        lease_token=token,
                        now=now,
                        error_detail=error_detail,
                        retry_delay_seconds=delay,
                        max_attempts=self._settings.worker_max_attempts,
                    )
                    await uow.commit()
            pending.pop(event_id, None)

    async def handle(self, job: ClaimedWorkerJob) -> None:
        allowlist = tuple(self._settings.outbox_relay_subscribed_event_types)
        if not allowlist:
            logger.debug(
                "worker_outbox_relay_skipped_empty_allowlist",
                job_id=str(job.id),
            )
            return

        now = datetime.now(UTC)
        claimed: list[
            tuple[uuid.UUID, uuid.UUID, int, str, str, dict[str, Any], str | None]
        ] = []
        async with AsyncUnitOfWork(self._session_factory) as uow:
            repo = OutboxRepository(uow.repo_session)
            rows = await repo.claim_allowlisted_pending(
                allowlist=allowlist,
                limit=self._settings.outbox_relay_batch_size,
                lease_seconds=self._settings.worker_lease_seconds,
                now=now,
            )
            for row, token in rows:
                claimed.append(
                    (
                        row.id,
                        token,
                        row.attempts,
                        row.event_type,
                        row.aggregate_id,
                        dict(row.payload_json),
                        row.request_id,
                    )
                )
            await uow.commit()

        unprocessed: dict[uuid.UUID, tuple[uuid.UUID, int]] = {
            eid: (tok, att) for eid, tok, att, *_ in claimed
        }

        if self._dispatcher is None:
            await self._release_unprocessed(
                unprocessed,
                error_detail="OUTBOX_DISPATCHER_MISSING: No outbox dispatcher configured.",
            )
            logger.warning(
                "worker_outbox_dispatcher_missing",
                job_id=str(job.id),
                affected_events=len(claimed),
            )
            raise OutboxRelayTransientError(
                "OUTBOX_DISPATCHER_MISSING",
                "Outbox relay dispatcher is unavailable or not configured.",
            )

        failed_count = 0
        try:
            for event_id, token, attempts, event_type, aggregate_id, payload, req_id in claimed:
                try:
                    await self._dispatcher(event_type, aggregate_id, payload, req_id)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    failed_count += 1
                    err_code, err_summary = sanitize_error_detail(exc)
                    delay = compute_retry_delay_seconds(
                        attempts,
                        base_seconds=self._settings.worker_retry_base_seconds,
                        max_seconds=self._settings.worker_retry_max_seconds,
                    )
                    async with AsyncUnitOfWork(self._session_factory) as uow:
                        repo = OutboxRepository(uow.repo_session)
                        outcome = await repo.fail_or_retry_relayed_fenced(
                            event_id=event_id,
                            lease_token=token,
                            now=datetime.now(UTC),
                            error_detail=f"{err_code}: {err_summary}"[:255],
                            retry_delay_seconds=delay,
                            max_attempts=self._settings.worker_max_attempts,
                        )
                        await uow.commit()
                    unprocessed.pop(event_id, None)
                    logger.warning(
                        "worker_outbox_event_dispatch_failed",
                        job_id=str(job.id),
                        event_id=str(event_id),
                        event_type=event_type,
                        attempt=attempts,
                        error_code=err_code,
                        outcome=outcome or "fenced_out",
                    )
                    continue

                async with AsyncUnitOfWork(self._session_factory) as uow:
                    repo = OutboxRepository(uow.repo_session)
                    won = await repo.complete_relayed_fenced(
                        event_id=event_id,
                        lease_token=token,
                        now=datetime.now(UTC),
                    )
                    await uow.commit()
                unprocessed.pop(event_id, None)
                if not won:
                    logger.warning(
                        "worker_outbox_completion_fenced",
                        job_id=str(job.id),
                        event_id=str(event_id),
                        event_type=event_type,
                    )
        except BaseException:
            await self._release_unprocessed(
                unprocessed,
                error_detail="OUTBOX_RELAY_INTERRUPTED: Worker batch aborted before dispatch.",
                delay_seconds=0.0,
            )
            raise

        if failed_count > 0:
            raise OutboxRelayTransientError(
                "OUTBOX_DISPATCH_FAILED",
                f"{failed_count} outbox event(s) failed dispatch and remain scheduled for retry.",
            )


def register_default_worker_handlers(
    worker_service: WorkerService,
    *,
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    scanner: MalwareScanner,
    storage_client: ObjectStorageClient | None = None,
    payload_provider: ScanPayloadProvider | None = None,
    image_sanitizer: ImageSanitizer | None = None,
    dispatcher: OutboxDispatcherFn | None = None,
    approved_dpo_records: frozenset[tuple[str, str]] | None = None,
) -> None:
    """Register M004-2A/2B worker handlers on an existing WorkerService instance."""
    resolved_client = (
        storage_client if storage_client is not None else build_r2_storage_client(settings)
    )
    resolved_provider = (
        payload_provider
        if payload_provider is not None
        else StorageClientScanPayloadProvider(resolved_client)
    )
    resolved_sanitizer = (
        image_sanitizer if image_sanitizer is not None else build_image_sanitizer(settings)
    )
    dpo_authorized = is_superseded_original_purge_authorized(
        technical_flag_enabled=settings.dpo_retention_policy_approved,
        approval_reference=settings.dpo_retention_approval_reference,
        approved_at_raw=settings.dpo_retention_approved_at,
        approved_by_role=settings.dpo_retention_approved_by_role,
        policy_sha256=settings.dpo_retention_policy_sha256,
        verified_records=approved_dpo_records,
    )
    storage_service = StorageService(storage_client=resolved_client)

    worker_service.register_handler(
        WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,
        ScanAssetHandler(
            session_factory=session_factory,
            scanner=scanner,
            payload_provider=resolved_provider,
            storage_client=resolved_client,
            image_sanitizer=resolved_sanitizer,
            image_sanitizer_enabled=True,
            max_purge_attempts=settings.worker_max_attempts,
            dpo_retention_policy_approved=settings.dpo_retention_policy_approved,
            dpo_formal_authorization_verified=dpo_authorized,
            lease_safety_delay_seconds=settings.worker_lease_seconds + 30,
        ),
    )
    worker_service.register_handler(
        WorkerJobType.PURGE_R2_OBJECT.value,
        PurgeR2ObjectHandler(
            session_factory=session_factory,
            storage_client=resolved_client,
            dpo_retention_policy_approved=settings.dpo_retention_policy_approved,
            dpo_formal_authorization_verified=dpo_authorized,
        ),
    )
    worker_service.register_handler(
        WorkerJobType.RECONCILE_STORAGE.value,
        ReconcileStorageHandler(storage_service),
    )
    worker_service.register_handler(
        WorkerJobType.RELAY_OUTBOX.value,
        AllowlistedOutboxRelayHandler(
            session_factory=session_factory,
            settings=settings,
            dispatcher=dispatcher,
        ),
    )
