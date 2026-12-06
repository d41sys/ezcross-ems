"""Local forecasting engine wrapping demand, PV, and EDA forecast calculations.

Wraps pure calculation modules under ``app.services.calculations``:
- ``forecast_demand.py`` (``forecast_demand_degree_day``, ``forecast_demand_24h``)
- ``forecast_pv.py`` (``forecast_pv``, ``forecast_pv_168h``)
- ``forecast_eda.py`` (``calculate_forecast_eda``)

Emits deterministic multi-stage progress events
(``validating`` -> ``preparing_features`` -> ``generating_forecast`` ->
``summarising_metrics`` -> ``completed``) and honours cooperative cancellation
between every stage.
"""

from __future__ import annotations

import math
from typing import Any

from app.services.calculations.forecast_demand import (
    forecast_demand_24h,
    forecast_demand_degree_day,
)
from app.services.calculations.forecast_eda import calculate_forecast_eda
from app.services.calculations.forecast_pv import forecast_pv, forecast_pv_168h
from app.services.calculations.outdoor_temperature import generate_temperature_profile
from app.services.local_engines.contract import (
    CancellationToken,
    EngineDescriptor,
    EngineRunRequest,
    EngineRunResult,
    EngineValidationError,
    ProgressCallback,
    emit_progress,
)

FORECASTING_ALGORITHMS: tuple[str, ...] = (
    "demand_degree_day",
    "demand_24h",
    "pv_annual",
    "pv_168h",
    "forecast_eda",
)


def _check_float(
    inputs: dict[str, Any],
    key: str,
    *,
    default: float | None = None,
    min_value: float | None = None,
    max_value: float | None = None,
    strictly_positive: bool = False,
) -> float:
    raw = inputs.get(key, default)
    if raw is None:
        raise EngineValidationError(f"Missing required numeric input '{key}'")
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise EngineValidationError(
            f"Input '{key}' must be numeric, got {type(raw).__name__}"
        )
    value = float(raw)
    if not math.isfinite(value):
        raise EngineValidationError(f"Input '{key}' must be finite")
    if strictly_positive and value <= 0.0:
        raise EngineValidationError(f"Input '{key}' must be > 0")
    if min_value is not None and value < min_value:
        raise EngineValidationError(f"Input '{key}' must be >= {min_value}")
    if max_value is not None and value > max_value:
        raise EngineValidationError(f"Input '{key}' must be <= {max_value}")
    return value


def _check_float_list(
    inputs: dict[str, Any],
    key: str,
    *,
    allow_missing: bool = False,
) -> list[float] | None:
    if key not in inputs or inputs[key] is None:
        if allow_missing:
            return None
        raise EngineValidationError(f"Missing required list input '{key}'")
    raw = inputs[key]
    if not isinstance(raw, list) or len(raw) == 0:
        raise EngineValidationError(
            f"Input '{key}' must be a non-empty list of numbers"
        )
    result: list[float] = []
    for idx, val in enumerate(raw):
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            raise EngineValidationError(
                f"Input '{key}[{idx}]' must be numeric, got {type(val).__name__}"
            )
        fval = float(val)
        if not math.isfinite(fval):
            raise EngineValidationError(f"Input '{key}[{idx}]' must be finite")
        result.append(fval)
    return result


def _check_non_empty_str(
    inputs: dict[str, Any],
    key: str,
    *,
    default: str | None = None,
) -> str:
    raw = inputs.get(key, default)
    if not isinstance(raw, str) or not raw.strip():
        raise EngineValidationError(f"Input '{key}' must be a non-empty string")
    return raw


