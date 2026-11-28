"""KPI helpers for the building controller."""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict

if TYPE_CHECKING:
    from ezcross_engine.controllers.state import BuildingControllerStepResult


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

    dt_hours = (
        (series[1].timestamp - series[0].timestamp).total_seconds() / 3600.0
        if len(series) > 1
        else 0.25
    )
    total_cost = 0.0
    total_co2 = 0.0
    has_cost = any(step.price_value is not None for step in series)
    has_co2 = any(step.carbon_value is not None for step in series)
    violations = 0.0

    for step in series:
        if step.price_value is not None:
            total_cost += step.grid_import_kw * step.price_value * dt_hours
        if step.carbon_value is not None:
            total_co2 += step.grid_import_kw * step.carbon_value * dt_hours

        if (
            step.heating_setpoint_c is not None
            and step.indoor_temperature_c is not None
            and step.indoor_temperature_c < step.heating_setpoint_c
        ) or (
            step.cooling_setpoint_c is not None
            and step.indoor_temperature_c is not None
            and step.indoor_temperature_c > step.cooling_setpoint_c
        ):
            violations += dt_hours

    return BuildingControllerKpis(
        total_heating_energy_kwh=sum(step.heating_output_kw for step in series) * dt_hours,
        total_cooling_energy_kwh=sum(step.cooling_output_kw for step in series) * dt_hours,
        total_electric_energy_kwh=sum(
            step.demand_kw + step.heating_output_kw + step.cooling_output_kw
            for step in series
        )
        * dt_hours,
        total_grid_import_kwh=sum(step.grid_import_kw for step in series) * dt_hours,
        total_grid_export_kwh=sum(step.grid_export_kw for step in series) * dt_hours,
        total_cost_eur=total_cost if has_cost else None,
        total_co2_kg=total_co2 if has_co2 else None,
        hours_heating=sum(1 for step in series if step.heating_output_kw > 0) * dt_hours,
        hours_cooling=sum(1 for step in series if step.cooling_output_kw > 0) * dt_hours,
        hours_setpoint_violation=violations,
    )
