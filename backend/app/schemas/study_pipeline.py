"""Pydantic v2 request and response schemas for the End-to-End Study Pipeline API."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas._validators import (
    FiniteFloat,
    FiniteJsonDict,
    NonBlankStr,
    NonNegativeFiniteFloat,
)

STRICT_STUDY_REQUEST_CONFIG = ConfigDict(extra="forbid", allow_inf_nan=False)

SamplePresetId = Literal[
    "nl_office_pv_bess",
    "nl_congested_zero_export",
    "se_campus_multi_energy",
    "be_living_lab_lec",
]

DataSourceTag = Literal[
    "database_timeseries",
    "database_assets_physics_profile",
    "user_supplied",
    "sample_preset",
]

CandidateStrategyId = Literal[
    "self_consumption_bess",
    "tariff_arbitrage_bess",
    "zero_export_congested",
    "low_imbalance_reserve",
]

StudyCountry = Literal["NL", "SE", "BE"]

StudyAssetType = Literal[
    "SOLAR_PV",
    "SOLAR_THERMAL",
    "BATTERY",
    "EV_CHARGER",
    "HEAT_PUMP",
    "THERMAL_STORAGE",
    "BOILER",
    "CHP",
    "P2X",
    "GRID",
    "BUILDING",
    "ELECTRICITY_DEMAND",
    "HEAT_DEMAND",
    "BUS",
]

OatMethod = Literal["topsis", "weighted_sum_minmax", "weighted_sum_vector"]
OatPerturbationMode = Literal["relative", "additive"]
StageStatus = Literal["pass", "warn", "fail"]


class StudyPipelineAssetInput(BaseModel):
    """Canonical site asset input adapted cleanly for both site validators."""

    model_config = STRICT_STUDY_REQUEST_CONFIG

    id: NonBlankStr
    name: NonBlankStr | None = None
    asset_type: StudyAssetType
    capacity_kw: Annotated[float, Field(gt=0.0, le=500_000.0, allow_inf_nan=False)]
    storage_kwh: Annotated[
        float | None, Field(default=None, gt=0.0, le=1_000_000.0, allow_inf_nan=False)
    ]
    efficiency: Annotated[
        float | None, Field(default=None, gt=0.0, le=1.0, allow_inf_nan=False)
    ]
    cop: Annotated[
        float | None, Field(default=None, gt=1.0, le=8.0, allow_inf_nan=False)
    ]
    min_soc: Annotated[
        float | None, Field(default=None, ge=0.0, le=1.0, allow_inf_nan=False)
    ]
    max_soc: Annotated[
        float | None, Field(default=None, ge=0.0, le=1.0, allow_inf_nan=False)
    ]
    initial_soc: Annotated[
        float | None, Field(default=None, ge=0.0, le=1.0, allow_inf_nan=False)
    ]
    curtailment_allowed: bool = True
    floor_area_m2: Annotated[
        float | None, Field(default=None, gt=0.0, le=1_000_000.0, allow_inf_nan=False)
    ]
    connector_count: Annotated[int | None, Field(default=None, ge=1, le=500)]
    thermal_capacity_kw: Annotated[
        float | None, Field(default=None, gt=0.0, le=100_000.0, allow_inf_nan=False)
    ]

    @model_validator(mode="after")
    def _validate_asset_bounds(self) -> StudyPipelineAssetInput:
        if (
            self.asset_type in ("BATTERY", "THERMAL_STORAGE")
            and self.storage_kwh is None
        ):
            raise ValueError(
                f"storage_kwh is required for asset_type {self.asset_type!r}"
            )
        lo = self.min_soc if self.min_soc is not None else 0.0
        hi = self.max_soc if self.max_soc is not None else 1.0
        if lo > hi:
            raise ValueError("min_soc must be <= max_soc")
        if self.initial_soc is not None and not (lo <= self.initial_soc <= hi):
            raise ValueError("initial_soc must be within [min_soc, max_soc]")
        return self


class McdaCriterionInput(BaseModel):
    """Single MCDA criterion weight and optimization polarity."""

    model_config = STRICT_STUDY_REQUEST_CONFIG

    name: NonBlankStr
    weight: Annotated[float, Field(ge=0.0, le=1_000.0, allow_inf_nan=False)]
    direction: Literal["benefit", "cost"]


class StudyPipelineRunRequest(BaseModel):
    """Request payload for the 6-stage End-to-End District Study Pipeline."""

    model_config = STRICT_STUDY_REQUEST_CONFIG

    environment_id: Annotated[int | None, Field(default=None, ge=1)]
    sample_preset: SamplePresetId | None = None
    site_name: NonBlankStr | None = None
    country: StudyCountry | None = None
    latitude: Annotated[
        float | None, Field(default=None, ge=-90.0, le=90.0, allow_inf_nan=False)
    ]
    grid_import_limit_kw: Annotated[
        float | None, Field(default=None, ge=0.0, le=500_000.0, allow_inf_nan=False)
    ]
    grid_export_limit_kw: Annotated[
        float | None, Field(default=None, ge=0.0, le=500_000.0, allow_inf_nan=False)
    ]
    assets: Annotated[
        list[StudyPipelineAssetInput] | None, Field(default=None, max_length=64)
    ]
    horizon_hours: Annotated[int, Field(default=168, ge=24, le=720)]
    start_hour: Annotated[int, Field(default=3600, ge=0, le=8040)]
    timestep_minutes: Annotated[
        float, Field(default=60.0, gt=0.0, le=60.0, allow_inf_nan=False)
    ]
    lookahead_steps: Annotated[int, Field(default=24, ge=1, le=168)]
    load_kw: Annotated[
        list[NonNegativeFiniteFloat] | None,
        Field(default=None, min_length=24, max_length=720),
    ]
    pv_kw: Annotated[
        list[NonNegativeFiniteFloat] | None,
        Field(default=None, min_length=24, max_length=720),
    ]
    heat_demand_kw: Annotated[
        list[NonNegativeFiniteFloat] | None,
        Field(default=None, min_length=24, max_length=720),
    ]
    import_price_eur_per_mwh: Annotated[
        list[FiniteFloat] | None, Field(default=None, min_length=24, max_length=720)
    ]
    export_price_eur_per_mwh: Annotated[
        list[FiniteFloat] | None, Field(default=None, min_length=24, max_length=720)
    ]
    imbalance_price_eur_per_mwh: Annotated[
        float | None, Field(default=None, ge=0.0, le=10_000.0, allow_inf_nan=False)
    ]
    co2_kg_per_kwh: Annotated[
        float | None, Field(default=None, ge=0.0, le=5.0, allow_inf_nan=False)
    ]
    candidate_strategies: Annotated[
        list[CandidateStrategyId] | None,
        Field(default=None, min_length=1, max_length=4),
    ]
    discount_rate: Annotated[
        float, Field(default=0.06, gt=-0.5, le=1.0, allow_inf_nan=False)
    ]
    project_lifetime_years: Annotated[int, Field(default=15, ge=1, le=50)]
    criteria: Annotated[
        list[McdaCriterionInput] | None,
        Field(default=None, min_length=1, max_length=12),
    ]
    oat_delta: Annotated[
        float, Field(default=0.10, gt=0.0, lt=1.0, allow_inf_nan=False)
    ]
    oat_method: OatMethod = "topsis"
    oat_perturbation_mode: OatPerturbationMode = "relative"
    seed: Annotated[int, Field(default=42, ge=0, le=2_147_483_647)]

    @model_validator(mode="after")
    def _validate_series_and_strategies(self) -> StudyPipelineRunRequest:
        for field_name in (
            "load_kw",
            "pv_kw",
            "heat_demand_kw",
            "import_price_eur_per_mwh",
            "export_price_eur_per_mwh",
        ):
            series = getattr(self, field_name)
            if series is not None and len(series) != self.horizon_hours:
                raise ValueError(
                    f"{field_name} length ({len(series)}) must equal "
                    f"horizon_hours ({self.horizon_hours})"
                )
        if self.candidate_strategies is not None:
            if len(set(self.candidate_strategies)) != len(self.candidate_strategies):
                raise ValueError("candidate_strategies must not contain duplicates")
        if self.criteria is not None:
            names = [c.name for c in self.criteria]
            if len(set(names)) != len(names):
                raise ValueError("criteria names must be unique")
            if sum(c.weight for c in self.criteria) <= 0.0:
                raise ValueError("sum of criteria weights must be > 0")
        return self


class PortfolioScorecardScenarioInput(BaseModel):
    """Single scenario pillar snapshot for standalone scorecard evaluation."""

    model_config = STRICT_STUDY_REQUEST_CONFIG

    scenario_id: NonBlankStr
    pillars: FiniteJsonDict


class PortfolioScorecardRequest(BaseModel):
    """Standalone request for unified 7-pillar scorecard and MCDA/TOPSIS ranking."""

    model_config = STRICT_STUDY_REQUEST_CONFIG

    baseline: FiniteJsonDict
    scenarios: Annotated[
        list[PortfolioScorecardScenarioInput], Field(min_length=1, max_length=6)
    ]
    criteria: Annotated[
        list[McdaCriterionInput] | None,
        Field(default=None, min_length=1, max_length=16),
    ]
    discount_rate: Annotated[
        float, Field(default=0.06, gt=-0.5, le=1.0, allow_inf_nan=False)
    ]
    project_lifetime_years: Annotated[int, Field(default=15, ge=1, le=50)]
    oat_delta: Annotated[
        float, Field(default=0.10, gt=0.0, lt=1.0, allow_inf_nan=False)
    ]
    oat_method: OatMethod = "topsis"
    oat_perturbation_mode: OatPerturbationMode = "relative"

    @model_validator(mode="after")
    def _validate_unique_ids(self) -> PortfolioScorecardRequest:
        sids = [s.scenario_id for s in self.scenarios]
        if len(set(sids)) != len(sids):
            raise ValueError("scenarios must have unique scenario_id values")
        if self.criteria is not None:
            names = [c.name for c in self.criteria]
            if len(set(names)) != len(names):
                raise ValueError("criteria names must be unique")
            if sum(c.weight for c in self.criteria) <= 0.0:
                raise ValueError("sum of criteria weights must be > 0")
        return self


class ReplayVerifyRequest(BaseModel):
    """Request payload for HMAC-SHA256 signature and deterministic replay audit."""

    model_config = STRICT_STUDY_REQUEST_CONFIG

    study_package: FiniteJsonDict
    signature_hmac_sha256: NonBlankStr | None = None


class PipelineStageSummary(BaseModel):
    """Status and data provenance badge for one pipeline stage."""

    stage_id: str
    stage_number: int
    label: str
    status: StageStatus
    data_source: DataSourceTag
    summary: str


class SiteValidationIssueOut(BaseModel):
    """Normalized issue surfaced by site_model_v1 or site_validation."""

    validator: Literal["site_model_v1", "site_validation"]
    code: str
    severity: Literal["error", "warning"]
    target: str
    message: str


class SiteValidationStageOut(BaseModel):
    """Stage 1 output: dual site-model validation and canonical fingerprint."""

    site_id: str
    site_name: str
    country: StudyCountry
    environment_id: int | None
    sample_preset: SamplePresetId | None
    is_sample: bool
    data_source: DataSourceTag
    grid_import_limit_kw: float
    grid_export_limit_kw: float
    asset_count: int
    building_count: int
    site_model_v1_valid: bool
    site_validation_valid: bool
    overall_valid: bool
    site_fingerprint_sha256: str
    issues: list[SiteValidationIssueOut]
    assets_summary: list[dict[str, Any]]


class ProfilesSummaryOut(BaseModel):
    """Stage 2 output: demand, PV, thermal, and tariff profile summaries."""

    horizon_hours: int
    timestep_minutes: float
    annualization_factor: float
    load_data_source: DataSourceTag
    pv_data_source: DataSourceTag
    heat_data_source: DataSourceTag
    total_load_kwh: float
    peak_load_kw: float
    total_pv_kwh: float
    peak_pv_kw: float
    total_heat_kwh: float
    mean_import_price_eur_per_mwh: float
    co2_kg_per_kwh: float
    timestamps: list[str]
    actual_load_kw: list[float]
    actual_pv_kw: list[float]
    heat_demand_kw: list[float]
    import_price_eur_per_mwh: list[float]


class ForecastEvaluationOut(BaseModel):
    """Stage 3 output: P10/P50/P90 uncertainty bands and Seasonal-Naive skill score."""

    data_source: DataSourceTag
    naive_lag_steps: int
    rmse_kw: float
    mae_kw: float
    naive_rmse_kw: float
    naive_mae_kw: float
    rmse_skill_score: float | None
    mae_delta_kw: float
    p10_p90_coverage_pct: float
    forecast_load_kw: list[float]
    forecast_pv_p50_kw: list[float]
    forecast_pv_p10_kw: list[float]
    forecast_pv_p90_kw: list[float]
    forecast_net_load_p50_kw: list[float]
    forecast_net_load_p10_kw: list[float]
    forecast_net_load_p90_kw: list[float]


class DispatchStrategyResultOut(BaseModel):
    """Dispatch simulation and tariff reconciliation for one baseline or candidate."""

    strategy_id: str
    label: str
    is_baseline: bool
    summary: dict[str, Any]
    tariff_bill: dict[str, Any]
    faas_ancillary_revenue_eur: float
    invariants_ok: bool
    series: dict[str, list[float]]


class DispatchComparisonOut(BaseModel):
    """Stage 4 output: named No-Flexibility Baseline plus candidate strategies."""

    baseline_id: str
    baseline: DispatchStrategyResultOut
    candidates: list[DispatchStrategyResultOut]
    all_invariants_ok: bool


class PortfolioScorecardResponse(BaseModel):
    """Response wrapper for the unified 7-pillar EMS portfolio scorecard."""

    annualization_factor: float | None = None
    scenario_count: int
    scenario_ids: list[str]
    scenario_scorecards: dict[str, Any]
    mcda_ranking: dict[str, Any]
    portfolio_summary: dict[str, Any]


class StudyPackageOut(BaseModel):
    """Stage 6 output: shareable reproducible manifest and signed replay spec."""

    package_version: str
    manifest: dict[str, Any]
    signature_hmac_sha256: str
    replay_spec: dict[str, Any]
    expected_metrics: dict[str, float]
    provenance_summary: dict[str, Any]


class StudyPipelineRunResponse(BaseModel):
    """Complete response for the 6-stage End-to-End District Study Pipeline."""

    pipeline_version: str
    is_sample: bool
    sample_label: str | None
    pipeline_stages: list[PipelineStageSummary]
    site_validation: SiteValidationStageOut
    profiles_summary: ProfilesSummaryOut
    forecast_evaluation: ForecastEvaluationOut
    dispatch_comparison: DispatchComparisonOut
    portfolio_scorecard: PortfolioScorecardResponse
    digires_scorecard: dict[str, Any]
    study_package: StudyPackageOut


class ReplayVerifyResponse(BaseModel):
    """Verification report for HMAC signature and deterministic replay equality."""

    signature_valid: bool
    fingerprint_matches: bool
    results_identical: bool
    max_numeric_diff: float
    original_fingerprint_sha256: str
    recomputed_fingerprint_sha256: str
    checked_metrics: dict[str, dict[str, float]]
    notes: list[str]
