"""Experiment-scoped explanation and counterfactual endpoints."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.user import User
from app.repositories.experiment_repository import get_experiment
from app.schemas.explanation_artifact import (
    ArtifactResponse,
    BlockResponse,
    CounterfactualProposalCreate,
    CounterfactualProposalResponse,
    CounterfactualRunRequest,
    CounterfactualRunResponse,
)
from app.services.explanations.counterfactual_service import (
    check_counterfactual_approval,
    create_counterfactual_proposal_for_experiment,
)
from app.services.explanations.service import (
    generate_explanation,
    resolve_explanation_workspace,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["experiment-explanations"])


class TriggerExplanationRequest(BaseModel):
    force: bool = False


# ── Explanation jobs ──────────────────────────────────────────────────────────


@router.post(
    "/experiments/{experiment_id}/explanations",
    status_code=status.HTTP_201_CREATED,
)
async def trigger_explanation(
    experiment_id: int,
    body: TriggerExplanationRequest | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Trigger explanation generation for a completed experiment."""
    exp = await get_experiment(db, experiment_id)
    if exp is None or exp.created_by != current_user.id:
        raise HTTPException(status_code=404, detail="Experiment not found")

    workspace_id = await resolve_explanation_workspace(
        db, exp.workspace_id, current_user.id
    )
    if workspace_id is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Join or create a workspace before generating explanations",
        )

    force = body.force if body else False
    result = await generate_explanation(
        db,
        experiment_id=experiment_id,
        workspace_id=workspace_id,
        owner_id=current_user.id,
        workload=exp.service,
        target=exp.target_column or "default",
        force=force,
    )
    return result


@router.get(
    "/experiments/{experiment_id}/explanations",
    response_model=list[ArtifactResponse],
)
async def list_explanations(
    experiment_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[ArtifactResponse]:
    """List explanation artifacts for an experiment."""
    from app.repositories.explanation_artifact_repository import (
        list_artifacts_for_experiment,
    )

    exp = await get_experiment(db, experiment_id)
    if exp is None or exp.created_by != current_user.id:
        raise HTTPException(status_code=404, detail="Experiment not found")

    artifacts = await list_artifacts_for_experiment(db, experiment_id)
    return [ArtifactResponse.model_validate(a) for a in artifacts]


@router.get(
    "/explanation-artifacts/{artifact_id}",
    response_model=ArtifactResponse,
)
async def get_artifact(
    artifact_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ArtifactResponse:
    from app.repositories.explanation_artifact_repository import (
        get_artifact as get_artifact_repo,
    )

    artifact = await get_artifact_repo(db, artifact_id, current_user.id)
    if artifact is None:
        raise HTTPException(status_code=404, detail="Artifact not found")
    return ArtifactResponse.model_validate(artifact)


@router.get(
    "/explanation-artifacts/{artifact_id}/blocks",
    response_model=list[BlockResponse],
)
async def list_artifact_blocks(
    artifact_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[BlockResponse]:
    """List all evidence blocks stored for an explanation artifact."""
    from app.repositories.explanation_artifact_repository import (
        get_artifact as get_artifact_repo,
    )
    from app.repositories.explanation_artifact_repository import (
        list_blocks as list_blocks_repo,
    )

    artifact = await get_artifact_repo(db, artifact_id, current_user.id)
    if artifact is None:
        raise HTTPException(status_code=404, detail="Artifact not found")

    blocks = await list_blocks_repo(db, artifact_id)
    return [BlockResponse.model_validate(b) for b in blocks]


@router.get(
    "/explanation-artifacts/{artifact_id}/blocks/{block_id}",
    response_model=BlockResponse,
)
async def get_block(
    artifact_id: int,
    block_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> BlockResponse:
    from app.repositories.explanation_artifact_repository import (
        get_artifact as get_artifact_repo,
    )
    from app.repositories.explanation_artifact_repository import (
        get_block as get_block_repo,
    )

    artifact = await get_artifact_repo(db, artifact_id, current_user.id)
    if artifact is None:
        raise HTTPException(status_code=404, detail="Artifact not found")

    block = await get_block_repo(db, artifact_id, block_id)
    if block is None:
        raise HTTPException(status_code=404, detail="Block not found")
    return BlockResponse.model_validate(block)


# ── Counterfactual proposals ──────────────────────────────────────────────────


@router.post(
    "/experiments/{experiment_id}/counterfactual-proposals",
    status_code=status.HTTP_201_CREATED,
    response_model=CounterfactualProposalResponse,
)
async def create_counterfactual(
    experiment_id: int,
    payload: CounterfactualProposalCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> CounterfactualProposalResponse:
    """Create a counterfactual proposal from parameter changes."""
    exp = await get_experiment(db, experiment_id)
    if exp is None or exp.created_by != current_user.id:
        raise HTTPException(status_code=404, detail="Experiment not found")

    workspace_id = await resolve_explanation_workspace(
        db, exp.workspace_id, current_user.id
    )
    if workspace_id is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Join or create a workspace before proposing counterfactuals",
        )

    try:
        proposal = await create_counterfactual_proposal_for_experiment(
            db,
            workspace_id=workspace_id,
            owner_id=current_user.id,
            baseline_experiment_id=experiment_id,
            parameter_changes=payload.parameter_changes,
            held_fixed=payload.held_fixed,
            constraints=payload.constraints,
        )
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(e),
        )
    return CounterfactualProposalResponse.model_validate(proposal)


@router.post(
    "/counterfactual-proposals/{proposal_id}/run",
    response_model=CounterfactualRunResponse,
    status_code=status.HTTP_201_CREATED,
)
async def run_counterfactual(
    proposal_id: int,
    payload: CounterfactualRunRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> CounterfactualRunResponse:
    """Answer 501: no worker can run a proposal yet. The proposal stays as it is."""
    try:
        await check_counterfactual_approval(
            db,
            proposal_id=proposal_id,
            proposal_version=payload.proposal_version,
            proposal_hash=payload.proposal_hash,
            owner_id=current_user.id,
        )
    except LookupError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Proposal not found",
        )
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(e),
        )
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail="Running a counterfactual proposal is not supported yet.",
    )
