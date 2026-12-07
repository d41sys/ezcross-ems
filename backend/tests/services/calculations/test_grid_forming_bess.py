"""Comprehensive tests for ENTSO-E RfG 2.0 Grid-Forming (GFM) BESS calculation engine."""

from __future__ import annotations

import ast
import math
import random
import time
from pathlib import Path
from typing import Any

import pytest

from app.services.calculations import grid_forming_bess as gfm_mod
from app.services.calculations.grid_forming_bess import (
    analytical_swing_response,
    calculate_grid_forming_bess,
    compare_gfm_vs_gfl,
    evaluate_weak_grid_scr,
    simulate_gfm_frequency_event,
)

# ---------------------------------------------------------------------------
# 1. Analytical Closed-Form vs RK4 Numerical Integration Verification
# ---------------------------------------------------------------------------


def test_first_order_swing_under_frequency_matches_analytical() -> None:
    """Instantaneous governor (t_gov_s=0) matches exact exponential solution (<1e-6)."""
    params: dict[str, Any] = {
        "control_mode": "gfm",
        "f_nom_hz": 50.0,
        "s_sys_mva": 2000.0,
        "h_sys_s": 4.0,
        "d_sys_pu": 1.0,
        "k_gov_pu": 10.0,
        "t_gov_s": 0.0,
        "p_rated_mw": 200.0,
        "s_inv_mva": 200.0,
        "h_vsm_s": 6.0,
        "d_vsm_pu": 20.0,
        "i_max_pu": 2.0,
        "e_reserve_mwh": 100.0,
        "delta_p_mw": -120.0,
        "dt_s": 0.01,
        "duration_s": 10.0,
        "include_timeseries": True,
    }
    sim = simulate_gfm_frequency_event(params)
    sample_times = [0.0, 0.5, 1.0, 2.5, 5.0, 10.0]
    ana = analytical_swing_response({**params, "times_s": sample_times})

    assert ana["damping_regime"] == "first_order"
    assert sim["current_limit_hit"] is False
    assert sim["energy_reserve_exhausted"] is False
    assert sim["rocof_initial_hz_per_s"] == pytest.approx(
        ana["rocof_initial_hz_per_s"], abs=1e-12
    )
    assert sim["f_settling_hz"] == pytest.approx(ana["f_end_hz"], abs=1e-6)
    assert sim["f_nadir_hz"] == pytest.approx(ana["f_extremum_hz"], abs=1e-6)

    ts = sim["timeseries"]
    for t_s, f_ana in zip(sample_times, ana["frequency_hz"], strict=True):
        idx = round(t_s / sim["dt_s"])
        assert ts["frequency_hz"][idx] == pytest.approx(f_ana, abs=1e-6)


def test_first_order_swing_over_frequency_and_zero_damping() -> None:
    """Over-frequency 1st-order exponential and zero-damping linear ramp checks."""
    over_params: dict[str, Any] = {
        "control_mode": "gfm",
        "f_nom_hz": 50.0,
        "s_sys_mva": 1500.0,
        "h_sys_s": 3.5,
        "d_sys_pu": 1.2,
        "k_gov_pu": 0.0,
        "t_gov_s": 2.0,
        "p_rated_mw": 150.0,
        "h_vsm_s": 5.0,
        "d_vsm_pu": 15.0,
        "i_max_pu": 2.0,
        "e_reserve_mwh": 100.0,
        "delta_p_mw": 80.0,
        "dt_s": 0.01,
        "duration_s": 8.0,
    }
    sim = simulate_gfm_frequency_event(over_params)
    ana = analytical_swing_response(over_params)
    assert ana["damping_regime"] == "first_order"
    assert sim["event_type"] == "over_frequency"
    assert sim["f_zenith_hz"] == pytest.approx(ana["f_extremum_hz"], abs=1e-6)
    assert sim["f_settling_hz"] == pytest.approx(ana["f_end_hz"], abs=1e-6)

    # Zero damping -> pure linear frequency ramp df(t) = (delta_p / M_eff) * t
    ramp_params: dict[str, Any] = {
        "control_mode": "gfm",
        "f_nom_hz": 50.0,
        "s_sys_mva": 1000.0,
        "h_sys_s": 4.0,
        "d_sys_pu": 0.0,
        "k_gov_pu": 0.0,
        "t_gov_s": 0.0,
        "p_rated_mw": 100.0,
        "h_vsm_s": 5.0,
        "d_vsm_pu": 0.0,
        "i_max_pu": 2.0,
        "e_reserve_mwh": 100.0,
        "delta_p_mw": -50.0,
        "dt_s": 0.01,
        "duration_s": 2.0,
    }
    sim_ramp = simulate_gfm_frequency_event(ramp_params)
    ana_ramp = analytical_swing_response(ramp_params)
    assert ana_ramp["f_steady_state_hz"] is None
    assert sim_ramp["f_steady_state_analytical_hz"] is None
    assert sim_ramp["f_nadir_hz"] == pytest.approx(ana_ramp["f_extremum_hz"], abs=1e-8)


def test_second_order_underdamped_nadir_matches_analytical() -> None:
    """2nd-order coupled swing + governor ODE matches exact underdamped analytical nadir (<1e-4)."""
    params: dict[str, Any] = {
        "control_mode": "gfm",
        "f_nom_hz": 50.0,
        "s_sys_mva": 2000.0,
        "h_sys_s": 4.0,
        "d_sys_pu": 1.0,
        "k_gov_pu": 20.0,
        "t_gov_s": 3.0,
        "p_rated_mw": 300.0,
        "s_inv_mva": 300.0,
        "h_vsm_s": 6.0,
        "d_vsm_pu": 10.0,
        "i_max_pu": 2.0,
        "e_reserve_mwh": 100.0,
        "delta_p_mw": -150.0,
        "dt_s": 0.01,
        "duration_s": 25.0,
        "include_timeseries": True,
    }
    sim = simulate_gfm_frequency_event(params)
    sample_times = [0.0, 0.5, 1.0, 2.0, 4.0, 8.0, 15.0, 25.0]
    ana = analytical_swing_response({**params, "times_s": sample_times})

    assert ana["damping_regime"] == "underdamped"
    assert ana["zeta"] < 1.0
    assert sim["current_limit_hit"] is False
    assert sim["energy_reserve_exhausted"] is False
    assert sim["f_nadir_hz"] == pytest.approx(ana["f_extremum_hz"], abs=1e-5)
    assert sim["t_nadir_s"] == pytest.approx(ana["t_extremum_s"], abs=0.015)
    assert sim["f_settling_hz"] == pytest.approx(ana["f_end_hz"], abs=1e-5)

    ts = sim["timeseries"]
    for t_s, f_ana in zip(sample_times, ana["frequency_hz"], strict=True):
        idx = round(t_s / sim["dt_s"])
        assert ts["frequency_hz"][idx] == pytest.approx(f_ana, abs=1e-5)


def test_second_order_overdamped_and_critically_damped_match_analytical() -> None:
    """2nd-order overdamped and critically damped regimes match exact analytical closed form."""
    # Overdamped: large instantaneous damping relative to governor gain
    overdamped: dict[str, Any] = {
        "control_mode": "gfm",
        "f_nom_hz": 50.0,
        "s_sys_mva": 1000.0,
        "h_sys_s": 2.0,
        "d_sys_pu": 4.0,
        "k_gov_pu": 2.0,
        "t_gov_s": 4.0,
        "p_rated_mw": 200.0,
        "h_vsm_s": 2.0,
        "d_vsm_pu": 25.0,
        "i_max_pu": 2.0,
        "e_reserve_mwh": 100.0,
        "delta_p_mw": 60.0,
        "dt_s": 0.01,
        "duration_s": 20.0,
    }
    sim_od = simulate_gfm_frequency_event(overdamped)
    ana_od = analytical_swing_response(overdamped)
    assert ana_od["damping_regime"] == "overdamped"
    assert ana_od["zeta"] > 1.0
    assert sim_od["f_zenith_hz"] == pytest.approx(ana_od["f_extremum_hz"], abs=1e-5)
    assert sim_od["f_settling_hz"] == pytest.approx(ana_od["f_end_hz"], abs=1e-5)

    # Critically damped: choose exact M, D, K, T so (M + D*T)^2 = 4*M*T*(D + K)
    # Set f_nom=50, s_sys=1000, h_sys=2.5 (M=100), d_sys_pu=1.0 (D=20), s_inv=0:
    # Choose T=1.0 -> (100 + 20)^2 = 14400 = 4*100*1*(20 + K) => 20 + K = 36 => K = 16 => k_gov_pu = 0.8
    crit_params: dict[str, Any] = {
        "control_mode": "gfm",
        "f_nom_hz": 50.0,
        "s_sys_mva": 1000.0,
        "h_sys_s": 2.5,
        "d_sys_pu": 1.0,
        "k_gov_pu": 0.8,
        "t_gov_s": 1.0,
        "p_rated_mw": 0.0,
        "s_inv_mva": 0.0,
        "h_vsm_s": 0.0,
        "d_vsm_pu": 0.0,
        "delta_p_mw": -40.0,
        "dt_s": 0.01,
        "duration_s": 15.0,
    }
    sim_crit = simulate_gfm_frequency_event(crit_params)
    ana_crit = analytical_swing_response(crit_params)
    assert ana_crit["damping_regime"] == "critically_damped"
    assert ana_crit["zeta"] == pytest.approx(1.0, abs=1e-9)
    assert sim_crit["f_nadir_hz"] == pytest.approx(ana_crit["f_extremum_hz"], abs=1e-5)
    assert sim_crit["f_settling_hz"] == pytest.approx(ana_crit["f_end_hz"], abs=1e-5)


