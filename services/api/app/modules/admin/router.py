"""Admin RBAC and append-only audit ledger FastAPI router."""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Response

from app.core.logging import request_id_ctx
from app.modules._scaffold import ModuleStatusResponse
from app.modules.admin.application.service import AdminService
from app.modules.admin.domain.schemas import (
    AdministrativeAuditListResponse,
    AdminListingListResponse,
    AdminListingModerateRequest,
    AdminListingModerateResponse,
    AdminRoleMutationRequest,
    AdminRoleMutationResponse,
    AdminStorageAssetListResponse,
    AdminStorageVisibilityRequest,
    AdminStorageVisibilityResponse,
    AdminUserListResponse,
    AdminUserStatusRequest,
    AdminUserStatusResponse,
    AdminWorkerHealthResponse,
    AdminWorkerJobListResponse,
    AdminWorkerJobRetryRequest,
    AdminWorkerJobRetryResponse,
)
from app.modules.auth.application.dependencies import AuthenticatedUser, require_roles
from app.modules.worker.domain.schemas import WorkerJobStatus, WorkerJobType

router = APIRouter(prefix="/admin", tags=["Admin"])
_service = AdminService()
_AdminDep = Annotated[AuthenticatedUser, Depends(require_roles("admin"))]


@router.get("/_status", response_model=ModuleStatusResponse)
async def module_status() -> ModuleStatusResponse:
    """Module readiness endpoint preserved from foundation baseline."""
    return ModuleStatusResponse(module="admin", status="initialized", milestone="phase_3b")


@router.post("/users/{user_id}/roles", response_model=AdminRoleMutationResponse)
async def update_user_role(
    user_id: uuid.UUID,
    payload: AdminRoleMutationRequest,
    current_user: _AdminDep,
) -> AdminRoleMutationResponse:
    """Grant or revoke a canonical role with mandatory PII-free reason and audit."""
    return await _service.mutate_user_role(
        actor_user_id=current_user.user_id,
        target_user_id=user_id,
        payload=payload,
        request_id=request_id_ctx.get(),
    )


@router.get("/audit-logs", response_model=AdministrativeAuditListResponse)
async def get_admin_audit_logs(
    _current_user: _AdminDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    action: Annotated[str | None, Query(max_length=64)] = None,
    actor_user_id: Annotated[uuid.UUID | None, Query()] = None,
    target_id: Annotated[str | None, Query(max_length=64)] = None,
) -> AdministrativeAuditListResponse:
    """Read-only paginated listing of immutable administrative_records."""
    return await _service.list_audit_logs(
        limit=limit,
        offset=offset,
        action=action,
        actor_user_id=actor_user_id,
        target_id=target_id,
    )


@router.get("/worker-health", response_model=AdminWorkerHealthResponse)
async def get_worker_health(
    response: Response,
    current_user: _AdminDep,
) -> AdminWorkerHealthResponse:
    """Read-only administrator worker liveness, AV freshness, and queue telemetry."""
    response.headers["Cache-Control"] = "no-store, private"
    return await _service.get_worker_health(
        actor_user_id=current_user.user_id,
        request_id=request_id_ctx.get(),
    )


@router.get("/worker-jobs", response_model=AdminWorkerJobListResponse)
async def list_worker_jobs(
    response: Response,
    current_user: _AdminDep,
    status: Annotated[WorkerJobStatus | None, Query()] = None,
    job_type: Annotated[WorkerJobType | None, Query()] = None,
    request_id: Annotated[
        str | None,
        Query(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.:-]+$"),
    ] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> AdminWorkerJobListResponse:
    """Read-only bounded, sanitized listing of worker_jobs for administrator observability."""
    response.headers["Cache-Control"] = "no-store, private"
    return await _service.list_worker_jobs(
        actor_user_id=current_user.user_id,
        status=status,
        job_type=job_type,
        request_id_filter=request_id,
        limit=limit,
        offset=offset,
        trace_request_id=request_id_ctx.get(),
    )


@router.post("/worker-jobs/{job_id}/retry", response_model=AdminWorkerJobRetryResponse)
async def retry_worker_job(
    job_id: uuid.UUID,
    response: Response,
    payload: AdminWorkerJobRetryRequest,
    current_user: _AdminDep,
) -> AdminWorkerJobRetryResponse:
    """Safely requeue an eligible failed or dead-letter worker job with mandatory audit."""
    response.headers["Cache-Control"] = "no-store, private"
    return await _service.retry_worker_job(
        actor_user_id=current_user.user_id,
        job_id=job_id,
        payload=payload,
        request_id=request_id_ctx.get(),
    )


@router.get("/users", response_model=AdminUserListResponse)
async def list_admin_users(
    response: Response,
    _current_user: _AdminDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> AdminUserListResponse:
    """List registered non-erased users with masked identifiers for governance."""
    response.headers["Cache-Control"] = "no-store, private"
    return await _service.list_users(limit=limit, offset=offset)


@router.post("/users/{user_id}/status", response_model=AdminUserStatusResponse)
async def update_user_status(
    user_id: uuid.UUID,
    payload: AdminUserStatusRequest,
    current_user: _AdminDep,
) -> AdminUserStatusResponse:
    """Activate or suspend a user account with mandatory non-PII audited reason."""
    return await _service.set_user_active_status(
        actor_user_id=current_user.user_id,
        target_user_id=user_id,
        payload=payload,
        request_id=request_id_ctx.get(),
    )


@router.get("/listings", response_model=AdminListingListResponse)
async def list_admin_listings(
    response: Response,
    _current_user: _AdminDep,
    marketplace_type: Literal["agricultural", "commercial"] | None = None,
    moderation_status: str | None = Query(default=None, max_length=24),
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> AdminListingListResponse:
    """List agricultural and commercial property listings for admin moderation."""
    response.headers["Cache-Control"] = "no-store, private"
    return await _service.list_listings_for_moderation(
        marketplace_type=marketplace_type,
        moderation_status=moderation_status,
        limit=limit,
        offset=offset,
    )


@router.post("/listings/{property_id}/moderate", response_model=AdminListingModerateResponse)
async def moderate_admin_listing(
    property_id: uuid.UUID,
    payload: AdminListingModerateRequest,
    current_user: _AdminDep,
) -> AdminListingModerateResponse:
    """Approve, flag, or reject a property listing with mandatory audited reason."""
    return await _service.moderate_listing(
        actor_user_id=current_user.user_id,
        property_id=property_id,
        payload=payload,
        request_id=request_id_ctx.get(),
    )


@router.get("/storage/assets", response_model=AdminStorageAssetListResponse)
async def list_admin_storage_assets(
    response: Response,
    _current_user: _AdminDep,
    verification_status: str | None = Query(default=None, max_length=32),
    scan_status: str | None = Query(default=None, max_length=24),
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> AdminStorageAssetListResponse:
    """Inspect storage asset verification and malware scan status queue."""
    response.headers["Cache-Control"] = "no-store, private"
    return await _service.list_storage_assets_for_admin(
        verification_status=verification_status,
        scan_status=scan_status,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/storage/assets/{asset_id}/visibility",
    response_model=AdminStorageVisibilityResponse,
)
async def update_admin_storage_visibility(
    asset_id: uuid.UUID,
    payload: AdminStorageVisibilityRequest,
    current_user: _AdminDep,
) -> AdminStorageVisibilityResponse:
    """Promote or revoke public_approved visibility for clean sanitized listing photos."""
    return await _service.set_storage_asset_visibility(
        actor_user_id=current_user.user_id,
        asset_id=asset_id,
        payload=payload,
        request_id=request_id_ctx.get(),
    )
