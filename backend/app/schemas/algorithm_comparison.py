"""Pydantic schemas for algorithm comparison API.

Phase 3: Multi-algorithm comparison with parallel execution.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from app.schemas._validators import (
    STRICT_REQUEST_CONFIG,
    FiniteFloat,
    NonBlankStr,
    NonNegativeFiniteFloat,
)


class AlgorithmComparisonRequest(BaseModel):
    """Request schema for generic algorithm comparison endpoint."""

    model_config = STRICT_REQUEST_CONFIG

    algorithm_names: list[NonBlankStr] = Field(
        ...,
        min_length=2,
        max_length=10,
        description="List of algorithm names to compare (2-10 algorithms)",
    )
    environment_id: int = Field(..., gt=0, description="Environment ID")
    horizon_hours: int = Field(
        default=24, ge=1, le=8760, description="Optimization horizon in hours"
    )
    pv_forecast_p50: list[NonNegativeFiniteFloat] = Field(
        ...,
        min_length=1,
        description="PV generation forecast (kW) for each hour",
    )
    demand_forecast: list[FiniteFloat] = Field(
        ...,
        min_length=1,
        description="Demand forecast (kW) for each hour",
    )
    timeout_seconds: float = Field(
        default=300.0,
        ge=1.0,
        le=600.0,
        description="Max runtime per algorithm (default 5 minutes)",
    )
    grid_limit_kw: NonNegativeFiniteFloat = Field(
        default=100.0,
        description="Scalar grid connection limit in kW",
    )
    grid_import_limit_profile_kw: list[NonNegativeFiniteFloat] | None = Field(
        default=None,
        description="Optional per-step grid import cap in kW",
    )
    grid_export_limit_profile_kw: list[NonNegativeFiniteFloat] | None = Field(
        default=None,
        description="Optional per-step grid export cap in kW (0.0 for zero-export)",
    )
    zero_export_hours: list[int] | None = Field(
        default=None,
        description="Optional hours-of-day [0..23] or step indices forced to 0.0 kW export",
    )
    import_prices: list[FiniteFloat] | None = Field(
        default=None,
        description="Optional hourly import prices (EUR/kWh)",
    )
    export_prices: list[FiniteFloat] | None = Field(
        default=None,
        description="Optional hourly export prices (EUR/kWh)",
    )
    battery_capacity_kw: NonNegativeFiniteFloat | None = Field(
        default=None,
        description="Optional test battery inverter power (kW)",
    )
    battery_capacity_kwh: NonNegativeFiniteFloat | None = Field(
        default=None,
        description="Optional test battery energy capacity (kWh)",
    )


class SimulationComparisonRequest(BaseModel):
    """Request schema for simulation-level algorithm comparison.

    Uses an existing completed simulation to reconstruct ProblemInputs
    and run additional algorithms for comparison.
    """

    model_config = STRICT_REQUEST_CONFIG

    algorithms: list[NonBlankStr] = Field(
        ...,
        min_length=2,
        max_length=10,
        description="List of algorithm names to compare (2-10 algorithms)",
    )
    timeout_seconds: float = Field(
        default=300.0,
        ge=1.0,
        le=600.0,
        description="Max runtime per algorithm in seconds",
    )
    grid_limit_kw: NonNegativeFiniteFloat | None = Field(
        default=None,
        description="Optional scalar grid connection limit override (kW)",
    )
    grid_import_limit_profile_kw: list[NonNegativeFiniteFloat] | None = Field(
        default=None,
        description="Optional per-step grid import cap override (kW)",
    )
    grid_export_limit_profile_kw: list[NonNegativeFiniteFloat] | None = Field(
        default=None,
        description="Optional per-step grid export cap override (kW)",
    )
    zero_export_hours: list[int] | None = Field(
        default=None,
        description="Optional hours-of-day [0..23] or step indices forced to 0.0 kW export",
    )


class AlgorithmResultSummary(BaseModel):
    """Summary of a single algorithm's results."""

    name: str = Field(..., description="Algorithm name")
    status: str = Field(
        ..., description="Optimization status (optimal, feasible, error)"
    )
    solve_time_s: float | None = Field(None, description="Solve time in seconds")
    cost_eur: float | None = Field(None, description="Total cost in EUR")
    grid_import_kwh: float | None = Field(None, description="Grid import in kWh")
    grid_export_kwh: float | None = Field(None, description="Grid export in kWh")
    self_consumption_pct: float | None = Field(
        None, description="Self-consumption percentage"
    )
    self_sufficiency_pct: float | None = Field(
        None, description="Self-sufficiency percentage"
    )
    peak_import_kw: float | None = Field(None, description="Peak import power in kW")
    grid_limit_breach_steps: int | None = Field(
        None, description="Number of steps breaching import or export limits"
    )
    max_import_utilization_pct: float | None = Field(
        None, description="Peak grid import utilization (% of effective limit)"
    )
    zero_export_window_steps: int | None = Field(
        None, description="Number of steps configured with zero-export cap (0.0 kW)"
    )
    curtailed_during_zero_export_kwh: float | None = Field(
        None, description="Curtailed PV energy (kWh) during zero-export windows"
    )
    violations: int | None = Field(None, description="Number of constraint violations")
    rank: int | None = Field(None, description="Rank by cost (1 = best)")
    error: str | None = Field(None, description="Error message if algorithm failed")
    metadata: dict[str, Any] = Field(
        default_factory=dict, description="Algorithm-specific metadata"
    )


class ProblemSummary(BaseModel):
    """Summary of the optimization problem."""

    horizon_hours: int = Field(..., description="Optimization horizon")
    num_assets: int = Field(..., description="Number of assets")
    grid_limit_kw: float = Field(..., description="Grid connection limit in kW")


class AlgorithmComparisonRunResponse(BaseModel):
    """Response schema for direct algorithm comparison run endpoint."""

    algorithms: list[AlgorithmResultSummary] = Field(
        ..., description="Results for each algorithm, ranked by cost"
    )
    problem_summary: ProblemSummary = Field(..., description="Problem characteristics")


class SimulationComparisonResponse(BaseModel):
    """Response schema for simulation-level algorithm comparison."""

    simulation_id: int = Field(..., description="Base simulation ID")
    algorithms: list[AlgorithmResultSummary] = Field(
        ..., description="Results for each algorithm, ranked by cost"
    )
    problem_summary: ProblemSummary = Field(..., description="Problem characteristics")
