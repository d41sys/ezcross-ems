"""P14 Workspace Portfolio Roll-up & Cross-Environment Benchmark service.

Aggregates real database counts and completed simulation KPIs across all
environments in a workspace (or all environments owned by the authenticated
user), then synthesizes cross-environment rankings using the pure
``ems_portfolio_scorecard`` MCDA/TOPSIS/Pareto engine.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import Asset
from app.models.building import Building
from app.models.enums import AlgorithmType, AssetType, SimulationStatus
from app.models.environment import Environment
from app.models.experiment import Experiment
from app.models.scenario import Scenario
from app.models.simulation import Simulation
from app.models.strategy import Strategy
from app.models.user import User
from app.repositories import workspace_repository
from app.schemas.portfolio_reports import (
    EnvironmentSimulationOption,
    PortfolioEnvironmentRow,
    PortfolioScorecardSynthesis,
    PortfolioSummaryResponse,
)
from app.services.calculations.ems_portfolio_scorecard import (
    evaluate_ems_portfolio_scorecard,
)


@dataclass(frozen=True)
class _SimRecord:
    simulation: Simulation
    strategy_name: str
    scenario_name: str
    strategy_algorithm: AlgorithmType
    environment_id: int


def _finite_float(value: Any) -> float | None:
    """Extract a finite float from a KPI mapping value, rejecting booleans/NaN."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    fval = float(value)
    return fval if math.isfinite(fval) else None


def _kpi_value(kpis: dict[str, Any] | None, *keys: str) -> float | None:
    """Return the first finite float matching any key in *keys*."""
    if not isinstance(kpis, dict):
        return None
    for key in keys:
        if key in kpis:
            val = _finite_float(kpis[key])
            if val is not None:
                return val
    return None


def _sim_algorithm_label(rec: _SimRecord) -> str:
    raw = rec.simulation.algorithm_used or rec.strategy_algorithm.value
    return str(raw)


def _is_rule_based(rec: _SimRecord) -> bool:
    return _sim_algorithm_label(rec).strip().upper() == AlgorithmType.RULE_BASED.value


def _sort_key_newest(rec: _SimRecord) -> tuple[float, float, int]:
    sim = rec.simulation
    completed_ts = sim.completed_at.timestamp() if sim.completed_at else -1.0
    created_ts = sim.created_at.timestamp() if sim.created_at else -1.0
    return (completed_ts, created_ts, sim.id)


def _select_latest_and_baseline(
    completed_records: list[_SimRecord],
) -> tuple[_SimRecord | None, _SimRecord | None]:
    """Select the newest completed simulation and an honest baseline simulation.

    Preference for baseline:
    1. Earliest completed ``RULE_BASED`` simulation with ``id != latest.id``.
    2. Otherwise, earliest completed simulation with ``id != latest.id``.
    3. ``None`` when fewer than two completed simulations exist.
    """
    if not completed_records:
        return None, None

    ordered_newest = sorted(completed_records, key=_sort_key_newest, reverse=True)
    latest = ordered_newest[0]

    others = [
        rec for rec in ordered_newest[1:] if rec.simulation.id != latest.simulation.id
    ]
    if not others:
        return latest, None

    others_oldest_first = sorted(others, key=_sort_key_newest)
    rule_based_others = [rec for rec in others_oldest_first if _is_rule_based(rec)]
    baseline = rule_based_others[0] if rule_based_others else others_oldest_first[0]
    return latest, baseline


def _clamp_pct(value: float | None) -> float | None:
    if value is None:
        return None
    return max(0.0, min(100.0, value))


