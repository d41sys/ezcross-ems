"""Unit tests for pure multivariate forecast verification and conformalized MinT."""

from __future__ import annotations

import math
import random

import pytest
from scipy.stats import chi2 as scipy_chi2
from scipy.stats import t as scipy_t

from app.services.calculations.forecast_verification_suite import (
    compute_multivariate_forecast_scores,
    reconcile_conformal_mint,
    run_diebold_mariano_test,
    run_interval_coverage_backtest,
)

# ---------------------------------------------------------------------------
# 1. Multivariate Proper Scoring Rules (Energy Score & Variogram Score)
# ---------------------------------------------------------------------------


def test_multivariate_scores_degenerate_ensemble_equals_euclidean_error() -> None:
    """When all ensemble members coincide, Energy Score equals ||x - y||_2 exactly."""
    actuals = [[3.0, 4.0], [1.0, 1.0]]
    # Case 0: member=(0,0) -> ||(0,0)-(3,4)||_2 = 5.0; Case 1: member=(1,5) -> 4.0
    ensembles = [
        [[0.0, 0.0], [0.0, 0.0], [0.0, 0.0]],
        [[1.0, 5.0], [1.0, 5.0], [1.0, 5.0]],
    ]
    res = compute_multivariate_forecast_scores(
        {
            "actuals": actuals,
            "candidate_ensembles": ensembles,
            "variogram_order_p": 0.5,
        }
    )
    assert res["n_cases"] == 2
    assert res["dimension"] == 2
    assert res["ensemble_size"] == 3
    assert res["candidate"]["per_case_energy_scores"] == pytest.approx([5.0, 4.0])
    assert res["candidate"]["mean_energy_score"] == pytest.approx(4.5)
    # Case 0: |3-4|^0.5 = 1, ens |0-0|^0.5 = 0 -> (1 - 0)^2 = 1
    # Case 1: |1-1|^0.5 = 0, ens |1-5|^0.5 = 2 -> (0 - 2)^2 = 4
    assert res["candidate"]["per_case_variogram_scores"] == pytest.approx([1.0, 4.0])
    assert res["candidate"]["mean_variogram_score"] == pytest.approx(2.5)
    assert res["baseline"] is None
    assert res["baseline_delta"] is None


def test_multivariate_scores_exact_unbiased_finite_ensemble_formula() -> None:
    """Verify exact 1/(2M(M-1)) unbiased spread denominator for M=2 in 1D."""
    # Single 1D case: y=0, members=[[-1], [1]]
    # obs_term = (1 + 1) / 2 = 1.0
    # sum_{m != m'} |x_m - x_m'| = 2 + 2 = 4 -> 4 / (2 * 2 * 1) = 1.0
    # Unbiased ES = 1.0 - 1.0 = 0.0
    res = compute_multivariate_forecast_scores(
        {
            "actuals": [[0.0]],
            "candidate_ensembles": [[[-1.0], [1.0]]],
        }
    )
    assert res["candidate"]["mean_energy_score"] == pytest.approx(0.0, abs=1e-12)
    assert res["candidate"]["mean_variogram_score"] == pytest.approx(0.0, abs=1e-12)


