"""Redis caching service for XAI explanations.

Implements high-performance caching for SHAP explanations and other
computationally expensive XAI operations.

Performance targets:
- Cache hit: <50ms
- Cache miss: <5s (background computation)
- TTL: 24 hours (configurable)
"""

from __future__ import annotations

import hashlib
import json
import logging
import unicodedata
from collections.abc import AsyncIterator
from typing import Any, NoReturn, Protocol, cast

import redis.asyncio as redis
from redis.exceptions import RedisError

from app.core.config import settings

logger = logging.getLogger(__name__)

_GLOB_METACHARS: frozenset[str] = frozenset("*?[]\\")
_MAX_KEY_SEGMENT_LENGTH: int = 256
_MAX_TTL_SECONDS: int = 2_147_483_647
_DELETE_BATCH_SIZE: int = 200


class AsyncRedisClient(Protocol):
    """Minimal typed interface for the async Redis operations used by CacheService."""

    async def get(self, name: str) -> str | bytes | None: ...

    async def setex(self, name: str, time: int, value: str) -> object: ...

    def scan_iter(self, match: str | None = None) -> AsyncIterator[str | bytes]: ...

    async def delete(self, *names: str | bytes) -> int: ...

    async def ping(self) -> object: ...


async def _delete_matching_keys(client: AsyncRedisClient, pattern: str) -> int:
    """Scan and delete Redis keys matching *pattern* in bounded chunks."""
    deleted = 0
    batch: list[str | bytes] = []
    async for key in client.scan_iter(match=pattern):
        batch.append(key)
        if len(batch) >= _DELETE_BATCH_SIZE:
            deleted += int(await client.delete(*batch))
            batch.clear()
    if batch:
        deleted += int(await client.delete(*batch))
    return deleted


def _has_forbidden_chars(value: str, *, allow_colon: bool) -> bool:
    """Return True if value contains control chars, whitespace, globs, or disallowed colons."""
    for ch in value:
        code = ord(ch)
        if code < 0x20 or code == 0x7F:
            return True
        if ch.isspace():
            return True
        if unicodedata.category(ch).startswith("C"):
            return True
        if ch in _GLOB_METACHARS:
            return True
        if not allow_colon and ch == ":":
            return True
    return False


def _validate_key_segment(value: str, *, field_name: str) -> str:
    """Validate a single Redis key segment against blank, control/CRLF, colon, and glob chars."""
    if not isinstance(value, str) or not value or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string")
    if len(value) > _MAX_KEY_SEGMENT_LENGTH:
        raise ValueError(
            f"{field_name} exceeds maximum length of {_MAX_KEY_SEGMENT_LENGTH}"
        )
    if _has_forbidden_chars(value, allow_colon=False):
        raise ValueError(
            f"{field_name} contains disallowed whitespace, control, delimiter, or glob characters"
        )
    return value


def _validate_key_prefix(prefix: str) -> str:
    """Validate a Redis key prefix for safe prefix invalidation."""
    if not isinstance(prefix, str) or not prefix or not prefix.strip():
        raise ValueError("prefix must be a non-empty string")
    if len(prefix) > _MAX_KEY_SEGMENT_LENGTH:
        raise ValueError(f"prefix exceeds maximum length of {_MAX_KEY_SEGMENT_LENGTH}")
    if _has_forbidden_chars(prefix, allow_colon=True):
        raise ValueError(
            "prefix contains disallowed whitespace, control, or glob characters"
        )
    if not prefix.strip(":"):
        raise ValueError("prefix must contain non-delimiter characters")
    return prefix


