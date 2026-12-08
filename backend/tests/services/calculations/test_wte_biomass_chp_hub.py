"""Comprehensive unit, thermodynamic, HiGHS LP cross-check, fuzz, and annual stress tests
for ``app.services.calculations.wte_biomass_chp_hub``.
"""

from __future__ import annotations

import ast
import copy
import math
import random
from pathlib import Path
from typing import Any

import pytest
from scipy.optimize import (  # type: ignore[import-untyped]
    Bounds,
    LinearConstraint,
    linprog,
    milp,
)

from app.services.calculations.wte_biomass_chp_hub import (
    calculate_chp_operating_polygon,
    calculate_fuel_lhv_and_flue_gas,
    calculate_wte_biomass_chp_hub,
    flue_gas_dew_point_c,
    saturation_vapor_pressure_kpa,
)


# ---------------------------------------------------------------------------
# Independent Dense Scipy/HiGHS LP Reference Oracle
# ---------------------------------------------------------------------------
def _solve_reference_highs_lp(
    params: dict[str, Any], result: dict[str, Any], *, one_way_tes: bool = False
) -> float:
    """Build and solve an independent dense LP via scipy.optimize.linprog (HiGHS).

    Uses the thermodynamic yields and per-step inputs directly without invoking any
    internal helper from the Slope Trick DP solver. ``one_way_tes`` solves the MILP
    that forbids simultaneous TES charge and discharge, returning ``math.inf`` when
    it is infeasible.
    """
    demand: list[float] = [float(x) for x in params["heat_demand_mw"]]
    horizon = len(demand)

    def _bcast(key: str, default: float) -> list[float]:
        raw = params.get(key, default)
        if isinstance(raw, (list, tuple)):
            return [float(x) for x in raw]
        return [float(raw)] * horizon

    dt = _bcast("dt_hours", 1.0)
    elec_price = _bcast("elec_price_eur_per_mwh", 65.0)
    ets_price = _bcast("ets_price_eur_per_tonne", 75.0)
    fuel_cost = _bcast("fuel_cost_eur_per_tonne", 0.0)
    gate_fee = _bcast("gate_fee_eur_per_tonne", 65.0)
    aux_fuel_cost = _bcast("aux_fuel_cost_eur_per_mwh", 55.0)
    loss_per_h = _bcast("tes_standby_loss_per_hour", 0.002)
    gammas = [
        0.0 if loss_per_h[t] >= 1.0 else (1.0 - loss_per_h[t]) ** dt[t]
        for t in range(horizon)
    ]

    poly = result["chp_polygon"]
    eta_e_cond = float(poly["condensing_electric_efficiency"])
    r_ext = float(poly["back_pressure_heat_yield"])
    p_bp_per_f = float(poly["back_pressure_electric_yield"])
    byp_eff = float(poly["turbine_bypass_efficiency"])
    max_byp_frac = float(poly["max_bypass_fraction"])
    f_min_nom = float(poly["fuel_min_mw"])
    f_max_nom = float(poly["fuel_max_mw"])
    fossil_co2_per_f = float(poly["fossil_co2_t_per_mwh_lhv"])
    fuel_max_tph = params.get("fuel_max_tph", None)

    thermo = result["thermodynamics"]
    lhv_ar_list: list[float] = [float(x) for x in thermo["lhv_ar_mj_per_kg"]]
    alpha_dir: list[float] = [float(x) for x in thermo["direct_yield_per_lhv"]]
    beta_hp: list[float] = [float(x) for x in thermo["hp_thermal_yield_per_lhv"]]
    hp_cop: list[float] = [float(x) for x in thermo["hp_cop"]]

    chp_var_om = float(params.get("chp_var_om_eur_per_mwh_fuel", 2.0))
    dir_om = float(params.get("direct_cond_om_eur_per_mwh", 0.2))
    hp_max_mw = float(params.get("hp_max_thermal_mw", 15.0))
    hp_var_om = float(params.get("hp_var_om_eur_per_mwh", 0.5))
    aux_max_mw = float(params.get("aux_boiler_max_mw", 40.0))
    aux_eff = float(params.get("aux_boiler_efficiency", 0.92))
    aux_co2 = float(params.get("aux_co2_t_per_mwh_fuel", 0.202))
    aux_var_om = float(params.get("aux_var_om_eur_per_mwh", 1.0))
    dump_cost = float(params.get("heat_dump_cost_eur_per_mwh", 0.0))
    allow_dump = bool(params.get("allow_heat_dump", True))
    elec_exp_fee = float(params.get("elec_export_fee_eur_per_mwh", 0.0))
    hp_grid_adder = float(params.get("hp_elec_grid_adder_eur_per_mwh", 0.0))

    tes_cap = float(params.get("tes_capacity_mwh", 120.0))
    tes_min = float(params.get("tes_min_soc_mwh", 0.0))
    tes_init = float(
        params.get("tes_initial_soc_mwh", min(tes_cap, max(tes_min, 40.0)))
    )
    if "tes_terminal_soc_mwh" in params and params["tes_terminal_soc_mwh"] is not None:
        tes_term_min = float(params["tes_terminal_soc_mwh"])
        tes_term_max = float(params["tes_terminal_soc_mwh"])
    else:
        tes_term_min = float(params.get("tes_terminal_min_soc_mwh", tes_init))
        tes_term_max = float(params.get("tes_terminal_max_soc_mwh", tes_cap))
    tes_ch_max = float(params.get("tes_max_charge_mw", 30.0))
    tes_dis_max = float(params.get("tes_max_discharge_mw", 30.0))
    eta_ch = float(params.get("tes_charge_efficiency", 0.98))
    eta_dis = float(params.get("tes_discharge_efficiency", 0.98))
    tes_ch_cost = float(params.get("tes_charge_cost_eur_per_mwh", 0.0))
    tes_dis_cost = float(params.get("tes_discharge_cost_eur_per_mwh", 0.0))

    # 10 variables per step t:
    # 0: w_cond, 1: w_bp, 2: w_byp, 3: q_dir, 4: q_hp,
    # 5: q_aux, 6: q_dump, 7: q_ch, 8: q_dis, 9: E_{t+1}
    nv = 10
    total_vars = nv * horizon
    c_obj = [0.0] * total_vars
    bounds: list[tuple[float, float | None]] = []

    a_eq_rows: list[list[float]] = []
    b_eq: list[float] = []
    a_ub_rows: list[list[float]] = []
    b_ub: list[float] = []

    for t in range(horizon):
        base = nv * t
        lhv_mwh_t = lhv_ar_list[t] / 3.6
        f_max_t = f_max_nom
        if fuel_max_tph is not None:
            f_max_t = min(f_max_nom, float(fuel_max_tph) * lhv_mwh_t)
        f_min_t = min(f_min_nom, f_max_t)

        c_fuel = math.fsum(
            [
                (fuel_cost[t] - gate_fee[t]) / lhv_mwh_t,
                chp_var_om,
                ets_price[t] * fossil_co2_per_f,
            ]
        )
        pe_exp = elec_price[t] - elec_exp_fee
        c_hp = (elec_price[t] + hp_grid_adder) / hp_cop[t] + hp_var_om
        c_aux = (aux_fuel_cost[t] + ets_price[t] * aux_co2) / aux_eff + aux_var_om

        c_obj[base + 0] = (c_fuel - pe_exp * eta_e_cond) * dt[t]
        c_obj[base + 1] = (c_fuel - pe_exp * p_bp_per_f) * dt[t]
        c_obj[base + 2] = c_fuel * dt[t]
        c_obj[base + 3] = dir_om * dt[t]
        c_obj[base + 4] = c_hp * dt[t]
        c_obj[base + 5] = c_aux * dt[t]
        c_obj[base + 6] = dump_cost * dt[t]
        c_obj[base + 7] = tes_ch_cost * dt[t]
        c_obj[base + 8] = tes_dis_cost * dt[t]
        c_obj[base + 9] = 0.0

        e_lo_t = tes_term_min if t == horizon - 1 else tes_min
        e_hi_t = tes_term_max if t == horizon - 1 else tes_cap
        bounds.extend(
            [
                (0.0, f_max_t),  # w_cond
                (0.0, f_max_t),  # w_bp
                (0.0, max_byp_frac * f_max_t),  # w_byp
                (0.0, None),  # q_dir
                (0.0, hp_max_mw),  # q_hp
                (0.0, aux_max_mw),  # q_aux
                (0.0, None if allow_dump else 0.0),  # q_dump
                (0.0, tes_ch_max),  # q_ch
                (0.0, tes_dis_max),  # q_dis
                (e_lo_t, e_hi_t),  # E_{t+1}
            ]
        )

        # Eq 1: Thermal balance: r_ext*w_bp + byp_eff*w_byp + q_dir + q_hp + q_aux - q_dump - q_ch + q_dis = demand[t]
        row_h = [0.0] * total_vars
        row_h[base + 1] = r_ext
        row_h[base + 2] = byp_eff
        row_h[base + 3] = 1.0
        row_h[base + 4] = 1.0
        row_h[base + 5] = 1.0
        row_h[base + 6] = -1.0
        row_h[base + 7] = -1.0
        row_h[base + 8] = 1.0
        a_eq_rows.append(row_h)
        b_eq.append(demand[t])

        # Eq 2: TES SoC balance: E_{t+1} - gamma*E_t - eta_ch*dt*q_ch + (dt/eta_dis)*q_dis = 0
        row_e = [0.0] * total_vars
        row_e[base + 9] = 1.0
        row_e[base + 7] = -eta_ch * dt[t]
        row_e[base + 8] = dt[t] / eta_dis
        if t == 0:
            a_eq_rows.append(row_e)
            b_eq.append(gammas[0] * tes_init)
        else:
            row_e[nv * (t - 1) + 9] = -gammas[t]
            a_eq_rows.append(row_e)
            b_eq.append(0.0)

        # Ub 1: f_min_t <= w_cond + w_bp + w_byp <= f_max_t
        row_fmax = [0.0] * total_vars
        row_fmax[base + 0] = 1.0
        row_fmax[base + 1] = 1.0
        row_fmax[base + 2] = 1.0
        a_ub_rows.append(row_fmax)
        b_ub.append(f_max_t)

        row_fmin = [0.0] * total_vars
        row_fmin[base + 0] = -1.0
        row_fmin[base + 1] = -1.0
        row_fmin[base + 2] = -1.0
        a_ub_rows.append(row_fmin)
        b_ub.append(-f_min_t)

        # Ub 2: w_byp <= max_byp_frac * (w_cond + w_bp + w_byp)
        row_byp = [0.0] * total_vars
        row_byp[base + 0] = -max_byp_frac
        row_byp[base + 1] = -max_byp_frac
        row_byp[base + 2] = 1.0 - max_byp_frac
        a_ub_rows.append(row_byp)
        b_ub.append(0.0)

        # Ub 3: q_dir <= alpha_dir * (w_cond + w_bp + w_byp)
        row_dir = [0.0] * total_vars
        row_dir[base + 0] = -alpha_dir[t]
        row_dir[base + 1] = -alpha_dir[t]
        row_dir[base + 2] = -alpha_dir[t]
        row_dir[base + 3] = 1.0
        a_ub_rows.append(row_dir)
        b_ub.append(0.0)

        # Ub 4: q_hp <= beta_hp * (w_cond + w_bp + w_byp)
        row_hp = [0.0] * total_vars
        row_hp[base + 0] = -beta_hp[t]
        row_hp[base + 1] = -beta_hp[t]
        row_hp[base + 2] = -beta_hp[t]
        row_hp[base + 4] = 1.0
        a_ub_rows.append(row_hp)
        b_ub.append(0.0)

    if one_way_tes:
        # Binary z_t forbids simultaneous charge and discharge:
        # q_ch <= ch_max * z_t and q_dis <= dis_max * (1 - z_t).
        n_cont = total_vars
        pad = [0.0] * horizon
        rows_eq = [row + pad for row in a_eq_rows]
        rows_ub = [row + pad for row in a_ub_rows]
        rhs_ub = list(b_ub)
        for t in range(horizon):
            row_ch = [0.0] * (n_cont + horizon)
            row_ch[nv * t + 7] = 1.0
            row_ch[n_cont + t] = -tes_ch_max
            rows_ub.append(row_ch)
            rhs_ub.append(0.0)
            row_dis = [0.0] * (n_cont + horizon)
            row_dis[nv * t + 8] = 1.0
            row_dis[n_cont + t] = tes_dis_max
            rows_ub.append(row_dis)
            rhs_ub.append(tes_dis_max)
        mip_res = milp(
            c=c_obj + pad,
            constraints=[
                LinearConstraint(rows_eq, b_eq, b_eq),
                LinearConstraint(rows_ub, -math.inf, rhs_ub),
            ],
            integrality=[0] * n_cont + [1] * horizon,
            bounds=Bounds(
                [lo for lo, _ in bounds] + pad,
                [math.inf if hi is None else hi for _, hi in bounds] + [1.0] * horizon,
            ),
            options={"mip_rel_gap": 1e-12},
        )
        if mip_res.status == 2:
            return math.inf
        assert mip_res.success, f"Reference HiGHS MILP failed: {mip_res.message}"
        return float(mip_res.fun)

    lp_res = linprog(
        c=c_obj,
        A_ub=a_ub_rows,
        b_ub=b_ub,
        A_eq=a_eq_rows,
        b_eq=b_eq,
        bounds=bounds,
        method="highs",
        options={
            "primal_feasibility_tolerance": 1e-10,
            "dual_feasibility_tolerance": 1e-10,
        },
    )
    assert lp_res.success, f"Reference HiGHS LP failed: {lp_res.message}"
    return float(lp_res.fun)


