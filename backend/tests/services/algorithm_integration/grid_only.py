"""Example algorithm for the backend simulation registry (no battery dispatch).

Implements ``app.services.optimization.registry.OptimizationAlgorithm``:
``ProblemInputs`` in, ``Solution`` out. A real algorithm placed in
``app/services/optimization/algorithms/`` would also end its module with
``_ALGORITHM = GridOnlyAlgorithm()`` so ``auto_discover()`` picks it up; this
example deliberately does not, so it never reaches the product registry.

Guide: docs/guides/algorithm-integration.md (section "Simulation registry").
"""

from __future__ import annotations

import time
from typing import Any

from app.services.optimization.kpi import compute_kpis
from app.services.optimization.registry import OptimizationAlgorithm
from app.services.optimization.schemas import HourlyDispatch, ProblemInputs, Solution


class GridOnlyAlgorithm(OptimizationAlgorithm):
    """PV serves demand directly; the grid covers or absorbs the rest."""

    @property
    def name(self) -> str:
        return "grid_only"

    def solve(self, inputs: ProblemInputs) -> Solution:
        started = time.perf_counter()
        dispatch: list[HourlyDispatch] = []
        for hour in range(inputs.horizon_hours):
            pv = (
                inputs.pv_forecast_p50[hour]
                if hour < len(inputs.pv_forecast_p50)
                else 0.0
            )
            demand = (
                inputs.demand_forecast[hour]
                if hour < len(inputs.demand_forecast)
                else 0.0
            )
            dispatch.append(
                HourlyDispatch(
                    hour=hour,
                    pv_kw=min(pv, demand),
                    battery_charge_kw=0.0,
                    battery_discharge_kw=0.0,
                    grid_import_kw=min(max(0.0, demand - pv), inputs.grid_limit_kw),
                    grid_export_kw=min(max(0.0, pv - demand), inputs.grid_limit_kw),
                    battery_soc=0.0,
                )
            )
        return Solution(
            algorithm=self.name,
            status="optimal",
            dispatch=dispatch,
            kpis=compute_kpis(dispatch, inputs.tariffs, inputs.pv_forecast_p50),
            solve_time_s=round(time.perf_counter() - started, 6),
        )

    def metadata(self) -> dict[str, Any]:
        return {
            "description": "PV self-consumption, grid for the rest; no storage.",
            "supports_battery": False,
            "typical_solve_time_ms": 1,
        }
