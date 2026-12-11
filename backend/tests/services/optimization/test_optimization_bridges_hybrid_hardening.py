"""Comprehensive hardening tests for optimization bridges, registry, and hybrid MILP.

Covers:
  1. backend/app/services/optimization/district_bridge.py
  2. backend/app/services/optimization/network_bridge.py
  3. backend/app/services/optimization/registry.py
  4. backend/app/services/optimization/hybrid/warmstart_predictor.py
  5. backend/app/services/optimization/hybrid/hybrid_milp.py
"""

from __future__ import annotations

import copy
import enum
import math
import pickle
import sys
import threading
import types
import warnings
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from app.services.optimization.district_bridge import (
    _series,
    build_district,
    run_district_optimization,
)
from app.services.optimization.hybrid.hybrid_milp import (
    HybridMILPOptimizer,
    _validate_warmstart_schedule,
)
from app.services.optimization.hybrid.warmstart_predictor import (
    DEFAULT_MODEL_DIR,
    XGBoostWarmStart,
    get_warmstart_predictor,
)
from app.services.optimization.network_bridge import (
    build_network,
    run_network_optimization,
)
from app.services.optimization.registry import (
    AlgorithmRegistry,
    OptimizationAlgorithm,
)
from app.services.optimization.schemas import ProblemInputs, Solution

# ── Shared fixtures & picklable model stubs ───────────────────────────────────


class _ConstantModel:
    """Picklable deterministic ML stub for warm-start predictor tests."""

    def __init__(self, values: list[float]) -> None:
        self._values = values

    def predict(self, features: np.ndarray[Any, Any]) -> np.ndarray[Any, Any]:
        return np.array(self._values, dtype=np.float64)


class _BrokenModelNoPredict:
    """Picklable object without a predict method."""

    pass


class _StubAlgorithm(OptimizationAlgorithm):
    """Minimal OptimizationAlgorithm stub for registry tests."""

    def __init__(
        self,
        algo_name: Any,
        meta: Any | None = None,
    ) -> None:
        self._name = algo_name
        self._meta: Any = (
            {"description": f"Stub {algo_name}", "tags": ["v1"]}
            if meta is None
            else meta
        )

    @property
    def name(self) -> str:
        return self._name  # type: ignore[no-any-return]

    def solve(self, inputs: ProblemInputs) -> Solution:  # pragma: no cover
        raise NotImplementedError

    def metadata(self) -> dict[str, Any]:
        return self._meta  # type: ignore[no-any-return]


def _sample_battery(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "capacity_kwh": 10.0,
        "max_charge_kw": 5.0,
        "max_discharge_kw": 5.0,
        "charge_efficiency": 0.95,
        "discharge_efficiency": 0.95,
        "soc_min": 0.1,
        "soc_max": 0.9,
        "soc_initial": 0.5,
        "max_cycles_per_day": 1.0,
    }
    base.update(overrides)
    return base


def _sample_buildings(horizon: int = 4) -> list[dict[str, Any]]:
    return [
        {
            "name": "house-1",
            "demand": [2.0] * horizon,
            "pv": [0.0, 1.5, 3.0, 0.5][:horizon] + [0.0] * max(0, horizon - 4),
            "battery": _sample_battery(),
        },
        {
            "name": "house-2",
            "demand": [1.0] * horizon,
            "pv": [0.0] * horizon,
            "battery": None,
        },
    ]


def _sample_districts(horizon: int = 4) -> list[dict[str, Any]]:
    return [
        {
            "name": "lec-a",
            "transformer_limit_kw": 25.0,
            "building_inputs": _sample_buildings(horizon),
        },
        {
            "name": "lec-b",
            "transformer_limit_kw": 20.0,
            "grid_limit_kw": 35.0,
            "building_inputs": [
                {
                    "name": "house-3",
                    "demand": [1.5] * horizon,
                    "pv": [0.0] * horizon,
                    "battery": {"capacity_kwh": 0.0},
                }
            ],
        },
    ]


# ── Fake PuLP module for deterministic MILP refinement branch testing ─────────


class _FakeLpSolveStatus(enum.Enum):
    Optimal = 1
    GapLimit = 2
    TimeLimit = 3
    Infeasible = -1
    Unbounded = -2


class _FakeVar:
    def __init__(self, name: str, val: Any = 0.0) -> None:
        self.name = name
        self.val = val
        self.initial_value: Any = None

    def setInitialValue(self, value: float) -> None:
        self.initial_value = value

    def __mul__(self, other: Any) -> float:
        return 0.0

    def __rmul__(self, other: Any) -> float:
        return 0.0

    def __add__(self, other: Any) -> float:
        return 0.0

    def __radd__(self, other: Any) -> float:
        return 0.0

    def __sub__(self, other: Any) -> float:
        return 0.0

    def __rsub__(self, other: Any) -> float:
        return 0.0

    def __truediv__(self, other: Any) -> float:
        return 0.0

    def __le__(self, other: Any) -> tuple[str, str, Any]:
        return (self.name, "<=", other)

    def __eq__(self, other: Any) -> tuple[str, str, Any]:  # type: ignore[override]
        return (self.name, "==", other)


def _make_fake_pulp(
    *,
    status: _FakeLpSolveStatus = _FakeLpSolveStatus.Optimal,
    charge_vals: list[Any] | None = None,
    discharge_vals: list[Any] | None = None,
    soc_vals: list[Any] | None = None,
    objective_val: Any = 1.25,
) -> tuple[types.ModuleType, dict[str, Any]]:
    """Build a lightweight fake ``pulp`` module for deterministic testing."""
    recorded: dict[str, Any] = {"constraints": [], "vars": {}}

    class _FakeSolveResult:
        def __init__(self, st: _FakeLpSolveStatus) -> None:
            self.status = st

    class _FakeLpProblem:
        def __init__(self, name: str, sense: int) -> None:
            self.name = name
            self.sense = sense
            self.objective = _FakeVar("objective", objective_val)

        def add_variable(
            self,
            name: str,
            lowBound: float | None = None,
            upBound: float | None = None,
            cat: str = "Continuous",
        ) -> _FakeVar:
            val: Any = 0.0
            if name.startswith("charge_") and charge_vals is not None:
                val = charge_vals[int(name.split("_")[1])]
            elif name.startswith("discharge_") and discharge_vals is not None:
                val = discharge_vals[int(name.split("_")[1])]
            elif name.startswith("soc_") and soc_vals is not None:
                val = soc_vals[int(name.split("_")[1])]
            var = _FakeVar(name, val)
            recorded["vars"][name] = var
            return var

        def __iadd__(self, other: Any) -> _FakeLpProblem:
            recorded["constraints"].append(other)
            return self

        def solve(self, solver: Any) -> _FakeSolveResult:
            recorded["solver"] = solver
            return _FakeSolveResult(status)

    class _FakeCoinCmd:
        def __init__(self, timeLimit: float, msg: bool, warmStart: bool) -> None:
            self.time_limit = timeLimit
            self.msg = msg
            self.warm_start = warmStart

    mod = types.ModuleType("pulp")
    mod.LpProblem = _FakeLpProblem  # type: ignore[attr-defined]
    mod.LpMinimize = 1  # type: ignore[attr-defined]
    mod.LpBinary = "Binary"  # type: ignore[attr-defined]
    mod.LpSolveStatus = _FakeLpSolveStatus  # type: ignore[attr-defined]
    mod.COIN_CMD = _FakeCoinCmd  # type: ignore[attr-defined]
    mod.lpSum = lambda items: _FakeVar("objective", objective_val)  # type: ignore[attr-defined]
    mod.value = lambda obj: obj.val if isinstance(obj, _FakeVar) else obj  # type: ignore[attr-defined]
    return mod, recorded


