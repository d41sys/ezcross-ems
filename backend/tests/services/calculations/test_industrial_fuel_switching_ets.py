"""Comprehensive test suite for EU ETS / CBAM industrial fuel-switching engine."""

from __future__ import annotations

import math
import random
from typing import Any

import pytest

from app.services.calculations.industrial_fuel_switching_ets import (
    CBAM_PHASE_IN_SCHEDULE,
    cbam_phase_in_factor,
    compute_carbon_switching_price,
    compute_ets_cbam_accounting,
    simulate_industrial_fuel_switching,
)


def _tol(scale: float) -> float:
    return max(1e-12, 1e-9 * abs(scale))


# ---------------------------------------------------------------------------
# 1. Statutory EU CBAM (Regulation (EU) 2023/956) 2026-2034 phase-in schedule
# ---------------------------------------------------------------------------
class TestCBAMPhaseInSchedule:
    @pytest.mark.parametrize(
        ("year", "expected"),
        [
            (1990, 0.0),
            (2020, 0.0),
            (2025, 0.0),
            (2026, 0.025),
            (2027, 0.05),
            (2028, 0.10),
            (2029, 0.225),
            (2030, 0.485),
            (2031, 0.61),
            (2032, 0.735),
            (2033, 0.86),
            (2034, 1.0),
            (2040, 1.0),
            (2100, 1.0),
        ],
    )
    def test_statutory_schedule_exact_values(self, year: int, expected: float) -> None:
        assert cbam_phase_in_factor(year) == pytest.approx(expected, abs=1e-15)

    def test_schedule_is_monotonically_increasing_2025_to_2034(self) -> None:
        factors = [cbam_phase_in_factor(y) for y in range(2025, 2035)]
        for prev, nxt in zip(factors, factors[1:], strict=False):
            assert nxt > prev
        assert set(CBAM_PHASE_IN_SCHEDULE.keys()) == set(range(2026, 2035))

    @pytest.mark.parametrize(
        "bad_year", [True, False, 2026.0, "2026", 1989, 2101, 0, -5]
    )
    def test_invalid_years_raise(self, bad_year: Any) -> None:
        with pytest.raises(ValueError):
            cbam_phase_in_factor(bad_year)


# ---------------------------------------------------------------------------
# 2. Exact Carbon Switching Price (EUR/tCO2) Analytical Identity
# ---------------------------------------------------------------------------
class TestCarbonSwitchingPrice:
    def test_analytical_identity_scope1_and_scope12(self) -> None:
        elec_p = 0.085
        gas_p = 0.042
        eta_gas = 0.90
        gas_ef = 0.202
        om_gas = 0.002
        eta_eb = 0.99
        om_eb = 0.001
        cop_hp = 2.8
        om_hp = 0.004
        cf_p = 0.115
        eta_cf = 0.88
        cf_ef = 0.015
        om_cf = 0.003
        grid_co2 = 0.180

        res = compute_carbon_switching_price(
            {
                "electricity_price_eur_per_kwh": elec_p,
                "gas_price_eur_per_kwh": gas_p,
                "eta_gas": eta_gas,
                "gas_co2_kg_per_kwh_fuel": gas_ef,
                "om_gas_eur_per_kwh_th": om_gas,
                "eta_elec_boiler": eta_eb,
                "om_elec_boiler_eur_per_kwh_th": om_eb,
                "cop_hthp": cop_hp,
                "om_hthp_eur_per_kwh_th": om_hp,
                "clean_fuel_eur_per_kwh": cf_p,
                "eta_clean_fuel": eta_cf,
                "clean_fuel_co2_kg_per_kwh_fuel": cf_ef,
                "om_clean_fuel_eur_per_kwh_th": om_cf,
                "grid_co2_kg_per_kwh": grid_co2,
            }
        )

        mc_gas = gas_p / eta_gas + om_gas
        ef_gas = gas_ef / eta_gas
        assert res["gas_boiler"]["mc_ex_carbon_eur_per_kwh_th"] == pytest.approx(
            mc_gas, rel=1e-12
        )
        assert res["gas_boiler"]["ef_kg_per_kwh_th"] == pytest.approx(ef_gas, rel=1e-12)

        # Verify indifference at exact CSP for every technology and scope.
        for scope_key in ("scope1_only", "scope1_and_2"):
            for tech_key in ("electric_boiler", "hthp", "clean_fuel_burner"):
                entry = res[scope_key][tech_key]
                assert entry["is_abating"] is True
                csp = entry["carbon_switching_price_eur_per_tco2"]
                assert csp is not None
                mc_alt_at_csp = (
                    entry["mc_ex_carbon_eur_per_kwh_th"]
                    + (entry["ef_kg_per_kwh_th"] / 1000.0) * csp
                )
                mc_gas_at_csp = mc_gas + (ef_gas / 1000.0) * csp
                assert mc_alt_at_csp == pytest.approx(mc_gas_at_csp, abs=1e-12)

        # Scope 1+2 CSP for electric boiler must exceed Scope-1-only CSP when grid_co2 > 0
        # and electric boiler is costlier ex-carbon than gas.
        csp_eb_s1 = res["scope1_only"]["electric_boiler"][
            "carbon_switching_price_eur_per_tco2"
        ]
        csp_eb_s12 = res["scope1_and_2"]["electric_boiler"][
            "carbon_switching_price_eur_per_tco2"
        ]
        assert csp_eb_s12 > csp_eb_s1 > 0.0

        # HT-HP with COP=2.8 has negative CSP here (already cheaper ex-carbon than gas).
        csp_hp_s1 = res["scope1_only"]["hthp"]["carbon_switching_price_eur_per_tco2"]
        assert csp_hp_s1 < 0.0

    def test_non_abating_returns_none(self) -> None:
        # Coal-heavy grid (0.85 kg/kWh) makes electric boiler emit more than gas under Scope 1+2.
        res = compute_carbon_switching_price(
            {
                "electricity_price_eur_per_kwh": 0.06,
                "gas_price_eur_per_kwh": 0.04,
                "eta_gas": 0.90,
                "gas_co2_kg_per_kwh_fuel": 0.202,
                "eta_elec_boiler": 0.99,
                "cop_hthp": 2.5,
                "grid_co2_kg_per_kwh": 0.85,
                "clean_fuel_co2_kg_per_kwh_fuel": 0.25,
                "eta_clean_fuel": 0.90,
            }
        )
        eb_s12 = res["scope1_and_2"]["electric_boiler"]
        assert eb_s12["is_abating"] is False
        assert eb_s12["carbon_switching_price_eur_per_tco2"] is None

        cf_s1 = res["scope1_only"]["clean_fuel_burner"]
        assert cf_s1["is_abating"] is False
        assert cf_s1["carbon_switching_price_eur_per_tco2"] is None

        # Even at 0.85 kg/kWh grid, HT-HP with COP=2.5 has 0.34 > 0.2244 -> also non-abating!
        hp_s12 = res["scope1_and_2"]["hthp"]
        assert hp_s12["is_abating"] is False
        assert hp_s12["carbon_switching_price_eur_per_tco2"] is None

        # Under Scope-1-only (EU ETS direct), e-boiler & HT-HP still abate Scope 1!
        assert res["scope1_only"]["electric_boiler"]["is_abating"] is True
        assert res["scope1_only"]["hthp"]["is_abating"] is True

    def test_negative_epex_produces_negative_csp(self) -> None:
        res = compute_carbon_switching_price(
            {
                "electricity_price_eur_per_kwh": -0.04,
                "gas_price_eur_per_kwh": 0.04,
            }
        )
        assert (
            res["scope1_only"]["electric_boiler"]["carbon_switching_price_eur_per_tco2"]
            < 0.0
        )
        assert res["scope1_only"]["hthp"]["carbon_switching_price_eur_per_tco2"] < 0.0


