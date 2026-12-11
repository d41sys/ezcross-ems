"""Tests for NL/EU cable pooling hybrid PV + Wind + DC/AC-coupled BESS engine."""

from __future__ import annotations

import math
import random
from typing import Any

import pytest

from app.services.calculations.cable_pooling_hybrid import (
    simulate_cable_pooling_hybrid,
)


def _tol(scale: float) -> float:
    return max(1e-12, 1e-9 * abs(scale))


# ---------------------------------------------------------------------------
# 1. DC-clipped PV recovery vs AC-coupled surplus recovery
# ---------------------------------------------------------------------------
def test_dc_coupled_recovers_clipped_pv_while_ac_coupled_cannot() -> None:
    """DC-coupled BESS captures DC PV clipping before the inverter; AC-coupled cannot."""
    # 9-hour horizon: hours 1-4 have 150 kW DC PV with a 100 kW AC inverter (eta=1.0),
    # so 50 kW DC/hr (200 kWh) is clipped at the inverter. Hours 5-8 have high EPEX
    # prices (4h * 60 kW = 240 kWh discharge window > 200 * 0.95^2 = 180.5 kWh AC).
    pv_dc = [0.0, 150.0, 150.0, 150.0, 150.0, 0.0, 0.0, 0.0, 0.0]
    wind_ac = [0.0] * 9
    prices = [0.05, 0.05, 0.05, 0.05, 0.05, 0.20, 0.20, 0.20, 0.20]

    common: dict[str, Any] = {
        "pv_dc_kw": pv_dc,
        "wind_ac_kw": wind_ac,
        "pv_inverter_ac_max_kw": 100.0,
        "eta_inverter": 1.0,
        "grid_export_limit_kw": 120.0,
        "export_price_eur_per_kwh": prices,
        "bess_energy_kwh": 250.0,
        "bess_power_kw": 60.0,
        "soc_min": 0.0,
        "soc_max": 1.0,
        "soc_init": 0.0,
        "eta_charge": 0.95,
        "eta_discharge": 0.95,
        "allow_grid_charging": False,
    }

    res_dc = simulate_cable_pooling_hybrid({**common, "bess_coupling": "dc"})
    res_ac = simulate_cable_pooling_hybrid({**common, "bess_coupling": "ac"})

    assert res_dc["conservation"]["all_balances_conserved"] is True
    assert res_ac["conservation"]["all_balances_conserved"] is True

    # DC-coupled recovers all 200 kWh (0.2 MWh) of clipped DC PV
    assert res_dc["energy_summary"]["pv_dc_clipped_recovered_mwh"] == pytest.approx(
        0.2, rel=1e-9
    )
    assert res_dc["energy_summary"]["curtailed_inverter_dc_mwh"] == pytest.approx(
        0.0, abs=1e-12
    )
    # AC-coupled cannot recover DC inverter clipping
    assert res_ac["energy_summary"]["pv_dc_clipped_recovered_mwh"] == 0.0
    assert res_ac["energy_summary"]["curtailed_inverter_dc_mwh"] == pytest.approx(
        0.2, rel=1e-9
    )

    # DC-coupled strictly outperforms both baseline and AC-coupled
    assert (
        res_dc["financial_summary"]["hybrid_net_revenue_eur"]
        > res_ac["financial_summary"]["hybrid_net_revenue_eur"]
    )
    assert res_dc["financial_summary"]["bess_value_uplift_eur"] > 0.0
    assert res_ac["financial_summary"]["bess_value_uplift_eur"] >= 0.0


def test_dc_coupled_bidirectional_ac_charge_from_curtailed_wind() -> None:
    """DC-coupled BESS can charge from curtailed AC wind via the bidirectional inverter."""
    # Nighttime wind surplus above grid limit (hours 0-2), evening high prices (hours 4-6)
    pv_dc = [0.0] * 8
    wind_ac = [150.0, 150.0, 150.0, 0.0, 0.0, 0.0, 0.0, 0.0]
    prices = [0.04, 0.04, 0.04, 0.04, 0.18, 0.18, 0.18, 0.04]

    base_params: dict[str, Any] = {
        "pv_dc_kw": pv_dc,
        "wind_ac_kw": wind_ac,
        "pv_inverter_ac_max_kw": 80.0,
        "eta_inverter": 0.96,
        "eta_inverter_rectifier": 0.95,
        "grid_export_limit_kw": 100.0,
        "export_price_eur_per_kwh": prices,
        "bess_coupling": "dc",
        "bess_energy_kwh": 200.0,
        "bess_power_kw": 60.0,
        "soc_min": 0.0,
        "soc_max": 1.0,
        "soc_init": 0.0,
        "eta_charge": 0.95,
        "eta_discharge": 0.95,
        "allow_grid_charging": False,
    }

    res_bidir = simulate_cable_pooling_hybrid(
        {**base_params, "allow_dc_bess_ac_charge": True}
    )
    res_dc_only = simulate_cable_pooling_hybrid(
        {**base_params, "allow_dc_bess_ac_charge": False}
    )

    assert res_bidir["conservation"]["all_balances_conserved"] is True
    assert res_dc_only["conservation"]["all_balances_conserved"] is True

    # Bidirectional inverter captures wind curtailment on AC bus -> DC bus
    assert math.fsum(res_bidir["timeseries"]["bess_ac_charge_kw"]) > 100.0
    assert res_bidir["energy_summary"]["recovered_curtailment_mwh"] > 0.1
    assert (
        res_bidir["financial_summary"]["hybrid_net_revenue_eur"]
        > res_dc_only["financial_summary"]["hybrid_net_revenue_eur"]
    )
    # Without AC->DC charging, DC-BESS cannot absorb AC wind when PV is 0
    assert math.fsum(res_dc_only["timeseries"]["bess_ac_charge_kw"]) == 0.0
    assert res_dc_only["financial_summary"]["bess_value_uplift_eur"] == pytest.approx(
        0.0, abs=1e-12
    )


