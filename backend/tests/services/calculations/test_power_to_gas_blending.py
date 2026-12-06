"""Comprehensive tests for ISO 6976 Power-to-Gas H2 blending, Sabatier, and linepack."""

from __future__ import annotations

import ast
import copy
import math
import random
from pathlib import Path
from typing import Any

import pytest
from scipy.optimize import linprog  # type: ignore[import-untyped]

from app.services.calculations import power_to_gas_blending as p2g
from app.services.calculations.power_to_gas_blending import (
    calculate_power_to_gas_blending,
    compute_iso6976_gas_properties,
    evaluate_sabatier_conversion,
    solve_max_h2_blend_fraction,
)


# ---------------------------------------------------------------------------
# 1. Purity & static checks (stdlib-only imports, zero bare sum())
# ---------------------------------------------------------------------------
def test_module_purity_stdlib_only_and_no_bare_sum() -> None:
    module_path = Path(p2g.__file__)
    tree = ast.parse(module_path.read_text(encoding="utf-8"))

    allowed_imports = {"__future__", "math", "dataclasses", "collections.abc", "typing"}
    imported: set[str] = set()
    bare_sum_calls: list[int] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            assert node.module is not None
            imported.add(node.module)
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id == "sum":
                bare_sum_calls.append(node.lineno)

    assert imported <= allowed_imports, (
        f"Unexpected imports: {imported - allowed_imports}"
    )
    assert bare_sum_calls == [], f"Bare sum() found at lines: {bare_sum_calls}"


# ---------------------------------------------------------------------------
# 2. ISO 6976:2016 reference pure-component & mixture verification
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    (
        "component",
        "expected_molar_mass",
        "expected_hhv_25_0",
        "expected_lhv_25_0",
        "expected_wobbe_s_25_0",
    ),
    [
        # ISO 6976:2016 real-gas reference values at 25 °C combustion / 0 °C metering, 101.325 kPa
        ("CH4", 16.04246, 39.8285, 35.8916, 53.470),
        ("H2", 2.01588, 12.7523, 10.7888, 48.353),
        ("C2H6", 30.06904, 70.3284, 64.3775, 68.703),
        ("C3H8", 44.09562, 101.1816, 93.1536, 81.143),
        ("N2", 28.0134, 0.0, 0.0, 0.0),
        ("CO2", 44.0095, 0.0, 0.0, 0.0),
    ],
)
def test_iso6976_pure_components_25_0(
    component: str,
    expected_molar_mass: float,
    expected_hhv_25_0: float,
    expected_lhv_25_0: float,
    expected_wobbe_s_25_0: float,
) -> None:
    res = compute_iso6976_gas_properties(
        {"composition": {component: 1.0}, "reference_condition": "25_0"}
    )
    assert res["molar_mass_g_per_mol"] == pytest.approx(expected_molar_mass, rel=1e-6)
    assert res["hhv_mj_nm3"] == pytest.approx(expected_hhv_25_0, rel=1e-4)
    assert res["lhv_mj_nm3"] == pytest.approx(expected_lhv_25_0, rel=1e-4)
    assert res["hhv_kwh_nm3"] == pytest.approx(res["hhv_mj_nm3"] / 3.6, rel=1e-12)
    assert res["lhv_kwh_nm3"] == pytest.approx(res["lhv_mj_nm3"] / 3.6, rel=1e-12)
    assert res["wobbe_superior_mj_nm3"] == pytest.approx(
        expected_wobbe_s_25_0, rel=1e-3
    )
    assert res["wobbe_superior_mj_nm3"] == pytest.approx(
        res["hhv_mj_nm3"] / math.sqrt(res["relative_density"]), rel=1e-12
    )
    assert res["wobbe_inferior_mj_nm3"] == pytest.approx(
        res["lhv_mj_nm3"] / math.sqrt(res["relative_density"]), rel=1e-12
    )


def test_iso6976_15_15_reference_condition_and_presets() -> None:
    ch4_15 = compute_iso6976_gas_properties(
        {
            "composition": {"CH4": 1.0},
            "reference_condition": "15_15",
            "grid_spec": "H_gas",
        }
    )
    # Pure CH4 at 15/15 °C: HHV ~ 37.78 MJ/Sm³, Wobbe ~ 50.72 MJ/Sm³
    assert ch4_15["hhv_mj_nm3"] == pytest.approx(37.779, rel=1e-3)
    assert ch4_15["wobbe_superior_mj_nm3"] == pytest.approx(50.72, rel=1e-3)
    assert ch4_15["wobbe_compliant"] is True
    assert ch4_15["is_compliant"] is True

    # Dutch G-gas (L-gas) preset at 25/0 °C: W_s in [43.46, 44.41] MJ/Nm³
    g_gas = compute_iso6976_gas_properties(
        {
            "composition": {
                "CH4": 0.813,
                "N2": 0.143,
                "C2H6": 0.029,
                "CO2": 0.009,
                "C3H8": 0.006,
            },
            "reference_condition": "25_0",
            "grid_spec": "L_gas",
        }
    )
    assert 43.46 <= g_gas["wobbe_superior_mj_nm3"] <= 44.41
    assert g_gas["wobbe_compliant"] is True
    assert g_gas["h2_vol_compliant"] is True
    assert g_gas["is_compliant"] is True

    # Custom grid spec and H2 cap violation check
    high_h2 = compute_iso6976_gas_properties(
        {
            "composition": {"CH4": 0.75, "H2": 0.25},
            "grid_spec": "custom",
            "wobbe_min_mj_nm3": 45.0,
            "wobbe_max_mj_nm3": 55.0,
            "h2_max_vol_fraction": 0.20,
        }
    )
    assert high_h2["wobbe_compliant"] is True
    assert high_h2["h2_vol_compliant"] is False
    assert high_h2["is_compliant"] is False


def test_iso6976_simplex_renormalization_within_tolerance() -> None:
    res = compute_iso6976_gas_properties(
        {"composition": {"CH4": 0.9000003, "C2H6": 0.10}}
    )
    assert math.fsum(res["composition"].values()) == pytest.approx(1.0, abs=1e-12)


# ---------------------------------------------------------------------------
# 3. Exact bisection Wobbe / H2 blend ceiling solver
# ---------------------------------------------------------------------------
def test_solve_max_h2_blend_h_gas_vol_cap_binds() -> None:
    res = solve_max_h2_blend_fraction(
        {
            "base_composition": {
                "CH4": 0.90,
                "C2H6": 0.05,
                "C3H8": 0.01,
                "N2": 0.03,
                "CO2": 0.01,
            },
            "grid_spec": "H_gas",
            "h2_max_vol_fraction": 0.20,
        }
    )
    assert res["base_gas_compliant"] is True
    assert res["binding_constraint"] == "h2_vol_cap"
    assert res["max_h2_injection_fraction"] == pytest.approx(0.20, abs=1e-12)
    assert res["max_h2_total_vol_fraction"] == pytest.approx(0.20, abs=1e-12)
    # 20% vol H2 in H-gas is ~6.6–7.1% LHV energy
    assert 0.06 <= res["max_h2_energy_fraction_lhv"] <= 0.075
    assert res["blended_properties"]["is_compliant"] is True
    assert res["wobbe_margin_mj_nm3"] > 0.0


