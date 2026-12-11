"""Tests for airport eGSE & electric aircraft turnaround microgrid flexibility engine."""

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

from app.services.calculations.airport_egse_microgrid import (
    calculate_turnaround_apron_loads,
    optimize_airport_bess_dispatch,
    schedule_egse_and_aircraft_charging,
    simulate_airport_egse_microgrid,
)

# ---------------------------------------------------------------------------
# Independent dense scipy.optimize.linprog (HiGHS) reference solver
# ---------------------------------------------------------------------------


def _solve_bess_reference_lp(params: dict[str, Any]) -> dict[str, Any]:
    """Build and solve an independent dense LP via scipy.optimize.linprog (HiGHS).

    Variable layout (length 5*T + 2):
        0 .. T-1          : p_c[t]    in [0, p_charge_max_kw]
        T .. 2T-1         : p_d[t]    in [0, p_discharge_max_kw]
        2T .. 3T-1        : g_imp[t]  in [0, feeder_imp[t]]
        3T .. 4T-1        : g_exp[t]  in [0, feeder_exp[t]]
        4T .. 5T          : E[0..T]   in [E_min, E_max] (with E[0]=E_init, E[T] in [E_t_min, E_t_max])
        5T + 1            : P_peak    in [existing_peak_kw, inf)
    """
    net_load: list[float] = [float(x) for x in params["net_load_kw"]]
    t_len = len(net_load)
    imp_p: list[float] = [float(x) for x in params["import_prices_eur_per_kwh"]]
    if params.get("export_prices_eur_per_kwh") is not None:
        exp_p: list[float] = [float(x) for x in params["export_prices_eur_per_kwh"]]
    else:
        ratio = float(params.get("export_price_ratio", 0.85))
        exp_p = [min(p, p * ratio) for p in imp_p]

    dt_raw = params.get("dt_hours", 1.0)
    dt_list: list[float] = (
        [float(x) for x in dt_raw]
        if isinstance(dt_raw, list)
        else [float(dt_raw)] * t_len
    )

    cap = float(params.get("capacity_kwh", 0.0))
    p_c_max = float(params.get("p_charge_max_kw", 0.0))
    p_d_max = float(params.get("p_discharge_max_kw", 0.0))
    soc_min = float(params.get("soc_min", 0.10))
    soc_max = float(params.get("soc_max", 0.95))
    em_res = float(params.get("emergency_reserve_soc", 0.0))
    eff_soc_min = max(soc_min, em_res)
    soc_init = float(params.get("soc_init", max(0.5, eff_soc_min)))
    soc_t_min = float(
        eff_soc_min
        if params.get("soc_terminal_min") is None
        else params["soc_terminal_min"]
    )
    soc_t_max = float(
        soc_max
        if params.get("soc_terminal_max") is None
        else params["soc_terminal_max"]
    )
    eta_c = float(params.get("eta_charge", 0.95))
    eta_d = float(params.get("eta_discharge", 0.95))
    self_dis = float(params.get("self_discharge_per_hour", 0.0))
    deg_default = float(params.get("degradation_eur_per_kwh", 0.0))
    deg_c = float(
        deg_default
        if params.get("charge_degradation_eur_per_kwh") is None
        else params["charge_degradation_eur_per_kwh"]
    )
    deg_d = float(
        deg_default
        if params.get("discharge_degradation_eur_per_kwh") is None
        else params["discharge_degradation_eur_per_kwh"]
    )
    peak_charge = float(params.get("peak_demand_charge_eur_per_kw", 0.0))
    existing_peak = float(params.get("existing_peak_kw", 0.0))

    f_imp_raw = params.get("feeder_import_limit_kw")
    f_imp: list[float | None] = (
        [None] * t_len
        if f_imp_raw is None
        else (
            [float(x) for x in f_imp_raw]
            if isinstance(f_imp_raw, list)
            else [float(f_imp_raw)] * t_len
        )
    )
    f_exp_raw = params.get("feeder_export_limit_kw")
    f_exp: list[float | None] = (
        [None] * t_len
        if f_exp_raw is None
        else (
            [float(x) for x in f_exp_raw]
            if isinstance(f_exp_raw, list)
            else [float(f_exp_raw)] * t_len
        )
    )

    n_vars = 5 * t_len + 2
    idx_pc = 0
    idx_pd = t_len
    idx_gimp = 2 * t_len
    idx_gexp = 3 * t_len
    idx_e = 4 * t_len
    idx_peak = 5 * t_len + 1

    c = np.zeros(n_vars, dtype=np.float64)
    for t in range(t_len):
        c[idx_pc + t] = deg_c * dt_list[t]
        c[idx_pd + t] = deg_d * dt_list[t]
        c[idx_gimp + t] = imp_p[t] * dt_list[t]
        c[idx_gexp + t] = -exp_p[t] * dt_list[t]
    c[idx_peak] = peak_charge

    bounds: list[tuple[float | None, float | None]] = [(0.0, None)] * n_vars
    for t in range(t_len):
        bounds[idx_pc + t] = (0.0, p_c_max)
        bounds[idx_pd + t] = (0.0, p_d_max)
        bounds[idx_gimp + t] = (0.0, f_imp[t])
        bounds[idx_gexp + t] = (0.0, f_exp[t])
    e_min = eff_soc_min * cap
    e_max = soc_max * cap
    bounds[idx_e] = (soc_init * cap, soc_init * cap)
    for t in range(1, t_len):
        bounds[idx_e + t] = (e_min, e_max)
    bounds[idx_e + t_len] = (soc_t_min * cap, soc_t_max * cap)
    bounds[idx_peak] = (existing_peak, None)

    # Equality constraints:
    # 1) Power balance: g_imp[t] - g_exp[t] - p_c[t] + p_d[t] = net_load[t]
    # 2) SoC dynamics: E[t+1] - gamma_t * E[t] - eta_c * dt * p_c[t] + (dt / eta_d) * p_d[t] = 0
    a_eq = np.zeros((2 * t_len, n_vars), dtype=np.float64)
    b_eq = np.zeros(2 * t_len, dtype=np.float64)
    for t in range(t_len):
        a_eq[t, idx_gimp + t] = 1.0
        a_eq[t, idx_gexp + t] = -1.0
        a_eq[t, idx_pc + t] = -1.0
        a_eq[t, idx_pd + t] = 1.0
        b_eq[t] = net_load[t]

        gamma_t = (1.0 - self_dis) ** dt_list[t]
        row = t_len + t
        a_eq[row, idx_e + t + 1] = 1.0
        a_eq[row, idx_e + t] = -gamma_t
        a_eq[row, idx_pc + t] = -eta_c * dt_list[t]
        a_eq[row, idx_pd + t] = dt_list[t] / eta_d
        b_eq[row] = 0.0

    # Inequality constraints: g_imp[t] - P_peak <= 0
    a_ub = np.zeros((t_len, n_vars), dtype=np.float64)
    b_ub = np.zeros(t_len, dtype=np.float64)
    for t in range(t_len):
        a_ub[t, idx_gimp + t] = 1.0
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
            "ipm_optimality_tolerance": 1e-12,
        },
    )
    return {
        "success": bool(res.success),
        "total_cost_eur": float(res.fun) if res.success else math.inf,
        "x": res.x,
    }


# ---------------------------------------------------------------------------
# 1. Exact BESS Slope Trick DP vs dense scipy.optimize.linprog (>= 60 trials)
# ---------------------------------------------------------------------------


def test_bess_slope_trick_matches_linprog_across_80_randomized_trials() -> None:
    """Cross-check exact O(T log T) Slope Trick DP against dense HiGHS LP to < 1e-9 EUR."""
    rng = random.Random(295_2026)
    verified_trials = 0
    attempts = 0

    while verified_trials < 80:
        attempts += 1
        assert attempts < 400, "Too many infeasible random LP instances generated"

        t_len = rng.choice([6, 12, 24, 36, 48])
        # Variable dt_hours on half the trials, uniform (0.25, 0.5, 1.0) on the rest
        if verified_trials % 2 == 0:
            dt_hours: float | list[float] = [
                rng.choice([0.25, 0.5, 0.75, 1.0, 1.5]) for _ in range(t_len)
            ]
        else:
            dt_hours = rng.choice([0.25, 0.5, 1.0])

        # Include negative EPEX prices on >= 50% of trials (including deeply negative)
        include_negative = verified_trials % 2 == 0
        import_prices: list[float] = []
        export_prices: list[float] = []
        for _ in range(t_len):
            if include_negative and rng.random() < 0.35:
                p_imp = rng.uniform(-0.35, -0.01)
            else:
                p_imp = rng.uniform(0.0, 0.45)
            spread = rng.uniform(0.0, 0.08)
            import_prices.append(round(p_imp, 4))
            export_prices.append(round(p_imp - spread, 4))

        net_load = [round(rng.uniform(-180.0, 320.0), 3) for _ in range(t_len)]
        cap = rng.uniform(120.0, 1200.0)
        p_c = rng.uniform(40.0, 260.0)
        p_d = rng.uniform(40.0, 260.0)
        soc_min = rng.uniform(0.05, 0.20)
        em_res = rng.uniform(0.0, 0.30)
        eff_min = max(soc_min, em_res)
        soc_max = rng.uniform(max(eff_min + 0.25, 0.75), 0.98)
        soc_init = rng.uniform(eff_min, soc_max)

        # Vary terminal SoC modes: free, lower-bounded, range, or tight equality
        term_mode = verified_trials % 4
        soc_t_min: float | None
        soc_t_max: float | None
        if term_mode == 0:
            soc_t_min = None
            soc_t_max = None
        elif term_mode == 1:
            soc_t_min = rng.uniform(eff_min, soc_max)
            soc_t_max = None
        elif term_mode == 2:
            a = rng.uniform(eff_min, soc_max)
            b = rng.uniform(eff_min, soc_max)
            soc_t_min, soc_t_max = (a, b) if a <= b else (b, a)
        else:
            target = rng.uniform(eff_min, soc_max)
            soc_t_min = target
            soc_t_max = target

        eta_c = rng.choice([0.85, 0.91, 0.96, 1.0])
        eta_d = rng.choice([0.84, 0.92, 0.97, 1.0])
        self_dis = rng.choice([0.0, 0.0005, 0.005, 0.025])
        deg_c = rng.choice([0.0, 0.005, 0.025])
        deg_d = rng.choice([0.0, 0.008, 0.03])
        peak_charge = rng.choice([0.0, 2.5, 8.0, 18.0])
        existing_peak = rng.choice([0.0, 60.0]) if peak_charge > 0.0 else 0.0

        # Optional tight feeder limits (scalar or time-varying)
        f_imp: float | list[float] | None = None
        f_exp: float | list[float] | None = None
        if verified_trials % 3 == 0:
            max_pos = max(max(net_load), 50.0)
            f_imp = round(max_pos + rng.uniform(-0.3 * p_d, 80.0), 3)
            if f_imp < 10.0:
                f_imp = max_pos + 20.0
        elif verified_trials % 3 == 1:
            f_imp = [
                round(max(0.0, nl) + rng.uniform(0.1 * p_d, 150.0), 3)
                for nl in net_load
            ]
        if verified_trials % 5 == 0:
            max_neg = max(max(-x for x in net_load), 20.0)
            f_exp = round(max_neg + rng.uniform(0.0, 60.0), 3)

        params: dict[str, Any] = {
            "net_load_kw": net_load,
            "import_prices_eur_per_kwh": import_prices,
            "export_prices_eur_per_kwh": export_prices,
            "dt_hours": dt_hours,
            "capacity_kwh": cap,
            "p_charge_max_kw": p_c,
            "p_discharge_max_kw": p_d,
            "soc_init": soc_init,
            "soc_min": soc_min,
            "soc_max": soc_max,
            "emergency_reserve_soc": em_res,
            "soc_terminal_min": soc_t_min,
            "soc_terminal_max": soc_t_max,
            "eta_charge": eta_c,
            "eta_discharge": eta_d,
            "self_discharge_per_hour": self_dis,
            "charge_degradation_eur_per_kwh": deg_c,
            "discharge_degradation_eur_per_kwh": deg_d,
            "feeder_import_limit_kw": f_imp,
            "feeder_export_limit_kw": f_exp,
            "peak_demand_charge_eur_per_kw": peak_charge,
            "existing_peak_kw": existing_peak,
        }

        lp_ref = _solve_bess_reference_lp(params)
        if not lp_ref["success"]:
            with pytest.raises(ValueError, match="infeasible"):
                optimize_airport_bess_dispatch(params)
            continue

        dp_res = optimize_airport_bess_dispatch(params)
        diff = abs(dp_res["total_cost_eur"] - lp_ref["total_cost_eur"])
        assert diff < 1e-9, (
            f"Trial {verified_trials}: DP={dp_res['total_cost_eur']:.12f} vs "
            f"LP={lp_ref['total_cost_eur']:.12f} (diff={diff:.3e} EUR)"
        )

        # Verify physical conservation & bounds on every step
        dt_vec = dt_hours if isinstance(dt_hours, list) else [dt_hours] * t_len
        e_traj: list[float] = dp_res["energy_kwh_trajectory"]
        soc_traj: list[float] = dp_res["soc_trajectory"]
        pc_vec: list[float] = dp_res["bess_charge_kw"]
        pd_vec: list[float] = dp_res["bess_discharge_kw"]
        gimp_vec: list[float] = dp_res["grid_import_kw"]
        gexp_vec: list[float] = dp_res["grid_export_kw"]

        assert len(e_traj) == t_len + 1
        assert abs(soc_traj[0] - soc_init) < 1e-12
        for t in range(t_len):
            gamma_t = (1.0 - self_dis) ** dt_vec[t]
            e_expected = (
                gamma_t * e_traj[t]
                + (eta_c * pc_vec[t] - pd_vec[t] / eta_d) * dt_vec[t]
            )
            assert abs(e_traj[t + 1] - e_expected) < 1e-8
            assert (
                abs((gimp_vec[t] - gexp_vec[t]) - (net_load[t] + pc_vec[t] - pd_vec[t]))
                < 1e-9
            )
            assert -1e-9 <= pc_vec[t] <= p_c + 1e-9
            assert -1e-9 <= pd_vec[t] <= p_d + 1e-9
            assert eff_min - 1e-9 <= soc_traj[t + 1] <= soc_max + 1e-9
        if soc_t_min is not None:
            assert soc_traj[-1] >= soc_t_min - 1e-9
        if soc_t_max is not None:
            assert soc_traj[-1] <= soc_t_max + 1e-9

        verified_trials += 1

    assert verified_trials == 80


def test_bess_renormalization_under_heavy_self_discharge_matches_linprog() -> None:
    """High self-discharge over long horizon triggers renormalization with < 1e-9 EUR error."""
    t_len = 240
    rng = random.Random(77)
    params: dict[str, Any] = {
        "net_load_kw": [rng.uniform(-50.0, 200.0) for _ in range(t_len)],
        "import_prices_eur_per_kwh": [rng.uniform(-0.10, 0.35) for _ in range(t_len)],
        "export_price_ratio": 0.8,
        "dt_hours": 1.0,
        "capacity_kwh": 500.0,
        "p_charge_max_kw": 150.0,
        "p_discharge_max_kw": 150.0,
        "soc_init": 0.5,
        "soc_min": 0.15,
        "soc_max": 0.90,
        "soc_terminal_min": 0.5,
        "soc_terminal_max": 0.6,
        "eta_charge": 0.92,
        "eta_discharge": 0.93,
        # (1 - 0.12)^240 ~= 1.6e-14 -> triggers periodic renormalization (>= 2 times)
        "self_discharge_per_hour": 0.12,
        "degradation_eur_per_kwh": 0.015,
        "peak_demand_charge_eur_per_kw": 6.0,
    }
    lp_ref = _solve_bess_reference_lp(params)
    assert lp_ref["success"]
    dp_res = optimize_airport_bess_dispatch(params)
    assert dp_res["renormalization_count"] >= 2
    assert abs(dp_res["total_cost_eur"] - lp_ref["total_cost_eur"]) < 1e-9


