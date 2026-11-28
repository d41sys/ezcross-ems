"""Example optimisation algorithm for ``ezcross-engine``: import-capped dispatch.

Serves each step from PV first, then the grid up to ``import_cap_kw`` (a
``Scenario.overrides`` entry, default the district grid limit). Demand above
the cap is reported as unserved and the run is marked infeasible. No battery,
so it is a baseline, not a useful optimiser.

Guide: docs/guides/algorithm-integration.md (section "Optimisation algorithm").
"""

from __future__ import annotations

import time

import xarray as xr
from ezcross_engine.algorithms.base import OptimizationAlgorithm
from ezcross_engine.data import ForecastBundle
from ezcross_engine.district import District
from ezcross_engine.results import AlgorithmMetadata, KPIs, OptimisationStatus, Solution
from ezcross_engine.scenario import Scenario

NAME = "import_cap"
CAP_KEY = "import_cap_kw"
_UNSERVED_TOLERANCE_KW = 1e-6


class ImportCapDispatch(OptimizationAlgorithm):
    """Stateless: every input comes from ``solve()`` arguments."""

    @property
    def name(self) -> str:
        return NAME

    def solve(
        self,
        district: District | Scenario,
        forecast: ForecastBundle | None = None,
    ) -> Solution:
        if not isinstance(district, Scenario):
            raise TypeError(f"{NAME} needs a Scenario, got {type(district).__name__}")
        started = time.perf_counter()
        sliced = district.slice_forecasts()
        cap_kw = float(district.overrides.get(CAP_KEY, district.district.grid_limit_kw))
        if cap_kw <= 0:
            raise ValueError(f"{CAP_KEY} must be positive, got {cap_kw}")
        dt_hours = sliced.demand.cadence_minutes / 60.0
        demand = sliced.demand.values
        pv = sliced.pv.values
        import_price = (
            sliced.price.values if sliced.price is not None else (0.1,) * len(demand)
        )
        export_price = (
            sliced.pricing_export.values
            if sliced.pricing_export is not None
            else (0.05,) * len(demand)
        )

        grid_import: list[float] = []
        grid_export: list[float] = []
        unserved: list[float] = []
        for demand_kw, pv_kw in zip(demand, pv, strict=True):
            net_kw = demand_kw - pv_kw
            imported = min(max(0.0, net_kw), cap_kw)
            grid_import.append(imported)
            grid_export.append(max(0.0, -net_kw))
            unserved.append(max(0.0, net_kw - imported))

        total_pv = sum(pv) * dt_hours
        total_demand = sum(demand) * dt_hours
        total_export = sum(grid_export) * dt_hours
        pv_used = max(0.0, total_pv - total_export)
        kpis = KPIs(
            total_cost_eur=sum(
                (i * p - e * q) * dt_hours
                for i, e, p, q in zip(
                    grid_import, grid_export, import_price, export_price, strict=True
                )
            ),
            peak_import_kw=max(grid_import, default=0.0),
            grid_import_kwh=sum(grid_import) * dt_hours,
            grid_export_kwh=total_export,
            pv_generation_kwh=total_pv,
            self_consumption_pct=min(100.0, pv_used / total_pv * 100.0)
            if total_pv > 0
            else 0.0,
            self_sufficiency_pct=min(100.0, pv_used / total_demand * 100.0)
            if total_demand > 0
            else 0.0,
        )
        sequences = xr.Dataset(
            data_vars={
                "demand_kw": ("time", list(demand)),
                "pv_kw": ("time", list(pv)),
                "grid_import_kw": ("time", grid_import),
                "grid_export_kw": ("time", grid_export),
                "unserved_kw": ("time", unserved),
            },
            coords={"time": list(sliced.demand.timestamps)},
        )
        infeasible = any(value > _UNSERVED_TOLERANCE_KW for value in unserved)
        return Solution(
            status=(
                OptimisationStatus.INFEASIBLE
                if infeasible
                else OptimisationStatus.FEASIBLE
            ),
            sequences=sequences,
            scalars=kpis.model_dump(),
            metadata=AlgorithmMetadata(
                name=NAME,
                description="PV first, then grid import up to a cap.",
                solver="none",
                extra_info={
                    "solve_time_s": round(time.perf_counter() - started, 4),
                    CAP_KEY: cap_kw,
                    "unserved_energy_kwh": sum(unserved) * dt_hours,
                },
            ),
        )

    def metadata(self) -> AlgorithmMetadata:
        return AlgorithmMetadata(
            name=NAME,
            description="PV first, then grid import up to a cap.",
            solver="none",
        )
