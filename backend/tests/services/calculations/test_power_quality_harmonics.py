"""Unit and property tests for IEEE 519-2022 power quality, IEEE C57.110 K-factor
derating, and reactive / Active Power Filter compensation engine."""

from __future__ import annotations

import math
import random
from typing import Any

import pytest

from app.services.calculations.power_quality_harmonics import (
    calculate_power_quality_harmonics,
    calculate_transformer_k_factor,
    ieee519_current_limits,
    ieee519_order_current_limit_pct,
    ieee519_voltage_limits,
)


# ---------------------------------------------------------------------------
# 1. IEEE 519-2022 Table 1 & Tables 2/3/4 limits
# ---------------------------------------------------------------------------
class TestIEEE519Limits:
    @pytest.mark.parametrize(
        ("v_kv", "expected_class", "expected_ihd", "expected_thd"),
        [
            (0.4, "LV_LE_1KV", 5.0, 8.0),
            (1.0, "LV_LE_1KV", 5.0, 8.0),
            (10.0, "MV_1_TO_69KV", 3.0, 5.0),
            (69.0, "MV_1_TO_69KV", 3.0, 5.0),
            (110.0, "HV_69_TO_161KV", 1.5, 2.5),
            (161.0, "HV_69_TO_161KV", 1.5, 2.5),
            (220.0, "EHV_GT_161KV", 1.0, 1.5),
        ],
    )
    def test_voltage_limits_all_classes(
        self,
        v_kv: float,
        expected_class: str,
        expected_ihd: float,
        expected_thd: float,
    ) -> None:
        res = ieee519_voltage_limits(v_kv)
        assert res["voltage_class"] == expected_class
        assert res["ihd_limit_pct"] == pytest.approx(expected_ihd)
        assert res["thd_limit_pct"] == pytest.approx(expected_thd)

    @pytest.mark.parametrize(
        ("ratio", "expected_tier", "expected_tdd", "odd_bands"),
        [
            (10.0, "<20", 5.0, (4.0, 2.0, 1.5, 0.6, 0.3)),
            (20.0, "20-50", 8.0, (7.0, 3.5, 2.5, 1.0, 0.5)),
            (50.0, "50-100", 12.0, (10.0, 4.5, 4.0, 1.5, 0.7)),
            (100.0, "100-1000", 15.0, (12.0, 5.5, 5.0, 2.0, 1.0)),
            (1000.0, ">=1000", 20.0, (15.0, 7.0, 6.0, 2.5, 1.4)),
        ],
    )
    def test_table2_current_limits_all_tiers_and_even_rule(
        self,
        ratio: float,
        expected_tier: str,
        expected_tdd: float,
        odd_bands: tuple[float, float, float, float, float],
    ) -> None:
        lim = ieee519_current_limits(ratio, v_ll_kv=0.4)
        assert lim["table"] == "TABLE_2_LE_69KV"
        assert lim["isc_tier"] == expected_tier
        assert lim["tdd_limit_pct"] == pytest.approx(expected_tdd)
        assert lim["even_limit_factor"] == pytest.approx(0.25)

        # Odd orders across all 5 bands
        sample_odd = (5, 11, 17, 23, 35)
        for h, expected_val in zip(sample_odd, odd_bands, strict=True):
            assert ieee519_order_current_limit_pct(h, lim) == pytest.approx(
                expected_val
            )

        # Even orders are strictly 25% of their odd band limit
        sample_even = (2, 12, 18, 24, 36)
        for h, expected_odd in zip(sample_even, odd_bands, strict=True):
            assert ieee519_order_current_limit_pct(h, lim) == pytest.approx(
                0.25 * expected_odd
            )

    def test_table3_hv_is_half_table2(self) -> None:
        lv = ieee519_current_limits(35.0, v_ll_kv=10.0)
        hv = ieee519_current_limits(35.0, v_ll_kv=110.0)
        assert hv["table"] == "TABLE_3_69_TO_161KV"
        assert hv["tdd_limit_pct"] == pytest.approx(0.5 * lv["tdd_limit_pct"])
        assert ieee519_order_current_limit_pct(5, hv) == pytest.approx(
            0.5 * ieee519_order_current_limit_pct(5, lv)
        )
        assert ieee519_order_current_limit_pct(4, hv) == pytest.approx(
            0.25 * ieee519_order_current_limit_pct(5, hv)
        )

    @pytest.mark.parametrize(
        ("ratio", "expected_tier", "expected_tdd", "expected_h5"),
        [
            (15.0, "<25", 1.5, 1.0),
            (30.0, "25-50", 2.5, 2.0),
            (60.0, ">=50", 3.75, 3.0),
        ],
    )
    def test_table4_ehv_limits(
        self,
        ratio: float,
        expected_tier: str,
        expected_tdd: float,
        expected_h5: float,
    ) -> None:
        lim = ieee519_current_limits(ratio, v_ll_kv=220.0)
        assert lim["table"] == "TABLE_4_GT_161KV"
        assert lim["isc_tier"] == expected_tier
        assert lim["tdd_limit_pct"] == pytest.approx(expected_tdd)
        assert ieee519_order_current_limit_pct(5, lim) == pytest.approx(expected_h5)


