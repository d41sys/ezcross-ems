"""Comprehensive unit, LP-equivalence, stress, fuzz, and purity tests for AFIR EV hub engine."""

from __future__ import annotations

import ast
import copy
import math
import pathlib
import random
from typing import Any

import numpy as np
import pytest
from scipy.optimize import linprog  # type: ignore[import-untyped]

from app.services.calculations.afir_ev_charging_hub import (
    _cc_cv_max_deliverable_kwh,
    analyze_afir_ev_charging_hub,
    evaluate_afir_compliance,
    optimize_bess_booster_dispatch,
    simulate_ev_charging_sessions,
    size_bess_booster,
)

# ---------------------------------------------------------------------------
# Independent Dense Scipy HiGHS LP Reference Solver
# ---------------------------------------------------------------------------


def _solve_reference_lp(params: dict[str, Any]) -> float:
    """Build and solve the exact joint BESS booster dispatch LP via scipy HiGHS.

    Variables per step t in {0..T-1} (6*T + (T+1) + 1 total variables):
        0*T + t : p_imp[t]   in [0, grid_cap[t]]
        1*T + t : p_exp[t]   in [0, grid_export_cap]
        2*T + t : p_short[t] in [0, demand[t]]
        3*T + t : p_curt[t]  in [0, pv[t]]
        4*T + t : p_ch[t]    in [0, bess_ch_kw]
        5*T + t : p_dis[t]   in [0, bess_dis_kw]
        6*T + k : E[k]       for k in 0..T
        7*T + 1 : P_peak     in [0, max(grid_cap)]
    """
    demand = [float(x) for x in params["charging_demand_kw"]]
    horizon = len(demand)
    spot = [float(x) for x in params["spot_price_eur_per_kwh"]]
    pv = (
        [float(x) for x in params["pv_generation_kw"]]
        if params.get("pv_generation_kw") is not None
        else [0.0] * horizon
    )
    export_price = (
        [float(x) for x in params["export_price_eur_per_kwh"]]
        if params.get("export_price_eur_per_kwh") is not None
        else [0.0] * horizon
    )
    dt = float(params.get("dt_hours", 1.0))

    if params.get("grid_import_cap_profile_kw") is not None:
        grid_cap = [float(x) for x in params["grid_import_cap_profile_kw"]]
    else:
        grid_cap = [float(params["grid_import_cap_kw"])] * horizon

    export_cap = float(params.get("grid_export_cap_kw", 0.0))
    c_peak = float(params.get("peak_demand_charge_eur_per_kw", 0.0))
    voll = float(params.get("voll_eur_per_kwh", 5.0))
    curt_cost = float(params.get("curtailment_cost_eur_per_kwh", 0.0))

    e_cap = float(params.get("bess_capacity_kwh", 0.0))
    default_p = float(params.get("bess_power_kw", 0.0))
    p_ch_max = (
        float(params.get("bess_charge_power_kw", default_p)) if e_cap > 0.0 else 0.0
    )
    p_dis_max = (
        float(params.get("bess_discharge_power_kw", default_p)) if e_cap > 0.0 else 0.0
    )

    soc_min = float(params.get("soc_min_fraction", 0.10))
    soc_max = float(params.get("soc_max_fraction", 0.90))
    init_soc = float(
        params.get("initial_soc_fraction", min(soc_max, max(soc_min, 0.50)))
    )
    eta_c = float(params.get("charge_efficiency", 0.95))
    eta_d = float(params.get("discharge_efficiency", 0.95))
    sd = float(params.get("self_discharge_rate_per_hour", 0.0))
    gamma = (1.0 - sd) ** dt
    deg_half = 0.5 * float(params.get("degradation_cost_eur_per_kwh", 0.02))

    passive_term = init_soc * (gamma**horizon)
    term_min = (
        float(params["terminal_soc_min_fraction"])
        if params.get("terminal_soc_min_fraction") is not None
        else max(soc_min, min(soc_max, passive_term))
    )
    term_max = (
        float(params["terminal_soc_max_fraction"])
        if params.get("terminal_soc_max_fraction") is not None
        else soc_max
    )

    n_vars = 7 * horizon + 2
    idx_imp = 0
    idx_exp = horizon
    idx_short = 2 * horizon
    idx_curt = 3 * horizon
    idx_ch = 4 * horizon
    idx_dis = 5 * horizon
    idx_e = 6 * horizon
    idx_peak = 7 * horizon + 1

    c = np.zeros(n_vars, dtype=np.float64)
    bounds: list[tuple[float, float]] = [(0.0, 0.0)] * n_vars

    for t in range(horizon):
        c[idx_imp + t] = spot[t] * dt
        c[idx_exp + t] = -export_price[t] * dt
        c[idx_short + t] = voll * dt
        c[idx_curt + t] = curt_cost * dt
        c[idx_ch + t] = deg_half * dt
        c[idx_dis + t] = deg_half * dt

        bounds[idx_imp + t] = (0.0, grid_cap[t])
        bounds[idx_exp + t] = (0.0, export_cap)
        bounds[idx_short + t] = (0.0, demand[t])
        bounds[idx_curt + t] = (0.0, pv[t])
        bounds[idx_ch + t] = (0.0, p_ch_max)
        bounds[idx_dis + t] = (0.0, p_dis_max)

    bounds[idx_e + 0] = (init_soc * e_cap, init_soc * e_cap)
    for k in range(1, horizon):
        bounds[idx_e + k] = (soc_min * e_cap, soc_max * e_cap)
    bounds[idx_e + horizon] = (term_min * e_cap, term_max * e_cap)

    c[idx_peak] = c_peak
    bounds[idx_peak] = (0.0, max(grid_cap) if grid_cap else 0.0)

    # Equalities: 2 * horizon (AC bus balance + SoC transition)
    a_eq = np.zeros((2 * horizon, n_vars), dtype=np.float64)
    b_eq = np.zeros(2 * horizon, dtype=np.float64)
    for t in range(horizon):
        # p_imp - p_exp + p_short - p_curt - p_ch + p_dis = demand - pv
        a_eq[t, idx_imp + t] = 1.0
        a_eq[t, idx_exp + t] = -1.0
        a_eq[t, idx_short + t] = 1.0
        a_eq[t, idx_curt + t] = -1.0
        a_eq[t, idx_ch + t] = -1.0
        a_eq[t, idx_dis + t] = 1.0
        b_eq[t] = demand[t] - pv[t]

        # E[t+1] - gamma * E[t] - eta_c * dt * p_ch + (dt / eta_d) * p_dis = 0
        row = horizon + t
        a_eq[row, idx_e + t + 1] = 1.0
        a_eq[row, idx_e + t] = -gamma
        a_eq[row, idx_ch + t] = -eta_c * dt
        a_eq[row, idx_dis + t] = dt / eta_d
        b_eq[row] = 0.0

    # Inequalities: p_imp[t] - P_peak <= 0
    a_ub = np.zeros((horizon, n_vars), dtype=np.float64)
    b_ub = np.zeros(horizon, dtype=np.float64)
    for t in range(horizon):
        a_ub[t, idx_imp + t] = 1.0
        a_ub[t, idx_peak] = -1.0

    res = linprog(
        c,
        A_ub=a_ub,
        b_ub=b_ub,
        A_eq=a_eq,
        b_eq=b_eq,
        bounds=bounds,
        method="highs",
        options={
            "primal_feasibility_tolerance": 1e-10,
            "dual_feasibility_tolerance": 1e-10,
        },
    )
    assert res.success, f"Reference LP failed: {res.message}"
    return float(res.fun)


# ---------------------------------------------------------------------------
# 1. AST Purity & Static Contract Tests
# ---------------------------------------------------------------------------


def test_module_ast_purity_and_no_bare_sum() -> None:
    module_path = (
        pathlib.Path(__file__).resolve().parents[3]
        / "app"
        / "services"
        / "calculations"
        / "afir_ev_charging_hub.py"
    )
    source = module_path.read_text(encoding="utf-8")
    tree = ast.parse(source)

    allowed_imports = {
        "__future__",
        "collections.abc",
        "dataclasses",
        "heapq",
        "math",
        "typing",
    }
    banned_calls = {"sum", "open", "print", "eval", "exec", "compile", "__import__"}

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name in allowed_imports, f"Disallowed import: {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            assert node.module in allowed_imports, (
                f"Disallowed import-from: {node.module}"
            )
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                assert node.func.id not in banned_calls, (
                    f"Banned bare call {node.func.id!r} at line {node.lineno}"
                )


# ---------------------------------------------------------------------------
# 2. EU AFIR (2023/1804) Art. 3 & Art. 4 Compliance Tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("tier", "year", "ldv_req", "ldv_pts", "hdv_req", "hdv_pts"),
    [
        ("ten_t_core", 2025, 400.0, 1, 1400.0, 1),
        ("ten_t_core", 2027, 600.0, 2, 2800.0, 2),
        ("ten_t_core", 2030, 600.0, 2, 3600.0, 2),
        ("ten_t_core", 2035, 600.0, 2, 3600.0, 2),
        ("ten_t_comprehensive", 2025, 400.0, 1, 1400.0, 1),
        ("ten_t_comprehensive", 2027, 400.0, 1, 1400.0, 1),
        ("ten_t_comprehensive", 2030, 400.0, 1, 1400.0, 1),
        ("ten_t_comprehensive", 2035, 600.0, 2, 2800.0, 2),
    ],
)
def test_afir_milestones_exact_thresholds(
    tier: str,
    year: int,
    ldv_req: float,
    ldv_pts: int,
    hdv_req: float,
    hdv_pts: int,
) -> None:
    # Build exact compliant charger pools
    ldv_chargers = [150.0] * ldv_pts
    if math.fsum(ldv_chargers) < ldv_req:
        ldv_chargers.append(ldv_req - math.fsum(ldv_chargers))
    hdv_chargers = [350.0] * hdv_pts
    if math.fsum(hdv_chargers) < hdv_req:
        hdv_chargers.append(hdv_req - math.fsum(hdv_chargers))

    res = evaluate_afir_compliance(
        {
            "corridor_tier": tier,
            "milestone_year": year,
            "ldv_chargers_kw": ldv_chargers,
            "hdv_chargers_kw": hdv_chargers,
        }
    )
    assert res["overall_compliant"] is True
    assert res["total_required_pool_kw"] == pytest.approx(ldv_req + hdv_req)
    assert res["upgrade_recommendations"] == []
    assert len(res["milestone_roadmap"]) == 4

    # Dropping 10 kW from HDV pool breaks compliance with exact deficit
    hdv_short = list(hdv_chargers)
    hdv_short[-1] -= 10.0
    res_fail = evaluate_afir_compliance(
        {
            "corridor_tier": tier,
            "milestone_year": year,
            "ldv_chargers_kw": ldv_chargers,
            "hdv_chargers_kw": hdv_short,
        }
    )
    assert res_fail["overall_compliant"] is False
    hdv_rule = next(r for r in res_fail["rules"] if r["vehicle_class"] == "hdv")
    assert hdv_rule["compliant"] is False
    assert hdv_rule["pool_power_deficit_kw"] == pytest.approx(10.0)


