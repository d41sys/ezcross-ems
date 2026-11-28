"""Controller state and result types."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from ezcross_engine.controllers.config import BuildingControllerConfig
from ezcross_engine.controllers.kpi import BuildingControllerKpis
from ezcross_engine.timeseries import TimeSeries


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


class BuildingControllerState(BaseModel):
    model_config = ConfigDict(frozen=True)

    indoor_temperature_c: float | None
    heating_integral: float
    cooling_integral: float
    hvac_mode: Literal["heating", "cooling", "off"]
    flags: dict[str, float | int | bool | str]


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


class BuildingControllerRunResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    series: tuple[BuildingControllerStepResult, ...]
    kpis: BuildingControllerKpis
    metadata: dict[str, Any]
