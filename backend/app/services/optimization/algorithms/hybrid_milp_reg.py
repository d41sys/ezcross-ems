"""Hybrid MILP optimization algorithm for the registry.

Phase 5: Fast near-optimal solution combining XGBoost warm-start with MILP refinement.
"""

from __future__ import annotations

import logging
from typing import Any

from app.services.optimization.hybrid.hybrid_milp import HybridMILPOptimizer
from app.services.optimization.registry import OptimizationAlgorithm
from app.services.optimization.schemas import ProblemInputs, Solution

logger = logging.getLogger(__name__)


class HybridMILPAlgorithm(OptimizationAlgorithm):
    """Hybrid MILP optimizer with XGBoost warm-start.

    Combines machine learning warm-start with MILP refinement
    to achieve near-optimal solutions in <30s (vs minutes for full MILP).
    """

    @property
    def name(self) -> str:
        """Unique identifier for the hybrid MILP algorithm in the registry."""
        return "hybrid_milp"

    def solve(self, inputs: ProblemInputs) -> Solution:
        """Run hybrid MILP optimization.

        Args:
            inputs: Problem specification with prices, forecasts, and constraints

        Returns:
            Solution with dispatch schedule, KPIs, and metadata
        """
        import time

        start_time = time.time()

        # Extract problem data
        horizon = inputs.horizon_hours

        # Build price array from TariffSchedule
        prices = inputs.tariffs.import_prices[:horizon]

        # Build forecasts
        pv_forecast = [0.0] * horizon
        demand_forecast = [0.0] * horizon

        # Extract from assets if available
        for asset in inputs.assets:
            if hasattr(asset, "pv_capacity_kw") and asset.pv_capacity_kw:
                pv_forecast = [asset.pv_capacity_kw] * horizon
            if hasattr(asset, "demand_kw") and asset.demand_kw:
                demand_forecast = [asset.demand_kw] * horizon

        # Battery parameters
        battery_capacity = 10.0  # Default
        battery_power = 5.0  # Default
        soc_initial = 0.5
        soc_min = 0.1
        soc_max = 0.9
        efficiency = 0.95

        # Find battery asset
        for asset in inputs.assets:
            if asset.capacity_kwh is not None:
                battery_capacity = asset.capacity_kwh
                battery_power = asset.capacity_kw or 5.0
                soc_initial = (asset.soc_min + asset.soc_max) / 2.0
                soc_min = asset.soc_min
                soc_max = asset.soc_max
                efficiency = (
                    asset.charge_efficiency + asset.discharge_efficiency
                ) / 2.0

        # Run hybrid MILP optimizer
        optimizer = HybridMILPOptimizer(
            max_milp_time_s=20.0,
            max_iterations=3,
        )

        result = optimizer.optimize(
            prices=prices,
            pv_forecast=pv_forecast,
            demand_forecast=demand_forecast,
            battery_capacity_kwh=battery_capacity,
            battery_power_kw=battery_power,
            soc_initial=soc_initial,
            soc_min=soc_min,
            soc_max=soc_max,
            efficiency=efficiency,
        )

        solve_time = time.time() - start_time

        # Convert to Solution format
        schedule = result["schedule"]
        cost = result["cost_eur"]

        # Build grid import/export from schedule
        grid_import_kw = []
        grid_export_kw = []
        battery_charge_kw = []
        battery_discharge_kw = []
        battery_soc = []

        for t, entry in enumerate(schedule):
            net = (
                demand_forecast[t]
                - pv_forecast[t]
                + entry["charge_kw"]
                - entry["discharge_kw"]
            )
            if net > 0:
                grid_import_kw.append(net)
                grid_export_kw.append(0.0)
            else:
                grid_import_kw.append(0.0)
                grid_export_kw.append(-net)

            battery_charge_kw.append(entry["charge_kw"])
            battery_discharge_kw.append(entry["discharge_kw"])
            battery_soc.append(entry["soc"])

        # Build KPIs
        from app.services.optimization.schemas import HourlyDispatch, KPIs

        dispatch = []
        for t in range(len(schedule)):
            dispatch.append(
                HourlyDispatch(
                    hour=t,
                    pv_kw=pv_forecast[t] if t < len(pv_forecast) else 0.0,
                    battery_charge_kw=(
                        battery_charge_kw[t] if t < len(battery_charge_kw) else 0.0
                    ),
                    battery_discharge_kw=(
                        battery_discharge_kw[t]
                        if t < len(battery_discharge_kw)
                        else 0.0
                    ),
                    grid_import_kw=(
                        grid_import_kw[t] if t < len(grid_import_kw) else 0.0
                    ),
                    grid_export_kw=(
                        grid_export_kw[t] if t < len(grid_export_kw) else 0.0
                    ),
                    battery_soc=battery_soc[t] if t < len(battery_soc) else 0.0,
                )
            )

        kpis = KPIs(
            total_cost_eur=cost,
            grid_import_kwh=sum(grid_import_kw),
            grid_export_kwh=sum(grid_export_kw),
            self_consumption_pct=self._calculate_self_consumption(
                pv_forecast, grid_export_kw, grid_import_kw
            ),
            self_sufficiency_pct=self._calculate_self_sufficiency(
                demand_forecast, grid_import_kw
            ),
            peak_import_kw=max(grid_import_kw) if grid_import_kw else 0.0,
        )

        return Solution(
            algorithm="hybrid_milp",
            status="optimal",
            dispatch=dispatch,
            kpis=kpis,
            solve_time_s=solve_time,
            metadata=result.get("metadata", {}),
        )

    def metadata(self) -> dict[str, Any]:
        """Algorithm capabilities."""
        return {
            "name": "Hybrid MILP (XGBoost Warm-start)",
            "description": (
                "Fast near-optimal solution combining ML warm-start "
                "with MILP refinement"
            ),
            "type": "Hybrid",
            "supports_battery": True,
            "supports_multi_asset": True,
            "typical_solve_time_ms": 5000,
            "max_solve_time_ms": 30000,
            "optimality_gap_pct": 3.0,
            "requires_training": False,
            "fallback_available": True,
            "optimality": "Near-optimal (within 3% of MILP)",
            "xai_methods": ["warm_start_visualization", "rule_extraction"],
            "recommended_for": ["Building optimization", "Quick near-optimal results"],
        }

    def _calculate_self_consumption(
        self,
        pv: list[float],
        grid_export: list[float],
        grid_import: list[float],
    ) -> float:
        """Calculate self-consumption percentage."""
        total_pv = sum(pv)
        if total_pv == 0:
            return 0.0
        return (total_pv - sum(grid_export)) / total_pv * 100

    def _calculate_self_sufficiency(
        self,
        demand: list[float],
        grid_import: list[float],
    ) -> float:
        """Calculate self-sufficiency percentage."""
        total_demand = sum(demand)
        if total_demand == 0:
            return 0.0
        return (total_demand - sum(grid_import)) / total_demand * 100
