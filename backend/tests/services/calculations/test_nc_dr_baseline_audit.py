"""Pure-calculation unit tests for EU NC DR CBL benchmarking and 15-min MTU audit."""

from __future__ import annotations

import ast
import math
from pathlib import Path

import pytest

from app.services.calculations.nc_dr_baseline_audit import (
    METHOD_ORDER,
    audit_baseline_gaming_risk,
    benchmark_nc_dr_cbl_methods,
    evaluate_mtu_15min_settlement_alignment,
)


def _make_clean_weather_fixture() -> dict[str, object]:
    """Build 12 historical days with exact linear heating-degree-hour sensitivity."""
    base_curve = [100.0 + 10.0 * math.sin((h - 6) * math.pi / 12.0) for h in range(24)]
    hist_temps: list[list[float]] = []
    hist_loads: list[list[float]] = []
    # Varied temperatures between 4 C and 15 C across 12 days
    for d in range(12):
        temp_day = [4.0 + d * 1.0 for _ in range(24)]
        load_day = [
            base_curve[h] + 5.0 * max(0.0, 18.0 - temp_day[h]) for h in range(24)
        ]
        hist_temps.append(temp_day)
        hist_loads.append(load_day)

    # Cold event day: 2.0 C everywhere -> +37.5 kW legitimate weather lift over hist avg (9.5 C)
    evt_temp = [2.0 for _ in range(24)]
    counterfactual = [
        base_curve[h] + 5.0 * max(0.0, 18.0 - evt_temp[h]) for h in range(24)
    ]
    event_window = [16, 17, 18, 19]
    pre_window = [13, 14, 15]
    metered = [
        (counterfactual[h] - 50.0 if h in event_window else counterfactual[h])
        for h in range(24)
    ]
    return {
        "historical_days_kw": hist_loads,
        "event_day_metered_kw": metered,
        "counterfactual_true_load_kw": counterfactual,
        "event_window_indices": event_window,
        "pre_event_window_indices": pre_window,
        "post_event_window_indices": [20, 21],
        "historical_days_temp_c": hist_temps,
        "event_day_temp_c": evt_temp,
        "dt_hours": 1.0,
        "dr_activation_price_eur_per_mwh": 200.0,
        "brp_imbalance_price_eur_per_mwh": 120.0,
        "sda_cap_fraction": 0.20,
        "expected_weather_shift_kw": 37.5,
    }


def _make_sandbagging_fixture() -> dict[str, object]:
    """Build synthetic +30% pre-event sandbagging fixture on a normal weather day."""
    hist_loads: list[list[float]] = []
    for d in range(12):
        day_delta = (d - 5.5) * 0.4
        hist_loads.append([200.0 + day_delta for _ in range(24)])

    counterfactual = [200.0 for _ in range(24)]
    event_window = [16, 17, 18, 19]
    pre_window = [13, 14, 15]
    metered: list[float] = []
    for h in range(24):
        if h in pre_window:
            metered.append(260.0)  # +30% unexplained pre-event sandbagging
        elif h in event_window:
            metered.append(160.0)  # true curtailment = 40 kW * 4h = 160 kWh
        elif h in (20, 21):
            metered.append(215.0)
        else:
            metered.append(200.0)

    return {
        "historical_days_kw": hist_loads,
        "event_day_metered_kw": metered,
        "counterfactual_true_load_kw": counterfactual,
        "event_window_indices": event_window,
        "pre_event_window_indices": pre_window,
        "post_event_window_indices": [20, 21],
        "dt_hours": 1.0,
        "dr_activation_price_eur_per_mwh": 200.0,
        "brp_imbalance_price_eur_per_mwh": 130.0,
        "sda_cap_fraction": 0.20,
        "expected_weather_shift_kw": 0.0,
    }


