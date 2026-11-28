"""Pydantic v2 schemas for Forecast Tasks."""

from __future__ import annotations

from datetime import date as Date
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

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
    kind: Literal["api", "upload"] = "upload"
    provider: str | None = None
    endpoint: str | None = None
    dataset_id: int | None = None
    start_date: str | None = None
    end_date: str | None = None


class SchedulePolicySchema(BaseModel):
    mode: Literal["run_now", "schedule"] = "run_now"
    first_run_at: str | None = None
    timezone: str | None = "UTC"
    repeat_every_days: int | None = Field(None, ge=1, le=365)


class ForecastTaskBase(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    forecast_type: ForecastType
    workspace_id: int | None = None
    historical_source: dict[str, Any] = Field(default_factory=dict)
    start_date: str | None = None
    end_date: str | None = None
    dataset_id: int | None = None
    target_column: str | None = None
    timestamp_column: str | None = None
    series_id_column: str | None = None
    column_mappings: dict[str, Any] = Field(default_factory=dict)
    use_multivariate: bool = False
    covariate_provider: str | None = None
    covariate_provider_config: dict[str, Any] = Field(default_factory=dict)
    feature_pack: str | None = None
    selected_covariates: list[str] = Field(default_factory=list)
    model_id: str = "auto"
    metrics: list[ForecastMetric] = Field(default_factory=list)
    primary_metric: ForecastMetric | None = None
    advanced_config: dict[str, Any] = Field(default_factory=dict)
    schedule_policy: dict[str, Any] | None = None


class ForecastTaskCreate(ForecastTaskBase):
    pass


class ForecastTaskUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=255)
    forecast_type: ForecastType | None = None
    workspace_id: int | None = None
    historical_source: dict[str, Any] | None = None
    start_date: str | None = None
    end_date: str | None = None
    dataset_id: int | None = None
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
    model_id: str | None = None
    metrics: list[ForecastMetric] | None = None
    primary_metric: ForecastMetric | None = None
    advanced_config: dict[str, Any] | None = None
    schedule_policy: dict[str, Any] | None = None


class ForecastTaskResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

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


class HistoricalCrawlRequest(BaseModel):
    provider: Literal["ioe"] = "ioe"
    endpoint: str = Field(..., min_length=1)
    start_date: str
    end_date: str


class ForecastCrawlRequest(BaseModel):
    provider: Literal["open_meteo"] = "open_meteo"
    # Open-Meteo weather model: KNMI Harmonie, DWD ICON or ECMWF IFS; None = Open-Meteo's best blend.
    model: Literal["knmi_seamless", "icon_seamless", "ecmwf_ifs025"] | None = None
    latitude: float | None = 51.4416
    longitude: float | None = 5.4697
    horizon_hours: int = Field(24, ge=1, le=168)
    # Weather covariates to crawl; None = every provider-backed weather feature.
    features: list[str] | None = None


class ProfileRequest(BaseModel):
    dataset_id: int | None = None
    target_column: str | None = None
    timestamp_column: str | None = None
    series_id_column: str | None = None
    start_date: str | None = None
    end_date: str | None = None


class ForecastSeriesPoint(BaseModel):
    timestamp: str
    value: float | None


class ForecastSeriesResponse(BaseModel):
    """Native-resolution target values of one calendar day of the task dataset."""

    date: Date
    points: list[ForecastSeriesPoint]
    prev_date: Date | None
    next_date: Date | None
    first_date: Date
    last_date: Date


class ScheduleRequest(BaseModel):
    first_run_at: str
    timezone: str = "UTC"
    repeat_every_days: int | None = Field(None, ge=1, le=365)


class RunForecastRequest(BaseModel):
    pass


class ForecastModelParamOption(BaseModel):
    value: str
    label: str


class ForecastModelParam(BaseModel):
    """One tunable parameter of a catalog model, with validation bounds."""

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

    default_days: int | None
    min_days: int
    max_days: int
    editable: bool


class ForecastTrainingPeriod(BaseModel):
    """Inclusive ``YYYY-MM-DD`` dates a pretrained artifact was fitted on."""

    start: str
    end: str


class ForecastWeatherSource(BaseModel):
    value: str
    label: str


class ForecastGateSafeWeather(BaseModel):
    """A model that brings its own weather, each member issued before the model's gate.

    A task using it selects no weather covariates and gives no ``issued_covariates``; the gate
    (e.g. 09:00 Europe/Amsterdam on D-1) is part of the model, not of the task.
    """

    milestone: str
    gate: str
    timezone: str
    description: str
    weather_sources: list[ForecastWeatherSource] = Field(default_factory=list)
    default_weather_source: str | None = None


class ForecastCheckpoint(BaseModel):
    """One installed checkpoint combo of a checkpoint-backed model."""

    lookback_hours: int
    output_hours: int
    weather_aggregation: str
    seed: int
    file: str


class ForecastEngineInfo(BaseModel):
    id: str
    name: str
    description: str


class ForecastModelInfo(BaseModel):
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
    candidates: list[str]


class ForecastModelCatalogResponse(BaseModel):
    engines: list[ForecastEngineInfo]
    models: list[ForecastModelInfo]
    auto: ForecastAutoSelection


class IssuedCovariate(BaseModel):
    """A covariate's weather forecast as published before each issue time.

    ``column`` holds the forecast values per valid time; ``lead_hours`` is how
    long before its valid time each value was available (48 for an ICON
    "previous day 2" forecast).
    """

    model_config = ConfigDict(extra="forbid")

    column: str = Field(min_length=1)
    lead_hours: float = Field(gt=0)


class ForecastBaselineSummary(BaseModel):
    """The run's model vs the dataset's nomination, on identical scored hours."""

    column: str | None
    rows: int
    model_mae: float
    baseline_mae: float
    mae_delta: float
    mae_delta_ci95: tuple[float, float]
    significant: bool


class ForecastRunProtocol(BaseModel):
    """What a protocol-bound run (Innova M1) used: its issue gate, weather source and checkpoint."""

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
