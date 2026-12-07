"""Schemas for the pre-trained forecasting model registry."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class ForecastModelOut(BaseModel):
    """A pre-trained forecasting model available for selection."""

    model_config = ConfigDict(allow_inf_nan=False)

    model_id: str
    model_name: str
    model_version: int = Field(ge=1)
    algorithm_id: str
    target_role: str
    resolution_minutes: int = Field(gt=0)
    horizon_steps: int = Field(gt=0)
    created_at: datetime
    artifact_sha256: str
    feature_columns: list[str] = Field(default_factory=list)
    compatible_engine_version: str | None = None
