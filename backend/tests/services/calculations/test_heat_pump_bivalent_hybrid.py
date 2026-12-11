"""Comprehensive tests for EN 14825 / NEN 7120 hybrid bivalent HP + condensing boiler engine."""

from __future__ import annotations

import math
import random
from typing import Any

import pytest

from app.services.calculations.heat_pump_bivalent_hybrid import (
    calculate_bivalent_hybrid_dispatch,
    calculate_condensing_boiler_efficiency,
    calculate_hp_cop,
    calculate_hp_max_thermal_kw,
    calculate_switchover_cops,
    calculate_thermal_bivalence_point,
    calculate_weather_compensated_temperatures,
)


def _tol(scale: float) -> float:
    return max(1e-12, 1e-9 * abs(scale))


# ---------------------------------------------------------------------------
# 1. Weather-compensated heating curve
# ---------------------------------------------------------------------------
class TestWeatherCompensatedCurve:
    def test_endpoints_clamping_and_return_temp(self) -> None:
        cold = calculate_weather_compensated_temperatures(-10.0)
        assert cold["t_supply_c"] == pytest.approx(55.0, abs=1e-12)
        assert cold["t_return_c"] == pytest.approx(48.0, abs=1e-12)

        below_design = calculate_weather_compensated_temperatures(-25.0)
        assert below_design["t_supply_c"] == pytest.approx(55.0, abs=1e-12)
        assert below_design["t_return_c"] == pytest.approx(48.0, abs=1e-12)

        mild = calculate_weather_compensated_temperatures(16.0)
        assert mild["t_supply_c"] == pytest.approx(30.0, abs=1e-12)
        assert mild["t_return_c"] == pytest.approx(23.0, abs=1e-12)

        summer = calculate_weather_compensated_temperatures(32.0)
        assert summer["t_supply_c"] == pytest.approx(30.0, abs=1e-12)
        assert summer["t_return_c"] == pytest.approx(23.0, abs=1e-12)

        # Midpoint between -10 and +16 is +3.0 °C -> midpoint supply = 42.5 °C
        mid = calculate_weather_compensated_temperatures(3.0)
        assert mid["t_supply_c"] == pytest.approx(42.5, abs=1e-12)
        assert mid["t_return_c"] == pytest.approx(35.5, abs=1e-12)

    def test_monotonicity_across_ambient_range(self) -> None:
        temps = [-20.0 + 0.5 * i for i in range(120)]
        supplies = [
            calculate_weather_compensated_temperatures(t)["t_supply_c"] for t in temps
        ]
        for prev, curr in zip(supplies, supplies[1:]):
            assert curr <= prev + 1e-12


# ---------------------------------------------------------------------------
# 2. HP capacity & Carnot-Lorentz COP with frosting/defrost zone
# ---------------------------------------------------------------------------
class TestHeatPumpPhysics:
    def test_hp_capacity_rating_derating_cutoff_and_cap(self) -> None:
        # Exact at A7 rating point
        assert calculate_hp_max_thermal_kw(
            7.0, hp_rated_thermal_kw=100.0
        ) == pytest.approx(100.0, abs=1e-12)
        # Linear derating at -3 °C (10 K below rating * 2.5%/K = -25%)
        assert calculate_hp_max_thermal_kw(
            -3.0, hp_rated_thermal_kw=100.0
        ) == pytest.approx(75.0, abs=1e-12)
        # Positive right at cutoff (-15 °C), strictly zero below cutoff
        assert calculate_hp_max_thermal_kw(
            -15.0, hp_rated_thermal_kw=100.0
        ) == pytest.approx(45.0, abs=1e-12)
        assert calculate_hp_max_thermal_kw(-15.01, hp_rated_thermal_kw=100.0) == 0.0
        # Capped at max multiplier in warm weather (7 + 0.15/0.025 = 13 °C)
        assert calculate_hp_max_thermal_kw(
            25.0, hp_rated_thermal_kw=100.0
        ) == pytest.approx(115.0, abs=1e-12)
        # Zero rated capacity
        assert calculate_hp_max_thermal_kw(7.0, hp_rated_thermal_kw=0.0) == 0.0
        # Steep derating clamps cleanly to 0.0 instead of negative
        assert (
            calculate_hp_max_thermal_kw(
                -10.0,
                hp_rated_thermal_kw=100.0,
                hp_capacity_slope_per_k=0.10,
                t_hp_cutoff_c=-20.0,
            )
            == 0.0
        )

    def test_cop_frosting_zone_continuity_and_defrost_dip(self) -> None:
        # Fine sweep across [-6 °C, +6 °C] with fixed supply 40 °C
        grid = [-6.0 + 0.1 * i for i in range(121)]
        cops_defrost = [calculate_hp_cop(t, 40.0) for t in grid]
        cops_no_defrost = [
            calculate_hp_cop(t, 40.0, defrost_penalty_max=0.0) for t in grid
        ]

        # Continuity: adjacent 0.1 °C steps must vary smoothly
        for prev, curr in zip(cops_defrost, cops_defrost[1:]):
            assert abs(curr - prev) < 0.05

        # Peak defrost dip right at defrost_center_c = 0.5 °C matches (1 - 0.12)
        cop_peak = calculate_hp_cop(0.5, 40.0)
        cop_peak_no_def = calculate_hp_cop(0.5, 40.0, defrost_penalty_max=0.0)
        assert cop_peak == pytest.approx(0.88 * cop_peak_no_def, rel=1e-12)

        # Far from frosting zone (-15 °C or +15 °C), defrost penalty vanishes
        assert calculate_hp_cop(15.0, 40.0) == pytest.approx(
            calculate_hp_cop(15.0, 40.0, defrost_penalty_max=0.0), rel=1e-6
        )
        # Defrost COP is strictly <= no-defrost COP everywhere
        for c_d, c_nd in zip(cops_defrost, cops_no_defrost):
            assert c_d <= c_nd + 1e-12

    def test_cop_guards_zero_and_negative_lift_and_clamps(self) -> None:
        # Zero lift (t_amb == t_supply) and negative lift (t_amb > t_supply)
        cop_zero_lift = calculate_hp_cop(30.0, 30.0)
        cop_neg_lift = calculate_hp_cop(45.0, 30.0)
        assert cop_zero_lift == pytest.approx(7.0, abs=1e-12)
        assert cop_neg_lift == pytest.approx(7.0, abs=1e-12)

        # Extreme cold lift clamps at cop_min
        cop_cold = calculate_hp_cop(
            -40.0, 90.0, hp_carnot_efficiency=0.25, hp_cop_min=1.2
        )
        assert cop_cold == pytest.approx(1.2, abs=1e-12)