def test_afir_safe_parking_mcs_and_bess_booster_ceiling_relief() -> None:
    # 2030 TEN-T Core hub with LDV 600 kW, HDV 3,600 kW (incl 1 MW MCS), 4x100 kW parking
    base_cfg: dict[str, Any] = {
        "corridor_tier": "ten_t_core",
        "milestone_year": 2030,
        "ldv_chargers_kw": [300.0, 300.0],
        "hdv_chargers_kw": [1000.0, 1000.0, 400.0, 400.0, 400.0, 400.0],
        "safe_parking_chargers_kw": [100.0, 100.0, 100.0, 100.0],
        "require_mcs": True,
        "min_mcs_points": 2,
        "grid_import_cap_kw": 2000.0,
        "bess_power_kw": 0.0,
    }
    res_no_bess = evaluate_afir_compliance(base_cfg)
    assert res_no_bess["overall_compliant"] is False
    assert res_no_bess["mcs_capable_points"] == 2
    assert res_no_bess["mcs_ready"] is True
    assert res_no_bess["total_required_pool_kw"] == pytest.approx(4600.0)
    assert res_no_bess["hub_power_ceiling_deficit_kw"] == pytest.approx(2600.0)
    assert any(
        u["rule_id"] == "hub_simultaneous_power_ceiling"
        for u in res_no_bess["upgrade_recommendations"]
    )

    # Adding 2,600 kW BESS booster eliminates the effective ceiling deficit
    res_with_bess = evaluate_afir_compliance({**base_cfg, "bess_power_kw": 2600.0})
    assert res_with_bess["overall_compliant"] is True
    assert res_with_bess["hub_power_ceiling_deficit_kw"] == pytest.approx(0.0)

    # Insufficient MCS & safe-parking bays trigger exact point deficits
    res_gaps = evaluate_afir_compliance(
        {
            "corridor_tier": "ten_t_core",
            "milestone_year": 2030,
            "ldv_chargers_kw": [100.0, 100.0, 100.0, 100.0],
            "hdv_chargers_kw": [350.0, 300.0],
            "safe_parking_chargers_kw": [100.0, 50.0],
            "require_mcs": True,
        }
    )
    assert res_gaps["overall_compliant"] is False
    by_cls = {r["vehicle_class"]: r for r in res_gaps["rules"]}
    assert by_cls["ldv"]["point_count_deficit"] == 2
    assert by_cls["hdv"]["point_count_deficit"] == 1
    assert by_cls["hdv_mcs"]["point_count_deficit"] == 1
    assert by_cls["hdv_overnight"]["point_count_deficit"] == 3


# ---------------------------------------------------------------------------
# 3. Multi-Class EV Session Fulfillment & Dynamic Power Sharing Tests
# ---------------------------------------------------------------------------


def test_cc_cv_taper_step_subdivision_invariance() -> None:
    """Exact continuous-time ODE integral must be invariant to step subdivision."""
    whole = _cc_cv_max_deliverable_kwh(
        soc=0.65,
        target_soc=0.95,
        battery_capacity_kwh=100.0,
        vehicle_max_kw=200.0,
        power_cap_kw=180.0,
        taper_start_soc=0.80,
        taper_end_power_fraction=0.20,
        dt_hours=0.25,
    )
    # Integrate in 25 sub-steps of 0.01h
    s = 0.65
    parts: list[float] = []
    for _ in range(25):
        de = _cc_cv_max_deliverable_kwh(
            soc=s,
            target_soc=0.95,
            battery_capacity_kwh=100.0,
            vehicle_max_kw=200.0,
            power_cap_kw=180.0,
            taper_start_soc=0.80,
            taper_end_power_fraction=0.20,
            dt_hours=0.01,
        )
        parts.append(de)
        s += de / 100.0
    assert whole == pytest.approx(math.fsum(parts), abs=1e-11)

    # Power above 80% SoC must be strictly tapered below CC rate
    low_soc_kwh = _cc_cv_max_deliverable_kwh(
        soc=0.20,
        target_soc=0.95,
        battery_capacity_kwh=100.0,
        vehicle_max_kw=200.0,
        power_cap_kw=200.0,
        taper_start_soc=0.80,
        taper_end_power_fraction=0.20,
        dt_hours=0.10,
    )
    high_soc_kwh = _cc_cv_max_deliverable_kwh(
        soc=0.85,
        target_soc=0.95,
        battery_capacity_kwh=100.0,
        vehicle_max_kw=200.0,
        power_cap_kw=200.0,
        taper_start_soc=0.80,
        taper_end_power_fraction=0.20,
        dt_hours=0.10,
    )
    assert low_soc_kwh == pytest.approx(20.0, abs=1e-12)
    assert high_soc_kwh < low_soc_kwh


def test_ev_session_power_sharing_modes_and_queuing() -> None:
    dispensers = [
        {"dispenser_id": "ldv_1", "dispenser_type": "ldv_fast", "rated_kw": 200.0},
        {"dispenser_id": "hdv_ccs_1", "dispenser_type": "hdv_ccs", "rated_kw": 350.0},
        {"dispenser_id": "hdv_mcs_1", "dispenser_type": "hdv_mcs", "rated_kw": 1000.0},
    ]
    sessions = [
        {
            "session_id": "mcs_truck",
            "vehicle_class": "hdv_mcs",
            "arrival_step": 0,
            "departure_step": 2,
            "battery_capacity_kwh": 600.0,
            "arrival_soc": 0.20,
            "target_soc": 0.80,
            "max_charge_kw": 1000.0,
            "priority": 3.0,
        },
        {
            "session_id": "ccs_truck",
            "vehicle_class": "hdv_ccs",
            "arrival_step": 0,
            "departure_step": 4,
            "battery_capacity_kwh": 400.0,
            "arrival_soc": 0.20,
            "target_soc": 0.80,
            "max_charge_kw": 350.0,
            "priority": 2.0,
        },
        {
            "session_id": "car_1",
            "vehicle_class": "ldv",
            "arrival_step": 0,
            "departure_step": 4,
            "battery_capacity_kwh": 80.0,
            "arrival_soc": 0.20,
            "target_soc": 0.90,
            "max_charge_kw": 200.0,
            "priority": 1.0,
        },
        # Second LDV arrives while ldv_1 and hdv_ccs_1 are busy -> must queue!
        {
            "session_id": "car_2",
            "vehicle_class": "ldv",
            "arrival_step": 0,
            "departure_step": 4,
            "battery_capacity_kwh": 60.0,
            "arrival_soc": 0.30,
            "target_soc": 0.80,
            "max_charge_kw": 150.0,
            "priority": 1.0,
        },
    ]

    # Compare all 3 power-sharing modes under tight 900 kW hub ceiling
    results: dict[str, dict[str, Any]] = {}
    for mode in ("fair", "proportional", "priority"):
        res = simulate_ev_charging_sessions(
            {
                "horizon_steps": 6,
                "dt_hours": 0.25,
                "dispensers": dispensers,
                "sessions": sessions,
                "hub_power_ceiling_kw": 900.0,
                "power_sharing_mode": mode,
            }
        )
        results[mode] = res
        # Ceiling strictly enforced
        for p in res["timeseries"]["delivered_power_kw"]:
            assert p <= 900.0 + 1e-9
        # Exact energy conservation per session & aggregate
        for s_rep in res["sessions"]:
            assert s_rep["requested_kwh"] == pytest.approx(
                s_rep["delivered_kwh"] + s_rep["unserved_kwh"], abs=1e-9
            )
        summ = res["summary"]
        assert summ["total_requested_kwh"] == pytest.approx(
            summ["total_delivered_kwh"] + summ["total_unserved_kwh"], abs=1e-9
        )

    # Priority mode protects MCS truck strictly better than fair or proportional
    mcs_prio = next(
        s for s in results["priority"]["sessions"] if s["session_id"] == "mcs_truck"
    )
    mcs_fair = next(
        s for s in results["fair"]["sessions"] if s["session_id"] == "mcs_truck"
    )
    mcs_prop = next(
        s for s in results["proportional"]["sessions"] if s["session_id"] == "mcs_truck"
    )
    assert mcs_prio["delivered_kwh"] > mcs_prop["delivered_kwh"]
    assert mcs_prio["delivered_kwh"] > mcs_fair["delivered_kwh"]

    # car_2 waited in queue at step 0 since ldv_1 and hdv_ccs_1 were taken
    car2 = next(s for s in results["fair"]["sessions"] if s["session_id"] == "car_2")
    assert car2["wait_hours"] > 0.0
    # Best-fit stall assignment: car_1 takes ldv_1 (not hdv_ccs_1), ccs_truck takes hdv_ccs_1
    car1 = next(s for s in results["fair"]["sessions"] if s["session_id"] == "car_1")
    assert car1["assigned_dispenser_id"] == "ldv_1"
    assert mcs_fair["assigned_dispenser_id"] == "hdv_mcs_1"


# ---------------------------------------------------------------------------
# 4. Exact Slope Trick DP vs Independent Scipy HiGHS LP (>= 75 Trials!)
# ---------------------------------------------------------------------------


def test_bess_dispatch_matches_highs_lp_across_75_randomized_trials() -> None:
    """Cross-check exact O(T log T) Slope Trick DP against dense HiGHS LP (< 1e-9 EUR)."""
    rng = random.Random(20260299)
    n_trials = 75

    for trial in range(n_trials):
        horizon = rng.choice([1, 4, 12, 24, 36, 48])
        dt = rng.choice([0.25, 0.5, 1.0])

        # Mix positive, negative, extreme negative, and constant-price tie regimes
        regime = trial % 6
        if regime == 0:
            # Constant prices (maximum degeneracy / tie stress test)
            p_const = rng.choice([-0.15, 0.0, 0.25])
            spot = [p_const] * horizon
        elif regime == 1:
            # Extreme negative prices triggering simultaneous cycling region
            spot = [rng.uniform(-0.80, 0.60) for _ in range(horizon)]
        elif regime == 2:
            # Realistic spot + negative midday prices
            spot = [
                rng.uniform(-0.15, 0.45)
                if (t % 24) in (11, 12, 13, 14)
                else rng.uniform(0.05, 0.50)
                for t in range(horizon)
            ]
        else:
            spot = [rng.uniform(-0.25, 0.65) for _ in range(horizon)]

        export_cap = rng.choice([0.0, rng.uniform(50.0, 400.0)])
        if export_cap > 0.0:
            export_price = [
                spot[t] - rng.uniform(0.0, 0.12)
                if regime != 3
                else rng.uniform(-0.10, 0.40)  # intentionally includes export > import
                for t in range(horizon)
            ]
        else:
            export_price = [0.0] * horizon

        demand = [
            0.0 if rng.random() < 0.15 else rng.uniform(50.0, 1600.0)
            for _ in range(horizon)
        ]
        pv = [
            0.0 if rng.random() < 0.4 else rng.uniform(0.0, 600.0)
            for _ in range(horizon)
        ]

        # Test both scalar and time-varying grid caps, including very tight caps
        use_profile_cap = (trial % 4 == 0) and horizon > 1
        if use_profile_cap:
            grid_cap_arg: dict[str, Any] = {
                "grid_import_cap_profile_kw": [
                    rng.uniform(100.0, 900.0) for _ in range(horizon)
                ]
            }
        else:
            grid_cap_arg = {"grid_import_cap_kw": rng.uniform(150.0, 1200.0)}

        e_cap = rng.choice([0.0, rng.uniform(200.0, 3000.0)])
        p_ch = rng.uniform(100.0, 1200.0)
        p_dis = rng.uniform(100.0, 1200.0)
        soc_min = rng.uniform(0.0, 0.20)
        soc_max = rng.uniform(max(soc_min + 0.15, 0.50), 1.0)
        init_soc = rng.uniform(soc_min, soc_max)

        eta_c = 1.0 if trial % 10 == 0 else rng.uniform(0.82, 0.99)
        eta_d = 1.0 if trial % 10 == 0 else rng.uniform(0.82, 0.99)
        sd = 0.0 if trial % 3 == 0 else rng.uniform(0.0005, 0.02)
        deg = 0.0 if regime == 1 else rng.uniform(0.0, 0.08)
        voll = rng.uniform(0.8, 12.0)
        curt_cost = 0.0 if trial % 5 != 0 else rng.uniform(0.0, 0.05)

        # Include peak demand charge on half the trials
        c_peak = 0.0 if trial % 2 == 0 else rng.uniform(1.0, 25.0)

        # Terminal bounds: mix default, interval, and pinned-within-reachable
        gamma = (1.0 - sd) ** dt
        passive_term = init_soc * (gamma**horizon)
        term_args: dict[str, Any] = {}
        if trial % 5 == 1 and e_cap > 0.0:
            lo_t = max(soc_min, min(soc_max, passive_term))
            hi_t = min(soc_max, lo_t + rng.uniform(0.0, soc_max - lo_t))
            term_args["terminal_soc_min_fraction"] = lo_t
            term_args["terminal_soc_max_fraction"] = hi_t
        elif trial % 5 == 2 and e_cap > 0.0 and sd == 0.0:
            # Pinned cyclic terminal SoC (idle feasible since sd == 0)
            term_args["terminal_soc_min_fraction"] = init_soc
            term_args["terminal_soc_max_fraction"] = init_soc

        params: dict[str, Any] = {
            "charging_demand_kw": demand,
            "pv_generation_kw": pv,
            "spot_price_eur_per_kwh": spot,
            "export_price_eur_per_kwh": export_price,
            "dt_hours": dt,
            **grid_cap_arg,
            "grid_export_cap_kw": export_cap,
            "peak_demand_charge_eur_per_kw": c_peak,
            "voll_eur_per_kwh": voll,
            "curtailment_cost_eur_per_kwh": curt_cost,
            "bess_capacity_kwh": e_cap,
            "bess_charge_power_kw": p_ch,
            "bess_discharge_power_kw": p_dis,
            "soc_min_fraction": soc_min,
            "soc_max_fraction": soc_max,
            "initial_soc_fraction": init_soc,
            "charge_efficiency": eta_c,
            "discharge_efficiency": eta_d,
            "self_discharge_rate_per_hour": sd,
            "degradation_cost_eur_per_kwh": deg,
            **term_args,
        }

        dp_res = optimize_bess_booster_dispatch(params)
        lp_cost = _solve_reference_lp(params)

        dp_cost = float(dp_res["costs"]["total_cost_eur"])
        assert abs(dp_cost - lp_cost) < 1e-9, (
            f"Trial {trial} (regime={regime}, c_peak={c_peak:.3f}, T={horizon}) "
            f"mismatch: DP={dp_cost:.12f} vs LP={lp_cost:.12f}, diff={abs(dp_cost - lp_cost):.3e}"
        )

        # Residual and physical bound verification
        diag = dp_res["solver_diagnostics"]
        assert diag["max_power_balance_residual_kw"] < 1e-9
        assert diag["max_soc_balance_residual_kwh"] < 1e-9

        ts = dp_res["timeseries"]
        e_min = soc_min * e_cap
        e_max = soc_max * e_cap
        for e_val in ts["soc_kwh"]:
            assert e_min - 1e-8 <= e_val <= e_max + 1e-8

        # Unconditional baseline optimality whenever idle trajectory is feasible
        if dp_res["savings"]["idle_bess_feasible"]:
            base_cost = float(dp_res["baseline"]["total_cost_eur"])
            assert dp_cost <= base_cost + 1e-9, (
                f"Trial {trial}: DP cost {dp_cost} exceeded baseline {base_cost}"
            )


