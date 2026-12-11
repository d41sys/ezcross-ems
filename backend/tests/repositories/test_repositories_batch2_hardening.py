"""Unit and AST hygiene tests for repository hardening batch 2 (Issue #387)."""

from __future__ import annotations

import ast
import math
import os
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

REPO_DIR = Path(__file__).resolve().parents[2] / "app" / "repositories"
BATCH2_MODULES: tuple[str, ...] = (
    "building.py",
    "building_timeseries.py",
    "environment.py",
    "environment_run.py",
    "lec.py",
    "workspace_repository.py",
    "algorithm_comparison.py",
)


def _ensure_test_env() -> None:
    """Provide safe dummy env vars so Settings() loads under pytest --noconftest."""
    os.environ.setdefault(
        "DATABASE_URL",
        "postgresql+asyncpg://digires:digires_dev@localhost:5432/digires_test",
    )
    os.environ.setdefault(
        "SECRET_KEY",
        "unit-test-secret-key-at-least-32-chars-0123456789abcdef",
    )


def _compile_sql(stmt: Any) -> tuple[str, dict[str, Any]]:
    """Compile a SQLAlchemy statement using the default SQL compiler."""
    compiled = stmt.compile()
    return str(compiled), dict(compiled.params)


class _FakeScalarResult:
    def __init__(self, items: Sequence[Any]) -> None:
        self._items = list(items)

    def all(self) -> list[Any]:
        return list(self._items)


class _FakeResult:
    def __init__(
        self,
        *,
        scalar_value: Any = None,
        items: Sequence[Any] = (),
    ) -> None:
        self._scalar_value = scalar_value
        self._items = list(items)

    def scalar_one(self) -> Any:
        return self._scalar_value

    def scalar_one_or_none(self) -> Any:
        return self._scalar_value

    def scalars(self) -> _FakeScalarResult:
        return _FakeScalarResult(self._items)


class _FakeAsyncSession:
    """Minimal async session double that records SQL statements and mutations."""

    def __init__(self, results: Sequence[_FakeResult] = ()) -> None:
        self._results = list(results)
        self.executed: list[Any] = []
        self.added: list[Any] = []
        self.deleted: list[Any] = []
        self.flushed = 0
        self.committed = 0
        self.refreshed: list[Any] = []
        self._next_id = 100

    async def execute(self, statement: Any) -> _FakeResult:
        self.executed.append(statement)
        if self._results:
            return self._results.pop(0)
        return _FakeResult()

    def add(self, instance: Any) -> None:
        self.added.append(instance)

    async def flush(self) -> None:
        self.flushed += 1
        for obj in self.added:
            if getattr(obj, "id", None) is None:
                obj.id = self._next_id
                self._next_id += 1

    async def commit(self) -> None:
        self.committed += 1
        for obj in self.added:
            if getattr(obj, "id", None) is None:
                obj.id = self._next_id
                self._next_id += 1

    async def refresh(self, instance: Any) -> None:
        self.refreshed.append(instance)

    async def delete(self, instance: Any) -> None:
        self.deleted.append(instance)


def _as_session(fake: _FakeAsyncSession) -> AsyncSession:
    return cast(AsyncSession, fake)


# ---------------------------------------------------------------------------
# AST & static hygiene conformance tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("filename", BATCH2_MODULES)
def test_repository_ast_and_hygiene_conformance(filename: str) -> None:
    """Verify explicit imports, strict typing, zero suppressions, no broad excepts."""
    path = REPO_DIR / filename
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))

    assert "# type: ignore" not in source, f"{filename} contains # type: ignore"
    assert "# noqa" not in source, f"{filename} contains # noqa"

    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                assert alias.name != "*", (
                    f"{filename} uses wildcard import from {node.module}"
                )
        elif isinstance(node, ast.ExceptHandler):
            if node.type is None:
                pytest.fail(f"{filename} contains bare except clause")
            if isinstance(node.type, ast.Name) and node.type.id == "Exception":
                pytest.fail(f"{filename} contains broad except Exception clause")
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            assert node.returns is not None, (
                f"{filename}:{node.name} is missing a return type annotation"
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
                    f"{filename}:{node.name} parameter {arg.arg!r} lacks type hint"
                )


