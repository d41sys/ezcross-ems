"""Tests for the rule-based optimization algorithm (Phase C.3)."""

import pytest

from app.services.optimization.algorithms.rule_based import (
    RuleBasedAlgorithm,
    solve_rule_based,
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
) -> ProblemInputs:
    pv = pv or [0.0] * horizon
    demand = demand or [2.0] * horizon
    import_prices = import_prices or [0.15] * horizon
    assets = assets or []
    return ProblemInputs(
        environment_id=1,
        horizon_hours=horizon,
        pv_forecast_p50=pv,
        demand_forecast=demand,
        assets=assets,
        tariffs=TariffSchedule(
            import_prices=import_prices,
            export_prices=[p * 0.5 for p in import_prices],
        ),
    )


def _battery(cap_kw: float = 10.0, cap_kwh: float = 20.0) -> AssetSpec:
    return AssetSpec(
        asset_id=99,
        asset_type="BATTERY",
        capacity_kw=cap_kw,
        capacity_kwh=cap_kwh,
        soc_min=0.1,
        soc_max=0.9,
        charge_efficiency=1.0,
        discharge_efficiency=1.0,
    )


class TestRuleBasedNoBattery:
    def test_all_from_grid_when_no_pv(self) -> None:
        inputs = _make_inputs(horizon=3, demand=[5.0, 5.0, 5.0])
        sol = solve_rule_based(inputs)
        assert sol.status == "optimal"
        assert sol.algorithm == "rule_based"
        for d in sol.dispatch:
            assert d.grid_import_kw == pytest.approx(5.0, abs=1e-4)
            assert d.grid_export_kw == pytest.approx(0.0, abs=1e-4)
            assert d.battery_soc == pytest.approx(0.0, abs=1e-4)

    def test_excess_pv_exported(self) -> None:
        inputs = _make_inputs(horizon=3, pv=[10.0, 10.0, 10.0], demand=[3.0, 3.0, 3.0])
        sol = solve_rule_based(inputs)
        for d in sol.dispatch:
            assert d.grid_export_kw == pytest.approx(7.0, abs=1e-4)
            assert d.grid_import_kw == pytest.approx(0.0, abs=1e-4)

    def test_pv_exactly_meets_demand(self) -> None:
        inputs = _make_inputs(horizon=2, pv=[4.0, 4.0], demand=[4.0, 4.0])
        sol = solve_rule_based(inputs)
        for d in sol.dispatch:
            assert d.grid_import_kw == pytest.approx(0.0, abs=1e-4)
            assert d.grid_export_kw == pytest.approx(0.0, abs=1e-4)

    def test_dispatch_length_equals_horizon(self) -> None:
        inputs = _make_inputs(horizon=48)
        sol = solve_rule_based(inputs)
        assert len(sol.dispatch) == 48

    def test_hour_indices_sequential(self) -> None:
        inputs = _make_inputs(horizon=6)
        sol = solve_rule_based(inputs)
        assert [d.hour for d in sol.dispatch] == list(range(6))


class TestRuleBasedWithBattery:
    def test_battery_charges_on_excess_pv(self) -> None:
        bat = _battery(cap_kw=5.0, cap_kwh=10.0)
        # PV=8, demand=3 → excess=5
        # Initial SoC = midpoint = (0.1+0.9)/2 * 10 = 5 kWh
        # SoC headroom to max (0.9*10=9): 9 - 5 = 4 kWh
        # charge = min(cap_kw=5, excess=5, headroom=4) = 4 kW
        # remaining excess = 5 - 4 = 1 → exported
        inputs = _make_inputs(horizon=1, pv=[8.0], demand=[3.0], assets=[bat])
        sol = solve_rule_based(inputs)
        d = sol.dispatch[0]
        assert d.battery_charge_kw == pytest.approx(4.0, abs=1e-4)
        assert d.grid_export_kw == pytest.approx(1.0, abs=1e-4)

    def test_battery_discharges_when_demand_exceeds_pv(self) -> None:
        bat = _battery(cap_kw=5.0, cap_kwh=10.0)
        # Start at midpoint SoC = (0.1+0.9)/2 * 10 = 5 kWh
        # PV=1, demand=6 → need 5 from bat, available from midpoint SoC
        inputs = _make_inputs(horizon=1, pv=[1.0], demand=[6.0], assets=[bat])
        sol = solve_rule_based(inputs)
        d = sol.dispatch[0]
        assert d.battery_discharge_kw > 0.0

    def test_soc_never_below_min(self) -> None:
        bat = _battery(cap_kw=20.0, cap_kwh=10.0)
        inputs = _make_inputs(
            horizon=12, pv=[0.0] * 12, demand=[20.0] * 12, assets=[bat]
        )
        sol = solve_rule_based(inputs)
        min_soc_kwh = bat.soc_min * (bat.capacity_kwh or 0.0)
        for d in sol.dispatch:
            assert d.battery_soc >= min_soc_kwh - 1e-6

    def test_soc_never_above_max(self) -> None:
        bat = _battery(cap_kw=20.0, cap_kwh=10.0)
        inputs = _make_inputs(
            horizon=12, pv=[20.0] * 12, demand=[0.0] * 12, assets=[bat]
        )
        sol = solve_rule_based(inputs)
        max_soc_kwh = bat.soc_max * (bat.capacity_kwh or 0.0)
        for d in sol.dispatch:
            assert d.battery_soc <= max_soc_kwh + 1e-6

    def test_grid_capped_by_limit(self) -> None:
        inputs = ProblemInputs(
            environment_id=1,
            horizon_hours=1,
            pv_forecast_p50=[0.0],
            demand_forecast=[200.0],
            assets=[],
            tariffs=TariffSchedule(import_prices=[0.1], export_prices=[0.05]),
            grid_limit_kw=50.0,
        )
        sol = solve_rule_based(inputs)
        assert sol.dispatch[0].grid_import_kw <= 50.0 + 1e-6

    def test_kpis_present(self) -> None:
        inputs = _make_inputs()
        sol = solve_rule_based(inputs)
        assert sol.kpis is not None
        assert sol.kpis.grid_import_kwh >= 0.0


class TestRuleBasedAlgorithmClass:
    def test_name_property(self) -> None:
        algo = RuleBasedAlgorithm()
        assert algo.name == "rule_based"

    def test_metadata_keys(self) -> None:
        algo = RuleBasedAlgorithm()
        meta = algo.metadata()
        assert "description" in meta
        assert "supports_battery" in meta
        assert meta["supports_battery"] is True
        assert meta["requires_scipy"] is False

    def test_solve_via_class(self) -> None:
        algo = RuleBasedAlgorithm()
        inputs = _make_inputs(horizon=4)
        sol = algo.solve(inputs)
        assert sol.status == "optimal"
        assert len(sol.dispatch) == 4
