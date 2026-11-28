"""Schemas for the pre-trained forecasting model registry."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel


class ForecastModelOut(BaseModel):
    """A pre-trained forecasting model available for selection."""

    model_id: str
    model_name: str
    model_version: int
    algorithm_id: str
    target_role: str
    resolution_minutes: int
    horizon_steps: int
    created_at: datetime
    artifact_sha256: str
    feature_columns: list[str] = []
    compatible_engine_version: str | None = None
