"""Comprehensive test suite for EN 50163 rail regenerative braking wayside ESS engine."""

from __future__ import annotations

import math
import random
from typing import Any

import pytest

from app.services.calculations.rail_regenerative_ess import (
    calculate_rail_regenerative_ess,
)


def _tol(scale: float) -> float:
    return max(1e-12, 1e-9 * abs(scale))


def _assert_all_invariants(
    params: dict[str, Any],
    res: dict[str, Any],
    *,
    check_cost_dominance: bool = True,
) -> None:
    """Verify exact physical conservation, bounds, exclusivity, and baseline dominance."""
    ts = res["timeseries"]
    kpis = res["kpis"]
    base = res["baseline_no_ess"]
    cons = res["conservation"]

    n = res["horizon_steps"]
    dt = res["step_hours"]
    eta_rect = float(params.get("eta_rectifier", 0.96))
    eta_inv = float(params.get("eta_inverter", 0.95))
    eta_c = float(params.get("eta_charge", 0.95))
    eta_d = float(params.get("eta_discharge", 0.95))
    reversible = bool(params.get("reversible_substation", False))
    cap_kwh = float(params.get("capacity_kwh", 0.0))
    soc_min = float(params.get("soc_min", 0.1))
    soc_max = float(params.get("soc_max", 0.9))
    soc_init = float(params.get("soc_init", 0.5))
    p_chg_max = float(params.get("p_charge_max_kw", 0.0))
    p_dis_max = float(params.get("p_discharge_max_kw", 0.0))
    enforce_term = bool(params.get("enforce_terminal_soc", True))
    imp_lim = params.get("substation_import_limit_kw")
    exp_lim = params.get("grid_export_limit_kw")

    scale_p = max(
        1.0,
        max(ts["traction_demand_kw"], default=0.0),
        max(ts["regen_braking_kw"], default=0.0),
        max(ts["pv_kw"], default=0.0),
        p_chg_max,
        p_dis_max,
    )
    scale_e = max(1.0, cap_kwh, scale_p * dt * n)

    # 1. Exact per-step conservation checks
    assert cons["max_braking_balance_error_kw"] <= _tol(scale_p)
    assert cons["max_dc_bus_balance_error_kw"] <= _tol(scale_p)
    assert cons["max_ac_bus_balance_error_kw"] <= _tol(scale_p)
    assert cons["ess_soc_balance_error_kwh"] <= _tol(scale_e)
    assert cons["max_charge_discharge_overlap_kw"] <= 1e-12
    assert cons["max_grid_import_export_overlap_kw"] <= 1e-12
    assert cons["max_soc_bound_violation"] <= 1e-12

    assert len(ts["ess_soc"]) == n
    assert len(ts["ess_soc_trajectory"]) == n + 1
    assert ts["ess_soc_trajectory"][0] == pytest.approx(soc_init, abs=1e-12)

    # Independent per-step recalculation of every balance equation
    delta_e_terms: list[float] = []
    for t in range(n):
        d_t = ts["traction_demand_kw"][t]
        r_t = ts["regen_braking_kw"][t]
        t2t = ts["regen_train_to_train_kw"][t]
        r_ess = ts["regen_to_ess_kw"][t]
        r_grid = ts["regen_to_grid_kw"][t]
        r_waste = ts["regen_rheostatic_waste_kw"][t]
        g_ess = ts["ess_charge_from_grid_kw"][t]
        p_chg = ts["ess_charge_total_kw"][t]
        p_dis = ts["ess_discharge_kw"][t]
        p_sb = ts["ess_standby_loss_kw"][t]
        rect_dc = ts["rectifier_dc_out_kw"][t]
        rect_ac = ts["rectifier_ac_in_kw"][t]
        net_dc = ts["net_dc_load_kw"][t]
        pv = ts["pv_kw"][t]
        pv_curt = ts["pv_curtailed_kw"][t]
        g_imp = ts["grid_import_kw"][t]
        g_exp = ts["grid_export_kw"][t]

        assert t2t >= -1e-12
        assert r_ess >= -1e-12
        assert r_grid >= -1e-12
        assert r_waste >= -1e-12
        assert g_ess >= -1e-12
        assert p_dis >= -1e-12
        assert rect_dc >= -1e-12
        assert pv_curt >= -1e-12 and pv_curt <= pv + _tol(scale_p)
        assert g_imp >= -1e-12 and g_exp >= -1e-12

        if not reversible:
            assert r_grid == 0.0

        # 4-way braking partition & net DC load identity
        assert abs((t2t + r_ess + r_grid + r_waste) - r_t) <= _tol(scale_p)
        assert abs(net_dc - (d_t - t2t)) <= _tol(scale_p)
        # DC catenary balance
        assert abs((rect_dc + p_dis) - (net_dc + g_ess)) <= _tol(scale_p)
        # Rectifier efficiency
        assert abs(rect_ac * eta_rect - rect_dc) <= _tol(scale_p)
        # AC substation bus balance
        assert abs(
            (g_imp - g_exp + pv + r_grid * eta_inv) - (rect_ac + pv_curt)
        ) <= _tol(scale_p)
        # Power & exclusivity limits
        assert abs(p_chg - (r_ess + g_ess)) <= _tol(scale_p)
        if cap_kwh > 0.0:
            assert p_chg <= p_chg_max + _tol(scale_p)
            assert p_dis <= min(p_dis_max, net_dc) + _tol(scale_p)
        assert min(p_chg, p_dis) <= 1e-12
        assert min(g_imp, g_exp) <= 1e-12

        if exp_lim is not None:
            assert g_exp <= float(exp_lim) + _tol(max(scale_p, float(exp_lim)))

        # SoC bounds
        soc_t = ts["ess_soc"][t]
        assert soc_t >= soc_min - 1e-12
        assert soc_t <= soc_max + 1e-12
        delta_e_terms.append((eta_c * p_chg - p_dis / eta_d - p_sb) * dt)

    # ESS energy conservation across full horizon via math.fsum
    e_init = cap_kwh * soc_init
    e_final = ts["ess_energy_kwh"][-1]
    assert abs((e_final - e_init) - math.fsum(delta_e_terms)) <= _tol(scale_e)

    # Terminal SoC constraint (always holds when standby_loss==0 or when ESS actively dispatches)
    standby_kw = float(params.get("standby_loss_kw", 0.0))
    ess_active = (
        kpis["ess_charge_total_kwh"] > 1e-9 or kpis["ess_discharge_total_kwh"] > 1e-9
    )
    if enforce_term and cap_kwh > 0.0 and (standby_kw == 0.0 or ess_active):
        assert kpis["ess_soc_final"] >= soc_init - 1e-11

    # Import-limit non-regression
    if imp_lim is not None:
        lim = float(imp_lim)
        assert kpis["import_limit_exceedance_kwh"] <= base[
            "import_limit_exceedance_kwh"
        ] + _tol(max(scale_p, lim) * dt * n)
        assert kpis["max_import_limit_exceedance_kw"] <= base[
            "max_import_limit_exceedance_kw"
        ] + _tol(max(scale_p, lim))

    # Baseline-delta cost dominance
    if check_cost_dominance:
        cost_scale = max(1.0, abs(base["total_cost_eur"]), abs(kpis["total_cost_eur"]))
        assert kpis["total_cost_eur"] <= base["total_cost_eur"] + _tol(cost_scale)
        assert kpis["total_cost_savings_eur"] >= -_tol(cost_scale)


