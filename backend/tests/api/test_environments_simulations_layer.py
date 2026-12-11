"""Layer-conformance and unit tests for environments and simulations endpoints/services.

Run standalone without PostgreSQL via:
    pytest --noconftest tests/api/test_environments_simulations_layer.py
"""

from __future__ import annotations

import ast
import importlib
import io
import os
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI, HTTPException, UploadFile
from httpx import ASGITransport, AsyncClient

BACKEND_ROOT = Path(__file__).resolve().parents[2]
ENVIRONMENTS_ENDPOINT_PATH = (
    BACKEND_ROOT / "app" / "api" / "v1" / "endpoints" / "environments.py"
)
SIMULATIONS_ENDPOINT_PATH = (
    BACKEND_ROOT / "app" / "api" / "v1" / "endpoints" / "simulations.py"
)
ENVIRONMENT_SERVICE_PATH = (
    BACKEND_ROOT / "app" / "services" / "environment_endpoint_service.py"
)
SIMULATION_SERVICE_PATH = (
    BACKEND_ROOT / "app" / "services" / "simulation_endpoint_service.py"
)

_FORBIDDEN_DB_METHODS = frozenset(
    {"execute", "commit", "add", "refresh", "delete", "flush"}
)


def _ensure_settings_env() -> None:
    """Populate fallback env vars when running standalone with --noconftest."""
    os.environ.setdefault(
        "DATABASE_URL",
        "postgresql+asyncpg://digires:digires_dev@localhost:5432/digires_test",
    )
    os.environ.setdefault("SECRET_KEY", "unit-test-secret-key-at-least-32-chars")


def _load_env_service_module() -> Any:
    _ensure_settings_env()
    return importlib.import_module("app.services.environment_endpoint_service")


def _load_sim_service_module() -> Any:
    _ensure_settings_env()
    return importlib.import_module("app.services.simulation_endpoint_service")


def _load_domain_modules() -> tuple[Any, Any, Any, Any]:
    _ensure_settings_env()
    enums_mod = importlib.import_module("app.models.enums")
    env_schema_mod = importlib.import_module("app.schemas.environment")
    env_run_schema_mod = importlib.import_module("app.schemas.environment_run")
    sim_schema_mod = importlib.import_module("app.schemas.simulation")
    return enums_mod, env_schema_mod, env_run_schema_mod, sim_schema_mod


def _load_endpoint_modules() -> tuple[Any, Any, Any]:
    _ensure_settings_env()
    environments_endpoint = importlib.import_module("app.api.v1.endpoints.environments")
    simulations_endpoint = importlib.import_module("app.api.v1.endpoints.simulations")
    deps_module = importlib.import_module("app.core.deps")
    return environments_endpoint, simulations_endpoint, deps_module


# ---------------------------------------------------------------------------
# AST Layer-Conformance & Hygiene Tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "endpoint_path",
    [ENVIRONMENTS_ENDPOINT_PATH, SIMULATIONS_ENDPOINT_PATH],
    ids=["environments.py", "simulations.py"],
)
def test_endpoint_has_no_sqlalchemy_or_direct_db_calls(endpoint_path: Path) -> None:
    """Endpoint modules must not import SQLAlchemy or perform direct DB operations."""
    source = endpoint_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(endpoint_path))

    sqlalchemy_imports: list[str] = []
    direct_db_calls: list[str] = []
    select_calls: list[str] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "sqlalchemy" or alias.name.startswith("sqlalchemy."):
                    sqlalchemy_imports.append(alias.name)
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module == "sqlalchemy" or module.startswith("sqlalchemy."):
                sqlalchemy_imports.append(module)
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id == "select":
                select_calls.append(f"line {node.lineno}: select(...)")
            elif isinstance(func, ast.Attribute):
                if func.attr == "select":
                    select_calls.append(f"line {node.lineno}: .{func.attr}(...)")
                if (
                    isinstance(func.value, ast.Name)
                    and func.value.id == "db"
                    and func.attr in _FORBIDDEN_DB_METHODS
                ):
                    direct_db_calls.append(f"line {node.lineno}: db.{func.attr}(...)")
                elif func.attr in {"execute", "commit", "refresh", "flush"}:
                    direct_db_calls.append(f"line {node.lineno}: .{func.attr}(...)")

    assert sqlalchemy_imports == [], (
        f"Forbidden SQLAlchemy imports in {endpoint_path.name}: {sqlalchemy_imports}"
    )
    assert select_calls == [], (
        f"Forbidden select() calls in {endpoint_path.name}: {select_calls}"
    )
    assert direct_db_calls == [], (
        f"Forbidden direct DB calls in {endpoint_path.name}: {direct_db_calls}"
    )


