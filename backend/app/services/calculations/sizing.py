"""
Optimal asset sizing recommendations based on demand profiles.
All pure functions — no DB calls.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.services.config_service import CalculationConfig

# Module-level defaults (fallback when no config supplied)
_DEFAULT_SOLAR_YIELD_KWH_KWP: float = 950.0  # kWh/kWp/year (NL average)
_DEFAULT_ROOF_DENSITY_KWP_M2: float = 0.15  # kWp/m²


def recommend_solar_pv(
    annual_electricity_kwh: float,
    roof_area_m2: float = 200.0,
    config: CalculationConfig | None = None,
) -> float:
    """Recommend solar PV capacity (kW) to cover ~80% of electricity demand."""
    if annual_electricity_kwh <= 0:
        return 0.0

    if config:
        sizing_cfg = config.get("sizing", {})
        solar_yield = float(
            sizing_cfg.get("solar_yield_kwh_kwp", _DEFAULT_SOLAR_YIELD_KWH_KWP)
            if sizing_cfg
            else _DEFAULT_SOLAR_YIELD_KWH_KWP
        )
        roof_density = float(
            sizing_cfg.get("roof_density_kwp_m2", _DEFAULT_ROOF_DENSITY_KWP_M2)
            if sizing_cfg
            else _DEFAULT_ROOF_DENSITY_KWP_M2
        )
    else:
        solar_yield = _DEFAULT_SOLAR_YIELD_KWH_KWP
        roof_density = _DEFAULT_ROOF_DENSITY_KWP_M2

    target_kwh = annual_electricity_kwh * 0.8
    capacity_kwp = target_kwh / solar_yield
    max_by_roof = roof_area_m2 * roof_density
    return round(min(capacity_kwp, max_by_roof), 1)


def recommend_battery(peak_demand_kw: float, solar_capacity_kwp: float) -> float:
    """Recommend battery capacity (kWh) for peak shaving."""
    # 2h of peak demand OR cover solar surplus
    return round(max(peak_demand_kw * 2.0, solar_capacity_kwp * 1.5), 1)


def recommend_heat_pump(
    peak_heating_kw: float,
    building_type: str = "office",
) -> float:
    """Recommend heat pump capacity (kW thermal)."""
    # Size to 90% of design load (10% covered by backup)
    if peak_heating_kw <= 0:
        return 0.0
    return round(peak_heating_kw * 0.9, 1)


def recommend_ev_chargers(floor_area_m2: float, building_type: str) -> int:
    """Recommend number of EV chargers."""
    bt = building_type.lower()
    charger_rates: dict[str, float] = {
        "office": floor_area_m2 / 100,  # 1 per 100m2
        "retail": floor_area_m2 / 200,
        "residential": floor_area_m2 / 80,
        "industrial": floor_area_m2 / 300,
    }
    return max(1, int(charger_rates.get(bt, floor_area_m2 / 150)))