# ---------------------------------------------------------------------------
# 3. Condensing gas boiler efficiency (HHV basis)
# ---------------------------------------------------------------------------
class TestCondensingBoilerEfficiency:
    def test_dew_point_curve_bounds_midpoint_and_monotonicity(self) -> None:
        assert calculate_condensing_boiler_efficiency(60.0) == pytest.approx(
            0.86, abs=1e-12
        )
        assert calculate_condensing_boiler_efficiency(55.0) == pytest.approx(
            0.86, abs=1e-12
        )
        assert calculate_condensing_boiler_efficiency(30.0) == pytest.approx(
            0.96, abs=1e-12
        )
        assert calculate_condensing_boiler_efficiency(20.0) == pytest.approx(
            0.96, abs=1e-12
        )
        # Exact cosine midpoint at 42.5 °C
        assert calculate_condensing_boiler_efficiency(42.5) == pytest.approx(
            0.91, abs=1e-12
        )

        temps = [25.0 + 0.5 * i for i in range(71)]
        etas = [calculate_condensing_boiler_efficiency(t) for t in temps]
        for e in etas:
            assert 0.0 < e <= 1.0
        for prev, curr in zip(etas, etas[1:]):
            assert curr <= prev + 1e-12


# ---------------------------------------------------------------------------
# 4. Analytical thermal bivalence point & economic / CO2 switchover COPs
# ---------------------------------------------------------------------------
class TestAnalyticalSwitchoverPoints:
    def test_thermal_bivalence_interior_exact_identity(self) -> None:
        biv = calculate_thermal_bivalence_point(
            design_heat_load_kw=20.0,
            hp_rated_thermal_kw=12.0,
        )
        assert biv["is_monovalent_at_design"] is False
        t_biv = float(biv["t_biv_thermal_c"])
        assert -10.0 < t_biv < 16.0
        assert float(biv["q_hp_at_biv_kw"]) == pytest.approx(
            float(biv["q_load_at_biv_kw"]), abs=1e-12
        )
        # Cross-check against standalone HP capacity curve
        q_hp_check = calculate_hp_max_thermal_kw(t_biv, hp_rated_thermal_kw=12.0)
        assert q_hp_check == pytest.approx(float(biv["q_load_at_biv_kw"]), abs=1e-12)

    def test_thermal_bivalence_special_regimes(self) -> None:
        # 1. Monovalent at design temperature
        mono = calculate_thermal_bivalence_point(
            design_heat_load_kw=10.0, hp_rated_thermal_kw=30.0
        )
        assert mono["is_monovalent_at_design"] is True
        assert mono["t_biv_thermal_c"] == pytest.approx(-10.0, abs=1e-12)

        # 2. Zero design load -> monovalent at design
        zero_load = calculate_thermal_bivalence_point(
            design_heat_load_kw=0.0, hp_rated_thermal_kw=10.0
        )
        assert zero_load["is_monovalent_at_design"] is True

        # 3. Zero HP capacity -> bivalence at heating cutoff
        zero_hp = calculate_thermal_bivalence_point(
            design_heat_load_kw=20.0, hp_rated_thermal_kw=0.0
        )
        assert zero_hp["is_monovalent_at_design"] is False
        assert zero_hp["t_biv_thermal_c"] == pytest.approx(16.0, abs=1e-12)

        # 4. HP jumps above load right at t_hp_cutoff_c
        jump = calculate_thermal_bivalence_point(
            design_heat_load_kw=20.0,
            hp_rated_thermal_kw=25.0,
            t_hp_cutoff_c=-2.0,
        )
        assert jump["is_monovalent_at_design"] is False
        assert jump["t_biv_thermal_c"] == pytest.approx(-2.0, abs=1e-12)

        # 5. Constant capacity (slope == 0.0)
        flat = calculate_thermal_bivalence_point(
            design_heat_load_kw=26.0,
            hp_rated_thermal_kw=13.0,
            hp_capacity_slope_per_k=0.0,
        )
        assert flat["t_biv_thermal_c"] == pytest.approx(3.0, abs=1e-12)
        assert flat["q_hp_at_biv_kw"] == pytest.approx(13.0, abs=1e-12)

        # 6. Intersection in capped warm region (T > t_cap)
        capped = calculate_thermal_bivalence_point(
            design_heat_load_kw=100.0,
            hp_rated_thermal_kw=5.0,
            hp_capacity_slope_per_k=0.05,
            hp_max_capacity_multiplier=1.05,
        )
        assert float(capped["q_hp_at_biv_kw"]) == pytest.approx(5.25, abs=1e-12)
        assert float(capped["q_load_at_biv_kw"]) == pytest.approx(5.25, abs=1e-12)

        # 7. Steep slope where HP capacity stays zero across entire [t_lo, t_cutoff]
        dead_hp = calculate_thermal_bivalence_point(
            design_heat_load_kw=20.0,
            hp_rated_thermal_kw=10.0,
            t_rating_c=25.0,
            hp_capacity_slope_per_k=0.20,
        )
        assert dead_hp["t_biv_thermal_c"] == pytest.approx(16.0, abs=1e-12)

    def test_economic_and_co2_switchover_cops(self) -> None:
        res = calculate_switchover_cops(
            elec_import_price_eur_per_kwh=0.25,
            gas_price_eur_per_kwh=0.10,
            eta_boiler=0.94,
            elec_emission_factor_kg_per_kwh=0.30,
            gas_emission_factor_kg_per_kwh=0.182,
            carbon_price_eur_per_ton=100.0,
            include_elec_carbon_cost=False,
        )
        expected_p_gas = 0.10 + 0.182 * 100.0 / 1000.0
        assert res["p_gas_eff_eur_per_kwh"] == pytest.approx(expected_p_gas, rel=1e-12)
        assert res["p_elec_eff_eur_per_kwh"] == pytest.approx(0.25, rel=1e-12)
        assert res["cop_econ"] == pytest.approx(
            (0.25 / expected_p_gas) * 0.94, rel=1e-12
        )
        assert res["cop_co2"] == pytest.approx((0.30 / 0.182) * 0.94, rel=1e-12)

        # With electricity indirect carbon cost enabled
        res_inc = calculate_switchover_cops(
            elec_import_price_eur_per_kwh=0.25,
            gas_price_eur_per_kwh=0.10,
            eta_boiler=0.94,
            elec_emission_factor_kg_per_kwh=0.30,
            gas_emission_factor_kg_per_kwh=0.182,
            carbon_price_eur_per_ton=100.0,
            include_elec_carbon_cost=True,
        )
        expected_p_elec = 0.25 + 0.30 * 100.0 / 1000.0
        assert res_inc["p_elec_eff_eur_per_kwh"] == pytest.approx(
            expected_p_elec, rel=1e-12
        )
        assert res_inc["cop_econ"] == pytest.approx(
            (expected_p_elec / expected_p_gas) * 0.94, rel=1e-12
        )

        # Zero gas price & zero gas EF return None safely
        res_zero = calculate_switchover_cops(
            elec_import_price_eur_per_kwh=0.20,
            gas_price_eur_per_kwh=0.0,
            eta_boiler=0.90,
            gas_emission_factor_kg_per_kwh=0.0,
            carbon_price_eur_per_ton=0.0,
        )
        assert res_zero["cop_econ"] is None
        assert res_zero["cop_co2"] is None

    def test_single_step_switchover_boundary_behavior(self) -> None:
        # At T_amb = 7.0 °C, check exact COP and boiler efficiency, then test
        # electricity prices just below and just above the economic break-even.
        temps = calculate_weather_compensated_temperatures(7.0)
        cop = calculate_hp_cop(7.0, temps["t_supply_c"])
        eta_b = calculate_condensing_boiler_efficiency(temps["t_return_c"])
        gas_p = 0.10
        p_elec_breakeven = (gas_p / eta_b) * cop

        base: dict[str, Any] = {
            "outdoor_temp_c": [7.0],
            "heat_demand_kw": [10.0],
            "hp_rated_thermal_kw": 20.0,
            "boiler_rated_thermal_kw": 30.0,
            "gas_price_eur_per_kwh": gas_p,
        }

        below = calculate_bivalent_hybrid_dispatch(
            {**base, "elec_import_price_eur_per_kwh": p_elec_breakeven * 0.99}
        )
        above = calculate_bivalent_hybrid_dispatch(
            {**base, "elec_import_price_eur_per_kwh": p_elec_breakeven * 1.01}
        )
        assert below["strategies"]["price_optimal_hybrid"]["kpis"][
            "total_hp_thermal_kwh"
        ] == pytest.approx(10.0, abs=1e-12)
        assert above["strategies"]["price_optimal_hybrid"]["kpis"][
            "total_boiler_thermal_kwh"
        ] == pytest.approx(10.0, abs=1e-12)