# ═══════════════════════════════════════════════════════════════════════════════
# 1. district_bridge.py hardening tests
# ═══════════════════════════════════════════════════════════════════════════════


class TestDistrictBridgeHardening:
    def test_series_valid_and_rejects_bad_inputs(self) -> None:
        ts = _series("price", [-0.05, 0.0, 0.25], unit="EUR/kWh", cadence_minutes=15)
        assert ts.values == (-0.05, 0.0, 0.25)
        assert ts.cadence_minutes == 15

        ts_np = _series("demand", np.array([1.0, 2.0]), unit="kW")  # type: ignore[arg-type]
        assert ts_np.values == (1.0, 2.0)

        with pytest.raises(ValueError, match="kind"):
            _series("", [1.0], unit="kW")
        with pytest.raises(ValueError, match="control"):
            _series("price\x00bad", [1.0], unit="kW")
        with pytest.raises(ValueError, match="unit"):
            _series("price", [1.0], unit="   ")
        with pytest.raises(ValueError, match="cadence_minutes"):
            _series("price", [1.0], unit="kW", cadence_minutes=True)
        with pytest.raises(ValueError, match="cadence_minutes"):
            _series("price", [1.0], unit="kW", cadence_minutes=0)
        with pytest.raises(ValueError, match="at least 1"):
            _series("price", [], unit="kW")
        with pytest.raises(ValueError, match="1-D"):
            _series("price", np.zeros((2, 2)), unit="kW")  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="1-D numeric sequence"):
            _series("price", "123", unit="kW")  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="1-D numeric sequence"):
            _series("price", 42, unit="kW")  # type: ignore[arg-type]

    def test_build_district_valid_and_no_caller_mutation(self) -> None:
        raw = _sample_buildings(horizon=4)
        snapshot = copy.deepcopy(raw)
        district = build_district(
            name="lec-valid",
            building_inputs=raw,
            grid_limit_kw=50.0,
            transformer_limit_kw=None,
            horizon_hours=4,
        )
        assert district.name == "lec-valid"
        assert district.n_buildings == 2
        assert district.transformer_limit_kw is None
        assert district.buildings[0].pv_generation is not None
        assert district.buildings[1].pv_generation is None
        assert raw == snapshot

    @pytest.mark.parametrize(
        "bad_name",
        ["", "   ", "lec\x00bad", "lec\nbad", "lec\x7fbad", 123, None],
    )
    def test_build_district_rejects_invalid_name(self, bad_name: Any) -> None:
        with pytest.raises(ValueError):
            build_district(
                name=bad_name,
                building_inputs=_sample_buildings(4),
                grid_limit_kw=50.0,
                transformer_limit_kw=30.0,
                horizon_hours=4,
            )

    @pytest.mark.parametrize("bad_horizon", [0, -4, True, False, 4.0, "4"])
    def test_build_district_rejects_invalid_horizon(self, bad_horizon: Any) -> None:
        with pytest.raises(ValueError, match="horizon_hours"):
            build_district(
                name="lec",
                building_inputs=_sample_buildings(4),
                grid_limit_kw=50.0,
                transformer_limit_kw=30.0,
                horizon_hours=bad_horizon,
            )

    @pytest.mark.parametrize(
        "bad_limit",
        [0.0, -10.0, math.nan, math.inf, -math.inf, True, False, "50"],
    )
    def test_build_district_rejects_invalid_grid_and_transformer_limits(
        self, bad_limit: Any
    ) -> None:
        with pytest.raises(ValueError, match="grid_limit_kw"):
            build_district(
                name="lec",
                building_inputs=_sample_buildings(4),
                grid_limit_kw=bad_limit,
                transformer_limit_kw=30.0,
                horizon_hours=4,
            )
        with pytest.raises(ValueError, match="transformer_limit_kw"):
            build_district(
                name="lec",
                building_inputs=_sample_buildings(4),
                grid_limit_kw=50.0,
                transformer_limit_kw=bad_limit,
                horizon_hours=4,
            )

    def test_build_district_rejects_bad_building_topology_and_series(self) -> None:
        with pytest.raises(ValueError, match="at least one building"):
            build_district(
                name="lec",
                building_inputs=[],
                grid_limit_kw=50.0,
                transformer_limit_kw=30.0,
                horizon_hours=4,
            )
        with pytest.raises(ValueError, match="non-empty sequence"):
            build_district(
                name="lec",
                building_inputs={"name": "h1"},  # type: ignore[arg-type]
                grid_limit_kw=50.0,
                transformer_limit_kw=30.0,
                horizon_hours=4,
            )
        with pytest.raises(ValueError, match="must be a mapping"):
            build_district(
                name="lec",
                building_inputs=["not-a-dict"],  # type: ignore[list-item]
                grid_limit_kw=50.0,
                transformer_limit_kw=30.0,
                horizon_hours=4,
            )
        with pytest.raises(ValueError, match="missing required key"):
            build_district(
                name="lec",
                building_inputs=[{"name": "h1", "demand": [1.0] * 4}],
                grid_limit_kw=50.0,
                transformer_limit_kw=30.0,
                horizon_hours=4,
            )
        # Mismatched length
        short = _sample_buildings(4)
        short[0]["demand"] = [1.0, 2.0]
        with pytest.raises(ValueError, match="length must equal 4"):
            build_district(
                name="lec",
                building_inputs=short,
                grid_limit_kw=50.0,
                transformer_limit_kw=30.0,
                horizon_hours=4,
            )
        # Negative demand / PV, NaN, Inf, bool
        for field in ("demand", "pv"):
            for bad_val in (-0.1, math.nan, math.inf, True):
                blds = _sample_buildings(4)
                blds[0][field] = [1.0, bad_val, 1.0, 1.0]
                with pytest.raises(ValueError):
                    build_district(
                        name="lec",
                        building_inputs=blds,
                        grid_limit_kw=50.0,
                        transformer_limit_kw=30.0,
                        horizon_hours=4,
                    )

    def test_duplicate_building_names_get_unique_engine_names_and_solve(
        self,
    ) -> None:
        # Building.name is not unique in the DB; the engine keys state by name,
        # so the bridge must disambiguate rather than reject or collide.
        dup = _sample_buildings(4)
        dup[1]["name"] = "house-1"
        dup.append({**_sample_buildings(4)[1], "name": "house-1#2"})
        district = build_district(
            name="lec",
            building_inputs=dup,
            grid_limit_kw=50.0,
            transformer_limit_kw=30.0,
            horizon_hours=4,
        )
        assert [b.name for b in district.buildings] == [
            "house-1",
            "house-1#2",
            "house-1#2#2",
        ]
        solution = run_district_optimization(
            name="lec",
            building_inputs=dup,
            grid_limit_kw=50.0,
            transformer_limit_kw=30.0,
            horizon_hours=4,
            import_prices=[0.2] * 4,
            export_prices=[0.05] * 4,
            algorithm="district_milp",
        )
        assert solution.algorithm == "district_milp"

    def test_build_district_battery_validation(self) -> None:
        # Zero capacity cleanly yields no battery
        blds_zero = _sample_buildings(4)
        blds_zero[0]["battery"] = {"capacity_kwh": 0.0}
        d = build_district(
            name="lec",
            building_inputs=blds_zero,
            grid_limit_kw=50.0,
            transformer_limit_kw=30.0,
            horizon_hours=4,
        )
        assert d.buildings[0].battery is None

        bad_batteries: list[Any] = [
            "invalid",
            {"capacity_kwh": -5.0},
            {"capacity_kwh": math.nan},
            {"capacity_kwh": True},
            {"capacity_kwh": 10.0, "max_charge_kw": 5.0},  # missing max_discharge_kw
            _sample_battery(max_charge_kw=0.0),
            _sample_battery(max_discharge_kw=-1.0),
            _sample_battery(charge_efficiency=0.0),
            _sample_battery(discharge_efficiency=1.2),
            _sample_battery(soc_min=0.8, soc_max=0.2, soc_initial=0.5),
            _sample_battery(soc_min=0.2, soc_max=0.8, soc_initial=0.9),
            _sample_battery(soc_min=-0.1),
            _sample_battery(soc_max=1.5),
            _sample_battery(max_cycles_per_day=0.0),
        ]
        for bad_bat in bad_batteries:
            blds = _sample_buildings(4)
            blds[0]["battery"] = bad_bat
            with pytest.raises(ValueError):
                build_district(
                    name="lec",
                    building_inputs=blds,
                    grid_limit_kw=50.0,
                    transformer_limit_kw=30.0,
                    horizon_hours=4,
                )

    def test_run_district_optimization_hardening(self) -> None:
        # Negative EU spot prices + prices longer than horizon are valid
        sol = run_district_optimization(
            name="lec-neg-price",
            building_inputs=_sample_buildings(4),
            grid_limit_kw=50.0,
            transformer_limit_kw=30.0,
            horizon_hours=4,
            import_prices=[-0.05, 0.10, 0.25, 0.15, 0.20],
            export_prices=[-0.02, 0.05, 0.05, 0.05, 0.05],
            algorithm="rule_based",
        )
        assert len(sol.dispatch) == 4

        # Malformed algorithm IDs
        for bad_algo in ("", "  ", "bad algo", "..bad", "bad.", "bad\x00id", 42):
            with pytest.raises(ValueError):
                run_district_optimization(
                    name="lec",
                    building_inputs=_sample_buildings(4),
                    grid_limit_kw=50.0,
                    transformer_limit_kw=30.0,
                    horizon_hours=4,
                    import_prices=[0.1] * 4,
                    export_prices=[0.05] * 4,
                    algorithm=bad_algo,  # type: ignore[arg-type]
                )

        # Short / non-finite / bool prices
        for bad_prices in (
            [0.1, 0.2],
            [0.1, math.nan, 0.1, 0.1],
            [0.1, math.inf, 0.1, 0.1],
            [True, 0.1, 0.1, 0.1],
        ):
            with pytest.raises(ValueError):
                run_district_optimization(
                    name="lec",
                    building_inputs=_sample_buildings(4),
                    grid_limit_kw=50.0,
                    transformer_limit_kw=30.0,
                    horizon_hours=4,
                    import_prices=bad_prices,
                    export_prices=[0.05] * 4,
                    algorithm="rule_based",
                )
            with pytest.raises(ValueError):
                run_district_optimization(
                    name="lec",
                    building_inputs=_sample_buildings(4),
                    grid_limit_kw=50.0,
                    transformer_limit_kw=30.0,
                    horizon_hours=4,
                    import_prices=[0.1] * 4,
                    export_prices=bad_prices,
                    algorithm="rule_based",
                )

        # Overflow on aggregate demand / PV summation
        overflow_demand = [
            {"name": "b1", "demand": [1e308, 1.0], "pv": [0.0, 0.0], "battery": None},
            {"name": "b2", "demand": [1e308, 1.0], "pv": [0.0, 0.0], "battery": None},
        ]
        with pytest.raises(ValueError, match="Aggregate demand"):
            run_district_optimization(
                name="lec-ovf",
                building_inputs=overflow_demand,
                grid_limit_kw=50.0,
                transformer_limit_kw=30.0,
                horizon_hours=2,
                import_prices=[0.1, 0.1],
                export_prices=[0.05, 0.05],
                algorithm="rule_based",
            )
        overflow_pv = [
            {"name": "b1", "demand": [1.0, 1.0], "pv": [1e308, 0.0], "battery": None},
            {"name": "b2", "demand": [1.0, 1.0], "pv": [1e308, 0.0], "battery": None},
        ]
        with pytest.raises(ValueError, match="Aggregate PV"):
            run_district_optimization(
                name="lec-ovf-pv",
                building_inputs=overflow_pv,
                grid_limit_kw=50.0,
                transformer_limit_kw=30.0,
                horizon_hours=2,
                import_prices=[0.1, 0.1],
                export_prices=[0.05, 0.05],
                algorithm="rule_based",
            )


