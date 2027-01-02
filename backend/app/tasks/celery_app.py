from __future__ import annotations

import os

from celery import Celery  # type: ignore[import-untyped]

from app.core.config import settings

DEFAULT_TASK_SOFT_TIME_LIMIT = 1800  # 30 minutes
DEFAULT_TASK_TIME_LIMIT = 2100  # 35 minutes
_DEFAULT_HARD_LIMIT_BUFFER = 300  # 5 minutes after soft limit


def _parse_positive_int_env(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    value = int(raw)
    if value <= 0:
        raise ValueError(f"{name} must be a positive integer, got {value}")
    return value


def resolve_task_time_limits() -> tuple[int, int]:
    """Resolve soft and hard Celery task time limits from env or safe defaults."""
    soft_limit = _parse_positive_int_env(
        "CELERY_TASK_SOFT_TIME_LIMIT",
        DEFAULT_TASK_SOFT_TIME_LIMIT,
    )
    hard_env_set = bool(os.getenv("CELERY_TASK_TIME_LIMIT", "").strip())
    default_hard = max(DEFAULT_TASK_TIME_LIMIT, soft_limit + _DEFAULT_HARD_LIMIT_BUFFER)
    hard_limit = _parse_positive_int_env(
        "CELERY_TASK_TIME_LIMIT",
        default_hard if not hard_env_set else DEFAULT_TASK_TIME_LIMIT,
    )
    if hard_limit <= soft_limit:
        raise ValueError(
            "CELERY_TASK_TIME_LIMIT must be greater than CELERY_TASK_SOFT_TIME_LIMIT "
            f"(got hard={hard_limit}, soft={soft_limit})"
        )
    return soft_limit, hard_limit


TASK_SOFT_TIME_LIMIT, TASK_TIME_LIMIT = resolve_task_time_limits()

celery_app = Celery(
    "digires",
    broker=settings.REDIS_URL,
    backend=settings.REDIS_URL,
    include=[
        "app.tasks.simulation_task",
        "app.tasks.environment_run_task",
        "app.tasks.comparison_task",
        "app.tasks.experiment_task",
        "app.tasks.schedule_task",
        "app.tasks.shap_task",
        "app.tasks.agent_task",
        "app.tasks.explanation_artifact_task",
    ],
)
celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    task_track_started=True,
    result_expires=3600,
    # Worker reliability guardrails for long-running 8,760-step workloads.
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    worker_cancel_long_running_tasks_on_connection_loss=True,
    broker_connection_retry_on_startup=True,
    broker_transport_options={
        "health_check_interval": 30,
        "socket_keepalive": True,
        # Redis hands a message out again after this long, so it outlasts every run.
        "visibility_timeout": max(3600, TASK_TIME_LIMIT + 300),
    },
    task_soft_time_limit=TASK_SOFT_TIME_LIMIT,
    task_time_limit=TASK_TIME_LIMIT,
    # Beat schedule: dispatch due experiment schedules every 5 minutes.
    beat_schedule={
        "dispatch-due-experiment-schedules": {
            "task": "app.tasks.schedule_task.dispatch_due_schedules",
            "schedule": 300,  # seconds
        },
    },
)
