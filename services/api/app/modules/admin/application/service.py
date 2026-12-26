"""Application service for RBAC role administration and append-only audit retrieval."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import Any, Literal

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import selectinload

from app.core.config import get_settings
from app.core.errors import (
    ConflictError,
    DomainValidationError,
    ExternalServiceUnavailableError,
    ForbiddenError,
    NotFoundError,
)
from app.core.logging import get_logger
from app.core.uow import AsyncUnitOfWork, map_integrity_error
from app.modules.admin.domain.schemas import (
    AdministrativeAuditListResponse,
    AdministrativeRecordResponse,
    AdminListingListResponse,
    AdminListingModerateRequest,
    AdminListingModerateResponse,
    AdminListingSummaryResponse,
    AdminRoleMutationRequest,
    AdminRoleMutationResponse,
    AdminStorageAssetListResponse,
    AdminStorageAssetSummaryResponse,
    AdminStorageVisibilityRequest,
    AdminStorageVisibilityResponse,
    AdminUserListResponse,
    AdminUserStatusRequest,
    AdminUserStatusResponse,
    AdminUserSummaryResponse,
    AdminWorkerHealthResponse,
    AdminWorkerJobListResponse,
    AdminWorkerJobRetryRequest,
    AdminWorkerJobRetryResponse,
    AdminWorkerJobSummaryResponse,
    WorkerHeartbeatSummaryResponse,
    WorkerQueueCountsResponse,
    assert_no_raw_pii_in_mapping,
    assert_no_raw_pii_in_text,
)
from app.modules.admin.infrastructure.repository import AdminAuditRepository
from app.modules.auth.infrastructure.repository import RefreshTokenRepository
from app.modules.notifications.infrastructure.notification_repository import (
    InAppNotificationRepository,
)
from app.modules.notifications.infrastructure.repository import OutboxRepository
from app.modules.properties.infrastructure.listing_repository import PropertyRepository
from app.modules.properties.infrastructure.models import Property
from app.modules.storage.application.service import assert_asset_eligible_for_access
from app.modules.storage.domain.policies import is_superseded_original_purge_authorized
from app.modules.storage.infrastructure.models import StorageObject
from app.modules.storage.infrastructure.repository import StorageRepository
from app.modules.users.infrastructure.models import User
from app.modules.users.infrastructure.repository import UserRepository
from app.modules.worker.domain.schemas import (
    WorkerHeartbeatStatus,
    WorkerJobStatus,
    WorkerJobType,
    scrub_diagnostic_summary,
)
from app.modules.worker.infrastructure.models import WorkerJob
from app.modules.worker.infrastructure.repository import (
    WorkerHeartbeatRepository,
    WorkerJobRepository,
)

logger = get_logger(__name__)

_SCRATCH_CLEANUP_REASONS: frozenset[str] = frozenset(
    {"cas_lost_unused_sanitized", "aborted_sanitized_cleanup"}
)
_ASSET_LINKED_PURGE_REASONS: frozenset[str] = frozenset(
    {"superseded_original", "dpdp_consent_withdrawn"}
)
_ALLOWLISTED_PURGE_REASONS: frozenset[str] = (
    _SCRATCH_CLEANUP_REASONS | _ASSET_LINKED_PURGE_REASONS
)
_IMAGE_CATEGORIES: frozenset[str] = frozenset({"farmer_profile_image", "crop_farm_photo"})


def _normalize_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _normalize_optional_utc(value: datetime | None) -> datetime | None:
    return _normalize_utc(value) if value is not None else None


def _extract_safe_target_asset_id(payload: object) -> uuid.UUID | None:
    """Extract only a valid asset_id UUID from payload_json without leaking payload fields."""
    if not isinstance(payload, dict):
        return None
    raw_asset_id = payload.get("asset_id")
    if isinstance(raw_asset_id, uuid.UUID):
        return raw_asset_id
    if isinstance(raw_asset_id, str) and raw_asset_id.strip():
        try:
            return uuid.UUID(raw_asset_id.strip())
        except ValueError:
            return None
    return None


def _extract_safe_purge_reason(job_type: str, payload: object) -> str | None:
    """Return only an allowlisted purge reason code for purge_r2_object jobs."""
    if job_type != WorkerJobType.PURGE_R2_OBJECT.value or not isinstance(payload, dict):
        return None
    raw_reason = payload.get("reason")
    if isinstance(raw_reason, str) and raw_reason in _ALLOWLISTED_PURGE_REASONS:
        return raw_reason
    return None


def _to_worker_job_summary(job: WorkerJob) -> AdminWorkerJobSummaryResponse:
    """Project a WorkerJob ORM row to strictly sanitized API summary (zero payload/PII)."""
    safe_detail = scrub_diagnostic_summary(job.last_error_detail) if job.last_error_detail else None
    return AdminWorkerJobSummaryResponse(
        id=job.id,
        job_type=job.job_type,
        status=job.status,
        priority=job.priority,
        attempts=job.attempts,
        max_attempts=job.max_attempts,
        available_at=_normalize_utc(job.available_at),
        locked_until=_normalize_optional_utc(job.locked_until),
        worker_id=job.worker_id,
        last_error_code=job.last_error_code,
        last_error_detail=safe_detail,
        request_id=job.request_id,
        target_asset_id=_extract_safe_target_asset_id(job.payload_json),
        purge_reason=_extract_safe_purge_reason(job.job_type, job.payload_json),
        retryable=job.status in {WorkerJobStatus.DEAD_LETTER.value, WorkerJobStatus.FAILED.value},
        created_at=_normalize_utc(job.created_at),
        updated_at=_normalize_utc(job.updated_at),
        completed_at=_normalize_optional_utc(job.completed_at),
    )


def _parse_strict_purge_asset_id(raw_asset_id: object) -> uuid.UUID | None:
    if raw_asset_id is None:
        return None
    if isinstance(raw_asset_id, uuid.UUID):
        return raw_asset_id
    if (
        isinstance(raw_asset_id, str)
        and raw_asset_id != ""
        and raw_asset_id == raw_asset_id.strip()
    ):
        try:
            return uuid.UUID(raw_asset_id)
        except ValueError:
            raise ConflictError(
                "Purge job payload asset_id is malformed and cannot be retried."
            ) from None
    raise ConflictError("Purge job payload asset_id is malformed and cannot be retried.")


class AdminService:
    """Manages audited RBAC mutations and read-only audit ledger queries."""

    async def mutate_user_role(
        self,
        *,
        actor_user_id: uuid.UUID,
        target_user_id: uuid.UUID,
        payload: AdminRoleMutationRequest,
        request_id: str | None,
    ) -> AdminRoleMutationResponse:
        clean_reason = assert_no_raw_pii_in_text(payload.reason)
        try:
            async with AsyncUnitOfWork() as uow:
                user_repo = UserRepository(uow.repo_session)
                audit_repo = AdminAuditRepository(uow.repo_session)
                outbox_repo = OutboxRepository(uow.repo_session)

                target = await user_repo.get_by_id_with_roles(target_user_id)
                if target is None:
                    raise NotFoundError("Target user not found.")
                if target.anonymized_at is not None or not target.is_active:
                    raise DomainValidationError(
                        "Cannot modify roles on an inactive or anonymized user."
                    )

                role_catalog = await user_repo.get_role(payload.role_code)
                if role_catalog is None:
                    raise NotFoundError(f"Role '{payload.role_code}' does not exist.")

                before_roles = sorted(r.role_code for r in target.roles)
                if payload.action == "grant":
                    if payload.role_code in before_roles:
                        raise ConflictError(
                            f"User already holds role '{payload.role_code}'."
                        )
                    await user_repo.assign_role(
                        user_id=target.id,
                        role_code=payload.role_code,
                        assigned_by=actor_user_id,
                        assigned_reason=clean_reason,
                    )
                    after_roles = sorted([*before_roles, payload.role_code])
                else:
                    if payload.role_code not in before_roles:
                        raise NotFoundError(
                            f"User does not hold role '{payload.role_code}'."
                        )
                    if payload.role_code == "admin":
                        active_admins = await user_repo.count_active_admins()
                        if active_admins <= 1:
                            raise DomainValidationError(
                                "Cannot revoke 'admin' role from the last active administrator."
                            )
                    await user_repo.revoke_role(
                        user_id=target.id,
                        role_code=payload.role_code,
                    )
                    await user_repo.increment_token_version(target.id)
                    after_roles = [r for r in before_roles if r != payload.role_code]

                before_state = assert_no_raw_pii_in_mapping(
                    {"user_id": str(target.id), "roles": before_roles}
                )
                after_state = assert_no_raw_pii_in_mapping(
                    {"user_id": str(target.id), "roles": after_roles}
                )
                audit_row = await audit_repo.append_record(
                    actor_user_id=actor_user_id,
                    action=f"role_{payload.action}",
                    target_entity="user",
                    target_id=str(target.id),
                    reason=clean_reason,
                    before_state=before_state,
                    after_state=after_state,
                    request_id=request_id,
                )
                await outbox_repo.add_event(
                    aggregate_type="user",
                    aggregate_id=str(target.id),
                    event_type="UserRoleUpdated",
                    payload={
                        "user_id": str(target.id),
                        "action": payload.action,
                        "role_code": payload.role_code,
                        "updated_at": datetime.now(UTC).isoformat(),
                    },
                    status="pending",
                    request_id=request_id,
                )
                await uow.commit()
        except (NotFoundError, ConflictError, DomainValidationError):
            raise
        except SQLAlchemyError as exc:
            logger.critical(
                "audit_persistence_failed",
                operation=f"role_{payload.action}",
                actor_user_id=str(actor_user_id),
                target_user_id=str(target_user_id),
                request_id=request_id,
                error_type=type(exc).__name__,
            )
            raise ExternalServiceUnavailableError(
                "Role change failed because required administrative audit could not persist."
            ) from None

        return AdminRoleMutationResponse(
            user_id=target_user_id,
            action=payload.action,
            role_code=payload.role_code,
            roles=after_roles,
            audit_record_id=audit_row.id,
        )

    async def list_audit_logs(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        action: str | None = None,
        actor_user_id: uuid.UUID | None = None,
        target_id: str | None = None,
    ) -> AdministrativeAuditListResponse:
        async with AsyncUnitOfWork() as uow:
            repo = AdminAuditRepository(uow.repo_session)
            rows = await repo.list_records(
                limit=limit,
                offset=offset,
                action=action,
                actor_user_id=actor_user_id,
                target_id=target_id,
            )
            items = [
                AdministrativeRecordResponse(
                    id=row.id,
                    actor_user_id=row.actor_user_id,
                    action=row.action,
                    target_entity=row.target_entity,
                    target_id=row.target_id,
                    reason=row.reason,
                    before_state_json=row.before_state_json,
                    after_state_json=row.after_state_json,
                    request_id=row.request_id,
                    created_at=row.created_at,
                )
                for row in rows
            ]
            return AdministrativeAuditListResponse(items=items, limit=limit, offset=offset)

    async def get_worker_health(
        self,
        *,
        actor_user_id: uuid.UUID,
        request_id: str | None,
    ) -> AdminWorkerHealthResponse:
        """Read-only worker liveness, AV freshness, and queue depth telemetry."""
        settings = get_settings()
        observed_at = datetime.now(UTC)
        stale_after_seconds = max(30, int(settings.worker_heartbeat_interval_seconds * 3))

        workers: list[WorkerHeartbeatSummaryResponse] = []
        active_workers: list[WorkerHeartbeatSummaryResponse] = []
        any_stale_unstopped = False

        try:
            async with AsyncUnitOfWork() as uow:
                heartbeat_repo = WorkerHeartbeatRepository(uow.repo_session)
                job_repo = WorkerJobRepository(uow.repo_session)
                heartbeats = await heartbeat_repo.list_heartbeats(limit=100)
                counts_map = await job_repo.count_by_status()

                for hb in heartbeats:
                    started_utc = _normalize_utc(hb.started_at)
                    last_hb_utc = _normalize_utc(hb.last_heartbeat_at)
                    is_stopped = hb.status == WorkerHeartbeatStatus.STOPPED.value
                    age_seconds = (observed_at - last_hb_utc).total_seconds()
                    is_stale = (not is_stopped) and (age_seconds > stale_after_seconds)
                    if is_stale:
                        any_stale_unstopped = True

                    effective_status = "stale" if is_stale else hb.status
                    summary = WorkerHeartbeatSummaryResponse(
                        worker_id=hb.worker_id,
                        status=hb.status,
                        effective_status=effective_status,
                        is_stale=is_stale,
                        started_at=started_utc,
                        last_heartbeat_at=last_hb_utc,
                        last_reconcile_at=_normalize_optional_utc(hb.last_reconcile_at),
                        av_engine_version=hb.av_engine_version,
                        av_signature_date=_normalize_optional_utc(hb.av_signature_date),
                        av_freshness_ok=bool(hb.av_freshness_ok),
                        inflight_jobs=max(0, int(hb.inflight_jobs)),
                        version=hb.version,
                    )
                    workers.append(summary)
                    if not is_stale and not is_stopped:
                        active_workers.append(summary)
        except SQLAlchemyError as exc:
            logger.warning(
                "admin_worker_health_db_unavailable",
                actor_user_id=str(actor_user_id),
                request_id=request_id,
                error_type=type(exc).__name__,
            )
            raise ExternalServiceUnavailableError(
                "Worker health telemetry is temporarily unavailable."
            ) from None

        total_jobs = sum(counts_map.values())
        queue_counts = WorkerQueueCountsResponse(
            queued=counts_map.get(WorkerJobStatus.QUEUED.value, 0),
            leased=counts_map.get(WorkerJobStatus.LEASED.value, 0),
            succeeded=counts_map.get(WorkerJobStatus.SUCCEEDED.value, 0),
            failed=counts_map.get(WorkerJobStatus.FAILED.value, 0),
            dead_letter=counts_map.get(WorkerJobStatus.DEAD_LETTER.value, 0),
            cancelled=counts_map.get(WorkerJobStatus.CANCELLED.value, 0),
            total=total_jobs,
        )

        overall_status: Literal["healthy", "degraded", "unavailable"]
        if not active_workers:
            overall_status = "unavailable"
        elif (
            not any_stale_unstopped
            and all(
                w.status == WorkerHeartbeatStatus.HEALTHY.value and w.av_freshness_ok
                for w in active_workers
            )
            and queue_counts.dead_letter == 0
        ):
            overall_status = "healthy"
        else:
            overall_status = "degraded"

        logger.info(
            "admin_worker_health_viewed",
            actor_user_id=str(actor_user_id),
            request_id=request_id,
            overall_status=overall_status,
            worker_count=len(workers),
            dead_letter=queue_counts.dead_letter,
        )
        return AdminWorkerHealthResponse(
            overall_status=overall_status,
            observed_at=observed_at,
            stale_after_seconds=stale_after_seconds,
            av_max_signature_age_hours=settings.av_max_signature_age_hours,
            queue_counts=queue_counts,
            workers=workers,
        )

    async def list_worker_jobs(
        self,
        *,
        actor_user_id: uuid.UUID,
        status: WorkerJobStatus | None = None,
        job_type: WorkerJobType | None = None,
        request_id_filter: str | None = None,
        limit: int = 25,
        offset: int = 0,
        trace_request_id: str | None = None,
    ) -> AdminWorkerJobListResponse:
        """Read-only paginated worker_jobs summary strictly excluding payloads/keys/PII."""
        bounded_limit = min(100, max(1, limit))
        bounded_offset = max(0, offset)
        status_str = status.value if status is not None else None
        job_type_str = job_type.value if job_type is not None else None

        items: list[AdminWorkerJobSummaryResponse] = []
        total = 0
        try:
            async with AsyncUnitOfWork() as uow:
                job_repo = WorkerJobRepository(uow.repo_session)
                rows, total = await job_repo.list_jobs_for_admin(
                    status=status_str,
                    job_type=job_type_str,
                    request_id=request_id_filter,
                    limit=bounded_limit,
                    offset=bounded_offset,
                )
                for job in rows:
                    items.append(_to_worker_job_summary(job))
        except SQLAlchemyError as exc:
            logger.warning(
                "admin_worker_jobs_db_unavailable",
                actor_user_id=str(actor_user_id),
                request_id=trace_request_id,
                error_type=type(exc).__name__,
            )
            raise ExternalServiceUnavailableError(
                "Worker job listing is temporarily unavailable."
            ) from None

        logger.info(
            "admin_worker_jobs_listed",
            actor_user_id=str(actor_user_id),
            request_id=trace_request_id,
            status_filter=status_str,
            job_type_filter=job_type_str,
            returned=len(items),
            total=total,
        )
        return AdminWorkerJobListResponse(
            items=items,
            limit=bounded_limit,
            offset=bounded_offset,
            total=total,
        )

    async def _validate_and_prepare_retry_domain_safety(
        self,
        *,
        job: WorkerJob,
        parsed_job_type: WorkerJobType,
        storage_repo: StorageRepository,
        now: datetime,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Enforce asset quarantine/infected/DPDP/legal-hold/DPO invariants before retry."""
        payload = job.payload_json if isinstance(job.payload_json, dict) else {}
        extra_before: dict[str, Any] = {}
        extra_after: dict[str, Any] = {}

        if parsed_job_type == WorkerJobType.SCAN_AND_SANITIZE_ASSET:
            raw_asset_id = payload.get("asset_id")
            try:
                asset_id = uuid.UUID(str(raw_asset_id))
            except (ValueError, TypeError):
                raise ConflictError(
                    "Scan job payload does not reference a valid storage asset UUID."
                ) from None

            asset = await storage_repo.get_by_id_for_update(asset_id)
            if asset is None or asset.deleted_at is not None or asset.upload_status == "deleted":
                raise ConflictError("Cannot retry scan job for a missing or deleted asset.")
            if asset.owner_access_revoked:
                raise ConflictError(
                    "Cannot retry scan job for a DPDP consent-revoked asset."
                )
            if asset.upload_status != "verified":
                raise ConflictError(
                    "Cannot retry scan job unless asset upload_status is verified."
                )
            if asset.scan_status == "infected" or asset.verification_status == "quarantined":
                raise ConflictError(
                    "Cannot retry scan job for an infected or quarantined asset."
                )

            content_type = (asset.detected_content_type or asset.declared_content_type).lower()
            is_image = content_type.startswith("image/") or asset.category in _IMAGE_CATEGORIES
            if asset.scan_status == "clean" and (not is_image or asset.metadata_stripped):
                raise ConflictError(
                    "Storage asset has already completed security verification."
                )

            extra_before["asset_id"] = str(asset_id)
            extra_before["asset_scan_status"] = asset.scan_status
            extra_after["asset_id"] = str(asset_id)
            if asset.scan_status == "failed":
                reset_ok = await storage_repo.cas_reset_failed_scan_to_pending(
                    asset_id=asset_id, now=now
                )
                if not reset_ok:
                    raise ConflictError(
                        "Storage asset state changed concurrently; retry aborted."
                    )
                extra_after["asset_scan_status"] = "pending"
            else:
                extra_after["asset_scan_status"] = asset.scan_status

        elif parsed_job_type == WorkerJobType.PURGE_R2_OBJECT:
            settings = get_settings()
            bucket = payload.get("bucket")
            object_key = payload.get("object_key")
            raw_reason = payload.get("reason")
            if (
                not isinstance(bucket, str)
                or not bucket.strip()
                or not isinstance(object_key, str)
                or not object_key.startswith(("quarantine/", "private/"))
                or ".." in PurePosixPath(object_key).parts
            ):
                raise ConflictError(
                    "Purge job payload does not target a valid scoped storage object."
                )
            if not isinstance(raw_reason, str) or raw_reason not in _ALLOWLISTED_PURGE_REASONS:
                raise ConflictError(
                    "Purge job reason is not eligible for administrative retry."
                )

            purge_asset_id = _parse_strict_purge_asset_id(payload.get("asset_id"))
            is_scratch = raw_reason in _SCRATCH_CLEANUP_REASONS
            if is_scratch and not (
                object_key.startswith("private/") and object_key.endswith("-clean")
            ):
                raise ConflictError(
                    "Scratch cleanup purge retry applies only to private *-clean artifacts."
                )
            if not is_scratch and purge_asset_id is None:
                raise ConflictError(
                    "Asset-linked purge retry requires a valid target asset_id UUID."
                )

            if raw_reason == "superseded_original":
                dpo_ok = is_superseded_original_purge_authorized(
                    technical_flag_enabled=settings.dpo_retention_policy_approved,
                    approval_reference=settings.dpo_retention_approval_reference,
                    approved_at_raw=settings.dpo_retention_approved_at,
                    approved_by_role=settings.dpo_retention_approved_by_role,
                    policy_sha256=settings.dpo_retention_policy_sha256,
                )
                if not dpo_ok:
                    raise ConflictError(
                        "Superseded original purge retry requires verified DPO retention approval."
                    )

            if await storage_repo.has_active_object_reference(
                bucket=bucket, object_key=object_key
            ):
                raise ConflictError(
                    "Refusing purge retry while object is referenced by an active storage record."
                )

            if not is_scratch and purge_asset_id is not None:
                asset_row = await storage_repo.get_by_id_for_update(purge_asset_id)
                if asset_row is not None:
                    if asset_row.legal_hold:
                        raise ConflictError(
                            "Cannot retry purge job while asset holds active legal_hold."
                        )
                    ret_until = _normalize_optional_utc(asset_row.retention_until)
                    if ret_until is not None and ret_until > now:
                        raise ConflictError(
                            "Cannot retry purge job while asset holds active retention."
                        )
                extra_before["asset_id"] = str(purge_asset_id)
                extra_after["asset_id"] = str(purge_asset_id)
            extra_before["purge_reason"] = raw_reason
            extra_after["purge_reason"] = raw_reason

        return extra_before, extra_after

    async def retry_worker_job(
        self,
        *,
        actor_user_id: uuid.UUID,
        job_id: uuid.UUID,
        payload: AdminWorkerJobRetryRequest,
        request_id: str | None,
    ) -> AdminWorkerJobRetryResponse:
        """Safely requeue a failed or dead_letter worker job with row lock & immutable audit."""
        clean_reason = assert_no_raw_pii_in_text(payload.reason)
        now = datetime.now(UTC)

        try:
            async with AsyncUnitOfWork() as uow:
                job_repo = WorkerJobRepository(uow.repo_session)
                storage_repo = StorageRepository(uow.repo_session)
                audit_repo = AdminAuditRepository(uow.repo_session)

                job = await job_repo.get_by_id_for_update(job_id)
                if job is None:
                    raise NotFoundError("Worker job not found.")

                prior_status = job.status
                if prior_status not in {
                    WorkerJobStatus.DEAD_LETTER.value,
                    WorkerJobStatus.FAILED.value,
                }:
                    raise ConflictError(
                        f"Worker job in status '{prior_status}' is not eligible for retry."
                    )

                try:
                    parsed_job_type = WorkerJobType(job.job_type)
                except ValueError:
                    raise ConflictError(
                        "Unsupported worker job type cannot be retried."
                    ) from None

                if job.idempotency_key is not None:
                    active_match = await job_repo.get_active_by_idempotency_key(
                        job.idempotency_key
                    )
                    if active_match is not None and active_match.id != job.id:
                        raise ConflictError(
                            "An active or succeeded job already holds this idempotency key."
                        )

                extra_before, extra_after = await self._validate_and_prepare_retry_domain_safety(
                    job=job,
                    parsed_job_type=parsed_job_type,
                    storage_repo=storage_repo,
                    now=now,
                )

                before_state = assert_no_raw_pii_in_mapping(
                    {
                        "job_id": str(job.id),
                        "job_type": job.job_type,
                        "status": prior_status,
                        "attempts": job.attempts,
                        "max_attempts": job.max_attempts,
                        "last_error_code": job.last_error_code,
                        **extra_before,
                    }
                )
                after_state = assert_no_raw_pii_in_mapping(
                    {
                        "job_id": str(job.id),
                        "job_type": job.job_type,
                        "status": WorkerJobStatus.QUEUED.value,
                        "attempts": 0,
                        "max_attempts": job.max_attempts,
                        "last_error_code": None,
                        **extra_after,
                    }
                )

                won_cas = await job_repo.requeue_terminal_job_cas(
                    job_id=job.id,
                    expected_status=prior_status,
                    now=now,
                    request_id=request_id,
                )
                if not won_cas:
                    raise ConflictError(
                        "Worker job retry conflicted with a concurrent state change."
                    )

                audit_row = await audit_repo.append_record(
                    actor_user_id=actor_user_id,
                    action="worker_job_retry",
                    target_entity="worker_job",
                    target_id=str(job.id),
                    reason=clean_reason,
                    before_state=before_state,
                    after_state=after_state,
                    request_id=request_id,
                )

                refreshed_job = await job_repo.get_by_id(job.id, populate_existing=True)
                if refreshed_job is None:  # pragma: no cover - row was just locked & updated
                    raise NotFoundError("Worker job not found after requeue.")
                job_summary = _to_worker_job_summary(refreshed_job)
                audit_id = audit_row.id
                await uow.commit()
        except (ConflictError, DomainValidationError, NotFoundError):
            raise
        except IntegrityError as exc:
            raise map_integrity_error(exc) from None
        except SQLAlchemyError as exc:
            logger.critical(
                "audit_persistence_failed",
                operation="worker_job_retry",
                actor_user_id=str(actor_user_id),
                target_job_id=str(job_id),
                request_id=request_id,
                error_type=type(exc).__name__,
            )
            raise ExternalServiceUnavailableError(
                "Worker job retry failed because required administrative audit could not persist."
            ) from None

        logger.info(
            "admin_worker_job_retried",
            actor_user_id=str(actor_user_id),
            job_id=str(job_id),
            job_type=job_summary.job_type,
            prior_status=prior_status,
            audit_record_id=str(audit_id),
            request_id=request_id,
        )
        return AdminWorkerJobRetryResponse(job=job_summary, audit_record_id=audit_id)

    async def list_users(
        self, *, limit: int = 25, offset: int = 0
    ) -> AdminUserListResponse:
        from app.core.security import mask_phone_e164

        async with AsyncUnitOfWork() as uow:
            base = select(User).where(User.anonymized_at.is_(None))
            total = int(
                (
                    await uow.repo_session.execute(
                        select(func.count()).select_from(base.subquery())
                    )
                ).scalar_one()
                or 0
            )
            users = list(
                (
                    await uow.repo_session.scalars(
                        base.options(selectinload(User.roles), selectinload(User.profile))
                        .order_by(User.created_at.desc(), User.id.desc())
                        .limit(limit)
                        .offset(offset)
                    )
                ).all()
            )
            items = [
                AdminUserSummaryResponse(
                    user_id=u.id,
                    phone_masked=mask_phone_e164(u.phone_e164) if u.phone_e164 else None,
                    email_domain=(u.email.split("@", 1)[1] if u.email and "@" in u.email else None),
                    is_active=u.is_active,
                    is_phone_verified=u.is_phone_verified,
                    roles=sorted(r.role_code for r in u.roles),
                    state_code=u.profile.state_code if u.profile else None,
                    preferred_language=(
                        u.profile.preferred_language if u.profile else "en"
                    ),
                    created_at=_normalize_utc(u.created_at),
                )
                for u in users
            ]
            return AdminUserListResponse(items=items, total=total, limit=limit, offset=offset)

    async def set_user_active_status(
        self,
        *,
        actor_user_id: uuid.UUID,
        target_user_id: uuid.UUID,
        payload: AdminUserStatusRequest,
        request_id: str | None,
    ) -> AdminUserStatusResponse:
        clean_reason = assert_no_raw_pii_in_text(payload.reason)
        if target_user_id == actor_user_id and not payload.is_active:
            raise ConflictError("Administrators cannot suspend their own account.")
        now = datetime.now(UTC)
        async with AsyncUnitOfWork() as uow:
            user_repo = UserRepository(uow.repo_session)
            token_repo = RefreshTokenRepository(uow.repo_session)
            audit_repo = AdminAuditRepository(uow.repo_session)

            target = await user_repo.get_by_id_with_roles(target_user_id)
            if target is None or target.anonymized_at is not None:
                raise NotFoundError("Target user not found.")

            before = assert_no_raw_pii_in_mapping(
                {"user_id": str(target.id), "is_active": target.is_active}
            )
            after = assert_no_raw_pii_in_mapping(
                {"user_id": str(target.id), "is_active": payload.is_active}
            )
            target.is_active = payload.is_active
            target.updated_at = now
            if not payload.is_active:
                target.token_version += 1
                await token_repo.revoke_all_for_user(
                    user_id=target.id,
                    revoked_at=now,
                    revoked_reason="admin_suspended",
                )
            audit = await audit_repo.append_record(
                actor_user_id=actor_user_id,
                action="admin_user_status_updated",
                target_entity="user",
                target_id=str(target.id),
                reason=clean_reason,
                before_state=before,
                after_state=after,
                request_id=request_id,
            )
            resp = AdminUserStatusResponse(
                user_id=target.id,
                is_active=target.is_active,
                audit_record_id=audit.id,
            )
            await uow.commit()
            return resp

    async def list_listings_for_moderation(
        self,
        *,
        marketplace_type: Literal["agricultural", "commercial"] | None = None,
        moderation_status: str | None = None,
        limit: int = 25,
        offset: int = 0,
    ) -> AdminListingListResponse:
        async with AsyncUnitOfWork() as uow:
            base = select(Property).where(Property.deleted_at.is_(None))
            if marketplace_type is not None:
                base = base.where(Property.marketplace_type == marketplace_type)
            if moderation_status is not None:
                base = base.where(Property.moderation_status == moderation_status)
            total = int(
                (
                    await uow.repo_session.execute(
                        select(func.count()).select_from(base.subquery())
                    )
                ).scalar_one()
                or 0
            )
            rows = list(
                (
                    await uow.repo_session.scalars(
                        base.order_by(Property.updated_at.desc(), Property.id.desc())
                        .limit(limit)
                        .offset(offset)
                    )
                ).all()
            )
            items = [
                AdminListingSummaryResponse(
                    id=p.id,
                    owner_user_id=p.owner_user_id,
                    marketplace_type=p.marketplace_type,
                    title=p.title,
                    status=p.status,
                    moderation_status=p.moderation_status,
                    moderation_notes=p.moderation_notes,
                    verification_tier=p.verification_tier,
                    state_code=p.state_code,
                    locality_text=p.locality_text,
                    expected_rent_inr=str(p.expected_rent_inr),
                    rent_period=p.rent_period,
                    created_at=_normalize_utc(p.created_at),
                    updated_at=_normalize_utc(p.updated_at),
                )
                for p in rows
            ]
            return AdminListingListResponse(items=items, total=total, limit=limit, offset=offset)

    async def moderate_listing(
        self,
        *,
        actor_user_id: uuid.UUID,
        property_id: uuid.UUID,
        payload: AdminListingModerateRequest,
        request_id: str | None,
    ) -> AdminListingModerateResponse:
        clean_reason = assert_no_raw_pii_in_text(payload.reason)
        now = datetime.now(UTC)
        async with AsyncUnitOfWork() as uow:
            prop_repo = PropertyRepository(uow.repo_session)
            audit_repo = AdminAuditRepository(uow.repo_session)
            notif_repo = InAppNotificationRepository(uow.repo_session)

            prop = await prop_repo.get_by_id_for_update(property_id)
            if prop is None:
                raise NotFoundError("Property listing not found.")

            before = assert_no_raw_pii_in_mapping(
                {
                    "property_id": str(prop.id),
                    "moderation_status": prop.moderation_status,
                    "verification_tier": prop.verification_tier,
                    "status": prop.status,
                }
            )
            prop.moderation_status = payload.moderation_status
            prop.moderation_notes = clean_reason
            prop.moderated_by_user_id = actor_user_id
            prop.moderated_at = now
            prop.updated_at = now
            if payload.verification_tier is not None:
                prop.verification_tier = payload.verification_tier
            if payload.moderation_status == "rejected" and prop.status == "published":
                prop.status = "paused"

            after = assert_no_raw_pii_in_mapping(
                {
                    "property_id": str(prop.id),
                    "moderation_status": prop.moderation_status,
                    "verification_tier": prop.verification_tier,
                    "status": prop.status,
                }
            )
            audit = await audit_repo.append_record(
                actor_user_id=actor_user_id,
                action="admin_listing_moderated",
                target_entity="property",
                target_id=str(prop.id),
                reason=clean_reason,
                before_state=before,
                after_state=after,
                request_id=request_id,
            )
            await notif_repo.create_notification(
                user_id=prop.owner_user_id,
                notification_type="listing_moderated",
                title=f"Listing update: {prop.title[:100]}",
                body=(
                    f"Moderation status: {prop.moderation_status} · "
                    f"Verification tier: {prop.verification_tier}."
                ),
                entity_type="property",
                entity_id=str(prop.id),
            )
            await uow.flush()
            result = AdminListingModerateResponse(
                listing=AdminListingSummaryResponse(
                    id=prop.id,
                    owner_user_id=prop.owner_user_id,
                    marketplace_type=prop.marketplace_type,
                    title=prop.title,
                    status=prop.status,
                    moderation_status=prop.moderation_status,
                    moderation_notes=prop.moderation_notes,
                    verification_tier=prop.verification_tier,
                    state_code=prop.state_code,
                    locality_text=prop.locality_text,
                    expected_rent_inr=str(prop.expected_rent_inr),
                    rent_period=prop.rent_period,
                    created_at=_normalize_utc(prop.created_at),
                    updated_at=_normalize_utc(prop.updated_at),
                ),
                audit_record_id=audit.id,
            )
            await uow.commit()
            return result

    async def list_storage_assets_for_admin(
        self,
        *,
        verification_status: str | None = None,
        scan_status: str | None = None,
        limit: int = 25,
        offset: int = 0,
    ) -> AdminStorageAssetListResponse:
        async with AsyncUnitOfWork() as uow:
            base = select(StorageObject).where(
                StorageObject.deleted_at.is_(None),
                StorageObject.upload_status != "deleted",
            )
            if verification_status is not None:
                base = base.where(StorageObject.verification_status == verification_status)
            if scan_status is not None:
                base = base.where(StorageObject.scan_status == scan_status)
            total = int(
                (
                    await uow.repo_session.execute(
                        select(func.count()).select_from(base.subquery())
                    )
                ).scalar_one()
                or 0
            )
            rows = list(
                (
                    await uow.repo_session.scalars(
                        base.order_by(StorageObject.created_at.desc(), StorageObject.id.desc())
                        .limit(limit)
                        .offset(offset)
                    )
                ).all()
            )
            items = [
                AdminStorageAssetSummaryResponse(
                    asset_id=a.id,
                    owner_user_id=a.owner_user_id,
                    category=a.category,
                    storage_stage=a.storage_stage,
                    visibility=a.visibility,
                    upload_status=a.upload_status,
                    verification_status=a.verification_status,
                    scan_status=a.scan_status,
                    metadata_stripped=bool(a.metadata_stripped),
                    legal_hold=bool(a.legal_hold),
                    created_at=_normalize_utc(a.created_at),
                )
                for a in rows
            ]
            return AdminStorageAssetListResponse(
                items=items, total=total, limit=limit, offset=offset
            )

    async def set_storage_asset_visibility(
        self,
        *,
        actor_user_id: uuid.UUID,
        asset_id: uuid.UUID,
        payload: AdminStorageVisibilityRequest,
        request_id: str | None,
    ) -> AdminStorageVisibilityResponse:
        clean_reason = assert_no_raw_pii_in_text(payload.reason)
        async with AsyncUnitOfWork() as uow:
            storage_repo = StorageRepository(uow.repo_session)
            audit_repo = AdminAuditRepository(uow.repo_session)
            notif_repo = InAppNotificationRepository(uow.repo_session)

            asset = await storage_repo.get_by_id_for_update(asset_id)
            if asset is None or asset.deleted_at is not None or asset.upload_status == "deleted":
                raise NotFoundError("Storage asset not found.")

            if payload.visibility == "public_approved":
                if asset.category not in {"crop_farm_photo", "general_attachment"}:
                    raise ForbiddenError(
                        "Only property photo assets may be marked public_approved."
                    )
                assert_asset_eligible_for_access(asset, conflict_on_pending=False)

            before = assert_no_raw_pii_in_mapping(
                {"asset_id": str(asset.id), "visibility": asset.visibility}
            )
            asset.visibility = payload.visibility
            after = assert_no_raw_pii_in_mapping(
                {"asset_id": str(asset.id), "visibility": asset.visibility}
            )
            audit = await audit_repo.append_record(
                actor_user_id=actor_user_id,
                action="admin_storage_visibility_updated",
                target_entity="storage_object",
                target_id=str(asset.id),
                reason=clean_reason,
                before_state=before,
                after_state=after,
                request_id=request_id,
            )
            await notif_repo.create_notification(
                user_id=asset.owner_user_id,
                notification_type="verification_updated",
                title="Document verification status updated",
                body=f"Your uploaded asset visibility is now '{asset.visibility}'.",
                entity_type="storage_object",
                entity_id=str(asset.id),
            )
            resp = AdminStorageVisibilityResponse(
                asset_id=asset.id,
                visibility=asset.visibility,
                audit_record_id=audit.id,
            )
            await uow.commit()
            return resp
