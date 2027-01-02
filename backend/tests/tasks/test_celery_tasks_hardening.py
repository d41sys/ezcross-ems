"""Unit tests for hardened Celery tasks (Issue #364).

Covers all 5 task modules without requiring Postgres, Redis, or a Celery broker:
- app.tasks.agent_task
- app.tasks.demand
- app.tasks.explanation_artifact_task
- app.tasks.forecast_accuracy_task
- app.tasks.shap_task
"""

from __future__ import annotations

import math
import os
import sys
import types
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

# Allow running under `pytest --noconftest` with `unset DATABASE_URL`.
os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+asyncpg://digires:digires_dev@localhost:5432/digires_test",
)
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-unit-tests-only")

from app.models.enums import (  # noqa: E402
    AgentRunState,
    ExplanationArtifactStatus,
    SimulationStatus,
)
from app.services.agent.contracts import ToolCallProposed  # noqa: E402
from app.tasks import (  # noqa: E402
    agent_task,
    demand,
    explanation_artifact_task,
    forecast_accuracy_task,
    shap_task,
)


class _FakeAsyncSession:
    """Minimal async DB session stub tracking commits, rollbacks, and refreshes."""

    def __init__(self, *, execute_result: Any = None) -> None:
        self.commits = 0
        self.rollbacks = 0
        self.refreshes: list[tuple[Any, bool]] = []
        self.execute_result = execute_result
        self.rollback_exc: Exception | None = None
        self.commit_exc: Exception | None = None

    async def __aenter__(self) -> _FakeAsyncSession:
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        return None

    async def commit(self) -> None:
        if self.commit_exc is not None:
            raise self.commit_exc
        self.commits += 1

    async def rollback(self) -> None:
        self.rollbacks += 1
        if self.rollback_exc is not None:
            raise self.rollback_exc

    async def refresh(self, obj: Any, with_for_update: bool = False) -> None:
        self.refreshes.append((obj, with_for_update))

    async def execute(self, _stmt: Any) -> Any:
        return self.execute_result


class _FakeAsyncEngine:
    """Minimal async engine stub tracking disposal."""

    def __init__(self) -> None:
        self.disposed = False

    async def dispose(self) -> None:
        self.disposed = True


class _FakeBoundTask:
    """Minimal bound Celery task stub capturing state transitions."""

    def __init__(self, *, fail_on_update: bool = False) -> None:
        self.states: list[tuple[str | None, dict[str, Any] | None]] = []
        self.fail_on_update = fail_on_update

    def update_state(
        self,
        *,
        state: str | None = None,
        meta: dict[str, Any] | None = None,
    ) -> None:
        if self.fail_on_update:
            raise ValueError("task_id must not be empty. Got None instead.")
        self.states.append((state, meta))


def _make_session_factory(
    session: _FakeAsyncSession,
) -> Any:
    def _factory(*_args: Any, **_kwargs: Any) -> Any:
        def _creator() -> _FakeAsyncSession:
            return session

        return _creator

    return _factory


# ---------------------------------------------------------------------------
# Cross-cutting contract & type-ignore suppression checks
# ---------------------------------------------------------------------------


def test_task_names_and_celery_interface_preserved() -> None:
    expected = {
        agent_task.run_lead_agent: "app.tasks.agent_task.run_lead_agent",
        demand.generate_demand_profiles_task: "demand.generate_profiles",
        explanation_artifact_task.generate_explanation_task: (
            "app.tasks.explanation_artifact_task.generate_explanation_task"
        ),
        forecast_accuracy_task.update_forecast_accuracy: (
            "tasks.update_forecast_accuracy"
        ),
        shap_task.compute_shap_task: "shap.compute_explanation",
    }
    for task_obj, expected_name in expected.items():
        assert task_obj.name == expected_name
        assert callable(task_obj)
        assert callable(task_obj.delay)
        assert callable(task_obj.apply_async)

    assert getattr(shap_task.compute_shap_task, "max_retries", None) == 1


def test_zero_type_ignore_suppressions_in_five_task_modules() -> None:
    tasks_dir = Path(agent_task.__file__).resolve().parent
    for filename in (
        "agent_task.py",
        "demand.py",
        "explanation_artifact_task.py",
        "forecast_accuracy_task.py",
        "shap_task.py",
    ):
        source = (tasks_dir / filename).read_text(encoding="utf-8")
        assert "type: ignore" not in source, f"Found type: ignore in {filename}"


