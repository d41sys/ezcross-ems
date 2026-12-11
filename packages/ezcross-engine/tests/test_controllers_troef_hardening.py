"""Hardening unit tests for ezcross-engine controllers and TROEF helpers."""

from __future__ import annotations

import json
import math
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pandas as pd
import pytest
import xarray as xr
from pydantic import ValidationError

from ezcross_engine.controllers.building import run_building_controller
from ezcross_engine.controllers.config import (
    BuildingControllerConfig,
    CalibratedParameterValue,
    ParameterValue,
    ScheduleValue,
)
from ezcross_engine.controllers.kpi import BuildingControllerKpis, compute_kpis
from ezcross_engine.controllers.state import (
    BuildingControllerInputs,
    BuildingControllerState,
    BuildingControllerStepResult,
)
from ezcross_engine.results import AlgorithmMetadata, OptimisationStatus, Solution
from ezcross_engine.timeseries import TimeSeries
from ezcross_engine.troef_capture import (
    build_capture_summary,
    normalize_retrofit_label,
    parse_runtime_log,
)
from ezcross_engine.troef_csv import (
    TROEF_CSV_COLUMNS,
    build_troef_result_dataframe,
    read_troef_result_csv,
    write_troef_result_csv,
)


def _make_series(
    kind: str,
    values: tuple[float, ...],
    *,
    unit: str = "kW",
    start: datetime | None = None,
    cadence_minutes: int = 15,
) -> TimeSeries:
    base = start or datetime(2024, 1, 8, 8, 0, 0)  # Monday
    return TimeSeries(
        timestamps=tuple(
            base + timedelta(minutes=cadence_minutes * i) for i in range(len(values))
        ),
        values=values,
        unit=unit,
        cadence_minutes=cadence_minutes,
        kind=kind,
    )


def _valid_config_dict() -> dict[str, Any]:
    return {
        "parameters": {
            "KHEAT": {"default": 1000.0, "min": 0.0, "max": 5000.0},
            "TIHEAT": {"default": 3600.0, "min": 60.0, "max": 7200.0},
            "KCOOL": {"default": 1000.0, "min": 0.0, "max": 5000.0},
            "TICOOL": {"default": 3600.0, "min": 60.0, "max": 7200.0},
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
            "heating_setpoint_weekend": {
                "start_hour": 8,
                "end_hour": 12,
                "value": 20.0,
            },
            "cooling_setpoint_weekday": {
                "start_hour": 6,
                "end_hour": 18,
                "value": 24.0,
                "weekdays_only": True,
            },
            "cooling_setpoint_weekend": {
                "start_hour": 8,
                "end_hour": 12,
                "value": 25.0,
            },
        },
        "calibrated_parameters": {
            "tight": {"archetype_id": "tight", "overrides": {"U_A_TOTAL": 50.0}}
        },
    }


def _valid_config(
    overrides: dict[str, float] | None = None,
) -> BuildingControllerConfig:
    payload = _valid_config_dict()
    if overrides:
        for key, value in overrides.items():
            payload["parameters"][key] = {"default": value}
    return BuildingControllerConfig.model_validate(payload)


def _valid_step(
    *,
    timestamp: datetime,
    demand_kw: float = 2.0,
    pv_kw: float = 0.5,
    heating_output_kw: float = 1.0,
    cooling_output_kw: float = 0.0,
    grid_import_kw: float = 2.5,
    grid_export_kw: float = 0.0,
    indoor_temperature_c: float | None = 20.0,
    heating_setpoint_c: float | None = 21.0,
    cooling_setpoint_c: float | None = 24.0,
    price_value: float | None = 0.25,
    carbon_value: float | None = 0.3,
) -> BuildingControllerStepResult:
    return BuildingControllerStepResult(
        timestamp=timestamp,
        demand_kw=demand_kw,
        pv_kw=pv_kw,
        net_load_kw=grid_import_kw - grid_export_kw,
        heating_setpoint_c=heating_setpoint_c,
        cooling_setpoint_c=cooling_setpoint_c,
        indoor_temperature_c=indoor_temperature_c,
        heating_output_kw=heating_output_kw,
        cooling_output_kw=cooling_output_kw,
        grid_import_kw=grid_import_kw,
        grid_export_kw=grid_export_kw,
        price_value=price_value,
        carbon_value=carbon_value,
        controller_flags={"mode": "heating"},
    )


