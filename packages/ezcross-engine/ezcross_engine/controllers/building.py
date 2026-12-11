"""Deterministic single-building thermal controller."""

from __future__ import annotations

import math
from datetime import datetime
from typing import Literal

from ezcross_engine.controllers.kpi import compute_kpis
from ezcross_engine.controllers.state import (
    BuildingControllerInputs,
    BuildingControllerRunResult,
    BuildingControllerState,
    BuildingControllerStepResult,
)
from ezcross_engine.timeseries import TimeSeries

HvacMode = Literal["heating", "cooling", "off"]


def _schedule_value(
    inputs: BuildingControllerInputs, prefix: str, at: datetime
) -> float | None:
    suffix = "weekday" if at.weekday() < 5 else "weekend"
    return inputs.config.active_schedule(f"{prefix}_{suffix}", at)


def _aligned_or_zeros(
    series: TimeSeries | None,
    reference: TimeSeries,
    *,
    unit: str,
    kind: str,
) -> TimeSeries:
    if series is None:
        return TimeSeries(
            timestamps=reference.timestamps,
            values=tuple(0.0 for _ in reference.values),
            unit=unit,
            cadence_minutes=reference.cadence_minutes,
            kind=kind,
        )
    return series.aligned_to(reference)


def _has_parameter(inputs: BuildingControllerInputs, name: str) -> bool:
    if name in inputs.config.parameters:
        return True
    if inputs.archetype:
        entry = inputs.config.calibrated_parameters.get(inputs.archetype)
        if entry is not None and name in entry.overrides:
            return True
    return False


def _validated_parameter(
    inputs: BuildingControllerInputs,
    name: str,
    *,
    min_value: float | None = None,
    strictly_positive: bool = False,
) -> float:
    value = inputs.config.effective_parameter(name, inputs.archetype)
    if isinstance(value, bool) or not math.isfinite(value):
        raise ValueError(f"Controller parameter '{name}' must be finite, got {value!r}")
    if strictly_positive and value <= 0.0:
        raise ValueError(
            f"Controller parameter '{name}' must be strictly positive, got {value}"
        )
    if min_value is not None and value < min_value:
        raise ValueError(
            f"Controller parameter '{name}' must be >= {min_value}, got {value}"
        )
    return value


def _assert_finite_series(series: TimeSeries, name: str) -> None:
    for idx, value in enumerate(series.values):
        if isinstance(value, bool) or not math.isfinite(value):
            raise ValueError(
                f"Aligned series '{name}' has non-finite value "
                f"at index {idx}: {value!r}"
            )


def _validate_configured_parameters(inputs: BuildingControllerInputs) -> None:
    err_on = _validated_parameter(inputs, "ERRORON")
    err_off = _validated_parameter(inputs, "ERROROFF")
    if err_off > err_on:
        raise ValueError(
            f"Controller parameter 'ERROROFF' ({err_off}) must not exceed "
            f"'ERRORON' ({err_on})"
        )
    _validated_parameter(inputs, "TRESHOLDTHEATER")
    _validated_parameter(inputs, "TRESHOLDTCOOLER")
    _validated_parameter(inputs, "U_A_TOTAL", min_value=0.0)
    _validated_parameter(inputs, "C_TOTAL", strictly_positive=True)

    for name, min_val, strict_pos in (
        ("KHEAT", 0.0, False),
        ("TIHEAT", None, True),
        ("YMAXHEAT", 0.0, False),
        ("KCOOL", 0.0, False),
        ("TICOOL", None, True),
        ("YMAXCOOL", 0.0, False),
    ):
        if _has_parameter(inputs, name):
            _validated_parameter(
                inputs,
                name,
                min_value=min_val,
                strictly_positive=strict_pos,
            )