# ---------------------------------------------------------------------------
# 1. agent_task.py
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_agent_execute_lead_run_success(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = _FakeAsyncSession()
    run = SimpleNamespace(
        id=10,
        status=AgentRunState.QUEUED,
        cancellation_requested_at=None,
        started_at=None,
        finished_at=None,
        error_summary=None,
    )
    events_appended: list[tuple[str, dict[str, Any]]] = []
    settled: list[Any] = []

    monkeypatch.setattr(agent_task, "get_run", AsyncMock(return_value=run))
    monkeypatch.setattr(agent_task, "cancel_requested", AsyncMock(return_value=False))

    async def _append(
        _db: Any,
        _run_id: int,
        _conv_id: int,
        event_type: str,
        payload: dict[str, Any],
    ) -> None:
        events_appended.append((event_type, payload))

    monkeypatch.setattr(agent_task, "append_event", _append)
    monkeypatch.setattr(
        agent_task,
        "settle_conversation",
        AsyncMock(side_effect=lambda _db, r: settled.append(r)),
    )
    monkeypatch.setattr(
        "app.services.agent.tool_registry.is_tool_allowed",
        lambda name, _profile: name == "create_experiment",
    )
    monkeypatch.setattr(
        "app.services.experiment_command_service.create_and_enqueue",
        AsyncMock(return_value={"id": 99, "task_id": "celery-99"}),
    )

    gateway = SimpleNamespace(
        stream=AsyncMock(
            return_value=[
                "ignored-text-event",
                ToolCallProposed(call_id="c0", name="disallowed_tool", arguments={}),
                ToolCallProposed(
                    call_id="c1",
                    name="create_experiment",
                    arguments={"name": "exp-1", "engine_id": "innova"},
                ),
            ]
        )
    )

    result = await agent_task.execute_lead_run(
        db,  # type: ignore[arg-type]
        gateway,  # type: ignore[arg-type]
        run_id=10,
        conversation_id=20,
        plan_payload={"objective": "forecast load", "service": "forecasting"},
        user_id=1,
        workspace_id=2,
    )

    assert result == {"status": "completed", "run_id": 10}
    assert run.status == AgentRunState.COMPLETED
    assert run.started_at is not None
    assert run.finished_at is not None
    assert settled == [run]
    assert events_appended == [
        ("experiment_created", {"experiment_id": 99, "task_id": "celery-99"})
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kwargs", "expected_field"),
    [
        (
            {"run_id": 0, "conversation_id": 1, "user_id": 1, "workspace_id": 1},
            "run_id",
        ),
        (
            {"run_id": True, "conversation_id": 1, "user_id": 1, "workspace_id": 1},
            "run_id",
        ),
        (
            {"run_id": 1, "conversation_id": -2, "user_id": 1, "workspace_id": 1},
            "conversation_id",
        ),
        (
            {"run_id": 1, "conversation_id": 1, "user_id": 0, "workspace_id": 1},
            "user_id",
        ),
        (
            {"run_id": 1, "conversation_id": 1, "user_id": 1, "workspace_id": False},
            "workspace_id",
        ),
    ],
)
async def test_agent_execute_lead_run_rejects_invalid_ids(
    kwargs: dict[str, Any],
    expected_field: str,
) -> None:
    db = _FakeAsyncSession()
    gateway = SimpleNamespace(stream=AsyncMock())

    result = await agent_task.execute_lead_run(
        db,  # type: ignore[arg-type]
        gateway,  # type: ignore[arg-type]
        plan_payload={},
        **kwargs,
    )

    assert result["status"] == "failed"
    assert expected_field in result["error"]
    gateway.stream.assert_not_awaited()


@pytest.mark.asyncio
async def test_agent_execute_lead_run_not_found_and_non_queued(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = _FakeAsyncSession()
    gateway = SimpleNamespace(stream=AsyncMock())

    monkeypatch.setattr(agent_task, "get_run", AsyncMock(return_value=None))
    missing = await agent_task.execute_lead_run(
        db,  # type: ignore[arg-type]
        gateway,  # type: ignore[arg-type]
        1,
        2,
        {},
        3,
        4,
    )
    assert missing == {"error": "Run not found"}

    already_done = SimpleNamespace(
        id=1, status=AgentRunState.COMPLETED, cancellation_requested_at=None
    )
    monkeypatch.setattr(agent_task, "get_run", AsyncMock(return_value=already_done))
    res = await agent_task.execute_lead_run(
        db,  # type: ignore[arg-type]
        gateway,  # type: ignore[arg-type]
        1,
        2,
        {},
        3,
        4,
    )
    assert res == {"status": AgentRunState.COMPLETED, "run_id": 1}
    assert db.rollbacks == 1
    gateway.stream.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad_payload",
    [
        None,
        ["not", "a", "dict"],
        {"objective": "bad", "threshold": float("nan")},
        {"nested": {"limit": float("inf")}},
    ],
)
async def test_agent_execute_lead_run_rejects_malformed_or_non_finite_plan_payload(
    monkeypatch: pytest.MonkeyPatch,
    bad_payload: Any,
) -> None:
    db = _FakeAsyncSession()
    run = SimpleNamespace(
        id=15,
        status=AgentRunState.QUEUED,
        cancellation_requested_at=None,
        finished_at=None,
        error_summary=None,
    )
    settled: list[Any] = []
    monkeypatch.setattr(agent_task, "get_run", AsyncMock(return_value=run))
    monkeypatch.setattr(
        agent_task,
        "settle_conversation",
        AsyncMock(side_effect=lambda _db, r: settled.append(r)),
    )
    gateway = SimpleNamespace(stream=AsyncMock())

    result = await agent_task.execute_lead_run(
        db,  # type: ignore[arg-type]
        gateway,  # type: ignore[arg-type]
        15,
        2,
        bad_payload,
        3,
        4,
    )

    assert result["status"] == "failed"
    assert result["run_id"] == 15
    assert run.status == AgentRunState.FAILED
    assert run.finished_at is not None
    assert settled == [run]
    gateway.stream.assert_not_awaited()


@pytest.mark.asyncio
async def test_agent_execute_lead_run_guards_tool_arguments_and_redacts_tool_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = _FakeAsyncSession()
    run = SimpleNamespace(
        id=16,
        status=AgentRunState.QUEUED,
        cancellation_requested_at=None,
        started_at=None,
        finished_at=None,
        error_summary=None,
    )
    events_appended: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(agent_task, "get_run", AsyncMock(return_value=run))
    monkeypatch.setattr(agent_task, "cancel_requested", AsyncMock(return_value=False))
    monkeypatch.setattr(agent_task, "settle_conversation", AsyncMock())
    monkeypatch.setattr(
        "app.services.agent.tool_registry.is_tool_allowed", lambda *_: True
    )

    async def _append(
        _db: Any,
        _run_id: int,
        _conv_id: int,
        event_type: str,
        payload: dict[str, Any],
    ) -> None:
        events_appended.append((event_type, payload))

    monkeypatch.setattr(agent_task, "append_event", _append)

    enqueue_mock = AsyncMock(
        side_effect=[
            RuntimeError("upstream failed with Bearer topsecret99 and api_key=hunter2"),
            {"id": 1},  # missing task_id
        ]
    )
    monkeypatch.setattr(
        "app.services.experiment_command_service.create_and_enqueue",
        enqueue_mock,
    )

    # The ToolCallProposed contract owns non-finite argument rejection; the lead
    # run still refuses non-finite arguments from calls that bypassed it.
    with pytest.raises(ValueError, match="non-finite"):
        ToolCallProposed(
            call_id="c-nan",
            name="create_experiment",
            arguments={"horizon": float("nan")},
        )
    nan_call = ToolCallProposed(call_id="c-nan", name="create_experiment", arguments={})
    object.__setattr__(nan_call, "arguments", {"horizon": float("nan")})

    gateway = SimpleNamespace(
        stream=AsyncMock(
            return_value=[
                ToolCallProposed(
                    call_id="c-spoof",
                    name="create_experiment",
                    arguments={"created_by": 999, "name": "spoof"},
                ),
                nan_call,
                ToolCallProposed(
                    call_id="c-fail",
                    name="create_experiment",
                    arguments={"name": "valid"},
                ),
                ToolCallProposed(
                    call_id="c-bad-resp",
                    name="create_experiment",
                    arguments={"name": "valid-2"},
                ),
            ]
        )
    )

    result = await agent_task.execute_lead_run(
        db,  # type: ignore[arg-type]
        gateway,  # type: ignore[arg-type]
        16,
        2,
        {"objective": "run"},
        3,
        4,
    )

    assert result == {"status": "completed", "run_id": 16}
    assert enqueue_mock.await_count == 2
    assert len(events_appended) == 4
    assert all(ev_type == "tool_error" for ev_type, _ in events_appended)
    assert "created_by" in events_appended[0][1]["message"]
    assert "non-finite" in events_appended[1][1]["message"]
    assert "topsecret99" not in events_appended[2][1]["message"]
    assert "hunter2" not in events_appended[2][1]["message"]
    assert "[REDACTED]" in events_appended[2][1]["message"]
    assert "malformed" in events_appended[3][1]["message"]
    assert db.rollbacks >= 2


@pytest.mark.asyncio
async def test_agent_execute_lead_run_marks_failed_and_redacts_secrets_without_clobbering_cancel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = _FakeAsyncSession()
    run = SimpleNamespace(
        id=17,
        status=AgentRunState.QUEUED,
        cancellation_requested_at=None,
        started_at=None,
        finished_at=None,
        error_summary=None,
    )
    monkeypatch.setattr(agent_task, "get_run", AsyncMock(return_value=run))
    monkeypatch.setattr(agent_task, "settle_conversation", AsyncMock())

    gateway = SimpleNamespace(
        stream=AsyncMock(
            side_effect=RuntimeError(
                "Connection failed to postgresql+asyncpg://admin:superpass@db:5432/app\n"
                "token=secret_value sk-abcdefgh12345678"
            )
        )
    )

    result = await agent_task.execute_lead_run(
        db,  # type: ignore[arg-type]
        gateway,  # type: ignore[arg-type]
        17,
        2,
        {},
        3,
        4,
    )

    assert result["status"] == "failed"
    assert result["run_id"] == 17
    assert "superpass" not in result["error"]
    assert "secret_value" not in result["error"]
    assert "sk-abcdefgh12345678" not in result["error"]
    assert "\n" not in result["error"]
    assert run.status == AgentRunState.FAILED
    assert run.error_summary is not None
    assert "superpass" not in run.error_summary

    # Verify concurrent CANCELLED state is never clobbered by _mark_run_failed.
    cancelled_run = SimpleNamespace(
        id=18, status=AgentRunState.CANCELLED, error_summary=None, finished_at=None
    )
    monkeypatch.setattr(agent_task, "get_run", AsyncMock(return_value=cancelled_run))
    await agent_task._mark_run_failed(db, 18, 3, 4, "late error")  # type: ignore[arg-type]
    assert cancelled_run.status == AgentRunState.CANCELLED
    assert cancelled_run.error_summary is None


def test_agent_run_lead_agent_marks_failed_on_adapter_init_and_disposes_engine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.repositories.run_lock.hold_run", lambda _: nullcontext())
    engine = _FakeAsyncEngine()
    db = _FakeAsyncSession()
    run = SimpleNamespace(
        id=21,
        status=AgentRunState.QUEUED,
        cancellation_requested_at=None,
        finished_at=None,
        error_summary=None,
    )

    monkeypatch.setattr(agent_task, "create_async_engine", lambda _url: engine)
    monkeypatch.setattr(agent_task, "async_sessionmaker", _make_session_factory(db))
    monkeypatch.setattr(agent_task, "get_run", AsyncMock(return_value=run))
    monkeypatch.setattr(agent_task, "settle_conversation", AsyncMock())
    monkeypatch.setattr(
        "app.services.agent.providers.create_configured_adapter",
        MagicMock(side_effect=RuntimeError("missing api_key=my_live_key")),
    )

    result = agent_task.run_lead_agent(21, 5, {"objective": "test"}, 1, 2)

    assert result["status"] == "failed"
    assert result["run_id"] == 21
    assert "my_live_key" not in result["error"]
    assert run.status == AgentRunState.FAILED
    assert engine.disposed is True


def test_agent_run_lead_agent_propagates_keyboard_interrupt_and_disposes_engine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.repositories.run_lock.hold_run", lambda _: nullcontext())
    engine = _FakeAsyncEngine()
    db = _FakeAsyncSession()

    monkeypatch.setattr(agent_task, "create_async_engine", lambda _url: engine)
    monkeypatch.setattr(agent_task, "async_sessionmaker", _make_session_factory(db))
    monkeypatch.setattr(
        "app.services.agent.providers.create_configured_adapter",
        MagicMock(side_effect=KeyboardInterrupt("stop")),
    )

    with pytest.raises(KeyboardInterrupt):
        agent_task.run_lead_agent(22, 5, {}, 1, 2)

    assert engine.disposed is True


# ---------------------------------------------------------------------------
# 2. demand.py
# ---------------------------------------------------------------------------


def test_demand_generate_profiles_success_and_state_progress() -> None:
    result = demand.generate_demand_profiles_task(42, " nl ")

    assert result["status"] == "complete"
    assert result["environment_id"] == 42
    assert result["profiles_count"] == 2

    heating = result["profiles"]["heating"]
    electricity = result["profiles"]["electricity"]
    assert heating["demand_type"] == "SPACE_HEATING"
    assert heating["resolution"] == "hourly"
    assert len(heating["values"]) == 8760
    assert heating["peak_kw"] == max(heating["values"])
    assert math.isclose(heating["annual_kwh"], math.fsum(heating["values"]))

    assert electricity["demand_type"] == "ELECTRICITY"
    assert len(electricity["values"]) == 8760
    assert electricity["peak_kw"] == max(electricity["values"])
    assert math.isclose(electricity["annual_kwh"], math.fsum(electricity["values"]))


def test_demand_generate_profiles_records_progress_updates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_self = _FakeBoundTask()
    monkeypatch.setattr(
        demand.generate_demand_profiles_task,
        "update_state",
        fake_self.update_state,
    )

    result = demand.generate_demand_profiles_task(7, "SE")

    assert result["status"] == "complete"
    percents = [
        meta["percent"]
        for state, meta in fake_self.states
        if state == "PROGRESS" and meta is not None
    ]
    assert percents == [0, 20, 60, 90]


@pytest.mark.parametrize(
    ("env_id", "country"),
    [
        (0, "NL"),
        (-1, "NL"),
        (True, "NL"),
        ("42", "NL"),
        (1, ""),
        (1, "   "),
        (1, "XX"),
        (1, None),
    ],
)
def test_demand_generate_profiles_rejects_invalid_inputs(
    env_id: Any,
    country: Any,
) -> None:
    result = demand.generate_demand_profiles_task(env_id, country)

    assert result["status"] == "failed"
    assert result["profiles_count"] == 0
    assert result["environment_id"] == env_id
    assert "error" in result and result["error"]


@pytest.mark.parametrize(
    ("target_attr", "bad_return"),
    [
        (
            "app.services.calculations.outdoor_temperature.generate_temperature_profile",
            [10.0, float("nan")],
        ),
        (
            "app.services.calculations.outdoor_temperature.generate_temperature_profile",
            [],
        ),
        (
            "app.services.calculations.demand_heating.generate_heating_profile",
            [1.0, -0.5],
        ),
        (
            "app.services.calculations.demand_electricity.generate_electricity_profile",
            [1.0, float("inf")],
        ),
        (
            "app.services.calculations.demand_electricity.generate_electricity_profile",
            [True, 1.0],
        ),
    ],
)
def test_demand_generate_profiles_rejects_non_finite_or_malformed_series(
    monkeypatch: pytest.MonkeyPatch,
    target_attr: str,
    bad_return: Any,
) -> None:
    monkeypatch.setattr(target_attr, lambda *_args, **_kwargs: bad_return)

    result = demand.generate_demand_profiles_task(5, "BE")

    assert result["status"] == "failed"
    assert result["profiles_count"] == 0


def test_demand_generate_profiles_redacts_secrets_and_propagates_keyboard_interrupt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.services.calculations.outdoor_temperature.generate_temperature_profile",
        MagicMock(
            side_effect=RuntimeError("weather API failed: Bearer secret-weather-tok")
        ),
    )
    failed = demand.generate_demand_profiles_task(5, "NL")
    assert failed["status"] == "failed"
    assert "secret-weather-tok" not in failed["error"]
    assert "[REDACTED]" in failed["error"]

    monkeypatch.setattr(
        "app.services.calculations.outdoor_temperature.generate_temperature_profile",
        MagicMock(side_effect=KeyboardInterrupt("abort")),
    )
    with pytest.raises(KeyboardInterrupt):
        demand.generate_demand_profiles_task(5, "NL")


