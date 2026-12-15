"""Unit and AST layer-conformance tests for LEC, Strategy, and Tasks hardening."""

from __future__ import annotations

import ast
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.endpoints.tasks import _validate_task_id, get_task_status
from app.models.enums import AlgorithmType, SimulationScope
from app.repositories import building as building_repo
from app.repositories import lec as lec_repo
from app.repositories import scenario as scenario_repo
from app.repositories import strategy as strategy_repo
from app.repositories import workspace_repository
from app.schemas.config import ScopedParameters
from app.schemas.lec import (
    LECBuildingAdd,
    LECCreate,
    LECTopologies,
    LECUpdate,
)
from app.schemas.strategy import StrategyCreate
from app.services import lec_service, strategy_service
from app.services.config_service import ConfigService
from app.services.job_service import JobNotFoundError, JobService

BACKEND_ROOT = Path(__file__).resolve().parents[2]
HARDENED_ENDPOINTS = (
    BACKEND_ROOT / "app/api/v1/endpoints/lecs.py",
    BACKEND_ROOT / "app/api/v1/endpoints/strategies.py",
    BACKEND_ROOT / "app/api/v1/endpoints/tasks.py",
)
HARDENED_SERVICES = (
    BACKEND_ROOT / "app/services/lec_service.py",
    BACKEND_ROOT / "app/services/strategy_service.py",
)


def _fake_db() -> AsyncSession:
    return cast(AsyncSession, object())


def _make_env(
    *,
    env_id: int = 10,
    user_id: int = 1,
    workspace_id: int | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(id=env_id, user_id=user_id, workspace_id=workspace_id)


def _make_lec(
    *,
    lec_id: int = 20,
    environment_id: int = 10,
    name: str = "Community A",
    topologies: dict[str, Any] | None = None,
) -> SimpleNamespace:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    return SimpleNamespace(
        id=lec_id,
        name=name,
        description="Neighborhood grid",
        transformer_capacity_kw=500.0,
        topologies=topologies or {},
        environment_id=environment_id,
        created_at=now,
        updated_at=now,
    )


def _make_scenario(
    *, scenario_id: int = 30, environment_id: int = 10
) -> SimpleNamespace:
    return SimpleNamespace(id=scenario_id, environment_id=environment_id)


def _make_strategy(
    *,
    strategy_id: int = 40,
    scenario_id: int = 30,
    scope: SimulationScope = SimulationScope.NETWORK,
    building_id: int | None = None,
    lec_id: int | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=strategy_id,
        name="Peak Shave",
        scenario_id=scenario_id,
        scope=scope,
        building_id=building_id,
        lec_id=lec_id,
        algorithm=AlgorithmType.RULE_BASED,
        parameters=None,
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
    )


# ── AST Layering & Core OpenAPI Contract Guards ────────────────────────────────


@pytest.mark.parametrize("endpoint_path", HARDENED_ENDPOINTS, ids=lambda p: p.name)
def test_hardened_endpoints_have_zero_repository_cache_or_celery_imports(
    endpoint_path: Path,
) -> None:
    tree = ast.parse(
        endpoint_path.read_text(encoding="utf-8"), filename=str(endpoint_path)
    )
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith("app.repositories"), alias.name
                assert not alias.name.startswith("app.core.cache"), alias.name
                assert not alias.name.startswith("app.tasks"), alias.name
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            assert not module.startswith("app.repositories"), module
            assert not module.startswith("app.core.cache"), module
            assert not module.startswith("app.tasks"), module
            assert module != "app.services.config_service", module


@pytest.mark.parametrize(
    "source_path",
    (*HARDENED_ENDPOINTS, *HARDENED_SERVICES),
    ids=lambda p: p.name,
)
def test_hardened_modules_have_no_suppressions_or_broad_except(
    source_path: Path,
) -> None:
    text = source_path.read_text(encoding="utf-8")
    assert "# type: ignore" not in text
    assert "# noqa" not in text
    tree = ast.parse(text, filename=str(source_path))
    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler):
            assert node.type is not None, "Bare except is forbidden"
            if isinstance(node.type, ast.Name):
                assert node.type.id != "Exception", (
                    "Broad except Exception is forbidden"
                )