# ---------------------------------------------------------------------------
# 1. EN 50163 Traction Substation & Braking Receptivity Physics
# ---------------------------------------------------------------------------


def test_unidirectional_vs_reversible_substation_without_ess() -> None:
    """Unidirectional diode rectifier wastes surplus braking; reversible exports it."""
    base_params: dict[str, Any] = {
        "traction_demand_kw": [400.0, 100.0, 0.0, 200.0],
        "regen_braking_kw": [200.0, 300.0, 500.0, 100.0],
        "receptivity_fraction": 0.5,
        "import_price_eur_per_kwh": [0.20, 0.20, 0.20, 0.20],
        "export_price_eur_per_kwh": [0.10, 0.10, 0.10, 0.10],
        "eta_rectifier": 0.96,
        "eta_inverter": 0.95,
        "grid_export_limit_kw": 300.0,
        "capacity_kwh": 0.0,
        "nominal_voltage_v": 750.0,
    }

    uni = calculate_rail_regenerative_ess(
        {**base_params, "reversible_substation": False}
    )
    rev = calculate_rail_regenerative_ess(
        {**base_params, "reversible_substation": True}
    )

    _assert_all_invariants({**base_params, "reversible_substation": False}, uni)
    _assert_all_invariants({**base_params, "reversible_substation": True}, rev)

    assert uni["nominal_voltage_v"] == 750.0
    assert uni["reversible_substation"] is False
    assert rev["reversible_substation"] is True

    # Step 0: min(400, 200)*0.5 = 100 t2t, surplus = 100
    # Step 1: min(100, 300)*0.5 = 50 t2t, surplus = 250
    # Step 2: min(0, 500)*0.5 = 0 t2t, surplus = 500
    # Step 3: min(200, 100)*0.5 = 50 t2t, surplus = 50
    assert uni["timeseries"]["regen_train_to_train_kw"] == pytest.approx(
        [100.0, 50.0, 0.0, 50.0]
    )
    # Unidirectional: all surplus (900 kWh) goes to rheostatic waste, 0 to grid
    assert uni["kpis"]["regen_to_grid_kwh"] == 0.0
    assert uni["kpis"]["regen_rheostatic_waste_kwh"] == pytest.approx(900.0)
    assert uni["kpis"]["braking_recovery_ratio_pct"] == pytest.approx(
        200.0 / 1100.0 * 100.0
    )

    # Reversible: exports surplus braking up to grid_export_limit_kw=300 AC (= 300/0.95 DC at step 2)
    assert rev["kpis"]["regen_to_grid_kwh"] > 0.0
    assert rev["timeseries"]["grid_export_kw"][2] == pytest.approx(300.0)
    assert rev["timeseries"]["regen_to_grid_kw"][2] == pytest.approx(300.0 / 0.95)
    assert rev["timeseries"]["regen_rheostatic_waste_kw"][2] == pytest.approx(
        500.0 - 300.0 / 0.95
    )
    assert (
        rev["kpis"]["braking_recovery_ratio_pct"]
        > uni["kpis"]["braking_recovery_ratio_pct"]
    )
    assert rev["kpis"]["total_cost_eur"] < uni["kpis"]["total_cost_eur"]


def test_per_step_receptivity_fraction_and_zero_regen() -> None:
    """Supports per-step receptivity_fraction and handles zero braking without division by zero."""
    params: dict[str, Any] = {
        "traction_demand_kw": [300.0, 300.0, 300.0],
        "regen_braking_kw": [200.0, 200.0, 200.0],
        "receptivity_fraction": [0.0, 0.5, 1.0],
        "import_price_eur_per_kwh": 0.25,
        "capacity_kwh": 0.0,
    }
    res = calculate_rail_regenerative_ess(params)
    _assert_all_invariants(params, res)
    assert res["timeseries"]["regen_train_to_train_kw"] == pytest.approx(
        [0.0, 100.0, 200.0]
    )
    assert res["timeseries"]["surplus_regen_kw"] == pytest.approx([200.0, 100.0, 0.0])

    # Zero braking edge case
    zero_params: dict[str, Any] = {
        "traction_demand_kw": [100.0, 200.0],
        "regen_braking_kw": [0.0, 0.0],
        "import_price_eur_per_kwh": 0.20,
        "capacity_kwh": 100.0,
        "p_charge_max_kw": 50.0,
        "p_discharge_max_kw": 50.0,
    }
    zres = calculate_rail_regenerative_ess(zero_params)
    _assert_all_invariants(zero_params, zres)
    assert zres["kpis"]["total_regen_braking_kwh"] == 0.0
    assert zres["kpis"]["braking_recovery_ratio_pct"] == 0.0
    assert zres["kpis"]["rheostatic_waste_avoided_mwh"] == 0.0


# ---------------------------------------------------------------------------
# 2. Wayside ESS Braking Capture, Peak Shaving & Arbitrage
# ---------------------------------------------------------------------------


def test_wayside_ess_captures_braking_and_reduces_waste_and_co2() -> None:
    """Wayside ESS on unidirectional substation captures braking energy and offsets later traction."""
    params: dict[str, Any] = {
        "traction_demand_kw": [0.0, 500.0, 0.0, 500.0, 0.0, 500.0],
        "regen_braking_kw": [400.0, 0.0, 400.0, 0.0, 400.0, 0.0],
        "receptivity_fraction": 0.0,
        "import_price_eur_per_kwh": 0.22,
        "reversible_substation": False,
        "capacity_kwh": 1000.0,
        "p_charge_max_kw": 500.0,
        "p_discharge_max_kw": 500.0,
        "eta_charge": 0.95,
        "eta_discharge": 0.95,
        "soc_min": 0.1,
        "soc_max": 0.9,
        "soc_init": 0.5,
        "enforce_terminal_soc": True,
        "emission_factor_kg_per_kwh": 0.4,
    }
    res = calculate_rail_regenerative_ess(params)
    _assert_all_invariants(params, res)

    kpis = res["kpis"]
    # All 1200 kWh of braking is captured (400 kW * 3 steps <= 800 kWh usable)
    assert kpis["regen_to_ess_kwh"] == pytest.approx(1200.0, rel=1e-6)
    assert kpis["regen_rheostatic_waste_kwh"] == pytest.approx(0.0, abs=1e-9)
    assert kpis["braking_recovery_ratio_pct"] == pytest.approx(100.0, rel=1e-6)
    assert kpis["rheostatic_waste_avoided_mwh"] == pytest.approx(1.2, rel=1e-6)
    assert kpis["total_cost_savings_eur"] > 200.0
    assert kpis["co2_avoided_kg"] > 400.0
    assert kpis["ess_soc_final"] >= 0.5 - 1e-11


