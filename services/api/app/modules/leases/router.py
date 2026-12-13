"""Leases API router."""

from app.modules._scaffold import build_module_router

router = build_module_router(
    prefix="/leases",
    tag="Leases",
    module_name="leases",
    milestone="foundation_002",
)
