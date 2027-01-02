"""Central simulation orchestration service.

Wires together:
  - Repository layer  (load Simulation / Strategy / Scenario / Project /
                        Buildings / Assets)
  - Forecast layer    (forecast_pv, forecast_demand_degree_day)
  - Optimisation layer (AlgorithmRegistry → solver.solve)
  - KPI layer         (compute_full_kpi_suite)
  - Persistence layer (update_simulation_results / update_simulation_status)

All external I/O is async; pure calculation helpers are synchronous.
"""

from __future__ import annotations

import copy
import importlib
import logging
import math
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.building import Building
from app.models.enums import AlgorithmType, AssetType, SimulationScope, SimulationStatus
from app.models.explanation import AIDecision
from app.repositories import asset as asset_repo
from app.repositories import building as building_repo
from app.repositories import environment as environment_repo
from app.repositories import lec as lec_repo
from app.repositories import scenario as scenario_repo
from app.repositories import simulation as simulation_repo
from app.repositories import strategy as strategy_repo
from app.repositories.run_handover import RunTakenError, take_run
from app.services.alert_rule_service import AlertRuleService
from app.services.asset_parameters import shares_as_fractions
from app.services.calculations.forecast_demand import forecast_demand_degree_day
from app.services.calculations.forecast_pv import forecast_pv
from app.services.calculations.kpi_suite import compute_full_kpi_suite
from app.services.calculations.outdoor_temperature import generate_temperature_profile
from app.services.config_service import ConfigService
from app.services.optimization.registry import registry
from app.services.optimization.schemas import (
    AssetSpec,
    AssetTypeStr,
    ProblemInputs,
    TariffSchedule,
)
from app.services.optimization.schemas import Solution as OptimizationSolution
from app.services.run_errors import RunStoppedError

if TYPE_CHECKING:
    from ezcross_engine.results import Solution as EngineSolution

logger = logging.getLogger(__name__)

# Maximum persisted error_message length (matches Simulation.error_message String(2000))
_MAX_ERROR_MESSAGE_LEN: int = 2000
_MAX_HORIZON_HOURS: int = 8760

# Explicit mapping from normalized asset-type strings to AssetTypeStr literals.
_ASSET_TYPE_LITERALS: dict[str, AssetTypeStr] = {
    "SOLAR_PV": "SOLAR_PV",
    "BATTERY": "BATTERY",
    "HEAT_PUMP": "HEAT_PUMP",
    "EV_CHARGER": "EV_CHARGER",
    "CHP": "CHP",
    "BOILER": "BOILER",
    "SOLAR_THERMAL": "SOLAR_THERMAL",
}

# Country → (latitude, longitude) coordinate defaults — mirrors forecast_pv.py
_COUNTRY_COORDS: dict[str, tuple[float, float]] = {
    "NL": (52.1, 5.3),
    "SE": (59.3, 18.1),
    "BE": (50.8, 4.4),
}

# Economic defaults used when no CAPEX/finance data is stored on the scenario
_DEFAULT_CAPEX_EUR: float = 0.0
_DEFAULT_DISCOUNT_RATE: float = 0.05
_DEFAULT_PROJECT_LIFETIME_YEARS: int = 20

# Flat tariff fallback (EUR/kWh) when no tariff service is available
_FLAT_IMPORT_EUR_KWH: float = 0.25
_FLAT_EXPORT_EUR_KWH: float = 0.08

# Engine algorithm keys that require multi-building (LEC) coordination and are
# therefore routed through the ezcross-engine District bridge (Option B) rather
# than the legacy single-environment ProblemInputs stack. Add new engine
# multi-building algorithms here — no other backend change is needed.
_MULTI_BUILDING_ALGORITHMS: frozenset[str] = frozenset(
    {"district_milp", "day_ahead_aggregator", "qmix"}
)


# ---------------------------------------------------------------------------
# Public entry-point
# ---------------------------------------------------------------------------


