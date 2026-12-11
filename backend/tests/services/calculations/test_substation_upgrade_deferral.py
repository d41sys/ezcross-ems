"""Comprehensive verification suite for IEC 60076-7 substation thermal & NPV upgrade deferral engine.

Covers:
1. AST purity & zero-bare-sum static enforcement.
2. IEC 60076-7 Clause 8.2 ODE verification against scipy.integrate.solve_ivp(DOP853)
   across ONAN, ONAF, OFAF, ODAF presets to < 1e-7 deg C.
3. IEC 60076-7 Clause 6 aging rates, continuous intra-step peak overshoot, and Table 4 limits.
4. Multi-transformer impedance load sharing, optimal active thermal/loss reconfiguration,
   and N-1 worst-unit contingency headroom & peak-shaving sizing.
5. Exact O(T log T) Slope Trick BESS dispatch cross-checked against independent dense
   scipy.optimize.linprog(method="highs") across 70 randomized trials to < 1e-9 EUR.
6. Multi-year CAGR load growth projection, post-BESS IEC verification, NPV deferral
   accounting identities, and strict baseline/with_bess/delta reporting.
7. 8,760h and 35,040-step (15-min MTU) zero-drift stress runs (no wall-clock assertions).
8. 220 randomized property-based fuzz trials, caller immutability, and exhaustive
   NaN/Inf/bool/range/infeasibility validation.
"""

from __future__ import annotations

import ast
import copy
import math
import pathlib
import random
from collections.abc import Sequence
from typing import Any

import numpy as np
import pytest
from numpy.typing import NDArray
from scipy.integrate import quad, solve_ivp  # type: ignore[import-untyped]
from scipy.optimize import linprog  # type: ignore[import-untyped]

from app.services.calculations import substation_upgrade_deferral as mod
from app.services.calculations.substation_upgrade_deferral import (
    IEC_COOLING_PRESETS,
    CoolingMode,
    InsulationType,
    analyze_n_minus_1_contingency,
    analyze_substation_upgrade_deferral,
    compute_iec_aging_rate,
    compute_parallel_load_sharing,
    simulate_iec_60076_7_thermal,
    solve_substation_bess_peak_shaving,
)

# ---------------------------------------------------------------------------
# Independent Scientific Oracles (scipy DOP853 ODE + scipy HiGHS LP)
# ---------------------------------------------------------------------------


def _solve_iec_ode_dop853(
    load_factors: Sequence[float],
    ambient_temps: Sequence[float],
    dt_hours: float,
    cooling_mode: CoolingMode,
    insulation_type: InsulationType,
    init_top_oil_c: float,
    init_delta_h1_k: float,
    init_delta_h2_k: float,
) -> tuple[list[float], list[float], list[float], list[float], float, float]:
    """Independent high-precision scipy DOP853 reference integrator for IEC 60076-7 Clause 8.2."""
    p = IEC_COOLING_PRESETS[cooling_mode]
    dt_min = dt_hours * 60.0
    tau_o_eff = p.k11 * p.tau_o_min
    tau_1 = p.k22 * p.tau_w_min
    tau_2 = p.tau_o_min / p.k22
    is_tu = insulation_type == "thermally_upgraded"

    y_cur: NDArray[np.float64] = np.array(
        [init_top_oil_c, init_delta_h1_k, init_delta_h2_k, 0.0], dtype=np.float64
    )
    top_oil: list[float] = []
    hot_spot: list[float] = []
    h1_out: list[float] = []
    h2_out: list[float] = []
    max_hs_cont = float(init_top_oil_c + init_delta_h1_k - init_delta_h2_k)

    for k_pu, theta_a in zip(load_factors, ambient_temps, strict=True):
        oil_ss = (
            theta_a
            + (((1.0 + k_pu * k_pu * p.loss_ratio_r) / (1.0 + p.loss_ratio_r)) ** p.x)
            * p.delta_theta_or_k
        )
        k_pow_y = (k_pu**p.y) if k_pu > 0.0 else 0.0
        h1_ss = p.k21 * k_pow_y * p.delta_theta_hr_k
        h2_ss = (p.k21 - 1.0) * k_pow_y * p.delta_theta_hr_k

        def rhs(
            _t: float,
            state: NDArray[np.float64],
            _oil_ss: float = oil_ss,
            _h1_ss: float = h1_ss,
            _h2_ss: float = h2_ss,
        ) -> list[float]:
            th_o = float(state[0])
            dh1 = float(state[1])
            dh2 = float(state[2])
            th_h = th_o + dh1 - dh2
            if is_tu:
                v_age = math.exp((15000.0 / 383.0) - (15000.0 / (th_h + 273.0)))
            else:
                v_age = math.pow(2.0, (th_h - 98.0) / 6.0)
            return [
                (_oil_ss - th_o) / tau_o_eff,
                (_h1_ss - dh1) / tau_1,
                (_h2_ss - dh2) / tau_2,
                v_age / 60.0,  # aging hours per minute
            ]

        t_eval = np.linspace(0.0, dt_min, 61)
        sol = solve_ivp(
            rhs,
            (0.0, dt_min),
            y_cur,
            method="DOP853",
            t_eval=t_eval,
            rtol=1e-12,
            atol=1e-13,
        )
        assert sol.success, f"DOP853 failed: {sol.message}"
        hs_grid = sol.y[0] + sol.y[1] - sol.y[2]
        step_max = float(np.max(hs_grid))
        if step_max > max_hs_cont:
            max_hs_cont = step_max
        y_cur = sol.y[:, -1]
        top_oil.append(float(y_cur[0]))
        h1_out.append(float(y_cur[1]))
        h2_out.append(float(y_cur[2]))
        hot_spot.append(float(y_cur[0] + y_cur[1] - y_cur[2]))

    return top_oil, hot_spot, h1_out, h2_out, float(y_cur[3]), max_hs_cont


def _solve_bess_dense_highs(
    load_mw: Sequence[float],
    prices: Sequence[float],
    net_min_mw: Sequence[float],
    net_max_mw: Sequence[float],
    dt_hours: float,
    bess: dict[str, Any],
) -> tuple[bool, float]:
    """Independent dense LP oracle solved with scipy.optimize.linprog(method='highs').

    Variables: [p_c[0..T-1], p_d[0..T-1], e[1..T]] (3*T variables).
    Minimizes BESS-only cost sum_t dt * [(pi_t + c_deg_c) p_{c,t} + (-pi_t + c_deg_d) p_{d,t}].
    """
    n = len(load_mw)
    eta_c = float(bess["charge_efficiency"])
    eta_d = float(bess["discharge_efficiency"])
    p_c_max = float(bess["max_charge_mw"])
    p_d_max = float(bess["max_discharge_mw"])
    e_min = float(bess["soc_min_mwh"])
    e_max = float(bess["soc_max_mwh"])
    e_init = float(bess["soc_init_mwh"])
    e_term_min = float(bess.get("soc_terminal_min_mwh", e_min))
    e_term_max = float(bess.get("soc_terminal_max_mwh", e_max))
    c_deg_c = float(bess.get("charge_degradation_eur_per_mwh", 0.0))
    c_deg_d = float(bess.get("discharge_degradation_eur_per_mwh", 0.0))

    n_vars = 3 * n
    c = np.zeros(n_vars, dtype=np.float64)
    for t in range(n):
        c[t] = (prices[t] + c_deg_c) * dt_hours
        c[n + t] = (-prices[t] + c_deg_d) * dt_hours

    # Equality constraints: e_{t+1} - e_t - dt*eta_c*p_{c,t} + (dt/eta_d)*p_{d,t} = 0
    a_eq = np.zeros((n, n_vars), dtype=np.float64)
    b_eq = np.zeros(n, dtype=np.float64)
    for t in range(n):
        a_eq[t, t] = -dt_hours * eta_c
        a_eq[t, n + t] = dt_hours / eta_d
        a_eq[t, 2 * n + t] = 1.0
        if t == 0:
            b_eq[t] = e_init
        else:
            a_eq[t, 2 * n + t - 1] = -1.0

    # Inequality constraints:
    #   p_{c,t} - p_{d,t} <= net_max_mw[t] - load_mw[t]
    #  -p_{c,t} + p_{d,t} <= -(net_min_mw[t] - load_mw[t])
    a_ub = np.zeros((2 * n, n_vars), dtype=np.float64)
    b_ub = np.zeros(2 * n, dtype=np.float64)
    for t in range(n):
        a_ub[2 * t, t] = 1.0
        a_ub[2 * t, n + t] = -1.0
        b_ub[2 * t] = net_max_mw[t] - load_mw[t]

        a_ub[2 * t + 1, t] = -1.0
        a_ub[2 * t + 1, n + t] = 1.0
        b_ub[2 * t + 1] = load_mw[t] - net_min_mw[t]

    bounds: list[tuple[float, float]] = []
    for _ in range(n):
        bounds.append((0.0, p_c_max))
    for _ in range(n):
        bounds.append((0.0, p_d_max))
    for t in range(n):
        if t == n - 1:
            bounds.append((e_term_min, e_term_max))
        else:
            bounds.append((e_min, e_max))

    res = linprog(
        c=c,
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
    if not res.success:
        return False, math.nan
    return True, float(res.fun)


# ---------------------------------------------------------------------------
# 1. AST Purity & Zero-Bare-sum() Enforcement
# ---------------------------------------------------------------------------


def test_module_ast_purity_and_zero_bare_sum() -> None:
    """Enforce stdlib-only allowlist, zero bare sum(), and zero IO/side-effect calls."""
    module_path = pathlib.Path(mod.__file__ or "")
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
    forbidden_calls = {"sum", "open", "print", "eval", "exec", "__import__"}

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name in allowed_imports, f"Disallowed import: {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            assert node.module in allowed_imports, (
                f"Disallowed import-from: {node.module}"
            )
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            assert node.func.id not in forbidden_calls, (
                f"Forbidden call: {node.func.id}"
            )


