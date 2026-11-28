"""Tests for QMIX multi-agent RL algorithm (Phase 3)."""

from __future__ import annotations

from app.services.optimization.algorithms.qmix import (
    QMIXAlgorithm,
    solve_qmix,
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
    return ProblemInputs(
        environment_id=1,
        horizon_hours=horizon,
        pv_forecast_p50=pv,
        demand_forecast=demand,
        assets=assets or [],
        tariffs=TariffSchedule(
            import_prices=import_prices,
            export_prices=[p * 0.5 for p in import_prices],
        ),
    )


class TestQMIXMain:
    """Test solve_qmain path (greedy heuristic, torch available)."""

    def test_returns_valid_solution(self) -> None:
        inputs = _make_inputs(horizon=6)
        sol = solve_qmix(inputs)
        assert sol.status in ("optimal", "feasible")
        assert "qmix" in sol.algorithm
        assert len(sol.dispatch) == 6

    def test_dispatch_length_matches_horizon(self) -> None:
        horizon = 12
        inputs = _make_inputs(horizon=horizon)
        sol = solve_qmix(inputs)
        assert len(sol.dispatch) == horizon

    def test_solve_time_is_positive(self) -> None:
        inputs = _make_inputs(horizon=4)
        sol = solve_qmix(inputs)
        assert sol.solve_time_s >= 0.0

    def test_metadata_has_coordination_flag(self) -> None:
        inputs = _make_inputs(horizon=6)
        sol = solve_qmix(inputs)
        assert "qmix" in sol.algorithm
        assert sol.metadata.get("coordination_enabled") is True

    def test_grid_import_when_excess_demand(self) -> None:
        inputs = _make_inputs(horizon=3, demand=[10.0, 10.0, 10.0])
        sol = solve_qmix(inputs)
        for d in sol.dispatch:
            assert d.grid_import_kw > 0.0

    def test_kpis_are_valid(self) -> None:
        inputs = _make_inputs(horizon=24)
        sol = solve_qmix(inputs)
        assert sol.kpis.total_cost_eur >= 0.0
        assert 0.0 <= sol.kpis.self_consumption_pct <= 100.0
        assert 0.0 <= sol.kpis.self_sufficiency_pct <= 100.0

    def test_horizon_8760_does_not_crash(self) -> None:
        """Ensure 8760-hour scenario does not hit index-out-of-range."""
        horizon = 8760
        inputs = _make_inputs(
            horizon=horizon,
            import_prices=[0.1 + 0.01 * (h % 24) for h in range(horizon)],
        )
        sol = solve_qmix(inputs)
        assert len(sol.dispatch) == horizon

    def test_cost_reflects_prices(self) -> None:
        """High import prices should yield higher cost than low prices."""
        low = _make_inputs(horizon=4, import_prices=[0.10] * 4)
        high = _make_inputs(horizon=4, import_prices=[0.50] * 4)
        sol_low = solve_qmix(low)
        sol_high = solve_qmix(high)
        assert sol_high.kpis.total_cost_eur >= sol_low.kpis.total_cost_eur


class TestQMIXFallback:
    """Test QMIX fallback to rule-based when PyTorch is unavailable."""

    def _call_fallback(self, inputs: ProblemInputs):
        from app.services.optimization.algorithms.qmix import _fallback_rule_based

        return _fallback_rule_based(inputs)

    def test_returns_feasible_solution(self) -> None:
        inputs = _make_inputs(horizon=6)
        sol = self._call_fallback(inputs)
        assert sol.status in ("optimal", "feasible", "fallback")
        assert "qmix" in sol.algorithm
        assert len(sol.dispatch) == 6

    def test_metadata_notes_fallback(self) -> None:
        inputs = _make_inputs(horizon=6)
        sol = self._call_fallback(inputs)
        assert "qmix" in sol.algorithm
        assert "note" in sol.metadata


class TestQMIXAlgorithm:
    """Test QMIXAlgorithm registry wrapper."""

    def test_name_property(self) -> None:
        algo = QMIXAlgorithm()
        assert algo.name == "qmix"

    def test_solve_returns_solution(self) -> None:
        algo = QMIXAlgorithm()
        inputs = _make_inputs(horizon=6)
        sol = algo.solve(inputs)
        assert sol.algorithm is not None

    def test_metadata_returns_dict(self) -> None:
        algo = QMIXAlgorithm()
        meta = algo.metadata()
        assert isinstance(meta, dict)
        assert meta.get("multi_agent") is True