def test_bess_dispatch_forced_terminal_recharge_matches_lp_with_peak_charge() -> None:
    """Explicitly test terminal_soc_min > initial_soc with peak charge & tight cap."""
    params: dict[str, Any] = {
        "charging_demand_kw": [600.0, 900.0, 300.0, 200.0, 800.0, 400.0],
        "pv_generation_kw": [0.0, 50.0, 150.0, 200.0, 100.0, 0.0],
        "spot_price_eur_per_kwh": [0.10, 0.35, -0.05, 0.08, 0.40, 0.15],
        "dt_hours": 1.0,
        "grid_import_cap_kw": 700.0,
        "peak_demand_charge_eur_per_kw": 12.0,
        "voll_eur_per_kwh": 6.0,
        "bess_capacity_kwh": 1000.0,
        "bess_charge_power_kw": 400.0,
        "bess_discharge_power_kw": 400.0,
        "soc_min_fraction": 0.10,
        "soc_max_fraction": 0.90,
        "initial_soc_fraction": 0.30,
        "terminal_soc_min_fraction": 0.70,
        "terminal_soc_max_fraction": 0.85,
        "charge_efficiency": 0.94,
        "discharge_efficiency": 0.93,
        "self_discharge_rate_per_hour": 0.005,
        "degradation_cost_eur_per_kwh": 0.02,
    }
    dp_res = optimize_bess_booster_dispatch(params)
    lp_cost = _solve_reference_lp(params)
    assert abs(dp_res["costs"]["total_cost_eur"] - lp_cost) < 1e-9
    assert dp_res["energy_summary"]["terminal_soc_kwh"] >= 700.0 - 1e-8
    assert dp_res["energy_summary"]["terminal_soc_kwh"] <= 850.0 + 1e-8
    assert dp_res["savings"]["idle_bess_feasible"] is False


# ---------------------------------------------------------------------------
# 5. Exact Binary-Search Minimum BESS Booster Sizing & Economics Tests
# ---------------------------------------------------------------------------


def test_bess_booster_sizing_exact_closed_form_and_minimality() -> None:
    """Verify exact binary-search minimum BESS size against analytical closed form."""
    # Single 2-hour peak of 1,200 kW on 600 kW grid -> deficit = 600 kW for 2 h = 1,200 kWh
    # Preceded by 6 hours of 0 demand -> battery can pre-charge to soc_max (0.90) from init (0.50).
    # Needed usable energy during peak = 1200 / eta_d = 1200 / 0.96 = 1250 kWh.
    # Usable window = (0.90 - 0.10) = 0.80 -> E_cap_exact = 1250 / 0.80 = 1562.5 kWh!
    demand = [0.0] * 6 + [1200.0, 1200.0] + [0.0] * 4
    spot = [0.10] * 6 + [0.35, 0.35] + [0.12] * 4
    params: dict[str, Any] = {
        "charging_demand_kw": demand,
        "spot_price_eur_per_kwh": spot,
        "dt_hours": 1.0,
        "grid_import_cap_kw": 600.0,
        "voll_eur_per_kwh": 10.0,
        "soc_min_fraction": 0.10,
        "soc_max_fraction": 0.90,
        "initial_soc_fraction": 0.50,
        "terminal_soc_min_fraction": 0.10,
        "charge_efficiency": 0.96,
        "discharge_efficiency": 0.96,
        "self_discharge_rate_per_hour": 0.0,
        "degradation_cost_eur_per_kwh": 0.01,
        "bess_capex_eur_per_kwh": 250.0,
        "bess_power_capex_eur_per_kw": 120.0,
        "bess_fixed_opex_eur_per_kw_year": 10.0,
        "grid_upgrade_capex_eur_per_kw": 1200.0,
        "project_lifetime_years": 10,
        "discount_rate": 0.07,
    }
    res = size_bess_booster(params)
    assert res["feasible"] is True
    assert res["min_bess_power_kw"] == pytest.approx(600.0, abs=1e-9)
    assert res["min_bess_capacity_kwh"] == pytest.approx(1562.5, abs=1e-3)
    assert res["sized_unserved_kwh"] <= 1e-6
    assert res["baseline_unserved_kwh"] == pytest.approx(1200.0, abs=1e-9)
    assert res["avoided_grid_upgrade_kw"] == pytest.approx(600.0, abs=1e-9)
    assert res["binary_search_iterations"] > 0

    # Minimality check: 2% smaller capacity MUST incur strictly positive unserved energy
    smaller_dispatch = optimize_bess_booster_dispatch(
        {
            **params,
            "bess_capacity_kwh": float(res["min_bess_capacity_kwh"]) * 0.98,
            "bess_power_kw": float(res["min_bess_power_kw"]),
        }
    )
    assert smaller_dispatch["energy_summary"]["total_unserved_kwh"] > 10.0

    # Economics checks
    econ = res["economics"]
    expected_capex = 1562.5 * 250.0 + 600.0 * 120.0
    assert econ["bess_capex_eur"] == pytest.approx(expected_capex, rel=1e-4)
    assert econ["avoided_grid_upgrade_pv_eur"] == pytest.approx(600.0 * 1200.0)
    # Since avoided grid upgrade (720k) > BESS CAPEX (~462.6k), net capex <= 0 -> 0 payback
    assert econ["net_initial_capex_eur"] < 0.0
    assert econ["simple_payback_years"] == 0.0
    assert econ["discounted_payback_years"] == 0.0
    assert econ["total_npv_eur"] > econ["bess_only_npv_eur"]


def test_bess_booster_sizing_edge_cases_and_economics_deferral() -> None:
    # 1. No deficit -> zero booster
    zero_res = size_bess_booster(
        {
            "charging_demand_kw": [200.0, 300.0, 250.0],
            "spot_price_eur_per_kwh": [0.15, 0.20, 0.18],
            "grid_import_cap_kw": 500.0,
        }
    )
    assert zero_res["feasible"] is True
    assert zero_res["min_bess_capacity_kwh"] == 0.0
    assert zero_res["min_bess_power_kw"] == 0.0
    assert zero_res["binary_search_iterations"] == 0

    # 2. Zero usable SoC window -> infeasible
    zero_win = size_bess_booster(
        {
            "charging_demand_kw": [1000.0],
            "spot_price_eur_per_kwh": [0.20],
            "grid_import_cap_kw": 400.0,
            "soc_min_fraction": 0.50,
            "soc_max_fraction": 0.50,
            "initial_soc_fraction": 0.50,
        }
    )
    assert zero_win["feasible"] is False
    assert zero_win["infeasibility_reason"] == "zero_usable_soc_window"

    # 3. Exceeds max_bess_capacity_kwh via max_c_rate floor
    cap_infeas = size_bess_booster(
        {
            "charging_demand_kw": [1000.0, 0.0],
            "spot_price_eur_per_kwh": [0.20, 0.10],
            "grid_import_cap_kw": 400.0,
            "max_c_rate": 0.5,
            "max_bess_capacity_kwh": 500.0,
        }
    )
    assert cap_infeas["feasible"] is False
    assert cap_infeas["infeasibility_reason"] == "exceeds_max_bess_capacity_kwh"

    # 4. Infeasible due to zero recharge window with cyclic terminal constraint
    cyclic_infeas = size_bess_booster(
        {
            "charging_demand_kw": [1000.0, 1000.0, 1000.0],
            "spot_price_eur_per_kwh": [0.20, 0.20, 0.20],
            "grid_import_cap_kw": 500.0,
            "initial_soc_fraction": 0.50,
            "terminal_soc_min_fraction": 0.50,
            "max_bess_capacity_kwh": 50_000.0,
        }
    )
    assert cyclic_infeas["feasible"] is False
    assert (
        cyclic_infeas["infeasibility_reason"] == "insufficient_recharge_energy_or_cap"
    )

    # 5. Grid upgrade deferral PV & positive payback calculation
    defer_res = size_bess_booster(
        {
            "charging_demand_kw": [0.0, 0.0, 1000.0, 0.0],
            "spot_price_eur_per_kwh": [0.05, 0.05, 0.30, 0.05],
            "grid_import_cap_kw": 600.0,
            "voll_eur_per_kwh": 3.0,
            "grid_upgrade_capex_eur": 200_000.0,
            "grid_upgrade_deferral_years": 5.0,
            "bess_capex_eur_per_kwh": 300.0,
            "bess_power_capex_eur_per_kw": 150.0,
            "bess_fixed_opex_eur_per_kw_year": 10.0,
            "project_lifetime_years": 10,
            "discount_rate": 0.08,
            "annualization_factor": 50.0,
            "min_c_rate": 0.25,
            "max_c_rate": 2.0,
        }
    )
    assert defer_res["feasible"] is True
    econ = defer_res["economics"]
    expected_pv = 200_000.0 * (1.0 - (1.08**-5.0))
    assert econ["avoided_grid_upgrade_pv_eur"] == pytest.approx(expected_pv, rel=1e-9)
    assert econ["simple_payback_years"] is not None
    assert econ["simple_payback_years"] > 0.0
    assert econ["discounted_payback_years"] is not None
    assert econ["discounted_payback_years"] >= econ["simple_payback_years"]


