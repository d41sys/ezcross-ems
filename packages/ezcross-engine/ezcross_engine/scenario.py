"""Scenario wrapper for engine runs."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ezcross_engine.data import ForecastBundle
from ezcross_engine.district import District


class Scenario(BaseModel):
    """Immutable scenario contract used by all engine algorithms."""

    model_config = ConfigDict(frozen=True)

    name: str
    district: District
    forecasts: ForecastBundle
    horizon_hours: int = Field(ge=1, le=8760, default=168)
    start_offset_hours: int = Field(ge=0, default=0)
    runtime_cadence_minutes: int = Field(default=60, gt=0)
    overrides: dict[str, float] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check_horizon_fits(self) -> Scenario:
        end = self.start_offset_hours + self.horizon_hours
        if end > self.forecasts.horizon_hours:
            raise ValueError(
                "Scenario horizon exceeds available forecast data "
                f"({end} > {self.forecasts.horizon_hours})"
            )
        return self

    def slice_forecasts(self) -> ForecastBundle:
        return self.forecasts.slice(
            self.start_offset_hours,
            self.start_offset_hours + self.horizon_hours,
        )
