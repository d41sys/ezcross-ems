"""Unit, boundary, annual-horizon, and AST purity tests for ipmvp_mv_enpi."""

from __future__ import annotations

import ast
import inspect
import math
from pathlib import Path
from typing import Any

import pytest

from app.services.calculations import ipmvp_mv_enpi
from app.services.calculations.ipmvp_mv_enpi import (
    evaluate_ashrae14_fit,
    evaluate_ipmvp_mv_study,
    evaluate_ipmvp_savings_and_cusum,
    fit_ipmvp_baseline_model,
)


# ---------------------------------------------------------------------------
# AST purity & zero bare sum() verification
# ---------------------------------------------------------------------------
def test_module_ast_stdlib_purity_and_no_bare_sum() -> None:
    module_path = Path(inspect.getfile(ipmvp_mv_enpi))
    source = module_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(module_path))

    allowed_imports = {"__future__", "math", "collections.abc", "typing"}
    found_imports: set[str] = set()
    bare_sum_calls: list[int] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found_imports.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            assert node.module is not None
            found_imports.add(node.module)
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id == "sum":
                bare_sum_calls.append(node.lineno)

    assert found_imports <= allowed_imports, (
        f"Disallowed imports: {found_imports - allowed_imports}"
    )
    assert bare_sum_calls == [], f"Bare sum() calls found on lines: {bare_sum_calls}"


# ---------------------------------------------------------------------------
# Exact synthetic coefficient recovery (2P, 3P_H, 3P_C, 5P)
# ---------------------------------------------------------------------------
def test_fit_2p_exact_recovery() -> None:
    temps = [0.0, 4.0, 8.0, 12.0, 16.0, 20.0, 24.0, 28.0, 32.0, 36.0]
    true_b0 = 250.0
    true_b1 = 12.5
    energy = [true_b0 + true_b1 * t for t in temps]

    result = fit_ipmvp_baseline_model(
        {
            "baseline_temp_c": temps,
            "baseline_energy_kwh": energy,
            "model_type": "2P",
        }
    )

    assert result["model_type"] == "2P"
    assert result["parameter_count"] == 2
    assert result["change_point_searched"] is False
    assert result["balance_temp_heat_c"] is None
    assert result["balance_temp_cool_c"] is None
    assert result["coefficients"]["intercept"] == pytest.approx(true_b0, abs=1e-10)
    assert result["coefficients"]["temp_slope"] == pytest.approx(true_b1, abs=1e-10)
    assert result["coefficients"]["heating_slope"] is None
    assert result["coefficients"]["cooling_slope"] is None

    fit = result["ashrae14_fit"]
    assert fit["r_squared"] == pytest.approx(1.0, abs=1e-12)
    assert fit["cv_rmse_pct"] == pytest.approx(0.0, abs=1e-11)
    assert fit["nmbe_pct"] == pytest.approx(0.0, abs=1e-11)
    assert fit["ashrae14_compliant"] is True


def test_fit_3p_h_explicit_and_grid_searched_exact_recovery() -> None:
    temps = [-2.0, 2.0, 5.0, 8.0, 11.0, 14.0, 16.0, 19.0, 22.0, 26.0, 30.0]
    true_b0 = 180.0
    true_bh = 15.0
    true_tbh = 15.5
    energy = [true_b0 + true_bh * max(0.0, true_tbh - t) for t in temps]

    # Explicit balance_temp_heat_c with hyphen alias "3P-H"
    explicit = fit_ipmvp_baseline_model(
        {
            "baseline_temp_c": temps,
            "baseline_energy_kwh": energy,
            "model_type": "3P-H",
            "balance_temp_heat_c": true_tbh,
        }
    )
    assert explicit["model_type"] == "3P_H"
    assert explicit["parameter_count"] == 3
    assert explicit["change_point_searched"] is False
    assert explicit["balance_temp_heat_c"] == pytest.approx(true_tbh, abs=1e-12)
    assert explicit["coefficients"]["intercept"] == pytest.approx(true_b0, abs=1e-10)
    assert explicit["coefficients"]["heating_slope"] == pytest.approx(
        true_bh, abs=1e-10
    )
    assert explicit["ashrae14_fit"]["r_squared"] == pytest.approx(1.0, abs=1e-12)
    assert explicit["ashrae14_fit"]["cv_rmse_pct"] == pytest.approx(0.0, abs=1e-11)
    assert explicit["ashrae14_fit"]["nmbe_pct"] == pytest.approx(0.0, abs=1e-11)

    # Omitted balance_temp_heat_c -> deterministic grid search recovers exact 15.5 °C
    searched = fit_ipmvp_baseline_model(
        {
            "baseline_temp_c": temps,
            "baseline_energy_kwh": energy,
            "model_type": "3P_H",
        }
    )
    assert searched["change_point_searched"] is True
    assert searched["balance_temp_heat_c"] == pytest.approx(true_tbh, abs=1e-9)
    assert searched["coefficients"]["intercept"] == pytest.approx(true_b0, abs=1e-9)
    assert searched["coefficients"]["heating_slope"] == pytest.approx(true_bh, abs=1e-9)
    assert searched["ashrae14_fit"]["r_squared"] == pytest.approx(1.0, abs=1e-12)
    assert searched["ashrae14_fit"]["cv_rmse_pct"] == pytest.approx(0.0, abs=1e-10)
    assert searched["ashrae14_fit"]["nmbe_pct"] == pytest.approx(0.0, abs=1e-10)


def test_fit_3p_h_off_grid_refinement_and_explicit_candidates() -> None:
    temps = [0.0, 3.0, 6.0, 9.0, 12.0, 14.0, 17.0, 20.0, 24.0, 28.0]
    true_b0 = 120.0
    true_bh = 9.5
    true_tbh = 15.32
    energy = [true_b0 + true_bh * max(0.0, true_tbh - t) for t in temps]

    # Off-grid golden-section refinement recovers continuous 15.32 °C
    refined = fit_ipmvp_baseline_model(
        {
            "baseline_temp_c": temps,
            "baseline_energy_kwh": energy,
            "model_type": "3P_H",
            "grid_step_c": 1.0,
        }
    )
    assert refined["balance_temp_heat_c"] == pytest.approx(true_tbh, abs=1e-6)
    assert refined["coefficients"]["intercept"] == pytest.approx(true_b0, abs=1e-5)
    assert refined["coefficients"]["heating_slope"] == pytest.approx(true_bh, abs=1e-5)
    assert refined["ashrae14_fit"]["r_squared"] == pytest.approx(1.0, abs=1e-10)

    # Explicit candidate_temps_c constrains choice strictly to provided list
    constrained = fit_ipmvp_baseline_model(
        {
            "baseline_temp_c": temps,
            "baseline_energy_kwh": energy,
            "model_type": "3P_H",
            "candidate_temps_c": [14.0, 15.0, 16.0],
        }
    )
    assert constrained["balance_temp_heat_c"] in {14.0, 15.0, 16.0}
    assert constrained["balance_temp_heat_c"] == 15.0


