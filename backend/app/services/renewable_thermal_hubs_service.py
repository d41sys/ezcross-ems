"""Service layer for the Renewable District Thermal & Prosumer Hubs studio.

Orchestrates strict owner-scoped environment hydration (with explicit kW -> MW
conversions where required by district-scale engines) and delegates all physics
and dispatch calculations to the pure calculation modules under
``app.services.calculations``.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import AssetType, Country
from app.repositories import asset as asset_repo
from app.repositories import environment as environment_repo
from app.schemas.renewable_thermal_hubs import (
    GeothermalOrcRequest,
    GeothermalOrcResponse,
    GreenhouseHubRequest,
    GreenhouseHubResponse,
    SolarPtesRequest,
    SolarPtesResponse,
    WteBiomassChpRequest,
    WteBiomassChpResponse,
)
from app.services.calculations.geothermal_orc_district import (
    optimize_geothermal_orc_dispatch,
)
from app.services.calculations.greenhouse_energy_hub import (
    simulate_greenhouse_energy_hub,
)
from app.services.calculations.solar_thermal_ptes import calculate_solar_thermal_ptes
from app.services.calculations.wte_biomass_chp_hub import calculate_wte_biomass_chp_hub

# Country grid carbon intensities (kg CO2 / kWh_e == tCO2 / MWh_e)
COUNTRY_GRID_EMISSION_KG_PER_KWH: dict[Country, float] = {
    Country.NL: 0.33,
    Country.SE: 0.04,
    Country.BE: 0.17,
}

KW_PER_MW = 1000.0


class EnvironmentNotFoundError(LookupError):
    """Raised when the requested environment does not exist or is not owned by the caller."""


@dataclass(frozen=True)
class _OwnedEnvironmentContext:
    environment_id: int
    environment_name: str
    country: Country
    asset_counts: dict[str, int]
    asset_totals_kw: dict[AssetType, float]


async def _load_owned_environment_context(
    db: AsyncSession,
    environment_id: int,
    user_id: int,
) -> _OwnedEnvironmentContext:
    """Fetch an environment owned by ``user_id`` along with its aggregated assets."""
    env = await environment_repo.get_environment(db, environment_id, user_id=user_id)
    if env is None:
        raise EnvironmentNotFoundError("Environment not found")

    assets = await asset_repo.get_assets(
        db, environment_id, limit=1000, user_id=user_id
    )
    counts: Counter[str] = Counter()
    totals_kw: dict[AssetType, float] = defaultdict(float)
    for item in assets:
        counts[item.asset_type.value] += 1
        totals_kw[item.asset_type] += float(item.capacity_kw)

    return _OwnedEnvironmentContext(
        environment_id=env.id,
        environment_name=env.name,
        country=env.country,
        asset_counts=dict(counts),
        asset_totals_kw=dict(totals_kw),
    )


def _build_hydration_summary(
    ctx: _OwnedEnvironmentContext,
    applied_overrides: dict[str, Any],
    *,
    kw_to_mw_divisor: float | None = None,
) -> dict[str, Any]:
    summary: dict[str, Any] = {
        "environment_id": ctx.environment_id,
        "environment_name": ctx.environment_name,
        "country": ctx.country.value,
        "asset_counts": ctx.asset_counts,
        "asset_totals_kw": {
            asset_type.value: round(val, 4)
            for asset_type, val in ctx.asset_totals_kw.items()
        },
        "applied_overrides": applied_overrides,
    }
    if kw_to_mw_divisor is not None:
        summary["unit_conversions"] = {
            "kw_to_mw_divisor": kw_to_mw_divisor,
            "target_power_unit": "MW_th",
        }
    return summary


async def run_solar_thermal_ptes(
    db: AsyncSession,
    user_id: int,
    request: SolarPtesRequest,
) -> SolarPtesResponse:
    """Run ISO 9806 solar thermal + stratified PTES dispatch with optional DB hydration."""
    payload: dict[str, Any] = request.model_dump(exclude_none=True)
    payload.pop("environment_id", None)

    hydration_summary: dict[str, Any] | None = None
    if request.environment_id is not None:
        ctx = await _load_owned_environment_context(db, request.environment_id, user_id)
        overrides: dict[str, Any] = {}

        solar_th_kw = ctx.asset_totals_kw.get(AssetType.SOLAR_THERMAL, 0.0)
        if solar_th_kw > 0.0:
            payload.setdefault("collector", {})["max_collector_power_kw"] = solar_th_kw
            overrides["collector.max_collector_power_kw"] = {
                "value": solar_th_kw,
                "unit": "kW_th",
                "source_asset_type": AssetType.SOLAR_THERMAL.value,
            }

        hp_kw = ctx.asset_totals_kw.get(AssetType.HEAT_PUMP, 0.0)
        if hp_kw > 0.0:
            payload.setdefault("heat_pump", {})["max_thermal_kw"] = hp_kw
            overrides["heat_pump.max_thermal_kw"] = {
                "value": hp_kw,
                "unit": "kW_th",
                "source_asset_type": AssetType.HEAT_PUMP.value,
            }

        boiler_kw = ctx.asset_totals_kw.get(AssetType.BOILER, 0.0)
        if boiler_kw > 0.0:
            payload.setdefault("backup", {})["max_power_kw"] = boiler_kw
            overrides["backup.max_power_kw"] = {
                "value": boiler_kw,
                "unit": "kW_th",
                "source_asset_type": AssetType.BOILER.value,
            }

        econ_block = payload.setdefault("economics", {})
        if "grid_emission_factor_kg_per_kwh" not in econ_block:
            grid_ef = COUNTRY_GRID_EMISSION_KG_PER_KWH.get(ctx.country, 0.33)
            econ_block["grid_emission_factor_kg_per_kwh"] = grid_ef
            overrides["economics.grid_emission_factor_kg_per_kwh"] = {
                "value": grid_ef,
                "unit": "kg_co2/kWh",
                "source_country": ctx.country.value,
            }

        hydration_summary = _build_hydration_summary(ctx, overrides)

    result = calculate_solar_thermal_ptes(payload)
    return SolarPtesResponse(
        collector=result["collector"],
        ptes_geometry=result["ptes_geometry"],
        stratified_ptes=result["stratified_ptes"],
        hp_cop_series=result["hp_cop_series"],
        dispatch=result["dispatch"],
        kpis=result["kpis"],
        hydrated_from_environment=hydration_summary,
    )


async def run_geothermal_orc_district(
    db: AsyncSession,
    user_id: int,
    request: GeothermalOrcRequest,
) -> GeothermalOrcResponse:
    """Run deep geothermal doublet + binary ORC + TES dispatch with kW -> MW_th hydration."""
    payload: dict[str, Any] = request.model_dump(exclude_none=True)
    payload.pop("environment_id", None)

    hydration_summary: dict[str, Any] | None = None
    if request.environment_id is not None:
        ctx = await _load_owned_environment_context(db, request.environment_id, user_id)
        overrides: dict[str, Any] = {}

        boiler_kw = ctx.asset_totals_kw.get(AssetType.BOILER, 0.0)
        if boiler_kw > 0.0:
            boiler_mw = boiler_kw / KW_PER_MW
            payload.setdefault("auxiliary", {})["boiler_max_mw_th"] = boiler_mw
            overrides["auxiliary.boiler_max_mw_th"] = {
                "source_kw": boiler_kw,
                "value": boiler_mw,
                "unit": "MW_th",
                "source_asset_type": AssetType.BOILER.value,
            }

        hp_kw = ctx.asset_totals_kw.get(AssetType.HEAT_PUMP, 0.0)
        if hp_kw > 0.0:
            hp_mw = hp_kw / KW_PER_MW
            payload.setdefault("auxiliary", {})["aux_hp_max_mw_th"] = hp_mw
            overrides["auxiliary.aux_hp_max_mw_th"] = {
                "source_kw": hp_kw,
                "value": hp_mw,
                "unit": "MW_th",
                "source_asset_type": AssetType.HEAT_PUMP.value,
            }

        econ_block = payload.setdefault("economics", {})
        if "grid_emission_factor_tco2_per_mwh_e" not in econ_block:
            grid_ef = COUNTRY_GRID_EMISSION_KG_PER_KWH.get(ctx.country, 0.33)
            econ_block["grid_emission_factor_tco2_per_mwh_e"] = grid_ef
            overrides["economics.grid_emission_factor_tco2_per_mwh_e"] = {
                "value": grid_ef,
                "unit": "tCO2/MWh_e",
                "source_country": ctx.country.value,
            }

        hydration_summary = _build_hydration_summary(
            ctx, overrides, kw_to_mw_divisor=KW_PER_MW
        )

    result = optimize_geothermal_orc_dispatch(payload)
    horizon_steps = result["horizon_steps"]
    total_hours = result["total_hours"]
    cogeneration_mode = result["cogeneration_mode"]
    optimized = result["optimized"]
    baseline = result["baseline"]
    kpis = result["kpis"]
    if (
        not isinstance(horizon_steps, int)
        or not isinstance(total_hours, (int, float))
        or not isinstance(cogeneration_mode, str)
        or not isinstance(optimized, dict)
        or not isinstance(baseline, dict)
        or not isinstance(kpis, dict)
    ):
        raise ValueError("Unexpected geothermal ORC engine response shape")

    return GeothermalOrcResponse(
        horizon_steps=horizon_steps,
        total_hours=float(total_hours),
        cogeneration_mode=cogeneration_mode,
        optimized=optimized,
        baseline=baseline,
        kpis=kpis,
        hydrated_from_environment=hydration_summary,
    )


async def run_wte_biomass_chp_hub(
    db: AsyncSession,
    user_id: int,
    request: WteBiomassChpRequest,
) -> WteBiomassChpResponse:
    """Run WtE / biomass CHP + flue-gas condensation + TES dispatch with kW -> MW hydration."""
    payload: dict[str, Any] = request.model_dump(exclude_none=True)
    payload.pop("environment_id", None)

    hydration_summary: dict[str, Any] | None = None
    if request.environment_id is not None:
        ctx = await _load_owned_environment_context(db, request.environment_id, user_id)
        overrides: dict[str, Any] = {}

        chp_kw = ctx.asset_totals_kw.get(AssetType.CHP, 0.0)
        if chp_kw > 0.0:
            chp_mw = chp_kw / KW_PER_MW
            payload["fuel_max_mw"] = chp_mw
            current_min = float(payload.get("fuel_min_mw", 0.0))
            if current_min > chp_mw:
                payload["fuel_min_mw"] = chp_mw
            overrides["fuel_max_mw"] = {
                "source_kw": chp_kw,
                "value": chp_mw,
                "unit": "MW_th",
                "source_asset_type": AssetType.CHP.value,
            }

        hp_kw = ctx.asset_totals_kw.get(AssetType.HEAT_PUMP, 0.0)
        if hp_kw > 0.0:
            hp_mw = hp_kw / KW_PER_MW
            payload["hp_max_thermal_mw"] = hp_mw
            overrides["hp_max_thermal_mw"] = {
                "source_kw": hp_kw,
                "value": hp_mw,
                "unit": "MW_th",
                "source_asset_type": AssetType.HEAT_PUMP.value,
            }

        boiler_kw = ctx.asset_totals_kw.get(AssetType.BOILER, 0.0)
        if boiler_kw > 0.0:
            boiler_mw = boiler_kw / KW_PER_MW
            payload["aux_boiler_max_mw"] = boiler_mw
            overrides["aux_boiler_max_mw"] = {
                "source_kw": boiler_kw,
                "value": boiler_mw,
                "unit": "MW_th",
                "source_asset_type": AssetType.BOILER.value,
            }

        hydration_summary = _build_hydration_summary(
            ctx, overrides, kw_to_mw_divisor=KW_PER_MW
        )

    result = calculate_wte_biomass_chp_hub(payload)
    return WteBiomassChpResponse(
        thermodynamics=result["thermodynamics"],
        chp_polygon=result["chp_polygon"],
        dispatch=result["dispatch"],
        baseline_dispatch=result["baseline_dispatch"],
        economics=result["economics"],
        baseline_economics=result["baseline_economics"],
        kpis=result["kpis"],
        emissions=result["emissions"],
        bunker=result["bunker"],
        solver_diagnostics=result["solver_diagnostics"],
        hydrated_from_environment=hydration_summary,
    )


async def run_greenhouse_energy_hub(
    db: AsyncSession,
    user_id: int,
    request: GreenhouseHubRequest,
) -> GreenhouseHubResponse:
    """Run Dutch horticultural greenhouse multi-energy hub simulation with kW hydration."""
    payload: dict[str, Any] = request.model_dump(exclude_none=True)
    payload.pop("environment_id", None)

    hydration_summary: dict[str, Any] | None = None
    if request.environment_id is not None:
        ctx = await _load_owned_environment_context(db, request.environment_id, user_id)
        overrides: dict[str, Any] = {}

        chp_kw = ctx.asset_totals_kw.get(AssetType.CHP, 0.0)
        if chp_kw > 0.0:
            payload.setdefault("chp", {})["p_elec_max_kw"] = chp_kw
            overrides["chp.p_elec_max_kw"] = {
                "value": chp_kw,
                "unit": "kW_e",
                "source_asset_type": AssetType.CHP.value,
            }

        hp_kw = ctx.asset_totals_kw.get(AssetType.HEAT_PUMP, 0.0)
        if hp_kw > 0.0:
            payload.setdefault("heat_pump", {})["max_th_kw"] = hp_kw
            overrides["heat_pump.max_th_kw"] = {
                "value": hp_kw,
                "unit": "kW_th",
                "source_asset_type": AssetType.HEAT_PUMP.value,
            }

        boiler_kw = ctx.asset_totals_kw.get(AssetType.BOILER, 0.0)
        if boiler_kw > 0.0:
            payload.setdefault("aux_boiler", {})["max_th_kw"] = boiler_kw
            overrides["aux_boiler.max_th_kw"] = {
                "value": boiler_kw,
                "unit": "kW_th",
                "source_asset_type": AssetType.BOILER.value,
            }

        if "grid_co2_kg_per_kwh" not in payload:
            grid_ef = COUNTRY_GRID_EMISSION_KG_PER_KWH.get(ctx.country, 0.33)
            payload["grid_co2_kg_per_kwh"] = grid_ef
            overrides["grid_co2_kg_per_kwh"] = {
                "value": grid_ef,
                "unit": "kg_co2/kWh",
                "source_country": ctx.country.value,
            }

        hydration_summary = _build_hydration_summary(ctx, overrides)

    result = simulate_greenhouse_energy_hub(payload)
    return GreenhouseHubResponse(
        horizon=result["horizon"],
        lighting=result["lighting"],
        baseline=result["baseline"],
        flexible=result["flexible"],
        deltas=result["deltas"],
        conservation=result["conservation"],
        hydrated_from_environment=hydration_summary,
    )
