"""Probabilistic forecasting uncertainty quantification (UQ) scoring rules.

Pure calculation module (no DB access, no network calls, no side effects).
All public functions are deterministic and use plain Python data structures
(dict in / dict out).

Primary standards and references:
- Gneiting & Raftery (2007), "Strictly Proper Scoring Rules, Prediction, and
  Estimation", Journal of the American Statistical Association, 102(477):359-378.
- GEFCom2014 / IEC probabilistic energy forecasting evaluation protocols:
  Pinball Loss, CRPS (quantile-grid integration & closed-form Gaussian),
  PICP, ACE, Winkler / Interval Score, PINAW, quantile-crossing diagnostics,
  PIT histogram calibration diagnostics, and baseline-delta skill scores.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

# Default parameters
_DEFAULT_ALPHA: float = 0.10
_DEFAULT_PIT_BINS: int = 10
_QUANTILE_MATCH_TOL: float = 1e-9

# PIT calibration diagnostic thresholds (relative to Uniform(0, 1): mean=0.5, var=1/12)
_UNIFORM_MEAN: float = 0.5
_UNIFORM_VARIANCE: float = 1.0 / 12.0
_PIT_BIAS_THRESHOLD: float = 0.08
_PIT_UNDER_DISPERSION_RATIO: float = 1.25
_PIT_OVER_DISPERSION_RATIO: float = 0.75

_SQRT_2: float = math.sqrt(2.0)
_SQRT_PI: float = math.sqrt(math.pi)
_SQRT_2PI: float = math.sqrt(2.0 * math.pi)


# ---------------------------------------------------------------------------
# Internal validation & numerical helpers
# ---------------------------------------------------------------------------


def _as_finite_float(value: object) -> float | None:
    """Convert value to a finite float, or return None if non-finite / invalid."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        out = float(value)
    elif isinstance(value, str):
        try:
            out = float(value)
        except ValueError:
            return None
    else:
        return None
    return out if math.isfinite(out) else None


def _validate_alpha(alpha: float) -> float:
    """Validate miscoverage level alpha strictly in (0, 1)."""
    parsed = _as_finite_float(alpha)
    if parsed is None or not (0.0 < parsed < 1.0):
        raise ValueError(f"alpha must be finite and strictly in (0, 1), got {alpha!r}")
    return parsed


def _parse_quantile_level(raw_key: float | str) -> float:
    """Parse and validate a quantile level q strictly in (0, 1)."""
    parsed = _as_finite_float(raw_key)
    if parsed is None or not (0.0 < parsed < 1.0):
        raise ValueError(
            f"Quantile level q must be finite and strictly in (0, 1), got {raw_key!r}"
        )
    return parsed


def _normalize_quantile_forecasts(
    quantile_forecasts: Mapping[float | str, Sequence[float]],
    expected_length: int | None = None,
) -> list[tuple[float, list[float]]]:
    """Validate, parse, and sort quantile forecast series by ascending quantile level."""
    parsed_items: list[tuple[float, list[float]]] = []
    seen_levels: set[float] = set()
    inferred_length = expected_length

    for raw_q, series in quantile_forecasts.items():
        q = _parse_quantile_level(raw_q)
        if q in seen_levels:
            raise ValueError(f"Duplicate quantile level: {q}")
        seen_levels.add(q)

        values = list(series)
        if inferred_length is None:
            inferred_length = len(values)
        elif len(values) != inferred_length:
            raise ValueError(
                f"Length mismatch for quantile {q}: expected {inferred_length}, "
                f"got {len(values)}"
            )
        parsed_items.append((q, values))

    parsed_items.sort(key=lambda item: item[0])
    return parsed_items


def _pinball_loss_scalar(actual: float, forecast: float, q: float) -> float:
    """Compute Pinball Loss L_q(y, y_hat) = max(q*(y - y_hat), (1-q)*(y_hat - y))."""
    diff = actual - forecast
    if diff >= 0.0:
        return q * diff
    return (1.0 - q) * (-diff)