def test_dc_coupled_simultaneous_pv_dc_and_wind_ac_charging() -> None:
    """When wind saturates grid export, DC-BESS absorbs PV DC + rectified Wind AC."""
    pv_dc = [40.0, 40.0, 0.0, 0.0]
    wind_ac = [180.0, 180.0, 0.0, 0.0]
    prices = [0.05, 0.05, 0.25, 0.25]

    res = simulate_cable_pooling_hybrid(
        {
            "pv_dc_kw": pv_dc,
            "wind_ac_kw": wind_ac,
            "pv_inverter_ac_max_kw": 100.0,
            "eta_inverter": 0.96,
            "grid_export_limit_kw": 100.0,
            "export_price_eur_per_kwh": prices,
            "bess_coupling": "dc",
            "bess_energy_kwh": 300.0,
            "bess_power_kw": 100.0,
            "soc_min": 0.0,
            "soc_max": 1.0,
            "soc_init": 0.0,
            "allow_dc_bess_ac_charge": True,
            "allow_grid_charging": False,
        }
    )

    assert res["conservation"]["all_balances_conserved"] is True
    assert res["timeseries"]["pv_dc_to_bess_kw"][0] == pytest.approx(40.0, rel=1e-9)
    assert res["timeseries"]["bess_ac_charge_kw"][0] > 50.0
    assert res["timeseries"]["grid_export_kw"][0] == pytest.approx(100.0, rel=1e-9)
    assert res["financial_summary"]["bess_value_uplift_eur"] > 0.0


def test_ac_coupled_recovers_grid_limit_surplus() -> None:
    """AC-coupled BESS captures PV + wind surplus above shared grid export limit."""
    pv_dc = [0.0, 80.0, 80.0, 80.0, 0.0, 0.0, 0.0]
    wind_ac = [0.0, 70.0, 70.0, 70.0, 0.0, 0.0, 0.0]
    prices = [0.05, 0.06, 0.06, 0.06, 0.18, 0.18, 0.18]

    res = simulate_cable_pooling_hybrid(
        {
            "pv_dc_kw": pv_dc,
            "wind_ac_kw": wind_ac,
            "pv_inverter_ac_max_kw": 100.0,
            "eta_inverter": 0.95,
            "grid_export_limit_kw": 100.0,
            "export_price_eur_per_kwh": prices,
            "bess_coupling": "ac",
            "bess_energy_kwh": 200.0,
            "bess_power_kw": 60.0,
            "soc_min": 0.0,
            "soc_max": 1.0,
            "soc_init": 0.0,
            "allow_grid_charging": False,
        }
    )

    assert res["conservation"]["all_balances_conserved"] is True
    # Available AC per peak step = 80*0.95 + 70 = 146 kW -> 46 kW/h curtailed in baseline
    assert res["energy_summary"][
        "baseline_total_curtailed_ac_equiv_mwh"
    ] == pytest.approx(3 * 46.0 / 1000.0, rel=1e-9)
    assert res["energy_summary"]["curtailed_grid_mwh"] == pytest.approx(0.0, abs=1e-12)
    assert res["energy_summary"]["recovered_curtailment_pct"] == pytest.approx(
        100.0, rel=1e-9
    )
    assert res["financial_summary"]["bess_value_uplift_eur"] > 0.0


# ---------------------------------------------------------------------------
# 2. Dynamic non-firm limits & negative-price economic curtailment
# ---------------------------------------------------------------------------
def test_dynamic_non_firm_congestion_limits_respected() -> None:
    """Per-step dynamic non-firm feeder limits are strictly enforced and recovered."""
    # Congested midday feeder (ATR85 drops from 100 kW to 30 kW for 3 hours)
    pv_dc = [0.0, 100.0, 100.0, 100.0, 20.0, 0.0, 0.0, 0.0]
    wind_ac = [20.0, 20.0, 20.0, 20.0, 20.0, 10.0, 10.0, 10.0]
    export_lim = [100.0, 30.0, 30.0, 30.0, 100.0, 100.0, 100.0, 100.0]
    import_lim = [50.0, 20.0, 20.0, 20.0, 50.0, 50.0, 50.0, 50.0]
    prices = [0.06, 0.06, 0.06, 0.06, 0.14, 0.16, 0.16, 0.08]

    res = simulate_cable_pooling_hybrid(
        {
            "pv_dc_kw": pv_dc,
            "wind_ac_kw": wind_ac,
            "pv_inverter_ac_max_kw": 100.0,
            "eta_inverter": 1.0,
            "grid_export_limit_kw": export_lim,
            "grid_import_limit_kw": import_lim,
            "export_price_eur_per_kwh": prices,
            "bess_coupling": "ac",
            "bess_energy_kwh": 300.0,
            "bess_power_kw": 100.0,
            "soc_min": 0.0,
            "soc_max": 1.0,
            "soc_init": 0.0,
        }
    )

    assert res["conservation"]["all_balances_conserved"] is True
    for t in range(len(pv_dc)):
        assert res["timeseries"]["grid_export_kw"][t] <= export_lim[t] + 1e-9
        assert res["timeseries"]["grid_import_kw"][t] <= import_lim[t] + 1e-9
    assert res["energy_summary"]["recovered_curtailment_mwh"] > 0.2
    assert res["financial_summary"]["bess_value_uplift_eur"] > 0.0


