"""Idempotent approved-plan experiment command tool.

This module re-exports the shared ExperimentCommandService for use by
the orchestrator. The tool itself is defined in tool_registry.py; this
module provides the execution function that the orchestrator calls.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.services.experiment_command_service import create_and_enqueue


async def execute_experiment_tool(
    db: AsyncSession,
    *,
    user_id: int,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    """Execute the run_experiment tool with validated arguments.

    This is the bridge between the agent tool system and the experiment
    command service. All authorization happens before this is called.
    """
    return await create_and_enqueue(
        db,
        created_by=user_id,
        environment_id=arguments.get("environment_id"),
        engine_id=arguments["engine_id"],
        service=arguments["service"],
        algorithm_ids=arguments.get("algorithm_ids", []),
        kpi_ids=arguments.get("kpi_ids", []),
        name=arguments.get("name", "Agent Experiment"),
        dataset_id=arguments.get("dataset_id"),
        target_column=arguments.get("target_column"),
        covariate_columns=arguments.get("covariate_columns", []),
        forecast_horizon_days=arguments.get("forecast_horizon_days", 60),
        model_selection=arguments.get("model_selection", {}),
    )
