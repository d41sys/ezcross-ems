"""Calendar covariates computed from timestamps.

``hour``, ``weekday``, ``holiday`` and ``solar_elevation`` depend only on the
clock and the site, so they are known for any future timestamp and can be fed
to a model as future covariates. The workflow computes them when a run asks
for one of these names and the dataset has no such column.

Conventions:

* ``hour`` 0–23 and ``weekday`` 0–6 (Monday = 0) are read from the wall clock
  of the timestamps as given.
* ``holiday`` is 1 on Dutch public holidays, else 0 — from the ``holidays``
  package when importable, else a built-in list of the same days.
* ``solar_elevation`` is the geometric sun elevation in degrees (NOAA solar
  position equations, no refraction) at ``latitude``/``longitude``. Naive
  timestamps are read as wall-clock time in ``timezone``.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import date, timedelta

import numpy as np
import pandas as pd

CALENDAR_COVARIATES: tuple[str, ...] = ("hour", "weekday", "holiday", "solar_elevation")
# Same default site as the weather crawl (Eindhoven).
DEFAULT_LATITUDE = 51.4416
DEFAULT_LONGITUDE = 5.4697
DEFAULT_TIMEZONE = "Europe/Amsterdam"


def computed_calendar_covariates(
    requested: Iterable[str], available_columns: Iterable[str]
) -> list[str]:
    """Requested calendar covariates the data does not provide (so must be computed)."""
    available = set(available_columns)
    return [
        name for name in requested if name in CALENDAR_COVARIATES and name not in available
    ]


def _easter_sunday(year: int) -> date:
    """Gregorian Easter Sunday (anonymous Gregorian algorithm)."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7  # noqa: E741 — name from the algorithm
    m = (a + 11 * h + 22 * l) // 451
    month, day = divmod(h + l - 7 * m + 114, 31)
    return date(year, month, day + 1)


def _builtin_nl_holidays(year: int) -> set[date]:
    """Dutch public holidays, matching the ``holidays`` package's NL calendar."""
    easter = _easter_sunday(year)
    days = {
        date(year, 1, 1),  # Nieuwjaarsdag
        easter,  # Eerste paasdag
        easter + timedelta(days=1),  # Tweede paasdag
        easter + timedelta(days=39),  # Hemelvaartsdag
        easter + timedelta(days=49),  # Eerste pinksterdag
        easter + timedelta(days=50),  # Tweede pinksterdag
        date(year, 12, 25),  # Eerste kerstdag
        date(year, 12, 26),  # Tweede kerstdag
    }
    # Koningsdag (27 April, Saturday when it falls on a Sunday); Koninginnedag before 2014.
    royal = date(year, 4, 27) if year >= 2014 else date(year, 4, 30)
    if royal.weekday() == 6:
        royal = royal - timedelta(days=1) if year >= 2014 else royal + timedelta(days=1)
    days.add(royal)
    # Bevrijdingsdag is a national day off in lustrum years.
    if year >= 1990 and year % 5 == 0:
        days.add(date(year, 5, 5))
    return days


def dutch_holidays(years: Iterable[int]) -> tuple[set[date], str]:
    """Dutch public holidays for ``years`` and the source used."""
    year_list = sorted(set(years))
    try:
        import holidays as holidays_lib
    except ImportError:
        days: set[date] = set()
        for year in year_list:
            days |= _builtin_nl_holidays(year)
        return days, "built-in NL list"
    return set(holidays_lib.country_holidays("NL", years=year_list)), "holidays package"