# ---------------------------------------------------------------------------
# 2. IEC 60076-7 Clause 8.2 ODE & Clause 6 Aging Verification
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("cooling_mode", ["ONAN", "ONAF", "OFAF", "ODAF"])
@pytest.mark.parametrize(
    "insulation_type", ["thermally_upgraded", "non_thermally_upgraded"]
)
@pytest.mark.parametrize("dt_hours", [1.0, 0.25])
def test_iec_60076_7_ode_matches_scipy_dop853(
    cooling_mode: CoolingMode,
    insulation_type: InsulationType,
    dt_hours: float,
) -> None:
    """Verify exact IEC 60076-7 ODE solution and aging integral vs DOP853 to < 1e-7."""
    load_factors = [0.5, 0.65, 1.35, 1.65, 1.72, 1.4, 0.85, 0.55, 1.5, 1.25, 0.7, 0.4]
    ambient_temps = [
        15.0,
        17.0,
        24.0,
        31.0,
        34.0,
        32.0,
        28.0,
        22.0,
        26.0,
        25.0,
        20.0,
        16.0,
    ]
    init_o = 38.5
    init_h1 = 18.0
    init_h2 = 6.5

    ref_o, ref_hs, ref_h1, ref_h2, ref_lol, ref_peak_cont = _solve_iec_ode_dop853(
        load_factors=load_factors,
        ambient_temps=ambient_temps,
        dt_hours=dt_hours,
        cooling_mode=cooling_mode,
        insulation_type=insulation_type,
        init_top_oil_c=init_o,
        init_delta_h1_k=init_h1,
        init_delta_h2_k=init_h2,
    )

    out = simulate_iec_60076_7_thermal(
        {
            "load_factor": load_factors,
            "ambient_temp_c": ambient_temps,
            "dt_hours": dt_hours,
            "cooling_mode": cooling_mode,
            "insulation_type": insulation_type,
            "initial_top_oil_c": init_o,
            "initial_delta_h1_k": init_h1,
            "initial_delta_h2_k": init_h2,
            "steady_state_init": False,
        }
    )

    ts = out["timeseries"]
    max_err_o = max(abs(a - b) for a, b in zip(ts["top_oil_c"], ref_o, strict=True))
    max_err_hs = max(abs(a - b) for a, b in zip(ts["hot_spot_c"], ref_hs, strict=True))
    max_err_h1 = max(abs(a - b) for a, b in zip(ts["delta_h1_k"], ref_h1, strict=True))
    max_err_h2 = max(abs(a - b) for a, b in zip(ts["delta_h2_k"], ref_h2, strict=True))

    assert max_err_o < 1e-7
    assert max_err_hs < 1e-7
    assert max_err_h1 < 1e-7
    assert max_err_h2 < 1e-7

    lol_calc = float(out["summary"]["loss_of_life_hours"])
    rel_lol_err = abs(lol_calc - ref_lol) / max(1e-12, abs(ref_lol))
    assert rel_lol_err < 1e-7

    # Continuous intra-step peak hot-spot must be >= DOP853 61-point grid peak (up to grid discretization)
    assert float(out["summary"]["peak_hot_spot_c"]) >= ref_peak_cont - 1e-6


def test_iec_intra_step_hot_spot_overshoot_detected() -> None:
    """Verify two-exponential overshoot inside a 60-min step is captured accurately."""
    # Pre-warmed oil (theta_o close to ultimate) + sudden load jump on ONAF
    # (k21 = 2.0, tau_1 = 14 min << tau_2 = 75 min) causes hot-spot gradient to
    # peak inside the hour and then decay as delta_h2 catches up.
    out = simulate_iec_60076_7_thermal(
        {
            "load_factor": [1.55],
            "ambient_temp_c": [25.0],
            "dt_hours": 1.0,
            "cooling_mode": "ONAF",
            "initial_top_oil_c": 122.0,
            "initial_delta_h1_k": 5.0,
            "initial_delta_h2_k": 2.5,
            "steady_state_init": False,
        }
    )
    peak_cont = float(out["summary"]["peak_hot_spot_c"])
    peak_end = float(out["summary"]["peak_hot_spot_step_end_c"])
    # Check against fine DOP853 grid
    _, _, _, _, _, ref_peak = _solve_iec_ode_dop853(
        load_factors=[1.55],
        ambient_temps=[25.0],
        dt_hours=1.0,
        cooling_mode="ONAF",
        insulation_type="thermally_upgraded",
        init_top_oil_c=122.0,
        init_delta_h1_k=5.0,
        init_delta_h2_k=2.5,
    )
    assert peak_cont > peak_end + 1.0
    assert abs(peak_cont - ref_peak) < 1e-3


def _exact_quad_aging_and_odaf_peak(
    load_factors: Sequence[float],
    ambient_temps: Sequence[float],
    dt_hours: float,
    cooling_mode: CoolingMode,
    insulation_type: InsulationType,
    *,
    tau_w_min_override: float | None = None,
) -> tuple[float, list[float]]:
    """Independent exact scipy.integrate.quad aging oracle + exact 2-exp ODAF step peaks."""
    preset = IEC_COOLING_PRESETS[cooling_mode]
    tau_w = preset.tau_w_min if tau_w_min_override is None else tau_w_min_override
    tau_o_eff = preset.k11 * preset.tau_o_min
    tau_1 = preset.k22 * tau_w
    tau_2 = preset.tau_o_min / preset.k22
    dt_min = dt_hours * 60.0
    is_tu = insulation_type == "thermally_upgraded"

    def ss(k_pu: float, theta_a: float) -> tuple[float, float, float]:
        oil_ss = (
            theta_a
            + (
                (
                    (1.0 + k_pu * k_pu * preset.loss_ratio_r)
                    / (1.0 + preset.loss_ratio_r)
                )
                ** preset.x
            )
            * preset.delta_theta_or_k
        )
        k_y = (k_pu**preset.y) if k_pu > 0.0 else 0.0
        return (
            oil_ss,
            preset.k21 * k_y * preset.delta_theta_hr_k,
            (preset.k21 - 1.0) * k_y * preset.delta_theta_hr_k,
        )

    th_o, h1, h2 = ss(load_factors[0], ambient_temps[0])
    total_lol_terms: list[float] = []
    step_peaks: list[float] = []

    for k_pu, theta_a in zip(load_factors, ambient_temps, strict=True):
        oil_u, h1_u, h2_u = ss(k_pu, theta_a)
        d_o = th_o - oil_u
        d_1 = h1 - h1_u
        d_2 = h2 - h2_u
        const_u = oil_u + h1_u - h2_u

        def hs_at(
            s: float,
            _const_u: float = const_u,
            _d_o: float = d_o,
            _d_1: float = d_1,
            _d_2: float = d_2,
        ) -> float:
            return (
                _const_u
                + _d_o * math.exp(-s / tau_o_eff)
                + _d_1 * math.exp(-s / tau_1)
                - _d_2 * math.exp(-s / tau_2)
            )

        def aging_integrand(s: float) -> float:
            th_h = hs_at(s)
            if is_tu:
                return math.exp((15000.0 / 383.0) - (15000.0 / (th_h + 273.0))) / 60.0
            return math.pow(2.0, (th_h - 98.0) / 6.0) / 60.0

        val, _err = quad(
            aging_integrand, 0.0, dt_min, epsabs=1e-14, epsrel=1e-13, limit=200
        )
        total_lol_terms.append(float(val))

        hs_start = hs_at(0.0)
        hs_end = hs_at(dt_min)
        step_peak = max(hs_start, hs_end)
        if d_2 == 0.0:
            c_o = -d_o / tau_o_eff
            c_1 = -d_1 / tau_1
            if c_o * c_1 < 0.0 and tau_o_eff != tau_1:
                t_star = math.log(-c_1 / c_o) / ((1.0 / tau_1) - (1.0 / tau_o_eff))
                if 0.0 < t_star < dt_min:
                    step_peak = max(step_peak, hs_at(t_star))
        step_peaks.append(step_peak)

        th_o = oil_u + d_o * math.exp(-dt_min / tau_o_eff)
        h1 = h1_u + d_1 * math.exp(-dt_min / tau_1)
        h2 = h2_u + d_2 * math.exp(-dt_min / tau_2)

    return math.fsum(total_lol_terms), step_peaks


@pytest.mark.parametrize("cooling_mode", ["ONAN", "ONAF", "OFAF", "ODAF"])
@pytest.mark.parametrize(
    "insulation_type", ["thermally_upgraded", "non_thermally_upgraded"]
)
def test_defect1_fast_winding_step_load_lol_matches_quad_to_1e_10(
    cooling_mode: CoolingMode,
    insulation_type: InsulationType,
) -> None:
    """Regression for Defect 1: K: 0.4 -> 1.8 step load must hit rel_lol_err < 1e-10 vs quad."""
    load_factors = [0.4, 1.8, 1.8, 0.4]
    ambient_temps = [25.0] * len(load_factors)
    ref_lol, _ = _exact_quad_aging_and_odaf_peak(
        load_factors=load_factors,
        ambient_temps=ambient_temps,
        dt_hours=1.0,
        cooling_mode=cooling_mode,
        insulation_type=insulation_type,
    )
    out = simulate_iec_60076_7_thermal(
        {
            "load_factor": load_factors,
            "ambient_temp_c": ambient_temps,
            "dt_hours": 1.0,
            "cooling_mode": cooling_mode,
            "insulation_type": insulation_type,
            "steady_state_init": True,
        }
    )
    calc_lol = float(out["summary"]["loss_of_life_hours"])
    rel_err = abs(calc_lol - ref_lol) / max(1e-12, abs(ref_lol))
    assert rel_err < 1e-10


@pytest.mark.parametrize("cooling_mode", ["OFAF", "ODAF"])
@pytest.mark.parametrize(
    "insulation_type", ["thermally_upgraded", "non_thermally_upgraded"]
)
def test_defect1_cyclic_iec_table4_and_custom_tau_w_matches_quad_and_dop853(
    cooling_mode: CoolingMode,
    insulation_type: InsulationType,
) -> None:
    """Regression for Defect 1: cyclic Table 4 profile & fast custom tau_w_min=2.0 (< 1e-10)."""
    cyclic_k = [0.5, 0.6, 1.5, 1.6, 0.4, 1.8, 0.3, 1.2] * 3
    ambient = [25.0] * len(cyclic_k)
    ref_lol_quad, _ = _exact_quad_aging_and_odaf_peak(
        load_factors=cyclic_k,
        ambient_temps=ambient,
        dt_hours=1.0,
        cooling_mode=cooling_mode,
        insulation_type=insulation_type,
    )
    out_cyclic = simulate_iec_60076_7_thermal(
        {
            "load_factor": cyclic_k,
            "ambient_temp_c": ambient,
            "dt_hours": 1.0,
            "cooling_mode": cooling_mode,
            "insulation_type": insulation_type,
            "steady_state_init": True,
        }
    )
    rel_err_cyclic = abs(
        float(out_cyclic["summary"]["loss_of_life_hours"]) - ref_lol_quad
    ) / max(1e-12, abs(ref_lol_quad))
    assert rel_err_cyclic < 1e-10

    # Also verify against DOP853 on the same cyclic profile
    init_st = out_cyclic["initial_state"]
    _, _, _, _, ref_lol_dop, _ = _solve_iec_ode_dop853(
        load_factors=cyclic_k,
        ambient_temps=ambient,
        dt_hours=1.0,
        cooling_mode=cooling_mode,
        insulation_type=insulation_type,
        init_top_oil_c=float(init_st["top_oil_c"]),
        init_delta_h1_k=float(init_st["delta_h1_k"]),
        init_delta_h2_k=float(init_st["delta_h2_k"]),
    )
    rel_err_dop = abs(
        float(out_cyclic["summary"]["loss_of_life_hours"]) - ref_lol_dop
    ) / max(1e-12, abs(ref_lol_dop))
    assert rel_err_dop < 1e-9

    # Custom fast winding time constant tau_w_min = 2.0 min (and 0.5 min)
    for custom_tau_w in (2.0, 0.5):
        step_k = [0.4, 1.8, 0.4]
        step_amb = [25.0, 25.0, 25.0]
        ref_fast, _ = _exact_quad_aging_and_odaf_peak(
            load_factors=step_k,
            ambient_temps=step_amb,
            dt_hours=1.0,
            cooling_mode=cooling_mode,
            insulation_type=insulation_type,
            tau_w_min_override=custom_tau_w,
        )
        out_fast = simulate_iec_60076_7_thermal(
            {
                "load_factor": step_k,
                "ambient_temp_c": step_amb,
                "dt_hours": 1.0,
                "cooling_mode": cooling_mode,
                "insulation_type": insulation_type,
                "tau_w_min": custom_tau_w,
                "steady_state_init": True,
            }
        )
        rel_fast = abs(
            float(out_fast["summary"]["loss_of_life_hours"]) - ref_fast
        ) / max(1e-12, abs(ref_fast))
        assert rel_fast < 1e-10


