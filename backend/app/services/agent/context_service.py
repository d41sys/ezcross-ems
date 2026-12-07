"""Authorized context resolution.

Resolves every provided ID through an authorized repository query before
including it in model context. Route text alone never grants entity access.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.environment import get_environment
from app.repositories.experiment_repository import get_experiment
from app.repositories.explanation_artifact_repository import (
    get_artifact_for_experiment,
)
from app.repositories.workspace_repository import get_member


def _require_positive_id(value: int, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{field_name} must be a positive integer")
    return value


def _validate_optional_lookup_id(value: int | None, field_name: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field_name} must be an integer")
    if value <= 0:
        return None
    return value


def _enum_or_str(value: object) -> str:
    raw = getattr(value, "value", value)
    return str(raw)


def _matches_workspace(
    entity_workspace_id: int | None,
    resolved_workspace_id: int | None,
) -> bool:
    if resolved_workspace_id is None or entity_workspace_id is None:
        return True
    return entity_workspace_id == resolved_workspace_id


@dataclass(frozen=True)
class ResolvedContext:
    """Authorized context references for a conversation turn."""

    workspace_id: int | None = None
    environment: dict[str, Any] | None = None
    experiment: dict[str, Any] | None = None
    explanation_artifact: dict[str, Any] | None = None

    def __post_init__(self) -> None:
        if self.workspace_id is not None:
            _require_positive_id(self.workspace_id, "workspace_id")
        if self.environment is not None:
            object.__setattr__(self, "environment", copy.deepcopy(self.environment))
        if self.experiment is not None:
            object.__setattr__(self, "experiment", copy.deepcopy(self.experiment))
        if self.explanation_artifact is not None:
            object.__setattr__(
                self,
                "explanation_artifact",
                copy.deepcopy(self.explanation_artifact),
            )


async def resolve_context(
    db: AsyncSession,
    user_id: int,
    workspace_id: int | None = None,
    environment_id: int | None = None,
    experiment_id: int | None = None,
) -> ResolvedContext:
    """Resolve each ID through an ownership and workspace check.

    Returns a ResolvedContext with only authorized references.
    Unknown or foreign IDs are silently omitted (not exposed to the caller).
    """
    _require_positive_id(user_id, "user_id")
    checked_env_id = _validate_optional_lookup_id(environment_id, "environment_id")
    checked_exp_id = _validate_optional_lookup_id(experiment_id, "experiment_id")

    resolved_workspace_id: int | None = None
    if workspace_id is not None:
        checked_ws_id = _validate_optional_lookup_id(workspace_id, "workspace_id")
        if checked_ws_id is None:
            return ResolvedContext()
        membership = await get_member(db, checked_ws_id, user_id)
        if membership is None:
            return ResolvedContext()
        resolved_workspace_id = checked_ws_id

    resolved_env: dict[str, Any] | None = None
    resolved_exp: dict[str, Any] | None = None
    resolved_artifact: dict[str, Any] | None = None

    if checked_env_id is not None:
        env = await get_environment(db, checked_env_id)
        if (
            env is not None
            and env.user_id == user_id
            and _matches_workspace(env.workspace_id, resolved_workspace_id)
        ):
            resolved_env = {
                "id": env.id,
                "name": env.name,
                "environment_type": _enum_or_str(env.environment_type),
                "country": _enum_or_str(env.country),
            }

    if checked_exp_id is not None:
        exp = await get_experiment(db, checked_exp_id)
        if (
            exp is not None
            and exp.created_by == user_id
            and _matches_workspace(exp.workspace_id, resolved_workspace_id)
        ):
            resolved_exp = {
                "id": exp.id,
                "name": exp.name,
                "service": exp.service,
                "status": _enum_or_str(exp.status),
            }
            artifact = await get_artifact_for_experiment(db, exp.id)
            if (
                artifact is not None
                and artifact.owner_id == user_id
                and _matches_workspace(artifact.workspace_id, resolved_workspace_id)
            ):
                resolved_artifact = {
                    "id": artifact.id,
                    "version": artifact.version,
                    "workload": artifact.workload,
                    "target": artifact.target,
                    "provider": artifact.provider,
                    "method_version": artifact.method_version,
                    "status": _enum_or_str(artifact.status),
                }

    return ResolvedContext(
        workspace_id=resolved_workspace_id,
        environment=resolved_env,
        experiment=resolved_exp,
        explanation_artifact=resolved_artifact,
    )
