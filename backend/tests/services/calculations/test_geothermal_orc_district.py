"""Unit, LP-parity, fuzz, validation, and annual stress tests for geothermal_orc_district."""

from __future__ import annotations

import ast
import copy
import inspect
import math
import random
from typing import Any, cast

import numpy as np
import pytest
from scipy.optimize import linprog  # type: ignore[import-untyped]

from app.services.calculations import geothermal_orc_district as mod
from app.services.calculations.geothermal_orc_district import (
    compute_brine_properties,
    compute_orc_and_dh_performance,
    compute_reservoir_drawdown,
    compute_wellbore_hydraulics,
    optimize_geothermal_orc_dispatch,
)


# ---------------------------------------------------------------------------
# Independent dense LP oracle (scipy.optimize.linprog / HiGHS)
# ---------------------------------------------------------------------------
def _solve_independent_dense_lp(payload: dict[str, Any]) -> float:
    """Solve the multi-horizon geothermal+ORC+boiler+TES LP independently via HiGHS.

    Constructs the full dense constraint matrix directly from raw segment flow
    variables (q_orc, q_ser, q_dh), aux_hp, aux_boiler, TES charge/discharge,
    and TES state-of-charge S_t without using the Slope Trick DP.
    """
    doublet, orc, dh, aux, tes, econ, _ = mod._parse_configs(payload)
    ts = payload["time_series"]
    demand_mw = [float(x) for x in ts["heat_demand_mw_th"]]
    horizon = len(demand_mw)
    elec_prices = [float(x) for x in ts["electricity_price_eur_per_mwh"]]

    def _expand(val: Any, default: float) -> list[float]:
        if val is None:
            return [default] * horizon
        if isinstance(val, (list, tuple)):
            return [float(x) for x in val]
        return [float(val)] * horizon

    ambient_temps = _expand(ts.get("ambient_temp_c"), 10.0)
    dt_list = _expand(ts.get("dt_hours"), 1.0)
    dh_sup = _expand(ts.get("dh_supply_temp_c"), 85.0)
    dh_ret = _expand(ts.get("dh_return_temp_c"), 50.0)
    brine_t = _expand(ts.get("brine_prod_temp_c"), doublet.production_temp_c)
    gas_p = _expand(ts.get("gas_price_eur_per_mwh"), econ.gas_price_eur_per_mwh)

    segments = mod._build_flow_segments(doublet)
    k_count = len(segments)
    retention_base = 1.0 - tes.standby_loss_per_hour
    gammas = [
        0.0 if retention_base == 0.0 else (retention_base ** dt_list[t])
        for t in range(horizon)
    ]

    # Decision vector layout per step t:
    #   [q_orc_0..K-1, q_ser_0..K-1, q_dh_0..K-1, aux_hp_mwh, aux_boiler_mwh, c_mwh, d_mwh, s_next]
    stride = 3 * k_count + 5
    n_vars = horizon * stride

    c_obj = np.zeros(n_vars, dtype=np.float64)
    bounds: list[tuple[float, float]] = [(0.0, 0.0)] * n_vars

    a_ub_rows: list[np.ndarray] = []
    b_ub_vals: list[float] = []
    a_eq_rows: list[np.ndarray] = []
    b_eq_vals: list[float] = []

    for t in range(horizon):
        dt = dt_list[t]
        model = mod._build_step_supply_model(
            dt_hours=dt,
            elec_price=elec_prices[t],
            gas_price=gas_p[t],
            t_ambient_c=ambient_temps[t],
            t_brine_in_c=brine_t[t],
            t_dh_supply_c=dh_sup[t],
            t_dh_return_c=dh_ret[t],
            doublet=doublet,
            orc=orc,
            dh=dh,
            aux=aux,
            econ=econ,
            segments=segments,
        )
        base = t * stride
        idx_hp = base + 3 * k_count
        idx_boiler = idx_hp + 1
        idx_c = idx_hp + 2
        idx_d = idx_hp + 3
        idx_s = idx_hp + 4

        # Flow segment variables
        for k, seg in enumerate(segments):
            i_orc = base + k
            i_ser = base + k_count + k
            i_dh = base + 2 * k_count + k

            c_orc = model.seg_cost_orc_eur_per_m3_h[k]
            c_ser = model.seg_cost_ser_eur_per_m3_h[k]
            c_dh = model.seg_cost_dh_eur_per_m3_h[k]

            if math.isfinite(c_orc):
                c_obj[i_orc] = c_orc * dt
                bounds[i_orc] = (0.0, seg.delta_q_m3_h)
            else:
                bounds[i_orc] = (0.0, 0.0)

            if math.isfinite(c_ser):
                c_obj[i_ser] = c_ser * dt
                bounds[i_ser] = (0.0, seg.delta_q_m3_h)
            else:
                bounds[i_ser] = (0.0, 0.0)

            if math.isfinite(c_dh):
                c_obj[i_dh] = c_dh * dt
                bounds[i_dh] = (0.0, seg.delta_q_m3_h)
            else:
                bounds[i_dh] = (0.0, 0.0)

            # q_orc + q_ser + q_dh <= delta_q_m3_h
            row_cap = np.zeros(n_vars, dtype=np.float64)
            row_cap[i_orc] = 1.0
            row_cap[i_ser] = 1.0
            row_cap[i_dh] = 1.0
            a_ub_rows.append(row_cap)
            b_ub_vals.append(seg.delta_q_m3_h)

        # Auxiliary HP & boiler
        c_obj[idx_hp] = model.aux_hp_total_cost_per_mwh_th
        bounds[idx_hp] = (0.0, model.aux_hp_cap_mwh_th)
        c_obj[idx_boiler] = model.aux_boiler_total_cost_per_mwh_th
        bounds[idx_boiler] = (0.0, model.aux_boiler_cap_mwh_th)

        # TES charge, discharge, state
        c_obj[idx_c] = tes.throughput_cost_eur_per_mwh_th
        bounds[idx_c] = (0.0, tes.max_charge_mw_th * dt)
        c_obj[idx_d] = tes.throughput_cost_eur_per_mwh_th
        bounds[idx_d] = (0.0, tes.max_discharge_mw_th * dt)

        if t == horizon - 1:
            bounds[idx_s] = (tes.terminal_min_soc_mwh_th, tes.terminal_max_soc_mwh_th)
        else:
            bounds[idx_s] = (tes.min_soc_mwh_th, tes.capacity_mwh_th)

        # Thermal balance: sum_k (h_ser * q_ser + h_dh * q_dh) * dt + aux_hp + aux_boiler + d - c == demand * dt
        row_th = np.zeros(n_vars, dtype=np.float64)
        for k in range(k_count):
            row_th[base + k_count + k] = model.ser_heat_mw_per_m3_h * dt
            row_th[base + 2 * k_count + k] = model.dh_heat_mw_per_m3_h * dt
        row_th[idx_hp] = 1.0
        row_th[idx_boiler] = 1.0
        row_th[idx_d] = 1.0
        row_th[idx_c] = -1.0
        a_eq_rows.append(row_th)
        b_eq_vals.append(demand_mw[t] * dt)

        # TES SoC transition: s_next - gamma * s_prev - eta_c * c + (1/eta_d) * d == 0
        row_soc = np.zeros(n_vars, dtype=np.float64)
        row_soc[idx_s] = 1.0
        row_soc[idx_c] = -tes.charge_efficiency
        row_soc[idx_d] = 1.0 / tes.discharge_efficiency
        rhs_soc = 0.0
        if t == 0:
            rhs_soc = gammas[0] * tes.initial_soc_mwh_th
        else:
            prev_s_idx = (t - 1) * stride + 3 * k_count + 4
            row_soc[prev_s_idx] = -gammas[t]
        a_eq_rows.append(row_soc)
        b_eq_vals.append(rhs_soc)

    res = linprog(
        c=c_obj,
        A_ub=np.vstack(a_ub_rows) if a_ub_rows else None,
        b_ub=np.array(b_ub_vals, dtype=np.float64) if b_ub_vals else None,
        A_eq=np.vstack(a_eq_rows),
        b_eq=np.array(b_eq_vals, dtype=np.float64),
        bounds=bounds,
        method="highs",
        options={
            "primal_feasibility_tolerance": 1e-10,
            "dual_feasibility_tolerance": 1e-10,
        },
    )
    assert res.success, f"Independent HiGHS LP failed: {res.message}"
    return float(res.fun)