def test_solve_max_h2_blend_l_gas_wobbe_min_binds_strictly_before_vol_cap() -> None:
    g_gas = {"CH4": 0.813, "N2": 0.143, "C2H6": 0.029, "CO2": 0.009, "C3H8": 0.006}
    res = solve_max_h2_blend_fraction(
        {
            "base_composition": g_gas,
            "grid_spec": "L_gas",
            "h2_max_vol_fraction": 0.20,
        }
    )
    assert res["base_gas_compliant"] is True
    assert res["binding_constraint"] == "wobbe_min"
    f_max = res["max_h2_injection_fraction"]
    assert 0.0 < f_max < 0.20
    assert res["blended_properties"]["is_compliant"] is True
    assert res["blended_properties"]["wobbe_superior_mj_nm3"] == pytest.approx(
        43.46, abs=1e-6
    )

    # Every intermediate blend in [0, f_max] must comply; f_max + 1e-4 must violate
    for frac in (0.0, 0.25 * f_max, 0.5 * f_max, 0.99 * f_max, f_max):
        comp = {k: (1.0 - frac) * v for k, v in g_gas.items()}
        comp["H2"] = frac
        props = compute_iso6976_gas_properties(
            {"composition": comp, "grid_spec": "L_gas"}
        )
        assert props["is_compliant"] is True

    over = min(0.20, f_max + 1e-4)
    comp_over = {k: (1.0 - over) * v for k, v in g_gas.items()}
    comp_over["H2"] = over
    props_over = compute_iso6976_gas_properties(
        {"composition": comp_over, "grid_spec": "L_gas"}
    )
    assert props_over["wobbe_compliant"] is False


def test_solve_max_h2_blend_existing_h2_and_noncompliant_base() -> None:
    # Base gas already contains 5% H2 with 10% statutory cap
    res_pre = solve_max_h2_blend_fraction(
        {
            "base_composition": {"CH4": 0.95, "H2": 0.05},
            "grid_spec": "H_gas",
            "h2_max_vol_fraction": 0.10,
        }
    )
    assert res_pre["base_gas_compliant"] is True
    assert res_pre["max_h2_total_vol_fraction"] == pytest.approx(0.10, abs=1e-12)
    assert res_pre["max_h2_injection_fraction"] == pytest.approx(0.05 / 0.95, abs=1e-12)

    # Base gas already at cap
    res_at_cap = solve_max_h2_blend_fraction(
        {
            "base_composition": {"CH4": 0.90, "H2": 0.10},
            "grid_spec": "H_gas",
            "h2_max_vol_fraction": 0.10,
        }
    )
    assert res_at_cap["base_gas_compliant"] is True
    assert res_at_cap["max_h2_injection_fraction"] == 0.0
    assert res_at_cap["binding_constraint"] == "h2_vol_cap"

    # Base gas exceeds H2 cap
    res_bad_h2 = solve_max_h2_blend_fraction(
        {
            "base_composition": {"CH4": 0.85, "H2": 0.15},
            "grid_spec": "H_gas",
            "h2_max_vol_fraction": 0.10,
        }
    )
    assert res_bad_h2["base_gas_compliant"] is False
    assert res_bad_h2["max_h2_injection_fraction"] == 0.0
    assert res_bad_h2["binding_constraint"] == "base_h2_exceeds_cap"

    # Base gas Wobbe out of spec (pure N2)
    res_bad_w = solve_max_h2_blend_fraction(
        {
            "base_composition": {"N2": 1.0},
            "grid_spec": "H_gas",
        }
    )
    assert res_bad_w["base_gas_compliant"] is False
    assert res_bad_w["max_h2_injection_fraction"] == 0.0
    assert res_bad_w["binding_constraint"] == "base_wobbe_out_of_spec"

    # Base gas where H2 raises Wobbe into upper limit (wobbe_max binds on very lean N2/CH4 mix)
    # 20% CH4 + 80% N2 has low Wobbe (~7.2); adding H2 raises Wobbe!
    lean_base = {"CH4": 0.20, "N2": 0.80}
    lean_w0 = compute_iso6976_gas_properties(
        {
            "composition": lean_base,
            "grid_spec": "custom",
            "wobbe_min_mj_nm3": 1.0,
            "wobbe_max_mj_nm3": 100.0,
        }
    )["wobbe_superior_mj_nm3"]
    res_wmax = solve_max_h2_blend_fraction(
        {
            "base_composition": lean_base,
            "grid_spec": "custom",
            "wobbe_min_mj_nm3": lean_w0 - 1.0,
            "wobbe_max_mj_nm3": lean_w0 + 0.5,
            "h2_max_vol_fraction": 0.20,
        }
    )
    assert res_wmax["base_gas_compliant"] is True
    assert res_wmax["binding_constraint"] == "wobbe_max"
    assert res_wmax["blended_properties"]["wobbe_superior_mj_nm3"] == pytest.approx(
        lean_w0 + 0.5, abs=1e-6
    )


# ---------------------------------------------------------------------------
# 4. Stoichiometric Sabatier methanation & electrolyser coupling
# ---------------------------------------------------------------------------
def test_sabatier_stoichiometry_mass_and_energy_conservation() -> None:
    res = evaluate_sabatier_conversion(
        {
            "electrolyser_input_kwh": 10_000.0,
            "eta_elec_lhv": 0.70,
            "conversion_efficiency": 1.0,
            "eta_heat_recovery": 0.80,
        }
    )
    # Electrolyser energy split
    assert res["h2_input_kwh_lhv"] == pytest.approx(7_000.0, rel=1e-12)
    assert res["electrolyser_loss_kwh"] == pytest.approx(3_000.0, rel=1e-12)

    # Exact molar stoichiometry: CO2 + 4 H2 -> CH4 + 2 H2O
    assert res["co2_in_mol"] == pytest.approx(res["h2_in_mol"] / 4.0, rel=1e-12)
    assert res["ch4_out_mol"] == pytest.approx(res["co2_in_mol"], rel=1e-12)
    assert res["h2o_out_mol"] == pytest.approx(2.0 * res["ch4_out_mol"], rel=1e-12)

    # Exact stoichiometric mass ratios: 8.06352 g H2 + 44.0095 g CO2 -> 16.04246 g CH4 + 36.03056 g H2O
    assert res["co2_in_kg"] / res["h2_in_kg"] == pytest.approx(
        44.0095 / 8.06352, rel=1e-12
    )
    assert res["ch4_out_kg"] / res["h2_in_kg"] == pytest.approx(
        16.04246 / 8.06352, rel=1e-12
    )
    assert res["h2o_out_kg"] / res["h2_in_kg"] == pytest.approx(
        36.03056 / 8.06352, rel=1e-12
    )
    assert abs(res["mass_balance_error_kg"]) <= 1e-11
    assert abs(res["sabatier_energy_balance_error_kwh"]) <= 1e-11
    assert abs(res["system_energy_balance_error_kwh"]) <= 1e-11

    # Exothermic enthalpy (~165 kJ/mol) and thermodynamic LHV ceiling (~83%)
    assert res["exothermic_enthalpy_kj_per_mol"] == pytest.approx(164.73, abs=1e-6)
    assert 0.82 < res["eta_sabatier_lhv"] < 0.831
    assert res["waste_heat_recovered_kwh"] == pytest.approx(
        0.80 * res["exothermic_heat_total_kwh"], rel=1e-12
    )
    assert res["eta_overall_chp_lhv"] > res["eta_power_to_sng_lhv"]


