"""Comprehensive hardening, precision, immutability, and invariant tests for TROEF modules.

Covers:
- app.services.calculations.troef_lec_profile
- app.services.calculations.troef_lec_solver
- app.services.calculations.troef_lec_kpis
- app.services.calculations.troef_building_solver
- app.services.calculations.troef_building_kpis
"""

from __future__ import annotations

import ast
import copy
import dataclasses
import json
import math
import random
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from app.services.calculations.troef_building_kpis import (
    KpiResult,
    TroefKpiResult,
    compute_kpis,
)
from app.services.calculations.troef_building_solver import (
    DailyDispatchResult,
    SolverParams,
    TroefSolverInput,
    solve_building_day,
    solve_building_year,
    solve_day,
    solve_year,
)
from app.services.calculations.troef_lec_kpis import compute_lec_kpis
from app.services.calculations.troef_lec_profile import (
    LECBuildingProfileInput,
    LECProfile,
    build_lec_profile,
)
from app.services.calculations.troef_lec_solver import (
    LECDispatchResult,
    LECTopologyRow,
    solve_lec_dispatch,
)

# ---------------------------------------------------------------------------
# Shared test helpers
# ---------------------------------------------------------------------------

_BAD_FLOATS: list[Any] = [
    float("nan"),
    float("inf"),
    float("-inf"),
    True,
    False,
    np.bool_(True),
    "1.5",
    None,
    10**400,
    complex(1, 0),
]

_TROEF_MODULE_PATHS = [
    Path(__file__).resolve().parents[3] / "app" / "services" / "calculations" / name
    for name in (
        "troef_building_kpis.py",
        "troef_building_solver.py",
        "troef_lec_kpis.py",
        "troef_lec_profile.py",
        "troef_lec_solver.py",
    )
]


def _assert_no_neg_zero_and_json_safe(obj: Any) -> None:
    """Recursively verify all floats are finite, non -0.0, and strict JSON safe."""
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        obj = dataclasses.asdict(obj)
    if isinstance(obj, np.ndarray):
        obj = obj.tolist()

    def _walk(node: Any) -> Any:
        if isinstance(node, np.ndarray):
            return [_walk(v) for v in node.tolist()]
        if isinstance(node, dict):
            return {k: _walk(v) for k, v in node.items()}
        if isinstance(node, (list, tuple)):
            return [_walk(v) for v in node]
        if isinstance(node, float):
            assert math.isfinite(node), f"Non-finite float: {node!r}"
            if node == 0.0:
                assert math.copysign(1.0, node) > 0.0, "Found -0.0 artifact"
            return node
        return node

    cleaned = _walk(obj)
    encoded = json.dumps(cleaned, allow_nan=False)
    assert isinstance(encoded, str)


def _valid_topology_row(**overrides: Any) -> LECTopologyRow:
    defaults: dict[str, Any] = {
        "bus": 1,
        "name": "Bus 1",
        "ps_limit_kw": 25.0,
        "ph_limit_kw": 15.0,
        "soc_ini_pct": 50.0,
        "soc_max_pct": 90.0,
        "soc_min_pct": 10.0,
        "pess_limit_kw": 5.0,
        "battery_capacity_kwh": 20.0,
        "e_cycle": 1.0,
        "pess_ramp_kw": 5.0,
        "eff_ch_pct": 95.0,
        "eff_dis_pct": 95.0,
    }
    defaults.update(overrides)
    return LECTopologyRow(**defaults)


def _valid_lec_profile(**overrides: Any) -> LECProfile:
    defaults: dict[str, Any] = {
        "building_ids": [1, 2],
        "building_names": ["B1", "B2"],
        "demand_by_bus": [[2.0, 5.0, 3.0], [1.0, 4.0, 2.0]],
        "pv_by_bus": [[6.0, 1.0, 0.0], [3.0, 0.5, 0.0]],
        "prices_eur_kwh": [0.20, 0.25, 0.30],
        "co2_factor_kg_kwh": [0.40, 0.45, 0.50],
        "delta_t_hours": [1.0, 1.0, 1.0],
    }
    defaults.update(overrides)
    return LECProfile(**defaults)


def _valid_solver_params(**overrides: Any) -> SolverParams:
    defaults: dict[str, Any] = {
        "pv_factor": 1.0,
        "bat_factor": 1.0,
        "bat_cycle": 2,
        "soc_max": 0.9,
        "soc_min": 0.1,
        "soc_last": 0.5,
        "sim_power_use": 1.0,
        "sim_power_contract": 20.0,
        "bat_cap": 10.0,
        "bat_lim_rate": 5.0,
        "bat_ch_eff": 0.95,
        "bat_disch_eff": 0.95,
    }
    defaults.update(overrides)
    return SolverParams(**defaults)


def _valid_troef_solver_input(n: int = 24, **overrides: Any) -> TroefSolverInput:
    defaults: dict[str, Any] = {
        "demand": [2.0] * n,
        "pv": [0.0 if h < 8 or h >= 18 else 4.0 for h in range(n)],
        "prices_import": [0.25] * n,
        "prices_export": [0.08] * n,
        "bat_cap": 10.0,
        "bat_lim_rate": 5.0,
        "bat_ch_eff": 0.95,
        "bat_disch_eff": 0.95,
        "soc_max": 0.9,
        "soc_min": 0.1,
        "soc_last": 0.5,
        "bat_cycle": 100,
        "sim_power_contract": 15.0,
    }
    defaults.update(overrides)
    return TroefSolverInput(**defaults)


def _valid_daily_dispatch(length: int = 24, **overrides: Any) -> DailyDispatchResult:
    defaults: dict[str, Any] = {
        "B_ch_est": np.full(length, 0.5),
        "B_dis_est": np.full(length, 0.5),
        "SOC": np.full(length, 0.5),
        "P_imp": np.full(length, 1.5),
        "P_exp": np.full(length, 0.25),
    }
    defaults.update(overrides)
    return DailyDispatchResult(**defaults)


# ---------------------------------------------------------------------------
# 1. Purity & static import audit across all 5 TROEF calculation modules
# ---------------------------------------------------------------------------