# ---------------------------------------------------------------------------
# building.py tests
# ---------------------------------------------------------------------------


async def test_building_get_by_ids_short_circuits_empty_and_deduplicates() -> None:
    _ensure_test_env()
    from app.repositories import building as repo

    fake_empty = _FakeAsyncSession()
    assert await repo.get_buildings_by_ids(_as_session(fake_empty), []) == []
    assert fake_empty.executed == []

    fake = _FakeAsyncSession([_FakeResult(items=[])])
    await repo.get_buildings_by_ids(_as_session(fake), [3, 1, 3, 2], environment_id=7)
    sql, params = _compile_sql(fake.executed[0])
    assert "buildings.id IN" in sql
    assert "buildings.environment_id =" in sql
    assert "ORDER BY buildings.id" in sql
    assert 7 in params.values()
    assert any(value == [3, 1, 2] for value in params.values())


async def test_building_get_buildings_clamps_pagination_and_preserves_empty_ids() -> (
    None
):
    _ensure_test_env()
    from app.repositories import building as repo

    fake = _FakeAsyncSession([_FakeResult(items=[]), _FakeResult(items=[])])
    await repo.get_buildings(_as_session(fake), environment_id=4, skip=-10, limit=0)
    sql1, params1 = _compile_sql(fake.executed[0])
    assert "ORDER BY buildings.id" in sql1
    assert "OFFSET" in sql1
    assert "LIMIT" in sql1
    assert params1["param_1"] == 1
    assert params1["param_2"] == 0

    await repo.get_buildings(
        _as_session(fake), environment_id=4, skip=5, limit=999_999, ids=[]
    )
    sql2, params2 = _compile_sql(fake.executed[1])
    assert "buildings.id IN" not in sql2
    assert params2["param_1"] == repo.MAX_PAGE_LIMIT
    assert params2["param_2"] == 5


async def test_building_create_and_update_validate_allowlist_and_metadata() -> None:
    _ensure_test_env()
    from app.models.building import Building
    from app.models.enums import BuildingType
    from app.repositories import building as repo

    fake = _FakeAsyncSession()
    created = await repo.create_building(
        _as_session(fake),
        environment_id=9,
        name="HQ",
        building_type=BuildingType.OFFICE,
        floor_area_m2=500.0,
        metadata={"zone": "A"},
    )
    assert created.environment_id == 9
    assert created.metadata_ == {"zone": "A"}
    assert fake.committed == 1

    with pytest.raises(ValueError, match="Unsupported or immutable"):
        await repo.create_building(
            _as_session(fake),
            environment_id=9,
            id=1,
            name="Bad",
            building_type=BuildingType.OFFICE,
            floor_area_m2=100.0,
        )

    with pytest.raises(ValueError, match="Cannot specify both"):
        await repo.update_building(
            _as_session(fake),
            created,
            metadata={"a": 1},
            metadata_={"b": 2},
        )

    existing = Building(
        id=10,
        environment_id=9,
        name="Old",
        building_type=BuildingType.OFFICE,
        floor_area_m2=100.0,
    )
    with pytest.raises(ValueError, match="Unsupported or immutable"):
        await repo.update_building(_as_session(fake), existing, environment_id=999)

    updated = await repo.update_building(
        _as_session(fake),
        existing,
        name="New",
        height_m=None,
        metadata={"updated": True},
    )
    assert updated.name == "New"
    assert updated.metadata_ == {"updated": True}


