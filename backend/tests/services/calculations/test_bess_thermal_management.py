"""Comprehensive unit, physics, LP cross-check, and stress tests for BESS TMS engine."""

from __future__ import annotations

import ast
import copy
import math
import pathlib
import random
from collections.abc import Mapping
from typing import Any

import numpy as np
import pytest
from scipy.integrate import solve_ivp  # type: ignore[import-untyped]
from scipy.optimize import linprog  # type: ignore[import-untyped]

from app.services.calculations import bess_thermal_management as btm
from app.services.calculations.bess_thermal_management import (
    CHEMISTRY_PRESETS,
    TMS_ARCHITECTURES,
    calculate_arrhenius_degradation_step,
    calculate_cell_heat_generation,
    calculate_internal_resistance_ohm,
    calculate_power_derating,
    calculate_tms_cop,
    evaluate_setpoint_tradeoff,
    get_chemistry_preset,
    get_tms_architecture_preset,
    optimize_thermal_precooling_schedule,
    simulate_bess_thermal_management,
    step_two_node_electro_thermal_ode,
)

# ---------------------------------------------------------------------------
# 1. AST Purity, Stdlib-Only, and Zero-Bare-sum() Checks
# ---------------------------------------------------------------------------
_ALLOWED_IMPORTS: frozenset[str] = frozenset(
    {
        "__future__",
        "collections.abc",
        "dataclasses",
        "heapq",
        "math",
        "typing",
    }
)


def test_module_ast_purity_stdlib_only_and_no_bare_sum() -> None:
    module_path = pathlib.Path(btm.__file__)
    source = module_path.read_text(encoding="utf-8")
    tree = ast.parse(source)

    imported: set[str] = set()
    bare_sum_lines: list[int] = []
    forbidden_calls: list[str] = []
    forbidden_names = {
        "open",
        "eval",
        "exec",
        "__import__",
        "print",
        "input",
    }

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.module is not None:
                imported.add(node.module)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id == "sum":
                bare_sum_lines.append(node.lineno)
            if node.func.id in forbidden_names:
                forbidden_calls.append(f"{node.func.id}@L{node.lineno}")

    assert imported <= _ALLOWED_IMPORTS, (
        f"Disallowed imports found: {imported - _ALLOWED_IMPORTS}"
    )
    assert not bare_sum_lines, f"Bare sum() calls found on lines: {bare_sum_lines}"
    assert not forbidden_calls, f"Forbidden calls found: {forbidden_calls}"


# ---------------------------------------------------------------------------
# 2. Chemistry & TMS Architecture Presets
# ---------------------------------------------------------------------------
def test_presets_and_aliases_and_overrides() -> None:
    assert set(CHEMISTRY_PRESETS) == {"lfp", "nmc_622", "nmc_811", "lto"}
    assert set(TMS_ARCHITECTURES) == {"liquid_cooled", "air_cooled"}

    assert get_chemistry_preset("LiFePO4") == get_chemistry_preset("lfp")
    assert get_chemistry_preset("NMC-622") == get_chemistry_preset("nmc_622")
    assert get_chemistry_preset("NMC811") == get_chemistry_preset("nmc_811")
    assert get_chemistry_preset("custom", {"ea_cal_j_per_mol": 28_000.0})[
        "ea_cal_j_per_mol"
    ] == pytest.approx(28_000.0)

    assert get_tms_architecture_preset("liquid") == get_tms_architecture_preset(
        "liquid_cooled"
    )
    assert get_tms_architecture_preset("air-cooled") == get_tms_architecture_preset(
        "air_cooled"
    )
    ovr = get_tms_architecture_preset("liquid_cooled", {"eta_carnot_cool": 0.45})
    assert ovr["eta_carnot_cool"] == pytest.approx(0.45)

    # Physical thermal-stability ordering: LTO > LFP > NMC_622 > NMC_811
    assert (
        CHEMISTRY_PRESETS["lto"]["t_runaway_onset_c"]
        > CHEMISTRY_PRESETS["lfp"]["t_runaway_onset_c"]
        > CHEMISTRY_PRESETS["nmc_622"]["t_runaway_onset_c"]
        > CHEMISTRY_PRESETS["nmc_811"]["t_runaway_onset_c"]
    )


# ---------------------------------------------------------------------------
# 3. Electro-Thermal Cell Physics (R_int, Joule + Entropic Heat, Derating)
# ---------------------------------------------------------------------------
def test_internal_resistance_temperature_and_soc_physics() -> None:
    r_25_mid = calculate_internal_resistance_ohm(
        {"temperature_c": 25.0, "soc": 0.5, "chemistry": "lfp"}
    )
    r_0_mid = calculate_internal_resistance_ohm(
        {"temperature_c": 0.0, "soc": 0.5, "chemistry": "lfp"}
    )
    r_45_mid = calculate_internal_resistance_ohm(
        {"temperature_c": 45.0, "soc": 0.5, "chemistry": "lfp"}
    )
    r_25_low_soc = calculate_internal_resistance_ohm(
        {"temperature_c": 25.0, "soc": 0.05, "chemistry": "lfp"}
    )
    r_25_high_soc = calculate_internal_resistance_ohm(
        {"temperature_c": 25.0, "soc": 0.95, "chemistry": "lfp"}
    )

    assert r_25_mid["temp_factor"] == pytest.approx(1.0, rel=1e-12)
    assert r_25_mid["soc_factor"] == pytest.approx(1.0, rel=1e-12)
    assert r_0_mid["r_int_ohm"] > r_25_mid["r_int_ohm"] > r_45_mid["r_int_ohm"]
    # U-shaped SoC resistance rise at both extremes
    assert r_25_low_soc["r_int_ohm"] > r_25_mid["r_int_ohm"]
    assert r_25_high_soc["r_int_ohm"] > r_25_mid["r_int_ohm"]

    # Explicit r_int_ref_ohm override
    r_ovr = calculate_internal_resistance_ohm(
        {"temperature_c": 25.0, "soc": 0.5, "r_int_ref_ohm": 0.05}
    )
    assert r_ovr["r_int_ohm"] == pytest.approx(0.05, rel=1e-12)


def test_cell_heat_generation_joule_and_reversible_entropic_sign() -> None:
    # At SoC = 0.8 for LFP, dU/dT > 0:
    # Charging (bess_dc_power_kw < 0, i_charge_a > 0) -> exothermic entropic (> 0)
    # Discharging (bess_dc_power_kw > 0, i_charge_a < 0) -> endothermic entropic (< 0)
    chg = calculate_cell_heat_generation(
        {
            "temperature_c": 25.0,
            "soc": 0.80,
            "bess_dc_power_kw": -1000.0,
            "chemistry": "lfp",
        }
    )
    dis = calculate_cell_heat_generation(
        {
            "temperature_c": 25.0,
            "soc": 0.80,
            "bess_dc_power_kw": 1000.0,
            "chemistry": "lfp",
        }
    )
    assert chg["joule_heat_kw"] == pytest.approx(dis["joule_heat_kw"], rel=1e-12)
    assert chg["joule_heat_kw"] > 0.0
    assert chg["entropic_heat_kw"] > 0.0
    assert dis["entropic_heat_kw"] == pytest.approx(-chg["entropic_heat_kw"], rel=1e-12)
    assert chg["total_cell_heat_kw"] == pytest.approx(
        chg["joule_heat_kw"] + chg["entropic_heat_kw"], rel=1e-12
    )

    # Direct i_charge_a + entropic override consistency
    direct = calculate_cell_heat_generation(
        {
            "temperature_c": 25.0,
            "soc": 0.80,
            "i_charge_a": chg["i_charge_a"],
            "entropic_coeff_v_per_k_cell": chg["du_dt_cell_v_per_k"],
            "chemistry": "lfp",
        }
    )
    assert direct["total_cell_heat_kw"] == pytest.approx(
        chg["total_cell_heat_kw"], rel=1e-12
    )


def test_power_derating_and_safety_envelopes_across_chemistries() -> None:
    # LFP at -5 C: charge fully blocked (plating protection), discharge still active
    lfp_cold = calculate_power_derating({"t_cell_c": -5.0, "chemistry": "lfp"})
    assert lfp_cold["charge_derating_factor"] == 0.0
    assert lfp_cold["discharge_derating_factor"] == pytest.approx(1.0)
    assert lfp_cold["plating_risk_active"] is True
    assert lfp_cold["thermal_warning_active"] is False

    # LFP at +5 C: 50% linear charge derating between 0 C and 10 C
    lfp_cool = calculate_power_derating({"t_cell_c": 5.0, "chemistry": "lfp"})
    assert lfp_cool["charge_derating_factor"] == pytest.approx(0.5, rel=1e-12)
    assert lfp_cool["plating_risk_active"] is True

    # LTO at -15 C: zero lithium plating, 100% charge & discharge
    lto_cold = calculate_power_derating({"t_cell_c": -15.0, "chemistry": "lto"})
    assert lto_cold["charge_derating_factor"] == pytest.approx(1.0)
    assert lto_cold["discharge_derating_factor"] == pytest.approx(1.0)
    assert lto_cold["plating_risk_active"] is False

    # NMC_811 at 50 C: charge blocked, discharge derated, thermal warning active
    nmc_hot = calculate_power_derating({"t_cell_c": 50.0, "chemistry": "nmc_811"})
    assert nmc_hot["charge_derating_factor"] == 0.0
    assert 0.0 < nmc_hot["discharge_derating_factor"] < 1.0
    assert nmc_hot["high_temp_derating_active"] is True
    assert nmc_hot["thermal_warning_active"] is True
    assert nmc_hot["runaway_margin_c"] == pytest.approx(85.0)