# ---------------------------------------------------------------------------
# 5. Sequential PV tranches & negative electricity price non-convexity
# ---------------------------------------------------------------------------
class TestPVTranchesAndNegativePrices:
    def test_sequential_curtailed_exportable_grid_tranches(self) -> None:
        # Construct step where:
        # - Curtailed PV (cost 0.0) is cheaper than boiler -> HP MUST take it
        # - Exportable PV (p_exp = 0.20) is cheaper than boiler (p_gas/eta * cop = 0.40) -> HP takes it
        # - Grid import (p_imp = 0.60) is MORE expensive than boiler -> HP stops right at PV!
        temps = calculate_weather_compensated_temperatures(7.0)
        cop = calculate_hp_cop(7.0, temps["t_supply_c"])
        eta_b = calculate_condensing_boiler_efficiency(temps["t_return_c"])
        # Target break-even elec price ~ 0.40 EUR/kWh
        gas_p = (0.40 / cop) * eta_b

        res = calculate_bivalent_hybrid_dispatch(
            {
                "outdoor_temp_c": [7.0],
                "heat_demand_kw": [40.0],
                "hp_rated_thermal_kw": 50.0,
                "boiler_rated_thermal_kw": 50.0,
                "pv_kw": [6.0],
                "aux_elec_kw": [1.0],  # 5.0 kW PV left for HP
                "max_grid_export_kw": 2.0,  # 3.0 kW curtailed + 2.0 kW exportable
                "elec_import_price_eur_per_kwh": [0.60],
                "elec_export_price_eur_per_kwh": [0.20],
                "gas_price_eur_per_kwh": [gas_p],
            }
        )
        po = res["strategies"]["price_optimal_hybrid"]
        assert po["timeseries"]["hp_elec_kw"][0] == pytest.approx(5.0, abs=1e-11)
        assert po["timeseries"]["grid_import_kw"][0] == pytest.approx(0.0, abs=1e-11)
        assert po["timeseries"]["grid_export_kw"][0] == pytest.approx(0.0, abs=1e-11)
        assert po["timeseries"]["pv_curtailed_kw"][0] == pytest.approx(0.0, abs=1e-11)
        assert po["conservation"]["electrical_balance_ok"] is True

        # Now raise p_exp = 0.50 > break-even (0.40) -> HP should take ONLY the 3.0 kW
        # curtailed tranche and leave 2.0 kW to export!
        res2 = calculate_bivalent_hybrid_dispatch(
            {
                "outdoor_temp_c": [7.0],
                "heat_demand_kw": [40.0],
                "hp_rated_thermal_kw": 50.0,
                "boiler_rated_thermal_kw": 50.0,
                "pv_kw": [6.0],
                "aux_elec_kw": [1.0],
                "max_grid_export_kw": 2.0,
                "elec_import_price_eur_per_kwh": [0.60],
                "elec_export_price_eur_per_kwh": [0.50],
                "gas_price_eur_per_kwh": [gas_p],
            }
        )
        po2 = res2["strategies"]["price_optimal_hybrid"]
        assert po2["timeseries"]["hp_elec_kw"][0] == pytest.approx(3.0, abs=1e-11)
        assert po2["timeseries"]["grid_export_kw"][0] == pytest.approx(2.0, abs=1e-11)
        assert po2["timeseries"]["pv_curtailed_kw"][0] == pytest.approx(0.0, abs=1e-11)
        assert po2["timeseries"]["grid_import_kw"][0] == pytest.approx(0.0, abs=1e-11)

    def test_nonconvex_high_export_and_negative_import_never_skips_pv(self) -> None:
        # Case A: p_exp = 0.50 (> break-even ~0.35), p_imp = -0.40 (very negative!)
        # Full HP (e_max ~ 10 kW) uses 2 kW PV + 8 kW negative grid -> beats e=0!
        res_a = calculate_bivalent_hybrid_dispatch(
            {
                "outdoor_temp_c": [7.0],
                "heat_demand_kw": [40.0],
                "hp_rated_thermal_kw": 50.0,
                "boiler_rated_thermal_kw": 50.0,
                "pv_kw": [2.0],
                "elec_import_price_eur_per_kwh": [-0.40],
                "elec_export_price_eur_per_kwh": [0.50],
                "gas_price_eur_per_kwh": [0.08],
            }
        )
        po_a = res_a["strategies"]["price_optimal_hybrid"]
        assert po_a["timeseries"]["q_hp_th_kw"][0] == pytest.approx(40.0, abs=1e-11)
        # Physical metering: must consume PV first (export == 0, import = hp_elec - pv)
        assert po_a["timeseries"]["grid_export_kw"][0] == 0.0
        assert po_a["timeseries"]["grid_import_kw"][0] == pytest.approx(
            po_a["timeseries"]["hp_elec_kw"][0] - 2.0, abs=1e-11
        )
        assert res_a["comparison"]["price_optimal_dominates_all"] is True

        # Case B: huge p_exp = 1.50, mild negative p_imp = -0.01, tiny extra import
        # (demand = 10 kW_th -> hp_elec ~ 2.26 kW, pv = 2.0 kW -> only 0.26 kW grid import).
        # Losing 2.0 kW * 1.50 = 3.00 EUR export revenue is MUCH worse than running boiler!
        # Optimal MUST stay at e_hp = 0 and export all 2.0 kW PV.
        res_b = calculate_bivalent_hybrid_dispatch(
            {
                "outdoor_temp_c": [7.0],
                "heat_demand_kw": [10.0],
                "hp_rated_thermal_kw": 50.0,
                "boiler_rated_thermal_kw": 50.0,
                "pv_kw": [2.0],
                "elec_import_price_eur_per_kwh": [-0.01],
                "elec_export_price_eur_per_kwh": [1.50],
                "gas_price_eur_per_kwh": [0.08],
            }
        )
        po_b = res_b["strategies"]["price_optimal_hybrid"]
        assert po_b["timeseries"]["q_hp_th_kw"][0] == 0.0
        assert po_b["timeseries"]["grid_export_kw"][0] == pytest.approx(2.0, abs=1e-11)
        assert po_b["timeseries"]["grid_import_kw"][0] == 0.0
        assert (
            po_b["kpis"]["total_cost_eur"]
            < res_b["strategies"]["bivalent_parallel"]["kpis"]["total_cost_eur"]
        )

    def test_negative_export_price_curtailment_flag(self) -> None:
        base: dict[str, Any] = {
            "outdoor_temp_c": [7.0],
            "heat_demand_kw": [10.0],
            "hp_rated_thermal_kw": 20.0,
            "boiler_rated_thermal_kw": 20.0,
            "pv_kw": [5.0],
            "elec_import_price_eur_per_kwh": [0.30],
            "elec_export_price_eur_per_kwh": [-0.20],
            "gas_price_eur_per_kwh": [0.00],  # Free gas: boiler costs 0
        }
        # Curtailment allowed -> boiler costs 0, surplus PV is curtailed at 0 cost
        res_curt = calculate_bivalent_hybrid_dispatch(
            {**base, "pv_curtailment_allowed": True}
        )
        po_curt = res_curt["strategies"]["price_optimal_hybrid"]
        assert po_curt["kpis"]["total_cost_eur"] == pytest.approx(0.0, abs=1e-12)
        assert po_curt["kpis"]["total_grid_export_kwh"] == 0.0

        # Curtailment disallowed -> exporting surplus costs +0.20/kWh!
        # Optimal HP runs at full heat demand to absorb PV and avoid export penalty!
        res_no_curt = calculate_bivalent_hybrid_dispatch(
            {**base, "pv_curtailment_allowed": False}
        )
        po_nc = res_no_curt["strategies"]["price_optimal_hybrid"]
        bo_nc = res_no_curt["strategies"]["boiler_only"]
        assert po_nc["timeseries"]["q_hp_th_kw"][0] == pytest.approx(10.0, abs=1e-11)
        assert po_nc["kpis"]["total_cost_eur"] < bo_nc["kpis"]["total_cost_eur"]


