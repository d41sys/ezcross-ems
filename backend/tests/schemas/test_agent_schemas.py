"""Tests for agent Pydantic schemas — validation and rejection rules."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.schemas.agent import (
    InputCard,
    PlanApproveRequest,
    PlanPayload,
)


class TestInputCard:
    def test_confirmed_card(self) -> None:
        card = InputCard(field="service", value="forecasting", status="confirmed")
        assert card.field == "service"

    def test_empty_field_rejected(self) -> None:
        with pytest.raises(ValidationError):
            InputCard(field="", value="x")

    def test_invalid_status_rejected(self) -> None:
        with pytest.raises(ValidationError):
            InputCard(field="f", value="x", status="bogus")  # type: ignore[arg-type]


class TestPlanPayload:
    def test_defaults(self) -> None:
        payload = PlanPayload()
        assert payload.service == "forecasting"
        assert payload.algorithm_ids == []
        assert payload.kpi_ids == []

    def test_valid_payload(self) -> None:
        payload = PlanPayload(
            objective="Forecast load",
            service="forecasting",
            algorithm_ids=["tide"],
            kpi_ids=["rmse"],
            horizon_days=30,
        )
        assert payload.algorithm_ids == ["tide"]

    def test_empty_algorithm_ids_allowed(self) -> None:
        """Empty list is allowed at schema level — plan_service validates."""
        payload = PlanPayload(algorithm_ids=[])
        assert payload.algorithm_ids == []


class TestPlanApproveRequest:
    def test_empty_hash_rejected(self) -> None:
        with pytest.raises(ValidationError):
            PlanApproveRequest(plan_version=1, plan_hash="")

    def test_non_positive_version_rejected(self) -> None:
        with pytest.raises(ValidationError):
            PlanApproveRequest(plan_version=0, plan_hash="h")
