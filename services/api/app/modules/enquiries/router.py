"""Enquiries API router."""

from app.modules._scaffold import build_module_router

router = build_module_router(
    prefix="/enquiries",
    tag="Enquiries",
    module_name="enquiries",
    milestone="foundation_002",
)