def _filter_joint_quantile_rows(
    actuals: Sequence[float],
    sorted_quantiles: list[tuple[float, list[float]]],
) -> tuple[list[float], list[list[float]], int]:
    """Keep only timesteps where actual and all quantile forecasts are finite.

    Returns:
        (valid_actuals, valid_quantile_rows, dropped_non_finite)
        where valid_quantile_rows[i][k] is the forecast for sorted_quantiles[k]
        at valid sample i.
    """
    valid_actuals: list[float] = []
    valid_rows: list[list[float]] = []
    dropped = 0

    for idx, raw_y in enumerate(actuals):
        y = _as_finite_float(raw_y)
        if y is None:
            dropped += 1
            continue

        row: list[float] = []
        row_valid = True
        for _, series in sorted_quantiles:
            f_val = _as_finite_float(series[idx])
            if f_val is None:
                row_valid = False
                break
            row.append(f_val)

        if not row_valid:
            dropped += 1
            continue

        valid_actuals.append(y)
        valid_rows.append(row)

    return valid_actuals, valid_rows, dropped


def _compute_pit_value(
    actual: float,
    quantiles: list[float],
    forecast_values: list[float],
) -> float:
    """Estimate empirical PIT u = F_hat(y) in [0, 1] from a sorted quantile grid.

    Uses monotone rearrangement on forecast values if crossings exist, midpoint
    placement in the outer tails [0, q_1) and (q_K, 1], and linear interpolation
    between interior quantiles.
    """
    sorted_vals = sorted(forecast_values)
    k_count = len(quantiles)

    if actual < sorted_vals[0]:
        return 0.5 * quantiles[0]
    if actual > sorted_vals[-1]:
        return 0.5 * (quantiles[-1] + 1.0)

    # Check exact match(es) — handles flat / degenerate quantile plateaus cleanly
    first_eq: int | None = None
    last_eq: int | None = None
    for idx, val in enumerate(sorted_vals):
        if val == actual:
            if first_eq is None:
                first_eq = idx
            last_eq = idx
    if first_eq is not None and last_eq is not None:
        return 0.5 * (quantiles[first_eq] + quantiles[last_eq])

    # Interior strictly bracketed interval: sorted_vals[idx] < actual < sorted_vals[idx + 1]
    for idx in range(k_count - 1):
        lo_val = sorted_vals[idx]
        hi_val = sorted_vals[idx + 1]
        if lo_val < actual < hi_val:
            fraction = (actual - lo_val) / (hi_val - lo_val)
            return quantiles[idx] + fraction * (quantiles[idx + 1] - quantiles[idx])

    return 0.5


def _extract_metric(
    evaluation: Mapping[str, Any],
    top_key: str,
    nested_section: str,
    nested_key: str,
) -> float | None:
    """Read a finite metric from either a flat dict or an evaluate_probabilistic_forecast dict."""
    if top_key in evaluation and evaluation[top_key] is not None:
        return _as_finite_float(evaluation[top_key])
    section = evaluation.get(nested_section)
    if isinstance(section, Mapping):
        return _as_finite_float(section.get(nested_key))
    return None


def _skill_score(candidate: float | None, baseline: float | None) -> float | None:
    """Compute skill score 1 - candidate / baseline with safe zero-baseline handling."""
    if candidate is None or baseline is None:
        return None
    if baseline == 0.0:
        return 0.0 if candidate == 0.0 else None
    return (baseline - candidate) / baseline


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def compute_pinball_loss(
    actuals: Sequence[float],
    quantile_forecasts: Mapping[float | str, Sequence[float]],
) -> dict[str, Any]:
    """Compute per-quantile and mean Pinball (Quantile) Loss.

    Formula for quantile q in (0, 1):
        L_q(y, y_hat) = max(q * (y - y_hat), (1 - q) * (y_hat - y))

    Args:
        actuals: Observed target values (in forecast units, e.g. kW or kWh).
        quantile_forecasts: Mapping from quantile level q in (0, 1) to forecast
            sequence of the same length as actuals.

    Returns:
        Dict with keys:
          - per_quantile (dict[float, float]): mean Pinball Loss per quantile.
          - mean_pinball_loss (float | None): average across quantiles.
          - quantiles (list[float]): sorted quantile levels evaluated.
          - n_samples (int): number of valid finite timesteps evaluated.
          - dropped_non_finite (int): timesteps excluded due to NaN/Inf.
    """
    sorted_quantiles = _normalize_quantile_forecasts(
        quantile_forecasts, expected_length=len(actuals)
    )
    quantile_levels = [q for q, _ in sorted_quantiles]

    if not actuals or not sorted_quantiles:
        return {
            "per_quantile": {},
            "mean_pinball_loss": None,
            "quantiles": quantile_levels,
            "n_samples": 0,
            "dropped_non_finite": 0,
        }

    valid_actuals, valid_rows, dropped = _filter_joint_quantile_rows(
        actuals, sorted_quantiles
    )
    n_samples = len(valid_actuals)
    if n_samples == 0:
        return {
            "per_quantile": {},
            "mean_pinball_loss": None,
            "quantiles": quantile_levels,
            "n_samples": 0,
            "dropped_non_finite": dropped,
        }

    per_quantile: dict[float, float] = {}
    for k_idx, q in enumerate(quantile_levels):
        total = 0.0
        for s_idx, y in enumerate(valid_actuals):
            total += _pinball_loss_scalar(y, valid_rows[s_idx][k_idx], q)
        per_quantile[q] = total / n_samples

    mean_loss = sum(per_quantile.values()) / len(per_quantile)
    return {
        "per_quantile": per_quantile,
        "mean_pinball_loss": mean_loss,
        "quantiles": quantile_levels,
        "n_samples": n_samples,
        "dropped_non_finite": dropped,
    }


