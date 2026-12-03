"""Activity feed: a chronological change log over the user's own objects.

There is no audit table, so every entry is derived from timestamps the
objects already carry (created_at / updated_at). One ``UNION ALL`` query
builds the log so filtering, ordering and pagination stay in SQL.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import timedelta
from typing import Any

from sqlalchemy import (
    ColumnElement,
    Integer,
    Select,
    String,
    Subquery,
    and_,
    case,
    cast,
    func,
    literal,
    null,
    or_,
    select,
    union_all,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import QueryableAttribute, aliased

from app.models.dataset import Dataset
from app.models.environment import Environment
from app.models.environment_run import EnvironmentRun
from app.models.experiment import Experiment
from app.models.experiment_schedule import ExperimentSchedule
from app.models.forecast_task import ForecastTask
from app.models.scenario import Scenario
from app.models.simulation import Simulation
from app.models.strategy import Strategy
from app.models.user import User
from app.schemas.activity import ActivityCategory, ActivityItem

# An `updated_at` this close to `created_at` is the insert itself, not an edit.
_EDIT_THRESHOLD = timedelta(seconds=2)
# Launching a forecast run stamps the task (latest_experiment_id); not a config edit.
_RUN_STAMP_WINDOW = timedelta(seconds=10)

# A column-valued expression: a Core expression or an ORM-mapped attribute.
_Expr = ColumnElement[Any] | QueryableAttribute[Any]


def _text(value: str | None) -> ColumnElement[str]:
    return literal(value, String) if value is not None else cast(null(), String)


def _entry(
    *,
    category: _Expr | str,
    action: str,
    object_type: str,
    object_id: _Expr,
    object_name: _Expr,
    status: _Expr | None,
    detail: _Expr | None,
    environment_id: _Expr | None,
    environment_name: _Expr | None,
    forecast_task_id: _Expr | None,
    schedule_id: _Expr | None,
    actor_id: _Expr,
    occurred_at: _Expr,
) -> Select[*tuple[Any, ...]]:
    """One branch of the union; every branch yields the same labelled columns."""
    no_int = cast(null(), Integer)
    no_text = cast(null(), String)
    return select(
        (_text(category) if isinstance(category, str) else category).label("category"),
        _text(action).label("action"),
        _text(object_type).label("object_type"),
        object_id.label("object_id"),
        object_name.label("object_name"),
        (status if status is not None else no_text).label("status"),
        (detail if detail is not None else no_text).label("detail"),
        (environment_id if environment_id is not None else no_int).label(
            "environment_id"
        ),
        (environment_name if environment_name is not None else no_text).label(
            "environment_name"
        ),
        (forecast_task_id if forecast_task_id is not None else no_int).label(
            "forecast_task_id"
        ),
        (schedule_id if schedule_id is not None else no_int).label("schedule_id"),
        actor_id.label("actor_id"),
        occurred_at.label("occurred_at"),
    )


def _lower(column: _Expr) -> ColumnElement[str]:
    return func.lower(cast(column, String))


def _activity_union(user_id: int) -> Subquery:
    env = Environment

    def environment_entry(action: str, occurred_at: _Expr) -> Select[*tuple[Any, ...]]:
        return _entry(
            category="environment",
            action=action,
            object_type="environment",
            object_id=env.id,
            object_name=env.name,
            status=_lower(env.status),
            detail=_lower(env.environment_type),
            environment_id=env.id,
            environment_name=env.name,
            forecast_task_id=None,
            schedule_id=None,
            actor_id=env.user_id,
            occurred_at=occurred_at,
        )

    env_created = environment_entry("created", env.created_at).where(
        env.user_id == user_id
    )
    env_updated = environment_entry("updated", env.updated_at).where(
        env.user_id == user_id, env.updated_at > env.created_at + _EDIT_THRESHOLD
    )

    run = EnvironmentRun
    env_runs = (
        _entry(
            category="simulation",
            action="ran",
            object_type="environment_run",
            object_id=run.id,
            object_name=run.algorithm,
            status=_lower(run.status),
            detail=None,
            environment_id=env.id,
            environment_name=env.name,
            forecast_task_id=None,
            schedule_id=None,
            actor_id=env.user_id,
            occurred_at=run.created_at,
        )
        .join(env, env.id == run.environment_id)
        .where(env.user_id == user_id)
    )

    simulations = (
        _entry(
            category="simulation",
            action="ran",
            object_type="simulation",
            object_id=Simulation.id,
            object_name=Strategy.name,
            status=_lower(Simulation.status),
            detail=Scenario.name,
            environment_id=env.id,
            environment_name=env.name,
            forecast_task_id=None,
            schedule_id=None,
            actor_id=env.user_id,
            occurred_at=Simulation.created_at,
        )
        .select_from(Simulation)
        .join(Strategy, Strategy.id == Simulation.strategy_id)
        .join(Scenario, Scenario.id == Strategy.scenario_id)
        .join(env, env.id == Scenario.environment_id)
        .where(env.user_id == user_id)
    )

    exp = Experiment
    experiments = (
        _entry(
            category=case(
                (exp.service == "forecasting", "forecast"), else_="optimisation"
            ),
            action="ran",
            object_type="experiment",
            object_id=exp.id,
            object_name=exp.name,
            status=_lower(exp.status),
            detail=exp.engine_id,
            environment_id=env.id,
            environment_name=env.name,
            forecast_task_id=exp.forecast_task_id,
            schedule_id=exp.source_schedule_id,
            actor_id=exp.created_by,
            occurred_at=exp.created_at,
        )
        .outerjoin(env, (env.id == exp.environment_id) & (env.user_id == user_id))
        .where(exp.created_by == user_id)
    )

    task = ForecastTask

    def task_entry(action: str, occurred_at: _Expr) -> Select[*tuple[Any, ...]]:
        return _entry(
            category="forecast",
            action=action,
            object_type="forecast_task",
            object_id=task.id,
            object_name=task.name,
            status=None,
            detail=task.forecast_type,
            environment_id=None,
            environment_name=None,
            forecast_task_id=task.id,
            schedule_id=None,
            actor_id=task.owner_id,
            occurred_at=occurred_at,
        )

    tasks_created = task_entry("created", task.created_at).where(
        task.owner_id == user_id
    )
    latest_run = aliased(Experiment)
    tasks_updated = (
        task_entry("updated", task.updated_at)
        .outerjoin(latest_run, latest_run.id == task.latest_experiment_id)
        .where(
            task.owner_id == user_id,
            task.updated_at > task.created_at + _EDIT_THRESHOLD,
            or_(
                latest_run.id.is_(None),
                task.updated_at > latest_run.created_at + _RUN_STAMP_WINDOW,
                task.updated_at < latest_run.created_at - _RUN_STAMP_WINDOW,
            ),
        )
    )

    sched = ExperimentSchedule
    # Dispatching moves next_run_at (and updated_at) on every tick, so only creation is a change.
    schedules = _entry(
        category="schedule",
        action="created",
        object_type="schedule",
        object_id=sched.id,
        object_name=sched.name,
        status=case((sched.enabled, "enabled"), else_="paused"),
        detail=None,
        environment_id=None,
        environment_name=None,
        forecast_task_id=sched.forecast_task_id,
        schedule_id=sched.id,
        actor_id=sched.owner_id,
        occurred_at=sched.created_at,
    ).where(sched.owner_id == user_id)

    ds = Dataset
    datasets = _entry(
        category="dataset",
        action="uploaded",
        object_type="dataset",
        object_id=ds.id,
        object_name=ds.name,
        status=None,
        detail=_lower(ds.category),
        environment_id=None,
        environment_name=None,
        forecast_task_id=None,
        schedule_id=None,
        actor_id=ds.uploaded_by,
        occurred_at=ds.created_at,
    ).where(ds.uploaded_by == user_id)

    return union_all(
        env_created,
        env_updated,
        env_runs,
        simulations,
        experiments,
        tasks_created,
        tasks_updated,
        schedules,
        datasets,
    ).subquery("activity")


async def list_activity(
    db: AsyncSession,
    user_id: int,
    *,
    categories: Sequence[ActivityCategory] | None = None,
    environment_ids: Sequence[int] | None = None,
    search: str | None = None,
    inventory: bool = False,
    skip: int = 0,
    limit: int = 30,
) -> tuple[list[ActivityItem], int]:
    """Return one page of changes, or one row per current inventory item."""
    log = _activity_union(user_id)

    filters: list[ColumnElement[bool]] = []
    if inventory:
        filters.extend(
            (
                log.c.action != "updated",
                log.c.object_type.not_in(("forecast_task", "schedule")),
            )
        )
    if categories:
        filters.append(log.c.category.in_(list(categories)))
    if environment_ids:
        filters.append(log.c.environment_id.in_(list(environment_ids)))
    needle = (search or "").strip()
    if needle:
        pattern = f"%{needle}%"
        filters.append(
            or_(
                log.c.object_name.ilike(pattern),
                log.c.environment_name.ilike(pattern),
                log.c.detail.ilike(pattern),
            )
        )
    where = and_(*filters) if filters else None

    count_stmt = select(func.count()).select_from(log)
    page_stmt = (
        select(log, User.name.label("actor_name"))
        .outerjoin(User, User.id == log.c.actor_id)
        .order_by(log.c.occurred_at.desc(), log.c.object_type, log.c.object_id.desc())
        .offset(skip)
        .limit(limit)
    )
    if where is not None:
        count_stmt = count_stmt.where(where)
        page_stmt = page_stmt.where(where)

    total = (await db.execute(count_stmt)).scalar_one()
    rows = (await db.execute(page_stmt)).mappings().all()
    items = [
        ActivityItem(
            id=f"{row['object_type']}:{row['object_id']}:{row['action']}",
            category=row["category"],
            action=row["action"],
            object_type=row["object_type"],
            object_id=row["object_id"],
            object_name=row["object_name"],
            status=row["status"],
            detail=row["detail"],
            environment_id=row["environment_id"],
            environment_name=row["environment_name"],
            forecast_task_id=row["forecast_task_id"],
            schedule_id=row["schedule_id"],
            actor_name=row["actor_name"],
            occurred_at=row["occurred_at"],
        )
        for row in rows
    ]
    return items, total
