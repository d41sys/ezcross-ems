"""Unit, HiGHS LP parity, fuzz, and 35,040-step annual tests for urban_public_flexibility."""

from __future__ import annotations

import math
import random
from typing import Any

import numpy as np
import pytest
from scipy.optimize import linprog  # type: ignore[import-untyped]

from app.services.calculations.urban_public_flexibility import (
    EN13201_M_CLASSES,
    EN13201_P_CLASSES,
    _invert_led_driver_power_w,
    calculate_led_driver_power_w,
    calculate_street_lighting_flexibility,
    calculate_swap_cabinet_flexibility,
    calculate_urban_public_flexibility,
    compute_solar_elevation_series,
)

# ---------------------------------------------------------------------------
# Independent HiGHS LP reference solver for exact parity verification
# ---------------------------------------------------------------------------


def _solve_joint_reference_lp(
    *,
    n_steps: int,
    dt_hours: float,
    p_l_max_kw: list[float],
    r_l_max_kw: list[float],
    c_dr_eur_kwh: list[float],
    pv_kw: list[float],
    allow_pv_curtailment: bool,
    imp_cap_kw: list[float],
    exp_cap_kw: list[float],
    pi_imp: list[float],
    pi_exp: list[float],
    p_c_cap_kw: list[float],
    eta_c: float,
    alpha: float,
    s_init: float,
    s_min: list[float],
    s_max: list[float],
    demands_kwh: list[float],
    q_max_kwh: list[float],
    c_short_eur_kwh: float,
) -> float:
    """Solve the exact joint municipal feeder + swap-cabinet LP via SciPy HiGHS.

    Variables per step t in 0..T-1 (7 variables per step):
      0: s_{t+1}    (stored pack energy at end of step t, kWh)
      1: p_c[t]     (cabinet AC charge power, kW)
      2: q[t]       (unserved swap energy / shortage, kWh)
      3: r_L[t]     (lighting DR curtailment below adaptive schedule, kW)
      4: p_imp[t]   (municipal feeder grid import, kW)
      5: p_exp[t]   (municipal feeder grid export, kW)
      6: p_curt[t]  (local PV curtailment, kW)
    """
    n_vars = 7 * n_steps
    c = np.zeros(n_vars, dtype=float)
    bounds: list[tuple[float, float]] = []

    for t in range(n_steps):
        base = 7 * t
        c[base + 2] = c_short_eur_kwh
        c[base + 3] = c_dr_eur_kwh[t] * dt_hours
        c[base + 4] = pi_imp[t] * dt_hours
        c[base + 5] = -pi_exp[t] * dt_hours

        bounds.append((s_min[t + 1], s_max[t + 1]))  # s_{t+1}
        bounds.append((0.0, p_c_cap_kw[t]))  # p_c
        bounds.append((0.0, q_max_kwh[t]))  # q
        bounds.append((0.0, r_l_max_kw[t]))  # r_L
        bounds.append((0.0, imp_cap_kw[t]))  # p_imp
        bounds.append((0.0, exp_cap_kw[t]))  # p_exp
        bounds.append((0.0, pv_kw[t] if allow_pv_curtailment else 0.0))  # p_curt

    # 2 equality constraints per step:
    # (1) s_{t+1} - alpha * s_t - eta_c * dt * p_c[t] - q[t] = -demands_kwh[t]
    # (2) p_imp[t] - p_exp[t] + r_L[t] - p_c[t] - p_curt[t] = p_l_max_kw[t] - pv_kw[t]
    a_eq = np.zeros((2 * n_steps, n_vars), dtype=float)
    b_eq = np.zeros(2 * n_steps, dtype=float)
    energy_per_kw = eta_c * dt_hours

    for t in range(n_steps):
        base = 7 * t
        row_soc = 2 * t
        a_eq[row_soc, base + 0] = 1.0
        a_eq[row_soc, base + 1] = -energy_per_kw
        a_eq[row_soc, base + 2] = -1.0
        if t == 0:
            b_eq[row_soc] = alpha * s_init - demands_kwh[t]
        else:
            a_eq[row_soc, 7 * (t - 1) + 0] = -alpha
            b_eq[row_soc] = -demands_kwh[t]

        row_bal = 2 * t + 1
        a_eq[row_bal, base + 4] = 1.0  # p_imp
        a_eq[row_bal, base + 5] = -1.0  # -p_exp
        a_eq[row_bal, base + 3] = 1.0  # +r_L
        a_eq[row_bal, base + 1] = -1.0  # -p_c
        a_eq[row_bal, base + 6] = -1.0  # -p_curt
        b_eq[row_bal] = p_l_max_kw[t] - pv_kw[t]

    res = linprog(c, A_eq=a_eq, b_eq=b_eq, bounds=bounds, method="highs")
    assert res.success, f"Reference HiGHS LP failed: {res.message}"
    return float(res.fun)


# ---------------------------------------------------------------------------
# 1. Astronomical twilight & LED driver tests
# ---------------------------------------------------------------------------


def test_solar_elevation_seasonal_and_polar_behavior() -> None:
    winter = compute_solar_elevation_series(
        {
            "n_steps": 24,
            "dt_hours": 1.0,
            "latitude_deg": 51.4416,
            "longitude_deg": 5.4697,
            "day_of_year": 355,
            "start_hour_utc": 0.0,
        }
    )
    summer = compute_solar_elevation_series(
        {
            "n_steps": 24,
            "dt_hours": 1.0,
            "latitude_deg": 51.4416,
            "longitude_deg": 5.4697,
            "day_of_year": 172,
            "start_hour_utc": 0.0,
        }
    )
    assert winter["dark_hours"] > summer["dark_hours"]
    assert 12.0 <= winter["dark_hours"] <= 18.0
    assert 4.0 <= summer["dark_hours"] <= 10.0

    arctic_summer = compute_solar_elevation_series(
        {
            "n_steps": 24,
            "latitude_deg": 78.0,
            "longitude_deg": 15.0,
            "day_of_year": 172,
        }
    )
    assert arctic_summer["dark_hours"] == 0.0

    arctic_winter = compute_solar_elevation_series(
        {
            "n_steps": 24,
            "latitude_deg": 78.0,
            "longitude_deg": 15.0,
            "day_of_year": 355,
        }
    )
    assert arctic_winter["dark_hours"] == 24.0


def test_led_driver_power_curve_convexity_standby_and_exact_inverse() -> None:
    rated = 100.0
    stby = 1.0
    core = 0.06
    droop = 0.14

    full = calculate_led_driver_power_w(
        1.0,
        rated,
        standby_power_w=stby,
        core_loss_fraction=core,
        droop_quadratic_coeff=droop,
    )
    assert full["active_power_w"] == pytest.approx(rated, abs=1e-12)
    assert full["relative_efficacy"] == pytest.approx(1.0, abs=1e-12)

    off_stby = calculate_led_driver_power_w(
        0.5, rated, is_on=False, standby_power_w=stby, daytime_standby_enabled=True
    )
    assert off_stby["active_power_w"] == pytest.approx(stby, abs=1e-12)
    assert off_stby["apparent_power_va"] == pytest.approx(2.0 * stby, abs=1e-12)

    off_zero = calculate_led_driver_power_w(
        0.5, rated, is_on=False, standby_power_w=stby, daytime_standby_enabled=False
    )
    assert off_zero["active_power_w"] == 0.0
    assert off_zero["apparent_power_va"] == 0.0

    # Strictly increasing and convex power curve; exact round-trip inverse
    dims = [0.1, 0.25, 0.5, 0.75, 1.0]
    powers = [
        calculate_led_driver_power_w(
            d,
            rated,
            standby_power_w=stby,
            core_loss_fraction=core,
            droop_quadratic_coeff=droop,
        )["active_power_w"]
        for d in dims
    ]
    for i in range(len(powers) - 1):
        assert powers[i] < powers[i + 1]
    # Midpoint convexity: P(0.5) < 0.5*(P(0.25) + P(0.75))
    assert powers[2] < 0.5 * (powers[1] + powers[3])

    for d, p_w in zip(dims, powers, strict=True):
        recovered = _invert_led_driver_power_w(p_w, rated, stby, core, droop)
        assert recovered == pytest.approx(d, abs=1e-12)

    # Linear droop == 0 inverse & edge clamps
    p_lin = calculate_led_driver_power_w(
        0.4,
        rated,
        standby_power_w=stby,
        core_loss_fraction=core,
        droop_quadratic_coeff=0.0,
    )["active_power_w"]
    assert _invert_led_driver_power_w(p_lin, rated, stby, core, 0.0) == pytest.approx(
        0.4, abs=1e-12
    )
    assert _invert_led_driver_power_w(0.0, rated, stby, core, droop) == 0.0
    assert _invert_led_driver_power_w(rated + 50.0, rated, stby, core, droop) == 1.0
    assert _invert_led_driver_power_w(rated, rated, rated, core, droop) == 1.0


# ---------------------------------------------------------------------------
# 2. EN 13201 adaptive street-lighting & DR engine tests
# ---------------------------------------------------------------------------


