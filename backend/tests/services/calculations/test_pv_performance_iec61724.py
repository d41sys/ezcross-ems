"""Unit, annual-horizon, physics, and purity tests for IEC 61724-1 PV performance engine."""

from __future__ import annotations

import ast
import math
from pathlib import Path
from typing import Any

import pytest

from app.services.calculations.pv_performance_iec61724 import (
    compute_faiman_cell_temperature,
    compute_iec61724_yields_and_pr,
    compute_inverter_clipping,
    diagnose_pv_faults,
    evaluate_pv_performance,
)

_MODULE_PATH = (
    Path(__file__).resolve().parents[3]
    / "app"
    / "services"
    / "calculations"
    / "pv_performance_iec61724.py"
)


# ---------------------------------------------------------------------------
# Helpers for synthetic realistic PV datasets
# ---------------------------------------------------------------------------
def _make_clear_day_profile(
    *,
    n_steps: int = 24,
    peak_poa: float = 950.0,
    base_temp_c: float = 20.0,
    temp_swing_c: float = 6.0,
    wind_m_s: float = 2.0,
) -> tuple[list[float], list[float], list[float]]:
    """Generate a single-day bell-shaped POA irradiance, ambient temp, and wind."""
    poa: list[float] = []
    t_amb: list[float] = []
    wind: list[float] = []
    for i in range(n_steps):
        hour = (i / n_steps) * 24.0
        if 6.0 <= hour <= 18.0:
            g = peak_poa * math.sin(math.pi * (hour - 6.0) / 12.0)
        else:
            g = 0.0
        temp = base_temp_c + temp_swing_c * math.sin(math.pi * (hour - 9.0) / 12.0)
        poa.append(max(0.0, g))
        t_amb.append(temp)
        wind.append(wind_m_s)
    return poa, t_amb, wind


def _make_annual_profile(
    *,
    steps_per_day: int,
    p0_kwp: float = 100.0,
    nominal_pr: float = 0.84,
    inv_eff: float = 0.96,
) -> dict[str, Any]:
    """Generate a 365-day deterministic annual profile (8,760 or 35,040 steps)."""
    n_days = 365
    dt_hours = 24.0 / steps_per_day
    poa: list[float] = []
    t_amb: list[float] = []
    wind: list[float] = []
    for day in range(n_days):
        season = math.sin(2.0 * math.pi * (day - 80) / 365.0)
        peak_g = 620.0 + 360.0 * season
        mean_t = 12.0 + 11.0 * season
        for step in range(steps_per_day):
            hour = (step / steps_per_day) * 24.0
            if 6.0 <= hour <= 18.0:
                g = peak_g * math.sin(math.pi * (hour - 6.0) / 12.0)
            else:
                g = 0.0
            poa.append(max(0.0, g))
            t_amb.append(mean_t + 5.0 * math.sin(math.pi * (hour - 9.0) / 12.0))
            wind.append(1.5 + 1.0 * (step % 4) / 3.0)

    faiman = compute_faiman_cell_temperature(
        {
            "poa_irradiance_w_m2": poa,
            "ambient_temp_c": t_amb,
            "wind_speed_m_s": wind,
        }
    )
    f_temp: list[float] = faiman["thermal_derating_factor"]
    ac_power_kw = [
        p0_kwp * (g / 1000.0) * ft * nominal_pr for g, ft in zip(poa, f_temp)
    ]
    dc_power_kw = [p / inv_eff for p in ac_power_kw]
    return {
        "poa_irradiance_w_m2": poa,
        "ambient_temp_c": t_amb,
        "wind_speed_m_s": wind,
        "ac_power_kw": ac_power_kw,
        "dc_power_kw": dc_power_kw,
        "p0_kwp": p0_kwp,
        "dt_hours": dt_hours,
        "inverter_efficiency": inv_eff,
    }


# ---------------------------------------------------------------------------
# 1. Faiman / IEC 61853 Cell Temperature & Thermal Derating
# ---------------------------------------------------------------------------
def test_faiman_exact_values_and_wind_cooling() -> None:
    """Exact Faiman cell temperature formula and monotonic wind cooling."""
    res_still = compute_faiman_cell_temperature(
        {
            "poa_irradiance_w_m2": [1000.0],
            "ambient_temp_c": [25.0],
        }
    )
    res_breeze = compute_faiman_cell_temperature(
        {
            "poa_irradiance_w_m2": [1000.0],
            "ambient_temp_c": [25.0],
            "wind_speed_m_s": [1.0],
        }
    )
    res_windy = compute_faiman_cell_temperature(
        {
            "poa_irradiance_w_m2": [1000.0],
            "ambient_temp_c": [25.0],
            "wind_speed_m_s": [5.0],
        }
    )

    assert res_still["cell_temp_c"][0] == pytest.approx(25.0 + 1000.0 / 25.0, rel=1e-12)
    assert res_breeze["cell_temp_c"][0] == pytest.approx(
        25.0 + 1000.0 / (25.0 + 6.84 * 1.0), rel=1e-12
    )
    assert res_windy["cell_temp_c"][0] == pytest.approx(
        25.0 + 1000.0 / (25.0 + 6.84 * 5.0), rel=1e-12
    )
    assert (
        res_windy["cell_temp_c"][0]
        < res_breeze["cell_temp_c"][0]
        < res_still["cell_temp_c"][0]
    )

    expected_ft_breeze = 1.0 + (-0.0035) * (res_breeze["cell_temp_c"][0] - 25.0)
    assert res_breeze["thermal_derating_factor"][0] == pytest.approx(
        expected_ft_breeze, rel=1e-12
    )
    assert res_breeze["peak_cell_temp_c"] == res_breeze["cell_temp_c"][0]
    assert res_breeze["weighted_avg_cell_temp_c"] == pytest.approx(
        res_breeze["cell_temp_c"][0], rel=1e-12
    )


