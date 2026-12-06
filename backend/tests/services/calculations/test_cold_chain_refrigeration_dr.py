"""Comprehensive tests for cold_chain_refrigeration_dr pure calculation engine."""

from __future__ import annotations

import ast
import math
import pathlib
import random
from typing import Any

import pytest

from app.services.calculations.cold_chain_refrigeration_dr import (
    calculate_cold_chain_refrigeration_dr,
    calculate_refrigeration_cop,
    step_two_node_thermal,
)


def _tol(scale: float) -> float:
    return max(1e-12, 1e-9 * abs(scale))


def _base_warehouse_params(**overrides: Any) -> dict[str, Any]:
    """Return a well-posed 24-hour deep-freeze R744 cold-storage scenario."""
    n = 24
    params: dict[str, Any] = {
        "refrigerant": "co2_r744",
        "step_hours": 1.0,
        "t_ambient_c": [
            14.0,
            13.0,
            12.5,
            12.0,
            12.5,
            14.0,
            16.5,
            19.0,
            22.0,
            25.0,
            28.0,
            30.5,
            33.0,
            35.5,
            37.0,
            37.5,
            36.0,
            33.5,
            30.0,
            26.0,
            22.0,
            19.0,
            17.0,
            15.5,
        ],
        "import_price_eur_per_kwh": [
            0.08,
            0.07,
            0.06,
            0.05,
            0.06,
            0.08,
            0.12,
            0.18,
            0.22,
            0.20,
            0.16,
            0.14,
            0.15,
            0.18,
            0.24,
            0.28,
            0.34,
            0.38,
            0.35,
            0.28,
            0.20,
            0.15,
            0.11,
            0.09,
        ],
        "q_infiltration_kw": [25.0] * 6 + [55.0] * 12 + [30.0] * 6,
        "defrost_heat_kw": [0.0] * 5 + [35.0] + [0.0] * 11 + [35.0] + [0.0] * 6,
        "aux_elec_kw": [12.0] * n,
        "pv_kw": [0.0] * 6
        + [20.0, 45.0, 80.0, 120.0, 150.0, 170.0, 175.0, 160.0, 130.0, 90.0, 50.0, 15.0]
        + [0.0] * 6,
        "c_air_kwh_per_k": 35.0,
        "c_product_kwh_per_k": 420.0,
        "ua_wall_kw_per_k": 2.4,
        "ua_air_product_kw_per_k": 85.0,
        "q_cool_max_kw": 650.0,
        "t_product_min_c": -24.0,
        "t_product_max_c": -18.0,
        "t_air_min_c": -26.0,
        "t_air_max_c": -16.0,
        "t_setpoint_c": -18.8,
        "t_air_init_c": -18.8,
        "t_product_init_c": -18.8,
        "peak_demand_charge_eur_per_kw": 0.0,
    }
    params.update(overrides)
    return params


# ---------------------------------------------------------------------------
# 1. R744 Transcritical & R717 Subcritical COP Physics Tests
# ---------------------------------------------------------------------------
class TestRefrigerationCopPhysics:
    def test_r744_subcritical_carnot_lorentz_exact(self) -> None:
        cop = calculate_refrigeration_cop(
            refrigerant="co2_r744",
            t_air_ref_c=-20.0,
            t_ambient_c=15.0,
            dt_evap_k=7.0,
            dt_cond_k=8.0,
            eta_carnot=0.48,
        )
        t_evap_k = (-20.0 - 7.0) + 273.15
        t_cond_k = (15.0 + 8.0) + 273.15
        expected = 0.48 * (t_evap_k / (t_cond_k - t_evap_k))
        assert cop == pytest.approx(expected, rel=1e-12, abs=1e-12)

    def test_r744_c0_continuity_at_transition_and_critical_point(self) -> None:
        eps = 1e-8
        for threshold in (27.0, 31.0):
            cop_left = calculate_refrigeration_cop(
                refrigerant="co2_r744",
                t_air_ref_c=-20.0,
                t_ambient_c=threshold - eps,
            )
            cop_mid = calculate_refrigeration_cop(
                refrigerant="co2_r744",
                t_air_ref_c=-20.0,
                t_ambient_c=threshold,
            )
            cop_right = calculate_refrigeration_cop(
                refrigerant="co2_r744",
                t_air_ref_c=-20.0,
                t_ambient_c=threshold + eps,
            )
            assert abs(cop_left - cop_mid) < 1e-7
            assert abs(cop_right - cop_mid) < 1e-7

    def test_r744_steeper_transcritical_derating_above_31c_and_monotonic(self) -> None:
        temps = [-25.0 + 0.5 * i for i in range(160)]  # -25 to +54.5 C
        cops = [
            calculate_refrigeration_cop(
                refrigerant="co2_r744",
                t_air_ref_c=-20.0,
                t_ambient_c=t,
            )
            for t in temps
        ]
        for i in range(len(cops) - 1):
            assert cops[i + 1] <= cops[i] + 1e-15

        # Compare relative drop per K in transition [27, 31] vs supercritical [31, 35]
        cop_27 = calculate_refrigeration_cop(
            refrigerant="co2_r744", t_air_ref_c=-20.0, t_ambient_c=27.0
        )
        cop_31 = calculate_refrigeration_cop(
            refrigerant="co2_r744", t_air_ref_c=-20.0, t_ambient_c=31.0
        )
        cop_35 = calculate_refrigeration_cop(
            refrigerant="co2_r744", t_air_ref_c=-20.0, t_ambient_c=35.0
        )
        rel_drop_trans = (cop_27 - cop_31) / cop_27
        rel_drop_super = (cop_31 - cop_35) / cop_31
        assert rel_drop_super > rel_drop_trans

    def test_r717_no_transcritical_penalty_vs_r744_at_same_eta(self) -> None:
        cop_r744_20 = calculate_refrigeration_cop(
            refrigerant="co2_r744",
            t_air_ref_c=-20.0,
            t_ambient_c=20.0,
            eta_carnot=0.50,
        )
        cop_r717_20 = calculate_refrigeration_cop(
            refrigerant="ammonia_r717",
            t_air_ref_c=-20.0,
            t_ambient_c=20.0,
            eta_carnot=0.50,
        )
        assert cop_r744_20 == pytest.approx(cop_r717_20, rel=1e-12)

        cop_r744_40 = calculate_refrigeration_cop(
            refrigerant="co2_r744",
            t_air_ref_c=-20.0,
            t_ambient_c=40.0,
            eta_carnot=0.50,
        )
        cop_r717_40 = calculate_refrigeration_cop(
            refrigerant="ammonia_r717",
            t_air_ref_c=-20.0,
            t_ambient_c=40.0,
            eta_carnot=0.50,
        )
        assert cop_r717_40 > cop_r744_40

    def test_zero_negative_tiny_lift_and_clamp_bounds(self) -> None:
        # Negative lift: t_ambient = -40 C, t_air_ref = 4 C -> clamped safely to cop_max
        for t_amb in (-40.0, -11.0, -11.0 + 1e-11, 2.0):
            cop = calculate_refrigeration_cop(
                refrigerant="co2_r744",
                t_air_ref_c=4.0,
                t_ambient_c=t_amb,
                dt_evap_k=7.0,
                dt_cond_k=8.0,
                cop_min=0.9,
                cop_max=6.5,
            )
            assert cop == pytest.approx(6.5, rel=1e-12)

        # Extreme heatwave clamps cleanly to cop_min
        cop_hot = calculate_refrigeration_cop(
            refrigerant="co2_r744",
            t_air_ref_c=-25.0,
            t_ambient_c=95.0,
            cop_min=0.85,
            cop_max=6.5,
        )
        assert cop_hot == pytest.approx(0.85, rel=1e-12)


