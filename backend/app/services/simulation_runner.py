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

import logging
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.building import Building
from app.models.enums import AlgorithmType, AssetType, SimulationScope, SimulationStatus
from app.repositories import asset as asset_repo
from app.repositories import building as building_repo
from app.repositories import environment as environment_repo
from app.repositories import lec as lec_repo
from app.repositories import scenario as scenario_repo
from app.repositories import simulation as simulation_repo
from app.repositories import strategy as strategy_repo
from app.services.calculations.forecast_demand import forecast_demand_degree_day
from app.services.calculations.forecast_pv import forecast_pv
from app.services.calculations.kpi_suite import compute_full_kpi_suite
from app.services.calculations.outdoor_temperature import generate_temperature_profile
from app.services.config_service import ConfigService
from app.services.optimization.registry import registry
from app.services.optimization.schemas import AssetSpec, ProblemInputs, TariffSchedule

logger = logging.getLogger(__name__)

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


async def run_simulation(simulation_id: int, db: AsyncSession) -> None:
    """Run a simulation end-to-end and persist results to the database.

    Raises:
        ValueError: For any invalid or missing entity reference.
        Exception:  Re-raised after the FAILED status is written to the DB.
    """
    # ------------------------------------------------------------------
    # 1. Load Simulation + Strategy
    # ------------------------------------------------------------------
    sim = await simulation_repo.get_simulation(db, simulation_id)
    if sim is None:
        raise ValueError(f"Simulation {simulation_id} not found")

    strategy = await strategy_repo.get_strategy(db, sim.strategy_id)
    if strategy is None:
        raise ValueError(f"Strategy {sim.strategy_id} not found")

    # ------------------------------------------------------------------
    # 2. Mark RUNNING
    # ------------------------------------------------------------------
    await simulation_repo.update_simulation_status(db, sim, SimulationStatus.RUNNING)
    await simulation_repo.update_simulation_progress(db, sim, 5)

    transformer_limit: float | None = None

    try:
        # ------------------------------------------------------------------
        # 3. Load Scenario → Environment  (need country + coordinates first)
        # ------------------------------------------------------------------
        scenario = await scenario_repo.get_scenario(db, strategy.scenario_id)
        if scenario is None:
            raise ValueError(f"Scenario {strategy.scenario_id} not found")

        project = await environment_repo.get_environment(db, scenario.environment_id)
        if project is None:
            raise ValueError(f"Environment {scenario.environment_id} not found")

        # Normalise country string (Country enum or plain str)
        country: str = (
            project.country.value
            if hasattr(project.country, "value")
            else str(project.country)
        )

        # Latitude for PV physics model — use project coordinates or country default
        default_lat: float = _COUNTRY_COORDS.get(country, (52.1, 5.3))[0]
        latitude: float = project.latitude or default_lat

        # ------------------------------------------------------------------
        # 3b. Load calculation config (environment → workspace → global)
        # ------------------------------------------------------------------
        calc_config = await ConfigService.get_calculation_config(
            db,
            environment_id=project.id,
            workspace_id=project.workspace_id,
        )

        # ------------------------------------------------------------------
        # 4. Load Buildings based on strategy scope
        # ------------------------------------------------------------------
        buildings = []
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
            transformer_limit = lec.transformer_capacity_kw

            building_ids = await lec_repo.get_lec_building_ids(db, lec.id)
            for bid in building_ids:
                b = await building_repo.get_building(db, bid)
                if b is not None:
                    buildings.append(b)

        else:  # SimulationScope.NETWORK — coordinate multiple LECs
            params = strategy.parameters or {}
            lec_ids = params.get("lec_ids") or []
            if not lec_ids:
                raise ValueError(
                    f"Strategy {strategy.id} has scope=NETWORK but "
                    "parameters['lec_ids'] is empty"
                )
            substation_total = 0.0
            for lec_id in lec_ids:
                member_lec = await lec_repo.get_lec(db, int(lec_id))
                if member_lec is None:
                    raise ValueError(f"LEC {lec_id} not found")
                member_building_ids = await lec_repo.get_lec_building_ids(
                    db, member_lec.id
                )
                group_buildings = []
                for bid in member_building_ids:
                    b = await building_repo.get_building(db, bid)
                    if b is not None:
                        buildings.append(b)
                        group_buildings.append(b.id)
                substation_total += member_lec.transformer_capacity_kw
                network_lec_groups.append(
                    {
                        "name": member_lec.name,
                        "transformer_limit_kw": member_lec.transformer_capacity_kw,
                        "building_ids": group_buildings,
                    }
                )
            # Substation limit: explicit override or sum of transformer capacities.
            substation_limit = float(
                params.get("substation_limit_kw") or substation_total
            )

        if not buildings:
            raise ValueError("No buildings found for simulation")

        # ------------------------------------------------------------------
        # 5. Load Assets for the in-scope buildings
        # ------------------------------------------------------------------
        building_id_set: set[int] = {b.id for b in buildings}

        # get_assets filters by environment_id; we refine by building membership
        all_project_assets = await asset_repo.get_assets(db, project.id, limit=1000)
        all_assets = [a for a in all_project_assets if a.building_id in building_id_set]

        # ------------------------------------------------------------------
        # 6. Generate shared temperature profile (8,760 h)
        # ------------------------------------------------------------------
        hourly_temps: list[float] = generate_temperature_profile(country)

        # ------------------------------------------------------------------
        # 7. PV forecast — aggregate all SOLAR_PV assets
        # ------------------------------------------------------------------
        await simulation_repo.update_simulation_progress(db, sim, 20)
        pv_assets = [a for a in all_assets if a.asset_type == AssetType.SOLAR_PV]
        total_pv_kw: float = sum(a.capacity_kw for a in pv_assets)

        if total_pv_kw > 0.0:
            pv_result: dict[str, Any] = forecast_pv(
                capacity_kw=total_pv_kw,
                latitude=latitude,
                country=country,
                hourly_temps=hourly_temps,
                config=calc_config,
            )
            pv_p50_full: list[float] = pv_result["hourly_kwh_p50"]
        else:
            pv_p50_full = [0.0] * 8760

        # Apply scenario PV scaling factor and slice to simulation horizon
        pv_p50: list[float] = [
            v * sim.pv_factor for v in pv_p50_full[: sim.horizon_hours]
        ]
        # Pad if the annual profile is shorter than the requested horizon
        if len(pv_p50) < sim.horizon_hours:
            pv_p50 += [0.0] * (sim.horizon_hours - len(pv_p50))

        # ------------------------------------------------------------------
        # 8. Demand forecast — sum across all in-scope buildings
        # ------------------------------------------------------------------
        demand_total: list[float] = [0.0] * sim.horizon_hours

        for bld in buildings:
            bt: str = (
                bld.building_type.value
                if hasattr(bld.building_type, "value")
                else str(bld.building_type)
            )
            bld_demand: dict[str, Any] = forecast_demand_degree_day(
                building_type=bt,
                floor_area_m2=bld.floor_area_m2,
                country=country,
                hourly_temps=hourly_temps,
            )
            # Sum all energy vectors: baseload electricity + heating + cooling
            for i in range(sim.horizon_hours):
                demand_total[i] += (
                    bld_demand["hourly_electricity_kwh"][i]
                    + bld_demand["hourly_heating_kwh"][i]
                    + bld_demand["hourly_cooling_kwh"][i]
                )

        # ------------------------------------------------------------------
        # 9. Build AssetSpec list for the optimiser
        # ------------------------------------------------------------------
        asset_config_maps = await _fetch_asset_configs(db, all_assets)
        asset_specs: list[AssetSpec] = _build_asset_specs(
            all_assets, sim.bess_factor, asset_config_maps
        )

        # ------------------------------------------------------------------
        # 10. Build tariff schedule
        # ------------------------------------------------------------------
        tariffs: TariffSchedule = _build_tariff_schedule(country, sim.horizon_hours)

        # ------------------------------------------------------------------
        # 11. Assemble ProblemInputs
        # ------------------------------------------------------------------
        problem = ProblemInputs(
            environment_id=project.id,
            horizon_hours=sim.horizon_hours,
            pv_forecast_p50=pv_p50,
            demand_forecast=demand_total,
            assets=asset_specs,
            tariffs=tariffs,
            grid_limit_kw=sim.power_contract_kw or 100.0,
        )

        # ------------------------------------------------------------------
        # 12. Resolve algorithm key and run optimiser
        # ------------------------------------------------------------------
        await simulation_repo.update_simulation_progress(db, sim, 60)
        algo_name: str = _resolve_algorithm(strategy.algorithm)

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
                    bess_factor=sim.bess_factor,
                    pv_p50=pv_p50,
                    country=country,
                    hourly_temps=hourly_temps,
                    horizon_hours=sim.horizon_hours,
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
            solution = run_network_optimization(
                name=f"sim-{simulation_id}",
                district_inputs=district_inputs,
                substation_limit_kw=(
                    substation_limit or (sim.power_contract_kw or 1000.0)
                ),
                horizon_hours=sim.horizon_hours,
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
                bess_factor=sim.bess_factor,
                pv_p50=pv_p50,
                country=country,
                hourly_temps=hourly_temps,
                horizon_hours=sim.horizon_hours,
            )
            solution = run_district_optimization(
                name=f"sim-{simulation_id}",
                building_inputs=building_inputs,
                grid_limit_kw=sim.power_contract_kw or 100.0,
                transformer_limit_kw=transformer_limit,
                horizon_hours=sim.horizon_hours,
                import_prices=list(tariffs.import_prices),
                export_prices=list(tariffs.export_prices),
                algorithm=algo_name,
            )
        else:
            # auto_discover is idempotent — safe to call on every simulation
            registry.auto_discover()
            solver = registry.get(algo_name)
            solution = solver.solve(problem)  # type: ignore[assignment]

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
        tariffs_import: list[float] = tariffs.import_prices[: sim.horizon_hours]
        tariffs_export: list[float] = tariffs.export_prices[: sim.horizon_hours]

        # Pull economic parameters from scenario.parameters if stored there
        scenario_params: dict[str, Any] = scenario.parameters or {}
        capex_eur: float = float(scenario_params.get("capex_eur", _DEFAULT_CAPEX_EUR))
        discount_rate: float = float(
            scenario_params.get("discount_rate", _DEFAULT_DISCOUNT_RATE)
        )
        project_lifetime_years: int = int(
            scenario_params.get(
                "project_lifetime_years", _DEFAULT_PROJECT_LIFETIME_YEARS
            )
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
            solve_time_s=solution.solve_time_s,
            forecast_mape_pct=None,  # populated once ML forecast model is trained
            config=calc_config,
            transformer_capacity_kw=transformer_limit,
        )

        # ------------------------------------------------------------------
        # 15. Persist results and mark COMPLETED
        # ------------------------------------------------------------------
        forecast_summary: dict[str, Any] = {
            "pv_p50_kwh_total": round(sum(pv_p50), 2),
            "demand_kwh_total": round(sum(demand_total), 2),
            "horizon_hours": sim.horizon_hours,
            "pv_assets_count": len(pv_assets),
            "buildings_count": len(buildings),
        }

        await simulation_repo.update_simulation_results(
            db,
            sim,
            dispatch=dispatch_list,
            kpis=kpis_dict,
            forecast_data=forecast_summary,
            solve_time_s=solution.solve_time_s,
            algorithm_used=str(solution.algorithm),
        )
        await simulation_repo.update_simulation_progress(db, sim, 100)
        await simulation_repo.update_simulation_status(
            db, sim, SimulationStatus.COMPLETED
        )

        # ------------------------------------------------------------------
        # 16. EU AI Act audit trail — record every algorithm decision
        # ------------------------------------------------------------------
        try:
            from datetime import UTC, datetime

            from app.models.explanation import AIDecision

            audit_entry = AIDecision(
                simulation_id=simulation_id,
                user_id=project.user_id,
                algorithm=str(solution.algorithm),
                decision_type="optimization",
                input_data={
                    "horizon_hours": sim.horizon_hours,
                    "assets_count": len(asset_specs),
                    "buildings_count": len(buildings),
                    "country": country,
                    "pv_total_kw": total_pv_kw,
                    "grid_limit_kw": sim.power_contract_kw or 100.0,
                },
                output_decision={
                    "status": str(solution.status),
                    "total_cost_eur": kpis_dict.get("total_cost_eur"),
                    "solve_time_s": solution.solve_time_s,
                    "self_consumption_pct": kpis_dict.get("self_consumption_pct"),
                    "self_sufficiency_pct": kpis_dict.get("self_sufficiency_pct"),
                },
                decision_timestamp=datetime.now(UTC),
            )
            db.add(audit_entry)
            await db.flush()
        except Exception:
            # Audit trail failure must not block simulation completion
            logger.warning(
                "Failed to write audit trail for simulation %d", simulation_id
            )

        logger.info(
            "Simulation %d completed in %.3fs (algo=%s, status=%s)",
            simulation_id,
            solution.solve_time_s,
            solution.algorithm,
            solution.status,
        )

    except Exception as exc:
        logger.exception("Simulation %d failed: %s", simulation_id, exc)
        await simulation_repo.update_simulation_status(
            db, sim, SimulationStatus.FAILED, error_message=str(exc)
        )
        raise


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
            result[asset.id] = params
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
    # Index assets by building
    assets_by_building: dict[int, list[Any]] = {}
    for asset in all_assets:
        assets_by_building.setdefault(asset.building_id, []).append(asset)

    n = max(1, len(buildings))
    even_pv = [v / n for v in pv_p50]

    inputs: list[dict[str, Any]] = []
    for bld in buildings:
        bt: str = (
            bld.building_type.value
            if hasattr(bld.building_type, "value")
            else str(bld.building_type)
        )
        bld_demand_full = forecast_demand_degree_day(
            building_type=bt,
            floor_area_m2=bld.floor_area_m2,
            country=country,
            hourly_temps=hourly_temps,
        )
        demand = [
            bld_demand_full["hourly_electricity_kwh"][i]
            + bld_demand_full["hourly_heating_kwh"][i]
            + bld_demand_full["hourly_cooling_kwh"][i]
            for i in range(horizon_hours)
        ]

        bld_assets = assets_by_building.get(bld.id, [])
        pv_kw = sum(
            float(getattr(a, "capacity_kw", 0.0) or 0.0)
            for a in bld_assets
            if a.asset_type == AssetType.SOLAR_PV
        )
        if pv_kw > 0.0:
            pv_result = forecast_pv(
                capacity_kw=pv_kw,
                latitude=getattr(bld, "latitude", None) or 52.0,
                country=country,
                hourly_temps=hourly_temps,
                config=None,
            )
            pv = pv_result["hourly_kwh_p50"][:horizon_hours]
            if len(pv) < horizon_hours:
                pv = pv + [0.0] * (horizon_hours - len(pv))
        else:
            pv = even_pv[:horizon_hours]

        # First BATTERY asset on this building (if any)
        battery_spec: dict[str, Any] | None = None
        for a in bld_assets:
            if a.asset_type != AssetType.BATTERY:
                continue
            storage_kwh = float(getattr(a, "storage_kwh", 0.0) or 0.0) * bess_factor
            if storage_kwh <= 0.0:
                continue
            cfg = asset_config_maps.get(a.id, {})
            power_kw = float(getattr(a, "capacity_kw", 0.0) or 0.0)
            battery_spec = {
                "capacity_kwh": storage_kwh,
                "max_charge_kw": power_kw,
                "max_discharge_kw": power_kw,
                "charge_efficiency": _config_or_attr(
                    cfg, "assets.charge_efficiency", a, "charge_efficiency", 0.95
                ),
                "discharge_efficiency": _config_or_attr(
                    cfg, "assets.discharge_efficiency", a, "discharge_efficiency", 0.95
                ),
                "soc_min": _config_or_attr(cfg, "assets.soc_min", a, "soc_min", 0.1),
                "soc_max": _config_or_attr(cfg, "assets.soc_max", a, "soc_max", 0.9),
                "soc_initial": _config_or_attr(
                    cfg, "assets.soc_initial", a, "soc_initial", 0.5
                ),
                "max_cycles_per_day": _config_or_attr(
                    cfg, "assets.max_cycles_per_day", a, "max_cycles_per_day", 1.0
                ),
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
    specs: list[AssetSpec] = []

    for asset in assets:
        capacity_kw: float = float(getattr(asset, "capacity_kw", 0.0) or 0.0)
        if capacity_kw <= 0.0:
            # AssetSpec validates capacity_kw > 0 — skip degenerate assets
            logger.debug(
                "Skipping asset id=%s (%s): capacity_kw=%s",
                asset.id,
                getattr(asset, "asset_type", "?"),
                capacity_kw,
            )
            continue

        asset_type_str: str = (
            asset.asset_type.value
            if hasattr(asset.asset_type, "value")
            else str(asset.asset_type)
        )

        # Map ORM storage_kwh → AssetSpec capacity_kwh; scale BESS by factor
        raw_storage: float | None = getattr(asset, "storage_kwh", None)
        capacity_kwh: float | None = None
        if raw_storage is not None:
            capacity_kwh = (
                raw_storage * bess_factor
                if asset.asset_type == AssetType.BATTERY
                else raw_storage
            )

        # Per-asset config overrides (scope="asset", scope_id=asset.id)
        cfg = (asset_configs or {}).get(asset.id, {})

        # Use config overrides first, then ORM values, then hardcoded defaults
        spec = AssetSpec(
            asset_id=asset.id,
            asset_type=asset_type_str,  # type: ignore[arg-type]
            capacity_kw=capacity_kw,
            capacity_kwh=capacity_kwh,
            soc_min=_config_or_attr(cfg, "assets.soc_min", asset, "soc_min", 0.1),
            soc_max=_config_or_attr(cfg, "assets.soc_max", asset, "soc_max", 0.9),
            charge_efficiency=_config_or_attr(
                cfg, "assets.charge_efficiency", asset, "charge_efficiency", 0.95
            ),
            discharge_efficiency=_config_or_attr(
                cfg,
                "assets.discharge_efficiency",
                asset,
                "discharge_efficiency",
                0.95,
            ),
        )
        specs.append(spec)

    return specs


def _build_tariff_schedule(country: str, horizon_hours: int) -> TariffSchedule:
    """Return a TariffSchedule for *horizon_hours*.

    Tries the optional `app.services.calculations.tariffs` module first
    (expected to return a dict with "import_prices" / "export_prices" lists).
    Falls back to a flat tariff when the module is absent or raises.
    """
    try:
        from app.services.calculations.tariffs import (  # type: ignore[import-not-found] # noqa: PLC0415
            build_tariff_schedule,
        )

        result: dict[str, Any] = build_tariff_schedule(country, horizon_hours)
        return TariffSchedule(
            import_prices=result["import_prices"][:horizon_hours],
            export_prices=result["export_prices"][:horizon_hours],
        )
    except (ImportError, KeyError, AttributeError, TypeError) as exc:
        logger.debug("Tariff module unavailable (%s); using flat tariff fallback", exc)

    return TariffSchedule(
        import_prices=[_FLAT_IMPORT_EUR_KWH] * horizon_hours,
        export_prices=[_FLAT_EXPORT_EUR_KWH] * horizon_hours,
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