# ---------------------------------------------------------------------------
# 3. EU ETS Phase 4 & EU CBAM Accounting
# ---------------------------------------------------------------------------
class TestETSCBAMAccounting:
    def test_cbam_free_allocation_and_see_2030(self) -> None:
        res = compute_ets_cbam_accounting(
            {
                "year": 2030,
                "scope1_emissions_tco2": 1200.0,
                "scope2_emissions_tco2": 300.0,
                "eua_price_eur_per_tco2": 95.0,
                "production_tonnes": 1000.0,
                "benchmark_tco2_per_tonne": 1.0,
                "include_scope2_in_carbon_price": True,
                "tradeable_free_allocation": False,
            }
        )
        assert res["cbam_phase_in_factor"] == pytest.approx(0.485)
        assert res["free_allocation_factor"] == pytest.approx(0.515)
        assert res["free_allocation_tco2"] == pytest.approx(515.0)
        assert res["covered_emissions_tco2"] == pytest.approx(1500.0)
        assert res["chargeable_emissions_tco2"] == pytest.approx(985.0)
        assert res["surplus_free_allowances_tco2"] == pytest.approx(0.0)
        assert res["net_carbon_cost_eur"] == pytest.approx(985.0 * 95.0)
        assert res["gross_carbon_cost_eur"] == pytest.approx(1500.0 * 95.0)
        assert res["free_allocation_credit_eur"] == pytest.approx(515.0 * 95.0)
        assert res["specific_embedded_emissions_tco2_per_tonne"] == pytest.approx(1.5)
        assert res["see_scope1_tco2_per_tonne"] == pytest.approx(1.2)
        assert res["see_scope12_tco2_per_tonne"] == pytest.approx(1.5)

    def test_surplus_free_allocation_non_tradeable_vs_tradeable(self) -> None:
        base_params: dict[str, Any] = {
            "year": 2026,
            "scope1_emissions_tco2": 400.0,
            "scope2_emissions_tco2": 100.0,
            "eua_price_eur_per_tco2": 80.0,
            "production_tonnes": 1000.0,
            "benchmark_tco2_per_tonne": 0.6,  # free_alloc = 600 * 0.975 = 585 tCO2
            "include_scope2_in_carbon_price": False,
        }
        cbam = compute_ets_cbam_accounting(
            {**base_params, "tradeable_free_allocation": False}
        )
        assert cbam["free_allocation_tco2"] == pytest.approx(585.0)
        assert cbam["chargeable_emissions_tco2"] == pytest.approx(0.0)
        assert cbam["surplus_free_allowances_tco2"] == pytest.approx(185.0)
        assert cbam["net_carbon_cost_eur"] == pytest.approx(0.0)

        ets = compute_ets_cbam_accounting(
            {**base_params, "tradeable_free_allocation": True}
        )
        assert ets["net_carbon_cost_eur"] == pytest.approx((400.0 - 585.0) * 80.0)

    def test_zero_production_tonnes_gives_none_see(self) -> None:
        res = compute_ets_cbam_accounting(
            {
                "year": 2034,
                "scope1_emissions_tco2": 100.0,
                "eua_price_eur_per_tco2": 100.0,
                "production_tonnes": 0.0,
            }
        )
        assert res["specific_embedded_emissions_tco2_per_tonne"] is None
        assert res["see_scope1_tco2_per_tonne"] is None
        assert res["see_scope12_tco2_per_tonne"] is None
        assert res["cbam_phase_in_factor"] == 1.0
        assert res["free_allocation_tco2"] == 0.0


