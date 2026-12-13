"""AI Gateway API router."""

from app.modules._scaffold import build_module_router

router = build_module_router(
    prefix="/ai",
    tag="AI Gateway",
    module_name="ai_gateway",
    milestone="foundation_002",
)
