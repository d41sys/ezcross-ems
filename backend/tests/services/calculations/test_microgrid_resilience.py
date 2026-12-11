"""Unit and annual-horizon tests for microgrid_resilience pure calculation engine."""

from __future__ import annotations

import ast
import math
from pathlib import Path
from typing import Any

import pytest

from app.services.calculations import microgrid_resilience as mr
from app.services.calculations.microgrid_resilience import (
    evaluate_microgrid_resilience,
    evaluate_outage_survivability_sweep,
    evaluate_reserve_and_n_minus_1,
    simulate_islanding_outage,
)

_ALLOWED_IMPORTS = frozenset({"__future__", "math", "collections.abc", "typing"})


# ---------------------------------------------------------------------------
# AST stdlib purity & numerical discipline checks
# ---------------------------------------------------------------------------
def test_ast_stdlib_purity_and_no_bare_sum() -> None:
    module_path = Path(mr.__file__)
    source = module_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(module_path))

    imported_modules: set[str] = set()
    bare_sum_calls: list[int] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported_modules.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.module is not None:
                imported_modules.add(node.module)
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id == "sum":
                bare_sum_calls.append(node.lineno)

    assert imported_modules <= _ALLOWED_IMPORTS, (
        f"Unexpected imports found: {imported_modules - _ALLOWED_IMPORTS}"
    )
    assert bare_sum_calls == [], f"Bare sum() calls found on lines: {bare_sum_calls}"


# ---------------------------------------------------------------------------
# simulate_islanding_outage tests
# ---------------------------------------------------------------------------
def test_islanding_pv_bess_generator_dispatch_and_conservation() -> None:
    # 6-hour outage with PV surplus mid-window, then evening deficit hitting BESS + gen + unserved
    payload: dict[str, Any] = {
        "critical_load_kw": [50.0, 50.0, 40.0, 100.0, 100.0, 100.0],
        "pv_available_kw": [10.0, 150.0, 140.0, 0.0, 0.0, 0.0],
        "dt_hours": 1.0,
        "voll_eur_per_kwh": 12.5,
        "bess": {
            "capacity_kwh": 100.0,
            "initial_soc": 0.5,
            "min_soc": 0.1,
            "max_soc": 0.9,
            "max_charge_kw": 60.0,
            "max_discharge_kw": 80.0,
            "charge_efficiency": 0.9,
            "discharge_efficiency": 0.9,
        },
        "generator": {
            "rated_kw": 40.0,
            "min_load_kw": 0.0,
            "fuel_reserve_kwh_e": 50.0,
        },
    }
    res = simulate_islanding_outage(payload)

    assert res["energy_balance_closed"] is True
    assert res["bess_balance_closed"] is True
    assert res["fuel_balance_closed"] is True
    assert res["energy_conservation_error_kwh"] < 1e-11
    assert res["total_critical_kwh"] == pytest.approx(440.0, rel=1e-12)
    assert res["served_kwh"] + res["unserved_energy_kwh"] == pytest.approx(
        res["total_critical_kwh"], rel=1e-12
    )
    assert res["pv_to_load_kwh"] + res["bess_charged_kwh"] + res[
        "pv_curtailed_kwh"
    ] == pytest.approx(res["total_pv_available_kwh"], rel=1e-12)
    assert res["pv_curtailed_kwh"] > 0.0
    assert res["bess_discharged_kwh"] > 0.0
    assert res["generator_kwh"] == pytest.approx(50.0, rel=1e-12)
    assert res["fuel_remaining_kwh_e"] == pytest.approx(0.0, abs=1e-12)
    assert res["fuel_exhausted"] is True
    assert res["unserved_energy_kwh"] > 0.0
    assert res["survived_full_outage"] is False
    # First 4 hours (indices 0,1,2,3) survive: hour 3 needs 100kW = 72kW BESS + 28kW gen
    # Hour 4 needs 100kW, BESS empty, gen has 22kWh left -> 78kW unserved -> hours_survived == 4.0
    assert res["hours_survived"] == pytest.approx(4.0, rel=1e-12)
    assert res["voll_avoided_eur"] == pytest.approx(res["served_kwh"] * 12.5, rel=1e-12)
    assert res["voll_cost_eur"] == pytest.approx(
        res["unserved_energy_kwh"] * 12.5, rel=1e-12
    )
    assert len(res["unserved_kw"]) == 6
    assert len(res["soc_trace"]) == 6
    assert res["final_soc"] == pytest.approx(0.1, rel=1e-12)


