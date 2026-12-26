"""Fail-closed Redis 7 sliding-window rate limiter for storage upload and download endpoints."""

from __future__ import annotations

import secrets
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from redis.asyncio import Redis
from redis.asyncio import from_url as redis_from_url
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import ResponseError
from redis.exceptions import TimeoutError as RedisTimeoutError

from app.core.config import get_settings
from app.core.errors import ExternalServiceUnavailableError, TooManyRequestsError
from app.core.logging import get_logger
from app.modules.auth.infrastructure.redis_security import _LUA_SLIDING_WINDOW

logger = get_logger(__name__)

UPLOAD_USER_LIMIT_PER_HOUR = 20
UPLOAD_IP_LIMIT_PER_HOUR = 60
DOWNLOAD_USER_LIMIT_PER_HOUR = 120
WINDOW_ONE_HOUR_SECONDS = 3600


class StorageRateLimiter:
    """Sliding-window Redis ZSET limiter for Phase 3C storage actions."""

    def __init__(self, client: Redis | None = None) -> None:
        self._injected_client = client

    @asynccontextmanager
    async def _client_ctx(self) -> AsyncIterator[Redis]:
        if self._injected_client is not None:
            yield self._injected_client
            return
        settings = get_settings()
        client = redis_from_url(
            settings.redis_url,
            socket_connect_timeout=2.0,
            socket_timeout=2.0,
            decode_responses=True,
        )
        try:
            yield client
        finally:
            await client.aclose()

    async def _check_sliding_window(self, *, key: str, max_req: int, window_sec: int) -> None:
        now_ms = int(time.time() * 1000)
        member = f"{now_ms}:{secrets.token_hex(6)}"
        try:
            async with self._client_ctx() as client:
                allowed = int(
                    await client.eval(
                        _LUA_SLIDING_WINDOW,
                        1,
                        key,
                        str(now_ms),
                        str(window_sec * 1000),
                        str(max_req),
                        str(window_sec),
                        member,
                    )
                )
        except (RedisConnectionError, RedisTimeoutError, ResponseError) as exc:
            logger.error(
                "storage_rate_limiter_unavailable",
                error_type=type(exc).__name__,
                is_oom="OOM" in str(exc).upper(),
            )
            raise ExternalServiceUnavailableError(
                "Storage rate limiting service temporarily unavailable."
            ) from None

        if allowed != 1:
            raise TooManyRequestsError(
                "Storage operation rate limit exceeded. Please retry later.",
                headers={"Retry-After": str(window_sec)},
            )

    async def enforce_upload_limits(self, *, user_id: uuid.UUID, ip_hash: str) -> None:
        """Enforce 20/h per-user and 60/h per-IP upload initiation limits."""
        await self._check_sliding_window(
            key=f"rl:storage:up:user:{user_id}",
            max_req=UPLOAD_USER_LIMIT_PER_HOUR,
            window_sec=WINDOW_ONE_HOUR_SECONDS,
        )
        await self._check_sliding_window(
            key=f"rl:storage:up:ip:{ip_hash}",
            max_req=UPLOAD_IP_LIMIT_PER_HOUR,
            window_sec=WINDOW_ONE_HOUR_SECONDS,
        )

    async def enforce_download_limit(self, *, user_id: uuid.UUID) -> None:
        """Enforce 120/h per-user signed download URL limit."""
        await self._check_sliding_window(
            key=f"rl:storage:dl:user:{user_id}",
            max_req=DOWNLOAD_USER_LIMIT_PER_HOUR,
            window_sec=WINDOW_ONE_HOUR_SECONDS,
        )
