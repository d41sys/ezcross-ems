"""Pure calculation module for Forecast Exploratory Data Analysis (EDA).

Performs deterministic profiling of time-series data:
- Timestamp / target / numeric column auto-detection
- Resolution detection
- Time coverage & duration
- Missing values & quality checks
- Outlier detection (IQR)
- Seasonality detection (autocorrelation at 24h and 7d lags)
- Feature correlations against target
- Downsampled preview points for line chart
- Daily overview (mean/min/max per calendar day)
- Target analysis: summary statistics, histogram, hourly & weekly profiles,
  hourly autocorrelation, longest gaps, outlier samples

Calendar features (day, hour, weekday) use the wall-clock time as written in
the data; no timezone conversion is applied.
"""

from __future__ import annotations

import datetime
import math
import sys
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

_DATETIME_SAMPLE_SIZE = 50
_NUMERIC_SAMPLE_SIZE = 200
_DETECTION_THRESHOLD = 0.9
_HISTOGRAM_BINS = 30
_ACF_MAX_LAG_HOURS = 168
_ACF_MIN_SPAN_HOURS = 48
_TOP_GAPS = 5
_TOP_OUTLIER_SAMPLES = 10
_CORRELATION_REL_EPS = 1e-12

_STRPTIME_FORMATS = (
    "%Y-%m-%dT%H:%M:%S%z",
    "%Y-%m-%dT%H:%M:%SZ",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d",
)


def _normalize_zero(val: float) -> float:
    return 0.0 if val == 0.0 else val


def _validate_rows(data: Any) -> Sequence[Mapping[str, Any]]:
    if isinstance(data, (str, bytes)) or not isinstance(data, Sequence):
        raise ValueError("data must be a sequence of row mappings")
    for idx, row in enumerate(data):
        if not isinstance(row, Mapping):
            raise ValueError(f"data[{idx}] must be a mapping")
    return data


def _validate_columns_arg(columns: Any) -> list[str]:
    if isinstance(columns, (str, bytes)) or not isinstance(columns, Sequence):
        raise ValueError("columns must be a sequence of column names")
    out: list[str] = []
    for idx, col in enumerate(columns):
        if not isinstance(col, str):
            raise ValueError(f"columns[{idx}] must be a string")
        out.append(col)
    return out


def _validate_optional_column(column: Any, name: str) -> str | None:
    if column is not None and not isinstance(column, str):
        raise ValueError(f"{name} must be a string or None")
    return column


def parse_wallclock_timestamp(val: Any) -> datetime.datetime | None:
    """Parse a timestamp keeping the offset as written (naive stays naive).

    Numeric values are treated as unix epoch seconds (or milliseconds) in UTC.
    """
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, datetime.datetime):
        return val
    if isinstance(val, (int, float)):
        try:
            num = float(val)
        except OverflowError:
            return None
        if not math.isfinite(num):
            return None
        # Could be unix timestamp in seconds or ms
        if abs(num) > 1e11:
            num = num / 1000.0
        try:
            return datetime.datetime.fromtimestamp(num, tz=datetime.UTC)
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(val, str):
        text = val.strip()
        if not text:
            return None
        try:
            return datetime.datetime.fromisoformat(text)
        except ValueError:
            pass
        normalized = text.replace("+00:00", "Z")
        for fmt in _STRPTIME_FORMATS:
            try:
                return datetime.datetime.strptime(normalized, fmt)
            except ValueError:
                continue
    return None


def _as_utc(dt: datetime.datetime) -> datetime.datetime:
    """Return ``dt`` aware, taking a naive value as UTC (ordering/arithmetic only)."""
    return (
        dt.replace(tzinfo=datetime.UTC)
        if dt.tzinfo is None or dt.utcoffset() is None
        else dt
    )


def parse_finite_float(val: Any) -> float | None:
    """Return ``val`` as a finite float, or None when missing/non-numeric."""
    if val is None or isinstance(val, bool):
        return None
    try:
        out = float(val)
    except (ValueError, TypeError, OverflowError):
        return None
    if not math.isfinite(out):
        return None
    return _normalize_zero(out)