def test_reversible_substation_export_vs_ess_arbitrage_tradeoff() -> None:
    """Reversible substation exports directly when export price beats stored future value, and stores when vice versa."""
    # High export price now (0.35), low import price later (0.10): exporting directly dominates ESS
    high_exp_params: dict[str, Any] = {
        "traction_demand_kw": [0.0, 200.0],
        "regen_braking_kw": [200.0, 0.0],
        "receptivity_fraction": 0.0,
        "import_price_eur_per_kwh": [0.35, 0.10],
        "export_price_eur_per_kwh": [0.35, 0.10],
        "reversible_substation": True,
        "eta_rectifier": 0.95,
        "eta_inverter": 0.95,
        "capacity_kwh": 500.0,
        "p_charge_max_kw": 200.0,
        "p_discharge_max_kw": 200.0,
        "eta_charge": 0.90,
        "eta_discharge": 0.90,
        "enforce_terminal_soc": True,
    }
    res_high_exp = calculate_rail_regenerative_ess(high_exp_params)
    _assert_all_invariants(high_exp_params, res_high_exp)
    assert res_high_exp["kpis"]["regen_to_ess_kwh"] == pytest.approx(0.0, abs=1e-9)
    assert res_high_exp["kpis"]["regen_to_grid_kwh"] == pytest.approx(200.0, rel=1e-6)

    # Low export price now (0.04), high import price later (0.45): storing in ESS dominates export
    low_exp_params = {
        **high_exp_params,
        "import_price_eur_per_kwh": [0.04, 0.45],
        "export_price_eur_per_kwh": [0.04, 0.45],
    }
    res_low_exp = calculate_rail_regenerative_ess(low_exp_params)
    _assert_all_invariants(low_exp_params, res_low_exp)
    assert res_low_exp["kpis"]["regen_to_ess_kwh"] == pytest.approx(200.0, rel=1e-6)
    assert res_low_exp["kpis"]["total_cost_savings_eur"] > 50.0


def test_peak_demand_charge_shaving_with_flat_prices() -> None:
    """Shaves substation peak demand charges even under flat energy prices and zero braking."""
    # Single spike in each of 2 billing periods
    demand = [200.0] * 10 + [1000.0, 1000.0] + [200.0] * 12
    params: dict[str, Any] = {
        "traction_demand_kw": demand * 2,
        "regen_braking_kw": [0.0] * 48,
        "import_price_eur_per_kwh": 0.15,
        "demand_charge_eur_per_kw": 20.0,
        "billing_period_steps": 24,
        "capacity_kwh": 2000.0,
        "p_charge_max_kw": 600.0,
        "p_discharge_max_kw": 600.0,
        "eta_charge": 0.95,
        "eta_discharge": 0.95,
        "soc_min": 0.1,
        "soc_max": 0.9,
        "soc_init": 0.5,
        "enforce_terminal_soc": True,
    }
    res = calculate_rail_regenerative_ess(params)
    _assert_all_invariants(params, res)

    kpis = res["kpis"]
    assert kpis["substation_peak_shaved_kw"] > 400.0
    assert kpis["demand_charge_savings_eur"] > 15_000.0
    assert kpis["total_cost_savings_eur"] > 15_000.0
    assert kpis["ess_soc_final"] >= 0.5 - 1e-11


def test_tight_substation_import_limit_shaves_overload() -> None:
    """Wayside ESS eliminates substation feeder overload when baseline exceeds substation_import_limit_kw."""
    demand = [300.0] * 6 + [1200.0, 1200.0] + [300.0] * 6
    regen = [250.0] * 6 + [0.0, 0.0] + [250.0] * 6
    params: dict[str, Any] = {
        "traction_demand_kw": demand,
        "regen_braking_kw": regen,
        "receptivity_fraction": 0.2,
        "import_price_eur_per_kwh": 0.20,
        "substation_import_limit_kw": 700.0,
        "capacity_kwh": 2000.0,
        "p_charge_max_kw": 600.0,
        "p_discharge_max_kw": 700.0,
        "soc_min": 0.1,
        "soc_max": 0.9,
        "soc_init": 0.5,
        "enforce_terminal_soc": True,
    }
    res = calculate_rail_regenerative_ess(params)
    _assert_all_invariants(params, res)

    assert res["baseline_no_ess"]["import_limit_exceedance_kwh"] > 0.0
    assert res["kpis"]["import_limit_exceedance_kwh"] == pytest.approx(0.0, abs=1e-9)
    assert res["kpis"]["peak_grid_import_kw"] <= 700.0 + 1e-6


def test_tight_import_limit_overload_without_regen_still_shaves_feeder() -> None:
    """Even with zero regen and zero demand charge, ESS shaves an infeasible baseline feeder overload."""
    demand = [200.0] * 4 + [900.0] + [200.0] * 4
    params: dict[str, Any] = {
        "traction_demand_kw": demand,
        "regen_braking_kw": [0.0] * 9,
        "import_price_eur_per_kwh": 0.15,
        "substation_import_limit_kw": 500.0,
        "capacity_kwh": 1000.0,
        "p_charge_max_kw": 250.0,
        "p_discharge_max_kw": 600.0,
        "soc_min": 0.1,
        "soc_max": 0.9,
        "soc_init": 0.5,
        "enforce_terminal_soc": True,
    }
    res = calculate_rail_regenerative_ess(params)
    # Baseline is infeasible (> 500 kW limit); verify feeder overload eliminated and exact physics
    _assert_all_invariants(params, res, check_cost_dominance=False)
    assert res["baseline_no_ess"]["import_limit_exceedance_kwh"] > 400.0
    assert res["kpis"]["import_limit_exceedance_kwh"] == pytest.approx(0.0, abs=1e-9)
    assert res["kpis"]["peak_grid_import_kw"] <= 500.0 + 1e-6


