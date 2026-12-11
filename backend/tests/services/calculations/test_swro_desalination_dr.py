"""Unit, LP cross-check, fuzz, stress, validation, and purity tests for SWRO DR engine."""

from __future__ import annotations

import ast
import copy
import math
import random
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from scipy.optimize import linprog  # type: ignore[import-untyped]

from app.services.calculations import swro_desalination_dr as swro
from app.services.calculations.swro_desalination_dr import (
    BAR_M3_TO_KWH,
    DEFAULT_VANT_HOFF_FACTOR,
    STANDARD_NACL_MOLAR_MASS_G_PER_MOL,
    UNIVERSAL_GAS_CONSTANT_J_PER_MOL_K,
    compute_swro_membrane_physics,
    evaluate_swro_dr_economics,
    optimize_swro_dispatch,
)

# ---------------------------------------------------------------------------
# Independent dense LP reference solver (scipy.optimize.linprog HiGHS)
# ---------------------------------------------------------------------------


def _solve_reference_lp(params: dict[str, Any]) -> dict[str, Any]:
    """Independent dense LP formulation of the SWRO + tank DR problem via HiGHS.

    Variables per step t in 0..T-1:
      - q[t, b] in [0, dq_b]      (permeate production in band b, m^3)
      - g[t]    in [0, G_max_t]   (grid electricity import, kWh)
      - e_pv[t] in [0, E_pv_t]    (PV electricity self-consumed, kWh)
      - u[t]    in [0, d_t]       (unserved water demand, m^3)
    Tank state variables:
      - V[t]    in [V_min, V_max] for t = 0..T (with V[0] == V_init, V[T] in [V_tmin, V_tmax])
    """
    demand = [float(x) for x in params["water_demand_m3"]]
    prices = [float(x) for x in params["electricity_price_eur_per_kwh"]]
    n_steps = len(demand)

    pv_raw = params.get("pv_generation_kw")
    pv_kw = [0.0] * n_steps if pv_raw is None else [float(x) for x in pv_raw]

    dt_raw = params.get("dt_hours", 1.0)
    if isinstance(dt_raw, (int, float)):
        dt_list = [float(dt_raw)] * n_steps
    else:
        dt_list = [float(x) for x in dt_raw]

    if "sec_bands" in params and params["sec_bands"] is not None:
        bands = [
            (
                float(b["capacity_m3_per_h"]),
                float(b["marginal_sec_kwh_per_m3"]),
                float(b.get("wear_cost_eur_per_m3", 0.0)),
            )
            for b in params["sec_bands"]
        ]
    elif "membrane_physics" in params and params["membrane_physics"] is not None:
        phys = compute_swro_membrane_physics(params["membrane_physics"])
        bands = [
            (
                float(b["capacity_m3_per_h"]),
                float(b["marginal_sec_kwh_per_m3"]),
                float(b["wear_cost_eur_per_m3"]),
            )
            for b in phys["sec_bands"]
        ]
    else:
        bands = [
            (
                float(params.get("max_permeate_flow_m3_per_h", 500.0)),
                float(params.get("sec_kwh_per_m3", 3.0)),
                0.0,
            )
        ]

    n_bands = len(bands)
    base_sec_0 = bands[0][1]
    min_frac = float(params.get("min_train_flow_fraction", 0.0))
    chem_vom = float(params.get("chemical_membrane_vom_eur_per_m3", 0.12))
    grid_cap_kw: float | None = (
        None
        if params.get("grid_import_cap_kw") is None
        else float(params["grid_import_cap_kw"])
    )
    v_max = float(params["tank_capacity_m3"])
    v_min = float(params.get("fire_reserve_m3", 0.0))
    v_init = float(params.get("initial_tank_volume_m3", v_min + 0.5 * (v_max - v_min)))
    v_tmin = float(
        v_init
        if params.get("terminal_volume_min_m3") is None
        else params["terminal_volume_min_m3"]
    )
    v_tmax = float(
        v_max
        if params.get("terminal_volume_max_m3") is None
        else params["terminal_volume_max_m3"]
    )

    if "retention_per_hour" in params and params["retention_per_hour"] is not None:
        ret_h = float(params["retention_per_hour"])
    else:
        ret_h = 1.0 - float(params.get("evaporation_loss_per_hour", 0.0))

    eta_in = float(params.get("tank_inflow_efficiency", 1.0))
    eta_out = float(params.get("tank_outflow_efficiency", 1.0))
    penalty = float(params.get("unserved_water_penalty_eur_per_m3", 50.0))

    # Variable layout:
    # For each t: q_grid[t, 0..B-1], q_pv[t, 0..B-1], u[t] -> stride = 2*n_bands + 1
    # Followed by V[0..T] -> n_steps + 1 variables
    stride = 2 * n_bands + 1
    v_offset = n_steps * stride
    n_vars = v_offset + (n_steps + 1)

    c = np.zeros(n_vars, dtype=float)
    bounds: list[tuple[float, float | None]] = [(0.0, None)] * n_vars

    for t in range(n_steps):
        dt = dt_list[t]
        base = t * stride
        for b_idx, (cap_h, sec, wear) in enumerate(bands):
            sec_bill = sec if prices[t] >= 0.0 else base_sec_0
            # q_grid[t, b]: billed at sec_bill
            c[base + b_idx] = prices[t] * sec_bill + chem_vom + wear
            bounds[base + b_idx] = (0.0, cap_h * dt)
            # q_pv[t, b]: free PV energy, pays VOM + wear
            c[base + n_bands + b_idx] = chem_vom + wear
            bounds[base + n_bands + b_idx] = (0.0, cap_h * dt)
        # u[t]
        c[base + 2 * n_bands] = penalty
        bounds[base + 2 * n_bands] = (0.0, demand[t])

    for t in range(n_steps + 1):
        if t == 0:
            bounds[v_offset + t] = (v_init, v_init)
        elif t == n_steps:
            bounds[v_offset + t] = (v_tmin, v_tmax)
        else:
            bounds[v_offset + t] = (v_min, v_max)

    # Equality constraints:
    # Tank balance: V[t+1] - gamma_t * V[t] - eta_in * sum_b (q_grid + q_pv) - u/eta_out == -d/eta_out
    a_eq = np.zeros((n_steps, n_vars), dtype=float)
    b_eq = np.zeros(n_steps, dtype=float)

    # Inequality constraints:
    # 1) Band capacity: q_grid[t,b] + q_pv[t,b] <= cap_h * dt
    # 2) Physical PV energy: sum_b sec_phys[b] * q_pv[t,b] <= pv_kw[t] * dt
    # 3) Physical grid cap: sum_b sec_phys[b] * q_grid[t,b] <= grid_cap_kw * dt
    # 4) Minimum train flow: -sum_b (q_grid + q_pv) <= -q_min[t]
    a_ub_rows: list[np.ndarray] = []
    b_ub_vals: list[float] = []

    for t in range(n_steps):
        dt = dt_list[t]
        base = t * stride
        gamma_t = 0.0 if ret_h == 0.0 else ret_h**dt
        if gamma_t < 1e-12:
            gamma_t = 0.0

        # Row t: tank balance
        a_eq[t, v_offset + t + 1] = 1.0
        a_eq[t, v_offset + t] = -gamma_t
        for b_idx in range(n_bands):
            a_eq[t, base + b_idx] = -eta_in
            a_eq[t, base + n_bands + b_idx] = -eta_in
        a_eq[t, base + 2 * n_bands] = -1.0 / eta_out
        b_eq[t] = -demand[t] / eta_out

        # Band capacities
        for b_idx, (cap_h, _sec, _wear) in enumerate(bands):
            row_cap = np.zeros(n_vars, dtype=float)
            row_cap[base + b_idx] = 1.0
            row_cap[base + n_bands + b_idx] = 1.0
            a_ub_rows.append(row_cap)
            b_ub_vals.append(cap_h * dt)

        # Physical PV energy cap
        row_pv = np.zeros(n_vars, dtype=float)
        for b_idx, (_cap_h, sec, _wear) in enumerate(bands):
            row_pv[base + n_bands + b_idx] = sec
        a_ub_rows.append(row_pv)
        b_ub_vals.append(pv_kw[t] * dt)

        # Physical grid import cap
        if grid_cap_kw is not None:
            row_grid = np.zeros(n_vars, dtype=float)
            for b_idx, (_cap_h, sec, _wear) in enumerate(bands):
                row_grid[base + b_idx] = sec
            a_ub_rows.append(row_grid)
            b_ub_vals.append(grid_cap_kw * dt)

        # Minimum train flow
        if min_frac > 0.0:
            q_cap = math.fsum(cap_h * dt for cap_h, _, _ in bands)
            row_ub = np.zeros(n_vars, dtype=float)
            for b_idx in range(n_bands):
                row_ub[base + b_idx] = -1.0
                row_ub[base + n_bands + b_idx] = -1.0
            a_ub_rows.append(row_ub)
            b_ub_vals.append(-q_cap * min_frac)

    a_ub = np.vstack(a_ub_rows) if a_ub_rows else None
    b_ub = np.array(b_ub_vals, dtype=float) if b_ub_vals else None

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
    return {
        "success": bool(res.success),
        "status": int(res.status),
        "fun": float(res.fun) if res.success else math.nan,
        "x": res.x,
    }