# ---------------------------------------------------------------------------
# Helper to verify physical invariants on any dispatch result
# ---------------------------------------------------------------------------
def _assert_dispatch_invariants(
    payload: dict[str, Any], result: dict[str, Any]
) -> None:
    horizon = int(result["horizon_steps"])
    opt = result["optimized"]
    base = result["baseline"]
    kpis = result["kpis"]

    assert math.isfinite(float(opt["total_cost_eur"]))
    assert math.isfinite(float(base["total_cost_eur"]))
    assert float(opt["total_cost_eur"]) <= float(base["total_cost_eur"]) + 1e-9
    assert float(kpis["net_savings_eur"]) >= -1e-9
    assert float(opt["economics"]["parity_error_eur"]) < 1e-9
    assert float(base["economics"]["parity_error_eur"]) < 1e-9
    assert float(kpis["dispatch_economics_parity_error_eur"]) < 1e-9

    doublet_cfg = payload.get("doublet", {})
    t_inj_min = float(doublet_cfg.get("min_reinjection_temp_c", 55.0))
    assert float(kpis["min_reinjection_temp_c"]) >= t_inj_min - 1e-12

    tes_cfg = payload.get("tes", {})
    s_min = float(tes_cfg.get("min_soc_mwh_th", 0.0))
    s_cap = float(tes_cfg.get("capacity_mwh_th", 40.0))
    t_min = float(
        tes_cfg.get("terminal_min_soc_mwh_th")
        if tes_cfg.get("terminal_min_soc_mwh_th") is not None
        else s_min
    )
    t_max = float(
        tes_cfg.get("terminal_max_soc_mwh_th")
        if tes_cfg.get("terminal_max_soc_mwh_th") is not None
        else s_cap
    )
    assert t_min - 1e-7 <= float(base["soc_terminal_mwh_th"]) <= t_max + 1e-7

    if "dispatch" not in opt:
        return

    disp = opt["dispatch"]
    soc = disp["soc_mwh_th"]
    dt_list = disp["dt_hours"]
    assert len(soc) == horizon + 1
    assert t_min - 1e-7 <= float(soc[-1]) <= t_max + 1e-7

    demand_mw = payload["time_series"]["heat_demand_mw_th"]
    eta_c = float(tes_cfg.get("charge_efficiency", 0.96))
    eta_d = float(tes_cfg.get("discharge_efficiency", 0.96))
    loss_h = float(tes_cfg.get("standby_loss_per_hour", 0.002))
    ret_base = 1.0 - loss_h

    for t in range(horizon):
        dt = float(dt_list[t])
        s_t = float(soc[t])
        s_next = float(soc[t + 1])
        assert s_min - 1e-7 <= s_t <= s_cap + 1e-7
        assert s_min - 1e-7 <= s_next <= s_cap + 1e-7
        gamma = 0.0 if ret_base == 0.0 else (ret_base**dt)
        c_mw = float(disp["tes_charge_mw_th"][t])
        d_mw = float(disp["tes_discharge_mw_th"][t])
        assert c_mw >= -1e-12 and d_mw >= -1e-12
        expected_next = gamma * s_t + eta_c * c_mw * dt - (d_mw * dt) / eta_d
        assert abs(s_next - expected_next) < 1e-7

        supply_mw = math.fsum(
            (
                float(disp["geothermal_heat_mw_th"][t]),
                float(disp["aux_boiler_heat_mw_th"][t]),
                float(disp["aux_hp_heat_mw_th"][t]),
            )
        )
        assert abs((supply_mw + d_mw - c_mw) - float(demand_mw[t])) < 1e-7
        assert float(disp["reinjection_temp_c"][t]) >= t_inj_min - 1e-12


# ---------------------------------------------------------------------------
# 1. AST Purity, No bare sum(), & Caller Immutability
# ---------------------------------------------------------------------------
def test_module_ast_purity_and_no_bare_sum() -> None:
    source = inspect.getsource(mod)
    tree = ast.parse(source)

    allowed_imports = {
        "__future__",
        "collections.abc",
        "dataclasses",
        "heapq",
        "math",
        "typing",
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name in allowed_imports, f"Forbidden import: {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            assert node.module in allowed_imports, (
                f"Forbidden from-import: {node.module}"
            )
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                assert node.func.id != "sum", "Bare sum() is forbidden; use math.fsum"
                assert node.func.id not in {
                    "open",
                    "print",
                    "eval",
                    "exec",
                    "__import__",
                    "compile",
                    "input",
                }, f"Forbidden builtin call: {node.func.id}"


def test_caller_immutability_across_all_public_entrypoints() -> None:
    brine_in: dict[str, object] = {"temperature_c": 120.0, "salinity_ppm": 150_000.0}
    brine_snap = copy.deepcopy(brine_in)
    compute_brine_properties(brine_in)
    assert brine_in == brine_snap

    hyd_in: dict[str, object] = {
        "flow_rate_m3_h": 200.0,
        "static_pressure_drop_bar": 10.0,
    }
    hyd_snap = copy.deepcopy(hyd_in)
    compute_wellbore_hydraulics(hyd_in)
    assert hyd_in == hyd_snap

    dd_in: dict[str, object] = {
        "initial_production_temp_c": 130.0,
        "reinjection_temp_c": 60.0,
        "min_reinjection_temp_c": 55.0,
        "horizon_years": 25,
    }
    dd_snap = copy.deepcopy(dd_in)
    compute_reservoir_drawdown(dd_in)
    assert dd_in == dd_snap

    perf_in: dict[str, object] = {
        "flow_rate_m3_h": 180.0,
        "cogeneration_mode": "series",
        "t_brine_in_c": 135.0,
        "t_ambient_c": 12.0,
    }
    perf_snap = copy.deepcopy(perf_in)
    compute_orc_and_dh_performance(perf_in)
    assert perf_in == perf_snap

    dispatch_in: dict[str, Any] = {
        "time_series": {
            "heat_demand_mw_th": [8.0, 12.0, 15.0, 10.0],
            "electricity_price_eur_per_mwh": [120.0, -30.0, 90.0, 45.0],
            "ambient_temp_c": [5.0, 8.0, 15.0, 10.0],
            "dt_hours": [1.0, 0.5, 2.0, 1.0],
        },
        "doublet": {"production_temp_c": 135.0, "max_flow_rate_m3_h": 200.0},
        "orc": {"cogeneration_mode": "parallel"},
        "tes": {"capacity_mwh_th": 30.0, "initial_soc_mwh_th": 10.0},
    }
    dispatch_snap = copy.deepcopy(dispatch_in)
    optimize_geothermal_orc_dispatch(dispatch_in)
    assert dispatch_in == dispatch_snap


# ---------------------------------------------------------------------------
# 2. Brine Thermophysics, Wellbore Hydraulics, & Reservoir Drawdown
# ---------------------------------------------------------------------------
def test_brine_properties_physical_accuracy_and_monotonicity() -> None:
    pure_20 = compute_brine_properties(
        {"temperature_c": 20.0, "salinity_ppm": 0.0, "pressure_mpa": 0.1}
    )
    assert pure_20["density_kg_m3"] == pytest.approx(997.1, abs=3.0)
    assert pure_20["specific_heat_kj_kg_k"] == pytest.approx(4.184, abs=0.02)
    assert pure_20["volumetric_heat_capacity_kwh_m3_k"] == pytest.approx(
        pure_20["volumetric_heat_capacity_kj_m3_k"] / 3600.0, rel=1e-12
    )

    pure_100 = compute_brine_properties(
        {"temperature_c": 100.0, "salinity_ppm": 0.0, "pressure_mpa": 10.0}
    )
    saline_100 = compute_brine_properties(
        {"temperature_c": 100.0, "salinity_ppm": 200_000.0, "pressure_mpa": 10.0}
    )
    hot_saline = compute_brine_properties(
        {"temperature_c": 160.0, "salinity_ppm": 200_000.0, "pressure_mpa": 10.0}
    )

    assert pure_100["density_kg_m3"] == pytest.approx(963.0, abs=5.0)
    assert saline_100["density_kg_m3"] > pure_100["density_kg_m3"] + 120.0
    assert saline_100["specific_heat_kj_kg_k"] < pure_100["specific_heat_kj_kg_k"]
    assert hot_saline["density_kg_m3"] < saline_100["density_kg_m3"]
    assert saline_100["salinity_mass_fraction"] == pytest.approx(0.2, rel=1e-12)


