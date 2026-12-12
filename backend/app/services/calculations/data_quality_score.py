"""Pure calculation module for continuous time-series data-quality scoring (P18).

Evaluates numeric energy time series for missingness, timestamp gaps, robust
MAD/IQR spikes, stuck-sensor runs, and physical bound violations, returning a
deterministic 0-100 composite score, grade, and structured issue list.

Pure function: no DB access, no network/file I/O, dict in / dict out.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

_DEFAULT_STUCK_RUN_THRESHOLD = 6
_DEFAULT_SPIKE_Z_THRESHOLD = 4.5
_MAD_SCALE_FACTOR = 0.6744897501960817  # Phi^-1(0.75)
_IQR_SCALE_FACTOR = 1.3489795003921634  # 2 * Phi^-1(0.75)
_MEAN_AD_SCALE_FACTOR = 1.2533141373155001  # sqrt(pi / 2)


def _parse_numeric(raw: Any) -> float | None:
    """Convert a raw value to a finite float, or None if missing/non-finite."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        val = float(raw)
        return val if math.isfinite(val) else None
    if isinstance(raw, str):
        cleaned = raw.strip()
        if not cleaned or cleaned.lower() in {"nan", "none", "null", "na", "n/a", ""}:
            return None
        try:
            val = float(cleaned)
        except ValueError:
            return None
        return val if math.isfinite(val) else None
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    return val if math.isfinite(val) else None


def _parse_timestamp(raw: Any) -> datetime | None:
    """Parse an ISO timestamp string or datetime into a UTC-aware datetime."""
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw.replace(tzinfo=UTC) if raw.tzinfo is None else raw.astimezone(UTC)
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return None
        normalized = text.replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(normalized)
        except ValueError:
            return None
        return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    return None


