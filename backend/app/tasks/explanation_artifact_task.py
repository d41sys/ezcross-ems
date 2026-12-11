"""Celery task for explanation artifact generation."""

from __future__ import annotations

import logging
import math
import re
from collections.abc import Callable
from decimal import Decimal
from numbers import Real
from typing import Any, Protocol, cast

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import settings
from app.models.enums import ExplanationArtifactStatus
from app.tasks.async_bridge import run_async_task
from app.tasks.celery_app import celery_app

logger = logging.getLogger(__name__)

_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)(bearer\s+)\S+"), r"\1[REDACTED]"),
    (
        re.compile(r"(?i)([a-z][a-z0-9+.-]*://[^:\s/]*:)[^@\s/]+@"),
        r"\1[REDACTED]@",
    ),
    (
        re.compile(
            r"(?i)\b(api[_-]?key|token|secret|password|passwd|pwd)\s*[=:]\s*\S+"
        ),
        r"\1=[REDACTED]",
    ),
    (re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_-]{8,}\b"), "[REDACTED]"),
)

_ACTIVE_ARTIFACT_STATUSES: frozenset[str] = frozenset(
    {
        ExplanationArtifactStatus.QUEUED.value,
        ExplanationArtifactStatus.COMPUTING.value,
    }
)


class _AsyncResult(Protocol):
    id: str | None


class _CeleryTask[**P, R](Protocol):
    name: str

    def __call__(self, *args: P.args, **kwargs: P.kwargs) -> R: ...

    def delay(self, *args: P.args, **kwargs: P.kwargs) -> _AsyncResult: ...

    def apply_async(
        self,
        args: tuple[Any, ...] | None = None,
        kwargs: dict[str, Any] | None = None,
        **options: Any,
    ) -> _AsyncResult: ...


def _celery_task[**P, R](
    *,
    name: str,
) -> Callable[[Callable[P, R]], _CeleryTask[P, R]]:
    def _decorator(func: Callable[P, R]) -> _CeleryTask[P, R]:
        return cast(_CeleryTask[P, R], celery_app.task(name=name)(func))

    return _decorator


def _sanitize_error(exc: BaseException, *, max_len: int = 200) -> str:
    """Return a single-line, credential-redacted error summary."""
    raw = str(exc).replace("\r", " ").replace("\n", " ").strip()
    if not raw:
        raw = type(exc).__name__
    for pattern, replacement in _SECRET_PATTERNS:
        raw = pattern.sub(replacement, raw)
    return raw[:max_len]


def _is_positive_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _has_non_finite_value(value: Any) -> bool:
    if isinstance(value, (bool, int)):
        return False
    if isinstance(value, (float, Decimal)):
        return not math.isfinite(float(value))
    if isinstance(value, Real):
        return not math.isfinite(float(value))
    if isinstance(value, dict):
        return any(
            _has_non_finite_value(k) or _has_non_finite_value(v)
            for k, v in value.items()
        )
    if isinstance(value, (list, tuple, set)):
        return any(_has_non_finite_value(item) for item in value)
    return False


def _validate_inputs(
    experiment_id: object,
    workspace_id: object,
    owner_id: object,
    workload: object,
    target: object,
    force: object,
) -> tuple[int, int, int, str, str, bool]:
    for field_name, field_value in (
        ("experiment_id", experiment_id),
        ("workspace_id", workspace_id),
        ("owner_id", owner_id),
    ):
        if not _is_positive_int(field_value):
            raise ValueError(f"Invalid {field_name}: expected a positive integer")
    if not isinstance(workload, str) or not workload.strip():
        raise ValueError("Invalid workload: expected a non-empty string")
    if not isinstance(target, str) or not target.strip():
        raise ValueError("Invalid target: expected a non-empty string")
    if not isinstance(force, bool):
        raise ValueError("Invalid force: expected a boolean")
    return (
        cast(int, experiment_id),
        cast(int, workspace_id),
        cast(int, owner_id),
        workload.strip(),
        target.strip(),
        force,
    )


async def _safe_rollback(db: AsyncSession) -> None:
    try:
        await db.rollback()
    except Exception as rollback_exc:
        logger.warning(
            "Explanation artifact task DB rollback failed: %s",
            _sanitize_error(rollback_exc),
        )