def test_negative_price_economic_curtailment_and_loss_avoidance() -> None:
    """Negative EPEX hours cleanly attribute economic curtailment vs grid/inverter curtailment."""
    # Step 0: 150 kW DC PV (inv cap 100 -> 50 kW inverter clipping), 50 kW wind,
    # grid export limit 120 kW -> 150 kW AC total -> 30 kW grid curtailment,
    # 120 kW physically exportable -> voluntarily curtailed because export price is -0.10.
    pv_dc = [150.0, 0.0, 0.0]
    wind_ac = [50.0, 0.0, 0.0]
    prices = [-0.10, 0.20, 0.20]

    # Without BESS: exact three-way curtailment attribution
    res_no_bess = simulate_cable_pooling_hybrid(
        {
            "pv_dc_kw": pv_dc,
            "wind_ac_kw": wind_ac,
            "pv_inverter_ac_max_kw": 100.0,
            "eta_inverter": 1.0,
            "grid_export_limit_kw": 120.0,
            "export_price_eur_per_kwh": prices,
            "bess_energy_kwh": 0.0,
            "bess_power_kw": 0.0,
        }
    )
    assert res_no_bess["conservation"]["all_balances_conserved"] is True
    assert res_no_bess["timeseries"]["curtailed_inverter_kw"][0] == pytest.approx(50.0)
    assert res_no_bess["timeseries"]["curtailed_grid_kw"][0] == pytest.approx(30.0)
    assert res_no_bess["timeseries"]["curtailed_negative_price_kw"][0] == pytest.approx(
        120.0
    )
    assert res_no_bess["timeseries"]["grid_export_kw"][0] == 0.0
    assert res_no_bess["financial_summary"]["negative_price_loss_avoided_eur"] == (
        pytest.approx(12.0, rel=1e-9)
    )
    assert res_no_bess["financial_summary"]["hybrid_net_revenue_eur"] == pytest.approx(
        0.0, abs=1e-12
    )

    # With AC-coupled BESS: absorbs 100 kW during negative price hour and sells at 0.20
    res_bess = simulate_cable_pooling_hybrid(
        {
            "pv_dc_kw": pv_dc,
            "wind_ac_kw": wind_ac,
            "pv_inverter_ac_max_kw": 100.0,
            "eta_inverter": 1.0,
            "grid_export_limit_kw": 120.0,
            "export_price_eur_per_kwh": prices,
            "bess_coupling": "ac",
            "bess_energy_kwh": 200.0,
            "bess_power_kw": 100.0,
            "soc_min": 0.0,
            "soc_max": 1.0,
            "soc_init": 0.0,
            "eta_charge": 0.95,
            "eta_discharge": 0.95,
            "allow_grid_charging": False,
        }
    )
    assert res_bess["conservation"]["all_balances_conserved"] is True
    assert res_bess["timeseries"]["bess_ac_charge_kw"][0] == pytest.approx(100.0)
    assert res_bess["timeseries"]["grid_export_kw"][0] == 0.0
    assert res_bess["financial_summary"]["hybrid_net_revenue_eur"] == pytest.approx(
        100.0 * 0.95 * 0.95 * 0.20, rel=1e-9
    )
    assert res_bess["financial_summary"]["negative_price_loss_avoided_eur"] == (
        pytest.approx(12.0, rel=1e-9)
    )


def test_negative_price_without_economic_curtailment_still_uses_bess() -> None:
    """When voluntary curtailment is disabled, BESS charges to avoid negative-price export."""
    res = simulate_cable_pooling_hybrid(
        {
            "pv_dc_kw": [100.0, 0.0],
            "wind_ac_kw": [0.0, 0.0],
            "pv_inverter_ac_max_kw": 100.0,
            "eta_inverter": 1.0,
            "grid_export_limit_kw": 100.0,
            "export_price_eur_per_kwh": [-0.10, -0.10],
            "bess_coupling": "ac",
            "bess_energy_kwh": 100.0,
            "bess_power_kw": 60.0,
            "soc_min": 0.0,
            "soc_max": 1.0,
            "soc_init": 0.0,
            "allow_economic_curtailment": False,
            "allow_grid_charging": False,
        }
    )
    assert res["conservation"]["all_balances_conserved"] is True
    # Baseline loses -10 EUR; hybrid stores 60 kW and exports only 40 kW -> loses -4 EUR
    assert res["financial_summary"][
        "baseline_no_bess_net_revenue_eur"
    ] == pytest.approx(-10.0)
    assert res["financial_summary"]["hybrid_net_revenue_eur"] == pytest.approx(-4.0)
    assert res["financial_summary"]["negative_price_loss_avoided_eur"] == pytest.approx(
        6.0
    )


# ---------------------------------------------------------------------------
# 3. Demand-charge peak shaving, degradation, terminal SoC & KPIs
# ---------------------------------------------------------------------------
def test_demand_charge_peak_shaving_and_asymmetric_prices() -> None:
    """BESS shaves site load import peak to reduce high demand charges."""
    # Off-peak load 40 kW, single spike to 140 kW at step 3; high demand charge 20 EUR/kW
    load = [40.0, 40.0, 40.0, 140.0, 40.0, 40.0]
    res = simulate_cable_pooling_hybrid(
        {
            "pv_dc_kw": [0.0] * 6,
            "wind_ac_kw": [0.0] * 6,
            "site_load_kw": load,
            "grid_export_limit_kw": 200.0,
            "grid_import_limit_kw": 200.0,
            "export_price_eur_per_kwh": 0.08,
            "import_price_eur_per_kwh": 0.15,
            "demand_charge_eur_per_kw": 20.0,
            "bess_coupling": "ac",
            "bess_energy_kwh": 150.0,
            "bess_power_kw": 60.0,
            "soc_min": 0.0,
            "soc_max": 1.0,
            "soc_init": 0.0,
            "eta_charge": 0.95,
            "eta_discharge": 0.95,
            "allow_grid_charging": True,
        }
    )
    assert res["conservation"]["all_balances_conserved"] is True
    assert res["financial_summary"]["baseline_peak_import_kw"] == pytest.approx(140.0)
    assert res["financial_summary"]["peak_import_kw"] < 100.0
    assert res["financial_summary"]["peak_import_reduction_kw"] > 40.0
    assert res["financial_summary"]["bess_value_uplift_eur"] > 800.0


def test_enforce_terminal_soc_and_degradation_cost() -> None:
    """Terminal SoC constraint keeps soc_final >= soc_init; degradation blocks tiny spreads."""
    # Spread 0.02 EUR/kWh < degradation 0.05 EUR/kWh -> BESS stays idle
    res_deg = simulate_cable_pooling_hybrid(
        {
            "pv_dc_kw": [0.0, 0.0, 0.0, 0.0],
            "wind_ac_kw": [0.0, 0.0, 0.0, 0.0],
            "grid_export_limit_kw": 100.0,
            "export_price_eur_per_kwh": [0.10, 0.12, 0.10, 0.12],
            "bess_coupling": "ac",
            "bess_energy_kwh": 100.0,
            "bess_power_kw": 50.0,
            "soc_min": 0.1,
            "soc_max": 0.9,
            "soc_init": 0.5,
            "degradation_cost_eur_per_kwh": 0.05,
            "enforce_terminal_soc": True,
        }
    )
    assert res_deg["conservation"]["all_balances_conserved"] is True
    assert (
        res_deg["metadata"]["soc_final_kwh"]
        >= res_deg["metadata"]["soc_init_kwh"] - 1e-9
    )
    assert res_deg["financial_summary"]["bess_value_uplift_eur"] >= 0.0

    # Large spread with enforce_terminal_soc=True: cycles profitably and restores soc_init
    res_cycle = simulate_cable_pooling_hybrid(
        {
            "pv_dc_kw": [0.0, 0.0, 0.0, 0.0],
            "wind_ac_kw": [0.0, 0.0, 0.0, 0.0],
            "grid_export_limit_kw": 100.0,
            "export_price_eur_per_kwh": [0.02, 0.25, 0.02, 0.25],
            "bess_coupling": "ac",
            "bess_energy_kwh": 100.0,
            "bess_power_kw": 50.0,
            "soc_min": 0.1,
            "soc_max": 0.9,
            "soc_init": 0.5,
            "enforce_terminal_soc": True,
        }
    )
    assert res_cycle["conservation"]["all_balances_conserved"] is True
    assert res_cycle["metadata"]["soc_final_kwh"] >= 50.0 - 1e-9
    assert res_cycle["financial_summary"]["bess_value_uplift_eur"] > 0.0


