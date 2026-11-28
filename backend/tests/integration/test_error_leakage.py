"""Security regression tests for error message leakage in 500 responses.

CPI-012: Verifies that 500 responses from catch-all exception handlers do not
forward internal exception details to API clients. Internal details should only
appear in server-side logs.

References:
- OWASP Error Handling Cheat Sheet:
  https://cheatsheetseries.owasp.org/cheatsheets/Error_Handling_Cheat_Sheet.html
- FastAPI Handling Errors:
  https://fastapi.tiangolo.com/tutorial/handling-errors/
"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from httpx import AsyncClient

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

# Unique internal detail that must NEVER appear in a 500 response body
_SECRET = "database connection refused at 10.0.0.5:5432"

_VALID_ALGORITHM_RANKING = {
    "algorithm_results": [
        {"algorithm": "MILP", "cost_eur": 10.0, "solve_time_s": 1.0},
        {"algorithm": "SAC", "cost_eur": 11.0, "solve_time_s": 0.5},
    ],
    "cost_weight": 0.25,
    "speed_weight": 0.25,
    "reliability_weight": 0.25,
    "explainability_weight": 0.25,
}

_VALID_BENCHMARK = {
    "algorithm_results": [
        {"name": "MILP", "status": "optimal", "cost_eur": 10.5, "solve_time_s": 2.0},
        {"name": "SAC", "status": "optimal", "cost_eur": 11.2, "solve_time_s": 0.05},
    ]
}

_VALID_PARETO = {
    "algorithm_results": [
        {
            "algorithm": "MILP",
            "objectives": {"cost_eur": 10.0, "solve_time_s": 1.0},
        },
        {
            "algorithm": "SAC",
            "objectives": {"cost_eur": 11.0, "solve_time_s": 0.5},
        },
    ]
}

_VALID_CONFIDENCE_INTERVALS = {
    "inputs": {
        "environment_id": 1,
        "horizon_hours": 24,
        "pv_forecast_p50": [0.0] * 24,
        "demand_forecast": [1.0] * 24,
        "assets": [],
        "tariffs": {
            "import_prices": [0.1] * 24,
            "export_prices": [0.05] * 24,
        },
    },
    "algorithm_name": "sac",
    "n_runs": 1,
    "seeds": [42],
}


# ---------------------------------------------------------------------------
# Algorithm ranking — 500 error leakage
# ---------------------------------------------------------------------------


class TestAlgorithmRankingErrorLeakage:
    """Verify algorithm ranking endpoints do not leak internal details."""

    @pytest.mark.asyncio
    async def test_500_hides_internal_error(self, auth_client: AsyncClient) -> None:
        """500 response detail must not contain internal exception text."""
        with patch(
            "app.api.v1.endpoints.algorithm_ranking.rank_algorithms",
            side_effect=RuntimeError(_SECRET),
        ):
            resp = await auth_client.post(
                "/api/v1/algorithm-ranking",
                json=_VALID_ALGORITHM_RANKING,
            )
        assert resp.status_code == 500
        assert _SECRET not in resp.text
        assert resp.json()["detail"] == "Algorithm ranking failed"

    @pytest.mark.asyncio
    async def test_valueerror_still_shows_detail(
        self, auth_client: AsyncClient
    ) -> None:
        """400 responses from ValueError should still show validation details."""
        resp = await auth_client.post(
            "/api/v1/algorithm-ranking",
            json={
                "algorithm_results": [
                    {"algorithm": "A", "cost_eur": 1.0, "solve_time_s": 1.0}
                ],
                "cost_weight": 0.0,
                "speed_weight": 0.0,
                "reliability_weight": 0.0,
                "explainability_weight": 0.0,
            },
        )
        assert resp.status_code == 400
        assert "Weights must sum to 1.0" in resp.json()["detail"]


# ---------------------------------------------------------------------------
# Benchmark report — 500 error leakage (3 handlers)
# ---------------------------------------------------------------------------


class TestBenchmarkReportErrorLeakage:
    """Verify benchmark report endpoints do not leak internal details."""

    @pytest.mark.asyncio
    async def test_report_500_hides_internal_error(
        self, auth_client: AsyncClient
    ) -> None:
        """500 response from report generation must not leak internals."""
        with patch(
            "app.api.v1.endpoints.benchmark_report.generate_benchmark_report",
            side_effect=RuntimeError(_SECRET),
        ):
            resp = await auth_client.post(
                "/api/v1/benchmark-report",
                json=_VALID_BENCHMARK,
            )
        assert resp.status_code == 500
        assert _SECRET not in resp.text
        assert resp.json()["detail"] == "Benchmark report generation failed"

    @pytest.mark.asyncio
    async def test_csv_500_hides_internal_error(self, auth_client: AsyncClient) -> None:
        """500 response from CSV generation must not leak internals."""
        with patch(
            "app.api.v1.endpoints.benchmark_report.generate_benchmark_report",
            side_effect=RuntimeError(_SECRET),
        ):
            resp = await auth_client.post(
                "/api/v1/benchmark-report/csv",
                json=_VALID_BENCHMARK,
            )
        assert resp.status_code == 500
        assert _SECRET not in resp.text
        assert resp.json()["detail"] == "CSV generation failed"

    @pytest.mark.asyncio
    async def test_chart_500_hides_internal_error(
        self, auth_client: AsyncClient
    ) -> None:
        """500 response from chart generation must not leak internals."""
        with patch(
            "app.api.v1.endpoints.benchmark_report.generate_benchmark_report",
            side_effect=RuntimeError(_SECRET),
        ):
            resp = await auth_client.post(
                "/api/v1/benchmark-report/chart",
                json=_VALID_BENCHMARK,
            )
        assert resp.status_code == 500
        assert _SECRET not in resp.text
        assert resp.json()["detail"] == "Chart generation failed"


# ---------------------------------------------------------------------------
# Pareto frontier — 500 error leakage
# ---------------------------------------------------------------------------


class TestParetoErrorLeakage:
    """Verify Pareto frontier endpoints do not leak internal details."""

    @pytest.mark.asyncio
    async def test_500_hides_internal_error(self, auth_client: AsyncClient) -> None:
        """500 response must not contain internal exception text."""
        with patch(
            "app.api.v1.endpoints.pareto.compute_pareto_frontier",
            side_effect=RuntimeError(_SECRET),
        ):
            resp = await auth_client.post(
                "/api/v1/pareto-frontier",
                json=_VALID_PARETO,
            )
        assert resp.status_code == 500
        assert _SECRET not in resp.text
        assert resp.json()["detail"] == "Pareto frontier computation failed"


# ---------------------------------------------------------------------------
# Confidence intervals — 500 error leakage
# ---------------------------------------------------------------------------


class TestConfidenceIntervalsErrorLeakage:
    """Verify confidence interval endpoints do not leak internal details."""

    @pytest.mark.asyncio
    async def test_500_hides_internal_error(self, auth_client: AsyncClient) -> None:
        """500 response must not contain internal exception text."""
        with patch(
            "app.api.v1.endpoints.confidence_intervals.compute_confidence_intervals",
            side_effect=RuntimeError(_SECRET),
        ):
            resp = await auth_client.post(
                "/api/v1/confidence-intervals",
                json=_VALID_CONFIDENCE_INTERVALS,
            )
        assert resp.status_code == 500
        assert _SECRET not in resp.text
        assert resp.json()["detail"] == "Confidence interval computation failed"
