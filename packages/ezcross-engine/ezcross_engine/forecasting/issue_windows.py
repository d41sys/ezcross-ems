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

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

import pandas as pd

# A forecast issued at D 00:00 covers D plus the first hour of D+1.
ISSUE_REFERENCE_HOURS = 25
_HOURS_PER_DAY = 24


def issue_lead_hours(horizon_hours: float) -> float:
    """Hours before D 00:00 at which the forecast for day D is issued."""
    return max(0, horizon_hours - ISSUE_REFERENCE_HOURS)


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
        ValueError: When the first issue time falls before the data starts.
    """
    total = len(timestamps)
    if horizon_rows < rows_per_day:
        windows = [
            IssueWindow(
                day=timestamps[origin].date(),
                origin=origin,
                steps=min(horizon_rows, total - origin),
                scored_start=origin,
                scored_end=min(origin + horizon_rows, total),
            )
            for origin in range(train_rows, total, horizon_rows)
        ]
        return windows, 0

    lead_rows = max(
        0, horizon_rows - round(ISSUE_REFERENCE_HOURS * rows_per_day / _HOURS_PER_DAY)
    )
    step = pd.Timedelta(days=1) / rows_per_day
    windows: list[IssueWindow] = []
    row = train_rows
    while row < total:
        day = timestamps[row].date()
        end = row
        while end < total and timestamps[end].date() == day:
            end += 1
        midnight = row - int(round((timestamps[row] - timestamps[row].normalize()) / step))
        origin = midnight - lead_rows
        if origin < 1:
            raise ValueError(
                f"Not enough history to issue the {day.isoformat()} forecast "
                f"{lead_rows} row(s) before midnight: choose a later test range or a "
                "shorter horizon."
            )
        windows.append(
            IssueWindow(
                day=day,
                origin=origin,
                steps=horizon_rows,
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