async def run_simulation(
    simulation_id: int, db: AsyncSession, *, task_id: str | None = None
) -> None:
    """Run a simulation end-to-end and persist results to the database.

    Raises:
        RunTakenError: If the run was given to a worker with another ``task_id``.
        ValueError: For any invalid or missing entity reference.
        Exception:  Re-raised after the FAILED status is written to the DB.
    """
    # ------------------------------------------------------------------
    # 1. Load Simulation + Strategy
    # ------------------------------------------------------------------
    sim = await simulation_repo.get_simulation(db, simulation_id)
    if sim is None:
        raise ValueError(f"Simulation {simulation_id} not found")
    if task_id is not None:
        take_run(sim, task_id)
    if sim.status == SimulationStatus.RUNNING:
        raise RunStoppedError
    if sim.status != SimulationStatus.PENDING:
        # It was handed out again after it ended.
        return

    strategy = await strategy_repo.get_strategy(db, sim.strategy_id)
    if strategy is None:
        raise ValueError(f"Strategy {sim.strategy_id} not found")

    # ------------------------------------------------------------------
    # 2. Mark RUNNING, without the results of an earlier run
    # ------------------------------------------------------------------
    sim.dispatch = None
    sim.kpis = None
    sim.forecast_data = None
    sim.solve_time_s = None
    sim.algorithm_used = None
    await simulation_repo.update_simulation_status(db, sim, SimulationStatus.RUNNING)
    await simulation_repo.update_simulation_progress(db, sim, 5)

    transformer_limit: float | None = None
    owner_user_id: int | None = None
    project_workspace_id: int | None = None
    project_environment_id: int | None = None

    try:
        # ------------------------------------------------------------------
        # 2b. Validate simulation scalar parameters up front
        # ------------------------------------------------------------------
        horizon_hours = _require_int_in_range(
            sim.horizon_hours,
            "horizon_hours",
            min_value=1,
            max_value=_MAX_HORIZON_HOURS,
        )
        pv_factor = _require_finite_float(sim.pv_factor, "pv_factor", min_value=0.0)
        bess_factor = _require_finite_float(
            sim.bess_factor, "bess_factor", min_value=0.0
        )
        grid_limit_kw: float
        if sim.power_contract_kw is None:
            grid_limit_kw = 100.0
        else:
            validated_contract = _require_finite_float(
                sim.power_contract_kw, "power_contract_kw", min_value=0.0
            )
            grid_limit_kw = validated_contract if validated_contract > 0.0 else 100.0

        # ------------------------------------------------------------------
        # 3. Load Scenario → Environment  (need country + coordinates first)
        # ------------------------------------------------------------------
        scenario = await scenario_repo.get_scenario(db, strategy.scenario_id)
        if scenario is None:
            raise ValueError(f"Scenario {strategy.scenario_id} not found")

        project = await environment_repo.get_environment(db, scenario.environment_id)
        if project is None:
            raise ValueError(f"Environment {scenario.environment_id} not found")
        if isinstance(project.user_id, int) and not isinstance(project.user_id, bool):
            owner_user_id = project.user_id
        project_workspace_id = project.workspace_id
        project_environment_id = project.id

        # Normalise country string (Country enum or plain str)
        country: str = (
            project.country.value
            if hasattr(project.country, "value")
            else str(project.country)
        )

        # Latitude for PV physics model — use project coordinates or country default
        default_lat: float = _COUNTRY_COORDS.get(country, (52.1, 5.3))[0]
        raw_latitude = project.latitude if project.latitude is not None else default_lat
        latitude: float = _require_finite_float(
            raw_latitude, "latitude", min_value=-90.0, max_value=90.0
        )

        # ------------------------------------------------------------------
        # 3b. Load calculation config (environment → workspace → global)
        # ------------------------------------------------------------------
        raw_calc_config = await ConfigService.get_calculation_config(
            db,
            environment_id=project.id,
            workspace_id=project.workspace_id,
        )
        calc_config = (
            copy.deepcopy(raw_calc_config)
            if isinstance(raw_calc_config, dict)
            else raw_calc_config
        )

        # ------------------------------------------------------------------
        # 4. Load Buildings based on strategy scope
        # ------------------------------------------------------------------
        buildings: list[Building] = []
        # NETWORK scope: map each member LEC → (transformer_kw, building_ids)
        network_lec_groups: list[dict[str, Any]] = []
        substation_limit: float | None = None

        if strategy.scope == SimulationScope.BUILDING:
            if strategy.building_id is None:
                raise ValueError(
                    f"Strategy {strategy.id} has scope=BUILDING but building_id is None"
                )
            building = await building_repo.get_building(db, strategy.building_id)
            if building is None:
                raise ValueError(f"Building {strategy.building_id} not found")
            buildings = [building]

        elif strategy.scope == SimulationScope.LEC:
            if strategy.lec_id is None:
                raise ValueError(
                    f"Strategy {strategy.id} has scope=LEC but lec_id is None"
                )
            lec = await lec_repo.get_lec(db, strategy.lec_id)
            if lec is None:
                raise ValueError(f"LEC {strategy.lec_id} not found")
            if lec.transformer_capacity_kw is not None:
                transformer_limit = _require_finite_float(
                    lec.transformer_capacity_kw,
                    "transformer_capacity_kw",
                    strictly_positive=True,
                )

            building_ids = await lec_repo.get_lec_building_ids(db, lec.id)
            fetched_buildings = await building_repo.get_buildings_by_ids(
                db, building_ids
            )
            by_id = {b.id: b for b in fetched_buildings}
            for bid in building_ids:
                b = by_id.get(bid)
                if b is not None:
                    buildings.append(b)

        else:  # SimulationScope.NETWORK — coordinate multiple LECs
            params = _copy_mapping(strategy.parameters, "strategy.parameters")
            raw_lec_ids = params.get("lec_ids")
            if (
                raw_lec_ids is None
                or not isinstance(raw_lec_ids, (list, tuple))
                or len(raw_lec_ids) == 0
            ):
                raise ValueError(
                    f"Strategy {strategy.id} has scope=NETWORK but "
                    "parameters['lec_ids'] is empty"
                )
            substation_total = 0.0
            member_lec_entries: list[tuple[Any, float, list[int]]] = []
            all_member_building_ids: list[int] = []
            for raw_lec_id in raw_lec_ids:
                member_lec_id = _coerce_positive_int(raw_lec_id, "lec_id")
                member_lec = await lec_repo.get_lec(db, member_lec_id)
                if member_lec is None:
                    raise ValueError(f"LEC {raw_lec_id} not found")
                member_transformer_kw = _require_finite_float(
                    member_lec.transformer_capacity_kw,
                    f"lec[{member_lec.id}].transformer_capacity_kw",
                    min_value=0.0,
                )
                member_building_ids = await lec_repo.get_lec_building_ids(
                    db, member_lec.id
                )
                member_lec_entries.append(
                    (member_lec, member_transformer_kw, member_building_ids)
                )
                all_member_building_ids.extend(member_building_ids)

            fetched_network_buildings = await building_repo.get_buildings_by_ids(
                db, all_member_building_ids
            )
            network_buildings_by_id = {b.id: b for b in fetched_network_buildings}
            for (
                member_lec,
                member_transformer_kw,
                member_building_ids,
            ) in member_lec_entries:
                group_buildings: list[int] = []
                for bid in member_building_ids:
                    b = network_buildings_by_id.get(bid)
                    if b is not None:
                        buildings.append(b)
                        group_buildings.append(b.id)
                substation_total += member_transformer_kw
                network_lec_groups.append(
                    {
                        "name": member_lec.name,
                        "transformer_limit_kw": member_transformer_kw,
                        "building_ids": group_buildings,
                    }
                )
            # Substation limit: explicit override or sum of transformer capacities.
            raw_substation_limit = params.get("substation_limit_kw")
            if raw_substation_limit is not None:
                substation_limit = _require_finite_float(
                    raw_substation_limit,
                    "substation_limit_kw",
                    strictly_positive=True,
                )
            elif substation_total > 0.0:
                substation_limit = substation_total

        if not buildings:
            raise ValueError("No buildings found for simulation")

        # ------------------------------------------------------------------
        # 5. Load Assets for the in-scope buildings
        # ------------------------------------------------------------------
        all_assets = await asset_repo.get_assets_by_buildings(
            db, [b.id for b in buildings], environment_id=project.id
        )

        # ------------------------------------------------------------------
        # 6. Generate shared temperature profile (8,760 h)
        # ------------------------------------------------------------------
        hourly_temps: list[float] = _validate_finite_series(
            generate_temperature_profile(country),
            "hourly_temps",
            min_length=1,
        )

        # ------------------------------------------------------------------
        # 7. PV forecast — aggregate all SOLAR_PV assets
        # ------------------------------------------------------------------
        await simulation_repo.update_simulation_progress(db, sim, 20)
        pv_assets = [a for a in all_assets if a.asset_type == AssetType.SOLAR_PV]
        total_pv_kw: float = sum(
            _require_finite_float(
                a.capacity_kw,
                f"asset[{a.id}].capacity_kw",
                min_value=0.0,
            )
            for a in pv_assets
        )

        if total_pv_kw > 0.0:
            pv_result: dict[str, Any] = forecast_pv(
                capacity_kw=total_pv_kw,
                latitude=latitude,
                country=country,
                hourly_temps=hourly_temps,
                config=calc_config,
            )
            pv_p50_full: list[float] = _validate_finite_series(
                pv_result.get("hourly_kwh_p50"),
                "pv_result.hourly_kwh_p50",
                min_length=1,
            )
        else:
            pv_p50_full = [0.0] * _MAX_HORIZON_HOURS

        # Apply scenario PV scaling factor and slice to simulation horizon
        pv_p50: list[float] = [
            _require_finite_float(v * pv_factor, "pv_p50")
            for v in pv_p50_full[:horizon_hours]
        ]
        # Pad if the annual profile is shorter than the requested horizon
        if len(pv_p50) < horizon_hours:
            pv_p50.extend([0.0] * (horizon_hours - len(pv_p50)))

        # ------------------------------------------------------------------
        # 8. Demand forecast — sum across all in-scope buildings
        # ------------------------------------------------------------------
        demand_total: list[float] = [0.0] * horizon_hours

        for bld in buildings:
            floor_area_m2 = _require_finite_float(
                bld.floor_area_m2,
                f"building[{bld.id}].floor_area_m2",
                strictly_positive=True,
            )
            bt: str = (
                bld.building_type.value
                if hasattr(bld.building_type, "value")
                else str(bld.building_type)
            )
            bld_demand: dict[str, Any] = forecast_demand_degree_day(
                building_type=bt,
                floor_area_m2=floor_area_m2,
                country=country,
                hourly_temps=hourly_temps,
            )
            elec = _validate_finite_series(
                bld_demand.get("hourly_electricity_kwh"),
                f"building[{bld.id}].hourly_electricity_kwh",
                min_length=horizon_hours,
            )
            heating = _validate_finite_series(
                bld_demand.get("hourly_heating_kwh"),
                f"building[{bld.id}].hourly_heating_kwh",
                min_length=horizon_hours,
            )
            cooling = _validate_finite_series(
                bld_demand.get("hourly_cooling_kwh"),
                f"building[{bld.id}].hourly_cooling_kwh",
                min_length=horizon_hours,
            )
            # Sum all energy vectors: baseload electricity + heating + cooling
            for i in range(horizon_hours):
                demand_total[i] = _require_finite_float(
                    demand_total[i] + elec[i] + heating[i] + cooling[i],
                    f"demand_total[{i}]",
                )

        # ------------------------------------------------------------------
        # 9. Build AssetSpec list for the optimiser
        # ------------------------------------------------------------------
        asset_config_maps = await _fetch_asset_configs(db, all_assets)
        asset_specs: list[AssetSpec] = _build_asset_specs(
            all_assets, bess_factor, asset_config_maps
        )

        # ------------------------------------------------------------------
        # 10. Build tariff schedule
        # ------------------------------------------------------------------
        tariffs: TariffSchedule = _build_tariff_schedule(country, horizon_hours)

        # ------------------------------------------------------------------
        # 11. Assemble ProblemInputs
        # ------------------------------------------------------------------
        problem = ProblemInputs(
            environment_id=project.id,
            horizon_hours=horizon_hours,
            pv_forecast_p50=list(pv_p50),
            demand_forecast=list(demand_total),
            assets=asset_specs,
            tariffs=tariffs,
            grid_limit_kw=grid_limit_kw,
        )

        # ------------------------------------------------------------------
        # 12. Resolve algorithm key and run optimiser
        # ------------------------------------------------------------------
        await simulation_repo.update_simulation_progress(db, sim, 60)
        algo_name: str = _resolve_algorithm(strategy.algorithm)
        solution: EngineSolution | OptimizationSolution

        if strategy.scope == SimulationScope.NETWORK:
            # Network scope: coordinate multiple LECs under one substation via
            # the ezcross-engine Network optimiser (NetworkMILP). Per-district
            # building inputs are built per member LEC group.
            from app.services.optimization.network_bridge import (
                run_network_optimization,
            )

            buildings_by_id = {b.id: b for b in buildings}
            district_inputs: list[dict[str, Any]] = []
            for group in network_lec_groups:
                group_building_objs: list[Building] = [
                    buildings_by_id[bid]
                    for bid in group["building_ids"]
                    if bid in buildings_by_id
                ]
                if not group_building_objs:
                    continue
                group_building_inputs = _build_district_building_inputs(
                    buildings=group_building_objs,
                    all_assets=all_assets,
                    asset_config_maps=asset_config_maps,
                    bess_factor=bess_factor,
                    pv_p50=pv_p50,
                    country=country,
                    hourly_temps=hourly_temps,
                    horizon_hours=horizon_hours,
                )
                district_inputs.append(
                    {
                        "name": group["name"],
                        "transformer_limit_kw": group["transformer_limit_kw"],
                        "building_inputs": group_building_inputs,
                    }
                )
            if not district_inputs:
                raise ValueError("No districts with buildings for NETWORK simulation")
            resolved_substation_limit = (
                substation_limit
                if substation_limit is not None
                else (
                    sim.power_contract_kw
                    if sim.power_contract_kw is not None and sim.power_contract_kw > 0.0
                    else 1000.0
                )
            )
            solution = run_network_optimization(
                name=f"sim-{simulation_id}",
                district_inputs=district_inputs,
                substation_limit_kw=resolved_substation_limit,
                horizon_hours=horizon_hours,
                import_prices=list(tariffs.import_prices),
                export_prices=list(tariffs.export_prices),
            )
        elif algo_name in _MULTI_BUILDING_ALGORITHMS:
            # Option B: route LEC-level algorithms through the ezcross-engine
            # District optimiser (multi-building coordination). Any new engine
            # algorithm becomes available here without backend changes.
            from app.services.optimization.district_bridge import (
                run_district_optimization,
            )

            building_inputs = _build_district_building_inputs(
                buildings=buildings,
                all_assets=all_assets,
                asset_config_maps=asset_config_maps,
                bess_factor=bess_factor,
                pv_p50=pv_p50,
                country=country,
                hourly_temps=hourly_temps,
                horizon_hours=horizon_hours,
            )
            solution = run_district_optimization(
                name=f"sim-{simulation_id}",
                building_inputs=building_inputs,
                grid_limit_kw=grid_limit_kw,
                transformer_limit_kw=transformer_limit,
                horizon_hours=horizon_hours,
                import_prices=list(tariffs.import_prices),
                export_prices=list(tariffs.export_prices),
                algorithm=algo_name,
            )
        else:
            # auto_discover is idempotent — safe to call on every simulation
            registry.auto_discover()
            solver = registry.get(algo_name)
            solution = solver.solve(problem)

        solve_time_s = _require_finite_float(
            solution.solve_time_s, "solve_time_s", min_value=0.0
        )

        # ------------------------------------------------------------------
        # 13. Serialise dispatch (list[HourlyDispatch] → list[dict])
        # ------------------------------------------------------------------
        dispatch_list: list[dict[str, Any]] = [
            d.model_dump() for d in solution.dispatch
        ]

        # ------------------------------------------------------------------
        # 14. Compute full KPI suite
        # ------------------------------------------------------------------
        await simulation_repo.update_simulation_progress(db, sim, 90)
        tariffs_import: list[float] = list(tariffs.import_prices[:horizon_hours])
        tariffs_export: list[float] = list(tariffs.export_prices[:horizon_hours])

        # Pull economic parameters from scenario.parameters if stored there
        scenario_params: dict[str, Any] = _copy_mapping(
            scenario.parameters, "scenario.parameters"
        )
        capex_eur: float = _require_finite_float(
            scenario_params.get("capex_eur", _DEFAULT_CAPEX_EUR),
            "capex_eur",
            min_value=0.0,
        )
        discount_rate: float = _require_finite_float(
            scenario_params.get("discount_rate", _DEFAULT_DISCOUNT_RATE),
            "discount_rate",
            min_value=0.0,
            max_value=1.0,
        )
        project_lifetime_years: int = _coerce_positive_int(
            scenario_params.get(
                "project_lifetime_years", _DEFAULT_PROJECT_LIFETIME_YEARS
            ),
            "project_lifetime_years",
        )

        kpis_dict: dict[str, Any] = compute_full_kpi_suite(
            dispatch=dispatch_list,
            pv_forecast_p50=pv_p50,
            demand_forecast=demand_total,
            tariffs_import=tariffs_import,
            tariffs_export=tariffs_export,
            capex_eur=capex_eur,
            discount_rate=discount_rate,
            project_lifetime_years=project_lifetime_years,
            country=country,
            algorithm=str(solution.algorithm),
            solve_time_s=solve_time_s,
            forecast_mape_pct=None,  # populated once ML forecast model is trained
            config=calc_config,
            transformer_capacity_kw=transformer_limit,
        )

        # ------------------------------------------------------------------
        # 15. Persist results and mark COMPLETED
        # ------------------------------------------------------------------
        # Counterfactual what-ifs re-solve this problem, so keep its inputs:
        # pv is stored before pv_factor, which counterfactuals re-apply.
        pv_unscaled = list(pv_p50_full[:horizon_hours])
        pv_unscaled.extend([0.0] * (horizon_hours - len(pv_unscaled)))
        forecast_summary: dict[str, Any] = {
            "pv_p50_kwh_total": round(sum(pv_p50), 2),
            "demand_kwh_total": round(sum(demand_total), 2),
            "horizon_hours": horizon_hours,
            "pv_assets_count": len(pv_assets),
            "buildings_count": len(buildings),
            "demand": list(demand_total),
            "pv": pv_unscaled,
            "tariffs": {
                "import_prices": tariffs_import,
                "export_prices": tariffs_export,
            },
            "assets": [spec.model_dump(mode="json") for spec in asset_specs],
        }

        await simulation_repo.update_simulation_results(
            db,
            sim,
            dispatch=dispatch_list,
            kpis=kpis_dict,
            forecast_data=forecast_summary,
            solve_time_s=solve_time_s,
            algorithm_used=str(solution.algorithm),
        )
        await simulation_repo.update_simulation_progress(db, sim, 100)
        await simulation_repo.update_simulation_status(
            db, sim, SimulationStatus.COMPLETED
        )

        # Evaluate grid_limit_breach alert rules if peak grid import exceeded limit
        try:
            raw_peak = kpis_dict.get("peak_import_kw")
            effective_limit = (
                transformer_limit if transformer_limit is not None else grid_limit_kw
            )
            if (
                owner_user_id is not None
                and raw_peak is not None
                and isinstance(raw_peak, (int, float))
                and not isinstance(raw_peak, bool)
                and math.isfinite(float(raw_peak))
                and effective_limit > 0.0
                and float(raw_peak) > effective_limit
            ):
                peak_kw = float(raw_peak)
                await AlertRuleService.evaluate_and_notify(
                    db,
                    user_id=owner_user_id,
                    rule_type="grid_limit_breach",
                    metric="peak_import_kw",
                    value=peak_kw,
                    title=f"Grid limit breach in simulation #{simulation_id}",
                    body=(
                        f"Peak grid import ({peak_kw:.1f} kW) exceeded configured "
                        f"limit ({effective_limit:.1f} kW)."
                    ),
                    workspace_id=project_workspace_id,
                    environment_id=project_environment_id,
                    metadata={
                        "simulation_id": simulation_id,
                        "peak_import_kw": peak_kw,
                        "grid_limit_kw": effective_limit,
                        "href": f"/environments/{project_environment_id}/simulations",
                    },
                )
        except (
            SQLAlchemyError,
            ValueError,
            TypeError,
            OSError,
            RuntimeError,
        ) as alert_exc:
            if isinstance(alert_exc, SQLAlchemyError) and hasattr(db, "rollback"):
                try:
                    await db.rollback()
                except SQLAlchemyError:
                    logger.exception(
                        "Simulation %d: failed to roll back session after grid-limit alert error",
                        simulation_id,
                    )
            logger.warning(
                "Simulation %d: grid-limit alert evaluation skipped: %s",
                simulation_id,
                alert_exc,
            )

        # ------------------------------------------------------------------
        # 16. EU AI Act audit trail — record every algorithm decision
        # ------------------------------------------------------------------
        try:
            audit_entry = AIDecision(
                simulation_id=simulation_id,
                user_id=project.user_id,
                algorithm=str(solution.algorithm),
                decision_type="optimization",
                input_data={
                    "horizon_hours": horizon_hours,
                    "assets_count": len(asset_specs),
                    "buildings_count": len(buildings),
                    "country": country,
                    "pv_total_kw": total_pv_kw,
                    "grid_limit_kw": grid_limit_kw,
                },
                output_decision={
                    "status": str(solution.status),
                    "total_cost_eur": kpis_dict.get("total_cost_eur"),
                    "solve_time_s": solve_time_s,
                    "self_consumption_pct": kpis_dict.get("self_consumption_pct"),
                    "self_sufficiency_pct": kpis_dict.get("self_sufficiency_pct"),
                },
                decision_timestamp=datetime.now(UTC),
            )
            db.add(audit_entry)
            await db.flush()
        except (SQLAlchemyError, ValueError, TypeError, OSError) as audit_exc:
            # Audit trail failure must not block simulation completion
            if isinstance(audit_exc, SQLAlchemyError) and hasattr(db, "rollback"):
                await db.rollback()
            logger.warning(
                "Failed to write audit trail for simulation %d: %s",
                simulation_id,
                audit_exc,
                exc_info=True,
                extra={"simulation_id": simulation_id},
            )

        logger.info(
            "Simulation %d completed in %.3fs (algo=%s, status=%s)",
            simulation_id,
            solve_time_s,
            solution.algorithm,
            solution.status,
            extra={
                "simulation_id": simulation_id,
                "algorithm": str(solution.algorithm),
                "status": str(solution.status),
            },
        )

    except RunTakenError:
        raise
    except Exception as exc:
        error_message = _format_error_message(exc)
        logger.exception(
            "Simulation %d failed: %s",
            simulation_id,
            error_message,
            extra={"simulation_id": simulation_id},
        )
        if isinstance(exc, SQLAlchemyError) and hasattr(db, "rollback"):
            try:
                await db.rollback()
            except SQLAlchemyError:
                logger.exception(
                    "Failed to roll back session after simulation %d error",
                    simulation_id,
                    extra={"simulation_id": simulation_id},
                )
        try:
            await simulation_repo.update_simulation_status(
                db, sim, SimulationStatus.FAILED, error_message=error_message
            )
        except SQLAlchemyError:
            logger.exception(
                "Failed to persist FAILED status for simulation %d",
                simulation_id,
                extra={"simulation_id": simulation_id},
            )
        if owner_user_id is not None:
            try:
                await AlertRuleService.evaluate_and_notify(
                    db,
                    user_id=owner_user_id,
                    rule_type="run_failed",
                    metric="status",
                    value=1.0,
                    title=f"Simulation #{simulation_id} failed",
                    body=error_message[:300],
                    workspace_id=project_workspace_id,
                    environment_id=project_environment_id,
                    metadata={
                        "simulation_id": simulation_id,
                        "href": (
                            f"/environments/{project_environment_id}/simulations"
                            if project_environment_id is not None
                            else "/dashboard/alerts"
                        ),
                    },
                    auto_notify_if_no_rule=True,
                )
            except (
                SQLAlchemyError,
                ValueError,
                TypeError,
                OSError,
                RuntimeError,
            ) as alert_exc:
                if isinstance(alert_exc, SQLAlchemyError) and hasattr(db, "rollback"):
                    try:
                        await db.rollback()
                    except SQLAlchemyError:
                        logger.exception(
                            "Simulation %d: failed to roll back session after failed-run alert error",
                            simulation_id,
                        )
                logger.warning(
                    "Simulation %d: failed-run alert notification skipped: %s",
                    simulation_id,
                    alert_exc,
                )
        raise