def test_islanding_bess_only_blackout_at_min_soc() -> None:
    # 100 kWh BESS, initial_soc=0.6, min_soc=0.1 => 50 kWh internal usable
    # discharge_efficiency=0.8 => 40 kWh AC usable => at 10 kW constant load, survives 4.0 hours
    res = simulate_islanding_outage(
        {
            "critical_load_kw": [10.0] * 10,
            "dt_hours": 1.0,
            "bess": {
                "capacity_kwh": 100.0,
                "initial_soc": 0.6,
                "min_soc": 0.1,
                "max_soc": 0.95,
                "max_charge_kw": 50.0,
                "max_discharge_kw": 50.0,
                "charge_efficiency": 0.95,
                "discharge_efficiency": 0.8,
            },
        }
    )

    assert res["hours_survived"] == pytest.approx(4.0, rel=1e-12)
    assert res["survived_full_outage"] is False
    assert res["served_kwh"] == pytest.approx(40.0, rel=1e-12)
    assert res["unserved_energy_kwh"] == pytest.approx(60.0, rel=1e-12)
    assert res["bess_discharged_kwh"] == pytest.approx(40.0, rel=1e-12)
    assert res["bess_losses_kwh"] == pytest.approx(10.0, rel=1e-12)
    assert res["final_soc"] == pytest.approx(0.1, rel=1e-12)
    assert res["critical_load_served_pct"] == pytest.approx(40.0, rel=1e-12)
    assert res["bess_balance_closed"] is True
    assert res["energy_balance_closed"] is True
    assert all(u == pytest.approx(0.0, abs=1e-12) for u in res["unserved_kw"][:4])
    assert all(u == pytest.approx(10.0, rel=1e-12) for u in res["unserved_kw"][4:])


def test_islanding_generator_liters_and_min_load_turndown() -> None:
    # 10 liters * 3.0 kWh/L = 30 kWh_e; min_load_kw=20 kW; load=10 kW/h
    # Hour 0: gen runs at 20 kW (10 kW to load, 10 kW excess), fuel left = 10 kWh_e
    # Hour 1: avail_gen_kw = 10 kW < min_load_kw (20 kW) => trips off, 10 kW unserved
    res = simulate_islanding_outage(
        {
            "critical_load_kw": [10.0, 10.0],
            "dt_hours": 1.0,
            "generator": {
                "rated_kw": 50.0,
                "min_load_kw": 20.0,
                "fuel_reserve_liters": 10.0,
                "kwh_per_liter": 3.0,
            },
        }
    )

    assert res["hours_survived"] == pytest.approx(1.0, rel=1e-12)
    assert res["survived_full_outage"] is False
    assert res["generator_kwh"] == pytest.approx(20.0, rel=1e-12)
    assert res["generator_to_load_kwh"] == pytest.approx(10.0, rel=1e-12)
    assert res["generator_excess_kwh"] == pytest.approx(10.0, rel=1e-12)
    assert res["fuel_remaining_kwh_e"] == pytest.approx(10.0, rel=1e-12)
    assert res["fuel_exhausted"] is False
    assert res["fuel_balance_closed"] is True
    assert res["energy_balance_closed"] is True
    assert res["final_soc"] is None
    assert res["soc_trace"] == []


def test_islanding_unlimited_chp_and_zero_load_and_no_timeseries() -> None:
    res_chp = simulate_islanding_outage(
        {
            "critical_load_kw": [25.0, 30.0, 20.0],
            "generator": {"rated_kw": 50.0},
            "include_timeseries": False,
        }
    )
    assert res_chp["survived_full_outage"] is True
    assert res_chp["hours_survived"] == pytest.approx(3.0, rel=1e-12)
    assert res_chp["fuel_remaining_kwh_e"] is None
    assert res_chp["fuel_exhausted"] is False
    assert res_chp["energy_balance_closed"] is True
    assert "unserved_kw" not in res_chp
    assert "soc_trace" not in res_chp

    res_zero = simulate_islanding_outage(
        {
            "critical_load_kw": [0.0, 0.0],
            "bess": {"capacity_kwh": 0.0, "initial_soc": 0.5},
        }
    )
    assert res_zero["survived_full_outage"] is True
    assert res_zero["critical_load_served_pct"] == pytest.approx(100.0)
    assert res_zero["voll_avoided_eur"] == pytest.approx(0.0)
    assert res_zero["final_soc"] == pytest.approx(0.5)
    assert res_zero["energy_balance_closed"] is True


