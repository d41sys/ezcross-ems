"""Environment-level asset sizing: aggregate building demand, then apply the pure
sizing rules in ``app.services.calculations.sizing``."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.building import Building
from app.models.enums import AssetType
from app.models.environment import Environment
from app.repositories.building import count_buildings, get_buildings
from app.schemas.sizing import SizingRecommendation, SizingResponse
from app.services.calculations.demand_electricity import generate_electricity_profile
from app.services.calculations.demand_heating import generate_heating_profile
from app.services.calculations.outdoor_temperature import generate_temperature_profile
from app.services.calculations.sizing import (
    recommend_battery,
    recommend_ev_chargers,
    recommend_heat_pump,
    recommend_solar_pv,
)
from app.services.config_service import CalculationConfig, ConfigService

EV_CHARGER_KW = 11.0  # AC point rating used to express charger count as capacity


class NoBuildingsError(ValueError):
    """Sizing needs at least one building to derive demand from."""


def _scaled(profile: list[float], annual_kwh: float | None) -> list[float]:
    """Rescale a synthetic profile to a known annual total, keeping its shape."""
    total = sum(profile)
    if annual_kwh is None or total <= 0:
        return profile
    factor = annual_kwh / total
    return [value * factor for value in profile]


def _add_into(acc: list[float], profile: list[float]) -> None:
    for i, value in enumerate(profile):
        acc[i] += value


def build_sizing_recommendations(
    buildings: list[Building],
    *,
    country: str,
    hourly_temperatures: list[float],
    config: CalculationConfig | None = None,
) -> list[SizingRecommendation]:
    """Size PV, battery, heat pump and EV charging for a set of buildings.

    Hourly electricity and heating profiles are generated per building (rescaled to the
    building's annual kWh/m² figures when given) and summed, so peaks are coincident
    environment peaks rather than a sum of per-building peaks.
    """
    if not buildings:
        raise NoBuildingsError(
            "Add at least one building to this environment before requesting sizing."
        )

    hours = len(hourly_temperatures)
    electricity = [0.0] * hours
    heating = [0.0] * hours
    floor_area = 0.0
    roof_area = 0.0
    ev_chargers = 0

    for building in buildings:
        building_type = str(building.building_type)
        area = building.floor_area_m2
        floor_area += area
        roof_area += area / max(building.num_floors or 1, 1)
        ev_chargers += recommend_ev_chargers(area, building_type)

        elec_annual = (
            building.electricity_demand_kwh_m2_yr * area
            if building.electricity_demand_kwh_m2_yr is not None
            else None
        )
        heat_annual = (
            building.heating_demand_kwh_m2_yr * area
            if building.heating_demand_kwh_m2_yr is not None
            else None
        )
        _add_into(
            electricity,
            _scaled(
                generate_electricity_profile(building_type, area, config),
                elec_annual,
            ),
        )
        _add_into(
            heating,
            _scaled(
                generate_heating_profile(
                    hourly_temperatures,
                    building_type,
                    area,
                    country=country,
                    config=config,
                ),
                heat_annual,
            ),
        )

    annual_electricity = sum(electricity)
    peak_electricity = max(electricity)
    peak_heating = max(heating)

    recommendations: list[SizingRecommendation] = []

    solar_kwp = recommend_solar_pv(annual_electricity, roof_area, config)
    if solar_kwp > 0:
        recommendations.append(
            SizingRecommendation(
                asset_type=AssetType.SOLAR_PV,
                recommended_capacity_kw=solar_kwp,
                unit="kWp",
                rationale=(
                    f"Targets 80% of {annual_electricity:,.0f} kWh/yr electricity "
                    f"demand, capped by {roof_area:,.0f} m² of roof."
                ),
            )
        )

    battery_kwh = recommend_battery(peak_electricity, solar_kwp)
    if battery_kwh > 0:
        recommendations.append(
            SizingRecommendation(
                asset_type=AssetType.BATTERY,
                recommended_capacity_kw=battery_kwh,
                unit="kWh",
                rationale=(
                    f"Larger of 2 h at the {peak_electricity:,.0f} kW electricity peak "
                    "and 1.5× PV capacity for surplus buffering."
                ),
            )
        )

    heat_pump_kw = recommend_heat_pump(peak_heating)
    if heat_pump_kw > 0:
        recommendations.append(
            SizingRecommendation(
                asset_type=AssetType.HEAT_PUMP,
                recommended_capacity_kw=heat_pump_kw,
                unit="kW",
                rationale=(
                    f"90% of the {peak_heating:,.0f} kW heating design load; "
                    "backup covers the remainder."
                ),
            )
        )

    recommendations.append(
        SizingRecommendation(
            asset_type=AssetType.EV_CHARGER,
            recommended_capacity_kw=ev_chargers * EV_CHARGER_KW,
            unit="kW",
            rationale=(
                f"{ev_chargers} × {EV_CHARGER_KW:.0f} kW AC points for "
                f"{floor_area:,.0f} m² of floor area."
            ),
        )
    )

    return recommendations


async def recommend_environment_sizing(
    db: AsyncSession, environment: Environment
) -> SizingResponse:
    """Load an environment's buildings and config, then size its assets."""
    total = await count_buildings(db, environment.id)
    buildings = await get_buildings(db, environment.id, limit=total) if total else []

    country = str(environment.country)
    weather = environment.weather_data or {}
    temperatures = weather.get("hourly_temperatures") or generate_temperature_profile(
        country
    )
    config = await ConfigService.get_calculation_config(
        db, environment_id=environment.id, workspace_id=environment.workspace_id
    )

    return SizingResponse(
        environment_id=environment.id,
        recommendations=build_sizing_recommendations(
            buildings,
            country=country,
            hourly_temperatures=temperatures,
            config=config,
        ),
    )