# ---------------------------------------------------------------------------
# 3. explanation_artifact_task.py
# ---------------------------------------------------------------------------


def test_explanation_artifact_task_success_and_disposes_engine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = _FakeAsyncEngine()
    db = _FakeAsyncSession()
    expected = {"artifact_id": 77, "status": "ready", "version": 1}

    monkeypatch.setattr(
        explanation_artifact_task, "create_async_engine", lambda _url: engine
    )
    monkeypatch.setattr(
        explanation_artifact_task, "async_sessionmaker", _make_session_factory(db)
    )
    gen_mock = AsyncMock(return_value=expected)
    monkeypatch.setattr(
        "app.services.explanations.service.generate_explanation",
        gen_mock,
    )

    result = explanation_artifact_task.generate_explanation_task(
        10, 2, 3, " forecasting ", " load ", False
    )

    assert result == expected
    assert engine.disposed is True
    gen_mock.assert_awaited_once_with(
        db,
        experiment_id=10,
        workspace_id=2,
        owner_id=3,
        workload="forecasting",
        target="load",
        force=False,
    )


@pytest.mark.parametrize(
    "args",
    [
        (0, 1, 1, "forecasting", "load", False),
        (True, 1, 1, "forecasting", "load", False),
        (1, -1, 1, "forecasting", "load", False),
        (1, 1, 0, "forecasting", "load", False),
        (1, 1, 1, "   ", "load", False),
        (1, 1, 1, "forecasting", "", False),
        (1, 1, 1, "forecasting", "load", "yes"),
    ],
)
def test_explanation_artifact_task_rejects_invalid_inputs_without_opening_db(
    monkeypatch: pytest.MonkeyPatch,
    args: tuple[Any, ...],
) -> None:
    engine_factory = MagicMock()
    monkeypatch.setattr(
        explanation_artifact_task, "create_async_engine", engine_factory
    )

    result = explanation_artifact_task.generate_explanation_task(*args)

    assert result["status"] == "failed"
    assert "error" in result
    engine_factory.assert_not_called()