# ---------------------------------------------------------------------------
# 2. Transformer K-factor & IEEE C57.110 derating
# ---------------------------------------------------------------------------
class TestTransformerKFactor:
    def test_pure_sinusoidal_load(self) -> None:
        res = calculate_transformer_k_factor(
            fundamental_current_a=200.0,
            harmonic_currents_a={},
            rated_kva=250.0,
            pec_r=0.15,
        )
        assert res["i_rms_a"] == pytest.approx(200.0)
        assert res["i_harmonic_rms_a"] == pytest.approx(0.0)
        assert res["k_factor"] == pytest.approx(1.0)
        assert res["f_hl"] == pytest.approx(1.0)
        assert res["eddy_loss_multiplier"] == pytest.approx(1.15)
        assert res["i_max_pu"] == pytest.approx(1.0)
        assert res["derated_kva"] == pytest.approx(250.0)

    def test_six_pulse_vfd_analytical_k_factor_and_derating(self) -> None:
        i1 = 100.0
        harmonics = {5: 20.0, 7: 14.0, 11: 9.0, 13: 7.0}
        pec_r = 0.15
        rated_kva = 100.0

        # Analytical calculation:
        # sum (I_h / I_1)^2 = 1 + 0.04 + 0.0196 + 0.0081 + 0.0049 = 1.0726
        # sum h^2 (I_h / I_1)^2 = 1 + 1.0 + 0.9604 + 0.9801 + 0.8281 = 4.7686
        expected_k = 4.7686 / 1.0726
        expected_i_max = math.sqrt((1.0 + pec_r) / (1.0 + expected_k * pec_r))

        res = calculate_transformer_k_factor(
            fundamental_current_a=i1,
            harmonic_currents_a=harmonics,
            rated_kva=rated_kva,
            pec_r=pec_r,
        )
        assert res["i_rms_a"] == pytest.approx(i1 * math.sqrt(1.0726))
        assert res["k_factor"] == pytest.approx(expected_k, rel=1e-12)
        assert res["f_hl"] == pytest.approx(expected_k, rel=1e-12)
        assert res["eddy_loss_multiplier"] == pytest.approx(1.0 + expected_k * pec_r)
        assert res["i_max_pu"] == pytest.approx(expected_i_max, rel=1e-12)
        assert res["derated_kva"] == pytest.approx(
            rated_kva * expected_i_max, rel=1e-12
        )

    def test_zero_fundamental_with_harmonics_and_all_zero(self) -> None:
        # Only 5th harmonic present, I_1 = 0 -> no ZeroDivisionError, K = F_HL = 25
        res = calculate_transformer_k_factor(
            fundamental_current_a=0.0,
            harmonic_currents_a={5: 10.0},
            rated_kva=None,
            pec_r=0.10,
        )
        assert res["k_factor"] == pytest.approx(25.0)
        assert res["f_hl"] == pytest.approx(25.0)
        assert res["i_max_pu"] == pytest.approx(math.sqrt(1.10 / (1.0 + 25.0 * 0.10)))
        assert res["derated_kva"] is None

        # All zero current -> K = 1.0, F_HL = 1.0, I_max_pu = 1.0
        zero_res = calculate_transformer_k_factor(
            fundamental_current_a=0.0,
            harmonic_currents_a={5: 0.0, 7: 0.0},
            rated_kva=100.0,
            pec_r=0.15,
        )
        assert zero_res["k_factor"] == pytest.approx(1.0)
        assert zero_res["f_hl"] == pytest.approx(1.0)
        assert zero_res["i_max_pu"] == pytest.approx(1.0)
        assert zero_res["derated_kva"] == pytest.approx(100.0)


