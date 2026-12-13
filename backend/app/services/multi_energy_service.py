"""Service layer for Multi-Energy District Thermal, Sector-Coupling & DHN Workbench.

Handles DB authorization, Environment/Building/Asset hydration, explicit unit
conversions (kW <-> W and dt_hours <-> dt_seconds for ISO 13790 5R1C), and
baseline-delta orchestration around the pure calculation engines.
"""

from __future__ import annotations

import math
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import Asset
from app.models.building import Building
from app.models.enums import AssetType
from app.models.environment import Environment
from app.repositories import workspace_repository
from app.repositories.environment import get_environment
from app.schemas.multi_energy import (
    DataSourceKind,
    DistrictHeatingBaselineDelta,
    DistrictHeatingRequest,
    DistrictHeatingResponse,
    SectorCouplingBaselineDelta,
    SectorCouplingRequest,
    SectorCouplingResponse,
    ThermalComfortBand,
    ThermalFlexBaselineDelta,
    ThermalFlexRequest,
    ThermalFlexResponse,
    ThermalFlexSeries,
)
from app.services.calculations.district_heating_network import (
    evaluate_district_heating_network,
)
from app.services.calculations.sector_coupling_flex import (
    evaluate_sector_coupling_flexibility,
)
from app.services.calculations.thermal_envelope_5r1c import (
    evaluate_building_thermal_flex,
)

WATTS_PER_KW: float = 1000.0
SECONDS_PER_HOUR: float = 3600.0
_DEFAULT_OPAQUE_AREA_RATIO: float = 1.8
_DEFAULT_WINDOW_AREA_RATIO: float = 0.2
_DEFAULT_CEILING_HEIGHT_M: float = 3.0
_DEFAULT_PIPE_OUTER_RATIO: float = 1.08
_DEFAULT_PIPE_JACKET_RATIO: float = 1.80
_MAX_WEATHER_HYDRATION_STEPS: int = 168


# ---------------------------------------------------------------------------
# Explicit unit conversion helpers (kW <-> W, hours <-> seconds)
# ---------------------------------------------------------------------------
def kw_to_w(power_kw: float) -> float:
    """Convert thermal or electrical power from kilowatts [kW] to Watts [W]."""
    return float(power_kw) * WATTS_PER_KW


def w_to_kw(power_w: float) -> float:
    """Convert thermal or electrical power from Watts [W] to kilowatts [kW]."""
    return float(power_w) / WATTS_PER_KW


def kw_or_series_to_w(value: list[float] | float) -> list[float] | float:
    """Convert a scalar or sequence of power values from [kW] to [W]."""
    if isinstance(value, list):
        return [kw_to_w(item) for item in value]
    return kw_to_w(value)


def hours_to_seconds(dt_hours: float) -> float:
    """Convert timestep duration from hours [h] to seconds [s]."""
    return float(dt_hours) * SECONDS_PER_HOUR


def _expand_scalar_to_list(value: list[float] | float, length: int) -> list[float]:
    if isinstance(value, list):
        return [float(item) for item in value]
    return [float(value)] * length


def _diurnal_pv_profile(
    capacity_kw: float, horizon_steps: int, dt_hours: float
) -> list[float]:
    """Build a deterministic clear-sky diurnal PV profile scaled by installed capacity [kW]."""
    profile: list[float] = []
    for step in range(horizon_steps):
        hour_of_day = (step * dt_hours) % 24.0
        if 6.0 <= hour_of_day <= 18.0:
            # Smooth half-sine peaking at 12:00 with 0.78 capacity factor
            radians = math.pi * (hour_of_day - 6.0) / 12.0
            profile.append(round(capacity_kw * 0.78 * math.sin(radians), 4))
        else:
            profile.append(0.0)
    return profile


def _extract_outdoor_temp_series(
    weather_data: dict[str, Any] | None,
) -> list[float] | None:
    """Extract a finite outdoor temperature series [°C] from Environment.weather_data."""
    if not isinstance(weather_data, dict):
        return None

    candidates: list[Any] = [
        weather_data.get("t_out_c"),
        weather_data.get("outdoor_temp_c"),
        weather_data.get("temperature_c"),
        weather_data.get("temperatures"),
        weather_data.get("hourly_temperature_c"),
        weather_data.get("temperature_2m"),
    ]
    hourly = weather_data.get("hourly")
    if isinstance(hourly, dict):
        candidates.append(hourly.get("temperature_2m"))
        candidates.append(hourly.get("temperature_c"))

    for raw in candidates:
        if isinstance(raw, list) and len(raw) > 0:
            parsed: list[float] = []
            for item in raw[:_MAX_WEATHER_HYDRATION_STEPS]:
                if isinstance(item, bool) or not isinstance(item, (int, float)):
                    parsed = []
                    break
                val = float(item)
                if not math.isfinite(val):
                    parsed = []
                    break
                parsed.append(val)
            if parsed:
                return parsed
    return None