@pytest.mark.parametrize(
    "module_path",
    [
        ENVIRONMENTS_ENDPOINT_PATH,
        SIMULATIONS_ENDPOINT_PATH,
        ENVIRONMENT_SERVICE_PATH,
        SIMULATION_SERVICE_PATH,
    ],
    ids=[
        "environments.py",
        "simulations.py",
        "environment_endpoint_service.py",
        "simulation_endpoint_service.py",
    ],
)
def test_modules_have_no_suppressions_or_broad_exception_handlers(
    module_path: Path,
) -> None:
    """Touched endpoints and new services must not use type:ignore, noqa, or broad except Exception."""
    source = module_path.read_text(encoding="utf-8")
    assert "type: ignore" not in source, f"Found 'type: ignore' in {module_path.name}"
    assert "noqa" not in source, f"Found 'noqa' in {module_path.name}"

    tree = ast.parse(source, filename=str(module_path))
    broad_handlers: list[int] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler):
            if node.type is None:
                broad_handlers.append(node.lineno)
            elif isinstance(node.type, ast.Name) and node.type.id in {
                "Exception",
                "BaseException",
            }:
                broad_handlers.append(node.lineno)
    assert broad_handlers == [], (
        f"Found broad exception handlers in {module_path.name} at lines {broad_handlers}"
    )


def test_router_routes_contract_preserved() -> None:
    """All HTTP routes and methods on environments and simulations routers remain intact."""
    environments_endpoint, simulations_endpoint, _ = _load_endpoint_modules()

    env_routes = {
        (route.path, tuple(sorted(route.methods or ())))
        for route in environments_endpoint.router.routes
        if hasattr(route, "path") and hasattr(route, "methods")
    }
    expected_env_routes = {
        ("/environments", ("GET",)),
        ("/environments", ("POST",)),
        ("/environments/{environment_id}", ("GET",)),
        ("/environments/{environment_id}", ("PATCH",)),
        ("/environments/{environment_id}", ("DELETE",)),
        ("/environments/{environment_id}/weather", ("GET",)),
        ("/environments/{environment_id}/files", ("GET",)),
        ("/environments/{environment_id}/files/demand", ("POST",)),
        ("/environments/{environment_id}/files/pv", ("POST",)),
        ("/environments/{environment_id}/files/building-parameters", ("POST",)),
        ("/environments/{environment_id}/runs", ("POST",)),
        ("/environments/{environment_id}/runs", ("GET",)),
        ("/environments/{environment_id}/runs/{run_id}", ("GET",)),
        ("/environments/{environment_id}/runs/{run_id}/export", ("GET",)),
    }
    assert env_routes == expected_env_routes

    sim_routes = {
        (route.path, tuple(sorted(route.methods or ())))
        for route in simulations_endpoint.router.routes
        if hasattr(route, "path") and hasattr(route, "methods")
    }
    expected_sim_routes = {
        ("/strategies/{strategy_id}/simulations", ("POST",)),
        ("/strategies/{strategy_id}/simulations", ("GET",)),
        ("/simulations/{simulation_id}", ("GET",)),
        ("/simulations/{simulation_id}/status", ("GET",)),
        ("/simulations/{simulation_id}/detail", ("GET",)),
        ("/simulations/{simulation_id}/rerun", ("POST",)),
        ("/simulations/{simulation_id}/stream", ("GET",)),
        ("/simulations/{simulation_id}", ("DELETE",)),
    }
    assert sim_routes == expected_sim_routes