def test_islanding_35040_step_15min_horizon_conservation() -> None:
    steps = 35_040  # full year at 15-min MTU (dt_hours=0.25)
    critical_load = [
        20.0 + 10.0 * math.sin(2.0 * math.pi * (i % 96) / 96.0) for i in range(steps)
    ]
    pv_avail = [
        max(0.0, 65.0 * math.sin(math.pi * ((i % 96) - 24) / 48.0))
        if 24 <= (i % 96) <= 72
        else 0.0
        for i in range(steps)
    ]

    res = simulate_islanding_outage(
        {
            "critical_load_kw": critical_load,
            "pv_available_kw": pv_avail,
            "dt_hours": 0.25,
            "include_timeseries": False,
            "bess": {
                "capacity_kwh": 300.0,
                "initial_soc": 0.5,
                "min_soc": 0.1,
                "max_soc": 0.95,
                "max_charge_kw": 100.0,
                "max_discharge_kw": 100.0,
                "charge_efficiency": 0.94,
                "discharge_efficiency": 0.93,
            },
            "generator": {
                "rated_kw": 35.0,
                "min_load_kw": 5.0,
                "fuel_reserve_kwh_e": 5000.0,
            },
        }
    )

    assert res["steps"] == steps
    assert res["outage_duration_hours"] == pytest.approx(8760.0, rel=1e-12)
    assert res["energy_balance_closed"] is True
    assert res["bess_balance_closed"] is True
    assert res["fuel_balance_closed"] is True
    assert math.isclose(
        res["served_kwh"] + res["unserved_energy_kwh"],
        res["total_critical_kwh"],
        rel_tol=1e-9,
        abs_tol=1e-12 * max(1.0, res["total_critical_kwh"]),
    )


def test_islanding_exact_sized_10mw_96_step_bess_survives_cleanly() -> None:
    # 10 MW constant critical load over 96 x 15-min steps (24 h = 240,000 kWh AC)
    # Exact BESS sizing introduces ~2e-9 kW FP drift on the final step; scaled
    # unserved tolerance must treat this as full survival while still catching
    # genuine deficits.
    load_kw = 10_000.0
    steps = 96
    dt_hours = 0.25
    eta_d = 0.95
    initial_soc = 0.9
    min_soc = 0.1
    exact_capacity_kwh = (load_kw * steps * dt_hours / eta_d) / (initial_soc - min_soc)

    exact_res = simulate_islanding_outage(
        {
            "critical_load_kw": [load_kw] * steps,
            "dt_hours": dt_hours,
            "bess": {
                "capacity_kwh": exact_capacity_kwh,
                "initial_soc": initial_soc,
                "min_soc": min_soc,
                "max_soc": 0.95,
                "max_charge_kw": load_kw,
                "max_discharge_kw": load_kw,
                "charge_efficiency": 0.95,
                "discharge_efficiency": eta_d,
            },
        }
    )

    assert exact_res["survived_full_outage"] is True
    assert exact_res["hours_survived"] == pytest.approx(24.0, rel=1e-12)
    assert exact_res["final_soc"] == pytest.approx(min_soc, rel=1e-12)
    assert exact_res["energy_balance_closed"] is True
    assert exact_res["bess_balance_closed"] is True

    # Slightly undersized BESS (1 kWh AC short) must still fail full outage
    short_capacity_kwh = ((load_kw * steps * dt_hours - 1.0) / eta_d) / (
        initial_soc - min_soc
    )
    short_res = simulate_islanding_outage(
        {
            "critical_load_kw": [load_kw] * steps,
            "dt_hours": dt_hours,
            "bess": {
                "capacity_kwh": short_capacity_kwh,
                "initial_soc": initial_soc,
                "min_soc": min_soc,
                "max_soc": 0.95,
                "max_charge_kw": load_kw,
                "max_discharge_kw": load_kw,
                "charge_efficiency": 0.95,
                "discharge_efficiency": eta_d,
            },
        }
    )
    assert short_res["survived_full_outage"] is False
    assert short_res["hours_survived"] == pytest.approx(23.75, rel=1e-12)
    assert short_res["unserved_energy_kwh"] == pytest.approx(1.0, rel=1e-9)

    # Matching sweep over MW-scale profile also reports 100% survival
    sweep_res = evaluate_outage_survivability_sweep(
        {
            "critical_load_kw": [load_kw] * (steps + 4),
            "outage_duration_hours": 24.0,
            "dt_hours": dt_hours,
            "bess": {
                "capacity_kwh": exact_capacity_kwh,
                "initial_soc": initial_soc,
                "min_soc": min_soc,
                "max_soc": 0.95,
                "max_charge_kw": load_kw,
                "max_discharge_kw": load_kw,
                "charge_efficiency": 0.95,
                "discharge_efficiency": eta_d,
            },
        }
    )
    assert sweep_res["survival_probability_pct"] == pytest.approx(100.0, rel=1e-12)
    assert sweep_res["min_hours_survived"] == pytest.approx(24.0, rel=1e-12)
    assert sweep_res["all_energy_balances_closed"] is True