def test_street_lighting_en13201_m_and_p_classes_and_dr_floor() -> None:
    n_steps = 24
    # 12 dark hours (0..5, 18..23), 12 daylight hours (6..17)
    is_dark = [True] * 6 + [False] * 12 + [True] * 6
    traffic = (
        [0.10, 0.10, 0.15, 0.20, 0.40, 0.70]
        + [0.90] * 12
        + [0.85, 0.70, 0.50, 0.35, 0.20, 0.10]
    )
    dr_events = [False] * 18 + [True, True, False, False, False, True]
    prices = [0.08] * 18 + [0.35, 0.40, 0.22, 0.15, 0.10, 0.09]

    res = calculate_street_lighting_flexibility(
        {
            "dt_hours": 1.0,
            "num_luminaires": 200,
            "rated_power_w": 80.0,
            "standby_power_w": 0.5,
            "nominal_class": "M3",
            "min_safety_class": "M5",
            "max_class_step_down": 2,
            "is_dark": is_dark,
            "traffic_index": traffic,
            "dr_event_mask": dr_events,
            "max_dr_dim_step": 0.40,
            "import_price_eur_kwh": prices,
            "co2_intensity_kg_per_kwh": 0.389,
        }
    )

    kpis = res["kpis"]
    series = res["series"]

    assert kpis["en13201_safety_compliance_rate"] == 1.0
    assert kpis["dark_hours"] == pytest.approx(12.0)
    assert kpis["adaptive_energy_savings_kwh"] > 0.0
    assert kpis["dr_energy_savings_kwh"] > 0.0
    assert kpis["total_energy_savings_kwh"] == pytest.approx(
        kpis["adaptive_energy_savings_kwh"] + kpis["dr_energy_savings_kwh"], abs=1e-12
    )
    assert kpis["cost_savings_eur"] > 0.0
    assert kpis["co2_savings_kg"] > 0.0

    # Verify EN 13201 M3 -> M4 -> M5 mapping and strict M5 floor (0.5 / 1.0 = 0.5)
    expected_floor = EN13201_M_CLASSES["M5"] / EN13201_M_CLASSES["M3"]
    assert series["active_class"][0] == "M5"
    assert series["active_class"][4] == "M4"
    assert series["active_class"][5] == "M3"
    assert series["active_class"][10] == "OFF"
    for t in range(n_steps):
        if is_dark[t]:
            assert series["flexible_dim"][t] >= expected_floor - 1e-12
            assert (
                series["flexible_power_kw"][t] <= series["adaptive_power_kw"][t] + 1e-12
            )
            assert (
                series["adaptive_power_kw"][t] <= series["baseline_power_kw"][t] + 1e-12
            )

    # Pedestrian P-class schedule with explicit classes + price threshold DR
    p_res = calculate_street_lighting_flexibility(
        {
            "num_luminaires": 50,
            "rated_power_w": 45.0,
            "nominal_class": "P2",
            "min_safety_class": "P5",
            "min_safety_dim_fraction": 0.35,  # stricter than P5/P2 = 0.30
            "solar_elevation_deg": [-15.0, -8.0, 10.0, -10.0],
            "active_classes": ["P2", "P4", "P2", "P5"],
            "dr_price_threshold_eur_kwh": 0.25,
            "import_price_eur_kwh": [0.30, 0.10, 0.40, 0.30],
        }
    )
    assert p_res["kpis"]["en13201_safety_compliance_rate"] == 1.0
    assert p_res["series"]["is_dark"] == [True, True, False, True]
    for t in (0, 1, 3):
        assert p_res["series"]["flexible_dim"][t] >= 0.35 - 1e-12
    assert EN13201_P_CLASSES["P5"] / EN13201_P_CLASSES["P2"] == pytest.approx(0.30)


def test_street_lighting_zero_luminaires_and_astronomical_fallback() -> None:
    zero = calculate_street_lighting_flexibility(
        {
            "n_steps": 8,
            "num_luminaires": 0,
            "latitude_deg": 51.44,
            "longitude_deg": 5.47,
            "day_of_year": 15,
        }
    )
    assert zero["kpis"]["baseline_energy_kwh"] == 0.0
    assert zero["kpis"]["en13201_safety_compliance_rate"] == 1.0

    # Also test lighting without traffic/classes and with dr_enabled=False
    no_dr = calculate_street_lighting_flexibility(
        {
            "n_steps": 6,
            "num_luminaires": 10,
            "is_dark": [True] * 6,
            "dr_enabled": False,
            "import_price_eur_kwh": [0.5] * 6,
        }
    )
    assert no_dr["kpis"]["dr_energy_savings_kwh"] == pytest.approx(0.0, abs=1e-12)
    assert no_dr["kpis"]["dr_active_steps"] == 0.0