# ---------------------------------------------------------------------------
# 1. Fuel LHV, Antoine Dew-Point & Flue-Gas Condensation Thermodynamics
# ---------------------------------------------------------------------------
def test_antoine_saturation_and_dew_point_exact_inverse() -> None:
    assert saturation_vapor_pressure_kpa(100.0) == pytest.approx(101.325, rel=5e-4)
    assert saturation_vapor_pressure_kpa(60.0) == pytest.approx(19.94, rel=5e-3)
    for y_h2o in (0.05, 0.12, 0.18, 0.25, 0.35):
        t_dew = flue_gas_dew_point_c(y_h2o, 101.325)
        p_back = saturation_vapor_pressure_kpa(t_dew)
        assert p_back == pytest.approx(y_h2o * 101.325, rel=1e-12)


def test_moisture_lhv_formula_and_dew_point_monotonicity() -> None:
    dry = calculate_fuel_lhv_and_flue_gas(
        {"lhv_dry_mj_per_kg": 18.5, "moisture_fraction": 0.10}
    )
    med = calculate_fuel_lhv_and_flue_gas(
        {"lhv_dry_mj_per_kg": 18.5, "moisture_fraction": 0.30}
    )
    wet = calculate_fuel_lhv_and_flue_gas(
        {"lhv_dry_mj_per_kg": 18.5, "moisture_fraction": 0.45}
    )

    assert dry["lhv_ar_mj_per_kg"] == pytest.approx(
        18.5 * 0.90 - 2.442 * 0.10, rel=1e-12
    )
    assert wet["lhv_ar_mj_per_kg"] == pytest.approx(
        18.5 * 0.55 - 2.442 * 0.45, rel=1e-12
    )
    assert dry["lhv_ar_mj_per_kg"] > med["lhv_ar_mj_per_kg"] > wet["lhv_ar_mj_per_kg"]
    assert (
        dry["water_vapor_mole_fraction"]
        < med["water_vapor_mole_fraction"]
        < wet["water_vapor_mole_fraction"]
    )
    assert (
        dry["flue_gas_dew_point_c"]
        < med["flue_gas_dew_point_c"]
        < wet["flue_gas_dew_point_c"]
    )
    assert 58.0 < wet["flue_gas_dew_point_c"] < 70.0


