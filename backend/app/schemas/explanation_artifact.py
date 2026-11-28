"""Pydantic v2 schemas for experiment explanation artifacts."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class ArtifactCreate(BaseModel):
    experiment_id: int
    workload: str = Field(min_length=1, max_length=32)
    target: str = Field(min_length=1, max_length=128)
    scope: str = "global"
    time_resolution: str = "hourly"


class ArtifactResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    experiment_id: int
    workspace_id: int
    version: int
    workload: str
    target: str
    scope: str
    provider: str
    method_version: str
    status: str
    quality_summary: dict[str, Any] | None = None
    error: str | None = None
    created_at: datetime


class BlockResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    artifact_id: int
    block_id: str
    kind: str
    method: str
    target: str
    units: str
    scope: str
    inline_payload: dict[str, Any] | None = None
    payload_ref: dict[str, Any] | None = None
    quality: dict[str, Any] | None = None
    provenance: dict[str, Any] = {}


class EvidenceBlock(BaseModel):
    """Discriminated evidence block for API responses."""

    block_id: str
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
    method: str
    method_version: str
    target: str
    units: str
    scope: str
    inline_payload: dict[str, Any] | None = None
    payload_ref: dict[str, Any] | None = None
    quality: dict[str, Any] | None = None
    provenance: dict[str, Any] = Field(default_factory=dict)


class QualityMetric(BaseModel):
    name: str
    direction: Literal["higher_is_better", "lower_is_better"]
    value: float
    threshold: float | None = None
    sample_count: int | None = None
    limitation: str | None = None


class SelectionRequest(BaseModel):
    artifact_version: int
    target: str
    start: str | None = None
    end: str | None = None
    cohort: str | None = None


class CounterfactualProposalCreate(BaseModel):
    baseline_experiment_id: int
    parameter_changes: dict[str, Any]
    held_fixed: dict[str, Any] = Field(default_factory=dict)
    constraints: dict[str, Any] = Field(default_factory=dict)


class CounterfactualProposalResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    baseline_experiment_id: int
    version: int
    content_hash: str
    parameter_changes: dict[str, Any]
    held_fixed: dict[str, Any]
    constraints: dict[str, Any]
    state: str
    created_at: datetime


class CounterfactualRunRequest(BaseModel):
    proposal_version: int
    proposal_hash: str
    idempotency_key: str = Field(min_length=1, max_length=255)


class CounterfactualRunResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    proposal_id: int
    status: str
    idempotency_key: str
    created_at: datetime
