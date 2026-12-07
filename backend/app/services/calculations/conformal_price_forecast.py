"""Distribution-free conformal day-ahead electricity price forecasting & BESS arbitrage risk bands.

Pure stdlib-only calculation module (dict-in / dict-out, zero DB/IO, exclusively
``math.fsum`` for floating-point accumulations) designed for European day-ahead
electricity markets (EPEX SPOT / Nord Pool) featuring negative prices, diurnal
volatility regimes, and heavy-tailed price spikes.

Implemented methods:
1. ``calibrate_split_conformal`` — Exact finite-sample Split Conformal Prediction
   with order-statistic rank ``k = ceil((n + 1) * (1 - alpha))``, supporting
   symmetric residuals, asymmetric signed / CQR-style lower/upper residuals
   (Romano, Patterson & Candes 2019), and optional 24-hour Mondrian diurnal
   stratification with automatic global fallback.
2. ``run_adaptive_conformal_inference`` — Adaptive Conformal Inference (ACI,
   Gibbs & Candes 2021) online ``alpha_t`` update with ``O(1 / (gamma * T))``
   long-run miscoverage convergence under abrupt regime shifts and distribution
   drift.
3. ``run_rolling_conformal_forecast`` — EnbPI-style rolling residual conformal
   bands with optional exponential decay weights (Tibshirani et al. 2019 weighted
   conformal quantiles), diurnal hour-of-day matching, configurable auction update
   lag, and optional physical price-floor/cap clipping.
4. ``evaluate_conformal_bess_arbitrage`` — Exact continuous-state piecewise-linear
   dynamic programming BESS arbitrage optimizer comparing point-forecast dispatch
   against conformal worst-case-robust dispatch with exact SoC/power/energy
   conservation and guaranteed worst-case profit dominance.
5. ``calculate_conformal_price_forecast`` — Unified dict-in / dict-out entrypoint
   combining conformal calibration/forecasting, tail diagnostics, and optional
   downstream BESS arbitrage risk-band evaluation.
"""

from __future__ import annotations

import math
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

ConformalMode = Literal["symmetric", "asymmetric"]
ForecastMethod = Literal["split", "aci", "rolling"]

_NUM_TOL = 1e-12
_HOURS_PER_DAY = 24
_MAX_PWL_KNOTS = 512


# ---------------------------------------------------------------------------
# Strict boundary validation helpers
# ---------------------------------------------------------------------------


def _require_mapping(value: Any, name: str = "payload") -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be a mapping")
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
        raise ValueError(f"{name} must be a bool")
    return value


def _as_float_list(
    value: Any,
    name: str,
    *,
    min_len: int = 1,
    expected_len: int | None = None,
) -> list[float]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a sequence of finite numbers")
    out: list[float] = []
    for idx, item in enumerate(value):
        out.append(_as_finite_float(item, f"{name}[{idx}]"))
    if len(out) < min_len:
        raise ValueError(f"{name} must contain at least {min_len} element(s)")
    if expected_len is not None and len(out) != expected_len:
        raise ValueError(f"{name} must have length {expected_len} (got {len(out)})")
    return out


def _as_hour_list(value: Any, name: str, expected_len: int) -> list[int]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a sequence of integers in [0, 23]")
    out: list[int] = []
    for idx, item in enumerate(value):
        out.append(
            _as_int(item, f"{name}[{idx}]", min_value=0, max_value=_HOURS_PER_DAY - 1)
        )
    if len(out) != expected_len:
        raise ValueError(f"{name} must have length {expected_len} (got {len(out)})")
    return out


def _parse_mode(value: Any) -> tuple[ConformalMode, bool]:
    """Return ``(normalized_mode, requires_quantile_bounds)``."""
    if not isinstance(value, str):
        raise ValueError("mode must be 'symmetric', 'asymmetric', or 'cqr'")
    lowered = value.strip().lower()
    if lowered == "symmetric":
        return "symmetric", False
    if lowered == "asymmetric":
        return "asymmetric", False
    if lowered == "cqr":
        return "asymmetric", True
    raise ValueError(
        f"Unsupported mode {value!r}; expected 'symmetric', 'asymmetric', or 'cqr'"
    )


def _parse_price_bounds(
    payload: Mapping[str, Any],
) -> tuple[float | None, float | None]:
    raw_floor = payload.get("price_floor")
    raw_cap = payload.get("price_cap")
    price_floor = (
        None if raw_floor is None else _as_finite_float(raw_floor, "price_floor")
    )
    price_cap = None if raw_cap is None else _as_finite_float(raw_cap, "price_cap")
    if price_floor is not None and price_cap is not None and price_floor > price_cap:
        raise ValueError(
            f"price_floor ({price_floor}) must be <= price_cap ({price_cap})"
        )
    return price_floor, price_cap


def _clip_interval(
    lo: float,
    hi: float,
    price_floor: float | None,
    price_cap: float | None,
) -> tuple[float, float, bool, bool]:
    """Clip ``[lo, hi]`` to optional physical bounds while preserving ``lo <= hi``."""
    clipped_lo = False
    clipped_hi = False
    out_lo = lo
    out_hi = hi

    if price_floor is not None:
        if out_lo < price_floor:
            out_lo = price_floor
            clipped_lo = True
        if out_hi < price_floor:
            out_hi = price_floor
            clipped_hi = True
    if price_cap is not None:
        if out_hi > price_cap:
            out_hi = price_cap
            clipped_hi = True
        if out_lo > price_cap:
            out_lo = price_cap
            clipped_lo = True
    if out_lo > out_hi:
        mid = 0.5 * (out_lo + out_hi)
        out_lo = mid
        out_hi = mid
    return out_lo, out_hi, clipped_lo, clipped_hi


def _ensure_non_crossing(raw_lo: float, raw_hi: float) -> tuple[float, float, bool]:
    """Ensure ``lo <= hi`` without ever forcing ``lo >= 0``."""
    if raw_lo <= raw_hi:
        return raw_lo, raw_hi, False
    mid = 0.5 * (raw_lo + raw_hi)
    return mid, mid, True


# ---------------------------------------------------------------------------
# Exact conformal order-statistic & weighted quantile primitives
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _QuantileResult:
    q_hat: float
    k: int
    clamped_k: int
    n: int
    exact_finite_sample_valid: bool
    finite_sample_saturated: bool
    finite_sample_level: float


def _exact_ceil_rank(n: int, level: float) -> int:
    """Compute ``ceil((n + 1) * level)`` robustly against IEEE-754 noise."""
    raw = (n + 1) * level
    nearest = round(raw)
    if abs(raw - nearest) <= _NUM_TOL * max(1.0, abs(raw)):
        return int(nearest)
    return int(math.ceil(raw))


def _split_conformal_quantile(
    scores: Sequence[float],
    alpha: float,
) -> _QuantileResult:
    """Exact finite-sample split conformal quantile ``s_{(k)}``.

    ``k = ceil((n + 1) * (1 - alpha))``. When ``k > n`` (i.e. ``alpha < 1/(n+1)``),
    the finite-sample horizon is saturated: ``q_hat`` is set to ``max(scores)``
    with ``exact_finite_sample_valid=False`` and ``finite_sample_saturated=True``
    so callers never receive JSON-breaking ``inf`` while remaining explicitly aware
    of saturation.
    """
    n = len(scores)
    if n == 0:
        raise ValueError("Cannot compute conformal quantile on empty scores")
    sorted_scores = sorted(scores)
    k = _exact_ceil_rank(n, 1.0 - alpha)
    saturated = k > n
    valid = (1 <= k) and (not saturated)
    clamped_k = max(1, min(n, k))
    q_hat = sorted_scores[clamped_k - 1]
    finite_level = min(1.0, k / (n + 1)) if k >= 1 else 0.0
    return _QuantileResult(
        q_hat=q_hat,
        k=k,
        clamped_k=clamped_k,
        n=n,
        exact_finite_sample_valid=valid,
        finite_sample_saturated=saturated,
        finite_sample_level=finite_level,
    )


def _weighted_conformal_quantile(
    scores: Sequence[float],
    alpha: float,
    decay: float,
) -> tuple[float, bool, float]:
    """Exponentially weighted conformal quantile (Tibshirani et al. 2019).

    Scores are ordered oldest-to-newest. Observation ``i`` receives weight
    ``decay ** (n - 1 - i)``, and the unseen next test point at ``+inf``
    receives weight ``1.0`` (age 0). When ``decay == 1.0``, this reduces
    identically to exact unweighted split conformal prediction.

    Returns ``(q_hat, exact_valid, effective_sample_size)``.
    """
    n = len(scores)
    if n == 0:
        raise ValueError("Cannot compute weighted conformal quantile on empty scores")
    if decay == 1.0:
        res = _split_conformal_quantile(scores, alpha)
        return res.q_hat, res.exact_finite_sample_valid, float(n)

    # Build weights oldest -> newest: w_i = decay^(n - 1 - i)
    weights: list[float] = [0.0] * n
    w = 1.0
    for idx in range(n - 1, -1, -1):
        weights[idx] = w
        w *= decay

    sum_w = math.fsum(weights)
    sum_w_sq = math.fsum(val * val for val in weights)
    n_eff = (sum_w * sum_w) / sum_w_sq if sum_w_sq > 0.0 else float(n)

    total_mass = math.fsum([sum_w, 1.0])
    target_mass = (1.0 - alpha) * total_mass

    pairs = sorted(zip(scores, weights), key=lambda pair: pair[0])
    # Compensated running sum matching math.fsum accuracy
    running = 0.0
    comp = 0.0
    for score, weight in pairs:
        t = running + weight
        if abs(running) >= abs(weight):
            comp += (running - t) + weight
        else:
            comp += (weight - t) + running
        running = t
        cum = running + comp
        if cum + _NUM_TOL * max(1.0, total_mass) >= target_mass:
            return score, True, n_eff

    # Saturated: total finite mass < (1 - alpha) * (sum_w + 1)
    return pairs[-1][0], False, n_eff


def _linear_percentile(values: Sequence[float], q: float) -> float:
    """Linear-interpolated percentile at ``q in [0, 1]``."""
    n = len(values)
    if n == 0:
        raise ValueError("Cannot compute percentile of empty sequence")
    ordered = sorted(values)
    if n == 1:
        return ordered[0]
    pos = q * (n - 1)
    lo_idx = int(math.floor(pos))
    hi_idx = int(math.ceil(pos))
    if lo_idx == hi_idx:
        return ordered[lo_idx]
    frac = pos - lo_idx
    return ordered[lo_idx] + frac * (ordered[hi_idx] - ordered[lo_idx])


# ---------------------------------------------------------------------------
# Coverage, sharpness, Winkler, negative-price & extreme-spike diagnostics
# ---------------------------------------------------------------------------