def _synthesize_portfolio_scorecard(
    rows: list[PortfolioEnvironmentRow],
) -> tuple[dict[int, tuple[int, float]], PortfolioScorecardSynthesis | None]:
    """Wire benchmarked environments into ``evaluate_ems_portfolio_scorecard``.

    Returns ``(rank_score_by_env_id, synthesis)`` where each ranked environment
    maps to ``(topsis_rank, topsis_closeness_score)``.
    """
    benchmarked = [
        row
        for row in rows
        if row.latest_simulation_id is not None and row.total_cost_eur is not None
    ]
    if not benchmarked:
        return {}, None

    # Build a shared non-negative reference baseline for baseline-delta normalization.
    # For cross-environment MCDA, we compare each environment's actual KPIs directly
    # using explicit criteria so relative ranking reflects real simulation outcomes.
    costs = [
        row.total_cost_eur for row in benchmarked if row.total_cost_eur is not None
    ]
    peaks = [
        row.peak_import_kw for row in benchmarked if row.peak_import_kw is not None
    ]
    co2_t = [
        max(0.0, row.co2_kg / 1000.0) for row in benchmarked if row.co2_kg is not None
    ]
    ss_vals = [
        _clamp_pct(row.self_sufficiency_pct)
        for row in benchmarked
        if row.self_sufficiency_pct is not None
    ]

    ref_cost = max(
        (
            row.baseline_cost_eur
            if row.baseline_cost_eur is not None
            else (row.total_cost_eur or 0.0)
        )
        for row in benchmarked
    )
    baseline_elec: dict[str, Any] = {"energy_cost_eur": ref_cost}
    if peaks:
        baseline_elec["peak_demand_kw"] = max(0.0, max(peaks))
    if ss_vals:
        baseline_elec["self_sufficiency_pct"] = min(v for v in ss_vals if v is not None)

    baseline_snapshot: dict[str, Any] = {"electricity_markets": baseline_elec}
    if co2_t:
        baseline_snapshot["carbon_24_7_cfe"] = {"total_tco2e": max(co2_t)}

    scenarios_payload: list[dict[str, Any]] = []
    env_name_by_sid: dict[str, str] = {}
    env_id_by_sid: dict[str, int] = {}

    has_all_ss = all(row.self_sufficiency_pct is not None for row in benchmarked)
    has_all_peak = all(
        row.peak_import_kw is not None and row.peak_import_kw >= 0.0
        for row in benchmarked
    )
    has_all_co2 = all(
        row.co2_kg is not None and row.co2_kg >= 0.0 for row in benchmarked
    )

    for row in benchmarked:
        sid = str(row.environment_id)
        env_name_by_sid[sid] = row.environment_name
        env_id_by_sid[sid] = row.environment_id

        elec_pillar: dict[str, Any] = {
            "energy_cost_eur": float(row.total_cost_eur or 0.0),
        }
        if has_all_peak and row.peak_import_kw is not None:
            elec_pillar["peak_demand_kw"] = max(0.0, float(row.peak_import_kw))
        if has_all_ss and row.self_sufficiency_pct is not None:
            clamped_ss = _clamp_pct(row.self_sufficiency_pct)
            if clamped_ss is not None:
                elec_pillar["self_sufficiency_pct"] = clamped_ss

        pillars: dict[str, Any] = {"electricity_markets": elec_pillar}
        if has_all_co2 and row.co2_kg is not None:
            pillars["carbon_24_7_cfe"] = {
                "total_tco2e": max(0.0, float(row.co2_kg) / 1000.0)
            }

        scenarios_payload.append({"scenario_id": sid, "pillars": pillars})

    criteria: list[dict[str, Any]] = [
        {"name": "energy_cost_eur", "weight": 0.35, "direction": "cost"}
    ]
    if has_all_ss:
        criteria.append(
            {"name": "self_sufficiency_pct", "weight": 0.25, "direction": "benefit"}
        )
    if has_all_peak:
        criteria.append({"name": "peak_demand_kw", "weight": 0.20, "direction": "cost"})
    if has_all_co2:
        criteria.append({"name": "total_tco2e", "weight": 0.20, "direction": "cost"})

    # Keep costs referenced cleanly
    _ = costs

    result = evaluate_ems_portfolio_scorecard(
        {
            "baseline": baseline_snapshot,
            "scenarios": scenarios_payload,
            "criteria": criteria,
            "oat_method": "topsis",
        }
    )

    mcda = result["mcda_ranking"]
    topsis = mcda["topsis"]
    summary = result["portfolio_summary"]

    rank_score_by_env_id: dict[int, tuple[int, float]] = {}
    for sid, env_id in env_id_by_sid.items():
        env_rank = int(topsis["ranks"][sid])
        env_score = round(float(topsis["closeness_coefficients"][sid]), 4)
        rank_score_by_env_id[env_id] = (env_rank, env_score)

    best_sid = str(summary["best_topsis_scenario_id"])
    best_env_id = env_id_by_sid.get(best_sid)
    best_env_name = env_name_by_sid.get(best_sid)

    pareto_ids = [
        env_id_by_sid[sid] for sid in summary["pareto_frontier"] if sid in env_id_by_sid
    ]

    leaderboard: list[dict[str, Any]] = [
        {
            "rank": int(entry["rank"]),
            "environment_id": env_id_by_sid[entry["scenario_id"]],
            "environment_name": env_name_by_sid[entry["scenario_id"]],
            "score": round(float(entry["score"]), 4),
        }
        for entry in topsis["leaderboard"]
        if entry["scenario_id"] in env_id_by_sid
    ]

    synthesis = PortfolioScorecardSynthesis(
        method="topsis",
        benchmarked_count=len(benchmarked),
        best_environment_id=best_env_id,
        best_environment_name=best_env_name,
        pareto_frontier_ids=pareto_ids,
        top_rank_stability_rate=round(float(summary["top_rank_stability_rate"]), 4),
        rank_reversal_detected=bool(summary["rank_reversal_detected"]),
        criteria_weights={
            k: round(float(v), 4) for k, v in mcda["normalized_weights"].items()
        },
        leaderboard=leaderboard,
        mean_metric_coverage_ratio=round(
            float(summary["mean_metric_coverage_ratio"]), 4
        ),
    )
    return rank_score_by_env_id, synthesis