def test_enforce_terminal_soc_prevents_initial_soc_liquidation_cheat() -> None:
    """Default enforce_terminal_soc=True forbids liquidating initial SoC under flat prices."""
    params: dict[str, Any] = {
        "traction_demand_kw": [300.0] * 8,
        "regen_braking_kw": [0.0] * 8,
        "import_price_eur_per_kwh": 0.25,
        "capacity_kwh": 1000.0,
        "p_charge_max_kw": 200.0,
        "p_discharge_max_kw": 200.0,
        "soc_min": 0.1,
        "soc_max": 0.9,
        "soc_init": 0.8,
    }
    res_enforced = calculate_rail_regenerative_ess(
        {**params, "enforce_terminal_soc": True}
    )
    res_free = calculate_rail_regenerative_ess(
        {**params, "enforce_terminal_soc": False}
    )
    _assert_all_invariants({**params, "enforce_terminal_soc": True}, res_enforced)
    _assert_all_invariants({**params, "enforce_terminal_soc": False}, res_free)

    assert res_enforced["kpis"]["total_cost_savings_eur"] == pytest.approx(
        0.0, abs=1e-9
    )
    assert res_enforced["kpis"]["ess_soc_final"] == pytest.approx(0.8, abs=1e-12)
    # Without terminal SoC enforcement, ESS liquidates initial SoC down to soc_min=0.1
    assert res_free["kpis"]["ess_soc_final"] == pytest.approx(0.1, abs=1e-9)
    assert res_free["kpis"]["total_cost_savings_eur"] > 100.0


def test_early_spike_reverse_and_forward_arbitrage_with_terminal_soc() -> None:
    """Executes both reverse (discharge-then-recharge) and forward cycles under enforce_terminal_soc=True."""
    params: dict[str, Any] = {
        "traction_demand_kw": [200.0, 200.0, 200.0, 200.0],
        "regen_braking_kw": [0.0, 0.0, 0.0, 0.0],
        "import_price_eur_per_kwh": [0.60, 0.05, 0.60, 0.05],
        "capacity_kwh": 100.0,
        "p_charge_max_kw": 200.0,
        "p_discharge_max_kw": 200.0,
        "eta_charge": 0.95,
        "eta_discharge": 0.95,
        "eta_rectifier": 0.96,
        "soc_min": 0.1,
        "soc_max": 0.9,
        "soc_init": 0.5,
        "enforce_terminal_soc": True,
    }
    res = calculate_rail_regenerative_ess(params)
    _assert_all_invariants(params, res)

    # Step 0 should discharge initial SoC from 0.5 -> 0.1; Step 1 charges 0.1 -> 0.9;
    # Step 2 discharges 0.9 -> 0.1; Step 3 recharges 0.1 -> 0.5
    assert res["timeseries"]["ess_discharge_kw"][0] > 0.0
    assert res["timeseries"]["ess_charge_from_grid_kw"][1] > 0.0
    assert res["timeseries"]["ess_discharge_kw"][2] > 0.0
    assert res["timeseries"]["ess_charge_from_grid_kw"][3] > 0.0
    assert res["kpis"]["ess_soc_final"] == pytest.approx(0.5, abs=1e-9)
    assert res["kpis"]["total_cost_savings_eur"] > 50.0


def test_negative_epex_prices_and_behind_the_meter_pv() -> None:
    """Charges from grid at negative EPEX prices, curtails PV on negative export prices, and stores excess PV."""
    # Case A: Negative import prices with zero demand afterward -> pure negative-price grid charge
    neg_params: dict[str, Any] = {
        "traction_demand_kw": [100.0, 0.0, 0.0, 0.0],
        "regen_braking_kw": [0.0, 50.0, 0.0, 0.0],
        "import_price_eur_per_kwh": [0.20, -0.15, 0.20, 0.20],
        "export_price_eur_per_kwh": [0.05, -0.15, 0.05, 0.05],
        "pv_kw": [0.0, 0.0, 0.0, 0.0],
        "capacity_kwh": 500.0,
        "p_charge_max_kw": 200.0,
        "p_discharge_max_kw": 200.0,
        "soc_min": 0.1,
        "soc_max": 0.9,
        "soc_init": 0.2,
        "enforce_terminal_soc": True,
    }
    res_neg = calculate_rail_regenerative_ess(neg_params)
    _assert_all_invariants(neg_params, res_neg)
    # At step 1 (price -0.15), grid charging earns negative-price credit -> preferred over 0-cost regen!
    assert res_neg["timeseries"]["ess_charge_from_grid_kw"][1] > 150.0
    assert res_neg["kpis"]["total_cost_savings_eur"] > 20.0
    assert res_neg["kpis"]["ess_soc_final"] > 0.2

    # Case B: Excess station PV during negative export price + evening traction peak
    pv_params: dict[str, Any] = {
        "traction_demand_kw": [100.0, 100.0, 600.0, 600.0],
        "regen_braking_kw": [0.0, 0.0, 0.0, 0.0],
        "pv_kw": [600.0, 600.0, 0.0, 0.0],
        "import_price_eur_per_kwh": [0.05, 0.05, 0.35, 0.35],
        "export_price_eur_per_kwh": [-0.05, -0.05, 0.05, 0.05],
        "capacity_kwh": 1000.0,
        "p_charge_max_kw": 400.0,
        "p_discharge_max_kw": 400.0,
        "soc_min": 0.1,
        "soc_max": 0.9,
        "soc_init": 0.1,
        "enforce_terminal_soc": True,
    }
    res_pv = calculate_rail_regenerative_ess(pv_params)
    _assert_all_invariants(pv_params, res_pv)
    # Baseline curtails excess PV because export price is negative; ESS absorbs it and discharges at evening peak
    assert res_pv["baseline_no_ess"]["pv_curtailed_kwh"] > 900.0
    assert (
        res_pv["kpis"]["pv_curtailed_kwh"]
        < res_pv["baseline_no_ess"]["pv_curtailed_kwh"]
    )
    assert res_pv["kpis"]["total_cost_savings_eur"] > 200.0


def test_negative_import_price_with_excess_pv_combined_block() -> None:
    """Handles negative import price combined with excess curtailed PV."""
    params: dict[str, Any] = {
        "traction_demand_kw": [50.0, 400.0],
        "regen_braking_kw": [0.0, 0.0],
        "pv_kw": [150.0, 0.0],
        "import_price_eur_per_kwh": [-0.20, 0.30],
        "export_price_eur_per_kwh": [-0.20, 0.05],
        "capacity_kwh": 500.0,
        "p_charge_max_kw": 350.0,
        "p_discharge_max_kw": 350.0,
        "soc_min": 0.1,
        "soc_max": 0.9,
        "soc_init": 0.2,
        "enforce_terminal_soc": True,
    }
    res = calculate_rail_regenerative_ess(params)
    _assert_all_invariants(params, res)
    assert res["timeseries"]["ess_charge_from_grid_kw"][0] > 200.0
    assert res["kpis"]["total_cost_savings_eur"] > 80.0


