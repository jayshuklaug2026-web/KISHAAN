"""Commercial & industrial marketplace API router."""

from app.modules._scaffold import build_module_router

router = build_module_router(
    prefix="/commercial",
    tag="Commercial Marketplace",
    module_name="commercial",
    milestone="foundation_002",
)