def test_wellbore_hydraulics_cubic_esp_and_derivative() -> None:
    zero = compute_wellbore_hydraulics({"flow_rate_m3_h": 0.0})
    assert zero["esp_power_kw"] == 0.0
    assert zero["hydraulic_power_kw"] == 0.0
    assert zero["specific_pumping_energy_kwh_per_m3"] == 0.0

    # Pure cubic regime: doubling flow multiplies ESP power by 8
    q1 = compute_wellbore_hydraulics(
        {
            "flow_rate_m3_h": 100.0,
            "static_pressure_drop_bar": 0.0,
            "reservoir_resistance_bar_per_m3_h": 0.0,
            "friction_coeff_bar_per_m3_h2": 0.0004,
            "esp_efficiency": 0.70,
        }
    )
    q2 = compute_wellbore_hydraulics(
        {
            "flow_rate_m3_h": 200.0,
            "static_pressure_drop_bar": 0.0,
            "reservoir_resistance_bar_per_m3_h": 0.0,
            "friction_coeff_bar_per_m3_h2": 0.0004,
            "esp_efficiency": 0.70,
        }
    )
    assert q2["esp_power_kw"] == pytest.approx(8.0 * q1["esp_power_kw"], rel=1e-12)

    # Full quadratic pressure drop + finite-difference verification of marginal ESP power
    base_params: dict[str, object] = {
        "flow_rate_m3_h": 185.0,
        "static_pressure_drop_bar": 9.5,
        "reservoir_resistance_bar_per_m3_h": 0.14,
        "friction_coeff_bar_per_m3_h2": 0.00031,
        "esp_efficiency": 0.66,
    }
    res = compute_wellbore_hydraulics(base_params)
    assert res["total_pressure_drop_bar"] == pytest.approx(
        res["static_pressure_drop_bar"]
        + res["reservoir_pressure_drop_bar"]
        + res["friction_pressure_drop_bar"],
        rel=1e-12,
    )
    assert res["esp_power_mw"] == pytest.approx(res["esp_power_kw"] / 1000.0, rel=1e-12)

    eps = 1e-4
    p_plus = compute_wellbore_hydraulics(
        {**base_params, "flow_rate_m3_h": 185.0 + eps}
    )["esp_power_kw"]
    p_minus = compute_wellbore_hydraulics(
        {**base_params, "flow_rate_m3_h": 185.0 - eps}
    )["esp_power_kw"]
    assert res["marginal_esp_power_kw_per_m3_h"] == pytest.approx(
        (p_plus - p_minus) / (2.0 * eps), rel=1e-8
    )


def test_reservoir_drawdown_gringarten_and_exponential() -> None:
    gr = compute_reservoir_drawdown(
        {
            "initial_production_temp_c": 135.0,
            "reinjection_temp_c": 60.0,
            "min_reinjection_temp_c": 55.0,
            "horizon_years": 30,
            "model": "gringarten",
            "well_spacing_m": 1100.0,
            "aquifer_thickness_m": 50.0,
            "nominal_flow_rate_m3_h": 220.0,
            "thermal_dispersion_years": 10.0,
        }
    )
    temps = gr["production_temp_c"]
    assert isinstance(temps, list)
    assert len(temps) == 31
    t_bt = float(gr["breakthrough_year"])  # type: ignore[arg-type]
    assert t_bt > 0.0
    for y in range(len(temps)):
        ty = float(temps[y])
        assert 60.0 <= ty <= 135.0
        if float(y) <= t_bt:
            assert ty == pytest.approx(135.0, abs=1e-12)
        if y > 0:
            assert ty <= float(temps[y - 1]) + 1e-12
    assert float(gr["end_of_life_temp_c"]) < 135.0  # type: ignore[arg-type]

    exp_res = compute_reservoir_drawdown(
        {
            "initial_production_temp_c": 120.0,
            "reinjection_temp_c": 55.0,
            "min_reinjection_temp_c": 55.0,
            "horizon_years": 20,
            "model": "exponential",
            "breakthrough_year": 10.0,
            "decay_time_constant_years": 15.0,
        }
    )
    exp_temps = exp_res["production_temp_c"]
    assert isinstance(exp_temps, list)
    assert float(exp_temps[10]) == pytest.approx(120.0, abs=1e-12)
    expected_y20 = 55.0 + (120.0 - 55.0) * math.exp(-10.0 / 15.0)
    assert float(exp_temps[20]) == pytest.approx(expected_y20, rel=1e-12)


# ---------------------------------------------------------------------------
# 3. Binary ORC & Direct DH / Heat-Pump Boost Physics
# ---------------------------------------------------------------------------
def test_orc_ambient_sensitivity_parallel_vs_series_and_hp_boost() -> None:
    cold = cast(
        dict[str, Any],
        compute_orc_and_dh_performance(
            {
                "flow_rate_m3_h": 200.0,
                "orc_flow_fraction": 1.0,
                "cogeneration_mode": "parallel",
                "t_brine_in_c": 145.0,
                "t_inj_min_c": 58.0,
                "t_ambient_c": -5.0,
            }
        ),
    )
    warm = cast(
        dict[str, Any],
        compute_orc_and_dh_performance(
            {
                "flow_rate_m3_h": 200.0,
                "orc_flow_fraction": 1.0,
                "cogeneration_mode": "parallel",
                "t_brine_in_c": 145.0,
                "t_inj_min_c": 58.0,
                "t_ambient_c": 32.0,
            }
        ),
    )
    assert float(cold["orc_electrical_efficiency"]) > float(
        warm["orc_electrical_efficiency"]
    )
    assert float(cold["orc_gross_electricity_mw_e"]) > float(
        warm["orc_gross_electricity_mw_e"]
    )
    assert cold["reinjection_floor_respected"] is True
    assert float(cold["reinjection_temp_c"]) >= 58.0 - 1e-12

    # Series cogeneration extracts both ORC power and DH heat from the same brine
    series = cast(
        dict[str, Any],
        compute_orc_and_dh_performance(
            {
                "flow_rate_m3_h": 200.0,
                "cogeneration_mode": "series",
                "t_brine_in_c": 150.0,
                "t_inj_min_c": 55.0,
                "t_ambient_c": 10.0,
                "t_dh_supply_c": 85.0,
                "t_dh_return_c": 50.0,
            }
        ),
    )
    assert float(series["orc_gross_electricity_mw_e"]) > 0.0
    assert float(series["dh_heat_delivered_mw_th"]) > 0.0
    assert series["reinjection_floor_respected"] is True
    assert float(series["reinjection_temp_c"]) >= 55.0 - 1e-12

    # Heat-pump boost activates when T_dh_supply + pinch > T_brine_in
    boosted = cast(
        dict[str, Any],
        compute_orc_and_dh_performance(
            {
                "flow_rate_m3_h": 150.0,
                "orc_flow_fraction": 0.0,
                "cogeneration_mode": "parallel",
                "t_brine_in_c": 72.0,
                "t_inj_min_c": 40.0,
                "t_dh_supply_c": 90.0,
                "t_dh_return_c": 55.0,
                "hx_effectiveness": 1.0,
                "hp_boost_enabled": True,
            }
        ),
    )
    assert boosted["hp_boost_active"] is True
    assert float(boosted["hp_boost_cop"]) > 1.2
    assert float(boosted["hp_boost_electricity_mw_e"]) > 0.0
    # Exact 1st-law energy conservation when hx_effectiveness == 1.0
    assert float(boosted["dh_heat_delivered_mw_th"]) == pytest.approx(
        float(boosted["brine_thermal_extracted_mw_th"])
        + float(boosted["hp_boost_electricity_mw_e"]),
        rel=1e-12,
    )

    # Disabling HP boost when T_brine < T_dh_supply + pinch yields zero DH heat
    no_boost = cast(
        dict[str, Any],
        compute_orc_and_dh_performance(
            {
                "flow_rate_m3_h": 150.0,
                "orc_flow_fraction": 0.0,
                "t_brine_in_c": 72.0,
                "t_inj_min_c": 40.0,
                "t_dh_supply_c": 90.0,
                "t_dh_return_c": 55.0,
                "hp_boost_enabled": False,
            }
        ),
    )
    assert float(no_boost["dh_heat_delivered_mw_th"]) == 0.0

    # Zero flow edge case
    idle = cast(
        dict[str, Any],
        compute_orc_and_dh_performance(
            {"flow_rate_m3_h": 0.0, "cogeneration_mode": "series"}
        ),
    )
    assert float(idle["dh_heat_delivered_mw_th"]) == 0.0
    assert float(idle["orc_gross_electricity_mw_e"]) == 0.0
    assert float(idle["overall_chp_efficiency"]) == 0.0


