"""Unit and mathematical property tests for probabilistic_uq calculation module.

Covers Gneiting & Raftery (2007) strictly proper scoring rules, GEFCom / IEC
probabilistic forecasting metrics, baseline-delta skill scores, AST purity,
and defensive edge-case handling.
"""

from __future__ import annotations

import ast
import math
import random
from pathlib import Path
from statistics import NormalDist

import pytest

from app.services.calculations import probabilistic_uq as uq


def _normal_quantile_forecasts(
    n: int,
    mu: float,
    sigma: float,
    quantiles: list[float],
) -> dict[float, list[float]]:
    dist = NormalDist(mu=mu, sigma=sigma)
    return {q: [dist.inv_cdf(q)] * n for q in quantiles}


# ---------------------------------------------------------------------------
# 1. AST Purity Guard
# ---------------------------------------------------------------------------


def test_module_ast_purity_no_db_or_network_imports() -> None:
    module_path = Path(uq.__file__)
    tree = ast.parse(module_path.read_text(encoding="utf-8"))

    forbidden_roots = {
        "sqlalchemy",
        "asyncpg",
        "psycopg",
        "fastapi",
        "starlette",
        "httpx",
        "requests",
        "urllib",
        "socket",
        "redis",
        "celery",
        "app",
    }

    imported_roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported_roots.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_roots.add(node.module.split(".")[0])

    assert imported_roots.isdisjoint(forbidden_roots), (
        f"Forbidden non-pure imports found: {imported_roots & forbidden_roots}"
    )


# ---------------------------------------------------------------------------
# 2. Exact Analytical Pinball Loss
# ---------------------------------------------------------------------------


def test_pinball_loss_exact_analytical() -> None:
    # Step 0: y=10, y_hat=8 (under-prediction by 2) -> q * 2
    # Step 1: y=10, y_hat=14 (over-prediction by 4) -> (1 - q) * 4
    actuals = [10.0, 10.0]
    forecasts = {
        "0.9": [8.0, 14.0],
        0.1: [8.0, 14.0],
        0.5: [8.0, 14.0],
    }

    res = uq.compute_pinball_loss(actuals, forecasts)

    assert res["n_samples"] == 2
    assert res["dropped_non_finite"] == 0
    assert res["quantiles"] == [0.1, 0.5, 0.9]
    assert res["per_quantile"][0.1] == pytest.approx((0.1 * 2.0 + 0.9 * 4.0) / 2.0)
    assert res["per_quantile"][0.5] == pytest.approx((0.5 * 2.0 + 0.5 * 4.0) / 2.0)
    assert res["per_quantile"][0.9] == pytest.approx((0.9 * 2.0 + 0.1 * 4.0) / 2.0)

    expected_mean = sum(res["per_quantile"].values()) / 3.0
    assert res["mean_pinball_loss"] == pytest.approx(expected_mean)

    # 2 * L_0.5 == MAE exactly
    mae = (abs(10.0 - 8.0) + abs(10.0 - 14.0)) / 2.0
    assert 2.0 * res["per_quantile"][0.5] == pytest.approx(mae)


def test_pinball_loss_zero_for_perfect_forecast() -> None:
    actuals = [1.0, 2.5, 4.0]
    res = uq.compute_pinball_loss(actuals, {0.1: actuals, 0.5: actuals, 0.9: actuals})
    assert res["mean_pinball_loss"] == pytest.approx(0.0)
    assert all(loss == pytest.approx(0.0) for loss in res["per_quantile"].values())


# ---------------------------------------------------------------------------
# 3. CRPS Collapses to MAE & Closed-Form Gaussian CRPS
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "quantile_levels",
    [
        [0.5],
        [0.2],
        [0.1, 0.5, 0.9],
        [0.05, 0.25, 0.5, 0.75, 0.95],
    ],
)
def test_crps_from_quantiles_collapses_to_exact_mae_for_point_forecasts(
    quantile_levels: list[float],
) -> None:
    actuals = [10.0, 12.5, 8.0, 15.0, 7.25]
    point_forecast = [9.0, 14.0, 8.0, 11.5, 10.0]
    expected_mae = sum(
        abs(y - yhat) for y, yhat in zip(actuals, point_forecast, strict=True)
    ) / len(actuals)

    quantile_forecasts = {q: list(point_forecast) for q in quantile_levels}
    res = uq.compute_crps_from_quantiles(actuals, quantile_forecasts)

    assert res["n_samples"] == len(actuals)
    assert res["crps"] == pytest.approx(expected_mae, abs=1e-12)