# ---------------------------------------------------------------------------
# Private validation & error helpers
# ---------------------------------------------------------------------------


def _format_error_message(exc: Exception) -> str:
    """Format an exception message bounded to the DB column length."""
    text = str(exc).strip() or type(exc).__name__
    if len(text) <= _MAX_ERROR_MESSAGE_LEN:
        return text
    return f"{text[: _MAX_ERROR_MESSAGE_LEN - 3]}..."


def _require_finite_float(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strictly_positive: bool = False,
) -> float:
    """Validate and coerce *value* into a finite float within optional bounds."""
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a finite number, got bool")
    try:
        numeric = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a finite number, got {value!r}") from exc
    if not math.isfinite(numeric):
        raise ValueError(f"{name} must be finite, got {numeric!r}")
    if strictly_positive and numeric <= 0.0:
        raise ValueError(f"{name} must be > 0, got {numeric}")
    if min_value is not None and numeric < min_value:
        raise ValueError(f"{name} must be >= {min_value}, got {numeric}")
    if max_value is not None and numeric > max_value:
        raise ValueError(f"{name} must be <= {max_value}, got {numeric}")
    return numeric


def _require_int_in_range(
    value: Any,
    name: str,
    *,
    min_value: int,
    max_value: int | None = None,
) -> int:
    """Validate an integer parameter within [min_value, max_value]."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer, got {value!r}")
    if value < min_value:
        raise ValueError(f"{name} must be >= {min_value}, got {value}")
    if max_value is not None and value > max_value:
        raise ValueError(f"{name} must be <= {max_value}, got {value}")
    return value


def _coerce_positive_int(value: Any, name: str) -> int:
    """Coerce an int or integer string (never bool) to a positive int."""
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a positive integer, got bool")
    if isinstance(value, int):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = int(value.strip())
        except ValueError as exc:
            raise ValueError(
                f"{name} must be a positive integer, got {value!r}"
            ) from exc
    else:
        raise ValueError(f"{name} must be a positive integer, got {value!r}")
    if parsed <= 0:
        raise ValueError(f"{name} must be > 0, got {parsed}")
    return parsed


def _validate_finite_series(
    values: Any,
    name: str,
    *,
    min_length: int = 0,
) -> list[float]:
    """Validate a sequence of finite numeric values and return a fresh list."""
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise ValueError(f"{name} must be a sequence of finite numbers")
    if len(values) < min_length:
        raise ValueError(
            f"{name} must have at least {min_length} values, got {len(values)}"
        )
    out: list[float] = []
    for idx, item in enumerate(values):
        out.append(_require_finite_float(item, f"{name}[{idx}]"))
    return out


def _copy_mapping(raw: Any, name: str) -> dict[str, Any]:
    """Return a defensive deep copy of an optional mapping parameter."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError(f"{name} must be a mapping, got {type(raw).__name__}")
    return copy.deepcopy(raw)


