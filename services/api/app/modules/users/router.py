"""Users & profiles API router."""

from app.modules._scaffold import build_module_router

router = build_module_router(
    prefix="/users",
    tag="Users",
    module_name="users",
    milestone="foundation_002",
)
