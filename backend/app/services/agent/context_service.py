"""Authorized context resolution.

Resolves every provided ID through an authorized repository query before
including it in model context. Route text alone never grants entity access.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.environment import get_environment
from app.repositories.experiment_repository import get_experiment


@dataclass(frozen=True)
class ResolvedContext:
    """Authorized context references for a conversation turn."""

    workspace_id: int | None = None
    environment: dict[str, Any] | None = None
    experiment: dict[str, Any] | None = None
    explanation_artifact: dict[str, Any] | None = None


async def resolve_context(
    db: AsyncSession,
    user_id: int,
    workspace_id: int | None = None,
    environment_id: int | None = None,
    experiment_id: int | None = None,
) -> ResolvedContext:
    """Resolve each ID through an ownership check.

    Returns a ResolvedContext with only authorized references.
    Unknown or foreign IDs are silently omitted (not exposed to the caller).
    """
    resolved_env: dict[str, Any] | None = None
    resolved_exp: dict[str, Any] | None = None

    if environment_id is not None:
        env = await get_environment(db, environment_id)
        if env is not None and env.user_id == user_id:
            resolved_env = {
                "id": env.id,
                "name": env.name,
                "environment_type": str(env.environment_type.value)
                if hasattr(env.environment_type, "value")
                else str(env.environment_type),
                "country": str(env.country.value)
                if hasattr(env.country, "value")
                else str(env.country),
            }

    if experiment_id is not None:
        exp = await get_experiment(db, experiment_id)
        if exp is not None and exp.created_by == user_id:
            resolved_exp = {
                "id": exp.id,
                "name": exp.name,
                "service": exp.service,
                "status": str(exp.status.value)
                if hasattr(exp.status, "value")
                else str(exp.status),
            }

    return ResolvedContext(
        workspace_id=workspace_id,
        environment=resolved_env,
        experiment=resolved_exp,
        explanation_artifact=None,  # TODO: resolve when explanation models land
    )