def _coerce_asset_type(raw_asset_type: Any) -> AssetTypeStr:
    """Normalise and validate an asset type into an AssetTypeStr literal."""
    raw_str = (
        raw_asset_type.value
        if hasattr(raw_asset_type, "value")
        else str(raw_asset_type)
    )
    resolved = _ASSET_TYPE_LITERALS.get(raw_str)
    if resolved is None:
        raise ValueError(f"Unsupported asset_type: {raw_str!r}")
    return resolved


# ---------------------------------------------------------------------------
# Private helpers
# ---------------------------------------------------------------------------


async def _fetch_asset_configs(
    db: AsyncSession, assets: list[Any]
) -> dict[int, dict[str, Any]]:
    """Fetch asset-scoped config overrides for each asset in the list."""
    result: dict[int, dict[str, Any]] = {}
    for asset in assets:
        params = await ConfigService.get_scope_map(db, scope="asset", scope_id=asset.id)
        if params:
            result[asset.id] = copy.deepcopy(shares_as_fractions(params))
    return result


def _config_or_attr(
    cfg: dict[str, Any],
    key: str,
    asset: Any,
    attr: str,
    default: Any = None,
) -> Any:
    """Resolve config or ORM value without treating valid falsy values as missing."""
    if key in cfg and cfg[key] is not None:
        return cfg[key]

    attr_value = getattr(asset, attr, None)
    if attr_value is not None:
        return attr_value

    return default


