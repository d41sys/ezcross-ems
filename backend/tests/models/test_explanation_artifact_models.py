"""Tests for explanation artifact models — unique constraints and relationships."""

from __future__ import annotations

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import (
    ExperimentStatus,
    ExplanationArtifactStatus,
)
from app.models.experiment import Experiment
from app.models.explanation_artifact import (
    CounterfactualProposal,
    CounterfactualRun,
    ExplanationArtifact,
    ExplanationBlock,
)
from app.models.user import User
from app.models.workspace import Workspace


async def _create_user(db: AsyncSession, email: str) -> User:
    user = User(email=email, name="Test", password_hash="fake")
    db.add(user)
    await db.flush()
    return user


async def _create_workspace(db: AsyncSession, owner: User, slug: str) -> Workspace:
    ws = Workspace(name="Test WS", slug=slug, owner_id=owner.id)
    db.add(ws)
    await db.flush()
    return ws


async def _create_experiment(db: AsyncSession, owner: User) -> Experiment:
    exp = Experiment(
        name="Test Exp",
        environment_id=None,
        engine_id="ezcross",
        service="forecasting",
        created_by=owner.id,
        algorithm_ids=["tide"],
        kpi_ids=["rmse"],
        status=ExperimentStatus.COMPLETED,
    )
    db.add(exp)
    await db.flush()
    return exp


@pytest.mark.asyncio
async def test_artifact_version_unique_per_experiment(db: AsyncSession) -> None:
    owner = await _create_user(db, "owner@test.com")
    ws = await _create_workspace(db, owner, "ws-1")
    exp = await _create_experiment(db, owner)

    a1 = ExplanationArtifact(
        experiment_id=exp.id,
        workspace_id=ws.id,
        owner_id=owner.id,
        version=1,
        workload="forecasting",
        target="load_kw",
        provider="temporal_perturbation",
        method_version="1.0",
    )
    db.add(a1)
    await db.flush()

    a2 = ExplanationArtifact(
        experiment_id=exp.id,
        workspace_id=ws.id,
        owner_id=owner.id,
        version=1,
        workload="forecasting",
        target="load_kw",
        provider="temporal_perturbation",
        method_version="1.0",
    )
    db.add(a2)
    with pytest.raises(IntegrityError):
        await db.flush()
    await db.rollback()


@pytest.mark.asyncio
async def test_block_id_unique_per_artifact(db: AsyncSession) -> None:
    owner = await _create_user(db, "owner@test.com")
    ws = await _create_workspace(db, owner, "ws-2")
    exp = await _create_experiment(db, owner)

    artifact = ExplanationArtifact(
        experiment_id=exp.id,
        workspace_id=ws.id,
        owner_id=owner.id,
        version=1,
        workload="forecasting",
        target="load_kw",
        provider="temporal_perturbation",
        method_version="1.0",
    )
    db.add(artifact)
    await db.flush()

    b1 = ExplanationBlock(
        artifact_id=artifact.id,
        block_id="drivers",
        kind="driver_ranking",
        method="perturbation",
        method_version="1.0",
        target="load_kw",
        units="kW",
        scope="global",
    )
    db.add(b1)
    await db.flush()

    b2 = ExplanationBlock(
        artifact_id=artifact.id,
        block_id="drivers",
        kind="driver_ranking",
        method="perturbation",
        method_version="1.0",
        target="load_kw",
        units="kW",
        scope="global",
    )
    db.add(b2)
    with pytest.raises(IntegrityError):
        await db.flush()
    await db.rollback()


@pytest.mark.asyncio
async def test_artifact_has_workspace_and_owner(db: AsyncSession) -> None:
    owner = await _create_user(db, "owner@test.com")
    ws = await _create_workspace(db, owner, "ws-3")
    exp = await _create_experiment(db, owner)

    artifact = ExplanationArtifact(
        experiment_id=exp.id,
        workspace_id=ws.id,
        owner_id=owner.id,
        version=1,
        workload="forecasting",
        target="load_kw",
        provider="temporal_perturbation",
        method_version="1.0",
    )
    db.add(artifact)
    await db.flush()
    assert artifact.workspace_id == ws.id
    assert artifact.owner_id == owner.id
    assert artifact.status == ExplanationArtifactStatus.QUEUED


@pytest.mark.asyncio
async def test_counterfactual_proposal_version_unique(db: AsyncSession) -> None:
    owner = await _create_user(db, "owner@test.com")
    ws = await _create_workspace(db, owner, "ws-4")
    exp = await _create_experiment(db, owner)

    p1 = CounterfactualProposal(
        workspace_id=ws.id,
        owner_id=owner.id,
        baseline_experiment_id=exp.id,
        version=1,
        content_hash="abc",
        parameter_changes={"battery_capacity": 20},
    )
    db.add(p1)
    await db.flush()

    p2 = CounterfactualProposal(
        workspace_id=ws.id,
        owner_id=owner.id,
        baseline_experiment_id=exp.id,
        version=1,
        content_hash="def",
        parameter_changes={"battery_capacity": 30},
    )
    db.add(p2)
    with pytest.raises(IntegrityError):
        await db.flush()
    await db.rollback()


@pytest.mark.asyncio
async def test_counterfactual_run_idempotency_unique(db: AsyncSession) -> None:
    owner = await _create_user(db, "owner@test.com")
    ws = await _create_workspace(db, owner, "ws-5")
    exp = await _create_experiment(db, owner)

    proposal = CounterfactualProposal(
        workspace_id=ws.id,
        owner_id=owner.id,
        baseline_experiment_id=exp.id,
        version=1,
        content_hash="abc",
        parameter_changes={},
    )
    db.add(proposal)
    await db.flush()

    r1 = CounterfactualRun(
        proposal_id=proposal.id,
        approved_hash="abc",
        idempotency_key="key-1",
    )
    db.add(r1)
    await db.flush()

    r2 = CounterfactualRun(
        proposal_id=proposal.id,
        approved_hash="abc",
        idempotency_key="key-1",
    )
    db.add(r2)
    with pytest.raises(IntegrityError):
        await db.flush()
    await db.rollback()