# ---------------------------------------------------------------------------
# Helpers for fake domain records
# ---------------------------------------------------------------------------


def _fake_environment(
    *,
    env_id: int = 10,
    user_id: int = 1,
    country: Any = None,
    environment_type: Any = None,
    weather_data: dict[str, Any] | None = None,
    metadata_: dict[str, Any] | None = None,
) -> Any:
    enums_mod, _, _, _ = _load_domain_modules()
    now = datetime(2026, 1, 1, tzinfo=UTC)
    return SimpleNamespace(
        id=env_id,
        name="Test Env",
        description="Desc",
        environment_type=environment_type or enums_mod.EnvironmentType.LEC,
        status=enums_mod.EnvironmentStatus.DRAFT,
        country=country or enums_mod.Country.NL,
        latitude=51.44,
        longitude=5.47,
        weather_data=weather_data,
        metadata_=metadata_,
        user_id=user_id,
        created_at=now,
        updated_at=now,
    )


def _fake_environment_run(
    *,
    run_id: int = 77,
    environment_id: int = 10,
    status: Any = None,
    result_summary: dict[str, Any] | None = None,
    error_message: str | None = None,
) -> Any:
    enums_mod, _, _, _ = _load_domain_modules()
    now = datetime(2026, 1, 1, tzinfo=UTC)
    return SimpleNamespace(
        id=run_id,
        environment_id=environment_id,
        status=status or enums_mod.SimulationStatus.COMPLETED,
        algorithm="TROEF Building Model",
        selected_simulation_ids=["1"],
        input_metadata_snapshot={},
        result_summary=result_summary,
        error_message=error_message,
        started_at=now,
        completed_at=now,
        created_at=now,
        updated_at=now,
    )


def _fake_simulation(
    *,
    sim_id: int = 42,
    strategy_id: int = 5,
    status: Any = None,
    progress_pct: int | None = 0,
    algorithm_used: str | None = "MILP",
    solve_time_s: float | None = 1.25,
    error_message: str | None = None,
    dispatch: list[dict[str, Any]] | None = None,
    kpis: dict[str, Any] | None = None,
    forecast_data: dict[str, Any] | None = None,
) -> Any:
    enums_mod, _, _, _ = _load_domain_modules()
    now = datetime(2026, 1, 1, tzinfo=UTC)
    return SimpleNamespace(
        id=sim_id,
        strategy_id=strategy_id,
        status=status or enums_mod.SimulationStatus.PENDING,
        progress_pct=progress_pct,
        algorithm_used=algorithm_used,
        horizon_hours=24,
        sim_year=2025,
        pv_factor=1.0,
        bess_factor=1.0,
        power_contract_kw=50.0,
        dispatch=dispatch,
        kpis=kpis,
        forecast_data=forecast_data,
        solve_time_s=solve_time_s,
        error_message=error_message,
        started_at=now,
        completed_at=now,
        created_at=now,
    )


# ---------------------------------------------------------------------------
# EnvironmentEndpointService Unit Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_env_service_list_and_create() -> None:
    env_mod = _load_env_service_module()
    _, env_schema_mod, _, _ = _load_domain_modules()
    db = MagicMock()
    service = env_mod.EnvironmentEndpointService(db)
    env = _fake_environment()

    with (
        patch(
            "app.services.environment_endpoint_service.environment_repo.get_environments",
            new=AsyncMock(return_value=[env]),
        ) as mock_get_envs,
        patch(
            "app.services.environment_endpoint_service.environment_repo.count_environments",
            new=AsyncMock(return_value=1),
        ) as mock_count,
    ):
        items, total = await service.list_environments(1, skip=5, limit=10)
        assert items == [env]
        assert total == 1
        mock_get_envs.assert_awaited_once_with(db, 1, skip=5, limit=10)
        mock_count.assert_awaited_once_with(db, 1)

    payload = env_schema_mod.EnvironmentCreate(
        name="Campus",
        description="TU/e",
        environment_type="BUILDING",
        country="SE",
        latitude=59.3,
        longitude=18.0,
    )
    with (
        patch(
            "app.services.environment_endpoint_service.generate_temperature_profile",
            return_value=[1.0, 2.0],
        ) as mock_temp,
        patch(
            "app.services.environment_endpoint_service.environment_repo.create_environment",
            new=AsyncMock(return_value=env),
        ) as mock_create,
    ):
        created = await service.create_environment(1, payload)
        assert created is env
        mock_temp.assert_called_once_with("SE")
        mock_create.assert_awaited_once_with(
            db,
            user_id=1,
            name="Campus",
            description="TU/e",
            environment_type="BUILDING",
            country="SE",
            latitude=59.3,
            longitude=18.0,
            weather_data={"hourly_temperatures": [1.0, 2.0]},
        )


