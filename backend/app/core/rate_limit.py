"""Shared SlowAPI rate limiter instance with hardened IP extraction and bounds.

Import `limiter` and `rate_limit` from here to apply per-endpoint or global limits.
The `default_limits` applies to every route that does not have an explicit limit.
"""

import ipaddress
import logging
import math
import re
import threading
import time
from collections.abc import Callable
from typing import Any

import redis.asyncio as aioredis
from limits import parse_many
from limits.storage import MemoryStorage
from slowapi import Limiter
from starlette.requests import Request

logger = logging.getLogger(__name__)

DEFAULT_RATE_LIMIT = "200/minute"
DEFAULT_MAX_MEMORY_BUCKETS = 10_000

_MAX_CLIENT_IP_LENGTH = 64
_MAX_REDIS_KEY_LENGTH = 256
_SAFE_KEY_RE = re.compile(r"^[A-Za-z0-9_.:-]+$")
# limits.parse_many silently coerces "10/0minute" and "10 per 0 minute" to 1 minute; reject explicitly.
_NON_POSITIVE_WINDOW_RE = re.compile(
    r"(?i)(?:/|(?<![a-z])per(?![a-z]))\s*(?:0+(?:\b|[^0-9])|-\d+)"
)

_REDIS_INCR_WITH_TTL_LUA = """
local current = redis.call('INCR', KEYS[1])
if current == 1 or redis.call('TTL', KEYS[1]) == -1 then
    redis.call('EXPIRE', KEYS[1], tonumber(ARGV[1]))
end
return current
"""


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def get_client_ip(request: Request) -> str:
    """Return the normalized TCP peer IP address for ``request``.

    Deliberately ignores spoofable proxy headers (``X-Forwarded-For``,
    ``X-Real-IP``), rejects whitespace/control-character injection, and
    canonicalizes IPv4-mapped IPv6 addresses (e.g. ``::ffff:127.0.0.1`` ->
    ``127.0.0.1``) so representation variants cannot bypass rate limits.
    """
    client = getattr(request, "client", None)
    raw_host = getattr(client, "host", None)
    if not isinstance(raw_host, str) or len(raw_host) > _MAX_CLIENT_IP_LENGTH:
        return "unknown"
    if _has_control_chars(raw_host):
        return "unknown"

    candidate = raw_host.strip()
    if not candidate or any(ch.isspace() for ch in candidate):
        return "unknown"

    try:
        parsed = ipaddress.ip_address(candidate)
    except ValueError:
        return "unknown"

    if isinstance(parsed, ipaddress.IPv6Address) and parsed.ipv4_mapped is not None:
        return str(parsed.ipv4_mapped)
    return str(parsed)


def validate_limit_string(limit_string: str) -> str:
    """Validate a SlowAPI / ``limits`` rate-limit specification eagerly."""
    if not isinstance(limit_string, str) or _has_control_chars(limit_string):
        raise ValueError(
            "Rate limit string must be a string without control characters"
        )
    cleaned = limit_string.strip()
    if not cleaned:
        raise ValueError("Rate limit string must not be empty")
    if _NON_POSITIVE_WINDOW_RE.search(cleaned):
        raise ValueError(f"Rate limit window must be positive: {limit_string!r}")

    items = parse_many(cleaned)
    if not items:
        raise ValueError(f"Invalid rate limit string: {limit_string!r}")

    for item in items:
        if item.amount <= 0 or item.multiples <= 0 or item.get_expiry() <= 0:
            raise ValueError(
                f"Rate limit amount and window must be positive: {limit_string!r}"
            )
    return cleaned


class BoundedMemoryStorage(MemoryStorage):
    """In-memory ``limits`` storage with a strict upper bound on active buckets."""

    def __init__(
        self, max_keys: int = DEFAULT_MAX_MEMORY_BUCKETS, **options: Any
    ) -> None:
        if isinstance(max_keys, bool) or not isinstance(max_keys, int) or max_keys <= 0:
            raise ValueError("max_keys must be a positive integer")
        super().__init__(**options)
        self.max_keys = max_keys
        self._evict_lock = threading.RLock()

    def _evict_if_needed(self, incoming_key: str, now: float) -> None:
        with self._evict_lock:
            if incoming_key in self.storage or len(self.storage) < self.max_keys:
                return

            expired = [k for k, exp in list(self.expirations.items()) if exp <= now]
            for expired_key in expired:
                self.storage.pop(expired_key, None)
                self.expirations.pop(expired_key, None)
                self.locks.pop(expired_key, None)

            while len(self.storage) >= self.max_keys:
                keys = list(self.storage.keys())
                if not keys:
                    return
                victim = min(
                    keys,
                    key=lambda k: self.expirations.get(k, 0.0),
                )
                self.storage.pop(victim, None)
                self.expirations.pop(victim, None)
                self.locks.pop(victim, None)

    def incr(self, key: str, expiry: float, amount: int = 1) -> int:
        if isinstance(amount, bool) or not isinstance(amount, int) or amount <= 0:
            raise ValueError("amount must be a positive integer")
        if (
            isinstance(expiry, bool)
            or not isinstance(expiry, (int, float))
            or not math.isfinite(expiry)
            or expiry <= 0
        ):
            raise ValueError("expiry must be a positive finite number")

        with self._evict_lock:
            self._evict_if_needed(key, time.time())
            return int(super().incr(key, expiry, amount))

    def reset(self) -> int | None:
        with self._evict_lock:
            result = super().reset()
            self.locks.clear()
            return result