# ---------------------------------------------------------------------------
# 4. TMS Cooling & Heating COP Physics
# ---------------------------------------------------------------------------
def test_tms_cop_monotonicity_architecture_and_cold_climate_backup() -> None:
    temps = [-25.0, -10.0, 0.0, 15.0, 25.0, 35.0, 45.0]
    liq_cops = [
        calculate_tms_cop(
            {
                "t_ambient_c": t,
                "t_coolant_ref_c": 20.0,
                "tms_architecture": "liquid_cooled",
                "heating_mode": "heat_pump",
            }
        )
        for t in temps
    ]
    air_cops = [
        calculate_tms_cop(
            {
                "t_ambient_c": t,
                "t_coolant_ref_c": 20.0,
                "tms_architecture": "air_cooled",
                "heating_mode": "ptc",
            }
        )
        for t in temps
    ]

    # Cooling COP is non-increasing with ambient temperature
    for i in range(len(temps) - 1):
        assert liq_cops[i]["cop_cool"] >= liq_cops[i + 1]["cop_cool"]
        assert air_cops[i]["cop_cool"] >= air_cops[i + 1]["cop_cool"]

    # Liquid-cooled beats air-cooled at high summer ambient (+35..+45 C)
    assert liq_cops[-1]["cop_cool"] > air_cops[-1]["cop_cool"]
    assert liq_cops[-2]["cop_cool"] > air_cops[-2]["cop_cool"]

    # Heat pump drops back to PTC backup below -15 C, runs as heat pump above -15 C
    assert liq_cops[0]["heating_source"] == "ptc_backup"
    assert liq_cops[0]["cop_heat"] == pytest.approx(0.95)
    assert liq_cops[1]["heating_source"] == "heat_pump"
    assert liq_cops[1]["cop_heat"] > 1.3
    assert air_cops[0]["heating_source"] == "ptc"
    assert air_cops[0]["cop_heat"] == pytest.approx(0.95)


# ---------------------------------------------------------------------------
# 5. Coupled 2-Node Electro-Thermal ODE vs scipy.integrate.solve_ivp (DOP853)
# ---------------------------------------------------------------------------
def _scipy_reference_two_node_ode(params: Mapping[str, Any]) -> tuple[float, float]:
    """Independent reference integrator using scipy DOP853 (rtol=1e-12, atol=1e-13)."""
    chem = get_chemistry_preset(
        params.get("chemistry", "lfp"), params.get("chemistry_overrides")
    )
    tms = get_tms_architecture_preset(
        params.get("tms_architecture", "liquid_cooled"), params.get("tms_overrides")
    )
    e_kwh = float(params.get("energy_capacity_kwh", 2000.0))
    mwh = e_kwh / 1000.0
    v_nom = float(params.get("nominal_dc_voltage_v", 1000.0))
    c_cell = float(
        params.get("c_cell_kwh_per_k", chem["c_cell_kwh_per_k_per_mwh"] * mwh)
    )
    c_cool = float(
        params.get("c_cool_kwh_per_k", tms["c_cool_kwh_per_k_per_mwh"] * mwh)
    )
    ua_cc = float(
        params.get("ua_cell_cool_kw_per_k", tms["ua_cell_cool_kw_per_k_per_mwh"] * mwh)
    )
    ua_amb = float(params.get("ua_amb_kw_per_k", tms["ua_amb_kw_per_k_per_mwh"] * mwh))
    r_ref = (
        float(params["r_int_ref_ohm"])
        if params.get("r_int_ref_ohm") is not None
        else chem["r_norm_25c"] * v_nom * v_nom / (e_kwh * 1000.0)
    )
    p_dc_kw = float(params.get("bess_dc_power_kw", 0.0))
    i_chg_a = -(p_dc_kw * 1000.0) / v_nom
    n_series = v_nom / chem["nominal_cell_voltage_v"]
    soc_0 = float(params.get("soc", 0.5))
    soc_rate = float(params.get("soc_rate_per_h", 0.0))
    t_amb = float(params["t_ambient_c"])
    g_sol = float(params.get("solar_irradiance_w_m2", 0.0))
    sol_coeff = params.get("solar_gain_coeff_kw_per_wm2")
    q_sol = (
        float(sol_coeff) * g_sol
        if sol_coeff is not None
        else (ua_amb * 0.60 * 0.50 / 20.0) * g_sol
    )
    q_cool = float(params.get("q_cool_kw", 0.0))
    q_heat = float(params.get("q_heat_kw", 0.0))
    du_ovr = params.get("entropic_coeff_v_per_k_cell")

    def rhs(t: float, y: Any) -> list[float]:
        tc = float(y[0])
        tk = float(y[1])
        soc = min(1.0, max(0.0, soc_0 + soc_rate * t))
        t_k = tc + 273.15
        r_t = r_ref * math.exp(
            (chem["ea_resistance_j_per_mol"] / 8.314462618) * (1.0 / t_k - 1.0 / 298.15)
        )
        d_lo = max(0.0, 0.5 - soc)
        d_hi = max(0.0, soc - 0.5)
        r_int = r_t * (
            1.0 + chem["k_soc_lo"] * d_lo * d_lo + chem["k_soc_hi"] * d_hi * d_hi
        )
        q_j = (i_chg_a * i_chg_a * r_int) / 1000.0
        du_cell = (
            float(du_ovr)
            if du_ovr is not None
            else chem["entropic_du_dt_base_v_per_k"]
            + chem["entropic_du_dt_slope_v_per_k"] * (2.0 * soc - 1.0)
        )
        q_e = (i_chg_a * t_k * n_series * du_cell) / 1000.0
        dtc = (q_j + q_e - ua_cc * (tc - tk)) / c_cell
        dtk = (
            ua_cc * (tc - tk) + ua_amb * (t_amb - tk) + q_sol - q_cool + q_heat
        ) / c_cool
        return [dtc, dtk]

    sol = solve_ivp(
        rhs,
        (0.0, float(params["dt_hours"])),
        [float(params["t_cell_c"]), float(params["t_cool_c"])],
        method="DOP853",
        rtol=1e-13,
        atol=1e-14,
    )
    assert sol.success
    return (float(sol.y[0, -1]), float(sol.y[1, -1]))


@pytest.mark.parametrize(
    "case",
    [
        # Liquid-cooled heavy discharge with evolving SoC
        {
            "t_cell_c": 28.0,
            "t_cool_c": 22.0,
            "t_ambient_c": 42.0,
            "dt_hours": 1.0,
            "bess_dc_power_kw": 1500.0,
            "soc": 0.85,
            "soc_rate_per_h": -0.60,
            "solar_irradiance_w_m2": 950.0,
            "q_cool_kw": 35.0,
            "q_heat_kw": 0.0,
            "chemistry": "nmc_811",
            "tms_architecture": "liquid_cooled",
        },
        # Air-cooled charging with strong solar gain
        {
            "t_cell_c": 18.0,
            "t_cool_c": 21.0,
            "t_ambient_c": 38.0,
            "dt_hours": 1.0,
            "bess_dc_power_kw": -1000.0,
            "soc": 0.20,
            "soc_rate_per_h": 0.45,
            "solar_irradiance_w_m2": 800.0,
            "q_cool_kw": 20.0,
            "q_heat_kw": 0.0,
            "chemistry": "lfp",
            "tms_architecture": "air_cooled",
        },
        # Nordic winter (-25 C) active PTC pre-heating + cold high-R_int discharge
        {
            "t_cell_c": 2.0,
            "t_cool_c": -3.0,
            "t_ambient_c": -25.0,
            "dt_hours": 1.0,
            "bess_dc_power_kw": 800.0,
            "soc": 0.60,
            "soc_rate_per_h": -0.35,
            "solar_irradiance_w_m2": 0.0,
            "q_cool_kw": 0.0,
            "q_heat_kw": 18.0,
            "chemistry": "nmc_622",
            "tms_architecture": "liquid_cooled",
        },
        # Ultra-stiff fast coolant loop (|lam_1| > 300 h^-1)
        {
            "t_cell_c": 35.0,
            "t_cool_c": 18.0,
            "t_ambient_c": 30.0,
            "dt_hours": 1.0,
            "bess_dc_power_kw": 1200.0,
            "soc": 0.50,
            "soc_rate_per_h": -0.40,
            "c_cell_kwh_per_k": 4.0,
            "c_cool_kwh_per_k": 0.05,
            "ua_cell_cool_kw_per_k": 15.0,
            "ua_amb_kw_per_k": 0.12,
            "q_cool_kw": 30.0,
            "chemistry": "lfp",
        },
        # Zero-current exact exponential standby
        {
            "t_cell_c": 32.0,
            "t_cool_c": 24.0,
            "t_ambient_c": 45.0,
            "dt_hours": 2.0,
            "bess_dc_power_kw": 0.0,
            "solar_irradiance_w_m2": 700.0,
            "q_cool_kw": 12.0,
            "chemistry": "lto",
            "tms_architecture": "air_cooled",
        },
        # Decoupled nodes (ua_cell_cool = 0) & adiabatic enclosure (ua_amb = 0)
        {
            "t_cell_c": 25.0,
            "t_cool_c": 20.0,
            "t_ambient_c": 40.0,
            "dt_hours": 0.5,
            "bess_dc_power_kw": 600.0,
            "ua_cell_cool_kw_per_k": 0.0,
            "ua_amb_kw_per_k": 0.0,
            "q_cool_kw": 5.0,
            "chemistry": "lfp",
        },
    ],
)
def test_two_node_ode_matches_scipy_dop853_under_1e7_c(
    case: dict[str, Any],
) -> None:
    snap = copy.deepcopy(case)
    out = step_two_node_electro_thermal_ode(case)
    assert case == snap  # Zero caller mutation

    ref_tc, ref_tk = _scipy_reference_two_node_ode(case)
    assert abs(out["t_cell_end_c"] - ref_tc) < 1e-7
    assert abs(out["t_cool_end_c"] - ref_tk) < 1e-7
    assert abs(out["energy_balance_residual_kwh"]) < 1e-8


def test_two_node_ode_24h_multistep_matches_scipy_dop853() -> None:
    t_cell = 22.0
    t_cool = 22.0
    ref_cell = 22.0
    ref_cool = 22.0
    for hr in range(24):
        p_dc = -800.0 if 2 <= hr < 6 else (900.0 if 16 <= hr < 20 else 0.0)
        t_amb = 25.0 + 12.0 * math.sin(2.0 * math.pi * (hr - 8) / 24.0)
        g_sol = (
            max(0.0, 900.0 * math.sin(math.pi * (hr - 6) / 12.0))
            if 6 <= hr <= 18
            else 0.0
        )
        step_in: dict[str, Any] = {
            "t_cell_c": t_cell,
            "t_cool_c": t_cool,
            "t_ambient_c": t_amb,
            "dt_hours": 1.0,
            "bess_dc_power_kw": p_dc,
            "soc": 0.5,
            "solar_irradiance_w_m2": g_sol,
            "q_cool_kw": 18.0 if t_cell > 24.0 else 0.0,
            "chemistry": "lfp",
            "tms_architecture": "liquid_cooled",
        }
        out = step_two_node_electro_thermal_ode(step_in)
        t_cell = out["t_cell_end_c"]
        t_cool = out["t_cool_end_c"]

        ref_in = dict(step_in)
        ref_in["t_cell_c"] = ref_cell
        ref_in["t_cool_c"] = ref_cool
        ref_cell, ref_cool = _scipy_reference_two_node_ode(ref_in)
        assert abs(t_cell - ref_cell) < 1e-7
        assert abs(t_cool - ref_cool) < 1e-7