@pytest.mark.parametrize("p_charge_max_kw", [100.0, 500.0])
def test_inverted_pv_export_vs_grid_import_respects_physical_order(
    p_charge_max_kw: float,
) -> None:
    """When 0 <= c_imp < c_exp, PV export must not be bypassed by grid import."""
    params: dict[str, Any] = {
        "traction_demand_kw": [0.0, 0.0, 100.0],
        "regen_braking_kw": [0.0, 0.0, 0.0],
        "pv_kw": [100.0, 0.0, 0.0],
        "import_price_eur_per_kwh": [0.05, 0.15, 0.55],
        "export_price_eur_per_kwh": [0.30, 0.0, 0.0],
        "eta_rectifier": 1.0,
        "eta_charge": 1.0,
        "eta_discharge": 1.0,
        "capacity_kwh": 100.0,
        "p_charge_max_kw": p_charge_max_kw,
        "p_discharge_max_kw": 100.0,
        "soc_min": 0.0,
        "soc_max": 1.0,
        "soc_init": 0.0,
        "enforce_terminal_soc": True,
    }
    res = calculate_rail_regenerative_ess(params)
    _assert_all_invariants(params, res)
    # Charging at step 0 displaces 0.30 EUR/kWh PV export (25 EUR); optimal charges at step 1 (0.15 -> 40 EUR)
    assert res["kpis"]["total_cost_savings_eur"] == pytest.approx(40.0, abs=1e-9)
    assert res["timeseries"]["ess_charge_from_grid_kw"][0] == pytest.approx(
        0.0, abs=1e-9
    )
    assert res["timeseries"]["ess_charge_from_grid_kw"][1] == pytest.approx(
        100.0, abs=1e-9
    )


@pytest.mark.parametrize("p_charge_max_kw", [100.0, 500.0])
def test_inverted_reversible_regen_export_vs_load_respects_physical_order(
    p_charge_max_kw: float,
) -> None:
    """When 0 <= c_imp < c_exp on a reversible substation, regen_exp must precede regen_load and grid_imp."""
    params: dict[str, Any] = {
        "traction_demand_kw": [100.0, 0.0, 100.0],
        "regen_braking_kw": [200.0, 0.0, 0.0],
        "receptivity_fraction": 0.0,
        "reversible_substation": True,
        "eta_inverter": 1.0,
        "eta_rectifier": 1.0,
        "eta_charge": 1.0,
        "eta_discharge": 1.0,
        "import_price_eur_per_kwh": [0.05, 0.15, 0.55],
        "export_price_eur_per_kwh": [0.30, 0.0, 0.0],
        "capacity_kwh": 100.0,
        "p_charge_max_kw": p_charge_max_kw,
        "p_discharge_max_kw": 100.0,
        "soc_min": 0.0,
        "soc_max": 1.0,
        "soc_init": 0.0,
        "enforce_terminal_soc": True,
    }
    res = calculate_rail_regenerative_ess(params)
    _assert_all_invariants(params, res)
    # Charging at step 0 displaces 0.30 EUR/kWh inverted braking export (25 EUR); optimal charges at step 1 (40 EUR)
    assert res["kpis"]["total_cost_savings_eur"] == pytest.approx(40.0, abs=1e-9)
    assert res["timeseries"]["regen_to_ess_kw"][0] == pytest.approx(0.0, abs=1e-9)
    assert res["timeseries"]["ess_charge_from_grid_kw"][0] == pytest.approx(
        0.0, abs=1e-9
    )
    assert res["timeseries"]["ess_charge_from_grid_kw"][1] == pytest.approx(
        100.0, abs=1e-9
    )


def test_inverted_tariff_pava_blended_block_when_reachable_is_profitable() -> None:
    """When full reachable charge crosses PV export into cheap grid import, PAVA captures the lower blended cost."""
    params: dict[str, Any] = {
        "traction_demand_kw": [0.0, 0.0, 200.0],
        "regen_braking_kw": [0.0, 0.0, 0.0],
        "pv_kw": [100.0, 0.0, 0.0],
        "import_price_eur_per_kwh": [0.05, 0.20, 0.55],
        "export_price_eur_per_kwh": [0.30, 0.0, 0.0],
        "eta_rectifier": 1.0,
        "eta_charge": 1.0,
        "eta_discharge": 1.0,
        "capacity_kwh": 200.0,
        "p_charge_max_kw": 200.0,
        "p_discharge_max_kw": 200.0,
        "soc_min": 0.0,
        "soc_max": 1.0,
        "soc_init": 0.0,
        "enforce_terminal_soc": True,
    }
    res = calculate_rail_regenerative_ess(params)
    _assert_all_invariants(params, res)
    # Blended step-0 cost (100*0.30 + 100*0.05)/200 = 0.175 < 0.20 beats step 1 (75 EUR vs 70 EUR)
    assert res["kpis"]["total_cost_savings_eur"] == pytest.approx(75.0, abs=1e-9)
    assert res["timeseries"]["ess_charge_from_grid_kw"][0] == pytest.approx(
        200.0, abs=1e-9
    )


def test_mixed_regen_and_load_step_prefers_higher_value_mode() -> None:
    """On a mixed step with both load and surplus regen, picks discharge vs regen capture optimally."""
    # High price at step 0, low price at step 1 -> discharging step 0 & recharging step 1 beats capturing small regen at step 0
    params: dict[str, Any] = {
        "traction_demand_kw": [300.0, 300.0],
        "regen_braking_kw": [60.0, 0.0],
        "receptivity_fraction": 0.5,
        "import_price_eur_per_kwh": [0.60, 0.05],
        "capacity_kwh": 500.0,
        "p_charge_max_kw": 300.0,
        "p_discharge_max_kw": 300.0,
        "soc_min": 0.1,
        "soc_max": 0.9,
        "soc_init": 0.8,
        "enforce_terminal_soc": True,
    }
    res = calculate_rail_regenerative_ess(params)
    _assert_all_invariants(params, res)
    assert res["timeseries"]["ess_discharge_kw"][0] > 200.0
    assert res["timeseries"]["regen_to_ess_kw"][0] == 0.0
    assert res["kpis"]["total_cost_savings_eur"] > 100.0


