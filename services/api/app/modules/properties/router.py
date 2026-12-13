"""Shared properties API router."""

from app.modules._scaffold import build_module_router

router = build_module_router(
    prefix="/properties",
    tag="Properties",
    module_name="properties",
    milestone="foundation_002",
)