# ---------------------------------------------------------------------------
# 6. Arrhenius Calendar & Cycle Degradation Physics & Analytical Derivative
# ---------------------------------------------------------------------------
def test_arrhenius_calendar_fade_is_exact_timestep_invariant() -> None:
    # 1 step of 8760h vs 8760 steps of 1h vs 35040 steps of 0.25h must match identically!
    one_shot = calculate_arrhenius_degradation_step(
        {"t_cell_c": 30.0, "soc": 0.65, "dt_hours": 8760.0, "chemistry": "nmc_622"}
    )

    prior = 0.0
    for _ in range(8760):
        step = calculate_arrhenius_degradation_step(
            {
                "t_cell_c": 30.0,
                "soc": 0.65,
                "dt_hours": 1.0,
                "prior_calendar_fade": prior,
                "chemistry": "nmc_622",
            }
        )
        prior = step["new_calendar_fade"]

    assert prior == pytest.approx(one_shot["new_calendar_fade"], rel=1e-11)

    prior_15m = 0.0
    for _ in range(35040):
        step_q = calculate_arrhenius_degradation_step(
            {
                "t_cell_c": 30.0,
                "soc": 0.65,
                "dt_hours": 0.25,
                "prior_calendar_fade": prior_15m,
                "chemistry": "nmc_622",
            }
        )
        prior_15m = step_q["new_calendar_fade"]

    assert prior_15m == pytest.approx(one_shot["new_calendar_fade"], rel=1e-11)


def test_arrhenius_derivative_matches_finite_difference_and_plating_penalty() -> None:
    for t_c, is_chg in [(25.0, False), (40.0, True), (4.0, True)]:
        base: dict[str, Any] = {
            "t_cell_c": t_c,
            "soc": 0.60,
            "dt_hours": 1.0,
            "fec_increment": 0.25,
            "c_rate": 0.50,
            "is_charging": is_chg,
            "prior_calendar_fade": 0.012,
            "chemistry": "nmc_811",
        }
        mid = calculate_arrhenius_degradation_step(base)
        eps = 1e-4
        up = calculate_arrhenius_degradation_step({**base, "t_cell_c": t_c + eps})
        dn = calculate_arrhenius_degradation_step({**base, "t_cell_c": t_c - eps})
        fd_deriv = (up["degradation_cost_eur"] - dn["degradation_cost_eur"]) / (
            2.0 * eps
        )
        assert mid["d_degradation_cost_eur_per_c"] == pytest.approx(fd_deriv, rel=1e-5)

        if is_chg and t_c < 12.0:
            assert mid["plating_multiplier"] > 1.0
        else:
            assert mid["plating_multiplier"] == pytest.approx(1.0)


# ---------------------------------------------------------------------------
# 7. Exact O(T log T) Slope Trick DP vs Dense scipy.optimize.linprog (HiGHS)
# ---------------------------------------------------------------------------
def _solve_precooling_scipy_linprog(params: Mapping[str, Any]) -> float:
    """Independent dense LP formulation solved with scipy.optimize.linprog (HiGHS)."""
    prices = [float(x) for x in params["prices_eur_per_mwh"]]
    n = len(prices)

    def _exp(val: Any) -> list[float]:
        if isinstance(val, (list, tuple)):
            return [float(x) for x in val]
        return [float(val)] * n

    t_amb = _exp(params["t_ambient_c"])
    dt_seq = _exp(params.get("dt_hours", 1.0))
    c_th = float(params["c_thermal_kwh_per_k"])
    ua_amb = float(params["ua_amb_kw_per_k"])
    t_init = float(params["t_init_c"])
    t_min = _exp(params["t_min_c"])
    t_max = _exp(params["t_max_c"])
    qc_max = _exp(params["q_cool_max_kw"])
    qh_max = _exp(params["q_heat_max_kw"])
    cop_c = _exp(params["cop_cool"])
    cop_h = _exp(params["cop_heat"])
    q_int = _exp(params.get("q_internal_kw", 0.0))
    h_cost = _exp(params.get("arrhenius_holding_cost_eur_per_c", 0.0))
    t_ref = float(params.get("t_ref_c", 25.0))
    base_aux = _exp(params.get("base_aux_kw", 0.0))
    term_mode = str(params.get("terminal_temperature_mode", "free"))

    # Variables: [T_0..T_{n-1}, qc_0..qc_{n-1}, qh_0..qh_{n-1}] (size 3*n)
    c_vec = np.zeros(3 * n, dtype=np.float64)
    const_offset = 0.0
    for t in range(n):
        p_kwh = prices[t] / 1000.0
        c_vec[t] = h_cost[t]
        c_vec[n + t] = (p_kwh / cop_c[t]) * dt_seq[t]
        c_vec[2 * n + t] = (p_kwh / cop_h[t]) * dt_seq[t]
        const_offset += base_aux[t] * dt_seq[t] * p_kwh - h_cost[t] * t_ref

    a_eq = np.zeros((n, 3 * n), dtype=np.float64)
    b_eq = np.zeros(n, dtype=np.float64)
    decay = ua_amb / c_th
    for t in range(n):
        z = -decay * dt_seq[t]
        gamma = math.exp(z)
        phi1 = (
            1.0 + z / 2.0 + z * z / 6.0 + z * z * z / 24.0
            if abs(z) < 1e-4
            else math.expm1(z) / z
        )
        beta = (dt_seq[t] / c_th) * phi1
        drift = (-math.expm1(z)) * t_amb[t] + beta * q_int[t]

        # T_t - gamma * T_{t-1} + beta * qc_t - beta * qh_t = drift
        a_eq[t, t] = 1.0
        if t > 0:
            a_eq[t, t - 1] = -gamma
            b_eq[t] = drift
        else:
            b_eq[t] = gamma * t_init + drift
        a_eq[t, n + t] = beta
        a_eq[t, 2 * n + t] = -beta

    bounds: list[tuple[float, float]] = []
    for t in range(n):
        lo_t = t_min[t]
        hi_t = t_max[t]
        if t == n - 1:
            if term_mode == "equal_initial":
                lo_t = t_init
                hi_t = t_init
            elif term_mode == "at_most_initial":
                hi_t = min(hi_t, t_init)
        bounds.append((lo_t, hi_t))
    for t in range(n):
        bounds.append((0.0, qc_max[t]))
    for t in range(n):
        bounds.append((0.0, qh_max[t]))

    res = linprog(
        c_vec,
        A_eq=a_eq,
        b_eq=b_eq,
        bounds=bounds,
        method="highs",
        options={
            "primal_feasibility_tolerance": 1e-10,
            "dual_feasibility_tolerance": 1e-10,
        },
    )
    assert res.success, f"HiGHS failed: {res.message}"
    return float(res.fun) + const_offset


def test_precooling_slope_trick_matches_highs_lp_across_72_random_trials() -> None:
    rng = random.Random(290_2026)
    terminal_modes = ("free", "equal_initial", "at_most_initial")

    for trial in range(72):
        n_steps = rng.choice([1, 2, 5, 12, 24, 48, 72])
        # Mix negative EPEX prices, zero prices, positive spikes, and variable dt
        prices = [
            rng.choice([-80.0, -25.0, 0.0, 40.0, 120.0, 350.0])
            + rng.uniform(-15.0, 15.0)
            for _ in range(n_steps)
        ]
        t_amb = [rng.uniform(-25.0, 45.0) for _ in range(n_steps)]
        dt_seq = (
            [rng.choice([0.25, 0.5, 1.0, 1.5]) for _ in range(n_steps)]
            if trial % 2 == 0
            else rng.choice([0.25, 0.5, 1.0])
        )
        c_th = rng.uniform(2.0, 12.0)
        ua_amb = 0.0 if trial % 9 == 0 else rng.uniform(0.02, 0.35)
        t_init = rng.uniform(16.0, 28.0)

        # Time-varying bounds that always contain t_init so all terminal modes are feasible
        t_min = [rng.uniform(8.0, min(15.5, t_init - 0.5)) for _ in range(n_steps)]
        t_max = [rng.uniform(max(29.0, t_init + 0.5), 40.0) for _ in range(n_steps)]

        # Generous capacities so every randomized trial is guaranteed feasible
        qc_max = [rng.uniform(35.0, 80.0) for _ in range(n_steps)]
        qh_max = [rng.uniform(25.0, 60.0) for _ in range(n_steps)]
        if trial % 7 == 0:
            # Test zero heating capacity (cooling-only season) when warm
            t_amb = [rng.uniform(25.0, 45.0) for _ in range(n_steps)]
            qh_max = [0.0] * n_steps

        cop_c = [rng.uniform(1.3, 5.2) for _ in range(n_steps)]
        cop_h = [rng.uniform(0.90, 3.8) for _ in range(n_steps)]
        q_int = [rng.uniform(0.0, 15.0) for _ in range(n_steps)]

        # Test positive, zero, and negative Arrhenius linear holding costs
        if trial % 5 == 0:
            h_cost = [0.0] * n_steps
        elif trial % 11 == 0:
            h_cost = [rng.uniform(-0.5, 1.5) for _ in range(n_steps)]
        else:
            h_cost = [rng.uniform(0.0, 2.0) for _ in range(n_steps)]

        term_mode = terminal_modes[trial % len(terminal_modes)]
        params: dict[str, Any] = {
            "prices_eur_per_mwh": prices,
            "t_ambient_c": t_amb,
            "dt_hours": dt_seq,
            "c_thermal_kwh_per_k": c_th,
            "ua_amb_kw_per_k": ua_amb,
            "t_init_c": t_init,
            "t_min_c": t_min,
            "t_max_c": t_max,
            "q_cool_max_kw": qc_max,
            "q_heat_max_kw": qh_max,
            "cop_cool": cop_c,
            "cop_heat": cop_h,
            "q_internal_kw": q_int,
            "arrhenius_holding_cost_eur_per_c": h_cost,
            "t_ref_c": 25.0,
            "base_aux_kw": rng.uniform(0.0, 2.0),
            "terminal_temperature_mode": term_mode,
        }
        snap = copy.deepcopy(params)
        dp_out = optimize_thermal_precooling_schedule(params)
        assert params == snap

        lp_obj = _solve_precooling_scipy_linprog(params)
        assert abs(dp_out["total_objective_eur"] - lp_obj) < 1e-9, (
            f"Trial {trial} (N={n_steps}, mode={term_mode}) mismatch: "
            f"DP={dp_out['total_objective_eur']} vs LP={lp_obj}"
        )
        assert dp_out["max_thermal_balance_error_c"] < 1e-10
        for t in range(n_steps):
            assert t_min[t] - 1e-9 <= dp_out["t_opt_c"][t] <= t_max[t] + 1e-9
            assert -1e-12 <= dp_out["q_cool_kw"][t] <= qc_max[t] + 1e-9
            assert -1e-12 <= dp_out["q_heat_kw"][t] <= qh_max[t] + 1e-9
        if term_mode == "equal_initial":
            assert dp_out["terminal_temperature_c"] == pytest.approx(t_init, abs=1e-9)
        elif term_mode == "at_most_initial":
            assert dp_out["terminal_temperature_c"] <= t_init + 1e-9


