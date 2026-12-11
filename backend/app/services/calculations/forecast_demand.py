"""24-hour demand forecasting service.

Phase B.3 — LightGBM-based forecast (stub: returns physics-based profile
            with calendar features baked in; ML training not yet done).
Phase B.4 — Degree-day fallback using TABULA building archetype parameters.

The LightGBM stub returns a physically realistic 24h demand curve that
includes time-of-day, day-of-week, and temperature effects. Once training
data (smart meter readings) is available, plug in the trained LGBMRegressor
at the `_lgbm_predict` hook.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

# ── TABULA archetype base demand parameters (kWh/m²/year) ───────────────────
# Source: IEA TABULA WebTool, NL/SE/BE residential & commercial archetypes
_TABULA_HEAT: dict[str, float] = {
    "RESIDENTIAL": 80.0,
    "OFFICE": 55.0,
    "SCHOOL": 60.0,
    "RETAIL": 70.0,
    "HOTEL": 90.0,
    "WAREHOUSE": 40.0,
    "PRODUCTION": 100.0,
    "MIXED": 70.0,
}

_TABULA_COOL: dict[str, float] = {
    "RESIDENTIAL": 10.0,
    "OFFICE": 30.0,
    "SCHOOL": 15.0,
    "RETAIL": 35.0,
    "HOTEL": 25.0,
    "WAREHOUSE": 5.0,
    "PRODUCTION": 20.0,
    "MIXED": 20.0,
}

_TABULA_ELEC: dict[str, float] = {
    "RESIDENTIAL": 30.0,
    "OFFICE": 80.0,
    "SCHOOL": 45.0,
    "RETAIL": 120.0,
    "HOTEL": 100.0,
    "WAREHOUSE": 20.0,
    "PRODUCTION": 150.0,
    "MIXED": 70.0,
}

# Heating base temperature (HDD reference) and cooling base (CDD reference)
_T_BASE_HEAT = 15.5  # °C
_T_BASE_COOL = 22.0  # °C

# Typical occupancy profiles (relative, normalised to 1.0 at peak)
# Index = hour of day (0–23)
_OCCUPANCY_RESIDENTIAL: tuple[float, ...] = (
    0.1,
    0.1,
    0.1,
    0.1,
    0.1,
    0.2,  # 0–5
    0.5,
    0.8,
    0.6,
    0.4,
    0.4,
    0.5,  # 6–11
    0.6,
    0.4,
    0.4,
    0.5,
    0.7,
    0.9,  # 12–17
    1.0,
    1.0,
    0.9,
    0.8,
    0.5,
    0.2,  # 18–23
)

_OCCUPANCY_COMMERCIAL: tuple[float, ...] = (
    0.05,
    0.05,
    0.05,
    0.05,
    0.05,
    0.1,  # 0–5
    0.2,
    0.5,
    0.8,
    1.0,
    1.0,
    0.9,  # 6–11
    0.7,
    0.9,
    1.0,
    0.9,
    0.8,
    0.5,  # 12–17
    0.2,
    0.1,
    0.05,
    0.05,
    0.05,
    0.05,  # 18–23
)

_RESIDENTIAL_TYPES: frozenset[str] = frozenset({"RESIDENTIAL"})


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
    return _normalize_zero(out)


def _validate_day_of_week(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("day_of_week must be an integer in [0, 6]")
    if value < 0 or value > 6:
        raise ValueError(f"day_of_week must be in [0, 6] (got {value})")
    return value


def _validate_temp_series(values: Any, name: str) -> list[float]:
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise ValueError(f"{name} must be a non-empty sequence of temperatures")
    if len(values) == 0:
        raise ValueError(f"{name} must not be empty")
    return [_validate_finite_float(v, f"{name}[{idx}]") for idx, v in enumerate(values)]


def _normalize_weights(values: Sequence[float]) -> list[float]:
    """Scale non-negative weights to sum to 1 without overflow or drift."""
    peak = max(values, default=0.0)
    if peak <= 0.0:
        return [0.0] * len(values)
    scaled = [v / peak for v in values]
    total = math.fsum(scaled)
    return [v / total for v in scaled]


def _safe_fsum(values: Sequence[float], name: str) -> float:
    try:
        total = math.fsum(values)
    except OverflowError as exc:
        raise ValueError(f"{name} overflowed during summation") from exc
    return _normalize_zero(total)


def _occupancy(building_type: str, hour: int) -> float:
    profile = (
        _OCCUPANCY_RESIDENTIAL
        if building_type in _RESIDENTIAL_TYPES
        else _OCCUPANCY_COMMERCIAL
    )
    return profile[hour % 24]


def forecast_demand_degree_day(
    building_type: str,
    floor_area_m2: float,
    country: str,
    hourly_temps: Sequence[float],
) -> dict[str, Any]:
    """Generate 8,760h demand forecast using degree-day method (TABULA archetypes).

    Args:
        building_type: Building classification string.
        floor_area_m2: Total conditioned floor area in m².
        country: Country code (NL/SE/BE) for climate adjustment.
        hourly_temps: Hourly outdoor temperatures in °C (non-empty).

    Returns:
        Dict with:
          - hourly_heating_kwh: list[float] — hourly space heating demand
          - hourly_cooling_kwh: list[float] — hourly cooling demand
          - hourly_electricity_kwh: list[float] — hourly baseload electricity
          - annual_heating_kwh: float
          - annual_cooling_kwh: float
          - annual_electricity_kwh: float
          - model: str
          - mape_pct: None — populated when LightGBM is trained
    """
    bt = _validate_non_empty_str(building_type, "building_type").upper()
    area = _validate_finite_float(floor_area_m2, "floor_area_m2", min_value=0.0)
    country_code = _validate_non_empty_str(country, "country").upper()
    temps = _validate_temp_series(hourly_temps, "hourly_temps")

    base_heat = _TABULA_HEAT.get(bt, _TABULA_HEAT["MIXED"])
    base_cool = _TABULA_COOL.get(bt, _TABULA_COOL["MIXED"])
    base_elec = _TABULA_ELEC.get(bt, _TABULA_ELEC["MIXED"])

    # Country correction factors (NL = 1.0 reference)
    country_heat_factor: dict[str, float] = {"NL": 1.0, "SE": 1.45, "BE": 0.95}
    country_cool_factor: dict[str, float] = {"NL": 1.0, "SE": 0.7, "BE": 1.1}
    heat_cf = country_heat_factor.get(country_code, 1.0)
    cool_cf = country_cool_factor.get(country_code, 1.0)

    # Annual energy targets
    annual_heat_target = base_heat * area * heat_cf
    annual_cool_target = base_cool * area * cool_cf
    annual_elec_target = base_elec * area
    if not (
        math.isfinite(annual_heat_target)
        and math.isfinite(annual_cool_target)
        and math.isfinite(annual_elec_target)
    ):
        raise ValueError("floor_area_m2 is too large and causes target energy overflow")

    # Compute raw heating degree hours and cooling degree hours
    hdh = [max(0.0, _T_BASE_HEAT - t) for t in temps]
    cdh = [max(0.0, t - _T_BASE_COOL) for t in temps]
    occ_series = [_occupancy(bt, h % 24) for h in range(len(temps))]

    hdh_weights = _normalize_weights(hdh)
    cdh_weights = _normalize_weights(cdh)
    occ_weights = _normalize_weights(occ_series)

    # Distribute annual target proportionally by degree-hours and occupancy
    hourly_heating: list[float] = []
    hourly_cooling: list[float] = []
    hourly_elec: list[float] = []

    for hw, cw, ow in zip(hdh_weights, cdh_weights, occ_weights, strict=True):
        heat_val = annual_heat_target * hw
        cool_val = annual_cool_target * cw
        elec_val = annual_elec_target * ow

        hourly_heating.append(
            _round_finite(max(0.0, heat_val), 4, "hourly_heating_kwh")
        )
        hourly_cooling.append(
            _round_finite(max(0.0, cool_val), 4, "hourly_cooling_kwh")
        )
        hourly_elec.append(
            _round_finite(max(0.0, elec_val), 4, "hourly_electricity_kwh")
        )

    return {
        "hourly_heating_kwh": hourly_heating,
        "hourly_cooling_kwh": hourly_cooling,
        "hourly_electricity_kwh": hourly_elec,
        "annual_heating_kwh": _round_finite(
            _safe_fsum(hourly_heating, "annual_heating_kwh"), 1, "annual_heating_kwh"
        ),
        "annual_cooling_kwh": _round_finite(
            _safe_fsum(hourly_cooling, "annual_cooling_kwh"), 1, "annual_cooling_kwh"
        ),
        "annual_electricity_kwh": _round_finite(
            _safe_fsum(hourly_elec, "annual_electricity_kwh"),
            1,
            "annual_electricity_kwh",
        ),
        "model": "tabula-degree-day-v1",
        "mape_pct": None,  # populated when LightGBM model is trained (B.3)
    }


def forecast_demand_24h(
    building_type: str,
    floor_area_m2: float,
    country: str,
    forecast_temps: Sequence[float],
    day_of_week: int = 1,
) -> dict[str, Any]:
    """Generate a 24-hour demand forecast for a specific day.

    LightGBM stub — returns physics-based profile with calendar features.
    Replace `_lgbm_predict` with a trained model for B.3 full implementation.

    Args:
        building_type: Building classification.
        floor_area_m2: Conditioned floor area in m².
        country: Country code.
        forecast_temps: Hourly temperature forecasts (°C); padded to 24h if shorter.
        day_of_week: 0=Monday … 6=Sunday.

    Returns:
        Dict with 24-element arrays for heating, cooling, electricity demand (kWh/h).
    """
    bt = _validate_non_empty_str(building_type, "building_type").upper()
    area = _validate_finite_float(floor_area_m2, "floor_area_m2", min_value=0.0)
    _validate_non_empty_str(country, "country")
    dow = _validate_day_of_week(day_of_week)
    validated_temps = _validate_temp_series(forecast_temps, "forecast_temps")

    temps_24 = (
        (validated_temps + [10.0] * (24 - len(validated_temps)))
        if len(validated_temps) < 24
        else validated_temps[:24]
    )

    # Degree-day for 24h
    hdh = [max(0.0, _T_BASE_HEAT - t) for t in temps_24]
    cdh = [max(0.0, t - _T_BASE_COOL) for t in temps_24]
    occ_24 = [_occupancy(bt, h) for h in range(24)]

    base_heat = _TABULA_HEAT.get(bt, _TABULA_HEAT["MIXED"])
    base_cool = _TABULA_COOL.get(bt, _TABULA_COOL["MIXED"])
    base_elec = _TABULA_ELEC.get(bt, _TABULA_ELEC["MIXED"])

    # Day-of-week adjustment: weekends have lower commercial occupancy
    is_weekend = dow >= 5
    weekend_factor = 0.5 if (is_weekend and bt not in _RESIDENTIAL_TYPES) else 1.0

    # Hourly energy from degree-hour weighting
    daily_heat_target = (base_heat / 365.0) * area
    daily_cool_target = (base_cool / 365.0) * area
    daily_elec_target = (base_elec / 365.0) * area * weekend_factor

    hdh_weights = _normalize_weights(hdh)
    cdh_weights = _normalize_weights(cdh)
    occ_weights = _normalize_weights(occ_24)

    heating: list[float] = []
    cooling: list[float] = []
    electricity: list[float] = []
    total: list[float] = []

    for hw, cw, ow in zip(hdh_weights, cdh_weights, occ_weights, strict=True):
        h_val = _round_finite(max(0.0, daily_heat_target * hw), 4, "heating_kwh")
        c_val = _round_finite(max(0.0, daily_cool_target * cw), 4, "cooling_kwh")
        e_val = _round_finite(max(0.0, daily_elec_target * ow), 4, "electricity_kwh")
        heating.append(h_val)
        cooling.append(c_val)
        electricity.append(e_val)
        total.append(
            _round_finite(
                _safe_fsum((h_val, c_val, e_val), "total_kwh"), 4, "total_kwh"
            )
        )

    return {
        "heating_kwh": heating,
        "cooling_kwh": cooling,
        "electricity_kwh": electricity,
        "total_kwh": total,
        "forecast_temps": list(temps_24),
        "day_of_week": dow,
        "model": "tabula-degree-day-v1",
        "mape_pct": None,
    }
