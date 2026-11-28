"""Tests for plan hashing and input validation."""

from __future__ import annotations

from app.schemas.agent import PlanPayload
from app.services.agent.plan_service import hash_plan, validate_plan_inputs


class TestHashPlan:
    def test_same_payload_same_hash(self) -> None:
        a = PlanPayload(
            objective="Forecast",
            algorithm_ids=["tide"],
            kpi_ids=["mae", "rmse"],
        )
        b = PlanPayload(
            objective="Forecast",
            algorithm_ids=["tide"],
            kpi_ids=["mae", "rmse"],
        )
        assert hash_plan(a) == hash_plan(b)

    def test_different_payload_different_hash(self) -> None:
        a = PlanPayload(kpi_ids=["mae", "rmse"])
        b = PlanPayload(kpi_ids=["rmse"])
        assert hash_plan(a) != hash_plan(b)

    def test_order_independent_for_sets(self) -> None:
        """List order matters (it's part of the payload)."""
        a = PlanPayload(kpi_ids=["rmse", "mae"])
        b = PlanPayload(kpi_ids=["mae", "rmse"])
        assert hash_plan(a) != hash_plan(b)

    def test_hash_is_sha256_hex(self) -> None:
        h = hash_plan(PlanPayload())
        assert len(h) == 64
        assert all(c in "0123456789abcdef" for c in h)


class TestValidatePlanInputs:
    def test_all_required_present(self) -> None:
        cards = [
            {"field": "service", "value": "forecasting", "status": "confirmed"},
            {"field": "algorithm_ids", "value": ["tide"], "status": "confirmed"},
            {"field": "kpi_ids", "value": ["rmse"], "status": "confirmed"},
        ]
        missing = validate_plan_inputs(cards)
        assert missing == []

    def test_missing_service(self) -> None:
        cards = [
            {"field": "algorithm_ids", "value": ["tide"], "status": "confirmed"},
            {"field": "kpi_ids", "value": ["rmse"], "status": "confirmed"},
        ]
        missing = validate_plan_inputs(cards)
        assert "service" in missing

    def test_invalid_card_counts_as_missing(self) -> None:
        cards = [
            {"field": "service", "value": "forecasting", "status": "invalid"},
            {"field": "algorithm_ids", "value": ["tide"], "status": "confirmed"},
            {"field": "kpi_ids", "value": ["rmse"], "status": "confirmed"},
        ]
        missing = validate_plan_inputs(cards)
        assert "service" in missing

    def test_empty_algorithm_list_counts_as_missing(self) -> None:
        cards = [
            {"field": "service", "value": "forecasting", "status": "confirmed"},
            {"field": "algorithm_ids", "value": [], "status": "confirmed"},
            {"field": "kpi_ids", "value": ["rmse"], "status": "confirmed"},
        ]
        missing = validate_plan_inputs(cards)
        assert "algorithm_ids" in missing

    def test_none_value_counts_as_missing(self) -> None:
        cards = [
            {"field": "service", "value": None, "status": "confirmed"},
            {"field": "algorithm_ids", "value": ["tide"], "status": "confirmed"},
            {"field": "kpi_ids", "value": ["rmse"], "status": "confirmed"},
        ]
        missing = validate_plan_inputs(cards)
        assert "service" in missing
