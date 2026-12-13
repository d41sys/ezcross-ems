"""Service layer for DSO Substation CapEx Deferral, IEEE 738 DLR, and IEEE 519 Harmonics."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import Asset
from app.models.enums import AssetType
from app.models.environment import Environment
from app.models.lec import LEC
from app.repositories.asset import get_assets
from app.repositories.environment import get_environment
from app.repositories.lec import get_lecs_by_environment
from app.schemas.dso_deferral import (
    DynamicLineRatingRequest,
    DynamicLineRatingResponse,
    EnvironmentHydrationProvenance,
    PowerQualityHarmonicsRequest,
    PowerQualityHarmonicsResponse,
    SubstationDeferralRequest,
    SubstationDeferralResponse,
)
from app.services.calculations.dynamic_line_rating import (
    calculate_dynamic_line_rating,
)
from app.services.calculations.power_quality_harmonics import (
    calculate_power_quality_harmonics,
)
from app.services.calculations.substation_upgrade_deferral import (
    analyze_substation_upgrade_deferral,
)


class DsoDeferralServiceError(Exception):
    """Base domain error for DSO deferral, DLR, and harmonics workflows."""

    status_code: int = 400

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class DsoDeferralNotFoundError(DsoDeferralServiceError):
    """Raised when a requested Environment does not exist or is not owned by the caller."""

    status_code: int = 404


class DsoDeferralValidationError(DsoDeferralServiceError):
    """Raised when domain physics or hydration inputs are invalid."""

    status_code: int = 422


@dataclass(frozen=True)
class _OwnedEnvironmentSnapshot:
    """Verified owned Environment snapshot with LEC and asset capacity aggregates."""

    environment: Environment
    lecs: list[LEC]
    assets: list[Asset]
    total_lec_kw: float
    battery_count: int
    total_battery_kw: float
    total_battery_kwh: float
    solar_pv_count: int
    total_solar_pv_kw: float

    def to_provenance(
        self, hydrated_fields: list[str]
    ) -> EnvironmentHydrationProvenance:
        return EnvironmentHydrationProvenance(
            environment_id=self.environment.id,
            environment_name=self.environment.name,
            country=str(self.environment.country),
            lec_count=len(self.lecs),
            total_lec_transformer_mva=(
                self.total_lec_kw / 1000.0 if self.total_lec_kw > 0.0 else None
            ),
            battery_count=self.battery_count,
            total_battery_power_mw=(
                self.total_battery_kw / 1000.0 if self.battery_count > 0 else None
            ),
            total_battery_energy_mwh=(
                self.total_battery_kwh / 1000.0 if self.battery_count > 0 else None
            ),
            solar_pv_count=self.solar_pv_count,
            total_solar_pv_mw=(
                self.total_solar_pv_kw / 1000.0 if self.solar_pv_count > 0 else None
            ),
            hydrated_fields=hydrated_fields,
        )


async def _load_owned_environment_snapshot(
    db: AsyncSession,
    environment_id: int,
    user_id: int,
) -> _OwnedEnvironmentSnapshot:
    """Load an Environment strictly owned by ``user_id`` along with its LECs and assets."""
    env = await get_environment(db, environment_id, user_id=user_id)
    if env is None:
        raise DsoDeferralNotFoundError(f"Environment {environment_id} not found")

    lecs = await get_lecs_by_environment(db, env.id, limit=1000)
    assets = await get_assets(db, env.id, limit=1000, user_id=user_id)

    total_lec_kw = sum(
        float(lec.transformer_capacity_kw)
        for lec in lecs
        if lec.transformer_capacity_kw is not None and lec.transformer_capacity_kw > 0.0
    )
    batteries = [a for a in assets if a.asset_type == AssetType.BATTERY]
    total_battery_kw = sum(float(a.capacity_kw) for a in batteries)
    total_battery_kwh = sum(
        float(a.storage_kwh) for a in batteries if a.storage_kwh is not None
    )
    solar_pvs = [a for a in assets if a.asset_type == AssetType.SOLAR_PV]
    total_solar_pv_kw = sum(float(a.capacity_kw) for a in solar_pvs)

    return _OwnedEnvironmentSnapshot(
        environment=env,
        lecs=lecs,
        assets=assets,
        total_lec_kw=total_lec_kw,
        battery_count=len(batteries),
        total_battery_kw=total_battery_kw,
        total_battery_kwh=total_battery_kwh,
        solar_pv_count=len(solar_pvs),
        total_solar_pv_kw=total_solar_pv_kw,
    )


def _hydrate_transformers_from_snapshot(
    snapshot: _OwnedEnvironmentSnapshot,
) -> list[dict[str, Any]]:
    """Build substation transformer specs (in MVA) from LEC transformer capacities (kW / 1000)."""
    hydrated: list[dict[str, Any]] = []
    for lec in snapshot.lecs:
        if (
            lec.transformer_capacity_kw is not None
            and lec.transformer_capacity_kw > 0.0
        ):
            hydrated.append(
                {
                    "id": f"LEC-{lec.id}",
                    "rated_mva": float(lec.transformer_capacity_kw) / 1000.0,
                    "impedance_pu": 0.10,
                    "cooling_mode": "ONAN",
                    "insulation_type": "thermally_upgraded",
                }
            )
    if not hydrated:
        raise DsoDeferralValidationError(
            f"Environment {snapshot.environment.id} has no LEC transformer_capacity_kw "
            "records; provide explicit transformers in the request"
        )
    return hydrated


def _hydrate_bess_from_snapshot(
    snapshot: _OwnedEnvironmentSnapshot,
) -> dict[str, Any]:
    """Build substation BESS spec (MW / MWh) from BATTERY assets (kW / 1000, kWh / 1000)."""
    if snapshot.battery_count == 0:
        raise DsoDeferralValidationError(
            f"Environment {snapshot.environment.id} has no BATTERY assets; "
            "provide an explicit bess specification in the request"
        )
    return {
        "energy_capacity_mwh": snapshot.total_battery_kwh / 1000.0,
        "max_power_mw": snapshot.total_battery_kw / 1000.0,
        "charge_efficiency": 0.95,
        "discharge_efficiency": 0.95,
        "soc_min_fraction": 0.1,
        "soc_max_fraction": 0.9,
        "soc_init_fraction": 0.5,
        "cyclic_soc": True,
        "degradation_cost_eur_per_mwh": 5.0,
        "annual_degradation_rate": 0.02,
    }


async def run_substation_deferral(
    db: AsyncSession,
    user_id: int,
    data: SubstationDeferralRequest,
) -> SubstationDeferralResponse:
    """Run IEC 60076-7 N-1 substation CapEx deferral with optional owned Environment hydration."""
    snapshot: _OwnedEnvironmentSnapshot | None = None
    hydrated_fields: list[str] = []

    if data.environment_id is not None:
        snapshot = await _load_owned_environment_snapshot(
            db, data.environment_id, user_id
        )

    if data.transformers is not None:
        transformers_payload: list[dict[str, Any]] = [
            tx.model_dump(exclude_none=True) for tx in data.transformers
        ]
    elif snapshot is not None:
        transformers_payload = _hydrate_transformers_from_snapshot(snapshot)
        hydrated_fields.append("transformers")
    else:
        raise DsoDeferralValidationError(
            "transformers must be provided when environment_id is omitted"
        )

    if data.bess is not None:
        bess_payload: dict[str, Any] = data.bess.model_dump(exclude_none=True)
    elif snapshot is not None:
        bess_payload = _hydrate_bess_from_snapshot(snapshot)
        hydrated_fields.append("bess")
    else:
        raise DsoDeferralValidationError(
            "bess must be provided when environment_id is omitted"
        )

    compliance_mode = data.compliance_mode
    if compliance_mode is None:
        compliance_mode = "n_minus_1" if len(transformers_payload) >= 2 else "n_minus_0"
    elif compliance_mode == "n_minus_1" and len(transformers_payload) < 2:
        raise DsoDeferralValidationError(
            "compliance_mode='n_minus_1' requires at least 2 transformers"
        )

    calc_payload: dict[str, Any] = {
        "transformers": transformers_payload,
        "load_mw": list(data.load_mw),
        "power_factor": data.power_factor,
        "ambient_temp_c": data.ambient_temp_c,
        "price_eur_per_mwh": data.price_eur_per_mwh,
        "dt_hours": data.dt_hours,
        "bess": bess_payload,
        "economics": data.economics.model_dump(exclude_none=True),
        "sharing_mode": data.sharing_mode,
        "compliance_mode": compliance_mode,
        "bess_unity_pf": data.bess_unity_pf,
        "include_timeseries": data.include_timeseries,
    }
    if data.reactive_mvar is not None:
        calc_payload["reactive_mvar"] = list(data.reactive_mvar)

    try:
        result = await asyncio.to_thread(
            analyze_substation_upgrade_deferral, calc_payload
        )
    except ValueError as exc:
        raise DsoDeferralValidationError(str(exc)) from exc

    provenance = (
        snapshot.to_provenance(hydrated_fields) if snapshot is not None else None
    )
    return SubstationDeferralResponse(
        **result,
        hydrated_from_environment=provenance,
    )


async def run_dynamic_line_rating(
    db: AsyncSession,
    user_id: int,
    data: DynamicLineRatingRequest,
) -> DynamicLineRatingResponse:
    """Run IEEE Std 738 Dynamic Line Rating corridor analysis with optional Environment check."""
    snapshot: _OwnedEnvironmentSnapshot | None = None
    hydrated_fields: list[str] = []

    if data.environment_id is not None:
        snapshot = await _load_owned_environment_snapshot(
            db, data.environment_id, user_id
        )

    calc_payload: dict[str, Any] = {
        "conductor": data.conductor,
        "voltage_ll_kv": data.voltage_kv,
        "n_conductors_per_phase": data.n_conductors_per_phase,
        "t_max_c": data.t_max_c,
        "elevation_m": data.elevation_m,
        "ambient_temp_c": list(data.ambient_temp_c),
        "wind_speed_m_per_s": list(data.wind_speed_m_per_s),
        "wind_angle_deg": data.wind_angle_deg,
        "q_solar_w_per_m2": data.solar_irradiance_w_m2,
        "generation_mw": list(data.generation_mw),
        "timestep_hours": data.timestep_hours,
        "power_factor": data.power_factor,
        "electricity_price_eur_per_mwh": data.electricity_price_eur_per_mwh,
        "co2_intensity_kg_per_mwh": data.co2_intensity_kg_per_mwh,
        "wind_speed_derate_factor": data.wind_speed_derate_factor,
        "ambient_temp_margin_c": data.ambient_temp_margin_c,
        "solar_margin_factor": data.solar_margin_factor,
        "rating_confidence_factor": data.rating_confidence_factor,
        "include_timeseries": data.include_timeseries,
    }
    if data.i_terminal_limit_a is not None:
        calc_payload["i_terminal_limit_a"] = data.i_terminal_limit_a

    try:
        result = await asyncio.to_thread(calculate_dynamic_line_rating, calc_payload)
    except ValueError as exc:
        raise DsoDeferralValidationError(str(exc)) from exc

    provenance = (
        snapshot.to_provenance(hydrated_fields) if snapshot is not None else None
    )
    return DynamicLineRatingResponse(
        **result,
        hydrated_from_environment=provenance,
    )


async def run_power_quality_harmonics(
    db: AsyncSession,
    user_id: int,
    data: PowerQualityHarmonicsRequest,
) -> PowerQualityHarmonicsResponse:
    """Run IEEE 519-2022 harmonics, K-factor derating, and reactive/APF optimization."""
    snapshot: _OwnedEnvironmentSnapshot | None = None
    hydrated_fields: list[str] = []

    if data.environment_id is not None:
        snapshot = await _load_owned_environment_snapshot(
            db, data.environment_id, user_id
        )

    transformer_rated_kva = data.transformer_rated_kva
    if (
        transformer_rated_kva is None
        and snapshot is not None
        and snapshot.total_lec_kw > 0.0
    ):
        transformer_rated_kva = snapshot.total_lec_kw
        hydrated_fields.append("transformer_rated_kva")

    calc_payload: dict[str, Any] = {
        "p_kw": list(data.p_kw),
        "q_kvar": list(data.q_kvar),
        "v_ll_kv": data.v_ll_kv,
        "s_sc_mva": data.s_sc_mva,
        "x_over_r": data.x_over_r,
        "step_hours": data.step_hours,
        "harmonic_spectrum_ratios": dict(data.harmonic_spectrum_ratios),
        "transformer_pec_r": data.transformer_pec_r,
        "tan_phi_inductive_limit": data.tan_phi_inductive_limit,
        "tan_phi_capacitive_limit": data.tan_phi_capacitive_limit,
        "reactive_penalty_eur_per_kvarh": data.reactive_penalty_eur_per_kvarh,
        "energy_price_eur_per_kwh": data.energy_price_eur_per_kwh,
        "apparent_demand_charge_eur_per_kva": data.apparent_demand_charge_eur_per_kva,
        "cap_step_kvar": data.cap_step_kvar,
        "cap_num_steps": data.cap_num_steps,
        "statcom_max_kvar": data.statcom_max_kvar,
        "loss_kw_per_kvar": data.loss_kw_per_kvar,
        "apf_max_current_a": data.apf_max_current_a,
        "apf_efficiency": data.apf_efficiency,
        "apf_loss_factor": data.apf_loss_factor,
        "apf_mode": data.apf_mode,
        "apf_cost_gated": data.apf_cost_gated,
        "include_timeseries": data.include_timeseries,
    }
    if data.i_demand_a is not None:
        calc_payload["i_demand_a"] = data.i_demand_a
    if data.feeder_resistance_ohm is not None:
        calc_payload["feeder_resistance_ohm"] = data.feeder_resistance_ohm
    if transformer_rated_kva is not None:
        calc_payload["transformer_rated_kva"] = transformer_rated_kva
    if data.capacitive_penalty_eur_per_kvarh is not None:
        calc_payload["capacitive_penalty_eur_per_kvarh"] = (
            data.capacitive_penalty_eur_per_kvarh
        )

    try:
        result = await asyncio.to_thread(
            calculate_power_quality_harmonics, calc_payload
        )
    except ValueError as exc:
        raise DsoDeferralValidationError(str(exc)) from exc

    provenance = (
        snapshot.to_provenance(hydrated_fields) if snapshot is not None else None
    )
    return PowerQualityHarmonicsResponse(
        **result,
        hydrated_from_environment=provenance,
    )