# ---------------------------------------------------------------------------
# evaluate_outage_survivability_sweep tests
# ---------------------------------------------------------------------------
def _make_annual_8760_profiles() -> tuple[list[float], list[float]]:
    loads: list[float] = []
    pv: list[float] = []
    for h in range(8760):
        day = h // 24
        hour_of_day = h % 24
        seasonal = 0.55 + 0.45 * math.sin(2.0 * math.pi * (day - 80) / 365.0)
        diurnal_load = 18.0 + 6.0 * math.sin(2.0 * math.pi * (hour_of_day - 7) / 24.0)
        loads.append(diurnal_load)
        if 6 <= hour_of_day <= 18:
            solar = 55.0 * seasonal * math.sin(math.pi * (hour_of_day - 6) / 12.0)
        else:
            solar = 0.0
        pv.append(max(0.0, solar))
    return loads, pv


def test_annual_8760h_sweep_monotonic_with_bess_capacity() -> None:
    loads, pv = _make_annual_8760_profiles()

    def _run_for_capacity(cap_kwh: float) -> dict[str, Any]:
        return evaluate_outage_survivability_sweep(
            {
                "critical_load_kw": loads,
                "pv_available_kw": pv,
                "outage_duration_hours": 24.0,
                "dt_hours": 1.0,
                "stride": 24,
                "bess": {
                    "capacity_kwh": cap_kwh,
                    "initial_soc": 0.8,
                    "min_soc": 0.1,
                    "max_soc": 0.95,
                    "max_charge_kw": cap_kwh * 0.5,
                    "max_discharge_kw": cap_kwh * 0.5,
                    "charge_efficiency": 0.95,
                    "discharge_efficiency": 0.95,
                },
                "voll_eur_per_kwh": 15.0,
            }
        )

    small = _run_for_capacity(100.0)
    medium = _run_for_capacity(200.0)
    large = _run_for_capacity(400.0)

    for r in (small, medium, large):
        assert r["windows_evaluated"] == 365
        assert 0.0 <= r["survival_probability_pct"] <= 100.0
        assert r["all_energy_balances_closed"] is True
        assert (
            r["min_hours_survived"]
            <= r["p10_hours_survived"]
            <= r["p50_hours_survived"]
            <= r["p90_hours_survived"]
            <= r["max_hours_survived"]
        )
        assert r["expected_voll_avoided_eur"] > 0.0

    # Doubling BESS capacity monotonically improves survival probability, mean hours, and avoided VOLL
    assert small["survival_probability_pct"] < medium["survival_probability_pct"]
    assert medium["survival_probability_pct"] <= large["survival_probability_pct"]
    assert small["mean_hours_survived"] < medium["mean_hours_survived"]
    assert medium["mean_hours_survived"] <= large["mean_hours_survived"]
    assert small["expected_voll_avoided_eur"] < medium["expected_voll_avoided_eur"]
    assert medium["expected_voll_avoided_eur"] <= large["expected_voll_avoided_eur"]


def test_sweep_stride_1_full_8760_and_wrap_around_and_single_window() -> None:
    loads, pv = _make_annual_8760_profiles()
    full_sweep = evaluate_outage_survivability_sweep(
        {
            "critical_load_kw": loads,
            "pv_available_kw": pv,
            "outage_duration_hours": 12.0,
            "stride": 1,
            "bess": {"capacity_kwh": 250.0, "initial_soc": 0.8},
        }
    )
    assert full_sweep["windows_evaluated"] == 8760 - 12 + 1
    assert 0.0 <= full_sweep["survival_probability_pct"] <= 100.0
    assert full_sweep["all_energy_balances_closed"] is True

    # Wrap-around sweep on small circular profile
    wrap_res = evaluate_outage_survivability_sweep(
        {
            "critical_load_kw": [50.0, 10.0, 10.0, 50.0],
            "outage_duration_hours": 2.0,
            "stride": 1,
            "wrap_around": True,
            "bess": {
                "capacity_kwh": 80.0,
                "initial_soc": 1.0,
                "min_soc": 0.0,
                "max_soc": 1.0,
                "charge_efficiency": 1.0,
                "discharge_efficiency": 1.0,
            },
        }
    )
    assert wrap_res["windows_evaluated"] == 4
    # Window starting at index 3 wraps to [50.0, 50.0] = 100 kWh > 80 kWh BESS => worst!
    assert wrap_res["worst_start_step"] == 3
    assert wrap_res["worst_unserved_kwh"] == pytest.approx(20.0, rel=1e-12)
    assert wrap_res["survived_count"] == 3
    assert wrap_res["survival_probability_pct"] == pytest.approx(75.0, rel=1e-12)

    # Single-window sweep matches direct simulate_islanding_outage
    single = evaluate_outage_survivability_sweep(
        {
            "critical_load_kw": [20.0, 20.0, 20.0, 20.0],
            "outage_duration_hours": 1.0,
            "dt_hours": 0.25,
            "bess": {"capacity_kwh": 50.0, "initial_soc": 0.5},
        }
    )
    assert single["windows_evaluated"] == 1
    assert single["p10_hours_survived"] == single["p50_hours_survived"]
    assert single["p50_hours_survived"] == single["p90_hours_survived"]