def test_sabatier_partial_conversion_h2_input_and_zero_case() -> None:
    res = evaluate_sabatier_conversion(
        {
            "h2_input_kwh_lhv": 1_000.0,
            "eta_elec_lhv": 0.65,
            "conversion_efficiency": 0.95,
            "eta_heat_recovery": 0.75,
            "reference_condition": "15_15",
        }
    )
    assert res["electrolyser_input_kwh"] == pytest.approx(1_000.0 / 0.65, rel=1e-12)
    assert res["h2_unconverted_kg"] == pytest.approx(0.05 * res["h2_in_kg"], rel=1e-12)
    assert res["h2_reacted_kg"] == pytest.approx(0.95 * res["h2_in_kg"], rel=1e-12)
    assert abs(res["mass_balance_error_kg"]) <= 1e-12
    assert abs(res["sabatier_energy_balance_error_kwh"]) <= 1e-12
    assert abs(res["system_energy_balance_error_kwh"]) <= 1e-12
    assert res["eta_sabatier_lhv"] == pytest.approx(
        0.95 * res["eta_sabatier_thermo_max"], rel=1e-12
    )

    zero = evaluate_sabatier_conversion({"h2_input_kwh_lhv": 0.0})
    assert zero["ch4_out_kwh_lhv"] == 0.0
    assert zero["eta_overall_chp_lhv"] == 0.0
    assert zero["mass_balance_error_kg"] == 0.0


# ---------------------------------------------------------------------------
# 5. Multi-timestep Power-to-Gas dispatch, Wobbe split & linepack arbitrage
# ---------------------------------------------------------------------------
def test_dispatch_automated_direct_h2_to_sabatier_overflow_h_gas_and_l_gas() -> None:
    # Abundant cheap power + moderate gas demand -> direct H2 hits exact ceiling,
    # excess H2 overflows into Sabatier methanation + district waste heat!
    for grid_spec in ("H_gas", "L_gas"):
        res = calculate_power_to_gas_blending(
            {
                "elec_price_eur_per_kwh": [0.01, -0.02, 0.005, 0.15],
                "gas_demand_kw_th": [10_000.0, 10_000.0, 10_000.0, 10_000.0],
                "gas_price_eur_per_kwh_th": 0.06,
                "grid_spec": grid_spec,
                "p_elec_max_kw": 20_000.0,
                "eta_elec_lhv": 0.70,
                "p_sabatier_h2_max_kw": 12_000.0,
                "co2_price_eur_per_t": 40.0,
                "heat_credit_eur_per_kwh_th": 0.04,
            }
        )
        kpis = res["kpis"]
        ts = res["timeseries"]
        meta = res["metadata"]

        assert kpis["all_constraints_compliant"] is True
        assert kpis["total_h2_direct_kwh_lhv"] > 0.0
        assert kpis["total_sng_kwh_lhv"] > 0.0
        assert kpis["total_waste_heat_recovered_kwh"] > 0.0
        assert kpis["total_co2_consumed_kg"] > 0.0
        assert kpis["total_net_cost_eur"] < kpis["baseline_gas_only_cost_eur"]

        # Step 3 has expensive grid power (0.15 EUR/kWh) -> electrolyser stays OFF
        assert ts["electrolyser_power_kw"][3] == pytest.approx(0.0, abs=1e-12)
        assert ts["natgas_import_kwh_th"][3] == pytest.approx(10_000.0, rel=1e-12)

        # L-gas requires automatic N2 ballasting of Sabatier SNG; H-gas uses pure CH4
        if grid_spec == "L_gas":
            assert meta["sng_n2_ballast_fraction"] > 0.10
            assert meta["binding_blend_constraint"] == "wobbe_min"
        else:
            assert meta["sng_n2_ballast_fraction"] == 0.0
            assert meta["binding_blend_constraint"] == "h2_vol_cap"

        assert abs(kpis["gas_energy_balance_error_kwh"]) <= 1e-9
        assert abs(kpis["sabatier_mass_balance_error_kg"]) <= 1e-9
        assert abs(kpis["electrolyser_energy_balance_error_kwh"]) <= 1e-9