# ---------------------------------------------------------------------------
# 2. Exact Closed-Form 2x2 Implicit Thermal Network Tests
# ---------------------------------------------------------------------------
class TestTwoNodeThermalNetwork:
    @pytest.mark.parametrize(
        ("c_air", "c_prod", "ua_wall", "ua_ap", "dt", "q_cool"),
        [
            (20.0, 400.0, 2.5, 60.0, 1.0, 150.0),
            (0.5, 5000.0, 10.0, 2000.0, 0.25, 800.0),  # stiff coupling
            (10.0, 100.0, 5.0, 50.0, 100.0, 40.0),  # huge dt unconditional stability
            (30.0, 300.0, 0.0, 80.0, 1.0, 100.0),  # adiabatic wall
            (30.0, 300.0, 2.0, 0.0, 1.0, 75.0),  # decoupled product
            (500.0, 25000.0, 120.0, 4000.0, 0.25, 20000.0),  # 20 MW_th hub
        ],
    )
    def test_exact_closed_form_two_node_conservation(
        self,
        c_air: float,
        c_prod: float,
        ua_wall: float,
        ua_ap: float,
        dt: float,
        q_cool: float,
    ) -> None:
        out = step_two_node_thermal(
            t_air_c=-19.5,
            t_product_c=-21.0,
            t_ambient_c=32.0,
            q_cool_kw=q_cool,
            q_infiltration_kw=45.0,
            q_defrost_kw=25.0,
            c_air_kwh_per_k=c_air,
            c_product_kwh_per_k=c_prod,
            ua_wall_kw_per_k=ua_wall,
            ua_air_product_kw_per_k=ua_ap,
            step_hours=dt,
        )
        scale = max(
            1.0,
            abs(out["delta_e_air_kwh"]),
            abs(out["delta_e_product_kwh"]),
            q_cool * dt,
        )
        assert abs(out["thermal_balance_residual_kwh"]) <= _tol(scale)

        # Verify both implicit backward-Euler equations independently
        ta1 = out["t_air_next_c"]
        tp1 = out["t_product_next_c"]
        lhs_air = c_air * (ta1 - (-19.5)) / dt
        rhs_air = ua_wall * (32.0 - ta1) + ua_ap * (tp1 - ta1) + 45.0 + 25.0 - q_cool
        assert abs(lhs_air - rhs_air) <= _tol(max(1.0, abs(lhs_air), abs(rhs_air)))

        lhs_prod = c_prod * (tp1 - (-21.0)) / dt
        rhs_prod = ua_ap * (ta1 - tp1)
        assert abs(lhs_prod - rhs_prod) <= _tol(max(1.0, abs(lhs_prod), abs(rhs_prod)))

        # Product temperature is always a convex combination of t_prod_0 and t_air_1
        lo = min(-21.0, ta1) - 1e-12
        hi = max(-21.0, ta1) + 1e-12
        assert lo <= tp1 <= hi

    def test_equilibrium_zero_drift(self) -> None:
        out = step_two_node_thermal(
            t_air_c=-20.0,
            t_product_c=-20.0,
            t_ambient_c=-20.0,
            q_cool_kw=0.0,
            q_infiltration_kw=0.0,
            q_defrost_kw=0.0,
            c_air_kwh_per_k=25.0,
            c_product_kwh_per_k=500.0,
            ua_wall_kw_per_k=3.0,
            ua_air_product_kw_per_k=60.0,
            step_hours=1.0,
        )
        assert out["t_air_next_c"] == -20.0
        assert out["t_product_next_c"] == -20.0
        assert out["thermal_balance_residual_kwh"] == 0.0