def test_bess_zero_capacity_and_peak_boundary_cases() -> None:
    """Zero-capacity BESS and minimum-peak-optimal edge cases match exact math."""
    params_zero: dict[str, Any] = {
        "net_load_kw": [100.0, -40.0, 250.0, 80.0],
        "import_prices_eur_per_kwh": [0.20, 0.10, 0.30, 0.15],
        "export_prices_eur_per_kwh": [0.15, 0.08, 0.25, 0.12],
        "capacity_kwh": 0.0,
        "p_charge_max_kw": 0.0,
        "p_discharge_max_kw": 0.0,
        "peak_demand_charge_eur_per_kw": 10.0,
    }
    res = optimize_airport_bess_dispatch(params_zero)
    expected_energy = 100.0 * 0.20 - 40.0 * 0.08 + 250.0 * 0.30 + 80.0 * 0.15
    expected_total = expected_energy + 10.0 * 250.0
    assert abs(res["total_cost_eur"] - expected_total) < 1e-12
    assert res["equivalent_full_cycles"] == 0.0

    # High peak demand charge forces peak right to M_min boundary
    params_mmin: dict[str, Any] = {
        "net_load_kw": [50.0, 50.0, 500.0, 50.0, 50.0, 50.0],
        "import_prices_eur_per_kwh": [0.20, 0.20, 0.20, 0.20, 0.20, 0.20],
        "capacity_kwh": 400.0,
        "p_charge_max_kw": 150.0,
        "p_discharge_max_kw": 250.0,
        "soc_init": 0.8,
        "soc_min": 0.1,
        "soc_max": 0.95,
        "eta_charge": 0.95,
        "eta_discharge": 0.95,
        "peak_demand_charge_eur_per_kw": 50.0,
    }
    lp_ref = _solve_bess_reference_lp(params_mmin)
    dp_res = optimize_airport_bess_dispatch(params_mmin)
    assert lp_ref["success"]
    assert abs(dp_res["total_cost_eur"] - lp_ref["total_cost_eur"]) < 1e-9
    assert abs(dp_res["peak_import_kw"] - 250.0) < 1e-6


# ---------------------------------------------------------------------------
# 2. Turnaround Apron Loads (400 Hz GPU, ambient-temp PCA, APU CO2)
# ---------------------------------------------------------------------------


def test_turnaround_apron_loads_gpu_pca_and_apu_emissions() -> None:
    """Verify GPU, cold/mild/hot PCA behavior, cap saturation, and APU CO2 displacement."""
    # 6 hourly steps: freezing (-10C), cold (6C), deadband (19C), warm (28C), extreme heat (45C), mild (18C)
    ambient = [-10.0, 6.0, 19.0, 28.0, 45.0, 18.0]
    res = calculate_turnaround_apron_loads(
        {
            "ambient_temp_c": ambient,
            "dt_hours": 1.0,
            "turnarounds": [
                {
                    "flight_id": "KL101",
                    "aircraft_class": "narrow_body",
                    "t_arr": 0,
                    "t_dep": 5,
                },
                {
                    "flight_id": "KL202",
                    "aircraft_class": "wide_body",
                    "t_arr": 2,
                    "t_dep": 4,
                    "pca_enabled": False,
                },
                {
                    "flight_id": "ES301",
                    "aircraft_class": "regional_electric",
                    "t_arr": 1,
                    "t_dep": 4,
                    "energy_kwh": 300.0,
                    "p_max_kw": 200.0,
                    "charge_efficiency": 0.95,
                },
            ],
        }
    )

    # Check narrow-body PCA in deadband (t=2, 19C -> vent only = 8 kW) vs cold (t=0, -10C) vs hot (t=4, 45C)
    # At t=0 only KL101 is active: vent=8 + (16 - (-10))*3.5/2.5 = 8 + 36.4 = 44.4 kW
    assert res["gpu_kw"][0] == pytest.approx(45.0, rel=1e-12)
    assert res["pca_kw"][0] == pytest.approx(44.4, rel=1e-12)
    # At t=4 only KL101 is active: vent=8 + (45 - 22)*4.5/3.0 = 8 + 34.5 = 42.5 kW
    assert res["pca_kw"][4] == pytest.approx(42.5, rel=1e-12)
    # At t=2 KL101 (45), KL202 (90, pca disabled), ES301 (12): GPU = 147 kW
    assert res["gpu_kw"][2] == pytest.approx(147.0, rel=1e-12)
    assert res["active_aircraft_count"] == [1, 2, 3, 3, 1, 0]

    # Displaced APU Jet-A1: KL101 (5h * 110 kg/h) + KL202 (2h * 220 kg/h) + ES301 (0) = 990 kg
    assert res["avoided_apu_jet_fuel_kg"] == pytest.approx(990.0, rel=1e-12)
    assert res["avoided_apu_co2_kg"] == pytest.approx(990.0 * 3.16, rel=1e-12)
    assert len(res["aircraft_charging_sessions"]) == 1
    assert res["aircraft_charging_sessions"][0]["session_id"] == "ES301"


# ---------------------------------------------------------------------------
# 3. eGSE Fleet Smart Charging, Peak Shaving, V2G & Unserved Energy Tracking
# ---------------------------------------------------------------------------


def test_egse_and_aircraft_smart_charging_reduces_cost_and_peak() -> None:
    """Coordinated eGSE + electric aircraft charging beats uncoordinated ASAP plug-and-charge."""
    # Morning peak prices (t=0..2 expensive, t=3..5 cheap)
    prices = [0.40, 0.38, 0.35, 0.08, 0.06, 0.07, 0.12, 0.25]
    sched = schedule_egse_and_aircraft_charging(
        {
            "import_prices_eur_per_kwh": prices,
            "base_net_load_kw": [120.0, 140.0, 110.0, 60.0, 50.0, 55.0, 80.0, 90.0],
            "peak_demand_charge_eur_per_kw": 12.0,
            "aircraft_charging_sessions": [
                {
                    "session_id": "ES30-A",
                    "t_arr": 0,
                    "t_dep": 6,
                    "energy_kwh": 320.0,
                    "p_max_kw": 250.0,
                    "charge_efficiency": 0.95,
                }
            ],
            "egse_sessions": [
                {
                    "session_id": "TUG-1",
                    "equipment_type": "pushback_tug",
                    "t_arr": 0,
                    "t_dep": 7,
                    "battery_capacity_kwh": 160.0,
                    "soc_init": 0.25,
                    "soc_target": 0.85,
                    "p_charge_max_kw": 80.0,
                },
                {
                    "session_id": "TRACTOR-1",
                    "equipment_type": "baggage_tractor",
                    "t_arr": 0,
                    "t_dep": 6,
                    "battery_capacity_kwh": 80.0,
                    "soc_init": 0.30,
                    "soc_target": 0.90,
                    "p_charge_max_kw": 40.0,
                },
                {
                    "session_id": "BELT-V2G",
                    "equipment_type": "belt_loader",
                    "t_arr": 0,
                    "t_dep": 8,
                    "battery_capacity_kwh": 100.0,
                    "soc_init": 0.70,
                    "soc_target": 0.80,
                    "soc_min": 0.20,
                    "soc_max": 0.95,
                    "p_charge_max_kw": 40.0,
                    "p_discharge_max_kw": 40.0,
                    "v2g_enabled": True,
                    "degradation_eur_per_kwh": 0.01,
                },
            ],
        }
    )

    assert sched["unserved_turnaround_energy_kwh"] == 0.0
    assert sched["unserved_aircraft_energy_kwh"] == 0.0
    assert sched["unserved_egse_energy_kwh"] == 0.0
    assert sched["avoided_diesel_gse_liters"] > 0.0
    assert 0.0 < sched["overall_charger_utilization_pct"] <= 100.0

    base_peak = max(sched["baseline_total_net_load_kw"])
    flex_peak = max(sched["flexible_total_net_load_kw"])
    assert flex_peak < base_peak

    # V2G belt loader should discharge during high-price early slots and recharge in cheap slots
    v2g_entries = [s for s in sched["sessions"] if s["v2g_enabled"]]
    assert len(v2g_entries) == 1
    assert max(v2g_entries[0]["discharge_kw"]) > 0.0


def test_egse_tight_feeder_edf_and_unserved_energy_tracking() -> None:
    """Verify EDF feasibility under tight feeder caps and exact unserved tracking when allowed."""
    # Tight feeder cap forces staggered charging; feasible via EDF
    sched_ok = schedule_egse_and_aircraft_charging(
        {
            "import_prices_eur_per_kwh": [0.20, 0.20, 0.20, 0.20],
            "base_net_load_kw": [0.0, 0.0, 0.0, 0.0],
            "feeder_import_limit_kw": 50.0,
            "egse_sessions": [
                {
                    "session_id": "E1",
                    "equipment_type": "catering_truck",
                    "t_arr": 0,
                    "t_dep": 2,
                    "battery_capacity_kwh": 100.0,
                    "soc_init": 0.0,
                    "soc_target": 0.46,  # 46 kWh batt -> 50 kWh AC at 0.92 eff
                    "p_charge_max_kw": 50.0,
                    "charge_efficiency": 0.92,
                },
                {
                    "session_id": "E2",
                    "equipment_type": "baggage_tractor",
                    "t_arr": 0,
                    "t_dep": 4,
                    "battery_capacity_kwh": 100.0,
                    "soc_init": 0.0,
                    "soc_target": 0.92,  # 92 kWh batt -> 100 kWh AC at 0.92 eff
                    "p_charge_max_kw": 50.0,
                    "charge_efficiency": 0.92,
                },
            ],
        }
    )
    assert sched_ok["unserved_turnaround_energy_kwh"] == 0.0
    assert max(sched_ok["flexible_total_net_load_kw"]) <= 50.0 + 1e-9

    # Deliberately impossible deadline with allow_unserved_energy=True tracks exact shortfall
    sched_unserved = schedule_egse_and_aircraft_charging(
        {
            "import_prices_eur_per_kwh": [0.20, 0.20],
            "allow_unserved_energy": True,
            "aircraft_charging_sessions": [
                {
                    "session_id": "AC-SHORT",
                    "t_arr": 0,
                    "t_dep": 1,
                    "energy_kwh": 200.0,
                    "p_max_kw": 100.0,
                    "charge_efficiency": 0.95,
                }
            ],
        }
    )
    # Max deliverable in 1h = 100 * 0.95 = 95 kWh -> unserved = 105 kWh
    assert sched_unserved["unserved_aircraft_energy_kwh"] == pytest.approx(
        105.0, abs=1e-9
    )
    assert sched_unserved["unserved_turnaround_energy_kwh"] == pytest.approx(
        105.0, abs=1e-9
    )


# ---------------------------------------------------------------------------
# 4. Full End-to-End Microgrid Simulation & Strict Baseline Feasibility
# ---------------------------------------------------------------------------


def test_full_microgrid_simulation_peak_shaving_and_emissions() -> None:
    """Full 24h regional airport simulation with PV canopy, BESS, eGSE, and flight banks."""
    horizon = 24
    # Realistic Dutch regional airport (e.g. Eindhoven) day profile
    prices = [
        0.09,
        0.08,
        0.07,
        0.07,
        0.08,
        0.11,
        0.18,
        0.26,
        0.31,
        0.24,
        0.15,
        0.05,
        -0.04,
        -0.06,
        -0.02,
        0.08,
        0.22,
        0.34,
        0.38,
        0.32,
        0.24,
        0.18,
        0.14,
        0.10,
    ]
    pv_kw = [
        0.0,
        0.0,
        0.0,
        0.0,
        0.0,
        0.0,
        20.0,
        90.0,
        180.0,
        280.0,
        360.0,
        420.0,
        450.0,
        430.0,
        380.0,
        290.0,
        180.0,
        80.0,
        15.0,
        0.0,
        0.0,
        0.0,
        0.0,
        0.0,
    ]
    ambient_c = [
        9.0,
        8.5,
        8.0,
        8.0,
        8.5,
        10.0,
        12.0,
        15.0,
        18.0,
        21.0,
        24.0,
        27.0,
        29.0,
        30.0,
        30.5,
        29.0,
        27.0,
        24.0,
        21.0,
        18.0,
        16.0,
        14.0,
        12.0,
        10.5,
    ]

    result = simulate_airport_egse_microgrid(
        {
            "import_prices_eur_per_kwh": prices,
            "pv_generation_kw": pv_kw,
            "ambient_temp_c": ambient_c,
            "terminal_base_load_kw": 120.0,
            "peak_demand_charge_eur_per_kw": 14.0,
            "feeder_import_limit_kw": 900.0,
            "feeder_export_limit_kw": 400.0,
            "turnarounds": [
                {
                    "flight_id": "HV101",
                    "aircraft_class": "narrow_body",
                    "t_arr": 6,
                    "t_dep": 8,
                },
                {
                    "flight_id": "HV102",
                    "aircraft_class": "narrow_body",
                    "t_arr": 7,
                    "t_dep": 9,
                },
                {
                    "flight_id": "KL801",
                    "aircraft_class": "wide_body",
                    "t_arr": 11,
                    "t_dep": 14,
                },
                {
                    "flight_id": "ES30-1",
                    "aircraft_class": "regional_electric",
                    "t_arr": 7,
                    "t_dep": 11,
                    "energy_kwh": 450.0,
                    "p_max_kw": 350.0,
                },
                {
                    "flight_id": "ES30-2",
                    "aircraft_class": "regional_electric",
                    "t_arr": 16,
                    "t_dep": 20,
                    "energy_kwh": 420.0,
                    "p_max_kw": 350.0,
                },
                {
                    "flight_id": "HV205",
                    "aircraft_class": "narrow_body",
                    "t_arr": 17,
                    "t_dep": 19,
                },
            ],
            "egse_sessions": [
                {
                    "session_id": "TUG-01",
                    "equipment_type": "pushback_tug",
                    "t_arr": 8,
                    "t_dep": 15,
                    "battery_capacity_kwh": 180.0,
                    "soc_init": 0.25,
                    "soc_target": 0.90,
                    "p_charge_max_kw": 90.0,
                },
                {
                    "session_id": "BAG-01",
                    "equipment_type": "baggage_tractor",
                    "t_arr": 17,
                    "t_dep": 23,
                    "battery_capacity_kwh": 90.0,
                    "soc_init": 0.20,
                    "soc_target": 0.90,
                    "p_charge_max_kw": 45.0,
                },
                {
                    "session_id": "CAT-01",
                    "equipment_type": "catering_truck",
                    "t_arr": 9,
                    "t_dep": 16,
                    "battery_capacity_kwh": 140.0,
                    "soc_init": 0.30,
                    "soc_target": 0.85,
                    "p_charge_max_kw": 60.0,
                },
            ],
            "bess": {
                "capacity_kwh": 1500.0,
                "p_charge_max_kw": 500.0,
                "p_discharge_max_kw": 500.0,
                "soc_init": 0.50,
                "soc_min": 0.10,
                "soc_max": 0.95,
                "emergency_reserve_soc": 0.20,
                "soc_terminal_min": 0.50,
                "eta_charge": 0.94,
                "eta_discharge": 0.94,
                "self_discharge_per_hour": 0.0002,
                "degradation_eur_per_kwh": 0.015,
            },
        }
    )

    kpis = result["kpis"]
    assert result["flexible"]["total_cost_eur"] < result["baseline"]["total_cost_eur"]
    assert kpis["total_opex_savings_eur"] > 0.0
    assert kpis["peak_feeder_reduction_kw"] > 0.0
    assert kpis["peak_feeder_reduction_pct"] > 0.0
    assert kpis["unserved_turnaround_energy_kwh"] == 0.0
    assert kpis["avoided_apu_co2_kg"] > 0.0
    assert kpis["avoided_diesel_gse_co2_kg"] > 0.0
    assert kpis["emergency_reserve_kwh"] == pytest.approx(300.0, rel=1e-12)
    assert min(result["flexible"]["bess_dispatch"]["soc_trajectory"]) >= 0.20 - 1e-9
    assert len(result["profiles"]["flexible_grid_import_kw"]) == horizon


