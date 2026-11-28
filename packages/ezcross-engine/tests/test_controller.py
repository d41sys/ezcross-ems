"""Tests for the single-building controller."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from ezcross_engine.controllers import (
    BuildingControllerConfig,
    BuildingControllerInputs,
    run_building_controller,
)
from ezcross_engine.timeseries import TimeSeries


def _series(kind: str, values: tuple[float, ...], *, unit: str) -> TimeSeries:
    start = datetime(2021, 1, 4, 8, 0, 0)
    return TimeSeries(
        timestamps=tuple(start + timedelta(minutes=15 * i) for i in range(len(values))),
        values=values,
        unit=unit,
        cadence_minutes=15,
        kind=kind,
    )


def _config() -> BuildingControllerConfig:
    return BuildingControllerConfig.model_validate(
        {
            "parameters": {
                "KHEAT": {"default": 1000.0},
                "TIHEAT": {"default": 3600.0},
                "KCOOL": {"default": 1000.0},
                "TICOOL": {"default": 3600.0},
                "ERRORON": {"default": 0.5},
                "ERROROFF": {"default": 0.2},
                "YMAXHEAT": {"default": 5000.0},
                "YMAXCOOL": {"default": 5000.0},
                "TRESHOLDTHEATER": {"default": 18.0},
                "TRESHOLDTCOOLER": {"default": 26.0},
                "U_A_TOTAL": {"default": 150.0},
                "C_TOTAL": {"default": 1_000_000.0},
            },
            "schedules": {
                "heating_setpoint_weekday": {
                    "start_hour": 6,
                    "end_hour": 18,
                    "value": 21.0,
                    "weekdays_only": True,
                },
                "heating_setpoint_weekend": {"start_hour": 8, "end_hour": 12, "value": 20.0},
                "cooling_setpoint_weekday": {
                    "start_hour": 6,
                    "end_hour": 18,
                    "value": 24.0,
                    "weekdays_only": True,
                },
                "cooling_setpoint_weekend": {"start_hour": 8, "end_hour": 12, "value": 25.0},
            },
            "calibrated_parameters": {
                "tight": {"archetype_id": "tight", "overrides": {"U_A_TOTAL": 50.0}}
            },
        }
    )


def test_controller_deterministic() -> None:
    inputs = BuildingControllerInputs(
        config=_config(),
        demand=_series("electric_demand", (2.0, 2.0, 2.0, 2.0), unit="kW"),
        pv_generation=_series("pv_generation", (0.0, 0.0, 0.0, 0.0), unit="kW"),
        outdoor_temperature=_series("outdoor_temperature", (5.0, 5.0, 5.0, 5.0), unit="degC"),
    )
    first = run_building_controller(inputs)
    second = run_building_controller(inputs)
    assert first == second


def test_controller_heats_when_cold() -> None:
    result = run_building_controller(
        BuildingControllerInputs(
            config=_config(),
            demand=_series("electric_demand", (1.0, 1.0, 1.0, 1.0), unit="kW"),
            pv_generation=_series("pv_generation", (0.0, 0.0, 0.0, 0.0), unit="kW"),
            outdoor_temperature=_series("outdoor_temperature", (0.0, 0.0, 0.0, 0.0), unit="degC"),
            initial_indoor_temperature_c=17.0,
        )
    )
    assert any(step.heating_output_kw > 0.0 for step in result.series)


def test_controller_archetype_override_changes_trajectory() -> None:
    base = run_building_controller(
        BuildingControllerInputs(
            config=_config(),
            demand=_series("electric_demand", (1.0, 1.0, 1.0, 1.0), unit="kW"),
            pv_generation=_series("pv_generation", (0.0, 0.0, 0.0, 0.0), unit="kW"),
            outdoor_temperature=_series("outdoor_temperature", (0.0, 0.0, 0.0, 0.0), unit="degC"),
            initial_indoor_temperature_c=17.0,
        )
    )
    override = run_building_controller(
        BuildingControllerInputs(
            config=_config(),
            archetype="tight",
            demand=_series("electric_demand", (1.0, 1.0, 1.0, 1.0), unit="kW"),
            pv_generation=_series("pv_generation", (0.0, 0.0, 0.0, 0.0), unit="kW"),
            outdoor_temperature=_series("outdoor_temperature", (0.0, 0.0, 0.0, 0.0), unit="degC"),
            initial_indoor_temperature_c=17.0,
        )
    )
    assert base.series[-1].indoor_temperature_c != pytest.approx(
        override.series[-1].indoor_temperature_c
    )