# ---------------------------------------------------------------------------
# 3. Core Cold-Chain Thermal-Inertia DR Physics & Invariants
# ---------------------------------------------------------------------------
class TestColdChainDRScenarios:
    def test_deep_freeze_r744_epex_pv_saves_cost_and_respects_haccp_and_terminal(
        self,
    ) -> None:
        res = calculate_cold_chain_refrigeration_dr(_base_warehouse_params())
        base = res["baseline"]
        flex = res["flexible"]
        kpis = res["kpis"]

        assert res["refrigerant"] == "co2_r744"
        assert res["step_count"] == 24
        assert res["thermal_battery_capacity_kwh_th"] == pytest.approx(
            (35.0 + 420.0) * (-18.0 - (-24.0))
        )
        assert base["haccp_compliance_pct"] == 100.0
        assert flex["haccp_compliance_pct"] == 100.0
        assert flex["haccp_violation_steps"] == 0

        # Strict HACCP band check on every step
        for ta, tp in zip(
            flex["timeseries"]["t_air_c"],
            flex["timeseries"]["t_product_c"],
            strict=True,
        ):
            assert -26.0 - 1e-9 <= ta <= -16.0 + 1e-9
            assert -24.0 - 1e-9 <= tp <= -18.0 + 1e-9

        # Meaningful savings and exact dominance
        assert flex["total_cost_eur"] < base["total_cost_eur"]
        assert kpis["cost_savings_eur"] > 0.0
        assert kpis["cost_dominance_verified"] is True
        assert kpis["terminal_state_verified"] is True
        assert flex["terminal_product_temp_c"] <= base["terminal_product_temp_c"] + 1e-9
        assert (
            flex["terminal_stored_cold_kwh_th"]
            >= base["terminal_stored_cold_kwh_th"] - 1e-9
        )

    def test_r744_heatwave_flat_tariff_cop_shifting_saves_energy_and_cost(self) -> None:
        # Flat electricity price: ONLY ambient COP variation (10 C night vs 42 C heatwave)
        params = _base_warehouse_params(
            t_ambient_c=[10.0] * 8 + [42.0] * 8 + [12.0] * 8,
            import_price_eur_per_kwh=[0.25] * 24,
            pv_kw=0.0,
            q_infiltration_kw=30.0,
            defrost_heat_kw=0.0,
            aux_elec_kw=0.0,
            t_setpoint_c=-18.0,
            t_air_init_c=-18.0,
            t_product_init_c=-18.0,
        )
        res = calculate_cold_chain_refrigeration_dr(params)
        assert res["flexible"]["seasonal_cop"] > res["baseline"]["seasonal_cop"]
        assert res["kpis"]["seasonal_cop_gain"] > 0.0
        assert res["kpis"]["elec_energy_savings_kwh"] > 0.0
        assert res["kpis"]["cost_savings_eur"] > 0.0
        assert res["kpis"]["co2_avoided_kg"] > 0.0
        assert res["flexible"]["haccp_violation_steps"] == 0

    def test_negative_epex_prices_trigger_precool_and_earn_revenue(self) -> None:
        params = _base_warehouse_params(
            import_price_eur_per_kwh=[-0.12] * 6 + [0.30] * 12 + [0.10] * 6,
            pv_kw=0.0,
            t_setpoint_c=-18.5,
            t_air_init_c=-18.5,
            t_product_init_c=-18.5,
        )
        res = calculate_cold_chain_refrigeration_dr(params)
        flex_ts = res["flexible"]["timeseries"]
        base_ts = res["baseline"]["timeseries"]

        # Pre-cools much harder during negative-price window than baseline
        flex_neg_cool = math.fsum(flex_ts["q_cool_kw"][:6])
        base_neg_cool = math.fsum(base_ts["q_cool_kw"][:6])
        assert flex_neg_cool > base_neg_cool * 1.5
        assert res["flexible"]["total_cost_eur"] < res["baseline"]["total_cost_eur"]
        assert res["kpis"]["terminal_state_verified"] is True

    def test_pv_surplus_absorption_with_export_disabled_and_negative_export_price(
        self,
    ) -> None:
        # Chilled warehouse [+1, +5] C with midday PV surplus and zero export allowed
        params = _base_warehouse_params(
            refrigerant="ammonia_r717",
            t_product_min_c=1.0,
            t_product_max_c=5.0,
            t_air_min_c=0.5,
            t_air_max_c=5.5,
            t_setpoint_c=4.5,
            t_air_init_c=4.5,
            t_product_init_c=4.5,
            import_price_eur_per_kwh=[0.22] * 24,
            pv_kw=[0.0] * 8 + [220.0] * 8 + [0.0] * 8,
            allow_grid_export=False,
        )
        res = calculate_cold_chain_refrigeration_dr(params)
        assert (
            res["flexible"]["total_pv_curtailed_kwh"]
            < res["baseline"]["total_pv_curtailed_kwh"]
        )
        assert (
            res["flexible"]["total_grid_import_kwh"]
            < res["baseline"]["total_grid_import_kwh"]
        )
        assert res["flexible"]["total_grid_export_kwh"] == 0.0
        assert res["kpis"]["cost_savings_eur"] > 0.0

        # Negative export price should also curtail surplus instead of paying to export
        params_neg_exp = dict(params)
        params_neg_exp["allow_grid_export"] = True
        params_neg_exp["export_price_eur_per_kwh"] = -0.05
        res_neg = calculate_cold_chain_refrigeration_dr(params_neg_exp)
        assert res_neg["flexible"]["total_grid_export_kwh"] == 0.0
        assert res_neg["kpis"]["cost_savings_eur"] > 0.0

        # Positive export price with max_grid_export_kw cap
        params_cap = dict(params)
        params_cap["allow_grid_export"] = True
        params_cap["export_price_eur_per_kwh"] = 0.04
        params_cap["max_grid_export_kw"] = 25.0
        res_cap = calculate_cold_chain_refrigeration_dr(params_cap)
        assert max(res_cap["flexible"]["timeseries"]["grid_export_kw"]) <= 25.0 + 1e-12
        assert res_cap["kpis"]["cost_savings_eur"] > 0.0

    def test_peak_demand_charge_shaves_infiltration_and_defrost_spike(self) -> None:
        # Flat price + steep peak demand charge + afternoon door-infiltration & defrost spike
        params = _base_warehouse_params(
            t_ambient_c=[22.0] * 24,
            import_price_eur_per_kwh=[0.18] * 24,
            q_infiltration_kw=[20.0] * 10 + [260.0] * 4 + [20.0] * 10,
            defrost_heat_kw=[0.0] * 11 + [60.0, 60.0] + [0.0] * 11,
            pv_kw=0.0,
            aux_elec_kw=10.0,
            peak_demand_charge_eur_per_kw=12.0,
            t_setpoint_c=-18.5,
            t_air_init_c=-18.5,
            t_product_init_c=-18.5,
        )
        res = calculate_cold_chain_refrigeration_dr(params)
        assert res["kpis"]["peak_demand_reduction_kw"] > 10.0
        assert res["kpis"]["peak_demand_cost_savings_eur"] > 100.0
        assert res["kpis"]["cost_savings_eur"] > 0.0
        assert res["flexible"]["haccp_violation_steps"] == 0
        assert res["kpis"]["terminal_state_verified"] is True

    def test_terminal_anti_cheating_when_final_hours_are_most_expensive(self) -> None:
        # Adversarial tariff: final 6 hours are 10x more expensive than earlier hours!
        # A cheating optimizer would coast to t_product_max at step N; ours MUST NOT.
        params = _base_warehouse_params(
            import_price_eur_per_kwh=[0.08] * 18 + [0.80] * 6,
            pv_kw=0.0,
            t_setpoint_c=-21.0,
            t_air_init_c=-21.0,
            t_product_init_c=-21.0,
        )
        res = calculate_cold_chain_refrigeration_dr(params)
        base = res["baseline"]
        flex = res["flexible"]
        assert flex["terminal_product_temp_c"] <= base["terminal_product_temp_c"] + 1e-9
        assert (
            flex["terminal_stored_cold_kwh_th"]
            >= base["terminal_stored_cold_kwh_th"] - 1e-9
        )
        assert flex["total_cost_eur"] <= base["total_cost_eur"] + 1e-9
        assert res["kpis"]["terminal_state_verified"] is True
        assert res["kpis"]["cost_dominance_verified"] is True

    def test_edge_regimes_single_step_decoupled_infeasible_and_determinism(
        self,
    ) -> None:
        # 1. Single-step negative price
        res1 = calculate_cold_chain_refrigeration_dr(
            {
                "t_ambient_c": [25.0],
                "import_price_eur_per_kwh": [-0.10],
                "c_air_kwh_per_k": 20.0,
                "c_product_kwh_per_k": 200.0,
                "ua_wall_kw_per_k": 2.0,
                "ua_air_product_kw_per_k": 50.0,
                "q_cool_max_kw": 300.0,
                "t_product_min_c": -24.0,
                "t_product_max_c": -18.0,
                "include_timeseries": False,
            }
        )
        assert "timeseries" not in res1["baseline"]
        assert "timeseries" not in res1["flexible"]
        assert res1["flexible"]["total_cost_eur"] < res1["baseline"]["total_cost_eur"]
        assert res1["kpis"]["terminal_state_verified"] is True

        # 2. Single-step positive price -> baseline fallback exact tie
        res1_pos = calculate_cold_chain_refrigeration_dr(
            {
                "t_ambient_c": [25.0],
                "import_price_eur_per_kwh": [0.20],
                "c_air_kwh_per_k": 20.0,
                "c_product_kwh_per_k": 200.0,
                "ua_wall_kw_per_k": 2.0,
                "ua_air_product_kw_per_k": 50.0,
                "q_cool_max_kw": 300.0,
                "t_product_min_c": -24.0,
                "t_product_max_c": -18.0,
                "t_setpoint_c": -18.0,
                "t_air_init_c": -18.0,
                "t_product_init_c": -18.0,
            }
        )
        assert res1_pos["flexible"]["total_cost_eur"] == pytest.approx(
            res1_pos["baseline"]["total_cost_eur"], abs=1e-12
        )

        # 3. Decoupled product (ua_air_product == 0) & adiabatic wall (ua_wall == 0)
        res_dec = calculate_cold_chain_refrigeration_dr(
            _base_warehouse_params(
                ua_air_product_kw_per_k=0.0,
                ua_wall_kw_per_k=0.0,
                q_infiltration_kw=40.0,
            )
        )
        assert res_dec["flexible"]["haccp_violation_steps"] == 0
        assert (
            res_dec["flexible"]["total_cost_eur"]
            <= res_dec["baseline"]["total_cost_eur"] + 1e-9
        )

        # 4. Undersized chiller (infeasible HACCP) & sub-band freezing ambient
        res_under = calculate_cold_chain_refrigeration_dr(
            _base_warehouse_params(
                q_cool_max_kw=5.0,  # far below heat gains
                q_infiltration_kw=250.0,
            )
        )
        assert res_under["baseline"]["haccp_violation_steps"] > 0
        assert (
            res_under["flexible"]["haccp_violation_steps"]
            <= res_under["baseline"]["haccp_violation_steps"]
        )
        assert (
            res_under["flexible"]["total_cost_eur"]
            <= res_under["baseline"]["total_cost_eur"] + 1e-9
        )

        res_cold_amb = calculate_cold_chain_refrigeration_dr(
            _base_warehouse_params(
                t_ambient_c=[-45.0] * 24,  # colder than t_air_min=-26 -> cooling off
                q_infiltration_kw=0.0,
                defrost_heat_kw=0.0,
                ua_wall_kw_per_k=40.0,
            )
        )
        assert res_cold_amb["baseline"]["haccp_violation_steps"] > 0
        assert res_cold_amb["baseline"]["seasonal_cop"] == 0.0
        assert (
            res_cold_amb["flexible"]["haccp_violation_steps"]
            <= res_cold_amb["baseline"]["haccp_violation_steps"]
        )

        # 5. Pathological export_price > 0 > import_price tariff
        res_path = calculate_cold_chain_refrigeration_dr(
            _base_warehouse_params(
                import_price_eur_per_kwh=[-0.02] * 6 + [0.25] * 18,
                export_price_eur_per_kwh=0.15,
                pv_kw=200.0,
            )
        )
        assert res_path["kpis"]["cost_dominance_verified"] is True
        assert res_path["kpis"]["terminal_state_verified"] is True

        # 6. Determinism check
        p = _base_warehouse_params(peak_demand_charge_eur_per_kw=6.0)
        assert calculate_cold_chain_refrigeration_dr(
            p
        ) == calculate_cold_chain_refrigeration_dr(p)