def _valid_solution(
    *,
    n_steps: int = 4,
    extra_vars: dict[str, Any] | None = None,
    extra_info: dict[str, Any] | None = None,
    times: object = None,
    drop_vars: tuple[str, ...] = (),
) -> Solution:
    if times is None:
        times = pd.date_range("2024-01-01 00:00", periods=n_steps, freq="h").to_numpy()
    data_vars: dict[str, Any] = {
        "battery_charge_kw": ("time", np.full(n_steps, 1.0, dtype=np.float64)),
        "battery_discharge_kw": ("time", np.zeros(n_steps, dtype=np.float64)),
        "grid_import_kw": ("time", np.full(n_steps, 3.0, dtype=np.float64)),
        "grid_export_kw": ("time", np.zeros(n_steps, dtype=np.float64)),
        "pv_kw": ("time", np.full(n_steps, 2.0, dtype=np.float64)),
        "demand_kw": ("time", np.full(n_steps, 4.0, dtype=np.float64)),
        "soc_kwh": ("time", np.full(n_steps, 6.0, dtype=np.float64)),
    }
    for name in drop_vars:
        data_vars.pop(name, None)
    if extra_vars:
        data_vars.update(extra_vars)
    dataset = xr.Dataset(data_vars=data_vars, coords={"time": times})
    return Solution(
        status=OptimisationStatus.OPTIMAL,
        sequences=dataset,
        scalars={},
        metadata=AlgorithmMetadata(
            name="milp",
            solver="highs",
            extra_info=extra_info
            if extra_info is not None
            else {"battery_capacity_kwh": 12.0},
        ),
    )


# ---------------------------------------------------------------------------
# controllers/config.py
# ---------------------------------------------------------------------------


class TestControllerConfigHardening:
    @pytest.mark.parametrize(
        "kwargs",
        [
            {"default": float("nan")},
            {"default": float("inf")},
            {"default": float("-inf")},
            {"default": 1.0, "min": float("nan")},
            {"default": 1.0, "max": float("inf")},
            {"default": 1.0, "mode": float("-inf")},
            {"default": True},
            {"default": 1.0, "min": False},
            {"default": 5.0, "min": 10.0, "max": 2.0},
            {"default": 1.0, "min": 2.0, "max": 5.0},
            {"default": 6.0, "min": 2.0, "max": 5.0},
            {"default": 3.0, "min": 2.0, "max": 5.0, "mode": 1.0},
            {"default": 3.0, "min": 2.0, "max": 5.0, "mode": 6.0},
        ],
    )
    def test_parameter_value_rejects_invalid_inputs(
        self, kwargs: dict[str, Any]
    ) -> None:
        with pytest.raises(ValidationError):
            ParameterValue(**kwargs)

    def test_parameter_value_accepts_valid_bounds(self) -> None:
        param = ParameterValue(default=3.0, min=1.0, mode=2.5, max=5.0)
        assert param.default == 3.0

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"start_hour": -1, "end_hour": 12, "value": 20.0},
            {"start_hour": 24, "end_hour": 24, "value": 20.0},
            {"start_hour": 0, "end_hour": 0, "value": 20.0},
            {"start_hour": 0, "end_hour": 25, "value": 20.0},
            {"start_hour": 12, "end_hour": 12, "value": 20.0},
            {"start_hour": 18, "end_hour": 6, "value": 20.0},
            {"start_hour": 6, "end_hour": 18, "value": float("nan")},
            {"start_hour": 6, "end_hour": 18, "value": float("inf")},
            {"start_hour": True, "end_hour": 18, "value": 20.0},
            {"start_hour": 6, "end_hour": True, "value": 20.0},
            {"start_hour": 6, "end_hour": 18, "value": False},
        ],
    )
    def test_schedule_value_rejects_invalid_inputs(
        self, kwargs: dict[str, Any]
    ) -> None:
        with pytest.raises(ValidationError):
            ScheduleValue(**kwargs)

    def test_schedule_value_full_day_boundary(self) -> None:
        sched = ScheduleValue(start_hour=0, end_hour=24, value=21.0)
        assert sched.start_hour == 0
        assert sched.end_hour == 24

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"archetype_id": "", "overrides": {"U_A_TOTAL": 100.0}},
            {"archetype_id": "   ", "overrides": {"U_A_TOTAL": 100.0}},
            {"archetype_id": "a", "overrides": {"": 100.0}},
            {"archetype_id": "a", "overrides": {"U_A_TOTAL": float("nan")}},
            {"archetype_id": "a", "overrides": {"U_A_TOTAL": float("inf")}},
            {"archetype_id": "a", "overrides": {"U_A_TOTAL": True}},
        ],
    )
    def test_calibrated_parameter_value_rejects_invalid_inputs(
        self, kwargs: dict[str, Any]
    ) -> None:
        with pytest.raises(ValidationError):
            CalibratedParameterValue(**kwargs)

    def test_from_json_valid_and_base_dir(self, tmp_path: Path) -> None:
        cfg_file = tmp_path / "controller.json"
        cfg_file.write_text(json.dumps(_valid_config_dict()), encoding="utf-8")

        loaded = BuildingControllerConfig.from_json(cfg_file)
        loaded_rel = BuildingControllerConfig.from_json(
            "controller.json", base_dir=tmp_path
        )
        assert loaded == loaded_rel
        assert loaded.effective_parameter("U_A_TOTAL", "tight") == 50.0
        assert loaded.effective_parameter("U_A_TOTAL") == 150.0
        with pytest.raises(KeyError):
            loaded.effective_parameter("UNKNOWN")
        with pytest.raises(KeyError):
            loaded.active_schedule("missing", datetime(2024, 1, 8, 9, 0))
        assert (
            loaded.active_schedule(
                "heating_setpoint_weekday", datetime(2024, 1, 6, 9, 0)
            )
            is None
        )

    @pytest.mark.parametrize("bad_literal", ["NaN", "Infinity", "-Infinity"])
    def test_from_json_rejects_non_finite_json_constants(
        self, tmp_path: Path, bad_literal: str
    ) -> None:
        cfg_file = tmp_path / "bad_const.json"
        raw = json.dumps(_valid_config_dict()).replace("150.0", bad_literal, 1)
        cfg_file.write_text(raw, encoding="utf-8")
        with pytest.raises(ValueError, match="Non-finite JSON constant"):
            BuildingControllerConfig.from_json(cfg_file)

    def test_from_json_rejects_non_object_root(self, tmp_path: Path) -> None:
        cfg_file = tmp_path / "list.json"
        cfg_file.write_text("[]", encoding="utf-8")
        with pytest.raises(ValueError, match="must be an object"):
            BuildingControllerConfig.from_json(cfg_file)

    def test_from_json_path_hardening(self, tmp_path: Path) -> None:
        real_file = tmp_path / "ok.json"
        real_file.write_text(json.dumps(_valid_config_dict()), encoding="utf-8")
        outside = tmp_path.parent / "outside_409_test.json"

        link_inside = tmp_path / "link.json"
        link_inside.symlink_to(real_file)

        with pytest.raises(TypeError):
            BuildingControllerConfig.from_json(123)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="empty"):
            BuildingControllerConfig.from_json("   ")
        with pytest.raises(ValueError, match="control characters"):
            BuildingControllerConfig.from_json("bad\x00.json")
        with pytest.raises(ValueError, match="control characters"):
            BuildingControllerConfig.from_json("bad\n.json")
        with pytest.raises(ValueError, match="Path traversal"):
            BuildingControllerConfig.from_json("../ok.json", base_dir=tmp_path)
        with pytest.raises(ValueError, match="Symlink"):
            BuildingControllerConfig.from_json(link_inside)
        with pytest.raises(ValueError, match="Symlink"):
            BuildingControllerConfig.from_json("link.json", base_dir=tmp_path)
        with pytest.raises(ValueError, match="escapes base_dir"):
            BuildingControllerConfig.from_json(outside, base_dir=tmp_path)
        with pytest.raises(ValueError, match="Invalid base_dir"):
            BuildingControllerConfig.from_json("ok.json", base_dir="  ")
        with pytest.raises(FileNotFoundError):
            BuildingControllerConfig.from_json(tmp_path / "missing.json")
        with pytest.raises(ValueError, match="regular file"):
            BuildingControllerConfig.from_json(tmp_path)


