"""Unit, conservation, dominance fuzz, and large-scale tests for chiller_cooling_tes."""

from __future__ import annotations

import math
import random
from typing import Any

import pytest

from app.services.calculations.chiller_cooling_tes import (
    calculate_chiller_cooling_tes,
    calculate_rated_eseer,
    evaluate_chiller_cop,
    evaluate_chiller_eir_factor,
    evaluate_chiller_electrical_kw,
)


def _assert_exact_balances(
    result: dict[str, Any],
    payload: dict[str, Any],
    *,
    soc_min: float,
    soc_max: float,
    eta_charge: float,
    eta_discharge: float,
    step_hours: float,
) -> None:
    """Independently verify cooling, electrical, TES, and SoC invariants."""
    demand = payload["cooling_demand_kw_th"]
    pv = payload.get("pv_kw") or [0.0] * len(demand)

    for mode in ("baseline", "flexible"):
        branch = result[mode]
        cons = branch["conservation"]
        assert cons["all_balanced"] is True
        assert cons["max_cooling_balance_error_kw"] <= cons["cooling_tolerance_kw"]
        assert (
            cons["max_electrical_balance_error_kw"] <= cons["electrical_tolerance_kw"]
        )
        assert cons["tes_energy_balance_error_kwh_th"] <= cons["tes_tolerance_kwh_th"]

        s = branch["series"]
        n = len(demand)
        cool_tol = cons["cooling_tolerance_kw"]
        elec_tol = cons["electrical_tolerance_kw"]
        tes_tol = cons["tes_tolerance_kwh_th"]

        for t in range(n):
            cool_lhs = (
                s["chiller_direct_th_kw"][t]
                + s["free_cooling_th_kw"][t]
                + s["tes_discharge_th_kw"][t]
                + s["unmet_cooling_th_kw"][t]
            )
            assert abs(cool_lhs - demand[t]) <= cool_tol

            elec_lhs = s["grid_import_kw"][t] - s["grid_export_kw"][t] + pv[t]
            elec_rhs = (
                s["chiller_elec_kw"][t]
                + s["free_cooling_elec_kw"][t]
                + s["aux_elec_kw"][t]
                + s["pv_curtailed_kw"][t]
            )
            assert abs(elec_lhs - elec_rhs) <= elec_tol

            # No simultaneous charging and discharging
            assert s["tes_charge_th_kw"][t] == 0.0 or s["tes_discharge_th_kw"][t] == 0.0

        for soc in s["tes_soc"]:
            assert soc_min - 1e-9 <= soc <= soc_max + 1e-9

        e_init = s["tes_energy_kwh_th"][0]
        e_end = s["tes_energy_kwh_th"][-1]
        net_tes = math.fsum(
            (
                s["tes_charge_th_kw"][t] * eta_charge
                - s["tes_discharge_th_kw"][t] / eta_discharge
            )
            * step_hours
            - s["tes_standby_loss_kwh_th"][t]
            for t in range(n)
        )
        assert abs((e_end - e_init) - net_tes) <= tes_tol


# ---------------------------------------------------------------------------
# 1. AHRI 550/590 & EN 14825 Chiller Physics
# ---------------------------------------------------------------------------
class TestChillerPhysics:
    def test_ambient_cop_curve_and_bounds(self) -> None:
        cop_rated = evaluate_chiller_cop(
            35.0,
            cop_nominal=5.0,
            ambient_rating_c=35.0,
            ambient_cop_slope_per_c=0.025,
            cop_min=1.5,
            cop_max=8.5,
        )
        assert cop_rated == pytest.approx(5.0)

        cop_cool = evaluate_chiller_cop(
            20.0,
            cop_nominal=5.0,
            ambient_rating_c=35.0,
            ambient_cop_slope_per_c=0.025,
            cop_min=1.5,
            cop_max=8.5,
        )
        assert cop_cool == pytest.approx(5.0 * (1.0 + 0.025 * 15.0))
        assert cop_cool > cop_rated

        cop_hot = evaluate_chiller_cop(
            45.0,
            cop_nominal=5.0,
            ambient_rating_c=35.0,
            ambient_cop_slope_per_c=0.025,
            cop_min=1.5,
            cop_max=8.5,
        )
        assert cop_hot == pytest.approx(5.0 * (1.0 - 0.025 * 10.0))
        assert cop_hot < cop_rated

        # Extreme clamping
        assert evaluate_chiller_cop(
            -20.0, cop_nominal=5.0, cop_min=1.5, cop_max=8.5
        ) == pytest.approx(8.5)
        assert evaluate_chiller_cop(
            90.0, cop_nominal=5.0, cop_min=1.5, cop_max=8.5
        ) == pytest.approx(1.5)

    def test_ice_mode_cop_factor_scaling(self) -> None:
        cop_cw = evaluate_chiller_cop(25.0, cop_nominal=5.2, mode_factor=1.0)
        cop_ice = evaluate_chiller_cop(25.0, cop_nominal=5.2, mode_factor=0.68)
        assert cop_ice == pytest.approx(cop_cw * 0.68)

    def test_eir_plr_normalization_and_clamping(self) -> None:
        # Unnormalized coefficients sum to 1.2 -> normalized at plr=1.0 to 1.0
        assert evaluate_chiller_eir_factor(
            1.0, eir_c0=0.12, eir_c1=0.48, eir_c2=0.60, min_plr=0.15
        ) == pytest.approx(1.0)
        assert evaluate_chiller_eir_factor(0.0) == 0.0

        # Clamped below min_plr
        f_min = evaluate_chiller_eir_factor(0.15, min_plr=0.15)
        f_below = evaluate_chiller_eir_factor(0.05, min_plr=0.15)
        assert f_below == pytest.approx(f_min)

        # Cubic polynomial works and normalizes at plr=1.0
        f_cubic = evaluate_chiller_eir_factor(
            1.0, eir_c0=0.05, eir_c1=0.35, eir_c2=0.40, eir_c3=0.20, min_plr=0.1
        )
        assert f_cubic == pytest.approx(1.0)

    def test_chiller_electrical_power_continuity_and_ice_penalty(self) -> None:
        q_max = 1000.0
        cop_cw = 5.0
        cop_ice = 3.5

        assert (
            evaluate_chiller_electrical_kw(0.0, 0.0, q_max_kw_th=q_max, cop_cw=cop_cw)
            == 0.0
        )
        # Full load matches q_max / cop_cw
        p_full = evaluate_chiller_electrical_kw(
            q_max, 0.0, q_max_kw_th=q_max, cop_cw=cop_cw
        )
        assert p_full == pytest.approx(q_max / cop_cw)

        # Continuity across min_plr=0.20
        p_below = evaluate_chiller_electrical_kw(
            199.999, 0.0, q_max_kw_th=q_max, cop_cw=cop_cw, min_plr=0.20
        )
        p_at = evaluate_chiller_electrical_kw(
            200.0, 0.0, q_max_kw_th=q_max, cop_cw=cop_cw, min_plr=0.20
        )
        assert abs(p_at - p_below) < 1e-3

        # Ice charging draws strictly more power than chilled-water charging
        p_cw_chg = evaluate_chiller_electrical_kw(
            0.0, 500.0, q_max_kw_th=q_max, cop_cw=cop_cw, cop_charge=cop_cw
        )
        p_ice_chg = evaluate_chiller_electrical_kw(
            0.0, 500.0, q_max_kw_th=q_max, cop_cw=cop_cw, cop_charge=cop_ice
        )
        assert p_ice_chg == pytest.approx(p_cw_chg * (cop_cw / cop_ice))

    def test_rated_eseer_exceeds_full_load_cop_for_vsd_curve(self) -> None:
        eseer = calculate_rated_eseer(
            cop_nominal=5.0,
            ambient_rating_c=35.0,
            ambient_cop_slope_per_c=0.025,
            eir_c0=0.08,
            eir_c1=0.42,
            eir_c2=0.50,
            min_plr=0.15,
        )
        assert eseer > 5.0