def test_multivariate_scores_correlated_candidate_beats_uncorrelated_baseline() -> None:
    """Correlated ensemble beats independent/biased baseline on Energy & Variogram Scores."""
    rng = random.Random(2026)
    n_cases = 24
    dim = 4
    n_members = 16

    actuals: list[list[float]] = []
    cand_ensembles: list[list[list[float]]] = []
    base_ensembles: list[list[list[float]]] = []

    for _ in range(n_cases):
        shared = rng.gauss(0.0, 2.5)
        y = [10.0 + shared + rng.gauss(0.0, 0.4) for _ in range(dim)]
        actuals.append(y)

        # Candidate captures shared spatial correlation and centered mean
        cand_case: list[list[float]] = []
        for _ in range(n_members):
            s_m = rng.gauss(0.0, 2.5)
            cand_case.append([10.0 + s_m + rng.gauss(0.0, 0.4) for _ in range(dim)])
        cand_ensembles.append(cand_case)

        # Baseline ignores correlation (independent draws) and carries upward bias
        base_case: list[list[float]] = []
        for _ in range(n_members):
            base_case.append([11.8 + rng.gauss(0.0, 2.5) for _ in range(dim)])
        base_ensembles.append(base_case)

    res = compute_multivariate_forecast_scores(
        {
            "actuals": actuals,
            "candidate_ensembles": cand_ensembles,
            "baseline_ensembles": base_ensembles,
            "variogram_order_p": 0.5,
        }
    )
    delta = res["baseline_delta"]
    assert delta is not None
    assert delta["improved_on_energy_score"] is True
    assert delta["improved_on_variogram_score"] is True
    assert delta["energy_score_delta"] < 0.0
    assert delta["variogram_score_delta"] < 0.0
    assert delta["energy_skill_score"] > 0.0
    assert delta["variogram_skill_score"] > 0.0


def test_multivariate_scores_rejects_invalid_inputs() -> None:
    with pytest.raises(ValueError, match="at least 2"):
        compute_multivariate_forecast_scores(
            {"actuals": [[1.0, 2.0]], "candidate_ensembles": [[[1.0, 2.0]]]}
        )
    with pytest.raises(ValueError, match="weights"):
        compute_multivariate_forecast_scores(
            {
                "actuals": [[1.0, 2.0]],
                "candidate_ensembles": [[[1.0, 2.0], [1.5, 2.5]]],
                "weights": [[0.0, -1.0], [1.0, 0.0]],
            }
        )


# ---------------------------------------------------------------------------
# 2. Kupiec POF & Christoffersen Coverage Backtest
# ---------------------------------------------------------------------------


def test_coverage_backtest_exact_nominal_and_boundary_cases() -> None:
    """Verify exact Kupiec POF formulas at pi_hat=alpha, n1=0, and n1=T."""
    # Exact nominal: 10% exceedances (2 out of 20), well-spaced
    actuals = [10.0] * 20
    lower = [8.0] * 20
    upper = [12.0] * 20
    actuals[4] = 15.0
    actuals[14] = 5.0

    res = run_interval_coverage_backtest(
        {"actuals": actuals, "lower": lower, "upper": upper, "alpha": 0.10}
    )
    assert res["n_exceedances"] == 2
    assert res["kupiec_uc"]["lr_stat"] == pytest.approx(0.0, abs=1e-12)
    assert res["kupiec_uc"]["p_value"] == pytest.approx(1.0, abs=1e-12)
    assert res["passes_uc"] is True
    assert res["passes_ind"] is True
    assert res["passes_cc"] is True
    assert res["conditional_coverage_cc"]["lr_stat"] == pytest.approx(
        res["kupiec_uc"]["lr_stat"] + res["christoffersen_ind"]["lr_stat"]
    )

    # Boundary n1 = 0: LR_uc = -2 * T * ln(1 - alpha), ind degenerate -> LR_ind = 0
    zero_res = run_interval_coverage_backtest(
        {
            "actuals": [10.0] * 20,
            "lower": [0.0] * 20,
            "upper": [20.0] * 20,
            "alpha": 0.10,
        }
    )
    expected_lr_zero = -2.0 * 20 * math.log(0.90)
    assert zero_res["n_exceedances"] == 0
    assert zero_res["kupiec_uc"]["lr_stat"] == pytest.approx(
        expected_lr_zero, rel=1e-10
    )
    assert zero_res["kupiec_uc"]["p_value"] == pytest.approx(
        float(scipy_chi2.sf(expected_lr_zero, 1)), rel=1e-10
    )
    assert zero_res["christoffersen_ind"]["degenerate"] is True
    assert zero_res["christoffersen_ind"]["lr_stat"] == 0.0
    assert zero_res["christoffersen_ind"]["p_value"] == 1.0

    # Boundary n1 = T: LR_uc = -2 * T * ln(alpha)
    all_miss_res = run_interval_coverage_backtest(
        {
            "actuals": [50.0] * 10,
            "lower": [0.0] * 10,
            "upper": [20.0] * 10,
            "alpha": 0.10,
        }
    )
    expected_lr_all = -2.0 * 10 * math.log(0.10)
    assert all_miss_res["n_exceedances"] == 10
    assert all_miss_res["kupiec_uc"]["lr_stat"] == pytest.approx(
        expected_lr_all, rel=1e-10
    )
    assert all_miss_res["passes_uc"] is False


