"""Unit and AST hygiene tests for Batch 3 repository hardening (Issue #388).

Covers:
- backend/app/repositories/agent_repository.py
- backend/app/repositories/agent_session_repository.py
- backend/app/repositories/experiment_repository.py
- backend/app/repositories/explanation_repository.py
- backend/app/repositories/explanation_artifact_repository.py

Runs standalone via ``pytest --noconftest`` with no live database required.
"""

from __future__ import annotations

import ast
import os
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.engine.interfaces import Dialect
from sqlalchemy.ext.asyncio import AsyncSession

REPO_ROOT = Path(__file__).resolve().parents[2] / "app" / "repositories"
BATCH3_MODULES = (
    "agent_repository.py",
    "agent_session_repository.py",
    "experiment_repository.py",
    "explanation_repository.py",
    "explanation_artifact_repository.py",
)


@pytest.fixture(scope="session", autouse=True)
def _ensure_settings_env() -> None:
    """Provide safe dummy Settings env vars when running via ``--noconftest``."""
    os.environ.setdefault(
        "DATABASE_URL",
        "postgresql+asyncpg://digires:digires_dev@localhost:5432/digires_test",
    )
    os.environ.setdefault("SECRET_KEY", "test-secret-key-for-unit-tests-only")


# ── Recording AsyncSession fake ───────────────────────────────────────────────


class _FakeScalars:
    def __init__(self, values: list[Any]) -> None:
        self._values = values

    def all(self) -> list[Any]:
        return list(self._values)


class _FakeResult:
    def __init__(
        self,
        *,
        scalar: Any = None,
        scalars: list[Any] | None = None,
        rows: list[Any] | None = None,
    ) -> None:
        self._scalar = scalar
        self._scalars = scalars if scalars is not None else []
        self._rows = rows if rows is not None else []

    def scalar_one_or_none(self) -> Any:
        return self._scalar

    def scalar_one(self) -> Any:
        return self._scalar

    def scalars(self) -> _FakeScalars:
        return _FakeScalars(self._scalars)

    def first(self) -> Any:
        return self._rows[0] if self._rows else None

    def all(self) -> list[Any]:
        return list(self._rows)


class _RecordingAsyncSession:
    """Minimal AsyncSession double that records compiled PostgreSQL statements."""

    def __init__(self, results: Sequence[_FakeResult] = ()) -> None:
        self._results = list(results)
        self.executed: list[Any] = []
        self.added: list[Any] = []
        self.flushed = 0
        self.committed = 0
        self.refreshed: list[Any] = []

    async def execute(self, stmt: Any) -> _FakeResult:
        self.executed.append(stmt)
        if self._results:
            return self._results.pop(0)
        return _FakeResult()

    async def scalar(self, stmt: Any) -> Any:
        self.executed.append(stmt)
        if self._results:
            return self._results.pop(0).scalar_one_or_none()
        return None

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        self.flushed += 1

    async def commit(self) -> None:
        self.committed += 1

    async def refresh(self, obj: Any, *_args: Any, **_kwargs: Any) -> None:
        self.refreshed.append(obj)


def _as_session(fake: _RecordingAsyncSession) -> AsyncSession:
    return cast(AsyncSession, fake)


def _compile_pg(stmt: Any) -> tuple[str, dict[str, Any]]:
    dialect_factory = cast(Callable[[], Dialect], postgresql.dialect)
    compiled = stmt.compile(dialect=dialect_factory())
    return str(compiled), dict(compiled.params)


# ── AST & Source Hygiene Conformance ──────────────────────────────────────────


@pytest.mark.parametrize("filename", BATCH3_MODULES)
def test_no_wildcard_imports(filename: str) -> None:
    source = (REPO_ROOT / filename).read_text(encoding="utf-8")
    tree = ast.parse(source, filename=filename)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            assert all(alias.name != "*" for alias in node.names), (
                f"Wildcard import forbidden in {filename}:{node.lineno}"
            )


