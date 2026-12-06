# All pure functions, no DB calls
from __future__ import annotations

import math
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.services.config_service import CalculationConfig

# CAPEX reference costs (EUR/kW or EUR/kWh)
# Keys match lower-cased AssetType enum values
CAPEX_EUR_PER_KW: dict[str, float] = {
    "solar_pv": 900,
    "wind_turbine": 1400,
    "battery": 400,  # per kWh
    "heat_pump": 800,
    "chp": 1200,
    "boiler": 150,
    "ev_charger": 2000,
    "solar_thermal": 600,
    # spec aliases
    "battery_storage": 400,
    "electric_boiler": 150,
}

# OPEX as fraction of CAPEX per year
OPEX_FRACTION: dict[str, float] = {
    "solar_pv": 0.015,
    "wind_turbine": 0.025,
    "battery": 0.01,
    "heat_pump": 0.02,
    "chp": 0.04,
    "boiler": 0.01,
    "ev_charger": 0.02,
    "solar_thermal": 0.015,
    # spec aliases
    "battery_storage": 0.01,
    "electric_boiler": 0.01,
}

LIFETIME_YEARS: dict[str, int] = {
    "solar_pv": 25,
    "wind_turbine": 20,
    "battery": 15,
    "heat_pump": 20,
    "chp": 15,
    "boiler": 20,
    "ev_charger": 10,
    "solar_thermal": 20,
    # spec aliases
    "battery_storage": 15,
    "electric_boiler": 20,
}


def _normalize_zero(value: float) -> float:
    """Normalize -0.0 to 0.0 for clean deterministic and JSON-safe floats."""
    return 0.0 if value == 0.0 else value