def test_faiman_nighttime_zero_poa_and_cold_boost_and_clamping() -> None:
    """POA=0 -> T_cell == T_amb; cold boosts f_temp > 1; extreme heat clamps >= 0."""
    night = compute_faiman_cell_temperature(
        {
            "poa_irradiance_w_m2": [0.0, 0.0, 0.0],
            "ambient_temp_c": [-10.0, 0.0, 15.0],
            "wind_speed_m_s": [0.0, 3.0, 10.0],
        }
    )
    assert night["cell_temp_c"] == [-10.0, 0.0, 15.0]
    assert night["weighted_avg_cell_temp_c"] is None
    assert night["weighted_thermal_derating_factor"] is None
    assert night["thermal_derating_factor"][0] > 1.0  # -10 degC cold boost

    extreme = compute_faiman_cell_temperature(
        {
            "poa_irradiance_w_m2": [1000.0],
            "ambient_temp_c": [200.0],
            "u0": 10.0,
            "u1": 0.0,
            "gamma_per_c": -0.01,
            "t_ref_c": 25.0,
        }
    )
    assert extreme["thermal_derating_factor"] == [0.0]


# ---------------------------------------------------------------------------
# 2. IEC 61724-1:2021 Yields, Conservation & PR / PR'_STC / PR'_annual
# ---------------------------------------------------------------------------
def test_iec61724_24h_exact_yields_and_conservation() -> None:
    """Verify IEC 61724-1 Y_r, Y_a, Y_f, L_c, L_s, PR and conservation on 24h day."""
    poa, t_amb, wind = _make_clear_day_profile(n_steps=24)
    p0_kwp = 50.0
    dt_hours = 1.0
    inv_eff = 0.96

    faiman = compute_faiman_cell_temperature(
        {
            "poa_irradiance_w_m2": poa,
            "ambient_temp_c": t_amb,
            "wind_speed_m_s": wind,
        }
    )
    dc_energy = [
        p0_kwp * (g / 1000.0) * ft * 0.88 * dt_hours
        for g, ft in zip(poa, faiman["thermal_derating_factor"])
    ]
    ac_energy = [e * inv_eff for e in dc_energy]

    res = compute_iec61724_yields_and_pr(
        {
            "poa_irradiance_w_m2": poa,
            "ac_energy_kwh": ac_energy,
            "dc_energy_kwh": dc_energy,
            "p0_kwp": p0_kwp,
            "dt_hours": dt_hours,
            "ambient_temp_c": t_amb,
            "wind_speed_m_s": wind,
            "inverter_efficiency": inv_eff,
        }
    )

    assert res["yield_conservation_ok"] is True
    assert res["yield_conservation_residual_h"] < 1e-12
    assert math.isclose(
        res["reference_yield_h"],
        math.fsum([res["final_yield_h"], res["capture_loss_h"], res["system_loss_h"]]),
        rel_tol=1e-12,
        abs_tol=1e-12,
    )
    assert res["dc_energy_inferred"] is False
    assert res["pr_stc_corrected"] == pytest.approx(0.88 * inv_eff, rel=1e-12)
    assert res["pr_annual_corrected"] == pytest.approx(
        res["performance_ratio"], rel=1e-12
    )

    # Inferred DC path using ac_power_kw must match explicit DC with same inv_eff
    res_inferred = compute_iec61724_yields_and_pr(
        {
            "poa_irradiance_w_m2": poa,
            "ac_power_kw": ac_energy,  # dt_hours == 1.0
            "p0_kwp": p0_kwp,
            "dt_hours": dt_hours,
            "ambient_temp_c": t_amb,
            "wind_speed_m_s": wind,
            "inverter_efficiency": inv_eff,
        }
    )
    assert res_inferred["dc_energy_inferred"] is True
    assert res_inferred["array_yield_h"] == pytest.approx(
        res["array_yield_h"], rel=1e-12
    )
    assert res_inferred["capture_loss_h"] == pytest.approx(
        res["capture_loss_h"], rel=1e-12
    )
    assert res_inferred["system_loss_h"] == pytest.approx(
        res["system_loss_h"], rel=1e-12
    )