def test_fit_3p_c_exact_recovery_explicit_and_searched() -> None:
    temps = [5.0, 9.0, 13.0, 17.0, 20.0, 22.0, 25.0, 28.0, 32.0, 36.0]
    true_b0 = 210.0
    true_bc = 18.0
    true_tbc = 21.0
    energy = [true_b0 + true_bc * max(0.0, t - true_tbc) for t in temps]

    explicit = fit_ipmvp_baseline_model(
        {
            "baseline_temp_c": temps,
            "baseline_energy_kwh": energy,
            "model_type": "3P-C",
            "balance_temp_cool_c": true_tbc,
        }
    )
    assert explicit["model_type"] == "3P_C"
    assert explicit["coefficients"]["intercept"] == pytest.approx(true_b0, abs=1e-10)
    assert explicit["coefficients"]["cooling_slope"] == pytest.approx(
        true_bc, abs=1e-10
    )
    assert explicit["ashrae14_fit"]["r_squared"] == pytest.approx(1.0, abs=1e-12)

    searched = fit_ipmvp_baseline_model(
        {
            "baseline_temp_c": temps,
            "baseline_energy_kwh": energy,
            "model_type": "3P_C",
        }
    )
    assert searched["change_point_searched"] is True
    assert searched["balance_temp_cool_c"] == pytest.approx(true_tbc, abs=1e-9)
    assert searched["coefficients"]["intercept"] == pytest.approx(true_b0, abs=1e-9)
    assert searched["coefficients"]["cooling_slope"] == pytest.approx(true_bc, abs=1e-9)
    assert searched["ashrae14_fit"]["cv_rmse_pct"] == pytest.approx(0.0, abs=1e-10)
    assert searched["ashrae14_fit"]["nmbe_pct"] == pytest.approx(0.0, abs=1e-10)


def test_fit_5p_exact_recovery_explicit_partial_and_full_search() -> None:
    temps = [
        -4.0,
        0.0,
        4.0,
        8.0,
        11.0,
        14.0,
        16.0,
        18.0,
        20.0,
        22.0,
        25.0,
        28.0,
        32.0,
        35.0,
    ]
    true_b0 = 300.0
    true_bh = 14.0
    true_bc = 20.0
    true_tbh = 13.0
    true_tbc = 22.0
    energy = [
        true_b0 + true_bh * max(0.0, true_tbh - t) + true_bc * max(0.0, t - true_tbc)
        for t in temps
    ]

    # Explicit change-points
    explicit = fit_ipmvp_baseline_model(
        {
            "baseline_temp_c": temps,
            "baseline_energy_kwh": energy,
            "model_type": "5P",
            "balance_temp_heat_c": true_tbh,
            "balance_temp_cool_c": true_tbc,
        }
    )
    assert explicit["parameter_count"] == 5
    assert explicit["coefficients"]["intercept"] == pytest.approx(true_b0, abs=1e-9)
    assert explicit["coefficients"]["heating_slope"] == pytest.approx(true_bh, abs=1e-9)
    assert explicit["coefficients"]["cooling_slope"] == pytest.approx(true_bc, abs=1e-9)
    assert explicit["ashrae14_fit"]["r_squared"] == pytest.approx(1.0, abs=1e-12)
    assert explicit["ashrae14_fit"]["cv_rmse_pct"] == pytest.approx(0.0, abs=1e-10)
    assert explicit["ashrae14_fit"]["nmbe_pct"] == pytest.approx(0.0, abs=1e-10)

    # Full 2D search (both omitted)
    searched = fit_ipmvp_baseline_model(
        {
            "baseline_temp_c": temps,
            "baseline_energy_kwh": energy,
            "model_type": "5P",
        }
    )
    assert searched["change_point_searched"] is True
    assert searched["balance_temp_heat_c"] == pytest.approx(true_tbh, abs=1e-8)
    assert searched["balance_temp_cool_c"] == pytest.approx(true_tbc, abs=1e-8)
    assert searched["coefficients"]["intercept"] == pytest.approx(true_b0, abs=1e-8)
    assert searched["coefficients"]["heating_slope"] == pytest.approx(true_bh, abs=1e-8)
    assert searched["coefficients"]["cooling_slope"] == pytest.approx(true_bc, abs=1e-8)
    assert searched["ashrae14_fit"]["r_squared"] == pytest.approx(1.0, abs=1e-12)

    # Off-grid 5P refinement
    off_tbh, off_tbc = 12.4, 22.6
    off_energy = [
        true_b0 + true_bh * max(0.0, off_tbh - t) + true_bc * max(0.0, t - off_tbc)
        for t in temps
    ]
    refined = fit_ipmvp_baseline_model(
        {
            "baseline_temp_c": temps,
            "baseline_energy_kwh": off_energy,
            "model_type": "5P",
            "grid_step_c": 2.0,
        }
    )
    assert refined["balance_temp_heat_c"] == pytest.approx(off_tbh, abs=1e-4)
    assert refined["balance_temp_cool_c"] == pytest.approx(off_tbc, abs=1e-4)
    assert refined["ashrae14_fit"]["r_squared"] == pytest.approx(1.0, abs=1e-8)


def test_fit_narrow_temperature_span_and_negative_slope_fallback() -> None:
    # Very narrow temperature range (< default 0.5 °C step) triggers midpoint fallback
    temps = [15.0, 15.05, 15.10, 15.15, 15.20, 15.25, 15.30]
    energy = [100.0 + 20.0 * max(0.0, 15.175 - t) for t in temps]
    narrow = fit_ipmvp_baseline_model(
        {
            "baseline_temp_c": temps,
            "baseline_energy_kwh": energy,
            "model_type": "3P_H",
        }
    )
    assert narrow["ashrae14_fit"]["r_squared"] == pytest.approx(1.0, abs=1e-8)

    # Inverted slope dataset still resolves deterministically via unconstrained fallback
    inv_temps = [0.0, 5.0, 10.0, 15.0, 20.0, 25.0, 30.0]
    inv_energy = [200.0 - 5.0 * max(0.0, 15.0 - t) for t in inv_temps]
    inv_fit = fit_ipmvp_baseline_model(
        {
            "baseline_temp_c": inv_temps,
            "baseline_energy_kwh": inv_energy,
            "model_type": "3P_H",
        }
    )
    assert inv_fit["coefficients"]["heating_slope"] == pytest.approx(-5.0, abs=1e-8)


