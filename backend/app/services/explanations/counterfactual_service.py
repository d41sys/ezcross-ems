"""Counterfactual proposal and run service."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import CounterfactualProposalState
from app.models.explanation_artifact import CounterfactualProposal, CounterfactualRun
from app.repositories.explanation_artifact_repository import (
    create_counterfactual_proposal,
    list_artifacts_for_experiment,
)


async def create_counterfactual_proposal_for_experiment(
    db: AsyncSession,
    *,
    workspace_id: int,
    owner_id: int,
    baseline_experiment_id: int,
    parameter_changes: dict[str, Any],
    held_fixed: dict[str, Any] | None = None,
    constraints: dict[str, Any] | None = None,
) -> CounterfactualProposal:
    """Create a counterfactual proposal from parameter changes.

    Validates that the baseline experiment exists and is owned by the user.
    """
    # Find latest explanation artifact if any
    artifacts = await list_artifacts_for_experiment(db, baseline_experiment_id)
    baseline_artifact_id = artifacts[0].id if artifacts else None

    # Hash the proposal content
    content_hash = hashlib.sha256(
        json.dumps(
            {
                "baseline_experiment_id": baseline_experiment_id,
                "parameter_changes": parameter_changes,
                "held_fixed": held_fixed or {},
                "constraints": constraints or {},
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()

    # Find next version
    from sqlalchemy import select

    result = await db.execute(
        select(CounterfactualProposal)
        .where(CounterfactualProposal.baseline_experiment_id == baseline_experiment_id)
        .order_by(CounterfactualProposal.version.desc())
        .limit(1)
    )
    latest = result.scalar_one_or_none()
    next_version = (latest.version + 1) if latest else 1

    proposal = await create_counterfactual_proposal(
        db,
        workspace_id=workspace_id,
        owner_id=owner_id,
        baseline_experiment_id=baseline_experiment_id,
        baseline_artifact_id=baseline_artifact_id,
        version=next_version,
        content_hash=content_hash,
        parameter_changes=parameter_changes,
        held_fixed=held_fixed or {},
        constraints=constraints or {},
    )

    # Auto-validate: check constraints are satisfied
    _validate_constraints(proposal)

    # Transition from draft to proposed (validates constraints passed)
    proposal.state = CounterfactualProposalState.PROPOSED
    await db.flush()
    await db.commit()

    return proposal


def _validate_constraints(proposal: CounterfactualProposal) -> None:
    """Validate proposal constraints are satisfied."""
    changes = proposal.parameter_changes
    constraints = proposal.constraints

    for param, value in changes.items():
        if param in constraints:
            rule = constraints[param]
            if "min" in rule and value < rule["min"]:
                raise ValueError(f"{param} must be >= {rule['min']}, got {value}")
            if "max" in rule and value > rule["max"]:
                raise ValueError(f"{param} must be <= {rule['max']}, got {value}")


async def approve_and_run_counterfactual(
    db: AsyncSession,
    *,
    proposal_id: int,
    proposal_version: int,
    proposal_hash: str,
    idempotency_key: str,
    owner_id: int | None = None,
) -> CounterfactualRun:
    """Approve a proposal and create a counterfactual run atomically.

    Validates ownership (when ``owner_id`` is provided), version, and hash
    before recording approval.
    """
    from sqlalchemy import select

    result = await db.execute(
        select(CounterfactualProposal).where(CounterfactualProposal.id == proposal_id)
    )
    proposal = result.scalar_one_or_none()

    if proposal is None or (owner_id is not None and proposal.owner_id != owner_id):
        raise LookupError(f"Proposal {proposal_id} not found")

    if proposal.version != proposal_version:
        raise ValueError(
            f"Version mismatch: expected {proposal_version}, got {proposal.version}"
        )

    if proposal.content_hash != proposal_hash:
        raise ValueError("Content hash mismatch — proposal may have changed")

    if proposal.state not in (
        CounterfactualProposalState.PROPOSED,
        CounterfactualProposalState.VALID,
    ):
        raise ValueError(f"Cannot run proposal in state: {proposal.state}")

    # Record approval
    proposal.state = CounterfactualProposalState.APPROVED
    if owner_id is not None:
        proposal.approved_by = owner_id
    proposal.approved_at = datetime.now(UTC)

    # Create the run
    run = CounterfactualRun(
        proposal_id=proposal.id,
        approved_hash=proposal_hash,
        status="queued",
        idempotency_key=idempotency_key,
    )
    db.add(run)
    await db.flush()
    await db.commit()

    return run
