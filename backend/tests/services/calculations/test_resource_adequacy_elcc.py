"""Comprehensive unit, property, LP cross-check, and stress tests for resource_adequacy_elcc."""

from __future__ import annotations

import ast
import copy
import itertools
import math
import random
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from scipy.optimize import linprog  # type: ignore[import-untyped]

from app.services.calculations import resource_adequacy_elcc as ra_mod
from app.services.calculations.resource_adequacy_elcc import (
    EU_LOLE_STANDARDS_HOURS,
    build_copt,
    calculate_elcc,
    calculate_elcc_penetration_curve,
    calculate_portfolio_elcc_synergy,
    calculate_resource_adequacy,
    dispatch_bess_adequacy,
)


# ---------------------------------------------------------------------------
# Independent reference oracles (exact 2^N / Cartesian enumeration & HiGHS LP)
# ---------------------------------------------------------------------------
def _brute_force_copt(
    units: list[dict[str, Any]],
) -> tuple[float, dict[float, float]]:
    """Exact Cartesian-product enumeration over all unit outage combinations."""
    expanded: list[list[tuple[float, float]]] = []
    total_cap = 0.0
    for u in units:
        cap = float(u["capacity_mw"])
        cnt = int(u.get("count", 1))
        total_cap += cap * cnt
        if "outage_states" in u:
            states = [
                (float(s["outage_mw"]), float(s["probability"]))
                for s in u["outage_states"]
            ]
        else:
            q = float(u["forced_outage_rate"])
            states = [(0.0, 1.0 - q), (cap, q)]
        for _ in range(cnt):
            expanded.append(states)

    accum: dict[float, list[float]] = {}
    for combo in itertools.product(*expanded):
        out_mw = round(math.fsum(x for x, _ in combo), 12)
        if out_mw == 0.0:
            out_mw = 0.0
        prob = 1.0
        for _, p in combo:
            prob *= p
        if prob > 0.0:
            accum.setdefault(out_mw, []).append(prob)

    return total_cap, {k: math.fsum(ps) for k, ps in sorted(accum.items())}


