# All pure functions, no DB calls
from __future__ import annotations

from typing import TYPE_CHECKING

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


def _normalise(asset_type: str) -> str:
    """Normalise asset type to lowercase key used in cost tables."""
    return asset_type.lower()


def calc_capex(
    asset_type: str,
    capacity_kw: float,
    config: CalculationConfig | None = None,
) -> float:
    """Total CAPEX in EUR. Battery uses kWh capacity."""
    key = _normalise(asset_type)
    if config:
        costs_cfg = config.get("costs", {})
        capex_rates = costs_cfg.get("capex_eur_per_kw", {}) if costs_cfg else {}
        rate: float = float(capex_rates.get(key, CAPEX_EUR_PER_KW.get(key, 1000)))
    else:
        rate = CAPEX_EUR_PER_KW.get(key, 1000)
    return rate * capacity_kw


def calc_annual_opex(
    asset_type: str,
    capacity_kw: float,
    config: CalculationConfig | None = None,
) -> float:
    """Annual OPEX in EUR/year."""
    key = _normalise(asset_type)
    capex = calc_capex(asset_type, capacity_kw, config)
    if config:
        costs_cfg = config.get("costs", {})
        opex_fractions = costs_cfg.get("opex_fraction", {}) if costs_cfg else {}
        fraction: float = float(opex_fractions.get(key, OPEX_FRACTION.get(key, 0.02)))
    else:
        fraction = OPEX_FRACTION.get(key, 0.02)
    return capex * fraction


def calc_lcoe(
    asset_type: str,
    capacity_kw: float,
    annual_energy_kwh: float,
    discount_rate: float = 0.05,
    config: CalculationConfig | None = None,
) -> float:
    """Levelized Cost of Energy in EUR/kWh."""
    if annual_energy_kwh <= 0:
        return 0.0
    key = _normalise(asset_type)
    if config:
        costs_cfg = config.get("costs", {})
        lifetime_cfg = costs_cfg.get("lifetime_years", {}) if costs_cfg else {}
        lifetime: int = int(lifetime_cfg.get(key, LIFETIME_YEARS.get(key, 20)))
        dr: float = float(
            costs_cfg.get("discount_rate", discount_rate)
            if costs_cfg
            else discount_rate
        )
    else:
        lifetime = LIFETIME_YEARS.get(key, 20)
        dr = discount_rate
    capex = calc_capex(asset_type, capacity_kw, config)
    opex = calc_annual_opex(asset_type, capacity_kw, config)
    if dr > 0:
        pv_factor = (1 - (1 + dr) ** -lifetime) / dr
    else:
        pv_factor = float(lifetime)
    total_cost = capex + opex * pv_factor
    total_energy = annual_energy_kwh * lifetime
    return total_cost / total_energy


def calc_npv(
    capex: float,
    annual_revenue: float,
    annual_opex: float,
    discount_rate: float = 0.05,
    lifetime_years: int = 20,
    config: CalculationConfig | None = None,
) -> float:
    """Net Present Value in EUR."""
    dr = discount_rate
    lt = lifetime_years
    if config:
        costs_cfg = config.get("costs", {})
        dr = float(
            costs_cfg.get("discount_rate", discount_rate)
            if costs_cfg
            else discount_rate
        )
        kpi_cfg = config.get("kpi", {})
        lt = int(
            kpi_cfg.get("npv_horizon_years", lifetime_years)
            if kpi_cfg
            else lifetime_years
        )
    if dr > 0:
        pv_factor = (1 - (1 + dr) ** -lt) / dr
    else:
        pv_factor = float(lt)
    return (annual_revenue - annual_opex) * pv_factor - capex


def calc_simple_payback(
    capex: float,
    annual_revenue: float,
    annual_opex: float,
) -> float:
    """Simple payback period in years. Returns inf if net annual is <= 0."""
    net_annual = annual_revenue - annual_opex
    if net_annual <= 0:
        return float("inf")
    return capex / net_annual
