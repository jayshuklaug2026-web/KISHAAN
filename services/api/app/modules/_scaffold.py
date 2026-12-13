"""Shared module status router helper for foundation milestones."""

from fastapi import APIRouter
from pydantic import BaseModel


class ModuleStatusResponse(BaseModel):
    """Describes module readiness without fabricating domain records."""

    module: str
    status: str
    milestone: str


def build_module_router(
    *, prefix: str, tag: str, module_name: str, milestone: str
) -> APIRouter:
    """Create a bounded-context router with a baseline status endpoint."""
    router = APIRouter(prefix=prefix, tags=[tag])

    @router.get("/_status", response_model=ModuleStatusResponse, include_in_schema=True)
    async def module_status() -> ModuleStatusResponse:
        return ModuleStatusResponse(
            module=module_name,
            status="initialized",
            milestone=milestone,
        )

    return router