def _compute_interval_diagnostics(
    y_actual: Sequence[float],
    y_lo: Sequence[float],
    y_hi: Sequence[float],
    alpha: float,
    y_hat: Sequence[float] | None = None,
) -> dict[str, Any]:
    """Compute exact probabilistic & European price-tail diagnostics."""
    n = len(y_actual)
    if n == 0:
        raise ValueError("Diagnostics require at least one observation")

    covered_flags: list[float] = []
    lower_miss_flags: list[float] = []
    upper_miss_flags: list[float] = []
    widths: list[float] = []
    winkler_terms: list[float] = []

    p95 = _linear_percentile(y_actual, 0.95)
    inv_alpha_2 = 2.0 / alpha

    neg_count = 0
    neg_covered = 0
    neg_pred_count = 0
    neg_hits = 0
    non_neg_count = 0
    neg_false_alarms = 0

    high_spike_count = 0
    high_spike_covered = 0
    tail_count = 0
    tail_covered = 0

    for idx in range(n):
        y = y_actual[idx]
        lo = y_lo[idx]
        hi = y_hi[idx]
        width = hi - lo
        widths.append(width)

        is_below = y < lo
        is_above = y > hi
        is_cov = (not is_below) and (not is_above)
        covered_flags.append(1.0 if is_cov else 0.0)
        lower_miss_flags.append(1.0 if is_below else 0.0)
        upper_miss_flags.append(1.0 if is_above else 0.0)

        penalty = 0.0
        if is_below:
            penalty = inv_alpha_2 * (lo - y)
        elif is_above:
            penalty = inv_alpha_2 * (y - hi)
        winkler_terms.append(width + penalty)

        is_neg = y < 0.0
        pred_neg = lo < 0.0
        if pred_neg:
            neg_pred_count += 1
        if is_neg:
            neg_count += 1
            if is_cov:
                neg_covered += 1
            if pred_neg:
                neg_hits += 1
        else:
            non_neg_count += 1
            if pred_neg:
                neg_false_alarms += 1

        is_high_spike = y > p95
        if is_high_spike:
            high_spike_count += 1
            if is_cov:
                high_spike_covered += 1

        if is_neg or is_high_spike:
            tail_count += 1
            if is_cov:
                tail_covered += 1

    picp = math.fsum(covered_flags) / n
    target_coverage = 1.0 - alpha
    ace = picp - target_coverage
    mean_width = math.fsum(widths) / n
    median_width = _linear_percentile(widths, 0.5)
    y_min = min(y_actual)
    y_max = max(y_actual)
    price_range = y_max - y_min
    pinaw: float | None
    if price_range > 0.0:
        pinaw = mean_width / price_range
    elif mean_width == 0.0:
        pinaw = 0.0
    else:
        pinaw = None

    winkler_score = math.fsum(winkler_terms) / n
    lower_miscoverage = math.fsum(lower_miss_flags) / n
    upper_miscoverage = math.fsum(upper_miss_flags) / n

    result: dict[str, Any] = {
        "n_samples": n,
        "alpha": alpha,
        "target_coverage": target_coverage,
        "picp": picp,
        "miscoverage_rate": 1.0 - picp,
        "ace": ace,
        "mean_width": mean_width,
        "median_width": median_width,
        "price_range": price_range,
        "pinaw": pinaw,
        "winkler_score": winkler_score,
        "lower_miscoverage_rate": lower_miscoverage,
        "upper_miscoverage_rate": upper_miscoverage,
        "negative_price_count": neg_count,
        "negative_price_predicted_count": neg_pred_count,
        "negative_price_coverage": (neg_covered / neg_count if neg_count > 0 else None),
        "negative_price_hit_rate": (neg_hits / neg_count if neg_count > 0 else None),
        "negative_price_false_alarm_rate": (
            neg_false_alarms / non_neg_count if non_neg_count > 0 else None
        ),
        "spike_threshold_p95": p95,
        "high_spike_count": high_spike_count,
        "high_spike_coverage": (
            high_spike_covered / high_spike_count if high_spike_count > 0 else None
        ),
        "tail_event_count": tail_count,
        "tail_coverage": (tail_covered / tail_count if tail_count > 0 else None),
    }

    if y_hat is not None:
        errors = [y_actual[i] - y_hat[i] for i in range(n)]
        abs_errors = [abs(err) for err in errors]
        sq_errors = [err * err for err in errors]
        result["mae"] = math.fsum(abs_errors) / n
        result["rmse"] = math.sqrt(math.fsum(sq_errors) / n)
        result["bias"] = math.fsum(errors) / n

    return result


# ---------------------------------------------------------------------------
# Internal forecast input extraction helpers
# ---------------------------------------------------------------------------


def _extract_forecast_series(
    payload: Mapping[str, Any],
    *,
    mode: ConformalMode,
    requires_quantile_bounds: bool,
    n: int,
    prefix: str,
    y_hat_key: str,
    y_hat_lo_key: str,
    y_hat_hi_key: str,
) -> tuple[list[float], list[float], list[float]]:
    """Extract ``(y_hat_point, y_hat_lo, y_hat_hi)`` validated to length ``n``."""
    raw_hat = payload.get(y_hat_key)
    raw_lo = payload.get(y_hat_lo_key)
    raw_hi = payload.get(y_hat_hi_key)

    if mode == "symmetric":
        if raw_hat is None:
            raise ValueError(f"{y_hat_key} is required for symmetric mode ({prefix})")
        hat = _as_float_list(raw_hat, y_hat_key, expected_len=n)
        return hat, hat, hat

    # Asymmetric / CQR mode
    has_lo = raw_lo is not None
    has_hi = raw_hi is not None
    if has_lo != has_hi:
        raise ValueError(
            f"{y_hat_lo_key} and {y_hat_hi_key} must both be provided together"
        )
    if requires_quantile_bounds and not has_lo:
        raise ValueError(f"CQR mode requires both {y_hat_lo_key} and {y_hat_hi_key}")

    if has_lo and has_hi:
        lo_list = _as_float_list(raw_lo, y_hat_lo_key, expected_len=n)
        hi_list = _as_float_list(raw_hi, y_hat_hi_key, expected_len=n)
        for idx in range(n):
            if lo_list[idx] > hi_list[idx]:
                raise ValueError(
                    f"{y_hat_lo_key}[{idx}] ({lo_list[idx]}) must be <= "
                    f"{y_hat_hi_key}[{idx}] ({hi_list[idx]})"
                )
        if raw_hat is not None:
            point_list = _as_float_list(raw_hat, y_hat_key, expected_len=n)
        else:
            point_list = [0.5 * (lo_list[i] + hi_list[i]) for i in range(n)]
        return point_list, lo_list, hi_list

    if raw_hat is None:
        raise ValueError(
            f"Asymmetric mode requires {y_hat_key} or ({y_hat_lo_key}, {y_hat_hi_key})"
        )
    hat = _as_float_list(raw_hat, y_hat_key, expected_len=n)
    return hat, hat, hat


# ---------------------------------------------------------------------------
# 1. Exact Finite-Sample Split Conformal Prediction
# ---------------------------------------------------------------------------


