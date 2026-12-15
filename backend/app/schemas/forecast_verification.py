"""Pydantic v2 schemas for multivariate probabilistic forecast verification and conformalized MinT."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class _StrictRequestModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


# ---------------------------------------------------------------------------
# 1. Multivariate Proper Scoring Rules (Energy Score & Variogram Score)
# ---------------------------------------------------------------------------


class MultivariateScoreRequest(_StrictRequestModel):
    actuals: list[list[float]] = Field(
        ...,
        min_length=1,
        description="Observed multivariate target vectors of shape (N_eval, D).",
    )
    candidate_ensembles: list[list[list[float]]] = Field(
        ...,
        min_length=1,
        description="Candidate ensemble trajectories of shape (N_eval, M, D) with M >= 2.",
    )
    baseline_ensembles: list[list[list[float]]] | None = Field(
        default=None,
        description="Optional baseline ensemble trajectories of shape (N_eval, M_base, D).",
    )
    variogram_order_p: float = Field(
        default=0.5,
        gt=0.0,
        le=10.0,
        description="Positive order p for the Variogram Score (default 0.5).",
    )
    weights: list[list[float]] | None = Field(
        default=None,
        description="Optional D x D non-negative pair weight matrix for the Variogram Score.",
    )


class MultivariateEnsembleScoreSummary(BaseModel):
    mean_energy_score: float
    mean_variogram_score: float
    per_case_energy_scores: list[float]
    per_case_variogram_scores: list[float]


class MultivariateBaselineScoreSummary(MultivariateEnsembleScoreSummary):
    ensemble_size: int


class MultivariateScoreBaselineDelta(BaseModel):
    energy_score_delta: float
    energy_skill_score: float | None
    variogram_score_delta: float
    variogram_skill_score: float | None
    improved_on_energy_score: bool
    improved_on_variogram_score: bool


class MultivariateScoreResponse(BaseModel):
    n_cases: int
    dimension: int
    ensemble_size: int
    variogram_order_p: float
    candidate: MultivariateEnsembleScoreSummary
    baseline: MultivariateBaselineScoreSummary | None = None
    baseline_delta: MultivariateScoreBaselineDelta | None = None
    data_source: Literal["user_supplied"] = "user_supplied"


# ---------------------------------------------------------------------------
# 2. Kupiec POF & Christoffersen Coverage Backtest
# ---------------------------------------------------------------------------


class CoverageBacktestRequest(_StrictRequestModel):
    experiment_id: int | None = Field(
        default=None,
        ge=1,
        description="Optional owned Experiment ID to hydrate actuals and prediction intervals from DB.",
    )
    actuals: list[float] | None = Field(
        default=None,
        min_length=2,
        description="Observed target series (required unless experiment_id is provided).",
    )
    lower: list[float] | None = Field(
        default=None,
        min_length=2,
        description="Candidate lower prediction interval bounds.",
    )
    upper: list[float] | None = Field(
        default=None,
        min_length=2,
        description="Candidate upper prediction interval bounds.",
    )
    alpha: float = Field(
        default=0.10,
        gt=0.0,
        lt=1.0,
        description="Nominal miscoverage rate alpha in (0, 1) (default 0.10 for 90% PI).",
    )
    significance_level: float = Field(
        default=0.05,
        gt=0.0,
        lt=1.0,
        description="Hypothesis test significance level in (0, 1) (default 0.05).",
    )
    baseline_lower: list[float] | None = Field(
        default=None,
        min_length=2,
        description="Optional baseline lower prediction interval bounds.",
    )
    baseline_upper: list[float] | None = Field(
        default=None,
        min_length=2,
        description="Optional baseline upper prediction interval bounds.",
    )


class TransitionCounts(BaseModel):
    n00: int
    n01: int
    n10: int
    n11: int


class TransitionProbabilities(BaseModel):
    pi_01: float
    pi_11: float
    pi_2: float


class LikelihoodRatioTestResult(BaseModel):
    lr_stat: float
    df: int
    p_value: float
    passes: bool


class ChristoffersenIndependenceResult(LikelihoodRatioTestResult):
    degenerate: bool


class SingleCoverageBacktestResult(BaseModel):
    n_samples: int
    alpha: float
    nominal_coverage: float
    picp: float
    ace: float
    winkler_score: float
    pinaw: float | None
    mean_width: float
    inverted_interval_count: int
    n_exceedances: int
    n_covered: int
    empirical_exceedance_rate: float
    exceedance_sequence: list[int]
    transitions: TransitionCounts
    transition_probabilities: TransitionProbabilities
    kupiec_uc: LikelihoodRatioTestResult
    christoffersen_ind: ChristoffersenIndependenceResult
    conditional_coverage_cc: LikelihoodRatioTestResult
    passes_uc: bool
    passes_ind: bool
    passes_cc: bool


class CoverageBacktestBaselineDelta(BaseModel):
    winkler_delta: float
    winkler_skill_score: float | None
    picp_delta: float
    ace_abs_reduction: float
    passes_uc_upgraded: bool
    passes_ind_upgraded: bool
    passes_cc_upgraded: bool


class CoverageBacktestResponse(SingleCoverageBacktestResult):
    significance_level: float
    baseline: SingleCoverageBacktestResult | None = None
    baseline_delta: CoverageBacktestBaselineDelta | None = None
    data_source: Literal["database_experiment", "user_supplied"] = "user_supplied"
    hydrated_experiment_id: int | None = None
    hydration_notes: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 3. Finite-Sample Modified Diebold-Mariano Test
# ---------------------------------------------------------------------------


class DieboldMarianoRequest(_StrictRequestModel):
    candidate_experiment_id: int | None = Field(
        default=None,
        ge=1,
        description="Optional owned candidate Experiment ID to hydrate forecast errors from DB.",
    )
    baseline_experiment_id: int | None = Field(
        default=None,
        ge=1,
        description="Optional owned baseline Experiment ID to hydrate forecast errors from DB.",
    )
    candidate_losses: list[float] | None = Field(
        default=None,
        min_length=2,
        description="Direct candidate loss sequence L_cand,t.",
    )
    baseline_losses: list[float] | None = Field(
        default=None,
        min_length=2,
        description="Direct baseline loss sequence L_base,t.",
    )
    actuals: list[float] | None = Field(
        default=None,
        min_length=2,
        description="Observed actuals when supplying point forecasts.",
    )
    candidate_forecast: list[float] | None = Field(
        default=None,
        min_length=2,
        description="Candidate point forecast series.",
    )
    baseline_forecast: list[float] | None = Field(
        default=None,
        min_length=2,
        description="Baseline point forecast series.",
    )
    loss_fn: Literal["mae", "mse"] = Field(
        default="mse",
        description="Loss function applied when forecasts/experiments are supplied.",
    )
    horizon: int = Field(
        default=1,
        ge=1,
        description="Forecast horizon h >= 1 for finite-sample modified DM correction.",
    )
    max_lag: int | None = Field(
        default=None,
        ge=0,
        description="Newey-West Bartlett-kernel truncation lag (defaults to horizon - 1).",
    )
    significance_level: float = Field(
        default=0.05,
        gt=0.0,
        lt=1.0,
        description="Hypothesis test size in (0, 1) (default 0.05).",
    )
    alternative: Literal["two_sided", "candidate_better", "baseline_better"] = Field(
        default="two_sided",
        description="Alternative hypothesis direction.",
    )


class DieboldMarianoBaselineDelta(BaseModel):
    mean_candidate_loss: float
    mean_baseline_loss: float
    mean_loss_diff: float
    loss_reduction_pct: float | None


class DieboldMarianoResponse(BaseModel):
    n_samples: int
    horizon: int
    max_lag: int
    alternative: Literal["two_sided", "candidate_better", "baseline_better"]
    significance_level: float
    loss_fn: str
    dm_stat: float
    modified_dm_stat: float
    finite_sample_factor: float
    degrees_of_freedom: int
    p_value: float
    hac_variance: float
    degenerate_zero_variance: bool
    statistically_significant: bool
    winner: Literal["candidate", "baseline", "tie"]
    baseline_delta: DieboldMarianoBaselineDelta
    data_source: Literal["database_experiments", "user_supplied"] = "user_supplied"
    hydrated_candidate_experiment_id: int | None = None
    hydrated_baseline_experiment_id: int | None = None
    hydration_notes: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 4. Non-Gaussian Conformalized MinT Reconciliation
# ---------------------------------------------------------------------------


class ConformalMintRequest(_StrictRequestModel):
    hierarchy: dict[str, Any] | None = Field(
        default=None,
        description="Declarative hierarchy specification ('children', 'edges', or 'groups').",
    )
    summing_matrix: list[list[float]] | None = Field(
        default=None,
        description="Explicit binary n_total x n_bottom summing matrix S.",
    )
    series_names: list[str] | None = Field(
        default=None,
        description="Optional length-n_total series names when supplying summing_matrix.",
    )
    calibration_base_forecasts: list[list[float]] = Field(
        ...,
        min_length=10,
        description="Calibration base forecasts of shape (N_cal, n_total) with N_cal >= 10.",
    )
    calibration_actuals: list[list[float]] = Field(
        ...,
        min_length=10,
        description="Calibration actuals of shape (N_cal, n_total).",
    )
    test_base_forecasts: list[list[float]] = Field(
        ...,
        min_length=1,
        description="Test base forecasts of shape (N_test, n_total).",
    )
    test_actuals: list[list[float]] | None = Field(
        default=None,
        description="Optional test actuals of shape (N_test, n_total) for empirical evaluation.",
    )
    alpha: float = Field(
        default=0.10,
        gt=0.0,
        lt=1.0,
        description="Nominal miscoverage rate in (0, 1) (default 0.10).",
    )
    method: Literal["mint_shrink", "wls_var", "ols", "bottom_up"] = Field(
        default="mint_shrink",
        description="Hierarchical reconciliation method.",
    )
    non_negative: bool = Field(
        default=True,
        description="Apply exact non-negative coherent projection and floor interval lower bounds at 0.",
    )
    asymmetric_conformal: bool = Field(
        default=True,
        description="Use separate lower/upper split-conformal tail quantiles for skewed series.",
    )


class ConformalIntervalsOutput(BaseModel):
    lower: list[list[float]]
    upper: list[list[float]]
    lower_radii: list[float]
    upper_radii: list[float]


class GaussianBaselineIntervalsOutput(BaseModel):
    lower: list[list[float]]
    upper: list[list[float]]


class CoherenceDiagnostics(BaseModel):
    base_max_incoherence: float
    reconciled_max_incoherence: float
    is_coherent: bool


class ConformalMintSeriesComparison(BaseModel):
    series_name: str
    is_aggregate: bool
    conformal_lower_radius: float
    conformal_upper_radius: float
    mean_width_conformal: float
    mean_width_gaussian: float
    negative_bounds_conformal: int
    negative_bounds_gaussian: int
    picp_conformal: float | None
    picp_gaussian: float | None
    ace_conformal: float | None
    ace_gaussian: float | None
    winkler_conformal: float | None
    winkler_gaussian: float | None
    winkler_delta: float | None


class ConformalMintBaselineDelta(BaseModel):
    per_series_comparison: list[ConformalMintSeriesComparison]
    mean_picp_conformal: float | None
    mean_picp_gaussian: float | None
    mean_winkler_conformal: float | None
    mean_winkler_gaussian: float | None
    winkler_improvement_pct: float | None
    negative_bounds_eliminated: int


class ConformalMintResponse(BaseModel):
    method: Literal["mint_shrink", "wls_var", "ols", "bottom_up"]
    alpha: float
    nominal_coverage: float
    non_negative: bool
    asymmetric_conformal: bool
    n_calibration: int
    n_test: int
    n_total_series: int
    series_names: list[str]
    aggregate_names: list[str]
    bottom_names: list[str]
    shrinkage_intensity: float | None
    reconciled_point_forecasts: list[list[float]]
    conformal_intervals: ConformalIntervalsOutput
    gaussian_baseline_intervals: GaussianBaselineIntervalsOutput
    coherence: CoherenceDiagnostics
    non_negative_violations_conformal: int
    non_negative_violations_gaussian_baseline: int
    baseline_delta: ConformalMintBaselineDelta
    data_source: Literal["user_supplied"] = "user_supplied"