def test_zero_contingency_step_produces_flat_nominal_response() -> None:
    """Zero power step produces zero RoCoF, nominal frequency, and zero energy."""
    params: dict[str, Any] = {
        "delta_p_mw": 0.0,
        "duration_s": 5.0,
        "dt_s": 0.01,
    }
    cmp_res = compare_gfm_vs_gfl(params)
    assert cmp_res["event_type"] == "zero_step"
    assert cmp_res["gfm"]["f_nadir_hz"] == 50.0
    assert cmp_res["gfm"]["f_zenith_hz"] == 50.0
    assert cmp_res["gfm"]["rocof_500ms_hz_per_s"] == 0.0
    assert cmp_res["gfm"]["e_delivered_mwh"] == 0.0
    assert cmp_res["gfm"]["rfg_compliant"] is True
    assert cmp_res["rocof_500ms_reduction_pct"] == 0.0

    ana = analytical_swing_response(params)
    assert ana["t_extremum_s"] == 0.0
    assert ana["f_extremum_hz"] == 50.0


# ---------------------------------------------------------------------------
# 2. Current-Ceiling & SoC Energy-Reserve Saturation Clamping
# ---------------------------------------------------------------------------


def test_inverter_current_ceiling_and_pre_dispatch_headroom_clamping() -> None:
    """BESS total active power never exceeds sqrt((i_max_pu*s_inv)^2 - q_pre^2)."""
    params: dict[str, Any] = {
        "control_mode": "gfm",
        "f_nom_hz": 50.0,
        "s_sys_mva": 1000.0,
        "h_sys_s": 2.0,
        "d_sys_pu": 1.0,
        "k_gov_pu": 10.0,
        "t_gov_s": 2.0,
        "p_rated_mw": 100.0,
        "s_inv_mva": 100.0,
        "h_vsm_s": 12.0,
        "d_vsm_pu": 30.0,
        "i_max_pu": 1.15,
        "p_pre_mw": 60.0,
        "q_pre_mvar": 30.0,
        "e_reserve_mwh": 50.0,
        "delta_p_mw": -250.0,
        "dt_s": 0.01,
        "duration_s": 10.0,
        "include_timeseries": True,
    }
    res = simulate_gfm_frequency_event(params)
    expected_ceiling = math.sqrt(115.0**2 - 30.0**2)
    expected_up_headroom = expected_ceiling - 60.0

    assert res["bess_p_ceiling_mw"] == pytest.approx(expected_ceiling, rel=1e-12)
    assert res["bess_headroom_up_mw"] == pytest.approx(expected_up_headroom, rel=1e-12)
    assert res["current_limit_hit"] is True
    assert res["bess_peak_delta_p_mw"] <= expected_up_headroom + 1e-10
    assert abs(res["bess_peak_total_p_mw"]) <= expected_ceiling + 1e-10

    ts = res["timeseries"]
    for p_tot in ts["bess_total_p_mw"]:
        assert abs(p_tot) <= expected_ceiling + 1e-10

    # Verify independent trapezoidal math.fsum energy matches e_delivered_mwh
    dt = res["dt_s"]
    dp = ts["bess_delta_p_mw"]
    recomputed = math.fsum(
        0.5 * (dp[i] + dp[i + 1]) * dt / 3600.0 for i in range(len(dp) - 1)
    )
    assert res["e_delivered_mwh"] == pytest.approx(recomputed, abs=1e-12)
    assert res["e_delivered_mwh"] == pytest.approx(
        res["e_discharged_mwh"] - res["e_absorbed_mwh"], abs=1e-12
    )


def test_soc_energy_reserve_exhaustion_under_and_over_frequency() -> None:
    """BESS strictly never delivers > e_reserve_mwh or absorbs > e_reserve_down_mwh."""
    under_res = simulate_gfm_frequency_event(
        {
            "control_mode": "gfm",
            "s_sys_mva": 1500.0,
            "h_sys_s": 3.0,
            "p_rated_mw": 100.0,
            "h_vsm_s": 8.0,
            "d_vsm_pu": 25.0,
            "i_max_pu": 1.2,
            "e_reserve_mwh": 0.05,
            "delta_p_mw": -180.0,
            "dt_s": 0.01,
            "duration_s": 10.0,
        }
    )
    assert under_res["energy_reserve_exhausted"] is True
    assert under_res["e_delivered_mwh"] <= 0.05 + 1e-12
    assert under_res["e_delivered_mwh"] > 0.045

    over_res = simulate_gfm_frequency_event(
        {
            "control_mode": "gfm",
            "s_sys_mva": 1500.0,
            "h_sys_s": 3.0,
            "p_rated_mw": 100.0,
            "h_vsm_s": 8.0,
            "d_vsm_pu": 25.0,
            "i_max_pu": 1.2,
            "e_reserve_mwh": 10.0,
            "e_reserve_down_mwh": 0.04,
            "delta_p_mw": 180.0,
            "dt_s": 0.01,
            "duration_s": 10.0,
        }
    )
    assert over_res["event_type"] == "over_frequency"
    assert over_res["energy_reserve_exhausted"] is True
    assert over_res["e_absorbed_mwh"] <= 0.04 + 1e-12
    assert -over_res["e_delivered_mwh"] <= 0.04 + 1e-12


def test_short_duration_and_zero_delay_gfl_edge_cases() -> None:
    """Short simulation (< 500 ms window) and zero-delay/zero-ramp GFL run cleanly."""
    short_res = simulate_gfm_frequency_event(
        {
            "control_mode": "gfm",
            "delta_p_mw": -100.0,
            "dt_s": 0.01,
            "duration_s": 0.20,
            "rocof_window_s": 0.50,
        }
    )
    assert short_res["rocof_500ms_hz_per_s"] < 0.0

    gfl_fast = simulate_gfm_frequency_event(
        {
            "control_mode": "gfl",
            "delta_p_mw": -100.0,
            "t_delay_gfl_s": 0.0,
            "t_ramp_gfl_s": 0.0,
            "dt_s": 0.01,
            "duration_s": 5.0,
        }
    )
    assert gfl_fast["f_nadir_hz"] < 50.0
    assert gfl_fast["bess_peak_delta_p_mw"] > 0.0

    gfl_ramp = simulate_gfm_frequency_event(
        {
            "control_mode": "gfl",
            "delta_p_mw": -100.0,
            "t_delay_gfl_s": 0.0,
            "t_ramp_gfl_s": 0.3,
            "dt_s": 0.01,
            "duration_s": 5.0,
        }
    )
    assert gfl_ramp["f_nadir_hz"] < gfl_fast["f_nadir_hz"]


# ---------------------------------------------------------------------------
# 3. GFM vs GFL Dominance & ENTSO-E RfG 2.0 / UFLS Compliance Rescue
# ---------------------------------------------------------------------------


def test_gfm_dominates_gfl_and_rescues_ufls_compliance() -> None:
    """GFM reduces RoCoF, arrests nadir above 49.2 Hz while GFL breaches 49.0 Hz UFLS."""
    # Low-inertia islanded/weak synchronous grid hit by N-1 trip
    cmp_res = compare_gfm_vs_gfl(
        {
            "f_nom_hz": 50.0,
            "s_sys_mva": 1200.0,
            "h_sys_s": 2.0,
            "d_sys_pu": 1.0,
            "k_gov_pu": 12.0,
            "t_gov_s": 4.0,
            "p_rated_mw": 150.0,
            "s_inv_mva": 150.0,
            "h_vsm_s": 12.0,
            "d_vsm_pu": 25.0,
            "i_max_pu": 1.2,
            "e_reserve_mwh": 20.0,
            "t_delay_gfl_s": 0.35,
            "t_ramp_gfl_s": 1.0,
            "delta_p_mw": -145.0,
            "dt_s": 0.01,
            "duration_s": 15.0,
            "rocof_limit_hz_per_s": 1.0,
            "f_nadir_min_hz": 49.2,
        }
    )
    gfm = cmp_res["gfm"]
    gfl = cmp_res["gfl"]
    no_bess = cmp_res["no_bess"]

    assert gfm["f_nadir_hz"] >= 49.2
    assert gfl["f_nadir_hz"] < 49.0
    assert no_bess["f_nadir_hz"] < gfl["f_nadir_hz"]
    assert gfm["rfg_compliant"] is True
    assert gfl["rfg_compliant"] is False
    assert cmp_res["compliance_rescued"] is True
    assert cmp_res["gfm_dominates_rocof"] is True
    assert cmp_res["gfm_dominates_extremum"] is True
    assert cmp_res["rocof_initial_reduction_pct"] > 30.0
    assert cmp_res["rocof_500ms_reduction_pct"] > 30.0
    assert cmp_res["nadir_improvement_mhz"] > 200.0


