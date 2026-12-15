"""Pydantic v2 schemas for rolling-horizon dispatch, intraday re-dispatch, and study manifests."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

DataSourceTag = Literal[
    "database_simulation",
    "database_environment_with_user_series",
    "user_supplied",
    "sample_preset",
]


class RollingBessConfig(BaseModel):
    """BESS parameters using fractional state-of-charge bounds in [0, 1]."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    capacity_kwh: float = Field(..., ge=0.0)
    max_charge_kw: float = Field(..., ge=0.0)
    max_discharge_kw: float = Field(..., ge=0.0)
    min_soc: float = Field(default=0.1, ge=0.0, le=1.0)
    max_soc: float = Field(default=0.9, ge=0.0, le=1.0)
    initial_soc: float = Field(default=0.5, ge=0.0, le=1.0)
    charge_efficiency: float = Field(default=0.95, gt=0.0, le=1.0)
    discharge_efficiency: float = Field(default=0.95, gt=0.0, le=1.0)

    @model_validator(mode="after")
    def _validate_soc_bounds(self) -> RollingBessConfig:
        if self.min_soc > self.max_soc:
            raise ValueError(
                f"bess.min_soc ({self.min_soc}) must be <= bess.max_soc ({self.max_soc})"
            )
        if not (self.min_soc <= self.initial_soc <= self.max_soc):
            raise ValueError(
                f"bess.initial_soc ({self.initial_soc}) must lie in "
                f"[{self.min_soc}, {self.max_soc}]"
            )
        return self


class IntradayBessConfig(BaseModel):
    """BESS parameters using absolute kWh state-of-charge bounds for intraday DP."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    capacity_kwh: float = Field(..., ge=0.0)
    max_charge_kw: float = Field(..., ge=0.0)
    max_discharge_kw: float = Field(..., ge=0.0)
    charge_efficiency: float = Field(default=0.95, gt=0.0, le=1.0)
    discharge_efficiency: float = Field(default=0.95, gt=0.0, le=1.0)
    soc_min_kwh: float | None = Field(default=None, ge=0.0)
    soc_max_kwh: float | None = Field(default=None, ge=0.0)
    soc_init_kwh: float | None = Field(default=None, ge=0.0)
    terminal_soc_min_kwh: float | None = Field(default=None, ge=0.0)
    terminal_soc_max_kwh: float | None = Field(default=None, ge=0.0)
    enforce_cyclic_soc: bool = False
    degradation_cost_eur_per_kwh: float = Field(default=0.0, ge=0.0)

    @model_validator(mode="after")
    def _validate_kwh_bounds(self) -> IntradayBessConfig:
        soc_min = 0.0 if self.soc_min_kwh is None else self.soc_min_kwh
        soc_max = self.capacity_kwh if self.soc_max_kwh is None else self.soc_max_kwh
        if soc_min > self.capacity_kwh:
            raise ValueError(
                f"bess.soc_min_kwh ({soc_min}) must be <= bess.capacity_kwh ({self.capacity_kwh})"
            )
        if soc_max > self.capacity_kwh:
            raise ValueError(
                f"bess.soc_max_kwh ({soc_max}) must be <= bess.capacity_kwh ({self.capacity_kwh})"
            )
        if soc_min > soc_max:
            raise ValueError(
                f"bess.soc_min_kwh ({soc_min}) must be <= bess.soc_max_kwh ({soc_max})"
            )
        if self.soc_init_kwh is not None and not (
            soc_min <= self.soc_init_kwh <= soc_max
        ):
            raise ValueError(
                f"bess.soc_init_kwh ({self.soc_init_kwh}) must lie in [{soc_min}, {soc_max}]"
            )
        if self.enforce_cyclic_soc and (
            self.terminal_soc_min_kwh is not None
            or self.terminal_soc_max_kwh is not None
        ):
            raise ValueError(
                "bess.enforce_cyclic_soc cannot be combined with explicit "
                "terminal_soc_min_kwh or terminal_soc_max_kwh"
            )
        return self


class OrderBookTierInput(BaseModel):
    """Single price-volume tier in a SIDC/XBID intraday order book ladder."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    price_eur_per_kwh: float
    volume_kw: float = Field(..., ge=0.0)


