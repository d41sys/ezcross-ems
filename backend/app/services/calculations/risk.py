"""
Multi-dimensional risk scoring for scenarios.
All pure functions.
"""

from __future__ import annotations

import math
from types import MappingProxyType
from typing import Any

_MARKET_RISK: MappingProxyType[str, float] = MappingProxyType(
    {
        "fcr": 0.25,
        "ffr": 0.35,
        "afrr": 0.45,
        "mfrr": 0.55,
        "imbalance": 0.75,
        "capacity": 0.15,
        # map existing enum values
        "frequency": 0.30,
        "balancing": 0.50,
        "day_ahead": 0.20,
        "intraday": 0.35,
        "congestion": 0.25,
        "demand_management": 0.20,
    }
)

_STRATEGY_AVAIL: MappingProxyType[str, float] = MappingProxyType(
    {
        "conservative": 0.95,
        "balanced": 0.85,
        "aggressive": 0.70,
        # map existing enum values
        "self_consumption": 0.95,
        "market_maximizer": 0.70,
    }
)

_COUNTRY_REG: MappingProxyType[str, float] = MappingProxyType(
    {
        "NL": 0.2,
        "SE": 0.3,
        "BE": 0.4,
    }
)


def _normalize_zero(value: float) -> float:
    """Normalize -0.0 to 0.0 for deterministic, JSON-safe outputs."""
    return 0.0 if value == 0.0 else value


def _require_unit_float(value: Any, name: str) -> float:
    """Validate that *value* is a finite non-bool real number in [0.0, 1.0]."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(
            f"{name} must be a finite real number in [0.0, 1.0], "
            f"got {type(value).__name__}"
        )
    try:
        result = float(value)
    except OverflowError as exc:
        raise ValueError(f"{name} is out of finite float range") from exc
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if result < 0.0 or result > 1.0:
        raise ValueError(f"{name} must be in [0.0, 1.0], got {result}")
    return _normalize_zero(result)


def _require_non_empty_str(value: Any, name: str) -> str:
    """Validate that *value* is a non-empty string."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value.strip()


def calc_risk_score(
    market_volatility: float,  # 0-1: low=0, high=1
    asset_availability: float,  # 0-1: avg availability of assets
    weather_uncertainty: float,  # 0-1: weather-dependent fraction of capacity
    regulatory_risk: float,  # 0-1: country/market specific
) -> dict[str, object]:
    """
    Returns risk score per dimension (0-4 scale) and aggregate.
    """
    mv = _require_unit_float(market_volatility, "market_volatility")
    aa = _require_unit_float(asset_availability, "asset_availability")
    wu = _require_unit_float(weather_uncertainty, "weather_uncertainty")
    rr = _require_unit_float(regulatory_risk, "regulatory_risk")

    dimensions: dict[str, float] = {
        "market_volatility": _normalize_zero(round(mv * 4.0, 1)),
        "asset_availability": _normalize_zero(round((1.0 - aa) * 4.0, 1)),
        "weather_uncertainty": _normalize_zero(round(wu * 4.0, 1)),
        "regulatory_risk": _normalize_zero(round(rr * 4.0, 1)),
    }
    aggregate = _normalize_zero(
        round(math.fsum(dimensions.values()) / len(dimensions), 1)
    )

    if aggregate < 1.0:
        risk_level = "low"
    elif aggregate < 2.0:
        risk_level = "medium"
    elif aggregate < 3.0:
        risk_level = "high"
    else:
        risk_level = "critical"

    return {**dimensions, "aggregate": aggregate, "risk_level": risk_level}


def scenario_risk_profile(
    strategy: str,
    market_service_type: str,
    country: str,
    solar_fraction: float = 0.0,  # fraction of capacity that is weather-dependent
) -> dict[str, object]:
    """Compute risk profile for a scenario."""
    strategy_key = _require_non_empty_str(strategy, "strategy").lower()
    market_key = _require_non_empty_str(
        market_service_type, "market_service_type"
    ).lower()
    country_key = _require_non_empty_str(country, "country").upper()
    weather = _require_unit_float(solar_fraction, "solar_fraction")

    market_vol = _MARKET_RISK.get(market_key, 0.5)
    availability = _STRATEGY_AVAIL.get(strategy_key, 0.85)
    regulatory = _COUNTRY_REG.get(country_key, 0.3)

    return calc_risk_score(market_vol, availability, weather, regulatory)