def test_dispatch_linepack_diurnal_arbitrage_and_terminal_enforcement() -> None:
    # 24-hour diurnal cycle: morning peak (h=6..9), midday solar/negative EPEX surplus (h=11..14),
    # evening peak (h=18..21). Compare with vs without linepack!
    elec_prices = [0.09] * 24
    curtailed_res = [0.0] * 24
    gas_demand = [2_000.0] * 24
    gas_prices = [0.06] * 24

    for h in range(6, 10):
        gas_demand[h] = 8_000.0
        gas_prices[h] = 0.08
    for h in range(11, 15):
        elec_prices[h] = -0.02
        curtailed_res[h] = 5_000.0
        gas_demand[h] = 1_000.0
    for h in range(18, 22):
        gas_demand[h] = 8_000.0
        gas_prices[h] = 0.085

    common: dict[str, Any] = {
        "elec_price_eur_per_kwh": elec_prices,
        "gas_demand_kw_th": gas_demand,
        "gas_price_eur_per_kwh_th": gas_prices,
        "curtailed_res_kw": curtailed_res,
        "p_elec_max_kw": 25_000.0,
        "eta_elec_lhv": 0.70,
        "p_sabatier_h2_max_kw": 20_000.0,
        "co2_price_eur_per_t": 40.0,
        "heat_credit_eur_per_kwh_th": 0.04,
    }

    no_lp = calculate_power_to_gas_blending({**common, "pipe_geometric_volume_m3": 0.0})
    with_lp = calculate_power_to_gas_blending(
        {
            **common,
            "pipe_diameter_m": 0.5,
            "pipe_length_m": 10_000.0,
            "p_min_bar": 20.0,
            "p_max_bar": 40.0,
            "p_init_bar": 30.0,
            "compression_kwh_per_kwh_th": 0.015,
            "linepack_max_flow_kw_th": 15_000.0,
            "enforce_terminal_linepack": True,
        }
    )
    free_terminal_lp = calculate_power_to_gas_blending(
        {
            **common,
            "pipe_diameter_m": 0.5,
            "pipe_length_m": 10_000.0,
            "p_min_bar": 20.0,
            "p_max_bar": 40.0,
            "p_init_bar": 30.0,
            "compression_kwh_per_kwh_th": 0.015,
            "enforce_terminal_linepack": False,
        }
    )

    # Linepack strictly outperforms no-linepack, and free terminal <= enforced terminal
    assert with_lp["kpis"]["total_net_cost_eur"] < no_lp["kpis"]["total_net_cost_eur"]
    assert (
        free_terminal_lp["kpis"]["total_net_cost_eur"]
        <= with_lp["kpis"]["total_net_cost_eur"] + 1e-6
    )

    # Both morning draw-then-refill and midday pack-then-discharge should operate
    assert with_lp["kpis"]["total_linepack_charged_kwh"] > 0.0
    assert with_lp["kpis"]["total_linepack_discharged_kwh"] > 0.0
    assert with_lp["kpis"]["min_pressure_bar"] < 30.0
    assert with_lp["kpis"]["max_pressure_bar"] > 30.0
    assert with_lp["kpis"]["linepack_delta_kwh"] == pytest.approx(0.0, abs=1e-9)
    assert with_lp["kpis"]["all_constraints_compliant"] is True
    assert abs(with_lp["kpis"]["gas_energy_balance_error_kwh"]) <= 1e-8
    assert abs(with_lp["kpis"]["linepack_balance_error_kwh"]) <= 1e-9

    # Free terminal drains initial linepack headroom profitably
    assert (
        free_terminal_lp["kpis"]["linepack_final_kwh"]
        < free_terminal_lp["kpis"]["linepack_initial_kwh"]
    )
    assert free_terminal_lp["kpis"]["all_constraints_compliant"] is True
    assert abs(free_terminal_lp["kpis"]["gas_energy_balance_error_kwh"]) <= 1e-8


def test_dispatch_base_gas_flow_nm3_and_curtailed_res_priority_and_edge_cases() -> None:
    # Test base_gas_flow_nm3_per_h path + curtailed RES used before positive grid power
    res = calculate_power_to_gas_blending(
        {
            "elec_price_eur_per_kwh": [0.12, 0.12, 0.0],
            "base_gas_flow_nm3_per_h": [500.0, 0.0, 500.0],
            "gas_price_eur_per_kwh_th": [0.06, 0.06, 0.06],
            "curtailed_res_kw": [2_000.0, 2_000.0, 1_000.0],
            "p_elec_max_kw": 5_000.0,
            "p_sabatier_h2_max_kw": 4_000.0,
            "pipe_geometric_volume_m3": 100.0,
            "p_min_bar": 30.0,
            "p_max_bar": 30.0,  # Zero usable pressure band
        }
    )
    kpis = res["kpis"]
    ts = res["timeseries"]
    assert kpis["all_constraints_compliant"] is True
    # Step 0: curtailed RES (free) used, zero grid electricity (too expensive at 0.12)
    assert ts["curtailed_res_used_kw"][0] > 0.0
    assert ts["grid_elec_used_kw"][0] == pytest.approx(0.0, abs=1e-12)
    # Step 1: zero demand, zero usable linepack -> zero dispatch, compliant Wobbe
    assert ts["gas_demand_kwh_th"][1] == 0.0
    assert ts["electrolyser_power_kw"][1] == 0.0
    # Step 2: 0.0 EUR/kWh grid -> curtailed RES still prioritized first, then grid
    assert ts["curtailed_res_used_kw"][2] == pytest.approx(1_000.0, rel=1e-12)
    assert kpis["total_net_cost_eur"] < kpis["baseline_gas_only_cost_eur"]

    # Zero electrolyser capacity -> exact baseline gas-only match
    zero_el = calculate_power_to_gas_blending(
        {
            "elec_price_eur_per_kwh": [-0.05, 0.01],
            "gas_demand_kw_th": [1_000.0, 2_000.0],
            "gas_price_eur_per_kwh_th": 0.05,
            "p_elec_max_kw": 0.0,
            "pipe_geometric_volume_m3": 0.0,
        }
    )
    assert zero_el["kpis"]["total_net_cost_eur"] == pytest.approx(
        zero_el["kpis"]["baseline_gas_only_cost_eur"], rel=1e-12
    )
    assert zero_el["kpis"]["total_p2g_gas_kwh_th"] == 0.0


