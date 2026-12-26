"""Redis 7 Lua security store: OTP Hash CAS, owner locks, quotas, budget & OOM safety."""

from __future__ import annotations

import hmac
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

from redis.asyncio import Redis
from redis.asyncio import from_url as redis_from_url
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import ResponseError
from redis.exceptions import TimeoutError as RedisTimeoutError

from app.core.config import get_settings
from app.core.errors import ExternalServiceUnavailableError
from app.core.logging import get_logger
from app.core.security import hash_token_sha256

logger = get_logger(__name__)

# Lua scripts complying strictly with Redis 7 Hash vs. String semantics
_LUA_SLIDING_WINDOW = """
local key = KEYS[1]
local now_ms = tonumber(ARGV[1])
local window_ms = tonumber(ARGV[2])
local max_req = tonumber(ARGV[3])
local window_sec = tonumber(ARGV[4])
local member = ARGV[5]

redis.call('ZREMRANGEBYSCORE', key, '-inf', now_ms - window_ms)
local current = redis.call('ZCARD', key)
if current >= max_req then
    redis.call('EXPIRE', key, window_sec)
    return 0
end
redis.call('ZADD', key, now_ms, member)
redis.call('EXPIRE', key, window_sec)
return 1
"""

_LUA_BUDGET_RESERVE = """
local key = KEYS[1]
local daily_limit = tonumber(ARGV[1])
local ttl_sec = tonumber(ARGV[2])

local val = redis.call('INCR', key)
if val > daily_limit then
    redis.call('DECR', key)
    return 0
end
if val == 1 or redis.call('TTL', key) < 0 then
    redis.call('EXPIRE', key, ttl_sec)
end
return val
"""

_LUA_BUDGET_REFUND = """
local key = KEYS[1]
local cur = tonumber(redis.call('GET', key) or '0')
if cur > 0 then
    return redis.call('DECR', key)
end
return 0
"""

_LUA_OWNER_RELEASE = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('DEL', KEYS[1])
end
return 0
"""

_LUA_OTP_VERIFY_PRECHECK = """
local vlock_key = KEYS[1]
local lock_key = KEYS[2]
local chal_key = KEYS[3]
local vlock_id = ARGV[1]
local vlock_px = tonumber(ARGV[2])
local max_attempts = tonumber(ARGV[3])
local lockout_sec = tonumber(ARGV[4])

local acquired = redis.call('SET', vlock_key, vlock_id, 'NX', 'PX', vlock_px)
if not acquired then
    return {'CONTENDED'}
end

if redis.call('EXISTS', lock_key) == 1 then
    if redis.call('GET', vlock_key) == vlock_id then
        redis.call('DEL', vlock_key)
    end
    local ttl = redis.call('TTL', lock_key)
    if ttl < 1 then ttl = lockout_sec end
    return {'LOCKED', tostring(ttl)}
end

if redis.call('EXISTS', chal_key) == 0 then
    if redis.call('GET', vlock_key) == vlock_id then
        redis.call('DEL', vlock_key)
    end
    return {'EXPIRED'}
end

local new_attempts = redis.call('HINCRBY', chal_key, 'attempts', 1)
if new_attempts > max_attempts then
    redis.call('SET', lock_key, '1', 'EX', lockout_sec)
    redis.call('DEL', chal_key)
    if redis.call('GET', vlock_key) == vlock_id then
        redis.call('DEL', vlock_key)
    end
    return {'LOCKED', tostring(lockout_sec)}
end

local salt = redis.call('HGET', chal_key, 'salt')
local expected_hash = redis.call('HGET', chal_key, 'expected_hash')
if not salt or not expected_hash then
    if redis.call('GET', vlock_key) == vlock_id then
        redis.call('DEL', vlock_key)
    end
    return {'EXPIRED'}
end

return {'OK', salt, expected_hash, tostring(new_attempts)}
"""

_LUA_OTP_CONSUME_CAS = """
local chal_key = KEYS[1]
local vlock_key = KEYS[2]
local expected_hash = ARGV[1]
local vlock_id = ARGV[2]

