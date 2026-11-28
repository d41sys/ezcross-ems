"""
Scenario KPI computation service — pure functions only.

No database imports. Accepts ORM objects as plain data carriers (no DB calls
are made within these functions).
"""

import math
from typing import Any

HOURS_ACTIVE: dict[str, int] = {
    "DAY_AHEAD": 8760,
    "INTRADAY": 4380,
    "BALANCING": 876,
    "FREQUENCY": 8760,
    "CONGESTION": 2190,
    "DEMAND_MANAGEMENT": 1460,
}

ENERGY_PRICED: set[str] = {"DAY_AHEAD", "INTRADAY"}

CO2_FACTORS: dict[str, float] = {
    "NL": 0.4,
    "BE": 0.4,
    "SE": 0.1,
}


def _solar_gen_kw(capacity_kw: float, hour: int) -> float:
    """Simple solar generation profile: bell curve peak at solar noon."""
    if hour < 6 or hour >= 19:
        return 0.0
    angle = math.pi * (hour - 6) / 14
    return capacity_kw * 0.85 * math.sin(angle)


def _get_price(market: Any, price_assumption: str) -> float:
    """Extract price from market's price_range_eur dict."""
    pr = market.price_range_eur
    if not pr:
        return 0.0
    if isinstance(pr, dict):
        value = pr.get(price_assumption) or pr.get("avg") or 0.0
        return float(value)
    return 0.0


def _compute_self_consumption(
    flex_hours: list[dict[str, Any]],
    assets: list[Any],
    country: str,
) -> dict[str, Any]:
    """Compute KPIs for SELF_CONSUMPTION strategy."""
    solar_assets = [a for a in assets if str(a.asset_type).split(".")[-1] == "SOLAR_PV"]
    solar_gen_kw_avg = (
        sum(_solar_gen_kw(a.capacity_kw, h) for a in solar_assets for h in range(24))
        / 24
    )

    avg_flex_down_kw = sum(h["flex_down_kw"] for h in flex_hours) / max(
        1, len(flex_hours)
    )
    self_consumption_rate = min(
        100.0, (avg_flex_down_kw / max(1.0, solar_gen_kw_avg)) * 100
    )

    total_capacity_kw = sum(a.capacity_kw for a in assets)
    peak_demand_kw = total_capacity_kw * 0.6
    avg_flex_down_kw_val = sum(h["flex_down_kw"] for h in flex_hours) / max(
        1, len(flex_hours)
    )
    peak_reduction_pct = min(
        25.0, (avg_flex_down_kw_val / max(1.0, peak_demand_kw)) * 100
    )

    co2_factor = CO2_FACTORS.get(country.upper(), 0.4)
    solar_gen_kwh_annual = solar_gen_kw_avg * 8760
    co2_reduction_kg = solar_gen_kwh_annual * co2_factor

    return {
        "annual_revenue_eur": 0.0,
        "self_consumption_rate": round(self_consumption_rate, 4),
        "peak_reduction_pct": round(peak_reduction_pct, 4),
        "co2_reduction_kg": round(co2_reduction_kg, 4),
        "risk_score": 0.0,
    }


def _compute_market_maximizer(
    flex_hours: list[dict[str, Any]],
    eligible_markets: list[Any],
    parameters: dict[str, Any],
    country: str,
) -> dict[str, Any]:
    """Compute KPIs for MARKET_MAXIMIZER strategy."""
    price_assumption = parameters.get("price_assumption", "avg")

    avg_flex_up_kw = sum(h["flex_up_kw"] for h in flex_hours) / max(1, len(flex_hours))
    committed_kw = avg_flex_up_kw * 0.9

    annual_revenue_eur = 0.0
    for market in eligible_markets:
        stype = str(market.service_type).split(".")[-1]
        hours = HOURS_ACTIVE.get(stype, 8760)
        price = _get_price(market, price_assumption)
        if stype in ENERGY_PRICED:
            committed_kwh = committed_kw * hours
            annual_revenue_eur += (committed_kwh / 1000.0) * price
        else:
            annual_revenue_eur += (committed_kw / 1000.0) * price * hours

    co2_reduction_kg = annual_revenue_eur / 150.0 * 50.0

    return {
        "annual_revenue_eur": round(annual_revenue_eur, 4),
        "self_consumption_rate": 30.0,
        "peak_reduction_pct": 5.0,
        "co2_reduction_kg": round(co2_reduction_kg, 4),
        "risk_score": 0.8,
    }


def compute_scenario_kpis(
    flex_hours: list[dict[str, Any]],
    assets: list[Any],
    eligible_markets: list[Any],
    strategy: str,
    parameters: dict[str, Any],
    country: str,
) -> dict[str, Any]:
    """
    Compute KPI dict for a given scenario strategy.

    Parameters
    ----------
    flex_hours:
        24 dicts with keys: hour, flex_up_kw, flex_down_kw.
    assets:
        Asset ORM objects (no DB calls made here).
    eligible_markets:
        MarketService ORM objects for this project's country.
    strategy:
        One of "SELF_CONSUMPTION", "MARKET_MAXIMIZER", "BALANCED".
    parameters:
        ScenarioParameters fields as a plain dict.
    country:
        ISO country code "NL", "SE", or "BE".

    Returns
    -------
    dict with keys: annual_revenue_eur, self_consumption_rate,
    peak_reduction_pct, co2_reduction_kg, risk_score.
    """
    if strategy == "SELF_CONSUMPTION":
        return _compute_self_consumption(flex_hours, assets, country)

    if strategy == "MARKET_MAXIMIZER":
        return _compute_market_maximizer(
            flex_hours, eligible_markets, parameters, country
        )

    if strategy == "BALANCED":
        sc_weight = float(parameters.get("self_consumption_weight", 0.5))
        mk_weight = float(parameters.get("market_weight", 0.5))

        sc_kpis = _compute_self_consumption(flex_hours, assets, country)
        mm_kpis = _compute_market_maximizer(
            flex_hours, eligible_markets, parameters, country
        )

        annual_revenue_eur = mm_kpis["annual_revenue_eur"] * mk_weight * 0.5
        self_consumption_rate = (
            sc_kpis["self_consumption_rate"] * sc_weight + 30.0 * mk_weight
        )
        peak_reduction_pct = sc_kpis["peak_reduction_pct"] * sc_weight + 5.0 * mk_weight
        co2_reduction_kg = (
            sc_kpis["co2_reduction_kg"] * sc_weight
            + mm_kpis["co2_reduction_kg"] * mk_weight
        )
        risk_score = 0.8 * mk_weight

        return {
            "annual_revenue_eur": round(annual_revenue_eur, 4),
            "self_consumption_rate": round(self_consumption_rate, 4),
            "peak_reduction_pct": round(peak_reduction_pct, 4),
            "co2_reduction_kg": round(co2_reduction_kg, 4),
            "risk_score": round(risk_score, 4),
        }

    raise ValueError(f"Unknown strategy: {strategy!r}")