def _assert_dispatch_invariants(
    params: dict[str, Any],
    result: dict[str, Any],
    *,
    tol: float = 1e-8,
) -> None:
    """Assert exact mass conservation, tank bounds, terminal bounds, and energy caps."""
    demand = [float(x) for x in params["water_demand_m3"]]
    n_steps = len(demand)
    dt_raw = params.get("dt_hours", 1.0)
    dt_list = (
        [float(dt_raw)] * n_steps
        if isinstance(dt_raw, (int, float))
        else [float(x) for x in dt_raw]
    )
    pv_raw = params.get("pv_generation_kw")
    pv_kw = [0.0] * n_steps if pv_raw is None else [float(x) for x in pv_raw]

    v_max = float(params["tank_capacity_m3"])
    v_min = float(params.get("fire_reserve_m3", 0.0))
    v_init = float(params.get("initial_tank_volume_m3", v_min + 0.5 * (v_max - v_min)))
    v_tmin = float(
        v_init
        if params.get("terminal_volume_min_m3") is None
        else params["terminal_volume_min_m3"]
    )
    v_tmax = float(
        v_max
        if params.get("terminal_volume_max_m3") is None
        else params["terminal_volume_max_m3"]
    )
    ret_h = (
        float(params["retention_per_hour"])
        if params.get("retention_per_hour") is not None
        else 1.0 - float(params.get("evaporation_loss_per_hour", 0.0))
    )
    eta_in = float(params.get("tank_inflow_efficiency", 1.0))
    eta_out = float(params.get("tank_outflow_efficiency", 1.0))
    grid_cap_kw = params.get("grid_import_cap_kw")

    vols: list[float] = result["tank_volume_m3"]
    perms: list[float] = result["permeate_production_m3"]
    unserved: list[float] = result["unserved_water_m3"]
    elec: list[float] = result["electricity_kwh"]
    grid: list[float] = result["grid_import_kwh"]
    pv_used: list[float] = result["pv_self_consumed_kwh"]

    assert len(vols) == n_steps + 1
    assert abs(vols[0] - v_init) <= tol
    assert v_tmin - tol <= vols[-1] <= v_tmax + tol

    for t in range(n_steps):
        assert v_min - tol <= vols[t] <= v_max + tol
        assert v_min - tol <= vols[t + 1] <= v_max + tol
        gamma_t = 0.0 if ret_h == 0.0 else ret_h ** dt_list[t]
        if gamma_t < 1e-300:
            gamma_t = 0.0
        expected_v_next = (
            gamma_t * vols[t] + eta_in * perms[t] - (demand[t] - unserved[t]) / eta_out
        )
        assert abs(vols[t + 1] - expected_v_next) <= tol
        assert -tol <= unserved[t] <= demand[t] + tol
        assert abs(elec[t] - (grid[t] + pv_used[t])) <= tol
        assert pv_used[t] <= pv_kw[t] * dt_list[t] + tol
        if grid_cap_kw is not None:
            assert grid[t] <= float(grid_cap_kw) * dt_list[t] + tol


def _assert_economics_parity(eval_out: dict[str, Any], *, tol: float = 1e-9) -> None:
    """Assert exact < 1e-9 EUR parity between dispatch and economics blocks."""
    disp = eval_out["dispatch"]
    base = eval_out["baseline"]
    econ = eval_out["economics"]

    assert abs(econ["optimized_total_cost_eur"] - disp["total_cost_eur"]) < tol
    assert (
        abs(econ["optimized_electricity_cost_eur"] - disp["electricity_cost_eur"]) < tol
    )
    assert abs(econ["optimized_vom_cost_eur"] - disp["vom_cost_eur"]) < tol
    assert abs(econ["optimized_shortfall_cost_eur"] - disp["shortfall_cost_eur"]) < tol
    assert abs(econ["optimized_grid_import_kwh"] - disp["total_grid_import_kwh"]) < tol
    assert (
        abs(econ["optimized_pv_self_consumed_kwh"] - disp["total_pv_self_consumed_kwh"])
        < tol
    )

    assert abs(econ["baseline_total_cost_eur"] - base["total_cost_eur"]) < tol
    assert (
        abs(econ["baseline_electricity_cost_eur"] - base["electricity_cost_eur"]) < tol
    )
    assert (
        abs(
            econ["total_cost_savings_eur"]
            - (base["total_cost_eur"] - disp["total_cost_eur"])
        )
        < tol
    )
    assert (
        abs(
            econ["electricity_cost_savings_eur"]
            - (base["electricity_cost_eur"] - disp["electricity_cost_eur"])
        )
        < tol
    )
    assert econ["optimized_total_cost_eur"] <= econ["baseline_total_cost_eur"] + tol

    # LCOW additive consistency
    for key in ("lcow_optimized", "lcow_baseline"):
        lcow = econ[key]
        recomputed = math.fsum(
            [
                lcow["electricity_eur_per_m3"],
                lcow["chemicals_membrane_vom_eur_per_m3"],
                lcow["shortfall_eur_per_m3"],
                lcow["capex_eur_per_m3"],
                lcow["fixed_om_eur_per_m3"],
            ]
        )
        assert abs(lcow["total_eur_per_m3"] - recomputed) < tol


# ---------------------------------------------------------------------------
# 1. SWRO Membrane & Isobaric PX-ERD Physics Tests
# ---------------------------------------------------------------------------


