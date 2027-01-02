"""Unit and AST hygiene tests for hardened core repository batch 1 (Issue #384)."""

from __future__ import annotations

import ast
import logging
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession

REPO_DIR = Path(__file__).resolve().parents[2] / "app" / "repositories"
BATCH1_FILES = (
    "forecast_actual_repository.py",
    "simulation.py",
    "reference_repository.py",
    "user.py",
    "strategy.py",
    "scenario.py",
    "asset.py",
)


def _ensure_unit_env() -> None:
    """Provide safe default test env vars when running standalone with --noconftest."""
    os.environ.setdefault(
        "DATABASE_URL",
        "postgresql+asyncpg://digires:digires_dev@localhost:5432/digires_test",
    )
    os.environ.setdefault("SECRET_KEY", "unit-test-secret-key-not-for-production")


def _compile_sql(stmt: Any) -> str:
    """Compile a SQLAlchemy statement with PostgreSQL literal binds for inspection."""
    dialect_factory: Any = postgresql.dialect
    return str(
        stmt.compile(
            dialect=dialect_factory(),
            compile_kwargs={"literal_binds": True},
        )
    )


def _compile_with_params(stmt: Any) -> tuple[str, dict[str, Any]]:
    """Compile a SQLAlchemy statement and return ``(sql, bound_params)``."""
    dialect_factory: Any = postgresql.dialect
    compiled = stmt.compile(dialect=dialect_factory())
    return str(compiled), dict(compiled.params)


def _make_mock_db(
    *,
    scalars_all: list[Any] | None = None,
    scalar_one_or_none: Any = None,
    scalar_one: Any = 0,
    scalar: Any = 0,
    rowcount: Any = 0,
) -> AsyncMock:
    """Build an AsyncSession mock with configurable execute() result accessors."""
    db = AsyncMock(spec=AsyncSession)
    db.add = MagicMock()
    result = MagicMock()
    scalars_proxy = MagicMock()
    scalars_proxy.all.return_value = (
        list(scalars_all) if scalars_all is not None else []
    )
    result.scalars.return_value = scalars_proxy
    result.scalar_one_or_none.return_value = scalar_one_or_none
    result.scalar_one.return_value = scalar_one
    result.scalar.return_value = scalar
    result.rowcount = rowcount
    db.execute.return_value = result
    return db


# ---------------------------------------------------------------------------
# AST & source hygiene checks
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("filename", BATCH1_FILES)
def test_repository_source_hygiene(filename: str) -> None:
    """Verify explicit imports, zero suppressions, strict annotations, no broad catches."""
    source_path = REPO_DIR / filename
    source = source_path.read_text(encoding="utf-8")

    assert "# type: ignore" not in source, f"Found type: ignore in {filename}"
    assert "# noqa" not in source, f"Found noqa in {filename}"

    tree = ast.parse(source, filename=str(source_path))

    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                assert alias.name != "*", (
                    f"Wildcard import from {node.module} in {filename}"
                )
        elif isinstance(node, ast.ExceptHandler):
            assert node.type is not None, f"Bare except found in {filename}"
            if isinstance(node.type, ast.Name):
                assert node.type.id != "Exception", (
                    f"Broad except Exception found in {filename}"
                )
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            assert node.returns is not None, (
                f"Missing return annotation on {node.name} in {filename}"
            )
            all_args = [
                *node.args.posonlyargs,
                *node.args.args,
                *node.args.kwonlyargs,
            ]
            for arg in all_args:
                if arg.arg == "self":
                    continue
                assert arg.annotation is not None, (
                    f"Missing type annotation on {node.name}({arg.arg}) in {filename}"
                )
            if node.args.vararg is not None:
                assert node.args.vararg.annotation is not None
            if node.args.kwarg is not None:
                assert node.args.kwarg.annotation is not None


