"""Tests for EU RFNBO green hydrogen value-chain, electrolyser & LCOH engine."""

from __future__ import annotations

import math
from typing import Any

import pytest

from app.services.calculations.hydrogen_value_chain import (
    ELECTROLYSER_PROFILES,
    EU_RFNBO_FOSSIL_COMPARATOR_KG_CO2E_PER_KG_H2,
    EU_RFNBO_MAX_GHG_KG_CO2E_PER_KG_H2,
    H2_GAS_CONSTANT_KJ_PER_KG_K,
    H2_HEAT_CAPACITY_RATIO,
    H2_HHV_KWH_PER_KG,
    H2_LHV_KWH_PER_KG,
    KJ_PER_KWH,
    O2_BYPRODUCT_KG_PER_KG_H2,
    compute_lcoh,
    evaluate_hydrogen_value_chain,
    evaluate_rfnbo_compliance,
    simulate_electrolyser_dispatch,
    simulate_hydrogen_storage_chain,
)


# ---------------------------------------------------------------------------
# 1. Electrolyser Stack Physics Tests
# ---------------------------------------------------------------------------
class TestElectrolyserDispatch:
    def test_full_load_analytical_calibration_zero_degradation(self) -> None:
        rated_kw = 1000.0
        steps = 10
        res = simulate_electrolyser_dispatch(
            {
                "technology": "PEM",
                "rated_capacity_kw": rated_kw,
                "available_power_kw": [rated_kw] * steps,
                "timestep_hours": 1.0,
                "degradation_rate_pct_per_1000h": 0.0,
            }
        )
        nominal_sec = ELECTROLYSER_PROFILES["PEM"]["nominal_sec_kwh_per_kg"]
        expected_elec = rated_kw * steps
        expected_h2 = expected_elec / nominal_sec
        expected_lhv_kwh = expected_h2 * H2_LHV_KWH_PER_KG
        expected_hhv_kwh = expected_h2 * H2_HHV_KWH_PER_KG
        expected_waste_heat = (
            expected_elec - expected_lhv_kwh
        ) * ELECTROLYSER_PROFILES["PEM"]["waste_heat_recovery_fraction"]

        assert res["energy_reconciled"] is True
        assert res["input_elec_kwh"] == pytest.approx(expected_elec, rel=1e-12)
        assert res["standby_kwh"] == 0.0
        assert res["curtailed_elec_kwh"] == 0.0
        assert res["h2_produced_kg"] == pytest.approx(expected_h2, rel=1e-12)
        assert res["h2_lhv_kwh"] == pytest.approx(expected_lhv_kwh, rel=1e-12)
        assert res["h2_hhv_kwh"] == pytest.approx(expected_hhv_kwh, rel=1e-12)
        assert res["waste_heat_recovered_kwh"] == pytest.approx(
            expected_waste_heat, rel=1e-12
        )
        assert res["o2_byproduct_kg"] == pytest.approx(
            expected_h2 * O2_BYPRODUCT_KG_PER_KG_H2, rel=1e-12
        )
        assert res["water_consumed_l"] == pytest.approx(
            expected_h2 * ELECTROLYSER_PROFILES["PEM"]["water_consumption_l_per_kg_h2"],
            rel=1e-12,
        )
        assert res["operating_hours"] == pytest.approx(float(steps), rel=1e-12)
        assert res["capacity_factor"] == pytest.approx(1.0, rel=1e-12)
        assert res["mean_lhv_efficiency"] == pytest.approx(
            H2_LHV_KWH_PER_KG / nominal_sec, rel=1e-12
        )
        assert res["mean_hhv_efficiency"] == pytest.approx(
            H2_HHV_KWH_PER_KG / nominal_sec, rel=1e-12
        )

    def test_part_load_sec_curve_sweet_spot_and_bop_rise(self) -> None:
        rated_kw = 1000.0
        sec_by_load: dict[float, float] = {}
        for load_frac in (0.10, 0.35, 0.50, 1.00):
            res = simulate_electrolyser_dispatch(
                {
                    "technology": "PEM",
                    "rated_capacity_kw": rated_kw,
                    "available_power_kw": [rated_kw * load_frac],
                    "degradation_rate_pct_per_1000h": 0.0,
                }
            )
            sec_by_load[load_frac] = float(res["mean_sec_kwh_per_kg"])
            assert res["energy_reconciled"] is True

        # Sweet spot (~35%) has strictly lower SEC than both 100% load and 10% min load
        assert sec_by_load[0.35] < sec_by_load[1.00]
        assert sec_by_load[0.35] < sec_by_load[0.10]
        assert sec_by_load[0.50] < sec_by_load[1.00]
        assert sec_by_load[1.00] == pytest.approx(
            ELECTROLYSER_PROFILES["PEM"]["nominal_sec_kwh_per_kg"], rel=1e-12
        )

    def test_turndown_standby_and_curtailment_modes(self) -> None:
        # Step 0: 0 kW (idle), Step 1: 50 kW (<100 kW min turndown), Step 2: 1500 kW (>1000 kW rated)
        hot = simulate_electrolyser_dispatch(
            {
                "technology": "PEM",
                "rated_capacity_kw": 1000.0,
                "available_power_kw": [0.0, 50.0, 1500.0],
                "hot_standby": True,
            }
        )
        assert hot["energy_reconciled"] is True
        assert hot["input_elec_kwh"] == pytest.approx(1000.0, rel=1e-12)
        # Standby = 20 kW * 2 idle hours = 40 kWh (20 from grid at step 0, 20 from avail at step 1)
        assert hot["standby_kwh"] == pytest.approx(40.0, rel=1e-12)
        assert hot["standby_grid_kwh"] == pytest.approx(20.0, rel=1e-12)
        # Curtailed = 0 + (50 - 20) + (1500 - 1000) = 530 kWh
        assert hot["curtailed_elec_kwh"] == pytest.approx(530.0, rel=1e-12)
        assert hot["operating_hours"] == pytest.approx(1.0, rel=1e-12)

        cold = simulate_electrolyser_dispatch(
            {
                "technology": "PEM",
                "rated_capacity_kw": 1000.0,
                "available_power_kw": [0.0, 50.0, 1500.0],
                "hot_standby": False,
            }
        )
        assert cold["energy_reconciled"] is True
        assert cold["standby_kwh"] == 0.0
        assert cold["standby_grid_kwh"] == 0.0
        assert cold["curtailed_elec_kwh"] == pytest.approx(550.0, rel=1e-12)

    def test_operating_hour_degradation_monotonicity(self) -> None:
        fresh = simulate_electrolyser_dispatch(
            {
                "technology": "PEM",
                "rated_capacity_kw": 500.0,
                "available_power_kw": [500.0] * 100,
                "initial_operating_hours": 0.0,
                "degradation_rate_pct_per_1000h": 0.5,
            }
        )
        aged = simulate_electrolyser_dispatch(
            {
                "technology": "PEM",
                "rated_capacity_kw": 500.0,
                "available_power_kw": [500.0] * 100,
                "initial_operating_hours": 20_000.0,
                "degradation_rate_pct_per_1000h": 0.5,
            }
        )
        assert fresh["energy_reconciled"] is True
        assert aged["energy_reconciled"] is True
        assert aged["h2_produced_kg"] < fresh["h2_produced_kg"]
        assert aged["mean_sec_kwh_per_kg"] > fresh["mean_sec_kwh_per_kg"]

        # Exact analytical check at step 0 of aged stack: 20,000h * 0.5%/1000h = +10%
        expected_first_sec = (
            ELECTROLYSER_PROFILES["PEM"]["nominal_sec_kwh_per_kg"] * 1.10
        )
        assert aged["effective_sec_series"][0] == pytest.approx(
            expected_first_sec, rel=1e-12
        )
        assert aged["final_operating_hours"] == pytest.approx(20_100.0, rel=1e-12)

    def test_technology_comparison_pem_alkaline_soec(self) -> None:
        # 150 kW on 1000 kW unit -> PEM runs (10% min), ALKALINE/SOEC idle (20%/25%)
        low_power_profile = [150.0, 600.0, 1000.0, 1000.0]
        results = {
            tech: simulate_electrolyser_dispatch(
                {
                    "technology": tech,
                    "rated_capacity_kw": 1000.0,
                    "available_power_kw": low_power_profile,
                    "degradation_rate_pct_per_1000h": 0.0,
                }
            )
            for tech in ("PEM", "ALKALINE", "SOEC")
        }
        for res in results.values():
            assert res["energy_reconciled"] is True

        # PEM runs all 4 hours; ALKALINE and SOEC skip the 150 kW hour
        assert results["PEM"]["operating_hours"] == pytest.approx(4.0)
        assert results["ALKALINE"]["operating_hours"] == pytest.approx(3.0)
        assert results["SOEC"]["operating_hours"] == pytest.approx(3.0)

        # SOEC achieves highest electrical LHV efficiency; ALKALINE > PEM at same active load
        assert (
            results["SOEC"]["mean_lhv_efficiency"]
            > results["ALKALINE"]["mean_lhv_efficiency"]
            > results["PEM"]["mean_lhv_efficiency"]
        )

    def test_all_zero_available_power(self) -> None:
        res = simulate_electrolyser_dispatch(
            {
                "technology": "ALKALINE",
                "rated_capacity_kw": 200.0,
                "available_power_kw": [0.0, 0.0, 0.0],
                "hot_standby": True,
            }
        )
        assert res["energy_reconciled"] is True
        assert res["h2_produced_kg"] == 0.0
        assert res["mean_lhv_efficiency"] == 0.0
        assert res["mean_hhv_efficiency"] == 0.0
        assert res["mean_sec_kwh_per_kg"] == 0.0
        assert res["capacity_factor"] == 0.0
        assert res["standby_kwh"] > 0.0


