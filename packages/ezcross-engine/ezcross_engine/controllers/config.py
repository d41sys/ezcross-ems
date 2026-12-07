"""Controller configuration types."""

from __future__ import annotations

import json
import math
from datetime import datetime
from pathlib import Path
from typing import NoReturn

from pydantic import BaseModel, ConfigDict, field_validator, model_validator


def _reject_bool_input(value: object) -> object:
    if isinstance(value, bool):
        raise ValueError("Boolean values are not valid numeric inputs")
    return value


def _require_finite_float(value: float | None) -> float | None:
    if value is not None and not math.isfinite(value):
        raise ValueError("Numeric values must be finite (no NaN or Inf)")
    return value


def _reject_json_constant(constant: str) -> NoReturn:
    raise ValueError(f"Non-finite JSON constant is not allowed: {constant}")


def _validate_config_path(
    path: Path | str,
    *,
    base_dir: Path | str | None = None,
) -> Path:
    if not isinstance(path, (str, Path)):
        raise TypeError("Config path must be a str or Path")
    raw = str(path)
    if not raw.strip():
        raise ValueError("Config path must not be empty")
    if "\x00" in raw or "\n" in raw or "\r" in raw:
        raise ValueError("Config path contains forbidden control characters")

    target = Path(path)
    if ".." in target.parts:
        raise ValueError("Path traversal ('..') is not allowed in config path")

    if base_dir is not None:
        if not isinstance(base_dir, (str, Path)):
            raise TypeError("base_dir must be a str or Path")
        base_raw = str(base_dir)
        if (
            not base_raw.strip()
            or "\x00" in base_raw
            or "\n" in base_raw
            or "\r" in base_raw
        ):
            raise ValueError("Invalid base_dir")
        base_resolved = Path(base_dir).resolve()
        candidate = target if target.is_absolute() else base_resolved / target
        if candidate.is_symlink():
            raise ValueError("Symlink config paths are not allowed")
        resolved = candidate.resolve()
        if not resolved.is_relative_to(base_resolved):
            raise ValueError("Config path escapes base_dir")
        target = resolved

    if target.is_symlink():
        raise ValueError("Symlink config paths are not allowed")
    if not target.exists():
        raise FileNotFoundError(f"Config file not found: {target}")
    if not target.is_file():
        raise ValueError(f"Config path must be a regular file: {target}")
    return target


class ParameterValue(BaseModel):
    model_config = ConfigDict(frozen=True)

    default: float
    min: float | None = None
    mode: float | None = None
    max: float | None = None

    @field_validator("default", "min", "mode", "max", mode="before")
    @classmethod
    def _no_bool(cls, value: object) -> object:
        return _reject_bool_input(value)

    @field_validator("default", "min", "mode", "max", mode="after")
    @classmethod
    def _must_be_finite(cls, value: float | None) -> float | None:
        return _require_finite_float(value)

    @model_validator(mode="after")
    def _check_bounds(self) -> ParameterValue:
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError(f"min ({self.min}) must not exceed max ({self.max})")
        if self.min is not None and self.default < self.min:
            raise ValueError(
                f"default ({self.default}) must not be less than min ({self.min})"
            )
        if self.max is not None and self.default > self.max:
            raise ValueError(
                f"default ({self.default}) must not exceed max ({self.max})"
            )
        if self.mode is not None:
            if self.min is not None and self.mode < self.min:
                raise ValueError(
                    f"mode ({self.mode}) must not be less than min ({self.min})"
                )
            if self.max is not None and self.mode > self.max:
                raise ValueError(f"mode ({self.mode}) must not exceed max ({self.max})")
        return self


class ScheduleValue(BaseModel):
    model_config = ConfigDict(frozen=True)

    start_hour: int
    end_hour: int
    value: float
    weekdays_only: bool = False

    @field_validator("start_hour", "end_hour", "value", mode="before")
    @classmethod
    def _no_bool(cls, value: object) -> object:
        return _reject_bool_input(value)

    @field_validator("value", mode="after")
    @classmethod
    def _must_be_finite(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("Schedule value must be finite (no NaN or Inf)")
        return value

    @model_validator(mode="after")
    def _check_hours(self) -> ScheduleValue:
        if not (0 <= self.start_hour <= 23):
            raise ValueError(f"start_hour must be in [0, 23], got {self.start_hour}")
        if not (1 <= self.end_hour <= 24):
            raise ValueError(f"end_hour must be in [1, 24], got {self.end_hour}")
        if self.start_hour >= self.end_hour:
            raise ValueError(
                f"start_hour ({self.start_hour}) must be less than "
                f"end_hour ({self.end_hour})"
            )
        return self


class CalibratedParameterValue(BaseModel):
    model_config = ConfigDict(frozen=True)

    archetype_id: str
    overrides: dict[str, float]

    @field_validator("archetype_id", mode="after")
    @classmethod
    def _non_empty_archetype_id(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("archetype_id must not be empty")
        return value

    @field_validator("overrides", mode="before")
    @classmethod
    def _no_bool_overrides(cls, value: object) -> object:
        if isinstance(value, dict):
            for key, item in value.items():
                if isinstance(item, bool):
                    raise ValueError(f"Override '{key}' must be numeric, not bool")
        return value

    @field_validator("overrides", mode="after")
    @classmethod
    def _finite_overrides(cls, value: dict[str, float]) -> dict[str, float]:
        for key, item in value.items():
            if not key.strip():
                raise ValueError("Override parameter name must not be empty")
            if not math.isfinite(item):
                raise ValueError(f"Override '{key}' must be finite (no NaN or Inf)")
        return value


class BuildingControllerConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    parameters: dict[str, ParameterValue]
    schedules: dict[str, ScheduleValue]
    calibrated_parameters: dict[str, CalibratedParameterValue]

    @classmethod
    def from_json(
        cls,
        path: Path | str,
        *,
        base_dir: Path | str | None = None,
    ) -> BuildingControllerConfig:
        target = _validate_config_path(path, base_dir=base_dir)
        raw_text = target.read_text(encoding="utf-8")
        payload = json.loads(raw_text, parse_constant=_reject_json_constant)
        if not isinstance(payload, dict):
            raise ValueError("Controller config JSON root must be an object")
        return cls.model_validate(payload)

    def effective_parameter(self, name: str, archetype: str | None = None) -> float:
        calibrated_entry = (
            self.calibrated_parameters.get(archetype) if archetype else None
        )
        calibrated = calibrated_entry.overrides if calibrated_entry is not None else {}
        if name in calibrated:
            value = calibrated[name]
        elif name in self.parameters:
            value = self.parameters[name].default
        else:
            raise KeyError(name)
        if isinstance(value, bool) or not math.isfinite(value):
            raise ValueError(
                f"Parameter '{name}' must be a finite number, got {value!r}"
            )
        return value

    def active_schedule(self, name: str, at: datetime) -> float | None:
        schedule = self.schedules.get(name)
        if schedule is None:
            raise KeyError(name)
        if schedule.weekdays_only and at.weekday() >= 5:
            return None
        if schedule.start_hour <= at.hour < schedule.end_hour:
            return schedule.value
        return None