async def _mark_active_artifact_failed(
    db: AsyncSession,
    experiment_id: int,
    error_message: str,
) -> None:
    """Transition any in-flight explanation artifact for this experiment to FAILED."""
    from app.repositories.explanation_artifact_repository import (
        get_artifact_for_experiment,
    )

    try:
        artifact = await get_artifact_for_experiment(db, experiment_id)
        if artifact is None:
            return
        status_value = (
            artifact.status.value
            if isinstance(artifact.status, ExplanationArtifactStatus)
            else str(artifact.status)
        )
        if status_value in _ACTIVE_ARTIFACT_STATUSES:
            artifact.status = ExplanationArtifactStatus.FAILED
            artifact.error = error_message[:500]
            await db.commit()
    except Exception as persist_exc:
        logger.error(
            "Experiment %d: failed to persist terminal FAILED artifact state: %s",
            experiment_id,
            _sanitize_error(persist_exc),
        )
        await _safe_rollback(db)


@_celery_task(name="app.tasks.explanation_artifact_task.generate_explanation_task")
def generate_explanation_task(
    experiment_id: int,
    workspace_id: int,
    owner_id: int,
    workload: str,
    target: str,
    force: bool = False,
) -> dict[str, Any]:
    """Generate explanation artifacts asynchronously for a completed experiment."""
    try:
        exp_id, ws_id, own_id, clean_workload, clean_target, clean_force = (
            _validate_inputs(
                experiment_id,
                workspace_id,
                owner_id,
                workload,
                target,
                force,
            )
        )
    except ValueError as exc:
        sanitized = _sanitize_error(exc, max_len=200)
        logger.warning(
            "Explanation artifact task rejected invalid inputs: experiment_id=%r error=%s",
            experiment_id,
            sanitized,
        )
        return {
            "experiment_id": experiment_id,
            "status": "failed",
            "error": sanitized,
        }

    return run_async_task(
        lambda: _generate(
            exp_id,
            ws_id,
            own_id,
            clean_workload,
            clean_target,
            clean_force,
        ),
        cleanup=None,
    )


async def _generate(
    experiment_id: int,
    workspace_id: int,
    owner_id: int,
    workload: str,
    target: str,
    force: bool,
) -> dict[str, Any]:
    from app.services.explanations.service import generate_explanation

    try:
        exp_id, ws_id, own_id, clean_workload, clean_target, clean_force = (
            _validate_inputs(
                experiment_id,
                workspace_id,
                owner_id,
                workload,
                target,
                force,
            )
        )
    except ValueError as exc:
        sanitized = _sanitize_error(exc, max_len=200)
        logger.warning(
            "Explanation artifact generation rejected invalid inputs: experiment_id=%r error=%s",
            experiment_id,
            sanitized,
        )
        return {
            "experiment_id": experiment_id,
            "status": "failed",
            "error": sanitized,
        }

    async_engine = None
    try:
        async_engine = create_async_engine(settings.DATABASE_URL)
        session_factory = async_sessionmaker(async_engine, expire_on_commit=False)

        async with session_factory() as db:
            try:
                result = await generate_explanation(
                    db,
                    experiment_id=exp_id,
                    workspace_id=ws_id,
                    owner_id=own_id,
                    workload=clean_workload,
                    target=clean_target,
                    force=clean_force,
                )
                if not isinstance(result, dict):
                    raise ValueError(
                        "Explanation service returned a non-dict result payload"
                    )
                if _has_non_finite_value(result):
                    raise ValueError(
                        "Explanation service returned non-finite numeric values"
                    )
                return result
            except Exception as exc:
                sanitized = _sanitize_error(exc, max_len=200)
                logger.error(
                    "Explanation artifact generation failed: experiment_id=%d workspace_id=%d workload=%s target=%s error=%s",
                    exp_id,
                    ws_id,
                    clean_workload,
                    clean_target,
                    sanitized,
                )
                await _safe_rollback(db)
                await _mark_active_artifact_failed(
                    db,
                    exp_id,
                    _sanitize_error(exc, max_len=500),
                )
                return {
                    "experiment_id": exp_id,
                    "status": "failed",
                    "error": sanitized,
                }
    except Exception as exc:
        sanitized = _sanitize_error(exc, max_len=200)
        logger.error(
            "Explanation artifact task infrastructure failure: experiment_id=%d error=%s",
            exp_id,
            sanitized,
        )
        return {
            "experiment_id": exp_id,
            "status": "failed",
            "error": sanitized,
        }
    finally:
        if async_engine is not None:
            await async_engine.dispose()