# ---------------------------------------------------------------------------
# 2. Waterside Free Cooling Economizer
# ---------------------------------------------------------------------------
class TestFreeCoolingEconomizer:
    def test_free_cooling_activates_below_threshold_and_reduces_electricity(
        self,
    ) -> None:
        base_payload: dict[str, Any] = {
            "cooling_demand_kw_th": [200.0, 200.0, 200.0, 200.0],
            "ambient_temp_c": [6.0, 10.0, 10.1, 25.0],
            "import_price_eur_per_kwh": [0.20] * 4,
            "chiller": {
                "q_max_kw_th": 300.0,
                "cop_nominal": 5.0,
                "free_cooling_enabled": False,
                "free_cooling_max_temp_c": 10.0,
                "free_cooling_cop": 20.0,
                "free_cooling_max_kw_th": 150.0,
            },
        }
        res_off = calculate_chiller_cooling_tes(base_payload)

        fc_payload = {
            **base_payload,
            "chiller": {**base_payload["chiller"], "free_cooling_enabled": True},
        }
        res_on = calculate_chiller_cooling_tes(fc_payload)

        fc_series = res_on["baseline"]["series"]["free_cooling_th_kw"]
        assert fc_series == [150.0, 150.0, 0.0, 0.0]
        assert res_on["baseline"]["series"]["chiller_direct_th_kw"] == [
            50.0,
            50.0,
            200.0,
            200.0,
        ]
        assert res_on["baseline"]["series"]["free_cooling_elec_kw"] == pytest.approx(
            [7.5, 7.5, 0.0, 0.0]
        )
        assert (
            res_on["baseline"]["kpis"]["total_plant_elec_kwh"]
            < res_off["baseline"]["kpis"]["total_plant_elec_kwh"]
        )
        assert (
            res_on["baseline"]["kpis"]["seasonal_plant_cop"]
            > res_off["baseline"]["kpis"]["seasonal_plant_cop"]
        )