def test_cable_pooling_kpis_utilization_oversizing_and_capex() -> None:
    """Verify PV-only < PV+wind < PV+wind+BESS utilization, oversizing ratio & CAPEX."""
    # Complementary solar (day) + wind (night) + DC clipping midday -> BESS shifts evening
    pv_dc = [0.0, 0.0, 120.0, 120.0, 0.0, 0.0]
    wind_ac = [60.0, 60.0, 0.0, 0.0, 20.0, 20.0]
    prices = [0.06, 0.06, 0.05, 0.05, 0.18, 0.18]

    res = simulate_cable_pooling_hybrid(
        {
            "pv_dc_kw": pv_dc,
            "wind_ac_kw": wind_ac,
            "pv_inverter_ac_max_kw": 80.0,
            "eta_inverter": 1.0,
            "grid_export_limit_kw": 100.0,
            "export_price_eur_per_kwh": prices,
            "bess_coupling": "dc",
            "bess_energy_kwh": 150.0,
            "bess_power_kw": 50.0,
            "soc_min": 0.0,
            "soc_max": 1.0,
            "soc_init": 0.0,
            "allow_grid_charging": False,
            "grid_expansion_capex_eur_per_kw": 350.0,
            "pv_installed_kwp": 120.0,
            "wind_installed_kw": 80.0,
        }
    )
    kpis = res["cable_pooling_kpis"]
    assert res["conservation"]["all_balances_conserved"] is True

    # Utilization progression: PV-only < PV+wind < PV+wind+BESS
    assert (
        kpis["connection_utilization_pv_only_pct"]
        < kpis["connection_utilization_pv_wind_pct"]
    )
    assert (
        kpis["connection_utilization_pv_wind_pct"]
        < kpis["connection_utilization_hybrid_pct"]
    )
    assert kpis["connection_utilization_uplift_cable_pooling_pp"] > 0.0
    assert kpis["connection_utilization_uplift_bess_pp"] > 0.0

    # Oversizing ratio: (120 + 80) / 100 = 2.0
    assert kpis["grid_connection_oversizing_ratio"] == pytest.approx(2.0)
    assert kpis["dc_ac_inverter_ratio"] == pytest.approx(1.5)
    # Combined AC peak = min(120*1.0, 80) + 80 = 160 kW vs 100 kW grid -> 60 kW avoided
    assert kpis["avoided_grid_expansion_kw"] == pytest.approx(60.0)
    assert kpis["avoided_grid_expansion_capex_eur"] == pytest.approx(60.0 * 350.0)


def test_edge_cases_wind_only_pv_only_zero_export_and_determinism() -> None:
    """Edge topologies (wind-only, PV-only, zero export limit, soc_min==soc_max) work."""
    # Wind-only (pv_dc_kw omitted)
    res_w = simulate_cable_pooling_hybrid(
        {
            "wind_ac_kw": [50.0, 80.0, 30.0],
            "grid_export_limit_kw": 60.0,
            "export_price_eur_per_kwh": [0.05, 0.05, 0.15],
            "bess_coupling": "ac",
            "bess_energy_kwh": 100.0,
            "bess_power_kw": 30.0,
        }
    )
    assert res_w["conservation"]["all_balances_conserved"] is True
    assert res_w["energy_summary"]["pv_dc_available_mwh"] == 0.0
    assert res_w["financial_summary"]["bess_value_uplift_eur"] > 0.0

    # PV-only (wind_ac_kw omitted) with zero export limit serving site load
    params_zero_exp: dict[str, Any] = {
        "pv_dc_kw": [100.0, 0.0],
        "site_load_kw": [0.0, 50.0],
        "grid_export_limit_kw": 0.0,
        "grid_import_limit_kw": 100.0,
        "export_price_eur_per_kwh": 0.05,
        "import_price_eur_per_kwh": 0.25,
        "bess_coupling": "dc",
        "bess_energy_kwh": 150.0,
        "bess_power_kw": 80.0,
        "soc_min": 0.0,
        "soc_max": 1.0,
        "soc_init": 0.0,
    }
    res_z1 = simulate_cable_pooling_hybrid(params_zero_exp)
    res_z2 = simulate_cable_pooling_hybrid(params_zero_exp)
    assert res_z1 == res_z2  # exact determinism
    assert res_z1["conservation"]["all_balances_conserved"] is True
    assert res_z1["cable_pooling_kpis"]["connection_utilization_hybrid_pct"] == 0.0
    assert res_z1["cable_pooling_kpis"]["grid_connection_oversizing_ratio"] == 0.0
    assert res_z1["financial_summary"]["bess_value_uplift_eur"] > 0.0

    # Degenerate SoC window (soc_min == soc_max) matches baseline cleanly
    res_deg_soc = simulate_cable_pooling_hybrid(
        {
            "pv_dc_kw": [50.0, 20.0],
            "grid_export_limit_kw": 40.0,
            "export_price_eur_per_kwh": [0.05, 0.15],
            "bess_energy_kwh": 100.0,
            "bess_power_kw": 50.0,
            "soc_min": 0.5,
            "soc_max": 0.5,
            "soc_init": 0.5,
        }
    )
    assert res_deg_soc["conservation"]["all_balances_conserved"] is True
    assert res_deg_soc["financial_summary"]["bess_value_uplift_eur"] == 0.0


