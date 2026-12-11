"""
Scenario KPI computation service — pure functions only.

No database imports. Accepts ORM objects as plain data carriers (no DB calls
are made within these functions).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from types import MappingProxyType
from typing import Any, Final

HOURS_ACTIVE: Final[Mapping[str, int]] = MappingProxyType(
    {
        "DAY_AHEAD": 8760,
        "INTRADAY": 4380,
        "BALANCING": 876,
        "FREQUENCY": 8760,
        "CONGESTION": 2190,
        "DEMAND_MANAGEMENT": 1460,
    }
)

ENERGY_PRICED: Final[frozenset[str]] = frozenset({"DAY_AHEAD", "INTRADAY"})

CO2_FACTORS: Final[Mapping[str, float]] = MappingProxyType(
    {
        "NL": 0.4,
        "BE": 0.4,
        "SE": 0.1,
    }
)

_MAX_TEXT_LEN: Final[int] = 128


def _validate_non_empty_str(value: Any, name: str) -> str:
    """Validate a non-empty string without ASCII control characters or NUL bytes."""
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a non-empty string")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise ValueError(f"{name} must not contain control characters")
    cleaned = value.strip()
    if not cleaned or len(cleaned) > _MAX_TEXT_LEN:
        raise ValueError(
            f"{name} must be a non-empty string (<= {_MAX_TEXT_LEN} chars)"
        )
    return cleaned


def _validate_non_negative_float(value: Any, name: str) -> float:
    """Validate a finite, non-boolean, non-negative numeric value."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite non-negative number")
    result = float(value)
    if not math.isfinite(result) or result < 0.0:
        raise ValueError(f"{name} must be a finite non-negative number")
    return result


def _validate_weight(value: Any, name: str) -> float:
    """Validate a finite, non-boolean weight in [0.0, 1.0]."""
    weight = _validate_non_negative_float(value, name)
    if weight > 1.0:
        raise ValueError(f"{name} must be between 0.0 and 1.0")
    return weight


def _validate_sequence(value: Any, name: str) -> Sequence[Any]:
    """Validate a non-string, non-bytes sequence."""
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a sequence")
    return value


def _ensure_finite(value: float, name: str) -> float:
    """Ensure a computed numeric KPI did not overflow to NaN or infinity."""
    if not math.isfinite(value):
        raise ValueError(f"{name} overflowed to a non-finite value")
    return value


def _extract_flex_values(flex_hours: Sequence[Any], required_key: str) -> list[float]:
    """Validate flex hour entries and extract non-negative finite values."""
    seq = _validate_sequence(flex_hours, "flex_hours")
    values: list[float] = []
    for idx, entry in enumerate(seq):
        if not isinstance(entry, Mapping):
            raise ValueError(f"flex_hours[{idx}] must be a mapping")
        if required_key not in entry:
            raise ValueError(f"flex_hours[{idx}] is missing {required_key!r}")
        values.append(
            _validate_non_negative_float(
                entry[required_key], f"flex_hours[{idx}][{required_key!r}]"
            )
        )
    return values


def _solar_gen_kw(capacity_kw: float, hour: int) -> float:
    """Simple solar generation profile: bell curve peak at solar noon."""
    cap = _validate_non_negative_float(capacity_kw, "capacity_kw")
    if isinstance(hour, bool) or not isinstance(hour, int) or not (0 <= hour <= 23):
        raise ValueError("hour must be an integer between 0 and 23")
    if hour < 6 or hour >= 19:
        return 0.0
    angle = math.pi * (hour - 6) / 14
    return _ensure_finite(cap * 0.85 * math.sin(angle), "solar_gen_kw")