# ---------------------------------------------------------------------------
# 4. Hybrid Merit-Order Switching, PV, Demand Charges, TES, CBAM Kink & MACC
# ---------------------------------------------------------------------------
class TestHybridMeritOrderAndAssets:
    def test_gas_vs_eboiler_switches_precisely_at_csp(self) -> None:
        # Compute exact CSP for e-boiler vs gas under Scope 1 only.
        elec_p = 0.070
        gas_p = 0.045
        eta_gas = 0.90
        eta_eb = 0.99
        gas_ef = 0.202
        csp = compute_carbon_switching_price(
            {
                "electricity_price_eur_per_kwh": elec_p,
                "gas_price_eur_per_kwh": gas_p,
                "eta_gas": eta_gas,
                "eta_elec_boiler": eta_eb,
                "gas_co2_kg_per_kwh_fuel": gas_ef,
            }
        )["scope1_only"]["electric_boiler"]["carbon_switching_price_eur_per_tco2"]
        assert csp is not None and csp > 0.0

        base_cfg: dict[str, Any] = {
            "heat_demand_kw_th": [1000.0] * 10,
            "electricity_price_eur_per_kwh": elec_p,
            "gas_price_eur_per_kwh": gas_p,
            "gas_boiler": {
                "max_th_kw": 1200.0,
                "eta_gas": eta_gas,
                "gas_co2_kg_per_kwh_fuel": gas_ef,
            },
            "electric_boiler": {"max_th_kw": 1200.0, "eta_elec_boiler": eta_eb},
            "ets_cbam": {"year": 2034, "include_scope2_in_carbon_price": False},
        }

        below = simulate_industrial_fuel_switching(
            {**base_cfg, "eua_price_eur_per_tco2": csp - 5.0}
        )
        assert below["hybrid"]["gas_heat_kwh_th"] == pytest.approx(10_000.0)
        assert below["hybrid"]["electric_boiler_heat_kwh_th"] == pytest.approx(0.0)
        assert below["comparison"]["mac_ex_carbon_eur_per_tco2"] is None

        above = simulate_industrial_fuel_switching(
            {**base_cfg, "eua_price_eur_per_tco2": csp + 5.0}
        )
        assert above["hybrid"]["electric_boiler_heat_kwh_th"] == pytest.approx(10_000.0)
        assert above["hybrid"]["gas_heat_kwh_th"] == pytest.approx(0.0)
        assert above["comparison"]["dominance_satisfied"] is True
        assert above["comparison"]["total_cost_savings_eur"] > 0.0
        # System MAC ex-carbon equals exact CSP!
        assert above["comparison"]["mac_ex_carbon_eur_per_tco2"] == pytest.approx(
            csp, rel=1e-9
        )
        # Net-of-carbon MAC equals CSP - EUA = -5.0 EUR/tCO2!
        assert above["comparison"]["mac_net_of_carbon_eur_per_tco2"] == pytest.approx(
            -5.0, rel=1e-9
        )
        assert above["conservation"]["all_balanced"] is True

    def test_negative_epex_prefers_eboiler_over_hthp_and_curtails_pv(self) -> None:
        # At EPEX = -0.10 EUR/kWh:
        # - e-boiler mc = -0.10 / 0.99 = -0.1010 EUR/kWh_th
        # - HT-HP mc = -0.10 / 3.0 = -0.0333 EUR/kWh_th
        # - PV mc = 0.0 -> grid beats PV, so PV is curtailed and grid feeds e-boiler!
        res = simulate_industrial_fuel_switching(
            {
                "heat_demand_kw_th": [500.0, 500.0],
                "electricity_price_eur_per_kwh": [-0.10, 0.09],
                "gas_price_eur_per_kwh": 0.05,
                "eua_price_eur_per_tco2": 80.0,
                "pv_generation_kw": [200.0, 200.0],
                "gas_boiler": {"max_th_kw": 600.0},
                "electric_boiler": {"max_th_kw": 600.0, "eta_elec_boiler": 0.99},
                "hthp": {"max_th_kw": 600.0, "cop_hthp": 3.0},
                "ets_cbam": {"year": 2034},
            }
        )
        ts = res["timeseries"]
        # Step 0 (negative EPEX): electric boiler supplies 100%, grid supplies 100%, PV curtailed.
        assert ts["electric_boiler_heat_kw_th"][0] == pytest.approx(500.0)
        assert ts["hthp_heat_kw_th"][0] == pytest.approx(0.0)
        assert ts["pv_self_consumed_kw"][0] == pytest.approx(0.0)
        assert ts["pv_surplus_kw"][0] == pytest.approx(200.0)
        # Step 1 (positive EPEX): HT-HP supplies 100% using free PV first!
        assert ts["hthp_heat_kw_th"][1] == pytest.approx(500.0)
        assert ts["electric_boiler_heat_kw_th"][1] == pytest.approx(0.0)
        assert ts["pv_self_consumed_kw"][1] == pytest.approx(500.0 / 3.0)
        assert ts["grid_import_kw"][1] == pytest.approx(0.0)
        assert res["conservation"]["all_balanced"] is True
        assert res["comparison"]["dominance_satisfied"] is True

    def test_scarce_pv_and_grid_cap_allocates_to_hthp_and_clean_fuel(self) -> None:
        # Demand = 1000 kW_th; HT-HP (max 600, COP 3.0 -> 200 kW_el), e-boiler (max 600),
        # PV = 100 kW_el, grid cap = 100 kW_el -> total 200 kW_el -> HT-HP yields 600 kW_th!
        # Remaining 400 kW_th: high EUA (250 EUR/t) makes green H2 (0.10/0.90 = 0.111) beat
        # gas (0.06/0.90 + 0.202/0.90*0.25 = 0.1228)!
        res = simulate_industrial_fuel_switching(
            {
                "heat_demand_kw_th": [1000.0] * 4,
                "electricity_price_eur_per_kwh": 0.05,
                "gas_price_eur_per_kwh": 0.06,
                "eua_price_eur_per_tco2": 250.0,
                "pv_generation_kw": 100.0,
                "grid_import_limit_kw": 100.0,
                "gas_boiler": {"max_th_kw": 1200.0, "eta_gas": 0.90},
                "electric_boiler": {"max_th_kw": 600.0, "eta_elec_boiler": 0.99},
                "hthp": {"max_th_kw": 600.0, "cop_hthp": 3.0},
                "clean_fuel_burner": {
                    "max_th_kw": 500.0,
                    "eta_clean_fuel": 0.90,
                    "clean_fuel_eur_per_kwh": 0.10,
                    "clean_fuel_co2_kg_per_kwh_fuel": 0.0,
                    "fuel_name": "green_h2",
                },
                "ets_cbam": {"year": 2034},
            }
        )
        assert res["hybrid"]["hthp_heat_kwh_th"] == pytest.approx(2400.0)
        assert res["hybrid"]["electric_boiler_heat_kwh_th"] == pytest.approx(0.0)
        assert res["hybrid"]["clean_fuel_heat_kwh_th"] == pytest.approx(1600.0)
        assert res["hybrid"]["gas_heat_kwh_th"] == pytest.approx(0.0)
        assert res["hybrid"]["peak_grid_import_kw"] == pytest.approx(100.0)
        assert res["conservation"]["all_balanced"] is True
        # MACC curve lists HT-HP before green_h2 (lower MAC first) with cumulative abatement.
        macc = res["comparison"]["macc_curve"]
        assert len(macc) == 2
        assert macc[0]["technology"] == "hthp"
        assert macc[1]["technology"] == "green_h2"
        assert (
            macc[0]["mac_ex_carbon_eur_per_tco2"]
            < macc[1]["mac_ex_carbon_eur_per_tco2"]
        )
        assert macc[1]["cumulative_abatement_tco2"] == pytest.approx(
            res["comparison"]["avoided_covered_tco2"], rel=1e-9
        )

    def test_demand_charge_shaves_grid_spike_and_preserves_dominance(self) -> None:
        # 1 hour of cheap electricity (-0.01 EUR/kWh) followed by 23 hours of expensive electricity
        # with a huge 50 EUR/kW demand charge -> grid spike for 1h would lose money!
        elec = [-0.01] + [0.25] * 23
        res = simulate_industrial_fuel_switching(
            {
                "heat_demand_kw_th": [500.0] * 24,
                "electricity_price_eur_per_kwh": elec,
                "gas_price_eur_per_kwh": 0.04,
                "eua_price_eur_per_tco2": 80.0,
                "demand_charge_eur_per_kw": 50.0,
                "gas_boiler": {"max_th_kw": 600.0},
                "electric_boiler": {"max_th_kw": 600.0},
                "ets_cbam": {"year": 2034},
            }
        )
        assert res["hybrid"]["peak_grid_import_kw"] == pytest.approx(0.0)
        assert res["hybrid"]["total_cost_eur"] <= res["baseline"]["total_cost_eur"]
        assert res["comparison"]["dominance_satisfied"] is True
        assert res["conservation"]["all_balanced"] is True

    def test_tes_arbitrage_beats_direct_hybrid_and_conserves_energy(self) -> None:
        # 48h cycle: cheap negative/low EPEX at night (6h), expensive electricity at day (18h)
        # where gas + high EUA is the marginal supply. TES charges at night and discharges by day!
        elec = ([-0.02] * 6 + [0.22] * 18) * 2
        demand = [400.0] * 48
        base_cfg: dict[str, Any] = {
            "heat_demand_kw_th": demand,
            "electricity_price_eur_per_kwh": elec,
            "gas_price_eur_per_kwh": 0.06,
            "eua_price_eur_per_tco2": 120.0,
            "gas_boiler": {"max_th_kw": 600.0},
            "electric_boiler": {"max_th_kw": 1000.0, "eta_elec_boiler": 0.99},
            "ets_cbam": {"year": 2034},
        }
        no_tes = simulate_industrial_fuel_switching(base_cfg)
        with_tes = simulate_industrial_fuel_switching(
            {
                **base_cfg,
                "tes": {
                    "capacity_kwh_th": 3000.0,
                    "max_charge_kw_th": 500.0,
                    "max_discharge_kw_th": 400.0,
                    "eta_charge": 0.97,
                    "eta_discharge": 0.97,
                    "standby_loss_per_hour": 0.004,
                    "soc_min": 0.10,
                    "soc_max": 0.95,
                    "soc_init": 0.10,
                },
            }
        )
        assert with_tes["metadata"]["selected_strategy"] == "hybrid_tes"
        assert with_tes["hybrid"]["tes_charge_kwh_th"] > 0.0
        assert with_tes["hybrid"]["tes_discharge_kwh_th"] > 0.0
        assert with_tes["hybrid"]["total_cost_eur"] < no_tes["hybrid"]["total_cost_eur"]
        assert with_tes["conservation"]["all_balanced"] is True

        # Verify no simultaneous charge & discharge and strict SoC bounds at every step.
        ts = with_tes["timeseries"]
        for ch, dis in zip(
            ts["tes_charge_kw_th"], ts["tes_discharge_kw_th"], strict=True
        ):
            assert not (ch > 1e-9 and dis > 1e-9)
        for soc in ts["tes_soc"]:
            assert 0.10 - 1e-12 <= soc <= 0.95 + 1e-12

    def test_cbam_non_refundable_free_allocation_kink_preserves_dominance(self) -> None:
        # Baseline emits ~22.44 tCO2 over 100h; free allocation is 18 tCO2 (non-refundable).
        # E-boiler costs +20 EUR/tCO2 ex-carbon while EUA is 100 EUR/tCO2.
        # Naive alpha=1 dispatch would abate ALL 22.44 tCO2 (+448.8 EUR energy) to save only
        # 4.44 * 100 = 444.4 EUR carbon -> worse than baseline! Shadow-price bisection stops near F!
        res = simulate_industrial_fuel_switching(
            {
                "heat_demand_kw_th": [1000.0] * 100,
                "electricity_price_eur_per_kwh": [
                    0.049 + 0.0002 * i for i in range(100)
                ],
                "gas_price_eur_per_kwh": 0.045,
                "eua_price_eur_per_tco2": 100.0,
                "gas_boiler": {"max_th_kw": 1200.0, "eta_gas": 0.90},
                "electric_boiler": {"max_th_kw": 1200.0, "eta_elec_boiler": 0.99},
                "ets_cbam": {
                    "year": 2026,  # free alloc factor = 0.975
                    "production_tonnes": 100.0,
                    "benchmark_tco2_per_tonne": 0.20,  # free_alloc = 19.5 tCO2
                    "include_scope2_in_carbon_price": False,
                    "tradeable_free_allocation": False,
                },
            }
        )
        assert res["hybrid"]["total_cost_eur"] <= res["baseline"]["total_cost_eur"]
        assert res["comparison"]["dominance_satisfied"] is True
        assert res["conservation"]["all_balanced"] is True
        assert res["metadata"]["effective_carbon_shadow_multiplier"] < 1.0

    def test_time_varying_eua_with_free_allocation_and_pv_export(self) -> None:
        res = simulate_industrial_fuel_switching(
            {
                "heat_demand_kw_th": [500.0] * 12,
                "electricity_price_eur_per_kwh": [
                    0.06 + 0.01 * (i % 4) for i in range(12)
                ],
                "gas_price_eur_per_kwh": 0.045,
                "eua_price_eur_per_tco2": [60.0 + 10.0 * i for i in range(12)],
                "pv_generation_kw": [150.0] * 12,
                "pv_export_price_eur_per_kwh": 0.03,
                "gas_boiler": {"max_th_kw": 600.0},
                "electric_boiler": {"max_th_kw": 600.0},
                "ets_cbam": {
                    "year": 2030,
                    "production_tonnes": 5.0,
                    "benchmark_tco2_per_tonne": 0.30,
                    "tradeable_free_allocation": False,
                },
            }
        )
        assert res["comparison"]["dominance_satisfied"] is True
        assert res["conservation"]["all_balanced"] is True
        assert res["baseline"]["pv_export_revenue_eur"] > 0.0

    def test_unmet_demand_and_tes_peak_relief(self) -> None:
        # Peak demand 800 kW_th exceeds total generator capacity (500 kW_th);
        # TES starting charged at soc_init=0.80 relieves unmet heat cleanly!
        res = simulate_industrial_fuel_switching(
            {
                "heat_demand_kw_th": [300.0, 800.0, 300.0],
                "electricity_price_eur_per_kwh": 0.08,
                "gas_price_eur_per_kwh": 0.05,
                "eua_price_eur_per_tco2": 80.0,
                "gas_boiler": {"max_th_kw": 500.0},
                "tes": {
                    "capacity_kwh_th": 1000.0,
                    "max_charge_kw_th": 300.0,
                    "max_discharge_kw_th": 400.0,
                    "soc_min": 0.10,
                    "soc_max": 0.90,
                    "soc_init": 0.80,
                },
                "ets_cbam": {"year": 2034},
            }
        )
        assert res["baseline"]["unmet_heat_kwh_th"] == pytest.approx(300.0)
        assert res["hybrid"]["unmet_heat_kwh_th"] < res["baseline"]["unmet_heat_kwh_th"]
        assert res["conservation"]["all_balanced"] is True

    def test_tes_selected_when_eliminating_unmet_heat_at_identical_cost(self) -> None:
        # Case A regression: pre-charged TES eliminates 100 kWh_th unmet heat while
        # gas boiler still runs at full 500 kW_th capacity (identical total cost).
        res = simulate_industrial_fuel_switching(
            {
                "heat_demand_kw_th": [600.0],
                "electricity_price_eur_per_kwh": 0.10,
                "gas_price_eur_per_kwh": 0.05,
                "eua_price_eur_per_tco2": 80.0,
                "gas_boiler": {"max_th_kw": 500.0},
                "tes": {
                    "capacity_kwh_th": 500.0,
                    "max_charge_kw_th": 200.0,
                    "max_discharge_kw_th": 100.0,
                    "eta_charge": 1.0,
                    "eta_discharge": 1.0,
                    "standby_loss_per_hour": 0.0,
                    "soc_min": 0.0,
                    "soc_max": 1.0,
                    "soc_init": 0.5,
                },
                "ets_cbam": {"year": 2034},
            }
        )
        assert res["metadata"]["selected_strategy"] == "hybrid_tes"
        assert res["baseline"]["unmet_heat_kwh_th"] == pytest.approx(100.0)
        assert res["hybrid"]["unmet_heat_kwh_th"] == pytest.approx(0.0, abs=1e-12)
        assert res["hybrid"]["tes_discharge_kwh_th"] == pytest.approx(100.0)
        assert res["hybrid"]["total_cost_eur"] == pytest.approx(
            res["baseline"]["total_cost_eur"]
        )
        assert res["comparison"]["dominance_satisfied"] is True
        assert res["conservation"]["all_balanced"] is True

    def test_tes_selected_when_offpeak_charging_reduces_unmet_heat_at_higher_cost(
        self,
    ) -> None:
        # Case B regression: empty TES charges 50 kWh_th off-peak at step 0 and
        # discharges 48.02 kWh_th at step 1, cutting unmet heat from 50.0 -> 1.98 kWh_th
        # despite strictly higher total cost than infeasible direct dispatch.
        base_cfg: dict[str, Any] = {
            "heat_demand_kw_th": [200.0, 800.0],
            "electricity_price_eur_per_kwh": [0.02, 0.25],
            "gas_price_eur_per_kwh": 0.06,
            "eua_price_eur_per_tco2": 100.0,
            "gas_boiler": {"max_th_kw": 500.0},
            "electric_boiler": {"max_th_kw": 250.0, "eta_elec_boiler": 0.99},
            "ets_cbam": {"year": 2034},
        }
        no_tes = simulate_industrial_fuel_switching(base_cfg)
        with_tes = simulate_industrial_fuel_switching(
            {
                **base_cfg,
                "tes": {
                    "capacity_kwh_th": 500.0,
                    "max_charge_kw_th": 50.0,
                    "max_discharge_kw_th": 100.0,
                    "eta_charge": 0.98,
                    "eta_discharge": 0.98,
                    "standby_loss_per_hour": 0.0,
                    "soc_min": 0.0,
                    "soc_max": 1.0,
                    "soc_init": 0.0,
                },
            }
        )
        assert no_tes["hybrid"]["unmet_heat_kwh_th"] == pytest.approx(50.0)
        assert with_tes["metadata"]["selected_strategy"] == "hybrid_tes"
        assert with_tes["hybrid"]["unmet_heat_kwh_th"] == pytest.approx(1.98, abs=1e-9)
        assert with_tes["hybrid"]["tes_charge_kwh_th"] == pytest.approx(50.0)
        assert with_tes["hybrid"]["tes_discharge_kwh_th"] == pytest.approx(
            48.02, abs=1e-9
        )
        assert with_tes["hybrid"]["total_cost_eur"] > no_tes["hybrid"]["total_cost_eur"]
        assert with_tes["comparison"]["dominance_satisfied"] is True
        assert with_tes["conservation"]["all_balanced"] is True

    def test_zero_demand_and_compact_output(self) -> None:
        res = simulate_industrial_fuel_switching(
            {
                "heat_demand_kw_th": [0.0, 0.0, 0.0],
                "electricity_price_eur_per_kwh": 0.05,
                "gas_price_eur_per_kwh": 0.04,
                "gas_boiler": {"max_th_kw": 100.0},
                "include_timeseries": False,
            }
        )
        assert "timeseries" not in res
        assert res["hybrid"]["total_cost_eur"] == 0.0
        assert res["comparison"]["total_cost_savings_pct"] is None
        assert res["comparison"]["dominance_satisfied"] is True
        assert res["conservation"]["all_balanced"] is True