# ---------------------------------------------------------------------------
# 4. >= 220 Randomized Dominance, HACCP & Exact Conservation Fuzz Trials
# ---------------------------------------------------------------------------
def test_randomized_dominance_haccp_and_conservation_fuzz_220_trials() -> None:
    rng = random.Random(20260234)
    trials = 220

    for trial in range(trials):
        n = rng.choice([1, 4, 12, 24, 48, 72, 96])
        step_hours = rng.choice([0.25, 0.5, 1.0])
        refrigerant = rng.choice(["co2_r744", "ammonia_r717"])
        is_frozen = rng.random() < 0.6

        if is_frozen:
            t_p_min = rng.uniform(-28.0, -22.0)
            t_p_max = t_p_min + rng.uniform(3.0, 8.0)
        else:
            t_p_min = rng.uniform(0.0, 2.0)
            t_p_max = t_p_min + rng.uniform(2.5, 6.0)

        air_pad_lo = rng.uniform(0.0, 2.5)
        air_pad_hi = rng.uniform(0.0, 2.5)
        t_a_min = t_p_min - air_pad_lo
        t_a_max = t_p_max + air_pad_hi
        t_sp = rng.uniform(t_p_min + 0.1 * (t_p_max - t_p_min), t_p_max)
        t_a_init = rng.uniform(t_a_min, t_a_max)
        t_p_init = rng.uniform(t_p_min, t_p_max)

        c_air = rng.uniform(5.0, 120.0)
        c_prod = rng.uniform(50.0, 2000.0)
        ua_wall = 0.0 if rng.random() < 0.05 else rng.uniform(0.5, 12.0)
        ua_ap = 0.0 if rng.random() < 0.05 else rng.uniform(10.0, 300.0)

        # Ambient with occasional extreme R744 heatwaves (> 31 C)
        t_base_amb = rng.uniform(5.0, 34.0)
        t_amp = rng.uniform(0.0, 14.0)
        t_amb = [
            t_base_amb + t_amp * math.sin(2.0 * math.pi * (i * step_hours) / 24.0)
            for i in range(n)
        ]

        # Electricity prices including occasional negative EPEX hours & spikes
        allow_neg = rng.random() < 0.45
        imp_price = [rng.uniform(-0.15 if allow_neg else 0.02, 0.45) for _ in range(n)]

        # Door infiltration spikes & scheduled defrosts
        q_inf = [
            rng.uniform(0.0, 80.0)
            + (rng.uniform(80.0, 200.0) if rng.random() < 0.1 else 0.0)
            for _ in range(n)
        ]
        q_def = [
            rng.uniform(15.0, 70.0) if (i % 12 == 5 and rng.random() < 0.6) else 0.0
            for i in range(n)
        ]
        aux_elec = rng.uniform(0.0, 25.0)
        has_pv = rng.random() < 0.65
        pv_peak = rng.uniform(20.0, 250.0) if has_pv else 0.0
        pv = [
            pv_peak * max(0.0, math.sin(math.pi * ((i * step_hours) % 24.0) / 16.0))
            for i in range(n)
        ]

        allow_export = rng.choice([True, False])
        exp_price = rng.uniform(-0.05, 0.12)
        max_export = None if rng.random() < 0.5 else rng.uniform(0.0, 100.0)
        peak_charge = 0.0 if rng.random() < 0.45 else rng.uniform(0.5, 18.0)

        # Size chiller generously most of the time, occasionally tight
        max_gain = max(
            ua_wall * max(0.0, ta - t_a_min) + qi + qd
            for ta, qi, qd in zip(t_amb, q_inf, q_def, strict=True)
        )
        q_cool_max = max(25.0, max_gain * rng.uniform(1.3, 3.5))

        res = calculate_cold_chain_refrigeration_dr(
            {
                "refrigerant": refrigerant,
                "step_hours": step_hours,
                "t_ambient_c": t_amb,
                "import_price_eur_per_kwh": imp_price,
                "q_infiltration_kw": q_inf,
                "defrost_heat_kw": q_def,
                "aux_elec_kw": aux_elec,
                "pv_kw": pv,
                "export_price_eur_per_kwh": exp_price,
                "allow_grid_export": allow_export,
                "max_grid_export_kw": max_export,
                "peak_demand_charge_eur_per_kw": peak_charge,
                "c_air_kwh_per_k": c_air,
                "c_product_kwh_per_k": c_prod,
                "ua_wall_kw_per_k": ua_wall,
                "ua_air_product_kw_per_k": ua_ap,
                "q_cool_max_kw": q_cool_max,
                "t_product_min_c": t_p_min,
                "t_product_max_c": t_p_max,
                "t_air_min_c": t_a_min,
                "t_air_max_c": t_a_max,
                "t_setpoint_c": t_sp,
                "t_air_init_c": t_a_init,
                "t_product_init_c": t_p_init,
                "include_timeseries": False,
            }
        )

        base = res["baseline"]
        flex = res["flexible"]
        kpis = res["kpis"]

        cost_scale = max(1.0, abs(base["total_cost_eur"]), abs(flex["total_cost_eur"]))
        assert flex["total_cost_eur"] <= base["total_cost_eur"] + _tol(cost_scale), (
            f"Trial {trial}: flexible cost exceeded baseline"
        )
        assert flex["haccp_violation_steps"] <= base["haccp_violation_steps"], (
            f"Trial {trial}: extra HACCP violations"
        )
        assert flex["terminal_product_temp_c"] <= base[
            "terminal_product_temp_c"
        ] + _tol(max(1.0, abs(base["terminal_product_temp_c"])))
        assert flex["terminal_stored_cold_kwh_th"] >= base[
            "terminal_stored_cold_kwh_th"
        ] - _tol(max(1.0, abs(base["terminal_stored_cold_kwh_th"]), c_air + c_prod))
        assert kpis["cost_dominance_verified"] is True
        assert kpis["terminal_state_verified"] is True

        for branch in (base, flex):
            th_scale = max(
                1.0,
                branch["total_cooling_kwh_th"],
                abs(branch["total_wall_heat_gain_kwh_th"]),
                branch["total_infiltration_kwh_th"],
                branch["total_defrost_elec_kwh"],
            )
            assert branch["max_thermal_balance_residual_kwh"] <= _tol(th_scale)
            assert abs(branch["cumulative_thermal_balance_residual_kwh"]) <= _tol(
                th_scale
            )
            el_scale = max(
                1.0,
                branch["total_elec_kwh"],
                branch["total_pv_kwh"],
                branch["total_grid_import_kwh"],
            )
            assert branch["max_electrical_balance_residual_kw"] <= _tol(
                max(1.0, q_cool_max, pv_peak)
            )
            assert abs(branch["cumulative_electrical_balance_residual_kwh"]) <= _tol(
                el_scale
            )


