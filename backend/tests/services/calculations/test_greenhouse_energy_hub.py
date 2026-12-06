"""Unit, conservation, fuzz, and full-year reconciliation tests for greenhouse_energy_hub."""

from __future__ import annotations

import math
import random
import time
from typing import Any

import pytest

from app.services.calculations.greenhouse_energy_hub import (
    compute_greenhouse_thermal_demand,
    compute_heat_pump_cop,
    compute_par_dli_schedule,
    simulate_greenhouse_energy_hub,
)


def _diurnal_weather_and_prices(
    n_steps: int,
    step_hours: float = 1.0,
) -> tuple[list[float], list[float], list[float]]:
    """Generate deterministic Dutch seasonal weather and volatile EPEX prices."""
    outdoor: list[float] = []
    solar: list[float] = []
    elec: list[float] = []
    for t in range(n_steps):
        hour_total = t * step_hours
        hod = hour_total % 24.0
        day_of_year = (hour_total / 24.0) % 365.0
        season = math.sin(2.0 * math.pi * (day_of_year - 80.0) / 365.0)

        t_out = 9.0 + 7.5 * season + 3.5 * math.sin(2.0 * math.pi * (hod - 9.0) / 24.0)
        sun_elev = max(0.0, math.sin(math.pi * (hod - 6.0) / 12.0))
        irr = sun_elev * (320.0 + 260.0 * max(-0.6, season))

        # Volatile EPEX price: evening peak, midday solar dip (sometimes negative)
        price = (
            0.095
            + 0.085 * math.sin(2.0 * math.pi * (hod - 15.0) / 24.0)
            - 0.09 * (sun_elev**2) * max(0.0, season + 0.3)
        )
        # Inject periodic high evening peaks and occasional negative midday hours
        if 17.0 <= hod < 20.0:
            price += 0.14
        if 12.0 <= hod < 14.0 and int(day_of_year) % 4 == 0:
            price = -0.04
        outdoor.append(t_out)
        solar.append(max(0.0, irr))
        elec.append(price)
    return outdoor, solar, elec


# ---------------------------------------------------------------------------
# 1. Thermal Envelope & Night Screen U-Value Reduction
# ---------------------------------------------------------------------------
def test_thermal_envelope_exact_physics_and_screen_reduction() -> None:
    # Step 0: night (solar=0 -> screen deployed), Step 1: sunny day (screen open)
    payload: dict[str, Any] = {
        "step_hours": 1.0,
        "outdoor_temp_c": [0.0, 5.0, 30.0],
        "solar_irradiance_w_m2": [0.0, 300.0, 500.0],
        "indoor_temp_setpoint_c": [20.0, 22.0, 20.0],
        "led_kw": [200.0, 0.0, 0.0],
        "led_heat_fraction": 0.85,
        "greenhouse": {
            "floor_area_m2": 10_000.0,
            "average_height_m": 5.0,
            "cover_u_value_w_m2k": 6.0,
            "cover_area_ratio": 1.0,
            "screen_u_reduction": 0.40,
            "screen_irradiance_threshold_w_m2": 15.0,
            "solar_transmittance": 0.75,
            "air_changes_per_hour": 0.5,
            "air_density_kg_m3": 1.2,
            "air_specific_heat_kj_kgk": 1.005,
        },
    }
    res = compute_greenhouse_thermal_demand(payload)
    assert res["screen_deployed"] == [True, False, False]
    assert res["effective_u_value_w_m2k"][0] == pytest.approx(3.6, rel=1e-12)
    assert res["effective_u_value_w_m2k"][1] == pytest.approx(6.0, rel=1e-12)

    # Hand-check Step 0 (night, dT=20K, U_eff=3.6, LED=200kW * 0.85 = 170 kW_th):
    env_0 = 3.6 * 10_000.0 * 20.0 / 1000.0  # 720.0 kW
    vent_0 = (0.5 * 10_000.0 * 5.0 * 1.2 * 1.005 / 3600.0) * 20.0  # 167.5 kW
    gross_0 = env_0 + vent_0  # 887.5 kW
    net_0 = gross_0 - 170.0  # 717.5 kW
    assert res["gross_heat_demand_kw"][0] == pytest.approx(gross_0, rel=1e-12)
    assert res["led_heat_gain_kw"][0] == pytest.approx(170.0, rel=1e-12)
    assert res["heat_demand_kw"][0] == pytest.approx(net_0, rel=1e-12)

    # Hand-check Step 1 (day, dT=17K, U=6.0, solar=300*0.75*10000/1000=2250 kW > loss -> 0):
    assert res["gross_heat_demand_kw"][1] == 0.0
    assert res["heat_demand_kw"][1] == 0.0
    # Step 2 (hot outdoor temp > setpoint): clamped to 0.0
    assert res["heat_demand_kw"][2] == 0.0

    # Compare against no-screen (screen_u_reduction = 0.0)
    payload_no_screen = {
        **payload,
        "greenhouse": {**payload["greenhouse"], "screen_u_reduction": 0.0},
    }
    res_no_screen = compute_greenhouse_thermal_demand(payload_no_screen)
    assert res["heat_demand_kw"][0] < res_no_screen["heat_demand_kw"][0]
    assert res_no_screen["heat_demand_kw"][0] - res["heat_demand_kw"][
        0
    ] == pytest.approx((6.0 - 3.6) * 10_000.0 * 20.0 / 1000.0, rel=1e-12)


def test_thermal_envelope_explicit_screen_override() -> None:
    res = compute_greenhouse_thermal_demand(
        {
            "outdoor_temp_c": [0.0, 0.0],
            "solar_irradiance_w_m2": [0.0, 0.0],
            "screen_deployed": [True, False],
            "greenhouse": {"cover_u_value_w_m2k": 5.0, "screen_u_reduction": 0.5},
        }
    )
    assert res["screen_deployed"] == [True, False]
    assert res["effective_u_value_w_m2k"] == [2.5, 5.0]
    assert res["heat_demand_kw"][0] < res["heat_demand_kw"][1]