def test_crps_gaussian_exact_closed_form_and_zero_std_limit() -> None:
    # At y == mu, sigma == 1: CRPS = (sqrt(2) - 1) / sqrt(pi)
    res_zero_z = uq.compute_crps_gaussian([5.0], [5.0], [1.0])
    expected = (math.sqrt(2.0) - 1.0) / math.sqrt(math.pi)
    assert res_zero_z["crps"] == pytest.approx(expected, abs=1e-12)

    # Scale invariance: multiplying (y, mu, sigma) by 3.5 scales CRPS by 3.5
    res_scaled = uq.compute_crps_gaussian([17.5], [17.5], [3.5])
    assert res_scaled["crps"] == pytest.approx(3.5 * expected, abs=1e-12)

    # Degenerate sigma == 0 reduces exactly to MAE
    actuals = [10.0, 14.0, 6.0]
    means = [12.0, 11.0, 6.0]
    res_point = uq.compute_crps_gaussian(actuals, means, [0.0, 0.0, 0.0])
    expected_mae = (2.0 + 3.0 + 0.0) / 3.0
    assert res_point["crps"] == pytest.approx(expected_mae, abs=1e-12)


def test_crps_quantile_grid_converges_to_closed_form_gaussian() -> None:
    rng = random.Random(123)
    mu, sigma = 50.0, 8.0
    actuals = [rng.gauss(mu, sigma) for _ in range(250)]
    q_grid = [k / 100.0 for k in range(1, 100)]
    q_forecasts = _normal_quantile_forecasts(len(actuals), mu, sigma, q_grid)

    crps_q = uq.compute_crps_from_quantiles(actuals, q_forecasts)["crps"]
    crps_g = uq.compute_crps_gaussian(
        actuals, [mu] * len(actuals), [sigma] * len(actuals)
    )["crps"]

    assert crps_q is not None and crps_g is not None
    assert crps_q == pytest.approx(crps_g, rel=5e-3)


# ---------------------------------------------------------------------------
# 4. Proper Scoring Strictness (Gneiting & Raftery 2007)
# ---------------------------------------------------------------------------


def test_proper_scoring_strictness_calibrated_beats_miscalibrated() -> None:
    rng = random.Random(42)
    n = 2000
    true_mu, true_sigma = 100.0, 10.0
    actuals = [rng.gauss(true_mu, true_sigma) for _ in range(n)]
    q_levels = [0.05, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 0.95]

    true_eval = uq.evaluate_probabilistic_forecast(
        {
            "actuals": actuals,
            "quantile_forecasts": _normal_quantile_forecasts(
                n, true_mu, true_sigma, q_levels
            ),
            "mean": [true_mu] * n,
            "std": [true_sigma] * n,
            "alpha": 0.10,
        }
    )
    shifted_eval = uq.evaluate_probabilistic_forecast(
        {
            "actuals": actuals,
            "quantile_forecasts": _normal_quantile_forecasts(
                n, true_mu + 6.0, true_sigma, q_levels
            ),
            "mean": [true_mu + 6.0] * n,
            "std": [true_sigma] * n,
            "alpha": 0.10,
        }
    )
    under_dispersed_eval = uq.evaluate_probabilistic_forecast(
        {
            "actuals": actuals,
            "quantile_forecasts": _normal_quantile_forecasts(n, true_mu, 3.0, q_levels),
            "mean": [true_mu] * n,
            "std": [3.0] * n,
            "alpha": 0.10,
        }
    )
    over_dispersed_eval = uq.evaluate_probabilistic_forecast(
        {
            "actuals": actuals,
            "quantile_forecasts": _normal_quantile_forecasts(
                n, true_mu, 25.0, q_levels
            ),
            "mean": [true_mu] * n,
            "std": [25.0] * n,
            "alpha": 0.10,
        }
    )

    # Theoretical expected Gaussian CRPS for N(mu, sigma^2) is sigma / sqrt(pi)
    assert true_eval["crps_gaussian"]["crps"] == pytest.approx(
        true_sigma / math.sqrt(math.pi), rel=0.05
    )

    # Strictly proper: calibrated true distribution beats shifted, narrow, and wide
    for bad_eval in (shifted_eval, under_dispersed_eval, over_dispersed_eval):
        assert true_eval["crps"] < bad_eval["crps"]
        assert true_eval["crps_gaussian"]["crps"] < bad_eval["crps_gaussian"]["crps"]
        assert (
            true_eval["interval_metrics"]["winkler_score"]
            < bad_eval["interval_metrics"]["winkler_score"]
        )


