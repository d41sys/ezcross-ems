"""Application service for EV fleet depot smart-charging and AFIR BESS booster sizing.

Orchestrates authenticated PostgreSQL environment hydration (EV chargers, BESS assets,
and LEC transformer capacity) and delegates physics/optimization strictly to the pure
calculation engines ``ev_fleet_depot`` and ``afir_ev_charging_hub``.
"""

from __future__ import annotations

import math
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import Asset
from app.models.enums import AssetType
from app.models.environment import Environment
from app.models.lec import LEC
from app.schemas.ev_depot import (
    AfirBessDispatchSummary,
    AfirBessSizingSummary,
    AfirBoosterBaselineDelta,
    AfirBoosterSizingRequest,
    AfirBoosterSizingResponse,
    AfirComplianceReport,
    EvDepotComparisonDelta,
    EvDepotHydrationContext,
    EvDepotSimulationRequest,
    EvDepotSimulationResponse,
    EvDepotStrategyResult,
)
from app.services.calculations.afir_ev_charging_hub import analyze_afir_ev_charging_hub
from app.services.calculations.ev_fleet_depot import evaluate_ev_fleet_depot


class EvDepotServiceError(Exception):
    """Base error raised by ``ev_depot_service``."""

    def __init__(self, detail: str, status_code: int = 400) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


class EvDepotNotFoundError(EvDepotServiceError):
    """Raised when a requested environment does not exist or is not owned by the user."""

    def __init__(self, detail: str = "Environment not found") -> None:
        super().__init__(detail=detail, status_code=404)


class EvDepotValidationError(EvDepotServiceError):
    """Raised when hydrated or supplied inputs violate physics or domain bounds."""

    def __init__(self, detail: str) -> None:
        super().__init__(detail=detail, status_code=422)


async def _load_environment_hydration(
    db: AsyncSession,
    *,
    environment_id: int | None,
    user_id: int,
) -> tuple[EvDepotHydrationContext, list[float]]:
    """Fetch owned Environment EV chargers, BESS assets, and LEC transformer capacity.

    Returns ``(hydration_context, ev_charger_powers_kw)``.
    Raises ``EvDepotNotFoundError`` (404) if ``environment_id`` is missing or owned
    by another user.
    """
    if environment_id is None:
        return (
            EvDepotHydrationContext(
                data_source="user_input",
                hydration_notes=[
                    "No environment selected; using user-supplied inputs."
                ],
            ),
            [],
        )

    env_result = await db.execute(
        select(Environment).where(
            Environment.id == environment_id,
            Environment.user_id == user_id,
        )
    )
    environment = env_result.scalar_one_or_none()
    if environment is None:
        raise EvDepotNotFoundError(f"Environment {environment_id} not found")

    assets_result = await db.execute(
        select(Asset).where(
            Asset.environment_id == environment.id,
            Asset.asset_type.in_((AssetType.EV_CHARGER, AssetType.BATTERY)),
        )
    )
    assets = list(assets_result.scalars().all())

    ev_charger_powers: list[float] = []
    battery_count = 0
    battery_capacity_terms: list[float] = []
    battery_power_terms: list[float] = []

    for asset in assets:
        if asset.asset_type == AssetType.EV_CHARGER:
            if asset.capacity_kw > 0.0:
                ev_charger_powers.append(float(asset.capacity_kw))
        elif asset.asset_type == AssetType.BATTERY:
            battery_count += 1
            if asset.storage_kwh is not None and asset.storage_kwh > 0.0:
                battery_capacity_terms.append(float(asset.storage_kwh))
            if asset.capacity_kw > 0.0:
                battery_power_terms.append(float(asset.capacity_kw))

    lecs_result = await db.execute(
        select(LEC).where(LEC.environment_id == environment.id)
    )
    lecs = list(lecs_result.scalars().all())
    lec_cap_terms = [
        float(lec.transformer_capacity_kw)
        for lec in lecs
        if lec.transformer_capacity_kw > 0.0
    ]
    lec_transformer_capacity_kw = math.fsum(lec_cap_terms) if lec_cap_terms else None

    ctx = EvDepotHydrationContext(
        data_source="mixed",
        environment_id=environment.id,
        environment_name=environment.name,
        ev_charger_count=len(ev_charger_powers),
        ev_charger_total_kw=math.fsum(ev_charger_powers),
        battery_count=battery_count,
        battery_capacity_kwh=math.fsum(battery_capacity_terms),
        battery_power_kw=math.fsum(battery_power_terms),
        lec_transformer_capacity_kw=lec_transformer_capacity_kw,
        hydration_notes=[],
    )
    return ctx, ev_charger_powers


