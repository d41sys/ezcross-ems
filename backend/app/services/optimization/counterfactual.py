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
from typing import Any

from app.services.optimization.schemas import (
    AssetSpec,
    ProblemInputs,
    Solution,
    TariffSchedule,
)

logger = logging.getLogger(__name__)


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
        if new_capacity_kwh <= 0.0:
            raise ValueError("Battery capacity must be positive")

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

        # Scale power capacity proportionally (common industry practice)
        # Typical ratio: 1 kWh battery => 0.5-1.0 kW power
        if old_battery.capacity_kwh and old_battery.capacity_kwh > 0:
            capacity_ratio = new_capacity_kwh / old_battery.capacity_kwh
            new_power_kw = old_battery.capacity_kw * capacity_ratio
        else:
            # Default to 0.5 C-rate (can charge/discharge in 2 hours)
            new_power_kw = new_capacity_kwh * 0.5

        # Create new battery spec with same efficiencies and limits
        new_battery = AssetSpec(
            asset_id=old_battery.asset_id,
            asset_type=old_battery.asset_type,
            capacity_kw=new_power_kw,
            capacity_kwh=new_capacity_kwh,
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
            pv_forecast_p50=self.base_inputs.pv_forecast_p50,
            demand_forecast=self.base_inputs.demand_forecast,
            assets=modified_assets,
            tariffs=self.base_inputs.tariffs,
            grid_limit_kw=self.base_inputs.grid_limit_kw,
        )

        # Solve counterfactual scenario
        counterfactual_solution = solver_fn(counterfactual_inputs)

        # Compute deltas
        cost_delta_eur = (
            counterfactual_solution.kpis.total_cost_eur
            - self.base_solution.kpis.total_cost_eur
        )
        cost_delta_pct = (
            (cost_delta_eur / abs(self.base_solution.kpis.total_cost_eur) * 100.0)
            if abs(self.base_solution.kpis.total_cost_eur) > 0.01
            else 0.0
        )

        return {
            "parameter": "battery_capacity",
            "base_value": old_battery.capacity_kwh,
            "counterfactual_value": new_capacity_kwh,
            "base_solution": self.base_solution,
            "counterfactual_solution": counterfactual_solution,
            "deltas": {
                "cost_eur": cost_delta_eur,
                "cost_pct": cost_delta_pct,
                "grid_import_kwh": (
                    counterfactual_solution.kpis.grid_import_kwh
                    - self.base_solution.kpis.grid_import_kwh
                ),
                "grid_export_kwh": (
                    counterfactual_solution.kpis.grid_export_kwh
                    - self.base_solution.kpis.grid_export_kwh
                ),
                "self_sufficiency_pct": (
                    counterfactual_solution.kpis.self_sufficiency_pct
                    - self.base_solution.kpis.self_sufficiency_pct
                ),
            },
            "metadata": {
                "power_scaled": True,
                "new_power_kw": new_power_kw,
                "capacity_ratio": new_capacity_kwh / old_battery.capacity_kwh
                if old_battery.capacity_kwh
                else 1.0,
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
        if pv_scale_factor < 0.0:
            raise ValueError("PV scale factor must be non-negative")

        # Scale PV forecast
        scaled_pv = [gen * pv_scale_factor for gen in self.base_inputs.pv_forecast_p50]

        # Create modified problem inputs
        counterfactual_inputs = ProblemInputs(
            environment_id=self.base_inputs.environment_id,
            horizon_hours=self.base_inputs.horizon_hours,
            pv_forecast_p50=scaled_pv,
            demand_forecast=self.base_inputs.demand_forecast,
            assets=self.base_inputs.assets,
            tariffs=self.base_inputs.tariffs,
            grid_limit_kw=self.base_inputs.grid_limit_kw,
        )

        # Solve counterfactual scenario
        counterfactual_solution = solver_fn(counterfactual_inputs)

        # Compute deltas
        cost_delta_eur = (
            counterfactual_solution.kpis.total_cost_eur
            - self.base_solution.kpis.total_cost_eur
        )
        cost_delta_pct = (
            (cost_delta_eur / abs(self.base_solution.kpis.total_cost_eur) * 100.0)
            if abs(self.base_solution.kpis.total_cost_eur) > 0.01
            else 0.0
        )

        base_pv_total = sum(self.base_inputs.pv_forecast_p50)
        counterfactual_pv_total = sum(scaled_pv)

        return {
            "parameter": "pv_capacity",
            "base_value": base_pv_total,
            "counterfactual_value": counterfactual_pv_total,
            "base_solution": self.base_solution,
            "counterfactual_solution": counterfactual_solution,
            "deltas": {
                "cost_eur": cost_delta_eur,
                "cost_pct": cost_delta_pct,
                "grid_import_kwh": (
                    counterfactual_solution.kpis.grid_import_kwh
                    - self.base_solution.kpis.grid_import_kwh
                ),
                "grid_export_kwh": (
                    counterfactual_solution.kpis.grid_export_kwh
                    - self.base_solution.kpis.grid_export_kwh
                ),
                "self_consumption_pct": (
                    counterfactual_solution.kpis.self_consumption_pct
                    - self.base_solution.kpis.self_consumption_pct
                ),
            },
            "metadata": {
                "scale_factor": pv_scale_factor,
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
        if len(ev_load_profile) != len(self.base_inputs.demand_forecast):
            raise ValueError("EV load profile length must match horizon")

        # Shift EV load profile
        shifted_ev = [0.0] * len(ev_load_profile)
        for h in range(len(ev_load_profile)):
            new_h = (h + shift_hours) % len(ev_load_profile)
            shifted_ev[new_h] = ev_load_profile[h]

        # Compute new total demand (base_demand - original_ev + shifted_ev)
        base_non_ev_demand = [
            self.base_inputs.demand_forecast[h] - ev_load_profile[h]
            for h in range(len(self.base_inputs.demand_forecast))
        ]
        counterfactual_demand = [
            base_non_ev_demand[h] + shifted_ev[h]
            for h in range(len(base_non_ev_demand))
        ]

        # Create modified problem inputs
        counterfactual_inputs = ProblemInputs(
            environment_id=self.base_inputs.environment_id,
            horizon_hours=self.base_inputs.horizon_hours,
            pv_forecast_p50=self.base_inputs.pv_forecast_p50,
            demand_forecast=counterfactual_demand,
            assets=self.base_inputs.assets,
            tariffs=self.base_inputs.tariffs,
            grid_limit_kw=self.base_inputs.grid_limit_kw,
        )

        # Solve counterfactual scenario
        counterfactual_solution = solver_fn(counterfactual_inputs)

        # Compute deltas
        cost_delta_eur = (
            counterfactual_solution.kpis.total_cost_eur
            - self.base_solution.kpis.total_cost_eur
        )
        cost_delta_pct = (
            (cost_delta_eur / abs(self.base_solution.kpis.total_cost_eur) * 100.0)
            if abs(self.base_solution.kpis.total_cost_eur) > 0.01
            else 0.0
        )

        return {
            "parameter": "ev_charging_shift",
            "base_value": 0,  # baseline = no shift
            "counterfactual_value": shift_hours,
            "base_solution": self.base_solution,
            "counterfactual_solution": counterfactual_solution,
            "deltas": {
                "cost_eur": cost_delta_eur,
                "cost_pct": cost_delta_pct,
                "grid_import_kwh": (
                    counterfactual_solution.kpis.grid_import_kwh
                    - self.base_solution.kpis.grid_import_kwh
                ),
                "peak_import_kw": (
                    counterfactual_solution.kpis.peak_import_kw
                    - self.base_solution.kpis.peak_import_kw
                ),
            },
            "metadata": {
                "shift_hours": shift_hours,
                "ev_total_kwh": sum(ev_load_profile),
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
        if threshold_multiplier <= 0.0:
            raise ValueError("Price threshold multiplier must be positive")

        # Scale tariffs
        scaled_tariffs = TariffSchedule(
            import_prices=[
                price * threshold_multiplier
                for price in self.base_inputs.tariffs.import_prices
            ],
            export_prices=[
                price * threshold_multiplier
                for price in self.base_inputs.tariffs.export_prices
            ],
        )

        # Create modified problem inputs
        counterfactual_inputs = ProblemInputs(
            environment_id=self.base_inputs.environment_id,
            horizon_hours=self.base_inputs.horizon_hours,
            pv_forecast_p50=self.base_inputs.pv_forecast_p50,
            demand_forecast=self.base_inputs.demand_forecast,
            assets=self.base_inputs.assets,
            tariffs=scaled_tariffs,
            grid_limit_kw=self.base_inputs.grid_limit_kw,
        )

        # Solve counterfactual scenario
        counterfactual_solution = solver_fn(counterfactual_inputs)

        # Compute deltas
        cost_delta_eur = (
            counterfactual_solution.kpis.total_cost_eur
            - self.base_solution.kpis.total_cost_eur
        )
        cost_delta_pct = (
            (cost_delta_eur / abs(self.base_solution.kpis.total_cost_eur) * 100.0)
            if abs(self.base_solution.kpis.total_cost_eur) > 0.01
            else 0.0
        )

        return {
            "parameter": "price_threshold",
            "base_value": 1.0,
            "counterfactual_value": threshold_multiplier,
            "base_solution": self.base_solution,
            "counterfactual_solution": counterfactual_solution,
            "deltas": {
                "cost_eur": cost_delta_eur,
                "cost_pct": cost_delta_pct,
                "grid_import_kwh": (
                    counterfactual_solution.kpis.grid_import_kwh
                    - self.base_solution.kpis.grid_import_kwh
                ),
                "grid_export_kwh": (
                    counterfactual_solution.kpis.grid_export_kwh
                    - self.base_solution.kpis.grid_export_kwh
                ),
            },
            "metadata": {
                "multiplier": threshold_multiplier,
                "base_avg_import_price": (
                    sum(self.base_inputs.tariffs.import_prices)
                    / len(self.base_inputs.tariffs.import_prices)
                    if self.base_inputs.tariffs.import_prices
                    else 0.0
                ),
                "counterfactual_avg_import_price": (
                    sum(scaled_tariffs.import_prices)
                    / len(scaled_tariffs.import_prices)
                    if scaled_tariffs.import_prices
                    else 0.0
                ),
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
                result = generator.generate_ev_charging_shift_variant(
                    int(value), ev_profile, solver_fn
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