def _build_district_building_inputs(
    *,
    buildings: list[Any],
    all_assets: list[Any],
    asset_config_maps: dict[int, dict[str, Any]],
    bess_factor: float,
    pv_p50: list[float],
    country: str,
    hourly_temps: list[float],
    horizon_hours: int,
) -> list[dict[str, Any]]:
    """Build per-building demand/PV/battery dicts for the district bridge.

    Each building gets its own demand profile (degree-day forecast) and its own
    PV/battery from the assets attached to it. PV is split per building from its
    own SOLAR_PV assets; falls back to an even share of the aggregate ``pv_p50``
    when a building has no PV assets but the district does.
    """
    validated_horizon = _require_int_in_range(
        horizon_hours, "horizon_hours", min_value=1, max_value=_MAX_HORIZON_HOURS
    )
    validated_bess_factor = _require_finite_float(
        bess_factor, "bess_factor", min_value=0.0
    )
    validated_pv_p50 = _validate_finite_series(pv_p50, "pv_p50")
    validated_temps = _validate_finite_series(
        hourly_temps, "hourly_temps", min_length=1
    )

    # Index assets by building
    assets_by_building: dict[int, list[Any]] = {}
    for asset in all_assets:
        assets_by_building.setdefault(asset.building_id, []).append(asset)

    n = max(1, len(buildings))
    even_pv = [v / n for v in validated_pv_p50[:validated_horizon]]
    if len(even_pv) < validated_horizon:
        even_pv.extend([0.0] * (validated_horizon - len(even_pv)))

    inputs: list[dict[str, Any]] = []
    for bld in buildings:
        floor_area_m2 = _require_finite_float(
            bld.floor_area_m2,
            f"building[{bld.id}].floor_area_m2",
            strictly_positive=True,
        )
        bt: str = (
            bld.building_type.value
            if hasattr(bld.building_type, "value")
            else str(bld.building_type)
        )
        bld_demand_full = forecast_demand_degree_day(
            building_type=bt,
            floor_area_m2=floor_area_m2,
            country=country,
            hourly_temps=validated_temps,
        )
        elec = _validate_finite_series(
            bld_demand_full.get("hourly_electricity_kwh"),
            f"building[{bld.id}].hourly_electricity_kwh",
            min_length=validated_horizon,
        )
        heating = _validate_finite_series(
            bld_demand_full.get("hourly_heating_kwh"),
            f"building[{bld.id}].hourly_heating_kwh",
            min_length=validated_horizon,
        )
        cooling = _validate_finite_series(
            bld_demand_full.get("hourly_cooling_kwh"),
            f"building[{bld.id}].hourly_cooling_kwh",
            min_length=validated_horizon,
        )
        demand = [
            _require_finite_float(
                elec[i] + heating[i] + cooling[i],
                f"building[{bld.id}].demand[{i}]",
            )
            for i in range(validated_horizon)
        ]

        bld_assets = assets_by_building.get(bld.id, [])
        pv_kw = sum(
            _require_finite_float(
                getattr(a, "capacity_kw", 0.0)
                if getattr(a, "capacity_kw", None) is not None
                else 0.0,
                f"asset[{a.id}].capacity_kw",
                min_value=0.0,
            )
            for a in bld_assets
            if a.asset_type == AssetType.SOLAR_PV
        )
        if pv_kw > 0.0:
            raw_bld_lat = getattr(bld, "latitude", None)
            bld_latitude = (
                52.0
                if raw_bld_lat is None
                else _require_finite_float(
                    raw_bld_lat,
                    f"building[{bld.id}].latitude",
                    min_value=-90.0,
                    max_value=90.0,
                )
            )
            pv_result = forecast_pv(
                capacity_kw=pv_kw,
                latitude=bld_latitude,
                country=country,
                hourly_temps=validated_temps,
                config=None,
            )
            pv_raw_series = _validate_finite_series(
                pv_result.get("hourly_kwh_p50"),
                f"building[{bld.id}].pv",
                min_length=1,
            )
            pv = pv_raw_series[:validated_horizon]
            if len(pv) < validated_horizon:
                pv = pv + [0.0] * (validated_horizon - len(pv))
        else:
            pv = list(even_pv)

        # First BATTERY asset on this building (if any)
        battery_spec: dict[str, Any] | None = None
        for a in bld_assets:
            if a.asset_type != AssetType.BATTERY:
                continue
            raw_storage_val = getattr(a, "storage_kwh", None)
            storage_kwh = (
                _require_finite_float(
                    raw_storage_val if raw_storage_val is not None else 0.0,
                    f"asset[{a.id}].storage_kwh",
                    min_value=0.0,
                )
                * validated_bess_factor
            )
            raw_power_val = getattr(a, "capacity_kw", None)
            power_kw = _require_finite_float(
                raw_power_val if raw_power_val is not None else 0.0,
                f"asset[{a.id}].capacity_kw",
                min_value=0.0,
            )
            if storage_kwh <= 0.0 or power_kw <= 0.0:
                continue
            cfg = _copy_mapping(asset_config_maps.get(a.id), f"asset_configs[{a.id}]")
            charge_efficiency = _require_finite_float(
                _config_or_attr(
                    cfg, "assets.charge_efficiency", a, "charge_efficiency", 0.95
                ),
                f"asset[{a.id}].charge_efficiency",
                strictly_positive=True,
                max_value=1.0,
            )
            discharge_efficiency = _require_finite_float(
                _config_or_attr(
                    cfg, "assets.discharge_efficiency", a, "discharge_efficiency", 0.95
                ),
                f"asset[{a.id}].discharge_efficiency",
                strictly_positive=True,
                max_value=1.0,
            )
            soc_min = _require_finite_float(
                _config_or_attr(cfg, "assets.soc_min", a, "soc_min", 0.1),
                f"asset[{a.id}].soc_min",
                min_value=0.0,
                max_value=1.0,
            )
            soc_max = _require_finite_float(
                _config_or_attr(cfg, "assets.soc_max", a, "soc_max", 0.9),
                f"asset[{a.id}].soc_max",
                min_value=0.0,
                max_value=1.0,
            )
            if soc_min > soc_max:
                raise ValueError(
                    f"asset[{a.id}].soc_min ({soc_min}) must be <= soc_max ({soc_max})"
                )
            soc_initial = _require_finite_float(
                _config_or_attr(cfg, "assets.initial_soc", a, "soc_initial", 0.5),
                f"asset[{a.id}].soc_initial",
                min_value=0.0,
                max_value=1.0,
            )
            max_cycles_per_day = _require_finite_float(
                _config_or_attr(
                    cfg, "assets.cycle_limit_per_day", a, "max_cycles_per_day", 1.0
                ),
                f"asset[{a.id}].max_cycles_per_day",
                min_value=0.0,
            )
            battery_spec = {
                "capacity_kwh": storage_kwh,
                "max_charge_kw": power_kw,
                "max_discharge_kw": power_kw,
                "charge_efficiency": charge_efficiency,
                "discharge_efficiency": discharge_efficiency,
                "soc_min": soc_min,
                "soc_max": soc_max,
                "soc_initial": soc_initial,
                "max_cycles_per_day": max_cycles_per_day,
            }
            break

        inputs.append(
            {
                "name": getattr(bld, "name", f"building-{bld.id}"),
                "demand": demand,
                "pv": list(pv),
                "battery": battery_spec,
            }
        )

    return inputs