# ---------------------------------------------------------------------------
# 3. Harmonic voltage impedance scaling, compliance, and p95 vs peak
# ---------------------------------------------------------------------------
class TestHarmonicsAndCompliance:
    def test_harmonic_voltage_impedance_and_i_sc_equivalence(self) -> None:
        v_ll_kv = 0.4
        s_sc_mva = 10.0
        i_sc_a = (s_sc_mva * 1000.0) / (math.sqrt(3.0) * v_ll_kv)
        x_over_r = 4.0

        base_params: dict[str, Any] = {
            "p_kw": [100.0, 100.0],
            "q_kvar": [0.0, 0.0],
            "v_ll_kv": v_ll_kv,
            "x_over_r": x_over_r,
            "harmonic_currents_a": {5: [25.0, 25.0], 7: [15.0, 15.0]},
        }
        res_mva = calculate_power_quality_harmonics(
            {**base_params, "s_sc_mva": s_sc_mva}
        )
        res_isc = calculate_power_quality_harmonics({**base_params, "i_sc_a": i_sc_a})
        res_both = calculate_power_quality_harmonics(
            {**base_params, "s_sc_mva": s_sc_mva, "i_sc_a": i_sc_a}
        )

        # Verify exact impedance & harmonic voltage equations
        v_ln_v = v_ll_kv * 1000.0 / math.sqrt(3.0)
        z_s = (v_ll_kv**2) / s_sc_mva
        r_s = z_s / math.sqrt(1.0 + x_over_r**2)
        x_s = r_s * x_over_r
        v5 = 25.0 * math.hypot(r_s, 5.0 * x_s)
        v7 = 15.0 * math.hypot(r_s, 7.0 * x_s)
        expected_thd_v = 100.0 * math.hypot(v5, v7) / v_ln_v

        assert res_mva["network"]["z_s_ohm"] == pytest.approx(z_s, rel=1e-12)
        assert res_mva["baseline"]["power_quality"]["peak_thd_v_pct"] == pytest.approx(
            expected_thd_v, rel=1e-12
        )
        assert res_mva["baseline"]["power_quality"]["ihd_v_peak_pct"][
            5
        ] == pytest.approx(100.0 * v5 / v_ln_v, rel=1e-12)
        assert res_isc["baseline"]["power_quality"]["peak_thd_v_pct"] == pytest.approx(
            expected_thd_v, rel=1e-12
        )
        assert res_both["baseline"]["power_quality"]["peak_thd_v_pct"] == pytest.approx(
            expected_thd_v, rel=1e-12
        )

    def test_p95_compliant_while_peak_violates_and_even_harmonic_detection(
        self,
    ) -> None:
        # 100 steps: 97 clean steps, 3 spike steps with high 2nd (even) harmonic
        n = 100
        i2_series = [0.2] * 97 + [12.0, 14.0, 15.0]
        res = calculate_power_quality_harmonics(
            {
                "p_kw": [100.0] * n,
                "q_kvar": [0.0] * n,
                "v_ll_kv": 0.4,
                "s_sc_mva": 5.0,  # I_sc ~ 7217 A, I_L ~ 144.3 A -> I_sc/I_L ~ 50 -> 50-100 tier
                "harmonic_currents_a": {2: i2_series},
            }
        )
        # In 50-100 tier, odd h<11 limit is 10%, so even h=2 limit is 2.5%
        assert res["limits"]["ihd_i_limits_pct"][2] == pytest.approx(2.5)
        comp = res["baseline"]["compliance"]
        # 95th percentile is well inside 0.2 A (~0.14%), while peak 15 A (~10.4%) violates 2.5%
        assert comp["current_ihd_p95_compliant"] is True
        assert comp["current_ihd_peak_compliant"] is False
        assert comp["violating_current_orders_peak"] == [2]
        assert comp["violating_current_orders_p95"] == []
        assert comp["current_ihd_violation_steps"] == 3

    def test_zero_load_and_purely_resistive_source(self) -> None:
        res = calculate_power_quality_harmonics(
            {
                "p_kw": [0.0, 0.0, 0.0],
                "q_kvar": [0.0, 0.0, 0.0],
                "v_ll_kv": 0.4,
                "s_sc_mva": 10.0,
                "x_over_r": 0.0,
                "transformer_rated_kva": 100.0,
            }
        )
        assert res["network"]["x_s_ohm"] == pytest.approx(0.0)
        assert res["network"]["isc_over_il"] is None
        pq = res["baseline"]["power_quality"]
        assert pq["peak_tdd_pct"] == pytest.approx(0.0)
        assert pq["peak_thd_v_pct"] == pytest.approx(0.0)
        assert pq["min_displacement_pf"] == pytest.approx(1.0)
        assert pq["min_true_pf"] == pytest.approx(1.0)
        assert res["baseline"]["compliance"]["ieee519_peak_compliant"] is True
        assert res["baseline"]["transformer"]["min_i_max_pu"] == pytest.approx(1.0)


