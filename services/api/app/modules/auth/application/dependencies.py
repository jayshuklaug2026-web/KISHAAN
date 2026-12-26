"""FastAPI authentication and RBAC dependencies reading verified tokens and user state."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.errors import ForbiddenError, UnauthorizedError
from app.core.security import verify_access_token
from app.core.uow import AsyncUnitOfWork
from app.modules.users.infrastructure.repository import UserRepository

_bearer_scheme = HTTPBearer(auto_error=False)


@dataclass(frozen=True, slots=True)
class AuthenticatedUser:
    """Verified identity principal injected into protected endpoints."""

    user_id: uuid.UUID
    roles: frozenset[str]
    token_version: int
    token_jti: str


async def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)],
) -> AuthenticatedUser:
    """Validate Bearer JWT and cross-check live DB user state and token_version."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise UnauthorizedError("Missing Bearer authentication token.")

    claims = verify_access_token(credentials.credentials)
    try:
        user_id = uuid.UUID(str(claims["sub"]))
    except ValueError as exc:
        raise UnauthorizedError("Invalid authentication subject claim.") from exc

    token_version = claims.get("ver")
    if not isinstance(token_version, int):
        raise UnauthorizedError("Invalid token version claim.")

    async with AsyncUnitOfWork() as uow:
        repo = UserRepository(uow.repo_session)
        user = await repo.get_by_id_with_roles(user_id)
        if user is None or not user.is_active or user.anonymized_at is not None:
            raise UnauthorizedError("Account is inactive or unavailable.")
        if user.token_version != token_version:
            raise UnauthorizedError("Authentication token has been revoked.")
        roles = frozenset(assignment.role_code for assignment in user.roles)

    return AuthenticatedUser(
        user_id=user_id,
        roles=roles,
        token_version=token_version,
        token_jti=str(claims["jti"]),
    )


CurrentUserDep = Annotated[AuthenticatedUser, Depends(get_current_user)]


def require_roles(
    *allowed_roles: str,
) -> Callable[[CurrentUserDep], Coroutine[Any, Any, AuthenticatedUser]]:
    """Return a FastAPI dependency enforcing membership in at least one required role."""
    allowed = frozenset(allowed_roles)

    async def _require_roles_dep(current_user: CurrentUserDep) -> AuthenticatedUser:
        if not (current_user.roles & allowed):
            raise ForbiddenError("Insufficient permissions for this operation.")
        return current_user

    return _require_roles_dep