# ---------------------------------------------------------------------------
# 6. End-to-End Integrated Corridor Hub Analysis Tests
# ---------------------------------------------------------------------------


def test_integrated_afir_ev_charging_hub_session_driven_and_fixed_mode() -> None:
    dispensers = [
        {"dispenser_id": "ldv_1", "dispenser_type": "ldv_fast", "rated_kw": 300.0},
        {"dispenser_id": "ldv_2", "dispenser_type": "ldv_fast", "rated_kw": 300.0},
        {"dispenser_id": "hdv_ccs_1", "dispenser_type": "hdv_ccs", "rated_kw": 400.0},
        {"dispenser_id": "hdv_ccs_2", "dispenser_type": "hdv_ccs", "rated_kw": 400.0},
        {"dispenser_id": "hdv_mcs_1", "dispenser_type": "hdv_mcs", "rated_kw": 1000.0},
        {"dispenser_id": "hdv_mcs_2", "dispenser_type": "hdv_mcs", "rated_kw": 1000.0},
        {"dispenser_id": "hdv_ccs_3", "dispenser_type": "hdv_ccs", "rated_kw": 800.0},
        {
            "dispenser_id": "park_1",
            "dispenser_type": "overnight_hdv",
            "rated_kw": 100.0,
        },
        {
            "dispenser_id": "park_2",
            "dispenser_type": "overnight_hdv",
            "rated_kw": 100.0,
        },
        {
            "dispenser_id": "park_3",
            "dispenser_type": "overnight_hdv",
            "rated_kw": 100.0,
        },
        {
            "dispenser_id": "park_4",
            "dispenser_type": "overnight_hdv",
            "rated_kw": 100.0,
        },
    ]
    sessions = [
        {
            "session_id": "mcs_1",
            "vehicle_class": "hdv_mcs",
            "arrival_step": 4,
            "departure_step": 6,
            "battery_capacity_kwh": 600.0,
            "arrival_soc": 0.20,
            "target_soc": 0.70,
            "max_charge_kw": 1000.0,
        },
        {
            "session_id": "mcs_2",
            "vehicle_class": "hdv_mcs",
            "arrival_step": 4,
            "departure_step": 6,
            "battery_capacity_kwh": 600.0,
            "arrival_soc": 0.25,
            "target_soc": 0.75,
            "max_charge_kw": 1000.0,
        },
        {
            "session_id": "ldv_a",
            "vehicle_class": "ldv",
            "arrival_step": 4,
            "departure_step": 6,
            "battery_capacity_kwh": 80.0,
            "arrival_soc": 0.20,
            "target_soc": 0.80,
            "max_charge_kw": 250.0,
        },
    ]
    horizon = 12
    spot = [0.08, 0.08, 0.08, 0.08, 0.35, 0.35, 0.15, 0.15, 0.10, 0.10, 0.10, 0.10]
    pv = [0.0, 0.0, 50.0, 100.0, 200.0, 200.0, 150.0, 100.0, 50.0, 0.0, 0.0, 0.0]

    res = analyze_afir_ev_charging_hub(
        {
            "corridor_tier": "ten_t_core",
            "milestone_year": 2030,
            "require_mcs": True,
            "horizon_steps": horizon,
            "dt_hours": 0.25,
            "dispensers": dispensers,
            "sessions": sessions,
            "spot_price_eur_per_kwh": spot,
            "pv_generation_kw": pv,
            "grid_import_cap_kw": 800.0,
            "voll_eur_per_kwh": 8.0,
            "auto_size_bess": True,
        }
    )
    assert res["afir_compliance_without_booster"]["overall_compliant"] is False
    assert res["bess_sizing"]["feasible"] is True
    assert res["bess_sizing"]["sized_unserved_kwh"] <= 1e-6
    assert (
        res["session_simulation"]["with_booster"]["summary"]["total_delivered_kwh"]
        > res["session_simulation"]["grid_only"]["summary"]["total_delivered_kwh"]
    )
    assert (
        res["bess_dispatch"]["costs"]["total_cost_eur"]
        <= res["bess_dispatch"]["baseline"]["total_cost_eur"] + 1e-9
    )

    # Fixed-size direct time-series mode
    fixed_res = analyze_afir_ev_charging_hub(
        {
            "corridor_tier": "ten_t_comprehensive",
            "milestone_year": 2027,
            "ldv_chargers_kw": [200.0, 200.0],
            "hdv_chargers_kw": [400.0, 400.0, 350.0, 350.0],
            "charging_demand_kw": [300.0, 1200.0, 400.0, 200.0],
            "spot_price_eur_per_kwh": [0.10, 0.40, 0.15, 0.10],
            "grid_import_cap_kw": 800.0,
            "bess_capacity_kwh": 1000.0,
            "bess_power_kw": 1200.0,
            "auto_size_bess": False,
        }
    )
    assert fixed_res["bess_sizing"] is None
    assert fixed_res["afir_compliance_with_booster"]["overall_compliant"] is True
    assert (
        fixed_res["bess_dispatch"]["costs"]["total_cost_eur"]
        < fixed_res["bess_dispatch"]["baseline"]["total_cost_eur"]
    )


# ---------------------------------------------------------------------------
# 7. 8,760h & 35,040-Step (15-min MTU) Zero-Drift Stress Runs
# ---------------------------------------------------------------------------


def test_stress_8760h_and_35040_15min_mtu_zero_drift_and_renormalization() -> None:
    """Verify 8,760h and 35,040-step runs have zero numerical drift and trigger renorm."""
    # 1. 8,760h hourly annual run with strong self-discharge to force renormalization
    # (1 - 0.004)^8760 ~= 5.7e-16 -> triggers multiple renormalization passes!
    n_h = 8760
    demand_h = [
        300.0 + 700.0 * max(0.0, math.sin(2.0 * math.pi * (t % 24 - 6) / 24.0))
        for t in range(n_h)
    ]
    pv_h = [
        350.0 * max(0.0, math.sin(math.pi * ((t % 24) - 6) / 12.0))
        if 6 <= (t % 24) <= 18
        else 0.0
        for t in range(n_h)
    ]
    spot_h = [
        -0.05
        if (t % 24) in (12, 13)
        else (0.12 + 0.18 * math.sin(2.0 * math.pi * t / 24.0))
        for t in range(n_h)
    ]
    res_8760 = optimize_bess_booster_dispatch(
        {
            "charging_demand_kw": demand_h,
            "pv_generation_kw": pv_h,
            "spot_price_eur_per_kwh": spot_h,
            "dt_hours": 1.0,
            "grid_import_cap_kw": 700.0,
            "voll_eur_per_kwh": 6.0,
            "bess_capacity_kwh": 2000.0,
            "bess_power_kw": 600.0,
            "soc_min_fraction": 0.10,
            "soc_max_fraction": 0.90,
            "initial_soc_fraction": 0.50,
            "terminal_soc_min_fraction": 0.10,
            "charge_efficiency": 0.94,
            "discharge_efficiency": 0.93,
            "self_discharge_rate_per_hour": 0.004,
            "degradation_cost_eur_per_kwh": 0.02,
            "include_timeseries": False,
        }
    )
    diag_h = res_8760["solver_diagnostics"]
    assert diag_h["horizon_steps"] == 8760
    assert diag_h["renormalization_count"] >= 2
    assert diag_h["max_power_balance_residual_kw"] < 1e-9
    assert diag_h["max_soc_balance_residual_kwh"] < 1e-9
    assert res_8760["costs"]["total_cost_eur"] < res_8760["baseline"]["total_cost_eur"]

    # 2. 35,040-step 15-min MTU full-year stress run with renormalization
    n_q = 35040
    demand_q = [
        250.0 + 950.0 * max(0.0, math.sin(2.0 * math.pi * ((t % 96) - 24) / 96.0))
        for t in range(n_q)
    ]
    pv_q = [
        400.0 * max(0.0, math.sin(math.pi * ((t % 96) - 24) / 48.0))
        if 24 <= (t % 96) <= 72
        else 0.0
        for t in range(n_q)
    ]
    spot_q = [
        -0.08
        if 48 <= (t % 96) <= 55
        else (0.14 + 0.15 * math.cos(2.0 * math.pi * t / 96.0))
        for t in range(n_q)
    ]
    res_35040 = optimize_bess_booster_dispatch(
        {
            "charging_demand_kw": demand_q,
            "pv_generation_kw": pv_q,
            "spot_price_eur_per_kwh": spot_q,
            "dt_hours": 0.25,
            "grid_import_cap_kw": 800.0,
            "voll_eur_per_kwh": 6.0,
            "bess_capacity_kwh": 2500.0,
            "bess_power_kw": 800.0,
            "soc_min_fraction": 0.10,
            "soc_max_fraction": 0.90,
            "initial_soc_fraction": 0.50,
            "terminal_soc_min_fraction": 0.10,
            "charge_efficiency": 0.95,
            "discharge_efficiency": 0.94,
            "self_discharge_rate_per_hour": 0.002,
            "degradation_cost_eur_per_kwh": 0.015,
            "include_timeseries": False,
        }
    )
    diag_q = res_35040["solver_diagnostics"]
    assert diag_q["horizon_steps"] == 35040
    assert diag_q["renormalization_count"] >= 1
    assert diag_q["max_power_balance_residual_kw"] < 1e-9
    assert diag_q["max_soc_balance_residual_kwh"] < 1e-9
    assert (
        res_35040["costs"]["total_cost_eur"] < res_35040["baseline"]["total_cost_eur"]
    )
    assert math.isfinite(res_35040["costs"]["total_cost_eur"])


# ---------------------------------------------------------------------------
# 8. >= 200 Randomized Fuzz Trials Across All Subsystems
# ---------------------------------------------------------------------------