# ---------------------------------------------------------------------------
# 4. DSO tan(phi) penalties, feeder losses & reactive + APF mitigation
# ---------------------------------------------------------------------------
class TestDSOTariffAndMitigation:
    def test_dso_asymmetric_tan_phi_billing_and_bidirectional_p(self) -> None:
        # Step 0: inductive P=100, Q=60 -> limit 33 -> excess ind = 27 kvar
        # Step 1: capacitive P=-100 (export), Q=-20 -> limit 10 -> excess cap = 10 kvar
        # Step 2: compliant P=100, Q=30 -> excess = 0
        res = calculate_power_quality_harmonics(
            {
                "p_kw": [100.0, -100.0, 100.0],
                "q_kvar": [60.0, -20.0, 30.0],
                "v_ll_kv": 0.4,
                "s_sc_mva": 20.0,
                "step_hours": 0.5,
                "tan_phi_inductive_limit": 0.33,
                "tan_phi_capacitive_limit": 0.10,
                "reactive_penalty_eur_per_kvarh": 0.04,
                "capacitive_penalty_eur_per_kvarh": 0.12,
                "energy_price_eur_per_kwh": [0.10, 0.20, 0.15],
            }
        )
        en = res["baseline"]["energy"]
        assert en["active_import_kwh"] == pytest.approx(100.0)
        assert en["active_export_kwh"] == pytest.approx(50.0)
        assert en["active_net_kwh"] == pytest.approx(50.0)
        assert en["reactive_excess_inductive_kvarh"] == pytest.approx(27.0 * 0.5)
        assert en["reactive_excess_capacitive_kvarh"] == pytest.approx(10.0 * 0.5)
        expected_pen = (27.0 * 0.04 + 10.0 * 0.12) * 0.5
        assert res["baseline"]["costs"]["reactive_penalty_eur"] == pytest.approx(
            expected_pen
        )
        assert res["reconciliation"][
            "baseline_energy_balance_err_kwh"
        ] == pytest.approx(0.0, abs=1e-12)

    def test_capacitor_bank_avoids_overcompensation_into_capacitive_penalty(
        self,
    ) -> None:
        # P=100, Q=35 -> ind limit 33 -> excess = 2 kvar.
        # A 50 kvar capacitor step would send Q_net = -15 kvar -> cap excess 15 kvar (much worse!).
        # Step 1 has Q=85 -> k=1 gives Q_net=35 (excess 2), k=2 gives Q_net=-15 (excess 15) -> picks k=1.
        res = calculate_power_quality_harmonics(
            {
                "p_kw": [100.0, 100.0],
                "q_kvar": [35.0, 85.0],
                "v_ll_kv": 0.4,
                "s_sc_mva": 20.0,
                "tan_phi_inductive_limit": 0.33,
                "tan_phi_capacitive_limit": 0.0,
                "reactive_penalty_eur_per_kvarh": 0.05,
                "capacitive_penalty_eur_per_kvarh": 0.15,
                "cap_step_kvar": 50.0,
                "cap_num_steps": 3,
            }
        )
        ts_mit = res["timeseries"]["mitigation"]
        assert ts_mit["cap_steps"] == [0, 1]
        assert res["timeseries"]["compensated"]["q_kvar"] == pytest.approx([35.0, 35.0])
        assert (
            res["compensated"]["costs"]["total_cost_eur"]
            < res["baseline"]["costs"]["total_cost_eur"]
        )

    def test_large_capacitor_bank_ternary_search_matches_exact(self) -> None:
        # 40 steps exercises ternary search (> 20)
        res = calculate_power_quality_harmonics(
            {
                "p_kw": [200.0, 200.0],
                "q_kvar": [183.0, 50.0],
                "v_ll_kv": 0.4,
                "s_sc_mva": 25.0,
                "tan_phi_inductive_limit": 0.33,
                "tan_phi_capacitive_limit": 0.0,
                "reactive_penalty_eur_per_kvarh": 0.06,
                "energy_price_eur_per_kwh": 0.15,
                "cap_step_kvar": 5.0,
                "cap_num_steps": 40,
            }
        )
        # For Q=183, step=5: k=36 gives Q_net=3 (zero penalty, near-zero feeder Q loss)
        # k=37 gives Q_net=-2 (capacitive penalty 2*0.06=0.12 EUR)
        assert res["timeseries"]["mitigation"]["cap_steps"][0] == 36
        assert res["timeseries"]["mitigation"]["cap_steps"][1] == 10
        assert res["compensated"]["energy"][
            "reactive_excess_total_kvarh"
        ] == pytest.approx(0.0)

    def test_statcom_four_quadrant_and_parasitic_loss_tradeoff(self) -> None:
        # 4-quadrant STATCOM compensates both +Q and -Q cleanly
        res = calculate_power_quality_harmonics(
            {
                "p_kw": [100.0, 100.0],
                "q_kvar": [80.0, -50.0],
                "v_ll_kv": 0.4,
                "s_sc_mva": 20.0,
                "tan_phi_inductive_limit": 0.33,
                "tan_phi_capacitive_limit": 0.0,
                "reactive_penalty_eur_per_kvarh": 0.05,
                "statcom_max_kvar": 100.0,
            }
        )
        assert res["timeseries"]["compensated"]["q_kvar"] == pytest.approx([0.0, 0.0])
        assert res["compensated"]["power_quality"][
            "min_displacement_pf"
        ] == pytest.approx(1.0)
        assert res["compensated"]["energy"][
            "reactive_excess_total_kvarh"
        ] == pytest.approx(0.0)

        # Very high parasitic loss -> optimizer does NOT engage STATCOM (keeps cost <= baseline)
        res_lossy = calculate_power_quality_harmonics(
            {
                "p_kw": [100.0],
                "q_kvar": [80.0],
                "v_ll_kv": 0.4,
                "s_sc_mva": 20.0,
                "reactive_penalty_eur_per_kvarh": 0.01,
                "energy_price_eur_per_kwh": 1.0,
                "statcom_max_kvar": 100.0,
                "loss_kw_per_kvar": 0.5,  # 0.5 EUR/kvarh > 0.01 EUR/kvarh penalty
            }
        )
        assert res_lossy["mitigation"]["statcom_peak_abs_kvar"] == pytest.approx(0.0)
        assert (
            res_lossy["compensated"]["costs"]["total_cost_eur"]
            <= res_lossy["baseline"]["costs"]["total_cost_eur"]
        )

    def test_apparent_power_peak_demand_shaving(self) -> None:
        # No reactive penalty and low energy price, but high EUR/kVA demand charge
        # STATCOM has parasitic loss so unconstrained step cost prefers q_stat=0,
        # yet peak-shaving pass shaves peak S_total on the peak hour!
        res = calculate_power_quality_harmonics(
            {
                "p_kw": [100.0, 200.0, 100.0],
                "q_kvar": [40.0, 150.0, 40.0],
                "v_ll_kv": 0.4,
                "s_sc_mva": 50.0,
                "energy_price_eur_per_kwh": 0.20,
                "apparent_demand_charge_eur_per_kva": 15.0,
                "statcom_max_kvar": 150.0,
                "statcom_loss_kw_per_kvar": 0.02,
            }
        )
        assert (
            res["compensated"]["power_quality"]["peak_s_total_kva"]
            < res["baseline"]["power_quality"]["peak_s_total_kva"]
        )
        assert res["delta"]["demand_charge_savings_eur"] > 0.0
        assert res["delta"]["total_cost_savings_eur"] > 0.0

    def test_apf_proportional_vs_k_factor_priority_and_cost_gating(self) -> None:
        common: dict[str, Any] = {
            "p_kw": [150.0, 150.0],
            "q_kvar": [30.0, 30.0],
            "v_ll_kv": 0.4,
            "s_sc_mva": 8.0,
            "harmonic_spectrum_ratios": {
                5: 0.22,
                7: 0.14,
                11: 0.09,
                13: 0.07,
                17: 0.05,
            },
            "transformer_rated_kva": 180.0,
            "transformer_pec_r": 0.15,
            "apf_max_current_a": 40.0,  # saturated (total I_harm ~ 64 A)
            "apf_efficiency": 0.95,
        }
        res_prop = calculate_power_quality_harmonics(
            {**common, "apf_mode": "proportional"}
        )
        res_kpri = calculate_power_quality_harmonics(
            {**common, "apf_mode": "k_factor_priority"}
        )

        # Both satisfy APF capacity limit and strictly reduce TDD, THD_V, and K-factor
        for res in (res_prop, res_kpri):
            assert res["reconciliation"][
                "apf_capacity_max_violation_a"
            ] == pytest.approx(0.0, abs=1e-12)
            assert res["mitigation"]["apf_saturation_steps"] == 2
            assert res["mitigation"]["apf_peak_current_a"] == pytest.approx(40.0)
            assert res["delta"]["peak_tdd_reduction_pct"] > 0.0
            assert res["delta"]["peak_thd_v_reduction_pct"] > 0.0
            assert res["delta"]["peak_k_factor_reduction"] > 0.0
            assert (
                res["compensated"]["transformer"]["min_derated_kva"]
                > res["baseline"]["transformer"]["min_derated_kva"]
            )

        # k_factor_priority targets high h^2 orders first -> strictly lower K-factor than proportional
        assert (
            res_kpri["compensated"]["transformer"]["peak_k_factor"]
            < res_prop["compensated"]["transformer"]["peak_k_factor"]
        )

        # High APF parasitic loss with apf_cost_gated=True turns APF off to avoid cost increase
        res_gated = calculate_power_quality_harmonics(
            {
                **common,
                "energy_price_eur_per_kwh": 0.25,
                "apf_loss_factor": 0.50,
                "apf_cost_gated": True,
            }
        )
        assert res_gated["mitigation"]["apf_peak_current_a"] == pytest.approx(0.0)
        assert (
            res_gated["compensated"]["costs"]["total_cost_eur"]
            <= res_gated["baseline"]["costs"]["total_cost_eur"]
        )

    def test_combined_mitigation_restores_ieee519_and_transformer_margin(self) -> None:
        # Industrial 6-pulse VFD site failing IEEE 519 & overloading its 250 kVA transformer
        res = calculate_power_quality_harmonics(
            {
                "p_kw": [190.0, 200.0, 195.0, 180.0],
                "q_kvar": [130.0, 140.0, 135.0, 120.0],
                "v_ll_kv": 0.4,
                "s_sc_mva": 10.0,
                "harmonic_spectrum_ratios": {5: 0.20, 7: 0.14, 11: 0.09, 13: 0.07},
                "transformer_rated_kva": 250.0,
                "transformer_pec_r": 0.15,
                "tan_phi_inductive_limit": 0.33,
                "reactive_penalty_eur_per_kvarh": 0.05,
                "energy_price_eur_per_kwh": 0.18,
                "cap_step_kvar": 50.0,
                "cap_num_steps": 2,
                "statcom_max_kvar": 50.0,
                "apf_max_current_a": 150.0,
                "apf_efficiency": 0.95,
            }
        )
        assert res["baseline"]["compliance"]["ieee519_peak_compliant"] is False
        assert res["baseline"]["transformer"]["overload_steps"] == 4
        assert res["compensated"]["compliance"]["ieee519_peak_compliant"] is True
        assert res["compensated"]["transformer"]["overload_steps"] == 0
        assert res["delta"]["transformer_overload_steps_avoided"] == 4
        assert res["delta"]["ieee519_violation_steps_avoided"] == 4
        assert res["delta"]["total_cost_savings_eur"] > 0.0