def test_precooling_shifts_cooling_into_negative_epex_hours() -> None:
    # 24h summer day: negative EPEX prices at hours 11..14, expensive peak at 17..21
    prices = [
        70.0
        if h < 10
        else (-40.0 if 11 <= h <= 14 else (280.0 if 17 <= h <= 21 else 90.0))
        for h in range(24)
    ]
    t_amb = [28.0 + 12.0 * math.sin(2.0 * math.pi * (h - 9) / 24.0) for h in range(24)]
    out = optimize_thermal_precooling_schedule(
        {
            "prices_eur_per_mwh": prices,
            "t_ambient_c": t_amb,
            "dt_hours": 1.0,
            "c_thermal_kwh_per_k": 6.2,
            "ua_amb_kw_per_k": 0.09,
            "t_init_c": 24.0,
            "t_min_c": 14.0,
            "t_max_c": 34.0,
            "q_cool_max_kw": 45.0,
            "q_heat_max_kw": 0.0,
            "cop_cool": 3.2,
            "cop_heat": 0.95,
            "q_internal_kw": [18.0 if 17 <= h <= 21 else 2.0 for h in range(24)],
            "arrhenius_holding_cost_eur_per_c": 0.05,
            "terminal_temperature_mode": "at_most_initial",
        }
    )
    # Container must pre-cool to minimum temperature during negative-price midday hours
    assert min(out["t_opt_c"][11:15]) <= 14.1
    # Cooling during expensive peak hours (17..21) should be much less than cheap midday
    midday_cool = math.fsum(out["q_cool_kw"][11:15])
    peak_cool = math.fsum(out["q_cool_kw"][17:22])
    assert midday_cool > peak_cool


# ---------------------------------------------------------------------------
# 8. Static Setpoint Tradeoff & Full Baseline vs Optimized Simulation
# ---------------------------------------------------------------------------
def test_static_setpoint_tradeoff_shows_aux_vs_arrhenius_conflict() -> None:
    n = 168  # 1 week hot summer with daily cycling
    prices = [
        120.0 + 60.0 * math.sin(2.0 * math.pi * (h - 14) / 24.0) for h in range(n)
    ]
    t_amb = [32.0 + 8.0 * math.sin(2.0 * math.pi * (h - 9) / 24.0) for h in range(n)]
    bess_p = [
        -700.0
        if (h % 24) in range(1, 5)
        else (700.0 if (h % 24) in range(17, 21) else 0.0)
        for h in range(n)
    ]
    params: dict[str, Any] = {
        "prices_eur_per_mwh": prices,
        "t_ambient_c": t_amb,
        "bess_power_kw": bess_p,
        "solar_irradiance_w_m2": [
            max(0.0, 850.0 * math.sin(math.pi * ((h % 24) - 6) / 12.0))
            if 6 <= (h % 24) <= 18
            else 0.0
            for h in range(n)
        ],
        "chemistry": "nmc_811",
        "tms_architecture": "liquid_cooled",
        "candidate_cool_setpoints_c": [15.0, 20.0, 25.0, 30.0, 35.0],
    }
    snap = copy.deepcopy(params)
    res = evaluate_setpoint_tradeoff(params)
    assert params == snap

    rows = res["setpoints"]
    assert len(rows) == 5
    # Cooler setpoint uses MORE auxiliary energy but incurs LESS Arrhenius degradation!
    assert rows[0]["tms_aux_kwh"] > rows[-1]["tms_aux_kwh"]
    assert rows[0]["capacity_fade_pct"] < rows[-1]["capacity_fade_pct"]
    assert rows[0]["degradation_cost_eur"] < rows[-1]["degradation_cost_eur"]
    assert res["best_static_setpoint_c"] in {15.0, 20.0, 25.0, 30.0, 35.0}


def test_baseline_vs_optimized_mediterranean_summer_and_nordic_winter_8760h() -> None:
    # A. Mediterranean summer-heavy annual 8,760h profile (peak +45 C, volatile EPEX)
    n_yr = 8760
    med_amb = [
        24.0
        + 11.0 * math.sin(2.0 * math.pi * (h / 24.0 - 110.0) / 365.0)
        + 10.0 * math.sin(2.0 * math.pi * ((h % 24) - 9) / 24.0)
        for h in range(n_yr)
    ]
    assert max(med_amb) >= 44.5
    med_prices = [
        -25.0 if 11 <= (h % 24) <= 14 else (220.0 if 18 <= (h % 24) <= 21 else 65.0)
        for h in range(n_yr)
    ]
    bess_power = [
        -800.0 if 11 <= (h % 24) <= 14 else (800.0 if 18 <= (h % 24) <= 21 else 0.0)
        for h in range(n_yr)
    ]
    solar = [
        max(0.0, 950.0 * math.sin(math.pi * ((h % 24) - 6) / 12.0))
        if 6 <= (h % 24) <= 18
        else 0.0
        for h in range(n_yr)
    ]

    med_params: dict[str, Any] = {
        "prices_eur_per_mwh": med_prices,
        "t_ambient_c": med_amb,
        "bess_power_kw": bess_power,
        "solar_irradiance_w_m2": solar,
        "chemistry": "lfp",
        "tms_architecture": "liquid_cooled",
        "heating_mode": "heat_pump",
        "t_min_c": 12.0,
        "t_max_c": 35.0,
        "baseline_cool_setpoint_c": 25.0,
        "baseline_heat_setpoint_c": 15.0,
        "include_timeseries": True,
    }
    med_out = simulate_bess_thermal_management(med_params)
    assert med_out["inputs_summary"]["n_steps"] == 8760
    assert med_out["inputs_summary"]["total_hours"] == pytest.approx(8760.0)
    assert med_out["baseline"]["energy_balance_max_residual_kwh"] < 1e-8
    assert med_out["optimized"]["energy_balance_max_residual_kwh"] < 1e-8
    assert med_out["optimized"]["dp_max_thermal_balance_error_c"] < 1e-9
    assert (
        0.50 < med_out["baseline"]["net_rte"] < med_out["baseline"]["gross_rte"] < 1.0
    )
    assert (
        0.50 < med_out["optimized"]["net_rte"] < med_out["optimized"]["gross_rte"] < 1.0
    )
    assert med_out["comparison"]["net_savings_eur"] > 0.0
    assert len(med_out["optimized"]["t_cell_c"]) == 8760
    assert all(math.isfinite(x) for x in med_out["optimized"]["t_cell_c"])

    # B. Nordic winter-heavy annual 8,760h profile (trough -25 C, PTC pre-heating)
    nordic_amb = [
        -3.0
        + 14.0 * math.sin(2.0 * math.pi * (h / 24.0 - 110.0) / 365.0)
        + 8.0 * math.sin(2.0 * math.pi * ((h % 24) - 9) / 24.0)
        for h in range(n_yr)
    ]
    assert min(nordic_amb) <= -24.5
    nordic_prices = [
        15.0 if 1 <= (h % 24) <= 5 else (180.0 if 17 <= (h % 24) <= 20 else 55.0)
        for h in range(n_yr)
    ]
    nordic_out = simulate_bess_thermal_management(
        {
            "prices_eur_per_mwh": nordic_prices,
            "t_ambient_c": nordic_amb,
            "bess_power_kw": bess_power,
            "chemistry": "lfp",
            "tms_architecture": "air_cooled",
            "heating_mode": "ptc",
            "t_min_c": 10.0,
            "t_max_c": 32.0,
            "baseline_cool_setpoint_c": 24.0,
            "baseline_heat_setpoint_c": 14.0,
            "include_timeseries": False,
        }
    )
    assert nordic_out["baseline"]["energy_balance_max_residual_kwh"] < 1e-8
    assert nordic_out["optimized"]["energy_balance_max_residual_kwh"] < 1e-8
    assert nordic_out["optimized"]["min_cell_temp_c"] >= 9.0
    assert nordic_out["optimized"]["tms_aux_kwh"] > 0.0
    assert nordic_out["comparison"]["net_savings_eur"] > 0.0
    assert "t_cell_c" not in nordic_out["optimized"]


def test_35040_step_15min_mtu_zero_drift_annual_run() -> None:
    # Full 365-day 15-minute MTU run (35,040 steps)
    n_mtu = 35_040
    t_amb = [
        15.0
        + 18.0 * math.sin(2.0 * math.pi * (k / 96.0 - 105.0) / 365.0)
        + 9.0 * math.sin(2.0 * math.pi * ((k % 96) - 36) / 96.0)
        for k in range(n_mtu)
    ]
    prices = [
        -15.0 if 44 <= (k % 96) < 60 else (190.0 if 72 <= (k % 96) < 84 else 60.0)
        for k in range(n_mtu)
    ]
    bess_power = [
        -750.0 if 44 <= (k % 96) < 60 else (750.0 if 72 <= (k % 96) < 84 else 0.0)
        for k in range(n_mtu)
    ]
    out = simulate_bess_thermal_management(
        {
            "prices_eur_per_mwh": prices,
            "t_ambient_c": t_amb,
            "bess_power_kw": bess_power,
            "dt_hours": 0.25,
            "chemistry": "nmc_622",
            "tms_architecture": "liquid_cooled",
            "heating_mode": "heat_pump",
            "include_timeseries": False,
            "n_substeps": 1,
        }
    )
    assert out["inputs_summary"]["n_steps"] == n_mtu
    assert out["inputs_summary"]["total_hours"] == pytest.approx(8760.0, rel=1e-12)
    assert out["baseline"]["energy_balance_max_residual_kwh"] < 1e-7
    assert out["optimized"]["energy_balance_max_residual_kwh"] < 1e-7
    assert out["optimized"]["dp_max_thermal_balance_error_c"] < 1e-9
    assert math.isfinite(out["comparison"]["net_savings_eur"])
    assert out["comparison"]["net_savings_eur"] > 0.0
    assert out["optimized"]["min_runaway_margin_c"] > 100.0