_redis_fallback_storage = BoundedMemoryStorage(max_keys=DEFAULT_MAX_MEMORY_BUCKETS)


def _attach_bounded_storage(
    target: Limiter, max_keys: int = DEFAULT_MAX_MEMORY_BUCKETS
) -> Limiter:
    primary_storage = BoundedMemoryStorage(max_keys=max_keys)
    target._storage = primary_storage
    target._limiter.storage = primary_storage
    fallback_limiter = target._fallback_limiter
    if fallback_limiter is not None:
        fallback_storage = BoundedMemoryStorage(max_keys=max_keys)
        target._fallback_storage = fallback_storage
        fallback_limiter.storage = fallback_storage
    return target


limiter: Limiter = _attach_bounded_storage(
    Limiter(
        key_func=get_client_ip,
        default_limits=[validate_limit_string(DEFAULT_RATE_LIMIT)],
        swallow_errors=True,
        in_memory_fallback_enabled=True,
    )
)


def rate_limit(limit_string: str) -> Callable[[Any], Any]:
    """Decorator factory for per-endpoint rate limits with eager validation."""
    validated = validate_limit_string(limit_string)
    return limiter.limit(validated)


async def check_redis_rate_limit(
    redis_client: Any,
    key: str,
    limit: int,
    window_seconds: int,
    *,
    fallback_storage: BoundedMemoryStorage | None = None,
) -> tuple[bool, int]:
    """Fixed-window Redis rate check with missing-TTL healing and bounded fallback.

    Returns ``(allowed, remaining)``. When Redis reports ``ttl == -1`` on an
    existing key (e.g. crash between ``INCR`` and ``EXPIRE``), the key's expiry
    is healed immediately so clients are never permanently locked out. On Redis
    failures, seamlessly falls back to a bounded in-memory counter.
    """
    if (
        not isinstance(key, str)
        or not key
        or len(key) > _MAX_REDIS_KEY_LENGTH
        or not _SAFE_KEY_RE.fullmatch(key)
    ):
        raise ValueError("Rate limit key must be a non-empty safe identifier")
    if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
        raise ValueError("limit must be a positive integer")
    if (
        isinstance(window_seconds, bool)
        or not isinstance(window_seconds, int)
        or window_seconds <= 0
    ):
        raise ValueError("window_seconds must be a positive integer")

    redis_key = f"ratelimit:{key}"
    count: int | None = None
    try:
        eval_fn = getattr(redis_client, "eval", None)
        if callable(eval_fn):
            try:
                count = int(
                    await eval_fn(
                        _REDIS_INCR_WITH_TTL_LUA, 1, redis_key, window_seconds
                    )
                )
            except (NotImplementedError, aioredis.ResponseError):
                count = None

        if count is None:
            count = int(await redis_client.incr(redis_key))
            try:
                if count == 1:
                    await redis_client.expire(redis_key, window_seconds)
                else:
                    ttl = await redis_client.ttl(redis_key)
                    if ttl == -1:
                        logger.warning(
                            "Healing missing TTL on rate limit key %s", redis_key
                        )
                        await redis_client.expire(redis_key, window_seconds)
            except (aioredis.RedisError, OSError):
                logger.warning(
                    "Redis TTL/EXPIRE failed after INCR for %s; enforcing authoritative Redis count %d",
                    redis_key,
                    count,
                )
    except (aioredis.RedisError, OSError):
        if count is None:
            logger.warning(
                "Redis unavailable during rate limit check for %s; using bounded in-memory fallback",
                redis_key,
            )
            store = (
                fallback_storage
                if fallback_storage is not None
                else _redis_fallback_storage
            )
            count = store.incr(redis_key, float(window_seconds))

    assert count is not None
    remaining = max(0, limit - count)
    return count <= limit, remaining