def test_direct_condenser_vs_dh_return_temp_and_hp_cop_boost() -> None:
    base_cfg: dict[str, Any] = {
        "lhv_dry_mj_per_kg": 18.5,
        "moisture_fraction": 0.45,
        "dh_supply_temp_c": 85.0,
        "ambient_temp_c": 5.0,
        "direct_cond_pinch_k": 5.0,
        "hp_flue_gas_outlet_c": 30.0,
    }
    low_ret = calculate_fuel_lhv_and_flue_gas({**base_cfg, "dh_return_temp_c": 40.0})
    mid_ret = calculate_fuel_lhv_and_flue_gas({**base_cfg, "dh_return_temp_c": 52.0})
    high_ret = calculate_fuel_lhv_and_flue_gas({**base_cfg, "dh_return_temp_c": 68.0})

    # Direct latent recovery strictly drops with T_ret and vanishes once T_ret + pinch >= T_dew
    assert low_ret["direct_latent_mj_per_kg"] > mid_ret["direct_latent_mj_per_kg"] > 0.0
    assert high_ret["ret_exceeds_dew_point"] is True
    assert high_ret["direct_latent_mj_per_kg"] == 0.0
    assert (
        low_ret["direct_yield_per_lhv"]
        > mid_ret["direct_yield_per_lhv"]
        > high_ret["direct_yield_per_lhv"]
    )

    # When T_ret exceeds dew point, HP evaporator receives full condensation starting at T_dew
    assert high_ret["hp_evap_latent_mj_per_kg"] > mid_ret["hp_evap_latent_mj_per_kg"]
    assert high_ret["hp_source_temp_c"] > low_ret["hp_source_temp_c"]
    assert high_ret["hp_cop"] > high_ret["hp_ambient_ref_cop"]
    assert high_ret["hp_cop_boost_ratio"] > 1.5


def test_condensers_only_recover_heat_from_cooling_inlet_flue_gas() -> None:
    cfg = {"moisture_fraction": 0.45, "hp_flue_gas_outlet_c": 30.0}
    precooled = calculate_fuel_lhv_and_flue_gas(
        {**cfg, "flue_gas_inlet_temp_c": 50.0, "dh_return_temp_c": 70.0}
    )
    cooled_on_site = calculate_fuel_lhv_and_flue_gas(
        {**cfg, "flue_gas_inlet_temp_c": 140.0, "dh_return_temp_c": 45.0}
    )

    # Both HPs receive saturated gas at 50 C. Only the on-site condenser cooled it.
    assert precooled["direct_yield_per_lhv"] == 0.0
    assert cooled_on_site["direct_latent_mj_per_kg"] > 0.0
    assert precooled["hp_evap_latent_mj_per_kg"] > 0.0
    assert precooled["hp_evap_latent_mj_per_kg"] == pytest.approx(
        cooled_on_site["hp_evap_latent_mj_per_kg"]
    )
    assert precooled["hp_evap_sensible_mj_per_kg"] == pytest.approx(
        cooled_on_site["hp_evap_sensible_mj_per_kg"]
    )


def test_water_free_fuel_recovers_sensible_heat_without_a_dew_point() -> None:
    cfg = {"moisture_fraction": 0.0, "hydrogen_dry_fraction": 0.0}
    thermo = calculate_fuel_lhv_and_flue_gas(cfg)
    assert thermo["water_partial_pressure_kpa"] == 0.0
    assert thermo["flue_gas_dew_point_c"] is None
    assert thermo["direct_sensible_mj_per_kg"] > 0.0
    assert thermo["hp_evap_sensible_mj_per_kg"] > 0.0
    assert (
        thermo["direct_latent_mj_per_kg"] == thermo["hp_evap_latent_mj_per_kg"] == 0.0
    )

    dry = calculate_wte_biomass_chp_hub({**cfg, "heat_demand_mw": [10.0]})
    assert dry["thermodynamics"]["mean_flue_gas_dew_point_c"] is None
    mixed = calculate_wte_biomass_chp_hub(
        {**cfg, "heat_demand_mw": [10.0, 10.0], "moisture_fraction": [0.0, 0.45]}
    )["thermodynamics"]
    dry_dew, wet_dew = mixed["flue_gas_dew_point_c"]
    assert dry_dew is None
    assert wet_dew > 0.0
    assert mixed["mean_flue_gas_dew_point_c"] == pytest.approx(wet_dew)


# ---------------------------------------------------------------------------
# 2. Extraction-Condensing CHP Polygon & Negative Electricity Price Behavior
# ---------------------------------------------------------------------------
def test_chp_operating_polygon_geometry_and_ets_split() -> None:
    poly = calculate_chp_operating_polygon(
        {
            "boiler_efficiency": 0.88,
            "condensing_electric_efficiency": 0.28,
            "back_pressure_cm": 0.35,
            "power_loss_cv": 0.15,
            "fuel_min_mw": 10.0,
            "fuel_max_mw": 50.0,
            "fuel_co2_t_per_mwh_lhv": 0.33,
            "fossil_fraction": 0.45,
            "allow_turbine_bypass": True,
        }
    )
    assert poly["back_pressure_heat_yield"] == pytest.approx(
        0.28 / (0.35 + 0.15), rel=1e-12
    )
    assert poly["back_pressure_electric_yield"] == pytest.approx(
        0.35 * 0.28 / 0.50, rel=1e-12
    )
    assert poly["fossil_co2_t_per_mwh_lhv"] == pytest.approx(0.33 * 0.45, rel=1e-12)
    assert poly["biogenic_co2_t_per_mwh_lhv"] == pytest.approx(0.33 * 0.55, rel=1e-12)
    assert len(poly["vertices"]) == 6

    no_byp = calculate_chp_operating_polygon({"allow_turbine_bypass": False})
    assert len(no_byp["vertices"]) == 4
    assert no_byp["max_bypass_fraction"] == 0.0


def test_polygon_contains_partial_bypass_condensing_vertices() -> None:
    polygon = calculate_chp_operating_polygon(
        {"fuel_min_mw": 10.0, "fuel_max_mw": 50.0, "max_bypass_fraction": 0.5}
    )
    vertices = {v["mode"]: (v["q_mw"], v["p_mw"]) for v in polygon["vertices"]}
    # Bypassing half the fuel produces heat at 85%; condensing the other half
    # produces electricity at 28% without supplying heat from the turbine.
    assert vertices["min_fuel_bypass_condensing"] == pytest.approx((4.25, 1.4))
    assert vertices["max_fuel_bypass_condensing"] == pytest.approx((21.25, 7.0))


def test_negative_electricity_prices_trigger_bypass_hp_and_tes_charge() -> None:
    # 12h scenario: hours 0..5 deeply negative EPEX (-60 EUR/MWh), hours 6..11 high (+130 EUR/MWh)
    params: dict[str, Any] = {
        "heat_demand_mw": [25.0] * 12,
        "elec_price_eur_per_mwh": [-60.0] * 6 + [130.0] * 6,
        "lhv_dry_mj_per_kg": 18.5,
        "moisture_fraction": 0.42,
        "dh_return_temp_c": 58.0,
        "dh_supply_temp_c": 85.0,
        "fuel_cost_eur_per_tonne": 35.0,
        "gate_fee_eur_per_tonne": 0.0,
        "fossil_fraction": 0.0,
        "fuel_min_mw": 15.0,
        "fuel_max_mw": 50.0,
        "hp_max_thermal_mw": 15.0,
        "tes_capacity_mwh": 150.0,
        "tes_initial_soc_mwh": 20.0,
        "tes_terminal_soc_mwh": 20.0,
        "tes_max_charge_mw": 35.0,
        "tes_max_discharge_mw": 35.0,
    }
    res = calculate_wte_biomass_chp_hub(params)
    lp_obj = _solve_reference_highs_lp(params, res)

    assert abs(res["economics"]["net_operating_cost_eur"] - lp_obj) < 1e-9
    # During negative prices, plant bypasses turbine (zero electric export), runs HP, and charges TES
    disp = res["dispatch"]
    assert math.fsum(disp["chp_bypass_heat_mw"][:6]) > 50.0
    assert math.fsum(disp["chp_electric_mw"][:6]) < 1e-6
    assert math.fsum(disp["hp_heat_mw"][:6]) > 30.0
    assert math.fsum(disp["tes_charge_mw"][:6]) > 50.0
    # During high positive prices, plant exports electricity and discharges TES
    assert math.fsum(disp["chp_electric_mw"][6:]) > 40.0
    assert math.fsum(disp["tes_discharge_mw"][6:]) > 40.0
    assert res["kpis"]["cost_savings_eur"] > 0.0
    assert res["kpis"]["turbine_bypass_during_negative_price_mwh"] > 50.0


