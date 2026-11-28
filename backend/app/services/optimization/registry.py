"""Algorithm registry for the optimization engine.

Phase C.1 — Abstract base class + registry with auto-discovery.
"""

from __future__ import annotations

import importlib
import pkgutil
from abc import ABC, abstractmethod
from typing import Any

from app.services.optimization.schemas import ProblemInputs, Solution


class OptimizationAlgorithm(ABC):
    """Abstract base class that all optimization algorithms must implement."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Unique algorithm identifier, e.g. 'rule_based', 'milp', 'mpc'."""

    @abstractmethod
    def solve(self, inputs: ProblemInputs) -> Solution:
        """Run the algorithm and return a complete solution.

        Args:
            inputs: Fully validated problem specification.

        Returns:
            Solution with dispatch schedule, KPIs, and metadata.
        """

    @abstractmethod
    def metadata(self) -> dict[str, Any]:
        """Describe algorithm capabilities and parameters.

        Returns a dict that is safe to serialise as JSON, e.g.::

            {
                "description": "...",
                "supports_battery": True,
                "typical_solve_time_ms": 10,
            }
        """


class AlgorithmRegistry:
    """Central store for registered optimization algorithms.

    Usage::

        registry = AlgorithmRegistry()
        registry.auto_discover()         # load all built-in algorithms
        algo = registry.get("milp")
        solution = algo.solve(inputs)
    """

    def __init__(self) -> None:
        self._algorithms: dict[str, OptimizationAlgorithm] = {}

    def register(self, algo: OptimizationAlgorithm) -> None:
        """Register an algorithm instance under its name.

        Raises:
            ValueError: If an algorithm with the same name is already registered.
        """
        if algo.name in self._algorithms:
            raise ValueError(
                f"Algorithm '{algo.name}' is already registered. "
                "Use a unique name or deregister the existing entry first."
            )
        self._algorithms[algo.name] = algo

    def get(self, name: str) -> OptimizationAlgorithm:
        """Retrieve a registered algorithm by name.

        Raises:
            KeyError: If the algorithm has not been registered.
        """
        try:
            return self._algorithms[name]
        except KeyError:
            available = ", ".join(sorted(self._algorithms))
            raise KeyError(
                f"Algorithm '{name}' not found. Available: {available}"
            ) from None

    def list_all(self) -> list[dict[str, Any]]:
        """Return metadata for all registered algorithms, sorted by name."""
        return [
            {"name": name, **algo.metadata()}
            for name, algo in sorted(self._algorithms.items())
        ]

    def auto_discover(self) -> None:
        """Import every module in the algorithms sub-package and register
        the algorithm it exposes via the ``_ALGORITHM`` module attribute.

        Each algorithm module must define a module-level ``_ALGORITHM``
        variable pointing to a concrete ``OptimizationAlgorithm`` instance.

        Modules that cannot be imported (e.g. optional dependency missing)
        or that are already registered are skipped gracefully.
        """
        import app.services.optimization.algorithms as _pkg

        for module_info in pkgutil.iter_modules(_pkg.__path__):
            module_name = f"app.services.optimization.algorithms.{module_info.name}"
            try:
                mod = importlib.import_module(module_name)
            except ImportError:
                # Skip modules whose optional dependencies are not installed
                continue
            algo: OptimizationAlgorithm | None = getattr(mod, "_ALGORITHM", None)
            if algo is None or not isinstance(algo, OptimizationAlgorithm):
                continue
            if algo.name in self._algorithms:
                # Already registered — idempotent
                continue
            self._algorithms[algo.name] = algo


# Module-level singleton — endpoints import this directly.
registry = AlgorithmRegistry()
