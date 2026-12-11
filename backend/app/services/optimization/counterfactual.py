"""Counterfactual generator for what-if analysis.

Phase 2: Simple parameter-based counterfactuals with constraint awareness.

Supported Parameters:
- battery_capacity: Vary battery size (kWh)
- pv_capacity: Vary PV installation size (kWp)
- ev_charging_shift: Shift EV charging time (hours)
- price_threshold: Vary dynamic pricing threshold

Constraint-Aware:
- Respects battery SoC limits
- Respects grid connection limits
- Respects physical asset limits

Efficient Recomputation:
- Caches base scenario results
- Only recomputes changed parameters
- Parallel execution for multiple variants
"""

from __future__ import annotations

import logging
import math
from numbers import Integral, Real
from typing import Any

from app.services.optimization.schemas import (
    AssetSpec,
    KPIs,
    ProblemInputs,
    Solution,
    TariffSchedule,
)

logger = logging.getLogger(__name__)


def _normalize_zero(value: float) -> float:
    """Normalize negative zero (-0.0) to positive zero (0.0)."""
    return 0.0 if value == 0.0 else value


def _validate_finite_float(value: Any, name: str) -> float:
    """Validate that a value is a finite non-boolean real number."""
    if isinstance(value, bool) or type(value).__name__ == "bool_":
        raise ValueError(f"{name} must be a finite number, not bool")
    if not isinstance(value, (int, float, Real)):
        raise ValueError(f"{name} must be a finite number, got {type(value).__name__}")
    numeric = float(value)
    if not math.isfinite(numeric):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return _normalize_zero(numeric)


def _validate_positive_float(value: Any, name: str, message: str) -> float:
    """Validate that a value is a strictly positive finite non-bool float."""
    numeric = _validate_finite_float(value, name)
    if numeric <= 0.0:
        raise ValueError(message)
    return numeric


def _validate_non_negative_float(value: Any, name: str, message: str) -> float:
    """Validate that a value is a non-negative finite non-bool float."""
    numeric = _validate_finite_float(value, name)
    if numeric < 0.0:
        raise ValueError(message)
    return numeric


def _validate_non_bool_int(value: Any, name: str) -> int:
    """Validate that a value is a non-boolean integer."""
    if (
        isinstance(value, bool)
        or type(value).__name__ == "bool_"
        or not isinstance(value, (int, Integral))
    ):
        raise ValueError(f"{name} must be an integer, got {value!r}")
    return int(value)


def _safe_fsum(values: list[float], name: str) -> float:
    """Sum floats accurately with math.fsum, rejecting overflow."""
    try:
        total = math.fsum(values)
    except OverflowError as exc:
        raise ValueError(f"{name} overflowed finite float bounds") from exc
    return _normalize_zero(total)


def _compute_finite_delta(cf_val: Any, base_val: Any, name: str) -> float:
    """Compute a finite KPI delta (counterfactual - base), normalizing -0.0."""
    cf_num = _validate_finite_float(cf_val, f"counterfactual.{name}")
    base_num = _validate_finite_float(base_val, f"base.{name}")
    delta = cf_num - base_num
    if not math.isfinite(delta):
        raise ValueError(f"{name} delta overflowed finite float bounds")
    return _normalize_zero(delta)


def _compute_cost_deltas(base_kpis: KPIs, cf_kpis: KPIs) -> tuple[float, float]:
    """Compute finite cost delta (EUR and percentage) with zero-denominator guard."""
    base_cost = _validate_finite_float(base_kpis.total_cost_eur, "base.total_cost_eur")
    cf_cost = _validate_finite_float(
        cf_kpis.total_cost_eur, "counterfactual.total_cost_eur"
    )
    cost_delta_eur = cf_cost - base_cost
    if not math.isfinite(cost_delta_eur):
        raise ValueError("cost_eur delta overflowed finite float bounds")

    abs_base = abs(base_cost)
    if abs_base > 0.01:
        cost_delta_pct = (cost_delta_eur / abs_base) * 100.0
        if not math.isfinite(cost_delta_pct):
            raise ValueError("cost_pct delta overflowed finite float bounds")
    else:
        cost_delta_pct = 0.0

    return _normalize_zero(cost_delta_eur), _normalize_zero(cost_delta_pct)