# ---------------------------------------------------------------------------
# 3. TES Standby Conservation, CW-TES vs Ice TES, Arbitrage, PV, Peak Shaving
# ---------------------------------------------------------------------------
class TestTESDispatchPhysics:
    def test_exponential_standby_gain_time_step_invariance(self) -> None:
        """24h hourly vs 96x15min passive decay produces identical final energy."""
        common_chiller = {"q_max_kw_th": 200.0, "cop_nominal": 5.0}
        common_tes = {
            "storage_type": "chilled_water",
            "capacity_kwh_th": 1000.0,
            "max_charge_kw_th": 200.0,
            "max_discharge_kw_th": 200.0,
            "standby_gain_per_hour": 0.02,
            "soc_min": 0.0,
            "soc_max": 1.0,
            "soc_init": 0.8,
        }
        res_1h = calculate_chiller_cooling_tes(
            {
                "cooling_demand_kw_th": [0.0] * 24,
                "ambient_temp_c": [25.0] * 24,
                "import_price_eur_per_kwh": [0.20] * 24,
                "step_hours": 1.0,
                "chiller": common_chiller,
                "tes": common_tes,
            }
        )
        res_15m = calculate_chiller_cooling_tes(
            {
                "cooling_demand_kw_th": [0.0] * 96,
                "ambient_temp_c": [25.0] * 96,
                "import_price_eur_per_kwh": [0.20] * 96,
                "step_hours": 0.25,
                "chiller": common_chiller,
                "tes": common_tes,
            }
        )
        expected_end = 800.0 * ((1.0 - 0.02) ** 24)
        assert res_1h["baseline"]["kpis"]["e_end_kwh_th"] == pytest.approx(
            expected_end, rel=1e-12
        )
        assert res_15m["baseline"]["kpis"]["e_end_kwh_th"] == pytest.approx(
            expected_end, rel=1e-12
        )
        assert res_1h["baseline"]["conservation"]["all_balanced"] is True
        assert res_15m["baseline"]["conservation"]["all_balanced"] is True

    def test_ice_vs_chilled_water_cop_penalty_changes_profitability(self) -> None:
        # Moderate price spread (0.12 -> 0.16): profitable for CW-TES, not for Ice TES (0.65 factor)
        prices = [0.12] * 8 + [0.16] * 8
        demand = [0.0] * 8 + [200.0] * 8
        ambient = [25.0] * 16

        cw_payload: dict[str, Any] = {
            "cooling_demand_kw_th": demand,
            "ambient_temp_c": ambient,
            "import_price_eur_per_kwh": prices,
            "chiller": {
                "q_max_kw_th": 400.0,
                "cop_nominal": 5.0,
                "ice_cop_factor": 0.65,
            },
            "tes": {
                "storage_type": "chilled_water",
                "capacity_kwh_th": 1000.0,
                "max_charge_kw_th": 250.0,
                "max_discharge_kw_th": 250.0,
                "eta_charge": 0.96,
                "eta_discharge": 0.96,
                "standby_gain_per_hour": 0.002,
                "soc_min": 0.05,
                "soc_max": 0.95,
                "soc_init": 0.05,
            },
        }
        ice_payload = {
            **cw_payload,
            "tes": {**cw_payload["tes"], "storage_type": "ice"},
        }

        res_cw = calculate_chiller_cooling_tes(cw_payload)
        res_ice = calculate_chiller_cooling_tes(ice_payload)

        assert res_cw["config"]["effective_charge_cop_factor"] == pytest.approx(1.0)
        assert res_ice["config"]["effective_charge_cop_factor"] == pytest.approx(0.65)
        assert res_cw["delta"]["cooling_shifted_kwh_th"] > 500.0
        assert res_cw["delta"]["cost_savings_eur"] > 0.0
        # Ice TES declines unprofitable shift and still obeys flexible <= baseline
        assert res_ice["delta"]["cooling_shifted_kwh_th"] == pytest.approx(0.0)
        assert (
            res_ice["flexible"]["kpis"]["total_cost_eur"]
            <= res_ice["baseline"]["kpis"]["total_cost_eur"] + 1e-12
        )

        # Wide price spread (0.04 -> 0.32): Ice TES shifts profitably too!
        wide_ice = {**ice_payload, "import_price_eur_per_kwh": [0.04] * 8 + [0.32] * 8}
        res_wide_ice = calculate_chiller_cooling_tes(wide_ice)
        assert res_wide_ice["delta"]["cooling_shifted_kwh_th"] > 500.0
        assert res_wide_ice["delta"]["cost_savings_eur"] > 0.0

    def test_ambient_cop_arbitrage_under_flat_tariff(self) -> None:
        # Flat electricity price, cool night (14°C) vs hot afternoon (38°C)
        payload: dict[str, Any] = {
            "cooling_demand_kw_th": [0.0] * 6 + [300.0] * 6,
            "ambient_temp_c": [14.0] * 6 + [38.0] * 6,
            "import_price_eur_per_kwh": [0.22] * 12,
            "chiller": {
                "q_max_kw_th": 400.0,
                "cop_nominal": 5.0,
                "ambient_rating_c": 35.0,
                "ambient_cop_slope_per_c": 0.025,
                "cop_max": 9.0,
            },
            "tes": {
                "storage_type": "chilled_water",
                "capacity_kwh_th": 1500.0,
                "max_charge_kw_th": 300.0,
                "max_discharge_kw_th": 300.0,
                "eta_charge": 0.98,
                "eta_discharge": 0.98,
                "standby_gain_per_hour": 0.002,
                "soc_min": 0.0,
                "soc_max": 1.0,
                "soc_init": 0.0,
            },
        }
        res = calculate_chiller_cooling_tes(payload)
        assert res["delta"]["cooling_shifted_kwh_th"] > 800.0
        assert res["delta"]["cost_savings_eur"] > 0.0
        assert res["delta"]["co2_reduction_kg"] > 0.0
        assert res["delta"]["seasonal_plant_cop_delta"] > 0.0

    def test_pv_self_consumption_and_negative_export_curtailment(self) -> None:
        # Midday PV surplus (4h) -> evening cooling peak (4h)
        payload: dict[str, Any] = {
            "cooling_demand_kw_th": [50.0] * 4 + [300.0] * 4,
            "ambient_temp_c": [28.0] * 8,
            "import_price_eur_per_kwh": [0.25] * 8,
            "export_price_eur_per_kwh": -0.05,
            "pv_kw": [120.0] * 4 + [0.0] * 4,
            "allow_pv_curtailment": True,
            "chiller": {"q_max_kw_th": 400.0, "cop_nominal": 5.0},
            "tes": {
                "storage_type": "chilled_water",
                "capacity_kwh_th": 1200.0,
                "max_charge_kw_th": 350.0,
                "max_discharge_kw_th": 300.0,
                "eta_charge": 0.95,
                "eta_discharge": 0.95,
                "standby_gain_per_hour": 0.003,
                "soc_min": 0.0,
                "soc_max": 1.0,
                "soc_init": 0.0,
            },
        }
        res = calculate_chiller_cooling_tes(payload)
        # Baseline curtails midday surplus PV; flexible absorbs it into TES
        assert res["baseline"]["kpis"]["pv_curtailed_kwh"] > 0.0
        assert (
            res["flexible"]["kpis"]["pv_curtailed_kwh"]
            < res["baseline"]["kpis"]["pv_curtailed_kwh"]
        )
        assert res["delta"]["cost_savings_eur"] > 0.0
        _assert_exact_balances(
            res,
            payload,
            soc_min=0.0,
            soc_max=1.0,
            eta_charge=0.95,
            eta_discharge=0.95,
            step_hours=1.0,
        )

        # With curtailment disabled, negative export price exports instead of curtailing
        no_curt_payload = {**payload, "allow_pv_curtailment": False}
        res_nc = calculate_chiller_cooling_tes(no_curt_payload)
        assert res_nc["baseline"]["kpis"]["pv_curtailed_kwh"] == 0.0
        assert res_nc["baseline"]["kpis"]["grid_export_kwh"] > 0.0
        assert res_nc["delta"]["cost_savings_eur"] > 0.0

    def test_negative_epex_price_absorption(self) -> None:
        # Negative prices even with zero cooling demand still earn revenue via TES charge
        payload: dict[str, Any] = {
            "cooling_demand_kw_th": [0.0] * 8,
            "ambient_temp_c": [20.0] * 8,
            "import_price_eur_per_kwh": [
                -0.10,
                -0.10,
                -0.10,
                -0.10,
                0.20,
                0.20,
                0.20,
                0.20,
            ],
            "chiller": {"q_max_kw_th": 300.0, "cop_nominal": 5.0},
            "tes": {
                "storage_type": "chilled_water",
                "capacity_kwh_th": 600.0,
                "max_charge_kw_th": 200.0,
                "max_discharge_kw_th": 200.0,
                "eta_charge": 0.95,
                "eta_discharge": 0.95,
                "standby_gain_per_hour": 0.01,
                "soc_min": 0.0,
                "soc_max": 1.0,
                "soc_init": 0.0,
            },
        }
        res = calculate_chiller_cooling_tes(payload)
        assert res["flexible"]["kpis"]["tes_charge_kwh_th"] > 400.0
        assert res["flexible"]["kpis"]["total_cost_eur"] < 0.0
        assert res["delta"]["cost_savings_eur"] > 0.0

    def test_peak_demand_charge_shaving_single_and_multi_period(self) -> None:
        # Flat energy tariff + high peak demand charge -> TES shaves afternoon spike
        day_demand = [80.0] * 10 + [480.0, 500.0, 480.0] + [80.0] * 11
        payload: dict[str, Any] = {
            "cooling_demand_kw_th": day_demand * 2,
            "ambient_temp_c": [30.0] * 48,
            "import_price_eur_per_kwh": [0.15] * 48,
            "demand_charge_eur_per_kw": 20.0,
            "demand_charge_period_steps": 24,
            "chiller": {"q_max_kw_th": 550.0, "cop_nominal": 5.0},
            "tes": {
                "storage_type": "chilled_water",
                "capacity_kwh_th": 1500.0,
                "max_charge_kw_th": 250.0,
                "max_discharge_kw_th": 300.0,
                "eta_charge": 0.95,
                "eta_discharge": 0.95,
                "standby_gain_per_hour": 0.004,
                "soc_min": 0.05,
                "soc_max": 0.95,
                "soc_init": 0.05,
            },
        }
        res = calculate_chiller_cooling_tes(payload)
        assert res["delta"]["peak_grid_import_reduction_kw"] > 30.0
        assert res["delta"]["demand_charge_savings_eur"] > 1000.0
        assert res["delta"]["cost_savings_eur"] > 1000.0
        assert (
            res["flexible"]["kpis"]["total_cost_eur"]
            < res["baseline"]["kpis"]["total_cost_eur"]
        )
        _assert_exact_balances(
            res,
            payload,
            soc_min=0.05,
            soc_max=0.95,
            eta_charge=0.95,
            eta_discharge=0.95,
            step_hours=1.0,
        )

    def test_unmet_cooling_and_initial_soc_usage(self) -> None:
        payload: dict[str, Any] = {
            "cooling_demand_kw_th": [100.0, 450.0, 450.0, 100.0],
            "ambient_temp_c": [32.0] * 4,
            "import_price_eur_per_kwh": [0.20, 0.30, 0.30, 0.20],
            "chiller": {"q_max_kw_th": 300.0, "cop_nominal": 5.0},
            "tes": {
                "storage_type": "chilled_water",
                "capacity_kwh_th": 500.0,
                "max_charge_kw_th": 200.0,
                "max_discharge_kw_th": 200.0,
                "eta_charge": 0.95,
                "eta_discharge": 0.95,
                "standby_gain_per_hour": 0.005,
                "soc_min": 0.0,
                "soc_max": 1.0,
                "soc_init": 0.8,
            },
        }
        res = calculate_chiller_cooling_tes(payload)
        assert res["baseline"]["kpis"]["unmet_cooling_kwh_th"] == pytest.approx(300.0)
        assert res["baseline"]["kpis"]["unmet_cooling_hours"] == pytest.approx(2.0)
        # Initial stored energy discharges at high-price hours, reducing cost and/or unmet load
        assert res["delta"]["cost_savings_eur"] > 0.0
        assert (
            res["flexible"]["kpis"]["unmet_cooling_kwh_th"]
            <= res["baseline"]["kpis"]["unmet_cooling_kwh_th"] + 1e-9
        )

    def test_overload_peak_shaving_clears_unmet_and_captures_demand_savings(
        self,
    ) -> None:
        # 3 overload hours (700 kW > q_max=500 kW) -> 600 kWh_th unmet in baseline.
        # Planner must request res - q_dir_lim (not base_direct - q_dir_lim) so
        # direct chiller load actually drops below q_max and shaves peak import.
        payload: dict[str, Any] = {
            "cooling_demand_kw_th": [100.0] * 10 + [700.0, 700.0, 700.0] + [100.0] * 11,
            "ambient_temp_c": [35.0] * 24,
            "import_price_eur_per_kwh": [0.15] * 24,
            "demand_charge_eur_per_kw": 32.0,
            "chiller": {"q_max_kw_th": 500.0, "cop_nominal": 5.0},
            "tes": {
                "storage_type": "chilled_water",
                "capacity_kwh_th": 2000.0,
                "max_charge_kw_th": 300.0,
                "max_discharge_kw_th": 400.0,
                "eta_charge": 0.96,
                "eta_discharge": 0.96,
                "standby_gain_per_hour": 0.002,
                "soc_min": 0.05,
                "soc_max": 0.95,
                "soc_init": 0.05,
            },
        }
        res = calculate_chiller_cooling_tes(payload)
        assert res["baseline"]["kpis"]["unmet_cooling_kwh_th"] == pytest.approx(600.0)
        assert res["flexible"]["kpis"]["unmet_cooling_kwh_th"] == pytest.approx(
            0.0, abs=1e-9
        )
        assert res["delta"]["unmet_cooling_reduction_kwh_th"] == pytest.approx(600.0)
        assert res["delta"]["peak_grid_import_reduction_kw"] > 45.0
        assert res["delta"]["cost_savings_eur"] > 1500.0
        _assert_exact_balances(
            res,
            payload,
            soc_min=0.05,
            soc_max=0.95,
            eta_charge=0.96,
            eta_discharge=0.96,
            step_hours=1.0,
        )

    def test_overload_arbitrage_avoids_zero_savings_overload_hours(self) -> None:
        # Overload hours (750 kW, q_max=500, max_dis=250) leave q_dir pinned at q_max
        # under any feasible discharge, yielding zero energy savings. Planner must
        # direct both initial tank energy and cheap off-peak charge to the non-overload
        # high-price hours instead of wasting TES on overload hours.
        payload: dict[str, Any] = {
            "cooling_demand_kw_th": [0.0] * 8 + [750.0] * 4 + [250.0] * 4,
            "ambient_temp_c": [35.0] * 16,
            "import_price_eur_per_kwh": [0.05] * 8 + [0.40] * 4 + [0.35] * 4,
            "chiller": {"q_max_kw_th": 500.0, "cop_nominal": 5.0},
            "tes": {
                "storage_type": "chilled_water",
                "capacity_kwh_th": 1400.0,
                "max_charge_kw_th": 250.0,
                "max_discharge_kw_th": 250.0,
                "eta_charge": 0.96,
                "eta_discharge": 0.96,
                "standby_gain_per_hour": 0.002,
                "soc_min": 0.05,
                "soc_max": 0.95,
                "soc_init": 0.20,
            },
        }
        res = calculate_chiller_cooling_tes(payload)
        flex_dis = res["flexible"]["series"]["tes_discharge_th_kw"]
        assert flex_dis[8:12] == pytest.approx([0.0, 0.0, 0.0, 0.0], abs=1e-9)
        assert flex_dis[12:16] == pytest.approx([250.0, 250.0, 250.0, 250.0], abs=1e-6)
        assert res["delta"]["cost_savings_eur"] > 45.0
        _assert_exact_balances(
            res,
            payload,
            soc_min=0.05,
            soc_max=0.95,
            eta_charge=0.96,
            eta_discharge=0.96,
            step_hours=1.0,
        )

    def test_overload_arbitrage_discharge_cap_uses_residual_demand(self) -> None:
        # When max_discharge_kw_th > q_max_kw_th on an overload hour, Pass 3 must cap
        # discharge at min(residual_demand, max_discharge) rather than base_direct so
        # TES can both cover the excess and displace the full direct chiller load.
        payload: dict[str, Any] = {
            "cooling_demand_kw_th": [0.0] * 6 + [650.0] * 2,
            "ambient_temp_c": [35.0] * 8,
            "import_price_eur_per_kwh": [0.02] * 6 + [0.45] * 2,
            "chiller": {"q_max_kw_th": 500.0, "cop_nominal": 5.0},
            "tes": {
                "storage_type": "chilled_water",
                "capacity_kwh_th": 2000.0,
                "max_charge_kw_th": 400.0,
                "max_discharge_kw_th": 650.0,
                "eta_charge": 0.98,
                "eta_discharge": 0.98,
                "standby_gain_per_hour": 0.0,
                "soc_min": 0.0,
                "soc_max": 1.0,
                "soc_init": 0.0,
            },
        }
        res = calculate_chiller_cooling_tes(payload)
        assert res["flexible"]["series"]["tes_discharge_th_kw"][6:8] == pytest.approx(
            [650.0, 650.0], abs=1e-6
        )
        assert res["flexible"]["series"]["chiller_direct_th_kw"][6:8] == pytest.approx(
            [0.0, 0.0], abs=1e-6
        )
        assert res["flexible"]["kpis"]["unmet_cooling_kwh_th"] == pytest.approx(
            0.0, abs=1e-9
        )
        assert res["delta"]["cost_savings_eur"] > 80.0
        _assert_exact_balances(
            res,
            payload,
            soc_min=0.0,
            soc_max=1.0,
            eta_charge=0.98,
            eta_discharge=0.98,
            step_hours=1.0,
        )

    def test_flat_payload_keys_and_determinism(self) -> None:
        flat_payload: dict[str, Any] = {
            "cooling_demand_kw_th": [50.0, 150.0, 250.0, 100.0],
            "ambient_temp_c": [18.0, 24.0, 34.0, 26.0],
            "import_price_eur_per_kwh": [0.05, 0.10, 0.35, 0.20],
            "q_max_kw_th": 300.0,
            "cop_nominal": 5.0,
            "storage_type": "chilled_water",
            "capacity_kwh_th": 400.0,
            "soc_min": 0.0,
            "soc_max": 1.0,
            "soc_init": 0.0,
        }
        r1 = calculate_chiller_cooling_tes(flat_payload)
        r2 = calculate_chiller_cooling_tes(flat_payload)
        assert r1 == r2
        assert r1["delta"]["cost_savings_eur"] > 0.0

    def test_zero_capacity_tes_matches_baseline_identically(self) -> None:
        payload: dict[str, Any] = {
            "cooling_demand_kw_th": [100.0, 200.0, 150.0],
            "ambient_temp_c": [20.0, 30.0, 25.0],
            "import_price_eur_per_kwh": [0.05, 0.30, 0.15],
            "chiller": {"q_max_kw_th": 250.0},
            "tes": {"capacity_kwh_th": 0.0},
        }
        res = calculate_chiller_cooling_tes(payload)
        assert res["flexible"]["kpis"]["total_cost_eur"] == pytest.approx(
            res["baseline"]["kpis"]["total_cost_eur"]
        )
        assert res["delta"]["cooling_shifted_kwh_th"] == 0.0


