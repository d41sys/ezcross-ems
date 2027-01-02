"""Tests for counterfactual proposal and run service."""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import (
    CounterfactualProposalState,
    ExperimentStatus,
)
from app.models.experiment import Experiment
from app.models.explanation_artifact import (
    CounterfactualProposal,
)
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMember


async def _setup(db: AsyncSession) -> tuple[User, Workspace, Experiment]:
    import uuid

    from app.models.enums import WorkspaceRole

    user = User(
        email=f"cf-{uuid.uuid4().hex[:6]}@test.com", name="Test", password_hash="fake"
    )
    db.add(user)
    await db.flush()

    ws = Workspace(
        name=f"CF WS {uuid.uuid4().hex[:6]}",
        slug=f"cf-ws-{uuid.uuid4().hex[:6]}",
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
        name="CF Test",
        environment_id=None,
        engine_id="ezcross",
        service="optimisation",
        created_by=user.id,
        algorithm_ids=["cplex"],
        kpi_ids=["total_cost_eur"],
        status=ExperimentStatus.COMPLETED,
    )
    db.add(exp)
    await db.flush()
    await db.commit()
    return user, ws, exp


@pytest.mark.asyncio
async def test_create_proposal(db: AsyncSession) -> None:
    user, ws, exp = await _setup(db)

    from app.services.explanations.counterfactual_service import (
        create_counterfactual_proposal_for_experiment,
    )

    proposal = await create_counterfactual_proposal_for_experiment(
        db,
        workspace_id=ws.id,
        owner_id=user.id,
        baseline_experiment_id=exp.id,
        parameter_changes={"battery_capacity": 20},
        held_fixed={"inverter_power": 5},
        constraints={"battery_capacity": {"min": 5, "max": 50}},
    )

    assert proposal.id is not None
    assert proposal.version == 1
    assert proposal.content_hash  # non-empty
    assert proposal.state == CounterfactualProposalState.PROPOSED
    assert proposal.parameter_changes == {"battery_capacity": 20}


@pytest.mark.asyncio
async def test_create_second_proposal_increments_version(db: AsyncSession) -> None:
    user, ws, exp = await _setup(db)

    from app.services.explanations.counterfactual_service import (
        create_counterfactual_proposal_for_experiment,
    )

    p1 = await create_counterfactual_proposal_for_experiment(
        db,
        workspace_id=ws.id,
        owner_id=user.id,
        baseline_experiment_id=exp.id,
        parameter_changes={"battery_capacity": 20},
    )
    p2 = await create_counterfactual_proposal_for_experiment(
        db,
        workspace_id=ws.id,
        owner_id=user.id,
        baseline_experiment_id=exp.id,
        parameter_changes={"battery_capacity": 30},
    )

    assert p2.version == p1.version + 1


@pytest.mark.asyncio
async def test_rejects_constraint_violation(db: AsyncSession) -> None:
    user, ws, exp = await _setup(db)

    from app.services.explanations.counterfactual_service import (
        create_counterfactual_proposal_for_experiment,
    )

    with pytest.raises(ValueError, match="must be >="):
        await create_counterfactual_proposal_for_experiment(
            db,
            workspace_id=ws.id,
            owner_id=user.id,
            baseline_experiment_id=exp.id,
            parameter_changes={"battery_capacity": 1},
            constraints={"battery_capacity": {"min": 5, "max": 50}},
        )


@pytest.mark.asyncio
async def test_approve_and_run(db: AsyncSession) -> None:
    user, ws, exp = await _setup(db)

    from app.services.explanations.counterfactual_service import (
        approve_and_run_counterfactual,
        create_counterfactual_proposal_for_experiment,
    )

    proposal = await create_counterfactual_proposal_for_experiment(
        db,
        workspace_id=ws.id,
        owner_id=user.id,
        baseline_experiment_id=exp.id,
        parameter_changes={"battery_capacity": 20},
    )

    run = await approve_and_run_counterfactual(
        db,
        proposal_id=proposal.id,
        proposal_version=proposal.version,
        proposal_hash=proposal.content_hash,
        idempotency_key="test-run-1",
    )

    assert run.id is not None
    assert run.status == "queued"
    assert run.idempotency_key == "test-run-1"

    # Proposal should now be approved
    from sqlalchemy import select

    result = await db.execute(
        select(CounterfactualProposal).where(CounterfactualProposal.id == proposal.id)
    )
    refreshed = result.scalar_one()
    assert refreshed.state == CounterfactualProposalState.APPROVED


@pytest.mark.asyncio
async def test_rejects_stale_version(db: AsyncSession) -> None:
    user, ws, exp = await _setup(db)

    from app.services.explanations.counterfactual_service import (
        approve_and_run_counterfactual,
        create_counterfactual_proposal_for_experiment,
    )

    proposal = await create_counterfactual_proposal_for_experiment(
        db,
        workspace_id=ws.id,
        owner_id=user.id,
        baseline_experiment_id=exp.id,
        parameter_changes={"battery_capacity": 20},
    )

    with pytest.raises(ValueError, match="Version mismatch"):
        await approve_and_run_counterfactual(
            db,
            proposal_id=proposal.id,
            proposal_version=99,  # wrong version
            proposal_hash=proposal.content_hash,
            idempotency_key="test-run-2",
        )