# ---------------------------------------------------------------------------
# 6. Exact peak electrical demand-charge shaving
# ---------------------------------------------------------------------------
class TestPeakDemandChargeOptimization:
    def test_demand_charge_shaves_peak_and_matches_bruteforce_optimum(self) -> None:
        # 6-hour horizon with one sharp cold peak hour where HP saves ~0.04 EUR/kW_e
        # per hour, vs demand charge = 5.0 EUR/kW -> optimal MUST shave the peak!
        params: dict[str, Any] = {
            "outdoor_temp_c": [5.0, 5.0, -5.0, 5.0, 5.0, 5.0],
            "heat_demand_kw": [20.0, 20.0, 80.0, 20.0, 20.0, 20.0],
            "hp_rated_thermal_kw": 100.0,
            "boiler_rated_thermal_kw": 100.0,
            "elec_import_price_eur_per_kwh": [0.18, 0.18, 0.22, 0.18, 0.18, 0.18],
            "elec_export_price_eur_per_kwh": 0.05,
            "gas_price_eur_per_kwh": 0.12,
            "pv_kw": [0.0, 1.0, 0.0, 2.0, 0.0, 0.0],
            "aux_elec_kw": [0.5, 0.5, 0.5, 0.5, 0.5, 0.5],
            "demand_charge_eur_per_kw": 5.0,
        }
        res = calculate_bivalent_hybrid_dispatch(params)
        bp = res["strategies"]["bivalent_parallel"]["kpis"]
        po = res["strategies"]["price_optimal_hybrid"]["kpis"]

        # Peak grid import is strictly shaved vs bivalent_parallel
        assert po["peak_grid_import_kw"] < bp["peak_grid_import_kw"] - 1.0
        # Total cost strictly beats all 3 other strategies
        assert po["total_cost_eur"] < bp["total_cost_eur"]
        assert res["comparison"]["price_optimal_dominates_all"] is True
        assert (
            res["comparison"]["price_optimal_vs_bivalent_parallel"][
                "peak_grid_import_delta_kw"
            ]
            > 1.0
        )

        # Independent brute-force oracle over peak cap M in [0, peak_bp]
        ts = res["analytical"]["timeseries"]
        demands = params["heat_demand_kw"]
        pvs = params["pv_kw"]
        auxs = params["aux_elec_kw"]
        p_imps = params["elec_import_price_eur_per_kwh"]
        p_exp = float(params["elec_export_price_eur_per_kwh"])
        p_gas = float(params["gas_price_eur_per_kwh"])
        dc = float(params["demand_charge_eur_per_kw"])
        cops = ts["hp_cop"]
        etas = ts["eta_boiler"]
        q_maxs = ts["q_hp_max_kw"]

        best_grid_cost = math.inf
        max_m = float(bp["peak_grid_import_kw"])
        for step_idx in range(401):
            m_cap = max_m * (step_idx / 400.0)
            step_costs: list[float] = []
            actual_peak = 0.0
            for t in range(len(demands)):
                e_max_t = min(demands[t], q_maxs[t]) / cops[t]
                e_cap_t = max(0.0, min(e_max_t, m_cap + pvs[t] - auxs[t]))
                cands = [0.0, e_cap_t]
                if 0.0 < pvs[t] - auxs[t] < e_cap_t:
                    cands.append(pvs[t] - auxs[t])
                best_t = math.inf
                best_gi = 0.0
                for e_hp in cands:
                    e_load = e_hp + auxs[t]
                    gi = max(0.0, e_load - pvs[t])
                    ge = max(0.0, pvs[t] - e_load)
                    qb = demands[t] - e_hp * cops[t]
                    c_t = gi * p_imps[t] - ge * p_exp + (qb / etas[t]) * p_gas
                    if c_t < best_t:
                        best_t = c_t
                        best_gi = gi
                step_costs.append(best_t)
                actual_peak = max(actual_peak, best_gi)
            total_m = math.fsum(step_costs) + dc * actual_peak
            if total_m < best_grid_cost:
                best_grid_cost = total_m

        assert po["total_cost_eur"] <= best_grid_cost + 1e-9
        assert po["total_cost_eur"] == pytest.approx(best_grid_cost, abs=0.05)

    def test_demand_charge_with_forced_hp_floor_and_nonconvex_negative_epex(
        self,
    ) -> None:
        # Step 0 has demand > boiler_rated -> forces positive e_min (> e_bp_zero),
        # exercising the e_lo > e_bp_zero branch in the parametric sweep!
        # Step 1 has high p_exp + negative p_imp -> non-convex g_break > m_min!
        params: dict[str, Any] = {
            "outdoor_temp_c": [7.0, 7.0, 7.0],
            "heat_demand_kw": [35.0, 40.0, 25.0],
            "hp_rated_thermal_kw": 50.0,
            "boiler_rated_thermal_kw": 20.0,  # forces >= 15 kW_th HP on step 0
            "pv_kw": [0.0, 3.0, 1.0],
            "aux_elec_kw": [0.5, 0.0, 0.0],
            "elec_import_price_eur_per_kwh": [0.20, -0.35, 0.15],
            "elec_export_price_eur_per_kwh": [0.05, 0.60, 0.05],
            "gas_price_eur_per_kwh": 0.10,
            "demand_charge_eur_per_kw": 2.5,
        }
        res = calculate_bivalent_hybrid_dispatch(params)
        po = res["strategies"]["price_optimal_hybrid"]
        bp = res["strategies"]["bivalent_parallel"]
        assert po["conservation"]["thermal_balance_ok"] is True
        assert po["conservation"]["electrical_balance_ok"] is True
        assert po["kpis"]["total_unmet_thermal_kwh"] == pytest.approx(0.0, abs=1e-12)
        assert po["kpis"]["total_cost_eur"] <= bp["kpis"]["total_cost_eur"] + 1e-9
        assert res["comparison"]["price_optimal_dominates_all"] is True

    def test_demand_charge_zero_events_branch_when_boiler_always_cheaper(self) -> None:
        # Very cheap gas + high electricity + demand charge -> zero slope<0 events
        params: dict[str, Any] = {
            "outdoor_temp_c": [2.0, 4.0, 6.0],
            "heat_demand_kw": [15.0, 15.0, 15.0],
            "hp_rated_thermal_kw": 20.0,
            "boiler_rated_thermal_kw": 30.0,
            "elec_import_price_eur_per_kwh": 0.60,
            "gas_price_eur_per_kwh": 0.04,
            "demand_charge_eur_per_kw": 10.0,
        }
        res = calculate_bivalent_hybrid_dispatch(params)
        po = res["strategies"]["price_optimal_hybrid"]["kpis"]
        bo = res["strategies"]["boiler_only"]["kpis"]
        assert po["total_hp_thermal_kwh"] == 0.0
        assert po["total_cost_eur"] == pytest.approx(bo["total_cost_eur"], abs=1e-12)