@pytest.mark.parametrize("filename", BATCH3_MODULES)
def test_no_type_ignore_or_noqa_suppressions(filename: str) -> None:
    source = (REPO_ROOT / filename).read_text(encoding="utf-8")
    assert "type: ignore" not in source, f"# type: ignore found in {filename}"
    assert "noqa" not in source, f"# noqa found in {filename}"


@pytest.mark.parametrize("filename", BATCH3_MODULES)
def test_no_broad_silent_except_handlers(filename: str) -> None:
    source = (REPO_ROOT / filename).read_text(encoding="utf-8")
    tree = ast.parse(source, filename=filename)
    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler):
            assert node.type is not None, (
                f"Bare except found in {filename}:{node.lineno}"
            )
            if isinstance(node.type, ast.Name):
                assert node.type.id != "Exception", (
                    f"Broad except Exception found in {filename}:{node.lineno}"
                )


@pytest.mark.parametrize("filename", BATCH3_MODULES)
def test_all_functions_strictly_typed(filename: str) -> None:
    source = (REPO_ROOT / filename).read_text(encoding="utf-8")
    tree = ast.parse(source, filename=filename)
    for node in tree.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            assert node.returns is not None, (
                f"Missing return annotation on {filename}:{node.name}"
            )
            all_args = [
                *node.args.posonlyargs,
                *node.args.args,
                *node.args.kwonlyargs,
            ]
            if node.args.vararg is not None:
                all_args.append(node.args.vararg)
            if node.args.kwarg is not None:
                all_args.append(node.args.kwarg)
            for arg in all_args:
                if arg.arg in {"self", "cls"}:
                    continue
                assert arg.annotation is not None, (
                    f"Missing type annotation on {filename}:{node.name}({arg.arg})"
                )


# ── agent_repository ──────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_agent_list_conversations_clamps_pagination_and_short_circuits() -> None:
    from app.repositories import agent_repository

    db = _RecordingAsyncSession()
    assert (
        await agent_repository.list_conversations(_as_session(db), 1, 2, limit=0) == []
    )
    assert (
        await agent_repository.list_conversations(_as_session(db), 1, 2, limit=-10)
        == []
    )
    assert db.executed == []

    db_member = _RecordingAsyncSession(
        [_FakeResult(scalar=10), _FakeResult(scalars=[])]
    )
    await agent_repository.list_conversations(
        _as_session(db_member),
        user_id=7,
        workspace_id=3,
        limit=99_999,
        skip=-50,
    )
    assert len(db_member.executed) == 2
    member_sql, _ = _compile_pg(db_member.executed[0])
    assert "LIMIT" in member_sql
    conv_sql, conv_params = _compile_pg(db_member.executed[1])
    assert "agent_conversations.workspace_id" in conv_sql
    assert "agent_conversations.owner_id" in conv_sql
    assert agent_repository.MAX_CONVERSATIONS_LIMIT in conv_params.values()
    assert 0 in conv_params.values()


@pytest.mark.asyncio
async def test_agent_scoped_getters_block_non_members() -> None:
    from app.repositories import agent_repository

    db = _RecordingAsyncSession([_FakeResult(scalar=None)])
    assert await agent_repository.get_conversation(_as_session(db), 1, 99, 5) is None
    assert len(db.executed) == 1

    db2 = _RecordingAsyncSession([_FakeResult(scalar=None)])
    assert await agent_repository.get_plan_by_id(_as_session(db2), 1, 99, 5) is None
    assert len(db2.executed) == 1

    db3 = _RecordingAsyncSession([_FakeResult(scalar=None)])
    assert await agent_repository.get_run(_as_session(db3), 1, 99, 5) is None
    assert len(db3.executed) == 1


