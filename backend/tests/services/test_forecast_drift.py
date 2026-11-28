"""Unit tests for forecast_drift.py — pure functions (no DB, no I/O).

All functions in forecast_drift.py are pure: dict/list in, dict/list out.
These tests require no database, no mocking, and no async infrastructure.
"""

from __future__ import annotations

import pytest

from app.services.monitoring.forecast_drift import (
    _mae,
    accuracy_trend,
    compute_drift_report,
    drift_verdict,
    population_stability_index,
)

# ---------------------------------------------------------------------------
# _mae
# ---------------------------------------------------------------------------


class TestMae:
    def test_empty_lists(self) -> None:
        assert _mae([], []) == 0.0

    def test_single_value(self) -> None:
        assert _mae([10.0], [7.0]) == 3.0

    def test_multiple_values(self) -> None:
        assert _mae([1.0, 2.0, 3.0], [1.5, 2.5, 3.5]) == 0.5

    def test_negative_values(self) -> None:
        assert _mae([-5.0, -3.0], [-2.0, -1.0]) == 2.5

    def test_zero_values(self) -> None:
        assert _mae([0.0, 0.0], [0.0, 0.0]) == 0.0

    def test_different_length_lists(self) -> None:
        """strict=False truncates to len(shorter), but divisor is len(actual).

        For actual=[1,2,3,4] forecasted=[10], zip yields (1,10) only, divisor=4.
        MAE = |1-10| / 4 = 2.25
        """
        result = _mae([1.0, 2.0, 3.0, 4.0], [10.0])
        assert result == 2.25

    def test_result_rounded_to_four_decimals(self) -> None:
        result = _mae([1.0, 2.0], [1.0 + 1 / 3, 2.0])
        assert result == round(1 / 3 / 2, 4)


# ---------------------------------------------------------------------------
# accuracy_trend
# ---------------------------------------------------------------------------


class TestAccuracyTrend:
    def test_empty_list(self) -> None:
        assert accuracy_trend([]) == []

    def test_experiment_with_both_metrics(self) -> None:
        exp = {
            "id": "exp-1",
            "created_at": "2026-01-01T00:00:00Z",
            "results": {"metrics": {"mae": 1.5, "rmse": 2.0}},
        }
        trend = accuracy_trend([exp])
        assert len(trend) == 1
        assert trend[0]["experimentId"] == "exp-1"
        assert trend[0]["mae"] == 1.5
        assert trend[0]["rmse"] == 2.0

    def test_experiment_with_only_mae(self) -> None:
        exp = {
            "id": "exp-2",
            "created_at": "2026-01-02T00:00:00Z",
            "results": {"metrics": {"mae": 0.8}},
        }
        trend = accuracy_trend([exp])
        assert trend[0]["mae"] == 0.8
        assert trend[0]["rmse"] is None

    def test_experiment_with_only_rmse(self) -> None:
        exp = {
            "id": "exp-3",
            "created_at": "2026-01-03T00:00:00Z",
            "results": {"metrics": {"rmse": 1.2}},
        }
        trend = accuracy_trend([exp])
        assert trend[0]["mae"] is None
        assert trend[0]["rmse"] == 1.2

    def test_experiment_with_neither_metric_is_skipped(self) -> None:
        exps = [
            {
                "id": "skip-me",
                "created_at": "2026-01-01T00:00:00Z",
                "results": {"metrics": {"other": 99}},
            },
            {
                "id": "keep-me",
                "created_at": "2026-01-02T00:00:00Z",
                "results": {"metrics": {"mae": 1.0}},
            },
        ]
        trend = accuracy_trend(exps)
        assert len(trend) == 1
        assert trend[0]["experimentId"] == "keep-me"

    def test_results_none_vs_absent(self) -> None:
        """Both 'results': None and missing 'results' should produce skipped."""
        exps = [
            {"id": "a", "created_at": "2026-01-01", "results": None},
            {"id": "b", "created_at": "2026-01-02"},
        ]
        assert accuracy_trend(exps) == []

    def test_metrics_none(self) -> None:
        exp = {
            "id": "c",
            "created_at": "2026-01-01",
            "results": {"metrics": None},
        }
        assert accuracy_trend([exp]) == []

    def test_sorted_by_created_at(self) -> None:
        exps = [
            {
                "id": "later",
                "created_at": "2026-02-01T00:00:00Z",
                "results": {"metrics": {"mae": 1.0}},
            },
            {
                "id": "earlier",
                "created_at": "2026-01-01T00:00:00Z",
                "results": {"metrics": {"mae": 0.5}},
            },
        ]
        trend = accuracy_trend(exps)
        assert [t["experimentId"] for t in trend] == ["earlier", "later"]


# ---------------------------------------------------------------------------
# population_stability_index
# ---------------------------------------------------------------------------