@pytest.mark.parametrize(
    ("load_factors", "ambient_temps", "dt_hours", "tau_w_override"),
    [
        ([1.8, 0.2, 1.3], [20.0, 20.0, 20.0], 0.5, None),
        ([1.9, 0.2, 1.1], [35.0, 20.0, 15.0], 1.0, None),
        ([1.6, 0.1, 1.2], [25.0, 25.0, 25.0], 0.25, 3.0),
    ],
)
def test_defect2_odaf_interior_hot_spot_peak_matches_exact_closed_form(
    load_factors: list[float],
    ambient_temps: list[float],
    dt_hours: float,
    tau_w_override: float | None,
) -> None:
    """Regression for Defect 2: ODAF (k21=1.0) cooling oil + heating winding interior peak (< 1e-11 C)."""
    ref_lol, ref_peaks = _exact_quad_aging_and_odaf_peak(
        load_factors=load_factors,
        ambient_temps=ambient_temps,
        dt_hours=dt_hours,
        cooling_mode="ODAF",
        insulation_type="thermally_upgraded",
        tau_w_min_override=tau_w_override,
    )
    payload: dict[str, Any] = {
        "load_factor": load_factors,
        "ambient_temp_c": ambient_temps,
        "dt_hours": dt_hours,
        "cooling_mode": "ODAF",
        "insulation_type": "thermally_upgraded",
        "steady_state_init": True,
    }
    if tau_w_override is not None:
        payload["tau_w_min"] = tau_w_override

    out = simulate_iec_60076_7_thermal(payload)
    ts = out["timeseries"]
    calc_step2_peak = float(ts["hot_spot_peak_c"][2])
    calc_step2_end = float(ts["hot_spot_c"][2])
    calc_step1_end = float(ts["hot_spot_c"][1])

    # Confirm step 2 truly exhibits a strict interior maximum above both endpoints
    assert ref_peaks[2] > max(calc_step1_end, calc_step2_end) + 1e-2
    assert abs(calc_step2_peak - ref_peaks[2]) < 1e-11
    for step_idx, ref_p in enumerate(ref_peaks):
        assert abs(float(ts["hot_spot_peak_c"][step_idx]) - ref_p) < 1e-11

    rel_lol_err = abs(float(out["summary"]["loss_of_life_hours"]) - ref_lol) / max(
        1e-12, abs(ref_lol)
    )
    assert rel_lol_err < 1e-10


def test_iec_aging_rates_and_steady_state_consistency() -> None:
    """Check IEC 60076-7 Clause 6 exact reference points and rated steady state."""
    assert compute_iec_aging_rate(110.0, "thermally_upgraded") == pytest.approx(
        1.0, abs=1e-12
    )
    assert compute_iec_aging_rate(98.0, "non_thermally_upgraded") == pytest.approx(
        1.0, abs=1e-12
    )
    assert compute_iec_aging_rate(104.0, "non_thermally_upgraded") == pytest.approx(
        2.0, abs=1e-12
    )
    assert compute_iec_aging_rate(110.0, "non_thermally_upgraded") == pytest.approx(
        4.0, abs=1e-12
    )
    assert compute_iec_aging_rate(92.0, "non_thermally_upgraded") == pytest.approx(
        0.5, abs=1e-12
    )

    # All 4 IEC power presets have delta_theta_or + delta_theta_hr = 78 K -> 98 C at K=1, 20 C ambient
    for mode in ("ONAN", "ONAF", "OFAF", "ODAF"):
        out = simulate_iec_60076_7_thermal(
            {
                "load_mva": [40.0] * 24,
                "rated_mva": 40.0,
                "ambient_temp_c": 20.0,
                "dt_hours": 1.0,
                "cooling_mode": mode,
                "insulation_type": "non_thermally_upgraded",
                "include_timeseries": False,
            }
        )
        assert "timeseries" not in out
        assert out["summary"]["peak_hot_spot_c"] == pytest.approx(98.0, abs=1e-12)
        assert out["summary"]["loss_of_life_hours"] == pytest.approx(24.0, abs=1e-10)
        assert out["summary"]["loss_of_life_days"] == pytest.approx(1.0, abs=1e-10)
        assert out["summary"]["average_relative_aging_rate"] == pytest.approx(
            1.0, abs=1e-10
        )
        assert out["compliance"]["normal_cyclic_compliant"] is True


def test_iec_table4_compliance_and_bubble_risk_flags() -> None:
    """Verify 120 C normal, 140 C LTE/bubble-warning, and 160 C STE/bubble-critical flags."""
    # Extreme overload pushes hot-spot well above 160 C
    out_extreme = simulate_iec_60076_7_thermal(
        {
            "load_factor": [1.95] * 6,
            "ambient_temp_c": 35.0,
            "dt_hours": 1.0,
            "cooling_mode": "ONAF",
        }
    )
    comp = out_extreme["compliance"]
    assert comp["normal_cyclic_compliant"] is False
    assert comp["long_term_emergency_compliant"] is False
    assert comp["short_term_emergency_compliant"] is False
    assert comp["bubble_formation_warning"] is True
    assert comp["bubble_formation_critical"] is True
    assert comp["hours_above_120_c"] > 0.0
    assert comp["hours_above_140_c"] > 0.0
    assert comp["hours_above_160_c"] > 0.0

    # Custom parameter override + custom thermal limits
    out_custom = simulate_iec_60076_7_thermal(
        {
            "load_factor": [0.9, 1.0],
            "ambient_temp_c": 20.0,
            "cooling_mode": "ONAN",
            "tau_o_min": 180.0,
            "thermal_limits": {
                "normal_cyclic_hot_spot_c": 115.0,
                "long_term_emergency_hot_spot_c": 135.0,
                "short_term_emergency_hot_spot_c": 155.0,
            },
        }
    )
    assert out_custom["parameters"]["tau_o_min"] == 180.0
    assert out_custom["compliance"]["normal_cyclic_compliant"] is True


# ---------------------------------------------------------------------------
# 3. Multi-Transformer Impedance Sharing & N-1 Contingency Analysis
# ---------------------------------------------------------------------------


def test_parallel_impedance_sharing_and_active_reconfiguration() -> None:
    """Verify exact S_i proportional to S_rated_i / z_pu_i and optimal reconfiguration."""
    transformers = [
        {
            "id": "TX-A",
            "rated_mva": 40.0,
            "impedance_pu": 0.08,
            "no_load_loss_kw": 25.0,
            "load_loss_kw": 190.0,
        },
        {
            "id": "TX-B",
            "rated_mva": 25.0,
            "impedance_pu": 0.12,
            "no_load_loss_kw": 18.0,
            "load_loss_kw": 110.0,
        },
        {
            "id": "TX-C",
            "rated_mva": 30.0,
            "impedance_pu": 0.10,
            "no_load_loss_kw": 20.0,
            "load_loss_kw": 135.0,
        },
    ]
    load_profile = [35.0, 55.0, 80.0, 60.0]
    res = compute_parallel_load_sharing(
        {
            "transformers": transformers,
            "substation_load_mva": load_profile,
            "dt_hours": 1.0,
        }
    )

    # Expected admittances: 40/0.08=500, 25/0.12=208.3333..., 30/0.10=300 -> total=1008.3333...
    y_a, y_b, y_c = 40.0 / 0.08, 25.0 / 0.12, 30.0 / 0.10
    y_tot = math.fsum((y_a, y_b, y_c))
    imp = res["impedance_sharing"]
    assert imp["limiting_transformer_id"] == "TX-A"
    assert imp["units"][0]["load_share_fraction"] == pytest.approx(
        y_a / y_tot, rel=1e-12
    )
    assert imp["units"][1]["load_share_fraction"] == pytest.approx(
        y_b / y_tot, rel=1e-12
    )
    assert imp["units"][2]["load_share_fraction"] == pytest.approx(
        y_c / y_tot, rel=1e-12
    )
    assert math.fsum(u["load_share_fraction"] for u in imp["units"]) == pytest.approx(
        1.0, abs=1e-12
    )

    # Effective firm MVA = z_min * sum(S_i / z_i) = 0.08 * 1008.3333... = 80.6667 < 95.0
    expected_eff = 0.08 * y_tot
    assert imp["effective_firm_mva"] == pytest.approx(expected_eff, rel=1e-12)
    assert imp["mismatch_derating_mva"] == pytest.approx(95.0 - expected_eff, rel=1e-12)

    # Optimal thermal equalization recovers full 95 MVA
    therm = res["optimal_thermal_reconfiguration"]
    assert therm["effective_firm_mva"] == pytest.approx(95.0, rel=1e-12)
    assert therm["recovered_capacity_mva"] == pytest.approx(
        95.0 - expected_eff, rel=1e-12
    )

    # Optimal loss reconfiguration has <= electrical losses than both impedance and thermal-equalized
    loss_opt = res["optimal_loss_reconfiguration"]
    assert loss_opt["total_losses_mwh"] <= imp["total_losses_mwh"] + 1e-12
    assert loss_opt["total_losses_mwh"] <= therm["total_losses_mwh"] + 1e-12
    assert loss_opt["loss_savings_vs_impedance_mwh"] >= 0.0

    # Scalar substation_load_mva and zero load_loss_kw fallback
    res_scalar = compute_parallel_load_sharing(
        {
            "transformers": [
                {
                    "id": "T1",
                    "rated_mva": 20.0,
                    "impedance_pu": 0.10,
                    "load_loss_kw": 0.0,
                },
                {
                    "id": "T2",
                    "rated_mva": 20.0,
                    "impedance_pu": 0.10,
                    "load_loss_kw": 0.0,
                },
            ],
            "substation_load_mva": 30.0,
            "include_timeseries": False,
        }
    )
    assert res_scalar["impedance_sharing"]["effective_firm_mva"] == pytest.approx(
        40.0, rel=1e-12
    )
    assert "load_mva" not in res_scalar["impedance_sharing"]["units"][0]