class TestTroefModulesPurity:
    _FORBIDDEN_ROOTS = {
        "sqlalchemy",
        "fastapi",
        "celery",
        "redis",
        "httpx",
        "requests",
        "os",
        "pathlib",
        "io",
        "subprocess",
        "socket",
        "urllib",
        "sqlite3",
        "asyncpg",
    }
    _FORBIDDEN_PREFIXES = (
        "app.db",
        "app.models",
        "app.repositories",
        "app.core",
        "app.api",
    )

    @pytest.mark.parametrize("module_path", _TROEF_MODULE_PATHS, ids=lambda p: p.name)
    def test_module_has_pure_imports_only(self, module_path: Path) -> None:
        tree = ast.parse(module_path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    assert root not in self._FORBIDDEN_ROOTS, (
                        f"{module_path.name} imports forbidden module {alias.name}"
                    )
                    assert not alias.name.startswith(self._FORBIDDEN_PREFIXES)
            elif isinstance(node, ast.ImportFrom) and node.module:
                root = node.module.split(".")[0]
                assert root not in self._FORBIDDEN_ROOTS, (
                    f"{module_path.name} imports from forbidden module {node.module}"
                )
                assert not node.module.startswith(self._FORBIDDEN_PREFIXES)
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                assert node.func.id != "open", f"{module_path.name} calls open()"


# ---------------------------------------------------------------------------
# 2. Hardening tests for troef_lec_profile.py
# ---------------------------------------------------------------------------


class TestTroefLecProfileHardening:
    def test_reference_aggregation_padding_truncation_and_negative_prices(self) -> None:
        b1_demand = [-0.0, 2.5, 3.0, 4.0]
        b1_pv = [1.0, -0.0]
        prices = [-0.05, -0.0, 0.30]
        co2 = [0.4, 0.5]
        buildings = [
            LECBuildingProfileInput(
                building_id=1,
                building_name="North",
                demand_kw=b1_demand,
                pv_kw=b1_pv,
            ),
            LECBuildingProfileInput(
                building_id=2,
                building_name="South",
                demand_kw=[1.5, 2.5, 0.0],
                pv_kw=[0.0, 3.0, 1.0],
            ),
        ]

        profile = build_lec_profile(
            buildings,
            horizon_hours=3,
            prices_eur_kwh=prices,
            co2_factor_kg_kwh=co2,
            default_price_eur_kwh=-0.0,
            default_co2_factor_kg_kwh=-0.0,
        )

        # Mutate caller inputs after call — profile must remain untouched
        b1_demand[0] = 999.0
        b1_pv.append(888.0)
        prices[0] = 777.0
        co2[0] = 666.0

        assert profile.demand_by_bus == [[0.0, 2.5, 3.0], [1.5, 2.5, 0.0]]
        assert profile.pv_by_bus == [[1.0, 0.0, 0.0], [0.0, 3.0, 1.0]]
        assert profile.total_demand == [1.5, 5.0, 3.0]
        assert profile.total_pv == [1.0, 3.0, 1.0]
        assert profile.prices_eur_kwh == [-0.05, 0.0, 0.30]
        assert profile.co2_factor_kg_kwh == [0.4, 0.5, 0.0]
        assert profile.delta_t_hours == [1.0, 1.0, 1.0]
        _assert_no_neg_zero_and_json_safe(profile)

    def test_fsum_precision_in_total_demand_and_total_pv(self) -> None:
        profile = LECProfile(
            building_ids=[1, 2, 3],
            building_names=["A", "B", "C"],
            demand_by_bus=[[1e16], [1.0], [-1e16]],
            pv_by_bus=[[1e16], [0.5], [-1e16]],
            prices_eur_kwh=[0.2],
            co2_factor_kg_kwh=[0.3],
            delta_t_hours=[1.0],
        )
        assert profile.total_demand == [1.0]
        assert profile.total_pv == [0.5]

    def test_empty_lec_profile_totals_return_empty_list(self) -> None:
        profile = LECProfile(
            building_ids=[],
            building_names=[],
            demand_by_bus=[],
            pv_by_bus=[],
            prices_eur_kwh=[],
            co2_factor_kg_kwh=[],
            delta_t_hours=[],
        )
        assert profile.total_demand == []
        assert profile.total_pv == []

    def test_ragged_direct_lec_profile_raises_on_totals(self) -> None:
        profile = LECProfile(
            building_ids=[1, 2],
            building_names=["A", "B"],
            demand_by_bus=[[1.0, 2.0], [3.0]],
            pv_by_bus=[[0.0, 0.0], [0.0, 0.0]],
            prices_eur_kwh=[0.2, 0.2],
            co2_factor_kg_kwh=[0.4, 0.4],
            delta_t_hours=[1.0, 1.0],
        )
        with pytest.raises(ValueError, match="does not match expected horizon"):
            _ = profile.total_demand

    def test_column_sum_overflow_raises(self) -> None:
        profile = LECProfile(
            building_ids=[1, 2],
            building_names=["A", "B"],
            demand_by_bus=[[1e308], [1e308]],
            pv_by_bus=[[0.0], [0.0]],
            prices_eur_kwh=[0.2],
            co2_factor_kg_kwh=[0.4],
            delta_t_hours=[1.0],
        )
        with pytest.raises(ValueError, match="overflowed"):
            _ = profile.total_demand

    def test_rejects_empty_and_invalid_building_containers(self) -> None:
        with pytest.raises(ValueError, match="At least one building"):
            build_lec_profile([])
        with pytest.raises(ValueError, match="sequence"):
            build_lec_profile("not-a-list")  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="LECBuildingProfileInput"):
            build_lec_profile(["bad"])  # type: ignore[list-item]
        with pytest.raises(ValueError, match="building_id"):
            build_lec_profile(
                [LECBuildingProfileInput(True, "B", [1.0], [0.0])]  # type: ignore[arg-type]
            )
        with pytest.raises(ValueError, match="building_name"):
            build_lec_profile(
                [LECBuildingProfileInput(1, 123, [1.0], [0.0])]  # type: ignore[arg-type]
            )
        with pytest.raises(ValueError, match="sequence"):
            build_lec_profile(
                [LECBuildingProfileInput(1, "B", "123", [0.0])]  # type: ignore[arg-type]
            )

    @pytest.mark.parametrize("bad_horizon", [0, -1, True, False, 2.5, "24"])
    def test_rejects_invalid_horizon_hours(self, bad_horizon: Any) -> None:
        b = LECBuildingProfileInput(1, "B", [1.0, 2.0], [0.0, 1.0])
        with pytest.raises(ValueError):
            build_lec_profile([b], horizon_hours=bad_horizon)

    def test_rejects_all_empty_series_when_horizon_omitted(self) -> None:
        b = LECBuildingProfileInput(1, "B", [], [])
        with pytest.raises(ValueError, match="horizon_hours must be positive"):
            build_lec_profile([b])

    @pytest.mark.parametrize("bad", [*_BAD_FLOATS, -0.01])
    def test_rejects_bad_non_negative_fields(self, bad: Any) -> None:
        with pytest.raises(ValueError):
            build_lec_profile(
                [LECBuildingProfileInput(1, "B", [1.0, bad], [0.0, 0.0])],
                horizon_hours=1,  # even past horizon_hours!
            )
        with pytest.raises(ValueError):
            build_lec_profile([LECBuildingProfileInput(1, "B", [1.0], [bad])])
        with pytest.raises(ValueError):
            build_lec_profile(
                [LECBuildingProfileInput(1, "B", [1.0], [0.0])],
                co2_factor_kg_kwh=[bad],
            )
        with pytest.raises(ValueError):
            build_lec_profile(
                [LECBuildingProfileInput(1, "B", [1.0], [0.0])],
                default_co2_factor_kg_kwh=bad,
            )

    @pytest.mark.parametrize("bad", _BAD_FLOATS)
    def test_rejects_bad_price_values(self, bad: Any) -> None:
        b = LECBuildingProfileInput(1, "B", [1.0], [0.0])
        with pytest.raises(ValueError):
            build_lec_profile([b], prices_eur_kwh=[bad])
        with pytest.raises(ValueError):
            build_lec_profile([b], default_price_eur_kwh=bad)


# ---------------------------------------------------------------------------
# 3. Hardening tests for troef_lec_solver.py
# ---------------------------------------------------------------------------


