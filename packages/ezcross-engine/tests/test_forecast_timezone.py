"""Timezone-aware issue time: the gate is 09:00 on the site clock, not the data clock.

With ``timezone`` set, the day-ahead forecast for local day D is issued at 09:00
Amsterdam time on D-1 and scored on the local hours of D (23 / 24 / 25 rows).
Without it nothing changes.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from ezcross_engine.forecasting import run_forecasting_workflow
from ezcross_engine.forecasting.issue_windows import plan_issue_windows
from ezcross_engine.forecasting.metrics import point_metrics

_SITE = "Europe/Amsterdam"
_VOLATILE = {"updateTime", "asOf"}


def _load(i: int) -> float:
    return (
        100.0
        + 15.0 * math.sin(2 * math.pi * (i % 24) / 24)
        + 7.0 * math.sin(i * 1.7)
        + i / 240
    )


def _write_utc_csv(
    path: Path,
    start: str,
    end: str,
    *,
    extra: dict[str, Any] | None = None,
    stamps: str = "utc_naive",
) -> Path:
    """Hourly rows over [start, end) on a continuous absolute grid.

    ``utc_naive``: "2024-03-31 00:00:00" (UTC wall clock); ``offset``: Amsterdam local
    time with its +01:00 / +02:00 offset; ``local_naive``: Amsterdam wall clock, no offset;
    ``gapfree_naive``: every hour of the naive calendar, so 02:00 on 2024-03-31 is present.
    """
    instants = pd.date_range(start, end, freq="h", tz="UTC", inclusive="left")
    if stamps == "utc_naive":
        times = [t.tz_localize(None).isoformat(sep=" ") for t in instants]
    elif stamps == "gapfree_naive":
        instants = pd.date_range(start, end, freq="h", inclusive="left")
        times = [t.isoformat(sep=" ") for t in instants]
    elif stamps == "offset":
        times = [t.tz_convert(_SITE).isoformat() for t in instants]
    else:
        times = [
            t.tz_convert(_SITE).tz_localize(None).isoformat(sep=" ") for t in instants
        ]
    frame = pd.DataFrame(
        {"timestamp": times, "load": [_load(i) for i in range(len(times))]}
    )
    for name, values in (extra or {}).items():
        frame[name] = values(len(times)) if callable(values) else values
    frame.to_csv(path, index=False)
    return path


def _day_run(
    tmp_path: Path,
    day: str,
    *,
    days: int = 1,
    stamps: str = "utc_naive",
    **overrides: Any,
) -> dict[str, Any]:
    """Forecast ``days`` test days ending with ``day`` on data that spans it."""
    last = pd.Timestamp(day)
    csv = _write_utc_csv(
        tmp_path / "data.csv",
        (last - pd.Timedelta(days=25)).strftime("%Y-%m-%d"),
        (last + pd.Timedelta(days=4)).strftime("%Y-%m-%d"),
        stamps=stamps,
        extra=overrides.pop("extra", None),
    )
    options: dict[str, Any] = {
        "timezone": _SITE,
        "data_timezone": "UTC",
        "csv_path": csv,
        "target_column": "load",
        "validation_days": days,
        "forecast_horizon_hours": 40,
        "algorithm_ids": ["seasonal_naive"],
        "data_end": (last + pd.Timedelta(days=1)).strftime("%Y-%m-%d"),
    }
    options.update(overrides)
    return run_forecasting_workflow(**options)


def _scored(result: dict[str, Any]) -> list[dict[str, Any]]:
    return [r for w in result["forecastWindows"] for r in w["rows"] if r["scored"]]


# D, issue time on the site clock, hour of that instant in UTC, scored rows of D.
_DAYS = [
    pytest.param("2024-01-16", "2024-01-15T09:00:00+01:00", 8, 24, id="winter"),
    pytest.param("2024-07-16", "2024-07-15T09:00:00+02:00", 7, 24, id="summer"),
    pytest.param("2024-03-31", "2024-03-30T09:00:00+01:00", 8, 23, id="spring-forward"),
    pytest.param("2024-10-27", "2024-10-26T09:00:00+02:00", 7, 25, id="fall-back"),
    pytest.param(
        "2024-04-01", "2024-03-31T09:00:00+02:00", 7, 24, id="D-1-is-spring-forward-day"
    ),
    pytest.param(
        "2024-10-28", "2024-10-27T09:00:00+01:00", 8, 24, id="D-1-is-fall-back-day"
    ),
]


@pytest.mark.parametrize(("day", "issued_at", "utc_hour", "scored_rows"), _DAYS)
def test_workflow_issues_at_0900_site_time_and_scores_the_local_day(
    tmp_path: Path, day: str, issued_at: str, utc_hour: int, scored_rows: int
) -> None:
    result = _day_run(tmp_path, day)

    (window,) = result["forecastWindows"]
    assert window["day"] == day
    assert window["issued_at"] == issued_at
    assert datetime.fromisoformat(window["issued_at"]).astimezone(UTC).hour == utc_hour
    assert len(window["rows"]) == 40
    scored = [r for r in window["rows"] if r["scored"]]
    assert len(scored) == scored_rows
    assert all(
        datetime.fromisoformat(r["timestamp"]).strftime("%Y-%m-%d") == day
        for r in scored
    )
    # The lead is 15 elapsed hours on every day, DST or not; the rest of the 40 h is tail.
    assert [r["scored"] for r in window["rows"]][:15] == [False] * 15
    assert (
        result["split"]["validationRows"] == scored_rows == len(result["forecastRows"])
    )

    actual = [r["actual"] for r in result["forecastRows"]]
    point = [r["forecasted"] for r in result["forecastRows"]]
    expected = point_metrics(actual, point)
    # forecastRows are rounded to 4 decimals, the metrics are computed before that.
    assert result["metrics"] == pytest.approx(
        {key: expected[key] for key in result["metrics"]}, abs=1e-3
    )
    assert result["effective_config"]["timezone"] == _SITE
    assert result["effective_config"]["data_timezone"] == "UTC"
    assert result["effective_config"]["issue_lead_hours"] == 15


def test_spring_forward_day_has_23_scored_rows_and_the_baseline_on_the_same_rows(
    tmp_path: Path,
) -> None:
    result = _day_run(
        tmp_path,
        "2024-03-31",
        extra={"Nominatie": lambda n: [90.0 + i % 7 for i in range(n)]},
    )

    rows = result["forecastRows"]
    assert [r["hour"] for r in rows] == [0, 1, *range(3, 24)]
    assert [r["timestamp"] for r in rows][:3] == [
        "2024-03-31T00:00:00+01:00",
        "2024-03-31T01:00:00+01:00",
        "2024-03-31T03:00:00+02:00",
    ]
    flags = [r["scored"] for r in result["forecastWindows"][0]["rows"]]
    assert flags == [False] * 15 + [True] * 23 + [False] * 2
    assert [r["actual"] for r in result["forecastWindows"][0]["rows"]][-2:] == [
        None,
        None,
    ]
    assert all(r["baseline"] is not None for r in rows) and len(rows) == 23
    assert [r["day"] for r in rows] == [1] * 23


def test_fall_back_day_has_25_scored_rows_and_no_unscored_tail(tmp_path: Path) -> None:
    result = _day_run(tmp_path, "2024-10-27")

    rows = result["forecastRows"]
    assert [r["hour"] for r in rows] == [0, 1, 2, 2, *range(3, 24)]
    twos = [r["timestamp"] for r in rows if r["hour"] == 2]
    assert twos == ["2024-10-27T02:00:00+02:00", "2024-10-27T02:00:00+01:00"]
    assert len({r["validTime"] for r in rows}) == 25
    flags = [r["scored"] for r in result["forecastWindows"][0]["rows"]]
    assert flags == [False] * 15 + [True] * 25


@pytest.mark.parametrize(
    ("last_day", "rows_per_day"),
    [
        pytest.param("2024-04-01", [24, 23, 24], id="across-spring-forward"),
        pytest.param("2024-10-28", [24, 25, 24], id="across-fall-back"),
    ],
)
def test_range_across_a_dst_day_scores_whole_local_days(
    tmp_path: Path, last_day: str, rows_per_day: list[int]
) -> None:
    result = _day_run(tmp_path, last_day, days=3)

    rows = result["forecastRows"]
    first_day = (pd.Timestamp(last_day) - pd.Timedelta(days=2)).strftime("%Y-%m-%d")
    assert len(rows) == sum(rows_per_day)
    assert rows[0]["timestamp"].startswith(
        f"{first_day}T00:00:00"
    )  # nothing from the day before
    assert rows[-1]["hour"] == 23
    assert [r["day"] for r in rows] == [
        d for n, d in zip(rows_per_day, (1, 2, 3), strict=True) for _ in range(n)
    ]
    assert [w["day"] for w in result["forecastWindows"]] == [
        (pd.Timestamp(last_day) - pd.Timedelta(days=k)).strftime("%Y-%m-%d")
        for k in (2, 1, 0)
    ]
    assert result["split"]["validationRows"] == len(rows)


def test_data_end_cuts_at_local_midnight_not_data_midnight(tmp_path: Path) -> None:
    result = _day_run(tmp_path, "2024-03-31")

    # Local midnight 2024-04-01 is 22:00 UTC on 2024-03-31: 21:00 UTC is the last kept row.
    assert result["forecastRows"][-1]["timestamp"] == "2024-03-31T23:00:00+02:00"
    assert result["split"]["validationEnd"] == "2024-03-31T23:00:00+02:00"


def test_offset_timestamps_with_mixed_offsets_need_no_data_timezone(
    tmp_path: Path,
) -> None:
    naive = _day_run(tmp_path, "2024-03-31")
    offset = _day_run(tmp_path, "2024-03-31", stamps="offset", data_timezone=None)

    # Same instants written with +01:00 and +02:00: identical forecast.
    assert [r["timestamp"] for r in offset["forecastRows"]] == [
        r["timestamp"] for r in naive["forecastRows"]
    ]
    assert [r["forecasted"] for r in offset["forecastRows"]] == [
        r["forecasted"] for r in naive["forecastRows"]
    ]
    assert offset["effective_config"]["data_timezone"] is None


def test_naive_timestamps_without_data_timezone_are_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="data_timezone is required"):
        _day_run(tmp_path, "2024-03-31", data_timezone=None)


def test_unknown_zone_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="timezone 'Mars/Olympus' is not an IANA"):
        _day_run(tmp_path, "2024-03-31", timezone="Mars/Olympus")
    with pytest.raises(ValueError, match="data_timezone 'Nope' is not an IANA"):
        _day_run(tmp_path, "2024-03-31", data_timezone="Nope")


def test_naive_local_wall_clock_across_spring_forward_is_rejected_with_a_hint(
    tmp_path: Path,
) -> None:
    # A gap-free hourly "local" clock contains 02:00 on 2024-03-31, which does not exist.
    with pytest.raises(ValueError, match="use data_timezone='UTC'"):
        _day_run(tmp_path, "2024-03-31", stamps="gapfree_naive", data_timezone=_SITE)


def test_naive_local_wall_clock_is_read_in_data_timezone(tmp_path: Path) -> None:
    # Away from the DST change the Amsterdam wall clock is a valid naive clock.
    winter = _day_run(tmp_path, "2024-01-16", stamps="local_naive", data_timezone=_SITE)

    assert winter["forecastWindows"][0]["issued_at"] == "2024-01-15T09:00:00+01:00"


def test_calendar_covariates_follow_the_site_clock(tmp_path: Path) -> None:
    # 2024-04-26 22:00 UTC is King's Day (27 April) 00:00 in Amsterdam.
    options: dict[str, Any] = {
        "days": 2,
        "covariate_columns": ["holiday", "hour"],
    }
    local = _day_run(tmp_path, "2024-04-27", **options)
    legacy = _day_run(
        tmp_path, "2024-04-27", timezone=None, data_timezone=None, **options
    )

    by_stamp = {r["timestamp"]: r for r in local["forecastRows"]}
    assert by_stamp["2024-04-27T00:00:00+02:00"]["holiday"] == 1.0
    assert by_stamp["2024-04-27T00:00:00+02:00"]["hour"] == 0
    assert by_stamp["2024-04-26T23:00:00+02:00"]["holiday"] == 0.0
    # The data clock puts the same instant at 22:00 on the 26th: no holiday, hour 22.
    utc = {r["timestamp"]: r for r in legacy["forecastRows"]}
    assert utc["2024-04-26T22:00:00"]["holiday"] == 0.0
    assert utc["2024-04-26T22:00:00"]["hour"] == 22


def test_without_timezone_the_data_clock_is_kept_and_data_timezone_is_ignored(
    tmp_path: Path,
) -> None:
    plain = _day_run(tmp_path, "2024-03-31", timezone=None, data_timezone=None)
    ignored = _day_run(tmp_path, "2024-03-31", timezone=None)

    (window,) = plain["forecastWindows"]
    assert window["issued_at"] == "2024-03-30T09:00:00"  # 09:00 UTC, naive, as before
    assert len(plain["forecastRows"]) == 24
    assert "timezone" not in plain["effective_config"]

    def stable(result: dict[str, Any]) -> list[Any]:
        rows = [
            {k: v for k, v in r.items() if k not in _VOLATILE}
            for r in result["forecastRows"]
        ]
        return [rows, result["forecastWindows"], result["split"], result["metrics"]]

    assert stable(ignored) == stable(plain)


@pytest.mark.parametrize(
    ("day", "rows"),
    [
        pytest.param("2024-01-16", 24, id="winter"),
        pytest.param("2024-03-31", 23, id="spring-forward"),
        pytest.param("2024-10-27", 25, id="fall-back"),
    ],
)
def test_plan_issue_windows_groups_local_dates_on_a_tz_aware_grid(
    day: str, rows: int
) -> None:
    grid = pd.date_range(
        pd.Timestamp(day, tz=_SITE) - pd.Timedelta(days=5),
        pd.Timestamp(day, tz=_SITE) + pd.Timedelta(days=3),
        freq="h",
    )
    stamps = list(grid)
    first = next(i for i, t in enumerate(stamps) if t >= pd.Timestamp(day, tz=_SITE))

    windows, lead_rows = plan_issue_windows(
        stamps, train_rows=first, horizon_rows=40, rows_per_day=24
    )

    day_window = windows[0]
    assert lead_rows == 15
    assert day_window.scored_end - day_window.scored_start == rows
    assert stamps[day_window.scored_start].strftime("%H:%M") == "00:00"
    origin = stamps[day_window.origin]
    assert (origin.hour, origin.day) == (
        9,
        (pd.Timestamp(day) - pd.Timedelta(days=1)).day,
    )
    assert origin.tzinfo is not None