async def test_building_set_energy_hub_scopes_demotion_to_environment() -> None:
    _ensure_test_env()
    from app.models.building import Building
    from app.models.enums import BuildingType
    from app.repositories import building as repo

    fake_missing = _FakeAsyncSession([_FakeResult(scalar_value=None)])
    with pytest.raises(ValueError, match="Building 404 not found"):
        await repo.set_energy_hub(_as_session(fake_missing), 404, environment_id=3)

    target = Building(
        id=21,
        environment_id=3,
        lec_id=5,
        name="Hub",
        building_type=BuildingType.OFFICE,
        floor_area_m2=250.0,
        is_energy_hub=False,
    )
    fake = _FakeAsyncSession([_FakeResult(scalar_value=target), _FakeResult()])
    result = await repo.set_energy_hub(_as_session(fake), 21, environment_id=3)
    assert result.is_energy_hub is True
    assert len(fake.executed) == 2

    select_sql, _ = _compile_sql(fake.executed[0])
    assert "buildings.environment_id =" in select_sql

    update_sql, update_params = _compile_sql(fake.executed[1])
    assert "UPDATE buildings SET is_energy_hub=" in update_sql
    assert "buildings.lec_id =" in update_sql
    assert "buildings.environment_id =" in update_sql
    assert "buildings.id !=" in update_sql
    assert 3 in update_params.values()
    assert 5 in update_params.values()


# ---------------------------------------------------------------------------
# building_timeseries.py tests
# ---------------------------------------------------------------------------


async def test_building_timeseries_validation_and_upsert() -> None:
    _ensure_test_env()
    from app.models.enums import ProfileKind
    from app.repositories import building_timeseries as repo

    fake = _FakeAsyncSession()
    with pytest.raises(ValueError, match="year"):
        await repo.upsert_building_timeseries(
            _as_session(fake),
            building_id=1,
            kind=ProfileKind.DEMAND,
            year=1800,
            values=[1.0],
        )

    with pytest.raises(ValueError, match="cadence_minutes"):
        await repo.upsert_building_timeseries(
            _as_session(fake),
            building_id=1,
            kind=ProfileKind.DEMAND,
            year=2025,
            values=[1.0],
            cadence_minutes=0,
        )

    with pytest.raises(ValueError, match="unit"):
        await repo.upsert_building_timeseries(
            _as_session(fake),
            building_id=1,
            kind=ProfileKind.DEMAND,
            year=2025,
            values=[1.0],
            unit="   ",
        )

    with pytest.raises(ValueError, match="finite"):
        await repo.upsert_building_timeseries(
            _as_session(fake),
            building_id=1,
            kind=ProfileKind.DEMAND,
            year=2025,
            values=[1.0, math.nan],
        )
    assert fake.executed == []

    fake_create = _FakeAsyncSession([_FakeResult(scalar_value=None)])
    series = await repo.upsert_building_timeseries(
        _as_session(fake_create),
        building_id=1,
        kind=ProfileKind.DEMAND,
        year=2025,
        values=(1.5, 2.5),
        cadence_minutes=15,
        unit=" kW ",
    )
    assert series.values == [1.5, 2.5]
    assert series.row_count == 2
    assert series.unit == "kW"
    assert series.cadence_minutes == 15
    assert fake_create.committed == 1


async def test_building_timeseries_list_pagination_and_delete() -> None:
    _ensure_test_env()
    from app.models.building_timeseries import BuildingTimeSeries
    from app.models.enums import ProfileKind
    from app.repositories import building_timeseries as repo

    fake_list = _FakeAsyncSession([_FakeResult(items=[])])
    await repo.list_building_timeseries(
        _as_session(fake_list), building_id=7, skip=-4, limit=50_000
    )
    sql, params = _compile_sql(fake_list.executed[0])
    assert "ORDER BY building_timeseries.year, building_timeseries.kind" in sql
    assert "building_timeseries.id" in sql
    assert params["param_1"] == repo.MAX_PAGE_LIMIT
    assert params["param_2"] == 0

    fake_miss = _FakeAsyncSession([_FakeResult(scalar_value=None)])
    assert (
        await repo.delete_building_timeseries(
            _as_session(fake_miss), building_id=7, kind=ProfileKind.PV, year=2025
        )
        is False
    )
    assert fake_miss.committed == 0

    existing = BuildingTimeSeries(
        id=3,
        building_id=7,
        kind=ProfileKind.PV,
        year=2025,
        values=[0.0],
        row_count=1,
    )
    fake_hit = _FakeAsyncSession([_FakeResult(scalar_value=existing)])
    assert (
        await repo.delete_building_timeseries(
            _as_session(fake_hit), building_id=7, kind=ProfileKind.PV, year=2025
        )
        is True
    )
    assert fake_hit.deleted == [existing]
    assert fake_hit.committed == 1