@pytest.mark.parametrize("coupling", ["ac", "dc"])
@pytest.mark.parametrize("bess_power_kw", [100.0, 200.0, 300.0])
def test_discharge_inversion_respects_sequential_bus_order_and_ecap(
    coupling: str, bess_power_kw: float
) -> None:
    """Export price > import price cannot bypass site-load offset on discharge."""
    # Step 0 has 100 kW site load (p_imp=0.10, p_exp=0.30); usable BESS energy is
    # 80 kWh (soc_min=0.1, soc_max=0.9, soc_init=0.9, 100 kWh nominal). Because
    # discharge must offset all 100 kW of site load before any surplus can be
    # exported, the 0.30 EUR/kWh export tier is unreachable even when power >= 200 kW.
    # Optimal dispatch waits to discharge all 80 kWh at step 1 (p_exp=0.20) -> 16.0 EUR.
    res = simulate_cable_pooling_hybrid(
        {
            "pv_dc_kw": [0.0, 0.0],
            "wind_ac_kw": [0.0, 0.0],
            "site_load_kw": [100.0, 0.0],
            "pv_inverter_ac_max_kw": 300.0,
            "eta_inverter": 1.0,
            "grid_export_limit_kw": 200.0,
            "grid_import_limit_kw": 200.0,
            "export_price_eur_per_kwh": [0.30, 0.20],
            "import_price_eur_per_kwh": [0.10, 0.20],
            "bess_coupling": coupling,
            "bess_energy_kwh": 100.0,
            "bess_power_kw": bess_power_kw,
            "soc_min": 0.1,
            "soc_max": 0.9,
            "soc_init": 0.9,
            "eta_charge": 1.0,
            "eta_discharge": 1.0,
        }
    )

    assert res["conservation"]["all_balances_conserved"] is True
    assert res["financial_summary"]["bess_value_uplift_eur"] == pytest.approx(
        16.0, abs=1e-9
    )
    assert res["timeseries"]["bess_ac_discharge_kw"] == pytest.approx(
        [0.0, 80.0], abs=1e-9
    )


def test_charge_inversion_respects_sequential_bus_order_and_ecap() -> None:
    """Import price < export price cannot bypass diverted wind export on charge."""
    # Step 0 has 100 kW wind export at p_exp=0.20 and p_imp=0.05. With e_cap=100 kWh
    # (even with 200 kW charge power), charging must divert all 100 kW of wind export
    # at 0.20 EUR/kWh before importing from the grid at 0.05 EUR/kWh. It must NOT
    # charge at step 0 to sell at step 1 (0.12); instead it stays idle in steps 0-1
    # and cycles step 2 (0.00) -> step 3 (0.30) for 30.0 EUR uplift (not 22.0 EUR).
    res = simulate_cable_pooling_hybrid(
        {
            "pv_dc_kw": [0.0, 0.0, 0.0, 0.0],
            "wind_ac_kw": [100.0, 0.0, 100.0, 0.0],
            "grid_export_limit_kw": 200.0,
            "grid_import_limit_kw": 200.0,
            "export_price_eur_per_kwh": [0.20, 0.12, 0.0, 0.30],
            "import_price_eur_per_kwh": [0.05, 0.12, 0.10, 0.30],
            "bess_coupling": "ac",
            "bess_energy_kwh": 100.0,
            "bess_power_kw": 200.0,
            "soc_min": 0.0,
            "soc_max": 1.0,
            "soc_init": 0.0,
            "eta_charge": 1.0,
            "eta_discharge": 1.0,
            "allow_grid_charging": True,
        }
    )

    assert res["conservation"]["all_balances_conserved"] is True
    assert res["financial_summary"]["bess_value_uplift_eur"] == pytest.approx(
        30.0, abs=1e-9
    )
    assert res["timeseries"]["bess_ac_charge_kw"] == pytest.approx(
        [0.0, 0.0, 100.0, 0.0], abs=1e-9
    )
    assert res["timeseries"]["bess_ac_discharge_kw"] == pytest.approx(
        [0.0, 0.0, 0.0, 100.0], abs=1e-9
    )


def test_pava_inverted_tier_crossing_only_when_net_profitable() -> None:
    """Crossing an unfavorable inner tier happens only when outer tier makes net gain > 0."""
    # Discharge inversion: load=100 @ p_imp=0.10, export @ p_exp=0.50, next step=0.20.
    # At s=150 kWh: crossing load (+10) + 50 kWh export (+25) = +35 > +30 waiting.
    res_cross_dis = simulate_cable_pooling_hybrid(
        {
            "pv_dc_kw": [0.0, 0.0],
            "wind_ac_kw": [0.0, 0.0],
            "site_load_kw": [100.0, 0.0],
            "grid_export_limit_kw": 200.0,
            "grid_import_limit_kw": 200.0,
            "export_price_eur_per_kwh": [0.50, 0.20],
            "import_price_eur_per_kwh": [0.10, 0.20],
            "bess_coupling": "ac",
            "bess_energy_kwh": 150.0,
            "bess_power_kw": 200.0,
            "soc_min": 0.0,
            "soc_max": 1.0,
            "soc_init": 1.0,
            "eta_charge": 1.0,
            "eta_discharge": 1.0,
            "allow_grid_charging": False,
        }
    )
    assert res_cross_dis["conservation"]["all_balances_conserved"] is True
    assert res_cross_dis["financial_summary"]["bess_value_uplift_eur"] == pytest.approx(
        35.0, abs=1e-9
    )
    assert res_cross_dis["timeseries"]["bess_ac_discharge_kw"] == pytest.approx(
        [150.0, 0.0], abs=1e-9
    )

    # Same parameters but s_init=100/150 (only 100 kWh stored, cannot reach export):
    # must NOT discharge into the 0.10 load tier; waits for step 1 (0.20) -> 20.0 EUR.
    res_block_dis = simulate_cable_pooling_hybrid(
        {
            "pv_dc_kw": [0.0, 0.0],
            "wind_ac_kw": [0.0, 0.0],
            "site_load_kw": [100.0, 0.0],
            "grid_export_limit_kw": 200.0,
            "grid_import_limit_kw": 200.0,
            "export_price_eur_per_kwh": [0.50, 0.20],
            "import_price_eur_per_kwh": [0.10, 0.20],
            "bess_coupling": "ac",
            "bess_energy_kwh": 150.0,
            "bess_power_kw": 200.0,
            "soc_min": 0.0,
            "soc_max": 1.0,
            "soc_init": 100.0 / 150.0,
            "eta_charge": 1.0,
            "eta_discharge": 1.0,
            "allow_grid_charging": False,
        }
    )
    assert res_block_dis["conservation"]["all_balances_conserved"] is True
    assert res_block_dis["financial_summary"]["bess_value_uplift_eur"] == pytest.approx(
        20.0, abs=1e-9
    )
    assert res_block_dis["timeseries"]["bess_ac_discharge_kw"] == pytest.approx(
        [0.0, 100.0], abs=1e-9
    )

    # Charge inversion: wind=100 @ p_exp=0.20, grid @ p_imp=0.05, next step=0.17.
    # With e_cap=150 and s=0: crossing 100 kW export (-20) + 50 kW grid (-2.5) = -22.5,
    # selling 150 at 0.17 (+25.5) -> +3.0 EUR net gain.
    res_cross_chg = simulate_cable_pooling_hybrid(
        {
            "pv_dc_kw": [0.0, 0.0],
            "wind_ac_kw": [100.0, 0.0],
            "grid_export_limit_kw": 200.0,
            "grid_import_limit_kw": 200.0,
            "export_price_eur_per_kwh": [0.20, 0.17],
            "import_price_eur_per_kwh": [0.05, 0.17],
            "bess_coupling": "ac",
            "bess_energy_kwh": 150.0,
            "bess_power_kw": 200.0,
            "soc_min": 0.0,
            "soc_max": 1.0,
            "soc_init": 0.0,
            "eta_charge": 1.0,
            "eta_discharge": 1.0,
            "allow_grid_charging": True,
        }
    )
    assert res_cross_chg["conservation"]["all_balances_conserved"] is True
    assert res_cross_chg["financial_summary"]["bess_value_uplift_eur"] == pytest.approx(
        3.0, abs=1e-9
    )
    assert res_cross_chg["timeseries"]["bess_ac_charge_kw"] == pytest.approx(
        [150.0, 0.0], abs=1e-9
    )
    assert res_cross_chg["timeseries"]["bess_ac_discharge_kw"] == pytest.approx(
        [0.0, 150.0], abs=1e-9
    )


