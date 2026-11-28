"""Tests for bounded specialist delegation."""

from __future__ import annotations

from app.services.agent.specialists import (
    MAX_CONCURRENT_SPECIALISTS,
    MAX_DELEGATION_DEPTH,
    SPECIALIST_CATALOGUE,
    get_specialist,
    validate_delegation,
)


class TestSpecialistCatalogue:
    def test_all_expected_types_registered(self) -> None:
        expected = {
            "environment_validation",
            "dataset_role_validation",
            "forecast_model_selection",
            "optimization_setup_validation",
            "result_analysis",
            "explanation_method_selection",
            "counterfactual_proposal",
        }
        assert set(SPECIALIST_CATALOGUE.keys()) == expected

    def test_each_specialist_has_profile(self) -> None:
        for name, spec in SPECIALIST_CATALOGUE.items():
            assert spec.profile == "specialist", f"{name} has wrong profile"
            assert spec.purpose, f"{name} has empty purpose"

    def test_get_specialist_returns_definition(self) -> None:
        spec = get_specialist("environment_validation")
        assert spec is not None
        assert spec.name == "environment_validation"

    def test_get_unknown_returns_none(self) -> None:
        assert get_specialist("drop_database") is None

    def test_blocks_parent_flags(self) -> None:
        assert SPECIALIST_CATALOGUE["environment_validation"].blocks_parent is True
        assert SPECIALIST_CATALOGUE["result_analysis"].blocks_parent is False


class TestDelegationValidation:
    def test_unknown_specialist_rejected(self) -> None:
        err = validate_delegation("unknown", 0, 0, 0)
        assert err is not None
        assert "Unknown specialist" in err

    def test_depth_exceeded_rejected(self) -> None:
        err = validate_delegation("result_analysis", MAX_DELEGATION_DEPTH, 0, 0)
        assert err is not None
        assert "depth" in err

    def test_concurrent_limit_rejected(self) -> None:
        err = validate_delegation("result_analysis", 0, MAX_CONCURRENT_SPECIALISTS, 0)
        assert err is not None
        assert "concurrent" in err

    def test_total_limit_rejected(self) -> None:
        err = validate_delegation("result_analysis", 0, 0, 10)
        assert err is not None
        assert "per run" in err

    def test_valid_delegation_allowed(self) -> None:
        err = validate_delegation("result_analysis", 0, 1, 2)
        assert err is None