# ---------------------------------------------------------------------------
# 4. Adversarial Randomized Dominance & Conservation Fuzz (>= 150 trials)
# ---------------------------------------------------------------------------
class TestDominanceAndConservationFuzz:
    def test_randomized_adversarial_dominance_and_conservation_160_trials(self) -> None:
        rng = random.Random(20260215)
        for trial in range(160):
            n = rng.choice([8, 24, 48, 72])
            step_hours = rng.choice([0.25, 0.5, 1.0])
            scale = rng.choice([1.0, 10.0, 500.0])  # spans 100 kWh_th to 100+ MWh_th
            q_max = rng.uniform(80.0, 300.0) * scale
            cap = rng.choice([0.0, rng.uniform(100.0, 1500.0) * scale])
            storage_type = rng.choice(["chilled_water", "ice"])
            ice_factor = rng.uniform(0.55, 1.0)
            eta_c = rng.uniform(0.75, 1.0)
            eta_d = rng.uniform(0.75, 1.0)
            standby = rng.choice(
                [0.0, rng.uniform(0.001, 0.02), rng.uniform(0.05, 0.25)]
            )
            soc_min = rng.uniform(0.0, 0.25)
            soc_max = rng.uniform(max(soc_min + 0.05, 0.5), 1.0)
            soc_init = rng.uniform(soc_min, soc_max)

            demand = [
                0.0 if rng.random() < 0.25 else rng.uniform(0.0, q_max * 1.1)
                for _ in range(n)
            ]
            ambient = [rng.uniform(2.0, 42.0) for _ in range(n)]
            import_price = [rng.uniform(-0.15, 0.45) for _ in range(n)]
            export_price = [min(p, rng.uniform(-0.10, 0.20)) for p in import_price]
            pv = [
                0.0 if rng.random() < 0.4 else rng.uniform(0.0, q_max / 3.0)
                for _ in range(n)
            ]
            demand_charge = rng.choice([0.0, 0.0, rng.uniform(2.0, 35.0)])
            period_steps = rng.choice([None, 12, 24]) if demand_charge > 0.0 else None

            payload: dict[str, Any] = {
                "cooling_demand_kw_th": demand,
                "ambient_temp_c": ambient,
                "import_price_eur_per_kwh": import_price,
                "export_price_eur_per_kwh": export_price,
                "pv_kw": pv,
                "step_hours": step_hours,
                "demand_charge_eur_per_kw": demand_charge,
                "demand_charge_period_steps": period_steps,
                "allow_pv_curtailment": rng.choice([True, False]),
                "chiller": {
                    "q_max_kw_th": q_max,
                    "cop_nominal": rng.uniform(3.5, 6.5),
                    "ambient_rating_c": 35.0,
                    "ambient_cop_slope_per_c": rng.uniform(0.0, 0.035),
                    "cop_min": 1.2,
                    "cop_max": 10.0,
                    "eir_c0": rng.uniform(0.05, 0.20),
                    "eir_c1": rng.uniform(0.25, 0.55),
                    "eir_c2": rng.uniform(0.25, 0.60),
                    "eir_c3": rng.uniform(0.0, 0.15),
                    "min_plr": rng.uniform(0.10, 0.30),
                    "aux_power_per_kw_th": rng.uniform(0.0, 0.03),
                    "aux_standby_kw": rng.uniform(0.0, 2.0) * scale,
                    "free_cooling_enabled": rng.choice([True, False]),
                    "free_cooling_max_temp_c": rng.uniform(6.0, 14.0),
                    "free_cooling_cop": rng.uniform(12.0, 25.0),
                    "ice_cop_factor": ice_factor,
                },
                "tes": {
                    "storage_type": storage_type,
                    "capacity_kwh_th": cap,
                    "max_charge_kw_th": rng.uniform(0.2, 1.0) * q_max,
                    "max_discharge_kw_th": rng.uniform(0.2, 1.0) * q_max,
                    "eta_charge": eta_c,
                    "eta_discharge": eta_d,
                    "standby_gain_per_hour": standby,
                    "soc_min": soc_min,
                    "soc_max": soc_max,
                    "soc_init": soc_init,
                },
            }

            res = calculate_chiller_cooling_tes(payload)
            base_cost = res["baseline"]["kpis"]["total_cost_eur"]
            flex_cost = res["flexible"]["kpis"]["total_cost_eur"]
            cost_tol = max(1e-9, 1e-9 * max(abs(base_cost), abs(flex_cost), 1.0))

            assert flex_cost <= base_cost + cost_tol, (
                f"Trial {trial}: flexible ({flex_cost}) > baseline ({base_cost})"
            )
            assert res["delta"]["cost_savings_eur"] >= -cost_tol

            _assert_exact_balances(
                res,
                payload,
                soc_min=soc_min,
                soc_max=soc_max,
                eta_charge=eta_c,
                eta_discharge=eta_d,
                step_hours=step_hours,
            )