def test_standby_loss_conservation_and_soc_min_clamping() -> None:
    """Standby self-discharge clamps cleanly at soc_min and preserves exact SoC conservation."""
    params: dict[str, Any] = {
        "traction_demand_kw": [100.0] * 12,
        "regen_braking_kw": [80.0] * 12,
        "receptivity_fraction": 0.2,
        "import_price_eur_per_kwh": [0.10, 0.35] * 6,
        "capacity_kwh": 200.0,
        "p_charge_max_kw": 100.0,
        "p_discharge_max_kw": 100.0,
        "soc_min": 0.1,
        "soc_max": 0.9,
        "soc_init": 0.1,
        "standby_loss_kw": 2.0,
        "enforce_terminal_soc": True,
    }
    res = calculate_rail_regenerative_ess(params)
    _assert_all_invariants(params, res)
    assert res["kpis"]["ess_standby_loss_kwh"] >= 0.0
    assert res["kpis"]["ess_soc_min_observed"] >= 0.1 - 1e-12


def test_standby_loss_with_soc_init_above_min_does_not_collapse() -> None:
    """Small standby loss with soc_init > soc_min & enforce_terminal_soc=True trims discharge cleanly without collapsing."""
    base_params: dict[str, Any] = {
        "traction_demand_kw": [500.0] * 4,
        "regen_braking_kw": [400.0, 0.0, 400.0, 0.0],
        "receptivity_fraction": 0.0,
        "import_price_eur_per_kwh": [0.05, 0.50, 0.05, 0.50],
        "capacity_kwh": 1000.0,
        "p_charge_max_kw": 500.0,
        "p_discharge_max_kw": 500.0,
        "soc_min": 0.1,
        "soc_max": 0.9,
        "soc_init": 0.5,
        "enforce_terminal_soc": True,
    }
    res_zero = calculate_rail_regenerative_ess({**base_params, "standby_loss_kw": 0.0})
    res_tiny = calculate_rail_regenerative_ess(
        {**base_params, "standby_loss_kw": 0.001}
    )

    _assert_all_invariants({**base_params, "standby_loss_kw": 0.0}, res_zero)
    _assert_all_invariants({**base_params, "standby_loss_kw": 0.001}, res_tiny)

    assert res_zero["kpis"]["total_cost_savings_eur"] == pytest.approx(
        426.6379, abs=0.05
    )
    assert res_tiny["kpis"]["total_cost_savings_eur"] == pytest.approx(
        res_zero["kpis"]["total_cost_savings_eur"], abs=0.05
    )
    assert res_tiny["kpis"]["regen_to_ess_kwh"] == pytest.approx(800.0, rel=1e-6)
    assert res_tiny["kpis"]["ess_soc_final"] >= 0.5 - 1e-11


def test_standby_loss_50_trial_24h_lucrative_sweep_zero_collapses() -> None:
    """50 lucrative 24h scenarios with standby_loss_kw=0.5 kW & soc_init > soc_min never collapse to zero savings."""
    rng = random.Random(2331)
    for _ in range(50):
        traction = [rng.uniform(200.0, 800.0) for _ in range(24)]
        regen = [rng.uniform(100.0, 400.0) if t % 2 == 0 else 0.0 for t in range(24)]
        prices = [0.05 if t % 6 < 3 else 0.45 for t in range(24)]
        soc_init = rng.uniform(0.2, 0.9)
        params: dict[str, Any] = {
            "traction_demand_kw": traction,
            "regen_braking_kw": regen,
            "receptivity_fraction": rng.uniform(0.0, 0.4),
            "import_price_eur_per_kwh": prices,
            "export_price_eur_per_kwh": 0.02,
            "reversible_substation": rng.random() < 0.5,
            "capacity_kwh": 1000.0,
            "p_charge_max_kw": 500.0,
            "p_discharge_max_kw": 500.0,
            "soc_min": 0.1,
            "soc_max": 0.9,
            "soc_init": soc_init,
            "standby_loss_kw": 0.5,
            "enforce_terminal_soc": True,
        }
        res = calculate_rail_regenerative_ess(params)
        _assert_all_invariants(params, res)
        assert res["kpis"]["total_cost_savings_eur"] > 50.0
        assert res["kpis"]["ess_soc_final"] >= soc_init - 1e-11


def test_annual_8760h_reversible_corridor_with_100kw_standby_loss() -> None:
    """8,760h 50 MW / 100 MWh reversible corridor with 100 kW standby loss preserves savings & terminal SoC."""
    n = 8760
    traction = [
        15_000.0 + 30_000.0 * (0.5 + 0.5 * math.sin(2.0 * math.pi * (h % 24) / 24.0))
        for h in range(n)
    ]
    regen = [15_000.0 if (h % 2 == 0) else 3_000.0 for h in range(n)]
    imp_price = [
        0.04 if (h % 24) in (2, 3, 4) else (0.35 if (h % 24) in (17, 18, 19) else 0.15)
        for h in range(n)
    ]
    params: dict[str, Any] = {
        "traction_demand_kw": traction,
        "regen_braking_kw": regen,
        "receptivity_fraction": 0.3,
        "import_price_eur_per_kwh": imp_price,
        "export_price_eur_per_kwh": 0.03,
        "reversible_substation": True,
        "capacity_kwh": 100_000.0,
        "p_charge_max_kw": 50_000.0,
        "p_discharge_max_kw": 50_000.0,
        "soc_min": 0.1,
        "soc_max": 0.9,
        "soc_init": 0.5,
        "standby_loss_kw": 100.0,
        "enforce_terminal_soc": True,
    }
    res = calculate_rail_regenerative_ess(params)
    _assert_all_invariants(params, res)
    assert res["kpis"]["total_cost_savings_eur"] > 2_000_000.0
    assert res["kpis"]["regen_to_ess_kwh"] > 5_000_000.0
    assert res["kpis"]["ess_soc_final"] >= 0.5 - 1e-9
    assert res["conservation"]["ess_soc_balance_error_kwh"] <= _tol(100_000.0)


# ---------------------------------------------------------------------------
# 3. Randomized Adversarial Fuzz Suite (>= 220 Trials)
# ---------------------------------------------------------------------------


