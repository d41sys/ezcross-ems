"""Celery task for explanation artifact generation."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from celery import shared_task  # type: ignore[import-untyped]
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import settings

logger = logging.getLogger(__name__)


@shared_task(name="app.tasks.explanation_artifact_task.generate_explanation_task")  # type: ignore[untyped-decorator]
def generate_explanation_task(
    experiment_id: int,
    workspace_id: int,
    owner_id: int,
    workload: str,
    target: str,
    force: bool = False,
) -> dict[str, Any]:
    return asyncio.run(
        _generate(experiment_id, workspace_id, owner_id, workload, target, force)
    )


async def _generate(
    experiment_id: int,
    workspace_id: int,
    owner_id: int,
    workload: str,
    target: str,
    force: bool,
) -> dict[str, Any]:
    from app.services.explanations.service import generate_explanation

    async_engine = create_async_engine(settings.DATABASE_URL)
    AsyncSessionLocal = async_sessionmaker(async_engine, expire_on_commit=False)

    async with AsyncSessionLocal() as db:
        result = await generate_explanation(
            db,
            experiment_id=experiment_id,
            workspace_id=workspace_id,
            owner_id=owner_id,
            workload=workload,
            target=target,
            force=force,
        )
        return result
