"""Controller state and result types."""

from __future__ import annotations

import math
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from ezcross_engine.controllers.config import BuildingControllerConfig
from ezcross_engine.controllers.kpi import BuildingControllerKpis
from ezcross_engine.timeseries import TimeSeries

_MIN_INDOOR_TEMP_C = -100.0
_MAX_INDOOR_TEMP_C = 150.0
_MAX_CADENCE_MINUTES = 1440


def _reject_bool_input(value: object) -> object:
    if isinstance(value, bool):
        raise ValueError("Boolean values are not valid numeric inputs")
    return value


def _validate_flags_dict(
    flags: dict[str, float | int | bool | str],
) -> dict[str, float | int | bool | str]:
    for key, val in flags.items():
        if isinstance(val, float) and not math.isfinite(val):
            raise ValueError(f"Controller flag '{key}' must be finite")
    return flags


def _validate_series_values(
    series: TimeSeries,
    field_name: str,
    *,
    non_negative: bool = False,
    require_non_empty: bool = False,
) -> None:
    if require_non_empty and not series.values:
        raise ValueError(f"'{field_name}' time series must not be empty")
    for idx, value in enumerate(series.values):
        if isinstance(value, bool) or not math.isfinite(value):
            raise ValueError(
                f"'{field_name}' contains non-finite value at index {idx}: {value!r}"
            )
        if non_negative and value < 0.0:
            raise ValueError(
                f"'{field_name}' must be non-negative at index {idx}, got {value}"
            )


class BuildingControllerInputs(BaseModel):
    model_config = ConfigDict(frozen=True)

    config: BuildingControllerConfig
    archetype: str | None = None
    demand: TimeSeries
    pv_generation: TimeSeries
    price: TimeSeries | None = None
    carbon_intensity: TimeSeries | None = None
    outdoor_temperature: TimeSeries | None = None
    initial_indoor_temperature_c: float = 20.0
    runtime_cadence_minutes: int = 15

    @field_validator(
        "initial_indoor_temperature_c", "runtime_cadence_minutes", mode="before"
    )
    @classmethod
    def _no_bool(cls, value: object) -> object:
        return _reject_bool_input(value)

    @field_validator("initial_indoor_temperature_c", mode="after")
    @classmethod
    def _check_initial_temp(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError(
                "initial_indoor_temperature_c must be finite (no NaN or Inf)"
            )
        if not (_MIN_INDOOR_TEMP_C <= value <= _MAX_INDOOR_TEMP_C):
            raise ValueError(
                "initial_indoor_temperature_c must be within "
                f"[{_MIN_INDOOR_TEMP_C}, {_MAX_INDOOR_TEMP_C}] degC, got {value}"
            )
        return value

    @field_validator("runtime_cadence_minutes", mode="after")
    @classmethod
    def _check_cadence(cls, value: int) -> int:
        if not (1 <= value <= _MAX_CADENCE_MINUTES):
            raise ValueError(
                "runtime_cadence_minutes must be in "
                f"[1, {_MAX_CADENCE_MINUTES}], got {value}"
            )
        return value

    @model_validator(mode="after")
    def _check_timeseries_invariants(self) -> BuildingControllerInputs:
        has_demand = len(self.demand.values) > 0
        _validate_series_values(self.demand, "demand", non_negative=True)
        _validate_series_values(
            self.pv_generation,
            "pv_generation",
            non_negative=True,
            require_non_empty=has_demand,
        )
        if self.price is not None:
            _validate_series_values(
                self.price,
                "price",
                non_negative=False,
                require_non_empty=has_demand,
            )
        if self.carbon_intensity is not None:
            _validate_series_values(
                self.carbon_intensity,
                "carbon_intensity",
                non_negative=True,
                require_non_empty=has_demand,
            )
        if self.outdoor_temperature is not None:
            _validate_series_values(
                self.outdoor_temperature,
                "outdoor_temperature",
                non_negative=False,
                require_non_empty=has_demand,
            )
        return self


class BuildingControllerState(BaseModel):
    model_config = ConfigDict(frozen=True)

    indoor_temperature_c: float | None
    heating_integral: float
    cooling_integral: float
    hvac_mode: Literal["heating", "cooling", "off"]
    flags: dict[str, float | int | bool | str]

    @field_validator(
        "indoor_temperature_c", "heating_integral", "cooling_integral", mode="before"
    )
    @classmethod
    def _no_bool(cls, value: object) -> object:
        return _reject_bool_input(value)

    @field_validator(
        "indoor_temperature_c", "heating_integral", "cooling_integral", mode="after"
    )
    @classmethod
    def _must_be_finite(cls, value: float | None) -> float | None:
        if value is not None and not math.isfinite(value):
            raise ValueError("Controller state values must be finite (no NaN or Inf)")
        return value

    @field_validator("flags", mode="after")
    @classmethod
    def _finite_flags(
        cls, value: dict[str, float | int | bool | str]
    ) -> dict[str, float | int | bool | str]:
        return _validate_flags_dict(value)


class BuildingControllerStepResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    timestamp: datetime
    demand_kw: float
    pv_kw: float
    net_load_kw: float
    heating_setpoint_c: float | None
    cooling_setpoint_c: float | None
    indoor_temperature_c: float | None
    heating_output_kw: float
    cooling_output_kw: float
    grid_import_kw: float
    grid_export_kw: float
    price_value: float | None
    carbon_value: float | None
    controller_flags: dict[str, float | int | bool | str]

    @field_validator(
        "demand_kw",
        "pv_kw",
        "net_load_kw",
        "heating_setpoint_c",
        "cooling_setpoint_c",
        "indoor_temperature_c",
        "heating_output_kw",
        "cooling_output_kw",
        "grid_import_kw",
        "grid_export_kw",
        "price_value",
        "carbon_value",
        mode="before",
    )
    @classmethod
    def _no_bool(cls, value: object) -> object:
        return _reject_bool_input(value)

    @field_validator(
        "net_load_kw",
        "heating_setpoint_c",
        "cooling_setpoint_c",
        "indoor_temperature_c",
        "price_value",
        mode="after",
    )
    @classmethod
    def _must_be_finite(cls, value: float | None) -> float | None:
        if value is not None and not math.isfinite(value):
            raise ValueError("Step result numeric fields must be finite")
        return value

    @field_validator(
        "demand_kw",
        "pv_kw",
        "heating_output_kw",
        "cooling_output_kw",
        "grid_import_kw",
        "grid_export_kw",
        mode="after",
    )
    @classmethod
    def _non_negative_finite(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("Step result power fields must be finite")
        if value < 0.0:
            raise ValueError(
                f"Step result power field must be non-negative, got {value}"
            )
        return value

    @field_validator("carbon_value", mode="after")
    @classmethod
    def _non_negative_optional_carbon(cls, value: float | None) -> float | None:
        if value is not None:
            if not math.isfinite(value):
                raise ValueError("carbon_value must be finite")
            if value < 0.0:
                raise ValueError(f"carbon_value must be non-negative, got {value}")
        return value

    @field_validator("controller_flags", mode="after")
    @classmethod
    def _finite_flags(
        cls, value: dict[str, float | int | bool | str]
    ) -> dict[str, float | int | bool | str]:
        return _validate_flags_dict(value)


class BuildingControllerRunResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    series: tuple[BuildingControllerStepResult, ...]
    kpis: BuildingControllerKpis
    metadata: dict[str, Any]