async def get_portfolio_summary(
    db: AsyncSession,
    *,
    user: User,
    workspace_id: int | None = None,
) -> PortfolioSummaryResponse:
    """Compute the P14 workspace or user-wide portfolio roll-up and benchmark.

    Strictly enforces workspace membership when ``workspace_id`` is provided
    (returning an IDOR-safe 404 if the workspace does not exist or the user is
    not a member).
    """
    if workspace_id is not None:
        workspace = await workspace_repository.get_by_id(
            db, workspace_id, user_id=user.id
        )
        if workspace is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Workspace not found",
            )
        workspace_name = workspace.name
        env_stmt = (
            select(Environment)
            .where(Environment.workspace_id == workspace.id)
            .order_by(Environment.id)
        )
    else:
        workspace_name = "All My Environments"
        env_stmt = (
            select(Environment)
            .where(Environment.user_id == user.id)
            .order_by(Environment.id)
        )

    env_result = await db.execute(env_stmt)
    environments = list(env_result.scalars().all())

    if not environments:
        return PortfolioSummaryResponse(
            workspace_id=workspace_id,
            workspace_name=workspace_name,
            environment_count=0,
            total_buildings=0,
            total_assets=0,
            total_pv_kwp=0.0,
            total_bess_kwh=0.0,
            fleet_total_cost_eur=None,
            fleet_cost_savings_eur=None,
            avg_self_sufficiency_pct=None,
            fleet_co2_kg=None,
            environments=[],
            scorecard=None,
        )

    env_ids = [env.id for env in environments]

    # 1. Building counts per environment
    bldg_rows = await db.execute(
        select(Building.environment_id, func.count(Building.id))
        .where(Building.environment_id.in_(env_ids))
        .group_by(Building.environment_id)
    )
    building_counts: dict[int, int] = {
        int(env_id): int(cnt) for env_id, cnt in bldg_rows.all()
    }

    # 2. Asset counts, PV kWp, and BESS kWh per environment
    asset_rows = await db.execute(
        select(
            Asset.environment_id,
            Asset.asset_type,
            Asset.capacity_kw,
            Asset.storage_kwh,
        ).where(Asset.environment_id.in_(env_ids))
    )
    asset_counts: dict[int, int] = defaultdict(int)
    pv_terms_by_env: dict[int, list[float]] = defaultdict(list)
    bess_terms_by_env: dict[int, list[float]] = defaultdict(list)

    for env_id, asset_type, capacity_kw, storage_kwh in asset_rows.all():
        eid = int(env_id)
        asset_counts[eid] += 1
        if asset_type == AssetType.SOLAR_PV:
            cap = _finite_float(capacity_kw)
            if cap is not None and cap > 0.0:
                pv_terms_by_env[eid].append(cap)
        elif asset_type == AssetType.BATTERY:
            stor = _finite_float(storage_kwh)
            if stor is not None and stor > 0.0:
                bess_terms_by_env[eid].append(stor)

    # 3. Experiment counts per environment
    exp_rows = await db.execute(
        select(Experiment.environment_id, func.count(Experiment.id))
        .where(Experiment.environment_id.in_(env_ids))
        .group_by(Experiment.environment_id)
    )
    experiment_counts: dict[int, int] = {
        int(env_id): int(cnt) for env_id, cnt in exp_rows.all() if env_id is not None
    }

    # 4. Simulations joined through Strategy -> Scenario for all environments
    sim_rows = await db.execute(
        select(
            Simulation,
            Strategy.name,
            Strategy.algorithm,
            Scenario.name,
            Scenario.environment_id,
        )
        .join(Strategy, Simulation.strategy_id == Strategy.id)
        .join(Scenario, Strategy.scenario_id == Scenario.id)
        .where(Scenario.environment_id.in_(env_ids))
        .order_by(Simulation.id)
    )
    total_sim_counts: dict[int, int] = defaultdict(int)
    completed_sims_by_env: dict[int, list[_SimRecord]] = defaultdict(list)

    for sim, strat_name, strat_alg, scen_name, env_id in sim_rows.all():
        eid = int(env_id)
        total_sim_counts[eid] += 1
        if sim.status == SimulationStatus.COMPLETED and isinstance(sim.kpis, dict):
            completed_sims_by_env[eid].append(
                _SimRecord(
                    simulation=sim,
                    strategy_name=str(strat_name),
                    scenario_name=str(scen_name),
                    strategy_algorithm=strat_alg,
                    environment_id=eid,
                )
            )

    rows: list[PortfolioEnvironmentRow] = []
    for env in environments:
        completed = completed_sims_by_env.get(env.id, [])
        latest, baseline = _select_latest_and_baseline(completed)

        total_cost: float | None = None
        baseline_cost: float | None = None
        cost_savings: float | None = None
        cost_savings_pct: float | None = None
        peak_import: float | None = None
        self_sufficiency: float | None = None
        co2_kg: float | None = None
        latest_sim_id: int | None = None
        latest_alg: str | None = None

        if latest is not None:
            latest_sim_id = latest.simulation.id
            latest_alg = _sim_algorithm_label(latest)
            kpis = latest.simulation.kpis
            total_cost = _kpi_value(kpis, "total_cost_eur", "energy_cost_eur")
            peak_import = _kpi_value(kpis, "peak_import_kw", "peak_demand_kw")
            self_sufficiency = _kpi_value(kpis, "self_sufficiency_pct")
            co2_kg = _kpi_value(kpis, "co2_emissions_kg", "co2_kg")

            if baseline is not None:
                baseline_cost = _kpi_value(
                    baseline.simulation.kpis, "total_cost_eur", "energy_cost_eur"
                )
                if total_cost is not None and baseline_cost is not None:
                    cost_savings = round(math.fsum([baseline_cost, -total_cost]), 2)
                    if baseline_cost != 0.0:
                        cost_savings_pct = round(
                            (cost_savings / abs(baseline_cost)) * 100.0, 2
                        )

        sim_options = [
            EnvironmentSimulationOption(
                simulation_id=rec.simulation.id,
                strategy_name=rec.strategy_name,
                scenario_name=rec.scenario_name,
                algorithm=_sim_algorithm_label(rec),
                total_cost_eur=_kpi_value(
                    rec.simulation.kpis, "total_cost_eur", "energy_cost_eur"
                ),
                completed_at=(
                    rec.simulation.completed_at.isoformat()
                    if rec.simulation.completed_at
                    else None
                ),
            )
            for rec in sorted(completed, key=_sort_key_newest, reverse=True)
        ]

        rows.append(
            PortfolioEnvironmentRow(
                environment_id=env.id,
                environment_name=env.name,
                country=env.country.value,
                environment_type=env.environment_type.value,
                building_count=building_counts.get(env.id, 0),
                asset_count=asset_counts.get(env.id, 0),
                installed_pv_kwp=round(math.fsum(pv_terms_by_env.get(env.id, [])), 2),
                installed_bess_kwh=round(
                    math.fsum(bess_terms_by_env.get(env.id, [])), 2
                ),
                simulation_count=total_sim_counts.get(env.id, 0),
                experiment_count=experiment_counts.get(env.id, 0),
                latest_simulation_id=latest_sim_id,
                latest_algorithm=latest_alg,
                total_cost_eur=round(total_cost, 2) if total_cost is not None else None,
                baseline_cost_eur=(
                    round(baseline_cost, 2) if baseline_cost is not None else None
                ),
                cost_savings_eur=cost_savings,
                cost_savings_pct=cost_savings_pct,
                peak_import_kw=(
                    round(peak_import, 2) if peak_import is not None else None
                ),
                self_sufficiency_pct=(
                    round(self_sufficiency, 2) if self_sufficiency is not None else None
                ),
                co2_kg=round(co2_kg, 2) if co2_kg is not None else None,
                simulations=sim_options,
            )
        )

    rank_score_by_env_id, synthesis = _synthesize_portfolio_scorecard(rows)
    for row in rows:
        ranked = rank_score_by_env_id.get(row.environment_id)
        if ranked is not None:
            row.rank, row.scorecard_composite_score = ranked

    rows.sort(
        key=lambda r: (
            0 if r.rank is not None else 1,
            r.rank if r.rank is not None else 0,
            r.environment_id,
        )
    )

    fleet_costs = [r.total_cost_eur for r in rows if r.total_cost_eur is not None]
    fleet_savings = [r.cost_savings_eur for r in rows if r.cost_savings_eur is not None]
    fleet_ss = [
        r.self_sufficiency_pct for r in rows if r.self_sufficiency_pct is not None
    ]
    fleet_co2 = [r.co2_kg for r in rows if r.co2_kg is not None]

    return PortfolioSummaryResponse(
        workspace_id=workspace_id,
        workspace_name=workspace_name,
        environment_count=len(rows),
        total_buildings=sum(r.building_count for r in rows),
        total_assets=sum(r.asset_count for r in rows),
        total_pv_kwp=round(math.fsum(r.installed_pv_kwp for r in rows), 2),
        total_bess_kwh=round(math.fsum(r.installed_bess_kwh for r in rows), 2),
        fleet_total_cost_eur=(
            round(math.fsum(fleet_costs), 2) if fleet_costs else None
        ),
        fleet_cost_savings_eur=(
            round(math.fsum(fleet_savings), 2) if fleet_savings else None
        ),
        avg_self_sufficiency_pct=(
            round(math.fsum(fleet_ss) / float(len(fleet_ss)), 2) if fleet_ss else None
        ),
        fleet_co2_kg=round(math.fsum(fleet_co2), 2) if fleet_co2 else None,
        environments=rows,
        scorecard=synthesis,
    )
