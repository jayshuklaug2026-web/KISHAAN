"""Admin API router."""

from app.modules._scaffold import build_module_router

router = build_module_router(
    prefix="/admin",
    tag="Admin",
    module_name="admin",
    milestone="foundation_002",
)
