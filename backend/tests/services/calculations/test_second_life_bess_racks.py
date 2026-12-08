"""Unit, LP/KKT parity, fuzz, and annual stability tests for second_life_bess_racks."""

from __future__ import annotations

import ast
import inspect
import math
import random
from typing import Any

import numpy as np
import pytest
from scipy.optimize import (  # type: ignore[import-untyped]
    Bounds,
    LinearConstraint,
    linprog,
    milp,
    minimize,
)

from app.services.calculations import second_life_bess_racks as slb
from app.services.calculations.second_life_bess_racks import (
    allocate_parallel_rack_power,
    analyze_second_life_bess_racks,
    evaluate_second_life_economics,
    optimize_second_life_dispatch,
    synthesize_second_life_racks,
)


# ---------------------------------------------------------------------------
# Helpers: independent HiGHS LP & MILP reference solvers
# ---------------------------------------------------------------------------
def _solve_dispatch_highs_lp(params: dict[str, Any]) -> tuple[bool, float]:
    """Independent HiGHS LP reference for multi-period BESS dispatch.

    Variables per step t = 0..T-1 (4 per step):
        p_c[t], p_d[t], g_imp[t], g_exp[t]
    Plus state variables E[0..T] (T + 1 variables).
    """
    buy = list(params["buy_prices_eur_per_kwh"])
    n = len(buy)
    sell = list(params.get("sell_prices_eur_per_kwh", buy))
    load = list(params.get("load_kw", [0.0] * n))
    dt = float(params.get("dt_hours", 0.25))
    e_cap = float(params["usable_capacity_kwh"])
    soc_min = float(params.get("soc_min", 0.10))
    soc_max = float(params.get("soc_max", 0.90))
    init_soc = float(params.get("initial_soc", 0.5 * (soc_min + soc_max)))
    eta_c = float(params.get("charge_efficiency", 0.95))
    eta_d = float(params.get("discharge_efficiency", 0.95))
    alpha = 1.0 - float(params.get("self_discharge_gamma", 0.0))
    deg = float(params.get("degradation_cost_eur_per_kwh", 0.03))
    p_c_max = float(params["max_charge_kw"])
    p_d_max = float(params["max_discharge_kw"])
    imp_cap = params.get("feeder_import_cap_kw")
    exp_cap = params.get("feeder_export_cap_kw")

    if params.get("terminal_soc_target") is not None:
        t_min = float(params["terminal_soc_target"])
        t_max = t_min
    else:
        t_min = float(params.get("terminal_soc_min", soc_min))
        t_max = float(params.get("terminal_soc_max", soc_max))

    # Index mapping:
    # 0..n-1: p_c
    # n..2n-1: p_d
    # 2n..3n-1: g_imp
    # 3n..4n-1: g_exp
    # 4n..5n: E[0..n]
    n_vars = 5 * n + 1
    c = np.zeros(n_vars, dtype=float)
    bounds: list[tuple[float, float | None]] = []

    for t in range(n):
        c[t] = deg * dt
        bounds.append((0.0, p_c_max))
    for t in range(n):
        c[n + t] = deg * dt
        bounds.append((0.0, p_d_max))
    for t in range(n):
        c[2 * n + t] = buy[t] * dt
        bounds.append((0.0, None if imp_cap is None else float(imp_cap)))
    for t in range(n):
        c[3 * n + t] = -sell[t] * dt
        bounds.append((0.0, None if exp_cap is None else float(exp_cap)))
    for t in range(n + 1):
        if t == 0:
            bounds.append((init_soc * e_cap, init_soc * e_cap))
        elif t == n:
            bounds.append((t_min * e_cap, t_max * e_cap))
        else:
            bounds.append((soc_min * e_cap, soc_max * e_cap))

    # Equality constraints:
    # 1) Energy dynamics: E[t+1] - alpha * E[t] - eta_c*dt*p_c[t] + (dt/eta_d)*p_d[t] = 0
    # 2) Meter balance: g_imp[t] - g_exp[t] - p_c[t] + p_d[t] = load[t]
    a_eq = np.zeros((2 * n, n_vars), dtype=float)
    b_eq = np.zeros(2 * n, dtype=float)
    for t in range(n):
        a_eq[t, 4 * n + t + 1] = 1.0
        a_eq[t, 4 * n + t] = -alpha
        a_eq[t, t] = -eta_c * dt
        a_eq[t, n + t] = dt / eta_d
        b_eq[t] = 0.0

        row = n + t
        a_eq[row, 2 * n + t] = 1.0
        a_eq[row, 3 * n + t] = -1.0
        a_eq[row, t] = -1.0
        a_eq[row, n + t] = 1.0
        b_eq[row] = load[t]

    res = linprog(c, A_eq=a_eq, b_eq=b_eq, bounds=bounds, method="highs")
    if not res.success:
        return False, float("inf")
    return True, float(res.fun)


def _solve_dispatch_highs_milp_no_simul(params: dict[str, Any]) -> tuple[bool, float]:
    """Independent HiGHS MILP forbidding simultaneous charge and discharge."""
    buy = list(params["buy_prices_eur_per_kwh"])
    n = len(buy)
    sell = list(params.get("sell_prices_eur_per_kwh", buy))
    load = list(params.get("load_kw", [0.0] * n))
    dt = float(params.get("dt_hours", 0.25))
    e_cap = float(params["usable_capacity_kwh"])
    soc_min = float(params.get("soc_min", 0.10))
    soc_max = float(params.get("soc_max", 0.90))
    init_soc = float(params.get("initial_soc", 0.5 * (soc_min + soc_max)))
    eta_c = float(params.get("charge_efficiency", 0.95))
    eta_d = float(params.get("discharge_efficiency", 0.95))
    alpha = 1.0 - float(params.get("self_discharge_gamma", 0.0))
    deg = float(params.get("degradation_cost_eur_per_kwh", 0.03))
    p_c_max = float(params["max_charge_kw"])
    p_d_max = float(params["max_discharge_kw"])
    imp_cap = params.get("feeder_import_cap_kw")
    exp_cap = params.get("feeder_export_cap_kw")

    if params.get("terminal_soc_target") is not None:
        t_min = float(params["terminal_soc_target"])
        t_max = t_min
    else:
        t_min = float(params.get("terminal_soc_min", soc_min))
        t_max = float(params.get("terminal_soc_max", soc_max))

    # Extra binary variables z[t] in {0, 1}: p_c[t] <= p_c_max * z[t], p_d[t] <= p_d_max * (1 - z[t])
    n_vars = 6 * n + 1
    c = np.zeros(n_vars, dtype=float)
    lb = np.zeros(n_vars, dtype=float)
    ub = np.full(n_vars, np.inf, dtype=float)
    integrality = np.zeros(n_vars, dtype=int)

    for t in range(n):
        c[t] = deg * dt
        ub[t] = p_c_max
        c[n + t] = deg * dt
        ub[n + t] = p_d_max
        c[2 * n + t] = buy[t] * dt
        ub[2 * n + t] = np.inf if imp_cap is None else float(imp_cap)
        c[3 * n + t] = -sell[t] * dt
        ub[3 * n + t] = np.inf if exp_cap is None else float(exp_cap)
        # binary z[t] at 5n + 1 + t
        z_idx = 5 * n + 1 + t
        ub[z_idx] = 1.0
        integrality[z_idx] = 1

    for t in range(n + 1):
        e_idx = 4 * n + t
        if t == 0:
            lb[e_idx] = init_soc * e_cap
            ub[e_idx] = init_soc * e_cap
        elif t == n:
            lb[e_idx] = t_min * e_cap
            ub[e_idx] = t_max * e_cap
        else:
            lb[e_idx] = soc_min * e_cap
            ub[e_idx] = soc_max * e_cap

    # 2n equalities + 2n complementarity inequalities
    a_mat = np.zeros((4 * n, n_vars), dtype=float)
    c_lb = np.full(4 * n, -np.inf, dtype=float)
    c_ub = np.zeros(4 * n, dtype=float)

    for t in range(n):
        # Dynamics equality
        a_mat[t, 4 * n + t + 1] = 1.0
        a_mat[t, 4 * n + t] = -alpha
        a_mat[t, t] = -eta_c * dt
        a_mat[t, n + t] = dt / eta_d
        c_lb[t] = 0.0
        c_ub[t] = 0.0

        # Meter equality
        row = n + t
        a_mat[row, 2 * n + t] = 1.0
        a_mat[row, 3 * n + t] = -1.0
        a_mat[row, t] = -1.0
        a_mat[row, n + t] = 1.0
        c_lb[row] = load[t]
        c_ub[row] = load[t]

        # p_c[t] - p_c_max * z[t] <= 0
        row_c = 2 * n + t
        a_mat[row_c, t] = 1.0
        a_mat[row_c, 5 * n + 1 + t] = -p_c_max
        c_ub[row_c] = 0.0

        # p_d[t] + p_d_max * z[t] <= p_d_max
        row_d = 3 * n + t
        a_mat[row_d, n + t] = 1.0
        a_mat[row_d, 5 * n + 1 + t] = p_d_max
        c_ub[row_d] = p_d_max

    res = milp(
        c=c,
        integrality=integrality,
        bounds=Bounds(lb, ub),
        constraints=LinearConstraint(a_mat, c_lb, c_ub),
    )
    if not res.success:
        return False, float("inf")
    return True, float(res.fun)