# ---------------------------------------------------------------------------
# 7. >= 250 Randomized Adversarial 4-Strategy Dominance & Conservation Fuzz
# ---------------------------------------------------------------------------
class TestAdversarialDominanceFuzz:
    def test_300_randomized_adversarial_fuzz_trials(self) -> None:
        rng = random.Random(240)
        n_trials = 300

        for trial in range(n_trials):
            n_steps = rng.choice([1, 4, 12, 24, 48])
            step_hours = rng.choice([0.25, 0.5, 1.0])
            scale = rng.choice([10.0, 100.0, 2000.0])

            outdoor_temp = [rng.uniform(-22.0, 28.0) for _ in range(n_steps)]
            # Include frosting zone points deliberately
            if n_steps >= 4:
                outdoor_temp[0] = rng.uniform(-5.0, 5.0)
                outdoor_temp[1] = rng.uniform(-18.0, -10.0)

            heat_demand = [
                0.0 if rng.random() < 0.1 else rng.uniform(0.05 * scale, scale)
                for _ in range(n_steps)
            ]
            max_dem = max(heat_demand) if heat_demand else 0.0
            hp_rated = rng.uniform(0.0, 1.5 * scale)
            # 85% trials: boiler covers full demand (so all 4 strategies match delivery);
            # 15% trials: undersized boiler (tests forced HP floor e_min > 0).
            if rng.random() < 0.85:
                boiler_rated = max(max_dem * rng.uniform(1.0, 1.5), 1.0)
            else:
                boiler_rated = max_dem * rng.uniform(0.3, 0.9)

            elec_imp = [rng.uniform(-0.45, 0.75) for _ in range(n_steps)]
            elec_exp = [rng.uniform(-0.25, 0.55) for _ in range(n_steps)]
            gas_p = [
                0.0 if rng.random() < 0.05 else rng.uniform(0.02, 0.35)
                for _ in range(n_steps)
            ]
            pv_kw = [
                0.0 if rng.random() < 0.25 else rng.uniform(0.0, 0.5 * scale)
                for _ in range(n_steps)
            ]
            aux_kw = [
                0.0 if rng.random() < 0.5 else rng.uniform(0.0, 0.05 * scale)
                for _ in range(n_steps)
            ]
            carbon_p = [rng.uniform(0.0, 250.0) for _ in range(n_steps)]
            elec_ef = [rng.uniform(0.0, 0.65) for _ in range(n_steps)]
            demand_charge = 0.0 if rng.random() < 0.45 else rng.uniform(0.1, 25.0)
            max_grid_exp = None if rng.random() < 0.6 else rng.uniform(0.0, 0.3 * scale)

            params: dict[str, Any] = {
                "outdoor_temp_c": outdoor_temp,
                "heat_demand_kw": heat_demand,
                "hp_rated_thermal_kw": hp_rated,
                "boiler_rated_thermal_kw": boiler_rated,
                "elec_import_price_eur_per_kwh": elec_imp,
                "elec_export_price_eur_per_kwh": elec_exp,
                "gas_price_eur_per_kwh": gas_p,
                "pv_kw": pv_kw,
                "aux_elec_kw": aux_kw,
                "carbon_price_eur_per_ton": carbon_p,
                "elec_emission_factor_kg_per_kwh": elec_ef,
                "include_elec_carbon_cost": rng.choice([False, True]),
                "pv_curtailment_allowed": rng.choice([False, True]),
                "max_grid_export_kw": max_grid_exp,
                "demand_charge_eur_per_kw": demand_charge,
                "step_hours": step_hours,
                "t_bivalent_c": None
                if rng.random() < 0.5
                else rng.uniform(-10.0, 10.0),
                "include_timeseries": trial < 50,
            }

            res = calculate_bivalent_hybrid_dispatch(params)
            strategies = res["strategies"]

            # Conservation checks on ALL 4 strategies
            for s_name, s_data in strategies.items():
                cons = s_data["conservation"]
                assert cons["thermal_balance_ok"] is True, f"trial={trial} {s_name}"
                assert cons["electrical_balance_ok"] is True, f"trial={trial} {s_name}"
                assert cons["co2_balance_ok"] is True, f"trial={trial} {s_name}"

            # EN 14825 bivalent_alternative must NEVER run HP and boiler simultaneously
            assert (
                strategies["bivalent_alternative"]["kpis"][
                    "simultaneous_operating_hours"
                ]
                == 0.0
            )

            # Exact dominance check across ALL strategies meeting identical thermal demand
            assert res["comparison"]["price_optimal_dominates_all"] is True, (
                f"Dominance failed on trial={trial}"
            )

            po_kpis = strategies["price_optimal_hybrid"]["kpis"]
            po_unmet = po_kpis["total_unmet_thermal_kwh"]
            po_cost = po_kpis["total_cost_eur"]
            unmet_tol = _tol(po_kpis["total_heat_demand_kwh"])

            for s_name, s_data in strategies.items():
                sk = s_data["kpis"]
                if abs(sk["total_unmet_thermal_kwh"] - po_unmet) <= unmet_tol:
                    cost_tol = _tol(max(abs(po_cost), abs(sk["total_cost_eur"])))
                    assert po_cost <= sk["total_cost_eur"] + cost_tol, (
                        f"trial={trial} po={po_cost} > {s_name}={sk['total_cost_eur']}"
                    )

            if boiler_rated >= max_dem:
                assert (
                    res["comparison"]["all_strategies_identical_thermal_delivery"]
                    is True
                )


