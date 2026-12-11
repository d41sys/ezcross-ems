"""Lightweight dataset validation for uploaded CSV time series.

Runs cheap structural checks on upload and returns a JSON-serialisable
report stored in ``Dataset.metadata_["validation"]``. Non-blocking warnings
guide the user; only an unparseable/empty file blocks the upload.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import pandas as pd  # type: ignore[import-untyped]

_TIME_HINTS = ("date", "time", "timestamp", "datetime")
_MAX_SCAN_ROWS = 50_000


class DatasetValidationError(ValueError):
    """Raised when a dataset cannot be used at all (empty/unparseable)."""


def _find_time_column(columns: list[str]) -> str | None:
    lower = {c.lower(): c for c in columns}
    for name in ("datetime", "timestamp", "time", "date"):
        if name in lower:
            return lower[name]
    return next(
        (c for c in columns if any(hint in c.lower() for hint in _TIME_HINTS)),
        None,
    )


def _validate_dataset_path(path: str | Path) -> Path:
    if "\x00" in str(path):
        raise DatasetValidationError("Invalid dataset path: contains NUL byte.")
    try:
        target = Path(path)
        if target.is_symlink() and not target.exists():
            raise DatasetValidationError(f"Dataset path is a broken symlink: {target}")
        if not target.exists():
            raise DatasetValidationError(f"Dataset file not found: {target}")
        if not target.is_file():
            raise DatasetValidationError(
                f"Dataset path is not a regular file: {target}"
            )
    except DatasetValidationError:
        raise
    except (OSError, ValueError) as exc:
        raise DatasetValidationError(f"Invalid dataset path: {exc}") from exc
    return target


def _parse_timestamps(series: Any) -> Any:
    """Parse timestamps cleanly, falling back to UTC for mixed timezones."""
    try:
        parsed = pd.to_datetime(series, errors="coerce")
    except (ValueError, TypeError):
        return _parse_timestamps_utc(series)

    needs_utc_fallback = parsed.dtype == object or (
        bool(parsed.isna().any()) and bool(series.notna().any())
    )
    if not needs_utc_fallback:
        return parsed

    utc_parsed = _parse_timestamps_utc(series)
    if parsed.dtype == object or int(utc_parsed.notna().sum()) > int(
        parsed.notna().sum()
    ):
        return utc_parsed
    return parsed


def _parse_timestamps_utc(series: Any) -> Any:
    try:
        return pd.to_datetime(series, errors="coerce", utc=True, format="mixed")
    except (ValueError, TypeError):
        return pd.to_datetime(series, errors="coerce", utc=True)


def validate_dataset_frame(path: str | Path) -> dict[str, Any]:
    """Validate a CSV time-series file and return a report dict.

    Raises:
        DatasetValidationError: When the file is missing, non-regular, empty,
            or cannot be parsed.
    """
    target = _validate_dataset_path(path)

    try:
        df = pd.read_csv(target, nrows=_MAX_SCAN_ROWS)
    except Exception as exc:  # noqa: BLE001 — surface a clean error to the API
        raise DatasetValidationError(f"Could not parse CSV: {exc}") from exc

    if df.empty or len(df.columns) == 0:
        raise DatasetValidationError("Dataset is empty")

    warnings: list[str] = []
    columns = [str(c) for c in df.columns]

    time_column = _find_time_column(columns)
    resolution_minutes: int | None = None
    monotonic: bool | None = None
    duplicate_timestamps = 0
    gap_count = 0

    if time_column is None:
        warnings.append("No date/time column detected — forecasting may not work.")
    else:
        parsed = _parse_timestamps(df[time_column])
        invalid = int(parsed.isna().sum())
        if invalid:
            warnings.append(f"{invalid} unparseable timestamp(s) in '{time_column}'.")
        valid_ts = parsed.dropna()
        if not valid_ts.empty:
            ordered = valid_ts.sort_values()
            monotonic = bool(valid_ts.is_monotonic_increasing)
            if not monotonic:
                warnings.append("Timestamps are not sorted ascending.")
            duplicate_timestamps = int(ordered.duplicated().sum())
            if duplicate_timestamps:
                warnings.append(f"{duplicate_timestamps} duplicate timestamp(s).")
            deltas = ordered.diff().dropna()
            if not deltas.empty:
                step = deltas.median().total_seconds()
                if step > 0:
                    resolution_minutes = max(1, int(round(step / 60)))
                    gap_count = int((deltas.dt.total_seconds() > step * 1.5).sum())
                    if gap_count:
                        warnings.append(f"{gap_count} gap(s) larger than the cadence.")
                else:
                    warnings.append(
                        "Zero cadence detected (median timestamp step is 0s; "
                        "duplicate timestamps prevent resolution detection)."
                    )

    numeric_columns: list[str] = []
    infinite_count = 0
    for col in columns:
        if col == time_column:
            continue
        numeric_series = pd.to_numeric(df[col], errors="coerce")
        if bool(numeric_series.notna().any()):
            numeric_columns.append(col)
            infinite_count += int(
                numeric_series.isin([float("inf"), float("-inf")]).sum()
            )

    if not numeric_columns:
        warnings.append("No numeric value columns detected.")
    if infinite_count > 0:
        warnings.append(
            f"{infinite_count} non-finite (inf/-inf) value(s) detected in numeric columns."
        )

    raw_nan_ratio = float(df.isna().mean().mean())
    nan_ratio = round(raw_nan_ratio, 4) if math.isfinite(raw_nan_ratio) else 0.0
    if nan_ratio > 0.2:
        warnings.append(f"High missing-value ratio ({nan_ratio:.0%}).")

    return {
        "ok": len(warnings) == 0,
        "warnings": warnings,
        "timeColumn": time_column,
        "resolutionMinutes": resolution_minutes,
        "monotonic": monotonic,
        "duplicateTimestamps": duplicate_timestamps,
        "gapCount": gap_count,
        "numericColumns": numeric_columns,
        "infiniteCount": infinite_count,
        "nanRatio": nan_ratio,
        "scannedRows": int(len(df)),
    }
