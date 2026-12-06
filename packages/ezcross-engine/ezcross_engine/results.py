"""Optimisation result types."""

from __future__ import annotations

import math
from enum import StrEnum
from typing import Annotated, Any

import xarray as xr
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator


def _reject_bool(value: object) -> object:
    if isinstance(value, bool) or type(value).__name__ in ("bool", "bool_"):
        raise ValueError("Boolean value is not allowed for a numeric field")
    return value


FiniteFloat = Annotated[
    float, BeforeValidator(_reject_bool), Field(allow_inf_nan=False)
]
NonNegativeFloat = Annotated[
    float, BeforeValidator(_reject_bool), Field(ge=0.0, allow_inf_nan=False)
]
PercentFloat = Annotated[
    float, BeforeValidator(_reject_bool), Field(ge=0.0, le=100.0, allow_inf_nan=False)
]
NonNegativeInt = Annotated[int, BeforeValidator(_reject_bool), Field(ge=0)]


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

    hour: NonNegativeInt = Field(description="0-based hour index within the horizon.")
    pv_kw: NonNegativeFloat = Field(description="PV generation dispatched (kW).")
    battery_charge_kw: NonNegativeFloat = Field(description="BESS charging power (kW).")
    battery_discharge_kw: NonNegativeFloat = Field(
        description="BESS discharging power (kW)."
    )
    grid_import_kw: NonNegativeFloat = Field(
        description="Power imported from grid (kW)."
    )
    grid_export_kw: NonNegativeFloat = Field(description="Power exported to grid (kW).")
    battery_soc: NonNegativeFloat = Field(
        description="BESS state of charge at end of hour (kWh)."
    )
    demand_kw: NonNegativeFloat = Field(description="Building demand served (kW).")
    # Per-building breakdown (optional; populated by multi-building algorithms)
    building_name: str = Field(
        default="", description="Building identifier if multi-building."
    )

    @property
    def net_import_kw(self) -> float:
        return self.grid_import_kw - self.grid_export_kw

    @property
    def pv_curtailed_kw(self) -> float:
        """Estimate of curtailed PV (pv_kw not consumed, stored, or exported)."""
        pv_used = math.fsum(
            (
                self.demand_kw,
                self.battery_charge_kw,
                self.grid_export_kw,
                -self.battery_discharge_kw,
                -self.grid_import_kw,
            )
        )
        return max(0.0, self.pv_kw - pv_used)


class KPIs(BaseModel):
    """Key Performance Indicators for an optimisation run.

    All monetary values in EUR, all energy values in kWh.
    """

    model_config = ConfigDict(frozen=True)

    # Economic
    total_cost_eur: FiniteFloat = Field(
        description="Net energy cost over the horizon (EUR)."
    )
    peak_import_kw: NonNegativeFloat = Field(
        description="Maximum grid import in any single hour (kW)."
    )

    # Energy flows
    grid_import_kwh: NonNegativeFloat = Field(
        description="Total energy imported from grid (kWh)."
    )
    grid_export_kwh: NonNegativeFloat = Field(
        description="Total energy exported to grid (kWh)."
    )
    pv_generation_kwh: NonNegativeFloat = Field(
        description="Total PV generation (kWh)."
    )
    pv_curtailed_kwh: NonNegativeFloat = Field(
        default=0.0, description="PV generation curtailed (kWh)."
    )

    # Self-sufficiency
    self_consumption_pct: PercentFloat = Field(
        description="Fraction of PV generation consumed on-site (%).",
    )
    self_sufficiency_pct: PercentFloat = Field(
        description="Fraction of demand met by on-site generation (%).",
    )

    # Storage
    bess_cycles: NonNegativeFloat = Field(
        default=0.0, description="Equivalent full BESS cycles over the horizon."
    )
    bess_utilisation_pct: PercentFloat = Field(
        default=0.0,
        description="BESS energy throughput as % of total capacity.",
    )

    # Environmental
    co2_kg: NonNegativeFloat = Field(
        default=0.0, description="Grid import CO₂ emissions over the horizon (kg)."
    )
    co2_reduction_kg: FiniteFloat = Field(
        default=0.0,
        description="CO₂ avoided vs. no-optimisation baseline (kg).",
    )

    # Demand response
    peak_reduction_pct: FiniteFloat = Field(
        default=0.0,
        description="Peak demand reduction vs. no-storage baseline (%).",
    )