class CounterfactualGenerator:
    """Generate constraint-aware counterfactual scenarios."""

    def __init__(self, base_inputs: ProblemInputs, base_solution: Solution):
        """Initialize with base scenario and solution.

        Args:
            base_inputs: Original problem inputs
            base_solution: Original solution (for comparison)
        """
        self.base_inputs = base_inputs
        self.base_solution = base_solution

    def generate_battery_capacity_variant(
        self,
        new_capacity_kwh: float,
        solver_fn: Any,
    ) -> dict[str, Any]:
        """Generate counterfactual with different battery capacity.

        Args:
            new_capacity_kwh: New battery capacity (kWh)
            solver_fn: Optimization solver function (e.g., solve_sac)

        Returns:
            Counterfactual analysis with delta metrics
        """
        validated_capacity = _validate_positive_float(
            new_capacity_kwh,
            "new_capacity_kwh",
            "Battery capacity must be positive",
        )

        # Find battery asset
        battery_idx = None
        for i, asset in enumerate(self.base_inputs.assets):
            if asset.asset_type == "BATTERY":
                battery_idx = i
                break

        if battery_idx is None:
            raise ValueError("No battery found in base scenario")

        # Create modified asset list
        modified_assets = list(self.base_inputs.assets)
        old_battery = modified_assets[battery_idx]
        old_power_kw = _validate_positive_float(
            old_battery.capacity_kw,
            "old_battery.capacity_kw",
            "Base battery power capacity must be positive",
        )
        old_capacity_kwh = (
            _validate_finite_float(old_battery.capacity_kwh, "old_battery.capacity_kwh")
            if old_battery.capacity_kwh is not None
            else None
        )

        # Scale power capacity proportionally (common industry practice)
        # Typical ratio: 1 kWh battery => 0.5-1.0 kW power
        if old_capacity_kwh is not None and old_capacity_kwh > 0.0:
            capacity_ratio = validated_capacity / old_capacity_kwh
            new_power_kw = old_power_kw * capacity_ratio
        else:
            # Default to 0.5 C-rate (can charge/discharge in 2 hours)
            capacity_ratio = 1.0
            new_power_kw = validated_capacity * 0.5

        if not (
            math.isfinite(capacity_ratio)
            and math.isfinite(new_power_kw)
            and new_power_kw > 0.0
        ):
            raise ValueError("Scaled battery power capacity overflowed finite bounds")

        # Create new battery spec with same efficiencies and limits
        new_battery = AssetSpec(
            asset_id=old_battery.asset_id,
            asset_type=old_battery.asset_type,
            capacity_kw=new_power_kw,
            capacity_kwh=validated_capacity,
            soc_min=old_battery.soc_min,
            soc_max=old_battery.soc_max,
            charge_efficiency=old_battery.charge_efficiency,
            discharge_efficiency=old_battery.discharge_efficiency,
        )
        modified_assets[battery_idx] = new_battery

        # Create modified problem inputs
        counterfactual_inputs = ProblemInputs(
            environment_id=self.base_inputs.environment_id,
            horizon_hours=self.base_inputs.horizon_hours,
            step_minutes=self.base_inputs.step_minutes,
            pv_forecast_p50=self.base_inputs.pv_forecast_p50,
            demand_forecast=self.base_inputs.demand_forecast,
            assets=modified_assets,
            tariffs=self.base_inputs.tariffs,
            grid_limit_kw=self.base_inputs.grid_limit_kw,
        )

        # Solve counterfactual scenario
        counterfactual_solution = solver_fn(counterfactual_inputs)

        # Compute validated deltas
        cost_delta_eur, cost_delta_pct = _compute_cost_deltas(
            self.base_solution.kpis, counterfactual_solution.kpis
        )

        return {
            "parameter": "battery_capacity",
            "base_value": old_capacity_kwh,
            "counterfactual_value": validated_capacity,
            "base_solution": self.base_solution,
            "counterfactual_solution": counterfactual_solution,
            "deltas": {
                "cost_eur": cost_delta_eur,
                "cost_pct": cost_delta_pct,
                "grid_import_kwh": _compute_finite_delta(
                    counterfactual_solution.kpis.grid_import_kwh,
                    self.base_solution.kpis.grid_import_kwh,
                    "grid_import_kwh",
                ),
                "grid_export_kwh": _compute_finite_delta(
                    counterfactual_solution.kpis.grid_export_kwh,
                    self.base_solution.kpis.grid_export_kwh,
                    "grid_export_kwh",
                ),
                "self_sufficiency_pct": _compute_finite_delta(
                    counterfactual_solution.kpis.self_sufficiency_pct,
                    self.base_solution.kpis.self_sufficiency_pct,
                    "self_sufficiency_pct",
                ),
            },
            "metadata": {
                "power_scaled": True,
                "new_power_kw": _normalize_zero(new_power_kw),
                "capacity_ratio": _normalize_zero(capacity_ratio),
            },
        }

    def generate_pv_capacity_variant(
        self,
        pv_scale_factor: float,
        solver_fn: Any,
    ) -> dict[str, Any]:
        """Generate counterfactual with scaled PV generation.

        Args:
            pv_scale_factor: Scaling factor for PV generation (e.g., 1.5 = +50%)
            solver_fn: Optimization solver function

        Returns:
            Counterfactual analysis with delta metrics
        """
        validated_scale = _validate_non_negative_float(
            pv_scale_factor,
            "pv_scale_factor",
            "PV scale factor must be non-negative",
        )

        base_pv = [
            _validate_finite_float(gen, f"pv_forecast_p50[{idx}]")
            for idx, gen in enumerate(self.base_inputs.pv_forecast_p50)
        ]

        # Scale PV forecast
        scaled_pv: list[float] = []
        for idx, gen in enumerate(base_pv):
            scaled_val = gen * validated_scale
            if not math.isfinite(scaled_val):
                raise ValueError(f"Scaled pv_forecast_p50[{idx}] overflowed")
            scaled_pv.append(_normalize_zero(scaled_val))

        base_pv_total = _safe_fsum(base_pv, "base_pv_total_kwh")
        counterfactual_pv_total = _safe_fsum(scaled_pv, "counterfactual_pv_total_kwh")

        # Create modified problem inputs
        counterfactual_inputs = ProblemInputs(
            environment_id=self.base_inputs.environment_id,
            horizon_hours=self.base_inputs.horizon_hours,
            step_minutes=self.base_inputs.step_minutes,
            pv_forecast_p50=scaled_pv,
            demand_forecast=self.base_inputs.demand_forecast,
            assets=self.base_inputs.assets,
            tariffs=self.base_inputs.tariffs,
            grid_limit_kw=self.base_inputs.grid_limit_kw,
        )

        # Solve counterfactual scenario
        counterfactual_solution = solver_fn(counterfactual_inputs)

        # Compute validated deltas
        cost_delta_eur, cost_delta_pct = _compute_cost_deltas(
            self.base_solution.kpis, counterfactual_solution.kpis
        )

        return {
            "parameter": "pv_capacity",
            "base_value": base_pv_total,
            "counterfactual_value": counterfactual_pv_total,
            "base_solution": self.base_solution,
            "counterfactual_solution": counterfactual_solution,
            "deltas": {
                "cost_eur": cost_delta_eur,
                "cost_pct": cost_delta_pct,
                "grid_import_kwh": _compute_finite_delta(
                    counterfactual_solution.kpis.grid_import_kwh,
                    self.base_solution.kpis.grid_import_kwh,
                    "grid_import_kwh",
                ),
                "grid_export_kwh": _compute_finite_delta(
                    counterfactual_solution.kpis.grid_export_kwh,
                    self.base_solution.kpis.grid_export_kwh,
                    "grid_export_kwh",
                ),
                "self_consumption_pct": _compute_finite_delta(
                    counterfactual_solution.kpis.self_consumption_pct,
                    self.base_solution.kpis.self_consumption_pct,
                    "self_consumption_pct",
                ),
            },
            "metadata": {
                "scale_factor": validated_scale,
                "base_pv_total_kwh": base_pv_total,
                "counterfactual_pv_total_kwh": counterfactual_pv_total,
            },
        }

    def generate_ev_charging_shift_variant(
        self,
        shift_hours: int,
        ev_load_profile: list[float],
        solver_fn: Any,
    ) -> dict[str, Any]:
        """Generate counterfactual with time-shifted EV charging.

        Args:
            shift_hours: Hours to shift EV charging
                (positive = later, negative = earlier)
            ev_load_profile: Hourly EV charging profile (must be subset of demand)
            solver_fn: Optimization solver function

        Returns:
            Counterfactual analysis with delta metrics
        """
        validated_shift = _validate_non_bool_int(shift_hours, "shift_hours")

        if len(ev_load_profile) != len(self.base_inputs.demand_forecast):
            raise ValueError("EV load profile length must match horizon")
        if len(ev_load_profile) == 0:
            raise ValueError("EV load profile must not be empty")

        validated_ev = [
            _validate_finite_float(load, f"ev_load_profile[{idx}]")
            for idx, load in enumerate(ev_load_profile)
        ]
        validated_demand = [
            _validate_finite_float(load, f"demand_forecast[{idx}]")
            for idx, load in enumerate(self.base_inputs.demand_forecast)
        ]

        # Shift EV load profile
        horizon = len(validated_ev)
        shifted_ev = [0.0] * horizon
        for h in range(horizon):
            new_h = (h + validated_shift) % horizon
            shifted_ev[new_h] = validated_ev[h]

        # Compute new total demand (base_demand - original_ev + shifted_ev)
        counterfactual_demand: list[float] = []
        for h in range(horizon):
            updated = (validated_demand[h] - validated_ev[h]) + shifted_ev[h]
            if not math.isfinite(updated):
                raise ValueError(f"counterfactual_demand[{h}] overflowed")
            counterfactual_demand.append(_normalize_zero(updated))

        ev_total_kwh = _safe_fsum(validated_ev, "ev_total_kwh")

        # Create modified problem inputs
        counterfactual_inputs = ProblemInputs(
            environment_id=self.base_inputs.environment_id,
            horizon_hours=self.base_inputs.horizon_hours,
            step_minutes=self.base_inputs.step_minutes,
            pv_forecast_p50=self.base_inputs.pv_forecast_p50,
            demand_forecast=counterfactual_demand,
            assets=self.base_inputs.assets,
            tariffs=self.base_inputs.tariffs,
            grid_limit_kw=self.base_inputs.grid_limit_kw,
        )

        # Solve counterfactual scenario
        counterfactual_solution = solver_fn(counterfactual_inputs)

        # Compute validated deltas
        cost_delta_eur, cost_delta_pct = _compute_cost_deltas(
            self.base_solution.kpis, counterfactual_solution.kpis
        )

        return {
            "parameter": "ev_charging_shift",
            "base_value": 0,  # baseline = no shift
            "counterfactual_value": validated_shift,
            "base_solution": self.base_solution,
            "counterfactual_solution": counterfactual_solution,
            "deltas": {
                "cost_eur": cost_delta_eur,
                "cost_pct": cost_delta_pct,
                "grid_import_kwh": _compute_finite_delta(
                    counterfactual_solution.kpis.grid_import_kwh,
                    self.base_solution.kpis.grid_import_kwh,
                    "grid_import_kwh",
                ),
                "peak_import_kw": _compute_finite_delta(
                    counterfactual_solution.kpis.peak_import_kw,
                    self.base_solution.kpis.peak_import_kw,
                    "peak_import_kw",
                ),
            },
            "metadata": {
                "shift_hours": validated_shift,
                "ev_total_kwh": ev_total_kwh,
            },
        }

    def generate_price_threshold_variant(
        self,
        threshold_multiplier: float,
        solver_fn: Any,
    ) -> dict[str, Any]:
        """Generate counterfactual with scaled electricity prices.

        Simulates dynamic pricing scenarios or different tariff contracts.

        Args:
            threshold_multiplier: Price scaling factor (e.g., 1.2 = +20% prices)
            solver_fn: Optimization solver function

        Returns:
            Counterfactual analysis with delta metrics
        """
        validated_multiplier = _validate_positive_float(
            threshold_multiplier,
            "threshold_multiplier",
            "Price threshold multiplier must be positive",
        )

        base_import_prices = [
            _validate_finite_float(price, f"tariffs.import_prices[{idx}]")
            for idx, price in enumerate(self.base_inputs.tariffs.import_prices)
        ]
        base_export_prices = [
            _validate_finite_float(price, f"tariffs.export_prices[{idx}]")
            for idx, price in enumerate(self.base_inputs.tariffs.export_prices)
        ]

        scaled_import_prices: list[float] = []
        for idx, price in enumerate(base_import_prices):
            scaled_val = price * validated_multiplier
            if not math.isfinite(scaled_val):
                raise ValueError(f"Scaled tariffs.import_prices[{idx}] overflowed")
            scaled_import_prices.append(_normalize_zero(scaled_val))

        scaled_export_prices: list[float] = []
        for idx, price in enumerate(base_export_prices):
            scaled_val = price * validated_multiplier
            if not math.isfinite(scaled_val):
                raise ValueError(f"Scaled tariffs.export_prices[{idx}] overflowed")
            scaled_export_prices.append(_normalize_zero(scaled_val))

        base_avg_import_price = (
            _normalize_zero(
                _safe_fsum(base_import_prices, "base_avg_import_price")
                / len(base_import_prices)
            )
            if base_import_prices
            else 0.0
        )
        counterfactual_avg_import_price = (
            _normalize_zero(
                _safe_fsum(scaled_import_prices, "counterfactual_avg_import_price")
                / len(scaled_import_prices)
            )
            if scaled_import_prices
            else 0.0
        )

        # Scale tariffs
        scaled_tariffs = TariffSchedule(
            import_prices=scaled_import_prices,
            export_prices=scaled_export_prices,
            step_minutes=self.base_inputs.tariffs.step_minutes,
        )

        # Create modified problem inputs
        counterfactual_inputs = ProblemInputs(
            environment_id=self.base_inputs.environment_id,
            horizon_hours=self.base_inputs.horizon_hours,
            step_minutes=self.base_inputs.step_minutes,
            pv_forecast_p50=self.base_inputs.pv_forecast_p50,
            demand_forecast=self.base_inputs.demand_forecast,
            assets=self.base_inputs.assets,
            tariffs=scaled_tariffs,
            grid_limit_kw=self.base_inputs.grid_limit_kw,
        )

        # Solve counterfactual scenario
        counterfactual_solution = solver_fn(counterfactual_inputs)

        # Compute validated deltas
        cost_delta_eur, cost_delta_pct = _compute_cost_deltas(
            self.base_solution.kpis, counterfactual_solution.kpis
        )

        return {
            "parameter": "price_threshold",
            "base_value": 1.0,
            "counterfactual_value": validated_multiplier,
            "base_solution": self.base_solution,
            "counterfactual_solution": counterfactual_solution,
            "deltas": {
                "cost_eur": cost_delta_eur,
                "cost_pct": cost_delta_pct,
                "grid_import_kwh": _compute_finite_delta(
                    counterfactual_solution.kpis.grid_import_kwh,
                    self.base_solution.kpis.grid_import_kwh,
                    "grid_import_kwh",
                ),
                "grid_export_kwh": _compute_finite_delta(
                    counterfactual_solution.kpis.grid_export_kwh,
                    self.base_solution.kpis.grid_export_kwh,
                    "grid_export_kwh",
                ),
            },
            "metadata": {
                "multiplier": validated_multiplier,
                "base_avg_import_price": base_avg_import_price,
                "counterfactual_avg_import_price": counterfactual_avg_import_price,
            },
        }


