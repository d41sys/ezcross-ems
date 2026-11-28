"""
Generate synthetic hourly outdoor temperature profiles.

Uses a sine-wave climate model parameterised per country.
Migrated from: backend/app/services/calculations/outdoor_temperature.py
"""

from __future__ import annotations

import math

# (annual_mean_c, amplitude_c, peak_day_of_year)
_COUNTRY_PARAMS: dict[str, tuple[float, float, int]] = {
    "NL": (10.0, 8.0, 200),
    "SE": (5.0, 12.0, 195),
    "BE": (11.0, 8.0, 200),
    "DE": (10.5, 10.0, 200),
    "FR": (13.0, 10.0, 205),
    "ES": (17.0, 10.0, 210),
}
_DEFAULT_PARAMS = (10.0, 8.0, 200)


def generate_temperature(
    country: str = "NL",
    year: int = 2021,
    add_diurnal: bool = True,
) -> tuple[float, ...]:
    """Generate an 8760-hour temperature profile for a given country.

    Parameters
    ----------
    country:
        ISO-3166-1 alpha-2 country code (NL, SE, BE, DE, FR, ES).
    year:
        Simulation year (used for leap-year detection only).
    add_diurnal:
        If True, adds a ±3 °C diurnal (day/night) cycle on top of the
        seasonal profile.

    Returns
    -------
    tuple[float, ...]
        8760 hourly temperatures in °C.

    Notes
    -----
    Implementation will be enriched with PVGIS/ERA5 data during migration.
    """
    import calendar

    hours_in_year = 8784 if calendar.isleap(year) else 8760
    mean, amp, peak_day = _COUNTRY_PARAMS.get(country.upper(), _DEFAULT_PARAMS)

    profile: list[float] = []
    for h in range(hours_in_year):
        day = h // 24
        hour_of_day = h % 24
        seasonal = mean + amp * math.sin(2 * math.pi * (day - peak_day + 365 / 4) / 365)
        diurnal = 3.0 * math.sin(2 * math.pi * (hour_of_day - 6) / 24) if add_diurnal else 0.0
        profile.append(round(seasonal + diurnal, 2))

    return tuple(profile[:8760])