def test_gfm_dominates_gfl_over_frequency_load_rejection() -> None:
    """On over-frequency load rejection, GFM cuts RoCoF and lowers zenith vs GFL."""
    cmp_res = compare_gfm_vs_gfl(
        {
            "s_sys_mva": 1500.0,
            "h_sys_s": 2.5,
            "k_gov_pu": 10.0,
            "t_gov_s": 3.0,
            "p_rated_mw": 120.0,
            "h_vsm_s": 8.0,
            "d_vsm_pu": 20.0,
            "i_max_pu": 1.2,
            "e_reserve_mwh": 15.0,
            "delta_p_mw": 140.0,
            "dt_s": 0.01,
            "duration_s": 15.0,
        }
    )
    assert cmp_res["event_type"] == "over_frequency"
    assert cmp_res["gfm_dominates_rocof"] is True
    assert cmp_res["gfm_dominates_extremum"] is True
    assert cmp_res["zenith_improvement_mhz"] > 50.0
    assert cmp_res["gfm"]["f_zenith_hz"] < cmp_res["gfl"]["f_zenith_hz"]


# ---------------------------------------------------------------------------
# 4. Weak-Grid SCR / ESCR & Fault-Current Stability Screening
# ---------------------------------------------------------------------------


def test_weak_grid_scr_escr_and_fault_current_screening() -> None:
    """Verify SCR, co-located IBR ESCR, fault-current headroom, and GFM sizing."""
    # Strong grid
    strong = evaluate_weak_grid_scr(
        {
            "s_sc_mva": 500.0,
            "p_der_mw": 100.0,
            "v_poc_kv": 110.0,
            "i_max_pu": 1.2,
        }
    )
    assert strong["scr"] == pytest.approx(5.0)
    assert strong["escr"] == pytest.approx(5.0)
    assert strong["grid_strength"] == "strong"
    assert strong["is_weak_grid"] is False
    assert strong["gfm_required"] is False
    assert strong["min_gfm_capacity_mva"] == 0.0
    assert strong["bess_restores_target_escr"] is True
    expected_i_rated = 100.0 / (math.sqrt(3.0) * 110.0)
    assert strong["i_rated_ka"] == pytest.approx(expected_i_rated, rel=1e-12)
    assert strong["i_fault_max_ka"] == pytest.approx(1.2 * expected_i_rated, rel=1e-12)
    assert strong["i_fault_headroom_ka"] == pytest.approx(
        0.2 * expected_i_rated, rel=1e-12
    )
    assert math.hypot(strong["r_th_ohm"], strong["x_th_ohm"]) == pytest.approx(
        strong["z_th_ohm"], rel=1e-12
    )

    # Moderate grid (2.0 <= ESCR < 3.0)
    moderate = evaluate_weak_grid_scr({"s_sc_mva": 250.0, "p_der_mw": 100.0})
    assert moderate["grid_strength"] == "moderate"
    assert moderate["is_weak_grid"] is False

    # Weak grid (1.5 <= ESCR < 2.0)
    weak = evaluate_weak_grid_scr({"s_sc_mva": 180.0, "p_der_mw": 100.0})
    assert weak["grid_strength"] == "weak"
    assert weak["is_weak_grid"] is True
    assert weak["gfl_pll_instability_risk"] is False
    assert weak["gfm_required"] is True

    # Very weak grid via co-located IBR interaction (SCR = 2.4 but ESCR = 240 / 220 = 1.09 < 1.5!)
    very_weak = evaluate_weak_grid_scr(
        {
            "s_sc_mva": 240.0,
            "p_der_mw": 100.0,
            "s_inv_mva": 110.0,
            "i_max_pu": 1.2,
            "colocated_ibrs": [
                {"p_mw": 100.0, "interaction_factor": 0.8},
                {"p_mw": 80.0, "interaction_factor": 0.5},
            ],
            "escr_target": 2.0,
            "h_vsm_target_s": 5.0,
            "delta_p_ref_mw": 50.0,
            "rocof_limit_hz_per_s": 1.0,
        }
    )
    # p_coupled = 100 + 80 + 40 = 220 MW
    assert very_weak["p_coupled_mw"] == pytest.approx(220.0)
    assert very_weak["scr"] == pytest.approx(2.4)
    assert very_weak["escr"] == pytest.approx(240.0 / 220.0)
    assert very_weak["grid_strength"] == "very_weak"
    assert very_weak["is_weak_grid"] is True
    assert very_weak["gfl_pll_instability_risk"] is True
    # delta_s_sc_required = 2.0 * 220 - 240 = 200 MVA -> min_gfm = 200 / 1.2
    assert very_weak["delta_s_sc_required_mva"] == pytest.approx(200.0)
    assert very_weak["min_gfm_capacity_mva"] == pytest.approx(200.0 / 1.2)
    # RoCoF inertia = 50 * 50 / 2 = 1250 MVA*s vs ESCR inertia = (200/1.2)*5 = 833.33
    assert very_weak["min_gfm_inertia_mvas"] == pytest.approx(1250.0)
    assert very_weak["escr_post_gfm"] == pytest.approx((240.0 + 1.2 * 110.0) / 220.0)
    assert very_weak["bess_restores_target_escr"] is False


# ---------------------------------------------------------------------------
# 5. Arbitrage Headroom Co-Valuation, Exact Hand Cases & 8,760h / 35,040-Step Runs
# ---------------------------------------------------------------------------


def test_arbitrage_exact_hand_calculation_and_negative_prices() -> None:
    """Exact optimal DP matches hand-computed arbitrage with efficiency, degradation, and negative prices."""
    # 2-step exact case: charge 50 MWh grid (stores 45 MWh at eta=0.9), discharge 45 MWh stored (40.5 MWh grid)
    res = calculate_grid_forming_bess(
        {
            "prices_eur_per_mwh": [10.0, 50.0],
            "dt_hours": 1.0,
            "p_rated_mw": 50.0,
            "e_capacity_mwh": 100.0,
            "eta_charge": 0.9,
            "eta_discharge": 0.9,
            "soc_min": 0.0,
            "soc_max": 1.0,
            "soc_init": 0.0,
            "p_headroom_mw": 10.0,
            "soc_reserve_lo": 0.0,
            "soc_reserve_hi": 0.0,
            "gfm_tariff_eur_per_mw_h": 0.0,
        }
    )
    # GFL: charge 50 MW * 1h @ 10 = -500; discharge 45*0.9=40.5 MWh @ 50 = +2025 -> net = 1525 EUR
    assert res["gfl_arbitrage_revenue_eur"] == pytest.approx(1525.0, abs=1e-9)
    # GFM (p_avail=40 MW): charge 40 @ 10 = -400; discharge 36*0.9=32.4 @ 50 = +1620 -> net = 1220 EUR
    assert res["gfm_arbitrage_revenue_eur"] == pytest.approx(1220.0, abs=1e-9)
    assert res["headroom_opportunity_cost_eur"] == pytest.approx(305.0, abs=1e-9)
    assert res["breakeven_tariff_eur_per_mw_h"] == pytest.approx(
        305.0 / (10.0 * 2.0), abs=1e-9
    )

    # Verify negative prices: BESS charges at negative price (earns money) and never simultaneous chg+dis
    neg_res = calculate_grid_forming_bess(
        {
            "prices_eur_per_mwh": [-60.0, 40.0, -30.0, 80.0],
            "dt_hours": 1.0,
            "p_rated_mw": 50.0,
            "e_capacity_mwh": 100.0,
            "eta_charge": 0.92,
            "eta_discharge": 0.92,
            "degradation_eur_per_mwh": 5.0,
            "soc_min": 0.1,
            "soc_max": 0.9,
            "soc_init": 0.5,
            "p_headroom_mw": 15.0,
            "soc_reserve_lo": 0.05,
            "soc_reserve_hi": 0.05,
            "include_timeseries": True,
        }
    )
    assert neg_res["gfl_arbitrage_revenue_eur"] > 0.0
    assert neg_res["gfm_arbitrage_revenue_eur"] <= neg_res["gfl_arbitrage_revenue_eur"]
    assert abs(neg_res["gfl_dispatch_summary"]["energy_balance_residual_mwh"]) < 1e-11
    assert abs(neg_res["gfm_dispatch_summary"]["energy_balance_residual_mwh"]) < 1e-11


