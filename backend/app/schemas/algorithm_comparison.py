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


class AlgorithmComparisonResponse(BaseModel):
    """Response schema for generic algorithm comparison endpoint."""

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