# ---------------------------------------------------------------------------
# environment.py tests
# ---------------------------------------------------------------------------


async def test_environment_scoping_pagination_and_metadata_mapping() -> None:
    _ensure_test_env()
    from app.models.enums import Country
    from app.repositories import environment as repo

    fake = _FakeAsyncSession(
        [
            _FakeResult(items=[]),
            _FakeResult(scalar_value=3),
            _FakeResult(scalar_value=None),
        ]
    )
    await repo.get_environments(
        _as_session(fake), user_id=2, skip=-5, limit=50_000, workspace_id=11
    )
    list_sql, list_params = _compile_sql(fake.executed[0])
    assert "environments.user_id =" in list_sql
    assert "environments.workspace_id =" in list_sql
    assert "ORDER BY environments.id" in list_sql
    assert list_params["param_1"] == repo.MAX_PAGE_LIMIT
    assert list_params["param_2"] == 0

    count = await repo.count_environments(_as_session(fake), user_id=2, workspace_id=11)
    assert count == 3
    count_sql, _ = _compile_sql(fake.executed[1])
    assert "environments.workspace_id =" in count_sql

    await repo.get_environment(
        _as_session(fake), environment_id=9, user_id=2, workspace_id=11
    )
    get_sql, _ = _compile_sql(fake.executed[2])
    assert "environments.user_id =" in get_sql
    assert "environments.workspace_id =" in get_sql

    fake_write = _FakeAsyncSession()
    env = await repo.create_environment(
        _as_session(fake_write),
        user_id=2,
        name="Campus",
        country=Country.NL,
        metadata={"site": "tue"},
    )
    assert env.metadata_ == {"site": "tue"}

    with pytest.raises(ValueError, match="Unsupported or immutable"):
        await repo.update_environment(_as_session(fake_write), env, user_id=999)

    with pytest.raises(ValueError, match="Cannot specify both"):
        await repo.create_environment(
            _as_session(fake_write),
            user_id=2,
            name="Dup",
            country=Country.NL,
            metadata={"a": 1},
            metadata_={"b": 2},
        )


# ---------------------------------------------------------------------------
# environment_run.py tests
# ---------------------------------------------------------------------------


async def test_environment_run_validation_clamping_and_truncation() -> None:
    _ensure_test_env()
    from app.models.enums import SimulationStatus
    from app.repositories import environment_run as repo

    fake = _FakeAsyncSession()
    with pytest.raises(ValueError, match="algorithm"):
        await repo.create_environment_run(
            _as_session(fake),
            environment_id=1,
            algorithm="   ",
            selected_simulation_ids=[],
            input_metadata_snapshot={},
        )

    sim_ids = ["row-1"]
    snapshot: dict[str, Any] = {"k": "v"}
    run = await repo.create_environment_run(
        _as_session(fake),
        environment_id=1,
        algorithm="  TROEF  ",
        selected_simulation_ids=sim_ids,
        input_metadata_snapshot=snapshot,
        status=SimulationStatus.PENDING,
    )
    sim_ids.append("mutated")
    snapshot["k"] = "mutated"
    assert run.algorithm == "TROEF"
    assert run.selected_simulation_ids == ["row-1"]
    assert run.input_metadata_snapshot == {"k": "v"}
    assert run.started_at is None
    assert run.completed_at is None

    await repo.update_environment_run_status(
        _as_session(fake),
        run,
        status=SimulationStatus.RUNNING,
    )
    assert run.started_at is not None

    await repo.update_environment_run_status(
        _as_session(fake),
        run,
        status=SimulationStatus.FAILED,
        error_message="x" * 2500,
    )
    assert run.error_message is not None
    assert len(run.error_message) == 2000
    assert run.completed_at is not None

    await repo.update_environment_run_results(
        _as_session(fake),
        run,
        result_summary={"row-1": {"ok": True}},
    )
    assert run.status == SimulationStatus.COMPLETED
    assert run.error_message is None

    fake_q = _FakeAsyncSession([_FakeResult(items=[]), _FakeResult(scalar_value=None)])
    await repo.list_environment_runs(
        _as_session(fake_q), environment_id=1, skip=-2, limit=50_000
    )
    list_sql, list_params = _compile_sql(fake_q.executed[0])
    assert "ORDER BY environment_runs.created_at DESC, environment_runs.id DESC" in (
        list_sql
    )
    assert list_params["param_1"] == repo.MAX_PAGE_LIMIT
    assert list_params["param_2"] == 0

    await repo.get_environment_run(_as_session(fake_q), run_id=10, environment_id=1)
    get_sql, _ = _compile_sql(fake_q.executed[1])
    assert "environment_runs.environment_id =" in get_sql