def test_core_lec_endpoint_handlers_preserve_openapi_shape() -> None:
    """list_lecs & create_lec_endpoint are pinned by spec/openapi-core.json."""
    lecs_path = BACKEND_ROOT / "app/api/v1/endpoints/lecs.py"
    tree = ast.parse(lecs_path.read_text(encoding="utf-8"), filename=str(lecs_path))
    handlers = {
        node.name: node
        for node in tree.body
        if isinstance(node, ast.AsyncFunctionDef)
        and node.name in {"list_lecs", "create_lec_endpoint"}
    }
    assert set(handlers) == {"list_lecs", "create_lec_endpoint"}
    for name, fn in handlers.items():
        assert ast.get_docstring(fn) is None, f"{name} must not have a docstring"
        first_arg = fn.args.args[0]
        assert first_arg.arg == "eid", f"{name} first arg must be eid"
        assert (
            ast.unparse(first_arg.annotation) == "int"
            if first_arg.annotation
            else False
        )


# ── LEC Service Unit Tests ─────────────────────────────────────────────────────


async def test_lec_service_list_uses_single_batched_building_lookup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lecs = [
        _make_lec(lec_id=1, name="LEC 1"),
        _make_lec(lec_id=2, name="LEC 2"),
        _make_lec(lec_id=3, name="LEC 3"),
    ]
    batched_calls: list[tuple[list[int], int | None]] = []

    async def fake_get_env(db: AsyncSession, eid: int) -> SimpleNamespace:
        return _make_env(env_id=eid, user_id=1)

    async def fake_list_lecs(db: AsyncSession, eid: int) -> list[SimpleNamespace]:
        return lecs

    async def fake_batched(
        db: AsyncSession,
        lec_ids: list[int],
        *,
        environment_id: int | None = None,
    ) -> dict[int, list[int]]:
        batched_calls.append((list(lec_ids), environment_id))
        return {1: [101, 102], 2: [], 3: [105]}

    async def fail_per_lec(*args: Any, **kwargs: Any) -> list[int]:
        raise AssertionError(
            "list_lecs_for_environment must not call get_lec_building_ids"
        )

    monkeypatch.setattr(lec_service, "get_environment", fake_get_env)
    monkeypatch.setattr(lec_repo, "get_lecs_by_environment", fake_list_lecs)
    monkeypatch.setattr(lec_repo, "get_building_ids_by_lec_ids", fake_batched)
    monkeypatch.setattr(lec_repo, "get_lec_building_ids", fail_per_lec)

    result = await lec_service.list_lecs_for_environment(
        _fake_db(), environment_id=10, user_id=1
    )

    assert len(batched_calls) == 1
    assert batched_calls[0] == ([1, 2, 3], 10)
    assert [item.building_ids for item in result] == [[101, 102], [], [105]]


async def test_lec_service_list_short_circuits_when_no_lecs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_get_env(db: AsyncSession, eid: int) -> SimpleNamespace:
        return _make_env(env_id=eid, user_id=1)

    async def fake_list_lecs(db: AsyncSession, eid: int) -> list[SimpleNamespace]:
        return []

    async def fail_batched(*args: Any, **kwargs: Any) -> dict[int, list[int]]:
        raise AssertionError(
            "Should not query building IDs when environment has 0 LECs"
        )

    monkeypatch.setattr(lec_service, "get_environment", fake_get_env)
    monkeypatch.setattr(lec_repo, "get_lecs_by_environment", fake_list_lecs)
    monkeypatch.setattr(lec_repo, "get_building_ids_by_lec_ids", fail_batched)

    assert (
        await lec_service.list_lecs_for_environment(
            _fake_db(), environment_id=10, user_id=1
        )
        == []
    )