class TestTroefLecSolverHardening:
    def test_empty_and_partial_topology_fallbacks_and_immutability(self) -> None:
        profile = _valid_lec_profile(
            prices_eur_kwh=[-0.05, -0.0, 0.25],
            delta_t_hours=[1.0, 1.0, 1.0],
        )
        orig_demand = copy.deepcopy(profile.demand_by_bus)
        orig_dt = list(profile.delta_t_hours)

        # Empty topology -> ps_limit = 0, no battery
        res_empty = solve_lec_dispatch(profile, [])
        assert res_empty.ps_limit_kw == 0.0
        assert res_empty.ps_imp == [0.0, 0.0, 0.0]
        assert res_empty.ps_exp == [0.0, 0.0, 0.0]
        _assert_no_neg_zero_and_json_safe(res_empty)

        # Partial topology (1 row for 2 buses) -> bus 2 uses fallback row
        row0 = _valid_topology_row(ps_limit_kw=30.0, ph_limit_kw=15.0)
        res_partial = solve_lec_dispatch(profile, [row0])

        # Mutate caller profile after solve — result must not change
        profile.delta_t_hours[0] = 999.0
        profile.demand_by_bus[0][0] = 999.0
        assert res_partial.delta_t_hours == orig_dt
        assert res_partial.house_pd_ori[0][0] == orig_demand[0][0]
        assert res_partial.battery_capacity_kwh_by_bus == [20.0, 0.0]
        assert res_partial.e_cycle_by_bus == [1.0, 0.0]
        _assert_no_neg_zero_and_json_safe(res_partial)

    def test_subhourly_delta_t_energy_conservation_and_fractional_pcts(self) -> None:
        # 15-minute MTU (dt = 0.25 h), 100% efficiencies as fractions [0..1]
        profile = LECProfile(
            building_ids=[1],
            building_names=["B1"],
            demand_by_bus=[[0.0, 8.0]],
            pv_by_bus=[[8.0, 0.0]],
            prices_eur_kwh=[0.2, 0.3],
            co2_factor_kg_kwh=[0.4, 0.4],
            delta_t_hours=[0.25, 0.25],
        )
        topo = [
            _valid_topology_row(
                battery_capacity_kwh=10.0,
                pess_limit_kw=4.0,
                pess_ramp_kw=0.0,  # no ramp cap
                soc_ini_pct=0.5,
                soc_min_pct=0.1,
                soc_max_pct=0.9,
                eff_ch_pct=1.0,
                eff_dis_pct=1.0,
                e_cycle=1.0,
            )
        ]
        res = solve_lec_dispatch(profile, topo)
        # Step 0: charge 4 kW for 0.25 h = 1.0 kWh -> SoC 50% -> 60%
        # Step 1: discharge 4 kW for 0.25 h = 1.0 kWh -> SoC 60% -> 50%
        assert res.pess_ch_by_bus == [[4.0, 0.0]]
        assert res.pess_dis_by_bus == [[0.0, 4.0]]
        assert res.soc_by_bus == [[60.0, 50.0]]
        assert res.ps_exp == [4.0, 0.0]
        assert res.ps_imp == [0.0, 4.0]
        _assert_no_neg_zero_and_json_safe(res)

    def test_rejects_invalid_profile_shapes_and_types(self) -> None:
        topo = [_valid_topology_row()]
        with pytest.raises(ValueError, match="LECProfile"):
            solve_lec_dispatch("bad", topo)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="at least one bus"):
            solve_lec_dispatch(_valid_lec_profile(demand_by_bus=[], pv_by_bus=[]), topo)
        with pytest.raises(ValueError, match="horizon must be positive"):
            solve_lec_dispatch(
                _valid_lec_profile(
                    demand_by_bus=[[]],
                    pv_by_bus=[[]],
                    prices_eur_kwh=[],
                    co2_factor_kg_kwh=[],
                    delta_t_hours=[],
                ),
                topo,
            )
        with pytest.raises(ValueError, match="bus count"):
            solve_lec_dispatch(_valid_lec_profile(pv_by_bus=[[1.0, 2.0, 3.0]]), topo)
        with pytest.raises(ValueError, match="expected horizon"):
            solve_lec_dispatch(
                _valid_lec_profile(demand_by_bus=[[1.0, 2.0], [1.0]]), topo
            )
        with pytest.raises(ValueError, match="prices_eur_kwh length"):
            solve_lec_dispatch(_valid_lec_profile(prices_eur_kwh=[0.2]), topo)
        with pytest.raises(ValueError, match="co2_factor_kg_kwh length"):
            solve_lec_dispatch(_valid_lec_profile(co2_factor_kg_kwh=[0.4]), topo)
        with pytest.raises(ValueError, match="delta_t_hours length"):
            solve_lec_dispatch(_valid_lec_profile(delta_t_hours=[1.0]), topo)
        with pytest.raises(ValueError, match="strictly positive"):
            solve_lec_dispatch(_valid_lec_profile(delta_t_hours=[1.0, 0.0, 1.0]), topo)
        with pytest.raises(ValueError, match="strictly positive"):
            solve_lec_dispatch(_valid_lec_profile(delta_t_hours=[1.0, -0.5, 1.0]), topo)

    def test_rejects_invalid_topology_rows_and_bounds(self) -> None:
        profile = _valid_lec_profile()
        with pytest.raises(ValueError, match="sequence"):
            solve_lec_dispatch(profile, "bad")  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="LECTopologyRow"):
            solve_lec_dispatch(profile, [object()])  # type: ignore[list-item]
        with pytest.raises(ValueError, match="bus"):
            solve_lec_dispatch(profile, [_valid_topology_row(bus=True)])
        with pytest.raises(ValueError, match="name"):
            solve_lec_dispatch(profile, [_valid_topology_row(name=123)])
        with pytest.raises(ValueError, match="cannot exceed"):
            solve_lec_dispatch(
                profile, [_valid_topology_row(soc_min_pct=80.0, soc_max_pct=20.0)]
            )
        with pytest.raises(ValueError, match="must be within"):
            solve_lec_dispatch(
                profile,
                [
                    _valid_topology_row(
                        soc_min_pct=20.0, soc_max_pct=80.0, soc_ini_pct=90.0
                    )
                ],
            )
        with pytest.raises(ValueError, match=r"\[0, 100\]"):
            solve_lec_dispatch(profile, [_valid_topology_row(soc_max_pct=110.0)])
        with pytest.raises(ValueError, match="strictly positive"):
            solve_lec_dispatch(profile, [_valid_topology_row(eff_ch_pct=0.0)])
        with pytest.raises(ValueError, match=r"\(0, 100\]"):
            solve_lec_dispatch(profile, [_valid_topology_row(eff_dis_pct=120.0)])
        with pytest.raises(ValueError, match="non-negative"):
            solve_lec_dispatch(
                profile, [_valid_topology_row(battery_capacity_kwh=-1.0)]
            )

    @pytest.mark.parametrize(
        "scale_kwarg",
        [
            "ps_limit_scale",
            "pv_scale",
            "pd_scale",
            "ec_scale",
            "pess_limit_scale",
            "pess_ramp_scale",
            "ratio_bess_used",
        ],
    )
    @pytest.mark.parametrize("bad", [*_BAD_FLOATS, -0.5])
    def test_rejects_bad_scale_parameters(self, scale_kwarg: str, bad: Any) -> None:
        profile = _valid_lec_profile()
        topo = [_valid_topology_row()]
        with pytest.raises(ValueError):
            solve_lec_dispatch(profile, topo, **{scale_kwarg: bad})

    def test_rejects_overflow_in_scaling_and_sums(self) -> None:
        profile = _valid_lec_profile(
            demand_by_bus=[[1e308], [1e308]],
            pv_by_bus=[[0.0], [0.0]],
            prices_eur_kwh=[0.2],
            co2_factor_kg_kwh=[0.4],
            delta_t_hours=[1.0],
        )
        topo = [_valid_topology_row(ps_limit_kw=1e308, ph_limit_kw=1e308)]
        with pytest.raises(ValueError, match="overflowed"):
            solve_lec_dispatch(profile, topo, ps_limit_scale=10.0)
        with pytest.raises(ValueError, match="overflowed"):
            solve_lec_dispatch(profile, [_valid_topology_row()], pd_scale=10.0)
        with pytest.raises(ValueError, match="overflowed"):
            solve_lec_dispatch(
                _valid_lec_profile(),
                [_valid_topology_row(battery_capacity_kwh=1e308)],
                ec_scale=10.0,
            )
        with pytest.raises(ValueError, match="overflowed"):
            solve_lec_dispatch(
                _valid_lec_profile(),
                [_valid_topology_row(battery_capacity_kwh=1e308, e_cycle=10.0)],
            )
        with pytest.raises(ValueError, match="overflowed"):
            solve_lec_dispatch(profile, topo)

    def test_fuzz_invariants_lec_dispatch_and_kpis(self) -> None:
        rng = random.Random(20260258)
        for _ in range(30):
            n_buses = rng.randint(1, 4)
            horizon = rng.randint(4, 24)
            dt = rng.choice([0.25, 0.5, 1.0, 2.0])
            buildings = [
                LECBuildingProfileInput(
                    building_id=idx + 1,
                    building_name=f"B{idx + 1}",
                    demand_kw=[
                        round(rng.uniform(0.0, 12.0), 3) for _ in range(horizon)
                    ],
                    pv_kw=[round(rng.uniform(0.0, 12.0), 3) for _ in range(horizon)],
                )
                for idx in range(n_buses)
            ]
            profile = build_lec_profile(
                buildings,
                horizon_hours=horizon,
                prices_eur_kwh=[
                    round(rng.uniform(-0.1, 0.5), 3) for _ in range(horizon)
                ],
                co2_factor_kg_kwh=[
                    round(rng.uniform(0.0, 0.8), 3) for _ in range(horizon)
                ],
            )
            profile_dt = LECProfile(
                building_ids=profile.building_ids,
                building_names=profile.building_names,
                demand_by_bus=profile.demand_by_bus,
                pv_by_bus=profile.pv_by_bus,
                prices_eur_kwh=profile.prices_eur_kwh,
                co2_factor_kg_kwh=profile.co2_factor_kg_kwh,
                delta_t_hours=[dt] * horizon,
            )
            ps_lim = round(rng.uniform(5.0, 50.0), 2)
            topo = []
            for idx in range(n_buses):
                soc_min = round(rng.uniform(0.0, 30.0), 1)
                soc_max = round(rng.uniform(60.0, 100.0), 1)
                soc_ini = round(rng.uniform(soc_min, soc_max), 1)
                cap = rng.choice([0.0, round(rng.uniform(5.0, 30.0), 2)])
                topo.append(
                    _valid_topology_row(
                        bus=idx + 1,
                        name=f"B{idx + 1}",
                        ps_limit_kw=ps_lim,
                        ph_limit_kw=round(rng.uniform(5.0, 30.0), 2),
                        soc_min_pct=soc_min,
                        soc_max_pct=soc_max,
                        soc_ini_pct=soc_ini,
                        battery_capacity_kwh=cap,
                        pess_limit_kw=round(rng.uniform(0.0, 10.0), 2),
                        pess_ramp_kw=round(rng.uniform(0.0, 10.0), 2),
                        e_cycle=round(rng.uniform(0.0, 3.0), 2),
                        eff_ch_pct=round(rng.uniform(70.0, 100.0), 1),
                        eff_dis_pct=round(rng.uniform(70.0, 100.0), 1),
                    )
                )

            res = solve_lec_dispatch(profile_dt, topo)
            _assert_no_neg_zero_and_json_safe(res)

            for h in range(horizon):
                assert res.ps_imp[h] >= 0.0
                assert res.ps_exp[h] >= 0.0
                assert res.ps_imp[h] <= res.ps_limit_kw + 1e-4
                assert res.ps_exp[h] <= res.ps_limit_kw + 1e-4
                assert res.ps_imp[h] == 0.0 or res.ps_exp[h] == 0.0
                for idx in range(n_buses):
                    ch = res.pess_ch_by_bus[idx][h]
                    dis = res.pess_dis_by_bus[idx][h]
                    assert ch >= 0.0 and dis >= 0.0
                    assert ch == 0.0 or dis == 0.0
                    assert abs(res.ph_by_bus[idx][h]) <= topo[idx].ph_limit_kw + 1e-4
                    if topo[idx].battery_capacity_kwh > 0.0:
                        assert (
                            topo[idx].soc_min_pct - 1e-3
                            <= res.soc_by_bus[idx][h]
                            <= topo[idx].soc_max_pct + 1e-3
                        )
                    else:
                        assert res.soc_by_bus[idx][h] == 0.0

            kpis = compute_lec_kpis(res)
            _assert_no_neg_zero_and_json_safe(kpis)
            assert 0.0 <= kpis["sc"] <= 1.0
            assert 0.0 <= kpis["ss"] <= 1.0
            assert 0.0 <= kpis["bess"] <= 1.0
            assert 0.0 <= kpis["fp"] <= 1.0
            assert abs(float(kpis["bess"]) + float(kpis["fp"]) - 1.0) <= 2e-4
            assert kpis["peak_delta"] == int(kpis["peak_count_ori"]) - int(
                kpis["peak_count"]
            )