# ---------------------------------------------------------------------------
# 5. Full-Year 8,760h & 35,040-step (20 MW_th Hub) Zero-Drift Runs
# ---------------------------------------------------------------------------
class TestFullYearZeroDrift:
    def test_8760h_annual_zero_drift_and_savings(self) -> None:
        n = 8760
        t_amb = [
            12.0
            + 13.0 * math.sin(2.0 * math.pi * (h - 2000) / 8760.0)
            + 6.0 * math.sin(2.0 * math.pi * (h % 24 - 8) / 24.0)
            for h in range(n)
        ]
        imp_price = [
            -0.03
            if (h % 168 in (132, 133, 134, 156, 157))
            else 0.14 + 0.12 * math.sin(2.0 * math.pi * (h % 24 - 11) / 24.0)
            for h in range(n)
        ]
        pv = [
            300.0 * max(0.0, math.sin(math.pi * ((h % 24) - 6) / 12.0))
            for h in range(n)
        ]
        q_inf = [80.0 if 6 <= (h % 24) <= 18 else 30.0 for h in range(n)]
        q_def = [45.0 if (h % 24) in (4, 16) else 0.0 for h in range(n)]

        res = calculate_cold_chain_refrigeration_dr(
            {
                "refrigerant": "co2_r744",
                "step_hours": 1.0,
                "t_ambient_c": t_amb,
                "import_price_eur_per_kwh": imp_price,
                "q_infiltration_kw": q_inf,
                "defrost_heat_kw": q_def,
                "aux_elec_kw": 20.0,
                "pv_kw": pv,
                "peak_demand_charge_eur_per_kw": 10.0,
                "c_air_kwh_per_k": 80.0,
                "c_product_kwh_per_k": 1500.0,
                "ua_wall_kw_per_k": 6.0,
                "ua_air_product_kw_per_k": 220.0,
                "q_cool_max_kw": 1200.0,
                "t_product_min_c": -24.0,
                "t_product_max_c": -18.0,
                "t_setpoint_c": -18.5,
                "include_timeseries": False,
            }
        )

        assert res["step_count"] == 8760
        assert res["horizon_hours"] == 8760.0
        for branch in (res["baseline"], res["flexible"]):
            assert branch["haccp_compliance_pct"] == 100.0
            th_scale = max(1.0, branch["total_cooling_kwh_th"])
            el_scale = max(1.0, branch["total_elec_kwh"], branch["total_pv_kwh"])
            assert abs(branch["cumulative_thermal_balance_residual_kwh"]) <= _tol(
                th_scale
            )
            assert abs(branch["cumulative_electrical_balance_residual_kwh"]) <= _tol(
                el_scale
            )
        assert res["kpis"]["cost_savings_eur"] > 0.0
        assert res["kpis"]["cost_dominance_verified"] is True
        assert res["kpis"]["terminal_state_verified"] is True

    def test_35040_step_20mw_cold_chain_logistics_hub_zero_drift(self) -> None:
        n = 35040  # 1 full year at 15-minute MTU
        dt = 0.25
        t_amb = [
            14.0
            + 14.0 * math.sin(2.0 * math.pi * (i * dt - 2100.0) / 8760.0)
            + 7.0 * math.sin(2.0 * math.pi * ((i * dt) % 24.0 - 8.0) / 24.0)
            for i in range(n)
        ]
        imp_price = [
            -0.05
            if (int(i * dt) % 168 in (133, 134, 157))
            else 0.16 + 0.14 * math.sin(2.0 * math.pi * ((i * dt) % 24.0 - 11.0) / 24.0)
            for i in range(n)
        ]
        q_inf = [
            2800.0 if 6.0 <= ((i * dt) % 24.0) <= 18.0 else 900.0 for i in range(n)
        ]
        q_def = [1200.0 if (i % 48 == 16) else 0.0 for i in range(n)]
        pv = [
            4500.0 * max(0.0, math.sin(math.pi * (((i * dt) % 24.0) - 6.0) / 12.0))
            for i in range(n)
        ]

        res = calculate_cold_chain_refrigeration_dr(
            {
                "refrigerant": "co2_r744",
                "step_hours": dt,
                "t_ambient_c": t_amb,
                "import_price_eur_per_kwh": imp_price,
                "q_infiltration_kw": q_inf,
                "defrost_heat_kw": q_def,
                "aux_elec_kw": 350.0,
                "pv_kw": pv,
                "peak_demand_charge_eur_per_kw": 8.0,
                "c_air_kwh_per_k": 500.0,
                "c_product_kwh_per_k": 25000.0,
                "ua_wall_kw_per_k": 110.0,
                "ua_air_product_kw_per_k": 3800.0,
                "q_cool_max_kw": 20000.0,  # 20 MW_th logistics hub
                "t_product_min_c": -24.0,
                "t_product_max_c": -18.0,
                "t_air_min_c": -26.0,
                "t_air_max_c": -16.0,
                "t_setpoint_c": -18.5,
                "include_timeseries": False,
            }
        )

        assert res["step_count"] == 35040
        assert res["horizon_hours"] == pytest.approx(8760.0)
        assert res["thermal_battery_capacity_kwh_th"] == pytest.approx(25500.0 * 6.0)

        for branch in (res["baseline"], res["flexible"]):
            assert branch["haccp_compliance_pct"] == 100.0
            th_scale = max(1.0, branch["total_cooling_kwh_th"])
            el_scale = max(1.0, branch["total_elec_kwh"], branch["total_pv_kwh"])
            assert branch["max_thermal_balance_residual_kwh"] <= _tol(th_scale)
            assert abs(branch["cumulative_thermal_balance_residual_kwh"]) <= _tol(
                th_scale
            )
            assert branch["max_electrical_balance_residual_kw"] <= _tol(20000.0)
            assert abs(branch["cumulative_electrical_balance_residual_kwh"]) <= _tol(
                el_scale
            )

        assert res["kpis"]["cost_savings_eur"] > 0.0
        assert res["kpis"]["cost_dominance_verified"] is True
        assert res["kpis"]["terminal_state_verified"] is True