# ---------------------------------------------------------------------------
# lec.py tests
# ---------------------------------------------------------------------------


async def test_lec_same_environment_isolation_and_ordering() -> None:
    _ensure_test_env()
    from app.models.building import Building
    from app.models.enums import BuildingType
    from app.models.lec import LEC
    from app.repositories import lec as repo

    fake_no_lec = _FakeAsyncSession([_FakeResult(scalar_value=None)])
    with pytest.raises(ValueError, match="LEC 99 not found"):
        await repo.assign_building_to_lec(_as_session(fake_no_lec), 99, 5)

    lec_obj = LEC(id=12, environment_id=4, name="LEC-A", transformer_capacity_kw=500.0)
    fake_cross_env = _FakeAsyncSession(
        [_FakeResult(scalar_value=lec_obj), _FakeResult(scalar_value=None)]
    )
    with pytest.raises(ValueError, match="not found in environment 4"):
        await repo.assign_building_to_lec(_as_session(fake_cross_env), 12, 77)
    building_query_sql, building_params = _compile_sql(fake_cross_env.executed[1])
    assert "buildings.environment_id =" in building_query_sql
    assert 4 in building_params.values()

    same_env_building = Building(
        id=77,
        environment_id=4,
        name="B1",
        building_type=BuildingType.OFFICE,
        floor_area_m2=100.0,
    )
    fake_ok = _FakeAsyncSession(
        [
            _FakeResult(scalar_value=lec_obj),
            _FakeResult(scalar_value=same_env_building),
        ]
    )
    assigned = await repo.assign_building_to_lec(_as_session(fake_ok), 12, 77)
    assert assigned.lec_id == 12
    assert fake_ok.committed == 1

    fake_list = _FakeAsyncSession(
        [_FakeResult(items=[]), _FakeResult(items=[3, 5]), _FakeResult()]
    )
    await repo.get_lecs_by_environment(
        _as_session(fake_list), environment_id=4, skip=-1, limit=5000
    )
    lecs_sql, lecs_params = _compile_sql(fake_list.executed[0])
    assert "ORDER BY lecs.id" in lecs_sql
    assert lecs_params["param_1"] == repo.MAX_PAGE_LIMIT
    assert lecs_params["param_2"] == 0

    b_ids = await repo.get_lec_building_ids(
        _as_session(fake_list), lec_id=12, environment_id=4
    )
    assert b_ids == [3, 5]
    bids_sql, _ = _compile_sql(fake_list.executed[1])
    assert "buildings.environment_id =" in bids_sql
    assert "ORDER BY buildings.id" in bids_sql

    await repo.unassign_building_from_lec(
        _as_session(fake_list), lec_id=12, building_id=77, environment_id=4
    )
    unassign_sql, _ = _compile_sql(fake_list.executed[2])
    assert "buildings.environment_id =" in unassign_sql