def test_sweep_tie_breaks_worst_window_by_hours_survived() -> None:
    # Two windows with identical total unserved_kwh (10 kWh),
    # window 0 fails at step 1 (hours_survived=1), window 1 fails at step 0 (hours_survived=0).
    res = evaluate_outage_survivability_sweep(
        {
            "critical_load_kw": [0.0, 10.0, 0.0],
            "outage_duration_hours": 2.0,
            "stride": 1,
        }
    )
    assert res["worst_unserved_kwh"] == pytest.approx(10.0, rel=1e-12)
    assert res["worst_start_step"] == 1
    assert res["worst_hours_survived"] == pytest.approx(0.0, abs=1e-12)


# ---------------------------------------------------------------------------
# evaluate_reserve_and_n_minus_1 tests
# ---------------------------------------------------------------------------
def test_reserve_single_grid_forming_bess_passes_n0_fails_n1() -> None:
    res = evaluate_reserve_and_n_minus_1(
        {
            "critical_load_kw": 100.0,
            "pv_cloud_ramp_drop_kw": 20.0,
            "min_spinning_reserve_pct": 10.0,
            "assets": [
                {
                    "asset_id": "bess-1",
                    "kind": "bess",
                    "available_kw": 200.0,
                    "grid_forming": True,
                },
                {
                    "asset_id": "pv-1",
                    "kind": "pv",
                    "available_kw": 150.0,
                    "grid_forming": False,
                },
            ],
        }
    )

    # Required = 100 * 1.10 + 20 = 130 kW; PV does NOT count toward dispatchable capacity
    assert res["required_capacity_kw"] == pytest.approx(130.0, rel=1e-12)
    assert res["n0_available_dispatchable_kw"] == pytest.approx(200.0, rel=1e-12)
    assert res["n0_reserve_margin_kw"] == pytest.approx(70.0, rel=1e-12)
    assert res["n0_adequate"] is True
    assert res["n1_adequate"] is False
    assert res["n1_grid_forming_adequate"] is False
    assert res["binding_contingency_asset_id"] == "bess-1"
    assert res["n1_worst_reserve_margin_kw"] == pytest.approx(-130.0, rel=1e-12)
    assert res["n1_max_reserve_shortfall_kw"] == pytest.approx(130.0, rel=1e-12)


def test_reserve_dual_grid_forming_passes_n1_and_identifies_largest_unit() -> None:
    res = evaluate_reserve_and_n_minus_1(
        {
            "critical_load_kw": 100.0,
            "pv_cloud_ramp_drop_kw": 15.0,
            "min_spinning_reserve_pct": 10.0,
            "assets": [
                {
                    "asset_id": "bess-main",
                    "kind": "bess",
                    "available_kw": 250.0,
                    "grid_forming": True,
                },
                {
                    "asset_id": "chp-backup",
                    "kind": "chp",
                    "available_kw": 150.0,
                    "grid_forming": True,
                },
                {
                    "asset_id": "pv-roof",
                    "kind": "pv",
                    "available_kw": 120.0,
                },
            ],
        }
    )

    # Required = 100 * 1.1 + 15 = 125 kW
    # Losing bess-main leaves chp-backup (150 kW, GF) => margin = +25 kW (binding largest unit!)
    assert res["n0_adequate"] is True
    assert res["n1_adequate"] is True
    assert res["n1_grid_forming_adequate"] is True
    assert res["binding_contingency_asset_id"] == "bess-main"
    assert res["n1_worst_reserve_margin_kw"] == pytest.approx(25.0, rel=1e-12)
    assert res["n1_max_reserve_shortfall_kw"] == pytest.approx(0.0, abs=1e-12)
    assert len(res["contingencies"]) == 3


