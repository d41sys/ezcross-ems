"""Tests for ATES / Dutch WKO (BRL 6000-21 / NEN-EN 15450) seasonal storage engine."""

from __future__ import annotations

import math
import random
from typing import Any

import numpy as np
import pytest
from scipy.optimize import Bounds, LinearConstraint, milp  # type: ignore[import-untyped]

from app.services.calculations.ates_seasonal_storage import (
    aquifer_imbalance_ratio,
    carnot_lorentz_cop,
    flow_from_thermal_power_m3_per_h,
    groundwater_thermal_capacity_kw_per_m3h,
    simulate_ates_seasonal_storage,
    thermal_power_from_flow_kw,
    well_pumping_power_kw,
)


def _tol(scale: float) -> float:
    return max(1e-12, 1e-9 * abs(scale))


def _assert_all_conservation_invariants(
    params: dict[str, Any],
    result: dict[str, Any],
) -> None:
    """Assert per-step and horizon energy, thermal, electrical, & volume conservation."""
    assert result["conservation"]["all_conserved"] is True

    cfg = result["config"]
    es = result["energy_summary"]
    ab_before = result["aquifer_balance"]["before_regeneration"]
    ab_after = result["aquifer_balance"]["after_regeneration"]
    reg = result["aquifer_balance"]["regeneration"]
    bs = result["baseline_summary"]
    ts = result["timeseries"]

    n: int = cfg["n_steps"]
    dt: float = cfg["step_hours"]
    rho = float(params.get("rho_water_kg_m3", 1000.0))
    cp = float(params.get("cp_water_kj_kg_k", 4.186))
    c_vol = rho * cp / 3600.0
    dt_eff: float = cfg["delta_t_effective_k"]
    dt_nom: float = cfg["delta_t_nominal_k"]
    max_flow: float = cfg["max_well_flow_m3_per_h"]

    heating = params["heating_demand_kw"]
    cooling = params["cooling_demand_kw"]
    pv_raw = params.get("pv_kw", 0.0)
    pv = [float(pv_raw)] * n if isinstance(pv_raw, (int, float)) else list(pv_raw)

    for t in range(n):
        # Non-negativity of all physical flows and powers
        for key in (
            "hp_th_kw",
            "hp_source_kw",
            "hp_elec_kw",
            "aux_heat_th_kw",
            "aux_heat_elec_kw",
            "aux_heat_gas_kw",
            "ates_cool_th_kw",
            "aux_cool_th_kw",
            "aux_cool_elec_kw",
            "internal_heat_recovery_kw",
            "regen_heat_th_kw",
            "regen_cold_th_kw",
            "regen_elec_kw",
            "q_ext_warm_kw",
            "q_inj_warm_kw",
            "well_flow_m3_per_h",
            "well_hydraulic_pump_elec_kw",
            "free_cooling_circ_elec_kw",
            "well_pump_elec_kw",
            "total_elec_load_kw",
            "grid_import_kw",
            "grid_export_kw",
            "pv_curtailed_kw",
        ):
            assert ts[key][t] >= -1e-12, f"{key}[{t}] negative: {ts[key][t]}"

        # 1. Heating demand balance
        assert math.isclose(
            ts["hp_th_kw"][t] + ts["aux_heat_th_kw"][t],
            heating[t],
            abs_tol=_tol(heating[t]),
        )
        # 2. HP first law
        assert math.isclose(
            ts["hp_elec_kw"][t] + ts["hp_source_kw"][t],
            ts["hp_th_kw"][t],
            abs_tol=_tol(ts["hp_th_kw"][t]),
        )
        # 3. Cooling demand balance
        assert math.isclose(
            ts["ates_cool_th_kw"][t] + ts["aux_cool_th_kw"][t],
            cooling[t],
            abs_tol=_tol(cooling[t]),
        )
        # 4. Exact 6-term electrical balance
        lhs_e = ts["grid_import_kw"][t] - ts["grid_export_kw"][t] + pv[t]
        rhs_e = (
            ts["hp_elec_kw"][t]
            + ts["aux_heat_elec_kw"][t]
            + ts["aux_cool_elec_kw"][t]
            + ts["well_pump_elec_kw"][t]
            + ts["regen_elec_kw"][t]
            + ts["pv_curtailed_kw"][t]
        )
        assert math.isclose(
            lhs_e, rhs_e, abs_tol=_tol(max(abs(lhs_e), abs(rhs_e), pv[t]))
        )
        # 5. Well pump decomposition
        assert math.isclose(
            ts["well_pump_elec_kw"][t],
            ts["well_hydraulic_pump_elec_kw"][t] + ts["free_cooling_circ_elec_kw"][t],
            abs_tol=_tol(ts["well_pump_elec_kw"][t]),
        )
        # 6. Warm-header / aquifer balance & mutual exclusivity of net flow direction
        aq_lhs = (ts["hp_source_kw"][t] + ts["regen_cold_th_kw"][t]) - (
            ts["ates_cool_th_kw"][t] + ts["regen_heat_th_kw"][t]
        )
        aq_rhs = ts["q_ext_warm_kw"][t] - ts["q_inj_warm_kw"][t]
        assert math.isclose(
            aq_lhs,
            aq_rhs,
            abs_tol=_tol(
                max(
                    ts["hp_source_kw"][t] + ts["regen_cold_th_kw"][t],
                    ts["ates_cool_th_kw"][t] + ts["regen_heat_th_kw"][t],
                )
            ),
        )
        assert ts["q_ext_warm_kw"][t] == 0.0 or ts["q_inj_warm_kw"][t] == 0.0
        # 7. Flow capacity and thermal-flow relation
        assert ts["well_flow_m3_per_h"][t] <= max_flow + _tol(max_flow)
        assert math.isclose(
            ts["well_flow_m3_per_h"][t] * c_vol * dt_eff,
            ts["q_ext_warm_kw"][t] + ts["q_inj_warm_kw"][t],
            abs_tol=_tol(ts["q_ext_warm_kw"][t] + ts["q_inj_warm_kw"][t]),
        )

    # Horizon conservation (math.fsum)
    assert math.isclose(
        es["total_heating_demand_kwh_th"],
        es["hp_heat_kwh_th"] + es["aux_heat_kwh_th"],
        abs_tol=_tol(es["total_heating_demand_kwh_th"]),
    )
    assert math.isclose(
        es["hp_heat_kwh_th"],
        es["hp_elec_kwh"] + es["hp_source_kwh_th"],
        abs_tol=_tol(es["hp_heat_kwh_th"]),
    )
    assert math.isclose(
        es["total_cooling_demand_kwh_th"],
        es["ates_cool_kwh_th"] + es["aux_cool_kwh_th"],
        abs_tol=_tol(es["total_cooling_demand_kwh_th"]),
    )
    assert math.isclose(
        es["total_elec_load_kwh"],
        math.fsum(
            [
                es["hp_elec_kwh"],
                es["aux_heat_elec_kwh"],
                es["aux_cool_elec_kwh"],
                es["well_pump_elec_kwh"],
                es["regen_elec_kwh"],
            ]
        ),
        abs_tol=_tol(es["total_elec_load_kwh"]),
    )
    assert math.isclose(
        es["grid_import_kwh"] - es["grid_export_kwh"] + es["pv_total_kwh"],
        es["total_elec_load_kwh"] + es["pv_curtailed_kwh"],
        abs_tol=_tol(max(es["total_elec_load_kwh"], es["pv_total_kwh"])),
    )

    # Aquifer horizon conservation & warm/cold symmetry
    assert ab_before["q_ext_cold_kwh_th"] == ab_before["q_inj_warm_kwh_th"]
    assert ab_before["q_inj_cold_kwh_th"] == ab_before["q_ext_warm_kwh_th"]
    assert ab_after["q_ext_cold_kwh_th"] == ab_after["q_inj_warm_kwh_th"]
    assert ab_after["q_inj_cold_kwh_th"] == ab_after["q_ext_warm_kwh_th"]
    assert math.isclose(
        ab_after["q_ext_warm_kwh_th"] - ab_after["q_inj_warm_kwh_th"],
        (es["hp_source_kwh_th"] + reg["cold_recharge_kwh_th"])
        - (es["ates_cool_kwh_th"] + reg["warm_recharge_kwh_th"]),
        abs_tol=_tol(
            es["hp_source_kwh_th"] + es["ates_cool_kwh_th"] + reg["delivered_kwh_th"]
        ),
    )
    assert math.isclose(
        ab_after["total_well_volume_m3"] * c_vol * dt_eff,
        ab_after["q_ext_warm_kwh_th"] + ab_after["q_inj_warm_kwh_th"],
        abs_tol=_tol(ab_after["total_turnover_kwh_th"]),
    )
    assert math.isclose(
        ab_after["total_well_volume_m3"] * c_vol * dt_nom,
        ab_after["total_turnover_kwh_th"] + ab_after["aquifer_thermal_loss_kwh_th"],
        abs_tol=_tol(ab_after["gross_aquifer_thermal_kwh_th"]),
    )
    assert math.isclose(
        ab_after["total_well_volume_m3"],
        math.fsum(v * dt for v in ts["well_flow_m3_per_h"]),
        abs_tol=_tol(ab_after["total_well_volume_m3"]),
    )

    # Baseline conservation
    assert math.isclose(
        bs["hp_heat_kwh_th"] + bs["aux_heat_kwh_th"],
        es["total_heating_demand_kwh_th"],
        abs_tol=_tol(es["total_heating_demand_kwh_th"]),
    )
    assert math.isclose(
        bs["grid_import_kwh"] - bs["grid_export_kwh"] + es["pv_total_kwh"],
        bs["total_elec_load_kwh"] + bs["pv_curtailed_kwh"],
        abs_tol=_tol(max(bs["total_elec_load_kwh"], es["pv_total_kwh"])),
    )


# ---------------------------------------------------------------------------
# 1. Pure physics helpers
# ---------------------------------------------------------------------------


def test_doublet_heat_to_flow_conversion_and_roundtrip() -> None:
    c_vol = groundwater_thermal_capacity_kw_per_m3h(1000.0, 4.186)
    assert math.isclose(c_vol, 4186.0 / 3600.0, rel_tol=1e-12)

    q_kw = thermal_power_from_flow_kw(100.0, 8.0)
    assert math.isclose(q_kw, 100.0 * (4186.0 / 3600.0) * 8.0, rel_tol=1e-12)

    flow_back = flow_from_thermal_power_m3_per_h(q_kw, 8.0)
    assert math.isclose(flow_back, 100.0, rel_tol=1e-12)
    assert thermal_power_from_flow_kw(0.0, 8.0) == 0.0
    assert flow_from_thermal_power_m3_per_h(0.0, 8.0) == 0.0