# ---------------------------------------------------------------------------
# 4. >= 180 Randomized dominance & conservation fuzz trials (200 trials)
# ---------------------------------------------------------------------------
def test_randomized_dominance_and_conservation_fuzz_200_trials() -> None:
    """200 adversarial fuzz trials verify exact dominance, conservation, and bounds."""
    rng = random.Random(227_2026)

    for trial in range(200):
        n = rng.choice([4, 12, 24, 48])
        dt = rng.choice([0.25, 0.5, 1.0])
        coupling = "dc" if trial % 2 == 0 else "ac"

        scale = rng.choice([10.0, 100.0, 5_000.0, 100_000.0])
        eta_inv = rng.uniform(0.88, 1.0)
        eta_rect = rng.uniform(0.88, 1.0)
        pv_inv_ac_max = scale * rng.uniform(0.0, 1.2)
        if trial % 17 == 0:
            pv_inv_ac_max = 0.0  # extreme 0 inverter cap

        pv_dc = [
            0.0 if rng.random() < 0.35 else scale * rng.uniform(0.0, 1.8)
            for _ in range(n)
        ]
        wind_ac = [
            0.0 if rng.random() < 0.25 else scale * rng.uniform(0.0, 1.4)
            for _ in range(n)
        ]
        g_exp_lim = [scale * rng.uniform(0.1, 1.3) for _ in range(n)]
        if trial % 19 == 0:
            g_exp_lim = [0.0] * n
        g_imp_lim = [scale * rng.uniform(0.2, 1.5) for _ in range(n)]

        # Construct guaranteed-feasible site load
        site_load: list[float] = []
        inv_dc_max = pv_inv_ac_max / eta_inv
        for t in range(n):
            pv_ac_avail = eta_inv * min(pv_dc[t], inv_dc_max)
            max_feas_load = pv_ac_avail + wind_ac[t] + g_imp_lim[t]
            if rng.random() < 0.4:
                site_load.append(0.0)
            else:
                site_load.append(max_feas_load * rng.uniform(0.0, 0.85))

        # Mix positive, zero, negative, and asymmetric prices
        p_exp = [rng.uniform(-0.15, 0.35) for _ in range(n)]
        if trial % 11 == 0:
            p_exp = [-rng.uniform(0.01, 0.20) for _ in range(n)]
        elif trial % 13 == 0:
            const_p = rng.uniform(-0.05, 0.20)
            p_exp = [const_p] * n

        if rng.random() < 0.7:
            p_imp = [p + rng.uniform(0.0, 0.12) for p in p_exp]
        else:
            # Occasionally allow exotic import < export or negative import
            p_imp = [rng.uniform(-0.10, 0.40) for _ in range(n)]

        bess_energy = scale * rng.uniform(0.0, 4.0)
        bess_chg_p = scale * rng.uniform(0.0, 1.2)
        bess_dis_p = scale * rng.uniform(0.0, 1.2)
        soc_min = rng.uniform(0.0, 0.3)
        soc_max = rng.uniform(soc_min, 1.0)
        soc_init = rng.uniform(soc_min, soc_max)

        demand_chg = rng.choice([0.0, 0.0, 5.0, 25.0])
        exp_demand_chg = rng.choice([0.0, 0.0, 0.0, 4.0])
        deg_cost = rng.choice([0.0, 0.0, 0.01, 0.08])

        params: dict[str, Any] = {
            "pv_dc_kw": pv_dc,
            "wind_ac_kw": wind_ac,
            "site_load_kw": site_load,
            "pv_inverter_ac_max_kw": pv_inv_ac_max,
            "eta_inverter": eta_inv,
            "eta_inverter_rectifier": eta_rect,
            "grid_export_limit_kw": g_exp_lim,
            "grid_import_limit_kw": g_imp_lim,
            "export_price_eur_per_kwh": p_exp,
            "import_price_eur_per_kwh": p_imp,
            "step_hours": dt,
            "bess_coupling": coupling,
            "bess_energy_kwh": bess_energy,
            "bess_charge_power_kw": bess_chg_p,
            "bess_discharge_power_kw": bess_dis_p,
            "soc_min": soc_min,
            "soc_max": soc_max,
            "soc_init": soc_init,
            "eta_charge": rng.uniform(0.85, 1.0),
            "eta_discharge": rng.uniform(0.85, 1.0),
            "eta_dc_dc": rng.uniform(0.92, 1.0),
            "degradation_cost_eur_per_kwh": deg_cost,
            "demand_charge_eur_per_kw": demand_chg,
            "export_demand_charge_eur_per_kw": exp_demand_chg,
            "allow_grid_charging": rng.choice([True, False]),
            "allow_dc_bess_ac_charge": rng.choice([True, False]),
            "allow_economic_curtailment": rng.choice([True, False]),
            "enforce_terminal_soc": rng.choice([True, False]),
            "grid_expansion_capex_eur_per_kw": rng.uniform(0.0, 500.0),
        }

        res = simulate_cable_pooling_hybrid(params)
        fin = res["financial_summary"]
        cons = res["conservation"]
        ts = res["timeseries"]
        meta = res["metadata"]

        # 1. Exact baseline-delta dominance
        rev_scale = max(
            1.0,
            abs(fin["hybrid_net_revenue_eur"]),
            abs(fin["baseline_no_bess_net_revenue_eur"]),
        )
        assert fin["hybrid_net_revenue_eur"] >= (
            fin["baseline_no_bess_net_revenue_eur"] - _tol(rev_scale)
        ), f"Dominance failed on trial {trial}"

        # 2. Exact conservation of DC bus, AC bus, PV DC, Wind AC, and BESS SoC
        assert cons["all_balances_conserved"] is True, (
            f"Conservation failed on trial {trial}: {cons}"
        )

        # 3. Independent net-revenue audit using math.fsum
        audit_rev = math.fsum(ts["net_revenue_eur"]) - fin["demand_charge_eur"]
        assert audit_rev == pytest.approx(
            fin["hybrid_net_revenue_eur"], abs=_tol(rev_scale)
        )

        # 4. Per-step physical constraints
        p_tol = _tol(max(scale, 1.0))
        e_tol = _tol(max(bess_energy, 1.0))
        for t in range(n):
            assert -p_tol <= ts["grid_export_kw"][t] <= g_exp_lim[t] + p_tol
            assert -p_tol <= ts["grid_import_kw"][t] <= g_imp_lim[t] + p_tol
            assert (
                meta["soc_min_kwh"] - e_tol
                <= ts["bess_soc_kwh"][t]
                <= (meta["soc_max_kwh"] + e_tol)
            )
            assert ts["inverter_dc_input_kw"][t] <= inv_dc_max + p_tol
            assert ts["bess_dc_charge_kw"][t] <= bess_chg_p + p_tol
            assert ts["bess_dc_discharge_kw"][t] <= bess_dis_p + p_tol
            assert ts["curtailed_inverter_kw"][t] >= -p_tol
            assert ts["curtailed_grid_kw"][t] >= -p_tol
            assert ts["curtailed_negative_price_kw"][t] >= -p_tol

        if params["enforce_terminal_soc"]:
            assert meta["soc_final_kwh"] >= meta["soc_init_kwh"] - e_tol