# ---------------------------------------------------------------------------
# 5. Interval Metrics: PICP, ACE, Winkler Score, PINAW
# ---------------------------------------------------------------------------


def test_interval_metrics_exact_analytical() -> None:
    # 4 observations with range = 25 - 5 = 20
    # Step 0: y=10 in [8, 12]  -> covered, width=4, winkler=4
    # Step 1: y=5  < [8, 12]   -> miss below by 3, width=4, winkler=4 + (2/0.1)*3 = 64
    # Step 2: y=25 > [18, 22]  -> miss above by 3, width=4, winkler=4 + (2/0.1)*3 = 64
    # Step 3: y=20 in [18, 22] -> covered, width=4, winkler=4
    actuals = [10.0, 5.0, 25.0, 20.0]
    lower = [8.0, 8.0, 18.0, 18.0]
    upper = [12.0, 12.0, 22.0, 22.0]

    res = uq.compute_interval_metrics(actuals, lower, upper, alpha=0.10)

    assert res["n_samples"] == 4
    assert res["picp"] == pytest.approx(0.5)
    assert res["nominal_coverage"] == pytest.approx(0.9)
    assert res["ace"] == pytest.approx(-0.4)
    assert res["mean_width"] == pytest.approx(4.0)
    assert res["pinaw"] == pytest.approx(4.0 / 20.0)
    assert res["winkler_score"] == pytest.approx((4.0 + 64.0 + 64.0 + 4.0) / 4.0)
    assert res["inverted_interval_count"] == 0


def test_winkler_miss_penalty_increases_strictly_as_alpha_shrinks() -> None:
    actuals = [10.0, 20.0]
    lower = [8.0, 12.0]
    upper = [12.0, 15.0]  # misses step 1 by 5.0

    w_80 = uq.compute_interval_metrics(actuals, lower, upper, alpha=0.20)[
        "winkler_score"
    ]
    w_90 = uq.compute_interval_metrics(actuals, lower, upper, alpha=0.10)[
        "winkler_score"
    ]
    w_95 = uq.compute_interval_metrics(actuals, lower, upper, alpha=0.05)[
        "winkler_score"
    ]

    assert w_80 is not None and w_90 is not None and w_95 is not None
    assert w_80 < w_90 < w_95


def test_interval_metrics_constant_actuals_and_inverted_bounds() -> None:
    # Constant actuals -> range == 0 -> pinaw is None (no ZeroDivisionError)
    res_const = uq.compute_interval_metrics([5.0, 5.0], [4.0, 4.0], [6.0, 6.0])
    assert res_const["pinaw"] is None
    assert res_const["picp"] == pytest.approx(1.0)

    # Inverted bounds (lower > upper) -> cannot cover, Winkler stays strictly positive
    res_inv = uq.compute_interval_metrics([10.0, 12.0], [15.0, 11.0], [10.0, 13.0])
    assert res_inv["inverted_interval_count"] == 1
    assert res_inv["picp"] == pytest.approx(0.5)
    assert res_inv["winkler_score"] > 0.0


# ---------------------------------------------------------------------------
# 6. Quantile Crossing Detection
# ---------------------------------------------------------------------------


def test_detect_quantile_crossings() -> None:
    monotone = {
        0.1: [1.0, 2.0, 3.0],
        0.5: [2.0, 3.0, 4.0],
        0.9: [3.0, 4.0, 5.0],
    }
    res_ok = uq.detect_quantile_crossings(monotone)
    assert res_ok["crossing_count"] == 0
    assert res_ok["crossing_rate"] == pytest.approx(0.0)
    assert res_ok["violating_steps"] == []
    assert res_ok["max_crossing_magnitude"] == pytest.approx(0.0)
    assert res_ok["has_crossings"] is False

    # Step 1: q0.1=5 > q0.5=3 (1 pair crossing, mag=2.0)
    # Step 3: q0.1=10 > q0.5=8 > q0.9=6 (3 pair crossings, max mag=4.0)
    crossed = {
        0.1: [1.0, 5.0, 3.0, 10.0],
        0.5: [2.0, 3.0, 4.0, 8.0],
        0.9: [3.0, 6.0, 5.0, 6.0],
    }
    res_bad = uq.detect_quantile_crossings(crossed)
    assert res_bad["crossing_count"] == 4
    assert res_bad["violating_steps"] == [1, 3]
    assert res_bad["crossing_rate"] == pytest.approx(2.0 / 4.0)
    assert res_bad["max_crossing_magnitude"] == pytest.approx(4.0)
    assert res_bad["has_crossings"] is True