def test_210_randomized_fuzz_trials_physical_invariants_and_baseline_dominance() -> (
    None
):
    """210 randomized fuzz scenarios asserting conservation, bounds, and baseline parity."""
    rng = random.Random(299_2026)

    for trial in range(210):
        horizon = rng.randint(2, 32)
        dt = rng.choice([0.25, 0.5, 1.0])
        demand = [rng.uniform(0.0, 2000.0) for _ in range(horizon)]
        pv = [rng.uniform(0.0, 500.0) for _ in range(horizon)]
        spot = [rng.uniform(-0.60, 0.80) for _ in range(horizon)]
        grid_cap = rng.uniform(50.0, 1500.0)
        export_cap = rng.choice([0.0, rng.uniform(0.0, 300.0)])
        export_price = [rng.uniform(-0.20, 0.30) for _ in range(horizon)]
        e_cap = rng.uniform(0.0, 4000.0)
        p_ch = rng.uniform(0.0, 1500.0)
        p_dis = rng.uniform(0.0, 1500.0)
        soc_min = rng.uniform(0.0, 0.25)
        soc_max = rng.uniform(soc_min + 0.05, 1.0)
        init_soc = rng.uniform(soc_min, soc_max)
        eta_c = rng.uniform(0.75, 1.0)
        eta_d = rng.uniform(0.75, 1.0)
        sd = 0.0 if trial % 2 == 0 else rng.uniform(0.0, 0.03)
        deg = rng.uniform(0.0, 0.10)
        c_peak = 0.0 if trial % 3 != 0 else rng.uniform(0.0, 20.0)
        voll = rng.uniform(0.5, 15.0)

        res = optimize_bess_booster_dispatch(
            {
                "charging_demand_kw": demand,
                "pv_generation_kw": pv,
                "spot_price_eur_per_kwh": spot,
                "export_price_eur_per_kwh": export_price,
                "dt_hours": dt,
                "grid_import_cap_kw": grid_cap,
                "grid_export_cap_kw": export_cap,
                "peak_demand_charge_eur_per_kw": c_peak,
                "voll_eur_per_kwh": voll,
                "bess_capacity_kwh": e_cap,
                "bess_charge_power_kw": p_ch,
                "bess_discharge_power_kw": p_dis,
                "soc_min_fraction": soc_min,
                "soc_max_fraction": soc_max,
                "initial_soc_fraction": init_soc,
                "charge_efficiency": eta_c,
                "discharge_efficiency": eta_d,
                "self_discharge_rate_per_hour": sd,
                "degradation_cost_eur_per_kwh": deg,
                "include_timeseries": True,
            }
        )

        # Unconditional dominance whenever idle BESS trajectory stays within [soc_min, soc_max]
        expected_idle = e_cap == 0.0 or (
            init_soc * ((1.0 - sd) ** (dt * horizon)) >= soc_min - 1e-12
        )
        assert res["savings"]["idle_bess_feasible"] is expected_idle
        if expected_idle:
            assert (
                res["costs"]["total_cost_eur"]
                <= res["baseline"]["total_cost_eur"] + 1e-8
            ), f"Fuzz trial {trial}: opt > base"
        assert res["solver_diagnostics"]["max_power_balance_residual_kw"] < 1e-8
        assert res["solver_diagnostics"]["max_soc_balance_residual_kwh"] < 1e-8

        ts = res["timeseries"]
        for t in range(horizon):
            assert -1e-9 <= ts["grid_import_kw"][t] <= grid_cap + 1e-8
            assert -1e-9 <= ts["grid_export_kw"][t] <= export_cap + 1e-8
            assert -1e-9 <= ts["unserved_charging_kw"][t] <= demand[t] + 1e-8
            assert -1e-9 <= ts["pv_curtailed_kw"][t] <= pv[t] + 1e-8
            assert -1e-9 <= ts["bess_charge_kw"][t] <= p_ch + 1e-8
            assert -1e-9 <= ts["bess_discharge_kw"][t] <= p_dis + 1e-8

        # Every 5th trial also fuzzes size_bess_booster
        if trial % 5 == 0:
            sz = size_bess_booster(
                {
                    "charging_demand_kw": demand,
                    "pv_generation_kw": pv,
                    "spot_price_eur_per_kwh": spot,
                    "dt_hours": dt,
                    "grid_import_cap_kw": grid_cap,
                    "voll_eur_per_kwh": max(voll, 2.0),
                    "soc_min_fraction": soc_min,
                    "soc_max_fraction": soc_max,
                    "initial_soc_fraction": init_soc,
                    "terminal_soc_min_fraction": soc_min,
                    "charge_efficiency": eta_c,
                    "discharge_efficiency": eta_d,
                    "self_discharge_rate_per_hour": 0.0,
                    "degradation_cost_eur_per_kwh": deg,
                    "include_timeseries": False,
                }
            )
            if sz["feasible"]:
                assert sz["sized_unserved_kwh"] <= 1e-3 or voll < 0.0
                assert sz["min_bess_power_kw"] >= 0.0
                assert sz["min_bess_capacity_kwh"] >= 0.0


# ---------------------------------------------------------------------------
# 9. Caller Immutability & Exhaustive Input Validation Tests
# ---------------------------------------------------------------------------


def test_caller_immutability_across_all_public_functions() -> None:
    afir_in: dict[str, Any] = {
        "corridor_tier": "ten_t_core",
        "milestone_year": 2030,
        "ldv_chargers_kw": [300.0, 300.0],
        "hdv_chargers_kw": [1000.0, 1000.0, 800.0, 800.0],
        "safe_parking_chargers_kw": [100.0, 100.0, 100.0, 100.0],
        "grid_import_cap_kw": 2500.0,
        "bess_power_kw": 2100.0,
    }
    afir_snap = copy.deepcopy(afir_in)
    evaluate_afir_compliance(afir_in)
    assert afir_in == afir_snap

    sess_in: dict[str, Any] = {
        "horizon_steps": 4,
        "dt_hours": 0.25,
        "dispensers": [
            {"dispenser_id": "d1", "dispenser_type": "ldv_fast", "rated_kw": 150.0}
        ],
        "sessions": [
            {
                "session_id": "s1",
                "vehicle_class": "ldv",
                "arrival_step": 0,
                "departure_step": 4,
                "battery_capacity_kwh": 60.0,
                "arrival_soc": 0.2,
                "target_soc": 0.8,
                "max_charge_kw": 150.0,
            }
        ],
        "hub_power_ceiling_kw": 120.0,
    }
    sess_snap = copy.deepcopy(sess_in)
    simulate_ev_charging_sessions(sess_in)
    assert sess_in == sess_snap

    disp_in: dict[str, Any] = {
        "charging_demand_kw": [400.0, 900.0, 300.0],
        "pv_generation_kw": [50.0, 100.0, 50.0],
        "spot_price_eur_per_kwh": [0.10, 0.35, 0.12],
        "grid_import_cap_kw": 600.0,
        "bess_capacity_kwh": 800.0,
        "bess_power_kw": 400.0,
    }
    disp_snap = copy.deepcopy(disp_in)
    optimize_bess_booster_dispatch(disp_in)
    assert disp_in == disp_snap

    size_snap = copy.deepcopy(disp_in)
    size_bess_booster(disp_in)
    assert disp_in == size_snap

    hub_in: dict[str, Any] = {
        **sess_in,
        "spot_price_eur_per_kwh": [0.10, 0.20, 0.30, 0.10],
        "grid_import_cap_kw": 100.0,
    }
    hub_snap = copy.deepcopy(hub_in)
    analyze_afir_ev_charging_hub(hub_in)
    assert hub_in == hub_snap


@pytest.mark.parametrize(
    "bad_val",
    [math.nan, math.inf, -math.inf, True, False, "100", None],
)
def test_validation_rejects_nan_inf_bool_and_non_numeric(bad_val: Any) -> None:
    with pytest.raises(ValueError):
        optimize_bess_booster_dispatch(
            {
                "charging_demand_kw": [bad_val, 100.0],
                "spot_price_eur_per_kwh": [0.1, 0.2],
                "grid_import_cap_kw": 500.0,
            }
        )
    with pytest.raises(ValueError):
        optimize_bess_booster_dispatch(
            {
                "charging_demand_kw": [100.0, 100.0],
                "spot_price_eur_per_kwh": [0.1, 0.2],
                "grid_import_cap_kw": bad_val,
            }
        )


def test_validation_range_schema_and_infeasibility_errors() -> None:
    # Non-mapping top-level
    with pytest.raises(ValueError):
        evaluate_afir_compliance("not a dict")  # type: ignore[arg-type]

    # Invalid corridor / milestone / all-false flags
    with pytest.raises(ValueError):
        evaluate_afir_compliance({"corridor_tier": "ten_t_mars"})
    with pytest.raises(ValueError):
        evaluate_afir_compliance({"milestone_year": 2028})
    with pytest.raises(ValueError):
        evaluate_afir_compliance(
            {
                "evaluate_ldv": False,
                "evaluate_hdv": False,
                "evaluate_safe_parking": False,
            }
        )

    # Session validation errors
    with pytest.raises(ValueError):
        simulate_ev_charging_sessions(
            {"horizon_steps": 0, "dispensers": [], "sessions": []}
        )
    with pytest.raises(ValueError):
        simulate_ev_charging_sessions(
            {
                "horizon_steps": 4,
                "dispensers": [
                    {
                        "dispenser_id": "d1",
                        "dispenser_type": "ldv_fast",
                        "rated_kw": 150.0,
                    },
                    {
                        "dispenser_id": "d1",
                        "dispenser_type": "ldv_fast",
                        "rated_kw": 150.0,
                    },
                ],
                "sessions": [],
            }
        )
    with pytest.raises(ValueError):
        simulate_ev_charging_sessions(
            {
                "horizon_steps": 4,
                "power_sharing_mode": "random_mode",
                "dispensers": [
                    {
                        "dispenser_id": "d1",
                        "dispenser_type": "ldv_fast",
                        "rated_kw": 150.0,
                    }
                ],
                "sessions": [],
            }
        )
    with pytest.raises(ValueError):
        simulate_ev_charging_sessions(
            {
                "horizon_steps": 4,
                "dispensers": [
                    {
                        "dispenser_id": "d1",
                        "dispenser_type": "ldv_fast",
                        "rated_kw": 150.0,
                    }
                ],
                "sessions": [
                    {
                        "session_id": "s1",
                        "vehicle_class": "ldv",
                        "arrival_step": 2,
                        "departure_step": 2,  # invalid: dep <= arr
                        "battery_capacity_kwh": 60.0,
                        "arrival_soc": 0.2,
                        "target_soc": 0.8,
                        "max_charge_kw": 150.0,
                    }
                ],
            }
        )

    # Dispatch length mismatch, invalid efficiency, invalid SoC, infeasible terminal SoC
    with pytest.raises(ValueError):
        optimize_bess_booster_dispatch(
            {
                "charging_demand_kw": [100.0, 200.0],
                "spot_price_eur_per_kwh": [0.1],
                "grid_import_cap_kw": 500.0,
            }
        )
    with pytest.raises(ValueError):
        optimize_bess_booster_dispatch(
            {
                "charging_demand_kw": [100.0],
                "spot_price_eur_per_kwh": [0.1],
                "grid_import_cap_kw": 500.0,
                "charge_efficiency": 1.2,
            }
        )
    with pytest.raises(ValueError):
        optimize_bess_booster_dispatch(
            {
                "charging_demand_kw": [100.0],
                "spot_price_eur_per_kwh": [0.1],
                "grid_import_cap_kw": 500.0,
                "soc_min_fraction": 0.8,
                "soc_max_fraction": 0.2,
            }
        )
    # Infeasible terminal SoC (cannot charge 800 kWh in 1h with 100 kW charger)
    with pytest.raises(ValueError, match="Infeasible BESS trajectory"):
        optimize_bess_booster_dispatch(
            {
                "charging_demand_kw": [0.0],
                "spot_price_eur_per_kwh": [0.1],
                "grid_import_cap_kw": 500.0,
                "bess_capacity_kwh": 1000.0,
                "bess_power_kw": 100.0,
                "initial_soc_fraction": 0.10,
                "terminal_soc_min_fraction": 0.90,
            }
        )
    # Invalid min_c_rate > max_c_rate
    with pytest.raises(ValueError):
        size_bess_booster(
            {
                "charging_demand_kw": [1000.0, 0.0],
                "spot_price_eur_per_kwh": [0.2, 0.1],
                "grid_import_cap_kw": 500.0,
                "min_c_rate": 2.0,
                "max_c_rate": 1.0,
            }
        )


