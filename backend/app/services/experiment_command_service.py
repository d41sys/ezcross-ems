"""Shared experiment creation command.

Both the manual endpoint and the agent path call this service.
Validates engine/service/algorithms, creates the experiment, and enqueues.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.experiment import Experiment
from app.repositories.environment import get_environment
from app.repositories.experiment_repository import (
    create_experiment,
    fail_waiting_experiment,
    set_experiment_task,
)
from app.services.engine_registry import list_engines
from app.services.job_service import NO_WORKER
from app.services.library_service import LibraryService
from app.services.run_limits import refuse_too_large_run
from app.tasks.experiment_task import run_experiment_task

logger = logging.getLogger(__name__)

_VALID_ENGINE_IDS = frozenset({e.id for e in list_engines()})


async def enqueue_experiment(db: AsyncSession, exp: Experiment) -> Experiment:
    """Hand a new run to a worker. One that can not be queued has failed, and is answered 503."""
    try:
        result = run_experiment_task.delay(exp.id)
    except (
        Exception
    ) as exc:  # the broker and the result store raise errors of their own
        logger.exception("Failed to enqueue experiment %d", exp.id)
        await fail_waiting_experiment(db, exp.id, NO_WORKER)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The run could not be queued. Try again in a moment.",
        ) from exc
    return await set_experiment_task(db, exp, str(result.id))


async def create_and_enqueue(
    db: AsyncSession,
    *,
    created_by: int,
    environment_id: int | None,
    name: str,
    engine_id: str,
    service: str,
    algorithm_ids: list[str],
    kpi_ids: list[str],
    dataset_id: int | None = None,
    target_column: str | None = None,
    covariate_columns: list[str] | None = None,
    forecast_horizon_days: int = 60,
    model_selection: dict[str, str] | None = None,
    **extra: Any,
) -> dict[str, Any]:
    """Create an experiment row and enqueue the Celery task.

    Returns a dict with id, status, and task_id.
    Raises ValueError on invalid inputs.
    """
    if engine_id not in _VALID_ENGINE_IDS:
        raise ValueError(
            f"Unknown engine_id '{engine_id}'. Valid: {sorted(_VALID_ENGINE_IDS)}"
        )

    # Validate environment ownership if provided
    if environment_id is not None:
        env = await get_environment(db, environment_id)
        if env is None or env.user_id != created_by:
            raise ValueError("Environment not found or not owned by user")

    await refuse_too_large_run(
        db,
        engine_id=engine_id,
        service=service,
        environment_id=environment_id,
        optimization_scope=extra.get("optimization_scope"),
        building_ids=extra.get("building_ids"),
        lec_id=extra.get("lec_id"),
        algorithm_ids=algorithm_ids,
    )

    if dataset_id is not None or extra.get("time_series_inputs"):
        provenance_cfg = await LibraryService.resolve_dataset_provenance_for_run(
            db,
            dataset_id=dataset_id,
            time_series_inputs=extra.get("time_series_inputs"),
            user_id=created_by,
            strict_missing=False,
        )
        if provenance_cfg:
            existing_run_cfg = extra.get("forecast_run_config")
            merged_run_cfg = (
                {**existing_run_cfg, **provenance_cfg}
                if isinstance(existing_run_cfg, dict)
                else provenance_cfg
            )
            extra["forecast_run_config"] = merged_run_cfg

    exp = await create_experiment(
        db,
        created_by=created_by,
        environment_id=environment_id,
        name=name,
        engine_id=engine_id,
        service=service,
        dataset_id=dataset_id,
        target_column=target_column,
        covariate_columns=covariate_columns or [],
        algorithm_ids=algorithm_ids,
        kpi_ids=kpi_ids,
        forecast_horizon_days=forecast_horizon_days,
        model_selection=model_selection or {},
        **extra,
    )

    try:
        exp = await enqueue_experiment(db, exp)
    except HTTPException as exc:
        raise RuntimeError(f"Failed to enqueue experiment: {exc.detail}") from exc

    return {
        "id": exp.id,
        "status": "queued",
        "task_id": exp.task_id,
    }
