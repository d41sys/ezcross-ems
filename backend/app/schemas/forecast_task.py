"""Pydantic v2 schemas for Forecast Tasks."""

from __future__ import annotations

import math
from datetime import date as Date
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


def _ensure_finite_nested(value: Any) -> Any:
    """Iteratively reject NaN/±Inf anywhere inside nested payloads."""
    stack: list[Any] = [value]
    seen: set[int] = set()
    while stack:
        current = stack.pop()
        if isinstance(current, float):
            if not math.isfinite(current):
                raise ValueError("Non-finite float values (NaN, Inf) are not allowed")
        elif isinstance(current, dict):
            obj_id = id(current)
            if obj_id in seen:
                continue
            seen.add(obj_id)
            stack.extend(current.keys())
            stack.extend(current.values())
        elif isinstance(current, (list, tuple, set, frozenset)):
            obj_id = id(current)
            if obj_id in seen:
                continue
            seen.add(obj_id)
            stack.extend(current)
    return value


def _ensure_non_blank(value: str) -> str:
    if not value.strip():
        raise ValueError("Value must not be blank")
    return value


ForecastType = Literal[
    "electric_demand",
    "pv_generation",
    "market_price",
    "heat_demand",
]

ForecastMetric = Literal["mae", "rmse", "smape", "wql"]

DEFAULT_PRIMARY_METRIC: dict[ForecastType, ForecastMetric] = {
    "electric_demand": "rmse",
    "pv_generation": "mae",
    "market_price": "mae",
    "heat_demand": "rmse",
}

DEFAULT_METRICS: dict[ForecastType, list[ForecastMetric]] = {
    "electric_demand": ["rmse", "mae"],
    "pv_generation": ["mae", "rmse"],
    "market_price": ["mae", "rmse", "smape"],
    "heat_demand": ["rmse", "mae"],
}

DEFAULT_FEATURE_PACKS: dict[ForecastType, list[str]] = {
    "electric_demand": [
        "temperature",
        "humidity",
        "hour",
        "weekday",
        "holiday",
        "target_lag_24h",
        "rolling_mean_24h",
    ],
    "pv_generation": [
        "irradiance",
        "cloud_cover",
        "temperature",
        "solar_elevation",
        "hour",
        "target_lag_24h",
    ],
    "market_price": [
        "hour",
        "weekday",
        "holiday",
        "demand_forecast",
        "renewable_forecast",
        "target_lag_24h",
    ],
    "heat_demand": [
        "temperature",
        "humidity",
        "wind_speed",
        "hour",
        "weekday",
        "target_lag_24h",
        "rolling_mean_24h",
    ],
}


