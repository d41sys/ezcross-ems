"""
Top-level optimisation entrypoint.

    from ezcross_engine import run_optimization

This is the single function the FastAPI backend (and any other consumer)
calls. It handles:
  * Algorithm selection (string slug or direct instance).
  * importlib-based string loading (CityLearn reward_function pattern).
  * Fallback from MILP/MPC to rule_based on failure.
"""

from __future__ import annotations

import importlib
import warnings
from typing import TYPE_CHECKING

from ezcross_engine.algorithms.base import OptimizationAlgorithm
from ezcross_engine.algorithms.rule_based import RuleBasedDispatch

if TYPE_CHECKING:
    from ezcross_engine.data import ForecastBundle
    from ezcross_engine.district import District
    from ezcross_engine.results import Solution
    from ezcross_engine.scenario import Scenario

# String → module.ClassName mapping for all built-in algorithms
_ALGORITHM_CLASS_MAP: dict[str, str] = {
    "rule_based": "ezcross_engine.algorithms.rule_based.RuleBasedDispatch",
    "ai_dispatch": "ezcross_engine.algorithms.ai_dispatch.SimpleAIDispatch",
    "milp":       "ezcross_engine.algorithms.milp.MILPDispatch",
    "mpc":        "ezcross_engine.algorithms.mpc.MPCDispatch",
    "district_milp": "ezcross_engine.algorithms.district_milp.DistrictMILP",
    "day_ahead_aggregator": "ezcross_engine.algorithms.day_ahead_aggregator.DayAheadAggregator",
    "qmix":       "ezcross_engine.algorithms.qmix.QMIX",
}


def _load_algorithm(name: str) -> OptimizationAlgorithm:
    """Load an algorithm by slug or dotted class path.

    Follows CityLearn's importlib string-loading pattern for reward functions.

    Parameters
    ----------
    name:
        Built-in slug (``"rule_based"``, ``"milp"``, ``"mpc"``) or a fully
        qualified class path (``"mypackage.algos.CustomDispatch"``).
    """
    class_path = _ALGORITHM_CLASS_MAP.get(name, name)
    module_path, _, class_name = class_path.rpartition(".")
    if not module_path:
        raise ValueError(
            f"Unknown algorithm {name!r}. Built-ins: {list(_ALGORITHM_CLASS_MAP)}. "
            "Or pass a fully qualified class path: 'mypackage.algos.MyAlgo'."
        )
    module = importlib.import_module(module_path)
    cls: type[OptimizationAlgorithm] = getattr(module, class_name)
    return cls()


def run_optimization(
    scenario: Scenario | District,
    forecast: ForecastBundle | None = None,
    *,
    algorithm: str | OptimizationAlgorithm = "rule_based",
    fallback_on_error: bool = True,
) -> Solution:
    """Run energy dispatch optimisation for a district.

    This is the primary entrypoint for all consumers of ``ezcross-engine``.

    Parameters
    ----------
    district:
        Immutable district description (buildings, devices, grid limits).
    forecast:
        Forecast bundle covering the full horizon.
    algorithm:
        Algorithm to use. Either:
        * A slug string: ``"rule_based"`` | ``"milp"`` | ``"mpc"``.
        * A fully-qualified class path: ``"mypackage.algos.MyAlgo"``.
        * A pre-instantiated ``OptimizationAlgorithm`` object.
        Defaults to ``"rule_based"`` (always available, no extras required).
    fallback_on_error:
        If True and the requested algorithm raises an error (e.g. solver
        infeasibility), automatically retry with ``RuleBasedDispatch``.
        The returned ``Solution.status`` will be ``"fallback"``.

    Returns
    -------
    Solution
        Immutable optimisation result.

    Examples
    --------
    Basic usage::

        from ezcross_engine import run_optimization, District, Building
        from ezcross_engine.data import EnergyProfile, ForecastBundle

        building = Building(
            energy_profile=EnergyProfile(values=tuple([5.0] * 24)),
        )
        district = District(buildings=(building,))
        forecast = ForecastBundle(
            pv_p10=tuple([0.0]*24), pv_p50=tuple([2.0]*24), pv_p90=tuple([4.0]*24),
            demand=tuple([5.0]*24),
        )
        solution = run_optimization(district, forecast, algorithm="rule_based")

    Use MILP (requires ``pip install ezcross-engine[milp]``)::

        solution = run_optimization(district, forecast, algorithm="milp")

    Custom algorithm::

        solution = run_optimization(district, forecast, algorithm=MyCustomDispatch())
    """
    if forecast is not None:
        warnings.warn(
            "run_optimization(district, forecast, ...) is deprecated; "
            "pass a Scenario instead.",
            DeprecationWarning,
            stacklevel=2,
        )

    if isinstance(algorithm, str):
        algo = _load_algorithm(algorithm)
    elif isinstance(algorithm, OptimizationAlgorithm):
        algo = algorithm
    else:
        raise TypeError(
            f"algorithm must be a str or OptimizationAlgorithm, got {type(algorithm)}"
        )

    # Run with optional fallback
    try:
        return algo.solve(scenario, forecast)
    except NotImplementedError:
        raise
    except Exception as exc:
        if not fallback_on_error or isinstance(algo, RuleBasedDispatch):
            raise
        # Fallback to rule-based and tag solution as FALLBACK status
        from ezcross_engine.results import OptimisationStatus

        fallback = RuleBasedDispatch()
        solution = fallback.solve(scenario, forecast)
        # Return new Solution with FALLBACK status and error info
        return solution.model_copy(
            update={
                "status": OptimisationStatus.FALLBACK,
                "metadata": solution.metadata.model_copy(
                    update={
                        "name": algo.name,
                        "extra_info": {
                            **solution.metadata.extra_info,
                            "fallback_reason": str(exc),
                            "original_algorithm": algo.name,
                            "fallback_algorithm": "rule_based",
                        },
                    }
                ),
            }
        )
