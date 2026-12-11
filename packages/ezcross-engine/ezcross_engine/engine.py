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
import inspect
import warnings
from collections.abc import Mapping
from types import MappingProxyType

from ezcross_engine.algorithms.base import OptimizationAlgorithm
from ezcross_engine.algorithms.rule_based import RuleBasedDispatch
from ezcross_engine.data import ForecastBundle
from ezcross_engine.district import District
from ezcross_engine.results import OptimisationStatus, Solution
from ezcross_engine.scenario import Scenario

# String → module.ClassName mapping for all built-in algorithms (read-only)
_ALGORITHM_CLASS_MAP: Mapping[str, str] = MappingProxyType(
    {
        "rule_based": "ezcross_engine.algorithms.rule_based.RuleBasedDispatch",
        "ai_dispatch": "ezcross_engine.algorithms.ai_dispatch.SimpleAIDispatch",
        "milp": "ezcross_engine.algorithms.milp.MILPDispatch",
        "mpc": "ezcross_engine.algorithms.mpc.MPCDispatch",
        "district_milp": "ezcross_engine.algorithms.district_milp.DistrictMILP",
        "day_ahead_aggregator": (
            "ezcross_engine.algorithms.day_ahead_aggregator.DayAheadAggregator"
        ),
        "qmix": "ezcross_engine.algorithms.qmix.QMIX",
    }
)

# Operational / solver exceptions eligible for fallback to rule_based.
# Programming errors (TypeError, AttributeError, NameError, RecursionError) and
# NotImplementedError are intentionally NOT caught here.
_FALLBACK_EXCEPTIONS: tuple[type[Exception], ...] = (
    ValueError,
    RuntimeError,
    ArithmeticError,
    LookupError,
    ImportError,
    OSError,
)


def _is_valid_dotted_path(module_path: str, class_name: str) -> bool:
    if not module_path or not class_name:
        return False
    if not class_name.isidentifier():
        return False
    return all(part.isidentifier() for part in module_path.split("."))


def _load_algorithm(name: str) -> OptimizationAlgorithm:
    """Load an algorithm by slug or dotted class path.

    Follows CityLearn's importlib string-loading pattern for reward functions.

    Parameters
    ----------
    name:
        Built-in slug (``"rule_based"``, ``"milp"``, ``"mpc"``) or a fully
        qualified class path (``"mypackage.algos.CustomDispatch"``).
    """
    if not isinstance(name, str):
        raise TypeError(f"algorithm name must be a str, got {type(name).__name__}")
    cleaned = name.strip()
    if not cleaned:
        raise ValueError(
            f"Unknown algorithm {name!r}. Built-ins: {list(_ALGORITHM_CLASS_MAP)}. "
            "Or pass a fully qualified class path: 'mypackage.algos.MyAlgo'."
        )

    class_path = _ALGORITHM_CLASS_MAP.get(cleaned, cleaned)
    module_path, sep, class_name = class_path.rpartition(".")
    if not sep or not _is_valid_dotted_path(module_path, class_name):
        raise ValueError(
            f"Unknown algorithm {name!r}. Built-ins: {list(_ALGORITHM_CLASS_MAP)}. "
            "Or pass a fully qualified class path: 'mypackage.algos.MyAlgo'."
        )

    module = importlib.import_module(module_path)
    cls_obj: object = getattr(module, class_name, None)
    if cls_obj is None:
        raise ValueError(
            f"Algorithm class {class_name!r} not found in module {module_path!r}."
        )
    if (
        not isinstance(cls_obj, type)
        or not issubclass(cls_obj, OptimizationAlgorithm)
        or inspect.isabstract(cls_obj)
    ):
        raise TypeError(
            f"Resolved object {class_path!r} is not a concrete "
            "OptimizationAlgorithm subclass."
        )
    return cls_obj()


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
    scenario:
        Immutable scenario or legacy district description.
    forecast:
        Forecast bundle covering the full horizon (legacy call style with District).
    algorithm:
        Algorithm to use. Either:
        * A slug string: ``"rule_based"`` | ``"milp"`` | ``"mpc"``.
        * A fully-qualified class path: ``"mypackage.algos.MyAlgo"``.
        * A pre-instantiated ``OptimizationAlgorithm`` object.
        Defaults to ``"rule_based"`` (always available, no extras required).
    fallback_on_error:
        If True and the requested algorithm raises an operational error (e.g.
        solver infeasibility), automatically retry with ``RuleBasedDispatch``.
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
    if not isinstance(scenario, (Scenario, District)):
        raise TypeError(
            f"scenario must be a Scenario or District, got {type(scenario).__name__}"
        )
    if forecast is not None and not isinstance(forecast, ForecastBundle):
        raise TypeError(
            f"forecast must be a ForecastBundle or None, got {type(forecast).__name__}"
        )
    if not isinstance(fallback_on_error, bool):
        raise TypeError(
            f"fallback_on_error must be a bool, got {type(fallback_on_error).__name__}"
        )
    if isinstance(scenario, District) and forecast is None:
        raise TypeError(
            "forecast is required when run_optimization() is called with a District"
        )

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

    # Run with optional fallback on operational/solver errors
    try:
        solution = algo.solve(scenario, forecast)
    except (NotImplementedError, RecursionError):
        raise
    except _FALLBACK_EXCEPTIONS as exc:
        if not fallback_on_error or isinstance(algo, RuleBasedDispatch):
            raise
        fallback = RuleBasedDispatch()
        fallback_solution = fallback.solve(scenario, forecast)
        return fallback_solution.model_copy(
            update={
                "status": OptimisationStatus.FALLBACK,
                "metadata": fallback_solution.metadata.model_copy(
                    update={
                        "name": algo.name,
                        "extra_info": {
                            **fallback_solution.metadata.extra_info,
                            "fallback_reason": str(exc),
                            "original_algorithm": algo.name,
                            "fallback_algorithm": "rule_based",
                        },
                    }
                ),
            }
        )

    if not isinstance(solution, Solution):
        raise TypeError(
            f"Algorithm {algo.name!r} returned {type(solution).__name__}, "
            "expected Solution."
        )
    return solution
