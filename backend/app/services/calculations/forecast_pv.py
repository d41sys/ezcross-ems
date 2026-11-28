"""PV generation forecast using pvlib physics model.

Phase B.1 — pvlib plane-of-array irradiance model with Open-Meteo weather.
Phase B.2 — P10/P50/P90 uncertainty bands (physics-based, ML stub ready).
"""

from __future__ import annotations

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
_DEFAULT_TILT = 30.0
_DEFAULT_AZIMUTH = 180.0  # south
_DEFAULT_SYSTEM_LOSS = 0.14  # 14% total system losses (inverter, wiring, soiling)
_DEFAULT_TEMP_COEFF = -0.004  # -0.4%/°C power temperature coefficient
_DEFAULT_UNCERTAINTY = 0.15  # ±15% at P10/P90


def _irradiance_from_temperature(
    hourly_temps: list[float],
    latitude: float,
    tilt: float = _DEFAULT_TILT,
    azimuth: float = _DEFAULT_AZIMUTH,
) -> list[float]:
    """Estimate plane-of-array irradiance from outdoor temperature and sun position.

    Uses pvlib's ephemeris for sun angles; applies a simplified clearsky model
    (Ineichen) calibrated to temperature. This is the fallback when no direct
    irradiance data is available.
    """
    location = pvlib.location.Location(latitude=latitude, longitude=0.0)

    # Generate hourly timestamps for the year 2024 (reference year)
    times = pvlib.location.pd.date_range(
        start="2024-01-01",
        periods=8760,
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
        surface_tilt=tilt,
        surface_azimuth=azimuth,
        solar_zenith=solar_pos["apparent_zenith"],
        solar_azimuth=solar_pos["azimuth"],
        dni=dni_dhi["dni"],
        ghi=clearsky["ghi"],
        dhi=dni_dhi["dhi"],
        model="isotropic",
    )

    poa_values: list[float] = poa["poa_global"].fillna(0.0).tolist()

    # Apply temperature derating
    for i, (irr, temp) in enumerate(zip(poa_values, hourly_temps, strict=False)):
        # Cell temp ≈ ambient + 25°C at 800 W/m²
        cell_temp = temp + 25.0 * (irr / 800.0)
        temp_factor = 1.0 + _DEFAULT_TEMP_COEFF * (cell_temp - 25.0)
        poa_values[i] = max(0.0, irr * temp_factor)

    return poa_values


def forecast_pv(
    capacity_kw: float,
    latitude: float,
    country: str,
    tilt: float = _DEFAULT_TILT,
    azimuth: float = _DEFAULT_AZIMUTH,
    hourly_temps: list[float] | None = None,
    config: CalculationConfig | None = None,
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
    if hourly_temps is None:
        # Synthetic temperature profile using existing calculation module
        from app.services.calculations.outdoor_temperature import (  # noqa: PLC0415
            generate_temperature_profile,
        )

        hourly_temps = generate_temperature_profile(country)

    poa_irr = _irradiance_from_temperature(hourly_temps, latitude, tilt, azimuth)

    # Resolve system loss and uncertainty from config (fallback to module defaults)
    if config:
        pv_cfg = config.get("forecast_pv", {})
        system_loss: float = float(
            pv_cfg.get("system_loss", _DEFAULT_SYSTEM_LOSS)
            if pv_cfg
            else _DEFAULT_SYSTEM_LOSS
        )
        uncertainty: float = float(
            pv_cfg.get("uncertainty", _DEFAULT_UNCERTAINTY)
            if pv_cfg
            else _DEFAULT_UNCERTAINTY
        )
    else:
        system_loss = _DEFAULT_SYSTEM_LOSS
        uncertainty = _DEFAULT_UNCERTAINTY

    # Convert POA irradiance to DC power (W/m² → kWh/kWp/h)
    # PV performance ratio accounts for STC to real-world losses
    performance_ratio = 1.0 - system_loss
    stc_irradiance = 1000.0  # W/m² at STC

    p50: list[float] = []
    for irr in poa_irr:
        kwh_per_h = capacity_kw * (irr / stc_irradiance) * performance_ratio
        p50.append(round(max(0.0, kwh_per_h), 3))

    # Uncertainty bands: ±uncertainty at P10/P90 (physics uncertainty; ML tightens this)
    p10: list[float] = [round(v * (1.0 - uncertainty), 3) for v in p50]
    p90: list[float] = [round(v * (1.0 + uncertainty), 3) for v in p50]

    annual_kwh = round(sum(p50), 1)
    specific_yield = round(annual_kwh / capacity_kw, 1) if capacity_kw > 0 else 0.0

    return {
        "hourly_kwh_p50": p50,
        "hourly_kwh_p10": p10,
        "hourly_kwh_p90": p90,
        "annual_kwh": annual_kwh,
        "specific_yield_kwh_kwp": specific_yield,
        "capacity_kw": capacity_kw,
        "tilt_deg": tilt,
        "azimuth_deg": azimuth,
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
    annual = forecast_pv(capacity_kw, latitude, country, tilt, azimuth)

    end_hour = min(start_hour + 168, 8760)
    p50_slice = annual["hourly_kwh_p50"][start_hour:end_hour]
    p10_slice = annual["hourly_kwh_p10"][start_hour:end_hour]
    p90_slice = annual["hourly_kwh_p90"][start_hour:end_hour]

    # Generate ISO timestamps for the slice (simplified: fixed-month approximation)
    timestamps: list[str] = []
    for h in range(start_hour, end_hour):
        day_offset = h // 24
        hour_offset = h % 24
        month = str(1 + day_offset // 31).zfill(2)
        day = str(1 + day_offset % 28).zfill(2)
        timestamps.append(f"2024-{month}-{day}T{str(hour_offset).zfill(2)}:00:00Z")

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
    # Empirical: PSH ≈ 1800 - 20 * |lat| for mid-latitudes
    return max(800.0, 1800.0 - 20.0 * abs(latitude))


def quick_annual_yield_kwh(capacity_kw: float, latitude: float) -> float:
    """Fast annual PV yield estimate without full 8,760h calculation.

    Used for sizing recommendations. No temperature correction.
    """
    psh = _peak_sun_hours(latitude)
    pr = 1.0 - _DEFAULT_SYSTEM_LOSS
    return round(capacity_kw * psh * pr, 0)


# ── Module test ───────────────────────────────────────────────────────────────
if __name__ == "__main__":
    result = forecast_pv(100.0, 52.1, "NL")
    print(f"Annual yield: {result['annual_kwh']:,.0f} kWh")
    print(f"Specific yield: {result['specific_yield_kwh_kwp']:,.0f} kWh/kWp")
    print(f"Peak hour: {max(result['hourly_kwh_p50']):.1f} kWh")
    print(f"Model: {result['model']}")