# ---------------------------------------------------------------------------
# 5. Annual 8,760h & 15-min 35,040-step utility-scale (100 MW / 400 MWh) runs
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("coupling", ["dc", "ac"])
def test_utility_scale_8760h_hourly_zero_drift(coupling: str) -> None:
    """100 MW / 400 MWh utility-scale 8,760-hour run with zero conservation drift."""
    n = 8_760
    pv_dc = [0.0] * n
    wind_ac = [0.0] * n
    g_exp_lim = [0.0] * n
    prices = [0.0] * n

    for t in range(n):
        hod = t % 24
        doy = t // 24
        seasonal = 0.65 + 0.35 * math.sin(2.0 * math.pi * (doy - 80) / 365.0)
        solar_shape = max(0.0, math.sin(math.pi * (hod - 6) / 12.0))
        pv_dc[t] = 120_000.0 * seasonal * solar_shape  # 120 MWp DC
        wind_ac[t] = 80_000.0 * (
            0.45 + 0.35 * math.cos(2.0 * math.pi * t / 53.0)
        )  # up to 64 MW wind
        # Non-firm ATR85 feeder: 100 MW nominal, drops to 75 MW midday congestion
        g_exp_lim[t] = 75_000.0 if 11 <= hod <= 14 else 100_000.0
        # EPEX-like duck curve with negative solar midday prices in summer
        base_p = 0.065 - 0.055 * solar_shape + 0.06 * (1.0 if 17 <= hod <= 21 else 0.0)
        if 11 <= hod <= 14 and seasonal > 0.85:
            base_p = -0.03
        prices[t] = base_p

    res = simulate_cable_pooling_hybrid(
        {
            "pv_dc_kw": pv_dc,
            "wind_ac_kw": wind_ac,
            "pv_inverter_ac_max_kw": 90_000.0,  # 90 MW AC inverter (1.33 DC/AC)
            "eta_inverter": 0.98,
            "grid_export_limit_kw": g_exp_lim,
            "export_price_eur_per_kwh": prices,
            "step_hours": 1.0,
            "bess_coupling": coupling,
            "bess_energy_kwh": 400_000.0,  # 400 MWh
            "bess_power_kw": 100_000.0,  # 100 MW
            "soc_min": 0.1,
            "soc_max": 0.9,
            "soc_init": 0.1,
            "eta_charge": 0.95,
            "eta_discharge": 0.95,
            "grid_expansion_capex_eur_per_kw": 300.0,
            "pv_installed_kwp": 120_000.0,
            "wind_installed_kw": 80_000.0,
        }
    )

    assert res["conservation"]["all_balances_conserved"] is True
    assert res["financial_summary"]["bess_value_uplift_eur"] > 0.0
    assert res["energy_summary"]["recovered_curtailment_mwh"] > 0.0
    assert res["financial_summary"]["negative_price_loss_avoided_eur"] > 0.0
    assert res["cable_pooling_kpis"][
        "grid_connection_oversizing_ratio"
    ] == pytest.approx(2.0)
    assert res["cable_pooling_kpis"]["avoided_grid_expansion_capex_eur"] > 0.0
    assert res["metadata"]["steps"] == 8_760