@pytest.mark.asyncio
async def test_agent_list_messages_inputs_events_bounds() -> None:
    from app.repositories import agent_repository

    db = _RecordingAsyncSession()
    assert await agent_repository.list_messages(_as_session(db), 1, limit=0) == []
    assert await agent_repository.list_inputs(_as_session(db), 1, limit=-1) == []
    assert await agent_repository.list_events_after(_as_session(db), 1, limit=0) == []
    assert await agent_repository.get_run_by_idempotency(_as_session(db), "") is None
    assert db.executed == []

    db2 = _RecordingAsyncSession(
        [_FakeResult(scalars=[]), _FakeResult(scalars=[]), _FakeResult(scalars=[])]
    )
    await agent_repository.list_messages(_as_session(db2), 1, limit=50_000, skip=-5)
    await agent_repository.list_inputs(_as_session(db2), 1, limit=50_000)
    await agent_repository.list_events_after(
        _as_session(db2), 1, after_sequence=-20, limit=50_000
    )

    _, msg_params = _compile_pg(db2.executed[0])
    _, inp_params = _compile_pg(db2.executed[1])
    _, evt_params = _compile_pg(db2.executed[2])
    assert agent_repository.MAX_MESSAGES_LIMIT in msg_params.values()
    assert 0 in msg_params.values()
    assert agent_repository.MAX_INPUTS_LIMIT in inp_params.values()
    assert agent_repository.MAX_EVENTS_LIMIT in evt_params.values()
    assert 0 in evt_params.values()


@pytest.mark.asyncio
async def test_agent_upsert_input_and_defensive_copies() -> None:
    from app.repositories import agent_repository

    db = _RecordingAsyncSession([_FakeResult(scalar=None)])
    inp = await agent_repository.upsert_input(_as_session(db), 4, "horizon", 24)
    assert inp.field == "horizon"
    sql, _ = _compile_pg(db.executed[0])
    assert "LIMIT" in sql

    refs = [{"id": 1}]
    msg = await agent_repository.append_message(
        _as_session(db), 4, "user", "hi", entity_refs=refs
    )
    refs.append({"id": 2})
    assert msg.entity_refs == [{"id": 1}]


# ── agent_session_repository ──────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_agent_session_append_entries_empty_short_circuits() -> None:
    from app.repositories import agent_session_repository

    db = _RecordingAsyncSession()
    res = await agent_session_repository.append_entries(
        _as_session(db), user_id=1, session_id="s-1", rows=[], origin="client"
    )
    assert res == agent_session_repository.AppendResult(
        accepted=0, duplicates=0, divergent=[]
    )
    assert db.executed == []


@pytest.mark.asyncio
async def test_agent_session_append_entries_chunks_large_batches_and_detects_divergence() -> (
    None
):
    from app.repositories import agent_session_repository

    now = datetime(2026, 5, 1, 12, 0, tzinfo=UTC)
    total = agent_session_repository.MAX_INSERT_BATCH_SIZE + 5
    rows = [
        agent_session_repository.EntryRow(
            seq=i,
            entry_id=f"e-{i}",
            parent_id=None,
            kind="message",
            custom_type=None,
            entry_ts=now,
            payload={"i": i},
        )
        for i in range(1, total + 1)
    ]
    batch1_inserted = list(range(2, agent_session_repository.MAX_INSERT_BATCH_SIZE + 1))
    batch2_inserted = list(
        range(agent_session_repository.MAX_INSERT_BATCH_SIZE + 1, total + 1)
    )
    db = _RecordingAsyncSession(
        [
            _FakeResult(scalars=batch1_inserted),
            _FakeResult(scalars=batch2_inserted),
            _FakeResult(rows=[(1, "different-id", now)]),
        ]
    )
    res = await agent_session_repository.append_entries(
        _as_session(db), user_id=42, session_id="sess-x", rows=rows, origin="server"
    )
    assert res.accepted == total - 1
    assert res.duplicates == 0
    assert res.divergent == [1]
    assert len(db.executed) == 3
    lookup_sql, lookup_params = _compile_pg(db.executed[2])
    assert "agent_session_entries.user_id" in lookup_sql
    assert "agent_session_entries.session_id" in lookup_sql
    assert 42 in lookup_params.values()
    assert "sess-x" in lookup_params.values()