def _solve_bess_adequacy_highs_lp(
    net_load_mw: list[float],
    copt_dict: dict[str, Any],
    bess: dict[str, Any],
    step_hours: float,
) -> float:
    """Independent dense scipy.optimize.linprog(method='highs') EENS-minimizing BESS LP.

    Variables:
        c[0..T-1]         : charging power (MW)
        d[0..T-1]         : discharging power (MW)
        s[0..T-1]         : end-of-step SoC (MWh)
        z[t, k] (T * M)   : unserved power in COPT state k at step t (MW)
    """
    t_len = len(net_load_mw)
    states: list[dict[str, float]] = copt_dict["states"]
    m_len = len(states)

    p_ch = float(bess.get("charge_power_mw", bess.get("power_mw", 0.0)))
    p_dis = float(bess.get("discharge_power_mw", bess.get("power_mw", 0.0)))
    if "energy_mwh" in bess:
        e_max = float(bess["energy_mwh"])
    else:
        e_max = max(p_ch, p_dis) * float(bess["duration_hours"])
    e_min = float(bess.get("min_soc_mwh", 0.0))
    eta_c = float(bess.get("charge_efficiency", 1.0))
    eta_d = float(bess.get("discharge_efficiency", 1.0))
    if "retention_per_step" in bess:
        gamma = float(bess["retention_per_step"])
    elif "self_discharge_rate_per_hour" in bess:
        gamma = max(0.0, 1.0 - float(bess["self_discharge_rate_per_hour"]) * step_hours)
    else:
        gamma = 1.0
    if "initial_soc_mwh" in bess:
        s_init = float(bess["initial_soc_mwh"])
    elif "initial_soc_fraction" in bess:
        s_init = e_min + float(bess["initial_soc_fraction"]) * (e_max - e_min)
    else:
        s_init = e_min + 0.5 * (e_max - e_min)
    s_final_min = float(bess.get("final_min_soc_mwh", e_min))

    n_vars = 3 * t_len + t_len * m_len
    obj = np.zeros(n_vars, dtype=np.float64)
    for t in range(t_len):
        for k in range(m_len):
            z_idx = 3 * t_len + t * m_len + k
            obj[z_idx] = step_hours * float(states[k]["probability"])

    # Equality constraints: s_t - gamma * s_{t-1} - eta_c * dt * c_t + (dt / eta_d) * d_t = 0
    a_eq = np.zeros((t_len, n_vars), dtype=np.float64)
    b_eq = np.zeros(t_len, dtype=np.float64)
    for t in range(t_len):
        a_eq[t, t] = -eta_c * step_hours  # c_t
        a_eq[t, t_len + t] = step_hours / eta_d  # d_t
        a_eq[t, 2 * t_len + t] = 1.0  # s_t
        if t == 0:
            b_eq[t] = gamma * s_init
        else:
            a_eq[t, 2 * t_len + (t - 1)] = -gamma

    # Inequality constraints: c_t - d_t - z_{t,k} <= A_k - L_t
    n_ub = t_len * m_len
    a_ub = np.zeros((n_ub, n_vars), dtype=np.float64)
    b_ub = np.zeros(n_ub, dtype=np.float64)
    row = 0
    for t in range(t_len):
        l_t = net_load_mw[t]
        for k in range(m_len):
            a_k = float(states[k]["available_mw"])
            z_idx = 3 * t_len + t * m_len + k
            a_ub[row, t] = 1.0
            a_ub[row, t_len + t] = -1.0
            a_ub[row, z_idx] = -1.0
            b_ub[row] = a_k - l_t
            row += 1

    bounds: list[tuple[float, float | None]] = []
    for _ in range(t_len):
        bounds.append((0.0, p_ch))
    for _ in range(t_len):
        bounds.append((0.0, p_dis))
    for t in range(t_len):
        lo_s = s_final_min if t == t_len - 1 else e_min
        bounds.append((lo_s, e_max))
    for _ in range(t_len * m_len):
        bounds.append((0.0, None))

    res = linprog(
        c=obj,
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
    assert res.success, f"HiGHS LP failed: {res.message}"
    return float(res.fun)


def _assert_bess_schedule_feasible(
    res: dict[str, Any],
    net_load_mw: list[float],
    bess: dict[str, Any],
    step_hours: float,
    tol: float = 1e-8,
) -> None:
    p_ch = float(bess.get("charge_power_mw", bess.get("power_mw", 0.0)))
    p_dis = float(bess.get("discharge_power_mw", bess.get("power_mw", 0.0)))
    e_max = (
        float(bess["energy_mwh"])
        if "energy_mwh" in bess
        else max(p_ch, p_dis) * float(bess["duration_hours"])
    )
    e_min = float(bess.get("min_soc_mwh", 0.0))
    eta_c = float(bess.get("charge_efficiency", 1.0))
    eta_d = float(bess.get("discharge_efficiency", 1.0))
    gamma = float(res["retention_per_step"])
    if "initial_soc_mwh" in bess:
        s_init = float(bess["initial_soc_mwh"])
    elif "initial_soc_fraction" in bess:
        s_init = e_min + float(bess["initial_soc_fraction"]) * (e_max - e_min)
    else:
        s_init = e_min + 0.5 * (e_max - e_min)
    s_final_min = float(bess.get("final_min_soc_mwh", e_min))

    charge: list[float] = res["charge_mw"]
    discharge: list[float] = res["discharge_mw"]
    soc: list[float] = res["soc_mwh"]
    net_after: list[float] = res["net_load_after_bess_mw"]

    prev_s = s_init
    for t, l_t in enumerate(net_load_mw):
        c_t = charge[t]
        d_t = discharge[t]
        s_t = soc[t]
        assert -tol <= c_t <= p_ch + tol
        assert -tol <= d_t <= p_dis + tol
        assert e_min - tol <= s_t <= e_max + tol
        expected_s = gamma * prev_s + (eta_c * c_t - d_t / eta_d) * step_hours
        assert abs(s_t - expected_s) <= tol * max(1.0, e_max)
        assert abs(net_after[t] - (l_t + c_t - d_t)) <= tol * max(1.0, abs(l_t))
        prev_s = s_t
    assert soc[-1] >= s_final_min - tol * max(1.0, e_max)


def _make_realistic_day_profile(
    num_days: int,
    step_hours: float = 1.0,
) -> tuple[list[float], list[float], list[float]]:
    """Build deterministic realistic load, PV (per-unit), and Wind (per-unit) profiles."""
    steps_per_day = int(round(24.0 / step_hours))
    load: list[float] = []
    pv_pu: list[float] = []
    wind_pu: list[float] = []
    for day in range(num_days):
        season = 1.0 + 0.12 * math.cos(2.0 * math.pi * day / max(num_days, 1))
        for s in range(steps_per_day):
            hour = s * step_hours
            # Double-peaked load: midday commercial + sharper evening residential peak
            diurnal = (
                0.68
                + 0.16 * math.exp(-0.5 * ((hour - 13.0) / 3.2) ** 2)
                + 0.24 * math.exp(-0.5 * ((hour - 19.0) / 2.2) ** 2)
            )
            load.append(850.0 * season * diurnal)
            # Solar bell curve peaking at 13:00
            if 6.0 <= hour <= 20.0:
                pv = math.sin(math.pi * (hour - 6.0) / 14.0) ** 1.4
            else:
                pv = 0.0
            pv_pu.append(pv)
            # Mildly anti-correlated wind profile
            wind = 0.35 + 0.25 * math.sin(2.0 * math.pi * (day * 24.0 + hour) / 53.0)
            wind_pu.append(min(max(wind, 0.05), 0.95))
    return load, pv_pu, wind_pu


# ---------------------------------------------------------------------------
# 1. Exact Discrete COPT & Quantization Tests
# ---------------------------------------------------------------------------
def test_copt_exact_two_state_matches_brute_force_2n() -> None:
    units = [
        {"unit_id": "ccgt_1", "capacity_mw": 120.0, "forced_outage_rate": 0.04},
        {"unit_id": "ccgt_2", "capacity_mw": 120.0, "forced_outage_rate": 0.05},
        {"unit_id": "coal_1", "capacity_mw": 250.0, "forced_outage_rate": 0.08},
        {"unit_id": "gt_1", "capacity_mw": 55.5, "forced_outage_rate": 0.12},
        {"unit_id": "gt_2", "capacity_mw": 75.5, "forced_outage_rate": 0.07},
        {"unit_id": "nuc_1", "capacity_mw": 400.0, "forced_outage_rate": 0.03},
        {"unit_id": "firm_1", "capacity_mw": 100.0, "forced_outage_rate": 0.0},
    ]
    copt = build_copt({"units": units})
    ref_cap, ref_dist = _brute_force_copt(units)

    assert abs(copt["total_capacity_mw"] - ref_cap) < 1e-14
    assert abs(copt["probability_sum"] - 1.0) < 1e-14
    assert copt["state_count"] == len(ref_dist)

    # Check every individual state probability and cumulative tail probability to < 1e-14
    ref_keys = sorted(ref_dist)
    for idx, state in enumerate(copt["states"]):
        out_mw = state["outage_mw"]
        assert abs(out_mw - ref_keys[idx]) < 1e-12
        assert abs(state["available_mw"] - (ref_cap - out_mw)) < 1e-12
        assert abs(state["probability"] - ref_dist[ref_keys[idx]]) < 1e-14
        expected_cum = math.fsum(ref_dist[k] for k in ref_keys[idx:])
        assert abs(state["cumulative_probability"] - expected_cum) < 1e-14

    ref_expected_out = math.fsum(k * p for k, p in ref_dist.items())
    assert abs(copt["expected_outage_mw"] - ref_expected_out) < 1e-13
    assert abs(copt["expected_available_mw"] - (ref_cap - ref_expected_out)) < 1e-13


def test_copt_exact_multistate_derated_matches_cartesian_product() -> None:
    units: list[dict[str, Any]] = [
        {
            "capacity_mw": 300.0,
            "outage_states": [
                {"outage_mw": 0.0, "probability": 0.85},
                {"outage_mw": 100.0, "probability": 0.08},
                {"outage_mw": 200.0, "probability": 0.04},
                {"outage_mw": 300.0, "probability": 0.03},
            ],
        },
        {
            "capacity_mw": 200.0,
            "outage_states": [
                {"outage_mw": 0.0, "probability": 0.90},
                {"outage_mw": 80.0, "probability": 0.06},
                {"outage_mw": 200.0, "probability": 0.04},
            ],
        },
        {"capacity_mw": 150.0, "forced_outage_rate": 0.05, "count": 2},
    ]
    copt = build_copt({"units": units})
    ref_cap, ref_dist = _brute_force_copt(units)

    assert abs(copt["total_capacity_mw"] - ref_cap) < 1e-14
    assert copt["state_count"] == len(ref_dist)
    for st in copt["states"]:
        assert abs(st["probability"] - ref_dist[st["outage_mw"]]) < 1e-14


def test_copt_quantized_exact_on_grid_and_mean_preserving_off_grid() -> None:
    # Exact when capacities are multiples of capacity_step_mw
    units_grid = [
        {"capacity_mw": 50.0, "forced_outage_rate": 0.05, "count": 4},
        {"capacity_mw": 100.0, "forced_outage_rate": 0.08, "count": 2},
    ]
    exact = build_copt({"units": units_grid})
    quant = build_copt({"units": units_grid, "capacity_step_mw": 25.0})
    assert quant["state_count"] == exact["state_count"]
    for s_ex, s_q in zip(exact["states"], quant["states"], strict=True):
        assert abs(s_ex["outage_mw"] - s_q["outage_mw"]) < 1e-12
        assert abs(s_ex["probability"] - s_q["probability"]) < 1e-14

    # Large 100-unit heterogeneous fleet with non-grid capacities: mean-preserving!
    rng = random.Random(42)
    large_fleet = [
        {
            "capacity_mw": round(rng.uniform(30.0, 350.0), 2),
            "forced_outage_rate": round(rng.uniform(0.02, 0.12), 4),
        }
        for _ in range(100)
    ]
    q_large = build_copt({"units": large_fleet, "capacity_step_mw": 10.0})
    true_cap = math.fsum(u["capacity_mw"] for u in large_fleet)
    true_exp_out = math.fsum(
        u["capacity_mw"] * u["forced_outage_rate"] for u in large_fleet
    )
    assert abs(q_large["total_capacity_mw"] - true_cap) < 1e-10
    assert abs(q_large["probability_sum"] - 1.0) < 1e-12
    assert abs(q_large["expected_outage_mw"] - true_exp_out) < 1e-9
    assert q_large["state_count"] <= int(math.ceil(true_cap / 10.0)) + 2


def test_copt_pruning_and_fallback() -> None:
    units = [{"capacity_mw": 100.0, "forced_outage_rate": 0.01, "count": 6}]
    pruned = build_copt({"units": units, "min_probability": 1e-5})
    assert pruned["state_count"] < 7
    assert abs(pruned["probability_sum"] - 1.0) < 1e-14

    # Aggressive pruning above max probability falls back to mode state
    extreme = build_copt({"units": units, "min_probability": 0.99})
    assert extreme["state_count"] == 1
    assert abs(extreme["probability_sum"] - 1.0) < 1e-14


# ---------------------------------------------------------------------------
# 2. ENTSO-E ERAA Metrics & EU Member State Standards
# ---------------------------------------------------------------------------
def test_eraa_closed_form_metrics_and_eu_standards() -> None:
    # 2 identical units of 100 MW, FOR = 0.1:
    # Outage 0 (Avail 200): p = 0.81
    # Outage 100 (Avail 100): p = 0.18
    # Outage 200 (Avail 0): p = 0.01
    units = [{"capacity_mw": 100.0, "forced_outage_rate": 0.1, "count": 2}]
    # 4 hours of load: [80, 100, 150, 220]
    # L=80:  A<80  -> A=0 (p=0.01), EUP = 0.01*80 = 0.8
    # L=100: A<100 -> A=0 (p=0.01), EUP = 0.01*100 = 1.0
    # L=150: A<150 -> A=0 (0.01), A=100 (0.18) -> LOLP=0.19, EUP = 0.01*150 + 0.18*50 = 10.5
    # L=220: A<220 -> all -> LOLP=1.0, EUP = 0.01*220 + 0.18*120 + 0.81*20 = 2.2 + 21.6 + 16.2 = 40.0
    load = [80.0, 100.0, 150.0, 220.0]
    res = calculate_resource_adequacy(
        {
            "load_mw": load,
            "units": units,
            "step_hours": 1.0,
            "country_code": "DE",
            "voll_eur_per_mwh": 12_000.0,
        }
    )
    assert res["step_lolp"] == pytest.approx([0.01, 0.01, 0.19, 1.0], abs=1e-14)
    assert res["step_expected_unserved_mw"] == pytest.approx(
        [0.8, 1.0, 10.5, 40.0], abs=1e-13
    )
    assert res["lole_hours"] == pytest.approx(1.21, abs=1e-14)
    assert res["eens_mwh"] == pytest.approx(52.3, abs=1e-12)
    assert res["eue_mwh"] == pytest.approx(52.3, abs=1e-12)
    assert res["lolp_peak"] == pytest.approx(1.0, abs=1e-14)
    assert res["expected_unserved_demand_at_peak_mw"] == pytest.approx(40.0, abs=1e-12)
    assert res["reserve_margin_pct"] == pytest.approx(
        ((200.0 - 220.0) / 220.0) * 100.0, abs=1e-12
    )
    assert res["voll_risk_cost_eur"] == pytest.approx(52.3 * 12_000.0, abs=1e-8)
    assert res["country_code"] == "DE"
    assert res["reliability_standard_lole_hours"] == 2.77
    assert res["is_compliant"] is True

    # Verify all EU standards and custom standard
    for cc, expected_std in EU_LOLE_STANDARDS_HOURS.items():
        r_cc = calculate_resource_adequacy(
            {
                "load_mw": load,
                "units": units,
                "country_code": cc,
                "include_timeseries": False,
            }
        )
        assert r_cc["reliability_standard_lole_hours"] == expected_std
        assert "step_lolp" not in r_cc

    r_custom = calculate_resource_adequacy(
        {
            "load_mw": load,
            "units": units,
            "country_code": "CUSTOM",
            "reliability_standard_lole_hours": 1.0,
        }
    )
    assert r_custom["is_compliant"] is False
    assert r_custom["lole_margin_hours"] == pytest.approx(1.0 - 1.21, abs=1e-14)

    # Zero/negative peak net load yields reserve_margin_pct = None
    r_neg = calculate_resource_adequacy(
        {
            "load_mw": [50.0, 60.0],
            "pv_profile_mw": [70.0, 80.0],
            "units": units,
        }
    )
    assert r_neg["peak_net_load_mw"] < 0.0
    assert r_neg["reserve_margin_pct"] is None
    assert r_neg["expected_reserve_margin_pct"] is None
    assert r_neg["lole_hours"] == 0.0
    assert r_neg["eens_mwh"] == 0.0


# ---------------------------------------------------------------------------
# 3. Two-Heap Slope Trick vs Independent Dense scipy.optimize.linprog(HiGHS)
# ---------------------------------------------------------------------------
def test_slope_trick_matches_highs_lp_across_100_randomized_trials() -> None:
    """Cross-check exact O(T log T) two-heap Slope Trick against HiGHS across 100 trials."""
    rng = random.Random(20260325)
    for trial in range(100):
        horizon = rng.choice([1, 2, 5, 12, 24, 36, 48])
        step_hours = rng.choice([0.25, 0.5, 1.0, 2.0])

        # Mix deterministic 1-state, multi-unit two-state, and multi-state derated COPTs
        copt_kind = trial % 3
        if copt_kind == 0:
            cap = rng.uniform(80.0, 300.0)
            copt_dict = build_copt(
                {"units": [{"capacity_mw": cap, "forced_outage_rate": 0.0}]}
            )
        elif copt_kind == 1:
            n_u = rng.randint(2, 4)
            units: list[dict[str, Any]] = [
                {
                    "capacity_mw": round(rng.uniform(30.0, 120.0), 1),
                    "forced_outage_rate": round(rng.uniform(0.02, 0.20), 3),
                }
                for _ in range(n_u)
            ]
            copt_dict = build_copt({"units": units})
        else:
            ms_units: list[dict[str, Any]] = [
                {
                    "capacity_mw": 120.0,
                    "outage_states": [
                        {"outage_mw": 0.0, "probability": 0.75},
                        {"outage_mw": 60.0, "probability": 0.15},
                        {"outage_mw": 120.0, "probability": 0.10},
                    ],
                },
                {"capacity_mw": 80.0, "forced_outage_rate": 0.12},
            ]
            copt_dict = build_copt({"units": ms_units})

        total_cap = float(copt_dict["total_capacity_mw"])
        net_load = [
            rng.uniform(-0.15 * total_cap, 1.35 * total_cap) for _ in range(horizon)
        ]

        p_ch = rng.uniform(5.0, 0.4 * total_cap)
        p_dis = rng.uniform(5.0, 0.4 * total_cap)
        e_max = (
            0.0
            if trial == 17
            else rng.uniform(0.5, 6.0) * max(p_ch, p_dis) * step_hours
        )
        eta_c = rng.uniform(0.75, 1.0)
        eta_d = rng.uniform(0.75, 1.0)

        # Cover gamma == 1.0, normal decay, aggressive decay (renorm), and gamma == 0.0
        if trial % 10 == 0:
            gamma = 1.0
        elif trial % 10 == 1:
            gamma = 0.0
        elif trial % 10 == 2:
            gamma = rng.uniform(0.02, 0.25)
        else:
            gamma = rng.uniform(0.85, 0.999)

        # Pick feasible min_soc / initial_soc / final_min_soc
        max_recharge_per_step = eta_c * p_ch * step_hours
        if gamma < 1.0:
            max_feasible_min_soc = min(
                0.25 * e_max,
                max_recharge_per_step / (1.0 - gamma) * 0.8,
            )
        else:
            max_feasible_min_soc = 0.25 * e_max
        e_min = (
            rng.uniform(0.0, max(0.0, max_feasible_min_soc)) if trial % 4 == 0 else 0.0
        )
        s_init = rng.uniform(e_min, e_max)
        # Ensure final_min_soc is reachable from e_min/s_init even at T=1
        max_reach_1 = min(e_max, gamma * s_init + max_recharge_per_step)
        s_final_min = (
            rng.uniform(e_min, max(e_min, max_reach_1)) if trial % 5 == 0 else e_min
        )

        bess: dict[str, Any] = {
            "charge_power_mw": p_ch,
            "discharge_power_mw": p_dis,
            "energy_mwh": e_max,
            "charge_efficiency": eta_c,
            "discharge_efficiency": eta_d,
            "retention_per_step": gamma,
            "min_soc_mwh": e_min,
            "initial_soc_mwh": s_init,
            "final_min_soc_mwh": s_final_min,
        }

        opt_res = dispatch_bess_adequacy(
            {
                "net_load_mw": net_load,
                "copt": copt_dict,
                "bess": bess,
                "step_hours": step_hours,
                "dispatch_mode": "optimal",
            }
        )
        highs_eens = _solve_bess_adequacy_highs_lp(
            net_load, copt_dict, bess, step_hours
        )

        assert abs(opt_res["eens_after_mwh"] - highs_eens) < 1e-9, (
            f"Trial {trial} (T={horizon}, dt={step_hours}, gamma={gamma}, kind={copt_kind}): "
            f"slope_trick={opt_res['eens_after_mwh']} vs highs={highs_eens}"
        )
        _assert_bess_schedule_feasible(opt_res, net_load, bess, step_hours)

        # Greedy must be feasible and never beat optimal EENS (skip non-trivial final_min_soc)
        if s_final_min == e_min:
            greedy_res = dispatch_bess_adequacy(
                {
                    "net_load_mw": net_load,
                    "copt": copt_dict,
                    "bess": bess,
                    "step_hours": step_hours,
                    "dispatch_mode": "greedy",
                }
            )
            _assert_bess_schedule_feasible(greedy_res, net_load, bess, step_hours)
            assert greedy_res["eens_after_mwh"] >= opt_res["eens_after_mwh"] - 1e-9


def test_slope_trick_renormalization_and_gamma_zero_exactness() -> None:
    """Explicitly trigger renormalization and test gamma==0 against HiGHS."""
    copt_dict = build_copt(
        {
            "units": [
                {"capacity_mw": 100.0, "forced_outage_rate": 0.08},
                {"capacity_mw": 100.0, "forced_outage_rate": 0.05},
            ]
        }
    )
    rng = random.Random(999)
    # 60 steps with gamma = 0.5 => 0.5^60 ~ 8e-19 => forces multiple renormalizations!
    net_load = [rng.uniform(60.0, 230.0) for _ in range(60)]
    bess_decay = {
        "power_mw": 40.0,
        "duration_hours": 4.0,
        "charge_efficiency": 0.92,
        "discharge_efficiency": 0.94,
        "retention_per_step": 0.5,
        "initial_soc_mwh": 80.0,
    }
    res_decay = dispatch_bess_adequacy(
        {
            "net_load_mw": net_load,
            "copt": copt_dict,
            "bess": bess_decay,
            "step_hours": 1.0,
        }
    )
    assert res_decay["renormalization_count"] >= 2
    highs_decay = _solve_bess_adequacy_highs_lp(net_load, copt_dict, bess_decay, 1.0)
    assert abs(res_decay["eens_after_mwh"] - highs_decay) < 1e-9
    _assert_bess_schedule_feasible(res_decay, net_load, bess_decay, 1.0)

    # Exact gamma == 0 with non-zero min_soc_mwh (requires recharging back to min_soc each step)
    bess_zero = {
        "power_mw": 30.0,
        "energy_mwh": 100.0,
        "charge_efficiency": 0.9,
        "discharge_efficiency": 0.9,
        "self_discharge_rate_per_hour": 1.5,  # 1 - 1.5*1 -> clamped to gamma = 0.0
        "min_soc_mwh": 10.0,
        "initial_soc_mwh": 50.0,
    }
    res_zero = dispatch_bess_adequacy(
        {
            "net_load_mw": net_load[:24],
            "copt": copt_dict,
            "bess": bess_zero,
            "step_hours": 1.0,
        }
    )
    assert res_zero["retention_per_step"] == 0.0
    highs_zero = _solve_bess_adequacy_highs_lp(net_load[:24], copt_dict, bess_zero, 1.0)
    assert abs(res_zero["eens_after_mwh"] - highs_zero) < 1e-11
    _assert_bess_schedule_feasible(res_zero, net_load[:24], bess_zero, 1.0)

    # Deterministic scalar available_capacity_mw convenience path
    res_scalar = dispatch_bess_adequacy(
        {
            "net_load_mw": [60.0, 120.0, 60.0, 130.0],
            "available_capacity_mw": 100.0,
            "bess": {
                "power_mw": 30.0,
                "duration_hours": 2.0,
                "initial_soc_mwh": 0.0,
            },
        }
    )
    assert res_scalar["eens_before_mwh"] == pytest.approx(50.0, abs=1e-12)
    assert res_scalar["eens_after_mwh"] == pytest.approx(0.0, abs=1e-12)


def test_slope_trick_subnormal_gamma_and_long_horizon_dead_segment_pruning() -> None:
    """Regression: subnormal gamma must not corrupt heaps with NaN; long decay prunes dead segments."""
    copt_dict = build_copt(
        {
            "units": [
                {"capacity_mw": 100.0, "forced_outage_rate": 0.10},
                {"capacity_mw": 100.0, "forced_outage_rate": 0.05},
            ]
        }
    )
    rng = random.Random(32501)
    net_load = [rng.uniform(40.0, 235.0) for _ in range(24)]

    # Subnormal and near-subnormal retention factors (including 1/gamma overflow boundary)
    for gamma_val in (1e-315, 5.5e-309, 5.6e-309):
        bess = {
            "power_mw": 40.0,
            "energy_mwh": 120.0,
            "charge_efficiency": 0.90,
            "discharge_efficiency": 0.92,
            "retention_per_step": gamma_val,
            "min_soc_mwh": 5.0,
            "initial_soc_mwh": 60.0,
        }
        opt_res = dispatch_bess_adequacy(
            {
                "net_load_mw": net_load,
                "copt": copt_dict,
                "bess": bess,
                "step_hours": 1.0,
                "dispatch_mode": "optimal",
            }
        )
        greedy_res = dispatch_bess_adequacy(
            {
                "net_load_mw": net_load,
                "copt": copt_dict,
                "bess": bess,
                "step_hours": 1.0,
                "dispatch_mode": "greedy",
            }
        )
        highs_eens = _solve_bess_adequacy_highs_lp(net_load, copt_dict, bess, 1.0)
        assert math.isfinite(opt_res["eens_after_mwh"])
        assert abs(opt_res["eens_after_mwh"] - highs_eens) < 1e-9
        assert opt_res["eens_after_mwh"] <= greedy_res["eens_after_mwh"] + 1e-9
        _assert_bess_schedule_feasible(opt_res, net_load, bess, 1.0)

    # Long horizon (T = 1,200, gamma = 0.5 => 0.5^1200 underflows to 0.0, 2^1200 overflows to inf)
    long_load = [rng.uniform(50.0, 230.0) for _ in range(1_200)]
    bess_long = {
        "power_mw": 35.0,
        "energy_mwh": 140.0,
        "charge_efficiency": 0.92,
        "discharge_efficiency": 0.92,
        "retention_per_step": 0.5,
        "initial_soc_mwh": 70.0,
    }
    opt_long = dispatch_bess_adequacy(
        {
            "net_load_mw": long_load,
            "copt": copt_dict,
            "bess": bess_long,
            "step_hours": 1.0,
            "dispatch_mode": "optimal",
        }
    )
    greedy_long = dispatch_bess_adequacy(
        {
            "net_load_mw": long_load,
            "copt": copt_dict,
            "bess": bess_long,
            "step_hours": 1.0,
            "dispatch_mode": "greedy",
        }
    )
    assert opt_long["renormalization_count"] >= 50
    assert opt_long["eens_after_mwh"] <= greedy_long["eens_after_mwh"] + 1e-9
    assert opt_long["eens_after_mwh"] <= opt_long["eens_before_mwh"] + 1e-9
    _assert_bess_schedule_feasible(opt_long, long_load, bess_long, 1.0)

    # Direct envelope invariant check: zero-width / inf-slope dead segments are pruned
    env = ra_mod._TwoHeapSlopeTrick(50.0)
    for _ in range(1_200):
        env.scale_retention(0.5)
        env.convolve_segments(-10.0, 10.0, [(0.0, 10.0), (1.0, 10.0)])
        env.clamp_domain(0.0, 100.0)
    assert len(env._seg_width) < 1_100
    assert all(w > 0.0 and math.isfinite(w) for w in env._seg_width.values())
    assert all(math.isfinite(m) for m in env._seg_slope.values())
    assert all(math.isfinite(s) for s, _ in env._min_heap)
    assert all(math.isfinite(s) for s, _ in env._max_heap)


# ---------------------------------------------------------------------------
# 4. Exact Bisected ELCC, Duration Scaling, Diminishing Marginal & Synergy
# ---------------------------------------------------------------------------
def test_elcc_perfect_firm_unit_is_exactly_100_percent() -> None:
    units = [
        {"capacity_mw": 200.0, "forced_outage_rate": 0.06, "count": 4},
        {"capacity_mw": 100.0, "forced_outage_rate": 0.08, "count": 2},
    ]
    load, _, _ = _make_realistic_day_profile(num_days=7, step_hours=1.0)
    firm_add = [{"capacity_mw": 125.0, "forced_outage_rate": 0.0}]

    for metric in ("lole", "eens"):
        res = calculate_elcc(
            {
                "load_mw": load,
                "units": units,
                "additional_units": firm_add,
                "metric": metric,
                "tolerance_mw": 1e-7,
            }
        )
        assert res["converged"] is True
        assert res["elcc_mw"] == pytest.approx(125.0, abs=1e-5)
        assert res["elcc_pct"] == pytest.approx(100.0, abs=1e-4)

    # Single-timestep flat LOLE plateau must STILL yield exact 100% via EENS tie-break!
    res_single = calculate_elcc(
        {
            "load_mw": [95.0],
            "units": [{"capacity_mw": 100.0, "forced_outage_rate": 0.1}],
            "additional_units": [{"capacity_mw": 50.0, "forced_outage_rate": 0.0}],
            "metric": "lole",
            "tolerance_mw": 1e-8,
        }
    )
    assert res_single["elcc_mw"] == pytest.approx(50.0, abs=1e-6)
    assert res_single["elcc_pct"] == pytest.approx(100.0, abs=1e-4)

    # Regression: ultra-low positive base_eens < 1e-12 (12 x 100 MW, FOR=0.05, load=[110.0])
    # must NOT short-circuit to 0% ELCC in either "eens" or "lole" mode!
    ultra_low_units = [{"capacity_mw": 100.0, "forced_outage_rate": 0.05, "count": 12}]
    for metric in ("eens", "lole"):
        res_tiny = calculate_elcc(
            {
                "load_mw": [110.0],
                "units": ultra_low_units,
                "additional_units": [{"capacity_mw": 100.0, "forced_outage_rate": 0.0}],
                "metric": metric,
                "tolerance_mw": 1e-7,
            }
        )
        assert 0.0 < res_tiny["base_eens_mwh"] < 1e-12
        assert res_tiny["converged"] is True
        assert res_tiny["elcc_mw"] == pytest.approx(100.0, abs=1e-5)
        assert res_tiny["elcc_pct"] == pytest.approx(100.0, abs=1e-4)


def test_elcc_standalone_pv_wind_and_bess_by_duration() -> None:
    units = [
        {"capacity_mw": 200.0, "forced_outage_rate": 0.05, "count": 4},
        {"capacity_mw": 100.0, "forced_outage_rate": 0.07, "count": 2},
    ]
    load, pv_pu, wind_pu = _make_realistic_day_profile(num_days=14, step_hours=1.0)
    copt = build_copt({"units": units})

    pv_res = calculate_elcc(
        {
            "load_mw": load,
            "copt": copt,
            "pv_profile_mw": [150.0 * u for u in pv_pu],
            "pv_nameplate_mw": 150.0,
            "metric": "lole",
        }
    )
    assert 0.0 <= pv_res["elcc_pct"] <= 100.0
    assert pv_res["elcc_mw"] > 0.0

    wind_res = calculate_elcc(
        {
            "load_mw": load,
            "copt": copt,
            "wind_profile_mw": [150.0 * u for u in wind_pu],
            "wind_nameplate_mw": 150.0,
            "metric": "eens",
        }
    )
    assert 0.0 <= wind_res["elcc_pct"] <= 100.0
    assert wind_res["elcc_mw"] > 0.0

    # BESS ELCC across 1h, 2h, 4h, 8h durations must be non-decreasing and in [0, 100%]
    dur_elccs: list[float] = []
    for dur in (1.0, 2.0, 4.0, 8.0):
        b_res = calculate_elcc(
            {
                "load_mw": load,
                "copt": copt,
                "bess": {
                    "power_mw": 100.0,
                    "duration_hours": dur,
                    "charge_efficiency": 0.92,
                    "discharge_efficiency": 0.92,
                    "self_discharge_rate_per_hour": 0.0005,
                },
                "metric": "eens",
            }
        )
        assert 0.0 <= b_res["elcc_pct"] <= 100.0
        dur_elccs.append(float(b_res["elcc_mw"]))

    for i in range(1, len(dur_elccs)):
        assert dur_elccs[i] >= dur_elccs[i - 1] - 1e-5
    assert dur_elccs[-1] > dur_elccs[0]

    # At-criterion target_lole_hours calibration works for both higher & lower targets
    cal_low = calculate_elcc(
        {
            "load_mw": load,
            "copt": copt,
            "wind_profile_mw": [100.0 * u for u in wind_pu],
            "wind_nameplate_mw": 100.0,
            "target_lole_hours": 1.0,
            "metric": "lole",
        }
    )
    assert cal_low["base_lole_hours"] == pytest.approx(1.0, abs=0.25)
    assert 0.0 <= cal_low["elcc_pct"] <= 100.0

    cal_high = calculate_elcc(
        {
            "load_mw": load,
            "copt": copt,
            "wind_profile_mw": [100.0 * u for u in wind_pu],
            "wind_nameplate_mw": 100.0,
            "target_lole_hours": 80.0,
            "metric": "lole",
        }
    )
    assert cal_high["base_lole_hours"] == pytest.approx(80.0, abs=1.0)
    assert cal_high["base_calibration_shift_mw"] > 0.0
    assert 0.0 <= cal_high["elcc_pct"] <= 100.0

    # Quantized COPT + additional_units ELCC path (FOR = 0 firm unit => 100%)
    q_copt = build_copt({"units": units, "capacity_step_mw": 25.0})
    q_firm = calculate_elcc(
        {
            "load_mw": load,
            "copt": q_copt,
            "additional_units": [{"capacity_mw": 75.0, "forced_outage_rate": 0.0}],
            "metric": "eens",
            "tolerance_mw": 1e-6,
        }
    )
    assert q_firm["elcc_mw"] == pytest.approx(75.0, abs=1e-4)
    assert q_firm["elcc_pct"] == pytest.approx(100.0, abs=1e-3)

    # Greedy peak_shaving_threshold_mw + initial_soc_fraction + consistent energy/duration
    g_custom = dispatch_bess_adequacy(
        {
            "net_load_mw": [50.0, 120.0, 130.0, 60.0],
            "available_capacity_mw": 100.0,
            "bess": {
                "power_mw": 40.0,
                "energy_mwh": 80.0,
                "duration_hours": 2.0,
                "initial_soc_fraction": 0.75,
                "peak_shaving_threshold_mw": 100.0,
            },
            "dispatch_mode": "greedy",
        }
    )
    assert g_custom["eens_after_mwh"] == pytest.approx(0.0, abs=1e-12)


def test_diminishing_marginal_elcc_curve_pv_and_bess() -> None:
    units = [
        {"capacity_mw": 200.0, "forced_outage_rate": 0.06, "count": 4},
        {"capacity_mw": 100.0, "forced_outage_rate": 0.08, "count": 2},
    ]
    # Midday-heavy summer profile so first PV shaves peak strongly, later PV saturates
    load: list[float] = []
    pv_pu: list[float] = []
    for _ in range(7):
        for h in range(24):
            load.append(
                620.0
                + 280.0 * math.exp(-0.5 * ((h - 14.0) / 3.0) ** 2)
                + 120.0 * math.exp(-0.5 * ((h - 19.0) / 2.0) ** 2)
            )
            pv_pu.append(
                math.sin(math.pi * (h - 6.0) / 14.0) ** 1.3 if 6 <= h <= 20 else 0.0
            )

    pv_curve = calculate_elcc_penetration_curve(
        {
            "load_mw": load,
            "units": units,
            "penetration_mw_levels": [50.0, 150.0, 300.0, 500.0],
            "unit_profile_pu": pv_pu,
            "metric": "eens",
        }
    )
    assert pv_curve["is_diminishing_marginal"] is True
    pts = pv_curve["points"]
    assert pts[0]["marginal_elcc_pct"] > pts[-1]["marginal_elcc_pct"]

    bess_curve = calculate_elcc_penetration_curve(
        {
            "load_mw": load,
            "units": units,
            "penetration_mw_levels": [40.0, 120.0, 240.0],
            "bess_template": {
                "duration_hours": 2.0,
                "charge_efficiency": 0.92,
                "discharge_efficiency": 0.92,
            },
            "metric": "eens",
        }
    )
    assert bess_curve["is_diminishing_marginal"] is True
    assert (
        bess_curve["points"][0]["marginal_elcc_pct"]
        > bess_curve["points"][-1]["marginal_elcc_pct"]
    )


def test_portfolio_pv_bess_positive_synergy_bonus() -> None:
    """PV shaves broad midday plateau so 2h BESS concentrates on narrow evening peak -> positive synergy!"""
    units = [{"capacity_mw": 100.0, "forced_outage_rate": 0.05, "count": 10}]
    # Broad 7-hour plateau (11:00-17:00) at 960 MW + evening hours 18:00-19:00 at 950 MW
    # Standalone 2h BESS is energy-exhausted across the 9-hour plateau -> low standalone ELCC.
    # Standalone PV shaves midday (11:00-16:00) but leaves 18:00-19:00 untouched -> low standalone ELCC.
    # Together: PV eliminates midday plateau, leaving a narrow 2-hour evening peak that the 2h BESS shaves!
    load: list[float] = []
    pv_mw: list[float] = []
    wind_mw: list[float] = []
    for _ in range(5):
        for h in range(24):
            if 11 <= h <= 17:
                load.append(960.0)
            elif 18 <= h <= 19:
                load.append(950.0)
            else:
                load.append(550.0)
            pv_mw.append(200.0 if 11 <= h <= 17 else 0.0)
            wind_mw.append(40.0 if h in (18, 19) else 15.0)

    syn_pv_bess = calculate_portfolio_elcc_synergy(
        {
            "load_mw": load,
            "units": units,
            "pv_profile_mw": pv_mw,
            "pv_nameplate_mw": 200.0,
            "bess": {
                "power_mw": 150.0,
                "duration_hours": 2.0,
                "charge_efficiency": 0.95,
                "discharge_efficiency": 0.95,
            },
            "metric": "eens",
        }
    )
    assert syn_pv_bess["synergy_bonus_mw"] > 20.0
    assert (
        syn_pv_bess["portfolio_elcc_mw"] > syn_pv_bess["sum_standalone_elcc_mw"] + 20.0
    )
    assert syn_pv_bess["synergy_bonus_pct_of_standalone"] > 0.0

    # Three-way PV + Wind + BESS portfolio
    syn_all = calculate_portfolio_elcc_synergy(
        {
            "load_mw": load,
            "units": units,
            "pv_profile_mw": pv_mw,
            "pv_nameplate_mw": 200.0,
            "wind_profile_mw": wind_mw,
            "wind_nameplate_mw": 50.0,
            "bess": {
                "power_mw": 150.0,
                "duration_hours": 2.0,
                "charge_efficiency": 0.95,
                "discharge_efficiency": 0.95,
            },
            "metric": "eens",
        }
    )
    assert set(syn_all["standalone_elcc_mw"].keys()) == {"pv", "wind", "bess"}
    assert (
        abs(
            syn_all["synergy_bonus_mw"]
            - (syn_all["portfolio_elcc_mw"] - syn_all["sum_standalone_elcc_mw"])
        )
        < 1e-12
    )


# ---------------------------------------------------------------------------
# 5. Monotonicity Invariants, Annual 8,760h & 35,040-Step Stress & Fuzzing
# ---------------------------------------------------------------------------
def test_monotonicity_invariants() -> None:
    base_units = [{"capacity_mw": 100.0, "forced_outage_rate": 0.06, "count": 8}]
    load, _, _ = _make_realistic_day_profile(num_days=5, step_hours=1.0)

    # 1. Adding firm capacity -> LOLE & EENS strictly non-increasing
    prev_lole = math.inf
    prev_eens = math.inf
    for extra_cap in (0.0, 50.0, 100.0, 200.0):
        units = list(base_units)
        if extra_cap > 0.0:
            units.append({"capacity_mw": extra_cap, "forced_outage_rate": 0.0})
        res = calculate_resource_adequacy({"load_mw": load, "units": units})
        assert res["lole_hours"] <= prev_lole + 1e-12
        assert res["eens_mwh"] <= prev_eens + 1e-12
        prev_lole = float(res["lole_hours"])
        prev_eens = float(res["eens_mwh"])

    # 2. Increasing BESS energy -> optimal EENS non-increasing
    prev_eens = math.inf
    for e_mwh in (0.0, 100.0, 200.0, 400.0, 800.0):
        res_e = dispatch_bess_adequacy(
            {
                "net_load_mw": load,
                "units": base_units,
                "bess": {
                    "power_mw": 100.0,
                    "energy_mwh": e_mwh,
                    "initial_soc_mwh": min(50.0, e_mwh),
                    "charge_efficiency": 0.9,
                    "discharge_efficiency": 0.9,
                },
            }
        )
        assert res_e["eens_after_mwh"] <= prev_eens + 1e-9
        prev_eens = float(res_e["eens_after_mwh"])

    # 3. Increasing BESS power -> optimal EENS non-increasing
    prev_eens = math.inf
    for p_mw in (0.0, 25.0, 75.0, 150.0, 300.0):
        res_p = dispatch_bess_adequacy(
            {
                "net_load_mw": load,
                "units": base_units,
                "bess": {
                    "power_mw": p_mw,
                    "energy_mwh": 300.0,
                    "initial_soc_mwh": 150.0,
                    "charge_efficiency": 0.9,
                    "discharge_efficiency": 0.9,
                },
            }
        )
        assert res_p["eens_after_mwh"] <= prev_eens + 1e-9
        prev_eens = float(res_p["eens_after_mwh"])


def test_annual_8760h_and_35040_15min_mtu_zero_drift_stress() -> None:
    units = [
        {"capacity_mw": 200.0, "forced_outage_rate": 0.05, "count": 4},
        {"capacity_mw": 100.0, "forced_outage_rate": 0.07, "count": 2},
    ]
    copt = build_copt({"units": units, "capacity_step_mw": 50.0})

    # 8,760h hourly annual run with PV + Wind + BESS
    load_8760, pv_8760, wind_8760 = _make_realistic_day_profile(
        num_days=365, step_hours=1.0
    )
    assert len(load_8760) == 8_760
    res_8760 = calculate_resource_adequacy(
        {
            "load_mw": load_8760,
            "copt": copt,
            "step_hours": 1.0,
            "pv_profile_mw": [120.0 * u for u in pv_8760],
            "wind_profile_mw": [100.0 * u for u in wind_8760],
            "bess": {
                "power_mw": 100.0,
                "duration_hours": 4.0,
                "charge_efficiency": 0.92,
                "discharge_efficiency": 0.92,
                "self_discharge_rate_per_hour": 0.002,
            },
            "country_code": "NL",
        }
    )
    assert res_8760["horizon_steps"] == 8_760
    assert res_8760["horizon_hours"] == pytest.approx(8_760.0, abs=1e-12)
    assert abs(res_8760["lole_hours"] - res_8760["annualized_lole_hours"]) < 1e-12
    assert abs(res_8760["eens_mwh"] - res_8760["annualized_eens_mwh"]) < 1e-12
    assert abs(math.fsum(res_8760["step_eens_mwh"]) - res_8760["eens_mwh"]) < 1e-12
    assert res_8760["bess_dispatch"]["renormalization_count"] >= 1
    assert all(0.0 <= s <= 400.0 + 1e-9 for s in res_8760["bess_dispatch"]["soc_mwh"])

    # 35,040-step 15-min MTU annual run (0.25h steps) with zero-drift checks
    load_35040, pv_35040, wind_35040 = _make_realistic_day_profile(
        num_days=365, step_hours=0.25
    )
    assert len(load_35040) == 35_040
    res_35040 = calculate_resource_adequacy(
        {
            "load_mw": load_35040,
            "copt": copt,
            "step_hours": 0.25,
            "pv_profile_mw": [120.0 * u for u in pv_35040],
            "wind_profile_mw": [100.0 * u for u in wind_35040],
            "bess": {
                "power_mw": 100.0,
                "duration_hours": 4.0,
                "charge_efficiency": 0.92,
                "discharge_efficiency": 0.92,
                "self_discharge_rate_per_hour": 0.002,
            },
            "country_code": "BE",
        }
    )
    assert res_35040["horizon_steps"] == 35_040
    assert res_35040["horizon_hours"] == pytest.approx(8_760.0, abs=1e-12)
    assert abs(res_35040["lole_hours"] - res_35040["annualized_lole_hours"]) < 1e-12
    assert abs(math.fsum(res_35040["step_eens_mwh"]) - res_35040["eens_mwh"]) < 1e-12
    assert all(0.0 <= p <= 1.0 for p in res_35040["step_lolp"])
    assert all(0.0 <= s <= 400.0 + 1e-9 for s in res_35040["bess_dispatch"]["soc_mwh"])


def test_randomized_fuzz_220_trials() -> None:
    """220 randomized fuzz trials checking core reliability, dispatch, and ELCC invariants."""
    rng = random.Random(325_2026)
    for trial in range(220):
        n_units = rng.randint(1, 5)
        units = [
            {
                "capacity_mw": round(rng.uniform(25.0, 200.0), 1),
                "forced_outage_rate": round(rng.uniform(0.01, 0.20), 3),
            }
            for _ in range(n_units)
        ]
        step_mw = rng.choice([None, 10.0, 25.0])
        copt = build_copt({"units": units, "capacity_step_mw": step_mw})
        assert abs(copt["probability_sum"] - 1.0) < 1e-11

        total_cap = float(copt["total_capacity_mw"])
        horizon = rng.randint(6, 24)
        step_hours = rng.choice([0.25, 0.5, 1.0])
        load = [rng.uniform(0.4 * total_cap, 1.2 * total_cap) for _ in range(horizon)]
        pv = [rng.uniform(0.0, 0.25 * total_cap) for _ in range(horizon)]
        bess: dict[str, Any] = {
            "power_mw": round(rng.uniform(5.0, 0.3 * total_cap), 1),
            "duration_hours": rng.choice([1.0, 2.0, 4.0]),
            "charge_efficiency": round(rng.uniform(0.8, 1.0), 3),
            "discharge_efficiency": round(rng.uniform(0.8, 1.0), 3),
            "retention_per_step": rng.choice([0.0, 0.95, 0.999, 1.0]),
        }

        opt_ra = calculate_resource_adequacy(
            {
                "load_mw": load,
                "copt": copt,
                "step_hours": step_hours,
                "pv_profile_mw": pv,
                "bess": bess,
                "dispatch_mode": "optimal",
            }
        )
        greedy_ra = calculate_resource_adequacy(
            {
                "load_mw": load,
                "copt": copt,
                "step_hours": step_hours,
                "pv_profile_mw": pv,
                "bess": bess,
                "dispatch_mode": "greedy",
            }
        )
        assert opt_ra["lole_hours"] >= 0.0
        assert opt_ra["eens_mwh"] >= 0.0
        assert greedy_ra["eens_mwh"] >= opt_ra["eens_mwh"] - 1e-8
        assert math.isfinite(opt_ra["voll_risk_cost_eur"])

        # Check standalone ELCC bounds [0, 100%] on every 4th fuzz trial
        if trial % 4 == 0:
            base_ra = calculate_resource_adequacy(
                {"load_mw": load, "copt": copt, "step_hours": step_hours}
            )
            if base_ra["eens_mwh"] > 1e-6:
                pv_np = max(max(pv), 1.0)
                elcc_res = calculate_elcc(
                    {
                        "load_mw": load,
                        "copt": copt,
                        "step_hours": step_hours,
                        "pv_profile_mw": pv,
                        "pv_nameplate_mw": pv_np,
                        "metric": "eens",
                        "tolerance_mw": 1e-4,
                    }
                )
                assert -1e-4 <= elcc_res["elcc_pct"] <= 100.0 + 1e-4


# ---------------------------------------------------------------------------
# 6. Exhaustive Input Validation, Caller Immutability, & AST Purity
# ---------------------------------------------------------------------------
def test_validation_rejects_nan_inf_bool_and_invalid_ranges() -> None:
    valid_units = [{"capacity_mw": 100.0, "forced_outage_rate": 0.05}]
    valid_load = [80.0, 110.0, 90.0]

    # Non-mapping params
    with pytest.raises(TypeError):
        build_copt("bad")  # type: ignore[arg-type]

    # Missing/empty/invalid units
    with pytest.raises(ValueError):
        build_copt({})
    with pytest.raises(ValueError):
        build_copt({"units": []})
    with pytest.raises(TypeError):
        build_copt({"units": "not_a_list"})

    # Bool, NaN, Inf rejection in float & int fields
    for bad_val in (True, False, float("nan"), float("inf"), float("-inf")):
        with pytest.raises((TypeError, ValueError)):
            build_copt({"units": [{"capacity_mw": bad_val, "forced_outage_rate": 0.1}]})
        with pytest.raises((TypeError, ValueError)):
            build_copt(
                {"units": [{"capacity_mw": 100.0, "forced_outage_rate": bad_val}]}
            )
        with pytest.raises((TypeError, ValueError)):
            calculate_resource_adequacy({"load_mw": [bad_val], "units": valid_units})

    with pytest.raises(TypeError):
        build_copt(
            {
                "units": [
                    {"capacity_mw": 100.0, "forced_outage_rate": 0.1, "count": True}
                ]
            }
        )
    with pytest.raises(ValueError):
        build_copt(
            {"units": [{"capacity_mw": 100.0, "forced_outage_rate": 0.1, "count": 0}]}
        )

    # Conflicting / missing unit outage specification & bad probability sums
    with pytest.raises(ValueError):
        build_copt({"units": [{"capacity_mw": 100.0}]})
    with pytest.raises(ValueError):
        build_copt(
            {
                "units": [
                    {
                        "capacity_mw": 100.0,
                        "forced_outage_rate": 0.1,
                        "outage_states": [{"outage_mw": 0.0, "probability": 1.0}],
                    }
                ]
            }
        )
    with pytest.raises(ValueError):
        build_copt({"units": [{"capacity_mw": 100.0, "outage_states": []}]})
    with pytest.raises(ValueError):
        build_copt(
            {
                "units": [
                    {
                        "capacity_mw": 100.0,
                        "outage_states": [
                            {"outage_mw": 0.0, "probability": 0.5},
                            {"outage_mw": 100.0, "probability": 0.3},
                        ],
                    }
                ]
            }
        )
    with pytest.raises(ValueError):
        build_copt({"units": valid_units, "capacity_step_mw": 0.0})
    with pytest.raises(ValueError):
        build_copt({"units": valid_units, "min_probability": 1.0})

    # COPT resolution errors
    with pytest.raises(ValueError):
        calculate_resource_adequacy({"load_mw": valid_load})
    with pytest.raises(ValueError):
        calculate_resource_adequacy(
            {
                "load_mw": valid_load,
                "units": valid_units,
                "copt": build_copt({"units": valid_units}),
            }
        )
    with pytest.raises(ValueError):
        calculate_resource_adequacy(
            {
                "load_mw": valid_load,
                "copt": {"total_capacity_mw": 100.0, "states": []},
            }
        )
    with pytest.raises(ValueError):
        calculate_resource_adequacy(
            {
                "load_mw": valid_load,
                "copt": {
                    "total_capacity_mw": 100.0,
                    "states": [{"outage_mw": 0.0, "probability": 0.5}],
                },
            }
        )

    # Profile length mismatch, country code, include_timeseries bool check
    with pytest.raises(ValueError):
        calculate_resource_adequacy(
            {"load_mw": valid_load, "units": valid_units, "pv_profile_mw": [10.0]}
        )
    with pytest.raises(ValueError):
        calculate_resource_adequacy(
            {"load_mw": valid_load, "units": valid_units, "country_code": "XX"}
        )
    with pytest.raises(ValueError):
        calculate_resource_adequacy(
            {"load_mw": valid_load, "units": valid_units, "country_code": "CUSTOM"}
        )
    with pytest.raises(TypeError):
        calculate_resource_adequacy(
            {
                "load_mw": valid_load,
                "units": valid_units,
                "include_timeseries": 1,
            }
        )

    # BESS validation & infeasibility errors
    with pytest.raises(ValueError):
        dispatch_bess_adequacy(
            {
                "net_load_mw": valid_load,
                "units": valid_units,
                "bess": {"energy_mwh": 10.0},
            }
        )
    with pytest.raises(ValueError):
        dispatch_bess_adequacy(
            {
                "net_load_mw": valid_load,
                "units": valid_units,
                "bess": {"power_mw": 10.0},
            }
        )
    with pytest.raises(ValueError):
        dispatch_bess_adequacy(
            {
                "net_load_mw": valid_load,
                "units": valid_units,
                "bess": {"power_mw": 10.0, "energy_mwh": 50.0, "duration_hours": 2.0},
            }
        )
    with pytest.raises(ValueError):
        dispatch_bess_adequacy(
            {
                "net_load_mw": valid_load,
                "units": valid_units,
                "bess": {
                    "power_mw": 10.0,
                    "energy_mwh": 20.0,
                    "retention_per_step": 0.9,
                    "self_discharge_rate_per_hour": 0.01,
                },
            }
        )
    with pytest.raises(ValueError):
        dispatch_bess_adequacy(
            {
                "net_load_mw": valid_load,
                "units": valid_units,
                "bess": {
                    "power_mw": 10.0,
                    "energy_mwh": 20.0,
                    "initial_soc_mwh": 10.0,
                    "initial_soc_fraction": 0.5,
                },
            }
        )
    with pytest.raises(ValueError):
        dispatch_bess_adequacy(
            {
                "net_load_mw": valid_load,
                "units": valid_units,
                "bess": {"power_mw": 10.0, "energy_mwh": 20.0},
                "dispatch_mode": "magic",
            }
        )
    # Infeasible BESS (min_soc cannot be sustained under self-discharge)
    with pytest.raises(ValueError):
        dispatch_bess_adequacy(
            {
                "net_load_mw": valid_load,
                "units": valid_units,
                "bess": {
                    "power_mw": 1.0,
                    "energy_mwh": 100.0,
                    "min_soc_mwh": 50.0,
                    "initial_soc_mwh": 50.0,
                    "retention_per_step": 0.5,
                },
                "dispatch_mode": "optimal",
            }
        )
    with pytest.raises(ValueError):
        dispatch_bess_adequacy(
            {
                "net_load_mw": valid_load,
                "units": valid_units,
                "bess": {
                    "power_mw": 1.0,
                    "energy_mwh": 100.0,
                    "min_soc_mwh": 50.0,
                    "initial_soc_mwh": 50.0,
                    "retention_per_step": 0.5,
                },
                "dispatch_mode": "greedy",
            }
        )

    # ELCC validation errors
    with pytest.raises(ValueError):
        calculate_elcc({"load_mw": valid_load, "units": valid_units})
    with pytest.raises(ValueError):
        calculate_elcc(
            {
                "load_mw": valid_load,
                "units": valid_units,
                "pv_profile_mw": [10.0, 10.0, 10.0],
                "metric": "invalid",
            }
        )
    with pytest.raises(ValueError):
        # Base system has zero reliability risk (FOR=0, load < capacity)
        calculate_elcc(
            {
                "load_mw": [50.0, 60.0],
                "units": [{"capacity_mw": 100.0, "forced_outage_rate": 0.0}],
                "pv_profile_mw": [10.0, 10.0],
            }
        )
    with pytest.raises(ValueError):
        calculate_elcc(
            {
                "load_mw": [50.0, 60.0],
                "units": valid_units,
                "pv_profile_mw": [0.0, 0.0],
            }
        )
    with pytest.raises(ValueError):
        calculate_elcc(
            {
                "load_mw": valid_load,
                "units": valid_units,
                "pv_profile_mw": [10.0, 10.0, 10.0],
                "target_lole_hours": 10.0,  # exceeds horizon_hours=3.0
            }
        )

    # Penetration curve & synergy validation errors
    with pytest.raises(ValueError):
        calculate_elcc_penetration_curve(
            {
                "load_mw": valid_load,
                "units": valid_units,
                "penetration_mw_levels": [100.0, 50.0],
                "unit_profile_pu": [0.5, 0.5, 0.5],
            }
        )
    with pytest.raises(ValueError):
        calculate_elcc_penetration_curve(
            {
                "load_mw": valid_load,
                "units": valid_units,
                "penetration_mw_levels": [50.0, 100.0],
            }
        )
    with pytest.raises(ValueError):
        calculate_portfolio_elcc_synergy(
            {
                "load_mw": valid_load,
                "units": valid_units,
                "pv_profile_mw": [10.0, 10.0, 10.0],
            }
        )


def test_caller_immutability_across_all_public_functions() -> None:
    units = [
        {"capacity_mw": 120.0, "forced_outage_rate": 0.05, "count": 2},
        {"capacity_mw": 80.0, "forced_outage_rate": 0.08},
    ]
    load = [200.0, 290.0, 310.0, 220.0, 280.0, 190.0]
    pv = [20.0, 50.0, 40.0, 10.0, 0.0, 0.0]
    wind = [15.0, 10.0, 25.0, 30.0, 20.0, 15.0]
    bess = {
        "power_mw": 40.0,
        "duration_hours": 2.0,
        "charge_efficiency": 0.92,
        "discharge_efficiency": 0.92,
        "self_discharge_rate_per_hour": 0.001,
    }

    p_copt = {"units": units}
    snap_copt = copy.deepcopy(p_copt)
    copt_out = build_copt(p_copt)
    assert p_copt == snap_copt

    p_disp = {"net_load_mw": load, "copt": copt_out, "bess": bess}
    snap_disp = copy.deepcopy(p_disp)
    dispatch_bess_adequacy(p_disp)
    assert p_disp == snap_disp

    p_ra = {
        "load_mw": load,
        "units": units,
        "pv_profile_mw": pv,
        "wind_profile_mw": wind,
        "bess": bess,
    }
    snap_ra = copy.deepcopy(p_ra)
    calculate_resource_adequacy(p_ra)
    assert p_ra == snap_ra

    p_elcc = {"load_mw": load, "units": units, "pv_profile_mw": pv, "bess": bess}
    snap_elcc = copy.deepcopy(p_elcc)
    calculate_elcc(p_elcc)
    assert p_elcc == snap_elcc

    p_curve = {
        "load_mw": load,
        "units": units,
        "penetration_mw_levels": [20.0, 50.0],
        "unit_profile_pu": [0.2, 0.8, 0.6, 0.1, 0.0, 0.0],
    }
    snap_curve = copy.deepcopy(p_curve)
    calculate_elcc_penetration_curve(p_curve)
    assert p_curve == snap_curve

    p_syn = {
        "load_mw": load,
        "units": units,
        "pv_profile_mw": pv,
        "wind_profile_mw": wind,
        "bess": bess,
    }
    snap_syn = copy.deepcopy(p_syn)
    calculate_portfolio_elcc_synergy(p_syn)
    assert p_syn == snap_syn


def test_module_ast_purity_stdlib_only_and_no_bare_sum() -> None:
    """Enforce pure stdlib allowlist, zero bare sum(), and zero IO/DB/time/numpy/scipy."""
    source_path = Path(ra_mod.__file__)
    tree = ast.parse(source_path.read_text(encoding="utf-8"))

    allowed_imports = {
        "__future__",
        "collections.abc",
        "dataclasses",
        "heapq",
        "math",
        "typing",
    }
    found_imports: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found_imports.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            assert node.module is not None
            found_imports.add(node.module)
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                assert node.func.id != "sum", "Bare sum() is forbidden; use math.fsum()"
                assert node.func.id not in {"open", "print", "eval", "exec"}

    assert found_imports <= allowed_imports, (
        f"Unexpected imports in calculation module: {found_imports - allowed_imports}"
    )


def test_round18_elcc_zero_contribution_and_saturated_lole_regressions() -> None:
    """Regressions for Round 18: zero-contribution daytime PV and saturated LOLE."""
    # 1) Zero-contribution daytime PV (firm baseload covers daytime, all risk at night)
    res_zero = calculate_elcc(
        {
            "load_mw": [20.0, 100.0, 20.0, 100.0],
            "units": [
                {"name": "Firm", "capacity_mw": 30.0, "forced_outage_rate": 0.0},
                {"name": "Peaker", "capacity_mw": 60.0, "forced_outage_rate": 0.1},
            ],
            "pv_profile_mw": [50.0, 0.0, 50.0, 0.0],
            "pv_nameplate_mw": 50.0,
            "metric": "lole",
        }
    )
    assert res_zero["elcc_mw"] == pytest.approx(0.0, abs=1e-9)
    assert res_zero["converged"] is True

    # 2) Saturated LOLE (every hour has LOLP == 1.0) with empty BESS -> bounded, 0.0
    res_sat = calculate_elcc(
        {
            "load_mw": [120.0, 130.0, 125.0, 140.0],
            "units": [{"name": "G1", "capacity_mw": 80.0, "forced_outage_rate": 0.05}],
            "bess": {
                "power_mw": 20.0,
                "energy_mwh": 40.0,
                "initial_soc_mwh": 0.0,
                "min_soc_mwh": 0.0,
            },
            "metric": "lole",
        }
    )
    assert res_sat["elcc_mw"] == pytest.approx(0.0, abs=1e-9)
    assert res_sat["converged"] is True
    assert res_sat["iterations"] < 100

    # 3) Saturated LOLE with genuinely helpful BESS -> falls back to EENS, bounded > 0
    res_sat_pos = calculate_elcc(
        {
            "load_mw": [120.0, 130.0, 125.0, 140.0],
            "units": [{"name": "G1", "capacity_mw": 80.0, "forced_outage_rate": 0.05}],
            "bess": {
                "power_mw": 20.0,
                "energy_mwh": 40.0,
                "initial_soc_mwh": 40.0,
                "min_soc_mwh": 0.0,
            },
            "metric": "lole",
        }
    )
    assert 0.0 < res_sat_pos["elcc_mw"] <= 20.0
    assert res_sat_pos["converged"] is True
    assert res_sat_pos["iterations"] < 120
