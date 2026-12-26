"""Application service orchestrating fenced Cloudflare R2 storage workflows and DPDP rules."""

from __future__ import annotations

import contextlib
import math
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, NoReturn

from sqlalchemy.exc import SQLAlchemyError

from app.core.config import Settings, get_settings
from app.core.errors import (
    ConflictError,
    DomainValidationError,
    ExternalServiceUnavailableError,
    ForbiddenError,
    GoneError,
    NotFoundError,
)
from app.core.logging import get_logger
from app.core.uow import AsyncUnitOfWork, SqlAlchemyUnitOfWork
from app.modules.admin.domain.schemas import (
    assert_no_raw_pii_in_mapping,
    assert_no_raw_pii_in_text,
)
from app.modules.admin.infrastructure.repository import AdminAuditRepository
from app.modules.storage.domain.policies import (
    ALLOWED_UPLOAD_ROLES,
    CATEGORY_POLICIES,
    MAX_HEADER_INSPECTION_BYTES,
    MIN_REPLAY_TTL_SECONDS,
    VERIFYING_LEASE_SECONDS,
    compute_initiation_payload_hash,
    detect_magic_content_type,
    generate_private_dest_key,
    generate_quarantine_key,
    hash_idempotency_key,
    make_scan_job_idempotency_key,
    sanitize_original_filename,
    sha256_base64_to_hex,
    sha256_hex_to_base64,
    validate_category_and_upload_declaration,
    validate_sha256_hex,
)
from app.modules.storage.domain.schemas import (
    AdminStorageDeleteRequest,
    AdminStorageQuarantineRequest,
    AdminStorageQuarantineResponse,
    StorageAssetListResponse,
    StorageAssetResponse,
    StorageDownloadUrlResponse,
    StorageUploadInitiateRequest,
    StorageUploadInitiateResponse,
)
from app.modules.storage.domain.storage_client import ObjectStorageClient
from app.modules.storage.infrastructure.models import StorageObject
from app.modules.storage.infrastructure.r2_client import (
    DisabledR2ObjectStorageClient,
    build_r2_storage_client,
)
from app.modules.storage.infrastructure.rate_limiter import StorageRateLimiter
from app.modules.storage.infrastructure.repository import (
    StorageAccessLogRepository,
    StorageRepository,
)
from app.modules.users.infrastructure.repository import UserRepository
from app.modules.worker.domain.schemas import WorkerJobType
from app.modules.worker.infrastructure.repository import WorkerJobRepository

logger = get_logger(__name__)

ClockFn = Callable[[], datetime]
ClientFactory = Callable[[Settings], ObjectStorageClient]
UowFactory = Callable[[], SqlAlchemyUnitOfWork]


def _default_clock() -> datetime:
    return datetime.now(UTC)


def _has_active_retention_or_hold(asset: StorageObject, now: datetime) -> bool:
    """Return True when legal_hold or an active retention_until floor preserves the asset."""
    if asset.legal_hold:
        return True
    ret = asset.retention_until
    if ret is None:
        return False
    if ret.tzinfo is None:
        ret = ret.replace(tzinfo=UTC)
    return ret > now


_ELIGIBLE_VERIFICATION_STATUSES: frozenset[str] = frozenset(
    {"signature_verified", "admin_verified"}
)
_IMAGE_ASSET_CATEGORIES: frozenset[str] = frozenset(
    {"farmer_profile_image", "crop_farm_photo"}
)


def is_image_asset(asset: StorageObject) -> bool:
    """Return True when asset MIME type or category represents an image requiring stripping."""
    mime = (asset.detected_content_type or asset.declared_content_type or "").strip().lower()
    return mime.startswith("image/") or asset.category in _IMAGE_ASSET_CATEGORIES


def assert_asset_eligible_for_access(
    asset: StorageObject,
    *,
    conflict_on_pending: bool,
) -> None:
    """Enforce M004-0 UD-4-03 fail-closed download and avatar binding eligibility.

    Requires ``upload_status == 'verified'``, verified ``verification_status``,
    ``scan_status == 'clean'``, and ``metadata_stripped is True`` for image assets.
    """
    if asset.verification_status == "quarantined" or asset.scan_status == "infected":
        raise ForbiddenError("Quarantined or infected asset cannot be accessed.")

    if asset.upload_status != "verified":
        raise DomainValidationError("Asset is not verified for download.")

    if asset.verification_status not in _ELIGIBLE_VERIFICATION_STATUSES:
        raise DomainValidationError("Asset verification state is not eligible for access.")

    if asset.scan_status in {"not_scanned", "pending"}:
        if conflict_on_pending:
            raise ConflictError(
                "Asset security scan is pending completion and cannot be downloaded yet.",
                headers={"Retry-After": "5"},
            )
        raise DomainValidationError(
            "Asset security scan must complete cleanly before access or binding."
        )

    if asset.scan_status != "clean":
        raise DomainValidationError(
            "Asset failed security scanning or has an unknown scan state."
        )

    if is_image_asset(asset) and asset.metadata_stripped is not True:
        raise DomainValidationError(
            "Image asset must pass metadata sanitization before access or binding."
        )


def _to_asset_response(
    obj: StorageObject, *, redact_filename_for_admin: bool = False
) -> StorageAssetResponse:
    display_filename = obj.original_filename
    if redact_filename_for_admin and display_filename != "[ERASED]":
        display_filename = "[REDACTED_FOR_PRIVACY]"
    return StorageAssetResponse(
        asset_id=obj.id,
        owner_user_id=obj.owner_user_id,
        category=obj.category,
        storage_stage=obj.storage_stage,
        visibility=obj.visibility,
        original_filename=display_filename,
        declared_content_type=obj.declared_content_type,
        detected_content_type=obj.detected_content_type,
        declared_size_bytes=obj.declared_size_bytes,
        file_size_bytes=obj.file_size_bytes,
        sha256_checksum=obj.sha256_checksum,
        upload_status=obj.upload_status,
        verification_status=obj.verification_status,
        scan_status=obj.scan_status,
        metadata_stripped=bool(obj.metadata_stripped),
        legal_hold=obj.legal_hold,
        retention_until=obj.retention_until,
        uploaded_at=obj.uploaded_at,
        verified_at=obj.verified_at,
        created_at=obj.created_at,
    )


@dataclass(slots=True)
class ReconcileSummary:
    """Summary of reconciliation sweep counters."""

    expired_count: int = 0
    purge_retried: int = 0
    purge_succeeded: int = 0
    purge_failed: int = 0


