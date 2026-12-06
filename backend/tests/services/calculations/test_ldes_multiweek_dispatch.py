"""Comprehensive tests for LDES multi-week arbitrage & Dunkelflaute dispatch."""

from __future__ import annotations

import ast
import copy
import math
import pathlib
import random
from typing import Any

import pytest
from scipy.integrate import quad  # type: ignore[import-untyped]
from scipy.optimize import linprog  # type: ignore[import-untyped]
from scipy.sparse import csc_matrix  # type: ignore[import-untyped]

from app.services.calculations import ldes_multiweek_dispatch as ldes
from app.services.calculations.ldes_multiweek_dispatch import (
    AIR_GAS_CONSTANT_J_PER_KG_K,
    JOULES_PER_KWH,
    PASCALS_PER_BAR,
    acaes_air_mass_kg,
    acaes_cavern_exergy_kwh,
    acaes_pressure_from_exergy_kwh,
    calculate_ldes_multiweek_dispatch,
    evaluate_ldes_physics,
    phs_head_m,
    phs_potential_energy_kwh,
    phs_volume_from_energy_kwh,
)

# ---------------------------------------------------------------------------
# Independent SciPy HiGHS LP Oracle
# ---------------------------------------------------------------------------


def _solve_lp_oracle(
    *,
    prices: list[float],
    dt_hours: float,
    e_min: float,
    e_max: float,
    e_init: float,
    p_chg: float,
    p_dis: float,
    eta_c: float,
    eta_d: float,
    self_discharge_rate_per_h: float,
    vom_eur_per_kwh: float,
    enforce_terminal_soc: bool,
    net_load_mw: list[float] | None = None,
    grid_import_limit_mw: float | None = None,
    voll_eur_per_mwh: float = 3000.0,
    inflow_mwh: list[float] | None = None,
) -> float:
    """Build and solve the exact linear program via SciPy HiGHS.

    Variables per step t in 0..T-1:
      - c_t in [0, p_chg]
      - d_t in [0, p_dis]
      - s_t in [e_min, e_max]  (with s_{T-1} == e_init if enforce_terminal_soc)
      - u_t >= 0               (unserved load MW, present if grid_import_limit_mw is set)
      - sp_t in [0, q_t]       (spilled inflow MWh, present if inflow_mwh is set)
    """
    n_steps = len(prices)
    gamma = (1.0 - self_discharge_rate_per_h) ** dt_hours
    vom_mwh = vom_eur_per_kwh * 1000.0
    has_cap = grid_import_limit_mw is not None and net_load_mw is not None
    has_inflow = inflow_mwh is not None

    # Layout: [c_0..c_{T-1}, d_0..d_{T-1}, s_0..s_{T-1}, (u_0..u_{T-1}), (sp_0..sp_{T-1})]
    off_c = 0
    off_d = n_steps
    off_s = 2 * n_steps
    next_off = 3 * n_steps
    off_u = next_off if has_cap else -1
    if has_cap:
        next_off += n_steps
    off_sp = next_off if has_inflow else -1
    if has_inflow:
        next_off += n_steps
    n_vars = next_off

    c_obj = [0.0] * n_vars
    bounds: list[tuple[float | None, float | None]] = [(0.0, None)] * n_vars
    const_terms: list[float] = []

    for t in range(n_steps):
        p_t = prices[t]
        l_t = net_load_mw[t] if net_load_mw is not None else 0.0
        const_terms.append(p_t * l_t * dt_hours)

        c_obj[off_c + t] = p_t * dt_hours
        c_obj[off_d + t] = (vom_mwh - p_t) * dt_hours
        bounds[off_c + t] = (0.0, p_chg)
        bounds[off_d + t] = (0.0, p_dis)

        if enforce_terminal_soc and t == n_steps - 1:
            bounds[off_s + t] = (e_init, e_init)
        else:
            bounds[off_s + t] = (e_min, e_max)

        if has_cap:
            c_obj[off_u + t] = (voll_eur_per_mwh - p_t) * dt_hours
            bounds[off_u + t] = (0.0, None)
        if has_inflow and inflow_mwh is not None:
            c_obj[off_sp + t] = 0.0
            bounds[off_sp + t] = (0.0, inflow_mwh[t])

    # Equality constraints: s_t - gamma * s_{t-1} - eta_c*dt*c_t + (dt/eta_d)*d_t + sp_t = q_t (+ gamma*e_init at t=0)
    eq_rows: list[int] = []
    eq_cols: list[int] = []
    eq_vals: list[float] = []
    b_eq = [0.0] * n_steps

    for t in range(n_steps):
        eq_rows.append(t)
        eq_cols.append(off_s + t)
        eq_vals.append(1.0)

        if t > 0:
            eq_rows.append(t)
            eq_cols.append(off_s + t - 1)
            eq_vals.append(-gamma)

        eq_rows.append(t)
        eq_cols.append(off_c + t)
        eq_vals.append(-eta_c * dt_hours)

        eq_rows.append(t)
        eq_cols.append(off_d + t)
        eq_vals.append(dt_hours / eta_d)

        if has_inflow:
            eq_rows.append(t)
            eq_cols.append(off_sp + t)
            eq_vals.append(1.0)

        q_t = inflow_mwh[t] if inflow_mwh is not None else 0.0
        b_eq[t] = q_t + (gamma * e_init if t == 0 else 0.0)

    a_eq = csc_matrix((eq_vals, (eq_rows, eq_cols)), shape=(n_steps, n_vars))

    # Inequality constraints (if grid_import_limit_mw): c_t - d_t - u_t <= grid_limit - net_load[t]
    a_ub: csc_matrix | None = None
    b_ub: list[float] | None = None
    if has_cap and grid_import_limit_mw is not None and net_load_mw is not None:
        ub_rows: list[int] = []
        ub_cols: list[int] = []
        ub_vals: list[float] = []
        b_ub = [0.0] * n_steps
        for t in range(n_steps):
            ub_rows.extend((t, t, t))
            ub_cols.extend((off_c + t, off_d + t, off_u + t))
            ub_vals.extend((1.0, -1.0, -1.0))
            b_ub[t] = grid_import_limit_mw - net_load_mw[t]
        a_ub = csc_matrix((ub_vals, (ub_rows, ub_cols)), shape=(n_steps, n_vars))

    res = linprog(
        c=c_obj,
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
    return float(res.fun) + math.fsum(const_terms)


def _quad_integrate(fn: Any, a: float, b: float) -> float:
    """Adaptive Gauss-Kronrod quadrature (handles integrable power-law singularities)."""
    val, _err = quad(fn, a, b, epsabs=1e-12, epsrel=1e-12, limit=200)
    return float(val)


# ---------------------------------------------------------------------------
# 1. Static Purity & Zero Bare sum() Checks
# ---------------------------------------------------------------------------


def test_module_stdlib_only_and_zero_bare_sum() -> None:
    """Module uses strictly allowed stdlib imports and zero bare sum() calls."""
    mod_path = pathlib.Path(ldes.__file__)
    tree = ast.parse(mod_path.read_text(encoding="utf-8"))
    allowed = {
        "__future__",
        "heapq",
        "math",
        "dataclasses",
        "collections.abc",
        "typing",
    }
    imported: set[str] = set()
    bare_sum_lines: list[int] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            imported.add(node.module)
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id == "sum":
                bare_sum_lines.append(node.lineno)

    assert imported <= allowed, f"Unexpected imports: {imported - allowed}"
    assert not bare_sum_lines, f"Bare sum() found on lines: {bare_sum_lines}"


# ---------------------------------------------------------------------------
# 2. PHS Variable-Head Analytical Physics & Inversion
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("beta", [0.33, 0.5, 1.0, 1.75, 2.5])
def test_phs_energy_integral_matches_quadrature_and_inverse_roundtrip(
    beta: float,
) -> None:
    """Exact analytical E(V) matches numerical quadrature and V(E(V)) round-trips < 1e-12."""
    v_max = 5_000_000.0
    h_min = 180.0
    h_max = 310.0
    rho = 1000.0
    g = 9.80665

    e_max = phs_potential_energy_kwh(v_max, v_max, h_min, h_max, beta, rho, g)
    assert e_max > 0.0

    for frac in (0.0, 0.05, 0.25, 0.5, 0.78, 1.0):
        v = frac * v_max
        e_ana = phs_potential_energy_kwh(v, v_max, h_min, h_max, beta, rho, g)
        if v > 0.0:
            e_quad = (
                rho
                * g
                / JOULES_PER_KWH
                * _quad_integrate(
                    lambda x: phs_head_m(x, v_max, h_min, h_max, beta),
                    0.0,
                    v,
                )
            )
            assert abs(e_ana - e_quad) / max(1.0, e_ana) < 1e-11

        v_inv = phs_volume_from_energy_kwh(e_ana, v_max, h_min, h_max, beta, rho, g)
        assert abs(v_inv - v) / v_max < 1e-12
        e_round = phs_potential_energy_kwh(v_inv, v_max, h_min, h_max, beta, rho, g)
        assert abs(e_round - e_ana) / max(1.0, e_max) < 1e-12


def test_phs_constant_head_and_physics_evaluation() -> None:
    """Constant-head PHS (H_min == H_max) matches exact linear formula and aliases."""
    params: dict[str, Any] = {
        "technology": "pumped_hydro",
        "volume_max_m3": 2_000_000.0,
        "head_min_m": 250.0,
        "head_max_m": 250.0,
        "eta_pump": 0.87,
        "eta_turbine": 0.91,
        "p_charge_max_mw": 100.0,
        "p_discharge_max_mw": 100.0,
        "volume_initial_m3": 1_000_000.0,
        "inflow_m3_per_h": [1000.0, 2000.0, 3000.0],
    }
    res = evaluate_ldes_physics(params)
    assert res["technology"] == "phs"
    expected_kwh = (1000.0 * 9.80665 * 250.0 * 2_000_000.0) / JOULES_PER_KWH
    assert abs(res["energy_capacity_kwh"] - expected_kwh) < 1e-9
    assert abs(res["initial_soc_fraction"] - 0.5) < 1e-12
    assert abs(res["head_initial_m"] - 250.0) < 1e-12
    assert abs(res["round_trip_efficiency"] - (0.87 * 0.91)) < 1e-12
    assert abs(res["inflow_m3_per_h_mean"] - 2000.0) < 1e-12

    # Constant-head inverse closed form
    v_back = phs_volume_from_energy_kwh(expected_kwh * 0.4, 2_000_000.0, 250.0, 250.0)
    assert abs(v_back - 800_000.0) < 1e-9

    # Initial energy specification path
    res2 = evaluate_ldes_physics(
        {
            "technology": "phs",
            "volume_max_m3": 2_000_000.0,
            "head_min_m": 200.0,
            "head_max_m": 280.0,
            "p_charge_max_mw": 100.0,
            "p_discharge_max_mw": 100.0,
            "initial_energy_mwh": 500.0,
        }
    )
    assert abs(res2["initial_energy_mwh"] - 500.0) < 1e-12


# ---------------------------------------------------------------------------
# 3. A-CAES Cavern Pressure-Exergy Thermodynamics & Inversion
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("poly_n", [1.0, 1.0 + 1e-8, 1.05, 1.2, 1.4])
def test_acaes_exergy_quadrature_continuity_and_inverse_roundtrip(
    poly_n: float,
) -> None:
    """A-CAES isothermal/polytropic exergy matches integral definition and inverts < 1e-12."""
    vol = 300_000.0
    p_amb = 1.01325
    p_min = 45.0
    p_max = 75.0

    e_max = acaes_cavern_exergy_kwh(p_max, p_min, vol, p_amb, poly_n)
    assert e_max > 0.0

    # Independent quadrature of specific compression work * dm = V * (w(p) / (R*T)) dp
    def integrand_j_per_bar(p_bar: float) -> float:
        ratio = p_bar / p_amb
        if abs(poly_n - 1.0) < 1e-7:
            return vol * PASCALS_PER_BAR * math.log(ratio)
        return (
            vol
            * PASCALS_PER_BAR
            * (poly_n / (poly_n - 1.0))
            * (math.pow(ratio, (poly_n - 1.0) / poly_n) - 1.0)
        )

    for frac in (0.0, 0.2, 0.5, 0.85, 1.0):
        p = p_min + frac * (p_max - p_min)
        e_ana = acaes_cavern_exergy_kwh(p, p_min, vol, p_amb, poly_n)
        if p > p_min:
            e_quad = _quad_integrate(integrand_j_per_bar, p_min, p) / JOULES_PER_KWH
            assert abs(e_ana - e_quad) / max(1.0, e_ana) < 1e-11

        p_inv = acaes_pressure_from_exergy_kwh(e_ana, p_min, p_max, vol, p_amb, poly_n)
        assert abs(p_inv - p) / p_max < 1e-12
        e_round = acaes_cavern_exergy_kwh(p_inv, p_min, vol, p_amb, poly_n)
        assert abs(e_round - e_ana) / max(1.0, e_max) < 1e-12


def test_acaes_polytropic_approaches_isothermal_and_tes_rte() -> None:
    """Polytropic exergy converges smoothly to isothermal as n -> 1+ and TES scales RTE."""
    vol = 250_000.0
    e_iso = acaes_cavern_exergy_kwh(70.0, 40.0, vol, 1.01325, 1.0)
    e_near = acaes_cavern_exergy_kwh(70.0, 40.0, vol, 1.01325, 1.0001)
    assert abs(e_near - e_iso) / e_iso < 5e-4

    # Polytropic work (n > 1) strictly exceeds isothermal work (n = 1)
    e_adia = acaes_cavern_exergy_kwh(70.0, 40.0, vol, 1.01325, 1.4)
    assert e_adia > e_iso

    phys = evaluate_ldes_physics(
        {
            "technology": "caes",
            "cavern_volume_m3": vol,
            "p_min_bar": 40.0,
            "p_max_bar": 70.0,
            "p_initial_bar": 55.0,
            "t_cavern_k": 315.0,
            "eta_compressor": 0.86,
            "eta_expander": 0.84,
            "eta_tes": 0.92,
            "p_charge_max_mw": 100.0,
            "p_discharge_max_mw": 100.0,
        }
    )
    assert phys["technology"] == "acaes"
    assert abs(phys["round_trip_efficiency"] - (0.86 * 0.84 * 0.92)) < 1e-12
    expected_m_diff = (30.0 * PASCALS_PER_BAR * vol) / (
        AIR_GAS_CONSTANT_J_PER_KG_K * 315.0
    )
    assert abs(phys["working_air_mass_kg"] - expected_m_diff) < 1e-6
    assert abs(acaes_air_mass_kg(55.0, vol, 315.0) - phys["air_mass_initial_kg"]) < 1e-6

    # Initial energy specification path
    phys2 = evaluate_ldes_physics(
        {
            "technology": "acaes",
            "cavern_volume_m3": vol,
            "p_min_bar": 40.0,
            "p_max_bar": 70.0,
            "p_charge_max_mw": 100.0,
            "p_discharge_max_mw": 100.0,
            "initial_energy_mwh": phys["energy_capacity_mwh"] * 0.3,
        }
    )
    assert abs(phys2["initial_soc_fraction"] - 0.3) < 1e-12


# ---------------------------------------------------------------------------
# 4. Flow / Gravity Decoupled Scaling, CAPEX & LCOS
# ---------------------------------------------------------------------------


def test_flow_gravity_capex_decomposition_and_lcos() -> None:
    """Flow/Gravity decoupled CAPEX, zero-discount CRF, and zero-cycle LCOS None."""
    phys = evaluate_ldes_physics(
        {
            "technology": "flow",
            "p_charge_max_mw": 50.0,
            "p_discharge_max_mw": 50.0,
            "duration_h": 100.0,
            "eta_charge": 0.82,
            "eta_discharge": 0.80,
            "standby_loss_kw": 250.0,
            "capex_power_eur_per_kw": 800.0,
            "capex_energy_eur_per_kwh": 90.0,
            "fixed_om_eur_per_kw_yr": 10.0,
            "vom_eur_per_kwh": 0.002,
            "discount_rate": 0.0,
            "lifetime_years": 25,
            "assumed_annual_cycles": 50.0,
            "assumed_charging_price_eur_per_mwh": 30.0,
        }
    )
    assert phys["energy_capacity_mwh"] == 5000.0
    assert phys["capex_power_eur"] == 50_000.0 * 800.0
    assert phys["capex_energy_eur"] == 5_000_000.0 * 90.0
    assert phys["capex_total_eur"] == phys["capex_power_eur"] + phys["capex_energy_eur"]
    assert abs(phys["capital_recovery_factor"] - 0.04) < 1e-12
    assert phys["indicative_lcos_eur_per_mwh"] is not None
    assert (
        phys["indicative_lcos_eur_per_mwh"]
        > phys["indicative_lcos_ex_charging_eur_per_mwh"]
    )

    # Zero annual cycles -> indicative LCOS is None (never NaN/Inf)
    phys_zero = evaluate_ldes_physics(
        {
            "technology": "gravity",
            "p_charge_max_mw": 20.0,
            "p_discharge_max_mw": 20.0,
            "energy_capacity_mwh": 400.0,
            "duration_h": 20.0,
            "initial_energy_mwh": 100.0,
            "assumed_annual_cycles": 0.0,
        }
    )
    assert phys_zero["indicative_lcos_eur_per_mwh"] is None
    assert phys_zero["indicative_lcos_ex_charging_eur_per_mwh"] is None
    assert abs(phys_zero["initial_soc_fraction"] - 0.25) < 1e-12


# ---------------------------------------------------------------------------
# 5. Exact Optimality vs SciPy HiGHS LP Oracle (60 Randomized Multi-Week Trials!)
# ---------------------------------------------------------------------------


def test_exact_optimality_vs_scipy_highs_lp_oracle_60_trials() -> None:
    """Confirm < 1e-9 EUR optimality gap vs independent HiGHS LP across 60 trials."""
    rng = random.Random(20260274)
    max_abs_gap = 0.0
    max_rel_gap = 0.0

    for trial in range(60):
        n_steps = rng.choice([24, 72, 168, 336])
        dt_hours = rng.choice([0.25, 0.5, 1.0])
        enforce_terminal = trial % 2 == 0
        use_scarcity = trial % 3 == 0
        use_inflow = trial % 5 == 0
        use_flat_ties = trial % 7 == 0
        use_neg_prices = trial % 4 != 0

        # Build diverse price signal (negative, multi-week swings, spikes, flat ties)
        prices: list[float] = []
        for t in range(n_steps):
            if use_flat_ties:
                p = float(rng.choice([-40.0, 0.0, 50.0, 50.0, 120.0]))
            else:
                diurnal = 35.0 * math.sin(2.0 * math.pi * t * dt_hours / 24.0)
                weekly = 45.0 * math.cos(2.0 * math.pi * t * dt_hours / 168.0)
                noise = rng.uniform(-60.0 if use_neg_prices else -10.0, 90.0)
                p = 55.0 + diurnal + weekly + noise
            prices.append(p)

        p_chg = rng.uniform(15.0, 80.0)
        p_dis = rng.uniform(15.0, 80.0)
        duration = rng.uniform(8.0, 48.0)
        e_cap = p_dis * duration
        eta_c = rng.uniform(0.75, 0.98)
        eta_d = rng.uniform(0.75, 0.98)
        min_soc_frac = rng.choice([0.0, 0.05, 0.1])
        max_soc_frac = rng.choice([0.9, 0.95, 1.0])
        init_soc_frac = rng.uniform(min_soc_frac, max_soc_frac)
        vom_kwh = rng.choice([0.0, 0.002, 0.015])

        # Choose self-discharge feasible for terminal SoC
        if enforce_terminal:
            sd_rate = rng.choice([0.0, 0.0, 5e-5, 5e-4, 2e-3])
        else:
            sd_rate = rng.choice([0.0, 1e-4, 2e-3, 0.015])

        net_load: list[float] | None = None
        grid_limit: float | None = None
        voll = 3000.0
        if use_scarcity:
            grid_limit = rng.uniform(40.0, 100.0)
            net_load = []
            for t in range(n_steps):
                # Inject multi-step Dunkelflaute shortfall windows
                if (t % 48) in range(10, 22):
                    net_load.append(grid_limit + rng.uniform(5.0, p_dis * 1.3))
                else:
                    net_load.append(rng.uniform(-20.0, grid_limit * 0.95))
            voll = max(2500.0, max(prices) + 500.0)

        params: dict[str, Any]
        inflow_mwh_oracle: list[float] | None = None
        if use_inflow:
            # Constant-head PHS so inflow MWh conversion is exact for LP oracle
            h_const = 250.0
            v_max = (e_cap * 1000.0 * JOULES_PER_KWH) / (1000.0 * 9.80665 * h_const)
            inflow_m3_h = [rng.uniform(0.0, 4000.0) for _ in range(n_steps)]
            m3_to_mwh = (1000.0 * 9.80665 * h_const * dt_hours) / 3_600_000_000.0
            inflow_mwh_oracle = [q * m3_to_mwh for q in inflow_m3_h]
            params = {
                "technology": "phs",
                "volume_max_m3": v_max,
                "head_min_m": h_const,
                "head_max_m": h_const,
                "eta_pump": eta_c,
                "eta_turbine": eta_d,
                "p_charge_max_mw": p_chg,
                "p_discharge_max_mw": p_dis,
                "evaporation_seepage_rate_per_h": sd_rate,
                "inflow_m3_per_h": inflow_m3_h,
                "initial_soc_fraction": init_soc_frac,
                "min_soc_fraction": min_soc_frac,
                "max_soc_fraction": max_soc_frac,
                "vom_eur_per_kwh": vom_kwh,
                "prices_eur_per_mwh": prices,
                "dt_hours": dt_hours,
                "enforce_terminal_soc": enforce_terminal,
                "net_load_mw": net_load,
                "grid_import_limit_mw": grid_limit,
                "voll_eur_per_mwh": voll,
                "compare_4h_bess": False,
            }
        else:
            params = {
                "technology": "flow",
                "energy_capacity_mwh": e_cap,
                "eta_charge": eta_c,
                "eta_discharge": eta_d,
                "p_charge_max_mw": p_chg,
                "p_discharge_max_mw": p_dis,
                "self_discharge_rate_per_h": sd_rate,
                "initial_soc_fraction": init_soc_frac,
                "min_soc_fraction": min_soc_frac,
                "max_soc_fraction": max_soc_frac,
                "vom_eur_per_kwh": vom_kwh,
                "prices_eur_per_mwh": prices,
                "dt_hours": dt_hours,
                "enforce_terminal_soc": enforce_terminal,
                "net_load_mw": net_load,
                "grid_import_limit_mw": grid_limit,
                "voll_eur_per_mwh": voll,
                "compare_4h_bess": False,
            }

        res = calculate_ldes_multiweek_dispatch(params)
        lp_opt = _solve_lp_oracle(
            prices=prices,
            dt_hours=dt_hours,
            e_min=min_soc_frac * e_cap,
            e_max=max_soc_frac * e_cap,
            e_init=init_soc_frac * e_cap,
            p_chg=p_chg,
            p_dis=p_dis,
            eta_c=eta_c,
            eta_d=eta_d,
            self_discharge_rate_per_h=sd_rate,
            vom_eur_per_kwh=vom_kwh,
            enforce_terminal_soc=enforce_terminal,
            net_load_mw=net_load,
            grid_import_limit_mw=grid_limit,
            voll_eur_per_mwh=voll,
            inflow_mwh=inflow_mwh_oracle,
        )

        gap = abs(res["ldes_dispatch_cost_eur"] - lp_opt)
        rel_gap = gap / max(1.0, abs(lp_opt))
        max_abs_gap = max(max_abs_gap, gap)
        max_rel_gap = max(max_rel_gap, rel_gap)

        assert gap < 1e-9, (
            f"Trial {trial} gap {gap:.3e} EUR (dp={res['ldes_dispatch_cost_eur']}, lp={lp_opt})"
        )
        assert res["max_step_energy_balance_error_mwh"] < 1e-9
        assert res["global_energy_balance_error_mwh"] < 1e-9
        if enforce_terminal:
            assert abs(res["terminal_soc_mwh"] - res["initial_soc_mwh"]) < 1e-9

    assert max_abs_gap < 1e-9
    assert max_rel_gap < 1e-11


def test_extreme_self_discharge_triggers_depq_renormalization_and_matches_lp() -> None:
    """Very high self-discharge triggers lazy scale renormalization without overflow or LP gap."""
    # (1 - 0.35)^300 ~ 5e-57 < 1e-50 -> triggers _renormalize() cleanly
    n_steps = 300
    rng = random.Random(999)
    prices = [rng.uniform(20.0, 150.0) for _ in range(n_steps)]
    params: dict[str, Any] = {
        "technology": "gravity",
        "energy_capacity_mwh": 200.0,
        "p_charge_max_mw": 40.0,
        "p_discharge_max_mw": 40.0,
        "eta_charge": 0.90,
        "eta_discharge": 0.90,
        "self_discharge_rate_per_h": 0.35,
        "initial_soc_fraction": 0.5,
        "prices_eur_per_mwh": prices,
        "dt_hours": 1.0,
        "enforce_terminal_soc": False,
        "compare_4h_bess": False,
    }
    res = calculate_ldes_multiweek_dispatch(params)
    lp_opt = _solve_lp_oracle(
        prices=prices,
        dt_hours=1.0,
        e_min=0.0,
        e_max=200.0,
        e_init=100.0,
        p_chg=40.0,
        p_dis=40.0,
        eta_c=0.90,
        eta_d=0.90,
        self_discharge_rate_per_h=0.35,
        vom_eur_per_kwh=0.0,
        enforce_terminal_soc=False,
    )
    assert abs(res["ldes_dispatch_cost_eur"] - lp_opt) < 1e-9
    assert res["global_energy_balance_error_mwh"] < 1e-9


# ---------------------------------------------------------------------------
# 6. Dunkelflaute Multi-Day Renewable Drought Resilience vs 4h Li-ion BESS
# ---------------------------------------------------------------------------


def test_dunkelflaute_resilience_dominance_over_4h_bess_all_archetypes() -> None:
    """LDES eliminates 5-day Dunkelflaute unserved load where equal-power 4h BESS runs dry."""
    # 3-week (504h) winter scenario with a 120h (5-day) wind/solar drought in week 2
    n_hours = 504
    grid_limit = 80.0
    prices: list[float] = []
    net_load: list[float] = []
    for h in range(n_hours):
        if 168 <= h < 288:
            # 120-hour Dunkelflaute: high net load (115 MW > 80 MW grid limit), high price
            net_load.append(115.0)
            prices.append(220.0)
        else:
            # Windy / normal periods with surplus hours for multi-day recharging
            diurnal = 20.0 * math.sin(2.0 * math.pi * h / 24.0)
            net_load.append(30.0 + diurnal)
            prices.append(35.0 + 15.0 * math.sin(2.0 * math.pi * h / 24.0))

    # Required drought energy to eliminate unserved load: 35 MW * 120 h = 4200 MWh delivered
    archetype_configs: list[dict[str, Any]] = [
        {
            "technology": "phs",
            "volume_max_m3": 10_000_000.0,
            "head_min_m": 220.0,
            "head_max_m": 300.0,
            "head_exponent_beta": 1.2,
            "eta_pump": 0.88,
            "eta_turbine": 0.90,
            "p_charge_max_mw": 50.0,
            "p_discharge_max_mw": 50.0,
            "evaporation_seepage_rate_per_h": 1e-5,
            "initial_soc_fraction": 0.6,
        },
        {
            "technology": "acaes",
            "cavern_volume_m3": 1_800_000.0,
            "p_min_bar": 45.0,
            "p_max_bar": 75.0,
            "t_cavern_k": 310.0,
            "polytropic_exponent_n": 1.15,
            "eta_compressor": 0.86,
            "eta_expander": 0.85,
            "eta_tes": 0.92,
            "p_charge_max_mw": 50.0,
            "p_discharge_max_mw": 50.0,
            "cavern_leakage_rate_per_h": 1e-5,
            "initial_soc_fraction": 0.6,
        },
        {
            "technology": "flow_gravity",
            "p_charge_max_mw": 50.0,
            "p_discharge_max_mw": 50.0,
            "duration_h": 120.0,
            "eta_charge": 0.85,
            "eta_discharge": 0.85,
            "standby_loss_kw": 100.0,
            "initial_soc_fraction": 0.6,
        },
    ]

    for cfg in archetype_configs:
        params: dict[str, Any] = {
            **cfg,
            "prices_eur_per_mwh": prices,
            "net_load_mw": net_load,
            "grid_import_limit_mw": grid_limit,
            "voll_eur_per_mwh": 3000.0,
            "dt_hours": 1.0,
            "enforce_terminal_soc": True,
            "compare_4h_bess": True,
        }
        res = calculate_ldes_multiweek_dispatch(params)
        bess = res["bess_4h_benchmark"]
        assert bess is not None

        # Baseline has 35 MW * 120 h = 4200 MWh unserved
        assert abs(res["no_storage_unserved_mwh"] - 4200.0) < 1e-9
        # 4h BESS (200 MWh @ 50 MW) runs dry quickly: can deliver at most 200*0.94 = 188 MWh
        assert bess["unserved_mwh"] > 4000.0
        assert bess["unserved_mwh_avoided"] < 200.0

        # LDES completely eliminates the 5-day Dunkelflaute unserved energy!
        assert res["ldes_unserved_mwh"] < 1e-6
        assert res["dunkelflaute_unserved_mwh_avoided"] > 4199.0
        assert res["unserved_reduction_vs_4h_bess_mwh"] > 4000.0
        assert res["cost_savings_vs_4h_bess_eur"] > 10_000_000.0
        assert res["ldes_total_cost_eur"] < res["no_storage_cost_eur"]
        assert res["realized_rte"] is not None
        assert (
            0.0 < res["realized_rte"] <= res["physics"]["round_trip_efficiency"] + 1e-9
        )
        assert res["equivalent_full_cycles"] > 0.0
        assert res["lcos_eur_per_mwh"] is not None

        if cfg["technology"] == "phs":
            assert res["max_head_volume_energy_error_mwh"] is not None
            assert res["max_head_volume_energy_error_mwh"] < 1e-9
            ts = res["timeseries"]
            assert ts is not None
            assert len(ts["reservoir_volume_m3"]) == n_hours
            assert len(ts["hydraulic_head_m"]) == n_hours
            assert min(ts["hydraulic_head_m"]) >= 220.0 - 1e-9
            assert max(ts["hydraulic_head_m"]) <= 300.0 + 1e-9
        elif cfg["technology"] == "acaes":
            assert res["max_cavern_exergy_error_mwh"] is not None
            assert res["max_cavern_exergy_error_mwh"] < 1e-9
            ts = res["timeseries"]
            assert ts is not None
            assert min(ts["cavern_pressure_bar"]) >= 45.0 - 1e-9
            assert max(ts["cavern_pressure_bar"]) <= 75.0 + 1e-9


# ---------------------------------------------------------------------------
# 7. 200+ Randomized Fuzz Trials Across All Archetypes
# ---------------------------------------------------------------------------


def test_220_randomized_fuzz_trials_invariants() -> None:
    """Verify physical bounds, conservation, terminal SoC, and cost dominance over 220 trials."""
    rng = random.Random(274_2026)

    for trial in range(220):
        tech = ("phs", "acaes", "flow", "gravity")[trial % 4]
        n_steps = rng.randint(12, 192)
        dt_hours = rng.choice([0.25, 0.5, 1.0])
        enforce_terminal = rng.choice([True, False])
        use_net_load = rng.choice([True, False])
        use_grid_cap = use_net_load and rng.choice([True, False])

        prices = [rng.uniform(-80.0, 260.0) for _ in range(n_steps)]
        p_chg = rng.uniform(10.0, 120.0)
        p_dis = rng.uniform(10.0, 120.0)
        vom_kwh = rng.choice([0.0, 0.001, 0.01])
        min_soc = rng.choice([0.0, 0.05, 0.15])
        max_soc = rng.choice([0.85, 0.95, 1.0])
        init_soc = rng.uniform(min_soc, max_soc)

        sd_rate = (
            rng.choice([0.0, 0.0, 1e-5, 2e-4])
            if enforce_terminal
            else rng.choice([0.0, 1e-4, 2e-3])
        )

        params: dict[str, Any] = {
            "technology": tech,
            "p_charge_max_mw": p_chg,
            "p_discharge_max_mw": p_dis,
            "initial_soc_fraction": init_soc,
            "min_soc_fraction": min_soc,
            "max_soc_fraction": max_soc,
            "vom_eur_per_kwh": vom_kwh,
            "prices_eur_per_mwh": prices,
            "dt_hours": dt_hours,
            "enforce_terminal_soc": enforce_terminal,
            "compare_4h_bess": (trial % 10 == 0),
            "include_timeseries": True,
        }

        if tech == "phs":
            h_min = rng.uniform(80.0, 250.0)
            h_max = h_min + rng.uniform(0.0, 120.0)
            params.update(
                {
                    "volume_max_m3": rng.uniform(500_000.0, 8_000_000.0),
                    "head_min_m": h_min,
                    "head_max_m": h_max,
                    "head_exponent_beta": rng.uniform(0.35, 2.2),
                    "eta_pump": rng.uniform(0.78, 0.94),
                    "eta_turbine": rng.uniform(0.80, 0.95),
                    "evaporation_seepage_rate_per_h": sd_rate,
                    "inflow_m3_per_h": rng.choice([0.0, rng.uniform(0.0, 3000.0)]),
                }
            )
        elif tech == "acaes":
            p_min = rng.uniform(25.0, 50.0)
            p_max = p_min + rng.uniform(15.0, 45.0)
            params.update(
                {
                    "cavern_volume_m3": rng.uniform(100_000.0, 1_500_000.0),
                    "p_min_bar": p_min,
                    "p_max_bar": p_max,
                    "polytropic_exponent_n": rng.choice([1.0, rng.uniform(1.02, 1.4)]),
                    "eta_compressor": rng.uniform(0.75, 0.92),
                    "eta_expander": rng.uniform(0.75, 0.92),
                    "eta_tes": rng.uniform(0.80, 0.97),
                    "cavern_leakage_rate_per_h": sd_rate,
                }
            )
        else:
            params.update(
                {
                    "duration_h": rng.uniform(10.0, 150.0),
                    "eta_charge": rng.uniform(0.70, 0.96),
                    "eta_discharge": rng.uniform(0.70, 0.96),
                    "self_discharge_rate_per_h": sd_rate,
                    "standby_loss_kw": rng.choice([0.0, rng.uniform(0.0, 200.0)]),
                }
            )

        if use_net_load:
            params["net_load_mw"] = [rng.uniform(-40.0, 180.0) for _ in range(n_steps)]
        if use_grid_cap:
            params["grid_import_limit_mw"] = rng.uniform(30.0, 120.0)
            params["voll_eur_per_mwh"] = max(2000.0, max(prices) + 200.0)

        res = calculate_ldes_multiweek_dispatch(params)
        ts = res["timeseries"]
        assert ts is not None

        e_cap = float(res["physics"]["energy_capacity_mwh"])
        e_min = min_soc * e_cap
        e_max = max_soc * e_cap

        # Strict physical & numerical invariants
        assert math.isfinite(res["ldes_dispatch_cost_eur"])
        assert math.isfinite(res["ldes_total_cost_eur"])
        assert res["max_step_energy_balance_error_mwh"] < 1e-8
        assert res["global_energy_balance_error_mwh"] < 1e-8
        assert min(ts["charge_mw"]) >= -1e-12
        assert max(ts["charge_mw"]) <= p_chg + 1e-9
        assert min(ts["discharge_mw"]) >= -1e-12
        assert max(ts["discharge_mw"]) <= p_dis + 1e-9
        assert min(ts["soc_mwh"]) >= e_min - 1e-8
        assert max(ts["soc_mwh"]) <= e_max + 1e-8
        assert min(ts["unserved_load_mw"]) >= -1e-12

        if enforce_terminal:
            assert abs(res["terminal_soc_mwh"] - res["initial_soc_mwh"]) < 1e-8

        # Strict cost dominance when do-nothing is feasible
        if sd_rate == 0.0 or not enforce_terminal:
            assert res["ldes_dispatch_cost_eur"] <= res["no_storage_cost_eur"] + 1e-7

        # Exact archetype state mapping error < 1e-8 MWh
        if tech == "phs":
            assert res["max_head_volume_energy_error_mwh"] is not None
            assert res["max_head_volume_energy_error_mwh"] < 1e-8
        elif tech == "acaes":
            assert res["max_cavern_exergy_error_mwh"] is not None
            assert res["max_cavern_exergy_error_mwh"] < 1e-8


# ---------------------------------------------------------------------------
# 8. Full-Year 8,760h & 35,040-Step (10 GWh Scale) Zero-Drift Runs
# ---------------------------------------------------------------------------


def test_full_year_8760h_10gwh_phs_variable_head_zero_drift() -> None:
    """Full 8,760h annual PHS variable-head run at 10 GWh scale exhibits zero drift."""
    n_hours = 8760
    # Synthetic realistic annual EU wholesale price curve (seasonal + weekly + diurnal + negative events)
    prices = [
        65.0
        + 25.0 * math.cos(2.0 * math.pi * h / 8760.0)
        + 20.0 * math.sin(2.0 * math.pi * h / 168.0)
        + 30.0 * math.sin(2.0 * math.pi * h / 24.0)
        - (90.0 if (h % 336 in (11, 12, 13)) else 0.0)
        for h in range(n_hours)
    ]
    # ~10 GWh PHS upper reservoir (10,000 MWh)
    h_min = 240.0
    h_max = 320.0
    beta = 1.1
    h_eff = h_min + (h_max - h_min) / (beta + 1.0)
    v_max = (10_000.0 * 1000.0 * JOULES_PER_KWH) / (1000.0 * 9.80665 * h_eff)

    res = calculate_ldes_multiweek_dispatch(
        {
            "technology": "phs",
            "volume_max_m3": v_max,
            "head_min_m": h_min,
            "head_max_m": h_max,
            "head_exponent_beta": beta,
            "eta_pump": 0.88,
            "eta_turbine": 0.90,
            "p_charge_max_mw": 100.0,
            "p_discharge_max_mw": 100.0,
            "evaporation_seepage_rate_per_h": 0.0,
            "initial_soc_fraction": 0.5,
            "prices_eur_per_mwh": prices,
            "dt_hours": 1.0,
            "enforce_terminal_soc": True,
            "compare_4h_bess": True,
            "include_timeseries": False,
        }
    )

    assert abs(res["physics"]["energy_capacity_mwh"] - 10_000.0) < 1e-6
    assert res["horizon_steps"] == 8760
    assert res["horizon_hours"] == 8760.0
    assert res["timeseries"] is None
    assert abs(res["terminal_soc_mwh"] - 5_000.0) < 1e-9
    assert res["max_step_energy_balance_error_mwh"] < 1e-9
    assert res["global_energy_balance_error_mwh"] < 1e-9
    assert res["max_head_volume_energy_error_mwh"] is not None
    assert res["max_head_volume_energy_error_mwh"] < 1e-9
    assert res["realized_rte"] is not None
    assert abs(res["realized_rte"] - (0.88 * 0.90)) < 1e-9
    assert res["ldes_total_cost_eur"] < 0.0  # Profitable annual arbitrage
    assert res["cost_savings_vs_no_storage_eur"] > 0.0
    assert res["lcos_eur_per_mwh"] is not None


def test_full_year_35040_step_15min_10gwh_zero_drift() -> None:
    """Full 35,040-step (15-min MTU) 10 GWh Flow LDES run with Dunkelflaute exhibits zero drift."""
    n_steps = 35_040
    dt = 0.25
    prices: list[float] = [0.0] * n_steps
    net_load: list[float] = [0.0] * n_steps
    for k in range(n_steps):
        hr = k * dt
        # Inject two 96-hour winter Dunkelflaute episodes
        if (240.0 <= hr < 336.0) or (7920.0 <= hr < 8016.0):
            prices[k] = 240.0
            net_load[k] = 150.0
        else:
            prices[k] = (
                55.0
                + 30.0 * math.sin(2.0 * math.pi * hr / 24.0)
                + 15.0 * math.cos(2.0 * math.pi * hr / 168.0)
            )
            net_load[k] = 50.0 + 20.0 * math.sin(2.0 * math.pi * hr / 24.0)

    res = calculate_ldes_multiweek_dispatch(
        {
            "technology": "flow",
            "p_charge_max_mw": 100.0,
            "p_discharge_max_mw": 100.0,
            "energy_capacity_mwh": 10_000.0,  # 10 GWh, 100 h duration
            "eta_charge": 0.85,
            "eta_discharge": 0.85,
            "self_discharge_rate_per_h": 1e-5,
            "vom_eur_per_kwh": 0.002,
            "initial_soc_fraction": 0.5,
            "prices_eur_per_mwh": prices,
            "net_load_mw": net_load,
            "grid_import_limit_mw": 100.0,
            "voll_eur_per_mwh": 3000.0,
            "dt_hours": dt,
            "enforce_terminal_soc": True,
            "compare_4h_bess": True,
            "include_timeseries": False,
        }
    )

    assert res["horizon_steps"] == 35_040
    assert res["horizon_hours"] == 8760.0
    assert abs(res["terminal_soc_mwh"] - 5_000.0) < 1e-8
    assert res["max_step_energy_balance_error_mwh"] < 1e-9
    assert res["global_energy_balance_error_mwh"] < 1e-9
    assert res["ldes_unserved_mwh"] < 1e-6
    assert res["dunkelflaute_unserved_mwh_avoided"] > 9500.0
    assert res["cost_savings_vs_4h_bess_eur"] is not None
    assert res["cost_savings_vs_4h_bess_eur"] > 20_000_000.0
    assert res["realized_rte"] is not None
    assert (
        0.0 < res["realized_rte"] < 0.85 * 0.85
    )  # Strictly lower due to self-discharge


# ---------------------------------------------------------------------------
# 9. Zero-Activity, Caller Immutability, & Exhaustive Validation
# ---------------------------------------------------------------------------


def test_flat_prices_zero_activity_and_caller_immutability() -> None:
    """Flat positive prices yield zero cycling (LCOS None) and inputs are never mutated."""
    params: dict[str, Any] = {
        "technology": "flow",
        "p_charge_max_mw": 25.0,
        "p_discharge_max_mw": 25.0,
        "energy_capacity_mwh": 500.0,
        "eta_charge": 0.85,
        "eta_discharge": 0.85,
        "prices_eur_per_mwh": [60.0] * 48,
        "net_load_mw": [20.0] * 48,
        "grid_import_limit_mw": 100.0,
        "bess_4h_config": {"eta_charge": 0.94, "eta_discharge": 0.94},
        "enforce_terminal_soc": True,
    }
    snapshot = copy.deepcopy(params)
    res = calculate_ldes_multiweek_dispatch(params)

    assert params == snapshot
    assert res["charged_mwh"] < 1e-9
    assert res["discharged_mwh"] < 1e-9
    assert res["realized_rte"] is None
    assert res["lcos_eur_per_mwh"] is None
    assert res["lcos_ex_charging_eur_per_mwh"] is None
    assert abs(res["ldes_total_cost_eur"] - res["no_storage_cost_eur"]) < 1e-9


def test_exhaustive_input_validation() -> None:
    """Reject NaN, ±Inf, bools, out-of-range parameters, bad types, and infeasible specs."""
    base_flow: dict[str, Any] = {
        "technology": "flow",
        "p_charge_max_mw": 20.0,
        "p_discharge_max_mw": 20.0,
        "duration_h": 20.0,
        "prices_eur_per_mwh": [30.0, 80.0, 40.0, 90.0],
    }

    # Non-mapping params
    with pytest.raises(ValueError, match="mapping"):
        evaluate_ldes_physics("not_a_dict")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="mapping"):
        calculate_ldes_multiweek_dispatch([])  # type: ignore[arg-type]

    # Missing / invalid technology
    with pytest.raises(ValueError, match="technology"):
        evaluate_ldes_physics({"p_charge_max_mw": 10.0, "p_discharge_max_mw": 10.0})
    with pytest.raises(ValueError, match="technology"):
        evaluate_ldes_physics({**base_flow, "technology": 123})
    with pytest.raises(ValueError, match="Unsupported"):
        evaluate_ldes_physics({**base_flow, "technology": "hydrogen_rocket"})

    # NaN, +Inf, -Inf, bool for numeric fields
    for bad_val in (float("nan"), float("inf"), float("-inf"), True, False, "10"):
        with pytest.raises(ValueError):
            evaluate_ldes_physics({**base_flow, "p_charge_max_mw": bad_val})
        with pytest.raises(ValueError):
            calculate_ldes_multiweek_dispatch(
                {**base_flow, "prices_eur_per_mwh": [30.0, bad_val]}
            )

    # Non-bool for boolean flags
    for flag in ("enforce_terminal_soc", "compare_4h_bess", "include_timeseries"):
        with pytest.raises(ValueError, match="bool"):
            calculate_ldes_multiweek_dispatch({**base_flow, flag: 1})

    # Sequence validation
    with pytest.raises(ValueError, match="prices_eur_per_mwh"):
        calculate_ldes_multiweek_dispatch(
            {k: v for k, v in base_flow.items() if k != "prices_eur_per_mwh"}
        )
    with pytest.raises(ValueError, match="empty"):
        calculate_ldes_multiweek_dispatch({**base_flow, "prices_eur_per_mwh": []})
    with pytest.raises(ValueError, match="sequence"):
        calculate_ldes_multiweek_dispatch({**base_flow, "prices_eur_per_mwh": "1234"})
    with pytest.raises(ValueError, match="length"):
        calculate_ldes_multiweek_dispatch({**base_flow, "net_load_mw": [10.0, 20.0]})

    # Grid limit without net_load, VoLL < max(price), invalid bess_4h_config
    with pytest.raises(ValueError, match="net_load_mw"):
        calculate_ldes_multiweek_dispatch({**base_flow, "grid_import_limit_mw": 50.0})
    with pytest.raises(ValueError, match="voll_eur_per_mwh"):
        calculate_ldes_multiweek_dispatch(
            {
                **base_flow,
                "net_load_mw": [10.0, 20.0, 30.0, 40.0],
                "grid_import_limit_mw": 25.0,
                "voll_eur_per_mwh": 50.0,
            }
        )
    with pytest.raises(ValueError, match="bess_4h_config"):
        calculate_ldes_multiweek_dispatch({**base_flow, "bess_4h_config": "bad"})

    # Range bounds
    with pytest.raises(ValueError):
        evaluate_ldes_physics({**base_flow, "eta_charge": 1.05})
    with pytest.raises(ValueError):
        evaluate_ldes_physics({**base_flow, "eta_discharge": 0.0})
    with pytest.raises(ValueError):
        evaluate_ldes_physics({**base_flow, "self_discharge_rate_per_h": 1.0})
    with pytest.raises(ValueError):
        evaluate_ldes_physics({**base_flow, "lifetime_years": 0})
    with pytest.raises(ValueError):
        evaluate_ldes_physics({**base_flow, "lifetime_years": True})
    with pytest.raises(ValueError, match="either"):
        evaluate_ldes_physics(
            {"technology": "flow", "p_charge_max_mw": 10.0, "p_discharge_max_mw": 10.0}
        )
    with pytest.raises(ValueError, match="Inconsistent"):
        evaluate_ldes_physics(
            {**base_flow, "energy_capacity_mwh": 100.0, "duration_h": 20.0}
        )
    with pytest.raises(ValueError, match="initial_energy_mwh"):
        calculate_ldes_multiweek_dispatch(
            {
                **base_flow,
                "min_soc_fraction": 0.4,
                "max_soc_fraction": 0.8,
                "initial_soc_fraction": 0.2,
            }
        )

    # PHS & A-CAES inverse out-of-range errors
    with pytest.raises(ValueError, match="out of physical range"):
        phs_volume_from_energy_kwh(-10.0, 1_000_000.0, 200.0, 250.0)
    with pytest.raises(ValueError, match="out of cavern range"):
        acaes_pressure_from_exergy_kwh(-5.0, 40.0, 70.0, 200_000.0)

    # Infeasible terminal SoC under huge self-discharge + tiny charge power
    with pytest.raises(ValueError, match="infeasible"):
        calculate_ldes_multiweek_dispatch(
            {
                "technology": "flow",
                "p_charge_max_mw": 1.0,
                "p_discharge_max_mw": 1.0,
                "energy_capacity_mwh": 1000.0,
                "self_discharge_rate_per_h": 0.5,
                "initial_soc_fraction": 0.9,
                "prices_eur_per_mwh": [50.0],
                "enforce_terminal_soc": True,
                "compare_4h_bess": False,
            }
        )