class TestSwroMembranePhysics:
    """Tests for van't Hoff osmosis, PX-ERD hydraulics, SEC bands, and brine compliance."""

    def test_standard_seawater_analytical_values(self) -> None:
        out = compute_swro_membrane_physics(
            {
                "feed_salinity_g_per_l": 35.0,
                "feed_temperature_c": 25.0,
                "recovery_ratio": 0.45,
                "nominal_permeate_flow_m3_per_h": 500.0,
                "erd_efficiency": 0.96,
                "n_sec_bands": 4,
            }
        )
        expected_pi_feed = (
            DEFAULT_VANT_HOFF_FACTOR
            * (35.0 / STANDARD_NACL_MOLAR_MASS_G_PER_MOL)
            * UNIVERSAL_GAS_CONSTANT_J_PER_MOL_K
            * 298.15
            * 1e-2
        )
        expected_pi_brine = expected_pi_feed / (1.0 - 0.45)
        expected_gibbs = (expected_pi_feed * BAR_M3_TO_KWH / 0.45) * math.log(
            1.0 / 0.55
        )

        assert abs(out["feed_osmotic_pressure_bar"] - expected_pi_feed) < 1e-12
        assert abs(out["concentrate_osmotic_pressure_bar"] - expected_pi_brine) < 1e-12
        assert abs(out["temperature_correction_factor"] - 1.0) < 1e-12
        assert abs(out["thermodynamic_min_sec_kwh_per_m3"] - expected_gibbs) < 1e-12
        assert 27.0 < out["feed_osmotic_pressure_bar"] < 28.5
        assert 58.0 < out["feed_pressure_bar"] < 64.0
        assert 2.5 < out["sec_total_kwh_per_m3"] < 3.5
        assert out["sec_ro_core_kwh_per_m3"] > out["thermodynamic_min_sec_kwh_per_m3"]
        assert 0.35 < out["second_law_ro_efficiency"] < 0.70
        assert out["erd_energy_savings_kwh_per_m3"] > 1.5
        assert out["erd_energy_savings_pct"] > 35.0
        assert out["brine_compliant"] is True

        # Exact mass & salt conservation: Q_f * C_f == Q_p * C_p + Q_b * C_b
        q_f = out["feed_flow_m3_per_h"]
        q_p = out["permeate_flow_m3_per_h"]
        q_b = out["brine_flow_m3_per_h"]
        assert abs(q_f - (q_p + q_b)) < 1e-10
        salt_in = q_f * out["feed_salinity_g_per_l"]
        salt_out = (
            q_p * out["permeate_salinity_g_per_l"] + q_b * out["brine_salinity_g_per_l"]
        )
        assert abs(salt_in - salt_out) < 1e-9

        # Convex multi-band SEC: strictly increasing marginal SEC & exact total power
        bands = out["sec_bands"]
        assert len(bands) == 4
        for idx in range(1, len(bands)):
            assert (
                bands[idx]["marginal_sec_kwh_per_m3"]
                > bands[idx - 1]["marginal_sec_kwh_per_m3"]
            )
        power_from_bands = math.fsum(
            b["capacity_m3_per_h"] * b["marginal_sec_kwh_per_m3"] for b in bands
        )
        assert abs(power_from_bands - out["electrical_power_kw"]) < 1e-9

    def test_physical_monotonicity_salinity_fouling_erd_temperature(self) -> None:
        base = compute_swro_membrane_physics({})
        high_sal = compute_swro_membrane_physics({"feed_salinity_g_per_l": 45.0})
        high_foul = compute_swro_membrane_physics({"fouling_resistance_factor": 0.45})
        low_erd = compute_swro_membrane_physics({"erd_efficiency": 0.82})
        cold = compute_swro_membrane_physics({"feed_temperature_c": 10.0})
        warm = compute_swro_membrane_physics({"feed_temperature_c": 35.0})

        assert high_sal["feed_osmotic_pressure_bar"] > base["feed_osmotic_pressure_bar"]
        assert high_sal["sec_total_kwh_per_m3"] > base["sec_total_kwh_per_m3"]
        assert high_foul["net_driving_pressure_bar"] > base["net_driving_pressure_bar"]
        assert high_foul["sec_total_kwh_per_m3"] > base["sec_total_kwh_per_m3"]
        assert (
            low_erd["sec_booster_pump_kwh_per_m3"] > base["sec_booster_pump_kwh_per_m3"]
        )
        assert low_erd["sec_total_kwh_per_m3"] > base["sec_total_kwh_per_m3"]
        # Cold seawater has lower osmotic pressure but lower TCF -> higher NDP
        assert cold["feed_osmotic_pressure_bar"] < warm["feed_osmotic_pressure_bar"]
        assert (
            cold["temperature_correction_factor"]
            < 1.0
            < warm["temperature_correction_factor"]
        )
        assert cold["net_driving_pressure_bar"] > warm["net_driving_pressure_bar"]

    def test_brine_environmental_compliance_boundary(self) -> None:
        # 45 g/L at 55% recovery -> brine ~100 g/L > 70 g/L limit -> non-compliant
        non_comp = compute_swro_membrane_physics(
            {
                "feed_salinity_g_per_l": 45.0,
                "recovery_ratio": 0.55,
                "max_brine_salinity_g_per_l": 70.0,
            }
        )
        assert non_comp["brine_compliant"] is False
        assert non_comp["brine_salinity_margin_g_per_l"] < 0.0
        r_max = non_comp["max_compliant_recovery_ratio"]
        assert 0.20 < r_max < 0.55

        # Operating right below max_compliant_recovery_ratio is compliant
        comp = compute_swro_membrane_physics(
            {
                "feed_salinity_g_per_l": 45.0,
                "recovery_ratio": r_max - 1e-4,
                "max_brine_salinity_g_per_l": 70.0,
            }
        )
        assert comp["brine_compliant"] is True
        assert comp["brine_salinity_margin_g_per_l"] >= 0.0

        # Edge: feed salinity already exceeds max_brine_salinity -> r_max = 0
        extreme = compute_swro_membrane_physics(
            {
                "feed_salinity_g_per_l": 50.0,
                "recovery_ratio": 0.30,
                "max_brine_salinity_g_per_l": 45.0,
            }
        )
        assert extreme["brine_compliant"] is False
        assert extreme["max_compliant_recovery_ratio"] == 0.0


# ---------------------------------------------------------------------------
# 2. Exact LP Cross-Check (>= 100 Randomized Multi-Horizon Trials)
# ---------------------------------------------------------------------------


def _generate_random_scenario(
    rng: random.Random, *, force_gamma_zero: bool = False
) -> dict[str, Any]:
    """Generate a diverse, feasible randomized SWRO DR scenario."""
    n_steps = rng.choice([1, 2, 4, 8, 12, 24, 36, 48])
    dt_mode = rng.choice(["uniform_1h", "uniform_15m", "variable"])
    if dt_mode == "uniform_1h":
        dt_hours: float | list[float] = 1.0
        dt_list = [1.0] * n_steps
    elif dt_mode == "uniform_15m":
        dt_hours = 0.25
        dt_list = [0.25] * n_steps
    else:
        dt_list = [rng.choice([0.25, 0.5, 1.0, 1.5, 2.0]) for _ in range(n_steps)]
        dt_hours = dt_list

    n_bands = rng.choice([1, 2, 3, 4])
    base_sec = rng.uniform(2.2, 3.4)
    sec_bands: list[dict[str, float]] = []
    curr_sec = base_sec
    curr_wear = 0.0
    total_cap_h = 0.0
    for b in range(n_bands):
        cap_b = rng.uniform(80.0, 220.0)
        total_cap_h += cap_b
        if b > 0:
            curr_sec += rng.uniform(0.0, 0.45)
            curr_wear += rng.choice([0.0, rng.uniform(0.01, 0.08)])
        sec_bands.append(
            {
                "capacity_m3_per_h": cap_b,
                "marginal_sec_kwh_per_m3": curr_sec,
                "wear_cost_eur_per_m3": curr_wear,
            }
        )

    # Mix positive, zero, and negative EPEX electricity prices
    price_regime = rng.choice(["mixed_neg", "mostly_pos", "all_neg", "zero_and_neg"])
    prices: list[float] = []
    for _ in range(n_steps):
        if price_regime == "mixed_neg":
            prices.append(rng.uniform(-0.12, 0.35))
        elif price_regime == "mostly_pos":
            prices.append(rng.uniform(0.02, 0.40))
        elif price_regime == "all_neg":
            prices.append(rng.uniform(-0.18, -0.01))
        else:
            prices.append(rng.choice([-0.08, -0.02, 0.0, 0.0, 0.15, 0.25]))

    # On-site PV generation
    pv_mode = rng.choice(["none", "moderate", "large"])
    if pv_mode == "none":
        pv_kw = [0.0] * n_steps
    elif pv_mode == "moderate":
        pv_kw = [rng.uniform(0.0, total_cap_h * base_sec * 0.7) for _ in range(n_steps)]
    else:
        pv_kw = [rng.uniform(0.0, total_cap_h * base_sec * 1.6) for _ in range(n_steps)]

    # Water demand scaled to dt_hours
    demand_m3 = [
        rng.uniform(0.10, 0.85) * total_cap_h * dt_list[t] for t in range(n_steps)
    ]

    # Tank parameters (ensure fire_reserve is physically sustainable under evaporation)
    min_step_cap_water = min(total_cap_h * dt for dt in dt_list)
    if force_gamma_zero:
        evap_loss = 1.0
    else:
        evap_loss = rng.choice([0.0, 0.0, 0.002, 0.02, 0.15, 1.0])

    if evap_loss >= 0.15:
        fire_reserve = rng.uniform(0.0, 0.25 * min_step_cap_water)
    else:
        fire_reserve = rng.uniform(0.0, 350.0)
    usable = rng.choice([0.0, rng.uniform(300.0, 2500.0)])
    tank_cap = max(fire_reserve + usable, 100.0)
    if usable == 0.0 and evap_loss == 0.0:
        fire_reserve = tank_cap  # zero-usable-volume (tankless) stress test!
    init_vol = rng.uniform(fire_reserve, tank_cap)

    eta_in = rng.choice([1.0, 1.0, 0.96, 0.92])
    eta_out = rng.choice([1.0, 1.0, 0.97, 0.93])
    min_train_frac = rng.choice([0.0, 0.0, 0.10, 0.25])

    # Optional hard grid import cap (keep feasible for min_train_frac)
    max_power_needed_min = total_cap_h * min_train_frac * curr_sec
    if rng.random() < 0.55:
        grid_cap_kw: float | None = max_power_needed_min + rng.uniform(
            total_cap_h * base_sec * 0.25, total_cap_h * curr_sec * 1.2
        )
    else:
        grid_cap_kw = None

    chem_vom = rng.uniform(0.0, 0.25)
    unserved_penalty = rng.choice([0.8, 5.0, 50.0])

    # Ensure terminal bounds are reachable by checking forward reachable range first
    base_params: dict[str, Any] = {
        "water_demand_m3": demand_m3,
        "electricity_price_eur_per_kwh": prices,
        "pv_generation_kw": pv_kw,
        "dt_hours": dt_hours,
        "sec_bands": sec_bands,
        "min_train_flow_fraction": min_train_frac,
        "chemical_membrane_vom_eur_per_m3": chem_vom,
        "grid_import_cap_kw": grid_cap_kw,
        "tank_capacity_m3": tank_cap,
        "fire_reserve_m3": fire_reserve,
        "initial_tank_volume_m3": init_vol,
        "terminal_volume_min_m3": fire_reserve,
        "terminal_volume_max_m3": tank_cap,
        "evaporation_loss_per_hour": evap_loss,
        "tank_inflow_efficiency": eta_in,
        "tank_outflow_efficiency": eta_out,
        "unserved_water_penalty_eur_per_m3": unserved_penalty,
    }

    def _compute_terminal_reach(p: dict[str, Any]) -> tuple[bool, float, float]:
        parsed = swro._parse_dispatch_config(p)
        models = swro._build_step_models(parsed)
        lo_v = parsed.initial_volume_m3
        hi_v = parsed.initial_volume_m3
        for sm in models:
            if sm.gamma == 0.0:
                lo_v = -sm.d_tilde + sm.x_min
                hi_v = -sm.d_tilde + sm.x_max
            else:
                lo_v = sm.gamma * lo_v - sm.d_tilde + sm.x_min
                hi_v = sm.gamma * hi_v - sm.d_tilde + sm.x_max
            if (
                hi_v < parsed.fire_reserve_m3 - 1e-9
                or lo_v > parsed.tank_capacity_m3 + 1e-9
            ):
                return False, lo_v, hi_v
            lo_v = max(parsed.fire_reserve_m3, lo_v)
            hi_v = min(parsed.tank_capacity_m3, hi_v)
            if lo_v > hi_v + 1e-9:
                return False, lo_v, hi_v
            if lo_v > hi_v:
                mid_v = 0.5 * (lo_v + hi_v)
                lo_v, hi_v = mid_v, mid_v
        return True, lo_v, hi_v

    feasible, lo, hi = _compute_terminal_reach(base_params)
    if not feasible:
        base_params["min_train_flow_fraction"] = 0.0
        base_params["fire_reserve_m3"] = 0.0
        base_params["terminal_volume_min_m3"] = 0.0
        feasible, lo, hi = _compute_terminal_reach(base_params)
    assert feasible

    # Pick tight, equality, or ranged terminal bounds within [lo, hi]
    if hi - lo > 1e-6:
        t_mode = rng.choice(["wide", "tight_lo", "tight_hi", "exact_pin"])
        if t_mode == "wide":
            t_min, t_max = lo, hi
        elif t_mode == "tight_lo":
            t_min = lo + 0.6 * (hi - lo)
            t_max = hi
        elif t_mode == "tight_hi":
            t_min = lo
            t_max = lo + 0.4 * (hi - lo)
        else:
            pin = lo + rng.uniform(0.1, 0.9) * (hi - lo)
            t_min, t_max = pin, pin
    else:
        t_min, t_max = lo, hi

    base_params["terminal_volume_min_m3"] = t_min
    base_params["terminal_volume_max_m3"] = t_max
    return base_params