class OrderBookProbeRequest(BaseModel):
    """Single-step intraday order-book clearing preview parameters."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    requested_kw: float
    dt_hours: float = Field(default=1.0, gt=0.0, le=24.0)
    ask_tiers: list[OrderBookTierInput] | None = None
    bid_tiers: list[OrderBookTierInput] | None = None
    id_ask_price_eur_per_kwh: float | None = None
    id_bid_price_eur_per_kwh: float | None = None
    id_liquidity_limit_kw: float | None = Field(default=None, ge=0.0)
    id_fee_eur_per_kwh: float = Field(default=0.0, ge=0.0)
    gate_open: bool = True


class StudyManifestRequest(BaseModel):
    """Input for building a canonical deterministic SHA-256 study manifest."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    environment_id: int | None = Field(default=None, ge=1)
    site_config: dict[str, Any] | None = None
    site_hash: str | None = Field(default=None, min_length=1)
    dataset_version: str = Field(..., min_length=1, max_length=256)
    dataset_hash: str = Field(..., min_length=1, max_length=256)
    algorithm_id: str = Field(..., min_length=1, max_length=256)
    algorithm_params: dict[str, Any] | None = None
    baseline_id: str = Field(..., min_length=1, max_length=256)
    seed: int = 42
    horizon_steps: int = Field(..., ge=1)
    timestep_minutes: float = Field(..., gt=0.0)


class StudyManifestResponse(BaseModel):
    """Canonical SHA-256 study manifest."""

    manifest_version: str
    site_hash: str
    dataset_version: str
    dataset_hash: str
    algorithm_id: str
    algorithm_params_hash: str
    baseline_id: str
    seed: int
    horizon_steps: int
    timestep_minutes: float
    study_fingerprint_sha256: str


