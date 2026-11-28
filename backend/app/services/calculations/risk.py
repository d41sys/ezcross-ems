"""
Multi-dimensional risk scoring for scenarios.
All pure functions.
"""

from __future__ import annotations


def calc_risk_score(
    market_volatility: float,  # 0-1: low=0, high=1
    asset_availability: float,  # 0-1: avg availability of assets
    weather_uncertainty: float,  # 0-1: weather-dependent fraction of capacity
    regulatory_risk: float,  # 0-1: country/market specific
) -> dict[str, object]:
    """
    Returns risk score per dimension (0-4 scale) and aggregate.
    """
    dimensions: dict[str, float] = {
        "market_volatility": round(market_volatility * 4, 1),
        "asset_availability": round((1 - asset_availability) * 4, 1),
        "weather_uncertainty": round(weather_uncertainty * 4, 1),
        "regulatory_risk": round(regulatory_risk * 4, 1),
    }
    aggregate = round(sum(dimensions.values()) / len(dimensions), 1)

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
    MARKET_RISK: dict[str, float] = {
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
    STRATEGY_AVAIL: dict[str, float] = {
        "conservative": 0.95,
        "balanced": 0.85,
        "aggressive": 0.70,
        # map existing enum values
        "self_consumption": 0.95,
        "market_maximizer": 0.70,
    }
    COUNTRY_REG: dict[str, float] = {
        "NL": 0.2,
        "SE": 0.3,
        "BE": 0.4,
    }

    market_vol = MARKET_RISK.get(market_service_type.lower(), 0.5)
    availability = STRATEGY_AVAIL.get(strategy.lower(), 0.85)
    weather = solar_fraction
    regulatory = COUNTRY_REG.get(country.upper(), 0.3)

    return calc_risk_score(market_vol, availability, weather, regulatory)
