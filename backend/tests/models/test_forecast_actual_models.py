"""Tests for the ForecastActual model defaults."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import ExperimentStatus
from app.models.experiment import Experiment
from app.models.forecast_actual import ForecastActual
from app.models.user import User


async def test_created_at_default_is_current_utc_on_non_utc_host(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    # asyncpg reads a naive datetime as host-local time when writing a
    # timestamptz, so a naive utcnow() default lands shifted by the host's
    # UTC offset. Asia/Tokyo (+9, no DST) makes that shift unmistakable.
    monkeypatch.setenv("TZ", "Asia/Tokyo")
    time.tzset()
    try:
        user = User(email="fa@example.com", name="Test", password_hash="fake")
        db.add(user)
        await db.flush()
        exp = Experiment(
            name="Exp",
            engine_id="ezcross",
            service="forecasting",
            created_by=user.id,
            status=ExperimentStatus.COMPLETED,
        )
        db.add(exp)
        await db.flush()
        now = datetime.now(UTC)
        actual = ForecastActual(
            experiment_id=exp.id,
            forecast_time=now,
            valid_time=now,
            predicted_value=1.0,
            actual_value=1.0,
            error=0.0,
            model_id="tide",
        )
        db.add(actual)
        await db.flush()
        await db.refresh(actual, ["created_at"])
    finally:
        monkeypatch.undo()
        time.tzset()

    assert abs(actual.created_at - now) < timedelta(minutes=1)
