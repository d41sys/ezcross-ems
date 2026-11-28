"""Tests for explanation provider routing."""

from app.services.explanations.registry import select_provider


class TestProviderSelection:
    def test_forecasting_without_masking(self) -> None:
        assert select_provider("forecasting") == "temporal_perturbation"

    def test_forecasting_with_masking(self) -> None:
        assert select_provider("forecasting", {"maskable_inputs"}) == "time_shap"

    def test_optimisation(self) -> None:
        assert select_provider("optimisation") == "optimization_native"

    def test_learned_control(self) -> None:
        assert select_provider("learned_control") == "learned_control"

    def test_unknown_workload_returns_none(self) -> None:
        assert select_provider("unknown") is None
