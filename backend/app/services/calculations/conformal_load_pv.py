"""Online drift-adaptive conformal calibration for PV generation and electric load.

Pure calculation module (no database access, no network calls, no I/O).
All public entry points are deterministic and follow the dict-in / dict-out
contract using Python standard-library numerics (``math.fsum``) plus sibling
pure UQ scoring primitives from ``probabilistic_uq``.

Implements three prediction-interval calibration strategies over an identical
out-of-sample evaluation suffix ``[calibration_window:]``:
  1. ``static_split`` — fixed split-conformal baseline fitted once on
     ``[0:calibration_window]``.
  2. ``online_aci`` — Online Adaptive Conformal Inference (ACI) with fixed step
     size ``gamma_base`` and rolling residual buffer (EnbPI).
  3. ``drift_coupled_aci`` — Online ACI coupled to rolling residual Population
     Stability Index (PSI) drift detection, boosting step size ``gamma_t`` and
     accelerating residual recency adaptation under ``warning`` or ``drift``.

Hard energy-domain physics constraints are enforced at every timestep:
  - PV nighttime collapse: when ``clear_sky_kw[t] <= 1e-12``, prediction bounds
    collapse to exact ``[0.0, 0.0]``.
  - PV clear-sky ceiling and non-negativity:
    ``0.0 <= lower[t] <= point_clamped[t] <= upper[t] <= clear_sky_kw[t]``.
  - Load non-negativity: ``0.0 <= lower[t] <= point[t] <= upper[t]``.
  - Zero quantile crossings verified on every strategy via
    ``probabilistic_uq.detect_quantile_crossings``.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Literal, Protocol

from app.services.calculations.probabilistic_uq import (
    compute_crps_from_quantiles,
    compute_interval_metrics,
    compute_pinball_loss,
    detect_quantile_crossings,
)

_NIGHT_EPS: float = 1e-12
_MIN_HORIZON: int = 24
_MAX_HORIZON: int = 720
_MIN_CALIBRATION_WINDOW: int = 12
_MIN_ENBPI_WINDOW: int = 8
_PSI_BINS: int = 10
_ROLLING_PICP_WINDOW: int = 24


class _PsiCallable(Protocol):
    def __call__(
        self,
        reference: list[float],
        current: list[float],
        *,
        bins: int = 10,
    ) -> float: ...


# ---------------------------------------------------------------------------
# Pure validation & numerical helpers
# ---------------------------------------------------------------------------


def _require_finite_float(
    value: object,
    name: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_min: bool = False,
    strict_max: bool = False,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number, got {value!r}")
    parsed = float(value)
    if not math.isfinite(parsed):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if min_value is not None:
        if (strict_min and parsed <= min_value) or (
            not strict_min and parsed < min_value
        ):
            op = ">" if strict_min else ">="
            raise ValueError(f"{name} must be {op} {min_value}, got {parsed}")
    if max_value is not None:
        if (strict_max and parsed >= max_value) or (
            not strict_max and parsed > max_value
        ):
            op = "<" if strict_max else "<="
            raise ValueError(f"{name} must be {op} {max_value}, got {parsed}")
    return parsed


def _require_int(
    value: object,
    name: str,
    *,
    min_value: int | None = None,
    max_value: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer, got {value!r}")
    if min_value is not None and value < min_value:
        raise ValueError(f"{name} must be >= {min_value}, got {value}")
    if max_value is not None and value > max_value:
        raise ValueError(f"{name} must be <= {max_value}, got {value}")
    return value


def _require_non_negative_series(raw: object, name: str) -> list[float]:
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        raise ValueError(f"{name} must be a sequence of numbers")
    out: list[float] = []
    for idx, item in enumerate(raw):
        val = _require_finite_float(item, f"{name}[{idx}]", min_value=0.0)
        out.append(val)
    return out


def _pure_population_stability_index(
    reference: list[float],
    current: list[float],
    *,
    bins: int = _PSI_BINS,
) -> float:
    """Compute Population Stability Index (PSI) between two residual samples."""
    if isinstance(bins, bool) or not isinstance(bins, int) or bins < 1:
        raise ValueError(f"bins must be a positive integer, got {bins!r}")
    if not reference or not current:
        return 0.0

    lo = min(min(reference), min(current))
    hi = max(max(reference), max(current))
    if hi == lo:
        return 0.0

    span = hi - lo
    ref_counts = [0] * bins
    cur_counts = [0] * bins
    if math.isfinite(span) and span > 0.0:
        width = span / bins
        if width > 0.0:
            for val in reference:
                idx = max(0, min(int((val - lo) / width), bins - 1))
                ref_counts[idx] += 1
            for val in current:
                idx = max(0, min(int((val - lo) / width), bins - 1))
                cur_counts[idx] += 1
        else:
            for val in reference:
                idx = max(0, min(int(((val - lo) / span) * bins), bins - 1))
                ref_counts[idx] += 1
            for val in current:
                idx = max(0, min(int(((val - lo) / span) * bins), bins - 1))
                cur_counts[idx] += 1
    else:
        half_lo = lo * 0.5
        half_width = (hi * 0.5 - half_lo) / bins
        for val in reference:
            idx = max(0, min(int((val * 0.5 - half_lo) / half_width), bins - 1))
            ref_counts[idx] += 1
        for val in current:
            idx = max(0, min(int((val * 0.5 - half_lo) / half_width), bins - 1))
            cur_counts[idx] += 1

    n_ref = len(reference)
    n_cur = len(current)
    terms: list[float] = []
    for ref_c, cur_c in zip(ref_counts, cur_counts, strict=True):
        ref_pct = max(ref_c / n_ref, 1e-6)
        cur_pct = max(cur_c / n_cur, 1e-6)
        terms.append((cur_pct - ref_pct) * math.log(cur_pct / ref_pct))
    return round(math.fsum(terms), 4)


def _pure_drift_verdict(psi: float) -> str:
    """Classify PSI into stable / warning / drift bands."""
    if not math.isfinite(psi):
        raise ValueError(f"psi must be finite, got {psi!r}")
    if psi < 0.1:
        return "stable"
    if psi < 0.25:
        return "warning"
    return "drift"


def _finite_sample_conformal_quantile(
    scores: Sequence[float],
    alpha_level: float,
) -> float:
    """Finite-sample conformal quantile with bounded conservative expansion."""
    if not scores:
        return 0.0
    ordered = sorted(scores)
    n = len(ordered)
    if alpha_level <= 0.0:
        # Conservative expansion when online miscoverage target drops below 0
        boost = 1.0 + min(0.75, abs(alpha_level) * 2.5)
        return ordered[-1] * boost
    if alpha_level >= 1.0:
        return 0.0
    rank = math.ceil((1.0 - alpha_level) * (n + 1))
    idx = max(0, min(rank - 1, n - 1))
    return ordered[idx]


def _enforce_physics_interval(
    point: float,
    radius: float,
    *,
    series_kind: Literal["pv", "load"],
    clear_sky: float | None,
) -> tuple[float, float, float]:
    """Project (point +/- radius) onto hard non-negative / clear-sky bounds."""
    safe_radius = max(0.0, radius)
    if series_kind == "pv" and clear_sky is not None:
        if clear_sky <= _NIGHT_EPS:
            return 0.0, 0.0, 0.0
        clamped_point = min(max(point, 0.0), clear_sky)
        lower = max(0.0, clamped_point - safe_radius)
        upper = min(clear_sky, clamped_point + safe_radius)
        lower = min(lower, clamped_point)
        upper = max(upper, clamped_point)
        return lower, clamped_point, upper

    clamped_point = max(0.0, point)
    lower = max(0.0, clamped_point - safe_radius)
    upper = max(clamped_point, clamped_point + safe_radius)
    lower = min(lower, clamped_point)
    return lower, clamped_point, upper


def _max_miss_streak(covered: Sequence[bool]) -> int:
    longest = 0
    current = 0
    for ok in covered:
        if ok:
            current = 0
        else:
            current += 1
            if current > longest:
                longest = current
    return longest


def _rolling_coverage(covered: Sequence[bool], window: int) -> list[float]:
    out: list[float] = []
    running_hits = 0
    for idx, ok in enumerate(covered):
        if ok:
            running_hits += 1
        if idx >= window and covered[idx - window]:
            running_hits -= 1
        denom = min(idx + 1, window)
        out.append(running_hits / denom)
    return out


def _imbalance_exposure_eur(
    actuals: Sequence[float],
    lower: Sequence[float],
    upper: Sequence[float],
    *,
    dt_hours: float,
    imbalance_price_eur_per_kwh: float,
) -> float:
    unhedged_kw = [
        max(lo - y, 0.0) + max(y - hi, 0.0)
        for y, lo, hi in zip(actuals, lower, upper, strict=True)
    ]
    return math.fsum(unhedged_kw) * dt_hours * imbalance_price_eur_per_kwh


def _score_strategy(
    *,
    name: str,
    actuals: Sequence[float],
    lower: Sequence[float],
    point: Sequence[float],
    upper: Sequence[float],
    alpha_trace: Sequence[float],
    psi_trace: Sequence[float],
    verdict_trace: Sequence[str],
    drift_boost_steps: int,
    alpha: float,
    dt_hours: float,
    imbalance_price_eur_per_kwh: float,
) -> dict[str, Any]:
    interval_metrics = compute_interval_metrics(actuals, lower, upper, alpha=alpha)
    covered = [lo <= y <= hi for y, lo, hi in zip(actuals, lower, upper, strict=True)]
    widths = [hi - lo for lo, hi in zip(lower, upper, strict=True)]
    miss_count = sum(1 for ok in covered if not ok)
    max_streak = _max_miss_streak(covered)
    reserve_headroom_kw = (
        math.fsum(0.5 * w for w in widths) / len(widths) if widths else 0.0
    )
    imbalance_eur = _imbalance_exposure_eur(
        actuals,
        lower,
        upper,
        dt_hours=dt_hours,
        imbalance_price_eur_per_kwh=imbalance_price_eur_per_kwh,
    )

    q_lo = round(alpha / 2.0, 6)
    q_hi = round(1.0 - alpha / 2.0, 6)
    quantile_grid: dict[float | str, Sequence[float]] = {
        q_lo: lower,
        0.5: point,
        q_hi: upper,
    }
    pinball = compute_pinball_loss(actuals, quantile_grid)
    crps = compute_crps_from_quantiles(actuals, quantile_grid)
    crossings = detect_quantile_crossings(quantile_grid)

    ace_val = interval_metrics["ace"]
    abs_ace = abs(ace_val) if ace_val is not None else 0.0

    return {
        "strategy": name,
        "metrics": {
            "picp": interval_metrics["picp"],
            "nominal_coverage": interval_metrics["nominal_coverage"],
            "ace": ace_val,
            "abs_ace": abs_ace,
            "winkler_score": interval_metrics["winkler_score"],
            "mean_width_kw": interval_metrics["mean_width"],
            "pinaw": interval_metrics["pinaw"],
            "mean_pinball_loss": pinball["mean_pinball_loss"],
            "crps": crps["crps"],
            "quantile_crossings_count": crossings["crossing_count"],
            "inverted_interval_count": interval_metrics["inverted_interval_count"],
            "n_samples": interval_metrics["n_samples"],
            "miss_count": miss_count,
            "max_miss_streak": max_streak,
            "conservative_reserve_headroom_kw": reserve_headroom_kw,
            "imbalance_exposure_eur": imbalance_eur,
            "mean_alpha_t": (
                math.fsum(alpha_trace) / len(alpha_trace) if alpha_trace else alpha
            ),
            "drift_boost_steps": drift_boost_steps,
        },
        "series": {
            "lower_kw": list(lower),
            "point_kw": list(point),
            "upper_kw": list(upper),
            "width_kw": widths,
            "covered": covered,
            "alpha_t": list(alpha_trace),
            "rolling_picp": _rolling_coverage(covered, _ROLLING_PICP_WINDOW),
            "psi_trace": list(psi_trace),
            "drift_verdict_trace": list(verdict_trace),
        },
    }


def _compute_baseline_deltas(
    baseline_metrics: Mapping[str, Any],
    candidate_metrics: Mapping[str, Any],
) -> dict[str, Any]:
    base_abs_ace = float(baseline_metrics["abs_ace"] or 0.0)
    cand_abs_ace = float(candidate_metrics["abs_ace"] or 0.0)
    base_winkler = float(baseline_metrics["winkler_score"] or 0.0)
    cand_winkler = float(candidate_metrics["winkler_score"] or 0.0)
    base_pinaw = baseline_metrics["pinaw"]
    cand_pinaw = candidate_metrics["pinaw"]
    base_streak = int(baseline_metrics["max_miss_streak"])
    cand_streak = int(candidate_metrics["max_miss_streak"])
    base_headroom = float(baseline_metrics["conservative_reserve_headroom_kw"])
    cand_headroom = float(candidate_metrics["conservative_reserve_headroom_kw"])
    base_imbalance = float(baseline_metrics["imbalance_exposure_eur"])
    cand_imbalance = float(candidate_metrics["imbalance_exposure_eur"])

    winkler_reduction = base_winkler - cand_winkler
    winkler_reduction_pct = (
        (winkler_reduction / base_winkler) * 100.0 if base_winkler > 0.0 else 0.0
    )
    pinaw_delta = (
        float(cand_pinaw) - float(base_pinaw)
        if base_pinaw is not None and cand_pinaw is not None
        else None
    )

    return {
        "abs_ace_reduction": base_abs_ace - cand_abs_ace,
        "winkler_reduction": winkler_reduction,
        "winkler_reduction_pct": winkler_reduction_pct,
        "pinaw_delta": pinaw_delta,
        "max_miss_streak_reduction": base_streak - cand_streak,
        "conservative_reserve_headroom_kw_delta": cand_headroom - base_headroom,
        "imbalance_exposure_eur_delta": cand_imbalance - base_imbalance,
        "imbalance_exposure_saved_eur": base_imbalance - cand_imbalance,
    }


def _parse_calibration_inputs(payload: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise ValueError("payload must be a mapping")

    raw_kind = payload.get("series_kind", "pv")
    if raw_kind not in ("pv", "load"):
        raise ValueError(f"series_kind must be 'pv' or 'load', got {raw_kind!r}")
    series_kind: Literal["pv", "load"] = raw_kind

    actual_kw = _require_non_negative_series(payload.get("actual_kw"), "actual_kw")
    point_forecast_kw = _require_non_negative_series(
        payload.get("point_forecast_kw"), "point_forecast_kw"
    )
    n_steps = len(actual_kw)
    if n_steps < _MIN_HORIZON or n_steps > _MAX_HORIZON:
        raise ValueError(
            f"actual_kw length must be in [{_MIN_HORIZON}, {_MAX_HORIZON}], got {n_steps}"
        )
    if len(point_forecast_kw) != n_steps:
        raise ValueError(
            f"point_forecast_kw length ({len(point_forecast_kw)}) must match "
            f"actual_kw length ({n_steps})"
        )

    raw_clear_sky = payload.get("clear_sky_kw")
    clear_sky_kw: list[float] | None = None
    if raw_clear_sky is not None:
        clear_sky_kw = _require_non_negative_series(raw_clear_sky, "clear_sky_kw")
        if len(clear_sky_kw) != n_steps:
            raise ValueError(
                f"clear_sky_kw length ({len(clear_sky_kw)}) must match "
                f"actual_kw length ({n_steps})"
            )

    alpha = _require_finite_float(
        payload.get("alpha", 0.10),
        "alpha",
        min_value=0.01,
        max_value=0.5,
        strict_min=True,
        strict_max=True,
    )
    calibration_window = _require_int(
        payload.get(
            "calibration_window", min(48, max(_MIN_CALIBRATION_WINDOW, n_steps // 3))
        ),
        "calibration_window",
        min_value=_MIN_CALIBRATION_WINDOW,
        max_value=n_steps - 1,
    )
    enbpi_window = _require_int(
        payload.get("enbpi_window", min(24, calibration_window)),
        "enbpi_window",
        min_value=_MIN_ENBPI_WINDOW,
        max_value=_MAX_HORIZON,
    )
    gamma_base = _require_finite_float(
        payload.get("gamma_base", 0.05),
        "gamma_base",
        min_value=0.0,
        max_value=0.5,
        strict_min=True,
    )
    gamma_drift_boost = _require_finite_float(
        payload.get("gamma_drift_boost", 0.15),
        "gamma_drift_boost",
        min_value=0.0,
        max_value=0.5,
    )
    imbalance_price_eur_per_kwh = _require_finite_float(
        payload.get("imbalance_price_eur_per_kwh", 0.18),
        "imbalance_price_eur_per_kwh",
        min_value=0.0,
    )
    dt_hours = _require_finite_float(
        payload.get("dt_hours", 1.0),
        "dt_hours",
        min_value=0.0,
        strict_min=True,
    )

    return {
        "series_kind": series_kind,
        "actual_kw": actual_kw,
        "point_forecast_kw": point_forecast_kw,
        "clear_sky_kw": clear_sky_kw,
        "n_steps": n_steps,
        "alpha": alpha,
        "calibration_window": calibration_window,
        "enbpi_window": enbpi_window,
        "gamma_base": gamma_base,
        "gamma_drift_boost": gamma_drift_boost,
        "imbalance_price_eur_per_kwh": imbalance_price_eur_per_kwh,
        "dt_hours": dt_hours,
    }


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def calibrate_online_conformal_load_pv(
    payload: Mapping[str, Any],
    *,
    psi_fn: _PsiCallable | None = None,
    verdict_fn: Callable[[float], str] | None = None,
) -> dict[str, Any]:
    """Run static split-conformal vs online ACI vs drift-coupled ACI calibration.

    Args:
        payload: Calibration configuration and series dict.
        psi_fn: Optional PSI implementation matching ``(ref, cur, *, bins=10)``.
        verdict_fn: Optional PSI drift classifier matching ``(psi) -> str``.

    Returns:
        Deterministic dictionary with per-strategy interval metrics, trajectories,
        explicit baseline deltas vs ``static_split``, and hard physics audit.
    """
    cfg = _parse_calibration_inputs(payload)
    series_kind: Literal["pv", "load"] = cfg["series_kind"]
    actual_kw: list[float] = cfg["actual_kw"]
    point_forecast_kw: list[float] = cfg["point_forecast_kw"]
    clear_sky_kw: list[float] | None = cfg["clear_sky_kw"]
    n_steps: int = cfg["n_steps"]
    alpha: float = cfg["alpha"]
    cal_w: int = cfg["calibration_window"]
    enbpi_w: int = cfg["enbpi_window"]
    gamma_base: float = cfg["gamma_base"]
    gamma_drift_boost: float = cfg["gamma_drift_boost"]
    imbalance_price: float = cfg["imbalance_price_eur_per_kwh"]
    dt_hours: float = cfg["dt_hours"]

    compute_psi = psi_fn or _pure_population_stability_index
    classify_verdict = verdict_fn or _pure_drift_verdict

    # Compute calibration non-conformity scores |y - y_hat_clamped| on [0:cal_w]
    cal_scores_active: list[float] = []
    cal_signed_residuals: list[float] = []
    all_cal_scores: list[float] = []
    for t in range(cal_w):
        cs = clear_sky_kw[t] if clear_sky_kw is not None else None
        _, p_clamped, _ = _enforce_physics_interval(
            point_forecast_kw[t], 0.0, series_kind=series_kind, clear_sky=cs
        )
        y_t = actual_kw[t]
        abs_res = abs(y_t - p_clamped)
        signed_res = p_clamped - y_t
        all_cal_scores.append(abs_res)
        is_night = series_kind == "pv" and cs is not None and cs <= _NIGHT_EPS
        if not is_night:
            cal_scores_active.append(abs_res)
            cal_signed_residuals.append(signed_res)

    if not cal_scores_active:
        cal_scores_active = list(all_cal_scores)
        cal_signed_residuals = [
            point_forecast_kw[t] - actual_kw[t] for t in range(cal_w)
        ]

    # 1. Static Split-Conformal baseline (frozen radius from [0:cal_w])
    static_radius = _finite_sample_conformal_quantile(cal_scores_active, alpha)

    eval_indices = list(range(cal_w, n_steps))
    eval_actuals = [actual_kw[t] for t in eval_indices]
    eval_clear_sky = (
        [clear_sky_kw[t] for t in eval_indices] if clear_sky_kw is not None else None
    )

    static_lo: list[float] = []
    static_pt: list[float] = []
    static_hi: list[float] = []
    static_alpha: list[float] = []
    static_psi: list[float] = []
    static_verdict: list[str] = []

    # 2. Online ACI + rolling EnbPI buffer (fixed gamma_base)
    aci_buffer: list[float] = list(cal_scores_active[-enbpi_w:])
    aci_alpha_t = alpha
    aci_lo: list[float] = []
    aci_pt: list[float] = []
    aci_hi: list[float] = []
    aci_alpha_trace: list[float] = []
    aci_psi_trace: list[float] = []
    aci_verdict_trace: list[str] = []

    # 3. Drift-Coupled ACI (rolling residual PSI boosts gamma_t + sharpens recency)
    drift_buffer: list[float] = list(cal_scores_active[-enbpi_w:])
    drift_signed_buffer: list[float] = list(cal_signed_residuals[-enbpi_w:])
    drift_alpha_t = alpha
    drift_lo: list[float] = []
    drift_pt: list[float] = []
    drift_hi: list[float] = []
    drift_alpha_trace: list[float] = []
    drift_psi_trace: list[float] = []
    drift_verdict_trace: list[str] = []
    drift_boost_steps = 0

    for t in eval_indices:
        y_t = actual_kw[t]
        raw_p = point_forecast_kw[t]
        cs = clear_sky_kw[t] if clear_sky_kw is not None else None
        is_night = series_kind == "pv" and cs is not None and cs <= _NIGHT_EPS

        # --- Strategy 1: Static Split-Conformal ---
        s_lo, s_pt, s_hi = _enforce_physics_interval(
            raw_p, static_radius, series_kind=series_kind, clear_sky=cs
        )
        static_lo.append(s_lo)
        static_pt.append(s_pt)
        static_hi.append(s_hi)
        static_alpha.append(alpha)
        static_psi.append(0.0)
        static_verdict.append("stable")

        # --- Strategy 2: Online ACI ---
        aci_radius = _finite_sample_conformal_quantile(aci_buffer, aci_alpha_t)
        a_lo, a_pt, a_hi = _enforce_physics_interval(
            raw_p, aci_radius, series_kind=series_kind, clear_sky=cs
        )
        aci_lo.append(a_lo)
        aci_pt.append(a_pt)
        aci_hi.append(a_hi)
        aci_alpha_trace.append(aci_alpha_t)
        aci_psi_trace.append(0.0)
        aci_verdict_trace.append("stable")

        # --- Strategy 3: Drift-Coupled ACI ---
        if len(cal_signed_residuals) >= 4 and len(drift_signed_buffer) >= 4:
            step_psi = compute_psi(
                cal_signed_residuals, drift_signed_buffer, bins=_PSI_BINS
            )
            step_verdict = classify_verdict(step_psi)
        else:
            step_psi = 0.0
            step_verdict = "stable"

        if step_verdict in ("warning", "drift"):
            gamma_t = min(0.5, gamma_base + gamma_drift_boost)
            drift_boost_steps += 1
        else:
            gamma_t = gamma_base

        if step_verdict == "drift":
            active_buf = drift_buffer[-max(_MIN_ENBPI_WINDOW, enbpi_w // 2) :]
        else:
            active_buf = drift_buffer

        drift_radius = _finite_sample_conformal_quantile(active_buf, drift_alpha_t)
        d_lo, d_pt, d_hi = _enforce_physics_interval(
            raw_p, drift_radius, series_kind=series_kind, clear_sky=cs
        )
        drift_lo.append(d_lo)
        drift_pt.append(d_pt)
        drift_hi.append(d_hi)
        drift_alpha_trace.append(drift_alpha_t)
        drift_psi_trace.append(step_psi)
        drift_verdict_trace.append(step_verdict)

        # Online post-observation updates (skip PV nighttime trivial zeros so
        # dark hours do not dilute active daytime uncertainty calibration)
        if not is_night:
            abs_res = abs(y_t - a_pt)
            signed_res = a_pt - y_t

            aci_err = 0.0 if (a_lo <= y_t <= a_hi) else 1.0
            aci_alpha_t = min(
                0.95, max(-0.25, aci_alpha_t + gamma_base * (alpha - aci_err))
            )
            aci_buffer.append(abs_res)
            if len(aci_buffer) > enbpi_w:
                del aci_buffer[:-enbpi_w]

            drift_err = 0.0 if (d_lo <= y_t <= d_hi) else 1.0
            drift_alpha_t = min(
                0.95, max(-0.25, drift_alpha_t + gamma_t * (alpha - drift_err))
            )
            drift_buffer.append(abs_res)
            if len(drift_buffer) > enbpi_w:
                del drift_buffer[:-enbpi_w]
            drift_signed_buffer.append(signed_res)
            if len(drift_signed_buffer) > enbpi_w:
                del drift_signed_buffer[:-enbpi_w]

    static_result = _score_strategy(
        name="static_split",
        actuals=eval_actuals,
        lower=static_lo,
        point=static_pt,
        upper=static_hi,
        alpha_trace=static_alpha,
        psi_trace=static_psi,
        verdict_trace=static_verdict,
        drift_boost_steps=0,
        alpha=alpha,
        dt_hours=dt_hours,
        imbalance_price_eur_per_kwh=imbalance_price,
    )
    online_result = _score_strategy(
        name="online_aci",
        actuals=eval_actuals,
        lower=aci_lo,
        point=aci_pt,
        upper=aci_hi,
        alpha_trace=aci_alpha_trace,
        psi_trace=aci_psi_trace,
        verdict_trace=aci_verdict_trace,
        drift_boost_steps=0,
        alpha=alpha,
        dt_hours=dt_hours,
        imbalance_price_eur_per_kwh=imbalance_price,
    )
    drift_result = _score_strategy(
        name="drift_coupled_aci",
        actuals=eval_actuals,
        lower=drift_lo,
        point=drift_pt,
        upper=drift_hi,
        alpha_trace=drift_alpha_trace,
        psi_trace=drift_psi_trace,
        verdict_trace=drift_verdict_trace,
        drift_boost_steps=drift_boost_steps,
        alpha=alpha,
        dt_hours=dt_hours,
        imbalance_price_eur_per_kwh=imbalance_price,
    )

    # Hard physics audit across all 3 strategies on the full test suffix
    all_strategy_bounds = [
        (static_lo, static_hi),
        (aci_lo, aci_hi),
        (drift_lo, drift_hi),
    ]
    nighttime_steps_count = 0
    nighttime_zero_collapse_ok = True
    clear_sky_ceiling_ok = True
    non_negative_ok = True

    for idx in range(len(eval_indices)):
        cs_val = eval_clear_sky[idx] if eval_clear_sky is not None else None
        is_night = series_kind == "pv" and cs_val is not None and cs_val <= _NIGHT_EPS
        if is_night:
            nighttime_steps_count += 1
        for lo_seq, hi_seq in all_strategy_bounds:
            lo_v = lo_seq[idx]
            hi_v = hi_seq[idx]
            if lo_v < 0.0 or hi_v < 0.0:
                non_negative_ok = False
            if is_night and (lo_v != 0.0 or hi_v != 0.0):
                nighttime_zero_collapse_ok = False
            if (
                series_kind == "pv"
                and cs_val is not None
                and hi_v > cs_val + _NIGHT_EPS
            ):
                clear_sky_ceiling_ok = False

    total_crossings = (
        int(static_result["metrics"]["quantile_crossings_count"])
        + int(online_result["metrics"]["quantile_crossings_count"])
        + int(drift_result["metrics"]["quantile_crossings_count"])
    )

    deltas_drift_vs_static = _compute_baseline_deltas(
        static_result["metrics"], drift_result["metrics"]
    )
    deltas_online_vs_static = _compute_baseline_deltas(
        static_result["metrics"], online_result["metrics"]
    )

    eval_signed_active: list[float] = []
    all_eval_signed: list[float] = []
    for idx, t in enumerate(eval_indices):
        cs_val = eval_clear_sky[idx] if eval_clear_sky is not None else None
        is_night = series_kind == "pv" and cs_val is not None and cs_val <= _NIGHT_EPS
        signed_err = static_pt[idx] - actual_kw[t]
        all_eval_signed.append(signed_err)
        if not is_night:
            eval_signed_active.append(signed_err)
    eval_signed_for_psi = eval_signed_active or all_eval_signed
    summary_psi = compute_psi(cal_signed_residuals, eval_signed_for_psi, bins=_PSI_BINS)
    summary_verdict = classify_verdict(summary_psi)

    return {
        "series_kind": series_kind,
        "alpha": alpha,
        "nominal_coverage": 1.0 - alpha,
        "n_total_steps": n_steps,
        "calibration_window": cal_w,
        "enbpi_window": enbpi_w,
        "evaluation_steps": len(eval_indices),
        "evaluation_indices": eval_indices,
        "actual_kw": eval_actuals,
        "clear_sky_kw": eval_clear_sky,
        "strategies": {
            "static_split": static_result,
            "online_aci": online_result,
            "drift_coupled_aci": drift_result,
        },
        "deltas": deltas_drift_vs_static,
        "deltas_by_strategy": {
            "online_aci_vs_static": deltas_online_vs_static,
            "drift_coupled_vs_static": deltas_drift_vs_static,
        },
        "physics_audit": {
            "nighttime_steps_count": nighttime_steps_count,
            "nighttime_zero_collapse_ok": nighttime_zero_collapse_ok,
            "clear_sky_ceiling_ok": clear_sky_ceiling_ok,
            "non_negative_ok": non_negative_ok,
            "quantile_crossings_count": total_crossings,
        },
        "residual_drift_summary": {
            "psi": summary_psi,
            "verdict": summary_verdict,
            "reference_count": len(cal_signed_residuals),
            "current_count": len(eval_signed_for_psi),
        },
    }


def _compute_recovery_latency(
    covered: Sequence[bool],
    *,
    target_lower_band: float,
    recovery_window: int,
) -> int | None:
    """Return post-shift step offset when trailing coverage re-enters target band."""
    n = len(covered)
    if n == 0:
        return None
    eff_window = min(recovery_window, n)
    rolling = _rolling_coverage(covered, eff_window)
    for idx in range(eff_window - 1, n):
        if rolling[idx] >= target_lower_band:
            # Confirm sustained recovery over next 2 steps (or end of suffix)
            check_end = min(n, idx + 3)
            if all(rolling[j] >= target_lower_band for j in range(idx, check_end)):
                return idx + 1
    return None


def simulate_regime_shift_backtest(
    payload: Mapping[str, Any],
    *,
    psi_fn: _PsiCallable | None = None,
    verdict_fn: Callable[[float], str] | None = None,
) -> dict[str, Any]:
    """Inject a deterministic variance/bias regime shift and evaluate recovery.

    Args:
        payload: Base calibration fields plus ``shift_step``,
            ``variance_multiplier``, ``bias_shift_kw``, ``recovery_tolerance``,
            and ``recovery_window``.
        psi_fn: Optional PSI implementation matching ``(ref, cur, *, bins=10)``.
        verdict_fn: Optional PSI drift classifier matching ``(psi) -> str``.

    Returns:
        Full calibration output on the shifted series plus post-shift metrics,
        recovery latencies, and baseline deltas vs ``static_split``.
    """
    cfg = _parse_calibration_inputs(payload)
    n_steps: int = cfg["n_steps"]
    cal_w: int = cfg["calibration_window"]
    series_kind: Literal["pv", "load"] = cfg["series_kind"]
    actual_kw: list[float] = cfg["actual_kw"]
    point_forecast_kw: list[float] = cfg["point_forecast_kw"]
    clear_sky_kw: list[float] | None = cfg["clear_sky_kw"]
    alpha: float = cfg["alpha"]
    dt_hours: float = cfg["dt_hours"]
    imbalance_price: float = cfg["imbalance_price_eur_per_kwh"]

    if n_steps - cal_w < 10:
        raise ValueError(
            "Regime-shift backtest requires at least 10 evaluation steps after calibration_window"
        )

    default_shift = min(n_steps - 9, cal_w + max(1, (n_steps - cal_w) // 3))
    shift_step = _require_int(
        payload.get("shift_step", default_shift),
        "shift_step",
        min_value=cal_w + 1,
        max_value=n_steps - 9,
    )
    variance_multiplier = _require_finite_float(
        payload.get("variance_multiplier", 2.5),
        "variance_multiplier",
        min_value=0.5,
        max_value=10.0,
    )
    bias_shift_kw = _require_finite_float(
        payload.get("bias_shift_kw", 0.0),
        "bias_shift_kw",
        min_value=-10000.0,
        max_value=10000.0,
    )
    recovery_tolerance = _require_finite_float(
        payload.get("recovery_tolerance", 0.05),
        "recovery_tolerance",
        min_value=0.0,
        max_value=0.25,
        strict_min=True,
    )
    recovery_window = _require_int(
        payload.get("recovery_window", 12),
        "recovery_window",
        min_value=4,
        max_value=48,
    )

    shifted_actuals: list[float] = []
    for t in range(n_steps):
        if t < shift_step:
            shifted_actuals.append(actual_kw[t])
            continue
        cs = clear_sky_kw[t] if clear_sky_kw is not None else None
        if series_kind == "pv" and cs is not None and cs <= _NIGHT_EPS:
            shifted_actuals.append(0.0)
            continue
        base_err = actual_kw[t] - point_forecast_kw[t]
        perturbed = (
            point_forecast_kw[t] + base_err * variance_multiplier + bias_shift_kw
        )
        perturbed = max(0.0, perturbed)
        if series_kind == "pv" and cs is not None:
            perturbed = min(cs, perturbed)
        shifted_actuals.append(perturbed)

    shifted_payload = dict(payload)
    shifted_payload["actual_kw"] = shifted_actuals
    calibration = calibrate_online_conformal_load_pv(
        shifted_payload,
        psi_fn=psi_fn,
        verdict_fn=verdict_fn,
    )

    post_offset = shift_step - cal_w
    post_actuals = calibration["actual_kw"][post_offset:]
    target_lower_band = max(0.0, (1.0 - alpha) - recovery_tolerance)

    post_shift_by_strategy: dict[str, dict[str, Any]] = {}
    for strategy_name in ("static_split", "online_aci", "drift_coupled_aci"):
        strat_series = calibration["strategies"][strategy_name]["series"]
        post_lo = strat_series["lower_kw"][post_offset:]
        post_hi = strat_series["upper_kw"][post_offset:]
        post_cov = strat_series["covered"][post_offset:]
        post_metrics = compute_interval_metrics(
            post_actuals, post_lo, post_hi, alpha=alpha
        )
        post_ace = post_metrics["ace"]
        post_imbalance = _imbalance_exposure_eur(
            post_actuals,
            post_lo,
            post_hi,
            dt_hours=dt_hours,
            imbalance_price_eur_per_kwh=imbalance_price,
        )
        rec_latency = _compute_recovery_latency(
            post_cov,
            target_lower_band=target_lower_band,
            recovery_window=recovery_window,
        )
        post_shift_by_strategy[strategy_name] = {
            "post_shift_picp": post_metrics["picp"],
            "post_shift_ace": post_ace,
            "post_shift_abs_ace": abs(post_ace) if post_ace is not None else 0.0,
            "post_shift_winkler": post_metrics["winkler_score"],
            "post_shift_mean_width_kw": post_metrics["mean_width"],
            "post_shift_pinaw": post_metrics["pinaw"],
            "post_shift_imbalance_exposure_eur": post_imbalance,
            "recovery_latency_steps": rec_latency,
            "post_shift_steps": len(post_actuals),
        }

    base_post = post_shift_by_strategy["static_split"]
    drift_post = post_shift_by_strategy["drift_coupled_aci"]
    online_post = post_shift_by_strategy["online_aci"]

    def _post_delta(cand: Mapping[str, Any]) -> dict[str, Any]:
        b_w = float(base_post["post_shift_winkler"] or 0.0)
        c_w = float(cand["post_shift_winkler"] or 0.0)
        w_red = b_w - c_w
        w_pct = (w_red / b_w) * 100.0 if b_w > 0.0 else 0.0
        return {
            "post_shift_abs_ace_reduction": (
                float(base_post["post_shift_abs_ace"])
                - float(cand["post_shift_abs_ace"])
            ),
            "post_shift_winkler_reduction": w_red,
            "post_shift_winkler_reduction_pct": w_pct,
            "post_shift_imbalance_saved_eur": (
                float(base_post["post_shift_imbalance_exposure_eur"])
                - float(cand["post_shift_imbalance_exposure_eur"])
            ),
            "candidate_recovery_latency_steps": cand["recovery_latency_steps"],
            "baseline_recovery_latency_steps": base_post["recovery_latency_steps"],
        }

    return {
        **calibration,
        "shift_config": {
            "shift_step": shift_step,
            "shift_eval_offset": post_offset,
            "variance_multiplier": variance_multiplier,
            "bias_shift_kw": bias_shift_kw,
            "recovery_tolerance": recovery_tolerance,
            "recovery_window": recovery_window,
            "post_shift_steps": len(post_actuals),
        },
        "post_shift": post_shift_by_strategy,
        "post_shift_deltas": _post_delta(drift_post),
        "post_shift_deltas_by_strategy": {
            "online_aci_vs_static": _post_delta(online_post),
            "drift_coupled_vs_static": _post_delta(drift_post),
        },
    }