def compute_crps_from_quantiles(
    actuals: Sequence[float],
    quantile_forecasts: Mapping[float | str, Sequence[float]],
) -> dict[str, Any]:
    """Compute Continuous Ranked Probability Score (CRPS) via pinball integration.

    Integrates CRPS(F, y) = 2 * integral_0^1 L_q(y, F^-1(q)) dq via the
    trapezoidal rule across sorted quantiles with exact piecewise-constant tail
    boundary limits L_0 = max(y_hat_{q_1} - y, 0) and L_1 = max(y - y_hat_{q_K}, 0).
    This guarantees that CRPS reduces exactly to MAE for degenerate point
    forecasts where all quantiles coincide.

    Args:
        actuals: Observed target values (in forecast units, e.g. kW or kWh).
        quantile_forecasts: Mapping from quantile level q in (0, 1) to forecast
            sequence of the same length as actuals.

    Returns:
        Dict with keys:
          - crps (float | None): mean CRPS across valid timesteps (lower is better).
          - quantiles (list[float]): sorted quantile levels integrated.
          - n_samples (int): number of valid finite timesteps evaluated.
          - dropped_non_finite (int): timesteps excluded due to NaN/Inf.
    """
    sorted_quantiles = _normalize_quantile_forecasts(
        quantile_forecasts, expected_length=len(actuals)
    )
    quantile_levels = [q for q, _ in sorted_quantiles]

    if not actuals or not sorted_quantiles:
        return {
            "crps": None,
            "quantiles": quantile_levels,
            "n_samples": 0,
            "dropped_non_finite": 0,
        }

    valid_actuals, valid_rows, dropped = _filter_joint_quantile_rows(
        actuals, sorted_quantiles
    )
    n_samples = len(valid_actuals)
    if n_samples == 0:
        return {
            "crps": None,
            "quantiles": quantile_levels,
            "n_samples": 0,
            "dropped_non_finite": dropped,
        }

    grid_q = [0.0, *quantile_levels, 1.0]
    total_crps = 0.0

    for s_idx, y in enumerate(valid_actuals):
        row = valid_rows[s_idx]
        l_zero = max(row[0] - y, 0.0)
        l_one = max(y - row[-1], 0.0)
        losses = [
            l_zero,
            *(
                _pinball_loss_scalar(y, row[k_idx], q)
                for k_idx, q in enumerate(quantile_levels)
            ),
            l_one,
        ]
        integral = 0.0
        for idx in range(len(grid_q) - 1):
            dq = grid_q[idx + 1] - grid_q[idx]
            integral += 0.5 * (losses[idx] + losses[idx + 1]) * dq
        total_crps += 2.0 * integral

    return {
        "crps": total_crps / n_samples,
        "quantiles": quantile_levels,
        "n_samples": n_samples,
        "dropped_non_finite": dropped,
    }