def _build_asset_specs(
    assets: list[Any],
    bess_factor: float,
    asset_configs: dict[int, dict[str, Any]] | None = None,
) -> list[AssetSpec]:
    """Convert ORM Asset rows to immutable AssetSpec objects for the optimiser.

    Only assets with `capacity_kw > 0` are included (AssetSpec enforces gt=0).
    Battery storage capacity is scaled by *bess_factor* (scenario sensitivity).
    """
    validated_bess_factor = _require_finite_float(
        bess_factor, "bess_factor", min_value=0.0
    )
    specs: list[AssetSpec] = []

    for asset in assets:
        raw_capacity = getattr(asset, "capacity_kw", None)
        capacity_kw: float = _require_finite_float(
            0.0 if raw_capacity is None else raw_capacity,
            f"asset[{asset.id}].capacity_kw",
        )
        if capacity_kw <= 0.0:
            # AssetSpec validates capacity_kw > 0 — skip degenerate assets
            logger.debug(
                "Skipping asset id=%s (%s): capacity_kw=%s",
                asset.id,
                getattr(asset, "asset_type", "?"),
                capacity_kw,
            )
            continue

        asset_type_literal: AssetTypeStr = _coerce_asset_type(asset.asset_type)

        # Map ORM storage_kwh → AssetSpec capacity_kwh; scale BESS by factor
        raw_storage: Any = getattr(asset, "storage_kwh", None)
        capacity_kwh: float | None = None
        if raw_storage is not None:
            validated_storage = _require_finite_float(
                raw_storage,
                f"asset[{asset.id}].storage_kwh",
                min_value=0.0,
            )
            capacity_kwh = (
                validated_storage * validated_bess_factor
                if asset.asset_type == AssetType.BATTERY
                else validated_storage
            )

        # Per-asset config overrides (scope="asset", scope_id=asset.id)
        cfg = _copy_mapping(
            (asset_configs or {}).get(asset.id), f"asset_configs[{asset.id}]"
        )

        soc_min = _require_finite_float(
            _config_or_attr(cfg, "assets.soc_min", asset, "soc_min", 0.1),
            f"asset[{asset.id}].soc_min",
            min_value=0.0,
            max_value=1.0,
        )
        soc_max = _require_finite_float(
            _config_or_attr(cfg, "assets.soc_max", asset, "soc_max", 0.9),
            f"asset[{asset.id}].soc_max",
            min_value=0.0,
            max_value=1.0,
        )
        if soc_min > soc_max:
            raise ValueError(
                f"asset[{asset.id}].soc_min ({soc_min}) must be <= soc_max ({soc_max})"
            )
        charge_efficiency = _require_finite_float(
            _config_or_attr(
                cfg, "assets.charge_efficiency", asset, "charge_efficiency", 0.95
            ),
            f"asset[{asset.id}].charge_efficiency",
            strictly_positive=True,
            max_value=1.0,
        )
        discharge_efficiency = _require_finite_float(
            _config_or_attr(
                cfg,
                "assets.discharge_efficiency",
                asset,
                "discharge_efficiency",
                0.95,
            ),
            f"asset[{asset.id}].discharge_efficiency",
            strictly_positive=True,
            max_value=1.0,
        )

        # Use config overrides first, then ORM values, then hardcoded defaults
        spec = AssetSpec(
            asset_id=asset.id,
            asset_type=asset_type_literal,
            capacity_kw=capacity_kw,
            capacity_kwh=capacity_kwh,
            soc_min=soc_min,
            soc_max=soc_max,
            charge_efficiency=charge_efficiency,
            discharge_efficiency=discharge_efficiency,
        )
        specs.append(spec)

    return specs


