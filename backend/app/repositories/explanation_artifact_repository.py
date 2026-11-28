"""Scoped repository for explanation artifact records."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.explanation_artifact import (
    CounterfactualProposal,
    ExplanationArtifact,
    ExplanationBlock,
)


async def get_artifact(
    db: AsyncSession, artifact_id: int, user_id: int
) -> ExplanationArtifact | None:
    result = await db.execute(
        select(ExplanationArtifact).where(
            ExplanationArtifact.id == artifact_id,
            ExplanationArtifact.owner_id == user_id,
        )
    )
    return result.scalar_one_or_none()


async def get_artifact_for_experiment(
    db: AsyncSession, experiment_id: int, version: int | None = None
) -> ExplanationArtifact | None:
    stmt = select(ExplanationArtifact).where(
        ExplanationArtifact.experiment_id == experiment_id,
    )
    if version is not None:
        stmt = stmt.where(ExplanationArtifact.version == version)
    else:
        stmt = stmt.order_by(ExplanationArtifact.version.desc()).limit(1)
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def list_artifacts_for_experiment(
    db: AsyncSession, experiment_id: int
) -> list[ExplanationArtifact]:
    result = await db.execute(
        select(ExplanationArtifact)
        .where(ExplanationArtifact.experiment_id == experiment_id)
        .order_by(ExplanationArtifact.version.desc())
    )
    return list(result.scalars().all())


async def create_artifact(
    db: AsyncSession,
    experiment_id: int,
    workspace_id: int,
    owner_id: int,
    workload: str,
    target: str,
    provider: str,
    method_version: str,
    version: int = 1,
    **kwargs: Any,
) -> ExplanationArtifact:
    artifact = ExplanationArtifact(
        experiment_id=experiment_id,
        workspace_id=workspace_id,
        owner_id=owner_id,
        version=version,
        workload=workload,
        target=target,
        provider=provider,
        method_version=method_version,
        **kwargs,
    )
    db.add(artifact)
    await db.flush()
    return artifact


async def create_block(
    db: AsyncSession,
    artifact_id: int,
    block_id: str,
    kind: str,
    method: str,
    method_version: str,
    target: str,
    units: str,
    scope: str,
    inline_payload: dict[str, Any] | None = None,
    payload_ref: dict[str, Any] | None = None,
    quality: dict[str, Any] | None = None,
    provenance: dict[str, Any] | None = None,
) -> ExplanationBlock:
    block = ExplanationBlock(
        artifact_id=artifact_id,
        block_id=block_id,
        kind=kind,
        method=method,
        method_version=method_version,
        target=target,
        units=units,
        scope=scope,
        inline_payload=inline_payload,
        payload_ref=payload_ref,
        quality=quality,
        provenance=provenance or {},
    )
    db.add(block)
    await db.flush()
    return block


async def list_blocks(db: AsyncSession, artifact_id: int) -> list[ExplanationBlock]:
    result = await db.execute(
        select(ExplanationBlock)
        .where(ExplanationBlock.artifact_id == artifact_id)
        .order_by(ExplanationBlock.id)
    )
    return list(result.scalars().all())


async def get_block(
    db: AsyncSession, artifact_id: int, block_id: str
) -> ExplanationBlock | None:
    result = await db.execute(
        select(ExplanationBlock).where(
            ExplanationBlock.artifact_id == artifact_id,
            ExplanationBlock.block_id == block_id,
        )
    )
    return result.scalar_one_or_none()


async def create_counterfactual_proposal(
    db: AsyncSession,
    *,
    workspace_id: int,
    owner_id: int,
    baseline_experiment_id: int,
    version: int,
    content_hash: str,
    parameter_changes: dict[str, Any],
    held_fixed: dict[str, Any] | None = None,
    constraints: dict[str, Any] | None = None,
    baseline_artifact_id: int | None = None,
) -> CounterfactualProposal:
    proposal = CounterfactualProposal(
        workspace_id=workspace_id,
        owner_id=owner_id,
        baseline_experiment_id=baseline_experiment_id,
        baseline_artifact_id=baseline_artifact_id,
        version=version,
        content_hash=content_hash,
        parameter_changes=parameter_changes,
        held_fixed=held_fixed or {},
        constraints=constraints or {},
    )
    db.add(proposal)
    await db.flush()
    return proposal
