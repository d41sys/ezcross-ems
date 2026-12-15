"""Service layer orchestrating Grid Code & VVO pure calculations and DB hydration.

Responsibilities:
- Strict tenant-scoped environment ownership verification (``Environment.user_id``).
- Optional hydration of real transformer, Solar PV, and BESS capacities from
  existing LEC and Asset rows without fabricating cable impedance data.
- Offloading CPU-bound BFS / DP / compliance loops via ``asyncio.to_thread``.
- Translating calculation ``ValueError`` exceptions into domain validation errors.
"""

from __future__ import annotations

import asyncio
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import AssetType
from app.repositories.asset import get_assets
from app.repositories.environment import get_environment
from app.repositories.lec import get_lecs_by_environment
from app.schemas.grid_code_vvo import (
    EnvironmentHydrationMetadata,
    GridCodeComplianceRequest,
    GridCodeComplianceResponse,
    OltcVvoRequest,
    OltcVvoResponse,
    ThreePhaseUnbalancedRequest,
    ThreePhaseUnbalancedResponse,
)
from app.services.calculations.grid_code_compliance import (
    evaluate_grid_code_compliance,
)
from app.services.calculations.oltc_volt_var_vvo import optimize_oltc_volt_var_vvo
from app.services.calculations.three_phase_unbalanced_pf import (
    calculate_three_phase_unbalanced_pf,
)

_DEFAULT_OLTC_BASE_KVA = 1000.0


class GridCodeVvoServiceError(Exception):
    """Base domain error raised by Grid Code & VVO orchestration."""

    status_code: int = 500

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class GridCodeVvoNotFoundError(GridCodeVvoServiceError):
    """Raised when a requested environment does not exist or belongs to another user."""

    status_code = 404


class GridCodeVvoValidationError(GridCodeVvoServiceError):
    """Raised when physical network parameters or hydrated capacities are invalid."""

    status_code = 422


async def _load_environment_hydration(
    db: AsyncSession,
    environment_id: int,
    user_id: int,
) -> EnvironmentHydrationMetadata:
    """Verify environment ownership and aggregate real LEC/DER capacities from DB."""
    env = await get_environment(db, environment_id, user_id=user_id)
    if env is None:
        raise GridCodeVvoNotFoundError(f"Environment {environment_id} not found")

    lecs = await get_lecs_by_environment(db, environment_id)
    assets = await get_assets(db, environment_id, limit=1000, user_id=user_id)

    transformer_caps = [
        float(lec.transformer_capacity_kw)
        for lec in lecs
        if lec.transformer_capacity_kw is not None and lec.transformer_capacity_kw > 0.0
    ]
    lec_transformer_capacity_kw = (
        round(sum(transformer_caps), 3) if transformer_caps else None
    )

    total_solar_pv_kw = round(
        sum(
            float(asset.capacity_kw)
            for asset in assets
            if asset.asset_type == AssetType.SOLAR_PV and asset.capacity_kw > 0.0
        ),
        3,
    )
    total_battery_power_kw = round(
        sum(
            float(asset.capacity_kw)
            for asset in assets
            if asset.asset_type == AssetType.BATTERY and asset.capacity_kw > 0.0
        ),
        3,
    )
    total_battery_storage_kwh = round(
        sum(
            float(asset.storage_kwh)
            for asset in assets
            if asset.asset_type == AssetType.BATTERY
            and asset.storage_kwh is not None
            and asset.storage_kwh > 0.0
        ),
        3,
    )

    return EnvironmentHydrationMetadata(
        environment_id=env.id,
        environment_name=env.name,
        country=str(
            env.country.value if hasattr(env.country, "value") else env.country
        ),
        lec_transformer_capacity_kw=lec_transformer_capacity_kw,
        total_solar_pv_kw=total_solar_pv_kw,
        total_battery_power_kw=total_battery_power_kw,
        total_battery_storage_kwh=total_battery_storage_kwh,
        applied_fields=[],
    )


async def run_three_phase_unbalanced(
    db: AsyncSession,
    user_id: int,
    request: ThreePhaseUnbalancedRequest,
) -> ThreePhaseUnbalancedResponse:
    """Execute 3-phase unbalanced LV power flow & optional active phase balancing."""
    hydration: EnvironmentHydrationMetadata | None = None
    if request.environment_id is not None:
        hydration = await _load_environment_hydration(
            db, request.environment_id, user_id
        )

    payload: dict[str, Any] = request.model_dump(
        exclude={"environment_id"}, exclude_none=True
    )

    inverters: list[dict[str, Any]] = payload.get("inverters", [])
    missing_inv_indices = [
        idx for idx, inv in enumerate(inverters) if inv.get("s_max_phase_kva") is None
    ]
    if missing_inv_indices:
        der_total_kw = 0.0
        if hydration is not None:
            der_total_kw = (
                hydration.total_battery_power_kw
                if hydration.total_battery_power_kw > 0.0
                else hydration.total_solar_pv_kw
            )
        if der_total_kw <= 0.0:
            raise GridCodeVvoValidationError(
                "Each inverter requires s_max_phase_kva when no Battery or Solar PV "
                "asset is available in the selected environment"
            )
        per_inv_total_kva = der_total_kw / len(missing_inv_indices)
        per_phase_kva = max(0.5, round(per_inv_total_kva / 3.0, 3))
        for idx in missing_inv_indices:
            inv = inverters[idx]
            inv["s_max_phase_kva"] = per_phase_kva
            if inv.get("s_max_total_kva") is None:
                inv["s_max_total_kva"] = round(per_inv_total_kva, 3)
            if hydration is not None:
                hydration.applied_fields.append(f"inverters[{idx}].s_max_phase_kva")
                if (
                    inv.get("mode") in ("bess", "pv_bess")
                    and inv.get("energy_capacity_kwh") is None
                    and hydration.total_battery_storage_kwh > 0.0
                ):
                    e_kwh = round(
                        hydration.total_battery_storage_kwh / len(missing_inv_indices),
                        3,
                    )
                    inv["energy_capacity_kwh"] = e_kwh
                    inv.setdefault("soc_init_kwh", round(0.5 * e_kwh, 3))
                    inv.setdefault("soc_min_kwh", round(0.1 * e_kwh, 3))
                    inv.setdefault("soc_max_kwh", round(0.9 * e_kwh, 3))
                    hydration.applied_fields.append(
                        f"inverters[{idx}].energy_capacity_kwh"
                    )

    try:
        raw_result = await asyncio.to_thread(
            calculate_three_phase_unbalanced_pf, payload
        )
    except ValueError as exc:
        raise GridCodeVvoValidationError(str(exc)) from exc

    return ThreePhaseUnbalancedResponse(
        **raw_result,
        hydrated_from_environment=hydration,
    )