def test_negative_price_non_convex_exact_global_optimality() -> None:
    """Exact PWL upper-envelope DP finds global optimum under repeated negative prices."""
    # Case A: Round 13 reproducer with upper SoC ceiling at soc_init=0.9 (GFL [0.0, 0.9], GFM [0.1, 0.9])
    res_capped = calculate_grid_forming_bess(
        {
            "prices_eur_per_mwh": [-100.0, -100.0],
            "dt_hours": 1.0,
            "p_rated_mw": 100.0,
            "e_capacity_mwh": 100.0,
            "eta_charge": 0.9,
            "eta_discharge": 0.9,
            "degradation_eur_per_mwh": 0.0,
            "soc_min": 0.0,
            "soc_max": 0.9,
            "soc_init": 0.9,
            "p_headroom_mw": 10.0,
            "soc_reserve_lo": 0.1,
            "soc_reserve_hi": 0.0,
            "include_timeseries": True,
        }
    )
    # GFL: discharge 90 MWh stored (81 MW grid -> -8,100 EUR), charge 90 MWh stored (100 MW -> +10,000 EUR) = +1,900 EUR
    assert res_capped["gfl_arbitrage_revenue_eur"] == pytest.approx(1900.0, abs=1e-9)
    # GFM: discharge 80 MWh stored (72 MW grid -> -7,200 EUR), charge 80 MWh stored (88.8889 MW -> +8,888.89 EUR) = +1,688.89 EUR
    assert res_capped["gfm_arbitrage_revenue_eur"] == pytest.approx(
        1688.888888888889, rel=1e-6
    )
    assert res_capped["headroom_opportunity_cost_eur"] == pytest.approx(
        211.111111111111, rel=1e-6
    )
    assert res_capped["breakeven_tariff_eur_per_mw_h"] == pytest.approx(
        10.555555555556, rel=1e-6
    )
    assert (
        res_capped["gfl_arbitrage_revenue_eur"]
        >= res_capped["gfm_arbitrage_revenue_eur"] - 1e-6
    )
    assert res_capped["timeseries"]["gfl_dispatch_mw"] == pytest.approx(
        [81.0, -100.0], abs=1e-9
    )
    assert res_capped["timeseries"]["gfm_dispatch_mw"] == pytest.approx(
        [72.0, -80.0 / 0.9], abs=1e-9
    )
    assert (
        abs(res_capped["gfl_dispatch_summary"]["energy_balance_residual_mwh"]) < 1e-12
    )
    assert (
        abs(res_capped["gfm_dispatch_summary"]["energy_balance_residual_mwh"]) < 1e-12
    )

    # Case B: Full [0.0, 1.0] GFL band with symmetric 10% GFM SoC reserves ([0.1, 0.9]) at soc_init=0.9
    res_full = calculate_grid_forming_bess(
        {
            "prices_eur_per_mwh": [-100.0, -100.0],
            "dt_hours": 1.0,
            "p_rated_mw": 100.0,
            "e_capacity_mwh": 100.0,
            "eta_charge": 0.9,
            "eta_discharge": 0.9,
            "degradation_eur_per_mwh": 0.0,
            "soc_min": 0.0,
            "soc_max": 1.0,
            "soc_init": 0.9,
            "p_headroom_mw": 10.0,
            "soc_reserve_lo": 0.1,
            "soc_reserve_hi": 0.1,
            "include_timeseries": True,
        }
    )
    # GFL: discharge 80 MWh stored (0.9->0.1, -7,200 EUR), charge 90 MWh stored (0.1->1.0, +10,000 EUR) = +2,800 EUR
    assert res_full["gfl_arbitrage_revenue_eur"] == pytest.approx(2800.0, abs=1e-9)
    assert res_full["gfm_arbitrage_revenue_eur"] == pytest.approx(
        1688.888888888889, rel=1e-6
    )
    assert res_full["headroom_opportunity_cost_eur"] == pytest.approx(
        1111.111111111111, rel=1e-6
    )
    assert res_full["timeseries"]["gfl_dispatch_mw"] == pytest.approx(
        [72.0, -100.0], abs=1e-9
    )
    assert res_full["timeseries"]["gfm_dispatch_mw"] == pytest.approx(
        [72.0, -80.0 / 0.9], abs=1e-9
    )
    assert abs(res_full["gfl_dispatch_summary"]["energy_balance_residual_mwh"]) < 1e-12
    assert abs(res_full["gfm_dispatch_summary"]["energy_balance_residual_mwh"]) < 1e-12

    # Case C: 4-step negative-price cycling
    res_4 = calculate_grid_forming_bess(
        {
            "prices_eur_per_mwh": [-100.0, -100.0, -100.0, -100.0],
            "dt_hours": 1.0,
            "p_rated_mw": 100.0,
            "e_capacity_mwh": 100.0,
            "eta_charge": 0.9,
            "eta_discharge": 0.9,
            "soc_min": 0.0,
            "soc_max": 1.0,
            "soc_init": 0.9,
            "p_headroom_mw": 10.0,
            "soc_reserve_lo": 0.1,
            "soc_reserve_hi": 0.1,
        }
    )
    assert res_4["gfl_arbitrage_revenue_eur"] == pytest.approx(4700.0, abs=1e-9)
    assert res_4["gfm_arbitrage_revenue_eur"] == pytest.approx(
        2.0 * 1688.888888888889, rel=1e-6
    )
    assert abs(res_4["gfl_dispatch_summary"]["energy_balance_residual_mwh"]) < 1e-12
    assert abs(res_4["gfm_dispatch_summary"]["energy_balance_residual_mwh"]) < 1e-12


