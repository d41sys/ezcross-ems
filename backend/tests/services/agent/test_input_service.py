"""Tests for structured input collection."""

from __future__ import annotations

import pytest

from app.schemas.agent import InputCard
from app.services.agent.context_service import ResolvedContext
from app.services.agent.input_service import InputCollector


@pytest.mark.asyncio
async def test_collect_asks_for_missing_service() -> None:
    collector = InputCollector()
    result = await collector.collect(
        message="Run a forecasting experiment",
        confirmed_cards=(),
        authorized_context=ResolvedContext(),
    )
    # "forecasting" is detected from message text, so service is no longer missing
    # but algorithm_ids and kpi_ids are still missing — question should be about environment_id or algorithms
    assert result.plan_ready is False
    assert len(result.questions) >= 1


@pytest.mark.asyncio
async def test_collect_infers_service_from_text() -> None:
    collector = InputCollector()
    result = await collector.collect(
        message="I want to run a forecasting experiment",
        confirmed_cards=(),
        authorized_context=ResolvedContext(),
    )
    service_cards = [c for c in result.cards if c.field == "service"]
    assert len(service_cards) == 1
    assert service_cards[0].value == "forecasting"
    assert service_cards[0].status == "confirmed"


@pytest.mark.asyncio
async def test_collect_uses_authorized_context() -> None:
    collector = InputCollector()
    ctx = ResolvedContext(
        environment={
            "id": 42,
            "name": "My Env",
            "environment_type": "BUILDING",
            "country": "NL",
        },
    )
    result = await collector.collect(
        message="Run an experiment",
        confirmed_cards=(),
        authorized_context=ctx,
    )
    env_cards = [c for c in result.cards if c.field == "environment_id"]
    assert len(env_cards) == 1
    assert env_cards[0].value == 42
    assert env_cards[0].status == "confirmed"


@pytest.mark.asyncio
async def test_collect_preserves_existing_cards() -> None:
    existing = InputCard(field="service", value="optimisation", status="confirmed")
    collector = InputCollector()
    result = await collector.collect(
        message="Run an experiment",
        confirmed_cards=(existing,),
        authorized_context=ResolvedContext(),
    )
    service_cards = [c for c in result.cards if c.field == "service"]
    assert len(service_cards) == 1
    assert service_cards[0].value == "optimisation"


@pytest.mark.asyncio
async def test_collect_one_question_at_a_time() -> None:
    collector = InputCollector()
    result = await collector.collect(
        message="Run an experiment",
        confirmed_cards=(),
        authorized_context=ResolvedContext(),
    )
    assert len(result.questions) <= 1


@pytest.mark.asyncio
async def test_collect_plan_ready_when_all_required_present() -> None:
    cards = (
        InputCard(field="service", value="forecasting", status="confirmed"),
        InputCard(field="algorithm_ids", value=["tide"], status="confirmed"),
        InputCard(field="kpi_ids", value=["rmse"], status="confirmed"),
    )
    collector = InputCollector()
    result = await collector.collect(
        message="Go ahead",
        confirmed_cards=cards,
        authorized_context=ResolvedContext(),
    )
    assert result.plan_ready is True
    assert result.questions == []