class LocalForecastingEngine:
    """Local forecasting engine implementing ``LocalEngineProtocol``."""

    ENGINE_ID = "local-forecasting"

    def __init__(self) -> None:
        self._descriptor = EngineDescriptor(
            engine_id=self.ENGINE_ID,
            name="Local Demand, PV & EDA Forecasting Engine",
            version="1.0.0",
            capability="forecasting",
            algorithms=list(FORECASTING_ALGORITHMS),
            supports_cancel=True,
            supports_progress=True,
            publishable_to_ioe=True,
            description=(
                "Runs degree-day demand forecasting, clear-sky PV generation "
                "forecasting, and time-series exploratory analysis locally."
            ),
        )

    def describe(self) -> EngineDescriptor:
        return self._descriptor

    def validate_inputs(self, request: EngineRunRequest) -> None:
        if request.capability != "forecasting":
            raise EngineValidationError(
                f"LocalForecastingEngine only supports capability 'forecasting', "
                f"got '{request.capability}'"
            )
        if request.algorithm not in FORECASTING_ALGORITHMS:
            raise EngineValidationError(
                f"Unsupported forecasting algorithm '{request.algorithm}'. "
                f"Supported: {', '.join(FORECASTING_ALGORITHMS)}"
            )

        inputs = request.inputs
        if request.algorithm == "demand_degree_day":
            _check_non_empty_str(inputs, "building_type")
            _check_float(inputs, "floor_area_m2", strictly_positive=True)
            _check_non_empty_str(inputs, "country", default="NL")
            _check_float_list(inputs, "hourly_temps", allow_missing=True)
        elif request.algorithm == "demand_24h":
            _check_non_empty_str(inputs, "building_type")
            _check_float(inputs, "floor_area_m2", strictly_positive=True)
            _check_non_empty_str(inputs, "country", default="NL")
            _check_float_list(inputs, "forecast_temps")
            day_of_week = inputs.get("day_of_week", 1)
            if (
                isinstance(day_of_week, bool)
                or not isinstance(day_of_week, int)
                or not (0 <= day_of_week <= 6)
            ):
                raise EngineValidationError(
                    "Input 'day_of_week' must be an integer between 0 and 6"
                )
        elif request.algorithm in ("pv_annual", "pv_168h"):
            _check_float(inputs, "capacity_kw", strictly_positive=True)
            _check_float(inputs, "latitude", min_value=-90.0, max_value=90.0)
            _check_non_empty_str(inputs, "country", default="NL")
            _check_float(inputs, "tilt", default=30.0, min_value=0.0, max_value=90.0)
            _check_float(
                inputs, "azimuth", default=180.0, min_value=0.0, max_value=360.0
            )
            if request.algorithm == "pv_annual":
                _check_float_list(inputs, "hourly_temps", allow_missing=True)
            else:
                start_hour = inputs.get("start_hour", 0)
                if (
                    isinstance(start_hour, bool)
                    or not isinstance(start_hour, int)
                    or not (0 <= start_hour < 8760)
                ):
                    raise EngineValidationError(
                        "Input 'start_hour' must be an integer in [0, 8759]"
                    )
        else:
            data = inputs.get("data")
            if not isinstance(data, list) or len(data) == 0:
                raise EngineValidationError(
                    "Input 'data' must be a non-empty list of row dicts"
                )
            if not all(isinstance(row, dict) for row in data):
                raise EngineValidationError("Every entry in 'data' must be a dict")

    async def run(
        self,
        request: EngineRunRequest,
        progress_cb: ProgressCallback,
        cancel_token: CancellationToken,
    ) -> EngineRunResult:
        job_id = request.job_id or "adhoc-forecasting"
        inputs = request.inputs

        # Stage 1: validating
        cancel_token.raise_if_cancelled()
        await emit_progress(
            progress_cb,
            job_id=job_id,
            engine_id=self.ENGINE_ID,
            capability="forecasting",
            stage="validating",
            percent=10.0,
            status="running",
            message=f"Validating inputs for {request.algorithm}",
        )
        self.validate_inputs(request)
        cancel_token.raise_if_cancelled()

        # Stage 2: preparing_features
        await emit_progress(
            progress_cb,
            job_id=job_id,
            engine_id=self.ENGINE_ID,
            capability="forecasting",
            stage="preparing_features",
            percent=35.0,
            status="running",
            message=f"Preparing weather and calendar features for {request.algorithm}",
        )
        prepared = self._prepare_features(request.algorithm, inputs)
        cancel_token.raise_if_cancelled()

        # Stage 3: generating_forecast
        await emit_progress(
            progress_cb,
            job_id=job_id,
            engine_id=self.ENGINE_ID,
            capability="forecasting",
            stage="generating_forecast",
            percent=70.0,
            status="running",
            message=f"Generating forecast via {request.algorithm}",
        )
        raw_output = self._execute_algorithm(request.algorithm, prepared)
        cancel_token.raise_if_cancelled()

        # Stage 4: summarising_metrics
        await emit_progress(
            progress_cb,
            job_id=job_id,
            engine_id=self.ENGINE_ID,
            capability="forecasting",
            stage="summarising_metrics",
            percent=90.0,
            status="running",
            message=f"Summarising forecast KPIs and series for {request.algorithm}",
        )
        kpis, series = self._summarise(request.algorithm, raw_output)
        cancel_token.raise_if_cancelled()

        # Stage 5: completed
        await emit_progress(
            progress_cb,
            job_id=job_id,
            engine_id=self.ENGINE_ID,
            capability="forecasting",
            stage="completed",
            percent=100.0,
            status="completed",
            message=f"Completed {request.algorithm}",
            metrics_preview=kpis,
        )
        return EngineRunResult(
            job_id=job_id,
            engine_id=self.ENGINE_ID,
            capability="forecasting",
            algorithm=request.algorithm,
            status="completed",
            kpis=kpis,
            series=series,
            outputs=raw_output,
        )

    def _prepare_features(
        self, algorithm: str, inputs: dict[str, Any]
    ) -> dict[str, Any]:
        if algorithm == "demand_degree_day":
            country = str(inputs.get("country", "NL"))
            hourly_temps = (
                [float(v) for v in inputs["hourly_temps"]]
                if inputs.get("hourly_temps") is not None
                else generate_temperature_profile(country)
            )
            return {
                "building_type": str(inputs["building_type"]),
                "floor_area_m2": float(inputs["floor_area_m2"]),
                "country": country,
                "hourly_temps": hourly_temps,
            }
        if algorithm == "demand_24h":
            return {
                "building_type": str(inputs["building_type"]),
                "floor_area_m2": float(inputs["floor_area_m2"]),
                "country": str(inputs.get("country", "NL")),
                "forecast_temps": [float(v) for v in inputs["forecast_temps"]],
                "day_of_week": int(inputs.get("day_of_week", 1)),
            }
        if algorithm == "pv_annual":
            pv_hourly_temps: list[float] | None = (
                [float(v) for v in inputs["hourly_temps"]]
                if inputs.get("hourly_temps") is not None
                else None
            )
            return {
                "capacity_kw": float(inputs["capacity_kw"]),
                "latitude": float(inputs["latitude"]),
                "country": str(inputs.get("country", "NL")),
                "tilt": float(inputs.get("tilt", 30.0)),
                "azimuth": float(inputs.get("azimuth", 180.0)),
                "hourly_temps": pv_hourly_temps,
            }
        if algorithm == "pv_168h":
            return {
                "capacity_kw": float(inputs["capacity_kw"]),
                "latitude": float(inputs["latitude"]),
                "country": str(inputs.get("country", "NL")),
                "start_hour": int(inputs.get("start_hour", 0)),
                "tilt": float(inputs.get("tilt", 30.0)),
                "azimuth": float(inputs.get("azimuth", 180.0)),
            }
        return {
            "data": list(inputs["data"]),
            "target_column": inputs.get("target_column"),
            "timestamp_column": inputs.get("timestamp_column"),
            "series_id_column": inputs.get("series_id_column"),
        }

    def _execute_algorithm(
        self, algorithm: str, prepared: dict[str, Any]
    ) -> dict[str, Any]:
        if algorithm == "demand_degree_day":
            return forecast_demand_degree_day(
                building_type=prepared["building_type"],
                floor_area_m2=prepared["floor_area_m2"],
                country=prepared["country"],
                hourly_temps=prepared["hourly_temps"],
            )
        if algorithm == "demand_24h":
            return forecast_demand_24h(
                building_type=prepared["building_type"],
                floor_area_m2=prepared["floor_area_m2"],
                country=prepared["country"],
                forecast_temps=prepared["forecast_temps"],
                day_of_week=prepared["day_of_week"],
            )
        if algorithm == "pv_annual":
            return forecast_pv(
                capacity_kw=prepared["capacity_kw"],
                latitude=prepared["latitude"],
                country=prepared["country"],
                tilt=prepared["tilt"],
                azimuth=prepared["azimuth"],
                hourly_temps=prepared["hourly_temps"],
            )
        if algorithm == "pv_168h":
            return forecast_pv_168h(
                capacity_kw=prepared["capacity_kw"],
                latitude=prepared["latitude"],
                country=prepared["country"],
                start_hour=prepared["start_hour"],
                tilt=prepared["tilt"],
                azimuth=prepared["azimuth"],
            )
        return calculate_forecast_eda(
            data=prepared["data"],
            target_column=prepared["target_column"],
            timestamp_column=prepared["timestamp_column"],
            series_id_column=prepared["series_id_column"],
        )

    def _summarise(
        self, algorithm: str, raw_output: dict[str, Any]
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        if algorithm == "demand_degree_day":
            return (
                {
                    "annual_heating_kwh": raw_output["annual_heating_kwh"],
                    "annual_cooling_kwh": raw_output["annual_cooling_kwh"],
                    "annual_electricity_kwh": raw_output["annual_electricity_kwh"],
                    "model": raw_output["model"],
                    "mape_pct": raw_output["mape_pct"],
                },
                {
                    "hourly_heating_kwh": raw_output["hourly_heating_kwh"],
                    "hourly_cooling_kwh": raw_output["hourly_cooling_kwh"],
                    "hourly_electricity_kwh": raw_output["hourly_electricity_kwh"],
                },
            )
        if algorithm == "demand_24h":
            return (
                {
                    "total_24h_kwh": round(sum(raw_output["total_kwh"]), 4),
                    "day_of_week": raw_output["day_of_week"],
                    "model": raw_output["model"],
                    "mape_pct": raw_output["mape_pct"],
                },
                {
                    "heating_kwh": raw_output["heating_kwh"],
                    "cooling_kwh": raw_output["cooling_kwh"],
                    "electricity_kwh": raw_output["electricity_kwh"],
                    "total_kwh": raw_output["total_kwh"],
                    "forecast_temps": raw_output["forecast_temps"],
                },
            )
        if algorithm == "pv_annual":
            return (
                {
                    "annual_kwh": raw_output["annual_kwh"],
                    "specific_yield_kwh_kwp": raw_output["specific_yield_kwh_kwp"],
                    "capacity_kw": raw_output["capacity_kw"],
                    "tilt_deg": raw_output["tilt_deg"],
                    "azimuth_deg": raw_output["azimuth_deg"],
                    "model": raw_output["model"],
                    "mape_pct": raw_output["mape_pct"],
                },
                {
                    "hourly_kwh_p50": raw_output["hourly_kwh_p50"],
                    "hourly_kwh_p10": raw_output["hourly_kwh_p10"],
                    "hourly_kwh_p90": raw_output["hourly_kwh_p90"],
                },
            )
        if algorithm == "pv_168h":
            return (
                {
                    "horizon_hours": raw_output["horizon_hours"],
                    "total_p50_kwh": round(sum(raw_output["p50"]), 3),
                    "model": raw_output["model"],
                    "mape_pct": raw_output["mape_pct"],
                },
                {
                    "timestamps": raw_output["timestamps"],
                    "p50": raw_output["p50"],
                    "p10": raw_output["p10"],
                    "p90": raw_output["p90"],
                },
            )
        return (
            {
                "row_count": raw_output["row_count"],
                "series_count": raw_output["series_count"],
                "resolution": raw_output["resolution"],
                "missing_percentage": raw_output["missing_percentage"],
                "outlier_count": raw_output["outlier_count"],
                "detected_seasonality": raw_output["detected_seasonality"],
            },
            {
                "line_chart": raw_output["line_chart"],
                "daily_overview": raw_output["daily_overview"],
            },
        )
