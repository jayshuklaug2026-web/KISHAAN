"""Users & profiles FastAPI router (self-scoped `/me` and DPDP withdrawal)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response

from app.core.config import get_settings
from app.core.logging import request_id_ctx
from app.modules._scaffold import ModuleStatusResponse
from app.modules.auth.application.dependencies import CurrentUserDep
from app.modules.users.application.service import (
    UserProfileService,
    get_user_profile_service_dep,
)
from app.modules.users.domain.schemas import (
    OnboardingRoleUpdateRequest,
    UserMeResponse,
    UserMeUpdateRequest,
    WithdrawConsentResponse,
)

router = APIRouter(prefix="/users", tags=["Users"])
_UserServiceDep = Annotated[UserProfileService, Depends(get_user_profile_service_dep)]


@router.get("/_status", response_model=ModuleStatusResponse)
async def module_status() -> ModuleStatusResponse:
    """Module readiness endpoint preserved from foundation baseline."""
    return ModuleStatusResponse(module="users", status="initialized", milestone="phase_3b")


@router.get("/me", response_model=UserMeResponse)
async def get_my_profile(
    current_user: CurrentUserDep,
    service: _UserServiceDep,
) -> UserMeResponse:
    """Return the authenticated user's profile without IDOR parameters."""
    return await service.get_me(current_user.user_id)


@router.patch("/me", response_model=UserMeResponse)
async def update_my_profile(
    payload: UserMeUpdateRequest,
    current_user: CurrentUserDep,
    service: _UserServiceDep,
) -> UserMeResponse:
    """Update profile fields validated against Pan-India 28+8 geo_states/geo_districts."""
    return await service.update_me(user_id=current_user.user_id, payload=payload)


@router.patch("/me/onboarding-role", response_model=UserMeResponse)
async def update_my_onboarding_role(
    payload: OnboardingRoleUpdateRequest,
    current_user: CurrentUserDep,
    service: _UserServiceDep,
) -> UserMeResponse:
    """Self-service onboarding role assignment (`farmer` | `landowner` | `business` only)."""
    return await service.update_onboarding_role(
        user_id=current_user.user_id,
        payload=payload,
        request_id=request_id_ctx.get(),
    )


@router.post("/me/withdraw-consent", response_model=WithdrawConsentResponse)
async def withdraw_my_consent(
    request: Request,
    response: Response,
    current_user: CurrentUserDep,
    service: _UserServiceDep,
) -> WithdrawConsentResponse:
    """Withdraw DPDP consent, erase PII, revoke refresh tokens, and clear refresh cookies."""
    del request
    settings = get_settings()
    result = await service.withdraw_consent(
        user_id=current_user.user_id,
        request_id=request_id_ctx.get(),
    )
    response.delete_cookie(
        key=settings.refresh_cookie_name,
        path=f"{settings.api_v1_prefix}/auth",
        httponly=True,
        secure=settings.is_cookie_secure,
        samesite="lax",
    )
    return result
