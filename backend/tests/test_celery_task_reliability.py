"""Reliability tests for Celery async bridge, worker config, and task fallbacks."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager, nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from celery.exceptions import (  # type: ignore[import-untyped]
    Reject,
    Retry,
    SoftTimeLimitExceeded,
    TimeLimitExceeded,
)

from app.core import database as core_database
from app.models.enums import ComparisonStatus, ExperimentStatus, SimulationStatus
from app.repositories import (
    algorithm_comparison as comparison_repo,
)
from app.repositories import (
    environment_run as environment_run_repo,
)
from app.repositories import (
    experiment_repository as experiment_repo,
)
from app.repositories import run_lock
from app.repositories import (
    simulation as simulation_repo,
)
from app.repositories.run_lock import hold_run
from app.services import (
    comparison_runner,
    environment_run_runner,
    experiment_runner,
    simulation_runner,
)
from app.tasks import (
    celery_app as celery_app_module,
)
from app.tasks.async_bridge import (
    MAX_ERROR_MESSAGE_LENGTH,
    run_async_task,
    run_once,
    truncate_error_message,
)
from app.tasks.celery_app import (
    DEFAULT_TASK_SOFT_TIME_LIMIT,
    DEFAULT_TASK_TIME_LIMIT,
    celery_app,
    resolve_task_time_limits,
)
from app.tasks.comparison_task import run_comparison_task
from app.tasks.environment_run_task import execute_environment_run_task
from app.tasks.experiment_task import run_experiment_task
from app.tasks.simulation_task import run_simulation_task


class _StubCeleryTask:
    """Minimal stand-in for bound Celery task `self` without requiring Redis."""

    def __init__(self) -> None:
        self.states: list[tuple[str, dict[str, Any]]] = []

    def update_state(self, *, state: str, meta: dict[str, Any]) -> None:
        self.states.append((state, meta))


class _FakeSession:
    pass


def _make_fake_session_factory() -> Any:
    @asynccontextmanager
    async def _session_ctx() -> Any:
        yield _FakeSession()

    return _session_ctx


@dataclass
class _FakeRecord:
    id: int
    status: Any
    error_message: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    duration_sec: float | None = None
    task_id: str | None = None


class _StubEngine:
    async def dispose(self) -> None:
        return None


@pytest.fixture
def patch_db_bridge(monkeypatch: pytest.MonkeyPatch) -> _StubCeleryTask:
    """Stub AsyncSessionLocal, engine, and Celery update_state for unit tests."""
    stub_task = _StubCeleryTask()
    monkeypatch.setattr(
        core_database, "AsyncSessionLocal", _make_fake_session_factory()
    )
    monkeypatch.setattr(core_database, "engine", _StubEngine())
    monkeypatch.setattr(run_lock, "hold_run", lambda _name: nullcontext())
    for task in (
        run_simulation_task,
        run_experiment_task,
        execute_environment_run_task,
        run_comparison_task,
    ):
        monkeypatch.setattr(task, "update_state", stub_task.update_state)
    return stub_task


# ---------------------------------------------------------------------------
# 1. async_bridge lifecycle & exception preservation
# ---------------------------------------------------------------------------


def test_run_async_task_preserves_primary_exception_when_cleanup_fails(
    caplog: pytest.LogCaptureFixture,
) -> None:
    cleanup_called = False

    async def work() -> None:
        raise ValueError("primary solver failure")

    async def failing_cleanup() -> None:
        nonlocal cleanup_called
        cleanup_called = True
        raise RuntimeError("engine.dispose connection reset")

    with caplog.at_level(logging.ERROR, logger="app.tasks.async_bridge"):
        with pytest.raises(ValueError, match="primary solver failure"):
            run_async_task(work, cleanup=failing_cleanup)

    assert cleanup_called is True
    assert "preserving primary exception" in caplog.text
    with pytest.raises(RuntimeError):
        asyncio.get_event_loop()


def test_run_async_task_preserves_soft_time_limit_when_cleanup_fails(
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def work() -> None:
        raise SoftTimeLimitExceeded()

    async def failing_cleanup() -> None:
        raise RuntimeError("dispose failed after timeout")

    with caplog.at_level(logging.ERROR, logger="app.tasks.async_bridge"):
        with pytest.raises(SoftTimeLimitExceeded):
            run_async_task(work, cleanup=failing_cleanup)

    assert "preserving primary exception" in caplog.text


def test_run_async_task_propagates_cleanup_failure_when_work_succeeds(
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def work() -> str:
        return "ok"

    async def failing_cleanup() -> None:
        raise RuntimeError("dispose failed")

    with caplog.at_level(logging.ERROR, logger="app.tasks.async_bridge"):
        with pytest.raises(RuntimeError, match="dispose failed"):
            run_async_task(work, cleanup=failing_cleanup)

    assert "Async task cleanup failed" in caplog.text
    with pytest.raises(RuntimeError):
        asyncio.get_event_loop()


def test_run_async_task_cancels_lingering_background_tasks() -> None:
    bg_cancelled = False
    bg_started = False

    async def background_worker() -> None:
        nonlocal bg_started, bg_cancelled
        bg_started = True
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            bg_cancelled = True
            raise

    async def work() -> str:
        asyncio.create_task(background_worker())
        await asyncio.sleep(0)
        return "finished"

    result = run_async_task(work, cleanup=None)

    assert result == "finished"
    assert bg_started is True
    assert bg_cancelled is True
    with pytest.raises(RuntimeError):
        asyncio.get_event_loop()


def test_run_async_task_shuts_down_unfinished_async_generators() -> None:
    asyncgen_closed = False

    async def sample_gen() -> Any:
        nonlocal asyncgen_closed
        try:
            yield 1
            yield 2
        finally:
            asyncgen_closed = True

    async def work() -> int:
        gen = sample_gen()
        first = await anext(gen)
        # Intentionally leave `gen` unexhausted to verify loop.shutdown_asyncgens().
        return int(first)

    result = run_async_task(work, cleanup=None)

    assert result == 1
    assert asyncgen_closed is True
    with pytest.raises(RuntimeError):
        asyncio.get_event_loop()


def test_truncate_error_message_bounds_length() -> None:
    short = "short error"
    assert truncate_error_message(short) == short

    exact = "a" * MAX_ERROR_MESSAGE_LENGTH
    assert truncate_error_message(exact) == exact

    overlong = "b" * (MAX_ERROR_MESSAGE_LENGTH + 500)
    truncated = truncate_error_message(overlong)
    assert len(truncated) == MAX_ERROR_MESSAGE_LENGTH
    assert truncated.endswith("...")


# ---------------------------------------------------------------------------
# 2. celery_app configuration invariants
# ---------------------------------------------------------------------------


def test_celery_app_reliability_config_invariants() -> None:
    conf = celery_app.conf
    assert conf.task_acks_late is True
    assert conf.task_reject_on_worker_lost is True
    assert conf.worker_prefetch_multiplier == 1
    assert isinstance(conf.task_soft_time_limit, int)
    assert isinstance(conf.task_time_limit, int)
    assert conf.task_soft_time_limit > 0
    assert conf.task_soft_time_limit < conf.task_time_limit

    # Existing core settings must stay intact.
    assert conf.task_serializer == "json"
    assert conf.result_serializer == "json"
    assert conf.accept_content == ["json"]
    assert conf.task_track_started is True
    assert conf.result_expires == 3600
    assert "dispatch-due-experiment-schedules" in conf.beat_schedule
    for expected_module in (
        "app.tasks.simulation_task",
        "app.tasks.environment_run_task",
        "app.tasks.comparison_task",
        "app.tasks.experiment_task",
        "app.tasks.schedule_task",
        "app.tasks.shap_task",
        "app.tasks.agent_task",
        "app.tasks.explanation_artifact_task",
    ):
        assert expected_module in conf.include


def test_resolve_task_time_limits_defaults_and_env_overrides(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("CELERY_TASK_SOFT_TIME_LIMIT", raising=False)
    monkeypatch.delenv("CELERY_TASK_TIME_LIMIT", raising=False)
    assert resolve_task_time_limits() == (
        DEFAULT_TASK_SOFT_TIME_LIMIT,
        DEFAULT_TASK_TIME_LIMIT,
    )

    monkeypatch.setenv("CELERY_TASK_SOFT_TIME_LIMIT", "600")
    monkeypatch.setenv("CELERY_TASK_TIME_LIMIT", "900")
    assert resolve_task_time_limits() == (600, 900)

    # Raising only soft limit above default hard limit keeps hard > soft.
    monkeypatch.setenv("CELERY_TASK_SOFT_TIME_LIMIT", "2400")
    monkeypatch.delenv("CELERY_TASK_TIME_LIMIT", raising=False)
    soft, hard = resolve_task_time_limits()
    assert soft == 2400
    assert hard > soft
    assert hard == 2400 + celery_app_module._DEFAULT_HARD_LIMIT_BUFFER

    # Invalid explicit limits are rejected.
    monkeypatch.setenv("CELERY_TASK_SOFT_TIME_LIMIT", "1200")
    monkeypatch.setenv("CELERY_TASK_TIME_LIMIT", "1200")
    with pytest.raises(ValueError, match="greater than"):
        resolve_task_time_limits()

    monkeypatch.setenv("CELERY_TASK_SOFT_TIME_LIMIT", "0")
    monkeypatch.delenv("CELERY_TASK_TIME_LIMIT", raising=False)
    with pytest.raises(ValueError, match="positive integer"):
        resolve_task_time_limits()


# ---------------------------------------------------------------------------
# 3. Task reliability tests — run_simulation_task
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "exc_factory,expected_error",
    [
        (lambda: RuntimeError("solver crashed"), "solver crashed"),
        (SoftTimeLimitExceeded, "SoftTimeLimitExceeded()"),
    ],
)
def test_simulation_task_fallback_marks_failed_on_crash(
    monkeypatch: pytest.MonkeyPatch,
    patch_db_bridge: _StubCeleryTask,
    exc_factory: Any,
    expected_error: str,
) -> None:
    record = _FakeRecord(id=42, status=SimulationStatus.RUNNING)
    updates: list[tuple[SimulationStatus, str | None]] = []

    async def crashing_runner(simulation_id: int, db: Any, **_: Any) -> None:
        raise exc_factory()

    async def fake_get(db: Any, simulation_id: int) -> _FakeRecord:
        return record

    async def fake_update(
        db: Any,
        sim: _FakeRecord,
        status: SimulationStatus,
        error_message: str | None = None,
    ) -> _FakeRecord:
        sim.status = status
        sim.error_message = error_message
        updates.append((status, error_message))
        return sim

    monkeypatch.setattr(simulation_runner, "run_simulation", crashing_runner)
    monkeypatch.setattr(simulation_repo, "get_simulation", fake_get)
    monkeypatch.setattr(simulation_repo, "update_simulation_status", fake_update)

    result = run_simulation_task.run(42)

    assert result == {
        "status": "FAILED",
        "simulation_id": 42,
        "error": expected_error,
    }
    assert record.status == SimulationStatus.FAILED
    assert record.error_message == expected_error
    assert updates == [(SimulationStatus.FAILED, expected_error)]


@pytest.mark.parametrize(
    "terminal_status",
    [SimulationStatus.COMPLETED, SimulationStatus.FAILED],
)
def test_simulation_task_fallback_is_idempotent_on_terminal_row(
    monkeypatch: pytest.MonkeyPatch,
    patch_db_bridge: _StubCeleryTask,
    terminal_status: SimulationStatus,
) -> None:
    record = _FakeRecord(id=42, status=terminal_status, error_message="original error")
    update_called = False

    async def crashing_runner(simulation_id: int, db: Any, **_: Any) -> None:
        raise RuntimeError("late failure")

    async def fake_get(db: Any, simulation_id: int) -> _FakeRecord:
        return record

    async def fake_update(*args: Any, **kwargs: Any) -> None:
        nonlocal update_called
        update_called = True

    monkeypatch.setattr(simulation_runner, "run_simulation", crashing_runner)
    monkeypatch.setattr(simulation_repo, "get_simulation", fake_get)
    monkeypatch.setattr(simulation_repo, "update_simulation_status", fake_update)

    result = run_simulation_task.run(42)

    assert result == {
        "status": "FAILED",
        "simulation_id": 42,
        "error": "late failure",
    }
    assert update_called is False
    assert record.status == terminal_status
    assert record.error_message == "original error"


def test_simulation_task_double_fault_returns_structured_failure(
    monkeypatch: pytest.MonkeyPatch,
    patch_db_bridge: _StubCeleryTask,
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def crashing_runner(simulation_id: int, db: Any, **_: Any) -> None:
        raise RuntimeError("primary failure")

    async def failing_get(db: Any, simulation_id: int) -> None:
        raise ConnectionError("postgres unreachable")

    monkeypatch.setattr(simulation_runner, "run_simulation", crashing_runner)
    monkeypatch.setattr(simulation_repo, "get_simulation", failing_get)

    with caplog.at_level(logging.ERROR, logger="app.tasks.simulation_task"):
        result = run_simulation_task.run(42)

    assert result == {
        "status": "FAILED",
        "simulation_id": 42,
        "error": "primary failure",
    }
    assert "failed to persist FAILED fallback status" in caplog.text


# ---------------------------------------------------------------------------
# 4. Task reliability tests — run_experiment_task
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "exc_factory,expected_error",
    [
        (lambda: RuntimeError("experiment boom"), "experiment boom"),
        (SoftTimeLimitExceeded, "SoftTimeLimitExceeded()"),
    ],
)
def test_experiment_task_fallback_marks_failed_on_crash(
    monkeypatch: pytest.MonkeyPatch,
    patch_db_bridge: _StubCeleryTask,
    exc_factory: Any,
    expected_error: str,
) -> None:
    record = _FakeRecord(
        id=17,
        status=ExperimentStatus.RUNNING,
        started_at=datetime.now(UTC) - timedelta(seconds=12),
    )

    async def crashing_runner(experiment_id: int, db: Any, **_: Any) -> None:
        raise exc_factory()

    async def fake_get(db: Any, experiment_id: int) -> _FakeRecord:
        return record

    async def fake_update(
        db: Any,
        exp: _FakeRecord,
        status: ExperimentStatus,
        *,
        completed_at: datetime | None = None,
        duration_sec: float | None = None,
        error_message: str | None = None,
        **kwargs: Any,
    ) -> _FakeRecord:
        exp.status = status
        exp.completed_at = completed_at
        exp.duration_sec = duration_sec
        exp.error_message = error_message
        return exp

    monkeypatch.setattr(experiment_runner, "run_experiment", crashing_runner)
    monkeypatch.setattr(experiment_repo, "get_experiment", fake_get)
    monkeypatch.setattr(experiment_repo, "update_experiment_status", fake_update)

    result = run_experiment_task.run(17)

    assert result == {
        "status": "FAILED",
        "experiment_id": 17,
        "error": expected_error,
    }
    assert record.status == ExperimentStatus.FAILED
    assert record.error_message == expected_error
    assert record.completed_at is not None
    assert record.duration_sec is not None and record.duration_sec >= 0


@pytest.mark.parametrize(
    "terminal_status",
    [
        ExperimentStatus.COMPLETED,
        ExperimentStatus.FAILED,
        ExperimentStatus.CANCELLED,
    ],
)
def test_experiment_task_fallback_is_idempotent_on_terminal_row(
    monkeypatch: pytest.MonkeyPatch,
    patch_db_bridge: _StubCeleryTask,
    terminal_status: ExperimentStatus,
) -> None:
    record = _FakeRecord(id=17, status=terminal_status, error_message="kept")
    update_called = False

    async def crashing_runner(experiment_id: int, db: Any, **_: Any) -> None:
        raise RuntimeError("post-run crash")

    async def fake_get(db: Any, experiment_id: int) -> _FakeRecord:
        return record

    async def fake_update(*args: Any, **kwargs: Any) -> None:
        nonlocal update_called
        update_called = True

    monkeypatch.setattr(experiment_runner, "run_experiment", crashing_runner)
    monkeypatch.setattr(experiment_repo, "get_experiment", fake_get)
    monkeypatch.setattr(experiment_repo, "update_experiment_status", fake_update)

    result = run_experiment_task.run(17)

    assert result == {
        "status": "FAILED",
        "experiment_id": 17,
        "error": "post-run crash",
    }
    assert update_called is False
    assert record.status == terminal_status
    assert record.error_message == "kept"


def test_experiment_task_double_fault_and_truncation(
    monkeypatch: pytest.MonkeyPatch,
    patch_db_bridge: _StubCeleryTask,
    caplog: pytest.LogCaptureFixture,
) -> None:
    long_error = "E" * 3500
    record = _FakeRecord(id=17, status=ExperimentStatus.QUEUED)

    async def crashing_runner(experiment_id: int, db: Any, **_: Any) -> None:
        raise RuntimeError(long_error)

    async def fake_get(db: Any, experiment_id: int) -> _FakeRecord:
        return record

    async def fake_update(
        db: Any,
        exp: _FakeRecord,
        status: ExperimentStatus,
        *,
        error_message: str | None = None,
        **kwargs: Any,
    ) -> _FakeRecord:
        exp.status = status
        exp.error_message = error_message
        return exp

    monkeypatch.setattr(experiment_runner, "run_experiment", crashing_runner)
    monkeypatch.setattr(experiment_repo, "get_experiment", fake_get)
    monkeypatch.setattr(experiment_repo, "update_experiment_status", fake_update)

    result = run_experiment_task.run(17)
    assert result["status"] == "FAILED"
    assert record.error_message is not None
    assert len(record.error_message) == MAX_ERROR_MESSAGE_LENGTH
    assert record.error_message.endswith("...")

    # Now verify double fault when fallback DB lookup fails.
    async def failing_get(db: Any, experiment_id: int) -> None:
        raise ConnectionError("db down")

    monkeypatch.setattr(experiment_repo, "get_experiment", failing_get)
    with caplog.at_level(logging.ERROR, logger="app.tasks.experiment_task"):
        double_fault_result = run_experiment_task.run(17)

    assert double_fault_result == {
        "status": "FAILED",
        "experiment_id": 17,
        "error": long_error,
    }
    assert "failed to persist FAILED fallback status" in caplog.text


# ---------------------------------------------------------------------------
# 5. Task reliability tests — execute_environment_run_task
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "exc_factory,expected_error",
    [
        (lambda: RuntimeError("troef run failed"), "troef run failed"),
        (SoftTimeLimitExceeded, "SoftTimeLimitExceeded()"),
    ],
)
def test_environment_run_task_fallback_marks_failed_on_crash(
    monkeypatch: pytest.MonkeyPatch,
    patch_db_bridge: _StubCeleryTask,
    exc_factory: Any,
    expected_error: str,
) -> None:
    record = _FakeRecord(id=7, status=SimulationStatus.RUNNING)

    async def crashing_runner(run_id: int, db: Any, **_: Any) -> None:
        raise exc_factory()

    async def fake_get(db: Any, run_id: int) -> _FakeRecord:
        return record

    async def fake_update(
        db: Any,
        env_run: _FakeRecord,
        *,
        status: SimulationStatus,
        error_message: str | None = None,
    ) -> _FakeRecord:
        env_run.status = status
        env_run.error_message = error_message
        return env_run

    monkeypatch.setattr(environment_run_runner, "run_environment_run", crashing_runner)
    monkeypatch.setattr(environment_run_repo, "get_environment_run", fake_get)
    monkeypatch.setattr(
        environment_run_repo, "update_environment_run_status", fake_update
    )

    result = execute_environment_run_task.run(7)

    assert result == {
        "status": "FAILED",
        "run_id": 7,
        "error": expected_error,
    }
    assert record.status == SimulationStatus.FAILED
    assert record.error_message == expected_error


@pytest.mark.parametrize(
    "terminal_status",
    [SimulationStatus.COMPLETED, SimulationStatus.FAILED],
)
def test_environment_run_task_fallback_is_idempotent_on_terminal_row(
    monkeypatch: pytest.MonkeyPatch,
    patch_db_bridge: _StubCeleryTask,
    terminal_status: SimulationStatus,
) -> None:
    record = _FakeRecord(id=7, status=terminal_status, error_message="kept")
    update_called = False

    async def crashing_runner(run_id: int, db: Any, **_: Any) -> None:
        raise RuntimeError("after-commit error")

    async def fake_get(db: Any, run_id: int) -> _FakeRecord:
        return record

    async def fake_update(*args: Any, **kwargs: Any) -> None:
        nonlocal update_called
        update_called = True

    monkeypatch.setattr(environment_run_runner, "run_environment_run", crashing_runner)
    monkeypatch.setattr(environment_run_repo, "get_environment_run", fake_get)
    monkeypatch.setattr(
        environment_run_repo, "update_environment_run_status", fake_update
    )

    result = execute_environment_run_task.run(7)

    assert result == {
        "status": "FAILED",
        "run_id": 7,
        "error": "after-commit error",
    }
    assert update_called is False
    assert record.status == terminal_status
    assert record.error_message == "kept"


def test_environment_run_task_double_fault_returns_structured_failure(
    monkeypatch: pytest.MonkeyPatch,
    patch_db_bridge: _StubCeleryTask,
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def crashing_runner(run_id: int, db: Any, **_: Any) -> None:
        raise RuntimeError("primary env run error")

    async def failing_get(db: Any, run_id: int) -> None:
        raise ConnectionError("postgres down")

    monkeypatch.setattr(environment_run_runner, "run_environment_run", crashing_runner)
    monkeypatch.setattr(environment_run_repo, "get_environment_run", failing_get)

    with caplog.at_level(logging.ERROR, logger="app.tasks.environment_run_task"):
        result = execute_environment_run_task.run(7)

    assert result == {
        "status": "FAILED",
        "run_id": 7,
        "error": "primary env run error",
    }
    assert "failed to persist FAILED fallback status" in caplog.text


# ---------------------------------------------------------------------------
# 6. Task reliability tests — run_comparison_task
# ---------------------------------------------------------------------------


def test_comparison_task_happy_path(
    monkeypatch: pytest.MonkeyPatch, patch_db_bridge: _StubCeleryTask
) -> None:
    record = _FakeRecord(id=99, status=ComparisonStatus.PENDING)
    ran_ids: list[int] = []

    async def fake_get(db: Any, comparison_id: int) -> _FakeRecord:
        return record

    async def fake_update(
        db: Any,
        comparison: _FakeRecord,
        *,
        status: ComparisonStatus,
        error_message: str | None = None,
        **kwargs: Any,
    ) -> _FakeRecord:
        comparison.status = status
        comparison.error_message = error_message
        return comparison

    async def fake_run(comparison_id: int, db: Any) -> None:
        ran_ids.append(comparison_id)
        record.status = ComparisonStatus.COMPLETED

    monkeypatch.setattr(comparison_repo, "get_algorithm_comparison", fake_get)
    monkeypatch.setattr(
        comparison_repo, "update_algorithm_comparison_status", fake_update
    )
    monkeypatch.setattr(comparison_runner, "run_comparison", fake_run)

    result = run_comparison_task.run(99)

    assert result == {"status": "COMPLETED", "comparison_id": 99}
    assert ran_ids == [99]
    assert record.status == ComparisonStatus.COMPLETED


@pytest.mark.parametrize(
    "exc_factory,expected_error",
    [
        (lambda: RuntimeError("comparison solver crash"), "comparison solver crash"),
        (SoftTimeLimitExceeded, "SoftTimeLimitExceeded()"),
    ],
)
def test_comparison_task_fallback_marks_failed_on_crash(
    monkeypatch: pytest.MonkeyPatch,
    patch_db_bridge: _StubCeleryTask,
    exc_factory: Any,
    expected_error: str,
) -> None:
    record = _FakeRecord(id=99, status=ComparisonStatus.PENDING)

    async def fake_get(db: Any, comparison_id: int) -> _FakeRecord:
        return record

    async def fake_update(
        db: Any,
        comparison: _FakeRecord,
        *,
        status: ComparisonStatus,
        error_message: str | None = None,
        **kwargs: Any,
    ) -> _FakeRecord:
        comparison.status = status
        comparison.error_message = error_message
        return comparison

    async def crashing_runner(comparison_id: int, db: Any) -> None:
        raise exc_factory()

    monkeypatch.setattr(comparison_repo, "get_algorithm_comparison", fake_get)
    monkeypatch.setattr(
        comparison_repo, "update_algorithm_comparison_status", fake_update
    )
    monkeypatch.setattr(comparison_runner, "run_comparison", crashing_runner)

    result = run_comparison_task.run(99)

    assert result == {
        "status": "FAILED",
        "comparison_id": 99,
        "error": expected_error,
    }
    assert record.status == ComparisonStatus.FAILED
    assert record.error_message == expected_error


@pytest.mark.parametrize(
    "terminal_status",
    [ComparisonStatus.COMPLETED, ComparisonStatus.FAILED],
)
def test_comparison_task_fallback_is_idempotent_on_terminal_row(
    monkeypatch: pytest.MonkeyPatch,
    patch_db_bridge: _StubCeleryTask,
    terminal_status: ComparisonStatus,
) -> None:
    record = _FakeRecord(id=99, status=ComparisonStatus.PENDING)
    status_transitions: list[ComparisonStatus] = []

    async def fake_get(db: Any, comparison_id: int) -> _FakeRecord:
        return record

    async def fake_update(
        db: Any,
        comparison: _FakeRecord,
        *,
        status: ComparisonStatus,
        error_message: str | None = None,
        **kwargs: Any,
    ) -> _FakeRecord:
        status_transitions.append(status)
        comparison.status = status
        comparison.error_message = error_message
        return comparison

    async def runner_persists_terminal_then_raises(comparison_id: int, db: Any) -> None:
        record.status = terminal_status
        record.error_message = "persisted by runner"
        raise RuntimeError("late post-commit failure")

    monkeypatch.setattr(comparison_repo, "get_algorithm_comparison", fake_get)
    monkeypatch.setattr(
        comparison_repo, "update_algorithm_comparison_status", fake_update
    )
    monkeypatch.setattr(
        comparison_runner, "run_comparison", runner_persists_terminal_then_raises
    )

    result = run_comparison_task.run(99)

    assert result == {
        "status": "FAILED",
        "comparison_id": 99,
        "error": "late post-commit failure",
    }
    # Only the initial RUNNING transition happened; fallback did NOT overwrite terminal row.
    assert status_transitions == []
    assert record.status == terminal_status
    assert record.error_message == "persisted by runner"


def test_comparison_task_double_fault_returns_structured_failure(
    monkeypatch: pytest.MonkeyPatch,
    patch_db_bridge: _StubCeleryTask,
    caplog: pytest.LogCaptureFixture,
) -> None:
    calls = 0

    async def fake_get(db: Any, comparison_id: int) -> _FakeRecord:
        nonlocal calls
        calls += 1
        if calls == 1:
            return _FakeRecord(id=99, status=ComparisonStatus.PENDING)
        raise ConnectionError("db unreachable during fallback")

    async def fake_update(
        db: Any,
        comparison: _FakeRecord,
        *,
        status: ComparisonStatus,
        error_message: str | None = None,
        **kwargs: Any,
    ) -> _FakeRecord:
        comparison.status = status
        return comparison

    async def crashing_runner(comparison_id: int, db: Any) -> None:
        raise RuntimeError("primary comparison failure")

    monkeypatch.setattr(comparison_repo, "get_algorithm_comparison", fake_get)
    monkeypatch.setattr(
        comparison_repo, "update_algorithm_comparison_status", fake_update
    )
    monkeypatch.setattr(comparison_runner, "run_comparison", crashing_runner)

    with caplog.at_level(logging.ERROR, logger="app.tasks.comparison_task"):
        result = run_comparison_task.run(99)

    assert result == {
        "status": "FAILED",
        "comparison_id": 99,
        "error": "primary comparison failure",
    }
    assert "failed to persist FAILED fallback status" in caplog.text


# ---------------------------------------------------------------------------
# 7. Runs whose worker process was killed
# ---------------------------------------------------------------------------

_RUN_KINDS = [
    (run_simulation_task, simulation_repo, "simulation", SimulationStatus),
    (
        execute_environment_run_task,
        environment_run_repo,
        "environment_run",
        SimulationStatus,
    ),
    (run_comparison_task, comparison_repo, "algorithm_comparison", ComparisonStatus),
]


def _one_record(
    monkeypatch: pytest.MonkeyPatch, repo: Any, kind: str, record: _FakeRecord
) -> None:
    """Make *repo* hold only *record*."""

    async def get(*_: Any, **__: Any) -> _FakeRecord:
        return record

    async def update(
        _db: Any,
        _record: Any,
        *args: Any,
        error_message: str | None = None,
        **kwargs: Any,
    ) -> _FakeRecord:
        record.status = args[0] if args else kwargs["status"]
        record.error_message = error_message
        return record

    monkeypatch.setattr(repo, f"get_{kind}", get)
    monkeypatch.setattr(repo, f"update_{kind}_status", update)


@pytest.mark.parametrize(
    "task,repo,kind,runner,ended",
    [
        (task, repo, kind, runner, ended)
        for task, repo, kind, runner, statuses in (
            (
                run_simulation_task,
                simulation_repo,
                "simulation",
                simulation_runner,
                (SimulationStatus.COMPLETED, SimulationStatus.FAILED),
            ),
            (
                execute_environment_run_task,
                environment_run_repo,
                "environment_run",
                environment_run_runner,
                (SimulationStatus.COMPLETED, SimulationStatus.FAILED),
            ),
            (
                run_experiment_task,
                experiment_repo,
                "experiment",
                experiment_runner,
                (
                    ExperimentStatus.COMPLETED,
                    ExperimentStatus.FAILED,
                    ExperimentStatus.CANCELLED,
                ),
            ),
        )
        for ended in statuses
    ],
)
def test_a_task_answers_how_its_run_ended(
    monkeypatch: pytest.MonkeyPatch,
    patch_db_bridge: _StubCeleryTask,
    task: Any,
    repo: Any,
    kind: str,
    runner: Any,
    ended: Any,
) -> None:
    record = _FakeRecord(id=5, status=None)
    _one_record(monkeypatch, repo, kind, record)
    ran: list[int] = []

    async def run(run_id: int, _db: Any, **_: Any) -> None:
        ran.append(run_id)
        record.status, record.error_message = ended, "It broke"

    monkeypatch.setattr(runner, f"run_{kind}", run)
    answer = task.run(5)

    assert ran == [5]
    assert answer["status"] == ended.value.upper()
    assert answer.get("error") == ("It broke" if ended == type(ended).FAILED else None)


@pytest.mark.parametrize("task,repo,kind,status", _RUN_KINDS)
@pytest.mark.parametrize("ended", ["COMPLETED", "FAILED"])
def test_a_task_that_comes_again_after_its_run_ended_changes_nothing(
    monkeypatch: pytest.MonkeyPatch,
    patch_db_bridge: _StubCeleryTask,
    task: Any,
    repo: Any,
    kind: str,
    status: Any,
    ended: str,
) -> None:
    record = _FakeRecord(id=5, status=status[ended], error_message="It broke")
    _one_record(monkeypatch, repo, kind, record)
    monkeypatch.setattr(repo, f"update_{kind}_status", pytest.fail)

    assert task.run(5)["status"] == ended
    assert (record.status, record.error_message) == (status[ended], "It broke")


@pytest.mark.parametrize("task,repo,kind,status", _RUN_KINDS)
def test_a_run_handed_out_again_after_a_kill_fails(
    monkeypatch: pytest.MonkeyPatch,
    patch_db_bridge: _StubCeleryTask,
    task: Any,
    repo: Any,
    kind: str,
    status: Any,
) -> None:
    record = _FakeRecord(id=5, status=status.RUNNING)
    _one_record(monkeypatch, repo, kind, record)

    assert task.run(5)["status"] == "FAILED"

    assert record.status == status.FAILED
    assert record.error_message == (
        "The run was stopped before it finished. Start it again."
    )


@pytest.mark.parametrize(
    "task,repo,kind,status",
    [
        *_RUN_KINDS,
        (run_experiment_task, experiment_repo, "experiment", ExperimentStatus),
    ],
)
def test_a_run_killed_at_the_time_limit_fails(
    monkeypatch: pytest.MonkeyPatch,
    patch_db_bridge: _StubCeleryTask,
    task: Any,
    repo: Any,
    kind: str,
    status: Any,
) -> None:
    record = _FakeRecord(id=5, status=status.RUNNING)
    _one_record(monkeypatch, repo, kind, record)

    task.on_failure(TimeLimitExceeded(2100), "task-id", (5,), {}, None)

    assert record.status == status.FAILED
    assert record.error_message == (
        "The run was stopped: it took more than 35 minutes."
    )


def test_a_run_has_one_process_at_a_time() -> None:
    """The computer slept during it, or it was started again while its process lived."""
    runs: list[str] = []
    looks: list[int] = []

    def retry(*, countdown: int, max_retries: int) -> Retry:
        assert max_retries > 0
        looks.append(countdown)
        return Retry()

    task = SimpleNamespace(retry=retry)

    def work(name: str) -> Any:
        async def _work() -> None:
            runs.append(name)

        return _work

    first = asyncio.new_event_loop()
    try:
        held = hold_run("simulation:1")
        first.run_until_complete(held.__aenter__())
        with pytest.raises(Retry):
            run_once(task, "simulation:1", work("again"))
        run_once(task, "simulation:2", work("another"))
        assert runs == ["another"] and len(looks) == 1

        # The first process ends, or is killed.
        first.run_until_complete(held.__aexit__(None, None, None))
        run_once(task, "simulation:1", work("again"))
        assert runs == ["another", "again"]
    finally:
        first.close()


@pytest.mark.parametrize("left_by", [Retry, Reject])
@pytest.mark.parametrize(
    "task",
    [
        run_simulation_task,
        run_experiment_task,
        execute_environment_run_task,
        run_comparison_task,
    ],
)
def test_a_run_that_is_left_to_another_process_is_not_failed(
    task: Any,
    left_by: type[Exception],
    patch_db_bridge: _StubCeleryTask,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def left(*_: Any) -> None:
        raise left_by

    monkeypatch.setitem(task.run.__globals__, "run_once", left)
    monkeypatch.setitem(task.run.__globals__, "_mark_failed", pytest.fail)
    with pytest.raises(left_by):
        task.run(1)
