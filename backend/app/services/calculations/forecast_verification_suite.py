"""Multivariate probabilistic forecast verification and conformalized MinT reconciliation.

Pure calculation module (no DB access, no network calls, no I/O side effects).
All public functions are deterministic and use plain Python data structures
(dict in / dict out) with ``math.fsum`` floating-point accumulations.

Implemented components:
1. ``compute_multivariate_forecast_scores`` — Unbiased finite-ensemble Energy Score
   (Gneiting & Raftery 2007) and Variogram Score of order ``p`` (Scheuerer &
   Hamill 2015) with baseline-delta skill scores.
2. ``run_interval_coverage_backtest`` — Prediction-interval calibration & sharpness
   (via ``probabilistic_uq.compute_interval_metrics``) paired with boundary-safe
   Kupiec POF unconditional coverage, Christoffersen independence, and joint
   conditional coverage likelihood-ratio tests.
3. ``run_diebold_mariano_test`` — Equal-predictive-accuracy test using a
   Newey-West Bartlett-kernel HAC long-run variance estimator and the
   Finite-Sample Modified Diebold-Mariano Student-t test statistic.
4. ``reconcile_conformal_mint`` — Distribution-free split-conformalized MinT
   hierarchical forecast reconciliation (symmetric and asymmetric nonconformity
   quantiles with optional exact non-negative coherent projection), benchmarked
   against a Gaussian MinT baseline.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any, Literal

from scipy.stats import chi2 as scipy_chi2  # type: ignore[import-untyped]
from scipy.stats import t as scipy_t  # type: ignore[import-untyped]

from app.services.calculations.hierarchical_forecast_reconciliation import (
    build_cross_sectional_summing_matrix,
    compute_reconciliation_matrix,
    project_non_negative_coherent,
    reconcile_hierarchical_forecasts,
)
from app.services.calculations.probabilistic_uq import compute_interval_metrics

ConformalMintMethod = Literal["mint_shrink", "wls_var", "ols", "bottom_up"]
DmAlternative = Literal["two_sided", "candidate_better", "baseline_better"]
DmLossFn = Literal["mae", "mse"]

_COHERENCE_TOL: float = 1e-9
_ZERO_VARIANCE_TOL: float = 1e-30
_HAC_FLOOR: float = 1e-15

_CONFORMAL_METHOD_MAP: dict[str, str] = {
    "mint_shrink": "mint_shrink",
    "wls_var": "wls_variance",
    "ols": "ols",
    "bottom_up": "bu",
}


# ---------------------------------------------------------------------------
# Internal validation & numerical helpers
# ---------------------------------------------------------------------------


def _require_mapping(value: Any, name: str = "payload") -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be a mapping")
    return value


def _require_sequence(value: Any, name: str) -> Sequence[Any]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a sequence")
    return value


def _as_finite_float(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_min: bool = False,
    strict_max: bool = False,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite real number")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite (got {value!r})")
    if min_value is not None:
        if strict_min and result <= min_value:
            raise ValueError(f"{name} must be > {min_value} (got {result})")
        if not strict_min and result < min_value:
            raise ValueError(f"{name} must be >= {min_value} (got {result})")
    if max_value is not None:
        if strict_max and result >= max_value:
            raise ValueError(f"{name} must be < {max_value} (got {result})")
        if not strict_max and result > max_value:
            raise ValueError(f"{name} must be <= {max_value} (got {result})")
    return result


def _as_int(
    value: Any,
    name: str,
    *,
    min_value: int | None = None,
    max_value: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer")
    if min_value is not None and value < min_value:
        raise ValueError(f"{name} must be >= {min_value} (got {value})")
    if max_value is not None and value > max_value:
        raise ValueError(f"{name} must be <= {max_value} (got {value})")
    return value


def _as_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a boolean")
    return value


def _validate_vector(
    value: Any,
    name: str,
    *,
    expected_length: int | None = None,
    min_length: int = 1,
) -> list[float]:
    seq = _require_sequence(value, name)
    if len(seq) < min_length:
        raise ValueError(f"{name} must contain at least {min_length} element(s)")
    if expected_length is not None and len(seq) != expected_length:
        raise ValueError(f"{name} must have length {expected_length} (got {len(seq)})")
    return [_as_finite_float(item, f"{name}[{idx}]") for idx, item in enumerate(seq)]


def _validate_matrix(
    value: Any,
    name: str,
    *,
    expected_rows: int | None = None,
    expected_cols: int | None = None,
    min_rows: int = 1,
    min_cols: int = 1,
) -> list[list[float]]:
    rows_seq = _require_sequence(value, name)
    n_rows = len(rows_seq)
    if n_rows < min_rows:
        raise ValueError(f"{name} must contain at least {min_rows} row(s)")
    if expected_rows is not None and n_rows != expected_rows:
        raise ValueError(f"{name} must have {expected_rows} row(s) (got {n_rows})")
    matrix: list[list[float]] = []
    inferred_cols: int | None = expected_cols
    for r_idx, row_raw in enumerate(rows_seq):
        row_seq = _require_sequence(row_raw, f"{name}[{r_idx}]")
        n_cols = len(row_seq)
        if n_cols < min_cols:
            raise ValueError(
                f"{name}[{r_idx}] must contain at least {min_cols} column(s)"
            )
        if inferred_cols is None:
            inferred_cols = n_cols
        elif n_cols != inferred_cols:
            raise ValueError(
                f"{name}[{r_idx}] must have {inferred_cols} column(s) (got {n_cols})"
            )
        matrix.append(
            [
                _as_finite_float(item, f"{name}[{r_idx}][{c_idx}]")
                for c_idx, item in enumerate(row_seq)
            ]
        )
    return matrix


def _validate_ensemble_tensor(
    value: Any,
    name: str,
    *,
    expected_cases: int,
    expected_dim: int,
    min_members: int = 2,
) -> list[list[list[float]]]:
    cases_seq = _require_sequence(value, name)
    if len(cases_seq) != expected_cases:
        raise ValueError(
            f"{name} must have {expected_cases} evaluation case(s) (got {len(cases_seq)})"
        )
    tensor: list[list[list[float]]] = []
    inferred_members: int | None = None
    for c_idx, case_raw in enumerate(cases_seq):
        members_mat = _validate_matrix(
            case_raw,
            f"{name}[{c_idx}]",
            expected_rows=inferred_members,
            expected_cols=expected_dim,
            min_rows=min_members,
            min_cols=expected_dim,
        )
        if inferred_members is None:
            inferred_members = len(members_mat)
        tensor.append(members_mat)
    return tensor


def _skill_score(candidate: float, baseline: float) -> float | None:
    """Compute skill score 1 - candidate / baseline with safe zero-baseline handling."""
    if baseline == 0.0:
        return 0.0 if candidate == 0.0 else None
    return (baseline - candidate) / baseline


def _euclidean_distance(a: Sequence[float], b: Sequence[float]) -> float:
    return math.sqrt(math.fsum((x - y) * (x - y) for x, y in zip(a, b, strict=True)))


def _bernoulli_log_lik(successes: int, trials: int, prob: float) -> float:
    """Compute k * ln(p) + (n - k) * ln(1 - p) with exact 0 * ln(0) = 0 convention."""
    failures = trials - successes
    total = 0.0
    if successes > 0:
        if prob <= 0.0:
            return -math.inf
        total += successes * math.log(prob)
    if failures > 0:
        if prob >= 1.0:
            return -math.inf
        total += failures * math.log(1.0 - prob)
    return total


def _split_conformal_quantile(scores: Sequence[float], alpha: float) -> float:
    """Exact finite-sample split-conformal order statistic ceil((N + 1) * (1 - alpha))."""
    n = len(scores)
    if n == 0:
        raise ValueError("Cannot compute split-conformal quantile on empty scores")
    ordered = sorted(scores)
    rank = math.ceil((n + 1) * (1.0 - alpha))
    idx = min(max(rank, 1), n) - 1
    return ordered[idx]


def _mat_vec(matrix: Sequence[Sequence[float]], vec: Sequence[float]) -> list[float]:
    return [
        math.fsum(a_ij * x_j for a_ij, x_j in zip(row, vec, strict=True))
        for row in matrix
    ]


def _compute_max_incoherence(
    summing_matrix: Sequence[Sequence[float]],
    bottom_indices: Sequence[int],
    forecasts_2d: Sequence[Sequence[float]],
) -> float:
    """Return max_{t, i} |y_{t,i} - (S b_t)_i| across all horizons and series."""
    max_err = 0.0
    for row in forecasts_2d:
        bottom_vec = [row[idx] for idx in bottom_indices]
        reconstructed = _mat_vec(summing_matrix, bottom_vec)
        for obs, rec in zip(row, reconstructed, strict=True):
            err = abs(obs - rec)
            if err > max_err:
                max_err = err
    return max_err


def _extract_bottom_indices(summing_matrix: Sequence[Sequence[float]]) -> list[int]:
    """Identify the unit-basis row index for each bottom column in S."""
    n_bottom = len(summing_matrix[0])
    unit_row_for_col: dict[int, int] = {}
    for r_idx, row in enumerate(summing_matrix):
        ones = [c_idx for c_idx, val in enumerate(row) if val == 1.0]
        if len(ones) == 1:
            unit_row_for_col[ones[0]] = r_idx
    if len(unit_row_for_col) != n_bottom:
        raise ValueError(
            "summing_matrix must contain a unit basis row for every bottom series"
        )
    return [unit_row_for_col[c] for c in range(n_bottom)]


# ---------------------------------------------------------------------------
# 1. Multivariate Proper Scoring Rules (Energy Score & Variogram Score)
# ---------------------------------------------------------------------------


def _score_ensemble_batch(
    actuals: Sequence[Sequence[float]],
    ensembles: Sequence[Sequence[Sequence[float]]],
    variogram_order_p: float,
    weights: Sequence[Sequence[float]],
) -> dict[str, Any]:
    n_cases = len(actuals)
    dim = len(actuals[0])
    n_members = len(ensembles[0])

    per_case_es: list[float] = []
    per_case_vs: list[float] = []

    pair_denom = float(n_members * (n_members - 1))
    inv_m = 1.0 / float(n_members)

    for case_idx in range(n_cases):
        y = actuals[case_idx]
        members = ensembles[case_idx]

        # Unbiased finite-ensemble Energy Score:
        #   (1/M) * sum_m ||x_m - y||_2 - (1/(2*M*(M-1))) * sum_{m != m'} ||x_m - x_{m'}||_2
        # By symmetry of ||x_m - x_{m'}||_2, the double sum over m != m' equals
        # 2 * sum_{m < m'} ||x_m - x_{m'}||_2, cancelling the factor of 2.
        obs_term = math.fsum(_euclidean_distance(m_vec, y) for m_vec in members) * inv_m

        pair_dists: list[float] = []
        for m_i in range(n_members):
            vec_i = members[m_i]
            for m_j in range(m_i + 1, n_members):
                pair_dists.append(_euclidean_distance(vec_i, members[m_j]))
        spread_term = math.fsum(pair_dists) / pair_denom
        per_case_es.append(obs_term - spread_term)

        # Variogram Score of order p:
        #   sum_{i < j} w_{ij} * (|y_i - y_j|^p - (1/M) * sum_m |x_{m,i} - x_{m,j}|^p)^2
        vs_terms: list[float] = []
        for i in range(dim):
            y_i = y[i]
            for j in range(i + 1, dim):
                w_ij = weights[i][j]
                if w_ij == 0.0:
                    continue
                obs_diff_p = abs(y_i - y[j]) ** variogram_order_p
                ens_diff_p = (
                    math.fsum(
                        abs(m_vec[i] - m_vec[j]) ** variogram_order_p
                        for m_vec in members
                    )
                    * inv_m
                )
                delta = obs_diff_p - ens_diff_p
                vs_terms.append(w_ij * delta * delta)
        per_case_vs.append(math.fsum(vs_terms))

    mean_es = math.fsum(per_case_es) / float(n_cases)
    mean_vs = math.fsum(per_case_vs) / float(n_cases)
    return {
        "ensemble_size": n_members,
        "mean_energy_score": mean_es,
        "mean_variogram_score": mean_vs,
        "per_case_energy_scores": per_case_es,
        "per_case_variogram_scores": per_case_vs,
    }


def compute_multivariate_forecast_scores(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Compute unbiased finite-ensemble Energy Score and Variogram Score.

    Args:
        payload: Mapping containing:
          - ``actuals``: 2D sequence ``(N_eval, D)`` of multivariate actuals.
          - ``candidate_ensembles``: 3D sequence ``(N_eval, M, D)`` with ``M >= 2``.
          - ``baseline_ensembles``: optional 3D sequence ``(N_eval, M_base, D)``
            with ``M_base >= 2``.
          - ``variogram_order_p``: positive float (default ``0.5``).
          - ``weights``: optional ``D x D`` non-negative weight matrix
            (default ``1.0`` for ``i != j``, ``0.0`` on diagonal).

    Returns:
        Dict with ``n_cases``, ``dimension``, ``ensemble_size``,
        ``variogram_order_p``, ``candidate``, ``baseline``, and ``baseline_delta``.
    """
    data = _require_mapping(payload, "payload")
    actuals = _validate_matrix(data.get("actuals"), "actuals", min_rows=1, min_cols=1)
    n_cases = len(actuals)
    dim = len(actuals[0])

    candidate_ensembles = _validate_ensemble_tensor(
        data.get("candidate_ensembles"),
        "candidate_ensembles",
        expected_cases=n_cases,
        expected_dim=dim,
        min_members=2,
    )

    variogram_order_p = _as_finite_float(
        data.get("variogram_order_p", 0.5),
        "variogram_order_p",
        min_value=0.0,
        strict_min=True,
    )

    raw_weights = data.get("weights")
    if raw_weights is None:
        weights = [[0.0 if i == j else 1.0 for j in range(dim)] for i in range(dim)]
    else:
        weights = _validate_matrix(
            raw_weights,
            "weights",
            expected_rows=dim,
            expected_cols=dim,
        )
        for i in range(dim):
            for j in range(dim):
                if weights[i][j] < 0.0:
                    raise ValueError(
                        f"weights[{i}][{j}] must be >= 0 (got {weights[i][j]})"
                    )

    candidate_scores = _score_ensemble_batch(
        actuals=actuals,
        ensembles=candidate_ensembles,
        variogram_order_p=variogram_order_p,
        weights=weights,
    )

    baseline_scores: dict[str, Any] | None = None
    baseline_delta: dict[str, Any] | None = None
    if data.get("baseline_ensembles") is not None:
        baseline_ensembles = _validate_ensemble_tensor(
            data["baseline_ensembles"],
            "baseline_ensembles",
            expected_cases=n_cases,
            expected_dim=dim,
            min_members=2,
        )
        baseline_scores = _score_ensemble_batch(
            actuals=actuals,
            ensembles=baseline_ensembles,
            variogram_order_p=variogram_order_p,
            weights=weights,
        )
        cand_es = float(candidate_scores["mean_energy_score"])
        base_es = float(baseline_scores["mean_energy_score"])
        cand_vs = float(candidate_scores["mean_variogram_score"])
        base_vs = float(baseline_scores["mean_variogram_score"])
        baseline_delta = {
            "energy_score_delta": cand_es - base_es,
            "energy_skill_score": _skill_score(cand_es, base_es),
            "variogram_score_delta": cand_vs - base_vs,
            "variogram_skill_score": _skill_score(cand_vs, base_vs),
            "improved_on_energy_score": cand_es < base_es,
            "improved_on_variogram_score": cand_vs < base_vs,
        }

    return {
        "n_cases": n_cases,
        "dimension": dim,
        "ensemble_size": candidate_scores["ensemble_size"],
        "variogram_order_p": variogram_order_p,
        "candidate": {
            "mean_energy_score": candidate_scores["mean_energy_score"],
            "mean_variogram_score": candidate_scores["mean_variogram_score"],
            "per_case_energy_scores": candidate_scores["per_case_energy_scores"],
            "per_case_variogram_scores": candidate_scores["per_case_variogram_scores"],
        },
        "baseline": baseline_scores,
        "baseline_delta": baseline_delta,
    }


