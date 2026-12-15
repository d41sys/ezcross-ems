"""Service layer orchestrating stochastic CVaR dispatch, grid-forming BESS, and FBMC coupling."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import AssetType
from app.repositories import (
    asset as asset_repo,
)
from app.repositories import (
    environment as environment_repo,
)
from app.repositories import (
    lec as lec_repo,
)
from app.schemas.stochastic_stability import (
    EnvironmentHydrationMetadata,
    FbmcCnecInput,
    FbmcNpBoundsInput,
    FbmcZonalRequest,
    FbmcZonalResponse,
    GridFormingBessRequest,
    GridFormingBessResponse,
    StochasticCvarRequest,
    StochasticCvarResponse,
)
from app.services.calculations.fbmc_zonal_coupling import simulate_fbmc_horizon
from app.services.calculations.grid_forming_bess import calculate_grid_forming_bess
from app.services.calculations.stochastic_dispatch import (
    calculate_stochastic_dispatch,
    compute_cvar_pareto_frontier,
)

_DEFAULT_GFM_P_RATED_MW = 5.0
_DEFAULT_GFM_E_CAPACITY_MWH = 10.0
_DEFAULT_GFM_HEADROOM_FRACTION = 0.25
_DEFAULT_STOCHASTIC_GRID_LIMIT_KW = 1000.0


class StochasticStabilityNotFoundError(Exception):
    """Raised when a referenced Environment does not exist or is not owned by the caller."""


class StochasticStabilityValidationError(Exception):
    """Raised when calculation inputs violate domain or physical invariants."""


@dataclass(frozen=True)
class _EnvironmentHydrationContext:
    """Aggregated asset and LEC capacity extracted from an owned Environment."""

    environment_id: int
    environment_name: str
    country: str
    battery_count: int
    total_battery_power_kw: float | None
    total_battery_energy_kwh: float | None
    average_battery_efficiency: float | None
    transformer_capacity_kw: float | None


async def _load_environment_context(
    db: AsyncSession,
    environment_id: int,
    user_id: int,
) -> _EnvironmentHydrationContext:
    """Load an owned Environment along with its battery assets and LEC transformer ratings."""
    env = await environment_repo.get_environment(db, environment_id, user_id=user_id)
    if env is None:
        raise StochasticStabilityNotFoundError(
            f"Environment {environment_id} not found"
        )

    assets = await asset_repo.get_assets(
        db, environment_id, limit=1000, user_id=user_id
    )
    lecs = await lec_repo.get_lecs_by_environment(db, environment_id)

    battery_assets = [
        asset
        for asset in assets
        if asset.asset_type == AssetType.BATTERY
        and asset.capacity_kw is not None
        and float(asset.capacity_kw) > 0.0
    ]

    total_power_kw: float | None = None
    total_energy_kwh: float | None = None
    avg_eff: float | None = None
    if battery_assets:
        total_power_kw = math.fsum(float(a.capacity_kw) for a in battery_assets)
        total_energy_kwh = math.fsum(
            float(a.storage_kwh)
            if a.storage_kwh is not None and float(a.storage_kwh) > 0.0
            else float(a.capacity_kw) * 2.0
            for a in battery_assets
        )
        valid_effs = [
            float(a.efficiency)
            for a in battery_assets
            if a.efficiency is not None and 0.0 < float(a.efficiency) <= 1.0
        ]
        if valid_effs:
            avg_eff = math.fsum(valid_effs) / len(valid_effs)

    lec_capacities = [
        float(lec.transformer_capacity_kw)
        for lec in lecs
        if lec.transformer_capacity_kw is not None
        and float(lec.transformer_capacity_kw) > 0.0
    ]
    transformer_kw = math.fsum(lec_capacities) if lec_capacities else None

    country_str = str(
        env.country.value if hasattr(env.country, "value") else env.country
    )
    return _EnvironmentHydrationContext(
        environment_id=int(env.id),
        environment_name=str(env.name),
        country=country_str,
        battery_count=len(battery_assets),
        total_battery_power_kw=total_power_kw,
        total_battery_energy_kwh=total_energy_kwh,
        average_battery_efficiency=avg_eff,
        transformer_capacity_kw=transformer_kw,
    )


def _build_metadata(
    ctx: _EnvironmentHydrationContext,
    hydrated_fields: list[str],
    notes: list[str],
) -> EnvironmentHydrationMetadata:
    return EnvironmentHydrationMetadata(
        environment_id=ctx.environment_id,
        environment_name=ctx.environment_name,
        country=ctx.country,
        hydrated_fields=hydrated_fields,
        battery_count=ctx.battery_count,
        total_battery_power_kw=ctx.total_battery_power_kw,
        total_battery_energy_kwh=ctx.total_battery_energy_kwh,
        transformer_capacity_kw=ctx.transformer_capacity_kw,
        notes=notes,
    )


async def run_stochastic_cvar(
    db: AsyncSession,
    user_id: int,
    request: StochasticCvarRequest,
) -> StochasticCvarResponse:
    """Execute two-stage stochastic CVaR / VSS / EVPI dispatch and optional Pareto frontier."""
    metadata: EnvironmentHydrationMetadata | None = None
    hydrated_fields: list[str] = []
    notes: list[str] = []

    grid_import_kw = request.grid_import_limit_kw
    grid_export_kw = request.grid_export_limit_kw
    battery_dict: dict[str, Any] | None = (
        request.battery.model_dump(exclude_none=True)
        if request.battery is not None
        else None
    )

    if request.environment_id is not None:
        ctx = await _load_environment_context(db, request.environment_id, user_id)
        if battery_dict is None and ctx.total_battery_power_kw is not None:
            assert ctx.total_battery_energy_kwh is not None
            eff = ctx.average_battery_efficiency or 0.95
            battery_dict = {
                "capacity_kwh": ctx.total_battery_energy_kwh,
                "max_charge_kw": ctx.total_battery_power_kw,
                "max_discharge_kw": ctx.total_battery_power_kw,
                "charge_efficiency": eff,
                "discharge_efficiency": eff,
                "soc_min_fraction": 0.10,
                "soc_max_fraction": 0.90,
                "initial_soc_fraction": 0.50,
                "terminal_soc_mode": "at_least_initial",
                "degradation_eur_per_kwh": 0.02,
            }
            hydrated_fields.append("battery")
            notes.append(
                f"Hydrated {ctx.battery_count} battery asset(s): "
                f"{ctx.total_battery_power_kw:.1f} kW / {ctx.total_battery_energy_kwh:.1f} kWh."
            )
        elif battery_dict is None:
            notes.append(
                "No BATTERY assets found in environment; running without battery storage."
            )

        if grid_import_kw is None and ctx.transformer_capacity_kw is not None:
            grid_import_kw = ctx.transformer_capacity_kw
            hydrated_fields.append("grid_import_limit_kw")
        if grid_export_kw is None and ctx.transformer_capacity_kw is not None:
            grid_export_kw = ctx.transformer_capacity_kw
            hydrated_fields.append("grid_export_limit_kw")
        if ctx.transformer_capacity_kw is not None and (
            "grid_import_limit_kw" in hydrated_fields
            or "grid_export_limit_kw" in hydrated_fields
        ):
            notes.append(
                f"Hydrated transformer grid limits from LEC: {ctx.transformer_capacity_kw:.1f} kW."
            )

        metadata = _build_metadata(ctx, hydrated_fields, notes)

    payload: dict[str, Any] = {
        "dt_hours": request.dt_hours,
        "grid_import_limit_kw": (
            grid_import_kw
            if grid_import_kw is not None
            else _DEFAULT_STOCHASTIC_GRID_LIMIT_KW
        ),
        "grid_export_limit_kw": (
            grid_export_kw
            if grid_export_kw is not None
            else _DEFAULT_STOCHASTIC_GRID_LIMIT_KW
        ),
        "battery": battery_dict,
        "scenarios": [scen.model_dump(exclude_none=True) for scen in request.scenarios],
        "risk_aversion": request.risk_aversion,
        "cvar_alpha": request.cvar_alpha,
        "allow_pv_curtailment": request.allow_pv_curtailment,
        "pv_curtailment_cost_eur_per_kwh": request.pv_curtailment_cost_eur_per_kwh,
        "allow_load_shedding": request.allow_load_shedding,
        "voll_eur_per_kwh": request.voll_eur_per_kwh,
        "demand_charge_eur_per_kw": request.demand_charge_eur_per_kw,
    }
    if request.da_import_price_eur_per_kwh is not None:
        payload["da_import_price_eur_per_kwh"] = request.da_import_price_eur_per_kwh
    if request.da_export_price_eur_per_kwh is not None:
        payload["da_export_price_eur_per_kwh"] = request.da_export_price_eur_per_kwh
    if request.imb_deficit_price_eur_per_kwh is not None:
        payload["imb_deficit_price_eur_per_kwh"] = request.imb_deficit_price_eur_per_kwh
    if request.imb_surplus_price_eur_per_kwh is not None:
        payload["imb_surplus_price_eur_per_kwh"] = request.imb_surplus_price_eur_per_kwh
    if request.cost_budget_eur is not None:
        payload["cost_budget_eur"] = request.cost_budget_eur
    if request.peak_threshold_kw is not None:
        payload["peak_threshold_kw"] = request.peak_threshold_kw

    try:
        result = calculate_stochastic_dispatch(payload)
        pareto = (
            compute_cvar_pareto_frontier(payload, lambdas=request.pareto_lambdas)
            if request.include_pareto_frontier
            else None
        )
    except ValueError as exc:
        raise StochasticStabilityValidationError(str(exc)) from exc

    return StochasticCvarResponse(
        status=str(result["status"]),
        dispatch=result["dispatch"],
        rp_neutral=result["rp_neutral"],
        stochastic_value=result["stochastic_value"],
        risk_comparison=result["risk_comparison"],
        ev_first_stage=result["ev_first_stage"],
        ws_scenarios=result["ws_scenarios"],
        eev_scenarios=result["eev_scenarios"],
        pareto_frontier=pareto,
        hydrated_from_environment=metadata,
    )


async def run_grid_forming_bess(
    db: AsyncSession,
    user_id: int,
    request: GridFormingBessRequest,
) -> GridFormingBessResponse:
    """Execute Grid-Forming BESS co-valuation, RfG 2.0 frequency event, and weak-grid SCR."""
    metadata: EnvironmentHydrationMetadata | None = None
    hydrated_fields: list[str] = []
    notes: list[str] = []

    p_rated_mw = request.p_rated_mw
    e_capacity_mwh = request.e_capacity_mwh
    eta_charge = request.eta_charge
    eta_discharge = request.eta_discharge

    if request.environment_id is not None:
        ctx = await _load_environment_context(db, request.environment_id, user_id)
        if ctx.total_battery_power_kw is not None:
            assert ctx.total_battery_energy_kwh is not None
            # DB assets store kW / kWh; grid_forming_bess strictly uses MW / MWh.
            if p_rated_mw is None:
                p_rated_mw = ctx.total_battery_power_kw / 1000.0
                hydrated_fields.append("p_rated_mw")
            if e_capacity_mwh is None:
                e_capacity_mwh = ctx.total_battery_energy_kwh / 1000.0
                hydrated_fields.append("e_capacity_mwh")
            notes.append(
                f"Converted {ctx.battery_count} DB battery asset(s) from kW/kWh to "
                f"{ctx.total_battery_power_kw / 1000.0:.4f} MW / "
                f"{ctx.total_battery_energy_kwh / 1000.0:.4f} MWh."
            )
        else:
            notes.append(
                "No BATTERY assets found in environment; using request/default MW/MWh sizing."
            )
        metadata = _build_metadata(ctx, hydrated_fields, notes)

    resolved_p_rated_mw = (
        p_rated_mw if p_rated_mw is not None else _DEFAULT_GFM_P_RATED_MW
    )
    resolved_e_capacity_mwh = (
        e_capacity_mwh if e_capacity_mwh is not None else _DEFAULT_GFM_E_CAPACITY_MWH
    )
    resolved_headroom_mw = (
        request.p_headroom_mw
        if request.p_headroom_mw is not None
        else round(_DEFAULT_GFM_HEADROOM_FRACTION * resolved_p_rated_mw, 6)
    )

    payload: dict[str, Any] = {
        "prices_eur_per_mwh": request.prices_eur_per_mwh,
        "dt_hours": request.dt_hours,
        "p_rated_mw": resolved_p_rated_mw,
        "e_capacity_mwh": resolved_e_capacity_mwh,
        "h_vsm_s": request.h_vsm_s,
        "eta_charge": eta_charge,
        "eta_discharge": eta_discharge,
        "degradation_eur_per_mwh": request.degradation_eur_per_mwh,
        "soc_min": request.soc_min,
        "soc_max": request.soc_max,
        "soc_init": request.soc_init,
        "p_headroom_mw": resolved_headroom_mw,
        "soc_reserve_lo": request.soc_reserve_lo,
        "soc_reserve_hi": request.soc_reserve_hi,
        "gfm_tariff_eur_per_mw_h": request.gfm_tariff_eur_per_mw_h,
        "gfm_tariff_eur_per_mvas_h": request.gfm_tariff_eur_per_mvas_h,
        "include_timeseries": request.include_timeseries,
    }
    if request.s_inv_mva is not None:
        payload["s_inv_mva"] = request.s_inv_mva
    if request.frequency_event is not None:
        payload["frequency_event"] = request.frequency_event.model_dump(
            exclude_none=True
        )
    if request.weak_grid is not None:
        payload["weak_grid"] = request.weak_grid.model_dump(exclude_none=True)

    try:
        result = calculate_grid_forming_bess(payload)
    except ValueError as exc:
        raise StochasticStabilityValidationError(str(exc)) from exc

    return GridFormingBessResponse(
        **result,
        hydrated_from_environment=metadata,
    )


def _serialize_cnec(cnec: FbmcCnecInput) -> dict[str, Any]:
    """Serialize CNEC dict, omitting ``ram_mw`` when ``f_max_mw`` is supplied without explicit RAM."""
    entry: dict[str, Any] = {
        "cnec_id": cnec.cnec_id,
        "ptdf": dict(cnec.ptdf),
        "f_ref_mw": cnec.f_ref_mw,
        "frm_mw": cnec.frm_mw,
        "fav_mw": cnec.fav_mw,
        "presolved": cnec.presolved,
    }
    if cnec.f_max_mw is not None:
        entry["f_max_mw"] = cnec.f_max_mw
    if cnec.ram_mw is not None:
        entry["ram_mw"] = cnec.ram_mw
    return entry


def _serialize_np_bounds(
    bounds: dict[str, FbmcNpBoundsInput],
) -> dict[str, dict[str, float]]:
    return {zone: item.model_dump(exclude_none=True) for zone, item in bounds.items()}


async def run_fbmc_zonal(
    db: AsyncSession,
    user_id: int,
    request: FbmcZonalRequest,
) -> FbmcZonalResponse:
    """Execute multi-period EU Core FBMC zonal coupling vs isolated autarky and 70% MinRAM."""
    metadata: EnvironmentHydrationMetadata | None = None

    if request.environment_id is not None:
        ctx = await _load_environment_context(db, request.environment_id, user_id)
        notes: list[str] = []
        if ctx.country in request.zones:
            notes.append(
                f"Environment home bidding zone {ctx.country} matched in FBMC corridor."
            )
        else:
            notes.append(
                f"Environment country {ctx.country} verified; corridor zones evaluated as requested."
            )
        metadata = _build_metadata(ctx, [], notes)

    serialized_periods: list[dict[str, Any]] = []
    for idx, period in enumerate(request.periods):
        zonal_bids_dict: dict[str, dict[str, list[dict[str, Any]]]] = {}
        for zone_id, z_bids in period.zonal_bids.items():
            zonal_bids_dict[zone_id] = {
                "supply": [bid.model_dump(exclude_none=True) for bid in z_bids.supply],
                "demand": [bid.model_dump(exclude_none=True) for bid in z_bids.demand],
            }
        p_dict: dict[str, Any] = {
            "period_id": period.period_id if period.period_id is not None else idx,
            "zonal_bids": zonal_bids_dict,
        }
        if period.mtu_hours is not None:
            p_dict["mtu_hours"] = period.mtu_hours
        if period.cnecs is not None:
            p_dict["cnecs"] = [_serialize_cnec(c) for c in period.cnecs]
        if period.np_bounds is not None:
            p_dict["np_bounds"] = _serialize_np_bounds(period.np_bounds)
        serialized_periods.append(p_dict)

    payload: dict[str, Any] = {
        "zones": list(request.zones),
        "cnecs": [_serialize_cnec(c) for c in request.cnecs],
        "periods": serialized_periods,
        "mtu_hours": request.mtu_hours,
        "minram_fraction": request.minram_fraction,
        "price_floor_eur_mwh": request.price_floor_eur_mwh,
        "price_cap_eur_mwh": request.price_cap_eur_mwh,
        "include_period_details": request.include_period_details,
        "include_bid_dispatch": request.include_bid_dispatch,
    }
    if request.np_bounds is not None:
        payload["np_bounds"] = _serialize_np_bounds(request.np_bounds)

    try:
        result = simulate_fbmc_horizon(payload)
    except ValueError as exc:
        raise StochasticStabilityValidationError(str(exc)) from exc

    return FbmcZonalResponse(
        **result,
        hydrated_from_environment=metadata,
    )