def test_reserve_grid_forming_loss_overrides_larger_grid_following_unit() -> None:
    res = evaluate_reserve_and_n_minus_1(
        {
            "critical_load_kw": 100.0,
            "assets": [
                {
                    "asset_id": "bess-gf",
                    "kind": "bess",
                    "available_kw": 150.0,
                    "grid_forming": True,
                },
                {
                    "asset_id": "gen-gfl",
                    "kind": "generator",
                    "available_kw": 300.0,
                    "grid_forming": False,
                },
            ],
        }
    )
    assert res["n0_adequate"] is True
    assert res["n1_adequate"] is False
    assert res["n1_grid_forming_adequate"] is False
    # Losing bess-gf leaves 0 GF units even though 300 kW > 110 kW required => bess-gf is binding
    assert res["binding_contingency_asset_id"] == "bess-gf"


def test_reserve_ramp_headroom_failure_and_empty_assets() -> None:
    ramp_res = evaluate_reserve_and_n_minus_1(
        {
            "critical_load_kw": 100.0,
            "pv_cloud_ramp_drop_kw": 40.0,
            "assets": [
                {
                    "asset_id": "chp-1",
                    "kind": "chp",
                    "available_kw": 200.0,
                    "grid_forming": True,
                    "ramp_headroom_kw": 25.0,
                },
                {
                    "asset_id": "chp-2",
                    "kind": "chp",
                    "available_kw": 200.0,
                    "grid_forming": True,
                    "ramp_headroom_kw": 25.0,
                },
            ],
        }
    )
    # N-0 ramp headroom = 50 >= 40 (adequate); N-1 ramp headroom = 25 < 40 (inadequate)
    assert ramp_res["n0_adequate"] is True
    assert ramp_res["n1_adequate"] is False
    assert ramp_res["n1_grid_forming_adequate"] is True

    empty_res = evaluate_reserve_and_n_minus_1({"critical_load_kw": 50.0, "assets": []})
    assert empty_res["n0_adequate"] is False
    assert empty_res["n1_adequate"] is False
    assert empty_res["n1_grid_forming_adequate"] is False
    assert empty_res["binding_contingency_asset_id"] is None
    assert empty_res["contingencies"] == []


@pytest.mark.parametrize("explicit_gf", [True, None])
def test_reserve_offline_zero_kw_asset_gets_no_grid_forming_credit(
    explicit_gf: bool | None,
) -> None:
    offline_gen: dict[str, Any] = {
        "asset_id": "gen-offline",
        "kind": "generator",
        "available_kw": 0.0,
    }
    if explicit_gf is not None:
        offline_gen["grid_forming"] = explicit_gf

    res = evaluate_reserve_and_n_minus_1(
        {
            "critical_load_kw": 100.0,
            "assets": [
                {
                    "asset_id": "bess-gf",
                    "kind": "bess",
                    "available_kw": 200.0,
                    "grid_forming": True,
                },
                {
                    "asset_id": "gen-gfl",
                    "kind": "generator",
                    "available_kw": 200.0,
                    "grid_forming": False,
                },
                offline_gen,
            ],
        }
    )

    # gen-offline has 0.0 kW available, so only bess-gf counts as a live GF unit
    assert res["n0_grid_forming_units"] == 1
    assert res["n0_grid_forming_adequate"] is True
    assert res["n0_adequate"] is True
    # Losing bess-gf leaves gen-gfl (200 kW, non-GF) + gen-offline (0 kW) => 0 live GF units
    assert res["n1_grid_forming_adequate"] is False
    assert res["n1_adequate"] is False
    assert res["binding_contingency_asset_id"] == "bess-gf"

    # Without any live GF unit, N-0 must also fail grid-forming adequacy
    n0_fail = evaluate_reserve_and_n_minus_1(
        {
            "critical_load_kw": 100.0,
            "assets": [
                {
                    "asset_id": "gen-gfl",
                    "kind": "generator",
                    "available_kw": 200.0,
                    "grid_forming": False,
                },
                offline_gen,
            ],
        }
    )
    assert n0_fail["n0_grid_forming_units"] == 0
    assert n0_fail["n0_grid_forming_adequate"] is False
    assert n0_fail["n0_adequate"] is False