# ---------------------------------------------------------------------------
# 5. Randomized dominance & physical invariant fuzz tests
# ---------------------------------------------------------------------------
class TestDominanceFuzz:
    def test_randomized_dominance_and_reconciliation_invariants(self) -> None:
        rng = random.Random(216)
        for trial in range(50):
            n = rng.randint(4, 24)
            v_ll_kv = rng.choice([0.4, 10.0, 20.0, 110.0])
            s_base = 100.0 if v_ll_kv < 1.0 else 5000.0
            p_kw = [rng.uniform(-0.3 * s_base, s_base) for _ in range(n)]
            q_kvar = [rng.uniform(-0.4 * s_base, 0.8 * s_base) for _ in range(n)]
            s_sc_mva = (s_base / 1000.0) * rng.uniform(15.0, 120.0)

            use_cap = rng.choice([True, False])
            use_stat = rng.choice([True, False])
            use_apf = rng.choice([True, False])
            apf_mode = rng.choice(["proportional", "k_factor_priority"])

            params: dict[str, Any] = {
                "p_kw": p_kw,
                "q_kvar": q_kvar,
                "v_ll_kv": v_ll_kv,
                "s_sc_mva": s_sc_mva,
                "x_over_r": rng.uniform(0.5, 12.0),
                "step_hours": rng.choice([0.25, 0.5, 1.0]),
                "harmonic_spectrum_ratios": {
                    2: rng.uniform(0.0, 0.03),
                    5: rng.uniform(0.05, 0.25),
                    7: rng.uniform(0.03, 0.15),
                    11: rng.uniform(0.01, 0.10),
                },
                "transformer_rated_kva": s_base * 1.25,
                "transformer_pec_r": rng.uniform(0.05, 0.20),
                "tan_phi_inductive_limit": rng.uniform(0.1, 0.5),
                "tan_phi_capacitive_limit": rng.uniform(0.0, 0.2),
                "reactive_penalty_eur_per_kvarh": rng.uniform(0.0, 0.10),
                "capacitive_penalty_eur_per_kvarh": rng.uniform(0.0, 0.15),
                "energy_price_eur_per_kwh": rng.uniform(0.0, 0.30),
                "apparent_demand_charge_eur_per_kva": (
                    rng.uniform(0.0, 10.0) if trial % 3 == 0 else 0.0
                ),
                "cap_step_kvar": rng.uniform(0.05 * s_base, 0.25 * s_base)
                if use_cap
                else 0.0,
                "cap_num_steps": rng.randint(1, 6) if use_cap else 0,
                "statcom_max_kvar": rng.uniform(0.1 * s_base, 0.5 * s_base)
                if use_stat
                else 0.0,
                "loss_kw_per_kvar": rng.uniform(0.0, 0.02),
                "apf_max_current_a": rng.uniform(10.0, 200.0) if use_apf else 0.0,
                "apf_efficiency": rng.uniform(0.5, 1.0),
                "apf_loss_factor": 0.0,
                "apf_mode": apf_mode,
                "include_timeseries": False,
            }
            res = calculate_power_quality_harmonics(params)
            base = res["baseline"]
            comp = res["compensated"]
            recon = res["reconciliation"]

            cost_tol = max(1e-9, 1e-7 * max(1.0, base["costs"]["total_cost_eur"]))
            assert (
                comp["costs"]["total_cost_eur"]
                <= base["costs"]["total_cost_eur"] + cost_tol
            )
            assert (
                comp["power_quality"]["peak_tdd_pct"]
                <= base["power_quality"]["peak_tdd_pct"] + 1e-9
            )
            assert (
                comp["power_quality"]["p95_tdd_pct"]
                <= base["power_quality"]["p95_tdd_pct"] + 1e-9
            )
            assert (
                comp["power_quality"]["peak_thd_v_pct"]
                <= base["power_quality"]["peak_thd_v_pct"] + 1e-9
            )

            # APF-only trials guarantee K-factor monotonicity
            if use_apf and not use_cap and not use_stat:
                assert (
                    comp["transformer"]["peak_k_factor"]
                    <= base["transformer"]["peak_k_factor"] + 1e-9
                )

            # Reconciliation checks
            assert recon["baseline_apparent_power_max_err_kva"] <= 1e-7 * s_base
            assert recon["compensated_apparent_power_max_err_kva"] <= 1e-7 * s_base
            assert recon["baseline_energy_balance_err_kwh"] <= 1e-7 * s_base * n
            assert recon["compensated_energy_balance_err_kwh"] <= 1e-7 * s_base * n
            assert recon["reactive_power_balance_max_err_kvar"] <= 1e-8 * s_base
            assert recon["apf_capacity_max_violation_a"] <= 1e-9
            assert recon["baseline_cost_sum_err_eur"] <= cost_tol
            assert recon["compensated_cost_sum_err_eur"] <= cost_tol
            assert res["timeseries"] is None


