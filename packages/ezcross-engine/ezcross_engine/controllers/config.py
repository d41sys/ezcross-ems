"""Controller configuration types."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict


class ParameterValue(BaseModel):
    model_config = ConfigDict(frozen=True)

    default: float
    min: float | None = None
    mode: float | None = None
    max: float | None = None


class ScheduleValue(BaseModel):
    model_config = ConfigDict(frozen=True)

    start_hour: int
    end_hour: int
    value: float
    weekdays_only: bool = False


class CalibratedParameterValue(BaseModel):
    model_config = ConfigDict(frozen=True)

    archetype_id: str
    overrides: dict[str, float]


class BuildingControllerConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    parameters: dict[str, ParameterValue]
    schedules: dict[str, ScheduleValue]
    calibrated_parameters: dict[str, CalibratedParameterValue]

    @classmethod
    def from_json(cls, path: Path) -> BuildingControllerConfig:
        return cls.model_validate(json.loads(path.read_text()))

    def effective_parameter(self, name: str, archetype: str | None = None) -> float:
        calibrated = (
            self.calibrated_parameters.get(archetype).overrides
            if archetype and archetype in self.calibrated_parameters
            else {}
        )
        if name in calibrated:
            return calibrated[name]
        if name not in self.parameters:
            raise KeyError(name)
        return self.parameters[name].default

    def active_schedule(self, name: str, at: datetime) -> float | None:
        schedule = self.schedules.get(name)
        if schedule is None:
            raise KeyError(name)
        if schedule.weekdays_only and at.weekday() >= 5:
            return None
        if schedule.start_hour <= at.hour < schedule.end_hour:
            return schedule.value
        return None
