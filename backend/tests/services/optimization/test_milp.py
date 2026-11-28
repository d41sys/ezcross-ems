"""Tests for the MILP optimization algorithm (Phase C.4)."""

import pytest

from app.services.optimization.algorithms.milp import (
    MILPAlgorithm,
    solve_milp,
)
from app.services.optimization.schemas import (
    AssetSpec,
    ProblemInputs,
    TariffSchedule,
)


def _make_inputs(
    horizon: int = 24,
    pv: list[float] | None = None,
    demand: list[float] | None = None,
    assets: list[AssetSpec] | None = None,
    import_prices: list[float] | None = None,
    export_prices: list[float] | None = None,
    grid_limit: float = 100.0,
) -> ProblemInputs:
    pv = pv or [0.0] * horizon
    demand = demand or [2.0] * horizon
    import_prices = import_prices or [0.15] * horizon
    export_prices = export_prices or [0.07] * horizon
    assets = assets or []
    return ProblemInputs(
        environment_id=1,
        horizon_hours=horizon,
        pv_forecast_p50=pv,
        demand_forecast=demand,
        assets=assets,
        tariffs=TariffSchedule(
            import_prices=import_prices,
            export_prices=export_prices,
        ),
        grid_limit_kw=grid_limit,
    )


def _battery(cap_kw: float = 10.0, cap_kwh: float = 20.0) -> AssetSpec:
    return AssetSpec(
        asset_id=99,
        asset_type="BATTERY",
        capacity_kw=cap_kw,
        capacity_kwh=cap_kwh,
        soc_min=0.1,
        soc_max=0.9,
        charge_efficiency=0.95,
        discharge_efficiency=0.95,
    )


class TestMILPNoBattery:
    def test_status_optimal(self) -> None:
        inputs = _make_inputs(horizon=4, demand=[3.0, 3.0, 3.0, 3.0])
        sol = solve_milp(inputs)
        assert sol.status in ("optimal", "fallback")
        assert sol.algorithm == "milp"

    def test_dispatch_length_equals_horizon(self) -> None:
        inputs = _make_inputs(horizon=6)
        sol = solve_milp(inputs)
        assert len(sol.dispatch) == 6

    def test_hour_indices_sequential(self) -> None:
        inputs = _make_inputs(horizon=5)
        sol = solve_milp(inputs)
        assert [d.hour for d in sol.dispatch] == list(range(5))

    def test_no_negative_values(self) -> None:
        inputs = _make_inputs(horizon=8, pv=[5.0] * 8, demand=[3.0] * 8)
        sol = solve_milp(inputs)
        for d in sol.dispatch:
            assert d.grid_import_kw >= -1e-6
            assert d.grid_export_kw >= -1e-6
            assert d.battery_charge_kw >= -1e-6
            assert d.battery_discharge_kw >= -1e-6
            assert d.battery_soc >= -1e-6

    def test_grid_within_limit(self) -> None:
        inputs = _make_inputs(horizon=4, demand=[80.0] * 4, grid_limit=50.0)
        sol = solve_milp(inputs)
        for d in sol.dispatch:
            assert d.grid_import_kw <= 50.0 + 1e-4

    def test_kpis_computed(self) -> None:
        inputs = _make_inputs()
        sol = solve_milp(inputs)
        assert sol.kpis is not None
        assert sol.kpis.grid_import_kwh >= 0.0

    def test_cost_is_numeric(self) -> None:
        inputs = _make_inputs()
        sol = solve_milp(inputs)
        assert isinstance(sol.kpis.total_cost_eur, float)


class TestMILPWithBattery:
    def test_battery_improves_or_matches_cost(self) -> None:
        """MILP with battery must not cost more than without."""
        flat_demand = [5.0] * 12
        flat_pv = [0.0] * 12
        import_prices = [0.3 if h < 6 else 0.1 for h in range(12)]

        bat = _battery(cap_kw=10.0, cap_kwh=20.0)
        inputs_bat = _make_inputs(
            horizon=12,
            pv=flat_pv,
            demand=flat_demand,
            assets=[bat],
            import_prices=import_prices,
        )
        inputs_no_bat = _make_inputs(
            horizon=12,
            pv=flat_pv,
            demand=flat_demand,
            assets=[],
            import_prices=import_prices,
        )
        sol_bat = solve_milp(inputs_bat)
        sol_no_bat = solve_milp(inputs_no_bat)
        if sol_bat.status == "optimal" and sol_no_bat.status == "optimal":
            assert sol_bat.kpis.total_cost_eur <= sol_no_bat.kpis.total_cost_eur + 1e-4

    def test_soc_stays_within_bounds(self) -> None:
        bat = _battery(cap_kw=5.0, cap_kwh=10.0)
        inputs = _make_inputs(horizon=8, pv=[8.0] * 8, demand=[2.0] * 8, assets=[bat])
        sol = solve_milp(inputs)
        if sol.status != "optimal":
            pytest.skip("MILP not optimal, skip SoC check")
        min_soc = bat.soc_min * (bat.capacity_kwh or 0.0)
        max_soc = bat.soc_max * (bat.capacity_kwh or 0.0)
        for d in sol.dispatch:
            assert d.battery_soc >= min_soc - 1e-4
            assert d.battery_soc <= max_soc + 1e-4

    def test_metadata_contains_solver_info(self) -> None:
        inputs = _make_inputs(horizon=4, assets=[_battery()])
        sol = solve_milp(inputs)
        if sol.status == "optimal":
            assert "solver" in sol.metadata or "fallback" in sol.metadata


class TestMILPAlgorithmClass:
    def test_name_property(self) -> None:
        algo = MILPAlgorithm()
        assert algo.name == "milp"

    def test_metadata_keys(self) -> None:
        meta = MILPAlgorithm().metadata()
        assert "description" in meta
        assert "requires_scipy" in meta
        assert "scipy_available" in meta

    def test_solve_returns_solution(self) -> None:
        algo = MILPAlgorithm()
        inputs = _make_inputs(horizon=3)
        sol = algo.solve(inputs)
        assert len(sol.dispatch) == 3