# ---------------------------------------------------------------------------
# 4. Hardening tests for troef_lec_kpis.py
# ---------------------------------------------------------------------------


class TestTroefLecKpisHardening:
    def _sample_result(self, **overrides: Any) -> LECDispatchResult:
        defaults: dict[str, Any] = {
            "ps_imp": [0.0, 4.0],
            "ps_exp": [2.0, 0.0],
            "ph_by_bus": [[0.0, 4.0]],
            "lec_pv_ori": [6.0, 1.0],
            "lec_pv_actual": [6.0, 1.0],
            "lec_pd_ori": [1.0, 8.0],
            "lec_pd_actual": [1.0, 8.0],
            "lec_pess_ch_sum": [3.0, 0.0],
            "lec_pess_dis_sum": [0.0, 3.0],
            "lec_pess_sum": [3.0, -3.0],
            "p_sc": [4.0, 1.0],
            "house_pv_ori": [[6.0, 1.0]],
            "house_pv_actual": [[6.0, 1.0]],
            "house_pd_ori": [[1.0, 8.0]],
            "house_pd_actual": [[1.0, 8.0]],
            "pess_ch_by_bus": [[3.0, 0.0]],
            "pess_dis_by_bus": [[0.0, 3.0]],
            "soc_by_bus": [[80.0, 50.0]],
            "pess_by_bus": [[3.0, -3.0]],
            "alpha": [[1.0, 1.0]],
            "beta": [[1.0, 1.0]],
            "prices_eur_kwh": [0.20, 0.30],
            "co2_factor_kg_kwh": [0.4, 0.5],
            "delta_t_hours": [1.0, 1.0],
            "ps_limit_kw": 5.0,
            "battery_capacity_kwh_by_bus": [10.0],
            "e_cycle_by_bus": [1.0],
        }
        defaults.update(overrides)
        return LECDispatchResult(**defaults)

    def test_zero_denominators_and_neg_zero_normalization(self) -> None:
        res = self._sample_result(
            ps_imp=[0.0, 0.0],
            ps_exp=[0.0001, 0.0],
            lec_pv_ori=[0.0, 0.0],
            lec_pv_actual=[0.0, 0.0],
            lec_pd_ori=[0.0, 0.0],
            lec_pd_actual=[0.0, 0.0],
            lec_pess_ch_sum=[0.0, 0.0],
            lec_pess_dis_sum=[0.0, 0.0],
            p_sc=[0.0, 0.0],
            prices_eur_kwh=[1.0, 0.0],  # cost = -0.0001 -> rounds to 0.0, not -0.0
            battery_capacity_kwh_by_bus=[],
            e_cycle_by_bus=[],
        )
        kpis = compute_lec_kpis(res)
        assert kpis["sc"] == 0.0
        assert kpis["ss"] == 0.0
        assert kpis["bess"] == 0.0
        assert kpis["fp"] == 1.0
        assert kpis["cap"] == 0.0
        assert kpis["cost"] == 0.0
        _assert_no_neg_zero_and_json_safe(kpis)

    def test_fsum_precision_and_negative_prices(self) -> None:
        # Without fsum, 1e16 + 1.0 - 1e16 loses the 1.0 completely
        res = self._sample_result(
            ps_imp=[1e16, 1.0, 0.0],
            ps_exp=[0.0, 0.0, 1e16],
            lec_pv_ori=[0.0, 0.0, 1e16],
            lec_pv_actual=[0.0, 0.0, 1e16],
            lec_pd_ori=[1e16, 1.0, 0.0],
            lec_pd_actual=[1e16, 1.0, 0.0],
            lec_pess_ch_sum=[0.0, 0.0, 0.0],
            lec_pess_dis_sum=[0.0, 0.0, 0.0],
            p_sc=[0.0, 0.0, 0.0],
            prices_eur_kwh=[1.0, 1.0, 1.0],
            co2_factor_kg_kwh=[0.0, 0.0, 0.0],
            delta_t_hours=[1.0, 1.0, 1.0],
        )
        kpis = compute_lec_kpis(res)
        assert kpis["cost"] == 1.0
        _assert_no_neg_zero_and_json_safe(kpis)

        # Negative prices work cleanly
        res_neg = self._sample_result(prices_eur_kwh=[-0.10, -0.20])
        kpis_neg = compute_lec_kpis(res_neg)
        assert kpis_neg["cost"] == -0.6
        _assert_no_neg_zero_and_json_safe(kpis_neg)

    def test_rejects_bad_types_empty_mismatched_and_overflow(self) -> None:
        with pytest.raises(ValueError, match="LECDispatchResult"):
            compute_lec_kpis("bad")  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="non-empty"):
            compute_lec_kpis(self._sample_result(ps_imp=[]))
        with pytest.raises(ValueError, match="sequence"):
            compute_lec_kpis(self._sample_result(ps_imp="12"))  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="does not match expected"):
            compute_lec_kpis(self._sample_result(ps_exp=[0.0]))
        with pytest.raises(ValueError, match="does not match expected"):
            compute_lec_kpis(
                self._sample_result(
                    battery_capacity_kwh_by_bus=[10.0, 5.0], e_cycle_by_bus=[1.0]
                )
            )
        with pytest.raises(ValueError, match="strictly positive"):
            compute_lec_kpis(self._sample_result(delta_t_hours=[1.0, 0.0]))
        with pytest.raises(ValueError, match="non-negative"):
            compute_lec_kpis(self._sample_result(ps_limit_kw=-1.0))
        with pytest.raises(ValueError, match="non-negative"):
            compute_lec_kpis(self._sample_result(co2_factor_kg_kwh=[0.4, -0.1]))
        with pytest.raises(ValueError, match="non-finite"):
            compute_lec_kpis(
                self._sample_result(ps_imp=[1e308, 0.0], prices_eur_kwh=[10.0, 0.0])
            )
        with pytest.raises(ValueError, match="overflowed"):
            compute_lec_kpis(
                self._sample_result(ps_imp=[1e308, 0.0], ps_exp=[1e308, 0.0])
            )
        with pytest.raises(ValueError, match="overflowed"):
            compute_lec_kpis(
                self._sample_result(
                    battery_capacity_kwh_by_bus=[1e308, 1e308],
                    e_cycle_by_bus=[1.0, 1.0],
                )
            )

    @pytest.mark.parametrize("bad", _BAD_FLOATS)
    def test_rejects_bad_numeric_values(self, bad: Any) -> None:
        with pytest.raises(ValueError):
            compute_lec_kpis(self._sample_result(ps_limit_kw=bad))
        with pytest.raises(ValueError):
            compute_lec_kpis(self._sample_result(prices_eur_kwh=[bad, 0.2]))
        with pytest.raises(ValueError):
            compute_lec_kpis(self._sample_result(ps_imp=[bad, 1.0]))


