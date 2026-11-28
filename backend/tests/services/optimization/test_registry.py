"""Tests for the algorithm registry (Phase C.1)."""

import pytest

from app.services.optimization.registry import (
    AlgorithmRegistry,
    OptimizationAlgorithm,
)
from app.services.optimization.schemas import ProblemInputs, Solution

# ── Minimal stub algorithm for registry tests ──────────────────────────────────


class _StubAlgo(OptimizationAlgorithm):
    def __init__(self, algo_name: str) -> None:
        self._name = algo_name

    @property
    def name(self) -> str:
        return self._name

    def solve(self, inputs: ProblemInputs) -> Solution:  # pragma: no cover
        raise NotImplementedError

    def metadata(self) -> dict:  # type: ignore[override]
        return {"description": f"Stub algorithm {self._name}"}


class TestAlgorithmRegistry:
    def _registry(self) -> AlgorithmRegistry:
        return AlgorithmRegistry()

    def test_register_and_get(self) -> None:
        reg = self._registry()
        algo = _StubAlgo("test_algo")
        reg.register(algo)
        assert reg.get("test_algo") is algo

    def test_duplicate_register_raises(self) -> None:
        reg = self._registry()
        reg.register(_StubAlgo("dup"))
        with pytest.raises(ValueError, match="already registered"):
            reg.register(_StubAlgo("dup"))

    def test_get_missing_raises_key_error(self) -> None:
        reg = self._registry()
        with pytest.raises(KeyError):
            reg.get("nonexistent")

    def test_list_all_empty(self) -> None:
        reg = self._registry()
        assert reg.list_all() == []

    def test_list_all_returns_metadata(self) -> None:
        reg = self._registry()
        reg.register(_StubAlgo("alpha"))
        reg.register(_StubAlgo("beta"))
        result = reg.list_all()
        assert len(result) == 2
        # Sorted by name
        assert result[0]["name"] == "alpha"
        assert result[1]["name"] == "beta"

    def test_list_all_includes_name_and_description(self) -> None:
        reg = self._registry()
        reg.register(_StubAlgo("my_algo"))
        entry = reg.list_all()[0]
        assert entry["name"] == "my_algo"
        assert "description" in entry

    def test_auto_discover_registers_builtin_algorithms(self) -> None:
        reg = AlgorithmRegistry()
        reg.auto_discover()
        names = {entry["name"] for entry in reg.list_all()}
        assert "rule_based" in names
        assert "milp" in names
        assert "mpc" in names

    def test_auto_discover_idempotent_on_fresh_registry(self) -> None:
        """auto_discover on a fresh registry should register each algorithm once."""
        reg = AlgorithmRegistry()
        reg.auto_discover()
        count_first = len(reg.list_all())
        # Cannot call auto_discover again on same registry because names are already
        # registered — but on a fresh one it should always give the same count.
        reg2 = AlgorithmRegistry()
        reg2.auto_discover()
        assert len(reg2.list_all()) == count_first