def test_n_minus_1_contingency_exact_headroom_and_peak_shaving() -> None:
    """Verify worst-unit N-1 identification and exact bisected thermal headroom."""
    transformers = [
        {"id": "TX-1", "rated_mva": 30.0, "impedance_pu": 0.10, "cooling_mode": "ONAF"},
        {"id": "TX-2", "rated_mva": 20.0, "impedance_pu": 0.08, "cooling_mode": "ONAF"},
    ]
    # 24-hour diurnal load peaking at 32 MW (pf=0.95 -> ~33.7 MVA):
    # If TX-1 (30 MVA) trips, TX-2 (20 MVA) carries all 33.7 MVA -> K=1.68 -> hot-spot > 140 C!
    load_mw = [
        14.0,
        13.0,
        12.0,
        12.0,
        13.0,
        15.0,
        19.0,
        23.0,
        26.0,
        28.0,
        29.0,
        30.0,
        31.0,
        31.5,
        32.0,
        32.0,
        31.0,
        30.0,
        28.0,
        25.0,
        22.0,
        19.0,
        17.0,
        15.0,
    ]
    res = analyze_n_minus_1_contingency(
        {
            "transformers": transformers,
            "load_mw": load_mw,
            "power_factor": 0.95,
            "ambient_temp_c": 28.0,
            "dt_hours": 1.0,
        }
    )
    n1 = res["n_minus_1"]
    assert n1["applicable"] is True
    assert n1["worst_outage_transformer_id"] == "TX-1"
    assert n1["compliant"] is False
    assert float(n1["peak_hot_spot_c"]) > 140.0
    assert float(n1["emergency_thermal_headroom_c"]) < 0.0
    assert float(n1["emergency_thermal_headroom_mva"]) < 0.0
    assert float(n1["required_peak_shaving_mw"]) > 0.0
    assert float(n1["required_peak_shaving_mwh"]) > 0.0
    assert float(n1["max_single_event_shaving_mwh"]) > 0.0

    # Verify exactness of bisected headroom_mva:
    peak_mva = max(load_mw) / 0.95
    alpha_star = 1.0 + float(n1["emergency_thermal_headroom_mva"]) / peak_mva
    just_below = analyze_n_minus_1_contingency(
        {
            "transformers": transformers,
            "load_mw": [p * (alpha_star - 1e-4) for p in load_mw],
            "power_factor": 0.95,
            "ambient_temp_c": 28.0,
            "dt_hours": 1.0,
        }
    )
    just_above = analyze_n_minus_1_contingency(
        {
            "transformers": transformers,
            "load_mw": [p * (alpha_star + 1e-4) for p in load_mw],
            "power_factor": 0.95,
            "ambient_temp_c": 28.0,
            "dt_hours": 1.0,
        }
    )
    assert just_below["n_minus_1"]["compliant"] is True
    assert just_above["n_minus_1"]["compliant"] is False


def test_single_transformer_and_sharing_modes_contingency() -> None:
    """Verify single-transformer substation N-1 non-applicability and alternative sharing modes."""
    single = analyze_n_minus_1_contingency(
        {
            "transformers": [{"id": "SOLO", "rated_mva": 25.0, "impedance_pu": 0.10}],
            "load_mw": [12.0, 18.0, 22.0, 15.0],
            "reactive_mvar": [3.0, 5.0, 6.0, 4.0],
            "ambient_temp_c": 22.0,
        }
    )
    assert single["n_minus_0"]["compliant"] is True
    assert single["n_minus_1"]["applicable"] is False
    assert single["n_minus_1"]["compliant"] is False

    for mode in ("optimal_thermal", "optimal_loss"):
        out = analyze_n_minus_1_contingency(
            {
                "transformers": [
                    {"id": "T1", "rated_mva": 30.0, "impedance_pu": 0.08},
                    {"id": "T2", "rated_mva": 30.0, "impedance_pu": 0.12},
                ],
                "load_mw": [20.0, 28.0, 32.0, 24.0],
                "sharing_mode": mode,
            }
        )
        assert out["sharing_mode"] == mode
        assert out["n_minus_1"]["applicable"] is True


# ---------------------------------------------------------------------------
# 4. Exact O(T log T) Slope Trick vs Dense scipy.optimize.linprog (HiGHS)
# ---------------------------------------------------------------------------


def test_slope_trick_matches_highs_lp_across_90_randomized_trials() -> None:
    """Cross-check exact Slope Trick DP against independent HiGHS LP across 90 random trials (< 1e-9 EUR)."""
    rng = random.Random(29601)
    feasible_count = 0
    infeasible_count = 0
    negative_price_trials = 0
    tied_price_trials = 0
    pv_export_trials = 0

    for trial in range(90):
        n_steps = rng.randint(4, 60)
        dt_hours = rng.choice([0.25, 0.5, 1.0])

        # Mix positive, negative, and tied/degenerate tariff regimes
        regime = trial % 5
        if regime == 0:
            # Deeply negative & volatile prices (tests negative-price arbitrage & waste envelope)
            prices = [rng.uniform(-140.0, 260.0) for _ in range(n_steps)]
            negative_price_trials += 1
        elif regime == 1:
            # Tied / piecewise-constant prices (stress-tests KKT degeneracy reconstruction!)
            palette = [rng.uniform(-30.0, 120.0) for _ in range(3)]
            prices = [rng.choice(palette) for _ in range(n_steps)]
            tied_price_trials += 1
        elif regime == 2:
            # Standard diurnal arbitrage prices
            prices = [
                40.0
                + 70.0 * math.sin(2.0 * math.pi * t / max(4, n_steps))
                + rng.uniform(-15.0, 15.0)
                for t in range(n_steps)
            ]
        elif regime == 3:
            # Zero and negative-only prices
            prices = [rng.uniform(-80.0, 5.0) for _ in range(n_steps)]
            negative_price_trials += 1
        else:
            prices = [rng.uniform(0.0, 300.0) for _ in range(n_steps)]

        # Substation load (including bidirectional PV reverse export in some trials)
        if trial % 4 == 0:
            load_mw = [rng.uniform(-12.0, 18.0) for _ in range(n_steps)]
            pv_export_trials += 1
        else:
            load_mw = [rng.uniform(2.0, 22.0) for _ in range(n_steps)]

        cap_mwh = rng.uniform(4.0, 30.0) if trial != 69 else 0.0
        p_ch = rng.uniform(1.0, 10.0) if cap_mwh > 0.0 else 0.0
        p_dis = rng.uniform(1.0, 10.0) if cap_mwh > 0.0 else 0.0
        # Include lossless (eta=1.0) in 1/7 of trials
        if trial % 7 == 0:
            eta_c, eta_d = 1.0, 1.0
        else:
            eta_c = rng.uniform(0.78, 0.99)
            eta_d = rng.uniform(0.78, 0.99)

        soc_min = cap_mwh * rng.uniform(0.0, 0.25)
        soc_max = cap_mwh * rng.uniform(0.75, 1.0)
        if soc_max < soc_min:
            soc_max = soc_min
        soc_init = rng.uniform(soc_min, soc_max)

        term_mode = trial % 4
        if term_mode == 0:
            term_min, term_max = soc_min, soc_max
        elif term_mode == 1:
            term_min, term_max = soc_init, soc_max
        elif term_mode == 2:
            target = rng.uniform(soc_min, soc_max)
            term_min, term_max = target, target
        else:
            t_lo = rng.uniform(soc_min, soc_max)
            t_hi = rng.uniform(t_lo, soc_max)
            term_min, term_max = t_lo, t_hi

        c_deg_c = rng.choice([0.0, rng.uniform(0.5, 15.0)])
        c_deg_d = rng.choice([0.0, rng.uniform(0.5, 15.0)])

        # Choose binding ceilings on most trials, occasionally tight enough to trigger infeasibility
        peak_abs = max(abs(p) for p in load_mw)
        if trial % 13 == 12:
            ceil_mw = [
                max(0.5, peak_abs - rng.uniform(0.6, 1.2) * p_dis)
                for _ in range(n_steps)
            ]
        elif trial % 3 == 0:
            # Time-varying ceiling
            ceil_mw = [
                max(abs(p) - rng.uniform(0.0, 0.3 * min(p_ch, p_dis)), abs(p) * 0.88)
                for p in load_mw
            ]
        else:
            ceil_val = max(0.0, peak_abs - rng.uniform(0.0, 0.45 * p_dis))
            ceil_mw = [ceil_val] * n_steps

        net_max = ceil_mw
        net_min = [-c for c in ceil_mw]

        bess_dict: dict[str, Any] = {
            "energy_capacity_mwh": cap_mwh,
            "max_charge_mw": p_ch,
            "max_discharge_mw": p_dis,
            "charge_efficiency": eta_c,
            "discharge_efficiency": eta_d,
            "soc_min_mwh": soc_min,
            "soc_max_mwh": soc_max,
            "soc_init_mwh": soc_init,
            "soc_terminal_min_mwh": term_min,
            "soc_terminal_max_mwh": term_max,
            "charge_degradation_eur_per_mwh": c_deg_c,
            "discharge_degradation_eur_per_mwh": c_deg_d,
        }

        lp_ok, lp_obj = _solve_bess_dense_highs(
            load_mw=load_mw,
            prices=prices,
            net_min_mw=net_min,
            net_max_mw=net_max,
            dt_hours=dt_hours,
            bess=bess_dict,
        )
        st = solve_substation_bess_peak_shaving(
            {
                "load_mw": load_mw,
                "price_eur_per_mwh": prices,
                "bess": bess_dict,
                "substation_ceiling_mw": ceil_mw,
                "dt_hours": dt_hours,
            }
        )

        assert st["feasible"] == lp_ok, (
            f"Trial {trial}: feasibility mismatch (slope_trick={st['feasible']}, highs={lp_ok})"
        )
        if not lp_ok:
            infeasible_count += 1
            assert st["infeasibility_reason"] is not None
            continue

        feasible_count += 1
        st_obj = float(st["summary"]["bess_dispatch_only_cost_eur"])
        assert abs(st_obj - lp_obj) < 1e-9, (
            f"Trial {trial}: objective mismatch slope_trick={st_obj:.12f}, "
            f"highs={lp_obj:.12f}, diff={abs(st_obj - lp_obj):.3e}"
        )

        # Verify every primal constraint independently
        ts = st["timeseries"]
        ch: list[float] = ts["charge_mw"]
        dis: list[float] = ts["discharge_mw"]
        net: list[float] = ts["net_grid_mw"]
        soc: list[float] = ts["soc_mwh"]
        assert len(soc) == n_steps + 1
        assert soc[0] == pytest.approx(soc_init, abs=1e-10)
        assert term_min - 1e-9 <= soc[-1] <= term_max + 1e-9

        for t in range(n_steps):
            assert -1e-9 <= ch[t] <= p_ch + 1e-9
            assert -1e-9 <= dis[t] <= p_dis + 1e-9
            assert net_min[t] - 1e-9 <= net[t] <= net_max[t] + 1e-9
            assert abs(net[t] - (load_mw[t] + ch[t] - dis[t])) < 1e-9
            assert soc_min - 1e-9 <= soc[t + 1] <= soc_max + 1e-9
            expected_soc = soc[t] + dt_hours * (eta_c * ch[t] - dis[t] / eta_d)
            assert abs(soc[t + 1] - expected_soc) < 1e-9

    assert feasible_count >= 60
    assert infeasible_count >= 1
    assert negative_price_trials >= 20
    assert tied_price_trials >= 10
    assert pv_export_trials >= 15