# ---------------------------------------------------------------------------
# ForecastActualRepository
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_forecast_actual_create_validates_and_normalizes() -> None:
    _ensure_unit_env()
    from app.repositories.forecast_actual_repository import ForecastActualRepository

    db = _make_mock_db()
    repo = ForecastActualRepository(db)
    now = datetime.now(UTC)

    record = await repo.create(
        experiment_id=7,
        forecast_time=now,
        valid_time=now + timedelta(hours=1),
        predicted_value=12.5,
        actual_value=10.0,
        model_id="  tide  ",
    )

    assert record.experiment_id == 7
    assert record.model_id == "tide"
    assert record.error == pytest.approx(2.5)
    db.add.assert_called_once_with(record)
    db.commit.assert_awaited_once()
    db.refresh.assert_awaited_once_with(record)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("exp_id", "pred", "actual", "model_id"),
    [
        (0, 1.0, 1.0, "tide"),
        (-3, 1.0, 1.0, "tide"),
        (1, float("nan"), 1.0, "tide"),
        (1, 1.0, float("inf"), "tide"),
        (1, float("-inf"), 1.0, "tide"),
    ],
)
async def test_forecast_actual_create_rejects_invalid_inputs(
    exp_id: int, pred: float, actual: float, model_id: str
) -> None:
    _ensure_unit_env()
    from app.repositories.forecast_actual_repository import ForecastActualRepository

    db = _make_mock_db()
    repo = ForecastActualRepository(db)
    now = datetime.now(UTC)

    with pytest.raises(ValueError):
        await repo.create(exp_id, now, now, pred, actual, model_id)
    db.add.assert_not_called()


@pytest.mark.asyncio
async def test_forecast_actual_create_rejects_blank_model_and_bool_values() -> None:
    _ensure_unit_env()
    from app.repositories.forecast_actual_repository import ForecastActualRepository

    db = _make_mock_db()
    repo = ForecastActualRepository(db)
    now = datetime.now(UTC)

    with pytest.raises(ValueError, match="model_id"):
        await repo.create(1, now, now, 1.0, 2.0, "   ")

    bool_val: float = True
    with pytest.raises(ValueError, match="predicted_value"):
        await repo.create(1, now, now, bool_val, 2.0, "tide")


@pytest.mark.asyncio
async def test_forecast_actual_pagination_clamping_and_short_circuits() -> None:
    _ensure_unit_env()
    from app.repositories.forecast_actual_repository import (
        MAX_LIMIT,
        ForecastActualRepository,
    )

    db = _make_mock_db()
    repo = ForecastActualRepository(db)

    assert await repo.get_by_experiment(0) == []
    assert await repo.get_by_experiment(1, limit=0) == []
    assert await repo.get_by_experiment(1, limit=-10) == []
    db.execute.assert_not_awaited()

    await repo.get_by_experiment(5, limit=MAX_LIMIT + 500, offset=-25)
    sql = _compile_sql(db.execute.call_args.args[0])
    assert f"LIMIT {MAX_LIMIT}" in sql
    assert "OFFSET 0" in sql
    assert "ORDER BY forecast_actuals.valid_time, forecast_actuals.id" in sql


@pytest.mark.asyncio
async def test_forecast_actual_get_by_experiments_empty_guard() -> None:
    _ensure_unit_env()
    from app.repositories.forecast_actual_repository import ForecastActualRepository

    db = _make_mock_db()
    repo = ForecastActualRepository(db)

    assert await repo.get_by_experiments([]) == []
    assert await repo.get_by_experiments([0, -1, -2]) == []
    assert await repo.get_by_experiments([1, 2], limit=0) == []
    db.execute.assert_not_awaited()

    await repo.get_by_experiments([3, 1, 3, -5])
    sql = _compile_sql(db.execute.call_args.args[0])
    assert "IN (3, 1)" in sql


