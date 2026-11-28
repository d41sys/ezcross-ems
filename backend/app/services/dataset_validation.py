"""Lightweight dataset validation for uploaded CSV time series.

Runs cheap structural checks on upload and returns a JSON-serialisable
report stored in ``Dataset.metadata_["validation"]``. Non-blocking warnings
guide the user; only an unparseable/empty file blocks the upload.
"""

from __future__ import annotations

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


def validate_dataset_frame(path: str | Path) -> dict[str, Any]:
    """Validate a CSV time-series file and return a report dict.

    Raises:
        DatasetValidationError: When the file is empty or cannot be parsed.
    """
    try:
        df = pd.read_csv(Path(path), nrows=_MAX_SCAN_ROWS)
    except Exception as exc:  # noqa: BLE001 — surface a clean error to the API
        raise DatasetValidationError(f"Could not parse CSV: {exc}") from exc

    if df.empty or len(df.columns) == 0:
        raise DatasetValidationError("Dataset is empty")

    warnings: list[str] = []
    columns = [str(c) for c in df.columns]

    time_column = _find_time_column(columns)
    resolution_minutes: int | None = None
    monotonic = None
    duplicate_timestamps = 0
    gap_count = 0

    if time_column is None:
        warnings.append("No date/time column detected — forecasting may not work.")
    else:
        parsed = pd.to_datetime(df[time_column], errors="coerce")
        invalid = int(parsed.isna().sum())
        if invalid:
            warnings.append(f"{invalid} unparseable timestamp(s) in '{time_column}'.")
        ordered = parsed.dropna().sort_values()
        monotonic = bool(parsed.dropna().is_monotonic_increasing)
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

    numeric_columns = [
        c for c in columns if pd.to_numeric(df[c], errors="coerce").notna().any()
    ]
    if not numeric_columns:
        warnings.append("No numeric value columns detected.")

    nan_ratio = round(float(df.isna().mean().mean()), 4)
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
        "nanRatio": nan_ratio,
        "scannedRows": int(len(df)),
    }