def test_bess_infeasibility_modes_and_explicit_net_bounds() -> None:
    """Verify explicit infeasibility diagnostics and net_min_mw/net_max_mw interface."""
    base_bess = {
        "energy_capacity_mwh": 4.0,
        "max_power_mw": 2.0,
        "round_trip_efficiency": 0.90,
        "soc_min_fraction": 0.1,
        "soc_max_fraction": 0.9,
        "soc_init_fraction": 0.5,
    }
    # 1. Power-rating infeasibility (overload 5 MW > 2 MW inverter)
    res_p = solve_substation_bess_peak_shaving(
        {
            "load_mw": [10.0, 15.0, 10.0],
            "price_eur_per_mwh": 50.0,
            "bess": base_bess,
            "substation_ceiling_mw": 10.0,
        }
    )
    assert res_p["feasible"] is False
    assert "inverter" in str(res_p["infeasibility_reason"]).lower()

    # 2. Energy-capacity infeasibility (1.8 MW overload for 5 consecutive hours > 3.2 MWh usable)
    res_e = solve_substation_bess_peak_shaving(
        {
            "load_mw": [11.8] * 5,
            "price_eur_per_mwh": 50.0,
            "bess": base_bess,
            "substation_ceiling_mw": 10.0,
        }
    )
    assert res_e["feasible"] is False
    assert "energy" in str(res_e["infeasibility_reason"]).lower()

    # 3. Unreachable terminal SoC
    res_t = solve_substation_bess_peak_shaving(
        {
            "load_mw": [10.0],
            "price_eur_per_mwh": 50.0,
            "bess": {
                **base_bess,
                "soc_init_mwh": 0.4,
                "soc_terminal_min_mwh": 3.5,
                "soc_terminal_max_mwh": 3.6,
            },
            "net_min_mw": -100.0,
            "net_max_mw": 100.0,
        }
    )
    assert res_t["feasible"] is False
    assert "terminal" in str(res_t["infeasibility_reason"]).lower()

    # 4. Unconstrained arbitrage with cyclic_soc=True & include_timeseries=False
    res_arb = solve_substation_bess_peak_shaving(
        {
            "load_mw": [8.0, 8.0, 12.0, 12.0],
            "price_eur_per_mwh": [10.0, 10.0, 150.0, 150.0],
            "bess": {**base_bess, "cyclic_soc": True},
            "include_timeseries": False,
        }
    )
    assert res_arb["feasible"] is True
    assert "timeseries" not in res_arb
    assert float(res_arb["summary"]["net_arbitrage_savings_eur"]) > 0.0
    assert float(res_arb["summary"]["equivalent_full_cycles"]) > 0.0


# ---------------------------------------------------------------------------
# 5. Multi-Year Load Growth & Discounted NPV Upgrade Deferral Engine
# ---------------------------------------------------------------------------


def test_substation_npv_upgrade_deferral_end_to_end() -> None:
    """Verify end-to-end multi-year deferral, IEC post-BESS compliance, and exact NPV identities."""
    # Realistic 2x 25 MVA ONAF substation with growing evening EV/heat-pump peak
    load_mw = [
        14.0,
        13.0,
        12.5,
        12.0,
        12.5,
        14.0,
        17.0,
        21.0,
        24.0,
        25.0,
        25.5,
        26.0,
        26.5,
        27.0,
        28.0,
        30.0,
        33.0,
        35.0,
        34.0,
        30.0,
        26.0,
        22.0,
        19.0,
        16.0,
    ]
    prices = [
        35.0,
        30.0,
        25.0,
        20.0,
        22.0,
        32.0,
        55.0,
        75.0,
        85.0,
        70.0,
        60.0,
        55.0,
        50.0,
        55.0,
        65.0,
        95.0,
        140.0,
        180.0,
        165.0,
        120.0,
        85.0,
        65.0,
        50.0,
        40.0,
    ]
    payload: dict[str, Any] = {
        "transformers": [
            {
                "id": "T1",
                "rated_mva": 25.0,
                "impedance_pu": 0.10,
                "cooling_mode": "ONAF",
            },
            {
                "id": "T2",
                "rated_mva": 25.0,
                "impedance_pu": 0.11,
                "cooling_mode": "ONAF",
            },
        ],
        "load_mw": load_mw,
        "power_factor": 0.95,
        "ambient_temp_c": 26.0,
        "price_eur_per_mwh": prices,
        "dt_hours": 1.0,
        "bess": {
            "energy_capacity_mwh": 24.0,
            "max_power_mw": 8.0,
            "charge_efficiency": 0.94,
            "discharge_efficiency": 0.94,
            "soc_min_fraction": 0.1,
            "soc_max_fraction": 0.9,
            "soc_init_fraction": 0.5,
            "cyclic_soc": True,
            "degradation_cost_eur_per_mwh": 8.0,
            "annual_degradation_rate": 0.015,
        },
        "economics": {
            "load_growth_cagr": 0.04,
            "planning_horizon_years": 12,
            "discount_rate": 0.06,
            "upgrade_capex_eur": 4_500_000.0,
            "bess_capex_eur_per_mwh": 220_000.0,
            "bess_capex_eur_per_mw": 120_000.0,
            "bess_fixed_capex_eur": 150_000.0,
            "bess_opex_eur_per_mw_year": 8_000.0,
            "bess_opex_pct_capex": 0.005,
        },
        "include_timeseries": True,
    }
    res = analyze_substation_upgrade_deferral(payload)

    defer = res["deferral"]
    econ = res["npv_economics"]
    base = res["baseline"]
    wb = res["with_bess"]
    delta = res["delta"]

    assert defer["baseline_upgrade_year"] is not None
    assert defer["years_deferred"] >= 1
    assert delta["years_deferred"] == defer["years_deferred"]

    # Exact deferral formula check: CAPEX_upgrade * (1 - (1 + r)^(-years_deferred))
    expected_formula = 4_500_000.0 * (1.0 - (1.06 ** (-int(defer["years_deferred"]))))
    assert econ["formula_deferral_value_eur"] == pytest.approx(
        expected_formula, abs=1e-9
    )

    expected_pv_def = expected_formula * (
        1.06 ** (-int(defer["baseline_upgrade_year"]))
    )
    assert econ["pv_upgrade_deferral_eur"] == pytest.approx(expected_pv_def, abs=1e-9)

    # Exact NPV accounting identity
    expected_npv = (
        float(econ["pv_upgrade_deferral_eur"])
        + float(econ["pv_arbitrage_savings_eur"])
        + float(econ["pv_lol_extension_eur"])
        - float(econ["bess_capex_eur"])
        - float(econ["pv_bess_opex_eur"])
    )
    assert econ["net_npv_eur"] == pytest.approx(expected_npv, abs=1e-9)

    # Strict baseline-delta equivalence
    assert delta["net_discounted_savings_npv_eur"] == pytest.approx(
        float(base["total_discounted_cost_eur"])
        - float(wb["total_discounted_cost_eur"]),
        abs=1e-9,
    )
    assert delta["net_discounted_savings_npv_eur"] == pytest.approx(
        expected_npv, abs=1e-9
    )

    # Every BESS-compliant year MUST satisfy actual IEC 60076-7 N-1 hot-spot <= 140 C
    for row in res["yearly_projection"]:
        if row["bess_compliant"]:
            assert row["with_bess_compliance_peak_hot_spot_c"] is not None
            assert float(row["with_bess_compliance_peak_hot_spot_c"]) <= 140.0 + 1e-9

    assert "year_0_bess_timeseries" in res
    assert len(res["year_0_bess_timeseries"]["soc_mwh"]) == len(load_mw) + 1


def test_deferral_edge_cases_immediate_overload_zero_growth_and_beyond_horizon() -> (
    None
):
    """Verify year-0 immediate overload, zero growth, never-breaching, and single-unit N-0 modes."""
    # 1. Immediate year-0 overload -> pv_upgrade_deferral == formula_deferral_value exactly
    res_y0 = analyze_substation_upgrade_deferral(
        {
            "transformers": [
                {
                    "id": "A",
                    "rated_mva": 20.0,
                    "impedance_pu": 0.10,
                    "cooling_mode": "ONAF",
                },
                {
                    "id": "B",
                    "rated_mva": 20.0,
                    "impedance_pu": 0.10,
                    "cooling_mode": "ONAF",
                },
            ],
            "load_mw": [12.0, 12.0, 15.0, 29.0, 30.0, 28.0, 14.0, 12.0],
            "power_factor": 0.95,
            "ambient_temp_c": 30.0,
            "price_eur_per_mwh": [20.0, 20.0, 40.0, 150.0, 180.0, 140.0, 40.0, 20.0],
            "bess": {
                "energy_capacity_mwh": 30.0,
                "max_power_mw": 10.0,
                "charge_efficiency": 0.95,
                "discharge_efficiency": 0.95,
            },
            "economics": {
                "load_growth_cagr": 0.05,
                "planning_horizon_years": 6,
                "discount_rate": 0.07,
                "upgrade_capex_eur": 3_000_000.0,
            },
            "bess_unity_pf": False,
        }
    )
    assert res_y0["deferral"]["baseline_upgrade_year"] == 0
    assert res_y0["deferral"]["years_deferred"] >= 1
    assert res_y0["npv_economics"]["pv_upgrade_deferral_eur"] == pytest.approx(
        res_y0["npv_economics"]["formula_deferral_value_eur"], abs=1e-9
    )

    # 2. Lightly loaded with cagr=0 -> no upgrade needed within horizon, years_deferred == 0
    res_no_up = analyze_substation_upgrade_deferral(
        {
            "transformers": [
                {
                    "id": "S1",
                    "rated_mva": 50.0,
                    "impedance_pu": 0.10,
                    "cooling_mode": "OFAF",
                },
            ],
            "load_mw": [10.0, 12.0, 14.0, 11.0],
            "price_eur_per_mwh": [30.0, 40.0, 80.0, 35.0],
            "bess": {"energy_capacity_mwh": 4.0, "max_power_mw": 2.0},
            "economics": {
                "load_growth_cagr": 0.0,
                "planning_horizon_years": 5,
                "discount_rate": 0.0,
                "upgrade_capex_eur": 2_000_000.0,
            },
            "compliance_mode": "n_minus_0",
        }
    )
    assert res_no_up["deferral"]["baseline_upgrade_year"] is None
    assert res_no_up["deferral"]["years_deferred"] == 0
    assert res_no_up["npv_economics"]["pv_upgrade_deferral_eur"] == 0.0

    # 3. Deferred completely beyond planning horizon
    res_beyond = analyze_substation_upgrade_deferral(
        {
            "transformers": [
                {
                    "id": "A",
                    "rated_mva": 20.0,
                    "impedance_pu": 0.10,
                    "cooling_mode": "ONAF",
                },
                {
                    "id": "B",
                    "rated_mva": 20.0,
                    "impedance_pu": 0.10,
                    "cooling_mode": "ONAF",
                },
            ],
            "load_mw": [10.0, 10.0, 10.0, 29.0, 29.0, 10.0],
            "power_factor": 0.95,
            "ambient_temp_c": 30.0,
            "price_eur_per_mwh": [20.0, 20.0, 20.0, 120.0, 120.0, 20.0],
            "bess": {"energy_capacity_mwh": 50.0, "max_power_mw": 15.0},
            "economics": {
                "load_growth_cagr": 0.02,
                "planning_horizon_years": 4,
                "bess_lifetime_years": 10,
                "discount_rate": 0.06,
                "upgrade_capex_eur": 2_500_000.0,
            },
        }
    )
    assert res_beyond["deferral"]["baseline_upgrade_year"] == 0
    assert res_beyond["deferral"]["bess_upgrade_year"] is None
    assert res_beyond["deferral"]["deferred_beyond_horizon"] is True
    assert res_beyond["deferral"]["years_deferred"] == 4


