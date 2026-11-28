"""
Demand forecasting — degree-day method + per-carrier profiles.

Migrated from: backend/app/services/calculations/forecast_demand.py
               backend/app/services/calculations/demand_*.py
"""

from __future__ import annotations

from ezcross_engine.data import EnergyProfile

# Heating degree-day specific loss coefficients (kWh/m²/K/yr → W/m²/K)
_SPECIFIC_LOSS: dict[str, float] = {
    "RESIDENTIAL": 1.5,
    "OFFICE": 2.0,
    "SCHOOL": 1.8,
    "RETAIL": 2.5,
    "HOTEL": 2.2,
    "WAREHOUSE": 3.0,
    "PRODUCTION": 3.5,
    "MIXED": 2.0,
}

_T_SET = 20.0   # indoor setpoint °C
_T_COOL_THRESHOLD = 24.0


def forecast_demand(
    building_type: str,
    floor_area_m2: float,
    temperature_profile: tuple[float, ...],
    *,
    base_electricity_kwh_m2_yr: float = 50.0,
) -> EnergyProfile:
    """Forecast hourly electrical demand using a degree-day approach.

    Parameters
    ----------
    building_type:
        One of RESIDENTIAL | OFFICE | SCHOOL | RETAIL | HOTEL | WAREHOUSE |
        PRODUCTION | MIXED.
    floor_area_m2:
        Gross floor area (m²).
    temperature_profile:
        8760 hourly outdoor temperatures (°C).
    base_electricity_kwh_m2_yr:
        Annual base electricity demand per m² (plug loads, lighting).

    Returns
    -------
    EnergyProfile
        Hourly electrical demand profile (kWh/h).

    Notes
    -----
    Full physics (heating, cooling, DHW, e-mobility) will be migrated from
    the backend calculation services. This stub uses base electricity only.
    """
    n = len(temperature_profile)
    base_hourly = base_electricity_kwh_m2_yr * floor_area_m2 / 8760.0

    values = tuple(base_hourly for _ in range(n))
    return EnergyProfile(values=values, carrier="electricity")