# ---------------------------------------------------------------------------
# 2. Heat Pump COP Model
# ---------------------------------------------------------------------------
def test_heat_pump_cop_fixed_and_ambient_carnot_bounds() -> None:
    # Fixed mode (including e-boiler cop=0.99)
    assert compute_heat_pump_cop(-10.0, cop_nominal=0.99, use_ambient_cop=False) == 0.99

    # Ambient Carnot mode: exact cop_nominal at ref_outdoor_temp_c=7.0
    cop_ref = compute_heat_pump_cop(
        7.0, cop_nominal=3.5, use_ambient_cop=True, cop_min=1.5, cop_max=6.0
    )
    assert cop_ref == pytest.approx(3.5, rel=1e-12)

    cop_cold = compute_heat_pump_cop(
        -5.0, cop_nominal=3.5, use_ambient_cop=True, cop_min=1.5, cop_max=6.0
    )
    cop_warm = compute_heat_pump_cop(
        18.0, cop_nominal=3.5, use_ambient_cop=True, cop_min=1.5, cop_max=6.0
    )
    assert 1.5 <= cop_cold < cop_ref < cop_warm <= 6.0

    # Extreme temperatures hit bounds cleanly
    assert (
        compute_heat_pump_cop(
            -60.0, cop_nominal=3.5, use_ambient_cop=True, cop_min=1.5, cop_max=6.0
        )
        == 1.5
    )
    assert (
        compute_heat_pump_cop(
            42.0, cop_nominal=3.5, use_ambient_cop=True, cop_min=1.5, cop_max=6.0
        )
        == 6.0
    )


# ---------------------------------------------------------------------------
# 3. Agronomic PAR / DLI & Price-Responsive Photoperiod Shifting
# ---------------------------------------------------------------------------
def test_par_dli_conversion_and_price_responsive_lighting_savings() -> None:
    # 24h dark winter day: solar = 0, varying electricity prices across photoperiod [4, 22)
    prices = [0.20] * 24
    # Make hours 4..9 cheap (0.04 EUR/kWh), 10..15 medium (0.12), 16..21 expensive (0.30)
    for h in range(4, 10):
        prices[h] = 0.04
    for h in range(10, 16):
        prices[h] = 0.12
    for h in range(16, 22):
        prices[h] = 0.30

    res = compute_par_dli_schedule(
        {
            "step_hours": 1.0,
            "solar_irradiance_w_m2": [0.0] * 24,
            "elec_price_eur_per_kwh": prices,
            "greenhouse": {"floor_area_m2": 10_000.0, "solar_transmittance": 0.75},
            "lighting": {
                "led_max_kw": 1_000.0,
                "led_ppe_umol_per_j": 3.2,
                "dli_target_mol_m2_day": 11.52,  # Exact 10,000 kWh_e = 10h @ 1000 kW
                "photoperiod_start_hour": 4.0,
                "photoperiod_end_hour": 22.0,
            },
        }
    )
    # Exact analytical energy required: 11.52 * 10000 / (3.6 * 3.2) = 10,000 kWh
    assert res["baseline_lighting_elec_kwh"] == pytest.approx(10_000.0, rel=1e-12)
    assert res["flexible_lighting_elec_kwh"] == pytest.approx(10_000.0, rel=1e-12)
    assert res["daily_baseline_dli_mol_m2_day"][0] == pytest.approx(11.52, rel=1e-12)
    assert res["daily_flexible_dli_mol_m2_day"][0] == pytest.approx(11.52, rel=1e-12)
    assert res["baseline_dli_satisfaction_rate"] == 1.0
    assert res["flexible_dli_satisfaction_rate"] == 1.0

    # Flexible schedule must put 1000 kW into the 6 cheapest hours (4..9) + 4 medium hours (10..13), 0 in peak (16..21)
    flex_led = res["flexible_led_kw"]
    assert all(flex_led[h] == 0.0 for h in [0, 1, 2, 3, 22, 23])
    assert all(flex_led[h] == pytest.approx(1_000.0, rel=1e-12) for h in range(4, 10))
    assert all(flex_led[h] == 0.0 for h in range(16, 22))

    # Strict cost savings
    expected_flex_cost = 6 * 1000.0 * 0.04 + 4 * 1000.0 * 0.12  # 240 + 480 = 720 EUR
    assert res["flexible_lighting_cost_eur"] == pytest.approx(
        expected_flex_cost, rel=1e-12
    )
    assert res["flexible_lighting_cost_eur"] < res["baseline_lighting_cost_eur"]
    assert res["lighting_cost_savings_eur"] == pytest.approx(
        res["baseline_lighting_cost_eur"] - expected_flex_cost, rel=1e-12
    )


