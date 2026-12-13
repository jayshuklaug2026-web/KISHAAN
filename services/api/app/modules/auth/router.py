"""Authentication API router."""

from app.modules._scaffold import build_module_router

router = build_module_router(
    prefix="/auth",
    tag="Auth",
    module_name="auth",
    milestone="foundation_002",
)
