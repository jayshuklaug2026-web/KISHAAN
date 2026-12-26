"""Application service orchestrating OTP, Argon2id, kid JWT, outbox, and zero-grace refresh."""

from __future__ import annotations

import secrets
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from fastapi import Response
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import Settings, get_settings
from app.core.errors import (
    ConflictError,
    DomainValidationError,
    ExternalServiceUnavailableError,
    TooManyRequestsError,
    UnauthorizedError,
)
from app.core.logging import get_logger
from app.core.security import (
    DUMMY_ARGON2_HASH,
    create_access_token,
    generate_opaque_token,
    hash_password,
    hash_token_sha256,
    mask_phone_e164,
    normalize_email,
    validate_password_strength,
    verify_password,
)
from app.core.uow import AsyncUnitOfWork
from app.modules.auth.domain.schemas import (
    AuthCapabilitiesResponse,
    AuthTokenResponse,
    EmailRegisterPayload,
    OtpRequestResponse,
    OtpVerifyPayload,
    PasswordLoginPayload,
)
from app.modules.auth.domain.security_helpers import (
    INDIA_MOBILE_E164_RE,
    validate_india_mobile_e164,
)
from app.modules.auth.infrastructure.models import RefreshToken
from app.modules.auth.infrastructure.redis_security import RedisSecurityStore
from app.modules.auth.infrastructure.repository import AuthAuditRepository, RefreshTokenRepository
from app.modules.notifications.domain.otp_transport import (
    OtpDispatchResult,
    OtpTransport,
    OtpTransportAmbiguousError,
    OtpTransportPreSendError,
)
from app.modules.notifications.infrastructure.msg91_transport import build_otp_transport
from app.modules.notifications.infrastructure.repository import OutboxRepository
from app.modules.users.domain.schemas import ALLOWED_LANGUAGES
from app.modules.users.infrastructure.models import User, UserProfile
from app.modules.users.infrastructure.repository import UserRepository

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class IssuedSessionBundle:
    """Internal result carrying access response plus raw refresh cookie for Set-Cookie."""

    token_response: AuthTokenResponse
    raw_refresh_token: str


def set_refresh_cookie(response: Response, raw_token: str, settings: Settings) -> None:
    """Attach hardened HttpOnly + SameSite=Lax refresh cookie scoped to `/api/v1/auth`."""
    response.set_cookie(
        key=settings.refresh_cookie_name,
        value=raw_token,
        max_age=settings.refresh_token_expire_days * 86400,
        path=f"{settings.api_v1_prefix}/auth",
        httponly=True,
        secure=settings.is_cookie_secure,
        samesite="lax",
    )


def clear_refresh_cookie(response: Response, settings: Settings) -> None:
    """Clear HttpOnly refresh cookie cleanly."""
    response.delete_cookie(
        key=settings.refresh_cookie_name,
        path=f"{settings.api_v1_prefix}/auth",
        httponly=True,
        secure=settings.is_cookie_secure,
        samesite="lax",
    )


