"""Service layer for Network-Aware LinDistFlow ADMM & TSO-DSO P-Q FOR.

Handles DB ownership checks, real Environment/LEC/Building/Asset hydration
(never fabricating electrical line impedances), and delegates pure optimization
to ``app.services.calculations.network_aware_admm_for``.
"""

from __future__ import annotations

import asyncio
import math
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import Asset
from app.models.building import Building
from app.models.enums import AssetType
from app.models.environment import Environment
from app.models.lec import LEC
from app.schemas.network_flex import (
    NetworkAdmmOpfRequest,
    NetworkAdmmOpfResponse,
    PqFeasibleOperatingRegionRequest,
    PqFeasibleOperatingRegionResponse,
)
from app.services.calculations.network_aware_admm_for import (
    compute_pq_feasible_operating_region,
    solve_network_aware_admm,
)

DataSourceKind = Literal[
    "database_environment_with_user_feeder",
    "user_supplied",
    "sample_preset",
]


class EnvironmentNotFoundError(LookupError):
    """Raised when a requested environment does not exist or is not owned by user."""


@dataclass(frozen=True)
class _HydrationContext:
    data_source: DataSourceKind
    environment_id: int | None
    pcc_s_max_kva: float
    notes: list[str]


async def _hydrate_environment_context(
    db: AsyncSession,
    *,
    user_id: int,
    environment_id: int | None,
    requested_pcc_s_max_kva: float | None,
    preset_source: Literal["user_supplied", "sample_preset"] | None,
    include_asset_summary: bool,
) -> _HydrationContext:
    """Verify ownership and hydrate real DB LEC/Building/Asset context."""
    notes: list[str] = []

    if environment_id is None:
        if requested_pcc_s_max_kva is None:
            raise ValueError(
                "feeder.pcc_s_max_kva is required when environment_id is not provided"
            )
        source: DataSourceKind = (
            "sample_preset" if preset_source == "sample_preset" else "user_supplied"
        )
        notes.append(
            "Using explicitly provided radial feeder parameters "
            f"(PCC rating {requested_pcc_s_max_kva:.1f} kVA)."
        )
        return _HydrationContext(
            data_source=source,
            environment_id=None,
            pcc_s_max_kva=requested_pcc_s_max_kva,
            notes=notes,
        )

    env_result = await db.execute(
        select(Environment).where(
            Environment.id == environment_id,
            Environment.user_id == user_id,
        )
    )
    environment = env_result.scalar_one_or_none()
    if environment is None:
        raise EnvironmentNotFoundError("Environment not found")

    lec_result = await db.execute(
        select(LEC).where(LEC.environment_id == environment.id).order_by(LEC.id.asc())
    )
    lecs = list(lec_result.scalars().all())

    bldg_result = await db.execute(
        select(Building)
        .where(Building.environment_id == environment.id)
        .order_by(Building.id.asc())
    )
    buildings = list(bldg_result.scalars().all())

    asset_result = await db.execute(
        select(Asset)
        .where(Asset.environment_id == environment.id)
        .order_by(Asset.id.asc())
    )
    assets = list(asset_result.scalars().all())

    lec_transformer_kw: float | None = None
    if lecs:
        positive_caps = [
            float(lec.transformer_capacity_kw)
            for lec in lecs
            if lec.transformer_capacity_kw is not None
            and lec.transformer_capacity_kw > 0.0
        ]
        if positive_caps:
            lec_transformer_kw = math.fsum(positive_caps)

    if requested_pcc_s_max_kva is not None:
        resolved_pcc = requested_pcc_s_max_kva
        if lec_transformer_kw is not None:
            notes.append(
                f"Environment '{environment.name}' (ID {environment.id}) defines "
                f"{len(lecs)} LEC(s) with total transformer capacity "
                f"{lec_transformer_kw:.1f} kW; keeping explicit request PCC rating "
                f"{resolved_pcc:.1f} kVA."
            )
        else:
            notes.append(
                f"Environment '{environment.name}' (ID {environment.id}) has no "
                f"configured LEC transformer rating; using explicit PCC rating "
                f"{resolved_pcc:.1f} kVA."
            )
    else:
        if lec_transformer_kw is None:
            raise ValueError(
                f"Environment {environment.id} has no LEC with a positive "
                "transformer_capacity_kw; supply feeder.pcc_s_max_kva explicitly"
            )
        resolved_pcc = lec_transformer_kw
        notes.append(
            f"Hydrated PCC transformer rating ({resolved_pcc:.1f} kVA) from "
            f"environment '{environment.name}' (ID {environment.id}, "
            f"{len(lecs)} LEC(s))."
        )

    notes.append(
        f"Database context: {len(buildings)} building(s), {len(assets)} asset(s) "
        f"in environment '{environment.name}' (country {environment.country.value}). "
        "Electrical line impedances (r_ohm, x_ohm) remain caller-specified."
    )

    if include_asset_summary or assets:
        pv_kw = math.fsum(
            float(a.capacity_kw)
            for a in assets
            if a.asset_type == AssetType.SOLAR_PV and a.capacity_kw > 0.0
        )
        bess_kw = math.fsum(
            float(a.capacity_kw)
            for a in assets
            if a.asset_type == AssetType.BATTERY and a.capacity_kw > 0.0
        )
        bess_kwh = math.fsum(
            float(a.storage_kwh)
            for a in assets
            if a.asset_type == AssetType.BATTERY
            and a.storage_kwh is not None
            and a.storage_kwh > 0.0
        )
        notes.append(
            f"Environment DER inventory: SOLAR_PV {pv_kw:.1f} kW, "
            f"BATTERY {bess_kw:.1f} kW / {bess_kwh:.1f} kWh."
        )

    return _HydrationContext(
        data_source="database_environment_with_user_feeder",
        environment_id=environment.id,
        pcc_s_max_kva=resolved_pcc,
        notes=notes,
    )