# ---------------------------------------------------------------------------
# 6. Full-year 8,760h and 35,040-step (15-min) zero-drift runs
# ---------------------------------------------------------------------------
class TestFullYearScale:
    @pytest.mark.parametrize(("n_steps", "step_hours"), [(8760, 1.0), (35040, 0.25)])
    def test_full_year_zero_drift_reconciliation(
        self, n_steps: int, step_hours: float
    ) -> None:
        # Periodic diurnal industrial load profile with exact full-day cycles
        period = round(24.0 / step_hours)
        p_kw = [
            120.0 + 40.0 * math.sin(2.0 * math.pi * (t % period) / period)
            for t in range(n_steps)
        ]
        q_kvar = [
            65.0 + 25.0 * math.cos(2.0 * math.pi * (t % period) / period)
            for t in range(n_steps)
        ]

        res = calculate_power_quality_harmonics(
            {
                "p_kw": p_kw,
                "q_kvar": q_kvar,
                "v_ll_kv": 0.4,
                "s_sc_mva": 15.0,
                "step_hours": step_hours,
                "harmonic_spectrum_ratios": {5: 0.18, 7: 0.12, 11: 0.08, 13: 0.06},
                "transformer_rated_kva": 250.0,
                "tan_phi_inductive_limit": 0.33,
                "reactive_penalty_eur_per_kvarh": 0.04,
                "energy_price_eur_per_kwh": 0.15,
                "cap_step_kvar": 25.0,
                "cap_num_steps": 3,
                "statcom_max_kvar": 25.0,
                "apf_max_current_a": 90.0,
                "apf_efficiency": 0.92,
                "include_timeseries": False,
            }
        )
        assert res["network"]["n_steps"] == n_steps
        # Exact analytical annual active energy: mean(p_kw) == 120.0 kW over 8760 h = 1,051,200 kWh
        expected_kwh = 120.0 * 8760.0
        assert res["baseline"]["energy"]["active_import_kwh"] == pytest.approx(
            expected_kwh, rel=1e-11
        )
        assert res["compensated"]["energy"]["active_import_kwh"] == pytest.approx(
            expected_kwh, rel=1e-11
        )
        recon = res["reconciliation"]
        assert recon["baseline_apparent_power_max_err_kva"] < 1e-10
        assert recon["compensated_apparent_power_max_err_kva"] < 1e-10
        assert recon["baseline_energy_balance_err_kwh"] < 1e-8
        assert recon["compensated_energy_balance_err_kwh"] < 1e-8
        assert recon["reactive_power_balance_max_err_kvar"] < 1e-10
        assert recon["apf_capacity_max_violation_a"] < 1e-10
        assert recon["baseline_cost_sum_err_eur"] < 1e-8
        assert recon["compensated_cost_sum_err_eur"] < 1e-8
        assert res["delta"]["total_cost_savings_eur"] > 0.0
        assert res["delta"]["peak_tdd_reduction_pct"] > 0.0