# ---------------------------------------------------------------------------
# controllers/state.py
# ---------------------------------------------------------------------------


class TestControllerStateHardening:
    @pytest.mark.parametrize(
        "field,value",
        [
            ("initial_indoor_temperature_c", float("nan")),
            ("initial_indoor_temperature_c", float("inf")),
            ("initial_indoor_temperature_c", -101.0),
            ("initial_indoor_temperature_c", 151.0),
            ("initial_indoor_temperature_c", True),
            ("runtime_cadence_minutes", 0),
            ("runtime_cadence_minutes", -15),
            ("runtime_cadence_minutes", 1441),
            ("runtime_cadence_minutes", True),
        ],
    )
    def test_inputs_reject_invalid_scalars(self, field: str, value: object) -> None:
        kwargs: dict[str, Any] = {
            "config": _valid_config(),
            "demand": _make_series("electric_demand", (1.0, 2.0)),
            "pv_generation": _make_series("pv_generation", (0.5, 0.5)),
            field: value,
        }
        with pytest.raises(ValidationError):
            BuildingControllerInputs(**kwargs)

    @pytest.mark.parametrize(
        "field,bad_values,message",
        [
            ("demand", (1.0, float("nan")), "'demand' contains non-finite value"),
            ("demand", (1.0, -0.1), "'demand' must be non-negative"),
            (
                "pv_generation",
                (0.0, float("inf")),
                "'pv_generation' contains non-finite value",
            ),
            ("pv_generation", (-1.0, 0.0), "'pv_generation' must be non-negative"),
            ("price", (0.1, float("nan")), "'price' contains non-finite value"),
            (
                "carbon_intensity",
                (0.2, -0.05),
                "'carbon_intensity' must be non-negative",
            ),
            (
                "carbon_intensity",
                (0.2, float("inf")),
                "'carbon_intensity' contains non-finite value",
            ),
            (
                "outdoor_temperature",
                (10.0, float("-inf")),
                "'outdoor_temperature' contains non-finite value",
            ),
        ],
    )
    def test_inputs_reject_invalid_series_values(
        self, field: str, bad_values: tuple[float, ...], message: str
    ) -> None:
        if all(math.isfinite(v) for v in bad_values):
            series = _make_series(field, bad_values)
        else:
            # TimeSeries already rejects NaN/Inf; bypass it to reach the inputs guard.
            with pytest.raises(ValidationError, match="finite number"):
                _make_series(field, bad_values)
            series = _make_series(field, (0.0, 0.0)).model_copy(
                update={"values": bad_values}
            )
        kwargs: dict[str, Any] = {
            "config": _valid_config(),
            "demand": _make_series("electric_demand", (1.0, 2.0)),
            "pv_generation": _make_series("pv_generation", (0.5, 0.5)),
            field: series,
        }
        with pytest.raises(ValidationError, match=message):
            BuildingControllerInputs(**kwargs)

    def test_inputs_allow_negative_price_and_outdoor_temp(self) -> None:
        inputs = BuildingControllerInputs(
            config=_valid_config(),
            demand=_make_series("electric_demand", (1.0, 2.0)),
            pv_generation=_make_series("pv_generation", (0.0, 0.5)),
            price=_make_series("price", (-0.05, 0.15), unit="EUR/kWh"),
            outdoor_temperature=_make_series(
                "outdoor_temperature", (-12.5, -10.0), unit="degC"
            ),
        )
        assert inputs.price is not None
        assert inputs.price.values[0] == -0.05

    def test_inputs_reject_empty_companion_series_when_demand_non_empty(self) -> None:
        empty_pv = _make_series("pv_generation", ())
        with pytest.raises(ValidationError, match="must not be empty"):
            BuildingControllerInputs(
                config=_valid_config(),
                demand=_make_series("electric_demand", (1.0,)),
                pv_generation=empty_pv,
            )

    def test_state_and_step_result_reject_non_finite_bool_and_negative_power(
        self,
    ) -> None:
        with pytest.raises(ValidationError):
            BuildingControllerState(
                indoor_temperature_c=float("nan"),
                heating_integral=0.0,
                cooling_integral=0.0,
                hvac_mode="off",
                flags={},
            )
        with pytest.raises(ValidationError):
            BuildingControllerState(
                indoor_temperature_c=20.0,
                heating_integral=True,
                cooling_integral=0.0,
                hvac_mode="off",
                flags={},
            )
        with pytest.raises(ValidationError):
            BuildingControllerState(
                indoor_temperature_c=20.0,
                heating_integral=0.0,
                cooling_integral=0.0,
                hvac_mode="off",
                flags={"bad": float("inf")},
            )

        ts = datetime(2024, 1, 8, 8, 0, 0)
        with pytest.raises(ValidationError):
            _valid_step(timestamp=ts, demand_kw=-1.0)
        with pytest.raises(ValidationError):
            _valid_step(timestamp=ts, carbon_value=-0.1)
        with pytest.raises(ValidationError):
            _valid_step(timestamp=ts, heating_output_kw=float("nan"))
        with pytest.raises(ValidationError):
            BuildingControllerStepResult(
                timestamp=ts,
                demand_kw=1.0,
                pv_kw=0.0,
                net_load_kw=1.0,
                heating_setpoint_c=21.0,
                cooling_setpoint_c=24.0,
                indoor_temperature_c=20.0,
                heating_output_kw=0.0,
                cooling_output_kw=0.0,
                grid_import_kw=1.0,
                grid_export_kw=0.0,
                price_value=-0.10,
                carbon_value=0.0,
                controller_flags={"x": float("nan")},
            )


