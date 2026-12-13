"""Verification API router."""

from app.modules._scaffold import build_module_router

router = build_module_router(
    prefix="/verification",
    tag="Verification",
    module_name="verification",
    milestone="foundation_002",
)