# ---------------------------------------------------------------------------
# ASHRAE Guideline 14-2014 compliance boundaries & FSU tests
# ---------------------------------------------------------------------------
def test_ashrae14_monthly_and_hourly_boundaries() -> None:
    # n = 12, p = 2 -> df = 10; mean_actual = 100.0
    actual = [100.0] * 12

    # Unbiased alternating residuals of magnitude e give:
    # ss_res = 12 * e^2, rmse = sqrt(12/10) * e = sqrt(1.2) * e, nmbe = 0.0
    e_pass_monthly = 14.9 / math.sqrt(1.2)
    pred_pass_monthly = [
        100.0 + (e_pass_monthly if i % 2 == 0 else -e_pass_monthly) for i in range(12)
    ]
    res_pass = evaluate_ashrae14_fit(
        {
            "actual_kwh": actual,
            "predicted_kwh": pred_pass_monthly,
            "parameter_count": 2,
            "granularity": "monthly",
        }
    )
    assert res_pass["degrees_of_freedom"] == 10
    assert res_pass["cv_rmse_pct"] == pytest.approx(14.9, abs=1e-9)
    assert res_pass["nmbe_pct"] == pytest.approx(0.0, abs=1e-12)
    assert res_pass["cv_rmse_compliant"] is True
    assert res_pass["nmbe_compliant"] is True
    assert res_pass["ashrae14_compliant"] is True

    # CV(RMSE) = 15.5% -> fails monthly (15%), passes hourly (30%)
    e_mid = 15.5 / math.sqrt(1.2)
    pred_mid = [100.0 + (e_mid if i % 2 == 0 else -e_mid) for i in range(12)]
    res_fail_monthly = evaluate_ashrae14_fit(
        {
            "actual_kwh": actual,
            "predicted_kwh": pred_mid,
            "parameter_count": 2,
            "granularity": "monthly",
        }
    )
    assert res_fail_monthly["cv_rmse_compliant"] is False
    assert res_fail_monthly["ashrae14_compliant"] is False

    res_pass_hourly = evaluate_ashrae14_fit(
        {
            "actual_kwh": actual,
            "predicted_kwh": pred_mid,
            "parameter_count": 2,
            "granularity": "hourly",
        }
    )
    assert res_pass_hourly["cv_rmse_compliant"] is True
    assert res_pass_hourly["ashrae14_compliant"] is True

    # CV(RMSE) = 31.0% -> fails hourly (30%)
    e_high = 31.0 / math.sqrt(1.2)
    pred_high = [100.0 + (e_high if i % 2 == 0 else -e_high) for i in range(12)]
    res_fail_hourly = evaluate_ashrae14_fit(
        {
            "actual_kwh": actual,
            "predicted_kwh": pred_high,
            "parameter_count": 2,
            "granularity": "hourly",
        }
    )
    assert res_fail_hourly["cv_rmse_pct"] == pytest.approx(31.0, abs=1e-9)
    assert res_fail_hourly["cv_rmse_compliant"] is False
    assert res_fail_hourly["ashrae14_compliant"] is False


def test_ashrae14_nmbe_degrees_of_freedom_and_boundaries() -> None:
    # Constant bias d = y - y_hat across n = 12, p = 2 (df = 10), mean = 100:
    # NMBE = 100 * (12 * d) / (10 * 100) = 1.2 * d
    actual = [100.0] * 12

    # d = 4.0 -> NMBE = +4.8% (passes monthly 5%), CV(RMSE) = sqrt(12 * 16 / 10) = 4.38%
    pred_pos_pass = [96.0] * 12
    r_pos_pass = evaluate_ashrae14_fit(
        {
            "actual_kwh": actual,
            "predicted_kwh": pred_pos_pass,
            "parameter_count": 2,
            "granularity": "monthly",
        }
    )
    assert r_pos_pass["nmbe_pct"] == pytest.approx(4.8, abs=1e-9)
    assert r_pos_pass["nmbe_compliant"] is True
    assert r_pos_pass["ashrae14_compliant"] is True

    # d = -4.5 -> NMBE = -5.4% (fails monthly 5%, passes hourly 10%)
    pred_neg_mid = [104.5] * 12
    r_neg_monthly = evaluate_ashrae14_fit(
        {
            "actual_kwh": actual,
            "predicted_kwh": pred_neg_mid,
            "parameter_count": 2,
            "granularity": "monthly",
        }
    )
    assert r_neg_monthly["nmbe_pct"] == pytest.approx(-5.4, abs=1e-9)
    assert r_neg_monthly["nmbe_compliant"] is False
    assert r_neg_monthly["ashrae14_compliant"] is False

    r_neg_hourly = evaluate_ashrae14_fit(
        {
            "actual_kwh": actual,
            "predicted_kwh": pred_neg_mid,
            "parameter_count": 2,
            "granularity": "hourly",
        }
    )
    assert r_neg_hourly["nmbe_compliant"] is True
    assert r_neg_hourly["ashrae14_compliant"] is True

    # d = 9.0 -> NMBE = +10.8% (fails hourly 10%)
    pred_fail_hourly = [91.0] * 12
    r_fail_hourly = evaluate_ashrae14_fit(
        {
            "actual_kwh": actual,
            "predicted_kwh": pred_fail_hourly,
            "parameter_count": 2,
            "granularity": "hourly",
        }
    )
    assert r_fail_hourly["nmbe_pct"] == pytest.approx(10.8, abs=1e-9)
    assert r_fail_hourly["nmbe_compliant"] is False
    assert r_fail_hourly["ashrae14_compliant"] is False

    # Constant actual with exact predictions -> r_squared == 1.0
    r_flat_exact = evaluate_ashrae14_fit(
        {"actual_kwh": actual, "predicted_kwh": actual, "parameter_count": 2}
    )
    assert r_flat_exact["r_squared"] == 1.0


def test_ashrae14_fsu_significance_confidence_and_explicit_t_stat() -> None:
    # n = 12, p = 2 -> df = 10, CV(RMSE) = 10.0%
    actual = [100.0] * 12
    err = 10.0 / math.sqrt(1.2)
    predicted = [100.0 + (err if i % 2 == 0 else -err) for i in range(12)]

    # 90% confidence (t = 1.812461), m = 12, savings_fraction = 0.20
    # FSU = 1.812461 * 1.26 * 10.0 / 0.20 * sqrt(14 / 144) ≈ 35.60% < 50% -> significant
    sig_90 = evaluate_ashrae14_fit(
        {
            "actual_kwh": actual,
            "predicted_kwh": predicted,
            "parameter_count": 2,
            "confidence_level_pct": 90.0,
            "n_reporting": 12,
            "savings_fraction": 0.20,
        }
    )
    expected_fsu = 1.812461 * 1.26 * 10.0 / 0.20 * math.sqrt(14.0 / 144.0)
    assert sig_90["t_stat"] == pytest.approx(1.812461, abs=1e-6)
    assert sig_90["fsu_pct"] == pytest.approx(expected_fsu, rel=1e-6)
    assert sig_90["savings_statistically_significant"] is True

    # 95% confidence with smaller 10% savings -> FSU > 50% -> NOT statistically significant
    insig_95 = evaluate_ashrae14_fit(
        {
            "actual_kwh": actual,
            "predicted_kwh": predicted,
            "parameter_count": 2,
            "confidence_level_pct": 95.0,
            "savings_fraction": 0.10,
        }
    )
    assert insig_95["t_stat"] == pytest.approx(2.228139, abs=1e-6)
    assert insig_95["fsu_pct"] is not None
    assert insig_95["fsu_pct"] > 50.0
    assert insig_95["savings_statistically_significant"] is False

    # Explicit t_stat override
    explicit_t = evaluate_ashrae14_fit(
        {
            "actual_kwh": actual,
            "predicted_kwh": predicted,
            "parameter_count": 2,
            "t_stat": 2.0,
            "n_reporting": 12,
            "savings_fraction": 0.25,
        }
    )
    assert explicit_t["confidence_level_pct"] is None
    assert explicit_t["t_stat"] == 2.0
    assert explicit_t["savings_statistically_significant"] is True

    # Non-positive savings fraction -> fsu_pct None, not significant
    neg_sav = evaluate_ashrae14_fit(
        {
            "actual_kwh": actual,
            "predicted_kwh": predicted,
            "parameter_count": 2,
            "savings_fraction": -0.05,
        }
    )
    assert neg_sav["fsu_pct"] is None
    assert neg_sav["savings_statistically_significant"] is False

    # Large df (> 30) exercises Cornish-Fisher t-quantile expansion
    large_actual = [100.0 + (i % 5) for i in range(60)]
    large_pred = [a + (1.0 if i % 2 == 0 else -1.0) for i, a in enumerate(large_actual)]
    large_fit = evaluate_ashrae14_fit(
        {
            "actual_kwh": large_actual,
            "predicted_kwh": large_pred,
            "parameter_count": 2,
            "confidence_level_pct": 95.0,
            "savings_fraction": 0.15,
        }
    )
    # Exact t_0.975(df=58) ≈ 2.001717
    assert large_fit["t_stat"] == pytest.approx(2.001717, abs=1e-4)
    assert large_fit["savings_statistically_significant"] is True