# ---------------------------------------------------------------------------
# Static Purity & Stdlib-Only Checks
# ---------------------------------------------------------------------------
def test_module_is_stdlib_only_and_uses_no_bare_sum() -> None:
    source = inspect.getsource(slb)
    tree = ast.parse(source)

    allowed_stdlib = {"__future__", "bisect", "collections", "math", "typing"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                assert root in allowed_stdlib, f"Unexpected import: {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            assert node.module is not None
            root = node.module.split(".")[0]
            assert root in allowed_stdlib, f"Unexpected from-import: {node.module}"
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                assert node.func.id != "sum", "Bare sum() is forbidden; use math.fsum()"


# ---------------------------------------------------------------------------
# Component 1: SOH Binning & Series-Parallel Pack Synthesis
# ---------------------------------------------------------------------------
def test_soh_binning_unlocks_capacity_and_reduces_mismatch() -> None:
    # Alternating high-SOH and low-SOH modules maximize unsorted stranding
    modules = [
        {
            "module_id": f"ev_{i}",
            "nominal_capacity_kwh": 10.0,
            "soh": 0.90 if i % 2 == 0 else 0.65,
            "internal_resistance_ohm": 0.010 if i % 2 == 0 else 0.025,
            "nominal_voltage_v": 48.0,
            "cycle_count": 300.0 if i % 2 == 0 else 1200.0,
            "chemistry": "NMC",
        }
        for i in range(8)
    ]

    result = synthesize_second_life_racks(
        {
            "modules": modules,
            "modules_per_string": 4,
            "min_soh_threshold": 0.60,
            "reference_crate": 0.5,
        }
    )

    assert result["num_strings"] == 2
    assert result["rejected_module_count"] == 0
    assert result["unassigned_module_count"] == 0

    # Binned: String 0 gets four 0.90 SOH modules -> 4 * 9.0 = 36.0 kWh
    #         String 1 gets four 0.65 SOH modules -> 4 * 6.5 = 26.0 kWh -> 62.0 kWh
    # Unsorted: Both strings contain at least one 0.65 SOH module -> 2 * 26.0 = 52.0 kWh
    assert result["binned_usable_capacity_kwh"] == pytest.approx(62.0, abs=1e-12)
    assert result["unsorted_usable_capacity_kwh"] == pytest.approx(52.0, abs=1e-12)
    assert result["unlocked_capacity_kwh"] == pytest.approx(10.0, abs=1e-12)
    assert result["capacity_gain_pct"] == pytest.approx(100.0 * 10.0 / 52.0, abs=1e-12)
    assert result["binned_stranded_capacity_kwh"] == pytest.approx(0.0, abs=1e-12)
    assert result["unsorted_stranded_capacity_kwh"] == pytest.approx(10.0, abs=1e-12)
    assert result["binned_mean_soh_spread"] == pytest.approx(0.0, abs=1e-12)
    assert result["unsorted_mean_soh_spread"] == pytest.approx(0.25, abs=1e-12)
    assert result["mismatch_loss_reduction_kw"] > 0.0

    # Verify exact series string equations
    s0, s1 = result["binned_strings"]
    assert s0["nominal_voltage_v"] == pytest.approx(192.0, abs=1e-12)
    assert s0["effective_resistance_ohm"] == pytest.approx(0.040, abs=1e-12)
    assert s1["effective_resistance_ohm"] == pytest.approx(0.100, abs=1e-12)


def test_soh_binning_screening_unassigned_and_all_rejected() -> None:
    modules = [
        {
            "nominal_capacity_kwh": 10.0,
            "soh": 0.55,  # below min_soh_threshold
            "internal_resistance_ohm": 0.015,
            "nominal_voltage_v": 48.0,
        },
        {
            "nominal_capacity_kwh": 10.0,
            "soh": 0.80,
            "internal_resistance_ohm": 0.090,  # above max_resistance_ohm
            "nominal_voltage_v": 48.0,
        },
        {
            "nominal_capacity_kwh": 10.0,
            "soh": 0.85,
            "internal_resistance_ohm": 0.012,
            "nominal_voltage_v": 48.0,
        },
        {
            "nominal_capacity_kwh": 10.0,
            "soh": 0.82,
            "internal_resistance_ohm": 0.014,
            "nominal_voltage_v": 48.0,
        },
        {
            "nominal_capacity_kwh": 10.0,
            "soh": 0.72,
            "internal_resistance_ohm": 0.020,
            "nominal_voltage_v": 48.0,
        },
    ]

    res = synthesize_second_life_racks(
        {
            "modules": modules,
            "modules_per_string": 2,
            "min_soh_threshold": 0.60,
            "max_resistance_ohm": 0.050,
        }
    )
    assert res["rejected_module_count"] == 2
    assert res["qualified_module_count"] == 3
    assert res["num_strings"] == 1
    assert res["unassigned_module_count"] == 1
    # Top 2 modules (0.85 and 0.82) selected; 0.72 left unassigned
    assert res["unassigned_modules"][0]["soh"] == pytest.approx(0.72)

    # All rejected -> 0 strings, clean zero metrics
    all_rej = synthesize_second_life_racks(
        {
            "modules": modules[:2],
            "modules_per_string": 2,
            "min_soh_threshold": 0.90,
        }
    )
    assert all_rej["num_strings"] == 0
    assert all_rej["binned_usable_capacity_kwh"] == 0.0
    assert all_rej["unsorted_usable_capacity_kwh"] == 0.0
    assert all_rej["binned_parallel_resistance_ohm"] == 0.0


def test_soh_binning_validation_rejects_bad_inputs() -> None:
    good_mod = {
        "nominal_capacity_kwh": 10.0,
        "soh": 0.8,
        "internal_resistance_ohm": 0.015,
        "nominal_voltage_v": 48.0,
    }
    bad_cases: list[dict[str, Any]] = [
        {"modules": [], "modules_per_string": 2},
        {"modules": "not-a-seq", "modules_per_string": 2},
        {"modules": [good_mod], "modules_per_string": 0},
        {"modules": [good_mod], "modules_per_string": True},
        {"modules": [{**good_mod, "soh": float("nan")}], "modules_per_string": 1},
        {"modules": [{**good_mod, "soh": float("inf")}], "modules_per_string": 1},
        {"modules": [{**good_mod, "soh": 1.05}], "modules_per_string": 1},
        {"modules": [{**good_mod, "soh": 0.0}], "modules_per_string": 1},
        {"modules": [{**good_mod, "soh": True}], "modules_per_string": 1},
        {
            "modules": [{**good_mod, "internal_resistance_ohm": -0.01}],
            "modules_per_string": 1,
        },
        {
            "modules": [{**good_mod, "nominal_voltage_v": 0.0}],
            "modules_per_string": 1,
        },
        {
            "modules": [{**good_mod, "nominal_capacity_kwh": float("-inf")}],
            "modules_per_string": 1,
        },
        {"modules": [{**good_mod, "module_id": "   "}], "modules_per_string": 1},
        {"modules": [{**good_mod, "cycle_count": -1.0}], "modules_per_string": 1},
        {"modules": [good_mod], "modules_per_string": 1, "max_resistance_ohm": 0.0},
    ]
    for case in bad_cases:
        with pytest.raises(ValueError):
            synthesize_second_life_racks(case)


# ---------------------------------------------------------------------------
# Component 2: Exact Minimum-Loss Parallel-Rack Current Sharing (>= 100 KKT)
# ---------------------------------------------------------------------------
def test_parallel_rack_sharing_120_randomized_kkt_and_slsqp_parity() -> None:
    rng = random.Random(32801)
    for trial in range(120):
        n_racks = rng.randint(1, 8)
        dt_hours = rng.choice([0.25, 0.5, 1.0])
        racks: list[dict[str, Any]] = []
        lowers: list[float] = []
        uppers: list[float] = []
        coeffs: list[float] = []

        for r in range(n_racks):
            cap = rng.uniform(20.0, 180.0)
            soc_min = rng.uniform(0.05, 0.20)
            soc_max = rng.uniform(0.80, 0.95)
            # Occasionally put a rack right at its boundary to test zero headroom
            if trial % 11 == 0 and r == 0:
                soc = soc_min
            elif trial % 13 == 0 and r == 0:
                soc = soc_max
            else:
                soc = rng.uniform(soc_min, soc_max)
            r_eff = rng.uniform(0.02, 0.60)
            v_nom = rng.choice([400.0, 600.0, 800.0, 1000.0])
            p_d_max = 0.0 if (trial % 17 == 0 and r == 0) else rng.uniform(5.0, 120.0)
            p_c_max = 0.0 if (trial % 19 == 0 and r == 0) else rng.uniform(5.0, 120.0)
            eta_c = rng.uniform(0.85, 1.0)
            eta_d = rng.uniform(0.85, 1.0)

            racks.append(
                {
                    "rack_id": f"r_{r}",
                    "usable_capacity_kwh": cap,
                    "soc": soc,
                    "soc_min": soc_min,
                    "soc_max": soc_max,
                    "effective_resistance_ohm": r_eff,
                    "nominal_voltage_v": v_nom,
                    "max_discharge_kw": p_d_max,
                    "max_charge_kw": p_c_max,
                    "charge_efficiency": eta_c,
                    "discharge_efficiency": eta_d,
                }
            )
            u_r = min(p_d_max, max(0.0, (soc - soc_min) * cap * eta_d / dt_hours))
            l_r = -min(p_c_max, max(0.0, (soc_max - soc) * cap / (eta_c * dt_hours)))
            lowers.append(l_r)
            uppers.append(u_r)
            coeffs.append(1000.0 * r_eff / (v_nom * v_nom))

        min_p = math.fsum(lowers)
        max_p = math.fsum(uppers)
        if trial % 10 == 0:
            req_p = 0.0
        elif trial % 10 == 1:
            req_p = max_p
        elif trial % 10 == 2:
            req_p = min_p
        else:
            req_p = rng.uniform(min_p, max_p)

        res = allocate_parallel_rack_power(
            {"racks": racks, "requested_power_kw": req_p, "dt_hours": dt_hours}
        )

        # Strict KKT optimality checks
        assert res["kkt_max_residual"] < 1e-12
        assert res["primal_equality_residual"] < 1e-12
        assert res["bound_residual"] < 1e-12
        assert res["stationarity_residual"] < 1e-12
        assert res["complementarity_residual"] < 1e-12
        assert res["optimal_ohmic_loss_kw"] <= res["naive_ohmic_loss_kw"] + 1e-12

        # Cross-check against scipy SLSQP on first 40 diverse trials
        if trial < 40 and max_p - min_p > 1e-6:
            c_arr = np.array(coeffs, dtype=float)
            x0 = np.array(
                [a["naive_power_kw"] for a in res["allocations"]], dtype=float
            )
            opt_scipy = minimize(
                fun=lambda x: float(np.dot(c_arr, x * x)),
                x0=x0,
                jac=lambda x: 2.0 * c_arr * x,
                bounds=list(zip(lowers, uppers, strict=True)),
                constraints={"type": "eq", "fun": lambda x: float(np.sum(x) - req_p)},
                method="SLSQP",
                options={"ftol": 1e-14, "maxiter": 500},
            )
            assert opt_scipy.success
            assert res["optimal_ohmic_loss_kw"] <= float(opt_scipy.fun) + 1e-8
            assert abs(res["optimal_ohmic_loss_kw"] - float(opt_scipy.fun)) <= 1e-6


def test_parallel_rack_sharing_avoids_premature_cutoff_and_curtailment() -> None:
    # Fresh low-resistance rack + aged high-resistance low-headroom rack
    racks = [
        {
            "rack_id": "fresh_rack",
            "usable_capacity_kwh": 100.0,
            "soc": 0.80,
            "soc_min": 0.10,
            "soc_max": 0.90,
            "effective_resistance_ohm": 0.04,
            "nominal_voltage_v": 800.0,
            "max_discharge_kw": 80.0,
            "max_charge_kw": 80.0,
        },
        {
            "rack_id": "aged_rack",
            "usable_capacity_kwh": 40.0,
            "soc": 0.25,  # tight headroom: (0.15 * 40 * 0.95) / 0.25 = 22.8 kW
            "soc_min": 0.10,
            "soc_max": 0.90,
            "effective_resistance_ohm": 0.20,  # 5x higher resistance
            "nominal_voltage_v": 800.0,
            "max_discharge_kw": 30.0,
            "max_charge_kw": 30.0,
        },
    ]

    # Request 60 kW: naive equal split tries 30 kW each -> aged rack saturates at 22.8 kW;
    # optimal 5:1 resistance split assigns only 10 kW to aged rack and 50 kW to fresh rack!
    res = allocate_parallel_rack_power(
        {"racks": racks, "requested_power_kw": 60.0, "dt_hours": 0.25}
    )
    assert res["kkt_max_residual"] < 1e-12
    assert res["prevented_cutoff_racks"] == ["aged_rack"]
    assert res["ohmic_loss_savings_kw"] > 0.0
    assert res["allocations"][1]["optimal_power_kw"] == pytest.approx(10.0, abs=1e-12)
    assert res["allocations"][0]["optimal_power_kw"] == pytest.approx(50.0, abs=1e-12)

    # Infeasible power raises when allow_curtailment=False, clamps when True
    with pytest.raises(ValueError, match="outside feasible pack"):
        allocate_parallel_rack_power(
            {"racks": racks, "requested_power_kw": 500.0, "dt_hours": 0.25}
        )
    curtailed = allocate_parallel_rack_power(
        {
            "racks": racks,
            "requested_power_kw": 500.0,
            "dt_hours": 0.25,
            "allow_curtailment": True,
        }
    )
    assert curtailed["delivered_power_kw"] == pytest.approx(
        curtailed["max_feasible_power_kw"], abs=1e-12
    )
    assert curtailed["curtailed_power_kw"] > 0.0

    # Validation edge cases
    with pytest.raises(ValueError):
        synthesize_second_life_racks("not-a-mapping")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        allocate_parallel_rack_power({"racks": [], "requested_power_kw": 0.0})
    with pytest.raises(ValueError):
        allocate_parallel_rack_power(
            {
                "racks": [{**racks[0], "soc_min": 0.8, "soc_max": 0.2}],
                "requested_power_kw": 0.0,
            }
        )
    with pytest.raises(ValueError):
        allocate_parallel_rack_power(
            {"racks": racks, "requested_power_kw": 10.0, "allow_curtailment": "yes"}
        )


# ---------------------------------------------------------------------------
# Component 3: Exact Slope Trick DP — >= 100 Randomized HiGHS LP Parity Checks
# ---------------------------------------------------------------------------
def test_slope_trick_dp_120_randomized_highs_lp_parity() -> None:
    rng = random.Random(32802)
    for trial in range(120):
        n_steps = rng.randint(4, 36)
        dt = rng.choice([0.25, 0.5, 1.0])
        e_cap = rng.uniform(50.0, 500.0)
        soc_min = rng.uniform(0.05, 0.20)
        soc_max = rng.uniform(0.80, 0.95)
        init_soc = rng.uniform(soc_min, soc_max)
        p_c_max = rng.uniform(15.0, 120.0)
        p_d_max = rng.uniform(15.0, 120.0)
        eta_c = rng.uniform(0.82, 1.0)
        eta_d = rng.uniform(0.82, 1.0)

        # Cover both gamma == 0 (lossless) and gamma > 0 (self-discharge)
        gamma = 0.0 if trial % 2 == 0 else rng.uniform(0.0005, 0.025)
        deg = rng.uniform(0.015, 0.08) if trial % 7 != 0 else 0.0

        # Convex negative-price floor so LP itself does not burn via simultaneous p_c & p_d
        eta_rt = eta_c * eta_d
        if eta_rt < 1.0 - 1e-12:
            no_burn_floor = -deg * (1.0 + eta_rt) / (1.0 - eta_rt) + 1e-4
        else:
            no_burn_floor = -0.30

        buy_prices: list[float] = []
        sell_prices: list[float] = []
        for _ in range(n_steps):
            lo_p = (
                max(-0.25, no_burn_floor)
                if trial % 3 == 0
                else max(0.01, no_burn_floor)
            )
            b_p = rng.uniform(lo_p, 0.45)
            spread = 0.0 if trial % 4 == 0 else rng.uniform(0.0, 0.08)
            s_p = max(no_burn_floor, b_p - spread)
            buy_prices.append(b_p)
            sell_prices.append(min(b_p, s_p))

        # Site loads and optional binding feeder caps
        has_load = trial % 3 != 0
        load_kw = (
            [rng.uniform(-0.6 * p_c_max, 0.6 * p_d_max) for _ in range(n_steps)]
            if has_load
            else [0.0] * n_steps
        )

        imp_cap: float | None = None
        exp_cap: float | None = None
        if trial % 4 == 1:
            # Make import cap genuinely binding on peaks while staying feasible
            max_load = max(0.0, max(load_kw))
            imp_cap = max(0.0, max_load - rng.uniform(0.0, 0.25 * p_d_max))
            if imp_cap + p_d_max < max_load + 1e-3:
                imp_cap = max_load - 0.1 * p_d_max
        if trial % 5 == 2:
            max_gen = max(0.0, -min(load_kw))
            exp_cap = max(0.0, max_gen - rng.uniform(0.0, 0.25 * p_c_max))
            if exp_cap + p_c_max < max_gen + 1e-3:
                exp_cap = max_gen - 0.1 * p_c_max

        params: dict[str, Any] = {
            "usable_capacity_kwh": e_cap,
            "max_charge_kw": p_c_max,
            "max_discharge_kw": p_d_max,
            "buy_prices_eur_per_kwh": buy_prices,
            "sell_prices_eur_per_kwh": sell_prices,
            "load_kw": load_kw,
            "dt_hours": dt,
            "soc_min": soc_min,
            "soc_max": soc_max,
            "initial_soc": init_soc,
            "charge_efficiency": eta_c,
            "discharge_efficiency": eta_d,
            "self_discharge_gamma": gamma,
            "degradation_cost_eur_per_kwh": deg,
            "feeder_import_cap_kw": imp_cap,
            "feeder_export_cap_kw": exp_cap,
        }

        # Mix free, ranged, and fixed terminal SoC (always guaranteed feasible via LP check)
        if trial % 3 == 1:
            params["terminal_soc_target"] = init_soc
        elif trial % 3 == 2:
            t_lo = rng.uniform(soc_min, 0.5 * (soc_min + soc_max))
            t_hi = rng.uniform(t_lo, soc_max)
            params["terminal_soc_min"] = t_lo
            params["terminal_soc_max"] = t_hi

        feasible_lp, lp_obj = _solve_dispatch_highs_lp(params)
        if not feasible_lp:
            with pytest.raises(ValueError):
                optimize_second_life_dispatch(params)
            continue

        res = optimize_second_life_dispatch(params)
        assert abs(res["flexible_cost_eur"] - lp_obj) < 1e-9, (
            f"Trial {trial}: DP cost {res['flexible_cost_eur']} != LP {lp_obj}"
        )
        assert abs(res["dp_objective_eur"] - lp_obj) < 1e-9
        assert res["simultaneous_charge_discharge_steps"] == 0
        assert res["flexible_cost_eur"] <= res["baseline_cost_eur"] + 1e-9

        # Exact mass balance at every step
        sched = res["schedule"]
        alpha = 1.0 - gamma
        for t in range(n_steps):
            expected_next = (
                alpha * sched["soc_kwh"][t]
                + (eta_c * sched["charge_kw"][t] - sched["discharge_kw"][t] / eta_d)
                * dt
            )
            assert abs(sched["soc_kwh"][t + 1] - expected_next) < 1e-9


def test_deeply_negative_prices_prevent_simultaneous_charge_discharge() -> None:
    # Classic deeply negative price trap where naive LP burns energy via simultaneous p_c & p_d
    params: dict[str, Any] = {
        "usable_capacity_kwh": 100.0,
        "max_charge_kw": 100.0,
        "max_discharge_kw": 100.0,
        "buy_prices_eur_per_kwh": [-1.0, 0.5, -0.8, 0.4, -0.6, 0.3],
        "dt_hours": 1.0,
        "soc_min": 0.0,
        "soc_max": 1.0,
        "initial_soc": 0.5,
        "charge_efficiency": 0.9,
        "discharge_efficiency": 0.9,
        "self_discharge_gamma": 0.0,
        "degradation_cost_eur_per_kwh": 0.0,
    }
    res = optimize_second_life_dispatch(params)
    ok_milp, milp_obj = _solve_dispatch_highs_milp_no_simul(params)
    assert ok_milp
    assert res["deep_negative_price_steps"] == 3
    assert res["simultaneous_charge_discharge_steps"] == 0
    assert abs(res["flexible_cost_eur"] - milp_obj) < 1e-9
    assert res["flexible_cost_eur"] <= res["baseline_cost_eur"] + 1e-9

    # Tight forced-drawdown during deeply negative prices (exercises convex-hull fallback)
    forced_drawdown = {
        "usable_capacity_kwh": 100.0,
        "max_charge_kw": 50.0,
        "max_discharge_kw": 50.0,
        "buy_prices_eur_per_kwh": [-1.0, -1.0],
        "dt_hours": 1.0,
        "soc_min": 0.0,
        "soc_max": 1.0,
        "initial_soc": 0.9,
        "terminal_soc_target": 0.1,
        "charge_efficiency": 0.9,
        "discharge_efficiency": 0.9,
        "self_discharge_gamma": 0.0,
        "degradation_cost_eur_per_kwh": 0.0,
    }
    res_fd = optimize_second_life_dispatch(forced_drawdown)
    assert res_fd["simultaneous_charge_discharge_steps"] == 0
    assert res_fd["terminal_soc_fraction"] == pytest.approx(0.1, abs=1e-9)
    assert res_fd["flexible_cost_eur"] <= res_fd["baseline_cost_eur"] + 1e-9


def test_220_randomized_baseline_dominance_and_edge_case_fuzz() -> None:
    rng = random.Random(32803)
    feasible_count = 0
    for trial in range(220):
        n_steps = 1 if trial < 10 else rng.randint(2, 24)
        dt = rng.choice([0.25, 0.5, 1.0])
        e_cap = rng.uniform(20.0, 300.0)
        if trial % 25 == 0:
            soc_min = 0.5
            soc_max = 0.5
            init_soc = 0.5
        else:
            soc_min = rng.uniform(0.0, 0.25)
            soc_max = rng.uniform(0.75, 1.0)
            init_soc = rng.uniform(soc_min, soc_max)

        p_c_max = 0.0 if trial % 29 == 0 else rng.uniform(10.0, 100.0)
        p_d_max = 0.0 if trial % 31 == 0 else rng.uniform(10.0, 100.0)
        eta_c = rng.uniform(0.80, 1.0)
        eta_d = rng.uniform(0.80, 1.0)
        gamma = 0.0 if trial % 2 == 0 else rng.uniform(0.001, 0.03)
        deg = rng.uniform(0.0, 0.08)

        # Include deeply negative prices freely in fuzz trials
        buy_prices = [rng.uniform(-0.50, 0.60) for _ in range(n_steps)]
        sell_prices = [b - rng.uniform(0.0, 0.10) for b in buy_prices]
        load_kw = [rng.uniform(-40.0, 40.0) for _ in range(n_steps)]

        imp_cap = rng.uniform(15.0, 80.0) if trial % 4 == 0 else None
        exp_cap = rng.uniform(15.0, 80.0) if trial % 5 == 0 else None
        baseline_mode = "self_consumption" if trial % 2 == 0 else "idle_feasible"

        params: dict[str, Any] = {
            "usable_capacity_kwh": e_cap,
            "max_charge_kw": p_c_max,
            "max_discharge_kw": p_d_max,
            "buy_prices_eur_per_kwh": buy_prices,
            "sell_prices_eur_per_kwh": sell_prices,
            "load_kw": load_kw,
            "dt_hours": dt,
            "soc_min": soc_min,
            "soc_max": soc_max,
            "initial_soc": init_soc,
            "charge_efficiency": eta_c,
            "discharge_efficiency": eta_d,
            "self_discharge_gamma": gamma,
            "degradation_cost_eur_per_kwh": deg,
            "feeder_import_cap_kw": imp_cap,
            "feeder_export_cap_kw": exp_cap,
            "baseline_mode": baseline_mode,
        }
        if trial % 3 == 0:
            params["terminal_soc_target"] = rng.uniform(soc_min, soc_max)

        try:
            res = optimize_second_life_dispatch(params)
        except ValueError:
            continue

        feasible_count += 1
        assert res["simultaneous_charge_discharge_steps"] == 0
        assert res["flexible_cost_eur"] <= res["baseline_cost_eur"] + 1e-9

        # Verify bounds on both flexible and baseline schedules
        for key in ("schedule", "baseline_schedule"):
            sched = res[key]
            for s in sched["soc_fraction"]:
                assert soc_min - 1e-7 <= s <= soc_max + 1e-7
            if "terminal_soc_target" in params:
                assert (
                    abs(sched["soc_fraction"][-1] - params["terminal_soc_target"])
                    < 1e-6
                )
            for t in range(n_steps):
                assert -1e-7 <= sched["charge_kw"][t] <= p_c_max + 1e-7
                assert -1e-7 <= sched["discharge_kw"][t] <= p_d_max + 1e-7
                if imp_cap is not None:
                    assert sched["grid_import_kw"][t] <= imp_cap + 1e-6
                if exp_cap is not None:
                    assert sched["grid_export_kw"][t] <= exp_cap + 1e-6

    assert feasible_count >= 150


@pytest.mark.parametrize("gamma", [0.0, 0.0005])
def test_35040_step_annual_15min_stability(gamma: float) -> None:
    n_steps = 35040  # 365 days * 96 fifteen-minute intervals
    buy_prices: list[float] = []
    sell_prices: list[float] = []
    load_kw: list[float] = []

    for t in range(n_steps):
        hour_of_day = (t % 96) * 0.25
        day_of_year = t // 96
        seasonal = 0.04 * math.sin(2.0 * math.pi * day_of_year / 365.0)
        diurnal = -0.10 * math.sin(2.0 * math.pi * (hour_of_day - 6.0) / 24.0)
        peak_evening = 0.14 if 17.0 <= hour_of_day <= 21.0 else 0.0
        # Inject occasional negative solar-noon prices in summer
        solar_dip = (
            -0.12
            if (11.0 <= hour_of_day <= 14.0 and 120 <= day_of_year <= 240)
            else 0.0
        )
        b_p = 0.10 + seasonal + diurnal + peak_evening + solar_dip
        buy_prices.append(b_p)
        sell_prices.append(b_p - 0.02)
        load_kw.append(
            40.0 + 25.0 * math.sin(2.0 * math.pi * (hour_of_day - 8.0) / 24.0)
        )

    res = optimize_second_life_dispatch(
        {
            "usable_capacity_kwh": 400.0,
            "max_charge_kw": 100.0,
            "max_discharge_kw": 100.0,
            "buy_prices_eur_per_kwh": buy_prices,
            "sell_prices_eur_per_kwh": sell_prices,
            "load_kw": load_kw,
            "dt_hours": 0.25,
            "soc_min": 0.10,
            "soc_max": 0.90,
            "initial_soc": 0.50,
            "terminal_soc_target": 0.50,
            "charge_efficiency": 0.93,
            "discharge_efficiency": 0.92,
            "self_discharge_gamma": gamma,
            "degradation_cost_eur_per_kwh": 0.03,
            "feeder_import_cap_kw": 120.0,
            "feeder_export_cap_kw": 100.0,
        }
    )

    assert res["n_steps"] == n_steps
    assert math.isfinite(res["flexible_cost_eur"])
    assert math.isfinite(res["baseline_cost_eur"])
    assert res["flexible_cost_eur"] <= res["baseline_cost_eur"] + 1e-6
    assert res["cost_savings_eur"] > 0.0
    assert res["simultaneous_charge_discharge_steps"] == 0
    assert res["terminal_soc_fraction"] == pytest.approx(0.50, abs=1e-6)
    assert res["baseline_terminal_soc_fraction"] == pytest.approx(0.50, abs=1e-6)

    sched = res["schedule"]
    alpha = 1.0 - gamma
    max_mass_err = 0.0
    for t in range(n_steps):
        expected = (
            alpha * sched["soc_kwh"][t]
            + (0.93 * sched["charge_kw"][t] - sched["discharge_kw"][t] / 0.92) * 0.25
        )
        max_mass_err = max(max_mass_err, abs(sched["soc_kwh"][t + 1] - expected))
    assert max_mass_err < 1e-7


def test_slope_trick_block_splitting_and_highs_lp_parity() -> None:
    """Exercise multi-block splitting, prefix queries, and clipping vs HiGHS LP."""
    rng = random.Random(32804)
    n_steps = 300
    buy_prices = [rng.uniform(0.05, 0.40) for _ in range(n_steps)]
    params: dict[str, Any] = {
        "usable_capacity_kwh": 40_000.0,  # wide band so >256 segments split & clip
        "max_charge_kw": 20.0,
        "max_discharge_kw": 20.0,
        "buy_prices_eur_per_kwh": buy_prices,
        "dt_hours": 1.0,
        "soc_min": 0.35,
        "soc_max": 0.65,
        "initial_soc": 0.50,
        "terminal_soc_target": 0.50,
        "charge_efficiency": 0.94,
        "discharge_efficiency": 0.93,
        "self_discharge_gamma": 0.0001,
        "degradation_cost_eur_per_kwh": 0.01,
    }
    ok_lp, lp_obj = _solve_dispatch_highs_lp(params)
    assert ok_lp
    res = optimize_second_life_dispatch(params)
    assert abs(res["flexible_cost_eur"] - lp_obj) < 1e-9
    assert abs(res["dp_objective_eur"] - lp_obj) < 1e-9
    assert res["simultaneous_charge_discharge_steps"] == 0
    assert res["flexible_cost_eur"] <= res["baseline_cost_eur"] + 1e-9


@pytest.mark.parametrize(
    ("n_steps", "gamma"),
    [
        (35040, 0.025),
        (7000, 0.10),
        (7500, 0.10),
    ],
)
def test_defect1_extreme_self_discharge_decay_no_inf_or_nan(
    n_steps: int, gamma: float
) -> None:
    """Regression for Defect 1A/1C: cumulative alpha**T < 1e-308 stays exact & finite."""
    params: dict[str, Any] = {
        "usable_capacity_kwh": 200.0,
        "max_charge_kw": 100.0,
        "max_discharge_kw": 0.0,
        "buy_prices_eur_per_kwh": [-0.05] + [0.20] * (n_steps - 1),
        "dt_hours": 0.25,
        "soc_min": 0.0,
        "soc_max": 1.0,
        "initial_soc": 0.0,
        "charge_efficiency": 0.95,
        "discharge_efficiency": 0.95,
        "self_discharge_gamma": gamma,
        "degradation_cost_eur_per_kwh": 0.02,
    }
    res = optimize_second_life_dispatch(params)
    expected_cost = (-0.05 + 0.02) * 100.0 * 0.25  # -0.75 EUR exact
    assert math.isfinite(res["dp_objective_eur"])
    assert math.isfinite(res["flexible_cost_eur"])
    assert abs(res["dp_objective_eur"] - expected_cost) < 1e-9
    assert abs(res["flexible_cost_eur"] - expected_cost) < 1e-9
    assert res["schedule"]["charge_kw"][0] == pytest.approx(100.0, abs=1e-9)
    assert res["flexible_cost_eur"] <= res["baseline_cost_eur"] + 1e-9
    assert res["simultaneous_charge_discharge_steps"] == 0


def test_defect1b_long_horizon_high_decay_negative_price_regime() -> None:
    """Regression for Defect 1B: T=8760, gamma=0.10 with sustained negative prices."""
    params: dict[str, Any] = {
        "usable_capacity_kwh": 200.0,
        "max_charge_kw": 100.0,
        "max_discharge_kw": 0.0,
        "buy_prices_eur_per_kwh": [-0.50] * 7500 + [0.20] * 1260,
        "dt_hours": 0.25,
        "soc_min": 0.0,
        "soc_max": 1.0,
        "initial_soc": 0.0,
        "charge_efficiency": 0.95,
        "discharge_efficiency": 0.95,
        "self_discharge_gamma": 0.10,
        "degradation_cost_eur_per_kwh": 0.02,
    }
    res = optimize_second_life_dispatch(params)
    assert math.isfinite(res["dp_objective_eur"])
    assert math.isfinite(res["flexible_cost_eur"])
    assert abs(res["dp_objective_eur"] - res["flexible_cost_eur"]) < 1e-6
    assert res["schedule"]["charge_kw"][0] == pytest.approx(100.0, abs=1e-9)
    assert res["flexible_cost_eur"] <= res["baseline_cost_eur"] + 1e-9
    assert res["simultaneous_charge_discharge_steps"] == 0


@pytest.mark.parametrize("n_steps", [200, 400])
def test_defect2_moderate_horizon_primal_parity_under_self_discharge(
    n_steps: int,
) -> None:
    """Regression for Defect 2: forward rollout eliminates alpha**(-T) split-brain."""
    params: dict[str, Any] = {
        "usable_capacity_kwh": 400.0,
        "max_charge_kw": 100.0,
        "max_discharge_kw": 0.0,
        "buy_prices_eur_per_kwh": [-0.10] + [0.20] * (n_steps - 1),
        "load_kw": [-60.0] * n_steps,
        "feeder_export_cap_kw": 16.52173913043478,
        "dt_hours": 0.25,
        "soc_min": 0.10,
        "soc_max": 0.90,
        "initial_soc": 0.25,
        "charge_efficiency": 0.92,
        "discharge_efficiency": 0.92,
        "self_discharge_gamma": 0.10,
        "degradation_cost_eur_per_kwh": 0.02,
    }
    ok_lp, lp_obj = _solve_dispatch_highs_lp(params)
    assert ok_lp
    res = optimize_second_life_dispatch(params)
    assert abs(res["dp_objective_eur"] - lp_obj) < 1e-9
    assert abs(res["flexible_cost_eur"] - lp_obj) < 1e-9
    if n_steps == 400:
        assert res["flexible_cost_eur"] == pytest.approx(-243.3695652173913, abs=1e-9)
    assert res["schedule"]["charge_kw"][0] == pytest.approx(100.0, abs=1e-9)
    assert res["flexible_cost_eur"] <= res["baseline_cost_eur"] + 1e-9


@pytest.mark.parametrize("n_steps", [50, 200])
def test_defect3_boundary_max_charge_trajectory_feasibility_and_tight_rejection(
    n_steps: int,
) -> None:
    """Regression for Defect 3: forward reachability prevents false infeasibility."""
    alpha = 0.9
    e_cap = 100.0
    eta_c = 0.93
    dt = 0.25
    p_c_max = 10.0

    e_end = 0.10 * e_cap
    for _ in range(n_steps):
        e_end = alpha * e_end + eta_c * p_c_max * dt
    expected_exact = n_steps * (0.10 + 0.01) * p_c_max * dt

    params: dict[str, Any] = {
        "usable_capacity_kwh": e_cap,
        "max_charge_kw": p_c_max,
        "max_discharge_kw": 10.0,
        "buy_prices_eur_per_kwh": [0.10] * n_steps,
        "dt_hours": dt,
        "soc_min": 0.0,
        "soc_max": 1.0,
        "initial_soc": 0.10,
        "terminal_soc_target": e_end / e_cap,
        "charge_efficiency": eta_c,
        "discharge_efficiency": 0.93,
        "self_discharge_gamma": 0.10,
        "degradation_cost_eur_per_kwh": 0.01,
    }
    ok_lp, lp_obj = _solve_dispatch_highs_lp(params)
    assert ok_lp
    res = optimize_second_life_dispatch(params)
    assert abs(res["dp_objective_eur"] - expected_exact) < 1e-9
    assert abs(res["flexible_cost_eur"] - expected_exact) < 1e-9
    # At T=200 (0.9**200 ~ 7e-10), default HiGHS simplex primal tol (1e-7) allows
    # ~1e-7 bound slack; DP hits the exact analytical optimum within <1e-12 EUR.
    lp_tol = 1e-9 if n_steps == 50 else 1e-6
    assert abs(res["dp_objective_eur"] - lp_obj) < lp_tol
    assert abs(res["flexible_cost_eur"] - lp_obj) < lp_tol
    assert res["terminal_soc_fraction"] == pytest.approx(e_end / e_cap, abs=1e-9)
    assert res["flexible_cost_eur"] <= res["baseline_cost_eur"] + 1e-9

    # Truly infeasible terminal target slightly above max forward reachability must fail
    infeasible_params = {**params, "terminal_soc_target": (e_end / e_cap) + 1e-4}
    with pytest.raises(ValueError):
        optimize_second_life_dispatch(infeasible_params)


@pytest.mark.parametrize(
    "gamma",
    [1.0 - 1e-12, 1.0 - 1e-15, math.nextafter(1.0, 0.0)],
)
@pytest.mark.parametrize(
    ("soc_min", "p_c_max"),
    [(0.0, 100.0), (0.10, 200.0)],
)
def test_r3_extreme_gamma_near_one_right_clip_no_cancellation(
    gamma: float, soc_min: float, p_c_max: float
) -> None:
    """Regression for R3 bug 1: right-clip avoids cancellation when alpha -> 0."""
    params: dict[str, Any] = {
        "usable_capacity_kwh": 100.0,
        "max_charge_kw": p_c_max,
        "max_discharge_kw": 100.0,
        "buy_prices_eur_per_kwh": [0.20, -0.10, 0.25],
        "dt_hours": 0.25,
        "soc_min": soc_min,
        "soc_max": 0.90,
        "initial_soc": 0.50,
        "charge_efficiency": 0.95,
        "discharge_efficiency": 0.95,
        "self_discharge_gamma": gamma,
        "degradation_cost_eur_per_kwh": 0.02,
    }
    ok_lp, lp_obj = _solve_dispatch_highs_lp(params)
    assert ok_lp
    res = optimize_second_life_dispatch(params)
    assert math.isfinite(res["dp_objective_eur"])
    assert math.isfinite(res["flexible_cost_eur"])
    assert abs(res["dp_objective_eur"] - lp_obj) < 1e-9
    assert abs(res["flexible_cost_eur"] - lp_obj) < 1e-9
    assert res["flexible_cost_eur"] <= res["baseline_cost_eur"] + 1e-9
    assert res["simultaneous_charge_discharge_steps"] == 0


def test_r3_extreme_gamma_matches_exact_negative_3_25_benchmark() -> None:
    """Verify exact -3.25 EUR HiGHS LP parity across extreme gamma near 1.0."""
    for gamma in (1.0 - 1e-12, 1.0 - 1e-15, math.nextafter(1.0, 0.0)):
        params: dict[str, Any] = {
            "usable_capacity_kwh": 100.0,
            "max_charge_kw": 50.0,
            "max_discharge_kw": 50.0,
            "buy_prices_eur_per_kwh": [0.20, -0.10, 0.30],
            "dt_hours": 1.0,
            "soc_min": 0.0,
            "soc_max": 1.0,
            "initial_soc": 0.50,
            "charge_efficiency": 0.95,
            "discharge_efficiency": 0.95,
            "self_discharge_gamma": gamma,
            "degradation_cost_eur_per_kwh": 0.035,
        }
        ok_lp, lp_obj = _solve_dispatch_highs_lp(params)
        assert ok_lp
        assert lp_obj == pytest.approx(-3.25, abs=1e-9)
        res = optimize_second_life_dispatch(params)
        assert abs(res["dp_objective_eur"] - lp_obj) < 1e-9
        assert abs(res["flexible_cost_eur"] - lp_obj) < 1e-9
        assert res["flexible_cost_eur"] <= res["baseline_cost_eur"] + 1e-9


def test_r3_deeply_negative_charge_only_guard_scaled_by_alpha() -> None:
    """Regression for R3 bug 2: pre-scale charge-only guard respects alpha scaling."""
    params: dict[str, Any] = {
        "usable_capacity_kwh": 100.0,
        "max_charge_kw": 50.0,
        "max_discharge_kw": 50.0,
        "buy_prices_eur_per_kwh": [-2.0],
        "dt_hours": 1.0,
        "soc_min": 0.0,
        "soc_max": 1.0,
        "initial_soc": 0.50,
        "terminal_soc_target": (0.05 * 50.0 - 5e-9) / 100.0,
        "charge_efficiency": 0.95,
        "discharge_efficiency": 0.95,
        "self_discharge_gamma": 0.95,
        "degradation_cost_eur_per_kwh": 0.02,
    }
    ok_milp, milp_obj = _solve_dispatch_highs_milp_no_simul(params)
    assert ok_milp
    res = optimize_second_life_dispatch(params)
    assert math.isfinite(res["dp_objective_eur"])
    assert math.isfinite(res["flexible_cost_eur"])
    assert abs(res["flexible_cost_eur"] - milp_obj) < 1e-9
    assert res["simultaneous_charge_discharge_steps"] == 0
    assert res["flexible_cost_eur"] <= res["baseline_cost_eur"] + 1e-9


def test_dispatch_validation_and_infeasibility_errors() -> None:
    base: dict[str, Any] = {
        "usable_capacity_kwh": 100.0,
        "max_charge_kw": 50.0,
        "max_discharge_kw": 50.0,
        "buy_prices_eur_per_kwh": [0.10, 0.20],
        "dt_hours": 1.0,
    }
    bad_cases: list[dict[str, Any]] = [
        {**base, "buy_prices_eur_per_kwh": []},
        {**base, "sell_prices_eur_per_kwh": [0.10]},  # wrong length
        {**base, "sell_prices_eur_per_kwh": [0.25, 0.20]},  # sell > buy
        {**base, "load_kw": [10.0]},  # wrong length
        {**base, "soc_min": 0.9, "soc_max": 0.1},
        {**base, "terminal_soc_min": 0.8, "terminal_soc_max": 0.2},
        {**base, "self_discharge_gamma": 1.0},
        {**base, "self_discharge_gamma": -0.01},
        {**base, "baseline_mode": "unknown"},
        # Feeder overload > P_d_max
        {**base, "load_kw": [120.0, 0.0], "feeder_import_cap_kw": 50.0},
        # Export overload > P_c_max
        {**base, "load_kw": [-120.0, 0.0], "feeder_export_cap_kw": 50.0},
        # Unreachable terminal SoC
        {
            **base,
            "max_charge_kw": 5.0,
            "initial_soc": 0.1,
            "terminal_soc_target": 0.9,
        },
    ]
    for case in bad_cases:
        with pytest.raises(ValueError):
            optimize_second_life_dispatch(case)


# ---------------------------------------------------------------------------
# Component 4: Second-Life Residual-Value & Repurposing Economics
# ---------------------------------------------------------------------------
def test_second_life_economics_lcos_npv_rul_salvage_and_carbon() -> None:
    res = evaluate_second_life_economics(
        {
            "nominal_capacity_kwh": 500.0,
            "initial_soh": 0.80,
            "eol_soh_threshold": 0.60,
            "soh_fade_per_efc": 0.0001,  # 2000 EFC pure cycle life
            "calendar_fade_per_year": 0.01,
            "annual_discharged_kwh": 100_000.0,  # 200 EFC/yr -> 0.02 cycle fade/yr
            "annual_revenue_eur": 24_000.0,
            "annual_charging_cost_eur": 6_000.0,
            "acquisition_cost_eur_per_kwh": 70.0,
            "repurposing_bos_cost_eur_per_kwh": 80.0,
            "annual_om_cost_eur_per_kwh": 6.0,
            "discount_rate": 0.06,
            "virgin_embodied_carbon_kg_per_kwh": 85.0,
            "repurposing_carbon_kg_per_kwh": 12.0,
            "recycling_recovery_value_eur_per_kwh": 18.0,
            "decommissioning_cost_eur_per_kwh": 8.0,
            "carbon_price_eur_per_tco2": 100.0,
        }
    )

    # Usable entry = 400 kWh; SOH budget = 0.20; annual fade = 0.01 + 200*0.0001 = 0.03/yr
    # RUL = 0.20 / 0.03 = 6.666666... years
    assert res["usable_entry_capacity_kwh"] == pytest.approx(400.0)
    assert res["pure_cycle_to_eol"] == pytest.approx(2000.0)
    assert res["rul_years"] == pytest.approx(0.20 / 0.03, rel=1e-12)
    assert res["cycles_to_eol"] == pytest.approx(200.0 * (0.20 / 0.03), rel=1e-12)
    assert res["end_soh"] == pytest.approx(0.60, abs=1e-12)
    assert res["remaining_soh_fraction"] == pytest.approx(0.0, abs=1e-12)

    # CAPEX = 150 * 400 = 60,000 EUR; annual OM = 2,400 EUR; annual net CF = 15,600 EUR
    assert res["total_capex_eur"] == pytest.approx(60_000.0)
    assert res["annual_net_operating_cf_eur"] == pytest.approx(15_600.0)
    assert res["recycling_net_value_eur"] == pytest.approx(5_000.0)
    assert res["rul_residual_value_eur"] == pytest.approx(0.0, abs=1e-12)
    assert res["npv_eur"] > 0.0
    assert res["lcos_eur_per_kwh"] is not None and res["lcos_eur_per_kwh"] > 0.0
    assert res["simple_payback_years"] == pytest.approx(60_000.0 / 15_600.0, rel=1e-9)
    assert res["discounted_payback_years"] is not None
    assert res["discounted_payback_years"] > res["simple_payback_years"]

    # Avoided carbon: (85 - 12) * 400 = 29,200 kgCO2e -> 2,920 EUR at 100 EUR/tCO2e
    assert res["net_avoided_carbon_kg_co2e"] == pytest.approx(29_200.0)
    assert res["carbon_value_eur"] == pytest.approx(2_920.0)


def test_second_life_economics_early_retirement_rul_salvage_and_edge_cases() -> None:
    # Project ends at 3 years (< RUL), leaving remaining RUL residual salvage value
    early = evaluate_second_life_economics(
        {
            "nominal_capacity_kwh": 200.0,
            "initial_soh": 0.80,
            "eol_soh_threshold": 0.60,
            "calendar_fade_per_year": 0.02,
            "soh_fade_per_efc": 0.0001,
            "annual_discharged_kwh": 0.0,  # zero discharge -> lcos is None
            "annual_revenue_eur": 0.0,
            "project_horizon_years": 3.0,
        }
    )
    assert early["lcos_eur_per_kwh"] is None
    assert early["remaining_soh_fraction"] == pytest.approx((0.74 - 0.60) / 0.20)
    assert early["rul_residual_value_eur"] > 0.0
    assert early["simple_payback_years"] is None
    assert early["discounted_payback_years"] is None

    # Zero calendar fade & zero discharge -> fallback horizon, zero CAPEX immediate payback
    zero_fade = evaluate_second_life_economics(
        {
            "nominal_capacity_kwh": 100.0,
            "initial_soh": 0.80,
            "eol_soh_threshold": 0.60,
            "calendar_fade_per_year": 0.0,
            "annual_discharged_kwh": 0.0,
            "annual_revenue_eur": 1000.0,
            "acquisition_cost_eur_per_kwh": 0.0,
            "repurposing_bos_cost_eur_per_kwh": 0.0,
            "annual_om_cost_eur_per_kwh": 0.0,
        }
    )
    assert zero_fade["rul_years"] == pytest.approx(15.0)
    assert zero_fade["simple_payback_years"] == 0.0
    assert zero_fade["discounted_payback_years"] == 0.0

    # Salvage-triggered payback at EOL
    salvage_pb = evaluate_second_life_economics(
        {
            "nominal_capacity_kwh": 100.0,
            "initial_soh": 0.80,
            "eol_soh_threshold": 0.60,
            "calendar_fade_per_year": 0.05,
            "annual_discharged_kwh": 10_000.0,
            "annual_revenue_eur": 2_000.0,
            "acquisition_cost_eur_per_kwh": 20.0,
            "repurposing_bos_cost_eur_per_kwh": 80.0,
            "annual_om_cost_eur_per_kwh": 0.0,
            "discount_rate": 0.0,
            "recycling_recovery_value_eur_per_kwh": 40.0,
            "decommissioning_cost_eur_per_kwh": 0.0,
        }
    )
    assert salvage_pb["simple_payback_years"] == pytest.approx(
        salvage_pb["effective_lifetime_years"]
    )
    assert salvage_pb["discounted_payback_years"] == pytest.approx(
        salvage_pb["effective_lifetime_years"]
    )

    with pytest.raises(ValueError):
        evaluate_second_life_economics(
            {
                "nominal_capacity_kwh": 100.0,
                "initial_soh": 0.60,
                "eol_soh_threshold": 0.60,
                "annual_discharged_kwh": 1000.0,
                "annual_revenue_eur": 100.0,
            }
        )


# ---------------------------------------------------------------------------
# Component 5: Integrated End-to-End Pipeline
# ---------------------------------------------------------------------------
def test_integrated_second_life_bess_pipeline_end_to_end() -> None:
    modules = [
        {
            "module_id": f"m_{i}",
            "nominal_capacity_kwh": 15.0,
            "soh": 0.88 if i % 2 == 0 else 0.68,
            "internal_resistance_ohm": 0.012 if i % 2 == 0 else 0.030,
            "nominal_voltage_v": 48.0,
        }
        for i in range(12)
    ]
    prices = [0.05] * 8 + [0.28] * 8 + [0.02] * 8
    load = [20.0] * 24

    out = analyze_second_life_bess_racks(
        {
            "binning": {
                "modules": modules,
                "modules_per_string": 4,
                "min_soh_threshold": 0.60,
                "reference_crate": 0.5,
            },
            "dispatch": {
                "buy_prices_eur_per_kwh": prices,
                "load_kw": load,
                "dt_hours": 1.0,
                "soc_min": 0.10,
                "soc_max": 0.90,
                "initial_soc": 0.50,
                "terminal_soc_target": 0.50,
                "self_discharge_gamma": 0.001,
                "degradation_cost_eur_per_kwh": 0.02,
            },
            "economics": {
                "discount_rate": 0.06,
                "carbon_price_eur_per_tco2": 80.0,
            },
        }
    )

    assert out["summary"]["num_racks"] == 3
    assert out["summary"]["unlocked_capacity_kwh"] > 0.0
    assert out["summary"]["dispatch_cost_savings_eur"] > 0.0
    assert out["rack_sharing"]["total_ohmic_loss_savings_kwh"] >= 0.0
    assert out["rack_sharing"]["max_kkt_residual"] < 1e-12
    assert out["economics"]["net_avoided_carbon_kg_co2e"] > 0.0

    # Raises cleanly if no strings can be assembled
    with pytest.raises(ValueError, match="No valid series strings"):
        analyze_second_life_bess_racks(
            {
                "binning": {
                    "modules": modules[:2],
                    "modules_per_string": 4,
                },
                "dispatch": {"buy_prices_eur_per_kwh": [0.10]},
            }
        )


def test_negative_prices_dp_discharges_early_to_absorb_deeper_negative_price() -> None:
    """Regression (#335-1): nonconvex negative-price steps are solved exactly.

    The pack starts full at a mildly negative price. Discharging 45 kWh into the
    -0.01 step frees room to charge 50 kW at -0.10, which beats idling; the old
    charge-only preference stayed idle (cost 0.0).
    """
    params: dict[str, Any] = {
        "usable_capacity_kwh": 100.0,
        "max_charge_kw": 50.0,
        "max_discharge_kw": 50.0,
        "buy_prices_eur_per_kwh": [-0.01, -0.10],
        "dt_hours": 1.0,
        "soc_min": 0.1,
        "soc_max": 0.9,
        "initial_soc": 0.9,
        "charge_efficiency": 0.95,
        "discharge_efficiency": 0.95,
        "self_discharge_gamma": 0.0,
        "degradation_cost_eur_per_kwh": 0.0,
    }
    ok_milp, milp_obj = _solve_dispatch_highs_milp_no_simul(params)
    assert ok_milp
    res = optimize_second_life_dispatch(params)
    # Discharge 45.125 kW (47.5 kWh out of the pack) at -0.01, charge 50 kW at -0.10.
    assert res["flexible_cost_eur"] == pytest.approx(-4.54875, abs=1e-9)
    assert res["flexible_cost_eur"] == pytest.approx(milp_obj, abs=1e-6)
    assert res["dp_objective_eur"] == pytest.approx(res["flexible_cost_eur"], abs=1e-9)
    assert res["simultaneous_charge_discharge_steps"] == 0


def test_negative_prices_dp_never_worse_than_no_simul_milp_fuzz() -> None:
    """Regression (#335-1): DP cost <= HiGHS MILP (no simultaneous charge/discharge).

    With degradation 0 every negative price makes the step cost nonconvex. The
    MILP stops at its default relative gap, so the DP may be slightly below it,
    never above.
    """
    rng = random.Random(33501)
    checked = 0
    for _ in range(120):
        n = rng.randint(2, 12)
        params: dict[str, Any] = {
            "usable_capacity_kwh": 100.0,
            "max_charge_kw": rng.choice([20.0, 40.0, 60.0]),
            "max_discharge_kw": rng.choice([20.0, 40.0, 60.0]),
            "buy_prices_eur_per_kwh": [
                round(rng.uniform(-0.8, 0.3), 3) for _ in range(n)
            ],
            "load_kw": [round(rng.uniform(-30.0, 40.0), 2) for _ in range(n)],
            "dt_hours": 1.0,
            "soc_min": 0.1,
            "soc_max": 0.9,
            "initial_soc": round(rng.uniform(0.1, 0.9), 3),
            "degradation_cost_eur_per_kwh": rng.choice([0.0, 0.0, 0.03]),
            "self_discharge_gamma": rng.choice([0.0, 0.001, 0.05]),
            "feeder_import_cap_kw": rng.choice([None, 60.0]),
            "feeder_export_cap_kw": rng.choice([None, 50.0]),
        }
        if rng.random() < 0.3:
            params["terminal_soc_target"] = round(rng.uniform(0.2, 0.8), 3)
        try:
            res = optimize_second_life_dispatch(params)
        except ValueError:
            continue
        ok_milp, milp_obj = _solve_dispatch_highs_milp_no_simul(params)
        if not ok_milp:
            continue
        checked += 1
        assert res["simultaneous_charge_discharge_steps"] == 0
        assert res["flexible_cost_eur"] <= milp_obj + 1e-6, params
    assert checked >= 100


def test_screening_rejects_modules_at_eol_floor_and_pipeline_uses_same_floor() -> None:
    """Regression (#335-2): screening and economics share one SOH floor.

    A module at exactly the floor has no service life left before EOL, so it is
    rejected instead of passing screening and crashing the economics stage.
    """
    at_floor = [
        {
            "module_id": f"m{i}",
            "nominal_capacity_kwh": 15.0,
            "soh": 0.60,
            "internal_resistance_ohm": 0.02,
            "nominal_voltage_v": 48.0,
        }
        for i in range(8)
    ]
    screened = synthesize_second_life_racks(
        {"modules": at_floor, "modules_per_string": 4}
    )
    assert screened["rejected_module_count"] == 8
    assert screened["num_strings"] == 0

    dispatch = {
        "buy_prices_eur_per_kwh": [0.05] * 8 + [0.28] * 8 + [0.02] * 8,
        "load_kw": [20.0] * 24,
        "dt_hours": 1.0,
    }
    with pytest.raises(ValueError, match="No valid series strings"):
        analyze_second_life_bess_racks(
            {
                "binning": {"modules": at_floor, "modules_per_string": 4},
                "dispatch": dispatch,
            }
        )

    # A lower screening floor carries into economics: SOH 0.55 modules have
    # 0.05 of SOH budget left above a 0.50 EOL instead of failing a 0.60 default.
    lower_floor = [{**m, "soh": 0.55} for m in at_floor]
    out = analyze_second_life_bess_racks(
        {
            "binning": {
                "modules": lower_floor,
                "modules_per_string": 4,
                "min_soh_threshold": 0.50,
            },
            "dispatch": dispatch,
        }
    )
    assert out["economics"]["eol_soh_threshold"] == pytest.approx(0.50)
    assert out["economics"]["initial_soh"] == pytest.approx(0.55)
    assert out["economics"]["rul_years"] > 0.0


def test_pipeline_naive_rack_socs_follow_naive_trajectory() -> None:
    """Regression (#335-3): naive split is simulated from its own SoC state."""
    modules = [
        {
            "module_id": f"m_{i}",
            "nominal_capacity_kwh": 15.0,
            "soh": 0.88 if i % 2 == 0 else 0.68,
            "internal_resistance_ohm": 0.012 if i % 2 == 0 else 0.030,
            "nominal_voltage_v": 48.0,
        }
        for i in range(12)
    ]
    out = analyze_second_life_bess_racks(
        {
            "binning": {"modules": modules, "modules_per_string": 4},
            "dispatch": {
                "buy_prices_eur_per_kwh": [0.05] * 8 + [0.28] * 8 + [0.02] * 8,
                "load_kw": [20.0] * 24,
                "dt_hours": 1.0,
                "initial_soc": 0.50,
                "terminal_soc_target": 0.50,
                "self_discharge_gamma": 0.001,
                "degradation_cost_eur_per_kwh": 0.02,
            },
        }
    )
    racks = out["binning"]["racks"]
    disp = out["dispatch"]
    alpha = 1.0 - disp["self_discharge_gamma"]
    socs = [0.5] * len(racks)
    naive_losses: list[float] = []
    for t in range(disp["n_steps"]):
        step = allocate_parallel_rack_power(
            {
                "racks": [
                    {
                        "rack_id": r["rack_id"],
                        "usable_capacity_kwh": r["usable_capacity_kwh"],
                        "soc": socs[i] * alpha,
                        "soc_min": 0.1,
                        "soc_max": 0.9,
                        "effective_resistance_ohm": r["effective_resistance_ohm"],
                        "nominal_voltage_v": r["nominal_voltage_v"],
                        "max_charge_kw": r["max_charge_kw"],
                        "max_discharge_kw": r["max_discharge_kw"],
                        "charge_efficiency": 0.95,
                        "discharge_efficiency": 0.95,
                    }
                    for i, r in enumerate(racks)
                ],
                "requested_power_kw": disp["schedule"]["discharge_kw"][t]
                - disp["schedule"]["charge_kw"][t],
                "dt_hours": 1.0,
                "allow_curtailment": True,
            }
        )
        naive_losses.append(step["naive_ohmic_loss_kwh"])
        socs = [a["naive_next_soc"] for a in step["allocations"]]

    sharing = out["rack_sharing"]
    assert sharing["final_naive_rack_socs"] == pytest.approx(socs, abs=1e-12)
    assert sharing["total_naive_ohmic_loss_kwh"] == pytest.approx(
        math.fsum(naive_losses), abs=1e-12
    )
    # Equal-power sharing drifts the racks apart differently than KKT sharing.
    assert sharing["final_naive_rack_socs"] != pytest.approx(
        sharing["final_optimal_rack_socs"], abs=1e-3
    )


def test_binning_with_mixed_module_voltages_never_loses_capacity() -> None:
    """Regression (#335-4): string energy is min(Ah) * sum(V), not Ah alone."""

    def _mod(mid: str, ah: float, volts: float, soh: float) -> dict[str, Any]:
        return {
            "module_id": mid,
            "nominal_capacity_kwh": ah * volts / 1000.0 / soh,
            "soh": soh,
            "internal_resistance_ohm": 0.02,
            "nominal_voltage_v": volts,
        }

    # Two module families (51.8 V and 44.4 V). Ah-only sorting pairs A+B and
    # C+D: 59*96.2 + 40*96.2 Wh = 9.5238 kWh. Pairing within each voltage
    # class gives 58*103.6 + 40*88.8 Wh = 9.5608 kWh, the best of all pairings.
    mods = [
        _mod("A", 60.0, 51.8, 0.80),
        _mod("C", 58.0, 51.8, 0.78),
        _mod("B", 59.0, 44.4, 0.80),
        _mod("D", 40.0, 44.4, 0.65),
    ]
    res = synthesize_second_life_racks({"modules": mods, "modules_per_string": 2})
    assert res["binned_usable_capacity_kwh"] == pytest.approx(9.5608, abs=1e-9)
    assert res["unlocked_capacity_kwh"] >= 0.0
    assert res["capacity_gain_pct"] >= 0.0

    rng = random.Random(33504)
    for _ in range(200):
        n = rng.randint(2, 12)
        pool = [
            _mod(
                f"m{i}",
                rng.uniform(30.0, 70.0),
                rng.choice([44.4, 51.8, 58.4]),
                rng.uniform(0.65, 0.95),
            )
            for i in range(n)
        ]
        fuzz = synthesize_second_life_racks(
            {"modules": pool, "modules_per_string": rng.randint(1, 4)}
        )
        assert fuzz["unlocked_capacity_kwh"] >= -1e-9


@pytest.mark.parametrize(
    ("nominals", "soh"),
    [([15.0] * 6 + [7.5] * 2, 0.70), ([15.0] * 7 + [10.0], 0.68)],
)
def test_pipeline_entry_soh_is_module_soh_not_bottleneck_ratio(
    nominals: list[float], soh: float
) -> None:
    """Regression (#335-5): mixed module sizes must not push entry SOH below EOL.

    Every module is at ``soh`` > 0.60 floor, but mixing 15 kWh with smaller
    modules in a series string strands capacity, so usable/nominal falls to
    <= 0.60 and the old pipeline raised in economics.
    """
    modules = [
        {
            "module_id": f"m{i}",
            "nominal_capacity_kwh": q,
            "soh": soh,
            "internal_resistance_ohm": 0.02,
            "nominal_voltage_v": 48.0,
        }
        for i, q in enumerate(nominals)
    ]
    dispatch = {
        "buy_prices_eur_per_kwh": [0.05] * 8 + [0.28] * 8 + [0.02] * 8,
        "load_kw": [20.0] * 24,
        "dt_hours": 1.0,
    }
    out = analyze_second_life_bess_racks(
        {"binning": {"modules": modules, "modules_per_string": 4}, "dispatch": dispatch}
    )
    binned = out["binning"]
    assert binned["binned_usable_capacity_kwh"] / math.fsum(nominals) <= 0.60
    assert out["economics"]["viable"] is True
    assert out["economics"]["initial_soh"] == pytest.approx(soh, abs=1e-12)
    assert out["economics"]["rul_years"] > 0.0

    # An EOL floor above the entry SOH is a no-go result, not an exception.
    no_go = analyze_second_life_bess_racks(
        {
            "binning": {"modules": modules, "modules_per_string": 4},
            "dispatch": dispatch,
            "economics": {"eol_soh_threshold": soh},
        }
    )
    assert no_go["economics"]["viable"] is False
    assert no_go["summary"]["rul_years"] == 0.0
    assert no_go["summary"]["npv_eur"] is None
    assert no_go["summary"]["lcos_eur_per_kwh"] is None