# ---------------------------------------------------------------------------
# 2. Compression, Storage & Fuel-Cell Chain Tests
# ---------------------------------------------------------------------------
class TestHydrogenStorageChain:
    def test_zero_compression_when_equal_pressure(self) -> None:
        res = simulate_hydrogen_storage_chain(
            {
                "h2_production_kg": [10.0, 10.0],
                "outlet_pressure_bar": 30.0,
                "storage_pressure_bar": 30.0,
            }
        )
        assert res["compression_specific_kwh_per_kg"] == 0.0
        assert res["compression_elec_kwh"] == 0.0
        assert res["mass_reconciled"] is True

    def test_compression_analytical_formula_and_monotonicity(self) -> None:
        p_in = 30.0
        p_out = 350.0
        t_in = 303.15
        stages = 3
        eta_is = 0.72
        eta_mech = 0.95
        z_val = 1.12

        res_350 = simulate_hydrogen_storage_chain(
            {
                "h2_production_kg": [100.0],
                "outlet_pressure_bar": p_in,
                "storage_pressure_bar": p_out,
                "inlet_temp_k": t_in,
                "compression_stages": stages,
                "isentropic_efficiency": eta_is,
                "mechanical_efficiency": eta_mech,
                "compressibility_factor": z_val,
            }
        )
        r_stage = (p_out / p_in) ** (1.0 / stages)
        exp_ratio = (H2_HEAT_CAPACITY_RATIO - 1.0) / H2_HEAT_CAPACITY_RATIO
        expected_specific = (
            stages
            * z_val
            * H2_GAS_CONSTANT_KJ_PER_KG_K
            * t_in
            * (1.0 / exp_ratio)
            * ((r_stage**exp_ratio) - 1.0)
            / (KJ_PER_KWH * eta_is * eta_mech)
        )
        assert res_350["compression_specific_kwh_per_kg"] == pytest.approx(
            expected_specific, rel=1e-12
        )
        assert res_350["compression_elec_kwh"] == pytest.approx(
            100.0 * expected_specific, rel=1e-12
        )

        # Higher pressure (700 bar) strictly requires more work than 350 bar
        res_700 = simulate_hydrogen_storage_chain(
            {
                "h2_production_kg": [100.0],
                "outlet_pressure_bar": 30.0,
                "storage_pressure_bar": 700.0,
            }
        )
        assert (
            res_700["compression_specific_kwh_per_kg"]
            > res_350["compression_specific_kwh_per_kg"]
        )

        # More intercooled stages strictly lowers specific work (approaches isothermal)
        stage_works = [
            float(
                simulate_hydrogen_storage_chain(
                    {
                        "h2_production_kg": [10.0],
                        "outlet_pressure_bar": 30.0,
                        "storage_pressure_bar": 700.0,
                        "compression_stages": s,
                        "compressibility_factor": 1.2,
                    }
                )["compression_specific_kwh_per_kg"]
            )
            for s in (1, 2, 3, 4)
        ]
        assert stage_works[0] > stage_works[1] > stage_works[2] > stage_works[3]

    def test_tank_mass_balance_bounds_curtailment_unserved_and_leakage(self) -> None:
        # Start near empty (min_soc=10, init=15, cap=100), spike production -> curtail,
        # then huge demand -> deplete to min_soc and record unserved demand.
        res = simulate_hydrogen_storage_chain(
            {
                "h2_production_kg": [120.0, 0.0, 0.0, 5.0],
                "h2_demand_kg": [0.0, 40.0, 80.0, 20.0],
                "storage_capacity_kg": 100.0,
                "min_soc_fraction": 0.10,
                "initial_soc_fraction": 0.15,
                "leakage_rate_per_hour": 0.01,
            }
        )
        assert res["mass_reconciled"] is True
        assert res["curtailed_kg"] > 0.0
        assert res["unserved_h2_kg"] > 0.0
        assert res["leakage_kg"] > 0.0
        for soc in res["soc_kg_series"]:
            assert (
                res["min_soc_kg"] - 1e-12 <= soc <= res["storage_capacity_kg"] + 1e-12
            )

        lhs = res["initial_soc_kg"] + res["produced_kg"]
        rhs = math.fsum(
            [
                res["final_soc_kg"],
                res["delivered_kg"],
                res["fc_h2_consumed_kg"],
                res["leakage_kg"],
                res["curtailed_kg"],
            ]
        )
        assert lhs == pytest.approx(rhs, rel=1e-12)

    def test_fuel_cell_dispatch_and_round_trip_efficiency(self) -> None:
        res = simulate_hydrogen_storage_chain(
            {
                "h2_production_kg": [50.0, 0.0, 0.0],
                "h2_demand_kg": [0.0, 0.0, 0.0],
                "fc_power_demand_kw": [0.0, 300.0, 300.0],
                "fc_rated_power_kw": 250.0,
                "fc_electrical_efficiency_lhv": 0.52,
                "fc_heat_recovery_fraction": 0.70,
                "outlet_pressure_bar": 30.0,
                "storage_pressure_bar": 350.0,
                "storage_capacity_kg": 500.0,
                "initial_soc_fraction": 0.50,
                "electrolyser_sec_kwh_per_kg": 53.0,
            }
        )
        assert res["mass_reconciled"] is True
        # Capped at 250 kW for 2 hours = 500 kWh electrical output
        assert res["fc_elec_out_kwh"] == pytest.approx(500.0, rel=1e-12)
        assert res["fc_heat_out_kwh"] > 0.0
        assert res["fc_unserved_elec_kwh"] == pytest.approx(0.0, abs=1e-12)
        expected_rte = (H2_LHV_KWH_PER_KG * 0.52) / (
            53.0 + res["compression_specific_kwh_per_kg"]
        )
        assert res["round_trip_efficiency"] == pytest.approx(expected_rte, rel=1e-12)
        assert 0.25 < res["round_trip_efficiency"] < 0.40