class TestSlopeTrickVsDenseLP:
    """Exact cross-verification of Slope Trick DP against scipy HiGHS LP."""

    def test_100_randomized_trials_exact_lp_parity(self) -> None:
        rng = random.Random(20260314)
        for trial in range(100):
            scenario = _generate_random_scenario(rng)
            lp = _solve_reference_lp(scenario)
            assert lp["success"], f"LP failed on trial {trial}: status={lp['status']}"

            eval_out = evaluate_swro_dr_economics(scenario)
            dp = eval_out["dispatch"]

            diff = abs(dp["total_cost_eur"] - lp["fun"])
            assert diff < 1e-9, (
                f"Trial {trial} LP mismatch: DP={dp['total_cost_eur']:.12f}, "
                f"LP={lp['fun']:.12f}, diff={diff:.3e}"
            )
            _assert_dispatch_invariants(scenario, dp, tol=1e-7)
            _assert_dispatch_invariants(scenario, eval_out["baseline"], tol=1e-7)
            _assert_economics_parity(eval_out, tol=1e-9)

    def test_exact_gamma_zero_regime_vs_lp(self) -> None:
        rng = random.Random(99314)
        for trial in range(20):
            scenario = _generate_random_scenario(rng, force_gamma_zero=True)
            lp = _solve_reference_lp(scenario)
            assert lp["success"], f"LP failed on gamma==0 trial {trial}"

            eval_out = evaluate_swro_dr_economics(scenario)
            dp = eval_out["dispatch"]

            diff = abs(dp["total_cost_eur"] - lp["fun"])
            assert diff < 1e-9, (
                f"gamma==0 trial {trial} mismatch: DP={dp['total_cost_eur']:.12f}, "
                f"LP={lp['fun']:.12f}, diff={diff:.3e}"
            )
            _assert_dispatch_invariants(scenario, dp, tol=1e-7)
            _assert_dispatch_invariants(scenario, eval_out["baseline"], tol=1e-7)
            _assert_economics_parity(eval_out, tol=1e-9)

    def test_aggressive_renormalization_matches_lp(self) -> None:
        """Verify scale renormalization over 250 steps with gamma^250 ~ 1e-18."""
        rng = random.Random(4242)
        n_steps = 250
        scenario: dict[str, Any] = {
            "water_demand_m3": [rng.uniform(40.0, 120.0) for _ in range(n_steps)],
            "electricity_price_eur_per_kwh": [
                rng.uniform(-0.06, 0.25) for _ in range(n_steps)
            ],
            "pv_generation_kw": [rng.uniform(0.0, 350.0) for _ in range(n_steps)],
            "dt_hours": 1.0,
            "sec_bands": [
                {"capacity_m3_per_h": 100.0, "marginal_sec_kwh_per_m3": 2.6},
                {"capacity_m3_per_h": 100.0, "marginal_sec_kwh_per_m3": 3.1},
            ],
            "tank_capacity_m3": 1000.0,
            "fire_reserve_m3": 150.0,
            "initial_tank_volume_m3": 400.0,
            "terminal_volume_min_m3": 350.0,
            "terminal_volume_max_m3": 700.0,
            "retention_per_hour": 0.85,  # 0.85^250 ~= 2.3e-18 -> multiple renormalizations
            "grid_import_cap_kw": 500.0,
        }
        lp = _solve_reference_lp(scenario)
        assert lp["success"]
        eval_out = evaluate_swro_dr_economics(scenario)
        dp = eval_out["dispatch"]
        assert abs(dp["total_cost_eur"] - lp["fun"]) < 1e-9
        _assert_dispatch_invariants(scenario, dp, tol=1e-7)
        _assert_economics_parity(eval_out, tol=1e-9)

    def test_negative_prices_and_pv_curtailment_grid_cap_parity(self) -> None:
        """When price < 0, optimizer imports from grid up to cap before using PV."""
        scenario: dict[str, Any] = {
            "water_demand_m3": [100.0, 100.0, 100.0, 100.0],
            "electricity_price_eur_per_kwh": [-0.10, -0.05, 0.25, 0.30],
            "pv_generation_kw": [400.0, 400.0, 50.0, 0.0],
            "dt_hours": 1.0,
            "sec_bands": [
                {"capacity_m3_per_h": 150.0, "marginal_sec_kwh_per_m3": 2.5},
                {"capacity_m3_per_h": 150.0, "marginal_sec_kwh_per_m3": 3.2},
            ],
            "grid_import_cap_kw": 350.0,
            "tank_capacity_m3": 1000.0,
            "fire_reserve_m3": 100.0,
            "initial_tank_volume_m3": 300.0,
            "terminal_volume_min_m3": 300.0,
            "terminal_volume_max_m3": 1000.0,
            "chemical_membrane_vom_eur_per_m3": 0.10,
        }
        lp = _solve_reference_lp(scenario)
        assert lp["success"]
        eval_out = evaluate_swro_dr_economics(scenario)
        dp = eval_out["dispatch"]
        assert abs(dp["total_cost_eur"] - lp["fun"]) < 1e-9
        # In negative-price step 0, grid import should hit cap (350 kWh) while curtailing PV
        assert abs(dp["grid_import_kwh"][0] - 350.0) < 1e-7
        assert dp["pv_curtailed_kwh"][0] > 0.0
        assert eval_out["economics"]["total_cost_savings_eur"] > 0.0
        _assert_economics_parity(eval_out, tol=1e-9)