def _expand_scalar_or_list(
    value: float | list[float],
    horizon_steps: int,
    name: str,
) -> list[float]:
    if isinstance(value, list):
        if len(value) != horizon_steps:
            raise EvDepotValidationError(
                f"{name} length ({len(value)}) must match horizon_steps ({horizon_steps})"
            )
        return [float(v) for v in value]
    return [float(value)] * horizon_steps


def _infer_depot_horizon(request: EvDepotSimulationRequest) -> int:
    if request.horizon_steps is not None:
        return request.horizon_steps
    for candidate in (
        request.p_site_max_kw,
        request.base_load_kw,
        request.price_eur_per_kwh,
        request.export_price_eur_per_kwh,
    ):
        if isinstance(candidate, list) and len(candidate) > 0:
            return len(candidate)
    return max(session.departure_step for session in request.sessions)


async def simulate_ev_depot(
    db: AsyncSession,
    request: EvDepotSimulationRequest,
    *,
    user_id: int,
) -> EvDepotSimulationResponse:
    """Hydrate optional environment defaults and run V1G/V2G depot simulation."""
    hydration, ev_charger_powers = await _load_environment_hydration(
        db,
        environment_id=request.environment_id,
        user_id=user_id,
    )
    notes = list(hydration.hydration_notes)
    hydrated_any_param = False

    # Resolve site transformer cap
    p_site_max_kw: float | list[float]
    if request.p_site_max_kw is not None:
        p_site_max_kw = request.p_site_max_kw
    elif hydration.lec_transformer_capacity_kw is not None:
        p_site_max_kw = hydration.lec_transformer_capacity_kw
        hydrated_any_param = True
        notes.append(
            f"Hydrated p_site_max_kw={hydration.lec_transformer_capacity_kw:.1f} kW "
            f"from environment '{hydration.environment_name}' LEC transformer capacity."
        )
    else:
        raise EvDepotValidationError(
            "p_site_max_kw was omitted and the selected environment has no LEC "
            "transformer capacity configured."
        )

    horizon_steps = _infer_depot_horizon(request)

    # Resolve sessions & optional charger rated-power hydration
    default_charger_kw: float | None = (
        math.fsum(ev_charger_powers) / len(ev_charger_powers)
        if ev_charger_powers
        else None
    )
    session_payloads: list[dict[str, Any]] = []
    hydrated_sessions_count = 0
    for idx, session in enumerate(request.sessions):
        if session.departure_step > horizon_steps:
            raise EvDepotValidationError(
                f"Session '{session.session_id}' departure_step ({session.departure_step}) "
                f"exceeds horizon_steps ({horizon_steps})."
            )
        if session.p_charge_max_kw is not None:
            p_charge_max_kw = session.p_charge_max_kw
        elif ev_charger_powers:
            p_charge_max_kw = ev_charger_powers[idx % len(ev_charger_powers)]
            hydrated_sessions_count += 1
            hydrated_any_param = True
        else:
            raise EvDepotValidationError(
                f"Session '{session.session_id}' is missing p_charge_max_kw and the "
                "selected environment has no EV_CHARGER assets configured."
            )

        session_dict: dict[str, Any] = {
            "session_id": session.session_id.strip(),
            "battery_capacity_kwh": session.battery_capacity_kwh,
            "arrival_soc": session.arrival_soc,
            "target_soc": session.target_soc,
            "min_soc": session.min_soc,
            "p_charge_max_kw": p_charge_max_kw,
            "p_v2g_max_kw": session.p_v2g_max_kw,
            "eta_charge": session.eta_charge,
            "eta_discharge": session.eta_discharge,
            "cc_cv_knee_soc": session.cc_cv_knee_soc,
            "cv_end_power_fraction": session.cv_end_power_fraction,
            "arrival_step": session.arrival_step,
            "departure_step": session.departure_step,
        }
        if session.vehicle_id is not None:
            session_dict["vehicle_id"] = session.vehicle_id.strip()
        if session.v2g_min_soc is not None:
            session_dict["v2g_min_soc"] = session.v2g_min_soc
        session_payloads.append(session_dict)

    if hydrated_sessions_count > 0 and default_charger_kw is not None:
        notes.append(
            f"Hydrated p_charge_max_kw for {hydrated_sessions_count} session(s) from "
            f"{hydration.ev_charger_count} DB EV_CHARGER asset(s) "
            f"(avg {default_charger_kw:.1f} kW, total {hydration.ev_charger_total_kw:.1f} kW)."
        )
    elif request.environment_id is not None and not hydrated_any_param:
        notes.append(
            f"Attached context from environment '{hydration.environment_name}' "
            f"({hydration.ev_charger_count} EV charger(s), {hydration.battery_count} BESS); "
            "explicit request parameters took precedence."
        )

    hydration_final = hydration.model_copy(
        update={
            "data_source": (
                "user_input"
                if request.environment_id is None
                else (
                    "environment_db"
                    if hydrated_any_param and request.p_site_max_kw is None
                    else "mixed"
                )
            ),
            "hydration_notes": notes,
        }
    )

    p_site_series = _expand_scalar_or_list(
        p_site_max_kw, horizon_steps, "p_site_max_kw"
    )
    base_load_series = _expand_scalar_or_list(
        request.base_load_kw, horizon_steps, "base_load_kw"
    )
    price_series = _expand_scalar_or_list(
        request.price_eur_per_kwh, horizon_steps, "price_eur_per_kwh"
    )

    calc_params: dict[str, Any] = {
        "horizon_steps": horizon_steps,
        "timestep_hours": request.timestep_hours,
        "strategy": request.strategy,
        "p_site_max_kw": p_site_series,
        "base_load_kw": base_load_series,
        "price_eur_per_kwh": price_series,
        "v2g_degradation_cost_eur_per_kwh": request.v2g_degradation_cost_eur_per_kwh,
        "sessions": session_payloads,
    }
    if request.v2g_enabled is not None:
        calc_params["v2g_enabled"] = request.v2g_enabled
    if request.export_price_eur_per_kwh is not None:
        calc_params["export_price_eur_per_kwh"] = _expand_scalar_or_list(
            request.export_price_eur_per_kwh,
            horizon_steps,
            "export_price_eur_per_kwh",
        )
    if request.peak_shaving_target_kw is not None:
        calc_params["peak_shaving_target_kw"] = request.peak_shaving_target_kw

    try:
        raw = evaluate_ev_fleet_depot(calc_params)
    except ValueError as exc:
        raise EvDepotValidationError(str(exc)) from exc

    return EvDepotSimulationResponse(
        hydration=hydration_final,
        baseline_strategy="uncontrolled",
        smart_strategy=raw["smart_strategy"],
        horizon_steps=int(raw["horizon_steps"]),
        timestep_hours=float(raw["timestep_hours"]),
        p_site_max_kw=p_site_series,
        base_load_kw=base_load_series,
        price_eur_per_kwh=price_series,
        baseline=EvDepotStrategyResult.model_validate(raw["baseline"]),
        smart=EvDepotStrategyResult.model_validate(raw["smart"]),
        comparison=EvDepotComparisonDelta.model_validate(raw["comparison"]),
        energy_reconciled=bool(raw["energy_reconciled"]),
        site_cap_respected=bool(raw["site_cap_respected"]),
    )