def test_explanation_artifact_task_rolls_back_marks_active_artifact_failed_and_redacts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = _FakeAsyncEngine()
    db = _FakeAsyncSession()
    active_artifact = SimpleNamespace(
        id=55,
        status=ExplanationArtifactStatus.COMPUTING,
        error=None,
    )

    monkeypatch.setattr(
        explanation_artifact_task, "create_async_engine", lambda _url: engine
    )
    monkeypatch.setattr(
        explanation_artifact_task, "async_sessionmaker", _make_session_factory(db)
    )
    monkeypatch.setattr(
        "app.services.explanations.service.generate_explanation",
        AsyncMock(
            side_effect=RuntimeError(
                "DB error on postgresql+asyncpg://digires:topsecret@localhost/db"
            )
        ),
    )
    monkeypatch.setattr(
        "app.repositories.explanation_artifact_repository.get_artifact_for_experiment",
        AsyncMock(return_value=active_artifact),
    )

    result = explanation_artifact_task.generate_explanation_task(
        10, 2, 3, "forecasting", "load", True
    )

    assert result["status"] == "failed"
    assert result["experiment_id"] == 10
    assert "topsecret" not in result["error"]
    assert "[REDACTED]" in result["error"]
    assert active_artifact.status == ExplanationArtifactStatus.FAILED
    assert active_artifact.error is not None
    assert "topsecret" not in active_artifact.error
    assert db.rollbacks == 1
    assert db.commits == 1
    assert engine.disposed is True