def test_well_pumping_power_exact_hydraulics() -> None:
    p_kw = well_pumping_power_kw(
        flow_m3_per_h=100.0,
        well_pump_head_m=30.0,
        eta_well_pump=0.70,
        rho_water_kg_m3=1000.0,
    )
    expected = 1000.0 * 9.80665 * (100.0 / 3600.0) * 30.0 / (0.70 * 1000.0)
    assert math.isclose(p_kw, expected, rel_tol=1e-12)
    assert well_pumping_power_kw(0.0, 30.0, 0.70) == 0.0
    assert well_pumping_power_kw(100.0, 0.0, 0.70) == 0.0


def test_carnot_lorentz_cop_bounds_and_ates_vs_air_source() -> None:
    # ATES warm well 16 C - 2 K HX = 14 C source -> 45 C heating supply
    cop_ates = carnot_lorentz_cop(14.0, 45.0, eta_carnot=0.50, cop_min=1.5, cop_max=7.0)
    expected_ates = 0.50 * (45.0 + 273.15) / (45.0 - 14.0)
    assert math.isclose(cop_ates, expected_ates, rel_tol=1e-12)

    # Air-source HP at -5 C ambient (source -10 C) -> 45 C supply
    cop_air = carnot_lorentz_cop(-10.0, 45.0, eta_carnot=0.45, cop_min=1.5, cop_max=5.5)
    assert cop_ates > cop_air

    # Lower clamp (extreme lift)
    assert carnot_lorentz_cop(-80.0, 90.0, 0.20, cop_min=1.5, cop_max=7.0) == 1.5
    # Upper clamp (tiny lift and zero/negative lift)
    assert carnot_lorentz_cop(44.0, 45.0, 0.50, cop_min=1.5, cop_max=7.0) == 7.0
    assert carnot_lorentz_cop(50.0, 45.0, 0.50, cop_min=1.5, cop_max=7.0) == 7.0


def test_aquifer_imbalance_ratio_cases() -> None:
    assert aquifer_imbalance_ratio(0.0, 0.0) == 0.0
    assert aquifer_imbalance_ratio(500.0, 500.0) == 0.0
    assert aquifer_imbalance_ratio(1000.0, 0.0) == 1.0
    assert aquifer_imbalance_ratio(0.0, 1000.0) == -1.0
    assert math.isclose(aquifer_imbalance_ratio(1000.0, 850.0), 0.15, rel_tol=1e-12)
    assert math.isclose(aquifer_imbalance_ratio(850.0, 1000.0), -0.15, rel_tol=1e-12)


# ---------------------------------------------------------------------------
# 2. Heating mode, auxiliary heaters, and eta_recovery physics
# ---------------------------------------------------------------------------


def test_winter_heating_water_to_water_hp_and_aux_backup() -> None:
    params: dict[str, Any] = {
        "heating_demand_kw": [200.0, 600.0],
        "cooling_demand_kw": [0.0, 0.0],
        "ambient_temp_c": [-2.0, -5.0],
        "t_warm_c": 16.0,
        "t_cold_c": 8.0,
        "hx_delta_t_c": 2.0,
        "eta_recovery": 1.0,
        "max_well_flow_m3_per_h": 100.0,
        "hp_max_th_kw": 500.0,
        "aux_heat_eta": 0.95,
        "regeneration_enabled": False,
    }
    res = simulate_ates_seasonal_storage(params)
    _assert_all_conservation_invariants(params, res)

    ts = res["timeseries"]
    cop = res["config"]["hp_cop_heating"]
    expected_cop = carnot_lorentz_cop(14.0, 45.0, 0.50, 1.5, 7.0)
    assert math.isclose(cop, expected_cop, rel_tol=1e-12)

    # Step 0: fully served by HP
    assert math.isclose(ts["hp_th_kw"][0], 200.0, rel_tol=1e-12)
    assert ts["aux_heat_th_kw"][0] == 0.0
    assert math.isclose(ts["hp_elec_kw"][0], 200.0 / cop, rel_tol=1e-12)
    assert math.isclose(ts["hp_source_kw"][0], 200.0 * (1.0 - 1.0 / cop), rel_tol=1e-12)

    # Step 1: capped by hp_max_th_kw = 500 -> 100 kW served by aux heater at eta=0.95
    assert math.isclose(ts["hp_th_kw"][1], 500.0, rel_tol=1e-12)
    assert math.isclose(ts["aux_heat_th_kw"][1], 100.0, rel_tol=1e-12)
    assert math.isclose(ts["aux_heat_elec_kw"][1], 100.0 / 0.95, rel_tol=1e-12)

    # ATES beats air-source baseline on electricity, cost, peak, and CO2
    kpis = res["kpis"]
    assert kpis["electricity_savings_kwh"] > 0.0
    assert kpis["cost_savings_eur"] > 0.0
    assert kpis["peak_elec_reduction_kw"] > 0.0
    assert kpis["co2_savings_kg"] > 0.0
    assert kpis["ates_spf_system"] > kpis["baseline_spf_system"]


def test_heating_well_flow_limit_and_gas_aux_mode() -> None:
    params: dict[str, Any] = {
        "heating_demand_kw": [400.0],
        "cooling_demand_kw": [0.0],
        "ambient_temp_c": [0.0],
        "t_warm_c": 16.0,
        "t_cold_c": 8.0,
        "eta_recovery": 1.0,
        "max_well_flow_m3_per_h": 10.0,  # ~93.02 kW_th well capacity
        "hp_max_th_kw": 500.0,
        "aux_heat_mode": "gas",
        "aux_heat_eta": 0.90,
        "gas_price_eur_per_kwh": 0.12,
        "gas_emission_factor_kg_per_kwh": 0.202,
        "regeneration_enabled": False,
    }
    res = simulate_ates_seasonal_storage(params)
    _assert_all_conservation_invariants(params, res)

    ts = res["timeseries"]
    assert math.isclose(ts["well_flow_m3_per_h"][0], 10.0, rel_tol=1e-12)
    assert ts["aux_heat_th_kw"][0] > 200.0
    assert ts["aux_heat_elec_kw"][0] == 0.0
    assert math.isclose(
        ts["aux_heat_gas_kw"][0], ts["aux_heat_th_kw"][0] / 0.90, rel_tol=1e-12
    )
    assert res["energy_summary"]["aux_heat_gas_kwh"] > 0.0
    assert res["kpis"]["ates_co2_kg"] > 0.0


def test_eta_recovery_increases_well_flow_pumping_and_subsurface_loss() -> None:
    base_params: dict[str, Any] = {
        "heating_demand_kw": [200.0, 200.0],
        "cooling_demand_kw": [0.0, 0.0],
        "ambient_temp_c": [2.0, 2.0],
        "max_well_flow_m3_per_h": 100.0,
        "regeneration_enabled": False,
    }
    res_ideal = simulate_ates_seasonal_storage({**base_params, "eta_recovery": 1.0})
    res_lossy = simulate_ates_seasonal_storage({**base_params, "eta_recovery": 0.75})

    vol_ideal = res_ideal["aquifer_balance"]["after_regeneration"][
        "total_well_volume_m3"
    ]
    vol_lossy = res_lossy["aquifer_balance"]["after_regeneration"][
        "total_well_volume_m3"
    ]
    assert math.isclose(vol_lossy, vol_ideal / 0.75, rel_tol=1e-12)
    assert (
        res_lossy["energy_summary"]["well_pump_elec_kwh"]
        > res_ideal["energy_summary"]["well_pump_elec_kwh"]
    )
    assert (
        res_ideal["aquifer_balance"]["after_regeneration"][
            "aquifer_thermal_loss_kwh_th"
        ]
        == 0.0
    )
    assert (
        res_lossy["aquifer_balance"]["after_regeneration"][
            "aquifer_thermal_loss_kwh_th"
        ]
        > 0.0
    )


# ---------------------------------------------------------------------------
# 3. Direct passive/free cooling & mechanical chiller backup
# ---------------------------------------------------------------------------


def test_direct_free_cooling_and_auxiliary_chiller_backup() -> None:
    params: dict[str, Any] = {
        "heating_demand_kw": [0.0, 0.0],
        "cooling_demand_kw": [300.0, 700.0],
        "ambient_temp_c": [28.0, 32.0],
        "t_warm_c": 16.0,
        "t_cold_c": 8.0,
        "eta_recovery": 1.0,
        "max_well_flow_m3_per_h": 100.0,
        "free_cooling_max_th_kw": 500.0,
        "free_cooling_circ_specific_elec": 0.015,
        "aux_chiller_eer": 3.5,
        "regeneration_enabled": False,
    }
    res = simulate_ates_seasonal_storage(params)
    _assert_all_conservation_invariants(params, res)

    ts = res["timeseries"]
    # Step 0: pure free cooling (no chiller!)
    assert math.isclose(ts["ates_cool_th_kw"][0], 300.0, rel_tol=1e-12)
    assert ts["aux_cool_th_kw"][0] == 0.0
    assert ts["aux_cool_elec_kw"][0] == 0.0
    assert math.isclose(ts["q_inj_warm_kw"][0], 300.0, rel_tol=1e-12)
    assert math.isclose(
        ts["free_cooling_circ_elec_kw"][0], 300.0 * 0.015, rel_tol=1e-12
    )
    expected_flow_0 = flow_from_thermal_power_m3_per_h(300.0, 8.0)
    assert math.isclose(ts["well_flow_m3_per_h"][0], expected_flow_0, rel_tol=1e-12)
    assert math.isclose(
        ts["well_hydraulic_pump_elec_kw"][0],
        well_pumping_power_kw(expected_flow_0, 30.0, 0.70),
        rel_tol=1e-12,
    )

    # Step 1: capped by free_cooling_max_th_kw = 500 -> 200 kW on mechanical chiller
    assert math.isclose(ts["ates_cool_th_kw"][1], 500.0, rel_tol=1e-12)
    assert math.isclose(ts["aux_cool_th_kw"][1], 200.0, rel_tol=1e-12)
    assert math.isclose(ts["aux_cool_elec_kw"][1], 200.0 / 3.5, rel_tol=1e-12)

    # Massive cooling SPF improvement over mechanical chiller baseline (EER=3.5)
    assert res["kpis"]["ates_spf_cooling"] > 10.0
    assert res["kpis"]["electricity_savings_kwh"] > 0.0