def test_biomass_condensation_exceeds_95_to_105_pct_lhv_and_saves_ets_co2() -> None:
    # Wet wood-chip CHP (100% biogenic) with high winter DH load displacing natural-gas aux boiler
    params: dict[str, Any] = {
        "heat_demand_mw": [
            32.0,
            34.0,
            38.0,
            44.0,
            48.0,
            50.0,
            46.0,
            42.0,
            36.0,
            34.0,
            32.0,
            30.0,
        ]
        * 2,
        "elec_price_eur_per_mwh": [
            45.0,
            35.0,
            25.0,
            55.0,
            85.0,
            110.0,
            95.0,
            70.0,
            60.0,
            50.0,
            40.0,
            30.0,
        ]
        * 2,
        "lhv_dry_mj_per_kg": 18.5,
        "moisture_fraction": 0.48,
        "ash_dry_fraction": 0.02,
        "dh_return_temp_c": 44.0,
        "dh_supply_temp_c": 80.0,
        "boiler_efficiency": 0.89,
        "condensing_electric_efficiency": 0.325,
        "back_pressure_cm": 0.35,
        "power_loss_cv": 0.15,
        "fuel_min_mw": 20.0,
        "fuel_max_mw": 45.0,
        "fuel_cost_eur_per_tonne": 32.0,
        "gate_fee_eur_per_tonne": 0.0,
        "fossil_fraction": 0.0,
        "hp_max_thermal_mw": 14.0,
        "aux_boiler_max_mw": 35.0,
        "aux_fuel_cost_eur_per_mwh": 65.0,
        "ets_price_eur_per_tonne": 85.0,
        "tes_capacity_mwh": 140.0,
        "tes_initial_soc_mwh": 40.0,
        "tes_terminal_soc_mwh": 40.0,
    }
    res = calculate_wte_biomass_chp_hub(params)
    lp_obj = _solve_reference_highs_lp(params, res)

    assert abs(res["economics"]["net_operating_cost_eur"] - lp_obj) < 1e-9
    kpis = res["kpis"]
    assert kpis["optimized_primary_fuel_utilization_lhv_pct"] > 100.0
    assert kpis["fuel_utilization_gain_pp"] > 12.0
    assert kpis["recovered_total_latent_heat_mwh"] > 50.0
    assert kpis["fossil_ets_co2_savings_tonnes"] > 5.0
    assert kpis["aux_boiler_displaced_mwh"] > 20.0
    assert kpis["cost_savings_eur"] > 0.0
    assert res["emissions"]["optimized_chp_fossil_co2_tonnes"] == 0.0
    assert res["emissions"]["optimized_chp_biogenic_co2_tonnes"] > 0.0


