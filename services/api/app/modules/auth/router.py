"""Authentication API router: OTP, Argon2id password login, zero-grace refresh, logout."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Header, Request, Response, status

from app.core.config import get_settings
from app.core.errors import UnauthorizedError
from app.core.logging import request_id_ctx
from app.modules._scaffold import ModuleStatusResponse
from app.modules.auth.application.dependencies import CurrentUserDep
from app.modules.auth.application.service import (
    AuthService,
    clear_refresh_cookie,
    set_refresh_cookie,
)
from app.modules.auth.domain.schemas import (
    AuthCapabilitiesResponse,
    AuthTokenResponse,
    EmailRegisterPayload,
    OtpRequestPayload,
    OtpRequestResponse,
    OtpVerifyPayload,
    PasswordLoginPayload,
    SetPasswordPayload,
)
from app.modules.auth.domain.security_helpers import extract_client_ip, validate_csrf_headers

router = APIRouter(prefix="/auth", tags=["Auth"])
_auth_service = AuthService()


def get_auth_service() -> AuthService:
    """Return active AuthService singleton (monkeypatchable in isolated/failure tests)."""
    return _auth_service


@router.get("/_status", response_model=ModuleStatusResponse)
async def module_status() -> ModuleStatusResponse:
    """Module readiness endpoint preserved from foundation baseline."""
    return ModuleStatusResponse(module="auth", status="initialized", milestone="phase_3b")


@router.get("/capabilities", response_model=AuthCapabilitiesResponse)
async def get_auth_capabilities() -> AuthCapabilitiesResponse:
    """Return honest availability status of SMS OTP vs Email/Password authentication."""
    return get_auth_service().get_capabilities()


@router.post(
    "/register",
    response_model=AuthTokenResponse,
    status_code=status.HTTP_201_CREATED,
)
async def register_with_password(
    payload: EmailRegisterPayload,
    request: Request,
    response: Response,
) -> AuthTokenResponse:
    """Register a new KISHAAN participant via Email + Argon2id password with DPDP consent."""
    settings = get_settings()
    client_ip = extract_client_ip(request, settings)
    bundle = await get_auth_service().register_with_password(
        payload=payload,
        client_ip=client_ip,
        user_agent=request.headers.get("User-Agent", ""),
        request_id=request_id_ctx.get(),
    )
    set_refresh_cookie(response, bundle.raw_refresh_token, settings)
    return bundle.token_response


@router.post(
    "/otp/request",
    response_model=OtpRequestResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def request_otp(
    payload: OtpRequestPayload,
    request: Request,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> OtpRequestResponse:
    """Initiate PostgreSQL-first SMS OTP challenge dispatch."""
    settings = get_settings()
    client_ip = extract_client_ip(request, settings)
    return await get_auth_service().request_otp(
        raw_phone=payload.phone_e164,
        client_ip=client_ip,
        idempotency_key=idempotency_key,
        request_id=request_id_ctx.get(),
    )


@router.post("/otp/verify", response_model=AuthTokenResponse)
async def verify_otp(
    payload: OtpVerifyPayload,
    request: Request,
    response: Response,
) -> AuthTokenResponse:
    """Verify OTP atomically via Redis Lua Hash CAS, create/load user, and set cookies."""
    settings = get_settings()
    client_ip = extract_client_ip(request, settings)
    bundle = await get_auth_service().verify_otp_and_login(
        payload=payload,
        client_ip=client_ip,
        user_agent=request.headers.get("User-Agent", ""),
        request_id=request_id_ctx.get(),
    )
    set_refresh_cookie(response, bundle.raw_refresh_token, settings)
    return bundle.token_response


@router.post("/login", response_model=AuthTokenResponse)
async def login_with_password(
    payload: PasswordLoginPayload,
    request: Request,
    response: Response,
) -> AuthTokenResponse:
    """Authenticate via email/phone + Argon2id password with rate limits."""
    settings = get_settings()
    client_ip = extract_client_ip(request, settings)
    bundle = await get_auth_service().login_with_password(
        payload=payload,
        client_ip=client_ip,
        user_agent=request.headers.get("User-Agent", ""),
        request_id=request_id_ctx.get(),
    )
    set_refresh_cookie(response, bundle.raw_refresh_token, settings)
    return bundle.token_response


@router.post("/password", status_code=status.HTTP_204_NO_CONTENT)
async def set_account_password(
    payload: SetPasswordPayload,
    current_user: CurrentUserDep,
) -> None:
    """Set or update account password enforcing complexity and revoking older sessions."""
    await get_auth_service().set_password(
        user_id=current_user.user_id,
        new_password=payload.new_password,
        request_id=request_id_ctx.get(),
    )


@router.post("/refresh", response_model=AuthTokenResponse)
async def refresh_session(
    request: Request,
    response: Response,
) -> AuthTokenResponse:
    """Rotate refresh cookie using zero-grace PostgreSQL family lock + unconditional CSRF."""
    settings = get_settings()
    validate_csrf_headers(request, settings)
    raw_cookie = request.cookies.get(settings.refresh_cookie_name)
    client_ip = extract_client_ip(request, settings)
    try:
        bundle = await get_auth_service().rotate_refresh_token(
            raw_refresh_token=raw_cookie,
            client_ip=client_ip,
            user_agent=request.headers.get("User-Agent", ""),
            request_id=request_id_ctx.get(),
        )
    except UnauthorizedError:
        clear_refresh_cookie(response, settings)
        raise
    set_refresh_cookie(response, bundle.raw_refresh_token, settings)
    return bundle.token_response


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout_session(
    request: Request,
    response: Response,
) -> None:
    """Revoke active refresh family and clear refresh cookie with unconditional CSRF check."""
    settings = get_settings()
    validate_csrf_headers(request, settings)
    raw_cookie = request.cookies.get(settings.refresh_cookie_name)
    client_ip = extract_client_ip(request, settings)
    await get_auth_service().logout(
        raw_refresh_token=raw_cookie,
        client_ip=client_ip,
        request_id=request_id_ctx.get(),
    )
    clear_refresh_cookie(response, settings)