@pytest.mark.asyncio
async def test_agent_session_list_and_outcomes_clamping_and_empty_guards() -> None:
    from app.repositories import agent_session_repository

    db = _RecordingAsyncSession()
    assert (
        await agent_session_repository.list_entries(_as_session(db), 1, "s", 0, 0) == []
    )
    assert (
        await agent_session_repository.list_entries(_as_session(db), 1, "s", 0, -5)
        == []
    )
    assert await agent_session_repository.list_stats(_as_session(db), 1, 0) == []
    assert (
        await agent_session_repository.get_last_outcomes(_as_session(db), 1, []) == {}
    )
    assert db.executed == []

    db2 = _RecordingAsyncSession([_FakeResult(scalars=[]), _FakeResult(rows=[])])
    await agent_session_repository.list_entries(
        _as_session(db2), 9, "sess", after_seq=-10, limit=99_999
    )
    await agent_session_repository.list_stats(_as_session(db2), 9, limit=99_999)

    entries_sql, entries_params = _compile_pg(db2.executed[0])
    assert "agent_session_entries.user_id" in entries_sql
    assert "agent_session_entries.session_id" in entries_sql
    assert agent_session_repository.MAX_ENTRIES_LIMIT in entries_params.values()
    assert 0 in entries_params.values()

    stats_sql, stats_params = _compile_pg(db2.executed[1])
    assert "agent_session_entries.user_id" in stats_sql
    assert agent_session_repository.MAX_SESSIONS_LIMIT in stats_params.values()

    many_ids = [
        f"s-{i}" for i in range(agent_session_repository.MAX_OUTCOME_SESSION_IDS + 2)
    ]
    many_ids.append("s-0")
    db3 = _RecordingAsyncSession([_FakeResult(scalars=[]), _FakeResult(scalars=[])])
    await agent_session_repository.get_last_outcomes(_as_session(db3), 9, many_ids)
    assert len(db3.executed) == 2
    outcome_sql, _ = _compile_pg(db3.executed[0])
    assert "DISTINCT ON (agent_session_entries.session_id)" in outcome_sql


# ── experiment_repository ─────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_experiment_list_clamping_and_optional_scoping() -> None:
    from app.repositories import experiment_repository

    db = _RecordingAsyncSession()
    assert (
        await experiment_repository.list_experiments(_as_session(db), 1, limit=0) == []
    )
    assert (
        await experiment_repository.list_experiments_by_schedule(
            _as_session(db), 1, limit=-3
        )
        == []
    )
    assert db.executed == []

    db2 = _RecordingAsyncSession(
        [
            _FakeResult(scalars=[]),
            _FakeResult(scalars=[]),
            _FakeResult(scalar=None),
        ]
    )
    await experiment_repository.list_experiments(
        _as_session(db2), created_by=5, skip=-9, limit=50_000
    )
    await experiment_repository.list_experiments_by_schedule(
        _as_session(db2), schedule_id=8, skip=-2, limit=50_000, created_by=5
    )
    await experiment_repository.get_experiment(
        _as_session(db2), 11, created_by=5, workspace_id=2
    )

    list_sql, list_params = _compile_pg(db2.executed[0])
    assert "experiments.created_by" in list_sql
    assert experiment_repository.MAX_EXPERIMENTS_LIMIT in list_params.values()
    assert 0 in list_params.values()

    sched_sql, sched_params = _compile_pg(db2.executed[1])
    assert "experiments.source_schedule_id" in sched_sql
    assert "experiments.created_by" in sched_sql
    assert experiment_repository.MAX_EXPERIMENTS_LIMIT in sched_params.values()

    get_sql, get_params = _compile_pg(db2.executed[2])
    assert "experiments.created_by" in get_sql
    assert "experiments.workspace_id" in get_sql
    assert 5 in get_params.values()
    assert 2 in get_params.values()


