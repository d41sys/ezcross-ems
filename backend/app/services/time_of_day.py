"""The time of day of a schedule of whole days, kept in its template_config.

It is kept apart from the next run: on the day the clock goes forward a run at 02:30
happens at 03:30, and the days after it are at 02:30 again. Who sets the next run of a
schedule sets this with it.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

TIME_OF_DAY = "time_of_day"
DAY_SECONDS = 86_400


def with_time_of_day(
    config: dict[str, Any] | None,
    run: datetime | None,
    interval_seconds: int | None,
    zone: ZoneInfo,
) -> dict[str, Any]:
    """``config`` with the time of day of ``run``, in place of the one it had."""
    kept = {k: v for k, v in (config or {}).items() if k != TIME_OF_DAY}
    if run is not None and interval_seconds and interval_seconds % DAY_SECONDS == 0:
        kept[TIME_OF_DAY] = run.astimezone(zone).strftime("%H:%M:%S")
    return kept