def test_pwl_dp_matches_exact_milp_and_concave_slope_trick() -> None:
    """PWL upper-envelope DP matches exact single-mode MILP and concave Slope-Trick fast path."""
    import numpy as np
    from scipy.optimize import (  # type: ignore[import-untyped]
        Bounds,
        LinearConstraint,
        milp,
    )

    def _milp_single_mode_optimum(
        prices: list[float],
        dt: float,
        p_lim: float,
        e_cap: float,
        eta_c: float,
        eta_d: float,
        deg: float,
        soc_lo: float,
        soc_hi: float,
        soc_init: float,
    ) -> float:
        n = len(prices)
        c_obj = np.zeros(3 * n)
        for t, price in enumerate(prices):
            c_obj[t] = price * dt
            c_obj[n + t] = -(price - deg) * dt
        integrality = np.array([0] * n + [0] * n + [1] * n)
        lb = np.zeros(3 * n)
        ub = np.array([p_lim] * n + [p_lim] * n + [1.0] * n)
        a_rows: list[Any] = []
        cl: list[float] = []
        cu: list[float] = []
        for t in range(n):
            r_chg = np.zeros(3 * n)
            r_chg[t] = 1.0
            r_chg[2 * n + t] = -p_lim
            a_rows.append(r_chg)
            cl.append(-np.inf)
            cu.append(0.0)
            r_dis = np.zeros(3 * n)
            r_dis[n + t] = 1.0
            r_dis[2 * n + t] = p_lim
            a_rows.append(r_dis)
            cl.append(-np.inf)
            cu.append(p_lim)
        e_init = soc_init * e_cap
        for t in range(n):
            r_soc = np.zeros(3 * n)
            for k in range(t + 1):
                r_soc[k] = eta_c * dt
                r_soc[n + k] = -dt / eta_d
            a_rows.append(r_soc)
            cl.append(soc_lo * e_cap - e_init)
            cu.append(soc_hi * e_cap - e_init)
        sol = milp(
            c=c_obj,
            integrality=integrality,
            bounds=Bounds(lb, ub),
            constraints=LinearConstraint(np.array(a_rows), cl, cu),
            options={"mip_rel_gap": 0.0},
        )
        assert sol.success
        return float(-sol.fun)

    rng = random.Random(25413)
    for trial in range(35):
        n_steps = rng.randint(2, 16)
        dt_h = rng.choice([0.25, 0.5, 1.0])
        if trial % 3 == 0:
            prices = [rng.uniform(-160.0, -5.0) for _ in range(n_steps)]
        elif trial % 3 == 1:
            prices = [rng.uniform(-120.0, 140.0) for _ in range(n_steps)]
        else:
            prices = [
                rng.choice([-100.0, -40.0, 0.0, 50.0, 120.0]) for _ in range(n_steps)
            ]
        p_rated = rng.uniform(20.0, 150.0)
        e_cap = p_rated * rng.uniform(0.5, 4.0)
        eta_c = rng.uniform(0.82, 0.99)
        eta_d = rng.uniform(0.82, 0.99)
        deg = rng.choice([0.0, rng.uniform(0.5, 12.0)])
        soc_min = rng.uniform(0.0, 0.15)
        soc_max = rng.uniform(0.85, 1.0)
        res_lo = rng.uniform(0.0, 0.15)
        res_hi = rng.uniform(0.0, 0.15)
        soc_lo_gfm = soc_min + res_lo
        soc_hi_gfm = soc_max - res_hi
        soc_init = rng.choice(
            [soc_lo_gfm, soc_hi_gfm, rng.uniform(soc_lo_gfm, soc_hi_gfm)]
        )
        p_hr = rng.uniform(0.05 * p_rated, 0.5 * p_rated)

        res = calculate_grid_forming_bess(
            {
                "prices_eur_per_mwh": prices,
                "dt_hours": dt_h,
                "p_rated_mw": p_rated,
                "e_capacity_mwh": e_cap,
                "eta_charge": eta_c,
                "eta_discharge": eta_d,
                "degradation_eur_per_mwh": deg,
                "soc_min": soc_min,
                "soc_max": soc_max,
                "soc_init": soc_init,
                "p_headroom_mw": p_hr,
                "soc_reserve_lo": res_lo,
                "soc_reserve_hi": res_hi,
                "include_timeseries": True,
            }
        )

        milp_gfl = _milp_single_mode_optimum(
            prices, dt_h, p_rated, e_cap, eta_c, eta_d, deg, soc_min, soc_max, soc_init
        )
        milp_gfm = _milp_single_mode_optimum(
            prices,
            dt_h,
            p_rated - p_hr,
            e_cap,
            eta_c,
            eta_d,
            deg,
            soc_lo_gfm,
            soc_hi_gfm,
            soc_init,
        )

        assert res["gfl_arbitrage_revenue_eur"] == pytest.approx(milp_gfl, abs=1e-6)
        assert res["gfm_arbitrage_revenue_eur"] == pytest.approx(milp_gfm, abs=1e-6)
        assert (
            res["gfl_arbitrage_revenue_eur"] >= res["gfm_arbitrage_revenue_eur"] - 1e-6
        )

        # Verify timeseries dispatch reconciles revenue & respects single-mode + bounds
        for key, summary_key, p_lim in [
            ("gfl_dispatch_mw", "gfl_dispatch_summary", p_rated),
            ("gfm_dispatch_mw", "gfm_dispatch_summary", p_rated - p_hr),
        ]:
            dispatch = res["timeseries"][key]
            reconciled_rev = math.fsum(
                (price - deg) * (p_mw * dt_h) if p_mw > 0.0 else price * (p_mw * dt_h)
                for price, p_mw in zip(prices, dispatch, strict=True)
            )
            summary = res[summary_key]
            expected_rev = (
                summary["gross_energy_revenue_eur"] - summary["degradation_cost_eur"]
            )
            assert reconciled_rev == pytest.approx(expected_rev, abs=1e-8)
            assert abs(summary["energy_balance_residual_mwh"]) < 1e-10
            assert all(abs(p_mw) <= p_lim + 1e-8 for p_mw in dispatch)

    # Cross-check: PWL DP agrees with concave Slope-Trick fast path on positive-price trials
    for _ in range(20):
        n_steps = rng.randint(6, 48)
        dt_h = rng.choice([0.25, 1.0])
        prices = [rng.uniform(0.0, 200.0) for _ in range(n_steps)]
        p_lim = rng.uniform(20.0, 120.0)
        e_cap = p_lim * rng.uniform(1.0, 4.0)
        eta_c = rng.uniform(0.85, 1.0)
        eta_d = rng.uniform(0.85, 1.0)
        deg = rng.uniform(0.0, 10.0)
        soc_lo = 0.1
        soc_hi = 0.9
        soc_init = rng.uniform(soc_lo, soc_hi)

        fast_res = gfm_mod._solve_exact_arbitrage(
            prices,
            dt_hours=dt_h,
            p_limit_mw=p_lim,
            e_capacity_mwh=e_cap,
            eta_charge=eta_c,
            eta_discharge=eta_d,
            degradation_eur_per_mwh=deg,
            soc_lo=soc_lo,
            soc_hi=soc_hi,
            soc_init=soc_init,
            include_timeseries=False,
        )
        pwl_res = gfm_mod._solve_exact_arbitrage_pwl(
            prices,
            dt_hours=dt_h,
            p_limit_mw=p_lim,
            e_capacity_mwh=e_cap,
            eta_charge=eta_c,
            eta_discharge=eta_d,
            degradation_eur_per_mwh=deg,
            soc_lo=soc_lo,
            soc_hi=soc_hi,
            soc_init=soc_init,
            include_timeseries=False,
        )
        assert pwl_res.revenue_eur == pytest.approx(fast_res.revenue_eur, abs=1e-7)
        assert abs(pwl_res.energy_balance_residual_mwh) < 1e-10


def test_full_reserve_tiny_usable_cap_and_micro_scale_bess_no_crash() -> None:
    """100%-reserved float-residue band (1e-15 < usable_cap <= 1e-12) and micro BESS never crash."""
    # Exact Defect 1 reproducer: (0.9 - 0.7) - 0.2 = 5.55e-17 -> usable_cap ≈ 2.84e-14
    res = calculate_grid_forming_bess(
        {
            "prices_eur_per_mwh": [-100.0, -100.0],
            "e_capacity_mwh": 400.0,
            "soc_min": 0.0,
            "soc_max": 0.9,
            "soc_reserve_lo": 0.2,
            "soc_reserve_hi": 0.7,
            "soc_init": 0.2,
            "include_timeseries": True,
        }
    )
    assert res["gfl_arbitrage_revenue_eur"] > 0.0
    assert res["gfm_arbitrage_revenue_eur"] == 0.0
    assert res["timeseries"]["gfm_dispatch_mw"] == [0.0, 0.0]
    assert res["timeseries"]["gfm_soc"] == [0.2, 0.2]
    assert abs(res["gfl_dispatch_summary"]["energy_balance_residual_mwh"]) < 1e-12
    assert abs(res["gfm_dispatch_summary"]["energy_balance_residual_mwh"]) < 1e-12

    # Direct PWL solver defensive guard on sub-1e-12 and zero usable_cap
    for soc_hi in (0.9 - 0.7, 0.2):
        direct = gfm_mod._solve_exact_arbitrage_pwl(
            [-100.0, -100.0],
            dt_hours=1.0,
            p_limit_mw=80.0,
            e_capacity_mwh=400.0,
            eta_charge=0.95,
            eta_discharge=0.95,
            degradation_eur_per_mwh=0.0,
            soc_lo=0.2,
            soc_hi=soc_hi,
            soc_init=0.2,
            include_timeseries=True,
        )
        assert math.isfinite(direct.revenue_eur)
        assert abs(direct.energy_balance_residual_mwh) < 1e-12

    # Micro-scale BESS (1 Wh = 1e-6 MWh and 1 mWh = 1e-9 MWh) scale linearly under negative prices
    micro_revs: list[float] = []
    for e_cap in (1e-6, 1e-9):
        m_res = calculate_grid_forming_bess(
            {
                "prices_eur_per_mwh": [-100.0, 50.0, -80.0, 120.0],
                "p_rated_mw": e_cap,
                "e_capacity_mwh": e_cap,
                "p_headroom_mw": 0.2 * e_cap,
                "soc_min": 0.1,
                "soc_max": 0.9,
                "soc_reserve_lo": 0.05,
                "soc_reserve_hi": 0.05,
                "soc_init": 0.5,
            }
        )
        assert (
            m_res["gfl_arbitrage_revenue_eur"]
            > m_res["gfm_arbitrage_revenue_eur"]
            > 0.0
        )
        assert abs(m_res["gfl_dispatch_summary"]["energy_balance_residual_mwh"]) < 1e-15
        assert abs(m_res["gfm_dispatch_summary"]["energy_balance_residual_mwh"]) < 1e-15
        micro_revs.append(m_res["gfl_arbitrage_revenue_eur"])
    assert micro_revs[1] == pytest.approx(micro_revs[0] * 1e-3, rel=1e-9)

    # Sub-tolerance pico-MWh capacity short-circuits cleanly to zero
    pico_res = calculate_grid_forming_bess(
        {
            "prices_eur_per_mwh": [-100.0, -100.0],
            "p_rated_mw": 1e-13,
            "e_capacity_mwh": 1e-13,
            "p_headroom_mw": 0.0,
            "soc_min": 0.1,
            "soc_max": 0.9,
            "soc_reserve_lo": 0.0,
            "soc_reserve_hi": 0.0,
            "soc_init": 0.5,
        }
    )
    assert pico_res["gfl_arbitrage_revenue_eur"] == 0.0
    assert pico_res["gfm_arbitrage_revenue_eur"] == 0.0


