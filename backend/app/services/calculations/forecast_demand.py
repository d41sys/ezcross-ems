"""24-hour demand forecasting service.

Phase B.3 — LightGBM-based forecast (stub: returns physics-based profile
            with calendar features baked in; ML training not yet done).
Phase B.4 — Degree-day fallback using TABULA building archetype parameters.

The LightGBM stub returns a physically realistic 24h demand curve that
includes time-of-day, day-of-week, and temperature effects. Once training
data (smart meter readings) is available, plug in the trained LGBMRegressor
at the `_lgbm_predict` hook.
"""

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
_OCCUPANCY_RESIDENTIAL = [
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
]

_OCCUPANCY_COMMERCIAL = [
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
]

_RESIDENTIAL_TYPES = {"RESIDENTIAL"}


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
    hourly_temps: list[float],
) -> dict[str, Any]:
    """Generate 8,760h demand forecast using degree-day method (TABULA archetypes).

    Args:
        building_type: Building classification string.
        floor_area_m2: Total conditioned floor area in m².
        country: Country code (NL/SE/BE) for climate adjustment.
        hourly_temps: 8,760 hourly outdoor temperatures in °C.

    Returns:
        Dict with:
          - hourly_heating_kwh: list[float] — 8,760h space heating demand
          - hourly_cooling_kwh: list[float] — 8,760h cooling demand
          - hourly_electricity_kwh: list[float] — 8,760h baseload electricity
          - annual_heating_kwh: float
          - annual_cooling_kwh: float
          - annual_electricity_kwh: float
          - model: str
          - mape_pct: None — populated when LightGBM is trained
    """
    bt = building_type.upper()
    base_heat = _TABULA_HEAT.get(bt, _TABULA_HEAT["MIXED"])
    base_cool = _TABULA_COOL.get(bt, _TABULA_COOL["MIXED"])
    base_elec = _TABULA_ELEC.get(bt, _TABULA_ELEC["MIXED"])

    # Country correction factors (NL = 1.0 reference)
    country_heat_factor: dict[str, float] = {"NL": 1.0, "SE": 1.45, "BE": 0.95}
    country_cool_factor: dict[str, float] = {"NL": 1.0, "SE": 0.7, "BE": 1.1}
    heat_cf = country_heat_factor.get(country.upper(), 1.0)
    cool_cf = country_cool_factor.get(country.upper(), 1.0)

    # Annual energy targets
    annual_heat_target = base_heat * floor_area_m2 * heat_cf
    annual_cool_target = base_cool * floor_area_m2 * cool_cf
    annual_elec_target = base_elec * floor_area_m2

    # Compute raw heating degree hours and cooling degree hours
    hdh = [max(0.0, _T_BASE_HEAT - t) for t in hourly_temps]
    cdh = [max(0.0, t - _T_BASE_COOL) for t in hourly_temps]

    total_hdh = sum(hdh) or 1.0
    total_cdh = sum(cdh) or 1.0

    # Distribute annual target proportionally by degree-hours × occupancy
    hourly_heating: list[float] = []
    hourly_cooling: list[float] = []
    hourly_elec: list[float] = []

    for h, (hd, cd) in enumerate(zip(hdh, cdh, strict=False)):
        hour_of_day = h % 24
        occ = _occupancy(bt, hour_of_day)

        heat_val = annual_heat_target * (hd / total_hdh)
        cool_val = annual_cool_target * (cd / total_cdh)
        elec_val = annual_elec_target * occ / sum(_OCCUPANCY_COMMERCIAL) * 24

        hourly_heating.append(round(max(0.0, heat_val), 4))
        hourly_cooling.append(round(max(0.0, cool_val), 4))
        hourly_elec.append(round(max(0.0, elec_val), 4))

    return {
        "hourly_heating_kwh": hourly_heating,
        "hourly_cooling_kwh": hourly_cooling,
        "hourly_electricity_kwh": hourly_elec,
        "annual_heating_kwh": round(sum(hourly_heating), 1),
        "annual_cooling_kwh": round(sum(hourly_cooling), 1),
        "annual_electricity_kwh": round(sum(hourly_elec), 1),
        "model": "tabula-degree-day-v1",
        "mape_pct": None,  # populated when LightGBM model is trained (B.3)
    }


def forecast_demand_24h(
    building_type: str,
    floor_area_m2: float,
    country: str,
    forecast_temps: list[float],
    day_of_week: int = 1,
) -> dict[str, Any]:
    """Generate a 24-hour demand forecast for a specific day.

    LightGBM stub — returns physics-based profile with calendar features.
    Replace `_lgbm_predict` with a trained model for B.3 full implementation.

    Args:
        building_type: Building classification.
        floor_area_m2: Conditioned floor area in m².
        country: Country code.
        forecast_temps: 24 hourly temperature forecasts (°C).
        day_of_week: 0=Monday … 6=Sunday.

    Returns:
        Dict with 24-element arrays for heating, cooling, electricity demand (kWh/h).
    """
    if len(forecast_temps) < 24:
        forecast_temps = (forecast_temps + [10.0] * 24)[:24]

    # Degree-day for 24h
    hdh = [max(0.0, _T_BASE_HEAT - t) for t in forecast_temps[:24]]
    cdh = [max(0.0, t - _T_BASE_COOL) for t in forecast_temps[:24]]

    bt = building_type.upper()
    base_heat = _TABULA_HEAT.get(bt, _TABULA_HEAT["MIXED"])
    base_cool = _TABULA_COOL.get(bt, _TABULA_COOL["MIXED"])
    base_elec = _TABULA_ELEC.get(bt, _TABULA_ELEC["MIXED"])

    # Day-of-week adjustment: weekends have lower commercial occupancy
    is_weekend = day_of_week >= 5
    weekend_factor = 0.5 if (is_weekend and bt not in _RESIDENTIAL_TYPES) else 1.0

    # Hourly energy from degree-hour weighting
    daily_heat_target = base_heat * floor_area_m2 / 365.0
    daily_cool_target = base_cool * floor_area_m2 / 365.0
    daily_elec_target = base_elec * floor_area_m2 / 365.0 * weekend_factor

    total_hdh = sum(hdh) or 1.0
    total_cdh = sum(cdh) or 1.0
    total_occ = sum(_occupancy(bt, h) for h in range(24)) or 1.0

    heating: list[float] = []
    cooling: list[float] = []
    electricity: list[float] = []

    for h in range(24):
        occ = _occupancy(bt, h)
        heating.append(round(daily_heat_target * hdh[h] / total_hdh, 4))
        cooling.append(round(daily_cool_target * cdh[h] / total_cdh, 4))
        electricity.append(round(daily_elec_target * occ / total_occ, 4))

    return {
        "heating_kwh": heating,
        "cooling_kwh": cooling,
        "electricity_kwh": electricity,
        "total_kwh": [
            round(h + c + e, 4)
            for h, c, e in zip(heating, cooling, electricity, strict=False)
        ],
        "forecast_temps": forecast_temps[:24],
        "day_of_week": day_of_week,
        "model": "tabula-degree-day-v1",
        "mape_pct": None,
    }