def test_coverage_backtest_detects_clustered_exceedances_and_baseline_upgrade() -> None:
    """Clustered exceedances fail Christoffersen independence while calibrated candidate passes."""
    n = 100
    actuals = [10.0] * n
    # Candidate: 10 isolated exceedances spread every 10 steps (passes UC, IND, CC)
    cand_lo = [8.0] * n
    cand_hi = [12.0] * n
    for idx in range(5, n, 10):
        actuals[idx] = 14.0

    # Baseline: same actuals, but misses 10 consecutive steps [20..29] and is wider elsewhere
    base_lo = [6.0] * n
    base_hi = [15.0] * n
    for idx in range(20, 30):
        base_hi[idx] = 8.5  # forces 10 consecutive clustered misses (n11 = 9)

    res = run_interval_coverage_backtest(
        {
            "actuals": actuals,
            "lower": cand_lo,
            "upper": cand_hi,
            "baseline_lower": base_lo,
            "baseline_upper": base_hi,
            "alpha": 0.10,
            "significance_level": 0.05,
        }
    )
    assert res["passes_uc"] is True
    assert res["passes_ind"] is True
    assert res["passes_cc"] is True
    assert res["baseline"] is not None
    assert res["baseline"]["passes_ind"] is False
    assert res["baseline"]["passes_cc"] is False
    assert res["baseline_delta"] is not None
    assert res["baseline_delta"]["passes_ind_upgraded"] is True
    assert res["baseline_delta"]["passes_cc_upgraded"] is True
    assert res["baseline_delta"]["winkler_delta"] < 0.0


# ---------------------------------------------------------------------------
# 3. Finite-Sample Modified Diebold-Mariano Test
# ---------------------------------------------------------------------------


def test_diebold_mariano_exact_closed_form_and_finite_sample_factor() -> None:
    """Verify exact finite-sample factor, Newey-West HAC, and Student-t p-value."""
    cand_losses = [1.0, 2.0, 1.5, 1.2, 1.8, 1.1, 1.4, 1.3, 1.6, 1.2]
    base_losses = [2.5, 3.0, 2.8, 2.9, 3.1, 2.4, 2.7, 2.6, 3.2, 2.8]
    t_len = len(cand_losses)
    horizon = 2

    res = run_diebold_mariano_test(
        {
            "candidate_losses": cand_losses,
            "baseline_losses": base_losses,
            "horizon": horizon,
            "significance_level": 0.05,
            "alternative": "two_sided",
        }
    )
    expected_factor = math.sqrt(
        (t_len + 1 - 2 * horizon + horizon * (horizon - 1) / t_len) / t_len
    )
    assert res["finite_sample_factor"] == pytest.approx(expected_factor, rel=1e-12)
    assert res["max_lag"] == horizon - 1
    assert res["degrees_of_freedom"] == t_len - 1
    assert res["modified_dm_stat"] == pytest.approx(
        res["dm_stat"] * expected_factor, rel=1e-12
    )
    expected_p = float(2.0 * scipy_t.sf(abs(res["modified_dm_stat"]), t_len - 1))
    assert res["p_value"] == pytest.approx(expected_p, rel=1e-12)
    assert res["statistically_significant"] is True
    assert res["winner"] == "candidate"
    assert res["baseline_delta"]["mean_loss_diff"] < 0.0
    assert res["baseline_delta"]["loss_reduction_pct"] > 0.0