# ---------------------------------------------------------------------------
# workspace_repository.py tests
# ---------------------------------------------------------------------------


async def test_workspace_repository_scoping_short_circuits_and_validation() -> None:
    _ensure_test_env()
    from app.models.enums import WorkspaceRole
    from app.repositories import workspace_repository as repo

    fake_short = _FakeAsyncSession()
    assert await repo.get_by_slug(_as_session(fake_short), "   ") is None
    assert await repo.get_invite_by_token(_as_session(fake_short), "") is None
    assert fake_short.executed == []

    with pytest.raises(ValueError, match="name"):
        await repo.create(
            _as_session(fake_short),
            name="   ",
            slug="valid",
            description=None,
            owner_id=1,
        )

    fake_create = _FakeAsyncSession()
    ws = await repo.create(
        _as_session(fake_create),
        name="  Lab Team  ",
        slug="  lab-team ",
        description="desc",
        owner_id=42,
    )
    assert ws.name == "Lab Team"
    assert ws.slug == "lab-team"
    assert fake_create.flushed == 1
    assert fake_create.committed == 1
    assert len(fake_create.added) == 2

    with pytest.raises(ValueError, match="name"):
        await repo.update(_as_session(fake_create), ws, name="  ", description=None)

    naive_dt = datetime(2026, 6, 1, 12, 0, 0)
    invite = await repo.create_invite(
        _as_session(fake_create),
        workspace_id=ws.id,
        email=" user@example.com ",
        role=WorkspaceRole.MEMBER,
        invited_by=42,
        token=" tok-123 ",
        expires_at=naive_dt,
    )
    assert invite.email == "user@example.com"
    assert invite.token == "tok-123"
    assert invite.expires_at.tzinfo == UTC

    fake_queries = _FakeAsyncSession(
        [
            _FakeResult(scalar_value=None),
            _FakeResult(items=[]),
            _FakeResult(items=[]),
            _FakeResult(scalar_value=None),
            _FakeResult(items=[]),
        ]
    )
    await repo.get_by_id(_as_session(fake_queries), workspace_id=5, user_id=42)
    by_id_sql, _ = _compile_sql(fake_queries.executed[0])
    assert "JOIN workspace_members" in by_id_sql
    assert "workspace_members.user_id =" in by_id_sql

    await repo.list_for_user(_as_session(fake_queries), user_id=42, skip=-3, limit=5000)
    list_ws_sql, list_ws_params = _compile_sql(fake_queries.executed[1])
    assert "ORDER BY workspaces.id" in list_ws_sql
    assert list_ws_params["param_1"] == repo.MAX_PAGE_LIMIT
    assert list_ws_params["param_2"] == 0

    await repo.list_members(
        _as_session(fake_queries), workspace_id=5, skip=-1, limit=5000
    )
    members_sql, members_params = _compile_sql(fake_queries.executed[2])
    assert "ORDER BY workspace_members.joined_at, workspace_members.id" in members_sql
    assert members_params["param_1"] == repo.MAX_PAGE_LIMIT
    assert members_params["param_2"] == 0

    await repo.get_invite_by_id(_as_session(fake_queries), invite_id=9, workspace_id=5)
    inv_sql, _ = _compile_sql(fake_queries.executed[3])
    assert "workspace_invites.workspace_id =" in inv_sql

    await repo.list_invites(
        _as_session(fake_queries), workspace_id=5, skip=-1, limit=5000
    )
    inv_list_sql, inv_list_params = _compile_sql(fake_queries.executed[4])
    assert "ORDER BY workspace_invites.created_at DESC, workspace_invites.id DESC" in (
        inv_list_sql
    )
    assert inv_list_params["param_1"] == repo.MAX_PAGE_LIMIT
    assert inv_list_params["param_2"] == 0

    aware_dt = datetime.now(UTC) + timedelta(days=1)
    with pytest.raises(ValueError, match="token"):
        await repo.create_invite(
            _as_session(fake_create),
            workspace_id=ws.id,
            email="u@example.com",
            role=WorkspaceRole.VIEWER,
            invited_by=42,
            token="   ",
            expires_at=aware_dt,
        )