# ---------------------------------------------------------------------------
# 3. Realistic DR Economics, LCOW & Coupled Membrane Physics Tests
# ---------------------------------------------------------------------------


class TestSwroEconomicsAndLcow:
    """End-to-end DR value, LCOW breakdown, and zero-edge financial checks."""

    def test_24h_solar_epex_dr_creates_savings_pv_uplift_and_co2_reduction(
        self,
    ) -> None:
        # Realistic coastal SWRO plant: midday PV surplus + cheap solar trough + evening peak
        prices = [
            0.09,
            0.08,
            0.07,
            0.07,
            0.08,
            0.11,
            0.15,
            0.18,
            0.12,
            0.05,
            0.01,
            -0.03,
            -0.05,
            -0.02,
            0.02,
            0.08,
            0.16,
            0.24,
            0.30,
            0.28,
            0.22,
            0.17,
            0.13,
            0.10,
        ]
        pv_kw = [
            0.0,
            0.0,
            0.0,
            0.0,
            0.0,
            0.0,
            100.0,
            400.0,
            850.0,
            1250.0,
            1550.0,
            1750.0,
            1800.0,
            1700.0,
            1450.0,
            1050.0,
            600.0,
            200.0,
            0.0,
            0.0,
            0.0,
            0.0,
            0.0,
            0.0,
        ]
        demand = [250.0] * 24
        ef = [
            0.30,
            0.28,
            0.26,
            0.26,
            0.28,
            0.32,
            0.35,
            0.36,
            0.25,
            0.18,
            0.12,
            0.10,
            0.08,
            0.10,
            0.15,
            0.22,
            0.34,
            0.42,
            0.46,
            0.45,
            0.40,
            0.36,
            0.32,
            0.30,
        ]

        out = evaluate_swro_dr_economics(
            {
                "water_demand_m3": demand,
                "electricity_price_eur_per_kwh": prices,
                "pv_generation_kw": pv_kw,
                "grid_emission_factor_kg_co2_per_kwh": ef,
                "membrane_physics": {
                    "feed_salinity_g_per_l": 35.0,
                    "feed_temperature_c": 22.0,
                    "recovery_ratio": 0.45,
                    "nominal_permeate_flow_m3_per_h": 500.0,
                    "erd_efficiency": 0.96,
                    "n_sec_bands": 3,
                },
                "tank_capacity_m3": 6000.0,
                "fire_reserve_m3": 1000.0,
                "initial_tank_volume_m3": 2500.0,
                "terminal_volume_min_m3": 2500.0,
                "evaporation_loss_per_hour": 0.0002,
                "plant_capex_eur": 12_000_000.0,
                "tank_capex_eur": 1_500_000.0,
                "fixed_om_eur_per_year": 450_000.0,
                "discount_rate": 0.06,
                "project_lifetime_years": 20,
            }
        )
        assert "membrane_physics" in out
        assert out["membrane_physics"]["brine_compliant"] is True
        econ = out["economics"]
        assert econ["electricity_cost_savings_eur"] > 100.0
        assert econ["total_cost_savings_eur"] > 100.0
        assert econ["pv_self_consumption_uplift_kwh"] > 0.0
        assert econ["avoided_co2_tco2e"] > 0.0
        assert econ["lcow_reduction_eur_per_m3"] > 0.0
        assert 0.3 < econ["lcow_optimized"]["total_eur_per_m3"] < 2.5
        _assert_economics_parity(out, tol=1e-9)

    def test_zero_discount_rate_and_zero_permeate_lcow(self) -> None:
        # Zero demand, zero min train flow -> zero permeate produced -> guarded 0.0 LCOW
        out = evaluate_swro_dr_economics(
            {
                "water_demand_m3": [0.0, 0.0, 0.0],
                "electricity_price_eur_per_kwh": [0.15, 0.20, 0.18],
                "tank_capacity_m3": 500.0,
                "initial_tank_volume_m3": 100.0,
                "terminal_volume_min_m3": 100.0,
                "plant_capex_eur": 1_000_000.0,
                "fixed_om_eur_per_year": 50_000.0,
                "discount_rate": 0.0,
                "project_lifetime_years": 25,
            }
        )
        econ = out["economics"]
        assert abs(econ["capital_recovery_factor"] - (1.0 / 25.0)) < 1e-12
        assert econ["lcow_optimized"]["total_eur_per_m3"] == 0.0
        assert econ["lcow_baseline"]["total_eur_per_m3"] == 0.0
        assert econ["total_cost_savings_pct"] == 0.0
        _assert_economics_parity(out, tol=1e-9)

    def test_offgrid_pv_only_zero_grid_cap_matches_lp(self) -> None:
        scenario: dict[str, Any] = {
            "water_demand_m3": [40.0, 40.0, 40.0, 40.0, 40.0, 40.0],
            "electricity_price_eur_per_kwh": [-0.05, 0.10, 0.20, 0.30, -0.02, 0.15],
            "pv_generation_kw": [0.0, 450.0, 500.0, 400.0, 100.0, 0.0],
            "sec_bands": [
                {"capacity_m3_per_h": 100.0, "marginal_sec_kwh_per_m3": 2.6},
                {"capacity_m3_per_h": 100.0, "marginal_sec_kwh_per_m3": 3.0},
            ],
            "grid_import_cap_kw": 0.0,
            "tank_capacity_m3": 600.0,
            "fire_reserve_m3": 50.0,
            "initial_tank_volume_m3": 150.0,
            "terminal_volume_min_m3": 150.0,
            "terminal_volume_max_m3": 600.0,
        }
        lp = _solve_reference_lp(scenario)
        assert lp["success"]
        out = evaluate_swro_dr_economics(scenario)
        dp = out["dispatch"]
        assert abs(dp["total_cost_eur"] - lp["fun"]) < 1e-9
        assert dp["total_grid_import_kwh"] == 0.0
        assert dp["electricity_cost_eur"] == 0.0
        _assert_dispatch_invariants(scenario, dp, tol=1e-7)
        _assert_dispatch_invariants(scenario, out["baseline"], tol=1e-7)
        _assert_economics_parity(out, tol=1e-9)

    def test_evaluate_rejects_invalid_financial_params(self) -> None:
        valid_base: dict[str, Any] = {
            "water_demand_m3": [50.0, 50.0],
            "electricity_price_eur_per_kwh": [0.10, 0.20],
            "tank_capacity_m3": 500.0,
        }
        for bad in (
            {"plant_capex_eur": -1.0},
            {"tank_capex_eur": math.nan},
            {"fixed_om_eur_per_year": math.inf},
            {"discount_rate": 0.55},
            {"discount_rate": -0.01},
            {"project_lifetime_years": 0},
            {"project_lifetime_years": 61},
            {"project_lifetime_years": True},
        ):
            payload = dict(valid_base)
            payload.update(bad)
            with pytest.raises(ValueError):
                evaluate_swro_dr_economics(payload)


# ---------------------------------------------------------------------------
# 4. Annual 8,760h & 35,040-Step (15-min MTU) Zero-Drift Stress Runs
# ---------------------------------------------------------------------------


