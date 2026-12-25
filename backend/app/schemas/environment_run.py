import math
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.enums import SimulationStatus


def _ensure_finite_nested(value: Any) -> Any:
    """Iteratively reject NaN/±Inf anywhere inside nested dict/list payloads."""
    stack: list[Any] = [value]
    seen: set[int] = set()
    while stack:
        current = stack.pop()
        if isinstance(current, float):
            if not math.isfinite(current):
                raise ValueError("Non-finite float values (NaN, Inf) are not allowed")
        elif isinstance(current, dict):
            obj_id = id(current)
            if obj_id in seen:
                continue
            seen.add(obj_id)
            stack.extend(current.keys())
            stack.extend(current.values())
        elif isinstance(current, (list, tuple, set, frozenset)):
            obj_id = id(current)
            if obj_id in seen:
                continue
            seen.add(obj_id)
            stack.extend(current)
    return value


class EnvironmentRunCreate(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    algorithm: str = Field(min_length=1, max_length=120)
    selected_simulation_ids: list[str] = Field(default_factory=list)
    input_metadata_snapshot: dict[str, Any] = Field(default_factory=dict)
    status: SimulationStatus = SimulationStatus.PENDING

    @field_validator("algorithm")
    @classmethod
    def algorithm_not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("algorithm must not be blank")
        return v

    @field_validator("input_metadata_snapshot")
    @classmethod
    def validate_finite_snapshot(cls, v: dict[str, Any]) -> dict[str, Any]:
        _ensure_finite_nested(v)
        return v


class EnvironmentRunResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, allow_inf_nan=False)

    id: int
    environment_id: int
    status: SimulationStatus
    algorithm: str
    selected_simulation_ids: list[str]
    input_metadata_snapshot: dict[str, Any]
    result_summary: dict[str, Any] | None
    error_message: str | None
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime
    updated_at: datetime

    @field_validator("input_metadata_snapshot", "result_summary")
    @classmethod
    def validate_finite_payloads(
        cls, v: dict[str, Any] | None
    ) -> dict[str, Any] | None:
        _ensure_finite_nested(v)
        return v


class BatteryFlowSeries(BaseModel):
    """Hourly battery power [kW] by direction, split by convention and not measured."""

    model_config = ConfigDict(allow_inf_nan=False)

    pv_to_battery: list[float]
    grid_to_battery: list[float]
    battery_to_demand: list[float]
    battery_to_grid: list[float]


class BatteryFlowsResponse(BaseModel):
    """The split of one simulation's battery power, or why the run cannot be split."""

    model_config = ConfigDict(allow_inf_nan=False)

    flows: BatteryFlowSeries | None
    reason: (
        Literal[
            "community",
            "incomplete",
            "power_balance",
            "battery_energy",
            "both_directions",
        ]
        | None
    )
    # Hours that did not pass the check named by ``reason``.
    failed_hours: int