# ---------------------------------------------------------------------------
# algorithm_comparison.py tests
# ---------------------------------------------------------------------------


async def test_algorithm_comparison_scoping_clamping_and_validation() -> None:
    _ensure_test_env()
    from app.models.enums import ComparisonStatus
    from app.repositories import algorithm_comparison as repo
    from app.schemas.comparison import AlgorithmComparisonCreate

    payload = AlgorithmComparisonCreate(
        year=2025,
        pv_factor=1.0,
        bat_capacity_kwh=50.0,
        bat_power_kw=25.0,
        soc_min=0.1,
        soc_max=0.9,
        soc_initial=0.5,
        charge_efficiency=0.95,
        discharge_efficiency=0.95,
        power_contract_kw=100.0,
    )
    fake = _FakeAsyncSession()
    comparison = await repo.create_algorithm_comparison(
        _as_session(fake), building_id=8, payload=payload
    )
    assert comparison.building_id == 8
    assert fake.committed == 1

    with pytest.raises(ValueError, match="task_id"):
        await repo.update_algorithm_comparison_status(
            _as_session(fake),
            comparison,
            status=ComparisonStatus.PENDING,
            task_id="   ",
        )

    await repo.update_algorithm_comparison_status(
        _as_session(fake),
        comparison,
        status=ComparisonStatus.FAILED,
        task_id="  celery-123  ",
        error_message="e" * 3000,
    )
    assert comparison.task_id == "celery-123"
    assert comparison.error_message is not None
    assert len(comparison.error_message) == 2000
    assert comparison.completed_at is not None

    with pytest.raises(ValueError, match="solve_time_s"):
        await repo.update_algorithm_comparison_results(
            _as_session(fake),
            comparison,
            rule_based_dispatch={},
            milp_dispatch={},
            mpc_dispatch={},
            rule_based_kpis={},
            milp_kpis={},
            mpc_kpis={},
            solve_time_s=-0.5,
        )

    with pytest.raises(ValueError, match="solve_time_s"):
        await repo.update_algorithm_comparison_results(
            _as_session(fake),
            comparison,
            rule_based_dispatch={},
            milp_dispatch={},
            mpc_dispatch={},
            rule_based_kpis={},
            milp_kpis={},
            mpc_kpis={},
            solve_time_s=math.inf,
        )

    kpis = {"import_kwh": 12.0}
    await repo.update_algorithm_comparison_results(
        _as_session(fake),
        comparison,
        rule_based_dispatch={"grid": [1.0]},
        milp_dispatch={"grid": [0.9]},
        mpc_dispatch={"grid": [0.95]},
        rule_based_kpis=kpis,
        milp_kpis=kpis,
        mpc_kpis=kpis,
        solve_time_s=1.25,
    )
    kpis["import_kwh"] = 999.0
    assert comparison.rule_based_kpis == {"import_kwh": 12.0}
    assert comparison.status == ComparisonStatus.COMPLETED
    assert comparison.error_message is None
    assert comparison.solve_time_s == 1.25

    fake_q = _FakeAsyncSession([_FakeResult(scalar_value=None), _FakeResult(items=[])])
    await repo.get_algorithm_comparison(
        _as_session(fake_q), comparison_id=10, building_id=8
    )
    get_sql, _ = _compile_sql(fake_q.executed[0])
    assert "algorithm_comparisons.building_id =" in get_sql

    await repo.list_algorithm_comparisons(
        _as_session(fake_q), building_id=8, skip=-7, limit=9999
    )
    list_sql, list_params = _compile_sql(fake_q.executed[1])
    assert (
        "ORDER BY algorithm_comparisons.created_at DESC, "
        "algorithm_comparisons.id DESC" in list_sql
    )
    assert list_params["param_1"] == repo.MAX_PAGE_LIMIT
    assert list_params["param_2"] == 0
