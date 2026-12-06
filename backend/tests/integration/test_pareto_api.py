"""Integration tests for Pareto frontier API endpoint.

Phase 6: Test multi-objective Pareto frontier computation via API.
"""

import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_pareto_frontier_basic(
    client: AsyncClient,
    auth_headers: dict[str, str],
):
    """Test POST /pareto-frontier with basic two-objective comparison."""
    response = await client.post(
        "/api/v1/pareto-frontier",
        headers=auth_headers,
        json={
            "algorithm_results": [
                {
                    "algorithm": "SAC",
                    "objectives": {"cost_eur": 45.5, "solve_time_s": 0.1},
                },
                {
                    "algorithm": "MILP",
                    "objectives": {"cost_eur": 42.0, "solve_time_s": 5.2},
                },
                {
                    "algorithm": "PPO",
                    "objectives": {"cost_eur": 48.2, "solve_time_s": 0.08},
                },
                {
                    "algorithm": "RuleBased",
                    "objectives": {"cost_eur": 50.0, "solve_time_s": 0.001},
                },
            ],
        },
    )

    assert response.status_code == 200
    data = response.json()

    assert data["num_non_dominated"] >= 1
    assert data["num_total"] == 4
    assert 0 < data["pareto_ratio"] <= 1.0
    assert data["objectives"] == ["cost_eur", "solve_time_s"]

    # All entries should have required keys
    for entry in data["non_dominated"] + data["dominated"]:
        assert "algorithm" in entry
        assert "objectives" in entry
        assert "cost_eur" in entry["objectives"]
        assert "solve_time_s" in entry["objectives"]

    # Recommendations should be present
    assert "recommendations" in data
    assert len(data["recommendations"]) > 0


@pytest.mark.asyncio
async def test_pareto_frontier_single_objective(
    client: AsyncClient,
    auth_headers: dict[str, str],
):
    """Test POST /pareto-frontier with single objective."""
    response = await client.post(
        "/api/v1/pareto-frontier",
        headers=auth_headers,
        json={
            "algorithm_results": [
                {
                    "algorithm": "SAC",
                    "objectives": {"cost_eur": 45.5},
                },
                {
                    "algorithm": "MILP",
                    "objectives": {"cost_eur": 42.0},
                },
            ],
            "objectives": ["cost_eur"],
        },
    )

    assert response.status_code == 200
    data = response.json()

    assert data["num_total"] == 2
    assert data["objectives"] == ["cost_eur"]


@pytest.mark.asyncio
async def test_pareto_frontier_cost_and_reliability(
    client: AsyncClient,
    auth_headers: dict[str, str],
):
    """Test POST /pareto-frontier with cost and reliability as maximization."""
    response = await client.post(
        "/api/v1/pareto-frontier",
        headers=auth_headers,
        json={
            "algorithm_results": [
                {
                    "algorithm": "MILP",
                    "objectives": {"cost_eur": 42.0, "reliability": 0.99},
                },
                {
                    "algorithm": "SAC",
                    "objectives": {"cost_eur": 45.5, "reliability": 0.92},
                },
            ],
            "objectives": ["cost_eur", "reliability"],
            "is_maximization": {"cost_eur": False, "reliability": True},
        },
    )

    assert response.status_code == 200
    data = response.json()

    assert data["num_non_dominated"] >= 1
    assert data["num_total"] == 2
    assert data["is_maximization"]["reliability"] is True
    assert data["is_maximization"]["cost_eur"] is False


@pytest.mark.asyncio
async def test_pareto_frontier_three_objectives(
    client: AsyncClient,
    auth_headers: dict[str, str],
):
    """Test POST /pareto-frontier with three objectives."""
    response = await client.post(
        "/api/v1/pareto-frontier",
        headers=auth_headers,
        json={
            "algorithm_results": [
                {
                    "algorithm": "SAC",
                    "objectives": {
                        "cost_eur": 45.5,
                        "solve_time_s": 0.1,
                        "emissions_kg": 150.0,
                    },
                },
                {
                    "algorithm": "MILP",
                    "objectives": {
                        "cost_eur": 42.0,
                        "solve_time_s": 5.2,
                        "emissions_kg": 145.0,
                    },
                },
                {
                    "algorithm": "RuleBased",
                    "objectives": {
                        "cost_eur": 50.0,
                        "solve_time_s": 0.001,
                        "emissions_kg": 200.0,
                    },
                },
            ],
            "objectives": ["cost_eur", "solve_time_s", "emissions_kg"],
        },
    )

    assert response.status_code == 200
    data = response.json()

    assert data["num_total"] == 3
    assert "emissions_kg" in data["objectives"]


@pytest.mark.asyncio
async def test_pareto_frontier_fewer_than_two_algorithms(
    client: AsyncClient,
    auth_headers: dict[str, str],
):
    """Test POST /pareto-frontier rejects fewer than 2 algorithms."""
    response = await client.post(
        "/api/v1/pareto-frontier",
        headers=auth_headers,
        json={
            "algorithm_results": [
                {
                    "algorithm": "SAC",
                    "objectives": {"cost_eur": 45.5},
                },
            ],
        },
    )

    assert response.status_code == 422  # Pydantic validation error


@pytest.mark.asyncio
async def test_pareto_frontier_requires_auth(
    client: AsyncClient,
):
    """Test POST /pareto-frontier rejects unauthenticated requests."""
    response = await client.post(
        "/api/v1/pareto-frontier",
        json={
            "algorithm_results": [
                {
                    "algorithm": "SAC",
                    "objectives": {"cost_eur": 45.5, "solve_time_s": 0.1},
                },
                {
                    "algorithm": "RuleBased",
                    "objectives": {"cost_eur": 50.0, "solve_time_s": 0.001},
                },
            ],
        },
    )

    assert response.status_code in (401, 403)
