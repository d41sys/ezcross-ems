"""Integration tests for experiment-scoped explanation endpoints and auto-dispatch."""

from __future__ import annotations

import uuid
from unittest.mock import patch

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.dataset import Dataset
from app.models.enums import DatasetCategory, ExperimentStatus, FileType, WorkspaceRole
from app.models.experiment import Experiment
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMember


async def _setup_workspace(db: AsyncSession, user: User) -> Workspace:
    """Ensure a workspace exists for the user and return it."""
    ws = Workspace(
        name=f"Test WS {uuid.uuid4().hex[:6]}",
        slug=f"ws-{uuid.uuid4().hex[:8]}",
        owner_id=user.id,
    )
    db.add(ws)
    await db.flush()

    member = WorkspaceMember(
        workspace_id=ws.id,
        user_id=user.id,
        role=WorkspaceRole.OWNER,
    )
    db.add(member)
    await db.flush()
    return ws


async def _create_test_experiment(
    db: AsyncSession,
    user: User,
    workspace: Workspace,
    with_results: bool = True,
) -> Experiment:
    exp = Experiment(
        name="Forecasting Test Exp",
        workspace_id=workspace.id,
        environment_id=None,
        engine_id="ezcross",
        service="forecasting",
        created_by=user.id,
        algorithm_ids=["tide"],
        kpi_ids=["rmse"],
        status=ExperimentStatus.COMPLETED,
        target_column="Realisatie [kWh]",
        results={
            "forecastRows": [
                {
                    "t": "2026-05-01T00:00:00Z",
                    "hour": 0,
                    "day": 0,
                    "actual": 20.0,
                    "forecasted": 22.0,
                    "error": 2.0,
                    "p10": 18.0,
                    "p50": 22.0,
                    "p90": 26.0,
                    "temperature_2m": 15.0,
                    "precipitation": 0.1,
                },
                {
                    "t": "2026-05-01T01:00:00Z",
                    "hour": 1,
                    "day": 0,
                    "actual": 25.0,
                    "forecasted": 27.0,
                    "error": 2.0,
                    "p10": 23.0,
                    "p50": 27.0,
                    "p90": 31.0,
                    "temperature_2m": 18.0,
                    "precipitation": 0.0,
                },
            ],
            "forecastConfig": {
                "dataset": "data_with_avg_weather_openmeteo",
                "modelId": "innova-tide-load-v1",
                "covariateColumns": ["temperature_2m", "precipitation"],
            },
        }
        if with_results
        else None,
    )
    db.add(exp)
    await db.commit()
    await db.refresh(exp)
    return exp


@pytest.mark.asyncio
async def test_trigger_explanation_endpoint_and_fetch_blocks(
    auth_client: AsyncClient, db: AsyncSession
) -> None:
    """Test POST trigger, GET list, and GET block endpoints for explanations."""
    result = await db.execute(select(User).limit(1))
    user = result.scalar_one()

    ws = await _setup_workspace(db, user)
    exp = await _create_test_experiment(db, user, ws, with_results=True)

    # 1. Trigger explanation
    resp = await auth_client.post(f"/api/v1/experiments/{exp.id}/explanations")
    assert resp.status_code == 201
    data = resp.json()
    assert data["status"] == "ready"
    artifact_id = data["artifact_id"]
    assert data["version"] == 1

    # 2. List explanations
    list_resp = await auth_client.get(f"/api/v1/experiments/{exp.id}/explanations")
    assert list_resp.status_code == 200
    artifacts = list_resp.json()
    assert len(artifacts) >= 1
    assert artifacts[0]["id"] == artifact_id
    assert artifacts[0]["status"] == "ready"

    # 3. Fetch specific blocks
    for block_id in (
        "residuals",
        "uncertainty",
        "driver_ranking",
        "feature_time_attribution",
    ):
        block_resp = await auth_client.get(
            f"/api/v1/explanation-artifacts/{artifact_id}/blocks/{block_id}"
        )
        assert block_resp.status_code == 200
        block_data = block_resp.json()
        assert block_data["block_id"] == block_id
        assert block_data["inline_payload"] is not None

    # 4. Trigger with force=True -> version 2
    force_resp = await auth_client.post(
        f"/api/v1/experiments/{exp.id}/explanations", json={"force": True}
    )
    assert force_resp.status_code == 201
    force_data = force_resp.json()
    assert force_data["version"] == 2


def test_dispatch_auto_explanation_helper() -> None:
    """_dispatch_auto_explanation helper must enqueue the Celery task."""
    from app.services.experiment_runner import _dispatch_auto_explanation

    with patch(
        "app.tasks.explanation_artifact_task.generate_explanation_task.delay"
    ) as mock_delay:
        _dispatch_auto_explanation(
            experiment_id=42,
            workspace_id=2,
            owner_id=7,
            service="forecasting",
            target="load",
        )
        mock_delay.assert_called_once_with(42, 2, 7, "forecasting", "load")


@pytest.mark.asyncio
async def test_runner_auto_dispatches_explanation_task_on_completion(
    db: AsyncSession,
) -> None:
    """Forecasting completion in run_experiment must dispatch explanation task."""
    user = User(
        email=f"runner-{uuid.uuid4().hex[:6]}@test.com",
        name="Runner Test",
        password_hash="fake",
    )
    db.add(user)
    await db.flush()

    ws = await _setup_workspace(db, user)

    dataset = Dataset(
        name="test_runner_ds",
        workspace_id=ws.id,
        file_type=FileType.CSV,
        category=DatasetCategory.DEMAND,
        file_path="test.csv",
        file_size_bytes=100,
        row_count=10,
        metadata_={"columns": ["Realisatie [kWh]"]},
        uploaded_by=user.id,
    )
    db.add(dataset)
    await db.flush()

    exp = Experiment(
        name="Auto Dispatch Exp",
        workspace_id=ws.id,
        environment_id=None,
        engine_id="ezcross",
        service="forecasting",
        created_by=user.id,
        dataset_id=dataset.id,
        algorithm_ids=["tide"],
        kpi_ids=["rmse"],
        status=ExperimentStatus.QUEUED,
        target_column="Realisatie [kWh]",
    )
    db.add(exp)
    await db.commit()
    await db.refresh(exp)

    mock_forecast_results = {
        "forecastRows": [
            {
                "t": "2026-05-01T00:00:00Z",
                "hour": 0,
                "actual": 10.0,
                "forecasted": 10.5,
                "error": 0.5,
            }
        ],
        "forecastConfig": {"dataset": "test"},
    }

    with (
        patch(
            "app.services.experiment_runner._run_dataset_forecast",
            return_value=mock_forecast_results,
        ),
        patch(
            "app.services.experiment_runner._dispatch_auto_explanation"
        ) as mock_dispatch,
    ):
        from app.services.experiment_runner import run_experiment

        await run_experiment(exp.id, db)

        assert mock_dispatch.called
        mock_dispatch.assert_called_once_with(
            experiment_id=exp.id,
            workspace_id=ws.id,
            owner_id=user.id,
            service="forecasting",
            target="Realisatie [kWh]",
        )