def test_par_dli_wraparound_photoperiod_solar_surplus_and_capacity_cap() -> None:
    # Day 0: sunny summer day -> solar DLI exceeds target, zero LED needed
    # Day 1: dark winter day with tiny led_max_kw -> capped below target
    solar = [600.0 if 6 <= h < 18 else 0.0 for h in range(24)] + [0.0] * 24
    prices = [0.05 if h < 6 or h >= 22 else 0.25 for h in range(24)] * 2

    res = compute_par_dli_schedule(
        {
            "step_hours": 1.0,
            "solar_irradiance_w_m2": solar,
            "elec_price_eur_per_kwh": prices,
            "greenhouse": {"floor_area_m2": 10_000.0, "solar_transmittance": 0.75},
            "lighting": {
                "led_max_kw": 200.0,
                "led_ppe_umol_per_j": 3.0,
                "dli_target_mol_m2_day": 15.0,
                "photoperiod_start_hour": 22.0,  # Wraparound window [22, 24) U [0, 12)
                "photoperiod_end_hour": 12.0,
            },
        }
    )
    # Solar PPFD at 600 W/m2 = 600 * 0.45 * 0.75 * 4.57 = 925.425 umol/(m2*s)
    assert res["solar_ppfd_umol_m2s"][10] == pytest.approx(
        600.0 * 0.45 * 0.75 * 4.57, rel=1e-12
    )
    # Day 0 needs zero LED
    assert all(p == 0.0 for p in res["baseline_led_kw"][:24])
    assert all(p == 0.0 for p in res["flexible_led_kw"][:24])
    # Day 1 has 14 photoperiod hours * 200 kW = 2800 kWh max -> DLI < 15 -> 1/2 days satisfied
    assert res["baseline_dli_satisfaction_rate"] == pytest.approx(0.5, rel=1e-12)
    assert res["flexible_dli_satisfaction_rate"] == pytest.approx(0.5, rel=1e-12)
    # Outside wraparound photoperiod [12..21] on day 1 must be 0
    assert all(res["flexible_led_kw"][24 + h] == 0.0 for h in range(12, 22))
    assert all(
        res["flexible_led_kw"][24 + h] == pytest.approx(200.0, rel=1e-12)
        for h in [0, 1, 2, 22, 23]
    )


def test_par_dli_full_24h_photoperiod_with_negative_prices() -> None:
    prices = [-0.08 if h in (2, 3, 4) else 0.15 for h in range(24)]
    res = compute_par_dli_schedule(
        {
            "step_hours": 1.0,
            "solar_irradiance_w_m2": [0.0] * 24,
            "elec_price_eur_per_kwh": prices,
            "greenhouse": {"floor_area_m2": 10_000.0},
            "lighting": {
                "led_max_kw": 1_000.0,
                "led_ppe_umol_per_j": 3.2,
                "dli_target_mol_m2_day": 3.456,  # Exact 3,000 kWh = 3h @ 1000 kW
                "photoperiod_start_hour": 0.0,
                "photoperiod_end_hour": 24.0,
            },
        }
    )
    assert res["flexible_lighting_cost_eur"] == pytest.approx(-240.0, rel=1e-12)
    assert res["flexible_lighting_cost_eur"] < res["baseline_lighting_cost_eur"]


# ---------------------------------------------------------------------------
# 4. CHP Spark-Spread, Flue CO2 Coupling, & Coupled CHP+HP Mode
# ---------------------------------------------------------------------------
def test_chp_spark_spread_export_flue_co2_and_heat_dumping() -> None:
    # Warm sunny afternoon (0 heat demand) with high EPEX price -> CHP runs for
    # electricity export + CO2, charges buffer, dumps remaining heat.
    res = simulate_greenhouse_energy_hub(
        {
            "step_hours": 1.0,
            "outdoor_temp_c": [25.0] * 6,
            "solar_irradiance_w_m2": [500.0] * 6,
            "elec_price_eur_per_kwh": [0.35] * 6,
            "gas_price_eur_per_kwh": 0.05,
            "co2_demand_kg_per_hour": 200.0,
            "lighting": {"led_max_kw": 0.0, "dli_target_mol_m2_day": 0.0},
            "chp": {
                "p_elec_max_kw": 1_000.0,
                "eta_elec": 0.42,
                "eta_th": 0.48,
                "gas_co2_kg_per_kwh_fuel": 0.202,
                "flue_co2_capture_eff": 0.85,
                "om_eur_per_kwh_e": 0.015,
            },
            "thermal_buffer": {
                "capacity_kwh_th": 2_000.0,
                "max_charge_kw_th": 1_000.0,
                "max_discharge_kw_th": 1_000.0,
                "standby_loss_per_hour": 0.002,
                "soc_min": 0.05,
                "soc_max": 0.95,
                "soc_init": 0.05,
            },
            "co2": {"pure_co2_eur_per_kg": 0.25},
        }
    )
    fk = res["flexible"]["kpis"]
    bk = res["baseline"]["kpis"]
    ts = res["flexible"]["timeseries"]

    assert res["conservation"]["all_balanced"] is True
    assert all(p == pytest.approx(1_000.0, rel=1e-12) for p in ts["chp_elec_kw"])
    assert fk["spark_spread_export_revenue_eur"] > 0.0
    assert fk["co2_from_chp_kg"] == pytest.approx(1_200.0, rel=1e-12)
    assert fk["co2_purchased_kg"] == pytest.approx(0.0, abs=1e-12)
    assert res["deltas"]["pure_co2_avoided_kg"] == pytest.approx(1_200.0, rel=1e-12)
    assert fk["total_buffer_charge_kwh"] > 0.0
    assert fk["total_heat_dumped_kwh"] > 0.0
    assert fk["net_cost_eur"] < bk["net_cost_eur"]


