"""
OptimizationAlgorithm — abstract base class for all dispatch algorithms.

Design follows darts' ForecastingModel(ABC) pattern:
* ``solve()`` and ``metadata()`` are abstract — each algorithm implements them.
* ``backtest()`` and ``compare()`` are concrete template methods that call
  ``solve()`` under the hood, so they "work for free" on any subclass.

All algorithms must be stateless between calls — ``solve()`` is a pure
function mapping (District, ForecastBundle) → Solution. No instance state
is mutated across calls.
"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ezcross_engine.data import ForecastBundle
    from ezcross_engine.district import District
    from ezcross_engine.results import AlgorithmMetadata, Solution
    from ezcross_engine.scenario import Scenario


class OptimizationAlgorithm(ABC):
    """Abstract base for energy dispatch optimisation algorithms.

    Subclasses must implement :meth:`solve` and :meth:`metadata`.

    Template methods :meth:`backtest` and :meth:`compare` are provided as
    convenience wrappers — they call :meth:`solve` internally and require no
    override unless the subclass can do something more efficient.

    Example
    -------
    Implement a custom algorithm::

        from ezcross_engine.algorithms.base import OptimizationAlgorithm
        from ezcross_engine.results import AlgorithmMetadata, Solution

        class MyGreedyDispatch(OptimizationAlgorithm):
            @property
            def name(self) -> str:
                return "my_greedy"

            def solve(self, district, forecast) -> Solution:
                ...  # your logic

            def metadata(self) -> AlgorithmMetadata:
                return AlgorithmMetadata(name=self.name, description="My greedy algo")

    Register it with the engine::

        from ezcross_engine import registry
        registry.register(MyGreedyDispatch())
    """

    # ── Abstract interface ────────────────────────────────────────────────────

    @property
    @abstractmethod
    def name(self) -> str:
        """Unique slug identifying this algorithm (e.g. ``"rule_based"``).

        Used as the key for registry lookup and stored in ``Solution.algorithm``.
        """

    @abstractmethod
    def solve(
        self,
        district: District | Scenario,
        forecast: ForecastBundle | None = None,
    ) -> Solution:
        """Run the optimisation and return a Solution.

        Parameters
        ----------
        district:
            Immutable district description including buildings, devices,
            grid limits, and optional shared weather/pricing/carbon data.
        forecast:
            Forecast bundle for the optimisation horizon.

        Returns
        -------
        Solution
            Immutable result containing hourly dispatch, KPIs, and metadata.
            Status is ``OPTIMAL`` or ``FEASIBLE`` on success, ``INFEASIBLE`` or
            ``ERROR`` on failure.

        Notes
        -----
        Implementations must NOT mutate ``district`` or ``forecast``.
        Always return a new ``Solution`` instance.
        """

    @abstractmethod
    def metadata(self) -> AlgorithmMetadata:
        """Return static metadata describing this algorithm."""

    # ── Template methods (concrete, call solve internally) ────────────────────

    def backtest(
        self,
        district: District | Scenario,
        forecasts: list[ForecastBundle],
    ) -> list[Solution]:
        """Run ``solve()`` on each forecast window and collect results.

        Mirrors darts' ``historical_forecasts()`` — a free template method
        that any subclass inherits.

        Parameters
        ----------
        district:
            District to optimise.
        forecasts:
            List of forecast bundles, one per backtest period.

        Returns
        -------
        list[Solution]
            One Solution per forecast window, in order.
        """
        return [self.solve(district, fc) for fc in forecasts]

    def compare(
        self,
        other: OptimizationAlgorithm,
        district: District | Scenario,
        forecast: ForecastBundle | None = None,
    ) -> dict[str, Any]:
        """Solve with both algorithms and return a side-by-side KPI comparison.

        Parameters
        ----------
        other:
            The algorithm to compare against.
        district:
            Shared district input.
        forecast:
            Shared forecast input.

        Returns
        -------
        dict
            ``{"self": Solution, "other": Solution, "delta_cost_eur": float, ...}``
        """
        t0 = time.perf_counter()
        sol_self = self.solve(district, forecast)
        t1 = time.perf_counter()
        sol_other = other.solve(district, forecast)
        t2 = time.perf_counter()

        return {
            "self": sol_self,
            "other": sol_other,
            "self_algorithm": self.name,
            "other_algorithm": other.name,
            "delta_cost_eur": sol_self.kpis.total_cost_eur - sol_other.kpis.total_cost_eur,
            "delta_co2_kg": sol_self.kpis.co2_kg - sol_other.kpis.co2_kg,
            "self_solve_time_s": round(t1 - t0, 4),
            "other_solve_time_s": round(t2 - t1, 4),
        }

    def __repr__(self) -> str:
        return f"{self.__class__.__name__}(name={self.name!r})"
