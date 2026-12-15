"""Pydantic v2 schemas for the optimization problem and solution.

Phase C.2 — Problem/Solution schema definitions.
All models are immutable (frozen) to prevent accidental mutation.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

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

_SOC_BOUND_TOL = 1e-5


def normalize_zero(value: float) -> float:
    """Normalize negative zero (-0.0) to canonical 0.0."""
    return 0.0 if value == 0.0 else value


def _is_bool_like(value: Any) -> bool:
    """Return True for Python bool and NumPy bool/bool_ values."""
    return isinstance(value, bool) or type(value).__name__ in ("bool", "bool_")


def _validate_non_bool_int(value: Any) -> Any:
    """Reject booleans before Pydantic integer validation."""
    if _is_bool_like(value):
        raise ValueError("Boolean values are not valid integer inputs")
    return value


def _validate_finite_float(value: Any) -> Any:
    """Reject booleans and non-finite floats; normalize -0.0."""
    if _is_bool_like(value):
        raise ValueError("Boolean values are not valid numeric inputs")
    if isinstance(value, (int, float)):
        fval = float(value)
        if not math.isfinite(fval):
            raise ValueError("Numeric values must be finite (no NaN or Inf)")
        return normalize_zero(fval)
    return value


def _validate_optional_finite_float(value: Any) -> Any:
    """Validate an optional finite non-boolean float."""
    if value is None:
        return None
    return _validate_finite_float(value)


def _validate_float_sequence(
    values: Any,
    *,
    field_name: str,
    non_negative: bool = False,
) -> Any:
    """Validate a sequence of finite, non-boolean floats and return a fresh copy."""
    if not isinstance(values, (list, tuple)):
        return values
    cleaned: list[float] = []
    for idx, item in enumerate(values):
        if _is_bool_like(item):
            raise ValueError(f"{field_name}[{idx}] must not be a boolean")
        if isinstance(item, (int, float)):
            fval = float(item)
        else:
            try:
                fval = float(item)
            except (TypeError, ValueError) as exc:
                raise ValueError(
                    f"{field_name}[{idx}] must be a finite number"
                ) from exc
        if not math.isfinite(fval):
            raise ValueError(f"{field_name}[{idx}] must be finite (no NaN or Inf)")
        if non_negative and fval < 0.0:
            raise ValueError(f"{field_name}[{idx}] must be >= 0.0, got {fval}")
        cleaned.append(normalize_zero(fval))
    return cleaned


def _validate_optional_float_sequence(
    values: Any,
    *,
    field_name: str,
    non_negative: bool = False,
) -> Any:
    """Validate an optional sequence of finite, non-boolean floats."""
    if values is None:
        return None
    return _validate_float_sequence(
        values, field_name=field_name, non_negative=non_negative
    )


def _validate_optional_int_sequence(values: Any, *, field_name: str) -> Any:
    """Validate an optional sequence of non-negative, non-boolean integers."""
    if values is None:
        return None
    if not isinstance(values, (list, tuple)):
        return values
    cleaned: list[int] = []
    for idx, item in enumerate(values):
        if _is_bool_like(item) or not isinstance(item, int):
            raise ValueError(f"{field_name}[{idx}] must be a non-negative integer")
        if item < 0:
            raise ValueError(f"{field_name}[{idx}] must be >= 0, got {item}")
        cleaned.append(item)
    return cleaned


class AssetSpec(BaseModel):
    """Specification for a single controllable asset."""

    model_config = ConfigDict(frozen=True, allow_inf_nan=False)

    asset_id: int
    asset_type: AssetTypeStr
    capacity_kw: float = Field(gt=0.0, allow_inf_nan=False)
    # Battery-specific parameters
    capacity_kwh: float | None = Field(default=None, ge=0.0, allow_inf_nan=False)
    soc_min: float = Field(default=0.1, ge=0.0, le=1.0, allow_inf_nan=False)
    soc_max: float = Field(default=0.9, ge=0.0, le=1.0, allow_inf_nan=False)
    charge_efficiency: float = Field(default=0.95, gt=0.0, le=1.0, allow_inf_nan=False)
    discharge_efficiency: float = Field(
        default=0.95, gt=0.0, le=1.0, allow_inf_nan=False
    )

    @field_validator("asset_id", mode="before")
    @classmethod
    def _check_asset_id(cls, v: Any) -> Any:
        return _validate_non_bool_int(v)

    @field_validator(
        "capacity_kw",
        "soc_min",
        "soc_max",
        "charge_efficiency",
        "discharge_efficiency",
        mode="before",
    )
    @classmethod
    def _check_required_floats(cls, v: Any) -> Any:
        return _validate_finite_float(v)

    @field_validator("capacity_kwh", mode="before")
    @classmethod
    def _check_capacity_kwh(cls, v: Any) -> Any:
        return _validate_optional_finite_float(v)

    @model_validator(mode="after")
    def _check_soc_order(self) -> AssetSpec:
        if self.soc_min > self.soc_max:
            raise ValueError(
                f"soc_min ({self.soc_min}) must be <= soc_max ({self.soc_max})"
            )
        return self


class TariffSchedule(BaseModel):
    """Electricity tariff schedule (hourly or 15-minute EU SDAC MTU)."""

    model_config = ConfigDict(frozen=True, allow_inf_nan=False)

    import_prices: list[float] = Field(
        default_factory=list,
        description="Import prices in EUR/kWh (hourly: 24/8760, or 15-min MTU: 96/35040)",
    )
    export_prices: list[float] = Field(
        default_factory=list,
        description="Export prices in EUR/kWh (hourly: 24/8760, or 15-min MTU: 96/35040)",
    )
    step_minutes: Literal[15, 60] = Field(
        default=60,
        description="Market Time Unit resolution in minutes (15 for EU SDAC MTU or 60 hourly)",
    )
    demand_charge_eur_per_kw: float = Field(
        default=0.0,
        ge=0.0,
        allow_inf_nan=False,
        description="Optional peak-import demand charge in EUR/kW applied to max(grid_import_kw)",
    )

    @field_validator("step_minutes", mode="before")
    @classmethod
    def _check_step_minutes(cls, v: Any) -> Any:
        return _validate_non_bool_int(v)

    @field_validator("demand_charge_eur_per_kw", mode="before")
    @classmethod
    def _check_demand_charge(cls, v: Any) -> Any:
        return _validate_finite_float(v)

    @field_validator("import_prices", mode="before")
    @classmethod
    def _check_import_prices(cls, v: Any) -> Any:
        return _validate_float_sequence(
            v, field_name="import_prices", non_negative=False
        )

    @field_validator("export_prices", mode="before")
    @classmethod
    def _check_export_prices(cls, v: Any) -> Any:
        return _validate_float_sequence(
            v, field_name="export_prices", non_negative=False
        )

    @model_validator(mode="after")
    def _check_price_lengths(self) -> TariffSchedule:
        if len(self.import_prices) != len(self.export_prices):
            raise ValueError(
                f"import_prices length ({len(self.import_prices)}) must equal "
                f"export_prices length ({len(self.export_prices)})"
            )
        return self


class ProblemInputs(BaseModel):
    """Complete problem specification for the optimization engine."""

    model_config = ConfigDict(frozen=True, allow_inf_nan=False)

    environment_id: int
    horizon_hours: int = Field(default=24, ge=1, le=8760)
    step_minutes: Literal[15, 60] = Field(
        default=60,
        description="Dispatch timestep cadence in minutes (15 for EU SDAC MTU or 60 hourly)",
    )
    pv_forecast_p50: list[float] = Field(
        default_factory=list,
        description="PV generation forecast P50 in kWh per timestep",
    )
    demand_forecast: list[float] = Field(
        default_factory=list,
        description="Total demand forecast in kWh per timestep",
    )
    assets: list[AssetSpec] = Field(default_factory=list)
    tariffs: TariffSchedule = Field(default_factory=TariffSchedule)
    grid_limit_kw: float = Field(default=100.0, ge=0.0, allow_inf_nan=False)
    grid_import_limit_profile_kw: list[float] | None = Field(
        default=None,
        description="Optional per-step grid import cap in kW (defaults to grid_limit_kw)",
    )
    grid_export_limit_profile_kw: list[float] | None = Field(
        default=None,
        description=(
            "Optional per-step grid export cap in kW (0.0 enforces a zero-export "
            "window; defaults to grid_limit_kw)"
        ),
    )
    zero_export_hours: list[int] | None = Field(
        default=None,
        description=(
            "Optional hours-of-day [0..23] or step indices forced to 0.0 kW export"
        ),
    )

    @field_validator("environment_id", "horizon_hours", "step_minutes", mode="before")
    @classmethod
    def _check_ints(cls, v: Any) -> Any:
        return _validate_non_bool_int(v)

    @field_validator("grid_limit_kw", mode="before")
    @classmethod
    def _check_grid_limit(cls, v: Any) -> Any:
        return _validate_finite_float(v)

    @field_validator("grid_import_limit_profile_kw", mode="before")
    @classmethod
    def _check_grid_import_limit_profile(cls, v: Any) -> Any:
        return _validate_optional_float_sequence(
            v, field_name="grid_import_limit_profile_kw", non_negative=True
        )

    @field_validator("grid_export_limit_profile_kw", mode="before")
    @classmethod
    def _check_grid_export_limit_profile(cls, v: Any) -> Any:
        return _validate_optional_float_sequence(
            v, field_name="grid_export_limit_profile_kw", non_negative=True
        )

    @field_validator("zero_export_hours", mode="before")
    @classmethod
    def _check_zero_export_hours(cls, v: Any) -> Any:
        return _validate_optional_int_sequence(v, field_name="zero_export_hours")

    @field_validator("pv_forecast_p50", mode="before")
    @classmethod
    def _check_pv_forecast(cls, v: Any) -> Any:
        return _validate_float_sequence(
            v, field_name="pv_forecast_p50", non_negative=True
        )

    @field_validator("demand_forecast", mode="before")
    @classmethod
    def _check_demand_forecast(cls, v: Any) -> Any:
        return _validate_float_sequence(
            v, field_name="demand_forecast", non_negative=False
        )

    @field_validator("assets", mode="after")
    @classmethod
    def _copy_assets(cls, v: list[AssetSpec]) -> list[AssetSpec]:
        return list(v)

    @model_validator(mode="after")
    def _check_horizon_consistency(self) -> ProblemInputs:
        if self.tariffs.step_minutes != self.step_minutes:
            raise ValueError(
                f"tariffs.step_minutes ({self.tariffs.step_minutes}) must match "
                f"step_minutes ({self.step_minutes})"
            )
        expected = self.horizon_steps
        if len(self.pv_forecast_p50) not in (0, expected):
            raise ValueError(
                f"pv_forecast_p50 length ({len(self.pv_forecast_p50)}) must equal "
                f"horizon_steps ({expected})"
            )
        if len(self.demand_forecast) not in (0, expected):
            raise ValueError(
                f"demand_forecast length ({len(self.demand_forecast)}) must equal "
                f"horizon_steps ({expected})"
            )
        if len(self.tariffs.import_prices) not in (0, expected):
            raise ValueError(
                f"tariffs length ({len(self.tariffs.import_prices)}) must equal "
                f"horizon_steps ({expected})"
            )
        if (
            self.grid_import_limit_profile_kw is not None
            and len(self.grid_import_limit_profile_kw) != expected
        ):
            raise ValueError(
                f"grid_import_limit_profile_kw length "
                f"({len(self.grid_import_limit_profile_kw)}) must equal "
                f"horizon_steps ({expected})"
            )
        if (
            self.grid_export_limit_profile_kw is not None
            and len(self.grid_export_limit_profile_kw) != expected
        ):
            raise ValueError(
                f"grid_export_limit_profile_kw length "
                f"({len(self.grid_export_limit_profile_kw)}) must equal "
                f"horizon_steps ({expected})"
            )
        if self.zero_export_hours is not None:
            upper_bound = max(24, expected)
            for idx, entry in enumerate(self.zero_export_hours):
                if entry < 0 or entry >= upper_bound:
                    raise ValueError(
                        f"zero_export_hours[{idx}] ({entry}) must be in "
                        f"[0, {upper_bound - 1}]"
                    )
        return self

    @property
    def horizon_steps(self) -> int:
        """Number of discrete dispatch steps across ``horizon_hours``."""
        return self.horizon_hours * (60 // self.step_minutes)

    def effective_import_limits_kw(self) -> list[float]:
        """Resolve per-step grid import limits (kW) across ``horizon_steps``."""
        if self.grid_import_limit_profile_kw is not None:
            return list(self.grid_import_limit_profile_kw)
        return [self.grid_limit_kw] * self.horizon_steps

    def effective_export_limits_kw(self) -> list[float]:
        """Resolve per-step grid export limits (kW), applying ``zero_export_hours``."""
        n_steps = self.horizon_steps
        if self.grid_export_limit_profile_kw is not None:
            limits = list(self.grid_export_limit_profile_kw)
        else:
            limits = [self.grid_limit_kw] * n_steps

        if self.zero_export_hours:
            zero_set = set(self.zero_export_hours)
            use_hour_of_day = max(zero_set) < 24
            for step in range(n_steps):
                if use_hour_of_day:
                    hour_of_day = ((step * self.step_minutes) // 60) % 24
                    if hour_of_day in zero_set:
                        limits[step] = 0.0
                elif step in zero_set:
                    limits[step] = 0.0

        return limits


class HourlyDispatch(BaseModel):
    """Optimal dispatch for a single hour."""

    model_config = ConfigDict(frozen=True, allow_inf_nan=False)

    hour: int = Field(ge=0)
    pv_kw: float = Field(ge=0.0, allow_inf_nan=False)
    battery_charge_kw: float = Field(ge=0.0, allow_inf_nan=False)
    battery_discharge_kw: float = Field(ge=0.0, allow_inf_nan=False)
    grid_import_kw: float = Field(ge=0.0, allow_inf_nan=False)
    grid_export_kw: float = Field(ge=0.0, allow_inf_nan=False)
    battery_soc: float = Field(ge=0.0, allow_inf_nan=False)

    @field_validator("hour", mode="before")
    @classmethod
    def _check_hour(cls, v: Any) -> Any:
        return _validate_non_bool_int(v)

    @field_validator(
        "pv_kw",
        "battery_charge_kw",
        "battery_discharge_kw",
        "grid_import_kw",
        "grid_export_kw",
        "battery_soc",
        mode="before",
    )
    @classmethod
    def _check_floats(cls, v: Any) -> Any:
        return _validate_finite_float(v)


class KPIs(BaseModel):
    """Key performance indicators derived from the dispatch solution."""

    model_config = ConfigDict(frozen=True, allow_inf_nan=False)

    total_cost_eur: float = Field(allow_inf_nan=False)
    grid_import_kwh: float = Field(ge=0.0, allow_inf_nan=False)
    grid_export_kwh: float = Field(ge=0.0, allow_inf_nan=False)
    self_consumption_pct: float = Field(ge=0.0, le=100.0, allow_inf_nan=False)
    self_sufficiency_pct: float = Field(ge=0.0, le=100.0, allow_inf_nan=False)
    peak_import_kw: float = Field(ge=0.0, allow_inf_nan=False)
    grid_limit_breach_steps: int = Field(default=0, ge=0)
    max_import_utilization_pct: float = Field(default=0.0, ge=0.0, allow_inf_nan=False)
    zero_export_window_steps: int = Field(default=0, ge=0)
    curtailed_during_zero_export_kwh: float = Field(
        default=0.0, ge=0.0, allow_inf_nan=False
    )

    @field_validator(
        "grid_limit_breach_steps",
        "zero_export_window_steps",
        mode="before",
    )
    @classmethod
    def _check_ints(cls, v: Any) -> Any:
        return _validate_non_bool_int(v)

    @field_validator(
        "total_cost_eur",
        "grid_import_kwh",
        "grid_export_kwh",
        "self_consumption_pct",
        "self_sufficiency_pct",
        "peak_import_kw",
        "max_import_utilization_pct",
        "curtailed_during_zero_export_kwh",
        mode="before",
    )
    @classmethod
    def _check_floats(cls, v: Any) -> Any:
        return _validate_finite_float(v)


class Solution(BaseModel):
    """Complete optimization solution with dispatch schedule and KPIs."""

    model_config = ConfigDict(frozen=True, allow_inf_nan=False)

    algorithm: str
    status: OptimizationStatusStr
    dispatch: list[HourlyDispatch]
    kpis: KPIs
    solve_time_s: float = Field(ge=0.0, allow_inf_nan=False)
    metadata: dict[str, Any] = Field(default_factory=dict)
    confidence_intervals: dict[str, Any] | None = Field(
        default=None,
        description="Optional confidence intervals for stochastic algorithms (SAC/PPO)",
    )

    @field_validator("solve_time_s", mode="before")
    @classmethod
    def _check_solve_time(cls, v: Any) -> Any:
        return _validate_finite_float(v)


@dataclass(frozen=True)
class AggregateBattery:
    """Aggregated physical parameters for one or more active BATTERY assets."""

    capacity_kwh: float
    capacity_kw: float
    soc_min_kwh: float
    soc_max_kwh: float
    charge_efficiency: float
    discharge_efficiency: float
    battery_count: int

    @property
    def midpoint_soc_kwh(self) -> float:
        """Default initial SoC (kWh) at the midpoint of [soc_min_kwh, soc_max_kwh]."""
        return normalize_zero((self.soc_min_kwh + self.soc_max_kwh) / 2.0)


def aggregate_batteries(assets: Sequence[AssetSpec]) -> AggregateBattery | None:
    """Aggregate all active BATTERY assets (``capacity_kwh > 0``) into one model.

    For a single battery this preserves its exact fields with zero rounding drift.
    Returns ``None`` when no active battery is present.
    """
    active = [
        asset
        for asset in assets
        if asset.asset_type == "BATTERY"
        and asset.capacity_kwh is not None
        and asset.capacity_kwh > 0.0
    ]
    if not active:
        return None
    if len(active) == 1:
        bat = active[0]
        cap_kwh = float(bat.capacity_kwh)  # type: ignore[arg-type]
        return AggregateBattery(
            capacity_kwh=cap_kwh,
            capacity_kw=float(bat.capacity_kw),
            soc_min_kwh=normalize_zero(bat.soc_min * cap_kwh),
            soc_max_kwh=normalize_zero(bat.soc_max * cap_kwh),
            charge_efficiency=float(bat.charge_efficiency),
            discharge_efficiency=float(bat.discharge_efficiency),
            battery_count=1,
        )

    total_cap_kwh = math.fsum(float(b.capacity_kwh) for b in active)  # type: ignore[arg-type]
    total_cap_kw = math.fsum(float(b.capacity_kw) for b in active)
    soc_min_kwh = math.fsum(b.soc_min * float(b.capacity_kwh) for b in active)  # type: ignore[arg-type]
    soc_max_kwh = math.fsum(b.soc_max * float(b.capacity_kwh) for b in active)  # type: ignore[arg-type]
    eta_c = (
        math.fsum(b.charge_efficiency * float(b.capacity_kwh) for b in active)  # type: ignore[arg-type]
        / total_cap_kwh
    )
    eta_d = (
        math.fsum(b.discharge_efficiency * float(b.capacity_kwh) for b in active)  # type: ignore[arg-type]
        / total_cap_kwh
    )
    eta_c = min(1.0, max(1e-6, eta_c))
    eta_d = min(1.0, max(1e-6, eta_d))
    soc_max_kwh = max(soc_min_kwh, soc_max_kwh)
    return AggregateBattery(
        capacity_kwh=normalize_zero(total_cap_kwh),
        capacity_kw=normalize_zero(total_cap_kw),
        soc_min_kwh=normalize_zero(soc_min_kwh),
        soc_max_kwh=normalize_zero(soc_max_kwh),
        charge_efficiency=eta_c,
        discharge_efficiency=eta_d,
        battery_count=len(active),
    )


def validate_initial_soc(
    initial_soc: float | None,
    battery: AggregateBattery | None,
) -> float:
    """Validate and normalize ``initial_soc`` (kWh) against the active battery."""
    if initial_soc is None:
        return battery.midpoint_soc_kwh if battery is not None else 0.0
    if _is_bool_like(initial_soc):
        raise ValueError("initial_soc must not be a boolean")
    if not isinstance(initial_soc, (int, float)):
        raise ValueError("initial_soc must be a finite number")
    val = float(initial_soc)
    if not math.isfinite(val):
        raise ValueError("initial_soc must be finite (no NaN or Inf)")
    if val < -_SOC_BOUND_TOL:
        raise ValueError(f"initial_soc must be >= 0.0, got {val}")
    if battery is None:
        if val > _SOC_BOUND_TOL:
            raise ValueError(
                f"initial_soc must be 0.0 when no active battery is present, got {val}"
            )
        return 0.0
    if val < battery.soc_min_kwh - _SOC_BOUND_TOL:
        raise ValueError(
            f"initial_soc ({val}) is below battery soc_min_kwh ({battery.soc_min_kwh})"
        )
    if val > battery.soc_max_kwh + _SOC_BOUND_TOL:
        raise ValueError(
            f"initial_soc ({val}) exceeds battery soc_max_kwh ({battery.soc_max_kwh})"
        )
    clamped = min(battery.soc_max_kwh, max(battery.soc_min_kwh, val))
    return normalize_zero(clamped)


def compute_dispatch_kpis(
    dispatch: Sequence[HourlyDispatch],
    tariffs: TariffSchedule,
    pv_forecast: Sequence[float],
    *,
    step_minutes: int = 60,
    import_limits_kw: Sequence[float] | None = None,
    export_limits_kw: Sequence[float] | None = None,
) -> KPIs:
    """Compute dispatch KPIs using ``math.fsum``, zero-denominator guards, and -0.0 cleanup."""
    dt_hours = float(step_minutes) / 60.0
    n_steps = len(dispatch)
    breach_tol = 1e-4

    import_kwh_terms: list[float] = []
    export_kwh_terms: list[float] = []
    cost_terms: list[float] = []
    pv_direct_terms: list[float] = []
    curtailed_zero_export_terms: list[float] = []
    peak_import = 0.0
    grid_limit_breach_steps = 0
    max_import_utilization_pct = 0.0
    zero_export_window_steps = 0

    for h, disp in enumerate(dispatch):
        imp_price = tariffs.import_prices[h] if h < len(tariffs.import_prices) else 0.0
        exp_price = tariffs.export_prices[h] if h < len(tariffs.export_prices) else 0.0

        imp_kwh = disp.grid_import_kw * dt_hours
        exp_kwh = disp.grid_export_kw * dt_hours
        import_kwh_terms.append(imp_kwh)
        export_kwh_terms.append(exp_kwh)
        cost_terms.append(imp_kwh * imp_price)
        cost_terms.append(-exp_kwh * exp_price)

        if disp.grid_import_kw > peak_import:
            peak_import = disp.grid_import_kw

        pv_direct_kwh = max(0.0, (disp.pv_kw - disp.grid_export_kw) * dt_hours)
        pv_direct_terms.append(pv_direct_kwh)

        imp_lim = (
            float(import_limits_kw[h])
            if import_limits_kw is not None and h < len(import_limits_kw)
            else None
        )
        exp_lim = (
            float(export_limits_kw[h])
            if export_limits_kw is not None and h < len(export_limits_kw)
            else None
        )

        breached = False
        if imp_lim is not None:
            if disp.grid_import_kw > imp_lim + breach_tol:
                breached = True
            if imp_lim > 0.0:
                util_pct = (disp.grid_import_kw / imp_lim) * 100.0
                if util_pct > max_import_utilization_pct:
                    max_import_utilization_pct = util_pct
        if exp_lim is not None:
            if disp.grid_export_kw > exp_lim + breach_tol:
                breached = True
            if exp_lim <= 1e-9:
                zero_export_window_steps += 1
                pv_avail_kwh = (
                    float(pv_forecast[h])
                    if h < len(pv_forecast)
                    else disp.pv_kw * dt_hours
                )
                curtailed_kwh = max(0.0, pv_avail_kwh - disp.pv_kw * dt_hours)
                curtailed_zero_export_terms.append(curtailed_kwh)
        if breached:
            grid_limit_breach_steps += 1

    total_import_kwh = math.fsum(import_kwh_terms)
    total_export_kwh = math.fsum(export_kwh_terms)
    if tariffs.demand_charge_eur_per_kw > 0.0:
        cost_terms.append(peak_import * tariffs.demand_charge_eur_per_kw)
    total_cost_eur = math.fsum(cost_terms)
    total_pv_generated = math.fsum(pv_forecast[:n_steps])
    pv_used_directly = math.fsum(pv_direct_terms)
    curtailed_during_zero_export_kwh = math.fsum(curtailed_zero_export_terms)

    self_consumption = (
        (pv_used_directly / total_pv_generated * 100.0)
        if total_pv_generated > 0.0
        else 100.0
    )
    demand_served = total_import_kwh + total_pv_generated
    self_sufficiency = (
        ((demand_served - total_import_kwh) / demand_served * 100.0)
        if demand_served > 0.0
        else 100.0
    )

    return KPIs(
        total_cost_eur=normalize_zero(round(total_cost_eur, 4)),
        grid_import_kwh=normalize_zero(round(max(0.0, total_import_kwh), 4)),
        grid_export_kwh=normalize_zero(round(max(0.0, total_export_kwh), 4)),
        self_consumption_pct=normalize_zero(
            round(min(100.0, max(0.0, self_consumption)), 2)
        ),
        self_sufficiency_pct=normalize_zero(
            round(min(100.0, max(0.0, self_sufficiency)), 2)
        ),
        peak_import_kw=normalize_zero(round(max(0.0, peak_import), 4)),
        grid_limit_breach_steps=grid_limit_breach_steps,
        max_import_utilization_pct=normalize_zero(
            round(max(0.0, max_import_utilization_pct), 2)
        ),
        zero_export_window_steps=zero_export_window_steps,
        curtailed_during_zero_export_kwh=normalize_zero(
            round(max(0.0, curtailed_during_zero_export_kwh), 4)
        ),
    )