# ---------------------------------------------------------------------------
# Reporting savings, NRA, ISO 50006 EnPI, and CUSUM anomaly detection
# ---------------------------------------------------------------------------
def test_cusum_savings_nra_enpi_and_anomaly_detection() -> None:
    # Fit exact 3P_H baseline: E = 100 + 10 * max(0, 18 - T)
    base_temps = [0.0, 4.0, 8.0, 12.0, 15.0, 18.0, 21.0, 25.0, 29.0]
    base_energy = [100.0 + 10.0 * max(0.0, 18.0 - t) for t in base_temps]
    model = fit_ipmvp_baseline_model(
        {
            "baseline_temp_c": base_temps,
            "baseline_energy_kwh": base_energy,
            "model_type": "3P_H",
            "balance_temp_heat_c": 18.0,
        }
    )

    # Reporting period (11 intervals):
    # - Steps 0..3: positive savings (+20, +25, +20, +15) -> sustained positive drift
    # - Step 4: zero avoided (exact baseline) -> breaks run
    # - Steps 5..6: 2-step minor excess (-5, -5) -> below min_consecutive_steps=3
    # - Step 7: zero avoided -> separates minor blip from sustained drift
    # - Steps 8..10: 3-step sustained excess (-20, -25, -30) -> FLAGGED anomaly!
    rep_temps = [10.0, 12.0, 14.0, 18.0, 20.0, 15.0, 12.0, 19.0, 10.0, 8.0, 6.0]
    nra = [10.0, 10.0, 0.0, 0.0, -5.0, 0.0, 0.0, 0.0, 5.0, 5.0, 5.0]
    desired_avoided = [
        20.0,
        25.0,
        20.0,
        15.0,
        0.0,
        -5.0,
        -5.0,
        0.0,
        -20.0,
        -25.0,
        -30.0,
    ]

    rep_energy = [
        (100.0 + 10.0 * max(0.0, 18.0 - t)) + adj - sav
        for t, adj, sav in zip(rep_temps, nra, desired_avoided)
    ]

    result = evaluate_ipmvp_savings_and_cusum(
        {
            "baseline_model": model,
            "reporting_temp_c": rep_temps,
            "reporting_energy_kwh": rep_energy,
            "non_routine_adjustments_kwh": nra,
            "enpi_denominator": 500.0,
            "min_consecutive_steps": 3,
            "anomaly_threshold_kwh": 50.0,
        }
    )

    assert result["reconciliation"]["all_reconciled"] is True
    assert result["total_non_routine_adjustments_kwh"] == pytest.approx(30.0, abs=1e-9)
    assert result["total_avoided_kwh"] == pytest.approx(-5.0, abs=1e-9)
    assert result["cusum_kwh"][-1] == pytest.approx(
        result["total_avoided_kwh"], abs=1e-9
    )

    # ISO 50006 EnPI with floor area 500 m^2
    assert result["enpi_baseline"] == pytest.approx(
        result["total_adjusted_baseline_kwh"] / 500.0, abs=1e-9
    )
    assert result["enpi_reporting"] == pytest.approx(
        result["total_reporting_kwh"] / 500.0, abs=1e-9
    )
    assert result["enpi_improvement_pct"] == pytest.approx(
        result["savings_pct"], abs=1e-9
    )

    # Anomaly detection: only steps 8..10 (sum = -75 kWh, |75| >= 50, len = 3 >= 3)
    assert result["anomaly_detected"] is True
    assert len(result["anomalies"]) == 1
    anom = result["anomalies"][0]
    assert anom["direction"] == "negative_drift"
    assert anom["start_index"] == 8
    assert anom["end_index"] == 10
    assert anom["consecutive_steps"] == 3
    assert anom["cumulative_avoided_kwh"] == pytest.approx(-75.0, abs=1e-9)
    assert anom["magnitude_kwh"] == pytest.approx(75.0, abs=1e-9)
    assert anom["cusum_at_end_kwh"] == pytest.approx(-5.0, abs=1e-9)

    # Positive drift tracked separately (steps 0..3, sum = +80 >= 50, len = 4 >= 3)
    assert result["sustained_positive_drift_detected"] is True
    assert len(result["positive_drift_events"]) == 1
    pos = result["positive_drift_events"][0]
    assert pos["start_index"] == 0
    assert pos["end_index"] == 3
    assert pos["cumulative_avoided_kwh"] == pytest.approx(80.0, abs=1e-9)

    # Higher threshold (100 kWh) suppresses the 75 kWh negative run
    suppressed = evaluate_ipmvp_savings_and_cusum(
        {
            "baseline_model": model,
            "reporting_temp_c": rep_temps,
            "reporting_energy_kwh": rep_energy,
            "non_routine_adjustments_kwh": nra,
            "min_consecutive_steps": 3,
            "anomaly_threshold_kwh": 100.0,
        }
    )
    assert suppressed["anomaly_detected"] is False
    assert suppressed["anomalies"] == []