def test_iec61724_pr_stc_temperature_invariance_cold_vs_hot_day() -> None:
    """Cold (5 C) vs hot (40 C) day: hot has lower raw PR, identical PR'_STC."""
    poa_cold, t_cold, wind = _make_clear_day_profile(
        n_steps=24, base_temp_c=5.0, temp_swing_c=3.0
    )
    poa_hot, t_hot, _ = _make_clear_day_profile(
        n_steps=24, base_temp_c=40.0, temp_swing_c=3.0
    )
    p0_kwp = 100.0
    true_stc_pr = 0.85
    site_annual_avg_t_cell = 35.0

    def _run_day(poa: list[float], t_amb: list[float]) -> dict[str, Any]:
        ft = compute_faiman_cell_temperature(
            {
                "poa_irradiance_w_m2": poa,
                "ambient_temp_c": t_amb,
                "wind_speed_m_s": wind,
            }
        )["thermal_derating_factor"]
        ac_kwh = [p0_kwp * (g / 1000.0) * f * true_stc_pr for g, f in zip(poa, ft)]
        return compute_iec61724_yields_and_pr(
            {
                "poa_irradiance_w_m2": poa,
                "ac_energy_kwh": ac_kwh,
                "p0_kwp": p0_kwp,
                "dt_hours": 1.0,
                "ambient_temp_c": t_amb,
                "wind_speed_m_s": wind,
                "annual_avg_cell_temp_c": site_annual_avg_t_cell,
            }
        )

    cold_res = _run_day(poa_cold, t_cold)
    hot_res = _run_day(poa_hot, t_hot)

    assert cold_res["performance_ratio"] is not None
    assert hot_res["performance_ratio"] is not None
    assert hot_res["performance_ratio"] < cold_res["performance_ratio"]

    assert cold_res["pr_stc_corrected"] == pytest.approx(true_stc_pr, rel=1e-12)
    assert hot_res["pr_stc_corrected"] == pytest.approx(true_stc_pr, rel=1e-12)
    assert math.isclose(
        cold_res["pr_stc_corrected"],
        hot_res["pr_stc_corrected"],
        rel_tol=1e-12,
        abs_tol=1e-12,
    )

    # With shared site annual_avg_cell_temp_c, PR'_annual also removes seasonal bias
    assert cold_res["pr_annual_corrected"] is not None
    assert hot_res["pr_annual_corrected"] is not None
    raw_gap = abs(cold_res["performance_ratio"] - hot_res["performance_ratio"])
    annual_pr_gap = abs(
        cold_res["pr_annual_corrected"] - hot_res["pr_annual_corrected"]
    )
    assert annual_pr_gap < raw_gap * 0.1


@pytest.mark.parametrize("steps_per_day", [24, 96])
def test_iec61724_annual_horizon_yield_conservation(
    steps_per_day: int,
) -> None:
    """Verify exact yield conservation on 8,760-step hourly and 35,040-step 15-min horizons."""
    profile = _make_annual_profile(steps_per_day=steps_per_day)
    assert len(profile["poa_irradiance_w_m2"]) == 365 * steps_per_day

    res = compute_iec61724_yields_and_pr(profile)
    assert res["yield_conservation_ok"] is True
    scale = max(1.0, abs(res["reference_yield_h"]))
    assert math.isclose(
        res["reference_yield_h"],
        math.fsum([res["final_yield_h"], res["capture_loss_h"], res["system_loss_h"]]),
        rel_tol=1e-9,
        abs_tol=1e-12 * scale,
    )
    assert res["pr_stc_corrected"] == pytest.approx(0.84, rel=1e-9)
    assert res["pr_annual_corrected"] == pytest.approx(
        res["performance_ratio"], rel=1e-9
    )


def test_iec61724_zero_irradiance_night_only_and_clamped_stc() -> None:
    """Night-only zero POA returns PR=None and conservation_ok=True."""
    res = compute_iec61724_yields_and_pr(
        {
            "poa_irradiance_w_m2": [0.0] * 12,
            "ac_energy_kwh": [0.0] * 12,
            "p0_kwp": 10.0,
            "dt_hours": 1.0,
            "ambient_temp_c": [8.0] * 12,
        }
    )
    assert res["reference_yield_h"] == 0.0
    assert res["final_yield_h"] == 0.0
    assert res["performance_ratio"] is None
    assert res["pr_stc_corrected"] is None
    assert res["pr_annual_corrected"] is None
    assert res["yield_conservation_ok"] is True

    # Extreme thermal clamping makes STC expected denominator 0 -> pr_stc_corrected=None
    clamped = compute_iec61724_yields_and_pr(
        {
            "poa_irradiance_w_m2": [1000.0],
            "ac_energy_kwh": [0.0],
            "p0_kwp": 10.0,
            "dt_hours": 1.0,
            "ambient_temp_c": [300.0],
            "gamma_per_c": -0.01,
        }
    )
    assert clamped["performance_ratio"] == 0.0
    assert clamped["pr_stc_corrected"] is None