# ---------------------------------------------------------------------------
# 3. Exact Slope Trick DP vs Independent Dense HiGHS LP Reference (>= 60 trials)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("seed", range(72))
def test_slope_trick_matches_highs_lp_to_1e_9_eur(seed: int) -> None:
    rng = random.Random(10_000 + seed)
    horizon = rng.choice([1, 2, 4, 8, 12, 18, 24, 32])

    # Exercise all challenging regimes systematically across seeds
    regime = seed % 9
    if regime == 0:
        # Deeply negative & volatile EPEX prices
        elec_prices = [rng.uniform(-120.0, 180.0) for _ in range(horizon)]
    elif regime == 1:
        # Constant identical prices -> maximum degenerate tie stress!
        const_p = rng.choice([-40.0, 0.0, 60.0])
        elec_prices = [const_p] * horizon
    elif regime == 2:
        # Exact gamma == 0 (full standby loss every step or alternating steps)
        elec_prices = [rng.uniform(-30.0, 140.0) for _ in range(horizon)]
    elif regime == 3:
        # Positive heat dump cost + negative prices (tests exact 2D box hull!)
        elec_prices = [rng.uniform(-150.0, 90.0) for _ in range(horizon)]
    else:
        elec_prices = [rng.uniform(-60.0, 160.0) for _ in range(horizon)]

    dt_series = [rng.choice([0.25, 0.5, 1.0, 1.5, 2.0]) for _ in range(horizon)]
    if regime == 2:
        loss_series = [
            1.0 if (t % 2 == 0 or seed % 2 == 0) else rng.uniform(0.0, 0.05)
            for t in range(horizon)
        ]
    elif regime == 4:
        loss_series = [0.0] * horizon
    else:
        loss_series = [rng.uniform(0.0, 0.08) for _ in range(horizon)]

    f_min = rng.uniform(0.0, 12.0)
    f_max = f_min + rng.uniform(15.0, 45.0)
    boiler_eff = rng.uniform(0.84, 0.92)
    cm = rng.uniform(0.25, 0.55)
    cv = rng.uniform(0.10, 0.22)
    eta_e_max_allowed = boiler_eff * (cm + cv) / (1.0 + cm) - 1e-4
    eta_e_cond = rng.uniform(0.18, min(0.32, eta_e_max_allowed))
    byp_eff = rng.uniform(0.75, boiler_eff)
    allow_bypass = rng.choice([True, True, False])
    max_byp_frac = rng.choice([0.3, 0.6, 1.0]) if allow_bypass else 0.0

    # Zero TES capacity on regime 5; asymmetric efficiencies otherwise
    if regime == 5:
        tes_cap = 0.0
        tes_min = 0.0
        tes_init = 0.0
        tes_term_min = 0.0
        tes_term_max = 0.0
        tes_ch_max = 0.0
        tes_dis_max = 0.0
    else:
        tes_cap = rng.uniform(20.0, 140.0)
        tes_min = rng.uniform(0.0, 0.25 * tes_cap)
        tes_init = rng.uniform(tes_min, tes_cap)
        tes_ch_max = rng.uniform(10.0, 35.0)
        tes_dis_max = rng.uniform(10.0, 35.0)
        if regime == 6:
            # Exact terminal equality (reachable via generous aux + ch/dis)
            tes_term_min = tes_min + rng.uniform(0.0, 0.4 * (tes_cap - tes_min))
            tes_term_max = tes_term_min
        else:
            tes_term_min = rng.uniform(tes_min, 0.6 * tes_cap)
            tes_term_max = rng.uniform(tes_term_min, tes_cap)

    eta_ch = rng.uniform(0.75, 1.0)
    eta_dis = rng.uniform(0.75, 1.0)

    # Ensure demand is feasible even on tight-capacity seeds
    aux_max = rng.uniform(25.0, 50.0)
    hp_max = rng.uniform(0.0, 18.0)
    max_chp_heat = (eta_e_cond / (cm + cv)) * f_max
    dem_cap = max_chp_heat + aux_max * 0.85
    demand = [rng.uniform(0.0, max(5.0, dem_cap)) for _ in range(horizon)]

    # If gamma == 0 on any step, E_pre = 0 -> tes_min must be 0 so [0, max_charge] stays feasible
    if any(lp >= 1.0 for lp in loss_series) and tes_cap > 0.0:
        tes_min = 0.0
        tes_init = max(tes_min, min(tes_cap, tes_init))
        max_1step = min(tes_cap, eta_ch * tes_ch_max * dt_series[-1])
        tes_term_min = min(tes_term_min, max_1step * 0.5)
        tes_term_max = max(tes_term_min, min(tes_term_max, max_1step))

    # For regime 6 exact terminal SoC, guarantee reachability by keeping horizon >= 2 or clamping
    if regime == 6 and tes_cap > 0.0:
        # Ensure reachable from tes_init even for short horizons
        max_reach_hi = min(
            tes_cap,
            tes_init + math.fsum(eta_ch * tes_ch_max * d for d in dt_series) * 0.5,
        )
        max_reach_lo = max(
            tes_min,
            tes_init
            * math.prod(
                gammas_val
                for gammas_val in [
                    0.0 if lp >= 1.0 else (1.0 - lp) ** d
                    for lp, d in zip(loss_series, dt_series)
                ]
            )
            - math.fsum((tes_dis_max / eta_dis) * d for d in dt_series) * 0.5,
        )
        if max_reach_lo <= max_reach_hi:
            target = max(max_reach_lo, min(max_reach_hi, tes_term_min))
            tes_term_min = target
            tes_term_max = target
        else:
            tes_term_min = tes_min
            tes_term_max = tes_cap

    is_wte = rng.choice([True, False])
    params: dict[str, Any] = {
        "heat_demand_mw": demand,
        "dt_hours": dt_series,
        "elec_price_eur_per_mwh": elec_prices,
        "ets_price_eur_per_tonne": [rng.uniform(40.0, 120.0) for _ in range(horizon)],
        "lhv_dry_mj_per_kg": [rng.uniform(13.0, 19.5) for _ in range(horizon)],
        "moisture_fraction": [rng.uniform(0.10, 0.48) for _ in range(horizon)],
        "dh_return_temp_c": [rng.uniform(38.0, 72.0) for _ in range(horizon)],
        "dh_supply_temp_c": [rng.uniform(75.0, 100.0) for _ in range(horizon)],
        "boiler_efficiency": boiler_eff,
        "condensing_electric_efficiency": eta_e_cond,
        "back_pressure_cm": cm,
        "power_loss_cv": cv,
        "allow_turbine_bypass": allow_bypass,
        "turbine_bypass_efficiency": byp_eff,
        "max_bypass_fraction": max_byp_frac,
        "fuel_min_mw": f_min,
        "fuel_max_mw": f_max,
        "fuel_cost_eur_per_tonne": 0.0 if is_wte else rng.uniform(20.0, 60.0),
        "gate_fee_eur_per_tonne": rng.uniform(30.0, 95.0) if is_wte else 0.0,
        "fossil_fraction": rng.uniform(0.35, 0.55) if is_wte else 0.0,
        "hp_max_thermal_mw": hp_max,
        "aux_boiler_max_mw": aux_max,
        "aux_fuel_cost_eur_per_mwh": rng.uniform(35.0, 90.0),
        "heat_dump_cost_eur_per_mwh": rng.uniform(0.5, 8.0) if regime == 3 else 0.0,
        "allow_heat_dump": False if regime == 7 else True,
        "elec_export_fee_eur_per_mwh": rng.uniform(0.0, 4.0),
        "hp_elec_grid_adder_eur_per_mwh": rng.uniform(0.0, 6.0),
        "tes_capacity_mwh": tes_cap,
        "tes_min_soc_mwh": tes_min,
        "tes_initial_soc_mwh": tes_init,
        "tes_terminal_min_soc_mwh": tes_term_min,
        "tes_terminal_max_soc_mwh": tes_term_max,
        "tes_max_charge_mw": tes_ch_max,
        "tes_max_discharge_mw": tes_dis_max,
        "tes_charge_efficiency": eta_ch,
        "tes_discharge_efficiency": eta_dis,
        "tes_standby_loss_per_hour": loss_series,
        "tes_charge_cost_eur_per_mwh": rng.uniform(0.0, 2.0),
        "tes_discharge_cost_eur_per_mwh": rng.uniform(0.0, 2.0),
    }
    if regime == 6 and tes_cap > 0.0:
        params["tes_terminal_soc_mwh"] = tes_term_min

    res = calculate_wte_biomass_chp_hub(params)
    lp_obj = _solve_reference_highs_lp(params, res)

    diag = res["solver_diagnostics"]
    opt_cost = res["economics"]["net_operating_cost_eur"]
    base_cost = res["baseline_economics"]["net_operating_cost_eur"]

    assert abs(opt_cost - lp_obj) < 1e-9, (
        f"seed={seed} regime={regime}: opt={opt_cost} vs lp={lp_obj}"
    )
    assert diag["dp_vs_economics_gap_eur"] < 1e-9
    assert diag["dispatch_vs_economics_gap_eur"] < 1e-9
    assert diag["baseline_dispatch_vs_economics_gap_eur"] < 1e-9
    assert diag["max_heat_balance_error_mw"] < 1e-9
    assert diag["max_tes_balance_error_mwh"] < 1e-9
    assert diag["baseline_max_heat_balance_error_mw"] < 1e-9
    assert diag["baseline_max_tes_balance_error_mwh"] < 1e-9
    assert opt_cost <= base_cost + 1e-9


def test_subnormal_tes_retention_matches_full_standby_loss() -> None:
    params = {
        "heat_demand_mw": [10.0, 20.0, 30.0],
        "dt_hours": [1.0, 1024.0, 1.0],
        "tes_initial_soc_mwh": 50.0,
        "tes_terminal_soc_mwh": 0.0,
    }
    complete_loss = calculate_wte_biomass_chp_hub(
        {**params, "tes_standby_loss_per_hour": [0.0, 1.0, 0.0]}
    )
    almost_complete_loss = calculate_wte_biomass_chp_hub(
        {**params, "tes_standby_loss_per_hour": [0.0, 0.5, 0.0]}
    )
    assert almost_complete_loss["solver_diagnostics"]["dp_vs_economics_gap_eur"] < 1e-8
    assert almost_complete_loss["economics"]["net_operating_cost_eur"] == pytest.approx(
        complete_loss["economics"]["net_operating_cost_eur"], abs=1e-8, rel=0.0
    )
    assert almost_complete_loss["dispatch"]["tes_soc_mwh"] == pytest.approx(
        complete_loss["dispatch"]["tes_soc_mwh"]
    )


def test_tiny_tes_retention_matches_highs_lp() -> None:
    # Retention factors of 1e-8 and 1e-11 are normal floats; dividing the stored
    # SoC back by them must not amplify rounding into a suboptimal schedule.
    params: dict[str, Any] = {
        "heat_demand_mw": [27.0, 2.0, 10.0],
        "elec_price_eur_per_mwh": [158.0, -45.0, 116.0],
        "tes_standby_loss_per_hour": [0.0, 1.0 - 1e-8, 1.0 - 1e-11],
        "tes_initial_soc_mwh": 24.0,
        "allow_heat_dump": False,
    }
    res = calculate_wte_biomass_chp_hub(params)
    assert res["solver_diagnostics"]["dp_vs_economics_gap_eur"] < 1e-9
    assert res["economics"]["net_operating_cost_eur"] == pytest.approx(
        _solve_reference_highs_lp(params, res), abs=1e-6, rel=0.0
    )


