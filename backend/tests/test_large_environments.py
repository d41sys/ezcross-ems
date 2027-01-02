"""Runs and lists of environments that do not fit in one page."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from ezcross_engine.algorithms import day_ahead_aggregator
from httpx import AsyncClient
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.algorithm_comparison import AlgorithmComparison
from app.models.asset import Asset
from app.models.building import Building
from app.models.building_timeseries import BuildingTimeSeries
from app.models.config_parameter import ConfigParameter
from app.models.enums import (
    AlgorithmType,
    AssetType,
    BuildingType,
    ExperimentStatus,
    ProfileKind,
    ScenarioStrategy,
    SimulationScope,
)
from app.models.environment import Environment
from app.models.environment_run import EnvironmentRun
from app.models.experiment import Experiment
from app.models.lec import LEC
from app.models.scenario import Scenario
from app.models.simulation import Simulation
from app.models.strategy import Strategy
from app.services import experiment_runner
from app.services.run_limits import max_buildings
from tests.conftest import test_engine


async def _experiment(
    db: AsyncSession,
    environment_id: int,
    *,
    buildings: int,
    algorithm: str = "rule_based",
    status: ExperimentStatus = ExperimentStatus.QUEUED,
) -> Experiment:
    """An experiment of a whole environment. Every building has a PV system and a battery."""
    houses = [
        Building(
            name=f"House {i}",
            building_type=BuildingType.RESIDENTIAL,
            floor_area_m2=100.0,
            environment_id=environment_id,
        )
        for i in range(buildings)
    ]
    db.add_all(houses)
    await db.flush()
    for house in houses:
        for asset_type in (AssetType.SOLAR_PV, AssetType.BATTERY):
            db.add(
                Asset(
                    name=asset_type.value,
                    asset_type=asset_type,
                    capacity_kw=5.0,
                    storage_kwh=10.0,
                    environment_id=environment_id,
                    building_id=house.id,
                )
            )
        # The newest year is not the last one written.
        for year in (2024, 2025, 2023):
            for kind, kw in ((ProfileKind.DEMAND, 1.0), (ProfileKind.PV, 0.5)):
                db.add(
                    BuildingTimeSeries(
                        building_id=house.id,
                        kind=kind,
                        year=year,
                        values=[kw * (year - 2022)] * 24,
                        row_count=24,
                    )
                )
    environment = await db.get_one(Environment, environment_id)
    experiment = Experiment(
        name="All buildings",
        engine_id="ezcross",
        service="optimization",
        environment_id=environment_id,
        created_by=environment.user_id,
        algorithm_ids=[algorithm],
        status=status,
    )
    db.add(experiment)
    await db.commit()
    return experiment


@pytest.fixture
def districts(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """The districts that reach the engine. Every run fails there, so nothing is solved."""
    seen: list[Any] = []

    def keep(scenario: Any, *_: Any, **__: Any) -> Any:
        seen.append(scenario.district)
        raise RuntimeError("not solved in this test")

    monkeypatch.setattr(experiment_runner, "run_optimization", keep)
    return seen


async def _run(db: AsyncSession, experiment: Experiment) -> None:
    try:
        await experiment_runner.run_experiment(experiment.id, db)
    except Exception:
        await db.rollback()
    await db.refresh(experiment)


async def test_a_run_reads_as_often_for_many_buildings_as_for_few(
    db: AsyncSession, environment_id: int, districts: list[Any]
) -> None:
    statements: list[str] = []

    def count(*args: Any) -> None:
        statements.append(args[2])

    counts = []
    for buildings in (2, 20):
        experiment = await _experiment(db, environment_id, buildings=buildings)
        experiment.building_ids = list(
            (
                await db.scalars(
                    select(Building.id)
                    .where(Building.environment_id == environment_id)
                    .order_by(Building.id.desc())
                    .limit(buildings)
                )
            ).all()
        )
        await db.commit()
        statements.clear()
        event.listen(test_engine.sync_engine, "before_cursor_execute", count)
        try:
            await _run(db, experiment)
        finally:
            event.remove(test_engine.sync_engine, "before_cursor_execute", count)
        counts.append(len(statements))

    assert [len(d.buildings) for d in districts] == [2, 20]
    assert counts[0] == counts[1]


async def test_a_building_runs_on_its_newest_profiles_and_its_own_battery(
    db: AsyncSession, environment_id: int, districts: list[Any]
) -> None:
    experiment = await _experiment(db, environment_id, buildings=2)
    batteries = (
        await db.scalars(
            select(Asset)
            .where(
                Asset.environment_id == environment_id,
                Asset.asset_type == AssetType.BATTERY,
            )
            .order_by(Asset.id)
        )
    ).all()
    db.add(
        ConfigParameter(
            scope="asset",
            scope_id=batteries[1].id,
            key="assets.storage_kwh",
            value_json=42.0,
        )
    )
    await db.commit()

    await _run(db, experiment)

    first, second = districts[0].buildings
    assert first.energy_profile.values[0] == 3.0
    assert first.pv_generation.values[0] == 1.5
    assert second.battery.capacity_kwh == 42.0
    assert first.battery.capacity_kwh == 10.0


async def test_a_run_of_too_many_buildings_says_how_many_it_takes(
    db: AsyncSession, environment_id: int, districts: list[Any]
) -> None:
    most = max_buildings("day_ahead_aggregator")
    experiment = await _experiment(
        db, environment_id, buildings=most + 1, algorithm="day_ahead_aggregator"
    )

    await _run(db, experiment)

    assert experiment.status == ExperimentStatus.FAILED
    assert experiment.error_message == (
        f"day_ahead_aggregator takes up to {most} buildings, and this run has "
        f"{most + 1}. Choose fewer buildings."
    )
    assert districts == []


async def test_a_run_of_too_many_buildings_is_not_made(
    auth_client: AsyncClient,
    db: AsyncSession,
    environment_id: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started: list[int] = []

    def start(experiment_id: int) -> SimpleNamespace:
        started.append(experiment_id)
        return SimpleNamespace(id="task")

    monkeypatch.setattr(
        "app.api.v1.endpoints.experiments.run_experiment_task.delay", start
    )
    most = max_buildings("day_ahead_aggregator")
    source = await _experiment(
        db, environment_id, buildings=most + 1, algorithm="day_ahead_aggregator"
    )
    houses = (
        await db.scalars(
            select(Building).where(Building.environment_id == environment_id)
        )
    ).all()
    community = LEC(
        name="Two houses",
        environment_id=environment_id,
        transformer_capacity_kw=100.0,
    )
    db.add(community)
    await db.flush()
    for house in houses[:2]:
        house.lec_id = community.id
    await db.commit()

    async def make(**which: Any) -> Any:
        body = {
            "name": "Run",
            "environment_id": environment_id,
            "engine_id": "ezcross",
            "service": "optimisation",
            "algorithm_ids": ["rule_based", "day_ahead_aggregator"],
            "kpi_ids": [],
        }
        return await auth_client.post("/api/v1/experiments", json=body | which)

    everything = [house.id for house in houses]
    for refused in (
        await make(),
        await make(optimization_scope="building", building_ids=everything),
        await auth_client.post(f"/api/v1/experiments/{source.id}/clone"),
    ):
        assert refused.status_code == 422, refused.text
        assert f"takes up to {most} buildings" in refused.json()["detail"]
    assert started == []

    for made in (
        await make(algorithm_ids=["rule_based"]),
        await make(optimization_scope="building", building_ids=everything[:most]),
        await make(optimization_scope="lec", lec_id=community.id),
    ):
        assert made.status_code == 201, made.text
    assert len(started) == 3


async def test_a_run_says_when_another_algorithm_ran_instead(
    db: AsyncSession, environment_id: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    def out_of_time(*_: Any, **__: Any) -> Any:
        raise RuntimeError("no plan within 15 s")

    monkeypatch.setattr(day_ahead_aggregator, "_solve_episode", out_of_time)
    experiment = await _experiment(
        db, environment_id, buildings=1, algorithm="day_ahead_aggregator"
    )

    await _run(db, experiment)

    assert experiment.results is not None
    ran = experiment.results["perAlgorithm"]["day_ahead_aggregator"]
    assert ran["ranAlgorithm"] == "rule_based"
    assert "no plan within 15 s" in ran["fallbackReason"]
    assert any("rule_based ran instead" in line for line in experiment.logs)


async def test_an_experiment_whose_worker_was_killed_fails_and_is_not_run_again(
    db: AsyncSession, environment_id: int, districts: list[Any]
) -> None:
    experiment = await _experiment(
        db, environment_id, buildings=1, status=ExperimentStatus.RUNNING
    )

    await _run(db, experiment)

    assert experiment.status == ExperimentStatus.FAILED
    assert experiment.error_message == (
        "The run was stopped before it finished. Start it again."
    )
    assert districts == []


async def test_lists_go_past_their_first_page(
    db: AsyncSession, auth_client: AsyncClient, environment_id: int
) -> None:
    many = 205
    building = Building(
        name="House",
        building_type=BuildingType.RESIDENTIAL,
        floor_area_m2=100.0,
        environment_id=environment_id,
    )
    scenario = Scenario(
        name="Base", strategy=ScenarioStrategy.BALANCED, environment_id=environment_id
    )
    db.add_all([building, scenario])
    await db.flush()
    strategies = [
        Strategy(
            name=f"Strategy {i}",
            scenario_id=scenario.id,
            scope=SimulationScope.BUILDING,
            building_id=building.id,
            algorithm=AlgorithmType.MILP,
        )
        for i in range(many)
    ]
    db.add_all(strategies)
    await db.flush()
    for i in range(many):
        db.add(Simulation(strategy_id=strategies[0].id))
        db.add(EnvironmentRun(environment_id=environment_id, algorithm="troef"))
        db.add(
            Asset(
                name=f"PV {i}",
                asset_type=AssetType.SOLAR_PV,
                capacity_kw=1.0,
                environment_id=environment_id,
                building_id=building.id,
            )
        )
        db.add(
            AlgorithmComparison(
                building_id=building.id,
                year=2025,
                bat_capacity_kwh=10.0,
                bat_power_kw=5.0,
                soc_min=0.1,
                soc_max=0.9,
                soc_initial=0.5,
                charge_efficiency=0.95,
                discharge_efficiency=0.95,
                power_contract_kw=10.0,
            )
        )
    await db.commit()

    async def read(path: str) -> Any:
        response = await auth_client.get(f"/api/v1{path}")
        assert response.status_code == 200, response.text
        return SimpleNamespace(rows=response.json(), headers=response.headers)

    assert len((await read(f"/scenarios/{scenario.id}/strategies")).rows) == many
    assert len((await read(f"/strategies/{strategies[0].id}/simulations")).rows) == many
    for path in (
        f"/environments/{environment_id}/runs",
        f"/buildings/{building.id}/comparisons",
    ):
        assert len((await read(f"{path}?skip=200&limit=100")).rows) == many - 200

    assets = await read(f"/assets?building_id={building.id}&limit=100")
    assert len(assets.rows) == 100
    assert assets.headers["X-Total-Count"] == str(many)
