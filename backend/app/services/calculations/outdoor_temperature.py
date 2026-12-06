"""Synthetic hourly outdoor temperature profiles for NL, SE, BE."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.services.config_service import CalculationConfig

# Country-specific temperature parameters:
# (T_mean, T_amplitude_annual, T_amplitude_daily)
# T_mean: annual mean temperature (°C)
# T_amplitude_annual: half-range of annual sinusoidal (°C)
# T_amplitude_daily: half-range of daily sinusoidal (°C)
COUNTRY_PARAMS: dict[str, tuple[float, float, float]] = {
    "NL": (10.0, 12.0, 4.0),  # -2°C winter, 22°C summer
    "SE": (2.5, 17.5, 4.0),  # -15°C winter, 20°C summer
    "BE": (12.0, 12.0, 4.0),  # 0°C winter, 24°C summer
}


def generate_temperature_profile(
    country: str,
    config: CalculationConfig | None = None,
) -> list[float]:
    """Generate 8,760 hourly outdoor temperatures for a given country.

    Uses sinusoidal model:
    T(h) = T_mean - T_amp_annual * cos(2π * dayofyear / 365)
           + T_amp_daily * sin(2π * hourofday / 24 - π/2)

    Winter minimum around Jan 15 (day ~15), summer max around Jul 15 (day ~196).

    Args:
        country: "NL", "SE", or "BE"
        config: Optional CalculationConfig (reserved for future weather overrides).

    Returns:
        List of 8,760 hourly temperatures in °C.
    """
    # config param reserved for future country-specific weather overrides
    _ = config
    params = COUNTRY_PARAMS.get(country.strip().upper(), COUNTRY_PARAMS["NL"])
    t_mean, t_amp_annual, t_amp_daily = params

    temps: list[float] = []
    for h in range(8760):
        day = h // 24
        hour = h % 24
        # Annual cycle: winter cold (cos peak at day 0), summer warm
        annual = -t_amp_annual * math.cos(2 * math.pi * day / 365)
        # Daily cycle: coldest at ~3am, warmest at ~15pm
        daily = t_amp_daily * math.sin(2 * math.pi * hour / 24 - math.pi / 2)
        temps.append(round(t_mean + annual + daily, 2))

    return temps