# ---------------------------------------------------------------------------
# 5. Full-Year 8,760h & 35,040-Step Zero-Drift Large-Scale Runs (NO timing asserts)
# ---------------------------------------------------------------------------
class TestAnnualZeroDriftScale:
    @pytest.mark.parametrize(
        ("n_steps", "step_hours", "capacity_kwh_th", "q_max_kw_th", "storage_type"),
        [
            # 8,760h hourly district cooling plant (120 MWh_th CW-TES)
            (8760, 1.0, 120_000.0, 20_000.0, "chilled_water"),
            # 35,040 x 15-min campus ice plant (100 MWh_th ITES)
            (35040, 0.25, 100_000.0, 18_000.0, "ice"),
        ],
    )
    def test_annual_zero_drift_and_cost_reduction(
        self,
        n_steps: int,
        step_hours: float,
        capacity_kwh_th: float,
        q_max_kw_th: float,
        storage_type: str,
    ) -> None:
        demand: list[float] = []
        ambient: list[float] = []
        prices: list[float] = []
        pv: list[float] = []

        for step in range(n_steps):
            hour_of_year = step * step_hours
            day_frac = (hour_of_year % 24.0) / 24.0
            season_frac = (hour_of_year % 8760.0) / 8760.0
            # Synthetic seasonal + diurnal temperature, cooling load, PV, and EPEX price
            t_amb = (
                15.0
                + 13.0 * math.sin(2.0 * math.pi * (season_frac - 0.25))
                + 6.0 * math.sin(2.0 * math.pi * (day_frac - 0.30))
            )
            ambient.append(t_amb)

            cool_factor = max(0.0, (t_amb - 18.0) / 18.0)
            diurnal_load = max(0.0, math.sin(2.0 * math.pi * (day_frac - 0.25)))
            demand.append(q_max_kw_th * (0.15 + 0.70 * cool_factor * diurnal_load))

            # Midday PV bell curve
            solar = max(0.0, math.sin(math.pi * max(0.0, (day_frac - 0.25) / 0.5)))
            pv.append(0.18 * q_max_kw_th * solar * (0.4 + 0.6 * max(0.0, cool_factor)))

            # Diurnal EPEX price with occasional midday negative prices in summer
            p = (
                0.14
                + 0.12 * math.sin(2.0 * math.pi * (day_frac - 0.55))
                - (0.20 if (0.45 <= day_frac <= 0.55 and t_amb > 26.0) else 0.0)
            )
            prices.append(p)

        payload: dict[str, Any] = {
            "cooling_demand_kw_th": demand,
            "ambient_temp_c": ambient,
            "import_price_eur_per_kwh": prices,
            "export_price_eur_per_kwh": 0.02,
            "pv_kw": pv,
            "step_hours": step_hours,
            "demand_charge_eur_per_kw": 12.0,
            "demand_charge_period_steps": int(round(730.0 / step_hours)),
            "chiller": {
                "q_max_kw_th": q_max_kw_th,
                "cop_nominal": 5.4,
                "free_cooling_enabled": True,
                "free_cooling_max_temp_c": 10.0,
                "free_cooling_cop": 20.0,
                "ice_cop_factor": 0.70,
            },
            "tes": {
                "storage_type": storage_type,
                "capacity_kwh_th": capacity_kwh_th,
                "max_charge_kw_th": 0.6 * q_max_kw_th,
                "max_discharge_kw_th": 0.6 * q_max_kw_th,
                "eta_charge": 0.95,
                "eta_discharge": 0.95,
                "standby_gain_per_hour": 0.003,
                "soc_min": 0.05,
                "soc_max": 0.95,
                "soc_init": 0.05,
            },
        }

        res = calculate_chiller_cooling_tes(payload)
        assert res["config"]["steps"] == n_steps
        assert res["baseline"]["conservation"]["all_balanced"] is True
        assert res["flexible"]["conservation"]["all_balanced"] is True
        assert (
            res["flexible"]["kpis"]["total_cost_eur"]
            < res["baseline"]["kpis"]["total_cost_eur"]
        )
        assert res["delta"]["cooling_shifted_kwh_th"] > 0.0
        assert res["baseline"]["kpis"]["free_cooling_kwh_th"] > 0.0
        _assert_exact_balances(
            res,
            payload,
            soc_min=0.05,
            soc_max=0.95,
            eta_charge=0.95,
            eta_discharge=0.95,
            step_hours=step_hours,
        )


