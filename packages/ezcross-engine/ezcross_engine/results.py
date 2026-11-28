"""Optimisation result types."""

from __future__ import annotations

from enum import StrEnum
from typing import Any

import xarray as xr
from pydantic import BaseModel, ConfigDict, Field


class OptimisationStatus(StrEnum):
    OPTIMAL = "optimal"
    FEASIBLE = "feasible"
    INFEASIBLE = "infeasible"
    ERROR = "error"
    FALLBACK = "fallback"  # returned when MILP fails and rule-based is used instead


class HourlyDispatch(BaseModel):
    """Dispatch decision for a single hour.

    Signs follow grid-import convention:
    * ``grid_import_kw > 0`` — power drawn from grid.
    * ``grid_export_kw > 0`` — power fed into grid.
    * ``battery_charge_kw > 0`` — BESS is charging.
    * ``battery_discharge_kw > 0`` — BESS is discharging.
    """

    model_config = ConfigDict(frozen=True)

    hour: int = Field(ge=0, description="0-based hour index within the horizon.")
    pv_kw: float = Field(ge=0.0, description="PV generation dispatched (kW).")
    battery_charge_kw: float = Field(ge=0.0, description="BESS charging power (kW).")
    battery_discharge_kw: float = Field(ge=0.0, description="BESS discharging power (kW).")
    grid_import_kw: float = Field(ge=0.0, description="Power imported from grid (kW).")
    grid_export_kw: float = Field(ge=0.0, description="Power exported to grid (kW).")
    battery_soc: float = Field(
        ge=0.0, description="BESS state of charge at end of hour (kWh)."
    )
    demand_kw: float = Field(ge=0.0, description="Building demand served (kW).")
    # Per-building breakdown (optional; populated by multi-building algorithms)
    building_name: str = Field(default="", description="Building identifier if multi-building.")

    @property
    def net_import_kw(self) -> float:
        return self.grid_import_kw - self.grid_export_kw

    @property
    def pv_curtailed_kw(self) -> float:
        """Estimate of curtailed PV (pv_kw not fully used)."""
        pv_used = (
            self.demand_kw
            + self.battery_charge_kw
            - self.battery_discharge_kw
            - self.grid_export_kw
        )
        return max(0.0, self.pv_kw - pv_used)


class KPIs(BaseModel):
    """Key Performance Indicators for an optimisation run.

    All monetary values in EUR, all energy values in kWh.
    """

    model_config = ConfigDict(frozen=True)

    # Economic
    total_cost_eur: float = Field(description="Net energy cost over the horizon (EUR).")
    peak_import_kw: float = Field(description="Maximum grid import in any single hour (kW).")

    # Energy flows
    grid_import_kwh: float = Field(description="Total energy imported from grid (kWh).")
    grid_export_kwh: float = Field(description="Total energy exported to grid (kWh).")
    pv_generation_kwh: float = Field(description="Total PV generation (kWh).")
    pv_curtailed_kwh: float = Field(default=0.0, description="PV generation curtailed (kWh).")

    # Self-sufficiency
    self_consumption_pct: float = Field(
        ge=0.0, le=100.0,
        description="Fraction of PV generation consumed on-site (%).",
    )
    self_sufficiency_pct: float = Field(
        ge=0.0, le=100.0,
        description="Fraction of demand met by on-site generation (%).",
    )

    # Storage
    bess_cycles: float = Field(
        default=0.0, description="Equivalent full BESS cycles over the horizon."
    )
    bess_utilisation_pct: float = Field(
        default=0.0, ge=0.0, le=100.0,
        description="BESS energy throughput as % of total capacity.",
    )

    # Environmental
    co2_kg: float = Field(
        default=0.0, description="Grid import CO₂ emissions over the horizon (kg)."
    )
    co2_reduction_kg: float = Field(
        default=0.0,
        description="CO₂ avoided vs. no-optimisation baseline (kg).",
    )

    # Demand response
    peak_reduction_pct: float = Field(
        default=0.0,
        description="Peak demand reduction vs. no-storage baseline (%).",
    )


class AlgorithmMetadata(BaseModel):
    """Descriptive metadata returned by each algorithm's ``metadata()`` method."""

    model_config = ConfigDict(frozen=True)

    name: str
    version: str = "0.1.0"
    solver: str = Field(default="", description="Underlying solver (e.g. 'scipy.linprog', 'gurobi').")
    description: str = ""
    supports_multi_building: bool = False
    supports_rl_step: bool = False
    requires_extras: tuple[str, ...] = Field(
        default_factory=tuple,
        description="pip extras required by this algorithm (e.g. ('milp',)).",
    )
    extra_info: dict[str, Any] = Field(default_factory=dict)


class Solution(BaseModel):
    """Canonical engine result with xarray sequences and scalar KPIs."""

    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    status: OptimisationStatus
    sequences: xr.Dataset
    scalars: dict[str, float]
    metadata: AlgorithmMetadata

    @property
    def horizon_hours(self) -> int:
        return int(self.sequences.sizes.get("time", 0))

    @property
    def is_feasible(self) -> bool:
        return self.status in (OptimisationStatus.OPTIMAL, OptimisationStatus.FEASIBLE)

    @property
    def algorithm(self) -> str:
        return self.metadata.name

    @property
    def solve_time_s(self) -> float:
        return float(self.metadata.extra_info.get("solve_time_s", 0.0))

    @property
    def kpis(self) -> KPIs:
        return KPIs(**self.scalars)

    @property
    def dispatch(self) -> tuple[HourlyDispatch, ...]:
        if "grid_import_kw" not in self.sequences:
            return tuple()
        hours: list[HourlyDispatch] = []
        grid_import = self.sequences["grid_import_kw"].values
        grid_export = self.sequences["grid_export_kw"].values
        pv_kw = self.sequences["pv_kw"].values if "pv_kw" in self.sequences else None
        demand_kw = self.sequences["demand_kw"].values if "demand_kw" in self.sequences else None
        charge_kw = (
            self.sequences["battery_charge_kw"].values
            if "battery_charge_kw" in self.sequences
            else None
        )
        discharge_kw = (
            self.sequences["battery_discharge_kw"].values
            if "battery_discharge_kw" in self.sequences
            else None
        )
        soc = self.sequences["soc_kwh"].values if "soc_kwh" in self.sequences else None
        for hour in range(self.horizon_hours):
            hours.append(
                HourlyDispatch(
                    hour=hour,
                    pv_kw=float(pv_kw[hour]) if pv_kw is not None else 0.0,
                    battery_charge_kw=float(charge_kw[hour]) if charge_kw is not None else 0.0,
                    battery_discharge_kw=float(discharge_kw[hour]) if discharge_kw is not None else 0.0,
                    grid_import_kw=float(grid_import[hour]),
                    grid_export_kw=float(grid_export[hour]),
                    battery_soc=float(soc[hour]) if soc is not None else 0.0,
                    demand_kw=float(demand_kw[hour]) if demand_kw is not None else 0.0,
                )
            )
        return tuple(hours)
