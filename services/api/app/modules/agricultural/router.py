"""Agricultural marketplace API router."""

from app.modules._scaffold import build_module_router

router = build_module_router(
    prefix="/agricultural",
    tag="Agricultural Marketplace",
    module_name="agricultural",
    milestone="foundation_002",
)
