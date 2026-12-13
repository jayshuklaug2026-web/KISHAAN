"""Async Redis connectivity and readiness probe helpers."""

import asyncio

from redis.asyncio import from_url as redis_from_url

from app.core.config import get_settings


async def check_redis_health(timeout_seconds: float = 2.0) -> tuple[bool, str]:
    """Verify Redis connectivity via non-blocking async PING without exposing credentials."""
    settings = get_settings()
    client = redis_from_url(
        settings.redis_url,
        socket_connect_timeout=timeout_seconds,
        socket_timeout=timeout_seconds,
    )
    try:
        pong = await asyncio.wait_for(client.ping(), timeout=timeout_seconds)
        if pong:
            return True, "redis:ok"
        return False, "error:UnexpectedPingResponse"
    except Exception as exc:
        # Return exception class name only so REDIS_URL credentials are never leaked.
        return False, f"error:{type(exc).__name__}"
    finally:
        await client.aclose()