class HistoricalSourceSchema(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    kind: Literal["api", "upload"] = "upload"
    provider: str | None = None
    endpoint: str | None = None
    dataset_id: int | None = Field(default=None, ge=1)
    start_date: str | None = None
    end_date: str | None = None


class SchedulePolicySchema(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    mode: Literal["run_now", "schedule"] = "run_now"
    first_run_at: str | None = None
    timezone: str | None = "UTC"
    repeat_every_days: int | None = Field(default=None, ge=1, le=365)


class ForecastTaskBase(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    name: str = Field(..., min_length=1, max_length=255)
    forecast_type: ForecastType
    workspace_id: int | None = Field(default=None, ge=1)
    historical_source: dict[str, Any] = Field(default_factory=dict)
    start_date: str | None = None
    end_date: str | None = None
    dataset_id: int | None = Field(default=None, ge=1)
    target_column: str | None = None
    timestamp_column: str | None = None
    series_id_column: str | None = None
    column_mappings: dict[str, Any] = Field(default_factory=dict)
    use_multivariate: bool = False
    covariate_provider: str | None = None
    covariate_provider_config: dict[str, Any] = Field(default_factory=dict)
    feature_pack: str | None = None
    selected_covariates: list[str] = Field(default_factory=list)
    model_id: str = Field(default="auto", min_length=1, max_length=128)
    metrics: list[ForecastMetric] = Field(default_factory=list)
    primary_metric: ForecastMetric | None = None
    advanced_config: dict[str, Any] = Field(default_factory=dict)
    schedule_policy: dict[str, Any] | None = None

    @field_validator("name", "model_id")
    @classmethod
    def _required_string_not_blank(cls, v: str) -> str:
        return _ensure_non_blank(v)

    @field_validator(
        "historical_source",
        "column_mappings",
        "covariate_provider_config",
        "advanced_config",
        "schedule_policy",
    )
    @classmethod
    def _nested_dicts_finite(cls, v: dict[str, Any] | None) -> dict[str, Any] | None:
        _ensure_finite_nested(v)
        return v


class ForecastTaskCreate(ForecastTaskBase):
    pass


class ForecastTaskUpdate(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    name: str | None = Field(default=None, min_length=1, max_length=255)
    forecast_type: ForecastType | None = None
    workspace_id: int | None = Field(default=None, ge=1)
    historical_source: dict[str, Any] | None = None
    start_date: str | None = None
    end_date: str | None = None
    dataset_id: int | None = Field(default=None, ge=1)
    target_column: str | None = None
    timestamp_column: str | None = None
    series_id_column: str | None = None
    column_mappings: dict[str, Any] | None = None
    eda_profile: dict[str, Any] | None = None
    dataset_fingerprint: str | None = None
    use_multivariate: bool | None = None
    covariate_provider: str | None = None
    covariate_provider_config: dict[str, Any] | None = None
    feature_pack: str | None = None
    selected_covariates: list[str] | None = None
    model_id: str | None = Field(default=None, min_length=1, max_length=128)
    metrics: list[ForecastMetric] | None = None
    primary_metric: ForecastMetric | None = None
    advanced_config: dict[str, Any] | None = None
    schedule_policy: dict[str, Any] | None = None

    @field_validator("name", "model_id")
    @classmethod
    def _optional_string_not_blank(cls, v: str | None) -> str | None:
        return None if v is None else _ensure_non_blank(v)

    @field_validator(
        "historical_source",
        "column_mappings",
        "eda_profile",
        "covariate_provider_config",
        "advanced_config",
        "schedule_policy",
    )
    @classmethod
    def _nested_dicts_finite(cls, v: dict[str, Any] | None) -> dict[str, Any] | None:
        _ensure_finite_nested(v)
        return v


class ForecastTaskResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, allow_inf_nan=False)

    id: int
    workspace_id: int | None
    owner_id: int
    name: str
    forecast_type: ForecastType
    historical_source: dict[str, Any]
    start_date: str | None
    end_date: str | None
    dataset_id: int | None
    target_column: str | None
    timestamp_column: str | None
    series_id_column: str | None
    column_mappings: dict[str, Any]
    eda_profile: dict[str, Any] | None
    dataset_fingerprint: str | None
    use_multivariate: bool
    covariate_provider: str | None
    covariate_provider_config: dict[str, Any]
    feature_pack: str | None
    selected_covariates: list[str]
    model_id: str
    metrics: list[str]
    primary_metric: str | None
    advanced_config: dict[str, Any]
    latest_experiment_id: int | None
    latest_experiment: dict[str, Any] | None = None
    schedule_policy: dict[str, Any] | None
    created_at: datetime
    updated_at: datetime

    @field_validator(
        "historical_source",
        "column_mappings",
        "eda_profile",
        "covariate_provider_config",
        "advanced_config",
        "latest_experiment",
        "schedule_policy",
    )
    @classmethod
    def _nested_dicts_finite(cls, v: dict[str, Any] | None) -> dict[str, Any] | None:
        _ensure_finite_nested(v)
        return v


class HistoricalCrawlRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    provider: Literal["ioe"] = "ioe"
    endpoint: str = Field(..., min_length=1, max_length=512)
    start_date: str = Field(..., min_length=1)
    end_date: str = Field(..., min_length=1)
    broker_url: str | None = Field(default=None, max_length=512)
    entity_id: str | None = Field(default=None, max_length=512)
    attribute: str | None = Field(default=None, max_length=256)
    tenant: str | None = Field(default=None, max_length=128)

    @field_validator("endpoint", "start_date", "end_date")
    @classmethod
    def _required_string_not_blank(cls, v: str) -> str:
        return _ensure_non_blank(v)

    @field_validator("broker_url", "entity_id", "attribute", "tenant")
    @classmethod
    def _optional_trimmed(cls, v: str | None) -> str | None:
        if v is None:
            return None
        stripped = v.strip()
        return stripped or None


class ForecastCrawlRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    provider: Literal["open_meteo"] = "open_meteo"
    # Open-Meteo weather model: KNMI Harmonie, DWD ICON or ECMWF IFS; None = Open-Meteo's best blend.
    model: Literal["knmi_seamless", "icon_seamless", "ecmwf_ifs025"] | None = None
    latitude: float | None = Field(default=51.4416, ge=-90.0, le=90.0)
    longitude: float | None = Field(default=5.4697, ge=-180.0, le=180.0)
    horizon_hours: int = Field(default=24, ge=1, le=168)
    # Weather covariates to crawl; None = every provider-backed weather feature.
    features: list[str] | None = None


class ProfileRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    dataset_id: int | None = Field(default=None, ge=1)
    target_column: str | None = None
    timestamp_column: str | None = None
    series_id_column: str | None = None
    start_date: str | None = None
    end_date: str | None = None


class ForecastSeriesPoint(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    timestamp: str
    value: float | None


class ForecastSeriesResponse(BaseModel):
    """Native-resolution target values of one calendar day of the task dataset."""

    model_config = ConfigDict(allow_inf_nan=False)

    date: Date
    points: list[ForecastSeriesPoint]
    prev_date: Date | None
    next_date: Date | None
    first_date: Date
    last_date: Date


class ScheduleRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    first_run_at: str = Field(..., min_length=1)
    timezone: str = Field(default="UTC", min_length=1, max_length=64)
    repeat_every_days: int | None = Field(default=None, ge=1, le=365)

    @field_validator("first_run_at", "timezone")
    @classmethod
    def _required_string_not_blank(cls, v: str) -> str:
        return _ensure_non_blank(v)


class RunForecastRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)


class ForecastModelParamOption(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    value: str
    label: str


class ForecastModelParam(BaseModel):
    """One tunable parameter of a catalog model, with validation bounds."""

    model_config = ConfigDict(allow_inf_nan=False)

    key: str
    label: str
    type: Literal["int", "float", "select"]
    default: int | float | str
    min: float | None
    max: float | None
    step: float | None
    options: list[ForecastModelParamOption] | None
    description: str


class ForecastModelLookback(BaseModel):
    """Training window in days; ``default_days`` null = all history."""

    model_config = ConfigDict(allow_inf_nan=False)

    default_days: int | None
    min_days: int
    max_days: int
    editable: bool


class ForecastTrainingPeriod(BaseModel):
    """Inclusive ``YYYY-MM-DD`` dates a pretrained artifact was fitted on."""

    model_config = ConfigDict(allow_inf_nan=False)

    start: str
    end: str


class ForecastWeatherSource(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    value: str
    label: str


class ForecastGateSafeWeather(BaseModel):
    """A model that brings its own weather, each member issued before the model's gate.

    A task using it selects no weather covariates and gives no ``issued_covariates``; the gate
    (e.g. 09:00 Europe/Amsterdam on D-1) is part of the model, not of the task.
    """

    model_config = ConfigDict(allow_inf_nan=False)

    milestone: str
    gate: str
    timezone: str
    description: str
    weather_sources: list[ForecastWeatherSource] = Field(default_factory=list)
    default_weather_source: str | None = None


class ForecastCheckpoint(BaseModel):
    """One installed checkpoint combo of a checkpoint-backed model."""

    model_config = ConfigDict(allow_inf_nan=False)

    lookback_hours: int
    output_hours: int
    weather_aggregation: str
    seed: int
    file: str


class ForecastEngineInfo(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    id: str
    name: str
    description: str


class ForecastModelInfo(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    id: str
    engine_id: str
    name: str
    description: str
    available: bool
    unavailable_reason: str | None
    supports_quantiles: bool
    lookback: ForecastModelLookback | None
    params: list[ForecastModelParam]
    required_covariates: list[str] = Field(default_factory=list)
    training_period: ForecastTrainingPeriod | None = None
    resolution_minutes: int | None = None
    output_chunk_length: int | None = None
    gate_safe_weather: ForecastGateSafeWeather | None = None
    checkpoints: list[ForecastCheckpoint] | None = None


class ForecastAutoSelection(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    candidates: list[str]


class ForecastModelCatalogResponse(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    engines: list[ForecastEngineInfo]
    models: list[ForecastModelInfo]
    auto: ForecastAutoSelection


class IssuedCovariate(BaseModel):
    """A covariate's weather forecast as published before each issue time.

    ``column`` holds the forecast values per valid time; ``lead_hours`` is how
    long before its valid time each value was available (48 for an ICON
    "previous day 2" forecast).
    """

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    column: str = Field(min_length=1)
    lead_hours: float = Field(gt=0)

    @field_validator("column")
    @classmethod
    def _column_not_blank(cls, v: str) -> str:
        return _ensure_non_blank(v)


class ForecastBaselineSummary(BaseModel):
    """The run's model vs the dataset's nomination, on identical scored hours."""

    model_config = ConfigDict(allow_inf_nan=False)

    column: str | None
    rows: int
    model_mae: float
    baseline_mae: float
    mae_delta: float
    mae_delta_ci95: tuple[float, float]
    significant: bool


class ForecastRunProtocol(BaseModel):
    """What a protocol-bound run (Innova M1) used: its issue gate, weather source and checkpoint."""

    model_config = ConfigDict(allow_inf_nan=False)

    issue: str
    weather_source: str
    weather_source_label: str
    weather_day_d: str
    weather_lookback: str
    gate_safe_weather: str
    checkpoint: str
    model: str


class ForecastRunSummary(BaseModel):
    """One forecast-task run (experiment) for the runs list."""

    model_config = ConfigDict(allow_inf_nan=False)

    experiment_id: int
    name: str
    status: str
    progress_pct: int | None
    created_at: datetime
    completed_at: datetime | None
    duration_sec: float | None
    error_message: str | None
    model_id: str
    model_label: str
    chosen_model_id: str | None
    fallback_reason: str | None
    primary_metric: str | None
    metrics: dict[str, float] | None
    settings: str | None = None
    forecast_type: str | None = None
    dataset_id: int | None = None
    target_column: str | None = None
    horizon_hours: int | None = None
    issue_lead_hours: float | None = None
    validation_days: int | None = None
    test_start: str | None = None
    test_end: str | None = None
    baseline: ForecastBaselineSummary | None = None
    protocol: ForecastRunProtocol | None = None