# ---------------------------------------------------------------------------
# 3. Inverter Clipping
# ---------------------------------------------------------------------------
def test_inverter_clipping_exact_loss_and_dc_ac_ratio() -> None:
    """Exact clipped AC kW, loss kWh, percentage, count, and DC/AC ratio."""
    dc_power = [0.0, 50.0, 100.0, 120.0, 100.0, 40.0]
    res = compute_inverter_clipping(
        {
            "dc_power_kw": dc_power,
            "inverter_ac_rated_kw": 80.0,
            "inverter_efficiency": 0.95,
            "dt_hours": 0.5,
            "p0_kwp": 112.0,
        }
    )
    # unclipped: [0, 47.5, 95.0, 114.0, 95.0, 38.0]
    # clipped:   [0, 47.5, 80.0,  80.0, 80.0, 38.0]
    # loss kw:   [0,  0.0, 15.0,  34.0, 15.0,  0.0] -> sum=64 kW * 0.5 h = 32 kWh
    assert res["clipped_intervals"] == 3
    assert res["clipped_interval_indices"] == [2, 3, 4]
    assert res["clipping_loss_kwh"] == pytest.approx(32.0, rel=1e-12)
    unclipped_kwh = math.fsum(p * 0.95 * 0.5 for p in dc_power)
    assert res["clipping_loss_pct"] == pytest.approx(
        (32.0 / unclipped_kwh) * 100.0, rel=1e-12
    )
    assert res["dc_ac_ratio"] == pytest.approx(112.0 / 80.0, rel=1e-12)
    assert res["clipping_conservation_ok"] is True

    # Zero-generation & omitted p0_kwp
    zero_res = compute_inverter_clipping(
        {
            "dc_power_kw": [0.0, 0.0],
            "inverter_ac_rated_kw": 50.0,
            "dt_hours": 1.0,
        }
    )
    assert zero_res["clipping_loss_kwh"] == 0.0
    assert zero_res["clipping_loss_pct"] == 0.0
    assert zero_res["clipped_intervals"] == 0
    assert zero_res["dc_ac_ratio"] is None


# ---------------------------------------------------------------------------
# 4. Fault Diagnostics (normal, inverter_clipping, string_outage, soiling_drift)
# ---------------------------------------------------------------------------
def _expected_ac_series(
    poa: list[float],
    t_amb: list[float],
    wind: list[float],
    *,
    p0_kwp: float,
    nominal_pr: float = 0.85,
) -> list[float]:
    ft = compute_faiman_cell_temperature(
        {
            "poa_irradiance_w_m2": poa,
            "ambient_temp_c": t_amb,
            "wind_speed_m_s": wind,
        }
    )["thermal_derating_factor"]
    return [p0_kwp * (g / 1000.0) * f * nominal_pr for g, f in zip(poa, ft)]


def test_diagnose_normal_operation() -> None:
    """Healthy PV array produces primary_diagnosis='normal' and no flags."""
    poa, t_amb, wind = _make_clear_day_profile(n_steps=24)
    p0_kwp = 100.0
    expected = _expected_ac_series(poa, t_amb, wind, p0_kwp=p0_kwp)

    res = diagnose_pv_faults(
        {
            "poa_irradiance_w_m2": poa,
            "measured_ac_power_kw": expected,
            "p0_kwp": p0_kwp,
            "dt_hours": 1.0,
            "ambient_temp_c": t_amb,
            "wind_speed_m_s": wind,
            "inverter_ac_rated_kw": 110.0,
        }
    )
    assert res["fault_flags"] == []
    assert res["primary_diagnosis"] == "normal"
    assert res["unexplained_loss_kwh"] == pytest.approx(0.0, abs=1e-12)
    assert res["interval_pr_anomalies"] == []


def test_diagnose_inverter_clipping_without_false_string_outage() -> None:
    """Flat-topped inverter clipping is classified exclusively as inverter_clipping."""
    poa, t_amb, wind = _make_clear_day_profile(n_steps=24, peak_poa=1000.0)
    p0_kwp = 120.0
    rated_ac = 70.0
    expected = _expected_ac_series(poa, t_amb, wind, p0_kwp=p0_kwp)
    measured = [min(p, rated_ac) for p in expected]

    res = diagnose_pv_faults(
        {
            "poa_irradiance_w_m2": poa,
            "measured_ac_power_kw": measured,
            "p0_kwp": p0_kwp,
            "dt_hours": 1.0,
            "ambient_temp_c": t_amb,
            "wind_speed_m_s": wind,
            "inverter_ac_rated_kw": rated_ac,
        }
    )
    assert res["fault_flags"] == ["inverter_clipping"]
    assert res["primary_diagnosis"] == "inverter_clipping"
    assert res["clipping_explained_loss_kwh"] > 0.0
    assert res["unexplained_loss_kwh"] == pytest.approx(0.0, abs=1e-12)
    assert any(
        a["anomaly_type"] == "inverter_clipping" for a in res["interval_pr_anomalies"]
    )