# ---------------------------------------------------------------------------
# controllers/kpi.py
# ---------------------------------------------------------------------------


class TestControllerKpiHardening:
    def test_kpi_model_rejects_invalid_values(self) -> None:
        base = {
            "total_heating_energy_kwh": 1.0,
            "total_cooling_energy_kwh": 0.0,
            "total_electric_energy_kwh": 2.0,
            "total_grid_import_kwh": 2.0,
            "total_grid_export_kwh": 0.0,
            "total_cost_eur": -0.5,
            "total_co2_kg": 0.5,
            "hours_heating": 0.5,
            "hours_cooling": 0.0,
            "hours_setpoint_violation": 0.25,
        }
        valid = BuildingControllerKpis(**base)
        assert valid.total_cost_eur == -0.5

        for key, bad_val in (
            ("total_heating_energy_kwh", -0.1),
            ("total_electric_energy_kwh", float("nan")),
            ("total_cost_eur", float("inf")),
            ("total_co2_kg", -0.01),
            ("hours_heating", True),
        ):
            payload = dict(base)
            payload[key] = bad_val
            with pytest.raises(ValidationError):
                BuildingControllerKpis(**payload)

    def test_compute_kpis_empty_and_single_step(self) -> None:
        empty = compute_kpis(())
        assert empty.total_electric_energy_kwh == 0.0
        assert empty.total_cost_eur == 0.0

        step = _valid_step(timestamp=datetime(2024, 1, 8, 8, 0))
        single = compute_kpis((step,))
        assert single.total_heating_energy_kwh == pytest.approx(0.25)
        assert single.hours_heating == pytest.approx(0.25)
        assert single.hours_setpoint_violation == pytest.approx(0.25)

    def test_compute_kpis_rejects_non_increasing_and_mixed_tz_timestamps(self) -> None:
        t0 = datetime(2024, 1, 8, 8, 0)
        with pytest.raises(ValueError, match="strictly increasing"):
            compute_kpis((_valid_step(timestamp=t0), _valid_step(timestamp=t0)))

        with pytest.raises(ValueError, match="strictly increasing"):
            compute_kpis(
                (
                    _valid_step(timestamp=t0 + timedelta(minutes=15)),
                    _valid_step(timestamp=t0),
                )
            )

        with pytest.raises(ValueError, match="consistent timezone awareness"):
            compute_kpis(
                (
                    _valid_step(timestamp=t0),
                    _valid_step(timestamp=datetime(2024, 1, 8, 8, 15, tzinfo=UTC)),
                )
            )

    def test_compute_kpis_rejects_non_finite_duck_typed_step(self) -> None:
        bad_step = SimpleNamespace(
            timestamp=datetime(2024, 1, 8, 8, 0),
            demand_kw=float("nan"),
            heating_output_kw=0.0,
            cooling_output_kw=0.0,
            grid_import_kw=0.0,
            grid_export_kw=0.0,
            price_value=None,
            carbon_value=None,
            indoor_temperature_c=20.0,
            heating_setpoint_c=21.0,
            cooling_setpoint_c=24.0,
        )
        with pytest.raises(ValueError, match="must be finite"):
            compute_kpis((bad_step,))  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# controllers/building.py
