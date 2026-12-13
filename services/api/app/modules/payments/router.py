"""Payments API router."""

from app.modules._scaffold import build_module_router

router = build_module_router(
    prefix="/payments",
    tag="Payments",
    module_name="payments",
    milestone="foundation_002",
)