# ---------------------------------------------------------------------------
# 7. PIT Histogram Calibration & Dispersion/Bias Diagnostics
# ---------------------------------------------------------------------------


def test_pit_histogram_diagnoses_calibration_dispersion_and_bias() -> None:
    rng = random.Random(7)
    n = 1500
    true_mu, true_sigma = 50.0, 8.0
    actuals = [rng.gauss(true_mu, true_sigma) for _ in range(n)]
    deciles = [k / 10.0 for k in range(1, 10)]

    cal = uq.compute_pit_histogram(
        actuals, _normal_quantile_forecasts(n, true_mu, true_sigma, deciles), n_bins=10
    )
    assert cal["diagnosis"] == "well_calibrated"
    assert sum(cal["counts"]) == n
    assert sum(cal["proportions"]) == pytest.approx(1.0)
    assert len(cal["bin_edges"]) == 11

    under = uq.compute_pit_histogram(
        actuals, _normal_quantile_forecasts(n, true_mu, 3.0, deciles), n_bins=10
    )
    assert under["diagnosis"] == "under_dispersed"
    assert (
        under["counts"][0] + under["counts"][-1]
        > under["counts"][4] + under["counts"][5]
    )

    over = uq.compute_pit_histogram(
        actuals, _normal_quantile_forecasts(n, true_mu, 22.0, deciles), n_bins=10
    )
    assert over["diagnosis"] == "over_dispersed"
    assert (
        over["counts"][4] + over["counts"][5] > over["counts"][0] + over["counts"][-1]
    )

    biased_low = uq.compute_pit_histogram(
        actuals, _normal_quantile_forecasts(n, true_mu - 8.0, true_sigma, deciles)
    )
    assert biased_low["diagnosis"] == "biased_low"
    assert biased_low["mean_pit"] > 0.58

    biased_high = uq.compute_pit_histogram(
        actuals, _normal_quantile_forecasts(n, true_mu + 8.0, true_sigma, deciles)
    )
    assert biased_high["diagnosis"] == "biased_high"
    assert biased_high["mean_pit"] < 0.42


def test_pit_histogram_handles_flat_ties_and_crossings() -> None:
    # Flat degenerate quantiles and crossed quantiles do not raise
    actuals = [10.0, 10.0, 10.0]
    forecasts = {
        0.1: [10.0, 12.0, 5.0],
        0.5: [10.0, 10.0, 10.0],
        0.9: [10.0, 8.0, 15.0],
    }
    res = uq.compute_pit_histogram(actuals, forecasts, n_bins=5)
    assert res["n_samples"] == 3
    assert sum(res["counts"]) == 3


# ---------------------------------------------------------------------------
# 8. Baseline-Delta Skill Score Comparison
# ---------------------------------------------------------------------------