# ---------------------------------------------------------------------------
# 4. Exact Slope Trick DP vs Independent Dense HiGHS LP (>= 80 randomized trials)
# ---------------------------------------------------------------------------
def _make_random_trial_payload(rng: random.Random, trial_idx: int) -> dict[str, Any]:
    horizon = rng.randint(4, 36)
    mode = "series" if trial_idx % 2 == 1 else "parallel"
    orc_enabled = trial_idx % 9 != 0
    zero_gamma = trial_idx % 8 == 0
    zero_tes = trial_idx % 13 == 0

    t_inj_min = rng.uniform(40.0, 62.0)
    # Periodically test HP-boost regime (T_dh_supply > T_brine)
    if trial_idx % 5 == 0:
        t_brine = rng.uniform(t_inj_min + 12.0, 95.0)
        t_dh_ret = rng.uniform(35.0, 50.0)
        t_dh_sup = rng.uniform(t_brine + 2.0, min(125.0, t_brine + 25.0))
    else:
        t_brine = rng.uniform(t_inj_min + 22.0, 165.0)
        t_dh_ret = rng.uniform(35.0, 52.0)
        t_dh_sup = rng.uniform(t_dh_ret + 15.0, min(95.0, t_brine - 8.0))

    dt_choices = [0.25, 0.5, 1.0, 1.5, 2.0, 3.0]
    dt_hours = [rng.choice(dt_choices) for _ in range(horizon)]
    demand_mw = [rng.uniform(0.0, 22.0) for _ in range(horizon)]
    # Mix negative, zero, and high positive EPEX spot prices
    elec_prices: list[float] = []
    for _ in range(horizon):
        bucket = rng.random()
        if bucket < 0.25:
            elec_prices.append(rng.uniform(-120.0, -1.0))
        elif bucket < 0.35:
            elec_prices.append(0.0)
        else:
            elec_prices.append(rng.uniform(5.0, 280.0))

    ambient_temps = [rng.uniform(-10.0, 35.0) for _ in range(horizon)]
    gas_prices = [rng.uniform(20.0, 95.0) for _ in range(horizon)]

    if zero_tes:
        tes_cap = 0.0
        tes_min = 0.0
        tes_init = 0.0
        term_min = 0.0
        term_max = 0.0
        loss_h = 0.0
        p_c = 0.0
        p_d = 0.0
    else:
        tes_cap = rng.uniform(15.0, 90.0)
        tes_min = rng.uniform(0.0, 0.2 * tes_cap) if not zero_gamma else 0.0
        tes_init = rng.uniform(tes_min, tes_cap)
        p_c = rng.uniform(8.0, 25.0)
        p_d = rng.uniform(8.0, 25.0)
        if zero_gamma:
            loss_h = 1.0
            # Ensure terminal target is reachable in 1 step from 0 when gamma == 0
            max_last_charge = 0.85 * p_c * dt_hours[-1]
            term_max = min(tes_cap, max_last_charge)
            term_min = rng.uniform(0.0, 0.5 * term_max)
            if trial_idx % 16 == 0:
                term_max = term_min  # tight equality target under gamma == 0
        else:
            loss_h = rng.choice([0.0, 0.002, 0.01, 0.05, 0.15])
            # Guarantee terminal target is reachable by choosing inside conservative window
            if trial_idx % 4 == 0:
                # Tight equality terminal target
                mid = rng.uniform(
                    tes_min, min(tes_cap, tes_min + 0.5 * p_c * dt_hours[-1])
                )
                term_min = mid
                term_max = mid
            else:
                term_min = tes_min
                term_max = tes_cap

    return {
        "time_series": {
            "heat_demand_mw_th": demand_mw,
            "electricity_price_eur_per_mwh": elec_prices,
            "ambient_temp_c": ambient_temps,
            "dt_hours": dt_hours,
            "dh_supply_temp_c": t_dh_sup,
            "dh_return_temp_c": t_dh_ret,
            "brine_prod_temp_c": t_brine,
            "gas_price_eur_per_mwh": gas_prices,
        },
        "doublet": {
            "production_temp_c": t_brine,
            "min_reinjection_temp_c": t_inj_min,
            "max_flow_rate_m3_h": rng.uniform(100.0, 280.0),
            "salinity_ppm": rng.uniform(0.0, 240_000.0),
            "static_pressure_drop_bar": rng.uniform(2.0, 15.0),
            "reservoir_resistance_bar_per_m3_h": rng.uniform(0.05, 0.2),
            "friction_coeff_bar_per_m3_h2": rng.uniform(0.0001, 0.0005),
            "esp_efficiency": rng.uniform(0.55, 0.82),
            "flow_segments": rng.choice([4, 6, 8, 10]),
            "brine_vom_eur_per_m3": rng.uniform(0.0, 0.05),
        },
        "orc": {
            "enabled": orc_enabled,
            "cogeneration_mode": mode,
            "carnot_fraction": rng.uniform(0.35, 0.55),
            "cooling_parasitic_th_fraction": rng.uniform(0.0, 0.04),
            "vom_eur_per_mwh_e": rng.uniform(0.0, 6.0),
        },
        "district_heating": {
            "hx_effectiveness": rng.uniform(0.92, 1.0),
            "hp_boost_enabled": True,
        },
        "auxiliary": {
            "boiler_max_mw_th": 60.0,  # ensures feasibility across random demand + charging
            "boiler_efficiency": rng.uniform(0.85, 0.98),
            "boiler_vom_eur_per_mwh_th": rng.uniform(0.0, 3.0),
            "aux_hp_max_mw_th": rng.choice([0.0, 5.0, 12.0]),
            "aux_hp_cop": rng.uniform(2.4, 4.2),
            "aux_hp_vom_eur_per_mwh_th": rng.uniform(0.0, 2.0),
        },
        "tes": {
            "capacity_mwh_th": tes_cap,
            "min_soc_mwh_th": tes_min,
            "initial_soc_mwh_th": tes_init,
            "terminal_min_soc_mwh_th": term_min,
            "terminal_max_soc_mwh_th": term_max,
            "max_charge_mw_th": p_c,
            "max_discharge_mw_th": p_d,
            "charge_efficiency": rng.uniform(0.82, 1.0),
            "discharge_efficiency": rng.uniform(0.80, 1.0),
            "standby_loss_per_hour": loss_h,
            "throughput_cost_eur_per_mwh_th": rng.uniform(0.0, 1.5),
        },
        "economics": {
            "gas_price_eur_per_mwh": 45.0,
            "carbon_price_eur_per_tco2": rng.uniform(0.0, 140.0),
            "grid_import_fee_eur_per_mwh": rng.choice([0.0, 12.0, 30.0]),
        },
    }


