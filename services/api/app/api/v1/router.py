"""Version 1 API router aggregating all KISHAAN bounded-context modules."""

from fastapi import APIRouter

from app.modules.admin.router import router as admin_router
from app.modules.agricultural.router import router as agricultural_router
from app.modules.ai_gateway.router import router as ai_gateway_router
from app.modules.auth.router import router as auth_router
from app.modules.commercial.router import router as commercial_router
from app.modules.enquiries.router import router as enquiries_router
from app.modules.leases.router import router as leases_router
from app.modules.notifications.router import router as notifications_router
from app.modules.payments.router import router as payments_router
from app.modules.properties.router import router as properties_router
from app.modules.storage.router import admin_router as storage_admin_router
from app.modules.storage.router import router as storage_router
from app.modules.users.router import router as users_router
from app.modules.verification.router import router as verification_router

api_v1_router = APIRouter()

for module_router in (
    auth_router,
    users_router,
    properties_router,
    agricultural_router,
    commercial_router,
    enquiries_router,
    leases_router,
    payments_router,
    verification_router,
    notifications_router,
    ai_gateway_router,
    admin_router,
    storage_router,
    storage_admin_router,
):
    api_v1_router.include_router(module_router)