def _validate_positive_int(value: int, *, field_name: str) -> int:
    """Validate a positive non-bool integer identifier."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field_name} must be a positive integer")
    if value <= 0:
        raise ValueError(f"{field_name} must be a positive integer")
    return value


def _validate_ttl(ttl_seconds: int) -> int:
    """Validate a positive finite non-bool integer TTL within Redis bounds."""
    validated = _validate_positive_int(ttl_seconds, field_name="ttl_seconds")
    if validated > _MAX_TTL_SECONDS:
        raise ValueError(
            f"ttl_seconds exceeds maximum allowed value of {_MAX_TTL_SECONDS}"
        )
    return validated


def _reject_json_constant(constant: str) -> NoReturn:
    """Reject non-standard JSON constants (NaN, Infinity, -Infinity) on decode."""
    raise ValueError(f"Non-finite JSON constant is not allowed: {constant}")


def _serialize_payload(payload: dict[str, Any], *, field_name: str) -> str:
    """Serialize a cache dict payload strictly rejecting NaN and +/-Infinity."""
    if not isinstance(payload, dict):
        raise ValueError(f"{field_name} must be a dictionary")
    return json.dumps(payload, allow_nan=False)


def _deserialize_payload(raw: str | bytes, *, key: str) -> dict[str, Any] | None:
    """Deserialize a cached JSON dict payload, rejecting non-finite constants."""
    try:
        text = raw.decode("utf-8") if isinstance(raw, bytes) else raw
        parsed: Any = json.loads(text, parse_constant=_reject_json_constant)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        logger.warning(
            "Invalid cached JSON payload for key %s (%s)",
            key,
            type(exc).__name__,
        )
        return None

    if not isinstance(parsed, dict):
        logger.warning("Unexpected non-dict cached payload for key %s", key)
        return None

    return parsed


class CacheService:
    """Async Redis cache service for XAI explanations."""

    def __init__(self) -> None:
        """Initialize Redis connection pool."""
        self.redis: AsyncRedisClient | None = None
        self._pool: redis.ConnectionPool | None = None

    async def connect(self) -> None:
        """Connect to Redis (call during app startup)."""
        if self.redis is None:
            self._pool = redis.ConnectionPool.from_url(
                settings.REDIS_URL,
                decode_responses=True,
                max_connections=10,
            )
            self.redis = cast(
                AsyncRedisClient,
                redis.Redis(connection_pool=self._pool),
            )

    async def disconnect(self) -> None:
        """Close Redis connection (call during app shutdown)."""
        pool = self._pool
        self.redis = None
        self._pool = None
        if pool is not None:
            try:
                await pool.disconnect()
            except (RedisError, OSError) as exc:
                logger.warning(
                    "Failed to disconnect Redis pool cleanly (%s)",
                    type(exc).__name__,
                )

    async def _ensure_client(self) -> AsyncRedisClient:
        """Return an initialized async Redis client, connecting lazily if needed."""
        if self.redis is None:
            await self.connect()
        if self.redis is None:
            raise RuntimeError("Redis client failed to initialize")
        return self.redis

    async def _get_json(self, key: str) -> dict[str, Any] | None:
        """Fetch and deserialize a cached JSON dict, returning None on Redis/decode errors."""
        try:
            client = await self._ensure_client()
            cached = await client.get(key)
        except (RedisError, OSError) as exc:
            logger.warning(
                "Redis read failed for key %s (%s)",
                key,
                type(exc).__name__,
            )
            return None

        if not cached:
            return None

        return _deserialize_payload(cached, key=key)

    async def _set_json(
        self,
        key: str,
        payload: dict[str, Any],
        ttl_seconds: int,
        *,
        field_name: str,
    ) -> None:
        """Validate TTL & payload, serialize strictly, and write to Redis."""
        validated_ttl = _validate_ttl(ttl_seconds)
        serialized = _serialize_payload(payload, field_name=field_name)

        try:
            client = await self._ensure_client()
            await client.setex(key, validated_ttl, serialized)
        except (RedisError, OSError) as exc:
            logger.warning(
                "Redis write failed for key %s (%s)",
                key,
                type(exc).__name__,
            )

    @staticmethod
    def compute_state_hash(state_dict: dict[str, Any]) -> str:
        """
        Compute deterministic SHA-256 hash of simulation state.

        Args:
            state_dict: Dictionary of state variables (sorted keys)

        Returns:
            64-character hex string
        """
        if not isinstance(state_dict, dict):
            raise ValueError("state_dict must be a dictionary")
        # Sort keys to ensure deterministic hash; disallow NaN/Inf
        serialized = json.dumps(state_dict, sort_keys=True, allow_nan=False)
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()

    async def get_shap_explanation(self, state_hash: str) -> dict[str, Any] | None:
        """
        Retrieve cached SHAP explanation by state hash.

        Args:
            state_hash: SHA-256 hash of simulation state

        Returns:
            Cached explanation dict or None if not found
        """
        validated_hash = _validate_key_segment(state_hash, field_name="state_hash")
        key = f"shap:{validated_hash}"
        return await self._get_json(key)

    async def set_shap_explanation(
        self,
        state_hash: str,
        explanation: dict[str, Any],
        ttl_seconds: int = 86400,  # 24 hours
    ) -> None:
        """
        Store SHAP explanation in cache.

        Args:
            state_hash: SHA-256 hash of simulation state
            explanation: SHAP explanation dict
            ttl_seconds: Time-to-live (default 24h)
        """
        validated_hash = _validate_key_segment(state_hash, field_name="state_hash")
        key = f"shap:{validated_hash}"
        await self._set_json(
            key,
            explanation,
            ttl_seconds,
            field_name="explanation",
        )

    async def get_counterfactual(
        self, simulation_id: int, param_hash: str
    ) -> dict[str, Any] | None:
        """
        Retrieve cached counterfactual result.

        Args:
            simulation_id: Original simulation ID
            param_hash: Hash of parameter changes

        Returns:
            Cached counterfactual dict or None if not found
        """
        validated_sim_id = _validate_positive_int(
            simulation_id, field_name="simulation_id"
        )
        validated_param_hash = _validate_key_segment(
            param_hash, field_name="param_hash"
        )
        key = f"counterfactual:{validated_sim_id}:{validated_param_hash}"
        return await self._get_json(key)

    async def set_counterfactual(
        self,
        simulation_id: int,
        param_hash: str,
        result: dict[str, Any],
        ttl_seconds: int = 3600,  # 1 hour
    ) -> None:
        """
        Store counterfactual result in cache.

        Args:
            simulation_id: Original simulation ID
            param_hash: Hash of parameter changes
            result: Counterfactual result dict
            ttl_seconds: Time-to-live (default 1h)
        """
        validated_sim_id = _validate_positive_int(
            simulation_id, field_name="simulation_id"
        )
        validated_param_hash = _validate_key_segment(
            param_hash, field_name="param_hash"
        )
        key = f"counterfactual:{validated_sim_id}:{validated_param_hash}"
        await self._set_json(
            key,
            result,
            ttl_seconds,
            field_name="result",
        )

    async def invalidate_simulation_cache(self, simulation_id: int) -> None:
        """
        Invalidate all cached data for a simulation.

        Args:
            simulation_id: Simulation ID to invalidate
        """
        validated_sim_id = _validate_positive_int(
            simulation_id, field_name="simulation_id"
        )
        pattern = f"*:{validated_sim_id}:*"
        try:
            client = await self._ensure_client()
            await _delete_matching_keys(client, pattern)
        except (RedisError, OSError) as exc:
            logger.warning(
                "Redis invalidation failed for simulation_id=%d (%s)",
                validated_sim_id,
                type(exc).__name__,
            )

    async def invalidate_prefix(self, prefix: str) -> int:
        """
        Invalidate all cached keys starting with a validated prefix.

        Rejects blank prefixes, control/whitespace characters, and Redis glob
        metacharacters (`*`, `?`, `[`, `]`, `\\`).

        Args:
            prefix: Safe key prefix (e.g., "shap:" or "counterfactual:42:")

        Returns:
            Number of deleted keys (0 on Redis/OS failure)
        """
        validated_prefix = _validate_key_prefix(prefix)
        pattern = f"{validated_prefix}*"
        try:
            client = await self._ensure_client()
            return await _delete_matching_keys(client, pattern)
        except (RedisError, OSError) as exc:
            logger.warning(
                "Redis prefix invalidation failed for prefix=%s (%s)",
                validated_prefix,
                type(exc).__name__,
            )
            return 0

    async def get_algorithm_recommendation(
        self, strategy_id: int, priority_hash: str
    ) -> dict[str, Any] | None:
        """
        Retrieve cached algorithm recommendation.

        Args:
            strategy_id: Strategy ID
            priority_hash: Hash of user priority weights

        Returns:
            Cached recommendation dict or None if not found
        """
        validated_strategy_id = _validate_positive_int(
            strategy_id, field_name="strategy_id"
        )
        validated_priority_hash = _validate_key_segment(
            priority_hash, field_name="priority_hash"
        )
        key = f"recommendation:{validated_strategy_id}:{validated_priority_hash}"
        return await self._get_json(key)

    async def set_algorithm_recommendation(
        self,
        strategy_id: int,
        priority_hash: str,
        recommendation: dict[str, Any],
        ttl_seconds: int = 3600,  # 1 hour
    ) -> None:
        """
        Store algorithm recommendation in cache.

        Args:
            strategy_id: Strategy ID
            priority_hash: Hash of user priority weights
            recommendation: Recommendation dict
            ttl_seconds: Time-to-live (default 1h)
        """
        validated_strategy_id = _validate_positive_int(
            strategy_id, field_name="strategy_id"
        )
        validated_priority_hash = _validate_key_segment(
            priority_hash, field_name="priority_hash"
        )
        key = f"recommendation:{validated_strategy_id}:{validated_priority_hash}"
        await self._set_json(
            key,
            recommendation,
            ttl_seconds,
            field_name="recommendation",
        )

    async def health_check(self) -> bool:
        """
        Check Redis connection health.

        Returns:
            True if Redis is reachable, False otherwise
        """
        try:
            client = await self._ensure_client()
            return bool(await client.ping())
        except (RedisError, OSError) as exc:
            logger.warning("Redis health check failed (%s)", type(exc).__name__)
            return False


# Singleton instance
cache_service = CacheService()
