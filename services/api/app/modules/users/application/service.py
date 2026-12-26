"""Application services for self-service profiles and DPDP consent withdrawal."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime

from sqlalchemy.exc import SQLAlchemyError

from app.core.config import Settings, get_settings
from app.core.errors import (
    DomainValidationError,
    ExternalServiceUnavailableError,
    ForbiddenError,
    NotFoundError,
)
from app.core.logging import get_logger
from app.core.security import mask_phone_e164
from app.core.uow import AsyncUnitOfWork, SqlAlchemyUnitOfWork
from app.modules.admin.infrastructure.repository import AdminAuditRepository
from app.modules.auth.infrastructure.repository import AuthAuditRepository, RefreshTokenRepository
from app.modules.notifications.infrastructure.repository import OutboxRepository
from app.modules.storage.application.service import assert_valid_avatar_asset
from app.modules.storage.domain.policies import make_purge_job_idempotency_key
from app.modules.storage.domain.storage_client import ObjectStorageClient
from app.modules.storage.infrastructure.r2_client import (
    DisabledR2ObjectStorageClient,
    build_r2_storage_client,
)
from app.modules.storage.infrastructure.repository import (
    StorageAccessLogRepository,
    StorageRepository,
)
from app.modules.users.domain.schemas import (
    ONBOARDING_ALLOWED_ROLES,
    ONBOARDING_FORBIDDEN_ROLES,
    OnboardingRoleUpdateRequest,
    UserMeResponse,
    UserMeUpdateRequest,
    WithdrawConsentResponse,
)
from app.modules.users.infrastructure.models import User, UserProfile
from app.modules.users.infrastructure.repository import UserRepository
from app.modules.worker.domain.schemas import WorkerJobType
from app.modules.worker.infrastructure.repository import WorkerJobRepository

logger = get_logger(__name__)


def _to_user_me_response(
    user: User,
    profile: UserProfile,
    *,
    roles_override: list[str] | None = None,
) -> UserMeResponse:
    roles = (
        roles_override
        if roles_override is not None
        else sorted(r.role_code for r in user.roles)
    )
    return UserMeResponse(
        user_id=user.id,
        phone_masked=mask_phone_e164(user.phone_e164) if user.phone_e164 else None,
        email=user.email,
        is_phone_verified=user.is_phone_verified,
        is_active=user.is_active,
        roles=roles,
        full_name=profile.full_name,
        preferred_language=profile.preferred_language,
        state_code=profile.state_code,
        district_code=profile.district_code,
        pincode=profile.pincode,
        avatar_asset_id=profile.avatar_asset_id,
        dpdp_consent_version=profile.dpdp_consent_version,
        dpdp_consented_at=profile.dpdp_consented_at,
        dpdp_withdrawn_at=profile.dpdp_withdrawn_at,
        created_at=user.created_at,
    )


class UserProfileService:
    """Orchestrates `/users/me` reads, Pan-India location validation, and DPDP erasure."""

    def __init__(
        self,
        *,
        storage_client: ObjectStorageClient | None = None,
        client_factory: Callable[[Settings], ObjectStorageClient] | None = None,
        uow_factory: Callable[[], SqlAlchemyUnitOfWork] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._storage_client = storage_client
        self._client_factory = client_factory or build_r2_storage_client
        self._uow_factory = uow_factory or AsyncUnitOfWork
        self._clock = clock or (lambda: datetime.now(UTC))

    def _get_storage_client(self, settings: Settings) -> ObjectStorageClient:
        if self._storage_client is not None:
            return self._storage_client
        return self._client_factory(settings)

    async def get_me(self, user_id: uuid.UUID) -> UserMeResponse:
        async with self._uow_factory() as uow:
            repo = UserRepository(uow.repo_session)
            user = await repo.get_by_id_with_roles(user_id)
            if user is None or not user.is_active or user.anonymized_at is not None:
                raise NotFoundError("Authenticated user profile not found.")
            profile = user.profile or await repo.add_profile(
                UserProfile(user_id=user.id, full_name="", preferred_language="en")
            )
            return _to_user_me_response(user, profile)

    async def update_me(
        self,
        *,
        user_id: uuid.UUID,
        payload: UserMeUpdateRequest,
    ) -> UserMeResponse:
        async with self._uow_factory() as uow:
            repo = UserRepository(uow.repo_session)
            storage_repo = StorageRepository(uow.repo_session)
            user = await repo.get_by_id_with_roles(user_id)
            if user is None or not user.is_active or user.anonymized_at is not None:
                raise NotFoundError("Authenticated user profile not found.")

            profile = user.profile
            if profile is None:
                profile = await repo.add_profile(
                    UserProfile(user_id=user.id, full_name="", preferred_language="en")
                )

            target_state = (
                payload.state_code if payload.state_code is not None else profile.state_code
            )
            target_district = (
                payload.district_code
                if payload.district_code is not None
                else profile.district_code
            )
            if target_state is not None and not await repo.state_exists(target_state):
                raise DomainValidationError(f"Unknown Indian state/UT code: '{target_state}'.")

            if target_district is not None:
                if target_state is None:
                    raise DomainValidationError(
                        "state_code is required when specifying district_code."
                    )
                if not await repo.district_exists_in_state(
                    district_code=target_district, state_code=target_state
                ):
                    raise DomainValidationError(
                        f"District '{target_district}' does not belong to state '{target_state}'."
                    )

            if "avatar_asset_id" in payload.model_fields_set:
                if payload.avatar_asset_id is None:
                    profile.avatar_asset_id = None
                else:
                    asset = await storage_repo.get_by_id_for_update(payload.avatar_asset_id)
                    assert_valid_avatar_asset(asset, owner_user_id=user.id)
                    profile.avatar_asset_id = payload.avatar_asset_id

            if payload.full_name is not None:
                profile.full_name = payload.full_name
            if payload.preferred_language is not None:
                profile.preferred_language = payload.preferred_language
            if payload.state_code is not None:
                # Clear stale district if state changed and caller did not supply a new district
                if payload.district_code is None and profile.state_code != payload.state_code:
                    profile.district_code = None
                profile.state_code = payload.state_code
            if payload.district_code is not None:
                profile.district_code = payload.district_code
            if payload.pincode is not None:
                profile.pincode = payload.pincode
            if payload.dpdp_consent_version is not None:
                profile.dpdp_consent_version = payload.dpdp_consent_version
                profile.dpdp_consented_at = self._clock()
                profile.dpdp_withdrawn_at = None

            await uow.commit()
            return _to_user_me_response(user, profile)

    async def update_onboarding_role(
        self,
        *,
        user_id: uuid.UUID,
        payload: OnboardingRoleUpdateRequest,
        request_id: str | None,
    ) -> UserMeResponse:
        """Select self-service marketplace role (`farmer`|`landowner`|`business`) safely."""
        role_code = payload.role_code.strip().lower()
        if role_code in ONBOARDING_FORBIDDEN_ROLES:
            raise ForbiddenError(
                "Privileged roles ('verifier', 'admin') cannot be self-assigned during onboarding."
            )
        if role_code not in ONBOARDING_ALLOWED_ROLES:
            raise DomainValidationError(
                f"Unsupported onboarding role_code: '{payload.role_code}'."
            )

        now = self._clock()
        try:
            async with self._uow_factory() as uow:
                user_repo = UserRepository(uow.repo_session)
                admin_audit_repo = AdminAuditRepository(uow.repo_session)
                auth_audit_repo = AuthAuditRepository(uow.repo_session)
                outbox_repo = OutboxRepository(uow.repo_session)

                user = await user_repo.get_by_id_with_roles(user_id)
                if user is None or not user.is_active or user.anonymized_at is not None:
                    raise NotFoundError("Authenticated user profile not found.")

                profile = user.profile
                if profile is None:
                    profile = await user_repo.add_profile(
                        UserProfile(user_id=user.id, full_name="", preferred_language="en")
                    )

                role_catalog = await user_repo.get_role(role_code)
                if role_catalog is None:
                    raise NotFoundError(f"Role '{role_code}' does not exist in role catalog.")

                before_roles = sorted(r.role_code for r in user.roles)
                roles_to_revoke = sorted(
                    (set(before_roles) & ONBOARDING_ALLOWED_ROLES) - {role_code}
                )
                for old_role in roles_to_revoke:
                    await user_repo.revoke_role(user_id=user.id, role_code=old_role)

                if role_code not in before_roles:
                    await user_repo.assign_role(
                        user_id=user.id,
                        role_code=role_code,
                        assigned_by=user.id,
                        assigned_reason=f"Self-service onboarding role selection: {role_code}",
                    )

                after_roles = sorted(
                    (set(before_roles) - (ONBOARDING_ALLOWED_ROLES - {role_code})) | {role_code}
                )
                if after_roles != before_roles:
                    await user_repo.increment_token_version(user.id)

                await admin_audit_repo.append_record(
                    actor_user_id=user.id,
                    action="onboarding_role_updated",
                    target_entity="user",
                    target_id=str(user.id),
                    reason=f"Self-service onboarding role updated to '{role_code}'",
                    before_state={"user_id": str(user.id), "roles": before_roles},
                    after_state={"user_id": str(user.id), "roles": after_roles},
                    request_id=request_id,
                )
                await auth_audit_repo.record(
                    event_type="onboarding_role_updated",
                    outcome="succeeded",
                    user_id=user.id,
                    request_id=request_id,
                    detail={
                        "role_code": role_code,
                        "before_roles": before_roles,
                        "after_roles": after_roles,
                    },
                )
                await outbox_repo.add_event(
                    aggregate_type="user",
                    aggregate_id=str(user.id),
                    event_type="UserOnboardingRoleUpdated",
                    payload={
                        "user_id": str(user.id),
                        "role_code": role_code,
                        "roles": after_roles,
                        "updated_at": now.isoformat(),
                    },
                    status="pending",
                    request_id=request_id,
                )
                await uow.commit()
        except (NotFoundError, DomainValidationError, ForbiddenError):
            raise
        except SQLAlchemyError as exc:
            logger.critical(
                "audit_persistence_failed",
                operation="onboarding_role_updated",
                user_id=str(user_id),
                request_id=request_id,
                error_type=type(exc).__name__,
            )
            raise ExternalServiceUnavailableError(
                "Onboarding role update failed because required audit state could not persist."
            ) from None

        return _to_user_me_response(user, profile, roles_override=after_roles)

    async def withdraw_consent(
        self,
        *,
        user_id: uuid.UUID,
        request_id: str | None,
    ) -> WithdrawConsentResponse:
        """Anonymize PII and revoke tokens & unheld/held assets while keeping audit UUID shell."""
        now = self._clock()
        settings = get_settings()
        client = self._get_storage_client(settings)
        purge_targets: list[tuple[uuid.UUID, str, str, str]] = []

        try:
            async with self._uow_factory() as uow:
                user_repo = UserRepository(uow.repo_session)
                token_repo = RefreshTokenRepository(uow.repo_session)
                auth_audit_repo = AuthAuditRepository(uow.repo_session)
                admin_audit_repo = AdminAuditRepository(uow.repo_session)
                outbox_repo = OutboxRepository(uow.repo_session)
                storage_repo = StorageRepository(uow.repo_session)
                storage_log_repo = StorageAccessLogRepository(uow.repo_session)

                user = await user_repo.get_by_id_with_roles(user_id)
                if user is None or not user.is_active or user.anonymized_at is not None:
                    raise NotFoundError("Active user account not found.")

                # Deterministic ORDER BY id ASC row locking prevents deadlocks with /complete
                locked_assets = await storage_repo.lock_all_for_owner_ordered(user.id)
                worker_repo = WorkerJobRepository(uow.repo_session) if locked_assets else None
                held_revoked_count = 0
                unheld_deleted_count = 0
                for asset in locked_assets:
                    if asset.deleted_at is not None or asset.upload_status == "deleted":
                        continue
                    if worker_repo is not None:
                        await worker_repo.cancel_queued_by_idempotency_prefix(
                            key_prefix=f"scan:{asset.id}:",
                            now=now,
                        )
                    ret = asset.retention_until
                    if ret is not None and ret.tzinfo is None:
                        ret = ret.replace(tzinfo=UTC)
                    is_held = bool(asset.legal_hold or (ret is not None and ret > now))
                    if is_held:
                        asset.owner_access_revoked = True
                        asset.verifying_lease_token = None
                        asset.verifying_until = None
                        asset.original_filename = "[ERASED]"
                        asset.updated_at = now
                        held_revoked_count += 1
                    else:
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
                        unheld_deleted_count += 1
                        purge_idemp = make_purge_job_idempotency_key(bucket, old_key)
                        purge_targets.append((asset.id, bucket, old_key, purge_idemp))
                        if worker_repo is not None:
                            await worker_repo.enqueue_job(
                                job_type=WorkerJobType.PURGE_R2_OBJECT.value,
                                payload={
                                    "bucket": bucket,
                                    "object_key": old_key,
                                    "asset_id": str(asset.id),
                                    "reason": "dpdp_consent_withdrawn",
                                },
                                idempotency_key=purge_idemp,
                                request_id=request_id,
                                now=now,
                                on_conflict="return_existing",
                            )
                        await storage_log_repo.record(
                            asset_id=asset.id,
                            actor_user_id=user.id,
                            action="deleted",
                            outcome="succeeded",
                            request_id=request_id,
                            detail={"reason": "dpdp_consent_withdrawn"},
                        )

                await token_repo.revoke_all_for_user(
                    user_id=user.id,
                    revoked_at=now,
                    revoked_reason="dpdp_consent_withdrawn",
                )
                await user_repo.anonymize_identity(user_id=user.id, withdrawn_at=now)
                await admin_audit_repo.append_record(
                    actor_user_id=user.id,
                    action="dpdp_consent_withdrawn",
                    target_entity="user",
                    target_id=str(user.id),
                    reason="Data principal withdrew DPDP consent and triggered PII erasure",
                    before_state={"user_id": str(user.id), "status": "active"},
                    after_state={
                        "user_id": str(user.id),
                        "status": "anonymized",
                        "held_assets_revoked": held_revoked_count,
                        "unheld_assets_deleted": unheld_deleted_count,
                    },
                    request_id=request_id,
                )
                await auth_audit_repo.record(
                    event_type="consent_withdrawn",
                    outcome="anonymized",
                    user_id=user.id,
                    request_id=request_id,
                    detail={"user_id": str(user.id)},
                )
                await outbox_repo.add_event(
                    aggregate_type="user",
                    aggregate_id=str(user.id),
                    event_type="AccountAnonymizationRequested",
                    payload={"user_id": str(user.id), "status": "anonymized"},
                    status="pending",
                    request_id=request_id,
                )
                await uow.commit()
        except (NotFoundError, DomainValidationError, ForbiddenError):
            raise
        except SQLAlchemyError as exc:
            logger.critical(
                "audit_persistence_failed",
                operation="dpdp_consent_withdrawn",
                user_id=str(user_id),
                request_id=request_id,
                error_type=type(exc).__name__,
            )
            raise ExternalServiceUnavailableError(
                "Consent withdrawal could not persist required audit state."
            ) from None

        # Post-commit best-effort R2 purge strictly for unheld assets
        if purge_targets and not isinstance(client, DisabledR2ObjectStorageClient):
            for asset_id, bucket, key, purge_idemp in purge_targets:
                try:
                    await client.delete_object(bucket=bucket, key=key)
                except ExternalServiceUnavailableError:
                    continue
                try:
                    async with self._uow_factory() as uow:
                        storage_repo = StorageRepository(uow.repo_session)
                        worker_repo = WorkerJobRepository(uow.repo_session)
                        done_now = self._clock()
                        refreshed = await storage_repo.get_by_id_for_update(asset_id)
                        if (
                            refreshed is not None
                            and refreshed.upload_status == "deleted"
                            and refreshed.r2_purge_pending
                        ):
                            refreshed.r2_purge_pending = False
                            refreshed.updated_at = done_now
                        await worker_repo.complete_queued_by_idempotency_key(
                            idempotency_key=purge_idemp,
                            completed_at=done_now,
                        )
                        await uow.commit()
                except SQLAlchemyError:
                    continue

        return WithdrawConsentResponse(user_id=user_id, status="anonymized", withdrawn_at=now)


def get_user_profile_service_dep() -> UserProfileService:
    """FastAPI dependency provider for UserProfileService."""
    return UserProfileService()