# ---------------------------------------------------------------------------


class TestBuildingControllerHardening:
    @pytest.mark.parametrize(
        "overrides,match",
        [
            ({"ERRORON": 0.2, "ERROROFF": 0.5}, "ERROROFF"),
            ({"U_A_TOTAL": -1.0}, "U_A_TOTAL"),
            ({"C_TOTAL": 0.0}, "C_TOTAL"),
            ({"C_TOTAL": -100.0}, "C_TOTAL"),
            ({"KHEAT": -10.0}, "KHEAT"),
            ({"TIHEAT": 0.0}, "TIHEAT"),
            ({"YMAXHEAT": -1.0}, "YMAXHEAT"),
            ({"KCOOL": -5.0}, "KCOOL"),
            ({"TICOOL": -60.0}, "TICOOL"),
            ({"YMAXCOOL": -1.0}, "YMAXCOOL"),
        ],
    )
    def test_run_controller_rejects_invalid_physics_parameters(
        self, overrides: dict[str, float], match: str
    ) -> None:
        inputs = BuildingControllerInputs(
            config=_valid_config(overrides),
            demand=_make_series("electric_demand", (1.0, 1.0)),
            pv_generation=_make_series("pv_generation", (0.0, 0.0)),
            outdoor_temperature=_make_series(
                "outdoor_temperature", (5.0, 5.0), unit="degC"
            ),
        )
        with pytest.raises(ValueError, match=match):
            run_building_controller(inputs)

    def test_run_controller_cooling_and_negative_prices(self) -> None:
        inputs = BuildingControllerInputs(
            config=_valid_config(),
            demand=_make_series("electric_demand", (1.0, 1.0, 1.0, 1.0)),
            pv_generation=_make_series("pv_generation", (0.0, 0.0, 0.0, 0.0)),
            price=_make_series("price", (-0.10, -0.10, 0.20, 0.20), unit="EUR/kWh"),
            carbon_intensity=_make_series(
                "co2_intensity", (0.3, 0.3, 0.3, 0.3), unit="kg/kWh"
            ),
            outdoor_temperature=_make_series(
                "outdoor_temperature", (34.0, 34.0, 34.0, 34.0), unit="degC"
            ),
            initial_indoor_temperature_c=27.5,
        )
        result = run_building_controller(inputs)
        assert any(step.cooling_output_kw > 0.0 for step in result.series)
        assert all(
            math.isfinite(step.indoor_temperature_c or 0.0) for step in result.series
        )
        assert result.kpis.total_co2_kg is not None
        assert result.kpis.total_co2_kg >= 0.0
        assert result.kpis.total_cost_eur is not None
        assert math.isfinite(result.kpis.total_cost_eur)

    def test_run_controller_detects_thermal_overflow(self) -> None:
        inputs = BuildingControllerInputs(
            config=_valid_config({"C_TOTAL": 1e-305, "YMAXHEAT": 1e10}),
            demand=_make_series("electric_demand", (1.0, 1.0)),
            pv_generation=_make_series("pv_generation", (0.0, 0.0)),
            outdoor_temperature=_make_series(
                "outdoor_temperature", (0.0, 0.0), unit="degC"
            ),
            initial_indoor_temperature_c=15.0,
        )
        with pytest.raises(ValueError, match="non-finite"):
            run_building_controller(inputs)