@pytest.mark.asyncio
async def test_experiment_progress_clamping_and_null_logs_safety() -> None:
    from app.models.experiment import Experiment
    from app.repositories import experiment_repository

    db = _RecordingAsyncSession()
    exp = Experiment(
        created_by=1,
        name="exp",
        engine_id="eng",
        service="forecasting",
        logs=[],
    )
    exp.logs = cast(list[str], None)

    await experiment_repository.update_experiment_progress(
        _as_session(db), exp, progress_pct=-25, log_entry="started"
    )
    assert exp.progress_pct == 0
    assert exp.logs == ["started"]

    await experiment_repository.update_experiment_results(
        _as_session(db), exp, results={"ok": True}, progress_pct=180
    )
    assert exp.progress_pct == 100


def test_experiment_status_transition_error_is_deterministic() -> None:
    from app.models.enums import ExperimentStatus
    from app.repositories import experiment_repository

    with pytest.raises(ValueError, match="cancelled, failed, running"):
        experiment_repository.validate_status_transition(
            ExperimentStatus.QUEUED, ExperimentStatus.COMPLETED
        )


# ── explanation_repository ────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_explanation_shap_empty_guards_and_utc_timestamps() -> None:
    from app.repositories import explanation_repository

    db = _RecordingAsyncSession()
    assert (
        await explanation_repository.get_shap_by_state_hash(_as_session(db), "", "sac")
        is None
    )
    assert (
        await explanation_repository.get_shap_by_state_hash(_as_session(db), "abc", "")
        is None
    )
    assert db.executed == []

    db2 = _RecordingAsyncSession([_FakeResult(scalar=None)])
    await explanation_repository.get_shap_by_state_hash(_as_session(db2), "abc", "sac")
    _, params = _compile_pg(db2.executed[0])
    dt_params = [v for v in params.values() if isinstance(v, datetime)]
    assert len(dt_params) == 1
    assert dt_params[0].tzinfo is UTC

    expl = await explanation_repository.create_shap_explanation(
        _as_session(db2),
        simulation_id=10,
        algorithm="sac",
        state_hash="deadbeef1234",
        feature_importance={"price": 0.5},
        top_features=["price"],
        ttl_hours=12,
    )
    assert expl.expires_at is not None
    assert expl.expires_at.tzinfo is UTC

    expl_no_ttl = await explanation_repository.create_shap_explanation(
        _as_session(db2),
        simulation_id=10,
        algorithm="sac",
        state_hash="deadbeef5678",
        feature_importance={"price": 0.5},
        top_features=["price"],
        ttl_hours=0,
    )
    assert expl_no_ttl.expires_at is None


@pytest.mark.asyncio
async def test_explanation_ai_decision_log_uses_valid_orm_columns() -> None:
    from app.repositories import explanation_repository

    db = _RecordingAsyncSession()
    caller_output: dict[str, Any] = {"action": "charge"}
    decision = await explanation_repository.create_ai_decision_log(
        _as_session(db),
        simulation_id=7,
        decision_type="optimization",
        algorithm_used="sac",
        input_parameters={"soc": 0.5},
        output_decision=caller_output,
        confidence_score=0.91,
        user_id=3,
        shap_explanation_id=12,
    )
    assert decision.algorithm == "sac"
    assert decision.input_data == {"soc": 0.5}
    assert decision.output_decision == {"action": "charge", "confidence_score": 0.91}
    assert caller_output == {"action": "charge"}
    assert decision.user_id == 3
    assert decision.shap_explanation_id == 12
    assert decision.human_override is False

    override = await explanation_repository.create_ai_decision_override(
        _as_session(db),
        simulation_id=7,
        user_id=3,
        override_reason="manual safety cap",
        new_parameters={"max_kw": 10},
    )
    assert override.human_override is True
    assert override.override_timestamp is not None
    assert override.override_timestamp.tzinfo is UTC