class TestAnnualStressRuns:
    """Zero-drift full-year hourly (8,760) and 15-min MTU (35,040) stress runs."""

    def test_annual_8760h_hourly_zero_drift_stress(self) -> None:
        n = 8760
        demand = [
            220.0 + 60.0 * math.sin(2.0 * math.pi * (t % 24) / 24.0) for t in range(n)
        ]
        prices = [
            0.09
            + 0.11 * math.sin(2.0 * math.pi * (t % 24 - 6) / 24.0)
            - (0.14 if (t % 24) in (12, 13) and (t // 24) % 7 in (5, 6) else 0.0)
            for t in range(n)
        ]
        pv_kw = [
            max(0.0, 1400.0 * math.sin(math.pi * ((t % 24) - 6) / 12.0))
            if 6 <= (t % 24) <= 18
            else 0.0
            for t in range(n)
        ]
        params: dict[str, Any] = {
            "water_demand_m3": demand,
            "electricity_price_eur_per_kwh": prices,
            "pv_generation_kw": pv_kw,
            "dt_hours": 1.0,
            "sec_bands": [
                {"capacity_m3_per_h": 200.0, "marginal_sec_kwh_per_m3": 2.65},
                {"capacity_m3_per_h": 200.0, "marginal_sec_kwh_per_m3": 2.95},
                {"capacity_m3_per_h": 150.0, "marginal_sec_kwh_per_m3": 3.30},
            ],
            "min_train_flow_fraction": 0.10,
            "grid_import_cap_kw": 1600.0,
            "tank_capacity_m3": 8000.0,
            "fire_reserve_m3": 1200.0,
            "initial_tank_volume_m3": 3500.0,
            "terminal_volume_min_m3": 3500.0,
            "evaporation_loss_per_hour": 0.0005,
        }
        out = evaluate_swro_dr_economics(params)
        dp = out["dispatch"]
        assert dp["n_steps"] == 8760
        assert abs(dp["horizon_hours"] - 8760.0) < 1e-9
        assert dp["total_unserved_m3"] < 1e-6
        assert out["economics"]["total_cost_savings_eur"] > 0.0
        _assert_dispatch_invariants(params, dp, tol=1e-7)
        _assert_dispatch_invariants(params, out["baseline"], tol=1e-7)
        _assert_economics_parity(out, tol=1e-9)

    def test_annual_35040_step_15min_mtu_zero_drift_stress(self) -> None:
        n = 35040  # 365 * 96 quarter-hour MTU intervals
        demand = [
            55.0 + 15.0 * math.sin(2.0 * math.pi * (t % 96) / 96.0) for t in range(n)
        ]
        prices = [
            0.08
            + 0.12 * math.cos(2.0 * math.pi * (t % 96 - 72) / 96.0)
            - (0.12 if 48 <= (t % 96) <= 56 and (t // 96) % 7 == 6 else 0.0)
            for t in range(n)
        ]
        pv_kw = [
            max(0.0, 1200.0 * math.sin(math.pi * ((t % 96) - 24) / 48.0))
            if 24 <= (t % 96) <= 72
            else 0.0
            for t in range(n)
        ]
        params: dict[str, Any] = {
            "water_demand_m3": demand,
            "electricity_price_eur_per_kwh": prices,
            "pv_generation_kw": pv_kw,
            "dt_hours": 0.25,
            "sec_bands": [
                {"capacity_m3_per_h": 250.0, "marginal_sec_kwh_per_m3": 2.70},
                {"capacity_m3_per_h": 250.0, "marginal_sec_kwh_per_m3": 3.15},
            ],
            "grid_import_cap_kw": 1500.0,
            "tank_capacity_m3": 6000.0,
            "fire_reserve_m3": 800.0,
            "initial_tank_volume_m3": 2500.0,
            "terminal_volume_min_m3": 2500.0,
            "evaporation_loss_per_hour": 0.0015,  # triggers multiple renormalizations over 8760h!
        }
        out = evaluate_swro_dr_economics(params)
        dp = out["dispatch"]
        assert dp["n_steps"] == 35040
        assert abs(dp["horizon_hours"] - 8760.0) < 1e-9
        assert dp["total_unserved_m3"] < 1e-6
        assert out["economics"]["total_cost_savings_eur"] > 0.0
        _assert_dispatch_invariants(params, dp, tol=1e-7)
        _assert_dispatch_invariants(params, out["baseline"], tol=1e-7)
        _assert_economics_parity(out, tol=1e-9)


# ---------------------------------------------------------------------------
# 5. >= 200 Randomized Fuzz Trials
# ---------------------------------------------------------------------------


class TestRandomizedFuzzSuite:
    """220 randomized fuzz trials checking unconditional optimality & parity."""

    def test_220_randomized_fuzz_trials(self) -> None:
        rng = random.Random(31415926)
        for trial in range(220):
            scenario = _generate_random_scenario(rng)
            scenario["plant_capex_eur"] = rng.uniform(0.0, 5_000_000.0)
            scenario["tank_capex_eur"] = rng.uniform(0.0, 800_000.0)
            scenario["fixed_om_eur_per_year"] = rng.uniform(0.0, 200_000.0)
            scenario["discount_rate"] = rng.choice([0.0, 0.04, 0.07, 0.12])
            scenario["project_lifetime_years"] = rng.choice([10, 20, 30])

            out = evaluate_swro_dr_economics(scenario)
            _assert_dispatch_invariants(scenario, out["dispatch"], tol=1e-7)
            _assert_dispatch_invariants(scenario, out["baseline"], tol=1e-7)
            _assert_economics_parity(out, tol=1e-9)
            # Check all headline scalar outputs are finite
            for key in (
                "optimized_total_cost_eur",
                "baseline_total_cost_eur",
                "total_cost_savings_eur",
                "electricity_cost_savings_eur",
                "avoided_co2_tco2e",
                "lcow_reduction_eur_per_m3",
            ):
                assert math.isfinite(out["economics"][key]), (
                    f"Non-finite {key} on fuzz trial {trial}"
                )


# ---------------------------------------------------------------------------
# 6. Exhaustive Validation, Caller Immutability & AST Purity Tests
# ---------------------------------------------------------------------------


class TestValidationImmutabilityAndPurity:
    """Strict input validation, zero caller mutation, and pure-stdlib AST verification."""

    @pytest.mark.parametrize(
        "bad_params",
        [
            {"feed_salinity_g_per_l": math.nan},
            {"feed_salinity_g_per_l": math.inf},
            {"feed_salinity_g_per_l": -math.inf},
            {"feed_salinity_g_per_l": True},
            {"feed_salinity_g_per_l": 0.5},
            {"feed_salinity_g_per_l": 65.0},
            {"feed_temperature_c": 0.0},
            {"feed_temperature_c": 50.0},
            {"recovery_ratio": 0.20},  # exclusive lower bound
            {"recovery_ratio": 0.65},  # exclusive upper bound
            {"erd_efficiency": 0.75},
            {"erd_efficiency": 0.99},
            {"hp_pump_efficiency": 0.30},
            {"booster_pump_efficiency": 1.05},
            {"n_sec_bands": 0},
            {"n_sec_bands": 11},
            {"n_sec_bands": True},
            {"n_sec_bands": 2.5},
            {"nominal_permeate_flow_m3_per_h": 0.0},
            {"fouling_resistance_factor": -0.1},
        ],
    )
    def test_membrane_physics_rejects_invalid_inputs(
        self, bad_params: dict[str, Any]
    ) -> None:
        with pytest.raises(ValueError):
            compute_swro_membrane_physics(bad_params)

    def test_non_mapping_rejected(self) -> None:
        with pytest.raises(ValueError):
            compute_swro_membrane_physics(["not", "a", "dict"])  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            optimize_swro_dispatch("bad")  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            evaluate_swro_dr_economics(123)  # type: ignore[arg-type]

    @pytest.mark.parametrize(
        "override",
        [
            {"water_demand_m3": []},
            {"water_demand_m3": "123"},
            {"water_demand_m3": [-1.0, 10.0]},
            {"water_demand_m3": [math.nan, 10.0]},
            {"water_demand_m3": [True, 10.0]},
            {"electricity_price_eur_per_kwh": [0.1]},  # mismatched length
            {"electricity_price_eur_per_kwh": [0.1, math.inf]},
            {"pv_generation_kw": [-5.0, 0.0]},
            {"dt_hours": 0.0},
            {"dt_hours": [1.0, -0.5]},
            {"grid_emission_factor_kg_co2_per_kwh": -0.1},
            {"tank_capacity_m3": 0.0},
            {"fire_reserve_m3": 600.0},  # > tank_capacity_m3 (500)
            {"initial_tank_volume_m3": 600.0},
            {"terminal_volume_min_m3": 600.0},
            {"terminal_volume_min_m3": 300.0, "terminal_volume_max_m3": 200.0},
            {"evaporation_loss_per_hour": 1.1},
            {"evaporation_loss_per_hour": -0.01},
            {"evaporation_loss_per_hour": 0.1, "retention_per_hour": 0.9},
            {"tank_inflow_efficiency": 0.0},
            {"tank_outflow_efficiency": 1.2},
            {"unserved_water_penalty_eur_per_m3": 0.0},
            {"grid_import_cap_kw": -10.0},
            {"min_train_flow_fraction": 1.5},
            {"sec_bands": []},
            {"sec_bands": "invalid"},
            {
                "sec_bands": [
                    {"capacity_m3_per_h": 100.0, "marginal_sec_kwh_per_m3": 3.0},
                    {"capacity_m3_per_h": 100.0, "marginal_sec_kwh_per_m3": 2.5},
                ]
            },
            {
                "sec_bands": [
                    {
                        "capacity_m3_per_h": 100.0,
                        "marginal_sec_kwh_per_m3": 2.5,
                        "wear_cost_eur_per_m3": 0.10,
                    },
                    {
                        "capacity_m3_per_h": 100.0,
                        "marginal_sec_kwh_per_m3": 3.0,
                        "wear_cost_eur_per_m3": 0.05,
                    },
                ]
            },
        ],
    )
    def test_dispatch_rejects_invalid_inputs(self, override: dict[str, Any]) -> None:
        base: dict[str, Any] = {
            "water_demand_m3": [50.0, 50.0],
            "electricity_price_eur_per_kwh": [0.10, 0.20],
            "tank_capacity_m3": 500.0,
        }
        base.update(override)
        with pytest.raises(ValueError):
            optimize_swro_dispatch(base)

    def test_missing_required_keys_and_infeasibility_errors(self) -> None:
        with pytest.raises(ValueError, match="water_demand_m3"):
            optimize_swro_dispatch(
                {"electricity_price_eur_per_kwh": [0.1], "tank_capacity_m3": 100.0}
            )
        with pytest.raises(ValueError, match="electricity_price_eur_per_kwh"):
            optimize_swro_dispatch(
                {"water_demand_m3": [10.0], "tank_capacity_m3": 100.0}
            )
        with pytest.raises(ValueError, match="tank_capacity_m3"):
            optimize_swro_dispatch(
                {"water_demand_m3": [10.0], "electricity_price_eur_per_kwh": [0.1]}
            )

        # Infeasible min_train_flow_fraction vs grid_import_cap_kw
        with pytest.raises(ValueError, match="Infeasible minimum train flow"):
            optimize_swro_dispatch(
                {
                    "water_demand_m3": [50.0, 50.0],
                    "electricity_price_eur_per_kwh": [0.10, 0.10],
                    "max_permeate_flow_m3_per_h": 200.0,
                    "sec_kwh_per_m3": 3.0,
                    "min_train_flow_fraction": 0.5,  # needs 300 kW
                    "grid_import_cap_kw": 100.0,  # only 100 kW available
                    "tank_capacity_m3": 500.0,
                }
            )

        # Infeasible tank overflow from forced min train flow
        with pytest.raises(ValueError, match="Infeasible tank dispatch"):
            optimize_swro_dispatch(
                {
                    "water_demand_m3": [0.0, 0.0],
                    "electricity_price_eur_per_kwh": [0.10, 0.10],
                    "max_permeate_flow_m3_per_h": 500.0,
                    "sec_kwh_per_m3": 3.0,
                    "min_train_flow_fraction": 1.0,  # forces 500 m^3/step
                    "tank_capacity_m3": 200.0,
                    "initial_tank_volume_m3": 100.0,
                }
            )

        # Infeasible terminal reserve (cannot reach 500 from 0 in 1 step with cap 100)
        with pytest.raises(ValueError, match="Infeasible tank volume constraint"):
            optimize_swro_dispatch(
                {
                    "water_demand_m3": [50.0],
                    "electricity_price_eur_per_kwh": [0.10],
                    "max_permeate_flow_m3_per_h": 100.0,
                    "sec_kwh_per_m3": 3.0,
                    "tank_capacity_m3": 500.0,
                    "initial_tank_volume_m3": 0.0,
                    "terminal_volume_min_m3": 450.0,
                }
            )

    def test_caller_immutability(self) -> None:
        phys_in: dict[str, Any] = {
            "feed_salinity_g_per_l": 35.0,
            "recovery_ratio": 0.45,
            "n_sec_bands": 3,
        }
        phys_snap = copy.deepcopy(phys_in)
        _ = compute_swro_membrane_physics(phys_in)
        assert phys_in == phys_snap

        disp_in: dict[str, Any] = {
            "water_demand_m3": [80.0, 120.0, 90.0, 110.0],
            "electricity_price_eur_per_kwh": [-0.04, 0.12, 0.25, 0.08],
            "pv_generation_kw": [0.0, 300.0, 100.0, 0.0],
            "dt_hours": [1.0, 0.5, 1.0, 1.5],
            "sec_bands": [
                {"capacity_m3_per_h": 100.0, "marginal_sec_kwh_per_m3": 2.6},
                {"capacity_m3_per_h": 100.0, "marginal_sec_kwh_per_m3": 3.1},
            ],
            "tank_capacity_m3": 1000.0,
            "fire_reserve_m3": 100.0,
            "initial_tank_volume_m3": 400.0,
            "plant_capex_eur": 2_000_000.0,
        }
        disp_snap = copy.deepcopy(disp_in)
        _ = optimize_swro_dispatch(disp_in)
        assert disp_in == disp_snap

        _ = evaluate_swro_dr_economics(disp_in)
        assert disp_in == disp_snap

    def test_ast_purity_stdlib_only_and_zero_bare_sum(self) -> None:
        mod_path = Path(swro.__file__)
        source = mod_path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(mod_path))

        allowed_imports = {
            "__future__",
            "collections.abc",
            "dataclasses",
            "heapq",
            "math",
            "typing",
        }
        forbidden_calls = {
            "sum",
            "open",
            "eval",
            "exec",
            "compile",
            "print",
            "__import__",
            "input",
        }

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name in allowed_imports, (
                        f"Disallowed import: {alias.name}"
                    )
            elif isinstance(node, ast.ImportFrom):
                assert node.module in allowed_imports, (
                    f"Disallowed from-import: {node.module}"
                )
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                assert node.func.id not in forbidden_calls, (
                    f"Forbidden call '{node.func.id}()' at line {node.lineno}"
                )


class TestRound17SwroReviewRegressions:
    """Regressions for Round 17 deep PR review findings on PR #319."""

    def test_high_intake_pressure_bounds_px_booster_and_second_law_eff(self) -> None:
        out = compute_swro_membrane_physics(
            {
                "feed_salinity_g_per_l": 1.0,
                "recovery_ratio": 0.25,
                "net_driving_pressure_nom_bar": 1.0,
                "feed_spacer_dp_nom_bar": 8.0,
                "intake_supply_pressure_bar": 10.0,
                "erd_efficiency": 0.96,
            }
        )
        hp_delta_p = max(0.0, out["feed_pressure_bar"] - 10.0)
        assert 0.0 <= out["booster_delta_p_bar"] <= hp_delta_p + 1e-12
        assert 0.0 <= out["second_law_ro_efficiency"] <= 1.0

    def test_tiny_sec_and_tiny_gamma_decoupling_no_crash(self) -> None:
        out = optimize_swro_dispatch(
            {
                "water_demand_m3": [20.0, 20.0, 20.0],
                "electricity_price_eur_per_kwh": [0.10, 0.20, 0.15],
                "pv_generation_kw": [0.0, 0.0, 0.0],
                "dt_hours": 1.0,
                "sec_bands": [
                    {"capacity_m3_per_h": 25.0, "marginal_sec_kwh_per_m3": 1e-6},
                    {"capacity_m3_per_h": 25.0, "marginal_sec_kwh_per_m3": 2.5},
                ],
                "tank_capacity_m3": 100.0,
                "initial_tank_volume_m3": 30.0,
                "retention_per_hour": 1e-20,
                "grid_import_cap_kw": 50.0,
            }
        )
        assert math.isfinite(out["total_cost_eur"])
        assert all(0.0 <= v <= 100.0 + 1e-9 for v in out["tank_volume_m3"])

    def test_negative_price_uses_physical_sec_for_grid_cap_and_energy(self) -> None:
        scenario: dict[str, Any] = {
            "water_demand_m3": [50.0, 50.0],
            "electricity_price_eur_per_kwh": [-0.10, 0.20],
            "pv_generation_kw": [0.0, 0.0],
            "dt_hours": 1.0,
            "sec_bands": [
                {"capacity_m3_per_h": 50.0, "marginal_sec_kwh_per_m3": 2.0},
                {"capacity_m3_per_h": 50.0, "marginal_sec_kwh_per_m3": 4.0},
            ],
            "tank_capacity_m3": 200.0,
            "initial_tank_volume_m3": 50.0,
            "terminal_volume_min_m3": 50.0,
            "grid_import_cap_kw": 200.0,
        }
        lp = _solve_reference_lp(scenario)
        assert lp["success"]
        eval_out = evaluate_swro_dr_economics(scenario)
        dp = eval_out["dispatch"]
        assert abs(dp["total_cost_eur"] - lp["fun"]) < 1e-9
        # Physical grid power at step 0 cannot exceed grid_import_cap_kw (200 kW):
        # 50 m3 * 2.0 + 25 m3 * 4.0 = 200 kWh (75 m3 total), NOT 100 m3 * 2.0!
        assert dp["grid_power_kw"][0] <= 200.0 + 1e-9
        assert dp["permeate_production_m3"][0] == pytest.approx(75.0, abs=1e-6)
        assert dp["electricity_kwh"][0] == pytest.approx(200.0, abs=1e-6)
        assert eval_out["economics"]["optimized_total_cost_eur"] <= (
            eval_out["economics"]["baseline_total_cost_eur"] + 1e-9
        )


_FLAT_EVAP_HALF: dict[str, Any] = {
    "max_permeate_flow_m3_per_h": 60.0,
    "sec_kwh_per_m3": 3.0,
    "tank_capacity_m3": 500.0,
    "evaporation_loss_per_hour": 0.5,
    "min_train_flow_fraction": 0.2,
}


class TestSmallGammaTubePrecision:
    """Chained small retention (gamma = 0.5**24 or 0.001) must not corrupt the tube.

    Dividing absolute tube volumes by gamma amplified rounding by 1/gamma per step and
    pushed the reconstruction onto infeasible volumes (spurious unserved water).
    """

    @pytest.mark.parametrize(
        "scenario",
        [
            pytest.param(
                {
                    **_FLAT_EVAP_HALF,
                    "water_demand_m3": [0.0, 9.8, 22.1],
                    "electricity_price_eur_per_kwh": [0.1] * 3,
                    "dt_hours": [24.0] * 3,
                    "initial_tank_volume_m3": 0.0,
                    "terminal_volume_min_m3": 10.0,
                },
                id="R1-three-daily-steps",
            ),
            pytest.param(
                {
                    **_FLAT_EVAP_HALF,
                    "water_demand_m3": [0.0, 56.3, 35.4, 0.0, 33.4],
                    "electricity_price_eur_per_kwh": [0.1] * 5,
                    "dt_hours": [24.0, 1.0, 24.0, 24.0, 24.0],
                    "initial_tank_volume_m3": 0.0,
                    "terminal_volume_min_m3": 0.0,
                },
                id="R2-mixed-dt",
            ),
            pytest.param(
                {
                    "water_demand_m3": [
                        0.0,
                        65.90697233876396,
                        52.84663500449095,
                        29.030912096054806,
                        29.85542435385927,
                        0.0,
                        47.40092842059041,
                        0.0,
                    ],
                    "electricity_price_eur_per_kwh": [
                        0.0,
                        -0.09971948849353302,
                        -0.05,
                        -0.10398580456758047,
                        -0.0957110465673051,
                        -0.05,
                        -0.05,
                        -0.05,
                    ],
                    "tank_capacity_m3": 100.0,
                    "dt_hours": 1.0,
                    "max_permeate_flow_m3_per_h": 100.0,
                    "sec_kwh_per_m3": 4.5,
                    "initial_tank_volume_m3": 68.83348623603625,
                    "terminal_volume_min_m3": 39.112185202195874,
                    "evaporation_loss_per_hour": 0.999,
                    "tank_inflow_efficiency": 0.9643221683073575,
                },
                id="R3-hourly-evap-0.999",
            ),
            pytest.param(
                {
                    **_FLAT_EVAP_HALF,
                    "water_demand_m3": [0.0, 0.0, 3.6, 0.0],
                    "electricity_price_eur_per_kwh": [-0.05, 0.0, 0.1, -0.05],
                    "dt_hours": [24.0, 24.0, 24.0, 1.0],
                    "initial_tank_volume_m3": 0.0,
                    "terminal_volume_min_m3": 10.0,
                },
                id="R4-forced-upper-bound-before-tiny-gammas",
            ),
        ],
    )
    def test_dispatch_matches_lp_and_never_worse_than_baseline(
        self, scenario: dict[str, Any]
    ) -> None:
        lp = _solve_reference_lp(scenario)
        assert lp["success"]
        eval_out = evaluate_swro_dr_economics(scenario)
        dp = eval_out["dispatch"]
        tol = 1e-7 * max(1.0, abs(lp["fun"]))
        assert dp["total_cost_eur"] == pytest.approx(lp["fun"], abs=tol)
        # The baseline is a feasible schedule, so the optimum can never cost more.
        assert dp["total_cost_eur"] <= eval_out["baseline"]["total_cost_eur"] + tol
        # Every scenario has enough capacity to serve all demand at a lower cost.
        assert math.fsum(dp["unserved_water_m3"]) == pytest.approx(0.0, abs=1e-9)
        _assert_dispatch_invariants(scenario, dp, tol=1e-7)


class TestMembranePhysicsSecConvexity:
    """The PX booster kink makes raw band SEC dip; bands must follow the convex envelope."""

    _MP: dict[str, Any] = {
        "feed_salinity_g_per_l": 1.0,
        "recovery_ratio": 0.25,
        "net_driving_pressure_nom_bar": 8.0,
        "fouling_resistance_factor": 0.0,
        "feed_spacer_dp_nom_bar": 1.5,
        "intake_supply_pressure_bar": 8.0,
        "erd_efficiency": 0.9,
        "concentration_polarization_factor": 1.5,
        "n_sec_bands": 10,
        "max_load_fraction": 1.2,
    }

    def test_band_sec_non_decreasing_and_envelope_below_load_points(self) -> None:
        bands = compute_swro_membrane_physics(self._MP)["sec_bands"]
        secs = [b["marginal_sec_kwh_per_m3"] for b in bands]
        assert all(s1 >= s0 for s0, s1 in zip(secs, secs[1:]))
        for b in bands:
            frac = self._MP["max_load_fraction"] * (b["band_index"] + 1) / 10
            point = compute_swro_membrane_physics({**self._MP, "load_fraction": frac})
            # Envelope power is a time-share of load points: never above any of them.
            assert b["cumulative_power_kw"] <= point["electrical_power_kw"] + 1e-9
        full = compute_swro_membrane_physics(
            {**self._MP, "load_fraction": self._MP["max_load_fraction"]}
        )
        assert bands[-1]["cumulative_power_kw"] == pytest.approx(
            full["electrical_power_kw"], rel=1e-12
        )

    def test_single_step_without_flexibility_fabricates_no_savings(self) -> None:
        scenario: dict[str, Any] = {
            "water_demand_m3": [390.0],
            "electricity_price_eur_per_kwh": [0.2],
            "membrane_physics": self._MP,
            "tank_capacity_m3": 1000.0,
            "initial_tank_volume_m3": 100.0,
            "terminal_volume_min_m3": 100.0,
            "chemical_membrane_vom_eur_per_m3": 0.0,
        }
        eval_out = evaluate_swro_dr_economics(scenario)
        dp, base = eval_out["dispatch"], eval_out["baseline"]
        # T=1 and terminal == initial: production is fixed, so the plants must match.
        assert dp["plant_power_kw"][0] == pytest.approx(
            base["plant_power_kw"][0], rel=1e-12
        )
        assert eval_out["economics"]["total_cost_savings_eur"] == pytest.approx(
            0.0, abs=1e-9
        )
        band_q = dp["band_production_m3"][0]
        first_empty = next(i for i, q in enumerate(band_q) if q <= 1e-12)
        assert all(q <= 1e-12 for q in band_q[first_empty:])
