"""Scenario wrapper for engine runs."""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator

from ezcross_engine.data import ForecastBundle
from ezcross_engine.district import District
from ezcross_engine.timeseries import FiniteFloat, PositiveInt


def _reject_bool(value: object) -> object:
    if isinstance(value, bool) or type(value).__name__ in ("bool", "bool_"):
        raise ValueError("Boolean value is not allowed for a numeric field")
    return value


HorizonHoursInt = Annotated[int, BeforeValidator(_reject_bool), Field(ge=1, le=8760)]
NonNegativeInt = Annotated[int, BeforeValidator(_reject_bool), Field(ge=0)]


class Scenario(BaseModel):
    """Immutable scenario contract used by all engine algorithms."""

    model_config = ConfigDict(frozen=True)

    name: str
    district: District
    forecasts: ForecastBundle
    horizon_hours: HorizonHoursInt = 168
    start_offset_hours: NonNegativeInt = 0
    runtime_cadence_minutes: PositiveInt = 60
    overrides: dict[str, FiniteFloat] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check_horizon_fits(self) -> Scenario:
        if not self.name.strip():
            raise ValueError("Scenario name must be a non-empty string")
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