async def test_lec_service_rejects_non_positive_ids_and_revoked_workspace_membership(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fail_if_called(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("Repository should not be queried for non-positive IDs")

    monkeypatch.setattr(lec_service, "get_environment", fail_if_called)
    monkeypatch.setattr(lec_repo, "get_lec", fail_if_called)

    with pytest.raises(lec_service.LECNotFoundError):
        await lec_service.list_lecs_for_environment(
            _fake_db(), environment_id=0, user_id=1
        )
    with pytest.raises(lec_service.LECNotFoundError):
        await lec_service.get_lec_detail(_fake_db(), lec_id=-5, user_id=1)

    # Workspace membership revoked -> 404 even when user_id matches owner
    async def fake_get_env(db: AsyncSession, eid: int) -> SimpleNamespace:
        return _make_env(env_id=eid, user_id=1, workspace_id=77)

    async def fake_get_lec(db: AsyncSession, lid: int) -> SimpleNamespace:
        return _make_lec(lec_id=lid, environment_id=10)

    async def fake_get_member(db: AsyncSession, ws_id: int, uid: int) -> None:
        return None

    monkeypatch.setattr(lec_service, "get_environment", fake_get_env)
    monkeypatch.setattr(lec_repo, "get_lec", fake_get_lec)
    monkeypatch.setattr(workspace_repository, "get_member", fake_get_member)

    with pytest.raises(lec_service.LECNotFoundError):
        await lec_service.list_lecs_for_environment(
            _fake_db(), environment_id=10, user_id=1
        )
    with pytest.raises(lec_service.LECNotFoundError):
        await lec_service.get_lec_detail(_fake_db(), lec_id=20, user_id=1)


async def test_lec_service_mutations_cache_invalidation_and_building_checks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lec = _make_lec(lec_id=20, environment_id=10)
    invalidated: list[str] = []
    assigned: list[tuple[int, int, int | None]] = []
    unassigned: list[tuple[int, int, int | None]] = []
    deleted: list[int] = []

    async def fake_get_env(db: AsyncSession, eid: int) -> SimpleNamespace:
        return _make_env(env_id=eid, user_id=1, workspace_id=5)

    async def fake_get_member(
        db: AsyncSession, ws_id: int, uid: int
    ) -> SimpleNamespace:
        return SimpleNamespace(workspace_id=ws_id, user_id=uid)

    async def fake_get_lec(db: AsyncSession, lid: int) -> SimpleNamespace:
        return lec

    async def fake_create_lec(
        db: AsyncSession, *, environment_id: int, data: LECCreate
    ) -> SimpleNamespace:
        return _make_lec(lec_id=21, environment_id=environment_id, name=data.name)

    async def fake_update_lec(
        db: AsyncSession, obj: SimpleNamespace, *, data: LECUpdate
    ) -> SimpleNamespace:
        return _make_lec(
            lec_id=obj.id, environment_id=obj.environment_id, name="Updated"
        )

    async def fake_delete_lec(db: AsyncSession, obj: SimpleNamespace) -> None:
        deleted.append(obj.id)

    async def fake_get_building(db: AsyncSession, bid: int) -> SimpleNamespace | None:
        if bid == 55:
            return SimpleNamespace(id=55, environment_id=10)
        if bid == 99:
            return SimpleNamespace(id=99, environment_id=999)
        return None

    async def fake_assign(
        db: AsyncSession,
        *,
        lec_id: int,
        building_id: int,
        environment_id: int | None = None,
    ) -> None:
        assigned.append((lec_id, building_id, environment_id))

    async def fake_unassign(
        db: AsyncSession,
        *,
        lec_id: int,
        building_id: int,
        environment_id: int | None = None,
    ) -> None:
        unassigned.append((lec_id, building_id, environment_id))

    async def fake_b_ids(
        db: AsyncSession, lid: int, *, environment_id: int | None = None
    ) -> list[int]:
        return [55]

    async def fake_update_topo(
        db: AsyncSession, obj: SimpleNamespace, payload: LECTopologies
    ) -> SimpleNamespace:
        return _make_lec(
            lec_id=obj.id, environment_id=obj.environment_id, topologies={"Group": []}
        )

    async def fake_set_many(*args: Any, **kwargs: Any) -> None:
        return None

    async def fake_get_scope_map(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return {"lec.tariff_zone": "NL-1"}

    async def fake_invalidate(key: str) -> None:
        invalidated.append(key)

    monkeypatch.setattr(lec_service, "get_environment", fake_get_env)
    monkeypatch.setattr(workspace_repository, "get_member", fake_get_member)
    monkeypatch.setattr(lec_repo, "get_lec", fake_get_lec)
    monkeypatch.setattr(lec_repo, "create_lec", fake_create_lec)
    monkeypatch.setattr(lec_repo, "update_lec", fake_update_lec)
    monkeypatch.setattr(lec_repo, "delete_lec", fake_delete_lec)
    monkeypatch.setattr(building_repo, "get_building", fake_get_building)
    monkeypatch.setattr(lec_repo, "assign_building_to_lec", fake_assign)
    monkeypatch.setattr(lec_repo, "unassign_building_from_lec", fake_unassign)
    monkeypatch.setattr(lec_repo, "get_lec_building_ids", fake_b_ids)
    monkeypatch.setattr(lec_repo, "update_lec_topologies", fake_update_topo)
    monkeypatch.setattr(ConfigService, "set_many", fake_set_many)
    monkeypatch.setattr(ConfigService, "get_scope_map", fake_get_scope_map)
    monkeypatch.setattr(lec_service, "invalidate", fake_invalidate)

    created = await lec_service.create_lec_for_environment(
        _fake_db(),
        10,
        1,
        LECCreate(name="New LEC", transformer_capacity_kw=300.0),
    )
    assert created.building_ids == []

    updated = await lec_service.update_lec_detail(
        _fake_db(), 20, 1, LECUpdate(name="Updated")
    )
    assert updated.name == "Updated"

    with pytest.raises(lec_service.LECBuildingNotFoundError):
        await lec_service.add_building_to_lec(
            _fake_db(), 20, 1, LECBuildingAdd(building_id=99)
        )

    added = await lec_service.add_building_to_lec(
        _fake_db(), 20, 1, LECBuildingAdd(building_id=55)
    )
    assert added.building_ids == [55]
    assert assigned == [(20, 55, 10)]

    await lec_service.remove_building_from_lec(_fake_db(), 20, 55, 1)
    assert unassigned == [(20, 55, 10)]

    topo = await lec_service.update_lec_topologies(
        _fake_db(), 20, 1, LECTopologies(topologies={"Group": []})
    )
    assert topo.topologies == {"Group": []}

    params = await lec_service.update_lec_parameters(
        _fake_db(), 20, 1, ScopedParameters(parameters={"lec.tariff_zone": "NL-1"})
    )
    assert params.parameters == {"lec.tariff_zone": "NL-1"}

    await lec_service.delete_lec_detail(_fake_db(), 20, 1)
    assert deleted == [20]
    assert invalidated == ["project_summary"] * 7


# ── Strategy Service Unit Tests ────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("scope", "building_id", "lec_id"),
    [
        (SimulationScope.BUILDING, None, None),
        (SimulationScope.BUILDING, 1, 2),
        (SimulationScope.LEC, None, None),
        (SimulationScope.LEC, 1, 2),
        (SimulationScope.NETWORK, 1, None),
        (SimulationScope.NETWORK, None, 2),
        (SimulationScope.NETWORK, 1, 2),
    ],
)
def test_strategy_validate_scope_target_rejects_mismatches(
    scope: SimulationScope,
    building_id: int | None,
    lec_id: int | None,
) -> None:
    payload = StrategyCreate(
        name="Test Strategy",
        scope=scope,
        building_id=building_id,
        lec_id=lec_id,
        algorithm=AlgorithmType.RULE_BASED,
    )
    with pytest.raises(strategy_service.StrategyValidationError):
        strategy_service.validate_scope_target(payload)


async def test_strategy_service_guards_non_positive_ids_and_workspace_revocation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fail_if_called(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("Should not hit repo for non-positive IDs")

    monkeypatch.setattr(scenario_repo, "get_scenario", fail_if_called)
    monkeypatch.setattr(strategy_repo, "get_strategy", fail_if_called)

    payload = StrategyCreate(
        name="Net",
        scope=SimulationScope.NETWORK,
        algorithm=AlgorithmType.RULE_BASED,
    )
    with pytest.raises(strategy_service.StrategyNotFoundError):
        await strategy_service.create_strategy_for_scenario(_fake_db(), 0, 1, payload)
    with pytest.raises(strategy_service.StrategyNotFoundError):
        await strategy_service.list_strategies_for_scenario(_fake_db(), -2, 1)
    with pytest.raises(strategy_service.StrategyNotFoundError):
        await strategy_service.delete_strategy_by_id(_fake_db(), 0, 1)

    # Workspace revoked -> 404
    async def fake_get_scenario(db: AsyncSession, sid: int) -> SimpleNamespace:
        return _make_scenario(scenario_id=sid, environment_id=10)

    async def fake_get_env(db: AsyncSession, eid: int) -> SimpleNamespace:
        return _make_env(env_id=eid, user_id=1, workspace_id=88)

    async def fake_get_member(db: AsyncSession, ws_id: int, uid: int) -> None:
        return None

    monkeypatch.setattr(scenario_repo, "get_scenario", fake_get_scenario)
    monkeypatch.setattr(strategy_service, "get_environment", fake_get_env)
    monkeypatch.setattr(workspace_repository, "get_member", fake_get_member)

    with pytest.raises(strategy_service.StrategyNotFoundError):
        await strategy_service.list_strategies_for_scenario(_fake_db(), 30, 1)


async def test_strategy_service_maps_repo_value_error_to_422(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_get_scenario(db: AsyncSession, sid: int) -> SimpleNamespace:
        return _make_scenario(scenario_id=sid, environment_id=10)

    async def fake_get_env(db: AsyncSession, eid: int) -> SimpleNamespace:
        return _make_env(env_id=eid, user_id=1)

    async def fake_create_raises(
        db: AsyncSession, *, scenario_id: int, data: StrategyCreate
    ) -> SimpleNamespace:
        raise ValueError("invariant violated")

    monkeypatch.setattr(scenario_repo, "get_scenario", fake_get_scenario)
    monkeypatch.setattr(strategy_service, "get_environment", fake_get_env)
    monkeypatch.setattr(strategy_repo, "create_strategy", fake_create_raises)

    payload = StrategyCreate(
        name="Net",
        scope=SimulationScope.NETWORK,
        algorithm=AlgorithmType.RULE_BASED,
    )
    with pytest.raises(
        strategy_service.StrategyValidationError, match="invariant violated"
    ):
        await strategy_service.create_strategy_for_scenario(_fake_db(), 30, 1, payload)


# ── Tasks Endpoint Unit Tests ──────────────────────────────────────────────────


@pytest.mark.parametrize(
    "bad_task_id",
    [
        "",
        "   ",
        "a" * 129,
        "abc\x00def",
        "abc\ndef",
        "abc\rdef",
        "abc\tdef",
        "abc\x7fdef",
    ],
)
def test_validate_task_id_rejects_invalid_inputs(bad_task_id: str) -> None:
    with pytest.raises(HTTPException) as exc_info:
        _validate_task_id(bad_task_id)
    assert exc_info.value.status_code == 422


def test_validate_task_id_accepts_bounded_safe_ids() -> None:
    _validate_task_id("task-uuid-1234")
    _validate_task_id("a" * 128)


async def test_get_task_status_returns_404_for_untracked_or_foreign_job() -> None:
    class StubJobService:
        def __init__(self, *, mode: str) -> None:
            self.mode = mode

        async def get_job_by_task_or_job_id(
            self, identifier: str, user_id: int
        ) -> None:
            if self.mode == "raise":
                raise JobNotFoundError("not found")
            return None

    fake_user = cast(Any, SimpleNamespace(id=1))

    with pytest.raises(HTTPException) as untracked_exc:
        await get_task_status(
            "untracked-uuid-123",
            current_user=fake_user,
            job_service=cast(JobService, StubJobService(mode="none")),
        )
    assert untracked_exc.value.status_code == 404

    with pytest.raises(HTTPException) as foreign_exc:
        await get_task_status(
            "foreign-uuid-456",
            current_user=fake_user,
            job_service=cast(JobService, StubJobService(mode="raise")),
        )
    assert foreign_exc.value.status_code == 404