def test_slope_trick_matches_independent_dense_highs_lp_100_trials() -> None:
    rng = random.Random(32601)
    max_abs_err = 0.0
    for trial in range(100):
        payload = _make_random_trial_payload(rng, trial)
        res = optimize_geothermal_orc_dispatch(payload)
        lp_cost = _solve_independent_dense_lp(payload)
        dp_cost = float(res["optimized"]["total_cost_eur"])  # type: ignore[index]
        err = abs(dp_cost - lp_cost)
        max_abs_err = max(max_abs_err, err)
        assert err < 1e-9, (
            f"Trial {trial} LP parity mismatch: dp={dp_cost}, lp={lp_cost}, err={err}"
        )
        _assert_dispatch_invariants(payload, res)
    assert max_abs_err < 1e-9


# ---------------------------------------------------------------------------
# 5. Targeted Regimes: Negative Prices, Scale Renormalization, Exact gamma == 0
# ---------------------------------------------------------------------------
def test_negative_epex_prices_curtail_orc_and_charge_tes() -> None:
    # Hours 0-2: negative EPEX prices -> ORC must curtail to 0, charge TES cheaply
    # Hours 3-5: high EPEX prices + high heat demand -> discharge TES & run ORC
    payload: dict[str, Any] = {
        "time_series": {
            "heat_demand_mw_th": [4.0, 4.0, 4.0, 18.0, 18.0, 18.0],
            "electricity_price_eur_per_mwh": [-60.0, -40.0, -20.0, 220.0, 240.0, 200.0],
            "ambient_temp_c": [8.0, 8.0, 8.0, 8.0, 8.0, 8.0],
        },
        "doublet": {"production_temp_c": 145.0, "max_flow_rate_m3_h": 220.0},
        "orc": {"enabled": True, "cogeneration_mode": "parallel"},
        "tes": {
            "capacity_mwh_th": 60.0,
            "initial_soc_mwh_th": 0.0,
            "max_charge_mw_th": 20.0,
            "max_discharge_mw_th": 20.0,
            "charge_efficiency": 0.95,
            "discharge_efficiency": 0.95,
            "standby_loss_per_hour": 0.001,
        },
        "auxiliary": {"boiler_max_mw_th": 30.0},
    }
    res = optimize_geothermal_orc_dispatch(payload)
    lp_cost = _solve_independent_dense_lp(payload)
    opt = cast(dict[str, Any], res["optimized"])
    kpis = cast(dict[str, Any], res["kpis"])
    assert abs(float(opt["total_cost_eur"]) - lp_cost) < 1e-9
    _assert_dispatch_invariants(payload, res)

    disp = cast(dict[str, Any], opt["dispatch"])
    # Negative price hours: zero ORC generation and positive TES charging
    for t in range(3):
        assert float(disp["orc_gross_mw_e"][t]) == pytest.approx(0.0, abs=1e-12)
    assert math.fsum(float(disp["tes_charge_mw_th"][t]) for t in range(3)) > 1.0
    # High price hours: TES discharges and ORC generates
    assert math.fsum(float(disp["tes_discharge_mw_th"][t]) for t in range(3, 6)) > 1.0
    assert float(kpis["orc_curtailed_hours"]) == pytest.approx(3.0, abs=1e-12)
    assert float(kpis["optimized_cost_eur"]) < float(kpis["baseline_cost_eur"])


def test_scale_renormalization_under_heavy_standby_loss_matches_lp() -> None:
    # 450 steps with standby_loss_per_hour = 0.6 -> gamma^450 ~ 1e-179 (triggers renormalization!)
    horizon = 450
    rng = random.Random(9988)
    payload: dict[str, Any] = {
        "time_series": {
            "heat_demand_mw_th": [rng.uniform(4.0, 18.0) for _ in range(horizon)],
            "electricity_price_eur_per_mwh": [
                rng.uniform(-30.0, 180.0) for _ in range(horizon)
            ],
            "ambient_temp_c": [rng.uniform(0.0, 25.0) for _ in range(horizon)],
            "dt_hours": 1.0,
        },
        "doublet": {
            "production_temp_c": 140.0,
            "max_flow_rate_m3_h": 200.0,
            "flow_segments": 4,
        },
        "orc": {"cogeneration_mode": "series"},
        "tes": {
            "capacity_mwh_th": 30.0,
            "min_soc_mwh_th": 1.0,
            "initial_soc_mwh_th": 10.0,
            "terminal_min_soc_mwh_th": 5.0,
            "terminal_max_soc_mwh_th": 5.0,
            "max_charge_mw_th": 15.0,
            "max_discharge_mw_th": 15.0,
            "charge_efficiency": 0.92,
            "discharge_efficiency": 0.90,
            "standby_loss_per_hour": 0.6,
        },
        "auxiliary": {"boiler_max_mw_th": 40.0},
    }
    res = optimize_geothermal_orc_dispatch(payload)
    lp_cost = _solve_independent_dense_lp(payload)
    assert abs(float(res["optimized"]["total_cost_eur"]) - lp_cost) < 1e-9  # type: ignore[index]
    _assert_dispatch_invariants(payload, res)


def test_exact_gamma_zero_with_nonzero_min_soc_and_tight_terminal() -> None:
    payload: dict[str, Any] = {
        "time_series": {
            "heat_demand_mw_th": [10.0, 16.0, 6.0, 12.0, 8.0],
            "electricity_price_eur_per_mwh": [100.0, -25.0, 180.0, 50.0, 140.0],
            "ambient_temp_c": [5.0, 10.0, 15.0, 12.0, 6.0],
            "dt_hours": [1.0, 2.0, 0.5, 1.0, 1.5],
        },
        "doublet": {"production_temp_c": 135.0, "max_flow_rate_m3_h": 200.0},
        "orc": {"cogeneration_mode": "series"},
        "tes": {
            "capacity_mwh_th": 25.0,
            "min_soc_mwh_th": 2.0,
            "initial_soc_mwh_th": 10.0,
            "terminal_min_soc_mwh_th": 4.0,
            "terminal_max_soc_mwh_th": 4.0,
            "max_charge_mw_th": 15.0,
            "max_discharge_mw_th": 15.0,
            "charge_efficiency": 0.90,
            "discharge_efficiency": 0.85,
            "standby_loss_per_hour": 1.0,  # exact gamma == 0
        },
        "auxiliary": {"boiler_max_mw_th": 40.0},
    }
    res = optimize_geothermal_orc_dispatch(payload)
    lp_cost = _solve_independent_dense_lp(payload)
    assert abs(float(res["optimized"]["total_cost_eur"]) - lp_cost) < 1e-9  # type: ignore[index]
    _assert_dispatch_invariants(payload, res)


def test_renormalize_commits_negative_slope_pieces_repro_1a_matches_lp() -> None:
    # Reproducer 1A: negative-slope discharge piece at t=0 decoupled during
    # renormalization must be committed (d[0] == 0.0) rather than silently discarded.
    payload: dict[str, Any] = {
        "time_series": {
            "heat_demand_mw_th": [10.0, 0.0, 0.0, 0.0],
            "electricity_price_eur_per_mwh": [-50.0, 100.0, 100.0, 100.0],
            "ambient_temp_c": [10.0, 10.0, 10.0, 10.0],
            "dt_hours": [0.001, 55.0, 55.0, 55.0],
        },
        "doublet": {"production_temp_c": 130.0, "max_flow_rate_m3_h": 220.0},
        "orc": {"enabled": False},
        "tes": {
            "capacity_mwh_th": 1000.0,
            "min_soc_mwh_th": 0.0,
            "initial_soc_mwh_th": 50.0,
            "max_charge_mw_th": 20.0,
            "max_discharge_mw_th": 20.0,
            "charge_efficiency": 0.96,
            "discharge_efficiency": 0.96,
            "standby_loss_per_hour": 0.99,
            "throughput_cost_eur_per_mwh_th": 5.0,
        },
        "auxiliary": {"boiler_max_mw_th": 25.0},
    }
    res = optimize_geothermal_orc_dispatch(payload)
    lp_cost = _solve_independent_dense_lp(payload)
    opt = cast(dict[str, Any], res["optimized"])
    base = cast(dict[str, Any], res["baseline"])
    disp = cast(dict[str, Any], opt["dispatch"])
    assert abs(float(opt["total_cost_eur"]) - lp_cost) < 1e-9
    assert float(opt["total_cost_eur"]) == pytest.approx(0.0, abs=1e-9)
    assert float(opt["total_cost_eur"]) <= float(base["total_cost_eur"]) + 1e-9
    assert float(disp["tes_discharge_mw_th"][0]) == pytest.approx(0.0, abs=1e-9)
    _assert_dispatch_invariants(payload, res)


