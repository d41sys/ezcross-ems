"""Tests for authorized context resolution."""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import ExperimentStatus
from app.models.environment import Environment
from app.models.experiment import Experiment
from app.models.user import User
from app.services.agent.context_service import resolve_context


async def _create_user(db: AsyncSession, email: str) -> User:
    user = User(email=email, name="Test", password_hash="fake")
    db.add(user)
    await db.flush()
    return user


async def _create_environment(db: AsyncSession, owner: User) -> Environment:
    env = Environment(
        name="Test Env",
        environment_type="BUILDING",
        country="NL",
        latitude=52.37,
        longitude=4.89,
        user_id=owner.id,
    )
    db.add(env)
    await db.flush()
    return env


@pytest.mark.asyncio
async def test_resolve_owned_environment(db: AsyncSession) -> None:
    owner = await _create_user(db, "owner@test.com")
    env = await _create_environment(db, owner)

    ctx = await resolve_context(db, owner.id, environment_id=env.id)
    assert ctx.environment is not None
    assert ctx.environment["id"] == env.id
    assert ctx.environment["name"] == "Test Env"


@pytest.mark.asyncio
async def test_resolve_foreign_environment_omitted(db: AsyncSession) -> None:
    owner = await _create_user(db, "owner@test.com")
    intruder = await _create_user(db, "intruder@test.com")
    env = await _create_environment(db, owner)

    ctx = await resolve_context(db, intruder.id, environment_id=env.id)
    assert ctx.environment is None


@pytest.mark.asyncio
async def test_resolve_nonexistent_environment_omitted(db: AsyncSession) -> None:
    owner = await _create_user(db, "owner@test.com")
    ctx = await resolve_context(db, owner.id, environment_id=99999)
    assert ctx.environment is None


@pytest.mark.asyncio
async def test_resolve_owned_experiment(db: AsyncSession) -> None:
    owner = await _create_user(db, "owner@test.com")
    exp = Experiment(
        name="Test Exp",
        environment_id=None,
        engine_id="ezcross",
        service="forecasting",
        created_by=owner.id,
        algorithm_ids=["tide"],
        kpi_ids=["rmse"],
        status=ExperimentStatus.COMPLETED,
    )
    db.add(exp)
    await db.flush()

    ctx = await resolve_context(db, owner.id, experiment_id=exp.id)
    assert ctx.experiment is not None
    assert ctx.experiment["id"] == exp.id
    assert ctx.experiment["service"] == "forecasting"


@pytest.mark.asyncio
async def test_resolve_foreign_experiment_omitted(db: AsyncSession) -> None:
    owner = await _create_user(db, "owner@test.com")
    intruder = await _create_user(db, "intruder@test.com")
    exp = Experiment(
        name="Test Exp",
        environment_id=None,
        engine_id="ezcross",
        service="forecasting",
        created_by=owner.id,
        algorithm_ids=["tide"],
        kpi_ids=["rmse"],
        status=ExperimentStatus.COMPLETED,
    )
    db.add(exp)
    await db.flush()

    ctx = await resolve_context(db, intruder.id, experiment_id=exp.id)
    assert ctx.experiment is None