def test_diebold_mariano_degenerate_zero_variance_and_forecast_modes() -> None:
    """Identical forecasts return exact degenerate zero-variance tie; MSE/MAE modes work."""
    same = [10.0, 12.0, 14.0, 11.0, 13.0, 15.0]
    res_tie = run_diebold_mariano_test(
        {
            "actuals": same,
            "candidate_forecast": same,
            "baseline_forecast": same,
            "loss_fn": "mse",
        }
    )
    assert res_tie["degenerate_zero_variance"] is True
    assert res_tie["dm_stat"] == 0.0
    assert res_tie["modified_dm_stat"] == 0.0
    assert res_tie["p_value"] == 1.0
    assert res_tie["statistically_significant"] is False
    assert res_tie["winner"] == "tie"

    # Candidate clearly worse than baseline on MAE
    actuals = [10.0 + i for i in range(20)]
    cand_fc = [y + (2.5 if i % 2 == 0 else -3.5) for i, y in enumerate(actuals)]
    base_fc = [y + (0.2 if i % 2 == 0 else -0.3) for i, y in enumerate(actuals)]
    res_base_wins = run_diebold_mariano_test(
        {
            "actuals": actuals,
            "candidate_forecast": cand_fc,
            "baseline_forecast": base_fc,
            "loss_fn": "mae",
            "alternative": "baseline_better",
        }
    )
    assert res_base_wins["statistically_significant"] is True
    assert res_base_wins["winner"] == "baseline"
    assert res_base_wins["modified_dm_stat"] > 0.0


def test_diebold_mariano_rejects_excessive_horizon() -> None:
    with pytest.raises(ValueError, match="too small for horizon"):
        run_diebold_mariano_test(
            {
                "candidate_losses": [1.0, 2.0, 1.5, 1.2],
                "baseline_losses": [2.0, 2.5, 2.1, 1.9],
                "horizon": 4,
            }
        )


# ---------------------------------------------------------------------------
# 4. Non-Gaussian Conformalized MinT Reconciliation
# ---------------------------------------------------------------------------


def _build_skewed_pv_hierarchy_fixture() -> dict[str, object]:
    """Build a realistic skewed PV hierarchy where Gaussian MinT produces negative lower bounds."""
    rng = random.Random(77)
    hierarchy = {
        "children": {
            "District_PV": ["Feeder_North", "Feeder_South"],
            "Feeder_North": ["Bldg_1", "Bldg_2"],
            "Feeder_South": ["Bldg_3", "Bldg_4"],
        }
    }
    # Order produced by build_cross_sectional_summing_matrix:
    # aggregates: District_PV, Feeder_North, Feeder_South
    # bottom: Bldg_1, Bldg_2, Bldg_3, Bldg_4
    n_cal = 80
    n_test = 30

    def _gen_block(n_steps: int) -> tuple[list[list[float]], list[list[float]]]:
        base_rows: list[list[float]] = []
        actual_rows: list[list[float]] = []
        for step in range(n_steps):
            # Dawn/dusk/cloudy low-PV regime with skewed upside bursts
            hour_factor = max(0.05, math.sin(math.pi * ((step % 12) / 11.0)))
            b_actuals: list[float] = []
            b_bases: list[float] = []
            for b_idx in range(4):
                mean_kw = (1.2 + 0.3 * b_idx) * hour_factor
                # Right-skewed non-negative PV realization (exponential burst around low mean)
                skew_noise = rng.expovariate(1.0 / (0.6 * hour_factor + 0.15)) - (
                    0.6 * hour_factor + 0.15
                )
                y_b = max(0.0, mean_kw + skew_noise)
                # Incoherent base forecast slightly noisy (occasionally slightly negative)
                yhat_b = mean_kw + rng.gauss(0.0, 0.55)
                b_actuals.append(y_b)
                b_bases.append(yhat_b)
            f_north_act = b_actuals[0] + b_actuals[1]
            f_south_act = b_actuals[2] + b_actuals[3]
            dist_act = f_north_act + f_south_act

            # Base aggregate forecasts are incoherent with bottom forecasts
            f_north_base = f_north_act + rng.gauss(0.0, 0.9) + 0.6
            f_south_base = f_south_act + rng.gauss(0.0, 0.9) - 0.5
            dist_base = dist_act + rng.gauss(0.0, 1.2) + 0.8

            actual_rows.append([dist_act, f_north_act, f_south_act, *b_actuals])
            base_rows.append([dist_base, f_north_base, f_south_base, *b_bases])
        return base_rows, actual_rows

    cal_base, cal_act = _gen_block(n_cal)
    test_base, test_act = _gen_block(n_test)
    return {
        "hierarchy": hierarchy,
        "calibration_base_forecasts": cal_base,
        "calibration_actuals": cal_act,
        "test_base_forecasts": test_base,
        "test_actuals": test_act,
    }