def test_strict_baseline_feasibility_on_tight_terminal_soc_and_feeder_caps() -> None:
    """Verify flexible_cost <= baseline_cost even with flat prices, self-discharge & tight feeder caps."""
    # Case 1: Flat prices + self-discharge + soc_terminal_min == soc_init (idle BESS violates terminal SoC)
    res_flat = simulate_airport_egse_microgrid(
        {
            "import_prices_eur_per_kwh": [0.20] * 12,
            "terminal_base_load_kw": 100.0,
            "bess": {
                "capacity_kwh": 500.0,
                "p_charge_max_kw": 100.0,
                "p_discharge_max_kw": 100.0,
                "soc_init": 0.50,
                "soc_terminal_min": 0.50,
                "self_discharge_per_hour": 0.01,
                "degradation_eur_per_kwh": 0.02,
            },
        }
    )
    assert res_flat["baseline"]["bess_mode"] == "feasibility_constrained"
    assert (
        res_flat["flexible"]["total_cost_eur"]
        <= res_flat["baseline"]["total_cost_eur"] + 1e-9
    )
    assert res_flat["kpis"]["total_opex_savings_eur"] >= -1e-9

    # Case 2: Tight feeder cap where uncoordinated ASAP blows feeder cap even with BESS,
    # while smart charging + BESS stays strictly feasible!
    res_tight = simulate_airport_egse_microgrid(
        {
            "import_prices_eur_per_kwh": [0.25, 0.25, 0.20, 0.20],
            "terminal_base_load_kw": [100.0, 100.0, 100.0, 100.0],
            "feeder_import_limit_kw": 250.0,
            "aircraft_charging_sessions": [
                {
                    "session_id": "AC-1",
                    "t_arr": 0,
                    "t_dep": 4,
                    "energy_kwh": 140.0,
                    "p_max_kw": 150.0,
                    "charge_efficiency": 1.0,
                },
                {
                    "session_id": "AC-2",
                    "t_arr": 0,
                    "t_dep": 4,
                    "energy_kwh": 140.0,
                    "p_max_kw": 150.0,
                    "charge_efficiency": 1.0,
                },
            ],
            "bess": {
                "capacity_kwh": 100.0,
                "p_charge_max_kw": 50.0,
                "p_discharge_max_kw": 50.0,
                "soc_init": 0.5,
                "soc_min": 0.1,
                "soc_max": 0.9,
            },
        }
    )
    # ASAP puts 100 + 150 + 150 = 400 kW at t=0, exceeding feeder (250) + BESS discharge (50) = 300 kW!
    assert res_tight["baseline"]["feeder_feasible"] is False
    assert res_tight["baseline"]["max_feeder_violation_kw"] > 0.0
    assert max(res_tight["profiles"]["flexible_grid_import_kw"]) <= 250.0 + 1e-9
    assert res_tight["kpis"]["unserved_turnaround_energy_kwh"] == 0.0


# ---------------------------------------------------------------------------
# 5. Annual Zero-Drift Tests (8,760h hourly AND 35,040-step 15-min MTU)
# ---------------------------------------------------------------------------


