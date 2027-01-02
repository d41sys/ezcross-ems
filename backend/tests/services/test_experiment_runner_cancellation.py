"""Tests for cooperative cancellation in experiment_runner."""

from __future__ import annotations

import uuid
from unittest.mock import patch

import pytest
from ezcross_engine.results import KPIs
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import Asset
from app.models.building import Building
from app.models.dataset import Dataset
from app.models.enums import (
    AssetType,
    BuildingType,
    Country,
    DatasetCategory,
    EnvironmentStatus,
    EnvironmentType,
    ExperimentStatus,
    FileType,
)
from app.models.environment import Environment
from app.models.experiment import Experiment
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMember
from app.services.experiment_runner import run_experiment
from tests.conftest import TestSession


class DummySequences(dict):
    sizes: dict[str, int] = {}


class DummySolution:
    class status:
        value = "optimal"

    kpis = KPIs(
        total_cost_eur=0.0,
        peak_import_kw=0.0,
        grid_import_kwh=0.0,
        grid_export_kwh=0.0,
        pv_generation_kwh=0.0,
        self_consumption_pct=0.0,
        self_sufficiency_pct=0.0,
    )
    scalars: dict[str, float] = {}
    sequences = DummySequences()

    class metadata:
        solver = "dummy_solver"


@pytest.mark.asyncio
async def test_runner_skips_pre_cancelled_experiment(db: AsyncSession) -> None:
    """When an experiment is already CANCELLED at task start, runner exits without running."""
    user = User(
        email=f"precancel-{uuid.uuid4().hex[:6]}@test.com",
        name="Precancel User",
        password_hash="fake",
    )
    db.add(user)
    await db.flush()

    exp = Experiment(
        name="Pre-cancelled Exp",
        engine_id="ezcross",
        service="forecasting",
        created_by=user.id,
        status=ExperimentStatus.CANCELLED,
    )
    db.add(exp)
    await db.commit()
    await db.refresh(exp)

    # Calling run_experiment should immediately return without modifying status or starting
    await run_experiment(exp.id, db)

    await db.refresh(exp)
    assert exp.status == ExperimentStatus.CANCELLED
    assert exp.started_at is None
    assert exp.logs == []


@pytest.mark.asyncio
async def test_runner_stops_at_checkpoint_when_cancelled_mid_run_forecasting(
    db: AsyncSession,
) -> None:
    """Forecasting runner detects CANCELLED at checkpoint, preserves results, and sets completed_at."""
    user = User(
        email=f"cancel-fc-{uuid.uuid4().hex[:6]}@test.com",
        name="Cancel FC User",
        password_hash="fake",
    )
    db.add(user)
    await db.flush()

    ws = Workspace(
        name="FC Cancel WS",
        slug=f"fc-cancel-{uuid.uuid4().hex[:6]}",
        owner_id=user.id,
    )
    db.add(ws)
    await db.flush()
    db.add(WorkspaceMember(workspace_id=ws.id, user_id=user.id, role="OWNER"))

    dataset = Dataset(
        name="test_cancel_fc_ds",
        workspace_id=ws.id,
        file_type=FileType.CSV,
        category=DatasetCategory.DEMAND,
        file_path="dummy.csv",
        file_size_bytes=100,
        row_count=10,
        uploaded_by=user.id,
    )
    db.add(dataset)
    await db.flush()

    exp = Experiment(
        name="Cancel Forecasting Exp",
        workspace_id=ws.id,
        engine_id="ezcross",
        service="forecasting",
        created_by=user.id,
        dataset_id=dataset.id,
        algorithm_ids=["tide"],
        kpi_ids=["rmse"],
        status=ExperimentStatus.QUEUED,
        target_column="load",
    )
    db.add(exp)
    await db.commit()
    await db.refresh(exp)

    mock_forecast_results = {
        "forecastRows": [
            {"t": "2026-05-01T00:00:00Z", "actual": 10.0, "forecasted": 10.5}
        ],
        "forecastConfig": {"dataset": "test"},
    }

    def _mock_run_dataset_forecast(*args, **kwargs):
        import asyncio
        import concurrent.futures

        def _worker():
            async def _flip():
                async with TestSession() as session:
                    await session.execute(
                        update(Experiment)
                        .where(Experiment.id == exp.id)
                        .values(status=ExperimentStatus.CANCELLED)
                    )
                    await session.commit()

            asyncio.run(_flip())

        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(_worker).result()
        return mock_forecast_results

    with (
        patch(
            "app.services.experiment_runner._run_dataset_forecast",
            side_effect=_mock_run_dataset_forecast,
        ),
        patch(
            "app.services.experiment_runner._dispatch_auto_explanation"
        ) as mock_dispatch,
    ):
        await run_experiment(exp.id, db)

        assert not mock_dispatch.called

    await db.refresh(exp)
    assert exp.status == ExperimentStatus.CANCELLED
    assert exp.completed_at is not None
    assert exp.results == mock_forecast_results