async def run_oltc_vvo(
    db: AsyncSession,
    user_id: int,
    request: OltcVvoRequest,
) -> OltcVvoResponse:
    """Execute exact multi-period discrete OLTC + Volt-Var Optimization."""
    hydration: EnvironmentHydrationMetadata | None = None
    if request.environment_id is not None:
        hydration = await _load_environment_hydration(
            db, request.environment_id, user_id
        )

    payload: dict[str, Any] = request.model_dump(
        exclude={"environment_id"}, exclude_none=True
    )

    network = payload["network"]
    if network.get("base_kva") is None:
        if (
            hydration is not None
            and hydration.lec_transformer_capacity_kw is not None
            and hydration.lec_transformer_capacity_kw > 0.0
        ):
            network["base_kva"] = hydration.lec_transformer_capacity_kw
            hydration.applied_fields.append("network.base_kva")
        else:
            network["base_kva"] = _DEFAULT_OLTC_BASE_KVA

    base_inverters: dict[str, dict[str, Any]] = payload.get("inverters") or {}
    missing_bus_ids = [
        bus_id
        for bus_id, spec in base_inverters.items()
        if spec.get("s_rated_kva") is None
    ]
    if missing_bus_ids:
        der_kw = 0.0
        if hydration is not None:
            der_kw = hydration.total_solar_pv_kw + hydration.total_battery_power_kw
        if der_kw <= 0.0:
            raise GridCodeVvoValidationError(
                "Inverter s_rated_kva is required when no Solar PV or Battery asset "
                "is available in the selected environment"
            )
        per_inv_kva = round(der_kw / len(missing_bus_ids), 3)
        for bus_id in missing_bus_ids:
            base_inverters[bus_id]["s_rated_kva"] = per_inv_kva
            if hydration is not None:
                hydration.applied_fields.append(f"inverters.{bus_id}.s_rated_kva")

    try:
        raw_result = await asyncio.to_thread(optimize_oltc_volt_var_vvo, payload)
    except ValueError as exc:
        raise GridCodeVvoValidationError(str(exc)) from exc

    return OltcVvoResponse(
        **raw_result,
        hydrated_from_environment=hydration,
    )


async def run_grid_code_compliance(
    db: AsyncSession,
    user_id: int,
    request: GridCodeComplianceRequest,
) -> GridCodeComplianceResponse:
    """Execute end-to-end EN 50549-1 / EU 2016/631 / EN 50160 / IEC 60076-7 audit."""
    hydration: EnvironmentHydrationMetadata | None = None
    if request.environment_id is not None:
        hydration = await _load_environment_hydration(
            db, request.environment_id, user_id
        )

    payload: dict[str, Any] = request.model_dump(
        exclude={"environment_id"}, exclude_none=True
    )

    inverter_cfg: dict[str, Any] = payload["inverter"]
    if inverter_cfg.get("s_rated_kva") is None:
        der_kw = 0.0
        if hydration is not None:
            der_kw = (
                hydration.total_solar_pv_kw
                if hydration.total_solar_pv_kw > 0.0
                else hydration.total_battery_power_kw
            )
        if der_kw <= 0.0:
            raise GridCodeVvoValidationError(
                "inverter.s_rated_kva is required when no Solar PV or Battery asset "
                "is available in the selected environment"
            )
        inverter_cfg["s_rated_kva"] = der_kw
        if hydration is not None:
            hydration.applied_fields.append("inverter.s_rated_kva")

    transformer_cfg: dict[str, Any] = payload["transformer"]
    if transformer_cfg.get("s_rated_kva") is None:
        if (
            hydration is not None
            and hydration.lec_transformer_capacity_kw is not None
            and hydration.lec_transformer_capacity_kw > 0.0
        ):
            transformer_cfg["s_rated_kva"] = hydration.lec_transformer_capacity_kw
            hydration.applied_fields.append("transformer.s_rated_kva")
        else:
            raise GridCodeVvoValidationError(
                "transformer.s_rated_kva is required when no LEC transformer capacity "
                "is available in the selected environment"
            )

    try:
        raw_result = await asyncio.to_thread(evaluate_grid_code_compliance, payload)
    except ValueError as exc:
        raise GridCodeVvoValidationError(str(exc)) from exc

    return GridCodeComplianceResponse(
        **raw_result,
        hydrated_from_environment=hydration,
    )