def test_chp_co2_driven_operation_and_capped_pure_co2_shortfall() -> None:
    # Gas 0.07, eta_e=0.42, om=0.015 -> c_gross = 0.1817 EUR/kWh_e
    # Elec price = 0.16 < 0.1817 (negative spark spread alone!),
    # BUT pure CO2 = 0.30 EUR/kg -> CO2 credit ~ 0.1226 EUR/kWh_e -> net = -0.1009 < 0!
    # Also test max_pure_co2_kg_per_hour cap so baseline has CO2 shortfall while CHP covers more.
    res = simulate_greenhouse_energy_hub(
        {
            "step_hours": 1.0,
            "outdoor_temp_c": [25.0] * 4,
            "solar_irradiance_w_m2": [400.0] * 4,
            "elec_price_eur_per_kwh": [0.16] * 4,
            "gas_price_eur_per_kwh": 0.07,
            "co2_demand_kg_per_hour": 150.0,
            "lighting": {"led_max_kw": 0.0, "dli_target_mol_m2_day": 0.0},
            "chp": {
                "p_elec_max_kw": 1_000.0,
                "eta_elec": 0.42,
                "eta_th": 0.48,
                "gas_co2_kg_per_kwh_fuel": 0.202,
                "flue_co2_capture_eff": 0.85,
                "om_eur_per_kwh_e": 0.015,
            },
            "co2": {"pure_co2_eur_per_kg": 0.30, "max_pure_co2_kg_per_hour": 150.0},
        }
    )
    ts = res["flexible"]["timeseries"]
    r_co2 = (0.202 * 0.85) / 0.42
    expected_chp_e = 150.0 / r_co2  # Stops right at CO2 demand breakpoint!
    assert all(p == pytest.approx(expected_chp_e, rel=1e-9) for p in ts["chp_elec_kw"])
    assert (
        res["flexible"]["kpis"]["net_cost_eur"]
        < res["baseline"]["kpis"]["net_cost_eur"]
    )
    assert res["conservation"]["all_balanced"] is True

    # Now cap pure CO2 below demand so baseline has shortfall while profitable CHP eliminates it
    res_cap = simulate_greenhouse_energy_hub(
        {
            "step_hours": 1.0,
            "outdoor_temp_c": [25.0] * 4,
            "solar_irradiance_w_m2": [400.0] * 4,
            "elec_price_eur_per_kwh": [0.30] * 4,
            "gas_price_eur_per_kwh": 0.05,
            "co2_demand_kg_per_hour": 200.0,
            "lighting": {"led_max_kw": 0.0, "dli_target_mol_m2_day": 0.0},
            "chp": {"p_elec_max_kw": 600.0},
            "co2": {"pure_co2_eur_per_kg": 0.25, "max_pure_co2_kg_per_hour": 80.0},
        }
    )
    assert res_cap["baseline"]["kpis"]["co2_shortfall_kg"] == pytest.approx(480.0)
    assert res_cap["baseline"]["kpis"]["co2_enrichment_coverage"] == pytest.approx(0.4)
    assert res_cap["flexible"]["kpis"]["co2_shortfall_kg"] == pytest.approx(0.0)
    assert res_cap["flexible"]["kpis"]["co2_enrichment_coverage"] == pytest.approx(1.0)
    assert res_cap["deltas"]["co2_enrichment_coverage_delta"] == pytest.approx(0.6)
    assert res_cap["conservation"]["all_balanced"] is True


def test_coupled_chp_directly_powering_heat_pump_beats_boiler() -> None:
    # Wide import/export spread: p_imp=0.35 (grid HP too costly), p_exp=0.02 (export CHP too costly),
    # gas=0.08 (boiler=0.0842 EUR/kWh_th), but CHP directly powering HP costs ~0.0443 EUR/kWh_th!
    res = simulate_greenhouse_energy_hub(
        {
            "step_hours": 1.0,
            "outdoor_temp_c": [0.0] * 6,
            "solar_irradiance_w_m2": [0.0] * 6,
            "elec_price_eur_per_kwh": [0.35] * 6,
            "elec_export_price_eur_per_kwh": [0.02] * 6,
            "gas_price_eur_per_kwh": 0.08,
            "greenhouse": {"co2_dosing_g_per_m2_h": 10.0},
            "lighting": {"led_max_kw": 0.0, "dli_target_mol_m2_day": 0.0},
            "chp": {"p_elec_max_kw": 500.0, "eta_elec": 0.42, "eta_th": 0.48},
            "heat_pump": {"max_th_kw": 1_500.0, "cop_nominal": 3.5},
        }
    )
    fk = res["flexible"]["kpis"]
    bk = res["baseline"]["kpis"]
    assert fk["total_chp_elec_kwh"] > 0.0
    assert fk["total_hp_th_kwh"] > 0.0
    assert fk["total_grid_import_kwh"] == pytest.approx(0.0, abs=1e-9)
    assert fk["total_grid_export_kwh"] == pytest.approx(0.0, abs=1e-9)
    assert fk["net_cost_eur"] < bk["net_cost_eur"]
    assert res["conservation"]["all_balanced"] is True


# ---------------------------------------------------------------------------
# 5. Heat Pump Dispatch on Negative/Low Prices & Thermal Buffer Arbitrage
# ---------------------------------------------------------------------------
def test_hp_negative_price_charges_buffer_and_displaces_peak_boiler() -> None:
    # Hours 0..3: negative EPEX price (-0.06 EUR/kWh) -> HP heats greenhouse AND charges buffer
    # Hours 4..7: expensive EPEX price (0.35 EUR/kWh) -> buffer discharges to displace gas boiler
    prices = [-0.06] * 4 + [0.35] * 4
    res = simulate_greenhouse_energy_hub(
        {
            "step_hours": 1.0,
            "outdoor_temp_c": [2.0] * 8,
            "solar_irradiance_w_m2": [0.0] * 8,
            "elec_price_eur_per_kwh": prices,
            "gas_price_eur_per_kwh": 0.08,
            "lighting": {"led_max_kw": 0.0, "dli_target_mol_m2_day": 0.0},
            "heat_pump": {
                "max_th_kw": 2_000.0,
                "cop_nominal": 3.5,
                "use_ambient_cop": True,
            },
            "thermal_buffer": {
                "capacity_kwh_th": 4_000.0,
                "max_charge_kw_th": 1_200.0,
                "max_discharge_kw_th": 1_200.0,
                "standby_loss_per_hour": 0.003,
                "soc_min": 0.05,
                "soc_max": 0.95,
                "soc_init": 0.05,
            },
        }
    )
    ts = res["flexible"]["timeseries"]
    fk = res["flexible"]["kpis"]
    bk = res["baseline"]["kpis"]

    assert res["conservation"]["all_balanced"] is True
    assert all(ts["hp_th_kw"][t] > 0.0 for t in range(4))
    assert sum(ts["buffer_charge_kw"][:4]) > 0.0
    assert sum(ts["buffer_discharge_kw"][4:]) > 0.0
    assert fk["total_boiler_th_kwh"] < bk["total_boiler_th_kwh"]
    assert fk["net_cost_eur"] < bk["net_cost_eur"]
    # Mutual exclusion of charge & discharge at every step
    for t in range(8):
        assert ts["buffer_charge_kw"][t] == 0.0 or ts["buffer_discharge_kw"][t] == 0.0