def test_savings_projection_for_2p_and_3p_c_models() -> None:
    temps = [5.0, 10.0, 15.0, 20.0, 25.0, 30.0]
    m2p = fit_ipmvp_baseline_model(
        {
            "baseline_temp_c": temps,
            "baseline_energy_kwh": [100.0 + 2.0 * t for t in temps],
            "model_type": "2P",
        }
    )
    s2p = evaluate_ipmvp_savings_and_cusum(
        {
            "baseline_model": m2p,
            "reporting_temp_c": [10.0, 20.0, 30.0],
            "reporting_energy_kwh": [100.0, 120.0, 140.0],
        }
    )
    # Adjusted baselines: 120, 140, 160 -> avoided: 20, 20, 20 -> total 60
    assert s2p["total_avoided_kwh"] == pytest.approx(60.0, abs=1e-9)
    assert s2p["anomaly_detected"] is False
    assert s2p["reconciliation"]["all_reconciled"] is True

    m3pc = fit_ipmvp_baseline_model(
        {
            "baseline_temp_c": temps,
            "baseline_energy_kwh": [100.0 + 8.0 * max(0.0, t - 20.0) for t in temps],
            "model_type": "3P_C",
            "balance_temp_cool_c": 20.0,
        }
    )
    s3pc = evaluate_ipmvp_savings_and_cusum(
        {
            "baseline_model": m3pc,
            "reporting_temp_c": [15.0, 25.0, 30.0],
            "reporting_energy_kwh": [90.0, 120.0, 150.0],
        }
    )
    # Adjusted baselines: 100, 140, 180 -> avoided: 10, 20, 30 -> total 60
    assert s3pc["total_avoided_kwh"] == pytest.approx(60.0, abs=1e-9)
    assert s3pc["reconciliation"]["all_reconciled"] is True


# ---------------------------------------------------------------------------
# 8,760-hour annual M&V study & unified orchestrator
# ---------------------------------------------------------------------------
def test_annual_8760_hourly_mv_study_5p_reconciliation_and_fault_detection() -> None:
    hours = 8760
    # Deterministic seasonal + diurnal outdoor temperature curve (-2 °C to 32 °C)
    base_temps = [
        15.0
        - 12.0 * math.cos(2.0 * math.pi * h / hours)
        - 5.0 * math.cos(2.0 * math.pi * (h % 24) / 24.0)
        for h in range(hours)
    ]
    # Baseline 5P energy with small deterministic zero-mean noise (~2% CV(RMSE))
    true_b0 = 40.0
    true_bh = 3.5
    true_bc = 4.2
    true_tbh = 14.0
    true_tbc = 22.0
    base_energy = [
        true_b0
        + true_bh * max(0.0, true_tbh - t)
        + true_bc * max(0.0, t - true_tbc)
        + (1.2 if h % 2 == 0 else -1.2)
        for h, t in enumerate(base_temps)
    ]

    # Reporting year slightly warmer (+0.5 °C) with 18% ECM savings, EXCEPT a
    # 12-hour HVAC stuck-damper fault at hours 4000..4011 causing +25 kWh/h excess
    rep_temps = [t + 0.5 for t in base_temps]
    rep_energy: list[float] = []
    for h, t in enumerate(rep_temps):
        ideal_base = (
            true_b0
            + true_bh * max(0.0, true_tbh - t)
            + true_bc * max(0.0, t - true_tbc)
        )
        if 4000 <= h <= 4011:
            rep_energy.append(ideal_base + 25.0)
        else:
            rep_energy.append(0.82 * ideal_base)

    study = evaluate_ipmvp_mv_study(
        {
            "baseline_temp_c": base_temps,
            "baseline_energy_kwh": base_energy,
            "reporting_temp_c": rep_temps,
            "reporting_energy_kwh": rep_energy,
            "model_type": "5P",
            "granularity": "hourly",
            "confidence_level_pct": 95.0,
            "enpi_denominator": 1000.0,
            "min_consecutive_steps": 6,
            "anomaly_threshold_kwh": 100.0,
        }
    )

    assert study["granularity"] == "hourly"
    assert study["model_type"] == "5P"
    assert study["baseline_model"]["balance_temp_heat_c"] == pytest.approx(
        true_tbh, abs=0.25
    )
    assert study["baseline_model"]["balance_temp_cool_c"] == pytest.approx(
        true_tbc, abs=0.25
    )

    ver = study["ashrae14_verification"]
    assert ver["n_samples"] == hours
    assert ver["n_reporting"] == hours
    assert ver["ashrae14_compliant"] is True
    assert ver["cv_rmse_pct"] < 5.0
    assert abs(ver["nmbe_pct"]) < 1e-9
    assert ver["fsu_pct"] is not None
    assert ver["fsu_pct"] < 5.0
    assert ver["savings_statistically_significant"] is True

    sav = study["reporting_savings"]
    assert len(sav["cusum_kwh"]) == hours
    assert sav["reconciliation"]["all_reconciled"] is True
    assert sav["cusum_kwh"][-1] == pytest.approx(sav["total_avoided_kwh"], rel=1e-12)
    assert sav["savings_pct"] == pytest.approx(17.9, abs=0.3)

    # Embedded 12-hour fault detected cleanly
    assert sav["anomaly_detected"] is True
    assert len(sav["anomalies"]) == 1
    fault = sav["anomalies"][0]
    assert fault["start_index"] == 4000
    assert fault["end_index"] == 4011
    assert fault["consecutive_steps"] == 12
    assert fault["magnitude_kwh"] == pytest.approx(300.0, abs=5.0)

    summary = study["audit_summary"]
    assert summary["mv_verified"] is True
    assert summary["all_reconciled"] is True
    assert summary["anomaly_count"] == 1


def test_mv_study_with_explicit_t_stat_and_non_verified_negative_savings() -> None:
    base_temps = [0.0, 5.0, 10.0, 15.0, 20.0, 25.0, 30.0, 35.0]
    base_energy = [200.0 + 6.0 * t for t in base_temps]
    rep_temps = [5.0, 10.0, 15.0, 20.0, 25.0, 30.0]
    # Reporting energy HIGHER than baseline -> negative savings -> not mv_verified
    rep_energy = [200.0 + 6.0 * t + 15.0 for t in rep_temps]

    study = evaluate_ipmvp_mv_study(
        {
            "baseline_temp_c": base_temps,
            "baseline_energy_kwh": base_energy,
            "reporting_temp_c": rep_temps,
            "reporting_energy_kwh": rep_energy,
            "model_type": "2P",
            "granularity": "monthly",
            "t_stat": 1.94318,
            "non_routine_adjustments_kwh": [0.0] * len(rep_temps),
        }
    )

    assert study["ashrae14_verification"]["t_stat"] == 1.94318
    assert study["ashrae14_verification"]["fsu_pct"] is None
    assert study["ashrae14_verification"]["savings_statistically_significant"] is False
    assert study["audit_summary"]["ashrae14_compliant"] is True
    assert study["audit_summary"]["all_reconciled"] is True
    assert study["audit_summary"]["mv_verified"] is False
    assert study["audit_summary"]["anomaly_detected"] is True

    # Also cover explicit balance_temp passthrough in evaluate_ipmvp_mv_study
    study_3ph = evaluate_ipmvp_mv_study(
        {
            "baseline_temp_c": base_temps,
            "baseline_energy_kwh": [
                150.0 + 10.0 * max(0.0, 18.0 - t) for t in base_temps
            ],
            "reporting_temp_c": rep_temps,
            "reporting_energy_kwh": [
                0.85 * (150.0 + 10.0 * max(0.0, 18.0 - t)) for t in rep_temps
            ],
            "model_type": "3P_H",
            "balance_temp_heat_c": 18.0,
        }
    )
    assert study_3ph["audit_summary"]["mv_verified"] is True
    assert study_3ph["baseline_model"]["balance_temp_heat_c"] == 18.0


