"""Pydantic v2 schemas for Baseline-Delta & Schedule Imbalance KPI endpoints."""

from __future__ import annotations

from pydantic import BaseModel, Field, model_validator

from app.schemas._validators import STRICT_REQUEST_CONFIG, FiniteFloat

_MAX_SERIES_STEPS = 35_136  # 366 days * 96 15-min intervals


class BaselineDeltaRequest(BaseModel):
    """Compare a candidate simulation run against a baseline simulation run."""

    model_config = STRICT_REQUEST_CONFIG

    baseline_simulation_id: int = Field(
        ..., gt=0, description="Persisted baseline Simulation ID"
    )
    candidate_simulation_id: int = Field(
        ..., gt=0, description="Persisted candidate Simulation ID"
    )
    committed_schedule_kw: list[FiniteFloat] | None = Field(
        default=None,
        min_length=1,
        max_length=_MAX_SERIES_STEPS,
        description=(
            "Optional committed net grid schedule (kW). Defaults to the baseline "
            "simulation's net grid profile when omitted."
        ),
    )
    imbalance_short_price_eur_mwh: FiniteFloat = Field(
        default=120.0,
        description="BRP shortage imbalance settlement price (EUR/MWh)",
    )
    imbalance_long_price_eur_mwh: FiniteFloat = Field(
        default=40.0,
        description="BRP surplus imbalance settlement price (EUR/MWh)",
    )
    timestep_minutes: float = Field(
        default=60.0,
        gt=0.0,
        le=1440.0,
        allow_inf_nan=False,
        description="Interval duration in minutes (default 60)",
    )


class ScheduleImbalanceRequest(BaseModel):
    """Evaluate per-interval deviation and BRP imbalance settlement."""

    model_config = STRICT_REQUEST_CONFIG

    committed_schedule_kw: list[FiniteFloat] = Field(
        ...,
        min_length=1,
        max_length=_MAX_SERIES_STEPS,
        description="Committed net grid schedule (kW; positive = import, negative = export)",
    )
    actual_net_grid_kw: list[FiniteFloat] = Field(
        ...,
        min_length=1,
        max_length=_MAX_SERIES_STEPS,
        description="Actual or optimized net grid profile (kW; positive = import, negative = export)",
    )
    imbalance_short_price_eur_mwh: FiniteFloat | list[FiniteFloat] = Field(
        default=120.0,
        description="BRP shortage price (EUR/MWh) as scalar or per-step profile",
    )
    imbalance_long_price_eur_mwh: FiniteFloat | list[FiniteFloat] = Field(
        default=40.0,
        description="BRP surplus price (EUR/MWh) as scalar or per-step profile",
    )
    timestep_minutes: float = Field(
        default=60.0,
        gt=0.0,
        le=1440.0,
        allow_inf_nan=False,
        description="Interval duration in minutes (15 for EU SDAC MTU or 60 hourly)",
    )

    @model_validator(mode="after")
    def _validate_lengths(self) -> ScheduleImbalanceRequest:
        n = len(self.committed_schedule_kw)
        if len(self.actual_net_grid_kw) != n:
            raise ValueError(
                f"actual_net_grid_kw length ({len(self.actual_net_grid_kw)}) "
                f"must match committed_schedule_kw length ({n})"
            )
        if (
            isinstance(self.imbalance_short_price_eur_mwh, list)
            and len(self.imbalance_short_price_eur_mwh) != n
        ):
            raise ValueError(
                f"imbalance_short_price_eur_mwh length "
                f"({len(self.imbalance_short_price_eur_mwh)}) must match horizon ({n})"
            )
        if (
            isinstance(self.imbalance_long_price_eur_mwh, list)
            and len(self.imbalance_long_price_eur_mwh) != n
        ):
            raise ValueError(
                f"imbalance_long_price_eur_mwh length "
                f"({len(self.imbalance_long_price_eur_mwh)}) must match horizon ({n})"
            )
        return self


class MetricDelta(BaseModel):
    """Absolute and relative delta for a single KPI metric."""

    baseline: float
    candidate: float
    delta_abs: float
    delta_pct: float | None = None


class ScheduleImbalanceInterval(BaseModel):
    """Per-interval committed vs actual deviation record for charting."""

    step: int
    committed_kw: float
    actual_kw: float
    deviation_kw: float
    imbalance_kwh: float
    settlement_eur: float


class ScheduleImbalanceResponse(BaseModel):
    """Schedule deviation & BRP imbalance settlement summary and series."""

    horizon_steps: int
    timestep_minutes: float
    dt_hours: float
    deviation_kw: list[float]
    positive_imbalance_kwh: float
    negative_imbalance_kwh: float
    total_imbalance_volume_kwh: float
    net_imbalance_kwh: float
    imbalance_cost_eur: float
    imbalance_revenue_eur: float
    net_imbalance_settlement_eur: float
    schedule_adherence_pct: float
    intervals_within_tolerance_pct: float
    max_abs_deviation_kw: float
    intervals: list[ScheduleImbalanceInterval]


class BaselineDeltaResponse(BaseModel):
    """Full baseline-delta KPI comparison and optional schedule imbalance result."""

    baseline_simulation_id: int
    candidate_simulation_id: int
    baseline_algorithm: str | None = None
    candidate_algorithm: str | None = None
    metrics: dict[str, MetricDelta]
    summary: dict[str, float | None]
    imbalance: ScheduleImbalanceResponse | None = None
