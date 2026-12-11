"""Activity feed: a chronological change log over the user's own objects.

There is no audit table, so every entry is derived from timestamps the
objects already carry (created_at / updated_at). One ``UNION ALL`` query
builds the log so filtering, ordering and pagination stay in SQL.
"""

from __future__ import annotations

import re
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

MAX_ACTIVITY_LIMIT = 100
MAX_SEARCH_LENGTH = 200

_VALID_CATEGORIES: frozenset[str] = frozenset(
    {
        "environment",
        "simulation",
        "forecast",
        "optimisation",
        "schedule",
        "dataset",
    }
)
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]+")

# A column-valued expression: a Core expression or an ORM-mapped attribute.
_Expr = ColumnElement[Any] | QueryableAttribute[Any]


def _require_positive_int(value: Any, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{field_name} must be a positive integer")
    return value


def _require_non_negative_int(value: Any, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field_name} must be a non-negative integer")
    return value


def _validate_categories(categories: Sequence[ActivityCategory] | None) -> list[str]:
    if categories is None:
        return []
    if isinstance(categories, (str, bytes)) or not isinstance(categories, Sequence):
        raise ValueError("categories must be a sequence of activity categories")
    validated: list[str] = []
    seen: set[str] = set()
    for category in categories:
        if not isinstance(category, str) or category not in _VALID_CATEGORIES:
            raise ValueError(f"Invalid activity category: {category!r}")
        if category not in seen:
            seen.add(category)
            validated.append(category)
    return validated


def _validate_environment_ids(environment_ids: Sequence[int] | None) -> list[int]:
    if environment_ids is None:
        return []
    if isinstance(environment_ids, (str, bytes)) or not isinstance(
        environment_ids, Sequence
    ):
        raise ValueError("environment_ids must be a sequence of positive integers")
    validated: list[int] = []
    seen: set[int] = set()
    for env_id in environment_ids:
        clean_id = _require_positive_int(env_id, "environment_id")
        if clean_id not in seen:
            seen.add(clean_id)
            validated.append(clean_id)
    return validated


def _sanitize_search(search: str | None) -> str:
    if search is None:
        return ""
    if not isinstance(search, str):
        raise ValueError("search must be a string")
    cleaned = _CONTROL_CHARS_RE.sub(" ", search).strip()
    if len(cleaned) > MAX_SEARCH_LENGTH:
        raise ValueError(f"search exceeds maximum length of {MAX_SEARCH_LENGTH}")
    return cleaned


def _escape_like(value: str) -> str:
    """Escape SQL LIKE/ILIKE metacharacters so user queries match literally."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _sanitize_output_text(value: Any, *, default: str = "") -> str:
    if value is None:
        return default
    raw = value if isinstance(value, str) else str(value)
    cleaned = _CONTROL_CHARS_RE.sub(" ", raw).strip()
    return cleaned if cleaned else default


def _sanitize_optional_output_text(value: Any) -> str | None:
    if value is None:
        return None
    raw = value if isinstance(value, str) else str(value)
    cleaned = _CONTROL_CHARS_RE.sub(" ", raw).strip()
    return cleaned if cleaned else None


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
    validated_user_id = _require_positive_int(user_id, "user_id")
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
        env.user_id == validated_user_id
    )
    env_updated = environment_entry("updated", env.updated_at).where(
        env.user_id == validated_user_id,
        env.updated_at > env.created_at + _EDIT_THRESHOLD,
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
        .where(env.user_id == validated_user_id)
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
        .where(env.user_id == validated_user_id)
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
        .outerjoin(
            env, (env.id == exp.environment_id) & (env.user_id == validated_user_id)
        )
        .where(exp.created_by == validated_user_id)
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
        task.owner_id == validated_user_id
    )
    latest_run = aliased(Experiment)
    tasks_updated = (
        task_entry("updated", task.updated_at)
        .outerjoin(
            latest_run,
            (latest_run.id == task.latest_experiment_id)
            & (latest_run.created_by == validated_user_id),
        )
        .where(
            task.owner_id == validated_user_id,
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
    ).where(sched.owner_id == validated_user_id)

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
    ).where(ds.uploaded_by == validated_user_id)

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
    if db is None:
        raise ValueError("db session is required")
    validated_user_id = _require_positive_int(user_id, "user_id")
    if not isinstance(inventory, bool):
        raise ValueError("inventory must be a boolean")
    validated_skip = _require_non_negative_int(skip, "skip")
    effective_limit = min(_require_positive_int(limit, "limit"), MAX_ACTIVITY_LIMIT)
    valid_categories = _validate_categories(categories)
    valid_env_ids = _validate_environment_ids(environment_ids)
    needle = _sanitize_search(search)

    log = _activity_union(validated_user_id)

    filters: list[ColumnElement[bool]] = []
    if inventory:
        filters.extend(
            (
                log.c.action != "updated",
                log.c.object_type.not_in(("forecast_task", "schedule")),
            )
        )
    if valid_categories:
        filters.append(log.c.category.in_(valid_categories))
    if valid_env_ids:
        filters.append(log.c.environment_id.in_(valid_env_ids))
    if needle:
        pattern = f"%{_escape_like(needle)}%"
        filters.append(
            or_(
                log.c.object_name.ilike(pattern, escape="\\"),
                log.c.environment_name.ilike(pattern, escape="\\"),
                log.c.detail.ilike(pattern, escape="\\"),
            )
        )
    where = and_(*filters) if filters else None

    count_stmt = select(func.count()).select_from(log)
    if where is not None:
        count_stmt = count_stmt.where(where)

    raw_total = (await db.execute(count_stmt)).scalar_one()
    total = max(0, int(raw_total or 0))
    if total == 0 or validated_skip >= total:
        return [], total

    page_stmt = (
        select(log, User.name.label("actor_name"))
        .outerjoin(User, User.id == log.c.actor_id)
        .order_by(log.c.occurred_at.desc(), log.c.object_type, log.c.object_id.desc())
        .offset(validated_skip)
        .limit(effective_limit)
    )
    if where is not None:
        page_stmt = page_stmt.where(where)

    rows = (await db.execute(page_stmt)).mappings().all()
    items = [
        ActivityItem(
            id=f"{row['object_type']}:{row['object_id']}:{row['action']}",
            category=row["category"],
            action=row["action"],
            object_type=row["object_type"],
            object_id=row["object_id"],
            object_name=_sanitize_output_text(row["object_name"], default="Unknown"),
            status=_sanitize_optional_output_text(row["status"]),
            detail=_sanitize_optional_output_text(row["detail"]),
            environment_id=row["environment_id"],
            environment_name=_sanitize_optional_output_text(row["environment_name"]),
            forecast_task_id=row["forecast_task_id"],
            schedule_id=row["schedule_id"],
            actor_name=_sanitize_optional_output_text(row["actor_name"]),
            occurred_at=row["occurred_at"],
        )
        for row in rows
    ]
    return items, total