def solar_elevation_degrees(
    utc_times: pd.DatetimeIndex, *, latitude: float, longitude: float
) -> np.ndarray:
    """Geometric solar elevation (degrees) via the NOAA solar position equations."""
    naive_utc = utc_times.tz_convert("UTC").tz_localize(None)
    seconds = ((naive_utc - pd.Timestamp("1970-01-01")) / pd.Timedelta(seconds=1)).to_numpy(
        dtype=float
    )
    julian_century = (seconds / 86400.0 + 2440587.5 - 2451545.0) / 36525.0
    jc = julian_century
    mean_long = np.mod(280.46646 + jc * (36000.76983 + jc * 0.0003032), 360.0)
    mean_anom = 357.52911 + jc * (35999.05029 - 0.0001537 * jc)
    ecc = 0.016708634 - jc * (0.000042037 + 0.0000001267 * jc)
    anom_rad = np.radians(mean_anom)
    centre = (
        np.sin(anom_rad) * (1.914602 - jc * (0.004817 + 0.000014 * jc))
        + np.sin(2 * anom_rad) * (0.019993 - 0.000101 * jc)
        + np.sin(3 * anom_rad) * 0.000289
    )
    omega = np.radians(125.04 - 1934.136 * jc)
    apparent_long = mean_long + centre - 0.00569 - 0.00478 * np.sin(omega)
    mean_obliquity = 23 + (26 + (21.448 - jc * (46.815 + jc * (0.00059 - jc * 0.001813))) / 60) / 60
    obliquity = np.radians(mean_obliquity + 0.00256 * np.cos(omega))
    declination = np.arcsin(np.sin(obliquity) * np.sin(np.radians(apparent_long)))
    var_y = np.tan(obliquity / 2) ** 2
    long_rad = np.radians(mean_long)
    equation_of_time = 4 * np.degrees(
        var_y * np.sin(2 * long_rad)
        - 2 * ecc * np.sin(anom_rad)
        + 4 * ecc * var_y * np.sin(anom_rad) * np.cos(2 * long_rad)
        - 0.5 * var_y**2 * np.sin(4 * long_rad)
        - 1.25 * ecc**2 * np.sin(2 * anom_rad)
    )
    minutes_of_day = np.mod(seconds, 86400.0) / 60.0
    true_solar_minutes = np.mod(minutes_of_day + equation_of_time + 4 * longitude, 1440.0)
    hour_angle = np.radians(true_solar_minutes / 4 - 180.0)
    lat_rad = np.radians(latitude)
    cos_zenith = np.sin(lat_rad) * np.sin(declination) + np.cos(lat_rad) * np.cos(
        declination
    ) * np.cos(hour_angle)
    return 90.0 - np.degrees(np.arccos(np.clip(cos_zenith, -1.0, 1.0)))


def calendar_covariates(
    timestamps: Sequence[pd.Timestamp] | pd.Series | pd.DatetimeIndex,
    names: Iterable[str],
    *,
    latitude: float = DEFAULT_LATITUDE,
    longitude: float = DEFAULT_LONGITUDE,
    timezone: str = DEFAULT_TIMEZONE,
) -> tuple[dict[str, tuple[float, ...]], str | None]:
    """Compute the requested calendar covariates for ``timestamps``.

    ``hour``, ``weekday`` and ``holiday`` read the wall clock of the timestamps as
    given: tz-aware stamps in the site zone give local values; naive stamps are the
    data's own clock. ``solar_elevation`` reads naive stamps as ``timezone`` local time.

    Returns the arrays keyed by name (in ``names`` order) and the holiday
    source (``None`` when ``holiday`` was not requested).
    """
    stamps = pd.DatetimeIndex(timestamps)
    arrays: dict[str, tuple[float, ...]] = {}
    holiday_source: str | None = None
    for name in names:
        if name == "hour":
            arrays[name] = tuple(float(value) for value in stamps.hour)
        elif name == "weekday":
            arrays[name] = tuple(float(value) for value in stamps.dayofweek)
        elif name == "holiday":
            days, holiday_source = dutch_holidays(int(year) for year in stamps.year.unique())
            arrays[name] = tuple(1.0 if stamp.date() in days else 0.0 for stamp in stamps)
        elif name == "solar_elevation":
            if stamps.tz is None:
                utc = stamps.tz_localize(
                    timezone,
                    ambiguous=np.zeros(len(stamps), dtype=bool),
                    nonexistent="shift_forward",
                )
            else:
                utc = stamps
            elevation = solar_elevation_degrees(utc, latitude=latitude, longitude=longitude)
            arrays[name] = tuple(round(float(value), 4) for value in elevation)
        else:
            raise ValueError(f"'{name}' is not a calendar covariate")
    return arrays, holiday_source


__all__ = [
    "CALENDAR_COVARIATES",
    "DEFAULT_LATITUDE",
    "DEFAULT_LONGITUDE",
    "DEFAULT_TIMEZONE",
    "calendar_covariates",
    "computed_calendar_covariates",
    "dutch_holidays",
    "solar_elevation_degrees",
]