# ---------------------------------------------------------------------------
# 4. Tight-Capacity Baseline Fallback & Unconditional Dominance Tests
# ---------------------------------------------------------------------------
def test_baseline_capacity_fallback_tiers_preserve_dominance() -> None:
    # Demand exceeds CHP back-pressure + aux boiler alone, requiring direct condensation / HP
    # Tier 2 (direct condensation + bypass)
    params_tier2: dict[str, Any] = {
        "heat_demand_mw": [40.0, 42.0, 44.0, 40.0],
        "elec_price_eur_per_mwh": [60.0, 70.0, 50.0, 80.0],
        "lhv_dry_mj_per_kg": 18.5,
        "moisture_fraction": 0.45,
        "dh_return_temp_c": 42.0,
        "dh_supply_temp_c": 80.0,
        "fuel_min_mw": 10.0,
        "fuel_max_mw": 45.0,
        "aux_boiler_max_mw": 5.0,
        "hp_max_thermal_mw": 10.0,
        "tes_capacity_mwh": 10.0,
        "tes_initial_soc_mwh": 5.0,
        "tes_terminal_soc_mwh": 5.0,
        "tes_max_charge_mw": 5.0,
        "tes_max_discharge_mw": 5.0,
    }
    res2 = calculate_wte_biomass_chp_hub(params_tier2)
    assert res2["kpis"]["baseline_mode"] == "heat_following_with_direct_condensation"
    assert (
        res2["economics"]["net_operating_cost_eur"]
        <= res2["baseline_economics"]["net_operating_cost_eur"] + 1e-9
    )
    assert (
        abs(
            res2["economics"]["net_operating_cost_eur"]
            - _solve_reference_highs_lp(params_tier2, res2)
        )
        < 1e-9
    )

    # Tier 3 (requires HP as well to meet peak demand)
    params_tier3 = {**params_tier2, "heat_demand_mw": [50.0, 52.0, 50.0, 50.0]}
    res3 = calculate_wte_biomass_chp_hub(params_tier3)
    assert res3["kpis"]["baseline_mode"] == "heat_following_capacity_assisted"
    assert (
        res3["economics"]["net_operating_cost_eur"]
        <= res3["baseline_economics"]["net_operating_cost_eur"] + 1e-9
    )
    assert (
        abs(
            res3["economics"]["net_operating_cost_eur"]
            - _solve_reference_highs_lp(params_tier3, res3)
        )
        < 1e-9
    )


@pytest.mark.parametrize(
    "power_limits", [{}, {"tes_max_charge_mw": 20.0, "tes_max_discharge_mw": 20.0}]
)
def test_zero_capacity_tes_cannot_charge_or_discharge(
    power_limits: dict[str, float],
) -> None:
    result = calculate_wte_biomass_chp_hub(
        {
            "heat_demand_mw": [10.0] * 4,
            "elec_price_eur_per_mwh": [-100.0] * 4,
            "allow_heat_dump": False,
            "tes_capacity_mwh": 0.0,
            **power_limits,
        }
    )
    for key in ("dispatch", "baseline_dispatch"):
        assert result[key]["tes_soc_mwh"] == [0.0] * 5
        assert result[key]["tes_charge_mw"] == [0.0] * 4
        assert result[key]["tes_discharge_mw"] == [0.0] * 4


def test_baseline_can_meet_terminal_soc_with_reported_tes_cycling() -> None:
    params = {
        "heat_demand_mw": [0.0],
        "allow_heat_dump": False,
        "tes_capacity_mwh": 100.0,
        "tes_initial_soc_mwh": 50.0,
        "tes_terminal_soc_mwh": 40.0,
        "tes_standby_loss_per_hour": 0.0,
        "tes_charge_efficiency": 0.8,
        "tes_discharge_efficiency": 0.8,
    }
    result = calculate_wte_biomass_chp_hub(params)
    baseline = result["baseline_dispatch"]
    # Without a heat load or dump, equal flows with losses lower SoC by 10 MWh.
    assert baseline["tes_charge_mw"] == pytest.approx([200.0 / 9.0])
    assert baseline["tes_discharge_mw"] == pytest.approx(baseline["tes_charge_mw"])
    assert baseline["tes_soc_mwh"] == pytest.approx([50.0, 40.0])
    assert baseline["tes_simultaneous_cycle"] == [True]
    assert baseline["heat_dump_mw"] == [0.0]
    assert result["solver_diagnostics"]["baseline_max_heat_balance_error_mw"] < 1e-9
    assert result["solver_diagnostics"]["baseline_max_tes_balance_error_mwh"] < 1e-9


def test_no_dump_dispatch_reports_heat_dissipated_by_tes_cycling() -> None:
    result = calculate_wte_biomass_chp_hub(
        {
            "heat_demand_mw": [10.0],
            "elec_price_eur_per_mwh": [-120.0],
            "allow_heat_dump": False,
            "tes_capacity_mwh": 100.0,
            "tes_initial_soc_mwh": 50.0,
            "tes_terminal_soc_mwh": 50.0,
            "tes_standby_loss_per_hour": 0.0,
            "tes_charge_efficiency": 0.85,
            "tes_discharge_efficiency": 0.85,
        }
    )
    dispatch = result["dispatch"]
    assert dispatch["heat_dump_mw"] == [0.0]
    assert dispatch["tes_simultaneous_cycle"] == [True]
    assert result["economics"]["tes_simultaneous_cycle_steps"] == 1
    # With no SoC change or standby loss, all excess heat went into cycling.
    charged = dispatch["tes_charge_mw"][0]
    discharged = dispatch["tes_discharge_mw"][0]
    assert charged > discharged > 0.0
    assert dispatch["tes_simultaneous_cycle_mwh"] == pytest.approx([charged])
    assert dispatch["tes_simultaneous_cycle_loss_mwh"] == pytest.approx(
        [charged - discharged]
    )
    assert result["economics"]["tes_simultaneous_cycle_loss_mwh"] > 0.0
    assert result["baseline_dispatch"]["tes_simultaneous_cycle"] == [False]


@pytest.mark.parametrize(
    "extra",
    [
        {},
        {"tes_charge_efficiency": 1.0, "tes_discharge_efficiency": 1.0},
        {
            "tes_charge_efficiency": 1.0,
            "tes_discharge_efficiency": 1.0,
            "allow_heat_dump": False,
        },
    ],
    ids=["free-dump", "lossless-free-dump", "lossless-no-dump"],
)
def test_tes_does_not_cycle_when_one_way_flow_costs_the_same(
    extra: dict[str, Any],
) -> None:
    # Free dump absorbs heat at no cost and lossless cycling absorbs none, so
    # charging and discharging together never beats one-way flow here.
    params: dict[str, Any] = {
        "heat_demand_mw": [10.0] * 3,
        "elec_price_eur_per_mwh": [-120.0] * 3,
        **extra,
    }
    res = calculate_wte_biomass_chp_hub(params)
    dispatch = res["dispatch"]
    assert dispatch["tes_simultaneous_cycle"] == [False] * 3
    assert res["economics"]["tes_simultaneous_cycle_steps"] == 0
    assert all(
        min(q_ch, q_dis) == 0.0
        for q_ch, q_dis in zip(dispatch["tes_charge_mw"], dispatch["tes_discharge_mw"])
    )
    assert res["economics"]["net_operating_cost_eur"] == pytest.approx(
        _solve_reference_highs_lp(params, res), abs=1e-6, rel=0.0
    )


def test_tes_cycles_only_when_one_way_schedules_cost_more() -> None:
    rng = random.Random(308)
    cycling_cases = 0
    for _ in range(60):
        horizon = rng.randint(1, 3)
        cap = rng.uniform(10.0, 120.0)
        params: dict[str, Any] = {
            "heat_demand_mw": [
                rng.choice([0.0, rng.uniform(0.0, 60.0)]) for _ in range(horizon)
            ],
            "elec_price_eur_per_mwh": [
                rng.uniform(-200.0, 200.0) for _ in range(horizon)
            ],
            "allow_heat_dump": rng.random() < 0.5,
            "heat_dump_cost_eur_per_mwh": rng.choice([0.0, 5.0]),
            "tes_capacity_mwh": cap,
            "tes_initial_soc_mwh": rng.uniform(0.0, cap),
            "tes_terminal_soc_mwh": rng.uniform(0.0, cap),
            "tes_standby_loss_per_hour": rng.choice([0.0, 0.002, 0.3]),
            "tes_charge_efficiency": rng.choice([1.0, rng.uniform(0.6, 1.0)]),
            "tes_discharge_efficiency": rng.choice([1.0, rng.uniform(0.6, 1.0)]),
            "tes_max_charge_mw": rng.uniform(5.0, 40.0),
            "tes_max_discharge_mw": rng.uniform(5.0, 40.0),
        }
        try:
            res = calculate_wte_biomass_chp_hub(params)
        except ValueError:
            continue
        lp_obj = _solve_reference_highs_lp(params, res)
        tol = 1e-9 * max(1.0, abs(lp_obj))
        assert res["economics"]["net_operating_cost_eur"] == pytest.approx(
            lp_obj, abs=tol, rel=0.0
        )
        if any(res["dispatch"]["tes_simultaneous_cycle"]):
            cycling_cases += 1
            one_way_obj = _solve_reference_highs_lp(params, res, one_way_tes=True)
            assert one_way_obj > lp_obj + tol
    assert cycling_cases > 0