# ---------------------------------------------------------------------------
# troef_capture.py
# ---------------------------------------------------------------------------


def _valid_troef_capture_payloads() -> tuple[
    dict[str, Any], dict[str, Any], dict[str, Any], str
]:
    building_response: dict[str, Any] = {
        "building": {
            "bu_name": "CampusA",
            "bu_power_contract": "250.0",
            "bu_demand_file": "buildings/inputData/1/demand.csv",
            "bu_building_param_file": "buildings/inputData/1/params.txt",
            "bu_is_thermal": "0",
            "bu_group_building_name": "A,B",
            "bu_model_to_simulation": "2",
            "bu_weather_address": "Eindhoven",
            "bu_retrofit_select": "basecase",
            "bu_retrofit_params": "",
        },
        "pv": {"pv_id": "1", "pv_file": "buildings/inputData/1/pv.csv"},
        "battery": {
            "bat_cycle": "1",
            "bat_power_use": "100.0",
            "bat_soc_max": "90.0",
            "bat_soc_min": "10.0",
            "bat_init_cap": "200.0",
            "bat_soc_last": "50.0",
            "bat_limit_rate": "100.0",
            "bat_eff_ch": "95.0",
            "bat_eff_dis": "95.0",
        },
    }
    simulation_row: dict[str, Any] = {
        "sim_id": "42",
        "sim_pv_factor": "1.0",
        "sim_bat_cycle": "1",
        "sim_bat_soc_max": "90.0",
        "sim_bat_soc_min": "10.0",
        "sim_bat_soc_last": "50.0",
        "sim_bat_power_use": "100.0",
        "sim_power_contract": "250.0",
        "sim_bat_cap": "200.0",
        "sim_bat_lim": "100.0",
        "sim_bat_ch_eff": "95.0",
        "sim_bat_disch_eff": "95.0",
        "sim_is_thermal": "0",
        "sim_model_to_simulation": "2",
        "sim_retrofit_select": "basecase",
        "sim_retrofit_params": "",
    }
    simulation_data: dict[str, Any] = {"bu_name": "CampusA"}
    runtime_log = "Building Name : CampusA\nRetrofit Package : ['Basecase']\n"
    return building_response, simulation_row, simulation_data, runtime_log