def compute_crps_gaussian(
    actuals: Sequence[float],
    mean: Sequence[float],
    std: Sequence[float],
) -> dict[str, Any]:
    """Compute exact closed-form CRPS for Gaussian predictive distributions.

    Formula (Gneiting et al. 2005; Gneiting & Raftery 2007):
        CRPS(N(mu, sigma^2), y) = sigma * [z * (2 * Phi(z) - 1) + 2 * phi(z) - 1 / sqrt(pi)]
    where z = (y - mu) / sigma, collapsing to |y - mu| when sigma == 0.

    Args:
        actuals: Observed target values (in forecast units, e.g. kW or kWh).
        mean: Predictive means mu_t (same length as actuals).
        std: Predictive standard deviations sigma_t >= 0 (same length as actuals).

    Returns:
        Dict with keys:
          - crps (float | None): mean closed-form Gaussian CRPS.
          - n_samples (int): number of valid finite triplets evaluated.
          - dropped_non_finite (int): triplets excluded due to NaN/Inf.
    """
    n_total = len(actuals)
    if len(mean) != n_total or len(std) != n_total:
        raise ValueError(
            f"Length mismatch: actuals={n_total}, mean={len(mean)}, std={len(std)}"
        )

    if n_total == 0:
        return {"crps": None, "n_samples": 0, "dropped_non_finite": 0}

    total_crps = 0.0
    n_valid = 0
    dropped = 0

    for raw_y, raw_mu, raw_sigma in zip(actuals, mean, std, strict=True):
        y = _as_finite_float(raw_y)
        mu = _as_finite_float(raw_mu)
        sigma = _as_finite_float(raw_sigma)
        if y is None or mu is None or sigma is None:
            dropped += 1
            continue
        if sigma < 0.0:
            raise ValueError(f"std must be non-negative, got {sigma}")

        if sigma == 0.0:
            crps_i = abs(y - mu)
        else:
            z = (y - mu) / sigma
            cdf = 0.5 * (1.0 + math.erf(z / _SQRT_2))
            pdf = math.exp(-0.5 * z * z) / _SQRT_2PI
            crps_i = sigma * (z * (2.0 * cdf - 1.0) + 2.0 * pdf - 1.0 / _SQRT_PI)

        total_crps += crps_i
        n_valid += 1

    return {
        "crps": (total_crps / n_valid) if n_valid > 0 else None,
        "n_samples": n_valid,
        "dropped_non_finite": dropped,
    }