def test_conformal_mint_enforces_coherence_non_negativity_and_beats_gaussian_baseline() -> (
    None
):
    fixture = _build_skewed_pv_hierarchy_fixture()
    res = reconcile_conformal_mint(
        {
            **fixture,
            "alpha": 0.10,
            "method": "mint_shrink",
            "non_negative": True,
            "asymmetric_conformal": True,
        }
    )
    assert res["coherence"]["is_coherent"] is True
    assert res["coherence"]["reconciled_max_incoherence"] <= 1e-9
    assert res["coherence"]["base_max_incoherence"] > 0.1
    assert res["non_negative_violations_conformal"] == 0
    assert res["non_negative_violations_gaussian_baseline"] > 0
    assert res["baseline_delta"]["negative_bounds_eliminated"] > 0

    # All reconciled point forecasts must be >= 0
    for row in res["reconciled_point_forecasts"]:
        assert all(val >= -1e-12 for val in row)
    for row in res["conformal_intervals"]["lower"]:
        assert all(val >= 0.0 for val in row)

    # Asymmetric radii capture non-symmetric tail behavior
    assert res["baseline_delta"]["mean_picp_conformal"] is not None
    assert res["baseline_delta"]["mean_picp_conformal"] >= 0.80
    assert res["baseline_delta"]["mean_winkler_conformal"] is not None
    assert res["baseline_delta"]["mean_winkler_gaussian"] is not None
    assert (
        res["baseline_delta"]["mean_winkler_conformal"]
        < res["baseline_delta"]["mean_winkler_gaussian"]
    )


@pytest.mark.parametrize("method", ["mint_shrink", "wls_var", "ols", "bottom_up"])
def test_conformal_mint_supports_all_methods_and_symmetric_mode(method: str) -> None:
    fixture = _build_skewed_pv_hierarchy_fixture()
    res = reconcile_conformal_mint(
        {
            **fixture,
            "method": method,
            "alpha": 0.10,
            "non_negative": True,
            "asymmetric_conformal": False,
        }
    )
    assert res["method"] == method
    assert res["coherence"]["is_coherent"] is True
    assert res["non_negative_violations_conformal"] == 0
    assert res["conformal_intervals"]["lower_radii"] == pytest.approx(
        res["conformal_intervals"]["upper_radii"]
    )


def test_conformal_mint_accepts_explicit_summing_matrix_without_test_actuals() -> None:
    s_mat = [
        [1.0, 1.0],
        [1.0, 0.0],
        [0.0, 1.0],
    ]
    cal_actuals = [[10.0 + t * 0.2, 6.0 + t * 0.1, 4.0 + t * 0.1] for t in range(15)]
    cal_base = [[a[0] + 0.5, a[1] - 0.2, a[2] + 0.3] for a in cal_actuals]
    test_base = [[12.0, 7.0, 4.0], [13.0, 6.5, 5.5]]

    res = reconcile_conformal_mint(
        {
            "summing_matrix": s_mat,
            "series_names": ["Total", "B1", "B2"],
            "calibration_base_forecasts": cal_base,
            "calibration_actuals": cal_actuals,
            "test_base_forecasts": test_base,
            "alpha": 0.20,
            "method": "ols",
            "non_negative": True,
        }
    )
    assert res["series_names"] == ["Total", "B1", "B2"]
    assert res["coherence"]["is_coherent"] is True
    assert res["baseline_delta"]["mean_picp_conformal"] is None
    assert res["baseline_delta"]["mean_winkler_conformal"] is None