def test_zero_drift_identical_baseline_reporting_has_no_false_anomalies() -> None:
    """Regression: ULP / refinement dust on identical zero-drift series must not trigger drift flags."""
    cases: list[tuple[str, list[float], list[float], dict[str, Any]]] = [
        (
            "2P",
            [0.0, 5.0, 10.0, 15.0, 20.0, 25.0, 30.0],
            [250.0 + 12.5 * t for t in [0.0, 5.0, 10.0, 15.0, 20.0, 25.0, 30.0]],
            {},
        ),
        (
            "3P_H",
            [-2.0, 2.0, 5.0, 8.0, 11.0, 14.0, 16.0, 19.0, 22.0, 26.0, 30.0],
            [
                180.0 + 15.0 * max(0.0, 15.5 - t)
                for t in [-2.0, 2.0, 5.0, 8.0, 11.0, 14.0, 16.0, 19.0, 22.0, 26.0, 30.0]
            ],
            {"balance_temp_heat_c": 15.5},
        ),
        (
            "3P_H",
            [0.0, 3.0, 6.0, 9.0, 12.0, 14.0, 17.0, 20.0, 24.0, 28.0],
            [
                120.0 + 9.5 * max(0.0, 15.32 - t)
                for t in [0.0, 3.0, 6.0, 9.0, 12.0, 14.0, 17.0, 20.0, 24.0, 28.0]
            ],
            {},
        ),
        (
            "3P_C",
            [5.0, 9.0, 13.0, 17.0, 20.0, 22.0, 25.0, 28.0, 32.0, 36.0],
            [
                210.0 + 18.0 * max(0.0, t - 21.37)
                for t in [5.0, 9.0, 13.0, 17.0, 20.0, 22.0, 25.0, 28.0, 32.0, 36.0]
            ],
            {},
        ),
        (
            "5P",
            [
                -4.0,
                0.0,
                4.0,
                8.0,
                11.0,
                14.0,
                16.0,
                18.0,
                20.0,
                22.0,
                25.0,
                28.0,
                32.0,
                35.0,
            ],
            [
                300.0 + 14.0 * max(0.0, 12.4 - t) + 20.0 * max(0.0, t - 22.6)
                for t in [
                    -4.0,
                    0.0,
                    4.0,
                    8.0,
                    11.0,
                    14.0,
                    16.0,
                    18.0,
                    20.0,
                    22.0,
                    25.0,
                    28.0,
                    32.0,
                    35.0,
                ]
            ],
            {},
        ),
    ]

    for model_type, temps, energy, extra in cases:
        study = evaluate_ipmvp_mv_study(
            {
                "baseline_temp_c": temps,
                "baseline_energy_kwh": energy,
                "reporting_temp_c": temps,
                "reporting_energy_kwh": energy,
                "model_type": model_type,
                **extra,
            }
        )
        sav = study["reporting_savings"]
        assert sav["anomaly_detected"] is False, (
            f"False anomaly for {model_type} {extra}"
        )
        assert sav["anomalies"] == []
        assert sav["sustained_positive_drift_detected"] is False
        assert sav["positive_drift_events"] == []
        assert sav["reconciliation"]["all_reconciled"] is True


def test_flat_constant_baseload_returns_r_squared_one() -> None:
    """Regression: constant noiseless baseload must yield r_squared == 1.0 despite OLS ULP dust."""
    temps = [0.0, 5.0, 10.0, 20.0, 25.0, 30.0]
    flat_energy = [100.0] * 6

    fit_2p = fit_ipmvp_baseline_model(
        {
            "baseline_temp_c": temps,
            "baseline_energy_kwh": flat_energy,
            "model_type": "2P",
        }
    )
    assert fit_2p["ashrae14_fit"]["r_squared"] == 1.0
    assert fit_2p["ashrae14_fit"]["ashrae14_compliant"] is True

    fit_3ph_explicit = fit_ipmvp_baseline_model(
        {
            "baseline_temp_c": temps,
            "baseline_energy_kwh": flat_energy,
            "model_type": "3P_H",
            "balance_temp_heat_c": 15.0,
        }
    )
    assert fit_3ph_explicit["ashrae14_fit"]["r_squared"] == 1.0

    fit_3ph_searched = fit_ipmvp_baseline_model(
        {
            "baseline_temp_c": temps,
            "baseline_energy_kwh": flat_energy,
            "model_type": "3P_H",
        }
    )
    assert fit_3ph_searched["ashrae14_fit"]["r_squared"] == 1.0


def test_fine_grid_step_on_wide_span_uses_clamped_effective_step_bracket() -> None:
    """Regression: fine grid_step_c < span/max_points must bracket with effective_step, not raw grid_step_c."""
    temps = [float(t) for t in range(-5, 36, 3)]  # 40 °C span (-5..34 °C)
    true_tbh = 15.37
    energy_3ph = [180.0 + 15.0 * max(0.0, true_tbh - t) for t in temps]

    fit_3ph = fit_ipmvp_baseline_model(
        {
            "baseline_temp_c": temps,
            "baseline_energy_kwh": energy_3ph,
            "model_type": "3P_H",
            "grid_step_c": 0.05,
        }
    )
    assert fit_3ph["balance_temp_heat_c"] == pytest.approx(true_tbh, abs=1e-9)
    assert fit_3ph["ashrae14_fit"]["r_squared"] >= 0.9999999999

    true_5p_bh = 12.37
    true_5p_bc = 23.63
    energy_5p = [
        300.0 + 14.0 * max(0.0, true_5p_bh - t) + 20.0 * max(0.0, t - true_5p_bc)
        for t in temps
    ]
    fit_5p = fit_ipmvp_baseline_model(
        {
            "baseline_temp_c": temps,
            "baseline_energy_kwh": energy_5p,
            "model_type": "5P",
            "grid_step_c": 0.05,
        }
    )
    assert fit_5p["balance_temp_heat_c"] == pytest.approx(true_5p_bh, abs=1e-9)
    assert fit_5p["balance_temp_cool_c"] == pytest.approx(true_5p_bc, abs=1e-9)
    assert fit_5p["ashrae14_fit"]["r_squared"] >= 0.9999999999