def compute_interval_metrics(
    actuals: Sequence[float],
    lower: Sequence[float],
    upper: Sequence[float],
    alpha: float = _DEFAULT_ALPHA,
) -> dict[str, Any]:
    """Compute prediction interval calibration, sharpness, and Winkler score.

    Metrics for central (1 - alpha) prediction intervals [L_t, U_t]:
    - PICP: Prediction Interval Coverage Probability
    - nominal_coverage: 1 - alpha
    - ACE: Average Coverage Error = PICP - (1 - alpha)
    - Winkler / Interval Score (Gneiting & Raftery 2007, Eq. 43):
        (U - L) + (2 / alpha) * max(L - y, 0) + (2 / alpha) * max(y - U, 0)
    - mean_width: mean(U - L)
    - PINAW: mean_width / (max(y) - min(y)), or None if target range is zero.

    Args:
        actuals: Observed target values (in forecast units, e.g. kW or kWh).
        lower: Lower prediction interval bounds L_t (same length as actuals).
        upper: Upper prediction interval bounds U_t (same length as actuals).
        alpha: Miscoverage rate strictly in (0, 1); default 0.10 (90% PI).

    Returns:
        Dict with picp, nominal_coverage, ace, winkler_score, pinaw, mean_width,
        alpha, inverted_interval_count, n_samples, and dropped_non_finite.
    """
    validated_alpha = _validate_alpha(alpha)
    nominal_coverage = 1.0 - validated_alpha

    n_total = len(actuals)
    if len(lower) != n_total or len(upper) != n_total:
        raise ValueError(
            f"Length mismatch: actuals={n_total}, lower={len(lower)}, "
            f"upper={len(upper)}"
        )

    if n_total == 0:
        return {
            "picp": None,
            "nominal_coverage": nominal_coverage,
            "ace": None,
            "winkler_score": None,
            "pinaw": None,
            "mean_width": None,
            "alpha": validated_alpha,
            "inverted_interval_count": 0,
            "n_samples": 0,
            "dropped_non_finite": 0,
        }

    penalty_factor = 2.0 / validated_alpha
    covered_count = 0
    inverted_count = 0
    total_width = 0.0
    total_winkler = 0.0
    valid_actuals: list[float] = []
    dropped = 0

    for raw_y, raw_lo, raw_hi in zip(actuals, lower, upper, strict=True):
        y = _as_finite_float(raw_y)
        lo = _as_finite_float(raw_lo)
        hi = _as_finite_float(raw_hi)
        if y is None or lo is None or hi is None:
            dropped += 1
            continue

        valid_actuals.append(y)
        if lo > hi:
            inverted_count += 1
        if lo <= y <= hi:
            covered_count += 1

        width = hi - lo
        miss_below = max(lo - y, 0.0)
        miss_above = max(y - hi, 0.0)
        total_width += width
        total_winkler += (
            width + penalty_factor * miss_below + penalty_factor * miss_above
        )

    n_valid = len(valid_actuals)
    if n_valid == 0:
        return {
            "picp": None,
            "nominal_coverage": nominal_coverage,
            "ace": None,
            "winkler_score": None,
            "pinaw": None,
            "mean_width": None,
            "alpha": validated_alpha,
            "inverted_interval_count": 0,
            "n_samples": 0,
            "dropped_non_finite": dropped,
        }

    picp = covered_count / n_valid
    ace = picp - nominal_coverage
    mean_width = total_width / n_valid
    winkler_score = total_winkler / n_valid
    target_range = max(valid_actuals) - min(valid_actuals)
    pinaw = (mean_width / target_range) if target_range > 0.0 else None

    return {
        "picp": picp,
        "nominal_coverage": nominal_coverage,
        "ace": ace,
        "winkler_score": winkler_score,
        "pinaw": pinaw,
        "mean_width": mean_width,
        "alpha": validated_alpha,
        "inverted_interval_count": inverted_count,
        "n_samples": n_valid,
        "dropped_non_finite": dropped,
    }


def detect_quantile_crossings(
    quantile_forecasts: Mapping[float | str, Sequence[float]],
) -> dict[str, Any]:
    """Detect monotonicity violations where forecast[q_low] > forecast[q_high].

    Args:
        quantile_forecasts: Mapping from quantile level q in (0, 1) to forecast
            sequence (all sequences must share the same length).

    Returns:
        Dict with keys:
          - crossing_count (int): total (timestep, q_low, q_high) violations.
          - crossing_rate (float): fraction of valid timesteps with >= 1 crossing.
          - violating_steps (list[int]): sorted timestep indices with crossings.
          - max_crossing_magnitude (float): largest q_low - q_high inversion.
          - has_crossings (bool): True if any crossing was detected.
          - n_samples (int): number of finite timesteps inspected.
          - dropped_non_finite (int): timesteps skipped due to NaN/Inf.
    """
    sorted_quantiles = _normalize_quantile_forecasts(quantile_forecasts)
    if not sorted_quantiles:
        return {
            "crossing_count": 0,
            "crossing_rate": 0.0,
            "violating_steps": [],
            "max_crossing_magnitude": 0.0,
            "has_crossings": False,
            "n_samples": 0,
            "dropped_non_finite": 0,
        }

    n_total = len(sorted_quantiles[0][1])
    k_count = len(sorted_quantiles)
    crossing_count = 0
    violating_steps: list[int] = []
    max_magnitude = 0.0
    n_valid = 0
    dropped = 0

    for step in range(n_total):
        row: list[float] = []
        row_valid = True
        for _, series in sorted_quantiles:
            val = _as_finite_float(series[step])
            if val is None:
                row_valid = False
                break
            row.append(val)

        if not row_valid:
            dropped += 1
            continue

        n_valid += 1
        step_violated = False
        for i in range(k_count):
            for j in range(i + 1, k_count):
                if row[i] > row[j]:
                    crossing_count += 1
                    step_violated = True
                    magnitude = row[i] - row[j]
                    if magnitude > max_magnitude:
                        max_magnitude = magnitude

        if step_violated:
            violating_steps.append(step)

    crossing_rate = (len(violating_steps) / n_valid) if n_valid > 0 else 0.0
    return {
        "crossing_count": crossing_count,
        "crossing_rate": crossing_rate,
        "violating_steps": violating_steps,
        "max_crossing_magnitude": max_magnitude,
        "has_crossings": crossing_count > 0,
        "n_samples": n_valid,
        "dropped_non_finite": dropped,
    }