def _resolve_data_source(
    *,
    hydrated_from_db: bool,
    preset_label: str | None,
) -> tuple[DataSourceKind, bool]:
    if hydrated_from_db:
        return "environment_db", False
    if preset_label is not None and preset_label.strip():
        return "sample_preset", True
    return "user_input", False


# ---------------------------------------------------------------------------
# Authorization & DB helpers
# ---------------------------------------------------------------------------
async def _get_authorized_environment(
    db: AsyncSession,
    environment_id: int,
    user_id: int,
) -> Environment:
    """Return an Environment owned by ``user_id`` (404 on missing or foreign IDs)."""
    environment = await get_environment(db, environment_id)
    if environment is None or environment.user_id != user_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Environment not found",
        )
    if environment.workspace_id is not None:
        member = await workspace_repository.get_member(
            db, environment.workspace_id, user_id
        )
        if member is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Environment not found",
            )
    return environment


async def _load_environment_buildings(
    db: AsyncSession,
    environment_id: int,
) -> list[Building]:
    result = await db.execute(
        select(Building)
        .where(Building.environment_id == environment_id)
        .order_by(Building.id)
    )
    return list(result.scalars().all())


async def _load_environment_assets(
    db: AsyncSession,
    environment_id: int,
) -> list[Asset]:
    result = await db.execute(
        select(Asset).where(Asset.environment_id == environment_id).order_by(Asset.id)
    )
    return list(result.scalars().all())