# ---------------------------------------------------------------------------
# 5b. Control-Physics Regression Tests (Reachability, Over-Cooling & Stiffness)
# ---------------------------------------------------------------------------
class TestControlPhysicsRegressions:
    @pytest.mark.parametrize("dt", [0.25, 0.5, 1.0])
    def test_24h_50kw_r744_exact_terminal_reachability_across_step_sizes(
        self, dt: float
    ) -> None:
        n = int(round(24.0 / dt))
        t_amb = [12.0 if (i * dt < 8.0 or i * dt >= 20.0) else 32.0 for i in range(n)]
        imp = [
            0.05 if i * dt < 8.0 else (0.35 if i * dt < 20.0 else 0.12)
            for i in range(n)
        ]
        q_inf = [4.0 if (i * dt < 8.0 or i * dt >= 20.0) else 12.0 for i in range(n)]

        res = calculate_cold_chain_refrigeration_dr(
            {
                "refrigerant": "co2_r744",
                "step_hours": dt,
                "t_ambient_c": t_amb,
                "import_price_eur_per_kwh": imp,
                "q_infiltration_kw": q_inf,
                "aux_elec_kw": 1.5,
                "pv_kw": 0.0,
                "c_air_kwh_per_k": 4.0,
                "c_product_kwh_per_k": 60.0,
                "ua_wall_kw_per_k": 0.25,
                "ua_air_product_kw_per_k": 10.0,
                "q_cool_max_kw": 50.0,
                "t_product_min_c": -24.0,
                "t_product_max_c": -18.0,
                "t_air_min_c": -26.0,
                "t_air_max_c": -16.0,
                "t_setpoint_c": -18.5,
                "include_timeseries": True,
            }
        )
        flex = res["flexible"]
        kpis = res["kpis"]
        assert flex["selected_strategy"] != "baseline_fallback"
        assert flex["haccp_violation_steps"] == 0
        assert flex["haccp_compliance_pct"] == 100.0
        assert kpis["cost_savings_pct"] > 40.0
        assert kpis["terminal_state_verified"] is True
        assert kpis["cost_dominance_verified"] is True
        for ta, tp in zip(
            flex["timeseries"]["t_air_c"],
            flex["timeseries"]["t_product_c"],
            strict=True,
        ):
            assert -26.0 - 1e-9 <= ta <= -16.0 + 1e-9
            assert -24.0 - 1e-9 <= tp <= -18.0 + 1e-9

    def test_35040_step_50kw_r744_sub_product_air_band_no_overcool_trap(self) -> None:
        n = 35040
        dt = 0.25
        t_amb = [
            14.0
            + 14.0 * math.sin(2.0 * math.pi * (i * dt - 2100.0) / 8760.0)
            + 7.0 * math.sin(2.0 * math.pi * ((i * dt) % 24.0 - 8.0) / 24.0)
            for i in range(n)
        ]
        imp = [
            -0.05
            if (int(i * dt) % 168 in (133, 134, 157))
            else 0.16 + 0.14 * math.sin(2.0 * math.pi * ((i * dt) % 24.0 - 11.0) / 24.0)
            for i in range(n)
        ]
        q_inf = [12.0 if 6.0 <= ((i * dt) % 24.0) <= 18.0 else 3.6 for i in range(n)]
        q_def = [6.0 if (i % 48 == 16) else 0.0 for i in range(n)]
        pv = [
            15.0 * max(0.0, math.sin(math.pi * (((i * dt) % 24.0) - 6.0) / 12.0))
            for i in range(n)
        ]

        res = calculate_cold_chain_refrigeration_dr(
            {
                "refrigerant": "co2_r744",
                "step_hours": dt,
                "t_ambient_c": t_amb,
                "import_price_eur_per_kwh": imp,
                "q_infiltration_kw": q_inf,
                "defrost_heat_kw": q_def,
                "aux_elec_kw": 1.5,
                "pv_kw": pv,
                "peak_demand_charge_eur_per_kw": 8.0,
                "c_air_kwh_per_k": 4.0,
                "c_product_kwh_per_k": 60.0,
                "ua_wall_kw_per_k": 0.25,
                "ua_air_product_kw_per_k": 10.0,
                "q_cool_max_kw": 50.0,
                "t_product_min_c": -24.0,
                "t_product_max_c": -18.0,
                "t_air_min_c": -26.0,
                "t_air_max_c": -16.0,
                "t_setpoint_c": -18.5,
                "include_timeseries": False,
            }
        )
        flex = res["flexible"]
        kpis = res["kpis"]
        assert flex["selected_strategy"] != "baseline_fallback"
        assert flex["haccp_violation_steps"] == 0
        assert kpis["cost_savings_pct"] > 30.0
        assert kpis["terminal_state_verified"] is True
        assert kpis["cost_dominance_verified"] is True
        th_scale = max(1.0, flex["total_cooling_kwh_th"])
        assert abs(flex["cumulative_thermal_balance_residual_kwh"]) <= _tol(th_scale)

    def test_extreme_air_product_coupling_stiffness_no_zero_division(self) -> None:
        # ua_ap / (c_prod / dt) = 1e19 / 60 > 1e16 — must not divide by zero
        res = calculate_cold_chain_refrigeration_dr(
            {
                "refrigerant": "co2_r744",
                "step_hours": 1.0,
                "t_ambient_c": [15.0] * 12 + [35.0] * 12,
                "import_price_eur_per_kwh": [0.05] * 12 + [0.35] * 12,
                "q_infiltration_kw": 5.0,
                "c_air_kwh_per_k": 4.0,
                "c_product_kwh_per_k": 60.0,
                "ua_wall_kw_per_k": 0.25,
                "ua_air_product_kw_per_k": 1e19,
                "q_cool_max_kw": 50.0,
                "t_product_min_c": -24.0,
                "t_product_max_c": -18.0,
                "t_air_min_c": -26.0,
                "t_air_max_c": -16.0,
                "t_setpoint_c": -18.5,
                "include_timeseries": False,
            }
        )
        flex = res["flexible"]
        assert flex["selected_strategy"] != "baseline_fallback"
        assert flex["haccp_violation_steps"] == 0
        assert res["kpis"]["cost_savings_pct"] > 40.0
        assert res["kpis"]["terminal_state_verified"] is True
        assert abs(flex["cumulative_thermal_balance_residual_kwh"]) <= _tol(
            max(1.0, flex["total_cooling_kwh_th"])
        )

    @pytest.mark.parametrize("ua_ap", [1e14, 1e18, 1e25])
    def test_step_two_node_cancellation_free_stiff_distinct_initial_temps(
        self, ua_ap: float
    ) -> None:
        out = step_two_node_thermal(
            t_air_c=-19.0,
            t_product_c=-18.5,
            t_ambient_c=30.0,
            q_cool_kw=15.0,
            q_infiltration_kw=10.0,
            q_defrost_kw=2.0,
            c_air_kwh_per_k=4.0,
            c_product_kwh_per_k=60.0,
            ua_wall_kw_per_k=0.25,
            ua_air_product_kw_per_k=ua_ap,
            step_hours=0.5,
        )
        # In the infinitely stiff limit, air and product equilibrate cleanly to the
        # lumped-mass temperature and preserve exact thermal conservation.
        assert abs(out["t_air_next_c"] - out["t_product_next_c"]) <= 1e-10
        assert abs(out["thermal_balance_residual_kwh"]) <= 1e-11
        expected_q_ap = (60.0 / 0.5) * (out["t_product_next_c"] - (-18.5))
        assert out["q_air_to_product_kw"] == pytest.approx(expected_q_ap, abs=1e-12)
        assert math.isfinite(out["q_air_to_product_kw"])
        assert out["q_air_to_product_kw"] != 0.0

    @pytest.mark.parametrize("ua_ap", [1e14, 1e18, 1e25])
    def test_dr_engine_cancellation_free_stiff_distinct_initial_temps_48_steps(
        self, ua_ap: float
    ) -> None:
        n = 48
        dt = 0.5
        t_amb = [12.0 if ((i * dt) % 24.0) < 8.0 else 32.0 for i in range(n)]
        imp = [
            0.05
            if ((i * dt) % 24.0) < 8.0
            else (0.35 if ((i * dt) % 24.0) < 20.0 else 0.12)
            for i in range(n)
        ]
        q_inf = [4.0 if ((i * dt) % 24.0) < 8.0 else 12.0 for i in range(n)]

        res = calculate_cold_chain_refrigeration_dr(
            {
                "refrigerant": "co2_r744",
                "step_hours": dt,
                "t_ambient_c": t_amb,
                "import_price_eur_per_kwh": imp,
                "q_infiltration_kw": q_inf,
                "aux_elec_kw": 1.5,
                "c_air_kwh_per_k": 4.0,
                "c_product_kwh_per_k": 60.0,
                "ua_wall_kw_per_k": 0.25,
                "ua_air_product_kw_per_k": ua_ap,
                "q_cool_max_kw": 50.0,
                "t_product_min_c": -24.0,
                "t_product_max_c": -18.0,
                "t_air_min_c": -26.0,
                "t_air_max_c": -16.0,
                "t_setpoint_c": -18.5,
                "t_air_init_c": -19.0,
                "t_product_init_c": -18.5,
                "include_timeseries": False,
            }
        )
        base = res["baseline"]
        flex = res["flexible"]
        assert flex["selected_strategy"] != "baseline_fallback"
        assert flex["haccp_violation_steps"] == 0
        assert res["kpis"]["cost_savings_pct"] > 40.0
        assert res["kpis"]["terminal_state_verified"] is True
        assert res["kpis"]["cost_dominance_verified"] is True
        for branch in (base, flex):
            th_scale = max(1.0, branch["total_cooling_kwh_th"])
            assert branch["max_thermal_balance_residual_kwh"] <= _tol(th_scale)
            assert abs(branch["cumulative_thermal_balance_residual_kwh"]) <= _tol(
                th_scale
            )

    def test_five_x_price_spread_sweep_sub_product_air_band_zero_fallbacks(
        self,
    ) -> None:
        rng = random.Random(20260999)
        for trial in range(50):
            dt_k = rng.choice([0.25, 0.5, 1.0])
            n_k = int(round(rng.choice([24, 48, 72]) / dt_k))
            t_amb_k = [
                rng.uniform(10.0, 20.0)
                if (i * dt_k) % 24 < 8 or (i * dt_k) % 24 >= 20
                else rng.uniform(28.0, 38.0)
                for i in range(n_k)
            ]
            imp_k = [
                0.05
                if (i * dt_k) % 24 < 8
                else (0.30 if (i * dt_k) % 24 < 20 else 0.12)
                for i in range(n_k)
            ]
            c_air_k = rng.uniform(2.0, 20.0)
            c_prod_k = rng.uniform(40.0, 300.0)
            ua_w_k = rng.uniform(0.1, 2.0)
            ua_ap_k = rng.uniform(5.0, 60.0)
            q_inf_k = rng.uniform(2.0, 15.0)
            q_max_k = max(35.0, (ua_w_k * 65.0 + q_inf_k) * rng.uniform(2.0, 4.0))
            res = calculate_cold_chain_refrigeration_dr(
                {
                    "refrigerant": rng.choice(["co2_r744", "ammonia_r717"]),
                    "step_hours": dt_k,
                    "t_ambient_c": t_amb_k,
                    "import_price_eur_per_kwh": imp_k,
                    "q_infiltration_kw": q_inf_k,
                    "c_air_kwh_per_k": c_air_k,
                    "c_product_kwh_per_k": c_prod_k,
                    "ua_wall_kw_per_k": ua_w_k,
                    "ua_air_product_kw_per_k": ua_ap_k,
                    "q_cool_max_kw": q_max_k,
                    "t_product_min_c": -24.0,
                    "t_product_max_c": -18.0,
                    "t_air_min_c": -26.0,
                    "t_air_max_c": -16.0,
                    "t_setpoint_c": -18.5,
                    "include_timeseries": False,
                }
            )
            assert res["flexible"]["selected_strategy"] != "baseline_fallback", (
                f"Trial {trial} collapsed to baseline_fallback"
            )
            assert res["flexible"]["haccp_violation_steps"] == 0
            assert res["kpis"]["cost_savings_pct"] > 5.0
            assert res["kpis"]["terminal_state_verified"] is True

    def test_asymmetric_air_ceiling_no_backward_envelope_shadowing_or_holes(
        self,
    ) -> None:
        """Exact 2D viability frontier prevents blind-spot holes when t_air_max > t_prod_max."""
        n, dt = 192, 0.25
        res = calculate_cold_chain_refrigeration_dr(
            {
                "refrigerant": "co2_r744",
                "step_hours": dt,
                "t_ambient_c": [
                    10.0 if ((i * dt) % 24.0) < 8.0 else 34.0 for i in range(n)
                ],
                "import_price_eur_per_kwh": [
                    0.04
                    if ((i * dt) % 24.0) < 8.0
                    else (0.35 if ((i * dt) % 24.0) < 20.0 else 0.12)
                    for i in range(n)
                ],
                "q_infiltration_kw": [
                    6.0 if ((i * dt) % 24.0) < 8.0 else 15.0 for i in range(n)
                ],
                "aux_elec_kw": 1.0,
                "c_air_kwh_per_k": 5.0,
                "c_product_kwh_per_k": 60.0,
                "ua_wall_kw_per_k": 0.35,
                "ua_air_product_kw_per_k": 15.0,
                "q_cool_max_kw": 50.0,
                "t_product_min_c": -24.0,
                "t_product_max_c": -18.0,
                "t_air_min_c": -26.0,
                "t_air_max_c": -15.0,
                "t_setpoint_c": -18.5,
                "t_air_init_c": -18.5,
                "t_product_init_c": -18.5,
                "include_timeseries": False,
            }
        )
        assert res["baseline"]["haccp_violation_steps"] == 0
        assert res["flexible"]["selected_strategy"] != "baseline_fallback"
        assert res["flexible"]["haccp_violation_steps"] == 0
        assert res["kpis"]["cost_savings_pct"] > 55.0
        assert res["kpis"]["terminal_state_verified"] is True
        assert res["flexible"]["max_thermal_balance_residual_kwh"] <= 1e-10
        assert res["flexible"]["max_electrical_balance_residual_kw"] <= 1e-10

    def test_multi_step_upper_viability_frontier_sweep_zero_fallbacks(self) -> None:
        """Asymmetric air/product bounds with defrost and peak tariffs never collapse."""
        rng = random.Random(20261004)
        base_feasible = 0
        for trial in range(50):
            dt = rng.choice([0.25, 0.5, 1.0])
            n = int(round(48.0 / dt))
            t_air_max = rng.uniform(-17.0, -12.0)
            t_air_min = rng.uniform(-28.0, -24.0)
            q_def = [0.0] * n
            if trial % 3 == 0:
                for i in range(n):
                    hr = (i * dt) % 24.0
                    if 13.0 <= hr < 13.5 or 1.0 <= hr < 1.5:
                        q_def[i] = rng.uniform(4.0, 12.0)
            res = calculate_cold_chain_refrigeration_dr(
                {
                    "refrigerant": rng.choice(["co2_r744", "ammonia_r717"]),
                    "step_hours": dt,
                    "t_ambient_c": [
                        10.0 if ((i * dt) % 24.0) < 8.0 else 34.0 for i in range(n)
                    ],
                    "import_price_eur_per_kwh": [
                        0.04
                        if ((i * dt) % 24.0) < 8.0
                        else (0.35 if ((i * dt) % 24.0) < 20.0 else 0.12)
                        for i in range(n)
                    ],
                    "q_infiltration_kw": [
                        6.0 if ((i * dt) % 24.0) < 8.0 else 15.0 for i in range(n)
                    ],
                    "q_defrost_kw": q_def,
                    "aux_elec_kw": 1.0,
                    "peak_demand_charge_eur_per_kw": rng.choice([0.0, 0.0, 4.0]),
                    "c_air_kwh_per_k": rng.uniform(2.0, 10.0),
                    "c_product_kwh_per_k": rng.uniform(30.0, 100.0),
                    "ua_wall_kw_per_k": rng.uniform(0.2, 0.6),
                    "ua_air_product_kw_per_k": rng.uniform(5.0, 30.0),
                    "q_cool_max_kw": rng.uniform(35.0, 70.0),
                    "t_product_min_c": -24.0,
                    "t_product_max_c": -18.0,
                    "t_air_min_c": t_air_min,
                    "t_air_max_c": t_air_max,
                    "t_setpoint_c": -18.5,
                    "t_air_init_c": -18.5,
                    "t_product_init_c": -18.5,
                    "include_timeseries": False,
                }
            )
            if res["baseline"]["haccp_violation_steps"] == 0:
                base_feasible += 1
                assert res["flexible"]["selected_strategy"] != "baseline_fallback", (
                    f"Baseline-feasible trial {trial} collapsed to baseline_fallback"
                )
                assert res["flexible"]["haccp_violation_steps"] == 0
                assert res["kpis"]["cost_savings_pct"] > 15.0
                assert res["kpis"]["terminal_state_verified"] is True
        assert base_feasible >= 40

    def test_backward_viability_frontier_handles_decoupled_and_infeasible_edges(
        self,
    ) -> None:
        """Decoupled ua_ap=0 and under-sized infeasible q_cool_max remain finite and clean."""
        n, dt = 96, 0.25
        base = {
            "refrigerant": "co2_r744",
            "step_hours": dt,
            "t_ambient_c": [
                10.0 if ((i * dt) % 24.0) < 8.0 else 34.0 for i in range(n)
            ],
            "import_price_eur_per_kwh": [
                0.04 if ((i * dt) % 24.0) < 8.0 else 0.35 for i in range(n)
            ],
            "q_infiltration_kw": [
                6.0 if ((i * dt) % 24.0) < 8.0 else 15.0 for i in range(n)
            ],
            "aux_elec_kw": 1.0,
            "c_air_kwh_per_k": 5.0,
            "c_product_kwh_per_k": 60.0,
            "ua_wall_kw_per_k": 0.35,
            "ua_air_product_kw_per_k": 0.0,
            "q_cool_max_kw": 50.0,
            "t_product_min_c": -24.0,
            "t_product_max_c": -18.0,
            "t_air_min_c": -26.0,
            "t_air_max_c": -15.0,
            "t_setpoint_c": -18.5,
            "t_air_init_c": -18.5,
            "t_product_init_c": -18.5,
            "include_timeseries": False,
        }
        res_dec = calculate_cold_chain_refrigeration_dr(base)
        assert res_dec["flexible"]["haccp_violation_steps"] == 0
        assert res_dec["flexible"]["selected_strategy"] != "baseline_fallback"

        # Severe heatwave with undersized cooling triggers infeasible frontier collapse
        infeas = dict(base)
        infeas["ua_air_product_kw_per_k"] = 15.0
        infeas["q_cool_max_kw"] = 10.0
        infeas["q_infiltration_kw"] = [25.0] * n
        res_inf = calculate_cold_chain_refrigeration_dr(infeas)
        assert math.isfinite(res_inf["flexible"]["total_cost_eur"])
        assert (
            res_inf["flexible"]["haccp_violation_steps"]
            <= res_inf["baseline"]["haccp_violation_steps"]
        )