def test_diagnose_heavily_clipped_day_does_not_false_override_string_outage() -> None:
    """Heavily clipped day with < outage_min_consec non-clipped intervals stays inverter_clipping."""
    # 10 daytime intervals: 8 midday clipped intervals, 2 shoulder non-clipped intervals (< default 3)
    poa = [200.0, 900.0, 950.0, 1000.0, 1000.0, 1000.0, 1000.0, 950.0, 900.0, 200.0]
    t_amb = [20.0] * len(poa)
    wind = [2.0] * len(poa)
    p0_kwp = 120.0
    rated_ac = 50.0
    expected = _expected_ac_series(poa, t_amb, wind, p0_kwp=p0_kwp)
    # Shoulder intervals dip below 0.80x expected (e.g. morning/evening shading),
    # while all 8 midday intervals are flat-topped at rated_ac.
    measured = [p * 0.70 if p <= rated_ac else rated_ac for p in expected]

    res = diagnose_pv_faults(
        {
            "poa_irradiance_w_m2": poa,
            "measured_ac_power_kw": measured,
            "p0_kwp": p0_kwp,
            "dt_hours": 1.0,
            "ambient_temp_c": t_amb,
            "wind_speed_m_s": wind,
            "inverter_ac_rated_kw": rated_ac,
            "string_outage_min_consecutive": 3,
        }
    )
    assert res["fault_flags"] == ["inverter_clipping"]
    assert res["primary_diagnosis"] == "inverter_clipping"

    # Explicitly lowering string_outage_min_consecutive to 2 honors the configured threshold
    res_min2 = diagnose_pv_faults(
        {
            "poa_irradiance_w_m2": poa,
            "measured_ac_power_kw": measured,
            "p0_kwp": p0_kwp,
            "dt_hours": 1.0,
            "ambient_temp_c": t_amb,
            "wind_speed_m_s": wind,
            "inverter_ac_rated_kw": rated_ac,
            "string_outage_min_consecutive": 2,
        }
    )
    assert set(res_min2["fault_flags"]) == {"inverter_clipping", "string_outage"}
    assert res_min2["primary_diagnosis"] == "string_outage"


def test_diagnose_string_outage_constant_and_step_drop() -> None:
    """Both whole-window and mid-window step drops classify as string_outage."""
    poa, t_amb, wind = _make_clear_day_profile(n_steps=24)
    p0_kwp = 100.0
    expected = _expected_ac_series(poa, t_amb, wind, p0_kwp=p0_kwp)

    # Constant 25% string outage (1 of 4 strings lost)
    measured_const = [p * 0.75 for p in expected]
    res_const = diagnose_pv_faults(
        {
            "poa_irradiance_w_m2": poa,
            "measured_ac_power_kw": measured_const,
            "p0_kwp": p0_kwp,
            "dt_hours": 1.0,
            "ambient_temp_c": t_amb,
            "wind_speed_m_s": wind,
        }
    )
    assert res_const["fault_flags"] == ["string_outage"]
    assert res_const["primary_diagnosis"] == "string_outage"
    assert res_const["unexplained_loss_kwh"] == pytest.approx(
        res_const["expected_energy_kwh"] * 0.25, rel=1e-9
    )

    # Mid-window abrupt 30% step drop (must NOT misclassify as soiling_drift)
    poa_2d = poa * 2
    t_amb_2d = t_amb * 2
    wind_2d = wind * 2
    exp_2d = expected * 2
    measured_step = [p if i < 24 else p * 0.70 for i, p in enumerate(exp_2d)]
    res_step = diagnose_pv_faults(
        {
            "poa_irradiance_w_m2": poa_2d,
            "measured_ac_power_kw": measured_step,
            "p0_kwp": p0_kwp,
            "dt_hours": 1.0,
            "ambient_temp_c": t_amb_2d,
            "wind_speed_m_s": wind_2d,
        }
    )
    assert res_step["fault_flags"] == ["string_outage"]
    assert res_step["primary_diagnosis"] == "string_outage"