# ---------------------------------------------------------------------------
# 8. Full-year 8,760h and 35,040-step (10 MW_th district plant) zero-drift runs
# ---------------------------------------------------------------------------
class TestLargeHorizonZeroDrift:
    @staticmethod
    def _build_annual_profile(
        n_steps: int, step_hours: float, peak_mw_th: float
    ) -> dict[str, Any]:
        two_pi = 2.0 * math.pi
        peak_kw = peak_mw_th * 1000.0
        outdoor_temp: list[float] = []
        heat_demand: list[float] = []
        pv_kw: list[float] = []
        elec_imp: list[float] = []
        elec_exp: list[float] = []
        elec_ef: list[float] = []

        for i in range(n_steps):
            hour = i * step_hours
            day_frac = (hour % 24.0) / 24.0
            year_frac = (hour % 8760.0) / 8760.0
            # NL-like climate: -8 °C winter troughs to +24 °C summer peaks
            t_amb = (
                9.5
                - 11.5 * math.cos(two_pi * year_frac)
                - 4.0 * math.cos(two_pi * day_frac)
            )
            outdoor_temp.append(t_amb)

            # Linear heating load below 16 °C
            load_frac = max(0.0, min(1.0, (16.0 - t_amb) / 26.0))
            heat_demand.append(peak_kw * load_frac)

            # Daytime solar profile
            sun = (
                max(0.0, math.sin(math.pi * (day_frac - 0.25) / 0.5))
                if 0.25 < day_frac < 0.75
                else 0.0
            )
            season_pv = 0.35 + 0.65 * (0.5 - 0.5 * math.cos(two_pi * year_frac))
            pv_kw.append(0.18 * peak_kw * sun * season_pv)

            # EPEX-like price with midday negative-price dips in spring/summer
            p_imp = (
                0.16
                + 0.14 * math.sin(two_pi * (day_frac - 0.65))
                - 0.18 * sun * season_pv
            )
            elec_imp.append(p_imp)
            elec_exp.append(max(-0.05, p_imp - 0.04))
            elec_ef.append(max(0.05, 0.38 - 0.20 * sun * season_pv))

        return {
            "outdoor_temp_c": outdoor_temp,
            "heat_demand_kw": heat_demand,
            "hp_rated_thermal_kw": 0.55 * peak_kw,
            "boiler_rated_thermal_kw": 1.10 * peak_kw,
            "elec_import_price_eur_per_kwh": elec_imp,
            "elec_export_price_eur_per_kwh": elec_exp,
            "gas_price_eur_per_kwh": 0.11,
            "carbon_price_eur_per_ton": 85.0,
            "pv_kw": pv_kw,
            "aux_elec_kw": 0.005 * peak_kw,
            "elec_emission_factor_kg_per_kwh": elec_ef,
            "demand_charge_eur_per_kw": 18.0,
            "step_hours": step_hours,
        }

    def test_8760_hourly_annual_zero_drift_and_kpis(self) -> None:
        params = self._build_annual_profile(8760, 1.0, peak_mw_th=1.0)
        res = calculate_bivalent_hybrid_dispatch(params)

        assert res["metadata"]["n_steps"] == 8760
        assert res["metadata"]["horizon_hours"] == pytest.approx(8760.0, abs=1e-12)
        assert res["metadata"]["efficiency_basis"] == "HHV"
        assert res["comparison"]["all_strategies_identical_thermal_delivery"] is True
        assert res["comparison"]["price_optimal_dominates_all"] is True

        for s_name, s_data in res["strategies"].items():
            assert s_data["conservation"]["thermal_balance_ok"] is True, s_name
            assert s_data["conservation"]["electrical_balance_ok"] is True, s_name
            assert s_data["conservation"]["co2_balance_ok"] is True, s_name

        po_kpis = res["strategies"]["price_optimal_hybrid"]["kpis"]
        assert po_kpis["scop"] is not None
        assert 2.0 < po_kpis["scop"] < 6.5
        assert 0.0 < po_kpis["electrification_share_beta"] < 1.0
        assert po_kpis["system_thermal_efficiency"] is not None
        assert po_kpis["system_thermal_efficiency"] > 1.0

        vs_bo = res["comparison"]["price_optimal_vs_boiler_only"]
        assert vs_bo["cost_savings_eur"] > 0.0
        assert vs_bo["gas_savings_kwh"] > 0.0
        assert vs_bo["gas_savings_pct"] > 0.0
        assert vs_bo["co2_reduction_kg"] > 0.0
        assert vs_bo["co2_reduction_pct"] > 0.0

        # Determinism check
        res_repeat = calculate_bivalent_hybrid_dispatch(params)
        assert res_repeat["strategies"]["price_optimal_hybrid"]["kpis"] == po_kpis

    def test_35040_15min_10mw_district_plant_zero_drift(self) -> None:
        params = self._build_annual_profile(35_040, 0.25, peak_mw_th=10.0)
        params["include_timeseries"] = False
        res = calculate_bivalent_hybrid_dispatch(params)

        assert res["metadata"]["n_steps"] == 35_040
        assert res["metadata"]["horizon_hours"] == pytest.approx(8760.0, abs=1e-12)
        assert "timeseries" not in res["analytical"]
        assert "timeseries" not in res["strategies"]["price_optimal_hybrid"]
        assert res["comparison"]["all_strategies_identical_thermal_delivery"] is True
        assert res["comparison"]["price_optimal_dominates_all"] is True

        for s_name, s_data in res["strategies"].items():
            cons = s_data["conservation"]
            assert cons["thermal_balance_ok"] is True, s_name
            assert cons["electrical_balance_ok"] is True, s_name
            assert cons["co2_balance_ok"] is True, s_name

        po_kpis = res["strategies"]["price_optimal_hybrid"]["kpis"]
        bp_kpis = res["strategies"]["bivalent_parallel"]["kpis"]
        assert po_kpis["total_heat_demand_kwh"] > 10_000_000.0  # > 10 GWh_th
        assert po_kpis["total_cost_eur"] <= bp_kpis["total_cost_eur"] + _tol(
            bp_kpis["total_cost_eur"]
        )