# ---------------------------------------------------------------------------
# 6. Strict Validation & Structural Code-Quality Guards
# ---------------------------------------------------------------------------
class TestStrictValidationAndPurity:
    @pytest.mark.parametrize(
        "kwargs",
        [
            {"refrigerant": "r134a", "t_air_ref_c": -20.0, "t_ambient_c": 20.0},
            {"refrigerant": "co2_r744", "t_air_ref_c": True, "t_ambient_c": 20.0},
            {"refrigerant": "co2_r744", "t_air_ref_c": math.nan, "t_ambient_c": 20.0},
            {"refrigerant": "co2_r744", "t_air_ref_c": -20.0, "t_ambient_c": math.inf},
            {
                "refrigerant": "co2_r744",
                "t_air_ref_c": -20.0,
                "t_ambient_c": 20.0,
                "dt_evap_k": -1.0,
            },
            {
                "refrigerant": "co2_r744",
                "t_air_ref_c": -20.0,
                "t_ambient_c": 20.0,
                "dt_cond_k": -1.0,
            },
            {
                "refrigerant": "co2_r744",
                "t_air_ref_c": -20.0,
                "t_ambient_c": 20.0,
                "eta_carnot": 0.0,
            },
            {
                "refrigerant": "co2_r744",
                "t_air_ref_c": -20.0,
                "t_ambient_c": 20.0,
                "eta_carnot": 1.1,
            },
            {
                "refrigerant": "co2_r744",
                "t_air_ref_c": -20.0,
                "t_ambient_c": 20.0,
                "cop_min": 0.0,
            },
            {
                "refrigerant": "co2_r744",
                "t_air_ref_c": -20.0,
                "t_ambient_c": 20.0,
                "cop_min": 5.0,
                "cop_max": 4.0,
            },
            {
                "refrigerant": "co2_r744",
                "t_air_ref_c": -20.0,
                "t_ambient_c": 20.0,
                "co2_transition_c": 31.0,
                "co2_critical_c": 31.0,
            },
            {
                "refrigerant": "co2_r744",
                "t_air_ref_c": -20.0,
                "t_ambient_c": 20.0,
                "co2_transition_slope_per_k": -0.01,
            },
            {
                "refrigerant": "co2_r744",
                "t_air_ref_c": -20.0,
                "t_ambient_c": 20.0,
                "co2_transition_slope_per_k": 0.04,
                "co2_transcritical_slope_per_k": 0.02,
            },
            {
                "refrigerant": "co2_r744",
                "t_air_ref_c": -270.0,
                "t_ambient_c": 20.0,
                "dt_evap_k": 10.0,
            },
            {
                "refrigerant": "co2_r744",
                "t_air_ref_c": -20.0,
                "t_ambient_c": -280.0,
                "dt_cond_k": 0.0,
            },
        ],
    )
    def test_cop_validation_rejects_invalid(self, kwargs: dict[str, Any]) -> None:
        with pytest.raises(ValueError):
            calculate_refrigeration_cop(**kwargs)

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("q_cool_kw", -1.0),
            ("q_infiltration_kw", -1.0),
            ("q_defrost_kw", -1.0),
            ("c_air_kwh_per_k", 0.0),
            ("c_product_kwh_per_k", -5.0),
            ("ua_wall_kw_per_k", -0.1),
            ("ua_air_product_kw_per_k", -0.1),
            ("step_hours", 0.0),
            ("t_air_c", math.nan),
        ],
    )
    def test_step_two_node_validation_rejects_invalid(
        self, field: str, value: float
    ) -> None:
        base_kw: dict[str, float] = {
            "t_air_c": -20.0,
            "t_product_c": -20.0,
            "t_ambient_c": 25.0,
            "q_cool_kw": 50.0,
            "q_infiltration_kw": 10.0,
            "q_defrost_kw": 5.0,
            "c_air_kwh_per_k": 20.0,
            "c_product_kwh_per_k": 200.0,
            "ua_wall_kw_per_k": 2.0,
            "ua_air_product_kw_per_k": 40.0,
            "step_hours": 1.0,
        }
        base_kw[field] = value
        with pytest.raises(ValueError):
            step_two_node_thermal(**base_kw)

    def test_main_entry_rejects_non_mapping_and_missing_keys(self) -> None:
        with pytest.raises(ValueError, match="mapping"):
            calculate_cold_chain_refrigeration_dr("not-a-dict")  # type: ignore[arg-type]

        p = _base_warehouse_params()
        del p["c_product_kwh_per_k"]
        with pytest.raises(ValueError, match="Missing required parameter"):
            calculate_cold_chain_refrigeration_dr(p)

    @pytest.mark.parametrize(
        "override",
        [
            {"t_ambient_c": []},
            {"t_ambient_c": "invalid"},
            {"t_ambient_c": [20.0, math.nan] + [20.0] * 22},
            {"import_price_eur_per_kwh": [0.1] * 12},
            {"import_price_eur_per_kwh": 0.15},
            {"q_infiltration_kw": "bad"},
            {"q_infiltration_kw": -5.0},
            {"defrost_heat_kw": [0.0] * 23 + [-1.0]},
            {"aux_elec_kw": [0.0] * 10},
            {"pv_kw": -10.0},
            {"grid_emission_factor_kg_per_kwh": -0.1},
            {"step_hours": 0.0},
            {"step_hours": False},
            {"c_air_kwh_per_k": 0.0},
            {"c_product_kwh_per_k": -10.0},
            {"ua_wall_kw_per_k": -0.5},
            {"ua_air_product_kw_per_k": -0.5},
            {"q_cool_max_kw": 0.0},
            {"t_product_min_c": -18.0, "t_product_max_c": -18.0},
            {"t_air_min_c": -15.0, "t_air_max_c": -16.0},
            {
                "t_product_min_c": -24.0,
                "t_product_max_c": -18.0,
                "t_air_min_c": -15.0,
                "t_air_max_c": -10.0,
            },
            {"t_setpoint_c": -17.0},
            {"t_air_init_c": -30.0},
            {"t_product_init_c": -17.0},
            {"refrigerant": "r404a"},
            {"peak_demand_charge_eur_per_kw": -1.0},
            {"allow_grid_export": "yes"},
            {"max_grid_export_kw": -1.0},
            {"include_timeseries": 1},
        ],
    )
    def test_main_entry_validation_edge_cases(self, override: dict[str, Any]) -> None:
        with pytest.raises(ValueError):
            calculate_cold_chain_refrigeration_dr(_base_warehouse_params(**override))

    def test_module_uses_math_fsum_and_zero_bare_sum_and_stdlib_only(self) -> None:
        module_path = (
            pathlib.Path(__file__).resolve().parents[3]
            / "app"
            / "services"
            / "calculations"
            / "cold_chain_refrigeration_dr.py"
        )
        tree = ast.parse(module_path.read_text(encoding="utf-8"))

        bare_sum_calls = [
            node.lineno
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "sum"
        ]
        assert bare_sum_calls == []

        fsum_calls = [
            node.lineno
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "fsum"
        ]
        assert len(fsum_calls) >= 10

        allowed_imports = {"__future__", "math", "collections", "dataclasses", "typing"}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] in allowed_imports
            elif isinstance(node, ast.ImportFrom) and node.module is not None:
                assert node.module.split(".")[0] in allowed_imports