# ---------------------------------------------------------------------------
# 3. EU RFNBO Compliance & Carbon Intensity Tests
# ---------------------------------------------------------------------------
class TestRFNBOCompliance:
    def test_fully_renewable_hourly_compliant(self) -> None:
        res = evaluate_rfnbo_compliance(
            {
                "electrolyser_elec_kwh": [100.0, 200.0, 150.0],
                "renewable_avail_kwh": [150.0, 250.0, 150.0],
                "h2_produced_kg": [2.0, 4.0, 3.0],
                "temporal_correlation": "hourly",
                "additionality_met": True,
                "geographical_correlation_met": True,
                "water_and_embodied_kg_co2e_per_kg_h2": 0.15,
            }
        )
        assert res["rfnbo_reconciled"] is True
        assert res["rfnbo_compliant"] is True
        assert res["renewable_matched_kwh"] == pytest.approx(450.0, rel=1e-12)
        assert res["grid_residual_kwh"] == pytest.approx(0.0, abs=1e-12)
        assert res["rfnbo_share"] == pytest.approx(1.0, rel=1e-12)
        assert res["rfnbo_h2_kg"] == pytest.approx(9.0, rel=1e-12)
        assert res["non_rfnbo_h2_kg"] == pytest.approx(0.0, abs=1e-12)
        assert res["ghg_intensity_kg_co2e_per_kg_h2"] == pytest.approx(0.15, rel=1e-12)
        assert res["ghg_savings_pct"] > 98.0

    def test_hourly_vs_monthly_temporal_correlation_concavity(self) -> None:
        # Daytime PV (steps 0-1) vs nighttime electrolyser (steps 2-3) in same month
        elec = [0.0, 0.0, 100.0, 100.0]
        ren = [100.0, 100.0, 0.0, 0.0]
        h2 = [0.0, 0.0, 2.0, 2.0]

        hourly = evaluate_rfnbo_compliance(
            {
                "electrolyser_elec_kwh": elec,
                "renewable_avail_kwh": ren,
                "h2_produced_kg": h2,
                "temporal_correlation": "hourly",
                "grid_emission_factor_kg_co2e_per_kwh": 0.35,
            }
        )
        monthly = evaluate_rfnbo_compliance(
            {
                "electrolyser_elec_kwh": elec,
                "renewable_avail_kwh": ren,
                "h2_produced_kg": h2,
                "temporal_correlation": "monthly",
                "grid_emission_factor_kg_co2e_per_kwh": 0.35,
            }
        )
        assert hourly["rfnbo_reconciled"] is True
        assert monthly["rfnbo_reconciled"] is True
        assert hourly["renewable_matched_kwh"] == pytest.approx(0.0, abs=1e-12)
        assert hourly["rfnbo_compliant"] is False
        assert monthly["renewable_matched_kwh"] == pytest.approx(200.0, rel=1e-12)
        assert monthly["grid_residual_kwh"] == pytest.approx(0.0, abs=1e-12)
        assert monthly["rfnbo_compliant"] is True
        assert (
            monthly["ghg_intensity_kg_co2e_per_kg_h2"]
            < hourly["ghg_intensity_kg_co2e_per_kg_h2"]
        )

    def test_monthly_mode_no_cross_month_netting(self) -> None:
        # Surplus renewable in month 1 cannot offset grid draw in month 2
        res = evaluate_rfnbo_compliance(
            {
                "electrolyser_elec_kwh": [0.0, 100.0],
                "renewable_avail_kwh": [200.0, 0.0],
                "h2_produced_kg": [0.0, 2.0],
                "temporal_correlation": "monthly",
                "step_months": [1, 2],
                "grid_emission_factor_series": [0.10, 0.40],
            }
        )
        assert res["rfnbo_reconciled"] is True
        assert res["renewable_matched_kwh"] == pytest.approx(0.0, abs=1e-12)
        assert res["grid_residual_kwh"] == pytest.approx(100.0, rel=1e-12)
        assert res["rfnbo_compliant"] is False

    def test_additionality_and_geographical_gates(self) -> None:
        base: dict[str, Any] = {
            "electrolyser_elec_kwh": [100.0],
            "renewable_avail_kwh": [100.0],
            "h2_produced_kg": [2.0],
            "temporal_correlation": "hourly",
        }
        no_add = evaluate_rfnbo_compliance({**base, "additionality_met": False})
        no_geo = evaluate_rfnbo_compliance(
            {**base, "geographical_correlation_met": False}
        )
        assert no_add["rfnbo_compliant"] is False
        assert no_add["rfnbo_h2_kg"] == 0.0
        assert no_add["rfnbo_share"] == 0.0
        assert no_add["non_rfnbo_h2_kg"] == pytest.approx(2.0)

        assert no_geo["rfnbo_compliant"] is False
        assert no_geo["rfnbo_h2_kg"] == 0.0

    def test_eu_70_percent_ghg_threshold_boundary(self) -> None:
        # Exact threshold = 3.384 kg CO2e/kg H2 (70.0% savings vs 11.28 kg CO2e/kg H2)
        assert EU_RFNBO_FOSSIL_COMPARATOR_KG_CO2E_PER_KG_H2 == pytest.approx(
            11.28, rel=1e-12
        )
        assert EU_RFNBO_MAX_GHG_KG_CO2E_PER_KG_H2 == pytest.approx(3.384, rel=1e-12)

        at_boundary = evaluate_rfnbo_compliance(
            {
                "electrolyser_elec_kwh": [100.0],
                "renewable_avail_kwh": [100.0],
                "h2_produced_kg": [2.0],
                "water_and_embodied_kg_co2e_per_kg_h2": 3.384,
            }
        )
        assert at_boundary["ghg_threshold_met"] is True
        assert at_boundary["ghg_savings_pct"] == pytest.approx(70.0, rel=1e-12)
        assert at_boundary["rfnbo_compliant"] is True

        above_boundary = evaluate_rfnbo_compliance(
            {
                "electrolyser_elec_kwh": [100.0],
                "renewable_avail_kwh": [100.0],
                "h2_produced_kg": [2.0],
                "water_and_embodied_kg_co2e_per_kg_h2": 3.385,
            }
        )
        assert above_boundary["ghg_threshold_met"] is False
        assert above_boundary["ghg_savings_pct"] < 70.0
        assert above_boundary["rfnbo_compliant"] is False
        assert above_boundary["rfnbo_h2_kg"] == 0.0

    def test_zero_h2_and_leap_year_monthly_buckets(self) -> None:
        zero_h2 = evaluate_rfnbo_compliance(
            {
                "electrolyser_elec_kwh": [0.0, 0.0],
                "renewable_avail_kwh": [10.0, 10.0],
                "h2_produced_kg": [0.0, 0.0],
                "temporal_correlation": "monthly",
            }
        )
        assert zero_h2["rfnbo_reconciled"] is True
        assert zero_h2["rfnbo_compliant"] is False
        assert zero_h2["ghg_intensity_kg_co2e_per_kg_h2"] == 0.0

        leap = evaluate_rfnbo_compliance(
            {
                "electrolyser_elec_kwh": [10.0] * 8784,
                "renewable_avail_kwh": [10.0] * 8784,
                "h2_produced_kg": [0.2] * 8784,
                "temporal_correlation": "monthly",
            }
        )
        assert leap["rfnbo_reconciled"] is True
        assert leap["rfnbo_compliant"] is True

    def test_compression_ef_defaults_to_grid_ef_series_mean(self) -> None:
        res = evaluate_rfnbo_compliance(
            {
                "electrolyser_elec_kwh": [50.0] * 24,
                "renewable_avail_kwh": [50.0] * 24,
                "h2_produced_kg": [1.0] * 24,
                "grid_emission_factor_series": [0.02] * 24,
                "compression_elec_kwh": 100.0,
            }
        )
        assert res["compression_emissions_kg_co2e"] == pytest.approx(2.0, rel=1e-12)
        assert res["rfnbo_reconciled"] is True
        assert res["rfnbo_compliant"] is True

        explicit = evaluate_rfnbo_compliance(
            {
                "electrolyser_elec_kwh": [50.0] * 24,
                "renewable_avail_kwh": [50.0] * 24,
                "h2_produced_kg": [1.0] * 24,
                "grid_emission_factor_series": [0.02] * 24,
                "compression_elec_kwh": 100.0,
                "compression_emission_factor_kg_co2e_per_kwh": 0.05,
            }
        )
        assert explicit["compression_emissions_kg_co2e"] == pytest.approx(
            5.0, rel=1e-12
        )