# ═══════════════════════════════════════════════════════════════════════════════
# 2. network_bridge.py hardening tests
# ═══════════════════════════════════════════════════════════════════════════════


class TestNetworkBridgeHardening:
    def test_build_network_valid_and_no_caller_mutation(self) -> None:
        raw = _sample_districts(4)
        snapshot = copy.deepcopy(raw)
        net = build_network(
            name="substation-north",
            district_inputs=raw,
            substation_limit_kw=40.0,
            horizon_hours=4,
        )
        assert net.name == "substation-north"
        assert net.n_districts == 2
        assert net.districts[0].grid_limit_kw == 50.0
        assert net.districts[1].grid_limit_kw == 35.0
        assert net.districts[1].buildings[0].battery is None
        assert raw == snapshot

    def test_build_network_rejects_invalid_inputs_and_topologies(self) -> None:
        with pytest.raises(ValueError, match="name"):
            build_network(
                name="bad\x00net",
                district_inputs=_sample_districts(4),
                substation_limit_kw=40.0,
                horizon_hours=4,
            )
        with pytest.raises(ValueError, match="horizon_hours"):
            build_network(
                name="net",
                district_inputs=_sample_districts(4),
                substation_limit_kw=40.0,
                horizon_hours=True,
            )
        for bad_sub in (0.0, -10.0, math.nan, math.inf, True):
            with pytest.raises(ValueError, match="substation_limit_kw"):
                build_network(
                    name="net",
                    district_inputs=_sample_districts(4),
                    substation_limit_kw=bad_sub,
                    horizon_hours=4,
                )
        with pytest.raises(ValueError, match="at least one district"):
            build_network(
                name="net",
                district_inputs=[],
                substation_limit_kw=40.0,
                horizon_hours=4,
            )
        with pytest.raises(ValueError, match="non-empty sequence"):
            build_network(
                name="net",
                district_inputs="not-a-list",  # type: ignore[arg-type]
                substation_limit_kw=40.0,
                horizon_hours=4,
            )
        with pytest.raises(ValueError, match="must be a mapping"):
            build_network(
                name="net",
                district_inputs=["bad"],  # type: ignore[list-item]
                substation_limit_kw=40.0,
                horizon_hours=4,
            )
        with pytest.raises(ValueError, match="missing required key"):
            build_network(
                name="net",
                district_inputs=[{"name": "d1", "transformer_limit_kw": 20.0}],
                substation_limit_kw=40.0,
                horizon_hours=4,
            )
        # Invalid transformer_limit_kw and optional grid_limit_kw
        bad_tf = _sample_districts(4)
        bad_tf[0]["transformer_limit_kw"] = math.nan
        with pytest.raises(ValueError, match="transformer_limit_kw"):
            build_network(
                name="net",
                district_inputs=bad_tf,
                substation_limit_kw=40.0,
                horizon_hours=4,
            )
        bad_gl = _sample_districts(4)
        bad_gl[1]["grid_limit_kw"] = -5.0
        with pytest.raises(ValueError, match="grid_limit_kw"):
            build_network(
                name="net",
                district_inputs=bad_gl,
                substation_limit_kw=40.0,
                horizon_hours=4,
            )

    def test_duplicate_district_names_get_unique_engine_names_and_solve(
        self,
    ) -> None:
        dup = _sample_districts(4)
        dup[1]["name"] = "lec-a"
        net = build_network(
            name="net",
            district_inputs=dup,
            substation_limit_kw=40.0,
            horizon_hours=4,
        )
        assert [d.name for d in net.districts] == ["lec-a", "lec-a#2"]
        solution = run_network_optimization(
            name="net",
            district_inputs=dup,
            substation_limit_kw=40.0,
            horizon_hours=4,
            import_prices=[0.2] * 4,
            export_prices=[0.05] * 4,
        )
        assert solution.algorithm == "network_milp"

    def test_run_network_optimization_valid_and_rejects_bad_prices(self) -> None:
        sol = run_network_optimization(
            name="net-run",
            district_inputs=_sample_districts(4),
            substation_limit_kw=40.0,
            horizon_hours=4,
            import_prices=[-0.02, 0.20, 0.30, 0.15, 0.10],
            export_prices=[0.05, 0.05, 0.05, 0.05, 0.05],
        )
        assert len(sol.dispatch) == 4

        with pytest.raises(ValueError, match="import_prices"):
            run_network_optimization(
                name="net-run",
                district_inputs=_sample_districts(4),
                substation_limit_kw=40.0,
                horizon_hours=4,
                import_prices=[0.2, math.nan, 0.2, 0.2],
                export_prices=[0.05] * 4,
            )
        with pytest.raises(ValueError, match="export_prices"):
            run_network_optimization(
                name="net-run",
                district_inputs=_sample_districts(4),
                substation_limit_kw=40.0,
                horizon_hours=4,
                import_prices=[0.2] * 4,
                export_prices=[0.05, True, 0.05, 0.05],
            )
        with pytest.raises(ValueError, match="at least 4"):
            run_network_optimization(
                name="net-run",
                district_inputs=_sample_districts(4),
                substation_limit_kw=40.0,
                horizon_hours=4,
                import_prices=[0.2, 0.2],
                export_prices=[0.05] * 4,
            )


