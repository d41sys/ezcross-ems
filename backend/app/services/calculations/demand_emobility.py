"""EV charging demand profile."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.services.config_service import CalculationConfig

# EV charging pattern: mostly evening/night charging
_HOURLY_SHAPE = [
    0.10,
    0.10,
    0.09,
    0.08,
    0.06,
    0.04,  # 0-5 (night charging)
    0.02,
    0.01,
    0.01,
    0.01,
    0.01,
    0.01,  # 6-11 (low during work hours)
    0.01,
    0.01,
    0.01,
    0.01,
    0.02,
    0.04,  # 12-17
    0.08,
    0.10,
    0.10,
    0.10,
    0.10,
    0.10,  # 18-23 (evening charging)
]


def generate_emobility_profile(
    num_chargers: int,
    charger_kw: float,
    utilization: float = 0.3,
    config: CalculationConfig | None = None,
) -> list[float]:
    """Generate 8,760h EV charging demand profile (kWh/h).

    Uses evening/night charging pattern typical for workplace and residential.

    Args:
        num_chargers: Number of EV chargers
        charger_kw: Power per charger (kW)
        utilization: Average utilization factor (default 0.3 = 30%)

    Returns:
        List of 8,760 hourly EV charging demand values in kWh.
    """
    # config param reserved for future charger utilization overrides
    _ = config
    if (
        num_chargers <= 0
        or not math.isfinite(charger_kw)
        or charger_kw <= 0.0
        or not math.isfinite(utilization)
        or utilization <= 0.0
    ):
        return [0.0] * 8760

    peak_kw = num_chargers * charger_kw * utilization

    profile: list[float] = []
    for h in range(8760):
        hour = h % 24
        shape = _HOURLY_SHAPE[hour]
        demand = peak_kw * shape * 24  # distribute daily total
        profile.append(round(demand, 3))

    return profile