def test_additional_edge_cases_and_coverage_paths() -> None:
    """Cover custom dispenser compatibility, zero-ceiling curtailment, no-taper CC,
    negative-cashflow economics, deferral=0, and profile-capped integrated hub."""
    # No-taper (alpha=1.0) and zero-ceiling / explicit compatible_classes
    no_taper_kwh = _cc_cv_max_deliverable_kwh(
        soc=0.50,
        target_soc=0.95,
        battery_capacity_kwh=100.0,
        vehicle_max_kw=200.0,
        power_cap_kw=200.0,
        taper_start_soc=0.80,
        taper_end_power_fraction=1.0,
        dt_hours=0.25,
    )
    assert no_taper_kwh == pytest.approx(45.0, abs=1e-12)
    assert (
        _cc_cv_max_deliverable_kwh(
            soc=0.95,
            target_soc=0.95,
            battery_capacity_kwh=100.0,
            vehicle_max_kw=200.0,
            power_cap_kw=200.0,
            taper_start_soc=0.80,
            taper_end_power_fraction=0.20,
            dt_hours=0.25,
        )
        == 0.0
    )

    sim_zero_cap = simulate_ev_charging_sessions(
        {
            "horizon_steps": 3,
            "dt_hours": 0.25,
            "hub_power_ceiling_kw": 0.0,
            "power_sharing_mode": "priority",
            "dispensers": [
                {
                    "dispenser_id": "custom_1",
                    "dispenser_type": "hdv_ccs",
                    "rated_kw": 350.0,
                    "compatible_classes": ["ldv", "hdv_ccs"],
                }
            ],
            "sessions": [
                {
                    "session_id": "s_zero",
                    "vehicle_class": "ldv",
                    "arrival_step": 0,
                    "departure_step": 3,
                    "battery_capacity_kwh": 60.0,
                    "arrival_soc": 0.20,
                    "target_soc": 0.80,
                    "max_charge_kw": 150.0,
                }
            ],
        }
    )
    assert sim_zero_cap["summary"]["total_delivered_kwh"] == 0.0
    assert sim_zero_cap["summary"]["total_unserved_kwh"] == pytest.approx(36.0)

    # Integrated hub with time-varying grid_import_cap_profile_kw & explicit AFIR flags
    prof_res = analyze_afir_ev_charging_hub(
        {
            "corridor_tier": "ten_t_core",
            "milestone_year": 2027,
            "min_mcs_points": 1,
            "evaluate_ldv": True,
            "evaluate_hdv": True,
            "evaluate_safe_parking": False,
            "horizon_steps": 4,
            "dt_hours": 0.5,
            "dispensers": [
                {"dispenser_id": "l1", "dispenser_type": "ldv_fast", "rated_kw": 300.0},
                {"dispenser_id": "l2", "dispenser_type": "ldv_fast", "rated_kw": 300.0},
                {"dispenser_id": "m1", "dispenser_type": "hdv_mcs", "rated_kw": 1000.0},
                {"dispenser_id": "h1", "dispenser_type": "hdv_ccs", "rated_kw": 1800.0},
            ],
            "sessions": [
                {
                    "session_id": "t1",
                    "vehicle_class": "hdv_mcs",
                    "arrival_step": 1,
                    "departure_step": 3,
                    "battery_capacity_kwh": 500.0,
                    "arrival_soc": 0.20,
                    "target_soc": 0.80,
                    "max_charge_kw": 1000.0,
                }
            ],
            "spot_price_eur_per_kwh": [0.05, 0.30, 0.30, 0.05],
            "grid_import_cap_profile_kw": [600.0, 400.0, 400.0, 600.0],
            "grid_upgrade_capex_eur": 100_000.0,
            "grid_upgrade_deferral_years": 0.0,
            "bess_fixed_opex_eur_per_kw_year": 5000.0,  # forces negative annual cashflow
            "annualization_factor": 1.0,
            "auto_size_bess": True,
        }
    )
    assert prof_res["bess_sizing"]["feasible"] is True
    econ = prof_res["bess_sizing"]["economics"]
    assert econ["avoided_grid_upgrade_pv_eur"] == 0.0
    assert econ["simple_payback_years"] is None
    assert econ["discounted_payback_years"] is None

    # Additional schema validation errors
    with pytest.raises(ValueError):
        evaluate_afir_compliance({"evaluate_ldv": "yes"})
    with pytest.raises(ValueError):
        evaluate_afir_compliance({"ldv_chargers_kw": "bad"})
    with pytest.raises(ValueError):
        simulate_ev_charging_sessions(
            {
                "horizon_steps": 2,
                "dispensers": [
                    {
                        "dispenser_id": "",
                        "dispenser_type": "ldv_fast",
                        "rated_kw": 150.0,
                    }
                ],
                "sessions": [],
            }
        )
    with pytest.raises(ValueError):
        simulate_ev_charging_sessions(
            {
                "horizon_steps": 2,
                "dispensers": [
                    {
                        "dispenser_id": "d1",
                        "dispenser_type": "invalid_type",
                        "rated_kw": 150.0,
                    }
                ],
                "sessions": [],
            }
        )
    with pytest.raises(ValueError):
        simulate_ev_charging_sessions(
            {
                "horizon_steps": 2,
                "dispensers": [
                    {
                        "dispenser_id": "d1",
                        "dispenser_type": "ldv_fast",
                        "rated_kw": 150.0,
                        "compatible_classes": [],
                    }
                ],
                "sessions": [],
            }
        )
    with pytest.raises(ValueError):
        simulate_ev_charging_sessions(
            {
                "horizon_steps": 2,
                "dispensers": [
                    {
                        "dispenser_id": "d1",
                        "dispenser_type": "ldv_fast",
                        "rated_kw": 150.0,
                        "compatible_classes": ["spaceship"],
                    }
                ],
                "sessions": [],
            }
        )
    with pytest.raises(ValueError):
        simulate_ev_charging_sessions(
            {
                "horizon_steps": 2,
                "dispensers": [
                    {
                        "dispenser_id": "d1",
                        "dispenser_type": "ldv_fast",
                        "rated_kw": 150.0,
                    }
                ],
                "sessions": "not_a_list",
            }
        )
    with pytest.raises(ValueError):
        simulate_ev_charging_sessions(
            {
                "horizon_steps": 2,
                "dispensers": [
                    {
                        "dispenser_id": "d1",
                        "dispenser_type": "ldv_fast",
                        "rated_kw": 150.0,
                    }
                ],
                "sessions": [
                    {
                        "session_id": "s1",
                        "vehicle_class": "unknown_class",
                        "arrival_step": 0,
                        "departure_step": 1,
                        "battery_capacity_kwh": 60.0,
                        "arrival_soc": 0.2,
                        "target_soc": 0.8,
                        "max_charge_kw": 150.0,
                    }
                ],
            }
        )
    with pytest.raises(ValueError):
        simulate_ev_charging_sessions(
            {
                "horizon_steps": 2,
                "dispensers": [
                    {
                        "dispenser_id": "d1",
                        "dispenser_type": "ldv_fast",
                        "rated_kw": 150.0,
                    }
                ],
                "sessions": [
                    {
                        "session_id": "s1",
                        "vehicle_class": "ldv",
                        "arrival_step": 0,
                        "departure_step": 1,
                        "battery_capacity_kwh": 60.0,
                        "arrival_soc": 0.2,
                        "target_soc": 0.8,
                        "max_charge_kw": 150.0,
                    },
                    {
                        "session_id": "s1",
                        "vehicle_class": "ldv",
                        "arrival_step": 0,
                        "departure_step": 1,
                        "battery_capacity_kwh": 60.0,
                        "arrival_soc": 0.2,
                        "target_soc": 0.8,
                        "max_charge_kw": 150.0,
                    },
                ],
            }
        )
    # Tight grid cap + negative prices unconditional baseline dominance check
    for neg_price in (-0.50, -0.15, -0.02, 0.0):
        res_neg = optimize_bess_booster_dispatch(
            {
                "charging_demand_kw": [900.0, 200.0, 1100.0, 150.0],
                "pv_generation_kw": [0.0, 250.0, 100.0, 0.0],
                "spot_price_eur_per_kwh": [0.35, neg_price, 0.45, neg_price],
                "grid_import_cap_kw": 500.0,
                "peak_demand_charge_eur_per_kw": 15.0,
                "voll_eur_per_kwh": 8.0,
                "bess_capacity_kwh": 1500.0,
                "bess_power_kw": 700.0,
                "soc_min_fraction": 0.10,
                "soc_max_fraction": 0.90,
                "initial_soc_fraction": 0.50,
                "self_discharge_rate_per_hour": 0.0,
                "degradation_cost_eur_per_kwh": 0.01,
            }
        )
        assert res_neg["savings"]["idle_bess_feasible"] is True
        assert (
            res_neg["costs"]["total_cost_eur"]
            <= res_neg["baseline"]["total_cost_eur"] + 1e-9
        )
        lp_neg = _solve_reference_lp(
            {
                "charging_demand_kw": [900.0, 200.0, 1100.0, 150.0],
                "pv_generation_kw": [0.0, 250.0, 100.0, 0.0],
                "spot_price_eur_per_kwh": [0.35, neg_price, 0.45, neg_price],
                "grid_import_cap_kw": 500.0,
                "peak_demand_charge_eur_per_kw": 15.0,
                "voll_eur_per_kwh": 8.0,
                "bess_capacity_kwh": 1500.0,
                "bess_power_kw": 700.0,
                "soc_min_fraction": 0.10,
                "soc_max_fraction": 0.90,
                "initial_soc_fraction": 0.50,
                "self_discharge_rate_per_hour": 0.0,
                "degradation_cost_eur_per_kwh": 0.01,
            }
        )
        assert abs(res_neg["costs"]["total_cost_eur"] - lp_neg) < 1e-9


# ---------------------------------------------------------------------------
# 10. Independent Verifier R1 Regression Suite (All 4 Defects)
# ---------------------------------------------------------------------------


def test_r1_defect1_negative_price_upper_bus_cap_and_200_lp_trials() -> None:
    """Regression for Defect 1: uhi > u_max boundary under extreme negative spot prices."""
    repro: dict[str, Any] = {
        "charging_demand_kw": [0.0, 0.0],
        "spot_price_eur_per_kwh": [-0.80, -0.50],
        "grid_import_cap_profile_kw": [100.0, 1000.0],
        "bess_capacity_kwh": 1000.0,
        "bess_power_kw": 500.0,
        "soc_min_fraction": 0.10,
        "soc_max_fraction": 0.90,
        "initial_soc_fraction": 0.85,
        "charge_efficiency": 0.80,
        "discharge_efficiency": 0.80,
        "degradation_cost_eur_per_kwh": 0.10,
        "dt_hours": 1.0,
    }
    dp_res = optimize_bess_booster_dispatch(repro)
    lp_cost = _solve_reference_lp(repro)
    assert dp_res["costs"]["total_cost_eur"] == pytest.approx(lp_cost, abs=1e-9)
    assert dp_res["costs"]["total_cost_eur"] == pytest.approx(-150.0, abs=1e-9)
    assert dp_res["solver_diagnostics"]["max_power_balance_residual_kw"] < 1e-9
    assert dp_res["solver_diagnostics"]["max_soc_balance_residual_kwh"] < 1e-9

    # 200 randomized single-step & multi-step extreme negative-price trials vs HiGHS LP
    rng = random.Random(299_1001)
    for trial in range(200):
        horizon = 1 if trial < 60 else rng.choice([2, 3, 5, 8, 12])
        dt = rng.choice([0.25, 0.5, 1.0])
        spot = [rng.uniform(-1.50, 0.30) for _ in range(horizon)]
        demand = [
            0.0 if rng.random() < 0.45 else rng.uniform(0.0, 600.0)
            for _ in range(horizon)
        ]
        pv = [
            0.0 if rng.random() < 0.50 else rng.uniform(0.0, 400.0)
            for _ in range(horizon)
        ]
        grid_caps = [rng.uniform(20.0, 1200.0) for _ in range(horizon)]
        export_cap = rng.choice([0.0, rng.uniform(50.0, 400.0)])
        export_price = [rng.uniform(-0.50, 0.40) for _ in range(horizon)]
        e_cap = rng.uniform(200.0, 2000.0)
        p_ch = rng.uniform(100.0, 1000.0)
        p_dis = rng.uniform(100.0, 1000.0)
        soc_min = rng.uniform(0.0, 0.20)
        soc_max = rng.uniform(max(soc_min + 0.15, 0.60), 1.0)
        init_soc = rng.uniform(soc_min, soc_max)
        eta_c = rng.uniform(0.70, 0.98)
        eta_d = rng.uniform(0.70, 0.98)
        deg = rng.choice([0.0, rng.uniform(0.0, 0.15)])
        c_peak = 0.0 if trial % 4 != 0 else rng.uniform(0.5, 10.0)

        p: dict[str, Any] = {
            "charging_demand_kw": demand,
            "pv_generation_kw": pv,
            "spot_price_eur_per_kwh": spot,
            "export_price_eur_per_kwh": export_price,
            "dt_hours": dt,
            "grid_import_cap_profile_kw": grid_caps,
            "grid_export_cap_kw": export_cap,
            "peak_demand_charge_eur_per_kw": c_peak,
            "voll_eur_per_kwh": rng.uniform(2.0, 10.0),
            "bess_capacity_kwh": e_cap,
            "bess_charge_power_kw": p_ch,
            "bess_discharge_power_kw": p_dis,
            "soc_min_fraction": soc_min,
            "soc_max_fraction": soc_max,
            "initial_soc_fraction": init_soc,
            "charge_efficiency": eta_c,
            "discharge_efficiency": eta_d,
            "degradation_cost_eur_per_kwh": deg,
        }
        dp_out = optimize_bess_booster_dispatch(p)
        lp_out = _solve_reference_lp(p)
        assert abs(dp_out["costs"]["total_cost_eur"] - lp_out) < 1e-9, (
            f"Neg-price trial {trial}: DP={dp_out['costs']['total_cost_eur']:.12f} "
            f"vs LP={lp_out:.12f}"
        )
        assert dp_out["solver_diagnostics"]["max_power_balance_residual_kw"] < 1e-9
        assert dp_out["solver_diagnostics"]["max_soc_balance_residual_kwh"] < 1e-9


