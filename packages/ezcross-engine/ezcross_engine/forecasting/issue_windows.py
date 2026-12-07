"""Issue windows: when each validation-day forecast is made and what it is scored on.

Operationally a day-ahead forecast for day D is issued at a fixed time before
D and judged only on D. With a horizon of H hours the forecast is issued
L = max(0, H - 25) hours before D 00:00 (40 h → 09:00 on D-1, 25 h → D 00:00),
covers H hours from that origin and only its steps on D are scored; the lead
part (on D-1) and anything after D are shown but never scored.

Horizons shorter than a day cannot cover D, so they keep the rolling schedule:
back-to-back H-hour forecasts from the start of the validation window, every
step scored.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import SupportsFloat, SupportsIndex

import pandas as pd  # type: ignore[import-untyped]

# A forecast issued at D 00:00 covers D plus the first hour of D+1.
ISSUE_REFERENCE_HOURS = 25
_HOURS_PER_DAY = 24


def _is_bool(value: object) -> bool:
    if isinstance(value, bool):
        return True
    dtype = getattr(value, "dtype", None)
    return getattr(dtype, "kind", None) == "b"


def _validate_positive_int(value: object, *, name: str) -> int:
    if _is_bool(value) or not isinstance(value, SupportsIndex):
        raise ValueError(f"{name} must be a positive integer, got {value!r}")
    result = int(value)
    if result <= 0:
        raise ValueError(f"{name} must be a positive integer, got {result}")
    return result


def _validate_timestamps(timestamps: Sequence[pd.Timestamp]) -> pd.DatetimeIndex:
    if isinstance(timestamps, (str, bytes)) or len(timestamps) == 0:
        raise ValueError("timestamps must be a non-empty sequence of timestamps")
    try:
        stamps = pd.DatetimeIndex(timestamps)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid or mixed-timezone timestamps: {exc}") from exc
    if stamps.isna().any():
        raise ValueError("timestamps must not contain NaT values")
    if not stamps.is_monotonic_increasing:
        raise ValueError("timestamps must be monotonically increasing")
    if stamps.has_duplicates:
        raise ValueError("timestamps must not contain duplicate timestamps")
    return stamps


def issue_lead_hours(horizon_hours: float) -> float:
    """Hours before D 00:00 at which the forecast for day D is issued."""
    if _is_bool(horizon_hours) or not isinstance(horizon_hours, SupportsFloat):
        raise ValueError(
            f"horizon_hours must be a finite positive number, got {horizon_hours!r}"
        )
    horizon = float(horizon_hours)
    if not math.isfinite(horizon) or horizon <= 0.0:
        raise ValueError(
            f"horizon_hours must be a finite positive number, got {horizon_hours!r}"
        )
    return max(0.0, horizon - ISSUE_REFERENCE_HOURS)


@dataclass(frozen=True)
class IssueWindow:
    """One issued forecast: ``steps`` rows from row ``origin``.

    Only rows in ``[scored_start, scored_end)`` are scored. The model may use
    observations strictly before ``origin`` only. Rows may run past the end
    of the data (no actuals there).
    """

    day: date
    origin: int
    steps: int
    scored_start: int
    scored_end: int


def plan_issue_windows(
    timestamps: Sequence[pd.Timestamp],
    *,
    train_rows: int,
    horizon_rows: int,
    rows_per_day: int,
) -> tuple[list[IssueWindow], int]:
    """Issue windows covering every validation row, and the lead in rows.

    Args:
        timestamps: Row timestamps of the whole (train + validation) series. Pass
            tz-aware timestamps in the issue clock to group by local date and local
            midnight: a DST day then spans 23 or 25 rows (the 15 h lead from 09:00 D-1
            is elapsed time and stays 15 rows).
        train_rows: First validation row.
        horizon_rows: Forecast length H in rows.
        rows_per_day: Rows per calendar day (resolution).

    Raises:
        ValueError: When inputs are invalid or the first issue time falls before
            the data starts.
    """
    stamps = _validate_timestamps(timestamps)
    valid_train_rows = _validate_positive_int(train_rows, name="train_rows")
    valid_horizon_rows = _validate_positive_int(horizon_rows, name="horizon_rows")
    valid_rows_per_day = _validate_positive_int(rows_per_day, name="rows_per_day")

    total = len(stamps)
    if valid_train_rows >= total:
        raise ValueError(
            f"train_rows ({valid_train_rows}) must be less than total rows ({total})"
        )

    step = pd.Timedelta(days=1) / valid_rows_per_day
    if step <= pd.Timedelta(0):
        raise ValueError(f"rows_per_day ({valid_rows_per_day}) exceeds resolution")

    if valid_horizon_rows < valid_rows_per_day:
        rolling = [
            IssueWindow(
                day=stamps[origin].date(),
                origin=origin,
                steps=min(valid_horizon_rows, total - origin),
                scored_start=origin,
                scored_end=min(origin + valid_horizon_rows, total),
            )
            for origin in range(valid_train_rows, total, valid_horizon_rows)
        ]
        return rolling, 0

    lead_rows = max(
        0,
        valid_horizon_rows
        - round(ISSUE_REFERENCE_HOURS * valid_rows_per_day / _HOURS_PER_DAY),
    )
    windows: list[IssueWindow] = []
    row = valid_train_rows
    while row < total:
        day = stamps[row].date()
        end = row
        while end < total and stamps[end].date() == day:
            end += 1
        elapsed_since_midnight = stamps[row] - stamps[row].normalize()
        midnight = row - int(round(elapsed_since_midnight / step))
        origin = midnight - lead_rows
        if origin < 1:
            raise ValueError(
                f"Not enough history to issue the {day.isoformat()} forecast "
                f"{lead_rows} row(s) before midnight: choose a later test range or a "
                "shorter horizon."
            )
        window_steps = max(valid_horizon_rows, end - origin)
        windows.append(
            IssueWindow(
                day=day,
                origin=origin,
                steps=window_steps,
                scored_start=row,
                scored_end=end,
            )
        )
        row = end
    return windows, lead_rows


__all__ = [
    "ISSUE_REFERENCE_HOURS",
    "IssueWindow",
    "issue_lead_hours",
    "plan_issue_windows",
]