# ---------------------------------------------------------------------------
# Strict validation, singularity, collinearity, and precedence-bug guards
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "bad_val",
    [math.nan, math.inf, -math.inf, True, False, "10.0", None],
)
def test_rejects_nan_inf_bool_and_non_numeric_values(bad_val: Any) -> None:
    with pytest.raises(ValueError):
        fit_ipmvp_baseline_model(
            {
                "baseline_temp_c": [10.0, 15.0, 20.0, bad_val],
                "baseline_energy_kwh": [100.0, 110.0, 120.0, 130.0],
                "model_type": "2P",
            }
        )

    with pytest.raises(ValueError):
        evaluate_ashrae14_fit(
            {
                "actual_kwh": [100.0, 110.0, 120.0, 130.0],
                "predicted_kwh": [100.0, 110.0, 120.0, 130.0],
                "savings_fraction": bad_val if bad_val is not None else math.nan,
            }
        )


def test_singular_and_collinear_design_matrices_raise() -> None:
    # Constant temperature -> collinear 2P design matrix
    with pytest.raises(ValueError, match="singular|collinear"):
        fit_ipmvp_baseline_model(
            {
                "baseline_temp_c": [20.0, 20.0, 20.0, 20.0, 20.0],
                "baseline_energy_kwh": [100.0, 105.0, 110.0, 115.0, 120.0],
                "model_type": "2P",
            }
        )

    # Constant temperature with omitted change-point in 3P_H
    with pytest.raises(ValueError, match="singular|collinear"):
        fit_ipmvp_baseline_model(
            {
                "baseline_temp_c": [20.0, 20.0, 20.0, 20.0, 20.0],
                "baseline_energy_kwh": [100.0, 105.0, 110.0, 115.0, 120.0],
                "model_type": "3P_H",
            }
        )

    # All temperatures above balance_temp_heat_c -> zero heating column
    with pytest.raises(ValueError, match="singular|collinear"):
        fit_ipmvp_baseline_model(
            {
                "baseline_temp_c": [20.0, 22.0, 25.0, 28.0, 30.0],
                "baseline_energy_kwh": [100.0, 105.0, 110.0, 115.0, 120.0],
                "model_type": "3P_H",
                "balance_temp_heat_c": 15.0,
            }
        )

    # All temperatures below balance_temp_cool_c -> zero cooling column
    with pytest.raises(ValueError, match="singular|collinear"):
        fit_ipmvp_baseline_model(
            {
                "baseline_temp_c": [0.0, 4.0, 8.0, 12.0, 15.0],
                "baseline_energy_kwh": [200.0, 180.0, 160.0, 140.0, 120.0],
                "model_type": "3P_C",
                "balance_temp_cool_c": 25.0,
            }
        )

    # Candidate temperatures all outside data range -> no valid change-point
    with pytest.raises(ValueError, match="No valid non-singular"):
        fit_ipmvp_baseline_model(
            {
                "baseline_temp_c": [10.0, 12.0, 15.0, 18.0, 20.0],
                "baseline_energy_kwh": [200.0, 180.0, 150.0, 150.0, 150.0],
                "model_type": "3P_H",
                "candidate_temps_c": [0.0, 5.0],
            }
        )

    with pytest.raises(ValueError, match="No valid non-singular"):
        fit_ipmvp_baseline_model(
            {
                "baseline_temp_c": [10.0, 12.0, 14.0, 16.0, 18.0, 20.0],
                "baseline_energy_kwh": [200.0, 180.0, 160.0, 160.0, 180.0, 200.0],
                "model_type": "5P",
                "candidate_temps_c": [0.0, 5.0],
            }
        )