def test_randomized_adversarial_dominance_and_conservation_fuzz_220_trials() -> None:
    """220 randomized adversarial trials verifying exact conservation, zero limit regressions, and baseline dominance."""
    rng = random.Random(233)
    trials = 220

    for trial in range(trials):
        n = rng.choice([4, 8, 16, 24, 48, 72])
        dt = rng.choice([0.25, 0.5, 1.0])
        scale = rng.choice([100.0, 1000.0, 10_000.0])

        traction = [
            0.0 if rng.random() < 0.15 else rng.uniform(0.0, scale) for _ in range(n)
        ]
        regen = [
            0.0 if rng.random() < 0.2 else rng.uniform(0.0, 0.8 * scale)
            for _ in range(n)
        ]
        if rng.random() < 0.5:
            receptivity: float | list[float] = rng.uniform(0.0, 1.0)
        else:
            receptivity = [rng.uniform(0.0, 1.0) for _ in range(n)]

        # Include negative EPEX prices, spikes, flat prices, and inverted spreads
        price_mode = trial % 5
        if price_mode == 0:
            imp_p = [rng.uniform(-0.20, 0.60) for _ in range(n)]
            exp_p = [min(p, rng.uniform(-0.15, 0.30)) for p in imp_p]
        elif price_mode == 1:
            imp_p = [0.20] * n
            exp_p = [0.05] * n
        elif price_mode == 2:
            imp_p = [
                rng.uniform(-0.25, -0.01)
                if rng.random() < 0.4
                else rng.uniform(0.05, 0.80)
                for _ in range(n)
            ]
            exp_p = [rng.uniform(-0.10, 0.40) for _ in range(n)]
        elif price_mode == 3:
            imp_p = [0.50 if i % 4 == 0 else 0.08 for i in range(n)]
            exp_p = [0.10] * n
        else:
            imp_p = [rng.uniform(0.01, 0.45) for _ in range(n)]
            exp_p = [rng.uniform(0.0, 0.50) for _ in range(n)]

        pv = [
            0.0 if rng.random() < 0.4 else rng.uniform(0.0, 1.2 * scale)
            for _ in range(n)
        ]
        reversible = rng.random() < 0.5
        eta_rect = rng.uniform(0.88, 1.0)
        eta_inv = rng.uniform(0.88, 1.0)
        eta_c = rng.uniform(0.85, 1.0)
        eta_d = rng.uniform(0.85, 1.0)
        soc_min = rng.uniform(0.0, 0.25)
        soc_max = rng.uniform(soc_min + 0.05, 1.0)
        soc_init = rng.uniform(soc_min, soc_max)
        cap_kwh = rng.uniform(0.2, 4.0) * scale * dt * 4.0
        p_chg = rng.uniform(0.1, 1.0) * scale
        p_dis = rng.uniform(0.1, 1.0) * scale
        demand_charge = 0.0 if rng.random() < 0.4 else rng.uniform(1.0, 30.0)
        billing_steps = None if rng.random() < 0.6 else rng.choice([8, 12, 24])
        exp_lim = None if rng.random() < 0.5 else rng.uniform(0.0, 0.8 * scale)
        standby_loss = 0.0 if rng.random() < 0.7 else rng.uniform(1e-3, 0.005 * scale)
        enforce_term = True if rng.random() < 0.8 else False

        # Compute rough baseline peak to generate tight feasible substation_import_limit_kw
        base_probe = calculate_rail_regenerative_ess(
            {
                "traction_demand_kw": traction,
                "regen_braking_kw": regen,
                "receptivity_fraction": receptivity,
                "import_price_eur_per_kwh": imp_p,
                "export_price_eur_per_kwh": exp_p,
                "pv_kw": pv,
                "step_hours": dt,
                "eta_rectifier": eta_rect,
                "reversible_substation": reversible,
                "eta_inverter": eta_inv,
                "grid_export_limit_kw": exp_lim,
                "capacity_kwh": 0.0,
            }
        )
        base_peak = base_probe["baseline_no_ess"]["peak_grid_import_kw"]
        if rng.random() < 0.4:
            imp_lim: float | None = None
        elif rng.random() < 0.75:
            # Tight feasible substation import limit (1.0x to 1.15x baseline peak)
            imp_lim = base_peak * rng.uniform(1.0, 1.15)
        else:
            # Overloaded baseline (limit below baseline peak)
            imp_lim = base_peak * rng.uniform(0.6, 0.95)

        params: dict[str, Any] = {
            "traction_demand_kw": traction,
            "regen_braking_kw": regen,
            "receptivity_fraction": receptivity,
            "import_price_eur_per_kwh": imp_p,
            "export_price_eur_per_kwh": exp_p,
            "pv_kw": pv,
            "step_hours": dt,
            "eta_rectifier": eta_rect,
            "reversible_substation": reversible,
            "eta_inverter": eta_inv,
            "substation_import_limit_kw": imp_lim,
            "grid_export_limit_kw": exp_lim,
            "capacity_kwh": cap_kwh,
            "p_charge_max_kw": p_chg,
            "p_discharge_max_kw": p_dis,
            "eta_charge": eta_c,
            "eta_discharge": eta_d,
            "soc_min": soc_min,
            "soc_max": soc_max,
            "soc_init": soc_init,
            "standby_loss_kw": standby_loss,
            "enforce_terminal_soc": enforce_term,
            "demand_charge_eur_per_kw": demand_charge,
            "billing_period_steps": billing_steps,
        }

        res = calculate_rail_regenerative_ess(params)
        baseline_feasible = (
            res["baseline_no_ess"]["import_limit_exceedance_kwh"] <= 1e-9
        )
        _assert_all_invariants(params, res, check_cost_dominance=baseline_feasible)


# ---------------------------------------------------------------------------
# 4. Full-Year 8,760h & 35,040-step (50 MW / 100 MWh) Zero-Drift Horizons
# ---------------------------------------------------------------------------


def test_annual_8760h_metro_corridor_zero_drift() -> None:
    """8,760-step hourly metro substation run with monthly demand charges, PV, and braking recovery."""
    n = 8760
    traction = [
        2000.0
        + 6000.0 * (0.5 + 0.5 * math.sin(2.0 * math.pi * (h % 24 - 6) / 24.0))
        + (2500.0 if (h % 24) in (8, 17, 18) else 0.0)
        for h in range(n)
    ]
    regen = [0.35 * traction[h] * (0.6 if (h % 2 == 0) else 0.2) for h in range(n)]
    pv = [
        max(0.0, 2500.0 * math.sin(math.pi * (h % 24 - 6) / 12.0))
        if 6 <= (h % 24) <= 18
        else 0.0
        for h in range(n)
    ]
    imp_price = [
        0.04 if (h % 24) in (2, 3, 4) else (0.32 if (h % 24) in (17, 18, 19) else 0.16)
        for h in range(n)
    ]

    params: dict[str, Any] = {
        "traction_demand_kw": traction,
        "regen_braking_kw": regen,
        "receptivity_fraction": 0.4,
        "pv_kw": pv,
        "import_price_eur_per_kwh": imp_price,
        "export_price_eur_per_kwh": 0.05,
        "step_hours": 1.0,
        "nominal_voltage_v": 1500.0,
        "reversible_substation": False,
        "capacity_kwh": 20_000.0,
        "p_charge_max_kw": 10_000.0,
        "p_discharge_max_kw": 10_000.0,
        "eta_charge": 0.95,
        "eta_discharge": 0.95,
        "soc_min": 0.1,
        "soc_max": 0.9,
        "soc_init": 0.5,
        "enforce_terminal_soc": True,
        "demand_charge_eur_per_kw": 12.0,
        "billing_period_steps": 730,
    }
    res = calculate_rail_regenerative_ess(params)
    _assert_all_invariants(params, res)

    assert res["horizon_steps"] == 8760
    assert res["conservation"]["ess_soc_balance_error_kwh"] <= 1e-6
    assert res["kpis"]["rheostatic_waste_avoided_mwh"] > 1000.0
    assert res["kpis"]["substation_peak_shaved_kw"] > 500.0
    assert res["kpis"]["total_cost_savings_eur"] > 100_000.0
    assert res["kpis"]["co2_avoided_kg"] > 0.0