@pytest.mark.asyncio
async def test_forecast_actual_time_range_and_counts_and_delete() -> None:
    _ensure_unit_env()
    from app.repositories.forecast_actual_repository import (
        MAX_LIMIT,
        ForecastActualRepository,
    )

    db = _make_mock_db(scalar=None, rowcount=4)
    repo = ForecastActualRepository(db)
    t1 = datetime(2026, 1, 2, tzinfo=UTC)
    t0 = datetime(2026, 1, 1, tzinfo=UTC)

    assert await repo.get_by_time_range(1, t1, t0) == []
    assert await repo.get_by_time_range(0, t0, t1) == []
    assert await repo.get_by_time_range(1, t0, t1, limit=0) == []
    assert await repo.list_experiment_ids_since(t0, limit=0) == []
    assert await repo.count_by_experiment(0) == 0
    assert await repo.delete_by_experiment(-1) == 0
    db.execute.assert_not_awaited()

    await repo.get_by_time_range(2, t0, t1, model_id="   ", limit=50_000)
    sql = _compile_sql(db.execute.call_args.args[0])
    assert "model_id =" not in sql
    assert f"LIMIT {MAX_LIMIT}" in sql

    await repo.get_by_time_range(2, t0, t1, model_id="  gru  ")
    sql_model = _compile_sql(db.execute.call_args.args[0])
    assert "forecast_actuals.model_id = 'gru'" in sql_model

    assert await repo.count_by_experiment(2) == 0

    assert await repo.delete_by_experiment(2) == 4
    db.execute.return_value.rowcount = -1
    assert await repo.delete_by_experiment(2) == 0
    db.execute.return_value.rowcount = None
    assert await repo.delete_by_experiment(2) == 0


# ---------------------------------------------------------------------------
# simulation.py
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_simulation_create_and_tenant_scoping() -> None:
    _ensure_unit_env()
    from app.repositories import simulation as simulation_repo
    from app.schemas.simulation import SimulationCreate

    db = _make_mock_db()
    payload = SimulationCreate(horizon_hours=24)

    with pytest.raises(ValueError, match="strategy_id"):
        await simulation_repo.create_simulation(db, 0, payload)

    sim = await simulation_repo.create_simulation(db, 10, payload)
    assert sim.strategy_id == 10
    db.commit.assert_awaited_once()

    assert await simulation_repo.get_simulation(db, 0) is None
    assert await simulation_repo.get_simulation(db, 1, strategy_id=0) is None
    assert await simulation_repo.get_simulation(db, 1, user_id=-1) is None
    assert await simulation_repo.get_simulations_by_ids(db, []) == []
    assert await simulation_repo.get_simulations_by_ids(db, [0, -2]) == []
    assert await simulation_repo.get_simulations_by_strategy(db, 0) == []
    db.execute.assert_not_awaited()

    await simulation_repo.get_simulation(db, 42, strategy_id=10, user_id=99)
    sql = _compile_sql(db.execute.call_args.args[0])
    assert "JOIN strategies" in sql
    assert "JOIN scenarios" in sql
    assert "JOIN environments" in sql
    assert "environments.user_id = 99" in sql
    assert "simulations.strategy_id = 10" in sql

    await simulation_repo.get_simulations_by_strategy(
        db, 10, skip=-5, limit=9999, user_id=99
    )
    sql_list = _compile_sql(db.execute.call_args.args[0])
    assert f"LIMIT {simulation_repo.MAX_LIMIT}" in sql_list
    assert "OFFSET 0" in sql_list
    assert "environments.user_id = 99" in sql_list