def test_renormalize_commits_negative_slope_pieces_repro_1b_annual_and_15min() -> None:
    # Reproducer 1B (8,760h, standby_loss=0.10): decoupled negative-slope piece at t=0
    payload_8760: dict[str, Any] = {
        "time_series": {
            "heat_demand_mw_th": [10.0] + [0.0] * 8759,
            "electricity_price_eur_per_mwh": [-50.0] + [80.0] * 8759,
            "ambient_temp_c": 10.0,
            "dt_hours": 1.0,
        },
        "doublet": {"production_temp_c": 130.0, "max_flow_rate_m3_h": 220.0},
        "orc": {"enabled": False},
        "tes": {
            "capacity_mwh_th": 80.0,
            "min_soc_mwh_th": 0.0,
            "initial_soc_mwh_th": 40.0,
            "max_charge_mw_th": 15.0,
            "max_discharge_mw_th": 15.0,
            "charge_efficiency": 0.96,
            "discharge_efficiency": 0.96,
            "standby_loss_per_hour": 0.10,
            "throughput_cost_eur_per_mwh_th": 5.0,
        },
        "auxiliary": {"boiler_max_mw_th": 25.0},
    }
    res_8760 = optimize_geothermal_orc_dispatch(payload_8760)
    opt_8760 = cast(dict[str, Any], res_8760["optimized"])
    base_8760 = cast(dict[str, Any], res_8760["baseline"])
    disp_8760 = cast(dict[str, Any], opt_8760["dispatch"])
    assert (
        float(opt_8760["total_cost_eur"]) <= float(base_8760["total_cost_eur"]) + 1e-9
    )
    assert float(opt_8760["total_cost_eur"]) == pytest.approx(0.0, abs=1e-9)
    assert float(disp_8760["tes_discharge_mw_th"][0]) == pytest.approx(0.0, abs=1e-9)
    _assert_dispatch_invariants(payload_8760, res_8760)

    # Reproducer 1B (35,040-step 15-min MTU, standby_loss=0.08)
    payload_35040: dict[str, Any] = {
        "time_series": {
            "heat_demand_mw_th": [10.0] + [0.0] * 35_039,
            "electricity_price_eur_per_mwh": [-50.0] + [80.0] * 35_039,
            "ambient_temp_c": 10.0,
            "dt_hours": 0.25,
        },
        "doublet": {"production_temp_c": 130.0, "max_flow_rate_m3_h": 220.0},
        "orc": {"enabled": False},
        "tes": {
            "capacity_mwh_th": 80.0,
            "min_soc_mwh_th": 0.0,
            "initial_soc_mwh_th": 40.0,
            "max_charge_mw_th": 15.0,
            "max_discharge_mw_th": 15.0,
            "charge_efficiency": 0.96,
            "discharge_efficiency": 0.96,
            "standby_loss_per_hour": 0.08,
            "throughput_cost_eur_per_mwh_th": 5.0,
        },
        "auxiliary": {"boiler_max_mw_th": 25.0},
    }
    res_35040 = optimize_geothermal_orc_dispatch(payload_35040)
    opt_35040 = cast(dict[str, Any], res_35040["optimized"])
    base_35040 = cast(dict[str, Any], res_35040["baseline"])
    disp_35040 = cast(dict[str, Any], opt_35040["dispatch"])
    assert (
        float(opt_35040["total_cost_eur"]) <= float(base_35040["total_cost_eur"]) + 1e-9
    )
    assert float(opt_35040["total_cost_eur"]) == pytest.approx(0.0, abs=1e-9)
    assert float(disp_35040["tes_discharge_mw_th"][0]) == pytest.approx(0.0, abs=1e-9)
    _assert_dispatch_invariants(payload_35040, res_35040)


def test_renormalize_prevents_float64_overflow_repro_2() -> None:
    # Reproducer 2: extreme capacity (1e14) + repeated heavy-decay steps (dt=[0.0001, 52, 52, 52],
    # standby_loss=0.99) where naive hat_to_phys / factor and stored_slope / factor overflow to ±inf.
    payload: dict[str, Any] = {
        "time_series": {
            "heat_demand_mw_th": [1e12, 10.0, 10.0, 10.0],
            "electricity_price_eur_per_mwh": [120.0, 120.0, 120.0, 120.0],
            "ambient_temp_c": [10.0, 10.0, 10.0, 10.0],
            "dt_hours": [0.0001, 52.0, 52.0, 52.0],
        },
        "doublet": {"production_temp_c": 135.0, "max_flow_rate_m3_h": 200.0},
        "orc": {"enabled": True, "cogeneration_mode": "parallel"},
        "auxiliary": {"boiler_max_mw_th": 2e12},
        "tes": {
            "capacity_mwh_th": 1e14,
            "min_soc_mwh_th": 0.0,
            "initial_soc_mwh_th": 1e13,
            "max_charge_mw_th": 1e14,
            "max_discharge_mw_th": 1e14,
            "charge_efficiency": 0.95,
            "discharge_efficiency": 0.95,
            "standby_loss_per_hour": 0.99,
            "throughput_cost_eur_per_mwh_th": 2.0,
        },
    }
    res = optimize_geothermal_orc_dispatch(payload)
    opt = cast(dict[str, Any], res["optimized"])
    base = cast(dict[str, Any], res["baseline"])
    disp = cast(dict[str, Any], opt["dispatch"])

    opt_cost = float(opt["total_cost_eur"])
    base_cost = float(base["total_cost_eur"])
    assert math.isfinite(opt_cost)
    assert math.isfinite(base_cost)
    assert opt_cost <= base_cost + 1e-6 * max(1.0, abs(base_cost))
    assert float(opt["economics"]["parity_error_eur"]) < 1e-6 * max(1.0, abs(opt_cost))
    for s_val in disp["soc_mwh_th"]:
        assert math.isfinite(float(s_val))
        assert -1e-2 <= float(s_val) <= 1e14 + 1e-2
    for c_val, d_val in zip(disp["tes_charge_mw_th"], disp["tes_discharge_mw_th"]):
        assert math.isfinite(float(c_val)) and float(c_val) >= 0.0
        assert math.isfinite(float(d_val)) and float(d_val) >= 0.0