# ---------------------------------------------------------------------------
# evaluate_microgrid_resilience orchestrator tests
# ---------------------------------------------------------------------------
def test_orchestrator_verdicts_and_passthrough_without_silent_override() -> None:
    shared_bess = {
        "capacity_kwh": 200.0,
        "initial_soc": 0.9,
        "min_soc": 0.1,
        "max_soc": 0.95,
        "max_charge_kw": 100.0,
        "max_discharge_kw": 100.0,
    }
    dual_assets = [
        {"asset_id": "bess-1", "kind": "bess", "available_kw": 150.0},
        {"asset_id": "chp-1", "kind": "chp", "available_kw": 150.0},
    ]

    # 1. RESILIENT (shared BESS inherited by outage and sweep)
    resilient_input: dict[str, Any] = {
        "bess": shared_bess,
        "voll_eur_per_kwh": 20.0,
        "outage": {"critical_load_kw": [20.0] * 4},
        "sweep": {"critical_load_kw": [20.0] * 24, "outage_duration_hours": 4.0},
        "reserve": {"critical_load_kw": 50.0, "assets": dual_assets},
    }
    resilient = evaluate_microgrid_resilience(resilient_input)
    assert resilient["verdict"] == "RESILIENT"
    assert resilient["audit"]["energy_balance_closed"] is True
    assert resilient["audit"]["sweep_evaluated"] is True
    assert resilient["audit"]["sweep_energy_balances_closed"] is True
    assert resilient["audit"]["reasons"] == []
    assert resilient["outage"]["voll_eur_per_kwh"] == pytest.approx(20.0)
    # Input dicts were NOT mutated
    assert "bess" not in resilient_input["outage"]
    assert "bess" not in resilient_input["sweep"]

    # 2. Explicit sub-payload overrides (bess=None, voll_eur_per_kwh=0.0) are NEVER silently overridden
    no_override = evaluate_microgrid_resilience(
        {
            "bess": shared_bess,
            "voll_eur_per_kwh": 25.0,
            "outage": {
                "critical_load_kw": [50.0, 50.0],
                "bess": None,
                "voll_eur_per_kwh": 0.0,
            },
            "reserve": {"critical_load_kw": 50.0, "assets": dual_assets},
        }
    )
    assert no_override["outage"]["final_soc"] is None
    assert no_override["outage"]["unserved_energy_kwh"] == pytest.approx(100.0)
    assert no_override["outage"]["voll_cost_eur"] == pytest.approx(0.0)
    assert no_override["verdict"] == "AT_RISK"
    assert no_override["sweep"] is None
    assert no_override["audit"]["checks"]["sweep_meets_target"] is None

    # 3. PARTIAL (outage survives + N-0 passes, but N-1 fails with single GF asset)
    partial_n1 = evaluate_microgrid_resilience(
        {
            "bess": shared_bess,
            "outage": {"critical_load_kw": [20.0] * 4},
            "reserve": {
                "critical_load_kw": 50.0,
                "assets": [
                    {
                        "asset_id": "bess-only",
                        "kind": "bess",
                        "available_kw": 150.0,
                        "grid_forming": True,
                    }
                ],
            },
        }
    )
    assert partial_n1["verdict"] == "PARTIAL"
    assert any("N-1" in reason for reason in partial_n1["audit"]["reasons"])

    # 4. PARTIAL (sweep survival below target)
    partial_sweep = evaluate_microgrid_resilience(
        {
            "outage": {"critical_load_kw": [10.0] * 2, "bess": shared_bess},
            "sweep": {
                "critical_load_kw": [10.0, 10.0, 200.0, 200.0],
                "outage_duration_hours": 2.0,
                "bess": shared_bess,
            },
            "reserve": {"critical_load_kw": 50.0, "assets": dual_assets},
            "min_sweep_survival_pct": 95.0,
        }
    )
    assert partial_sweep["verdict"] == "PARTIAL"
    assert partial_sweep["audit"]["checks"]["sweep_meets_target"] is False

    # 5. AT_RISK (N-0 failure)
    at_risk = evaluate_microgrid_resilience(
        {
            "bess": shared_bess,
            "outage": {"critical_load_kw": [20.0] * 2},
            "reserve": {"critical_load_kw": 500.0, "assets": dual_assets},
        }
    )
    assert at_risk["verdict"] == "AT_RISK"
    assert any("N-0" in reason for reason in at_risk["audit"]["reasons"])