def test_compress_pwl_and_sustained_negative_price_15min_runtime_bounds() -> None:
    """PWL vertex compression & sustained 168h/long-horizon 15-min negative prices stay fast and exact."""
    # Direct unit test of _compress_pwl: passthrough <= budget, deterministic reduction > budget
    cap = 100.0
    pts_small = [(0.0, 0.0), (50.0, 10.0), (cap, 5.0)]
    assert gfm_mod._compress_pwl(pts_small, cap, max_points=8) == pts_small

    pts_dense = [
        (cap * i / 400.0, math.sin(2.0 * math.pi * i / 400.0) * 50.0)
        for i in range(401)
    ]
    reduced_a = gfm_mod._compress_pwl(pts_dense, cap, max_points=32)
    reduced_b = gfm_mod._compress_pwl(pts_dense, cap, max_points=32)
    assert reduced_a == reduced_b
    assert len(reduced_a) == 32
    assert reduced_a[0] == (0.0, pts_dense[0][1])
    assert reduced_a[-1] == (cap, pts_dense[-1][1])
    assert all(reduced_a[i][0] < reduced_a[i + 1][0] for i in range(len(reduced_a) - 1))

    # Sustained 168h (672 steps, 15-min) negative-price runs for 4h and 10h BESS
    scenarios = [
        (42, -150.0, -5.0, 672, 0.25, 100.0, 400.0, 20.0, 727500.261671),
        (42, -100.0, -50.0, 672, 0.25, 10.0, 100.0, 2.0, 34417.708254),
    ]
    for seed, p_lo, p_hi, n_steps, dt_h, p_mw, e_mwh, p_hr, milp_gfl_ref in scenarios:
        rng = random.Random(seed)
        prices = [rng.uniform(p_lo, p_hi) for _ in range(n_steps)]
        t0 = time.perf_counter()
        res = calculate_grid_forming_bess(
            {
                "prices_eur_per_mwh": prices,
                "dt_hours": dt_h,
                "p_rated_mw": p_mw,
                "e_capacity_mwh": e_mwh,
                "eta_charge": 0.91,
                "eta_discharge": 0.93,
                "soc_min": 0.1,
                "soc_max": 0.9,
                "soc_init": 0.5,
                "p_headroom_mw": p_hr,
                "soc_reserve_lo": 0.05,
                "soc_reserve_hi": 0.05,
                "include_timeseries": True,
            }
        )
        elapsed = time.perf_counter() - t0
        assert elapsed < 15.0, f"168h negative-price run took {elapsed:.2f}s"
        assert res["gfl_arbitrage_revenue_eur"] == pytest.approx(milp_gfl_ref, rel=1e-6)
        assert (
            res["gfl_arbitrage_revenue_eur"] >= res["gfm_arbitrage_revenue_eur"] - 1e-8
        )
        assert abs(res["gfl_dispatch_summary"]["energy_balance_residual_mwh"]) < 1e-9
        assert abs(res["gfm_dispatch_summary"]["energy_balance_residual_mwh"]) < 1e-9

        ts = res["timeseries"]
        for d_key, s_key, p_lim, s_lo, s_hi, rev_key in [
            ("gfl_dispatch_mw", "gfl_soc", p_mw, 0.1, 0.9, "gfl_arbitrage_revenue_eur"),
            (
                "gfm_dispatch_mw",
                "gfm_soc",
                p_mw - p_hr,
                0.15,
                0.85,
                "gfm_arbitrage_revenue_eur",
            ),
        ]:
            dispatch = ts[d_key]
            socs = ts[s_key]
            assert all(abs(p_val) <= p_lim + 1e-8 for p_val in dispatch)
            assert all(s_lo - 1e-9 <= s_val <= s_hi + 1e-9 for s_val in socs)
            reconciled = math.fsum(
                price * (p_val * dt_h)
                for price, p_val in zip(prices, dispatch, strict=True)
            )
            assert reconciled == pytest.approx(res[rev_key], abs=1e-7)

    # Long-horizon 2,000-step 15-min & 8,760h hourly negative-price + adversarial drift runs
    rng_long = random.Random(42)
    prices_2000 = [rng_long.uniform(-150.0, -5.0) for _ in range(2000)]
    t0 = time.perf_counter()
    res_2000 = calculate_grid_forming_bess(
        {
            "prices_eur_per_mwh": prices_2000,
            "dt_hours": 0.25,
            "p_rated_mw": 100.0,
            "e_capacity_mwh": 400.0,
            "eta_charge": 0.91,
            "eta_discharge": 0.93,
            "soc_min": 0.1,
            "soc_max": 0.9,
            "soc_init": 0.5,
            "p_headroom_mw": 20.0,
            "soc_reserve_lo": 0.05,
            "soc_reserve_hi": 0.05,
        }
    )
    assert time.perf_counter() - t0 < 20.0
    assert (
        res_2000["gfl_arbitrage_revenue_eur"]
        > res_2000["gfm_arbitrage_revenue_eur"]
        > 0.0
    )
    assert abs(res_2000["gfl_dispatch_summary"]["energy_balance_residual_mwh"]) < 1e-9
    assert abs(res_2000["gfm_dispatch_summary"]["energy_balance_residual_mwh"]) < 1e-9

    # Adversarial monotone-drift 10h negative prices (actively exercises _compress_pwl)
    drift_prices = [-50.0 - 0.1 * i for i in range(672)]
    t0 = time.perf_counter()
    res_drift = calculate_grid_forming_bess(
        {
            "prices_eur_per_mwh": drift_prices,
            "dt_hours": 0.25,
            "p_rated_mw": 10.0,
            "e_capacity_mwh": 100.0,
            "eta_charge": 0.91,
            "eta_discharge": 0.93,
            "soc_min": 0.1,
            "soc_max": 0.9,
            "soc_init": 0.5,
            "p_headroom_mw": 2.0,
            "soc_reserve_lo": 0.05,
            "soc_reserve_hi": 0.05,
        }
    )
    assert time.perf_counter() - t0 < 30.0
    assert (
        res_drift["gfl_arbitrage_revenue_eur"]
        > res_drift["gfm_arbitrage_revenue_eur"]
        > 0.0
    )
    assert abs(res_drift["gfl_dispatch_summary"]["energy_balance_residual_mwh"]) < 1e-9
    assert abs(res_drift["gfm_dispatch_summary"]["energy_balance_residual_mwh"]) < 1e-9


def test_headroom_edge_cases_and_breakeven_tariff_identities() -> None:
    """Zero headroom, 100% headroom, SoC-only headroom, and break-even tariff identity."""
    prices = [20.0, 80.0, 15.0, 95.0, 30.0, 70.0]

    # Zero headroom -> zero opportunity cost
    zero_hr = calculate_grid_forming_bess(
        {
            "prices_eur_per_mwh": prices,
            "p_headroom_mw": 0.0,
            "soc_reserve_lo": 0.0,
            "soc_reserve_hi": 0.0,
        }
    )
    assert zero_hr["headroom_opportunity_cost_eur"] == 0.0
    assert zero_hr["breakeven_tariff_eur_per_mw_h"] == 0.0
    assert zero_hr["breakeven_tariff_eur_per_mvas_h"] == 0.0

    # 100% power headroom -> zero GFM arbitrage, pure stability-service revenue
    full_hr = calculate_grid_forming_bess(
        {
            "prices_eur_per_mwh": prices,
            "p_rated_mw": 100.0,
            "p_headroom_mw": 100.0,
            "gfm_tariff_eur_per_mw_h": 15.0,
            "include_timeseries": True,
        }
    )
    assert full_hr["gfm_arbitrage_revenue_eur"] == 0.0
    assert full_hr["gfm_stability_service_revenue_eur"] == pytest.approx(
        100.0 * 15.0 * 6.0
    )
    assert full_hr["timeseries"]["gfm_dispatch_mw"] == [0.0] * 6

    # SoC-only headroom (p_headroom_mw=0, soc_reserve > 0) with h_vsm=0 -> both breakevens None
    soc_only = calculate_grid_forming_bess(
        {
            "prices_eur_per_mwh": prices,
            "p_headroom_mw": 0.0,
            "h_vsm_s": 0.0,
            "soc_reserve_lo": 0.2,
            "soc_reserve_hi": 0.2,
        }
    )
    assert soc_only["headroom_opportunity_cost_eur"] > 0.0
    assert soc_only["breakeven_tariff_eur_per_mw_h"] is None
    assert soc_only["breakeven_tariff_eur_per_mvas_h"] is None

    # Exact break-even tariff identity for BOTH €/MW/h and €/MVA·s/h
    base_params: dict[str, Any] = {
        "prices_eur_per_mwh": prices,
        "p_rated_mw": 100.0,
        "e_capacity_mwh": 400.0,
        "h_vsm_s": 6.0,
        "p_headroom_mw": 25.0,
        "soc_reserve_lo": 0.05,
        "soc_reserve_hi": 0.05,
    }
    base = calculate_grid_forming_bess(base_params)
    be_mw = base["breakeven_tariff_eur_per_mw_h"]
    be_mvas = base["breakeven_tariff_eur_per_mvas_h"]
    assert be_mw is not None and be_mw > 0.0
    assert be_mvas is not None and be_mvas > 0.0

    check_mw = calculate_grid_forming_bess(
        {**base_params, "gfm_tariff_eur_per_mw_h": be_mw}
    )
    assert check_mw["net_gfm_value_delta_eur"] == pytest.approx(0.0, abs=1e-9)

    check_mvas = calculate_grid_forming_bess(
        {**base_params, "gfm_tariff_eur_per_mvas_h": be_mvas}
    )
    assert check_mvas["net_gfm_value_delta_eur"] == pytest.approx(0.0, abs=1e-9)