def _quantile(sorted_vals: list[float], q: float) -> float:
    """Linear-interpolated quantile on a non-empty sorted float list."""
    n = len(sorted_vals)
    if n == 1:
        return sorted_vals[0]
    pos = q * (n - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return sorted_vals[lo]
    frac = pos - lo
    return sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac


def _count_spikes(finite_values: list[float], z_threshold: float) -> int:
    """Detect outliers using robust MAD with IQR and MeanAD fallbacks."""
    if len(finite_values) < 4:
        return 0

    med = statistics.median(finite_values)
    abs_devs = [abs(x - med) for x in finite_values]
    mad = statistics.median(abs_devs)

    if mad > 0.0:
        return sum(
            1 for dev in abs_devs if (_MAD_SCALE_FACTOR * dev / mad) > z_threshold
        )

    sorted_vals = sorted(finite_values)
    q1 = _quantile(sorted_vals, 0.25)
    q3 = _quantile(sorted_vals, 0.75)
    iqr = q3 - q1
    if iqr > 0.0:
        sigma = iqr / _IQR_SCALE_FACTOR
        return sum(1 for dev in abs_devs if (dev / sigma) > z_threshold)

    # Both MAD and IQR are 0 (e.g. >75% identical values with isolated spikes).
    mean_ad = sum(abs_devs) / len(abs_devs)
    if mean_ad <= 0.0:
        return 0
    sigma_fallback = _MEAN_AD_SCALE_FACTOR * mean_ad
    return sum(1 for dev in abs_devs if (dev / sigma_fallback) > z_threshold)


def _count_stuck_runs(
    parsed_values: list[float | None],
    threshold: int,
) -> tuple[int, int]:
    """Count runs of >= threshold consecutive identical finite non-zero values."""
    stuck_run_count = 0
    stuck_points = 0
    run_val: float | None = None
    run_len = 0

    def _flush() -> None:
        nonlocal stuck_run_count, stuck_points
        if run_val is not None and run_len >= threshold:
            stuck_run_count += 1
            stuck_points += run_len

    for val in parsed_values:
        if val is None or val == 0.0:
            _flush()
            run_val = None
            run_len = 0
            continue

        if run_val is not None and math.isclose(
            val, run_val, rel_tol=1e-9, abs_tol=1e-12
        ):
            run_len += 1
        else:
            _flush()
            run_val = val
            run_len = 1

    _flush()
    return stuck_run_count, stuck_points


def _count_timestamp_gaps(
    timestamps: Sequence[Any] | None,
    expected_interval_minutes: float | None,
) -> tuple[int, float | None, float | None]:
    """Return (gap_count, inferred_interval_minutes, max_gap_minutes)."""
    if not timestamps or len(timestamps) < 2:
        return 0, expected_interval_minutes, None

    parsed_ts = [dt for raw in timestamps if (dt := _parse_timestamp(raw)) is not None]
    if len(parsed_ts) < 2:
        return 0, expected_interval_minutes, None

    deltas_min = [
        (right - left).total_seconds() / 60.0
        for left, right in zip(parsed_ts, parsed_ts[1:], strict=False)
        if right > left
    ]
    if not deltas_min:
        return 0, expected_interval_minutes, None

    if expected_interval_minutes is not None and expected_interval_minutes > 0.0:
        interval = float(expected_interval_minutes)
    else:
        interval = float(statistics.median(deltas_min))

    if interval <= 0.0:
        return 0, None, None

    gap_cutoff = interval * 1.5
    gaps = [delta for delta in deltas_min if delta > gap_cutoff]
    max_gap = round(max(gaps), 2) if gaps else None
    return len(gaps), round(interval, 2), max_gap


def score_to_grade(score: float) -> str:
    """Map a 0-100 quality score to a discrete quality grade."""
    if score >= 90.0:
        return "excellent"
    if score >= 75.0:
        return "good"
    if score >= 55.0:
        return "fair"
    return "poor"


def compute_data_quality_score(payload: dict[str, Any]) -> dict[str, Any]:
    """Compute continuous data-quality metrics, score, grade, and issues.

    Args:
        payload: Dictionary with:
            - values: Sequence of numeric / None / NaN values (required)
            - timestamps: Optional sequence of ISO strings or datetimes
            - expected_interval_minutes: Optional expected sampling cadence
            - min_bound: Optional lower physical bound
            - max_bound: Optional upper physical bound
            - stuck_run_threshold: Consecutive identical non-zero threshold (default 6)
            - spike_z_threshold: Robust outlier z-score cutoff (default 4.5)
            - column_name: Optional column label included in issue entries

    Returns:
        Deterministic dictionary with metrics, quality_score (0.0-100.0),
        grade ("excellent" | "good" | "fair" | "poor"), and issues list.
    """
    raw_values = payload.get("values")
    if raw_values is None:
        raw_values = []
    values_seq: Sequence[Any] = (
        raw_values
        if isinstance(raw_values, Sequence) and not isinstance(raw_values, (str, bytes))
        else list(raw_values)
    )

    timestamps = payload.get("timestamps")
    column_name = payload.get("column_name")
    col_prefix = (
        f"{column_name}: " if isinstance(column_name, str) and column_name else ""
    )

    raw_expected = payload.get("expected_interval_minutes")
    expected_interval: float | None = (
        float(raw_expected)
        if isinstance(raw_expected, (int, float))
        and not isinstance(raw_expected, bool)
        and math.isfinite(float(raw_expected))
        and float(raw_expected) > 0.0
        else None
    )

    raw_min = payload.get("min_bound")
    min_bound: float | None = (
        float(raw_min)
        if isinstance(raw_min, (int, float))
        and not isinstance(raw_min, bool)
        and math.isfinite(float(raw_min))
        else None
    )
    raw_max = payload.get("max_bound")
    max_bound: float | None = (
        float(raw_max)
        if isinstance(raw_max, (int, float))
        and not isinstance(raw_max, bool)
        and math.isfinite(float(raw_max))
        else None
    )

    raw_stuck = payload.get("stuck_run_threshold", _DEFAULT_STUCK_RUN_THRESHOLD)
    stuck_threshold = (
        max(2, int(raw_stuck))
        if isinstance(raw_stuck, int) and not isinstance(raw_stuck, bool)
        else _DEFAULT_STUCK_RUN_THRESHOLD
    )

    raw_spike = payload.get("spike_z_threshold", _DEFAULT_SPIKE_Z_THRESHOLD)
    spike_z_threshold = (
        float(raw_spike)
        if isinstance(raw_spike, (int, float))
        and not isinstance(raw_spike, bool)
        and math.isfinite(float(raw_spike))
        and float(raw_spike) > 0.0
        else _DEFAULT_SPIKE_Z_THRESHOLD
    )

    total_points = len(values_seq)
    if total_points == 0:
        issue: dict[str, Any] = {
            "code": "empty_series",
            "severity": "critical",
            "count": 0,
            "message": f"{col_prefix}Series contains no data points.",
        }
        if isinstance(column_name, str) and column_name:
            issue["column"] = column_name
        return {
            "total_points": 0,
            "missing_count": 0,
            "missing_pct": 0.0,
            "gap_count": 0,
            "spike_count": 0,
            "stuck_run_count": 0,
            "stuck_points": 0,
            "out_of_bounds_count": 0,
            "quality_score": 0.0,
            "grade": "poor",
            "issues": [issue],
        }

    parsed_values: list[float | None] = [_parse_numeric(v) for v in values_seq]
    finite_values = [v for v in parsed_values if v is not None]
    missing_count = total_points - len(finite_values)
    missing_pct = round((missing_count / total_points) * 100.0, 2)

    gap_count, inferred_interval, max_gap_minutes = _count_timestamp_gaps(
        timestamps
        if isinstance(timestamps, Sequence) and not isinstance(timestamps, (str, bytes))
        else None,
        expected_interval,
    )
    spike_count = _count_spikes(finite_values, spike_z_threshold)
    stuck_run_count, stuck_points = _count_stuck_runs(parsed_values, stuck_threshold)

    out_of_bounds_count = 0
    if min_bound is not None or max_bound is not None:
        for v in finite_values:
            if (min_bound is not None and v < min_bound) or (
                max_bound is not None and v > max_bound
            ):
                out_of_bounds_count += 1

    issues: list[dict[str, Any]] = []

    def _add_issue(code: str, severity: str, count: int, message: str) -> None:
        entry: dict[str, Any] = {
            "code": code,
            "severity": severity,
            "count": count,
            "message": f"{col_prefix}{message}",
        }
        if isinstance(column_name, str) and column_name:
            entry["column"] = column_name
        issues.append(entry)

    if len(finite_values) == 0:
        _add_issue(
            "all_missing",
            "critical",
            missing_count,
            f"All {total_points} values are missing or non-finite.",
        )
        return {
            "total_points": total_points,
            "missing_count": missing_count,
            "missing_pct": 100.0,
            "gap_count": gap_count,
            "spike_count": 0,
            "stuck_run_count": 0,
            "stuck_points": 0,
            "out_of_bounds_count": 0,
            "quality_score": 0.0,
            "grade": "poor",
            "issues": issues,
        }

    if missing_count > 0:
        sev = (
            "critical"
            if missing_pct >= 15.0
            else "warning"
            if missing_pct >= 2.0
            else "info"
        )
        _add_issue(
            "missing_values",
            sev,
            missing_count,
            f"{missing_count} missing or non-finite values ({missing_pct:.2f}%).",
        )

    if gap_count > 0:
        gap_detail = (
            f" (expected {inferred_interval:g} min, max gap {max_gap_minutes:g} min)"
            if inferred_interval is not None and max_gap_minutes is not None
            else ""
        )
        sev = "critical" if gap_count >= 5 else "warning"
        _add_issue(
            "timestamp_gaps",
            sev,
            gap_count,
            f"{gap_count} timestamp gap(s) exceeding 1.5x expected interval{gap_detail}.",
        )

    if spike_count > 0:
        spike_pct = (spike_count / len(finite_values)) * 100.0
        sev = "critical" if spike_pct >= 5.0 else "warning"
        _add_issue(
            "spikes",
            sev,
            spike_count,
            f"{spike_count} statistical spike(s) detected (z > {spike_z_threshold:g}).",
        )

    if stuck_run_count > 0:
        stuck_pct = (stuck_points / total_points) * 100.0
        sev = "critical" if stuck_pct >= 20.0 else "warning"
        _add_issue(
            "stuck_sensor",
            sev,
            stuck_points,
            f"{stuck_run_count} stuck-sensor run(s) totaling {stuck_points} points (>= {stuck_threshold} identical values).",
        )

    if out_of_bounds_count > 0:
        oob_pct = (out_of_bounds_count / len(finite_values)) * 100.0
        sev = "critical" if oob_pct >= 5.0 else "warning"
        _add_issue(
            "out_of_bounds",
            sev,
            out_of_bounds_count,
            f"{out_of_bounds_count} value(s) outside physical bounds [{min_bound}, {max_bound}].",
        )

    # Weighted composite score in [0.0, 100.0]
    missing_ratio = missing_count / total_points
    gap_ratio = gap_count / max(1, total_points - 1)
    spike_ratio = spike_count / len(finite_values)
    stuck_ratio = stuck_points / total_points
    oob_ratio = out_of_bounds_count / len(finite_values)

    missing_penalty = min(45.0, missing_ratio * 120.0)
    gap_penalty = (
        min(25.0, gap_ratio * 150.0 + min(6.0, gap_count * 1.5))
        if gap_count > 0
        else 0.0
    )
    spike_penalty = (
        min(20.0, spike_ratio * 120.0 + min(5.0, spike_count * 1.25))
        if spike_count > 0
        else 0.0
    )
    stuck_penalty = (
        min(35.0, stuck_ratio * 65.0 + min(8.0, stuck_run_count * 3.0))
        if stuck_run_count > 0
        else 0.0
    )
    oob_penalty = (
        min(25.0, oob_ratio * 100.0 + min(6.0, out_of_bounds_count * 1.5))
        if out_of_bounds_count > 0
        else 0.0
    )

    raw_score = (
        100.0
        - missing_penalty
        - gap_penalty
        - spike_penalty
        - stuck_penalty
        - oob_penalty
    )
    quality_score = round(max(0.0, min(100.0, raw_score)), 2)
    grade = score_to_grade(quality_score)

    return {
        "total_points": total_points,
        "missing_count": missing_count,
        "missing_pct": missing_pct,
        "gap_count": gap_count,
        "spike_count": spike_count,
        "stuck_run_count": stuck_run_count,
        "stuck_points": stuck_points,
        "out_of_bounds_count": out_of_bounds_count,
        "quality_score": quality_score,
        "grade": grade,
        "issues": issues,
    }