def _non_empty_sample(
    data: Sequence[Mapping[str, Any]], column: str, limit: int
) -> list[Any]:
    sample: list[Any] = []
    for row in data:
        val = row.get(column)
        if val is None or (isinstance(val, str) and not val.strip()):
            continue
        sample.append(val)
        if len(sample) >= limit:
            break
    return sample


def _is_datetime_like(val: Any) -> bool:
    if isinstance(val, datetime.datetime):
        return True
    if not isinstance(val, str) or parse_finite_float(val) is not None:
        # Numbers (and numeric strings such as 20260101) are never timestamps here.
        return False
    return parse_wallclock_timestamp(val) is not None


def detect_timestamp_column(
    data: Sequence[Mapping[str, Any]], columns: Sequence[str]
) -> str | None:
    """First column whose first non-empty values are >=90% parseable datetimes."""
    rows = _validate_rows(data)
    cols = _validate_columns_arg(columns)
    for column in cols:
        sample = _non_empty_sample(rows, column, _DATETIME_SAMPLE_SIZE)
        if sample and sum(map(_is_datetime_like, sample)) >= _DETECTION_THRESHOLD * len(
            sample
        ):
            return column
    return None


def detect_numeric_columns(
    data: Sequence[Mapping[str, Any]],
    columns: Sequence[str],
    exclude: set[str | None],
) -> list[str]:
    """Columns (dataset order) whose first non-empty values are >=90% numeric."""
    rows = _validate_rows(data)
    cols = _validate_columns_arg(columns)
    numeric: list[str] = []
    for column in cols:
        if column in exclude:
            continue
        sample = _non_empty_sample(rows, column, _NUMERIC_SAMPLE_SIZE)
        if not sample:
            continue
        hits = sum(1 for val in sample if parse_finite_float(val) is not None)
        if hits >= _DETECTION_THRESHOLD * len(sample):
            numeric.append(column)
    return numeric


def resolve_forecast_columns(
    data: Sequence[Mapping[str, Any]],
    target_column: str | None,
    timestamp_column: str | None,
    series_id_column: str | None = None,
) -> tuple[str | None, str | None, list[str]]:
    """Resolve ``(target, timestamp, numeric_columns)`` against the dataset.

    A requested column is kept when it exists in the dataset; otherwise the
    timestamp is auto-detected and the target falls back to the first numeric
    non-timestamp column. When detection finds nothing the requested value is
    returned unchanged.
    """
    rows = _validate_rows(data)
    target_col = _validate_optional_column(target_column, "target_column")
    ts_col = _validate_optional_column(timestamp_column, "timestamp_column")
    sid_col = _validate_optional_column(series_id_column, "series_id_column")

    columns = [str(k) for k in rows[0].keys()] if rows else []
    if ts_col not in columns:
        ts_col = detect_timestamp_column(rows, columns) or ts_col
    numeric_columns = detect_numeric_columns(rows, columns, exclude={ts_col, sid_col})
    if target_col not in columns and numeric_columns:
        target_col = numeric_columns[0]
    return target_col, ts_col, numeric_columns


def _format_resolution(seconds: float) -> str:
    if not math.isfinite(seconds) or seconds <= 0:
        return "unknown"
    if abs(seconds - 900) < 60:
        return "15m"
    if abs(seconds - 1800) < 60:
        return "30m"
    if abs(seconds - 3600) < 120:
        return "1h"
    if abs(seconds - 86400) < 1800:
        return "1d"
    if seconds < 3600:
        return f"{int(round(seconds / 60))}m"
    if seconds < 86400:
        return f"{int(round(seconds / 3600))}h"
    return f"{int(round(seconds / 86400))}d"