def test_explanation_artifact_task_rejects_non_finite_result_and_preserves_ready_artifact(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = _FakeAsyncEngine()
    db = _FakeAsyncSession()
    ready_artifact = SimpleNamespace(
        id=56,
        status=ExplanationArtifactStatus.READY,
        error=None,
    )

    monkeypatch.setattr(
        explanation_artifact_task, "create_async_engine", lambda _url: engine
    )
    monkeypatch.setattr(
        explanation_artifact_task, "async_sessionmaker", _make_session_factory(db)
    )
    monkeypatch.setattr(
        "app.services.explanations.service.generate_explanation",
        AsyncMock(return_value={"artifact_id": 56, "score": float("nan")}),
    )
    monkeypatch.setattr(
        "app.repositories.explanation_artifact_repository.get_artifact_for_experiment",
        AsyncMock(return_value=ready_artifact),
    )

    result = explanation_artifact_task.generate_explanation_task(
        11, 2, 3, "forecasting", "load", False
    )

    assert result["status"] == "failed"
    assert "non-finite" in result["error"]
    assert ready_artifact.status == ExplanationArtifactStatus.READY
    assert engine.disposed is True


def test_explanation_artifact_task_propagates_system_exit_and_disposes_engine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = _FakeAsyncEngine()
    db = _FakeAsyncSession()
    monkeypatch.setattr(
        explanation_artifact_task, "create_async_engine", lambda _url: engine
    )
    monkeypatch.setattr(
        explanation_artifact_task, "async_sessionmaker", _make_session_factory(db)
    )
    monkeypatch.setattr(
        "app.services.explanations.service.generate_explanation",
        AsyncMock(side_effect=SystemExit(1)),
    )

    with pytest.raises(SystemExit):
        explanation_artifact_task.generate_explanation_task(
            12, 2, 3, "forecasting", "load", False
        )

    assert engine.disposed is True


# ---------------------------------------------------------------------------
# 4. forecast_accuracy_task.py
# ---------------------------------------------------------------------------


def test_forecast_accuracy_task_success_and_disposes_engine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = _FakeAsyncEngine()
    db = _FakeAsyncSession()

    class _FakeService:
        def __init__(self, _db: Any) -> None:
            pass

        async def run_daily_accuracy_update(
            self, lookback_hours: int = 24
        ) -> dict[str, Any]:
            assert lookback_hours == 24
            return {
                "processed_count": 48,
                "experiments_updated": [1, 2],
                "degradation_alerts": [
                    {"experiment_id": 2, "degraded": True, "delta_pct": 22.5}
                ],
            }

    monkeypatch.setattr(
        forecast_accuracy_task, "create_async_engine", lambda _url: engine
    )
    monkeypatch.setattr(
        forecast_accuracy_task, "async_sessionmaker", _make_session_factory(db)
    )
    monkeypatch.setattr(forecast_accuracy_task, "ForecastAccuracyService", _FakeService)

    result = forecast_accuracy_task.update_forecast_accuracy()

    assert result == {
        "processed_count": 48,
        "experiments_updated": [1, 2],
        "degradation_alerts": [
            {"experiment_id": 2, "degraded": True, "delta_pct": 22.5}
        ],
    }
    assert engine.disposed is True


@pytest.mark.parametrize(
    "bad_payload",
    [
        "not-a-dict",
        {"processed_count": -1, "experiments_updated": [], "degradation_alerts": []},
        {"processed_count": True, "experiments_updated": [], "degradation_alerts": []},
        {
            "processed_count": 1,
            "experiments_updated": [0],
            "degradation_alerts": [],
        },
        {
            "processed_count": 1,
            "experiments_updated": [1],
            "degradation_alerts": ["not-a-dict"],
        },
        {
            "processed_count": 1,
            "experiments_updated": [1],
            "degradation_alerts": [{"experiment_id": 1, "smape": float("nan")}],
        },
    ],
)
def test_forecast_accuracy_task_rejects_malformed_or_non_finite_result(
    monkeypatch: pytest.MonkeyPatch,
    bad_payload: Any,
) -> None:
    engine = _FakeAsyncEngine()
    db = _FakeAsyncSession()

    class _BadService:
        def __init__(self, _db: Any) -> None:
            pass

        async def run_daily_accuracy_update(self, lookback_hours: int = 24) -> Any:
            return bad_payload

    monkeypatch.setattr(
        forecast_accuracy_task, "create_async_engine", lambda _url: engine
    )
    monkeypatch.setattr(
        forecast_accuracy_task, "async_sessionmaker", _make_session_factory(db)
    )
    monkeypatch.setattr(forecast_accuracy_task, "ForecastAccuracyService", _BadService)

    result = forecast_accuracy_task.update_forecast_accuracy()

    assert result["status"] == "failed"
    assert result["processed_count"] == 0
    assert result["experiments_updated"] == []
    assert result["degradation_alerts"] == []
    assert db.rollbacks == 1
    assert engine.disposed is True


@pytest.mark.asyncio
@pytest.mark.parametrize("bad_hours", [0, -5, True, 99999])
async def test_forecast_accuracy_rejects_invalid_lookback_hours(
    bad_hours: Any,
) -> None:
    result = await forecast_accuracy_task._run_accuracy_update(lookback_hours=bad_hours)
    assert result["status"] == "failed"
    assert result["processed_count"] == 0
    assert "lookback_hours" in result["error"]


def test_forecast_accuracy_task_handles_exception_redacts_secrets_and_propagates_interrupt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = _FakeAsyncEngine()
    db = _FakeAsyncSession()

    class _FailingService:
        def __init__(self, _db: Any) -> None:
            pass

        async def run_daily_accuracy_update(
            self, lookback_hours: int = 24
        ) -> dict[str, Any]:
            raise RuntimeError("failed connecting redis://:supersecret@redis:6379/0")

    monkeypatch.setattr(
        forecast_accuracy_task, "create_async_engine", lambda _url: engine
    )
    monkeypatch.setattr(
        forecast_accuracy_task, "async_sessionmaker", _make_session_factory(db)
    )
    monkeypatch.setattr(
        forecast_accuracy_task, "ForecastAccuracyService", _FailingService
    )

    result = forecast_accuracy_task.update_forecast_accuracy()
    assert result["status"] == "failed"
    assert "supersecret" not in result["error"]
    assert "[REDACTED]" in result["error"]
    assert db.rollbacks == 1
    assert engine.disposed is True

    engine2 = _FakeAsyncEngine()
    monkeypatch.setattr(
        forecast_accuracy_task, "create_async_engine", lambda _url: engine2
    )

    class _InterruptService:
        def __init__(self, _db: Any) -> None:
            pass

        async def run_daily_accuracy_update(
            self, lookback_hours: int = 24
        ) -> dict[str, Any]:
            raise KeyboardInterrupt("halt")

    monkeypatch.setattr(
        forecast_accuracy_task, "ForecastAccuracyService", _InterruptService
    )
    with pytest.raises(KeyboardInterrupt):
        forecast_accuracy_task.update_forecast_accuracy()
    assert engine2.disposed is True


# ---------------------------------------------------------------------------
# 5. shap_task.py
# ---------------------------------------------------------------------------


def _make_valid_simulation(**overrides: Any) -> SimpleNamespace:
    horizon = overrides.get("horizon_hours", 4)
    dispatch_len = (
        horizon
        if isinstance(horizon, int) and not isinstance(horizon, bool) and horizon > 0
        else 4
    )
    base: dict[str, Any] = {
        "id": 42,
        "strategy_id": 7,
        "status": SimulationStatus.COMPLETED,
        "horizon_hours": horizon,
        "pv_factor": 1.0,
        # Keys as simulation_runner persists them.
        "forecast_data": {
            # Include negative EU SDAC import/export prices to verify acceptance.
            "tariffs": {
                "import_prices": [-0.05, 0.15, 0.25, 0.30],
                "export_prices": [-0.02, 0.05, 0.10, 0.12],
            },
            "demand": [2.0, 3.0, 2.5, 4.0],
            "pv": [0.0, 1.5, 3.0, 0.5],
            "assets": [
                {
                    "asset_id": 1,
                    "asset_type": "BATTERY",
                    "capacity_kw": 5.0,
                    "capacity_kwh": 10.0,
                }
            ],
        },
        "dispatch": [
            {
                "hour": h,
                "pv_kw": 1.0,
                "battery_charge_kw": 0.5,
                "battery_discharge_kw": 0.0,
                "grid_import_kw": 2.0,
                "grid_export_kw": 0.0,
                "battery_soc": 0.5,
            }
            for h in range(dispatch_len)
        ],
        "kpis": {
            "total_cost_eur": -1.25,
            "grid_import_kwh": 8.0,
            "grid_export_kwh": 0.0,
            "self_consumption_pct": 80.0,
            "self_sufficiency_pct": 40.0,
            "peak_import_kw": 2.0,
        },
        "solve_time_s": 1.2,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def _wire_shap_db(
    monkeypatch: pytest.MonkeyPatch,
    sim: Any,
) -> _FakeAsyncSession:
    scalar_result = SimpleNamespace(scalar_one_or_none=lambda: sim)
    db = _FakeAsyncSession(execute_result=scalar_result)
    monkeypatch.setattr("app.core.database.AsyncSessionLocal", lambda: db)
    monkeypatch.setattr(
        shap_task,
        "run_async_task",
        lambda coro_factory: _run_coro_sync(coro_factory),
    )
    return db


def _run_coro_sync(coro_factory: Any) -> Any:
    import asyncio

    return asyncio.run(coro_factory())


@pytest.mark.parametrize(
    ("sim_id", "algorithm", "force"),
    [
        (0, "sac", False),
        (-3, "sac", False),
        (True, "sac", False),
        (1, "", False),
        (1, "milp", False),
        (1, "../etc/passwd", False),
        (1, "sac", "true"),
    ],
)
def test_shap_task_rejects_invalid_inputs_immediately(
    monkeypatch: pytest.MonkeyPatch,
    sim_id: Any,
    algorithm: Any,
    force: Any,
) -> None:
    run_mock = MagicMock()
    monkeypatch.setattr(shap_task, "run_async_task", run_mock)

    result = shap_task.compute_shap_task(sim_id, algorithm, force)

    assert result["status"] == "FAILED"
    assert result["simulation_id"] == sim_id
    assert result["algorithm"] == algorithm
    assert "error" in result and result["error"]
    run_mock.assert_not_called()


def test_shap_task_cache_hit_skips_model_load(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sim = _make_valid_simulation()
    _wire_shap_db(monkeypatch, sim)

    cached_row = SimpleNamespace(id=321)
    monkeypatch.setattr(
        "app.repositories.explanation_repository.get_shap_by_state_hash",
        AsyncMock(return_value=cached_row),
    )
    load_mock = MagicMock()
    monkeypatch.setattr(shap_task, "_load_rl_model", load_mock)

    result = shap_task.compute_shap_task(42, " SAC ", force_recompute=False)

    assert result == {
        "status": "CACHED",
        "simulation_id": 42,
        "explanation_id": 321,
    }
    load_mock.assert_not_called()


@pytest.mark.parametrize("algorithm_input", ["sac", "PPO"])
def test_shap_task_full_computation_success_for_sac_and_ppo(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    algorithm_input: str,
) -> None:
    sim = _make_valid_simulation()
    _wire_shap_db(monkeypatch, sim)
    monkeypatch.chdir(tmp_path)

    alg_norm = algorithm_input.lower()
    model_file = tmp_path / "models" / alg_norm / "latest.zip"
    model_file.parent.mkdir(parents=True, exist_ok=True)
    model_file.write_bytes(b"fake-zip")

    loaded_with: list[tuple[str, str]] = []
    fake_sb3 = types.ModuleType("stable_baselines3")

    class _FakeSAC:
        @staticmethod
        def load(path: str) -> str:
            loaded_with.append(("sac", path))
            return "sac-model"

    class _FakePPO:
        @staticmethod
        def load(path: str) -> str:
            loaded_with.append(("ppo", path))
            return "ppo-model"

    fake_sb3.SAC = _FakeSAC  # type: ignore[attr-defined]
    fake_sb3.PPO = _FakePPO  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "stable_baselines3", fake_sb3)

    monkeypatch.setattr(
        "app.repositories.explanation_repository.get_shap_by_state_hash",
        AsyncMock(return_value=None),
    )

    class _FakeShapService:
        def __init__(self, _cache: Any) -> None:
            pass

        async def explain_solution(self, **_kwargs: Any) -> list[dict[str, Any]]:
            return [{"hour": 0, "shap_values": [0.4, 0.2]}]

        def aggregate_temporal(
            self, _explanations: Any, period: str = "daily"
        ) -> dict[str, Any]:
            assert period == "daily"
            return {"daily": {"pv": 0.4, "price": 0.2}}

        def get_top_features(
            self, _explanations: Any, top_k: int = 5
        ) -> list[tuple[str, float]]:
            return [("pv", 0.4), ("price", 0.2)]

    monkeypatch.setattr("app.services.cache_service.CacheService", lambda: object())
    monkeypatch.setattr(
        "app.services.shap_explainer.ShapExplainerService", _FakeShapService
    )
    monkeypatch.setattr(
        "app.repositories.explanation_repository.create_shap_explanation",
        AsyncMock(return_value=SimpleNamespace(id=555)),
    )

    result = shap_task.compute_shap_task(42, algorithm_input, force_recompute=False)

    assert result["status"] == "COMPLETED"
    assert result["simulation_id"] == 42
    assert result["explanation_id"] == 555
    assert result["top_features"] == ["pv", "price"]
    assert result["computation_time_s"] >= 0.0
    assert loaded_with == [(alg_norm, str(Path("models") / alg_norm / "latest.zip"))]


@pytest.mark.parametrize(
    ("sim_override", "expected_error_fragment"),
    [
        (None, "not found"),
        ({"status": SimulationStatus.RUNNING}, "not completed"),
        ({"kpis": {"total_cost_eur": float("nan")}}, "kpis"),
        ({"kpis": ["bad-kpis"]}, "kpis"),
        ({"horizon_hours": 0}, "horizon_hours"),
        ({"horizon_hours": True}, "horizon_hours"),
        ({"forecast_data": ["not-a-dict"]}, "forecast_data"),
        (
            {"forecast_data": {"tariffs": {"import_prices": [0.25, 0.25]}}},
            "shorter than horizon",
        ),
        (
            {"forecast_data": {"demand": [1.0, float("nan"), 1.0, 1.0]}},
            "non-finite",
        ),
        (
            {"forecast_data": {"pv": [1.0, -1.0, 1.0, 1.0]}},
            "non-negative",
        ),
        ({"forecast_data": {"assets": ["not-a-dict"]}}, "assets[0]"),
        ({"dispatch": []}, "dispatch"),
        (
            {"dispatch": [{"hour": 0, "pv_kw": float("inf")}]},
            "non-finite",
        ),
        ({"solve_time_s": float("nan")}, "solve_time_s"),
    ],
)
def test_shap_task_rejects_malformed_simulation_payloads_and_rolls_back(
    monkeypatch: pytest.MonkeyPatch,
    sim_override: dict[str, Any] | None,
    expected_error_fragment: str,
) -> None:
    sim = None if sim_override is None else _make_valid_simulation(**sim_override)
    db = _wire_shap_db(monkeypatch, sim)

    monkeypatch.setattr(
        "app.repositories.explanation_repository.get_shap_by_state_hash",
        AsyncMock(return_value=None),
    )
    load_mock = MagicMock()
    monkeypatch.setattr(shap_task, "_load_rl_model", load_mock)

    result = shap_task.compute_shap_task(42, "sac", force_recompute=False)

    assert result["status"] == "FAILED"
    assert result["simulation_id"] == 42
    assert result["algorithm"] == "sac"
    assert expected_error_fragment in result["error"].lower()
    assert db.rollbacks == 1
    load_mock.assert_not_called()


def test_shap_task_rejects_non_finite_aggregated_output_redacts_errors_and_propagates_interrupt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sim = _make_valid_simulation()
    db = _wire_shap_db(monkeypatch, sim)

    monkeypatch.setattr(
        "app.repositories.explanation_repository.get_shap_by_state_hash",
        AsyncMock(return_value=None),
    )
    monkeypatch.setattr(shap_task, "_load_rl_model", lambda *_args: object())

    class _NanShapService:
        def __init__(self, _cache: Any) -> None:
            pass

        async def explain_solution(self, **_kwargs: Any) -> list[dict[str, Any]]:
            return [{"hour": 0}]

        def aggregate_temporal(
            self, _explanations: Any, period: str = "daily"
        ) -> dict[str, Any]:
            return {"daily": {"pv": float("nan")}}

    create_mock = AsyncMock()
    monkeypatch.setattr("app.services.cache_service.CacheService", lambda: object())
    monkeypatch.setattr(
        "app.services.shap_explainer.ShapExplainerService", _NanShapService
    )
    monkeypatch.setattr(
        "app.repositories.explanation_repository.create_shap_explanation",
        create_mock,
    )

    result = shap_task.compute_shap_task(42, "sac", force_recompute=True)
    assert result["status"] == "FAILED"
    assert "non-finite" in result["error"]
    assert db.rollbacks == 1
    create_mock.assert_not_awaited()

    # Secret redaction on exception.
    monkeypatch.setattr(
        shap_task,
        "_load_rl_model",
        MagicMock(side_effect=RuntimeError("S3 failed: Bearer secret-s3-token")),
    )
    redacted = shap_task.compute_shap_task(42, "sac", force_recompute=True)
    assert redacted["status"] == "FAILED"
    assert "secret-s3-token" not in redacted["error"]
    assert "[REDACTED]" in redacted["error"]

    # KeyboardInterrupt must propagate untouched.
    monkeypatch.setattr(
        shap_task,
        "_load_rl_model",
        MagicMock(side_effect=KeyboardInterrupt("shutdown")),
    )
    with pytest.raises(KeyboardInterrupt):
        shap_task.compute_shap_task(42, "sac", force_recompute=True)


# ---------------------------------------------------------------------------
# Additional branch & edge-case coverage across all 5 modules
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_agent_cancellation_checkpoints_and_failure_persistence_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Pre-start cancellation_requested_at set on QUEUED run
    db = _FakeAsyncSession()
    pre_cancelled = SimpleNamespace(
        id=30,
        status=AgentRunState.QUEUED,
        cancellation_requested_at="2026-01-01T00:00:00Z",
    )
    finish_mock = AsyncMock()
    monkeypatch.setattr(agent_task, "get_run", AsyncMock(return_value=pre_cancelled))
    monkeypatch.setattr(agent_task, "finish_cancelled_run", finish_mock)
    gateway = SimpleNamespace(stream=AsyncMock())

    res = await agent_task.execute_lead_run(
        db,  # type: ignore[arg-type]
        gateway,  # type: ignore[arg-type]
        30,
        1,
        {},
        1,
        1,
    )
    assert res == {"status": AgentRunState.CANCELLED, "run_id": 30}
    finish_mock.assert_awaited_once()
    gateway.stream.assert_not_awaited()

    # 2. Mid-run cancel before tool call
    db2 = _FakeAsyncSession()
    run2 = SimpleNamespace(
        id=31,
        status=AgentRunState.QUEUED,
        cancellation_requested_at=None,
        started_at=None,
        finished_at=None,
    )
    finish_mock2 = AsyncMock()
    monkeypatch.setattr(agent_task, "get_run", AsyncMock(return_value=run2))
    monkeypatch.setattr(agent_task, "finish_cancelled_run", finish_mock2)
    monkeypatch.setattr(agent_task, "cancel_requested", AsyncMock(return_value=True))
    monkeypatch.setattr(
        "app.services.agent.tool_registry.is_tool_allowed", lambda *_: True
    )
    enqueue_mock = AsyncMock()
    monkeypatch.setattr(
        "app.services.experiment_command_service.create_and_enqueue", enqueue_mock
    )
    gateway2 = SimpleNamespace(
        stream=AsyncMock(
            return_value=[
                ToolCallProposed(call_id="c1", name="create_experiment", arguments={})
            ]
        )
    )
    res2 = await agent_task.execute_lead_run(
        db2,  # type: ignore[arg-type]
        gateway2,  # type: ignore[arg-type]
        31,
        1,
        {},
        1,
        1,
    )
    assert res2 == {"status": AgentRunState.CANCELLED, "run_id": 31}
    enqueue_mock.assert_not_awaited()

    # 3. Post-loop cancel race before completion
    db3 = _FakeAsyncSession()
    run3 = SimpleNamespace(
        id=32,
        status=AgentRunState.QUEUED,
        cancellation_requested_at=None,
        started_at=None,
        finished_at=None,
    )
    monkeypatch.setattr(agent_task, "get_run", AsyncMock(return_value=run3))
    monkeypatch.setattr(agent_task, "finish_cancelled_run", AsyncMock())
    monkeypatch.setattr(agent_task, "cancel_requested", AsyncMock(return_value=True))
    gateway3 = SimpleNamespace(stream=AsyncMock(return_value=[]))
    res3 = await agent_task.execute_lead_run(
        db3,  # type: ignore[arg-type]
        gateway3,  # type: ignore[arg-type]
        32,
        1,
        {},
        1,
        1,
    )
    assert res3 == {"status": AgentRunState.CANCELLED, "run_id": 32}

    # 4. _mark_run_failed handles DB commit/rollback errors gracefully
    failing_db = _FakeAsyncSession()
    failing_db.commit_exc = RuntimeError("db lost")
    failing_db.rollback_exc = RuntimeError("rollback lost")
    run4 = SimpleNamespace(
        id=33,
        status=AgentRunState.RUNNING,
        error_summary=None,
        finished_at=None,
    )
    monkeypatch.setattr(agent_task, "get_run", AsyncMock(return_value=run4))
    monkeypatch.setattr(agent_task, "settle_conversation", AsyncMock())
    await agent_task._mark_run_failed(failing_db, 33, 1, 1, "boom")  # type: ignore[arg-type]
    assert failing_db.rollbacks >= 2


def test_agent_run_lead_agent_invalid_ids_and_engine_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    invalid = agent_task.run_lead_agent(0, 1, {}, 1, 1)
    assert invalid["status"] == "failed"

    monkeypatch.setattr("app.repositories.run_lock.hold_run", lambda _: nullcontext())
    monkeypatch.setattr(
        agent_task,
        "create_async_engine",
        MagicMock(
            side_effect=RuntimeError(
                "engine failed for postgresql+asyncpg://u:pw@host/db"
            )
        ),
    )
    infra_fail = agent_task.run_lead_agent(50, 1, {}, 1, 1)
    assert infra_fail["status"] == "failed"
    assert infra_fail["run_id"] == 50
    assert "pw" not in infra_fail["error"]


@pytest.mark.asyncio
async def test_explanation_artifact_direct_generate_validation_and_infra_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bad = await explanation_artifact_task._generate(
        0, 1, 1, "forecasting", "load", False
    )
    assert bad["status"] == "failed"

    monkeypatch.setattr(
        explanation_artifact_task,
        "create_async_engine",
        MagicMock(side_effect=RuntimeError("db unreachable token=abc123")),
    )
    infra = await explanation_artifact_task._generate(
        9, 1, 1, "forecasting", "load", False
    )
    assert infra["status"] == "failed"
    assert "abc123" not in infra["error"]

    # Non-dict service response & rollback/persistence resilience
    engine = _FakeAsyncEngine()
    db = _FakeAsyncSession()
    db.commit_exc = RuntimeError("commit failed")
    db.rollback_exc = RuntimeError("rollback failed")
    active = SimpleNamespace(id=88, status=ExplanationArtifactStatus.QUEUED, error=None)
    monkeypatch.setattr(
        explanation_artifact_task, "create_async_engine", lambda _url: engine
    )
    monkeypatch.setattr(
        explanation_artifact_task, "async_sessionmaker", _make_session_factory(db)
    )
    monkeypatch.setattr(
        "app.services.explanations.service.generate_explanation",
        AsyncMock(return_value=["not-a-dict"]),
    )
    monkeypatch.setattr(
        "app.repositories.explanation_artifact_repository.get_artifact_for_experiment",
        AsyncMock(return_value=active),
    )
    non_dict = await explanation_artifact_task._generate(
        9, 1, 1, "forecasting", "load", False
    )
    assert non_dict["status"] == "failed"
    assert "non-dict" in non_dict["error"]
    assert engine.disposed is True


def test_forecast_accuracy_engine_failure_and_rollback_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        forecast_accuracy_task,
        "create_async_engine",
        MagicMock(side_effect=RuntimeError("password=my_secret_db_pw")),
    )
    infra = forecast_accuracy_task.update_forecast_accuracy()
    assert infra["status"] == "failed"
    assert "my_secret_db_pw" not in infra["error"]

    engine = _FakeAsyncEngine()
    db = _FakeAsyncSession()
    db.rollback_exc = RuntimeError("rollback failed")

    class _BoomService:
        def __init__(self, _db: Any) -> None:
            pass

        async def run_daily_accuracy_update(
            self, lookback_hours: int = 24
        ) -> dict[str, Any]:
            raise RuntimeError()

    monkeypatch.setattr(
        forecast_accuracy_task, "create_async_engine", lambda _url: engine
    )
    monkeypatch.setattr(
        forecast_accuracy_task, "async_sessionmaker", _make_session_factory(db)
    )
    monkeypatch.setattr(forecast_accuracy_task, "ForecastAccuracyService", _BoomService)
    empty_err = forecast_accuracy_task.update_forecast_accuracy()
    assert empty_err["status"] == "failed"
    assert empty_err["error"] == "RuntimeError"
    assert engine.disposed is True


def test_shap_task_missing_model_and_default_forecast_and_bad_assets(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    sim = _make_valid_simulation(
        horizon_hours=None,
        forecast_data=None,
        kpis=None,
        solve_time_s=None,
    )
    db = _wire_shap_db(monkeypatch, sim)
    monkeypatch.setattr(
        "app.repositories.explanation_repository.get_shap_by_state_hash",
        AsyncMock(return_value=None),
    )

    missing_model = shap_task.compute_shap_task(42, "sac", force_recompute=False)
    assert missing_model["status"] == "FAILED"
    assert "model not found" in missing_model["error"].lower()
    assert db.rollbacks == 1

    # Non-finite asset field rejected before model load
    sim_bad_asset = _make_valid_simulation(
        forecast_data={
            "assets": [
                {"asset_id": 1, "asset_type": "BATTERY", "capacity_kw": float("inf")}
            ]
        }
    )
    _wire_shap_db(monkeypatch, sim_bad_asset)
    bad_asset = shap_task.compute_shap_task(42, "sac", force_recompute=True)
    assert bad_asset["status"] == "FAILED"
    assert "non-finite" in bad_asset["error"].lower()
