"""Hybrid MILP optimizer combining XGBoost warm-start with MILP refinement.

Phase 5: Fast near-optimal solutions (<30s) by:
1. Predict initial schedule with XGBoost
2. Use prediction as MILP warm-start
3. Refine with limited MILP iterations (2-3 passes)
4. Fallback to full MILP if warm-start fails
"""

from __future__ import annotations

import logging
import time
from typing import Any

import numpy as np

from app.services.optimization.hybrid.warmstart_predictor import get_warmstart_predictor

logger = logging.getLogger(__name__)


class HybridMILPOptimizer:
    """Hybrid MILP optimizer with XGBoost warm-start.

    Combines machine learning warm-start with MILP refinement
    to achieve near-optimal solutions in fraction of full MILP time.
    """

    def __init__(
        self,
        warmstart_model_dir: str | None = None,
        max_milp_time_s: float = 20.0,
        max_iterations: int = 3,
    ):
        """Initialize hybrid optimizer.

        Args:
            warmstart_model_dir: Directory with trained XGBoost models
            max_milp_time_s: Maximum time for MILP refinement per iteration
            max_iterations: Maximum refinement iterations
        """
        self.warmstart_predictor = get_warmstart_predictor(warmstart_model_dir)
        self.max_milp_time_s = max_milp_time_s
        self.max_iterations = max_iterations

    def optimize(
        self,
        prices: list[float],
        pv_forecast: list[float],
        demand_forecast: list[float],
        battery_capacity_kwh: float,
        battery_power_kw: float,
        soc_initial: float = 0.5,
        soc_min: float = 0.1,
        soc_max: float = 0.9,
        efficiency: float = 0.95,
    ) -> dict[str, Any]:
        """Run hybrid MILP optimization.

        Args:
            prices: Hourly electricity prices (EUR/kWh)
            pv_forecast: Hourly PV generation (kW)
            demand_forecast: Hourly demand (kW)
            battery_capacity_kwh: Battery capacity
            battery_power_kw: Max charge/discharge power
            soc_initial: Initial state of charge
            soc_min: Minimum SOC
            soc_max: Maximum SOC
            efficiency: Round-trip efficiency

        Returns:
            Dictionary with dispatch schedule, cost, metrics, and metadata

        Raises:
            ValueError: If battery_capacity_kwh is zero or negative
        """
        if battery_capacity_kwh <= 0:
            raise ValueError(
                f"battery_capacity_kwh must be positive, got {battery_capacity_kwh}"
            )

        start_time = time.time()

        # Phase 1: XGBoost warm-start prediction
        logger.info("Phase 1: Generating warm-start prediction...")
        warmstart_time = time.time()

        # Build SOC trajectory estimate for warm-start
        soc_traj = self._estimate_soc_trajectory(
            soc_initial, battery_capacity_kwh, pv_forecast, demand_forecast
        )

        warmstart_schedule = self.warmstart_predictor.predict_actions(
            prices=np.array(prices),
            soc=soc_traj,
            pv=np.array(pv_forecast),
            demand=np.array(demand_forecast),
            soc_min=soc_min,
            soc_max=soc_max,
            capacity_kwh=battery_capacity_kwh,
            max_power_kw=battery_power_kw,
        )

        warmstart_elapsed = time.time() - warmstart_time
        logger.info("Warm-start completed in %.3fs", warmstart_elapsed)

        # Evaluate warm-start solution
        warmstart_cost, warmstart_feasible = self._evaluate_schedule(
            warmstart_schedule,
            prices,
            pv_forecast,
            demand_forecast,
            battery_capacity_kwh,
            soc_initial,
            soc_min,
            soc_max,
            efficiency,
        )

        logger.info(
            "Warm-start cost: €%.2f (feasible=%s)", warmstart_cost, warmstart_feasible
        )

        # Phase 2: MILP refinement
        logger.info(
            "Phase 2: MILP refinement (max %d iterations)...", self.max_iterations
        )

        try:
            refined_schedule, refined_cost, milp_metadata = self._milp_refine(
                warmstart_schedule,
                prices,
                pv_forecast,
                demand_forecast,
                battery_capacity_kwh,
                battery_power_kw,
                soc_initial,
                soc_min,
                soc_max,
                efficiency,
            )

            total_time = time.time() - start_time

            improvement_pct = (
                ((warmstart_cost - refined_cost) / warmstart_cost * 100)
                if warmstart_cost > 0
                else 0.0
            )

            logger.info(
                "Hybrid MILP completed: €%.2f → €%.2f (%.1f%% improvement) in %.2fs",
                warmstart_cost,
                refined_cost,
                improvement_pct,
                total_time,
            )

            return {
                "schedule": refined_schedule,
                "cost_eur": refined_cost,
                "solve_time_s": total_time,
                "status": "optimal" if milp_metadata["converged"] else "feasible",
                "metadata": {
                    "warmstart_cost_eur": warmstart_cost,
                    "warmstart_time_s": warmstart_elapsed,
                    "refinement_iterations": milp_metadata["iterations"],
                    "improvement_pct": improvement_pct,
                    "converged": milp_metadata["converged"],
                    "method": "hybrid_milp_warmstart",
                },
            }

        except Exception as e:
            logger.error(
                "MILP refinement failed: %s. Returning warm-start solution.", e
            )
            total_time = time.time() - start_time

            return {
                "schedule": warmstart_schedule,
                "cost_eur": warmstart_cost,
                "solve_time_s": total_time,
                "status": "fallback",
                "metadata": {
                    "warmstart_cost_eur": warmstart_cost,
                    "warmstart_time_s": warmstart_elapsed,
                    "refinement_failed": True,
                    "error": str(e),
                    "method": "warmstart_only",
                },
            }

    def _estimate_soc_trajectory(
        self,
        soc_initial: float,
        capacity_kwh: float,
        pv: list[float],
        demand: list[float],
    ) -> np.ndarray:
        """Estimate SOC trajectory without battery control (passive estimate)."""
        T = len(pv)
        soc = np.zeros(T)
        soc[0] = soc_initial

        for t in range(1, T):
            # Assume no active battery control, just natural PV/demand balance
            net_flow = pv[t] - demand[t]
            soc_change = net_flow / capacity_kwh if capacity_kwh > 0 else 0.0
            soc[t] = np.clip(
                soc[t - 1] + soc_change * 0.1, 0.1, 0.9
            )  # Small passive drift

        return soc

    def _evaluate_schedule(
        self,
        schedule: list[dict[str, Any]],
        prices: list[float],
        pv: list[float],
        demand: list[float],
        capacity_kwh: float,
        soc_initial: float,
        soc_min: float,
        soc_max: float,
        efficiency: float,
    ) -> tuple[float, bool]:
        """Evaluate total cost and feasibility of a dispatch schedule."""
        T = len(schedule)
        total_cost = 0.0
        soc = soc_initial
        feasible = True

        for t in range(T):
            charge_kw = schedule[t]["charge_kw"]
            discharge_kw = schedule[t]["discharge_kw"]

            # Net grid import (positive = import, negative = export)
            net_grid = demand[t] - pv[t] + charge_kw - discharge_kw

            # Cost (import positive, export negative = revenue)
            total_cost += net_grid * prices[t]

            # Update SOC
            soc_change = (
                (charge_kw * efficiency - discharge_kw / efficiency) / capacity_kwh
                if capacity_kwh > 0
                else 0.0
            )
            soc += soc_change

            # Check feasibility
            if soc < soc_min - 1e-4 or soc > soc_max + 1e-4:
                feasible = False

        return total_cost, feasible

    def _milp_refine(
        self,
        warmstart_schedule: list[dict[str, Any]],
        prices: list[float],
        pv: list[float],
        demand: list[float],
        capacity_kwh: float,
        power_kw: float,
        soc_initial: float,
        soc_min: float,
        soc_max: float,
        efficiency: float,
    ) -> tuple[list[dict[str, Any]], float, dict[str, Any]]:
        """Refine warm-start with MILP solver.

        Uses warm-start as initial solution and runs limited MILP iterations.
        """
        try:
            import pulp
        except ImportError:
            raise RuntimeError("PuLP not installed, cannot run MILP refinement")

        T = len(prices)

        # Create MILP problem
        prob = pulp.LpProblem("HybridMILPRefinement", pulp.LpMinimize)

        # Decision variables
        charge = [prob.add_variable(f"charge_{t}", 0, power_kw) for t in range(T)]
        discharge = [prob.add_variable(f"discharge_{t}", 0, power_kw) for t in range(T)]
        soc_vars = [prob.add_variable(f"soc_{t}", soc_min, soc_max) for t in range(T)]
        [prob.add_variable(f"grid_import_{t}", 0, None) for t in range(T)]

        # Binary variables for charge/discharge (can't do both simultaneously)
        is_charging = [
            prob.add_variable(f"is_charging_{t}", cat=pulp.LpBinary) for t in range(T)
        ]

        # Objective: minimize total cost
        total_cost = pulp.lpSum(
            [
                (demand[t] - pv[t] + charge[t] - discharge[t]) * prices[t]
                for t in range(T)
            ]
        )
        prob += total_cost

        # Constraints
        prob += soc_vars[0] == soc_initial  # Initial SOC

        for t in range(T):
            # SOC dynamics
            if t > 0:
                prob += soc_vars[t] == soc_vars[t - 1] + (
                    charge[t] * efficiency - discharge[t] / efficiency
                ) / max(capacity_kwh, 1e-6)

            # Can't charge and discharge simultaneously
            prob += charge[t] <= power_kw * is_charging[t]
            prob += discharge[t] <= power_kw * (1 - is_charging[t])

        # Warm-start initial values
        for t in range(T):
            charge[t].setInitialValue(warmstart_schedule[t]["charge_kw"])
            discharge[t].setInitialValue(warmstart_schedule[t]["discharge_kw"])
            soc_vars[t].setInitialValue(warmstart_schedule[t]["soc"])

        # Solve with time limit
        solver = pulp.COIN_CMD(
            timeLimit=self.max_milp_time_s,
            msg=False,
            warmStart=True,
        )

        status = prob.solve(solver).status

        # Extract refined schedule
        refined_schedule = []
        for t in range(T):
            refined_schedule.append(
                {
                    "action": "charge"
                    if pulp.value(charge[t]) > 0.01
                    else ("discharge" if pulp.value(discharge[t]) > 0.01 else "idle"),
                    "charge_kw": round(pulp.value(charge[t]) or 0.0, 4),
                    "discharge_kw": round(pulp.value(discharge[t]) or 0.0, 4),
                    "soc": round(pulp.value(soc_vars[t]) or soc_initial, 4),
                }
            )

        refined_cost = pulp.value(prob.objective)
        # CBC stops within its default relative gap; pulp 4 reports that as
        # GapLimit where pulp 3 reported Optimal.
        converged = status in (pulp.LpSolveStatus.Optimal, pulp.LpSolveStatus.GapLimit)

        metadata = {
            "iterations": 1,  # CBC doesn't expose iteration count
            "converged": converged,
            "status": status.name,
        }

        return refined_schedule, refined_cost, metadata
