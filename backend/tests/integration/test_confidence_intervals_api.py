"""Integration tests for confidence interval API endpoints.

Phase 5: Multi-seed stochastic algorithm analysis via API.
"""

import pytest
from httpx import AsyncClient


class TestConfidenceIntervalEndpoints:
    """Test confidence interval computation and supported-algorithms listing."""

    @pytest.mark.asyncio
    async def test_get_supported_algorithms(
        self,
        auth_client: AsyncClient,
    ) -> None:
        """GET /confidence-intervals/supported-algorithms returns stochastic algorithms."""
        response = await auth_client.get(
            "/api/v1/confidence-intervals/supported-algorithms"
        )

        assert response.status_code == 200
        data = response.json()
        assert isinstance(data, list)
        assert "sac" in data
        assert "ppo" in data
        assert len(data) == 2

    @pytest.mark.asyncio
    async def test_post_confidence_intervals_pydantic_validation(
        self,
        auth_client: AsyncClient,
    ) -> None:
        """POST with missing required fields returns 422."""
        # Empty body
        response = await auth_client.post(
            "/api/v1/confidence-intervals",
            json={},
        )
        assert response.status_code == 422

        # Missing 'inputs' field
        response = await auth_client.post(
            "/api/v1/confidence-intervals",
            json={
                "algorithm_name": "sac",
                "n_runs": 3,
            },
        )
        assert response.status_code == 422

        # Missing 'algorithm_name' field
        response = await auth_client.post(
            "/api/v1/confidence-intervals",
            json={
                "inputs": {
                    "environment_id": 1,
                    "horizon_hours": 24,
                    "pv_forecast_p50": [0.0] * 24,
                    "demand_forecast": [10.0] * 24,
                    "assets": [],
                    "tariffs": {
                        "import_prices": [0.25] * 24,
                        "export_prices": [0.10] * 24,
                    },
                },
                "n_runs": 3,
            },
        )
        assert response.status_code == 422

    @pytest.mark.asyncio
    async def test_post_confidence_intervals_n_runs_bounds(
        self,
        auth_client: AsyncClient,
    ) -> None:
        """POST with n_runs outside [1, 10] returns 422."""
        valid_inputs = {
            "environment_id": 1,
            "horizon_hours": 24,
            "pv_forecast_p50": [0.0] * 24,
            "demand_forecast": [10.0] * 24,
            "assets": [],
            "tariffs": {
                "import_prices": [0.25] * 24,
                "export_prices": [0.10] * 24,
            },
        }

        # n_runs = 0 (below minimum)
        response = await auth_client.post(
            "/api/v1/confidence-intervals",
            json={
                "inputs": valid_inputs,
                "algorithm_name": "sac",
                "n_runs": 0,
            },
        )
        assert response.status_code == 422

        # n_runs = 11 (above maximum)
        response = await auth_client.post(
            "/api/v1/confidence-intervals",
            json={
                "inputs": valid_inputs,
                "algorithm_name": "sac",
                "n_runs": 11,
            },
        )
        assert response.status_code == 422

    @pytest.mark.asyncio
    async def test_post_confidence_intervals_non_stochastic_algorithm(
        self,
        auth_client: AsyncClient,
    ) -> None:
        """POST with non-stochastic algorithm returns 400."""
        valid_inputs = {
            "environment_id": 1,
            "horizon_hours": 24,
            "pv_forecast_p50": [0.0] * 24,
            "demand_forecast": [10.0] * 24,
            "assets": [],
            "tariffs": {
                "import_prices": [0.25] * 24,
                "export_prices": [0.10] * 24,
            },
        }

        response = await auth_client.post(
            "/api/v1/confidence-intervals",
            json={
                "inputs": valid_inputs,
                "algorithm_name": "milp",  # Not stochastic
                "n_runs": 3,
            },
        )

        # Should return 400 (ValueError from compute_confidence_intervals)
        assert response.status_code == 400
        assert "stochastic" in response.json()["detail"].lower()

    @pytest.mark.asyncio
    async def test_post_confidence_intervals_invalid_inputs(
        self,
        auth_client: AsyncClient,
    ) -> None:
        """POST with invalid ProblemInputs (wrong types) returns 422."""
        response = await auth_client.post(
            "/api/v1/confidence-intervals",
            json={
                "inputs": {
                    "environment_id": "not-an-int",  # Wrong type
                    "horizon_hours": 24,
                    "pv_forecast_p50": [0.0] * 24,
                    "demand_forecast": [10.0] * 24,
                    "assets": [],
                    "tariffs": {
                        "import_prices": [0.25] * 24,
                        "export_prices": [0.10] * 24,
                    },
                },
                "algorithm_name": "sac",
                "n_runs": 3,
            },
        )
        assert response.status_code == 422

    @pytest.mark.asyncio
    async def test_post_confidence_intervals_sac_happy_path(
        self,
        auth_client: AsyncClient,
    ) -> None:
        """POST /confidence-intervals with valid SAC request returns 200."""
        valid_inputs = {
            "environment_id": 1,
            "horizon_hours": 24,
            "pv_forecast_p50": [0.0] * 24,
            "demand_forecast": [10.0] * 24,
            "assets": [],
            "tariffs": {
                "import_prices": [0.25] * 24,
                "export_prices": [0.10] * 24,
            },
        }

        response = await auth_client.post(
            "/api/v1/confidence-intervals",
            json={
                "inputs": valid_inputs,
                "algorithm_name": "sac",
                "n_runs": 3,
            },
        )

        assert response.status_code == 200
        data = response.json()
        assert data["algorithm"] == "sac"
        assert data["status"] in ("computed", "optimal", "feasible")
        assert data["n_runs"] == 3
        assert "mean_cost_eur" in data
        assert "cost_std_eur" in data
        assert "cost_ci_lower_eur" in data
        assert "cost_ci_upper_eur" in data
        assert "hourly_bands" in data
        assert "kpis_with_confidence" in data
        assert "seeds" in data
        assert len(data["seeds"]) == 3
        assert "metadata" in data

        # Statistical invariants
        assert data["cost_ci_lower_eur"] <= data["mean_cost_eur"]
        assert data["mean_cost_eur"] <= data["cost_ci_upper_eur"]
        assert data["cost_std_eur"] >= 0.0