def test_r1_defect2_extreme_decay_gamma_zero_and_subnormal_match_lp() -> None:
    """Regression for Defect 2: exact decoupled dispatch when gamma underflows to 0 or ~1e-293."""
    for dt_hours in (1200.0, 1000.0, 200.0):
        for c_peak in (0.0, 8.0):
            p: dict[str, Any] = {
                "charging_demand_kw": [200.0, 500.0, 150.0, 400.0],
                "pv_generation_kw": [0.0, 100.0, 250.0, 0.0],
                "spot_price_eur_per_kwh": [0.15, 0.35, -0.20, 0.25],
                "dt_hours": dt_hours,
                "grid_import_cap_kw": 350.0,
                "peak_demand_charge_eur_per_kw": c_peak,
                "voll_eur_per_kwh": 6.0,
                "bess_capacity_kwh": 1000.0,
                "bess_power_kw": 300.0,
                "soc_min_fraction": 0.10,
                "soc_max_fraction": 0.90,
                "initial_soc_fraction": 0.50,
                "terminal_soc_min_fraction": 0.20,
                "terminal_soc_max_fraction": 0.80,
                "charge_efficiency": 0.92,
                "discharge_efficiency": 0.90,
                "self_discharge_rate_per_hour": 0.49,
                "degradation_cost_eur_per_kwh": 0.02,
            }
            dp_res = optimize_bess_booster_dispatch(p)
            lp_cost = _solve_reference_lp(p)
            assert abs(dp_res["costs"]["total_cost_eur"] - lp_cost) < 1e-9, (
                f"dt={dt_hours}, c_peak={c_peak}: DP={dp_res['costs']['total_cost_eur']} vs LP={lp_cost}"
            )
            assert dp_res["solver_diagnostics"]["max_power_balance_residual_kw"] < 1e-9
            assert dp_res["solver_diagnostics"]["max_soc_balance_residual_kwh"] < 1e-9

    # Infeasible decoupled step (cannot reach soc_min when gamma == 0 and charge power too small)
    with pytest.raises(ValueError, match="Infeasible BESS trajectory"):
        optimize_bess_booster_dispatch(
            {
                "charging_demand_kw": [0.0, 0.0],
                "spot_price_eur_per_kwh": [0.20, 0.20],
                "dt_hours": 1200.0,
                "grid_import_cap_kw": 500.0,
                "bess_capacity_kwh": 10000.0,
                "bess_power_kw": 0.1,
                "soc_min_fraction": 0.50,
                "soc_max_fraction": 0.90,
                "initial_soc_fraction": 0.60,
                "self_discharge_rate_per_hour": 0.49,
            }
        )


def test_r1_defect3_bounded_feasible_interval_and_export_dissipation() -> None:
    """Regression for Defect 3a & 3b: bounded feasible [E_min, E_max] & export/dissipation."""
    # 3a: Verifier repro — term_min > init_soc creates bounded feasible interval [375, 1000] kWh
    # (starting at total_deficit / usable_frac = 3750 kWh overshoots the upper bound!)
    demand_3a = [0.0, 800.0] * 10 + [0.0, 0.0]
    p_3a: dict[str, Any] = {
        "charging_demand_kw": demand_3a,
        "spot_price_eur_per_kwh": [0.10] * len(demand_3a),
        "dt_hours": 1.0,
        "grid_import_cap_kw": 500.0,
        "voll_eur_per_kwh": 10.0,
        "soc_min_fraction": 0.10,
        "soc_max_fraction": 0.90,
        "initial_soc_fraction": 0.20,
        "terminal_soc_min_fraction": 0.80,
        "charge_efficiency": 1.0,
        "discharge_efficiency": 1.0,
    }
    res_3a = size_bess_booster(p_3a)
    assert res_3a["feasible"] is True
    assert res_3a["min_bess_power_kw"] == pytest.approx(300.0, abs=1e-9)
    assert res_3a["min_bess_capacity_kwh"] == pytest.approx(375.0, abs=1e-3)
    assert res_3a["sized_unserved_kwh"] == pytest.approx(0.0, abs=1e-9)

    # 3a with round-trip losses (eta=0.95) and asymmetric charge headroom (ratio=1.5):
    # still a bounded feasible interval well below total_deficit / (eta_d * usable_frac)
    res_3a_lossy = size_bess_booster(
        {
            **p_3a,
            "charge_efficiency": 0.95,
            "discharge_efficiency": 0.95,
            "charge_to_discharge_power_ratio": 1.5,
        }
    )
    assert res_3a_lossy["feasible"] is True
    assert float(res_3a_lossy["min_bess_capacity_kwh"]) <= 500.0
    assert res_3a_lossy["sized_unserved_kwh"] == pytest.approx(0.0, abs=1e-9)

    # 3a genuinely infeasible when round-trip loss exceeds symmetric 300 kW recharge
    res_3a_infeas = size_bess_booster(
        {
            **p_3a,
            "charge_efficiency": 0.95,
            "discharge_efficiency": 0.95,
            "charge_to_discharge_power_ratio": 1.0,
        }
    )
    assert res_3a_infeas["feasible"] is False

    # 3b: Verifier repro — grid_export_cap_kw=500 allows discharging from init=0.80 to term_max=0.30
    p_exp: dict[str, Any] = {
        "charging_demand_kw": [600.0, 0.0, 0.0, 0.0],
        "spot_price_eur_per_kwh": [0.25, 0.10, 0.10, 0.10],
        "export_price_eur_per_kwh": [0.05, 0.05, 0.05, 0.05],
        "dt_hours": 1.0,
        "grid_import_cap_kw": 400.0,
        "grid_export_cap_kw": 500.0,
        "voll_eur_per_kwh": 8.0,
        "soc_min_fraction": 0.10,
        "soc_max_fraction": 0.90,
        "initial_soc_fraction": 0.80,
        "terminal_soc_min_fraction": 0.10,
        "terminal_soc_max_fraction": 0.30,
        "charge_efficiency": 0.95,
        "discharge_efficiency": 0.95,
    }
    res_exp = size_bess_booster(p_exp)
    assert res_exp["feasible"] is True
    assert res_exp["sized_unserved_kwh"] == pytest.approx(0.0, abs=1e-9)
    assert res_exp["dispatch_verification"] is not None
    assert (
        res_exp["dispatch_verification"]["energy_summary"]["terminal_soc_kwh"]
        <= 0.30 * float(res_exp["min_bess_capacity_kwh"]) + 1e-6
    )

    # 3b (dissipation): even with grid_export_cap_kw=0 and zero late demand, eta_c*eta_d < 1
    # allows discharging down to terminal_soc_max via round-trip dissipation
    p_diss: dict[str, Any] = {
        "charging_demand_kw": [600.0, 0.0, 0.0, 0.0, 0.0, 0.0],
        "spot_price_eur_per_kwh": [0.25] * 6,
        "dt_hours": 1.0,
        "grid_import_cap_kw": 400.0,
        "grid_export_cap_kw": 0.0,
        "voll_eur_per_kwh": 8.0,
        "soc_min_fraction": 0.10,
        "soc_max_fraction": 0.90,
        "initial_soc_fraction": 0.85,
        "terminal_soc_min_fraction": 0.10,
        "terminal_soc_max_fraction": 0.30,
        "charge_efficiency": 0.85,
        "discharge_efficiency": 0.85,
    }
    res_diss = size_bess_booster(p_diss)
    assert res_diss["feasible"] is True
    assert res_diss["sized_unserved_kwh"] == pytest.approx(0.0, abs=1e-9)


def test_r1_defect4_tight_p_lo_and_100_peak_charge_sizing_trials() -> None:
    """Regression for Defect 4a & 4b: tight p_lo LP parity & zero unserved under peak charge."""
    # 4a: Terminal recharge forces minimum feasible peak grid import == 200.0 kW
    # E_0 = 100, E_T_min = 860 over 4h with eta_c = 0.95 -> need 760 / 0.95 = 800 kWh import
    # -> minimum uniform peak grid import = 800 / 4 = 200.0 kW exact!
    p_4a: dict[str, Any] = {
        "charging_demand_kw": [0.0, 0.0, 0.0, 0.0],
        "spot_price_eur_per_kwh": [0.10, 0.10, 0.10, 0.10],
        "dt_hours": 1.0,
        "grid_import_cap_kw": 1000.0,
        "peak_demand_charge_eur_per_kw": 200.0,
        "voll_eur_per_kwh": 10.0,
        "bess_capacity_kwh": 1000.0,
        "bess_power_kw": 500.0,
        "soc_min_fraction": 0.10,
        "soc_max_fraction": 0.90,
        "initial_soc_fraction": 0.10,
        "terminal_soc_min_fraction": 0.86,
        "terminal_soc_max_fraction": 0.90,
        "charge_efficiency": 0.95,
        "discharge_efficiency": 0.95,
        "degradation_cost_eur_per_kwh": 0.0,
    }
    dp_4a = optimize_bess_booster_dispatch(p_4a)
    lp_4a = _solve_reference_lp(p_4a)
    assert lp_4a == pytest.approx(40080.0, abs=1e-9)
    assert abs(dp_4a["costs"]["total_cost_eur"] - lp_4a) < 1e-9
    assert dp_4a["energy_summary"]["peak_grid_import_kw"] == pytest.approx(
        200.0, abs=1e-9
    )
    assert dp_4a["solver_diagnostics"]["max_soc_balance_residual_kwh"] < 1e-9
    assert dp_4a["solver_diagnostics"]["max_power_balance_residual_kw"] < 1e-9

    # 4b: 100 randomized size_bess_booster trials with peak_demand_charge in [1, 15]
    # and voll in [5, 20] -> sized_unserved_kwh MUST be 0.0 whenever feasible!
    rng = random.Random(299_4002)
    feasible_count = 0
    for trial in range(100):
        horizon = rng.choice([8, 12, 16, 24])
        dt = rng.choice([0.25, 0.5, 1.0])
        grid_cap = rng.uniform(300.0, 700.0)
        demand = [
            rng.uniform(grid_cap + 50.0, grid_cap + 600.0)
            if (t % 4 == 2)
            else rng.uniform(0.0, grid_cap * 0.4)
            for t in range(horizon)
        ]
        pv = [rng.uniform(0.0, 150.0) for _ in range(horizon)]
        spot = [rng.uniform(-0.10, 0.45) for _ in range(horizon)]
        c_peak = rng.uniform(1.0, 15.0)
        voll = rng.uniform(5.0, 20.0)
        sz = size_bess_booster(
            {
                "charging_demand_kw": demand,
                "pv_generation_kw": pv,
                "spot_price_eur_per_kwh": spot,
                "dt_hours": dt,
                "grid_import_cap_kw": grid_cap,
                "peak_demand_charge_eur_per_kw": c_peak,
                "voll_eur_per_kwh": voll,
                "soc_min_fraction": 0.10,
                "soc_max_fraction": 0.90,
                "initial_soc_fraction": rng.uniform(0.25, 0.75),
                "charge_efficiency": rng.uniform(0.88, 0.98),
                "discharge_efficiency": rng.uniform(0.88, 0.98),
                "degradation_cost_eur_per_kwh": rng.uniform(0.0, 0.04),
                "include_timeseries": False,
            }
        )
        if sz["feasible"]:
            feasible_count += 1
            assert sz["sized_unserved_kwh"] == pytest.approx(0.0, abs=1e-9), (
                f"Trial {trial} (c_peak={c_peak:.2f}, voll={voll:.2f}, dt={dt}): "
                f"sized_unserved_kwh={sz['sized_unserved_kwh']}"
            )
            assert sz["dispatch_verification"] is not None
            diag = sz["dispatch_verification"]["solver_diagnostics"]
            assert diag["max_power_balance_residual_kw"] < 1e-8
            assert diag["max_soc_balance_residual_kwh"] < 1e-8
    assert feasible_count >= 90


