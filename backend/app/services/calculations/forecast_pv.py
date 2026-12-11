"""PV generation forecast using pvlib physics model.

Phase B.1 — pvlib plane-of-array irradiance model with Open-Meteo weather.
Phase B.2 — P10/P50/P90 uncertainty bands (physics-based, ML stub ready).
"""

from __future__ import annotations

import datetime
import math
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

import pvlib  # type: ignore[import-untyped]

if TYPE_CHECKING:
    from app.services.config_service import CalculationConfig

# Country → (latitude, longitude) defaults for demo/fallback
_COUNTRY_COORDS: dict[str, tuple[float, float]] = {
    "NL": (52.1, 5.3),
    "SE": (59.3, 18.1),
    "BE": (50.8, 4.4),
}

# Standard PV system defaults (rooftop, south-facing, 30° tilt)
_HOURS_PER_YEAR = 8760
_DEFAULT_TILT = 30.0
_DEFAULT_AZIMUTH = 180.0  # south
_DEFAULT_SYSTEM_LOSS = 0.14  # 14% total system losses (inverter, wiring, soiling)
_DEFAULT_TEMP_COEFF = -0.004  # -0.4%/°C power temperature coefficient
_DEFAULT_UNCERTAINTY = 0.15  # ±15% at P10/P90
_REFERENCE_YEAR_START = datetime.datetime(2024, 1, 1, tzinfo=datetime.UTC)


def _normalize_zero(value: float) -> float:
    return 0.0 if value == 0.0 else value


def _round_finite(value: float, ndigits: int, name: str) -> float:
    if not math.isfinite(value):
        raise ValueError(f"{name} overflowed to a non-finite value")
    return _normalize_zero(round(value, ndigits))


