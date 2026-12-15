"""Service layer for Commercial & Industrial demand-response flexibility evaluations.

Handles strict owned-environment database hydration (IDOR-safe via user_id scope)
and delegates all physical/economic optimization to the pure calculation modules in
``app.services.calculations``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import AssetType
from app.repositories import asset as asset_repo
from app.repositories import environment as environment_repo
from app.repositories import lec as lec_repo
from app.schemas.ci_flexibility import (
    ChillerTesRequest,
    ChillerTesResponse,
    ColdChainDRRequest,
    ColdChainDRResponse,
    DatacenterFlexRequest,
    DatacenterFlexResponse,
    HydratedEnvironmentMetadata,
    IndustrialBatchDRRequest,
    IndustrialBatchDRResponse,
)
from app.services.calculations.chiller_cooling_tes import calculate_chiller_cooling_tes
from app.services.calculations.cold_chain_refrigeration_dr import (
    calculate_cold_chain_refrigeration_dr,
)
from app.services.calculations.datacenter_flexibility import (
    evaluate_datacenter_flexibility,
)
from app.services.calculations.industrial_batch_dr import evaluate_industrial_dr

_COUNTRY_EMISSION_FACTORS: dict[str, float] = {
    "NL": 0.389,
    "SE": 0.013,
    "BE": 0.167,
}
_DEFAULT_EMISSION_FACTOR_KG_PER_KWH: float = 0.295


class CIFlexibilityNotFoundError(Exception):
    """Raised when a requested environment does not exist or is not owned by the caller."""


@dataclass(frozen=True)
class _EnvironmentHydrationContext:
    environment_id: int
    environment_name: str
    country: str
    transformer_capacity_kw: float | None
    solar_pv_kw: float
    battery_capacity_kwh: float
    battery_power_kw: float
    default_emission_factor_kg_per_kwh: float

    def to_metadata(self, applied_fields: list[str]) -> HydratedEnvironmentMetadata:
        return HydratedEnvironmentMetadata(
            environment_id=self.environment_id,
            environment_name=self.environment_name,
            country=self.country,
            transformer_capacity_kw=self.transformer_capacity_kw,
            solar_pv_kw=self.solar_pv_kw,
            battery_capacity_kwh=self.battery_capacity_kwh,
            battery_power_kw=self.battery_power_kw,
            default_emission_factor_kg_per_kwh=self.default_emission_factor_kg_per_kwh,
            applied_fields=applied_fields,
        )


def _generate_diurnal_pv_profile(
    horizon: int, step_hours: float, peak_kw: float
) -> list[float]:
    """Generate a smooth clear-sky diurnal PV output curve (kW) scaled to peak_kw."""
    if peak_kw <= 0.0:
        return [0.0] * horizon
    profile: list[float] = []
    for step in range(horizon):
        hour_of_day = (step * step_hours) % 24.0
        if 6.0 <= hour_of_day <= 18.0:
            sun = math.sin(math.pi * (hour_of_day - 6.0) / 12.0)
            profile.append(round(peak_kw * (sun**1.5), 4))
        else:
            profile.append(0.0)
    return profile


async def _load_environment_hydration(
    db: AsyncSession,
    environment_id: int,
    user_id: int,
) -> _EnvironmentHydrationContext:
    """Fetch an owned environment and aggregate its LEC transformer and DER assets."""
    env = await environment_repo.get_environment(db, environment_id, user_id=user_id)
    if env is None:
        raise CIFlexibilityNotFoundError(f"Environment {environment_id} not found")

    lecs = await lec_repo.get_lecs_by_environment(db, environment_id)
    assets = await asset_repo.get_assets(
        db, environment_id, limit=1000, user_id=user_id
    )

    transformer_values = [
        float(lec.transformer_capacity_kw)
        for lec in lecs
        if lec.transformer_capacity_kw is not None and lec.transformer_capacity_kw > 0.0
    ]
    transformer_capacity_kw = (
        round(math.fsum(transformer_values), 4) if transformer_values else None
    )

    solar_pv_kw = round(
        math.fsum(
            float(asset.capacity_kw)
            for asset in assets
            if asset.asset_type == AssetType.SOLAR_PV and asset.capacity_kw > 0.0
        ),
        4,
    )
    battery_power_kw = round(
        math.fsum(
            float(asset.capacity_kw)
            for asset in assets
            if asset.asset_type == AssetType.BATTERY and asset.capacity_kw > 0.0
        ),
        4,
    )
    battery_capacity_kwh = round(
        math.fsum(
            float(
                asset.storage_kwh
                if asset.storage_kwh is not None and asset.storage_kwh > 0.0
                else asset.capacity_kw * 2.0
            )
            for asset in assets
            if asset.asset_type == AssetType.BATTERY and asset.capacity_kw > 0.0
        ),
        4,
    )

    country_code = str(
        env.country.value if hasattr(env.country, "value") else env.country
    )
    default_ef = _COUNTRY_EMISSION_FACTORS.get(
        country_code, _DEFAULT_EMISSION_FACTOR_KG_PER_KWH
    )

    return _EnvironmentHydrationContext(
        environment_id=env.id,
        environment_name=env.name,
        country=country_code,
        transformer_capacity_kw=transformer_capacity_kw,
        solar_pv_kw=solar_pv_kw,
        battery_capacity_kwh=battery_capacity_kwh,
        battery_power_kw=battery_power_kw,
        default_emission_factor_kg_per_kwh=default_ef,
    )


async def run_industrial_batch_dr(
    db: AsyncSession,
    user_id: int,
    request: IndustrialBatchDRRequest,
) -> IndustrialBatchDRResponse:
    """Evaluate industrial batch DAG load-shifting and DR value against ASAP baseline."""
    hydration_meta: HydratedEnvironmentMetadata | None = None
    ctx: _EnvironmentHydrationContext | None = None
    applied_fields: list[str] = []

    if request.environment_id is not None:
        ctx = await _load_environment_hydration(db, request.environment_id, user_id)

    params: dict[str, Any] = {
        "dt_hours": request.dt_hours,
        "electricity_price_eur_per_mwh": list(request.electricity_price_eur_per_mwh),
        "carbon_price_eur_per_tco2": request.carbon_price_eur_per_tco2,
        "peak_tariff_eur_per_kw": request.peak_tariff_eur_per_kw,
        "jobs": [job.model_dump() for job in request.jobs],
        "dr_events": [event.model_dump() for event in request.dr_events],
    }

    if request.base_load_kw is not None:
        params["base_load_kw"] = list(request.base_load_kw)

    if request.p_site_max_kw is not None:
        params["p_site_max_kw"] = request.p_site_max_kw
    elif ctx is not None and ctx.transformer_capacity_kw is not None:
        params["p_site_max_kw"] = ctx.transformer_capacity_kw
        applied_fields.append("p_site_max_kw")

    if request.grid_ef_kg_per_kwh is not None:
        params["grid_ef_kg_per_kwh"] = request.grid_ef_kg_per_kwh
    elif ctx is not None:
        params["grid_ef_kg_per_kwh"] = ctx.default_emission_factor_kg_per_kwh
        applied_fields.append("grid_ef_kg_per_kwh")

    if ctx is not None:
        hydration_meta = ctx.to_metadata(applied_fields)

    result = evaluate_industrial_dr(params)
    return IndustrialBatchDRResponse(
        **result,
        hydrated_from_environment=hydration_meta,
    )


async def run_cold_chain_dr(
    db: AsyncSession,
    user_id: int,
    request: ColdChainDRRequest,
) -> ColdChainDRResponse:
    """Evaluate HACCP-safe two-node cold-chain thermal-inertia DR vs thermostatic hold."""
    hydration_meta: HydratedEnvironmentMetadata | None = None
    ctx: _EnvironmentHydrationContext | None = None
    applied_fields: list[str] = []

    if request.environment_id is not None:
        ctx = await _load_environment_hydration(db, request.environment_id, user_id)

    horizon = len(request.t_ambient_c)
    params: dict[str, Any] = {
        "step_hours": request.step_hours,
        "t_ambient_c": list(request.t_ambient_c),
        "import_price_eur_per_kwh": list(request.import_price_eur_per_kwh),
        "c_air_kwh_per_k": request.c_air_kwh_per_k,
        "c_product_kwh_per_k": request.c_product_kwh_per_k,
        "ua_wall_kw_per_k": request.ua_wall_kw_per_k,
        "ua_air_product_kw_per_k": request.ua_air_product_kw_per_k,
        "q_cool_max_kw": request.q_cool_max_kw,
        "t_product_min_c": request.t_product_min_c,
        "t_product_max_c": request.t_product_max_c,
        "refrigerant": request.refrigerant,
        "peak_demand_charge_eur_per_kw": request.peak_demand_charge_eur_per_kw,
        "allow_grid_export": request.allow_grid_export,
        "include_timeseries": request.include_timeseries,
    }

    optional_fields = (
        "t_air_min_c",
        "t_air_max_c",
        "t_setpoint_c",
        "t_air_init_c",
        "t_product_init_c",
        "export_price_eur_per_kwh",
        "q_infiltration_kw",
        "defrost_heat_kw",
        "aux_elec_kw",
        "max_grid_export_kw",
    )
    for field_name in optional_fields:
        value = getattr(request, field_name)
        if value is not None:
            params[field_name] = value

    if request.pv_kw is not None:
        params["pv_kw"] = request.pv_kw
    elif ctx is not None and ctx.solar_pv_kw > 0.0:
        params["pv_kw"] = _generate_diurnal_pv_profile(
            horizon, request.step_hours, ctx.solar_pv_kw
        )
        applied_fields.append("pv_kw")

    if request.grid_emission_factor_kg_per_kwh is not None:
        params["grid_emission_factor_kg_per_kwh"] = (
            request.grid_emission_factor_kg_per_kwh
        )
    elif ctx is not None:
        params["grid_emission_factor_kg_per_kwh"] = (
            ctx.default_emission_factor_kg_per_kwh
        )
        applied_fields.append("grid_emission_factor_kg_per_kwh")

    if ctx is not None:
        hydration_meta = ctx.to_metadata(applied_fields)

    result = calculate_cold_chain_refrigeration_dr(params)
    return ColdChainDRResponse(
        **result,
        hydrated_from_environment=hydration_meta,
    )


async def run_datacenter_flex(
    db: AsyncSession,
    user_id: int,
    request: DatacenterFlexRequest,
) -> DatacenterFlexResponse:
    """Evaluate data center workload shifting, N+1 UPS reserve, and district waste-heat recovery."""
    hydration_meta: HydratedEnvironmentMetadata | None = None
    ctx: _EnvironmentHydrationContext | None = None
    applied_fields: list[str] = []

    if request.environment_id is not None:
        ctx = await _load_environment_hydration(db, request.environment_id, user_id)

    horizon = len(request.base_it_kw)
    params: dict[str, Any] = {
        "dt_hours": request.dt_hours,
        "base_it_kw": list(request.base_it_kw),
        "ambient_temp_c": list(request.ambient_temp_c),
        "electricity_price_eur_per_kwh": list(request.electricity_price_eur_per_kwh),
        "cooling_type": request.cooling_type,
        "deferrable_workloads": [w.model_dump() for w in request.deferrable_workloads],
        "enable_waste_heat_recovery": request.enable_waste_heat_recovery,
        "demand_charge_eur_per_kw": request.demand_charge_eur_per_kw,
        "carbon_price_eur_per_kg": request.carbon_price_eur_per_kg,
        "heat_price_eur_per_kwh": request.heat_price_eur_per_kwh,
        "grid_renewable_share": request.grid_renewable_share,
    }

    if request.p_it_max_kw is not None:
        params["p_it_max_kw"] = request.p_it_max_kw
    if request.t_dh_supply_c is not None:
        params["t_dh_supply_c"] = request.t_dh_supply_c
    if request.capture_fraction is not None:
        params["capture_fraction"] = request.capture_fraction

    if request.renewable_kw is not None:
        params["renewable_kw"] = list(request.renewable_kw)
    elif ctx is not None and ctx.solar_pv_kw > 0.0:
        params["renewable_kw"] = _generate_diurnal_pv_profile(
            horizon, request.dt_hours, ctx.solar_pv_kw
        )
        applied_fields.append("renewable_kw")

    if request.grid_emission_factor_kg_per_kwh is not None:
        params["grid_emission_factor_kg_per_kwh"] = (
            request.grid_emission_factor_kg_per_kwh
        )
    elif ctx is not None:
        params["grid_emission_factor_kg_per_kwh"] = (
            ctx.default_emission_factor_kg_per_kwh
        )
        applied_fields.append("grid_emission_factor_kg_per_kwh")

    if request.ups is not None:
        ups_dict = request.ups.model_dump(exclude_none=True)
        params["ups"] = ups_dict
    elif ctx is not None and ctx.battery_capacity_kwh > 0.0:
        peak_it_kw = max(request.base_it_kw) + math.fsum(
            w.p_max_kw for w in request.deferrable_workloads
        )
        eta_dis = 0.95
        required_autonomy_kwh = peak_it_kw * (10.0 / 60.0) / eta_dis
        usable_kwh = (0.95 - 0.10) * ctx.battery_capacity_kwh
        if usable_kwh >= required_autonomy_kwh:
            params["ups"] = {
                "enabled": True,
                "capacity_kwh": ctx.battery_capacity_kwh,
                "p_charge_max_kw": ctx.battery_power_kw
                or ctx.battery_capacity_kwh * 0.5,
                "p_discharge_max_kw": (
                    ctx.battery_power_kw or ctx.battery_capacity_kwh * 0.5
                ),
                "eta_charge": 0.95,
                "eta_discharge": eta_dis,
                "soc_min_fraction": 0.10,
                "soc_max_fraction": 0.95,
                "autonomy_minutes": 10.0,
            }
            applied_fields.append("ups.capacity_kwh")

    if ctx is not None:
        hydration_meta = ctx.to_metadata(applied_fields)

    result = evaluate_datacenter_flexibility(params)
    return DatacenterFlexResponse(
        **result,
        hydrated_from_environment=hydration_meta,
    )


async def run_chiller_tes(
    db: AsyncSession,
    user_id: int,
    request: ChillerTesRequest,
) -> ChillerTesResponse:
    """Evaluate commercial chiller plant + chilled-water/ice TES flexibility vs direct cooling."""
    hydration_meta: HydratedEnvironmentMetadata | None = None
    ctx: _EnvironmentHydrationContext | None = None
    applied_fields: list[str] = []

    if request.environment_id is not None:
        ctx = await _load_environment_hydration(db, request.environment_id, user_id)

    horizon = len(request.cooling_demand_kw_th)
    params: dict[str, Any] = {
        "step_hours": request.step_hours,
        "cooling_demand_kw_th": list(request.cooling_demand_kw_th),
        "ambient_temp_c": list(request.ambient_temp_c),
        "import_price_eur_per_kwh": list(request.import_price_eur_per_kwh),
        "chiller": request.chiller.model_dump(exclude_none=True),
        "demand_charge_eur_per_kw": request.demand_charge_eur_per_kw,
        "allow_pv_curtailment": request.allow_pv_curtailment,
    }

    if request.tes is not None:
        params["tes"] = request.tes.model_dump(exclude_none=True)
    if request.export_price_eur_per_kwh is not None:
        params["export_price_eur_per_kwh"] = request.export_price_eur_per_kwh
    if request.demand_charge_period_steps is not None:
        params["demand_charge_period_steps"] = request.demand_charge_period_steps

    if request.pv_kw is not None:
        params["pv_kw"] = list(request.pv_kw)
    elif ctx is not None and ctx.solar_pv_kw > 0.0:
        params["pv_kw"] = _generate_diurnal_pv_profile(
            horizon, request.step_hours, ctx.solar_pv_kw
        )
        applied_fields.append("pv_kw")

    if request.emission_factor_kg_per_kwh is not None:
        params["emission_factor_kg_per_kwh"] = request.emission_factor_kg_per_kwh
    elif ctx is not None:
        params["emission_factor_kg_per_kwh"] = ctx.default_emission_factor_kg_per_kwh
        applied_fields.append("emission_factor_kg_per_kwh")

    if ctx is not None:
        hydration_meta = ctx.to_metadata(applied_fields)

    result = calculate_chiller_cooling_tes(params)
    return ChillerTesResponse(
        **result,
        hydrated_from_environment=hydration_meta,
    )