@pytest.mark.parametrize("auto_size", [True, False])
def test_hub_session_default_step_preserves_delivered_energy(auto_size: bool) -> None:
    result = analyze_afir_ev_charging_hub(
        {
            "dispensers": [{"dispenser_id": "d1", "rated_kw": 300.0}],
            "sessions": [
                {
                    "session_id": "s1",
                    "vehicle_class": "ldv",
                    "arrival_step": 0,
                    "departure_step": 2,
                    "battery_capacity_kwh": 100.0,
                    "arrival_soc": 0.2,
                    "target_soc": 0.8,
                    "max_charge_kw": 300.0,
                }
            ],
            "spot_price_eur_per_kwh": [0.20, 0.20, 0.10, 0.10],
            "grid_import_cap_kw": 100.0,
            "auto_size_bess": auto_size,
        }
    )
    dispatch = result["bess_dispatch"]
    # The EV charges from 20% to 80% of a 100 kWh battery.
    assert dispatch["energy_summary"]["total_demand_kwh"] == pytest.approx(60.0)
    assert dispatch["solver_diagnostics"]["dt_hours"] == 0.25
    if auto_size:
        # 35 kWh above the grid limit, 95% efficiency, 40% usable initial SoC.
        assert result["bess_sizing"]["min_bess_capacity_kwh"] == pytest.approx(
            35.0 / (0.95 * 0.4), abs=1e-4
        )


def test_zero_bess_sizing_verifies_full_service_despite_economic_shedding() -> None:
    result = size_bess_booster(
        {
            "charging_demand_kw": [100.0, 0.0],
            "spot_price_eur_per_kwh": [0.10, 0.10],
            "grid_import_cap_kw": 200.0,
            "peak_demand_charge_eur_per_kw": 20.0,
            "voll_eur_per_kwh": 5.0,
        }
    )
    assert result["min_bess_capacity_kwh"] == 0.0
    assert result["baseline_unserved_kwh"] == pytest.approx(100.0)
    dispatch = result["dispatch_verification"]["energy_summary"]
    assert dispatch["total_unserved_kwh"] == result["sized_unserved_kwh"] == 0.0
    assert dispatch["total_grid_import_kwh"] == pytest.approx(100.0)


def test_sizing_rejects_recharge_even_slightly_below_required_energy() -> None:
    result = size_bess_booster(
        {
            "charging_demand_kw": [200.0 + 1e-10, 0.0],
            "spot_price_eur_per_kwh": [0.20, 0.10],
            "grid_import_cap_profile_kw": [100.0, 100.0 - 1e-10],
            "soc_min_fraction": 0.0,
            "soc_max_fraction": 1.0,
            "initial_soc_fraction": 0.5,
            "terminal_soc_min_fraction": 0.5,
            "terminal_soc_max_fraction": 0.5,
            "charge_efficiency": 1.0,
            "discharge_efficiency": 1.0,
            "max_bess_capacity_kwh": 1000.0,
        }
    )
    # The second step cannot replace the first step's discharge at any capacity.
    assert result["feasible"] is False
    assert result["infeasibility_reason"] == "insufficient_recharge_energy_or_cap"


def test_peak_dispatch_matches_lp_when_large_pv_nearly_cancels_load() -> None:
    params = {
        "charging_demand_kw": [50000.5, 50000.0],
        "pv_generation_kw": [50000.0, 50000.0],
        "spot_price_eur_per_kwh": [0.30, 0.10],
        "grid_import_cap_kw": 100.0,
        "peak_demand_charge_eur_per_kw": 10.0,
        "voll_eur_per_kwh": 5.0,
        "bess_capacity_kwh": 100.0,
        "bess_power_kw": 50.0,
        "charge_efficiency": 0.93,
        "discharge_efficiency": 0.94,
    }
    result = optimize_bess_booster_dispatch(params)
    assert result["costs"]["total_cost_eur"] == pytest.approx(
        _solve_reference_lp(params), abs=1e-8
    )
    assert result["solver_diagnostics"]["max_power_balance_residual_kw"] < 1e-8


def test_hub_zero_capacity_booster_cannot_supply_sessions_or_afir_pool() -> None:
    result = analyze_afir_ev_charging_hub(
        {
            "milestone_year": 2025,
            "dispensers": [{"dispenser_id": "d1", "rated_kw": 400.0}],
            "sessions": [
                {
                    "session_id": "s1",
                    "vehicle_class": "ldv",
                    "arrival_step": 0,
                    "departure_step": 1,
                    "battery_capacity_kwh": 1000.0,
                    "arrival_soc": 0.1,
                    "target_soc": 0.5,
                    "max_charge_kw": 400.0,
                }
            ],
            "dt_hours": 1.0,
            "spot_price_eur_per_kwh": [0.10],
            "grid_import_cap_kw": 200.0,
            "auto_size_bess": False,
            "bess_capacity_kwh": 0.0,
            "bess_power_kw": 1400.0,
        }
    )
    simulations = result["session_simulation"]
    assert simulations["grid_only"]["summary"]["total_delivered_kwh"] == 200.0
    assert simulations["with_booster"]["summary"]["total_delivered_kwh"] == 200.0
    compliance = result["afir_compliance_with_booster"]
    assert compliance["hub_simultaneous_power_kw"] == 200.0
    assert compliance["overall_compliant"] is False


def test_hub_compliance_uses_lowest_cap_from_the_dispatch_profile() -> None:
    result = analyze_afir_ev_charging_hub(
        {
            "ldv_chargers_kw": [300.0, 300.0],
            "charging_demand_kw": [600.0, 600.0],
            "spot_price_eur_per_kwh": [0.10, 0.10],
            "auto_size_bess": False,
            "grid_import_cap_kw": 5000.0,
            "grid_import_cap_profile_kw": [700.0, 500.0],
        }
    )
    assert result["bess_dispatch"]["timeseries"]["grid_import_kw"] == [600.0, 500.0]
    compliance = result["afir_compliance_without_booster"]
    assert compliance["hub_simultaneous_power_kw"] == 500.0
    assert compliance["overall_compliant"] is False


@pytest.mark.parametrize("evaluate_hdv", [True, False])
def test_afir_mcs_requirement_shares_hdv_pool_but_not_ldv_power(
    evaluate_hdv: bool,
) -> None:
    result = evaluate_afir_compliance(
        {
            "corridor_tier": "ten_t_core",
            "milestone_year": 2025,
            "ldv_chargers_kw": [400.0],
            "hdv_chargers_kw": [1000.0] * 3,
            "evaluate_hdv": evaluate_hdv,
            "require_mcs": True,
            "min_mcs_points": 3,
            "grid_import_cap_kw": 3000.0,
        }
    )
    # The existing HDV pool serves MCS; the separate LDV pool needs another 400 kW.
    assert result["total_required_pool_kw"] == 3400.0
    assert result["total_installed_pool_kw"] == 3400.0
    assert result["hub_power_ceiling_deficit_kw"] == 400.0
    assert result["overall_compliant"] is False


def test_nearly_lossless_dispatch_at_maximum_net_discharge_balances_power() -> None:
    result = optimize_bess_booster_dispatch(
        {
            "charging_demand_kw": [100.0, 100.0000004],
            "spot_price_eur_per_kwh": [0.20, 0.10],
            "grid_import_cap_kw": 100.0,
            "bess_capacity_kwh": 1000.0,
            "bess_power_kw": 1e9,
            "initial_soc_fraction": 0.5,
            "terminal_soc_min_fraction": 0.1,
            "terminal_soc_max_fraction": (300.0 - 4e-7) / 1000.0,
            "charge_efficiency": 1.0 - 4e-16,
            "discharge_efficiency": 1.0,
        }
    )
    # The battery can meet the SoC target by serving exactly the two EV loads.
    assert result["timeseries"]["bess_discharge_kw"] == pytest.approx(
        [100.0, 100.0000004], rel=0.0, abs=1e-9
    )
    assert result["solver_diagnostics"]["max_power_balance_residual_kw"] < 1e-9
    assert all(map(math.isfinite, result["timeseries"]["shadow_price_eur_per_kwh"]))


def test_sizing_treats_float_noise_above_grid_cap_as_no_booster() -> None:
    # 300.1 + 90.8 == 390.90000000000003 in float64: rounding noise, not a shortfall.
    result = size_bess_booster(
        {
            "charging_demand_kw": [300.1 + 90.8, 0.0],
            "spot_price_eur_per_kwh": [0.1, 0.1],
            "grid_import_cap_kw": 390.9,
        }
    )
    assert result["feasible"] is True
    assert result["min_bess_capacity_kwh"] == 0.0
    verification = result["dispatch_verification"]["energy_summary"]
    assert verification["total_unserved_kwh"] == 0.0
    assert verification["total_grid_import_kwh"] == pytest.approx(390.9)


def test_hub_sessions_at_exact_grid_cap_need_no_booster() -> None:
    result = analyze_afir_ev_charging_hub(
        {
            "dispensers": [
                {"dispenser_id": "d1", "rated_kw": 300.1},
                {"dispenser_id": "d2", "rated_kw": 90.8},
            ],
            "sessions": [
                {
                    "session_id": "s1",
                    "vehicle_class": "ldv",
                    "arrival_step": 0,
                    "departure_step": 4,
                    "battery_capacity_kwh": 400.0,
                    "arrival_soc": 0.1,
                    "target_soc": 0.9,
                    "max_charge_kw": 300.1,
                },
                {
                    "session_id": "s2",
                    "vehicle_class": "ldv",
                    "arrival_step": 0,
                    "departure_step": 4,
                    "battery_capacity_kwh": 400.0,
                    "arrival_soc": 0.1,
                    "target_soc": 0.9,
                    "max_charge_kw": 90.8,
                },
            ],
            "spot_price_eur_per_kwh": [0.2, 0.2, 0.1, 0.1],
            "grid_import_cap_kw": 390.9,
        }
    )
    sizing = result["bess_sizing"]
    assert sizing["feasible"] is True
    assert sizing["min_bess_capacity_kwh"] == 0.0
    assert result["bess_dispatch"]["energy_summary"]["total_unserved_kwh"] == 0.0