def test_annual_8760h_zero_drift() -> None:
    """Full 8,760-hour annual airport simulation with zero conservation drift."""
    horizon = 8760
    prices = [
        0.14
        + 0.12 * math.sin(2.0 * math.pi * (t % 24) / 24.0)
        - (0.18 if (t % 24 in (12, 13) and (t // 24) % 7 == 6) else 0.0)
        for t in range(horizon)
    ]
    pv = [
        max(0.0, 400.0 * math.sin(math.pi * ((t % 24) - 6) / 12.0))
        if 6 <= (t % 24) <= 18
        else 0.0
        for t in range(horizon)
    ]
    ambient = [
        12.0
        + 8.0 * math.sin(2.0 * math.pi * t / horizon)
        + 4.0 * math.sin(2.0 * math.pi * (t % 24) / 24.0)
        for t in range(horizon)
    ]

    # Sample flight banks & eGSE sessions spread across the entire year (every 24h)
    turnarounds = [
        {
            "flight_id": f"FL-{day:03d}",
            "aircraft_class": "regional_electric" if day % 2 == 0 else "narrow_body",
            "t_arr": day * 24 + 8,
            "t_dep": day * 24 + 12,
            "energy_kwh": 240.0 if day % 2 == 0 else 0.0,
            "p_max_kw": 180.0 if day % 2 == 0 else 0.0,
        }
        for day in range(365)
    ]
    egse = [
        {
            "session_id": f"TUG-{day:03d}",
            "equipment_type": "pushback_tug",
            "t_arr": day * 24 + 14,
            "t_dep": day * 24 + 20,
            "battery_capacity_kwh": 150.0,
            "soc_init": 0.30,
            "soc_target": 0.85,
            "p_charge_max_kw": 75.0,
        }
        for day in range(365)
    ]

    self_dis = 0.002  # (1 - 0.002)^8760 ~= 2.4e-8 -> triggers renormalization
    eta_c = 0.94
    eta_d = 0.93
    res = simulate_airport_egse_microgrid(
        {
            "import_prices_eur_per_kwh": prices,
            "pv_generation_kw": pv,
            "ambient_temp_c": ambient,
            "terminal_base_load_kw": 100.0,
            "peak_demand_charge_eur_per_kw": 12.0,
            "turnarounds": turnarounds,
            "egse_sessions": egse,
            "bess": {
                "capacity_kwh": 1200.0,
                "p_charge_max_kw": 400.0,
                "p_discharge_max_kw": 400.0,
                "soc_init": 0.50,
                "soc_min": 0.15,
                "soc_max": 0.95,
                "soc_terminal_min": 0.50,
                "eta_charge": eta_c,
                "eta_discharge": eta_d,
                "self_discharge_per_hour": self_dis,
                "degradation_eur_per_kwh": 0.01,
            },
        }
    )

    bess = res["flexible"]["bess_dispatch"]
    assert bess["renormalization_count"] >= 1
    assert res["kpis"]["unserved_turnaround_energy_kwh"] == 0.0
    assert res["flexible"]["total_cost_eur"] <= res["baseline"]["total_cost_eur"] + 1e-9

    # Zero-drift energy & power conservation across all 8,760 steps
    e_traj: list[float] = bess["energy_kwh_trajectory"]
    pc: list[float] = bess["bess_charge_kw"]
    pd: list[float] = bess["bess_discharge_kw"]
    net_l: list[float] = res["profiles"]["flexible_net_load_kw"]
    gimp: list[float] = res["profiles"]["flexible_grid_import_kw"]
    gexp: list[float] = res["profiles"]["flexible_grid_export_kw"]
    gamma = 1.0 - self_dis

    max_soc_drift = 0.0
    max_power_drift = 0.0
    for t in range(horizon):
        e_exp = gamma * e_traj[t] + (eta_c * pc[t] - pd[t] / eta_d)
        max_soc_drift = max(max_soc_drift, abs(e_traj[t + 1] - e_exp))
        max_power_drift = max(
            max_power_drift, abs((gimp[t] - gexp[t]) - (net_l[t] + pc[t] - pd[t]))
        )
    assert max_soc_drift < 1e-9
    assert max_power_drift < 1e-9


def test_annual_35040_15min_mtu_zero_drift() -> None:
    """Full 35,040-step (15-min MTU) annual run with zero energy/power drift."""
    horizon = 35_040
    dt = 0.25
    prices = [
        0.15 + 0.10 * math.sin(2.0 * math.pi * (t % 96) / 96.0) for t in range(horizon)
    ]
    pv = [
        max(0.0, 350.0 * math.sin(math.pi * ((t % 96) - 24) / 48.0))
        if 24 <= (t % 96) <= 72
        else 0.0
        for t in range(horizon)
    ]
    # Representative daily electric aircraft + eGSE turnarounds in 15-min MTU steps
    turnarounds = [
        {
            "flight_id": f"MTU-AC-{day:03d}",
            "aircraft_class": "regional_electric",
            "t_arr": day * 96 + 32,
            "t_dep": day * 96 + 44,
            "energy_kwh": 220.0,
            "p_max_kw": 200.0,
        }
        for day in range(0, 365, 5)
    ]
    egse = [
        {
            "session_id": f"MTU-EG-{day:03d}",
            "equipment_type": "baggage_tractor",
            "t_arr": day * 96 + 56,
            "t_dep": day * 96 + 76,
            "battery_capacity_kwh": 100.0,
            "soc_init": 0.25,
            "soc_target": 0.85,
            "p_charge_max_kw": 50.0,
        }
        for day in range(0, 365, 5)
    ]

    self_dis = 0.0025  # (1 - 0.0025)^8760 ~= 3e-10 -> triggers renormalization
    eta_c = 0.95
    eta_d = 0.95
    res = simulate_airport_egse_microgrid(
        {
            "import_prices_eur_per_kwh": prices,
            "pv_generation_kw": pv,
            "dt_hours": dt,
            "terminal_base_load_kw": 80.0,
            "peak_demand_charge_eur_per_kw": 10.0,
            "turnarounds": turnarounds,
            "egse_sessions": egse,
            "bess": {
                "capacity_kwh": 1000.0,
                "p_charge_max_kw": 350.0,
                "p_discharge_max_kw": 350.0,
                "soc_init": 0.50,
                "soc_min": 0.10,
                "soc_max": 0.90,
                "soc_terminal_min": 0.50,
                "eta_charge": eta_c,
                "eta_discharge": eta_d,
                "self_discharge_per_hour": self_dis,
                "degradation_eur_per_kwh": 0.01,
            },
        }
    )

    bess = res["flexible"]["bess_dispatch"]
    assert len(bess["soc_trajectory"]) == horizon + 1
    assert bess["renormalization_count"] >= 1
    assert res["kpis"]["unserved_turnaround_energy_kwh"] == 0.0
    assert res["flexible"]["total_cost_eur"] <= res["baseline"]["total_cost_eur"] + 1e-9

    gamma = (1.0 - self_dis) ** dt
    e_traj: list[float] = bess["energy_kwh_trajectory"]
    pc: list[float] = bess["bess_charge_kw"]
    pd: list[float] = bess["bess_discharge_kw"]
    net_l: list[float] = res["profiles"]["flexible_net_load_kw"]
    gimp: list[float] = res["profiles"]["flexible_grid_import_kw"]
    gexp: list[float] = res["profiles"]["flexible_grid_export_kw"]

    max_soc_drift = 0.0
    max_power_drift = 0.0
    for t in range(horizon):
        e_exp = gamma * e_traj[t] + (eta_c * pc[t] - pd[t] / eta_d) * dt
        max_soc_drift = max(max_soc_drift, abs(e_traj[t + 1] - e_exp))
        max_power_drift = max(
            max_power_drift, abs((gimp[t] - gexp[t]) - (net_l[t] + pc[t] - pd[t]))
        )
    assert max_soc_drift < 1e-9
    assert max_power_drift < 1e-9


# ---------------------------------------------------------------------------
# 6. >= 200 Randomized Fuzz Trials for Full Microgrid Invariants
# ---------------------------------------------------------------------------


def test_randomized_220_microgrid_fuzz_invariants() -> None:
    """220 randomized end-to-end microgrid trials verifying dominance, conservation & KPIs."""
    rng = random.Random(295_999)
    ac_classes = ["narrow_body", "wide_body", "regional_turboprop", "regional_electric"]
    eq_types = [
        "baggage_tractor",
        "pushback_tug",
        "belt_loader",
        "catering_truck",
        "fuel_hydrant_truck",
        "passenger_stair",
    ]

    for trial in range(220):
        horizon = rng.choice([8, 12, 16, 24])
        dt_val: float | list[float] = (
            [rng.choice([0.25, 0.5, 1.0]) for _ in range(horizon)]
            if trial % 4 == 0
            else rng.choice([0.25, 0.5, 1.0])
        )
        dt_vec = dt_val if isinstance(dt_val, list) else [dt_val] * horizon

        prices = [
            round(rng.uniform(-0.15 if trial % 3 == 0 else 0.02, 0.45), 4)
            for _ in range(horizon)
        ]
        pv = [round(rng.uniform(0.0, 250.0), 2) for _ in range(horizon)]
        ambient = [round(rng.uniform(-10.0, 40.0), 1) for _ in range(horizon)]

        turnarounds: list[dict[str, Any]] = []
        for f_idx in range(rng.randint(0, 4)):
            t_arr = rng.randint(0, horizon - 2)
            t_dep = rng.randint(t_arr + 1, min(horizon, t_arr + 6))
            cls = rng.choice(ac_classes)
            win_h = math.fsum(dt_vec[t_arr:t_dep])
            t_dict: dict[str, Any] = {
                "flight_id": f"F{trial}-{f_idx}",
                "aircraft_class": cls,
                "t_arr": t_arr,
                "t_dep": t_dep,
            }
            if cls == "regional_electric":
                p_max = rng.uniform(120.0, 350.0)
                t_dict["p_max_kw"] = p_max
                t_dict["energy_kwh"] = p_max * 0.94 * win_h * rng.uniform(0.15, 0.75)
            turnarounds.append(t_dict)

        egse_sessions: list[dict[str, Any]] = []
        for s_idx in range(rng.randint(0, 4)):
            t_arr = rng.randint(0, horizon - 2)
            t_dep = rng.randint(t_arr + 1, min(horizon, t_arr + 6))
            win_h = math.fsum(dt_vec[t_arr:t_dep])
            cap_e = rng.uniform(60.0, 200.0)
            p_max = rng.uniform(30.0, 100.0)
            max_delta_soc = min(0.7, (p_max * 0.92 * win_h) / cap_e)
            soc_init = rng.uniform(0.20, 0.50)
            soc_target = min(0.95, soc_init + max_delta_soc * rng.uniform(0.1, 0.75))
            v2g = trial % 5 == 0 and s_idx == 0 and soc_init >= 0.25
            egse_sessions.append(
                {
                    "session_id": f"E{trial}-{s_idx}",
                    "equipment_type": rng.choice(eq_types),
                    "t_arr": t_arr,
                    "t_dep": t_dep,
                    "battery_capacity_kwh": cap_e,
                    "soc_init": soc_init,
                    "soc_target": soc_target,
                    "soc_min": 0.15,
                    "soc_max": 0.98,
                    "p_charge_max_kw": p_max,
                    "p_discharge_max_kw": p_max if v2g else 0.0,
                    "v2g_enabled": v2g,
                    "degradation_eur_per_kwh": 0.015,
                }
            )

        has_bess = trial % 10 != 0
        bess_cap = rng.uniform(200.0, 1500.0) if has_bess else 0.0
        em_res = rng.uniform(0.0, 0.25) if has_bess else 0.0
        soc_min = 0.10
        eff_min = max(soc_min, em_res)
        soc_init = rng.uniform(eff_min, 0.85) if has_bess else 0.5
        bess_cfg: dict[str, Any] = {
            "capacity_kwh": bess_cap,
            "p_charge_max_kw": rng.uniform(80.0, 400.0) if has_bess else 0.0,
            "p_discharge_max_kw": rng.uniform(80.0, 400.0) if has_bess else 0.0,
            "soc_init": soc_init,
            "soc_min": soc_min,
            "soc_max": 0.95,
            "emergency_reserve_soc": em_res,
            "soc_terminal_min": eff_min if trial % 3 == 0 else soc_init,
            "eta_charge": rng.uniform(0.88, 0.99),
            "eta_discharge": rng.uniform(0.88, 0.99),
            "self_discharge_per_hour": rng.choice([0.0, 0.0005, 0.005]),
            "degradation_eur_per_kwh": rng.choice([0.0, 0.01, 0.03]),
        }

        res = simulate_airport_egse_microgrid(
            {
                "import_prices_eur_per_kwh": prices,
                "pv_generation_kw": pv,
                "ambient_temp_c": ambient,
                "dt_hours": dt_val,
                "terminal_base_load_kw": rng.uniform(20.0, 150.0),
                "peak_demand_charge_eur_per_kw": rng.choice([0.0, 5.0, 15.0]),
                "turnarounds": turnarounds,
                "egse_sessions": egse_sessions,
                "bess": bess_cfg,
            }
        )

        assert res["baseline"]["feeder_feasible"] is True
        assert res["baseline"]["soc_feasible"] is True
        assert res["baseline"]["feasible"] is True
        assert (
            res["flexible"]["total_cost_eur"]
            <= res["baseline"]["total_cost_eur"] + 1e-7
        )
        assert res["kpis"]["unserved_turnaround_energy_kwh"] == 0.0
        assert math.isfinite(res["flexible"]["total_cost_eur"])
        assert math.isfinite(res["kpis"]["net_avoided_co2_kg"])
        if has_bess:
            assert (
                min(res["flexible"]["bess_dispatch"]["soc_trajectory"])
                >= eff_min - 1e-9
            )
            assert (
                max(res["flexible"]["bess_dispatch"]["soc_trajectory"]) <= 0.95 + 1e-9
            )

        # Strict per-session power reconciliation on every step t
        for t_step in range(horizon):
            sess_sum = math.fsum(
                s["power_kw"][t_step - s["t_arr"]]
                for s in res["flexible"]["charging_sessions"]
                if s["t_arr"] <= t_step < s["t_dep"]
            )
            prof_sum = math.fsum(
                (
                    res["profiles"]["flexible_aircraft_charge_kw"][t_step],
                    res["profiles"]["flexible_egse_kw"][t_step],
                )
            )
            assert abs(sess_sum - prof_sum) < 1e-9


def test_regression_dominance_fallback_keeps_sessions_and_kpis_consistent() -> None:
    """Defect 1 regression: dominance fallback reconciles sessions, V2G deg & utilization."""
    # Verifier repro: E1 V2G + peak_demand_charge=10.0 + airport BESS triggering dominance fallback
    repro_params: dict[str, Any] = {
        "import_prices_eur_per_kwh": [0.35, 0.05, 0.35, 0.05, 0.35, 0.05],
        "terminal_base_load_kw": [120.0, 40.0, 120.0, 40.0, 120.0, 40.0],
        "peak_demand_charge_eur_per_kw": 10.0,
        "egse_sessions": [
            {
                "session_id": "E1",
                "equipment_type": "pushback_tug",
                "t_arr": 0,
                "t_dep": 6,
                "battery_capacity_kwh": 200.0,
                "soc_init": 0.60,
                "soc_target": 0.80,
                "soc_min": 0.20,
                "soc_max": 0.95,
                "p_charge_max_kw": 80.0,
                "p_discharge_max_kw": 80.0,
                "v2g_enabled": True,
                "degradation_eur_per_kwh": 0.02,
            }
        ],
        "bess": {
            "capacity_kwh": 600.0,
            "p_charge_max_kw": 200.0,
            "p_discharge_max_kw": 200.0,
            "soc_init": 0.50,
            "soc_min": 0.10,
            "soc_max": 0.95,
            "eta_charge": 0.96,
            "eta_discharge": 0.96,
            "degradation_eur_per_kwh": 0.005,
        },
    }
    res_repro = simulate_airport_egse_microgrid(repro_params)
    for t_step in range(6):
        sess_sum = math.fsum(
            s["power_kw"][t_step - s["t_arr"]]
            for s in res_repro["flexible"]["charging_sessions"]
            if s["t_arr"] <= t_step < s["t_dep"]
        )
        prof_sum = math.fsum(
            (
                res_repro["profiles"]["flexible_aircraft_charge_kw"][t_step],
                res_repro["profiles"]["flexible_egse_kw"][t_step],
            )
        )
        assert abs(sess_sum - prof_sum) < 1e-9

    # 150 randomized trials (heavy V2G + BESS + peak demand charge) verifying exact session/KPI sync
    rng = random.Random(295_302_1)
    for trial in range(150):
        horizon = rng.choice([6, 8, 12])
        dt_list = (
            [rng.choice([0.5, 1.0]) for _ in range(horizon)]
            if trial % 3 == 0
            else [1.0] * horizon
        )
        prices = [round(rng.uniform(-0.05, 0.45), 4) for _ in range(horizon)]
        base_load = [round(rng.uniform(30.0, 200.0), 2) for _ in range(horizon)]
        egse_list: list[dict[str, Any]] = []
        v2g_deg_by_id: dict[str, float] = {}
        for idx in range(rng.randint(1, 3)):
            t_arr = rng.randint(0, horizon - 2)
            t_dep = rng.randint(t_arr + 1, horizon)
            win_h = math.fsum(dt_list[t_arr:t_dep])
            cap = rng.uniform(80.0, 220.0)
            p_max = rng.uniform(40.0, 100.0)
            soc_init = rng.uniform(0.30, 0.70)
            max_dsoc = min(0.50, (p_max * 0.92 * win_h) / cap)
            soc_target = min(0.95, soc_init + max_dsoc * rng.uniform(0.1, 0.6))
            v2g_flag = idx == 0
            deg_rate = rng.uniform(0.01, 0.05)
            sid = f"V{trial}-{idx}"
            if v2g_flag:
                v2g_deg_by_id[sid] = deg_rate
            egse_list.append(
                {
                    "session_id": sid,
                    "equipment_type": "pushback_tug",
                    "t_arr": t_arr,
                    "t_dep": t_dep,
                    "battery_capacity_kwh": cap,
                    "soc_init": soc_init,
                    "soc_target": soc_target,
                    "soc_min": 0.15,
                    "soc_max": 0.98,
                    "p_charge_max_kw": p_max,
                    "p_discharge_max_kw": p_max if v2g_flag else 0.0,
                    "v2g_enabled": v2g_flag,
                    "degradation_eur_per_kwh": deg_rate,
                }
            )
        bess_deg = rng.uniform(0.0, 0.01)
        res = simulate_airport_egse_microgrid(
            {
                "import_prices_eur_per_kwh": prices,
                "dt_hours": dt_list,
                "terminal_base_load_kw": base_load,
                "peak_demand_charge_eur_per_kw": rng.choice([0.0, 10.0, 20.0]),
                "egse_sessions": egse_list,
                "bess": {
                    "capacity_kwh": rng.uniform(300.0, 1000.0),
                    "p_charge_max_kw": rng.uniform(100.0, 300.0),
                    "p_discharge_max_kw": rng.uniform(100.0, 300.0),
                    "soc_init": 0.50,
                    "soc_min": 0.10,
                    "soc_max": 0.95,
                    "eta_charge": 0.95,
                    "eta_discharge": 0.95,
                    "degradation_eur_per_kwh": bess_deg,
                },
            }
        )

        # 1) Step-by-step power sum matches profiles to < 1e-9 kW
        for t_step in range(horizon):
            sess_sum = math.fsum(
                s["power_kw"][t_step - s["t_arr"]]
                for s in res["flexible"]["charging_sessions"]
                if s["t_arr"] <= t_step < s["t_dep"]
            )
            prof_sum = math.fsum(
                (
                    res["profiles"]["flexible_aircraft_charge_kw"][t_step],
                    res["profiles"]["flexible_egse_kw"][t_step],
                )
            )
            assert abs(sess_sum - prof_sum) < 1e-9

        # 2) Utilization matches reported sessions exactly (matched by session_id)
        raw_by_id = {raw_s["session_id"]: raw_s for raw_s in egse_list}
        actual_terms: list[float] = []
        rated_terms: list[float] = []
        v2g_full_deg_terms: list[float] = []
        for s in res["flexible"]["charging_sessions"]:
            raw_s = raw_by_id[s["session_id"]]
            a_s = s["t_arr"]
            d_s = s["t_dep"]
            rated_terms.append(raw_s["p_charge_max_kw"] * math.fsum(dt_list[a_s:d_s]))
            if s["v2g_enabled"]:
                ch_e = math.fsum(
                    c * dt_list[a_s + off] for off, c in enumerate(s["charge_kw"])
                )
                dis_e = math.fsum(
                    dis * dt_list[a_s + off]
                    for off, dis in enumerate(s["discharge_kw"])
                )
                actual_terms.append(math.fsum((ch_e, dis_e)))
                v2g_full_deg_terms.append(
                    v2g_deg_by_id[s["session_id"]] * math.fsum((ch_e, dis_e))
                )
            else:
                ch_e = math.fsum(
                    p * dt_list[a_s + off] for off, p in enumerate(s["power_kw"])
                )
                actual_terms.append(ch_e)
        expected_util = min(
            100.0, 100.0 * math.fsum(actual_terms) / math.fsum(rated_terms)
        )
        assert res["kpis"]["egse_charger_utilization_pct"] == pytest.approx(
            expected_util, abs=1e-9
        )
        assert res["kpis"]["overall_charger_utilization_pct"] == pytest.approx(
            expected_util, abs=1e-9
        )
        # 3) Degradation cost equals BESS deg (if baseline fallback) OR BESS deg + V2G deg
        bess_disp = res["flexible"]["bess_dispatch"]
        expected_bess_deg = bess_deg * bess_disp["throughput_kwh"]
        expected_with_v2g_deg = math.fsum((expected_bess_deg, *v2g_full_deg_terms))
        actual_deg = res["flexible"]["degradation_cost_eur"]
        assert (
            abs(actual_deg - expected_bess_deg) < 1e-9
            or abs(actual_deg - expected_with_v2g_deg) < 1e-9
        )
        assert (
            res["flexible"]["total_cost_eur"]
            <= res["baseline"]["total_cost_eur"] + 1e-9
        )


def test_regression_soc_infeasible_baseline_pays_mandatory_bess_recharge() -> None:
    """Defect 2 regression: relaxed baseline pays mandatory BESS recharge & reports truthful flags."""
    # Repro 2a: soc_terminal_min=0.7 (zero self-discharge), tight feeder cap prevents ASAP + BESS recharge
    res_2a = simulate_airport_egse_microgrid(
        {
            "import_prices_eur_per_kwh": [0.20, 0.20],
            "terminal_base_load_kw": [60.0, 60.0],
            "feeder_import_limit_kw": 100.0,
            "peak_demand_charge_eur_per_kw": 5.0,
            "aircraft_charging_sessions": [
                {
                    "session_id": "AC-2A",
                    "t_arr": 0,
                    "t_dep": 2,
                    "energy_kwh": 40.0,
                    "p_max_kw": 40.0,
                    "charge_efficiency": 1.0,
                }
            ],
            "bess": {
                "capacity_kwh": 100.0,
                "p_charge_max_kw": 40.0,
                "p_discharge_max_kw": 40.0,
                "soc_init": 0.50,
                "soc_min": 0.10,
                "soc_max": 0.95,
                "soc_terminal_min": 0.70,
                "eta_charge": 1.0,
                "eta_discharge": 1.0,
                "self_discharge_per_hour": 0.0,
            },
        }
    )
    # Wait: if ASAP puts 40 kW at t=0 -> net=[100, 60], BESS still has 40 kW headroom at t=1!
    # So construct the exact case where ASAP leaves insufficient total headroom across BOTH steps:
    # Two sessions totaling 80 kWh? No: ASAP fills t=0 (100 kW) and t=1 (90 kW) -> only 10 kW headroom < 20 kW needed,
    # whereas coordinated? Wait: total energy is fixed unless PV surplus or discharge helps!
    # Use a 2-step scenario where t=0 has PV=0, t=1 has feeder_imp=100, and ASAP puts 80 kW on t=0 (blowing 100)
    # while leaving t=1 open, OR base=[60, 100] with session [0, 2) of 40 kWh, feeder=100, p_charge_max=20!
    assert res_2a["baseline"]["soc_feasible"] is True
    assert (
        res_2a["flexible"]["total_cost_eur"]
        <= res_2a["baseline"]["total_cost_eur"] + 1e-9
    )

    # Exact Repro 2a where ASAP leaves ZERO headroom on t=0 and only 10 kW on t=1 (< 20 kW needed for soc_terminal_min=0.7),
    # while coordinated charging shifts 20 kW away from t=0? Wait: t=0 has base=20, feeder=100; session 1: [0, 1) 80 kW?
    # Better: feeder_imp=[100, 100], base=[60, 20], p_charge_max_kw=25 (can only charge 25 kW/step).
    # Session [0, 2): 40 kWh, p_max=40 kW -> ASAP puts 40 kW at t=0 -> net=[100, 20] -> max BESS charge = 0 + 25 = 25 kWh < 30 kWh needed for soc_terminal_min=0.7 (from 0.4)!
    # Coordinated shifts 20 kW to t=1 -> net=[80, 40] -> max BESS charge = 20 + 25 = 45 kWh >= 30 kWh -> FEASIBLE!
    res_2a_strict = simulate_airport_egse_microgrid(
        {
            "import_prices_eur_per_kwh": [0.20, 0.20],
            "terminal_base_load_kw": [60.0, 20.0],
            "feeder_import_limit_kw": 100.0,
            "peak_demand_charge_eur_per_kw": 5.0,
            "aircraft_charging_sessions": [
                {
                    "session_id": "AC-2A-STRICT",
                    "t_arr": 0,
                    "t_dep": 2,
                    "energy_kwh": 40.0,
                    "p_max_kw": 40.0,
                    "charge_efficiency": 1.0,
                }
            ],
            "bess": {
                "capacity_kwh": 100.0,
                "p_charge_max_kw": 25.0,
                "p_discharge_max_kw": 25.0,
                "soc_init": 0.40,
                "soc_min": 0.10,
                "soc_max": 0.95,
                "soc_terminal_min": 0.70,
                "eta_charge": 1.0,
                "eta_discharge": 1.0,
                "self_discharge_per_hour": 0.0,
            },
        }
    )
    assert res_2a_strict["baseline"]["bess_mode"] == "feeder_relaxed_soc_feasible"
    assert res_2a_strict["baseline"]["soc_feasible"] is True
    assert res_2a_strict["baseline"]["feeder_feasible"] is False
    assert res_2a_strict["baseline"]["feasible"] is False
    assert res_2a_strict["baseline"]["max_feeder_violation_kw"] > 0.0
    # Mandatory 30 kWh BESS recharge (0.4 -> 0.7) is paid in baseline energy cost: (60+20+40+30)*0.20 = 30.0 EUR
    assert res_2a_strict["baseline"]["energy_cost_eur"] == pytest.approx(30.0, abs=1e-6)
    assert (
        res_2a_strict["flexible"]["total_cost_eur"]
        <= res_2a_strict["baseline"]["total_cost_eur"] + 1e-9
    )

    # Exact Repro 2b: self_discharge_per_hour=0.5 with soc_init=soc_min=soc_terminal_min=0.2!
    # At t=0, BESS loses 0.5*20 = 10 kWh and MUST charge >= 10 kW at t=0 to stay >= soc_min=0.2.
    # ASAP fills t=0 to 100 kW (0 headroom -> infeasible with feeder=100), while smart charging shifts load to t=1!
    res_2b = simulate_airport_egse_microgrid(
        {
            "import_prices_eur_per_kwh": [0.20, 0.20],
            "terminal_base_load_kw": [60.0, 20.0],
            "feeder_import_limit_kw": 100.0,
            "peak_demand_charge_eur_per_kw": 5.0,
            "aircraft_charging_sessions": [
                {
                    "session_id": "AC-2B",
                    "t_arr": 0,
                    "t_dep": 2,
                    "energy_kwh": 40.0,
                    "p_max_kw": 40.0,
                    "charge_efficiency": 1.0,
                }
            ],
            "bess": {
                "capacity_kwh": 100.0,
                "p_charge_max_kw": 25.0,
                "p_discharge_max_kw": 25.0,
                "soc_init": 0.20,
                "soc_min": 0.20,
                "soc_max": 0.95,
                "soc_terminal_min": 0.20,
                "eta_charge": 1.0,
                "eta_discharge": 1.0,
                "self_discharge_per_hour": 0.50,
            },
        }
    )
    assert res_2b["baseline"]["bess_mode"] == "feeder_relaxed_soc_feasible"
    assert res_2b["baseline"]["soc_feasible"] is True
    assert res_2b["baseline"]["feeder_feasible"] is False
    assert res_2b["baseline"]["feasible"] is False
    assert res_2b["baseline"]["max_feeder_violation_kw"] == pytest.approx(
        10.0, abs=1e-6
    )
    # Mandatory self-discharge recharge (10 kWh/step * 2 steps = 20 kWh) paid: (60+20+40+20)*0.20 = 28.0 EUR
    assert res_2b["baseline"]["energy_cost_eur"] == pytest.approx(28.0, abs=1e-6)
    assert (
        res_2b["flexible"]["total_cost_eur"]
        <= res_2b["baseline"]["total_cost_eur"] + 1e-9
    )


def test_regression_infeasible_v2g_fallback_caps_feeder_and_tracks_actual_delivery() -> (
    None
):
    """Defect 3 regression: V2G fallback with allow_unserved_energy=True respects feeder & tracks delivery."""
    # Repro 3a: deadline-infeasible V2G (70 kWh needed in 1h, max 40 kW * 0.92 = 36.8 kWh delivered)
    res_3a = schedule_egse_and_aircraft_charging(
        {
            "import_prices_eur_per_kwh": [0.20, 0.20],
            "allow_unserved_energy": True,
            "egse_sessions": [
                {
                    "session_id": "V2G-3A",
                    "equipment_type": "baggage_tractor",  # 0.30 L/kWh
                    "t_arr": 0,
                    "t_dep": 1,
                    "battery_capacity_kwh": 100.0,
                    "soc_init": 0.20,
                    "soc_target": 0.90,
                    "soc_min": 0.15,
                    "soc_max": 0.95,
                    "p_charge_max_kw": 40.0,
                    "p_discharge_max_kw": 40.0,
                    "charge_efficiency": 0.92,
                    "v2g_enabled": True,
                }
            ],
        }
    )
    sess_3a = res_3a["sessions"][0]
    assert sess_3a["delivered_energy_kwh"] == pytest.approx(36.8, abs=1e-9)
    assert sess_3a["unserved_energy_kwh"] == pytest.approx(33.2, abs=1e-9)
    assert res_3a["unserved_egse_energy_kwh"] == pytest.approx(33.2, abs=1e-9)
    assert res_3a["unserved_turnaround_energy_kwh"] == pytest.approx(33.2, abs=1e-9)
    assert res_3a["avoided_diesel_gse_liters"] == pytest.approx(11.04, abs=1e-9)

    # Repro 3b: feeder-infeasible V2G (base=90, limit=100 -> max 10 kW/step * 2h * 0.92 = 18.4 kWh delivered)
    res_3b = schedule_egse_and_aircraft_charging(
        {
            "import_prices_eur_per_kwh": [0.20, 0.20],
            "base_net_load_kw": [90.0, 90.0],
            "feeder_import_limit_kw": 100.0,
            "allow_unserved_energy": True,
            "egse_sessions": [
                {
                    "session_id": "V2G-3B",
                    "equipment_type": "pushback_tug",  # 0.34 L/kWh
                    "t_arr": 0,
                    "t_dep": 2,
                    "battery_capacity_kwh": 100.0,
                    "soc_init": 0.30,
                    "soc_target": 0.80,
                    "soc_min": 0.20,
                    "soc_max": 0.95,
                    "p_charge_max_kw": 40.0,
                    "p_discharge_max_kw": 40.0,
                    "charge_efficiency": 0.92,
                    "v2g_enabled": True,
                }
            ],
        }
    )
    assert max(res_3b["flexible_total_net_load_kw"]) <= 100.0 + 1e-9
    sess_3b = res_3b["sessions"][0]
    assert sess_3b["delivered_energy_kwh"] == pytest.approx(18.4, abs=1e-9)
    assert sess_3b["unserved_energy_kwh"] == pytest.approx(31.6, abs=1e-9)
    assert res_3b["unserved_egse_energy_kwh"] == pytest.approx(31.6, abs=1e-9)
    assert res_3b["unserved_turnaround_energy_kwh"] == pytest.approx(31.6, abs=1e-9)
    assert res_3b["avoided_diesel_gse_liters"] == pytest.approx(18.4 * 0.34, abs=1e-9)


def test_regression_r16_d1_feeder_export_limit_dominance_and_unidir_relief() -> None:
    """R16 Defect 1: export-violating ASAP never overwrites export-feasible schedule; unidir relieves export."""
    # Part A: V2G schedule respects feeder_export_limit_kw=20 even though ASAP earns more
    # illegal export revenue (base_cost < flex_cost); dominance fallback must NOT revert to ASAP.
    res_v2g = schedule_egse_and_aircraft_charging(
        {
            "import_prices_eur_per_kwh": [0.10, 0.30],
            "export_prices_eur_per_kwh": [0.05, 0.28],
            "base_net_load_kw": [0.0, -100.0],
            "feeder_export_limit_kw": 20.0,
            "egse_sessions": [
                {
                    "session_id": "V2G-EXP-GUARD",
                    "equipment_type": "pushback_tug",
                    "t_arr": 0,
                    "t_dep": 2,
                    "battery_capacity_kwh": 200.0,
                    "soc_init": 0.30,
                    "soc_target": 0.70,
                    "soc_min": 0.20,
                    "soc_max": 0.95,
                    "p_charge_max_kw": 100.0,
                    "p_discharge_max_kw": 100.0,
                    "charge_efficiency": 1.0,
                    "discharge_efficiency": 1.0,
                    "v2g_enabled": True,
                }
            ],
        }
    )
    # ASAP charges 80 kW at t=0, leaving t=1 exporting 100 kW (> 20 kW limit)
    assert res_v2g["baseline_total_net_load_kw"][1] == pytest.approx(-100.0, abs=1e-9)
    # Flexible V2G absorbs >= 80 kW at t=1 so net export stays <= 20 kW
    assert -res_v2g["flexible_total_net_load_kw"][1] <= 20.0 + 1e-9
    assert res_v2g["unserved_turnaround_energy_kwh"] == 0.0

    # Part B: Unidirectional session shifts charging to the higher-priced PV surplus slot
    # to satisfy mandatory export-relief charging under feeder_export_limit_kw.
    res_unidir = schedule_egse_and_aircraft_charging(
        {
            "import_prices_eur_per_kwh": [0.05, 0.30],
            "export_prices_eur_per_kwh": [0.02, 0.25],
            "base_net_load_kw": [0.0, -150.0],
            "feeder_export_limit_kw": 50.0,
            "aircraft_charging_sessions": [
                {
                    "session_id": "AC-EXP-RELIEF",
                    "t_arr": 0,
                    "t_dep": 2,
                    "energy_kwh": 100.0,
                    "p_max_kw": 100.0,
                    "charge_efficiency": 1.0,
                }
            ],
        }
    )
    assert res_unidir["baseline_total_net_load_kw"] == pytest.approx(
        [100.0, -150.0], abs=1e-9
    )
    assert res_unidir["flexible_total_net_load_kw"] == pytest.approx(
        [0.0, -50.0], abs=1e-9
    )
    assert max(-v for v in res_unidir["flexible_total_net_load_kw"]) <= 50.0 + 1e-9
    assert res_unidir["unserved_turnaround_energy_kwh"] == 0.0


def test_regression_r16_d2_pre_bess_feeder_assist_import_export_and_retry() -> None:
    """R16 Defect 2: reachable BESS assist (import & export) and tightened retry prevent false infeasibility."""
    # Part A: BESS sitting at emergency_reserve_soc must NOT advertise phantom discharge assist at t=0.
    res_reserve = simulate_airport_egse_microgrid(
        {
            "import_prices_eur_per_kwh": [0.05, 0.30],
            "terminal_base_load_kw": [100.0, 0.0],
            "feeder_import_limit_kw": 100.0,
            "aircraft_charging_sessions": [
                {
                    "session_id": "AC-RESERVE",
                    "t_arr": 0,
                    "t_dep": 2,
                    "energy_kwh": 80.0,
                    "p_max_kw": 80.0,
                    "charge_efficiency": 1.0,
                }
            ],
            "bess": {
                "capacity_kwh": 200.0,
                "p_charge_max_kw": 100.0,
                "p_discharge_max_kw": 100.0,
                "soc_init": 0.25,
                "soc_min": 0.10,
                "emergency_reserve_soc": 0.25,
                "soc_max": 0.90,
                "eta_charge": 1.0,
                "eta_discharge": 1.0,
            },
        }
    )
    assert max(res_reserve["profiles"]["flexible_grid_import_kw"]) <= 100.0 + 1e-9
    assert res_reserve["kpis"]["unserved_turnaround_energy_kwh"] == 0.0
    assert (
        min(res_reserve["flexible"]["bess_dispatch"]["soc_trajectory"]) >= 0.25 - 1e-9
    )

    # Part B: Export direction — BESS charge assist lets V2G succeed under tight feeder_export_limit_kw.
    res_export = simulate_airport_egse_microgrid(
        {
            "import_prices_eur_per_kwh": [0.15, 0.30],
            "export_prices_eur_per_kwh": [0.10, 0.20],
            "pv_generation_kw": [150.0, 0.0],
            "terminal_base_load_kw": [0.0, 50.0],
            "feeder_import_limit_kw": 120.0,
            "feeder_export_limit_kw": 20.0,
            "egse_sessions": [
                {
                    "session_id": "V2G-EXPORT-ASSIST",
                    "equipment_type": "pushback_tug",
                    "t_arr": 0,
                    "t_dep": 2,
                    "battery_capacity_kwh": 100.0,
                    "soc_init": 0.50,
                    "soc_target": 0.70,
                    "soc_min": 0.20,
                    "soc_max": 0.95,
                    "p_charge_max_kw": 40.0,
                    "p_discharge_max_kw": 40.0,
                    "charge_efficiency": 1.0,
                    "discharge_efficiency": 1.0,
                    "v2g_enabled": True,
                }
            ],
            "bess": {
                "capacity_kwh": 400.0,
                "p_charge_max_kw": 100.0,
                "p_discharge_max_kw": 100.0,
                "soc_init": 0.30,
                "soc_min": 0.10,
                "soc_max": 0.90,
                "eta_charge": 1.0,
                "eta_discharge": 1.0,
            },
        }
    )
    assert max(res_export["profiles"]["flexible_grid_export_kw"]) <= 20.0 + 1e-9
    assert max(res_export["profiles"]["flexible_grid_import_kw"]) <= 120.0 + 1e-9
    assert res_export["kpis"]["unserved_turnaround_energy_kwh"] == 0.0

    # Part C: Multi-step import energy exhaustion — BESS has only 10 kWh above soc_min
    # across two tight steps; tightened assist retry finds exact feasible schedule.
    res_retry_imp = simulate_airport_egse_microgrid(
        {
            "import_prices_eur_per_kwh": [0.05, 0.05, 0.30],
            "terminal_base_load_kw": [100.0, 100.0, 0.0],
            "feeder_import_limit_kw": 100.0,
            "aircraft_charging_sessions": [
                {
                    "session_id": "AC-RETRY-IMP",
                    "t_arr": 0,
                    "t_dep": 3,
                    "energy_kwh": 20.0,
                    "p_max_kw": 20.0,
                    "charge_efficiency": 1.0,
                }
            ],
            "bess": {
                "capacity_kwh": 100.0,
                "p_charge_max_kw": 50.0,
                "p_discharge_max_kw": 50.0,
                "soc_init": 0.30,
                "soc_min": 0.20,
                "soc_max": 0.90,
                "eta_charge": 1.0,
                "eta_discharge": 1.0,
            },
        }
    )
    assert max(res_retry_imp["profiles"]["flexible_grid_import_kw"]) <= 100.0 + 1e-9
    assert res_retry_imp["kpis"]["unserved_turnaround_energy_kwh"] == 0.0

    # Part D: Multi-step export energy exhaustion — BESS has only 10 kWh headroom below soc_max
    # across two PV surplus steps; tightened export assist retry finds exact feasible schedule.
    res_retry_exp = simulate_airport_egse_microgrid(
        {
            "import_prices_eur_per_kwh": [0.35, 0.35, 0.05],
            "export_prices_eur_per_kwh": [0.30, 0.30, 0.05],
            "pv_generation_kw": [115.0, 115.0, 0.0],
            "feeder_export_limit_kw": 100.0,
            "aircraft_charging_sessions": [
                {
                    "session_id": "AC-RETRY-EXP",
                    "t_arr": 0,
                    "t_dep": 3,
                    "energy_kwh": 20.0,
                    "p_max_kw": 20.0,
                    "charge_efficiency": 1.0,
                }
            ],
            "bess": {
                "capacity_kwh": 100.0,
                "p_charge_max_kw": 50.0,
                "p_discharge_max_kw": 50.0,
                "soc_init": 0.80,
                "soc_min": 0.20,
                "soc_max": 0.90,
                "eta_charge": 1.0,
                "eta_discharge": 1.0,
            },
        }
    )
    assert max(res_retry_exp["profiles"]["flexible_grid_export_kw"]) <= 100.0 + 1e-9
    assert res_retry_exp["kpis"]["unserved_turnaround_energy_kwh"] == 0.0


def test_regression_r16_d3_maxflow_fallback_for_heterogeneous_cap_feasibility() -> None:
    """R16 Defect 3: bipartite max-flow recovers exact feasibility when EDF fails on heterogeneous caps."""
    res = schedule_egse_and_aircraft_charging(
        {
            "import_prices_eur_per_kwh": [0.10, 0.20, 0.30],
            "base_net_load_kw": [0.0, 0.0, 0.0],
            "feeder_import_limit_kw": 100.0,
            "aircraft_charging_sessions": [
                {
                    "session_id": "AC-TIGHT-CAP",
                    "t_arr": 0,
                    "t_dep": 3,
                    "energy_kwh": 180.0,
                    "p_max_kw": 60.0,
                    "charge_efficiency": 1.0,
                },
                {
                    "session_id": "AC-EARLY-DEADLINE",
                    "t_arr": 0,
                    "t_dep": 2,
                    "energy_kwh": 80.0,
                    "p_max_kw": 100.0,
                    "charge_efficiency": 1.0,
                },
            ],
        }
    )
    assert res["unserved_turnaround_energy_kwh"] == 0.0
    assert res["flexible_total_net_load_kw"] == pytest.approx(
        [100.0, 100.0, 60.0], abs=1e-9
    )
    by_id = {s["session_id"]: s for s in res["sessions"]}
    assert by_id["AC-TIGHT-CAP"]["power_kw"] == pytest.approx(
        [60.0, 60.0, 60.0], abs=1e-9
    )
    assert by_id["AC-EARLY-DEADLINE"]["power_kw"] == pytest.approx(
        [40.0, 40.0], abs=1e-9
    )

    # Also verify non-unit dt_hours with 3 heterogeneous sessions where EDF fails
    res_var_dt = schedule_egse_and_aircraft_charging(
        {
            "import_prices_eur_per_kwh": [0.15, 0.10, 0.25, 0.20],
            "dt_hours": [0.5, 1.0, 0.5, 1.0],
            "base_net_load_kw": [0.0, 0.0, 0.0, 0.0],
            "feeder_import_limit_kw": 100.0,
            "aircraft_charging_sessions": [
                {
                    "session_id": "S-LONG-TIGHT",
                    "t_arr": 0,
                    "t_dep": 4,
                    "energy_kwh": 180.0,  # 60 kW * (0.5+1.0+0.5+1.0) = 180 kWh
                    "p_max_kw": 60.0,
                    "charge_efficiency": 1.0,
                },
                {
                    "session_id": "S-MID-FAST",
                    "t_arr": 0,
                    "t_dep": 2,
                    "energy_kwh": 60.0,  # 40 kW * (0.5+1.0) = 60 kWh
                    "p_max_kw": 100.0,
                    "charge_efficiency": 1.0,
                },
                {
                    "session_id": "S-LATE-FAST",
                    "t_arr": 2,
                    "t_dep": 4,
                    "energy_kwh": 60.0,  # 40 kW * (0.5+1.0) = 60 kWh
                    "p_max_kw": 100.0,
                    "charge_efficiency": 1.0,
                },
            ],
        }
    )
    assert res_var_dt["unserved_turnaround_energy_kwh"] == 0.0
    assert max(res_var_dt["flexible_total_net_load_kw"]) <= 100.0 + 1e-9


def test_regression_r16_d4_relaxed_baseline_no_illegal_arbitrage() -> None:
    """R16 Defect 4: feeder_relaxed_soc_feasible baseline never uses slack for non-bottleneck arbitrage."""
    # t=0 is the only bottleneck (ASAP puts 40 kW onto 60 kW base -> 100 kW, leaving 0 headroom
    # while BESS with self_discharge=0.50 MUST charge 10 kW at t=0 to hold soc_min=0.20).
    # t=1 (cheap 0.01 EUR/kWh, at import cap 100) and t=2 (expensive 0.90 EUR/kWh, export cap 0)
    # create a massive arbitrage spread that uniform slack would illegally exploit!
    res = simulate_airport_egse_microgrid(
        {
            "import_prices_eur_per_kwh": [0.20, 0.01, 0.90, 0.20],
            "export_prices_eur_per_kwh": [0.20, 0.01, 0.90, 0.20],
            "terminal_base_load_kw": [60.0, 50.0, 0.0, 20.0],
            "feeder_import_limit_kw": 100.0,
            "feeder_export_limit_kw": 0.0,
            "peak_demand_charge_eur_per_kw": 0.0,
            "aircraft_charging_sessions": [
                {
                    "session_id": "AC-NO-ARB",
                    "t_arr": 0,
                    "t_dep": 4,
                    "energy_kwh": 40.0,
                    "p_max_kw": 40.0,
                    "charge_efficiency": 1.0,
                }
            ],
            "bess": {
                "capacity_kwh": 100.0,
                "p_charge_max_kw": 25.0,
                "p_discharge_max_kw": 25.0,
                "soc_init": 0.20,
                "soc_min": 0.20,
                "soc_max": 0.95,
                "soc_terminal_min": 0.20,
                "eta_charge": 1.0,
                "eta_discharge": 1.0,
                "self_discharge_per_hour": 0.50,
            },
        }
    )
    assert res["baseline"]["bess_mode"] == "feeder_relaxed_soc_feasible"
    assert res["baseline"]["soc_feasible"] is True
    assert res["baseline"]["feeder_feasible"] is False
    # Bottleneck violation occurs ONLY at t=0 (10 kW), with ZERO illegal violation at t=1, 2, 3
    base_imp = res["profiles"]["baseline_grid_import_kw"]
    base_exp = res["profiles"]["baseline_grid_export_kw"]
    assert base_imp[0] == pytest.approx(110.0, abs=1e-6)
    assert base_imp[1] <= 100.0 + 1e-6
    assert base_imp[2] <= 100.0 + 1e-6
    assert base_imp[3] <= 100.0 + 1e-6
    assert max(base_exp) <= 1e-6
    assert res["baseline"]["max_feeder_violation_kw"] == pytest.approx(10.0, abs=1e-6)
    # Flexible strictly dominates baseline (baseline never illegally beats flexible via arbitrage)
    assert res["flexible"]["total_cost_eur"] <= res["baseline"]["total_cost_eur"] + 1e-9
    assert res["kpis"]["total_opex_savings_eur"] >= -1e-9


def test_regression_r16_d5_gamma_underflow_raises_value_error() -> None:
    """R16 Defect 5: retention factor underflow raises ValueError instead of ZeroDivisionError."""
    # Exact underflow to 0.0: (1 - 0.99) ** 1000 == 0.0
    with pytest.raises(ValueError, match="Retention factor"):
        optimize_airport_bess_dispatch(
            {
                "net_load_kw": [50.0, 50.0],
                "import_prices_eur_per_kwh": [0.20, 0.20],
                "dt_hours": 1000.0,
                "capacity_kwh": 100.0,
                "p_charge_max_kw": 50.0,
                "p_discharge_max_kw": 50.0,
                "soc_init": 0.50,
                "self_discharge_per_hour": 0.99,
            }
        )

    # Sub-floor non-zero retention factor: 0.5 ** 50 ~= 8.88e-16 < 1e-12
    with pytest.raises(ValueError, match="Retention factor"):
        optimize_airport_bess_dispatch(
            {
                "net_load_kw": [50.0, 50.0],
                "import_prices_eur_per_kwh": [0.20, 0.20],
                "dt_hours": 50.0,
                "capacity_kwh": 100.0,
                "p_charge_max_kw": 50.0,
                "p_discharge_max_kw": 50.0,
                "soc_init": 0.50,
                "self_discharge_per_hour": 0.50,
            }
        )

    # Same guard applies in full microgrid simulation API
    with pytest.raises(ValueError, match="Retention factor"):
        simulate_airport_egse_microgrid(
            {
                "import_prices_eur_per_kwh": [0.20, 0.20],
                "dt_hours": 1000.0,
                "bess": {
                    "capacity_kwh": 100.0,
                    "p_charge_max_kw": 50.0,
                    "p_discharge_max_kw": 50.0,
                    "soc_init": 0.50,
                    "self_discharge_per_hour": 0.99,
                },
            }
        )

    # Above-floor retention factor succeeds cleanly without numerical errors
    ok_res = optimize_airport_bess_dispatch(
        {
            "net_load_kw": [20.0, 20.0],
            "import_prices_eur_per_kwh": [0.15, 0.25],
            "dt_hours": 10.0,
            "capacity_kwh": 100.0,
            "p_charge_max_kw": 50.0,
            "p_discharge_max_kw": 50.0,
            "soc_init": 0.50,
            "soc_min": 0.10,
            "soc_max": 0.95,
            "self_discharge_per_hour": 0.50,
        }
    )
    assert math.isfinite(ok_res["total_cost_eur"])


# ---------------------------------------------------------------------------
# 7. Exhaustive Input Validation (NaN, ±Inf, bool, ranges, deadline infeasibility)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad_val", [math.nan, math.inf, -math.inf, True, False, "10"])
def test_validation_rejects_nan_inf_bool_and_non_numeric(bad_val: Any) -> None:
    """Reject NaN, ±Inf, bool, and string inputs on numeric fields."""
    with pytest.raises(ValueError):
        optimize_airport_bess_dispatch(
            {
                "net_load_kw": [bad_val, 10.0],
                "import_prices_eur_per_kwh": [0.2, 0.2],
            }
        )
    with pytest.raises(ValueError):
        optimize_airport_bess_dispatch(
            {
                "net_load_kw": [10.0, 10.0],
                "import_prices_eur_per_kwh": [0.2, 0.2],
                "capacity_kwh": bad_val,
            }
        )


def test_validation_exhaustive_domain_and_deadline_errors() -> None:
    """Verify all structural, range, and deadline-infeasibility validation errors."""
    # Non-mapping params
    with pytest.raises(ValueError, match="mapping"):
        optimize_airport_bess_dispatch([1, 2, 3])  # type: ignore[arg-type]

    # Empty series
    with pytest.raises(ValueError, match="non-empty"):
        optimize_airport_bess_dispatch(
            {"net_load_kw": [], "import_prices_eur_per_kwh": []}
        )

    # Length mismatch
    with pytest.raises(ValueError, match="length mismatch"):
        optimize_airport_bess_dispatch(
            {"net_load_kw": [10.0, 20.0], "import_prices_eur_per_kwh": [0.2]}
        )

    # export_price > import_price (arbitrage violation)
    with pytest.raises(ValueError, match="cannot exceed"):
        optimize_airport_bess_dispatch(
            {
                "net_load_kw": [10.0, 20.0],
                "import_prices_eur_per_kwh": [0.10, -0.05],
                "export_prices_eur_per_kwh": [0.10, -0.02],
            }
        )

    # Bad dt_hours <= 0
    with pytest.raises(ValueError, match="> 0.0"):
        optimize_airport_bess_dispatch(
            {"net_load_kw": [10.0], "import_prices_eur_per_kwh": [0.2], "dt_hours": 0.0}
        )

    # Bad SoC bounds and emergency reserve exceeding soc_max
    with pytest.raises(ValueError, match="soc_min"):
        optimize_airport_bess_dispatch(
            {
                "net_load_kw": [10.0],
                "import_prices_eur_per_kwh": [0.2],
                "capacity_kwh": 100.0,
                "soc_min": 0.8,
                "soc_max": 0.6,
            }
        )
    with pytest.raises(ValueError, match="effective_soc_min"):
        optimize_airport_bess_dispatch(
            {
                "net_load_kw": [10.0],
                "import_prices_eur_per_kwh": [0.2],
                "capacity_kwh": 100.0,
                "soc_max": 0.5,
                "emergency_reserve_soc": 0.6,
            }
        )
    with pytest.raises(ValueError, match="soc_init"):
        optimize_airport_bess_dispatch(
            {
                "net_load_kw": [10.0],
                "import_prices_eur_per_kwh": [0.2],
                "capacity_kwh": 100.0,
                "soc_min": 0.2,
                "soc_max": 0.9,
                "soc_init": 0.1,
            }
        )
    with pytest.raises(ValueError, match="terminal SoC"):
        optimize_airport_bess_dispatch(
            {
                "net_load_kw": [10.0],
                "import_prices_eur_per_kwh": [0.2],
                "capacity_kwh": 100.0,
                "soc_min": 0.2,
                "soc_max": 0.9,
                "soc_init": 0.5,
                "soc_terminal_min": 0.1,
            }
        )
    with pytest.raises(ValueError, match="self_discharge_per_hour"):
        optimize_airport_bess_dispatch(
            {
                "net_load_kw": [10.0],
                "import_prices_eur_per_kwh": [0.2],
                "self_discharge_per_hour": 1.0,
            }
        )

    # Turnaround validation: invalid aircraft class, bad window, bool t_arr, PCA setpoint inversion, deadline infeasible
    with pytest.raises(ValueError, match="horizon or sequence"):
        calculate_turnaround_apron_loads({"ambient_temp_c": 15.0})
    with pytest.raises(ValueError, match="aircraft_class"):
        calculate_turnaround_apron_loads(
            {
                "horizon": 4,
                "turnarounds": [
                    {"aircraft_class": "supersonic", "t_arr": 0, "t_dep": 2}
                ],
            }
        )
    with pytest.raises(ValueError, match="integer"):
        calculate_turnaround_apron_loads(
            {
                "horizon": 4,
                "turnarounds": [
                    {"aircraft_class": "narrow_body", "t_arr": True, "t_dep": 2}
                ],
            }
        )
    with pytest.raises(ValueError, match="pca_heat_setpoint_c"):
        calculate_turnaround_apron_loads(
            {
                "horizon": 4,
                "turnarounds": [
                    {
                        "aircraft_class": "narrow_body",
                        "t_arr": 0,
                        "t_dep": 2,
                        "pca_heat_setpoint_c": 25.0,
                        "pca_cool_setpoint_c": 20.0,
                    }
                ],
            }
        )
    with pytest.raises(ValueError, match="deadline infeasible"):
        calculate_turnaround_apron_loads(
            {
                "horizon": 4,
                "turnarounds": [
                    {
                        "flight_id": "BAD-EV",
                        "aircraft_class": "regional_electric",
                        "t_arr": 0,
                        "t_dep": 1,
                        "energy_kwh": 500.0,
                        "p_max_kw": 200.0,
                    }
                ],
            }
        )

    # eGSE validation: invalid equipment type, target < init without V2G, deadline infeasible
    with pytest.raises(ValueError, match="equipment_type"):
        schedule_egse_and_aircraft_charging(
            {
                "import_prices_eur_per_kwh": [0.2, 0.2],
                "egse_sessions": [
                    {
                        "equipment_type": "hovercraft",
                        "t_arr": 0,
                        "t_dep": 2,
                        "battery_capacity_kwh": 100.0,
                        "soc_init": 0.2,
                        "soc_target": 0.8,
                        "p_charge_max_kw": 50.0,
                    }
                ],
            }
        )
    with pytest.raises(ValueError, match="v2g_enabled is False"):
        schedule_egse_and_aircraft_charging(
            {
                "import_prices_eur_per_kwh": [0.2, 0.2],
                "egse_sessions": [
                    {
                        "equipment_type": "pushback_tug",
                        "t_arr": 0,
                        "t_dep": 2,
                        "battery_capacity_kwh": 100.0,
                        "soc_init": 0.8,
                        "soc_target": 0.3,
                        "p_charge_max_kw": 50.0,
                    }
                ],
            }
        )
    with pytest.raises(ValueError, match="deadline infeasible"):
        schedule_egse_and_aircraft_charging(
            {
                "import_prices_eur_per_kwh": [0.2, 0.2],
                "egse_sessions": [
                    {
                        "equipment_type": "pushback_tug",
                        "t_arr": 0,
                        "t_dep": 1,
                        "battery_capacity_kwh": 200.0,
                        "soc_init": 0.1,
                        "soc_target": 0.9,
                        "p_charge_max_kw": 50.0,
                    }
                ],
            }
        )

    # Infeasible BESS problem (feeder cap below minimum possible load even at max discharge)
    with pytest.raises(ValueError, match="infeasible"):
        optimize_airport_bess_dispatch(
            {
                "net_load_kw": [500.0, 500.0],
                "import_prices_eur_per_kwh": [0.2, 0.2],
                "capacity_kwh": 200.0,
                "p_charge_max_kw": 100.0,
                "p_discharge_max_kw": 100.0,
                "soc_init": 0.5,
                "feeder_import_limit_kw": 300.0,
            }
        )

    # Zero-capacity BESS violating feeder cap
    with pytest.raises(ValueError, match="infeasible"):
        optimize_airport_bess_dispatch(
            {
                "net_load_kw": [200.0, 50.0],
                "import_prices_eur_per_kwh": [0.2, 0.2],
                "capacity_kwh": 0.0,
                "feeder_import_limit_kw": 100.0,
            }
        )

    # export_spread_eur_per_kwh derivation & soc_terminal_min > soc_terminal_max
    spread_res = optimize_airport_bess_dispatch(
        {
            "net_load_kw": [-50.0, 50.0],
            "import_prices_eur_per_kwh": [0.10, 0.20],
            "export_spread_eur_per_kwh": 0.05,
            "capacity_kwh": 0.0,
        }
    )
    assert spread_res["energy_cost_eur"] == pytest.approx(
        -50.0 * 0.05 + 50.0 * 0.20, abs=1e-12
    )

    with pytest.raises(ValueError, match="soc_terminal_min"):
        optimize_airport_bess_dispatch(
            {
                "net_load_kw": [10.0],
                "import_prices_eur_per_kwh": [0.2],
                "capacity_kwh": 100.0,
                "soc_min": 0.1,
                "soc_max": 0.9,
                "soc_init": 0.5,
                "soc_terminal_min": 0.7,
                "soc_terminal_max": 0.4,
            }
        )

    # Additional structural validation: bad bool flag, bad sequences, empty IDs, V2G bounds & infeasibility
    with pytest.raises(ValueError, match="bool"):
        calculate_turnaround_apron_loads({"horizon": 2, "allow_unserved_energy": "yes"})
    with pytest.raises(ValueError, match="sequence"):
        calculate_turnaround_apron_loads({"horizon": 2, "turnarounds": "not-a-seq"})
    with pytest.raises(ValueError, match="flight_id"):
        calculate_turnaround_apron_loads(
            {
                "horizon": 2,
                "turnarounds": [{"flight_id": "   ", "t_arr": 0, "t_dep": 1}],
            }
        )
    with pytest.raises(ValueError, match="non-empty"):
        calculate_turnaround_apron_loads({"ambient_temp_c": []})
    with pytest.raises(ValueError, match="sequence"):
        schedule_egse_and_aircraft_charging(
            {"import_prices_eur_per_kwh": [0.2, 0.2], "egse_sessions": "bad"}
        )
    with pytest.raises(ValueError, match="sequence"):
        schedule_egse_and_aircraft_charging(
            {
                "import_prices_eur_per_kwh": [0.2, 0.2],
                "aircraft_charging_sessions": "bad",
            }
        )
    with pytest.raises(ValueError, match="soc_min"):
        schedule_egse_and_aircraft_charging(
            {
                "import_prices_eur_per_kwh": [0.2, 0.2],
                "egse_sessions": [
                    {
                        "t_arr": 0,
                        "t_dep": 2,
                        "battery_capacity_kwh": 50.0,
                        "soc_min": 0.8,
                        "soc_max": 0.5,
                        "soc_init": 0.6,
                        "soc_target": 0.7,
                        "p_charge_max_kw": 25.0,
                    }
                ],
            }
        )
    with pytest.raises(ValueError, match="infeasible"):
        schedule_egse_and_aircraft_charging(
            {
                "import_prices_eur_per_kwh": [0.2, 0.2],
                "base_net_load_kw": [100.0, 100.0],
                "feeder_import_limit_kw": 100.0,
                "egse_sessions": [
                    {
                        "session_id": "V2G-INF",
                        "equipment_type": "pushback_tug",
                        "t_arr": 0,
                        "t_dep": 2,
                        "battery_capacity_kwh": 100.0,
                        "soc_init": 0.3,
                        "soc_target": 0.8,
                        "soc_min": 0.2,
                        "soc_max": 0.9,
                        "p_charge_max_kw": 40.0,
                        "p_discharge_max_kw": 40.0,
                        "v2g_enabled": True,
                    }
                ],
            }
        )
    # Same V2G infeasibility with allow_unserved_energy=True falls back gracefully
    v2g_fallback = schedule_egse_and_aircraft_charging(
        {
            "import_prices_eur_per_kwh": [0.2, 0.2],
            "base_net_load_kw": [100.0, 100.0],
            "feeder_import_limit_kw": 100.0,
            "allow_unserved_energy": True,
            "egse_sessions": [
                {
                    "session_id": "V2G-FB",
                    "equipment_type": "pushback_tug",
                    "t_arr": 0,
                    "t_dep": 2,
                    "battery_capacity_kwh": 100.0,
                    "soc_init": 0.3,
                    "soc_target": 0.8,
                    "soc_min": 0.2,
                    "soc_max": 0.9,
                    "p_charge_max_kw": 40.0,
                    "p_discharge_max_kw": 40.0,
                    "v2g_enabled": True,
                }
            ],
        }
    )
    assert len(v2g_fallback["sessions"]) == 1

    # Full microgrid infeasibility raises ValueError
    with pytest.raises(ValueError, match="infeasible"):
        simulate_airport_egse_microgrid(
            {
                "import_prices_eur_per_kwh": [0.2, 0.2],
                "terminal_base_load_kw": [500.0, 500.0],
                "feeder_import_limit_kw": 200.0,
                "bess": {
                    "capacity_kwh": 100.0,
                    "p_charge_max_kw": 50.0,
                    "p_discharge_max_kw": 50.0,
                    "soc_init": 0.5,
                },
            }
        )


# ---------------------------------------------------------------------------
# 8. Caller Immutability & AST Purity Checks
# ---------------------------------------------------------------------------


def test_caller_input_immutability_across_all_public_apis() -> None:
    """None of the public calculation functions may mutate caller input dicts/lists."""
    apron_in: dict[str, Any] = {
        "ambient_temp_c": [5.0, 20.0, 32.0, 15.0],
        "turnarounds": [
            {
                "flight_id": "IMM-1",
                "aircraft_class": "regional_electric",
                "t_arr": 0,
                "t_dep": 3,
                "energy_kwh": 150.0,
                "p_max_kw": 100.0,
            }
        ],
    }
    apron_snap = copy.deepcopy(apron_in)
    calculate_turnaround_apron_loads(apron_in)
    assert apron_in == apron_snap

    sched_in: dict[str, Any] = {
        "import_prices_eur_per_kwh": [0.30, 0.10, 0.20, 0.15],
        "base_net_load_kw": [50.0, 40.0, 60.0, 30.0],
        "egse_sessions": [
            {
                "session_id": "S1",
                "equipment_type": "baggage_tractor",
                "t_arr": 0,
                "t_dep": 4,
                "battery_capacity_kwh": 80.0,
                "soc_init": 0.3,
                "soc_target": 0.8,
                "p_charge_max_kw": 40.0,
            }
        ],
    }
    sched_snap = copy.deepcopy(sched_in)
    schedule_egse_and_aircraft_charging(sched_in)
    assert sched_in == sched_snap

    bess_in: dict[str, Any] = {
        "net_load_kw": [120.0, -50.0, 200.0, 80.0],
        "import_prices_eur_per_kwh": [0.25, -0.05, 0.35, 0.15],
        "capacity_kwh": 300.0,
        "p_charge_max_kw": 100.0,
        "p_discharge_max_kw": 100.0,
        "soc_init": 0.5,
        "peak_demand_charge_eur_per_kw": 10.0,
    }
    bess_snap = copy.deepcopy(bess_in)
    optimize_airport_bess_dispatch(bess_in)
    assert bess_in == bess_snap

    sim_in: dict[str, Any] = {
        "import_prices_eur_per_kwh": [0.25, 0.10, 0.35, 0.15],
        "pv_generation_kw": [0.0, 120.0, 60.0, 0.0],
        "ambient_temp_c": [10.0, 22.0, 30.0, 15.0],
        "turnarounds": copy.deepcopy(apron_in["turnarounds"]),
        "egse_sessions": copy.deepcopy(sched_in["egse_sessions"]),
        "bess": {
            "capacity_kwh": 300.0,
            "p_charge_max_kw": 100.0,
            "p_discharge_max_kw": 100.0,
            "soc_init": 0.5,
        },
        "peak_demand_charge_eur_per_kw": 10.0,
    }
    sim_snap = copy.deepcopy(sim_in)
    simulate_airport_egse_microgrid(sim_in)
    assert sim_in == sim_snap


def test_module_ast_purity_allowed_imports_and_no_bare_sum() -> None:
    """Enforce stdlib + SciPy LP imports only, zero bare sum(), and zero IO calls."""
    module_path = (
        Path(__file__).resolve().parents[3]
        / "app"
        / "services"
        / "calculations"
        / "airport_egse_microgrid.py"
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
        "scipy.optimize",
        "scipy.sparse",
    }
    forbidden_calls = {"sum", "open", "print", "eval", "exec", "__import__", "input"}

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name in allowed_imports, f"Disallowed import: {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            assert node.module in allowed_imports, (
                f"Disallowed from-import: {node.module}"
            )
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                assert node.func.id not in forbidden_calls, (
                    f"Disallowed call '{node.func.id}' at line {node.lineno}"
                )


def test_regression_r16_verifier_cumulative_renorm_overflow_and_underflow() -> None:
    """Regressions for PR #302 Verifier: retire decoupled segments during renormalization."""
    # Case 1: 1e-323 < prod(gamma_t) < 1e-308 must not overflow seg_phys_per_unit to inf
    res_overflow = optimize_airport_bess_dispatch(
        {
            "net_load_kw": [-1.0] * 105,
            "import_prices_eur_per_kwh": [-0.10] * 105,
            "export_prices_eur_per_kwh": [-0.10] * 105,
            "dt_hours": 10.0,
            "self_discharge_per_hour": 0.50,
            "feeder_export_limit_kw": 0.0,
            "capacity_kwh": 1000.0,
            "p_charge_max_kw": 2.0,
            "p_discharge_max_kw": 2.0,
            "soc_init": 0.50,
            "soc_min": 0.0,
            "soc_max": 1.0,
        }
    )
    assert math.isfinite(res_overflow["total_cost_eur"])

    # Case 2: prod(gamma_t) < 5e-324 must commit decoupled negative-slope segments
    res_underflow = optimize_airport_bess_dispatch(
        {
            "net_load_kw": [-1.0] + [0.0] * 7199,
            "import_prices_eur_per_kwh": [-0.10] + [0.20] * 7199,
            "export_prices_eur_per_kwh": [-0.10] + [0.10] * 7199,
            "dt_hours": 1.0,
            "self_discharge_per_hour": 0.10,
            "feeder_export_limit_kw": 0.0,
            "eta_charge": 1.0,
            "eta_discharge": 1.0,
            "capacity_kwh": 1000.0,
            "p_charge_max_kw": 2.0,
            "p_discharge_max_kw": 2.0,
            "soc_init": 0.50,
            "soc_min": 0.0,
            "soc_max": 1.0,
        }
    )
    assert res_underflow["bess_charge_kw"][0] == pytest.approx(2.0, abs=1e-6)
    assert res_underflow["total_cost_eur"] == pytest.approx(-0.10, abs=1e-6)


@pytest.mark.parametrize("variant", ["aircraft", "v2g_egse"])
def test_regression_sessions_leave_feeder_headroom_for_mandatory_bess_charging(
    variant: str,
) -> None:
    """Sessions must not take the feeder headroom the BESS needs to reach soc_terminal_min.

    The BESS must gain 30 kWh (soc 0.2 -> 0.5) at <= 20 kW over two 1 h steps, so it
    needs >= 10 kW of import headroom at t=0. Charging the 60 kWh session as cheaply as
    possible ([50, 10]) fills t=0 to the 100 kW cap and leaves the BESS 20 kWh short,
    yet [40, 20] + BESS [10, 20] is feasible.
    """
    params: dict[str, Any] = {
        "import_prices_eur_per_kwh": [0.10, 0.30],
        "terminal_base_load_kw": [50.0, 50.0],
        "feeder_import_limit_kw": 100.0,
        "bess": {
            "capacity_kwh": 100.0,
            "p_charge_max_kw": 20.0,
            "p_discharge_max_kw": 20.0,
            "soc_init": 0.20,
            "soc_min": 0.10,
            "soc_max": 0.90,
            "soc_terminal_min": 0.50,
            "eta_charge": 1.0,
            "eta_discharge": 1.0,
        },
    }
    if variant == "aircraft":
        params["aircraft_charging_sessions"] = [
            {
                "session_id": "AC-RESERVE",
                "t_arr": 0,
                "t_dep": 2,
                "energy_kwh": 60.0,
                "p_max_kw": 50.0,
                "charge_efficiency": 1.0,
            }
        ]
    else:
        params["egse_sessions"] = [
            {
                "session_id": "V2G-RESERVE",
                "equipment_type": "pushback_tug",
                "t_arr": 0,
                "t_dep": 2,
                "battery_capacity_kwh": 100.0,
                "soc_init": 0.30,
                "soc_target": 0.90,
                "soc_min": 0.10,
                "soc_max": 0.95,
                "p_charge_max_kw": 50.0,
                "p_discharge_max_kw": 50.0,
                "charge_efficiency": 1.0,
                "discharge_efficiency": 1.0,
                "v2g_enabled": True,
            }
        ]

    res = simulate_airport_egse_microgrid(params)

    assert max(res["profiles"]["flexible_grid_import_kw"]) <= 100.0 + 1e-9
    assert res["kpis"]["unserved_turnaround_energy_kwh"] == 0.0
    assert res["flexible"]["bess_dispatch"]["soc_trajectory"][-1] >= 0.50 - 1e-9


def test_regression_bess_charging_reserve_leaves_late_fixed_window_sessions_room() -> (
    None
):
    """BESS charging must move early when late fixed-window sessions need the headroom.

    Headroom is [30, 50, 30] kW. S1 + S2 need 25 kWh in the last step, so the BESS
    (10 kWh -> 30 kWh at <= 10 kW) can take at most 5 kW there: a feasible plan is
    S0 [20, 44], S1 + S2 [25] at t=2 and BESS [10, 5, 5] (grid [100, 99, 100]).
    Charging the BESS as late as possible ([0, 10, 10]) leaves S1 + S2 only 20 kW.
    """
    res = simulate_airport_egse_microgrid(
        {
            "import_prices_eur_per_kwh": [0.158, 0.278, 0.103],
            "terminal_base_load_kw": [70.0, 50.0, 70.0],
            "feeder_import_limit_kw": 100.0,
            "aircraft_charging_sessions": [
                {
                    "session_id": "S0",
                    "t_arr": 0,
                    "t_dep": 2,
                    "energy_kwh": 64.0,
                    "p_max_kw": 50.0,
                    "charge_efficiency": 1.0,
                },
                {
                    "session_id": "S1",
                    "t_arr": 2,
                    "t_dep": 3,
                    "energy_kwh": 16.0,
                    "p_max_kw": 30.0,
                    "charge_efficiency": 1.0,
                },
                {
                    "session_id": "S2",
                    "t_arr": 2,
                    "t_dep": 3,
                    "energy_kwh": 9.0,
                    "p_max_kw": 20.0,
                    "charge_efficiency": 1.0,
                },
            ],
            "bess": {
                "capacity_kwh": 100.0,
                "p_charge_max_kw": 10.0,
                "p_discharge_max_kw": 20.0,
                "soc_init": 0.10,
                "soc_min": 0.10,
                "soc_max": 0.90,
                "soc_terminal_min": 0.30,
                "eta_charge": 1.0,
                "eta_discharge": 1.0,
            },
        }
    )

    assert max(res["profiles"]["flexible_grid_import_kw"]) <= 100.0 + 1e-9
    assert res["kpis"]["unserved_turnaround_energy_kwh"] == 0.0
    assert res["flexible"]["bess_dispatch"]["soc_trajectory"][-1] >= 0.30 - 1e-9


def test_regression_bess_discharges_for_capped_session_then_recharges_to_terminal() -> (
    None
):
    """The BESS reserve may be negative: it discharges to cover a session the feeder can't.

    At t=4 the feeder leaves 30 kW but S0 needs 46 kWh, so the BESS must discharge
    16 kWh there and still end at 40 kWh. It therefore has to gain 46 kWh at <= 20 kW
    before t=4, which works only if S2 leaves it room in steps 1-3.
    """
    res = simulate_airport_egse_microgrid(
        {
            "import_prices_eur_per_kwh": [0.372, 0.338, 0.06, 0.068, 0.384],
            "terminal_base_load_kw": [70.0, 30.0, 50.0, 30.0, 70.0],
            "feeder_import_limit_kw": 100.0,
            "aircraft_charging_sessions": [
                {
                    "session_id": "S0",
                    "t_arr": 4,
                    "t_dep": 5,
                    "energy_kwh": 46.0,
                    "p_max_kw": 50.0,
                    "charge_efficiency": 1.0,
                },
                {
                    "session_id": "S1",
                    "t_arr": 2,
                    "t_dep": 3,
                    "energy_kwh": 18.0,
                    "p_max_kw": 20.0,
                    "charge_efficiency": 1.0,
                },
                {
                    "session_id": "S2",
                    "t_arr": 0,
                    "t_dep": 3,
                    "energy_kwh": 79.0,
                    "p_max_kw": 50.0,
                    "charge_efficiency": 1.0,
                },
            ],
            "bess": {
                "capacity_kwh": 100.0,
                "p_charge_max_kw": 20.0,
                "p_discharge_max_kw": 20.0,
                "soc_init": 0.10,
                "soc_min": 0.10,
                "soc_max": 0.90,
                "soc_terminal_min": 0.40,
                "eta_charge": 1.0,
                "eta_discharge": 1.0,
            },
        }
    )

    assert max(res["profiles"]["flexible_grid_import_kw"]) <= 100.0 + 1e-9
    assert res["kpis"]["unserved_turnaround_energy_kwh"] == 0.0
    assert res["flexible"]["bess_dispatch"]["soc_trajectory"][-1] >= 0.40 - 1e-9


def test_regression_lossy_bess_reserve_falls_back_to_late_charging() -> None:
    """A self-discharging BESS still reaches its terminal SoC when sessions crowd the feeder.

    The conservative charge-only reserve over-counts self-discharge (0.2/h) and rejects
    this case, while charging only what the SoC floor forces, as late as possible
    (BESS ~[2.9, 10, 10, 10] kW), leaves A0 enough headroom.
    """
    res = simulate_airport_egse_microgrid(
        {
            "import_prices_eur_per_kwh": [0.351, 0.39, 0.399, 0.26],
            "terminal_base_load_kw": [30.0, 70.0, 70.0, 30.0],
            "feeder_import_limit_kw": 100.0,
            "aircraft_charging_sessions": [
                {
                    "session_id": "A0",
                    "t_arr": 1,
                    "t_dep": 4,
                    "energy_kwh": 76.0,
                    "p_max_kw": 50.0,
                    "charge_efficiency": 0.95,
                }
            ],
            "bess": {
                "capacity_kwh": 100.0,
                "p_charge_max_kw": 10.0,
                "p_discharge_max_kw": 20.0,
                "soc_init": 0.10,
                "soc_min": 0.10,
                "soc_max": 0.90,
                "soc_terminal_min": 0.30,
                "eta_charge": 1.0,
                "eta_discharge": 1.0,
                "self_discharge_per_hour": 0.2,
            },
        }
    )

    assert max(res["profiles"]["flexible_grid_import_kw"]) <= 100.0 + 1e-9
    assert res["kpis"]["unserved_turnaround_energy_kwh"] == 0.0
    assert res["flexible"]["bess_dispatch"]["soc_trajectory"][-1] >= 0.30 - 1e-9


@pytest.mark.parametrize("e0_v2g_enabled", [False, True])
def test_regression_v2g_session_shares_feeder_headroom_with_unidirectional_session(
    e0_v2g_enabled: bool,
) -> None:
    """Enabling V2G must not turn a feasible charge-only schedule infeasible.

    The feeder leaves 20 kW per step. E1 (13.6 kWh over t=[1,3)) is scheduled first and
    takes the cheap t=1, leaving E0 (33 kWh over t=[0,2) at <= 20 kW) short. Charge-only
    E0 = [20, 13], E1 = [7, 6.6] fits (grid [90, 90, 76.6]).
    """

    def _session(
        sid: str, t_arr: int, t_dep: int, soc_target: float, v2g: bool
    ) -> dict[str, Any]:
        return {
            "session_id": sid,
            "equipment_type": "pushback_tug",
            "t_arr": t_arr,
            "t_dep": t_dep,
            "battery_capacity_kwh": 100.0,
            "soc_init": 0.40,
            "soc_target": soc_target,
            "soc_min": 0.10,
            "soc_max": 0.95,
            "p_charge_max_kw": 20.0,
            "p_discharge_max_kw": 20.0,
            "charge_efficiency": 1.0,
            "discharge_efficiency": 1.0,
            "v2g_enabled": v2g,
        }

    res = simulate_airport_egse_microgrid(
        {
            "import_prices_eur_per_kwh": [0.201, 0.053, 0.358],
            "terminal_base_load_kw": [70.0, 70.0, 70.0],
            "feeder_import_limit_kw": 90.0,
            "egse_sessions": [
                _session("E0", 0, 2, 0.73, e0_v2g_enabled),
                _session("E1", 1, 3, 0.536, False),
            ],
        }
    )

    assert max(res["profiles"]["flexible_grid_import_kw"]) <= 90.0 + 1e-9
    assert res["kpis"]["unserved_turnaround_energy_kwh"] == 0.0
    assert math.fsum(res["profiles"]["flexible_egse_kw"]) == pytest.approx(
        33.0 + 13.6, abs=1e-6
    )


def test_regression_v2g_charge_only_fallback_never_breaks_export_cap() -> None:
    """The joint charge-only V2G fallback must not return a schedule over the export cap.

    PV leaves -60 kW at t=1 under an export cap of 0. The V2G solver fails, and the
    charge-only re-allocation charges E0 + E1 only 37.8 kWh there, leaving 22.2 kW of
    export. The scheduler must raise or return a cap-compliant schedule, never that one.
    """

    def _v2g(sid: str, soc_target: float, p_max_kw: float) -> dict[str, Any]:
        return {
            "session_id": sid,
            "equipment_type": "pushback_tug",
            "t_arr": 1,
            "t_dep": 2,
            "battery_capacity_kwh": 100.0,
            "soc_init": 0.40,
            "soc_target": soc_target,
            "soc_min": 0.10,
            "soc_max": 0.95,
            "p_charge_max_kw": p_max_kw,
            "p_discharge_max_kw": p_max_kw,
            "charge_efficiency": 1.0,
            "discharge_efficiency": 1.0,
            "v2g_enabled": True,
        }

    try:
        res = schedule_egse_and_aircraft_charging(
            {
                "import_prices_eur_per_kwh": [0.295, 0.05],
                "base_net_load_kw": [50.0, -60.0],
                "feeder_import_limit_kw": 100.0,
                "feeder_export_limit_kw": 0.0,
                "egse_sessions": [_v2g("E0", 0.477, 20.0), _v2g("E1", 0.701, 40.0)],
            }
        )
    except ValueError:
        return
    assert min(res["flexible_total_net_load_kw"]) >= -1e-9


# Saved verifier cases (issue #443): feasible, but every heuristic candidate failed.
_ISSUE_443_PV_EXPORT_RELIEF: dict[str, Any] = {
    "import_prices_eur_per_kwh": [0.084, 0.075, 0.257],
    "terminal_base_load_kw": [70.0, 30.0, 30.0],
    "feeder_import_limit_kw": 100.0,
    "aircraft_charging_sessions": [
        {
            "session_id": "A0",
            "t_arr": 1,
            "t_dep": 2,
            "energy_kwh": 19.0,
            "p_max_kw": 20.0,
            "charge_efficiency": 1.0,
        },
        {
            "session_id": "A1",
            "t_arr": 1,
            "t_dep": 2,
            "energy_kwh": 42.0,
            "p_max_kw": 50.0,
            "charge_efficiency": 1.0,
        },
    ],
    "egse_sessions": [
        {
            "session_id": "E0",
            "equipment_type": "pushback_tug",
            "t_arr": 2,
            "t_dep": 3,
            "battery_capacity_kwh": 100.0,
            "soc_init": 0.4,
            "soc_target": 0.649,
            "soc_min": 0.1,
            "soc_max": 0.95,
            "p_charge_max_kw": 40.0,
            "p_discharge_max_kw": 40.0,
            "charge_efficiency": 1.0,
            "discharge_efficiency": 1.0,
            "v2g_enabled": True,
        },
        {
            "session_id": "E1",
            "equipment_type": "pushback_tug",
            "t_arr": 2,
            "t_dep": 3,
            "battery_capacity_kwh": 100.0,
            "soc_init": 0.4,
            "soc_target": 0.553,
            "soc_min": 0.1,
            "soc_max": 0.95,
            "p_charge_max_kw": 20.0,
            "p_discharge_max_kw": 20.0,
            "charge_efficiency": 1.0,
            "discharge_efficiency": 1.0,
            "v2g_enabled": True,
        },
    ],
    "pv_generation_kw": [40.0, 120.0, 120.0],
    "feeder_export_limit_kw": 20.0,
    "bess": {
        "capacity_kwh": 100.0,
        "p_charge_max_kw": 10.0,
        "p_discharge_max_kw": 20.0,
        "soc_init": 0.3,
        "soc_min": 0.1,
        "soc_max": 0.9,
        "soc_terminal_min": 0.5,
        "eta_charge": 1.0,
        "eta_discharge": 1.0,
        "self_discharge_per_hour": 0.0,
    },
}
_ISSUE_443_V2G_DISCHARGE: dict[str, Any] = {
    "import_prices_eur_per_kwh": [0.265, 0.175],
    "terminal_base_load_kw": [70.0, 50.0],
    "feeder_import_limit_kw": 100.0,
    "aircraft_charging_sessions": [
        {
            "session_id": "A0",
            "t_arr": 0,
            "t_dep": 1,
            "energy_kwh": 43.0,
            "p_max_kw": 50.0,
            "charge_efficiency": 1.0,
        },
        {
            "session_id": "A1",
            "t_arr": 1,
            "t_dep": 2,
            "energy_kwh": 13.0,
            "p_max_kw": 20.0,
            "charge_efficiency": 1.0,
        },
    ],
    "egse_sessions": [
        {
            "session_id": "E0",
            "equipment_type": "pushback_tug",
            "t_arr": 0,
            "t_dep": 2,
            "battery_capacity_kwh": 100.0,
            "soc_init": 0.2,
            "soc_target": 0.41,
            "soc_min": 0.1,
            "soc_max": 0.95,
            "p_charge_max_kw": 40.0,
            "p_discharge_max_kw": 40.0,
            "charge_efficiency": 1.0,
            "discharge_efficiency": 1.0,
            "v2g_enabled": True,
        }
    ],
    "bess": {
        "capacity_kwh": 100.0,
        "p_charge_max_kw": 20.0,
        "p_discharge_max_kw": 10.0,
        "soc_init": 0.3,
        "soc_min": 0.1,
        "soc_max": 0.9,
        "soc_terminal_min": 0.1,
        "eta_charge": 1.0,
        "eta_discharge": 1.0,
        "self_discharge_per_hour": 0.0,
    },
}
_ISSUE_443_LOSSY_BESS_RESERVE: dict[str, Any] = {
    "import_prices_eur_per_kwh": [0.353, 0.241, 0.384],
    "terminal_base_load_kw": [50.0, 70.0, 30.0],
    "feeder_import_limit_kw": 100.0,
    "aircraft_charging_sessions": [
        {
            "session_id": "A0",
            "t_arr": 1,
            "t_dep": 3,
            "energy_kwh": 46.0,
            "p_max_kw": 30.0,
            "charge_efficiency": 1.0,
        }
    ],
    "egse_sessions": [],
    "bess": {
        "capacity_kwh": 100.0,
        "p_charge_max_kw": 20.0,
        "p_discharge_max_kw": 10.0,
        "soc_init": 0.3,
        "soc_min": 0.1,
        "soc_max": 0.9,
        "soc_terminal_min": 0.5,
        "eta_charge": 0.95,
        "eta_discharge": 0.95,
        "self_discharge_per_hour": 0.2,
    },
}
_ISSUE_443_SCHED_EXPORT_CAP: dict[str, Any] = {
    "import_prices_eur_per_kwh": [0.232, 0.101],
    "base_net_load_kw": [-60.0, -60.0],
    "feeder_import_limit_kw": 100.0,
    "aircraft_charging_sessions": [],
    "egse_sessions": [
        {
            "session_id": "E0",
            "equipment_type": "pushback_tug",
            "t_arr": 1,
            "t_dep": 2,
            "battery_capacity_kwh": 100.0,
            "soc_init": 0.2,
            "soc_target": 0.432,
            "soc_min": 0.1,
            "soc_max": 0.95,
            "p_charge_max_kw": 40.0,
            "p_discharge_max_kw": 40.0,
            "charge_efficiency": 1.0,
            "discharge_efficiency": 1.0,
            "v2g_enabled": True,
            "degradation_eur_per_kwh": 0.02,
        },
        {
            "session_id": "E1",
            "equipment_type": "pushback_tug",
            "t_arr": 1,
            "t_dep": 2,
            "battery_capacity_kwh": 100.0,
            "soc_init": 0.4,
            "soc_target": 0.561,
            "soc_min": 0.1,
            "soc_max": 0.95,
            "p_charge_max_kw": 20.0,
            "p_discharge_max_kw": 20.0,
            "charge_efficiency": 1.0,
            "discharge_efficiency": 1.0,
            "v2g_enabled": True,
            "degradation_eur_per_kwh": 0.02,
        },
        {
            "session_id": "E2",
            "equipment_type": "pushback_tug",
            "t_arr": 0,
            "t_dep": 2,
            "battery_capacity_kwh": 100.0,
            "soc_init": 0.2,
            "soc_target": 0.802,
            "soc_min": 0.1,
            "soc_max": 0.95,
            "p_charge_max_kw": 40.0,
            "p_discharge_max_kw": 40.0,
            "charge_efficiency": 1.0,
            "discharge_efficiency": 1.0,
            "v2g_enabled": False,
            "degradation_eur_per_kwh": 0.0,
        },
    ],
    "feeder_export_limit_kw": 20.0,
}
_ISSUE_443_SCHED_EXPORT_RELIEF: dict[str, Any] = {
    "import_prices_eur_per_kwh": [0.151, 0.136, 0.289, 0.382, 0.369, 0.209],
    "base_net_load_kw": [0.0, 50.0, 70.0, 30.0, -60.0, 50.0],
    "feeder_import_limit_kw": 100.0,
    "aircraft_charging_sessions": [
        {
            "session_id": "A0",
            "t_arr": 1,
            "t_dep": 6,
            "energy_kwh": 48.0,
            "p_max_kw": 50.0,
            "charge_efficiency": 1.0,
        }
    ],
    "egse_sessions": [
        {
            "session_id": "E0",
            "equipment_type": "pushback_tug",
            "t_arr": 1,
            "t_dep": 2,
            "battery_capacity_kwh": 100.0,
            "soc_init": 0.4,
            "soc_target": 0.651,
            "soc_min": 0.1,
            "soc_max": 0.95,
            "p_charge_max_kw": 40.0,
            "p_discharge_max_kw": 40.0,
            "charge_efficiency": 1.0,
            "discharge_efficiency": 1.0,
            "v2g_enabled": True,
            "degradation_eur_per_kwh": 0.0,
        }
    ],
    "feeder_export_limit_kw": 50.0,
}


def _assert_microgrid_schedule_feasible(
    params: dict[str, Any], res: dict[str, Any]
) -> None:
    """Every session served, feeder caps and BESS SoC/terminal bounds respected."""
    assert res["kpis"]["unserved_turnaround_energy_kwh"] <= 1e-9
    assert max(res["profiles"]["flexible_grid_import_kw"]) <= (
        params["feeder_import_limit_kw"] + 1e-6
    )
    if "feeder_export_limit_kw" in params:
        assert max(res["profiles"]["flexible_grid_export_kw"]) <= (
            params["feeder_export_limit_kw"] + 1e-6
        )
    dispatch = res["flexible"]["bess_dispatch"]
    soc = dispatch["soc_trajectory"]
    assert min(soc[1:]) >= dispatch["effective_soc_min"] - 1e-9
    assert max(soc) <= params["bess"]["soc_max"] + 1e-9
    assert soc[-1] >= params["bess"]["soc_terminal_min"] - 1e-9


def test_regression_bess_absorbs_pv_export_the_heuristics_cannot_place() -> None:
    """Issue #443 (export relief): PV exceeds the 20 kW export cap at t=1 and t=2.

    The sessions and the BESS must absorb the surplus. A cap-compliant schedule
    exists (without the export cap the heuristics already find one), yet every
    heuristic candidate fails under the cap; the exact joint LP must not.
    """
    params = copy.deepcopy(_ISSUE_443_PV_EXPORT_RELIEF)
    res = simulate_airport_egse_microgrid(params)
    _assert_microgrid_schedule_feasible(params, res)


def test_regression_v2g_session_discharges_to_serve_other_sessions() -> None:
    """Issue #443 (V2G discharge): A0 needs 43 kW at t=0 on top of 70 kW base load.

    The feeder (100 kW) plus BESS (10 kW) cannot cover it, so E0 must discharge at
    t=0 and recharge at t=1. Charge-only V2G is infeasible; the joint LP is not.
    """
    params = copy.deepcopy(_ISSUE_443_V2G_DISCHARGE)
    res = simulate_airport_egse_microgrid(params)
    _assert_microgrid_schedule_feasible(params, res)
    (v2g,) = [s for s in res["flexible"]["charging_sessions"] if s["v2g_enabled"]]
    assert v2g["discharge_kw"][0] > 1e-6
    assert v2g["unserved_energy_kwh"] <= 1e-9

    no_discharge = copy.deepcopy(params)
    no_discharge["egse_sessions"][0]["p_discharge_max_kw"] = 0.0
    with pytest.raises(ValueError):
        simulate_airport_egse_microgrid(no_discharge)


def test_regression_lossy_bess_terminal_soc_with_session_found_by_joint_lp() -> None:
    """Issue #443 (lossy coupling): 20 %/h self-discharge and eta = 0.95 BESS.

    The BESS must climb from 30 % to 50 % SoC while A0 shares the 100 kW feeder;
    every heuristic candidate fails, the exact joint LP does not.
    """
    params = copy.deepcopy(_ISSUE_443_LOSSY_BESS_RESERVE)
    res = simulate_airport_egse_microgrid(params)
    _assert_microgrid_schedule_feasible(params, res)


def test_regression_scheduler_returns_export_compliant_schedule_when_one_exists() -> (
    None
):
    """Issue #443: base load exports 60 kW against a 20 kW cap at both steps.

    Sessions can absorb 40 kW at each step, so a compliant schedule exists. The
    heuristic returned one exporting beyond the cap; the scheduler must return the
    compliant one with every target met.
    """
    res = schedule_egse_and_aircraft_charging(
        copy.deepcopy(_ISSUE_443_SCHED_EXPORT_CAP)
    )
    assert min(res["flexible_total_net_load_kw"]) >= -20.0 - 1e-6
    assert max(res["flexible_total_net_load_kw"]) <= 100.0 + 1e-6
    assert res["unserved_turnaround_energy_kwh"] <= 1e-9


def test_regression_scheduler_places_session_charging_under_pv_export() -> None:
    """Issue #443: 60 kW of PV export at t=4 against a 50 kW export cap.

    A0 must draw at least 10 kW at t=4 while E0 reaches its target at t=1; the
    heuristic raised, the exact joint LP schedules both within the caps.
    """
    res = schedule_egse_and_aircraft_charging(
        copy.deepcopy(_ISSUE_443_SCHED_EXPORT_RELIEF)
    )
    net = res["flexible_total_net_load_kw"]
    assert min(net) >= -50.0 - 1e-6
    assert max(net) <= 100.0 + 1e-6
    assert res["unserved_turnaround_energy_kwh"] <= 1e-9


def test_regression_reserve_search_survives_self_discharge_retention_underflow() -> (
    None
):
    """0.2**k underflows to 0.0 after ~460 steps at 80 %/h self-discharge.

    The lossy reserve model divided by that product (ZeroDivisionError). The
    instance is infeasible (A0 takes all feeder headroom in the last two steps, so
    the BESS cannot hold 50 % SoC at the end): it must raise ``ValueError``.
    """
    horizon = 470
    with pytest.raises(ValueError, match="infeasible"):
        simulate_airport_egse_microgrid(
            {
                "import_prices_eur_per_kwh": [0.2] * horizon,
                "terminal_base_load_kw": [50.0] * horizon,
                "feeder_import_limit_kw": 100.0,
                "aircraft_charging_sessions": [
                    {
                        "session_id": "A0",
                        "t_arr": horizon - 2,
                        "t_dep": horizon,
                        "energy_kwh": 100.0,
                        "p_max_kw": 50.0,
                        "charge_efficiency": 1.0,
                    }
                ],
                "bess": {
                    "capacity_kwh": 200.0,
                    "p_charge_max_kw": 90.0,
                    "p_discharge_max_kw": 90.0,
                    "soc_init": 0.5,
                    "soc_min": 0.1,
                    "soc_max": 0.9,
                    "soc_terminal_min": 0.5,
                    "eta_charge": 1.0,
                    "eta_discharge": 1.0,
                    "self_discharge_per_hour": 0.8,
                },
            }
        )