def _format_duration(start: datetime.datetime, end: datetime.datetime) -> str:
    diff = end - start
    total_hours = max(0.0, diff.total_seconds() / 3600.0)
    total_days = round(total_hours / 24.0)
    if total_days >= 365:
        years = round(total_days / 365.0, 1)
        return f"{years} years"
    if total_days >= 2:
        return f"{int(total_days)} days"
    if total_days == 1:
        return "1 day"
    return f"{int(round(total_hours))} hours"


def _round(val: float, ndigits: int = 4) -> float:
    f = float(val)
    if not math.isfinite(f):
        return 0.0
    return _normalize_zero(round(f, ndigits))


def _round_or_none(val: float, ndigits: int = 4) -> float | None:
    f = float(val)
    if not math.isfinite(f):
        return None
    return _normalize_zero(round(f, ndigits))


def _safe_mean_and_std(vals: np.ndarray) -> tuple[float, float]:
    """Overflow- and cancellation-resistant population mean and std."""
    n = int(vals.size)
    if n == 0:
        return math.nan, math.nan
    scale = float(np.max(np.abs(vals)))
    if scale == 0.0:
        return 0.0, 0.0
    scaled = [float(v) / scale for v in vals]
    mean_s = math.fsum(scaled) / n
    mean = _normalize_zero(mean_s * scale)
    diffs_s = [v - mean_s for v in scaled]
    d_scale = max(abs(d) for d in diffs_s)
    if d_scale == 0.0:
        return mean, 0.0
    var_s = math.fsum((d / d_scale) ** 2 for d in diffs_s) / n
    std = _normalize_zero((math.sqrt(var_s) * d_scale) * scale)
    return mean, std


def _safe_percentiles(vals: np.ndarray, quantiles: Sequence[float]) -> list[float]:
    """Compute percentiles without overflow on extreme float ranges."""
    if vals.size == 0:
        return [math.nan for _ in quantiles]
    scale = float(np.max(np.abs(vals)))
    if scale == 0.0:
        return [0.0 for _ in quantiles]
    scaled_pct = np.percentile(vals / scale, quantiles)
    return [_normalize_zero(float(p) * scale) for p in scaled_pct]


def _safe_histogram(vals: np.ndarray, bins: int) -> tuple[list[int], list[float]]:
    """Compute histogram counts/edges without overflow on extreme float ranges."""
    vmin = float(vals.min())
    vmax = float(vals.max())
    if math.isfinite(vmax - vmin):
        try:
            counts, edges = np.histogram(vals, bins=bins)
            return [int(c) for c in counts], [_round(float(e)) for e in edges]
        except ValueError:
            # Degenerate or narrow large-float range cannot form `bins` distinct
            # float64 intervals (e.g., constant 1e16/1.5e308 or [1e16, 1e16+2]).
            return [int(vals.size)], [_round(vmin), _round(vmax)]
    scale = max(abs(vmin), abs(vmax))
    counts, scaled_edges = np.histogram(vals / scale, bins=bins)
    return [int(c) for c in counts], [_round(float(e) * scale) for e in scaled_edges]


def _safe_pearson(x: np.ndarray, y: np.ndarray) -> float:
    """Overflow-resistant Pearson correlation clamped to [-1.0, 1.0]."""
    n = int(x.size)
    if n < 2 or int(y.size) != n:
        return 0.0
    sx_raw = float(np.max(np.abs(x)))
    sy_raw = float(np.max(np.abs(y)))
    if sx_raw == 0.0 or sy_raw == 0.0:
        return 0.0
    xs = [float(v) / sx_raw for v in x]
    ys = [float(v) / sy_raw for v in y]
    mx = math.fsum(xs) / n
    my = math.fsum(ys) / n
    cx = [v - mx for v in xs]
    cy = [v - my for v in ys]
    dx = max(abs(v) for v in cx)
    dy = max(abs(v) for v in cy)
    if dx <= _CORRELATION_REL_EPS or dy <= _CORRELATION_REL_EPS:
        return 0.0
    ux = [v / dx for v in cx]
    uy = [v / dy for v in cy]
    nx = math.sqrt(math.fsum(v * v for v in ux))
    ny = math.sqrt(math.fsum(v * v for v in uy))
    denom = nx * ny
    if denom <= 0.0 or not math.isfinite(denom):
        return 0.0
    corr = math.fsum(a * b for a, b in zip(ux, uy, strict=True)) / denom
    if not math.isfinite(corr):
        return 0.0
    return _normalize_zero(max(-1.0, min(1.0, corr)))