# ---------------------------------------------------------------------------
# 1. Thermal Envelope 5R1C Service
# ---------------------------------------------------------------------------
async def evaluate_thermal_flex(
    db: AsyncSession,
    request: ThermalFlexRequest,
    user_id: int,
) -> ThermalFlexResponse:
    """Hydrate optional DB building/weather context, convert kW/h -> W/s, and run 5R1C."""
    hydration_notes: list[str] = []
    environment: Environment | None = None
    building: Building | None = None
    hydrated_from_db = False

    if request.environment_id is not None:
        environment = await _get_authorized_environment(
            db, request.environment_id, user_id
        )
        if request.building_id is not None:
            b_res = await db.execute(
                select(Building).where(
                    Building.id == request.building_id,
                    Building.environment_id == environment.id,
                )
            )
            building = b_res.scalar_one_or_none()
            if building is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Building not found in environment",
                )
        else:
            buildings = await _load_environment_buildings(db, environment.id)
            if buildings:
                building = buildings[0]
    elif request.building_id is not None:
        b_res = await db.execute(
            select(Building).where(Building.id == request.building_id)
        )
        candidate = b_res.scalar_one_or_none()
        if candidate is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Building not found",
            )
        environment = await _get_authorized_environment(
            db, candidate.environment_id, user_id
        )
        building = candidate

    # Hydrate floor_area_m2 from Building if omitted
    floor_area_m2 = request.floor_area_m2
    if floor_area_m2 is None:
        if building is not None and building.floor_area_m2 > 0:
            floor_area_m2 = float(building.floor_area_m2)
            hydrated_from_db = True
            hydration_notes.append(
                f"Hydrated floor_area_m2={floor_area_m2:.1f} m² from building '{building.name}' (#{building.id})."
            )
        else:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="floor_area_m2 is required when no DB building with floor area is linked.",
            )
    elif building is not None:
        hydrated_from_db = True
        hydration_notes.append(
            f"Linked environment '{environment.name if environment else ''}' / building '{building.name}' "
            f"(explicit floor_area_m2={floor_area_m2:.1f} m² used)."
        )

    # Hydrate outdoor temperature profile from Environment.weather_data if omitted
    t_out_c = request.t_out_c
    if t_out_c is None:
        extracted_weather = (
            _extract_outdoor_temp_series(environment.weather_data)
            if environment is not None
            else None
        )
        if extracted_weather is not None and environment is not None:
            t_out_c = extracted_weather
            hydrated_from_db = True
            hydration_notes.append(
                f"Hydrated {len(t_out_c)}-step outdoor temperature series from environment '{environment.name}' weather_data."
            )
        else:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="t_out_c is required when the linked environment has no outdoor temperature weather_data.",
            )

    # Derive default envelope areas & ventilation volume proportionally to floor_area_m2
    building_payload: dict[str, Any] = {
        "floor_area_m2": floor_area_m2,
        "construction_class": request.construction_class,
    }
    if request.h_tr_op_w_per_k is not None:
        building_payload["h_tr_op_w_per_k"] = request.h_tr_op_w_per_k
    else:
        building_payload["u_opaque_w_per_m2k"] = (
            request.u_opaque_w_per_m2k
            if request.u_opaque_w_per_m2k is not None
            else 0.35
        )
        building_payload["a_opaque_m2"] = (
            request.a_opaque_m2
            if request.a_opaque_m2 is not None
            else floor_area_m2 * _DEFAULT_OPAQUE_AREA_RATIO
        )

    if request.h_tr_w_w_per_k is not None:
        building_payload["h_tr_w_w_per_k"] = request.h_tr_w_w_per_k
    else:
        building_payload["u_window_w_per_m2k"] = (
            request.u_window_w_per_m2k
            if request.u_window_w_per_m2k is not None
            else 1.4
        )
        building_payload["a_window_m2"] = (
            request.a_window_m2
            if request.a_window_m2 is not None
            else floor_area_m2 * _DEFAULT_WINDOW_AREA_RATIO
        )

    if request.h_ve_w_per_k is not None:
        building_payload["h_ve_w_per_k"] = request.h_ve_w_per_k
    else:
        building_payload["ach"] = request.ach if request.ach is not None else 0.5
        if request.volume_m3 is not None:
            building_payload["volume_m3"] = request.volume_m3
        elif (
            building is not None
            and building.height_m is not None
            and building.height_m > 0
        ):
            building_payload["volume_m3"] = floor_area_m2 * float(building.height_m)
            hydration_notes.append(
                f"Derived building air volume={building_payload['volume_m3']:.1f} m³ from building height_m={building.height_m:.2f} m."
            )
        else:
            building_payload["volume_m3"] = floor_area_m2 * _DEFAULT_CEILING_HEIGHT_M

    # CRITICAL UNIT CONVERSION: kW -> W and dt_hours -> dt_seconds
    dt_seconds = hours_to_seconds(request.dt_hours)
    max_heat_w = kw_to_w(request.max_heat_kw)
    max_cool_w = (
        kw_to_w(request.max_cool_kw) if request.max_cool_kw is not None else None
    )
    phi_int_w = kw_or_series_to_w(request.internal_gains_kw)
    phi_sol_w = kw_or_series_to_w(request.solar_gains_kw)

    sim_payload: dict[str, Any] = {
        "t_m_init_c": request.t_m_init_c,
        "t_out_c": t_out_c,
        "phi_int_w": phi_int_w,
        "phi_sol_w": phi_sol_w,
        "dt_seconds": dt_seconds,
        "mode": "setpoint_control",
        "max_heat_w": max_heat_w,
        "include_series": request.include_series,
    }
    if request.t_sup_c is not None:
        sim_payload["t_sup_c"] = request.t_sup_c
    if request.max_cool_kw is not None:
        sim_payload["max_cool_w"] = max_cool_w
    if request.comfort_category is not None:
        sim_payload["comfort_category"] = request.comfort_category
    if request.t_min_c is not None:
        sim_payload["comfort_min_c"] = request.t_min_c
    if request.t_max_c is not None:
        sim_payload["comfort_max_c"] = request.t_max_c
    if request.t_heat_set_c is not None:
        sim_payload["t_heat_set_c"] = request.t_heat_set_c
    if request.t_cool_set_c is not None:
        sim_payload["t_cool_set_c"] = request.t_cool_set_c

    flex_payload: dict[str, Any] = {
        "t_m_init_c": request.t_m_init_c,
        "max_heat_w": max_heat_w,
        "dt_seconds": dt_seconds,
    }
    if max_cool_w is not None:
        flex_payload["max_cool_w"] = max_cool_w
    if request.comfort_category is not None:
        flex_payload["comfort_category"] = request.comfort_category
    if request.t_min_c is not None:
        flex_payload["t_min_c"] = request.t_min_c
    if request.t_max_c is not None:
        flex_payload["t_max_c"] = request.t_max_c
    if request.t_heat_set_c is not None:
        flex_payload["t_heat_set_c"] = request.t_heat_set_c
    if request.t_cool_set_c is not None:
        flex_payload["t_cool_set_c"] = request.t_cool_set_c
    if request.flexibility_horizon_steps is not None:
        flex_payload["horizon_steps"] = min(
            request.flexibility_horizon_steps, len(t_out_c)
        )
        flex_payload["t_out_c"] = t_out_c[: flex_payload["horizon_steps"]]

    try:
        raw_result = evaluate_building_thermal_flex(
            {
                "building": building_payload,
                "simulation": sim_payload,
                "flexibility": flex_payload,
            }
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc

    baseline_sim = raw_result["baseline_simulation"]
    thermal_flex = raw_result["thermal_flexibility"]
    summary = raw_result["summary"]

    comfort_min_c = float(baseline_sim["comfort_min_c"])
    comfort_max_c = float(baseline_sim["comfort_max_c"])

    series_out: ThermalFlexSeries | None = None
    if request.include_series and "series" in baseline_sim:
        raw_series = baseline_sim["series"]
        n_steps = len(raw_series["t_op_c"])
        series_out = ThermalFlexSeries(
            t_out_c=list(t_out_c),
            t_op_c=list(raw_series["t_op_c"]),
            t_air_c=list(raw_series["t_air_c"]),
            t_m_c=list(raw_series["t_m_c"]),
            hvac_power_kw=[w_to_kw(p) for p in raw_series["phi_hc_w"]],
            envelope_loss_kw=[w_to_kw(p) for p in raw_series["envelope_loss_w"]],
            comfort_min_c=[comfort_min_c] * n_steps,
            comfort_max_c=[comfort_max_c] * n_steps,
        )

    baseline_delta = ThermalFlexBaselineDelta(
        preheat_shift_kwh_th=float(thermal_flex["preheat_kwh_th"]),
        shed_shift_kwh_th=float(thermal_flex["shed_kwh_th"]),
        preheat_stored_mass_kwh_th=float(thermal_flex["preheat_stored_mass_kwh_th"]),
        preheat_hours=float(thermal_flex["preheat_hours"]),
        coasting_hours=float(thermal_flex["coasting_hours"]),
        comfort_compliance_pct=float(summary["comfort_compliance_pct"]),
        time_constant_hours=float(summary["time_constant_hours"]),
        baseline_heating_kwh_th=float(summary["baseline_heating_kwh_th"]),
        baseline_cooling_kwh_th=float(summary["baseline_cooling_kwh_th"]),
        underheat_kh=float(summary["underheat_kh"]),
        overheat_kh=float(summary["overheat_kh"]),
        theoretical_band_storage_kwh_th=float(
            thermal_flex["theoretical_band_storage_kwh_th"]
        ),
        energy_balance_reconciled=bool(summary["energy_balance_reconciled"]),
    )

    data_source, is_sample = _resolve_data_source(
        hydrated_from_db=hydrated_from_db,
        preset_label=request.preset_label,
    )

    unit_conversions: dict[str, float] = {
        "dt_hours": request.dt_hours,
        "dt_seconds": dt_seconds,
        "max_heat_kw": request.max_heat_kw,
        "max_heat_w": max_heat_w,
    }
    if request.max_cool_kw is not None and max_cool_w is not None:
        unit_conversions["max_cool_kw"] = request.max_cool_kw
        unit_conversions["max_cool_w"] = max_cool_w

    return ThermalFlexResponse(
        data_source=data_source,
        is_sample=is_sample,
        preset_label=request.preset_label,
        environment_id=environment.id if environment else None,
        environment_name=environment.name if environment else None,
        building_id=building.id if building else None,
        building_name=building.name if building else None,
        hydration_notes=hydration_notes,
        unit_conversions=unit_conversions,
        comfort_band=ThermalComfortBand(
            category=request.comfort_category,
            t_min_c=comfort_min_c,
            t_max_c=comfort_max_c,
        ),
        baseline_delta=baseline_delta,
        parameters=raw_result["parameters"],
        summary=summary,
        thermal_flexibility=thermal_flex,
        series=series_out,
    )


# ---------------------------------------------------------------------------
# 2. Sector-Coupling Flexibility Service
# ---------------------------------------------------------------------------
async def evaluate_sector_coupling(
    db: AsyncSession,
    request: SectorCouplingRequest,
    user_id: int,
) -> SectorCouplingResponse:
    """Hydrate DB asset capacities, run coupled & uncoupled baseline evaluations, and return deltas."""
    hydration_notes: list[str] = []
    environment: Environment | None = None
    hydrated_from_db = False

    horizon = request.horizon_steps
    dt_hours = request.dt_hours

    pv_generation_kw: list[float] | float = (
        request.pv_generation_kw if request.pv_generation_kw is not None else 0.0
    )

    bess_dict: dict[str, Any] | None = (
        request.bess.model_dump(exclude_none=True) if request.bess is not None else None
    )
    hp_dict: dict[str, Any] | None = (
        request.heat_pump.model_dump(exclude_none=True)
        if request.heat_pump is not None
        else None
    )
    tes_dict: dict[str, Any] | None = (
        request.thermal_storage.model_dump(exclude_none=True)
        if request.thermal_storage is not None
        else None
    )
    chp_dict: dict[str, Any] | None = (
        request.chp.model_dump(exclude_none=True) if request.chp is not None else None
    )
    p2x_dict: dict[str, Any] | None = (
        request.p2x.model_dump(exclude_none=True) if request.p2x is not None else None
    )
    ev_dict: dict[str, Any] | None = (
        request.ev.model_dump(exclude_none=True) if request.ev is not None else None
    )

    if request.environment_id is not None:
        environment = await _get_authorized_environment(
            db, request.environment_id, user_id
        )
        assets = await _load_environment_assets(db, environment.id)
        if request.hydrate_from_environment and assets:
            pv_kw = math.fsum(
                a.capacity_kw for a in assets if a.asset_type == AssetType.SOLAR_PV
            )
            bess_kw = math.fsum(
                a.capacity_kw for a in assets if a.asset_type == AssetType.BATTERY
            )
            bess_kwh = math.fsum(
                (a.storage_kwh if a.storage_kwh is not None else a.capacity_kw * 2.0)
                for a in assets
                if a.asset_type == AssetType.BATTERY
            )
            hp_kw = math.fsum(
                a.capacity_kw for a in assets if a.asset_type == AssetType.HEAT_PUMP
            )
            chp_kw = math.fsum(
                a.capacity_kw for a in assets if a.asset_type == AssetType.CHP
            )
            ev_assets = [a for a in assets if a.asset_type == AssetType.EV_CHARGER]

            if request.pv_generation_kw is None and pv_kw > 0.0:
                pv_generation_kw = _diurnal_pv_profile(pv_kw, horizon, dt_hours)
                hydrated_from_db = True
                hydration_notes.append(
                    f"Hydrated PV profile from {pv_kw:.1f} kWp SOLAR_PV assets in '{environment.name}'."
                )

            if bess_dict is None and bess_kw > 0.0 and bess_kwh > 0.0:
                bess_dict = {
                    "capacity_kwh": bess_kwh,
                    "max_charge_kw": bess_kw,
                    "max_discharge_kw": bess_kw,
                    "initial_soc": 0.5,
                    "dispatch_kw": 0.0,
                }
                hydrated_from_db = True
                hydration_notes.append(
                    f"Hydrated BESS ({bess_kwh:.1f} kWh / {bess_kw:.1f} kW) from DB BATTERY assets."
                )

            if hp_dict is None and hp_kw > 0.0:
                hp_dict = {
                    "rated_thermal_kw": hp_kw,
                    "source_temp_c": 5.0,
                    "sink_temp_c": 45.0,
                }
                hydrated_from_db = True
                hydration_notes.append(
                    f"Hydrated Heat Pump ({hp_kw:.1f} kW_th) from DB HEAT_PUMP assets."
                )

            if chp_dict is None and chp_kw > 0.0:
                chp_dict = {
                    "rated_electric_kw": chp_kw,
                    "eta_el": 0.35,
                    "eta_th": 0.50,
                    "min_load_ratio": 0.4,
                    "dispatch_electric_kw": [chp_kw * 0.6] * horizon,
                }
                hydrated_from_db = True
                hydration_notes.append(
                    f"Hydrated CHP ({chp_kw:.1f} kW_el) from DB CHP assets."
                )

            if ev_dict is None and ev_assets and horizon >= 2:
                arrival = min(max(0, horizon // 4), horizon - 2)
                departure = min(horizon, max(arrival + 1, (horizon * 3) // 4))
                sessions: list[dict[str, Any]] = []
                for idx, charger in enumerate(ev_assets[:10]):
                    if charger.capacity_kw <= 0.0:
                        continue
                    sessions.append(
                        {
                            "session_id": f"db_ev_{charger.id}_{idx}",
                            "arrival_step": arrival,
                            "departure_step": departure,
                            "battery_capacity_kwh": 60.0,
                            "initial_soc": 0.35,
                            "target_soc": 0.80,
                            "max_charge_kw": float(charger.capacity_kw),
                            "max_discharge_kw": 0.0,
                        }
                    )
                if sessions:
                    ev_dict = {"sessions": sessions}
                    hydrated_from_db = True
                    hydration_notes.append(
                        f"Hydrated {len(sessions)} EV session(s) from DB EV_CHARGER assets."
                    )
        else:
            hydration_notes.append(
                f"Linked environment '{environment.name}' (#{environment.id}) with {len(assets)} DB asset(s)."
            )

    # Expand scalar sequences required as explicit lists by the pure coordinator
    if chp_dict is not None:
        chp_dict["dispatch_electric_kw"] = _expand_scalar_to_list(
            chp_dict.get("dispatch_electric_kw", 0.0), horizon
        )
    if p2x_dict is not None:
        p2x_dict["electric_input_request_kw"] = _expand_scalar_to_list(
            p2x_dict.get("electric_input_request_kw", 0.0), horizon
        )
        p2x_dict["h2_demand_kg"] = _expand_scalar_to_list(
            p2x_dict.get("h2_demand_kg", 0.0), horizon
        )

    base_params: dict[str, Any] = {
        "horizon_steps": horizon,
        "dt_hours": dt_hours,
        "base_electric_load_kw": request.base_electric_load_kw,
        "thermal_demand_kw": request.thermal_demand_kw,
        "pv_generation_kw": pv_generation_kw,
    }

    coupled_params: dict[str, Any] = dict(base_params)
    active_subsystems: list[str] = []
    if bess_dict is not None:
        coupled_params["bess"] = bess_dict
        active_subsystems.append("bess")
    if hp_dict is not None:
        coupled_params["heat_pump"] = hp_dict
        active_subsystems.append("heat_pump")
    if tes_dict is not None:
        coupled_params["thermal_storage"] = tes_dict
        active_subsystems.append("thermal_storage")
    if chp_dict is not None:
        coupled_params["chp"] = chp_dict
        active_subsystems.append("chp")
    if p2x_dict is not None:
        coupled_params["p2x"] = p2x_dict
        active_subsystems.append("p2x")
    if ev_dict is not None:
        coupled_params["ev"] = ev_dict
        active_subsystems.append("ev")

    try:
        coupled_res = evaluate_sector_coupling_flexibility(coupled_params)
        uncoupled_res = evaluate_sector_coupling_flexibility(base_params)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc

    coupled_kpis = coupled_res["summary_kpis"]
    uncoupled_kpis = uncoupled_res["summary_kpis"]

    uncoupled_import = float(uncoupled_kpis["total_grid_import_kwh"])
    coupled_import = float(coupled_kpis["total_grid_import_kwh"])
    uncoupled_sc_pct = float(uncoupled_kpis["self_consumption_ratio"]) * 100.0
    coupled_sc_pct = float(coupled_kpis["self_consumption_ratio"]) * 100.0
    uncoupled_th_def = float(uncoupled_kpis["total_thermal_deficit_kwh"])
    coupled_th_def = float(coupled_kpis["total_thermal_deficit_kwh"])

    all_conserved = bool(coupled_res["energy_conservation"]["all_conserved"]) and bool(
        uncoupled_res["energy_conservation"]["all_conserved"]
    )

    baseline_delta = SectorCouplingBaselineDelta(
        uncoupled_grid_import_kwh=uncoupled_import,
        coupled_grid_import_kwh=coupled_import,
        grid_import_delta_kwh=coupled_import - uncoupled_import,
        uncoupled_self_consumption_pct=uncoupled_sc_pct,
        coupled_self_consumption_pct=coupled_sc_pct,
        self_consumption_delta_pct=coupled_sc_pct - uncoupled_sc_pct,
        uncoupled_thermal_deficit_kwh=uncoupled_th_def,
        coupled_thermal_deficit_kwh=coupled_th_def,
        thermal_served_gain_kwh=uncoupled_th_def - coupled_th_def,
        peak_flex_up_kw=float(coupled_kpis["peak_flex_up_kw"]),
        peak_flex_down_kw=float(coupled_kpis["peak_flex_down_kw"]),
        total_flex_up_kwh=float(coupled_kpis["total_flex_up_kwh"]),
        total_flex_down_kwh=float(coupled_kpis["total_flex_down_kwh"]),
        energy_conserved=all_conserved,
    )

    data_source, is_sample = _resolve_data_source(
        hydrated_from_db=hydrated_from_db,
        preset_label=request.preset_label,
    )

    return SectorCouplingResponse(
        data_source=data_source,
        is_sample=is_sample,
        preset_label=request.preset_label,
        environment_id=environment.id if environment else None,
        environment_name=environment.name if environment else None,
        hydration_notes=hydration_notes,
        horizon_steps=horizon,
        dt_hours=dt_hours,
        active_subsystems=active_subsystems,
        baseline_delta=baseline_delta,
        summary_kpis={k: float(v) for k, v in coupled_kpis.items()},
        uncoupled_summary_kpis={k: float(v) for k, v in uncoupled_kpis.items()},
        energy_conservation=coupled_res["energy_conservation"],
        flex_up_kw=coupled_res["flex_up_kw"],
        flex_down_kw=coupled_res["flex_down_kw"],
        flex_by_asset=coupled_res["flex_by_asset"],
        carriers=coupled_res["carriers"],
    )


# ---------------------------------------------------------------------------
# 3. 4GDH / 5GDHC District Heating Network Service
# ---------------------------------------------------------------------------
async def evaluate_district_heating(
    db: AsyncSession,
    request: DistrictHeatingRequest,
    user_id: int,
) -> DistrictHeatingResponse:
    """Attach optional DB environment context, run DHN evaluation, and compare vs 3GDH baseline."""
    hydration_notes: list[str] = []
    environment: Environment | None = None
    building_count: int | None = None
    connected_count: int | None = None
    hydrated_from_db = False

    if request.environment_id is not None:
        environment = await _get_authorized_environment(
            db, request.environment_id, user_id
        )
        buildings = await _load_environment_buildings(db, environment.id)
        building_count = len(buildings)
        connected_count = sum(1 for b in buildings if b.connected_to_network)
        hydrated_from_db = True
        hydration_notes.append(
            f"Linked environment '{environment.name}' (#{environment.id}): "
            f"{building_count} building(s), {connected_count} connected to thermal network."
        )

    nodes_payload = [node.model_dump() for node in request.nodes]
    segments_payload: list[dict[str, Any]] = []
    for seg in request.segments:
        seg_dict = seg.model_dump(exclude_none=True)
        inner_d = float(seg_dict["inner_diameter_m"])
        if "outer_diameter_m" not in seg_dict:
            seg_dict["outer_diameter_m"] = inner_d * _DEFAULT_PIPE_OUTER_RATIO
        if "jacket_diameter_m" not in seg_dict:
            seg_dict["jacket_diameter_m"] = (
                float(seg_dict["outer_diameter_m"]) * _DEFAULT_PIPE_JACKET_RATIO
            )
        segments_payload.append(seg_dict)

    candidate_params: dict[str, Any] = {
        "nodes": nodes_payload,
        "segments": segments_payload,
        "substation_demands_kw": request.substation_demands_kw,
        "ground_temp_c": request.ground_temp_c,
        "timestep_hours": request.timestep_hours,
        "pump_efficiency": request.pump_efficiency,
        "max_velocity_m_s": request.max_velocity_m_s,
        "max_dp_pa_per_m": request.max_dp_pa_per_m,
        "configuration": request.configuration,
        "include_timeseries": request.include_timeseries,
    }
    if request.supply_temp_c is not None:
        candidate_params["supply_temp_c"] = request.supply_temp_c
    if request.return_temp_c is not None:
        candidate_params["return_temp_c"] = request.return_temp_c
    if request.delta_t_c is not None:
        candidate_params["delta_t_c"] = request.delta_t_c
    if request.outdoor_temp_c is not None:
        candidate_params["outdoor_temp_c"] = request.outdoor_temp_c
    if request.supply_curve is not None:
        candidate_params["supply_curve"] = request.supply_curve.model_dump()
    if request.max_source_capacity_kw is not None:
        candidate_params["max_source_capacity_kw"] = request.max_source_capacity_kw

    try:
        candidate = evaluate_district_heating_network(candidate_params)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc

    cand_loss_kwh = float(candidate["summary"]["total_heat_loss_kwh"])
    cand_eff_pct = float(candidate["kpis"]["thermal_efficiency_pct"])
    cand_pump_kwh = float(candidate["summary"]["total_pump_electricity_kwh"])
    cand_generation = str(candidate["kpis"]["network_generation"])

    if request.compare_3gdh_baseline:
        baseline_params: dict[str, Any] = {
            "nodes": nodes_payload,
            "segments": segments_payload,
            "substation_demands_kw": request.substation_demands_kw,
            "supply_temp_c": request.baseline_supply_temp_c,
            "return_temp_c": request.baseline_return_temp_c,
            "ground_temp_c": request.ground_temp_c,
            "timestep_hours": request.timestep_hours,
            "pump_efficiency": request.pump_efficiency,
            "max_velocity_m_s": request.max_velocity_m_s,
            "max_dp_pa_per_m": request.max_dp_pa_per_m,
            "configuration": request.configuration,
            "include_timeseries": False,
        }
        if request.max_source_capacity_kw is not None:
            baseline_params["max_source_capacity_kw"] = request.max_source_capacity_kw
        try:
            baseline = evaluate_district_heating_network(baseline_params)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"3GDH baseline evaluation failed: {exc}",
            ) from exc

        base_loss_kwh = float(baseline["summary"]["total_heat_loss_kwh"])
        base_eff_pct = float(baseline["kpis"]["thermal_efficiency_pct"])
        base_pump_kwh = float(baseline["summary"]["total_pump_electricity_kwh"])
        base_generation = str(baseline["kpis"]["network_generation"])
        loss_reduction_kwh = base_loss_kwh - cand_loss_kwh
        loss_reduction_pct = (
            (100.0 * loss_reduction_kwh / base_loss_kwh) if base_loss_kwh > 0.0 else 0.0
        )

        baseline_delta = DistrictHeatingBaselineDelta(
            baseline_compared=True,
            baseline_generation=base_generation,
            baseline_supply_temp_c=request.baseline_supply_temp_c,
            baseline_return_temp_c=request.baseline_return_temp_c,
            baseline_heat_loss_kwh=base_loss_kwh,
            candidate_heat_loss_kwh=cand_loss_kwh,
            heat_loss_reduction_kwh=loss_reduction_kwh,
            heat_loss_reduction_pct=loss_reduction_pct,
            baseline_thermal_efficiency_pct=base_eff_pct,
            candidate_thermal_efficiency_pct=cand_eff_pct,
            thermal_efficiency_delta_pct=cand_eff_pct - base_eff_pct,
            baseline_pump_energy_kwh=base_pump_kwh,
            candidate_pump_energy_kwh=cand_pump_kwh,
            pump_energy_delta_kwh=cand_pump_kwh - base_pump_kwh,
            network_generation=cand_generation,
        )
    else:
        baseline_delta = DistrictHeatingBaselineDelta(
            baseline_compared=False,
            baseline_generation=cand_generation,
            baseline_supply_temp_c=float(candidate["summary"]["mean_supply_temp_c"]),
            baseline_return_temp_c=float(candidate["summary"]["mean_return_temp_c"]),
            baseline_heat_loss_kwh=cand_loss_kwh,
            candidate_heat_loss_kwh=cand_loss_kwh,
            heat_loss_reduction_kwh=0.0,
            heat_loss_reduction_pct=0.0,
            baseline_thermal_efficiency_pct=cand_eff_pct,
            candidate_thermal_efficiency_pct=cand_eff_pct,
            thermal_efficiency_delta_pct=0.0,
            baseline_pump_energy_kwh=cand_pump_kwh,
            candidate_pump_energy_kwh=cand_pump_kwh,
            pump_energy_delta_kwh=0.0,
            network_generation=cand_generation,
        )

    data_source, is_sample = _resolve_data_source(
        hydrated_from_db=hydrated_from_db,
        preset_label=request.preset_label,
    )

    return DistrictHeatingResponse(
        data_source=data_source,
        is_sample=is_sample,
        preset_label=request.preset_label,
        environment_id=environment.id if environment else None,
        environment_name=environment.name if environment else None,
        building_count=building_count,
        connected_to_network_count=connected_count,
        hydration_notes=hydration_notes,
        topology=candidate["topology"],
        summary=candidate["summary"],
        energy_balance=candidate["energy_balance"],
        kpis=candidate["kpis"],
        segments=candidate["segments"],
        bottleneck_segments=candidate["bottleneck_segments"],
        hydraulic_compliant=bool(candidate["hydraulic_compliant"]),
        energy_reconciled=bool(candidate["energy_reconciled"]),
        baseline_delta=baseline_delta,
        timeseries=candidate.get("timeseries"),
    )