# ---------------------------------------------------------------------------
# 4. Discounted LCOH & Sensitivity Tests
# ---------------------------------------------------------------------------
class TestComputeLCOH:
    def test_component_additivity_stack_replacement_and_credits(self) -> None:
        res = compute_lcoh(
            {
                "annual_h2_produced_kg": 100_000.0,
                "electrolyser_capex_eur": 1_200_000.0,
                "compression_capex_eur": 150_000.0,
                "storage_capex_eur": 300_000.0,
                "bop_capex_eur": 50_000.0,
                "project_lifetime_years": 20,
                "discount_rate": 0.07,
                "fixed_opex_fraction": 0.03,
                "annual_operating_hours": 6000.0,
                "stack_lifetime_hours": 60_000.0,
                "stack_replacement_capex_fraction": 0.35,
                "annual_electrolyser_elec_kwh": 5_300_000.0,
                "electricity_price_eur_per_kwh": 0.05,
                "annual_compression_elec_kwh": 160_000.0,
                "annual_water_consumed_l": 1_000_000.0,
                "water_price_eur_per_m3": 2.0,
                "annual_o2_byproduct_kg": 793_670.0,
                "o2_credit_eur_per_kg": 0.04,
                "annual_waste_heat_recovered_kwh": 1_000_000.0,
                "heat_credit_eur_per_kwh": 0.03,
            }
        )
        assert res["lcoh_reconciled"] is True
        # 60,000h stack / 6,000 h/yr = 10 yrs -> exactly 1 replacement at year 10
        assert res["stack_replacement_count"] == 1
        assert res["stack_replacement_years"] == [pytest.approx(10.0)]

        gross_sum = math.fsum(
            [
                res["capex_eur_per_kg"],
                res["stack_replacement_eur_per_kg"],
                res["fixed_opex_eur_per_kg"],
                res["electricity_eur_per_kg"],
                res["compression_and_water_eur_per_kg"],
            ]
        )
        assert res["gross_lcoh_eur_per_kg"] == pytest.approx(gross_sum, rel=1e-12)
        assert res["net_lcoh_eur_per_kg"] == pytest.approx(
            res["gross_lcoh_eur_per_kg"] - res["byproduct_credit_eur_per_kg"],
            rel=1e-12,
        )
        assert res["byproduct_credit_eur_per_kg"] > 0.0
        assert res["net_lcoh_eur_per_kg"] < res["gross_lcoh_eur_per_kg"]

    def test_zero_discount_rate_and_wacc_sensitivity(self) -> None:
        base: dict[str, Any] = {
            "annual_h2_produced_kg": 50_000.0,
            "electrolyser_capex_eur": 1_000_000.0,
            "project_lifetime_years": 20,
            "annual_operating_hours": 2000.0,
            "stack_lifetime_hours": 60_000.0,
            "annual_fixed_opex_eur": 25_000.0,
            "annual_electricity_cost_eur": 150_000.0,
        }
        r0 = compute_lcoh({**base, "discount_rate": 0.0})
        r8 = compute_lcoh({**base, "discount_rate": 0.08})
        assert r0["lcoh_reconciled"] is True
        assert r8["lcoh_reconciled"] is True
        assert r0["pvaf"] == pytest.approx(20.0, rel=1e-12)
        assert r0["crf"] == pytest.approx(0.05, rel=1e-12)
        assert r0["stack_replacement_count"] == 0
        # Higher WACC increases capital charge per kg H2
        assert r8["capex_eur_per_kg"] > r0["capex_eur_per_kg"]
        assert r8["net_lcoh_eur_per_kg"] > r0["net_lcoh_eur_per_kg"]