# ---------------------------------------------------------------------------
# 9. Randomized Fuzz Suite (>= 220 Trials)
# ---------------------------------------------------------------------------
def test_randomized_fuzz_220_trials_all_chemistries_and_architectures() -> None:
    rng = random.Random(290_999)
    chems = ("lfp", "nmc_622", "nmc_811", "lto", "custom")
    archs = ("liquid_cooled", "air_cooled")
    hmodes = ("ptc", "heat_pump")
    tmodes = ("free", "equal_initial", "at_most_initial")

    for idx in range(220):
        n = rng.choice([1, 4, 12, 24, 36])
        chem = chems[idx % len(chems)]
        arch = archs[idx % len(archs)]
        hmode = hmodes[(idx // 2) % len(hmodes)]
        tmode = tmodes[idx % len(tmodes)]

        prices = [rng.uniform(-60.0, 300.0) for _ in range(n)]
        t_amb = [rng.uniform(-25.0, 45.0) for _ in range(n)]
        e_kwh = rng.uniform(200.0, 5000.0)
        p_max = e_kwh * rng.uniform(0.25, 1.0)
        bess_p = [rng.uniform(-p_max, p_max) for _ in range(n)]
        solar = [rng.uniform(0.0, 1000.0) for _ in range(n)]
        dt_val: float | list[float] = (
            [rng.choice([0.25, 0.5, 1.0]) for _ in range(n)]
            if idx % 3 == 0
            else rng.choice([0.25, 0.5, 1.0])
        )
        soc_ext = [rng.uniform(0.1, 0.9) for _ in range(n)] if idx % 4 == 0 else None

        params: dict[str, Any] = {
            "prices_eur_per_mwh": prices,
            "t_ambient_c": t_amb,
            "bess_power_kw": bess_p,
            "solar_irradiance_w_m2": solar,
            "dt_hours": dt_val,
            "chemistry": chem,
            "tms_architecture": arch,
            "heating_mode": hmode,
            "energy_capacity_kwh": e_kwh,
            "p_charge_max_kw": p_max,
            "p_discharge_max_kw": p_max,
            "t_init_c": rng.uniform(16.0, 26.0),
            "t_min_c": rng.uniform(8.0, 14.0),
            "t_max_c": rng.uniform(30.0, 40.0),
            "baseline_cool_setpoint_c": rng.uniform(22.0, 28.0),
            "baseline_heat_setpoint_c": rng.uniform(12.0, 18.0),
            "terminal_temperature_mode": tmode,
            "include_timeseries": idx % 2 == 0,
        }
        if soc_ext is not None:
            params["soc_series"] = soc_ext

        snap = copy.deepcopy(params)
        out = simulate_bess_thermal_management(params)
        assert params == snap

        for branch in ("baseline", "optimized"):
            b = out[branch]
            assert math.isfinite(b["tms_aux_kwh"]) and b["tms_aux_kwh"] >= 0.0
            assert (
                math.isfinite(b["capacity_fade_pct"]) and b["capacity_fade_pct"] >= 0.0
            )
            assert (
                math.isfinite(b["degradation_cost_eur"])
                and b["degradation_cost_eur"] >= 0.0
            )
            assert 0.0 <= b["net_rte"] <= b["gross_rte"] + 1e-12 <= 1.0 + 1e-12
            assert b["energy_balance_max_residual_kwh"] < 1e-6


# ---------------------------------------------------------------------------
# 10. Exhaustive Validation & Edge-Case Guards (NaN/±Inf/bool/range/infeasible)
# ---------------------------------------------------------------------------
def test_validation_rejects_nan_inf_bool_and_invalid_ranges() -> None:
    # Non-mapping params
    with pytest.raises(ValueError, match="mapping"):
        calculate_tms_cop("bad")  # type: ignore[arg-type]

    # Bool rejected wherever numeric float/int expected
    with pytest.raises(ValueError, match="finite number"):
        calculate_internal_resistance_ohm({"temperature_c": True, "soc": 0.5})
    with pytest.raises(ValueError, match="finite number"):
        calculate_tms_cop({"t_ambient_c": False})
    with pytest.raises(ValueError, match="positive int"):
        step_two_node_electro_thermal_ode(
            {
                "t_cell_c": 25.0,
                "t_cool_c": 25.0,
                "t_ambient_c": 25.0,
                "dt_hours": 1.0,
                "n_substeps": True,
            }
        )
    with pytest.raises(ValueError, match="bool"):
        calculate_arrhenius_degradation_step(
            {"t_cell_c": 25.0, "soc": 0.5, "dt_hours": 1.0, "is_charging": 1}
        )

    # NaN / +Inf / -Inf rejected
    for bad in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValueError, match="finite"):
            calculate_power_derating({"t_cell_c": bad})
        with pytest.raises(ValueError, match="finite"):
            optimize_thermal_precooling_schedule(
                {
                    "prices_eur_per_mwh": [50.0, bad],
                    "t_ambient_c": 25.0,
                    "c_thermal_kwh_per_k": 5.0,
                    "ua_amb_kw_per_k": 0.1,
                    "t_init_c": 22.0,
                    "t_min_c": 15.0,
                    "t_max_c": 30.0,
                    "q_cool_max_kw": 20.0,
                    "q_heat_max_kw": 10.0,
                    "cop_cool": 3.0,
                    "cop_heat": 0.95,
                }
            )

    # Empty, string, and mismatched sequences
    with pytest.raises(ValueError, match="empty"):
        simulate_bess_thermal_management(
            {"prices_eur_per_mwh": [], "t_ambient_c": 20.0}
        )
    with pytest.raises(ValueError, match="non-empty sequence"):
        simulate_bess_thermal_management(
            {"prices_eur_per_mwh": "123", "t_ambient_c": 20.0}
        )
    with pytest.raises(ValueError, match="finite number or sequence"):
        simulate_bess_thermal_management(
            {"prices_eur_per_mwh": [50.0], "t_ambient_c": "20"}
        )
    with pytest.raises(ValueError, match="length"):
        simulate_bess_thermal_management(
            {"prices_eur_per_mwh": [50.0, 60.0], "t_ambient_c": [20.0]}
        )

    # Missing current/power in calculate_cell_heat_generation
    with pytest.raises(ValueError, match="bess_dc_power_kw or i_charge_a"):
        calculate_cell_heat_generation({"temperature_c": 25.0, "soc": 0.5})

    # Unknown chemistry, architecture, heating_mode, terminal_mode, override keys
    with pytest.raises(ValueError, match="Unknown chemistry"):
        get_chemistry_preset("solid_state")
    with pytest.raises(ValueError, match="chemistry must be a string"):
        get_chemistry_preset(123)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="Unknown chemistry override"):
        get_chemistry_preset("lfp", {"bogus": 1.0})
    with pytest.raises(ValueError, match="Unknown tms_architecture"):
        get_tms_architecture_preset("immersion")
    with pytest.raises(ValueError, match="tms_architecture must be a string"):
        get_tms_architecture_preset(123)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="Unknown TMS override"):
        get_tms_architecture_preset("liquid_cooled", {"bogus": 1.0})
    with pytest.raises(ValueError, match="Unknown heating_mode"):
        calculate_tms_cop({"t_ambient_c": 20.0, "heating_mode": "diesel"})
    with pytest.raises(ValueError, match="heating_mode must be a string"):
        calculate_tms_cop({"t_ambient_c": 20.0, "heating_mode": 5})
    with pytest.raises(ValueError, match="Unknown terminal_temperature_mode"):
        optimize_thermal_precooling_schedule(
            {
                "prices_eur_per_mwh": [50.0],
                "t_ambient_c": 25.0,
                "c_thermal_kwh_per_k": 5.0,
                "ua_amb_kw_per_k": 0.1,
                "t_init_c": 22.0,
                "t_min_c": 15.0,
                "t_max_c": 30.0,
                "q_cool_max_kw": 20.0,
                "q_heat_max_kw": 10.0,
                "cop_cool": 3.0,
                "cop_heat": 0.95,
                "terminal_temperature_mode": "cyclic_bad",
            }
        )
    with pytest.raises(ValueError, match="terminal_temperature_mode must be a string"):
        optimize_thermal_precooling_schedule(
            {
                "prices_eur_per_mwh": [50.0],
                "t_ambient_c": 25.0,
                "c_thermal_kwh_per_k": 5.0,
                "ua_amb_kw_per_k": 0.1,
                "t_init_c": 22.0,
                "t_min_c": 15.0,
                "t_max_c": 30.0,
                "q_cool_max_kw": 20.0,
                "q_heat_max_kw": 10.0,
                "cop_cool": 3.0,
                "cop_heat": 0.95,
                "terminal_temperature_mode": 42,
            }
        )

    # Invalid chemistry threshold ordering
    with pytest.raises(ValueError, match="Charge derating"):
        get_chemistry_preset("lfp", {"t_chg_cutoff_lo_c": 15.0})
    with pytest.raises(ValueError, match="Discharge derating"):
        get_chemistry_preset("lfp", {"t_dis_cutoff_lo_c": 10.0})
    with pytest.raises(ValueError, match="t_warning_c"):
        get_chemistry_preset("lfp", {"t_warning_c": 250.0})

    # Invalid ranges & infeasible thermal bounds
    with pytest.raises(ValueError, match="t_min_c"):
        optimize_thermal_precooling_schedule(
            {
                "prices_eur_per_mwh": [50.0],
                "t_ambient_c": 25.0,
                "c_thermal_kwh_per_k": 5.0,
                "ua_amb_kw_per_k": 0.1,
                "t_init_c": 22.0,
                "t_min_c": 35.0,
                "t_max_c": 30.0,
                "q_cool_max_kw": 20.0,
                "q_heat_max_kw": 10.0,
                "cop_cool": 3.0,
                "cop_heat": 0.95,
            }
        )
    with pytest.raises(ValueError, match="infeasible"):
        optimize_thermal_precooling_schedule(
            {
                "prices_eur_per_mwh": [50.0],
                "t_ambient_c": 45.0,
                "c_thermal_kwh_per_k": 5.0,
                "ua_amb_kw_per_k": 0.1,
                "t_init_c": 40.0,
                "t_min_c": 15.0,
                "t_max_c": 20.0,
                "q_cool_max_kw": 0.0,
                "q_heat_max_kw": 0.0,
                "cop_cool": 3.0,
                "cop_heat": 0.95,
            }
        )
    with pytest.raises(ValueError, match="Terminal constraint"):
        optimize_thermal_precooling_schedule(
            {
                "prices_eur_per_mwh": [50.0],
                "t_ambient_c": 45.0,
                "c_thermal_kwh_per_k": 5.0,
                "ua_amb_kw_per_k": 0.5,
                "t_init_c": 20.0,
                "t_min_c": 15.0,
                "t_max_c": 35.0,
                "q_cool_max_kw": 0.0,
                "q_heat_max_kw": 0.0,
                "cop_cool": 3.0,
                "cop_heat": 0.95,
                "terminal_temperature_mode": "equal_initial",
            }
        )
    with pytest.raises(ValueError, match="conflicts with t_min_c"):
        optimize_thermal_precooling_schedule(
            {
                "prices_eur_per_mwh": [50.0],
                "t_ambient_c": 25.0,
                "c_thermal_kwh_per_k": 5.0,
                "ua_amb_kw_per_k": 0.1,
                "t_init_c": 12.0,
                "t_min_c": 15.0,
                "t_max_c": 30.0,
                "q_cool_max_kw": 20.0,
                "q_heat_max_kw": 10.0,
                "cop_cool": 3.0,
                "cop_heat": 0.95,
                "terminal_temperature_mode": "at_most_initial",
            }
        )
    with pytest.raises(ValueError, match="> 0"):
        step_two_node_electro_thermal_ode(
            {
                "t_cell_c": 25.0,
                "t_cool_c": 25.0,
                "t_ambient_c": 25.0,
                "dt_hours": 0.0,
            }
        )
    with pytest.raises(ValueError, match="<= 1.0"):
        calculate_internal_resistance_ohm({"temperature_c": 25.0, "soc": 1.2})
    with pytest.raises(ValueError, match="t_min_c"):
        simulate_bess_thermal_management(
            {
                "prices_eur_per_mwh": [50.0],
                "t_ambient_c": 25.0,
                "t_min_c": 35.0,
                "t_max_c": 25.0,
            }
        )