class TestPopulationStabilityIndex:
    def test_identical_distributions(self) -> None:
        data = [1.0, 2.0, 3.0, 4.0, 5.0]
        psi = population_stability_index(data, data)
        assert psi == 0.0

    def test_empty_inputs(self) -> None:
        assert population_stability_index([], []) == 0.0
        assert population_stability_index([1.0, 2.0], []) == 0.0
        assert population_stability_index([], [1.0, 2.0]) == 0.0

    def test_degenerate_range(self) -> None:
        data = [5.0, 5.0, 5.0]
        psi = population_stability_index(data, data)
        assert psi == 0.0

    def test_stable_distributions(self) -> None:
        """Near-identical distributions with large sample → PSI < 0.1."""
        import random

        rng = random.Random(42)
        ref = [rng.gauss(50.0, 0.01) for _ in range(1000)]
        cur = [rng.gauss(50.0, 0.01) for _ in range(1000)]
        psi = population_stability_index(ref, cur)
        assert psi < 0.1, f"Expected PSI < 0.1 for stable distributions, got {psi}"

    def test_drifting_distributions(self) -> None:
        """Two clearly different distributions should yield PSI > 0.25."""
        ref = [1.0] * 100
        cur = [10.0] * 100
        psi = population_stability_index(ref, cur)
        assert psi > 0.25, f"Expected PSI > 0.25 for drifting distributions, got {psi}"

    def test_negative_values(self) -> None:
        ref = [-10.0, -5.0, -1.0]
        cur = [-9.0, -4.5, -0.5]
        psi = population_stability_index(ref, cur)
        assert isinstance(psi, float)

    def test_custom_bins_5(self) -> None:
        ref = list(range(100))
        cur = list(range(100))
        psi = population_stability_index(ref, cur, bins=5)
        assert psi == 0.0

    def test_custom_bins_20(self) -> None:
        ref = list(range(100))
        cur = list(range(100))
        psi = population_stability_index(ref, cur, bins=20)
        assert psi == 0.0


# ---------------------------------------------------------------------------
# drift_verdict
# ---------------------------------------------------------------------------


class TestDriftVerdict:
    @pytest.mark.parametrize(
        "psi, expected",
        [
            (0.0, "stable"),
            (0.05, "stable"),
            (0.1, "warning"),  # exact boundary: < 0.1 is stable, >= 0.1 is warning
            (0.15, "warning"),
            (0.25, "drift"),  # exact boundary: < 0.25 is warning, >= 0.25 is drift
            (0.3, "drift"),
            (1.0, "drift"),
            (-0.5, "stable"),  # negative PSI
        ],
    )
    def test_thresholds(self, psi: float, expected: str) -> None:
        assert drift_verdict(psi) == expected


# ---------------------------------------------------------------------------
# compute_drift_report
# ---------------------------------------------------------------------------


class TestComputeDriftReport:
    def test_insufficient_data(self) -> None:
        """< 20 forecast rows → 'Not enough data' message."""
        experiment = {
            "id": "exp-1",
            "results": {
                "forecastRows": [{"actual": 1, "forecasted": 1.1}] * 5,
                "metrics": {"mae": 0.5},
            },
        }
        report = compute_drift_report(experiment, [])
        assert report["driftVerdict"] == "stable"
        assert report["psi"] == 0.0
        assert report["message"] == "Not enough data for drift analysis."

    def test_sufficient_data(self) -> None:
        """>= 20 rows → full computation."""
        rows = [{"actual": float(i), "forecasted": float(i) + 0.1} for i in range(30)]
        experiment = {
            "id": "exp-1",
            "results": {
                "forecastRows": rows,
                "metrics": {"mae": 0.1},
            },
        }
        report = compute_drift_report(experiment, [])
        assert report["psi"] >= 0.0
        assert report["driftVerdict"] in ("stable", "warning", "drift")
        assert isinstance(report["accuracyTrend"], list)

    def test_forecast_key_fallback(self) -> None:
        """When 'forecasted' key is missing, 'forecast' key is used."""
        rows = [{"actual": float(i), "forecast": float(i) + 0.1} for i in range(25)]
        experiment = {
            "id": "exp-1",
            "results": {"forecastRows": rows, "metrics": {"mae": 0.1}},
        }
        report = compute_drift_report(experiment, [])
        assert report["psi"] >= 0.0

    def test_non_numeric_actual_filtering(self) -> None:
        """Rows with non-numeric 'actual' are filtered from PSI computation."""
        # 25 total rows → passes len(forecast_rows) >= 20 gate
        # 10 have numeric actual, 15 have string actual → filtered out
        # Residuals only from the 10 numeric rows; PSI computed on 5 vs 5
        rows = [{"actual": float(i), "forecasted": float(i) + 0.1} for i in range(10)]
        rows += [{"actual": "N/A", "forecasted": 0.0} for _ in range(15)]
        experiment = {
            "id": "exp-1",
            "results": {"forecastRows": rows, "metrics": {"mae": 0.1}},
        }
        report = compute_drift_report(experiment, [])
        # Should complete without error — filtering works correctly
        assert report["psi"] >= 0.0
        assert report["driftVerdict"] in ("stable", "warning", "drift")

    def test_no_results(self) -> None:
        experiment = {"id": "exp-1"}
        report = compute_drift_report(experiment, [])
        assert report["accuracyTrend"] == []
        assert report["message"] == "Not enough data for drift analysis."

    def test_historical_experiments_in_trend(self) -> None:
        """Historical experiments appear in accuracyTrend."""
        historical = [
            {
                "id": "h-1",
                "created_at": "2026-01-01",
                "results": {"metrics": {"mae": 2.0}},
            },
        ]
        experiment = {
            "id": "exp-current",
            "created_at": "2026-01-02",
            "results": {
                "forecastRows": [{"actual": 1, "forecasted": 1}] * 20,
                "metrics": {"mae": 1.0},
            },
        }
        report = compute_drift_report(experiment, historical)
        assert len(report["accuracyTrend"]) == 2