def test_diagnose_soiling_drift_and_combined_fault_and_night_only() -> None:
    """Gradual downward PR slope classifies as soiling_drift; outage+soiling flags both."""
    n = 20
    poa = [600.0] * n
    t_amb = [22.0] * n
    wind = [2.0] * n
    p0_kwp = 100.0
    expected = _expected_ac_series(poa, t_amb, wind, p0_kwp=p0_kwp)

    # Gradual 15% soiling drift (1.00 -> 0.85)
    measured_soil = [p * (1.0 - 0.15 * (i / (n - 1))) for i, p in enumerate(expected)]
    res_soil = diagnose_pv_faults(
        {
            "poa_irradiance_w_m2": poa,
            "measured_ac_power_kw": measured_soil,
            "p0_kwp": p0_kwp,
            "dt_hours": 1.0,
            "ambient_temp_c": t_amb,
            "wind_speed_m_s": wind,
        }
    )
    assert res_soil["fault_flags"] == ["soiling_drift"]
    assert res_soil["primary_diagnosis"] == "soiling_drift"
    assert res_soil["pr_drift_slope_per_interval"] is not None
    assert res_soil["pr_drift_slope_per_interval"] < 0.0
    assert (
        res_soil["first_half_performance_index"]
        > res_soil["second_half_performance_index"]
    )
    assert res_soil["unexplained_loss_kwh"] > 0.0

    # Severe gradual soiling (1.00 -> 0.75) still classifies as soiling_drift
    measured_heavy_soil = [
        p * (1.0 - 0.25 * (i / (n - 1))) for i, p in enumerate(expected)
    ]
    res_heavy = diagnose_pv_faults(
        {
            "poa_irradiance_w_m2": poa,
            "measured_ac_power_kw": measured_heavy_soil,
            "p0_kwp": p0_kwp,
            "dt_hours": 1.0,
            "ambient_temp_c": t_amb,
            "wind_speed_m_s": wind,
        }
    )
    assert res_heavy["primary_diagnosis"] == "soiling_drift"

    # Combined outage + soiling (starts at 0.75, drifts to 0.60)
    measured_both = [p * (0.75 - 0.15 * (i / (n - 1))) for i, p in enumerate(expected)]
    res_both = diagnose_pv_faults(
        {
            "poa_irradiance_w_m2": poa,
            "ac_energy_kwh": measured_both,  # dt_hours=1.0 alias check
            "p0_kwp": p0_kwp,
            "dt_hours": 1.0,
            "ambient_temp_c": t_amb,
            "wind_speed_m_s": wind,
        }
    )
    assert set(res_both["fault_flags"]) == {"string_outage", "soiling_drift"}
    assert res_both["primary_diagnosis"] == "string_outage"

    # Night-only series (zero daytime intervals)
    res_night = diagnose_pv_faults(
        {
            "poa_irradiance_w_m2": [0.0, 20.0, 0.0],
            "ac_power_kw": [0.0, 0.0, 0.0],
            "p0_kwp": 50.0,
            "dt_hours": 1.0,
            "ambient_temp_c": [10.0, 10.0, 10.0],
        }
    )
    assert res_night["primary_diagnosis"] == "normal"
    assert res_night["daytime_intervals"] == 0
    assert res_night["expected_energy_kwh"] == 0.0


# ---------------------------------------------------------------------------
# 5. Unified Orchestrator
# ---------------------------------------------------------------------------
def test_evaluate_pv_performance_orchestrator_full_and_annual() -> None:
    """Unified orchestrator wires Faiman, IEC 61724-1, clipping, diagnostics, receipt."""
    profile = _make_annual_profile(steps_per_day=24, p0_kwp=100.0)
    profile["inverter_ac_rated_kw"] = 85.0
    profile["nominal_pr"] = 0.84

    res = evaluate_pv_performance(profile)
    assert set(res.keys()) == {
        "faiman",
        "iec61724",
        "clipping",
        "diagnostics",
        "reconciliation",
    }
    assert res["clipping"] is not None
    assert res["clipping"]["dc_ac_ratio"] == pytest.approx(100.0 / 85.0)
    assert res["diagnostics"]["primary_diagnosis"] == "normal"
    assert res["reconciliation"]["all_checks_passed"] is True
    assert res["reconciliation"]["horizon_steps"] == 8760
    assert res["reconciliation"]["total_hours"] == pytest.approx(8760.0)

    # Without inverter_ac_rated_kw and with dc_energy_kwh
    poa, t_amb, wind = _make_clear_day_profile(n_steps=24)
    exp = _expected_ac_series(poa, t_amb, wind, p0_kwp=50.0)
    res_no_clip = evaluate_pv_performance(
        {
            "poa_irradiance_w_m2": poa,
            "ambient_temp_c": t_amb,
            "wind_speed_m_s": wind,
            "ac_energy_kwh": exp,
            "dc_energy_kwh": [e / 0.96 for e in exp],
            "p0_kwp": 50.0,
            "dt_hours": 1.0,
        }
    )
    assert res_no_clip["clipping"] is None
    assert res_no_clip["reconciliation"]["all_checks_passed"] is True

    # With inverter_ac_rated_kw and dc_energy_kwh
    res_dc_e_clip = evaluate_pv_performance(
        {
            "poa_irradiance_w_m2": poa,
            "ambient_temp_c": t_amb,
            "wind_speed_m_s": wind,
            "ac_energy_kwh": exp,
            "dc_energy_kwh": [e / 0.96 for e in exp],
            "p0_kwp": 50.0,
            "dt_hours": 1.0,
            "inverter_ac_rated_kw": 30.0,
        }
    )
    assert res_dc_e_clip["clipping"] is not None
    assert res_dc_e_clip["clipping"]["clipped_intervals"] > 0
    assert res_dc_e_clip["reconciliation"]["all_checks_passed"] is True

    # With inverter_ac_rated_kw but inferred DC (no dc_power_kw / dc_energy_kwh)
    res_inferred_clip = evaluate_pv_performance(
        {
            "poa_irradiance_w_m2": poa,
            "ambient_temp_c": t_amb,
            "wind_speed_m_s": wind,
            "measured_ac_power_kw": exp,
            "p0_kwp": 50.0,
            "dt_hours": 1.0,
            "inverter_ac_rated_kw": 30.0,
        }
    )
    assert res_inferred_clip["clipping"] is not None
    assert res_inferred_clip["reconciliation"]["all_checks_passed"] is True