class TestTroefCaptureHardening:
    def test_parse_runtime_log_rejects_non_string_and_keeps_lines_isolated(
        self,
    ) -> None:
        with pytest.raises(TypeError, match="must be a string"):
            parse_runtime_log(123)  # type: ignore[arg-type]

        parsed = parse_runtime_log("Building Name:\nWeather Address: Eindhoven\n")
        assert "Building Name" not in parsed
        assert parsed["Weather Address"] == "Eindhoven"
        assert parsed["mid_max"] is None
        assert normalize_retrofit_label("['intermediate']") == "Intermediate"

    def test_build_capture_summary_rejects_non_mappings(self) -> None:
        b_resp, sim_row, sim_data, log_text = _valid_troef_capture_payloads()
        with pytest.raises(TypeError):
            build_capture_summary(
                "not-a-dict",  # type: ignore[arg-type]
                sim_row,
                sim_data,
                log_text,
            )
        b_resp_bad = dict(b_resp, battery=["not", "a", "mapping"])
        with pytest.raises(TypeError, match="must be a mapping"):
            build_capture_summary(b_resp_bad, sim_row, sim_data, log_text)

    @pytest.mark.parametrize(
        "sim_overrides,match",
        [
            ({"sim_bat_cap": float("nan")}, "Non-finite"),
            ({"sim_bat_cap": float("inf")}, "Non-finite"),
            ({"sim_bat_cap": "NaN"}, "must be finite"),
            ({"sim_bat_cap": "inf"}, "must be finite"),
            ({"sim_bat_cap": "not-a-number"}, "must be numeric"),
            ({"sim_bat_cap": True}, "Boolean value"),
            ({"sim_bat_cap": "-10"}, ">= 0.0"),
            ({"sim_power_contract": "-1"}, ">= 0.0"),
            ({"sim_pv_factor": "-0.5"}, ">= 0.0"),
            ({"sim_bat_power_use": "120"}, "<= 100.0"),
            ({"sim_bat_soc_min": "95", "sim_bat_soc_max": "90"}, "soc_min_pct"),
            (
                {
                    "sim_bat_soc_min": "20",
                    "sim_bat_soc_max": "80",
                    "sim_bat_soc_last": "10",
                },
                "soc_last_pct",
            ),
            (
                {
                    "sim_bat_soc_min": "20",
                    "sim_bat_soc_max": "80",
                    "sim_bat_soc_last": "90",
                },
                "soc_last_pct",
            ),
            ({"sim_bat_ch_eff": "0"}, "> 0.0"),
            ({"sim_bat_ch_eff": "105"}, "<= 100.0"),
            ({"sim_bat_disch_eff": "-5"}, "> 0.0"),
        ],
    )
    def test_build_capture_summary_enforces_numeric_and_soc_efficiency_invariants(
        self, sim_overrides: dict[str, Any], match: str
    ) -> None:
        b_resp, sim_row, sim_data, log_text = _valid_troef_capture_payloads()
        sim_row.update(sim_overrides)
        with pytest.raises(ValueError, match=match):
            build_capture_summary(b_resp, sim_row, sim_data, log_text)

    @pytest.mark.parametrize(
        "bad_path",
        [
            "../secrets/demand.csv",
            "buildings/../../etc/passwd",
            "/etc/passwd",
            "\\server\\share\\file.csv",
            "C:\\troef\\demand.csv",
            "buildings/bad\x00.csv",
            "buildings/bad\n.csv",
        ],
    )
    def test_build_capture_summary_blocks_unsafe_configured_paths(
        self, bad_path: str
    ) -> None:
        b_resp, sim_row, sim_data, log_text = _valid_troef_capture_payloads()
        b_resp["building"]["bu_demand_file"] = bad_path
        with pytest.raises(ValueError):
            build_capture_summary(b_resp, sim_row, sim_data, log_text)


# ---------------------------------------------------------------------------
# troef_csv.py
# ---------------------------------------------------------------------------


