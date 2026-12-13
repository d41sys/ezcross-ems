"""Pydantic v2 request and response schemas for Wasserstein DRO dispatch endpoints."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

DroDataSource = Literal[
    "database_environment_with_user_scenarios",
    "user_supplied",
    "sample_preset",
]


class _StrictBase(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class DroBatteryConfig(_StrictBase):
    """BESS physical and economic parameters for W-DRO dispatch."""

    capacity_kwh: float = Field(default=0.0, ge=0.0)
    max_charge_kw: float | None = Field(default=None, ge=0.0)
    max_discharge_kw: float | None = Field(default=None, ge=0.0)
    max_power_kw: float | None = Field(default=None, ge=0.0)
    charge_efficiency: float = Field(default=0.95, gt=0.0, le=1.0)
    discharge_efficiency: float = Field(default=0.95, gt=0.0, le=1.0)
    soc_min_fraction: float = Field(default=0.10, ge=0.0, le=1.0)
    soc_max_fraction: float = Field(default=0.90, ge=0.0, le=1.0)
    initial_soc_fraction: float = Field(default=0.50, ge=0.0, le=1.0)
    self_discharge_rate_per_hour: float = Field(default=0.0, ge=0.0, lt=1.0)
    terminal_soc_mode: Literal["free", "cyclic", "at_least_initial"] = "free"
    degradation_eur_per_kwh: float = Field(default=0.0, ge=0.0)

    @model_validator(mode="after")
    def _validate_soc_order(self) -> DroBatteryConfig:
        if self.soc_min_fraction > self.soc_max_fraction:
            raise ValueError("soc_min_fraction must be <= soc_max_fraction")
        if not (
            self.soc_min_fraction <= self.initial_soc_fraction <= self.soc_max_fraction
        ):
            raise ValueError(
                "initial_soc_fraction must lie within [soc_min_fraction, soc_max_fraction]"
            )
        return self


class DroScenarioInput(_StrictBase):
    """Single empirical scenario entry for two-stage W-DRO dispatch."""

    scenario_id: str = Field(..., min_length=1, max_length=128)
    probability: float = Field(..., gt=0.0, le=1.0)
    demand_kw: list[float] = Field(..., min_length=1, max_length=168)
    pv_kw: list[float] | None = Field(default=None, min_length=1, max_length=168)
    da_import_price_eur_per_kwh: list[float] | None = Field(
        default=None, min_length=1, max_length=168
    )
    da_export_price_eur_per_kwh: list[float] | None = Field(
        default=None, min_length=1, max_length=168
    )
    imb_deficit_price_eur_per_kwh: list[float] | None = Field(
        default=None, min_length=1, max_length=168
    )
    imb_surplus_price_eur_per_kwh: list[float] | None = Field(
        default=None, min_length=1, max_length=168
    )


class OutOfSampleShiftConfig(_StrictBase):
    """Configuration for deterministic out-of-sample distributional-shift stress test."""

    mean_shift_kw: float = Field(default=0.0)
    variance_scale: float = Field(default=1.25, gt=0.0, le=10.0)
    tail_spike_kw: float = Field(default=8.0, ge=0.0)
    tail_probability: float = Field(default=0.20, ge=0.0, le=1.0)
    n_test_scenarios: int = Field(default=24, ge=2, le=100)
    seed: int = Field(default=42, ge=0)


class _DroBaseRequest(_StrictBase):
    environment_id: int | None = Field(default=None, ge=1)
    is_sample_preset: bool = Field(default=False)
    dt_hours: float = Field(default=1.0, gt=0.0, le=24.0)
    grid_import_limit_kw: float | None = Field(default=None, ge=0.0)
    grid_export_limit_kw: float | None = Field(default=None, ge=0.0)
    battery: DroBatteryConfig | None = Field(default=None)
    da_import_price_eur_per_kwh: list[float] | None = Field(
        default=None, min_length=1, max_length=168
    )
    da_export_price_eur_per_kwh: list[float] | None = Field(
        default=None, min_length=1, max_length=168
    )
    imb_deficit_price_eur_per_kwh: list[float] | None = Field(
        default=None, min_length=1, max_length=168
    )
    imb_surplus_price_eur_per_kwh: list[float] | None = Field(
        default=None, min_length=1, max_length=168
    )
    allow_pv_curtailment: bool = Field(default=True)
    pv_curtailment_cost_eur_per_kwh: float = Field(default=0.0, ge=0.0)
    allow_load_shedding: bool = Field(default=True)
    voll_eur_per_kwh: float = Field(default=5.0, ge=0.0)
    demand_charge_eur_per_kw: float = Field(default=0.0, ge=0.0)
    risk_aversion: float = Field(default=0.0, ge=0.0, le=1.0)
    cvar_alpha: float = Field(default=0.95, gt=0.0, lt=1.0)
    support_margin_kw: float = Field(default=10.0, ge=0.0)
    net_load_min_kw: list[float] | None = Field(
        default=None, min_length=1, max_length=168
    )
    net_load_max_kw: list[float] | None = Field(
        default=None, min_length=1, max_length=168
    )
    scenarios: list[DroScenarioInput] = Field(..., min_length=1, max_length=50)
    out_of_sample_shift: OutOfSampleShiftConfig | None = Field(default=None)


class DroDispatchSolveRequest(_DroBaseRequest):
    """Request payload for POST /api/v1/dro-dispatch/solve."""

    wasserstein_radius_kwh: float = Field(default=10.0, ge=0.0)


class DroRadiusFrontierRequest(_DroBaseRequest):
    """Request payload for POST /api/v1/dro-dispatch/radius-frontier."""

    radii_kwh: list[float] = Field(
        default=[0.0, 2.5, 5.0, 10.0, 20.0, 40.0],
        min_length=2,
        max_length=15,
    )

    @field_validator("radii_kwh")
    @classmethod
    def _validate_radii(cls, values: list[float]) -> list[float]:
        if any(v < 0.0 for v in values):
            raise ValueError("All radii_kwh entries must be >= 0")
        if len(set(values)) < 2:
            raise ValueError("radii_kwh must contain at least 2 distinct values")
        return values


# ---------------------------------------------------------------------------
# Response models
# ---------------------------------------------------------------------------
class DroFirstStageSchedule(BaseModel):
    da_buy_kw: list[float]
    da_sell_kw: list[float]
    da_net_kw: list[float]
    da_buy_kwh: float
    da_sell_kwh: float


class DroScenarioDetail(BaseModel):
    scenario_id: str
    probability: float
    nominal_cost_eur: float
    worst_case_scenario_cost_eur: float
    da_cost_eur: float
    imbalance_cost_eur: float
    degradation_cost_eur: float
    curtailment_cost_eur: float
    load_shedding_cost_eur: float
    demand_charge_eur: float
    peak_import_kw: float
    net_grid_kw: list[float]
    imb_up_kw: list[float]
    imb_dn_kw: list[float]
    battery_charge_kw: list[float]
    battery_discharge_kw: list[float]
    battery_soc_kwh: list[float]
    pv_curtailment_kw: list[float]
    load_shedding_kw: list[float]
    max_energy_balance_residual_kw: float
    max_soc_residual_kwh: float


class DroComparatorSummary(BaseModel):
    strategy: str
    first_stage: DroFirstStageSchedule
    in_sample_expected_cost_eur: float
    in_sample_cvar95_eur: float
    in_sample_cvar_alpha_eur: float
    in_sample_worst_case_cost_eur: float
    oos_expected_cost_eur: float
    oos_var95_eur: float
    oos_cvar95_eur: float
    oos_worst_case_cost_eur: float
    oos_expected_imbalance_up_kwh: float
    oos_expected_imbalance_dn_kwh: float
    oos_total_imbalance_volume_kwh: float
    oos_expected_load_shedding_kwh: float
    mean_soc_kwh: list[float]
    min_soc_kwh: list[float]
    max_soc_kwh: list[float]
    all_physics_bounds_respected: bool


class DroSaaSummary(DroComparatorSummary):
    in_sample_objective_eur: float
    dual_lambda_eur_per_kwh: float


class DroWdroSolutionSummary(DroComparatorSummary):
    in_sample_nominal_cost_eur: float
    dual_lambda_eur_per_kwh: float
    scenarios: list[DroScenarioDetail]


class DroSupportBounds(BaseModel):
    net_load_min_kw: list[float]
    net_load_max_kw: list[float]


class DroBaselineDelta(BaseModel):
    in_sample_worst_case_cost_eur: float
    in_sample_nominal_cost_eur: float
    price_of_robustness_eur: float
    dual_lambda_eur_per_kwh: float
    oos_expected_cost_vs_p50_delta_eur: float
    oos_expected_cost_vs_saa_delta_eur: float
    oos_cvar95_vs_p50_delta_eur: float
    oos_cvar95_vs_saa_delta_eur: float
    tail_cost_reduction_vs_p50_pct: float
    tail_cost_reduction_vs_saa_pct: float
    imbalance_volume_delta_vs_p50_kwh: float
    da_hedge_shift_kwh: float
    all_physics_bounds_respected: bool


class DroDispatchSolveResponse(BaseModel):
    status: str
    data_source: DroDataSource
    environment_id: int | None
    hydration_notes: list[str]
    horizon_steps: int
    dt_hours: float
    scenario_count: int
    wasserstein_radius_kwh: float
    support_margin_kw: float
    risk_aversion: float
    cvar_alpha: float
    dual_lambda_eur_per_kwh: float
    support_bounds: DroSupportBounds
    out_of_sample_config: OutOfSampleShiftConfig
    deterministic_p50_baseline: DroComparatorSummary
    empirical_saa_baseline: DroSaaSummary
    wdro_solution: DroWdroSolutionSummary
    baseline_delta: DroBaselineDelta


class DroFrontierPoint(BaseModel):
    radius_kwh: float
    worst_case_objective_eur: float
    nominal_expected_cost_eur: float
    dual_lambda_eur_per_kwh: float
    oos_expected_cost_eur: float
    oos_cvar95_eur: float
    oos_worst_case_cost_eur: float
    da_hedge_shift_kwh: float
    price_of_robustness_eur: float
    all_physics_bounds_respected: bool


class DroRadiusFrontierResponse(BaseModel):
    status: str
    data_source: DroDataSource
    environment_id: int | None
    hydration_notes: list[str]
    horizon_steps: int
    dt_hours: float
    scenario_count: int
    risk_aversion: float
    cvar_alpha: float
    radii_kwh: list[float]
    out_of_sample_config: OutOfSampleShiftConfig
    deterministic_p50_baseline: DroComparatorSummary
    points: list[DroFrontierPoint]
    recommended_radius_kwh: float
    recommended_point: DroFrontierPoint
    monotonicity_verified: bool