# ---------------------------------------------------------------------------
# 5. Adversarial Randomized Dominance & Conservation Fuzz (>= 180 trials)
# ---------------------------------------------------------------------------
class TestAdversarialFuzz:
    def test_180_randomized_adversarial_dominance_and_conservation_trials(self) -> None:
        rng = random.Random(20260222)
        cbam_years = [2025, 2026, 2027, 2028, 2029, 2030, 2031, 2032, 2033, 2034]

        for trial in range(180):
            n_steps = rng.choice([12, 24, 36, 48])
            dt_hours = rng.choice([0.25, 0.5, 1.0])
            scale_kw = rng.choice([50.0, 500.0, 5_000.0, 50_000.0, 100_000.0])

            # Ensure gas boiler covers full demand so strict cost dominance applies.
            gas_max = scale_kw * rng.uniform(1.0, 1.3)
            demand = [scale_kw * rng.uniform(0.0, 1.0) for _ in range(n_steps)]

            # Include negative EPEX prices, extreme spikes, and zero prices.
            elec_prices = [rng.uniform(-0.08, 0.30) for _ in range(n_steps)]
            gas_prices = [rng.uniform(0.01, 0.12) for _ in range(n_steps)]
            varying_eua = rng.random() < 0.35
            if varying_eua:
                eua_prices: Any = [rng.uniform(0.0, 250.0) for _ in range(n_steps)]
            else:
                eua_prices = rng.uniform(0.0, 250.0)

            grid_co2 = [rng.uniform(0.0, 0.80) for _ in range(n_steps)]
            pv_gen = (
                [scale_kw * rng.uniform(0.0, 0.5) for _ in range(n_steps)]
                if rng.random() < 0.75
                else 0.0
            )
            pv_export = rng.uniform(0.0, 0.06) if rng.random() < 0.4 else 0.0
            grid_limit = (
                scale_kw * rng.uniform(0.05, 1.5) if rng.random() < 0.6 else None
            )
            demand_charge = rng.uniform(0.0, 25.0) if rng.random() < 0.5 else 0.0

            eb_max = scale_kw * rng.uniform(0.0, 1.2) if rng.random() < 0.8 else 0.0
            hp_max = scale_kw * rng.uniform(0.0, 0.8) if rng.random() < 0.8 else 0.0
            cf_max = scale_kw * rng.uniform(0.0, 0.9) if rng.random() < 0.7 else 0.0

            use_tes = rng.random() < 0.75
            tes_cfg: dict[str, Any] | None = None
            if use_tes:
                soc_min = rng.uniform(0.0, 0.25)
                soc_max = rng.uniform(max(soc_min + 0.1, 0.5), 1.0)
                soc_init = rng.uniform(soc_min, soc_max)
                tes_cfg = {
                    "capacity_kwh_th": scale_kw * rng.uniform(1.0, 5.0),
                    "max_charge_kw_th": scale_kw * rng.uniform(0.1, 0.8),
                    "max_discharge_kw_th": scale_kw * rng.uniform(0.1, 0.8),
                    "eta_charge": rng.uniform(0.85, 1.0),
                    "eta_discharge": rng.uniform(0.85, 1.0),
                    "standby_loss_per_hour": rng.uniform(0.0, 0.03),
                    "soc_min": soc_min,
                    "soc_max": soc_max,
                    "soc_init": soc_init,
                }

            year = rng.choice(cbam_years)
            prod_tonnes = (
                scale_kw * n_steps * dt_hours * 1e-4 * rng.uniform(0.0, 4.0)
                if rng.random() < 0.7
                else 0.0
            )
            benchmark = rng.uniform(0.0, 2.0)

            params: dict[str, Any] = {
                "heat_demand_kw_th": demand,
                "dt_hours": dt_hours,
                "electricity_price_eur_per_kwh": elec_prices,
                "gas_price_eur_per_kwh": gas_prices,
                "eua_price_eur_per_tco2": eua_prices,
                "grid_co2_kg_per_kwh": grid_co2,
                "pv_generation_kw": pv_gen,
                "pv_export_price_eur_per_kwh": pv_export,
                "grid_import_limit_kw": grid_limit,
                "demand_charge_eur_per_kw": demand_charge,
                "gas_boiler": {
                    "max_th_kw": gas_max,
                    "eta_gas": rng.uniform(0.75, 0.98),
                    "gas_co2_kg_per_kwh_fuel": rng.uniform(0.18, 0.22),
                    "om_eur_per_kwh_th": rng.uniform(0.0, 0.005),
                },
                "electric_boiler": {
                    "max_th_kw": eb_max,
                    "eta_elec_boiler": rng.uniform(0.95, 1.0),
                    "om_eur_per_kwh_th": rng.uniform(0.0, 0.003),
                },
                "hthp": {
                    "max_th_kw": hp_max,
                    "cop_hthp": [rng.uniform(1.8, 4.2) for _ in range(n_steps)]
                    if rng.random() < 0.4
                    else rng.uniform(1.8, 4.2),
                    "om_eur_per_kwh_th": rng.uniform(0.0, 0.006),
                },
                "clean_fuel_burner": {
                    "max_th_kw": cf_max,
                    "eta_clean_fuel": rng.uniform(0.80, 0.98),
                    "clean_fuel_co2_kg_per_kwh_fuel": rng.choice([0.0, 0.02, 0.05]),
                    "clean_fuel_eur_per_kwh": rng.uniform(0.04, 0.22),
                    "om_eur_per_kwh_th": rng.uniform(0.0, 0.004),
                    "fuel_name": rng.choice(["green_h2", "biomethane"]),
                },
                "tes": tes_cfg,
                "ets_cbam": {
                    "year": year,
                    "production_tonnes": prod_tonnes,
                    "benchmark_tco2_per_tonne": benchmark,
                    "include_scope2_in_carbon_price": rng.random() < 0.5,
                    "tradeable_free_allocation": rng.random() < 0.35,
                },
            }

            res = simulate_industrial_fuel_switching(params)

            # 1. Dominance guarantee (gas covers demand in all trials).
            base_cost = res["baseline"]["total_cost_eur"]
            hyb_cost = res["hybrid"]["total_cost_eur"]
            cost_tol = _tol(max(1.0, abs(base_cost), abs(hyb_cost)))
            assert hyb_cost <= base_cost + cost_tol, (
                f"Trial {trial}: hybrid {hyb_cost} > baseline {base_cost}"
            )
            assert res["comparison"]["dominance_satisfied"] is True

            # 2. Exact conservation guarantee.
            assert res["conservation"]["all_balanced"] is True, (
                f"Trial {trial}: conservation failed {res['conservation']}"
            )

            # 3. Physical bounds on every step.
            ts = res["timeseries"]
            if grid_limit is not None:
                assert max(ts["grid_import_kw"]) <= grid_limit + _tol(
                    max(1.0, grid_limit)
                )
            if tes_cfg is not None:
                for ch, dis in zip(
                    ts["tes_charge_kw_th"], ts["tes_discharge_kw_th"], strict=True
                ):
                    assert not (ch > 1e-9 and dis > 1e-9)
                for soc in ts["tes_soc"]:
                    assert tes_cfg["soc_min"] - 1e-9 <= soc <= tes_cfg["soc_max"] + 1e-9


