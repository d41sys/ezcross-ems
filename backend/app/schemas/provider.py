"""Pydantic v2 contract schemas for unified algorithm providers.

Every local algorithm provider (simulation, optimization, forecasting,
explanation) exposes the same descriptor, run request, progress update, and
run result shapes so the job runner stays agnostic to provider internals
(ADR 0016).
"""

from __future__ import annotations

import math
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class ProviderServiceKind(StrEnum):
    """Canonical service category offered by an algorithm provider."""

    SIMULATION = "simulation"
    OPTIMIZATION = "optimization"
    FORECASTING = "forecasting"
    EXPLANATION = "explanation"


class ProviderRunStatus(StrEnum):
    """Unified lifecycle state of a provider run."""

    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ProviderCapability(BaseModel):
    """Metadata describing a single algorithm capability within a provider."""

    model_config = ConfigDict(frozen=True)

    algorithm_id: str = Field(min_length=1, max_length=120)
    name: str = Field(min_length=1, max_length=200)
    service_kind: ProviderServiceKind
    description: str = ""
    supports_cancel: bool = True
    supports_progress: bool = True
    publishable_to_ioe: bool = False

    @field_validator("algorithm_id", "name")
    @classmethod
    def _reject_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("must not be blank")
        return stripped


class ProviderDescriptor(BaseModel):
    """Static capability descriptor advertised by an ``AlgorithmProvider``."""

    model_config = ConfigDict(frozen=True)

    provider_id: str = Field(min_length=1, max_length=120)
    name: str = Field(min_length=1, max_length=200)
    version: str = Field(default="1.0.0", min_length=1, max_length=64)
    service_kind: ProviderServiceKind
    algorithms: list[str] = Field(default_factory=list)
    capabilities: list[ProviderCapability] = Field(default_factory=list)
    supports_cancel: bool = True
    supports_progress: bool = True
    publishable_to_ioe: bool = False
    description: str = ""

    @field_validator("provider_id", "name", "version")
    @classmethod
    def _reject_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("must not be blank")
        return stripped

    @model_validator(mode="before")
    @classmethod
    def _derive_algorithms_from_capabilities(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        algorithms = data.get("algorithms")
        capabilities = data.get("capabilities")
        if not algorithms and capabilities:
            derived: list[str] = []
            for cap in capabilities:
                algo_id = (
                    cap.algorithm_id
                    if isinstance(cap, ProviderCapability)
                    else cap.get("algorithm_id")
                    if isinstance(cap, dict)
                    else None
                )
                if isinstance(algo_id, str) and algo_id not in derived:
                    derived.append(algo_id)
            data = {**data, "algorithms": derived}
        return data

    @field_validator("algorithms")
    @classmethod
    def _validate_algorithms(cls, value: list[str]) -> list[str]:
        cleaned: list[str] = []
        for item in value:
            stripped = item.strip()
            if not stripped:
                raise ValueError("algorithm id must not be blank")
            if stripped not in cleaned:
                cleaned.append(stripped)
        return cleaned


class AlgorithmRunRequest(BaseModel):
    """Unified run request accepted by every registered ``AlgorithmProvider``."""

    run_id: str = Field(min_length=1, max_length=128)
    provider_id: str | None = Field(default=None, min_length=1, max_length=120)
    algorithm_id: str = Field(min_length=1, max_length=120)
    service_kind: ProviderServiceKind
    environment_id: int | str | None = None
    workspace_id: int | str | None = None
    dataset_version: str | None = Field(default=None, max_length=128)
    parameters: dict[str, Any] = Field(default_factory=dict)
    horizon_steps: int = Field(default=24, ge=1, le=87600)
    timestep_minutes: int = Field(default=60, ge=1, le=1440)
    baseline_id: str | None = Field(default=None, max_length=128)

    @field_validator("run_id", "algorithm_id")
    @classmethod
    def _reject_blank_required(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("must not be blank")
        return stripped

    @field_validator("provider_id")
    @classmethod
    def _reject_blank_optional(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            raise ValueError("provider_id must not be blank")
        return stripped


class AlgorithmProgressUpdate(BaseModel):
    """Unified progress event emitted during provider execution."""

    run_id: str = Field(min_length=1, max_length=128)
    provider_id: str = Field(min_length=1, max_length=120)
    status: ProviderRunStatus
    progress_pct: float = Field(ge=0.0, le=100.0)
    stage: str = Field(default="", max_length=120)
    message: str = Field(default="", max_length=1000)
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    metrics_preview: dict[str, Any] = Field(default_factory=dict)

    @field_validator("progress_pct")
    @classmethod
    def _validate_finite_progress(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("progress_pct must be finite")
        return value


class AlgorithmRunResult(BaseModel):
    """Unified terminal outcome returned by every ``AlgorithmProvider``."""

    run_id: str = Field(min_length=1, max_length=128)
    provider_id: str = Field(min_length=1, max_length=120)
    algorithm_id: str = Field(min_length=1, max_length=120)
    status: ProviderRunStatus
    kpis: dict[str, Any] = Field(default_factory=dict)
    baseline_deltas: dict[str, float] = Field(default_factory=dict)
    series: dict[str, list[Any]] = Field(default_factory=dict)
    artifacts: list[dict[str, Any]] = Field(default_factory=list)
    explanation: dict[str, Any] | None = None
    error: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    duration_seconds: float | None = Field(default=None, ge=0.0)

    @model_validator(mode="after")
    def _compute_duration_if_missing(self) -> AlgorithmRunResult:
        if (
            self.duration_seconds is None
            and self.started_at is not None
            and self.finished_at is not None
        ):
            delta = (self.finished_at - self.started_at).total_seconds()
            self.duration_seconds = max(0.0, delta)
        return self
