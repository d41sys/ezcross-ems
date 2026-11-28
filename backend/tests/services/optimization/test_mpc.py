"""Tests for the MPC optimization algorithm (Phase C.5)."""

from app.services.optimization.algorithms.mpc import (
    _MPC_CONTROL_STEP,
    _MPC_PREDICTION_WINDOW,
    MPCAlgorithm,
    solve_mpc,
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
) -> ProblemInputs:
    pv = pv or [0.0] * horizon
    demand = demand or [2.0] * horizon
    return ProblemInputs(
        environment_id=1,
        horizon_hours=horizon,
        pv_forecast_p50=pv,
        demand_forecast=demand,
        assets=assets or [],
        tariffs=TariffSchedule(
            import_prices=[0.15] * horizon,
            export_prices=[0.07] * horizon,
        ),
    )


def _battery(cap_kw: float = 10.0, cap_kwh: float = 20.0) -> AssetSpec:
    return AssetSpec(
        asset_id=88,
        asset_type="BATTERY",
        capacity_kw=cap_kw,
        capacity_kwh=cap_kwh,
        soc_min=0.1,
        soc_max=0.9,
        charge_efficiency=0.95,
        discharge_efficiency=0.95,
    )


class TestMPCBasic:
    def test_dispatch_length_equals_horizon(self) -> None:
        inputs = _make_inputs(horizon=24)
        sol = solve_mpc(inputs)
        assert len(sol.dispatch) == 24

    def test_hour_indices_sequential(self) -> None:
        inputs = _make_inputs(horizon=12)
        sol = solve_mpc(inputs)
        assert [d.hour for d in sol.dispatch] == list(range(12))

    def test_status_is_valid(self) -> None:
        inputs = _make_inputs(horizon=8)
        sol = solve_mpc(inputs)
        assert sol.status in ("optimal", "infeasible", "feasible", "error", "fallback")

    def test_algorithm_name(self) -> None:
        inputs = _make_inputs(horizon=4)
        sol = solve_mpc(inputs)
        assert sol.algorithm == "mpc"

    def test_metadata_windows_solved(self) -> None:
        inputs = _make_inputs(horizon=24)
        sol = solve_mpc(inputs)
        assert "windows_solved" in sol.metadata
        assert sol.metadata["windows_solved"] >= 1

    def test_windows_solved_count(self) -> None:
        """With horizon=24, step=4 → ceil(24/4) = 6 windows."""
        inputs = _make_inputs(horizon=24)
        sol = solve_mpc(inputs)
        expected = 24 // _MPC_CONTROL_STEP
        assert sol.metadata["windows_solved"] == expected

    def test_no_negative_dispatch_values(self) -> None:
        inputs = _make_inputs(horizon=8, pv=[5.0] * 8, demand=[3.0] * 8)
        sol = solve_mpc(inputs)
        for d in sol.dispatch:
            assert d.grid_import_kw >= -1e-6
            assert d.grid_export_kw >= -1e-6
            assert d.battery_charge_kw >= -1e-6
            assert d.battery_discharge_kw >= -1e-6

    def test_kpis_computed(self) -> None:
        inputs = _make_inputs(horizon=8)
        sol = solve_mpc(inputs)
        assert sol.kpis is not None
        assert sol.kpis.grid_import_kwh >= 0.0


class TestMPCWithBattery:
    def test_dispatch_with_battery(self) -> None:
        bat = _battery()
        inputs = _make_inputs(
            horizon=12, pv=[6.0] * 12, demand=[4.0] * 12, assets=[bat]
        )
        sol = solve_mpc(inputs)
        assert len(sol.dispatch) == 12

    def test_non_standard_horizon(self) -> None:
        """Horizon of 10 hours (not a multiple of control step)."""
        inputs = _make_inputs(horizon=10)
        sol = solve_mpc(inputs)
        assert len(sol.dispatch) == 10


class TestMPCAlgorithmClass:
    def test_name_property(self) -> None:
        assert MPCAlgorithm().name == "mpc"

    def test_metadata_keys(self) -> None:
        meta = MPCAlgorithm().metadata()
        assert "description" in meta
        assert meta["prediction_window_h"] == _MPC_PREDICTION_WINDOW
        assert meta["control_step_h"] == _MPC_CONTROL_STEP
        assert meta["requires_scipy"] is True

    def test_solve_via_class(self) -> None:
        algo = MPCAlgorithm()
        inputs = _make_inputs(horizon=8)
        sol = algo.solve(inputs)
        assert len(sol.dispatch) == 8