def _solve_stage2_highs_lp_oracle(params: dict[str, Any]) -> tuple[float, float]:
    """Independent SciPy HiGHS Stage-2 LP oracle returning (dp_cost, lp_cost)."""
    p_s1 = dict(params)
    p_s1["pipe_geometric_volume_m3"] = 0.0
    p_s1.pop("pipe_diameter_m", None)
    p_s1.pop("pipe_length_m", None)
    s1 = calculate_power_to_gas_blending(p_s1)
    full = calculate_power_to_gas_blending(params)

    meta = full["metadata"]
    cap = float(meta["linepack_usable_kwh"])
    x0 = float(meta["linepack_init_kwh"]) - float(meta["linepack_min_kwh"])
    dt = float(meta["dt_hours"])
    n = int(meta["n_steps"])
    dp_cost = float(full["kpis"]["total_net_cost_eur"])
    if cap <= 1e-12:
        return dp_cost, dp_cost

    lp_max_flow_kw = params.get("linepack_max_flow_kw_th")
    flow_cap = cap if lp_max_flow_kw is None else min(cap, float(lp_max_flow_kw) * dt)
    elec_prices: list[float] = list(params["elec_price_eur_per_kwh"])
    raw_gp = params["gas_price_eur_per_kwh_th"]
    gas_prices = (
        [float(raw_gp)] * n
        if isinstance(raw_gp, (int, float))
        else [float(x) for x in raw_gp]
    )
    curt_kw: list[float] = (
        [0.0] * n
        if params.get("curtailed_res_kw") is None
        else [float(x) for x in params["curtailed_res_kw"]]
    )
    p_elec = float(params.get("p_elec_max_kw", 0.0))
    eta_elec = float(params.get("eta_elec_lhv", 0.68))
    p_sab = float(params.get("p_sabatier_h2_max_kw", 0.0))
    sab_conv = float(params.get("sabatier_conversion_efficiency", 1.0))
    eta_heat = float(params.get("eta_heat_recovery", 0.80))
    co2_p = float(params.get("co2_price_eur_per_t", 50.0))
    h_cr = float(params.get("heat_credit_eur_per_kwh_th", 0.04))
    comp_kwh = float(params.get("compression_kwh_per_kwh_th", 0.01))
    enforce = bool(params.get("enforce_terminal_linepack", True))

    eta_sab = p2g._ETA_SABATIER_THERMO_MAX * sab_conv
    eta_p2sng = eta_elec * eta_sab
    co2_c = p2g._CO2_TONNES_PER_KWH_CH4_LHV * co2_p
    heat_c = p2g._EXOTHERMIC_KWH_PER_KWH_CH4_LHV * eta_heat * h_cr

    s1_ts = s1["timeseries"]
    ng_dem: list[float] = s1_ts["natgas_import_kwh_th"]
    res_rem = [
        max(0.0, curt_kw[t] * dt - float(s1_ts["curtailed_res_used_kw"][t]) * dt)
        for t in range(n)
    ]
    el_rem = [
        max(0.0, p_elec * dt - float(s1_ts["electrolyser_power_kw"][t]) * dt)
        for t in range(n)
    ]
    sab_rem = [
        max(0.0, p_sab * dt - float(s1_ts["sng_produced_kwh_lhv"][t]) / eta_sab)
        for t in range(n)
    ]

    c_obj: list[float] = []
    bounds: list[tuple[float, float]] = []
    step_ch_vars: list[list[int]] = [[] for _ in range(n)]
    step_dis_var: list[int | None] = [None] * n

    for t in range(n):
        g = gas_prices[t]
        e = elec_prices[t]
        cc = comp_kwh * e
        d_t = min(ng_dem[t], flow_cap)
        if d_t > 1e-12:
            step_dis_var[t] = len(c_obj)
            c_obj.append(-g)
            bounds.append((0.0, d_t))

        sng_cap = min(sab_rem[t] * eta_sab, el_rem[t] * eta_p2sng)
        tranches: list[tuple[float, float]] = []
        if sng_cap > 1e-12:
            if e >= 0.0:
                rc = min(res_rem[t] * eta_p2sng, sng_cap)
                gc = max(0.0, sng_cap - rc)
                if rc > 1e-12:
                    tranches.append((co2_c - heat_c + cc, rc))
                if gc > 1e-12:
                    tranches.append((e / eta_p2sng + co2_c - heat_c + cc, gc))
            else:
                tranches.append((e / eta_p2sng + co2_c - heat_c + cc, sng_cap))
        tranches.append((g + cc, flow_cap))
        tranches.sort(key=lambda item: item[0])

        rem_f = flow_cap
        for c_tr, w_tr in tranches:
            if rem_f <= 1e-12:
                break
            take = min(w_tr, rem_f)
            c_eff = max(c_tr, g) if d_t > 1e-12 else c_tr
            step_ch_vars[t].append(len(c_obj))
            c_obj.append(c_eff)
            bounds.append((0.0, take))
            rem_f -= take

    x_start = len(c_obj)
    for k in range(1, n + 1):
        c_obj.append(0.0)
        bounds.append((x0, x0) if (k == n and enforce) else (0.0, cap))

    a_eq = [[0.0] * len(c_obj) for _ in range(n)]
    b_eq = [0.0] * n
    for t in range(n):
        a_eq[t][x_start + t] = 1.0
        if t == 0:
            b_eq[t] = x0
        else:
            a_eq[t][x_start + t - 1] = -1.0
        dis_idx = step_dis_var[t]
        if dis_idx is not None:
            a_eq[t][dis_idx] = 1.0
        for vi in step_ch_vars[t]:
            a_eq[t][vi] = -1.0

    lp_res = linprog(c_obj, A_eq=a_eq, b_eq=b_eq, bounds=bounds, method="highs")
    assert lp_res.success, f"HiGHS LP failed: {lp_res.message}"
    lp_cost = float(s1["kpis"]["total_net_cost_eur"]) + float(lp_res.fun)
    return dp_cost, lp_cost


def test_linepack_3step_reproducers_match_exact_lp_optimum() -> None:
    # Reproducer 1 (pure gas arbitrage): gas_prices=[0.04, 0.05, 0.12], demand=[0, 1000, 1000]
    repro_1_capped: dict[str, Any] = {
        "elec_price_eur_per_kwh": [0.10, 0.10, 0.10],
        "gas_demand_kw_th": [0.0, 1_000.0, 1_000.0],
        "gas_price_eur_per_kwh_th": [0.04, 0.05, 0.12],
        "p_elec_max_kw": 0.0,
        "pipe_geometric_volume_m3": 5.0,
        "p_min_bar": 20.0,
        "p_max_bar": 40.0,
        "p_init_bar": 20.0,
        "compression_kwh_per_kwh_th": 0.0,
        "linepack_max_flow_kw_th": 1_000.0,
        "enforce_terminal_linepack": True,
    }
    dp_1, lp_1 = _solve_stage2_highs_lp_oracle(repro_1_capped)
    assert dp_1 == pytest.approx(90.0, abs=1e-9)
    assert abs(dp_1 - lp_1) < 1e-9

    # Unbounded flow variant with usable ~ 1013.9 kWh (even better than 90.00 EUR!)
    repro_1_free = dict(repro_1_capped)
    repro_1_free.pop("linepack_max_flow_kw_th")
    dp_1f, lp_1f = _solve_stage2_highs_lp_oracle(repro_1_free)
    assert dp_1f < 90.0
    assert abs(dp_1f - lp_1f) < 1e-9

    # Reproducer 2 (negative-EPEX P2G Sabatier -> linepack -> peak displacement)
    repro_2: dict[str, Any] = {
        "elec_price_eur_per_kwh": [-0.02, 0.20, 0.20],
        "gas_demand_kw_th": [0.0, 1_000.0, 1_000.0],
        "gas_price_eur_per_kwh_th": [0.10, 0.05, 0.12],
        "p_elec_max_kw": 5_000.0,
        "eta_elec_lhv": 0.70,
        "p_sabatier_h2_max_kw": 5_000.0,
        "co2_price_eur_per_t": 40.0,
        "heat_credit_eur_per_kwh_th": 0.04,
        "pipe_geometric_volume_m3": 5.0,
        "p_min_bar": 20.0,
        "p_max_bar": 40.0,
        "p_init_bar": 20.0,
        "compression_kwh_per_kwh_th": 0.0,
        "enforce_terminal_linepack": True,
    }
    dp_2, lp_2 = _solve_stage2_highs_lp_oracle(repro_2)
    assert abs(dp_2 - lp_2) < 1e-9