# ---------------------------------------------------------------------------
# 3. Independent HiGHS LP parity tests (>= 120 randomized instances, < 1e-9 EUR)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("seed", list(range(60)))
def test_swap_cabinet_highs_lp_parity_60_randomized_instances(seed: int) -> None:
    """Verify < 1e-9 EUR parity vs independent HiGHS LP on 60 randomized swap cabinets.

    Covers gamma == 0 and gamma > 0, negative & ToU & flat prices, binding feeder caps,
    reserve SLA floors, shortage penalties (enabled/disabled), and free/min/fixed terminal bounds.
    """
    rng = random.Random(10_000 + seed)
    n_steps = rng.choice([12, 24, 36, 48])
    dt_hours = rng.choice([0.25, 0.5, 1.0])

    num_bays = rng.randint(8, 30)
    pack_cap = rng.uniform(1.0, 2.5)
    e_max = num_bays * pack_cap
    slot_rate = rng.uniform(0.4, 1.5)
    # Sometimes binding cabinet feeder cap, sometimes slot-limited
    cab_cap = rng.uniform(0.35, 1.2) * num_bays * slot_rate
    eta_c = rng.uniform(0.82, 1.0)

    # Explicitly exercise gamma == 0 on 1/3 of instances, gamma > 0 on 2/3
    if seed % 3 == 0:
        gamma_hr = 0.0
    else:
        gamma_hr = rng.uniform(0.001, 0.04)
    gamma_step = gamma_hr * dt_hours
    alpha = 1.0 - gamma_step

    ret_soc = rng.uniform(0.05, 0.30)
    e_swap = pack_cap * (1.0 - ret_soc)

    # Mix negative prices, flat ToU blocks (exact ties!), and spikes
    mode = seed % 4
    if mode == 0:
        prices = [rng.uniform(-0.15, 0.45) for _ in range(n_steps)]
    elif mode == 1:
        # Piecewise-constant ToU blocks to stress flat-slope tie-breaking
        block = [rng.choice([-0.08, 0.05, 0.15, 0.35]) for _ in range(4)]
        prices = [block[(t // 3) % 4] for t in range(n_steps)]
    elif mode == 2:
        # All negative prices
        prices = [rng.uniform(-0.25, -0.01) for _ in range(n_steps)]
    else:
        # Extreme spikes that occasionally trigger optimal shortage
        prices = [
            rng.uniform(4.0, 8.0) if rng.random() < 0.15 else rng.uniform(-0.05, 0.30)
            for _ in range(n_steps)
        ]

    allow_shortage = seed % 5 != 0
    shortage_pen_pack = rng.uniform(1.5, 8.0)
    c_short_kwh = shortage_pen_pack / e_swap

    min_res_packs = rng.uniform(0.0, 0.25 * num_bays)
    s_res = min_res_packs * pack_cap

    # Generate feasible demand + initial/terminal bounds via a constructive rollout
    p_c_cap = min(cab_cap, num_bays * slot_rate)
    s_init = rng.uniform(s_res + 0.15 * (e_max - s_res), 0.90 * e_max)
    demands_packs: list[float] = []
    s_sim = s_init
    for _ in range(n_steps):
        charge_sim = rng.uniform(0.1, 0.85) * p_c_cap * eta_c * dt_hours
        avail = alpha * s_sim + charge_sim - s_res
        max_swaps = max(0.0, avail / e_swap)
        if allow_shortage and rng.random() < 0.2:
            # Occasionally inject demand above physical supply to exercise shortage
            swaps = max_swaps * rng.uniform(0.8, 1.35)
        else:
            swaps = max_swaps * rng.uniform(0.0, 0.75)
        demands_packs.append(swaps)
        s_sim = max(s_res, min(e_max, alpha * s_sim + charge_sim - swaps * e_swap))

    term_mode = seed % 3
    if term_mode == 0:
        # Free terminal state
        term_min = None
        term_max = None
        lp_term_min = s_res
        lp_term_max = e_max
    elif term_mode == 1:
        # Lower-bounded terminal state
        lp_term_min = max(s_res, min(e_max, s_sim * rng.uniform(0.7, 1.0)))
        lp_term_max = e_max
        term_min = lp_term_min
        term_max = None
    else:
        # Exact fixed terminal state (s_T == s_sim)
        lp_term_min = max(s_res, min(e_max, s_sim))
        lp_term_max = lp_term_min
        term_min = lp_term_min
        term_max = lp_term_max

    inp: dict[str, Any] = {
        "dt_hours": dt_hours,
        "num_bays": num_bays,
        "pack_capacity_kwh": pack_cap,
        "slot_charge_rate_kw": slot_rate,
        "cabinet_feeder_cap_kw": cab_cap,
        "charging_efficiency": eta_c,
        "self_discharge_rate_per_hour": gamma_hr,
        "returned_pack_soc_fraction": ret_soc,
        "swap_demand_packs": demands_packs,
        "min_reserve_packs": min_res_packs,
        "initial_soc_kwh": s_init,
        "terminal_soc_min_kwh": term_min,
        "terminal_soc_max_kwh": term_max,
        "allow_shortage": allow_shortage,
        "shortage_penalty_eur_per_pack": shortage_pen_pack,
        "import_price_eur_kwh": prices,
    }

    out = calculate_swap_cabinet_flexibility(inp)
    kpis = out["kpis"]
    series = out["series"]

    s_min_arr = [s_init] + [s_res] * (n_steps - 1) + [lp_term_min]
    s_max_arr = [s_init] + [e_max] * (n_steps - 1) + [lp_term_max]
    demands_kwh = [d * e_swap for d in demands_packs]
    q_max_kwh = demands_kwh if allow_shortage else [0.0] * n_steps

    lp_cost = _solve_joint_reference_lp(
        n_steps=n_steps,
        dt_hours=dt_hours,
        p_l_max_kw=[0.0] * n_steps,
        r_l_max_kw=[0.0] * n_steps,
        c_dr_eur_kwh=[0.0] * n_steps,
        pv_kw=[0.0] * n_steps,
        allow_pv_curtailment=True,
        imp_cap_kw=[p_c_cap] * n_steps,
        exp_cap_kw=[0.0] * n_steps,
        pi_imp=prices,
        pi_exp=[min(0.0, p) for p in prices],
        p_c_cap_kw=[p_c_cap] * n_steps,
        eta_c=eta_c,
        alpha=alpha,
        s_init=s_init,
        s_min=s_min_arr,
        s_max=s_max_arr,
        demands_kwh=demands_kwh,
        q_max_kwh=q_max_kwh,
        c_short_eur_kwh=c_short_kwh,
    )

    assert abs(kpis["flexible_cost_eur"] - lp_cost) < 1e-9
    assert abs(kpis["dp_optimal_cost_eur"] - lp_cost) < 1e-9
    assert kpis["flexible_cost_eur"] <= kpis["baseline_cost_eur"] + 1e-9

    # Verify exact primal feasibility of both flexible and baseline trajectories
    for prefix in ("flexible", "baseline"):
        soc = series[f"{prefix}_soc_kwh"]
        chg = series[f"{prefix}_charge_kw"]
        shrt = series[f"{prefix}_shortage_packs"]
        assert soc[0] == pytest.approx(s_init, abs=1e-9)
        for t in range(n_steps):
            assert -1e-9 <= chg[t] <= p_c_cap + 1e-9
            q_val = shrt[t] * e_swap
            assert -1e-9 <= q_val <= q_max_kwh[t] + 1e-9
            expected_next = (
                alpha * soc[t] + chg[t] * eta_c * dt_hours + q_val - demands_kwh[t]
            )
            assert soc[t + 1] == pytest.approx(expected_next, abs=1e-7)
            assert s_min_arr[t + 1] - 1e-7 <= soc[t + 1] <= s_max_arr[t + 1] + 1e-7


@pytest.mark.parametrize("seed", list(range(60)))
def test_joint_municipal_feeder_highs_lp_parity_60_randomized_instances(
    seed: int,
) -> None:
    """Verify < 1e-9 EUR parity vs HiGHS LP on 60 coupled lighting+cabinet+PV feeder cases.

    Exercises lighting DR dimming coupled with battery-swap charging under a binding
    shared municipal feeder import/export cap, local PV (curtailable & non-curtailable),
    gamma == 0 and gamma > 0, negative prices, imbalance-in-objective, and fixed/free terminal SoC.
    """
    rng = random.Random(20_000 + seed)
    n_steps = rng.choice([12, 24, 32])
    dt_hours = rng.choice([0.25, 0.5, 1.0])

    # Street lighting setup
    num_lum = rng.randint(40, 250)
    rated_w = rng.uniform(50.0, 120.0)
    is_dark = [((t % 24) < 7 or (t % 24) >= 18) for t in range(n_steps)]
    traffic = [rng.uniform(0.05, 0.95) for _ in range(n_steps)]
    dr_disutility = [rng.uniform(0.0, 0.25) for _ in range(n_steps)]

    # Swap cabinet setup
    num_bays = rng.randint(10, 28)
    pack_cap = rng.uniform(1.0, 2.0)
    e_max = num_bays * pack_cap
    slot_rate = rng.uniform(0.5, 1.2)
    cab_cap = rng.uniform(0.5, 1.1) * num_bays * slot_rate
    p_c_cap = min(cab_cap, num_bays * slot_rate)
    eta_c = rng.uniform(0.85, 0.98)
    gamma_hr = 0.0 if seed % 3 == 0 else rng.uniform(0.002, 0.03)
    alpha = 1.0 - gamma_hr * dt_hours
    ret_soc = rng.uniform(0.10, 0.25)
    e_swap = pack_cap * (1.0 - ret_soc)
    min_res_packs = rng.uniform(0.0, 0.2 * num_bays)
    s_res = min_res_packs * pack_cap

    # Local street-pole PV (daylight steps) & prices (with negatives)
    pv_kw = [0.0 if is_dark[t] else rng.uniform(0.0, 18.0) for t in range(n_steps)]
    allow_pv_curt = seed % 6 != 0
    imp_prices = [rng.uniform(-0.12, 0.45) for _ in range(n_steps)]
    exp_prices = [imp_prices[t] - rng.uniform(0.0, 0.12) for t in range(n_steps)]
    imb_prices = [rng.uniform(-0.04, 0.08) for _ in range(n_steps)]
    include_imb = seed % 5 == 0

    lighting_cfg: dict[str, Any] = {
        "num_luminaires": num_lum,
        "rated_power_w": rated_w,
        "standby_power_w": 0.5,
        "nominal_class": rng.choice(["M2", "M3", "P2"]),
        "max_class_step_down": 2,
        "is_dark": is_dark,
        "traffic_index": traffic,
        "max_dr_dim_step": rng.uniform(0.15, 0.40),
        "dr_disutility_eur_kwh": dr_disutility,
    }
    # Pre-evaluate lighting adaptive & min-safe power to choose binding yet feasible feeder caps
    l_preview = calculate_street_lighting_flexibility(
        {**lighting_cfg, "dt_hours": dt_hours, "import_price_eur_kwh": imp_prices}
    )
    p_l_adapt = l_preview["series"]["adaptive_power_kw"]
    p_l_min = l_preview["series"]["min_safe_power_kw"]
    r_l_max = l_preview["series"]["dr_headroom_kw"]

    # Choose shared municipal feeder import cap that genuinely binds lighting + cabinet!
    imp_cap_kw: list[float] = []
    exp_cap_kw: list[float] = []
    for t in range(n_steps):
        min_needed = max(0.0, p_l_min[t] - pv_kw[t])
        # Often tight enough that lighting DR must dim to allow cabinet charging!
        headroom = (
            rng.uniform(0.20, 0.95) * p_c_cap + rng.uniform(0.0, 0.8) * r_l_max[t]
        )
        imp_cap_kw.append(min_needed + headroom)
        if allow_pv_curt:
            exp_cap_kw.append(rng.uniform(0.2, 1.2) * max(5.0, pv_kw[t]))
        else:
            # Ensure export cap can absorb PV surplus when curtailment is disabled
            exp_cap_kw.append(max(pv_kw[t] + 1.0, imp_cap_kw[-1]))

    allow_shortage = seed % 4 != 0
    shortage_pen_pack = rng.uniform(2.0, 7.0)
    c_short_kwh = shortage_pen_pack / e_swap

    s_init = rng.uniform(s_res + 0.15 * (e_max - s_res), 0.85 * e_max)
    demands_packs: list[float] = []
    s_sim = s_init
    for t in range(n_steps):
        max_pc_t = min(p_c_cap, imp_cap_kw[t] + pv_kw[t] - p_l_min[t])
        chg_sim = rng.uniform(0.1, 0.8) * max(0.0, max_pc_t) * eta_c * dt_hours
        avail = alpha * s_sim + chg_sim - s_res
        max_swaps = max(0.0, avail / e_swap)
        swaps = max_swaps * rng.uniform(0.0, 0.75 if not allow_shortage else 1.15)
        demands_packs.append(swaps)
        s_sim = max(s_res, min(e_max, alpha * s_sim + chg_sim - swaps * e_swap))

    if seed % 3 == 0:
        term_min = None
        term_max = None
        lp_term_min = s_res
        lp_term_max = e_max
    elif seed % 3 == 1:
        lp_term_min = max(s_res, min(e_max, s_sim * 0.85))
        lp_term_max = e_max
        term_min = lp_term_min
        term_max = None
    else:
        lp_term_min = max(s_res, min(e_max, s_sim))
        lp_term_max = lp_term_min
        term_min = lp_term_min
        term_max = lp_term_max

    res = calculate_urban_public_flexibility(
        {
            "dt_hours": dt_hours,
            "import_price_eur_kwh": imp_prices,
            "imbalance_price_eur_kwh": imb_prices,
            "include_imbalance_in_objective": include_imb,
            "co2_intensity_kg_per_kwh": 0.389,
            "street_lighting": lighting_cfg,
            "swap_cabinet": {
                "num_bays": num_bays,
                "pack_capacity_kwh": pack_cap,
                "slot_charge_rate_kw": slot_rate,
                "cabinet_feeder_cap_kw": cab_cap,
                "charging_efficiency": eta_c,
                "self_discharge_rate_per_hour": gamma_hr,
                "returned_pack_soc_fraction": ret_soc,
                "swap_demand_packs": demands_packs,
                "min_reserve_packs": min_res_packs,
                "initial_soc_kwh": s_init,
                "terminal_soc_min_kwh": term_min,
                "terminal_soc_max_kwh": term_max,
                "allow_shortage": allow_shortage,
                "shortage_penalty_eur_per_pack": shortage_pen_pack,
            },
            "feeder": {
                "import_cap_kw": imp_cap_kw,
                "export_cap_kw": exp_cap_kw,
                "pv_generation_kw": pv_kw,
                "export_price_eur_kwh": exp_prices,
                "allow_pv_curtailment": allow_pv_curt,
            },
        }
    )

    kpis = res["kpis"]
    ser = res["series"]

    eff_imp = (
        [imp_prices[t] + imb_prices[t] for t in range(n_steps)]
        if include_imb
        else imp_prices
    )
    eff_exp = (
        [exp_prices[t] + imb_prices[t] for t in range(n_steps)]
        if include_imb
        else exp_prices
    )
    s_min_arr = [s_init] + [s_res] * (n_steps - 1) + [lp_term_min]
    s_max_arr = [s_init] + [e_max] * (n_steps - 1) + [lp_term_max]
    demands_kwh = [d * e_swap for d in demands_packs]
    q_max_kwh = demands_kwh if allow_shortage else [0.0] * n_steps

    lp_cost = _solve_joint_reference_lp(
        n_steps=n_steps,
        dt_hours=dt_hours,
        p_l_max_kw=p_l_adapt,
        r_l_max_kw=r_l_max,
        c_dr_eur_kwh=dr_disutility,
        pv_kw=pv_kw,
        allow_pv_curtailment=allow_pv_curt,
        imp_cap_kw=imp_cap_kw,
        exp_cap_kw=exp_cap_kw,
        pi_imp=eff_imp,
        pi_exp=eff_exp,
        p_c_cap_kw=[p_c_cap] * n_steps,
        eta_c=eta_c,
        alpha=alpha,
        s_init=s_init,
        s_min=s_min_arr,
        s_max=s_max_arr,
        demands_kwh=demands_kwh,
        q_max_kwh=q_max_kwh,
        c_short_eur_kwh=c_short_kwh,
    )

    assert abs(kpis["flexible_cost_eur"] - lp_cost) < 1e-9
    assert abs(kpis["dp_optimal_cost_eur"] - lp_cost) < 1e-9
    assert kpis["flexible_cost_eur"] <= kpis["baseline_cost_eur"] + 1e-9
    assert kpis["en13201_safety_compliance_rate"] == 1.0
    assert kpis["feeder_import_cap_compliance_rate"] == 1.0

    # Verify exact feeder power balance and EN 13201 floor at every step
    for t in range(n_steps):
        lhs = ser["feeder_flexible_import_kw"][t] - ser["feeder_flexible_export_kw"][t]
        rhs = (
            ser["lighting_flexible_kw"][t]
            + ser["cabinet_flexible_charge_kw"][t]
            - (pv_kw[t] - ser["pv_curtailment_kw"][t])
        )
        assert lhs == pytest.approx(rhs, abs=1e-7)
        assert ser["feeder_flexible_import_kw"][t] <= imp_cap_kw[t] + 1e-7
        assert ser["feeder_flexible_export_kw"][t] <= exp_cap_kw[t] + 1e-7
        if is_dark[t]:
            assert (
                ser["lighting_flexible_dim"][t]
                >= ser["lighting_safety_floor_dim"][t] - 1e-12
            )


# ---------------------------------------------------------------------------
# 4. >= 200 randomized baseline-dominance & edge-case fuzz trials
# ---------------------------------------------------------------------------


def test_baseline_dominance_and_feasibility_220_fuzz_trials() -> None:
    """Run 220 randomized trials asserting flexible_cost <= baseline_cost & invariants."""
    rng = random.Random(32_900)
    for trial in range(220):
        n_steps = rng.choice([6, 16, 24, 48])
        dt_hours = rng.choice([0.25, 0.5, 1.0])
        num_bays = rng.randint(4, 24)
        pack_cap = rng.uniform(0.8, 2.5)
        e_max = num_bays * pack_cap
        slot_rate = rng.uniform(0.3, 1.5)
        cab_cap = rng.uniform(0.25, 1.2) * num_bays * slot_rate
        eta_c = rng.uniform(0.80, 1.0)
        gamma_hr = 0.0 if trial % 2 == 0 else rng.uniform(0.0005, 0.05)
        alpha = 1.0 - gamma_hr * dt_hours
        ret_soc = rng.uniform(0.0, 0.35)
        e_swap = pack_cap * (1.0 - ret_soc)
        res_packs = rng.uniform(0.0, 0.3 * num_bays)
        s_res = res_packs * pack_cap

        # Diverse price regimes including constant, negative, sinusoidal, spiky
        if trial % 5 == 0:
            prices = [0.15] * n_steps
        elif trial % 5 == 1:
            prices = [rng.uniform(-0.20, -0.01) for _ in range(n_steps)]
        elif trial % 5 == 2:
            prices = [rng.uniform(-0.15, 0.50) for _ in range(n_steps)]
        else:
            prices = [
                0.10 + 0.15 * math.sin(2.0 * math.pi * t / max(4, n_steps))
                for t in range(n_steps)
            ]

        is_joint = trial % 2 == 1
        allow_shortage = trial % 7 != 0

        if not is_joint:
            p_c_cap = min(cab_cap, num_bays * slot_rate)
            s_init = rng.uniform(s_res, e_max)
            s_sim = s_init
            demands = []
            for _ in range(n_steps):
                u_sim = rng.uniform(0.0, 0.85) * p_c_cap * eta_c * dt_hours
                avail = max(0.0, alpha * s_sim + u_sim - s_res)
                d = (avail / e_swap) * rng.uniform(
                    0.0, 0.85 if not allow_shortage else 1.3
                )
                demands.append(d)
                s_sim = max(s_res, min(e_max, alpha * s_sim + u_sim - d * e_swap))

            t_min = (
                s_sim if trial % 4 == 0 else (s_res if trial % 4 == 1 else s_sim * 0.8)
            )
            t_max = s_sim if trial % 4 == 0 else e_max
            t_min = max(s_res, min(e_max, t_min))
            t_max = max(t_min, min(e_max, t_max))

            out = calculate_swap_cabinet_flexibility(
                {
                    "dt_hours": dt_hours,
                    "num_bays": num_bays,
                    "pack_capacity_kwh": pack_cap,
                    "slot_charge_rate_kw": slot_rate,
                    "cabinet_feeder_cap_kw": cab_cap,
                    "charging_efficiency": eta_c,
                    "self_discharge_rate_per_hour": gamma_hr,
                    "returned_pack_soc_fraction": ret_soc,
                    "swap_demand_packs": demands,
                    "min_reserve_packs": res_packs,
                    "initial_soc_kwh": s_init,
                    "terminal_soc_min_kwh": t_min,
                    "terminal_soc_max_kwh": t_max,
                    "allow_shortage": allow_shortage,
                    "shortage_penalty_eur_per_pack": rng.uniform(0.5, 10.0),
                    "import_price_eur_kwh": prices,
                }
            )
            k = out["kpis"]
            assert k["flexible_cost_eur"] <= k["baseline_cost_eur"] + 1e-9
            assert abs(k["flexible_cost_eur"] - k["dp_optimal_cost_eur"]) < 1e-9
            assert k["cost_savings_eur"] >= -1e-9
            assert t_min - 1e-6 <= k["terminal_soc_kwh"] <= t_max + 1e-6
            assert t_min - 1e-6 <= k["baseline_terminal_soc_kwh"] <= t_max + 1e-6
            assert 0.0 <= k["flexible_sla_fulfillment_rate"] <= 1.0
            assert 0.0 <= k["baseline_sla_fulfillment_rate"] <= 1.0
        else:
            is_dark = [(t % 24) < 8 or (t % 24) >= 19 for t in range(n_steps)]
            num_lum = rng.randint(20, 120)
            rated_w = rng.uniform(40.0, 100.0)
            pv_kw = [
                0.0 if is_dark[t] else rng.uniform(0.0, 10.0) for t in range(n_steps)
            ]
            l_cfg: dict[str, Any] = {
                "num_luminaires": num_lum,
                "rated_power_w": rated_w,
                "nominal_class": rng.choice(["M3", "M4", "P3"]),
                "is_dark": is_dark,
                "traffic_index": [rng.uniform(0.0, 1.0) for _ in range(n_steps)],
                "dr_disutility_eur_kwh": rng.uniform(0.0, 0.2),
            }
            p_c_cap = min(cab_cap, num_bays * slot_rate)
            imp_cap = num_lum * rated_w / 1000.0 + rng.uniform(0.4, 1.0) * p_c_cap
            s_init = rng.uniform(s_res, e_max)
            s_sim = s_init
            demands = []
            for t in range(n_steps):
                u_sim = rng.uniform(0.0, 0.6) * p_c_cap * eta_c * dt_hours
                avail = max(0.0, alpha * s_sim + u_sim - s_res)
                d = (avail / e_swap) * rng.uniform(
                    0.0, 0.7 if not allow_shortage else 1.2
                )
                demands.append(d)
                s_sim = max(s_res, min(e_max, alpha * s_sim + u_sim - d * e_swap))

            t_min = max(s_res, min(e_max, s_sim))
            t_max = t_min if trial % 3 == 0 else e_max

            out = calculate_urban_public_flexibility(
                {
                    "dt_hours": dt_hours,
                    "import_price_eur_kwh": prices,
                    "street_lighting": l_cfg,
                    "swap_cabinet": {
                        "num_bays": num_bays,
                        "pack_capacity_kwh": pack_cap,
                        "slot_charge_rate_kw": slot_rate,
                        "cabinet_feeder_cap_kw": cab_cap,
                        "charging_efficiency": eta_c,
                        "self_discharge_rate_per_hour": gamma_hr,
                        "returned_pack_soc_fraction": ret_soc,
                        "swap_demand_packs": demands,
                        "min_reserve_packs": res_packs,
                        "initial_soc_kwh": s_init,
                        "terminal_soc_min_kwh": t_min,
                        "terminal_soc_max_kwh": t_max,
                        "allow_shortage": allow_shortage,
                        "shortage_penalty_eur_per_pack": rng.uniform(1.0, 8.0),
                    },
                    "feeder": {
                        "import_cap_kw": imp_cap,
                        "pv_generation_kw": pv_kw,
                        "export_price_eur_kwh": [min(0.05, p) for p in prices],
                    },
                }
            )
            k = out["kpis"]
            assert k["flexible_cost_eur"] <= k["baseline_cost_eur"] + 1e-9
            assert abs(k["flexible_cost_eur"] - k["dp_optimal_cost_eur"]) < 1e-9
            assert k["en13201_safety_compliance_rate"] == 1.0
            assert k["feeder_import_cap_compliance_rate"] == 1.0
            assert 0.0 <= k["pv_self_consumption_rate"] <= 1.0


# ---------------------------------------------------------------------------
# 5. 35,040-step (15-min annual) stability & renormalization stress tests
# ---------------------------------------------------------------------------


def test_annual_35040_step_15min_stability() -> None:
    """Verify numerical stability and invariants across a full 35,040-step 15-min year."""
    n_steps = 35_040
    dt_hours = 0.25

    solar = compute_solar_elevation_series(
        {
            "n_steps": n_steps,
            "dt_hours": dt_hours,
            "latitude_deg": 51.4416,
            "longitude_deg": 5.4697,
            "day_of_year": 1,
            "start_hour_utc": 0.0,
        }
    )
    elev = solar["solar_elevation_deg"]

    prices: list[float] = []
    pv_kw: list[float] = []
    traffic: list[float] = []
    demands: list[float] = []
    imbalance: list[float] = []

    for t in range(n_steps):
        hour_of_day = (t * dt_hours) % 24.0
        day_of_year = t // 96
        # Diurnal ToU + occasional negative midday spring/summer wholesale prices
        base_price = 0.14 + 0.12 * math.sin(2.0 * math.pi * (hour_of_day - 13.0) / 24.0)
        if (
            11.0 <= hour_of_day <= 14.5
            and 90 <= day_of_year <= 250
            and day_of_year % 7 == 0
        ):
            base_price -= 0.22
        prices.append(base_price)
        imbalance.append(0.03 * math.cos(2.0 * math.pi * hour_of_day / 24.0))

        # Street-pole PV proportional to positive sin(solar elevation)
        pv_kw.append(12.0 * math.sin(math.radians(elev[t])) if elev[t] > 0.0 else 0.0)

        # Evening peak + late-night quiet traffic
        tr = 0.15 + 0.75 * math.exp(-0.5 * ((hour_of_day - 18.0) / 3.5) ** 2)
        traffic.append(min(1.0, tr))

        # Commuter micro-mobility swap demand peaks at 08:30 and 17:30
        morning = 1.6 * math.exp(-0.5 * ((hour_of_day - 8.5) / 1.5) ** 2)
        evening = 2.0 * math.exp(-0.5 * ((hour_of_day - 17.5) / 2.0) ** 2)
        demands.append(0.15 + morning + evening)

    res = calculate_urban_public_flexibility(
        {
            "dt_hours": dt_hours,
            "import_price_eur_kwh": prices,
            "imbalance_price_eur_kwh": imbalance,
            "co2_intensity_kg_per_kwh": 0.389,
            "street_lighting": {
                "num_luminaires": 150,
                "rated_power_w": 75.0,
                "standby_power_w": 0.5,
                "nominal_class": "M3",
                "min_safety_class": "M5",
                "solar_elevation_deg": elev,
                "traffic_index": traffic,
                "dr_disutility_eur_kwh": 0.20,
                "max_dr_dim_step": 0.30,
            },
            "swap_cabinet": {
                "num_bays": 32,
                "pack_capacity_kwh": 1.5,
                "slot_charge_rate_kw": 0.75,
                "cabinet_feeder_cap_kw": 18.0,
                "charging_efficiency": 0.92,
                "self_discharge_rate_per_hour": 0.001,
                "returned_pack_soc_fraction": 0.15,
                "swap_demand_packs": demands,
                "min_reserve_packs": 4.0,
                "initial_ready_packs": 20.0,
                "terminal_ready_packs_min": 20.0,
                "terminal_ready_packs_max": 20.0,
                "allow_shortage": True,
                "shortage_penalty_eur_per_pack": 6.0,
            },
            "feeder": {
                "import_cap_kw": 22.0,
                "export_cap_kw": 12.0,
                "pv_generation_kw": pv_kw,
                "export_price_eur_kwh": [min(0.06, p) for p in prices],
            },
        }
    )

    kpis = res["kpis"]
    ser = res["series"]

    assert len(ser["feeder_flexible_import_kw"]) == n_steps
    assert len(ser["cabinet_flexible_soc_kwh"]) == n_steps + 1
    assert math.isfinite(kpis["flexible_cost_eur"])
    assert math.isfinite(kpis["baseline_cost_eur"])
    assert kpis["flexible_cost_eur"] <= kpis["baseline_cost_eur"] + 1e-7
    assert abs(kpis["flexible_cost_eur"] - kpis["dp_optimal_cost_eur"]) < 1e-6
    assert kpis["cost_savings_eur"] > 0.0
    assert kpis["total_municipal_cost_savings_eur"] > kpis["cost_savings_eur"]
    assert kpis["lighting_energy_savings_kwh"] > 0.0
    assert kpis["en13201_safety_compliance_rate"] == 1.0
    assert kpis["feeder_import_cap_compliance_rate"] == 1.0
    assert res["cabinet_summary"]["terminal_soc_kwh"] == pytest.approx(30.0, abs=1e-5)
    assert res["cabinet_summary"]["baseline_terminal_soc_kwh"] == pytest.approx(
        30.0, abs=1e-5
    )


def test_high_self_discharge_heap_renormalization_stability() -> None:
    """Trigger periodic lazy-scale renormalization (scale < 1e-100) without underflow."""
    # (1 - 0.05)^5000 ~= 1e-111 < 1e-100 -> guaranteed to trigger _renormalize()
    n_steps = 5_000
    dt_hours = 0.25
    prices = [0.05 + 0.15 * ((t % 12) / 11.0) for t in range(n_steps)]
    demands = [0.4 if t % 4 == 0 else 0.1 for t in range(n_steps)]

    out = calculate_swap_cabinet_flexibility(
        {
            "dt_hours": dt_hours,
            "num_bays": 16,
            "pack_capacity_kwh": 1.5,
            "slot_charge_rate_kw": 0.75,
            "cabinet_feeder_cap_kw": 10.0,
            "charging_efficiency": 0.92,
            "self_discharge_rate_per_hour": 0.20,  # gamma_step = 0.05
            "swap_demand_packs": demands,
            "min_reserve_packs": 2.0,
            "initial_ready_packs": 8.0,
            "terminal_ready_packs_min": 8.0,
            "import_price_eur_kwh": prices,
        }
    )
    k = out["kpis"]
    assert math.isfinite(k["flexible_cost_eur"])
    assert math.isfinite(k["dp_optimal_cost_eur"])
    assert abs(k["flexible_cost_eur"] - k["dp_optimal_cost_eur"]) < 1e-7
    assert k["flexible_cost_eur"] <= k["baseline_cost_eur"] + 1e-7


# ---------------------------------------------------------------------------
# 6. Validation, infeasibility, and edge-case tests
# ---------------------------------------------------------------------------


def test_validation_and_infeasibility_errors() -> None:
    # Solar elevation validation
    with pytest.raises(ValueError, match="n_steps"):
        compute_solar_elevation_series({"n_steps": 0, "latitude_deg": 50.0})
    with pytest.raises(ValueError, match="dt_hours"):
        compute_solar_elevation_series({"n_steps": 4, "dt_hours": 0.0})
    with pytest.raises(ValueError, match="latitude_deg"):
        compute_solar_elevation_series({"n_steps": 4, "latitude_deg": 95.0})
    with pytest.raises(ValueError, match="longitude_deg"):
        compute_solar_elevation_series({"n_steps": 4, "longitude_deg": 200.0})
    with pytest.raises(ValueError, match="day_of_year"):
        compute_solar_elevation_series({"n_steps": 4, "day_of_year": 0})
    with pytest.raises(ValueError, match="integer"):
        compute_solar_elevation_series({"n_steps": True})
    with pytest.raises(ValueError, match="finite"):
        compute_solar_elevation_series({"n_steps": 4, "latitude_deg": math.nan})

    # LED driver validation
    with pytest.raises(ValueError, match="dim_fraction"):
        calculate_led_driver_power_w(1.5, 80.0)
    with pytest.raises(ValueError, match="rated_power_w"):
        calculate_led_driver_power_w(0.5, 0.0)
    with pytest.raises(ValueError, match="standby_power_w"):
        calculate_led_driver_power_w(0.5, 80.0, standby_power_w=90.0)
    with pytest.raises(ValueError, match="core_loss_fraction"):
        calculate_led_driver_power_w(0.5, 80.0, core_loss_fraction=1.0)
    with pytest.raises(ValueError, match="droop_quadratic_coeff"):
        calculate_led_driver_power_w(0.5, 80.0, droop_quadratic_coeff=1.0)
    with pytest.raises(ValueError, match="nominal_power_factor"):
        calculate_led_driver_power_w(0.5, 80.0, nominal_power_factor=0.0)
    with pytest.raises(ValueError, match="pf_loss_coeff"):
        calculate_led_driver_power_w(0.5, 80.0, pf_loss_coeff=-0.1)

    # Lighting validation
    with pytest.raises(ValueError, match="Unable to infer"):
        calculate_street_lighting_flexibility({})
    with pytest.raises(ValueError, match="Unsupported EN 13201"):
        calculate_street_lighting_flexibility(
            {"n_steps": 4, "num_luminaires": 10, "nominal_class": "X9"}
        )
    with pytest.raises(ValueError, match="family"):
        calculate_street_lighting_flexibility(
            {
                "n_steps": 4,
                "num_luminaires": 10,
                "nominal_class": "M3",
                "min_safety_class": "P5",
            }
        )
    with pytest.raises(ValueError, match="brighter"):
        calculate_street_lighting_flexibility(
            {
                "n_steps": 4,
                "num_luminaires": 10,
                "nominal_class": "M4",
                "min_safety_class": "M2",
            }
        )
    with pytest.raises(ValueError, match="non-increasing"):
        calculate_street_lighting_flexibility(
            {
                "n_steps": 4,
                "num_luminaires": 10,
                "traffic_step_thresholds": (0.2, 0.8),
            }
        )
    with pytest.raises(ValueError, match="length"):
        calculate_street_lighting_flexibility(
            {
                "n_steps": 4,
                "num_luminaires": 10,
                "import_price_eur_kwh": [0.1, 0.2],
            }
        )

    # Cabinet validation & infeasibility
    with pytest.raises(ValueError, match="num_bays"):
        calculate_swap_cabinet_flexibility({"n_steps": 4, "num_bays": 0})
    with pytest.raises(ValueError, match="self-discharge"):
        calculate_swap_cabinet_flexibility(
            {"n_steps": 4, "self_discharge_rate_per_hour": 2.0, "dt_hours": 1.0}
        )
    with pytest.raises(ValueError, match="Reserve SLA"):
        calculate_swap_cabinet_flexibility(
            {"n_steps": 4, "num_bays": 5, "min_reserve_packs": 6.0}
        )
    with pytest.raises(ValueError, match="Terminal"):
        calculate_swap_cabinet_flexibility(
            {
                "n_steps": 4,
                "num_bays": 10,
                "pack_capacity_kwh": 1.0,
                "terminal_soc_min_kwh": 8.0,
                "terminal_soc_max_kwh": 5.0,
            }
        )
    # Infeasible demand with shortage disabled
    with pytest.raises(ValueError, match="Infeasible"):
        calculate_swap_cabinet_flexibility(
            {
                "n_steps": 4,
                "num_bays": 4,
                "pack_capacity_kwh": 1.0,
                "slot_charge_rate_kw": 0.1,
                "initial_soc_kwh": 1.0,
                "swap_demand_packs": [10.0, 10.0, 10.0, 10.0],
                "allow_shortage": False,
            }
        )

    # Joint feeder infeasibility: feeder cap smaller than min safe lighting power
    with pytest.raises(ValueError, match="Infeasible municipal feeder"):
        calculate_urban_public_flexibility(
            {
                "n_steps": 4,
                "import_price_eur_kwh": [0.2] * 4,
                "street_lighting": {
                    "num_luminaires": 100,
                    "rated_power_w": 100.0,
                    "is_dark": [True] * 4,
                    "nominal_class": "M3",
                    "min_safety_class": "M3",
                },
                "swap_cabinet": {"num_bays": 10, "swap_demand_packs": [0.0] * 4},
                "feeder": {"import_cap_kw": 1.0},
            }
        )

    # Joint top-level dict checks
    with pytest.raises(ValueError, match="swap_cabinet"):
        calculate_urban_public_flexibility({"n_steps": 4})
    with pytest.raises(ValueError, match="street_lighting"):
        calculate_urban_public_flexibility(
            {"n_steps": 4, "street_lighting": "bad", "swap_cabinet": {}}
        )
    with pytest.raises(ValueError, match="feeder"):
        calculate_urban_public_flexibility(
            {"n_steps": 4, "swap_cabinet": {}, "feeder": "bad"}
        )


def test_zero_demand_and_no_lighting_joint_defaults() -> None:
    """Verify clean defaults when street_lighting and feeder are omitted and demand is zero."""
    out = calculate_urban_public_flexibility(
        {
            "n_steps": 8,
            "import_price_eur_kwh": [0.1, 0.2, 0.3, 0.1, 0.05, 0.25, 0.15, 0.1],
            "swap_cabinet": {
                "num_bays": 10,
                "pack_capacity_kwh": 1.5,
                "swap_demand_packs": [0.0] * 8,
                "min_reserve_packs_series": [2.0] * 8,
                "initial_ready_packs": 5.0,
            },
        }
    )
    k = out["kpis"]
    assert k["total_swap_demand_packs"] == 0.0
    assert k["flexible_sla_fulfillment_rate"] == 1.0
    assert k["baseline_sla_fulfillment_rate"] == 1.0
    assert k["en13201_safety_compliance_rate"] == 1.0
    assert k["pv_self_consumption_rate"] == 1.0
    assert k["flexible_cost_eur"] <= k["baseline_cost_eur"] + 1e-9


def test_cross_asset_feeder_cap_coupling_lighting_dims_for_cabinet_headroom() -> None:
    """Lighting dims strictly to free shared feeder headroom for swap-cabinet arbitrage.

    At step 0, import price (0.05 EUR/kWh) is BELOW lighting DR disutility (0.20 EUR/kWh),
    so lighting would NOT dim for price alone. However, step 1 has a high price (0.80 EUR/kWh)
    and heavy swap demand, while the shared municipal feeder cap binds at step 0. Exact joint
    dispatch dims street lighting at step 0 solely to unlock cabinet charging headroom.
    """
    lighting_cfg: dict[str, Any] = {
        "num_luminaires": 100,
        "rated_power_w": 100.0,
        "standby_power_w": 0.5,
        "nominal_class": "M3",
        "min_safety_class": "M5",
        "is_dark": [True, True, True, True],
        "active_classes": ["M3", "M3", "M3", "M3"],
        "max_dr_dim_step": 0.50,
        "dr_disutility_eur_kwh": [0.20, 0.20, 0.20, 0.20],
    }
    prices = [0.05, 0.80, 0.80, 0.80]
    imp_cap = [10.0, 10.0, 10.0, 10.0]  # Equal to full M3 lighting power (10 kW)!
    res = calculate_urban_public_flexibility(
        {
            "dt_hours": 1.0,
            "import_price_eur_kwh": prices,
            "street_lighting": lighting_cfg,
            "swap_cabinet": {
                "num_bays": 10,
                "pack_capacity_kwh": 2.0,
                "slot_charge_rate_kw": 1.0,
                "cabinet_feeder_cap_kw": 8.0,
                "charging_efficiency": 1.0,
                "self_discharge_rate_per_hour": 0.0,
                "returned_pack_soc_fraction": 0.0,
                "swap_demand_packs": [0.0, 3.0, 0.0, 0.0],
                "min_reserve_packs": 1.0,
                "initial_ready_packs": 2.0,
                "terminal_ready_packs_min": 1.0,
                "allow_shortage": True,
                "shortage_penalty_eur_per_pack": 5.0,
            },
            "feeder": {"import_cap_kw": imp_cap, "export_cap_kw": 0.0},
        }
    )
    ser = res["series"]
    kpis = res["kpis"]
    # Step 0 MUST dim lighting despite import_price (0.05) < dr_disutility (0.20)!
    assert ser["lighting_dr_curtailment_kw"][0] > 3.0
    assert ser["cabinet_flexible_charge_kw"][0] > 3.0
    assert kpis["en13201_safety_compliance_rate"] == 1.0
    assert kpis["feeder_import_cap_compliance_rate"] == 1.0

    # Verify exact HiGHS LP parity
    l_prev = calculate_street_lighting_flexibility(
        {**lighting_cfg, "dt_hours": 1.0, "import_price_eur_kwh": prices}
    )
    lp_cost = _solve_joint_reference_lp(
        n_steps=4,
        dt_hours=1.0,
        p_l_max_kw=l_prev["series"]["adaptive_power_kw"],
        r_l_max_kw=l_prev["series"]["dr_headroom_kw"],
        c_dr_eur_kwh=[0.20] * 4,
        pv_kw=[0.0] * 4,
        allow_pv_curtailment=True,
        imp_cap_kw=imp_cap,
        exp_cap_kw=[0.0] * 4,
        pi_imp=prices,
        pi_exp=[0.0] * 4,
        p_c_cap_kw=[8.0] * 4,
        eta_c=1.0,
        alpha=1.0,
        s_init=4.0,
        s_min=[4.0, 2.0, 2.0, 2.0, 2.0],
        s_max=[4.0, 20.0, 20.0, 20.0, 20.0],
        demands_kwh=[0.0, 6.0, 0.0, 0.0],
        q_max_kwh=[0.0, 6.0, 0.0, 0.0],
        c_short_eur_kwh=2.5,
    )
    assert abs(kpis["flexible_cost_eur"] - lp_cost) < 1e-11
    assert abs(kpis["dp_optimal_cost_eur"] - lp_cost) < 1e-11
    assert kpis["flexible_cost_eur"] <= kpis["baseline_cost_eur"] + 1e-9


def test_non_curtailable_pv_surplus_forced_cabinet_absorption_lp_parity() -> None:
    """When allow_pv_curtailment=False and PV > lighting + export_cap, p_c_lo > 0."""
    prices = [0.20, 0.15, 0.30, 0.25]
    pv_kw = [10.0, 0.0, 0.0, 0.0]
    exp_cap = [4.0, 4.0, 4.0, 4.0]
    res = calculate_urban_public_flexibility(
        {
            "dt_hours": 1.0,
            "import_price_eur_kwh": prices,
            "street_lighting": {
                "num_luminaires": 100,
                "rated_power_w": 50.0,
                "standby_power_w": 0.0,
                "is_dark": [False, True, True, True],
                "daytime_standby_enabled": False,
            },
            "swap_cabinet": {
                "num_bays": 16,
                "pack_capacity_kwh": 1.5,
                "slot_charge_rate_kw": 1.0,
                "cabinet_feeder_cap_kw": 12.0,
                "charging_efficiency": 0.9,
                "self_discharge_rate_per_hour": 0.01,
                "returned_pack_soc_fraction": 0.1,
                "swap_demand_packs": [2.0, 4.0, 4.0, 2.0],
                "min_reserve_packs": 1.0,
                "initial_ready_packs": 6.0,
            },
            "feeder": {
                "import_cap_kw": 15.0,
                "export_cap_kw": exp_cap,
                "pv_generation_kw": pv_kw,
                "export_price_eur_kwh": [0.05] * 4,
                "allow_pv_curtailment": False,
            },
        }
    )
    ser = res["series"]
    kpis = res["kpis"]
    # PV=10, lighting=0, exp_cap=4 => cabinet MUST charge at least 6 kW at step 0!
    assert ser["cabinet_flexible_charge_kw"][0] >= 6.0 - 1e-9
    assert ser["cabinet_baseline_charge_kw"][0] >= 6.0 - 1e-9
    assert ser["pv_curtailment_kw"][0] == pytest.approx(0.0, abs=1e-12)
    assert kpis["flexible_cost_eur"] <= kpis["baseline_cost_eur"] + 1e-9

    l_prev = calculate_street_lighting_flexibility(
        {
            "num_luminaires": 100,
            "rated_power_w": 50.0,
            "standby_power_w": 0.0,
            "is_dark": [False, True, True, True],
            "daytime_standby_enabled": False,
            "import_price_eur_kwh": prices,
        }
    )
    e_swap = 1.5 * 0.9
    demands_kwh = [d * e_swap for d in (2.0, 4.0, 4.0, 2.0)]
    lp_cost = _solve_joint_reference_lp(
        n_steps=4,
        dt_hours=1.0,
        p_l_max_kw=l_prev["series"]["adaptive_power_kw"],
        r_l_max_kw=l_prev["series"]["dr_headroom_kw"],
        c_dr_eur_kwh=[0.0] * 4,
        pv_kw=pv_kw,
        allow_pv_curtailment=False,
        imp_cap_kw=[15.0] * 4,
        exp_cap_kw=exp_cap,
        pi_imp=prices,
        pi_exp=[0.05] * 4,
        p_c_cap_kw=[12.0] * 4,
        eta_c=0.9,
        alpha=0.99,
        s_init=9.0,
        s_min=[9.0, 1.5, 1.5, 1.5, 1.5],
        s_max=[9.0, 24.0, 24.0, 24.0, 24.0],
        demands_kwh=demands_kwh,
        q_max_kwh=demands_kwh,
        c_short_eur_kwh=5.0 / e_swap,
    )
    assert abs(kpis["flexible_cost_eur"] - lp_cost) < 1e-11
    assert abs(kpis["dp_optimal_cost_eur"] - lp_cost) < 1e-11


# ---------------------------------------------------------------------------
# 7. Slope Trick numerical-stability regression tests (Defects 1, 2A, 2B, 3)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("n_steps", "dt_hours", "gamma_hr", "neg_steps"),
    [
        (500, 1.0, 0.50, 10),
        (8_760, 1.0, 0.10, 10),
        (35_040, 0.25, 0.12, 20),
        (24, 1.0, 1.0 - 1e-15, 10),
    ],
)
def test_defect1_renormalize_preserves_decoupled_negative_slope_integral(
    n_steps: int,
    dt_hours: float,
    gamma_hr: float,
    neg_steps: int,
) -> None:
    """_renormalize() must preserve exact negative-slope cost integrals without split-brain."""
    prices = [-0.50] * neg_steps + [0.20] * (n_steps - neg_steps)
    out = calculate_swap_cabinet_flexibility(
        {
            "dt_hours": dt_hours,
            "num_bays": 200,
            "pack_capacity_kwh": 2.0,
            "slot_charge_rate_kw": 1.0,
            "cabinet_feeder_cap_kw": 10.0,
            "charging_efficiency": 1.0,
            "self_discharge_rate_per_hour": gamma_hr,
            "returned_pack_soc_fraction": 0.0,
            "swap_demand_packs": [0.0] * n_steps,
            "min_reserve_packs": 0.0,
            "initial_soc_kwh": 0.0,
            "allow_shortage": False,
            "import_price_eur_kwh": prices,
        }
    )
    k = out["kpis"]
    expected_cost = -0.50 * 10.0 * dt_hours * neg_steps
    assert math.isfinite(k["dp_optimal_cost_eur"])
    assert math.isfinite(k["flexible_cost_eur"])
    assert abs(k["dp_optimal_cost_eur"] - k["flexible_cost_eur"]) < 1e-9
    assert k["flexible_cost_eur"] == pytest.approx(expected_cost, abs=1e-9)
    assert k["flexible_cost_eur"] <= k["baseline_cost_eur"] + 1e-9


def test_defect2a_decayed_negative_segment_trimmed_at_fixed_zero_terminal() -> None:
    """Repro 2A: T=50, alpha=0.5, term=[0,0], prices=[-1.0]+[0.20]*49 -> exact 0.0 EUR."""
    n_steps = 50
    prices = [-1.0] + [0.20] * (n_steps - 1)
    out = calculate_swap_cabinet_flexibility(
        {
            "dt_hours": 1.0,
            "num_bays": 50,
            "pack_capacity_kwh": 2.0,
            "slot_charge_rate_kw": 1.0,
            "cabinet_feeder_cap_kw": 10.0,
            "charging_efficiency": 1.0,
            "self_discharge_rate_per_hour": 0.5,
            "returned_pack_soc_fraction": 0.0,
            "swap_demand_packs": [0.0] * n_steps,
            "min_reserve_packs": 0.0,
            "initial_soc_kwh": 0.0,
            "terminal_soc_min_kwh": 0.0,
            "terminal_soc_max_kwh": 0.0,
            "allow_shortage": False,
            "import_price_eur_kwh": prices,
        }
    )
    k = out["kpis"]
    ser = out["series"]

    lp_cost = _solve_joint_reference_lp(
        n_steps=n_steps,
        dt_hours=1.0,
        p_l_max_kw=[0.0] * n_steps,
        r_l_max_kw=[0.0] * n_steps,
        c_dr_eur_kwh=[0.0] * n_steps,
        pv_kw=[0.0] * n_steps,
        allow_pv_curtailment=True,
        imp_cap_kw=[10.0] * n_steps,
        exp_cap_kw=[0.0] * n_steps,
        pi_imp=prices,
        pi_exp=[min(0.0, p) for p in prices],
        p_c_cap_kw=[10.0] * n_steps,
        eta_c=1.0,
        alpha=0.5,
        s_init=0.0,
        s_min=[0.0] * (n_steps + 1),
        s_max=[0.0] + [100.0] * (n_steps - 1) + [0.0],
        demands_kwh=[0.0] * n_steps,
        q_max_kwh=[0.0] * n_steps,
        c_short_eur_kwh=5.0,
    )

    assert lp_cost == pytest.approx(0.0, abs=1e-12)
    assert abs(k["flexible_cost_eur"] - lp_cost) < 1e-9
    assert abs(k["dp_optimal_cost_eur"] - lp_cost) < 1e-9
    assert ser["flexible_charge_kw"][0] == pytest.approx(0.0, abs=1e-12)
    assert ser["shadow_price_eur_kwh"][0] == pytest.approx(-1.0, abs=1e-9)
    assert k["flexible_cost_eur"] <= k["baseline_cost_eur"] + 1e-9


def test_defect2b_tiny_terminal_demand_with_decayed_negative_segment() -> None:
    """Repro 2B: T=60, alpha=0.5, demands=[0]*59+[1e-13], prices=[-1]+[10]*59 -> -10.0 EUR."""
    n_steps = 60
    prices = [-1.0] + [10.0] * (n_steps - 1)
    demands = [0.0] * (n_steps - 1) + [1e-13]
    out = calculate_swap_cabinet_flexibility(
        {
            "dt_hours": 1.0,
            "num_bays": 100,
            "pack_capacity_kwh": 1.0,
            "slot_charge_rate_kw": 1.0,
            "cabinet_feeder_cap_kw": 10.0,
            "charging_efficiency": 1.0,
            "self_discharge_rate_per_hour": 0.5,
            "returned_pack_soc_fraction": 0.0,
            "swap_demand_packs": demands,
            "min_reserve_packs": 0.0,
            "initial_soc_kwh": 0.0,
            "terminal_soc_min_kwh": 0.0,
            "terminal_soc_max_kwh": 0.0,
            "allow_shortage": False,
            "import_price_eur_kwh": prices,
        }
    )
    k = out["kpis"]

    lp_cost = _solve_joint_reference_lp(
        n_steps=n_steps,
        dt_hours=1.0,
        p_l_max_kw=[0.0] * n_steps,
        r_l_max_kw=[0.0] * n_steps,
        c_dr_eur_kwh=[0.0] * n_steps,
        pv_kw=[0.0] * n_steps,
        allow_pv_curtailment=True,
        imp_cap_kw=[10.0] * n_steps,
        exp_cap_kw=[0.0] * n_steps,
        pi_imp=prices,
        pi_exp=[min(0.0, p) for p in prices],
        p_c_cap_kw=[10.0] * n_steps,
        eta_c=1.0,
        alpha=0.5,
        s_init=0.0,
        s_min=[0.0] * (n_steps + 1),
        s_max=[0.0] + [100.0] * (n_steps - 1) + [0.0],
        demands_kwh=demands,
        q_max_kwh=[0.0] * n_steps,
        c_short_eur_kwh=5.0,
    )

    assert lp_cost == pytest.approx(-10.0, abs=1e-9)
    assert abs(k["flexible_cost_eur"] - lp_cost) < 1e-9
    assert abs(k["dp_optimal_cost_eur"] - lp_cost) < 1e-9
    assert k["flexible_cost_eur"] == pytest.approx(-10.0, abs=1e-9)
    assert k["flexible_cost_eur"] <= k["baseline_cost_eur"] + 1e-9


def test_defect3_equilibrium_terminal_targets_and_true_infeasibility() -> None:
    """Repro 3: Equilibrium terminal targets must stay feasible; truly unreachable fails."""
    # Case 3A: alpha=0.99, T=8760, u_max=10.0, s_init=0.0, terminal=1000.0 - 1e-12
    n_long = 8_760
    out_3a = calculate_swap_cabinet_flexibility(
        {
            "dt_hours": 1.0,
            "num_bays": 1_000,
            "pack_capacity_kwh": 2.0,
            "slot_charge_rate_kw": 1.0,
            "cabinet_feeder_cap_kw": 10.0,
            "charging_efficiency": 1.0,
            "self_discharge_rate_per_hour": 0.01,
            "returned_pack_soc_fraction": 0.0,
            "swap_demand_packs": [0.0] * n_long,
            "min_reserve_packs": 0.0,
            "initial_soc_kwh": 0.0,
            "terminal_soc_min_kwh": 1000.0 - 1e-12,
            "terminal_soc_max_kwh": 1000.0 - 1e-12,
            "allow_shortage": False,
            "import_price_eur_kwh": [0.20] * n_long,
        }
    )
    k_3a = out_3a["kpis"]
    assert abs(k_3a["dp_optimal_cost_eur"] - k_3a["flexible_cost_eur"]) < 1e-9
    assert k_3a["flexible_cost_eur"] <= k_3a["baseline_cost_eur"] + 1e-9
    assert k_3a["terminal_soc_kwh"] == pytest.approx(1000.0 - 1e-12, abs=1e-8)

    # Case 3B: alpha=0.8, T=200, u_max=10.0, s_init=0.0, terminal=50.0
    n_med = 200
    out_3b = calculate_swap_cabinet_flexibility(
        {
            "dt_hours": 1.0,
            "num_bays": 100,
            "pack_capacity_kwh": 2.0,
            "slot_charge_rate_kw": 1.0,
            "cabinet_feeder_cap_kw": 10.0,
            "charging_efficiency": 1.0,
            "self_discharge_rate_per_hour": 0.2,
            "returned_pack_soc_fraction": 0.0,
            "swap_demand_packs": [0.0] * n_med,
            "min_reserve_packs": 0.0,
            "initial_soc_kwh": 0.0,
            "terminal_soc_min_kwh": 50.0,
            "terminal_soc_max_kwh": 50.0,
            "allow_shortage": False,
            "import_price_eur_kwh": [0.20] * n_med,
        }
    )
    k_3b = out_3b["kpis"]
    assert abs(k_3b["dp_optimal_cost_eur"] - k_3b["flexible_cost_eur"]) < 1e-9
    assert k_3b["flexible_cost_eur"] <= k_3b["baseline_cost_eur"] + 1e-9
    assert k_3b["terminal_soc_kwh"] == pytest.approx(50.0, abs=1e-8)

    # Exact HiGHS LP parity on well-conditioned sub-equilibrium target (50.0 - 1e-3)
    target_lp = 50.0 - 1e-3
    out_3b_lp = calculate_swap_cabinet_flexibility(
        {
            "dt_hours": 1.0,
            "num_bays": 100,
            "pack_capacity_kwh": 2.0,
            "slot_charge_rate_kw": 1.0,
            "cabinet_feeder_cap_kw": 10.0,
            "charging_efficiency": 1.0,
            "self_discharge_rate_per_hour": 0.2,
            "returned_pack_soc_fraction": 0.0,
            "swap_demand_packs": [0.0] * n_med,
            "min_reserve_packs": 0.0,
            "initial_soc_kwh": 0.0,
            "terminal_soc_min_kwh": target_lp,
            "terminal_soc_max_kwh": target_lp,
            "allow_shortage": False,
            "import_price_eur_kwh": [0.20] * n_med,
        }
    )
    lp_3b = _solve_joint_reference_lp(
        n_steps=n_med,
        dt_hours=1.0,
        p_l_max_kw=[0.0] * n_med,
        r_l_max_kw=[0.0] * n_med,
        c_dr_eur_kwh=[0.0] * n_med,
        pv_kw=[0.0] * n_med,
        allow_pv_curtailment=True,
        imp_cap_kw=[10.0] * n_med,
        exp_cap_kw=[0.0] * n_med,
        pi_imp=[0.20] * n_med,
        pi_exp=[0.0] * n_med,
        p_c_cap_kw=[10.0] * n_med,
        eta_c=1.0,
        alpha=0.8,
        s_init=0.0,
        s_min=[0.0] * n_med + [target_lp],
        s_max=[0.0] + [200.0] * (n_med - 1) + [target_lp],
        demands_kwh=[0.0] * n_med,
        q_max_kwh=[0.0] * n_med,
        c_short_eur_kwh=5.0,
    )
    assert abs(out_3b_lp["kpis"]["flexible_cost_eur"] - lp_3b) < 1e-9
    assert abs(out_3b_lp["kpis"]["dp_optimal_cost_eur"] - lp_3b) < 1e-9

    # Truly infeasible target (1000.0 + 1e-4) MUST still raise ValueError
    with pytest.raises(ValueError, match="Infeasible"):
        calculate_swap_cabinet_flexibility(
            {
                "dt_hours": 1.0,
                "num_bays": 1_000,
                "pack_capacity_kwh": 2.0,
                "slot_charge_rate_kw": 1.0,
                "cabinet_feeder_cap_kw": 10.0,
                "charging_efficiency": 1.0,
                "self_discharge_rate_per_hour": 0.01,
                "returned_pack_soc_fraction": 0.0,
                "swap_demand_packs": [0.0] * n_long,
                "min_reserve_packs": 0.0,
                "initial_soc_kwh": 0.0,
                "terminal_soc_min_kwh": 1000.0 + 1e-4,
                "terminal_soc_max_kwh": 1000.0 + 1e-4,
                "allow_shortage": False,
                "import_price_eur_kwh": [0.20] * n_long,
            }
        )


def test_round18_export_price_exceeding_import_price_rejected() -> None:
    """Regression: export_price > import_price must raise ValueError (no arbitrage)."""
    base_params: dict[str, Any] = {
        "dt_hours": 1.0,
        "import_price_eur_kwh": [0.10, 0.12, 0.15, 0.10],
        "feeder": {
            "export_price_eur_kwh": [0.10, 0.25, 0.15, 0.10],
            "pv_generation_kw": [0.0, 5.0, 5.0, 0.0],
        },
        "lighting": {
            "num_luminaires": 10,
            "nominal_power_w": 100.0,
            "ambient_darkness_profile": [1.0, 1.0, 1.0, 1.0],
        },
        "swap_cabinet": {
            "num_bays": 4,
            "pack_capacity_kwh": 2.0,
            "slot_charge_rate_kw": 1.0,
            "cabinet_feeder_cap_kw": 4.0,
            "swap_demand_packs": [0.0, 0.0, 0.0, 0.0],
        },
    }
    with pytest.raises(ValueError, match="Export price"):
        calculate_urban_public_flexibility(base_params)

    # Equal export and import prices are valid and never arbitrage simultaneously
    equal_params = {
        **base_params,
        "feeder": {
            "export_price_eur_kwh": [0.10, 0.12, 0.15, 0.10],
            "pv_generation_kw": [0.0, 5.0, 5.0, 0.0],
        },
    }
    res = calculate_urban_public_flexibility(equal_params)
    imp = res["series"]["feeder_flexible_import_kw"]
    exp = res["series"]["feeder_flexible_export_kw"]
    assert all(p_i * p_e <= 1e-12 for p_i, p_e in zip(imp, exp, strict=True))