# ---------------------------------------------------------------------------
# 6. Full-Year 8,760h and 15-min 35,040-step Industrial Scale Zero-Drift Runs
# ---------------------------------------------------------------------------
class TestFullYearIndustrialScale:
    @pytest.mark.parametrize(
        ("n_steps", "dt_hours"),
        [
            (8_760, 1.0),
            (35_040, 0.25),
        ],
    )
    def test_100mw_industrial_hub_zero_drift(
        self, n_steps: int, dt_hours: float
    ) -> None:
        # 100 MW_th chemical process-heat hub + 500 MWh_th thermal-oil TES.
        # Note: zero wall-clock timing assertions per engineering guidelines.
        steps_per_day = int(round(24.0 / dt_hours))
        demand = [
            75_000.0
            + 25_000.0 * math.sin(2.0 * math.pi * (t % steps_per_day) / steps_per_day)
            for t in range(n_steps)
        ]
        elec = [
            0.065
            + 0.085
            * math.sin(2.0 * math.pi * ((t % steps_per_day) / steps_per_day - 0.25))
            for t in range(n_steps)
        ]
        pv = [
            max(
                0.0,
                20_000.0
                * math.sin(
                    2.0 * math.pi * ((t % steps_per_day) / steps_per_day - 0.25)
                ),
            )
            for t in range(n_steps)
        ]

        res = simulate_industrial_fuel_switching(
            {
                "heat_demand_kw_th": demand,
                "dt_hours": dt_hours,
                "electricity_price_eur_per_kwh": elec,
                "gas_price_eur_per_kwh": 0.045,
                "eua_price_eur_per_tco2": 105.0,
                "grid_co2_kg_per_kwh": 0.210,
                "pv_generation_kw": pv,
                "grid_import_limit_kw": 80_000.0,
                "gas_boiler": {"max_th_kw": 110_000.0, "eta_gas": 0.90},
                "electric_boiler": {"max_th_kw": 60_000.0, "eta_elec_boiler": 0.99},
                "hthp": {"max_th_kw": 40_000.0, "cop_hthp": 2.9},
                "clean_fuel_burner": {
                    "max_th_kw": 30_000.0,
                    "eta_clean_fuel": 0.90,
                    "clean_fuel_eur_per_kwh": 0.095,
                    "clean_fuel_co2_kg_per_kwh_fuel": 0.0,
                    "fuel_name": "biomethane",
                },
                "tes": {
                    "capacity_kwh_th": 500_000.0,
                    "max_charge_kw_th": 50_000.0,
                    "max_discharge_kw_th": 50_000.0,
                    "eta_charge": 0.98,
                    "eta_discharge": 0.98,
                    "standby_loss_per_hour": 0.002,
                    "soc_min": 0.10,
                    "soc_max": 0.95,
                    "soc_init": 0.20,
                },
                "ets_cbam": {
                    "year": 2030,
                    "production_tonnes": 250_000.0,
                    "benchmark_tco2_per_tonne": 0.40,
                    "include_scope2_in_carbon_price": False,
                    "tradeable_free_allocation": False,
                },
                "include_timeseries": False,
            }
        )

        assert res["metadata"]["n_steps"] == n_steps
        assert res["metadata"]["horizon_hours"] == pytest.approx(8760.0)
        assert res["conservation"]["all_balanced"] is True
        assert res["comparison"]["dominance_satisfied"] is True
        assert res["comparison"]["total_cost_savings_eur"] > 0.0
        assert res["comparison"]["avoided_scope1_tco2"] > 0.0
        assert res["hybrid"]["electrification_share"] > 0.0


