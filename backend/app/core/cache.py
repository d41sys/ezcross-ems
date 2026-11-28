"""Async Redis caching decorator for FastAPI endpoints."""

import asyncio as _asyncio
import hashlib
import json
import logging
from collections.abc import Callable
from functools import wraps
from typing import Any, TypeVar

import redis.asyncio as aioredis

from app.core.config import settings

logger = logging.getLogger(__name__)

T = TypeVar("T")

_pool: aioredis.Redis | None = None
_pool_loop: _asyncio.AbstractEventLoop | None = None


async def get_redis() -> aioredis.Redis:
    """Return a shared async Redis connection pool.

    Recreates the pool when the running event loop changes — this handles
    test environments where each test case gets its own event loop.
    In production the loop never changes so the pool is created once.
    """
    global _pool, _pool_loop  # noqa: PLW0603
    current_loop = _asyncio.get_running_loop()
    if _pool is None or current_loop is not _pool_loop:
        _pool = aioredis.from_url(  # type: ignore[no-untyped-call]
            settings.REDIS_URL,
            decode_responses=True,
            max_connections=20,
        )
        _pool_loop = current_loop
    return _pool


def _make_key(prefix: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> str:
    """Build a deterministic cache key from function arguments."""
    raw = json.dumps({"a": list(args), "k": kwargs}, sort_keys=True, default=str)
    digest = hashlib.sha256(raw.encode()).hexdigest()[:16]
    return f"cache:{prefix}:{digest}"


def cached(ttl: int = 300, prefix: str | None = None) -> Callable:  # type: ignore[type-arg]
    """Async caching decorator using Redis.

    Args:
        ttl: Time-to-live in seconds (default 300 = 5 min).
        prefix: Cache key prefix. Defaults to function name.

    Usage:
        @cached(ttl=60, prefix="environment_summary")
        async def get_environment_summary(environment_id: int) -> dict: ...
    """

    def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
        key_prefix = prefix or fn.__name__

        @wraps(fn)
        async def wrapper(*args: Any, **kwargs: Any) -> Any:
            try:
                r = await get_redis()
                key = _make_key(key_prefix, args, kwargs)

                # Try cache hit
                raw = await r.get(key)
                if raw is not None:
                    return json.loads(raw)

                # Cache miss — call function
                result = await fn(*args, **kwargs)

                # Store result
                await r.set(key, json.dumps(result, default=str), ex=ttl)
                return result
            except (aioredis.ConnectionError, aioredis.TimeoutError):
                # Redis down — fall through to direct call
                logger.warning("Redis unavailable, skipping cache for %s", key_prefix)
                return await fn(*args, **kwargs)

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
    try:
        r = await get_redis()
        key = _make_key(prefix, key_args, {})

        raw = await r.get(key)
        if raw is not None:
            return json.loads(raw)

        result = await fn()
        await r.set(key, json.dumps(result, default=str), ex=ttl)
        return result
    except (aioredis.ConnectionError, aioredis.TimeoutError):
        logger.warning("Redis unavailable, skipping cache for %s", prefix)
        return await fn()


async def invalidate(prefix: str) -> int:
    """Delete all cache keys matching a prefix.

    Returns the number of keys deleted.
    """
    try:
        r = await get_redis()
        keys = []
        async for key in r.scan_iter(match=f"cache:{prefix}:*"):
            keys.append(key)
        if keys:
            return await r.delete(*keys)  # type: ignore[no-any-return]
        return 0
    except (aioredis.ConnectionError, aioredis.TimeoutError):
        logger.warning("Redis unavailable, cannot invalidate %s", prefix)
        return 0