# ═══════════════════════════════════════════════════════════════════════════════
# 3. registry.py hardening tests
# ═══════════════════════════════════════════════════════════════════════════════


class TestAlgorithmRegistryHardening:
    def test_register_rejects_invalid_object_and_malformed_names(self) -> None:
        reg = AlgorithmRegistry()
        with pytest.raises(ValueError, match="OptimizationAlgorithm"):
            reg.register("not-an-algo")  # type: ignore[arg-type]

        for bad_name in (
            "",
            "   ",
            "bad name",
            "bad\x00name",
            "bad\nname",
            ".leadingdot",
            "-leadingdash",
            "a" * 129,
            123,
            None,
        ):
            with pytest.raises(ValueError):
                reg.register(_StubAlgorithm(bad_name))

    def test_get_and_deregister_validation_and_behavior(self) -> None:
        reg = AlgorithmRegistry()
        algo = _StubAlgorithm("custom_v1.2-rc")
        reg.register(algo)
        with pytest.raises(ValueError, match="already registered"):
            reg.register(_StubAlgorithm("custom_v1.2-rc"))
        assert reg.get("custom_v1.2-rc") is algo

        with pytest.raises(ValueError):
            reg.get("bad\x00name")
        with pytest.raises(ValueError):
            reg.deregister("")
        with pytest.raises(KeyError, match="not found"):
            reg.deregister("missing_algo")

        removed = reg.deregister("custom_v1.2-rc")
        assert removed is algo
        with pytest.raises(KeyError, match="not found"):
            reg.get("custom_v1.2-rc")

    def test_list_all_prevents_name_spoofing_and_caller_mutation(self) -> None:
        internal_meta: dict[str, Any] = {
            "name": "Spoofed Display Name",
            "description": "Original",
            "nested": {"items": [1, 2, 3], "flag": True, "empty": None},
            "tuple_vals": (0.5, 1.5),
        }
        reg = AlgorithmRegistry()
        reg.register(_StubAlgorithm("real_id", meta=internal_meta))

        listed = reg.list_all()
        assert len(listed) == 1
        assert listed[0]["name"] == "real_id"

        # Mutate returned structure and verify internal metadata is untouched
        listed[0]["description"] = "Mutated"
        listed[0]["nested"]["items"].append(999)
        assert internal_meta["description"] == "Original"
        assert internal_meta["nested"]["items"] == [1, 2, 3]

    def test_list_all_rejects_malformed_and_non_finite_metadata(self) -> None:
        bad_metas: list[Any] = [
            "not-a-mapping",
            {"score": math.nan},
            {"score": math.inf},
            {"nested": {"bad": -math.inf}},
            {"items": [1.0, math.nan]},
            {"bad\x00key": 1},
            {"": 1},
            {123: "non-string-key"},
        ]
        for idx, meta in enumerate(bad_metas):
            reg = AlgorithmRegistry()
            reg.register(_StubAlgorithm(f"algo_{idx}", meta=meta))
            with pytest.raises(ValueError):
                reg.list_all()

    def test_auto_discover_skips_import_errors_non_algos_and_bad_names(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import pkgutil

        reg = AlgorithmRegistry()
        fake_infos = [
            pkgutil.ModuleInfo(None, "mod_import_err", False),  # type: ignore[arg-type]
            pkgutil.ModuleInfo(None, "mod_no_attr", False),  # type: ignore[arg-type]
            pkgutil.ModuleInfo(None, "mod_bad_name", False),  # type: ignore[arg-type]
            pkgutil.ModuleInfo(None, "mod_valid", False),  # type: ignore[arg-type]
        ]
        valid_algo = _StubAlgorithm("discovered_algo")
        bad_name_algo = _StubAlgorithm("invalid\x00algo")

        mod_no_attr = types.ModuleType("mod_no_attr")
        mod_bad_name = types.ModuleType("mod_bad_name")
        mod_bad_name._ALGORITHM = bad_name_algo  # type: ignore[attr-defined]
        mod_valid = types.ModuleType("mod_valid")
        mod_valid._ALGORITHM = valid_algo  # type: ignore[attr-defined]

        def _fake_import(name: str) -> types.ModuleType:
            if name.endswith("mod_import_err"):
                raise ImportError("missing optional dep")
            if name.endswith("mod_no_attr"):
                return mod_no_attr
            if name.endswith("mod_bad_name"):
                return mod_bad_name
            return mod_valid

        monkeypatch.setattr(pkgutil, "iter_modules", lambda _path: fake_infos)
        monkeypatch.setattr("importlib.import_module", _fake_import)

        reg.auto_discover()
        # Second call on the same registry must remain idempotent
        reg.auto_discover()
        assert [e["name"] for e in reg.list_all()] == ["discovered_algo"]

    def test_registry_concurrent_access_safety(self) -> None:
        reg = AlgorithmRegistry()
        errors: list[Exception] = []

        def _worker(idx: int) -> None:
            try:
                reg.register(_StubAlgorithm(f"thread_algo_{idx}"))
                _ = reg.list_all()
                assert reg.get(f"thread_algo_{idx}").name == f"thread_algo_{idx}"
            except Exception as exc:  # pragma: no cover
                errors.append(exc)

        threads = [threading.Thread(target=_worker, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert not errors
        assert len(reg.list_all()) == 8


# ═══════════════════════════════════════════════════════════════════════════════
# 4. warmstart_predictor.py hardening tests
# ═══════════════════════════════════════════════════════════════════════════════


class TestWarmStartPredictorHardening:
    def test_init_model_dir_validation(self, tmp_path: Path) -> None:
        assert XGBoostWarmStart().model_dir == DEFAULT_MODEL_DIR
        assert XGBoostWarmStart(tmp_path).model_dir == tmp_path
        assert XGBoostWarmStart(str(tmp_path)).model_dir == tmp_path

        for bad_dir in ("", "   ", "models/\x00evil", "models/\nbad", 123, True):
            with pytest.raises(ValueError, match="model_dir"):
                XGBoostWarmStart(bad_dir)  # type: ignore[arg-type]

    def test_load_handles_missing_xgboost_missing_files_corrupt_and_valid(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # 1. Missing xgboost -> False
        monkeypatch.delitem(sys.modules, "xgboost", raising=False)
        predictor = XGBoostWarmStart(tmp_path)
        assert predictor.load() is False
        assert predictor._loaded is False

        # 2. Mock xgboost installed, but files missing -> False
        monkeypatch.setitem(sys.modules, "xgboost", types.ModuleType("xgboost"))
        assert predictor.load() is False

        # 3. Corrupted pickle -> atomic reset & False
        (tmp_path / "action_classifier.pkl").write_bytes(
            pickle.dumps(_ConstantModel([1, 2]))
        )
        (tmp_path / "charge_regressor.pkl").write_bytes(b"corrupt-bytes")
        (tmp_path / "discharge_regressor.pkl").write_bytes(
            pickle.dumps(_ConstantModel([2.0, 2.0]))
        )
        assert predictor.load() is False
        assert predictor.action_classifier is None
        assert predictor._loaded is False

        # 4. Pickled object without callable .predict -> atomic reset & False
        (tmp_path / "charge_regressor.pkl").write_bytes(
            pickle.dumps(_BrokenModelNoPredict())
        )
        assert predictor.load() is False
        assert predictor._loaded is False

        # 5. Valid models -> True
        (tmp_path / "charge_regressor.pkl").write_bytes(
            pickle.dumps(_ConstantModel([3.0, 3.0]))
        )
        assert predictor.load() is True
        assert predictor._loaded is True

        # Factory works with Path too
        loaded = get_warmstart_predictor(tmp_path)
        assert loaded._loaded is True

    def test_predict_actions_rejects_invalid_scalars_and_arrays(self) -> None:
        predictor = XGBoostWarmStart()
        prices = np.array([0.1, 0.2, 0.3])
        soc = np.array([0.5, 0.5, 0.5])
        pv = np.array([0.0, 1.0, 0.0])
        demand = np.array([2.0, 2.0, 2.0])

        # Invalid scalars
        with pytest.raises(ValueError, match="soc_min"):
            predictor.predict_actions(prices, soc, pv, demand, soc_min=-0.1)
        with pytest.raises(ValueError, match="soc_max"):
            predictor.predict_actions(prices, soc, pv, demand, soc_max=1.2)
        with pytest.raises(ValueError, match="soc_min"):
            predictor.predict_actions(prices, soc, pv, demand, soc_min=0.8, soc_max=0.2)
        with pytest.raises(ValueError, match="capacity_kwh"):
            predictor.predict_actions(prices, soc, pv, demand, capacity_kwh=0.0)
        with pytest.raises(ValueError, match="max_power_kw"):
            predictor.predict_actions(prices, soc, pv, demand, max_power_kw=-2.0)
        with pytest.raises(ValueError, match="capacity_kwh"):
            predictor.predict_actions(prices, soc, pv, demand, capacity_kwh=True)

        # Empty, mismatched, 2D, non-numeric, bool, NaN, Inf, negative pv/demand, bad soc
        for bad_prices in (
            np.array([]),
            np.array([[0.1, 0.2]]),
            np.array([True, False, True]),
            np.array([0.1, True, 0.3], dtype=object),
            np.array(["a", "b", "c"], dtype=object),
            np.array([0.1, np.nan, 0.3]),
            np.array([0.1, np.inf, 0.3]),
            [0.1, True, 0.3],
            "0.1",
            None,
            42,
        ):
            with pytest.raises(ValueError):
                predictor.predict_actions(bad_prices, soc, pv, demand)  # type: ignore[arg-type]

        # Accepts plain Python lists as well as numpy arrays
        list_sched = predictor.predict_actions(
            [0.10, 0.35], [0.5, 0.5], [0.0, 0.0], [2.0, 2.0]
        )
        assert len(list_sched) == 2

        # Rejects non-numeric string numpy array dtype
        with pytest.raises(ValueError, match="numeric values"):
            predictor.predict_actions(np.array(["a", "b", "c"]), soc, pv, demand)

        # Mismatched length
        with pytest.raises(ValueError, match="identical lengths"):
            predictor.predict_actions(prices[:2], soc, pv, demand)
        # Negative PV / demand and out-of-range SOC
        with pytest.raises(ValueError, match="pv"):
            predictor.predict_actions(prices, soc, np.array([-0.1, 0.0, 0.0]), demand)
        with pytest.raises(ValueError, match="demand"):
            predictor.predict_actions(prices, soc, pv, np.array([1.0, -1.0, 1.0]))
        with pytest.raises(ValueError, match="soc"):
            predictor.predict_actions(prices, np.array([0.5, 1.2, 0.5]), pv, demand)

    def test_rule_based_uniform_negative_and_zero_prices_idle_and_no_mutation(
        self,
    ) -> None:
        predictor = XGBoostWarmStart()
        for uniform_price in (-0.10, 0.0, 0.20):
            prices = np.array([uniform_price] * 4, dtype=np.float64)
            soc = np.array([0.5] * 4, dtype=np.float64)
            pv = np.zeros(4, dtype=np.float64)
            demand = np.ones(4, dtype=np.float64)
            prices_copy = prices.copy()
            soc_copy = soc.copy()

            schedule = predictor.predict_actions(prices, soc, pv, demand)
            assert all(s["action"] == "idle" for s in schedule)
            assert all(
                s["charge_kw"] == 0.0 and s["discharge_kw"] == 0.0 for s in schedule
            )
            np.testing.assert_array_equal(prices, prices_copy)
            np.testing.assert_array_equal(soc, soc_copy)

    def test_ml_prediction_clamping_zero_demand_warning_free_and_bad_predictions(
        self,
    ) -> None:
        predictor = XGBoostWarmStart()
        predictor._loaded = True
        # Actions: [charge, discharge, charge-at-max-soc, discharge-at-min-soc, charge-zero-power, discharge-zero-power, idle]
        predictor.action_classifier = _ConstantModel([1, 2, 1, 2, 1, 2, 0])
        predictor.charge_regressor = _ConstantModel(
            [99.0, 2.0, 4.0, 4.0, -5.0, 0.0, 3.0]
        )
        predictor.discharge_regressor = _ConstantModel(
            [2.0, 99.0, 4.0, 4.0, 0.0, -3.0, 3.0]
        )

        prices = np.array([0.1, 0.3, 0.1, 0.3, 0.1, 0.3, 0.2])
        soc = np.array([0.5, 0.5, 0.9, 0.1, 0.5, 0.5, 0.5])
        pv = np.array([1.0, 0.0, 2.0, 0.0, 1.0, 0.0, 0.0])
        demand = np.array(
            [0.0, 2.0, 0.0, 1.0, 0.0, 1.0, 0.0]
        )  # zeros test divide safety

        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            schedule = predictor.predict_actions(
                prices,
                soc,
                pv,
                demand,
                soc_min=0.1,
                soc_max=0.9,
                capacity_kwh=10.0,
                max_power_kw=5.0,
            )
        divide_warnings = [w for w in caught if issubclass(w.category, RuntimeWarning)]
        assert not divide_warnings

        # Hour 0: charge clamped by headroom (0.9 - 0.5)*10 = 4.0 kW (< max_power 5.0)
        assert schedule[0] == {
            "action": "charge",
            "charge_kw": 4.0,
            "discharge_kw": 0.0,
            "soc": 0.5,
        }
        # Hour 1: discharge clamped by headroom (0.5 - 0.1)*10 = 4.0 kW
        assert schedule[1] == {
            "action": "discharge",
            "charge_kw": 0.0,
            "discharge_kw": 4.0,
            "soc": 0.5,
        }
        # Hours 2-6 all cleanly idle with 0.0 power
        for h in range(2, 7):
            assert schedule[h]["action"] == "idle"
            assert schedule[h]["charge_kw"] == 0.0
            assert schedule[h]["discharge_kw"] == 0.0

        # Non-finite / wrong-length / out-of-range model outputs raise ValueError
        base_args = (prices[:3], soc[:3], pv[:3], demand[:3])
        predictor.action_classifier = _ConstantModel([1, 2])  # wrong length
        predictor.charge_regressor = _ConstantModel([1.0, 1.0, 1.0])
        predictor.discharge_regressor = _ConstantModel([1.0, 1.0, 1.0])
        with pytest.raises(ValueError, match="length must equal 3"):
            predictor.predict_actions(*base_args)

        predictor.action_classifier = _ConstantModel([0, 3, 1])  # invalid class 3
        with pytest.raises(ValueError, match="must be 0, 1, or 2"):
            predictor.predict_actions(*base_args)

        predictor.action_classifier = _ConstantModel([0, 1.5, 1])  # non-integer class
        with pytest.raises(ValueError, match="must be 0, 1, or 2"):
            predictor.predict_actions(*base_args)

        predictor.action_classifier = _ConstantModel([1, 1, 1])
        predictor.charge_regressor = _ConstantModel([1.0, math.nan, 1.0])
        with pytest.raises(ValueError, match="finite"):
            predictor.predict_actions(*base_args)

        predictor.charge_regressor = _ConstantModel([1.0, 1.0, 1.0])
        predictor.discharge_regressor = _ConstantModel([1.0, math.inf, 1.0])
        with pytest.raises(ValueError, match="finite"):
            predictor.predict_actions(*base_args)

        # Loaded flag set but missing regressor falls back safely to rule-based
        predictor.discharge_regressor = None
        fallback_schedule = predictor.predict_actions(*base_args)
        assert len(fallback_schedule) == 3


# ═══════════════════════════════════════════════════════════════════════════════
# 5. hybrid_milp.py hardening tests
# ═══════════════════════════════════════════════════════════════════════════════


class TestHybridMILPOptimizerHardening:
    def test_init_validation(self) -> None:
        for bad_time in (0.0, -5.0, math.nan, math.inf, True, "5"):
            with pytest.raises(ValueError, match="max_milp_time_s"):
                HybridMILPOptimizer(max_milp_time_s=bad_time)  # type: ignore[arg-type]
        for bad_iters in (0, -1, True, 2.5, "3"):
            with pytest.raises(ValueError, match="max_iterations"):
                HybridMILPOptimizer(max_iterations=bad_iters)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="model_dir"):
            HybridMILPOptimizer(warmstart_model_dir="bad/\x00dir")

    def test_optimize_input_validation_and_immutability(self) -> None:
        opt = HybridMILPOptimizer(max_milp_time_s=5.0, max_iterations=2)
        prices = [0.10, 0.30, 0.15, 0.25]
        pv = [0.0, 2.0, 4.0, 1.0]
        demand = [2.0, 2.0, 2.0, 2.0]
        prices_snap = list(prices)
        pv_snap = list(pv)
        demand_snap = list(demand)

        res = opt.optimize(prices, pv, demand, 10.0, 5.0)
        assert len(res["schedule"]) == 4
        assert prices == prices_snap
        assert pv == pv_snap
        assert demand == demand_snap

        # Also accepts 1-D numpy arrays cleanly
        res_np = opt.optimize(
            np.array(prices),  # type: ignore[arg-type]
            np.array(pv),  # type: ignore[arg-type]
            np.array(demand),  # type: ignore[arg-type]
            10.0,
            5.0,
        )
        assert len(res_np["schedule"]) == 4

        # Invalid battery & SOC & efficiency scalars
        bad_kwargs_list: list[dict[str, Any]] = [
            {"battery_capacity_kwh": 0.0},
            {"battery_capacity_kwh": math.nan},
            {"battery_capacity_kwh": True},
            {"battery_power_kw": 0.0},
            {"battery_power_kw": -3.0},
            {"battery_power_kw": math.inf},
            {"soc_min": -0.1},
            {"soc_max": 1.1},
            {"soc_min": 0.8, "soc_max": 0.2, "soc_initial": 0.5},
            {"soc_min": 0.2, "soc_max": 0.8, "soc_initial": 0.9},
            {"efficiency": 0.0},
            {"efficiency": -0.5},
            {"efficiency": 1.2},
            {"efficiency": math.nan},
        ]
        for bad_kw in bad_kwargs_list:
            kw: dict[str, Any] = {
                "prices": prices,
                "pv_forecast": pv,
                "demand_forecast": demand,
                "battery_capacity_kwh": 10.0,
                "battery_power_kw": 5.0,
            }
            kw.update(bad_kw)
            with pytest.raises(ValueError):
                opt.optimize(**kw)

        # Invalid series (empty, mismatched, non-sequence, 2D, bool, NaN, negative pv/demand)
        for bad_series in (
            [],
            "1234",
            None,
            42,
            np.zeros((2, 2)),
            np.array([True, False, True, False]),
            [0.1, math.nan, 0.2, 0.3],
            [0.1, math.inf, 0.2, 0.3],
            [0.1, True, 0.2, 0.3],
        ):
            with pytest.raises(ValueError):
                opt.optimize(bad_series, pv, demand, 10.0, 5.0)  # type: ignore[arg-type]

        with pytest.raises(ValueError, match="equal length"):
            opt.optimize(prices[:2], pv, demand, 10.0, 5.0)
        with pytest.raises(ValueError, match="pv_forecast"):
            opt.optimize(prices, [-1.0, 0.0, 0.0, 0.0], demand, 10.0, 5.0)
        with pytest.raises(ValueError, match="demand_forecast"):
            opt.optimize(prices, pv, [1.0, -0.5, 1.0, 1.0], 10.0, 5.0)

    @pytest.mark.parametrize("power_kw", [3.33336, 12.345678])
    def test_optimize_accepts_power_whose_4dp_rounding_exceeds_rating(
        self, tmp_path: Path, power_kw: float
    ) -> None:
        # The rule-based warm start dispatches at full power and rounds to 4 dp;
        # 3.33336 -> 3.3334 > rating, which used to fail warm-start validation.
        opt = HybridMILPOptimizer(warmstart_model_dir=tmp_path / "no-models")
        result = opt.optimize(
            prices=[0.10] * 12 + [0.40] * 12,
            pv_forecast=[0.0] * 24,
            demand_forecast=[1.0] * 24,
            battery_capacity_kwh=100.0,
            battery_power_kw=power_kw,
            soc_initial=0.5,
            soc_min=0.1,
            soc_max=0.9,
            efficiency=0.95,
        )
        assert math.isfinite(result["cost_eur"])
        assert all(
            s["charge_kw"] <= power_kw and s["discharge_kw"] <= power_kw
            for s in result["schedule"]
        )
        schedule = XGBoostWarmStart(tmp_path / "no-models").predict_actions(
            np.array([0.10] * 12 + [0.40] * 12),
            np.full(24, 0.5),
            np.zeros(24),
            np.ones(24),
            capacity_kwh=100.0,
            max_power_kw=power_kw,
        )
        assert max(s["charge_kw"] for s in schedule) == pytest.approx(power_kw)
        assert all(
            s["charge_kw"] <= power_kw and s["discharge_kw"] <= power_kw
            for s in schedule
        )

    @pytest.mark.parametrize("power_kw", [3.33336, 12.345678])
    def test_validated_warmstart_never_exceeds_rating(self, power_kw: float) -> None:
        # Clamping then rounding to 4 dp must not round back above the rating.
        validated = _validate_warmstart_schedule(
            [
                {
                    "action": "charge",
                    "charge_kw": power_kw,
                    "discharge_kw": 0.0,
                    "soc": 0.5,
                },
                {
                    "action": "discharge",
                    "charge_kw": 0.0,
                    "discharge_kw": power_kw,
                    "soc": 0.5,
                },
            ],
            horizon=2,
            max_power_kw=power_kw,
            soc_min=0.1,
            soc_max=0.9,
        )
        assert validated[0]["charge_kw"] <= power_kw
        assert validated[1]["discharge_kw"] <= power_kw

    @pytest.mark.parametrize("power_kw", [3.33336, 12.345678])
    def test_milp_refines_power_whose_4dp_rounding_exceeds_rating(
        self, tmp_path: Path, power_kw: float
    ) -> None:
        pytest.importorskip("pulp")
        opt = HybridMILPOptimizer(warmstart_model_dir=tmp_path / "no-models")
        result = opt.optimize(
            prices=[0.10] * 12 + [0.40] * 12,
            pv_forecast=[0.0] * 24,
            demand_forecast=[1.0] * 24,
            battery_capacity_kwh=100.0,
            battery_power_kw=power_kw,
            soc_initial=0.5,
            soc_min=0.1,
            soc_max=0.9,
            efficiency=0.95,
        )
        # A warm start above the rating makes PuLP reject the initial value
        # and silently fall back to the unrefined warm start.
        assert result["metadata"]["method"] == "hybrid_milp_warmstart"
        assert all(
            s["charge_kw"] <= power_kw and s["discharge_kw"] <= power_kw
            for s in result["schedule"]
        )

    def test_estimate_soc_trajectory_respects_custom_soc_bounds(self) -> None:
        opt = HybridMILPOptimizer()
        traj = opt._estimate_soc_trajectory(
            soc_initial=0.5,
            capacity_kwh=1.0,
            pv=[0.0, 50.0, 0.0, 0.0],
            demand=[0.0, 0.0, 50.0, 50.0],
            soc_min=0.25,
            soc_max=0.75,
        )
        assert float(traj.min()) >= 0.25
        assert float(traj.max()) <= 0.75

    def test_validate_warmstart_schedule_rejects_corrupted_predictions(self) -> None:
        valid_entry = {
            "action": "idle",
            "charge_kw": 0.0,
            "discharge_kw": 0.0,
            "soc": 0.5,
        }
        bad_schedules: list[Any] = [
            "not-a-list",
            [valid_entry],  # wrong length (expected 2)
            ["not-a-mapping", valid_entry],
            [
                {"action": "idle", "charge_kw": 0.0, "soc": 0.5},
                valid_entry,
            ],  # missing key
            [
                {
                    "action": "explode",
                    "charge_kw": 0.0,
                    "discharge_kw": 0.0,
                    "soc": 0.5,
                },
                valid_entry,
            ],
            [
                {
                    "action": "charge",
                    "charge_kw": math.nan,
                    "discharge_kw": 0.0,
                    "soc": 0.5,
                },
                valid_entry,
            ],
            [
                {
                    "action": "charge",
                    "charge_kw": 10.0,
                    "discharge_kw": 0.0,
                    "soc": 0.5,
                },
                valid_entry,
            ],
            [
                {"action": "charge", "charge_kw": 2.0, "discharge_kw": 2.0, "soc": 0.5},
                valid_entry,
            ],
            [
                {
                    "action": "idle",
                    "charge_kw": 0.0,
                    "discharge_kw": 0.0,
                    "soc": math.inf,
                },
                valid_entry,
            ],
            [
                {"action": "idle", "charge_kw": 0.0, "discharge_kw": 0.0, "soc": True},
                valid_entry,
            ],
        ]
        for bad in bad_schedules:
            with pytest.raises(ValueError):
                _validate_warmstart_schedule(
                    bad, horizon=2, max_power_kw=5.0, soc_min=0.1, soc_max=0.9
                )

    def test_evaluate_schedule_guards_and_infeasibility(self) -> None:
        opt = HybridMILPOptimizer()
        sched = [
            {"action": "discharge", "charge_kw": 0.0, "discharge_kw": 5.0, "soc": 0.5},
            {"action": "discharge", "charge_kw": 0.0, "discharge_kw": 5.0, "soc": 0.5},
        ]
        cost, feasible = opt._evaluate_schedule(
            sched, [0.2, 0.2], [0.0, 0.0], [3.0, 3.0], 10.0, 0.5, 0.1, 0.9, 0.95
        )
        assert math.isfinite(cost)
        assert feasible is False

        with pytest.raises(ValueError, match="lengths must match"):
            opt._evaluate_schedule(
                sched, [0.2], [0.0, 0.0], [3.0, 3.0], 10.0, 0.5, 0.1, 0.9, 0.95
            )
        with pytest.raises(ValueError, match="total cost is not finite"):
            opt._evaluate_schedule(
                sched,
                [1e308, 1e308],
                [0.0, 0.0],
                [1e308, 1e308],
                10.0,
                0.5,
                0.1,
                0.9,
                0.95,
            )

    def test_milp_refine_optimal_feasible_and_error_fallbacks(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        opt = HybridMILPOptimizer(max_milp_time_s=5.0, max_iterations=2)
        prices = [0.10, 0.30, 0.20]
        pv = [0.0, 0.0, 0.0]
        demand = [2.0, 2.0, 2.0]

        # 1. Optimal solve: tests t=0 SOC dynamics, soc==0.0 preservation, -0.0 cleanup
        fake_pulp, recorded = _make_fake_pulp(
            status=_FakeLpSolveStatus.Optimal,
            charge_vals=[2.0, -1e-12, 0.0],
            discharge_vals=[0.0, 3.0, 0.0],
            soc_vals=[0.0, 0.2, 0.2],
            objective_val=0.80,
        )
        monkeypatch.setitem(sys.modules, "pulp", fake_pulp)
        res = opt.optimize(
            prices,
            pv,
            demand,
            battery_capacity_kwh=10.0,
            battery_power_kw=5.0,
            soc_initial=0.5,
            soc_min=0.0,
            soc_max=0.9,
        )
        assert res["status"] == "optimal"
        assert res["cost_eur"] == 0.80
        assert res["metadata"]["converged"] is True
        assert res["metadata"]["method"] == "hybrid_milp_warmstart"
        # soc_vars[0] == 0.0 must NOT be replaced by soc_initial (0.5)
        assert res["schedule"][0]["soc"] == 0.0
        assert res["schedule"][0]["action"] == "charge"
        assert res["schedule"][1]["action"] == "discharge"
        assert res["schedule"][1]["charge_kw"] == 0.0
        assert res["schedule"][2]["action"] == "idle"
        # Verify objective + 3 constraints per hour (SOC dynamics + charge + discharge) = 1 + 9
        assert len(recorded["constraints"]) == 10

        # 2. Feasible (TimeLimit) with valid solution -> status="feasible"
        fake_pulp_tl, _ = _make_fake_pulp(
            status=_FakeLpSolveStatus.TimeLimit,
            charge_vals=[0.0, 0.0, 0.0],
            discharge_vals=[0.0, 0.0, 0.0],
            soc_vals=[0.5, 0.5, 0.5],
            objective_val=1.20,
        )
        monkeypatch.setitem(sys.modules, "pulp", fake_pulp_tl)
        res_tl = opt.optimize(prices, pv, demand, 10.0, 5.0)
        assert res_tl["status"] == "feasible"
        assert res_tl["metadata"]["converged"] is False

        # 3. Overflow improvement_pct branch (warmstart_cost very tiny positive)
        fake_pulp_ovf, _ = _make_fake_pulp(
            status=_FakeLpSolveStatus.Optimal,
            charge_vals=[0.0, 0.0, 0.0],
            discharge_vals=[0.0, 0.0, 0.0],
            soc_vals=[0.5, 0.5, 0.5],
            objective_val=-1e308,
        )
        monkeypatch.setitem(sys.modules, "pulp", fake_pulp_ovf)
        res_ovf = opt.optimize(
            [1e-308, 1e-308, 1e-308], [0.0, 0.0, 0.0], [1.0, 1.0, 1.0], 10.0, 5.0
        )
        assert res_ovf["metadata"]["improvement_pct"] == 0.0

        # 4. Infeasible status -> clean fallback to validated warmstart
        fake_pulp_inf, _ = _make_fake_pulp(status=_FakeLpSolveStatus.Infeasible)
        monkeypatch.setitem(sys.modules, "pulp", fake_pulp_inf)
        res_inf = opt.optimize(prices, pv, demand, 10.0, 5.0)
        assert res_inf["status"] == "fallback"
        assert "Infeasible" in res_inf["metadata"]["error"]

        # 5. Missing (None) variable value -> clean fallback
        fake_pulp_none, _ = _make_fake_pulp(
            status=_FakeLpSolveStatus.Optimal,
            charge_vals=[None, 0.0, 0.0],
            discharge_vals=[0.0, 0.0, 0.0],
            soc_vals=[0.5, 0.5, 0.5],
        )
        monkeypatch.setitem(sys.modules, "pulp", fake_pulp_none)
        res_none = opt.optimize(prices, pv, demand, 10.0, 5.0)
        assert res_none["status"] == "fallback"
        assert "missing value" in res_none["metadata"]["error"]

        # 6. Non-finite variable value -> clean fallback
        fake_pulp_nan, _ = _make_fake_pulp(
            status=_FakeLpSolveStatus.Optimal,
            charge_vals=[math.nan, 0.0, 0.0],
            discharge_vals=[0.0, 0.0, 0.0],
            soc_vals=[0.5, 0.5, 0.5],
        )
        monkeypatch.setitem(sys.modules, "pulp", fake_pulp_nan)
        res_nan = opt.optimize(prices, pv, demand, 10.0, 5.0)
        assert res_nan["status"] == "fallback"
        assert "non-finite value" in res_nan["metadata"]["error"]

        # 7. Non-finite objective value -> clean fallback
        fake_pulp_bad_obj, _ = _make_fake_pulp(
            status=_FakeLpSolveStatus.Optimal,
            charge_vals=[0.0, 0.0, 0.0],
            discharge_vals=[0.0, 0.0, 0.0],
            soc_vals=[0.5, 0.5, 0.5],
            objective_val=math.nan,
        )
        monkeypatch.setitem(sys.modules, "pulp", fake_pulp_bad_obj)
        res_bad_obj = opt.optimize(prices, pv, demand, 10.0, 5.0)
        assert res_bad_obj["status"] == "fallback"
        assert "non-finite objective" in res_bad_obj["metadata"]["error"]
