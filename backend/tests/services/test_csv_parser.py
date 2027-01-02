from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from app.services.csv_parser import parse_demand_csv, parse_pv_generation_csv

HOURS = 8760


def _year(
    *,
    start: datetime = datetime(2025, 1, 1),
    minutes: int = 60,
    fmt: str = "%Y-%m-%d %H:%M",
) -> list[str]:
    """A year of rows. The value of each is the number of its day in the calendar year."""
    rows = HOURS * 60 // minutes
    times = [start + timedelta(minutes=minutes * i) for i in range(rows)]
    return [f"{time.strftime(fmt)},{time.timetuple().tm_yday}" for time in times]


def _file(rows: list[str], header: str = "timestamp,demand_kw") -> bytes:
    return "\n".join([header, *rows] if header else rows).encode()


def _days(content: bytes) -> list[float]:
    parsed = parse_demand_csv(content)
    assert len(parsed.values) == HOURS
    return parsed.values[::24]


CALENDAR = [float(day) for day in range(1, 366)]


@pytest.mark.parametrize("minutes", [5, 10, 15, 30, 60])
def test_a_year_of_any_step_keeps_all_its_days(minutes: int) -> None:
    assert _days(_file(_year(minutes=minutes))) == CALENDAR


def test_rows_further_apart_than_an_hour_are_refused() -> None:
    with pytest.raises(ValueError, match="180 minutes apart"):
        parse_demand_csv(_file(_year(minutes=180)))


def test_a_file_with_the_newest_row_first_is_turned_around() -> None:
    assert _days(_file(_year()[::-1])) == CALENDAR


@pytest.mark.parametrize("fmt", ["%Y-%m-%d %H:%M", "%m/%d/%Y %H:%M", "%d/%m/%Y %H:%M"])
def test_a_year_from_july_is_put_in_calendar_order(fmt: str) -> None:
    content = _file(_year(start=datetime(2025, 7, 1), fmt=fmt))
    assert _days(content) == CALENDAR
    assert "1 July 2025" in " ".join(parse_demand_csv(content).warnings)


def test_the_hour_that_the_clock_repeats_stays_in_place() -> None:
    times = ["01:30", "01:45", "02:00", "02:15", "02:30", "02:45"]
    times += ["02:00", "02:15", "02:30", "02:45", "03:00", "03:15"]
    rows = [f"2025-10-26 {time},{i}" for i, time in enumerate(times)]
    parsed = parse_demand_csv(_file(rows), expected_hours=3, preserve_resolution=True)
    assert parsed.values == [float(i) for i in range(12)]


@pytest.mark.parametrize("header", ["", "timestamp,demand_kw"])
def test_the_first_row_of_a_file_without_names_is_kept(header: str) -> None:
    assert _days(_file(_year(), header)) == CALENDAR


@pytest.mark.parametrize(
    ("header", "demand", "pv"),
    [
        ("timestamp,temperature,load_kw,pv_kw", 2.0, 3.0),
        ("timestamp,demand,Demand (kW),pv_generation_kw", 1.0, 3.0),
        ("timestamp,power,pv,demand [kW]", 3.0, 2.0),
    ],
)
def test_the_column_is_the_one_that_is_named(
    header: str, demand: float, pv: float
) -> None:
    content = _file(["2025-01-01 00:00,1,2,3", "2025-01-01 01:00,1,2,3"], header)
    assert parse_demand_csv(content, expected_hours=2).values == [demand] * 2
    assert parse_pv_generation_csv(content, expected_hours=2).values == [pv] * 2


def test_a_file_that_does_not_tell_its_column_is_refused() -> None:
    content = _file(
        ["2025-01-01 00:00,7,80", "2025-01-01 01:00,8,90"], "time,temp,wind"
    )
    with pytest.raises(ValueError, match="temp, wind"):
        parse_demand_csv(content, expected_hours=2)


def test_a_column_that_counts_the_rows_is_not_the_value() -> None:
    content = _file(["1,5.5", "2,7.0", "3,6.5"], "")
    assert parse_demand_csv(content, expected_hours=3).values == [5.5, 7.0, 6.5]


@pytest.mark.parametrize("day", ["2025-7-1", "2025-07-01"])
def test_quarters_are_seen_in_times_without_leading_zeros(day: str) -> None:
    rows = [
        f"{day} {hour}:{minute:02d},1"
        for hour in range(24)
        for minute in (0, 15, 30, 45)
    ]
    result = parse_demand_csv(_file(rows, "timestamp,load_kw"), expected_hours=24)
    assert result.values == [1.0] * 24


def test_one_unreadable_time_is_told_and_the_others_still_count() -> None:
    rows = [
        f"2025-07-01 {hour:02d}:{minute:02d},1"
        for hour in range(24)
        for minute in (0, 15, 30, 45)
    ]
    rows[5] = "n/a,1"
    result = parse_demand_csv(_file(rows, "timestamp,load_kw"), expected_hours=24)
    assert result.values == [1.0] * 24
    assert any("row 6: 'n/a'" in warning for warning in result.warnings)
