"""Integration tests for algorithm ranking API endpoint.

Phase 6: Test multi-criteria algorithm ranking API.
"""

import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_rank_algorithms_balanced_criteria(
    client: AsyncClient,
    auth_headers: dict[str, str],
):
    """Test POST /algorithm-ranking with balanced weights."""
    response = await client.post(
        "/api/v1/algorithm-ranking",
        headers=auth_headers,
        json={
            "algorithm_results": [
                {
                    "algorithm": "SAC",
                    "cost_eur": 45.5,
                    "solve_time_s": 0.1,
                    "violations": 2,
                },
                {
                    "algorithm": "MILP",
                    "cost_eur": 42.0,
                    "solve_time_s": 5.2,
                    "violations": 0,
                },
                {
                    "algorithm": "PPO",
                    "cost_eur": 48.2,
                    "solve_time_s": 0.08,
                    "violations": 3,
                },
            ],
            "cost_weight": 0.25,
            "speed_weight": 0.25,
            "reliability_weight": 0.25,
            "explainability_weight": 0.25,
        },
    )

    assert response.status_code == 200
    data = response.json()

    assert data["algorithms_ranked"] == 3
    assert data["best_algorithm"] in ["SAC", "MILP", "PPO"]
    assert len(data["scores"]) == 3
    assert len(data["scoring_explanation"]) == 4

    # Check all scores are present and valid
    for score in data["scores"]:
        assert "algorithm" in score
        assert "rank" in score
        assert "total_score" in score
        assert 0 <= score["total_score"] <= 1


@pytest.mark.asyncio
async def test_rank_algorithms_cost_optimized(
    client: AsyncClient,
    auth_headers: dict[str, str],
):
    """Test POST /algorithm-ranking with cost-optimized weights."""
    response = await client.post(
        "/api/v1/algorithm-ranking",
        headers=auth_headers,
        json={
            "algorithm_results": [
                {
                    "algorithm": "SAC",
                    "cost_eur": 45.5,
                    "solve_time_s": 0.1,
                    "violations": 2,
                },
                {
                    "algorithm": "MILP",
                    "cost_eur": 42.0,
                    "solve_time_s": 5.2,
                    "violations": 0,
                },
            ],
            "cost_weight": 0.6,
            "speed_weight": 0.1,
            "reliability_weight": 0.2,
            "explainability_weight": 0.1,
        },
    )

    assert response.status_code == 200
    data = response.json()

    # MILP should win due to best cost
    assert data["best_algorithm"] == "MILP"
    milp_score = next(s for s in data["scores"] if s["algorithm"] == "MILP")
    assert milp_score["rank"] == 1


@pytest.mark.asyncio
async def test_rank_algorithms_speed_optimized(
    client: AsyncClient,
    auth_headers: dict[str, str],
):
    """Test POST /algorithm-ranking with speed-optimized weights."""
    response = await client.post(
        "/api/v1/algorithm-ranking",
        headers=auth_headers,
        json={
            "algorithm_results": [
                {
                    "algorithm": "SAC",
                    "cost_eur": 45.5,
                    "solve_time_s": 0.1,
                    "violations": 2,
                },
                {
                    "algorithm": "RuleBased",
                    "cost_eur": 50.0,
                    "solve_time_s": 0.001,
                    "violations": 5,
                },
            ],
            "cost_weight": 0.2,
            "speed_weight": 0.5,
            "reliability_weight": 0.2,
            "explainability_weight": 0.1,
        },
    )

    assert response.status_code == 200
    data = response.json()

    # RuleBased should win due to fastest runtime
    assert data["best_algorithm"] == "RuleBased"