def test_linepack_highs_lp_optimality_90_randomized_trials() -> None:
    rng = random.Random(265_02)
    max_gap = 0.0
    for trial in range(90):
        n = rng.randint(4, 32)
        dt = rng.choice((0.25, 0.5, 1.0))
        p_min = rng.uniform(10.0, 30.0)
        p_max = p_min + rng.uniform(5.0, 35.0)
        comp = 0.0 if trial < 45 else rng.uniform(0.0, 0.025)
        params: dict[str, Any] = {
            "elec_price_eur_per_kwh": [rng.uniform(-0.08, 0.22) for _ in range(n)],
            "gas_demand_kw_th": [
                0.0 if rng.random() < 0.15 else rng.uniform(200.0, 15_000.0)
                for _ in range(n)
            ],
            "gas_price_eur_per_kwh_th": [rng.uniform(0.02, 0.14) for _ in range(n)],
            "curtailed_res_kw": [
                0.0 if rng.random() < 0.4 else rng.uniform(0.0, 8_000.0)
                for _ in range(n)
            ],
            "dt_hours": dt,
            "grid_spec": rng.choice(("H_gas", "L_gas")),
            "reference_condition": rng.choice(("25_0", "15_15")),
            "h2_max_vol_fraction": rng.uniform(0.0, 0.20),
            "p_elec_max_kw": rng.uniform(0.0, 20_000.0),
            "eta_elec_lhv": rng.uniform(0.50, 0.85),
            "p_sabatier_h2_max_kw": rng.uniform(0.0, 15_000.0),
            "sabatier_conversion_efficiency": rng.uniform(0.80, 1.0),
            "eta_heat_recovery": rng.uniform(0.0, 0.95),
            "co2_price_eur_per_t": rng.uniform(0.0, 150.0),
            "heat_credit_eur_per_kwh_th": rng.uniform(0.0, 0.08),
            "pipe_geometric_volume_m3": rng.uniform(50.0, 3_000.0),
            "p_min_bar": p_min,
            "p_max_bar": p_max,
            "p_init_bar": rng.uniform(p_min, p_max),
            "compression_kwh_per_kwh_th": comp,
            "linepack_max_flow_kw_th": (
                None if rng.random() < 0.5 else rng.uniform(100.0, 20_000.0)
            ),
            "enforce_terminal_linepack": rng.choice((True, False)),
        }
        dp_cost, lp_cost = _solve_stage2_highs_lp_oracle(params)
        # DP must never exceed the convex Stage-2 LP optimum; for comp == 0 exact equality holds
        gap = dp_cost - lp_cost
        assert gap < 1e-8, f"Trial {trial}: DP exceeded HiGHS LP by {gap:.3e} EUR"
        if comp == 0.0:
            assert abs(gap) < 1e-8, f"Trial {trial}: |DP - LP| = {abs(gap):.3e} EUR"
        if gap > max_gap:
            max_gap = gap
    assert max_gap < 1e-8


# ---------------------------------------------------------------------------
# 6. 220 randomized fuzz trials (strict cost dominance, compliance, conservation)
# ---------------------------------------------------------------------------
def test_randomized_fuzz_220_trials() -> None:
    rng = random.Random(265)
    for trial in range(220):
        n = rng.randint(4, 48)
        dt = rng.choice((0.25, 0.5, 1.0))
        grid_spec = rng.choice(("H_gas", "L_gas"))
        ref_cond = rng.choice(("25_0", "15_15"))
        h2_cap = rng.uniform(0.0, 0.20)
        enforce_term = rng.choice((True, False))

        elec_prices = [rng.uniform(-0.08, 0.22) for _ in range(n)]
        gas_prices = [rng.uniform(0.02, 0.14) for _ in range(n)]
        gas_demand = [
            0.0 if rng.random() < 0.12 else rng.uniform(200.0, 15_000.0)
            for _ in range(n)
        ]
        curt_res = [
            0.0 if rng.random() < 0.4 else rng.uniform(0.0, 8_000.0) for _ in range(n)
        ]

        p_min = rng.uniform(10.0, 30.0)
        p_max = p_min + rng.uniform(0.0, 35.0)
        p_init = rng.uniform(p_min, p_max)
        v_geom = 0.0 if rng.random() < 0.15 else rng.uniform(50.0, 3_000.0)

        p_elec_max = rng.uniform(0.0, 20_000.0)
        p_sab_max = 0.0 if rng.random() < 0.15 else rng.uniform(0.0, 15_000.0)
        lp_flow_max = None if rng.random() < 0.5 else rng.uniform(100.0, 20_000.0)

        res = calculate_power_to_gas_blending(
            {
                "elec_price_eur_per_kwh": elec_prices,
                "gas_demand_kw_th": gas_demand,
                "gas_price_eur_per_kwh_th": gas_prices,
                "curtailed_res_kw": curt_res,
                "dt_hours": dt,
                "grid_spec": grid_spec,
                "reference_condition": ref_cond,
                "h2_max_vol_fraction": h2_cap,
                "p_elec_max_kw": p_elec_max,
                "eta_elec_lhv": rng.uniform(0.50, 0.85),
                "p_sabatier_h2_max_kw": p_sab_max,
                "sabatier_conversion_efficiency": rng.uniform(0.80, 1.0),
                "eta_heat_recovery": rng.uniform(0.0, 0.95),
                "co2_price_eur_per_t": rng.uniform(0.0, 150.0),
                "heat_credit_eur_per_kwh_th": rng.uniform(0.0, 0.08),
                "pipe_geometric_volume_m3": v_geom,
                "p_min_bar": p_min,
                "p_max_bar": p_max,
                "p_init_bar": p_init,
                "compression_kwh_per_kwh_th": rng.uniform(0.0, 0.03),
                "linepack_max_flow_kw_th": lp_flow_max,
                "enforce_terminal_linepack": enforce_term,
            }
        )
        kpis = res["kpis"]
        ts = res["timeseries"]
        meta = res["metadata"]

        # 1. Strict cost dominance vs gas-only baseline
        assert (
            kpis["total_net_cost_eur"] <= kpis["baseline_gas_only_cost_eur"] + 1e-6
        ), f"Trial {trial}: cost dominance failed"
        # 2. 100% Wobbe, H2 vol%, and pipeline pressure compliance
        assert kpis["all_constraints_compliant"] is True, (
            f"Trial {trial}: constraint violated"
        )
        assert kpis["max_h2_vol_fraction_observed"] <= h2_cap + 1e-6
        assert kpis["min_wobbe_superior_mj_nm3"] >= meta["wobbe_min_mj_nm3"] - 1e-6
        assert kpis["max_wobbe_superior_mj_nm3"] <= meta["wobbe_max_mj_nm3"] + 1e-6
        assert kpis["min_pressure_bar"] >= p_min - 1e-6
        assert kpis["max_pressure_bar"] <= p_max + 1e-6
        # 3. Exact conservation balances
        assert abs(kpis["gas_energy_balance_error_kwh"]) <= 1e-6
        assert abs(kpis["linepack_balance_error_kwh"]) <= 1e-6
        assert abs(kpis["sabatier_mass_balance_error_kg"]) <= 1e-6
        assert abs(kpis["electrolyser_energy_balance_error_kwh"]) <= 1e-6
        if enforce_term:
            assert abs(kpis["linepack_delta_kwh"]) <= 1e-6
        # 4. No simultaneous linepack charge/discharge & hardware caps respected
        for t in range(n):
            assert (
                ts["linepack_charge_kwh"][t] * ts["linepack_discharge_kwh"][t] <= 1e-9
            )
            assert ts["electrolyser_power_kw"][t] <= p_elec_max + 1e-6
            if lp_flow_max is not None:
                assert ts["linepack_charge_kwh"][t] <= lp_flow_max * dt + 1e-6
                assert ts["linepack_discharge_kwh"][t] <= lp_flow_max * dt + 1e-6