def _group_means(keys: np.ndarray, values: np.ndarray, size: int) -> np.ndarray:
    """Mean of ``values`` per integer key in ``[0, size)``; NaN for empty keys."""
    means = np.full(size, np.nan, dtype=float)
    if values.size == 0 or size <= 0:
        return means
    buckets: dict[int, list[float]] = {}
    for key, val in zip(keys.tolist(), values.tolist(), strict=True):
        if 0 <= key < size:
            buckets.setdefault(key, []).append(val)
    for idx, bucket in buckets.items():
        scale = max(abs(v) for v in bucket)
        if scale == 0.0:
            means[idx] = 0.0
        else:
            mean_val = (math.fsum(v / scale for v in bucket) / len(bucket)) * scale
            means[idx] = _normalize_zero(mean_val)
    return means


def _daily_overview(
    day_ordinals: np.ndarray,
    values: np.ndarray,
    valid: np.ndarray,
) -> list[dict[str, Any]]:
    first = int(day_ordinals.min())
    n_days = int(day_ordinals.max()) - first + 1
    keys = day_ordinals[valid] - first
    vals = values[valid]
    means = _group_means(keys, vals, n_days)
    mins = np.full(n_days, np.inf)
    maxs = np.full(n_days, -np.inf)
    if vals.size > 0:
        np.minimum.at(mins, keys, vals)
        np.maximum.at(maxs, keys, vals)
    mins[np.isinf(mins)] = np.nan
    maxs[np.isinf(maxs)] = np.nan
    return [
        {
            "date": datetime.date.fromordinal(first + i).isoformat(),
            "mean": _round_or_none(float(means[i])),
            "min": _round_or_none(float(mins[i])),
            "max": _round_or_none(float(maxs[i])),
        }
        for i in range(n_days)
    ]


def _hourly_profile(
    hours: np.ndarray, weekdays: np.ndarray, vals: np.ndarray
) -> list[dict[str, Any]]:
    weekend = weekdays >= 5
    weekday_means = _group_means(hours[~weekend], vals[~weekend], 24)
    weekend_means = _group_means(hours[weekend], vals[weekend], 24)
    order = np.argsort(hours, kind="stable")
    groups = np.split(vals[order], np.cumsum(np.bincount(hours, minlength=24))[:-1])
    profile: list[dict[str, Any]] = []
    for hour, group in enumerate(groups):
        if group.size == 0:
            p10, p90 = math.nan, math.nan
        else:
            p10, p90 = _safe_percentiles(group, (10.0, 90.0))
        profile.append(
            {
                "hour": hour,
                "weekday_mean": _round_or_none(float(weekday_means[hour])),
                "weekend_mean": _round_or_none(float(weekend_means[hour])),
                "p10": _round_or_none(p10),
                "p90": _round_or_none(p90),
            }
        )
    return profile