def test_buffer_positive_cost_arbitrage_and_no_overcharge_when_future_demand_zero() -> (
    None
):
    # Scenario A: cheap positive-price off-peak HP (0.04/3.5 = 0.0114) followed by peak boiler (0.095)
    res_arb = simulate_greenhouse_energy_hub(
        {
            "step_hours": 1.0,
            "outdoor_temp_c": [2.0] * 6 + [2.0] * 6,
            "solar_irradiance_w_m2": [0.0] * 12,
            "elec_price_eur_per_kwh": [0.04] * 6 + [0.40] * 6,
            "gas_price_eur_per_kwh": 0.09,
            "lighting": {"led_max_kw": 0.0, "dli_target_mol_m2_day": 0.0},
            "heat_pump": {"max_th_kw": 1_500.0, "cop_nominal": 3.5},
            "thermal_buffer": {
                "capacity_kwh_th": 3_000.0,
                "max_charge_kw_th": 800.0,
                "max_discharge_kw_th": 1_000.0,
                "standby_loss_per_hour": 0.002,
                "soc_min": 0.05,
                "soc_max": 0.95,
                "soc_init": 0.05,
            },
        }
    )
    assert res_arb["flexible"]["kpis"]["total_buffer_charge_kwh"] > 0.0
    assert res_arb["flexible"]["kpis"]["total_buffer_discharge_kwh"] > 0.0
    assert (
        res_arb["flexible"]["kpis"]["net_cost_eur"]
        < res_arb["baseline"]["kpis"]["net_cost_eur"]
    )
    assert res_arb["conservation"]["all_balanced"] is True

    # Scenario B: cheap positive-price HP early, followed by ZERO future heat demand -> must NOT charge!
    res_no_demand = simulate_greenhouse_energy_hub(
        {
            "step_hours": 1.0,
            "outdoor_temp_c": [25.0] * 12,
            "solar_irradiance_w_m2": [400.0] * 12,
            "elec_price_eur_per_kwh": [0.04] * 6 + [0.40] * 6,
            "gas_price_eur_per_kwh": 0.09,
            "lighting": {"led_max_kw": 0.0, "dli_target_mol_m2_day": 0.0},
            "heat_pump": {"max_th_kw": 1_500.0, "cop_nominal": 3.5},
            "thermal_buffer": {
                "capacity_kwh_th": 3_000.0,
                "standby_loss_per_hour": 0.002,
                "soc_min": 0.05,
                "soc_max": 0.95,
                "soc_init": 0.05,
            },
        }
    )
    assert res_no_demand["flexible"]["kpis"]["total_buffer_charge_kwh"] == 0.0
    assert (
        res_no_demand["flexible"]["kpis"]["net_cost_eur"]
        <= res_no_demand["baseline"]["kpis"]["net_cost_eur"] + 1e-12
    )
    assert res_no_demand["conservation"]["all_balanced"] is True


def test_buffer_exact_standby_decay_formula_and_soc_min_discharge_floor() -> None:
    loss_rate = 0.01
    step_hours = 0.25
    res = simulate_greenhouse_energy_hub(
        {
            "step_hours": step_hours,
            "outdoor_temp_c": [25.0] * 16,
            "solar_irradiance_w_m2": [300.0] * 16,
            "elec_price_eur_per_kwh": [0.15] * 16,
            "lighting": {"led_max_kw": 0.0, "dli_target_mol_m2_day": 0.0},
            "thermal_buffer": {
                "capacity_kwh_th": 1_000.0,
                "standby_loss_per_hour": loss_rate,
                "soc_min": 0.20,
                "soc_max": 0.90,
                "soc_init": 0.50,
            },
        }
    )
    ts = res["flexible"]["timeseries"]
    expected_gamma = (1.0 - loss_rate) ** step_hours
    e_expected = 500.0
    for t in range(16):
        expected_loss = e_expected * (1.0 - expected_gamma)
        assert ts["buffer_standby_loss_kwh"][t] == pytest.approx(
            expected_loss, rel=1e-12
        )
        e_expected -= expected_loss
        assert ts["buffer_energy_kwh"][t] == pytest.approx(e_expected, rel=1e-12)
        assert ts["buffer_discharge_kw"][t] == 0.0
    assert res["conservation"]["horizon_buffer_energy_residual_kwh"] <= 1e-12
    assert res["conservation"]["all_balanced"] is True


