"""Service layer for EU EED CHP, bivalent hybrid HP, stratified TES, and ATES/WKO studios."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import AssetType, Country
from app.repositories.asset import get_assets
from app.repositories.environment import get_environment
from app.schemas.thermal_systems import (
    AtesSeasonalRequest,
    AtesSeasonalResponse,
    BivalentHybridHpRequest,
    BivalentHybridHpResponse,
    ChpSystemRequest,
    ChpSystemResponse,
    HydratedEnvironmentInfo,
    StratifiedTesRequest,
    StratifiedTesResponse,
)
from app.services.calculations.ates_seasonal_storage import (
    simulate_ates_seasonal_storage,
)
from app.services.calculations.chp_cogeneration import evaluate_chp_system
from app.services.calculations.heat_pump_bivalent_hybrid import (
    calculate_bivalent_hybrid_dispatch,
)
from app.services.calculations.stratified_tes_tank import (
    evaluate_stratified_tes_hp_system,
)

COUNTRY_GRID_EF_KG_PER_KWH: dict[Country, float] = {
    Country.NL: 0.28,
    Country.SE: 0.04,
    Country.BE: 0.16,
}

DEFAULT_CHP_RATED_KW = 1000.0
DEFAULT_HP_RATED_THERMAL_KW = 6.0
DEFAULT_BOILER_RATED_THERMAL_KW = 24.0
DEFAULT_TES_HP_ELEC_MAX_KW = 5.0
DEFAULT_TES_HP_NOMINAL_COP = 3.0
DEFAULT_ATES_HP_MAX_TH_KW = 500.0

_TRACKED_ASSET_TYPES: tuple[AssetType, ...] = (
    AssetType.CHP,
    AssetType.HEAT_PUMP,
    AssetType.BOILER,
    AssetType.SOLAR_PV,
)


class EnvironmentNotFoundError(Exception):
    """Raised when a requested environment does not exist or is not owned by the caller."""

    def __init__(self, environment_id: int) -> None:
        self.environment_id = environment_id
        super().__init__(f"Environment {environment_id} not found")


@dataclass(frozen=True)
class _HydrationContext:
    environment_id: int
    environment_name: str
    country: Country
    asset_capacities_kw: dict[str, float]
    grid_ef_kg_per_kwh: float


async def _load_hydration_context(
    db: AsyncSession,
    *,
    environment_id: int | None,
    user_id: int,
) -> _HydrationContext | None:
    if environment_id is None:
        return None

    env = await get_environment(db, environment_id)
    if env is None or env.user_id != user_id:
        raise EnvironmentNotFoundError(environment_id)

    assets = await get_assets(db, environment_id, skip=0, limit=500, user_id=user_id)
    totals: dict[AssetType, list[float]] = {atype: [] for atype in _TRACKED_ASSET_TYPES}
    for asset in assets:
        if asset.asset_type in totals and math.isfinite(asset.capacity_kw):
            totals[asset.asset_type].append(float(asset.capacity_kw))

    asset_capacities_kw = {
        atype.value: round(math.fsum(vals), 4) for atype, vals in totals.items() if vals
    }
    country = env.country
    grid_ef = COUNTRY_GRID_EF_KG_PER_KWH.get(country, 0.28)
    return _HydrationContext(
        environment_id=env.id,
        environment_name=env.name,
        country=country,
        asset_capacities_kw=asset_capacities_kw,
        grid_ef_kg_per_kwh=grid_ef,
    )


def _build_provenance(
    ctx: _HydrationContext | None,
    applied_defaults: dict[str, Any],
) -> HydratedEnvironmentInfo | None:
    if ctx is None:
        return None
    return HydratedEnvironmentInfo(
        environment_id=ctx.environment_id,
        environment_name=ctx.environment_name,
        country=ctx.country.value,
        asset_capacities_kw=dict(ctx.asset_capacities_kw),
        applied_defaults=applied_defaults,
    )


async def run_chp_system(
    db: AsyncSession,
    request: ChpSystemRequest,
    *,
    user_id: int,
) -> ChpSystemResponse:
    """Evaluate EU EED CHP cogeneration dispatch with optional DB environment hydration."""
    ctx = await _load_hydration_context(
        db, environment_id=request.environment_id, user_id=user_id
    )
    applied: dict[str, Any] = {}

    p_rated_kw = request.p_rated_kw
    if p_rated_kw is None:
        chp_kw = ctx.asset_capacities_kw.get(AssetType.CHP.value) if ctx else None
        if chp_kw is not None and chp_kw > 0.0:
            p_rated_kw = chp_kw
            applied["p_rated_kw"] = p_rated_kw
        else:
            p_rated_kw = DEFAULT_CHP_RATED_KW

    grid_ef_kg_per_kwh = request.grid_ef_kg_per_kwh
    if grid_ef_kg_per_kwh is None and ctx is not None:
        grid_ef_kg_per_kwh = ctx.grid_ef_kg_per_kwh
        applied["grid_ef_kg_per_kwh"] = grid_ef_kg_per_kwh

    params: dict[str, Any] = {
        "heat_demand_kw": request.heat_demand_kw,
        "elec_demand_kw": request.elec_demand_kw,
        "elec_price_eur_per_kwh": request.elec_price_eur_per_kwh,
        "fuel_price_eur_per_kwh": request.fuel_price_eur_per_kwh,
        "carbon_price_eur_per_ton": request.carbon_price_eur_per_ton,
        "dt_hours": request.dt_hours,
        "chp_type": request.chp_type,
        "dispatch_mode": request.dispatch_mode,
        "p_rated_kw": p_rated_kw,
        "eta_e_rated": request.eta_e_rated,
        "eta_th_rated": request.eta_th_rated,
        "min_load_fraction": request.min_load_fraction,
        "eta_boiler": request.eta_boiler,
        "allow_heat_dump": request.allow_heat_dump,
        "allow_grid_export": request.allow_grid_export,
        "compare_modes": request.compare_modes,
        "include_timeseries": request.include_timeseries,
    }
    if request.elec_export_price_eur_per_kwh is not None:
        params["elec_export_price_eur_per_kwh"] = request.elec_export_price_eur_per_kwh
    if grid_ef_kg_per_kwh is not None:
        params["grid_ef_kg_per_kwh"] = grid_ef_kg_per_kwh
    if request.fuel_ef_kg_per_kwh is not None:
        params["fuel_ef_kg_per_kwh"] = request.fuel_ef_kg_per_kwh

    result = evaluate_chp_system(params)
    return ChpSystemResponse(
        **result,
        hydrated_from_environment=_build_provenance(ctx, applied),
    )


async def run_bivalent_hybrid_hp(
    db: AsyncSession,
    request: BivalentHybridHpRequest,
    *,
    user_id: int,
) -> BivalentHybridHpResponse:
    """Compare 4 EN 14825 / NEN 7120 bivalent hybrid HP strategies with optional hydration."""
    ctx = await _load_hydration_context(
        db, environment_id=request.environment_id, user_id=user_id
    )
    applied: dict[str, Any] = {}

    hp_rated_thermal_kw = request.hp_rated_thermal_kw
    if hp_rated_thermal_kw is None:
        hp_kw = ctx.asset_capacities_kw.get(AssetType.HEAT_PUMP.value) if ctx else None
        if hp_kw is not None and hp_kw > 0.0:
            hp_rated_thermal_kw = hp_kw
            applied["hp_rated_thermal_kw"] = hp_rated_thermal_kw
        else:
            hp_rated_thermal_kw = DEFAULT_HP_RATED_THERMAL_KW

    boiler_rated_thermal_kw = request.boiler_rated_thermal_kw
    if boiler_rated_thermal_kw is None:
        boiler_kw = ctx.asset_capacities_kw.get(AssetType.BOILER.value) if ctx else None
        if boiler_kw is not None and boiler_kw > 0.0:
            boiler_rated_thermal_kw = boiler_kw
            applied["boiler_rated_thermal_kw"] = boiler_rated_thermal_kw
        else:
            boiler_rated_thermal_kw = DEFAULT_BOILER_RATED_THERMAL_KW

    elec_ef = request.elec_emission_factor_kg_per_kwh
    if elec_ef is None and ctx is not None:
        elec_ef = ctx.grid_ef_kg_per_kwh
        applied["elec_emission_factor_kg_per_kwh"] = elec_ef

    params: dict[str, Any] = {
        "outdoor_temp_c": request.outdoor_temp_c,
        "heat_demand_kw": request.heat_demand_kw,
        "hp_rated_thermal_kw": hp_rated_thermal_kw,
        "boiler_rated_thermal_kw": boiler_rated_thermal_kw,
        "elec_import_price_eur_per_kwh": request.elec_import_price_eur_per_kwh,
        "gas_price_eur_per_kwh": request.gas_price_eur_per_kwh,
        "step_hours": request.step_hours,
        "elec_export_price_eur_per_kwh": request.elec_export_price_eur_per_kwh,
        "pv_kw": request.pv_kw,
        "carbon_price_eur_per_ton": request.carbon_price_eur_per_ton,
        "demand_charge_eur_per_kw": request.demand_charge_eur_per_kw,
        "include_timeseries": request.include_timeseries,
    }
    if elec_ef is not None:
        params["elec_emission_factor_kg_per_kwh"] = elec_ef
    if request.gas_emission_factor_kg_per_kwh is not None:
        params["gas_emission_factor_kg_per_kwh"] = (
            request.gas_emission_factor_kg_per_kwh
        )
    if request.t_bivalent_c is not None:
        params["t_bivalent_c"] = request.t_bivalent_c

    result = calculate_bivalent_hybrid_dispatch(params)
    return BivalentHybridHpResponse(
        **result,
        hydrated_from_environment=_build_provenance(ctx, applied),
    )


async def run_stratified_tes(
    db: AsyncSession,
    request: StratifiedTesRequest,
    *,
    user_id: int,
) -> StratifiedTesResponse:
    """Evaluate multi-node stratified TES tank & Legionella cycles vs 1-node mixed baseline."""
    ctx = await _load_hydration_context(
        db, environment_id=request.environment_id, user_id=user_id
    )
    applied: dict[str, Any] = {}

    p_hp_elec_max_kw = request.p_hp_elec_max_kw
    if p_hp_elec_max_kw is None:
        hp_kw = ctx.asset_capacities_kw.get(AssetType.HEAT_PUMP.value) if ctx else None
        if hp_kw is not None and hp_kw > 0.0:
            p_hp_elec_max_kw = round(hp_kw / DEFAULT_TES_HP_NOMINAL_COP, 4)
            applied["p_hp_elec_max_kw"] = p_hp_elec_max_kw
        else:
            p_hp_elec_max_kw = DEFAULT_TES_HP_ELEC_MAX_KW

    params: dict[str, Any] = {
        "q_discharge_kw": request.q_discharge_kw,
        "num_nodes": request.num_nodes,
        "volume_l": request.volume_l,
        "height_to_diameter_ratio": request.height_to_diameter_ratio,
        "u_loss_w_m2_k": request.u_loss_w_m2_k,
        "dt_hours": request.dt_hours,
        "t_source_c": request.t_source_c,
        "eta_lorentz": request.eta_lorentz,
        "p_hp_elec_max_kw": p_hp_elec_max_kw,
        "t_charge_target_c": request.t_charge_target_c,
        "t_charge_trigger_c": request.t_charge_trigger_c,
        "p_aux_max_kw": request.p_aux_max_kw,
        "pasteurization_enabled": request.pasteurization_enabled,
        "pasteurization_interval_hours": request.pasteurization_interval_hours,
        "pasteurization_temp_c": request.pasteurization_temp_c,
        "pasteurization_hold_hours": request.pasteurization_hold_hours,
        "pasteurization_scope": request.pasteurization_scope,
    }

    result = evaluate_stratified_tes_hp_system(params)
    return StratifiedTesResponse(
        **result,
        hydrated_from_environment=_build_provenance(ctx, applied),
    )


async def run_ates_seasonal(
    db: AsyncSession,
    request: AtesSeasonalRequest,
    *,
    user_id: int,
) -> AtesSeasonalResponse:
    """Simulate ATES / Dutch WKO seasonal aquifer storage and BRL 6000-21 compliance."""
    ctx = await _load_hydration_context(
        db, environment_id=request.environment_id, user_id=user_id
    )
    applied: dict[str, Any] = {}

    hp_max_th_kw = request.hp_max_th_kw
    if hp_max_th_kw is None:
        hp_kw = ctx.asset_capacities_kw.get(AssetType.HEAT_PUMP.value) if ctx else None
        if hp_kw is not None and hp_kw > 0.0:
            hp_max_th_kw = hp_kw
            applied["hp_max_th_kw"] = hp_max_th_kw
        else:
            hp_max_th_kw = DEFAULT_ATES_HP_MAX_TH_KW

    grid_ef = request.grid_emission_factor_kg_per_kwh
    if grid_ef is None and ctx is not None:
        grid_ef = ctx.grid_ef_kg_per_kwh
        applied["grid_emission_factor_kg_per_kwh"] = grid_ef

    params: dict[str, Any] = {
        "heating_demand_kw": request.heating_demand_kw,
        "cooling_demand_kw": request.cooling_demand_kw,
        "ambient_temp_c": request.ambient_temp_c,
        "step_hours": request.step_hours,
        "pv_kw": request.pv_kw,
        "electricity_import_price_eur_per_kwh": (
            request.electricity_import_price_eur_per_kwh
        ),
        "electricity_export_price_eur_per_kwh": (
            request.electricity_export_price_eur_per_kwh
        ),
        "t_warm_c": request.t_warm_c,
        "t_cold_c": request.t_cold_c,
        "hp_max_th_kw": hp_max_th_kw,
        "t_heating_supply_c": request.t_heating_supply_c,
        "free_cooling_max_th_kw": request.free_cooling_max_th_kw,
        "max_imbalance_ratio": request.max_imbalance_ratio,
        "regeneration_enabled": request.regeneration_enabled,
        "include_timeseries": request.include_timeseries,
    }
    if grid_ef is not None:
        params["grid_emission_factor_kg_per_kwh"] = grid_ef
    if request.max_well_flow_m3_per_h is not None:
        params["max_well_flow_m3_per_h"] = request.max_well_flow_m3_per_h
    if request.regen_max_th_kw is not None:
        params["regen_max_th_kw"] = request.regen_max_th_kw

    result = simulate_ates_seasonal_storage(params)
    return AtesSeasonalResponse(
        **result,
        hydrated_from_environment=_build_provenance(ctx, applied),
    )