def _validate_non_empty_str(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value.strip()


def _validate_finite_float(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite real number")
    try:
        out = float(value)
    except OverflowError as exc:
        raise ValueError(f"{name} exceeds finite float range") from exc
    if not math.isfinite(out):
        raise ValueError(f"{name} must be finite (got {value!r})")
    if min_value is not None and out < min_value:
        raise ValueError(f"{name} must be >= {min_value} (got {out})")
    if max_value is not None and out > max_value:
        raise ValueError(f"{name} must be <= {max_value} (got {out})")
    return _normalize_zero(out)


def _validate_hourly_temps(hourly_temps: Any) -> list[float]:
    if isinstance(hourly_temps, (str, bytes)) or not isinstance(hourly_temps, Sequence):
        raise ValueError("hourly_temps must be a sequence of 8760 temperatures")
    if len(hourly_temps) != _HOURS_PER_YEAR:
        raise ValueError(
            f"hourly_temps must have length {_HOURS_PER_YEAR}, got {len(hourly_temps)}"
        )
    return [
        _validate_finite_float(temp, f"hourly_temps[{idx}]")
        for idx, temp in enumerate(hourly_temps)
    ]


def _resolve_pv_config(
    config: Mapping[str, Any] | None,
) -> tuple[float, float]:
    if config is None:
        return _DEFAULT_SYSTEM_LOSS, _DEFAULT_UNCERTAINTY
    if not isinstance(config, Mapping):
        raise ValueError("config must be a mapping or None")
    raw_pv_cfg = config.get("forecast_pv")
    if raw_pv_cfg is None:
        return _DEFAULT_SYSTEM_LOSS, _DEFAULT_UNCERTAINTY
    if not isinstance(raw_pv_cfg, Mapping):
        raise ValueError("config['forecast_pv'] must be a mapping")
    system_loss = _validate_finite_float(
        raw_pv_cfg.get("system_loss", _DEFAULT_SYSTEM_LOSS),
        "config.forecast_pv.system_loss",
        min_value=0.0,
        max_value=1.0,
    )
    uncertainty = _validate_finite_float(
        raw_pv_cfg.get("uncertainty", _DEFAULT_UNCERTAINTY),
        "config.forecast_pv.uncertainty",
        min_value=0.0,
        max_value=1.0,
    )
    return system_loss, uncertainty


def _irradiance_from_temperature(
    hourly_temps: Sequence[float],
    latitude: float,
    tilt: float = _DEFAULT_TILT,
    azimuth: float = _DEFAULT_AZIMUTH,
) -> list[float]:
    """Estimate plane-of-array irradiance from outdoor temperature and sun position.

    Uses pvlib's ephemeris for sun angles; applies a simplified clearsky model
    (Ineichen) calibrated to temperature. This is the fallback when no direct
    irradiance data is available.
    """
    lat = _validate_finite_float(latitude, "latitude", min_value=-90.0, max_value=90.0)
    panel_tilt = _validate_finite_float(tilt, "tilt", min_value=0.0, max_value=90.0)
    panel_azimuth = _validate_finite_float(
        azimuth, "azimuth", min_value=0.0, max_value=360.0
    )
    temps = _validate_hourly_temps(hourly_temps)

    location = pvlib.location.Location(latitude=lat, longitude=0.0)

    # Generate hourly timestamps for the year 2024 (reference year)
    times = pvlib.location.pd.date_range(
        start="2024-01-01",
        periods=_HOURS_PER_YEAR,
        freq="h",
        tz="UTC",
    )

    # Clearsky irradiance (Ineichen model)
    clearsky = location.get_clearsky(times, model="ineichen")

    # Get solar position
    solar_pos = location.get_solarposition(times)

    # Decompose GHI into DNI/DHI using Erbs model (Perez-Ineichen)
    dni_dhi = pvlib.irradiance.erbs(
        ghi=clearsky["ghi"],
        zenith=solar_pos["apparent_zenith"],
        datetime_or_doy=times,
    )

    # Compute plane-of-array irradiance using isotropic sky model
    poa = pvlib.irradiance.get_total_irradiance(
        surface_tilt=panel_tilt,
        surface_azimuth=panel_azimuth,
        solar_zenith=solar_pos["apparent_zenith"],
        solar_azimuth=solar_pos["azimuth"],
        dni=dni_dhi["dni"],
        ghi=clearsky["ghi"],
        dhi=dni_dhi["dhi"],
        model="isotropic",
    )

    raw_poa: list[float] = poa["poa_global"].fillna(0.0).tolist()
    poa_values: list[float] = []

    # Apply temperature derating
    for raw_irr, temp in zip(raw_poa, temps, strict=True):
        irr = float(raw_irr)
        if not math.isfinite(irr) or irr <= 0.0:
            poa_values.append(0.0)
            continue
        # Cell temp ≈ ambient + 25°C at 800 W/m²
        cell_temp = temp + 25.0 * (irr / 800.0)
        temp_factor = 1.0 + _DEFAULT_TEMP_COEFF * (cell_temp - 25.0)
        derated = irr * temp_factor
        if not (
            math.isfinite(cell_temp)
            and math.isfinite(temp_factor)
            and math.isfinite(derated)
        ):
            raise ValueError("PV irradiance temperature derating overflowed")
        poa_values.append(_normalize_zero(max(0.0, derated)))

    return poa_values


def forecast_pv(
    capacity_kw: float,
    latitude: float,
    country: str,
    tilt: float = _DEFAULT_TILT,
    azimuth: float = _DEFAULT_AZIMUTH,
    hourly_temps: Sequence[float] | None = None,
    config: CalculationConfig | Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Generate 8,760h PV generation forecast with P10/P50/P90 uncertainty bands.

    Args:
        capacity_kw: Installed PV peak capacity in kWp.
        latitude: Site latitude (WGS84).
        country: Country code for default coordinates fallback.
        tilt: Panel tilt angle in degrees (default 30°).
        azimuth: Panel azimuth in degrees (180° = south).
        hourly_temps: 8,760 hourly outdoor temperatures (°C).
            If None, uses country default profile.

    Returns:
        Dict with keys:
          - hourly_kwh_p50: list[float] — 8,760 median generation values (kWh per hour)
          - hourly_kwh_p10: list[float] — pessimistic (10th percentile) band
          - hourly_kwh_p90: list[float] — optimistic (90th percentile) band
          - annual_kwh: float — annual P50 total
          - specific_yield_kwh_kwp: float — annual kWh per kWp
          - mape_pct: float | None — model accuracy (None until ML model trained)
          - model: str — model identifier
    """
    cap_kw = _validate_finite_float(capacity_kw, "capacity_kw", min_value=0.0)
    lat = _validate_finite_float(latitude, "latitude", min_value=-90.0, max_value=90.0)
    country_code = _validate_non_empty_str(country, "country")
    panel_tilt = _validate_finite_float(tilt, "tilt", min_value=0.0, max_value=90.0)
    panel_azimuth = _validate_finite_float(
        azimuth, "azimuth", min_value=0.0, max_value=360.0
    )
    system_loss, uncertainty = _resolve_pv_config(config)

    if hourly_temps is None:
        # Synthetic temperature profile using existing calculation module
        from app.services.calculations.outdoor_temperature import (  # noqa: PLC0415
            generate_temperature_profile,
        )

        validated_temps = generate_temperature_profile(country_code)
    else:
        validated_temps = _validate_hourly_temps(hourly_temps)

    poa_irr = _irradiance_from_temperature(
        validated_temps, lat, panel_tilt, panel_azimuth
    )

    # Convert POA irradiance to DC power (W/m² → kWh/kWp/h)
    # PV performance ratio accounts for STC to real-world losses
    performance_ratio = 1.0 - system_loss
    stc_irradiance = 1000.0  # W/m² at STC

    p50: list[float] = []
    for irr in poa_irr:
        kwh_per_h = cap_kw * (irr / stc_irradiance) * performance_ratio
        p50.append(_round_finite(max(0.0, kwh_per_h), 3, "hourly_kwh_p50"))

    # Uncertainty bands: ±uncertainty at P10/P90 (physics uncertainty; ML tightens this)
    p10: list[float] = [
        _round_finite(max(0.0, v * (1.0 - uncertainty)), 3, "hourly_kwh_p10")
        for v in p50
    ]
    p90: list[float] = [
        _round_finite(max(0.0, v * (1.0 + uncertainty)), 3, "hourly_kwh_p90")
        for v in p50
    ]

    try:
        annual_raw = math.fsum(p50)
    except OverflowError as exc:
        raise ValueError("annual_kwh overflowed during summation") from exc
    annual_kwh = _round_finite(annual_raw, 1, "annual_kwh")
    specific_yield = (
        _round_finite(annual_kwh / cap_kw, 1, "specific_yield_kwh_kwp")
        if cap_kw > 0.0
        else 0.0
    )

    return {
        "hourly_kwh_p50": p50,
        "hourly_kwh_p10": p10,
        "hourly_kwh_p90": p90,
        "annual_kwh": annual_kwh,
        "specific_yield_kwh_kwp": specific_yield,
        "capacity_kw": cap_kw,
        "tilt_deg": panel_tilt,
        "azimuth_deg": panel_azimuth,
        "mape_pct": None,  # populated when ML model is trained (B.2)
        "model": "pvlib-ineichen-clearsky-v1",
    }


def forecast_pv_168h(
    capacity_kw: float,
    latitude: float,
    country: str,
    start_hour: int = 0,
    tilt: float = _DEFAULT_TILT,
    azimuth: float = _DEFAULT_AZIMUTH,
) -> dict[str, Any]:
    """Generate 168-hour (7-day) PV forecast slice for dashboard display.

    Returns a subset of the annual forecast starting at `start_hour`.
    """
    if isinstance(start_hour, bool) or not isinstance(start_hour, int):
        raise ValueError("start_hour must be an integer in [0, 8759]")
    if start_hour < 0 or start_hour >= _HOURS_PER_YEAR:
        raise ValueError(f"start_hour must be in [0, 8759] (got {start_hour})")

    annual = forecast_pv(capacity_kw, latitude, country, tilt, azimuth)

    end_hour = min(start_hour + 168, _HOURS_PER_YEAR)
    p50_slice = list(annual["hourly_kwh_p50"][start_hour:end_hour])
    p10_slice = list(annual["hourly_kwh_p10"][start_hour:end_hour])
    p90_slice = list(annual["hourly_kwh_p90"][start_hour:end_hour])

    timestamps: list[str] = [
        (_REFERENCE_YEAR_START + datetime.timedelta(hours=h)).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
        for h in range(start_hour, end_hour)
    ]

    return {
        "timestamps": timestamps,
        "p50": p50_slice,
        "p10": p10_slice,
        "p90": p90_slice,
        "horizon_hours": len(p50_slice),
        "model": annual["model"],
        "mape_pct": annual["mape_pct"],
    }


def _peak_sun_hours(latitude: float) -> float:
    """Estimate annual peak sun hours from latitude (simplified)."""
    lat = _validate_finite_float(latitude, "latitude", min_value=-90.0, max_value=90.0)
    # Empirical: PSH ≈ 1800 - 20 * |lat| for mid-latitudes
    return max(800.0, 1800.0 - 20.0 * abs(lat))


def quick_annual_yield_kwh(capacity_kw: float, latitude: float) -> float:
    """Fast annual PV yield estimate without full 8,760h calculation.

    Used for sizing recommendations. No temperature correction.
    """
    cap_kw = _validate_finite_float(capacity_kw, "capacity_kw", min_value=0.0)
    psh = _peak_sun_hours(latitude)
    pr = 1.0 - _DEFAULT_SYSTEM_LOSS
    return _round_finite(cap_kw * psh * pr, 0, "quick_annual_yield_kwh")
