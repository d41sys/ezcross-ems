"""Redis caching service for XAI explanations.

Implements high-performance caching for SHAP explanations and other
computationally expensive XAI operations.

Performance targets:
- Cache hit: <50ms
- Cache miss: <5s (background computation)
- TTL: 24 hours (configurable)
"""

import hashlib
import json
from typing import Any

import redis.asyncio as redis

from app.core.config import settings


class CacheService:
    """Async Redis cache service for XAI explanations."""

    def __init__(self) -> None:
        """Initialize Redis connection pool."""
        self.redis: redis.Redis | None = None
        self._pool: redis.ConnectionPool | None = None

    async def connect(self) -> None:
        """Connect to Redis (call during app startup)."""
        if self.redis is None:
            self._pool = redis.ConnectionPool.from_url(
                settings.REDIS_URL,
                decode_responses=True,
                max_connections=10,
            )
            self.redis = redis.Redis(connection_pool=self._pool)

    async def disconnect(self) -> None:
        """Close Redis connection (call during app shutdown)."""
        if self._pool:
            await self._pool.disconnect()
            self.redis = None
            self._pool = None

    @staticmethod
    def compute_state_hash(state_dict: dict[str, Any]) -> str:
        """
        Compute deterministic SHA-256 hash of simulation state.

        Args:
            state_dict: Dictionary of state variables (sorted keys)

        Returns:
            64-character hex string
        """
        # Sort keys to ensure deterministic hash
        serialized = json.dumps(state_dict, sort_keys=True)
        return hashlib.sha256(serialized.encode()).hexdigest()

    async def get_shap_explanation(self, state_hash: str) -> dict[str, Any] | None:
        """
        Retrieve cached SHAP explanation by state hash.

        Args:
            state_hash: SHA-256 hash of simulation state

        Returns:
            Cached explanation dict or None if not found
        """
        if not self.redis:
            await self.connect()

        key = f"shap:{state_hash}"
        cached = await self.redis.get(key)  # type: ignore

        if cached:
            result: dict[str, Any] = json.loads(cached)
            return result
        return None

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
        if not self.redis:
            await self.connect()

        key = f"shap:{state_hash}"
        await self.redis.setex(  # type: ignore
            key, ttl_seconds, json.dumps(explanation)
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
        if not self.redis:
            await self.connect()

        key = f"counterfactual:{simulation_id}:{param_hash}"
        cached = await self.redis.get(key)  # type: ignore

        if cached:
            result_cf: dict[str, Any] = json.loads(cached)
            return result_cf
        return None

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
        if not self.redis:
            await self.connect()

        key = f"counterfactual:{simulation_id}:{param_hash}"
        await self.redis.setex(  # type: ignore
            key, ttl_seconds, json.dumps(result)
        )

    async def invalidate_simulation_cache(self, simulation_id: int) -> None:
        """
        Invalidate all cached data for a simulation.

        Args:
            simulation_id: Simulation ID to invalidate
        """
        if not self.redis:
            await self.connect()

        # Pattern match and delete all keys for this simulation
        pattern = f"*:{simulation_id}:*"
        async for key in self.redis.scan_iter(match=pattern):  # type: ignore
            await self.redis.delete(key)  # type: ignore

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
        if not self.redis:
            await self.connect()

        key = f"recommendation:{strategy_id}:{priority_hash}"
        cached = await self.redis.get(key)  # type: ignore

        if cached:
            result_rec: dict[str, Any] = json.loads(cached)
            return result_rec
        return None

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
        if not self.redis:
            await self.connect()

        key = f"recommendation:{strategy_id}:{priority_hash}"
        await self.redis.setex(  # type: ignore
            key, ttl_seconds, json.dumps(recommendation)
        )

    async def health_check(self) -> bool:
        """
        Check Redis connection health.

        Returns:
            True if Redis is reachable, False otherwise
        """
        if not self.redis:
            try:
                await self.connect()
            except Exception:
                return False

        try:
            await self.redis.ping()  # type: ignore
            return True
        except Exception:
            return False


# Singleton instance
cache_service = CacheService()