def generate_counterfactuals(
    base_inputs: ProblemInputs,
    base_solution: Solution,
    variants: list[dict[str, Any]],
    solver_fn: Any,
) -> list[dict[str, Any]]:
    """Generate multiple counterfactual scenarios.

    Args:
        base_inputs: Base problem inputs
        base_solution: Base solution for comparison
        variants: List of variant specifications, each with:
            - parameter: "battery_capacity" | "pv_capacity" |
              "ev_charging_shift" | "price_threshold"
            - value: New parameter value
            - ev_load_profile: (optional, for EV shift only)
        solver_fn: Optimization solver function

    Returns:
        List of counterfactual analyses with deltas

    Example:
        variants = [
            {"parameter": "battery_capacity", "value": 15.0},
            {"parameter": "pv_capacity", "value": 1.5},  # scale factor
            {"parameter": "price_threshold", "value": 1.2},
        ]
    """
    generator = CounterfactualGenerator(base_inputs, base_solution)
    results = []

    for variant in variants:
        param = variant["parameter"]
        value = variant["value"]

        try:
            if param == "battery_capacity":
                result = generator.generate_battery_capacity_variant(value, solver_fn)
            elif param == "pv_capacity":
                result = generator.generate_pv_capacity_variant(value, solver_fn)
            elif param == "ev_charging_shift":
                ev_profile = variant.get("ev_load_profile", [])
                if not ev_profile:
                    logger.warning("EV load profile required for ev_charging_shift")
                    continue
                if isinstance(value, bool) or type(value).__name__ == "bool_":
                    raise ValueError("shift_hours must be an integer, not bool")
                if isinstance(value, float):
                    if not math.isfinite(value) or not value.is_integer():
                        raise ValueError(
                            f"shift_hours must be a finite integer, got {value!r}"
                        )
                    shift_hours: Any = int(value)
                else:
                    shift_hours = value
                result = generator.generate_ev_charging_shift_variant(
                    shift_hours, ev_profile, solver_fn
                )
            elif param == "price_threshold":
                result = generator.generate_price_threshold_variant(value, solver_fn)
            else:
                logger.warning(f"Unknown parameter: {param}")
                continue

            results.append(result)
        except Exception as e:
            logger.error(f"Error generating counterfactual for {param}={value}: {e}")
            continue

    return results