# ---------------------------------------------------------------------------
# 6. 8,760h and 35,040-Step (15-min MTU) Zero-Drift Stress Runs
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("n_steps", "dt_hours"),
    [
        (8760, 1.0),
        (35040, 0.25),
    ],
)
def test_annual_8760_and_35040_mtu_zero_drift_stress(
    n_steps: int,
    dt_hours: float,
) -> None:
    """Stress-test IEC thermal ODE and Slope Trick BESS on 8,760h and 35,040-step 15-min profiles."""
    steps_per_day = int(round(24.0 / dt_hours))
    load_factors: list[float] = []
    ambient: list[float] = []
    load_mw: list[float] = []
    prices: list[float] = []

    for idx in range(n_steps):
        hour_of_day = (idx % steps_per_day) * dt_hours
        day_of_year = idx // steps_per_day
        seasonal = 0.15 * math.cos(2.0 * math.pi * (day_of_year - 190.0) / 365.0)
        diurnal = 0.55 + 0.45 * math.sin(math.pi * (hour_of_day - 6.0) / 12.0)
        k_val = max(0.25, diurnal + seasonal)
        load_factors.append(k_val)
        ambient.append(
            16.0 + 10.0 * math.cos(2.0 * math.pi * (day_of_year - 200.0) / 365.0)
        )
        load_mw.append(25.0 * k_val)
        # Include negative afternoon solar prices on summer days
        p_val = 55.0 + 65.0 * math.sin(math.pi * (hour_of_day - 12.0) / 12.0)
        if 140 <= day_of_year <= 220 and 11.0 <= hour_of_day <= 14.0:
            p_val -= 90.0
        prices.append(p_val)

    # 1. Full-year IEC 60076-7 thermal simulation
    th = simulate_iec_60076_7_thermal(
        {
            "load_factor": load_factors,
            "ambient_temp_c": ambient,
            "dt_hours": dt_hours,
            "cooling_mode": "ONAF",
            "include_timeseries": False,
        }
    )
    assert th["steps"] == n_steps
    assert th["total_hours"] == pytest.approx(8760.0, abs=1e-9)
    assert math.isfinite(float(th["summary"]["loss_of_life_hours"]))
    assert float(th["summary"]["loss_of_life_hours"]) > 0.0
    assert math.isfinite(float(th["summary"]["peak_hot_spot_c"]))

    # 2. Full-year BESS Slope Trick peak-shaving & arbitrage (zero drift check)
    # Peak summer load is 28.75 MW; ceiling 26.2 MW binds daily in summer (~10 MWh/day < 15 MWh usable)
    ceiling_mw = 26.2
    bess_cfg = {
        "energy_capacity_mwh": 20.0,
        "max_power_mw": 6.0,
        "charge_efficiency": 0.94,
        "discharge_efficiency": 0.94,
        "soc_min_mwh": 2.0,
        "soc_max_mwh": 18.0,
        "soc_init_mwh": 10.0,
        "cyclic_soc": True,
        "degradation_cost_eur_per_mwh": 5.0,
    }
    res = solve_substation_bess_peak_shaving(
        {
            "load_mw": load_mw,
            "price_eur_per_mwh": prices,
            "bess": bess_cfg,
            "substation_ceiling_mw": ceiling_mw,
            "dt_hours": dt_hours,
            "include_timeseries": True,
        }
    )
    assert res["feasible"] is True
    assert res["steps"] == n_steps
    ts = res["timeseries"]
    soc: list[float] = ts["soc_mwh"]
    ch: list[float] = ts["charge_mw"]
    dis: list[float] = ts["discharge_mw"]
    net: list[float] = ts["net_grid_mw"]

    assert len(soc) == n_steps + 1
    assert soc[0] == pytest.approx(10.0, abs=1e-10)
    assert soc[-1] >= 10.0 - 1e-9
    assert max(abs(x) for x in net) <= ceiling_mw + 1e-9

    # Zero-drift cumulative SoC balance across all 8,760 / 35,040 steps!
    total_net_stored = math.fsum(
        dt_hours * (0.94 * c - d / 0.94) for c, d in zip(ch, dis, strict=True)
    )
    assert abs((soc[-1] - soc[0]) - total_net_stored) < 1e-8
    assert min(soc) >= 2.0 - 1e-9
    assert max(soc) <= 18.0 + 1e-9
    assert math.isfinite(float(res["summary"]["total_cost_eur"]))


# ---------------------------------------------------------------------------
# 7. >= 200 Randomized Fuzz Trials & Caller Immutability
# ---------------------------------------------------------------------------


def test_220_randomized_fuzz_trials_invariants() -> None:
    """Run 220 randomized property-based fuzz trials verifying physical & economic invariants."""
    rng = random.Random(29699)
    modes: tuple[CoolingMode, ...] = ("ONAN", "ONAF", "OFAF", "ODAF")
    ins_types: tuple[InsulationType, ...] = (
        "thermally_upgraded",
        "non_thermally_upgraded",
    )

    for trial in range(220):
        n_tx = rng.randint(1, 4)
        n_steps = rng.randint(4, 24)
        dt_hours = rng.choice([0.25, 0.5, 1.0])
        tx_list: list[dict[str, Any]] = []
        for i in range(n_tx):
            tx_list.append(
                {
                    "id": f"TX-{trial}-{i}",
                    "rated_mva": rng.uniform(10.0, 50.0),
                    "impedance_pu": rng.uniform(0.06, 0.16),
                    "cooling_mode": rng.choice(modes),
                    "insulation_type": rng.choice(ins_types),
                }
            )
        total_mva = math.fsum(float(t["rated_mva"]) for t in tx_list)
        load_mw = [
            rng.uniform(0.1 * total_mva, 0.85 * total_mva) for _ in range(n_steps)
        ]
        amb = [rng.uniform(-10.0, 40.0) for _ in range(n_steps)]
        prices = [rng.uniform(-50.0, 200.0) for _ in range(n_steps)]

        # 1. Load sharing invariants
        ls = compute_parallel_load_sharing(
            {
                "transformers": tx_list,
                "substation_load_mva": [abs(p) / 0.95 for p in load_mw],
                "dt_hours": dt_hours,
                "include_timeseries": False,
            }
        )
        imp_units = ls["impedance_sharing"]["units"]
        assert math.fsum(
            float(u["load_share_fraction"]) for u in imp_units
        ) == pytest.approx(1.0, abs=1e-11)
        assert float(ls["impedance_sharing"]["effective_firm_mva"]) <= total_mva + 1e-9
        assert float(ls["optimal_loss_reconfiguration"]["total_losses_mwh"]) <= (
            float(ls["impedance_sharing"]["total_losses_mwh"]) + 1e-9
        )

        # 2. Thermal simulation invariants
        th = simulate_iec_60076_7_thermal(
            {
                "load_factor": [p / total_mva for p in load_mw],
                "ambient_temp_c": amb,
                "dt_hours": dt_hours,
                "cooling_mode": tx_list[0]["cooling_mode"],
                "insulation_type": tx_list[0]["insulation_type"],
                "include_timeseries": False,
            }
        )
        assert float(th["summary"]["loss_of_life_hours"]) >= 0.0
        assert (
            float(th["summary"]["peak_hot_spot_c"])
            >= float(th["summary"]["peak_hot_spot_step_end_c"]) - 1e-12
        )

        # 3. Full deferral engine invariants on every 5th trial (44 full multi-year runs)
        if trial % 5 == 0:
            comp_mode = "n_minus_1" if n_tx >= 2 else "n_minus_0"
            def_res = analyze_substation_upgrade_deferral(
                {
                    "transformers": tx_list,
                    "load_mw": load_mw,
                    "ambient_temp_c": amb,
                    "price_eur_per_mwh": prices,
                    "dt_hours": dt_hours,
                    "compliance_mode": comp_mode,
                    "bess": {
                        "energy_capacity_mwh": rng.uniform(5.0, 25.0),
                        "max_power_mw": rng.uniform(2.0, 10.0),
                        "charge_efficiency": rng.uniform(0.85, 0.99),
                        "discharge_efficiency": rng.uniform(0.85, 0.99),
                    },
                    "economics": {
                        "load_growth_cagr": rng.uniform(0.0, 0.08),
                        "planning_horizon_years": rng.randint(3, 8),
                        "discount_rate": rng.uniform(0.0, 0.12),
                        "upgrade_capex_eur": rng.uniform(500_000.0, 5_000_000.0),
                    },
                }
            )
            e_blk = def_res["npv_economics"]
            assert math.isfinite(float(e_blk["net_npv_eur"]))
            assert def_res["delta"]["net_discounted_savings_npv_eur"] == pytest.approx(
                float(e_blk["net_npv_eur"]), abs=1e-7
            )
            assert int(def_res["deferral"]["years_deferred"]) >= 0
            assert float(def_res["with_bess"]["year_0_peak_mw"]) <= (
                float(def_res["with_bess"]["year_0_peak_mva"]) + 1e-9
            )


def test_caller_immutability_across_all_public_functions() -> None:
    """Ensure zero mutation of caller payloads and nested dicts/lists."""
    th_payload: dict[str, Any] = {
        "load_factor": [0.6, 1.1, 0.9],
        "ambient_temp_c": [20.0, 25.0, 22.0],
        "cooling_mode": "ONAF",
    }
    th_snap = copy.deepcopy(th_payload)
    simulate_iec_60076_7_thermal(th_payload)
    assert th_payload == th_snap

    tx_list = [
        {"id": "T1", "rated_mva": 25.0, "impedance_pu": 0.10, "cooling_mode": "ONAF"},
        {"id": "T2", "rated_mva": 25.0, "impedance_pu": 0.12, "cooling_mode": "ONAN"},
    ]
    ls_payload: dict[str, Any] = {
        "transformers": tx_list,
        "substation_load_mva": [20.0, 30.0, 25.0],
    }
    ls_snap = copy.deepcopy(ls_payload)
    compute_parallel_load_sharing(ls_payload)
    assert ls_payload == ls_snap

    c_payload: dict[str, Any] = {
        "transformers": tx_list,
        "load_mw": [18.0, 26.0, 22.0],
        "ambient_temp_c": [20.0, 24.0, 21.0],
    }
    c_snap = copy.deepcopy(c_payload)
    analyze_n_minus_1_contingency(c_payload)
    assert c_payload == c_snap

    bess_payload: dict[str, Any] = {
        "load_mw": [10.0, 14.0, 18.0, 12.0],
        "price_eur_per_mwh": [30.0, 50.0, 120.0, 40.0],
        "bess": {"energy_capacity_mwh": 10.0, "max_power_mw": 4.0},
        "substation_ceiling_mw": 15.0,
    }
    bess_snap = copy.deepcopy(bess_payload)
    solve_substation_bess_peak_shaving(bess_payload)
    assert bess_payload == bess_snap

    full_payload: dict[str, Any] = {
        "transformers": tx_list,
        "load_mw": [15.0, 22.0, 27.0, 18.0],
        "ambient_temp_c": [22.0, 26.0, 28.0, 24.0],
        "price_eur_per_mwh": [30.0, 60.0, 140.0, 45.0],
        "bess": {"energy_capacity_mwh": 12.0, "max_power_mw": 5.0},
        "economics": {
            "load_growth_cagr": 0.04,
            "planning_horizon_years": 5,
            "discount_rate": 0.06,
            "upgrade_capex_eur": 2_000_000.0,
        },
    }
    full_snap = copy.deepcopy(full_payload)
    analyze_substation_upgrade_deferral(full_payload)
    assert full_payload == full_snap