class AlgorithmMetadata(BaseModel):
    """Descriptive metadata returned by each algorithm's ``metadata()`` method."""

    model_config = ConfigDict(frozen=True)

    name: str
    version: str = "0.1.0"
    solver: str = Field(
        default="", description="Underlying solver (e.g. 'scipy.linprog', 'gurobi')."
    )
    description: str = ""
    supports_multi_building: bool = False
    supports_rl_step: bool = False
    requires_extras: tuple[str, ...] = Field(
        default_factory=tuple,
        description="pip extras required by this algorithm (e.g. ('milp',)).",
    )
    extra_info: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_name(self) -> AlgorithmMetadata:
        if not self.name.strip():
            raise ValueError("AlgorithmMetadata name must be a non-empty string")
        return self


class Solution(BaseModel):
    """Canonical engine result with xarray sequences and scalar KPIs."""

    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    status: OptimisationStatus
    sequences: xr.Dataset
    scalars: dict[str, FiniteFloat]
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
        raw = self.metadata.extra_info.get("solve_time_s", 0.0)
        if raw is None:
            return 0.0
        if isinstance(raw, bool) or type(raw).__name__ in ("bool", "bool_"):
            raise ValueError(
                "solve_time_s must be a non-negative finite float, not bool"
            )
        if not isinstance(raw, (int, float)):
            raise ValueError(
                "solve_time_s must be a non-negative finite float, "
                f"got {type(raw).__name__}"
            )
        value = float(raw)
        if not math.isfinite(value) or value < 0.0:
            raise ValueError(f"solve_time_s must be finite and >= 0, got {raw!r}")
        return value

    @property
    def kpis(self) -> KPIs:
        return KPIs(**self.scalars)

    def _extract_1d_sequence(self, name: str, horizon: int) -> tuple[float, ...] | None:
        if name not in self.sequences:
            return None
        arr = self.sequences[name].values
        if arr.ndim != 1 or len(arr) != horizon:
            raise ValueError(
                f"Sequence {name!r} has shape {arr.shape}, expected 1D length {horizon}"
            )
        return tuple(float(v) for v in arr)

    @property
    def dispatch(self) -> tuple[HourlyDispatch, ...]:
        horizon = self.horizon_hours
        if horizon == 0:
            return tuple()

        grid_import = self._extract_1d_sequence("grid_import_kw", horizon)
        if grid_import is None:
            return tuple()
        grid_export = self._extract_1d_sequence("grid_export_kw", horizon)
        pv_kw = self._extract_1d_sequence("pv_kw", horizon)
        demand_kw = self._extract_1d_sequence("demand_kw", horizon)
        charge_kw = self._extract_1d_sequence("battery_charge_kw", horizon)
        discharge_kw = self._extract_1d_sequence("battery_discharge_kw", horizon)
        soc = self._extract_1d_sequence("soc_kwh", horizon)

        hours: list[HourlyDispatch] = []
        for hour in range(horizon):
            hours.append(
                HourlyDispatch(
                    hour=hour,
                    pv_kw=pv_kw[hour] if pv_kw is not None else 0.0,
                    battery_charge_kw=(
                        charge_kw[hour] if charge_kw is not None else 0.0
                    ),
                    battery_discharge_kw=(
                        discharge_kw[hour] if discharge_kw is not None else 0.0
                    ),
                    grid_import_kw=grid_import[hour],
                    grid_export_kw=(
                        grid_export[hour] if grid_export is not None else 0.0
                    ),
                    battery_soc=soc[hour] if soc is not None else 0.0,
                    demand_kw=demand_kw[hour] if demand_kw is not None else 0.0,
                )
            )
        return tuple(hours)