# ---------------------------------------------------------------------------
# Strict NaN / Inf / bool / domain validation tests
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "bad_payload",
    [
        "not-a-dict",
        {},
        {"critical_load_kw": []},
        {"critical_load_kw": "123"},
        {"critical_load_kw": [float("nan")]},
        {"critical_load_kw": [float("inf")]},
        {"critical_load_kw": [float("-inf")]},
        {"critical_load_kw": [True]},
        {"critical_load_kw": [-1.0]},
        {"critical_load_kw": [10.0], "pv_available_kw": [1.0, 2.0]},
        {"critical_load_kw": [10.0], "dt_hours": 0.0},
        {"critical_load_kw": [10.0], "dt_hours": True},
        {"critical_load_kw": [10.0], "voll_eur_per_kwh": -5.0},
        {"critical_load_kw": [10.0], "include_timeseries": 1},
        {"critical_load_kw": [10.0], "bess": {}},
        {"critical_load_kw": [10.0], "bess": {"capacity_kwh": -10.0}},
        {
            "critical_load_kw": [10.0],
            "bess": {"capacity_kwh": 100.0, "min_soc": 0.8, "max_soc": 0.2},
        },
        {
            "critical_load_kw": [10.0],
            "bess": {"capacity_kwh": 100.0, "initial_soc": 1.2},
        },
        {
            "critical_load_kw": [10.0],
            "bess": {"capacity_kwh": 100.0, "charge_efficiency": 0.0},
        },
        {
            "critical_load_kw": [10.0],
            "bess": {"capacity_kwh": 100.0, "discharge_efficiency": 1.1},
        },
        {"critical_load_kw": [10.0], "generator": {}},
        {
            "critical_load_kw": [10.0],
            "generator": {"rated_kw": 50.0, "min_load_kw": 60.0},
        },
        {
            "critical_load_kw": [10.0],
            "generator": {
                "rated_kw": 50.0,
                "fuel_reserve_kwh_e": 100.0,
                "fuel_reserve_liters": 20.0,
            },
        },
        {
            "critical_load_kw": [10.0],
            "generator": {
                "rated_kw": 50.0,
                "fuel_reserve_liters": 20.0,
                "kwh_per_liter": 0.0,
            },
        },
    ],
)
def test_islanding_validation_rejects_invalid_inputs(bad_payload: Any) -> None:
    with pytest.raises(ValueError):
        simulate_islanding_outage(bad_payload)


@pytest.mark.parametrize(
    "bad_payload",
    [
        {},
        {"critical_load_kw": [10.0, 10.0]},
        {"critical_load_kw": [10.0, 10.0], "outage_duration_hours": 0.0},
        {
            "critical_load_kw": [10.0, 10.0],
            "outage_duration_hours": 1.5,
            "dt_hours": 1.0,
        },
        {"critical_load_kw": [10.0, 10.0], "outage_duration_hours": 5.0},
        {"critical_load_kw": [10.0, 10.0], "outage_duration_hours": 1.0, "stride": 0},
        {
            "critical_load_kw": [10.0, 10.0],
            "outage_duration_hours": 1.0,
            "stride": True,
        },
        {
            "critical_load_kw": [10.0, 10.0],
            "pv_available_kw": [1.0],
            "outage_duration_hours": 1.0,
        },
    ],
)
def test_sweep_validation_rejects_invalid_inputs(bad_payload: Any) -> None:
    with pytest.raises(ValueError):
        evaluate_outage_survivability_sweep(bad_payload)


@pytest.mark.parametrize(
    "bad_payload",
    [
        {},
        {"assets": "bad", "critical_load_kw": 10.0},
        {"assets": []},
        {"assets": [], "critical_load_kw": -1.0},
        {"assets": [], "critical_load_kw": float("nan")},
        {"assets": [], "critical_load_kw": 10.0, "min_grid_forming_units": 0},
        {"assets": [], "critical_load_kw": 10.0, "min_grid_forming_units": True},
        {
            "critical_load_kw": 10.0,
            "assets": [{"asset_id": "", "kind": "bess", "available_kw": 10.0}],
        },
        {
            "critical_load_kw": 10.0,
            "assets": [
                {"asset_id": "a1", "kind": "bess", "available_kw": 10.0},
                {"asset_id": "a1", "kind": "chp", "available_kw": 10.0},
            ],
        },
        {
            "critical_load_kw": 10.0,
            "assets": [{"asset_id": "a1", "kind": "wind", "available_kw": 10.0}],
        },
        {
            "critical_load_kw": 10.0,
            "assets": [{"asset_id": "a1", "kind": "bess"}],
        },
        {
            "critical_load_kw": 10.0,
            "assets": [{"asset_id": "a1", "kind": "bess", "available_kw": True}],
        },
        {
            "critical_load_kw": 10.0,
            "assets": [
                {
                    "asset_id": "a1",
                    "kind": "bess",
                    "available_kw": 10.0,
                    "grid_forming": "yes",
                }
            ],
        },
    ],
)
def test_reserve_validation_rejects_invalid_inputs(bad_payload: Any) -> None:
    with pytest.raises(ValueError):
        evaluate_reserve_and_n_minus_1(bad_payload)


@pytest.mark.parametrize(
    "bad_payload",
    [
        {},
        {"outage": {"critical_load_kw": [10.0]}},
        {"reserve": {"critical_load_kw": 10.0, "assets": []}},
        {
            "outage": {"critical_load_kw": [10.0]},
            "reserve": {"critical_load_kw": 10.0, "assets": []},
            "min_sweep_survival_pct": 105.0,
        },
    ],
)
def test_orchestrator_validation_rejects_invalid_inputs(bad_payload: Any) -> None:
    with pytest.raises(ValueError):
        evaluate_microgrid_resilience(bad_payload)