# ---------------------------------------------------------------------------
# 8. Exhaustive NaN / +/-Inf / bool / Range / Schema Validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_num", [math.nan, math.inf, -math.inf, True, False, "10.0", None]
)
def test_validation_rejects_nan_inf_bool_and_non_numeric(bad_num: Any) -> None:
    """Reject NaN, +/-Inf, bool, str, and None on numeric inputs everywhere."""
    with pytest.raises(ValueError):
        compute_iec_aging_rate(bad_num)

    with pytest.raises(ValueError):
        simulate_iec_60076_7_thermal({"load_factor": [bad_num]})

    with pytest.raises(ValueError):
        simulate_iec_60076_7_thermal({"load_factor": [1.0], "dt_hours": bad_num})

    with pytest.raises(ValueError):
        simulate_iec_60076_7_thermal({"load_factor": [1.0], "ambient_temp_c": bad_num})


def test_validation_exhaustive_domain_errors() -> None:
    """Exercise all domain validation error paths across every public entry point."""
    # Non-mapping payload
    with pytest.raises(ValueError, match="mapping"):
        simulate_iec_60076_7_thermal(["not", "a", "dict"])  # type: ignore[arg-type]

    # Missing load input / empty sequence / mismatched lengths / negative load factor
    with pytest.raises(ValueError, match="load_factor"):
        simulate_iec_60076_7_thermal({})
    with pytest.raises(ValueError, match="empty"):
        simulate_iec_60076_7_thermal({"load_factor": []})
    with pytest.raises(ValueError, match="non-empty sequence"):
        simulate_iec_60076_7_thermal({"load_factor": "123"})
    with pytest.raises(ValueError, match="length"):
        simulate_iec_60076_7_thermal(
            {"load_factor": [0.5, 0.8], "ambient_temp_c": [20.0]}
        )
    with pytest.raises(ValueError):
        simulate_iec_60076_7_thermal({"load_factor": [-0.1]})
    with pytest.raises(ValueError):
        simulate_iec_60076_7_thermal({"load_factor": [1.0], "ambient_temp_c": -120.0})
    with pytest.raises(ValueError):
        simulate_iec_60076_7_thermal({"load_factor": [1.0], "cooling_mode": "WATER"})
    with pytest.raises(ValueError):
        simulate_iec_60076_7_thermal({"load_factor": [1.0], "cooling_mode": 123})
    with pytest.raises(ValueError):
        simulate_iec_60076_7_thermal(
            {"load_factor": [1.0], "insulation_type": "unknown"}
        )
    with pytest.raises(ValueError):
        simulate_iec_60076_7_thermal(
            {"load_factor": [1.0], "include_timeseries": "yes"}
        )

    # Thermal limit overrides validation
    with pytest.raises(ValueError, match="Unknown thermal limit"):
        simulate_iec_60076_7_thermal(
            {"load_factor": [1.0], "thermal_limits": {"bad_key": 100.0}}
        )
    with pytest.raises(ValueError, match="normal_cyclic_hot_spot_c"):
        simulate_iec_60076_7_thermal(
            {
                "load_factor": [1.0],
                "thermal_limits": {
                    "normal_cyclic_hot_spot_c": 150.0,
                    "long_term_emergency_hot_spot_c": 140.0,
                },
            }
        )
    with pytest.raises(ValueError, match="long_term_emergency_hot_spot_c"):
        simulate_iec_60076_7_thermal(
            {
                "load_factor": [1.0],
                "thermal_limits": {
                    "long_term_emergency_hot_spot_c": 170.0,
                    "short_term_emergency_hot_spot_c": 160.0,
                },
            }
        )

    # Transformer list validation
    with pytest.raises(ValueError):
        compute_parallel_load_sharing(
            {"transformers": [], "substation_load_mva": [10.0]}
        )
    with pytest.raises(ValueError):
        compute_parallel_load_sharing(
            {"transformers": "bad", "substation_load_mva": [10.0]}
        )
    with pytest.raises(ValueError, match="Duplicate"):
        compute_parallel_load_sharing(
            {
                "transformers": [
                    {"id": "T1", "rated_mva": 20.0},
                    {"id": "T1", "rated_mva": 20.0},
                ],
                "substation_load_mva": [10.0],
            }
        )
    with pytest.raises(ValueError, match="non-empty string"):
        compute_parallel_load_sharing(
            {
                "transformers": [{"id": "   ", "rated_mva": 20.0}],
                "substation_load_mva": [10.0],
            }
        )
    with pytest.raises(ValueError):
        compute_parallel_load_sharing(
            {
                "transformers": [{"id": "T1", "rated_mva": 0.0, "impedance_pu": 0.1}],
                "substation_load_mva": [10.0],
            }
        )
    with pytest.raises(ValueError):
        compute_parallel_load_sharing(
            {
                "transformers": [{"id": "T1", "rated_mva": 20.0, "impedance_pu": 0.0}],
                "substation_load_mva": [10.0],
            }
        )

    # Contingency validation
    with pytest.raises(ValueError, match="sharing_mode"):
        analyze_n_minus_1_contingency(
            {
                "transformers": [{"id": "T1", "rated_mva": 20.0}],
                "load_mw": [10.0],
                "sharing_mode": "invalid",
            }
        )

    # BESS validation
    with pytest.raises(ValueError):
        solve_substation_bess_peak_shaving(
            {
                "load_mw": [10.0],
                "bess": {
                    "energy_capacity_mwh": 10.0,
                    "max_power_mw": 4.0,
                    "soc_min_fraction": 0.8,
                    "soc_max_fraction": 0.2,
                },
            }
        )
    with pytest.raises(ValueError):
        solve_substation_bess_peak_shaving(
            {
                "load_mw": [10.0],
                "bess": {
                    "energy_capacity_mwh": 10.0,
                    "max_power_mw": 4.0,
                    "charge_efficiency": 1.5,
                },
            }
        )
    with pytest.raises(ValueError, match="net_min_mw"):
        solve_substation_bess_peak_shaving(
            {
                "load_mw": [10.0],
                "bess": {"energy_capacity_mwh": 10.0, "max_power_mw": 4.0},
                "net_min_mw": 20.0,
                "net_max_mw": 10.0,
            }
        )

    # Deferral engine validation (int bool check, n_minus_1 with 1 unit, invalid modes)
    base_def: dict[str, Any] = {
        "transformers": [{"id": "T1", "rated_mva": 20.0}],
        "load_mw": [10.0, 12.0],
        "bess": {"energy_capacity_mwh": 5.0, "max_power_mw": 2.0},
        "economics": {
            "planning_horizon_years": 5,
            "upgrade_capex_eur": 1_000_000.0,
        },
    }
    with pytest.raises(ValueError, match="at least 2 transformers"):
        analyze_substation_upgrade_deferral(
            {**base_def, "compliance_mode": "n_minus_1"}
        )
    with pytest.raises(ValueError, match="compliance_mode"):
        analyze_substation_upgrade_deferral(
            {**base_def, "compliance_mode": "n_minus_2"}
        )
    with pytest.raises(ValueError, match="sharing_mode"):
        analyze_substation_upgrade_deferral({**base_def, "sharing_mode": "wrong"})
    with pytest.raises(ValueError, match="integer"):
        analyze_substation_upgrade_deferral(
            {
                **base_def,
                "economics": {
                    "planning_horizon_years": True,
                    "upgrade_capex_eur": 1_000_000.0,
                },
            }
        )
    with pytest.raises(ValueError):
        analyze_substation_upgrade_deferral(
            {
                **base_def,
                "economics": {
                    "planning_horizon_years": 0,
                    "upgrade_capex_eur": 1_000_000.0,
                },
            }
        )
    with pytest.raises(ValueError):
        analyze_substation_upgrade_deferral(
            {
                **base_def,
                "economics": {
                    "planning_horizon_years": 150,
                    "upgrade_capex_eur": 1_000_000.0,
                },
            }
        )


# ---------------------------------------------------------------------------
# 9. Round 16 Regression Tests (All 6 Hardening Defects)
# ---------------------------------------------------------------------------


def test_retired_bess_does_not_defer_upgrades_or_accrue_value_past_lifetime() -> None:
    """Defect 1: Retired BESS (year >= bess_lifetime_years) never defers upgrades for free."""
    res = analyze_substation_upgrade_deferral(
        {
            "transformers": [
                {
                    "id": "A",
                    "rated_mva": 20.0,
                    "impedance_pu": 0.10,
                    "cooling_mode": "ONAF",
                },
                {
                    "id": "B",
                    "rated_mva": 20.0,
                    "impedance_pu": 0.10,
                    "cooling_mode": "ONAF",
                },
            ],
            "load_mw": [10.0, 10.0, 10.0, 29.0, 29.0, 10.0],
            "power_factor": 0.95,
            "ambient_temp_c": 30.0,
            "price_eur_per_mwh": [20.0, 20.0, 20.0, 120.0, 120.0, 20.0],
            "bess": {"energy_capacity_mwh": 80.0, "max_power_mw": 20.0},
            "economics": {
                "load_growth_cagr": 0.02,
                "planning_horizon_years": 15,
                "bess_lifetime_years": 3,
                "discount_rate": 0.06,
                "upgrade_capex_eur": 2_500_000.0,
            },
        }
    )
    assert res["deferral"]["baseline_upgrade_year"] == 0
    assert res["deferral"]["bess_upgrade_year"] == 3
    assert res["deferral"]["years_deferred"] == 3
    assert res["deferral"]["deferred_beyond_horizon"] is False

    for row in res["yearly_projection"]:
        if int(row["year"]) >= 3:
            assert row["bess_compliant"] == row["baseline_compliant"]
            assert row["peak_load_mva_with_bess"] == pytest.approx(
                float(row["peak_load_mva_baseline"]), abs=1e-12
            )
            assert float(row["annualized_arbitrage_savings_eur"]) == 0.0
            assert float(row["annualized_lol_extension_value_eur"]) == 0.0


