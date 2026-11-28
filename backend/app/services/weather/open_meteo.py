"""Open-Meteo weather covariate crawler.

Open-Meteo (https://open-meteo.com) is a free, no-API-key, CC-BY weather
service. We use:

* the **archive** (ERA5) endpoint for PAST covariates aligned to historical
  training/validation data, and
* the **forecast** endpoint for KNOWN-FUTURE covariates over a forecast
  horizon.

The crawler returns role-keyed hourly series that the forecasting workflow
consumes as covariates. Network/parse failures raise ``OpenMeteoError`` and
are surfaced to the caller; no synthetic provider is used as a fallback.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

import httpx

from app.core.config import settings

# Friendly covariate role → Open-Meteo hourly variable name.
WEATHER_VARIABLES: dict[str, str] = {
    "temperature": "temperature_2m",
    "irradiance": "shortwave_radiation",
    "direct_irradiance": "direct_radiation",
    "diffuse_irradiance": "diffuse_radiation",
    "wind_speed": "wind_speed_10m",
    "cloud_cover": "cloud_cover",
    "humidity": "relative_humidity_2m",
}

_MAX_RETRIES = 3
# Simple in-process response cache; key = (endpoint, lat, lon, vars, range).
# Cache maps a tuple key to raw hourly arrays (strings for "time", floats for values).
_CACHE: dict[tuple[str, ...], dict[str, list[str] | list[float]]] = {}


class OpenMeteoError(RuntimeError):
    """Raised when weather data cannot be fetched or parsed."""


@dataclass(frozen=True)
class WeatherSeries:
    """An hourly weather series for one covariate role."""

    role: str
    variable: str
    timestamps: list[str]
    values: list[float]


def _resolve_variables(roles: list[str]) -> dict[str, str]:
    unknown = [role for role in roles if role not in WEATHER_VARIABLES]
    if unknown:
        raise OpenMeteoError(
            f"Unsupported weather role(s): {unknown}. "
            f"Supported: {sorted(WEATHER_VARIABLES)}"
        )
    return {role: WEATHER_VARIABLES[role] for role in roles}


def _request(url: str, params: dict[str, str | int | float]) -> dict[str, object]:
    """GET JSON from Open-Meteo with bounded retries."""
    last_error: Exception | None = None
    for _attempt in range(_MAX_RETRIES):
        try:
            response = httpx.get(
                url, params=params, timeout=settings.OPEN_METEO_TIMEOUT_SECONDS
            )
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict):
                raise OpenMeteoError("Open-Meteo returned a non-object payload")
            return payload
        except (httpx.HTTPError, ValueError) as exc:  # ValueError covers bad JSON
            last_error = exc
    raise OpenMeteoError(f"Open-Meteo request failed: {last_error}")


def _parse_hourly(
    payload: dict[str, object],
    *,
    variable_by_role: dict[str, str],
) -> dict[str, WeatherSeries]:
    hourly = payload.get("hourly")
    if not isinstance(hourly, dict) or "time" not in hourly:
        raise OpenMeteoError("Open-Meteo response missing 'hourly' data")
    timestamps = [str(value) for value in hourly["time"]]
    series: dict[str, WeatherSeries] = {}
    for role, variable in variable_by_role.items():
        raw = hourly.get(variable)
        if not isinstance(raw, list):
            raise OpenMeteoError(f"Open-Meteo response missing variable '{variable}'")
        values = [float(value) if value is not None else 0.0 for value in raw]
        series[role] = WeatherSeries(
            role=role, variable=variable, timestamps=timestamps, values=values
        )
    return series


def fetch_weather_covariates(
    *,
    latitude: float,
    longitude: float,
    start: date | datetime,
    end: date | datetime,
    roles: list[str],
    future: bool = False,
    forecast_days: int = 7,
    model: str | None = None,
) -> dict[str, WeatherSeries]:
    """Fetch hourly weather covariates for the given window and location.

    Args:
        latitude: Site latitude (decimal degrees).
        longitude: Site longitude (decimal degrees).
        start: Window start (date or datetime).
        end: Window end (date or datetime).
        roles: Covariate roles to fetch (see ``WEATHER_VARIABLES``).
        future: When True, use the forecast endpoint (known-future covariates);
            otherwise use the ERA5 archive endpoint (past covariates).
        forecast_days: Forecast-horizon days when ``future`` is True.
        model: Open-Meteo weather model (e.g. ``knmi_seamless``) when ``future``
            is True; ``None`` lets Open-Meteo blend its best models.

    Returns:
        Mapping of role → :class:`WeatherSeries`.

    Raises:
        OpenMeteoError: On network failure, bad payload, or unsupported role.
    """
    if not roles:
        return {}
    variable_by_role = _resolve_variables(roles)
    variables_csv = ",".join(variable_by_role.values())
    start_date = (start.date() if isinstance(start, datetime) else start).isoformat()
    end_date = (end.date() if isinstance(end, datetime) else end).isoformat()

    if future:
        url = settings.OPEN_METEO_FORECAST_URL
        params: dict[str, str | int | float] = {
            "latitude": latitude,
            "longitude": longitude,
            "hourly": variables_csv,
            "forecast_days": forecast_days,
            "timezone": "UTC",
        }
        if model:
            params["models"] = model
        cache_key: tuple[str, ...] = (
            "forecast",
            str(latitude),
            str(longitude),
            variables_csv,
            str(forecast_days),
            model or "",
        )
    else:
        url = settings.OPEN_METEO_ARCHIVE_URL
        params = {
            "latitude": latitude,
            "longitude": longitude,
            "hourly": variables_csv,
            "start_date": start_date,
            "end_date": end_date,
            "timezone": "UTC",
        }
        cache_key = (
            "archive",
            str(latitude),
            str(longitude),
            variables_csv,
            start_date,
            end_date,
        )

    cached = _CACHE.get(cache_key)
    if cached is not None:
        timestamps = [str(t) for t in cached["time"]]
        return {
            role: WeatherSeries(
                role=role,
                variable=variable,
                timestamps=timestamps,
                values=[float(v) for v in cached[variable]],
            )
            for role, variable in variable_by_role.items()
        }

    payload = _request(url, params)
    series = _parse_hourly(payload, variable_by_role=variable_by_role)

    # Cache the raw hourly arrays for reuse within the process.
    hourly = payload["hourly"]
    if isinstance(hourly, dict):
        entry: dict[str, list[str] | list[float]] = {
            "time": [str(t) for t in hourly.get("time", [])],
        }
        for var in variable_by_role.values():
            entry[var] = [
                float(v) if v is not None else 0.0 for v in hourly.get(var, [])
            ]
        _CACHE[cache_key] = entry
    return series