# ---------------------------------------------------------------------------
# 5. End-to-End Orchestrator & Full-Year (8,760h & 35,040 15-min) Conservation
# ---------------------------------------------------------------------------
class TestFullYearValueChain:
    def test_8760h_full_year_end_to_end_hourly_and_monthly(self) -> None:
        # Synthetic full-year hourly renewable + electrolyser profile
        ren_kw = [
            max(
                0.0,
                800.0 * math.sin(math.pi * ((h % 24) / 24.0))
                + 250.0 * math.cos(2.0 * math.pi * h / 8760.0),
            )
            for h in range(8760)
        ]
        avail_kw = [p + 150.0 for p in ren_kw]
        h2_dem = [8.0] * 8760
        fc_dem = [100.0 if (h % 24) in (19, 20, 21) else 0.0 for h in range(8760)]

        hourly = evaluate_hydrogen_value_chain(
            {
                "electrolyser": {
                    "technology": "PEM",
                    "rated_capacity_kw": 1000.0,
                    "available_power_kw": avail_kw,
                    "timestep_hours": 1.0,
                },
                "storage": {
                    "h2_demand_kg": h2_dem,
                    "fc_power_demand_kw": fc_dem,
                    "fc_rated_power_kw": 200.0,
                    "storage_pressure_bar": 350.0,
                    "storage_capacity_kg": 2000.0,
                },
                "rfnbo": {
                    "temporal_correlation": "hourly",
                    "renewable_avail_kwh": ren_kw,
                },
                "economics": {
                    "electricity_price_eur_per_kwh": 0.055,
                    "o2_credit_eur_per_kg": 0.03,
                    "heat_credit_eur_per_kwh": 0.02,
                },
            }
        )
        monthly = evaluate_hydrogen_value_chain(
            {
                "electrolyser": {
                    "technology": "PEM",
                    "rated_capacity_kw": 1000.0,
                    "available_power_kw": avail_kw,
                    "timestep_hours": 1.0,
                },
                "storage": {
                    "h2_demand_kg": h2_dem,
                    "fc_power_demand_kw": fc_dem,
                    "fc_rated_power_kw": 200.0,
                    "storage_pressure_bar": 350.0,
                    "storage_capacity_kg": 2000.0,
                },
                "rfnbo": {
                    "temporal_correlation": "monthly",
                    "renewable_avail_kwh": ren_kw,
                },
                "economics": {"electricity_price_eur_per_kwh": 0.055},
            }
        )

        assert hourly["all_reconciled"] is True
        assert monthly["all_reconciled"] is True
        assert hourly["annualization_factor"] == pytest.approx(1.0, rel=1e-12)
        assert hourly["summary"]["h2_produced_kg"] > 0.0
        assert hourly["summary"]["round_trip_efficiency"] > 0.0
        assert (
            monthly["rfnbo"]["renewable_matched_kwh"]
            >= hourly["rfnbo"]["renewable_matched_kwh"]
        )
        assert (
            monthly["rfnbo"]["ghg_intensity_kg_co2e_per_kg_h2"]
            <= hourly["rfnbo"]["ghg_intensity_kg_co2e_per_kg_h2"]
        )

    def test_35040_15min_mtu_full_year_conservation(self) -> None:
        steps = 35_040
        avail_kw = [900.0 if (i % 96) in range(28, 76) else 120.0 for i in range(steps)]
        ren_kwh = [p * 0.25 for p in avail_kw]
        h2_dem = [1.5] * steps

        res = evaluate_hydrogen_value_chain(
            {
                "electrolyser": {
                    "technology": "ALKALINE",
                    "rated_capacity_kw": 1000.0,
                    "available_power_kw": avail_kw,
                    "timestep_hours": 0.25,
                },
                "storage": {
                    "h2_demand_kg": h2_dem,
                    "storage_pressure_bar": 350.0,
                    "storage_capacity_kg": 3000.0,
                },
                "rfnbo": {
                    "temporal_correlation": "monthly",
                    "renewable_avail_kwh": ren_kwh,
                },
            }
        )
        assert res["all_reconciled"] is True
        assert res["electrolyser"]["energy_reconciled"] is True
        assert res["storage"]["mass_reconciled"] is True
        assert res["rfnbo"]["rfnbo_reconciled"] is True
        assert res["lcoh"]["lcoh_reconciled"] is True
        assert res["annualization_factor"] == pytest.approx(1.0, rel=1e-12)
        assert res["rfnbo"]["rfnbo_compliant"] is True
        assert res["summary"]["net_lcoh_eur_per_kg"] > 0.0

    def test_orchestrator_non_annualized_short_horizon(self) -> None:
        res = evaluate_hydrogen_value_chain(
            {
                "electrolyser": {
                    "technology": "SOEC",
                    "rated_capacity_kw": 500.0,
                    "available_power_kw": [400.0] * 24,
                },
                "annualize": False,
            }
        )
        assert res["all_reconciled"] is True
        assert res["annualization_factor"] == 1.0
        assert res["summary"]["technology"] == "SOEC"