# ---------------------------------------------------------------------------
# 2. Kupiec POF & Christoffersen Independence / Conditional Coverage Backtest
# ---------------------------------------------------------------------------


def _evaluate_single_coverage_backtest(
    actuals: Sequence[float],
    lower: Sequence[float],
    upper: Sequence[float],
    alpha: float,
    significance_level: float,
) -> dict[str, Any]:
    interval_metrics = compute_interval_metrics(actuals, lower, upper, alpha=alpha)
    n_obs = len(actuals)

    exceedances = [
        1 if (y < lo or y > hi) else 0
        for y, lo, hi in zip(actuals, lower, upper, strict=True)
    ]
    n_exceedances = sum(exceedances)
    n_covered = n_obs - n_exceedances
    empirical_exceedance_rate = float(n_exceedances) / float(n_obs)

    # Kupiec POF unconditional coverage likelihood-ratio test (chi2, df=1)
    ll_null_uc = _bernoulli_log_lik(n_exceedances, n_obs, alpha)
    ll_alt_uc = _bernoulli_log_lik(n_exceedances, n_obs, empirical_exceedance_rate)
    lr_uc = max(0.0, -2.0 * (ll_null_uc - ll_alt_uc))
    p_value_uc = float(scipy_chi2.sf(lr_uc, 1))

    # Christoffersen first-order Markov independence test (chi2, df=1)
    n00 = 0
    n01 = 0
    n10 = 0
    n11 = 0
    for idx in range(1, n_obs):
        prev_hit = exceedances[idx - 1]
        curr_hit = exceedances[idx]
        if prev_hit == 0 and curr_hit == 0:
            n00 += 1
        elif prev_hit == 0 and curr_hit == 1:
            n01 += 1
        elif prev_hit == 1 and curr_hit == 0:
            n10 += 1
        else:
            n11 += 1

    r0 = n00 + n01
    r1 = n10 + n11
    n_transitions = n_obs - 1
    total_to_1 = n01 + n11
    total_to_0 = n00 + n10

    pi_01 = float(n01) / float(r0) if r0 > 0 else 0.0
    pi_11 = float(n11) / float(r1) if r1 > 0 else 0.0
    pi_2 = float(total_to_1) / float(n_transitions)

    if r0 == 0 or r1 == 0 or total_to_1 == 0 or total_to_0 == 0:
        lr_ind = 0.0
        p_value_ind = 1.0
        ind_degenerate = True
    else:
        ll_null_ind = _bernoulli_log_lik(total_to_1, n_transitions, pi_2)
        ll_alt_ind = _bernoulli_log_lik(n01, r0, pi_01) + _bernoulli_log_lik(
            n11, r1, pi_11
        )
        lr_ind = max(0.0, -2.0 * (ll_null_ind - ll_alt_ind))
        p_value_ind = float(scipy_chi2.sf(lr_ind, 1))
        ind_degenerate = False

    # Joint conditional coverage test (chi2, df=2)
    lr_cc = lr_uc + lr_ind
    p_value_cc = float(scipy_chi2.sf(lr_cc, 2))

    return {
        "n_samples": n_obs,
        "alpha": alpha,
        "nominal_coverage": float(interval_metrics["nominal_coverage"]),
        "picp": float(interval_metrics["picp"]),
        "ace": float(interval_metrics["ace"]),
        "winkler_score": float(interval_metrics["winkler_score"]),
        "pinaw": interval_metrics["pinaw"],
        "mean_width": float(interval_metrics["mean_width"]),
        "inverted_interval_count": int(interval_metrics["inverted_interval_count"]),
        "n_exceedances": n_exceedances,
        "n_covered": n_covered,
        "empirical_exceedance_rate": empirical_exceedance_rate,
        "exceedance_sequence": exceedances,
        "transitions": {"n00": n00, "n01": n01, "n10": n10, "n11": n11},
        "transition_probabilities": {"pi_01": pi_01, "pi_11": pi_11, "pi_2": pi_2},
        "kupiec_uc": {
            "lr_stat": lr_uc,
            "df": 1,
            "p_value": p_value_uc,
            "passes": p_value_uc >= significance_level,
        },
        "christoffersen_ind": {
            "lr_stat": lr_ind,
            "df": 1,
            "p_value": p_value_ind,
            "passes": p_value_ind >= significance_level,
            "degenerate": ind_degenerate,
        },
        "conditional_coverage_cc": {
            "lr_stat": lr_cc,
            "df": 2,
            "p_value": p_value_cc,
            "passes": p_value_cc >= significance_level,
        },
        "passes_uc": p_value_uc >= significance_level,
        "passes_ind": p_value_ind >= significance_level,
        "passes_cc": p_value_cc >= significance_level,
    }


