"""Tests for explanation job orchestration."""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import ExperimentStatus
from app.models.experiment import Experiment
from app.models.user import User
from app.models.workspace import Workspace
from app.services.explanations.service import (
    generate_explanation,
    resolve_explanation_workspace,
)


async def _setup(
    db: AsyncSession, suffix: str = "0"
) -> tuple[User, Workspace, Experiment]:
    import uuid

    from app.models.enums import WorkspaceRole
    from app.models.workspace import WorkspaceMember

    user = User(
        email=f"expl-{suffix}-{uuid.uuid4().hex[:6]}@test.com",
        name="Test",
        password_hash="fake",
    )
    db.add(user)
    await db.flush()

    ws = Workspace(
        name=f"Test WS {suffix}",
        slug=f"expl-ws-{suffix}-{uuid.uuid4().hex[:6]}",
        owner_id=user.id,
    )
    db.add(ws)
    await db.flush()

    member = WorkspaceMember(
        workspace_id=ws.id, user_id=user.id, role=WorkspaceRole.OWNER
    )
    db.add(member)
    await db.flush()

    exp = Experiment(
        name="Test",
        environment_id=None,
        engine_id="ezcross",
        service="forecasting",
        created_by=user.id,
        algorithm_ids=["tide"],
        kpi_ids=["rmse"],
        status=ExperimentStatus.COMPLETED,
        target_column="load_kw",
    )
    db.add(exp)
    await db.flush()
    await db.commit()

    return user, ws, exp


@pytest.mark.asyncio
async def test_workspace_less_experiment_resolves_to_owner_workspace(
    db: AsyncSession,
) -> None:
    """Experiments without a workspace must not fall back to a hard-coded id."""
    user, ws, exp = await _setup(db, suffix="ws")
    assert exp.workspace_id is None
    assert await resolve_explanation_workspace(db, None, user.id) == ws.id
    assert await resolve_explanation_workspace(db, 999_999, user.id) == 999_999


@pytest.mark.asyncio
async def test_owner_without_workspace_resolves_to_none(db: AsyncSession) -> None:
    import uuid

    loner = User(
        email=f"expl-loner-{uuid.uuid4().hex[:6]}@test.com",
        name="Loner",
        password_hash="fake",
    )
    db.add(loner)
    await db.flush()
    assert await resolve_explanation_workspace(db, None, loner.id) is None


@pytest.mark.asyncio
async def test_generate_forecasting_explanation(db: AsyncSession) -> None:
    user, ws, exp = await _setup(db)
    result = await generate_explanation(
        db, exp.id, ws.id, user.id, "forecasting", "load_kw"
    )
    assert result["status"] == "ready"
    assert result["artifact_id"] is not None


@pytest.mark.asyncio
async def test_generate_optimisation_explanation(db: AsyncSession) -> None:
    user, ws, exp = await _setup(db)
    result = await generate_explanation(
        db, exp.id, ws.id, user.id, "optimisation", "cost"
    )
    assert result["status"] == "ready"


@pytest.mark.asyncio
async def test_reuse_existing_artifact(db: AsyncSession) -> None:
    user, ws, exp = await _setup(db)
    r1 = await generate_explanation(
        db, exp.id, ws.id, user.id, "forecasting", "load_kw"
    )
    r2 = await generate_explanation(
        db, exp.id, ws.id, user.id, "forecasting", "load_kw"
    )
    assert r2["artifact_id"] == r1["artifact_id"]
    assert r2["version"] == r1["version"]


@pytest.mark.asyncio
async def test_force_creates_new_version(db: AsyncSession) -> None:
    user, ws, exp = await _setup(db)
    r1 = await generate_explanation(
        db, exp.id, ws.id, user.id, "forecasting", "load_kw"
    )
    r2 = await generate_explanation(
        db, exp.id, ws.id, user.id, "forecasting", "load_kw", force=True
    )
    assert r2["version"] == r1["version"] + 1


@pytest.mark.asyncio
async def test_generate_forecasting_explanation_with_results(db: AsyncSession) -> None:
    user, ws, exp = await _setup(db, suffix="res")
    exp.results = {
        "forecastRows": [
            {
                "t": "2026-05-01T00:00:00Z",
                "hour": 0,
                "day": 0,
                "actual": 10.0,
                "forecasted": 11.0,
                "error": 1.0,
                "p10": 9.0,
                "p50": 11.0,
                "p90": 13.0,
                "temperature_2m": 15.0,
            },
            {
                "t": "2026-05-01T01:00:00Z",
                "hour": 1,
                "day": 0,
                "actual": 12.0,
                "forecasted": 13.0,
                "error": 1.0,
                "p10": 11.0,
                "p50": 13.0,
                "p90": 15.0,
                "temperature_2m": 16.0,
            },
        ],
        "forecastConfig": {
            "dataset": "data_with_avg_weather_openmeteo",
            "modelId": "innova-tide-load-v1",
            "covariateColumns": ["temperature_2m"],
        },
    }
    await db.commit()

    result = await generate_explanation(
        db, exp.id, ws.id, user.id, "forecasting", "load_kw"
    )
    assert result["status"] == "ready"

    from app.repositories.explanation_artifact_repository import list_blocks

    blocks = await list_blocks(db, result["artifact_id"])
    assert len(blocks) == 5
    block_kinds = {b.kind for b in blocks}
    assert block_kinds == {
        "residuals",
        "uncertainty",
        "driver_ranking",
        "feature_time_attribution",
        "sensitivity",
    }
    residuals_block = next(b for b in blocks if b.kind == "residuals")
    assert len(residuals_block.inline_payload["series"]) == 2
    assert residuals_block.inline_payload["summary"]["mae"] == 1.0