async def run_network_aware_admm_opf(
    db: AsyncSession,
    *,
    user_id: int,
    request: NetworkAdmmOpfRequest,
) -> NetworkAdmmOpfResponse:
    """Hydrate DB context and run privacy-preserving LinDistFlow ADMM OPF."""
    hydration = await _hydrate_environment_context(
        db,
        user_id=user_id,
        environment_id=request.environment_id,
        requested_pcc_s_max_kva=request.feeder.pcc_s_max_kva,
        preset_source=request.preset_source,
        include_asset_summary=False,
    )

    calc_payload: dict[str, Any] = request.model_dump(
        exclude={"environment_id", "preset_source"}
    )
    calc_payload["feeder"]["pcc_s_max_kva"] = hydration.pcc_s_max_kva

    result = await asyncio.to_thread(solve_network_aware_admm, calc_payload)

    return NetworkAdmmOpfResponse.model_validate(
        {
            "data_source": hydration.data_source,
            "environment_id": hydration.environment_id,
            "hydrated_pcc_s_max_kva": hydration.pcc_s_max_kva,
            "hydration_notes": hydration.notes,
            **result,
        }
    )


async def run_pq_feasible_operating_region(
    db: AsyncSession,
    *,
    user_id: int,
    request: PqFeasibleOperatingRegionRequest,
) -> PqFeasibleOperatingRegionResponse:
    """Hydrate DB context and compute TSO-DSO P-Q Feasible Operating Region."""
    hydration = await _hydrate_environment_context(
        db,
        user_id=user_id,
        environment_id=request.environment_id,
        requested_pcc_s_max_kva=request.feeder.pcc_s_max_kva,
        preset_source=request.preset_source,
        include_asset_summary=True,
    )

    calc_payload: dict[str, Any] = request.model_dump(
        exclude={"environment_id", "preset_source"}
    )
    calc_payload["feeder"]["pcc_s_max_kva"] = hydration.pcc_s_max_kva

    result = await asyncio.to_thread(compute_pq_feasible_operating_region, calc_payload)

    return PqFeasibleOperatingRegionResponse.model_validate(
        {
            "data_source": hydration.data_source,
            "environment_id": hydration.environment_id,
            "hydrated_pcc_s_max_kva": hydration.pcc_s_max_kva,
            "hydration_notes": hydration.notes,
            **result,
        }
    )
