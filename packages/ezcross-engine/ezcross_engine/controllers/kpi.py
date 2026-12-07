"""KPI helpers for the building controller."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, field_validator

if TYPE_CHECKING:
    from ezcross_engine.controllers.state import BuildingControllerStepResult


def _reject_bool_numeric(value: object) -> object:
    if isinstance(value, bool):
        raise ValueError("Boolean values are not valid numeric KPI values")
    return value


def _check_step_finite(value: float, field_name: str) -> float:
    if isinstance(value, bool) or not math.isfinite(value):
        raise ValueError(f"Controller step field '{field_name}' must be finite")
    return value


class BuildingControllerKpis(BaseModel):
    model_config = ConfigDict(frozen=True)

    total_heating_energy_kwh: float
    total_cooling_energy_kwh: float
    total_electric_energy_kwh: float
    total_grid_import_kwh: float
    total_grid_export_kwh: float
    total_cost_eur: float | None
    total_co2_kg: float | None
    hours_heating: float
    hours_cooling: float
    hours_setpoint_violation: float

    @field_validator(
        "total_heating_energy_kwh",
        "total_cooling_energy_kwh",
        "total_electric_energy_kwh",
        "total_grid_import_kwh",
        "total_grid_export_kwh",
        "total_cost_eur",
        "total_co2_kg",
        "hours_heating",
        "hours_cooling",
        "hours_setpoint_violation",
        mode="before",
    )
    @classmethod
    def _no_bool(cls, value: object) -> object:
        return _reject_bool_numeric(value)

    @field_validator(
        "total_heating_energy_kwh",
        "total_cooling_energy_kwh",
        "total_electric_energy_kwh",
        "total_grid_import_kwh",
        "total_grid_export_kwh",
        "hours_heating",
        "hours_cooling",
        "hours_setpoint_violation",
        mode="after",
    )
    @classmethod
    def _non_negative_finite(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("KPI value must be finite (no NaN or Inf)")
        if value < 0.0:
            raise ValueError(f"KPI value must be non-negative, got {value}")
        return value

    @field_validator("total_cost_eur", mode="after")
    @classmethod
    def _finite_optional_cost(cls, value: float | None) -> float | None:
        if value is not None and not math.isfinite(value):
            raise ValueError("total_cost_eur must be finite (no NaN or Inf)")
        return value

    @field_validator("total_co2_kg", mode="after")
    @classmethod
    def _non_negative_optional_co2(cls, value: float | None) -> float | None:
        if value is not None:
            if not math.isfinite(value):
                raise ValueError("total_co2_kg must be finite (no NaN or Inf)")
            if value < 0.0:
                raise ValueError(f"total_co2_kg must be non-negative, got {value}")
        return value


def _step_durations_hours(
    series: tuple[BuildingControllerStepResult, ...],
) -> tuple[float, ...]:
    if len(series) == 1:
        return (0.25,)

    deltas: list[float] = []
    for idx in range(len(series) - 1):
        try:
            delta_seconds = (
                series[idx + 1].timestamp - series[idx].timestamp
            ).total_seconds()
        except TypeError as exc:
            raise ValueError(
                "Controller step timestamps must have consistent timezone awareness"
            ) from exc
        if not math.isfinite(delta_seconds) or delta_seconds <= 0.0:
            raise ValueError(
                "Controller step timestamps must be strictly increasing "
                f"(non-positive step delta {delta_seconds}s at index {idx})"
            )
        deltas.append(delta_seconds / 3600.0)
    deltas.append(deltas[-1])
    return tuple(deltas)


def compute_kpis(
    series: tuple[BuildingControllerStepResult, ...],
) -> BuildingControllerKpis:
    if not series:
        return BuildingControllerKpis(
            total_heating_energy_kwh=0.0,
            total_cooling_energy_kwh=0.0,
            total_electric_energy_kwh=0.0,
            total_grid_import_kwh=0.0,
            total_grid_export_kwh=0.0,
            total_cost_eur=0.0,
            total_co2_kg=0.0,
            hours_heating=0.0,
            hours_cooling=0.0,
            hours_setpoint_violation=0.0,
        )

    durations_h = _step_durations_hours(series)
    total_heating = 0.0
    total_cooling = 0.0
    total_electric = 0.0
    total_grid_import = 0.0
    total_grid_export = 0.0
    total_cost = 0.0
    total_co2 = 0.0
    hours_heating = 0.0
    hours_cooling = 0.0
    violations = 0.0
    has_cost = False
    has_co2 = False

    for step, dt_hours in zip(series, durations_h, strict=True):
        demand_kw = _check_step_finite(step.demand_kw, "demand_kw")
        heating_kw = _check_step_finite(step.heating_output_kw, "heating_output_kw")
        cooling_kw = _check_step_finite(step.cooling_output_kw, "cooling_output_kw")
        grid_import_kw = _check_step_finite(step.grid_import_kw, "grid_import_kw")
        grid_export_kw = _check_step_finite(step.grid_export_kw, "grid_export_kw")

        total_heating += heating_kw * dt_hours
        total_cooling += cooling_kw * dt_hours
        total_electric += (demand_kw + heating_kw + cooling_kw) * dt_hours
        total_grid_import += grid_import_kw * dt_hours
        total_grid_export += grid_export_kw * dt_hours

        if heating_kw > 0.0:
            hours_heating += dt_hours
        if cooling_kw > 0.0:
            hours_cooling += dt_hours

        if step.price_value is not None:
            has_cost = True
            price_value = _check_step_finite(step.price_value, "price_value")
            total_cost += grid_import_kw * price_value * dt_hours
        if step.carbon_value is not None:
            has_co2 = True
            carbon_value = _check_step_finite(step.carbon_value, "carbon_value")
            total_co2 += grid_import_kw * carbon_value * dt_hours

        indoor = step.indoor_temperature_c
        heat_sp = step.heating_setpoint_c
        cool_sp = step.cooling_setpoint_c
        if indoor is not None:
            _check_step_finite(indoor, "indoor_temperature_c")
        if heat_sp is not None:
            _check_step_finite(heat_sp, "heating_setpoint_c")
        if cool_sp is not None:
            _check_step_finite(cool_sp, "cooling_setpoint_c")

        if (heat_sp is not None and indoor is not None and indoor < heat_sp) or (
            cool_sp is not None and indoor is not None and indoor > cool_sp
        ):
            violations += dt_hours

    return BuildingControllerKpis(
        total_heating_energy_kwh=total_heating,
        total_cooling_energy_kwh=total_cooling,
        total_electric_energy_kwh=total_electric,
        total_grid_import_kwh=total_grid_import,
        total_grid_export_kwh=total_grid_export,
        total_cost_eur=total_cost if has_cost else None,
        total_co2_kg=total_co2 if has_co2 else None,
        hours_heating=hours_heating,
        hours_cooling=hours_cooling,
        hours_setpoint_violation=violations,
    )
