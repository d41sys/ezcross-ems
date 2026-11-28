"""Tests for confidence interval computation.

TDD approach: Tests written before implementation details are finalized.
Tests verify statistical correctness of confidence interval computation
for stochastic Deep RL algorithms (SAC/PPO).
"""

from __future__ import annotations

import numpy as np
import pytest

from app.services.optimization.confidence_intervals import (
    ConfidenceInterval,
    _compute_ci,
    compute_confidence_intervals,
)


class TestConfidenceInterval:
    """Test ConfidenceInterval data class."""

    def test_to_dict(self) -> None:
        """ConfidenceInterval.to_dict() returns JSON-serializable dict."""
        ci = ConfidenceInterval(
            mean=10.0, std=2.0, ci_lower=6.0, ci_upper=14.0, n_runs=3
        )
        result = ci.to_dict()
        assert result == {
            "mean": 10.0,
            "std": 2.0,
            "ci_lower": 6.0,
            "ci_upper": 14.0,
            "n_runs": 3,
        }


class TestComputeCI:
    """Test _compute_ci statistical computation."""

    def test_single_value(self) -> None:
        """Single value produces zero std and margin."""
        ci = _compute_ci([10.0])
        assert ci.mean == 10.0
        assert ci.std == 0.0
        assert ci.ci_lower == 10.0
        assert ci.ci_upper == 10.0
        assert ci.n_runs == 1

    def test_two_values(self) -> None:
        """Two values produce valid CI with t-distribution."""
        ci = _compute_ci([8.0, 12.0])
        assert ci.mean == pytest.approx(10.0)
        assert ci.std > 0
        assert ci.ci_lower < ci.mean
        assert ci.ci_upper > ci.mean
        assert ci.n_runs == 2

    def test_three_values(self) -> None:
        """Three values match expected statistical properties."""
        values = [9.0, 10.0, 11.0]
        ci = _compute_ci(values)
        assert ci.mean == pytest.approx(10.0)
        assert ci.std == pytest.approx(1.0, abs=0.1)
        assert ci.n_runs == 3

    def test_identical_values(self) -> None:
        """Identical values produce zero std."""
        ci = _compute_ci([5.0, 5.0, 5.0, 5.0])
        assert ci.mean == 5.0
        assert ci.std == pytest.approx(0.0)
        assert ci.ci_lower == 5.0
        assert ci.ci_upper == 5.0

    def test_confidence_level_90(self) -> None:
        """90% confidence level produces narrower CI than 95%."""
        values = [10, 12, 8, 11, 9, 13, 7]
        ci_95 = _compute_ci(values, confidence=0.95)
        ci_90 = _compute_ci(values, confidence=0.90)
        assert ci_90.mean == ci_95.mean
        assert (ci_90.ci_upper - ci_90.ci_lower) < (ci_95.ci_upper - ci_95.ci_lower)

    def test_uses_t_distribution(self) -> None:
        """CI uses t-distribution for small samples (n < 30)."""
        values = [10, 12, 8, 11, 9]
        ci = _compute_ci(values)
        # Manually compute t-distribution CI for verification
        n = 5
        mean = np.mean(values)
        std = np.std(values, ddof=1)
        from scipy import stats

        t_crit = stats.t.ppf(0.975, df=n - 1)
        margin = t_crit * std / np.sqrt(n)
        assert ci.ci_lower == pytest.approx(mean - margin)
        assert ci.ci_upper == pytest.approx(mean + margin)


class TestComputeConfidenceIntervals:
    """Test full confidence interval computation (integration-level)."""

    def test_invalid_algorithm(self) -> None:
        """Non-stochastic algorithm raises ValueError."""
        from app.services.optimization.schemas import ProblemInputs, TariffSchedule

        inputs = ProblemInputs(
            environment_id=1,
            horizon_hours=24,
            assets=[],
            tariffs=TariffSchedule(import_prices=[0.1] * 24, export_prices=[0.05] * 24),
            demand_forecast=[0.0] * 24,
            pv_forecast_p50=[0.0] * 24,
        )

        with pytest.raises(ValueError, match="Confidence intervals only supported"):
            compute_confidence_intervals(inputs, algorithm_name="milp")

    def test_mismatched_seeds(self) -> None:
        """Mismatched seeds length raises ValueError."""
        from app.services.optimization.schemas import ProblemInputs, TariffSchedule

        inputs = ProblemInputs(
            environment_id=1,
            horizon_hours=24,
            assets=[],
            tariffs=TariffSchedule(import_prices=[0.1] * 24, export_prices=[0.05] * 24),
            demand_forecast=[0.0] * 24,
            pv_forecast_p50=[0.0] * 24,
        )

        with pytest.raises(ValueError, match="seeds list length"):
            compute_confidence_intervals(
                inputs, algorithm_name="sac", n_runs=3, seeds=[0, 1]
            )


class TestKPIsWithConfidence:
    """Test KPIsWithConfidence data class."""

    def test_to_dict(self) -> None:
        """KPIsWithConfidence.to_dict() returns nested structure."""
        from app.services.optimization.confidence_intervals import KPIsWithConfidence

        kpis_ci = KPIsWithConfidence(
            total_cost_eur=ConfidenceInterval(100.0, 10.0, 90.0, 110.0, 3),
            grid_import_kwh=ConfidenceInterval(500.0, 50.0, 450.0, 550.0, 3),
            grid_export_kwh=ConfidenceInterval(200.0, 20.0, 180.0, 220.0, 3),
            self_consumption_pct=ConfidenceInterval(75.0, 5.0, 70.0, 80.0, 3),
            self_sufficiency_pct=ConfidenceInterval(60.0, 4.0, 56.0, 64.0, 3),
            peak_import_kw=ConfidenceInterval(5.0, 0.5, 4.5, 5.5, 3),
        )

        result = kpis_ci.to_dict()
        assert "total_cost_eur" in result
        assert result["total_cost_eur"]["mean"] == 100.0
        assert result["total_cost_eur"]["std"] == 10.0


class TestHourlyConfidenceBands:
    """Test HourlyConfidenceBands data class."""

    def test_to_dict(self) -> None:
        """HourlyConfidenceBands.to_dict() returns hourly structure."""
        from app.services.optimization.confidence_intervals import HourlyConfidenceBands

        bands = HourlyConfidenceBands(
            hour=0,
            battery_charge_kw=ConfidenceInterval(2.0, 0.5, 1.5, 2.5, 3),
            battery_discharge_kw=ConfidenceInterval(0.0, 0.0, 0.0, 0.0, 3),
            grid_import_kw=ConfidenceInterval(5.0, 1.0, 4.0, 6.0, 3),
            grid_export_kw=ConfidenceInterval(1.0, 0.2, 0.8, 1.2, 3),
            battery_soc=ConfidenceInterval(10.0, 0.5, 9.5, 10.5, 3),
        )

        result = bands.to_dict()
        assert result["hour"] == 0
        assert result["battery_charge_kw"]["mean"] == 2.0
        assert result["grid_import_kw"]["ci_lower"] == 4.0
