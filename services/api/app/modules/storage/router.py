"""FastAPI routers for Cloudflare R2 object storage (/api/v1/storage and /api/v1/admin/storage)."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from app.core.config import get_settings
from app.core.logging import request_id_ctx
from app.core.security import hash_token_sha256
from app.modules._scaffold import ModuleStatusResponse
from app.modules.auth.application.dependencies import CurrentUserDep, require_roles
from app.modules.auth.domain.security_helpers import extract_client_ip
from app.modules.storage.application.service import (
    StorageService,
    get_storage_service_dep,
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

router = APIRouter(prefix="/storage", tags=["Storage"])
admin_router = APIRouter(prefix="/admin/storage", tags=["Admin Storage"])

_AdminDep = Annotated[CurrentUserDep, Depends(require_roles("admin"))]
_ServiceDep = Annotated[StorageService, Depends(get_storage_service_dep)]


def _client_ip_hash(request: Request) -> str:
    client_ip = extract_client_ip(request, get_settings())
    return hash_token_sha256(client_ip)


@router.get("/_status", response_model=ModuleStatusResponse)
async def module_status() -> ModuleStatusResponse:
    """Module readiness endpoint matching existing bounded contexts."""
    return ModuleStatusResponse(module="storage", status="initialized", milestone="phase_3c")


@router.post(
    "/uploads",
    response_model=StorageUploadInitiateResponse,
    status_code=status.HTTP_201_CREATED,
)
async def initiate_upload(
    request: Request,
    response: Response,
    payload: StorageUploadInitiateRequest,
    current_user: CurrentUserDep,
    service: _ServiceDep,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> StorageUploadInitiateResponse:
    """Allocate private quarantine upload session and mint single-part presigned PUT URL."""
    response.headers["Cache-Control"] = "no-store, private"
    return await service.initiate_upload(
        actor_user_id=current_user.user_id,
        actor_roles=current_user.roles,
        payload=payload,
        idempotency_key=idempotency_key,
        ip_hash=_client_ip_hash(request),
        request_id=request_id_ctx.get(),
    )


@router.post("/uploads/{asset_id}/complete", response_model=StorageAssetResponse)
async def complete_upload(
    asset_id: uuid.UUID,
    request: Request,
    current_user: CurrentUserDep,
    service: _ServiceDep,
) -> StorageAssetResponse:
    """Verify quarantine binary via HeadObject + bounded Range GET and promote to private/."""
    return await service.complete_upload(
        actor_user_id=current_user.user_id,
        asset_id=asset_id,
        ip_hash=_client_ip_hash(request),
        request_id=request_id_ctx.get(),
    )


@router.post("/uploads/{asset_id}/cancel", status_code=status.HTTP_204_NO_CONTENT)
async def cancel_upload(
    asset_id: uuid.UUID,
    request: Request,
    current_user: CurrentUserDep,
    service: _ServiceDep,
) -> None:
    """Cancel an unexpired upload session and purge any quarantine object."""
    await service.cancel_upload(
        actor_user_id=current_user.user_id,
        asset_id=asset_id,
        ip_hash=_client_ip_hash(request),
        request_id=request_id_ctx.get(),
    )


@router.get("/assets", response_model=StorageAssetListResponse)
async def list_my_assets(
    current_user: CurrentUserDep,
    service: _ServiceDep,
    category: Annotated[str | None, Query(max_length=48)] = None,
    upload_status: Annotated[str | None, Query(max_length=24)] = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> StorageAssetListResponse:
    """List the authenticated owner's active non-revoked storage assets."""
    return await service.list_owner_assets(
        actor_user_id=current_user.user_id,
        category=category,
        upload_status=upload_status,
        limit=limit,
        offset=offset,
    )


@router.get("/assets/{asset_id}", response_model=StorageAssetResponse)
async def get_asset_metadata(
    asset_id: uuid.UUID,
    request: Request,
    current_user: CurrentUserDep,
    service: _ServiceDep,
    x_admin_reason: Annotated[str | None, Header(alias="X-Admin-Reason")] = None,
) -> StorageAssetResponse:
    """Retrieve sanitized metadata (owner, or audited admin with PII-free X-Admin-Reason)."""
    return await service.get_asset_metadata(
        actor_user_id=current_user.user_id,
        actor_roles=current_user.roles,
        asset_id=asset_id,
        admin_reason=x_admin_reason,
        ip_hash=_client_ip_hash(request),
        request_id=request_id_ctx.get(),
    )


@router.get("/assets/{asset_id}/download-url", response_model=StorageDownloadUrlResponse)
async def get_download_url(
    asset_id: uuid.UUID,
    request: Request,
    response: Response,
    current_user: CurrentUserDep,
    service: _ServiceDep,
    x_admin_reason: Annotated[str | None, Header(alias="X-Admin-Reason")] = None,
) -> StorageDownloadUrlResponse:
    """Mint short-lived (<=90s default) presigned attachment download URL."""
    response.headers["Cache-Control"] = "no-store, private"
    return await service.generate_download_url(
        actor_user_id=current_user.user_id,
        actor_roles=current_user.roles,
        asset_id=asset_id,
        admin_reason=x_admin_reason,
        ip_hash=_client_ip_hash(request),
        request_id=request_id_ctx.get(),
    )


@router.delete("/assets/{asset_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_asset(
    asset_id: uuid.UUID,
    request: Request,
    current_user: CurrentUserDep,
    service: _ServiceDep,
) -> None:
    """Logically delete owner asset (blocked 409 if held) and run post-commit R2 purge."""
    await service.delete_owner_asset(
        actor_user_id=current_user.user_id,
        asset_id=asset_id,
        ip_hash=_client_ip_hash(request),
        request_id=request_id_ctx.get(),
    )


@admin_router.post("/assets/{asset_id}/quarantine", response_model=AdminStorageQuarantineResponse)
async def admin_quarantine_asset(
    asset_id: uuid.UUID,
    request: Request,
    payload: AdminStorageQuarantineRequest,
    current_user: _AdminDep,
    service: _ServiceDep,
) -> AdminStorageQuarantineResponse:
    """Quarantine or release a storage asset with mandatory audited reason."""
    return await service.admin_quarantine_asset(
        actor_user_id=current_user.user_id,
        asset_id=asset_id,
        payload=payload,
        ip_hash=_client_ip_hash(request),
        request_id=request_id_ctx.get(),
    )


@admin_router.post("/assets/{asset_id}/delete", status_code=status.HTTP_204_NO_CONTENT)
async def admin_delete_asset(
    asset_id: uuid.UUID,
    request: Request,
    payload: AdminStorageDeleteRequest,
    current_user: _AdminDep,
    service: _ServiceDep,
) -> None:
    """Audited administrator deletion with optional retention override (blocked on legal_hold)."""
    await service.admin_delete_asset(
        actor_user_id=current_user.user_id,
        asset_id=asset_id,
        payload=payload,
        ip_hash=_client_ip_hash(request),
        request_id=request_id_ctx.get(),
    )