def test_free_cooling_zero_circulation_parasitic_power() -> None:
    params: dict[str, Any] = {
        "heating_demand_kw": [0.0],
        "cooling_demand_kw": [100.0],
        "ambient_temp_c": [25.0],
        "free_cooling_circ_specific_elec": 0.0,
        "regeneration_enabled": False,
    }
    res = simulate_ates_seasonal_storage(params)
    ts = res["timeseries"]
    assert ts["free_cooling_circ_elec_kw"][0] == 0.0
    assert ts["well_pump_elec_kw"][0] == ts["well_hydraulic_pump_elec_kw"][0]


# ---------------------------------------------------------------------------
# 4. Simultaneous heating + cooling (internal recovery & net doublet flow)
# ---------------------------------------------------------------------------


def test_simultaneous_heating_and_cooling_exact_zero_net_flow() -> None:
    cop = carnot_lorentz_cop(14.0, 45.0, 0.50, 1.5, 7.0)
    q_heat = 250.0
    q_source_exact = q_heat * (1.0 - 1.0 / cop)
    params: dict[str, Any] = {
        "heating_demand_kw": [q_heat],
        "cooling_demand_kw": [q_source_exact],
        "ambient_temp_c": [12.0],
        "t_warm_c": 16.0,
        "t_cold_c": 8.0,
        "hx_delta_t_c": 2.0,
        "regeneration_enabled": False,
    }
    res = simulate_ates_seasonal_storage(params)
    _assert_all_conservation_invariants(params, res)

    ts = res["timeseries"]
    assert math.isclose(
        ts["internal_heat_recovery_kw"][0], q_source_exact, abs_tol=1e-9
    )
    assert abs(ts["q_ext_warm_kw"][0]) <= 1e-9
    assert abs(ts["q_inj_warm_kw"][0]) <= 1e-9
    assert abs(ts["well_flow_m3_per_h"][0]) <= 1e-9
    assert abs(ts["well_hydraulic_pump_elec_kw"][0]) <= 1e-9


def test_simultaneous_loads_allow_offset_above_single_well_limit() -> None:
    # Well max thermal power at 20 m^3/h, dT=8K, eta=1.0 is ~186.04 kW_th
    # Both HP source and cooling demand exceed 186 kW individually,
    # yet their net difference fits inside the doublet flow limit!
    params: dict[str, Any] = {
        "heating_demand_kw": [300.0, 500.0, 100.0],
        "cooling_demand_kw": [250.0, 100.0, 450.0],
        "ambient_temp_c": [14.0, 8.0, 22.0],
        "t_warm_c": 16.0,
        "t_cold_c": 8.0,
        "eta_recovery": 1.0,
        "max_well_flow_m3_per_h": 20.0,
        "hp_max_th_kw": 600.0,
        "free_cooling_max_th_kw": 600.0,
        "regeneration_enabled": False,
    }
    res = simulate_ates_seasonal_storage(params)
    _assert_all_conservation_invariants(params, res)

    ts = res["timeseries"]
    # Step 0: HP source ~241.5 kW, cooling 250 kW -> net injection ~8.5 kW << 186 kW!
    assert ts["aux_heat_th_kw"][0] == 0.0
    assert ts["aux_cool_th_kw"][0] == 0.0
    assert ts["well_flow_m3_per_h"][0] < 2.0

    # Step 1: heating-saturated -> hits exact max_well_flow_m3_per_h = 20.0
    assert math.isclose(ts["well_flow_m3_per_h"][1], 20.0, rel_tol=1e-9)
    assert ts["aux_heat_th_kw"][1] > 0.0
    assert ts["aux_cool_th_kw"][1] == 0.0

    # Step 2: cooling-saturated -> hits exact max_well_flow_m3_per_h = 20.0
    assert math.isclose(ts["well_flow_m3_per_h"][2], 20.0, rel_tol=1e-9)
    assert ts["aux_heat_th_kw"][2] == 0.0
    assert ts["aux_cool_th_kw"][2] > 0.0


# ---------------------------------------------------------------------------
# 5. Statutory BRL 6000-21 imbalance compliance & least-cost regeneration
# ---------------------------------------------------------------------------