def test_standby_zero_throughput_and_renormalization_edge_cases() -> None:
    # Pure standby BESS (zero throughput): RTE must cleanly be 0.0 (no division by zero)
    standby = simulate_bess_thermal_management(
        {
            "prices_eur_per_mwh": [50.0] * 24,
            "t_ambient_c": 38.0,
            "bess_power_kw": 0.0,
            "chemistry": "lfp",
            "tms_architecture": "liquid_cooled",
            "r_int_ref_ohm": 0.015,
            "solar_gain_coeff_kw_per_wm2": 0.001,
            "entropic_coeff_v_per_k_cell": 0.00005,
        }
    )
    assert standby["baseline"]["gross_rte"] == 0.0
    assert standby["baseline"]["net_rte"] == 0.0
    assert standby["optimized"]["gross_rte"] == 0.0
    assert standby["optimized"]["net_rte"] == 0.0

    # Long high-decay horizon triggers _ThermalSlopeTrickDEPQ._renormalize() cleanly
    n_long = 250
    renorm = optimize_thermal_precooling_schedule(
        {
            "prices_eur_per_mwh": [
                50.0 + 30.0 * math.sin(i / 4.0) for i in range(n_long)
            ],
            "t_ambient_c": 30.0,
            "dt_hours": 1.0,
            "c_thermal_kwh_per_k": 1.0,
            "ua_amb_kw_per_k": 0.7,  # gamma = exp(-0.7) ~= 0.496 -> gamma^250 < 1e-75!
            "t_init_c": 22.0,
            "t_min_c": 15.0,
            "t_max_c": 30.0,
            "q_cool_max_kw": 30.0,
            "q_heat_max_kw": 30.0,
            "cop_cool": 3.0,
            "cop_heat": 0.95,
            "arrhenius_holding_cost_eur_per_c": 0.1,
            "terminal_temperature_mode": "equal_initial",
        }
    )
    lp_obj = _solve_precooling_scipy_linprog(
        {
            "prices_eur_per_mwh": [
                50.0 + 30.0 * math.sin(i / 4.0) for i in range(n_long)
            ],
            "t_ambient_c": 30.0,
            "dt_hours": 1.0,
            "c_thermal_kwh_per_k": 1.0,
            "ua_amb_kw_per_k": 0.7,
            "t_init_c": 22.0,
            "t_min_c": 15.0,
            "t_max_c": 30.0,
            "q_cool_max_kw": 30.0,
            "q_heat_max_kw": 30.0,
            "cop_cool": 3.0,
            "cop_heat": 0.95,
            "arrhenius_holding_cost_eur_per_c": 0.1,
            "terminal_temperature_mode": "equal_initial",
        }
    )
    assert abs(renorm["total_objective_eur"] - lp_obj) < 1e-9
    assert renorm["max_thermal_balance_error_c"] < 1e-10


# ---------------------------------------------------------------------------
# 11. Verifier R1 Regression Tests (Defects 1-6)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("name", "case"),
    [
        (
            "nordic_winter_2c",
            {
                "t_cell_c": -10.0,
                "t_cool_c": -18.0,
                "t_ambient_c": -25.0,
                "dt_hours": 1.0,
                "bess_dc_power_kw": 4000.0,
                "soc": 0.70,
                "soc_rate_per_h": -0.50,
                "q_heat_kw": 25.0,
                "chemistry": "lto",
                "tms_architecture": "air_cooled",
            },
        ),
        (
            "cross_soc_half_stiff",
            {
                "t_cell_c": 30.0,
                "t_cool_c": 16.0,
                "t_ambient_c": 40.0,
                "dt_hours": 1.0,
                "bess_dc_power_kw": 2500.0,
                "soc": 0.80,
                "soc_rate_per_h": -0.60,
                "c_cell_kwh_per_k": 4.0,
                "c_cool_kwh_per_k": 0.08,
                "ua_cell_cool_kw_per_k": 14.0,
                "ua_amb_kw_per_k": 0.15,
                "q_cool_kw": 45.0,
                "chemistry": "nmc_811",
            },
        ),
        (
            "stiff_ultra",
            {
                "t_cell_c": 36.0,
                "t_cool_c": 14.0,
                "t_ambient_c": 35.0,
                "dt_hours": 1.0,
                "bess_dc_power_kw": 4000.0,
                "soc": 0.65,
                "soc_rate_per_h": -0.40,
                "c_cell_kwh_per_k": 4.0,
                "c_cool_kwh_per_k": 0.04,
                "ua_cell_cool_kw_per_k": 20.0,
                "ua_amb_kw_per_k": 0.15,
                "q_cool_kw": 60.0,
                "chemistry": "lfp",
            },
        ),
        (
            "med_summer_1.5c",
            {
                "t_cell_c": 34.0,
                "t_cool_c": 24.0,
                "t_ambient_c": 45.0,
                "dt_hours": 1.0,
                "bess_dc_power_kw": 3000.0,
                "soc": 0.85,
                "soc_rate_per_h": -0.55,
                "solar_irradiance_w_m2": 1000.0,
                "q_cool_kw": 55.0,
                "chemistry": "nmc_811",
                "tms_architecture": "liquid_cooled",
            },
        ),
        (
            "high_c_rate_3c",
            {
                "t_cell_c": 26.0,
                "t_cool_c": 20.0,
                "t_ambient_c": 35.0,
                "dt_hours": 0.25,
                "bess_dc_power_kw": 6000.0,
                "soc": 0.70,
                "soc_rate_per_h": -1.5,
                "q_cool_kw": 50.0,
                "chemistry": "nmc_622",
                "tms_architecture": "liquid_cooled",
            },
        ),
    ],
)
def test_regression_extreme_ode_regimes_match_dop853_default_substeps(
    name: str,
    case: dict[str, Any],
) -> None:
    out = step_two_node_electro_thermal_ode(case)
    ref_tc, ref_tk = _scipy_reference_two_node_ode(case)
    assert abs(out["t_cell_end_c"] - ref_tc) < 1e-7, f"{name}: cell err"
    assert abs(out["t_cool_end_c"] - ref_tk) < 1e-7, f"{name}: cool err"
    assert abs(out["energy_balance_residual_kwh"]) < 1e-9, f"{name}: energy residual"


def test_regression_gamma_zero_and_near_zero_matches_highs_lp() -> None:
    cases: list[tuple[str, float, list[float], str]] = [
        ("exact_zero_free", 1000.0, [1.0, 1.0, 1.0, 1.0], "free"),
        ("exact_zero_equal", 1000.0, [1.0, 1.0, 1.0, 1.0], "equal_initial"),
        ("exact_zero_at_most", 1000.0, [1.0, 1.0, 1.0, 1.0], "at_most_initial"),
        (
            "subnormal_1e300_equal",
            690.7755278982137,
            [1.0, 1.0, 1.0, 1.0],
            "equal_initial",
        ),
        ("mixed_coupled_decoupled_free", 100.0, [0.01, 10.0, 0.02, 10.0, 0.01], "free"),
        (
            "mixed_coupled_decoupled_equal",
            100.0,
            [0.01, 10.0, 0.02, 10.0, 0.01],
            "equal_initial",
        ),
        (
            "mixed_coupled_decoupled_at_most",
            100.0,
            [0.01, 10.0, 0.02, 10.0, 0.01],
            "at_most_initial",
        ),
    ]
    for label, ua_amb, dt_seq, term_mode in cases:
        n = len(dt_seq)
        params: dict[str, Any] = {
            "prices_eur_per_mwh": [-30.0, 80.0, 150.0, 20.0, 100.0][:n],
            "t_ambient_c": [25.0, 35.0, 40.0, 18.0, 30.0][:n],
            "dt_hours": dt_seq,
            "c_thermal_kwh_per_k": 1.0,
            "ua_amb_kw_per_k": ua_amb,
            "t_init_c": 22.0,
            "t_min_c": 15.0,
            "t_max_c": 32.0,
            "q_cool_max_kw": 25000.0,
            "q_heat_max_kw": 25000.0,
            "cop_cool": 3.0,
            "cop_heat": 0.95,
            "q_internal_kw": 5.0,
            "arrhenius_holding_cost_eur_per_c": 0.25,
            "terminal_temperature_mode": term_mode,
        }
        dp_out = optimize_thermal_precooling_schedule(params)
        lp_obj = _solve_precooling_scipy_linprog(params)
        assert abs(dp_out["total_objective_eur"] - lp_obj) < 1e-9, (
            f"{label}: DP={dp_out['total_objective_eur']} vs LP={lp_obj}"
        )
        assert dp_out["max_thermal_balance_error_c"] < 1e-10


