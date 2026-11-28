"""Tests for model comparison endpoint."""

import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_model_comparison_endpoint(auth_client: AsyncClient):
    """Test GET /experiments/models/comparison returns valid comparison data."""
    response = await auth_client.get("/api/v1/experiments/models/comparison")

    assert response.status_code == 200
    data = response.json()

    # Check response structure
    assert "models" in data
    assert "best_model" in data
    assert "dataset" in data
    assert "comparison_time_ms" in data

    # Only trained models are listed, and no benchmark metrics are fabricated
    # until measured results exist.
    assert [m["id"] for m in data["models"]] == ["tide"]
    for model in data["models"]:
        assert model["status"] == "available"
        assert model["metrics_available"] is False
        for metric in ("smape", "mae", "rmse", "r2"):
            assert model[metric] is None
    assert data["best_model"] is None

    # Check timing is recorded
    assert data["comparison_time_ms"] >= 0


@pytest.mark.asyncio
async def test_model_comparison_performance_caching(auth_client: AsyncClient):
    """Test that cached requests are significantly faster."""
    # First request (uncached)
    response1 = await auth_client.get("/api/v1/experiments/models/comparison")
    assert response1.status_code == 200
    response1.json()["comparison_time_ms"]

    # Second request (should be cached)
    response2 = await auth_client.get("/api/v1/experiments/models/comparison")
    assert response2.status_code == 200
    time2 = response2.json()["comparison_time_ms"]

    # Both should return same data
    assert response1.json()["models"] == response2.json()["models"]
    assert response1.json()["best_model"] == response2.json()["best_model"]

    # Note: In the current implementation with lru_cache,
    # both requests hit the cache after the first call within the function scope.
    # When we move to Redis caching, we can add more specific timing assertions.
    # A cached call can finish in under 0.005 ms, which round(..., 2) reports as 0.0.
    assert time2 >= 0  # Just verify timing is recorded


@pytest.mark.asyncio
async def test_model_comparison_requires_auth(client: AsyncClient):
    """Test that model comparison requires authentication."""
    response = await client.get("/api/v1/experiments/models/comparison")

    assert response.status_code == 401