def run_building_controller(
    inputs: BuildingControllerInputs,
) -> BuildingControllerRunResult:
    """Pure controller loop with PI-like heating/cooling control."""

    demand = inputs.demand.aligned_to(inputs.demand)
    if demand.cadence_minutes != inputs.runtime_cadence_minutes:
        demand = demand.resample(inputs.runtime_cadence_minutes, method="mean")

    pv = inputs.pv_generation.aligned_to(demand)
    if pv.cadence_minutes != demand.cadence_minutes:
        pv = pv.forward_fill_to(demand.cadence_minutes)

    price = _aligned_or_zeros(inputs.price, demand, unit="EUR/kWh", kind="price")
    carbon = _aligned_or_zeros(
        inputs.carbon_intensity,
        demand,
        unit="kg/kWh",
        kind="co2_intensity",
    )
    outdoor = _aligned_or_zeros(
        inputs.outdoor_temperature,
        demand,
        unit="degC",
        kind="outdoor_temperature",
    )

    _assert_finite_series(demand, "demand")
    _assert_finite_series(pv, "pv_generation")
    _assert_finite_series(price, "price")
    _assert_finite_series(carbon, "carbon_intensity")
    _assert_finite_series(outdoor, "outdoor_temperature")

    if demand.timestamps:
        _validate_configured_parameters(inputs)

    state = BuildingControllerState(
        indoor_temperature_c=inputs.initial_indoor_temperature_c,
        heating_integral=0.0,
        cooling_integral=0.0,
        hvac_mode="off",
        flags={},
    )
    dt_seconds = demand.cadence_minutes * 60
    series: list[BuildingControllerStepResult] = []

    for index, timestamp in enumerate(demand.timestamps):
        heating_setpoint = _schedule_value(inputs, "heating_setpoint", timestamp)
        cooling_setpoint = _schedule_value(inputs, "cooling_setpoint", timestamp)
        indoor = (
            state.indoor_temperature_c
            if state.indoor_temperature_c is not None
            else inputs.initial_indoor_temperature_c
        )

        heat_error = heating_setpoint - indoor if heating_setpoint is not None else 0.0
        cool_error = indoor - cooling_setpoint if cooling_setpoint is not None else 0.0

        err_on = _validated_parameter(inputs, "ERRORON")
        err_off = _validated_parameter(inputs, "ERROROFF")
        t_thr_h = _validated_parameter(inputs, "TRESHOLDTHEATER")
        t_thr_c = _validated_parameter(inputs, "TRESHOLDTCOOLER")

        mode: HvacMode
        if state.hvac_mode == "off":
            if heat_error > err_on and indoor < t_thr_h:
                mode = "heating"
            elif cool_error > err_on and indoor > t_thr_c:
                mode = "cooling"
            else:
                mode = "off"
        elif state.hvac_mode == "heating":
            mode = "heating" if heat_error > err_off else "off"
        else:
            mode = "cooling" if cool_error > err_off else "off"

        heating_output_kw = 0.0
        cooling_output_kw = 0.0
        heating_integral = state.heating_integral
        cooling_integral = state.cooling_integral
        if mode == "heating":
            k_heat = _validated_parameter(inputs, "KHEAT", min_value=0.0)
            ti_heat = _validated_parameter(inputs, "TIHEAT", strictly_positive=True)
            y_max_h = _validated_parameter(inputs, "YMAXHEAT", min_value=0.0) / 1000.0
            heating_integral += heat_error * dt_seconds
            raw_heat_kw = (
                k_heat * heat_error / 1000.0
                + (k_heat / ti_heat) * heating_integral / 1000.0
            )
            if not math.isfinite(raw_heat_kw):
                raise ValueError("Heating PI controller produced a non-finite output")
            heating_output_kw = min(y_max_h, max(0.0, raw_heat_kw))
            cooling_integral = 0.0
        elif mode == "cooling":
            k_cool = _validated_parameter(inputs, "KCOOL", min_value=0.0)
            ti_cool = _validated_parameter(inputs, "TICOOL", strictly_positive=True)
            y_max_c = _validated_parameter(inputs, "YMAXCOOL", min_value=0.0) / 1000.0
            cooling_integral += cool_error * dt_seconds
            raw_cool_kw = (
                k_cool * cool_error / 1000.0
                + (k_cool / ti_cool) * cooling_integral / 1000.0
            )
            if not math.isfinite(raw_cool_kw):
                raise ValueError("Cooling PI controller produced a non-finite output")
            cooling_output_kw = min(y_max_c, max(0.0, raw_cool_kw))
            heating_integral = 0.0

        total_electric_kw = demand.values[index] + heating_output_kw + cooling_output_kw
        net_after_pv_kw = total_electric_kw - pv.values[index]
        grid_import_kw = max(0.0, net_after_pv_kw)
        grid_export_kw = max(0.0, -net_after_pv_kw)

        u_a = _validated_parameter(inputs, "U_A_TOTAL", min_value=0.0)
        thermal_capacity = _validated_parameter(
            inputs, "C_TOTAL", strictly_positive=True
        )
        ambient = outdoor.values[index]
        net_thermal_w = (heating_output_kw - cooling_output_kw) * 1000.0 - u_a * (
            indoor - ambient
        )
        new_indoor = indoor + (net_thermal_w * dt_seconds) / thermal_capacity
        if not math.isfinite(new_indoor):
            raise ValueError("Thermal balance produced a non-finite indoor temperature")

        flags: dict[str, float | int | bool | str] = {
            "mode": mode,
            "heat_error": heat_error,
            "cool_error": cool_error,
        }
        series.append(
            BuildingControllerStepResult(
                timestamp=timestamp,
                demand_kw=demand.values[index],
                pv_kw=pv.values[index],
                net_load_kw=net_after_pv_kw,
                heating_setpoint_c=heating_setpoint,
                cooling_setpoint_c=cooling_setpoint,
                indoor_temperature_c=new_indoor,
                heating_output_kw=heating_output_kw,
                cooling_output_kw=cooling_output_kw,
                grid_import_kw=grid_import_kw,
                grid_export_kw=grid_export_kw,
                price_value=(price.values[index] if inputs.price is not None else None),
                carbon_value=(
                    carbon.values[index]
                    if inputs.carbon_intensity is not None
                    else None
                ),
                controller_flags=flags,
            )
        )
        state = BuildingControllerState(
            indoor_temperature_c=new_indoor,
            heating_integral=heating_integral,
            cooling_integral=cooling_integral,
            hvac_mode=mode,
            flags=flags,
        )

    output = tuple(series)
    return BuildingControllerRunResult(
        series=output,
        kpis=compute_kpis(output),
        metadata={
            "runtime_cadence_minutes": demand.cadence_minutes,
            "archetype": inputs.archetype,
        },
    )