# ---------------------------------------------------------------------------
# 7. Strict input validation errors
# ---------------------------------------------------------------------------
class TestValidationErrors:
    def _valid(self) -> dict[str, Any]:
        return {
            "p_kw": [100.0, 120.0],
            "q_kvar": [40.0, 50.0],
            "v_ll_kv": 0.4,
            "s_sc_mva": 10.0,
        }

    def test_rejects_bad_top_level_and_missing_keys(self) -> None:
        with pytest.raises(ValueError, match="params must be a dict"):
            calculate_power_quality_harmonics("bad")  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="must include"):
            calculate_power_quality_harmonics({"p_kw": [10.0]})
        with pytest.raises(ValueError, match="s_sc_mva"):
            calculate_power_quality_harmonics(
                {"p_kw": [10.0], "q_kvar": [5.0], "v_ll_kv": 0.4}
            )

    @pytest.mark.parametrize(
        "override",
        [
            {"p_kw": []},
            {"p_kw": [100.0, math.nan]},
            {"q_kvar": [40.0]},  # mismatched length
            {"q_kvar": [40.0, math.inf]},
            {"p_kw": [True, 100.0]},  # bool rejected
            {"v_ll_kv": 0.0},
            {"v_ll_kv": -0.4},
            {"s_sc_mva": 0.0},
            {"s_sc_mva": 10.0, "i_sc_a": 999.0},  # inconsistent
            {"x_over_r": -1.0},
            {"step_hours": 0.0},
            {"feeder_resistance_ohm": -0.01},
            {"i_demand_a": 0.0},
            {"transformer_rated_kva": -100.0},
            {"transformer_pec_r": -0.05},
            {"tan_phi_inductive_limit": -0.1},
            {"tan_phi_capacitive_limit": -0.1},
            {"reactive_penalty_eur_per_kvarh": -0.01},
            {"capacitive_penalty_eur_per_kvarh": -0.01},
            {"energy_price_eur_per_kwh": -0.1},
            {"energy_price_eur_per_kwh": [0.1]},  # length mismatch
            {"apparent_demand_charge_eur_per_kva": -1.0},
            {"cap_step_kvar": -5.0},
            {"cap_num_steps": -1},
            {"cap_num_steps": True},
            {"statcom_max_kvar": -10.0},
            {"loss_kw_per_kvar": -0.01},
            {"apf_max_current_a": -5.0},
            {"apf_efficiency": 0.0},
            {"apf_efficiency": 1.2},
            {"apf_loss_factor": -0.01},
            {"apf_mode": "invalid_mode"},
            {"apf_cost_gated": "yes"},
            {"include_timeseries": 1},
            {"harmonic_spectrum_ratios": {1: 0.1}},  # order < 2
            {"harmonic_spectrum_ratios": {True: 0.1}},  # bool order
            {"harmonic_spectrum_ratios": {5: -0.1}},
            {"harmonic_spectrum_ratios": "bad"},
            {"harmonic_currents_a": {1: [1.0, 1.0]}},
            {"harmonic_currents_a": {5: [1.0]}},  # length mismatch
            {"harmonic_currents_a": {5: [-1.0, 1.0]}},
            {"harmonic_currents_a": "bad"},
            {
                "harmonic_spectrum_ratios": {5: 0.1},
                "harmonic_currents_a": {5: [1.0, 1.0]},
            },
        ],
    )
    def test_rejects_invalid_parameter_values(self, override: dict[str, Any]) -> None:
        params = {**self._valid(), **override}
        with pytest.raises(ValueError):
            calculate_power_quality_harmonics(params)

    def test_rejects_zero_fundamental_with_harmonics_and_missing_i_demand(self) -> None:
        with pytest.raises(ValueError, match="i_demand_a must be provided"):
            calculate_power_quality_harmonics(
                {
                    "p_kw": [0.0, 0.0],
                    "q_kvar": [0.0, 0.0],
                    "v_ll_kv": 0.4,
                    "s_sc_mva": 10.0,
                    "harmonic_currents_a": {5: [5.0, 5.0]},
                }
            )

    def test_helper_validation_errors(self) -> None:
        with pytest.raises(ValueError):
            ieee519_voltage_limits(0.0)
        with pytest.raises(ValueError):
            ieee519_current_limits(-5.0)
        with pytest.raises(ValueError):
            ieee519_order_current_limit_pct(1, ieee519_current_limits(30.0))
        with pytest.raises(ValueError):
            calculate_transformer_k_factor(100.0, "not-a-dict")  # type: ignore[arg-type]