def compute_pit_histogram(
    actuals: Sequence[float],
    quantile_forecasts: Mapping[float | str, Sequence[float]],
    n_bins: int = _DEFAULT_PIT_BINS,
) -> dict[str, Any]:
    """Compute empirical PIT histogram and calibration diagnosis.

    A calibrated probabilistic forecast yields Probability Integral Transform
    values u_t = F_hat_t(y_t) ~ Uniform(0, 1) with mean 0.5 and variance 1/12.
    Systematic departures diagnose:
    - biased_low: forecast under-predicts actuals (mean PIT > 0.58).
    - biased_high: forecast over-predicts actuals (mean PIT < 0.42).
    - under_dispersed: U-shaped PIT (forecast too narrow / over-confident).
    - over_dispersed: hump-shaped PIT (forecast too wide / under-confident).
    - well_calibrated: approximately uniform PIT.

    Args:
        actuals: Observed target values (in forecast units, e.g. kW or kWh).
        quantile_forecasts: Mapping from quantile level q in (0, 1) to forecast
            sequence of the same length as actuals.
        n_bins: Number of equal-width histogram bins on [0, 1] (default 10).

    Returns:
        Dict with bin_edges, counts, proportions, mean_pit, pit_variance,
        chi_square_stat, diagnosis, n_bins, n_samples, and dropped_non_finite.
    """
    if isinstance(n_bins, bool) or not isinstance(n_bins, int) or n_bins < 1:
        raise ValueError(f"n_bins must be an integer >= 1, got {n_bins!r}")

    sorted_quantiles = _normalize_quantile_forecasts(
        quantile_forecasts, expected_length=len(actuals)
    )
    quantile_levels = [q for q, _ in sorted_quantiles]
    bin_edges = [idx / n_bins for idx in range(n_bins + 1)]
    empty_counts = [0] * n_bins
    empty_proportions = [0.0] * n_bins

    if not actuals or not sorted_quantiles:
        return {
            "bin_edges": bin_edges,
            "counts": empty_counts,
            "proportions": empty_proportions,
            "mean_pit": None,
            "pit_variance": None,
            "chi_square_stat": None,
            "diagnosis": "insufficient_data",
            "n_bins": n_bins,
            "n_samples": 0,
            "dropped_non_finite": 0,
        }

    valid_actuals, valid_rows, dropped = _filter_joint_quantile_rows(
        actuals, sorted_quantiles
    )
    n_samples = len(valid_actuals)
    if n_samples == 0:
        return {
            "bin_edges": bin_edges,
            "counts": empty_counts,
            "proportions": empty_proportions,
            "mean_pit": None,
            "pit_variance": None,
            "chi_square_stat": None,
            "diagnosis": "insufficient_data",
            "n_bins": n_bins,
            "n_samples": 0,
            "dropped_non_finite": dropped,
        }

    counts = [0] * n_bins
    pit_values: list[float] = []
    for s_idx, y in enumerate(valid_actuals):
        u = _compute_pit_value(y, quantile_levels, valid_rows[s_idx])
        pit_values.append(u)
        bin_idx = min(max(int(u * n_bins), 0), n_bins - 1)
        counts[bin_idx] += 1

    proportions = [c / n_samples for c in counts]
    mean_pit = sum(pit_values) / n_samples
    pit_variance = sum((u - mean_pit) ** 2 for u in pit_values) / n_samples

    expected_count = n_samples / n_bins
    chi_square_stat = sum((c - expected_count) ** 2 / expected_count for c in counts)

    mean_shift = mean_pit - _UNIFORM_MEAN
    dispersion_ratio = pit_variance / _UNIFORM_VARIANCE

    if mean_shift > _PIT_BIAS_THRESHOLD:
        diagnosis = "biased_low"
    elif mean_shift < -_PIT_BIAS_THRESHOLD:
        diagnosis = "biased_high"
    elif dispersion_ratio > _PIT_UNDER_DISPERSION_RATIO:
        diagnosis = "under_dispersed"
    elif dispersion_ratio < _PIT_OVER_DISPERSION_RATIO:
        diagnosis = "over_dispersed"
    else:
        diagnosis = "well_calibrated"

    return {
        "bin_edges": bin_edges,
        "counts": counts,
        "proportions": proportions,
        "mean_pit": mean_pit,
        "pit_variance": pit_variance,
        "chi_square_stat": chi_square_stat,
        "diagnosis": diagnosis,
        "n_bins": n_bins,
        "n_samples": n_samples,
        "dropped_non_finite": dropped,
    }


