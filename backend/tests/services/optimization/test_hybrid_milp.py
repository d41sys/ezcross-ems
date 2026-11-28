"""Tests for Hybrid MILP optimizer with XGBoost warm-start (Phase 5)."""

from __future__ import annotations

import pytest

from app.services.optimization.hybrid.hybrid_milp import HybridMILPOptimizer


@pytest.fixture
def optimizer() -> HybridMILPOptimizer:
    """Create HybridMILPOptimizer instance for testing."""
    return HybridMILPOptimizer(
        warmstart_model_dir=None,  # Will use default untrained predictor
        max_milp_time_s=5.0,
        max_iterations=2,
    )


class TestHybridMILPOptimizer:
    """Test HybridMILPOptimizer class."""

    def test_optimizer_creation(self, optimizer: HybridMILPOptimizer) -> None:
        assert optimizer is not None
        assert optimizer.max_milp_time_s == 5.0
        assert optimizer.max_iterations == 2

    def test_optimize_returns_result(self, optimizer: HybridMILPOptimizer) -> None:
        """Test basic optimization returns a valid result."""
        result = optimizer.optimize(
            prices=[0.20, 0.15, 0.25, 0.10],
            pv_forecast=[0.0, 5.0, 8.0, 2.0],
            demand_forecast=[3.0, 3.0, 3.0, 3.0],
            battery_capacity_kwh=10.0,
            battery_power_kw=5.0,
            soc_initial=0.5,
        )

        assert "schedule" in result
        assert "cost_eur" in result
        assert "solve_time_s" in result
        assert "status" in result
        assert "metadata" in result

    def test_schedule_length_matches_input(
        self, optimizer: HybridMILPOptimizer
    ) -> None:
        """Test output schedule has same length as input prices."""
        horizon = 6
        result = optimizer.optimize(
            prices=[0.15] * horizon,
            pv_forecast=[2.0] * horizon,
            demand_forecast=[3.0] * horizon,
            battery_capacity_kwh=10.0,
            battery_power_kw=5.0,
        )

        assert len(result["schedule"]) == horizon

    def test_schedule_contains_valid_actions(
        self, optimizer: HybridMILPOptimizer
    ) -> None:
        """Test schedule entries have expected fields."""
        result = optimizer.optimize(
            prices=[0.20, 0.10, 0.30],
            pv_forecast=[5.0, 5.0, 5.0],
            demand_forecast=[4.0, 4.0, 4.0],
            battery_capacity_kwh=10.0,
            battery_power_kw=5.0,
        )

        for entry in result["schedule"]:
            assert "action" in entry
            assert entry["action"] in ("charge", "discharge", "idle")
            assert "charge_kw" in entry
            assert "discharge_kw" in entry
            assert "soc" in entry
            assert 0.0 <= entry["charge_kw"] <= 5.0
            assert 0.0 <= entry["discharge_kw"] <= 5.0
            assert 0.0 <= entry["soc"] <= 1.0

    def test_cost_is_positive(self, optimizer: HybridMILPOptimizer) -> None:
        """Test total cost is a valid positive number."""
        result = optimizer.optimize(
            prices=[0.15, 0.15, 0.15, 0.15],
            pv_forecast=[0.0, 0.0, 0.0, 0.0],
            demand_forecast=[3.0, 3.0, 3.0, 3.0],
            battery_capacity_kwh=10.0,
            battery_power_kw=5.0,
        )

        assert result["cost_eur"] >= 0.0

    def test_solve_time_is_positive(self, optimizer: HybridMILPOptimizer) -> None:
        """Test solve time is tracked and positive."""
        result = optimizer.optimize(
            prices=[0.20] * 8,
            pv_forecast=[3.0] * 8,
            demand_forecast=[4.0] * 8,
            battery_capacity_kwh=10.0,
            battery_power_kw=5.0,
        )

        assert result["solve_time_s"] > 0.0

    def test_metadata_contains_warmstart_info(
        self, optimizer: HybridMILPOptimizer
    ) -> None:
        """Test metadata includes warm-start information."""
        result = optimizer.optimize(
            prices=[0.15] * 4,
            pv_forecast=[2.0] * 4,
            demand_forecast=[3.0] * 4,
            battery_capacity_kwh=10.0,
            battery_power_kw=5.0,
        )

        meta = result["metadata"]
        assert "warmstart_cost_eur" in meta
        assert "warmstart_time_s" in meta
        assert "method" in meta

    def test_status_is_valid(self, optimizer: HybridMILPOptimizer) -> None:
        """Test status is one of expected values."""
        result = optimizer.optimize(
            prices=[0.20, 0.15, 0.25],
            pv_forecast=[5.0, 5.0, 5.0],
            demand_forecast=[3.0, 3.0, 3.0],
            battery_capacity_kwh=10.0,
            battery_power_kw=5.0,
        )

        assert result["status"] in ("optimal", "feasible", "fallback")

    def test_soc_constraints_respected(self, optimizer: HybridMILPOptimizer) -> None:
        """Test SOC stays within specified bounds."""
        result = optimizer.optimize(
            prices=[0.15] * 6,
            pv_forecast=[2.0] * 6,
            demand_forecast=[3.0] * 6,
            battery_capacity_kwh=10.0,
            battery_power_kw=5.0,
            soc_initial=0.5,
            soc_min=0.2,
            soc_max=0.8,
        )

        for entry in result["schedule"]:
            # Allow small tolerance for numerical precision
            assert entry["soc"] >= 0.15  # slightly below soc_min for tolerance
            assert entry["soc"] <= 0.85  # slightly above soc_max for tolerance

    def test_charge_discharge_not_simultaneous(
        self, optimizer: HybridMILPOptimizer
    ) -> None:
        """Test battery doesn't charge and discharge at the same time."""
        result = optimizer.optimize(
            prices=[0.10, 0.30, 0.10, 0.30],
            pv_forecast=[5.0] * 4,
            demand_forecast=[4.0] * 4,
            battery_capacity_kwh=10.0,
            battery_power_kw=5.0,
        )

        for entry in result["schedule"]:
            # At most one should be non-zero (allowing small numerical tolerance)
            if entry["charge_kw"] > 0.01:
                assert entry["discharge_kw"] < 0.01
            if entry["discharge_kw"] > 0.01:
                assert entry["charge_kw"] < 0.01

    def test_high_price_triggers_discharge(
        self, optimizer: HybridMILPOptimizer
    ) -> None:
        """Test battery tends to discharge when prices are high."""
        result = optimizer.optimize(
            prices=[0.10, 0.50, 0.10, 0.10],  # Very high price at hour 1
            pv_forecast=[0.0] * 4,
            demand_forecast=[3.0] * 4,
            battery_capacity_kwh=20.0,
            battery_power_kw=10.0,
            soc_initial=0.7,  # Start with high charge
        )

        # Expect some discharge activity during high price period
        # (heuristic check, not deterministic)
        total_discharge = sum(entry["discharge_kw"] for entry in result["schedule"])
        assert total_discharge > 0.0