def _infer_afir_horizon(request: AfirBoosterSizingRequest) -> int:
    if request.charging_demand_kw is not None:
        return len(request.charging_demand_kw)
    if request.horizon_steps is not None:
        return request.horizon_steps
    if isinstance(request.spot_price_eur_per_kwh, list):
        return len(request.spot_price_eur_per_kwh)
    if request.grid_import_cap_profile_kw is not None:
        return len(request.grid_import_cap_profile_kw)
    if request.sessions:
        return max(s.departure_step for s in request.sessions)
    raise EvDepotValidationError(
        "horizon_steps is required when using dispensers + sessions with scalar spot price."
    )


async def size_afir_booster(
    db: AsyncSession,
    request: AfirBoosterSizingRequest,
    *,
    user_id: int,
) -> AfirBoosterSizingResponse:
    """Hydrate optional environment assets and run AFIR hub & BESS booster sizing."""
    hydration, ev_charger_powers = await _load_environment_hydration(
        db,
        environment_id=request.environment_id,
        user_id=user_id,
    )
    notes = list(hydration.hydration_notes)
    hydrated_any_param = False

    horizon_steps = _infer_afir_horizon(request)

    # Resolve grid import cap
    grid_cap_profile: list[float]
    grid_cap_scalar: float | None = request.grid_import_cap_kw
    if request.grid_import_cap_profile_kw is not None:
        grid_cap_profile = _expand_scalar_or_list(
            request.grid_import_cap_profile_kw,
            horizon_steps,
            "grid_import_cap_profile_kw",
        )
    elif grid_cap_scalar is not None:
        grid_cap_profile = [float(grid_cap_scalar)] * horizon_steps
    elif hydration.lec_transformer_capacity_kw is not None:
        grid_cap_scalar = hydration.lec_transformer_capacity_kw
        grid_cap_profile = [grid_cap_scalar] * horizon_steps
        hydrated_any_param = True
        notes.append(
            f"Hydrated grid_import_cap_kw={grid_cap_scalar:.1f} kW from "
            f"environment '{hydration.environment_name}' LEC transformer capacity."
        )
    else:
        raise EvDepotValidationError(
            "grid_import_cap_kw was omitted and the selected environment has no LEC "
            "transformer capacity configured."
        )

    spot_price_series = _expand_scalar_or_list(
        request.spot_price_eur_per_kwh, horizon_steps, "spot_price_eur_per_kwh"
    )

    calc_params: dict[str, Any] = {
        "dt_hours": request.dt_hours,
        "power_sharing_mode": request.power_sharing_mode,
        "spot_price_eur_per_kwh": spot_price_series,
        "grid_export_cap_kw": request.grid_export_cap_kw,
        "peak_demand_charge_eur_per_kw": request.peak_demand_charge_eur_per_kw,
        "voll_eur_per_kwh": request.voll_eur_per_kwh,
        "curtailment_cost_eur_per_kwh": request.curtailment_cost_eur_per_kwh,
        "auto_size_bess": request.auto_size_bess,
        "max_bess_capacity_kwh": request.max_bess_capacity_kwh,
        "charge_to_discharge_power_ratio": request.charge_to_discharge_power_ratio,
        "soc_min_fraction": request.soc_min_fraction,
        "soc_max_fraction": request.soc_max_fraction,
        "charge_efficiency": request.charge_efficiency,
        "discharge_efficiency": request.discharge_efficiency,
        "degradation_cost_eur_per_kwh": request.degradation_cost_eur_per_kwh,
        "bess_capex_eur_per_kwh": request.bess_capex_eur_per_kwh,
        "bess_power_capex_eur_per_kw": request.bess_power_capex_eur_per_kw,
        "bess_fixed_opex_eur_per_kw_year": request.bess_fixed_opex_eur_per_kw_year,
        "project_lifetime_years": request.project_lifetime_years,
        "discount_rate": request.discount_rate,
        "corridor_tier": request.corridor_tier,
        "milestone_year": request.milestone_year,
        "require_mcs": request.require_mcs,
        "include_timeseries": request.include_timeseries,
    }

    if request.grid_import_cap_profile_kw is not None:
        calc_params["grid_import_cap_profile_kw"] = grid_cap_profile
    else:
        assert grid_cap_scalar is not None
        calc_params["grid_import_cap_kw"] = grid_cap_scalar

    if request.charging_demand_kw is not None:
        calc_params["charging_demand_kw"] = list(request.charging_demand_kw)
    else:
        calc_params["horizon_steps"] = horizon_steps
        calc_params["dispensers"] = [
            d.model_dump(exclude_none=True) for d in (request.dispensers or [])
        ]
        calc_params["sessions"] = [
            s.model_dump(exclude_none=True) for s in (request.sessions or [])
        ]

    if request.export_price_eur_per_kwh is not None:
        calc_params["export_price_eur_per_kwh"] = _expand_scalar_or_list(
            request.export_price_eur_per_kwh,
            horizon_steps,
            "export_price_eur_per_kwh",
        )
    if request.pv_generation_kw is not None:
        calc_params["pv_generation_kw"] = _expand_scalar_or_list(
            request.pv_generation_kw, horizon_steps, "pv_generation_kw"
        )

    # Optional fixed-BESS hydration when auto_size_bess is False
    bess_cap_kwh = request.bess_capacity_kwh
    bess_power_kw = request.bess_power_kw
    if not request.auto_size_bess:
        if bess_cap_kwh is None and hydration.battery_capacity_kwh > 0.0:
            bess_cap_kwh = hydration.battery_capacity_kwh
            hydrated_any_param = True
            notes.append(
                f"Hydrated bess_capacity_kwh={bess_cap_kwh:.1f} kWh from "
                f"{hydration.battery_count} DB BATTERY asset(s)."
            )
        if bess_power_kw is None and hydration.battery_power_kw > 0.0:
            bess_power_kw = hydration.battery_power_kw
            hydrated_any_param = True
            notes.append(
                f"Hydrated bess_power_kw={bess_power_kw:.1f} kW from "
                f"{hydration.battery_count} DB BATTERY asset(s)."
            )

    if bess_cap_kwh is not None:
        calc_params["bess_capacity_kwh"] = bess_cap_kwh
    if bess_power_kw is not None:
        calc_params["bess_power_kw"] = bess_power_kw
    if request.bess_charge_power_kw is not None:
        calc_params["bess_charge_power_kw"] = request.bess_charge_power_kw
    if request.bess_discharge_power_kw is not None:
        calc_params["bess_discharge_power_kw"] = request.bess_discharge_power_kw

    for opt_key in (
        "min_c_rate",
        "max_c_rate",
        "initial_soc_fraction",
        "terminal_soc_min_fraction",
        "terminal_soc_max_fraction",
        "grid_upgrade_capex_eur",
        "grid_upgrade_capex_eur_per_kw",
        "grid_upgrade_deferral_years",
        "annualization_factor",
        "evaluate_ldv",
        "evaluate_hdv",
        "evaluate_safe_parking",
        "min_mcs_points",
    ):
        val = getattr(request, opt_key)
        if val is not None:
            calc_params[opt_key] = val

    # AFIR charger lists: hydrate from DB EV_CHARGER assets if omitted and no dispensers passed
    has_explicit_afir_chargers = (
        request.ldv_chargers_kw is not None
        or request.hdv_chargers_kw is not None
        or request.safe_parking_chargers_kw is not None
    )
    if has_explicit_afir_chargers:
        if request.ldv_chargers_kw is not None:
            calc_params["ldv_chargers_kw"] = list(request.ldv_chargers_kw)
        if request.hdv_chargers_kw is not None:
            calc_params["hdv_chargers_kw"] = list(request.hdv_chargers_kw)
        if request.safe_parking_chargers_kw is not None:
            calc_params["safe_parking_chargers_kw"] = list(
                request.safe_parking_chargers_kw
            )
    elif request.dispensers is None and ev_charger_powers:
        calc_params["ldv_chargers_kw"] = list(ev_charger_powers)
        hydrated_any_param = True
        notes.append(
            f"Hydrated ldv_chargers_kw ({len(ev_charger_powers)} point(s), "
            f"total {hydration.ev_charger_total_kw:.1f} kW) from DB EV_CHARGER asset(s)."
        )

    if request.environment_id is not None and not hydrated_any_param:
        notes.append(
            f"Attached context from environment '{hydration.environment_name}' "
            f"({hydration.ev_charger_count} EV charger(s), {hydration.battery_count} BESS); "
            "explicit request parameters took precedence."
        )

    hydration_final = hydration.model_copy(
        update={
            "data_source": (
                "user_input"
                if request.environment_id is None
                else (
                    "environment_db"
                    if hydrated_any_param and request.grid_import_cap_kw is None
                    else "mixed"
                )
            ),
            "hydration_notes": notes,
        }
    )

    try:
        raw = analyze_afir_ev_charging_hub(calc_params)
    except ValueError as exc:
        raise EvDepotValidationError(str(exc)) from exc

    afir_without = AfirComplianceReport.model_validate(
        raw["afir_compliance_without_booster"]
    )
    afir_with = AfirComplianceReport.model_validate(raw["afir_compliance_with_booster"])

    raw_sizing = raw.get("bess_sizing")
    raw_dispatch = raw.get("bess_dispatch")
    sizing_model: AfirBessSizingSummary | None = None
    if raw_sizing is not None:
        sizing_payload = {
            k: v for k, v in raw_sizing.items() if k != "dispatch_verification"
        }
        sizing_model = AfirBessSizingSummary.model_validate(sizing_payload)

    dispatch_model: AfirBessDispatchSummary | None = (
        AfirBessDispatchSummary.model_validate(raw_dispatch)
        if raw_dispatch is not None
        else None
    )

    # Extract actual demand profile used by the engine
    session_sim = raw.get("session_simulation")
    if (
        isinstance(session_sim, dict)
        and isinstance(session_sim.get("unconstrained"), dict)
        and isinstance(session_sim["unconstrained"].get("timeseries"), dict)
    ):
        used_demand_kw = [
            float(v)
            for v in session_sim["unconstrained"]["timeseries"]["delivered_power_kw"]
        ]
    else:
        used_demand_kw = [float(v) for v in (request.charging_demand_kw or [])]

    # Build top-level grid-only vs BESS-booster baseline delta
    if dispatch_model is not None:
        grid_only_unserved = dispatch_model.baseline.total_unserved_kwh
        booster_unserved = dispatch_model.energy_summary.total_unserved_kwh
        grid_only_peak = dispatch_model.baseline.peak_grid_import_kw
        booster_peak = dispatch_model.energy_summary.peak_grid_import_kw
        horizon_total_savings = dispatch_model.savings.total_savings_eur
        horizon_peak_savings = dispatch_model.savings.peak_demand_savings_eur
        horizon_shortage_savings = dispatch_model.savings.shortage_savings_eur
    else:
        grid_only_unserved = (
            sizing_model.baseline_unserved_kwh if sizing_model is not None else 0.0
        )
        booster_unserved = (
            sizing_model.sized_unserved_kwh if sizing_model is not None else 0.0
        )
        grid_only_peak = max(grid_cap_profile, default=0.0)
        booster_peak = grid_only_peak
        horizon_total_savings = 0.0
        horizon_peak_savings = 0.0
        horizon_shortage_savings = 0.0

    avoided_upgrade_kw = (
        sizing_model.avoided_grid_upgrade_kw
        if sizing_model is not None
        else max(0.0, grid_only_peak - booster_peak)
    )
    if sizing_model is not None:
        econ = sizing_model.economics
        annual_op_savings = econ.annual_operational_savings_eur
        bess_capex = econ.bess_capex_eur
        avoided_grid_pv = econ.avoided_grid_upgrade_pv_eur
        total_npv = econ.total_npv_eur
        simple_payback = econ.simple_payback_years
        discounted_payback = econ.discounted_payback_years
    else:
        horizon_hours = float(horizon_steps) * request.dt_hours
        ann_factor = (
            request.annualization_factor
            if request.annualization_factor is not None
            else (8760.0 / horizon_hours if horizon_hours > 0.0 else 1.0)
        )
        annual_op_savings = horizon_total_savings * ann_factor
        eff_cap_kwh = bess_cap_kwh or 0.0
        eff_pow_kw = (
            request.bess_discharge_power_kw
            if request.bess_discharge_power_kw is not None
            else (bess_power_kw or 0.0)
        )
        bess_capex = math.fsum(
            (
                eff_cap_kwh * request.bess_capex_eur_per_kwh,
                eff_pow_kw * request.bess_power_capex_eur_per_kw,
            )
        )
        avoided_grid_pv = (
            request.grid_upgrade_capex_eur
            if request.grid_upgrade_capex_eur is not None
            else (request.grid_upgrade_capex_eur_per_kw or 0.0) * avoided_upgrade_kw
        )
        annual_net_cf = (
            annual_op_savings - eff_pow_kw * request.bess_fixed_opex_eur_per_kw_year
        )
        pv_cf = math.fsum(
            annual_net_cf / ((1.0 + request.discount_rate) ** yr)
            for yr in range(1, request.project_lifetime_years + 1)
        )
        net_init = bess_capex - avoided_grid_pv
        total_npv = pv_cf - net_init
        if net_init <= 0.0:
            simple_payback = 0.0
        elif annual_net_cf > 0.0:
            simple_payback = net_init / annual_net_cf
        else:
            simple_payback = None
        discounted_payback = None

    baseline_delta = AfirBoosterBaselineDelta(
        grid_only_unserved_kwh=grid_only_unserved,
        booster_unserved_kwh=booster_unserved,
        unserved_energy_avoided_kwh=max(0.0, grid_only_unserved - booster_unserved),
        grid_only_peak_import_kw=grid_only_peak,
        booster_peak_import_kw=booster_peak,
        peak_grid_import_avoided_kw=max(0.0, grid_only_peak - booster_peak),
        avoided_grid_upgrade_kw=avoided_upgrade_kw,
        horizon_total_savings_eur=horizon_total_savings,
        horizon_peak_demand_savings_eur=horizon_peak_savings,
        horizon_shortage_savings_eur=horizon_shortage_savings,
        annual_operational_savings_eur=annual_op_savings,
        bess_capex_eur=bess_capex,
        avoided_grid_upgrade_pv_eur=avoided_grid_pv,
        total_npv_eur=total_npv,
        simple_payback_years=simple_payback,
        discounted_payback_years=discounted_payback,
        afir_compliant_without_booster=afir_without.overall_compliant,
        afir_compliant_with_booster=afir_with.overall_compliant,
        afir_unlocked_by_booster=(
            not afir_without.overall_compliant and afir_with.overall_compliant
        ),
        milestone_year=request.milestone_year,
    )

    session_sim_out: dict[str, Any] | None = None
    if isinstance(session_sim, dict) and any(
        v is not None for v in session_sim.values()
    ):
        session_sim_out = session_sim

    return AfirBoosterSizingResponse(
        hydration=hydration_final,
        horizon_steps=horizon_steps,
        dt_hours=request.dt_hours,
        charging_demand_kw=used_demand_kw,
        grid_import_cap_kw=grid_cap_profile,
        baseline_delta=baseline_delta,
        afir_compliance_without_booster=afir_without,
        afir_compliance_with_booster=afir_with,
        bess_sizing=sizing_model,
        bess_dispatch=dispatch_model,
        session_simulation=session_sim_out,
    )
