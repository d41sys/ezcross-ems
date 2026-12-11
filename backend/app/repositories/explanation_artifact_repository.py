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

MAX_ARTIFACTS_LIMIT = 200
MAX_BLOCKS_LIMIT = 500
_ARTIFACT_OPTIONAL_FIELDS = frozenset(
    {"scope", "time_resolution", "provenance", "quality_summary", "status", "error"}
)


def _clamp_pagination(skip: int, limit: int, *, maximum: int) -> tuple[int, int]:
    """Clamp pagination offset and limit to safe non-negative bounds."""
    return max(0, skip), max(0, min(limit, maximum))


async def get_artifact(
    db: AsyncSession,
    artifact_id: int,
    user_id: int,
    *,
    workspace_id: int | None = None,
) -> ExplanationArtifact | None:
    stmt = select(ExplanationArtifact).where(
        ExplanationArtifact.id == artifact_id,
        ExplanationArtifact.owner_id == user_id,
    )
    if workspace_id is not None:
        stmt = stmt.where(ExplanationArtifact.workspace_id == workspace_id)
    result = await db.execute(stmt.limit(1))
    return result.scalar_one_or_none()


async def get_artifact_for_experiment(
    db: AsyncSession,
    experiment_id: int,
    version: int | None = None,
    *,
    owner_id: int | None = None,
    workspace_id: int | None = None,
) -> ExplanationArtifact | None:
    stmt = select(ExplanationArtifact).where(
        ExplanationArtifact.experiment_id == experiment_id,
    )
    if owner_id is not None:
        stmt = stmt.where(ExplanationArtifact.owner_id == owner_id)
    if workspace_id is not None:
        stmt = stmt.where(ExplanationArtifact.workspace_id == workspace_id)
    if version is not None:
        stmt = stmt.where(ExplanationArtifact.version == version).limit(1)
    else:
        stmt = stmt.order_by(
            ExplanationArtifact.version.desc(), ExplanationArtifact.id.desc()
        ).limit(1)
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def list_artifacts_for_experiment(
    db: AsyncSession,
    experiment_id: int,
    *,
    owner_id: int | None = None,
    workspace_id: int | None = None,
    skip: int = 0,
    limit: int = MAX_ARTIFACTS_LIMIT,
) -> list[ExplanationArtifact]:
    safe_skip, safe_limit = _clamp_pagination(skip, limit, maximum=MAX_ARTIFACTS_LIMIT)
    if safe_limit == 0:
        return []
    stmt = select(ExplanationArtifact).where(
        ExplanationArtifact.experiment_id == experiment_id
    )
    if owner_id is not None:
        stmt = stmt.where(ExplanationArtifact.owner_id == owner_id)
    if workspace_id is not None:
        stmt = stmt.where(ExplanationArtifact.workspace_id == workspace_id)
    result = await db.execute(
        stmt.order_by(ExplanationArtifact.version.desc(), ExplanationArtifact.id.desc())
        .offset(safe_skip)
        .limit(safe_limit)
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
    unknown_fields = sorted(set(kwargs) - _ARTIFACT_OPTIONAL_FIELDS)
    if unknown_fields:
        raise ValueError(
            f"Unsupported ExplanationArtifact field(s): {', '.join(unknown_fields)}"
        )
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
        inline_payload=dict(inline_payload) if inline_payload is not None else None,
        payload_ref=dict(payload_ref) if payload_ref is not None else None,
        quality=dict(quality) if quality is not None else None,
        provenance=dict(provenance) if provenance else {},
    )
    db.add(block)
    await db.flush()
    return block


async def list_blocks(
    db: AsyncSession,
    artifact_id: int,
    *,
    skip: int = 0,
    limit: int = MAX_BLOCKS_LIMIT,
) -> list[ExplanationBlock]:
    safe_skip, safe_limit = _clamp_pagination(skip, limit, maximum=MAX_BLOCKS_LIMIT)
    if safe_limit == 0:
        return []
    result = await db.execute(
        select(ExplanationBlock)
        .where(ExplanationBlock.artifact_id == artifact_id)
        .order_by(ExplanationBlock.id)
        .offset(safe_skip)
        .limit(safe_limit)
    )
    return list(result.scalars().all())


async def get_block(
    db: AsyncSession,
    artifact_id: int,
    block_id: str,
    *,
    owner_id: int | None = None,
) -> ExplanationBlock | None:
    if not block_id:
        return None
    stmt = select(ExplanationBlock).where(
        ExplanationBlock.artifact_id == artifact_id,
        ExplanationBlock.block_id == block_id,
    )
    if owner_id is not None:
        stmt = stmt.join(
            ExplanationArtifact,
            ExplanationArtifact.id == ExplanationBlock.artifact_id,
        ).where(ExplanationArtifact.owner_id == owner_id)
    result = await db.execute(stmt.limit(1))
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
        parameter_changes=dict(parameter_changes),
        held_fixed=dict(held_fixed) if held_fixed else {},
        constraints=dict(constraints) if constraints else {},
    )
    db.add(proposal)
    await db.flush()
    return proposal