def test_compare_uq_against_baseline_skill_scores_and_zero_baseline() -> None:
    baseline = {
        "model_name": "persistence",
        "crps": 10.0,
        "interval_metrics": {"winkler_score": 40.0, "ace": -0.15},
    }
    better = {
        "model_name": "lightgbm_quantile",
        "crps": 7.5,
        "interval_metrics": {"winkler_score": 30.0, "ace": 0.02},
    }
    worse = {
        "model_name": "naive_shifted",
        "crps": 12.5,
        "interval_metrics": {"winkler_score": 50.0, "ace": -0.25},
    }

    cmp_better = uq.compare_uq_against_baseline(better, baseline)
    assert cmp_better["candidate_name"] == "lightgbm_quantile"
    assert cmp_better["baseline_name"] == "persistence"
    assert cmp_better["crps_delta"] == pytest.approx(-2.5)
    assert cmp_better["crps_skill_score"] == pytest.approx(0.25)
    assert cmp_better["winkler_delta"] == pytest.approx(-10.0)
    assert cmp_better["winkler_skill_score"] == pytest.approx(0.25)
    assert cmp_better["coverage_error_delta"] == pytest.approx(0.02 - 0.15)
    assert cmp_better["improved"] is True

    cmp_worse = uq.compare_uq_against_baseline(worse, baseline)
    assert cmp_worse["crps_delta"] == pytest.approx(2.5)
    assert cmp_worse["crps_skill_score"] == pytest.approx(-0.25)
    assert cmp_worse["winkler_skill_score"] == pytest.approx(-0.25)
    assert cmp_worse["improved"] is False

    cmp_equal = uq.compare_uq_against_baseline(baseline, baseline)
    assert cmp_equal["crps_delta"] == pytest.approx(0.0)
    assert cmp_equal["crps_skill_score"] == pytest.approx(0.0)
    assert cmp_equal["winkler_skill_score"] == pytest.approx(0.0)
    assert cmp_equal["coverage_error_delta"] == pytest.approx(0.0)
    assert cmp_equal["improved"] is False

    # Zero-baseline safe handling (no ZeroDivisionError)
    perfect = {"crps": 0.0, "winkler_score": 0.0, "ace": 0.0}
    cmp_zero_eq = uq.compare_uq_against_baseline(perfect, perfect)
    assert cmp_zero_eq["crps_skill_score"] == pytest.approx(0.0)
    assert cmp_zero_eq["winkler_skill_score"] == pytest.approx(0.0)
    assert cmp_zero_eq["improved"] is False

    cmp_zero_worse = uq.compare_uq_against_baseline(better, perfect)
    assert cmp_zero_worse["crps_delta"] == pytest.approx(7.5)
    assert cmp_zero_worse["crps_skill_score"] is None
    assert cmp_zero_worse["winkler_skill_score"] is None
    assert cmp_zero_worse["improved"] is False


def test_compare_uq_against_baseline_fallbacks() -> None:
    # Interval-only comparison (no CRPS)
    cmp_interval = uq.compare_uq_against_baseline(
        {"winkler_score": 12.0}, {"winkler_score": 15.0}
    )
    assert cmp_interval["crps_delta"] is None
    assert cmp_interval["winkler_delta"] == pytest.approx(-3.0)
    assert cmp_interval["improved"] is True

    # Equal CRPS, better Winkler breaks tie
    cmp_tie = uq.compare_uq_against_baseline(
        {"crps": 5.0, "winkler_score": 10.0},
        {"crps": 5.0, "winkler_score": 12.0},
    )
    assert cmp_tie["improved"] is True

    # Equal CRPS with no Winkler
    cmp_tie_no_winkler = uq.compare_uq_against_baseline({"crps": 5.0}, {"crps": 5.0})
    assert cmp_tie_no_winkler["improved"] is False

    # Gaussian-only unified entrypoint feeds baseline comparison cleanly
    g_base = uq.evaluate_probabilistic_forecast(
        {
            "model_name": "gauss_wide",
            "actuals": [10.0, 12.0],
            "mean": [10.0, 12.0],
            "std": [5.0, 5.0],
        }
    )
    g_cand = uq.evaluate_probabilistic_forecast(
        {
            "model_name": "gauss_sharp",
            "actuals": [10.0, 12.0],
            "mean": [10.0, 12.0],
            "std": [1.0, 1.0],
        }
    )
    assert g_cand["crps"] is not None
    assert uq.compare_uq_against_baseline(g_cand, g_base)["improved"] is True

    # Coverage-only fallback
    cmp_cov = uq.compare_uq_against_baseline({"ace": 0.01}, {"ace": -0.10})
    assert cmp_cov["improved"] is True

    # Empty evaluations
    cmp_empty = uq.compare_uq_against_baseline({}, {})
    assert cmp_empty["improved"] is False
    assert cmp_empty["crps_delta"] is None


# ---------------------------------------------------------------------------
# 9. Defensive Handling: NaN / Inf, Empty, Mismatched, Invalid Parameters
# ---------------------------------------------------------------------------


