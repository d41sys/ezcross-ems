"""Algorithm registry for the optimization engine.

Phase C.1 — Abstract base class + registry with auto-discovery.
"""

from __future__ import annotations

import copy
import importlib
import logging
import math
import pkgutil
import re
import threading
from abc import ABC, abstractmethod
from collections.abc import Mapping
from typing import Any

from app.services.optimization.schemas import ProblemInputs, Solution

logger = logging.getLogger(__name__)

_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")
_ALGORITHM_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def _validate_algorithm_name(name: Any) -> str:
    """Validate an algorithm registry identifier."""
    if not isinstance(name, str):
        raise ValueError(f"Algorithm name must be a string, got {type(name).__name__}")
    if _CONTROL_CHAR_RE.search(name):
        raise ValueError("Algorithm name must not contain control characters")
    if not _ALGORITHM_NAME_RE.match(name):
        raise ValueError(f"Malformed algorithm name: {name!r}")
    return name


def _validate_metadata_value(value: Any, path: str) -> None:
    """Recursively ensure metadata values are finite and free of control-char keys."""
    if isinstance(value, bool) or value is None:
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"Metadata field '{path}' must be finite, got {value!r}")
        return
    if isinstance(value, Mapping):
        for k, v in value.items():
            if not isinstance(k, str) or not k or _CONTROL_CHAR_RE.search(k):
                raise ValueError(f"Malformed metadata key {k!r} under '{path}'")
            _validate_metadata_value(v, f"{path}.{k}")
        return
    if isinstance(value, (list, tuple)):
        for idx, item in enumerate(value):
            _validate_metadata_value(item, f"{path}[{idx}]")


def _sanitize_metadata(raw_metadata: Any, algo_name: str) -> dict[str, Any]:
    """Validate and deep-copy algorithm metadata, preserving canonical ``name``."""
    if not isinstance(raw_metadata, Mapping):
        raise ValueError(
            f"Algorithm '{algo_name}' metadata() must return a mapping, "
            f"got {type(raw_metadata).__name__}"
        )
    _validate_metadata_value(raw_metadata, algo_name)
    copied: dict[str, Any] = copy.deepcopy(dict(raw_metadata))
    copied["name"] = algo_name
    return copied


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
        self._lock = threading.RLock()

    def register(self, algo: OptimizationAlgorithm) -> None:
        """Register an algorithm instance under its name.

        Raises:
            ValueError: If ``algo`` is not an ``OptimizationAlgorithm``,
                its name is malformed, or an algorithm with the same name
                is already registered.
        """
        if not isinstance(algo, OptimizationAlgorithm):
            raise ValueError(
                "algo must be an OptimizationAlgorithm instance, "
                f"got {type(algo).__name__}"
            )
        algo_name = _validate_algorithm_name(algo.name)
        with self._lock:
            if algo_name in self._algorithms:
                raise ValueError(
                    f"Algorithm '{algo_name}' is already registered. "
                    "Use a unique name or deregister the existing entry first."
                )
            self._algorithms[algo_name] = algo

    def deregister(self, name: str) -> OptimizationAlgorithm:
        """Remove and return a registered algorithm by name.

        Raises:
            ValueError: If ``name`` is malformed.
            KeyError: If the algorithm is not registered.
        """
        valid_name = _validate_algorithm_name(name)
        with self._lock:
            try:
                return self._algorithms.pop(valid_name)
            except KeyError:
                available = ", ".join(sorted(self._algorithms))
                raise KeyError(
                    f"Algorithm '{valid_name}' not found. Available: {available}"
                ) from None

    def get(self, name: str) -> OptimizationAlgorithm:
        """Retrieve a registered algorithm by name.

        Raises:
            ValueError: If ``name`` is malformed.
            KeyError: If the algorithm has not been registered.
        """
        valid_name = _validate_algorithm_name(name)
        with self._lock:
            try:
                return self._algorithms[valid_name]
            except KeyError:
                available = ", ".join(sorted(self._algorithms))
                raise KeyError(
                    f"Algorithm '{valid_name}' not found. Available: {available}"
                ) from None

    def list_all(self) -> list[dict[str, Any]]:
        """Return defensive copies of metadata for all algorithms, sorted by name."""
        with self._lock:
            snapshot = sorted(self._algorithms.items())
        return [_sanitize_metadata(algo.metadata(), name) for name, algo in snapshot]

    def auto_discover(self) -> None:
        """Import every module in the algorithms sub-package and register
        the algorithm it exposes via the ``_ALGORITHM`` module attribute.

        Each algorithm module must define a module-level ``_ALGORITHM``
        variable pointing to a concrete ``OptimizationAlgorithm`` instance.

        Modules that cannot be imported (e.g. optional dependency missing)
        or that are already registered are skipped gracefully.
        """
        import app.services.optimization.algorithms as _pkg

        with self._lock:
            for module_info in pkgutil.iter_modules(_pkg.__path__):
                module_name = f"app.services.optimization.algorithms.{module_info.name}"
                try:
                    mod = importlib.import_module(module_name)
                except ImportError:
                    # Skip modules whose optional dependencies are not installed
                    continue
                algo: Any = getattr(mod, "_ALGORITHM", None)
                if not isinstance(algo, OptimizationAlgorithm):
                    continue
                try:
                    algo_name = _validate_algorithm_name(algo.name)
                except ValueError as exc:
                    logger.warning(
                        "Skipping algorithm from %s with invalid name: %s",
                        module_name,
                        exc,
                    )
                    continue
                if algo_name in self._algorithms:
                    # Already registered — idempotent
                    continue
                self._algorithms[algo_name] = algo


# Module-level singleton — endpoints import this directly.
registry = AlgorithmRegistry()