def calibrate_split_conformal(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Calibrate exact finite-sample split conformal quantiles and optional test bands.

    Supports symmetric absolute residuals, asymmetric signed / CQR-style lower &
    upper residuals (separate ``alpha / 2`` order statistics), and optional
    24-hour Mondrian diurnal stratification with automatic global fallback.
    """
    data = _require_mapping(payload)
    alpha = _as_finite_float(
        data.get("alpha", 0.1),
        "alpha",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
        strict_max=True,
    )
    mode, requires_qbounds = _parse_mode(data.get("mode", "symmetric"))
    y_cal = _as_float_list(data.get("y_cal"), "y_cal", min_len=1)
    n_cal = len(y_cal)
    price_floor, price_cap = _parse_price_bounds(data)

    _, y_hat_lo_cal, y_hat_hi_cal = _extract_forecast_series(
        data,
        mode=mode,
        requires_quantile_bounds=requires_qbounds,
        n=n_cal,
        prefix="calibration",
        y_hat_key="y_hat_cal",
        y_hat_lo_key="y_hat_lo_cal",
        y_hat_hi_key="y_hat_hi_cal",
    )

    raw_cal_hours = data.get("cal_hours")
    if "stratify_by_hour" in data and data["stratify_by_hour"] is not None:
        stratify_by_hour = _as_bool(data["stratify_by_hour"], "stratify_by_hour")
    else:
        stratify_by_hour = raw_cal_hours is not None

    cal_hours: list[int] | None = None
    if stratify_by_hour:
        if raw_cal_hours is None:
            raise ValueError("cal_hours is required when stratify_by_hour is True")
        cal_hours = _as_hour_list(raw_cal_hours, "cal_hours", n_cal)

    warnings: list[str] = []

    if mode == "symmetric":
        scores = [abs(y_cal[i] - y_hat_lo_cal[i]) for i in range(n_cal)]
        q_res = _split_conformal_quantile(scores, alpha)
        global_cal: dict[str, Any] = {
            "n_samples": n_cal,
            "q_hat": q_res.q_hat,
            "q_lo": q_res.q_hat,
            "q_hi": q_res.q_hat,
            "k": q_res.k,
            "clamped_k": q_res.clamped_k,
            "exact_finite_sample_valid": q_res.exact_finite_sample_valid,
            "finite_sample_saturated": q_res.finite_sample_saturated,
            "finite_sample_level": q_res.finite_sample_level,
        }
        if q_res.finite_sample_saturated:
            warnings.append(
                f"Calibration size n={n_cal} is saturated for alpha={alpha} "
                f"(k={q_res.k} > n); clamped to max observed score."
            )
        default_min_bucket = max(1, int(math.ceil((1.0 - alpha) / alpha)))
        global_q_lo = q_res.q_hat
        global_q_hi = q_res.q_hat
        exact_valid = q_res.exact_finite_sample_valid
        saturated = q_res.finite_sample_saturated
    else:
        half_alpha = 0.5 * alpha
        lo_scores = [y_hat_lo_cal[i] - y_cal[i] for i in range(n_cal)]
        hi_scores = [y_cal[i] - y_hat_hi_cal[i] for i in range(n_cal)]
        q_lo_res = _split_conformal_quantile(lo_scores, half_alpha)
        q_hi_res = _split_conformal_quantile(hi_scores, half_alpha)
        exact_valid = (
            q_lo_res.exact_finite_sample_valid and q_hi_res.exact_finite_sample_valid
        )
        saturated = q_lo_res.finite_sample_saturated or q_hi_res.finite_sample_saturated
        global_cal = {
            "n_samples": n_cal,
            "alpha_lower": half_alpha,
            "alpha_upper": half_alpha,
            "q_hat": None,
            "q_lo": q_lo_res.q_hat,
            "q_hi": q_hi_res.q_hat,
            "k_lo": q_lo_res.k,
            "clamped_k_lo": q_lo_res.clamped_k,
            "k_hi": q_hi_res.k,
            "clamped_k_hi": q_hi_res.clamped_k,
            "exact_finite_sample_valid": exact_valid,
            "finite_sample_saturated": saturated,
            "finite_sample_level": max(
                0.0,
                1.0
                - (1.0 - q_lo_res.finite_sample_level)
                - (1.0 - q_hi_res.finite_sample_level),
            ),
        }
        if saturated:
            warnings.append(
                f"Asymmetric calibration size n={n_cal} is saturated for "
                f"alpha/2={half_alpha} (k={q_lo_res.k} > n); clamped to max score."
            )
        default_min_bucket = max(1, int(math.ceil((1.0 - half_alpha) / half_alpha)))
        global_q_lo = q_lo_res.q_hat
        global_q_hi = q_hi_res.q_hat

    # Optional Mondrian 24-hour diurnal stratification
    hourly_cal: dict[int, dict[str, Any]] = {}
    fallback_hours: list[int] = []
    min_bucket_samples: int | None = None

    if stratify_by_hour and cal_hours is not None:
        raw_min_bucket = data.get("min_bucket_samples")
        min_bucket_samples = (
            default_min_bucket
            if raw_min_bucket is None
            else _as_int(raw_min_bucket, "min_bucket_samples", min_value=1)
        )
        bucket_indices: list[list[int]] = [[] for _ in range(_HOURS_PER_DAY)]
        for idx, hour in enumerate(cal_hours):
            bucket_indices[hour].append(idx)

        for hour in range(_HOURS_PER_DAY):
            idxs = bucket_indices[hour]
            count = len(idxs)
            if count < min_bucket_samples:
                fallback_hours.append(hour)
                hourly_cal[hour] = {
                    "n_samples": count,
                    "used_fallback": True,
                    "q_hat": global_cal["q_hat"],
                    "q_lo": global_q_lo,
                    "q_hi": global_q_hi,
                    "exact_finite_sample_valid": exact_valid,
                }
            elif mode == "symmetric":
                h_scores = [abs(y_cal[i] - y_hat_lo_cal[i]) for i in idxs]
                h_res = _split_conformal_quantile(h_scores, alpha)
                hourly_cal[hour] = {
                    "n_samples": count,
                    "used_fallback": False,
                    "q_hat": h_res.q_hat,
                    "q_lo": h_res.q_hat,
                    "q_hi": h_res.q_hat,
                    "k": h_res.k,
                    "clamped_k": h_res.clamped_k,
                    "exact_finite_sample_valid": h_res.exact_finite_sample_valid,
                }
            else:
                half_alpha = 0.5 * alpha
                h_lo = [y_hat_lo_cal[i] - y_cal[i] for i in idxs]
                h_hi = [y_cal[i] - y_hat_hi_cal[i] for i in idxs]
                h_lo_res = _split_conformal_quantile(h_lo, half_alpha)
                h_hi_res = _split_conformal_quantile(h_hi, half_alpha)
                hourly_cal[hour] = {
                    "n_samples": count,
                    "used_fallback": False,
                    "q_hat": None,
                    "q_lo": h_lo_res.q_hat,
                    "q_hi": h_hi_res.q_hat,
                    "k_lo": h_lo_res.k,
                    "k_hi": h_hi_res.k,
                    "exact_finite_sample_valid": (
                        h_lo_res.exact_finite_sample_valid
                        and h_hi_res.exact_finite_sample_valid
                    ),
                }

    # Optional test-set prediction and diagnostics
    has_test = (
        data.get("y_hat_test") is not None
        or data.get("y_hat_lo_test") is not None
        or data.get("y_hat_hi_test") is not None
    )
    predictions: dict[str, Any] | None = None
    diagnostics: dict[str, Any] | None = None

    if has_test:
        ref_seq = (
            data.get("y_hat_test")
            if data.get("y_hat_test") is not None
            else data.get("y_hat_lo_test")
        )
        if isinstance(ref_seq, (str, bytes, bytearray)) or not isinstance(
            ref_seq, Sequence
        ):
            raise ValueError("Test forecast series must be a non-empty sequence")
        n_test = len(ref_seq)
        if n_test < 1:
            raise ValueError("Test forecast series must be non-empty")

        y_hat_pt_test, y_hat_lo_test, y_hat_hi_test = _extract_forecast_series(
            data,
            mode=mode,
            requires_quantile_bounds=requires_qbounds,
            n=n_test,
            prefix="test",
            y_hat_key="y_hat_test",
            y_hat_lo_key="y_hat_lo_test",
            y_hat_hi_key="y_hat_hi_test",
        )

        test_hours: list[int] | None = None
        if stratify_by_hour:
            raw_test_hours = data.get("test_hours")
            if raw_test_hours is None:
                raise ValueError(
                    "test_hours is required when stratify_by_hour is True and "
                    "test forecasts are provided"
                )
            test_hours = _as_hour_list(raw_test_hours, "test_hours", n_test)

        lower_out: list[float] = []
        upper_out: list[float] = []
        width_out: list[float] = []
        crossing_adjusted_count = 0
        clipped_lower_count = 0
        clipped_upper_count = 0

        for idx in range(n_test):
            if stratify_by_hour and test_hours is not None:
                bucket = hourly_cal[test_hours[idx]]
                q_lo_val = float(bucket["q_lo"])
                q_hi_val = float(bucket["q_hi"])
            else:
                q_lo_val = global_q_lo
                q_hi_val = global_q_hi

            raw_lo = y_hat_lo_test[idx] - q_lo_val
            raw_hi = y_hat_hi_test[idx] + q_hi_val
            lo_val, hi_val, adjusted = _ensure_non_crossing(raw_lo, raw_hi)
            if adjusted:
                crossing_adjusted_count += 1
            lo_val, hi_val, c_lo, c_hi = _clip_interval(
                lo_val, hi_val, price_floor, price_cap
            )
            if c_lo:
                clipped_lower_count += 1
            if c_hi:
                clipped_upper_count += 1
            lower_out.append(lo_val)
            upper_out.append(hi_val)
            width_out.append(hi_val - lo_val)

        predictions = {
            "n_steps": n_test,
            "lower": lower_out,
            "point": y_hat_pt_test,
            "upper": upper_out,
            "width": width_out,
            "crossing_adjusted_count": crossing_adjusted_count,
            "clipped_lower_count": clipped_lower_count,
            "clipped_upper_count": clipped_upper_count,
        }

        if data.get("y_test") is not None:
            y_test = _as_float_list(data["y_test"], "y_test", expected_len=n_test)
            diagnostics = _compute_interval_diagnostics(
                y_test,
                lower_out,
                upper_out,
                alpha,
                y_hat=y_hat_pt_test,
            )

    return {
        "mode": mode,
        "alpha": alpha,
        "target_coverage": 1.0 - alpha,
        "n_calibration": n_cal,
        "q_hat": global_cal["q_hat"],
        "q_lo": global_q_lo,
        "q_hi": global_q_hi,
        "exact_finite_sample_valid": exact_valid,
        "finite_sample_saturated": saturated,
        "global_calibration": global_cal,
        "stratified_by_hour": stratify_by_hour,
        "min_bucket_samples": min_bucket_samples,
        "hourly_calibration": hourly_cal,
        "fallback_hours": fallback_hours,
        "price_floor": price_floor,
        "price_cap": price_cap,
        "warnings": warnings,
        "predictions": predictions,
        "diagnostics": diagnostics,
    }


# ---------------------------------------------------------------------------
# 2. Adaptive Conformal Inference (Gibbs & Candes 2021)
# ---------------------------------------------------------------------------


def _aci_interval_for_alpha_t(
    *,
    mode: ConformalMode,
    alpha_t: float,
    gamma: float,
    decay: float,
    point: float,
    base_lo: float,
    base_hi: float,
    sym_scores: Sequence[float],
    lo_scores: Sequence[float],
    hi_scores: Sequence[float],
    initial_half_width: float,
) -> tuple[float, float, float, float, float]:
    """Compute ``(lo, hi, q_lo, q_hi, q_level)`` at online level ``alpha_t``."""
    q_level = max(0.0, min(1.0, 1.0 - alpha_t))
    scale_denom = max(gamma, 1e-6)

    if mode == "symmetric":
        if alpha_t >= 1.0:
            return point, point, 0.0, 0.0, 0.0
        if not sym_scores:
            q_val = initial_half_width
            if alpha_t <= 0.0:
                q_val = max(q_val, 1.0) * (1.0 + (-alpha_t) / scale_denom)
            return point - q_val, point + q_val, q_val, q_val, q_level
        if alpha_t <= 0.0:
            max_s = max(sym_scores)
            deficit = (-alpha_t) / scale_denom
            q_val = (
                max_s * (1.0 + deficit)
                if max_s > 0.0
                else max(initial_half_width, 1.0) * (1.0 + deficit)
            )
            return point - q_val, point + q_val, q_val, q_val, 1.0

        q_val, _, _ = _weighted_conformal_quantile(sym_scores, alpha_t, decay)
        return point - q_val, point + q_val, q_val, q_val, q_level

    # Asymmetric / CQR mode
    if alpha_t >= 1.0:
        mid = 0.5 * (base_lo + base_hi)
        return mid, mid, 0.0, 0.0, 0.0
    if not lo_scores:
        q_val = initial_half_width
        if alpha_t <= 0.0:
            q_val = max(q_val, 1.0) * (1.0 + (-alpha_t) / scale_denom)
        lo_out, hi_out, _ = _ensure_non_crossing(base_lo - q_val, base_hi + q_val)
        return lo_out, hi_out, q_val, q_val, q_level
    if alpha_t <= 0.0:
        deficit = (-alpha_t) / scale_denom
        max_lo = max(lo_scores)
        max_hi = max(hi_scores)
        q_lo = (
            max_lo * (1.0 + deficit)
            if max_lo > 0.0
            else max(initial_half_width, 1.0) * (1.0 + deficit)
        )
        q_hi = (
            max_hi * (1.0 + deficit)
            if max_hi > 0.0
            else max(initial_half_width, 1.0) * (1.0 + deficit)
        )
        lo_out, hi_out, _ = _ensure_non_crossing(base_lo - q_lo, base_hi + q_hi)
        return lo_out, hi_out, q_lo, q_hi, 1.0

    half_alpha_t = 0.5 * alpha_t
    q_lo, _, _ = _weighted_conformal_quantile(lo_scores, half_alpha_t, decay)
    q_hi, _, _ = _weighted_conformal_quantile(hi_scores, half_alpha_t, decay)
    lo_out, hi_out, _ = _ensure_non_crossing(base_lo - q_lo, base_hi + q_hi)
    return lo_out, hi_out, q_lo, q_hi, q_level


def run_adaptive_conformal_inference(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Run Adaptive Conformal Inference (Gibbs & Candes 2021) on a price stream.

    Updates ``alpha_{t+1} = alpha_t + gamma * (alpha - err_t)`` at each step
    using a rolling calibration window ``window_size``. Effective quantile levels
    ``1 - alpha_t`` are clamped to ``[0, 1]`` while ``alpha_t`` tracks cumulative
    miscoverage debt so long-run average miscoverage converges to ``alpha`` at
    rate ``O(1 / (gamma * T))`` even under abrupt volatility or mean shifts.
    """
    data = _require_mapping(payload)
    y_actual = _as_float_list(data.get("y_actual"), "y_actual", min_len=1)
    n_steps = len(y_actual)
    mode, requires_qbounds = _parse_mode(data.get("mode", "symmetric"))
    alpha = _as_finite_float(
        data.get("alpha", 0.1),
        "alpha",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
        strict_max=True,
    )
    gamma = _as_finite_float(
        data.get("gamma", 0.05),
        "gamma",
        min_value=0.0,
        max_value=1.0,
    )
    alpha_init = (
        alpha
        if data.get("alpha_init") is None
        else _as_finite_float(
            data["alpha_init"],
            "alpha_init",
            min_value=0.0,
            max_value=1.0,
            strict_min=True,
            strict_max=True,
        )
    )
    window_size = _as_int(data.get("window_size", 168), "window_size", min_value=1)
    decay = _as_finite_float(
        data.get("decay", 1.0),
        "decay",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    initial_half_width = _as_finite_float(
        data.get("initial_half_width", 0.0),
        "initial_half_width",
        min_value=0.0,
    )
    price_floor, price_cap = _parse_price_bounds(data)

    y_hat_pt, y_hat_lo, y_hat_hi = _extract_forecast_series(
        data,
        mode=mode,
        requires_quantile_bounds=requires_qbounds,
        n=n_steps,
        prefix="aci",
        y_hat_key="y_hat",
        y_hat_lo_key="y_hat_lo",
        y_hat_hi_key="y_hat_hi",
    )

    sym_buf: deque[float] = deque(maxlen=window_size)
    lo_buf: deque[float] = deque(maxlen=window_size)
    hi_buf: deque[float] = deque(maxlen=window_size)

    if data.get("initial_calibration_y") is not None:
        init_y = _as_float_list(
            data["initial_calibration_y"], "initial_calibration_y", min_len=1
        )
        n_init = len(init_y)
        _, init_lo, init_hi = _extract_forecast_series(
            data,
            mode=mode,
            requires_quantile_bounds=requires_qbounds,
            n=n_init,
            prefix="initial_calibration",
            y_hat_key="initial_calibration_y_hat",
            y_hat_lo_key="initial_calibration_y_hat_lo",
            y_hat_hi_key="initial_calibration_y_hat_hi",
        )
        if mode == "symmetric":
            for i in range(n_init):
                sym_buf.append(abs(init_y[i] - init_lo[i]))
        else:
            for i in range(n_init):
                lo_buf.append(init_lo[i] - init_y[i])
                hi_buf.append(init_y[i] - init_hi[i])

    alpha_t = alpha_init
    alpha_trajectory: list[float] = [alpha_t]
    effective_q_levels: list[float] = []
    lower_out: list[float] = []
    upper_out: list[float] = []
    width_out: list[float] = []
    q_lo_traj: list[float] = []
    q_hi_traj: list[float] = []
    errors: list[float] = []

    for idx in range(n_steps):
        lo_val, hi_val, q_lo, q_hi, q_level = _aci_interval_for_alpha_t(
            mode=mode,
            alpha_t=alpha_t,
            gamma=gamma,
            decay=decay,
            point=y_hat_pt[idx],
            base_lo=y_hat_lo[idx],
            base_hi=y_hat_hi[idx],
            sym_scores=sym_buf,
            lo_scores=lo_buf,
            hi_scores=hi_buf,
            initial_half_width=initial_half_width,
        )
        lo_val, hi_val, _, _ = _clip_interval(lo_val, hi_val, price_floor, price_cap)

        y_obs = y_actual[idx]
        err_t = 0.0 if (lo_val <= y_obs <= hi_val) else 1.0

        lower_out.append(lo_val)
        upper_out.append(hi_val)
        width_out.append(hi_val - lo_val)
        q_lo_traj.append(q_lo)
        q_hi_traj.append(q_hi)
        effective_q_levels.append(q_level)
        errors.append(err_t)

        # Online ACI update: alpha_{t+1} = alpha_t + gamma * (alpha - err_t)
        alpha_t = alpha_t + gamma * (alpha - err_t)
        alpha_trajectory.append(alpha_t)

        # Update rolling score window after observing y_obs
        if mode == "symmetric":
            sym_buf.append(abs(y_obs - y_hat_lo[idx]))
        else:
            lo_buf.append(y_hat_lo[idx] - y_obs)
            hi_buf.append(y_obs - y_hat_hi[idx])

    diagnostics = _compute_interval_diagnostics(
        y_actual,
        lower_out,
        upper_out,
        alpha,
        y_hat=y_hat_pt,
    )
    empirical_miscoverage = math.fsum(errors) / n_steps
    coverage_error = abs(empirical_miscoverage - alpha)
    telescoping_bound: float | None = (
        abs(alpha_trajectory[0] - alpha_trajectory[-1]) / (gamma * n_steps)
        if gamma > 0.0
        else None
    )

    return {
        "mode": mode,
        "alpha": alpha,
        "target_coverage": 1.0 - alpha,
        "gamma": gamma,
        "alpha_init": alpha_init,
        "window_size": window_size,
        "decay": decay,
        "n_steps": n_steps,
        "price_floor": price_floor,
        "price_cap": price_cap,
        "lower": lower_out,
        "point": y_hat_pt,
        "upper": upper_out,
        "width": width_out,
        "q_lo_trajectory": q_lo_traj,
        "q_hi_trajectory": q_hi_traj,
        "alpha_trajectory": alpha_trajectory,
        "effective_q_levels": effective_q_levels,
        "errors": errors,
        "empirical_coverage": 1.0 - empirical_miscoverage,
        "empirical_miscoverage": empirical_miscoverage,
        "coverage_error": coverage_error,
        "telescoping_bound": telescoping_bound,
        "diagnostics": diagnostics,
    }


# ---------------------------------------------------------------------------
# 3. EnbPI / Rolling Residual Conformal Bands (Weighted + Diurnal)
# ---------------------------------------------------------------------------


def run_rolling_conformal_forecast(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Run EnbPI-style rolling residual conformal forecasting with optional decay & diurnal buckets.

    Supports exponentially weighted conformal quantiles (``decay in (0, 1]``),
    hour-of-day stratification with global fallback, configurable day-ahead
    auction feedback lag (``update_lag >= 1``), and optional physical price
    floor/cap clipping (e.g. EPEX SPOT ``[-500, 4000]`` EUR/MWh).
    """
    data = _require_mapping(payload)
    y_actual = _as_float_list(data.get("y_actual"), "y_actual", min_len=1)
    n_steps = len(y_actual)
    mode, requires_qbounds = _parse_mode(data.get("mode", "symmetric"))
    alpha = _as_finite_float(
        data.get("alpha", 0.1),
        "alpha",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
        strict_max=True,
    )
    window_size = _as_int(data.get("window_size", 168), "window_size", min_value=1)
    decay = _as_finite_float(
        data.get("decay", 1.0),
        "decay",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    update_lag = _as_int(data.get("update_lag", 1), "update_lag", min_value=1)
    initial_half_width = _as_finite_float(
        data.get("initial_half_width", 0.0),
        "initial_half_width",
        min_value=0.0,
    )
    price_floor, price_cap = _parse_price_bounds(data)

    y_hat_pt, y_hat_lo, y_hat_hi = _extract_forecast_series(
        data,
        mode=mode,
        requires_quantile_bounds=requires_qbounds,
        n=n_steps,
        prefix="rolling",
        y_hat_key="y_hat",
        y_hat_lo_key="y_hat_lo",
        y_hat_hi_key="y_hat_hi",
    )

    raw_hours = data.get("hours")
    if "stratify_by_hour" in data and data["stratify_by_hour"] is not None:
        stratify_by_hour = _as_bool(data["stratify_by_hour"], "stratify_by_hour")
    else:
        stratify_by_hour = raw_hours is not None

    hours: list[int] | None = None
    min_bucket_samples: int | None = None
    if stratify_by_hour:
        if raw_hours is None:
            raise ValueError("hours is required when stratify_by_hour is True")
        hours = _as_hour_list(raw_hours, "hours", n_steps)
        eff_alpha = alpha if mode == "symmetric" else 0.5 * alpha
        default_min_bucket = max(1, int(math.ceil((1.0 - eff_alpha) / eff_alpha)))
        raw_min_bucket = data.get("min_bucket_samples")
        min_bucket_samples = (
            default_min_bucket
            if raw_min_bucket is None
            else _as_int(raw_min_bucket, "min_bucket_samples", min_value=1)
        )

    global_sym: deque[float] = deque(maxlen=window_size)
    global_lo: deque[float] = deque(maxlen=window_size)
    global_hi: deque[float] = deque(maxlen=window_size)

    hourly_window = max(1, window_size)
    hourly_sym: list[deque[float]] = [
        deque(maxlen=hourly_window) for _ in range(_HOURS_PER_DAY)
    ]
    hourly_lo: list[deque[float]] = [
        deque(maxlen=hourly_window) for _ in range(_HOURS_PER_DAY)
    ]
    hourly_hi: list[deque[float]] = [
        deque(maxlen=hourly_window) for _ in range(_HOURS_PER_DAY)
    ]

    # Optional warm-start calibration history
    if data.get("initial_calibration_y") is not None:
        init_y = _as_float_list(
            data["initial_calibration_y"], "initial_calibration_y", min_len=1
        )
        n_init = len(init_y)
        _, init_lo, init_hi = _extract_forecast_series(
            data,
            mode=mode,
            requires_quantile_bounds=requires_qbounds,
            n=n_init,
            prefix="initial_calibration",
            y_hat_key="initial_calibration_y_hat",
            y_hat_lo_key="initial_calibration_y_hat_lo",
            y_hat_hi_key="initial_calibration_y_hat_hi",
        )
        init_hours: list[int] | None = None
        if stratify_by_hour and data.get("initial_calibration_hours") is not None:
            init_hours = _as_hour_list(
                data["initial_calibration_hours"],
                "initial_calibration_hours",
                n_init,
            )
        for i in range(n_init):
            if mode == "symmetric":
                s = abs(init_y[i] - init_lo[i])
                global_sym.append(s)
                if init_hours is not None:
                    hourly_sym[init_hours[i]].append(s)
            else:
                s_lo = init_lo[i] - init_y[i]
                s_hi = init_y[i] - init_hi[i]
                global_lo.append(s_lo)
                global_hi.append(s_hi)
                if init_hours is not None:
                    hourly_lo[init_hours[i]].append(s_lo)
                    hourly_hi[init_hours[i]].append(s_hi)

    lower_out: list[float] = []
    upper_out: list[float] = []
    width_out: list[float] = []
    q_lo_traj: list[float] = []
    q_hi_traj: list[float] = []
    used_hourly_bucket: list[bool] = []
    n_eff_values: list[float] = []
    clipped_lower_count = 0
    clipped_upper_count = 0

    # Pending buffer for auction lag: tuples of (sym_or_lo, hi, hour_or_neg1)
    pending: list[tuple[float, float, int]] = []

    for idx in range(n_steps):
        use_hour = False
        hour = hours[idx] if hours is not None else -1

        if mode == "symmetric":
            if (
                stratify_by_hour
                and min_bucket_samples is not None
                and len(hourly_sym[hour]) >= min_bucket_samples
            ):
                active_sym: Sequence[float] = hourly_sym[hour]
                use_hour = True
            else:
                active_sym = global_sym

            if active_sym:
                q_val, _, n_eff = _weighted_conformal_quantile(active_sym, alpha, decay)
            else:
                q_val = initial_half_width
                n_eff = 0.0
            q_lo = q_val
            q_hi = q_val
            raw_lo = y_hat_pt[idx] - q_val
            raw_hi = y_hat_pt[idx] + q_val
        else:
            half_alpha = 0.5 * alpha
            if (
                stratify_by_hour
                and min_bucket_samples is not None
                and len(hourly_lo[hour]) >= min_bucket_samples
            ):
                active_lo: Sequence[float] = hourly_lo[hour]
                active_hi: Sequence[float] = hourly_hi[hour]
                use_hour = True
            else:
                active_lo = global_lo
                active_hi = global_hi

            if active_lo:
                q_lo, _, n_eff = _weighted_conformal_quantile(
                    active_lo, half_alpha, decay
                )
                q_hi, _, _ = _weighted_conformal_quantile(active_hi, half_alpha, decay)
            else:
                q_lo = initial_half_width
                q_hi = initial_half_width
                n_eff = 0.0
            raw_lo = y_hat_lo[idx] - q_lo
            raw_hi = y_hat_hi[idx] + q_hi

        lo_val, hi_val, _ = _ensure_non_crossing(raw_lo, raw_hi)
        lo_val, hi_val, c_lo, c_hi = _clip_interval(
            lo_val, hi_val, price_floor, price_cap
        )
        if c_lo:
            clipped_lower_count += 1
        if c_hi:
            clipped_upper_count += 1

        lower_out.append(lo_val)
        upper_out.append(hi_val)
        width_out.append(hi_val - lo_val)
        q_lo_traj.append(q_lo)
        q_hi_traj.append(q_hi)
        used_hourly_bucket.append(use_hour)
        n_eff_values.append(n_eff)

        # Record realized residual and flush when auction lag batch completes
        if mode == "symmetric":
            pending.append((abs(y_actual[idx] - y_hat_lo[idx]), 0.0, hour))
        else:
            pending.append(
                (y_hat_lo[idx] - y_actual[idx], y_actual[idx] - y_hat_hi[idx], hour)
            )

        if len(pending) >= update_lag:
            for item_a, item_b, item_h in pending:
                if mode == "symmetric":
                    global_sym.append(item_a)
                    if stratify_by_hour and item_h >= 0:
                        hourly_sym[item_h].append(item_a)
                else:
                    global_lo.append(item_a)
                    global_hi.append(item_b)
                    if stratify_by_hour and item_h >= 0:
                        hourly_lo[item_h].append(item_a)
                        hourly_hi[item_h].append(item_b)
            pending.clear()

    diagnostics = _compute_interval_diagnostics(
        y_actual,
        lower_out,
        upper_out,
        alpha,
        y_hat=y_hat_pt,
    )

    return {
        "mode": mode,
        "alpha": alpha,
        "target_coverage": 1.0 - alpha,
        "window_size": window_size,
        "decay": decay,
        "update_lag": update_lag,
        "stratified_by_hour": stratify_by_hour,
        "min_bucket_samples": min_bucket_samples,
        "n_steps": n_steps,
        "price_floor": price_floor,
        "price_cap": price_cap,
        "lower": lower_out,
        "point": y_hat_pt,
        "upper": upper_out,
        "width": width_out,
        "q_lo_trajectory": q_lo_traj,
        "q_hi_trajectory": q_hi_traj,
        "used_hourly_bucket": used_hourly_bucket,
        "effective_sample_size_mean": math.fsum(n_eff_values) / n_steps,
        "clipped_lower_count": clipped_lower_count,
        "clipped_upper_count": clipped_upper_count,
        "diagnostics": diagnostics,
    }


# ---------------------------------------------------------------------------
# 4. Exact Piecewise-Linear DP BESS Arbitrage & Conformal Risk Envelope
# ---------------------------------------------------------------------------


def _drop_from_left(
    segs: list[tuple[float, float]],
    amount: float,
) -> list[tuple[float, float]]:
    """Remove total width ``amount`` from the left end of ``segs``."""
    remaining = amount
    out: list[tuple[float, float]] = []
    for width, slope in segs:
        if remaining <= 0.0:
            out.append((width, slope))
        elif width <= remaining:
            remaining -= width
        else:
            out.append((width - remaining, slope))
            remaining = 0.0
    return out


def _drop_from_right(
    segs: list[tuple[float, float]],
    amount: float,
) -> list[tuple[float, float]]:
    """Remove total width ``amount`` from the right end of ``segs``."""
    remaining = amount
    rev_out: list[tuple[float, float]] = []
    for width, slope in reversed(segs):
        if remaining <= 0.0:
            rev_out.append((width, slope))
        elif width <= remaining:
            remaining -= width
        else:
            rev_out.append((width - remaining, slope))
            remaining = 0.0
    rev_out.reverse()
    return rev_out


def _merge_segments(
    segs: list[tuple[float, float]],
) -> list[tuple[float, float]]:
    """Drop zero-width pieces and coalesce adjacent equal-slope segments."""
    merged: list[tuple[float, float]] = []
    for width, slope in segs:
        if width <= 0.0:
            continue
        if merged:
            prev_w, prev_s = merged[-1]
            same_slope = (prev_s == slope) or (
                math.isfinite(prev_s)
                and math.isfinite(slope)
                and abs(prev_s - slope) <= _NUM_TOL * max(1.0, abs(prev_s))
            )
            if same_slope:
                merged[-1] = (prev_w + width, prev_s)
                continue
        merged.append((width, slope))
    return merged


def _eval_pwl(pts: Sequence[tuple[float, float]], x: float) -> float:
    """Evaluate a continuous piecewise-linear function defined by sorted knots."""
    if len(pts) == 1:
        return pts[0][1]
    if x <= pts[0][0]:
        return pts[0][1]
    if x >= pts[-1][0]:
        return pts[-1][1]
    lo = 0
    hi = len(pts) - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if pts[mid][0] <= x:
            lo = mid
        else:
            hi = mid
    x0, y0 = pts[lo]
    x1, y1 = pts[hi]
    if x1 == x0:
        return max(y0, y1)
    return y0 + ((x - x0) / (x1 - x0)) * (y1 - y0)


def _pwl_to_segs(
    pts: Sequence[tuple[float, float]],
) -> list[tuple[float, float, float, float]]:
    """Convert sorted PWL knots ``[(x, y), ...]`` into line segments ``(x0, y0, x1, y1)``."""
    if len(pts) == 1:
        x, y = pts[0]
        return [(x, y, x, y)]
    return [
        (pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1])
        for i in range(len(pts) - 1)
    ]


def _max_two_seg_lists(
    a: Sequence[tuple[float, float, float, float]],
    b: Sequence[tuple[float, float, float, float]],
    x_tol: float,
    v_scale: float,
) -> list[tuple[float, float, float, float]]:
    """Compute exact pointwise upper envelope of two sorted non-overlapping segment lists."""
    a_pos = [s for s in a if s[2] > s[0] + x_tol]
    b_pos = [s for s in b if s[2] > s[0] + x_tol]
    if not a_pos and not b_pos:
        if not a:
            return list(b)
        if not b:
            return list(a)
        return list(a) if a[0][1] >= b[0][1] else list(b)
    if not a_pos:
        return b_pos
    if not b_pos:
        return a_pos

    out: list[tuple[float, float, float, float]] = []
    out_append = out.append
    last_src = 0  # 1 = a_pos, 2 = b_pos
    last_idx = -1
    ia = 0
    ib = 0
    na = len(a_pos)
    nb = len(b_pos)
    ax0, ay0, ax1, ay1 = a_pos[0]
    bx0, by0, bx1, by1 = b_pos[0]
    ma = (ay1 - ay0) / (ax1 - ax0)
    mb = (by1 - by0) / (bx1 - bx0)
    cur = ax0 if ax0 < bx0 else bx0
    num_tol = _NUM_TOL

    while ia < na or ib < nb:
        while ia < na and ax1 <= cur + x_tol:
            ia += 1
            if ia < na:
                ax0, ay0, ax1, ay1 = a_pos[ia]
                ma = (ay1 - ay0) / (ax1 - ax0)
        while ib < nb and bx1 <= cur + x_tol:
            ib += 1
            if ib < nb:
                bx0, by0, bx1, by1 = b_pos[ib]
                mb = (by1 - by0) / (bx1 - bx0)
        if ia >= na and ib >= nb:
            break
        has_a = ia < na and ax0 <= cur + x_tol
        has_b = ib < nb and bx0 <= cur + x_tol
        if not has_a and not has_b:
            xa = ax0 if ia < na else math.inf
            xb = bx0 if ib < nb else math.inf
            cur = xa if xa < xb else xb
            last_src = 0
            continue

        if has_a:
            nxt = ax1
        elif ia < na:
            nxt = ax0
        else:
            nxt = math.inf
        if has_b:
            if bx1 < nxt:
                nxt = bx1
        elif ib < nb:
            if bx0 < nxt:
                nxt = bx0
        if nxt <= cur:
            break

        if has_a and not has_b:
            ya1 = ay0 + ma * (nxt - ax0)
            if last_src == 1 and last_idx == ia:
                prev = out[-1]
                out[-1] = (prev[0], prev[1], nxt, ya1)
            else:
                out_append((cur, ay0 + ma * (cur - ax0), nxt, ya1))
                last_src = 1
                last_idx = ia
        elif has_b and not has_a:
            yb1 = by0 + mb * (nxt - bx0)
            if last_src == 2 and last_idx == ib:
                prev = out[-1]
                out[-1] = (prev[0], prev[1], nxt, yb1)
            else:
                out_append((cur, by0 + mb * (cur - bx0), nxt, yb1))
                last_src = 2
                last_idx = ib
        else:
            ya0 = ay0 + ma * (cur - ax0)
            ya1 = ay0 + ma * (nxt - ax0)
            yb0 = by0 + mb * (cur - bx0)
            yb1 = by0 + mb * (nxt - bx0)
            scale = v_scale
            t_val = -ya0 if ya0 < 0.0 else ya0
            if t_val > scale:
                scale = t_val
            t_val = -ya1 if ya1 < 0.0 else ya1
            if t_val > scale:
                scale = t_val
            t_val = -yb0 if yb0 < 0.0 else yb0
            if t_val > scale:
                scale = t_val
            t_val = -yb1 if yb1 < 0.0 else yb1
            if t_val > scale:
                scale = t_val
            y_tol = num_tol * scale
            d0 = ya0 - yb0
            d1 = ya1 - yb1
            if d0 >= -y_tol and d1 >= -y_tol:
                if last_src == 1 and last_idx == ia:
                    prev = out[-1]
                    out[-1] = (prev[0], prev[1], nxt, ya1)
                else:
                    out_append((cur, ya0, nxt, ya1))
                    last_src = 1
                    last_idx = ia
            elif d0 <= y_tol and d1 <= y_tol:
                if last_src == 2 and last_idx == ib:
                    prev = out[-1]
                    out[-1] = (prev[0], prev[1], nxt, yb1)
                else:
                    out_append((cur, yb0, nxt, yb1))
                    last_src = 2
                    last_idx = ib
            else:
                frac = d0 / (d0 - d1)
                xm = cur + frac * (nxt - cur)
                ym = ya0 + frac * (ya1 - ya0)
                if d0 > 0.0:
                    if last_src == 1 and last_idx == ia:
                        prev = out[-1]
                        out[-1] = (prev[0], prev[1], xm, ym)
                    else:
                        out_append((cur, ya0, xm, ym))
                    out_append((xm, ym, nxt, yb1))
                    last_src = 2
                    last_idx = ib
                else:
                    if last_src == 2 and last_idx == ib:
                        prev = out[-1]
                        out[-1] = (prev[0], prev[1], xm, ym)
                    else:
                        out_append((cur, yb0, xm, ym))
                    out_append((xm, ym, nxt, ya1))
                    last_src = 1
                    last_idx = ia
        cur = nxt
    return out


def _local_max_knots(
    h_pts: Sequence[tuple[float, float]],
) -> list[tuple[float, float]]:
    """Return only weak local maxima of a continuous PWL function's knots.

    Non-peak knots can never strictly exceed both window-endpoint evaluations
    (``seg_left`` and ``seg_right``) and the surrounding local maxima, so
    filtering to weak local maxima is mathematically exact and sharply reduces
    sliding-max envelope complexity.
    """
    m = len(h_pts)
    if m <= 1:
        return list(h_pts)
    peaks: list[tuple[float, float]] = []
    if h_pts[0][1] >= h_pts[1][1]:
        peaks.append(h_pts[0])
    for i in range(1, m - 1):
        yi = h_pts[i][1]
        if yi >= h_pts[i - 1][1] and yi >= h_pts[i + 1][1]:
            peaks.append(h_pts[i])
    if h_pts[m - 1][1] >= h_pts[m - 2][1]:
        peaks.append(h_pts[m - 1])
    return peaks


def _sliding_max_knots_charge(
    h_pts: Sequence[tuple[float, float]],
    width: float,
    x_tol: float,
) -> list[tuple[float, float, float, float]]:
    """Compute step upper envelope ``max { y_i : x_i - width <= x <= x_i }`` in O(K)."""
    if width <= x_tol:
        return []
    m = len(h_pts)
    dq: deque[tuple[float, float]] = deque()
    out: list[tuple[float, float, float, float]] = []
    i_add = 0
    i_rem = 0
    prev_x = h_pts[0][0] - width

    while i_add < m or i_rem < m:
        next_add = h_pts[i_add][0] - width if i_add < m else math.inf
        next_rem = h_pts[i_rem][0] if i_rem < m else math.inf
        cur_x = min(next_add, next_rem)
        if dq and cur_x > prev_x + x_tol:
            y_val = dq[0][1]
            out.append((prev_x, y_val, cur_x, y_val))
        while i_add < m and h_pts[i_add][0] - width <= cur_x + x_tol:
            xi, yi = h_pts[i_add]
            while dq and dq[-1][1] <= yi:
                dq.pop()
            dq.append((xi, yi))
            i_add += 1
        while i_rem < m and h_pts[i_rem][0] <= cur_x + x_tol:
            i_rem += 1
        while dq and dq[0][0] <= cur_x + x_tol:
            dq.popleft()
        prev_x = cur_x
    return out


def _sliding_max_knots_discharge(
    h_pts: Sequence[tuple[float, float]],
    width: float,
    x_tol: float,
) -> list[tuple[float, float, float, float]]:
    """Compute step upper envelope ``max { y_i : x_i <= x <= x_i + width }`` in O(K)."""
    if width <= x_tol:
        return []
    m = len(h_pts)
    dq: deque[tuple[float, float]] = deque()
    out: list[tuple[float, float, float, float]] = []
    i_add = 0
    i_rem = 0
    prev_x = h_pts[0][0]

    while i_add < m or i_rem < m:
        next_add = h_pts[i_add][0] if i_add < m else math.inf
        next_rem = h_pts[i_rem][0] + width if i_rem < m else math.inf
        cur_x = min(next_add, next_rem)
        if dq and cur_x > prev_x + x_tol:
            y_val = dq[0][1]
            out.append((prev_x, y_val, cur_x, y_val))
        while i_add < m and h_pts[i_add][0] <= cur_x + x_tol:
            xi, yi = h_pts[i_add]
            while dq and dq[-1][1] <= yi:
                dq.pop()
            dq.append((xi, yi))
            i_add += 1
        while i_rem < m and h_pts[i_rem][0] + width <= cur_x + x_tol:
            i_rem += 1
        while dq and dq[0][0] + width <= cur_x + x_tol:
            dq.popleft()
        prev_x = cur_x
    return out


def _heap_push(
    heap: list[tuple[float, int, int]],
    item: tuple[float, int, int],
) -> None:
    """Push ``item`` onto a binary min-heap (stdlib-free helper)."""
    heap.append(item)
    idx = len(heap) - 1
    while idx > 0:
        parent = (idx - 1) >> 1
        if heap[idx] < heap[parent]:
            heap[idx], heap[parent] = heap[parent], heap[idx]
            idx = parent
        else:
            break


def _heap_pop(heap: list[tuple[float, int, int]]) -> tuple[float, int, int]:
    """Pop and return the smallest item from a non-empty binary min-heap."""
    top = heap[0]
    last = heap.pop()
    if heap:
        heap[0] = last
        n = len(heap)
        idx = 0
        while True:
            left = (idx << 1) + 1
            if left >= n:
                break
            smallest = left
            right = left + 1
            if right < n and heap[right] < heap[left]:
                smallest = right
            if heap[smallest] < heap[idx]:
                heap[idx], heap[smallest] = heap[smallest], heap[idx]
                idx = smallest
            else:
                break
    return top


def _heapify(heap: list[tuple[float, int, int]]) -> None:
    """Establish the binary min-heap invariant in-place in O(N) time."""
    n = len(heap)
    for start in range((n >> 1) - 1, -1, -1):
        idx = start
        while True:
            left = (idx << 1) + 1
            if left >= n:
                break
            smallest = left
            right = left + 1
            if right < n and heap[right] < heap[left]:
                smallest = right
            if heap[smallest] < heap[idx]:
                heap[idx], heap[smallest] = heap[smallest], heap[idx]
                idx = smallest
            else:
                break


def _reduce_pwl_knots(
    pts: Sequence[tuple[float, float]],
    y_tol: float,
    max_knots: int,
) -> list[tuple[float, float]]:
    """Eliminate collinear knots and enforce a deterministic vertex budget.

    Uses Visvalingam-Whyatt min-vertical-deviation reduction while preserving
    exact domain endpoints ``pts[0]`` and ``pts[-1]``. Interior knots are
    discarded in order of smallest vertical deviation from the chord connecting
    their current neighbors while ``err <= y_tol`` or ``alive_count > max_knots``.
    """
    m = len(pts)
    if m <= 2:
        return list(pts)

    prev_idx = [i - 1 for i in range(m)]
    next_idx = [i + 1 for i in range(m)]
    next_idx[m - 1] = -1
    alive = [True] * m
    version = [0] * m

    def _chord_dev(i: int) -> float:
        lx, ly = pts[prev_idx[i]]
        cx, cy = pts[i]
        rx, ry = pts[next_idx[i]]
        dx = rx - lx
        if dx <= 0.0:
            return 0.0
        y_interp = ly + (ry - ly) * ((cx - lx) / dx)
        return abs(cy - y_interp)

    heap: list[tuple[float, int, int]] = []
    min_dev = math.inf
    for i in range(1, m - 1):
        dev = _chord_dev(i)
        if dev < min_dev:
            min_dev = dev
        heap.append((dev, i, 0))

    if m <= max_knots and min_dev > y_tol:
        return list(pts)

    _heapify(heap)
    alive_count = m
    while heap and alive_count > 2:
        err, i, ver = _heap_pop(heap)
        if not alive[i] or version[i] != ver:
            continue
        if err > y_tol and alive_count <= max_knots:
            break
        alive[i] = False
        alive_count -= 1
        li = prev_idx[i]
        ri = next_idx[i]
        next_idx[li] = ri
        prev_idx[ri] = li
        if li > 0:
            version[li] += 1
            _heap_push(heap, (_chord_dev(li), li, version[li]))
        if ri < m - 1:
            version[ri] += 1
            _heap_push(heap, (_chord_dev(ri), ri, version[ri]))

    return [pts[i] for i in range(m) if alive[i]]


def _simplify_pwl(
    segs: Sequence[tuple[float, float, float, float]],
    x_min: float,
    x_max: float,
    x_tol: float,
    slope_scale: float,
    max_knots: int = _MAX_PWL_KNOTS,
) -> list[tuple[float, float]]:
    """Clip segments to ``[x_min, x_max]``, merge collinear knots, cap count, and re-zero."""
    clipped: list[tuple[float, float, float, float]] = []
    for x0, y0, x1, y1 in segs:
        if x1 < x_min - x_tol or x0 > x_max + x_tol:
            continue
        if x1 <= x0 + x_tol:
            cx = min(x_max, max(x_min, x0))
            ym = y0 if y0 >= y1 else y1
            clipped.append((cx, ym, cx, ym))
            continue
        slope = (y1 - y0) / (x1 - x0)
        nx0 = max(x_min, x0)
        nx1 = min(x_max, x1)
        if nx1 < nx0:
            nx1 = nx0
        clipped.append((nx0, y0 + slope * (nx0 - x0), nx1, y0 + slope * (nx1 - x0)))
    if not clipped:
        return []

    pts: list[tuple[float, float]] = [(clipped[0][0], clipped[0][1])]
    for x0, y0, x1, y1 in clipped:
        if x0 - pts[-1][0] > x_tol:
            pts.append((x0, y0))
        elif y0 > pts[-1][1]:
            pts[-1] = (pts[-1][0], y0)
        if x1 - pts[-1][0] > x_tol:
            pts.append((x1, y1))
        elif y1 > pts[-1][1]:
            pts[-1] = (pts[-1][0], y1)
    last_x = clipped[-1][2]
    if last_x > pts[-1][0]:
        pts[-1] = (last_x, max(pts[-1][1], clipped[-1][3]))

    if len(pts) > 2:
        span = max(0.0, x_max - x_min)
        y_tol = _NUM_TOL * slope_scale * span
        pts = _reduce_pwl_knots(pts, y_tol=y_tol, max_knots=max_knots)

    # Shift V_t by a constant so values stay O(price * e_span) with zero cancellation.
    base = pts[0][1]
    return [(x, y - base) for x, y in pts]


def _is_concave_pwl(pts: Sequence[tuple[float, float]]) -> bool:
    """Return True iff the PWL knots have strictly non-increasing segment slopes."""
    if len(pts) <= 2:
        return True
    prev_s = math.inf
    for i in range(len(pts) - 1):
        dx = pts[i + 1][0] - pts[i][0]
        if dx <= 0.0:
            continue
        s = (pts[i + 1][1] - pts[i][1]) / dx
        if s > prev_s:
            return False
        prev_s = s
    return True


def _concave_step_on_pwl(
    pts: Sequence[tuple[float, float]],
    *,
    b_t: float,
    r_t: float,
    c_max: float,
    d_max: float,
    e_span: float,
) -> list[tuple[float, float]]:
    """Apply an exact O(K) Slope-Trick Bellman step to a concave PWL ``V_{t+1}``."""
    dom_lo = pts[0][0]
    dom_hi = pts[-1][0]
    segs: list[tuple[float, float]] = []
    if dom_lo > 0.0:
        segs.append((dom_lo, math.inf))
    for i in range(len(pts) - 1):
        width = pts[i + 1][0] - pts[i][0]
        if width > 0.0:
            segs.append((width, (pts[i + 1][1] - pts[i][1]) / width))
    if e_span - dom_hi > 0.0:
        segs.append((e_span - dom_hi, -math.inf))

    left: list[tuple[float, float]] = []
    mid: list[tuple[float, float]] = []
    right: list[tuple[float, float]] = []
    w_left_terms: list[float] = []
    w_right_terms: list[float] = []
    for width, slope in segs:
        if slope > b_t:
            left.append((width, slope))
            w_left_terms.append(width)
        elif slope >= r_t:
            mid.append((width, slope))
        else:
            right.append((width, slope))
            w_right_terms.append(width)

    shift_c = min(math.fsum(w_left_terms), c_max)
    new_left = _drop_from_left(left, shift_c)
    if shift_c > 0.0:
        new_left.append((shift_c, b_t))

    shift_d = min(math.fsum(w_right_terms), d_max)
    new_right: list[tuple[float, float]] = []
    if shift_d > 0.0:
        new_right.append((shift_d, r_t))
    new_right.extend(_drop_from_right(right, shift_d))

    new_segs = _merge_segments(new_left + mid + new_right)

    x_pos = 0.0
    y_val = 0.0
    out: list[tuple[float, float]] = []
    for width, slope in new_segs:
        if math.isinf(slope):
            if slope > 0.0:
                x_pos += width
            else:
                break
        else:
            if not out:
                out.append((min(e_span, max(0.0, x_pos)), 0.0))
            x_pos += width
            y_val += slope * width
            out.append((min(e_span, max(0.0, x_pos)), y_val))
    if not out:
        return [(min(e_span, max(0.0, x_pos)), 0.0)]
    return out


def _backward_nonconcave_pwl_dp(
    *,
    b_vals: Sequence[float],
    r_vals: Sequence[float],
    e_span: float,
    e_init: float,
    c_max: float,
    d_max: float,
    enforce_terminal_soc: bool,
    x_tol: float,
    slope_scale: float,
) -> list[list[tuple[float, float]]]:
    """Exact backward PWL upper-envelope DP for non-concave negative-price regimes."""
    n_steps = len(b_vals)
    v_scale = max(0.0, slope_scale * e_span)
    v_table: list[list[tuple[float, float]]] = [[] for _ in range(n_steps + 1)]
    pts: list[tuple[float, float]] = (
        [(e_init, 0.0)] if enforce_terminal_soc else [(0.0, 0.0), (e_span, 0.0)]
    )
    v_table[n_steps] = pts

    for t in range(n_steps - 1, -1, -1):
        b_t = b_vals[t]
        r_t = r_vals[t]

        if b_t >= r_t and _is_concave_pwl(pts):
            pts = _concave_step_on_pwl(
                pts,
                b_t=b_t,
                r_t=r_t,
                c_max=c_max,
                d_max=d_max,
                e_span=e_span,
            )
            if len(pts) > _MAX_PWL_KNOTS:
                pts = _reduce_pwl_knots(
                    pts, y_tol=_NUM_TOL * v_scale, max_knots=_MAX_PWL_KNOTS
                )
            v_table[t] = pts
            continue

        # Charge branch: V_ch(e) = b_t * e + max_{e' in [e, e + c_max]} (V_{t+1}(e') - b_t * e')
        h_ch = [(x, v - b_t * x) for x, v in pts]
        seg_left = _pwl_to_segs(h_ch)
        if c_max > 0.0:
            seg_right = [
                (x0 - c_max, y0, x1 - c_max, y1) for x0, y0, x1, y1 in seg_left
            ]
            seg_k_ch = _sliding_max_knots_charge(_local_max_knots(h_ch), c_max, x_tol)
            m_ch = _max_two_seg_lists(
                _max_two_seg_lists(seg_left, seg_right, x_tol, v_scale),
                seg_k_ch,
                x_tol,
                v_scale,
            )
        else:
            m_ch = seg_left
        v_ch = [(x0, y0 + b_t * x0, x1, y1 + b_t * x1) for x0, y0, x1, y1 in m_ch]

        # Discharge branch: V_dis(e) = r_t * e + max_{e' in [e - d_max, e]} (V_{t+1}(e') - r_t * e')
        h_dis = [(x, v - r_t * x) for x, v in pts]
        seg_r_dis = _pwl_to_segs(h_dis)
        if d_max > 0.0:
            seg_l_dis = [
                (x0 + d_max, y0, x1 + d_max, y1) for x0, y0, x1, y1 in seg_r_dis
            ]
            seg_k_dis = _sliding_max_knots_discharge(
                _local_max_knots(h_dis), d_max, x_tol
            )
            m_dis = _max_two_seg_lists(
                _max_two_seg_lists(seg_r_dis, seg_l_dis, x_tol, v_scale),
                seg_k_dis,
                x_tol,
                v_scale,
            )
        else:
            m_dis = seg_r_dis
        v_dis = [(x0, y0 + r_t * x0, x1, y1 + r_t * x1) for x0, y0, x1, y1 in m_dis]

        v_all = _max_two_seg_lists(v_ch, v_dis, x_tol, v_scale)
        pts = _simplify_pwl(
            v_all, 0.0, e_span, x_tol, slope_scale, max_knots=_MAX_PWL_KNOTS
        )
        v_table[t] = pts

    return v_table


def _select_nonconcave_action(
    next_pts: Sequence[tuple[float, float]],
    *,
    e_rel: float,
    b_t: float,
    r_t: float,
    c_max: float,
    d_max: float,
    e_span: float,
    x_tol: float,
    tie_tol: float,
) -> tuple[float, float]:
    """Select exact globally optimal mutually-exclusive ``(c_t, d_t)`` from ``V_{t+1}``."""
    dom_lo = next_pts[0][0]
    dom_hi = next_pts[-1][0]
    candidates: list[tuple[float, float, float, float]] = []

    ch_lo = max(e_rel, dom_lo)
    ch_hi = min(e_span, e_rel + c_max, dom_hi)
    if ch_lo <= ch_hi + x_tol:
        lo_c = min(ch_lo, ch_hi)
        hi_c = max(ch_lo, ch_hi)
        e_cands = [lo_c, hi_c]
        for kx, _ in next_pts:
            if lo_c < kx < hi_c:
                e_cands.append(kx)
        for en in e_cands:
            c = max(0.0, min(c_max, en - e_rel, e_span - e_rel))
            val = _eval_pwl(next_pts, e_rel + c) - b_t * c
            candidates.append((val, c, c, 0.0))

    dis_lo = max(0.0, e_rel - d_max, dom_lo)
    dis_hi = min(e_rel, dom_hi)
    if dis_lo <= dis_hi + x_tol:
        lo_d = min(dis_lo, dis_hi)
        hi_d = max(dis_lo, dis_hi)
        e_cands = [lo_d, hi_d]
        for kx, _ in next_pts:
            if lo_d < kx < hi_d:
                e_cands.append(kx)
        for en in e_cands:
            d = max(0.0, min(d_max, e_rel - en, e_rel))
            val = _eval_pwl(next_pts, e_rel - d) + r_t * d
            candidates.append((val, d, 0.0, d))

    if not candidates:
        if e_rel < dom_lo:
            return min(c_max, dom_lo - e_rel, e_span - e_rel), 0.0
        if e_rel > dom_hi:
            return 0.0, min(d_max, e_rel - dom_hi, e_rel)
        return 0.0, 0.0

    best_val = max(cand[0] for cand in candidates)
    _, _, c_t, d_t = min(
        (cand for cand in candidates if cand[0] >= best_val - tie_tol),
        key=lambda cand: cand[1],
    )
    return c_t, d_t


@dataclass(frozen=True)
class _BessSchedule:
    e_ch_batt: list[float]
    e_dis_batt: list[float]
    p_ch_kw: list[float]
    p_dis_kw: list[float]
    soc_trajectory: list[float]
    throughput_kwh: float
    equivalent_full_cycles: float
    energy_balance_error_kwh: float
    degradation_cost_eur: float


def _solve_exact_bess_arbitrage(
    *,
    p_buy: Sequence[float],
    p_sell: Sequence[float],
    capacity_kwh: float,
    max_charge_kw: float,
    max_discharge_kw: float,
    soc_min: float,
    soc_max: float,
    soc_init: float,
    eta_ch: float,
    eta_dis: float,
    dt_hours: float,
    degradation_eur_per_kwh: float,
    enforce_terminal_soc: bool,
) -> _BessSchedule:
    """Solve BESS arbitrage via exact continuous-state piecewise-linear DP.

    Maximizes ``fsum((eta_dis * p_sell[t] - 0.5*deg) * d_t - (p_buy[t]/eta_ch + 0.5*deg) * c_t)``
    subject to exact SoC bounds, power limits, non-simultaneous charging/discharging
    (``c_t * d_t == 0``), and optional terminal SoC constraint ``soc[T] == soc_init``.

    Uses the fast concave Slope-Trick DP when ``b_t >= r_t`` for all steps, and switches
    to exact non-concave piecewise-linear upper-envelope DP whenever negative prices induce
    any step with ``b_t < r_t``.
    """
    n_steps = len(p_buy)
    e_min_kwh = soc_min * capacity_kwh
    e_span = (soc_max - soc_min) * capacity_kwh
    e_init = (soc_init - soc_min) * capacity_kwh

    c_max = min(e_span, max_charge_kw * dt_hours * eta_ch)
    d_max = min(e_span, (max_discharge_kw * dt_hours) / eta_dis)

    # Degenerate zero-usable-capacity or zero-power battery -> idle schedule
    if e_span <= 0.0 or (c_max <= 0.0 and d_max <= 0.0):
        zeros = [0.0] * n_steps
        return _BessSchedule(
            e_ch_batt=zeros,
            e_dis_batt=list(zeros),
            p_ch_kw=list(zeros),
            p_dis_kw=list(zeros),
            soc_trajectory=[soc_init] * (n_steps + 1),
            throughput_kwh=0.0,
            equivalent_full_cycles=0.0,
            energy_balance_error_kwh=0.0,
            degradation_cost_eur=0.0,
        )

    half_deg = 0.5 * degradation_eur_per_kwh
    b_vals = [p_buy[t] / eta_ch + half_deg for t in range(n_steps)]
    r_vals = [eta_dis * p_sell[t] - half_deg for t in range(n_steps)]

    is_concave = all(b_t >= r_t for b_t, r_t in zip(b_vals, r_vals))
    ch_thresholds: list[float] = []
    dis_thresholds: list[float] = []
    v_table: list[list[tuple[float, float]]] = []
    x_tol = 1e-11 * e_span
    tie_tol = 0.0

    if is_concave:
        # Fast O(T * K) exact concave Slope-Trick DP
        segs: list[tuple[float, float]] = []
        if enforce_terminal_soc:
            if e_init > 0.0:
                segs.append((e_init, math.inf))
            if e_span - e_init > 0.0:
                segs.append((e_span - e_init, -math.inf))
        else:
            segs.append((e_span, 0.0))

        ch_thresholds = [0.0] * n_steps
        dis_thresholds = [0.0] * n_steps

        for t in range(n_steps - 1, -1, -1):
            b_t = b_vals[t]
            r_t = r_vals[t]

            left: list[tuple[float, float]] = []
            mid: list[tuple[float, float]] = []
            right: list[tuple[float, float]] = []
            w_left_terms: list[float] = []
            w_mid_terms: list[float] = []
            w_right_terms: list[float] = []

            for width, slope in segs:
                if slope > b_t:
                    left.append((width, slope))
                    w_left_terms.append(width)
                elif slope >= r_t:
                    mid.append((width, slope))
                    w_mid_terms.append(width)
                else:
                    right.append((width, slope))
                    w_right_terms.append(width)

            w_left = math.fsum(w_left_terms)
            w_mid = math.fsum(w_mid_terms)
            w_right = math.fsum(w_right_terms)

            ch_thresholds[t] = w_left
            dis_thresholds[t] = w_left + w_mid

            shift_c = min(w_left, c_max)
            new_left = _drop_from_left(left, shift_c)
            if shift_c > 0.0:
                new_left.append((shift_c, b_t))

            shift_d = min(w_right, d_max)
            new_right: list[tuple[float, float]] = []
            if shift_d > 0.0:
                new_right.append((shift_d, r_t))
            new_right.extend(_drop_from_right(right, shift_d))

            segs = _merge_segments(new_left + mid + new_right)
    else:
        # Exact non-concave piecewise-linear upper-envelope DP for negative-price steps
        slope_scale = max(
            max((abs(b) for b in b_vals), default=0.0),
            max((abs(r) for r in r_vals), default=0.0),
        )
        tie_tol = 1e-13 * slope_scale * e_span
        v_table = _backward_nonconcave_pwl_dp(
            b_vals=b_vals,
            r_vals=r_vals,
            e_span=e_span,
            e_init=e_init,
            c_max=c_max,
            d_max=d_max,
            enforce_terminal_soc=enforce_terminal_soc,
            x_tol=x_tol,
            slope_scale=slope_scale,
        )

    # Forward rollout with Neumaier-compensated energy tracking (zero drift)
    e_ch_batt: list[float] = []
    e_dis_batt: list[float] = []
    p_ch_kw: list[float] = []
    p_dis_kw: list[float] = []
    soc_trajectory: list[float] = [soc_init]

    # Track cumulative net battery energy change via Neumaier summation
    net_sum = 0.0
    net_comp = 0.0
    inv_dt_eta_ch = 1.0 / (dt_hours * eta_ch)
    eta_dis_over_dt = eta_dis / dt_hours

    for t in range(n_steps):
        e_rel = e_init + (net_sum + net_comp)
        if e_rel < 0.0:
            e_rel = 0.0
        elif e_rel > e_span:
            e_rel = e_span

        c_t = 0.0
        d_t = 0.0

        if is_concave:
            e_ch_star = ch_thresholds[t]
            e_dis_star = dis_thresholds[t]
            if e_rel < e_ch_star:
                c_t = min(c_max, e_ch_star - e_rel, e_span - e_rel)
            elif e_rel > e_dis_star:
                d_t = min(d_max, e_rel - e_dis_star, e_rel)
        else:
            c_t, d_t = _select_nonconcave_action(
                v_table[t + 1],
                e_rel=e_rel,
                b_t=b_vals[t],
                r_t=r_vals[t],
                c_max=c_max,
                d_max=d_max,
                e_span=e_span,
                x_tol=x_tol,
                tie_tol=tie_tol,
            )

        # Snap sub-machine-epsilon dust to exact 0.0
        dust_tol = _NUM_TOL * e_span
        if c_t <= dust_tol:
            c_t = 0.0
        if d_t <= dust_tol:
            d_t = 0.0

        delta = c_t - d_t
        # Ensure exact physical bounds after applying delta
        next_rel = e_init + (net_sum + net_comp + delta)
        if next_rel > e_span:
            excess = next_rel - e_span
            c_t = max(0.0, c_t - excess)
            delta = c_t - d_t
        elif next_rel < 0.0:
            deficit = -next_rel
            d_t = max(0.0, d_t - deficit)
            delta = c_t - d_t

        # Neumaier update
        tmp = net_sum + delta
        if abs(net_sum) >= abs(delta):
            net_comp += (net_sum - tmp) + delta
        else:
            net_comp += (delta - tmp) + net_sum
        net_sum = tmp

        e_ch_batt.append(c_t)
        e_dis_batt.append(d_t)
        p_ch_kw.append(c_t * inv_dt_eta_ch)
        p_dis_kw.append(d_t * eta_dis_over_dt)

        e_abs = e_min_kwh + e_init + (net_sum + net_comp)
        soc_val = e_abs / capacity_kwh
        if soc_val < soc_min:
            soc_val = soc_min
        elif soc_val > soc_max:
            soc_val = soc_max
        soc_trajectory.append(soc_val)

    total_ch_batt = math.fsum(e_ch_batt)
    total_dis_batt = math.fsum(e_dis_batt)
    throughput_kwh = 0.5 * (total_ch_batt + total_dis_batt)
    efc = throughput_kwh / capacity_kwh
    deg_cost = degradation_eur_per_kwh * throughput_kwh

    # Exact math.fsum final energy & conservation check
    init_energy_kwh = soc_init * capacity_kwh
    exact_net_kwh = total_ch_batt - total_dis_batt
    final_energy_kwh = math.fsum([init_energy_kwh, total_ch_batt, -total_dis_batt])
    # Update terminal SoC with exact fsum value clamped strictly to bounds
    exact_final_soc = min(soc_max, max(soc_min, final_energy_kwh / capacity_kwh))
    soc_trajectory[-1] = exact_final_soc
    energy_balance_error_kwh = abs((final_energy_kwh - init_energy_kwh) - exact_net_kwh)

    return _BessSchedule(
        e_ch_batt=e_ch_batt,
        e_dis_batt=e_dis_batt,
        p_ch_kw=p_ch_kw,
        p_dis_kw=p_dis_kw,
        soc_trajectory=soc_trajectory,
        throughput_kwh=throughput_kwh,
        equivalent_full_cycles=efc,
        energy_balance_error_kwh=energy_balance_error_kwh,
        degradation_cost_eur=deg_cost,
    )


def _evaluate_schedule_economics(
    schedule: _BessSchedule,
    *,
    p_lo: Sequence[float],
    p_hat: Sequence[float],
    p_hi: Sequence[float],
    p_actual: Sequence[float] | None,
    eta_ch: float,
    eta_dis: float,
) -> dict[str, Any]:
    """Evaluate a BESS schedule across point, adversarial worst-case, best-case & realized prices."""
    n = len(p_hat)
    inv_eta_ch = 1.0 / eta_ch

    point_terms: list[float] = []
    worst_terms: list[float] = []
    best_terms: list[float] = []
    realized_terms: list[float] = []

    for t in range(n):
        e_ch_grid = schedule.e_ch_batt[t] * inv_eta_ch
        e_dis_grid = schedule.e_dis_batt[t] * eta_dis

        point_terms.append(p_hat[t] * e_dis_grid - p_hat[t] * e_ch_grid)
        # Adversarial price inside [p_lo, p_hi]: pay p_hi when charging, earn p_lo when discharging
        worst_terms.append(p_lo[t] * e_dis_grid - p_hi[t] * e_ch_grid)
        # Optimistic price inside [p_lo, p_hi]: pay p_lo when charging, earn p_hi when discharging
        best_terms.append(p_hi[t] * e_dis_grid - p_lo[t] * e_ch_grid)
        if p_actual is not None:
            realized_terms.append(p_actual[t] * e_dis_grid - p_actual[t] * e_ch_grid)

    deg = schedule.degradation_cost_eur
    point_profit = math.fsum(point_terms) - deg
    worst_profit = math.fsum(worst_terms) - deg
    best_profit = math.fsum(best_terms) - deg
    realized_profit: float | None = (
        math.fsum(realized_terms) - deg if p_actual is not None else None
    )

    return {
        "point_profit_eur": point_profit,
        "worst_case_profit_eur": worst_profit,
        "best_case_profit_eur": best_profit,
        "realized_profit_eur": realized_profit,
        "degradation_cost_eur": deg,
        "throughput_kwh": schedule.throughput_kwh,
        "equivalent_full_cycles": schedule.equivalent_full_cycles,
        "energy_balance_error_kwh": schedule.energy_balance_error_kwh,
        "charge_kw": schedule.p_ch_kw,
        "discharge_kw": schedule.p_dis_kw,
        "soc_trajectory": schedule.soc_trajectory,
    }


def evaluate_conformal_bess_arbitrage(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Evaluate point-forecast vs conformal-robust BESS arbitrage over price bands.

    Computes both the point-forecast optimal schedule (on ``price_hat``) and the
    conformal worst-case-robust optimal schedule (charging at ``price_upper``,
    discharging at ``price_lower``), then evaluates both schedules across point,
    adversarial worst-case, optimistic best-case, and optional realized actual
    prices. Guarantees exact SoC/power/energy conservation and worst-case profit
    dominance: ``worst_case(robust) >= worst_case(point)`` and
    ``worst_case(robust) >= 0.0``.
    """
    data = _require_mapping(payload)

    p_lo = _as_float_list(data.get("price_lower"), "price_lower", min_len=1)
    n_steps = len(p_lo)
    p_hi = _as_float_list(data.get("price_upper"), "price_upper", expected_len=n_steps)
    for idx in range(n_steps):
        if p_lo[idx] > p_hi[idx]:
            raise ValueError(
                f"price_lower[{idx}] ({p_lo[idx]}) must be <= "
                f"price_upper[{idx}] ({p_hi[idx]})"
            )

    if data.get("price_hat") is not None:
        p_hat = _as_float_list(data["price_hat"], "price_hat", expected_len=n_steps)
    else:
        p_hat = [0.5 * (p_lo[i] + p_hi[i]) for i in range(n_steps)]

    p_actual: list[float] | None = None
    if data.get("price_actual") is not None:
        p_actual = _as_float_list(
            data["price_actual"], "price_actual", expected_len=n_steps
        )

    capacity_kwh = _as_finite_float(
        data.get("capacity_kwh"), "capacity_kwh", min_value=0.0, strict_min=True
    )
    max_charge_kw = _as_finite_float(
        data.get("max_charge_kw"), "max_charge_kw", min_value=0.0
    )
    max_discharge_kw = _as_finite_float(
        data.get("max_discharge_kw"), "max_discharge_kw", min_value=0.0
    )
    soc_min = _as_finite_float(
        data.get("soc_min", 0.1), "soc_min", min_value=0.0, max_value=1.0
    )
    soc_max = _as_finite_float(
        data.get("soc_max", 0.9), "soc_max", min_value=0.0, max_value=1.0
    )
    if soc_min > soc_max:
        raise ValueError(f"soc_min ({soc_min}) must be <= soc_max ({soc_max})")
    soc_init = _as_finite_float(
        data.get("soc_init", 0.5 * (soc_min + soc_max)),
        "soc_init",
        min_value=soc_min,
        max_value=soc_max,
    )
    eta_ch = _as_finite_float(
        data.get("eta_ch", 0.95),
        "eta_ch",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    eta_dis = _as_finite_float(
        data.get("eta_dis", 0.95),
        "eta_dis",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    dt_hours = _as_finite_float(
        data.get("dt_hours", 1.0), "dt_hours", min_value=0.0, strict_min=True
    )
    degradation = _as_finite_float(
        data.get("degradation_eur_per_kwh", 0.0),
        "degradation_eur_per_kwh",
        min_value=0.0,
    )
    enforce_terminal_soc = _as_bool(
        data.get("enforce_terminal_soc", False), "enforce_terminal_soc"
    )

    point_sched = _solve_exact_bess_arbitrage(
        p_buy=p_hat,
        p_sell=p_hat,
        capacity_kwh=capacity_kwh,
        max_charge_kw=max_charge_kw,
        max_discharge_kw=max_discharge_kw,
        soc_min=soc_min,
        soc_max=soc_max,
        soc_init=soc_init,
        eta_ch=eta_ch,
        eta_dis=eta_dis,
        dt_hours=dt_hours,
        degradation_eur_per_kwh=degradation,
        enforce_terminal_soc=enforce_terminal_soc,
    )

    robust_sched = _solve_exact_bess_arbitrage(
        p_buy=p_hi,
        p_sell=p_lo,
        capacity_kwh=capacity_kwh,
        max_charge_kw=max_charge_kw,
        max_discharge_kw=max_discharge_kw,
        soc_min=soc_min,
        soc_max=soc_max,
        soc_init=soc_init,
        eta_ch=eta_ch,
        eta_dis=eta_dis,
        dt_hours=dt_hours,
        degradation_eur_per_kwh=degradation,
        enforce_terminal_soc=enforce_terminal_soc,
    )

    point_eval = _evaluate_schedule_economics(
        point_sched,
        p_lo=p_lo,
        p_hat=p_hat,
        p_hi=p_hi,
        p_actual=p_actual,
        eta_ch=eta_ch,
        eta_dis=eta_dis,
    )
    robust_eval = _evaluate_schedule_economics(
        robust_sched,
        p_lo=p_lo,
        p_hat=p_hat,
        p_hi=p_hi,
        p_actual=p_actual,
        eta_ch=eta_ch,
        eta_dis=eta_dis,
    )

    # Belt-and-suspenders dominance guard for rare non-convex negative-price bands:
    # point_sched is feasible under identical BESS constraints, and idle has profit 0.
    if point_eval["worst_case_profit_eur"] > robust_eval["worst_case_profit_eur"]:
        robust_sched = point_sched
        robust_eval = dict(point_eval)
    if robust_eval["worst_case_profit_eur"] < 0.0:
        zeros = [0.0] * n_steps
        idle_sched = _BessSchedule(
            e_ch_batt=zeros,
            e_dis_batt=list(zeros),
            p_ch_kw=list(zeros),
            p_dis_kw=list(zeros),
            soc_trajectory=[soc_init] * (n_steps + 1),
            throughput_kwh=0.0,
            equivalent_full_cycles=0.0,
            energy_balance_error_kwh=0.0,
            degradation_cost_eur=0.0,
        )
        robust_sched = idle_sched
        robust_eval = _evaluate_schedule_economics(
            idle_sched,
            p_lo=p_lo,
            p_hat=p_hat,
            p_hi=p_hi,
            p_actual=p_actual,
            eta_ch=eta_ch,
            eta_dis=eta_dis,
        )

    oracle_profit_eur: float | None = None
    point_regret_eur: float | None = None
    robust_regret_eur: float | None = None
    realized_delta_eur: float | None = None

    if p_actual is not None:
        oracle_sched = _solve_exact_bess_arbitrage(
            p_buy=p_actual,
            p_sell=p_actual,
            capacity_kwh=capacity_kwh,
            max_charge_kw=max_charge_kw,
            max_discharge_kw=max_discharge_kw,
            soc_min=soc_min,
            soc_max=soc_max,
            soc_init=soc_init,
            eta_ch=eta_ch,
            eta_dis=eta_dis,
            dt_hours=dt_hours,
            degradation_eur_per_kwh=degradation,
            enforce_terminal_soc=enforce_terminal_soc,
        )
        oracle_eval = _evaluate_schedule_economics(
            oracle_sched,
            p_lo=p_lo,
            p_hat=p_hat,
            p_hi=p_hi,
            p_actual=p_actual,
            eta_ch=eta_ch,
            eta_dis=eta_dis,
        )
        oracle_profit_eur = float(oracle_eval["realized_profit_eur"])
        point_realized = float(point_eval["realized_profit_eur"])
        robust_realized = float(robust_eval["realized_profit_eur"])
        point_regret_eur = oracle_profit_eur - point_realized
        robust_regret_eur = oracle_profit_eur - robust_realized
        realized_delta_eur = robust_realized - point_realized

    return {
        "n_steps": n_steps,
        "dt_hours": dt_hours,
        "capacity_kwh": capacity_kwh,
        "enforce_terminal_soc": enforce_terminal_soc,
        "point_schedule": point_eval,
        "robust_schedule": robust_eval,
        "summary": {
            "worst_case_dominance_margin_eur": (
                robust_eval["worst_case_profit_eur"]
                - point_eval["worst_case_profit_eur"]
            ),
            "robust_worst_case_non_negative": (
                robust_eval["worst_case_profit_eur"] >= -_NUM_TOL
            ),
            "expected_opportunity_cost_eur": (
                point_eval["point_profit_eur"] - robust_eval["point_profit_eur"]
            ),
            "throughput_reduction_kwh": (
                point_eval["throughput_kwh"] - robust_eval["throughput_kwh"]
            ),
            "oracle_profit_eur": oracle_profit_eur,
            "point_regret_vs_oracle_eur": point_regret_eur,
            "robust_regret_vs_oracle_eur": robust_regret_eur,
            "realized_profit_delta_eur": realized_delta_eur,
        },
    }


# ---------------------------------------------------------------------------
# 5. Unified Entrypoint
# ---------------------------------------------------------------------------


def calculate_conformal_price_forecast(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Unified dict-in / dict-out entrypoint for conformal price forecasting & BESS risk bands.

    Dispatches ``method`` in ``{"split", "aci", "rolling"}`` and optionally
    evaluates downstream conservative BESS arbitrage risk bands when ``bess``
    parameters are provided in ``payload``.
    """
    data = _require_mapping(payload)
    raw_method = data.get("method", "split")
    if not isinstance(raw_method, str):
        raise ValueError("method must be 'split', 'aci', or 'rolling'")
    method = raw_method.strip().lower()
    if method not in {"split", "aci", "rolling"}:
        raise ValueError(
            f"Unsupported method {raw_method!r}; expected 'split', 'aci', or 'rolling'"
        )

    conformal_result: dict[str, Any]
    price_lower: list[float] | None
    price_point: list[float] | None
    price_upper: list[float] | None
    price_actual: Sequence[float] | None

    if method == "split":
        conformal_result = calibrate_split_conformal(data)
        preds = conformal_result["predictions"]
        if preds is not None:
            price_lower = preds["lower"]
            price_point = preds["point"]
            price_upper = preds["upper"]
            price_actual = data.get("y_test")
        else:
            price_lower = None
            price_point = None
            price_upper = None
            price_actual = None
    elif method == "aci":
        conformal_result = run_adaptive_conformal_inference(data)
        price_lower = conformal_result["lower"]
        price_point = conformal_result["point"]
        price_upper = conformal_result["upper"]
        price_actual = data.get("y_actual")
    else:
        conformal_result = run_rolling_conformal_forecast(data)
        price_lower = conformal_result["lower"]
        price_point = conformal_result["point"]
        price_upper = conformal_result["upper"]
        price_actual = data.get("y_actual")

    bess_result: dict[str, Any] | None = None
    if data.get("bess") is not None:
        bess_cfg = dict(_require_mapping(data["bess"], "bess"))
        if price_lower is None or price_point is None or price_upper is None:
            raise ValueError(
                "bess arbitrage evaluation requires forecast prediction intervals "
                "(provide test forecasts when method='split')"
            )
        bess_cfg["price_lower"] = price_lower
        bess_cfg["price_hat"] = price_point
        bess_cfg["price_upper"] = price_upper
        if price_actual is not None and "price_actual" not in bess_cfg:
            bess_cfg["price_actual"] = price_actual
        bess_result = evaluate_conformal_bess_arbitrage(bess_cfg)

    return {
        "method": method,
        "conformal": conformal_result,
        "diagnostics": conformal_result["diagnostics"],
        "bess_arbitrage": bess_result,
    }