def _build_tariff_schedule(country: str, horizon_hours: int) -> TariffSchedule:
    """Return a TariffSchedule for *horizon_hours*.

    Tries the optional `app.services.calculations.tariffs` module first
    (expected to return a dict with "import_prices" / "export_prices" lists).
    Falls back to a flat tariff when the module is absent or returns invalid data.
    """
    validated_horizon = _require_int_in_range(
        horizon_hours, "horizon_hours", min_value=1, max_value=_MAX_HORIZON_HOURS
    )
    try:
        tariffs_mod = importlib.import_module("app.services.calculations.tariffs")
        build_fn = getattr(tariffs_mod, "build_tariff_schedule")
        if not callable(build_fn):
            raise TypeError("build_tariff_schedule is not callable")
        result: Any = build_fn(country, validated_horizon)
        if not isinstance(result, dict):
            raise TypeError("build_tariff_schedule must return a dict")
        import_prices = _validate_finite_series(
            result["import_prices"], "tariffs.import_prices", min_length=1
        )[:validated_horizon]
        export_prices = _validate_finite_series(
            result["export_prices"], "tariffs.export_prices", min_length=1
        )[:validated_horizon]
        if len(import_prices) < validated_horizon:
            import_prices.extend(
                [_FLAT_IMPORT_EUR_KWH] * (validated_horizon - len(import_prices))
            )
        if len(export_prices) < validated_horizon:
            export_prices.extend(
                [_FLAT_EXPORT_EUR_KWH] * (validated_horizon - len(export_prices))
            )
        return TariffSchedule(
            import_prices=import_prices,
            export_prices=export_prices,
        )
    except (ImportError, KeyError, AttributeError, TypeError, ValueError) as exc:
        logger.debug("Tariff module unavailable (%s); using flat tariff fallback", exc)

    return TariffSchedule(
        import_prices=[_FLAT_IMPORT_EUR_KWH] * validated_horizon,
        export_prices=[_FLAT_EXPORT_EUR_KWH] * validated_horizon,
    )


def _resolve_algorithm(algorithm_type: Any) -> str:
    """Map an AlgorithmType enum value to the optimiser registry key.

    AUTO resolves to "milp" (best-quality default).
    Unknown values also fall back to "milp".
    """
    mapping: dict[AlgorithmType, str] = {
        AlgorithmType.MILP: "milp",
        AlgorithmType.RULE_BASED: "rule_based",
        AlgorithmType.MPC: "mpc",
        AlgorithmType.SAC: "sac",
        AlgorithmType.PPO: "ppo",
        AlgorithmType.DISTRICT_MILP: "district_milp",
        AlgorithmType.DAY_AHEAD_AGGREGATOR: "day_ahead_aggregator",
        AlgorithmType.QMIX: "qmix",
        AlgorithmType.HYBRID_MILP: "hybrid_milp",
        AlgorithmType.AUTO: "milp",
    }
    resolved: str = mapping.get(algorithm_type, "milp")
    logger.debug("Algorithm resolved: %s → '%s'", algorithm_type, resolved)
    return resolved