def test_warm_regeneration_restores_compliance_in_cheapest_warm_hours() -> None:
    # Steps 0..1: cold winter heating (200 kW each) -> warm well extraction
    # Steps 2..5: warm summer idle hours with distinct electricity prices
    # Step 6: mild 15 C hour (below regen_min_warm_ambient_c=18 C) with ultra-cheap price (must NOT be used!)
    params: dict[str, Any] = {
        "heating_demand_kw": [250.0, 250.0, 0.0, 0.0, 0.0, 0.0, 0.0],
        "cooling_demand_kw": [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
        "ambient_temp_c": [0.0, 2.0, 24.0, 25.0, 22.0, 26.0, 15.0],
        "electricity_import_price_eur_per_kwh": [
            0.30,
            0.30,
            0.40,  # step 2: expensive warm
            0.05,  # step 3: cheapest warm -> used 1st
            0.12,  # step 4: 2nd cheapest warm -> used 2nd
            0.25,  # step 5: 3rd cheapest warm -> unused
            0.01,  # step 6: cheap but too cold (< 18 C) -> ineligible
        ],
        "max_imbalance_ratio": 0.15,
        "regeneration_enabled": True,
        "regen_max_th_kw": 200.0,
        "regen_min_warm_ambient_c": 18.0,
        "regen_specific_elec_kw_per_kw_th": 0.05,
        "max_well_flow_m3_per_h": 100.0,
    }
    res = simulate_ates_seasonal_storage(params)
    _assert_all_conservation_invariants(params, res)

    ab_b = res["aquifer_balance"]["before_regeneration"]
    ab_a = res["aquifer_balance"]["after_regeneration"]
    reg = res["aquifer_balance"]["regeneration"]
    ts = res["timeseries"]

    assert ab_b["is_compliant"] is False
    assert math.isclose(ab_b["imbalance_ratio"], 1.0, rel_tol=1e-12)
    assert ab_a["is_compliant"] is True
    assert abs(ab_a["imbalance_ratio"]) <= 0.15 + 1e-12
    assert math.isclose(ab_a["imbalance_ratio"], 0.15, abs_tol=1e-9)
    assert reg["mode"] == "warm_recharge"
    assert reg["restored_compliance"] is True
    assert reg["unmet_kwh_th"] == 0.0
    assert reg["eligible_steps"] == 4

    # Cheapest eligible hour (step 3) maxed out at 200 kW, 2nd cheapest (step 4) takes remainder,
    # expensive warm hours (steps 2, 5) and ineligible cold hour (step 6) stay at 0!
    assert math.isclose(ts["regen_heat_th_kw"][3], 200.0, rel_tol=1e-12)
    assert 0.0 < ts["regen_heat_th_kw"][4] < 200.0
    assert ts["regen_heat_th_kw"][2] == 0.0
    assert ts["regen_heat_th_kw"][5] == 0.0
    assert ts["regen_heat_th_kw"][6] == 0.0


def test_cold_regeneration_restores_compliance_for_cooling_dominated_aquifer() -> None:
    # Steps 0..1: summer cooling -> warm well injection (imbalance_ratio = -1.0)
    # Steps 2..5: cold winter hours (<= 6 C) with varying tariffs
    # Step 6: warm 12 C hour with ultra-cheap price -> ineligible for cold recharge!
    params: dict[str, Any] = {
        "heating_demand_kw": [0.0] * 7,
        "cooling_demand_kw": [250.0, 250.0, 0.0, 0.0, 0.0, 0.0, 0.0],
        "ambient_temp_c": [30.0, 28.0, 4.0, 1.0, 5.0, 2.0, 12.0],
        "electricity_import_price_eur_per_kwh": [
            0.25,
            0.25,
            0.35,  # step 2: expensive cold
            0.04,  # step 3: cheapest cold -> 1st
            0.30,  # step 4: expensive cold
            0.09,  # step 5: 2nd cheapest cold -> 2nd
            0.01,  # step 6: too warm (> 6 C) -> ineligible
        ],
        "max_imbalance_ratio": 0.15,
        "regeneration_enabled": True,
        "regen_max_th_kw": 250.0,
        "regen_max_cold_ambient_c": 6.0,
    }
    res = simulate_ates_seasonal_storage(params)
    _assert_all_conservation_invariants(params, res)

    ab_b = res["aquifer_balance"]["before_regeneration"]
    ab_a = res["aquifer_balance"]["after_regeneration"]
    reg = res["aquifer_balance"]["regeneration"]
    ts = res["timeseries"]

    assert ab_b["is_compliant"] is False
    assert math.isclose(ab_b["imbalance_ratio"], -1.0, rel_tol=1e-12)
    assert ab_a["is_compliant"] is True
    assert math.isclose(ab_a["imbalance_ratio"], -0.15, abs_tol=1e-9)
    assert reg["mode"] == "cold_recharge"
    assert reg["restored_compliance"] is True
    assert math.isclose(reg["delivered_kwh_th"], 500.0 * 0.85, rel_tol=1e-9)
    assert math.isclose(ts["regen_cold_th_kw"][3], 250.0, rel_tol=1e-12)
    assert math.isclose(ts["regen_cold_th_kw"][5], 175.0, rel_tol=1e-9)
    assert ts["regen_cold_th_kw"][2] == 0.0
    assert ts["regen_cold_th_kw"][4] == 0.0
    assert ts["regen_cold_th_kw"][6] == 0.0


def test_regeneration_prioritizes_negative_price_then_curtailed_pv_then_exportable_pv() -> (
    None
):
    # Step 0: winter heating (500 kW -> ~402.5 kW_th extracted -> needs ~342.1 kW_th warm regen)
    # Step 1: warm, grid import 0.25, PV 30 kW, export_limit 10 kW -> 20 kW curtailed (0.00 EUR) + 10 kW exportable (0.06 EUR)
    # Step 2: warm, negative import price -0.05 EUR (cheaper than curtailed PV!)
    # Step 3: warm, grid import 0.20 EUR, no PV
    params: dict[str, Any] = {
        "heating_demand_kw": [500.0, 0.0, 0.0, 0.0],
        "cooling_demand_kw": [0.0, 0.0, 0.0, 0.0],
        "ambient_temp_c": [0.0, 24.0, 24.0, 24.0],
        "pv_kw": [0.0, 30.0, 0.0, 0.0],
        "grid_export_limit_kw": 10.0,
        "electricity_import_price_eur_per_kwh": [0.25, 0.25, -0.05, 0.20],
        "electricity_export_price_eur_per_kwh": [0.06, 0.06, 0.06, 0.06],
        "regen_max_th_kw": 250.0,
        "regen_specific_elec_kw_per_kw_th": 0.10,
        "max_imbalance_ratio": 0.15,
        "regeneration_enabled": True,
    }
    res = simulate_ates_seasonal_storage(params)
    _assert_all_conservation_invariants(params, res)

    ts = res["timeseries"]
    assert res["aquifer_balance"]["after_regeneration"]["is_compliant"] is True
    # Step 2 (negative price -0.05) filled completely to 250 kW first!
    assert math.isclose(ts["regen_heat_th_kw"][2], 250.0, rel_tol=1e-12)
    # Remainder (~92 kW_th -> ~10.4 kW_e) absorbed into step 1's curtailed PV (free 0.00 EUR)!
    assert ts["regen_heat_th_kw"][1] > 0.0
    # Step 3 (0.20 EUR grid import) not needed at all!
    assert ts["regen_heat_th_kw"][3] == 0.0


def test_regeneration_pv_surplus_not_mispriced_under_negative_import_price_repro_a() -> (
    None
):
    # Repro A: Step 1 has 200 kW PV surplus (forgone export costs +0.06 EUR/kWh),
    # so despite import price -0.05 EUR/kWh it NEVER reaches grid import!
    # Step 2 (no PV, import -0.02 EUR/kWh) is strictly cheaper and must take all regen.
    params: dict[str, Any] = {
        "heating_demand_kw": [500.0, 0.0, 0.0],
        "cooling_demand_kw": [0.0, 0.0, 0.0],
        "ambient_temp_c": [0.0, 24.0, 24.0],
        "pv_kw": [0.0, 200.0, 0.0],
        "electricity_import_price_eur_per_kwh": [0.25, -0.05, -0.02],
        "electricity_export_price_eur_per_kwh": [0.06, 0.06, 0.06],
        "regen_max_th_kw": 500.0,
        "regen_specific_elec_kw_per_kw_th": 0.10,
        "max_imbalance_ratio": 0.15,
        "regeneration_enabled": True,
    }
    res = simulate_ates_seasonal_storage(params)
    _assert_all_conservation_invariants(params, res)

    ts = res["timeseries"]
    assert res["aquifer_balance"]["after_regeneration"]["is_compliant"] is True
    assert ts["regen_heat_th_kw"][1] == 0.0
    assert ts["regen_heat_th_kw"][2] > 300.0
    assert res["kpis"]["ates_total_cost_eur"] < 13.10


def test_regeneration_enforces_sequential_pv_tranche_order_repro_b() -> None:
    # Repro B: Step 1 has 5 kW curtailed PV (0.00 EUR) BEFORE 50 kW exportable PV (-0.08 EUR).
    # Needed regen (~34.22 kW_th -> ~3.93 kW_e < 5 kW) cannot reach the -0.08 EUR tranche,
    # so step 2 (-0.03 EUR/kWh) is strictly cheaper and must take all regen!
    params: dict[str, Any] = {
        "heating_demand_kw": [50.0, 0.0, 0.0],
        "cooling_demand_kw": [0.0, 0.0, 0.0],
        "ambient_temp_c": [0.0, 24.0, 24.0],
        "pv_kw": [0.0, 55.0, 0.0],
        "grid_export_limit_kw": 50.0,
        "electricity_import_price_eur_per_kwh": [0.25, 0.10, -0.03],
        "electricity_export_price_eur_per_kwh": [-0.08, -0.08, -0.08],
        "regen_max_th_kw": 200.0,
        "regen_specific_elec_kw_per_kw_th": 0.10,
        "max_imbalance_ratio": 0.15,
        "regeneration_enabled": True,
    }
    res = simulate_ates_seasonal_storage(params)
    _assert_all_conservation_invariants(params, res)

    ts = res["timeseries"]
    assert res["aquifer_balance"]["after_regeneration"]["is_compliant"] is True
    assert ts["regen_heat_th_kw"][1] == 0.0
    assert ts["regen_heat_th_kw"][2] > 30.0
    assert res["kpis"]["ates_total_cost_eur"] < 6.48


def test_regeneration_non_convex_swap_unlocks_deeper_negative_tranches() -> None:
    # Repro C (dip into negative export price): Step 1 has 5 kW curtailed PV (0.00 EUR,
    # ~43.5 kW_th) then 50 kW exportable PV (-0.08 EUR). With larger heating demand
    # (~171 kW_th regen needed), unlocking Step 1's -0.08 EUR tranche beats Step 2 (-0.03 EUR)!
    params_c: dict[str, Any] = {
        "heating_demand_kw": [250.0, 0.0, 0.0],
        "cooling_demand_kw": [0.0, 0.0, 0.0],
        "ambient_temp_c": [0.0, 24.0, 24.0],
        "pv_kw": [0.0, 55.0, 0.0],
        "grid_export_limit_kw": 50.0,
        "electricity_import_price_eur_per_kwh": [0.25, 0.10, -0.03],
        "electricity_export_price_eur_per_kwh": [-0.08, -0.08, -0.08],
        "regen_max_th_kw": 200.0,
        "regen_specific_elec_kw_per_kw_th": 0.10,
        "max_imbalance_ratio": 0.15,
        "regeneration_enabled": True,
    }
    res_c = simulate_ates_seasonal_storage(params_c)
    _assert_all_conservation_invariants(params_c, res_c)
    assert res_c["aquifer_balance"]["after_regeneration"]["is_compliant"] is True
    assert res_c["timeseries"]["regen_heat_th_kw"][1] > 150.0
    assert res_c["timeseries"]["regen_heat_th_kw"][2] == 0.0

    # Dip-then-rise (0.00 -> -0.08 -> +0.20): Step 1 has 3 kW curtailed (0.00),
    # 7 kW exportable (-0.08), then grid import (+0.20). Must fill Step 1 to the exact
    # end of the -0.08 tranche (~87 kW_th) and put remaining regen in Step 2 (-0.01)!
    params_e: dict[str, Any] = {
        "heating_demand_kw": [300.0, 0.0, 0.0],
        "cooling_demand_kw": [0.0, 0.0, 0.0],
        "ambient_temp_c": [0.0, 24.0, 24.0],
        "pv_kw": [0.0, 10.0, 0.0],
        "grid_export_limit_kw": 7.0,
        "electricity_import_price_eur_per_kwh": [0.25, 0.20, -0.01],
        "electricity_export_price_eur_per_kwh": [-0.08, -0.08, -0.08],
        "regen_max_th_kw": 250.0,
        "regen_specific_elec_kw_per_kw_th": 0.10,
        "max_imbalance_ratio": 0.15,
        "regeneration_enabled": True,
    }
    res_e = simulate_ates_seasonal_storage(params_e)
    _assert_all_conservation_invariants(params_e, res_e)
    assert res_e["aquifer_balance"]["after_regeneration"]["is_compliant"] is True
    # Step 1 stopped before +0.20 import tranche (exact PV surplus ~10 kW_e -> ~87 kW_th)
    assert 80.0 < res_e["timeseries"]["regen_heat_th_kw"][1] < 95.0
    assert res_e["timeseries"]["regen_heat_th_kw"][2] > 100.0
    assert res_e["timeseries"]["grid_import_kw"][1] <= 1e-9


def test_regeneration_reallocates_stranded_remainder_to_cheaper_convex_step() -> None:
    # Minimal 4-step repro: after non-convex step 3 partially evicts non-convex step 2,
    # the remaining 42.1774 kW_th on step 2 (stranded at curtailed 0.00 EUR/kWh) must
    # move to convex step 1 (-0.09 EUR/kWh), lowering cost from 24.8927 to 23.8877 EUR.
    params: dict[str, Any] = {
        "heating_demand_kw": [500.0, 0.0, 0.0, 0.0],
        "cooling_demand_kw": [0.0, 0.0, 0.0, 0.0],
        "ambient_temp_c": [0.0, 25.0, 25.0, 25.0],
        "pv_kw": [0.0, 20.0, 60.0, 15.0],
        "grid_export_limit_kw": 45.0,
        "electricity_import_price_eur_per_kwh": [0.25, -0.05, 0.30, -0.144],
        "electricity_export_price_eur_per_kwh": [0.05, -0.09, -0.145, -0.04],
        "regen_max_th_kw": 300.0,
        "regen_specific_elec_kw_per_kw_th": 0.25,
        "max_imbalance_ratio": 0.15,
        "regeneration_enabled": True,
    }
    res = simulate_ates_seasonal_storage(params)
    _assert_all_conservation_invariants(params, res)

    ts = res["timeseries"]
    assert res["aquifer_balance"]["after_regeneration"]["is_compliant"] is True
    assert math.isclose(ts["regen_heat_th_kw"][1], 42.177432, abs_tol=1e-4)
    assert ts["regen_heat_th_kw"][2] == 0.0
    assert math.isclose(ts["regen_heat_th_kw"][3], 300.0, rel_tol=1e-12)
    assert res["kpis"]["ates_total_cost_eur"] < 23.90


def test_regeneration_3_tranche_non_convex_donor_prefix_average_lookahead() -> None:
    # Minimal 3-step repro: step 1 has 3 tranches (0.00 -> -0.05 -> +0.10, filled into k=2).
    # Prefix average across k=0..1 is -0.025 > step 2's -0.04 import price, so all
    # 60.2232 kW_th must move to step 2 (4.3944 EUR vs 4.4140 EUR on step 1).
    c_vol = 1000.0 * 4.186 / 3600.0
    dt_eff = 0.85 * 8.0
    m_e = 0.20 + (1000.0 * 9.80665 * 30.0 / (3600.0 * 0.70 * 1000.0)) / (c_vol * dt_eff)
    params: dict[str, Any] = {
        "heating_demand_kw": [88.0, 0.0, 0.0],
        "cooling_demand_kw": [0.0, 0.0, 0.0],
        "ambient_temp_c": [0.0, 25.0, 25.0],
        "pv_kw": [0.0, 50.0 * m_e, 11.0 * m_e],
        "grid_export_limit_kw": 25.0 * m_e,
        "electricity_import_price_eur_per_kwh": [0.25, 0.10, -0.04],
        "electricity_export_price_eur_per_kwh": [0.05, -0.05, 0.15],
        "regen_max_th_kw": 300.0,
        "regen_specific_elec_kw_per_kw_th": 0.20,
        "max_imbalance_ratio": 0.15,
        "regeneration_enabled": True,
    }
    res = simulate_ates_seasonal_storage(params)
    _assert_all_conservation_invariants(params, res)

    ts = res["timeseries"]
    assert res["aquifer_balance"]["after_regeneration"]["is_compliant"] is True
    assert ts["regen_heat_th_kw"][1] == 0.0
    assert math.isclose(ts["regen_heat_th_kw"][2], 60.223228, abs_tol=1e-4)
    assert res["kpis"]["ates_total_cost_eur"] < 4.40


def test_randomized_negative_price_and_pv_regeneration_pairwise_optimality() -> None:
    rng = random.Random(228_999)

    def _exact_step_cost(
        *,
        x_kw: float,
        m_elec: float,
        pv_val: float,
        export_limit: float | None,
        imp_p: float,
        exp_p: float,
    ) -> float:
        p_load = x_kw * m_elec
        net = p_load - pv_val
        if net >= 0.0:
            return net * imp_p
        surplus = -net
        exp_kw = surplus if export_limit is None else min(surplus, export_limit)
        return -exp_kw * exp_p

    c_vol = 1000.0 * 4.186 / 3600.0
    dt_eff = 0.85 * 8.0
    pump_per_kw = (1000.0 * 9.80665 * 30.0 / (3600.0 * 0.70 * 1000.0)) / (
        c_vol * dt_eff
    )

    for trial in range(500):
        n_warm = rng.randint(2, 7)
        n = 1 + n_warm
        heating = [rng.uniform(30.0, 500.0)] + [0.0] * n_warm
        cooling = [0.0] * n
        ambient = [-2.0] + [25.0] * n_warm
        pv = [0.0] + [
            0.0 if rng.random() < 0.25 else rng.uniform(2.0, 90.0)
            for _ in range(n_warm)
        ]
        imp_p = [0.25] + [rng.uniform(-0.15, 0.30) for _ in range(n_warm)]
        exp_p = [0.05] + [rng.uniform(-0.15, 0.20) for _ in range(n_warm)]
        export_limit = rng.choice(
            [None, 0.0, rng.uniform(2.0, 25.0), rng.uniform(25.0, 60.0)]
        )
        regen_cap = rng.uniform(60.0, 350.0)
        regen_spec = rng.uniform(0.05, 0.25)

        params: dict[str, Any] = {
            "heating_demand_kw": heating,
            "cooling_demand_kw": cooling,
            "ambient_temp_c": ambient,
            "pv_kw": pv,
            "grid_export_limit_kw": export_limit,
            "electricity_import_price_eur_per_kwh": imp_p,
            "electricity_export_price_eur_per_kwh": exp_p,
            "regen_max_th_kw": regen_cap,
            "regen_specific_elec_kw_per_kw_th": regen_spec,
            "max_imbalance_ratio": 0.15,
            "regeneration_enabled": True,
        }
        res = simulate_ates_seasonal_storage(params)
        _assert_all_conservation_invariants(params, res)

        ts = res["timeseries"]
        alloc = [ts["regen_heat_th_kw"][t] for t in range(1, n)]
        m_elec = regen_spec + pump_per_kw
        cap_eff = min(regen_cap, res["config"]["max_ates_thermal_kw"])

        # Verify NO pairwise transfer (small, midpoint, donor/receiver breakpoints, or full)
        # between any two warm steps can strictly lower total exact electricity cost!
        for i in range(n_warm):
            if alloc[i] <= 1e-9:
                continue
            for j in range(n_warm):
                if i == j:
                    continue
                rem_j = cap_eff - alloc[j]
                if rem_j <= 1e-9:
                    continue
                max_d = min(alloc[i], rem_j)
                deltas = [max_d, 0.5 * max_d, min(max_d, 1.0)]
                for idx_bp in (i, j):
                    pv_k = pv[1 + idx_bp]
                    if pv_k > 0.0 and m_elec > 0.0:
                        curt_k = (
                            max(0.0, pv_k - export_limit)
                            if export_limit is not None
                            else 0.0
                        )
                        for target_x in (curt_k / m_elec, pv_k / m_elec):
                            if idx_bp == j and target_x > alloc[j] + 1e-9:
                                deltas.append(min(max_d, target_x - alloc[j]))
                            if idx_bp == i and target_x < alloc[i] - 1e-9:
                                deltas.append(min(max_d, alloc[i] - target_x))

                c_i_0 = _exact_step_cost(
                    x_kw=alloc[i],
                    m_elec=m_elec,
                    pv_val=pv[1 + i],
                    export_limit=export_limit,
                    imp_p=imp_p[1 + i],
                    exp_p=exp_p[1 + i],
                )
                c_j_0 = _exact_step_cost(
                    x_kw=alloc[j],
                    m_elec=m_elec,
                    pv_val=pv[1 + j],
                    export_limit=export_limit,
                    imp_p=imp_p[1 + j],
                    exp_p=exp_p[1 + j],
                )
                for d in deltas:
                    if d <= 1e-9:
                        continue
                    c_i_1 = _exact_step_cost(
                        x_kw=alloc[i] - d,
                        m_elec=m_elec,
                        pv_val=pv[1 + i],
                        export_limit=export_limit,
                        imp_p=imp_p[1 + i],
                        exp_p=exp_p[1 + i],
                    )
                    c_j_1 = _exact_step_cost(
                        x_kw=alloc[j] + d,
                        m_elec=m_elec,
                        pv_val=pv[1 + j],
                        export_limit=export_limit,
                        imp_p=imp_p[1 + j],
                        exp_p=exp_p[1 + j],
                    )
                    assert (c_i_1 + c_j_1) >= (c_i_0 + c_j_0) - 1e-6, (
                        f"trial {trial}: moving {d} from step {1 + i} to {1 + j} "
                        f"reduced cost by {(c_i_0 + c_j_0) - (c_i_1 + c_j_1):.6f} EUR"
                    )


def _exact_regen_step_cost_eur(
    *,
    x_kw: float,
    m_elec: float,
    pv_val: float,
    export_limit: float | None,
    imp_p: float,
    exp_p: float,
) -> float:
    p_load = x_kw * m_elec
    net = p_load - pv_val
    if net >= 0.0:
        return net * imp_p
    surplus = -net
    exp_kw = surplus if export_limit is None else min(surplus, export_limit)
    return -exp_kw * exp_p


def _solve_exact_regeneration_milp_cost(
    *,
    q_total_kw: float,
    cap_eff_kw: float,
    m_elec: float,
    pv_list: list[float],
    export_limit: float | None,
    imp_list: list[float],
    exp_list: list[float],
) -> float:
    """Solve the exact sequential piecewise-linear regeneration allocation via MILP."""
    n_warm = len(pv_list)
    tranches_all: list[list[tuple[float, float]]] = []
    for i in range(n_warm):
        pv_val = pv_list[i]
        curt_e = max(0.0, pv_val - export_limit) if export_limit is not None else 0.0
        exp_e = pv_val - curt_e
        w0 = min(cap_eff_kw, curt_e / m_elec) if m_elec > 0.0 else 0.0
        w1 = min(max(0.0, cap_eff_kw - w0), exp_e / m_elec) if m_elec > 0.0 else 0.0
        w2 = max(0.0, cap_eff_kw - w0 - w1)
        tr: list[tuple[float, float]] = []
        if w0 > 1e-12:
            tr.append((0.0, w0))
        if w1 > 1e-12:
            tr.append((exp_list[i], w1))
        if w2 > 1e-12:
            tr.append((imp_list[i], w2))
        tranches_all.append(tr)

    y_idx: list[list[int]] = []
    z_idx: list[list[int]] = []
    c_obj: list[float] = []
    lb: list[float] = []
    ub: list[float] = []
    integrality: list[int] = []
    for tr in tranches_all:
        yi: list[int] = []
        for p, w in tr:
            yi.append(len(c_obj))
            c_obj.append(p * m_elec)
            lb.append(0.0)
            ub.append(w)
            integrality.append(0)
        y_idx.append(yi)
    for tr in tranches_all:
        zi: list[int] = []
        for _ in range(len(tr) - 1):
            zi.append(len(c_obj))
            c_obj.append(0.0)
            lb.append(0.0)
            ub.append(1.0)
            integrality.append(1)
        z_idx.append(zi)

    n_vars = len(c_obj)
    rows: list[np.ndarray] = []
    rlb: list[float] = []
    rub: list[float] = []

    total_row = np.zeros(n_vars)
    for yi in y_idx:
        for idx in yi:
            total_row[idx] = 1.0
    rows.append(total_row)
    rlb.append(q_total_kw)
    rub.append(q_total_kw)

    for i, tr in enumerate(tranches_all):
        for k in range(len(tr) - 1):
            r_fill = np.zeros(n_vars)
            r_fill[y_idx[i][k]] = 1.0
            r_fill[z_idx[i][k]] = -tr[k][1]
            rows.append(r_fill)
            rlb.append(0.0)
            rub.append(np.inf)

            r_gate = np.zeros(n_vars)
            r_gate[y_idx[i][k + 1]] = 1.0
            r_gate[z_idx[i][k]] = -tr[k + 1][1]
            rows.append(r_gate)
            rlb.append(-np.inf)
            rub.append(0.0)

    milp_res = milp(
        c=np.array(c_obj),
        integrality=np.array(integrality),
        bounds=Bounds(lb, ub),
        constraints=LinearConstraint(np.array(rows), rlb, rub),
    )
    assert milp_res.success, milp_res.message
    base_cost = sum(
        _exact_regen_step_cost_eur(
            x_kw=0.0,
            m_elec=m_elec,
            pv_val=pv_list[i],
            export_limit=export_limit,
            imp_p=imp_list[i],
            exp_p=exp_list[i],
        )
        for i in range(n_warm)
    )
    return base_cost + float(milp_res.fun)


def test_regeneration_frontier_rebalance_continues_when_top_donor_is_cheapest_receiver() -> (
    None
):
    # Regression test reproducing Trial 37 frontier rebalance defect:
    # t=3 (pv=5, exp=+0.125, imp=-0.053) is partially filled into its -0.053 import
    # tranche, making it simultaneously the highest-priced donor (positive average
    # cost) and the cheapest receiver (-0.053). Skipping t=3 in recv_heap must NOT
    # prematurely break the sweep before t=5 (pv=5, exp=-0.136, imp=-0.002) donates
    # its -0.002 import load into t=3.
    params: dict[str, Any] = {
        "heating_demand_kw": [370.0, 0.0, 0.0, 0.0, 0.0, 0.0],
        "cooling_demand_kw": [0.0] * 6,
        "ambient_temp_c": [-2.0, 25.0, 25.0, 25.0, 25.0, 25.0],
        "pv_kw": [0.0, 0.0, 0.0, 5.0, 10.0, 5.0],
        "electricity_import_price_eur_per_kwh": [
            0.25,
            0.15,
            0.10,
            -0.053,
            -0.08,
            -0.002,
        ],
        "electricity_export_price_eur_per_kwh": [
            0.05,
            0.05,
            0.05,
            0.125,
            0.10,
            -0.136,
        ],
        "regen_max_th_kw": 100.0,
        "regen_specific_elec_kw_per_kw_th": 0.20,
        "max_imbalance_ratio": 0.15,
        "regeneration_enabled": True,
    }
    res = simulate_ates_seasonal_storage(params)
    _assert_all_conservation_invariants(params, res)

    ts = res["timeseries"]
    alloc = [ts["regen_heat_th_kw"][t] for t in range(1, 6)]
    assert res["aquifer_balance"]["after_regeneration"]["is_compliant"] is True
    # t=3 and t=4 must be fully utilized (100 kW_th); t=5 drops from 100 to ~53.21 kW_th
    assert math.isclose(ts["regen_heat_th_kw"][3], 100.0, rel_tol=1e-12)
    assert math.isclose(ts["regen_heat_th_kw"][4], 100.0, rel_tol=1e-12)
    assert math.isclose(ts["regen_heat_th_kw"][5], 53.2113, abs_tol=1e-3)
    assert res["kpis"]["ates_total_cost_eur"] < 17.33

    c_vol = 1000.0 * 4.186 / 3600.0
    dt_eff = 0.85 * 8.0
    pump_per_kw = (1000.0 * 9.80665 * 30.0 / (3600.0 * 0.70 * 1000.0)) / (
        c_vol * dt_eff
    )
    m_elec = 0.20 + pump_per_kw
    cap_eff = min(100.0, res["config"]["max_ates_thermal_kw"])
    algo_cost = sum(
        _exact_regen_step_cost_eur(
            x_kw=alloc[i],
            m_elec=m_elec,
            pv_val=params["pv_kw"][1 + i],
            export_limit=None,
            imp_p=params["electricity_import_price_eur_per_kwh"][1 + i],
            exp_p=params["electricity_export_price_eur_per_kwh"][1 + i],
        )
        for i in range(5)
    )
    opt_cost = _solve_exact_regeneration_milp_cost(
        q_total_kw=sum(alloc),
        cap_eff_kw=cap_eff,
        m_elec=m_elec,
        pv_list=params["pv_kw"][1:],
        export_limit=None,
        imp_list=params["electricity_import_price_eur_per_kwh"][1:],
        exp_list=params["electricity_export_price_eur_per_kwh"][1:],
    )
    assert algo_cost <= opt_cost + 1e-6


def test_randomized_non_convex_regeneration_zero_gap_vs_exact_milp() -> None:
    rng = random.Random(228_371)
    c_vol = 1000.0 * 4.186 / 3600.0
    dt_eff = 0.85 * 8.0
    pump_per_kw = (1000.0 * 9.80665 * 30.0 / (3600.0 * 0.70 * 1000.0)) / (
        c_vol * dt_eff
    )

    for trial in range(150):
        n_warm = rng.randint(4, 6)
        n = 1 + n_warm
        heating = [rng.uniform(180.0, 520.0)] + [0.0] * n_warm
        cooling = [0.0] * n
        ambient = [-2.0] + [25.0] * n_warm
        pv = [0.0] + [rng.choice([0.0, 5.0, 10.0, 20.0]) for _ in range(n_warm)]
        imp_p = [0.25] + [round(rng.uniform(-0.15, 0.20), 3) for _ in range(n_warm)]
        exp_p = [0.05] + [round(rng.uniform(-0.15, 0.20), 3) for _ in range(n_warm)]
        export_limit = rng.choice([None, 3.0, 10.0])
        regen_cap = rng.uniform(70.0, 160.0)
        regen_spec = rng.uniform(0.08, 0.22)

        params: dict[str, Any] = {
            "heating_demand_kw": heating,
            "cooling_demand_kw": cooling,
            "ambient_temp_c": ambient,
            "pv_kw": pv,
            "grid_export_limit_kw": export_limit,
            "electricity_import_price_eur_per_kwh": imp_p,
            "electricity_export_price_eur_per_kwh": exp_p,
            "regen_max_th_kw": regen_cap,
            "regen_specific_elec_kw_per_kw_th": regen_spec,
            "max_imbalance_ratio": 0.15,
            "regeneration_enabled": True,
        }
        res = simulate_ates_seasonal_storage(params)
        _assert_all_conservation_invariants(params, res)

        ts = res["timeseries"]
        alloc = [ts["regen_heat_th_kw"][t] for t in range(1, n)]
        q_total = sum(alloc)
        if q_total <= 1e-9:
            continue

        m_elec = regen_spec + pump_per_kw
        cap_eff = min(regen_cap, res["config"]["max_ates_thermal_kw"])
        algo_cost = sum(
            _exact_regen_step_cost_eur(
                x_kw=alloc[i],
                m_elec=m_elec,
                pv_val=pv[1 + i],
                export_limit=export_limit,
                imp_p=imp_p[1 + i],
                exp_p=exp_p[1 + i],
            )
            for i in range(n_warm)
        )
        opt_cost = _solve_exact_regeneration_milp_cost(
            q_total_kw=q_total,
            cap_eff_kw=cap_eff,
            m_elec=m_elec,
            pv_list=pv[1:],
            export_limit=export_limit,
            imp_list=imp_p[1:],
            exp_list=exp_p[1:],
        )
        assert algo_cost <= opt_cost + 1e-5, (
            f"trial {trial}: suboptimality gap vs exact MILP = "
            f"{algo_cost - opt_cost:.6f} EUR"
        )

        # Also verify no greedy pairwise transfer can strictly reduce cost
        for i in range(n_warm):
            if alloc[i] <= 1e-9:
                continue
            for j in range(n_warm):
                if i == j:
                    continue
                rem_j = cap_eff - alloc[j]
                if rem_j <= 1e-9:
                    continue
                max_d = min(alloc[i], rem_j)
                c0 = _exact_regen_step_cost_eur(
                    x_kw=alloc[i],
                    m_elec=m_elec,
                    pv_val=pv[1 + i],
                    export_limit=export_limit,
                    imp_p=imp_p[1 + i],
                    exp_p=exp_p[1 + i],
                ) + _exact_regen_step_cost_eur(
                    x_kw=alloc[j],
                    m_elec=m_elec,
                    pv_val=pv[1 + j],
                    export_limit=export_limit,
                    imp_p=imp_p[1 + j],
                    exp_p=exp_p[1 + j],
                )
                for d in (max_d, 0.5 * max_d, min(max_d, 1.0)):
                    c1 = _exact_regen_step_cost_eur(
                        x_kw=alloc[i] - d,
                        m_elec=m_elec,
                        pv_val=pv[1 + i],
                        export_limit=export_limit,
                        imp_p=imp_p[1 + i],
                        exp_p=exp_p[1 + i],
                    ) + _exact_regen_step_cost_eur(
                        x_kw=alloc[j] + d,
                        m_elec=m_elec,
                        pv_val=pv[1 + j],
                        export_limit=export_limit,
                        imp_p=imp_p[1 + j],
                        exp_p=exp_p[1 + j],
                    )
                    assert c1 >= c0 - 1e-6, (
                        f"trial {trial}: greedy transfer of {d:.4f} from {1 + i} "
                        f"to {1 + j} lowered cost by {c0 - c1:.6f} EUR"
                    )


def test_regeneration_offsets_simultaneous_opposite_flow_and_hits_zero_imbalance() -> (
    None
):
    # Constant year-round heating in both cold and warm hours, target max_imbalance_ratio = 0.0
    params: dict[str, Any] = {
        "heating_demand_kw": [100.0, 100.0],
        "cooling_demand_kw": [0.0, 0.0],
        "ambient_temp_c": [2.0, 24.0],
        "max_imbalance_ratio": 0.0,
        "regeneration_enabled": True,
        "regen_max_th_kw": 300.0,
    }
    res = simulate_ates_seasonal_storage(params)
    _assert_all_conservation_invariants(params, res)

    ab_a = res["aquifer_balance"]["after_regeneration"]
    assert ab_a["is_compliant"] is True
    assert abs(ab_a["imbalance_ratio"]) <= 1e-12
    # Step 1 offsets its own extraction and injects exact amount matching step 0 extraction
    assert math.isclose(
        ab_a["q_ext_warm_kwh_th"], ab_a["q_inj_warm_kwh_th"], abs_tol=1e-9
    )


def test_regeneration_partial_when_capacity_or_eligible_hours_insufficient() -> None:
    params: dict[str, Any] = {
        "heating_demand_kw": [400.0, 400.0, 0.0],
        "cooling_demand_kw": [0.0, 0.0, 0.0],
        "ambient_temp_c": [0.0, 1.0, 25.0],
        "max_imbalance_ratio": 0.15,
        "regeneration_enabled": True,
        "regen_max_th_kw": 100.0,  # far below needed ~547 kWh_th
    }
    res = simulate_ates_seasonal_storage(params)
    _assert_all_conservation_invariants(params, res)

    reg = res["aquifer_balance"]["regeneration"]
    ab_b = res["aquifer_balance"]["before_regeneration"]
    ab_a = res["aquifer_balance"]["after_regeneration"]
    assert math.isclose(reg["delivered_kwh_th"], 100.0, rel_tol=1e-12)
    assert reg["unmet_kwh_th"] > 0.0
    assert reg["restored_compliance"] is False
    assert ab_a["is_compliant"] is False
    assert abs(ab_a["imbalance_ratio"]) < abs(ab_b["imbalance_ratio"])


def test_regeneration_disabled_and_zero_regen_capacity() -> None:
    base: dict[str, Any] = {
        "heating_demand_kw": [300.0, 0.0],
        "cooling_demand_kw": [0.0, 0.0],
        "ambient_temp_c": [0.0, 25.0],
        "max_imbalance_ratio": 0.15,
    }
    res_off = simulate_ates_seasonal_storage({**base, "regeneration_enabled": False})
    assert res_off["aquifer_balance"]["regeneration"]["mode"] == "none"
    assert res_off["aquifer_balance"]["regeneration"]["delivered_kwh_th"] == 0.0
    assert res_off["aquifer_balance"]["regeneration"]["required_kwh_th"] > 0.0
    assert res_off["aquifer_balance"]["after_regeneration"]["is_compliant"] is False

    res_zero_cap = simulate_ates_seasonal_storage(
        {**base, "regeneration_enabled": True, "regen_max_th_kw": 0.0}
    )
    assert res_zero_cap["aquifer_balance"]["regeneration"]["delivered_kwh_th"] == 0.0
    assert res_zero_cap["aquifer_balance"]["regeneration"]["active_steps"] == 0


def test_already_compliant_balanced_aquifer_skips_regeneration() -> None:
    cop = carnot_lorentz_cop(14.0, 45.0, 0.50, 1.5, 7.0)
    q_heat = 200.0
    q_cool = q_heat * (1.0 - 1.0 / cop)
    params: dict[str, Any] = {
        "heating_demand_kw": [q_heat, 0.0],
        "cooling_demand_kw": [0.0, q_cool],
        "ambient_temp_c": [2.0, 26.0],
        "regeneration_enabled": True,
    }
    res = simulate_ates_seasonal_storage(params)
    _assert_all_conservation_invariants(params, res)

    assert res["aquifer_balance"]["before_regeneration"]["is_compliant"] is True
    assert res["aquifer_balance"]["after_regeneration"]["is_compliant"] is True
    assert res["aquifer_balance"]["regeneration"]["mode"] == "none"
    assert res["aquifer_balance"]["regeneration"]["delivered_kwh_th"] == 0.0
    assert res["aquifer_balance"]["regeneration"]["restored_compliance"] is False


# ---------------------------------------------------------------------------
# 6. Edge cases, determinism, zero loads, & include_timeseries=False
# ---------------------------------------------------------------------------


def test_zero_demands_zero_flow_cop_one_and_determinism() -> None:
    zero_params: dict[str, Any] = {
        "heating_demand_kw": [0.0, 0.0, 0.0],
        "cooling_demand_kw": [0.0, 0.0, 0.0],
        "ambient_temp_c": [5.0, 15.0, 25.0],
    }
    r1 = simulate_ates_seasonal_storage(zero_params)
    r2 = simulate_ates_seasonal_storage(zero_params)
    assert r1 == r2
    _assert_all_conservation_invariants(zero_params, r1)
    assert r1["kpis"]["ates_spf_system"] == 0.0
    assert r1["kpis"]["baseline_spf_system"] == 0.0
    assert r1["aquifer_balance"]["after_regeneration"]["imbalance_ratio"] == 0.0
    assert r1["aquifer_balance"]["after_regeneration"]["is_compliant"] is True

    # Zero max_well_flow_m3_per_h routes everything to aux backup cleanly
    no_well = simulate_ates_seasonal_storage(
        {
            "heating_demand_kw": [100.0],
            "cooling_demand_kw": [80.0],
            "ambient_temp_c": [10.0],
            "max_well_flow_m3_per_h": 0.0,
            "include_timeseries": False,
        }
    )
    assert "timeseries" not in no_well
    assert no_well["conservation"]["all_conserved"] is True
    assert (
        no_well["aquifer_balance"]["after_regeneration"]["total_well_volume_m3"] == 0.0
    )

    # COP == 1.0 boundary (alpha == 0.0)
    cop1 = simulate_ates_seasonal_storage(
        {
            "heating_demand_kw": [120.0],
            "cooling_demand_kw": [0.0],
            "ambient_temp_c": [0.0],
            "hp_cop_min": 1.0,
            "hp_cop_max": 1.0,
            "regeneration_enabled": False,
        }
    )
    _assert_all_conservation_invariants(
        {
            "heating_demand_kw": [120.0],
            "cooling_demand_kw": [0.0],
            "ambient_temp_c": [0.0],
            "hp_cop_min": 1.0,
            "hp_cop_max": 1.0,
            "regeneration_enabled": False,
        },
        cop1,
    )
    assert cop1["energy_summary"]["hp_source_kwh_th"] == 0.0
    assert math.isclose(cop1["energy_summary"]["hp_elec_kwh"], 120.0, rel_tol=1e-12)


# ---------------------------------------------------------------------------
# 7. >= 150 randomized conservation & compliance fuzz trials
# ---------------------------------------------------------------------------


def test_randomized_conservation_and_compliance_fuzz_160_trials() -> None:
    rng = random.Random(228_2026)

    for trial in range(160):
        n = rng.randint(8, 96)
        dt = rng.choice([0.25, 0.5, 1.0, 2.0])
        t_cold = rng.uniform(4.0, 12.0)
        t_warm = t_cold + rng.uniform(2.0, 14.0)
        eta_rec = rng.uniform(0.55, 1.0)
        max_flow = rng.uniform(0.0, 600.0)
        head = rng.uniform(0.0, 60.0)
        eta_pump = rng.uniform(0.45, 0.92)
        hp_cap = rng.uniform(0.0, 1500.0)
        fc_cap = rng.uniform(0.0, 1500.0)
        max_imb = rng.choice([0.0, 0.05, 0.10, 0.15, 0.25, 0.50])
        regen_enabled = rng.choice([True, False])
        regen_cap = rng.uniform(0.0, 1200.0)
        aux_mode = rng.choice(["electric", "gas"])
        export_limit = rng.choice([None, 0.0, rng.uniform(10.0, 300.0)])

        heating = [
            0.0 if rng.random() < 0.25 else rng.uniform(0.0, 1200.0) for _ in range(n)
        ]
        cooling = [
            0.0 if rng.random() < 0.25 else rng.uniform(0.0, 1200.0) for _ in range(n)
        ]
        ambient = [rng.uniform(-12.0, 36.0) for _ in range(n)]
        pv = [0.0 if rng.random() < 0.4 else rng.uniform(0.0, 500.0) for _ in range(n)]
        imp_price = [rng.uniform(-0.08, 0.55) for _ in range(n)]
        exp_price = [rng.uniform(-0.02, 0.20) for _ in range(n)]
        grid_ef = [rng.uniform(0.01, 0.65) for _ in range(n)]

        params: dict[str, Any] = {
            "heating_demand_kw": heating,
            "cooling_demand_kw": cooling,
            "ambient_temp_c": ambient,
            "step_hours": dt,
            "pv_kw": pv,
            "electricity_import_price_eur_per_kwh": imp_price,
            "electricity_export_price_eur_per_kwh": exp_price,
            "grid_emission_factor_kg_per_kwh": grid_ef,
            "t_warm_c": t_warm,
            "t_cold_c": t_cold,
            "hx_delta_t_c": rng.uniform(0.0, 4.0),
            "eta_recovery": eta_rec,
            "max_well_flow_m3_per_h": max_flow,
            "well_pump_head_m": head,
            "eta_well_pump": eta_pump,
            "hp_max_th_kw": hp_cap,
            "t_heating_supply_c": rng.uniform(35.0, 65.0),
            "hp_eta_carnot": rng.uniform(0.35, 0.65),
            "free_cooling_max_th_kw": fc_cap,
            "free_cooling_circ_specific_elec": rng.uniform(0.0, 0.03),
            "aux_heat_eta": rng.uniform(0.80, 1.0),
            "aux_heat_mode": aux_mode,
            "aux_chiller_eer": rng.uniform(2.5, 5.0),
            "grid_export_limit_kw": export_limit,
            "max_imbalance_ratio": max_imb,
            "regeneration_enabled": regen_enabled,
            "regen_max_th_kw": regen_cap,
            "regen_specific_elec_kw_per_kw_th": rng.uniform(0.0, 0.12),
            "regen_min_warm_ambient_c": 18.0,
            "regen_max_cold_ambient_c": 6.0,
        }

        res = simulate_ates_seasonal_storage(params)
        _assert_all_conservation_invariants(params, res)

        ab_b = res["aquifer_balance"]["before_regeneration"]
        ab_a = res["aquifer_balance"]["after_regeneration"]
        reg = res["aquifer_balance"]["regeneration"]

        # Regeneration never worsens absolute imbalance ratio
        assert abs(ab_a["imbalance_ratio"]) <= abs(ab_b["imbalance_ratio"]) + 1e-9, (
            f"trial {trial}: regen worsened imbalance"
        )
        # If unmet regeneration energy is zero, compliance must hold
        if reg["unmet_kwh_th"] == 0.0:
            assert ab_a["is_compliant"] is True
            assert abs(ab_a["imbalance_ratio"]) <= max_imb + 1e-9


# ---------------------------------------------------------------------------
# 8. 8,760-hour & 35,040-step zero-drift 50 MW_th campus WKO runs
# ---------------------------------------------------------------------------


def _build_campus_wko_profile(n_steps: int, step_hours: float) -> dict[str, Any]:
    """Build a synthetic 50 MW_th Dutch campus (TU/e-scale) annual ATES profile."""
    heating = [0.0] * n_steps
    cooling = [0.0] * n_steps
    ambient = [0.0] * n_steps
    pv = [0.0] * n_steps
    imp_price = [0.0] * n_steps

    two_pi = 2.0 * math.pi
    for t in range(n_steps):
        hour_of_year = t * step_hours
        season = -math.cos(two_pi * hour_of_year / 8760.0)  # -1 Jan .. +1 Jul
        diurnal = -math.cos(two_pi * (hour_of_year % 24.0) / 24.0)

        t_amb = 10.5 + 10.0 * season + 4.5 * diurnal
        ambient[t] = t_amb

        # 50 MW_th peak winter campus heating, plus modest year-round DHW/process base
        q_h = max(0.0, (14.5 - t_amb) * 2600.0) + 1200.0
        heating[t] = min(50_000.0, q_h)

        # Campus cooling (labs/data-center base + summer space cooling up to 40 MW_th)
        q_c = max(0.0, (t_amb - 13.5) * 3200.0) + 2500.0
        cooling[t] = min(40_000.0, q_c)

        # 10 MWp campus solar PV
        pv[t] = max(
            0.0, 10_000.0 * max(0.0, diurnal) * (0.35 + 0.65 * (season + 1.0) / 2.0)
        )

        # Dynamic day-ahead electricity tariff (cheaper on sunny summer afternoons)
        imp_price[t] = 0.22 - 0.08 * max(0.0, diurnal) * ((season + 1.0) / 2.0)

    return {
        "heating_demand_kw": heating,
        "cooling_demand_kw": cooling,
        "ambient_temp_c": ambient,
        "step_hours": step_hours,
        "pv_kw": pv,
        "electricity_import_price_eur_per_kwh": imp_price,
        "electricity_export_price_eur_per_kwh": 0.06,
        "t_warm_c": 16.0,
        "t_cold_c": 8.0,
        "eta_recovery": 0.85,
        "max_well_flow_m3_per_h": 6_000.0,  # ~47.4 MW_th effective doublet ring
        "well_pump_head_m": 32.0,
        "eta_well_pump": 0.72,
        "hp_max_th_kw": 50_000.0,
        "free_cooling_max_th_kw": 40_000.0,
        "max_imbalance_ratio": 0.15,
        "regeneration_enabled": True,
        "regen_max_th_kw": 30_000.0,
        "regen_specific_elec_kw_per_kw_th": 0.04,
        "regen_min_warm_ambient_c": 18.0,
        "regen_max_cold_ambient_c": 6.0,
    }


def test_annual_8760h_and_35040_15min_50mw_campus_zero_drift() -> None:
    params_8760 = _build_campus_wko_profile(8_760, 1.0)
    res_8760 = simulate_ates_seasonal_storage(params_8760)
    _assert_all_conservation_invariants(params_8760, res_8760)

    assert res_8760["aquifer_balance"]["before_regeneration"]["is_compliant"] is False
    assert res_8760["aquifer_balance"]["after_regeneration"]["is_compliant"] is True
    assert res_8760["aquifer_balance"]["regeneration"]["restored_compliance"] is True
    assert res_8760["kpis"]["electricity_savings_kwh"] > 0.0
    assert res_8760["kpis"]["cost_savings_eur"] > 0.0
    assert res_8760["kpis"]["peak_elec_reduction_kw"] > 0.0
    assert res_8760["kpis"]["co2_savings_kg"] > 0.0
    assert res_8760["kpis"]["ates_spf_system"] > res_8760["kpis"]["baseline_spf_system"]

    # 35,040-step (15-min MTU) 50 MW_th campus run — ZERO wall-clock assertions!
    params_35040 = _build_campus_wko_profile(35_040, 0.25)
    res_35040 = simulate_ates_seasonal_storage(params_35040)

    assert res_35040["config"]["n_steps"] == 35_040
    assert res_35040["conservation"]["all_conserved"] is True
    assert res_35040["conservation"]["horizon_electrical_balance_error_kwh"] <= _tol(
        res_35040["energy_summary"]["total_elec_load_kwh"]
    )
    assert res_35040["conservation"]["horizon_aquifer_volume_error_kwh_th"] <= _tol(
        res_35040["aquifer_balance"]["after_regeneration"]["total_turnover_kwh_th"]
    )
    assert res_35040["aquifer_balance"]["after_regeneration"]["is_compliant"] is True

    # Annual total thermal energy matches between 1h and 15-min sampling to within 0.2%
    assert math.isclose(
        res_35040["energy_summary"]["total_thermal_delivered_kwh_th"],
        res_8760["energy_summary"]["total_thermal_delivered_kwh_th"],
        rel_tol=2e-3,
    )


# ---------------------------------------------------------------------------
# 9. Strict input validation edge cases
# ---------------------------------------------------------------------------


def _valid_minimal() -> dict[str, Any]:
    return {
        "heating_demand_kw": [100.0, 0.0],
        "cooling_demand_kw": [0.0, 80.0],
        "ambient_temp_c": [2.0, 24.0],
    }


@pytest.mark.parametrize(
    "bad_override",
    [
        {"heating_demand_kw": []},
        {"heating_demand_kw": "100"},
        {"heating_demand_kw": [100.0, float("nan")]},
        {"heating_demand_kw": [100.0, float("inf")]},
        {"heating_demand_kw": [True, 0.0]},
        {"heating_demand_kw": [-1.0, 0.0]},
        {"cooling_demand_kw": [0.0]},  # mismatched length
        {"cooling_demand_kw": [0.0, -0.1]},
        {"ambient_temp_c": [2.0]},  # mismatched length
        {"ambient_temp_c": [-280.0, 20.0]},  # below absolute zero
        {"ambient_temp_c": [2.0, float("-inf")]},
        {"pv_kw": -1.0},
        {"pv_kw": True},
        {"pv_kw": [0.0]},  # mismatched length
        {"electricity_import_price_eur_per_kwh": float("nan")},
        {"electricity_export_price_eur_per_kwh": [0.05]},  # mismatched length
        {"grid_emission_factor_kg_per_kwh": -0.1},
        {"step_hours": 0.0},
        {"step_hours": -1.0},
        {"step_hours": True},
        {"t_warm_c": 8.0, "t_cold_c": 8.0},
        {"t_warm_c": 6.0, "t_cold_c": 8.0},
        {"t_cold_c": -274.0},
        {"hx_delta_t_c": -0.5},
        {"hx_delta_t_c": 300.0},  # t_warm - hx_delta_t below absolute zero
        {"rho_water_kg_m3": 0.0},
        {"cp_water_kj_kg_k": -4.186},
        {"eta_recovery": 0.0},
        {"eta_recovery": 1.01},
        {"max_well_flow_m3_per_h": -10.0},
        {"well_pump_head_m": -1.0},
        {"eta_well_pump": 0.0},
        {"eta_well_pump": 1.2},
        {"hp_max_th_kw": -5.0},
        {"t_heating_supply_c": -275.0},
        {"hp_eta_carnot": 0.0},
        {"hp_eta_carnot": 1.5},
        {"hp_cop_min": 0.9},
        {"hp_cop_min": 5.0, "hp_cop_max": 4.0},
        {"free_cooling_max_th_kw": -1.0},
        {"free_cooling_circ_specific_elec": -0.01},
        {"aux_heat_eta": 0.0},
        {"aux_heat_eta": 1.05},
        {"aux_heat_mode": "hydrogen"},
        {"gas_price_eur_per_kwh": -0.01},
        {"gas_emission_factor_kg_per_kwh": -0.1},
        {"aux_chiller_eer": 0.0},
        {"grid_export_limit_kw": -1.0},
        {"max_imbalance_ratio": -0.01},
        {"max_imbalance_ratio": 1.0},
        {"max_imbalance_ratio": 1.5},
        {"regeneration_enabled": 1},
        {"regen_max_th_kw": -10.0},
        {"regen_specific_elec_kw_per_kw_th": -0.01},
        {"regen_min_warm_ambient_c": -280.0},
        {"regen_max_cold_ambient_c": -280.0},
        {"regen_min_warm_ambient_c": 5.0, "regen_max_cold_ambient_c": 10.0},
        {"baseline_ashp_max_th_kw": -1.0},
        {"baseline_ashp_eta_carnot": 0.0},
        {"baseline_ashp_hx_delta_t_c": -1.0},
        {"baseline_ashp_cop_min": 0.8},
        {"baseline_ashp_cop_min": 4.0, "baseline_ashp_cop_max": 3.0},
        {"baseline_chiller_eer": 0.0},
        {"include_timeseries": "yes"},
    ],
)
def test_validation_rejects_invalid_simulation_params(
    bad_override: dict[str, Any],
) -> None:
    params = _valid_minimal()
    params.update(bad_override)
    with pytest.raises(ValueError):
        simulate_ates_seasonal_storage(params)


def test_validation_rejects_non_mapping_and_missing_required_keys() -> None:
    with pytest.raises(ValueError):
        simulate_ates_seasonal_storage([])  # type: ignore[arg-type]

    for key in ("heating_demand_kw", "cooling_demand_kw", "ambient_temp_c"):
        p = _valid_minimal()
        del p[key]
        with pytest.raises(ValueError, match=key):
            simulate_ates_seasonal_storage(p)


def test_helper_validation_errors() -> None:
    with pytest.raises(ValueError):
        groundwater_thermal_capacity_kw_per_m3h(0.0, 4.186)
    with pytest.raises(ValueError):
        groundwater_thermal_capacity_kw_per_m3h(1000.0, 0.0)
    with pytest.raises(ValueError):
        thermal_power_from_flow_kw(-1.0, 8.0)
    with pytest.raises(ValueError):
        thermal_power_from_flow_kw(10.0, 0.0)
    with pytest.raises(ValueError):
        flow_from_thermal_power_m3_per_h(-1.0, 8.0)
    with pytest.raises(ValueError):
        flow_from_thermal_power_m3_per_h(10.0, 0.0)
    with pytest.raises(ValueError):
        well_pumping_power_kw(-1.0, 30.0, 0.7)
    with pytest.raises(ValueError):
        well_pumping_power_kw(10.0, -5.0, 0.7)
    with pytest.raises(ValueError):
        well_pumping_power_kw(10.0, 30.0, 0.0)
    with pytest.raises(ValueError):
        well_pumping_power_kw(10.0, 30.0, 0.7, rho_water_kg_m3=0.0)
    with pytest.raises(ValueError):
        carnot_lorentz_cop(-274.0, 45.0)
    with pytest.raises(ValueError):
        carnot_lorentz_cop(10.0, -274.0)
    with pytest.raises(ValueError):
        carnot_lorentz_cop(10.0, 45.0, eta_carnot=0.0)
    with pytest.raises(ValueError):
        carnot_lorentz_cop(10.0, 45.0, cop_min=0.5)
    with pytest.raises(ValueError):
        carnot_lorentz_cop(10.0, 45.0, cop_min=4.0, cop_max=3.0)
    with pytest.raises(ValueError):
        aquifer_imbalance_ratio(-1.0, 10.0)
    with pytest.raises(ValueError):
        aquifer_imbalance_ratio(10.0, -1.0)
    with pytest.raises(ValueError):
        aquifer_imbalance_ratio(True, 10.0)