def test_lol_extension_excludes_post_upgrade_years_and_clamps_cumulative_life() -> None:
    """Defect 2: LoL accrues only while both scenarios are pre-upgrade and never exceeds unit cost."""
    tx_cost = 2_000_000.0

    # (a) Baseline already fails at year 0 -> baseline is upgraded at t=0, so zero LoL credit
    res_post_base = analyze_substation_upgrade_deferral(
        {
            "transformers": [
                {
                    "id": "A",
                    "rated_mva": 20.0,
                    "impedance_pu": 0.10,
                    "cooling_mode": "ONAF",
                    "insulation_type": "non_thermally_upgraded",
                },
                {
                    "id": "B",
                    "rated_mva": 20.0,
                    "impedance_pu": 0.10,
                    "cooling_mode": "ONAF",
                    "insulation_type": "non_thermally_upgraded",
                },
            ],
            "load_mw": [12.0, 12.0, 12.0, 31.0, 31.0, 12.0],
            "power_factor": 0.95,
            "ambient_temp_c": 30.0,
            "price_eur_per_mwh": [20.0, 20.0, 20.0, 120.0, 120.0, 20.0],
            "bess": {"energy_capacity_mwh": 40.0, "max_power_mw": 15.0},
            "economics": {
                "load_growth_cagr": 0.05,
                "planning_horizon_years": 10,
                "discount_rate": 0.06,
                "upgrade_capex_eur": tx_cost,
                "transformer_replacement_cost_eur": tx_cost,
            },
        }
    )
    assert res_post_base["deferral"]["baseline_upgrade_year"] == 0
    assert res_post_base["deferral"]["years_deferred"] >= 1
    assert float(res_post_base["npv_economics"]["pv_lol_extension_eur"]) == 0.0

    # (b) Both scenarios remain pre-upgrade for 10 years, but small insulation_life_hours makes
    # uncapped cumulative baseline life fraction >> 1.0; clamped avoided LoL MUST stay <= tx_cost.
    res_clamped = analyze_substation_upgrade_deferral(
        {
            "transformers": [
                {
                    "id": "T1",
                    "rated_mva": 20.0,
                    "impedance_pu": 0.10,
                    "cooling_mode": "ONAF",
                    "insulation_type": "non_thermally_upgraded",
                    "insulation_life_hours": 20_000.0,
                },
            ],
            "load_mw": [8.0, 8.0, 20.5, 20.5, 8.0, 8.0],
            "power_factor": 0.95,
            "ambient_temp_c": 25.0,
            "price_eur_per_mwh": [20.0, 20.0, 200.0, 200.0, 20.0, 20.0],
            "compliance_mode": "n_minus_0",
            "bess": {"energy_capacity_mwh": 25.0, "max_power_mw": 10.0},
            "economics": {
                "load_growth_cagr": 0.0,
                "planning_horizon_years": 10,
                "discount_rate": 0.0,
                "upgrade_capex_eur": tx_cost,
                "transformer_replacement_cost_eur": tx_cost,
            },
        }
    )
    assert res_clamped["deferral"]["baseline_upgrade_year"] is None
    assert res_clamped["deferral"]["bess_upgrade_year"] is None
    pv_lol = float(res_clamped["npv_economics"]["pv_lol_extension_eur"])
    assert 0.0 < pv_lol <= tx_cost + 1e-6


def test_bess_dispatch_spiky_load_zero_load_ceiling_and_peak_mw_le_mva() -> None:
    """Defect 3: Bracket-and-bisect avoids false upgrade, zero-load rating > 0, peak_mw <= peak_mva."""
    # (a) Spiky compliant load + volatile prices + large BESS must NOT trigger false year-0 upgrade
    res_spiky = analyze_substation_upgrade_deferral(
        {
            "transformers": [
                {
                    "id": "T1",
                    "rated_mva": 20.0,
                    "impedance_pu": 0.10,
                    "cooling_mode": "ONAF",
                },
            ],
            "load_mw": [0.5] * 23 + [15.0],
            "power_factor": 0.95,
            "ambient_temp_c": 25.0,
            "price_eur_per_mwh": [10.0, 200.0] * 12,
            "compliance_mode": "n_minus_0",
            "bess": {"energy_capacity_mwh": 200.0, "max_power_mw": 40.0},
            "economics": {
                "load_growth_cagr": 0.0,
                "planning_horizon_years": 4,
                "discount_rate": 0.05,
                "upgrade_capex_eur": 2_000_000.0,
            },
        }
    )
    assert res_spiky["deferral"]["baseline_upgrade_year"] is None
    assert res_spiky["deferral"]["bess_upgrade_year"] is None
    assert (
        float(res_spiky["yearly_projection"][0]["with_bess_compliance_peak_hot_spot_c"])
        <= 120.0 + 1e-9
    )
    assert (
        float(res_spiky["yearly_projection"][0]["annualized_arbitrage_savings_eur"])
        > 0.0
    )

    # (b) Zero load must bisect true continuous thermal MVA rating (NOT 0.0 MVA)
    cont_zero_n0 = analyze_n_minus_1_contingency(
        {
            "transformers": [
                {
                    "id": "T1",
                    "rated_mva": 25.0,
                    "impedance_pu": 0.10,
                    "cooling_mode": "ONAF",
                }
            ],
            "load_mw": [0.0, 0.0, 0.0, 0.0],
            "ambient_temp_c": 25.0,
        }
    )
    assert float(cont_zero_n0["n_minus_0"]["compliant_mva_ceiling"]) > 20.0

    res_zero_arb = analyze_substation_upgrade_deferral(
        {
            "transformers": [
                {
                    "id": "T1",
                    "rated_mva": 25.0,
                    "impedance_pu": 0.10,
                    "cooling_mode": "ONAF",
                }
            ],
            "load_mw": [0.0, 0.0, 0.0, 0.0],
            "power_factor": 1.0,
            "ambient_temp_c": 25.0,
            "price_eur_per_mwh": [10.0, 150.0, 10.0, 150.0],
            "compliance_mode": "n_minus_0",
            "bess": {"energy_capacity_mwh": 20.0, "max_power_mw": 10.0},
            "economics": {
                "load_growth_cagr": 0.0,
                "planning_horizon_years": 3,
                "discount_rate": 0.05,
                "upgrade_capex_eur": 1_000_000.0,
            },
        }
    )
    assert res_zero_arb["deferral"]["bess_upgrade_year"] is None
    assert float(res_zero_arb["npv_economics"]["pv_arbitrage_savings_eur"]) > 0.0

    # (c) Unshavable year-0 overload: year_0_peak_mw and year_0_peak_mva come from same dispatch
    for include_ts in (False, True):
        res_unshavable = analyze_substation_upgrade_deferral(
            {
                "transformers": [
                    {
                        "id": "T1",
                        "rated_mva": 10.0,
                        "impedance_pu": 0.10,
                        "cooling_mode": "ONAN",
                    }
                ],
                "load_mw": [25.0, 25.0, 25.0, 25.0],
                "power_factor": 0.95,
                "ambient_temp_c": 35.0,
                "price_eur_per_mwh": [10.0, 200.0, 10.0, 200.0],
                "compliance_mode": "n_minus_0",
                "bess": {"energy_capacity_mwh": 20.0, "max_power_mw": 10.0},
                "economics": {
                    "load_growth_cagr": 0.0,
                    "planning_horizon_years": 3,
                    "discount_rate": 0.05,
                    "upgrade_capex_eur": 1_000_000.0,
                },
                "include_timeseries": include_ts,
            }
        )
        assert res_unshavable["deferral"]["bess_upgrade_year"] == 0
        assert res_unshavable["yearly_projection"][0]["bess_compliant"] is False
        assert float(res_unshavable["with_bess"]["year_0_peak_mw"]) <= (
            float(res_unshavable["with_bess"]["year_0_peak_mva"]) + 1e-12
        )


def test_n_minus_1_always_ranks_non_compliant_outage_as_worst() -> None:
    """Defect 4: Non-compliant outage always outranks a compliant outage with higher hot-spot."""
    res = analyze_n_minus_1_contingency(
        {
            "transformers": [
                {
                    "id": "T_HOT_OK",
                    "rated_mva": 40.0,
                    "impedance_pu": 0.10,
                    "cooling_mode": "ODAF",
                    "delta_theta_or_k": 40.0,
                    "delta_theta_hr_k": 155.0,
                },
                {
                    "id": "T_K_BREACH",
                    "rated_mva": 15.0,
                    "impedance_pu": 0.10,
                    "cooling_mode": "ONAF",
                    "delta_theta_or_k": 25.0,
                    "delta_theta_hr_k": 15.0,
                },
            ],
            "load_mw": [28.0, 28.0, 28.0, 28.0],
            "power_factor": 1.0,
            "ambient_temp_c": 20.0,
        }
    )
    by_id = {c["outaged_transformer_id"]: c for c in res["n_minus_1"]["contingencies"]}
    assert by_id["T_K_BREACH"]["compliant"] is True
    assert by_id["T_HOT_OK"]["compliant"] is False
    assert float(by_id["T_K_BREACH"]["peak_hot_spot_c"]) > float(
        by_id["T_HOT_OK"]["peak_hot_spot_c"]
    )
    assert res["n_minus_1"]["compliant"] is False
    assert res["n_minus_1"]["worst_outage_transformer_id"] == "T_HOT_OK"


def test_panel_peak_hot_spot_exact_3exp_double_root_matches_aging_mode() -> None:
    """Defect 5: Exact 3-exponential monotonicity partition catches double-root interior peaks."""
    params = mod.IECThermalParameters(
        cooling_mode="ONAF",
        x=0.8,
        y=1.3,
        k11=0.1,
        k21=3.0,
        k22=2.5,
        tau_o_min=1.0,
        tau_w_min=14.0,
        loss_ratio_r=6.0,
        delta_theta_or_k=20.0,
        delta_theta_hr_k=40.0,
    )
    init_o, init_h1, init_h2 = -20.0, 0.0, 0.0
    s_aging_true, *_ = mod._run_iec_thermal_core(
        load_factors=[1.79, 0.0],
        ambient_temps=[-20.0, -20.0],
        dt_hours=1.0,
        params=params,
        insulation_type="thermally_upgraded",
        init_top_oil_c=init_o,
        init_delta_h1_k=init_h1,
        init_delta_h2_k=init_h2,
        record_series=False,
        compute_aging=True,
    )
    s_aging_false, *_ = mod._run_iec_thermal_core(
        load_factors=[1.79, 0.0],
        ambient_temps=[-20.0, -20.0],
        dt_hours=1.0,
        params=params,
        insulation_type="thermally_upgraded",
        init_top_oil_c=init_o,
        init_delta_h1_k=init_h1,
        init_delta_h2_k=init_h2,
        record_series=False,
        compute_aging=False,
    )
    assert s_aging_false.peak_hot_spot_c > 180.0
    assert abs(s_aging_true.peak_hot_spot_c - s_aging_false.peak_hot_spot_c) < 1e-10


def test_aging_rate_and_initial_state_guard_against_overflow_and_absolute_zero() -> (
    None
):
    """Defect 6: Reject init_hs <= -273 C and prevent OverflowError on extreme temperatures."""
    assert mod._aging_rate_fast(-273.0, True) == 0.0
    assert mod._aging_rate_fast(-400.0, True) == 0.0
    assert math.isfinite(mod._aging_rate_fast(10_000.0, False))
    assert math.isfinite(compute_iec_aging_rate(10_000.0, "non_thermally_upgraded"))

    with pytest.raises(ValueError, match="-273.0"):
        simulate_iec_60076_7_thermal(
            {
                "load_factor": [0.5],
                "ambient_temp_c": 20.0,
                "initial_top_oil_c": -100.0,
                "initial_delta_h1_k": 0.0,
                "initial_delta_h2_k": 200.0,
                "steady_state_init": False,
            }
        )

    # Valid initial hot-spot > -273 C that transiently dips below -273 C when h1 decays faster than h2
    out_dip = simulate_iec_60076_7_thermal(
        {
            "load_factor": [0.0],
            "ambient_temp_c": -99.0,
            "initial_top_oil_c": -99.0,
            "initial_delta_h1_k": 200.0,
            "initial_delta_h2_k": 250.0,
            "steady_state_init": False,
            "cooling_mode": "ONAF",
        }
    )
    assert math.isfinite(float(out_dip["summary"]["loss_of_life_hours"]))

    # Extreme overload on non-thermally-upgraded insulation must not raise OverflowError
    out_extreme = simulate_iec_60076_7_thermal(
        {
            "load_factor": [100.0],
            "ambient_temp_c": 25.0,
            "insulation_type": "non_thermally_upgraded",
        }
    )
    assert math.isfinite(float(out_extreme["summary"]["loss_of_life_hours"]))