def test_grate_mass_throughput_limit_firing_diagram_and_bunker_tracking() -> None:
    params: dict[str, Any] = {
        "heat_demand_mw": [20.0, 22.0, 24.0, 20.0],
        "lhv_dry_mj_per_kg": 14.5,
        "moisture_fraction": [0.25, 0.35, 0.45, 0.30],
        "fuel_min_mw": 5.0,
        "fuel_max_mw": 50.0,
        "fuel_max_tph": 12.0,
        "bunker_capacity_tonnes": 5000.0,
        "bunker_min_tonnes": 200.0,
        "bunker_initial_tonnes": 2500.0,
        "waste_delivery_tph": 10.0,
    }
    res = calculate_wte_biomass_chp_hub(params)
    assert (
        abs(
            res["economics"]["net_operating_cost_eur"]
            - _solve_reference_highs_lp(params, res)
        )
        < 1e-9
    )
    for t in range(4):
        assert res["dispatch"]["fuel_mass_tph"][t] <= 12.0 + 1e-9
    assert res["bunker"]["within_bounds"] is True
    assert len(res["bunker"]["inventory_tonnes"]) == 5


# ---------------------------------------------------------------------------
# 5. >= 200 Randomized Fuzz Trials (Unconditional Dominance & Invariants)
# ---------------------------------------------------------------------------
def test_randomized_fuzz_220_trials_invariants() -> None:
    rng = random.Random(308_2026)
    for trial in range(220):
        horizon = rng.choice([1, 3, 6, 12, 24])
        dt_series = [rng.choice([0.25, 0.5, 1.0]) for _ in range(horizon)]
        elec_prices = [rng.uniform(-100.0, 200.0) for _ in range(horizon)]
        f_min = rng.uniform(0.0, 10.0)
        f_max = f_min + rng.uniform(15.0, 40.0)
        tes_cap = rng.choice([0.0, rng.uniform(15.0, 120.0)])
        tes_min = 0.0 if tes_cap == 0.0 else rng.uniform(0.0, 0.2 * tes_cap)
        tes_init = tes_min if tes_cap == 0.0 else rng.uniform(tes_min, tes_cap)
        loss = rng.choice([0.0, 1.0, rng.uniform(0.001, 0.15)])
        if loss >= 1.0 and tes_cap > 0.0:
            tes_min = 0.0
            tes_init = rng.uniform(0.0, tes_cap)
        aux_max = rng.uniform(25.0, 60.0)
        demand = [rng.uniform(0.0, 40.0) for _ in range(horizon)]

        params: dict[str, Any] = {
            "heat_demand_mw": demand,
            "dt_hours": dt_series,
            "elec_price_eur_per_mwh": elec_prices,
            "lhv_dry_mj_per_kg": rng.uniform(12.5, 19.5),
            "moisture_fraction": rng.uniform(0.05, 0.48),
            "dh_return_temp_c": rng.uniform(35.0, 72.0),
            "dh_supply_temp_c": rng.uniform(75.0, 105.0),
            "fuel_min_mw": f_min,
            "fuel_max_mw": f_max,
            "fuel_cost_eur_per_tonne": rng.uniform(0.0, 50.0),
            "gate_fee_eur_per_tonne": rng.uniform(0.0, 90.0),
            "fossil_fraction": rng.uniform(0.0, 0.6),
            "hp_max_thermal_mw": rng.uniform(0.0, 20.0),
            "aux_boiler_max_mw": aux_max,
            "tes_capacity_mwh": tes_cap,
            "tes_min_soc_mwh": tes_min,
            "tes_initial_soc_mwh": tes_init,
            "tes_terminal_min_soc_mwh": tes_min,
            "tes_terminal_max_soc_mwh": tes_cap,
            "tes_max_charge_mw": 25.0 if tes_cap > 0.0 else 0.0,
            "tes_max_discharge_mw": 25.0 if tes_cap > 0.0 else 0.0,
            "tes_charge_efficiency": rng.uniform(0.75, 1.0),
            "tes_discharge_efficiency": rng.uniform(0.75, 1.0),
            "tes_standby_loss_per_hour": loss,
        }
        res = calculate_wte_biomass_chp_hub(params)
        diag = res["solver_diagnostics"]
        opt_cost = res["economics"]["net_operating_cost_eur"]
        base_cost = res["baseline_economics"]["net_operating_cost_eur"]

        assert math.isfinite(opt_cost) and math.isfinite(base_cost)
        assert opt_cost <= base_cost + 1e-9, (
            f"trial={trial}: opt={opt_cost} > base={base_cost}"
        )
        assert diag["dp_vs_economics_gap_eur"] < 1e-9
        assert diag["dispatch_vs_economics_gap_eur"] < 1e-9
        assert diag["baseline_dispatch_vs_economics_gap_eur"] < 1e-9
        assert diag["max_heat_balance_error_mw"] < 1e-9
        assert diag["max_tes_balance_error_mwh"] < 1e-9
        assert diag["baseline_max_heat_balance_error_mw"] < 1e-9
        assert diag["baseline_max_tes_balance_error_mwh"] < 1e-9

        soc = res["dispatch"]["tes_soc_mwh"]
        assert abs(soc[0] - tes_init) < 1e-9
        for val in soc:
            assert tes_min - 1e-9 <= val <= tes_cap + 1e-9


# ---------------------------------------------------------------------------
# 6. Annual 8,760h & 35,040-Step (15-min MTU) Zero-Drift Stress Runs
# ---------------------------------------------------------------------------
def test_annual_8760h_zero_drift_stress_run() -> None:
    horizon = 8760
    demand = [
        26.0
        + 14.0 * math.cos(2.0 * math.pi * t / 8760.0)
        + 5.0 * math.sin(2.0 * math.pi * t / 24.0)
        for t in range(horizon)
    ]
    elec_prices = [
        55.0
        + 45.0 * math.sin(2.0 * math.pi * t / 24.0)
        - (95.0 if (t % 168 in (12, 13, 14, 15)) else 0.0)
        for t in range(horizon)
    ]
    t_ret = [48.0 + 14.0 * math.cos(2.0 * math.pi * t / 8760.0) for t in range(horizon)]
    moisture = [
        0.34 + 0.08 * math.sin(2.0 * math.pi * t / 8760.0) for t in range(horizon)
    ]

    res = calculate_wte_biomass_chp_hub(
        {
            "heat_demand_mw": demand,
            "dt_hours": 1.0,
            "elec_price_eur_per_mwh": elec_prices,
            "dh_return_temp_c": t_ret,
            "dh_supply_temp_c": 85.0,
            "lhv_dry_mj_per_kg": 16.5,
            "moisture_fraction": moisture,
            "tes_capacity_mwh": 160.0,
            "tes_initial_soc_mwh": 50.0,
            "tes_terminal_soc_mwh": 50.0,
            "tes_standby_loss_per_hour": 0.004,
        }
    )
    diag = res["solver_diagnostics"]
    assert res["kpis"]["horizon_steps"] == 8760
    assert diag["renormalization_count"] >= 4
    assert diag["dp_vs_economics_gap_eur"] < 1e-7
    assert (
        diag["dp_vs_economics_gap_eur"] / max(1.0, abs(diag["economics_cost_eur"]))
        < 1e-13
    )
    assert diag["dispatch_vs_economics_gap_eur"] < 1e-8
    assert diag["baseline_dispatch_vs_economics_gap_eur"] < 1e-8
    assert diag["max_heat_balance_error_mw"] < 1e-9
    assert diag["max_tes_balance_error_mwh"] < 1e-9
    assert (
        res["economics"]["net_operating_cost_eur"]
        <= res["baseline_economics"]["net_operating_cost_eur"] + 1e-9
    )
    assert res["kpis"]["cost_savings_eur"] > 0.0
    assert res["kpis"]["recovered_total_latent_heat_mwh"] > 0.0
    assert (
        res["kpis"]["elec_and_gate_fee_net_margin_eur"]
        > res["kpis"]["baseline_elec_and_gate_fee_net_margin_eur"]
    )