# ---------------------------------------------------------------------------
# 9. Edge cases (zero demand, zero HP, zero boiler) & strict input validation
# ---------------------------------------------------------------------------
class TestEdgeCasesAndValidation:
    def test_all_zero_demand_and_zero_capacities(self) -> None:
        res_zero_dem = calculate_bivalent_hybrid_dispatch(
            {
                "outdoor_temp_c": [20.0, 22.0],
                "heat_demand_kw": [0.0, 0.0],
                "hp_rated_thermal_kw": 10.0,
                "boiler_rated_thermal_kw": 20.0,
                "elec_import_price_eur_per_kwh": 0.25,
                "gas_price_eur_per_kwh": 0.10,
                "pv_kw": [3.0, 4.0],
                "aux_elec_kw": [0.5, 0.5],
            }
        )
        po_kpis = res_zero_dem["strategies"]["price_optimal_hybrid"]["kpis"]
        assert po_kpis["scop"] is None
        assert po_kpis["system_thermal_efficiency"] is None
        assert po_kpis["electrification_share_beta"] == 0.0
        assert res_zero_dem["comparison"]["price_optimal_dominates_all"] is True

        # Zero HP capacity -> all 4 strategies identical to boiler_only
        res_no_hp = calculate_bivalent_hybrid_dispatch(
            {
                "outdoor_temp_c": [0.0, 5.0],
                "heat_demand_kw": [10.0, 8.0],
                "hp_rated_thermal_kw": 0.0,
                "boiler_rated_thermal_kw": 20.0,
                "elec_import_price_eur_per_kwh": 0.20,
                "gas_price_eur_per_kwh": 0.10,
            }
        )
        bo_cost = res_no_hp["strategies"]["boiler_only"]["kpis"]["total_cost_eur"]
        for s_name in (
            "bivalent_alternative",
            "bivalent_parallel",
            "price_optimal_hybrid",
        ):
            assert res_no_hp["strategies"][s_name]["kpis"][
                "total_cost_eur"
            ] == pytest.approx(bo_cost, abs=1e-12)

        # Zero boiler capacity -> HP covers what it can, unmet recorded accurately
        res_no_boiler = calculate_bivalent_hybrid_dispatch(
            {
                "outdoor_temp_c": [7.0, -20.0],
                "heat_demand_kw": [15.0, 15.0],
                "hp_rated_thermal_kw": 10.0,
                "boiler_rated_thermal_kw": 0.0,
                "elec_import_price_eur_per_kwh": 0.20,
                "gas_price_eur_per_kwh": 0.10,
            }
        )
        po_nb = res_no_boiler["strategies"]["price_optimal_hybrid"]
        assert po_nb["kpis"]["total_hp_thermal_kwh"] == pytest.approx(10.0, abs=1e-12)
        assert po_nb["kpis"]["total_unmet_thermal_kwh"] == pytest.approx(
            20.0, abs=1e-12
        )
        assert po_nb["conservation"]["thermal_balance_ok"] is True
        assert (
            res_no_boiler["comparison"]["all_strategies_identical_thermal_delivery"]
            is False
        )

    @pytest.mark.parametrize(
        "bad_override",
        [
            {"outdoor_temp_c": []},
            {"outdoor_temp_c": "not-a-list"},
            {"outdoor_temp_c": [float("nan")]},
            {"outdoor_temp_c": [float("inf")]},
            {"outdoor_temp_c": [True]},
            {"outdoor_temp_c": [-273.15]},
            {"heat_demand_kw": [-1.0]},
            {"heat_demand_kw": [10.0, 20.0]},  # mismatched length
            {"step_hours": 0.0},
            {"step_hours": -0.25},
            {"step_hours": True},
            {"hp_rated_thermal_kw": -1.0},
            {"boiler_rated_thermal_kw": -1.0},
            {"gas_price_eur_per_kwh": -0.01},
            {"gas_price_eur_per_kwh": [0.1, 0.1]},  # mismatched length
            {"elec_import_price_eur_per_kwh": True},
            {"pv_kw": -0.5},
            {"aux_elec_kw": -0.1},
            {"carbon_price_eur_per_ton": -5.0},
            {"gas_emission_factor_kg_per_kwh": -0.1},
            {"elec_emission_factor_kg_per_kwh": -0.1},
            {"demand_charge_eur_per_kw": -1.0},
            {"max_grid_export_kw": -1.0},
            {"design_heat_load_kw": -1.0},
            {"t_bivalent_c": -300.0},
            {"t_design_outdoor_c": 20.0, "t_heating_cutoff_c": 16.0},
            {"t_supply_min_c": 60.0, "t_supply_max_c": 55.0},
            {"t_supply_max_c": 99.0},
            {"delta_t_emitter_k": 30.0, "t_supply_min_c": 30.0},
            {"hp_capacity_slope_per_k": -0.01},
            {"hp_max_capacity_multiplier": 0.9},
            {"hp_carnot_efficiency": 0.0},
            {"hp_carnot_efficiency": 1.1},
            {"hp_cop_min": 0.8},
            {"hp_cop_min": 5.0, "hp_cop_max": 4.0},
            {"hp_min_temp_lift_k": 0.0},
            {"defrost_penalty_max": 1.0},
            {"defrost_penalty_max": -0.1},
            {"defrost_sigma_c": 0.0},
            {"boiler_eta_non_condensing": 0.0},
            {"boiler_eta_condensing_max": 1.05},
            {"boiler_eta_non_condensing": 0.95, "boiler_eta_condensing_max": 0.90},
            {"boiler_condensing_full_return_c": 55.0, "boiler_dew_point_c": 55.0},
            {"include_elec_carbon_cost": 1},
            {"pv_curtailment_allowed": "yes"},
            {"include_timeseries": 0},
        ],
    )
    def test_validation_rejects_invalid_inputs(
        self, bad_override: dict[str, Any]
    ) -> None:
        valid: dict[str, Any] = {
            "outdoor_temp_c": [5.0],
            "heat_demand_kw": [10.0],
            "hp_rated_thermal_kw": 12.0,
            "boiler_rated_thermal_kw": 20.0,
            "elec_import_price_eur_per_kwh": 0.25,
            "gas_price_eur_per_kwh": 0.10,
        }
        with pytest.raises(ValueError):
            calculate_bivalent_hybrid_dispatch({**valid, **bad_override})

    def test_validation_missing_keys_non_mapping_and_helper_errors(self) -> None:
        with pytest.raises(ValueError):
            calculate_bivalent_hybrid_dispatch("not-a-dict")  # type: ignore[arg-type]

        with pytest.raises(ValueError):
            calculate_bivalent_hybrid_dispatch({"outdoor_temp_c": [5.0]})

        with pytest.raises(ValueError):
            calculate_weather_compensated_temperatures(-273.15)
        with pytest.raises(ValueError):
            calculate_weather_compensated_temperatures(5.0, t_design_outdoor_c=-300.0)
        with pytest.raises(ValueError):
            calculate_hp_max_thermal_kw(-300.0, hp_rated_thermal_kw=10.0)
        with pytest.raises(ValueError):
            calculate_hp_max_thermal_kw(
                5.0, hp_rated_thermal_kw=10.0, t_hp_cutoff_c=-300.0
            )
        with pytest.raises(ValueError):
            calculate_hp_cop(-300.0, 40.0)
        with pytest.raises(ValueError):
            calculate_condensing_boiler_efficiency(-300.0)
        with pytest.raises(ValueError):
            calculate_thermal_bivalence_point(
                design_heat_load_kw=-1.0, hp_rated_thermal_kw=10.0
            )
        with pytest.raises(ValueError):
            calculate_thermal_bivalence_point(
                design_heat_load_kw=10.0, hp_rated_thermal_kw=-1.0
            )
        with pytest.raises(ValueError):
            calculate_thermal_bivalence_point(
                design_heat_load_kw=10.0,
                hp_rated_thermal_kw=10.0,
                t_design_outdoor_c=20.0,
                t_heating_cutoff_c=10.0,
            )
        with pytest.raises(ValueError):
            calculate_thermal_bivalence_point(
                design_heat_load_kw=10.0,
                hp_rated_thermal_kw=10.0,
                t_design_outdoor_c=-300.0,
            )
        with pytest.raises(ValueError):
            calculate_switchover_cops(
                elec_import_price_eur_per_kwh=0.2,
                gas_price_eur_per_kwh=-0.1,
                eta_boiler=0.9,
            )
        with pytest.raises(ValueError):
            calculate_switchover_cops(
                elec_import_price_eur_per_kwh=0.2,
                gas_price_eur_per_kwh=0.1,
                eta_boiler=1.2,
            )
        with pytest.raises(ValueError):
            calculate_switchover_cops(
                elec_import_price_eur_per_kwh=0.2,
                gas_price_eur_per_kwh=0.1,
                eta_boiler=0.9,
                elec_emission_factor_kg_per_kwh=-0.1,
            )
        with pytest.raises(ValueError):
            calculate_switchover_cops(
                elec_import_price_eur_per_kwh=0.2,
                gas_price_eur_per_kwh=0.1,
                eta_boiler=0.9,
                carbon_price_eur_per_ton=-1.0,
            )