def run_interval_coverage_backtest(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Run Kupiec POF, Christoffersen independence, and conditional coverage backtest.

    Args:
        payload: Mapping containing:
          - ``actuals``: sequence of observed values (length ``T >= 2``).
          - ``lower`` / ``upper``: candidate prediction interval bounds (length ``T``).
          - ``alpha``: nominal miscoverage rate in ``(0, 1)`` (default ``0.10``).
          - ``significance_level``: hypothesis test size in ``(0, 1)`` (default ``0.05``).
          - ``baseline_lower`` / ``baseline_upper``: optional baseline interval bounds.

    Returns:
        Dict with candidate interval metrics, Kupiec/Christoffersen LR statistics
        and pass flags, optional ``baseline``, and optional ``baseline_delta``.
    """
    data = _require_mapping(payload, "payload")
    actuals = _validate_vector(data.get("actuals"), "actuals", min_length=2)
    n_obs = len(actuals)
    lower = _validate_vector(data.get("lower"), "lower", expected_length=n_obs)
    upper = _validate_vector(data.get("upper"), "upper", expected_length=n_obs)

    alpha = _as_finite_float(
        data.get("alpha", 0.10),
        "alpha",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
        strict_max=True,
    )
    significance_level = _as_finite_float(
        data.get("significance_level", 0.05),
        "significance_level",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
        strict_max=True,
    )

    raw_base_lo = data.get("baseline_lower")
    raw_base_hi = data.get("baseline_upper")
    if (raw_base_lo is None) != (raw_base_hi is None):
        raise ValueError(
            "Both 'baseline_lower' and 'baseline_upper' must be provided together"
        )

    candidate = _evaluate_single_coverage_backtest(
        actuals=actuals,
        lower=lower,
        upper=upper,
        alpha=alpha,
        significance_level=significance_level,
    )

    baseline: dict[str, Any] | None = None
    baseline_delta: dict[str, Any] | None = None
    if raw_base_lo is not None and raw_base_hi is not None:
        base_lo = _validate_vector(raw_base_lo, "baseline_lower", expected_length=n_obs)
        base_hi = _validate_vector(raw_base_hi, "baseline_upper", expected_length=n_obs)
        baseline = _evaluate_single_coverage_backtest(
            actuals=actuals,
            lower=base_lo,
            upper=base_hi,
            alpha=alpha,
            significance_level=significance_level,
        )
        cand_winkler = float(candidate["winkler_score"])
        base_winkler = float(baseline["winkler_score"])
        baseline_delta = {
            "winkler_delta": cand_winkler - base_winkler,
            "winkler_skill_score": _skill_score(cand_winkler, base_winkler),
            "picp_delta": float(candidate["picp"]) - float(baseline["picp"]),
            "ace_abs_reduction": abs(float(baseline["ace"]))
            - abs(float(candidate["ace"])),
            "passes_uc_upgraded": bool(
                candidate["passes_uc"] and not baseline["passes_uc"]
            ),
            "passes_ind_upgraded": bool(
                candidate["passes_ind"] and not baseline["passes_ind"]
            ),
            "passes_cc_upgraded": bool(
                candidate["passes_cc"] and not baseline["passes_cc"]
            ),
        }

    return {
        "significance_level": significance_level,
        **candidate,
        "baseline": baseline,
        "baseline_delta": baseline_delta,
    }


# ---------------------------------------------------------------------------
# 3. Finite-Sample Modified Diebold-Mariano Test with Newey-West HAC Variance
# ---------------------------------------------------------------------------


def run_diebold_mariano_test(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Run the Finite-Sample Modified Diebold-Mariano equal-predictive-accuracy test.

    Accepts either direct loss sequences (``candidate_losses`` and ``baseline_losses``)
    or point forecasts + actuals (``actuals``, ``candidate_forecast``,
    ``baseline_forecast``, and ``loss_fn`` in ``{"mae", "mse"}``).

    Args:
        payload: Input mapping with loss sequences or forecast/actual series,
            ``horizon >= 1``, optional ``max_lag`` (default ``horizon - 1``),
            ``significance_level`` in ``(0, 1)``, and ``alternative`` in
            ``{"two_sided", "candidate_better", "baseline_better"}``.

    Returns:
        Dict with ``n_samples``, ``horizon``, ``max_lag``, ``alternative``,
        ``significance_level``, ``loss_fn``, ``dm_stat``, ``modified_dm_stat``,
        ``finite_sample_factor``, ``degrees_of_freedom``, ``p_value``,
        ``hac_variance``, ``degenerate_zero_variance``, ``statistically_significant``,
        ``winner``, and ``baseline_delta``.
    """
    data = _require_mapping(payload, "payload")

    has_direct_losses = (
        data.get("candidate_losses") is not None
        or data.get("baseline_losses") is not None
    )
    has_forecasts = (
        data.get("actuals") is not None
        or data.get("candidate_forecast") is not None
        or data.get("baseline_forecast") is not None
    )

    if has_direct_losses and has_forecasts:
        raise ValueError(
            "Provide either direct losses ('candidate_losses', 'baseline_losses') "
            "or forecasts ('actuals', 'candidate_forecast', 'baseline_forecast'), not both"
        )
    if not has_direct_losses and not has_forecasts:
        raise ValueError(
            "Provide either direct losses ('candidate_losses', 'baseline_losses') "
            "or forecasts ('actuals', 'candidate_forecast', 'baseline_forecast')"
        )

    loss_fn_used: str
    if has_direct_losses:
        if data.get("candidate_losses") is None or data.get("baseline_losses") is None:
            raise ValueError(
                "Both 'candidate_losses' and 'baseline_losses' are required"
            )
        cand_losses = _validate_vector(
            data["candidate_losses"], "candidate_losses", min_length=2
        )
        base_losses = _validate_vector(
            data["baseline_losses"],
            "baseline_losses",
            expected_length=len(cand_losses),
        )
        loss_fn_used = "direct"
    else:
        if (
            data.get("actuals") is None
            or data.get("candidate_forecast") is None
            or data.get("baseline_forecast") is None
        ):
            raise ValueError(
                "'actuals', 'candidate_forecast', and 'baseline_forecast' are all required"
            )
        raw_loss_fn = data.get("loss_fn", "mse")
        if raw_loss_fn not in ("mae", "mse"):
            raise ValueError(f"loss_fn must be 'mae' or 'mse', got {raw_loss_fn!r}")
        loss_fn_used = str(raw_loss_fn)

        actuals = _validate_vector(data["actuals"], "actuals", min_length=2)
        n_obs = len(actuals)
        cand_fc = _validate_vector(
            data["candidate_forecast"], "candidate_forecast", expected_length=n_obs
        )
        base_fc = _validate_vector(
            data["baseline_forecast"], "baseline_forecast", expected_length=n_obs
        )
        if loss_fn_used == "mae":
            cand_losses = [
                abs(y - yhat) for y, yhat in zip(actuals, cand_fc, strict=True)
            ]
            base_losses = [
                abs(y - yhat) for y, yhat in zip(actuals, base_fc, strict=True)
            ]
        else:
            cand_losses = [
                (y - yhat) * (y - yhat)
                for y, yhat in zip(actuals, cand_fc, strict=True)
            ]
            base_losses = [
                (y - yhat) * (y - yhat)
                for y, yhat in zip(actuals, base_fc, strict=True)
            ]

    n_obs = len(cand_losses)
    horizon = _as_int(data.get("horizon", 1), "horizon", min_value=1)
    max_lag_raw = data.get("max_lag")
    if max_lag_raw is None:
        max_lag = horizon - 1
    else:
        max_lag = _as_int(max_lag_raw, "max_lag", min_value=0)
    if max_lag >= n_obs:
        raise ValueError(
            f"max_lag ({max_lag}) must be strictly less than n_samples ({n_obs})"
        )

    significance_level = _as_finite_float(
        data.get("significance_level", 0.05),
        "significance_level",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
        strict_max=True,
    )
    alternative = data.get("alternative", "two_sided")
    if alternative not in ("two_sided", "candidate_better", "baseline_better"):
        raise ValueError(
            f"alternative must be 'two_sided', 'candidate_better', or 'baseline_better', "
            f"got {alternative!r}"
        )

    # Finite-sample modified DM correction factor:
    #   c = sqrt((T + 1 - 2h + h(h - 1)/T) / T)
    factor_num = (
        float(n_obs)
        + 1.0
        - 2.0 * float(horizon)
        + float(horizon * (horizon - 1)) / float(n_obs)
    )
    if factor_num <= 0.0:
        raise ValueError(
            f"Sample size ({n_obs}) is too small for horizon ({horizon}) "
            f"in finite-sample modified DM correction (T + 1 - 2h + h(h-1)/T = {factor_num:.4g} <= 0)"
        )
    finite_sample_factor = math.sqrt(factor_num / float(n_obs))

    diffs = [c - b for c, b in zip(cand_losses, base_losses, strict=True)]
    mean_cand_loss = math.fsum(cand_losses) / float(n_obs)
    mean_base_loss = math.fsum(base_losses) / float(n_obs)
    mean_diff = math.fsum(diffs) / float(n_obs)
    centered = [d - mean_diff for d in diffs]

    gamma_0 = math.fsum(c * c for c in centered) / float(n_obs)

    # Newey-West Bartlett-kernel HAC long-run variance estimator
    weighted_cov_terms: list[float] = []
    for lag in range(1, max_lag + 1):
        weight = 1.0 - float(lag) / float(max_lag + 1)
        gamma_k = math.fsum(
            centered[t] * centered[t - lag] for t in range(lag, n_obs)
        ) / float(n_obs)
        weighted_cov_terms.append(2.0 * weight * gamma_k)

    raw_hac_variance = gamma_0 + math.fsum(weighted_cov_terms)
    df = n_obs - 1

    loss_reduction_pct: float | None = None
    if mean_base_loss > 0.0:
        loss_reduction_pct = 100.0 * (mean_base_loss - mean_cand_loss) / mean_base_loss
    elif mean_base_loss == 0.0 and mean_cand_loss == 0.0:
        loss_reduction_pct = 0.0

    baseline_delta = {
        "mean_candidate_loss": mean_cand_loss,
        "mean_baseline_loss": mean_base_loss,
        "mean_loss_diff": mean_diff,
        "loss_reduction_pct": loss_reduction_pct,
    }

    if gamma_0 <= _ZERO_VARIANCE_TOL:
        # Degenerate zero-variance differential sequence (e.g. identical losses)
        return {
            "n_samples": n_obs,
            "horizon": horizon,
            "max_lag": max_lag,
            "alternative": alternative,
            "significance_level": significance_level,
            "loss_fn": loss_fn_used,
            "dm_stat": 0.0,
            "modified_dm_stat": 0.0,
            "finite_sample_factor": finite_sample_factor,
            "degrees_of_freedom": df,
            "p_value": 1.0,
            "hac_variance": 0.0,
            "degenerate_zero_variance": True,
            "statistically_significant": False,
            "winner": "tie",
            "baseline_delta": baseline_delta,
        }

    hac_variance = max(raw_hac_variance, _HAC_FLOOR)
    std_err = math.sqrt(hac_variance / float(n_obs))
    dm_stat = mean_diff / std_err
    modified_dm_stat = dm_stat * finite_sample_factor

    if alternative == "two_sided":
        p_value = float(2.0 * scipy_t.sf(abs(modified_dm_stat), df))
    elif alternative == "candidate_better":
        p_value = float(scipy_t.cdf(modified_dm_stat, df))
    else:
        p_value = float(scipy_t.sf(modified_dm_stat, df))

    p_value = min(max(p_value, 0.0), 1.0)
    statistically_significant = p_value < significance_level

    winner: Literal["candidate", "baseline", "tie"]
    if not statistically_significant:
        winner = "tie"
    elif modified_dm_stat < 0.0:
        winner = "candidate"
    elif modified_dm_stat > 0.0:
        winner = "baseline"
    else:
        winner = "tie"

    return {
        "n_samples": n_obs,
        "horizon": horizon,
        "max_lag": max_lag,
        "alternative": alternative,
        "significance_level": significance_level,
        "loss_fn": loss_fn_used,
        "dm_stat": dm_stat,
        "modified_dm_stat": modified_dm_stat,
        "finite_sample_factor": finite_sample_factor,
        "degrees_of_freedom": df,
        "p_value": p_value,
        "hac_variance": hac_variance,
        "degenerate_zero_variance": False,
        "statistically_significant": statistically_significant,
        "winner": winner,
        "baseline_delta": baseline_delta,
    }


# ---------------------------------------------------------------------------
# 4. Non-Gaussian Conformalized MinT Hierarchical Reconciliation
# ---------------------------------------------------------------------------


def _reconcile_point_batch(
    *,
    summing_matrix: Sequence[Sequence[float]],
    bottom_indices: Sequence[int],
    reconciliation_matrix: Sequence[Sequence[float]],
    weight_matrix: Sequence[Sequence[float]] | None,
    base_forecasts_2d: Sequence[Sequence[float]],
    internal_method: str,
    non_negative: bool,
) -> list[list[float]]:
    """Apply linear reconciliation S P y_hat and optional exact non-negative coherent projection."""
    linear_reconciled = [
        _mat_vec(reconciliation_matrix, row) for row in base_forecasts_2d
    ]
    if not non_negative:
        return linear_reconciled

    if internal_method == "bu":
        # Bottom-up non-negative coherent projection clamps bottom series at 0 and sums via S
        out: list[list[float]] = []
        for row in linear_reconciled:
            bottom_nn = [max(0.0, row[idx]) for idx in bottom_indices]
            out.append(_mat_vec(summing_matrix, bottom_nn))
        return out

    # Exact Lawson-Hanson NNLS/QP projection preserving coherence S b and b >= 0
    proj_payload: dict[str, Any] = {
        "summing_matrix": summing_matrix,
        "base_forecasts": base_forecasts_2d,
    }
    if weight_matrix is not None:
        proj_payload["weight_matrix"] = weight_matrix
    proj_res = project_non_negative_coherent(proj_payload)
    return [list(r) for r in proj_res["reconciled_forecasts"]]


def reconcile_conformal_mint(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Distribution-free split-conformalized MinT hierarchical forecast reconciliation.

    Computes reconciled point forecasts via ``compute_reconciliation_matrix`` (with
    optional exact non-negative coherent projection via ``project_non_negative_coherent``),
    constructs symmetric or asymmetric split-conformal prediction intervals on
    reconciled calibration residuals, and benchmarks against a Gaussian MinT baseline
    from ``reconcile_hierarchical_forecasts``.

    Args:
        payload: Mapping containing:
          - Hierarchy definition: either ``hierarchy`` (dict accepted by
            ``build_cross_sectional_summing_matrix``) OR ``summing_matrix`` (binary
            ``n_total x n_bottom`` matrix) with optional ``series_names``.
          - ``calibration_base_forecasts``: ``(N_cal, n_total)`` with ``N_cal >= 10``.
          - ``calibration_actuals``: ``(N_cal, n_total)``.
          - ``test_base_forecasts``: ``(N_test, n_total)`` with ``N_test >= 1``.
          - ``test_actuals``: optional ``(N_test, n_total)``.
          - ``alpha``: miscoverage level in ``(0, 1)`` (default ``0.10``).
          - ``method``: ``"mint_shrink" | "wls_var" | "ols" | "bottom_up"``.
          - ``non_negative``: bool (default ``True``).
          - ``asymmetric_conformal``: bool (default ``True``).

    Returns:
        Dict with reconciled point forecasts, conformal & Gaussian baseline intervals,
        coherence diagnostics, non-negative violation counts, and baseline deltas.
    """
    data = _require_mapping(payload, "payload")

    has_hier = data.get("hierarchy") is not None
    has_s = data.get("summing_matrix") is not None
    if has_hier == has_s:
        raise ValueError("Provide exactly one of 'hierarchy' or 'summing_matrix'")

    if has_hier:
        hier_meta = build_cross_sectional_summing_matrix(data["hierarchy"])
        summing_matrix: list[list[float]] = [
            [float(v) for v in row] for row in hier_meta["summing_matrix"]
        ]
        series_names: list[str] = list(hier_meta["series_names"])
        aggregate_names: list[str] = list(hier_meta["aggregate_names"])
        bottom_names: list[str] = list(hier_meta["bottom_names"])
    else:
        summing_matrix = _validate_matrix(
            data["summing_matrix"], "summing_matrix", min_rows=1, min_cols=1
        )
        n_total_s = len(summing_matrix)
        raw_names = data.get("series_names")
        if raw_names is not None:
            names_seq = _require_sequence(raw_names, "series_names")
            if len(names_seq) != n_total_s:
                raise ValueError(
                    f"series_names must have length {n_total_s} (got {len(names_seq)})"
                )
            series_names = [str(item).strip() for item in names_seq]
            if any(not s for s in series_names) or len(set(series_names)) != n_total_s:
                raise ValueError("series_names must contain unique non-empty strings")
        else:
            series_names = [f"s{idx}" for idx in range(n_total_s)]
        bottom_idxs_tmp = _extract_bottom_indices(summing_matrix)
        bottom_set_tmp = set(bottom_idxs_tmp)
        aggregate_names = [
            series_names[i] for i in range(n_total_s) if i not in bottom_set_tmp
        ]
        bottom_names = [series_names[i] for i in bottom_idxs_tmp]

    n_total = len(summing_matrix)
    bottom_indices = _extract_bottom_indices(summing_matrix)

    raw_method = data.get("method", "mint_shrink")
    if not isinstance(raw_method, str) or raw_method not in _CONFORMAL_METHOD_MAP:
        raise ValueError(
            f"method must be one of {sorted(_CONFORMAL_METHOD_MAP.keys())}, got {raw_method!r}"
        )
    internal_method = _CONFORMAL_METHOD_MAP[raw_method]

    alpha = _as_finite_float(
        data.get("alpha", 0.10),
        "alpha",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
        strict_max=True,
    )
    non_negative = _as_bool(data.get("non_negative", True), "non_negative")
    asymmetric_conformal = _as_bool(
        data.get("asymmetric_conformal", True), "asymmetric_conformal"
    )

    cal_base = _validate_matrix(
        data.get("calibration_base_forecasts"),
        "calibration_base_forecasts",
        min_rows=10,
        expected_cols=n_total,
    )
    n_cal = len(cal_base)
    cal_actuals = _validate_matrix(
        data.get("calibration_actuals"),
        "calibration_actuals",
        expected_rows=n_cal,
        expected_cols=n_total,
    )
    test_base = _validate_matrix(
        data.get("test_base_forecasts"),
        "test_base_forecasts",
        min_rows=1,
        expected_cols=n_total,
    )
    n_test = len(test_base)

    test_actuals: list[list[float]] | None = None
    if data.get("test_actuals") is not None:
        test_actuals = _validate_matrix(
            data["test_actuals"],
            "test_actuals",
            expected_rows=n_test,
            expected_cols=n_total,
        )

    # Step 1: Calibration residuals & reconciliation projection matrix
    cal_residuals = [
        [cal_actuals[t][i] - cal_base[t][i] for i in range(n_total)]
        for t in range(n_cal)
    ]

    proj_info = compute_reconciliation_matrix(
        {
            "summing_matrix": summing_matrix,
            "method": internal_method,
            "residuals": cal_residuals,
        }
    )
    reconciliation_matrix: list[list[float]] = proj_info["reconciliation_matrix"]
    weight_matrix: list[list[float]] | None = proj_info["weight_matrix"]

    # Step 2: Reconcile calibration and test point forecasts (with optional NN coherent projection)
    cal_reconciled = _reconcile_point_batch(
        summing_matrix=summing_matrix,
        bottom_indices=bottom_indices,
        reconciliation_matrix=reconciliation_matrix,
        weight_matrix=weight_matrix,
        base_forecasts_2d=cal_base,
        internal_method=internal_method,
        non_negative=non_negative,
    )
    test_reconciled = _reconcile_point_batch(
        summing_matrix=summing_matrix,
        bottom_indices=bottom_indices,
        reconciliation_matrix=reconciliation_matrix,
        weight_matrix=weight_matrix,
        base_forecasts_2d=test_base,
        internal_method=internal_method,
        non_negative=non_negative,
    )

    # Step 3: Split-conformal radii on reconciled calibration residuals
    q_lower_radii: list[float] = []
    q_upper_radii: list[float] = []
    for col in range(n_total):
        rec_resids = [
            cal_actuals[t][col] - cal_reconciled[t][col] for t in range(n_cal)
        ]
        if asymmetric_conformal:
            lower_scores = [max(0.0, -r) for r in rec_resids]
            upper_scores = [max(0.0, r) for r in rec_resids]
            q_lo = _split_conformal_quantile(lower_scores, alpha / 2.0)
            q_hi = _split_conformal_quantile(upper_scores, alpha / 2.0)
        else:
            abs_scores = [abs(r) for r in rec_resids]
            q_sym = _split_conformal_quantile(abs_scores, alpha)
            q_lo = q_sym
            q_hi = q_sym
        q_lower_radii.append(q_lo)
        q_upper_radii.append(q_hi)

    conf_lower: list[list[float]] = []
    conf_upper: list[list[float]] = []
    for t in range(n_test):
        lo_row: list[float] = []
        hi_row: list[float] = []
        for col in range(n_total):
            y_rec = test_reconciled[t][col]
            lo_val = y_rec - q_lower_radii[col]
            hi_val = y_rec + q_upper_radii[col]
            if non_negative:
                lo_val = max(0.0, lo_val)
                hi_val = max(lo_val, hi_val)
            lo_row.append(lo_val)
            hi_row.append(hi_val)
        conf_lower.append(lo_row)
        conf_upper.append(hi_row)

    # Step 4: Gaussian MinT baseline (unconstrained Gaussian intervals)
    conf_level = 1.0 - alpha
    gaussian_res = reconcile_hierarchical_forecasts(
        {
            "summing_matrix": summing_matrix,
            "series_names": series_names,
            "base_forecasts": test_base,
            "residuals": cal_residuals,
            "method": internal_method,
            "non_negative": False,
            "clip_intervals_non_negative": False,
            "confidence_levels": [conf_level],
            "include_matrices": False,
        }
    )
    gauss_intervals_map = gaussian_res["prediction_intervals"]
    assert gauss_intervals_map is not None
    gauss_key = f"{conf_level:g}"
    gauss_lower: list[list[float]] = [
        list(r) for r in gauss_intervals_map[gauss_key]["lower"]
    ]
    gauss_upper: list[list[float]] = [
        list(r) for r in gauss_intervals_map[gauss_key]["upper"]
    ]

    # Step 5: Coherence & non-negativity audits
    base_max_incoh = _compute_max_incoherence(summing_matrix, bottom_indices, test_base)
    rec_max_incoh = _compute_max_incoherence(
        summing_matrix, bottom_indices, test_reconciled
    )

    neg_conf = sum(
        1 for t in range(n_test) for c in range(n_total) if conf_lower[t][c] < 0.0
    )
    neg_gauss = sum(
        1 for t in range(n_test) for c in range(n_total) if gauss_lower[t][c] < 0.0
    )

    # Step 6: Per-series and overall baseline comparison
    per_series_comparison: list[dict[str, Any]] = []
    picp_conf_list: list[float] = []
    picp_gauss_list: list[float] = []
    winkler_conf_list: list[float] = []
    winkler_gauss_list: list[float] = []

    for col, name in enumerate(series_names):
        c_lo_col = [conf_lower[t][col] for t in range(n_test)]
        c_hi_col = [conf_upper[t][col] for t in range(n_test)]
        g_lo_col = [gauss_lower[t][col] for t in range(n_test)]
        g_hi_col = [gauss_upper[t][col] for t in range(n_test)]

        c_width = math.fsum(
            hi - lo for lo, hi in zip(c_lo_col, c_hi_col, strict=True)
        ) / float(n_test)
        g_width = math.fsum(
            hi - lo for lo, hi in zip(g_lo_col, g_hi_col, strict=True)
        ) / float(n_test)
        c_neg_col = sum(1 for v in c_lo_col if v < 0.0)
        g_neg_col = sum(1 for v in g_lo_col if v < 0.0)

        entry: dict[str, Any] = {
            "series_name": name,
            "is_aggregate": name in aggregate_names,
            "conformal_lower_radius": q_lower_radii[col],
            "conformal_upper_radius": q_upper_radii[col],
            "mean_width_conformal": c_width,
            "mean_width_gaussian": g_width,
            "negative_bounds_conformal": c_neg_col,
            "negative_bounds_gaussian": g_neg_col,
            "picp_conformal": None,
            "picp_gaussian": None,
            "ace_conformal": None,
            "ace_gaussian": None,
            "winkler_conformal": None,
            "winkler_gaussian": None,
            "winkler_delta": None,
        }

        if test_actuals is not None:
            a_col = [test_actuals[t][col] for t in range(n_test)]
            cm = compute_interval_metrics(a_col, c_lo_col, c_hi_col, alpha=alpha)
            gm = compute_interval_metrics(a_col, g_lo_col, g_hi_col, alpha=alpha)
            c_picp = float(cm["picp"])
            g_picp = float(gm["picp"])
            c_wink = float(cm["winkler_score"])
            g_wink = float(gm["winkler_score"])
            picp_conf_list.append(c_picp)
            picp_gauss_list.append(g_picp)
            winkler_conf_list.append(c_wink)
            winkler_gauss_list.append(g_wink)
            entry["picp_conformal"] = c_picp
            entry["picp_gaussian"] = g_picp
            entry["ace_conformal"] = float(cm["ace"])
            entry["ace_gaussian"] = float(gm["ace"])
            entry["winkler_conformal"] = c_wink
            entry["winkler_gaussian"] = g_wink
            entry["winkler_delta"] = c_wink - g_wink

        per_series_comparison.append(entry)

    mean_picp_conf: float | None = None
    mean_picp_gauss: float | None = None
    mean_winkler_conf: float | None = None
    mean_winkler_gauss: float | None = None
    winkler_improvement_pct: float | None = None

    if test_actuals is not None:
        mean_picp_conf = math.fsum(picp_conf_list) / float(n_total)
        mean_picp_gauss = math.fsum(picp_gauss_list) / float(n_total)
        mean_winkler_conf = math.fsum(winkler_conf_list) / float(n_total)
        mean_winkler_gauss = math.fsum(winkler_gauss_list) / float(n_total)
        if mean_winkler_gauss > 0.0:
            winkler_improvement_pct = (
                100.0 * (mean_winkler_gauss - mean_winkler_conf) / mean_winkler_gauss
            )
        elif mean_winkler_gauss == 0.0 and mean_winkler_conf == 0.0:
            winkler_improvement_pct = 0.0

    return {
        "method": raw_method,
        "alpha": alpha,
        "nominal_coverage": conf_level,
        "non_negative": non_negative,
        "asymmetric_conformal": asymmetric_conformal,
        "n_calibration": n_cal,
        "n_test": n_test,
        "n_total_series": n_total,
        "series_names": series_names,
        "aggregate_names": aggregate_names,
        "bottom_names": bottom_names,
        "shrinkage_intensity": proj_info["shrinkage_intensity"],
        "reconciled_point_forecasts": test_reconciled,
        "conformal_intervals": {
            "lower": conf_lower,
            "upper": conf_upper,
            "lower_radii": q_lower_radii,
            "upper_radii": q_upper_radii,
        },
        "gaussian_baseline_intervals": {
            "lower": gauss_lower,
            "upper": gauss_upper,
        },
        "coherence": {
            "base_max_incoherence": base_max_incoh,
            "reconciled_max_incoherence": rec_max_incoh,
            "is_coherent": rec_max_incoh <= _COHERENCE_TOL,
        },
        "non_negative_violations_conformal": neg_conf,
        "non_negative_violations_gaussian_baseline": neg_gauss,
        "baseline_delta": {
            "per_series_comparison": per_series_comparison,
            "mean_picp_conformal": mean_picp_conf,
            "mean_picp_gaussian": mean_picp_gauss,
            "mean_winkler_conformal": mean_winkler_conf,
            "mean_winkler_gaussian": mean_winkler_gauss,
            "winkler_improvement_pct": winkler_improvement_pct,
            "negative_bounds_eliminated": neg_gauss - neg_conf,
        },
    }