def test_evaluate_pv_performance_infers_pre_clip_dc_from_poa_when_dc_omitted() -> None:
    """Without DC telemetry, clipped AC output still yields positive clipping loss from POA+Faiman."""
    poa, t_amb, wind = _make_clear_day_profile(n_steps=24, peak_poa=1000.0)
    p0_kwp = 120.0
    rated_ac = 70.0
    nominal_pr = 0.82
    g_stc = 1000.0
    inv_eff = 0.96

    expected = _expected_ac_series(
        poa, t_amb, wind, p0_kwp=p0_kwp, nominal_pr=nominal_pr
    )
    # Realistic post-clip AC telemetry never exceeds rated_ac
    measured_clipped = [min(p, rated_ac) for p in expected]
    expected_clip_kwh = math.fsum(max(0.0, p - rated_ac) for p in expected)
    assert expected_clip_kwh > 0.0

    res = evaluate_pv_performance(
        {
            "poa_irradiance_w_m2": poa,
            "ambient_temp_c": t_amb,
            "wind_speed_m_s": wind,
            "measured_ac_power_kw": measured_clipped,
            "p0_kwp": p0_kwp,
            "dt_hours": 1.0,
            "inverter_ac_rated_kw": rated_ac,
            "inverter_efficiency": inv_eff,
            "nominal_pr": nominal_pr,
            "g_stc_w_m2": g_stc,
        }
    )
    assert res["clipping"] is not None
    assert res["clipping"]["clipped_intervals"] > 0
    assert res["clipping"]["clipping_loss_kwh"] == pytest.approx(
        expected_clip_kwh, rel=1e-12
    )
    assert res["clipping"]["clipping_loss_kwh"] == pytest.approx(
        res["diagnostics"]["clipping_explained_loss_kwh"], rel=1e-12
    )
    assert res["clipping"]["clipping_conservation_ok"] is True
    assert res["diagnostics"]["primary_diagnosis"] == "inverter_clipping"
    assert res["reconciliation"]["all_checks_passed"] is True

    # Explicit DC telemetry preserves exact behavior (uses supplied DC verbatim)
    supplied_dc_below_cap = [p / inv_eff for p in measured_clipped]
    res_explicit_dc = evaluate_pv_performance(
        {
            "poa_irradiance_w_m2": poa,
            "ambient_temp_c": t_amb,
            "wind_speed_m_s": wind,
            "measured_ac_power_kw": measured_clipped,
            "dc_power_kw": supplied_dc_below_cap,
            "p0_kwp": p0_kwp,
            "dt_hours": 1.0,
            "inverter_ac_rated_kw": rated_ac,
            "inverter_efficiency": inv_eff,
            "nominal_pr": nominal_pr,
            "g_stc_w_m2": g_stc,
        }
    )
    assert res_explicit_dc["clipping"] is not None
    assert res_explicit_dc["clipping"]["clipped_intervals"] == 0
    assert res_explicit_dc["clipping"]["clipping_loss_kwh"] == 0.0
    assert res_explicit_dc["reconciliation"]["all_checks_passed"] is True


