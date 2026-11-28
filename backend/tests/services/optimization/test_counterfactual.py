"""Tests for counterfactual generator.

Phase 2: Simple parameter-based counterfactuals with constraint awareness.
"""

import pytest

from app.services.optimization.counterfactual import (
    CounterfactualGenerator,
    generate_counterfactuals,
)
from app.services.optimization.schemas import (
    AssetSpec,
    HourlyDispatch,
    KPIs,
    ProblemInputs,
    Solution,
    TariffSchedule,
)


def _make_kpis(total_cost: float = 4.80) -> KPIs:
    """Helper: create a valid KPIs object."""
    return KPIs(
        total_cost_eur=total_cost,
        grid_import_kwh=24.0,
        grid_export_kwh=0.0,
        self_consumption_pct=100.0,
        self_sufficiency_pct=50.0,
        peak_import_kw=2.0,
    )


def _make_solution(
    total_cost: float = 4.80,
    hourly: list[HourlyDispatch] | None = None,
) -> Solution:
    """Helper: create a valid Solution object."""
    if hourly is None:
        hourly = [
            HourlyDispatch(
                hour=h,
                pv_kw=1.0,
                battery_charge_kw=0.0,
                battery_discharge_kw=0.0,
                grid_import_kw=1.0,
                grid_export_kw=0.0,
                battery_soc=5.0,
            )
            for h in range(24)
        ]
    return Solution(
        algorithm="test",
        status="optimal",
        dispatch=hourly,
        kpis=_make_kpis(total_cost),
        solve_time_s=0.01,
    )


@pytest.fixture
def sample_battery_inputs():
    """Sample problem inputs with battery."""
    battery = AssetSpec(
        asset_id=1,
        asset_type="BATTERY",
        capacity_kw=5.0,
        capacity_kwh=10.0,
        charge_efficiency=0.95,
        discharge_efficiency=0.95,
        soc_min=0.1,
        soc_max=0.9,
    )

    tariffs = TariffSchedule(
        import_prices=[0.20] * 24,
        export_prices=[0.10] * 24,
    )

    return ProblemInputs(
        environment_id=1,
        horizon_hours=24,
        assets=[battery],
        tariffs=tariffs,
        demand_forecast=[2.0] * 24,
        pv_forecast_p50=[1.0] * 24,
        grid_limit_kw=50.0,
    )


@pytest.fixture
def sample_base_solution():
    """Sample base solution for counterfactual comparison."""
    return _make_solution(total_cost=4.80)


def test_counterfactual_generator_init(sample_battery_inputs, sample_base_solution):
    """Test CounterfactualGenerator initializes correctly."""
    generator = CounterfactualGenerator(sample_battery_inputs, sample_base_solution)

    assert generator.base_inputs == sample_battery_inputs
    assert generator.base_solution == sample_base_solution


def test_battery_capacity_variant(sample_battery_inputs, sample_base_solution):
    """Test battery capacity counterfactual generation."""
    generator = CounterfactualGenerator(sample_battery_inputs, sample_base_solution)

    # Mock solver
    def mock_solver(inputs):
        # Return slightly better solution
        return _make_solution(total_cost=4.50, hourly=sample_base_solution.dispatch)

    result = generator.generate_battery_capacity_variant(15.0, mock_solver)

    # Check parameter change
    assert result["parameter"] == "battery_capacity"
    assert result["base_value"] == 10.0
    assert result["counterfactual_value"] == 15.0

    # Check deltas
    assert result["deltas"]["cost_eur"] == pytest.approx(-0.30, abs=0.01)
    assert result["deltas"]["cost_pct"] == pytest.approx(-6.25, abs=0.1)


def test_pv_capacity_variant(sample_battery_inputs, sample_base_solution):
    """Test PV capacity counterfactual generation."""
    generator = CounterfactualGenerator(sample_battery_inputs, sample_base_solution)

    # Mock solver
    def mock_solver(inputs):
        return _make_solution(total_cost=4.00, hourly=sample_base_solution.dispatch)

    result = generator.generate_pv_capacity_variant(1.5, mock_solver)

    # Check parameter
    assert result["parameter"] == "pv_capacity"
    assert result["metadata"]["scale_factor"] == 1.5

    # Check deltas
    assert result["deltas"]["cost_eur"] == pytest.approx(-0.80, abs=0.01)


def test_ev_charging_shift_variant(sample_battery_inputs, sample_base_solution):
    """Test EV charging shift counterfactual generation."""
    generator = CounterfactualGenerator(sample_battery_inputs, sample_base_solution)

    # EV load profile (charging at hour 18-20)
    ev_profile = [0.0] * 18 + [7.0, 7.0] + [0.0] * 4

    # Mock solver
    def mock_solver(inputs):
        return _make_solution(total_cost=4.60, hourly=sample_base_solution.dispatch)

    result = generator.generate_ev_charging_shift_variant(3, ev_profile, mock_solver)

    # Check parameter
    assert result["parameter"] == "ev_charging_shift"
    assert result["counterfactual_value"] == 3

    # Check deltas
    assert result["deltas"]["cost_eur"] == pytest.approx(-0.20, abs=0.01)


def test_price_threshold_variant(sample_battery_inputs, sample_base_solution):
    """Test price threshold counterfactual generation."""
    generator = CounterfactualGenerator(sample_battery_inputs, sample_base_solution)

    # Mock solver
    def mock_solver(inputs):
        return _make_solution(total_cost=5.00, hourly=sample_base_solution.dispatch)

    result = generator.generate_price_threshold_variant(1.2, mock_solver)

    # Check parameter
    assert result["parameter"] == "price_threshold"
    assert result["counterfactual_value"] == 1.2

    # Check deltas (cost should increase)
    assert result["deltas"]["cost_eur"] == pytest.approx(0.20, abs=0.01)