def evaluate_probabilistic_forecast(payload: dict[str, Any]) -> dict[str, Any]:
    """Unified dict-in / dict-out entrypoint for probabilistic UQ evaluation.

    Args:
        payload: Input dictionary supporting:
          - actuals (Sequence[float]): observed target values.
          - quantile_forecasts (Mapping[float | str, Sequence[float]], optional):
            quantile forecasts keyed by q in (0, 1).
          - lower (Sequence[float], optional): lower interval bound.
          - upper (Sequence[float], optional): upper interval bound.
          - alpha (float, optional): interval miscoverage rate in (0, 1),
            default 0.10. When lower/upper are omitted but quantile_forecasts
            contains alpha/2 and 1 - alpha/2, interval metrics are derived
            automatically.
          - mean (Sequence[float], optional): Gaussian predictive means.
          - std (Sequence[float], optional): Gaussian predictive std devs.
          - n_bins (int, optional): PIT histogram bins, default 10.
          - model_name (str, optional): optional model label for reporting.

    Returns:
        Dict with model_name, n_samples, crps, pinball_loss, crps_quantiles,
        crps_gaussian, interval_metrics, quantile_crossings, and pit_histogram.
    """
    actuals_raw = payload.get("actuals")
    actuals: Sequence[float] = [] if actuals_raw is None else actuals_raw
    quantile_forecasts: Mapping[float | str, Sequence[float]] | None = payload.get(
        "quantile_forecasts"
    )
    lower: Sequence[float] | None = payload.get("lower")
    upper: Sequence[float] | None = payload.get("upper")
    alpha_raw = payload.get("alpha", _DEFAULT_ALPHA)
    alpha = _validate_alpha(alpha_raw)
    mean: Sequence[float] | None = payload.get("mean")
    std: Sequence[float] | None = payload.get("std")
    n_bins: int = payload.get("n_bins", _DEFAULT_PIT_BINS)
    model_name: str | None = payload.get("model_name")

    if (lower is None) != (upper is None):
        raise ValueError("Both 'lower' and 'upper' must be provided together")
    if (mean is None) != (std is None):
        raise ValueError("Both 'mean' and 'std' must be provided together")

    pinball_res: dict[str, Any] | None = None
    crps_q_res: dict[str, Any] | None = None
    crossings_res: dict[str, Any] | None = None
    pit_res: dict[str, Any] | None = None

    if quantile_forecasts is not None:
        pinball_res = compute_pinball_loss(actuals, quantile_forecasts)
        crps_q_res = compute_crps_from_quantiles(actuals, quantile_forecasts)
        crossings_res = detect_quantile_crossings(quantile_forecasts)
        pit_res = compute_pit_histogram(actuals, quantile_forecasts, n_bins=n_bins)

        if lower is None and upper is None:
            sorted_quantiles = _normalize_quantile_forecasts(
                quantile_forecasts, expected_length=len(actuals)
            )
            lo_q = alpha / 2.0
            hi_q = 1.0 - alpha / 2.0
            matched_lo: list[float] | None = None
            matched_hi: list[float] | None = None
            for q, series in sorted_quantiles:
                if abs(q - lo_q) <= _QUANTILE_MATCH_TOL:
                    matched_lo = series
                if abs(q - hi_q) <= _QUANTILE_MATCH_TOL:
                    matched_hi = series
            if matched_lo is not None and matched_hi is not None:
                lower = matched_lo
                upper = matched_hi

    crps_g_res: dict[str, Any] | None = None
    if mean is not None and std is not None:
        crps_g_res = compute_crps_gaussian(actuals, mean, std)

    interval_res: dict[str, Any] | None = None
    if lower is not None and upper is not None:
        interval_res = compute_interval_metrics(actuals, lower, upper, alpha=alpha)

    primary_crps: float | None = None
    if crps_q_res is not None and crps_q_res["crps"] is not None:
        primary_crps = crps_q_res["crps"]
    elif crps_g_res is not None and crps_g_res["crps"] is not None:
        primary_crps = crps_g_res["crps"]

    sample_counts = [
        res["n_samples"]
        for res in (crps_q_res, crps_g_res, interval_res)
        if res is not None
    ]
    n_samples = max(sample_counts) if sample_counts else 0

    return {
        "model_name": model_name,
        "n_samples": n_samples,
        "crps": primary_crps,
        "pinball_loss": pinball_res,
        "crps_quantiles": crps_q_res,
        "crps_gaussian": crps_g_res,
        "interval_metrics": interval_res,
        "quantile_crossings": crossings_res,
        "pit_histogram": pit_res,
    }