def _get_price(market: Any, price_assumption: str) -> float:
    """Extract price from market's price_range_eur mapping."""
    if market is None:
        raise ValueError("market must not be None")
    key = _validate_non_empty_str(price_assumption, "price_assumption")
    pr = getattr(market, "price_range_eur", None)
    if pr is None:
        return 0.0
    if not isinstance(pr, Mapping):
        raise ValueError("market.price_range_eur must be a mapping or None")
    if key in pr and pr[key] is not None:
        raw_value = pr[key]
    elif "avg" in pr and pr["avg"] is not None:
        raw_value = pr["avg"]
    else:
        return 0.0
    return _validate_non_negative_float(raw_value, "market price")


def _compute_self_consumption(
    flex_hours: Sequence[Mapping[str, Any]],
    assets: Sequence[Any],
    country: str,
) -> dict[str, Any]:
    """Compute KPIs for SELF_CONSUMPTION strategy."""
    country_code = _validate_non_empty_str(country, "country").upper()
    assets_seq = _validate_sequence(assets, "assets")
    flex_downs = _extract_flex_values(flex_hours, "flex_down_kw")

    solar_caps: list[float] = []
    total_capacity_kw = 0.0
    for idx, asset in enumerate(assets_seq):
        if asset is None:
            raise ValueError(f"assets[{idx}] must not be None")
        raw_type = getattr(asset, "asset_type", None)
        if raw_type is None:
            raise ValueError(f"assets[{idx}].asset_type must not be None")
        asset_type = _validate_non_empty_str(str(raw_type), f"assets[{idx}].asset_type")
        cap = _validate_non_negative_float(
            getattr(asset, "capacity_kw", None), f"assets[{idx}].capacity_kw"
        )
        total_capacity_kw = _ensure_finite(total_capacity_kw + cap, "total_capacity_kw")
        if asset_type.split(".")[-1] == "SOLAR_PV":
            solar_caps.append(cap)

    solar_gen_kw_avg = _ensure_finite(
        sum(_solar_gen_kw(cap, h) for cap in solar_caps for h in range(24)) / 24.0,
        "solar_gen_kw_avg",
    )

    avg_flex_down_kw = _ensure_finite(
        sum(flex_downs) / max(1, len(flex_downs)),
        "avg_flex_down_kw",
    )
    self_consumption_rate = min(
        100.0, (avg_flex_down_kw / max(1.0, solar_gen_kw_avg)) * 100.0
    )

    peak_demand_kw = _ensure_finite(total_capacity_kw * 0.6, "peak_demand_kw")
    peak_reduction_pct = min(
        25.0, (avg_flex_down_kw / max(1.0, peak_demand_kw)) * 100.0
    )

    co2_factor = CO2_FACTORS.get(country_code, 0.4)
    solar_gen_kwh_annual = _ensure_finite(
        solar_gen_kw_avg * 8760.0, "solar_gen_kwh_annual"
    )
    co2_reduction_kg = _ensure_finite(
        solar_gen_kwh_annual * co2_factor, "co2_reduction_kg"
    )

    return {
        "annual_revenue_eur": 0.0,
        "self_consumption_rate": round(self_consumption_rate, 4),
        "peak_reduction_pct": round(peak_reduction_pct, 4),
        "co2_reduction_kg": round(co2_reduction_kg, 4),
        "risk_score": 0.0,
    }