def test_regression_monotone_feasibility_and_negative_price_cold_start() -> None:
    # Defect 2: tight thermal band under high load must succeed for BOTH
    # "at_most_initial" and "free" (monotone feasibility).
    base_d2: dict[str, Any] = {
        "prices_eur_per_mwh": [100.0] * 4,
        "t_ambient_c": [40.0] * 4,
        "bess_power_kw": [1000.0] * 4,
        "t_init_c": 24.5,
        "t_min_c": 24.0,
        "t_max_c": 25.0,
        "q_cool_max_kw": 15.0,
    }
    res_ami = simulate_bess_thermal_management(
        {**base_d2, "terminal_temperature_mode": "at_most_initial"}
    )
    res_free = simulate_bess_thermal_management(
        {**base_d2, "terminal_temperature_mode": "free"}
    )
    assert math.isfinite(res_ami["optimized"]["total_tms_and_deg_cost_eur"])
    assert math.isfinite(res_free["optimized"]["total_tms_and_deg_cost_eur"])

    # Defect 3: cold-start and upward-ramping t_min_c under negative price must stay feasible
    res_cold = simulate_bess_thermal_management(
        {
            "prices_eur_per_mwh": [-50.0, 50.0, 50.0],
            "t_ambient_c": [16.0] * 3,
            "t_init_c": 10.0,
            "t_min_c": 15.0,
            "t_max_c": 30.0,
            "q_heat_max_kw": 40.0,
            "terminal_temperature_mode": "free",
        }
    )
    assert res_cold["optimized"]["t_cell_c"][0] >= 14.5

    res_ramp = simulate_bess_thermal_management(
        {
            "prices_eur_per_mwh": [-40.0, -40.0, 60.0],
            "t_ambient_c": [16.0, 16.0, 16.0],
            "t_init_c": 15.0,
            "t_min_c": [15.0, 22.0, 22.0],
            "t_max_c": [30.0, 30.0, 30.0],
            "q_heat_max_kw": 50.0,
            "terminal_temperature_mode": "free",
        }
    )
    assert res_ramp["optimized"]["dp_target_t_c"][1] >= 22.0 - 1e-9
    assert res_ramp["optimized"]["t_cell_c"][1] >= 21.0
    assert res_ramp["optimized"]["t_cell_c"][2] >= 21.9


def test_regression_baseline_dominance_and_dp_metadata_sync() -> None:
    # Defect 4 Case A: sub-zero ambient + negative prices must never lose to feasible baseline
    res_a = simulate_bess_thermal_management(
        {
            "prices_eur_per_mwh": [-50.0] * 24,
            "t_ambient_c": [-20.0] * 24,
            "t_min_c": 15.0,
            "t_max_c": 30.0,
            "t_init_c": 16.0,
        }
    )
    assert res_a["comparison"]["net_savings_eur"] >= -1e-12
    assert (
        res_a["optimized"]["total_tms_and_deg_cost_eur"]
        <= res_a["baseline"]["total_tms_and_deg_cost_eur"] + 1e-12
    )

    # Defect 1 & 4 randomized check: whenever baseline is feasible for [t_min, t_max]
    # and terminal mode, optimized must dominate baseline AND dp_target_t_c must be synced
    rng = random.Random(70148)
    for _ in range(80):
        n = rng.choice([6, 12, 24])
        prices = [rng.uniform(-80.0, 250.0) for _ in range(n)]
        t_amb = [rng.uniform(-25.0, 45.0) for _ in range(n)]
        bess_p = [rng.uniform(-1000.0, 1000.0) for _ in range(n)]
        term_mode = rng.choice(["free", "at_most_initial"])
        params: dict[str, Any] = {
            "prices_eur_per_mwh": prices,
            "t_ambient_c": t_amb,
            "bess_power_kw": bess_p,
            "t_init_c": 20.0,
            "t_min_c": 12.0,
            "t_max_c": 34.0,
            "baseline_cool_setpoint_c": 24.0,
            "baseline_heat_setpoint_c": 15.0,
            "terminal_temperature_mode": term_mode,
            "chemistry": rng.choice(["lfp", "nmc_622", "nmc_811", "lto"]),
            "tms_architecture": rng.choice(["liquid_cooled", "air_cooled"]),
        }
        out = simulate_bess_thermal_management(params)
        base_tc = out["baseline"]["t_cell_c"]
        base_feas = all(12.0 - 1e-6 <= tc <= 34.0 + 1e-6 for tc in base_tc) and (
            term_mode == "free" or base_tc[-1] <= 20.0 + 1e-6
        )
        if base_feas:
            assert out["comparison"]["net_savings_eur"] >= -1e-12

        # dp_target_t_c must stay within physical bounds and match horizon length
        assert len(out["optimized"]["dp_target_t_c"]) == n
        assert math.isfinite(out["optimized"]["dp_objective_eur"])
        assert all(
            12.0 - 1e-5 <= tv <= 34.0 + 1e-5 for tv in out["optimized"]["dp_target_t_c"]
        )


def test_regression_slp_rejected_iter1_keeps_iter0_dp_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Defect 1 direct proof: force SLP iter 1 DP solution to be worse than iter 0,
    # and assert returned dp_objective_eur and dp_target_t_c match iter 0 (NOT iter 1)!
    real_solve = btm._solve_precooling_dp_exact
    captured: list[dict[str, Any]] = []

    def _spy_solve(*args: Any, **kwargs: Any) -> dict[str, Any]:
        sol = real_solve(*args, **kwargs)
        if len(captured) == 1:
            # Perturb iter 1 into a deliberately worse schedule (zero cooling on hot day)
            bad_sol = dict(sol)
            bad_sol["q_cool_kw"] = [0.0] * len(sol["q_cool_kw"])
            bad_sol["t_opt_c"] = [34.5] * len(sol["t_opt_c"])
            bad_sol["total_objective_eur"] = 999_999.0
            captured.append(bad_sol)
            return bad_sol
        captured.append(sol)
        return sol

    monkeypatch.setattr(btm, "_solve_precooling_dp_exact", _spy_solve)
    out = simulate_bess_thermal_management(
        {
            "prices_eur_per_mwh": [-30.0, -30.0, 250.0, 250.0, 250.0, 250.0],
            "t_ambient_c": [38.0] * 6,
            "bess_power_kw": [-600.0, -600.0, 800.0, 800.0, 800.0, 800.0],
            "t_init_c": 24.0,
            "t_min_c": 14.0,
            "t_max_c": 35.0,
            "baseline_cool_setpoint_c": 26.0,
            "terminal_temperature_mode": "free",
        }
    )
    assert len(captured) == 2
    assert out["optimized"]["dp_objective_eur"] == pytest.approx(
        captured[0]["total_objective_eur"], rel=1e-12
    )
    assert out["optimized"]["dp_target_t_c"] == pytest.approx(
        captured[0]["t_opt_c"], rel=1e-12
    )
    assert out["optimized"]["dp_objective_eur"] != pytest.approx(999_999.0)


# ---------------------------------------------------------------------------
# 12. Round 16 Verifier Regression Tests (Defects 1-6)
# ---------------------------------------------------------------------------
def test_regression_r16_d1_zero_price_no_simultaneous_cooling_heating() -> None:
    # Exact DP at price == 0.0 must never blend (q_cool_max, 0) with (0, q_heat_max)
    # Case A: true du == 0 standby (t_init == t_ambient == t_min) -> zero cooling & heating
    dp_zero = optimize_thermal_precooling_schedule(
        {
            "prices_eur_per_mwh": [0.0] * 24,
            "t_ambient_c": 22.0,
            "dt_hours": 1.0,
            "c_thermal_kwh_per_k": 5.6,
            "ua_amb_kw_per_k": 0.16,
            "t_init_c": 22.0,
            "t_min_c": 22.0,
            "t_max_c": 30.0,
            "q_cool_max_kw": 45.0,
            "q_heat_max_kw": 20.0,
            "cop_cool": 3.0,
            "cop_heat": 0.95,
            "base_aux_kw": 1.2,
            "arrhenius_holding_cost_eur_per_c": 0.0,
            "terminal_temperature_mode": "free",
        }
    )
    for qc, qh in zip(dp_zero["q_cool_kw"], dp_zero["q_heat_kw"], strict=True):
        assert min(qc, qh) == 0.0
        assert qc == pytest.approx(0.0, abs=1e-12)
        assert qh == pytest.approx(0.0, abs=1e-12)
    assert dp_zero["aux_energy_kwh"] == pytest.approx(1.2 * 24.0, abs=1e-9)
    assert dp_zero["max_thermal_balance_error_c"] < 1e-10

    # Case B: full 2-node simulation at zero price across a wide [15, 30] C band must
    # never run simultaneous cooling + heating or inflate tms_aux_kwh (~5x before fix)
    sim_zero = simulate_bess_thermal_management(
        {
            "prices_eur_per_mwh": [0.0] * 24,
            "t_ambient_c": 22.0,
            "bess_power_kw": 0.0,
            "t_init_c": 22.0,
            "t_min_c": 15.0,
            "t_max_c": 30.0,
            "terminal_temperature_mode": "free",
        }
    )
    for qc, qh in zip(
        sim_zero["optimized"]["q_cool_kw"],
        sim_zero["optimized"]["q_heat_kw"],
        strict=True,
    ):
        assert min(qc, qh) == 0.0
    assert (
        sim_zero["optimized"]["tms_aux_kwh"] < 2.0 * sim_zero["baseline"]["tms_aux_kwh"]
    )