def test_annual_35040_step_15min_mtu_zero_drift_stress_run() -> None:
    horizon = 35040
    demand = [
        24.0
        + 12.0 * math.cos(2.0 * math.pi * t / horizon)
        + 4.0 * math.sin(2.0 * math.pi * t / 96.0)
        for t in range(horizon)
    ]
    elec_prices = [
        50.0
        + 40.0 * math.sin(2.0 * math.pi * t / 96.0)
        - (85.0 if (t % 672 in range(48, 60)) else 0.0)
        for t in range(horizon)
    ]

    res = calculate_wte_biomass_chp_hub(
        {
            "heat_demand_mw": demand,
            "dt_hours": 0.25,
            "elec_price_eur_per_mwh": elec_prices,
            "dh_return_temp_c": 52.0,
            "dh_supply_temp_c": 85.0,
            "lhv_dry_mj_per_kg": 17.0,
            "moisture_fraction": 0.40,
            "tes_capacity_mwh": 150.0,
            "tes_initial_soc_mwh": 40.0,
            "tes_terminal_soc_mwh": 40.0,
            "tes_standby_loss_per_hour": 0.008,
        }
    )
    diag = res["solver_diagnostics"]
    assert res["kpis"]["horizon_steps"] == 35040
    assert res["kpis"]["horizon_hours"] == pytest.approx(8760.0, rel=1e-12)
    assert diag["renormalization_count"] >= 8
    assert diag["dp_vs_economics_gap_eur"] < 1e-7
    assert (
        diag["dp_vs_economics_gap_eur"] / max(1.0, abs(diag["economics_cost_eur"]))
        < 1e-13
    )
    assert diag["dispatch_vs_economics_gap_eur"] < 1e-8
    assert diag["baseline_dispatch_vs_economics_gap_eur"] < 1e-8
    assert diag["max_heat_balance_error_mw"] < 1e-9
    assert diag["max_tes_balance_error_mwh"] < 1e-9
    assert (
        res["economics"]["net_operating_cost_eur"]
        <= res["baseline_economics"]["net_operating_cost_eur"] + 1e-9
    )
    assert res["kpis"]["cost_savings_eur"] > 0.0


# ---------------------------------------------------------------------------
# 7. Exhaustive Validation, Caller Immutability, & AST Purity Checks
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "bad_params",
    [
        {},
        {"heat_demand_mw": []},
        {"heat_demand_mw": "not-a-seq"},
        {"heat_demand_mw": [-1.0]},
        {"heat_demand_mw": [math.nan]},
        {"heat_demand_mw": [math.inf]},
        {"heat_demand_mw": [-math.inf]},
        {"heat_demand_mw": [True]},
        {"heat_demand_mw": [10.0, 20.0], "elec_price_eur_per_mwh": [50.0]},
        {"heat_demand_mw": [10.0], "dt_hours": 0.0},
        {"heat_demand_mw": [10.0], "dt_hours": -1.0},
        {"heat_demand_mw": [10.0], "dt_hours": True},
        {"heat_demand_mw": [10.0], "moisture_fraction": 1.0},
        {"heat_demand_mw": [10.0], "moisture_fraction": -0.1},
        {"heat_demand_mw": [10.0], "lhv_dry_mj_per_kg": 1.0, "moisture_fraction": 0.9},
        {"heat_demand_mw": [10.0], "dh_return_temp_c": 90.0, "dh_supply_temp_c": 80.0},
        {"heat_demand_mw": [10.0], "boiler_efficiency": 1.2},
        {
            "heat_demand_mw": [10.0],
            "condensing_electric_efficiency": 0.50,
            "boiler_efficiency": 0.85,
            "back_pressure_cm": 0.35,
            "power_loss_cv": 0.15,
        },
        {"heat_demand_mw": [10.0], "allow_turbine_bypass": "yes"},
        {"heat_demand_mw": [10.0], "allow_heat_dump": 1},
        {"heat_demand_mw": [10.0], "tes_capacity_mwh": -5.0},
        {
            "heat_demand_mw": [10.0],
            "tes_capacity_mwh": 50.0,
            "tes_initial_soc_mwh": 60.0,
        },
        {
            "heat_demand_mw": [10.0],
            "tes_capacity_mwh": 50.0,
            "tes_terminal_min_soc_mwh": 40.0,
            "tes_terminal_max_soc_mwh": 30.0,
        },
        {"heat_demand_mw": [10.0], "tes_charge_efficiency": 0.0},
        {"heat_demand_mw": [10.0], "tes_discharge_efficiency": 1.1},
        {"heat_demand_mw": [10.0], "tes_standby_loss_per_hour": 1.2},
        {"heat_demand_mw": [10.0], "fuel_min_mw": 40.0, "fuel_max_mw": 20.0},
        {
            "heat_demand_mw": [10.0],
            "fuel_min_mw": 25.0,
            "fuel_max_mw": 40.0,
            "fuel_max_tph": 1.0,
        },
        {
            "heat_demand_mw": [500.0],
            "fuel_max_mw": 20.0,
            "aux_boiler_max_mw": 10.0,
            "hp_max_thermal_mw": 5.0,
            "tes_max_discharge_mw": 5.0,
        },
        {
            "heat_demand_mw": [10.0],
            "tes_capacity_mwh": 100.0,
            "tes_initial_soc_mwh": 0.0,
            "tes_terminal_soc_mwh": 100.0,
            "tes_max_charge_mw": 5.0,
        },
    ],
)
def test_validation_rejects_invalid_and_infeasible_inputs(
    bad_params: dict[str, Any],
) -> None:
    with pytest.raises(ValueError):
        calculate_wte_biomass_chp_hub(bad_params)


def test_validation_non_mapping_and_thermo_helpers() -> None:
    with pytest.raises(ValueError):
        calculate_wte_biomass_chp_hub("invalid")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        saturation_vapor_pressure_kpa(math.nan)
    with pytest.raises(ValueError):
        flue_gas_dew_point_c(0.0)
    with pytest.raises(ValueError):
        flue_gas_dew_point_c(1.0)
    with pytest.raises(ValueError):
        flue_gas_dew_point_c(0.5, 600.0)
    with pytest.raises(ValueError):
        calculate_fuel_lhv_and_flue_gas({"moisture_fraction": True})


def test_caller_input_immutability() -> None:
    params: dict[str, Any] = {
        "heat_demand_mw": [20.0, 30.0, 25.0, 18.0],
        "elec_price_eur_per_mwh": [-20.0, 80.0, 110.0, 40.0],
        "moisture_fraction": [0.30, 0.35, 0.40, 0.32],
        "dh_return_temp_c": [48.0, 55.0, 62.0, 50.0],
        "dh_supply_temp_c": [82.0, 85.0, 88.0, 82.0],
    }
    snapshot = copy.deepcopy(params)
    _ = calculate_wte_biomass_chp_hub(params)
    assert params == snapshot


def test_ast_purity_stdlib_only_and_zero_bare_sum() -> None:
    module_path = (
        Path(__file__).resolve().parents[3]
        / "app"
        / "services"
        / "calculations"
        / "wte_biomass_chp_hub.py"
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
    banned_calls = {"sum", "open", "print", "eval", "exec", "__import__"}

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name in allowed_imports, f"Disallowed import: {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            assert node.module in allowed_imports, (
                f"Disallowed from-import: {node.module}"
            )
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            assert node.func.id not in banned_calls, (
                f"Disallowed builtin call: {node.func.id}"
            )