def _hourly_acf(
    epoch_seconds: np.ndarray, vals: np.ndarray, median_step: float
) -> list[dict[str, float]]:
    """Pearson autocorrelation on a regular grid (1h, or the native step if coarser)."""
    if epoch_seconds.size < 2 or not math.isfinite(median_step):
        return []
    step_hours = max(1.0, median_step / 3600.0)
    step_seconds = step_hours * 3600.0
    if not math.isfinite(step_seconds) or step_seconds <= 0.0:
        return []
    span_seconds = float(epoch_seconds.max() - epoch_seconds.min())
    if not math.isfinite(span_seconds):
        return []
    bins = np.floor((epoch_seconds - epoch_seconds.min()) / step_seconds).astype(
        np.int64
    )
    n_bins = int(bins.max()) + 1
    if n_bins <= 0 or n_bins * step_hours < _ACF_MIN_SPAN_HOURS:
        return []
    grid = _group_means(bins, vals, n_bins)
    present = ~np.isnan(grid)
    max_lag = min(int(_ACF_MAX_LAG_HOURS // step_hours), n_bins // 2)
    acf: list[dict[str, float]] = []
    for lag in range(1, max_lag + 1):
        pairs = present[:-lag] & present[lag:]
        value = 0.0
        if int(pairs.sum()) >= 3:
            x = grid[:-lag][pairs]
            y = grid[lag:][pairs]
            value = _safe_pearson(x, y)
        acf.append({"lag_hours": _round(lag * step_hours, 4), "value": _round(value)})
    return acf


def _target_analysis(
    timestamps: list[datetime.datetime],
    values: np.ndarray,
    valid: np.ndarray,
    day_ordinals: np.ndarray,
    median_step: float,
    gap_intervals: list[tuple[float, int]],
    outlier_bounds: tuple[float, float],
    outlier_count: int,
) -> dict[str, Any]:
    vals = values[valid]
    count = int(vals.size)
    mean_val, std_val = _safe_mean_and_std(vals)
    p05, p25, p50, p75, p95 = _safe_percentiles(vals, (5.0, 25.0, 50.0, 75.0, 95.0))
    hist_counts, hist_edges = _safe_histogram(vals, bins=_HISTOGRAM_BINS)

    hours_all = np.fromiter(
        (ts.hour for ts in timestamps), dtype=np.int64, count=len(timestamps)
    )
    hours = hours_all[valid]
    # date.toordinal() == 1 is a Monday, so weekday() == (ordinal + 6) % 7
    weekdays = (day_ordinals[valid] + 6) % 7

    cell_means = _group_means(weekdays * 24 + hours, vals, 168)
    weekly_heatmap = [
        {
            "weekday": cell // 24,
            "hour": cell % 24,
            "mean": _round_or_none(float(cell_means[cell])),
        }
        for cell in range(168)
    ]

    epoch_all = np.fromiter(
        (ts.timestamp() for ts in timestamps), dtype=float, count=len(timestamps)
    )

    longest_gaps = sorted(gap_intervals, key=lambda g: g[0], reverse=True)[:_TOP_GAPS]
    low_bound, high_bound = outlier_bounds
    outlier_samples: list[dict[str, Any]] = []
    if outlier_count:
        valid_idx = np.flatnonzero(valid)
        scale = max(float(np.max(np.abs(vals))), abs(low_bound), abs(high_bound), 1.0)
        vals_s = vals / scale
        low_s = low_bound / scale
        high_s = high_bound / scale
        distance = np.maximum(low_s - vals_s, vals_s - high_s)
        outside = np.flatnonzero(distance > 0)
        top = outside[np.argsort(-distance[outside], kind="stable")][
            :_TOP_OUTLIER_SAMPLES
        ]
        outlier_samples = [
            {
                "timestamp": timestamps[int(valid_idx[i])].isoformat(),
                "value": _round(float(vals[i])),
            }
            for i in top
        ]

    return {
        "summary": {
            "count": count,
            "mean": _round(mean_val),
            "std": _round(std_val),
            "min": _round(float(vals.min())),
            "p05": _round(p05),
            "p25": _round(p25),
            "p50": _round(p50),
            "p75": _round(p75),
            "p95": _round(p95),
            "max": _round(float(vals.max())),
            "zero_share": _round(np.count_nonzero(vals == 0.0) / count),
            "negative_count": int(np.count_nonzero(vals < 0.0)),
        },
        "histogram": {
            "edges": hist_edges,
            "counts": hist_counts,
        },
        "hourly_profile": _hourly_profile(hours, weekdays, vals),
        "weekly_heatmap": weekly_heatmap,
        "acf": _hourly_acf(epoch_all[valid], vals, median_step),
        "gaps": {
            "count": len(gap_intervals),
            "longest": [
                {
                    "start": timestamps[i - 1].isoformat(),
                    "end": timestamps[i].isoformat(),
                    "hours": _round(diff / 3600.0, 2),
                }
                for diff, i in longest_gaps
            ],
        },
        "outliers": {
            "count": outlier_count,
            "low_bound": _round(low_bound),
            "high_bound": _round(high_bound),
            "samples": outlier_samples,
        },
    }


def calculate_forecast_eda(
    data: Sequence[Mapping[str, Any]],
    target_column: str | None,
    timestamp_column: str | None,
    series_id_column: str | None = None,
) -> dict[str, Any]:
    """Pure calculation function for forecasting EDA.

    Args:
        data: Sequence of row mappings
        target_column: Name of numeric target column; auto-detected (first
            numeric non-timestamp column) when missing or not in the dataset
        timestamp_column: Name of datetime/timestamp column; auto-detected
            when missing or not in the dataset
        series_id_column: Optional name of series ID column

    Returns:
        Deterministic EDA profile dict with strictly JSON-safe finite values.
    """
    rows = _validate_rows(data)
    target_column, timestamp_column, numeric_columns = resolve_forecast_columns(
        rows, target_column, timestamp_column, series_id_column
    )
    resolved_columns = {
        "target_column": target_column,
        "timestamp_column": timestamp_column,
        "numeric_columns": numeric_columns,
    }

    if not rows:
        return {
            "row_count": 0,
            "series_count": 0,
            "resolution": "unknown",
            "duration": "0 days",
            "time_coverage": {
                "start": None,
                "end": None,
                "span_hours": 0,
                "tz_aware": None,
            },
            "missing_percentage": 0.0,
            "duplicate_timestamps": 0,
            "outlier_count": 0,
            "daily_seasonality": False,
            "weekly_seasonality": False,
            "detected_seasonality": [],
            "quality": {
                "missing_values": 0,
                "duplicates": 0,
                "gaps": 0,
                "constant_columns": [],
                "parse_failures": 0,
                "outliers": 0,
            },
            "correlations": [],
            "line_chart": [],
            **resolved_columns,
            "daily_overview": [],
            "analysis": None,
        }

    # Extract timestamps and targets
    parsed_rows: list[
        tuple[datetime.datetime, float | None, str | None, Mapping[str, Any]]
    ] = []
    parse_failures = 0
    seen_timestamps: set[tuple[str | None, datetime.datetime]] = set()
    duplicate_count = 0
    # Whether every parsed timestamp was written with a UTC offset; the datetimes below
    # are normalised to UTC, so their isoformat() no longer tells naive from aware.
    all_carry_offset = True

    for row in rows:
        raw_ts = row.get(timestamp_column) if timestamp_column is not None else None
        written = parse_wallclock_timestamp(raw_ts)
        if written is None:
            parse_failures += 1
            continue
        if written.tzinfo is None or written.utcoffset() is None:
            all_carry_offset = False
        dt = _as_utc(written)

        series_id = (
            str(row.get(series_id_column))
            if series_id_column and row.get(series_id_column) is not None
            else None
        )
        pair_key = (series_id, dt)
        if pair_key in seen_timestamps:
            duplicate_count += 1
        else:
            seen_timestamps.add(pair_key)

        target_val = (
            parse_finite_float(row.get(target_column))
            if target_column is not None
            else None
        )
        parsed_rows.append((dt, target_val, series_id, row))

    if not parsed_rows:
        return {
            "row_count": len(rows),
            "series_count": 0,
            "resolution": "unknown",
            "duration": "0 days",
            "time_coverage": {
                "start": None,
                "end": None,
                "span_hours": 0,
                "tz_aware": None,
            },
            "missing_percentage": 100.0,
            "duplicate_timestamps": duplicate_count,
            "outlier_count": 0,
            "daily_seasonality": False,
            "weekly_seasonality": False,
            "detected_seasonality": [],
            "quality": {
                "missing_values": len(rows),
                "duplicates": duplicate_count,
                "gaps": 0,
                "constant_columns": [],
                "parse_failures": parse_failures,
                "outliers": 0,
            },
            "correlations": [],
            "line_chart": [],
            **resolved_columns,
            "daily_overview": [],
            "analysis": None,
        }

    # Sort rows by timestamp
    parsed_rows.sort(key=lambda r: r[0])

    start_dt = parsed_rows[0][0]
    end_dt = parsed_rows[-1][0]
    span_hours = max(0.0, (end_dt - start_dt).total_seconds() / 3600.0)

    # Unique series count
    unique_series = {r[2] for r in parsed_rows if r[2] is not None}
    series_count = max(1, len(unique_series))

    # Calculate step differences (diff, index of the row closing the interval)
    step_intervals: list[tuple[float, int]] = []
    for i in range(1, len(parsed_rows)):
        # Calculate for same series or general
        if parsed_rows[i][2] == parsed_rows[i - 1][2]:
            diff_sec = (parsed_rows[i][0] - parsed_rows[i - 1][0]).total_seconds()
            if diff_sec > 0:
                step_intervals.append((diff_sec, i))

    if step_intervals:
        step_diffs = sorted(s for s, _ in step_intervals)
        median_step = step_diffs[len(step_diffs) // 2]
    else:
        median_step = 3600.0

    resolution = _format_resolution(median_step)
    duration = _format_duration(start_dt, end_dt)

    # Missing values
    missing_count = sum(1 for r in parsed_rows if r[1] is None)
    total_valid_rows = len(parsed_rows)
    missing_percentage = _round((missing_count / total_valid_rows) * 100.0, 1)

    # Gaps (intervals > 1.8 * median_step)
    gap_intervals = [(s, i) for s, i in step_intervals if s > 1.8 * median_step]
    gaps_count = len(gap_intervals)

    # Outliers using IQR
    valid_targets = [r[1] for r in parsed_rows if r[1] is not None]
    outlier_count = 0
    low_bound = high_bound = math.nan
    if len(valid_targets) >= 2:
        sorted_targets = sorted(valid_targets)
        q1 = sorted_targets[int(0.25 * len(sorted_targets))]
        q3 = sorted_targets[int(0.75 * len(sorted_targets))]
        iqr = q3 - q1
        if math.isfinite(iqr):
            raw_low = q1 - 1.5 * iqr
            raw_high = q3 + 1.5 * iqr
            low_bound = raw_low if math.isfinite(raw_low) else -sys.float_info.max
            high_bound = raw_high if math.isfinite(raw_high) else sys.float_info.max
        else:
            low_bound = -sys.float_info.max
            high_bound = sys.float_info.max
        if len(valid_targets) >= 4:
            outlier_count = sum(
                1 for v in valid_targets if v < low_bound or v > high_bound
            )

    # Seasonality check using simple lag autocorrelation
    daily_seasonality = False
    weekly_seasonality = False
    detected_seasonality: list[str] = []

    if len(valid_targets) >= 48:
        # Determine lag for 24h safely without overflow
        if median_step > 0 and math.isfinite(86400.0 / median_step):
            raw_steps = round(86400.0 / median_step)
            steps_in_day = int(raw_steps) if raw_steps <= len(valid_targets) else 0
        else:
            steps_in_day = 24
        steps_in_week = steps_in_day * 7

        def calc_autocorr(series: list[float], lag: int) -> float:
            if lag <= 0 or len(series) <= lag:
                return 0.0
            n = len(series) - lag
            return _safe_pearson(
                np.asarray(series[:n], dtype=float),
                np.asarray(series[lag : lag + n], dtype=float),
            )

        if steps_in_day > 0 and len(valid_targets) > steps_in_day * 2:
            r_day = calc_autocorr(valid_targets, steps_in_day)
            if r_day > 0.30:
                daily_seasonality = True
                detected_seasonality.append(f"24h daily pattern (r={_round(r_day, 2)})")

        if steps_in_week > 0 and len(valid_targets) > steps_in_week * 2:
            r_week = calc_autocorr(valid_targets, steps_in_week)
            if r_week > 0.25:
                weekly_seasonality = True
                detected_seasonality.append(
                    f"7d weekly pattern (r={_round(r_week, 2)})"
                )

    # Constant columns check
    all_keys = [str(k) for k in rows[0].keys()]
    constant_columns: list[str] = []
    for k in all_keys:
        vals_sample = {str(row.get(k)) for row in rows[:50]}
        if len(vals_sample) == 1:
            constant_columns.append(k)

    # Feature correlations against target
    correlations: list[dict[str, Any]] = []
    if len(valid_targets) >= 10:
        for k in all_keys:
            if k in (target_column, timestamp_column, series_id_column):
                continue
            xs: list[float] = []
            ys: list[float] = []
            for r in parsed_rows:
                if r[1] is None:
                    continue
                vf = parse_finite_float(r[3].get(k))
                if vf is not None:
                    xs.append(vf)
                    ys.append(r[1])

            if len(xs) >= 10:
                x_arr = np.asarray(xs, dtype=float)
                y_arr = np.asarray(ys, dtype=float)
                if float(np.max(x_arr)) != float(np.min(x_arr)) and float(
                    np.max(y_arr)
                ) != float(np.min(y_arr)):
                    r_corr = _safe_pearson(x_arr, y_arr)
                    correlations.append(
                        {
                            "feature": k,
                            "correlation": _round(r_corr, 3),
                        }
                    )

    correlations.sort(key=lambda c: abs(c["correlation"]), reverse=True)

    # Downsampled line chart preview (e.g. ~60-100 points)
    max_preview_points = 80
    if len(parsed_rows) <= max_preview_points:
        preview_rows = parsed_rows
    else:
        step = len(parsed_rows) / max_preview_points
        preview_rows = [parsed_rows[int(i * step)] for i in range(max_preview_points)]

    line_chart = [
        {
            "timestamp": r[0].isoformat(),
            "value": _round(r[1], 2) if r[1] is not None else None,
        }
        for r in preview_rows
    ]

    # Calendar-based views of the target (wall-clock as written)
    timestamps = [r[0] for r in parsed_rows]
    values = np.fromiter(
        (math.nan if r[1] is None else r[1] for r in parsed_rows),
        dtype=float,
        count=len(parsed_rows),
    )
    valid = ~np.isnan(values)
    day_ordinals = np.fromiter(
        (ts.toordinal() for ts in timestamps), dtype=np.int64, count=len(timestamps)
    )
    daily_overview = _daily_overview(day_ordinals, values, valid)
    analysis = (
        _target_analysis(
            timestamps,
            values,
            valid,
            day_ordinals,
            median_step,
            gap_intervals,
            (low_bound, high_bound),
            outlier_count,
        )
        if len(valid_targets) >= 2
        else None
    )

    return {
        "row_count": len(rows),
        "series_count": series_count,
        "resolution": resolution,
        "duration": duration,
        "time_coverage": {
            "start": start_dt.isoformat(),
            "end": end_dt.isoformat(),
            "span_hours": _round(span_hours, 1),
            "tz_aware": all_carry_offset,
        },
        "missing_percentage": missing_percentage,
        "duplicate_timestamps": duplicate_count,
        "outlier_count": outlier_count,
        "daily_seasonality": daily_seasonality,
        "weekly_seasonality": weekly_seasonality,
        "detected_seasonality": detected_seasonality,
        "quality": {
            "missing_values": missing_count,
            "duplicates": duplicate_count,
            "gaps": gaps_count,
            "constant_columns": constant_columns,
            "parse_failures": parse_failures,
            "outliers": outlier_count,
        },
        "correlations": correlations,
        "line_chart": line_chart,
        **resolved_columns,
        "daily_overview": daily_overview,
        "analysis": analysis,
    }