class TestTroefCsvHardening:
    def test_build_dataframe_rejects_bad_sequences_and_capacity(self) -> None:
        sol_no_time = Solution(
            status=OptimisationStatus.OPTIMAL,
            sequences=xr.Dataset({"demand_kw": ("step", np.array([1.0, 2.0]))}),
            scalars={},
            metadata=AlgorithmMetadata(name="milp", solver="highs"),
        )
        with pytest.raises(ValueError, match="'time' coordinate"):
            build_troef_result_dataframe(sol_no_time)

        with pytest.raises(ValueError, match="NaT"):
            build_troef_result_dataframe(
                _valid_solution(
                    n_steps=2,
                    times=np.array(["2024-01-01T00:00", "NaT"], dtype="datetime64[ns]"),
                )
            )

        with pytest.raises(ValueError, match="Missing required solution sequence"):
            build_troef_result_dataframe(_valid_solution(drop_vars=("demand_kw",)))

        with pytest.raises(ValueError, match="non-finite"):
            build_troef_result_dataframe(
                _valid_solution(
                    extra_vars={
                        "demand_kw": (
                            "time",
                            np.array([1.0, float("nan"), 1.0, 1.0]),
                        )
                    }
                )
            )

        with pytest.raises(ValueError, match="below minimum"):
            build_troef_result_dataframe(
                _valid_solution(
                    extra_vars={"pv_kw": ("time", np.array([1.0, -0.5, 1.0, 1.0]))}
                )
            )

        with pytest.raises(ValueError, match="not boolean"):
            build_troef_result_dataframe(
                _valid_solution(
                    extra_vars={
                        "demand_kw": ("time", np.array([True, False, True, False]))
                    }
                )
            )

        with pytest.raises(ValueError, match="above maximum"):
            build_troef_result_dataframe(
                _valid_solution(
                    extra_vars={
                        "soc_fraction": ("time", np.array([0.2, 0.5, 1.2, 0.8]))
                    }
                )
            )

        for bad_cap in (True, -5.0, float("nan"), float("inf"), "not-numeric"):
            with pytest.raises(ValueError, match="battery_capacity_kwh"):
                build_troef_result_dataframe(
                    _valid_solution(extra_info={"battery_capacity_kwh": bad_cap})
                )

        # Zero capacity safely falls back to 0.5 SOC; numpy scalar capacity is accepted
        zero_cap_frame = build_troef_result_dataframe(
            _valid_solution(
                extra_vars={"soc_kwh": ("time", np.zeros(4))},
                extra_info={"battery_capacity_kwh": 0.0},
            )
        )
        assert (zero_cap_frame["SOC"] == 0.5).all()

        np_cap_frame = build_troef_result_dataframe(
            _valid_solution(extra_info={"battery_capacity_kwh": np.float32(12.0)})
        )
        assert np.allclose(np_cap_frame["SOC"].to_numpy(), 0.5)

    def test_write_and_read_troef_csv_roundtrip_and_path_hardening(
        self, tmp_path: Path
    ) -> None:
        sol = _valid_solution()
        written = write_troef_result_csv(sol, "result.csv", base_dir=tmp_path)
        loaded = read_troef_result_csv("result.csv", base_dir=tmp_path)

        assert list(loaded.columns) == list(TROEF_CSV_COLUMNS)
        assert len(loaded) == len(written) == 4
        assert np.allclose(loaded["SOC"].to_numpy(), written["SOC"].to_numpy())

        link_path = tmp_path / "link.csv"
        link_path.symlink_to(tmp_path / "result.csv")

        with pytest.raises(TypeError):
            read_troef_result_csv(123)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="empty"):
            read_troef_result_csv("   ")
        with pytest.raises(ValueError, match="control characters"):
            write_troef_result_csv(sol, "bad\x00.csv", base_dir=tmp_path)
        with pytest.raises(ValueError, match="Path traversal"):
            write_troef_result_csv(sol, "../escape.csv", base_dir=tmp_path)
        with pytest.raises(ValueError, match="Symlink"):
            read_troef_result_csv(link_path)
        with pytest.raises(ValueError, match="Symlink"):
            read_troef_result_csv("link.csv", base_dir=tmp_path)
        with pytest.raises(ValueError, match="escapes base_dir"):
            read_troef_result_csv(tmp_path.parent / "other.csv", base_dir=tmp_path)
        with pytest.raises(ValueError, match="directory"):
            read_troef_result_csv(tmp_path)
        with pytest.raises(FileNotFoundError):
            read_troef_result_csv(tmp_path / "does_not_exist.csv")
        with pytest.raises(FileNotFoundError):
            write_troef_result_csv(sol, tmp_path / "missing_dir" / "out.csv")

    @pytest.mark.parametrize(
        "csv_content,match",
        [
            ("", "Failed to parse TROEF CSV"),
            ("Timestamp,B_ch_est\n2024-01-01 00:00,1.0\n", "missing required columns"),
            (
                ",".join(TROEF_CSV_COLUMNS)
                + "\nnot-a-timestamp,0,0,0,0.5,1,0,1,0,1,0\n",
                "Timestamp",
            ),
            (
                ",".join(TROEF_CSV_COLUMNS)
                + "\n2024-01-01 00:00,NaN,0,0,0.5,1,0,1,0,1,0\n",
                "non-finite",
            ),
            (
                ",".join(TROEF_CSV_COLUMNS)
                + "\n2024-01-01 00:00,inf,0,0,0.5,1,0,1,0,1,0\n",
                "non-finite",
            ),
            (
                ",".join(TROEF_CSV_COLUMNS)
                + "\n2024-01-01 00:00,-1.5,0,0,0.5,1,0,1,0,1,0\n",
                "below minimum",
            ),
            (
                ",".join(TROEF_CSV_COLUMNS)
                + "\n2024-01-01 00:00,0,0,0,1.5,1,0,1,0,1,0\n",
                "above maximum",
            ),
            (
                ",".join(TROEF_CSV_COLUMNS)
                + "\n2024-01-01 00:00,True,0,0,0.5,1,0,1,0,1,0\n",
                "not boolean",
            ),
            (
                ",".join(TROEF_CSV_COLUMNS)
                + "\n2024-01-01 00:00,0,0,2.0,0.5,1,0,1,0,1,0\n",
                "above maximum",
            ),
        ],
    )
    def test_read_troef_csv_rejects_malformed_csv_content(
        self, tmp_path: Path, csv_content: str, match: str
    ) -> None:
        bad_csv = tmp_path / "bad.csv"
        bad_csv.write_text(csv_content, encoding="utf-8")
        with pytest.raises(ValueError, match=match):
            read_troef_result_csv(bad_csv, base_dir=tmp_path)

    def test_read_troef_csv_allows_header_only_empty_file(self, tmp_path: Path) -> None:
        empty_csv = tmp_path / "header_only.csv"
        empty_csv.write_text(",".join(TROEF_CSV_COLUMNS) + "\n", encoding="utf-8")
        frame = read_troef_result_csv(empty_csv, base_dir=tmp_path)
        assert list(frame.columns) == list(TROEF_CSV_COLUMNS)
        assert len(frame) == 0
