"""Explanation job orchestration — independent of experiment result status."""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import ExplanationArtifactStatus
from app.models.workspace import WorkspaceMember
from app.repositories.experiment_repository import get_experiment
from app.repositories.explanation_artifact_repository import (
    create_artifact,
    create_block,
    get_artifact_for_experiment,
)
from app.services.explanations.forecasting_evidence import (
    compute_forecasting_blocks,
    target_units,
)
from app.services.explanations.quality import compute_quality
from app.services.explanations.registry import select_provider

logger = logging.getLogger(__name__)


async def resolve_explanation_workspace(
    db: AsyncSession, experiment_workspace_id: int | None, owner_id: int
) -> int | None:
    """Workspace an explanation artifact belongs to.

    The experiment's own workspace when it has one; experiments created before
    workspaces existed fall back to the owner's first workspace membership. ``None``
    when the owner belongs to no workspace (artifacts require one).
    """
    if experiment_workspace_id is not None:
        return experiment_workspace_id
    result = await db.execute(
        select(WorkspaceMember.workspace_id)
        .where(WorkspaceMember.user_id == owner_id)
        .order_by(WorkspaceMember.workspace_id)
        .limit(1)
    )
    return result.scalar_one_or_none()


async def generate_explanation(
    db: AsyncSession,
    experiment_id: int,
    workspace_id: int,
    owner_id: int,
    workload: str,
    target: str,
    *,
    force: bool = False,
) -> dict[str, Any]:
    """Generate explanation artifacts for a completed experiment.

    Creates an artifact, computes evidence blocks, and marks it ready/failed.
    Never changes Experiment.status.
    """
    # Check for existing artifact (retry automatically if latest attempt failed)
    existing = await get_artifact_for_experiment(db, experiment_id)
    if (
        existing is not None
        and not force
        and existing.status != ExplanationArtifactStatus.FAILED
    ):
        return {
            "artifact_id": existing.id,
            "status": existing.status,
            "version": existing.version,
        }

    version = (existing.version + 1) if existing else 1
    provider_name = select_provider(workload) or "temporal_perturbation"

    # Create artifact
    artifact = await create_artifact(
        db,
        experiment_id=experiment_id,
        workspace_id=workspace_id,
        owner_id=owner_id,
        workload=workload,
        target=target,
        provider=provider_name,
        method_version="1.0",
        version=version,
    )

    try:
        # Load experiment to fetch results
        exp = await get_experiment(db, experiment_id)
        results = exp.results if exp else None

        # Compute blocks based on workload
        blocks_data = _compute_blocks(workload, target, results)

        for block_data in blocks_data:
            await create_block(db, artifact.id, **block_data)

        # Compute quality and grounding provenance from real block payloads
        quality = compute_quality(blocks_data, workload)
        block_ids = [b["block_id"] for b in blocks_data]
        artifact.status = ExplanationArtifactStatus.READY
        artifact.quality_summary = quality.summary()
        artifact.provenance = {
            "experiment_id": experiment_id,
            "workload": workload,
            "target": target,
            "provider": provider_name,
            "block_ids": block_ids,
            "grounding": {
                "epistemic_label": (
                    "optimisation" if workload == "optimisation" else "model_behaviour"
                ),
                "causal": False,
                "cited_blocks": block_ids,
            },
        }
        await db.commit()

        return {
            "artifact_id": artifact.id,
            "status": "ready",
            "version": version,
        }
    except Exception as exc:
        logger.error("Explanation failed for experiment %d: %s", experiment_id, exc)
        artifact.status = ExplanationArtifactStatus.FAILED
        artifact.error = str(exc)[:500]
        await db.commit()
        return {
            "artifact_id": artifact.id,
            "status": "failed",
            "version": version,
            "error": str(exc)[:200],
        }


def _compute_blocks(
    workload: str, target: str, results: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    """Compute evidence blocks for the workload."""
    blocks: list[dict[str, Any]] = []

    if workload == "forecasting":
        if results and results.get("forecastRows"):
            return compute_forecasting_blocks(results, target)
        blocks.append(
            {
                "block_id": "residuals",
                "kind": "residuals",
                "method": "temporal_perturbation",
                "method_version": "1.0",
                "target": target,
                "units": target_units(target),
                "scope": "global",
                "inline_payload": {
                    "description": "Forecast residuals across validation set"
                },
            }
        )
        blocks.append(
            {
                "block_id": "driver_ranking",
                "kind": "driver_ranking",
                "method": "temporal_perturbation",
                "method_version": "1.0",
                "target": target,
                "units": "delta",
                "scope": "global",
                "inline_payload": {"features": []},
            }
        )

    elif workload == "optimisation":
        solver_evidence = (results or {}).get("solverEvidence")
        if solver_evidence:
            from app.services.explanations.providers.optimization_native import (
                OptimizationEvidenceConfig,
                compute_optimization_evidence,
            )

            obj = solver_evidence.get("objective_decomposition", {})
            total = float(obj.get("total", 0.0) or 0.0)
            evidence_blocks = compute_optimization_evidence(
                {
                    "objective_components": obj.get("components", {}),
                    "objective_value": total,
                    "constraints": solver_evidence.get("constraints", []),
                },
                OptimizationEvidenceConfig(
                    target=target,
                    objective_value=total,
                ),
            )
            for block in evidence_blocks:
                block_dict: dict[str, Any] = {
                    "block_id": block.block_id,
                    "kind": block.kind,
                    "method": block.method,
                    "method_version": block.method_version,
                    "target": block.target,
                    "units": block.units,
                    "scope": block.scope,
                    "inline_payload": block.inline_payload,
                    "provenance": {
                        **(results or {}).get("solverSettings", {}),
                        **(results or {}).get("solverStatus", {}),
                    },
                }
                blocks.append(block_dict)
            return blocks

        # No solver evidence persisted (legacy optimisation results): keep
        # empty blocks rather than fabricate numbers.
        blocks.append(
            {
                "block_id": "objective_decomposition",
                "kind": "objective_decomposition",
                "method": "optimization_native",
                "method_version": "1.0",
                "target": target,
                "units": "EUR",
                "scope": "global",
                "inline_payload": {"components": {}, "total": 0.0},
            }
        )
        blocks.append(
            {
                "block_id": "constraint_activity",
                "kind": "constraint_activity",
                "method": "optimization_native",
                "method_version": "1.0",
                "target": target,
                "units": "kWh",
                "scope": "global",
                "inline_payload": {"constraints": []},
            }
        )

    elif workload == "learned_control":
        from app.services.explanations.providers.learned_control import (
            LearnedControlConfig,
            compute_learned_control_evidence,
        )

        trajectory = (results or {}).get("trajectory") or {
            "states": (results or {}).get("states", []),
            "actions": (results or {}).get("actions", []),
            "rewards": (results or {}).get("rewards", []),
            "reward_components": (results or {}).get("reward_components", {}),
        }
        evidence_blocks = compute_learned_control_evidence(
            trajectory,
            LearnedControlConfig(target=target),
        )
        for block in evidence_blocks:
            blocks.append(
                {
                    "block_id": block.block_id,
                    "kind": block.kind,
                    "method": block.method,
                    "method_version": block.method_version,
                    "target": block.target,
                    "units": block.units,
                    "scope": block.scope,
                    "inline_payload": block.inline_payload,
                    "provenance": dict(block.provenance),
                }
            )

    return blocks