def test_utility_scale_35040_15min_mtu_zero_drift() -> None:
    """100 MW / 400 MWh 35,040-step (15-min MTU) annual run with zero drift."""
    n = 35_040
    pv_dc = [0.0] * n
    wind_ac = [0.0] * n
    g_exp_lim = [0.0] * n
    prices = [0.0] * n

    for t in range(n):
        hod = (t % 96) * 0.25
        solar_shape = max(0.0, math.sin(math.pi * (hod - 6.0) / 12.0))
        pv_dc[t] = 130_000.0 * solar_shape
        wind_ac[t] = 70_000.0 * (0.4 + 0.35 * math.sin(2.0 * math.pi * t / 192.0))
        g_exp_lim[t] = 80_000.0 if 11.0 <= hod < 15.0 else 100_000.0
        prices[t] = (
            -0.025 if 12.0 <= hod < 14.0 else (0.14 if 18.0 <= hod < 21.0 else 0.055)
        )

    res = simulate_cable_pooling_hybrid(
        {
            "pv_dc_kw": pv_dc,
            "wind_ac_kw": wind_ac,
            "pv_inverter_ac_max_kw": 95_000.0,
            "eta_inverter": 0.98,
            "grid_export_limit_kw": g_exp_lim,
            "export_price_eur_per_kwh": prices,
            "step_hours": 0.25,
            "bess_coupling": "dc",
            "bess_energy_kwh": 400_000.0,
            "bess_power_kw": 100_000.0,
            "soc_min": 0.1,
            "soc_max": 0.9,
            "soc_init": 0.1,
            "eta_charge": 0.95,
            "eta_discharge": 0.95,
            "allow_grid_charging": True,
        }
    )

    assert res["conservation"]["all_balances_conserved"] is True
    assert res["metadata"]["steps"] == 35_040
    assert res["energy_summary"]["pv_dc_clipped_recovered_mwh"] > 0.0
    assert res["energy_summary"]["recovered_curtailment_mwh"] > 0.0
    assert res["financial_summary"]["bess_value_uplift_eur"] > 0.0


# ---------------------------------------------------------------------------
# 6. Strict input validation errors
# ---------------------------------------------------------------------------
def _valid_base() -> dict[str, Any]:
    return {
        "pv_dc_kw": [50.0, 50.0],
        "wind_ac_kw": [20.0, 20.0],
        "grid_export_limit_kw": 60.0,
        "export_price_eur_per_kwh": [0.05, 0.15],
        "bess_energy_kwh": 100.0,
        "bess_power_kw": 50.0,
    }


@pytest.mark.parametrize(
    "bad_override",
    [
        {"pv_dc_kw": None, "wind_ac_kw": None},
        {"pv_dc_kw": []},
        {"pv_dc_kw": "not-a-series"},
        {"pv_dc_kw": [50.0, float("nan")]},
        {"pv_dc_kw": [50.0, float("inf")]},
        {"pv_dc_kw": [50.0, -1.0]},
        {"pv_dc_kw": [True, 50.0]},
        {"wind_ac_kw": [10.0]},  # mismatched length
        {"site_load_kw": [10.0]},  # mismatched length
        {"site_load_kw": [-5.0, 0.0]},
        {"grid_export_limit_kw": None},
        {"grid_export_limit_kw": -10.0},
        {"grid_export_limit_kw": True},
        {"grid_export_limit_kw": [50.0]},  # mismatched length
        {"grid_import_limit_kw": -1.0},
        {"export_price_eur_per_kwh": None},
        {"export_price_eur_per_kwh": float("nan")},
        {"export_price_eur_per_kwh": [0.1, float("-inf")]},
        {"import_price_eur_per_kwh": [0.1]},  # mismatched length
        {"step_hours": 0.0},
        {"step_hours": -0.25},
        {"step_hours": False},
        {"eta_inverter": 0.0},
        {"eta_inverter": 1.05},
        {"eta_inverter_rectifier": 0.0},
        {"eta_charge": 0.0},
        {"eta_discharge": 1.1},
        {"eta_dc_dc": -0.5},
        {"pv_inverter_ac_max_kw": -1.0},
        {"bess_coupling": "hybrid"},
        {"bess_energy_kwh": -10.0},
        {"bess_power_kw": -10.0},
        {"bess_charge_power_kw": -1.0},
        {"bess_discharge_power_kw": -1.0},
        {"soc_min": -0.1},
        {"soc_max": 1.1},
        {"soc_min": 0.8, "soc_max": 0.2},
        {"soc_min": 0.2, "soc_max": 0.8, "soc_init": 0.1},
        {"soc_min": 0.2, "soc_max": 0.8, "soc_init": 0.9},
        {"degradation_cost_eur_per_kwh": -0.01},
        {"demand_charge_eur_per_kw": -1.0},
        {"export_demand_charge_eur_per_kw": -1.0},
        {"grid_expansion_capex_eur_per_kw": -100.0},
        {"pv_installed_kwp": -10.0},
        {"wind_installed_kw": -10.0},
        {"allow_grid_charging": 1},
        {"allow_dc_bess_ac_charge": "yes"},
        {"allow_economic_curtailment": 0},
        {"enforce_terminal_soc": "no"},
    ],
)
def test_validation_rejects_invalid_inputs(bad_override: dict[str, Any]) -> None:
    """Every malformed, out-of-range, non-finite, or bool-masquerading input raises ValueError."""
    params = {**_valid_base(), **bad_override}
    with pytest.raises(ValueError):
        simulate_cable_pooling_hybrid(params)


def test_validation_rejects_non_mapping_and_infeasible_load() -> None:
    """Non-mapping params and infeasible site loads exceeding grid import cap raise ValueError."""
    with pytest.raises(ValueError, match="mapping"):
        simulate_cable_pooling_hybrid([1, 2, 3])  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="Infeasible site_load_kw"):
        simulate_cable_pooling_hybrid(
            {
                "pv_dc_kw": [0.0, 0.0],
                "wind_ac_kw": [10.0, 10.0],
                "site_load_kw": [100.0, 100.0],
                "grid_export_limit_kw": 50.0,
                "grid_import_limit_kw": 50.0,  # 10 wind + 50 grid = 60 < 100 load
                "export_price_eur_per_kwh": 0.05,
            }
        )