# ---------------------------------------------------------------------------
# 7. Full-year 8,760h & 35,040-step (100 MW electrolyser) zero-drift verification
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(("n_steps", "dt_hours"), [(8_760, 1.0), (35_040, 0.25)])
def test_full_year_scale_100mw_zero_drift(n_steps: int, dt_hours: float) -> None:
    # Deterministic seasonal + diurnal industrial cluster profile at 100 MW scale
    elec_prices = [
        0.045
        + 0.055 * math.sin(2.0 * math.pi * (i * dt_hours) / 24.0)
        - 0.03 * math.cos(2.0 * math.pi * (i * dt_hours) / 8_760.0)
        for i in range(n_steps)
    ]
    gas_demand = [
        60_000.0 + 30_000.0 * math.cos(2.0 * math.pi * (i * dt_hours) / 8_760.0)
        for i in range(n_steps)
    ]
    gas_prices = [
        0.055 + 0.02 * math.cos(2.0 * math.pi * (i * dt_hours) / 8_760.0)
        for i in range(n_steps)
    ]
    curt_res = [
        max(0.0, 25_000.0 * math.sin(2.0 * math.pi * (i * dt_hours) / 24.0 - 1.2))
        for i in range(n_steps)
    ]

    res = calculate_power_to_gas_blending(
        {
            "elec_price_eur_per_kwh": elec_prices,
            "gas_demand_kw_th": gas_demand,
            "gas_price_eur_per_kwh_th": gas_prices,
            "curtailed_res_kw": curt_res,
            "dt_hours": dt_hours,
            "grid_spec": "H_gas",
            "p_elec_max_kw": 100_000.0,  # 100 MW electrolyser
            "eta_elec_lhv": 0.68,
            "p_sabatier_h2_max_kw": 60_000.0,
            "pipe_diameter_m": 0.8,
            "pipe_length_m": 25_000.0,
            "p_min_bar": 25.0,
            "p_max_bar": 55.0,
            "p_init_bar": 40.0,
            "compression_kwh_per_kwh_th": 0.01,
            "enforce_terminal_linepack": True,
        }
    )
    kpis = res["kpis"]
    assert res["metadata"]["n_steps"] == n_steps
    assert len(res["timeseries"]["wobbe_superior_mj_nm3"]) == n_steps
    assert kpis["all_constraints_compliant"] is True
    assert kpis["total_net_cost_eur"] < kpis["baseline_gas_only_cost_eur"]
    assert kpis["total_h2_direct_kwh_lhv"] > 0.0
    assert kpis["total_sng_kwh_lhv"] > 0.0
    assert kpis["total_linepack_charged_kwh"] > 0.0
    assert abs(kpis["linepack_delta_kwh"]) <= 1e-6
    assert abs(kpis["gas_energy_balance_error_kwh"]) <= 1e-5
    assert abs(kpis["linepack_balance_error_kwh"]) <= 1e-6
    assert abs(kpis["sabatier_mass_balance_error_kg"]) <= 1e-6
    assert abs(kpis["electrolyser_energy_balance_error_kwh"]) <= 1e-5


# ---------------------------------------------------------------------------
# 8. Caller immutability
# ---------------------------------------------------------------------------
def test_caller_immutability_all_public_functions() -> None:
    p_iso: dict[str, Any] = {"composition": {"CH4": 0.90, "C2H6": 0.10}}
    p_iso_snap = copy.deepcopy(p_iso)
    compute_iso6976_gas_properties(p_iso)
    assert p_iso == p_iso_snap

    p_blend: dict[str, Any] = {"base_composition": {"CH4": 0.90, "N2": 0.10}}
    p_blend_snap = copy.deepcopy(p_blend)
    solve_max_h2_blend_fraction(p_blend)
    assert p_blend == p_blend_snap

    p_sab: dict[str, Any] = {"h2_input_kwh_lhv": 500.0}
    p_sab_snap = copy.deepcopy(p_sab)
    evaluate_sabatier_conversion(p_sab)
    assert p_sab == p_sab_snap

    p_disp: dict[str, Any] = {
        "elec_price_eur_per_kwh": [-0.01, 0.08, 0.02],
        "gas_demand_kw_th": [2_000.0, 5_000.0, 3_000.0],
        "gas_price_eur_per_kwh_th": [0.05, 0.08, 0.06],
        "curtailed_res_kw": [1_000.0, 0.0, 500.0],
        "base_composition": {"CH4": 0.92, "C2H6": 0.05, "N2": 0.03},
        "p_elec_max_kw": 4_000.0,
        "p_sabatier_h2_max_kw": 2_000.0,
        "pipe_geometric_volume_m3": 500.0,
    }
    p_disp_snap = copy.deepcopy(p_disp)
    calculate_power_to_gas_blending(p_disp)
    assert p_disp == p_disp_snap


# ---------------------------------------------------------------------------
# 9. Exhaustive input validation (NaN, ±Inf, bool, molar simplex, bounds)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("bad_num", [math.nan, math.inf, -math.inf, True, False, "1.0"])
def test_validation_rejects_nan_inf_bool_and_non_numeric(bad_num: Any) -> None:
    with pytest.raises(ValueError):
        compute_iso6976_gas_properties({"composition": {"CH4": bad_num}})

    with pytest.raises(ValueError):
        evaluate_sabatier_conversion({"h2_input_kwh_lhv": bad_num})

    with pytest.raises(ValueError):
        calculate_power_to_gas_blending(
            {
                "elec_price_eur_per_kwh": [bad_num],
                "gas_demand_kw_th": [100.0],
                "gas_price_eur_per_kwh_th": 0.05,
            }
        )