# ---------------------------------------------------------------------------
# 5. Hardening tests for troef_building_solver.py
# ---------------------------------------------------------------------------


class TestTroefBuildingSolverHardening:
    def test_solve_day_enforces_exact_daily_cycle_budget_and_no_neg_zero(self) -> None:
        # 10 kWh battery, 1 daily cycle, sim_power_use=0.5 -> max 5 kWh total throughput
        demand = np.array([0.0] * 12 + [10.0] * 12, dtype=np.float64)
        pv = np.array([10.0] * 12 + [0.0] * 12, dtype=np.float64)
        params = _valid_solver_params(
            bat_cap=10.0,
            bat_factor=1.0,
            bat_cycle=1,
            sim_power_use=0.5,
            bat_lim_rate=10.0,
            bat_ch_eff=1.0,
            bat_disch_eff=1.0,
            soc_min=0.0,
            soc_max=1.0,
            sim_power_contract=50.0,
        )
        res = solve_day(demand, pv, params)
        total_throughput = math.fsum(res.B_ch_est.tolist() + res.B_dis_est.tolist())
        # Fixed unit bug: previously budget was 10x too large (50 kWh instead of 5 kWh)
        assert total_throughput == pytest.approx(5.0, abs=1e-9)
        _assert_no_neg_zero_and_json_safe(res)

    def test_solve_day_handles_zero_residual_custom_soc_window_and_object_arrays(
        self,
    ) -> None:
        # residual == 0.0 must not produce -0.0 in P_exp or P_imp
        demand = np.array([2.0, 2.0, 2.0, 2.0], dtype=object)
        pv = np.array([2.0, 2.0, 2.0, 2.0], dtype=np.float32)
        params = _valid_solver_params(
            bat_cap=0.0,
            soc_min=0.6,
            soc_max=0.9,
            soc_last=0.7,
        )
        res = solve_day(demand, pv, params)
        assert res.P_imp.tolist() == [0.0, 0.0, 0.0, 0.0]
        assert res.P_exp.tolist() == [0.0, 0.0, 0.0, 0.0]
        assert res.SOC.tolist() == [0.7, 0.7, 0.7, 0.7]
        _assert_no_neg_zero_and_json_safe(res)
        below_window = _valid_solver_params(soc_min=0.6, soc_max=0.9, soc_last=0.2)
        assert solve_day(demand, pv, below_window).SOC.tolist() == [0.6] * 4

        # Also accepts plain Python lists
        res_list = solve_day([1.0, 2.0], [3.0, 0.0], _valid_solver_params())  # type: ignore[arg-type]
        _assert_no_neg_zero_and_json_safe(res_list)

    def test_solve_day_and_solve_year_caller_immutability(self) -> None:
        demand = np.full(8760, 2.0)
        pv = np.full(8760, 1.0)
        demand_copy = demand.copy()
        pv_copy = pv.copy()

        year_res = solve_year(demand, pv, _valid_solver_params())
        assert len(year_res) == 365
        assert np.array_equal(demand, demand_copy)
        assert np.array_equal(pv, pv_copy)
        _assert_no_neg_zero_and_json_safe(year_res[0])

    def test_solve_year_carries_the_battery_charge_across_midnight(self) -> None:
        # 2 kW of demand; PV gives a 3 kW surplus for one hour, on the first day only.
        demand = np.full(8760, 2.0)
        pv = np.zeros(8760)
        pv[22] = 5.0
        params = _valid_solver_params(soc_min=0.1, soc_max=0.9, soc_last=0.1)

        dark = solve_year(demand, np.zeros(8760), params)
        assert sum(day.B_dis_est.sum() for day in dark) == 0.0

        days = solve_year(demand, pv, params)
        charged = np.concatenate([day.B_ch_est for day in days])
        discharged = np.concatenate([day.B_dis_est for day in days])
        soc = np.concatenate([day.SOC for day in days])
        capacity = params.bat_cap * params.bat_factor
        flow = charged * params.bat_ch_eff - discharged / params.bat_disch_eff
        assert np.diff(soc, prepend=0.1) == pytest.approx(flow / capacity, abs=1e-9)
        # The second day only gives back what the first one stored.
        assert days[1].B_dis_est.sum() > 0.0
        assert discharged.sum() == pytest.approx(
            charged.sum() * params.bat_ch_eff * params.bat_disch_eff
        )

    def test_solve_day_and_year_reject_invalid_inputs(self) -> None:
        params = _valid_solver_params()
        with pytest.raises(ValueError, match="SolverParams"):
            solve_day(np.ones(24), np.ones(24), "bad")  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="1-D"):
            solve_day(np.ones((2, 12)), np.ones(24), params)
        with pytest.raises(ValueError, match="non-empty"):
            solve_day(np.array([]), np.array([]), params)
        with pytest.raises(ValueError, match="boolean dtype"):
            solve_day(np.array([True, False]), np.array([1.0, 1.0]), params)
        with pytest.raises(ValueError, match="finite"):
            solve_day(np.array([1.0, np.nan]), np.array([1.0, 1.0]), params)
        with pytest.raises(ValueError, match="non-negative"):
            solve_day(np.array([1.0, -0.1]), np.array([1.0, 1.0]), params)
        with pytest.raises(ValueError, match="must match"):
            solve_day(np.ones(24), np.ones(12), params)
        with pytest.raises(ValueError, match="1-D numeric sequence"):
            solve_day("123", np.ones(3), params)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="1-D numeric sequence"):
            solve_day(123, np.ones(3), params)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="non-empty"):
            solve_day([], [], params)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="8760"):
            solve_year(np.ones(24), np.ones(24), params)
        with pytest.raises(ValueError, match="overflowed"):
            solve_day(
                np.array([0.0]),
                np.array([1e308]),
                _valid_solver_params(pv_factor=10.0),
            )

    def test_solver_params_rejects_bad_bounds_and_types(self) -> None:
        for bad in _BAD_FLOATS:
            with pytest.raises(ValueError):
                solve_day(np.ones(2), np.ones(2), _valid_solver_params(pv_factor=bad))
        for bad_int in [True, False, -1, 1.5, 10**400, "2"]:
            with pytest.raises(ValueError):
                solve_day(
                    np.ones(2),
                    np.ones(2),
                    _valid_solver_params(bat_cycle=bad_int),
                )
        with pytest.raises(ValueError, match=r"\[0, 1\]"):
            solve_day(np.ones(2), np.ones(2), _valid_solver_params(soc_max=1.2))
        with pytest.raises(ValueError, match="cannot exceed"):
            solve_day(
                np.ones(2),
                np.ones(2),
                _valid_solver_params(soc_min=0.8, soc_max=0.2),
            )
        with pytest.raises(ValueError, match="sim_power_use"):
            solve_day(np.ones(2), np.ones(2), _valid_solver_params(sim_power_use=1.5))
        with pytest.raises(ValueError, match="strictly positive"):
            solve_day(np.ones(2), np.ones(2), _valid_solver_params(bat_ch_eff=0.0))
        with pytest.raises(ValueError, match=r"\(0, 1\]"):
            solve_day(np.ones(2), np.ones(2), _valid_solver_params(bat_disch_eff=1.1))
        with pytest.raises(ValueError, match="overflowed"):
            solve_day(
                np.ones(2),
                np.ones(2),
                _valid_solver_params(bat_cap=1e308, bat_factor=10.0),
            )
        with pytest.raises(ValueError, match="Daily cycle budget overflowed"):
            solve_day(
                np.ones(2),
                np.ones(2),
                _valid_solver_params(bat_cap=1e308, bat_cycle=10),
            )

    def test_solve_building_year_and_day_reference_and_rejections(self) -> None:
        inp = _valid_troef_solver_input(
            n=48,
            prices_import=[-0.05] * 48,
            prices_export=[-0.01] * 48,
            bat_cycle=0,  # unlimited cycles branch
        )
        orig_demand = list(inp.demand)
        res_all = solve_building_year(inp)
        assert len(res_all.p_import) == 48
        assert inp.demand == orig_demand
        _assert_no_neg_zero_and_json_safe(res_all)

        res_day0 = solve_building_day(inp, 0)
        res_day1 = solve_building_day(inp, 1)
        assert len(res_day0.p_import) == 24
        assert len(res_day1.p_import) == 24
        _assert_no_neg_zero_and_json_safe(res_day0)
        _assert_no_neg_zero_and_json_safe(res_day1)

        # Numpy 1-D arrays also accepted in TroefSolverInput
        np_inp = _valid_troef_solver_input(
            n=24,
            demand=np.full(24, 2.0),  # type: ignore[arg-type]
            pv=np.full(24, 2.0),  # type: ignore[arg-type]
        )
        res_np = solve_building_day(np_inp, 0)
        _assert_no_neg_zero_and_json_safe(res_np)

        # Invalid day_index cases
        for bad_day in [-1, True, 1.5, 2, 10**400]:
            with pytest.raises(ValueError):
                solve_building_day(inp, bad_day)  # type: ignore[arg-type]

        # Invalid TroefSolverInput cases
        with pytest.raises(ValueError, match="TroefSolverInput"):
            solve_building_year("bad")  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="identical lengths"):
            solve_building_year(_valid_troef_solver_input(n=24, pv=[1.0] * 12))
        with pytest.raises(ValueError, match="1-D"):
            solve_building_year(
                _valid_troef_solver_input(n=24, demand=np.ones((2, 12)))  # type: ignore[arg-type]
            )
        with pytest.raises(ValueError, match="non-empty"):
            solve_building_year(
                _valid_troef_solver_input(n=24, demand=np.array([]))  # type: ignore[arg-type]
            )
        with pytest.raises(ValueError, match="boolean dtype"):
            solve_building_year(
                _valid_troef_solver_input(n=24, demand=np.array([True] * 24))  # type: ignore[arg-type]
            )
        with pytest.raises(ValueError, match="1-D numeric sequence"):
            solve_building_year(
                _valid_troef_solver_input(n=24, demand="abc")  # type: ignore[arg-type]
            )
        with pytest.raises(ValueError, match="1-D numeric sequence"):
            solve_building_year(
                _valid_troef_solver_input(n=24, demand=123)  # type: ignore[arg-type]
            )
        with pytest.raises(ValueError, match="non-empty"):
            solve_building_year(_valid_troef_solver_input(n=24, demand=[]))
        with pytest.raises(ValueError, match=r"\(0, 1\]"):
            solve_building_year(_valid_troef_solver_input(bat_ch_eff=1.2))
        with pytest.raises(ValueError, match="strictly positive"):
            solve_building_year(_valid_troef_solver_input(bat_disch_eff=0.0))
        with pytest.raises(ValueError, match=r"\[0, 1\]"):
            solve_building_year(_valid_troef_solver_input(soc_max=1.5))
        with pytest.raises(ValueError, match="cannot exceed"):
            solve_building_year(
                _valid_troef_solver_input(soc_min=0.8, soc_max=0.2, soc_last=0.5)
            )
        with pytest.raises(ValueError, match="must be within"):
            solve_building_year(
                _valid_troef_solver_input(soc_min=0.2, soc_max=0.8, soc_last=0.9)
            )
        with pytest.raises(ValueError, match="overflowed"):
            solve_building_year(_valid_troef_solver_input(bat_cap=1e308, bat_cycle=10))

    def test_fuzz_invariants_building_solvers(self) -> None:
        rng = random.Random(25800258)
        for _ in range(30):
            horizon = 24
            demand = [round(rng.uniform(0.0, 10.0), 3) for _ in range(horizon)]
            pv = [round(rng.uniform(0.0, 10.0), 3) for _ in range(horizon)]
            soc_min = round(rng.uniform(0.0, 0.3), 2)
            soc_max = round(rng.uniform(0.6, 1.0), 2)
            soc_last = round(rng.uniform(soc_min, soc_max), 2)
            bat_cap = rng.choice([0.0, round(rng.uniform(2.0, 25.0), 2)])
            bat_rate = round(rng.uniform(0.0, 8.0), 2)
            ch_eff = round(rng.uniform(0.75, 1.0), 2)
            dis_eff = round(rng.uniform(0.75, 1.0), 2)
            bat_cycle = rng.randint(0, 5)
            p_contract = 100.0  # non-binding so exact power balance holds

            # Legacy solve_day invariants
            params = SolverParams(
                pv_factor=1.0,
                bat_factor=1.0,
                bat_cycle=bat_cycle,
                soc_max=soc_max,
                soc_min=soc_min,
                soc_last=soc_last,
                sim_power_use=round(rng.uniform(0.0, 1.0), 2),
                sim_power_contract=p_contract,
                bat_cap=bat_cap,
                bat_lim_rate=bat_rate,
                bat_ch_eff=ch_eff,
                bat_disch_eff=dis_eff,
            )
            day_res = solve_day(np.asarray(demand), np.asarray(pv), params)
            _assert_no_neg_zero_and_json_safe(day_res)

            for t in range(horizon):
                lhs = demand[t] - pv[t]
                rhs = (
                    day_res.P_imp[t]
                    - day_res.P_exp[t]
                    + day_res.B_dis_est[t]
                    - day_res.B_ch_est[t]
                )
                assert lhs == pytest.approx(rhs, abs=1e-9)
                assert day_res.B_ch_est[t] == 0.0 or day_res.B_dis_est[t] == 0.0
                assert day_res.P_imp[t] == 0.0 or day_res.P_exp[t] == 0.0
                assert soc_min - 1e-12 <= day_res.SOC[t] <= soc_max + 1e-12
            if bat_cap > 0.0 and bat_rate > 0.0:
                used = math.fsum(day_res.B_ch_est.tolist() + day_res.B_dis_est.tolist())
                assert used <= bat_cycle * params.sim_power_use * bat_cap + 1e-9

            # New solve_building_year invariants
            inp = TroefSolverInput(
                demand=demand,
                pv=pv,
                prices_import=[0.25] * horizon,
                prices_export=[0.08] * horizon,
                bat_cap=bat_cap,
                bat_lim_rate=bat_rate,
                bat_ch_eff=ch_eff,
                bat_disch_eff=dis_eff,
                soc_max=soc_max,
                soc_min=soc_min,
                soc_last=soc_last,
                bat_cycle=bat_cycle,
                sim_power_contract=p_contract,
            )
            new_res = solve_building_year(inp)
            _assert_no_neg_zero_and_json_safe(new_res)

            has_bat = bat_cap > 0.0 and bat_rate > 0.0
            for t in range(horizon):
                lhs = demand[t] - pv[t]
                rhs = (
                    new_res.p_import[t]
                    - new_res.p_export[t]
                    + new_res.b_discharge[t]
                    - new_res.b_charge[t]
                )
                assert lhs == pytest.approx(rhs, abs=1e-9)
                assert new_res.b_charge[t] == 0.0 or new_res.b_discharge[t] == 0.0
                assert new_res.p_import[t] == 0.0 or new_res.p_export[t] == 0.0
                if has_bat:
                    assert (
                        soc_min * bat_cap - 1e-9
                        <= new_res.soc[t]
                        <= soc_max * bat_cap + 1e-9
                    )
                else:
                    assert new_res.soc[t] == 0.0
            if has_bat and bat_cycle > 0:
                assert math.fsum(new_res.b_charge) <= bat_cycle * bat_cap + 1e-9