class StorageService:
    """Coordinates object storage lifecycle, R2 client calls, rate limits, and UoWs."""

    def __init__(
        self,
        *,
        storage_client: ObjectStorageClient | None = None,
        client_factory: ClientFactory | None = None,
        rate_limiter: StorageRateLimiter | None = None,
        uow_factory: UowFactory | None = None,
        clock: ClockFn | None = None,
    ) -> None:
        self._injected_client = storage_client
        self._client_factory = client_factory or build_r2_storage_client
        self._rate_limiter = rate_limiter or StorageRateLimiter()
        self._uow_factory = uow_factory or AsyncUnitOfWork
        self._clock = clock or _default_clock

    def _get_client(self, settings: Settings) -> ObjectStorageClient:
        if self._injected_client is not None:
            return self._injected_client
        return self._client_factory(settings)

    def _require_configured_client(self, settings: Settings) -> ObjectStorageClient:
        client = self._get_client(settings)
        if isinstance(client, DisabledR2ObjectStorageClient):
            raise ExternalServiceUnavailableError(
                "Object storage is currently unavailable or disabled."
            )
        return client

    async def initiate_upload(
        self,
        *,
        actor_user_id: uuid.UUID,
        actor_roles: frozenset[str],
        payload: StorageUploadInitiateRequest,
        idempotency_key: str | None,
        ip_hash: str,
        request_id: str | None,
    ) -> StorageUploadInitiateResponse:
        if not (actor_roles & ALLOWED_UPLOAD_ROLES):
            raise ForbiddenError("Account role is not authorized to upload assets.")

        validate_category_and_upload_declaration(
            category=payload.category,
            declared_content_type=payload.declared_content_type,
            declared_size_bytes=payload.declared_size_bytes,
        )
        normalized_mime = payload.declared_content_type.strip().lower()
        clean_filename = sanitize_original_filename(payload.original_filename)
        declared_sha256 = validate_sha256_hex(payload.declared_sha256)

        if idempotency_key is not None:
            trimmed_idemp = idempotency_key.strip()
            if not trimmed_idemp or len(trimmed_idemp) > 128:
                raise DomainValidationError("Idempotency-Key must be between 1 and 128 characters.")
            idemp_hash: str | None = hash_idempotency_key(
                owner_user_id=actor_user_id, idempotency_key=trimmed_idemp
            )
        else:
            idemp_hash = None

        settings = get_settings()
        client = self._require_configured_client(settings)
        await self._rate_limiter.enforce_upload_limits(user_id=actor_user_id, ip_hash=ip_hash)

        now = self._clock()
        payload_hash = compute_initiation_payload_hash(
            category=payload.category,
            declared_content_type=normalized_mime,
            declared_size_bytes=payload.declared_size_bytes,
            declared_sha256=declared_sha256,
        )
        effective_ttl = settings.object_storage_upload_url_ttl_seconds
        target_bucket = settings.storage_bucket_private
        target_key: str
        asset_id: uuid.UUID
        expires_at: datetime

        try:
            async with self._uow_factory() as uow:
                repo = StorageRepository(uow.repo_session)
                audit_repo = StorageAccessLogRepository(uow.repo_session)
                await repo.acquire_user_quota_lock(actor_user_id)

                if idemp_hash is not None:
                    existing = await repo.get_by_idempotency_key(
                        owner_user_id=actor_user_id,
                        idempotency_key_hash=idemp_hash,
                        for_update=True,
                    )
                    if existing is not None:
                        if existing.request_payload_hash != payload_hash:
                            raise ConflictError(
                                "Idempotency-Key reused with mismatched upload parameters."
                            )
                        if (
                            existing.upload_status != "initiated"
                            or existing.deleted_at is not None
                            or existing.owner_access_revoked
                        ):
                            raise ConflictError(
                                "Idempotency-Key cannot be replayed for a non-initiated asset."
                            )

                        exp = existing.upload_expires_at
                        if exp.tzinfo is None:
                            exp = exp.replace(tzinfo=UTC)
                        remaining = math.floor((exp - now).total_seconds())
                        if remaining < MIN_REPLAY_TTL_SECONDS:
                            existing.upload_status = "expired"
                            existing.r2_purge_pending = True
                            existing.updated_at = now
                            await audit_repo.record(
                                asset_id=existing.id,
                                actor_user_id=actor_user_id,
                                action="upload_initiated",
                                outcome="rejected",
                                ip_hash=ip_hash,
                                request_id=request_id,
                                detail={
                                    "reason": "replay_ttl_below_minimum",
                                    "remaining": remaining,
                                },
                            )
                            await uow.commit()
                            raise GoneError("Upload authorization session has expired.")

                        effective_ttl = min(
                            settings.object_storage_upload_url_ttl_seconds, remaining
                        )
                        asset_id = existing.id
                        target_bucket = existing.bucket_identifier
                        target_key = existing.object_key
                        expires_at = exp
                        await audit_repo.record(
                            asset_id=existing.id,
                            actor_user_id=actor_user_id,
                            action="upload_initiated",
                            outcome="succeeded",
                            ip_hash=ip_hash,
                            request_id=request_id,
                            detail={"replay": True, "expires_in": effective_ttl},
                        )
                        await uow.commit()
                        checksum_b64 = (
                            sha256_hex_to_base64(declared_sha256)
                            if declared_sha256 is not None
                            else None
                        )
                        signed = client.generate_presigned_put(
                            bucket=target_bucket,
                            key=target_key,
                            content_type=normalized_mime,
                            expires_in_seconds=effective_ttl,
                            checksum_sha256_b64=checksum_b64,
                        )
                        logger.info(
                            "storage_upload_initiated",
                            asset_id=str(asset_id),
                            category=payload.category,
                            declared_content_type=normalized_mime,
                            declared_size_bytes=payload.declared_size_bytes,
                            replay=True,
                        )
                        return StorageUploadInitiateResponse(
                            asset_id=asset_id,
                            category=payload.category,
                            upload_status="initiated",
                            upload_url=signed.upload_url,
                            required_headers=signed.required_headers,
                            expires_at=expires_at,
                        )

                active_count, active_bytes = await repo.get_active_quota_usage(
                    owner_user_id=actor_user_id, now=now
                )
                if (
                    active_count >= settings.object_storage_quota_max_assets
                    or active_bytes + payload.declared_size_bytes
                    > settings.object_storage_quota_max_bytes
                ):
                    raise ForbiddenError("User storage quota exceeded.")

                asset_id = uuid.uuid4()
                target_key = generate_quarantine_key(now=now, asset_id=asset_id)
                expires_at = now + timedelta(seconds=effective_ttl)
                obj = StorageObject(
                    id=asset_id,
                    owner_user_id=actor_user_id,
                    bucket_identifier=target_bucket,
                    object_key=target_key,
                    storage_stage="quarantine",
                    category=payload.category,
                    visibility="private",
                    original_filename=clean_filename,
                    declared_content_type=normalized_mime,
                    declared_size_bytes=payload.declared_size_bytes,
                    declared_sha256=declared_sha256,
                    upload_status="initiated",
                    verification_status="pending",
                    scan_status="not_scanned",
                    idempotency_key_hash=idemp_hash,
                    request_payload_hash=payload_hash,
                    upload_expires_at=expires_at,
                    created_at=now,
                    updated_at=now,
                )
                await repo.add_object(obj)
                await audit_repo.record(
                    asset_id=asset_id,
                    actor_user_id=actor_user_id,
                    action="upload_initiated",
                    outcome="succeeded",
                    ip_hash=ip_hash,
                    request_id=request_id,
                    detail={
                        "category": payload.category,
                        "declared_content_type": normalized_mime,
                        "declared_size_bytes": payload.declared_size_bytes,
                    },
                )
                await uow.commit()
        except (ConflictError, DomainValidationError, ForbiddenError, GoneError):
            raise
        except SQLAlchemyError as exc:
            logger.error(
                "storage_db_unavailable",
                operation="initiate_upload",
                error_type=type(exc).__name__,
            )
            raise ExternalServiceUnavailableError(
                "Could not persist upload session."
            ) from None

        checksum_b64 = (
            sha256_hex_to_base64(declared_sha256) if declared_sha256 is not None else None
        )
        signed = client.generate_presigned_put(
            bucket=target_bucket,
            key=target_key,
            content_type=normalized_mime,
            expires_in_seconds=effective_ttl,
            checksum_sha256_b64=checksum_b64,
        )
        logger.info(
            "storage_upload_initiated",
            asset_id=str(asset_id),
            category=payload.category,
            declared_content_type=normalized_mime,
            declared_size_bytes=payload.declared_size_bytes,
        )
        return StorageUploadInitiateResponse(
            asset_id=asset_id,
            category=payload.category,
            upload_status="initiated",
            upload_url=signed.upload_url,
            required_headers=signed.required_headers,
            expires_at=expires_at,
        )

    async def complete_upload(
        self,
        *,
        actor_user_id: uuid.UUID,
        asset_id: uuid.UUID,
        ip_hash: str,
        request_id: str | None,
    ) -> StorageAssetResponse:
        settings = get_settings()
        client = self._require_configured_client(settings)
        t0 = self._clock()

        lease_token = uuid.uuid4()
        quarantine_key: str
        bucket: str
        category: str
        declared_size: int
        declared_mime: str
        declared_sha256: str | None
        expires_at: datetime

        # UoW #1 (<10ms): validate state and mint fenced lease, then close DB before R2 HTTP.
        try:
            async with self._uow_factory() as uow:
                repo = StorageRepository(uow.repo_session)
                audit_repo = StorageAccessLogRepository(uow.repo_session)
                asset = await repo.get_by_id_for_update(asset_id)
                if asset is None:
                    raise NotFoundError("Storage asset not found.")
                if asset.owner_user_id != actor_user_id:
                    await audit_repo.record(
                        asset_id=asset_id,
                        actor_user_id=actor_user_id,
                        action="access_denied",
                        outcome="rejected",
                        ip_hash=ip_hash,
                        request_id=request_id,
                        detail={"operation": "complete_upload"},
                    )
                    await uow.commit()
                    logger.warning(
                        "storage_access_denied",
                        asset_id=str(asset_id),
                        action="complete_upload",
                    )
                    raise ForbiddenError("Only the asset owner may complete this upload.")

                if (
                    asset.deleted_at is not None
                    or asset.owner_access_revoked
                    or asset.upload_status == "deleted"
                ):
                    raise NotFoundError("Storage asset not found.")

                if asset.upload_status == "verified":
                    return _to_asset_response(asset)

                if asset.upload_status == "expired":
                    raise GoneError("Upload authorization session has expired.")

                if asset.upload_status == "failed":
                    raise DomainValidationError("Upload session previously failed validation.")

                exp = asset.upload_expires_at
                if exp.tzinfo is None:
                    exp = exp.replace(tzinfo=UTC)
                if asset.upload_status == "initiated" and t0 >= exp:
                    asset.upload_status = "expired"
                    asset.r2_purge_pending = True
                    asset.updated_at = t0
                    await audit_repo.record(
                        asset_id=asset_id,
                        actor_user_id=actor_user_id,
                        action="upload_completed",
                        outcome="rejected",
                        ip_hash=ip_hash,
                        request_id=request_id,
                        detail={"reason": "upload_session_expired"},
                    )
                    await uow.commit()
                    raise GoneError("Upload authorization session has expired.")

                if asset.upload_status == "verifying":
                    ver_until = asset.verifying_until
                    if ver_until is not None and ver_until.tzinfo is None:
                        ver_until = ver_until.replace(tzinfo=UTC)
                    if ver_until is not None and ver_until > t0:
                        raise ConflictError(
                            "Upload verification is currently in progress.",
                            headers={"Retry-After": "2"},
                        )

                # Acquire or take over expired lease
                asset.upload_status = "verifying"
                asset.verifying_lease_token = lease_token
                asset.verifying_until = t0 + timedelta(seconds=VERIFYING_LEASE_SECONDS)
                asset.updated_at = t0
                quarantine_key = asset.object_key
                bucket = asset.bucket_identifier
                category = asset.category
                declared_size = asset.declared_size_bytes
                declared_mime = asset.declared_content_type
                declared_sha256 = asset.declared_sha256
                expires_at = exp
                await uow.commit()
        except (
            ConflictError,
            DomainValidationError,
            ForbiddenError,
            GoneError,
            NotFoundError,
        ):
            raise
        except SQLAlchemyError as exc:
            logger.error(
                "storage_db_unavailable",
                operation="complete_upload_uow1",
                error_type=type(exc).__name__,
            )
            raise ExternalServiceUnavailableError(
                "Database unavailable during verification."
            ) from None

        # R2 Network Phase (DB connection closed)
        try:
            head = await client.head_object(bucket=bucket, key=quarantine_key)
        except ExternalServiceUnavailableError:
            await self._reset_lease_after_r2_issue(
                asset_id=asset_id, lease_token=lease_token, expires_at=expires_at
            )
            raise

        if head is None:
            now_reset = self._clock()
            await self._reset_lease_after_r2_issue(
                asset_id=asset_id, lease_token=lease_token, expires_at=expires_at
            )
            if now_reset >= expires_at:
                raise GoneError("Upload session expired before object binary arrived.")
            raise DomainValidationError("Uploaded file was not found in quarantine storage.")

        policy = CATEGORY_POLICIES[category]
        validation_error: str | None = None
        verified_sha256: str | None = None
        detected_mime: str | None = None

        if head.content_length != declared_size or head.content_length > policy.max_size_bytes:
            validation_error = "Uploaded binary size does not match declared file size."

        if validation_error is None and declared_sha256 is not None:
            if head.checksum_sha256_b64 is None:
                validation_error = "Required SHA-256 object checksum is missing in storage."
            else:
                try:
                    observed_hex = sha256_base64_to_hex(head.checksum_sha256_b64)
                except ValueError:
                    observed_hex = ""
                if observed_hex != declared_sha256:
                    validation_error = "Uploaded object SHA-256 checksum mismatch."
                else:
                    verified_sha256 = observed_hex

        if validation_error is None:
            try:
                header_bytes = await client.get_object_range(
                    bucket=bucket,
                    key=quarantine_key,
                    byte_start=0,
                    byte_end=MAX_HEADER_INSPECTION_BYTES - 1,
                )
            except NotFoundError:
                await self._handle_missing_quarantine_during_verify(
                    asset_id=asset_id,
                    lease_token=lease_token,
                    expires_at=expires_at,
                    context_msg="Uploaded file disappeared from quarantine storage.",
                )
            except ExternalServiceUnavailableError:
                await self._reset_lease_after_r2_issue(
                    asset_id=asset_id, lease_token=lease_token, expires_at=expires_at
                )
                raise

            detected_mime = detect_magic_content_type(header_bytes)
            if (
                detected_mime is None
                or detected_mime not in policy.allowed_mimes
                or detected_mime != declared_mime
            ):
                validation_error = "Uploaded binary header failed magic-byte signature validation."

        if validation_error is not None:
            won_fail = await self._commit_failed_cas(
                asset_id=asset_id,
                lease_token=lease_token,
                actor_user_id=actor_user_id,
                category=category,
                declared_mime=declared_mime,
                detected_mime=detected_mime,
                reason=validation_error,
                ip_hash=ip_hash,
                request_id=request_id,
            )
            if won_fail:
                await self._best_effort_purge_and_clear_flag(
                    client=client,
                    asset_id=asset_id,
                    bucket=bucket,
                    key=quarantine_key,
                )
                logger.warning(
                    "storage_upload_rejected_signature",
                    asset_id=str(asset_id),
                    category=category,
                    declared_content_type=declared_mime,
                    detected_content_type=detected_mime,
                )
                raise DomainValidationError(validation_error)
            raise ConflictError("Upload lease was superseded during validation.")

        assert detected_mime is not None
        now_promote = self._clock()
        dest_key = generate_private_dest_key(
            category=category,
            now=now_promote,
            asset_id=asset_id,
            lease_token=lease_token,
        )
        try:
            await client.copy_object(
                bucket=bucket,
                source_key=quarantine_key,
                dest_key=dest_key,
                expected_etag=head.etag,
                checksum_algorithm="SHA256" if declared_sha256 is not None else None,
            )
        except ConflictError:
            await self._reset_lease_after_r2_issue(
                asset_id=asset_id, lease_token=lease_token, expires_at=expires_at
            )
            raise
        except NotFoundError:
            await self._handle_missing_quarantine_during_verify(
                asset_id=asset_id,
                lease_token=lease_token,
                expires_at=expires_at,
                context_msg="Quarantine object missing prior to promotion.",
            )
        except ExternalServiceUnavailableError:
            await self._reset_lease_after_r2_issue(
                asset_id=asset_id, lease_token=lease_token, expires_at=expires_at
            )
            raise

        # UoW #2: Strict fenced CAS commit BEFORE quarantine deletion (P3C-F01 / S2-3C-01).
        now_commit = self._clock()
        won_cas = False
        stale_deleted_or_revoked = False
        verified_response: StorageAssetResponse | None = None
        try:
            async with self._uow_factory() as uow:
                repo = StorageRepository(uow.repo_session)
                audit_repo = StorageAccessLogRepository(uow.repo_session)
                worker_repo = WorkerJobRepository(uow.repo_session)
                won_cas = await repo.cas_mark_verified(
                    asset_id=asset_id,
                    lease_token=lease_token,
                    dest_key=dest_key,
                    detected_content_type=detected_mime,
                    file_size_bytes=head.content_length,
                    etag=head.etag,
                    sha256_checksum=verified_sha256,
                    now=now_commit,
                    scan_status="pending",
                )
                if won_cas:
                    scan_job = await worker_repo.enqueue_job(
                        job_type=WorkerJobType.SCAN_AND_SANITIZE_ASSET.value,
                        payload={"asset_id": str(asset_id), "expected_etag": head.etag},
                        idempotency_key=make_scan_job_idempotency_key(asset_id, head.etag),
                        request_id=request_id,
                        now=now_commit,
                        on_conflict="return_existing",
                    )
                    await repo.attach_scan_job_id(asset_id=asset_id, scan_job_id=scan_job.id)
                    await audit_repo.record(
                        asset_id=asset_id,
                        actor_user_id=actor_user_id,
                        action="upload_completed",
                        outcome="succeeded",
                        ip_hash=ip_hash,
                        request_id=request_id,
                        detail={
                            "category": category,
                            "detected_content_type": detected_mime,
                            "file_size_bytes": head.content_length,
                        },
                    )
                    await uow.commit()
                    updated = await repo.get_by_id(asset_id)
                    if updated is not None:
                        verified_response = _to_asset_response(updated)
                else:
                    current = await repo.get_by_id(asset_id)
                    if (
                        current is None
                        or current.deleted_at is not None
                        or current.owner_access_revoked
                    ):
                        stale_deleted_or_revoked = True
        except SQLAlchemyError as exc:
            # Never delete quarantine_key on UoW #2 DB error; keep source object recoverable!
            logger.error(
                "storage_db_unavailable",
                operation="complete_upload_uow2",
                asset_id=str(asset_id),
                error_type=type(exc).__name__,
            )
            raise ExternalServiceUnavailableError(
                "Could not commit verified storage state."
            ) from None

        if not won_cas:
            # Fenced caller self-cleans its own unused dest_key and NEVER touches quarantine_key.
            with contextlib.suppress(ExternalServiceUnavailableError):
                await client.delete_object(bucket=bucket, key=dest_key)
            if stale_deleted_or_revoked:
                raise NotFoundError("Storage asset was deleted or revoked.")
            raise ConflictError("Verification lease superseded before commit.")

        # Post-commit quarantine cleanup (safe only because UoW #2 CAS won and committed)
        try:
            await client.delete_object(bucket=bucket, key=quarantine_key)
        except ExternalServiceUnavailableError:
            logger.warning("storage_quarantine_cleanup_deferred", asset_id=str(asset_id))

        logger.info(
            "storage_upload_completed",
            asset_id=str(asset_id),
            category=category,
            detected_content_type=detected_mime,
            file_size_bytes=head.content_length,
        )
        assert verified_response is not None
        return verified_response

    async def _handle_missing_quarantine_during_verify(
        self,
        *,
        asset_id: uuid.UUID,
        lease_token: uuid.UUID,
        expires_at: datetime,
        context_msg: str,
    ) -> NoReturn:
        """Distinguish lease takeover / DPDP deletion from genuine missing quarantine binary."""
        stale_outcome = await self._classify_superseded_lease(
            asset_id=asset_id, lease_token=lease_token
        )
        if stale_outcome == "deleted":
            raise NotFoundError("Storage asset was deleted or revoked.")
        if stale_outcome == "superseded":
            raise ConflictError("Verification lease superseded during verification.")
        await self._reset_lease_after_r2_issue(
            asset_id=asset_id, lease_token=lease_token, expires_at=expires_at
        )
        raise DomainValidationError(context_msg)

    async def _classify_superseded_lease(
        self, *, asset_id: uuid.UUID, lease_token: uuid.UUID
    ) -> str:
        """Inspect DB row without mutating to distinguish deletion vs lease takeover vs active."""
        try:
            async with self._uow_factory() as uow:
                repo = StorageRepository(uow.repo_session)
                current = await repo.get_by_id(asset_id)
                if (
                    current is None
                    or current.deleted_at is not None
                    or current.owner_access_revoked
                    or current.upload_status == "deleted"
                ):
                    return "deleted"
                if (
                    current.upload_status != "verifying"
                    or current.verifying_lease_token != lease_token
                ):
                    return "superseded"
                return "active"
        except SQLAlchemyError:
            return "active"

    async def _reset_lease_after_r2_issue(
        self,
        *,
        asset_id: uuid.UUID,
        lease_token: uuid.UUID,
        expires_at: datetime,
    ) -> None:
        now = self._clock()
        next_status = "initiated" if now < expires_at else "expired"
        try:
            async with self._uow_factory() as uow:
                repo = StorageRepository(uow.repo_session)
                won = await repo.cas_reset_lease(
                    asset_id=asset_id,
                    lease_token=lease_token,
                    next_status=next_status,
                    now=now,
                )
                if won:
                    await uow.commit()
        except SQLAlchemyError:
            pass

    async def _commit_failed_cas(
        self,
        *,
        asset_id: uuid.UUID,
        lease_token: uuid.UUID,
        actor_user_id: uuid.UUID,
        category: str,
        declared_mime: str,
        detected_mime: str | None,
        reason: str,
        ip_hash: str,
        request_id: str | None,
    ) -> bool:
        now = self._clock()
        try:
            async with self._uow_factory() as uow:
                repo = StorageRepository(uow.repo_session)
                audit_repo = StorageAccessLogRepository(uow.repo_session)
                won = await repo.cas_mark_failed(
                    asset_id=asset_id,
                    lease_token=lease_token,
                    now=now,
                    r2_purge_pending=True,
                )
                if won:
                    await audit_repo.record(
                        asset_id=asset_id,
                        actor_user_id=actor_user_id,
                        action="upload_completed",
                        outcome="rejected",
                        ip_hash=ip_hash,
                        request_id=request_id,
                        detail={
                            "category": category,
                            "declared_content_type": declared_mime,
                            "detected_content_type": detected_mime,
                            "reason": reason,
                        },
                    )
                    await uow.commit()
                return won
        except SQLAlchemyError as exc:
            logger.error(
                "storage_db_unavailable",
                operation="complete_upload_fail_cas",
                error_type=type(exc).__name__,
            )
            raise ExternalServiceUnavailableError(
                "Could not persist upload rejection state."
            ) from None

    async def cancel_upload(
        self,
        *,
        actor_user_id: uuid.UUID,
        asset_id: uuid.UUID,
        ip_hash: str,
        request_id: str | None,
    ) -> None:
        settings = get_settings()
        client = self._get_client(settings)
        now = self._clock()
        purge_target: tuple[str, str] | None = None

        try:
            async with self._uow_factory() as uow:
                repo = StorageRepository(uow.repo_session)
                audit_repo = StorageAccessLogRepository(uow.repo_session)
                asset = await repo.get_by_id_for_update(asset_id)
                if asset is None:
                    raise NotFoundError("Storage asset not found.")
                if asset.owner_user_id != actor_user_id:
                    await audit_repo.record(
                        asset_id=asset_id,
                        actor_user_id=actor_user_id,
                        action="access_denied",
                        outcome="rejected",
                        ip_hash=ip_hash,
                        request_id=request_id,
                        detail={"operation": "cancel_upload"},
                    )
                    await uow.commit()
                    raise ForbiddenError("Only the asset owner may cancel this upload.")

                if asset.upload_status in {"expired", "deleted"} or asset.deleted_at is not None:
                    return

                if asset.upload_status == "verified":
                    raise ConflictError(
                        "Verified upload cannot be cancelled; delete asset instead."
                    )
                if (
                    asset.upload_status == "verifying"
                    and asset.verifying_until is not None
                ):
                    ver_until = asset.verifying_until
                    if ver_until.tzinfo is None:
                        ver_until = ver_until.replace(tzinfo=UTC)
                    if ver_until > now:
                        raise ConflictError(
                            "Upload verification is active; retry after completion.",
                            headers={"Retry-After": "2"},
                        )

                old_key = asset.object_key
                bucket = asset.bucket_identifier
                asset.upload_status = "deleted"
                asset.storage_stage = "purged"
                asset.verifying_lease_token = None
                asset.verifying_until = None
                asset.deleted_at = now
                asset.r2_purge_pending = True
                asset.original_filename = "[ERASED]"
                asset.updated_at = now
                await audit_repo.record(
                    asset_id=asset_id,
                    actor_user_id=actor_user_id,
                    action="upload_cancelled",
                    outcome="succeeded",
                    ip_hash=ip_hash,
                    request_id=request_id,
                )
                await uow.commit()
                purge_target = (bucket, old_key)
        except (ConflictError, ForbiddenError, NotFoundError):
            raise
        except SQLAlchemyError as exc:
            logger.error(
                "storage_db_unavailable",
                operation="cancel_upload",
                error_type=type(exc).__name__,
            )
            raise ExternalServiceUnavailableError("Could not cancel upload session.") from None

        if purge_target is not None and not isinstance(client, DisabledR2ObjectStorageClient):
            await self._best_effort_purge_and_clear_flag(
                client=client,
                asset_id=asset_id,
                bucket=purge_target[0],
                key=purge_target[1],
            )

    async def list_owner_assets(
        self,
        *,
        actor_user_id: uuid.UUID,
        category: str | None = None,
        upload_status: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> StorageAssetListResponse:
        async with self._uow_factory() as uow:
            repo = StorageRepository(uow.repo_session)
            items, total = await repo.list_for_owner(
                owner_user_id=actor_user_id,
                category=category,
                upload_status=upload_status,
                limit=limit,
                offset=offset,
            )
            return StorageAssetListResponse(
                items=[_to_asset_response(item) for item in items],
                limit=limit,
                offset=offset,
                total=total,
            )

    async def get_asset_metadata(
        self,
        *,
        actor_user_id: uuid.UUID,
        actor_roles: frozenset[str],
        asset_id: uuid.UUID,
        admin_reason: str | None,
        ip_hash: str,
        request_id: str | None,
    ) -> StorageAssetResponse:
        is_admin = "admin" in actor_roles
        now = self._clock()
        try:
            async with self._uow_factory() as uow:
                repo = StorageRepository(uow.repo_session)
                audit_repo = StorageAccessLogRepository(uow.repo_session)
                admin_audit_repo = AdminAuditRepository(uow.repo_session)

                asset = await repo.get_by_id(asset_id)
                if asset is None:
                    raise NotFoundError("Storage asset not found.")

                is_owner = asset.owner_user_id == actor_user_id
                if not is_owner and not is_admin:
                    await audit_repo.record(
                        asset_id=asset_id,
                        actor_user_id=actor_user_id,
                        action="access_denied",
                        outcome="rejected",
                        ip_hash=ip_hash,
                        request_id=request_id,
                        detail={"operation": "get_asset_metadata"},
                    )
                    await uow.commit()
                    logger.warning(
                        "storage_access_denied",
                        asset_id=str(asset_id),
                        action="get_asset_metadata",
                    )
                    raise ForbiddenError("Access to this storage asset is forbidden.")

                if asset.deleted_at is not None or asset.upload_status == "deleted":
                    raise NotFoundError("Storage asset not found.")
                if is_owner and asset.owner_access_revoked:
                    raise NotFoundError("Storage asset not found.")

                if is_owner:
                    await audit_repo.record(
                        asset_id=asset_id,
                        actor_user_id=actor_user_id,
                        action="metadata_viewed",
                        outcome="succeeded",
                        ip_hash=ip_hash,
                        request_id=request_id,
                    )
                    await uow.commit()
                    return _to_asset_response(asset)

                # Non-owner admin metadata view (allows legal_hold or active retention_until)
                if asset.owner_access_revoked and not _has_active_retention_or_hold(asset, now):
                    raise NotFoundError("Storage asset not found.")

                clean_reason = assert_no_raw_pii_in_text(admin_reason or "")
                snapshot = assert_no_raw_pii_in_mapping(
                    {"asset_id": str(asset.id), "category": asset.category}
                )
                await admin_audit_repo.append_record(
                    actor_user_id=actor_user_id,
                    action="admin_storage_metadata_viewed",
                    target_entity="storage_object",
                    target_id=str(asset.id),
                    reason=clean_reason,
                    before_state=snapshot,
                    after_state=snapshot,
                    request_id=request_id,
                )
                await audit_repo.record(
                    asset_id=asset_id,
                    actor_user_id=actor_user_id,
                    action="metadata_viewed",
                    outcome="succeeded",
                    ip_hash=ip_hash,
                    request_id=request_id,
                    detail={"actor_role": "admin"},
                )
                await uow.commit()
                return _to_asset_response(asset, redact_filename_for_admin=True)
        except (ConflictError, DomainValidationError, ForbiddenError, NotFoundError):
            raise
        except SQLAlchemyError as exc:
            logger.critical(
                "audit_persistence_failed",
                operation="admin_storage_metadata_viewed",
                asset_id=str(asset_id),
                error_type=type(exc).__name__,
            )
            raise ExternalServiceUnavailableError(
                "Required audit state could not be persisted."
            ) from None

    async def generate_download_url(
        self,
        *,
        actor_user_id: uuid.UUID,
        actor_roles: frozenset[str],
        asset_id: uuid.UUID,
        admin_reason: str | None,
        ip_hash: str,
        request_id: str | None,
    ) -> StorageDownloadUrlResponse:
        settings = get_settings()
        client = self._require_configured_client(settings)
        await self._rate_limiter.enforce_download_limit(user_id=actor_user_id)

        is_admin = "admin" in actor_roles
        now = self._clock()
        ttl = settings.object_storage_download_url_ttl_seconds
        bucket: str
        object_key: str
        filename: str
        content_type: str
        category: str
        is_owner: bool

        try:
            async with self._uow_factory() as uow:
                repo = StorageRepository(uow.repo_session)
                audit_repo = StorageAccessLogRepository(uow.repo_session)
                admin_audit_repo = AdminAuditRepository(uow.repo_session)

                asset = await repo.get_by_id_for_update(asset_id)
                if asset is None:
                    raise NotFoundError("Storage asset not found.")

                is_owner = asset.owner_user_id == actor_user_id
                if not is_owner and not is_admin:
                    await audit_repo.record(
                        asset_id=asset_id,
                        actor_user_id=actor_user_id,
                        action="access_denied",
                        outcome="rejected",
                        ip_hash=ip_hash,
                        request_id=request_id,
                        detail={"operation": "download_url"},
                    )
                    await uow.commit()
                    logger.warning(
                        "storage_access_denied",
                        asset_id=str(asset_id),
                        action="download_url",
                    )
                    raise ForbiddenError("Only the asset owner or administrator may download.")

                if asset.deleted_at is not None or asset.upload_status == "deleted":
                    raise NotFoundError("Storage asset not found.")
                if is_owner and asset.owner_access_revoked:
                    raise NotFoundError("Storage asset not found.")
                if (
                    not is_owner
                    and asset.owner_access_revoked
                    and not _has_active_retention_or_hold(asset, now)
                ):
                    raise NotFoundError("Storage asset not found.")

                assert_asset_eligible_for_access(asset, conflict_on_pending=True)

                if not is_owner:
                    clean_reason = assert_no_raw_pii_in_text(admin_reason or "")
                    snapshot = assert_no_raw_pii_in_mapping(
                        {"asset_id": str(asset.id), "category": asset.category}
                    )
                    await admin_audit_repo.append_record(
                        actor_user_id=actor_user_id,
                        action="admin_storage_download_signed",
                        target_entity="storage_object",
                        target_id=str(asset.id),
                        reason=clean_reason,
                        before_state=snapshot,
                        after_state=snapshot,
                        request_id=request_id,
                    )

                await audit_repo.record(
                    asset_id=asset_id,
                    actor_user_id=actor_user_id,
                    action="download_signed",
                    outcome="succeeded",
                    ip_hash=ip_hash,
                    request_id=request_id,
                    detail={"actor_role": "owner" if is_owner else "admin", "ttl_seconds": ttl},
                )
                bucket = asset.bucket_identifier
                object_key = asset.object_key
                filename = (
                    "download.bin"
                    if (not is_owner or asset.original_filename == "[ERASED]")
                    else asset.original_filename
                )
                content_type = asset.detected_content_type or asset.declared_content_type
                category = asset.category
                await uow.commit()
        except (ConflictError, DomainValidationError, ForbiddenError, NotFoundError):
            raise
        except SQLAlchemyError as exc:
            logger.critical(
                "audit_persistence_failed",
                operation="storage_download_signed",
                asset_id=str(asset_id),
                error_type=type(exc).__name__,
            )
            raise ExternalServiceUnavailableError(
                "Could not persist required download audit trail."
            ) from None

        signed_url = client.generate_presigned_get(
            bucket=bucket,
            key=object_key,
            filename=filename,
            content_type=content_type,
            expires_in_seconds=ttl,
        )
        logger.info(
            "storage_download_signed",
            asset_id=str(asset_id),
            category=category,
            actor_role="owner" if is_owner else "admin",
            ttl_seconds=ttl,
        )
        return StorageDownloadUrlResponse(
            asset_id=asset_id,
            download_url=signed_url,
            expires_in_seconds=ttl,
            expires_at=now + timedelta(seconds=ttl),
        )

    async def delete_owner_asset(
        self,
        *,
        actor_user_id: uuid.UUID,
        asset_id: uuid.UUID,
        ip_hash: str,
        request_id: str | None,
    ) -> None:
        settings = get_settings()
        client = self._get_client(settings)
        now = self._clock()
        purge_target: tuple[str, str] | None = None

        try:
            async with self._uow_factory() as uow:
                repo = StorageRepository(uow.repo_session)
                audit_repo = StorageAccessLogRepository(uow.repo_session)
                user_repo = UserRepository(uow.repo_session)

                asset = await repo.get_by_id_for_update(asset_id)
                if asset is None:
                    raise NotFoundError("Storage asset not found.")
                if asset.owner_user_id != actor_user_id:
                    await audit_repo.record(
                        asset_id=asset_id,
                        actor_user_id=actor_user_id,
                        action="access_denied",
                        outcome="rejected",
                        ip_hash=ip_hash,
                        request_id=request_id,
                        detail={"operation": "delete_owner_asset"},
                    )
                    await uow.commit()
                    raise ForbiddenError("Only the asset owner may delete this asset.")

                if (
                    asset.deleted_at is not None
                    or asset.owner_access_revoked
                    or asset.upload_status == "deleted"
                ):
                    raise NotFoundError("Storage asset not found.")

                if _has_active_retention_or_hold(asset, now):
                    raise ConflictError(
                        "Asset cannot be deleted while under legal hold or retention."
                    )

                if asset.upload_status == "verifying" and asset.verifying_until is not None:
                    ver_until = asset.verifying_until
                    if ver_until.tzinfo is None:
                        ver_until = ver_until.replace(tzinfo=UTC)
                    if ver_until > now:
                        raise ConflictError(
                            "Upload verification is currently in progress.",
                            headers={"Retry-After": "2"},
                        )

                await user_repo.clear_avatar_reference(user_id=actor_user_id, asset_id=asset_id)
                await WorkerJobRepository(uow.repo_session).cancel_queued_by_idempotency_prefix(
                    key_prefix=f"scan:{asset_id}:",
                    now=now,
                )

                old_key = asset.object_key
                bucket = asset.bucket_identifier
                asset.upload_status = "deleted"
                asset.storage_stage = "purged"
                asset.verifying_lease_token = None
                asset.verifying_until = None
                asset.deleted_at = now
                asset.r2_purge_pending = True
                asset.original_filename = "[ERASED]"
                asset.updated_at = now
                await audit_repo.record(
                    asset_id=asset_id,
                    actor_user_id=actor_user_id,
                    action="deleted",
                    outcome="succeeded",
                    ip_hash=ip_hash,
                    request_id=request_id,
                )
                await uow.commit()
                purge_target = (bucket, old_key)
        except (ConflictError, ForbiddenError, NotFoundError):
            raise
        except SQLAlchemyError as exc:
            logger.error(
                "storage_db_unavailable",
                operation="delete_owner_asset",
                error_type=type(exc).__name__,
            )
            raise ExternalServiceUnavailableError("Could not delete storage asset.") from None

        if purge_target is not None and not isinstance(client, DisabledR2ObjectStorageClient):
            await self._best_effort_purge_and_clear_flag(
                client=client,
                asset_id=asset_id,
                bucket=purge_target[0],
                key=purge_target[1],
            )

    async def admin_quarantine_asset(
        self,
        *,
        actor_user_id: uuid.UUID,
        asset_id: uuid.UUID,
        payload: AdminStorageQuarantineRequest,
        ip_hash: str,
        request_id: str | None,
    ) -> AdminStorageQuarantineResponse:
        clean_reason = assert_no_raw_pii_in_text(payload.reason)
        now = self._clock()

        try:
            async with self._uow_factory() as uow:
                repo = StorageRepository(uow.repo_session)
                audit_repo = StorageAccessLogRepository(uow.repo_session)
                admin_audit_repo = AdminAuditRepository(uow.repo_session)
                user_repo = UserRepository(uow.repo_session)

                asset = await repo.get_by_id_for_update(asset_id)
                if (
                    asset is None
                    or asset.deleted_at is not None
                    or asset.upload_status == "deleted"
                ):
                    raise NotFoundError("Storage asset not found.")

                if asset.upload_status in {"failed", "expired"}:
                    raise ConflictError(
                        "Terminal failed/expired asset cannot change quarantine state."
                    )

                if payload.action == "release":
                    if asset.scan_status == "infected":
                        raise ConflictError(
                            "Infected asset cannot be released from quarantine."
                        )
                    if asset.scan_status == "failed":
                        raise ConflictError(
                            "Asset with failed malware scan cannot be released from quarantine."
                        )
                    if asset.scan_status in {"not_scanned", "pending"}:
                        raise ConflictError(
                            "Asset cannot be released before security scan completes cleanly."
                        )
                    if asset.scan_status != "clean":
                        raise ConflictError(
                            "Asset has an unknown or non-clean scan state and cannot be released."
                        )
                    if asset.upload_status != "verified" or asset.verification_status not in (
                        _ELIGIBLE_VERIFICATION_STATUSES | {"quarantined"}
                    ):
                        raise ConflictError(
                            "Asset verification state is not eligible for quarantine release."
                        )
                    if is_image_asset(asset) and asset.metadata_stripped is not True:
                        raise ConflictError(
                            "Image asset must complete metadata sanitization before release."
                        )

                before_ver = asset.verification_status
                after_ver = (
                    "quarantined" if payload.action == "quarantine" else "signature_verified"
                )
                asset.verification_status = after_ver
                asset.updated_at = now
                if payload.action == "quarantine":
                    await user_repo.clear_avatar_reference(
                        user_id=asset.owner_user_id, asset_id=asset.id
                    )

                admin_row = await admin_audit_repo.append_record(
                    actor_user_id=actor_user_id,
                    action=f"admin_storage_{payload.action}",
                    target_entity="storage_object",
                    target_id=str(asset.id),
                    reason=clean_reason,
                    before_state=assert_no_raw_pii_in_mapping(
                        {
                            "asset_id": str(asset.id),
                            "verification_status": before_ver,
                            "scan_status": asset.scan_status,
                            "metadata_stripped": bool(asset.metadata_stripped),
                        }
                    ),
                    after_state=assert_no_raw_pii_in_mapping(
                        {
                            "asset_id": str(asset.id),
                            "verification_status": after_ver,
                            "scan_status": asset.scan_status,
                            "metadata_stripped": bool(asset.metadata_stripped),
                        }
                    ),
                    request_id=request_id,
                )
                await audit_repo.record(
                    asset_id=asset.id,
                    actor_user_id=actor_user_id,
                    action=(
                        "quarantined"
                        if payload.action == "quarantine"
                        else "quarantine_released"
                    ),
                    outcome="succeeded",
                    ip_hash=ip_hash,
                    request_id=request_id,
                    detail={
                        "verification_status": after_ver,
                        "scan_status": asset.scan_status,
                        "metadata_stripped": bool(asset.metadata_stripped),
                    },
                )
                await uow.commit()
                return AdminStorageQuarantineResponse(
                    asset_id=asset.id,
                    verification_status=after_ver,
                    audit_record_id=admin_row.id,
                    residual_url_note=(
                        "Already-issued presigned download URLs remain valid at R2 edge for up to "
                        "their <=90s expiry; invoke /admin/storage/assets/{id}/delete "
                        "for immediate purge."
                    ),
                )
        except (ConflictError, DomainValidationError, NotFoundError):
            raise
        except SQLAlchemyError as exc:
            logger.critical(
                "audit_persistence_failed",
                operation=f"admin_storage_{payload.action}",
                asset_id=str(asset_id),
                error_type=type(exc).__name__,
            )
            raise ExternalServiceUnavailableError(
                "Quarantine action failed because required audit state could not be persisted."
            ) from None

    async def admin_delete_asset(
        self,
        *,
        actor_user_id: uuid.UUID,
        asset_id: uuid.UUID,
        payload: AdminStorageDeleteRequest,
        ip_hash: str,
        request_id: str | None,
    ) -> None:
        clean_reason = assert_no_raw_pii_in_text(payload.reason)
        settings = get_settings()
        client = self._get_client(settings)
        now = self._clock()
        purge_target: tuple[str, str] | None = None

        try:
            async with self._uow_factory() as uow:
                repo = StorageRepository(uow.repo_session)
                audit_repo = StorageAccessLogRepository(uow.repo_session)
                admin_audit_repo = AdminAuditRepository(uow.repo_session)
                user_repo = UserRepository(uow.repo_session)

                asset = await repo.get_by_id_for_update(asset_id)
                if (
                    asset is None
                    or asset.deleted_at is not None
                    or asset.upload_status == "deleted"
                ):
                    raise NotFoundError("Storage asset not found.")

                if asset.legal_hold:
                    raise ConflictError(
                        "Cannot delete asset with active legal_hold; lift legal hold separately."
                    )

                ret = asset.retention_until
                if ret is not None and ret.tzinfo is None:
                    ret = ret.replace(tzinfo=UTC)
                if ret is not None and ret > now and not payload.override_retention:
                    raise ConflictError(
                        "Asset is under retention_until floor; "
                        "pass override_retention=true to purge."
                    )

                await user_repo.clear_avatar_reference(
                    user_id=asset.owner_user_id, asset_id=asset.id
                )
                await WorkerJobRepository(uow.repo_session).cancel_queued_by_idempotency_prefix(
                    key_prefix=f"scan:{asset.id}:",
                    now=now,
                )

                old_status = asset.upload_status
                old_key = asset.object_key
                bucket = asset.bucket_identifier
                if payload.override_retention:
                    asset.retention_until = None
                asset.upload_status = "deleted"
                asset.storage_stage = "purged"
                asset.verifying_lease_token = None
                asset.verifying_until = None
                asset.deleted_at = now
                asset.r2_purge_pending = True
                asset.original_filename = "[ERASED]"
                asset.updated_at = now

                await admin_audit_repo.append_record(
                    actor_user_id=actor_user_id,
                    action="admin_storage_deleted",
                    target_entity="storage_object",
                    target_id=str(asset.id),
                    reason=clean_reason,
                    before_state=assert_no_raw_pii_in_mapping(
                        {"asset_id": str(asset.id), "upload_status": old_status}
                    ),
                    after_state=assert_no_raw_pii_in_mapping(
                        {"asset_id": str(asset.id), "upload_status": "deleted"}
                    ),
                    request_id=request_id,
                )
                await audit_repo.record(
                    asset_id=asset.id,
                    actor_user_id=actor_user_id,
                    action="deleted",
                    outcome="succeeded",
                    ip_hash=ip_hash,
                    request_id=request_id,
                    detail={
                        "actor_role": "admin",
                        "override_retention": payload.override_retention,
                    },
                )
                await uow.commit()
                purge_target = (bucket, old_key)
        except (ConflictError, DomainValidationError, NotFoundError):
            raise
        except SQLAlchemyError as exc:
            logger.critical(
                "audit_persistence_failed",
                operation="admin_storage_deleted",
                asset_id=str(asset_id),
                error_type=type(exc).__name__,
            )
            raise ExternalServiceUnavailableError(
                "Admin delete failed because required audit state could not be persisted."
            ) from None

        if purge_target is not None and not isinstance(client, DisabledR2ObjectStorageClient):
            await self._best_effort_purge_and_clear_flag(
                client=client,
                asset_id=asset_id,
                bucket=purge_target[0],
                key=purge_target[1],
            )

    async def _best_effort_purge_and_clear_flag(
        self,
        *,
        client: ObjectStorageClient,
        asset_id: uuid.UUID,
        bucket: str,
        key: str,
    ) -> bool:
        try:
            await client.delete_object(bucket=bucket, key=key)
        except ExternalServiceUnavailableError:
            return False

        try:
            async with self._uow_factory() as uow:
                repo = StorageRepository(uow.repo_session)
                asset = await repo.get_by_id_for_update(asset_id)
                if (
                    asset is not None
                    and asset.upload_status in {"deleted", "failed", "expired"}
                    and asset.r2_purge_pending
                ):
                    asset.r2_purge_pending = False
                    asset.updated_at = self._clock()
                    await uow.commit()
        except SQLAlchemyError:
            return False
        return True

    async def reconcile_storage(self, *, batch_limit: int = 100) -> ReconcileSummary:
        """Bounded idempotent cleanup for expired sessions, stale leases, and purge_pending rows."""
        settings = get_settings()
        client = self._get_client(settings)
        now = self._clock()
        summary = ReconcileSummary()

        async with self._uow_factory() as uow:
            repo = StorageRepository(uow.repo_session)
            stale_ids = await repo.list_stale_candidate_ids(now=now, limit=batch_limit)

        for aid in stale_ids:
            try:
                async with self._uow_factory() as uow:
                    repo = StorageRepository(uow.repo_session)
                    asset = await repo.get_by_id_for_update(aid)
                    if asset is None:
                        continue
                    exp = asset.upload_expires_at
                    if exp.tzinfo is None:
                        exp = exp.replace(tzinfo=UTC)
                    ver = asset.verifying_until
                    if ver is not None and ver.tzinfo is None:
                        ver = ver.replace(tzinfo=UTC)

                    is_stale_init = asset.upload_status == "initiated" and exp <= now
                    is_stale_verify = (
                        asset.upload_status == "verifying" and ver is not None and ver <= now
                    )
                    if not (is_stale_init or is_stale_verify):
                        continue

                    asset.upload_status = "expired"
                    asset.verifying_lease_token = None
                    asset.verifying_until = None
                    asset.r2_purge_pending = True
                    asset.updated_at = now
                    await uow.commit()
                    summary.expired_count += 1
            except SQLAlchemyError:
                continue

        if isinstance(client, DisabledR2ObjectStorageClient):
            return summary

        async with self._uow_factory() as uow:
            repo = StorageRepository(uow.repo_session)
            purge_ids = await repo.list_purge_pending_ids(limit=batch_limit)

        for aid in purge_ids:
            purge_target: tuple[str, str] | None = None
            async with self._uow_factory() as uow:
                repo = StorageRepository(uow.repo_session)
                asset = await repo.get_by_id_for_update(aid)
                if (
                    asset is not None
                    and asset.r2_purge_pending
                    and asset.upload_status in {"deleted", "failed", "expired"}
                ):
                    # Safety rule: never purge an object whose row is active verified/verifying
                    purge_target = (asset.bucket_identifier, asset.object_key)
            if purge_target is None:
                continue
            summary.purge_retried += 1
            ok = await self._best_effort_purge_and_clear_flag(
                client=client,
                asset_id=aid,
                bucket=purge_target[0],
                key=purge_target[1],
            )
            if ok:
                summary.purge_succeeded += 1
            else:
                summary.purge_failed += 1

        logger.info(
            "storage_reconcile_summary",
            expired_count=summary.expired_count,
            purge_retried=summary.purge_retried,
            purge_succeeded=summary.purge_succeeded,
            purge_failed=summary.purge_failed,
        )
        return summary


def build_storage_service() -> StorageService:
    """Factory returning default production-wired StorageService."""
    return StorageService()


def get_storage_service_dep() -> StorageService:
    """FastAPI dependency provider (overridable via app.dependency_overrides in tests)."""
    return build_storage_service()


def serialize_asset_for_owner(obj: StorageObject) -> StorageAssetResponse:
    """Expose asset DTO serializer cleanly for cross-module integration."""
    return _to_asset_response(obj)


def assert_valid_avatar_asset(asset: StorageObject | None, *, owner_user_id: uuid.UUID) -> Any:
    """Validate ownership and UD-4-03 scan/sanitization status before avatar binding."""
    if asset is None:
        raise DomainValidationError("Referenced avatar_asset_id does not exist.")
    if asset.owner_user_id != owner_user_id:
        raise ForbiddenError("Cannot link another user's storage asset as profile avatar.")
    if asset.deleted_at is not None or asset.owner_access_revoked:
        raise DomainValidationError(
            "Avatar asset must be an active, verified non-quarantined object."
        )
    if asset.category != "farmer_profile_image":
        raise DomainValidationError(
            "Profile avatar_asset_id must reference a 'farmer_profile_image' asset."
        )
    try:
        assert_asset_eligible_for_access(asset, conflict_on_pending=False)
    except (ConflictError, ForbiddenError) as exc:
        raise DomainValidationError(exc.detail) from None
    return asset
