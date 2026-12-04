"""Pydantic v2 schemas for the optimization problem and solution.

Phase C.2 — Problem/Solution schema definitions.
All models are immutable (frozen) to prevent accidental mutation.
"""

from typing import Any, Literal

from pydantic import BaseModel, Field

# Asset type literals that map to the ORM AssetType enum values
AssetTypeStr = Literal[
    "SOLAR_PV",
    "BATTERY",
    "HEAT_PUMP",
    "EV_CHARGER",
    "CHP",
    "BOILER",
    "SOLAR_THERMAL",
]

OptimizationStatusStr = Literal[
    "optimal", "feasible", "infeasible", "error", "fallback"
]

AlgorithmNameStr = Literal["rule_based", "milp", "mpc"]
AlgorithmSelectStr = Literal["rule_based", "milp", "mpc", "all", "auto"]


class AssetSpec(BaseModel):
    """Specification for a single controllable asset."""

    model_config = {"frozen": True}

    asset_id: int
    asset_type: AssetTypeStr
    capacity_kw: float = Field(gt=0.0)
    # Battery-specific parameters
    capacity_kwh: float | None = None
    soc_min: float = Field(default=0.1, ge=0.0, le=1.0)
    soc_max: float = Field(default=0.9, ge=0.0, le=1.0)
    charge_efficiency: float = Field(default=0.95, gt=0.0, le=1.0)
    discharge_efficiency: float = Field(default=0.95, gt=0.0, le=1.0)


class TariffSchedule(BaseModel):
    """Electricity tariff schedule (hourly or 15-minute EU SDAC MTU)."""

    model_config = {"frozen": True}

    import_prices: list[float] = Field(
        description="Import prices in EUR/kWh (hourly: 24/8760, or 15-min MTU: 96/35040)"
    )
    export_prices: list[float] = Field(
        description="Export prices in EUR/kWh (hourly: 24/8760, or 15-min MTU: 96/35040)"
    )
    step_minutes: Literal[15, 60] = Field(
        default=60,
        description="Market Time Unit resolution in minutes (15 for EU SDAC MTU or 60 hourly)",
    )


class ProblemInputs(BaseModel):
    """Complete problem specification for the optimization engine."""

    model_config = {"frozen": True}

    environment_id: int
    horizon_hours: int = Field(default=24, ge=1, le=8760)
    step_minutes: Literal[15, 60] = Field(
        default=60,
        description="Dispatch timestep cadence in minutes (15 for EU SDAC MTU or 60 hourly)",
    )
    pv_forecast_p50: list[float] = Field(
        description="PV generation forecast P50 in kWh per timestep"
    )
    demand_forecast: list[float] = Field(
        description="Total demand forecast in kWh per timestep"
    )
    assets: list[AssetSpec]
    tariffs: TariffSchedule
    grid_limit_kw: float = Field(default=100.0, gt=0.0)

    @property
    def horizon_steps(self) -> int:
        """Number of discrete dispatch steps across ``horizon_hours``."""
        return self.horizon_hours * (60 // self.step_minutes)


class HourlyDispatch(BaseModel):
    """Optimal dispatch for a single hour."""

    model_config = {"frozen": True}

    hour: int = Field(ge=0)
    pv_kw: float = Field(ge=0.0)
    battery_charge_kw: float = Field(ge=0.0)
    battery_discharge_kw: float = Field(ge=0.0)
    grid_import_kw: float = Field(ge=0.0)
    grid_export_kw: float = Field(ge=0.0)
    battery_soc: float = Field(ge=0.0)


class KPIs(BaseModel):
    """Key performance indicators derived from the dispatch solution."""

    model_config = {"frozen": True}

    total_cost_eur: float
    grid_import_kwh: float = Field(ge=0.0)
    grid_export_kwh: float = Field(ge=0.0)
    self_consumption_pct: float = Field(ge=0.0, le=100.0)
    self_sufficiency_pct: float = Field(ge=0.0, le=100.0)
    peak_import_kw: float = Field(ge=0.0)


class Solution(BaseModel):
    """Complete optimization solution with dispatch schedule and KPIs."""

    model_config = {"frozen": True}

    algorithm: str
    status: OptimizationStatusStr
    dispatch: list[HourlyDispatch]
    kpis: KPIs
    solve_time_s: float = Field(ge=0.0)
    metadata: dict[str, Any] = Field(default_factory=dict)
    confidence_intervals: dict[str, Any] | None = Field(
        default=None,
        description="Optional confidence intervals for stochastic algorithms (SAC/PPO)",
    )