local current = redis.call('HGET', chal_key, 'expected_hash')
if redis.call('GET', vlock_key) == vlock_id then
    redis.call('DEL', vlock_key)
end
if current and current == expected_hash then
    redis.call('DEL', chal_key)
    return 1
end
return 0
"""

_LUA_OTP_RECORD_FAILURE = """
local chal_key = KEYS[1]
local lock_key = KEYS[2]
local vlock_key = KEYS[3]
local vlock_id = ARGV[1]
local max_attempts = tonumber(ARGV[2])
local lockout_sec = tonumber(ARGV[3])

if redis.call('GET', vlock_key) == vlock_id then
    redis.call('DEL', vlock_key)
end

local attempts = tonumber(redis.call('HGET', chal_key, 'attempts') or '0')
if attempts >= max_attempts then
    redis.call('SET', lock_key, '1', 'EX', lockout_sec)
    redis.call('DEL', chal_key)
    return 'LOCKED'
end
return 'INVALID'
"""


def _decode(val: Any) -> str:
    if isinstance(val, bytes):
        return val.decode("utf-8")
    return str(val)


@dataclass(frozen=True, slots=True)
class RedisCapacityStatus:
    """Memory capacity telemetry evaluated against Redis maxmemory thresholds."""

    used_memory: int
    maxmemory: int
    usage_ratio: float
    level: str  # ok | warning | critical | oom | unconfigured


def evaluate_memory_thresholds(used_memory: int, maxmemory: int) -> RedisCapacityStatus:
    """Evaluate 70% warn, 85% critical, and 100% OOM capacity thresholds."""
    if maxmemory <= 0:
        return RedisCapacityStatus(
            used_memory=used_memory,
            maxmemory=maxmemory,
            usage_ratio=0.0,
            level="unconfigured",
        )
    ratio = used_memory / maxmemory
    if ratio >= 1.0:
        level = "oom"
    elif ratio >= 0.85:
        level = "critical"
    elif ratio >= 0.70:
        level = "warning"
    else:
        level = "ok"
    return RedisCapacityStatus(
        used_memory=used_memory,
        maxmemory=maxmemory,
        usage_ratio=round(ratio, 4),
        level=level,
    )


class RedisSecurityStore:
    """Encapsulates all fail-closed security Redis operations for auth & OTP."""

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

    def _raise_unavailable(self, exc: Exception, operation: str) -> ExternalServiceUnavailableError:
        err_msg = str(exc)
        is_oom = "OOM" in err_msg.upper()
        logger.error(
            "redis_security_store_unavailable",
            operation=operation,
            error_type=type(exc).__name__,
            is_oom=is_oom,
        )
        return ExternalServiceUnavailableError(
            "Security verification service temporarily unavailable."
        )

    async def check_capacity(self) -> RedisCapacityStatus:
        """Inspect Redis INFO memory without leaking connection credentials."""
        try:
            async with self._client_ctx() as client:
                info = await client.info("memory")
        except (RedisConnectionError, RedisTimeoutError, ResponseError) as exc:
            raise self._raise_unavailable(exc, "info_memory") from None
        used = int(info.get("used_memory", 0))
        maxmem = int(info.get("maxmemory", 0))
        status = evaluate_memory_thresholds(used, maxmem)
        if status.level in {"warning", "critical", "oom"}:
            logger.warning(
                "redis_memory_threshold",
                level=status.level,
                usage_ratio=status.usage_ratio,
                used_memory=status.used_memory,
                maxmemory=status.maxmemory,
            )
        return status

    async def check_rate_limit(
        self,
        *,
        key: str,
        now_ms: int,
        window_seconds: int,
        max_requests: int,
    ) -> bool:
        """Atomically enforce sliding-window limit and refresh TTL via Redis Lua ZSET."""
        member = f"{now_ms}:{secrets.token_hex(4)}"
        try:
            async with self._client_ctx() as client:
                res = await client.eval(
                    _LUA_SLIDING_WINDOW,
                    1,
                    key,
                    now_ms,
                    window_seconds * 1000,
                    max_requests,
                    window_seconds,
                    member,
                )
                return int(res) == 1
        except (RedisConnectionError, RedisTimeoutError, ResponseError) as exc:
            raise self._raise_unavailable(exc, "sliding_window") from None

    async def check_otp_lock_and_cooldown(self, phone_hash: str) -> tuple[str | None, int]:
        """Check whether phone is locked out or in resend cooldown (`LOCKED`/`COOLDOWN`)."""
        try:
            async with self._client_ctx() as client:
                lock_ttl = await client.ttl(f"otp:lock:{phone_hash}")
                if int(lock_ttl) > 0:
                    return "LOCKED", int(lock_ttl)
                cd_ttl = await client.ttl(f"otp:cd:{phone_hash}")
                if int(cd_ttl) > 0:
                    return "COOLDOWN", int(cd_ttl)
                return None, 0
        except (RedisConnectionError, RedisTimeoutError, ResponseError) as exc:
            raise self._raise_unavailable(exc, "lock_cooldown_check") from None

    async def get_idempotency_status(self, idemp_hash: str) -> str | None:
        try:
            async with self._client_ctx() as client:
                val = await client.get(f"otp:idemp:{idemp_hash}")
                return _decode(val) if val is not None else None
        except (RedisConnectionError, RedisTimeoutError, ResponseError) as exc:
            raise self._raise_unavailable(exc, "idemp_get") from None

    async def set_idempotency_status(
        self, idemp_hash: str, status_value: str, ttl_seconds: int = 60
    ) -> None:
        try:
            async with self._client_ctx() as client:
                await client.set(f"otp:idemp:{idemp_hash}", status_value, ex=ttl_seconds)
        except (RedisConnectionError, RedisTimeoutError, ResponseError) as exc:
            raise self._raise_unavailable(exc, "idemp_set") from None

    async def acquire_inflight(self, phone_hash: str, ttl_seconds: int = 10) -> str | None:
        token = secrets.token_hex(8)
        try:
            async with self._client_ctx() as client:
                acquired = await client.set(
                    f"otp:inflight:{phone_hash}", token, nx=True, ex=ttl_seconds
                )
                return token if acquired else None
        except (RedisConnectionError, RedisTimeoutError, ResponseError) as exc:
            raise self._raise_unavailable(exc, "inflight_acquire") from None

    async def release_inflight(self, phone_hash: str, token: str) -> None:
        try:
            async with self._client_ctx() as client:
                await client.eval(_LUA_OWNER_RELEASE, 1, f"otp:inflight:{phone_hash}", token)
        except (RedisConnectionError, RedisTimeoutError, ResponseError) as exc:
            logger.warning(
                "redis_inflight_release_failed",
                error_type=type(exc).__name__,
            )

    async def reserve_daily_budget(self, date_str: str, daily_limit: int) -> bool:
        try:
            async with self._client_ctx() as client:
                res = await client.eval(
                    _LUA_BUDGET_RESERVE, 1, f"otp:budget:{date_str}", daily_limit, 172800
                )
                return int(res) > 0
        except (RedisConnectionError, RedisTimeoutError, ResponseError) as exc:
            raise self._raise_unavailable(exc, "budget_reserve") from None

    async def refund_daily_budget(self, date_str: str) -> None:
        try:
            async with self._client_ctx() as client:
                await client.eval(_LUA_BUDGET_REFUND, 1, f"otp:budget:{date_str}")
        except (RedisConnectionError, RedisTimeoutError, ResponseError) as exc:
            logger.warning("redis_budget_refund_failed", error_type=type(exc).__name__)

    async def store_otp_challenge(
        self, *, phone_hash: str, salt: str, expected_hash: str, ttl_seconds: int
    ) -> None:
        key = f"otp:chal:{phone_hash}"
        try:
            async with self._client_ctx() as client:
                pipe = client.pipeline(transaction=True)
                pipe.hset(
                    key,
                    mapping={"salt": salt, "expected_hash": expected_hash, "attempts": "0"},
                )
                pipe.expire(key, ttl_seconds)
                await pipe.execute()
        except (RedisConnectionError, RedisTimeoutError, ResponseError) as exc:
            raise self._raise_unavailable(exc, "store_otp_challenge") from None

    async def delete_otp_challenge(self, phone_hash: str) -> None:
        try:
            async with self._client_ctx() as client:
                await client.delete(f"otp:chal:{phone_hash}")
        except (RedisConnectionError, RedisTimeoutError, ResponseError) as exc:
            logger.warning("redis_delete_challenge_failed", error_type=type(exc).__name__)

    async def set_cooldown(self, phone_hash: str, cooldown_seconds: int) -> None:
        try:
            async with self._client_ctx() as client:
                await client.set(f"otp:cd:{phone_hash}", "1", ex=cooldown_seconds)
        except (RedisConnectionError, RedisTimeoutError, ResponseError) as exc:
            raise self._raise_unavailable(exc, "set_cooldown") from None

    async def set_reconcile_telemetry(self, request_id: str, status_tag: str) -> None:
        try:
            async with self._client_ctx() as client:
                await client.set(f"otp:reconcile:{request_id}", status_tag, ex=604800)
        except (RedisConnectionError, RedisTimeoutError, ResponseError) as exc:
            logger.warning(
                "redis_reconcile_telemetry_failed",
                request_id=request_id,
                error_type=type(exc).__name__,
            )

    async def verify_and_consume_otp(
        self,
        *,
        phone_hash: str,
        otp_code: str,
        max_attempts: int = 5,
        lockout_seconds: int = 900,
    ) -> tuple[str, int]:
        """Atomically verify OTP using Hash Lua + constant-time Python + try/finally cleanup.

        Returns tuple `(outcome, retry_after_seconds)` where outcome is one of:
        `'CONSUMED'`, `'CONTENDED'`, `'LOCKED'`, `'EXPIRED'`, `'INVALID'`.
        """
        vlock_key = f"otp:vlock:{phone_hash}"
        lock_key = f"otp:lock:{phone_hash}"
        chal_key = f"otp:chal:{phone_hash}"
        vlock_id = secrets.token_hex(8)

        try:
            async with self._client_ctx() as client:
                pre_raw = await client.eval(
                    _LUA_OTP_VERIFY_PRECHECK,
                    3,
                    vlock_key,
                    lock_key,
                    chal_key,
                    vlock_id,
                    2000,
                    max_attempts,
                    lockout_seconds,
                )
                pre = [_decode(x) for x in pre_raw]
                status_tag = pre[0]
                if status_tag == "CONTENDED":
                    return "CONTENDED", 1
                if status_tag == "LOCKED":
                    return "LOCKED", int(pre[1]) if len(pre) > 1 else lockout_seconds
                if status_tag == "EXPIRED":
                    return "EXPIRED", 0

                salt, expected_hash = pre[1], pre[2]
                try:
                    computed = hash_token_sha256(f"{salt}:{otp_code}")
                    is_match = hmac.compare_digest(computed, expected_hash)
                    if is_match:
                        consumed = await client.eval(
                            _LUA_OTP_CONSUME_CAS,
                            2,
                            chal_key,
                            vlock_key,
                            expected_hash,
                            vlock_id,
                        )
                        return ("CONSUMED", 0) if int(consumed) == 1 else ("EXPIRED", 0)

                    fail_res = _decode(
                        await client.eval(
                            _LUA_OTP_RECORD_FAILURE,
                            3,
                            chal_key,
                            lock_key,
                            vlock_key,
                            vlock_id,
                            max_attempts,
                            lockout_seconds,
                        )
                    )
                    if fail_res == "LOCKED":
                        return "LOCKED", lockout_seconds
                    return "INVALID", 0
                finally:
                    # Owner-safe vlock release even if an unexpected exception interrupts Python
                    await client.eval(_LUA_OWNER_RELEASE, 1, vlock_key, vlock_id)
        except (RedisConnectionError, RedisTimeoutError, ResponseError) as exc:
            raise self._raise_unavailable(exc, "verify_otp") from None
