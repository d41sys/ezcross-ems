"""Environment-level asset sizing: aggregate building demand, then apply the pure
sizing rules in ``app.services.calculations.sizing``."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any, Final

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

EV_CHARGER_KW: Final[float] = 11.0  # AC point rating used to express charger count
_EXPECTED_HOURS: Final[int] = 8760


class NoBuildingsError(ValueError):
    """Sizing needs at least one building to derive demand from."""


def _validate_positive_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


def _validate_non_empty_str(value: Any, name: str) -> str:
    raw = value.value if hasattr(value, "value") else value
    if not isinstance(raw, str):
        raise ValueError(f"{name} must be a non-empty string")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        raise ValueError(f"{name} must not contain control characters")
    cleaned = raw.strip()
    if not cleaned:
        raise ValueError(f"{name} must be a non-empty string")
    return cleaned


def _validate_finite_float(
    value: Any,
    name: str,
    *,
    allow_zero: bool = True,
    allow_negative: bool = False,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be a finite number")
    if not allow_negative and result < 0.0:
        raise ValueError(f"{name} must not be negative")
    if not allow_zero and result == 0.0:
        raise ValueError(f"{name} must be positive")
    return result


def _validate_temperatures(hourly_temperatures: Any) -> list[float]:
    if isinstance(hourly_temperatures, (str, bytes, bytearray)) or not isinstance(
        hourly_temperatures, Sequence
    ):
        raise ValueError("hourly_temperatures must be a sequence of finite numbers")
    if len(hourly_temperatures) != _EXPECTED_HOURS:
        raise ValueError(
            f"hourly_temperatures must contain exactly {_EXPECTED_HOURS} values"
        )
    return [
        _validate_finite_float(t, "hourly_temperatures value", allow_negative=True)
        for t in hourly_temperatures
    ]


def _validate_config(config: CalculationConfig | None) -> None:
    if config is None:
        return
    if not isinstance(config, Mapping):
        raise ValueError("config must be a mapping or None")

    sizing_cfg = config.get("sizing")
    if sizing_cfg is not None:
        if not isinstance(sizing_cfg, Mapping):
            raise ValueError("config['sizing'] must be a mapping")
        if sizing_cfg.get("solar_yield_kwh_kwp") is not None:
            _validate_finite_float(
                sizing_cfg["solar_yield_kwh_kwp"],
                "config['sizing']['solar_yield_kwh_kwp']",
                allow_zero=False,
            )
        if sizing_cfg.get("roof_density_kwp_m2") is not None:
            _validate_finite_float(
                sizing_cfg["roof_density_kwp_m2"],
                "config['sizing']['roof_density_kwp_m2']",
                allow_zero=False,
            )

    elec_cfg = config.get("electricity")
    if elec_cfg is not None:
        if not isinstance(elec_cfg, Mapping):
            raise ValueError("config['electricity'] must be a mapping")
        base_demand = elec_cfg.get("base_demand_w_m2")
        if base_demand is not None:
            if not isinstance(base_demand, Mapping):
                raise ValueError(
                    "config['electricity']['base_demand_w_m2'] must be a mapping"
                )
            for k, v in base_demand.items():
                _validate_finite_float(v, f"base_demand_w_m2[{k!r}]")

    heating_cfg = config.get("heating")
    if heating_cfg is not None:
        if not isinstance(heating_cfg, Mapping):
            raise ValueError("config['heating'] must be a mapping")
        specific_loss = heating_cfg.get("specific_loss")
        if specific_loss is not None:
            if not isinstance(specific_loss, Mapping):
                raise ValueError("config['heating']['specific_loss'] must be a mapping")
            for k, v in specific_loss.items():
                _validate_finite_float(v, f"specific_loss[{k!r}]")
        if heating_cfg.get("t_set_default") is not None:
            _validate_finite_float(
                heating_cfg["t_set_default"],
                "config['heating']['t_set_default']",
                allow_negative=True,
            )


def _scaled(profile: list[float], annual_kwh: float | None) -> list[float]:
    """Rescale a synthetic profile to a known annual total, keeping its shape."""
    if isinstance(profile, (str, bytes, bytearray)) or not isinstance(
        profile, Sequence
    ):
        raise ValueError("profile must be a sequence of finite non-negative numbers")
    validated = [_validate_finite_float(v, "profile value") for v in profile]
    if annual_kwh is None:
        return validated
    target = _validate_finite_float(annual_kwh, "annual_kwh")
    if target == 0.0:
        return [0.0] * len(validated)
    total = sum(validated)
    if not math.isfinite(total):
        raise ValueError("profile total overflowed to a non-finite value")
    if total <= 0.0:
        return validated
    factor = target / total
    scaled = [value * factor for value in validated]
    if not all(math.isfinite(v) for v in scaled):
        raise ValueError("scaled profile overflowed to a non-finite value")
    return scaled


def _add_into(acc: list[float], profile: list[float]) -> None:
    if len(acc) != len(profile):
        raise ValueError(
            f"Profile length mismatch: expected {len(acc)}, got {len(profile)}"
        )
    for i, value in enumerate(profile):
        updated = acc[i] + value
        if not math.isfinite(updated):
            raise ValueError("Aggregated demand overflowed to a non-finite value")
        acc[i] = updated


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
    if isinstance(buildings, (str, bytes, bytearray)) or not isinstance(
        buildings, Sequence
    ):
        raise ValueError("buildings must be a sequence")
    if not buildings:
        raise NoBuildingsError(
            "Add at least one building to this environment before requesting sizing."
        )

    cleaned_country = _validate_non_empty_str(country, "country")
    validated_temps = _validate_temperatures(hourly_temperatures)
    _validate_config(config)

    hours = len(validated_temps)
    electricity = [0.0] * hours
    heating = [0.0] * hours
    floor_area = 0.0
    roof_area = 0.0
    ev_chargers = 0

    for idx, building in enumerate(buildings):
        if building is None:
            raise ValueError(f"buildings[{idx}] must not be None")
        building_type = _validate_non_empty_str(
            getattr(building, "building_type", None),
            f"buildings[{idx}].building_type",
        )
        area = _validate_finite_float(
            getattr(building, "floor_area_m2", None),
            f"buildings[{idx}].floor_area_m2",
            allow_zero=False,
        )
        raw_floors = getattr(building, "num_floors", None)
        num_floors = (
            1
            if raw_floors is None
            else _validate_positive_int(raw_floors, f"buildings[{idx}].num_floors")
        )
        floor_area += area
        roof_area += area / num_floors
        if not math.isfinite(floor_area) or not math.isfinite(roof_area):
            raise ValueError(
                "Aggregated building area overflowed to a non-finite value"
            )
        ev_chargers += recommend_ev_chargers(area, building_type)

        raw_elec = getattr(building, "electricity_demand_kwh_m2_yr", None)
        elec_annual = (
            _validate_finite_float(
                raw_elec, f"buildings[{idx}].electricity_demand_kwh_m2_yr"
            )
            * area
            if raw_elec is not None
            else None
        )
        raw_heat = getattr(building, "heating_demand_kwh_m2_yr", None)
        heat_annual = (
            _validate_finite_float(
                raw_heat, f"buildings[{idx}].heating_demand_kwh_m2_yr"
            )
            * area
            if raw_heat is not None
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
                    validated_temps,
                    building_type,
                    area,
                    country=cleaned_country,
                    config=config,
                ),
                heat_annual,
            ),
        )

    annual_electricity = _validate_finite_float(sum(electricity), "annual_electricity")
    peak_electricity = _validate_finite_float(max(electricity), "peak_electricity")
    peak_heating = _validate_finite_float(max(heating), "peak_heating")

    recommendations: list[SizingRecommendation] = []

    solar_kwp = _validate_finite_float(
        recommend_solar_pv(annual_electricity, roof_area, config),
        "solar_kwp",
    )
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

    battery_kwh = _validate_finite_float(
        recommend_battery(peak_electricity, solar_kwp),
        "battery_kwh",
    )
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

    heat_pump_kw = _validate_finite_float(
        recommend_heat_pump(peak_heating),
        "heat_pump_kw",
    )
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

    ev_capacity_kw = _validate_finite_float(
        ev_chargers * EV_CHARGER_KW, "ev_capacity_kw"
    )
    recommendations.append(
        SizingRecommendation(
            asset_type=AssetType.EV_CHARGER,
            recommended_capacity_kw=ev_capacity_kw,
            unit="kW",
            rationale=(
                f"{ev_chargers} × {EV_CHARGER_KW:.0f} kW AC points for "
                f"{floor_area:,.0f} m² of floor area."
            ),
        )
    )

    return recommendations


async def recommend_environment_sizing(
    db: AsyncSession,
    environment: Environment,
    *,
    user_id: int | None = None,
) -> SizingResponse:
    """Load an environment's buildings and config, then size its assets."""
    if db is None:
        raise ValueError("db session must not be None")
    if environment is None:
        raise ValueError("environment must not be None")

    env_id = _validate_positive_int(getattr(environment, "id", None), "environment.id")
    workspace_id = getattr(environment, "workspace_id", None)
    if workspace_id is not None:
        workspace_id = _validate_positive_int(workspace_id, "environment.workspace_id")

    if user_id is not None:
        validated_user_id = _validate_positive_int(user_id, "user_id")
        env_user_id = _validate_positive_int(
            getattr(environment, "user_id", None), "environment.user_id"
        )
        if env_user_id != validated_user_id:
            raise ValueError("Environment does not belong to the requested user")

    country = _validate_non_empty_str(
        getattr(environment, "country", None), "environment.country"
    )
    weather = getattr(environment, "weather_data", None)
    if weather is None:
        temperatures = generate_temperature_profile(country)
    else:
        if not isinstance(weather, Mapping):
            raise ValueError("environment.weather_data must be a mapping or None")
        raw_temps = weather.get("hourly_temperatures")
        if raw_temps is None or raw_temps == []:
            temperatures = generate_temperature_profile(country)
        else:
            temperatures = _validate_temperatures(raw_temps)

    total = await count_buildings(db, env_id)
    if isinstance(total, bool) or not isinstance(total, int) or total < 0:
        raise ValueError("count_buildings returned an invalid count")
    buildings = await get_buildings(db, env_id, limit=total) if total else []
    for building in buildings:
        b_env_id = getattr(building, "environment_id", None)
        if b_env_id is not None and b_env_id != env_id:
            raise ValueError("Building does not belong to the target environment")

    config = await ConfigService.get_calculation_config(
        db, environment_id=env_id, workspace_id=workspace_id
    )

    return SizingResponse(
        environment_id=env_id,
        recommendations=build_sizing_recommendations(
            buildings,
            country=country,
            hourly_temperatures=temperatures,
            config=config,
        ),
    )
