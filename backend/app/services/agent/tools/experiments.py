"""Idempotent approved-plan experiment command tool.

This module re-exports the shared ExperimentCommandService for use by
the orchestrator. The tool itself is defined in tool_registry.py; this
module provides the execution function that the orchestrator calls.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.services.experiment_command_service import create_and_enqueue

VALID_SERVICES = frozenset({"forecasting", "optimisation"})
MIN_FORECAST_HORIZON_DAYS = 1
MAX_FORECAST_HORIZON_DAYS = 180
DEFAULT_FORECAST_HORIZON_DAYS = 60
DEFAULT_EXPERIMENT_NAME = "Agent Experiment"
MAX_NAME_LENGTH = 255
MAX_ENGINE_ID_LENGTH = 64
MAX_IDENTIFIER_LENGTH = 128
MAX_COLUMN_NAME_LENGTH = 255
MAX_LIST_ITEMS = 64
MAX_COVARIATE_COLUMNS = 128


def _has_control_chars(value: str) -> bool:
    return any(ch in value for ch in ("\r", "\n", "\x00"))


def _validate_positive_int(value: object, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{field_name} must be a positive integer")
    return value


def _validate_optional_positive_int(value: object, field_name: str) -> int | None:
    if value is None:
        return None
    return _validate_positive_int(value, field_name)


def _validate_required_str(
    value: object,
    field_name: str,
    *,
    max_length: int,
) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a non-empty string")
    if _has_control_chars(value):
        raise ValueError(f"{field_name} must not contain control characters")
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field_name} must be a non-empty string")
    if len(cleaned) > max_length:
        raise ValueError(f"{field_name} must not exceed {max_length} characters")
    return cleaned


def _validate_string_list(
    value: object,
    field_name: str,
    *,
    max_items: int,
    max_length: int,
) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError(f"{field_name} must be a list of strings")
    if len(value) > max_items:
        raise ValueError(f"{field_name} must not contain more than {max_items} items")
    result: list[str] = []
    for item in value:
        result.append(_validate_required_str(item, field_name, max_length=max_length))
    return result


def _validate_forecast_horizon_days(value: object) -> int:
    if value is None:
        return DEFAULT_FORECAST_HORIZON_DAYS
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(
            "forecast_horizon_days must be an integer between "
            f"{MIN_FORECAST_HORIZON_DAYS} and {MAX_FORECAST_HORIZON_DAYS}"
        )
    if value < MIN_FORECAST_HORIZON_DAYS or value > MAX_FORECAST_HORIZON_DAYS:
        raise ValueError(
            "forecast_horizon_days must be an integer between "
            f"{MIN_FORECAST_HORIZON_DAYS} and {MAX_FORECAST_HORIZON_DAYS}"
        )
    return value


def _validate_model_selection(value: object) -> dict[str, str]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise ValueError("model_selection must be a mapping of strings")
    if len(value) > MAX_LIST_ITEMS:
        raise ValueError(
            f"model_selection must not contain more than {MAX_LIST_ITEMS} entries"
        )
    validated: dict[str, str] = {}
    for raw_alg, raw_model in value.items():
        algorithm_id = _validate_required_str(
            raw_alg, "model_selection key", max_length=MAX_IDENTIFIER_LENGTH
        )
        model_id = _validate_required_str(
            raw_model,
            f"model_selection[{algorithm_id!r}]",
            max_length=MAX_IDENTIFIER_LENGTH,
        )
        if any(part in model_id for part in ("/", "\\", "..")):
            raise ValueError(
                f"model_selection for {algorithm_id!r} must reference a "
                "model ID, not a path"
            )
        validated[algorithm_id] = model_id
    return validated


async def execute_experiment_tool(
    db: AsyncSession,
    *,
    user_id: int,
    arguments: Mapping[str, Any],
) -> dict[str, Any]:
    """Execute the run_experiment tool with validated arguments.

    This is the bridge between the agent tool system and the experiment
    command service. All authorization happens before this is called.
    """
    validated_user_id = _validate_positive_int(user_id, "user_id")
    if not isinstance(arguments, Mapping):
        raise ValueError("arguments must be a mapping")

    engine_id = _validate_required_str(
        arguments.get("engine_id"), "engine_id", max_length=MAX_ENGINE_ID_LENGTH
    )
    service = _validate_required_str(arguments.get("service"), "service", max_length=32)
    if service not in VALID_SERVICES:
        raise ValueError(
            f"service must be one of {sorted(VALID_SERVICES)}, got {service!r}"
        )

    environment_id = _validate_optional_positive_int(
        arguments.get("environment_id"), "environment_id"
    )
    dataset_id = _validate_optional_positive_int(
        arguments.get("dataset_id"), "dataset_id"
    )

    raw_name = arguments.get("name")
    name = (
        DEFAULT_EXPERIMENT_NAME
        if raw_name is None
        else _validate_required_str(raw_name, "name", max_length=MAX_NAME_LENGTH)
    )

    raw_target_column = arguments.get("target_column")
    target_column = (
        None
        if raw_target_column is None
        else _validate_required_str(
            raw_target_column,
            "target_column",
            max_length=MAX_COLUMN_NAME_LENGTH,
        )
    )

    algorithm_ids = _validate_string_list(
        arguments.get("algorithm_ids"),
        "algorithm_ids",
        max_items=MAX_LIST_ITEMS,
        max_length=MAX_IDENTIFIER_LENGTH,
    )
    kpi_ids = _validate_string_list(
        arguments.get("kpi_ids"),
        "kpi_ids",
        max_items=MAX_LIST_ITEMS,
        max_length=MAX_IDENTIFIER_LENGTH,
    )
    covariate_columns = _validate_string_list(
        arguments.get("covariate_columns"),
        "covariate_columns",
        max_items=MAX_COVARIATE_COLUMNS,
        max_length=MAX_COLUMN_NAME_LENGTH,
    )
    forecast_horizon_days = _validate_forecast_horizon_days(
        arguments.get("forecast_horizon_days")
    )
    model_selection = _validate_model_selection(arguments.get("model_selection"))

    return await create_and_enqueue(
        db,
        created_by=validated_user_id,
        environment_id=environment_id,
        engine_id=engine_id,
        service=service,
        algorithm_ids=algorithm_ids,
        kpi_ids=kpi_ids,
        name=name,
        dataset_id=dataset_id,
        target_column=target_column,
        covariate_columns=covariate_columns,
        forecast_horizon_days=forecast_horizon_days,
        model_selection=model_selection,
    )