# ---------------------------------------------------------------------------
# 6. Strict Input Validation
# ---------------------------------------------------------------------------
class TestStrictValidation:
    @staticmethod
    def _valid_payload() -> dict[str, Any]:
        return {
            "cooling_demand_kw_th": [100.0, 200.0],
            "ambient_temp_c": [22.0, 32.0],
            "import_price_eur_per_kwh": [0.10, 0.30],
            "chiller": {"q_max_kw_th": 300.0},
            "tes": {"capacity_kwh_th": 500.0},
        }

    @pytest.mark.parametrize(
        "mutator",
        [
            lambda p: "not-a-dict",
            lambda p: {k: v for k, v in p.items() if k != "cooling_demand_kw_th"},
            lambda p: {k: v for k, v in p.items() if k != "ambient_temp_c"},
            lambda p: {k: v for k, v in p.items() if k != "import_price_eur_per_kwh"},
            lambda p: {**p, "cooling_demand_kw_th": []},
            lambda p: {**p, "cooling_demand_kw_th": "123"},
            lambda p: {**p, "cooling_demand_kw_th": [-1.0, 100.0]},
            lambda p: {**p, "cooling_demand_kw_th": [math.nan, 100.0]},
            lambda p: {**p, "cooling_demand_kw_th": [math.inf, 100.0]},
            lambda p: {**p, "cooling_demand_kw_th": [True, 100.0]},
            lambda p: {**p, "ambient_temp_c": [25.0]},  # mismatched length
            lambda p: {**p, "import_price_eur_per_kwh": [0.1, -math.inf]},
            lambda p: {**p, "export_price_eur_per_kwh": "bad"},
            lambda p: {**p, "export_price_eur_per_kwh": [0.1]},  # mismatched length
            lambda p: {**p, "pv_kw": [-5.0, 0.0]},
            lambda p: {**p, "emission_factor_kg_per_kwh": -0.1},
            lambda p: {**p, "step_hours": 0.0},
            lambda p: {**p, "step_hours": True},
            lambda p: {**p, "demand_charge_eur_per_kw": -1.0},
            lambda p: {**p, "demand_charge_period_steps": 0},
            lambda p: {**p, "demand_charge_period_steps": True},
            lambda p: {**p, "allow_pv_curtailment": 1},
            lambda p: {**p, "chiller": "invalid"},
            lambda p: {**p, "tes": "invalid"},
            lambda p: {**p, "chiller": {}},  # missing q_max_kw_th
            lambda p: {**p, "chiller": {"q_max_kw_th": 0.0}},
            lambda p: {**p, "chiller": {"q_max_kw_th": 300.0, "cop_min": 0.0}},
            lambda p: {
                **p,
                "chiller": {"q_max_kw_th": 300.0, "cop_min": 6.0, "cop_max": 4.0},
            },
            lambda p: {
                **p,
                "chiller": {
                    "q_max_kw_th": 300.0,
                    "cop_nominal": 10.0,
                    "cop_max": 9.0,
                },
            },
            lambda p: {
                **p,
                "chiller": {"q_max_kw_th": 300.0, "ambient_cop_slope_per_c": -0.01},
            },
            lambda p: {**p, "chiller": {"q_max_kw_th": 300.0, "min_plr": 0.0}},
            lambda p: {
                **p,
                "chiller": {
                    "q_max_kw_th": 300.0,
                    "eir_c0": -1.0,
                    "eir_c1": 0.0,
                    "eir_c2": 0.0,
                },
            },
            lambda p: {
                **p,
                "chiller": {
                    "q_max_kw_th": 300.0,
                    "eir_c0": 1.0,
                    "eir_c1": -5.0,
                    "eir_c2": 5.0,
                    "min_plr": 0.1,
                },
            },
            lambda p: {
                **p,
                "chiller": {
                    "q_max_kw_th": 300.0,
                    "eir_c0": 1.0,
                    "eir_c1": -6.0,
                    "eir_c2": 9.0,
                    "eir_c3": -3.0,
                    "min_plr": 0.1,
                },
            },
            lambda p: {
                **p,
                "chiller": {"q_max_kw_th": 300.0, "aux_power_per_kw_th": -0.01},
            },
            lambda p: {
                **p,
                "chiller": {"q_max_kw_th": 300.0, "aux_standby_kw": -1.0},
            },
            lambda p: {
                **p,
                "chiller": {"q_max_kw_th": 300.0, "free_cooling_enabled": "yes"},
            },
            lambda p: {
                **p,
                "chiller": {"q_max_kw_th": 300.0, "free_cooling_cop": 0.0},
            },
            lambda p: {
                **p,
                "chiller": {"q_max_kw_th": 300.0, "free_cooling_max_kw_th": -10.0},
            },
            lambda p: {**p, "chiller": {"q_max_kw_th": 300.0, "ice_cop_factor": 1.2}},
            lambda p: {**p, "tes": {"storage_type": "pcm"}},
            lambda p: {**p, "tes": {"capacity_kwh_th": -10.0}},
            lambda p: {
                **p,
                "tes": {"capacity_kwh_th": 500.0, "max_charge_kw_th": -1.0},
            },
            lambda p: {
                **p,
                "tes": {"capacity_kwh_th": 500.0, "max_discharge_kw_th": -1.0},
            },
            lambda p: {**p, "tes": {"capacity_kwh_th": 500.0, "eta_charge": 0.0}},
            lambda p: {**p, "tes": {"capacity_kwh_th": 500.0, "eta_discharge": 1.1}},
            lambda p: {
                **p,
                "tes": {"capacity_kwh_th": 500.0, "standby_gain_per_hour": 1.0},
            },
            lambda p: {**p, "tes": {"capacity_kwh_th": 500.0, "soc_min": -0.1}},
            lambda p: {**p, "tes": {"capacity_kwh_th": 500.0, "soc_max": 1.2}},
            lambda p: {
                **p,
                "tes": {"capacity_kwh_th": 500.0, "soc_min": 0.6, "soc_max": 0.4},
            },
            lambda p: {
                **p,
                "tes": {
                    "capacity_kwh_th": 500.0,
                    "soc_min": 0.1,
                    "soc_max": 0.9,
                    "soc_init": 0.95,
                },
            },
        ],
    )
    def test_invalid_payloads_raise_value_error(self, mutator: Any) -> None:
        bad = mutator(self._valid_payload())
        with pytest.raises(ValueError):
            calculate_chiller_cooling_tes(bad)

    def test_helper_function_validation_errors(self) -> None:
        with pytest.raises(ValueError):
            evaluate_chiller_cop(25.0, cop_min=0.0)
        with pytest.raises(ValueError):
            evaluate_chiller_cop(25.0, cop_nominal=10.0, cop_max=8.0)
        with pytest.raises(ValueError):
            evaluate_chiller_cop(25.0, ambient_cop_slope_per_c=-0.1)
        with pytest.raises(ValueError):
            evaluate_chiller_cop(25.0, mode_factor=0.0)

        with pytest.raises(ValueError):
            evaluate_chiller_eir_factor(1.2)
        with pytest.raises(ValueError):
            evaluate_chiller_eir_factor(0.5, min_plr=0.0)

        with pytest.raises(ValueError):
            evaluate_chiller_electrical_kw(-1.0, 0.0, q_max_kw_th=100.0, cop_cw=5.0)
        with pytest.raises(ValueError):
            evaluate_chiller_electrical_kw(50.0, 0.0, q_max_kw_th=0.0, cop_cw=5.0)
        with pytest.raises(ValueError):
            evaluate_chiller_electrical_kw(80.0, 40.0, q_max_kw_th=100.0, cop_cw=5.0)
        with pytest.raises(ValueError):
            evaluate_chiller_electrical_kw(50.0, 0.0, q_max_kw_th=100.0, cop_cw=0.0)
        with pytest.raises(ValueError):
            evaluate_chiller_electrical_kw(
                50.0, 0.0, q_max_kw_th=100.0, cop_cw=5.0, min_plr=0.0
            )

        with pytest.raises(ValueError):
            calculate_rated_eseer(cop_min=0.0)
        with pytest.raises(ValueError):
            calculate_rated_eseer(ambient_cop_slope_per_c=-0.1)
        with pytest.raises(ValueError):
            calculate_rated_eseer(min_plr=0.0)