# ---------------------------------------------------------------------------
# 6. Hardening tests for troef_building_kpis.py
# ---------------------------------------------------------------------------


class TestTroefBuildingKpisHardening:
    def test_legacy_api_reference_active_battery_zero_denoms_and_neg_zero(self) -> None:
        demand = np.full(24, 4.0)
        pv = np.full(24, 2.0)
        day = _valid_daily_dispatch(
            length=24,
            P_imp=np.full(24, 2.0),
            P_exp=np.full(24, 0.0),
            B_ch_est=np.full(24, 1.0),
            B_dis_est=np.full(24, 1.0),
        )
        res = compute_kpis(
            demand,
            pv,
            [day],
            bat_cap_kwh=10.0,
            energy_price=-0.0,
        )
        assert isinstance(res, KpiResult)
        assert res.SC == pytest.approx(1.0)
        assert res.SS == pytest.approx(0.5)
        assert res.BESS == pytest.approx(48.0 / 7300.0)
        assert res.FP == pytest.approx(1.0 - res.BESS)
        assert res.Cap == 10.0
        assert res.Cost == 0.0
        _assert_no_neg_zero_and_json_safe(res)

        # Zero demand & zero PV -> SC=0, SS=0
        zero_day = _valid_daily_dispatch(
            length=24,
            P_imp=np.zeros(24),
            P_exp=np.zeros(24),
            B_ch_est=np.zeros(24),
            B_dis_est=np.zeros(24),
        )
        res_zero = compute_kpis(np.zeros(24), np.zeros(24), [zero_day], bat_cap_kwh=0.0)
        assert isinstance(res_zero, KpiResult)
        assert res_zero.SC == 0.0
        assert res_zero.SS == 0.0
        assert res_zero.BESS == 0.0
        assert res_zero.FP == 1.0
        _assert_no_neg_zero_and_json_safe(res_zero)

    def test_new_api_reference_prices_bess_fsum_and_neg_zero(self) -> None:
        # Active battery + prices + fsum cancellation precision
        pv = [2.0, 4.0, 0.0]
        p_exp = [0.0, 1e16, 0.0]
        demand = [2.0, 2.0, 2.0]
        p_imp = [1e16, 0.0, 1.0]
        b_charge = [0.0, 365.0, 0.0]
        prices_imp = [1.0, 1.0, 1.0]
        prices_exp = [1.0, 1.0, 1.0]

        res = compute_kpis(
            pv=pv,
            p_export=p_exp,
            demand=demand,
            p_import=p_imp,
            bat_cap=10.0,
            b_charge=b_charge,
            prices_import=prices_imp,
            prices_export=prices_exp,
        )
        assert isinstance(res, TroefKpiResult)
        assert res.bess == 0.1
        assert res.cost == 1.0  # fsum preserves 1.0 across 1e16 cancellation!
        _assert_no_neg_zero_and_json_safe(res)

        # -0.0 cost normalized to 0.0, zero PV & zero import handled
        res_zero = compute_kpis(
            pv=[0.0, 0.0],
            p_export=[0.0001, 0.0],
            demand=[0.0, 0.0],
            p_import=[0.0, 0.0],
            bat_cap=0.0,
            prices_import=[0.2, 0.2],
            prices_export=[1.0, 0.0],
        )
        assert isinstance(res_zero, TroefKpiResult)
        assert res_zero.sc == 0.0
        assert res_zero.ss == 0.0
        assert res_zero.fp == 0.0
        assert res_zero.cap == 0.0
        assert res_zero.cost == 0.0
        _assert_no_neg_zero_and_json_safe(res_zero)

    def test_compute_kpis_rejects_missing_mismatched_and_invalid_inputs(self) -> None:
        # Missing required arguments
        with pytest.raises(ValueError, match="Legacy API requires"):
            compute_kpis(demand=np.ones(24), pv=np.ones(24))
        with pytest.raises(ValueError, match="New API requires"):
            compute_kpis(p_export=[0.0], pv=[1.0])

        # Legacy rejections
        day = _valid_daily_dispatch(length=24)
        with pytest.raises(ValueError, match="non-empty sequence"):
            compute_kpis(np.ones(24), np.ones(24), [], bat_cap_kwh=0.0)
        with pytest.raises(ValueError, match="non-empty sequence"):
            compute_kpis(
                np.ones(24),
                np.ones(24),
                "bad",  # type: ignore[arg-type]
                bat_cap_kwh=0.0,
            )
        with pytest.raises(ValueError, match="DailyDispatchResult"):
            compute_kpis(
                np.ones(24),
                np.ones(24),
                [object()],  # type: ignore[list-item]
                bat_cap_kwh=0.0,
            )
        with pytest.raises(ValueError, match="does not match"):
            compute_kpis(np.ones(48), np.ones(48), [day], bat_cap_kwh=0.0)
        with pytest.raises(ValueError, match="overflowed"):
            compute_kpis(
                np.full(24, 1e308),
                np.zeros(24),
                [_valid_daily_dispatch(length=24, P_imp=np.full(24, 1e308))],
                bat_cap_kwh=0.0,
            )
        with pytest.raises(ValueError, match="overflowed"):
            compute_kpis(
                np.array([1e308]),
                np.array([0.0]),
                [_valid_daily_dispatch(length=1, P_imp=np.array([1e308]))],
                bat_cap_kwh=0.0,
                energy_price=10.0,
            )

        # New API rejections
        with pytest.raises(ValueError, match="both be provided"):
            compute_kpis(
                pv=[1.0],
                p_export=[0.0],
                demand=[1.0],
                p_import=[0.0],
                bat_cap=0.0,
                prices_import=[0.2],
            )
        with pytest.raises(ValueError, match="does not match expected"):
            compute_kpis(
                pv=[1.0, 2.0],
                p_export=[0.0],
                demand=[1.0, 2.0],
                p_import=[0.0, 0.0],
                bat_cap=0.0,
            )
        with pytest.raises(ValueError, match="1-D"):
            compute_kpis(
                pv=np.ones((2, 2)),
                p_export=[0.0, 0.0],
                demand=[1.0, 1.0],
                p_import=[0.0, 0.0],
                bat_cap=0.0,
            )
        with pytest.raises(ValueError, match="non-empty"):
            compute_kpis(
                pv=np.array([]),
                p_export=[],
                demand=[],
                p_import=[],
                bat_cap=0.0,
            )
        with pytest.raises(ValueError, match="boolean dtype"):
            compute_kpis(
                pv=np.array([True, False]),
                p_export=[0.0, 0.0],
                demand=[1.0, 1.0],
                p_import=[0.0, 0.0],
                bat_cap=0.0,
            )
        with pytest.raises(ValueError, match="1-D numeric sequence"):
            compute_kpis(
                pv="12",  # type: ignore[arg-type]
                p_export=[0.0, 0.0],
                demand=[1.0, 1.0],
                p_import=[0.0, 0.0],
                bat_cap=0.0,
            )
        with pytest.raises(ValueError, match="1-D numeric sequence"):
            compute_kpis(
                pv=123,  # type: ignore[arg-type]
                p_export=[0.0, 0.0],
                demand=[1.0, 1.0],
                p_import=[0.0, 0.0],
                bat_cap=0.0,
            )
        with pytest.raises(ValueError, match="non-empty"):
            compute_kpis(
                pv=[],
                p_export=[],
                demand=[],
                p_import=[],
                bat_cap=0.0,
            )
        with pytest.raises(ValueError, match="non-finite"):
            compute_kpis(
                pv=[1.0],
                p_export=[0.0],
                demand=[1.0],
                p_import=[1e308],
                bat_cap=0.0,
                prices_import=[10.0],
                prices_export=[0.0],
            )

    @pytest.mark.parametrize("bad", [*_BAD_FLOATS, -0.1])
    def test_rejects_bad_numeric_inputs_both_apis(self, bad: Any) -> None:
        day = _valid_daily_dispatch(length=2)
        with pytest.raises(ValueError):
            compute_kpis([1.0, bad], [1.0, 1.0], [day], bat_cap_kwh=0.0)
        with pytest.raises(ValueError):
            compute_kpis(
                pv=[1.0, bad],
                p_export=[0.0, 0.0],
                demand=[1.0, 1.0],
                p_import=[0.0, 0.0],
                bat_cap=0.0,
            )
        if bad is not None:
            with pytest.raises(ValueError):
                compute_kpis([1.0, 1.0], [1.0, 1.0], [day], bat_cap_kwh=bad)
            with pytest.raises(ValueError):
                compute_kpis(
                    pv=[1.0, 1.0],
                    p_export=[0.0, 0.0],
                    demand=[1.0, 1.0],
                    p_import=[0.0, 0.0],
                    bat_cap=bad,
                )
        else:
            # bat_cap_kwh=None and bat_cap=None default cleanly to 0.0
            res_leg = compute_kpis([1.0, 1.0], [1.0, 1.0], [day], bat_cap_kwh=None)
            assert isinstance(res_leg, KpiResult) and res_leg.Cap == 0.0
            res_new = compute_kpis(
                pv=[1.0, 1.0],
                p_export=[0.0, 0.0],
                demand=[1.0, 1.0],
                p_import=[0.0, 0.0],
                bat_cap=None,
            )
            assert isinstance(res_new, TroefKpiResult) and res_new.bess == 0.0

    def test_end_to_end_solver_to_kpi_pipelines(self) -> None:
        # Legacy end-to-end (8760h)
        demand = np.tile(np.array([1.0] * 8 + [3.0] * 10 + [2.0] * 6), 365)
        pv = np.tile(np.array([0.0] * 8 + [5.0] * 8 + [0.0] * 8), 365)
        params = _valid_solver_params(bat_cap=12.0, bat_lim_rate=4.0)
        year_results = solve_year(demand, pv, params)
        legacy_kpis = compute_kpis(demand, pv, year_results, bat_cap_kwh=12.0)
        assert isinstance(legacy_kpis, KpiResult)
        assert 0.0 <= legacy_kpis.SC <= 1.0
        assert 0.0 <= legacy_kpis.SS <= 1.0
        assert 0.0 <= legacy_kpis.BESS <= 1.0
        _assert_no_neg_zero_and_json_safe(legacy_kpis)

        # New end-to-end (24h)
        inp = _valid_troef_solver_input(n=24)
        res = solve_building_day(inp, 0)
        new_kpis = compute_kpis(
            pv=inp.pv,
            p_export=res.p_export,
            demand=inp.demand,
            p_import=res.p_import,
            bat_cap=inp.bat_cap,
            b_charge=res.b_charge,
            prices_import=inp.prices_import,
            prices_export=inp.prices_export,
        )
        assert isinstance(new_kpis, TroefKpiResult)
        assert 0.0 <= new_kpis.sc <= 1.0
        assert 0.0 <= new_kpis.ss <= 1.0
        _assert_no_neg_zero_and_json_safe(new_kpis)