@pytest.mark.asyncio
async def test_simulation_status_progress_and_results_hardening() -> None:
    _ensure_unit_env()
    from app.models.enums import SimulationStatus
    from app.models.simulation import Simulation
    from app.repositories import simulation as simulation_repo

    db = _make_mock_db()
    sim = Simulation(strategy_id=1, status=SimulationStatus.PENDING)

    await simulation_repo.update_simulation_status(db, sim, SimulationStatus.RUNNING)
    assert sim.status == SimulationStatus.RUNNING
    assert sim.started_at is not None

    long_err = "x" * 3500
    await simulation_repo.update_simulation_status(
        db, sim, SimulationStatus.FAILED, error_message=long_err
    )
    assert sim.completed_at is not None
    assert sim.error_message is not None
    assert len(sim.error_message) == simulation_repo.MAX_ERROR_MESSAGE_LENGTH

    await simulation_repo.update_simulation_progress(db, sim, -15)
    assert sim.progress_pct == 0
    await simulation_repo.update_simulation_progress(db, sim, 180)
    assert sim.progress_pct == 100

    for bad_time in (float("nan"), float("inf"), -0.1):
        with pytest.raises(ValueError, match="solve_time_s"):
            await simulation_repo.update_simulation_results(
                db, sim, [], {}, {}, bad_time, "MILP"
            )
    with pytest.raises(ValueError, match="algorithm_used"):
        await simulation_repo.update_simulation_results(db, sim, [], {}, {}, 1.2, "   ")

    dispatch_rows: list[dict[str, Any]] = [{"hour": 0, "pv_kw": 12.0}]
    await simulation_repo.update_simulation_results(
        db,
        sim,
        dispatch=dispatch_rows,
        kpis={"cost": 10.0},
        forecast_data={"horizon_hours": 24},
        solve_time_s=1.25,
        algorithm_used="  " + "A" * 80 + "  ",
    )
    assert getattr(sim, "dispatch") == dispatch_rows
    assert sim.solve_time_s == pytest.approx(1.25)
    assert sim.algorithm_used == "A" * simulation_repo.MAX_ALGORITHM_USED_LENGTH

    await simulation_repo.delete_simulation(db, sim)
    db.delete.assert_awaited_once_with(sim)


@pytest.mark.asyncio
@pytest.mark.parametrize(("name", "goes"), [("PENDING", True), ("RUNNING", False)])
async def test_a_simulation_that_waits_can_be_deleted(name: str, goes: bool) -> None:
    from app.models.enums import SimulationStatus
    from app.models.simulation import Simulation
    from app.repositories import simulation as simulation_repo

    status = SimulationStatus[name]
    db = AsyncMock()
    assert (
        await simulation_repo.delete_simulation(db, Simulation(status=status)) is goes
    )


# ---------------------------------------------------------------------------
# reference_repository.py
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_reference_workspace_scoping_like_escaping_and_pagination() -> None:
    _ensure_unit_env()
    from app.repositories import reference_repository

    db = _make_mock_db()

    assert await reference_repository.get_by_id(db, 0) is None
    assert await reference_repository.get_by_id(db, 5, workspace_id=0) is None
    assert await reference_repository.list_by_ids(db, []) == []
    assert await reference_repository.list_for_workspace(db, 0) == []
    assert await reference_repository.list_for_workspace(db, 3, limit=0) == []
    db.execute.assert_not_awaited()

    await reference_repository.get_by_id(db, 5, workspace_id=12)
    sql_get = _compile_sql(db.execute.call_args.args[0])
    assert '"references".workspace_id = 12' in sql_get

    await reference_repository.list_by_ids(db, [8, 3, 8, -1], workspace_id=12)
    sql_ids = _compile_sql(db.execute.call_args.args[0])
    assert '"references".id IN (8, 3)' in sql_ids
    assert '"references".workspace_id = 12' in sql_ids

    await reference_repository.list_for_workspace(
        db,
        12,
        search="100%_battery\\v2",
        tags=["  ", "pv"],
        skip=-10,
        limit=5000,
    )
    sql_list, params = _compile_with_params(db.execute.call_args.args[0])
    assert "ESCAPE" in sql_list
    assert r"%100\%\_battery\\v2%" in params.values()
    assert ["pv"] in params.values()
    assert reference_repository.MAX_LIMIT in params.values()
    assert 0 in params.values()