@pytest.mark.asyncio
async def test_runner_stops_at_checkpoint_when_cancelled_mid_run_optimization(
    db: AsyncSession,
) -> None:
    """Optimization runner stops between algorithms, saves partial results, and stays CANCELLED."""
    user = User(
        email=f"cancel-opt-{uuid.uuid4().hex[:6]}@test.com",
        name="Cancel Opt User",
        password_hash="fake",
    )
    db.add(user)
    await db.flush()

    env = Environment(
        name="Cancel Env",
        user_id=user.id,
        country=Country.NL,
        environment_type=EnvironmentType.BUILDING,
        status=EnvironmentStatus.PUBLISHED,
        metadata_={"asset_files": {}},
    )
    db.add(env)
    await db.flush()

    bld = Building(
        environment_id=env.id,
        name="Bld 1",
        building_type=BuildingType.OFFICE,
        floor_area_m2=150.0,
    )
    db.add(bld)
    await db.flush()

    asset = Asset(
        environment_id=env.id,
        building_id=bld.id,
        name="PV 1",
        asset_type=AssetType.SOLAR_PV,
        capacity_kw=10.0,
    )
    db.add(asset)
    await db.flush()

    exp = Experiment(
        name="Cancel Optimization Exp",
        environment_id=env.id,
        engine_id="ezcross",
        service="optimisation",
        created_by=user.id,
        algorithm_ids=["rule_based", "rbc_baseline"],
        kpi_ids=["total_cost"],
        status=ExperimentStatus.QUEUED,
    )
    db.add(exp)
    await db.commit()
    await db.refresh(exp)

    executed_algorithms: list[str] = []

    def _mock_run_optimization(scenario, algorithm=None):
        executed_algorithms.append(algorithm)
        import asyncio
        import concurrent.futures

        def _worker():
            async def _flip():
                async with TestSession() as session:
                    await session.execute(
                        update(Experiment)
                        .where(Experiment.id == exp.id)
                        .values(status=ExperimentStatus.CANCELLED)
                    )
                    await session.commit()

            asyncio.run(_flip())

        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(_worker).result()
        return DummySolution()

    with patch(
        "app.services.experiment_runner.run_optimization",
        side_effect=_mock_run_optimization,
    ):
        await run_experiment(exp.id, db)

    await db.refresh(exp)
    # The first algorithm ran, but the second was skipped due to cancellation checkpoint
    assert executed_algorithms == ["rule_based"]
    assert exp.status == ExperimentStatus.CANCELLED
    assert exp.completed_at is not None
    assert exp.results is not None
    assert "rule_based" in exp.results["perAlgorithm"]
    assert "rbc_baseline" not in exp.results["perAlgorithm"]


@pytest.mark.asyncio
async def test_late_cancel_is_not_overwritten_by_completion(db: AsyncSession) -> None:
    """A cancel landing after the runner's last checkpoint keeps CANCELLED.

    The runner holds one Experiment object loaded as RUNNING; another session
    cancels the row; the runner's final COMPLETED write must not win.
    """
    from app.repositories.experiment_repository import update_experiment_status

    user = User(
        email=f"late-{uuid.uuid4().hex[:6]}@test.com", name="Late", password_hash="fake"
    )
    db.add(user)
    await db.flush()
    exp = Experiment(
        name="Late cancel",
        engine_id="ezcross",
        service="forecasting",
        created_by=user.id,
        status=ExperimentStatus.RUNNING,
    )
    db.add(exp)
    await db.commit()
    await db.refresh(exp)

    async with TestSession() as other:
        await other.execute(
            update(Experiment)
            .where(Experiment.id == exp.id)
            .values(status=ExperimentStatus.CANCELLED)
        )
        await other.commit()

    assert (
        exp.status == ExperimentStatus.RUNNING
    )  # stale in-memory copy, as in the runner
    await update_experiment_status(db, exp, ExperimentStatus.COMPLETED)

    await db.refresh(exp)
    assert exp.status == ExperimentStatus.CANCELLED
    assert exp.completed_at is not None