def test_insufficient_points_and_domain_validation_errors() -> None:
    # n <= p rejected for 2P (n=2), 3P_H (n=3), 5P (n=5)
    with pytest.raises(ValueError, match="Insufficient"):
        fit_ipmvp_baseline_model(
            {
                "baseline_temp_c": [10.0, 20.0],
                "baseline_energy_kwh": [100.0, 120.0],
                "model_type": "2P",
            }
        )
    with pytest.raises(ValueError, match="Insufficient"):
        fit_ipmvp_baseline_model(
            {
                "baseline_temp_c": [10.0, 15.0, 20.0],
                "baseline_energy_kwh": [150.0, 100.0, 100.0],
                "model_type": "3P_H",
                "balance_temp_heat_c": 15.0,
            }
        )
    with pytest.raises(ValueError, match="Insufficient"):
        fit_ipmvp_baseline_model(
            {
                "baseline_temp_c": [5.0, 10.0, 15.0, 25.0, 30.0],
                "baseline_energy_kwh": [150.0, 120.0, 100.0, 120.0, 150.0],
                "model_type": "5P",
                "balance_temp_heat_c": 14.0,
                "balance_temp_cool_c": 22.0,
            }
        )
    with pytest.raises(ValueError, match="Insufficient"):
        evaluate_ashrae14_fit(
            {
                "actual_kwh": [100.0, 110.0],
                "predicted_kwh": [100.0, 110.0],
                "parameter_count": 2,
            }
        )

    # Non-positive mean_actual
    with pytest.raises(ValueError, match="strictly positive"):
        evaluate_ashrae14_fit(
            {
                "actual_kwh": [0.0, 0.0, 0.0, 0.0],
                "predicted_kwh": [0.0, 0.0, 0.0, 0.0],
                "parameter_count": 2,
            }
        )

    # Conflicting / mutually exclusive / inapplicable / unknown keys (zero silent overrides)
    with pytest.raises(ValueError, match="not both"):
        evaluate_ashrae14_fit(
            {
                "actual_kwh": [100.0, 110.0, 120.0, 130.0],
                "predicted_kwh": [100.0, 110.0, 120.0, 130.0],
                "t_stat": 2.0,
                "confidence_level_pct": 95.0,
            }
        )
    with pytest.raises(ValueError, match="not both"):
        evaluate_ipmvp_mv_study(
            {
                "baseline_temp_c": [10.0, 15.0, 20.0, 25.0],
                "baseline_energy_kwh": [100.0, 110.0, 120.0, 130.0],
                "reporting_temp_c": [12.0, 18.0],
                "reporting_energy_kwh": [95.0, 105.0],
                "model_type": "2P",
                "t_stat": 2.0,
                "confidence_level_pct": 90.0,
            }
        )
    with pytest.raises(ValueError, match="not both"):
        fit_ipmvp_baseline_model(
            {
                "baseline_temp_c": [0.0, 10.0, 15.0, 20.0, 25.0],
                "baseline_energy_kwh": [200.0, 150.0, 100.0, 100.0, 100.0],
                "model_type": "3P_H",
                "candidate_temps_c": [14.0, 15.0],
                "grid_step_c": 0.5,
            }
        )
    with pytest.raises(ValueError, match="not applicable"):
        fit_ipmvp_baseline_model(
            {
                "baseline_temp_c": [10.0, 15.0, 20.0, 25.0],
                "baseline_energy_kwh": [100.0, 110.0, 120.0, 130.0],
                "model_type": "2P",
                "balance_temp_heat_c": 15.0,
            }
        )
    with pytest.raises(ValueError, match="not applicable"):
        fit_ipmvp_baseline_model(
            {
                "baseline_temp_c": [0.0, 10.0, 15.0, 20.0, 25.0],
                "baseline_energy_kwh": [200.0, 150.0, 100.0, 100.0, 100.0],
                "model_type": "3P_H",
                "balance_temp_cool_c": 22.0,
            }
        )
    with pytest.raises(ValueError, match="only valid when searching"):
        fit_ipmvp_baseline_model(
            {
                "baseline_temp_c": [0.0, 10.0, 15.0, 20.0, 25.0],
                "baseline_energy_kwh": [200.0, 150.0, 100.0, 100.0, 100.0],
                "model_type": "3P_H",
                "balance_temp_heat_c": 15.0,
                "grid_step_c": 0.5,
            }
        )
    with pytest.raises(ValueError, match="<="):
        fit_ipmvp_baseline_model(
            {
                "baseline_temp_c": [0.0, 5.0, 10.0, 15.0, 20.0, 25.0, 30.0],
                "baseline_energy_kwh": [
                    200.0,
                    180.0,
                    150.0,
                    150.0,
                    150.0,
                    180.0,
                    210.0,
                ],
                "model_type": "5P",
                "balance_temp_heat_c": 24.0,
                "balance_temp_cool_c": 18.0,
            }
        )
    with pytest.raises(ValueError, match="Unexpected key"):
        evaluate_ashrae14_fit(
            {
                "actual_kwh": [100.0, 110.0, 120.0, 130.0],
                "predicted_kwh": [100.0, 110.0, 120.0, 130.0],
                "bogus_param": 123,
            }
        )

    # Unsupported model_type, granularity, confidence_level, lengths, non-mapping
    with pytest.raises(ValueError):
        evaluate_ashrae14_fit("not-a-dict")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="Unsupported model_type"):
        fit_ipmvp_baseline_model(
            {
                "baseline_temp_c": [10.0, 15.0, 20.0, 25.0],
                "baseline_energy_kwh": [100.0, 110.0, 120.0, 130.0],
                "model_type": "4P",
            }
        )
    with pytest.raises(ValueError, match="must be a string"):
        fit_ipmvp_baseline_model(
            {
                "baseline_temp_c": [10.0, 15.0, 20.0, 25.0],
                "baseline_energy_kwh": [100.0, 110.0, 120.0, 130.0],
                "model_type": 2,
            }
        )
    with pytest.raises(ValueError, match="Unsupported granularity"):
        evaluate_ashrae14_fit(
            {
                "actual_kwh": [100.0, 110.0, 120.0, 130.0],
                "predicted_kwh": [100.0, 110.0, 120.0, 130.0],
                "granularity": "daily",
            }
        )
    with pytest.raises(ValueError, match="must be 'monthly' or 'hourly'"):
        evaluate_ashrae14_fit(
            {
                "actual_kwh": [100.0, 110.0, 120.0, 130.0],
                "predicted_kwh": [100.0, 110.0, 120.0, 130.0],
                "granularity": 12,
            }
        )
    with pytest.raises(ValueError, match="Unsupported confidence_level_pct"):
        evaluate_ashrae14_fit(
            {
                "actual_kwh": [100.0, 110.0, 120.0, 130.0],
                "predicted_kwh": [100.0, 110.0, 120.0, 130.0],
                "confidence_level_pct": 80.0,
            }
        )
    with pytest.raises(ValueError, match="same length"):
        evaluate_ashrae14_fit(
            {
                "actual_kwh": [100.0, 110.0, 120.0],
                "predicted_kwh": [100.0, 110.0],
            }
        )
    with pytest.raises(ValueError, match="same length"):
        fit_ipmvp_baseline_model(
            {
                "baseline_temp_c": [10.0, 20.0, 30.0],
                "baseline_energy_kwh": [100.0, 110.0],
                "model_type": "2P",
            }
        )
    with pytest.raises(ValueError, match="must not be empty"):
        evaluate_ashrae14_fit({"actual_kwh": [], "predicted_kwh": []})
    with pytest.raises(ValueError, match="must be a non-empty sequence"):
        evaluate_ashrae14_fit({"actual_kwh": "123", "predicted_kwh": "123"})
    with pytest.raises(ValueError, match="positive integer"):
        evaluate_ashrae14_fit(
            {
                "actual_kwh": [100.0, 110.0, 120.0, 130.0],
                "predicted_kwh": [100.0, 110.0, 120.0, 130.0],
                "parameter_count": True,
            }
        )
    with pytest.raises(ValueError, match=">= 1"):
        evaluate_ashrae14_fit(
            {
                "actual_kwh": [100.0, 110.0, 120.0, 130.0],
                "predicted_kwh": [100.0, 110.0, 120.0, 130.0],
                "parameter_count": 0,
            }
        )
    with pytest.raises(ValueError, match="strictly positive"):
        evaluate_ashrae14_fit(
            {
                "actual_kwh": [100.0, 110.0, 120.0, 130.0],
                "predicted_kwh": [100.0, 110.0, 120.0, 130.0],
                "t_stat": -1.5,
            }
        )


def test_savings_validation_errors() -> None:
    valid_model = {
        "model_type": "2P",
        "coefficients": {"intercept": 100.0, "temp_slope": 2.0},
    }
    with pytest.raises(ValueError, match="same length"):
        evaluate_ipmvp_savings_and_cusum(
            {
                "baseline_model": valid_model,
                "reporting_temp_c": [10.0, 20.0],
                "reporting_energy_kwh": [100.0],
            }
        )
    with pytest.raises(ValueError, match="must match"):
        evaluate_ipmvp_savings_and_cusum(
            {
                "baseline_model": valid_model,
                "reporting_temp_c": [10.0, 20.0],
                "reporting_energy_kwh": [100.0, 110.0],
                "non_routine_adjustments_kwh": [5.0],
            }
        )
    with pytest.raises(ValueError, match="non-negative"):
        evaluate_ipmvp_savings_and_cusum(
            {
                "baseline_model": valid_model,
                "reporting_temp_c": [10.0, 20.0],
                "reporting_energy_kwh": [100.0, 110.0],
                "anomaly_threshold_kwh": -1.0,
            }
        )
    with pytest.raises(ValueError, match="total_adjusted_baseline_kwh"):
        evaluate_ipmvp_savings_and_cusum(
            {
                "baseline_model": valid_model,
                "reporting_temp_c": [10.0, 20.0],
                "reporting_energy_kwh": [10.0, 10.0],
                "non_routine_adjustments_kwh": [-200.0, -200.0],
            }
        )
    with pytest.raises(ValueError, match="<="):
        evaluate_ipmvp_savings_and_cusum(
            {
                "baseline_model": {
                    "model_type": "5P",
                    "coefficients": {
                        "intercept": 100.0,
                        "heating_slope": 5.0,
                        "cooling_slope": 5.0,
                    },
                    "balance_temp_heat_c": 25.0,
                    "balance_temp_cool_c": 18.0,
                },
                "reporting_temp_c": [10.0, 20.0],
                "reporting_energy_kwh": [100.0, 110.0],
            }
        )