# ---------------------------------------------------------------------------
# 6. Adversarial Input & Boundary Validation Tests
# ---------------------------------------------------------------------------
class TestValidationBoundaries:
    @pytest.mark.parametrize(
        "bad_val",
        [float("nan"), float("inf"), float("-inf"), True, False, "100", None],
    )
    def test_electrolyser_rejects_bad_scalars(self, bad_val: Any) -> None:
        with pytest.raises(ValueError):
            simulate_electrolyser_dispatch(
                {
                    "rated_capacity_kw": bad_val,
                    "available_power_kw": [100.0],
                }
            )

    @pytest.mark.parametrize(
        "bad_series",
        [
            [],
            "not-a-list",
            [float("nan")],
            [float("inf")],
            [float("-inf")],
            [-1.0],
            [True],
            ["bad"],
        ],
    )
    def test_electrolyser_rejects_bad_series(self, bad_series: Any) -> None:
        with pytest.raises(ValueError):
            simulate_electrolyser_dispatch(
                {
                    "rated_capacity_kw": 100.0,
                    "available_power_kw": bad_series,
                }
            )

    def test_electrolyser_rejects_invalid_domain_params(self) -> None:
        with pytest.raises(ValueError):
            simulate_electrolyser_dispatch("not-a-dict")  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            simulate_electrolyser_dispatch(
                {
                    "technology": "INVALID",
                    "rated_capacity_kw": 100.0,
                    "available_power_kw": [50.0],
                }
            )
        with pytest.raises(ValueError):
            simulate_electrolyser_dispatch(
                {
                    "technology": 123,
                    "rated_capacity_kw": 100.0,
                    "available_power_kw": [50.0],
                }
            )
        with pytest.raises(ValueError):
            simulate_electrolyser_dispatch(
                {
                    "rated_capacity_kw": 0.0,
                    "available_power_kw": [50.0],
                }
            )
        with pytest.raises(ValueError):
            simulate_electrolyser_dispatch(
                {
                    "rated_capacity_kw": 100.0,
                    "available_power_kw": [50.0],
                    "nominal_sec_kwh_per_kg": 20.0,  # below LHV 33.33
                }
            )
        with pytest.raises(ValueError):
            simulate_electrolyser_dispatch(
                {
                    "rated_capacity_kw": 100.0,
                    "available_power_kw": [50.0],
                    "hot_standby": 1,
                }
            )
        with pytest.raises(ValueError):
            simulate_electrolyser_dispatch(
                {
                    "rated_capacity_kw": 100.0,
                    "available_power_kw": [50.0],
                    "min_load_ratio": 1.5,
                }
            )

    def test_storage_rejects_invalid_pressures_efficiencies_and_lengths(self) -> None:
        with pytest.raises(ValueError):
            simulate_hydrogen_storage_chain(
                {
                    "h2_production_kg": [10.0],
                    "outlet_pressure_bar": 350.0,
                    "storage_pressure_bar": 30.0,
                }
            )
        with pytest.raises(ValueError):
            simulate_hydrogen_storage_chain(
                {
                    "h2_production_kg": [10.0, 10.0],
                    "h2_demand_kg": [5.0],
                }
            )
        with pytest.raises(ValueError):
            simulate_hydrogen_storage_chain(
                {
                    "h2_production_kg": [10.0],
                    "storage_capacity_kg": 0.0,
                }
            )
        with pytest.raises(ValueError):
            simulate_hydrogen_storage_chain(
                {
                    "h2_production_kg": [10.0],
                    "isentropic_efficiency": 1.2,
                }
            )
        with pytest.raises(ValueError):
            simulate_hydrogen_storage_chain(
                {
                    "h2_production_kg": [10.0],
                    "polytropic_exponent": 1.0,
                }
            )
        with pytest.raises(ValueError):
            simulate_hydrogen_storage_chain(
                {
                    "h2_production_kg": [10.0],
                    "compression_stages": True,
                }
            )
        with pytest.raises(ValueError):
            simulate_hydrogen_storage_chain(
                {
                    "h2_production_kg": [10.0],
                    "compression_stages": 0,
                }
            )
        with pytest.raises(ValueError):
            simulate_hydrogen_storage_chain(
                {
                    "h2_production_kg": [10.0],
                    "leakage_rate_per_hour": 1.0,
                }
            )
        with pytest.raises(ValueError):
            simulate_hydrogen_storage_chain(
                {
                    "h2_production_kg": [10.0],
                    "min_soc_fraction": 0.5,
                    "initial_soc_fraction": 0.2,
                }
            )

    def test_rfnbo_rejects_invalid_modes_months_and_lengths(self) -> None:
        with pytest.raises(ValueError):
            evaluate_rfnbo_compliance(
                {
                    "electrolyser_elec_kwh": [10.0],
                    "renewable_avail_kwh": [10.0],
                    "h2_produced_kg": [0.2],
                    "temporal_correlation": "yearly",
                }
            )
        with pytest.raises(ValueError):
            evaluate_rfnbo_compliance(
                {
                    "electrolyser_elec_kwh": [10.0],
                    "renewable_avail_kwh": [10.0],
                    "h2_produced_kg": [0.2],
                    "temporal_correlation": 123,
                }
            )
        with pytest.raises(ValueError):
            evaluate_rfnbo_compliance(
                {
                    "electrolyser_elec_kwh": [10.0, 20.0],
                    "renewable_avail_kwh": [10.0],
                    "h2_produced_kg": [0.2, 0.4],
                }
            )
        with pytest.raises(ValueError):
            evaluate_rfnbo_compliance(
                {
                    "electrolyser_elec_kwh": [10.0],
                    "renewable_avail_kwh": [10.0],
                    "h2_produced_kg": [0.2],
                    "temporal_correlation": "monthly",
                    "step_months": [13],
                }
            )
        with pytest.raises(ValueError):
            evaluate_rfnbo_compliance(
                {
                    "electrolyser_elec_kwh": [10.0],
                    "renewable_avail_kwh": [10.0],
                    "h2_produced_kg": [0.2],
                    "temporal_correlation": "monthly",
                    "step_months": [True],
                }
            )
        with pytest.raises(ValueError):
            evaluate_rfnbo_compliance(
                {
                    "electrolyser_elec_kwh": [10.0, 20.0],
                    "renewable_avail_kwh": [10.0, 20.0],
                    "h2_produced_kg": [0.2, 0.4],
                    "temporal_correlation": "monthly",
                    "step_months": [1],
                }
            )

    def test_lcoh_rejects_non_positive_h2_and_bad_economics(self) -> None:
        with pytest.raises(ValueError):
            compute_lcoh({"annual_h2_produced_kg": 0.0})
        with pytest.raises(ValueError):
            compute_lcoh({"annual_h2_produced_kg": -100.0})
        with pytest.raises(ValueError):
            compute_lcoh(
                {
                    "annual_h2_produced_kg": 100.0,
                    "project_lifetime_years": 0,
                }
            )
        with pytest.raises(ValueError):
            compute_lcoh(
                {
                    "annual_h2_produced_kg": 100.0,
                    "discount_rate": -0.05,
                }
            )
        with pytest.raises(ValueError):
            compute_lcoh(
                {
                    "annual_h2_produced_kg": 100.0,
                    "annual_operating_hours": 9000.0,
                }
            )