class AuthService:
    """Stateless orchestrator for Phase 3B authentication flows."""

    def __init__(
        self,
        *,
        redis_store: RedisSecurityStore | None = None,
        otp_transport: OtpTransport | None = None,
    ) -> None:
        self._redis = redis_store
        self._transport = otp_transport

    def _get_redis(self) -> RedisSecurityStore:
        return self._redis or RedisSecurityStore()

    def _get_transport(self, settings: Settings) -> OtpTransport:
        return self._transport or build_otp_transport(settings)

    async def _commit_security_audit(
        self,
        *,
        event_type: str,
        outcome: str,
        user_id: uuid.UUID | None = None,
        phone_masked: str | None = None,
        ip_hash: str | None = None,
        request_id: str | None = None,
        detail: dict[str, object] | None = None,
    ) -> None:
        """Persist security/auth audit rows in a dedicated UoW; fail closed `503` on DB error."""
        try:
            async with AsyncUnitOfWork() as uow:
                repo = AuthAuditRepository(uow.repo_session)
                await repo.record(
                    event_type=event_type,
                    outcome=outcome,
                    user_id=user_id,
                    phone_masked=phone_masked,
                    ip_hash=ip_hash,
                    request_id=request_id,
                    detail=detail or {},
                )
                await uow.commit()
        except SQLAlchemyError as exc:
            logger.critical(
                "audit_persistence_failed",
                operation=event_type,
                outcome=outcome,
                request_id=request_id,
                error_type=type(exc).__name__,
            )
            raise ExternalServiceUnavailableError(
                "Security audit persistence failed; request rejected fail-closed."
            ) from None

    async def _update_outbox_after_dispatch(
        self,
        *,
        outbox_id: uuid.UUID,
        status: str,
        payload: dict[str, object],
        audit_event: str,
        audit_outcome: str,
        phone_masked: str,
        ip_hash: str,
        request_id: str | None,
        dispatched_at: datetime | None = None,
    ) -> bool:
        try:
            async with AsyncUnitOfWork() as uow:
                outbox_repo = OutboxRepository(uow.repo_session)
                audit_repo = AuthAuditRepository(uow.repo_session)
                await outbox_repo.update_status(
                    event_id=outbox_id,
                    status=status,
                    payload=payload,
                    dispatched_at=dispatched_at,
                )
                await audit_repo.record(
                    event_type=audit_event,
                    outcome=audit_outcome,
                    phone_masked=phone_masked,
                    ip_hash=ip_hash,
                    request_id=request_id,
                    detail=payload,
                )
                await uow.commit()
            return True
        except SQLAlchemyError as exc:
            logger.critical(
                "otp_post_dispatch_db_update_failure",
                outbox_id=str(outbox_id),
                target_status=status,
                request_id=request_id,
                error_type=type(exc).__name__,
            )
            return False

    async def request_otp(
        self,
        *,
        raw_phone: str,
        client_ip: str,
        idempotency_key: str | None,
        request_id: str | None,
    ) -> OtpRequestResponse:
        """Execute PostgreSQL-first SMS OTP request with strict abuse/budget separation."""
        settings = get_settings()
        if not settings.otp_delivery_enabled:
            raise ExternalServiceUnavailableError("OTP delivery is currently disabled.")
        if settings.app_env in {"staging", "production"} and not (
            settings.msg91_auth_key.strip()
            and settings.msg91_template_id.strip()
            and settings.msg91_sender_id.strip()
        ):
            raise ExternalServiceUnavailableError(
                "OTP provider credentials missing in non-dev env."
            )

        phone_e164 = validate_india_mobile_e164(raw_phone)
        phone_hash = hash_token_sha256(phone_e164)
        phone_masked = mask_phone_e164(phone_e164)
        ip_hash = hash_token_sha256(client_ip)
        redis = self._get_redis()

        idemp_hash = (
            hash_token_sha256(f"{phone_hash}:{idempotency_key.strip()}")
            if idempotency_key and idempotency_key.strip()
            else None
        )
        if idemp_hash is not None:
            cached = await redis.get_idempotency_status(idemp_hash)
            if cached == "ACCEPTED":
                return OtpRequestResponse()
            if cached == "AMBIGUOUS":
                raise ExternalServiceUnavailableError(
                    "OTP delivery status uncertain; retry after cooldown.",
                    headers={"Retry-After": str(settings.otp_cooldown_seconds)},
                )

        inflight_token = await redis.acquire_inflight(phone_hash, ttl_seconds=10)
        if inflight_token is None:
            raise ConflictError(
                "An OTP request for this mobile number is already in progress.",
                headers={"Retry-After": "2"},
            )

        try:
            lock_state, ttl_rem = await redis.check_otp_lock_and_cooldown(phone_hash)
            if lock_state in {"LOCKED", "COOLDOWN"}:
                raise TooManyRequestsError(
                    "Please wait before requesting another verification code.",
                    headers={"Retry-After": str(max(1, ttl_rem))},
                )

            now_ms = int(time.time() * 1000)
            if not await redis.check_rate_limit(
                key=f"rl:otp:phone:{phone_hash}",
                now_ms=now_ms,
                window_seconds=900,
                max_requests=3,
            ):
                raise TooManyRequestsError(
                    "OTP request limit exceeded for this mobile number.",
                    headers={"Retry-After": "900"},
                )
            if not await redis.check_rate_limit(
                key=f"rl:otp:ip:{ip_hash}",
                now_ms=now_ms,
                window_seconds=3600,
                max_requests=10,
            ):
                raise TooManyRequestsError(
                    "OTP request limit exceeded from this network.",
                    headers={"Retry-After": "3600"},
                )

            today_str = datetime.now(UTC).strftime("%Y-%m-%d")
            if not await redis.reserve_daily_budget(today_str, settings.otp_daily_budget_limit):
                raise ExternalServiceUnavailableError(
                    "Daily SMS dispatch budget cap reached.",
                    headers={"Retry-After": "3600"},
                )

            otp_code = f"{secrets.randbelow(1_000_000):06d}"
            salt = secrets.token_hex(16)
            expected_hash = hash_token_sha256(f"{salt}:{otp_code}")

            try:
                await redis.store_otp_challenge(
                    phone_hash=phone_hash,
                    salt=salt,
                    expected_hash=expected_hash,
                    ttl_seconds=settings.otp_ttl_seconds,
                )
            except Exception:
                await redis.refund_daily_budget(today_str)
                raise

            # UoW #1: Durable PostgreSQL pre-dispatch persistence BEFORE calling MSG91
            outbox_id: uuid.UUID
            try:
                async with AsyncUnitOfWork() as uow:
                    outbox_repo = OutboxRepository(uow.repo_session)
                    audit_repo = AuthAuditRepository(uow.repo_session)
                    pre_payload: dict[str, object] = {
                        "phone_masked": phone_masked,
                        "phone_hash": phone_hash,
                        "state": "dispatching",
                    }
                    event = await outbox_repo.add_event(
                        aggregate_type="otp_dispatch",
                        aggregate_id=phone_hash[:32],
                        event_type="OtpDispatchAttempt",
                        payload=pre_payload,
                        status="dispatching",
                        request_id=request_id,
                    )
                    outbox_id = event.id
                    await audit_repo.record(
                        event_type="otp_dispatch_initiated",
                        outcome="dispatching",
                        phone_masked=phone_masked,
                        ip_hash=ip_hash,
                        request_id=request_id,
                        detail={"outbox_id": str(outbox_id)},
                    )
                    await uow.commit()
            except SQLAlchemyError as exc:
                await redis.delete_otp_challenge(phone_hash)
                await redis.refund_daily_budget(today_str)
                logger.error(
                    "otp_pre_dispatch_db_unavailable",
                    request_id=request_id,
                    error_type=type(exc).__name__,
                )
                raise ExternalServiceUnavailableError(
                    "Database unavailable prior to SMS dispatch."
                ) from None

            transport = self._get_transport(settings)
            dispatch_res: OtpDispatchResult
            try:
                dispatch_res = await transport.send_otp(
                    phone_e164=phone_e164,
                    otp_code=otp_code,
                    ttl_seconds=settings.otp_ttl_seconds,
                    request_id=request_id,
                )
            except OtpTransportPreSendError as exc:
                await redis.delete_otp_challenge(phone_hash)
                await redis.refund_daily_budget(today_str)
                await self._update_outbox_after_dispatch(
                    outbox_id=outbox_id,
                    status="failed",
                    payload={"phone_masked": phone_masked, "reason": str(exc)},
                    audit_event="otp_dispatch_failed",
                    audit_outcome="failed",
                    phone_masked=phone_masked,
                    ip_hash=ip_hash,
                    request_id=request_id,
                )
                raise ExternalServiceUnavailableError(
                    "OTP provider connection failed prior to acceptance."
                ) from None
            except OtpTransportAmbiguousError as exc:
                # Uncertain acceptance: NEVER auto-resend; keep otp:chal, budget, quotas, 60s cd
                await self._update_outbox_after_dispatch(
                    outbox_id=outbox_id,
                    status="ambiguous",
                    payload={"phone_masked": phone_masked, "reason": str(exc)},
                    audit_event="otp_dispatch_ambiguous",
                    audit_outcome="ambiguous",
                    phone_masked=phone_masked,
                    ip_hash=ip_hash,
                    request_id=request_id,
                )
                try:
                    await redis.set_cooldown(phone_hash, settings.otp_cooldown_seconds)
                    if idemp_hash is not None:
                        await redis.set_idempotency_status(idemp_hash, "AMBIGUOUS", ttl_seconds=60)
                except ExternalServiceUnavailableError:
                    logger.warning("otp_ambiguous_redis_cooldown_failed", request_id=request_id)
                raise ExternalServiceUnavailableError(
                    "OTP delivery status is ambiguous; wait before retrying.",
                    headers={"Retry-After": str(settings.otp_cooldown_seconds)},
                ) from None
            except ExternalServiceUnavailableError:
                await redis.delete_otp_challenge(phone_hash)
                await redis.refund_daily_budget(today_str)
                await self._update_outbox_after_dispatch(
                    outbox_id=outbox_id,
                    status="failed",
                    payload={"phone_masked": phone_masked, "reason": "provider_disabled"},
                    audit_event="otp_dispatch_failed",
                    audit_outcome="failed",
                    phone_masked=phone_masked,
                    ip_hash=ip_hash,
                    request_id=request_id,
                )
                raise

            # UoW #2 FIRST upon confirmed MSG91 200 acceptance (T4-02)
            now = datetime.now(UTC)
            uow2_ok = await self._update_outbox_after_dispatch(
                outbox_id=outbox_id,
                status="dispatched",
                payload={
                    "phone_masked": phone_masked,
                    "provider_request_id": dispatch_res.provider_request_id,
                },
                audit_event="otp_requested",
                audit_outcome="accepted",
                phone_masked=phone_masked,
                ip_hash=ip_hash,
                request_id=request_id,
                dispatched_at=now,
            )
            if not uow2_ok and request_id:
                await redis.set_reconcile_telemetry(request_id, "dispatched_uow2_pending")

            # Best-effort Redis cooldown & idemp cache ONLY AFTER UoW #2
            try:
                await redis.set_cooldown(phone_hash, settings.otp_cooldown_seconds)
                if idemp_hash is not None:
                    await redis.set_idempotency_status(idemp_hash, "ACCEPTED", ttl_seconds=60)
            except Exception as exc:
                logger.error(
                    "otp_post_dispatch_redis_metadata_failure",
                    outbox_id=str(outbox_id),
                    request_id=request_id,
                    error_type=type(exc).__name__,
                )

            return OtpRequestResponse()
        finally:
            await redis.release_inflight(phone_hash, inflight_token)

    async def verify_otp_and_login(
        self,
        *,
        payload: OtpVerifyPayload,
        client_ip: str,
        user_agent: str,
        request_id: str | None,
    ) -> IssuedSessionBundle:
        """Atomically verify OTP in Redis Lua Hash CAS, register/load user, and mint tokens."""
        settings = get_settings()
        phone_e164 = validate_india_mobile_e164(payload.phone_e164)
        phone_hash = hash_token_sha256(phone_e164)
        phone_masked = mask_phone_e164(phone_e164)
        ip_hash = hash_token_sha256(client_ip)
        ua_hash = hash_token_sha256(user_agent or "unknown")
        lang = payload.preferred_language.strip().lower()
        if lang not in ALLOWED_LANGUAGES:
            lang = "en"

        redis = self._get_redis()
        now_ms = int(time.time() * 1000)
        if not await redis.check_rate_limit(
            key=f"rl:otp:verify:ip:{ip_hash}",
            now_ms=now_ms,
            window_seconds=900,
            max_requests=25,
        ):
            raise TooManyRequestsError(
                "Too many OTP verification requests from this network.",
                headers={"Retry-After": "900"},
            )

        outcome, retry_after = await redis.verify_and_consume_otp(
            phone_hash=phone_hash,
            otp_code=payload.otp_code,
            max_attempts=settings.otp_max_attempts,
            lockout_seconds=settings.otp_lockout_seconds,
        )
        if outcome == "CONTENDED":
            raise ConflictError(
                "OTP verification is currently contended; retry shortly.",
                headers={"Retry-After": "1"},
            )
        if outcome == "LOCKED":
            await self._commit_security_audit(
                event_type="otp_locked_out",
                outcome="locked",
                phone_masked=phone_masked,
                ip_hash=ip_hash,
                request_id=request_id,
            )
            raise TooManyRequestsError(
                "OTP verification locked due to repeated invalid attempts.",
                headers={"Retry-After": str(max(1, retry_after))},
            )
        if outcome in {"EXPIRED", "INVALID"}:
            await self._commit_security_audit(
                event_type="otp_failed",
                outcome=outcome.lower(),
                phone_masked=phone_masked,
                ip_hash=ip_hash,
                request_id=request_id,
            )
            raise UnauthorizedError("Invalid or expired verification code.")

        now = datetime.now(UTC)
        raw_refresh = generate_opaque_token()
        refresh_hash = hash_token_sha256(raw_refresh)
        family_id = uuid.uuid4()

        async with AsyncUnitOfWork() as uow:
            user_repo = UserRepository(uow.repo_session)
            token_repo = RefreshTokenRepository(uow.repo_session)
            audit_repo = AuthAuditRepository(uow.repo_session)
            outbox_repo = OutboxRepository(uow.repo_session)

            user = await user_repo.get_by_phone(phone_e164)
            is_new_user = False
            if user is None:
                is_new_user = True
                user = await user_repo.add_user(
                    User(
                        id=uuid.uuid4(),
                        phone_e164=phone_e164,
                        is_phone_verified=True,
                        is_active=True,
                        token_version=1,
                        last_login_at=now,
                    )
                )
                await user_repo.add_profile(
                    UserProfile(
                        user_id=user.id,
                        full_name="",
                        preferred_language=lang,
                        dpdp_consent_version=payload.dpdp_consent_version,
                        dpdp_consented_at=now,
                    )
                )
                await user_repo.assign_role(
                    user_id=user.id,
                    role_code="farmer",
                    assigned_by=None,
                    assigned_reason="self_registration_otp",
                )
                roles = ["farmer"]
            else:
                if not user.is_active or user.anonymized_at is not None:
                    await self._commit_security_audit(
                        event_type="otp_login_inactive_rejected",
                        outcome="rejected",
                        user_id=user.id,
                        phone_masked=phone_masked,
                        ip_hash=ip_hash,
                        request_id=request_id,
                    )
                    raise UnauthorizedError("Account is inactive or unavailable.")
                user.is_phone_verified = True
                user.last_login_at = now
                if user.profile is not None and user.profile.dpdp_consent_version is None:
                    user.profile.dpdp_consent_version = payload.dpdp_consent_version
                    user.profile.dpdp_consented_at = now
                roles = sorted(r.role_code for r in user.roles)

            await token_repo.create_token(
                RefreshToken(
                    id=uuid.uuid4(),
                    user_id=user.id,
                    family_id=family_id,
                    token_hash=refresh_hash,
                    issued_ip_hash=ip_hash,
                    user_agent_hash=ua_hash,
                    expires_at=now + timedelta(days=settings.refresh_token_expire_days),
                )
            )
            await audit_repo.record(
                event_type="otp_verified",
                outcome="succeeded",
                user_id=user.id,
                phone_masked=phone_masked,
                ip_hash=ip_hash,
                request_id=request_id,
                detail={"is_new_user": is_new_user, "family_id": str(family_id)},
            )
            await outbox_repo.add_event(
                aggregate_type="user",
                aggregate_id=str(user.id),
                event_type="UserRegisteredViaOtp" if is_new_user else "UserLoggedInViaOtp",
                payload={"user_id": str(user.id), "roles": roles},
                status="pending",
                request_id=request_id,
            )
            await uow.commit()
            issued_user_id = user.id
            issued_token_version = user.token_version

        access_token = create_access_token(
            str(issued_user_id), roles, token_version=issued_token_version
        )
        return IssuedSessionBundle(
            token_response=AuthTokenResponse(
                access_token=access_token,
                expires_in_seconds=settings.jwt_access_token_expire_minutes * 60,
                user_id=issued_user_id,
                roles=roles,
            ),
            raw_refresh_token=raw_refresh,
        )

    async def login_with_password(
        self,
        *,
        payload: PasswordLoginPayload,
        client_ip: str,
        user_agent: str,
        request_id: str | None,
    ) -> IssuedSessionBundle:
        """Authenticate using email/phone + Argon2id with dummy timing equalization."""
        settings = get_settings()
        ip_hash = hash_token_sha256(client_ip)
        ua_hash = hash_token_sha256(user_agent or "unknown")
        redis = self._get_redis()
        now_ms = int(time.time() * 1000)

        if not await redis.check_rate_limit(
            key=f"rl:login:ip:{ip_hash}",
            now_ms=now_ms,
            window_seconds=900,
            max_requests=15,
        ):
            raise TooManyRequestsError(
                "Too many login attempts from this network.",
                headers={"Retry-After": "900"},
            )

        raw_id = payload.identifier.strip()
        is_phone = "@" not in raw_id and bool(INDIA_MOBILE_E164_RE.match(raw_id))
        normalized_email = None if is_phone else normalize_email(raw_id) if "@" in raw_id else None

        user_id: uuid.UUID | None = None
        stored_hash: str | None = None
        is_active = False
        is_anonymized = False
        token_version = 1
        roles: list[str] = []

        if is_phone or normalized_email is not None:
            async with AsyncUnitOfWork() as uow:
                repo = UserRepository(uow.repo_session)
                found = (
                    await repo.get_by_phone(raw_id)
                    if is_phone
                    else await repo.get_by_normalized_email(normalized_email or "")
                )
                if found is not None:
                    user_id = found.id
                    stored_hash = found.password_hash
                    is_active = found.is_active
                    is_anonymized = found.anonymized_at is not None
                    token_version = found.token_version
                    roles = sorted(r.role_code for r in found.roles)

        if user_id is None or stored_hash is None:
            verify_password(payload.password, DUMMY_ARGON2_HASH)
            await self._commit_security_audit(
                event_type="login_failed",
                outcome="invalid_credentials",
                ip_hash=ip_hash,
                request_id=request_id,
            )
            raise UnauthorizedError("Invalid authentication credentials.")

        if not verify_password(payload.password, stored_hash):
            await self._commit_security_audit(
                event_type="login_failed",
                outcome="wrong_password",
                user_id=user_id,
                ip_hash=ip_hash,
                request_id=request_id,
            )
            raise UnauthorizedError("Invalid authentication credentials.")

        if not is_active or is_anonymized:
            await self._commit_security_audit(
                event_type="login_inactive_rejected",
                outcome="rejected",
                user_id=user_id,
                ip_hash=ip_hash,
                request_id=request_id,
            )
            raise UnauthorizedError("Account is inactive or unavailable.")

        now = datetime.now(UTC)
        raw_refresh = generate_opaque_token()
        family_id = uuid.uuid4()

        async with AsyncUnitOfWork() as uow:
            user_repo = UserRepository(uow.repo_session)
            token_repo = RefreshTokenRepository(uow.repo_session)
            audit_repo = AuthAuditRepository(uow.repo_session)
            db_user = await user_repo.get_by_id(user_id)
            if db_user is not None:
                db_user.last_login_at = now
            await token_repo.create_token(
                RefreshToken(
                    id=uuid.uuid4(),
                    user_id=user_id,
                    family_id=family_id,
                    token_hash=hash_token_sha256(raw_refresh),
                    issued_ip_hash=ip_hash,
                    user_agent_hash=ua_hash,
                    expires_at=now + timedelta(days=settings.refresh_token_expire_days),
                )
            )
            await audit_repo.record(
                event_type="login_succeeded",
                outcome="succeeded",
                user_id=user_id,
                ip_hash=ip_hash,
                request_id=request_id,
                detail={"family_id": str(family_id)},
            )
            await uow.commit()

        access_token = create_access_token(
            str(user_id), roles, token_version=token_version
        )
        return IssuedSessionBundle(
            token_response=AuthTokenResponse(
                access_token=access_token,
                expires_in_seconds=settings.jwt_access_token_expire_minutes * 60,
                user_id=user_id,
                roles=roles,
            ),
            raw_refresh_token=raw_refresh,
        )

    def get_capabilities(self) -> AuthCapabilitiesResponse:
        """Report truthful OTP SMS availability without fabricating delivery support."""
        settings = get_settings()
        has_msg91_creds = bool(
            settings.msg91_auth_key.strip()
            and settings.msg91_template_id.strip()
            and settings.msg91_sender_id.strip()
        )
        if not settings.otp_delivery_enabled:
            return AuthCapabilitiesResponse(
                otp_sms_available=False,
                otp_sms_notice=(
                    "SMS OTP delivery is disabled by configuration. "
                    "Use Email & Password registration or sign-in."
                ),
            )
        if not has_msg91_creds:
            return AuthCapabilitiesResponse(
                otp_sms_available=False,
                otp_sms_notice=(
                    "Live SMS OTP delivery is unavailable until MSG91 & TRAI DLT KYC "
                    "prerequisites are completed (DEP-05). Use Email & Password registration "
                    "and sign-in below."
                ),
            )
        return AuthCapabilitiesResponse(
            otp_sms_available=True,
            otp_sms_notice="SMS OTP delivery via MSG91 is configured.",
        )

    async def register_with_password(
        self,
        *,
        payload: EmailRegisterPayload,
        client_ip: str,
        user_agent: str,
        request_id: str | None,
    ) -> IssuedSessionBundle:
        """Create a self-registered account with Email + Argon2id password and onboarding role."""
        settings = get_settings()
        ip_hash = hash_token_sha256(client_ip)
        ua_hash = hash_token_sha256(user_agent or "unknown")
        redis = self._get_redis()
        now_ms = int(time.time() * 1000)

        if not await redis.check_rate_limit(
            key=f"rl:register:ip:{ip_hash}",
            now_ms=now_ms,
            window_seconds=3600,
            max_requests=10,
        ):
            raise TooManyRequestsError(
                "Too many account registration attempts from this network.",
                headers={"Retry-After": "3600"},
            )

        normalized_email = normalize_email(payload.email)
        clean_name = payload.full_name.strip()
        if not clean_name:
            raise DomainValidationError("Full name must not be blank.")
        validate_password_strength(payload.password, email=normalized_email)

        lang = payload.preferred_language.strip().lower()
        if lang not in ALLOWED_LANGUAGES:
            lang = "en"

        now = datetime.now(UTC)
        raw_refresh = generate_opaque_token()
        refresh_hash = hash_token_sha256(raw_refresh)
        family_id = uuid.uuid4()
        password_digest = hash_password(payload.password)
        role_code = payload.onboarding_role

        async with AsyncUnitOfWork() as uow:
            user_repo = UserRepository(uow.repo_session)
            token_repo = RefreshTokenRepository(uow.repo_session)
            audit_repo = AuthAuditRepository(uow.repo_session)
            outbox_repo = OutboxRepository(uow.repo_session)

            existing = await user_repo.get_by_normalized_email(normalized_email)
            if existing is not None:
                raise ConflictError("An account with this email address already exists.")

            user = await user_repo.add_user(
                User(
                    id=uuid.uuid4(),
                    email=normalized_email,
                    password_hash=password_digest,
                    is_phone_verified=False,
                    is_active=True,
                    token_version=1,
                    last_login_at=now,
                )
            )
            await user_repo.add_profile(
                UserProfile(
                    user_id=user.id,
                    full_name=clean_name,
                    preferred_language=lang,
                    dpdp_consent_version=payload.dpdp_consent_version,
                    dpdp_consented_at=now,
                )
            )
            await user_repo.assign_role(
                user_id=user.id,
                role_code=role_code,
                assigned_by=None,
                assigned_reason="self_registration_password",
            )
            roles: list[str] = [role_code]
            await token_repo.create_token(
                RefreshToken(
                    id=uuid.uuid4(),
                    user_id=user.id,
                    family_id=family_id,
                    token_hash=refresh_hash,
                    issued_ip_hash=ip_hash,
                    user_agent_hash=ua_hash,
                    expires_at=now + timedelta(days=settings.refresh_token_expire_days),
                )
            )
            await audit_repo.record(
                event_type="password_registered",
                outcome="succeeded",
                user_id=user.id,
                ip_hash=ip_hash,
                request_id=request_id,
                detail={"role_code": role_code, "family_id": str(family_id)},
            )
            await outbox_repo.add_event(
                aggregate_type="user",
                aggregate_id=str(user.id),
                event_type="UserRegisteredViaPassword",
                payload={"user_id": str(user.id), "roles": roles},
                status="pending",
                request_id=request_id,
            )
            await uow.commit()
            issued_user_id = user.id

        access_token = create_access_token(
            str(issued_user_id), roles, token_version=1
        )
        return IssuedSessionBundle(
            token_response=AuthTokenResponse(
                access_token=access_token,
                expires_in_seconds=settings.jwt_access_token_expire_minutes * 60,
                user_id=issued_user_id,
                roles=roles,
            ),
            raw_refresh_token=raw_refresh,
        )

    async def set_password(
        self,
        *,
        user_id: uuid.UUID,
        new_password: str,
        request_id: str | None,
    ) -> None:
        """Set or rotate Argon2id password validating complexity and revoking prior sessions."""
        async with AsyncUnitOfWork() as uow:
            user_repo = UserRepository(uow.repo_session)
            audit_repo = AuthAuditRepository(uow.repo_session)
            token_repo = RefreshTokenRepository(uow.repo_session)

            user = await user_repo.get_by_id(user_id)
            if user is None or not user.is_active or user.anonymized_at is not None:
                raise UnauthorizedError("Account is inactive or unavailable.")

            validate_password_strength(
                new_password,
                phone_e164=user.phone_e164,
                email=user.email,
            )
            user.password_hash = hash_password(new_password)
            user.token_version += 1
            await token_repo.revoke_all_for_user(
                user_id=user.id,
                revoked_at=datetime.now(UTC),
                revoked_reason="password_changed",
            )
            await audit_repo.record(
                event_type="password_updated",
                outcome="succeeded",
                user_id=user.id,
                request_id=request_id,
            )
            await uow.commit()

    async def rotate_refresh_token(
        self,
        *,
        raw_refresh_token: str | None,
        client_ip: str,
        user_agent: str,
        request_id: str | None,
    ) -> IssuedSessionBundle:
        """Execute serialized zero-grace refresh token rotation (`pg_advisory_xact_lock`)."""
        if not raw_refresh_token:
            raise UnauthorizedError("Missing refresh session cookie.")

        settings = get_settings()
        token_hash = hash_token_sha256(raw_refresh_token)
        ip_hash = hash_token_sha256(client_ip)
        ua_hash = hash_token_sha256(user_agent or "unknown")
        now = datetime.now(UTC)

        try:
            async with AsyncUnitOfWork() as uow:
                token_repo = RefreshTokenRepository(uow.repo_session)
                user_repo = UserRepository(uow.repo_session)
                audit_repo = AuthAuditRepository(uow.repo_session)

                family_id = await token_repo.get_family_id_by_hash(token_hash)
                if family_id is None:
                    await audit_repo.record(
                        event_type="refresh_unknown_token",
                        outcome="rejected",
                        ip_hash=ip_hash,
                        request_id=request_id,
                    )
                    await uow.commit()
                    raise UnauthorizedError("Invalid refresh session token.")

                await token_repo.acquire_family_lock(family_id)
                token_row = await token_repo.get_by_hash_for_update(token_hash)
                if token_row is None:
                    raise UnauthorizedError("Invalid refresh session token.")

                if token_row.used_at is not None or token_row.revoked_at is not None:
                    await token_repo.revoke_family(
                        family_id=family_id,
                        revoked_at=now,
                        revoked_reason="reuse_detected",
                    )
                    await audit_repo.record(
                        event_type="refresh_reuse_detected",
                        outcome="revoked",
                        user_id=token_row.user_id,
                        ip_hash=ip_hash,
                        request_id=request_id,
                        detail={
                            "family_id": str(family_id),
                            "ip_changed": token_row.issued_ip_hash != ip_hash,
                            "ua_changed": token_row.user_agent_hash != ua_hash,
                        },
                    )
                    await uow.commit()
                    raise UnauthorizedError("Refresh token reuse detected; session family revoked.")

                if token_row.expires_at <= now:
                    await token_repo.revoke_family(
                        family_id=family_id,
                        revoked_at=now,
                        revoked_reason="expired",
                    )
                    await audit_repo.record(
                        event_type="refresh_expired",
                        outcome="rejected",
                        user_id=token_row.user_id,
                        ip_hash=ip_hash,
                        request_id=request_id,
                        detail={"family_id": str(family_id)},
                    )
                    await uow.commit()
                    raise UnauthorizedError("Refresh token expired.")

                user = await user_repo.get_by_id_with_roles(token_row.user_id)
                if user is None or not user.is_active or user.anonymized_at is not None:
                    await token_repo.revoke_family(
                        family_id=family_id,
                        revoked_at=now,
                        revoked_reason="inactive_account",
                    )
                    await audit_repo.record(
                        event_type="refresh_inactive_rejected",
                        outcome="revoked",
                        user_id=token_row.user_id,
                        ip_hash=ip_hash,
                        request_id=request_id,
                    )
                    await uow.commit()
                    raise UnauthorizedError("Account is inactive or unavailable.")

                next_raw = generate_opaque_token()
                next_id = uuid.uuid4()
                await token_repo.create_token(
                    RefreshToken(
                        id=next_id,
                        user_id=user.id,
                        family_id=family_id,
                        parent_token_id=token_row.id,
                        token_hash=hash_token_sha256(next_raw),
                        issued_ip_hash=ip_hash,
                        user_agent_hash=ua_hash,
                        expires_at=now + timedelta(days=settings.refresh_token_expire_days),
                    )
                )
                await token_repo.mark_used_and_replaced(
                    token_id=token_row.id,
                    used_at=now,
                    replaced_by_token_id=next_id,
                )
                await audit_repo.record(
                    event_type="refresh_rotated",
                    outcome="succeeded",
                    user_id=user.id,
                    ip_hash=ip_hash,
                    request_id=request_id,
                    detail={"family_id": str(family_id)},
                )
                await uow.commit()
                roles = sorted(r.role_code for r in user.roles)
                access_token = create_access_token(
                    str(user.id), roles, token_version=user.token_version
                )
                return IssuedSessionBundle(
                    token_response=AuthTokenResponse(
                        access_token=access_token,
                        expires_in_seconds=settings.jwt_access_token_expire_minutes * 60,
                        user_id=user.id,
                        roles=roles,
                    ),
                    raw_refresh_token=next_raw,
                )
        except UnauthorizedError:
            raise
        except SQLAlchemyError as exc:
            logger.critical(
                "audit_persistence_failed",
                operation="refresh_rotate_or_revoke",
                request_id=request_id,
                error_type=type(exc).__name__,
            )
            raise ExternalServiceUnavailableError(
                "Refresh session verification failed due to persistence outage."
            ) from None

    async def logout(
        self,
        *,
        raw_refresh_token: str | None,
        client_ip: str,
        request_id: str | None,
    ) -> None:
        """Revoke presented refresh token family on logout."""
        if not raw_refresh_token:
            return
        token_hash = hash_token_sha256(raw_refresh_token)
        ip_hash = hash_token_sha256(client_ip)
        now = datetime.now(UTC)

        async with AsyncUnitOfWork() as uow:
            token_repo = RefreshTokenRepository(uow.repo_session)
            audit_repo = AuthAuditRepository(uow.repo_session)
            family_id = await token_repo.get_family_id_by_hash(token_hash)
            if family_id is not None:
                await token_repo.acquire_family_lock(family_id)
                token_row = await token_repo.get_by_hash_for_update(token_hash)
                if token_row is not None:
                    await token_repo.revoke_family(
                        family_id=family_id,
                        revoked_at=now,
                        revoked_reason="user_logout",
                    )
                    await audit_repo.record(
                        event_type="logout",
                        outcome="succeeded",
                        user_id=token_row.user_id,
                        ip_hash=ip_hash,
                        request_id=request_id,
                        detail={"family_id": str(family_id)},
                    )
            await uow.commit()