@pytest.mark.asyncio
async def test_env_service_ownership_enforcement() -> None:
    env_mod = _load_env_service_module()
    db = MagicMock()
    service = env_mod.EnvironmentEndpointService(db)
    other_env = _fake_environment(env_id=10, user_id=999)

    with patch(
        "app.services.environment_endpoint_service.environment_repo.get_environment",
        new=AsyncMock(return_value=other_env),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await service.get_environment(10, user_id=1)
        assert exc_info.value.status_code == 404
        assert exc_info.value.detail == "Environment not found"

    with patch(
        "app.services.environment_endpoint_service.environment_repo.get_environment",
        new=AsyncMock(return_value=None),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await service.delete_environment(10, user_id=1)
        assert exc_info.value.status_code == 404
        assert exc_info.value.detail == "Environment not found"


@pytest.mark.asyncio
async def test_env_service_update_delete_invalidate_cache() -> None:
    env_mod = _load_env_service_module()
    _, env_schema_mod, _, _ = _load_domain_modules()
    db = MagicMock()
    service = env_mod.EnvironmentEndpointService(db)
    env = _fake_environment(env_id=10, user_id=1)

    with (
        patch(
            "app.services.environment_endpoint_service.environment_repo.get_environment",
            new=AsyncMock(return_value=env),
        ),
        patch(
            "app.services.environment_endpoint_service.environment_repo.update_environment",
            new=AsyncMock(return_value=env),
        ) as mock_update,
        patch(
            "app.services.environment_endpoint_service.environment_repo.delete_environment",
            new=AsyncMock(),
        ) as mock_delete,
        patch(
            "app.services.environment_endpoint_service.invalidate",
            new=AsyncMock(),
        ) as mock_invalidate,
    ):
        updated = await service.update_environment(
            10, 1, env_schema_mod.EnvironmentUpdate(name="Renamed")
        )
        assert updated is env
        mock_update.assert_awaited_once_with(db, env, name="Renamed")
        mock_invalidate.assert_awaited_with("environment_summary")

        await service.delete_environment(10, 1)
        mock_delete.assert_awaited_once_with(db, env)
        assert mock_invalidate.await_count == 2


@pytest.mark.asyncio
async def test_env_service_weather_files_and_upload() -> None:
    env_mod = _load_env_service_module()
    db = MagicMock()
    service = env_mod.EnvironmentEndpointService(db)
    file_entry = {
        "fileName": "demand.csv",
        "filePath": "/tmp/demand.csv",
        "category": "demand",
        "uploadedAt": "2026-01-01T00:00:00+00:00",
    }
    env = _fake_environment(
        env_id=10,
        user_id=1,
        weather_data={"hourly_temperatures": [10.0]},
        metadata_={"uploaded_files": [file_entry]},
    )

    with (
        patch(
            "app.services.environment_endpoint_service.environment_repo.get_environment",
            new=AsyncMock(return_value=env),
        ),
        patch(
            "app.services.environment_endpoint_service.store_environment_input_file",
            new=AsyncMock(return_value=file_entry),
        ) as mock_store,
    ):
        weather = await service.get_environment_weather(10, 1)
        assert weather == {"hourly_temperatures": [10.0]}

        files = await service.list_environment_files(10, 1)
        assert len(files) == 1
        assert files[0].fileName == "demand.csv"

        upload = UploadFile(file=io.BytesIO(b"a,b\n1,2\n"), filename="demand.csv")
        stored = await service.upload_environment_file(
            10, 1, category="demand", upload=upload
        )
        assert stored.fileName == "demand.csv"
        mock_store.assert_awaited_once_with(
            environment_id=10,
            category="demand",
            upload=upload,
            db=db,
        )


@pytest.mark.asyncio
async def test_env_service_create_run_success_and_runner_error() -> None:
    env_mod = _load_env_service_module()
    enums_mod, _, env_run_schema_mod, _ = _load_domain_modules()
    db = MagicMock()
    service = env_mod.EnvironmentEndpointService(db)
    env = _fake_environment(env_id=10, user_id=1)
    pending_run = _fake_environment_run(
        run_id=77, environment_id=10, status=enums_mod.SimulationStatus.PENDING
    )
    failed_run = _fake_environment_run(
        run_id=77,
        environment_id=10,
        status=enums_mod.SimulationStatus.FAILED,
        error_message="boom",
    )
    payload = env_run_schema_mod.EnvironmentRunCreate(
        algorithm="TROEF Building Model",
        selected_simulation_ids=["1"],
        input_metadata_snapshot={},
    )

    with (
        patch(
            "app.services.environment_endpoint_service.environment_repo.get_environment",
            new=AsyncMock(return_value=env),
        ),
        patch(
            "app.services.environment_endpoint_service.environment_run_repo.create_environment_run",
            new=AsyncMock(return_value=pending_run),
        ),
        patch(
            "app.services.environment_run_runner.run_environment_run",
            new=AsyncMock(side_effect=RuntimeError("OOM")),
        ) as mock_runner,
        patch(
            "app.services.environment_endpoint_service.environment_run_repo.get_environment_run",
            new=AsyncMock(return_value=failed_run),
        ),
    ):
        result = await service.create_environment_run(10, 1, payload)
        assert result is failed_run
        assert result.status == enums_mod.SimulationStatus.FAILED
        mock_runner.assert_awaited_once_with(77, db)


@pytest.mark.asyncio
async def test_env_service_run_cross_environment_isolation_and_export() -> None:
    env_mod = _load_env_service_module()
    db = MagicMock()
    service = env_mod.EnvironmentEndpointService(db)
    env = _fake_environment(env_id=10, user_id=1)
    foreign_run = _fake_environment_run(run_id=88, environment_id=999)

    with (
        patch(
            "app.services.environment_endpoint_service.environment_repo.get_environment",
            new=AsyncMock(return_value=env),
        ),
        patch(
            "app.services.environment_endpoint_service.environment_run_repo.get_environment_run",
            new=AsyncMock(return_value=foreign_run),
        ),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await service.get_environment_run(10, 88, user_id=1)
        assert exc_info.value.status_code == 404
        assert exc_info.value.detail == "Environment run not found"

    run_with_data = _fake_environment_run(
        run_id=77,
        environment_id=10,
        result_summary={
            "by_simulation_id": {
                "sim-1": {
                    "kpis": {"self_consumption": 0.72, "cost_eur": 1234.5},
                    "monthly_series": [
                        {
                            "demand": 100,
                            "pv": 60,
                            "grid_import": 40,
                            "grid_export": 0,
                            "battery": 5,
                            "soc": 55,
                            "cost": 12.5,
                        }
                    ],
                }
            }
        },
    )
    with (
        patch(
            "app.services.environment_endpoint_service.environment_repo.get_environment",
            new=AsyncMock(return_value=env),
        ),
        patch(
            "app.services.environment_endpoint_service.environment_run_repo.get_environment_run",
            new=AsyncMock(return_value=run_with_data),
        ),
    ):
        buf, filename = await service.export_environment_run_xlsx(10, 77, user_id=1)
        assert filename == "run_77_export.xlsx"
        openpyxl = importlib.import_module("openpyxl")
        wb = openpyxl.load_workbook(buf)
        assert wb.sheetnames == ["KPIs", "Monthly Series"]
        kpi_rows = list(wb["KPIs"].iter_rows(values_only=True))
        assert kpi_rows[0] == ("KPI", "Value")
        assert ("sim-1/self_consumption", 0.72) in kpi_rows
        monthly_rows = list(wb["Monthly Series"].iter_rows(values_only=True))
        assert len(monthly_rows) == 13  # header + 12 months
        assert monthly_rows[1] == ("Jan", 100, 60, 40, 0, 5, 55, 12.5)
        assert monthly_rows[2] == ("Feb", 0, 0, 0, 0, 0, 0, 0)


def test_build_environment_run_workbook_fallback_top_level_kpis() -> None:
    env_mod = _load_env_service_module()
    buf = env_mod.build_environment_run_workbook_bytes(
        {"total_cost": 42.0, "label": "ok", "nested": {"skip": True}}
    )
    openpyxl = importlib.import_module("openpyxl")
    wb = openpyxl.load_workbook(buf)
    kpi_rows = list(wb["KPIs"].iter_rows(values_only=True))
    assert kpi_rows == [("KPI", "Value"), ("total_cost", 42.0), ("label", "ok")]


# ---------------------------------------------------------------------------
# SimulationEndpointService Unit Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sim_service_create_list_get_rerun_delete() -> None:
    sim_mod = _load_sim_service_module()
    enums_mod, _, _, sim_schema_mod = _load_domain_modules()
    db = MagicMock()
    service = sim_mod.SimulationEndpointService(db)
    strategy = SimpleNamespace(id=5, scenario_id=3)
    scenario = SimpleNamespace(id=3, environment_id=10)
    env = _fake_environment(env_id=10, user_id=1)
    sim = _fake_simulation(
        sim_id=42,
        strategy_id=5,
        status=enums_mod.SimulationStatus.FAILED,
        error_message="prev failure",
        dispatch=[{"t": 0}],
        kpis={"cost": 10.0},
        forecast_data={"load": [1.0]},
    )

    def _apply_status(_db: Any, target_sim: Any, new_status: Any) -> Any:
        target_sim.status = new_status
        return target_sim

    with (
        patch(
            "app.services.simulation_endpoint_service.strategy_repo.get_strategy",
            new=AsyncMock(return_value=strategy),
        ),
        patch(
            "app.services.simulation_endpoint_service.scenario_repo.get_scenario",
            new=AsyncMock(return_value=scenario),
        ),
        patch(
            "app.services.simulation_endpoint_service.environment_repo.get_environment",
            new=AsyncMock(return_value=env),
        ),
        patch(
            "app.services.simulation_endpoint_service.simulation_repo.create_simulation",
            new=AsyncMock(return_value=sim),
        ),
        patch(
            "app.services.simulation_endpoint_service.simulation_repo.get_simulations_by_strategy",
            new=AsyncMock(return_value=[sim]),
        ),
        patch(
            "app.services.simulation_endpoint_service.simulation_repo.get_simulation",
            new=AsyncMock(return_value=sim),
        ),
        patch(
            "app.services.simulation_endpoint_service.simulation_repo.update_simulation_status",
            new=AsyncMock(side_effect=_apply_status),
        ),
        patch(
            "app.services.simulation_endpoint_service.simulation_repo.delete_simulation",
            new=AsyncMock(),
        ) as mock_delete,
        patch(
            "app.services.simulation_endpoint_service.simulation_task_module.run_simulation_task"
        ) as mock_task,
    ):
        created = await service.create_simulation(
            5, 1, sim_schema_mod.SimulationCreate()
        )
        assert created is sim
        mock_task.delay.assert_called_once_with(42)

        listed = await service.list_simulations(5, 1)
        assert listed == [sim]

        fetched = await service.get_simulation(42, 1)
        assert fetched is sim

        rerun = await service.rerun_simulation(42, 1)
        assert rerun.status == enums_mod.SimulationStatus.PENDING
        assert rerun.error_message is None
        assert rerun.started_at is None
        assert rerun.completed_at is None
        assert rerun.dispatch is None
        assert rerun.kpis is None
        assert rerun.forecast_data is None
        assert rerun.solve_time_s is None
        assert rerun.algorithm_used is None
        assert mock_task.delay.call_count == 2

        await service.delete_simulation(42, 1)
        mock_delete.assert_awaited_once_with(db, sim)


@pytest.mark.asyncio
async def test_sim_service_ownership_and_stream_access_errors() -> None:
    sim_mod = _load_sim_service_module()
    db = MagicMock()
    service = sim_mod.SimulationEndpointService(db)
    strategy = SimpleNamespace(id=5, scenario_id=3)
    scenario = SimpleNamespace(id=3, environment_id=10)
    foreign_env = _fake_environment(env_id=10, user_id=999)
    sim = _fake_simulation(sim_id=42, strategy_id=5)

    with (
        patch(
            "app.services.simulation_endpoint_service.simulation_repo.get_simulation",
            new=AsyncMock(return_value=sim),
        ),
        patch(
            "app.services.simulation_endpoint_service.strategy_repo.get_strategy",
            new=AsyncMock(return_value=strategy),
        ),
        patch(
            "app.services.simulation_endpoint_service.scenario_repo.get_scenario",
            new=AsyncMock(return_value=scenario),
        ),
        patch(
            "app.services.simulation_endpoint_service.environment_repo.get_environment",
            new=AsyncMock(return_value=foreign_env),
        ),
    ):
        # Standard CRUD routes hide cross-tenant existence with 404
        with pytest.raises(HTTPException) as exc_info:
            await service.get_simulation(42, user_id=1)
        assert exc_info.value.status_code == 404
        assert exc_info.value.detail == "Simulation not found"

        with pytest.raises(HTTPException) as exc_info:
            await service.list_simulations(5, user_id=1)
        assert exc_info.value.status_code == 404
        assert exc_info.value.detail == "Strategy not found"

        # Stream pre-check preserves 403 Forbidden for wrong tenant
        with pytest.raises(HTTPException) as exc_info:
            await service.verify_stream_access(42, user_id=1)
        assert exc_info.value.status_code == 403
        assert exc_info.value.detail == "Forbidden"


@pytest.mark.asyncio
async def test_sim_service_sse_progress_heartbeat_and_timeout() -> None:
    sim_mod = _load_sim_service_module()
    enums_mod, _, _, _ = _load_domain_modules()
    db = MagicMock()
    service = sim_mod.SimulationEndpointService(db)
    strategy = SimpleNamespace(id=5, scenario_id=3)
    scenario = SimpleNamespace(id=3, environment_id=10)
    env = _fake_environment(env_id=10, user_id=1)

    running_10 = _fake_simulation(
        sim_id=42,
        strategy_id=5,
        status=enums_mod.SimulationStatus.RUNNING,
        progress_pct=10,
    )
    running_50 = _fake_simulation(
        sim_id=42,
        strategy_id=5,
        status=enums_mod.SimulationStatus.RUNNING,
        progress_pct=50,
    )
    completed = _fake_simulation(
        sim_id=42,
        strategy_id=5,
        status=enums_mod.SimulationStatus.COMPLETED,
        progress_pct=100,
    )

    with (
        patch(
            "app.services.simulation_endpoint_service.simulation_repo.get_simulation",
            new=AsyncMock(side_effect=[running_10, running_10, running_50, completed]),
        ),
        patch(
            "app.services.simulation_endpoint_service.strategy_repo.get_strategy",
            new=AsyncMock(return_value=strategy),
        ),
        patch(
            "app.services.simulation_endpoint_service.scenario_repo.get_scenario",
            new=AsyncMock(return_value=scenario),
        ),
        patch(
            "app.services.simulation_endpoint_service.environment_repo.get_environment",
            new=AsyncMock(return_value=env),
        ),
    ):
        chunks = [
            chunk
            async for chunk in service.stream_simulation_events(
                42, 1, poll_seconds=0.0, max_ticks=10, heartbeat_interval=1
            )
        ]

    # Tick 0: data(10), Tick 1: heartbeat, Tick 2: data(50), Tick 3: data(100) + done
    assert any('"progress_pct": 10' in c for c in chunks)
    assert ": keep-alive\n\n" in chunks
    assert any('"progress_pct": 50' in c for c in chunks)
    assert any('"progress_pct": 100' in c for c in chunks)
    assert chunks[-1].startswith("event: done\ndata: ")
    assert '"done": true' in chunks[-1]

    # Timeout path
    with (
        patch(
            "app.services.simulation_endpoint_service.simulation_repo.get_simulation",
            new=AsyncMock(return_value=running_10),
        ),
        patch(
            "app.services.simulation_endpoint_service.strategy_repo.get_strategy",
            new=AsyncMock(return_value=strategy),
        ),
        patch(
            "app.services.simulation_endpoint_service.scenario_repo.get_scenario",
            new=AsyncMock(return_value=scenario),
        ),
        patch(
            "app.services.simulation_endpoint_service.environment_repo.get_environment",
            new=AsyncMock(return_value=env),
        ),
    ):
        timeout_chunks = [
            chunk
            async for chunk in service.stream_simulation_events(
                42, 1, poll_seconds=0.0, max_ticks=2, heartbeat_interval=10
            )
        ]
    assert (
        timeout_chunks[-1] == 'event: timeout\ndata: {"detail": "stream timed out"}\n\n'
    )


# ---------------------------------------------------------------------------
# Thin HTTP Router Wiring Tests (no DB required)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_http_endpoints_wiring_and_headers() -> None:
    environments_endpoint, simulations_endpoint, deps_module = _load_endpoint_modules()
    env_mod = _load_env_service_module()
    sim_mod = _load_sim_service_module()
    enums_mod, _, _, _ = _load_domain_modules()

    app = FastAPI()
    app.include_router(environments_endpoint.router, prefix="/api/v1")
    app.include_router(simulations_endpoint.router, prefix="/api/v1")

    fake_user = SimpleNamespace(id=1, email="demo@digires.eu")
    env = _fake_environment(env_id=10, user_id=1)
    sim = _fake_simulation(
        sim_id=42, strategy_id=5, status=enums_mod.SimulationStatus.COMPLETED
    )

    env_service = MagicMock(spec=env_mod.EnvironmentEndpointService)
    env_service.list_environments = AsyncMock(return_value=([env], 1))
    env_service.export_environment_run_xlsx = AsyncMock(
        return_value=(
            env_mod.build_environment_run_workbook_bytes({"k": 1}),
            "run_77_export.xlsx",
        )
    )

    sim_service = MagicMock(spec=sim_mod.SimulationEndpointService)
    sim_service.get_simulation = AsyncMock(return_value=sim)
    sim_service.verify_stream_access = AsyncMock(return_value=None)

    async def _one_event(_sim_id: int, _user_id: int) -> Any:
        yield 'event: done\ndata: {"status": "COMPLETED", "done": true}\n\n'

    sim_service.stream_simulation_events = _one_event

    app.dependency_overrides[deps_module.get_current_user] = lambda: fake_user
    app.dependency_overrides[env_mod.get_environment_endpoint_service] = lambda: (
        env_service
    )
    app.dependency_overrides[sim_mod.get_simulation_endpoint_service] = lambda: (
        sim_service
    )

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        list_resp = await client.get("/api/v1/environments?skip=0&limit=10")
        assert list_resp.status_code == 200
        assert list_resp.headers["x-total-count"] == "1"
        assert len(list_resp.json()) == 1

        export_resp = await client.get(
            "/api/v1/environments/10/runs/77/export?format=xlsx"
        )
        assert export_resp.status_code == 200
        assert (
            export_resp.headers["content-type"]
            == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        assert (
            export_resp.headers["content-disposition"]
            == 'attachment; filename="run_77_export.xlsx"'
        )

        bad_fmt = await client.get("/api/v1/environments/10/runs/77/export?format=csv")
        assert bad_fmt.status_code == 422

        status_resp = await client.get("/api/v1/simulations/42/status")
        assert status_resp.status_code == 200
        assert status_resp.json() == {
            "id": 42,
            "status": "COMPLETED",
            "solve_time_s": 1.25,
            "error_message": None,
        }

        stream_resp = await client.get("/api/v1/simulations/42/stream")
        assert stream_resp.status_code == 200
        assert stream_resp.headers["content-type"].startswith("text/event-stream")
        assert stream_resp.headers["x-accel-buffering"] == "no"
        assert "event: done" in stream_resp.text
