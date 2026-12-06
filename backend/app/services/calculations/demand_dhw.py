"""Domestic hot water demand profile."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.services.config_service import CalculationConfig

# Peak DHW demand per m² floor area (W/m²)
DHW_PEAK: dict[str, float] = {
    "RESIDENTIAL": 8.0,
    "OFFICE": 3.0,
    "SCHOOL": 5.0,
    "RETAIL": 2.0,
    "HOTEL": 15.0,
    "WAREHOUSE": 1.0,
    "PRODUCTION": 4.0,
    "MIXED": 6.0,
}

# Hourly shape factor (0-1), morning + evening peaks
_HOURLY_SHAPE = [
    0.02,
    0.01,
    0.01,
    0.01,
    0.02,
    0.04,  # 0-5
    0.08,
    0.12,
    0.10,
    0.06,
    0.04,
    0.04,  # 6-11
    0.05,
    0.04,
    0.03,
    0.03,
    0.04,
    0.08,  # 12-17
    0.10,
    0.08,
    0.06,
    0.05,
    0.04,
    0.03,  # 18-23
]


def generate_dhw_profile(
    building_type: str,
    floor_area_m2: float,
    config: CalculationConfig | None = None,
) -> list[float]:
    """Generate 8,760h domestic hot water demand (kWh/h).

    Uses fixed daily shape with morning and evening peaks.
    Seasonality: +10% in winter, -10% in summer.

    Args:
        building_type: BuildingType enum value as string
        floor_area_m2: Total floor area in m²

    Returns:
        List of 8,760 hourly DHW demand values in kWh.
    """
    # config param reserved for future per-building-type DHW peak overrides
    _ = config
    if not math.isfinite(floor_area_m2) or floor_area_m2 <= 0.0:
        return [0.0] * 8760

    peak_w_per_m2 = DHW_PEAK.get(building_type.upper(), 6.0)
    peak_kw = peak_w_per_m2 * floor_area_m2 / 1000.0

    profile: list[float] = []
    for h in range(8760):
        day = h // 24
        hour = h % 24
        shape = _HOURLY_SHAPE[hour]
        # Seasonal factor: more DHW in winter
        seasonal = 1.0 + 0.1 * math.cos(2 * math.pi * day / 365)
        demand = peak_kw * shape * 24 * seasonal  # distribute daily total across shape
        profile.append(round(demand, 3))

    return profile