def _synthetic_annual_prices(n_steps: int, dt_hours: float) -> list[float]:
    """Deterministic multi-harmonic European wholesale price series."""
    prices: list[float] = []
    for i in range(n_steps):
        hour = i * dt_hours
        daily = 42.0 * math.sin(2.0 * math.pi * (hour - 8.0) / 24.0)
        semi = 18.0 * math.sin(4.0 * math.pi * (hour - 16.0) / 24.0)
        seasonal = 15.0 * math.cos(2.0 * math.pi * hour / 8760.0)
        prices.append(65.0 + daily + semi + seasonal)
    return prices


@pytest.mark.parametrize(
    ("n_steps", "dt_hours"),
    [
        (8760, 1.0),
        (35040, 0.25),
    ],
)
def test_full_year_8760h_and_35040_step_zero_drift_100mw_400mwh(
    n_steps: int, dt_hours: float
) -> None:
    """100 MW / 400 MWh full-year runs (8,760h & 35,040 steps) maintain zero-drift energy balance."""
    prices = _synthetic_annual_prices(n_steps, dt_hours)
    res = calculate_grid_forming_bess(
        {
            "prices_eur_per_mwh": prices,
            "dt_hours": dt_hours,
            "p_rated_mw": 100.0,
            "e_capacity_mwh": 400.0,
            "s_inv_mva": 105.0,
            "h_vsm_s": 6.0,
            "eta_charge": 0.94,
            "eta_discharge": 0.94,
            "degradation_eur_per_mwh": 2.5,
            "soc_min": 0.10,
            "soc_max": 0.90,
            "soc_init": 0.50,
            "p_headroom_mw": 20.0,
            "soc_reserve_lo": 0.05,
            "soc_reserve_hi": 0.05,
            "gfm_tariff_eur_per_mw_h": 6.0,
            "frequency_event": {
                "s_sys_mva": 2000.0,
                "h_sys_s": 3.0,
                "delta_p_mw": -150.0,
                "duration_s": 10.0,
                "dt_s": 0.02,
            },
            "weak_grid": {
                "s_sc_mva": 180.0,
            },
        }
    )
    assert res["n_steps"] == n_steps
    assert res["total_hours"] == pytest.approx(8760.0)
    assert res["gfl_arbitrage_revenue_eur"] > res["gfm_arbitrage_revenue_eur"] > 0.0
    assert res["headroom_opportunity_cost_eur"] > 0.0
    assert res["min_guaranteed_power_headroom_mw"] >= 20.0 - 1e-9
    assert res["min_guaranteed_soc_reserve_lo"] >= 0.05 - 1e-9
    assert res["min_guaranteed_soc_reserve_hi"] >= 0.05 - 1e-9

    # Zero-drift math.fsum energy conservation at 100 MW / 400 MWh scale
    assert abs(res["gfl_dispatch_summary"]["energy_balance_residual_mwh"]) < 1e-9
    assert abs(res["gfm_dispatch_summary"]["energy_balance_residual_mwh"]) < 1e-9

    # Integrated sub-analyses populated
    assert res["frequency_event_comparison"]["gfm_dominates_rocof"] is True
    assert res["weak_grid_screening"]["is_weak_grid"] is True


# ---------------------------------------------------------------------------
# 6. 220 Randomized Fuzz Trials (Physics, Clamping, Energy, Break-Even)
# ---------------------------------------------------------------------------


def test_randomized_fuzz_120_frequency_transient_trials() -> None:
    """120 randomized transient trials verify clamping, energy reserve, and GFM dominance."""
    rng = random.Random(25401)
    for _ in range(120):
        f_nom = rng.choice([50.0, 60.0])
        s_sys = rng.uniform(800.0, 5000.0)
        h_sys = rng.uniform(1.5, 6.0)
        d_sys = rng.uniform(0.5, 2.5)
        k_gov = rng.uniform(5.0, 25.0)
        t_gov = rng.choice([0.0, rng.uniform(0.5, 5.0)])
        p_rated = rng.uniform(20.0, 250.0)
        s_inv = p_rated * rng.uniform(1.0, 1.15)
        h_vsm = rng.uniform(1.0, 12.0)
        d_vsm = rng.uniform(5.0, 35.0)
        i_max = rng.uniform(1.05, 1.4)
        q_pre = rng.uniform(-0.3, 0.3) * s_inv
        p_ceil = math.sqrt(max(0.0, (i_max * s_inv) ** 2 - q_pre**2))
        p_pre = rng.uniform(-0.6, 0.6) * min(p_rated, p_ceil)
        e_res_up = rng.uniform(0.02, 20.0)
        e_res_dn = rng.uniform(0.02, 20.0)
        sign = rng.choice([-1.0, 1.0])
        delta_p = sign * rng.uniform(15.0, 0.15 * s_sys)

        params: dict[str, Any] = {
            "f_nom_hz": f_nom,
            "s_sys_mva": s_sys,
            "h_sys_s": h_sys,
            "d_sys_pu": d_sys,
            "k_gov_pu": k_gov,
            "t_gov_s": t_gov,
            "p_rated_mw": p_rated,
            "s_inv_mva": s_inv,
            "h_vsm_s": h_vsm,
            "d_vsm_pu": d_vsm,
            "i_max_pu": i_max,
            "p_pre_mw": p_pre,
            "q_pre_mvar": q_pre,
            "e_reserve_mwh": e_res_up,
            "e_reserve_down_mwh": e_res_dn,
            "t_delay_gfl_s": rng.uniform(0.1, 0.4),
            "t_ramp_gfl_s": rng.uniform(0.2, 0.8),
            "delta_p_mw": delta_p,
            "dt_s": 0.02,
            "duration_s": 8.0,
        }
        cmp_res = compare_gfm_vs_gfl(params)
        gfm = cmp_res["gfm"]
        gfl = cmp_res["gfl"]

        for res in (gfm, gfl):
            assert abs(res["bess_peak_total_p_mw"]) <= p_ceil + 1e-8
            assert res["e_delivered_mwh"] <= e_res_up + 1e-9
            assert -res["e_delivered_mwh"] <= e_res_dn + 1e-9
            assert res["e_delivered_mwh"] == pytest.approx(
                res["e_discharged_mwh"] - res["e_absorbed_mwh"], abs=1e-11
            )
            assert res["f_nadir_hz"] <= f_nom + 1e-12
            assert res["f_zenith_hz"] >= f_nom - 1e-12

        # GFM initial RoCoF magnitude is always <= GFL initial RoCoF magnitude
        assert abs(gfm["rocof_initial_hz_per_s"]) <= (
            abs(gfl["rocof_initial_hz_per_s"]) + 1e-10
        )
        # When energy reserve is not exhausted, GFM dominates on 500 ms RoCoF
        if not gfm["energy_reserve_exhausted"]:
            assert cmp_res["gfm_dominates_rocof"] is True


