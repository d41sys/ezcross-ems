"""Shared SlowAPI rate limiter instance.

Import `limiter` and `rate_limit` from here to apply per-endpoint or global limits.
The `default_limits` applies to every route that does not have an explicit limit.
"""

from collections.abc import Callable
from typing import Any

from slowapi import Limiter
from slowapi.util import get_remote_address

limiter: Limiter = Limiter(
    key_func=get_remote_address,
    default_limits=["200/minute"],
)


def rate_limit(limit_string: str) -> Callable[[Any], Any]:
    """Decorator factory for per-endpoint rate limits."""
    return limiter.limit(limit_string)