class RollingHorizonStudyRequest(BaseModel):
    """Request for a two-stage DA -> RT rolling-horizon dispatch study."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    environment_id: int | None = Field(default=None, ge=1)
    simulation_id: int | None = Field(default=None, ge=1)
    committed_schedule_kw: list[float] | None = Field(
        default=None, min_length=1, max_length=8760
    )
    actual_load_kw: list[float] | None = Field(
        default=None, min_length=1, max_length=8760
    )
    actual_pv_kw: list[float] | None = Field(
        default=None, min_length=1, max_length=8760
    )
    forecast_load_kw: list[float] | None = Field(
        default=None, min_length=1, max_length=8760
    )
    forecast_pv_kw: list[float] | None = Field(
        default=None, min_length=1, max_length=8760
    )
    load_error_pct: float = Field(default=0.0, ge=-95.0, le=500.0)
    pv_error_pct: float = Field(default=0.0, ge=-100.0, le=500.0)
    timestep_minutes: float = Field(default=60.0, gt=0.0, le=60.0)
    lookahead_steps: int = Field(default=4, ge=1, le=96)
    bess: RollingBessConfig | None = None
    grid_import_limit_kw: float | None = Field(default=None, ge=0.0)
    grid_export_limit_kw: float | None = Field(default=None, ge=0.0)
    imbalance_price_eur_per_mwh: float | list[float] = 120.0
    retail_tariff_eur_per_mwh: float | list[float] = 250.0
    co2_kg_per_kwh: float = Field(default=0.25, ge=0.0)
    baseline_label: str = Field(
        default="uncontrolled_baseline", min_length=1, max_length=128
    )
    is_sample_preset: bool = False
    scorecard_targets: dict[str, float] | None = None
    seed: int = 42


class RollingHorizonSeries(BaseModel):
    """Step-by-step trajectories produced by the rolling-horizon dispatch engine."""

    net_grid_kw: list[float]
    bess_power_kw: list[float]
    soc: list[float]
    pv_curtailment_kw: list[float]
    deviation_kw: list[float]
    baseline_net_grid_kw: list[float]
    baseline_deviation_kw: list[float]


class RollingHorizonSummary(BaseModel):
    """Aggregate energy, cost, CO2, and constraint-violation summary metrics."""

    total_load_kwh: float
    total_pv_available_kwh: float
    total_pv_curtailed_kwh: float
    total_grid_import_kwh: float
    total_grid_export_kwh: float
    baseline_grid_import_kwh: float
    baseline_grid_export_kwh: float
    total_bess_charge_kwh: float
    total_bess_discharge_kwh: float
    initial_bess_energy_kwh: float
    final_bess_energy_kwh: float
    bess_energy_balance_error_kwh: float
    total_deviation_kwh: float
    baseline_total_deviation_kwh: float
    deviation_reduction_pct: float
    imbalance_cost_eur: float
    baseline_imbalance_cost_eur: float
    imbalance_cost_delta_eur: float
    retail_import_cost_eur: float
    baseline_retail_import_cost_eur: float
    avoided_cost_eur: float
    baseline_avoided_cost_eur: float
    market_revenue_eur: float
    self_consumption_pct: float
    baseline_self_consumption_pct: float
    self_sufficiency_pct: float
    baseline_self_sufficiency_pct: float
    peak_import_kw: float
    baseline_peak_import_kw: float
    co2_kg: float
    baseline_co2_kg: float
    zero_export_violations: int
    import_limit_violations: int
    soc_violations: int


class RollingHorizonStudyResponse(BaseModel):
    """Response payload for a DA -> RT rolling-horizon dispatch study."""

    data_source: DataSourceTag
    baseline_label: str
    environment_id: int | None
    simulation_id: int | None
    hydration_notes: list[str]
    horizon_steps: int
    timestep_minutes: float
    lookahead_steps: int
    series: RollingHorizonSeries
    summary: RollingHorizonSummary
    scorecard: dict[str, Any]
    algorithm_params: dict[str, Any]
    manifest: StudyManifestResponse


class IntradayRedispatchRequest(BaseModel):
    """Request for 3-stage DA -> SIDC Intraday -> RT BESS re-dispatch attribution."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    environment_id: int | None = Field(default=None, ge=1)
    simulation_id: int | None = Field(default=None, ge=1)
    is_sample_preset: bool = False
    da_demand_forecast_kw: list[float] | None = Field(
        default=None, min_length=1, max_length=8760
    )
    da_pv_forecast_kw: list[float] | None = Field(
        default=None, min_length=1, max_length=8760
    )
    id_demand_forecast_kw: list[float] | None = Field(
        default=None, min_length=1, max_length=8760
    )
    id_pv_forecast_kw: list[float] | None = Field(
        default=None, min_length=1, max_length=8760
    )
    actual_demand_kw: list[float] | None = Field(
        default=None, min_length=1, max_length=8760
    )
    actual_pv_kw: list[float] | None = Field(
        default=None, min_length=1, max_length=8760
    )
    da_import_price_eur_per_kwh: list[float] | None = Field(
        default=None, min_length=1, max_length=8760
    )
    da_export_price_eur_per_kwh: list[float] | None = Field(
        default=None, min_length=1, max_length=8760
    )
    imb_deficit_price_eur_per_kwh: list[float] | None = Field(
        default=None, min_length=1, max_length=8760
    )
    imb_surplus_price_eur_per_kwh: list[float] | None = Field(
        default=None, min_length=1, max_length=8760
    )
    expected_imb_deficit_price_eur_per_kwh: list[float] | None = Field(
        default=None, min_length=1, max_length=8760
    )
    expected_imb_surplus_price_eur_per_kwh: list[float] | None = Field(
        default=None, min_length=1, max_length=8760
    )
    id_ask_price_eur_per_kwh: list[float] | None = Field(
        default=None, min_length=1, max_length=8760
    )
    id_bid_price_eur_per_kwh: list[float] | None = Field(
        default=None, min_length=1, max_length=8760
    )
    id_liquidity_limit_kw: float | list[float] | None = None
    id_ask_tiers: list[list[OrderBookTierInput]] | None = None
    id_bid_tiers: list[list[OrderBookTierInput]] | None = None
    id_fee_eur_per_kwh: float = Field(default=0.0, ge=0.0)
    id_gate_open: list[bool] | None = None
    da_position_kw: list[float] | None = Field(
        default=None, min_length=1, max_length=8760
    )
    da_bess_charge_kw: list[float] | None = Field(
        default=None, min_length=1, max_length=8760
    )
    da_bess_discharge_kw: list[float] | None = Field(
        default=None, min_length=1, max_length=8760
    )
    bess: IntradayBessConfig | None = None
    dt_hours: float = Field(default=1.0, gt=0.0, le=24.0)
    grid_import_limit_kw: float | list[float] | None = None
    grid_export_limit_kw: float | list[float] | None = None
    allow_pv_curtailment: bool = True
    voll_eur_per_kwh: float = Field(default=10.0, ge=0.0)
    order_book_probe: OrderBookProbeRequest | None = None


class IntradayRedispatchResponse(BaseModel):
    """Response payload for 3-stage intraday continuous re-dispatch study."""

    data_source: DataSourceTag
    environment_id: int | None
    simulation_id: int | None
    hydration_notes: list[str]
    horizon_steps: int
    dt_hours: float
    stage1_day_ahead: dict[str, Any]
    stage2_intraday: dict[str, Any]
    stage3_realtime: dict[str, Any]
    benchmarks: dict[str, Any]
    deltas: dict[str, Any]
    total_cost_eur: float
    da_cost_eur: float
    id_trade_cost_eur: float
    id_fee_eur: float
    brp_imbalance_cost_eur: float
    degradation_cost_eur: float
    voll_cost_eur: float
    order_book_clearing: dict[str, Any] | None
