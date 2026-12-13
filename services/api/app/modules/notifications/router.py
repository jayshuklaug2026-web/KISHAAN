"""Notifications API router."""

from app.modules._scaffold import build_module_router

router = build_module_router(
    prefix="/notifications",
    tag="Notifications",
    module_name="notifications",
    milestone="foundation_002",
)