def test_regression_r16_d2_terminal_mode_and_feasibility_ranking(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Part A: t_cool_init_c != t_init_c must still honor terminal target cfg.t_init_c
    for mode in ("at_most_initial", "equal_initial"):
        for t_cool_init in (15.0, 32.0):
            out = simulate_bess_thermal_management(
                {
                    "prices_eur_per_mwh": [40.0, 60.0, 120.0, 200.0, 80.0, 50.0],
                    "t_ambient_c": 32.0,
                    "bess_power_kw": [600.0] * 6,
                    "t_init_c": 24.0,
                    "t_cool_init_c": t_cool_init,
                    "t_min_c": 15.0,
                    "t_max_c": 35.0,
                    "terminal_temperature_mode": mode,
                }
            )
            final_tc = out["optimized"]["final_cell_temp_c"]
            if mode == "at_most_initial":
                assert final_tc <= 24.0 + 1e-6
            else:
                assert abs(final_tc - 24.0) <= 1e-6

    # Part B: infeasible optimized schedule with lower cost must lose to feasible baseline
    real_solve = btm._solve_precooling_dp_exact

    def _force_infeasible_dp(*args: Any, **kwargs: Any) -> dict[str, Any]:
        sol = real_solve(*args, **kwargs)
        bad = dict(sol)
        # Zero cooling on a hot day with tiny q_cool_max so terminal clamp cannot recover
        bad["q_cool_kw"] = [0.0] * len(sol["q_cool_kw"])
        bad["q_heat_kw"] = [0.0] * len(sol["q_heat_kw"])
        return bad

    monkeypatch.setattr(btm, "_solve_precooling_dp_exact", _force_infeasible_dp)
    out_fb = simulate_bess_thermal_management(
        {
            "prices_eur_per_mwh": [500.0] * 6,
            "t_ambient_c": 42.0,
            "bess_power_kw": [800.0] * 6,
            "t_init_c": 24.0,
            "t_min_c": 15.0,
            "t_max_c": 35.0,
            "q_cool_max_kw": 25.0,
            "baseline_cool_setpoint_c": 23.5,
            "terminal_temperature_mode": "at_most_initial",
        }
    )
    assert out_fb["baseline"]["final_cell_temp_c"] <= 24.0 + 1e-6
    assert out_fb["optimized"]["final_cell_temp_c"] <= 24.0 + 1e-6
    assert out_fb["optimized"]["total_tms_and_deg_cost_eur"] == pytest.approx(
        out_fb["baseline"]["total_tms_and_deg_cost_eur"], rel=1e-12
    )

    # Part C: feasible SLP iter 0 must beat an infeasible cheaper SLP iter 1
    call_count = 0

    def _infeasible_iter1_dp(*args: Any, **kwargs: Any) -> dict[str, Any]:
        nonlocal call_count
        sol = real_solve(*args, **kwargs)
        call_count += 1
        if call_count == 2:
            bad = dict(sol)
            bad["q_cool_kw"] = [0.0] * len(sol["q_cool_kw"])
            bad["q_heat_kw"] = [0.0] * len(sol["q_heat_kw"])
            return bad
        return sol

    monkeypatch.setattr(btm, "_solve_precooling_dp_exact", _infeasible_iter1_dp)
    out_slp = simulate_bess_thermal_management(
        {
            "prices_eur_per_mwh": [500.0] * 6,
            "t_ambient_c": 42.0,
            "bess_power_kw": [800.0] * 6,
            "t_init_c": 24.0,
            "t_min_c": 15.0,
            "t_max_c": 35.0,
            "q_cool_max_kw": 25.0,
            "baseline_cool_setpoint_c": 30.0,  # baseline infeasible for at_most_initial
            "terminal_temperature_mode": "at_most_initial",
        }
    )
    assert call_count == 2
    assert out_slp["baseline"]["final_cell_temp_c"] > 24.0 + 1e-3
    assert out_slp["optimized"]["final_cell_temp_c"] <= 24.0 + 1e-6


def test_regression_r16_d3_scheduled_envelope_clamp_no_simultaneous_actuators() -> None:
    cfg = btm._parse_container_config(
        {
            "t_init_c": 25.0,
            "t_min_c": 23.0,
            "t_max_c": 28.0,
            "q_cool_max_kw": 60.0,
            "q_heat_max_kw": 30.0,
            "terminal_temperature_mode": "free",
        },
        n_steps=2,
    )
    # Step 0: excessive scheduled heating overshoots t_max_c (28 C) -> must reduce q_heat first
    # Step 1: excessive scheduled cooling undershoots t_min_c (23 C) -> must reduce q_cool first
    run = btm._run_two_node_trajectory(
        cfg=cfg,
        prices_eur_per_mwh=[100.0, 100.0],
        t_ambient_c=[25.0, 25.0],
        bess_power_kw=[0.0, 0.0],
        solar_irradiance_w_m2=[0.0, 0.0],
        dt_hours=[1.0, 1.0],
        soc_external=None,
        mode="scheduled",
        sched_q_cool_kw=[0.0, 60.0],
        sched_q_heat_kw=[30.0, 0.0],
        include_timeseries=True,
    )
    for t in range(2):
        assert min(run["q_cool_kw"][t], run["q_heat_kw"][t]) == 0.0
        assert 23.0 - 1e-6 <= run["t_cell_c"][t] <= 28.0 + 1e-6
    # Step 0 should have reduced heating (not run cooling alongside heating)
    assert run["q_cool_kw"][0] == 0.0
    assert run["q_heat_kw"][0] < 30.0
    # Step 1 should have reduced cooling (not run heating alongside cooling)
    assert run["q_heat_kw"][1] == 0.0
    assert run["q_cool_kw"][1] < 60.0


def test_regression_r16_d4_discharge_near_soc_min_first_law_conservation() -> None:
    e_kwh = 2000.0
    v_nom = 1000.0
    inv_eff = 0.97
    r_ref = 0.15
    soc_0 = 0.08
    soc_min = 0.05
    dt_h = 1.0
    t_init = 25.0

    out = simulate_bess_thermal_management(
        {
            "prices_eur_per_mwh": [100.0],
            "t_ambient_c": 25.0,
            "bess_power_kw": [1000.0],
            "dt_hours": dt_h,
            "energy_capacity_kwh": e_kwh,
            "nominal_dc_voltage_v": v_nom,
            "inverter_efficiency": inv_eff,
            "r_int_ref_ohm": r_ref,
            "soc_min": soc_min,
            "initial_soc": soc_0,
            "t_init_c": t_init,
            "terminal_temperature_mode": "free",
        }
    )
    base = out["baseline"]
    p_dis_ac = base["discharge_ac_kwh"] / dt_h
    p_dc_bus = p_dis_ac / inv_eff
    i_chg = -(p_dc_bus * 1000.0) / v_nom
    chem = CHEMISTRY_PRESETS["lfp"]
    r_est, _, _ = btm._eval_r_int_ohm(
        t_init,
        soc_0,
        r_ref,
        chem["ea_resistance_j_per_mol"],
        chem["k_soc_lo"],
        chem["k_soc_hi"],
    )
    p_ohm = (i_chg * i_chg * r_est) / 1000.0
    max_chem_kw = (soc_0 - soc_min) * e_kwh / dt_h
    k_ohm = (1000.0 * r_est) / (v_nom * v_nom)
    expected_dc = (2.0 * max_chem_kw) / (
        1.0 + math.sqrt(1.0 + 4.0 * k_ohm * max_chem_kw)
    )

    assert p_dc_bus == pytest.approx(expected_dc, rel=1e-12)
    assert p_ohm > 0.5  # non-trivial ohmic loss must NOT be hidden
    e_chem_depleted = (soc_0 - base["final_soc"]) * e_kwh
    # Exact first-law conservation: DC bus output + ohmic heat == chemical energy depleted
    assert (p_dc_bus + p_ohm) * dt_h == pytest.approx(e_chem_depleted, abs=1e-11)
    assert base["final_soc"] == pytest.approx(soc_min, abs=1e-12)
    # Gross RTE must reflect both inverter & ohmic losses (strictly below inv_eff)
    assert base["gross_rte"] < inv_eff


def test_regression_r16_d5_depq_renormalize_subnormal_width_no_inf_shadow_prices() -> (
    None
):
    depq = btm._ThermalSlopeTrickDEPQ()
    depq.push(-1.0, 1.0)
    depq.push(1.0, 1.0)
    for _ in range(16):
        depq.apply_retention(1e-25)
    assert all(math.isfinite(s) for s, _ in depq._min_heap)
    assert all(math.isfinite(s) for s, _ in depq._max_heap)

    n = 2000
    for term_mode in ("free", "at_most_initial", "equal_initial"):
        out = optimize_thermal_precooling_schedule(
            {
                "prices_eur_per_mwh": [-20.0 if i % 7 == 0 else 80.0 for i in range(n)],
                "t_ambient_c": 25.0,
                "dt_hours": 1.0,
                "c_thermal_kwh_per_k": 1.0,
                "ua_amb_kw_per_k": 0.9,
                "t_init_c": 22.0,
                "t_min_c": 15.0,
                "t_max_c": 30.0,
                "q_cool_max_kw": 30.0,
                "q_heat_max_kw": 30.0,
                "cop_cool": 3.0,
                "cop_heat": 0.95,
                "terminal_temperature_mode": term_mode,
            }
        )
        assert all(math.isfinite(x) for x in out["shadow_prices_eur_per_c"])
        assert out["max_thermal_balance_error_c"] < 1e-10


@pytest.mark.parametrize(
    ("name", "soc_0", "soc_rate", "p_dc_kw"),
    [
        ("cross_soc_1_up", 0.85, 0.50, -3000.0),
        ("cross_soc_0_down", 0.15, -0.50, 3000.0),
        ("cross_05_and_1_up", 0.10, 1.20, -3000.0),
        ("cross_05_and_0_down", 0.90, -1.20, 3000.0),
    ],
)
def test_regression_r16_d6_etd4rk_splits_soc_zero_and_one_clamp_knots(
    name: str,
    soc_0: float,
    soc_rate: float,
    p_dc_kw: float,
) -> None:
    case: dict[str, Any] = {
        "t_cell_c": 28.0,
        "t_cool_c": 22.0,
        "t_ambient_c": 35.0,
        "dt_hours": 1.0,
        "bess_dc_power_kw": p_dc_kw,
        "soc": soc_0,
        "soc_rate_per_h": soc_rate,
        "q_cool_kw": 40.0,
        "chemistry": "nmc_811",
    }
    out = step_two_node_electro_thermal_ode(case)
    ref_tc, ref_tk = _scipy_reference_two_node_ode(case)
    assert abs(out["t_cell_end_c"] - ref_tc) < 1e-7, f"{name}: cell err"
    assert abs(out["t_cool_end_c"] - ref_tk) < 1e-7, f"{name}: cool err"
    assert abs(out["energy_balance_residual_kwh"]) < 1e-9, f"{name}: energy residual"