def test_module_is_pure_stdlib_and_uses_fsum() -> None:
    """Verify nc_dr_baseline_audit imports only stdlib and avoids bare float sum()."""
    module_path = (
        Path(__file__).resolve().parents[3]
        / "app"
        / "services"
        / "calculations"
        / "nc_dr_baseline_audit.py"
    )
    tree = ast.parse(module_path.read_text(encoding="utf-8"))
    allowed_imports = {"__future__", "math", "typing"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name in allowed_imports
        elif isinstance(node, ast.ImportFrom):
            assert node.module in allowed_imports
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            assert node.func.id != "sum", "Use math.fsum instead of bare sum()"


def test_benchmark_five_cbls_exact_settlement_conservation_and_weather_ols() -> None:
    """All 5 CBL methods conserve Aggregator+BRP==DMD within 1e-6 and OLS recovers cold snap."""
    fixture = _make_clean_weather_fixture()
    result = benchmark_nc_dr_cbl_methods(fixture)

    assert result["all_settlements_conserved"] is True
    assert result["weather_regression_used_temperature"] is True
    assert result["best_method_id"] == "weather_regression"
    assert [m["method_id"] for m in result["methods"]] == list(METHOD_ORDER)

    by_id = {m["method_id"]: m for m in result["methods"]}
    for method in result["methods"]:
        total_settled = method["aggregator_settlement_eur"] + method["brp_transfer_eur"]
        assert abs(total_settled - method["fair_dmd_value_eur"]) <= 1e-6
        assert method["settlement_conserved"] is True
        assert method["true_curtailment_kwh"] == pytest.approx(200.0, abs=1e-9)

    # Exact linear HDH model recovered to high precision by regularized OLS
    ols = by_id["weather_regression"]
    assert ols["rrmse_pct"] < 1e-3
    assert abs(ols["brp_transfer_eur"]) < 1e-4
    assert ols["rrmse_reduction_vs_ten_of_ten_pct"] > 10.0


def test_benchmark_constant_temperature_ridge_does_not_fail_and_no_temp_fallback() -> (
    None
):
    """Singular/constant temperature history and omitted temperature both succeed cleanly."""
    fixture = _make_sandbagging_fixture()
    # Case 1: No temperature provided
    no_temp = benchmark_nc_dr_cbl_methods(fixture)
    assert no_temp["weather_regression_used_temperature"] is False
    assert no_temp["all_settlements_conserved"] is True

    # Case 2: Identical constant temperatures across all days & hours (singular X^T X without ridge)
    const_fixture = dict(fixture)
    const_fixture["historical_days_temp_c"] = [[10.0] * 24 for _ in range(12)]
    const_fixture["event_day_temp_c"] = [10.0] * 24
    const_res = benchmark_nc_dr_cbl_methods(const_fixture)
    assert const_res["weather_regression_used_temperature"] is True
    assert const_res["all_settlements_conserved"] is True
    ols = next(
        m for m in const_res["methods"] if m["method_id"] == "weather_regression"
    )
    assert all(math.isfinite(val) for val in ols["cbl_kw"])


def test_gaming_audit_clean_weather_low_vs_sandbagging_high() -> None:
    """Clean weather shift stays 'low'; +30% pre-event sandbagging triggers 'high' & unearned payout."""
    clean_audit = audit_baseline_gaming_risk(_make_clean_weather_fixture())
    assert clean_audit["risk_tier"] == "low"
    assert clean_audit["composite_risk_score"] < 25.0
    assert clean_audit["unearned_payout_eur"] <= 1e-6

    sandbag_audit = audit_baseline_gaming_risk(_make_sandbagging_fixture())
    assert sandbag_audit["risk_tier"] == "high"
    assert sandbag_audit["composite_risk_score"] >= 60.0
    assert sandbag_audit["pre_event_inflation_zscore"] > 5.0
    assert sandbag_audit["sda_manipulation_index"] == pytest.approx(0.30, abs=0.02)
    assert sandbag_audit["dmd_divergence_kwh"] > 150.0
    assert sandbag_audit["unearned_payout_eur"] > 30.0
    assert "REQUIRE_DMD_SUBMETER" in sandbag_audit["mitigation_flags"]
    assert "SWITCH_TO_WEATHER_REGRESSION_CBL" in sandbag_audit["mitigation_flags"]
    assert "CAP_SDA_SYMMETRIC" in sandbag_audit["mitigation_flags"]


def test_gaming_audit_handles_zero_variance_history() -> None:
    """Zero-variance historical baseline uses std floor cleanly without ZeroDivisionError."""
    hist = [[150.0] * 24 for _ in range(10)]
    counterfactual = [150.0] * 24
    metered = [150.0] * 24
    for h in (16, 17, 18, 19):
        metered[h] = 100.0
    res = audit_baseline_gaming_risk(
        {
            "historical_days_kw": hist,
            "event_day_metered_kw": metered,
            "counterfactual_true_load_kw": counterfactual,
            "event_window_indices": [16, 17, 18, 19],
            "pre_event_window_indices": [13, 14, 15],
        }
    )
    assert res["risk_tier"] == "low"
    assert math.isfinite(res["pre_event_inflation_zscore"])
    assert res["pre_event_inflation_zscore"] == pytest.approx(0.0, abs=1e-9)


def test_mtu_15min_energy_conservation_peak_jensen_and_ramp_capture() -> None:
    """15-min vs 60-min MTU conserves energy <= 1e-9 kWh, peak_15 >= peak_60, captures arbitrage."""
    # 8 quarters = 2 hours: Hour 0 has midday negative price spike & PV export; Hour 1 has peak burst
    load_15 = [40.0, 40.0, 40.0, 40.0, 80.0, 110.0, 230.0, 100.0]
    pv_15 = [90.0, 190.0, 210.0, 70.0, 10.0, 5.0, 0.0, 0.0]
    # BESS charges during negative-price quarters (q=1,2) and discharges on high-price burst (q=6)
    bess_15 = [20.0, -70.0, -80.0, 30.0, -40.0, 0.0, 60.0, -20.0]
    price_15 = [10.0, -60.0, -80.0, 20.0, 80.0, 120.0, 260.0, 100.0]

    res = evaluate_mtu_15min_settlement_alignment(
        {
            "load_15min_kw": load_15,
            "pv_15min_kw": pv_15,
            "bess_dispatch_15min_kw": bess_15,
            "price_15min_eur_per_mwh": price_15,
            "capacity_tariff_eur_per_kw": 4.0,
        }
    )

    assert res["n_quarters"] == 8
    assert res["n_hours"] == 2
    assert res["energy_conserved"] is True
    assert res["energy_conservation_error_kwh"] <= 1e-9
    assert res["peak_15min_kw"] >= res["peak_60min_kw"]
    assert res["peak_visibility_delta_kw"] > 0.0
    assert res["intra_hour_ramp_capture_kwh"] > 0.0
    assert res["intra_hour_arbitrage_gain_eur"] > 0.0
    assert res["negative_price_exposure_avoided_eur"] > 0.0
    assert res["brp_imbalance_kwh_15min"] <= res["brp_imbalance_kwh_60min"]
    assert res["brp_imbalance_reduction_pct"] > 0.0


def test_validation_rejects_bad_inputs() -> None:
    """Reject non-multiple-of-4 MTU arrays, NaN, Inf, bool, and <10 historical days."""
    with pytest.raises(ValueError, match="divisible by 4"):
        evaluate_mtu_15min_settlement_alignment(
            {
                "load_15min_kw": [10.0] * 6,
                "pv_15min_kw": [0.0] * 6,
                "price_15min_eur_per_mwh": [50.0] * 6,
            }
        )

    with pytest.raises(ValueError, match="finite number"):
        evaluate_mtu_15min_settlement_alignment(
            {
                "load_15min_kw": [10.0, float("nan"), 10.0, 10.0],
                "pv_15min_kw": [0.0] * 4,
                "price_15min_eur_per_mwh": [50.0] * 4,
            }
        )

    with pytest.raises(ValueError, match="at least 10 days"):
        benchmark_nc_dr_cbl_methods(
            {
                "historical_days_kw": [[100.0] * 8 for _ in range(9)],
                "event_day_metered_kw": [80.0] * 8,
                "counterfactual_true_load_kw": [100.0] * 8,
                "event_window_indices": [4, 5],
            }
        )

    with pytest.raises(ValueError, match="finite number"):
        benchmark_nc_dr_cbl_methods(
            {
                "historical_days_kw": [[100.0] * 8 for _ in range(10)],
                "event_day_metered_kw": [
                    True,
                    80.0,
                    80.0,
                    80.0,
                    80.0,
                    80.0,
                    80.0,
                    80.0,
                ],
                "counterfactual_true_load_kw": [100.0] * 8,
                "event_window_indices": [4, 5],
            }
        )
