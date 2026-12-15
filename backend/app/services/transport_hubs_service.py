"""Service layer for Maritime, Aviation & Rail Transport Hubs Studio.

Orchestrates strict owner-scoped and workspace-checked DB hydration (anti-IDOR)
with peak-demand feasibility guards, then invokes the three pure calculation engines:
- ``port_cold_ironing.simulate_port_cold_ironing``
- ``airport_egse_microgrid.simulate_airport_egse_microgrid``
- ``rail_regenerative_ess.calculate_rail_regenerative_ess``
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
from app.repositories import workspace_repository
from app.schemas.transport_hubs import (
    AirportEgseRequest,
    AirportEgseResponse,
    PortColdIroningRequest,
    PortColdIroningResponse,
    RailRegenEssRequest,
    RailRegenEssResponse,
)
from app.services.calculations.airport_egse_microgrid import (
    simulate_airport_egse_microgrid,
)
from app.services.calculations.port_cold_ironing import simulate_port_cold_ironing
from app.services.calculations.rail_regenerative_ess import (
    calculate_rail_regenerative_ess,
)

# National grid CO2 intensity defaults (kgCO2/kWh) for NL/SE/BE.
_COUNTRY_GRID_CO2_KG_PER_KWH: dict[Country, float] = {
    Country.NL: 0.389,
    Country.SE: 0.041,
    Country.BE: 0.167,
}

# Conservative per-class GPU + PCA electrical peak estimate (kW) for feasibility guarding.
_AIRCRAFT_PEAK_APRON_KW: dict[str, float] = {
    "narrow_body": 140.0,
    "wide_body": 300.0,
    "regional_turboprop": 67.0,
    "regional_electric": 47.0,
}


class EnvironmentNotFoundError(Exception):
    """Raised when an environment ID is missing, unowned, or inaccessible."""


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
    solar_pv_kw: float
    battery_power_kw: float
    battery_storage_kwh: float
    ev_charger_kw: float
    transformer_capacity_kw: float | None


def _synthesize_pv_profile_kw(
    peak_kw: float, n_steps: int, dt_hours: float | list[float]
) -> list[float]:
    """Generate a smooth diurnal solar bell curve scaled to ``peak_kw`` (kW)."""
    if peak_kw <= 0.0:
        return [0.0] * n_steps
    dt_series = dt_hours if isinstance(dt_hours, list) else [dt_hours] * n_steps
    profile: list[float] = []
    elapsed = 0.0
    for step in range(n_steps):
        step_dt = float(dt_series[step])
        hour_of_day = (elapsed + 0.5 * step_dt) % 24.0
        elapsed += step_dt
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
    """Fetch an owned Environment + its assets/LECs, failing closed on foreign/revoked IDs."""
    env = await environment_repo.get_environment(db, environment_id, user_id=user_id)
    if env is None:
        raise EnvironmentNotFoundError("Environment not found")

    if env.workspace_id is not None:
        member = await workspace_repository.get_member(db, env.workspace_id, user_id)
        if member is None:
            raise EnvironmentNotFoundError("Environment not found")

    assets = await asset_repo.get_assets(
        db, environment_id, skip=0, limit=1000, user_id=user_id
    )
    lecs = await lec_repo.get_lecs_by_environment(db, environment_id, skip=0, limit=100)

    solar_pv_kw = math.fsum(
        float(a.capacity_kw) for a in assets if a.asset_type == AssetType.SOLAR_PV
    )
    battery_power_kw = math.fsum(
        float(a.capacity_kw) for a in assets if a.asset_type == AssetType.BATTERY
    )
    battery_storage_kwh = math.fsum(
        float(a.storage_kwh)
        if a.storage_kwh is not None
        else float(a.capacity_kw) * 2.0
        for a in assets
        if a.asset_type == AssetType.BATTERY
    )
    ev_charger_kw = math.fsum(
        float(a.capacity_kw) for a in assets if a.asset_type == AssetType.EV_CHARGER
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
        solar_pv_kw=solar_pv_kw,
        battery_power_kw=battery_power_kw,
        battery_storage_kwh=battery_storage_kwh,
        ev_charger_kw=ev_charger_kw,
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


def _estimate_port_peak_ops_grid_kw(request: PortColdIroningRequest) -> float:
    """Compute peak concurrent shore-power grid draw across scheduled vessel calls."""
    berth_map = {b.berth_id: b for b in request.berths}
    peak_kw = 0.0
    for t in range(request.horizon_steps):
        step_draw = 0.0
        for call in request.vessel_calls:
            berth = berth_map[call.berth_id]
            if (
                berth.ops_type == "none"
                or not call.ops_ready
                or t < call.arrival_step + call.connect_steps
                or t >= call.departure_step - call.disconnect_steps
            ):
                continue
            capable = min(call.berth_load_kw, berth.max_power_kw)
            if capable <= 0.0:
                continue
            eta = (
                berth.transformer_efficiency * berth.sfc_efficiency
                if call.vessel_frequency_hz != berth.grid_frequency_hz
                else berth.transformer_efficiency
            )
            step_draw += capable / eta + berth.standby_loss_kw
        if step_draw > peak_kw:
            peak_kw = step_draw
    return peak_kw


def _estimate_airport_peak_demand_kw(request: AirportEgseRequest) -> float:
    """Compute conservative peak concurrent airport microgrid load (kW)."""
    n = len(request.import_prices_eur_per_kwh)
    base_series = (
        request.terminal_base_load_kw
        if isinstance(request.terminal_base_load_kw, list)
        else [request.terminal_base_load_kw] * n
    )
    peak_kw = 0.0
    for t in range(n):
        step_load = float(base_series[t])
        for turn in request.turnarounds:
            if turn.t_arr <= t < turn.t_dep:
                default_peak = _AIRCRAFT_PEAK_APRON_KW.get(turn.aircraft_class, 150.0)
                gpu = turn.gpu_kw if turn.gpu_kw is not None else default_peak
                pca_cap = (
                    turn.pca_max_kw
                    if turn.pca_max_kw is not None
                    else (default_peak if turn.pca_enabled else 0.0)
                )
                step_load += max(
                    default_peak, gpu + (pca_cap if turn.pca_enabled else 0.0)
                )
                step_load += turn.p_max_kw
        for sess in request.egse_sessions:
            if sess.t_arr <= t < sess.t_dep:
                step_load += sess.p_charge_max_kw
        for ac_sess in request.aircraft_charging_sessions:
            if ac_sess.t_arr <= t < ac_sess.t_dep:
                step_load += ac_sess.p_max_kw
        if step_load > peak_kw:
            peak_kw = step_load
    return peak_kw


async def run_port_cold_ironing(
    db: AsyncSession,
    user_id: int,
    request: PortColdIroningRequest,
) -> PortColdIroningResponse:
    """Simulate multi-berth ISO/IEC/IEEE 80005 port cold-ironing OPS microgrid."""
    payload: dict[str, Any] = request.model_dump(
        exclude={"environment_id"}, exclude_none=True
    )
    hydration_report: dict[str, Any] | None = None

    if request.environment_id is not None:
        ctx = await _load_hydration_context(db, request.environment_id, user_id)
        overrides: dict[str, Any] = {}
        notes: list[str] = []

        if request.grid_co2_kg_per_kwh is None:
            payload["grid_co2_kg_per_kwh"] = ctx.grid_co2_kg_per_kwh
            overrides["grid_co2_kg_per_kwh"] = ctx.grid_co2_kg_per_kwh

        if ctx.solar_pv_kw > 0.0 and request.pv_generation_kw is None:
            payload["pv_generation_kw"] = _synthesize_pv_profile_kw(
                ctx.solar_pv_kw, request.horizon_steps, request.step_hours
            )
            overrides["pv_generation_peak_kw"] = ctx.solar_pv_kw

        if (
            ctx.transformer_capacity_kw is not None
            and ctx.transformer_capacity_kw > 0.0
        ):
            peak_ops_kw = _estimate_port_peak_ops_grid_kw(request)
            if ctx.transformer_capacity_kw >= peak_ops_kw:
                payload["substation_limit_kw"] = ctx.transformer_capacity_kw
                overrides["substation_limit_kw"] = ctx.transformer_capacity_kw
            else:
                notes.append(
                    f"Environment LEC transformer ({ctx.transformer_capacity_kw:.1f} kW) "
                    f"is below peak scheduled OPS demand ({peak_ops_kw:.1f} kW); "
                    "kept request substation_limit_kw to avoid artificial unmet shore power."
                )

        if ctx.battery_power_kw > 0.0 and ctx.battery_storage_kwh > 0.0:
            req_bess = request.bess
            if req_bess is None or req_bess.capacity_kwh <= 0.0:
                bess_cfg = dict(payload.get("bess") or {})
                bess_cfg["capacity_kwh"] = ctx.battery_storage_kwh
                bess_cfg["max_charge_kw"] = ctx.battery_power_kw
                bess_cfg["max_discharge_kw"] = ctx.battery_power_kw
                payload["bess"] = bess_cfg
                overrides["bess.capacity_kwh"] = ctx.battery_storage_kwh
                overrides["bess.max_power_kw"] = ctx.battery_power_kw
            elif (
                ctx.battery_storage_kwh >= req_bess.capacity_kwh
                and ctx.battery_power_kw
                >= max(req_bess.max_charge_kw, req_bess.max_discharge_kw)
            ):
                bess_cfg = dict(payload["bess"])
                bess_cfg["capacity_kwh"] = ctx.battery_storage_kwh
                bess_cfg["max_charge_kw"] = ctx.battery_power_kw
                bess_cfg["max_discharge_kw"] = ctx.battery_power_kw
                payload["bess"] = bess_cfg
                overrides["bess.capacity_kwh"] = ctx.battery_storage_kwh
                overrides["bess.max_power_kw"] = ctx.battery_power_kw
            else:
                notes.append(
                    f"Environment BATTERY ({ctx.battery_storage_kwh:.1f} kWh / "
                    f"{ctx.battery_power_kw:.1f} kW) is smaller than scenario BESS "
                    f"({req_bess.capacity_kwh:.1f} kWh / {req_bess.max_discharge_kw:.1f} kW); "
                    "kept scenario BESS sizing."
                )

        if not overrides and not notes:
            notes.append(
                "No matching SOLAR_PV/BATTERY/LEC overrides found; kept request inputs."
            )
        hydration_report = _build_hydration_report(ctx, overrides, notes)

    result = simulate_port_cold_ironing(payload)
    return PortColdIroningResponse(
        hydrated_from_environment=hydration_report,
        horizon_steps=result["horizon_steps"],
        step_hours=result["step_hours"],
        horizon_hours=result["horizon_hours"],
        substation_limit_kw=result["substation_limit_kw"],
        effective_peak_shave_target_kw=result["effective_peak_shave_target_kw"],
        energy_summary=result["energy_summary"],
        fueleu_maritime=result["fueleu_maritime"],
        emissions=result["emissions"],
        financials=result["financials"],
        berth_summaries=result["berth_summaries"],
        call_results=result["call_results"],
        timeseries=result.get("timeseries"),
    )


async def run_airport_egse(
    db: AsyncSession,
    user_id: int,
    request: AirportEgseRequest,
) -> AirportEgseResponse:
    """Simulate airport eGSE, electric aircraft turnaround, PV & BESS microgrid."""
    payload: dict[str, Any] = request.model_dump(
        exclude={"environment_id"}, exclude_none=True
    )
    n_steps = len(request.import_prices_eur_per_kwh)
    hydration_report: dict[str, Any] | None = None

    if request.environment_id is not None:
        ctx = await _load_hydration_context(db, request.environment_id, user_id)
        overrides: dict[str, Any] = {}
        notes: list[str] = []

        if request.grid_co2_kg_per_kwh is None:
            payload["grid_co2_kg_per_kwh"] = ctx.grid_co2_kg_per_kwh
            overrides["grid_co2_kg_per_kwh"] = ctx.grid_co2_kg_per_kwh

        if ctx.solar_pv_kw > 0.0 and request.pv_generation_kw is None:
            payload["pv_generation_kw"] = _synthesize_pv_profile_kw(
                ctx.solar_pv_kw, n_steps, request.dt_hours
            )
            overrides["pv_generation_peak_kw"] = ctx.solar_pv_kw

        if (
            ctx.transformer_capacity_kw is not None
            and ctx.transformer_capacity_kw > 0.0
            and request.feeder_import_limit_kw is None
        ):
            peak_demand_kw = _estimate_airport_peak_demand_kw(request)
            if ctx.transformer_capacity_kw >= peak_demand_kw:
                payload["feeder_import_limit_kw"] = ctx.transformer_capacity_kw
                overrides["feeder_import_limit_kw"] = ctx.transformer_capacity_kw
            else:
                notes.append(
                    f"Environment LEC transformer ({ctx.transformer_capacity_kw:.1f} kW) "
                    f"is below conservative peak apron + charging demand ({peak_demand_kw:.1f} kW); "
                    "kept request feeder_import_limit_kw to preserve turnaround feasibility."
                )

        if ctx.battery_power_kw > 0.0 and ctx.battery_storage_kwh > 0.0:
            req_bess = request.bess
            if req_bess is None or req_bess.capacity_kwh <= 0.0:
                bess_cfg = dict(payload.get("bess") or {})
                bess_cfg["capacity_kwh"] = ctx.battery_storage_kwh
                bess_cfg["p_charge_max_kw"] = ctx.battery_power_kw
                bess_cfg["p_discharge_max_kw"] = ctx.battery_power_kw
                payload["bess"] = bess_cfg
                overrides["bess.capacity_kwh"] = ctx.battery_storage_kwh
                overrides["bess.p_max_kw"] = ctx.battery_power_kw
            elif (
                ctx.battery_storage_kwh >= req_bess.capacity_kwh
                and ctx.battery_power_kw
                >= max(req_bess.p_charge_max_kw, req_bess.p_discharge_max_kw)
            ):
                bess_cfg = dict(payload["bess"])
                bess_cfg["capacity_kwh"] = ctx.battery_storage_kwh
                bess_cfg["p_charge_max_kw"] = ctx.battery_power_kw
                bess_cfg["p_discharge_max_kw"] = ctx.battery_power_kw
                payload["bess"] = bess_cfg
                overrides["bess.capacity_kwh"] = ctx.battery_storage_kwh
                overrides["bess.p_max_kw"] = ctx.battery_power_kw
            else:
                notes.append(
                    f"Environment BATTERY ({ctx.battery_storage_kwh:.1f} kWh / "
                    f"{ctx.battery_power_kw:.1f} kW) is smaller than scenario BESS "
                    f"({req_bess.capacity_kwh:.1f} kWh / {req_bess.p_discharge_max_kw:.1f} kW); "
                    "kept scenario BESS sizing."
                )

        if not overrides and not notes:
            notes.append(
                "No matching SOLAR_PV/BATTERY/LEC overrides found; kept request inputs."
            )
        hydration_report = _build_hydration_report(ctx, overrides, notes)

    result = simulate_airport_egse_microgrid(payload)
    return AirportEgseResponse(
        hydrated_from_environment=hydration_report,
        baseline=result["baseline"],
        flexible=result["flexible"],
        kpis=result["kpis"],
        apron_loads=result["apron_loads"],
        profiles=result["profiles"],
    )


async def run_rail_regen_ess(
    db: AsyncSession,
    user_id: int,
    request: RailRegenEssRequest,
) -> RailRegenEssResponse:
    """Simulate EN 50163 rail/metro regenerative braking and wayside ESS dispatch."""
    payload: dict[str, Any] = request.model_dump(
        exclude={"environment_id"}, exclude_none=True
    )
    n_steps = len(request.traction_demand_kw)
    hydration_report: dict[str, Any] | None = None

    if request.environment_id is not None:
        ctx = await _load_hydration_context(db, request.environment_id, user_id)
        overrides: dict[str, Any] = {}
        notes: list[str] = []

        if request.emission_factor_kg_per_kwh is None:
            payload["emission_factor_kg_per_kwh"] = ctx.grid_co2_kg_per_kwh
            overrides["emission_factor_kg_per_kwh"] = ctx.grid_co2_kg_per_kwh

        if ctx.solar_pv_kw > 0.0 and request.pv_kw is None:
            payload["pv_kw"] = _synthesize_pv_profile_kw(
                ctx.solar_pv_kw, n_steps, request.step_hours
            )
            overrides["pv_peak_kw"] = ctx.solar_pv_kw

        if (
            ctx.transformer_capacity_kw is not None
            and ctx.transformer_capacity_kw > 0.0
            and request.substation_import_limit_kw is None
        ):
            peak_ac_traction_kw = (
                max(request.traction_demand_kw) / request.eta_rectifier
            )
            if ctx.transformer_capacity_kw >= peak_ac_traction_kw:
                payload["substation_import_limit_kw"] = ctx.transformer_capacity_kw
                overrides["substation_import_limit_kw"] = ctx.transformer_capacity_kw
            else:
                notes.append(
                    f"Environment LEC transformer ({ctx.transformer_capacity_kw:.1f} kW) "
                    f"is below peak AC traction demand ({peak_ac_traction_kw:.1f} kW); "
                    "kept request substation_import_limit_kw to avoid artificial import exceedance."
                )

        if ctx.battery_power_kw > 0.0 and ctx.battery_storage_kwh > 0.0:
            if request.capacity_kwh <= 0.0 or (
                ctx.battery_storage_kwh >= request.capacity_kwh
                and ctx.battery_power_kw
                >= max(request.p_charge_max_kw, request.p_discharge_max_kw)
            ):
                payload["capacity_kwh"] = ctx.battery_storage_kwh
                payload["p_charge_max_kw"] = ctx.battery_power_kw
                payload["p_discharge_max_kw"] = ctx.battery_power_kw
                overrides["capacity_kwh"] = ctx.battery_storage_kwh
                overrides["p_ess_max_kw"] = ctx.battery_power_kw
            else:
                notes.append(
                    f"Environment BATTERY ({ctx.battery_storage_kwh:.1f} kWh / "
                    f"{ctx.battery_power_kw:.1f} kW) is smaller than scenario wayside ESS "
                    f"({request.capacity_kwh:.1f} kWh / {request.p_discharge_max_kw:.1f} kW); "
                    "kept scenario ESS sizing to preserve regenerative braking capture."
                )

        if not overrides and not notes:
            notes.append(
                "No matching SOLAR_PV/BATTERY/LEC overrides found; kept request inputs."
            )
        hydration_report = _build_hydration_report(ctx, overrides, notes)

    result = calculate_rail_regenerative_ess(payload)
    return RailRegenEssResponse(
        hydrated_from_environment=hydration_report,
        horizon_steps=result["horizon_steps"],
        step_hours=result["step_hours"],
        nominal_voltage_v=result["nominal_voltage_v"],
        reversible_substation=result["reversible_substation"],
        enforce_terminal_soc=result["enforce_terminal_soc"],
        timeseries=result["timeseries"],
        baseline_no_ess=result["baseline_no_ess"],
        kpis=result["kpis"],
        conservation=result["conservation"],
    )