def compare_uq_against_baseline(
    candidate_eval: dict[str, Any],
    baseline_eval: dict[str, Any],
) -> dict[str, Any]:
    """Compare candidate UQ evaluation against a named baseline (PRODUCT.md Principle 1).

    Conventions (lower is better for CRPS, Winkler score, and |ACE|):
    - crps_delta = candidate_crps - baseline_crps (< 0 means candidate improved).
    - crps_skill_score = (baseline_crps - candidate_crps) / baseline_crps (> 0 better).
    - winkler_delta = candidate_winkler - baseline_winkler (< 0 better).
    - winkler_skill_score = (baseline_winkler - candidate_winkler) / baseline_winkler.
    - coverage_error_delta = |candidate_ace| - |baseline_ace| (< 0 closer to nominal).
    - improved: True when the primary proper score strictly improves over baseline.

    Args:
        candidate_eval: Output of evaluate_probabilistic_forecast() (or flat metric dict).
        baseline_eval: Output of evaluate_probabilistic_forecast() (or flat metric dict).

    Returns:
        Dict with candidate_name, baseline_name, crps_delta, crps_skill_score,
        winkler_delta, winkler_skill_score, coverage_error_delta, and improved.
    """
    cand_crps = _extract_metric(candidate_eval, "crps", "crps_quantiles", "crps")
    if cand_crps is None:
        cand_crps = _extract_metric(candidate_eval, "crps", "crps_gaussian", "crps")

    base_crps = _extract_metric(baseline_eval, "crps", "crps_quantiles", "crps")
    if base_crps is None:
        base_crps = _extract_metric(baseline_eval, "crps", "crps_gaussian", "crps")

    cand_winkler = _extract_metric(
        candidate_eval, "winkler_score", "interval_metrics", "winkler_score"
    )
    base_winkler = _extract_metric(
        baseline_eval, "winkler_score", "interval_metrics", "winkler_score"
    )

    cand_ace = _extract_metric(candidate_eval, "ace", "interval_metrics", "ace")
    base_ace = _extract_metric(baseline_eval, "ace", "interval_metrics", "ace")

    crps_delta = (
        (cand_crps - base_crps)
        if cand_crps is not None and base_crps is not None
        else None
    )
    crps_skill = _skill_score(cand_crps, base_crps)

    winkler_delta = (
        (cand_winkler - base_winkler)
        if cand_winkler is not None and base_winkler is not None
        else None
    )
    winkler_skill = _skill_score(cand_winkler, base_winkler)

    coverage_error_delta = (
        (abs(cand_ace) - abs(base_ace))
        if cand_ace is not None and base_ace is not None
        else None
    )

    if crps_delta is not None:
        if crps_delta != 0.0:
            improved = crps_delta < 0.0
        elif winkler_delta is not None:
            improved = winkler_delta < 0.0
        else:
            improved = False
    elif winkler_delta is not None:
        improved = winkler_delta < 0.0
    elif coverage_error_delta is not None:
        improved = coverage_error_delta < 0.0
    else:
        improved = False

    return {
        "candidate_name": candidate_eval.get("model_name"),
        "baseline_name": baseline_eval.get("model_name"),
        "crps_delta": crps_delta,
        "crps_skill_score": crps_skill,
        "winkler_delta": winkler_delta,
        "winkler_skill_score": winkler_skill,
        "coverage_error_delta": coverage_error_delta,
        "improved": improved,
    }