def _compute_market_maximizer(
    flex_hours: Sequence[Mapping[str, Any]],
    eligible_markets: Sequence[Any],
    parameters: Mapping[str, Any],
    country: str,
) -> dict[str, Any]:
    """Compute KPIs for MARKET_MAXIMIZER strategy."""
    _validate_non_empty_str(country, "country")
    if not isinstance(parameters, Mapping):
        raise ValueError("parameters must be a mapping")
    raw_price_assumption = parameters.get("price_assumption", "avg")
    price_assumption = _validate_non_empty_str(raw_price_assumption, "price_assumption")

    markets_seq = _validate_sequence(eligible_markets, "eligible_markets")
    flex_ups = _extract_flex_values(flex_hours, "flex_up_kw")

    avg_flex_up_kw = _ensure_finite(
        sum(flex_ups) / max(1, len(flex_ups)),
        "avg_flex_up_kw",
    )
    committed_kw = _ensure_finite(avg_flex_up_kw * 0.9, "committed_kw")

    annual_revenue_eur = 0.0
    for idx, market in enumerate(markets_seq):
        if market is None:
            raise ValueError(f"eligible_markets[{idx}] must not be None")
        raw_stype = getattr(market, "service_type", None)
        if raw_stype is None:
            raise ValueError(f"eligible_markets[{idx}].service_type must not be None")
        stype = _validate_non_empty_str(
            str(raw_stype), f"eligible_markets[{idx}].service_type"
        ).split(".")[-1]
        hours = HOURS_ACTIVE.get(stype, 8760)
        price = _get_price(market, price_assumption)
        if stype in ENERGY_PRICED:
            committed_kwh = committed_kw * hours
            delta = (committed_kwh / 1000.0) * price
        else:
            delta = (committed_kw / 1000.0) * price * hours
        annual_revenue_eur = _ensure_finite(
            annual_revenue_eur + delta, "annual_revenue_eur"
        )

    co2_reduction_kg = _ensure_finite(
        annual_revenue_eur / 150.0 * 50.0, "co2_reduction_kg"
    )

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
    cleaned_strategy = _validate_non_empty_str(strategy, "strategy")
    if not isinstance(parameters, Mapping):
        raise ValueError("parameters must be a mapping")
    params_snapshot: dict[str, Any] = dict(parameters)
    cleaned_country = _validate_non_empty_str(country, "country").upper()
    _validate_sequence(flex_hours, "flex_hours")
    _validate_sequence(assets, "assets")
    _validate_sequence(eligible_markets, "eligible_markets")

    if cleaned_strategy == "SELF_CONSUMPTION":
        return _compute_self_consumption(flex_hours, assets, cleaned_country)

    if cleaned_strategy == "MARKET_MAXIMIZER":
        return _compute_market_maximizer(
            flex_hours, eligible_markets, params_snapshot, cleaned_country
        )

    if cleaned_strategy == "BALANCED":
        sc_weight = _validate_weight(
            params_snapshot.get("self_consumption_weight", 0.5),
            "self_consumption_weight",
        )
        mk_weight = _validate_weight(
            params_snapshot.get("market_weight", 0.5),
            "market_weight",
        )
        if sc_weight + mk_weight > 1.0 + 1e-9:
            raise ValueError(
                "self_consumption_weight + market_weight must not exceed 1.0"
            )

        sc_kpis = _compute_self_consumption(flex_hours, assets, cleaned_country)
        mm_kpis = _compute_market_maximizer(
            flex_hours, eligible_markets, params_snapshot, cleaned_country
        )

        annual_revenue_eur = _ensure_finite(
            mm_kpis["annual_revenue_eur"] * mk_weight * 0.5,
            "annual_revenue_eur",
        )
        self_consumption_rate = _ensure_finite(
            sc_kpis["self_consumption_rate"] * sc_weight + 30.0 * mk_weight,
            "self_consumption_rate",
        )
        peak_reduction_pct = _ensure_finite(
            sc_kpis["peak_reduction_pct"] * sc_weight + 5.0 * mk_weight,
            "peak_reduction_pct",
        )
        co2_reduction_kg = _ensure_finite(
            sc_kpis["co2_reduction_kg"] * sc_weight
            + mm_kpis["co2_reduction_kg"] * mk_weight,
            "co2_reduction_kg",
        )
        risk_score = _ensure_finite(0.8 * mk_weight, "risk_score")

        return {
            "annual_revenue_eur": round(annual_revenue_eur, 4),
            "self_consumption_rate": round(self_consumption_rate, 4),
            "peak_reduction_pct": round(peak_reduction_pct, 4),
            "co2_reduction_kg": round(co2_reduction_kg, 4),
            "risk_score": round(risk_score, 4),
        }

    raise ValueError(f"Unknown strategy: {strategy!r}")