def test_constraint_awareness_battery_limits(
    sample_battery_inputs, sample_base_solution
):
    """Test counterfactual respects battery capacity constraints."""
    generator = CounterfactualGenerator(sample_battery_inputs, sample_base_solution)

    def mock_solver(inputs):
        # Verify battery capacity is within reasonable bounds
        battery = inputs.assets[0]
        assert battery.capacity_kwh >= 1.0  # Minimum
        assert battery.capacity_kwh <= 100.0  # Maximum reasonable

        return _make_solution(total_cost=4.50, hourly=sample_base_solution.dispatch)

    # Generate valid variant
    result = generator.generate_battery_capacity_variant(20.0, mock_solver)
    assert result["counterfactual_value"] == 20.0
    assert result["parameter"] == "battery_capacity"


def test_constraint_awareness_soc_limits(sample_battery_inputs, sample_base_solution):
    """Test counterfactual preserves SoC limits."""
    generator = CounterfactualGenerator(sample_battery_inputs, sample_base_solution)

    def mock_solver(inputs):
        battery = inputs.assets[0]
        assert battery.soc_min == 0.1
        assert battery.soc_max == 0.9

        return _make_solution(total_cost=4.50, hourly=sample_base_solution.dispatch)

    result = generator.generate_battery_capacity_variant(15.0, mock_solver)
    # Verify result generated successfully
    assert result["parameter"] == "battery_capacity"
    assert result["counterfactual_value"] == 15.0


def test_generate_counterfactuals_batch(sample_battery_inputs, sample_base_solution):
    """Test batch counterfactual generation with multiple variants."""

    def mock_solver(inputs):
        return _make_solution(total_cost=4.50, hourly=sample_base_solution.dispatch)

    variants = [
        {"parameter": "battery_capacity", "value": 15.0},
        {"parameter": "pv_capacity", "value": 1.5},
        {"parameter": "price_threshold", "value": 1.1},
    ]

    results = generate_counterfactuals(
        sample_battery_inputs,
        sample_base_solution,
        variants,
        mock_solver,
    )

    # Should generate 3 counterfactuals
    assert len(results) == 3

    # Check each has correct parameter
    assert results[0]["parameter"] == "battery_capacity"
    assert results[1]["parameter"] == "pv_capacity"
    assert results[2]["parameter"] == "price_threshold"


def test_generate_counterfactuals_unknown_parameter(
    sample_battery_inputs, sample_base_solution
):
    """Test batch generation skips unknown parameters."""

    def mock_solver(inputs):
        return _make_solution(total_cost=4.50, hourly=sample_base_solution.dispatch)

    variants = [
        {"parameter": "battery_capacity", "value": 15.0},
        {"parameter": "unknown_param", "value": 999.0},  # Should be skipped
        {"parameter": "pv_capacity", "value": 1.5},
    ]

    results = generate_counterfactuals(
        sample_battery_inputs,
        sample_base_solution,
        variants,
        mock_solver,
    )

    # Should generate 2 counterfactuals (unknown skipped)
    assert len(results) == 2


def test_generate_counterfactuals_solver_error(
    sample_battery_inputs, sample_base_solution
):
    """Test batch generation handles solver errors gracefully."""

    def failing_solver(inputs):
        raise ValueError("Solver failed")

    variants = [
        {"parameter": "battery_capacity", "value": 15.0},
    ]

    results = generate_counterfactuals(
        sample_battery_inputs,
        sample_base_solution,
        variants,
        failing_solver,
    )

    # Should return empty list (error logged)
    assert len(results) == 0


def test_counterfactual_delta_calculation(sample_battery_inputs, sample_base_solution):
    """Test delta calculation between base and variant."""
    generator = CounterfactualGenerator(sample_battery_inputs, sample_base_solution)

    def mock_solver(inputs):
        # Return solution with 10% cost reduction
        return _make_solution(total_cost=4.32, hourly=sample_base_solution.dispatch)

    result = generator.generate_battery_capacity_variant(15.0, mock_solver)

    # Check absolute and percentage deltas
    assert result["deltas"]["cost_eur"] == pytest.approx(-0.48, abs=0.01)
    assert result["deltas"]["cost_pct"] == pytest.approx(-10.0, abs=0.1)


def test_counterfactual_preserves_base_inputs(
    sample_battery_inputs, sample_base_solution
):
    """Test counterfactual generation doesn't mutate base inputs."""
    generator = CounterfactualGenerator(sample_battery_inputs, sample_base_solution)

    original_capacity = sample_battery_inputs.assets[0].capacity_kwh

    def mock_solver(inputs):
        return _make_solution(total_cost=4.50, hourly=sample_base_solution.dispatch)

    generator.generate_battery_capacity_variant(20.0, mock_solver)

    # Base inputs should be unchanged
    assert sample_battery_inputs.assets[0].capacity_kwh == original_capacity


def test_ev_shift_without_profile_skipped(sample_battery_inputs, sample_base_solution):
    """Test EV shift requires EV profile in batch generation."""

    def mock_solver(inputs):
        return _make_solution(total_cost=4.50, hourly=sample_base_solution.dispatch)

    variants = [
        {"parameter": "ev_charging_shift", "value": 3},  # Missing ev_load_profile
    ]

    results = generate_counterfactuals(
        sample_battery_inputs,
        sample_base_solution,
        variants,
        mock_solver,
    )

    # Should be skipped (no ev_load_profile provided)
    assert len(results) == 0
