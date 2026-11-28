"""Space heating demand based on degree-day model."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.services.config_service import CalculationConfig

# Specific heat loss coefficient per building type (W/m²K)
SPECIFIC_LOSS: dict[str, float] = {
    "RESIDENTIAL": 1.5,
    "OFFICE": 1.8,
    "SCHOOL": 2.0,
    "RETAIL": 2.2,
    "HOTEL": 1.6,
    "WAREHOUSE": 3.0,
    "PRODUCTION": 2.5,
    "MIXED": 1.8,
}

T_SET_DEFAULT = 20.0  # °C indoor setpoint
T_DESIGN: dict[str, float] = {  # °C outdoor design temperature
    "NL": -7.0,
    "SE": -17.0,
    "BE": -8.0,
}


def generate_heating_profile(
    temps: list[float],
    building_type: str,
    floor_area_m2: float,
    t_set: float = T_SET_DEFAULT,
    country: str = "NL",
    config: CalculationConfig | None = None,
) -> list[float]:
    """Generate 8,760h space heating demand profile (kWh per hour).

    Uses degree-hour method: Q_h = U_spec * A * max(0, T_set - T_outdoor) / 1000

    Args:
        temps: 8,760 outdoor temperatures (°C)
        building_type: BuildingType enum value as string
        floor_area_m2: Total floor area in m²
        t_set: Indoor setpoint temperature (default 20°C)
        country: Country code for design temperature reference
        config: Optional CalculationConfig for overriding module-level constants.

    Returns:
        List of 8,760 hourly heating demand values in kWh.
    """
    if config:
        heating_cfg = config.get("heating", {})
        specific_loss_cfg = heating_cfg.get("specific_loss", {}) if heating_cfg else {}
        u_spec: float = float(
            specific_loss_cfg.get(building_type, SPECIFIC_LOSS.get(building_type, 1.8))
        )
        t_set = float(heating_cfg.get("t_set_default", t_set) if heating_cfg else t_set)
    else:
        u_spec = SPECIFIC_LOSS.get(building_type, 1.8)

    profile: list[float] = []
    for t_out in temps:
        delta_t = max(0.0, t_set - t_out)
        # W = W/m²K * m² * K → kW = W / 1000
        q_kw = u_spec * floor_area_m2 * delta_t / 1000.0
        profile.append(round(q_kw, 3))

    return profile


# Keep math import used by other modules that may import from this one
_ = math  # noqa: F841