@pytest.mark.asyncio
async def test_rank_algorithms_invalid_weights(
    client: AsyncClient,
    auth_headers: dict[str, str],
):
    """Test POST /algorithm-ranking rejects weights that don't sum to 1.0."""
    response = await client.post(
        "/api/v1/algorithm-ranking",
        headers=auth_headers,
        json={
            "algorithm_results": [
                {
                    "algorithm": "SAC",
                    "cost_eur": 45.5,
                    "solve_time_s": 0.1,
                    "violations": 2,
                },
            ],
            "cost_weight": 0.5,
            "speed_weight": 0.5,
            "reliability_weight": 0.5,  # Total = 1.5, invalid
            "explainability_weight": 0.0,
        },
    )

    assert response.status_code == 400
    assert "Weights must sum to 1.0" in response.json()["detail"]


@pytest.mark.asyncio
async def test_rank_algorithms_works_without_auth(
    client: AsyncClient,
):
    """Test POST /algorithm-ranking works without authentication (public endpoint)."""
    response = await client.post(
        "/api/v1/algorithm-ranking",
        json={
            "algorithm_results": [
                {
                    "algorithm": "SAC",
                    "cost_eur": 45.5,
                    "solve_time_s": 0.1,
                    "violations": 2,
                },
            ],
        },
    )

    assert response.status_code == 200
    data = response.json()
    assert data["algorithms_ranked"] == 1
    assert data["best_algorithm"] == "SAC"


@pytest.mark.asyncio
async def test_get_ranking_presets(
    client: AsyncClient,
    auth_headers: dict[str, str],
):
    """Test GET /algorithm-ranking/presets returns all presets."""
    response = await client.get(
        "/api/v1/algorithm-ranking/presets",
        headers=auth_headers,
    )

    assert response.status_code == 200
    presets = response.json()

    assert "balanced" in presets
    assert "cost_optimized" in presets
    assert "speed_optimized" in presets
    assert "production_reliable" in presets
    assert "auditable" in presets

    # Verify balanced preset has equal weights
    balanced = presets["balanced"]
    assert balanced["cost_weight"] == 0.25
    assert balanced["speed_weight"] == 0.25
    assert balanced["reliability_weight"] == 0.25
    assert balanced["explainability_weight"] == 0.25


@pytest.mark.asyncio
async def test_rank_algorithms_custom_explainability(
    client: AsyncClient,
    auth_headers: dict[str, str],
):
    """Test POST /algorithm-ranking with custom explainability scores."""
    response = await client.post(
        "/api/v1/algorithm-ranking",
        headers=auth_headers,
        json={
            "algorithm_results": [
                {
                    "algorithm": "CustomAlgo",
                    "cost_eur": 45.0,
                    "solve_time_s": 1.0,
                    "violations": 0,
                },
            ],
            "cost_weight": 0.25,
            "speed_weight": 0.25,
            "reliability_weight": 0.25,
            "explainability_weight": 0.25,
            "custom_explainability": {
                "customalgo": 0.95,  # High explainability
            },
        },
    )

    assert response.status_code == 200
    data = response.json()

    assert data["algorithms_ranked"] == 1
    score = data["scores"][0]
    assert score["explainability_score"] == 0.95


@pytest.mark.asyncio
async def test_rank_algorithms_single_algorithm(
    client: AsyncClient,
):
    """Test POST /algorithm-ranking with single algorithm."""
    response = await client.post(
        "/api/v1/algorithm-ranking",
        json={
            "algorithm_results": [
                {
                    "algorithm": "SAC",
                    "cost_eur": 45.5,
                    "solve_time_s": 0.1,
                    "violations": 2,
                },
            ],
            "cost_weight": 0.25,
            "speed_weight": 0.25,
            "reliability_weight": 0.25,
            "explainability_weight": 0.25,
        },
    )

    assert response.status_code == 200
    data = response.json()

    assert data["algorithms_ranked"] == 1
    assert data["best_algorithm"] == "SAC"
    assert data["scores"][0]["rank"] == 1
    # SAC explainability = 0.6 → total = 0.25*1 + 0.25*1 + 0.25*1 + 0.25*0.6 = 0.9
    assert data["scores"][0]["total_score"] == 0.9