@pytest.mark.asyncio
async def test_explanation_list_queries_bounded_and_scoped() -> None:
    from app.repositories import explanation_repository

    db = _RecordingAsyncSession()
    assert (
        await explanation_repository.get_counterfactuals_by_simulation(
            _as_session(db), 1, limit=0
        )
        == []
    )
    assert (
        await explanation_repository.get_ai_decisions_by_simulation(
            _as_session(db), 1, limit=-1
        )
        == []
    )
    assert db.executed == []

    db2 = _RecordingAsyncSession([_FakeResult(scalars=[]), _FakeResult(scalars=[])])
    await explanation_repository.get_counterfactuals_by_simulation(
        _as_session(db2), 4, skip=-3, limit=99_999
    )
    await explanation_repository.get_ai_decisions_by_simulation(
        _as_session(db2), 4, user_id=9, skip=-1, limit=99_999
    )

    _, cf_params = _compile_pg(db2.executed[0])
    assert explanation_repository.MAX_COUNTERFACTUALS_LIMIT in cf_params.values()
    assert 0 in cf_params.values()

    dec_sql, dec_params = _compile_pg(db2.executed[1])
    assert "ai_decisions.user_id" in dec_sql
    assert explanation_repository.MAX_AI_DECISIONS_LIMIT in dec_params.values()
    assert 9 in dec_params.values()


# ── explanation_artifact_repository ───────────────────────────────────────────


@pytest.mark.asyncio
async def test_artifact_scoping_pagination_and_field_validation() -> None:
    from app.repositories import explanation_artifact_repository

    db = _RecordingAsyncSession()
    assert (
        await explanation_artifact_repository.list_artifacts_for_experiment(
            _as_session(db), 1, limit=0
        )
        == []
    )
    assert (
        await explanation_artifact_repository.list_blocks(_as_session(db), 1, limit=-5)
        == []
    )
    assert (
        await explanation_artifact_repository.get_block(_as_session(db), 1, "") is None
    )
    assert db.executed == []

    with pytest.raises(ValueError, match="Unsupported ExplanationArtifact field"):
        await explanation_artifact_repository.create_artifact(
            _as_session(db),
            experiment_id=1,
            workspace_id=2,
            owner_id=3,
            workload="forecasting",
            target="load_kw",
            provider="temporal_perturbation",
            method_version="1.0",
            malicious_field="nope",
        )

    db2 = _RecordingAsyncSession(
        [
            _FakeResult(scalar=None),
            _FakeResult(scalars=[]),
            _FakeResult(scalars=[]),
            _FakeResult(scalar=None),
        ]
    )
    await explanation_artifact_repository.get_artifact(
        _as_session(db2), 10, user_id=3, workspace_id=2
    )
    await explanation_artifact_repository.list_artifacts_for_experiment(
        _as_session(db2), 5, owner_id=3, workspace_id=2, skip=-4, limit=99_999
    )
    await explanation_artifact_repository.list_blocks(
        _as_session(db2), 10, skip=-2, limit=99_999
    )
    await explanation_artifact_repository.get_block(
        _as_session(db2), 10, "residuals", owner_id=3
    )

    art_sql, art_params = _compile_pg(db2.executed[0])
    assert "explanation_artifacts.owner_id" in art_sql
    assert "explanation_artifacts.workspace_id" in art_sql
    assert 3 in art_params.values()
    assert 2 in art_params.values()

    list_art_sql, list_art_params = _compile_pg(db2.executed[1])
    assert "explanation_artifacts.owner_id" in list_art_sql
    assert "explanation_artifacts.workspace_id" in list_art_sql
    assert (
        explanation_artifact_repository.MAX_ARTIFACTS_LIMIT in list_art_params.values()
    )
    assert 0 in list_art_params.values()

    _, blk_params = _compile_pg(db2.executed[2])
    assert explanation_artifact_repository.MAX_BLOCKS_LIMIT in blk_params.values()

    get_blk_sql, get_blk_params = _compile_pg(db2.executed[3])
    assert "JOIN explanation_artifacts" in get_blk_sql
    assert "explanation_artifacts.owner_id" in get_blk_sql
    assert 3 in get_blk_params.values()
