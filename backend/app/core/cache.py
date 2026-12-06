"""Async Redis caching decorator for FastAPI endpoints."""

import asyncio as _asyncio
import hashlib
import json
import logging
import re
from collections.abc import Callable
from functools import wraps
from typing import Any, TypeVar

import redis.asyncio as aioredis

from app.core.config import settings

logger = logging.getLogger(__name__)

T = TypeVar("T")

MAX_PREFIX_LENGTH = 128
_VALID_PREFIX_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
_INVALIDATE_BATCH_SIZE = 500
_REDIS_TIMEOUT_SECONDS = 5.0

_pool: aioredis.Redis | None = None
_pool_loop: _asyncio.AbstractEventLoop | None = None


def _validate_prefix(prefix: str) -> str:
    """Validate a cache key prefix to prevent key/glob/control-char injection."""
    if not isinstance(prefix, str) or not prefix:
        raise ValueError("Cache prefix must be a non-empty string")
    if len(prefix) > MAX_PREFIX_LENGTH:
        raise ValueError(
            f"Cache prefix length {len(prefix)} exceeds limit of {MAX_PREFIX_LENGTH}"
        )
    if not _VALID_PREFIX_RE.fullmatch(prefix):
        raise ValueError(
            "Cache prefix may only contain ASCII letters, digits, '_', '.', and '-'"
        )
    return prefix


def _validate_ttl(ttl: int) -> int:
    """Validate Redis TTL in seconds (positive non-bool integer)."""
    if isinstance(ttl, bool) or not isinstance(ttl, int) or ttl <= 0:
        raise ValueError("Cache TTL must be a positive integer (not bool)")
    return ttl


def _reject_non_finite(token: str) -> Any:
    raise ValueError(f"Non-finite JSON constant not allowed in cache payload: {token}")


def _serialize_json(value: Any) -> str:
    return json.dumps(value, default=str, allow_nan=False)


def _deserialize_json(raw: str | bytes | bytearray) -> Any:
    if isinstance(raw, (bytes, bytearray)):
        text = raw.decode("utf-8")
    elif isinstance(raw, str):
        text = raw
    else:
        raise TypeError(f"Unsupported cache payload type: {type(raw).__name__}")
    return json.loads(text, parse_constant=_reject_non_finite)


async def get_redis() -> aioredis.Redis:
    """Return a shared async Redis connection pool.

    Recreates the pool when the running event loop changes — this handles
    test environments where each test case gets its own event loop.
    In production the loop never changes so the pool is created once.
    """
    global _pool, _pool_loop  # noqa: PLW0603
    current_loop = _asyncio.get_running_loop()
    if _pool is None or current_loop is not _pool_loop:
        redis_url = settings.REDIS_URL
        if not isinstance(redis_url, str) or not redis_url.strip():
            raise ValueError("REDIS_URL must be a non-empty string")
        _pool = aioredis.from_url(  # type: ignore[no-untyped-call]
            redis_url,
            decode_responses=True,
            max_connections=20,
            socket_connect_timeout=_REDIS_TIMEOUT_SECONDS,
            socket_timeout=_REDIS_TIMEOUT_SECONDS,
        )
        _pool_loop = current_loop
    return _pool


def _make_key(prefix: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> str:
    """Build a deterministic cache key from validated prefix and strict JSON args."""
    safe_prefix = _validate_prefix(prefix)
    raw = json.dumps(
        {"a": list(args), "k": kwargs},
        sort_keys=True,
        default=str,
        allow_nan=False,
    )
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
    return f"cache:{safe_prefix}:{digest}"


async def _read_cache(prefix: str, key: str) -> tuple[aioredis.Redis | None, bool, Any]:
    """Read and validate a cached entry; isolate Redis and payload corruption errors."""
    try:
        r = await get_redis()
        raw = await r.get(key)
    except (aioredis.RedisError, OSError):
        logger.warning("Redis unavailable, skipping cache read for %s", prefix)
        return None, False, None

    if raw is None:
        return r, False, None

    try:
        return r, True, _deserialize_json(raw)
    except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError):
        logger.warning("Corrupt cache payload for %s; evicting key", prefix)
        try:
            await r.delete(key)
        except (aioredis.RedisError, OSError):
            logger.warning("Failed to evict corrupt cache key for %s", prefix)
        return r, False, None


async def _write_cache(
    r: aioredis.Redis | None,
    prefix: str,
    key: str,
    value: Any,
    ttl: int,
) -> None:
    """Serialize strictly (no NaN/Infinity) and store in Redis with error isolation."""
    if r is None:
        return
    try:
        serialized = _serialize_json(value)
    except (TypeError, ValueError):
        logger.warning("Skipping cache write for %s: value is not strict JSON", prefix)
        return

    try:
        await r.set(key, serialized, ex=ttl)
    except (aioredis.RedisError, OSError):
        logger.warning("Redis unavailable, skipping cache write for %s", prefix)


def cached(ttl: int = 300, prefix: str | None = None) -> Callable[..., Any]:
    """Async caching decorator using Redis.

    Args:
        ttl: Time-to-live in seconds (default 300 = 5 min; positive non-bool int).
        prefix: Cache key prefix. Defaults to function name.

    Usage:
        @cached(ttl=60, prefix="environment_summary")
        async def get_environment_summary(environment_id: int) -> dict: ...
    """
    validated_ttl = _validate_ttl(ttl)
    validated_prefix = _validate_prefix(prefix) if prefix is not None else None

    def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
        key_prefix = (
            validated_prefix
            if validated_prefix is not None
            else _validate_prefix(fn.__name__)
        )

        @wraps(fn)
        async def wrapper(*args: Any, **kwargs: Any) -> Any:
            key = _make_key(key_prefix, args, kwargs)
            r, hit, cached_val = await _read_cache(key_prefix, key)
            if hit:
                return cached_val

            # Compute outside Redis error handling so fn is never double-executed.
            result = await fn(*args, **kwargs)
            await _write_cache(r, key_prefix, key, result, validated_ttl)
            return result

        return wrapper

    return decorator


async def get_or_cache(
    prefix: str,
    key_args: tuple[Any, ...],
    ttl: int,
    fn: Callable[[], Any],
) -> Any:
    """Check Redis cache; call fn() on miss and store result.

    The callable ``fn`` is an async zero-argument function (typically a
    lambda that closes over the DB session and other args).  This keeps
    the DB session inside the request scope and avoids the event-loop
    conflicts that arise from creating sessions inside cached functions.

    Falls back to calling ``fn()`` directly when Redis is unavailable.
    """
    safe_prefix = _validate_prefix(prefix)
    safe_ttl = _validate_ttl(ttl)
    key = _make_key(safe_prefix, key_args, {})

    r, hit, cached_val = await _read_cache(safe_prefix, key)
    if hit:
        return cached_val

    result = await fn()
    await _write_cache(r, safe_prefix, key, result, safe_ttl)
    return result


async def invalidate(prefix: str) -> int:
    """Delete all cache keys matching a validated prefix.

    Returns the number of keys deleted.
    """
    safe_prefix = _validate_prefix(prefix)
    deleted = 0
    try:
        r = await get_redis()
        batch: list[str] = []
        async for key in r.scan_iter(match=f"cache:{safe_prefix}:*"):
            batch.append(key)
            if len(batch) >= _INVALIDATE_BATCH_SIZE:
                deleted += int(await r.delete(*batch))
                batch.clear()
        if batch:
            deleted += int(await r.delete(*batch))
        return deleted
    except (aioredis.RedisError, OSError):
        logger.warning("Redis unavailable, cannot invalidate %s", safe_prefix)
        return deleted