def test_35040_step_50mw_100mwh_corridor_zero_drift_and_determinism() -> None:
    """35,040-step (15-min MTU) 50 MW / 100 MWh rail corridor run with zero drift & exact determinism."""
    n = 35_040
    # Synthetic heavy rail corridor up to 50 MW demand, 20 MW regen, 100 MWh wayside ESS
    traction = [
        10_000.0
        + 35_000.0 * (0.5 + 0.5 * math.sin(2.0 * math.pi * (t % 96) / 96.0))
        + (5_000.0 if (t % 96) in (32, 33, 72, 73) else 0.0)
        for t in range(n)
    ]
    regen = [18_000.0 if (t % 4 == 0) else 4_000.0 for t in range(n)]
    imp_price = [
        -0.02
        if (t % 96) in (12, 13, 14)
        else (0.30 if (t % 96) in (70, 71, 72, 73) else 0.14)
        for t in range(n)
    ]

    params: dict[str, Any] = {
        "traction_demand_kw": traction,
        "regen_braking_kw": regen,
        "receptivity_fraction": 0.35,
        "import_price_eur_per_kwh": imp_price,
        "export_price_eur_per_kwh": 0.04,
        "step_hours": 0.25,
        "nominal_voltage_v": 25_000.0,
        "reversible_substation": False,
        "capacity_kwh": 100_000.0,
        "p_charge_max_kw": 50_000.0,
        "p_discharge_max_kw": 50_000.0,
        "eta_charge": 0.95,
        "eta_discharge": 0.95,
        "soc_min": 0.1,
        "soc_max": 0.9,
        "soc_init": 0.5,
        "enforce_terminal_soc": True,
    }

    res1 = calculate_rail_regenerative_ess(params)
    res2 = calculate_rail_regenerative_ess(params)

    assert res1 == res2  # Exact determinism
    _assert_all_invariants(params, res1)

    assert res1["horizon_steps"] == 35_040
    assert res1["conservation"]["ess_soc_balance_error_kwh"] <= _tol(100_000.0)
    assert res1["conservation"]["max_braking_balance_error_kw"] <= _tol(50_000.0)
    assert res1["conservation"]["max_dc_bus_balance_error_kw"] <= _tol(50_000.0)
    assert res1["conservation"]["max_ac_bus_balance_error_kw"] <= _tol(50_000.0)
    assert res1["kpis"]["rheostatic_waste_avoided_mwh"] > 10_000.0
    assert res1["kpis"]["total_cost_savings_eur"] > 1_000_000.0


# ---------------------------------------------------------------------------
# 5. Strict Input Validation Edge Cases
# ---------------------------------------------------------------------------


def _valid_minimal() -> dict[str, Any]:
    return {
        "traction_demand_kw": [100.0, 200.0],
        "regen_braking_kw": [50.0, 25.0],
        "import_price_eur_per_kwh": [0.15, 0.25],
    }


@pytest.mark.parametrize(
    "bad_override",
    [
        {"traction_demand_kw": []},
        {"traction_demand_kw": "100"},
        {"traction_demand_kw": [-1.0, 100.0]},
        {"traction_demand_kw": [math.nan, 100.0]},
        {"traction_demand_kw": [math.inf, 100.0]},
        {"traction_demand_kw": [True, 100.0]},
        {"regen_braking_kw": [50.0]},  # length mismatch
        {"regen_braking_kw": [-5.0, 10.0]},
        {"import_price_eur_per_kwh": [0.15]},  # length mismatch
        {"import_price_eur_per_kwh": [math.nan, 0.2]},
        {"import_price_eur_per_kwh": True},
        {"export_price_eur_per_kwh": [math.inf, 0.1]},
        {"pv_kw": [-1.0, 0.0]},
        {"pv_kw": [0.0, 0.0, 0.0]},  # length mismatch
        {"receptivity_fraction": -0.01},
        {"receptivity_fraction": 1.01},
        {"receptivity_fraction": [0.5, 1.2]},
        {"step_hours": 0.0},
        {"step_hours": -0.25},
        {"step_hours": True},
        {"step_hours": math.nan},
        {"nominal_voltage_v": 0.0},
        {"eta_rectifier": 0.0},
        {"eta_rectifier": 1.05},
        {"eta_inverter": -0.5},
        {"eta_charge": 0.0},
        {"eta_discharge": 1.1},
        {"reversible_substation": 1},
        {"enforce_terminal_soc": "yes"},
        {"substation_import_limit_kw": -10.0},
        {"grid_export_limit_kw": -1.0},
        {"capacity_kwh": -100.0},
        {"capacity_kwh": True},
        {"p_charge_max_kw": -1.0},
        {"p_discharge_max_kw": -1.0},
        {"soc_min": -0.1},
        {"soc_max": 1.1},
        {"soc_min": 0.6, "soc_max": 0.4, "soc_init": 0.5},
        {"soc_min": 0.2, "soc_max": 0.8, "soc_init": 0.1},
        {"soc_min": 0.2, "soc_max": 0.8, "soc_init": 0.9},
        {"standby_loss_kw": -0.5},
        {"demand_charge_eur_per_kw": -1.0},
        {"billing_period_steps": 0},
        {"billing_period_steps": -24},
        {"billing_period_steps": True},
        {"billing_period_steps": 1.5},
        {"emission_factor_kg_per_kwh": -0.1},
    ],
)
def test_validation_rejects_invalid_inputs_with_value_error(
    bad_override: dict[str, Any],
) -> None:
    params = {**_valid_minimal(), **bad_override}
    with pytest.raises(ValueError):
        calculate_rail_regenerative_ess(params)


def test_validation_rejects_non_mapping_and_missing_required_keys() -> None:
    with pytest.raises(ValueError):
        calculate_rail_regenerative_ess("not a dict")  # type: ignore[arg-type]

    for missing in (
        "traction_demand_kw",
        "regen_braking_kw",
        "import_price_eur_per_kwh",
    ):
        params = _valid_minimal()
        del params[missing]
        with pytest.raises(ValueError):
            calculate_rail_regenerative_ess(params)