def test_randomized_fuzz_100_arbitrage_co_valuation_trials() -> None:
    """100 randomized headroom co-valuation trials verify monotonicity, conservation, and break-even."""
    rng = random.Random(25402)
    for _ in range(100):
        n_steps = rng.randint(12, 96)
        dt_h = rng.choice([0.25, 0.5, 1.0])
        prices = [rng.uniform(-40.0, 220.0) for _ in range(n_steps)]
        p_rated = rng.uniform(10.0, 150.0)
        e_cap = p_rated * rng.uniform(1.0, 6.0)
        eta_c = rng.uniform(0.85, 1.0)
        eta_d = rng.uniform(0.85, 1.0)
        deg = rng.uniform(0.0, 10.0)
        soc_min = rng.uniform(0.0, 0.2)
        soc_max = rng.uniform(0.8, 1.0)
        band = soc_max - soc_min
        res_lo = rng.uniform(0.0, 0.35 * band)
        res_hi = rng.uniform(0.0, 0.35 * band)
        soc_lo_gfm = soc_min + res_lo
        soc_hi_gfm = soc_max - res_hi
        soc_init = rng.uniform(soc_lo_gfm, soc_hi_gfm)
        p_hr = rng.uniform(0.05 * p_rated, 0.8 * p_rated)
        h_vsm = rng.uniform(1.0, 10.0)

        base_params: dict[str, Any] = {
            "prices_eur_per_mwh": prices,
            "dt_hours": dt_h,
            "p_rated_mw": p_rated,
            "e_capacity_mwh": e_cap,
            "h_vsm_s": h_vsm,
            "eta_charge": eta_c,
            "eta_discharge": eta_d,
            "degradation_eur_per_mwh": deg,
            "soc_min": soc_min,
            "soc_max": soc_max,
            "soc_init": soc_init,
            "p_headroom_mw": p_hr,
            "soc_reserve_lo": res_lo,
            "soc_reserve_hi": res_hi,
            "include_timeseries": True,
        }
        res = calculate_grid_forming_bess(base_params)

        # Subset optimality theorem: GFM arbitrage <= GFL arbitrage
        assert (
            res["gfm_arbitrage_revenue_eur"] <= res["gfl_arbitrage_revenue_eur"] + 1e-8
        )
        assert res["headroom_opportunity_cost_eur"] >= 0.0

        # Zero-drift energy balance
        assert abs(res["gfl_dispatch_summary"]["energy_balance_residual_mwh"]) < 1e-9
        assert abs(res["gfm_dispatch_summary"]["energy_balance_residual_mwh"]) < 1e-9

        # Step-by-step headroom guarantee
        ts = res["timeseries"]
        p_avail = p_rated - p_hr
        for p_val, soc_val in zip(ts["gfm_dispatch_mw"], ts["gfm_soc"], strict=True):
            assert abs(p_val) <= p_avail + 1e-8
            assert soc_lo_gfm - 1e-9 <= soc_val <= soc_hi_gfm + 1e-9

        # Exact break-even tariff identity
        be_mw = res["breakeven_tariff_eur_per_mw_h"]
        assert be_mw is not None and be_mw >= 0.0
        res_be = calculate_grid_forming_bess(
            {
                **base_params,
                "gfm_tariff_eur_per_mw_h": be_mw,
                "include_timeseries": False,
            }
        )
        assert res_be["net_gfm_value_delta_eur"] == pytest.approx(0.0, abs=1e-7)


# ---------------------------------------------------------------------------
# 7. Exhaustive Validation & Purity Checks
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_val",
    [float("nan"), float("inf"), float("-inf"), True, False, "50", object()],
)
def test_validation_rejects_nan_inf_bool_and_non_numeric(bad_val: Any) -> None:
    """All numeric fields reject NaN, ±Inf, bool, and non-numeric types."""
    with pytest.raises(ValueError):
        simulate_gfm_frequency_event({"f_nom_hz": bad_val, "delta_p_mw": -50.0})
    with pytest.raises(ValueError):
        evaluate_weak_grid_scr({"s_sc_mva": bad_val, "p_der_mw": 100.0})
    with pytest.raises(ValueError):
        calculate_grid_forming_bess({"prices_eur_per_mwh": [50.0, bad_val]})


def test_validation_domain_boundaries() -> None:
    """Domain-specific invalid inputs raise descriptive ValueError."""
    # Non-mapping top-level inputs
    with pytest.raises(ValueError):
        simulate_gfm_frequency_event("not_a_dict")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        analytical_swing_response([])  # type: ignore[arg-type]

    # Invalid swing event parameters
    invalid_swing_cases: list[dict[str, Any]] = [
        {"control_mode": "invalid", "delta_p_mw": -50.0},
        {"f_nom_hz": 0.0, "delta_p_mw": -50.0},
        {"f_nom_hz": -50.0, "delta_p_mw": -50.0},
        {"s_sys_mva": 0.0, "delta_p_mw": -50.0},
        {"h_sys_s": 0.0, "delta_p_mw": -50.0},
        {"h_sys_s": -2.0, "delta_p_mw": -50.0},
        {"h_vsm_s": -1.0, "delta_p_mw": -50.0},
        {"d_sys_pu": -0.5, "delta_p_mw": -50.0},
        {"p_rated_mw": 100.0, "s_inv_mva": 80.0, "delta_p_mw": -50.0},
        {
            "p_rated_mw": 100.0,
            "i_max_pu": 1.0,
            "q_pre_mvar": 120.0,
            "delta_p_mw": -50.0,
        },
        {"p_rated_mw": 100.0, "i_max_pu": 1.1, "p_pre_mw": 115.0, "delta_p_mw": -50.0},
        {"delta_p_mw": -50.0, "dt_s": 10.0, "duration_s": 5.0},
        {"delta_p_mw": -50.0, "f_nadir_min_hz": 51.0, "f_zenith_max_hz": 50.5},
        {"delta_p_mw": -50.0, "include_timeseries": "yes"},
        {},  # missing required delta_p_mw
    ]
    for case in invalid_swing_cases:
        with pytest.raises(ValueError):
            simulate_gfm_frequency_event(case)

    # Invalid analytical times_s
    with pytest.raises(ValueError):
        analytical_swing_response({"delta_p_mw": -50.0, "times_s": [-1.0]})
    with pytest.raises(ValueError):
        analytical_swing_response({"delta_p_mw": -50.0, "times_s": []})

    # Invalid weak-grid SCR parameters
    invalid_scr_cases: list[dict[str, Any]] = [
        {"s_sc_mva": 0.0, "p_der_mw": 100.0},
        {"s_sc_mva": 200.0, "p_der_mw": 0.0},
        {"s_sc_mva": 200.0, "p_der_mw": 100.0, "s_inv_mva": 50.0},
        {"s_sc_mva": 200.0, "p_der_mw": 100.0, "colocated_ibrs": "bad"},
        {
            "s_sc_mva": 200.0,
            "p_der_mw": 100.0,
            "colocated_ibrs": [{"p_mw": 50.0, "interaction_factor": 1.5}],
        },
        {"p_der_mw": 100.0},  # missing s_sc_mva
    ]
    for case in invalid_scr_cases:
        with pytest.raises(ValueError):
            evaluate_weak_grid_scr(case)

    # Invalid arbitrage co-valuation parameters
    invalid_arb_cases: list[dict[str, Any]] = [
        {},  # missing prices_eur_per_mwh
        {"prices_eur_per_mwh": []},
        {"prices_eur_per_mwh": "123"},
        {"prices_eur_per_mwh": [50.0], "dt_hours": 0.0},
        {"prices_eur_per_mwh": [50.0], "p_rated_mw": 100.0, "s_inv_mva": 90.0},
        {"prices_eur_per_mwh": [50.0], "eta_charge": 0.0},
        {"prices_eur_per_mwh": [50.0], "eta_discharge": 1.1},
        {"prices_eur_per_mwh": [50.0], "soc_min": 0.8, "soc_max": 0.8},
        {
            "prices_eur_per_mwh": [50.0],
            "soc_min": 0.1,
            "soc_max": 0.9,
            "soc_reserve_lo": 0.5,
            "soc_reserve_hi": 0.5,
        },
        {
            "prices_eur_per_mwh": [50.0],
            "soc_min": 0.1,
            "soc_max": 0.9,
            "soc_reserve_lo": 0.2,
            "soc_reserve_hi": 0.2,
            "soc_init": 0.2,  # below soc_lo_gfm = 0.3
        },
        {"prices_eur_per_mwh": [50.0], "p_rated_mw": 100.0, "p_headroom_mw": 110.0},
    ]
    for case in invalid_arb_cases:
        with pytest.raises(ValueError):
            calculate_grid_forming_bess(case)


def test_module_purity_stdlib_only_and_zero_bare_sum() -> None:
    """Verify grid_forming_bess.py imports only allowed stdlib modules and has zero bare sum()."""
    source_path = Path(gfm_mod.__file__)
    tree = ast.parse(source_path.read_text(encoding="utf-8"))

    allowed_modules = {
        "__future__",
        "collections.abc",
        "dataclasses",
        "heapq",
        "math",
        "typing",
    }
    imported: set[str] = set()
    bare_sum_calls: list[int] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.module is not None:
                imported.add(node.module)
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id == "sum":
                bare_sum_calls.append(node.lineno)

    assert imported <= allowed_modules, (
        f"Unexpected imports: {imported - allowed_modules}"
    )
    assert bare_sum_calls == [], f"Found bare sum() calls at lines: {bare_sum_calls}"
