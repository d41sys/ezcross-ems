"""District Planning service layer orchestrating pure engines with DB hydration.

Responsibilities:
- Strict ownership validation for optional ``environment_id`` hydration
  (``Environment.user_id == user_id``; raises ``DistrictPlanningNotFoundError`` -> 404).
- Real DB hydration from ``Environment``, ``Building``, ``Asset``, ``LEC``, and
  ``BuildingTimeSeries`` rows (never fabricates synthetic profiles when DB data
  is missing — raises ``DistrictPlanningValidationError`` -> 422 instead).
- Orchestration of the three read-only pure calculation engines:
  1. ``project_finance.evaluate_project_finance`` (+ no-FaaS / custom baseline delta & ADR 0003 stream separation)
  2. ``microgrid_resilience.evaluate_microgrid_resilience`` (+ no-backup outage VOLL baseline delta)
  3. ``energy_sharing_allocation.evaluate_energy_sharing`` (+ standalone vs community baseline delta)
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import Asset
from app.models.building import Building
from app.models.building_timeseries import BuildingTimeSeries
from app.models.enums import AssetType, ProfileKind
from app.models.environment import Environment
from app.models.lec import LEC
from app.schemas.district_planning import (
    DataSourceKind,
    EnvironmentContextSummary,
    LecEnergySharingBaselineDelta,
    LecEnergySharingStudyRequest,
    LecEnergySharingStudyResponse,
    MicrogridResilienceBaselineDelta,
    MicrogridResilienceStudyRequest,
    MicrogridResilienceStudyResponse,
    OutageDispatchTrace,
    ProjectFinanceBaselineDelta,
    ProjectFinanceRevenueStreams,
    ProjectFinanceStudyRequest,
    ProjectFinanceStudyResponse,
)
from app.services.calculations.energy_sharing_allocation import (
    evaluate_energy_sharing,
)
from app.services.calculations.microgrid_resilience import (
    evaluate_microgrid_resilience,
    simulate_islanding_outage,
)
from app.services.calculations.project_finance import evaluate_project_finance

_O1_PAYBACK_REDUCTION_TARGET_PCT: float = -10.0
_ZERO_TOL: float = 1e-12
_SLUG_RE = re.compile(r"[^a-z0-9]+")


class DistrictPlanningError(Exception):
    """Base error for district planning service operations."""


class DistrictPlanningNotFoundError(DistrictPlanningError):
    """Raised when a requested environment does not exist or is not owned by the user."""


class DistrictPlanningValidationError(DistrictPlanningError):
    """Raised when inputs or hydrated database records are insufficient or invalid."""


@dataclass(frozen=True)
class _OwnedEnvironmentBundle:
    environment: Environment
    buildings: list[Building]
    assets: list[Asset]
    lecs: list[LEC]
    summary: EnvironmentContextSummary


def _slugify(raw: str) -> str:
    cleaned = _SLUG_RE.sub("-", raw.strip().lower()).strip("-")
    return cleaned or "asset"


async def _load_owned_environment_bundle(
    db: AsyncSession,
    *,
    environment_id: int,
    user_id: int,
) -> _OwnedEnvironmentBundle:
    """Load an environment owned by ``user_id`` along with its buildings, assets, and LECs."""
    env_result = await db.execute(
        select(Environment).where(
            Environment.id == environment_id,
            Environment.user_id == user_id,
        )
    )
    environment = env_result.scalar_one_or_none()
    if environment is None:
        raise DistrictPlanningNotFoundError(f"Environment {environment_id} not found")

    buildings_result = await db.execute(
        select(Building)
        .where(Building.environment_id == environment_id)
        .order_by(Building.id)
    )
    buildings = list(buildings_result.scalars().all())

    assets_result = await db.execute(
        select(Asset).where(Asset.environment_id == environment_id).order_by(Asset.id)
    )
    assets = list(assets_result.scalars().all())

    lecs_result = await db.execute(
        select(LEC).where(LEC.environment_id == environment_id).order_by(LEC.id)
    )
    lecs = list(lecs_result.scalars().all())

    total_pv_kw = math.fsum(
        max(0.0, float(a.capacity_kw))
        for a in assets
        if a.asset_type == AssetType.SOLAR_PV
    )
    total_bess_kwh = math.fsum(
        max(0.0, float(a.storage_kwh or 0.0))
        for a in assets
        if a.asset_type == AssetType.BATTERY
    )
    total_bess_kw = math.fsum(
        max(0.0, float(a.capacity_kw))
        for a in assets
        if a.asset_type == AssetType.BATTERY
    )
    total_chp_kw = math.fsum(
        max(0.0, float(a.capacity_kw)) for a in assets if a.asset_type == AssetType.CHP
    )

    summary = EnvironmentContextSummary(
        environment_id=environment.id,
        name=environment.name,
        country=str(environment.country.value),
        environment_type=str(environment.environment_type.value),
        building_count=len(buildings),
        asset_count=len(assets),
        lec_count=len(lecs),
        total_pv_kw=total_pv_kw,
        total_bess_kwh=total_bess_kwh,
        total_bess_kw=total_bess_kw,
        total_chp_kw=total_chp_kw,
    )
    return _OwnedEnvironmentBundle(
        environment=environment,
        buildings=buildings,
        assets=assets,
        lecs=lecs,
        summary=summary,
    )


def _resolve_non_db_data_source(is_sample_preset: bool) -> DataSourceKind:
    return "sample_preset" if is_sample_preset else "user_supplied"


def _build_outage_dispatch_trace(
    *,
    critical_load_kw: list[float],
    pv_available_kw: list[float],
    dt_hours: float,
    bess: dict[str, Any] | None,
    generator: dict[str, Any] | None,
    soc_trace: list[float] | None,
) -> OutageDispatchTrace:
    """Build exact per-step dispatch series matching ``simulate_islanding_outage`` priority."""
    has_bess = bess is not None
    bess_capacity_kwh = float(bess["capacity_kwh"]) if bess is not None else 0.0
    bess_min_kwh = (
        bess_capacity_kwh * float(bess.get("min_soc", 0.1)) if bess is not None else 0.0
    )
    bess_max_kwh = (
        bess_capacity_kwh * float(bess.get("max_soc", 0.95))
        if bess is not None
        else 0.0
    )
    bess_stored_kwh = (
        bess_capacity_kwh * float(bess.get("initial_soc", 0.5))
        if bess is not None
        else 0.0
    )
    bess_max_charge_kw = (
        float(bess["max_charge_kw"])
        if bess is not None and bess.get("max_charge_kw") is not None
        else bess_capacity_kwh
    )
    bess_max_discharge_kw = (
        float(bess["max_discharge_kw"])
        if bess is not None and bess.get("max_discharge_kw") is not None
        else bess_capacity_kwh
    )
    bess_eta_c = float(bess.get("charge_efficiency", 0.95)) if bess is not None else 1.0
    bess_eta_d = (
        float(bess.get("discharge_efficiency", 0.95)) if bess is not None else 1.0
    )

    has_gen = generator is not None
    gen_rated_kw = float(generator["rated_kw"]) if generator is not None else 0.0
    gen_min_load_kw = (
        float(generator.get("min_load_kw", 0.0)) if generator is not None else 0.0
    )
    gen_fuel_remaining_kwh: float | None = None
    if generator is not None:
        if generator.get("fuel_reserve_kwh_e") is not None:
            gen_fuel_remaining_kwh = float(generator["fuel_reserve_kwh_e"])
        elif generator.get("fuel_reserve_liters") is not None:
            kwh_per_liter = float(generator.get("kwh_per_liter", 3.5))
            gen_fuel_remaining_kwh = (
                float(generator["fuel_reserve_liters"]) * kwh_per_liter
            )

    pv_to_load_series: list[float] = []
    bess_discharge_series: list[float] = []
    generator_to_load_series: list[float] = []
    unserved_series: list[float] = []

    for load_kw, pv_kw in zip(critical_load_kw, pv_available_kw, strict=True):
        pv_to_load_kw = min(load_kw, pv_kw)
        surplus_pv_kw = pv_kw - pv_to_load_kw
        deficit_kw = load_kw - pv_to_load_kw

        if (
            has_bess
            and surplus_pv_kw > 0.0
            and bess_capacity_kwh > 0.0
            and bess_max_charge_kw > 0.0
        ):
            headroom_kwh = max(0.0, bess_max_kwh - bess_stored_kwh)
            if headroom_kwh > 0.0:
                max_ac_charge_kw = headroom_kwh / (dt_hours * bess_eta_c)
                charge_kw = min(surplus_pv_kw, bess_max_charge_kw, max_ac_charge_kw)
                stored_in_kwh = charge_kw * dt_hours * bess_eta_c
                if stored_in_kwh >= headroom_kwh:
                    bess_stored_kwh = bess_max_kwh
                else:
                    bess_stored_kwh += stored_in_kwh

        discharge_kw = 0.0
        if (
            has_bess
            and deficit_kw > 0.0
            and bess_capacity_kwh > 0.0
            and bess_max_discharge_kw > 0.0
        ):
            avail_stored_kwh = max(0.0, bess_stored_kwh - bess_min_kwh)
            if avail_stored_kwh > 0.0:
                max_ac_discharge_kw = avail_stored_kwh * bess_eta_d / dt_hours
                discharge_kw = min(
                    deficit_kw, bess_max_discharge_kw, max_ac_discharge_kw
                )
                stored_out_kwh = (discharge_kw * dt_hours) / bess_eta_d
                if stored_out_kwh >= avail_stored_kwh:
                    discharge_kw = (avail_stored_kwh * bess_eta_d) / dt_hours
                    bess_stored_kwh = bess_min_kwh
                else:
                    bess_stored_kwh -= stored_out_kwh
        remaining_deficit_kw = max(0.0, deficit_kw - discharge_kw)

        gen_to_load_kw = 0.0
        if has_gen and remaining_deficit_kw > 0.0 and gen_rated_kw > 0.0:
            avail_gen_kw = (
                min(gen_rated_kw, gen_fuel_remaining_kwh / dt_hours)
                if gen_fuel_remaining_kwh is not None
                else gen_rated_kw
            )
            if (
                avail_gen_kw > 0.0
                and avail_gen_kw + _ZERO_TOL * max(1.0, gen_min_load_kw)
                >= gen_min_load_kw
            ):
                target_gen_kw = max(remaining_deficit_kw, gen_min_load_kw)
                gen_output_kw = min(target_gen_kw, avail_gen_kw)
                gen_to_load_kw = min(remaining_deficit_kw, gen_output_kw)
                if gen_fuel_remaining_kwh is not None:
                    fuel_used_kwh = gen_output_kw * dt_hours
                    if fuel_used_kwh >= gen_fuel_remaining_kwh:
                        gen_output_kw = gen_fuel_remaining_kwh / dt_hours
                        gen_to_load_kw = min(remaining_deficit_kw, gen_output_kw)
                        gen_fuel_remaining_kwh = 0.0
                    else:
                        gen_fuel_remaining_kwh -= fuel_used_kwh

        unserved_kw = max(0.0, remaining_deficit_kw - gen_to_load_kw)

        pv_to_load_series.append(pv_to_load_kw)
        bess_discharge_series.append(discharge_kw)
        generator_to_load_series.append(gen_to_load_kw)
        unserved_series.append(unserved_kw)

    return OutageDispatchTrace(
        critical_load_kw=list(critical_load_kw),
        pv_to_load_kw=pv_to_load_series,
        bess_discharge_kw=bess_discharge_series,
        generator_to_load_kw=generator_to_load_series,
        unserved_kw=unserved_series,
        soc_trace=list(soc_trace) if soc_trace is not None else None,
    )


class DistrictPlanningService:
    """Service orchestrating district project finance, microgrid resilience, and LEC sharing."""

    async def evaluate_project_finance_study(
        self,
        db: AsyncSession,
        *,
        user_id: int,
        request: ProjectFinanceStudyRequest,
    ) -> ProjectFinanceStudyResponse:
        """Evaluate project finance bankability with explicit baseline-delta and ADR 0003 streams."""
        env_context: EnvironmentContextSummary | None = None
        hydration_notes: list[str] = []

        if request.environment_id is not None:
            bundle = await _load_owned_environment_bundle(
                db,
                environment_id=request.environment_id,
                user_id=user_id,
            )
            env_context = bundle.summary
            hydration_notes.append(
                f"Attached database environment #{bundle.environment.id} "
                f"({bundle.environment.name}, {bundle.summary.building_count} buildings, "
                f"{bundle.summary.asset_count} assets, {bundle.summary.total_pv_kw:.1f} kW PV, "
                f"{bundle.summary.total_bess_kwh:.1f} kWh BESS); financial inputs supplied by caller."
            )
            data_source: DataSourceKind = "database_environment_with_user_inputs"
        else:
            data_source = _resolve_non_db_data_source(request.is_sample_preset)
            if request.is_sample_preset:
                hydration_notes.append(
                    "Evaluated using an explicitly labelled sample district finance preset."
                )

        candidate_payload: dict[str, Any] = {
            "capex_eur": request.capex_eur,
            "annual_opex_eur": request.annual_opex_eur,
            "lifetime_years": request.lifetime_years,
            "discount_rate": request.discount_rate,
            "degradation_rate": request.degradation_rate,
            "escalation_rate": request.escalation_rate,
            "residual_value_eur": request.residual_value_eur,
            "swing_pct": request.swing_pct,
            "finance_rate": request.finance_rate,
            "reinvestment_rate": request.reinvestment_rate,
            "debt_ratio": request.debt_ratio,
            "interest_rate": request.interest_rate,
            "tenor_years": request.tenor_years,
            "grace_years": request.grace_years,
            "min_dscr_covenant": request.min_dscr_covenant,
            "annual_energy_kwh": request.annual_energy_kwh,
        }
        streams_separated = request.annual_revenue_eur is None
        if streams_separated:
            candidate_payload["energy_savings_eur"] = (
                request.energy_savings_eur
                if request.energy_savings_eur is not None
                else 0.0
            )
            candidate_payload["faas_revenue_eur"] = (
                request.faas_revenue_eur
                if request.faas_revenue_eur is not None
                else 0.0
            )
        else:
            candidate_payload["annual_revenue_eur"] = request.annual_revenue_eur

        try:
            candidate = evaluate_project_finance(candidate_payload)
        except ValueError as exc:
            raise DistrictPlanningValidationError(str(exc)) from exc

        # Build baseline payload for explicit candidate-vs-baseline delta reporting
        has_custom_baseline = (
            request.baseline_capex_eur is not None
            or request.baseline_annual_opex_eur is not None
            or request.baseline_energy_savings_eur is not None
        )
        baseline_payload: dict[str, Any] = {
            "capex_eur": (
                request.baseline_capex_eur
                if request.baseline_capex_eur is not None
                else request.capex_eur
            ),
            "annual_opex_eur": (
                request.baseline_annual_opex_eur
                if request.baseline_annual_opex_eur is not None
                else request.annual_opex_eur
            ),
            "lifetime_years": request.lifetime_years,
            "discount_rate": request.discount_rate,
            "degradation_rate": request.degradation_rate,
            "escalation_rate": request.escalation_rate,
            "residual_value_eur": request.residual_value_eur,
            "swing_pct": request.swing_pct,
            "finance_rate": request.finance_rate,
            "reinvestment_rate": request.reinvestment_rate,
            "annual_energy_kwh": request.annual_energy_kwh,
        }

        if has_custom_baseline:
            baseline_label = "custom_baseline"
            if request.baseline_energy_savings_eur is not None:
                baseline_payload["energy_savings_eur"] = (
                    request.baseline_energy_savings_eur
                )
                baseline_payload["faas_revenue_eur"] = 0.0
            elif streams_separated:
                baseline_payload["energy_savings_eur"] = (
                    request.energy_savings_eur
                    if request.energy_savings_eur is not None
                    else 0.0
                )
                baseline_payload["faas_revenue_eur"] = 0.0
            else:
                baseline_payload["annual_revenue_eur"] = request.annual_revenue_eur
        elif streams_separated:
            baseline_label = "no_faas_energy_savings_only"
            baseline_payload["energy_savings_eur"] = (
                request.energy_savings_eur
                if request.energy_savings_eur is not None
                else 0.0
            )
            baseline_payload["faas_revenue_eur"] = 0.0
        else:
            baseline_label = "bundled_revenue_no_separate_baseline"
            baseline_payload["annual_revenue_eur"] = request.annual_revenue_eur
            hydration_notes.append(
                "Bundled annual_revenue_eur supplied without explicit baseline overrides; "
                "provide energy_savings_eur and faas_revenue_eur separately for ADR 0003 no-FaaS delta."
            )

        try:
            baseline = evaluate_project_finance(baseline_payload)
        except ValueError as exc:
            raise DistrictPlanningValidationError(
                f"Invalid baseline parameters: {exc}"
            ) from exc

        cand_val = candidate["valuation"]
        base_val = baseline["valuation"]

        cand_npv = float(cand_val["npv_eur"])
        base_npv = float(base_val["npv_eur"])
        npv_delta_eur = cand_npv - base_npv

        cand_pb: float | None = cand_val["simple_payback_years"]
        base_pb: float | None = base_val["simple_payback_years"]
        payback_delta_years: float | None = None
        payback_delta_pct: float | None = None
        o1_target_met: bool | None = None
        if cand_pb is not None and base_pb is not None:
            delta_years = float(cand_pb) - float(base_pb)
            payback_delta_years = delta_years
            if abs(float(base_pb)) > _ZERO_TOL:
                delta_pct = (delta_years / float(base_pb)) * 100.0
                payback_delta_pct = delta_pct
                o1_target_met = (
                    delta_pct <= _O1_PAYBACK_REDUCTION_TARGET_PCT + _ZERO_TOL
                )

        cand_irr: float | None = cand_val["irr"]
        base_irr: float | None = base_val["irr"]
        irr_delta: float | None = (
            float(cand_irr) - float(base_irr)
            if cand_irr is not None and base_irr is not None
            else None
        )

        baseline_delta = ProjectFinanceBaselineDelta(
            baseline_label=baseline_label,
            baseline_npv_eur=base_npv,
            baseline_simple_payback_years=base_pb,
            baseline_discounted_payback_years=base_val["discounted_payback_years"],
            baseline_irr=base_irr,
            npv_delta_eur=npv_delta_eur,
            payback_delta_years=payback_delta_years,
            payback_delta_pct=payback_delta_pct,
            o1_payback_target_met=o1_target_met,
            irr_delta=irr_delta,
        )

        revenue_streams = ProjectFinanceRevenueStreams(
            energy_savings_eur=candidate["inputs"]["energy_savings_eur"],
            faas_revenue_eur=candidate["inputs"]["faas_revenue_eur"],
            annual_revenue_eur=float(candidate["inputs"]["annual_revenue_eur"]),
            streams_separated=streams_separated,
        )

        return ProjectFinanceStudyResponse(
            data_source=data_source,
            environment_id=request.environment_id,
            environment_context=env_context,
            hydration_notes=hydration_notes,
            revenue_streams=revenue_streams,
            baseline_delta=baseline_delta,
            inputs=candidate["inputs"],
            cashflows_eur=candidate["cashflows_eur"],
            operating_cashflows_eur=candidate["operating_cashflows_eur"],
            annual_revenues_eur=candidate["annual_revenues_eur"],
            annual_opex_series_eur=candidate["annual_opex_series_eur"],
            valuation=candidate["valuation"],
            debt=candidate["debt"],
            lcoe_and_sensitivity=candidate["lcoe_and_sensitivity"],
            reconciliation=candidate["reconciliation"],
        )

    async def evaluate_microgrid_resilience_study(
        self,
        db: AsyncSession,
        *,
        user_id: int,
        request: MicrogridResilienceStudyRequest,
    ) -> MicrogridResilienceStudyResponse:
        """Evaluate islanding survivability, optional sweep, and N-0/N-1 reserve with DB hydration."""
        env_context: EnvironmentContextSummary | None = None
        hydration_notes: list[str] = []
        hydrated_bess: dict[str, Any] | None = None
        hydrated_generator: dict[str, Any] | None = None
        hydrated_reserve: dict[str, Any] | None = None

        if request.environment_id is not None:
            bundle = await _load_owned_environment_bundle(
                db,
                environment_id=request.environment_id,
                user_id=user_id,
            )
            env_context = bundle.summary
            data_source: DataSourceKind = "database_environment_with_user_inputs"

            battery_assets = [
                a for a in bundle.assets if a.asset_type == AssetType.BATTERY
            ]
            chp_assets = [a for a in bundle.assets if a.asset_type == AssetType.CHP]
            resilience_assets = [
                a
                for a in bundle.assets
                if a.asset_type
                in (AssetType.BATTERY, AssetType.SOLAR_PV, AssetType.CHP)
            ]

            if request.bess is None and request.outage.bess is None and battery_assets:
                total_kwh = math.fsum(
                    max(0.0, float(a.storage_kwh or 0.0)) for a in battery_assets
                )
                total_kw = math.fsum(
                    max(0.0, float(a.capacity_kw)) for a in battery_assets
                )
                valid_effs = [
                    float(a.efficiency)
                    for a in battery_assets
                    if a.efficiency is not None and 0.0 < float(a.efficiency) <= 1.0
                ]
                eff = (
                    math.fsum(valid_effs) / float(len(valid_effs))
                    if valid_effs
                    else 0.95
                )
                if total_kwh > 0.0:
                    hydrated_bess = {
                        "capacity_kwh": total_kwh,
                        "initial_soc": 0.5,
                        "min_soc": 0.1,
                        "max_soc": 0.95,
                        "max_charge_kw": total_kw if total_kw > 0.0 else total_kwh,
                        "max_discharge_kw": total_kw if total_kw > 0.0 else total_kwh,
                        "charge_efficiency": eff,
                        "discharge_efficiency": eff,
                    }
                    bess_ids = [a.id for a in battery_assets]
                    hydration_notes.append(
                        f"Hydrated BESS ({total_kwh:.1f} kWh / {total_kw:.1f} kW) from DB asset IDs {bess_ids}."
                    )

            if (
                request.generator is None
                and request.outage.generator is None
                and chp_assets
            ):
                total_chp_kw = math.fsum(
                    max(0.0, float(a.capacity_kw)) for a in chp_assets
                )
                if total_chp_kw > 0.0:
                    hydrated_generator = {
                        "rated_kw": total_chp_kw,
                        "min_load_kw": 0.0,
                    }
                    chp_ids = [a.id for a in chp_assets]
                    hydration_notes.append(
                        f"Hydrated backup CHP ({total_chp_kw:.1f} kW) from DB asset IDs {chp_ids}."
                    )

            if request.reserve is None:
                reserve_assets_payload: list[dict[str, Any]] = []
                hydrated_ids: list[int] = []
                for asset in resilience_assets:
                    if asset.asset_type == AssetType.BATTERY:
                        kind = "bess"
                        grid_forming = True
                    elif asset.asset_type == AssetType.CHP:
                        kind = "chp"
                        grid_forming = True
                    else:
                        kind = "pv"
                        grid_forming = False
                    reserve_assets_payload.append(
                        {
                            "asset_id": f"asset-{asset.id}-{_slugify(asset.name)}",
                            "kind": kind,
                            "available_kw": max(0.0, float(asset.capacity_kw)),
                            "grid_forming": grid_forming,
                        }
                    )
                    hydrated_ids.append(asset.id)
                peak_critical_kw = max(request.outage.critical_load_kw)
                hydrated_reserve = {
                    "assets": reserve_assets_payload,
                    "critical_load_kw": peak_critical_kw,
                    "pv_cloud_ramp_drop_kw": 0.0,
                    "min_spinning_reserve_pct": 10.0,
                    "min_grid_forming_units": 1,
                }
                if hydrated_ids:
                    hydration_notes.append(
                        f"Hydrated N-0/N-1 reserve asset fleet (IDs {hydrated_ids}) from environment #{bundle.environment.id}."
                    )
                else:
                    hydration_notes.append(
                        f"Environment #{bundle.environment.id} has no BATTERY/SOLAR_PV/CHP assets; N-0/N-1 evaluated with empty fleet."
                    )
        else:
            data_source = _resolve_non_db_data_source(request.is_sample_preset)
            if request.reserve is None:
                raise DistrictPlanningValidationError(
                    "reserve is required when environment_id is not provided"
                )
            if request.is_sample_preset:
                hydration_notes.append(
                    "Evaluated using an explicitly labelled sample microgrid resilience preset."
                )

        outage_payload = request.outage.model_dump(exclude_none=True)
        reserve_payload = (
            request.reserve.model_dump(exclude_none=True)
            if request.reserve is not None
            else hydrated_reserve
        )
        assert reserve_payload is not None

        top_bess = (
            request.bess.model_dump(exclude_none=True)
            if request.bess is not None
            else hydrated_bess
        )
        top_generator = (
            request.generator.model_dump(exclude_none=True)
            if request.generator is not None
            else hydrated_generator
        )

        engine_payload: dict[str, Any] = {
            "outage": outage_payload,
            "reserve": reserve_payload,
            "voll_eur_per_kwh": request.voll_eur_per_kwh,
            "dt_hours": request.dt_hours,
            "min_sweep_survival_pct": request.min_sweep_survival_pct,
            "min_partial_served_pct": request.min_partial_served_pct,
        }
        if top_bess is not None:
            engine_payload["bess"] = top_bess
        if top_generator is not None:
            engine_payload["generator"] = top_generator
        if request.sweep is not None:
            engine_payload["sweep"] = request.sweep.model_dump(exclude_none=True)

        try:
            result = evaluate_microgrid_resilience(engine_payload)
        except ValueError as exc:
            raise DistrictPlanningValidationError(str(exc)) from exc

        effective_dt_hours = (
            request.outage.dt_hours
            if request.outage.dt_hours is not None
            else request.dt_hours
        )
        effective_voll = (
            request.outage.voll_eur_per_kwh
            if request.outage.voll_eur_per_kwh is not None
            else request.voll_eur_per_kwh
        )

        # No-backup grid-only outage baseline (zero PV, no BESS, no backup generator)
        baseline_outage = simulate_islanding_outage(
            {
                "critical_load_kw": request.outage.critical_load_kw,
                "pv_available_kw": [0.0] * len(request.outage.critical_load_kw),
                "dt_hours": effective_dt_hours,
                "bess": None,
                "generator": None,
                "voll_eur_per_kwh": effective_voll,
                "include_timeseries": False,
            }
        )

        outage_res = result["outage"]
        baseline_delta = MicrogridResilienceBaselineDelta(
            baseline_label="no_backup_grid_only",
            baseline_hours_survived=float(baseline_outage["hours_survived"]),
            baseline_critical_load_served_pct=float(
                baseline_outage["critical_load_served_pct"]
            ),
            baseline_unserved_energy_kwh=float(baseline_outage["unserved_energy_kwh"]),
            baseline_voll_cost_eur=float(baseline_outage["voll_cost_eur"]),
            hours_survived_delta=float(outage_res["hours_survived"])
            - float(baseline_outage["hours_survived"]),
            critical_load_served_pct_delta=float(outage_res["critical_load_served_pct"])
            - float(baseline_outage["critical_load_served_pct"]),
            unserved_energy_avoided_kwh=float(baseline_outage["unserved_energy_kwh"])
            - float(outage_res["unserved_energy_kwh"]),
            voll_avoided_eur=float(baseline_outage["voll_cost_eur"])
            - float(outage_res["voll_cost_eur"]),
        )

        effective_outage_bess = (
            request.outage.bess.model_dump(exclude_none=True)
            if request.outage.bess is not None
            else top_bess
        )
        effective_outage_gen = (
            request.outage.generator.model_dump(exclude_none=True)
            if request.outage.generator is not None
            else top_generator
        )
        pv_series = (
            request.outage.pv_available_kw
            if request.outage.pv_available_kw is not None
            else [0.0] * len(request.outage.critical_load_kw)
        )
        dispatch_trace = (
            _build_outage_dispatch_trace(
                critical_load_kw=request.outage.critical_load_kw,
                pv_available_kw=pv_series,
                dt_hours=effective_dt_hours,
                bess=effective_outage_bess,
                generator=effective_outage_gen,
                soc_trace=outage_res.get("soc_trace"),
            )
            if request.outage.include_timeseries
            else None
        )

        return MicrogridResilienceStudyResponse(
            data_source=data_source,
            environment_id=request.environment_id,
            environment_context=env_context,
            hydration_notes=hydration_notes,
            verdict=result["verdict"],
            baseline_delta=baseline_delta,
            dispatch_trace=dispatch_trace,
            outage=outage_res,
            sweep=result["sweep"],
            reserve=result["reserve"],
            audit=result["audit"],
        )

    async def evaluate_lec_energy_sharing_study(
        self,
        db: AsyncSession,
        *,
        user_id: int,
        request: LecEnergySharingStudyRequest,
    ) -> LecEnergySharingStudyResponse:
        """Evaluate EU RED II/III LEC allocation, bill settlement, and Shapley fairness."""
        env_context: EnvironmentContextSummary | None = None
        hydration_notes: list[str] = []
        members_payload: list[dict[str, Any]]

        if request.environment_id is not None:
            bundle = await _load_owned_environment_bundle(
                db,
                environment_id=request.environment_id,
                user_id=user_id,
            )
            env_context = bundle.summary

            if request.members is not None:
                members_payload = [
                    m.model_dump(exclude_none=True) for m in request.members
                ]
                data_source: DataSourceKind = "database_environment_with_user_inputs"
                hydration_notes.append(
                    f"Attached database environment #{bundle.environment.id} ({bundle.environment.name}); "
                    f"using {len(members_payload)} caller-supplied member profiles."
                )
            else:
                building_ids = [b.id for b in bundle.buildings]
                if not building_ids:
                    raise DistrictPlanningValidationError(
                        f"Environment {request.environment_id} has fewer than 2 buildings "
                        "with uploaded demand time series; supply explicit member profiles "
                        "or upload building demand profiles first."
                    )

                ts_result = await db.execute(
                    select(BuildingTimeSeries)
                    .where(BuildingTimeSeries.building_id.in_(building_ids))
                    .order_by(
                        BuildingTimeSeries.building_id,
                        BuildingTimeSeries.year.desc(),
                        BuildingTimeSeries.id.desc(),
                    )
                )
                latest_ts: dict[tuple[int, ProfileKind], BuildingTimeSeries] = {}
                for ts_row in ts_result.scalars().all():
                    key = (ts_row.building_id, ts_row.kind)
                    if key not in latest_ts:
                        latest_ts[key] = ts_row

                hydrated_entries: list[tuple[Building, list[float], list[float]]] = []
                for building in bundle.buildings:
                    demand_ts = latest_ts.get((building.id, ProfileKind.DEMAND))
                    if demand_ts is None or not demand_ts.values:
                        continue
                    demand_scale = (
                        float(demand_ts.cadence_minutes) / 60.0
                        if demand_ts.unit.strip().lower() == "kw"
                        else 1.0
                    )
                    demand_kwh = [
                        max(0.0, float(v) * demand_scale) for v in demand_ts.values
                    ]

                    pv_ts = latest_ts.get((building.id, ProfileKind.PV))
                    if pv_ts is not None and pv_ts.values:
                        pv_scale = (
                            float(pv_ts.cadence_minutes) / 60.0
                            if pv_ts.unit.strip().lower() == "kw"
                            else 1.0
                        )
                        gen_kwh = [max(0.0, float(v) * pv_scale) for v in pv_ts.values]
                    else:
                        gen_kwh = [0.0] * len(demand_kwh)

                    hydrated_entries.append((building, demand_kwh, gen_kwh))

                if len(hydrated_entries) < 2:
                    raise DistrictPlanningValidationError(
                        f"Environment {request.environment_id} has fewer than 2 buildings "
                        "with uploaded demand time series; supply explicit member profiles "
                        "or upload building demand profiles first."
                    )

                common_horizon = min(
                    min(len(dem), len(gen)) for _, dem, gen in hydrated_entries
                )
                if common_horizon < 1:
                    raise DistrictPlanningValidationError(
                        "Hydrated building time series contain zero overlapping timesteps."
                    )

                n_hydrated = len(hydrated_entries)
                equal_share = 1.0 / float(n_hydrated)
                members_payload = []
                for idx, (building, dem, gen) in enumerate(hydrated_entries):
                    entry: dict[str, Any] = {
                        "member_id": f"bldg-{building.id}-{_slugify(building.name)}",
                        "demand_kwh": dem[:common_horizon],
                        "generation_kwh": gen[:common_horizon],
                        "priority_tier": idx + 1,
                    }
                    if request.key_type == "static":
                        entry["static_share"] = equal_share
                    members_payload.append(entry)

                data_source = "database_environment"
                hydrated_bldg_ids = [b.id for b, _, _ in hydrated_entries]
                hydration_notes.append(
                    f"Hydrated {n_hydrated} LEC members (building IDs {hydrated_bldg_ids}) "
                    f"over {common_horizon} timesteps from database BuildingTimeSeries."
                )
                if request.key_type == "static":
                    hydration_notes.append(
                        f"Assigned equal static shares ({equal_share:.4f} each) across {n_hydrated} hydrated buildings."
                    )
        else:
            if request.members is None:
                raise DistrictPlanningValidationError(
                    "Either members or environment_id must be provided"
                )
            members_payload = [m.model_dump(exclude_none=True) for m in request.members]
            data_source = _resolve_non_db_data_source(request.is_sample_preset)
            if request.is_sample_preset:
                hydration_notes.append(
                    "Evaluated using an explicitly labelled sample EU RED II/III LEC sharing preset."
                )

        engine_payload: dict[str, Any] = {
            "members": members_payload,
            "key_type": request.key_type,
            "retail_import_eur_per_kwh": request.retail_import_eur_per_kwh,
            "feed_in_eur_per_kwh": request.feed_in_eur_per_kwh,
            "local_grid_fee_discount_eur_per_kwh": request.local_grid_fee_discount_eur_per_kwh,
            "include_shapley": request.include_shapley,
            "shapley_seed": request.shapley_seed,
            "shapley_samples": request.shapley_samples,
        }
        if request.community_generation_kwh is not None:
            engine_payload["community_generation_kwh"] = (
                request.community_generation_kwh
            )
        if request.community_sharing_eur_per_kwh is not None:
            engine_payload["community_sharing_eur_per_kwh"] = (
                request.community_sharing_eur_per_kwh
            )

        try:
            result = evaluate_energy_sharing(engine_payload)
        except ValueError as exc:
            raise DistrictPlanningValidationError(str(exc)) from exc

        settlement = result["settlement"]
        community_alloc = result["allocation"]["community"]

        standalone_bill = float(settlement["total_standalone_bill_eur"])
        community_bill = float(settlement["total_community_bill_eur"])
        savings_eur = float(settlement["total_community_savings_eur"])
        savings_pct: float | None = (
            (savings_eur / standalone_bill) * 100.0
            if abs(standalone_bill) > _ZERO_TOL
            else None
        )
        allocated_kwh = float(community_alloc["total_allocated_kwh_sum"])

        baseline_delta = LecEnergySharingBaselineDelta(
            baseline_label="standalone_individual_billing",
            standalone_total_bill_eur=standalone_bill,
            community_total_bill_eur=community_bill,
            community_savings_eur=savings_eur,
            community_savings_pct=savings_pct,
            grid_import_reduction_kwh=allocated_kwh,
            self_consumption_gain_kwh=allocated_kwh,
            individually_rational=bool(settlement["individually_rational"]),
        )

        return LecEnergySharingStudyResponse(
            data_source=data_source,
            environment_id=request.environment_id,
            environment_context=env_context,
            hydration_notes=hydration_notes,
            key_type=result["key_type"],
            horizon_steps=int(result["horizon_steps"]),
            baseline_delta=baseline_delta,
            allocation=result["allocation"],
            settlement=settlement,
            shapley=result["shapley"],
            fairness=result["fairness"],
            shapley_comparison=result["shapley_comparison"],
            conservation_receipt=result["conservation_receipt"],
        )