# ---------------------------------------------------------------------------
# 6. KPIs, LCOH, CO2, Zero-Demand & Options Edge Cases
# ---------------------------------------------------------------------------
def test_kpis_lcoh_and_avoided_co2_formulas() -> None:
    payload: dict[str, Any] = {
        "time_series": {
            "heat_demand_mw_th": [10.0] * 24,
            "electricity_price_eur_per_mwh": [110.0] * 24,
            "ambient_temp_c": [10.0] * 24,
        },
        "doublet": {"production_temp_c": 140.0, "max_flow_rate_m3_h": 220.0},
        "orc": {"enabled": True, "cogeneration_mode": "series"},
        "economics": {
            "capex_eur": 20_000_000.0,
            "fixed_om_eur_per_year": 500_000.0,
            "discount_rate": 0.05,
            "project_lifetime_years": 25,
        },
        "options": {"include_timeseries": False},
    }
    res = optimize_geothermal_orc_dispatch(payload)
    opt = cast(dict[str, Any], res["optimized"])
    kpis = cast(dict[str, Any], res["kpis"])
    assert "dispatch" not in opt
    _assert_dispatch_invariants(payload, res)

    # Verify exact LCOH formula
    r = 0.05
    n = 25
    crf = r * (1.0 + r) ** n / ((1.0 + r) ** n - 1.0)
    annual_scale = 8760.0 / 24.0
    annual_heat = 240.0 * annual_scale
    expected_lcoh = (
        20_000_000.0 * crf
        + 500_000.0
        + float(kpis["optimized_cost_eur"]) * annual_scale
    ) / annual_heat
    assert float(kpis["lcoh_eur_per_mwh_th"]) == pytest.approx(expected_lcoh, rel=1e-12)
    assert float(kpis["geothermal_heat_share_pct"]) > 90.0
    assert float(kpis["avoided_natural_gas_co2_tco2e"]) > 0.0
    assert float(kpis["orc_gross_electricity_mwh"]) > 0.0
    assert float(kpis["optimized_cost_eur"]) < float(kpis["baseline_cost_eur"])

    # Zero discount rate & zero heat demand (pure ORC electricity plant -> LCOH is None)
    pure_orc: dict[str, Any] = {
        "time_series": {
            "heat_demand_mw_th": [0.0, 0.0, 0.0, 0.0],
            "electricity_price_eur_per_mwh": [120.0, 120.0, 120.0, 120.0],
            "ambient_temp_c": 10.0,
        },
        "tes": {"capacity_mwh_th": 0.0, "initial_soc_mwh_th": 0.0},
        "economics": {"discount_rate": 0.0, "project_lifetime_years": 20},
    }
    pure_res = optimize_geothermal_orc_dispatch(pure_orc)
    pure_kpis = cast(dict[str, Any], pure_res["kpis"])
    assert pure_kpis["lcoh_eur_per_mwh_th"] is None
    assert float(pure_kpis["optimized_cost_eur"]) < 0.0
    _assert_dispatch_invariants(pure_orc, pure_res)


def test_forced_tes_peak_shaving_exceeding_max_supply_matches_lp() -> None:
    # Peak demand (28 MW) exceeds geothermal (~10 MW) + boiler (10 MW) = ~20 MW,
    # forcing TES pre-charging in hours 0-2 and forced discharge (delta_s_max < 0) in hours 3-4.
    payload: dict[str, Any] = {
        "time_series": {
            "heat_demand_mw_th": [5.0, 5.0, 6.0, 28.0, 26.0, 8.0],
            "electricity_price_eur_per_mwh": [90.0, -15.0, 70.0, 180.0, 150.0, 80.0],
            "ambient_temp_c": [2.0, 2.0, 3.0, 0.0, 1.0, 4.0],
            "dt_hours": [1.0, 1.0, 1.0, 1.0, 1.0, 1.0],
        },
        "doublet": {"production_temp_c": 125.0, "max_flow_rate_m3_h": 150.0},
        "orc": {"enabled": True, "cogeneration_mode": "parallel"},
        "auxiliary": {"boiler_max_mw_th": 10.0},
        "tes": {
            "capacity_mwh_th": 50.0,
            "min_soc_mwh_th": 2.0,
            "initial_soc_mwh_th": 2.0,
            "terminal_min_soc_mwh_th": 10.0,
            "terminal_max_soc_mwh_th": 10.0,
            "max_charge_mw_th": 15.0,
            "max_discharge_mw_th": 15.0,
            "charge_efficiency": 0.94,
            "discharge_efficiency": 0.91,
            "standby_loss_per_hour": 0.005,
        },
    }
    res = optimize_geothermal_orc_dispatch(payload)
    lp_cost = _solve_independent_dense_lp(payload)
    opt = cast(dict[str, Any], res["optimized"])
    assert abs(float(opt["total_cost_eur"]) - lp_cost) < 1e-9
    _assert_dispatch_invariants(payload, res)
    disp = cast(dict[str, Any], opt["dispatch"])
    assert float(disp["tes_discharge_mw_th"][3]) > 5.0
    assert float(disp["tes_discharge_mw_th"][4]) > 3.0


