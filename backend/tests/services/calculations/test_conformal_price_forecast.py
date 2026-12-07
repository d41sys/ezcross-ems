"""Comprehensive tests for distribution-free conformal price forecasting & BESS arbitrage."""

from __future__ import annotations

import ast
import inspect
import math
import random
import time
from typing import Any

import pytest

from app.services.calculations import conformal_price_forecast as cpf
from app.services.calculations.conformal_price_forecast import (
    calculate_conformal_price_forecast,
    calibrate_split_conformal,
    evaluate_conformal_bess_arbitrage,
    run_adaptive_conformal_inference,
    run_rolling_conformal_forecast,
)


def _assert_all_finite(obj: Any, path: str = "root") -> None:
    """Recursively assert that no NaN or +/-Inf appears in any JSON output."""
    if isinstance(obj, float):
        assert math.isfinite(obj), f"Non-finite float at {path}: {obj!r}"
    elif isinstance(obj, dict):
        for k, v in obj.items():
            _assert_all_finite(v, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            _assert_all_finite(v, f"{path}[{i}]")


# ---------------------------------------------------------------------------
# 1. Purity & AST Compliance
# ---------------------------------------------------------------------------


def test_module_purity_allowed_stdlib_imports_and_no_bare_sum() -> None:
    source = inspect.getsource(cpf)
    tree = ast.parse(source)

    allowed_roots = {
        "__future__",
        "math",
        "dataclasses",
        "collections",
        "typing",
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                assert root in allowed_roots, f"Disallowed import: {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            assert node.module is not None
            root = node.module.split(".")[0]
            assert root in allowed_roots, f"Disallowed from-import: {node.module}"
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                assert node.func.id != "sum", "Bare sum() is forbidden; use math.fsum()"


# ---------------------------------------------------------------------------
# 2. Exact Finite-Sample Split Conformal Prediction
# ---------------------------------------------------------------------------


class TestSplitConformal:
    def test_exact_order_statistic_ranks_and_ieee754_edge_cases(self) -> None:
        # n=9, alpha=0.1 => (n+1)*(1-alpha) = 9.0 => k=9 <= 9 (exact valid)
        scores = [float(i) for i in range(1, 10)]
        res = calibrate_split_conformal(
            {
                "y_cal": scores,
                "y_hat_cal": [0.0] * 9,
                "alpha": 0.1,
                "mode": "symmetric",
            }
        )
        assert res["exact_finite_sample_valid"] is True
        assert res["finite_sample_saturated"] is False
        assert res["global_calibration"]["k"] == 9
        assert res["global_calibration"]["clamped_k"] == 9
        assert res["q_hat"] == 9.0
        assert res["warnings"] == []

        # IEEE-754 tricky case: n=9, alpha=0.7 => 10 * (1 - 0.7) = 3.0000000000000004
        # Exact mathematical ceil(3) MUST be 3, not 4!
        res_fp = calibrate_split_conformal(
            {
                "y_cal": scores,
                "y_hat_cal": [0.0] * 9,
                "alpha": 0.7,
                "mode": "symmetric",
            }
        )
        assert res_fp["global_calibration"]["k"] == 3
        assert res_fp["q_hat"] == 3.0
        assert res_fp["exact_finite_sample_valid"] is True

        # Saturated case: n=8, alpha=0.1 => ceil(9 * 0.9) = 9 > 8
        res_sat = calibrate_split_conformal(
            {
                "y_cal": scores[:8],
                "y_hat_cal": [0.0] * 8,
                "alpha": 0.1,
                "mode": "symmetric",
            }
        )
        assert res_sat["exact_finite_sample_valid"] is False
        assert res_sat["finite_sample_saturated"] is True
        assert res_sat["global_calibration"]["k"] == 9
        assert res_sat["global_calibration"]["clamped_k"] == 8
        assert res_sat["q_hat"] == 8.0
        assert len(res_sat["warnings"]) == 1
        _assert_all_finite(res_sat)

    def test_monte_carlo_exchangeable_finite_sample_coverage_theorem(self) -> None:
        """Verify 1 - alpha <= P(Y in C(X)) <= 1 - alpha + 1/(n+1) on exchangeable heavy-tailed draws."""
        rng = random.Random(20260247)
        alpha = 0.15
        n_cal = 39  # (39+1)*(0.85) = 34 exact; upper bound 0.85 + 1/40 = 0.875
        n_trials = 400
        n_test = 10

        coverages: list[float] = []
        for _ in range(n_trials):
            # Heavy-tailed Laplace / Cauchy-like residuals (ratio of normals, capped mildly only by draw)
            def draw_noise() -> float:
                u = rng.random() - 0.5
                return (
                    -math.copysign(1.0, u)
                    * math.log(max(1e-9, 1.0 - 2.0 * abs(u)))
                    * 25.0
                )

            y_hat_cal = [50.0 + rng.uniform(-30.0, 80.0) for _ in range(n_cal)]
            y_cal = [y_hat_cal[i] + draw_noise() for i in range(n_cal)]
            y_hat_test = [50.0 + rng.uniform(-30.0, 80.0) for _ in range(n_test)]
            y_test = [y_hat_test[i] + draw_noise() for i in range(n_test)]

            res = calibrate_split_conformal(
                {
                    "y_cal": y_cal,
                    "y_hat_cal": y_hat_cal,
                    "y_hat_test": y_hat_test,
                    "y_test": y_test,
                    "alpha": alpha,
                    "mode": "symmetric",
                }
            )
            assert res["exact_finite_sample_valid"] is True
            coverages.append(res["diagnostics"]["picp"])

        mean_cov = math.fsum(coverages) / len(coverages)
        # Theoretical interval is [0.85, 0.875]; allow modest MC sampling tolerance
        assert 0.835 <= mean_cov <= 0.890

    def test_asymmetric_cqr_negative_epex_prices_and_crossing_guard(self) -> None:
        rng = random.Random(42)
        n_cal = 120
        # Skewed EPEX distribution: occasional negative dips (-80) and sharp spikes (+350)
        y_hat_lo_cal: list[float] = []
        y_hat_hi_cal: list[float] = []
        y_cal: list[float] = []
        for i in range(n_cal):
            base = -25.0 if (i % 12 == 0) else 65.0
            y_hat_lo_cal.append(base - 10.0)
            y_hat_hi_cal.append(base + 10.0)
            if i % 15 == 0:
                y_cal.append(base + 180.0)  # upward spike
            elif i % 12 == 0:
                y_cal.append(base - 35.0)  # deep negative solar cannibalization
            else:
                y_cal.append(base + rng.gauss(0.0, 8.0))

        y_hat_lo_test = [-30.0, -10.0, 50.0, 80.0]
        y_hat_hi_test = [-10.0, 10.0, 70.0, 100.0]
        y_test = [-60.0, -5.0, 62.0, 240.0]

        res = calibrate_split_conformal(
            {
                "y_cal": y_cal,
                "y_hat_lo_cal": y_hat_lo_cal,
                "y_hat_hi_cal": y_hat_hi_cal,
                "y_hat_lo_test": y_hat_lo_test,
                "y_hat_hi_test": y_hat_hi_test,
                "y_test": y_test,
                "alpha": 0.1,
                "mode": "cqr",
            }
        )
        assert res["mode"] == "asymmetric"
        assert res["exact_finite_sample_valid"] is True
        # Upper spikes make q_hi strictly larger than q_lo
        assert res["q_hi"] > res["q_lo"]
        preds = res["predictions"]
        # Negative prices are preserved without forcing lo >= 0
        assert preds["lower"][0] < -30.0
        for lo, hi in zip(preds["lower"], preds["upper"]):
            assert lo <= hi

        diag = res["diagnostics"]
        assert diag["negative_price_count"] == 2
        assert diag["negative_price_hit_rate"] == 1.0
        assert diag["high_spike_count"] >= 1
        _assert_all_finite(res)

        # Crossing-guard test: overly wide raw quantile predictions cause negative q_lo & q_hi
        res_cross = calibrate_split_conformal(
            {
                "y_cal": [50.0] * 40,
                "y_hat_lo_cal": [-100.0] * 40,
                "y_hat_hi_cal": [200.0] * 40,
                "y_hat_lo_test": [45.0, 40.0],
                "y_hat_hi_test": [55.0, 60.0],
                "alpha": 0.1,
                "mode": "asymmetric",
            }
        )
        assert res_cross["q_lo"] == -150.0
        assert res_cross["q_hi"] == -150.0
        assert res_cross["predictions"]["crossing_adjusted_count"] == 2
        for lo, hi in zip(
            res_cross["predictions"]["lower"], res_cross["predictions"]["upper"]
        ):
            assert lo <= hi

    def test_asymmetric_signed_residuals_without_quantile_bounds(self) -> None:
        # Skewed residuals around point forecast
        y_hat = [50.0] * 60
        y_cal = [48.0 if i < 30 else 80.0 for i in range(60)]
        res = calibrate_split_conformal(
            {
                "y_cal": y_cal,
                "y_hat_cal": y_hat,
                "y_hat_test": [50.0, -10.0],
                "alpha": 0.1,
                "mode": "asymmetric",
            }
        )
        assert res["q_hi"] == 30.0
        assert res["q_lo"] == 2.0
        assert res["predictions"]["lower"] == [48.0, -12.0]
        assert res["predictions"]["upper"] == [80.0, 20.0]

    def test_mondrian_diurnal_hour_stratification_and_fallback(self) -> None:
        # Hours 12..14 (midday): small residual = 5.0
        # Hours 18..20 (evening peak): large residual = 60.0
        # Other hours: sparse (0 samples) -> must fall back to global quantile
        y_cal: list[float] = []
        y_hat_cal: list[float] = []
        cal_hours: list[int] = []

        for _ in range(30):
            for h in (12, 13, 14):
                y_hat_cal.append(20.0)
                y_cal.append(25.0)
                cal_hours.append(h)
            for h in (18, 19, 20):
                y_hat_cal.append(120.0)
                y_cal.append(180.0)
                cal_hours.append(h)
        # Add 2 samples to hour 3 (below default min_bucket_samples=9 for alpha=0.1)
        for _ in range(2):
            y_hat_cal.append(40.0)
            y_cal.append(41.0)
            cal_hours.append(3)

        res = calibrate_split_conformal(
            {
                "y_cal": y_cal,
                "y_hat_cal": y_hat_cal,
                "cal_hours": cal_hours,
                "stratify_by_hour": True,
                "alpha": 0.1,
                "mode": "symmetric",
                "y_hat_test": [20.0, 120.0, 40.0],
                "test_hours": [12, 19, 3],
                "y_test": [24.0, 175.0, 42.0],
            }
        )
        assert res["stratified_by_hour"] is True
        assert 3 in res["fallback_hours"]
        assert 12 not in res["fallback_hours"]
        assert 19 not in res["fallback_hours"]
        assert res["hourly_calibration"][12]["q_hat"] == 5.0
        assert res["hourly_calibration"][19]["q_hat"] == 60.0
        assert res["hourly_calibration"][3]["used_fallback"] is True
        assert res["predictions"]["width"] == [10.0, 120.0, 2.0 * res["q_hat"]]

        # Also exercise asymmetric hourly stratification branch
        res_asym = calibrate_split_conformal(
            {
                "y_cal": y_cal,
                "y_hat_cal": y_hat_cal,
                "cal_hours": cal_hours,
                "stratify_by_hour": True,
                "min_bucket_samples": 20,
                "alpha": 0.1,
                "mode": "asymmetric",
                "y_hat_test": [20.0, 120.0],
                "test_hours": [12, 19],
            }
        )
        assert res_asym["hourly_calibration"][12]["used_fallback"] is False
        assert res_asym["hourly_calibration"][19]["q_hi"] == 60.0

    def test_exact_diagnostics_hand_verified(self) -> None:
        # Hand-check Winkler, PICP, ACE, PINAW, negative-price & tail metrics
        res = calibrate_split_conformal(
            {
                "y_cal": [10.0] * 20,
                "y_hat_cal": [0.0] * 20,
                "alpha": 0.2,
                "mode": "symmetric",
                "y_hat_test": [-5.0, 5.0, 20.0, 50.0, 100.0],
                # q_hat = 10 => intervals: [-15, 5], [-5, 15], [10, 30], [40, 60], [90, 110]
                "y_test": [-10.0, 5.0, 35.0, 38.0, 105.0],
            }
        )
        d = res["diagnostics"]
        # Covered: idx 0 (-10 in [-15,5]), idx 1 (5 in [-5,15]), idx 4 (105 in [90,110]) => 3/5 = 0.6
        # Above: idx 2 (35 > 30 by 5); Below: idx 3 (38 < 40 by 2)
        assert d["picp"] == pytest.approx(0.6)
        assert d["ace"] == pytest.approx(0.6 - 0.8)
        assert d["mean_width"] == pytest.approx(20.0)
        assert d["price_range"] == pytest.approx(115.0)
        assert d["pinaw"] == pytest.approx(20.0 / 115.0)
        assert d["lower_miscoverage_rate"] == pytest.approx(0.2)
        assert d["upper_miscoverage_rate"] == pytest.approx(0.2)
        # Winkler = mean(20 + (2/0.2)*penalty) = (20 + 20 + (20 + 50) + (20 + 20) + 20) / 5 = 170 / 5 = 34.0
        assert d["winkler_score"] == pytest.approx(34.0)
        # Negative actuals: idx 0 (-10). Predicted negative (lo < 0): idx 0 (-15), idx 1 (-5)
        assert d["negative_price_count"] == 1
        assert d["negative_price_hit_rate"] == pytest.approx(1.0)
        assert d["negative_price_false_alarm_rate"] == pytest.approx(1.0 / 4.0)
        assert d["negative_price_coverage"] == pytest.approx(1.0)

        # Constant actual series PINAW edge cases (mean_width == 0 vs > 0)
        d_zero = cpf._compute_interval_diagnostics(
            [10.0, 10.0], [10.0, 10.0], [10.0, 10.0], 0.1
        )
        assert d_zero["pinaw"] == 0.0
        d_const_wide = cpf._compute_interval_diagnostics(
            [10.0, 10.0], [5.0, 5.0], [15.0, 15.0], 0.1
        )
        assert d_const_wide["pinaw"] is None


# ---------------------------------------------------------------------------
# 3. Adaptive Conformal Inference (Gibbs & Candes 2021)
# ---------------------------------------------------------------------------


class TestAdaptiveConformalInference:
    def test_exact_alpha_update_recurrence_and_telescoping_identity(self) -> None:
        rng = random.Random(101)
        n = 300
        y_hat = [60.0] * n
        y_actual = [60.0 + rng.gauss(0.0, 12.0) for _ in range(n)]
        alpha = 0.1
        gamma = 0.05

        res = run_adaptive_conformal_inference(
            {
                "y_actual": y_actual,
                "y_hat": y_hat,
                "alpha": alpha,
                "gamma": gamma,
                "window_size": 72,
                "mode": "symmetric",
            }
        )
        alphas = res["alpha_trajectory"]
        errs = res["errors"]
        assert len(alphas) == n + 1
        assert len(errs) == n
        for t in range(n):
            expected_next = alphas[t] + gamma * (alpha - errs[t])
            assert alphas[t + 1] == pytest.approx(expected_next, abs=1e-13)
            assert 0.0 <= res["effective_q_levels"][t] <= 1.0

        # Exact telescoping identity: |mean(err) - alpha| == |alpha_0 - alpha_T| / (gamma * T)
        expected_err = abs(alphas[0] - alphas[-1]) / (gamma * n)
        assert res["coverage_error"] == pytest.approx(expected_err, abs=1e-12)
        assert res["telescoping_bound"] == pytest.approx(expected_err, abs=1e-12)
        _assert_all_finite(res)

    def test_aci_recovers_coverage_under_4x_volatility_jump_and_mean_shift(
        self,
    ) -> None:
        """Prove static Split Conformal collapses under 4x regime shift while ACI recovers."""
        rng = random.Random(247)
        n_cal = 200
        n_pre = 150
        n_post = 600
        alpha = 0.1
        gamma = 0.05

        # Calm pre-shift regime: sigma = 5 EUR/MWh
        y_hat_cal = [50.0] * n_cal
        y_cal = [50.0 + rng.gauss(0.0, 5.0) for _ in range(n_cal)]

        # Stream: 150 calm hours followed by abrupt 4x volatility jump (sigma=20) + mean shift (+18)
        y_hat_stream = [50.0] * (n_pre + n_post)
        y_stream = [50.0 + rng.gauss(0.0, 5.0) for _ in range(n_pre)] + [
            68.0 + rng.gauss(0.0, 20.0) for _ in range(n_post)
        ]

        # Static split conformal calibrated on calm regime
        static_res = calibrate_split_conformal(
            {
                "y_cal": y_cal,
                "y_hat_cal": y_hat_cal,
                "y_hat_test": y_hat_stream[n_pre:],
                "y_test": y_stream[n_pre:],
                "alpha": alpha,
                "mode": "symmetric",
            }
        )
        static_post_cov = static_res["diagnostics"]["picp"]

        # ACI warm-started on exact same calm regime
        aci_res = run_adaptive_conformal_inference(
            {
                "y_actual": y_stream,
                "y_hat": y_hat_stream,
                "initial_calibration_y": y_cal,
                "initial_calibration_y_hat": y_hat_cal,
                "alpha": alpha,
                "gamma": gamma,
                "window_size": 96,
                "mode": "symmetric",
            }
        )
        aci_post_errs = aci_res["errors"][n_pre:]
        aci_post_cov = 1.0 - math.fsum(aci_post_errs) / len(aci_post_errs)

        # Static split conformal severely under-covers (< 50%), while ACI stays near 90%
        assert static_post_cov < 0.50
        assert abs(aci_post_cov - (1.0 - alpha)) < 0.03
        assert aci_res["coverage_error"] <= (2.0 / (gamma * len(y_stream)))

    def test_aci_asymmetric_cqr_gamma_zero_and_extreme_alpha_t_bounds(self) -> None:
        rng = random.Random(77)
        n = 180
        y_hat_lo = [30.0] * n
        y_hat_hi = [50.0] * n
        # Sudden huge jump in middle forces alpha_t <= 0, then exact match forces alpha_t >= 1
        y_actual = (
            [40.0 + rng.gauss(0.0, 5.0) for _ in range(60)]
            + [200.0 for _ in range(25)]
            + [40.0 for _ in range(95)]
        )
        res = run_adaptive_conformal_inference(
            {
                "y_actual": y_actual,
                "y_hat_lo": y_hat_lo,
                "y_hat_hi": y_hat_hi,
                "alpha": 0.1,
                "gamma": 0.25,
                "window_size": 48,
                "mode": "cqr",
                "initial_half_width": 2.0,
            }
        )
        assert min(res["alpha_trajectory"]) <= 0.0
        assert max(res["alpha_trajectory"]) >= 1.0
        for lo, hi in zip(res["lower"], res["upper"]):
            assert lo <= hi
        _assert_all_finite(res)

        # Also test gamma=0.0 (static alpha_t) and symmetric empty-start with alpha_t <= 0 / >= 1
        res_static = run_adaptive_conformal_inference(
            {
                "y_actual": [10.0, 12.0, 11.0, 13.0],
                "y_hat": [10.0, 10.0, 10.0, 10.0],
                "alpha": 0.1,
                "gamma": 0.0,
                "window_size": 10,
                "initial_calibration_y": [11.0, 12.0],
                "initial_calibration_y_hat": [10.0, 10.0],
            }
        )
        assert res_static["telescoping_bound"] is None
        assert all(a == pytest.approx(0.1) for a in res_static["alpha_trajectory"])

        # Symmetric alpha_t <= 0 and >= 1 on escalating spikes then flat exact match
        res_sym_ext = run_adaptive_conformal_inference(
            {
                "y_actual": [100.0, 250.0, 600.0, 1500.0, 4000.0] + [50.0] * 35,
                "y_hat": [50.0] * 40,
                "alpha": 0.2,
                "gamma": 0.3,
                "window_size": 12,
                "mode": "symmetric",
            }
        )
        assert min(res_sym_ext["alpha_trajectory"]) <= 0.0
        assert max(res_sym_ext["alpha_trajectory"]) >= 1.0
        _assert_all_finite(res_sym_ext)


# ---------------------------------------------------------------------------
# 4. EnbPI / Rolling Residual Conformal Bands (Weighted + Diurnal + Clipping)
# ---------------------------------------------------------------------------


class TestRollingConformalForecast:
    def test_weighted_quantile_decay_1_equals_exact_split_conformal(self) -> None:
        scores = [3.0, 1.0, 9.0, 4.0, 7.0, 2.0, 8.0, 6.0, 5.0]
        for alpha in (0.1, 0.2, 0.35, 0.7):
            q_split = cpf._split_conformal_quantile(scores, alpha)
            q_w, valid_w, n_eff = cpf._weighted_conformal_quantile(scores, alpha, 1.0)
            assert q_w == q_split.q_hat
            assert valid_w == q_split.exact_finite_sample_valid
            assert n_eff == float(len(scores))

    def test_exponential_decay_adapts_faster_than_unweighted_rolling(self) -> None:
        # 100 steps of tiny residuals (2.0), then 40 steps of large residuals (40.0)
        y_hat = [50.0] * 140
        y_actual = [52.0] * 100 + [90.0] * 40

        res_unweighted = run_rolling_conformal_forecast(
            {
                "y_actual": y_actual,
                "y_hat": y_hat,
                "alpha": 0.1,
                "window_size": 100,
                "decay": 1.0,
            }
        )
        res_weighted = run_rolling_conformal_forecast(
            {
                "y_actual": y_actual,
                "y_hat": y_hat,
                "alpha": 0.1,
                "window_size": 100,
                "decay": 0.90,
            }
        )
        # Weighted Kish effective sample size is strictly smaller than unweighted
        assert (
            res_weighted["effective_sample_size_mean"]
            < res_unweighted["effective_sample_size_mean"]
        )
        # At step 110 (10 steps after jump), weighted quantile has already jumped to 40.0
        assert res_weighted["q_hi_trajectory"][110] == pytest.approx(40.0)
        assert (
            res_weighted["q_hi_trajectory"][110]
            >= res_unweighted["q_hi_trajectory"][110]
        )

    def test_diurnal_rolling_update_lag_24_and_epex_price_clipping(self) -> None:
        n_days = 15
        n = n_days * 24
        hours = [t % 24 for t in range(n)]
        # Midday (h=12) gets extreme negative spikes; evening (h=19) gets extreme high spikes
        y_hat = [-450.0 if h == 12 else (3850.0 if h == 19 else 60.0) for h in hours]
        y_actual = [-530.0 if h == 12 else (4050.0 if h == 19 else 65.0) for h in hours]

        res = run_rolling_conformal_forecast(
            {
                "y_actual": y_actual,
                "y_hat": y_hat,
                "hours": hours,
                "stratify_by_hour": True,
                "min_bucket_samples": 5,
                "alpha": 0.1,
                "window_size": 168,
                "decay": 0.97,
                "update_lag": 24,
                "price_floor": -500.0,
                "price_cap": 4000.0,
                "initial_calibration_y": [65.0] * 24,
                "initial_calibration_y_hat": [60.0] * 24,
                "initial_calibration_hours": list(range(24)),
                "mode": "asymmetric",
            }
        )
        assert res["stratified_by_hour"] is True
        assert res["update_lag"] == 24
        assert any(res["used_hourly_bucket"])
        assert res["clipped_lower_count"] > 0
        assert res["clipped_upper_count"] > 0
        for lo, hi in zip(res["lower"], res["upper"]):
            assert -500.0 <= lo <= hi <= 4000.0
        _assert_all_finite(res)


# ---------------------------------------------------------------------------
# 5. Conservative BESS Arbitrage Risk Envelope & 250+ Fuzz Trials
# ---------------------------------------------------------------------------


class TestConformalBessArbitrage:
    def test_false_positive_cycling_eliminated_by_robust_schedule(self) -> None:
        """Point forecast has narrow spread wiped out by conformal uncertainty."""
        # Point forecast looks marginally profitable: 0.08 -> 0.12 (0.95*0.95*0.12 = 0.1083 > 0.08)
        # Conformal band +/- 0.05 makes worst-case charging 0.13 and discharging 0.07 -> unprofitable!
        res = evaluate_conformal_bess_arbitrage(
            {
                "price_lower": [0.03, 0.07, 0.03, 0.07],
                "price_hat": [0.08, 0.12, 0.08, 0.12],
                "price_upper": [0.13, 0.17, 0.13, 0.17],
                "price_actual": [0.12, 0.08, 0.12, 0.08],  # adverse realization
                "capacity_kwh": 100.0,
                "max_charge_kw": 50.0,
                "max_discharge_kw": 50.0,
                "soc_min": 0.1,
                "soc_max": 0.9,
                "soc_init": 0.1,
                "eta_ch": 0.95,
                "eta_dis": 0.95,
                "dt_hours": 1.0,
                "degradation_eur_per_kwh": 0.005,
                "enforce_terminal_soc": True,
            }
        )
        pt = res["point_schedule"]
        rb = res["robust_schedule"]
        # Point schedule cycles and loses money in both worst-case and adverse actual realization
        assert pt["throughput_kwh"] > 0.0
        assert pt["worst_case_profit_eur"] < 0.0
        assert pt["realized_profit_eur"] < 0.0

        # Robust schedule stays completely idle, guaranteeing 0.0 worst-case loss
        assert rb["throughput_kwh"] == 0.0
        assert rb["worst_case_profit_eur"] == 0.0
        assert rb["realized_profit_eur"] == 0.0
        assert res["summary"]["worst_case_dominance_margin_eur"] > 0.0
        assert res["summary"]["robust_worst_case_non_negative"] is True
        assert res["summary"]["realized_profit_delta_eur"] > 0.0

    def test_exact_analytical_two_step_arbitrage_and_negative_prices(self) -> None:
        # 2-step exact spread: charge 100 kWh-batt at p_hi=0.05, discharge 100 kWh-batt at p_lo=0.30
        # eta_ch=0.8, eta_dis=0.9, deg=0.02 per kWh-batt EFC
        # Grid charge = 100 / 0.8 = 125 kWh => cost = 125 * 0.05 = 6.25 EUR
        # Grid discharge = 100 * 0.9 = 90 kWh => rev = 90 * 0.30 = 27.00 EUR
        # Degradation = 0.02 * 0.5 * (100 + 100) = 2.00 EUR
        # Exact worst-case profit = 27.00 - 6.25 - 2.00 = 18.75 EUR
        res = evaluate_conformal_bess_arbitrage(
            {
                "price_lower": [0.02, 0.30],
                "price_hat": [0.04, 0.35],
                "price_upper": [0.05, 0.40],
                "capacity_kwh": 200.0,
                "max_charge_kw": 200.0,  # c_max = 160 >= 100 (span = 100)
                "max_discharge_kw": 200.0,
                "soc_min": 0.25,
                "soc_max": 0.75,  # usable span = 100 kWh
                "soc_init": 0.25,
                "eta_ch": 0.8,
                "eta_dis": 0.9,
                "dt_hours": 1.0,
                "degradation_eur_per_kwh": 0.02,
                "enforce_terminal_soc": True,
            }
        )
        rb = res["robust_schedule"]
        assert rb["worst_case_profit_eur"] == pytest.approx(18.75, abs=1e-12)
        assert rb["throughput_kwh"] == pytest.approx(100.0, abs=1e-12)
        assert rb["soc_trajectory"][-1] == pytest.approx(0.25, abs=1e-12)
        assert rb["energy_balance_error_kwh"] == pytest.approx(0.0, abs=1e-12)

        # Negative EPEX price: charging gets PAID even in worst case (p_hi = -0.20 < 0)
        res_neg = evaluate_conformal_bess_arbitrage(
            {
                "price_lower": [-0.30, 0.10],
                "price_upper": [-0.20, 0.15],
                "capacity_kwh": 100.0,
                "max_charge_kw": 50.0,
                "max_discharge_kw": 50.0,
                "soc_min": 0.0,
                "soc_max": 1.0,
                "soc_init": 0.0,
                "eta_ch": 0.9,
                "eta_dis": 0.9,
                "dt_hours": 1.0,
                "enforce_terminal_soc": False,
            }
        )
        # Step 0 charges full 50 kW -> 50 kWh grid * (-0.20) = +10.0 EUR, stores 45 kWh
        # Step 1 discharges 45 kWh -> 40.5 kWh grid * 0.10 = +4.05 EUR -> total +14.05 EUR
        assert res_neg["robust_schedule"]["worst_case_profit_eur"] == pytest.approx(
            14.05, abs=1e-12
        )

    def test_degenerate_zero_capacity_or_zero_power_bess(self) -> None:
        res_zero_p = evaluate_conformal_bess_arbitrage(
            {
                "price_lower": [0.05, 0.25],
                "price_upper": [0.06, 0.26],
                "capacity_kwh": 100.0,
                "max_charge_kw": 0.0,
                "max_discharge_kw": 0.0,
                "soc_min": 0.1,
                "soc_max": 0.9,
                "soc_init": 0.5,
            }
        )
        assert res_zero_p["robust_schedule"]["worst_case_profit_eur"] == 0.0
        assert res_zero_p["point_schedule"]["throughput_kwh"] == 0.0

        res_zero_span = evaluate_conformal_bess_arbitrage(
            {
                "price_lower": [0.05, 0.25],
                "price_upper": [0.06, 0.26],
                "capacity_kwh": 100.0,
                "max_charge_kw": 50.0,
                "max_discharge_kw": 50.0,
                "soc_min": 0.5,
                "soc_max": 0.5,
                "soc_init": 0.5,
            }
        )
        assert res_zero_span["robust_schedule"]["worst_case_profit_eur"] == 0.0

    def test_fuzz_260_trials_exact_dominance_and_physics_invariants(self) -> None:
        """260 randomized fuzz trials covering positive, negative, spiky & narrow bands."""
        rng = random.Random(2026247)
        for trial in range(260):
            n = rng.randint(4, 48)
            # Mix normal positive prices, negative EPEX dips, narrow negative bands, and spikes
            p_lo: list[float] = []
            p_hat: list[float] = []
            p_hi: list[float] = []
            p_act: list[float] = []
            for _ in range(n):
                regime = rng.random()
                if regime < 0.18:
                    center = rng.uniform(-0.50, -0.01)  # negative EPEX price
                elif regime < 0.30:
                    center = rng.uniform(0.30, 1.50)  # high price spike
                else:
                    center = rng.uniform(0.01, 0.25)
                half_w = (
                    rng.uniform(0.0, 0.005)
                    if (trial % 7 == 0)
                    else rng.uniform(0.005, 0.15)
                )
                lo = center - half_w
                hi = center + half_w
                p_lo.append(lo)
                p_hat.append(center + rng.uniform(-0.5 * half_w, 0.5 * half_w))
                p_hi.append(hi)
                p_act.append(center + rng.gauss(0.0, max(0.01, half_w)))

            cap = rng.uniform(50.0, 50_000.0)
            p_ch_max = rng.uniform(0.1 * cap, 1.0 * cap)
            p_dis_max = rng.uniform(0.1 * cap, 1.0 * cap)
            soc_min = rng.uniform(0.0, 0.25)
            soc_max = rng.uniform(soc_min + 0.1, 1.0)
            soc_init = rng.uniform(soc_min, soc_max)
            eta_ch = rng.uniform(0.80, 1.0)
            eta_dis = rng.uniform(0.80, 1.0)
            dt = rng.choice([0.25, 0.5, 1.0])
            deg = rng.choice([0.0, 0.005, 0.02, 0.05])
            enforce_term = bool(trial % 2 == 0)

            res = evaluate_conformal_bess_arbitrage(
                {
                    "price_lower": p_lo,
                    "price_hat": p_hat,
                    "price_upper": p_hi,
                    "price_actual": p_act,
                    "capacity_kwh": cap,
                    "max_charge_kw": p_ch_max,
                    "max_discharge_kw": p_dis_max,
                    "soc_min": soc_min,
                    "soc_max": soc_max,
                    "soc_init": soc_init,
                    "eta_ch": eta_ch,
                    "eta_dis": eta_dis,
                    "dt_hours": dt,
                    "degradation_eur_per_kwh": deg,
                    "enforce_terminal_soc": enforce_term,
                }
            )
            pt = res["point_schedule"]
            rb = res["robust_schedule"]

            # Core mathematical dominance & hindsight-oracle regret guarantees
            assert rb["worst_case_profit_eur"] >= pt["worst_case_profit_eur"] - 1e-8
            assert rb["worst_case_profit_eur"] >= -1e-8
            assert rb["best_case_profit_eur"] >= rb["worst_case_profit_eur"] - 1e-8
            assert pt["best_case_profit_eur"] >= pt["worst_case_profit_eur"] - 1e-8
            assert res["summary"]["point_regret_vs_oracle_eur"] >= -1e-8
            assert res["summary"]["robust_regret_vs_oracle_eur"] >= -1e-8

            # Physical feasibility invariants for BOTH schedules
            for sched in (pt, rb):
                assert sched["energy_balance_error_kwh"] <= 1e-9 * max(1.0, cap)
                for p_c, p_d in zip(sched["charge_kw"], sched["discharge_kw"]):
                    assert -1e-9 <= p_c <= p_ch_max + 1e-7
                    assert -1e-9 <= p_d <= p_dis_max + 1e-7
                    assert p_c == 0.0 or p_d == 0.0  # never simultaneous
                for soc in sched["soc_trajectory"]:
                    assert soc_min - 1e-9 <= soc <= soc_max + 1e-9
                if enforce_term:
                    assert sched["soc_trajectory"][-1] == pytest.approx(
                        soc_init, abs=1e-7
                    )

    def test_negative_price_nonconcave_exact_global_optimality(self) -> None:
        """Regression test for non-concave negative-price regimes where b_t < r_t."""
        # Reproducer 1: consecutive deeply negative actual prices followed by positive price.
        # Exact global optimum cycles full usable span (80 kWh-batt) across [-0.20, -0.20, -0.20, 0.10]:
        #   t=0: charge 40 kWh-batt (+80/9 EUR, SoC 0.5 -> 0.9)
        #   t=1: discharge 80 kWh-batt (-14.4 EUR, SoC 0.9 -> 0.1)
        #   t=2: charge 80 kWh-batt (+160/9 EUR, SoC 0.1 -> 0.9)
        #   t=3: discharge 80 kWh-batt (+7.2 EUR, SoC 0.9 -> 0.1)
        #   Total = 292/15 = 19.466666666666667 EUR.
        res1 = evaluate_conformal_bess_arbitrage(
            {
                "price_lower": [-0.25, -0.25, -0.25, 0.05],
                "price_hat": [-0.20, -0.05, -0.20, 0.10],
                "price_upper": [-0.15, 0.05, -0.15, 0.15],
                "price_actual": [-0.20, -0.20, -0.20, 0.10],
                "capacity_kwh": 100.0,
                "max_charge_kw": 100.0,
                "max_discharge_kw": 100.0,
                "soc_min": 0.1,
                "soc_max": 0.9,
                "soc_init": 0.5,
                "eta_ch": 0.9,
                "eta_dis": 0.9,
                "dt_hours": 1.0,
                "degradation_eur_per_kwh": 0.0,
                "enforce_terminal_soc": False,
            }
        )
        assert res1["summary"]["oracle_profit_eur"] == pytest.approx(
            292.0 / 15.0, abs=1e-12
        )
        assert res1["summary"]["oracle_profit_eur"] >= 19.466667 - 1e-6
        assert res1["summary"]["point_regret_vs_oracle_eur"] >= -1e-9
        assert res1["summary"]["robust_regret_vs_oracle_eur"] >= -1e-9
        for sched in (res1["point_schedule"], res1["robust_schedule"]):
            for p_c, p_d in zip(sched["charge_kw"], sched["discharge_kw"]):
                assert p_c * p_d == 0.0

        # Reproducer 2: negative-price robust band where b_t < r_t on all 3 steps.
        # Exact worst-case optimum: charge 45 kWh-batt (t=0), discharge 10 kWh-batt (t=1),
        # charge 45 kWh-batt (t=2) -> grid revenue 13 + 13 - 2.7 = 23.30 EUR minus 0.25 EUR deg = 23.05 EUR.
        res2 = evaluate_conformal_bess_arbitrage(
            {
                "price_lower": [-0.30, -0.30, -0.30],
                "price_upper": [-0.26, -0.26, -0.26],
                "capacity_kwh": 100.0,
                "max_charge_kw": 50.0,
                "max_discharge_kw": 50.0,
                "soc_min": 0.1,
                "soc_max": 0.9,
                "soc_init": 0.1,
                "eta_ch": 0.9,
                "eta_dis": 0.9,
                "dt_hours": 1.0,
                "degradation_eur_per_kwh": 0.005,
                "enforce_terminal_soc": False,
            }
        )
        rb2 = res2["robust_schedule"]
        assert rb2["worst_case_profit_eur"] == pytest.approx(23.05, abs=1e-12)
        assert rb2["worst_case_profit_eur"] >= 23.05 - 1e-6
        for p_c, p_d in zip(rb2["charge_kw"], rb2["discharge_kw"]):
            assert p_c * p_d == 0.0

    def test_randomized_negative_price_regret_and_exclusivity(self) -> None:
        """Randomized deeply-negative price stress test checking regret >= 0 and c_t * d_t == 0."""
        rng = random.Random(20260252)
        for trial in range(120):
            n = rng.randint(3, 16)
            p_lo: list[float] = []
            p_hat: list[float] = []
            p_hi: list[float] = []
            p_act: list[float] = []
            for _ in range(n):
                if rng.random() < 0.70:
                    center = rng.uniform(-0.60, -0.05)
                else:
                    center = rng.uniform(0.0, 0.35)
                half_w = rng.uniform(0.0, 0.04)
                p_lo.append(center - half_w)
                p_hat.append(center + rng.uniform(-0.5 * half_w, 0.5 * half_w))
                p_hi.append(center + half_w)
                p_act.append(center + rng.gauss(0.0, max(0.02, half_w)))

            cap = rng.uniform(50.0, 1000.0)
            p_ch = 0.0 if trial % 29 == 0 else rng.uniform(0.15 * cap, 1.2 * cap)
            p_dis = 0.0 if trial % 31 == 0 else rng.uniform(0.15 * cap, 1.2 * cap)
            if p_ch == 0.0 and p_dis == 0.0:
                p_ch = 0.5 * cap
            soc_min = rng.uniform(0.0, 0.2)
            soc_max = rng.uniform(soc_min + 0.2, 1.0)
            soc_init = (
                soc_min
                if trial % 10 == 0
                else (soc_max if trial % 10 == 1 else rng.uniform(soc_min, soc_max))
            )
            eta_ch = rng.uniform(0.75, 0.98)
            eta_dis = rng.uniform(0.75, 0.98)
            deg = rng.choice([0.0, 0.002, 0.01])
            enforce_term = bool(trial % 2 == 0)

            res = evaluate_conformal_bess_arbitrage(
                {
                    "price_lower": p_lo,
                    "price_hat": p_hat,
                    "price_upper": p_hi,
                    "price_actual": p_act,
                    "capacity_kwh": cap,
                    "max_charge_kw": p_ch,
                    "max_discharge_kw": p_dis,
                    "soc_min": soc_min,
                    "soc_max": soc_max,
                    "soc_init": soc_init,
                    "eta_ch": eta_ch,
                    "eta_dis": eta_dis,
                    "dt_hours": rng.choice([0.25, 0.5, 1.0]),
                    "degradation_eur_per_kwh": deg,
                    "enforce_terminal_soc": enforce_term,
                }
            )
            pt = res["point_schedule"]
            rb = res["robust_schedule"]
            summary = res["summary"]

            assert summary["point_regret_vs_oracle_eur"] >= -1e-9
            assert summary["robust_regret_vs_oracle_eur"] >= -1e-9
            assert rb["worst_case_profit_eur"] >= pt["worst_case_profit_eur"] - 1e-8
            assert rb["worst_case_profit_eur"] >= -1e-8
            for sched in (pt, rb):
                for p_c, p_d in zip(sched["charge_kw"], sched["discharge_kw"]):
                    assert p_c * p_d == 0.0
                if enforce_term:
                    assert sched["soc_trajectory"][-1] == pytest.approx(
                        soc_init, abs=1e-7
                    )

    def test_168h_15min_sustained_negative_price_no_knot_explosion(self) -> None:
        """Regression: 168h (672-step, 15-min) sustained negative prices stay fast & exact."""
        rng = random.Random(16815)
        n_steps = 672
        p_hat = [rng.uniform(-0.15, -0.005) for _ in range(n_steps)]
        p_lo = [p - rng.uniform(0.005, 0.025) for p in p_hat]
        p_hi = [p + rng.uniform(0.005, 0.025) for p in p_hat]
        p_act = [p + rng.uniform(-0.02, 0.02) for p in p_hat]

        bess_configs = [
            (100.0, 10.0, 10.0, False),  # 10h symmetric BESS
            (100.0, 25.0, 17.0, True),  # 4h asymmetric BESS
            (100.0, 10.0, 7.3, False),  # 10h asymmetric BESS
        ]
        for cap, p_ch, p_dis, enforce_term in bess_configs:
            t0 = time.perf_counter()
            res = evaluate_conformal_bess_arbitrage(
                {
                    "price_lower": p_lo,
                    "price_hat": p_hat,
                    "price_upper": p_hi,
                    "price_actual": p_act,
                    "capacity_kwh": cap,
                    "max_charge_kw": p_ch,
                    "max_discharge_kw": p_dis,
                    "soc_min": 0.1,
                    "soc_max": 0.9,
                    "soc_init": 0.5,
                    "eta_ch": 0.91,
                    "eta_dis": 0.93,
                    "dt_hours": 0.25,
                    "degradation_eur_per_kwh": 0.0,
                    "enforce_terminal_soc": enforce_term,
                }
            )
            elapsed = time.perf_counter() - t0
            assert elapsed < 3.0, f"Knot explosion regression: took {elapsed:.2f}s"

            pt = res["point_schedule"]
            rb = res["robust_schedule"]
            summary = res["summary"]
            assert summary["point_regret_vs_oracle_eur"] >= -1e-9
            assert summary["robust_regret_vs_oracle_eur"] >= -1e-9
            assert rb["worst_case_profit_eur"] >= pt["worst_case_profit_eur"] - 1e-8
            for sched in (pt, rb):
                assert sched["energy_balance_error_kwh"] < 1e-9
                for pc, pd in zip(sched["charge_kw"], sched["discharge_kw"]):
                    assert pc * pd == 0.0
                    assert -1e-9 <= pc <= p_ch + 1e-7
                    assert -1e-9 <= pd <= p_dis + 1e-7
                for soc in sched["soc_trajectory"]:
                    assert 0.1 - 1e-9 <= soc <= 0.9 + 1e-9
                if enforce_term:
                    assert sched["soc_trajectory"][-1] == pytest.approx(0.5, abs=1e-7)

    def test_tiny_capacity_scale_invariance_and_pwl_knot_budget(self) -> None:
        """Verify scale invariance for e_span in [1e-15, 1e-10] and PWL knot reduction."""
        p_lo = [-0.25, -0.18, -0.22, 0.10, -0.15, -0.05]
        p_hi = [-0.20, -0.12, -0.18, 0.14, -0.10, -0.01]
        p_hat = [0.5 * (a + b) for a, b in zip(p_lo, p_hi)]
        p_act = [a + 0.3 * (b - a) for a, b in zip(p_lo, p_hi)]

        ref_cap = 100.0
        ref = evaluate_conformal_bess_arbitrage(
            {
                "price_lower": p_lo,
                "price_hat": p_hat,
                "price_upper": p_hi,
                "price_actual": p_act,
                "capacity_kwh": ref_cap,
                "max_charge_kw": 0.4 * ref_cap,
                "max_discharge_kw": 0.3 * ref_cap,
                "soc_min": 0.1,
                "soc_max": 0.9,
                "soc_init": 0.5,
                "eta_ch": 0.91,
                "eta_dis": 0.93,
                "dt_hours": 0.5,
                "degradation_eur_per_kwh": 0.005,
                "enforce_terminal_soc": True,
            }
        )

        for e_span_target in (1e-15, 1e-12, 1e-10):
            cap = e_span_target / 0.8
            scale = cap / ref_cap
            res = evaluate_conformal_bess_arbitrage(
                {
                    "price_lower": p_lo,
                    "price_hat": p_hat,
                    "price_upper": p_hi,
                    "price_actual": p_act,
                    "capacity_kwh": cap,
                    "max_charge_kw": 0.4 * cap,
                    "max_discharge_kw": 0.3 * cap,
                    "soc_min": 0.1,
                    "soc_max": 0.9,
                    "soc_init": 0.5,
                    "eta_ch": 0.91,
                    "eta_dis": 0.93,
                    "dt_hours": 0.5,
                    "degradation_eur_per_kwh": 0.005,
                    "enforce_terminal_soc": True,
                }
            )
            _assert_all_finite(res)
            for key in ("point_schedule", "robust_schedule"):
                expected_wc = ref[key]["worst_case_profit_eur"] * scale
                assert res[key]["worst_case_profit_eur"] == pytest.approx(
                    expected_wc, rel=1e-9, abs=1e-30
                )
                assert res[key]["equivalent_full_cycles"] == pytest.approx(
                    ref[key]["equivalent_full_cycles"], abs=1e-9
                )
                for pc, pd in zip(res[key]["charge_kw"], res[key]["discharge_kw"]):
                    assert pc * pd == 0.0

        # Phantom collinear knots with dx ~ 1e-4 and machine-epsilon noise collapse cleanly
        collinear_pts = [
            (i * 1e-4, 2.0 * (i * 1e-4) + (1.5e-15 if i % 2 else -1.5e-15))
            for i in range(500)
        ]
        collapsed = cpf._reduce_pwl_knots(collinear_pts, y_tol=1e-12, max_knots=256)
        assert len(collapsed) == 2
        assert collapsed[0] == collinear_pts[0]
        assert collapsed[-1] == collinear_pts[-1]

        # Non-collinear curve obeys deterministic vertex budget while preserving endpoints
        curve_pts = [(i / 600.0, (i / 600.0) ** 2) for i in range(601)]
        capped = cpf._reduce_pwl_knots(curve_pts, y_tol=1e-15, max_knots=64)
        assert len(capped) == 64
        assert capped[0] == curve_pts[0]
        assert capped[-1] == curve_pts[-1]


# ---------------------------------------------------------------------------
# 6. Large-Scale 8,760h & 35,040-Step (100 MWh) Zero-Drift Runs
# ---------------------------------------------------------------------------


class TestLargeScaleZeroDrift:
    def test_8760h_unified_aci_plus_bess_pipeline(self) -> None:
        rng = random.Random(8760)
        n = 8760
        y_hat: list[float] = []
        y_actual: list[float] = []
        for t in range(n):
            h = t % 24
            diurnal = 0.08 + 0.05 * math.sin((h - 6) * math.pi / 12.0)
            y_hat.append(diurnal)
            # Summer midday negative prices + winter evening spikes
            noise = rng.gauss(0.0, 0.025 if t < 4380 else 0.055)
            y_actual.append(diurnal + noise)

        res = calculate_conformal_price_forecast(
            {
                "method": "aci",
                "mode": "symmetric",
                "y_actual": y_actual,
                "y_hat": y_hat,
                "alpha": 0.1,
                "gamma": 0.02,
                "window_size": 168,
                "bess": {
                    "capacity_kwh": 20_000.0,  # 20 MWh
                    "max_charge_kw": 5_000.0,
                    "max_discharge_kw": 5_000.0,
                    "soc_min": 0.1,
                    "soc_max": 0.9,
                    "soc_init": 0.5,
                    "eta_ch": 0.94,
                    "eta_dis": 0.94,
                    "dt_hours": 1.0,
                    "degradation_eur_per_kwh": 0.01,
                    "enforce_terminal_soc": True,
                },
            }
        )
        assert res["method"] == "aci"
        assert abs(res["diagnostics"]["picp"] - 0.9) < 0.015
        bess = res["bess_arbitrage"]
        assert bess is not None
        assert bess["robust_schedule"]["energy_balance_error_kwh"] <= 1e-10
        assert bess["point_schedule"]["energy_balance_error_kwh"] <= 1e-10
        assert (
            bess["robust_schedule"]["worst_case_profit_eur"]
            >= bess["point_schedule"]["worst_case_profit_eur"] - 1e-8
        )
        assert bess["robust_schedule"]["worst_case_profit_eur"] >= -1e-9
        assert bess["robust_schedule"]["soc_trajectory"][-1] == pytest.approx(
            0.5, abs=1e-9
        )

    def test_35040_step_100mwh_zero_energy_drift(self) -> None:
        """Full 1-year 15-min (35,040 steps) 100 MWh BESS + rolling conformal zero-drift check."""
        rng = random.Random(35040)
        n = 35_040
        y_hat: list[float] = []
        y_actual: list[float] = []
        for t in range(n):
            h = (t // 4) % 24
            base = 0.07 + 0.09 * math.sin((h - 7) * math.pi / 12.0)
            y_hat.append(base)
            y_actual.append(base + rng.gauss(0.0, 0.015))

        res = calculate_conformal_price_forecast(
            {
                "method": "rolling",
                "mode": "symmetric",
                "y_actual": y_actual,
                "y_hat": y_hat,
                "alpha": 0.1,
                "window_size": 96,
                "decay": 0.98,
                "bess": {
                    "capacity_kwh": 100_000.0,  # 100 MWh
                    "max_charge_kw": 25_000.0,  # 25 MW (4h BESS)
                    "max_discharge_kw": 25_000.0,
                    "soc_min": 0.1,
                    "soc_max": 0.9,
                    "soc_init": 0.5,
                    "eta_ch": 0.95,
                    "eta_dis": 0.95,
                    "dt_hours": 0.25,
                    "degradation_eur_per_kwh": 0.005,
                    "enforce_terminal_soc": True,
                },
            }
        )
        bess = res["bess_arbitrage"]
        assert bess is not None
        rb = bess["robust_schedule"]
        pt = bess["point_schedule"]
        assert rb["throughput_kwh"] > 0.0
        assert rb["energy_balance_error_kwh"] == pytest.approx(0.0, abs=1e-10)
        assert pt["energy_balance_error_kwh"] == pytest.approx(0.0, abs=1e-10)
        assert rb["worst_case_profit_eur"] >= pt["worst_case_profit_eur"] - 1e-6
        assert rb["worst_case_profit_eur"] > 0.0
        assert rb["soc_trajectory"][-1] == pytest.approx(0.5, abs=1e-9)


# ---------------------------------------------------------------------------
# 7. Unified Entrypoint & Exhaustive Validation
# ---------------------------------------------------------------------------


class TestUnifiedAndValidation:
    def test_unified_split_with_and_without_bess(self) -> None:
        base_payload: dict[str, Any] = {
            "method": "split",
            "y_cal": [0.05 + 0.01 * (i % 5) for i in range(30)],
            "y_hat_cal": [0.05] * 30,
            "y_hat_test": [0.02, 0.25, 0.02, 0.25],
            "y_test": [0.02, 0.24, 0.03, 0.26],
            "alpha": 0.1,
            "bess": {
                "capacity_kwh": 100.0,
                "max_charge_kw": 50.0,
                "max_discharge_kw": 50.0,
            },
        }
        res = calculate_conformal_price_forecast(base_payload)
        assert res["method"] == "split"
        assert res["bess_arbitrage"] is not None
        assert res["bess_arbitrage"]["robust_schedule"]["worst_case_profit_eur"] > 0.0
        _assert_all_finite(res)

        # Without test forecasts, requesting BESS must raise ValueError
        with pytest.raises(ValueError, match="requires forecast prediction intervals"):
            calculate_conformal_price_forecast(
                {
                    "method": "split",
                    "y_cal": [1.0, 2.0, 3.0],
                    "y_hat_cal": [1.0, 2.0, 3.0],
                    "bess": {
                        "capacity_kwh": 100.0,
                        "max_charge_kw": 50.0,
                        "max_discharge_kw": 50.0,
                    },
                }
            )

        # Without bess returns None
        res_no_bess = calculate_conformal_price_forecast(
            {
                "method": "split",
                "y_cal": [1.0, 2.0, 3.0],
                "y_hat_cal": [1.0, 2.0, 3.0],
            }
        )
        assert res_no_bess["bess_arbitrage"] is None

    @pytest.mark.parametrize(
        "bad_val",
        [math.nan, math.inf, -math.inf, True, False, "0.1", None],
    )
    def test_rejects_nan_inf_bool_and_non_numeric_scalars(self, bad_val: Any) -> None:
        with pytest.raises(ValueError):
            calibrate_split_conformal(
                {
                    "y_cal": [1.0, 2.0],
                    "y_hat_cal": [1.0, 2.0],
                    "alpha": bad_val,
                }
            )

    @pytest.mark.parametrize("bad_elem", [math.nan, math.inf, -math.inf, True, "1.0"])
    def test_rejects_bad_elements_inside_series(self, bad_elem: Any) -> None:
        with pytest.raises(ValueError):
            calibrate_split_conformal(
                {
                    "y_cal": [1.0, bad_elem],
                    "y_hat_cal": [1.0, 2.0],
                }
            )

    def test_exhaustive_boundary_validation_errors(self) -> None:
        # Non-mapping payload
        with pytest.raises(ValueError, match="mapping"):
            calculate_conformal_price_forecast("not-a-dict")  # type: ignore[arg-type]

        # Invalid method & mode
        with pytest.raises(ValueError, match="method"):
            calculate_conformal_price_forecast({"method": 123})
        with pytest.raises(ValueError, match="Unsupported method"):
            calculate_conformal_price_forecast({"method": "bootstrap"})
        with pytest.raises(ValueError, match="mode"):
            calibrate_split_conformal({"y_cal": [1.0], "y_hat_cal": [1.0], "mode": 42})
        with pytest.raises(ValueError, match="Unsupported mode"):
            calibrate_split_conformal(
                {"y_cal": [1.0], "y_hat_cal": [1.0], "mode": "invalid"}
            )

        # Alpha out of (0, 1)
        for bad_alpha in (0.0, 1.0, -0.1, 1.2):
            with pytest.raises(ValueError):
                calibrate_split_conformal(
                    {"y_cal": [1.0], "y_hat_cal": [1.0], "alpha": bad_alpha}
                )

        # Empty / string / mismatched sequences
        with pytest.raises(ValueError):
            calibrate_split_conformal({"y_cal": [], "y_hat_cal": []})
        with pytest.raises(ValueError):
            calibrate_split_conformal({"y_cal": "123", "y_hat_cal": [1.0, 2.0, 3.0]})
        with pytest.raises(ValueError):
            calibrate_split_conformal({"y_cal": [1.0, 2.0], "y_hat_cal": [1.0]})

        # Missing y_hat / mismatched CQR bounds / crossing CQR bounds
        with pytest.raises(ValueError):
            calibrate_split_conformal({"y_cal": [1.0], "mode": "symmetric"})
        with pytest.raises(ValueError):
            calibrate_split_conformal(
                {"y_cal": [1.0], "y_hat_lo_cal": [0.0], "mode": "asymmetric"}
            )
        with pytest.raises(ValueError):
            calibrate_split_conformal(
                {"y_cal": [1.0], "y_hat_cal": [1.0], "mode": "cqr"}
            )
        with pytest.raises(ValueError):
            calibrate_split_conformal({"y_cal": [1.0], "mode": "asymmetric"})
        with pytest.raises(ValueError):
            calibrate_split_conformal(
                {
                    "y_cal": [1.0],
                    "y_hat_lo_cal": [5.0],
                    "y_hat_hi_cal": [2.0],
                    "mode": "cqr",
                }
            )

        # Invalid hours / stratification
        with pytest.raises(ValueError):
            calibrate_split_conformal(
                {"y_cal": [1.0], "y_hat_cal": [1.0], "stratify_by_hour": "yes"}
            )
        with pytest.raises(ValueError):
            calibrate_split_conformal(
                {"y_cal": [1.0], "y_hat_cal": [1.0], "stratify_by_hour": True}
            )
        with pytest.raises(ValueError):
            calibrate_split_conformal(
                {
                    "y_cal": [1.0],
                    "y_hat_cal": [1.0],
                    "cal_hours": [24],
                }
            )
        with pytest.raises(ValueError):
            calibrate_split_conformal(
                {
                    "y_cal": [1.0],
                    "y_hat_cal": [1.0],
                    "cal_hours": [True],
                }
            )
        with pytest.raises(ValueError):
            calibrate_split_conformal(
                {
                    "y_cal": [1.0],
                    "y_hat_cal": [1.0],
                    "cal_hours": [0],
                    "y_hat_test": [1.0],
                }
            )

        # Price floor > cap
        with pytest.raises(ValueError):
            calibrate_split_conformal(
                {
                    "y_cal": [1.0],
                    "y_hat_cal": [1.0],
                    "price_floor": 100.0,
                    "price_cap": 50.0,
                }
            )

        # Rolling / ACI parameter validation
        with pytest.raises(ValueError):
            run_adaptive_conformal_inference(
                {"y_actual": [1.0], "y_hat": [1.0], "gamma": -0.01}
            )
        with pytest.raises(ValueError):
            run_adaptive_conformal_inference(
                {"y_actual": [1.0], "y_hat": [1.0], "window_size": True}
            )
        with pytest.raises(ValueError):
            run_rolling_conformal_forecast(
                {"y_actual": [1.0], "y_hat": [1.0], "decay": 0.0}
            )
        with pytest.raises(ValueError):
            run_rolling_conformal_forecast(
                {"y_actual": [1.0], "y_hat": [1.0], "stratify_by_hour": True}
            )

        # BESS validation errors
        with pytest.raises(ValueError):
            evaluate_conformal_bess_arbitrage(
                {
                    "price_lower": [0.2],
                    "price_upper": [0.1],
                    "capacity_kwh": 100.0,
                    "max_charge_kw": 50.0,
                    "max_discharge_kw": 50.0,
                }
            )
        with pytest.raises(ValueError):
            evaluate_conformal_bess_arbitrage(
                {
                    "price_lower": [0.1],
                    "price_upper": [0.2],
                    "capacity_kwh": 100.0,
                    "max_charge_kw": 50.0,
                    "max_discharge_kw": 50.0,
                    "soc_min": 0.8,
                    "soc_max": 0.2,
                }
            )
        with pytest.raises(ValueError):
            evaluate_conformal_bess_arbitrage(
                {
                    "price_lower": [0.1],
                    "price_upper": [0.2],
                    "capacity_kwh": 0.0,
                    "max_charge_kw": 50.0,
                    "max_discharge_kw": 50.0,
                }
            )
        with pytest.raises(ValueError):
            evaluate_conformal_bess_arbitrage(
                {
                    "price_lower": [0.1],
                    "price_upper": [0.2],
                    "capacity_kwh": 100.0,
                    "max_charge_kw": 50.0,
                    "max_discharge_kw": 50.0,
                    "eta_ch": 1.5,
                }
            )

        # Additional integer/sequence/hour/test-series boundary checks
        with pytest.raises(ValueError):
            run_rolling_conformal_forecast(
                {"y_actual": [1.0], "y_hat": [1.0], "window_size": 0}
            )
        with pytest.raises(ValueError):
            calibrate_split_conformal(
                {"y_cal": [1.0], "y_hat_cal": [1.0], "cal_hours": "0"}
            )
        with pytest.raises(ValueError):
            calibrate_split_conformal(
                {"y_cal": [1.0, 2.0], "y_hat_cal": [1.0, 2.0], "cal_hours": [0]}
            )
        with pytest.raises(ValueError):
            calibrate_split_conformal(
                {"y_cal": [1.0], "y_hat_cal": [1.0], "y_hat_test": "bad"}
            )
        with pytest.raises(ValueError):
            calibrate_split_conformal(
                {"y_cal": [1.0], "y_hat_cal": [1.0], "y_hat_test": []}
            )

    def test_saturated_asymmetric_clipping_warmstart_and_symmetric_diurnal_rolling(
        self,
    ) -> None:
        # Saturated asymmetric split conformal + explicit point forecast + clipping both sides
        res_sat = calibrate_split_conformal(
            {
                "y_cal": [10.0 + i for i in range(10)],
                "y_hat_cal": [10.0] * 10,
                "y_hat_lo_cal": [8.0] * 10,
                "y_hat_hi_cal": [12.0] * 10,
                "y_hat_test": [-600.0, 4200.0],
                "y_hat_lo_test": [-610.0, 4190.0],
                "y_hat_hi_test": [-590.0, 4210.0],
                "alpha": 0.1,  # alpha/2 = 0.05 -> k = ceil(11 * 0.95) = 11 > 10
                "mode": "cqr",
                "price_floor": -500.0,
                "price_cap": 4000.0,
            }
        )
        assert res_sat["finite_sample_saturated"] is True
        assert len(res_sat["warnings"]) == 1
        assert res_sat["predictions"]["clipped_lower_count"] >= 1
        assert res_sat["predictions"]["clipped_upper_count"] >= 1
        assert res_sat["predictions"]["lower"] == [-500.0, 4000.0]
        assert res_sat["predictions"]["upper"] == [-500.0, 4000.0]

        # Asymmetric ACI with warm-start calibration
        res_aci = run_adaptive_conformal_inference(
            {
                "y_actual": [55.0, 62.0, 48.0, 70.0],
                "y_hat": [50.0, 50.0, 50.0, 50.0],
                "initial_calibration_y": [45.0, 55.0, 60.0, 48.0],
                "initial_calibration_y_hat": [50.0, 50.0, 50.0, 50.0],
                "alpha": 0.2,
                "gamma": 0.05,
                "mode": "asymmetric",
            }
        )
        assert len(res_aci["lower"]) == 4
        _assert_all_finite(res_aci)

        # Symmetric diurnal rolling conformal with warm-start hours
        hours = [t % 24 for t in range(48)]
        res_sym_roll = run_rolling_conformal_forecast(
            {
                "y_actual": [50.0 + (t % 5) for t in range(48)],
                "y_hat": [50.0] * 48,
                "hours": hours,
                "stratify_by_hour": True,
                "min_bucket_samples": 2,
                "initial_calibration_y": [52.0] * 24,
                "initial_calibration_y_hat": [50.0] * 24,
                "initial_calibration_hours": list(range(24)),
                "mode": "symmetric",
            }
        )
        assert any(res_sym_roll["used_hourly_bucket"])

        # Asymmetric cold-start rolling conformal (empty initial buffer -> initial_half_width)
        res_asym_cold = run_rolling_conformal_forecast(
            {
                "y_actual": [50.0, 55.0, 45.0],
                "y_hat": [50.0, 50.0, 50.0],
                "mode": "asymmetric",
                "initial_half_width": 3.0,
            }
        )
        assert res_asym_cold["lower"][0] == pytest.approx(47.0)
        assert res_asym_cold["upper"][0] == pytest.approx(53.0)