def test_nan_and_inf_filtered_safely_across_all_metrics() -> None:
    actuals = [10.0, float("nan"), 20.0, float("inf"), 30.0]
    quantiles = {
        0.05: [8.0, 12.0, float("-inf"), 22.0, 28.0],
        0.50: [10.0, 15.0, 20.0, 25.0, 30.0],
        0.95: [12.0, 18.0, 22.0, 28.0, 32.0],
    }

    # Only steps 0 and 4 are fully finite
    ev = uq.evaluate_probabilistic_forecast(
        {
            "actuals": actuals,
            "quantile_forecasts": quantiles,
            "mean": [10.0, 15.0, float("nan"), 25.0, 30.0],
            "std": [2.0, 2.0, 2.0, 2.0, 2.0],
            "alpha": 0.10,
        }
    )

    assert ev["pinball_loss"]["n_samples"] == 2
    assert ev["pinball_loss"]["dropped_non_finite"] == 3
    assert ev["crps_quantiles"]["n_samples"] == 2
    assert ev["crps_gaussian"]["n_samples"] == 2
    assert ev["interval_metrics"]["n_samples"] == 2
    assert ev["interval_metrics"]["picp"] == pytest.approx(1.0)
    assert ev["quantile_crossings"]["n_samples"] == 4  # step 2 has -inf in q0.05
    assert ev["pit_histogram"]["n_samples"] == 2

    # All-NaN inputs produce clean empty results
    all_nan = [float("nan"), float("inf")]
    assert (
        uq.compute_pinball_loss(all_nan, {0.5: [1.0, 2.0]})["mean_pinball_loss"] is None
    )
    assert uq.compute_crps_from_quantiles(all_nan, {0.5: [1.0, 2.0]})["crps"] is None
    assert uq.compute_crps_gaussian(all_nan, [1.0, 2.0], [1.0, 1.0])["crps"] is None
    assert (
        uq.compute_interval_metrics(all_nan, [0.0, 0.0], [2.0, 2.0])["winkler_score"]
        is None
    )
    assert (
        uq.compute_pit_histogram(all_nan, {0.5: [1.0, 2.0]})["diagnosis"]
        == "insufficient_data"
    )


def test_empty_series_handled_cleanly() -> None:
    assert uq.compute_pinball_loss([], {})["mean_pinball_loss"] is None
    assert uq.compute_crps_from_quantiles([], {})["crps"] is None
    assert uq.compute_crps_gaussian([], [], [])["crps"] is None
    assert uq.compute_interval_metrics([], [], [])["picp"] is None
    assert uq.detect_quantile_crossings({})["crossing_count"] == 0
    assert uq.compute_pit_histogram([], {})["diagnosis"] == "insufficient_data"

    ev_empty = uq.evaluate_probabilistic_forecast({})
    assert ev_empty["n_samples"] == 0
    assert ev_empty["crps"] is None


def test_invalid_inputs_raise_clear_value_errors() -> None:
    # Invalid alpha
    for bad_alpha in (0.0, 1.0, -0.1, 1.5, float("nan"), float("inf")):
        with pytest.raises(ValueError, match="alpha"):
            uq.compute_interval_metrics([1.0], [0.0], [2.0], alpha=bad_alpha)

    # Invalid quantile level q
    for bad_q in (0.0, 1.0, -0.2, 1.2, float("nan"), "not_a_number"):
        with pytest.raises(ValueError, match="Quantile level"):
            uq.compute_pinball_loss([1.0], {bad_q: [1.0]})

    # Duplicate quantile levels (float vs str)
    with pytest.raises(ValueError, match="Duplicate quantile"):
        uq.compute_pinball_loss([1.0], {0.5: [1.0], "0.5": [1.0]})

    # Mismatched lengths
    with pytest.raises(ValueError, match="Length mismatch"):
        uq.compute_pinball_loss([1.0, 2.0], {0.5: [1.0]})
    with pytest.raises(ValueError, match="Length mismatch"):
        uq.compute_interval_metrics([1.0, 2.0], [0.0], [2.0, 3.0])
    with pytest.raises(ValueError, match="Length mismatch"):
        uq.compute_crps_gaussian([1.0, 2.0], [1.0, 2.0], [1.0])
    with pytest.raises(ValueError, match="Length mismatch"):
        uq.detect_quantile_crossings({0.1: [1.0, 2.0], 0.9: [3.0]})

    # Negative std
    with pytest.raises(ValueError, match="non-negative"):
        uq.compute_crps_gaussian([1.0], [1.0], [-0.5])

    # Invalid n_bins
    for bad_bins in (0, -3, True):
        with pytest.raises(ValueError, match="n_bins"):
            uq.compute_pit_histogram([1.0], {0.5: [1.0]}, n_bins=bad_bins)

    # Incomplete interval or Gaussian pairs in unified entrypoint
    with pytest.raises(ValueError, match="lower.*upper"):
        uq.evaluate_probabilistic_forecast({"actuals": [1.0], "lower": [0.0]})
    with pytest.raises(ValueError, match="mean.*std"):
        uq.evaluate_probabilistic_forecast({"actuals": [1.0], "mean": [1.0]})