# ---------------------------------------------------------------------------
# 7. Strict Input Validation Edge Cases
# ---------------------------------------------------------------------------
class TestStrictValidation:
    def _valid_params(self) -> dict[str, Any]:
        return {
            "heat_demand_kw_th": [100.0, 200.0],
            "electricity_price_eur_per_kwh": [0.05, 0.08],
            "gas_price_eur_per_kwh": 0.04,
            "gas_boiler": {"max_th_kw": 250.0},
        }

    def test_missing_required_fields_raise(self) -> None:
        for key in (
            "heat_demand_kw_th",
            "electricity_price_eur_per_kwh",
            "gas_price_eur_per_kwh",
            "gas_boiler",
        ):
            bad = self._valid_params()
            del bad[key]
            with pytest.raises(ValueError):
                simulate_industrial_fuel_switching(bad)

        bad_gb = self._valid_params()
        bad_gb["gas_boiler"] = {}
        with pytest.raises(ValueError):
            simulate_industrial_fuel_switching(bad_gb)

    @pytest.mark.parametrize(
        "bad_val", [math.nan, math.inf, -math.inf, True, False, "10"]
    )
    def test_non_finite_and_bool_rejected(self, bad_val: Any) -> None:
        bad = self._valid_params()
        bad["gas_price_eur_per_kwh"] = bad_val
        with pytest.raises(ValueError):
            simulate_industrial_fuel_switching(bad)

        bad_d = self._valid_params()
        bad_d["heat_demand_kw_th"] = [100.0, bad_val]
        with pytest.raises(ValueError):
            simulate_industrial_fuel_switching(bad_d)

    def test_empty_or_mismatched_series_rejected(self) -> None:
        bad = self._valid_params()
        bad["heat_demand_kw_th"] = []
        with pytest.raises(ValueError):
            simulate_industrial_fuel_switching(bad)

        bad_len = self._valid_params()
        bad_len["electricity_price_eur_per_kwh"] = [0.05, 0.06, 0.07]
        with pytest.raises(ValueError):
            simulate_industrial_fuel_switching(bad_len)

        bad_type = self._valid_params()
        bad_type["gas_price_eur_per_kwh"] = "0.05"
        with pytest.raises(ValueError):
            simulate_industrial_fuel_switching(bad_type)

    def test_invalid_efficiencies_cops_dt_and_negative_values_rejected(self) -> None:
        cases: list[dict[str, Any]] = [
            {"dt_hours": 0.0},
            {"dt_hours": -1.0},
            {"gas_price_eur_per_kwh": -0.01},
            {"eua_price_eur_per_tco2": -10.0},
            {"grid_import_limit_kw": -1.0},
            {"demand_charge_eur_per_kw": -5.0},
            {"heat_demand_kw_th": [-10.0, 100.0]},
            {"gas_boiler": {"max_th_kw": 250.0, "eta_gas": 0.0}},
            {"gas_boiler": {"max_th_kw": 250.0, "eta_gas": 1.1}},
            {"electric_boiler": {"max_th_kw": 100.0, "eta_elec_boiler": 1.05}},
            {"hthp": {"max_th_kw": 100.0, "cop_hthp": 0.8}},
            {"hthp": {"max_th_kw": 100.0, "cop_hthp": [2.5, 0.5]}},
            {"clean_fuel_burner": {"max_th_kw": 100.0, "fuel_name": "   "}},
            {"include_timeseries": "yes"},
            {"ets_cbam": {"year": True}},
            {"ets_cbam": {"year": 2026, "production_tonnes": -1.0}},
            {"ets_cbam": {"year": 2026, "include_scope2_in_carbon_price": 1}},
        ]
        for override in cases:
            cfg = self._valid_params()
            cfg.update(override)
            with pytest.raises(ValueError):
                simulate_industrial_fuel_switching(cfg)

    def test_invalid_tes_soc_and_standby_rejected(self) -> None:
        tes_cases: list[dict[str, Any]] = [
            {"capacity_kwh_th": -10.0},
            {"capacity_kwh_th": 100.0, "standby_loss_per_hour": 1.0},
            {"capacity_kwh_th": 100.0, "standby_loss_per_hour": -0.01},
            {"capacity_kwh_th": 100.0, "soc_max": 1.1},
            {"capacity_kwh_th": 100.0, "soc_min": 0.6, "soc_max": 0.4, "soc_init": 0.5},
            {"capacity_kwh_th": 100.0, "soc_min": 0.2, "soc_max": 0.8, "soc_init": 0.1},
            {"capacity_kwh_th": 100.0, "soc_min": 0.2, "soc_max": 0.8, "soc_init": 0.9},
        ]
        for tes_bad in tes_cases:
            cfg = self._valid_params()
            cfg["tes"] = tes_bad
            with pytest.raises(ValueError):
                simulate_industrial_fuel_switching(cfg)

    def test_non_mapping_params_rejected(self) -> None:
        with pytest.raises(ValueError):
            simulate_industrial_fuel_switching(["not", "a", "dict"])  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            compute_carbon_switching_price("bad")  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            compute_ets_cbam_accounting(123)  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            compute_ets_cbam_accounting(
                {
                    "year": False,
                    "scope1_emissions_tco2": 10.0,
                    "eua_price_eur_per_tco2": 50.0,
                }
            )