@pytest.mark.asyncio
async def test_reference_create_update_and_safe_delete(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _ensure_unit_env()
    from app.models.enums import ReferenceType
    from app.models.reference import Reference
    from app.repositories import reference_repository
    from app.schemas.library import ReferenceCreate, ReferenceUpdate

    db = _make_mock_db()
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir()
    monkeypatch.setattr(reference_repository, "_UPLOAD_DIR", upload_dir)

    valid_data = ReferenceCreate(
        title="  MILP Paper  ",
        ref_type=ReferenceType.PAPER,
        tags=["  mpc ", "", "  "],
    )

    with pytest.raises(ValueError, match="workspace_id"):
        await reference_repository.create(db, 0, valid_data, created_by=1)
    with pytest.raises(ValueError, match="created_by"):
        await reference_repository.create(db, 1, valid_data, created_by=0)
    with pytest.raises(ValueError, match="file_path"):
        await reference_repository.create(
            db, 1, valid_data, created_by=1, file_path="../secret.pdf"
        )
    with pytest.raises(ValueError, match="file_path"):
        await reference_repository.create(
            db, 1, valid_data, created_by=1, file_path="/etc/passwd"
        )

    ref = await reference_repository.create(
        db, 1, valid_data, created_by=2, file_path="refs/1/paper.pdf"
    )
    assert ref.title == "MILP Paper"
    assert ref.tags == ["mpc"]
    assert ref.file_path == "refs/1/paper.pdf"

    with pytest.raises(ValueError, match="title"):
        await reference_repository.update(db, ref, ReferenceUpdate(title="   "))

    await reference_repository.update(
        db, ref, ReferenceUpdate(title="  Updated  ", tags=[" a ", " "])
    )
    assert ref.title == "Updated"
    assert ref.tags == ["a"]

    safe_file = upload_dir / "refs" / "1" / "paper.pdf"
    safe_file.parent.mkdir(parents=True)
    safe_file.write_text("pdf", encoding="utf-8")
    await reference_repository.delete(db, ref)
    assert not safe_file.exists()

    outside_file = tmp_path / "outside.txt"
    outside_file.write_text("keep-me", encoding="utf-8")
    traversal_ref = Reference(
        id=99,
        workspace_id=1,
        title="Traversal",
        ref_type=ReferenceType.PAPER,
        file_path="../outside.txt",
        tags=[],
        created_by=1,
    )
    with caplog.at_level(logging.WARNING):
        await reference_repository.delete(db, traversal_ref)
    assert outside_file.exists()
    assert "unsafe file_path" in caplog.text

    symlink_path = upload_dir / "escape.pdf"
    symlink_path.symlink_to(outside_file)
    symlink_ref = Reference(
        id=100,
        workspace_id=1,
        title="Symlink",
        ref_type=ReferenceType.PAPER,
        file_path="escape.pdf",
        tags=[],
        created_by=1,
    )
    await reference_repository.delete(db, symlink_ref)
    assert outside_file.exists()

    # OSError during unlink is logged (never silently swallowed) and DB delete proceeds
    blocked_file = upload_dir / "refs" / "1" / "locked.pdf"
    blocked_file.write_text("locked", encoding="utf-8")
    locked_ref = Reference(
        id=101,
        workspace_id=1,
        title="Locked",
        ref_type=ReferenceType.PAPER,
        file_path="refs/1/locked.pdf",
        tags=[],
        created_by=1,
    )

    def _raise_oserror(self: Path, missing_ok: bool = False) -> None:
        raise PermissionError("read-only filesystem")

    monkeypatch.setattr(Path, "unlink", _raise_oserror)
    caplog.clear()
    with caplog.at_level(logging.WARNING):
        await reference_repository.delete(db, locked_ref)
    assert "Failed to remove attachment" in caplog.text
    db.delete.assert_awaited_with(locked_ref)


# ---------------------------------------------------------------------------
# user.py
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_user_normalization_validation_and_batch_guards() -> None:
    _ensure_unit_env()
    from app.repositories import user as user_repo

    db = _make_mock_db()

    assert await user_repo.get_user_by_email(db, "   ") is None
    assert await user_repo.get_user_by_id(db, 0) is None
    assert await user_repo.get_users_by_ids(db, []) == []
    assert await user_repo.get_users_by_ids(db, [0, -3]) == []
    db.execute.assert_not_awaited()

    await user_repo.get_user_by_email(db, "  Alice@Example.COM ")
    sql = _compile_sql(db.execute.call_args.args[0])
    assert "lower(users.email) = 'alice@example.com'" in sql

    await user_repo.get_users_by_ids(db, [4, 2, 4, -1])
    sql_ids = _compile_sql(db.execute.call_args.args[0])
    assert "IN (4, 2)" in sql_ids

    for bad_email in ("", "   ", "not-an-email", "a@b c.com", "@domain.com", "user@"):
        with pytest.raises(ValueError, match="email"):
            await user_repo.create_user(db, bad_email, "hashed", "Alice")

    with pytest.raises(ValueError, match="password_hash"):
        await user_repo.create_user(db, "a@b.com", "   ", "Alice")
    with pytest.raises(ValueError, match="name"):
        await user_repo.create_user(db, "a@b.com", "hashed", "   ")

    user = await user_repo.create_user(
        db, "  Alice@Example.COM  ", "hashed_pw", "  Alice Smith  "
    )
    assert user.email == "alice@example.com"
    assert user.name == "Alice Smith"


# ---------------------------------------------------------------------------
# strategy.py
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_strategy_scope_invariants_pagination_and_tenant_scoping() -> None:
    _ensure_unit_env()
    from app.models.enums import AlgorithmType, SimulationScope
    from app.models.strategy import Strategy
    from app.repositories import strategy as strategy_repo
    from app.schemas.strategy import StrategyCreate

    db = _make_mock_db()

    invalid_cases = [
        StrategyCreate(
            name="Bad Building",
            scope=SimulationScope.BUILDING,
            building_id=None,
            lec_id=None,
            algorithm=AlgorithmType.MILP,
        ),
        StrategyCreate(
            name="Both Targets",
            scope=SimulationScope.BUILDING,
            building_id=1,
            lec_id=2,
            algorithm=AlgorithmType.MILP,
        ),
        StrategyCreate(
            name="Bad LEC",
            scope=SimulationScope.LEC,
            building_id=None,
            lec_id=None,
            algorithm=AlgorithmType.MILP,
        ),
        StrategyCreate(
            name="Bad Network",
            scope=SimulationScope.NETWORK,
            building_id=1,
            lec_id=None,
            algorithm=AlgorithmType.MILP,
        ),
        # Bypass schema validation: StrategyCreate itself rejects blank names
        # (asserted below); the repository guard is defense in depth.
        StrategyCreate.model_construct(
            name="   ",
            scope=SimulationScope.NETWORK,
            building_id=None,
            lec_id=None,
            algorithm=AlgorithmType.MILP,
        ),
    ]
    for case in invalid_cases:
        with pytest.raises(ValueError):
            await strategy_repo.create_strategy(db, 1, case)
    with pytest.raises(ValueError, match="whitespace-only"):
        StrategyCreate(
            name="   ",
            scope=SimulationScope.NETWORK,
            building_id=None,
            lec_id=None,
            algorithm=AlgorithmType.MILP,
        )

    valid = StrategyCreate(
        name="  MILP Building  ",
        scope=SimulationScope.BUILDING,
        building_id=5,
        lec_id=None,
        algorithm=AlgorithmType.MILP,
    )
    with pytest.raises(ValueError, match="scenario_id"):
        await strategy_repo.create_strategy(db, 0, valid)

    created = await strategy_repo.create_strategy(db, 3, valid)
    assert created.name == "MILP Building"
    assert created.scenario_id == 3

    assert await strategy_repo.get_strategy(db, 0) is None
    assert await strategy_repo.get_strategies_by_ids(db, []) == []
    db.execute.assert_not_awaited()

    await strategy_repo.get_strategy(db, 7, scenario_id=3, user_id=11)
    sql = _compile_sql(db.execute.call_args.args[0])
    assert "JOIN scenarios" in sql
    assert "JOIN environments" in sql
    assert "environments.user_id = 11" in sql

    await strategy_repo.get_strategies_by_scenario(
        db, 3, skip=-4, limit=5000, user_id=11
    )
    sql_list = _compile_sql(db.execute.call_args.args[0])
    assert f"LIMIT {strategy_repo.MAX_LIMIT}" in sql_list
    assert "OFFSET 0" in sql_list

    strat = Strategy(
        id=7,
        name="MILP",
        scenario_id=3,
        scope=SimulationScope.NETWORK,
        algorithm=AlgorithmType.MILP,
    )
    await strategy_repo.delete_strategy(db, strat)
    db.delete.assert_awaited_once_with(strat)


# ---------------------------------------------------------------------------
# scenario.py
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_scenario_validation_pagination_and_tenant_scoping() -> None:
    _ensure_unit_env()
    from app.models.enums import ScenarioStrategy
    from app.models.scenario import Scenario
    from app.repositories import scenario as scenario_repo

    db = _make_mock_db(scalar_one=4)

    with pytest.raises(ValueError, match="environment_id"):
        await scenario_repo.create_scenario(db, 0, "S1", "BALANCED", None, None)
    with pytest.raises(ValueError, match="name"):
        await scenario_repo.create_scenario(db, 1, "  ", "BALANCED", None, None)
    with pytest.raises(ValueError):
        await scenario_repo.create_scenario(db, 1, "S1", "INVALID_STRAT", None, None)

    created = await scenario_repo.create_scenario(
        db, 2, "  Baseline  ", "SELF_CONSUMPTION", {"horizon_hours": 24}, None
    )
    assert created.name == "Baseline"
    assert created.strategy == ScenarioStrategy.SELF_CONSUMPTION

    assert await scenario_repo.get_scenarios(db, 0) == []
    assert await scenario_repo.get_scenarios(db, 2, limit=0) == []
    assert await scenario_repo.count_scenarios(db, 0) == 0
    assert await scenario_repo.get_scenario(db, 0) is None
    assert await scenario_repo.get_scenarios_by_ids(db, []) == []
    db.execute.assert_not_awaited()

    await scenario_repo.get_scenarios(db, 2, skip=-10, limit=9999, user_id=8)
    sql_list = _compile_sql(db.execute.call_args.args[0])
    assert f"LIMIT {scenario_repo.MAX_LIMIT}" in sql_list
    assert "OFFSET 0" in sql_list
    assert "environments.user_id = 8" in sql_list

    assert await scenario_repo.count_scenarios(db, 2, user_id=8) == 4
    await scenario_repo.get_scenarios_by_ids(db, [5, 2, 5], environment_id=2, user_id=8)
    sql_ids = _compile_sql(db.execute.call_args.args[0])
    assert "IN (5, 2)" in sql_ids
    assert "environments.user_id = 8" in sql_ids

    sc = Scenario(
        id=5,
        name="Baseline",
        strategy=ScenarioStrategy.BALANCED,
        environment_id=2,
    )
    await scenario_repo.update_scenario_results(db, sc, {"risk_score": 0.1})
    assert sc.results == {"risk_score": 0.1}
    await scenario_repo.delete_scenario(db, sc)
    db.delete.assert_awaited_once_with(sc)


# ---------------------------------------------------------------------------
# asset.py
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_asset_mass_assignment_and_physics_validation() -> None:
    _ensure_unit_env()
    from app.models.asset import Asset
    from app.models.enums import AssetType
    from app.repositories import asset as asset_repo

    db = _make_mock_db()

    with pytest.raises(ValueError, match="environment_id"):
        await asset_repo.create_asset(
            db, 0, name="PV", asset_type="SOLAR_PV", capacity_kw=10.0
        )

    with pytest.raises(ValueError, match="Unsupported asset field"):
        await asset_repo.create_asset(
            db, 1, id=999, name="PV", asset_type="SOLAR_PV", capacity_kw=10.0
        )

    with pytest.raises(ValueError, match="metadata"):
        await asset_repo.create_asset(
            db,
            1,
            name="PV",
            asset_type="SOLAR_PV",
            capacity_kw=10.0,
            metadata={"a": 1},
            metadata_={"b": 2},
        )

    bad_payloads: list[dict[str, object]] = [
        {"name": "   ", "asset_type": "SOLAR_PV", "capacity_kw": 10.0},
        {"name": "PV", "asset_type": "SOLAR_PV", "capacity_kw": 0.0},
        {"name": "PV", "asset_type": "SOLAR_PV", "capacity_kw": float("nan")},
        {
            "name": "BESS",
            "asset_type": "BATTERY",
            "capacity_kw": 10.0,
            "storage_kwh": -1.0,
        },
        {
            "name": "BESS",
            "asset_type": "BATTERY",
            "capacity_kw": 10.0,
            "efficiency": 1.5,
        },
        {
            "name": "PV",
            "asset_type": "SOLAR_PV",
            "capacity_kw": 10.0,
            "building_id": 0,
        },
        {"name": "PV", "asset_type": "SOLAR_PV"},
    ]
    for bad in bad_payloads:
        with pytest.raises(ValueError):
            await asset_repo.create_asset(db, 1, **bad)

    created = await asset_repo.create_asset(
        db,
        3,
        name="  Roof PV  ",
        asset_type="SOLAR_PV",
        capacity_kw=25,
        efficiency=0.95,
        metadata={"tilt": 35},
    )
    assert created.name == "Roof PV"
    assert created.asset_type == AssetType.SOLAR_PV
    assert created.capacity_kw == pytest.approx(25.0)
    assert created.metadata_ == {"tilt": 35}

    asset = Asset(
        id=10,
        name="Roof PV",
        asset_type=AssetType.SOLAR_PV,
        capacity_kw=25.0,
        environment_id=3,
    )
    with pytest.raises(ValueError, match="Unsupported asset field"):
        await asset_repo.update_asset(db, asset, environment_id=999)
    with pytest.raises(ValueError, match="Unsupported asset field"):
        await asset_repo.update_asset(db, asset, id=1)
    with pytest.raises(ValueError, match="capacity_kw"):
        await asset_repo.update_asset(db, asset, capacity_kw=float("inf"))

    await asset_repo.update_asset(
        db,
        asset,
        name="  Updated PV  ",
        asset_type="BATTERY",
        storage_kwh=50.0,
        efficiency=None,
        metadata={"updated": True},
    )
    assert asset.name == "Updated PV"
    assert asset.asset_type == AssetType.BATTERY
    assert asset.storage_kwh == pytest.approx(50.0)
    assert asset.metadata_ == {"updated": True}


@pytest.mark.asyncio
async def test_asset_queries_pagination_empty_guards_and_scoping() -> None:
    _ensure_unit_env()
    from app.models.asset import Asset
    from app.models.enums import AssetType
    from app.repositories import asset as asset_repo

    db = _make_mock_db(scalar_one=7)

    assert await asset_repo.get_assets(db, 0) == []
    assert await asset_repo.get_assets(db, 1, limit=0) == []
    assert await asset_repo.get_assets_by_building(db, 0) == []
    assert await asset_repo.get_assets_by_building(db, 2, limit=-1) == []
    assert await asset_repo.get_assets_by_buildings(db, []) == []
    assert await asset_repo.get_assets_by_ids(db, [0, -5]) == []
    assert await asset_repo.count_assets(db, 0) == 0
    assert await asset_repo.get_asset(db, 0) is None
    db.execute.assert_not_awaited()

    await asset_repo.get_assets(db, 3, skip=-2, limit=5000, user_id=7)
    sql = _compile_sql(db.execute.call_args.args[0])
    assert f"LIMIT {asset_repo.MAX_LIMIT}" in sql
    assert "OFFSET 0" in sql
    assert "environments.user_id = 7" in sql

    await asset_repo.get_assets_by_buildings(
        db, [11, 12, 11], environment_id=3, user_id=7
    )
    sql_bld = _compile_sql(db.execute.call_args.args[0])
    assert "assets.building_id IN (11, 12)" in sql_bld
    assert "assets.environment_id = 3" in sql_bld
    assert "environments.user_id = 7" in sql_bld

    assert await asset_repo.count_assets(db, 3, user_id=7) == 7

    asset = Asset(
        id=10,
        name="PV",
        asset_type=AssetType.SOLAR_PV,
        capacity_kw=10.0,
        environment_id=3,
    )
    await asset_repo.delete_asset(db, asset)
    db.delete.assert_awaited_once_with(asset)
