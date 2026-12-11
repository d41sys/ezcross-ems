"""Pydantic v2 schemas for experiment explanation artifacts."""

from __future__ import annotations

import math
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


def _reject_bool(value: Any) -> Any:
    if isinstance(value, bool):
        raise ValueError("Boolean value is not allowed for numeric fields")
    return value


def _require_non_blank(value: str) -> str:
    if not value.strip():
        raise ValueError("Value must not be empty or whitespace-only")
    return value


def _require_optional_non_blank(value: str | None) -> str | None:
    if value is not None and not value.strip():
        raise ValueError("Value must not be empty or whitespace-only")
    return value


def _validate_finite_payload(value: Any) -> Any:
    """Iteratively reject NaN/±Inf floats anywhere inside arbitrary payloads."""
    if value is None:
        return value
    stack: list[Any] = [value]
    seen: set[int] = set()
    while stack:
        current = stack.pop()
        if isinstance(current, float):
            if not math.isfinite(current):
                raise ValueError(
                    "Payload must not contain NaN or infinite float values"
                )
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


class ArtifactCreate(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    experiment_id: int = Field(ge=1)
    workload: str = Field(min_length=1, max_length=32)
    target: str = Field(min_length=1, max_length=128)
    scope: str = Field(default="global", min_length=1, max_length=32)
    time_resolution: str = Field(default="hourly", min_length=1, max_length=16)

    @field_validator("experiment_id", mode="before")
    @classmethod
    def _no_bool_experiment_id(cls, value: Any) -> Any:
        return _reject_bool(value)

    @field_validator("workload", "target", "scope", "time_resolution")
    @classmethod
    def _non_blank_strings(cls, value: str) -> str:
        return _require_non_blank(value)


class ArtifactResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, allow_inf_nan=False)

    id: int
    experiment_id: int
    workspace_id: int
    version: int = Field(ge=1)
    workload: str = Field(min_length=1)
    target: str = Field(min_length=1)
    scope: str = Field(min_length=1)
    provider: str = Field(min_length=1)
    method_version: str = Field(min_length=1)
    status: str = Field(min_length=1)
    quality_summary: dict[str, Any] | None = None
    error: str | None = None
    created_at: datetime

    @field_validator("id", "experiment_id", "workspace_id", "version", mode="before")
    @classmethod
    def _no_bool_ids(cls, value: Any) -> Any:
        return _reject_bool(value)

    @field_validator(
        "workload", "target", "scope", "provider", "method_version", "status"
    )
    @classmethod
    def _non_blank_strings(cls, value: str) -> str:
        return _require_non_blank(value)

    @field_validator("quality_summary")
    @classmethod
    def _finite_quality_summary(
        cls, value: dict[str, Any] | None
    ) -> dict[str, Any] | None:
        result: dict[str, Any] | None = _validate_finite_payload(value)
        return result


class BlockResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, allow_inf_nan=False)

    id: int
    artifact_id: int
    block_id: str = Field(min_length=1)
    kind: str = Field(min_length=1)
    method: str = Field(min_length=1)
    target: str = Field(min_length=1)
    units: str
    scope: str = Field(min_length=1)
    inline_payload: dict[str, Any] | None = None
    payload_ref: dict[str, Any] | None = None
    quality: dict[str, Any] | None = None
    provenance: dict[str, Any] = Field(default_factory=dict)

    @field_validator("id", "artifact_id", mode="before")
    @classmethod
    def _no_bool_ids(cls, value: Any) -> Any:
        return _reject_bool(value)

    @field_validator("block_id", "kind", "method", "target", "scope")
    @classmethod
    def _non_blank_strings(cls, value: str) -> str:
        return _require_non_blank(value)

    @field_validator("inline_payload", "payload_ref", "quality", "provenance")
    @classmethod
    def _finite_payloads(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        result: dict[str, Any] | None = _validate_finite_payload(value)
        return result


class EvidenceBlock(BaseModel):
    """Discriminated evidence block for API responses."""

    model_config = ConfigDict(allow_inf_nan=False)

    block_id: str = Field(min_length=1)
    kind: Literal[
        "time_series",
        "feature_time_attribution",
        "driver_ranking",
        "objective_decomposition",
        "constraint_activity",
        "dual_values",
        "reward_decomposition",
        "residuals",
        "uncertainty",
        "counterfactual_delta",
        "cohort_summary",
        "quality_metric",
        "warning",
    ]
    method: str = Field(min_length=1)
    method_version: str = Field(min_length=1)
    target: str = Field(min_length=1)
    units: str
    scope: str = Field(min_length=1)
    inline_payload: dict[str, Any] | None = None
    payload_ref: dict[str, Any] | None = None
    quality: dict[str, Any] | None = None
    provenance: dict[str, Any] = Field(default_factory=dict)

    @field_validator("block_id", "method", "method_version", "target", "scope")
    @classmethod
    def _non_blank_strings(cls, value: str) -> str:
        return _require_non_blank(value)

    @field_validator("inline_payload", "payload_ref", "quality", "provenance")
    @classmethod
    def _finite_payloads(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        result: dict[str, Any] | None = _validate_finite_payload(value)
        return result


class QualityMetric(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    name: str = Field(min_length=1)
    direction: Literal["higher_is_better", "lower_is_better"]
    value: float
    threshold: float | None = None
    sample_count: int | None = Field(default=None, ge=0)
    limitation: str | None = None

    @field_validator("name")
    @classmethod
    def _non_blank_name(cls, value: str) -> str:
        return _require_non_blank(value)

    @field_validator("value", "threshold", "sample_count", mode="before")
    @classmethod
    def _no_bool_numbers(cls, value: Any) -> Any:
        return _reject_bool(value)


class SelectionRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    artifact_version: int = Field(ge=1)
    target: str = Field(min_length=1, max_length=128)
    start: str | None = None
    end: str | None = None
    cohort: str | None = None

    @field_validator("artifact_version", mode="before")
    @classmethod
    def _no_bool_artifact_version(cls, value: Any) -> Any:
        return _reject_bool(value)

    @field_validator("target")
    @classmethod
    def _non_blank_target(cls, value: str) -> str:
        return _require_non_blank(value)

    @field_validator("start", "end", "cohort")
    @classmethod
    def _optional_non_blank(cls, value: str | None) -> str | None:
        return _require_optional_non_blank(value)


class CounterfactualProposalCreate(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    baseline_experiment_id: int = Field(ge=1)
    parameter_changes: dict[str, Any]
    held_fixed: dict[str, Any] = Field(default_factory=dict)
    constraints: dict[str, Any] = Field(default_factory=dict)

    @field_validator("baseline_experiment_id", mode="before")
    @classmethod
    def _no_bool_baseline_id(cls, value: Any) -> Any:
        return _reject_bool(value)

    @field_validator("parameter_changes", "held_fixed", "constraints")
    @classmethod
    def _finite_payloads(cls, value: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = _validate_finite_payload(value)
        return result


class CounterfactualProposalResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, allow_inf_nan=False)

    id: int
    baseline_experiment_id: int
    version: int = Field(ge=1)
    content_hash: str = Field(min_length=1)
    parameter_changes: dict[str, Any]
    held_fixed: dict[str, Any]
    constraints: dict[str, Any]
    state: str = Field(min_length=1)
    created_at: datetime

    @field_validator("id", "baseline_experiment_id", "version", mode="before")
    @classmethod
    def _no_bool_ids(cls, value: Any) -> Any:
        return _reject_bool(value)

    @field_validator("content_hash", "state")
    @classmethod
    def _non_blank_strings(cls, value: str) -> str:
        return _require_non_blank(value)

    @field_validator("parameter_changes", "held_fixed", "constraints")
    @classmethod
    def _finite_payloads(cls, value: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = _validate_finite_payload(value)
        return result


class CounterfactualRunRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    proposal_version: int = Field(ge=1)
    proposal_hash: str = Field(min_length=1, max_length=128)
    idempotency_key: str = Field(min_length=1, max_length=255)

    @field_validator("proposal_version", mode="before")
    @classmethod
    def _no_bool_proposal_version(cls, value: Any) -> Any:
        return _reject_bool(value)

    @field_validator("proposal_hash", "idempotency_key")
    @classmethod
    def _non_blank_strings(cls, value: str) -> str:
        return _require_non_blank(value)


class CounterfactualRunResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, allow_inf_nan=False)

    id: int
    proposal_id: int
    status: str = Field(min_length=1)
    idempotency_key: str = Field(min_length=1)
    created_at: datetime

    @field_validator("id", "proposal_id", mode="before")
    @classmethod
    def _no_bool_ids(cls, value: Any) -> Any:
        return _reject_bool(value)

    @field_validator("status", "idempotency_key")
    @classmethod
    def _non_blank_strings(cls, value: str) -> str:
        return _require_non_blank(value)