# ---------------------------------------------------------------------------
# 6. Strict NaN / Inf / Bool / Negative / Domain Validation & AST Purity
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "bad_payload",
    [
        "not_a_dict",
        {},
        {"poa_irradiance_w_m2": [100.0]},
        {"poa_irradiance_w_m2": [], "ambient_temp_c": []},
        {"poa_irradiance_w_m2": "123", "ambient_temp_c": [20.0]},
        {"poa_irradiance_w_m2": [100.0, 200.0], "ambient_temp_c": [20.0]},
        {"poa_irradiance_w_m2": [-1.0], "ambient_temp_c": [20.0]},
        {"poa_irradiance_w_m2": [float("nan")], "ambient_temp_c": [20.0]},
        {"poa_irradiance_w_m2": [float("inf")], "ambient_temp_c": [20.0]},
        {"poa_irradiance_w_m2": [True], "ambient_temp_c": [20.0]},
        {"poa_irradiance_w_m2": [500.0], "ambient_temp_c": [-300.0]},
        {
            "poa_irradiance_w_m2": [500.0],
            "ambient_temp_c": [20.0],
            "wind_speed_m_s": [-0.5],
        },
        {
            "poa_irradiance_w_m2": [500.0],
            "ambient_temp_c": [20.0],
            "u0": 0.0,
        },
        {
            "poa_irradiance_w_m2": [500.0],
            "ambient_temp_c": [20.0],
            "u1": -1.0,
        },
        {
            "poa_irradiance_w_m2": [500.0],
            "ambient_temp_c": [20.0],
            "gamma_per_c": 0.0035,
        },
    ],
)
def test_faiman_strict_validation(bad_payload: Any) -> None:
    """Reject non-dicts, NaN, Inf, bool, negative POA/wind, bad u0/u1/gamma."""
    with pytest.raises(ValueError):
        compute_faiman_cell_temperature(bad_payload)


def test_iec61724_clipping_and_diagnostics_validation() -> None:
    """Validate strict bounds and missing/conflicting inputs across all functions."""
    base_iec: dict[str, Any] = {
        "poa_irradiance_w_m2": [500.0],
        "ambient_temp_c": [25.0],
        "ac_energy_kwh": [4.0],
        "p0_kwp": 10.0,
        "dt_hours": 1.0,
    }
    # Missing AC series
    no_ac = {k: v for k, v in base_iec.items() if k != "ac_energy_kwh"}
    with pytest.raises(ValueError):
        compute_iec61724_yields_and_pr(no_ac)

    # Both ac_energy_kwh and ac_power_kw
    with pytest.raises(ValueError):
        compute_iec61724_yields_and_pr({**base_iec, "ac_power_kw": [4.0]})

    # Both dc_energy_kwh and dc_power_kw
    with pytest.raises(ValueError):
        compute_iec61724_yields_and_pr(
            {**base_iec, "dc_energy_kwh": [4.2], "dc_power_kw": [4.2]}
        )

    # Bool / non-positive p0_kwp, bad inverter efficiency, bad annual temp
    for bad in (
        {"p0_kwp": True},
        {"p0_kwp": 0.0},
        {"dt_hours": -1.0},
        {"inverter_efficiency": 1.05},
        {"inverter_efficiency": 0.0},
        {"annual_avg_cell_temp_c": -273.15},
        {"ac_energy_kwh": [-0.1]},
    ):
        with pytest.raises(ValueError):
            compute_iec61724_yields_and_pr({**base_iec, **bad})

    # Clipping validation
    with pytest.raises(ValueError):
        compute_inverter_clipping({"inverter_ac_rated_kw": 50.0, "dt_hours": 1.0})
    with pytest.raises(ValueError):
        compute_inverter_clipping(
            {
                "dc_power_kw": [10.0],
                "inverter_ac_rated_kw": 0.0,
                "dt_hours": 1.0,
            }
        )
    with pytest.raises(ValueError):
        compute_inverter_clipping(
            {
                "dc_power_kw": [10.0],
                "inverter_ac_rated_kw": 50.0,
                "dt_hours": 1.0,
                "p0_kwp": -5.0,
            }
        )

    # Diagnostics validation (positive int guards & thresholds)
    base_diag: dict[str, Any] = {
        "poa_irradiance_w_m2": [500.0, 500.0],
        "measured_ac_power_kw": [4.0, 4.0],
        "p0_kwp": 10.0,
        "dt_hours": 1.0,
        "ambient_temp_c": [25.0, 25.0],
    }
    bad_diag_cases: tuple[dict[str, Any], ...] = (
        {"min_clipped_intervals": True},
        {"min_clipped_intervals": 0},
        {"string_outage_min_consecutive": 1.5},
        {"nominal_pr": 1.2},
        {"string_outage_drop_threshold": 1.0},
        {"clipping_tolerance_fraction": 0.8},
    )
    for bad_diag in bad_diag_cases:
        with pytest.raises(ValueError):
            diagnose_pv_faults({**base_diag, **bad_diag})

    # Orchestrator missing POA
    with pytest.raises(ValueError):
        evaluate_pv_performance({"p0_kwp": 10.0, "dt_hours": 1.0})


def test_ast_stdlib_purity_and_no_builtin_float_sum() -> None:
    """AST check: module imports ONLY allowed stdlib modules and avoids bare sum()."""
    source = _MODULE_PATH.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(_MODULE_PATH))

    allowed_modules = {"__future__", "math", "collections.abc", "typing"}
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "Relative imports are forbidden."
            assert node.module is not None
            imported.add(node.module)
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                assert node.func.id != "sum", (
                    "Use math.fsum() instead of builtin sum()."
                )

    assert imported <= allowed_modules, (
        f"Unexpected imports found: {imported - allowed_modules}"
    )
    assert "math" in imported