def test_coupled_led_thermal_tradeoff_fallback_preserves_dominance() -> None:
    # Adversarial case: CHP=0, HP=0, Buffer=0; cold night vs warm sunny noon.
    # Electricity price is slightly cheaper at sunny noon (0.10 vs 0.11) while gas is
    # very expensive (0.20 -> boiler 0.21/kWh_th). Shifting LED waste heat from cold
    # morning to sunny noon would lose 0.85 * 0.21 = 0.1785 EUR/kWh_e of useful heat
    # for only 0.01 EUR/kWh_e electricity savings. Hub fallback must keep flexible <= baseline.
    outdoor = [0.0] * 12 + [28.0] * 12
    solar = [0.0] * 12 + [700.0] * 12
    prices = [0.11] * 12 + [0.10] * 12
    res = simulate_greenhouse_energy_hub(
        {
            "step_hours": 1.0,
            "outdoor_temp_c": outdoor,
            "solar_irradiance_w_m2": solar,
            "elec_price_eur_per_kwh": prices,
            "gas_price_eur_per_kwh": 0.20,
            "lighting": {
                "led_max_kw": 1_000.0,
                "dli_target_mol_m2_day": 25.0,
                "photoperiod_start_hour": 0.0,
                "photoperiod_end_hour": 24.0,
            },
        }
    )
    assert (
        res["flexible"]["kpis"]["net_cost_eur"]
        <= res["baseline"]["kpis"]["net_cost_eur"] + 1e-9
    )
    assert res["lighting"]["lighting_cost_savings_eur"] >= -1e-9
    assert res["conservation"]["all_balanced"] is True


# ---------------------------------------------------------------------------
# 6. Randomized Fuzz Dominance & Conservation Suite
# ---------------------------------------------------------------------------
def test_randomized_fuzz_guarantees_cost_dominance_and_conservation() -> None:
    rng = random.Random(210_2026)
    for trial in range(40):
        step_hours = rng.choice([0.25, 0.5, 1.0])
        n_days = rng.choice([1, 2, 3])
        n_steps = round((24.0 / step_hours) * n_days)

        outdoor = [rng.uniform(-10.0, 28.0) for _ in range(n_steps)]
        solar = [
            0.0 if rng.random() < 0.45 else rng.uniform(0.0, 800.0)
            for _ in range(n_steps)
        ]
        elec_imp = [rng.uniform(-0.12, 0.45) for _ in range(n_steps)]
        spread = rng.uniform(0.0, 0.10)
        elec_exp = [p - spread for p in elec_imp]
        gas_prices = [rng.uniform(0.02, 0.16) for _ in range(n_steps)]
        co2_rate = [rng.uniform(0.0, 250.0) for _ in range(n_steps)]
        aux_elec = [rng.uniform(0.0, 80.0) for _ in range(n_steps)]

        soc_min = rng.uniform(0.0, 0.2)
        soc_max = rng.uniform(soc_min + 0.1, 1.0)
        soc_init = rng.uniform(soc_min, soc_max)

        payload: dict[str, Any] = {
            "step_hours": step_hours,
            "outdoor_temp_c": outdoor,
            "solar_irradiance_w_m2": solar,
            "elec_price_eur_per_kwh": elec_imp,
            "elec_export_price_eur_per_kwh": elec_exp,
            "gas_price_eur_per_kwh": gas_prices,
            "co2_demand_kg_per_hour": co2_rate,
            "aux_elec_kw": aux_elec,
            "greenhouse": {
                "floor_area_m2": rng.uniform(2_000.0, 25_000.0),
                "screen_u_reduction": rng.uniform(0.0, 0.65),
            },
            "lighting": {
                "led_max_kw": rng.choice([0.0, rng.uniform(200.0, 1_500.0)]),
                "dli_target_mol_m2_day": rng.uniform(0.0, 24.0),
                "photoperiod_start_hour": rng.choice([0.0, 4.0, 22.0]),
                "photoperiod_end_hour": rng.choice([14.0, 20.0, 22.0]),
            },
            "chp": {
                "p_elec_max_kw": rng.choice([0.0, rng.uniform(300.0, 2_000.0)]),
                "eta_elec": rng.uniform(0.35, 0.45),
                "eta_th": rng.uniform(0.40, 0.50),
                "flue_co2_capture_eff": rng.uniform(0.0, 0.95),
            },
            "heat_pump": {
                "max_th_kw": rng.choice([0.0, rng.uniform(200.0, 2_500.0)]),
                "cop_nominal": rng.uniform(2.0, 4.5),
                "use_ambient_cop": rng.choice([False, True]),
            },
            "thermal_buffer": {
                "capacity_kwh_th": rng.choice([0.0, rng.uniform(500.0, 8_000.0)]),
                "max_charge_kw_th": rng.uniform(200.0, 2_000.0),
                "max_discharge_kw_th": rng.uniform(200.0, 2_000.0),
                "standby_loss_per_hour": rng.uniform(0.0, 0.02),
                "soc_min": soc_min,
                "soc_max": soc_max,
                "soc_init": soc_init,
            },
            "co2": {
                "pure_co2_eur_per_kg": rng.uniform(0.0, 0.45),
                "max_pure_co2_kg_per_hour": rng.choice([None, 120.0]),
            },
        }
        # Avoid invalid equal photoperiod bounds from random choice
        if (
            payload["lighting"]["photoperiod_start_hour"]
            == payload["lighting"]["photoperiod_end_hour"]
        ):
            payload["lighting"]["photoperiod_end_hour"] = 24.0

        res = simulate_greenhouse_energy_hub(payload)
        base_cost = res["baseline"]["kpis"]["net_cost_eur"]
        flex_cost = res["flexible"]["kpis"]["net_cost_eur"]
        cons = res["conservation"]

        assert flex_cost <= base_cost + 1e-9, (
            f"Trial {trial}: {flex_cost} > {base_cost}"
        )
        assert res["deltas"]["net_cost_savings_eur"] >= -1e-9
        assert cons["all_balanced"] is True, f"Trial {trial}: {cons}"
        assert cons["max_elec_balance_residual_kw"] <= 1e-9
        assert cons["max_thermal_balance_residual_kw"] <= 1e-9
        assert cons["max_co2_balance_residual_kg"] <= 1e-9
        assert cons["horizon_buffer_energy_residual_kwh"] <= 1e-9
        assert cons["horizon_co2_balance_residual_kg"] <= 1e-9


