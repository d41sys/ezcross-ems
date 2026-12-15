"""Service layer for Wasserstein DRO dispatch with DB environment asset hydration."""

from __future__ import annotations

import math
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import Asset
from app.models.enums import AssetType
from app.models.environment import Environment
from app.models.lec import LEC
from app.models.user import User
from app.schemas.dro_dispatch import (
    DroDataSource,
    DroDispatchSolveRequest,
    DroDispatchSolveResponse,
    DroRadiusFrontierRequest,
    DroRadiusFrontierResponse,
)
from app.services.calculations.wasserstein_dro_dispatch import (
    compute_wasserstein_radius_frontier,
    solve_wasserstein_dro_dispatch,
)


class DroDispatchServiceError(Exception):
    """Domain error with an explicit HTTP status code for the endpoint layer."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


async def _hydrate_environment_context(
    *,
    db: AsyncSession,
    current_user: User,
    environment_id: int | None,
    raw_payload: dict[str, Any],
    is_sample_preset: bool,
) -> tuple[dict[str, Any], DroDataSource, list[str]]:
    """Hydrate BESS and transformer grid limits from a user-owned Environment."""
    payload = dict(raw_payload)
    hydration_notes: list[str] = []

    if environment_id is None:
        if payload.get("grid_import_limit_kw") is None:
            payload.pop("grid_import_limit_kw", None)
        if payload.get("grid_export_limit_kw") is None:
            payload.pop("grid_export_limit_kw", None)
        data_source: DroDataSource = (
            "sample_preset" if is_sample_preset else "user_supplied"
        )
        return payload, data_source, hydration_notes

    env_stmt = select(Environment).where(
        Environment.id == environment_id,
        Environment.user_id == current_user.id,
    )
    env = (await db.execute(env_stmt)).scalar_one_or_none()
    if env is None:
        raise DroDispatchServiceError(
            status_code=404,
            detail=f"Environment {environment_id} not found",
        )

    hydration_notes.append(
        f"Loaded environment '{env.name}' (#{env.id}, {env.environment_type.value}, {env.country.value})."
    )

    # Hydrate BATTERY assets when battery config is omitted
    if payload.get("battery") is None:
        bat_stmt = select(Asset).where(
            Asset.environment_id == env.id,
            Asset.asset_type == AssetType.BATTERY,
        )
        bat_assets = list((await db.execute(bat_stmt)).scalars().all())
        if bat_assets:
            total_power_kw = math.fsum(
                max(0.0, float(a.capacity_kw)) for a in bat_assets
            )
            total_energy_kwh = math.fsum(
                max(
                    0.0,
                    float(a.storage_kwh)
                    if a.storage_kwh is not None and a.storage_kwh > 0.0
                    else float(a.capacity_kw) * 2.0,
                )
                for a in bat_assets
            )
            eff_weights: list[tuple[float, float]] = []
            for a in bat_assets:
                if a.efficiency is not None and 0.0 < float(a.efficiency) <= 1.0:
                    weight = max(1.0, float(a.capacity_kw))
                    eff_weights.append((float(a.efficiency), weight))
            if eff_weights:
                avg_eff = math.fsum(e * w for e, w in eff_weights) / math.fsum(
                    w for _, w in eff_weights
                )
            else:
                avg_eff = 0.95
            one_way_eff = min(1.0, max(0.5, avg_eff))
            payload["battery"] = {
                "capacity_kwh": total_energy_kwh,
                "max_charge_kw": total_power_kw,
                "max_discharge_kw": total_power_kw,
                "charge_efficiency": one_way_eff,
                "discharge_efficiency": one_way_eff,
                "soc_min_fraction": 0.10,
                "soc_max_fraction": 0.90,
                "initial_soc_fraction": 0.50,
                "terminal_soc_mode": "at_least_initial",
                "degradation_eur_per_kwh": 0.01,
            }
            hydration_notes.append(
                f"Hydrated {len(bat_assets)} BATTERY asset(s): "
                f"{total_energy_kwh:.1f} kWh / {total_power_kw:.1f} kW "
                f"(efficiency {one_way_eff:.3f})."
            )
        else:
            hydration_notes.append(
                "No BATTERY assets found in environment; running with zero BESS capacity."
            )
    else:
        hydration_notes.append(
            "Using request-supplied battery parameters (overriding environment BATTERY assets)."
        )

    # Hydrate LEC transformer capacity when grid limits are omitted
    need_import = payload.get("grid_import_limit_kw") is None
    need_export = payload.get("grid_export_limit_kw") is None
    if need_import or need_export:
        lec_stmt = select(LEC).where(LEC.environment_id == env.id)
        lecs = list((await db.execute(lec_stmt)).scalars().all())
        total_tx_kw = math.fsum(
            max(0.0, float(lec.transformer_capacity_kw))
            for lec in lecs
            if lec.transformer_capacity_kw is not None
            and lec.transformer_capacity_kw > 0.0
        )
        if total_tx_kw > 0.0:
            if need_import:
                payload["grid_import_limit_kw"] = total_tx_kw
            if need_export:
                payload["grid_export_limit_kw"] = total_tx_kw
            hydration_notes.append(
                f"Hydrated grid import/export limit ({total_tx_kw:.1f} kW) "
                f"from {len(lecs)} LEC transformer record(s)."
            )
        else:
            if need_import:
                payload.pop("grid_import_limit_kw", None)
            if need_export:
                payload.pop("grid_export_limit_kw", None)
            hydration_notes.append(
                "No LEC transformer capacity found; using default 1000 kW grid limits."
            )

    return payload, "database_environment_with_user_scenarios", hydration_notes


def _request_to_calc_dict(
    request: DroDispatchSolveRequest | DroRadiusFrontierRequest,
) -> dict[str, Any]:
    raw = request.model_dump(exclude_none=True)
    raw.pop("environment_id", None)
    raw.pop("is_sample_preset", None)
    # Preserve explicit None semantics for optional hydration fields
    if request.battery is None:
        raw["battery"] = None
    if request.grid_import_limit_kw is None:
        raw["grid_import_limit_kw"] = None
    if request.grid_export_limit_kw is None:
        raw["grid_export_limit_kw"] = None
    return raw


async def solve_dro_dispatch(
    db: AsyncSession,
    current_user: User,
    request: DroDispatchSolveRequest,
) -> DroDispatchSolveResponse:
    """Hydrate environment assets if requested and run Type-1 W-DRO dispatch."""
    calc_payload, data_source, hydration_notes = await _hydrate_environment_context(
        db=db,
        current_user=current_user,
        environment_id=request.environment_id,
        raw_payload=_request_to_calc_dict(request),
        is_sample_preset=request.is_sample_preset,
    )
    try:
        result = solve_wasserstein_dro_dispatch(calc_payload)
    except ValueError as exc:
        raise DroDispatchServiceError(status_code=422, detail=str(exc)) from exc

    return DroDispatchSolveResponse(
        data_source=data_source,
        environment_id=request.environment_id,
        hydration_notes=hydration_notes,
        **result,
    )


async def solve_dro_radius_frontier(
    db: AsyncSession,
    current_user: User,
    request: DroRadiusFrontierRequest,
) -> DroRadiusFrontierResponse:
    """Hydrate environment assets if requested and sweep the Wasserstein radius frontier."""
    calc_payload, data_source, hydration_notes = await _hydrate_environment_context(
        db=db,
        current_user=current_user,
        environment_id=request.environment_id,
        raw_payload=_request_to_calc_dict(request),
        is_sample_preset=request.is_sample_preset,
    )
    try:
        result = compute_wasserstein_radius_frontier(calc_payload)
    except ValueError as exc:
        raise DroDispatchServiceError(status_code=422, detail=str(exc)) from exc

    return DroRadiusFrontierResponse(
        data_source=data_source,
        environment_id=request.environment_id,
        hydration_notes=hydration_notes,
        **result,
    )
