"""Service layer for Agrivoltaics, BIPV Smart Glazing, and SWRO Desalination DR."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import Asset
from app.models.building import Building
from app.models.enums import AssetType, Country
from app.models.environment import Environment
from app.models.lec import LEC
from app.repositories import asset as asset_repo
from app.repositories import building as building_repo
from app.repositories import environment as environment_repo
from app.repositories import lec as lec_repo
from app.repositories import workspace_repository
from app.schemas.agri_bipv_desalination import (
    AgrivoltaicsRequest,
    AgrivoltaicsResponse,
    BipvSmartGlazingRequest,
    BipvSmartGlazingResponse,
    HydratedEnvironmentInfo,
    SwroDesalinationRequest,
    SwroDesalinationResponse,
)
from app.services.calculations.agrivoltaics_co_optimization import (
    calculate_agrivoltaics_co_optimization,
)
from app.services.calculations.bipv_smart_glazing import simulate_bipv_smart_glazing
from app.services.calculations.swro_desalination_dr import evaluate_swro_dr_economics

# Grid emission factors by DigiRES Country enum (kg CO2 / kWh)
_COUNTRY_GRID_EMISSION_KG_PER_KWH: dict[Country, float] = {
    Country.NL: 0.28,
    Country.SE: 0.04,
    Country.BE: 0.16,
}

_DEFAULT_SWRO_ESTIMATED_SEC_KWH_PER_M3 = 3.2
_SWRO_CAP_FEASIBILITY_SAFETY_FACTOR = 1.15
_MIN_FEASIBLE_BIPV_KWP = 5.0
_MIN_FEASIBLE_AGRI_PV_KW = 10.0


class AgriBipvDesalinationNotFoundError(Exception):
    """Raised when a requested Environment is missing or unauthorized."""


class AgriBipvDesalinationValidationError(Exception):
    """Raised when domain or physics validation fails."""


@dataclass(frozen=True)
class _EnvironmentHydrationContext:
    environment: Environment
    assets: list[Asset]
    buildings: list[Building]
    lecs: list[LEC]

    @property
    def solar_pv_kw(self) -> float:
        return math.fsum(
            float(asset.capacity_kw)
            for asset in self.assets
            if asset.asset_type == AssetType.SOLAR_PV and float(asset.capacity_kw) > 0.0
        )

    @property
    def transformer_capacity_kw(self) -> float:
        return math.fsum(
            float(lec.transformer_capacity_kw)
            for lec in self.lecs
            if float(lec.transformer_capacity_kw) > 0.0
        )

    @property
    def total_floor_area_m2(self) -> float:
        return math.fsum(
            float(bldg.floor_area_m2)
            for bldg in self.buildings
            if float(bldg.floor_area_m2) > 0.0
        )

    @property
    def grid_emission_factor_kg_per_kwh(self) -> float:
        return _COUNTRY_GRID_EMISSION_KG_PER_KWH.get(self.environment.country, 0.25)


async def _load_authorized_environment(
    db: AsyncSession,
    environment_id: int,
    user_id: int,
) -> _EnvironmentHydrationContext:
    """Load an environment owned by user_id with workspace membership defense-in-depth."""
    if environment_id <= 0:
        raise AgriBipvDesalinationNotFoundError("Environment not found")

    env = await environment_repo.get_environment(db, environment_id, user_id=user_id)
    if env is None:
        raise AgriBipvDesalinationNotFoundError("Environment not found")

    if env.workspace_id is not None:
        member = await workspace_repository.get_member(db, env.workspace_id, user_id)
        if member is None:
            raise AgriBipvDesalinationNotFoundError("Environment not found")

    assets = await asset_repo.get_assets(db, env.id, limit=1000, user_id=user_id)
    buildings = await building_repo.get_buildings(db, env.id, limit=1000)
    lecs = await lec_repo.get_lecs_by_environment(db, env.id, limit=1000)

    return _EnvironmentHydrationContext(
        environment=env,
        assets=assets,
        buildings=buildings,
        lecs=lecs,
    )


def _estimate_swro_required_peak_kw(params: dict[str, Any]) -> float:
    """Estimate minimum grid capacity needed to serve peak water demand without shortfall."""
    demand = params["water_demand_m3"]
    raw_dt = params.get("dt_hours", 1.0)
    n_steps = len(demand)
    if isinstance(raw_dt, (int, float)):
        dt_list = [float(raw_dt)] * n_steps
    else:
        dt_list = [float(v) for v in raw_dt]

    peak_flow_m3_h = max(
        (float(demand[i]) / max(dt_list[i], 1e-6) for i in range(n_steps)),
        default=0.0,
    )

    est_sec = _DEFAULT_SWRO_ESTIMATED_SEC_KWH_PER_M3
    if "sec_bands" in params and params["sec_bands"]:
        est_sec = max(
            float(band["marginal_sec_kwh_per_m3"]) for band in params["sec_bands"]
        )
    elif "sec_kwh_per_m3" in params:
        est_sec = float(params["sec_kwh_per_m3"])

    return peak_flow_m3_h * est_sec * _SWRO_CAP_FEASIBILITY_SAFETY_FACTOR


async def run_agrivoltaics_co_optimization(
    db: AsyncSession,
    user_id: int,
    payload: AgrivoltaicsRequest,
) -> AgrivoltaicsResponse:
    """Run agrivoltaic dual-harvest tracker optimization with optional DB hydration."""
    calc_params: dict[str, Any] = payload.model_dump(
        exclude_none=True, exclude={"environment_id"}
    )
    hydration_info: HydratedEnvironmentInfo | None = None

    if payload.environment_id is not None:
        ctx = await _load_authorized_environment(db, payload.environment_id, user_id)
        applied_fields: dict[str, Any] = {}
        notes: list[str] = []

        if (
            ctx.environment.latitude is not None
            and math.isfinite(ctx.environment.latitude)
            and -90.0 <= ctx.environment.latitude <= 90.0
            and "solar_elevation_deg" not in calc_params
        ):
            calc_params["latitude_deg"] = float(ctx.environment.latitude)
            applied_fields["latitude_deg"] = float(ctx.environment.latitude)
        elif "solar_elevation_deg" in calc_params:
            notes.append(
                "Explicit solar_elevation_deg/solar_azimuth_deg series retained over environment latitude."
            )
        else:
            notes.append(
                "Environment has no latitude set; retained scenario latitude_deg."
            )

        db_pv_kw = ctx.solar_pv_kw
        if db_pv_kw >= _MIN_FEASIBLE_AGRI_PV_KW:
            calc_params["dc_capacity_kw"] = db_pv_kw
            applied_fields["dc_capacity_kw"] = db_pv_kw
            if "inverter_ac_kw" in calc_params:
                inv_kw = float(calc_params["inverter_ac_kw"])
                if inv_kw < 0.4 * db_pv_kw or inv_kw > 2.0 * db_pv_kw:
                    scaled_inv = round(db_pv_kw / 1.2, 2)
                    calc_params["inverter_ac_kw"] = scaled_inv
                    applied_fields["inverter_ac_kw"] = scaled_inv
                    notes.append(
                        f"Scaled inverter_ac_kw to {scaled_inv:.2f} kW (DC/AC 1.2) to match hydrated SOLAR_PV capacity ({db_pv_kw:.1f} kW)."
                    )
        elif db_pv_kw > 0.0:
            notes.append(
                f"Retained scenario dc_capacity_kw because environment SOLAR_PV capacity ({db_pv_kw:.2f} kW) "
                f"is below utility agrivoltaic minimum ({_MIN_FEASIBLE_AGRI_PV_KW:.0f} kW)."
            )
        else:
            notes.append(
                "Environment has no SOLAR_PV assets; retained scenario dc_capacity_kw."
            )

        hydration_info = HydratedEnvironmentInfo(
            environment_id=ctx.environment.id,
            environment_name=ctx.environment.name,
            country=ctx.environment.country.value,
            applied_fields=applied_fields,
            notes=notes,
        )

    try:
        result = calculate_agrivoltaics_co_optimization(calc_params)
    except ValueError as exc:
        raise AgriBipvDesalinationValidationError(str(exc)) from exc

    return AgrivoltaicsResponse(
        horizon=result["horizon"],
        reference=result["reference"],
        strategies=result["strategies"],
        comparison=result["comparison"],
        hydrated_from_environment=hydration_info,
    )


async def run_bipv_smart_glazing(
    db: AsyncSession,
    user_id: int,
    payload: BipvSmartGlazingRequest,
) -> BipvSmartGlazingResponse:
    """Run BIPV facade + electrochromic glazing co-simulation with optional DB hydration."""
    calc_params: dict[str, Any] = payload.model_dump(
        exclude_none=True, exclude={"environment_id"}
    )
    hydration_info: HydratedEnvironmentInfo | None = None

    if payload.environment_id is not None:
        ctx = await _load_authorized_environment(db, payload.environment_id, user_id)
        applied_fields: dict[str, Any] = {}
        notes: list[str] = []

        country_ef = ctx.grid_emission_factor_kg_per_kwh
        calc_params["grid_carbon_intensity_kg_per_kwh"] = country_ef
        applied_fields["grid_carbon_intensity_kg_per_kwh"] = country_ef

        db_pv_kw = ctx.solar_pv_kw
        if db_pv_kw >= _MIN_FEASIBLE_BIPV_KWP:
            calc_params["bipv_rated_kwp"] = db_pv_kw
            applied_fields["bipv_rated_kwp"] = db_pv_kw
            if (
                "inverter_ac_limit_kw" in calc_params
                and float(calc_params["inverter_ac_limit_kw"]) < 0.5 * db_pv_kw
            ):
                scaled_inv = round(db_pv_kw * 0.95, 2)
                calc_params["inverter_ac_limit_kw"] = scaled_inv
                applied_fields["inverter_ac_limit_kw"] = scaled_inv
                notes.append(
                    f"Adjusted inverter_ac_limit_kw to {scaled_inv:.2f} kW to match hydrated BIPV capacity."
                )
        elif db_pv_kw > 0.0:
            notes.append(
                f"Retained scenario BIPV capacity because environment SOLAR_PV capacity ({db_pv_kw:.2f} kW) "
                f"is below facade feasibility threshold ({_MIN_FEASIBLE_BIPV_KWP:.0f} kWp)."
            )
        else:
            notes.append(
                "Environment has no SOLAR_PV assets; retained scenario BIPV rated capacity."
            )

        db_floor_area = ctx.total_floor_area_m2
        scenario_floor = float(calc_params.get("floor_area_m2", 500.0))
        window_area = float(calc_params.get("window_area_m2", 100.0))
        min_feasible_floor = max(50.0, 1.5 * window_area)
        max_feasible_floor = max(5000.0, 5.0 * scenario_floor)
        if db_floor_area > 0.0:
            if min_feasible_floor <= db_floor_area <= max_feasible_floor:
                calc_params["floor_area_m2"] = db_floor_area
                applied_fields["floor_area_m2"] = db_floor_area
            else:
                notes.append(
                    f"Retained scenario floor_area_m2 ({scenario_floor:.0f} m²) because environment building "
                    f"floor area ({db_floor_area:.0f} m²) falls outside HVAC sizing bounds "
                    f"[{min_feasible_floor:.0f}, {max_feasible_floor:.0f}] m²."
                )
        else:
            notes.append(
                "Environment has no buildings; retained scenario floor_area_m2."
            )

        hydration_info = HydratedEnvironmentInfo(
            environment_id=ctx.environment.id,
            environment_name=ctx.environment.name,
            country=ctx.environment.country.value,
            applied_fields=applied_fields,
            notes=notes,
        )

    try:
        result = simulate_bipv_smart_glazing(calc_params)
    except ValueError as exc:
        raise AgriBipvDesalinationValidationError(str(exc)) from exc

    return BipvSmartGlazingResponse(
        n_steps=int(result["n_steps"]),
        total_hours=float(result["total_hours"]),
        occupied_hours=float(result["occupied_hours"]),
        glazing_control_mode=str(result["glazing_control_mode"]),
        terminal_mode=str(result["terminal_mode"]),
        bipv=result["bipv"],
        baseline=result["baseline"],
        optimized=result["optimized"],
        kpis=result["kpis"],
        diagnostics=result["diagnostics"],
        timeseries=result.get("timeseries"),
        hydrated_from_environment=hydration_info,
    )


async def run_swro_desalination(
    db: AsyncSession,
    user_id: int,
    payload: SwroDesalinationRequest,
) -> SwroDesalinationResponse:
    """Run SWRO desalination demand response & LCOW evaluation with optional DB hydration."""
    calc_params: dict[str, Any] = payload.model_dump(
        exclude_none=True, exclude={"environment_id"}
    )
    hydration_info: HydratedEnvironmentInfo | None = None

    if payload.environment_id is not None:
        ctx = await _load_authorized_environment(db, payload.environment_id, user_id)
        applied_fields: dict[str, Any] = {}
        notes: list[str] = []

        country_ef = ctx.grid_emission_factor_kg_per_kwh
        calc_params["grid_emission_factor_kg_co2_per_kwh"] = country_ef
        applied_fields["grid_emission_factor_kg_co2_per_kwh"] = country_ef

        db_pv_kw = ctx.solar_pv_kw
        raw_pv_series = calc_params.get("pv_generation_kw")
        if db_pv_kw > 0.0 and raw_pv_series is not None:
            scenario_peak_pv = max((float(v) for v in raw_pv_series), default=0.0)
            if scenario_peak_pv > 1e-6:
                scale_factor = db_pv_kw / scenario_peak_pv
                calc_params["pv_generation_kw"] = [
                    round(float(v) * scale_factor, 4) for v in raw_pv_series
                ]
                applied_fields["pv_generation_kw_peak_kw"] = db_pv_kw
                applied_fields["pv_scale_factor"] = round(scale_factor, 6)
            else:
                notes.append(
                    "Scenario pv_generation_kw is all zeros; retained zero PV profile despite DB SOLAR_PV assets."
                )
        elif db_pv_kw > 0.0:
            notes.append(
                f"Environment has {db_pv_kw:.1f} kW SOLAR_PV, but no base PV shape was provided; retained zero PV."
            )
        else:
            notes.append(
                "Environment has no SOLAR_PV assets; retained scenario pv_generation_kw."
            )

        db_transformer_kw = ctx.transformer_capacity_kw
        if db_transformer_kw > 0.0:
            required_peak_kw = _estimate_swro_required_peak_kw(calc_params)
            if db_transformer_kw >= required_peak_kw:
                calc_params["grid_import_cap_kw"] = db_transformer_kw
                applied_fields["grid_import_cap_kw"] = db_transformer_kw
            else:
                notes.append(
                    f"Retained scenario grid import capacity because environment LEC transformer "
                    f"({db_transformer_kw:.1f} kW) is below estimated SWRO peak demand "
                    f"({required_peak_kw:.1f} kW), preventing artificial unmet water demand."
                )
        else:
            notes.append(
                "Environment has no LEC transformer capacity; retained scenario grid_import_cap_kw."
            )

        hydration_info = HydratedEnvironmentInfo(
            environment_id=ctx.environment.id,
            environment_name=ctx.environment.name,
            country=ctx.environment.country.value,
            applied_fields=applied_fields,
            notes=notes,
        )

    try:
        result = evaluate_swro_dr_economics(calc_params)
    except ValueError as exc:
        raise AgriBipvDesalinationValidationError(str(exc)) from exc

    return SwroDesalinationResponse(
        dispatch=result["dispatch"],
        baseline=result["baseline"],
        economics=result["economics"],
        membrane_physics=result.get("membrane_physics"),
        hydrated_from_environment=hydration_info,
    )
