"""Service layer for Industrial Process Decarbonization & Municipal Flex Studio.

Orchestrates strict owner-scoped DB hydration (anti-IDOR) and invokes the four
pure calculation modules:
- ``industrial_fuel_switching_ets.simulate_industrial_fuel_switching``
- ``industrial_steam_air_flex.calculate_industrial_steam_air_flex``
- ``water_pumping_flexibility.simulate_water_pumping_flexibility``
- ``urban_public_flexibility.calculate_urban_public_flexibility``
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import AssetType, Country
from app.repositories import asset as asset_repo
from app.repositories import environment as environment_repo
from app.repositories import lec as lec_repo
from app.schemas.industrial_municipal import (
    FuelSwitchingEtsRequest,
    FuelSwitchingEtsResponse,
    SteamAirFlexRequest,
    SteamAirFlexResponse,
    UrbanPublicFlexRequest,
    UrbanPublicFlexResponse,
    WaterPumpingRequest,
    WaterPumpingResponse,
)
from app.services.calculations.industrial_fuel_switching_ets import (
    simulate_industrial_fuel_switching,
)
from app.services.calculations.industrial_steam_air_flex import (
    calculate_industrial_steam_air_flex,
)
from app.services.calculations.urban_public_flexibility import (
    calculate_urban_public_flexibility,
)
from app.services.calculations.water_pumping_flexibility import (
    simulate_water_pumping_flexibility,
)

# Standard national grid CO2 intensity defaults (kgCO2/kWh) for NL/SE/BE.
_COUNTRY_GRID_CO2_KG_PER_KWH: dict[Country, float] = {
    Country.NL: 0.389,
    Country.SE: 0.041,
    Country.BE: 0.167,
}


class EnvironmentNotFoundError(Exception):
    """Raised when an environment ID is missing or not owned by the active user."""


@dataclass(frozen=True)
class _HydrationContext:
    environment_id: int
    environment_name: str
    country: str
    latitude: float | None
    longitude: float | None
    grid_co2_kg_per_kwh: float
    asset_count: int
    lec_count: int
    boiler_kw: float
    heat_pump_kw: float
    chp_kw: float
    solar_pv_kw: float
    transformer_capacity_kw: float | None


def _synthesize_pv_profile_kw(
    peak_kw: float, n_steps: int, dt_hours: float
) -> list[float]:
    """Generate a smooth diurnal solar bell curve scaled to ``peak_kw`` (kW)."""
    if peak_kw <= 0.0:
        return [0.0] * n_steps
    profile: list[float] = []
    for step in range(n_steps):
        hour_of_day = ((step + 0.5) * dt_hours) % 24.0
        if 6.0 <= hour_of_day <= 18.0:
            phase = math.pi * (hour_of_day - 6.0) / 12.0
            profile.append(round(peak_kw * math.sin(phase) ** 1.3, 4))
        else:
            profile.append(0.0)
    return profile


async def _load_hydration_context(
    db: AsyncSession,
    environment_id: int,
    user_id: int,
) -> _HydrationContext:
    """Fetch an owned Environment + its assets/LECs, failing closed on foreign IDs."""
    env = await environment_repo.get_environment(db, environment_id, user_id=user_id)
    if env is None:
        raise EnvironmentNotFoundError("Environment not found")

    assets = await asset_repo.get_assets(
        db, environment_id, skip=0, limit=1000, user_id=user_id
    )
    lecs = await lec_repo.get_lecs_by_environment(db, environment_id, skip=0, limit=100)

    boiler_kw = math.fsum(
        float(a.capacity_kw) for a in assets if a.asset_type == AssetType.BOILER
    )
    heat_pump_kw = math.fsum(
        float(a.capacity_kw) for a in assets if a.asset_type == AssetType.HEAT_PUMP
    )
    chp_kw = math.fsum(
        float(a.capacity_kw) for a in assets if a.asset_type == AssetType.CHP
    )
    solar_pv_kw = math.fsum(
        float(a.capacity_kw) for a in assets if a.asset_type == AssetType.SOLAR_PV
    )
    transformer_kw: float | None = (
        max(float(lec.transformer_capacity_kw) for lec in lecs) if lecs else None
    )

    grid_co2 = _COUNTRY_GRID_CO2_KG_PER_KWH.get(env.country, 0.389)
    return _HydrationContext(
        environment_id=int(env.id),
        environment_name=env.name,
        country=str(env.country.value),
        latitude=float(env.latitude) if env.latitude is not None else None,
        longitude=float(env.longitude) if env.longitude is not None else None,
        grid_co2_kg_per_kwh=grid_co2,
        asset_count=len(assets),
        lec_count=len(lecs),
        boiler_kw=boiler_kw,
        heat_pump_kw=heat_pump_kw,
        chp_kw=chp_kw,
        solar_pv_kw=solar_pv_kw,
        transformer_capacity_kw=transformer_kw,
    )


def _build_hydration_report(
    ctx: _HydrationContext,
    applied_overrides: dict[str, Any],
    notes: list[str],
) -> dict[str, Any]:
    return {
        "environment_id": ctx.environment_id,
        "environment_name": ctx.environment_name,
        "country": ctx.country,
        "latitude": ctx.latitude,
        "longitude": ctx.longitude,
        "asset_count": ctx.asset_count,
        "lec_count": ctx.lec_count,
        "unit_convention": "kW_direct",
        "applied_overrides": applied_overrides,
        "notes": notes,
    }


async def run_fuel_switching_ets(
    db: AsyncSession,
    user_id: int,
    request: FuelSwitchingEtsRequest,
) -> FuelSwitchingEtsResponse:
    """Run industrial hybrid fuel-switching & EU ETS/CBAM dispatch."""
    payload: dict[str, Any] = request.model_dump(
        exclude={"environment_id"}, exclude_none=True
    )
    n_steps = len(request.heat_demand_kw_th)
    hydration_report: dict[str, Any] | None = None

    if request.environment_id is not None:
        ctx = await _load_hydration_context(db, request.environment_id, user_id)
        overrides: dict[str, Any] = {}
        notes: list[str] = []

        if request.grid_co2_kg_per_kwh is None:
            payload["grid_co2_kg_per_kwh"] = ctx.grid_co2_kg_per_kwh
            overrides["grid_co2_kg_per_kwh"] = ctx.grid_co2_kg_per_kwh

        peak_heat_demand_kw_th = max(request.heat_demand_kw_th)

        if ctx.boiler_kw > 0.0:
            if ctx.boiler_kw >= peak_heat_demand_kw_th:
                payload["gas_boiler"]["max_th_kw"] = ctx.boiler_kw
                overrides["gas_boiler.max_th_kw"] = ctx.boiler_kw
            else:
                notes.append(
                    f"Environment BOILER capacity ({ctx.boiler_kw:.1f} kW) is below "
                    f"peak heat demand ({peak_heat_demand_kw_th:.1f} kW_th); "
                    "kept request gas_boiler.max_th_kw for baseline feasibility."
                )

        if ctx.heat_pump_kw > 0.0:
            hthp_cfg = dict(payload.get("hthp") or {})
            hthp_cfg["max_th_kw"] = ctx.heat_pump_kw
            payload["hthp"] = hthp_cfg
            overrides["hthp.max_th_kw"] = ctx.heat_pump_kw

        if ctx.solar_pv_kw > 0.0 and request.pv_generation_kw is None:
            payload["pv_generation_kw"] = _synthesize_pv_profile_kw(
                ctx.solar_pv_kw, n_steps, request.dt_hours
            )
            overrides["pv_generation_peak_kw"] = ctx.solar_pv_kw

        if (
            ctx.transformer_capacity_kw is not None
            and ctx.transformer_capacity_kw > 0.0
            and request.grid_import_limit_kw is None
        ):
            eff_hthp_cfg: dict[str, Any] = payload.get("hthp") or {}
            hthp_max_th = float(eff_hthp_cfg.get("max_th_kw", 0.0))
            cop_raw = eff_hthp_cfg.get("cop_hthp", 2.8)
            hthp_cop = (
                max(1.0, min(float(v) for v in cop_raw))
                if isinstance(cop_raw, list) and cop_raw
                else max(1.0, float(cop_raw))
            )
            eff_eb_cfg: dict[str, Any] = payload.get("electric_boiler") or {}
            eb_max_th = float(eff_eb_cfg.get("max_th_kw", 0.0))
            eb_eta = max(0.01, float(eff_eb_cfg.get("eta_elec_boiler", 0.99)))
            est_elec_heat_kw = (hthp_max_th / hthp_cop) + (eb_max_th / eb_eta)
            if ctx.transformer_capacity_kw >= est_elec_heat_kw:
                payload["grid_import_limit_kw"] = ctx.transformer_capacity_kw
                overrides["grid_import_limit_kw"] = ctx.transformer_capacity_kw
            else:
                notes.append(
                    f"Environment LEC transformer ({ctx.transformer_capacity_kw:.1f} kW) "
                    f"is below rated electric heat supply ({est_elec_heat_kw:.1f} kW_e); "
                    "kept request grid_import_limit_kw to preserve feasible electrification."
                )

        if not overrides and not notes:
            notes.append(
                "No matching BOILER/HEAT_PUMP/SOLAR_PV/LEC overrides found; kept request inputs."
            )
        hydration_report = _build_hydration_report(ctx, overrides, notes)

    result = simulate_industrial_fuel_switching(payload)
    return FuelSwitchingEtsResponse(
        hydrated_from_environment=hydration_report,
        metadata=result["metadata"],
        baseline=result["baseline"],
        hybrid=result["hybrid"],
        comparison=result["comparison"],
        carbon_switching_prices=result["carbon_switching_prices"],
        conservation=result["conservation"],
        timeseries=result.get("timeseries"),
    )


async def run_steam_air_flex(
    db: AsyncSession,
    user_id: int,
    request: SteamAirFlexRequest,
) -> SteamAirFlexResponse:
    """Run coupled/standalone compressed-air receiver & steam header flexibility."""
    payload: dict[str, Any] = request.model_dump(
        exclude={"environment_id"}, exclude_none=True
    )
    hydration_report: dict[str, Any] | None = None

    if request.environment_id is not None:
        ctx = await _load_hydration_context(db, request.environment_id, user_id)
        overrides: dict[str, Any] = {}
        notes: list[str] = []

        if request.grid_emission_factor_kg_per_kwh is None:
            payload["grid_emission_factor_kg_per_kwh"] = ctx.grid_co2_kg_per_kwh
            overrides["grid_emission_factor_kg_per_kwh"] = ctx.grid_co2_kg_per_kwh

        if "steam_header" in payload and ctx.boiler_kw > 0.0:
            steam_cfg = payload["steam_header"]
            peak_steam_kw = (
                max(request.steam_header.steam_demand_kw_th)
                if request.steam_header
                else 0.0
            )
            eb_kw = float(steam_cfg.get("p_eb_max_kw_th", 0.0))
            if ctx.boiler_kw + eb_kw >= peak_steam_kw:
                steam_cfg["p_gb_max_kw_th"] = ctx.boiler_kw
                overrides["steam_header.p_gb_max_kw_th"] = ctx.boiler_kw
            else:
                notes.append(
                    f"Environment BOILER capacity ({ctx.boiler_kw:.1f} kW) plus electric boiler "
                    f"({eb_kw:.1f} kW) is below peak steam demand ({peak_steam_kw:.1f} kW); "
                    "kept request p_gb_max_kw_th for baseline feasibility."
                )

        if not overrides and not notes:
            notes.append("Environment verified; request parameters retained.")
        hydration_report = _build_hydration_report(ctx, overrides, notes)

    result = calculate_industrial_steam_air_flex(payload)
    return SteamAirFlexResponse(
        hydrated_from_environment=hydration_report,
        status=result["status"],
        mode=result["mode"],
        compressed_air=result["compressed_air"],
        steam_header=result["steam_header"],
        plant_summary=result["plant_summary"],
    )


async def run_water_pumping(
    db: AsyncSession,
    user_id: int,
    request: WaterPumpingRequest,
) -> WaterPumpingResponse:
    """Run municipal water pumping, elevated reservoir & WWTP biogas CHP flexibility."""
    payload: dict[str, Any] = request.model_dump(
        exclude={"environment_id"}, exclude_none=True
    )
    n_steps = len(request.water_demand_m3_per_h)
    hydration_report: dict[str, Any] | None = None

    if request.environment_id is not None:
        ctx = await _load_hydration_context(db, request.environment_id, user_id)
        overrides: dict[str, Any] = {}
        notes: list[str] = []

        if request.grid_emission_factor_kg_per_kwh is None:
            payload["grid_emission_factor_kg_per_kwh"] = ctx.grid_co2_kg_per_kwh
            overrides["grid_emission_factor_kg_per_kwh"] = ctx.grid_co2_kg_per_kwh

        if ctx.solar_pv_kw > 0.0 and request.pv_generation_kw is None:
            payload["pv_generation_kw"] = _synthesize_pv_profile_kw(
                ctx.solar_pv_kw, n_steps, request.step_hours
            )
            overrides["pv_generation_peak_kw"] = ctx.solar_pv_kw

        if "biogas" in payload and ctx.chp_kw > 0.0:
            biogas_cfg = payload["biogas"]
            biogas_cfg["chp_p_elec_max_kw"] = ctx.chp_kw
            if float(biogas_cfg.get("chp_p_elec_min_kw", 0.0)) > ctx.chp_kw:
                biogas_cfg["chp_p_elec_min_kw"] = ctx.chp_kw
            overrides["biogas.chp_p_elec_max_kw"] = ctx.chp_kw

        if (
            ctx.transformer_capacity_kw is not None
            and ctx.transformer_capacity_kw > 0.0
            and request.grid_import_limit_kw is None
        ):
            payload["grid_import_limit_kw"] = ctx.transformer_capacity_kw
            overrides["grid_import_limit_kw"] = ctx.transformer_capacity_kw

        if not overrides:
            notes.append(
                "No matching CHP/SOLAR_PV/LEC overrides found; kept request inputs."
            )
        hydration_report = _build_hydration_report(ctx, overrides, notes)

    result = simulate_water_pumping_flexibility(payload)
    return WaterPumpingResponse(
        hydrated_from_environment=hydration_report,
        step_hours=result["step_hours"],
        horizon_steps=result["horizon_steps"],
        v_min_effective_m3=result["v_min_effective_m3"],
        biogas_enabled=result["biogas_enabled"],
        baseline=result["baseline"],
        flexible=result["flexible"],
        kpis=result["kpis"],
    )


async def run_urban_public_flex(
    db: AsyncSession,
    user_id: int,
    request: UrbanPublicFlexRequest,
) -> UrbanPublicFlexResponse:
    """Run EN 13201 adaptive street lighting & micro-mobility battery-swap flex."""
    payload: dict[str, Any] = request.model_dump(
        exclude={"environment_id"}, exclude_none=True
    )
    n_steps = len(request.import_price_eur_kwh)
    hydration_report: dict[str, Any] | None = None

    if request.environment_id is not None:
        ctx = await _load_hydration_context(db, request.environment_id, user_id)
        overrides: dict[str, Any] = {}
        notes: list[str] = []

        if request.co2_intensity_kg_per_kwh is None:
            payload["co2_intensity_kg_per_kwh"] = ctx.grid_co2_kg_per_kwh
            overrides["co2_intensity_kg_per_kwh"] = ctx.grid_co2_kg_per_kwh

        if "street_lighting" in payload:
            sl_cfg = payload["street_lighting"]
            if (
                request.street_lighting is not None
                and request.street_lighting.latitude_deg is None
                and ctx.latitude is not None
            ):
                sl_cfg["latitude_deg"] = ctx.latitude
                overrides["street_lighting.latitude_deg"] = ctx.latitude
            if (
                request.street_lighting is not None
                and request.street_lighting.longitude_deg is None
                and ctx.longitude is not None
            ):
                sl_cfg["longitude_deg"] = ctx.longitude
                overrides["street_lighting.longitude_deg"] = ctx.longitude

        if ctx.solar_pv_kw > 0.0 and (
            request.feeder is None or request.feeder.pv_generation_kw is None
        ):
            feeder_cfg = dict(payload.get("feeder") or {})
            feeder_cfg["pv_generation_kw"] = _synthesize_pv_profile_kw(
                ctx.solar_pv_kw, n_steps, request.dt_hours
            )
            payload["feeder"] = feeder_cfg
            overrides["feeder.pv_generation_peak_kw"] = ctx.solar_pv_kw

        if (
            ctx.transformer_capacity_kw is not None
            and ctx.transformer_capacity_kw > 0.0
            and (request.feeder is None or request.feeder.import_cap_kw is None)
        ):
            # Only apply feeder cap if it safely covers full lighting power so EN 13201 remains feasible
            sl = request.street_lighting
            est_lighting_kw = (
                (sl.num_luminaires * sl.rated_power_w) / 1000.0
                if sl is not None
                else 0.0
            )
            if ctx.transformer_capacity_kw >= est_lighting_kw:
                feeder_cfg = dict(payload.get("feeder") or {})
                feeder_cfg["import_cap_kw"] = ctx.transformer_capacity_kw
                payload["feeder"] = feeder_cfg
                overrides["feeder.import_cap_kw"] = ctx.transformer_capacity_kw
            else:
                notes.append(
                    f"Environment LEC transformer ({ctx.transformer_capacity_kw:.1f} kW) is below "
                    f"rated street-lighting load ({est_lighting_kw:.1f} kW); kept unconstrained feeder cap."
                )

        if not overrides and not notes:
            notes.append("Environment verified; request parameters retained.")
        hydration_report = _build_hydration_report(ctx, overrides, notes)

    result = calculate_urban_public_flexibility(payload)
    return UrbanPublicFlexResponse(
        hydrated_from_environment=hydration_report,
        series=result["series"],
        kpis=result["kpis"],
        lighting_summary=result["lighting_summary"],
        cabinet_summary=result["cabinet_summary"],
    )