def test_determinism_identical_runs() -> None:
    outdoor, solar, elec = _diurnal_weather_and_prices(48, step_hours=1.0)
    payload: dict[str, Any] = {
        "outdoor_temp_c": outdoor,
        "solar_irradiance_w_m2": solar,
        "elec_price_eur_per_kwh": elec,
        "co2_demand_kg_per_hour": 120.0,
        "chp": {"p_elec_max_kw": 800.0},
        "heat_pump": {"max_th_kw": 1_000.0, "use_ambient_cop": True},
        "thermal_buffer": {"capacity_kwh_th": 4_000.0},
    }
    r1 = simulate_greenhouse_energy_hub(payload)
    r2 = simulate_greenhouse_energy_hub(payload)
    assert r1 == r2


# ---------------------------------------------------------------------------
# 7. Full-Year 8,760h & 35,040-Step Zero-Drift Conservation
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("n_steps", "step_hours"),
    [
        (8_760, 1.0),
        (35_040, 0.25),
    ],
)
def test_full_year_zero_drift_conservation(n_steps: int, step_hours: float) -> None:
    outdoor, solar, elec = _diurnal_weather_and_prices(n_steps, step_hours=step_hours)
    payload: dict[str, Any] = {
        "step_hours": step_hours,
        "outdoor_temp_c": outdoor,
        "solar_irradiance_w_m2": solar,
        "elec_price_eur_per_kwh": elec,
        "gas_price_eur_per_kwh": 0.065,
        "aux_elec_kw": 35.0,
        "greenhouse": {
            "floor_area_m2": 10_000.0,
            "co2_dosing_g_per_m2_h": 12.0,
        },
        "lighting": {
            "led_max_kw": 1_000.0,
            "dli_target_mol_m2_day": 18.0,
        },
        "chp": {
            "p_elec_max_kw": 1_200.0,
            "eta_elec": 0.42,
            "eta_th": 0.48,
        },
        "heat_pump": {
            "max_th_kw": 1_200.0,
            "cop_nominal": 3.5,
            "use_ambient_cop": True,
        },
        "thermal_buffer": {
            "capacity_kwh_th": 8_000.0,
            "max_charge_kw_th": 2_000.0,
            "max_discharge_kw_th": 2_000.0,
            "standby_loss_per_hour": 0.002,
            "soc_min": 0.05,
            "soc_max": 0.95,
            "soc_init": 0.40,
        },
        "co2": {"pure_co2_eur_per_kg": 0.22},
    }
    t0 = time.monotonic()
    res = simulate_greenhouse_energy_hub(payload)
    elapsed = time.monotonic() - t0
    assert elapsed <= 30.0

    assert res["horizon"] == {
        "n_steps": n_steps,
        "step_hours": step_hours,
        "n_days": 365,
    }
    cons = res["conservation"]
    assert cons["all_balanced"] is True
    assert cons["max_elec_balance_residual_kw"] <= 1e-9
    assert cons["max_thermal_balance_residual_kw"] <= 1e-9
    assert cons["max_co2_balance_residual_kg"] <= 1e-9
    assert cons["horizon_elec_balance_residual_kwh"] <= 1e-9
    assert cons["horizon_thermal_balance_residual_kwh"] <= 1e-9
    assert cons["horizon_buffer_energy_residual_kwh"] <= 1e-9
    assert cons["horizon_co2_balance_residual_kg"] <= 1e-9

    # Meaningful economic & multi-carrier utilization over a full Dutch year
    fk = res["flexible"]["kpis"]
    bk = res["baseline"]["kpis"]
    assert fk["net_cost_eur"] < bk["net_cost_eur"]
    assert res["deltas"]["net_cost_savings_eur"] > 0.0
    assert fk["total_chp_elec_kwh"] > 0.0
    assert fk["total_hp_th_kwh"] > 0.0
    assert fk["total_buffer_charge_kwh"] > 0.0
    assert fk["total_buffer_discharge_kwh"] > 0.0
    assert fk["chp_co2_share"] > 0.0