# ---------------------------------------------------------------------------
# 7. Annual 8,760h and 15-min MTU 35,040-Step Zero-Drift Stress Runs
# ---------------------------------------------------------------------------
def test_annual_8760h_zero_drift_stress_run() -> None:
    horizon = 8760
    demand: list[float] = []
    prices: list[float] = []
    ambient: list[float] = []
    dh_sup: list[float] = []
    for h in range(horizon):
        season = math.cos(2.0 * math.pi * (h - 360.0) / 8760.0)  # +1 winter, -1 summer
        diurnal = math.sin(2.0 * math.pi * (h % 24 - 6) / 24.0)
        t_amb = 11.0 - 9.0 * season + 4.0 * diurnal
        ambient.append(t_amb)
        demand.append(max(1.5, 11.0 + 8.5 * season + 2.5 * diurnal))
        dh_sup.append(75.0 + 12.0 * max(0.0, season))
        # Realistic EPEX with negative solar midday prices in summer weekends
        is_weekend = ((h // 24) % 7) >= 5
        if is_weekend and season < -0.2 and 11 <= (h % 24) <= 15:
            prices.append(-35.0)
        else:
            prices.append(75.0 + 45.0 * diurnal + 20.0 * season)

    payload: dict[str, Any] = {
        "time_series": {
            "heat_demand_mw_th": demand,
            "electricity_price_eur_per_mwh": prices,
            "ambient_temp_c": ambient,
            "dh_supply_temp_c": dh_sup,
            "dh_return_temp_c": 48.0,
        },
        "doublet": {
            "production_temp_c": 138.0,
            "min_reinjection_temp_c": 54.0,
            "max_flow_rate_m3_h": 230.0,
            "salinity_ppm": 140_000.0,
        },
        "orc": {"enabled": True, "cogeneration_mode": "series"},
        "tes": {
            "capacity_mwh_th": 80.0,
            "initial_soc_mwh_th": 20.0,
            "terminal_min_soc_mwh_th": 20.0,
            "terminal_max_soc_mwh_th": 80.0,
            "max_charge_mw_th": 20.0,
            "max_discharge_mw_th": 20.0,
            "charge_efficiency": 0.96,
            "discharge_efficiency": 0.95,
            "standby_loss_per_hour": 0.002,
        },
        "auxiliary": {"boiler_max_mw_th": 30.0},
    }
    res = optimize_geothermal_orc_dispatch(payload)
    assert res["horizon_steps"] == 8760
    assert float(res["total_hours"]) == pytest.approx(8760.0, abs=1e-9)  # type: ignore[arg-type]
    _assert_dispatch_invariants(payload, res)
    kpis = cast(dict[str, Any], res["kpis"])
    assert float(kpis["orc_curtailed_hours"]) > 0.0
    assert float(kpis["net_savings_eur"]) > 0.0
    assert float(kpis["avoided_natural_gas_co2_tco2e"]) > 0.0
    assert float(kpis["lcoh_eur_per_mwh_th"]) > 0.0


def test_15min_mtu_35040_step_zero_drift_stress_run() -> None:
    horizon = 35_040
    demand = [
        max(
            1.0,
            10.0
            + 7.0 * math.cos(2.0 * math.pi * i / horizon)
            + 2.0 * math.sin(2.0 * math.pi * (i % 96) / 96.0),
        )
        for i in range(horizon)
    ]
    prices = [
        -25.0
        if (i % 672) in range(520, 540)
        else 65.0 + 40.0 * math.sin(2.0 * math.pi * (i % 96) / 96.0)
        for i in range(horizon)
    ]
    ambient = [
        10.0 - 8.0 * math.cos(2.0 * math.pi * i / horizon) for i in range(horizon)
    ]

    payload: dict[str, Any] = {
        "time_series": {
            "heat_demand_mw_th": demand,
            "electricity_price_eur_per_mwh": prices,
            "ambient_temp_c": ambient,
            "dt_hours": 0.25,
        },
        "doublet": {
            "production_temp_c": 132.0,
            "max_flow_rate_m3_h": 210.0,
            "flow_segments": 6,
        },
        "orc": {"enabled": True, "cogeneration_mode": "parallel"},
        "tes": {
            "capacity_mwh_th": 60.0,
            "initial_soc_mwh_th": 15.0,
            "terminal_min_soc_mwh_th": 15.0,
            "terminal_max_soc_mwh_th": 15.0,
            "max_charge_mw_th": 18.0,
            "max_discharge_mw_th": 18.0,
            "charge_efficiency": 0.95,
            "discharge_efficiency": 0.94,
            "standby_loss_per_hour": 0.003,
        },
        "auxiliary": {"boiler_max_mw_th": 25.0},
    }
    res = optimize_geothermal_orc_dispatch(payload)
    assert res["horizon_steps"] == 35_040
    assert float(res["total_hours"]) == pytest.approx(8760.0, abs=1e-9)  # type: ignore[arg-type]
    _assert_dispatch_invariants(payload, res)
    assert float(res["kpis"]["orc_curtailed_hours"]) > 0.0  # type: ignore[index]


# ---------------------------------------------------------------------------
# 8. Randomized Property Fuzz Suite (>= 200 trials)
# ---------------------------------------------------------------------------
def test_randomized_fuzz_220_trials_all_invariants() -> None:
    rng = random.Random(326_2026)
    for trial in range(220):
        payload = _make_random_trial_payload(rng, trial)
        res = optimize_geothermal_orc_dispatch(payload)
        _assert_dispatch_invariants(payload, res)


# ---------------------------------------------------------------------------
# 9. Exhaustive Input Validation (NaN, ±Inf, bool, range, feasibility)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "bad_val", [float("nan"), float("inf"), float("-inf"), True, False, "10", None]
)
def test_rejects_nan_inf_bool_and_non_numeric_inputs(bad_val: object) -> None:
    with pytest.raises(ValueError):
        compute_brine_properties({"temperature_c": bad_val})
    with pytest.raises(ValueError):
        compute_wellbore_hydraulics({"flow_rate_m3_h": bad_val})
    with pytest.raises(ValueError):
        optimize_geothermal_orc_dispatch(
            {
                "time_series": {
                    "heat_demand_mw_th": [bad_val],
                    "electricity_price_eur_per_mwh": [50.0],
                    "ambient_temp_c": [10.0],
                }
            }
        )


def test_validation_ranges_modes_and_infeasibility() -> None:
    # Non-mapping inputs
    with pytest.raises(ValueError):
        compute_brine_properties("bad")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        compute_brine_properties({})
    with pytest.raises(ValueError):
        compute_wellbore_hydraulics({})
    with pytest.raises(ValueError):
        compute_reservoir_drawdown({"initial_production_temp_c": 120.0})
    with pytest.raises(ValueError):
        compute_reservoir_drawdown({"reinjection_temp_c": 60.0})

    # Silica scaling floor violation & invalid drawdown model
    with pytest.raises(ValueError, match="silica"):
        compute_reservoir_drawdown(
            {
                "initial_production_temp_c": 130.0,
                "reinjection_temp_c": 45.0,
                "min_reinjection_temp_c": 55.0,
            }
        )
    with pytest.raises(ValueError):
        compute_reservoir_drawdown(
            {
                "initial_production_temp_c": 60.0,
                "reinjection_temp_c": 65.0,
                "min_reinjection_temp_c": 55.0,
            }
        )
    with pytest.raises(ValueError):
        compute_reservoir_drawdown(
            {
                "initial_production_temp_c": 130.0,
                "reinjection_temp_c": 60.0,
                "model": "linear",
            }
        )
    with pytest.raises(ValueError):
        compute_reservoir_drawdown(
            {
                "initial_production_temp_c": 130.0,
                "reinjection_temp_c": 60.0,
                "horizon_years": True,
            }
        )

    # ORC/DH invalid modes & temperatures
    with pytest.raises(ValueError):
        compute_orc_and_dh_performance({"cogeneration_mode": "hybrid"})
    with pytest.raises(ValueError):
        compute_orc_and_dh_performance({"t_dh_supply_c": 50.0, "t_dh_return_c": 60.0})
    with pytest.raises(ValueError):
        compute_orc_and_dh_performance({"hp_boost_enabled": 1})

    # Dispatch structural validation
    with pytest.raises(ValueError):
        optimize_geothermal_orc_dispatch({})
    with pytest.raises(ValueError):
        optimize_geothermal_orc_dispatch({"time_series": {"heat_demand_mw_th": [10.0]}})
    with pytest.raises(ValueError):
        optimize_geothermal_orc_dispatch(
            {
                "time_series": {
                    "heat_demand_mw_th": [],
                    "electricity_price_eur_per_mwh": [],
                    "ambient_temp_c": [],
                }
            }
        )
    with pytest.raises(ValueError):
        optimize_geothermal_orc_dispatch(
            {
                "time_series": {
                    "heat_demand_mw_th": "123",
                    "electricity_price_eur_per_mwh": [50.0],
                    "ambient_temp_c": [10.0],
                }
            }
        )
    with pytest.raises(ValueError):
        optimize_geothermal_orc_dispatch(
            {
                "time_series": {
                    "heat_demand_mw_th": [10.0, 12.0],
                    "electricity_price_eur_per_mwh": [50.0],
                    "ambient_temp_c": [10.0, 10.0],
                }
            }
        )
    with pytest.raises(ValueError):
        optimize_geothermal_orc_dispatch(
            {
                "time_series": {
                    "heat_demand_mw_th": [10.0],
                    "electricity_price_eur_per_mwh": [50.0],
                    "ambient_temp_c": [10.0],
                    "dh_supply_temp_c": 45.0,
                    "dh_return_temp_c": 50.0,
                }
            }
        )
    with pytest.raises(ValueError):
        optimize_geothermal_orc_dispatch(
            {
                "time_series": {
                    "heat_demand_mw_th": [10.0],
                    "electricity_price_eur_per_mwh": [50.0],
                    "ambient_temp_c": [10.0],
                },
                "orc": {"cogeneration_mode": "invalid"},
            }
        )
    with pytest.raises(ValueError):
        optimize_geothermal_orc_dispatch(
            {
                "time_series": {
                    "heat_demand_mw_th": [10.0],
                    "electricity_price_eur_per_mwh": [50.0],
                    "ambient_temp_c": [10.0],
                },
                "tes": {
                    "capacity_mwh_th": 20.0,
                    "terminal_min_soc_mwh_th": 15.0,
                    "terminal_max_soc_mwh_th": 10.0,
                },
            }
        )

    # Infeasible demand > max supply + max TES discharge
    with pytest.raises(ValueError, match="Infeasible"):
        optimize_geothermal_orc_dispatch(
            {
                "time_series": {
                    "heat_demand_mw_th": [500.0],
                    "electricity_price_eur_per_mwh": [50.0],
                    "ambient_temp_c": [10.0],
                },
                "doublet": {"max_flow_rate_m3_h": 10.0},
                "auxiliary": {"boiler_max_mw_th": 5.0},
                "tes": {"capacity_mwh_th": 10.0, "max_discharge_mw_th": 5.0},
            }
        )

    # Infeasible terminal TES SoC (gamma > 0)
    with pytest.raises(ValueError, match="envelope"):
        optimize_geothermal_orc_dispatch(
            {
                "time_series": {
                    "heat_demand_mw_th": [5.0],
                    "electricity_price_eur_per_mwh": [50.0],
                    "ambient_temp_c": [10.0],
                },
                "tes": {
                    "capacity_mwh_th": 50.0,
                    "initial_soc_mwh_th": 0.0,
                    "terminal_min_soc_mwh_th": 40.0,
                    "max_charge_mw_th": 5.0,
                },
            }
        )

    # Infeasible terminal TES SoC (gamma == 0)
    with pytest.raises(ValueError, match="gamma==0"):
        optimize_geothermal_orc_dispatch(
            {
                "time_series": {
                    "heat_demand_mw_th": [5.0],
                    "electricity_price_eur_per_mwh": [50.0],
                    "ambient_temp_c": [10.0],
                },
                "tes": {
                    "capacity_mwh_th": 50.0,
                    "initial_soc_mwh_th": 40.0,
                    "terminal_min_soc_mwh_th": 30.0,
                    "max_charge_mw_th": 5.0,
                    "standby_loss_per_hour": 1.0,
                },
            }
        )
