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

import math
from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime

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
MAX_CACHE_ENTRIES = 256
# Bounded LRU in-process response cache; key = (endpoint, lat, lon, vars, range).
_CACHE: OrderedDict[tuple[str, ...], dict[str, WeatherSeries]] = OrderedDict()


def clear_cache() -> None:
    """Clear the in-process Open-Meteo response cache."""
    _CACHE.clear()


class OpenMeteoError(RuntimeError):
    """Raised when weather data cannot be fetched or parsed."""


@dataclass(frozen=True)
class WeatherSeries:
    """An hourly weather series for one covariate role, without the hours that have no value."""

    role: str
    variable: str
    timestamps: list[str]
    values: list[float]


def _validate_coordinate(name: str, value: object, *, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise OpenMeteoError(
            f"Invalid {name}: expected a finite number in [{low}, {high}], got {value!r}"
        )
    coord = float(value)
    if not math.isfinite(coord) or coord < low or coord > high:
        raise OpenMeteoError(
            f"Invalid {name}: {coord!r} out of valid range [{low}, {high}]"
        )
    return coord


def _validate_forecast_days(forecast_days: object) -> int:
    if (
        isinstance(forecast_days, bool)
        or not isinstance(forecast_days, int)
        or not (1 <= forecast_days <= 16)
    ):
        raise OpenMeteoError(
            f"Invalid forecast_days: expected integer in [1, 16], got {forecast_days!r}"
        )
    return forecast_days


def _normalize_date(name: str, value: object) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    raise OpenMeteoError(
        f"Invalid {name}: expected date or datetime, got {type(value).__name__}"
    )


def _resolve_variables(roles: Sequence[str]) -> dict[str, str]:
    if (
        isinstance(roles, (str, bytes))
        or not isinstance(roles, Sequence)
        or len(roles) == 0
    ):
        raise OpenMeteoError("At least one weather role must be requested")
    unknown = [
        role
        for role in roles
        if not isinstance(role, str) or role not in WEATHER_VARIABLES
    ]
    if unknown:
        raise OpenMeteoError(
            f"Unsupported weather role(s): {unknown}. "
            f"Supported: {sorted(WEATHER_VARIABLES)}"
        )
    return {role: WEATHER_VARIABLES[role] for role in roles}


def _is_retryable_status(status_code: int) -> bool:
    return status_code == 429 or status_code >= 500


def _request(url: str, params: dict[str, str | int | float]) -> dict[str, object]:
    """GET JSON from Open-Meteo, retrying only transient network / 429 / 5xx errors."""
    last_error: Exception | None = None
    for _attempt in range(_MAX_RETRIES):
        try:
            response = httpx.get(
                url, params=params, timeout=settings.OPEN_METEO_TIMEOUT_SECONDS
            )
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            status_code = exc.response.status_code if exc.response is not None else None
            if status_code is not None and _is_retryable_status(status_code):
                last_error = exc
                continue
            raise OpenMeteoError(
                f"Open-Meteo request failed with HTTP {status_code}: {exc}"
            ) from exc
        except httpx.TransportError as exc:
            last_error = exc
            continue
        except httpx.HTTPError as exc:
            raise OpenMeteoError(f"Open-Meteo request failed: {exc}") from exc

        try:
            payload = response.json()
        except ValueError as exc:
            raise OpenMeteoError(f"Open-Meteo returned invalid JSON: {exc}") from exc

        if not isinstance(payload, dict):
            raise OpenMeteoError("Open-Meteo returned a non-object payload")
        return payload

    raise OpenMeteoError(f"Open-Meteo request failed: {last_error}") from last_error


def _parse_numeric_value(raw_value: object, *, variable: str, index: int) -> float:
    if isinstance(raw_value, bool) or not isinstance(raw_value, (int, float)):
        raise OpenMeteoError(
            f"Open-Meteo variable '{variable}' has invalid value at index {index}: {raw_value!r}"
        )
    parsed = float(raw_value)
    if not math.isfinite(parsed):
        raise OpenMeteoError(
            f"Open-Meteo variable '{variable}' has non-finite value at index {index}: {raw_value!r}"
        )
    return parsed


def _parse_hourly(
    payload: dict[str, object],
    *,
    variable_by_role: dict[str, str],
) -> dict[str, WeatherSeries]:
    hourly = payload.get("hourly")
    if not isinstance(hourly, dict) or "time" not in hourly:
        raise OpenMeteoError("Open-Meteo response missing 'hourly' data")
    raw_time = hourly.get("time")
    if not isinstance(raw_time, list):
        raise OpenMeteoError("Open-Meteo response 'hourly.time' must be a list")
    timestamps: list[str] = []
    for idx, item in enumerate(raw_time):
        if not isinstance(item, str) or not item:
            raise OpenMeteoError(
                f"Open-Meteo response 'hourly.time' has invalid timestamp at index {idx}: {item!r}"
            )
        timestamps.append(item)

    series: dict[str, WeatherSeries] = {}
    for role, variable in variable_by_role.items():
        raw = hourly.get(variable)
        if not isinstance(raw, list):
            raise OpenMeteoError(f"Open-Meteo response missing variable '{variable}'")
        if len(raw) != len(timestamps):
            raise OpenMeteoError(
                f"Open-Meteo variable '{variable}' length ({len(raw)}) "
                f"does not match 'time' length ({len(timestamps)})"
            )
        known = [idx for idx, value in enumerate(raw) if value is not None]
        series[role] = WeatherSeries(
            role=role,
            variable=variable,
            timestamps=[timestamps[idx] for idx in known],
            values=[
                _parse_numeric_value(raw[idx], variable=variable, index=idx)
                for idx in known
            ],
        )
    return series


def _hours_in(payload: dict[str, object]) -> int:
    hourly = payload["hourly"]
    return len(hourly["time"]) if isinstance(hourly, dict) else 0


def _copy_of(series: dict[str, WeatherSeries]) -> dict[str, WeatherSeries]:
    """A caller may change the lists that it gets."""
    return {
        role: replace(item, timestamps=list(item.timestamps), values=list(item.values))
        for role, item in series.items()
    }


def fetch_weather_covariates(
    *,
    latitude: float,
    longitude: float,
    start: date | datetime,
    end: date | datetime,
    roles: Sequence[str],
    future: bool = False,
    forecast_days: int = 7,
    model: str | None = None,
) -> dict[str, WeatherSeries]:
    """Fetch hourly weather covariates for the given window and location.

    Args:
        latitude: Site latitude (decimal degrees in ``[-90, 90]``).
        longitude: Site longitude (decimal degrees in ``[-180, 180]``).
        start: Window start (date or datetime).
        end: Window end (date or datetime).
        roles: Non-empty sequence of covariate roles to fetch (see ``WEATHER_VARIABLES``).
        future: When True, use the forecast endpoint (known-future covariates);
            otherwise use the ERA5 archive endpoint (past covariates).
        forecast_days: Forecast-horizon days in ``[1, 16]``.
        model: Open-Meteo weather model (e.g. ``knmi_seamless``) when ``future``
            is True; ``None`` lets Open-Meteo blend its best models.

    Returns:
        Mapping of role → :class:`WeatherSeries`.

    Raises:
        OpenMeteoError: On invalid arguments, network failure, bad payload, or unsupported role.
    """
    lat = _validate_coordinate("latitude", latitude, low=-90.0, high=90.0)
    lon = _validate_coordinate("longitude", longitude, low=-180.0, high=180.0)
    validated_forecast_days = _validate_forecast_days(forecast_days)
    variable_by_role = _resolve_variables(roles)

    start_d = _normalize_date("start", start)
    end_d = _normalize_date("end", end)
    if not future and start_d > end_d:
        raise OpenMeteoError(
            f"start date ({start_d.isoformat()}) must not be after end date ({end_d.isoformat()})"
        )

    variables_csv = ",".join(variable_by_role.values())
    start_date = start_d.isoformat()
    end_date = end_d.isoformat()

    if future:
        url = settings.OPEN_METEO_FORECAST_URL
        params: dict[str, str | int | float] = {
            "latitude": lat,
            "longitude": lon,
            "hourly": variables_csv,
            "forecast_days": validated_forecast_days,
            "timezone": "UTC",
        }
        if model:
            params["models"] = model
        cache_key: tuple[str, ...] = (
            "forecast",
            str(lat),
            str(lon),
            variables_csv,
            str(validated_forecast_days),
            model or "",
            # A forecast starts today, and a day later it is another one.
            datetime.now(UTC).date().isoformat(),
        )
    else:
        url = settings.OPEN_METEO_ARCHIVE_URL
        params = {
            "latitude": lat,
            "longitude": lon,
            "hourly": variables_csv,
            "start_date": start_date,
            "end_date": end_date,
            "timezone": "UTC",
        }
        cache_key = (
            "archive",
            str(lat),
            str(lon),
            variables_csv,
            start_date,
            end_date,
        )

    cached = _CACHE.get(cache_key)
    if cached is not None:
        _CACHE.move_to_end(cache_key)
        return _copy_of(cached)

    payload = _request(url, params)
    series = _parse_hourly(payload, variable_by_role=variable_by_role)

    # The archive is some days behind. What is missing now can be there later.
    hours = {len(item.values) for item in series.values()}
    if future or hours == {_hours_in(payload)}:
        _CACHE[cache_key] = _copy_of(series)
        _CACHE.move_to_end(cache_key)
        while len(_CACHE) > max(0, MAX_CACHE_ENTRIES):
            _CACHE.popitem(last=False)

    return series