def test_validation_simplex_and_config_errors() -> None:
    # Non-mapping params
    with pytest.raises(ValueError):
        compute_iso6976_gas_properties("bad")  # type: ignore[arg-type]

    # Missing composition
    with pytest.raises(ValueError):
        compute_iso6976_gas_properties({})
    with pytest.raises(ValueError):
        solve_max_h2_blend_fraction({})

    # Empty composition, unknown species, negative fraction, sum != 1
    for bad_comp in (
        {},
        {"CH4": 0.9, "O2": 0.1},
        {"CH4": 1.1, "N2": -0.1},
        {"CH4": 0.5, "N2": 0.4},
    ):
        with pytest.raises(ValueError):
            compute_iso6976_gas_properties({"composition": bad_comp})

    # Invalid reference condition, grid spec, Wobbe bounds, and H2 cap > 0.20
    with pytest.raises(ValueError):
        compute_iso6976_gas_properties(
            {"composition": {"CH4": 1.0}, "reference_condition": "20_20"}
        )
    with pytest.raises(ValueError):
        compute_iso6976_gas_properties(
            {"composition": {"CH4": 1.0}, "grid_spec": "X_gas"}
        )
    with pytest.raises(ValueError):
        compute_iso6976_gas_properties(
            {"composition": {"CH4": 1.0}, "grid_spec": "custom"}
        )
    with pytest.raises(ValueError):
        compute_iso6976_gas_properties(
            {
                "composition": {"CH4": 1.0},
                "grid_spec": "custom",
                "wobbe_min_mj_nm3": 50.0,
                "wobbe_max_mj_nm3": 45.0,
            }
        )
    with pytest.raises(ValueError):
        compute_iso6976_gas_properties(
            {"composition": {"CH4": 1.0}, "h2_max_vol_fraction": 0.25}
        )
    with pytest.raises(ValueError):
        compute_iso6976_gas_properties(
            {"composition": {"CH4": 1.0}, "h2_max_vol_fraction": -0.01}
        )

    # Sabatier mutual exclusivity and efficiency bounds
    with pytest.raises(ValueError):
        evaluate_sabatier_conversion({})
    with pytest.raises(ValueError):
        evaluate_sabatier_conversion(
            {"h2_input_kwh_lhv": 100.0, "electrolyser_input_kwh": 100.0}
        )
    with pytest.raises(ValueError):
        evaluate_sabatier_conversion({"h2_input_kwh_lhv": 100.0, "eta_elec_lhv": 0.0})
    with pytest.raises(ValueError):
        evaluate_sabatier_conversion(
            {"h2_input_kwh_lhv": 100.0, "conversion_efficiency": 1.1}
        )
    with pytest.raises(ValueError):
        evaluate_sabatier_conversion({"h2_input_kwh_lhv": -1.0})


def test_validation_dispatch_errors() -> None:
    base_valid: dict[str, Any] = {
        "elec_price_eur_per_kwh": [0.05, 0.06],
        "gas_demand_kw_th": [1_000.0, 1_000.0],
        "gas_price_eur_per_kwh_th": 0.06,
    }

    # Custom grid_spec missing base_composition
    with pytest.raises(ValueError):
        calculate_power_to_gas_blending(
            {
                **base_valid,
                "grid_spec": "custom",
                "wobbe_min_mj_nm3": 45.0,
                "wobbe_max_mj_nm3": 55.0,
            }
        )

    # Non-compliant base_composition
    with pytest.raises(ValueError):
        calculate_power_to_gas_blending({**base_valid, "base_composition": {"N2": 1.0}})

    # Zero-LHV base gas (even with custom low Wobbe? Wait: Wobbe=0 fails w_min > 0 anyway; test missing elec/gas)
    with pytest.raises(ValueError):
        calculate_power_to_gas_blending(
            {"gas_demand_kw_th": [100.0], "gas_price_eur_per_kwh_th": 0.05}
        )
    with pytest.raises(ValueError):
        calculate_power_to_gas_blending(
            {"elec_price_eur_per_kwh": [0.05], "gas_price_eur_per_kwh_th": 0.05}
        )
    with pytest.raises(ValueError):
        calculate_power_to_gas_blending(
            {
                **base_valid,
                "base_gas_flow_nm3_per_h": [100.0, 100.0],
            }
        )
    with pytest.raises(ValueError):
        calculate_power_to_gas_blending(
            {"elec_price_eur_per_kwh": [0.05], "gas_demand_kw_th": [100.0]}
        )

    # Sequence type, empty, negative demand, mismatched lengths
    with pytest.raises(ValueError):
        calculate_power_to_gas_blending({**base_valid, "elec_price_eur_per_kwh": []})
    with pytest.raises(ValueError):
        calculate_power_to_gas_blending({**base_valid, "elec_price_eur_per_kwh": "bad"})
    with pytest.raises(ValueError):
        calculate_power_to_gas_blending({**base_valid, "gas_demand_kw_th": [100.0]})
    with pytest.raises(ValueError):
        calculate_power_to_gas_blending(
            {**base_valid, "gas_demand_kw_th": [-1.0, 100.0]}
        )
    with pytest.raises(ValueError):
        calculate_power_to_gas_blending(
            {
                "elec_price_eur_per_kwh": [0.05, 0.06],
                "base_gas_flow_nm3_per_h": [100.0],
                "gas_price_eur_per_kwh_th": 0.06,
            }
        )
    with pytest.raises(ValueError):
        calculate_power_to_gas_blending(
            {**base_valid, "gas_price_eur_per_kwh_th": [0.05]}
        )
    with pytest.raises(ValueError):
        calculate_power_to_gas_blending({**base_valid, "curtailed_res_kw": [100.0]})

    # Pipeline geometry conflicts & pressure bounds & bool enforce_terminal_linepack
    with pytest.raises(ValueError):
        calculate_power_to_gas_blending(
            {
                **base_valid,
                "pipe_geometric_volume_m3": 100.0,
                "pipe_diameter_m": 0.5,
                "pipe_length_m": 100.0,
            }
        )
    with pytest.raises(ValueError):
        calculate_power_to_gas_blending({**base_valid, "pipe_diameter_m": 0.5})
    with pytest.raises(ValueError):
        calculate_power_to_gas_blending(
            {**base_valid, "p_min_bar": 40.0, "p_max_bar": 20.0}
        )
    with pytest.raises(ValueError):
        calculate_power_to_gas_blending(
            {**base_valid, "p_min_bar": 20.0, "p_max_bar": 40.0, "p_init_bar": 50.0}
        )
    with pytest.raises(ValueError):
        calculate_power_to_gas_blending({**base_valid, "enforce_terminal_linepack": 1})
    with pytest.raises(ValueError):
        calculate_power_to_gas_blending({**base_valid, "dt_hours": 0.0})