def _require_finite_float(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
) -> float:
    """Validate that *value* is a finite non-bool real number meeting bounds."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(
            f"{name} must be a finite real number, got {type(value).__name__}"
        )
    try:
        result = float(value)
    except OverflowError as exc:
        raise ValueError(f"{name} is out of finite float range") from exc
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if min_value is not None and result < min_value:
        raise ValueError(f"{name} must be >= {min_value}, got {result}")
    return _normalize_zero(result)


def _require_positive_int(value: Any, name: str) -> int:
    """Validate that *value* is a positive non-bool integer."""
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a positive integer, got bool")
    if isinstance(value, int):
        result = value
    elif isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            raise ValueError(f"{name} must be a positive integer, got {value!r}")
        result = int(value)
    else:
        raise ValueError(
            f"{name} must be a positive integer, got {type(value).__name__}"
        )
    if result < 1:
        raise ValueError(f"{name} must be >= 1, got {result}")
    try:
        float(result)
    except OverflowError as exc:
        raise ValueError(f"{name} is out of finite float range") from exc
    return result


def _ensure_finite_output(value: float, name: str) -> float:
    """Verify a computed float is finite and normalize -0.0."""
    if not math.isfinite(value):
        raise ValueError(f"{name} produced a non-finite result: {value!r}")
    return _normalize_zero(value)


def _validate_config(config: CalculationConfig | None) -> Mapping[str, Any] | None:
    """Ensure optional *config* is a mapping without mutating it."""
    if config is None:
        return None
    if not isinstance(config, Mapping):
        raise ValueError(
            f"config must be a mapping or None, got {type(config).__name__}"
        )
    return config


def _get_submapping(
    container: Mapping[str, Any],
    key: str,
    path: str,
) -> Mapping[str, Any]:
    """Safely fetch an optional nested mapping from *container*."""
    sub = container.get(key)
    if sub is None:
        return {}
    if not isinstance(sub, Mapping):
        raise ValueError(f"{path}.{key} must be a mapping, got {type(sub).__name__}")
    return sub


def _normalise(asset_type: str) -> str:
    """Normalise asset type to lowercase key used in cost tables."""
    if not isinstance(asset_type, str) or not asset_type.strip():
        raise ValueError("asset_type must be a non-empty string")
    return asset_type.strip().lower()


def _pv_annuity_factor(discount_rate: float, lifetime_years: int) -> float:
    """Compute present-value annuity factor (1 - (1 + r)^-n) / r stably."""
    if discount_rate == 0.0:
        return _ensure_finite_output(float(lifetime_years), "pv_factor")
    # log1p / expm1 avoids catastrophic cancellation near r = 0 and overflow at huge r.
    exponent = -lifetime_years * math.log1p(discount_rate)
    factor = -math.expm1(exponent) / discount_rate
    return _ensure_finite_output(factor, "pv_factor")


def calc_capex(
    asset_type: str,
    capacity_kw: float,
    config: CalculationConfig | None = None,
) -> float:
    """Total CAPEX in EUR. Battery uses kWh capacity."""
    key = _normalise(asset_type)
    capacity = _require_finite_float(capacity_kw, "capacity_kw", min_value=0.0)
    cfg = _validate_config(config)

    default_rate = CAPEX_EUR_PER_KW.get(key, 1000.0)
    if cfg is not None:
        costs_cfg = _get_submapping(cfg, "costs", "config")
        capex_rates = _get_submapping(costs_cfg, "capex_eur_per_kw", "config.costs")
        raw_rate: Any = capex_rates[key] if key in capex_rates else default_rate
    else:
        raw_rate = default_rate

    rate = _require_finite_float(raw_rate, "capex_eur_per_kw", min_value=0.0)
    return _ensure_finite_output(rate * capacity, "capex")


def calc_annual_opex(
    asset_type: str,
    capacity_kw: float,
    config: CalculationConfig | None = None,
) -> float:
    """Annual OPEX in EUR/year."""
    key = _normalise(asset_type)
    capex = calc_capex(asset_type, capacity_kw, config)
    cfg = _validate_config(config)

    default_fraction = OPEX_FRACTION.get(key, 0.02)
    if cfg is not None:
        costs_cfg = _get_submapping(cfg, "costs", "config")
        opex_fractions = _get_submapping(costs_cfg, "opex_fraction", "config.costs")
        raw_fraction: Any = (
            opex_fractions[key] if key in opex_fractions else default_fraction
        )
    else:
        raw_fraction = default_fraction

    fraction = _require_finite_float(raw_fraction, "opex_fraction", min_value=0.0)
    return _ensure_finite_output(capex * fraction, "annual_opex")


def calc_lcoe(
    asset_type: str,
    capacity_kw: float,
    annual_energy_kwh: float,
    discount_rate: float = 0.05,
    config: CalculationConfig | None = None,
) -> float:
    """Levelized Cost of Energy in EUR/kWh."""
    key = _normalise(asset_type)
    _require_finite_float(capacity_kw, "capacity_kw", min_value=0.0)
    energy = _require_finite_float(annual_energy_kwh, "annual_energy_kwh")
    base_dr = _require_finite_float(discount_rate, "discount_rate", min_value=0.0)
    cfg = _validate_config(config)

    default_lifetime = LIFETIME_YEARS.get(key, 20)
    if cfg is not None:
        costs_cfg = _get_submapping(cfg, "costs", "config")
        lifetime_cfg = _get_submapping(costs_cfg, "lifetime_years", "config.costs")
        raw_lifetime: Any = (
            lifetime_cfg[key] if key in lifetime_cfg else default_lifetime
        )
        raw_dr: Any = (
            costs_cfg["discount_rate"] if "discount_rate" in costs_cfg else base_dr
        )
    else:
        raw_lifetime = default_lifetime
        raw_dr = base_dr

    lifetime = _require_positive_int(raw_lifetime, "lifetime_years")
    dr = _require_finite_float(raw_dr, "discount_rate", min_value=0.0)

    capex = calc_capex(asset_type, capacity_kw, config)
    opex = calc_annual_opex(asset_type, capacity_kw, config)

    if energy <= 0.0:
        return 0.0

    pv_factor = _pv_annuity_factor(dr, lifetime)
    opex_pv = _ensure_finite_output(opex * pv_factor, "opex_pv")
    try:
        total_cost = _ensure_finite_output(math.fsum([capex, opex_pv]), "total_cost")
    except OverflowError as exc:
        raise ValueError("total_cost overflowed finite float range") from exc
    total_energy = _ensure_finite_output(energy * lifetime, "total_energy")
    return _ensure_finite_output(total_cost / total_energy, "lcoe")


def calc_npv(
    capex: float,
    annual_revenue: float,
    annual_opex: float,
    discount_rate: float = 0.05,
    lifetime_years: int = 20,
    config: CalculationConfig | None = None,
) -> float:
    """Net Present Value in EUR."""
    cap = _require_finite_float(capex, "capex", min_value=0.0)
    revenue = _require_finite_float(annual_revenue, "annual_revenue")
    opex = _require_finite_float(annual_opex, "annual_opex", min_value=0.0)
    dr = _require_finite_float(discount_rate, "discount_rate", min_value=0.0)
    lt = _require_positive_int(lifetime_years, "lifetime_years")
    cfg = _validate_config(config)

    if cfg is not None:
        costs_cfg = _get_submapping(cfg, "costs", "config")
        if "discount_rate" in costs_cfg:
            dr = _require_finite_float(
                costs_cfg["discount_rate"],
                "config.costs.discount_rate",
                min_value=0.0,
            )
        kpi_cfg = _get_submapping(cfg, "kpi", "config")
        if "npv_horizon_years" in kpi_cfg:
            lt = _require_positive_int(
                kpi_cfg["npv_horizon_years"],
                "config.kpi.npv_horizon_years",
            )

    pv_factor = _pv_annuity_factor(dr, lt)
    pv_revenue = _ensure_finite_output(revenue * pv_factor, "pv_revenue")
    pv_opex = _ensure_finite_output(opex * pv_factor, "pv_opex")
    try:
        npv = _ensure_finite_output(math.fsum([pv_revenue, -pv_opex, -cap]), "npv")
    except OverflowError as exc:
        raise ValueError("npv overflowed finite float range") from exc
    return npv


def calc_simple_payback(
    capex: float,
    annual_revenue: float,
    annual_opex: float,
) -> float:
    """Simple payback period in years. Returns inf if net annual is <= 0."""
    cap = _require_finite_float(capex, "capex", min_value=0.0)
    revenue = _require_finite_float(annual_revenue, "annual_revenue")
    opex = _require_finite_float(annual_opex, "annual_opex", min_value=0.0)
    try:
        net_annual = _ensure_finite_output(math.fsum([revenue, -opex]), "net_annual")
    except OverflowError as exc:
        raise ValueError("net_annual overflowed finite float range") from exc
    if net_annual <= 0.0:
        return float("inf")
    return _ensure_finite_output(cap / net_annual, "simple_payback")