# ---------------------------------------------------------------------------
# 8. Strict Validation & Error Handling
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "bad_payload",
    [
        "not_a_dict",
        {
            "outdoor_temp_c": [],
            "solar_irradiance_w_m2": [],
            "elec_price_eur_per_kwh": [],
        },
        {
            "outdoor_temp_c": [10.0, 12.0],
            "solar_irradiance_w_m2": [100.0],
            "elec_price_eur_per_kwh": [0.1, 0.1],
        },
        {
            "outdoor_temp_c": [math.nan],
            "solar_irradiance_w_m2": [0.0],
            "elec_price_eur_per_kwh": [0.1],
        },
        {
            "outdoor_temp_c": [10.0],
            "solar_irradiance_w_m2": [math.inf],
            "elec_price_eur_per_kwh": [0.1],
        },
        {
            "outdoor_temp_c": [True],
            "solar_irradiance_w_m2": [0.0],
            "elec_price_eur_per_kwh": [0.1],
        },
        {
            "step_hours": 7.0,
            "outdoor_temp_c": [10.0],
            "solar_irradiance_w_m2": [0.0],
            "elec_price_eur_per_kwh": [0.1],
        },
        {
            "step_hours": True,
            "outdoor_temp_c": [10.0],
            "solar_irradiance_w_m2": [0.0],
            "elec_price_eur_per_kwh": [0.1],
        },
        {
            "outdoor_temp_c": [10.0],
            "solar_irradiance_w_m2": [-5.0],
            "elec_price_eur_per_kwh": [0.1],
        },
        {
            "outdoor_temp_c": [10.0],
            "solar_irradiance_w_m2": [0.0],
            "elec_price_eur_per_kwh": [0.10],
            "elec_export_price_eur_per_kwh": [0.15],
        },
        {
            "outdoor_temp_c": [10.0],
            "solar_irradiance_w_m2": [0.0],
            "elec_price_eur_per_kwh": [0.10],
            "gas_price_eur_per_kwh": True,
        },
        {
            "outdoor_temp_c": [10.0],
            "solar_irradiance_w_m2": [0.0],
            "elec_price_eur_per_kwh": [0.10],
            "screen_deployed": [1],
        },
        {
            "outdoor_temp_c": [10.0, 10.0],
            "solar_irradiance_w_m2": [0.0, 0.0],
            "elec_price_eur_per_kwh": [0.10, 0.10],
            "screen_deployed": [True],
        },
        {
            "outdoor_temp_c": [10.0],
            "solar_irradiance_w_m2": [0.0],
            "elec_price_eur_per_kwh": [0.10],
            "greenhouse": {"cover_u_value_w_m2k": 0.0},
        },
        {
            "outdoor_temp_c": [10.0],
            "solar_irradiance_w_m2": [0.0],
            "elec_price_eur_per_kwh": [0.10],
            "greenhouse": {"screen_u_reduction": 1.0},
        },
        {
            "outdoor_temp_c": [10.0],
            "solar_irradiance_w_m2": [0.0],
            "elec_price_eur_per_kwh": [0.10],
            "lighting": {"photoperiod_start_hour": 10.0, "photoperiod_end_hour": 10.0},
        },
        {
            "outdoor_temp_c": [10.0],
            "solar_irradiance_w_m2": [0.0],
            "elec_price_eur_per_kwh": [0.10],
            "lighting": {"photoperiod_start_hour": 24.0, "photoperiod_end_hour": 12.0},
        },
        {
            "outdoor_temp_c": [10.0],
            "solar_irradiance_w_m2": [0.0],
            "elec_price_eur_per_kwh": [0.10],
            "chp": {"eta_elec": 0.6, "eta_th": 0.5},
        },
        {
            "outdoor_temp_c": [10.0],
            "solar_irradiance_w_m2": [0.0],
            "elec_price_eur_per_kwh": [0.10],
            "thermal_buffer": {
                "capacity_kwh_th": 1000.0,
                "soc_min": 0.8,
                "soc_max": 0.2,
            },
        },
        {
            "outdoor_temp_c": [10.0],
            "solar_irradiance_w_m2": [0.0],
            "elec_price_eur_per_kwh": [0.10],
            "thermal_buffer": {
                "capacity_kwh_th": 1000.0,
                "soc_min": 0.1,
                "soc_max": 0.9,
                "soc_init": 0.95,
            },
        },
        {
            "outdoor_temp_c": [10.0],
            "solar_irradiance_w_m2": [0.0],
            "elec_price_eur_per_kwh": [0.10],
            "heat_pump": {"cop_min": 5.0, "cop_max": 2.0},
        },
        {
            "outdoor_temp_c": [10.0],
            "solar_irradiance_w_m2": [0.0],
            "elec_price_eur_per_kwh": [0.10],
            "heat_pump": {"supply_temp_c": 5.0, "ref_outdoor_temp_c": 7.0},
        },
        {
            "outdoor_temp_c": [10.0],
            "solar_irradiance_w_m2": [0.0],
            "elec_price_eur_per_kwh": [0.10],
            "heat_pump": {"use_ambient_cop": "yes"},
        },
        {
            "outdoor_temp_c": [0.0],
            "solar_irradiance_w_m2": [0.0],
            "elec_price_eur_per_kwh": [0.10],
            "lighting": {"led_max_kw": 0.0, "dli_target_mol_m2_day": 0.0},
            "aux_boiler": {"max_th_kw": 10.0},  # Undersized for 1 ha greenhouse at 0C
        },
    ],
)
def test_validation_rejects_invalid_inputs(bad_payload: Any) -> None:
    with pytest.raises(ValueError):
        simulate_greenhouse_energy_hub(bad_payload)


def test_component_validation_errors() -> None:
    with pytest.raises(ValueError, match="cop_min"):
        compute_heat_pump_cop(5.0, use_ambient_cop=True, cop_min=5.0, cop_max=3.0)
    with pytest.raises(ValueError, match="supply_temp_c"):
        compute_heat_pump_cop(
            5.0, use_ambient_cop=True, ref_outdoor_temp_c=10.0, supply_temp_c=10.0
        )
    with pytest.raises(ValueError, match="booleans"):
        compute_heat_pump_cop(True)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="screen_deployed"):
        compute_greenhouse_thermal_demand(
            {
                "outdoor_temp_c": [5.0],
                "solar_irradiance_w_m2": [0.0],
                "screen_deployed": "bad",
            }
        )
    with pytest.raises(ValueError, match="screen_deployed length"):
        compute_greenhouse_thermal_demand(
            {
                "outdoor_temp_c": [5.0, 6.0],
                "solar_irradiance_w_m2": [0.0, 0.0],
                "screen_deployed": [True],
            }
        )
    with pytest.raises(ValueError, match="must not be empty"):
        compute_par_dli_schedule(
            {"solar_irradiance_w_m2": [], "elec_price_eur_per_kwh": []}
        )
    with pytest.raises(ValueError, match="sequence"):
        compute_par_dli_schedule(
            {"solar_irradiance_w_m2": "invalid", "elec_price_eur_per_kwh": [0.1]}
        )
