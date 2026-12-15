"""Standalone unit and AST hygiene tests for TD-9B (Issue #394).

Covers:
- backend/app/services/comparison_runner.py
- backend/app/services/counterfactual_service.py
- backend/app/services/algorithm_comparison_service.py
- backend/app/services/algorithm_metadata_seeder.py
"""

from __future__ import annotations

import ast
import asyncio
import math
import os
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock

import pytest
from ezcross_engine.results import (
    AlgorithmMetadata as EngineAlgorithmMetadata,
)
from ezcross_engine.results import (
    HourlyDispatch as EngineHourlyDispatch,
)
from ezcross_engine.results import (
    KPIs as EngineKPIs,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.algorithm_comparison_service import AlgorithmComparisonService
from app.services.optimization.registry import OptimizationAlgorithm, registry
from app.services.optimization.schemas import (
    AssetSpec,
    HourlyDispatch,
    KPIs,
    OptimizationStatusStr,
    ProblemInputs,
    Solution,
    TariffSchedule,
)

SERVICES_DIR = Path(__file__).resolve().parents[2] / "app" / "services"
TARGET_SERVICE_FILES = (
    SERVICES_DIR / "comparison_runner.py",
    SERVICES_DIR / "counterfactual_service.py",
    SERVICES_DIR / "algorithm_comparison_service.py",
    SERVICES_DIR / "algorithm_metadata_seeder.py",
)


def _ensure_standalone_env() -> None:
    """Populate safe test-only env defaults so --noconftest runs without .env."""
    os.environ.setdefault(
        "DATABASE_URL",
        "postgresql+asyncpg://digires:digires_dev@localhost:5432/digires_test",
    )
    os.environ.setdefault(
        "SECRET_KEY",
        "standalone-unit-test-secret-key-at-least-32-chars",
    )


# ---------------------------------------------------------------------------
# Helpers & lightweight test doubles
# ---------------------------------------------------------------------------


@dataclass
class _FakeComparison:
    id: int = 1
    building_id: int = 10
    year: int = 2024
    pv_factor: float = 1.0
    bat_capacity_kwh: float = 10.0
    bat_power_kw: float = 5.0
    soc_min: float = 0.1
    soc_max: float = 0.9
    soc_initial: float = 0.5
    charge_efficiency: float = 0.95
    discharge_efficiency: float = 0.95
    power_contract_kw: float = 20.0
    mpc_horizon_hours: int = 4
    mpc_step_hours: int = 2


@dataclass
class _FakeEngineSolution:
    dispatch: tuple[EngineHourlyDispatch, ...]
    kpis: EngineKPIs
    metadata: EngineAlgorithmMetadata = field(
        default_factory=lambda: EngineAlgorithmMetadata(name="fake")
    )


def _make_engine_hour(
    hour: int,
    *,
    grid_import_kw: float = 1.0,
    grid_export_kw: float = 0.0,
    battery_charge_kw: float = 0.0,
    battery_discharge_kw: float = 0.0,
    battery_soc: float = 5.0,
    pv_kw: float = 0.5,
    demand_kw: float = 1.5,
) -> EngineHourlyDispatch:
    return EngineHourlyDispatch(
        hour=hour,
        pv_kw=pv_kw,
        battery_charge_kw=battery_charge_kw,
        battery_discharge_kw=battery_discharge_kw,
        grid_import_kw=grid_import_kw,
        grid_export_kw=grid_export_kw,
        battery_soc=battery_soc,
        demand_kw=demand_kw,
    )


def _make_problem_inputs(
    *,
    horizon_hours: int = 4,
    demand: list[float] | None = None,
    pv: list[float] | None = None,
    import_prices: list[float] | None = None,
    export_prices: list[float] | None = None,
    grid_limit_kw: float = 50.0,
) -> ProblemInputs:
    return ProblemInputs(
        environment_id=1,
        horizon_hours=horizon_hours,
        pv_forecast_p50=pv if pv is not None else [1.0] * horizon_hours,
        demand_forecast=demand if demand is not None else [2.0] * horizon_hours,
        assets=[
            AssetSpec(
                asset_id=1,
                asset_type="BATTERY",
                capacity_kw=5.0,
                capacity_kwh=10.0,
                soc_min=0.1,
                soc_max=0.9,
                charge_efficiency=0.95,
                discharge_efficiency=0.95,
            )
        ],
        tariffs=TariffSchedule(
            import_prices=(
                import_prices if import_prices is not None else [0.25] * horizon_hours
            ),
            export_prices=(
                export_prices if export_prices is not None else [0.10] * horizon_hours
            ),
        ),
        grid_limit_kw=grid_limit_kw,
    )


def _make_solution(
    *,
    algorithm: str,
    cost_eur: float,
    status: OptimizationStatusStr = "optimal",
    solve_time_s: float = 0.05,
    metadata: dict[str, Any] | None = None,
) -> Solution:
    return Solution(
        algorithm=algorithm,
        status=status,
        dispatch=[
            HourlyDispatch(
                hour=0,
                pv_kw=1.0,
                battery_charge_kw=0.0,
                battery_discharge_kw=0.0,
                grid_import_kw=1.0,
                grid_export_kw=0.0,
                battery_soc=5.0,
            )
        ],
        kpis=KPIs(
            total_cost_eur=cost_eur,
            grid_import_kwh=1.0,
            grid_export_kwh=0.0,
            self_consumption_pct=100.0,
            self_sufficiency_pct=50.0,
            peak_import_kw=1.0,
        ),
        solve_time_s=solve_time_s,
        metadata=metadata if metadata is not None else {},
    )


def _make_fake_simulation(**overrides: Any) -> Any:
    _ensure_standalone_env()
    from app.models.enums import SimulationStatus

    defaults: dict[str, Any] = {
        "status": SimulationStatus.COMPLETED,
        "algorithm_used": "rule_based",
        "horizon_hours": 4,
        "pv_factor": 1.0,
        "power_contract_kw": 50.0,
        "solve_time_s": 0.25,
        "dispatch": [
            {
                "hour": h,
                "pv_kw": 1.0,
                "battery_charge_kw": 0.0,
                "battery_discharge_kw": 0.0,
                "grid_import_kw": 1.0,
                "grid_export_kw": 0.0,
                "battery_soc": 5.0,
            }
            for h in range(4)
        ],
        "kpis": {
            "total_cost_eur": 1.0,
            "grid_import_kwh": 4.0,
            "grid_export_kwh": 0.0,
            "self_consumption_pct": 100.0,
            "self_sufficiency_pct": 50.0,
            "peak_import_kw": 1.0,
        },
        "forecast_data": {
            "demand": [2.0, 2.0, 2.0, 2.0],
            "pv": [1.0, 1.0, 1.0, 1.0],
            "tariffs": {
                "import_prices": [0.25, 0.25, 0.25, 0.25],
                "export_prices": [0.10, 0.10, 0.10, 0.10],
            },
            "assets": [
                {
                    "asset_id": 1,
                    "asset_type": "BATTERY",
                    "capacity_kw": 5.0,
                    "capacity_kwh": 10.0,
                    "soc_min": 0.1,
                    "soc_max": 0.9,
                    "charge_efficiency": 0.95,
                    "discharge_efficiency": 0.95,
                }
            ],
        },
    }
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


class _FakeAlgo(OptimizationAlgorithm):
    def __init__(
        self,
        algo_name: str,
        fn: Any,
    ) -> None:
        self._name = algo_name
        self._fn = fn

    @property
    def name(self) -> str:
        return self._name

    def solve(self, inputs: ProblemInputs) -> Solution:
        result: Solution = self._fn(inputs)
        return result

    def metadata(self) -> dict[str, Any]:
        return {"description": f"fake {self._name}"}


class _FakeResultScalars:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def all(self) -> list[Any]:
        return list(self._rows)


class _FakeExecuteResult:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def scalars(self) -> _FakeResultScalars:
        return _FakeResultScalars(self._rows)


class _FakeMetadataSession:
    """In-memory async session stub for idempotent seeder tests."""

    def __init__(self, *, fail_first_commit: bool = False) -> None:
        self.rows: dict[str, Any] = {}
        self.pending: list[Any] = []
        self.commit_count = 0
        self.rollback_count = 0
        self.execute_count = 0
        self._fail_first_commit = fail_first_commit

    async def execute(self, _statement: Any) -> _FakeExecuteResult:
        self.execute_count += 1
        return _FakeExecuteResult(list(self.rows.values()))

    def add(self, obj: Any) -> None:
        self.pending.append(obj)

    async def commit(self) -> None:
        self.commit_count += 1
        if self._fail_first_commit:
            self._fail_first_commit = False
            raise IntegrityError("INSERT", {}, Exception("duplicate key"))
        for obj in self.pending:
            self.rows[obj.name] = obj
        self.pending.clear()

    async def rollback(self) -> None:
        self.rollback_count += 1
        self.pending.clear()


# ---------------------------------------------------------------------------
# 1. AST & Source Hygiene Tests
# ---------------------------------------------------------------------------


class TestServiceASTHygiene:
    @pytest.mark.parametrize("path", TARGET_SERVICE_FILES)
    def test_no_suppressions(self, path: Path) -> None:
        source = path.read_text(encoding="utf-8")
        assert "# type: ignore" not in source, f"Found type: ignore in {path.name}"
        assert "# noqa" not in source, f"Found noqa in {path.name}"

    @pytest.mark.parametrize("path", TARGET_SERVICE_FILES)
    def test_no_wildcard_imports(self, path: Path) -> None:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    assert alias.name != "*", f"Wildcard import in {path.name}"

    @pytest.mark.parametrize("path", TARGET_SERVICE_FILES)
    def test_no_broad_or_bare_except_and_no_assert(self, path: Path) -> None:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ExceptHandler):
                assert node.type is not None, f"Bare except in {path.name}"
                if isinstance(node.type, ast.Name):
                    assert node.type.id not in {"Exception", "BaseException"}, (
                        f"Broad except {node.type.id} in {path.name}"
                    )
            assert not isinstance(node, ast.Assert), (
                f"Runtime assert found in {path.name}"
            )

    @pytest.mark.parametrize("path", TARGET_SERVICE_FILES)
    def test_all_functions_strictly_typed(self, path: Path) -> None:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                assert node.returns is not None, (
                    f"Missing return annotation on {node.name} in {path.name}"
                )
                all_args = (
                    list(node.args.posonlyargs)
                    + list(node.args.args)
                    + list(node.args.kwonlyargs)
                )
                for arg in all_args:
                    if arg.arg in {"self", "cls"}:
                        continue
                    assert arg.annotation is not None, (
                        f"Missing annotation for arg '{arg.arg}' on "
                        f"{node.name} in {path.name}"
                    )

    def test_comparison_runner_no_pandas_or_sys_path(self) -> None:
        source = (SERVICES_DIR / "comparison_runner.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                assert all(alias.name != "pandas" for alias in node.names)
            if isinstance(node, ast.ImportFrom):
                assert node.module != "pandas"
        assert "sys.path" not in source

    def test_algorithm_comparison_uses_get_running_loop(self) -> None:
        source = (SERVICES_DIR / "algorithm_comparison_service.py").read_text(
            encoding="utf-8"
        )
        assert "get_event_loop" not in source
        assert "get_running_loop" in source


# ---------------------------------------------------------------------------
# 2. comparison_runner.py Hardening Tests
# ---------------------------------------------------------------------------


class TestComparisonRunnerHardening:
    def test_hourly_index_valid_and_invalid(self) -> None:
        _ensure_standalone_env()
        from app.services import comparison_runner

        timestamps = comparison_runner._hourly_index(2024, horizon_hours=3)
        assert len(timestamps) == 3
        assert timestamps[0] == datetime(2024, 1, 1, 0, 0, 0)
        assert timestamps[2] == datetime(2024, 1, 1, 2, 0, 0)

        with pytest.raises(ValueError, match="year"):
            comparison_runner._hourly_index(0, horizon_hours=3)
        with pytest.raises(ValueError, match="year"):
            comparison_runner._hourly_index(10000, horizon_hours=3)
        with pytest.raises(ValueError, match="horizon_hours"):
            comparison_runner._hourly_index(2024, horizon_hours=0)

    def test_make_time_series_validation(self) -> None:
        _ensure_standalone_env()
        from app.services import comparison_runner

        timestamps = comparison_runner._hourly_index(2024, horizon_hours=2)
        with pytest.raises(ValueError, match="empty"):
            comparison_runner._make_time_series([], [], unit="kW", kind="demand")
        with pytest.raises(ValueError, match="length"):
            comparison_runner._make_time_series(
                timestamps, [1.0], unit="kW", kind="demand"
            )
        with pytest.raises(ValueError, match="finite"):
            comparison_runner._make_time_series(
                timestamps, [1.0, float("nan")], unit="kW", kind="demand"
            )

    @pytest.mark.parametrize(
        "overrides",
        [
            {"bat_capacity_kwh": 0.0},
            {"bat_capacity_kwh": float("nan")},
            {"bat_power_kw": -1.0},
            {"pv_factor": -0.5},
            {"pv_factor": float("inf")},
            {"soc_min": 0.8, "soc_initial": 0.5, "soc_max": 0.9},
            {"charge_efficiency": 0.0},
            {"discharge_efficiency": 1.1},
            {"power_contract_kw": 0.0},
            {"mpc_horizon_hours": 0},
            {"mpc_step_hours": 0},
        ],
    )
    def test_validate_comparison_config_rejects_invalid(
        self, overrides: dict[str, Any]
    ) -> None:
        _ensure_standalone_env()
        from app.services import comparison_runner

        cfg = _FakeComparison(**overrides)
        with pytest.raises(ValueError):
            comparison_runner._validate_comparison_config(cfg)

    def test_dispatch_and_kpis_payload_validation_and_copies(self) -> None:
        _ensure_standalone_env()
        from app.services import comparison_runner

        with pytest.raises(ValueError, match="empty dispatch"):
            comparison_runner._dispatch_to_payload(
                (), demand_values=[1.0], pv_values=[0.5]
            )
        hours = (_make_engine_hour(0), _make_engine_hour(1))
        with pytest.raises(ValueError, match="exceeds"):
            comparison_runner._dispatch_to_payload(
                hours, demand_values=[1.0], pv_values=[0.5]
            )

        demand = [2.0, 3.0]
        pv = [0.5, 1.0]
        payload = comparison_runner._dispatch_to_payload(
            hours, demand_values=demand, pv_values=pv
        )
        demand[0] = 999.0
        pv[0] = 999.0
        assert payload["demand"] == [2.0, 3.0]
        assert payload["pv"] == [0.5, 1.0]

        nan_hour = SimpleNamespace(
            grid_import_kw=float("nan"),
            grid_export_kw=0.0,
            battery_charge_kw=0.0,
            battery_discharge_kw=0.0,
            battery_soc=5.0,
        )
        with pytest.raises(ValueError, match="finite"):
            comparison_runner._dispatch_to_payload(
                cast(Any, (nan_hour,)),
                demand_values=[1.0],
                pv_values=[0.5],
            )

        bad_solution = SimpleNamespace(
            kpis=SimpleNamespace(
                grid_import_kwh=float("inf"),
                grid_export_kwh=0.0,
                peak_import_kw=1.0,
                self_sufficiency_pct=50.0,
                self_consumption_pct=50.0,
                total_cost_eur=1.0,
                pv_generation_kwh=1.0,
            )
        )
        with pytest.raises(ValueError, match="finite"):
            comparison_runner._kpis_to_payload(cast(Any, bad_solution))

    def test_rolling_milp_clamps_soc_and_guards_zero_totals(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _ensure_standalone_env()
        from app.services import comparison_runner

        seen_initial_socs: list[float] = []

        def _fake_opt(scenario: Any, **kwargs: Any) -> _FakeEngineSolution:
            seen_initial_socs.append(scenario.district.buildings[0].battery.soc_initial)
            horizon = scenario.horizon_hours
            # Intentionally return slightly out-of-bounds SoC (9.5 kWh > 0.9 * 10 kWh)
            dispatch = tuple(
                _make_engine_hour(
                    i,
                    grid_import_kw=0.0,
                    grid_export_kw=0.0,
                    battery_soc=9.5,
                    pv_kw=0.0,
                    demand_kw=0.0,
                )
                for i in range(horizon)
            )
            kpis = EngineKPIs(
                total_cost_eur=0.0,
                peak_import_kw=0.0,
                grid_import_kwh=0.0,
                grid_export_kwh=0.0,
                pv_generation_kwh=0.0,
                self_consumption_pct=0.0,
                self_sufficiency_pct=0.0,
            )
            return _FakeEngineSolution(dispatch=dispatch, kpis=kpis)

        monkeypatch.setattr(comparison_runner, "run_optimization", _fake_opt)
        cfg = _FakeComparison(mpc_horizon_hours=2, mpc_step_hours=2)
        demand = [0.0, 0.0, 0.0, 0.0]
        pv = [0.0, 0.0, 0.0, 0.0]
        dispatch_payload, kpi_payload, solve_time = comparison_runner._run_rolling_milp(
            cfg, demand, pv
        )
        # First window uses initial 0.5; second window must be clamped to soc_max (0.9)
        assert seen_initial_socs == [0.5, 0.9]
        assert kpi_payload["self_cons_pct"] == 0.0
        assert kpi_payload["self_suff_pct"] == 0.0
        assert solve_time >= 0.0
        assert len(dispatch_payload["grid_import"]) == 4

    def test_rolling_milp_clamps_negative_self_sufficiency_and_empty_dispatch(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _ensure_standalone_env()
        from app.services import comparison_runner

        def _over_import_opt(scenario: Any, **kwargs: Any) -> _FakeEngineSolution:
            dispatch = tuple(
                _make_engine_hour(
                    i,
                    grid_import_kw=5.0,
                    grid_export_kw=0.0,
                    battery_soc=5.0,
                    pv_kw=0.5,
                    demand_kw=1.0,
                )
                for i in range(scenario.horizon_hours)
            )
            kpis = EngineKPIs(
                total_cost_eur=0.0,
                peak_import_kw=5.0,
                grid_import_kwh=10.0,
                grid_export_kwh=0.0,
                pv_generation_kwh=1.0,
                self_consumption_pct=100.0,
                self_sufficiency_pct=0.0,
            )
            return _FakeEngineSolution(dispatch=dispatch, kpis=kpis)

        monkeypatch.setattr(comparison_runner, "run_optimization", _over_import_opt)
        cfg = _FakeComparison(mpc_horizon_hours=2, mpc_step_hours=2)
        _, kpi_payload, _ = comparison_runner._run_rolling_milp(
            cfg, [1.0, 1.0], [0.5, 0.5]
        )
        assert kpi_payload["self_suff_pct"] == 0.0

        def _empty_opt(scenario: Any, **kwargs: Any) -> _FakeEngineSolution:
            kpis = EngineKPIs(
                total_cost_eur=0.0,
                peak_import_kw=0.0,
                grid_import_kwh=0.0,
                grid_export_kwh=0.0,
                pv_generation_kwh=0.0,
                self_consumption_pct=0.0,
                self_sufficiency_pct=0.0,
            )
            return _FakeEngineSolution(dispatch=(), kpis=kpis)

        monkeypatch.setattr(comparison_runner, "run_optimization", _empty_opt)
        with pytest.raises(RuntimeError, match="empty dispatch"):
            comparison_runner._run_rolling_milp(cfg, [1.0, 1.0], [0.5, 0.5])

    @pytest.mark.asyncio
    async def test_run_comparison_end_to_end_and_missing_guards(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _ensure_standalone_env()
        from app.models.enums import ComparisonStatus
        from app.services import comparison_runner

        fake_db = AsyncMock(spec=AsyncSession)

        # Missing comparison
        monkeypatch.setattr(
            comparison_runner,
            "get_algorithm_comparison",
            AsyncMock(return_value=None),
        )
        with pytest.raises(ValueError, match="Comparison 42 not found"):
            await comparison_runner.run_comparison(42, fake_db)

        # Missing profiles
        cfg = _FakeComparison(
            id=7, pv_factor=2.0, mpc_horizon_hours=2, mpc_step_hours=2
        )
        monkeypatch.setattr(
            comparison_runner,
            "get_algorithm_comparison",
            AsyncMock(return_value=cfg),
        )
        status_mock = AsyncMock()
        monkeypatch.setattr(
            comparison_runner, "update_algorithm_comparison_status", status_mock
        )
        monkeypatch.setattr(
            comparison_runner,
            "get_building_timeseries",
            AsyncMock(return_value=None),
        )
        with pytest.raises(ValueError, match="Demand and PV profiles must exist"):
            await comparison_runner.run_comparison(7, fake_db)
        status_mock.assert_awaited_once_with(
            fake_db, cfg, status=ComparisonStatus.RUNNING
        )

        # Happy path
        async def _fake_get_ts(
            _db: Any, *, building_id: int, kind: Any, year: int
        ) -> Any:
            if kind.value == "demand":
                return SimpleNamespace(values=[2.0, 2.0])
            return SimpleNamespace(values=[1.0, 1.5])

        def _fake_opt(scenario: Any, **kwargs: Any) -> _FakeEngineSolution:
            dispatch = tuple(
                _make_engine_hour(i, grid_import_kw=1.0, battery_soc=5.0)
                for i in range(scenario.horizon_hours)
            )
            kpis = EngineKPIs(
                total_cost_eur=1.5,
                peak_import_kw=1.0,
                grid_import_kwh=float(scenario.horizon_hours),
                grid_export_kwh=0.0,
                pv_generation_kwh=5.0,
                self_consumption_pct=100.0,
                self_sufficiency_pct=50.0,
            )
            return _FakeEngineSolution(dispatch=dispatch, kpis=kpis)

        results_mock = AsyncMock()
        monkeypatch.setattr(comparison_runner, "get_building_timeseries", _fake_get_ts)
        monkeypatch.setattr(comparison_runner, "run_optimization", _fake_opt)
        monkeypatch.setattr(
            comparison_runner, "update_algorithm_comparison_results", results_mock
        )

        await comparison_runner.run_comparison(7, fake_db)
        results_mock.assert_awaited_once()
        assert results_mock.await_args is not None
        kwargs = results_mock.await_args.kwargs
        assert kwargs["rule_based_dispatch"]["pv"] == [2.0, 3.0]
        assert math.isfinite(kwargs["solve_time_s"])
        assert kwargs["solve_time_s"] >= 0.0


# ---------------------------------------------------------------------------
# 3. counterfactual_service.py Hardening Tests
# ---------------------------------------------------------------------------


class TestCounterfactualServiceHardening:
    def test_reconstruct_problem_inputs_handles_empty_tariffs_and_zero_pv_factor(
        self,
    ) -> None:
        _ensure_standalone_env()
        from app.services.counterfactual_service import CounterfactualService

        sim = _make_fake_simulation(
            pv_factor=0.0,
            forecast_data={
                "demand": [2.0, 3.0, 4.0, 5.0],
                "pv": [1.0, 2.0, 3.0, 4.0],
                "tariffs": {"import_prices": [], "export_prices": []},
                "assets": [],
            },
        )
        service = CounterfactualService(AsyncMock(spec=AsyncSession))
        inputs = service._reconstruct_problem_inputs(sim)

        assert inputs.pv_forecast_p50 == [0.0, 0.0, 0.0, 0.0]
        assert inputs.tariffs.import_prices == [0.25, 0.25, 0.25, 0.25]
        assert inputs.tariffs.export_prices == [0.10, 0.10, 0.10, 0.10]
        assert len(inputs.assets) == 1
        assert inputs.assets[0].asset_type == "BATTERY"

    def test_reconstruct_problem_inputs_rejects_invalid_and_non_finite(self) -> None:
        _ensure_standalone_env()
        from app.services.counterfactual_service import CounterfactualService

        service = CounterfactualService(AsyncMock(spec=AsyncSession))

        # Runs without a stored demand series (forecast_data NULL, or saved
        # before the runner persisted its inputs) cannot be re-solved honestly.
        with pytest.raises(ValueError, match="no demand series; re-run"):
            service._reconstruct_problem_inputs(
                _make_fake_simulation(forecast_data=None, horizon_hours=4)
            )

        with pytest.raises(ValueError, match="must be a mapping"):
            service._reconstruct_problem_inputs(
                _make_fake_simulation(forecast_data=["not", "a", "mapping"])
            )

        with pytest.raises(ValueError, match="no demand series"):
            service._reconstruct_problem_inputs(
                _make_fake_simulation(
                    forecast_data={"demand": [], "pv": []}, horizon_hours=None
                )
            )

        with pytest.raises(ValueError, match="finite"):
            service._reconstruct_problem_inputs(
                _make_fake_simulation(
                    forecast_data={
                        "demand": [1.0, float("nan"), 1.0, 1.0],
                        "pv": [0.0, 0.0, 0.0, 0.0],
                    }
                )
            )

        with pytest.raises(ValueError, match="pv_factor"):
            service._reconstruct_problem_inputs(_make_fake_simulation(pv_factor=-1.0))

        with pytest.raises(ValueError, match="Unsupported asset_type"):
            service._reconstruct_problem_inputs(
                _make_fake_simulation(
                    forecast_data={
                        "demand": [1.0, 1.0, 1.0, 1.0],
                        "pv": [0.0, 0.0, 0.0, 0.0],
                        "assets": [{"asset_type": "NUCLEAR", "capacity_kw": 5.0}],
                    }
                )
            )

        with pytest.raises(ValueError, match="power_contract_kw"):
            service._reconstruct_problem_inputs(
                _make_fake_simulation(power_contract_kw=-1.0)
            )

        # 0 kW means "no contract": the default limit, as simulation_runner uses.
        no_contract = service._reconstruct_problem_inputs(
            _make_fake_simulation(power_contract_kw=0.0)
        )
        assert no_contract.grid_limit_kw == 100.0

    def test_reconstruct_solution_handles_none_cost_and_clamps_pct(self) -> None:
        _ensure_standalone_env()
        from app.services.counterfactual_service import CounterfactualService

        sim = _make_fake_simulation(
            kpis={
                "total_cost_eur": None,
                "grid_import_kwh": 12.0,
                "grid_export_kwh": 0.0,
                "self_consumption_pct": 105.0,
                "self_sufficiency_pct": 102.0,
                "peak_import_kw": 3.0,
            }
        )
        service = CounterfactualService(AsyncMock(spec=AsyncSession))
        sol = service._reconstruct_solution(sim)
        assert sol.kpis.total_cost_eur == 12.0
        assert sol.kpis.self_consumption_pct == 100.0
        assert sol.kpis.self_sufficiency_pct == 100.0

        bad_sim = _make_fake_simulation(kpis={"total_cost_eur": float("inf")})
        with pytest.raises(ValueError, match="finite"):
            service._reconstruct_solution(bad_sim)

        # Dispatch is the runner's list of HourlyDispatch rows; anything else,
        # or a row missing a field, must not be zero-filled into a baseline.
        with pytest.raises(ValueError, match="non-empty list of rows"):
            service._reconstruct_solution(_make_fake_simulation(dispatch=[]))
        with pytest.raises(ValueError, match="non-empty list of rows"):
            service._reconstruct_solution(
                _make_fake_simulation(dispatch={"grid_import": [1.0] * 4})
            )
        short_row = {k: v for k, v in sim.dispatch[0].items() if k != "battery_soc"}
        with pytest.raises(ValueError, match=r"dispatch\[1\] missing battery_soc"):
            service._reconstruct_solution(
                _make_fake_simulation(dispatch=[sim.dispatch[0], short_row])
            )

    def test_reconstruct_solution_reads_kpis_written_by_kpi_suite(self) -> None:
        """Baseline KPIs come from the keys a real simulation run persists.

        ``simulation_runner`` stores ``compute_full_kpi_suite`` output as
        ``Simulation.kpis``. 4 h of 2 kW demand, 1 kW PV fully self-consumed
        and 1 kW import give 100 % self-consumption, 50 % self-sufficiency,
        4 kWh import and a 1 kW import peak.
        """
        _ensure_standalone_env()
        from app.services.calculations.kpi_suite import compute_full_kpi_suite
        from app.services.counterfactual_service import CounterfactualService

        kpis = compute_full_kpi_suite(
            dispatch=[
                {
                    "grid_import_kw": 1.0,
                    "grid_export_kw": 0.0,
                    "battery_charge_kw": 0.0,
                    "battery_discharge_kw": 0.0,
                    "battery_soc": 5.0,
                }
            ]
            * 4,
            pv_forecast_p50=[1.0] * 4,
            demand_forecast=[2.0] * 4,
            tariffs_import=[0.25] * 4,
            tariffs_export=[0.10] * 4,
            capex_eur=0.0,
            discount_rate=0.05,
            project_lifetime_years=20,
            country="NL",
            algorithm="rule_based",
            solve_time_s=0.25,
            forecast_mape_pct=None,
        )
        # Dispatch series disagree with the KPIs so a series fallback cannot
        # satisfy the assertions; only the persisted KPI values can.
        sim = _make_fake_simulation(
            kpis=kpis,
            dispatch=[
                {
                    "hour": h,
                    "pv_kw": 0.0,
                    "battery_charge_kw": 0.0,
                    "battery_discharge_kw": 0.0,
                    "grid_import_kw": 9.0,
                    "grid_export_kw": 9.0,
                    "battery_soc": 0.0,
                }
                for h in range(4)
            ],
        )
        sol = CounterfactualService(AsyncMock(spec=AsyncSession))._reconstruct_solution(
            sim
        )

        assert sol.kpis.self_consumption_pct == pytest.approx(100.0)
        assert sol.kpis.self_sufficiency_pct == pytest.approx(50.0)
        assert sol.kpis.grid_import_kwh == pytest.approx(4.0)
        assert sol.kpis.grid_export_kwh == pytest.approx(0.0)
        assert sol.kpis.peak_import_kw == pytest.approx(1.0)
        assert sol.kpis.total_cost_eur == pytest.approx(kpis["total_cost_eur"])

    @pytest.mark.asyncio
    async def test_generate_counterfactual_validation_and_defensive_copies(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _ensure_standalone_env()
        from app.services import counterfactual_service
        from app.services.counterfactual_service import CounterfactualService

        fake_db = AsyncMock(spec=AsyncSession)
        service = CounterfactualService(fake_db)

        # Non-finite value rejected before DB access
        with pytest.raises(ValueError, match="finite"):
            await service.generate_counterfactual(1, "battery_capacity", float("nan"))
        with pytest.raises(ValueError, match="finite"):
            await service.generate_counterfactual(1, "battery_capacity", float("inf"))

        sim = _make_fake_simulation()
        monkeypatch.setattr(
            counterfactual_service, "get_simulation", AsyncMock(return_value=sim)
        )
        stored_payloads: list[dict[str, Any]] = []

        async def _fake_create_cf(_db: Any, **kwargs: Any) -> SimpleNamespace:
            stored_payloads.append(kwargs)
            return SimpleNamespace(id=1, **kwargs)

        monkeypatch.setattr(
            counterfactual_service, "create_counterfactual", _fake_create_cf
        )

        # Fractional shift hours rejected
        with pytest.raises(ValueError, match="integer number of hours"):
            await service.generate_counterfactual(
                1, "ev_charging_shift", 1.5, ev_load_profile=[0.0, 1.0, 0.0, 0.0]
            )

        # Non-finite EV profile rejected
        with pytest.raises(ValueError, match="finite"):
            await service.generate_counterfactual(
                1,
                "ev_charging_shift",
                1.0,
                ev_load_profile=[0.0, float("nan"), 0.0, 0.0],
            )

        # Happy path + defensive copy isolation
        result = await service.generate_counterfactual(1, "battery_capacity", 15.0)
        assert result["parameter"] == "battery_capacity"
        assert result["base_value"] == 10.0
        assert result["counterfactual_value"] == 15.0
        result["deltas"]["cost_eur"] = 999999.0
        assert stored_payloads[0]["kpi_deltas"]["cost_eur"] != 999999.0

    @pytest.mark.asyncio
    async def test_list_counterfactuals_returns_defensive_copies(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _ensure_standalone_env()
        from app.services import counterfactual_service
        from app.services.counterfactual_service import CounterfactualService

        orig_params = {"battery_capacity": 10.0}
        cf_params = {"battery_capacity": 15.0}
        kpi_deltas = {"cost_eur": -0.5}
        row = SimpleNamespace(
            id=1,
            simulation_id=9,
            original_params=orig_params,
            counterfactual_params=cf_params,
            original_cost=10.0,
            counterfactual_cost=9.5,
            cost_delta=-0.5,
            cost_delta_pct=-5.0,
            kpi_deltas=kpi_deltas,
            created_at=datetime.now(UTC),
        )
        monkeypatch.setattr(
            counterfactual_service,
            "get_counterfactuals_by_simulation",
            AsyncMock(return_value=[row]),
        )
        service = CounterfactualService(AsyncMock(spec=AsyncSession))
        items = await service.list_counterfactuals(9)
        assert len(items) == 1
        items[0].original_params["battery_capacity"] = -1.0
        assert items[0].kpi_deltas is not None
        items[0].kpi_deltas["cost_eur"] = 123.0
        assert orig_params["battery_capacity"] == 10.0
        assert kpi_deltas["cost_eur"] == -0.5


# ---------------------------------------------------------------------------
# 4. algorithm_comparison_service.py Hardening Tests
# ---------------------------------------------------------------------------


class TestAlgorithmComparisonServiceHardening:
    @pytest.mark.asyncio
    async def test_input_validation_rejects_bad_arguments(self) -> None:
        service = AlgorithmComparisonService()
        inputs = _make_problem_inputs()

        with pytest.raises(ValueError, match="At least one"):
            await service.compare_algorithms(inputs, [])

        with pytest.raises(ValueError, match="Duplicate"):
            await service.compare_algorithms(inputs, ["rule_based", "rule_based"])

        with pytest.raises(ValueError, match="non-empty"):
            await service.compare_algorithms(inputs, ["   "])

        with pytest.raises(ValueError, match="timeout_seconds"):
            await service.compare_algorithms(
                inputs, ["rule_based"], timeout_seconds=0.0
            )
        with pytest.raises(ValueError, match="timeout_seconds"):
            await service.compare_algorithms(
                inputs, ["rule_based"], timeout_seconds=float("nan")
            )

        # ProblemInputs rejects non-finite forecasts at construction (#273); the
        # service re-checks inputs built without validation.
        with pytest.raises(ValueError, match="finite"):
            _make_problem_inputs(demand=[1.0, float("nan"), 1.0, 1.0])
        bad_inputs = inputs.model_copy(
            update={"demand_forecast": [1.0, float("nan"), 1.0, 1.0]}
        )
        with pytest.raises(ValueError, match="finite"):
            await service.compare_algorithms(bad_inputs, ["rule_based"])

    @pytest.mark.asyncio
    async def test_zero_and_negative_costs_rank_before_positive_and_errors(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake_algos: dict[str, OptimizationAlgorithm] = {
            "algo_pos": _FakeAlgo(
                "algo_pos",
                lambda _inp: _make_solution(algorithm="algo_pos", cost_eur=12.5),
            ),
            "algo_zero": _FakeAlgo(
                "algo_zero",
                lambda _inp: _make_solution(algorithm="algo_zero", cost_eur=0.0),
            ),
            "algo_neg": _FakeAlgo(
                "algo_neg",
                lambda _inp: _make_solution(algorithm="algo_neg", cost_eur=-3.0),
            ),
            "algo_err": _FakeAlgo(
                "algo_err",
                lambda _inp: (_ for _ in ()).throw(RuntimeError("solver crash")),
            ),
            "algo_nan": _FakeAlgo(
                "algo_nan",
                lambda _inp: _make_solution(
                    algorithm="algo_nan", cost_eur=float("nan")
                ),
            ),
        }
        monkeypatch.setattr(registry, "_algorithms", fake_algos)

        service = AlgorithmComparisonService()
        result = await service.compare_algorithms(
            _make_problem_inputs(),
            ["algo_pos", "algo_zero", "algo_neg", "algo_err", "algo_nan"],
            timeout_seconds=5.0,
        )

        ordered = [(a["name"], a["rank"], a["status"]) for a in result["algorithms"]]
        assert ordered[:3] == [
            ("algo_neg", 1, "optimal"),
            ("algo_zero", 2, "optimal"),
            ("algo_pos", 3, "optimal"),
        ]
        errored = {
            a["name"]: (a["rank"], a["status"]) for a in result["algorithms"][3:]
        }
        assert errored == {
            "algo_err": (None, "error"),
            "algo_nan": (None, "error"),
        }

    @pytest.mark.asyncio
    async def test_timeout_isolation_and_defensive_copies(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        shared_meta = {"solver": "fast", "nested": {"x": 1}}

        release_slow = threading.Event()

        def _mutating_fast(inp: ProblemInputs) -> Solution:
            inp.demand_forecast[0] = 9999.0
            return _make_solution(algorithm="fast", cost_eur=2.0, metadata=shared_meta)

        def _slow(_inp: ProblemInputs) -> Solution:
            release_slow.wait(timeout=2.0)
            return _make_solution(algorithm="slow", cost_eur=1.0)

        fake_algos: dict[str, OptimizationAlgorithm] = {
            "fast": _FakeAlgo("fast", _mutating_fast),
            "slow": _FakeAlgo("slow", _slow),
        }
        monkeypatch.setattr(registry, "_algorithms", fake_algos)

        inputs = _make_problem_inputs()
        service = AlgorithmComparisonService()
        try:
            result = await service.compare_algorithms(
                inputs, ["fast", "slow"], timeout_seconds=0.02
            )
        finally:
            release_slow.set()

        # Caller's ProblemInputs was not mutated by _mutating_fast
        assert inputs.demand_forecast[0] == 2.0

        by_name = {a["name"]: a for a in result["algorithms"]}
        assert by_name["fast"]["rank"] == 1
        assert by_name["slow"]["status"] == "error"
        assert by_name["slow"]["rank"] is None
        assert "exceeded timeout" in by_name["slow"]["error"]

        # Mutating returned metadata does not mutate solver's metadata
        by_name["fast"]["metadata"]["nested"]["x"] = 999
        assert shared_meta["nested"] == {"x": 1}

    @pytest.mark.asyncio
    async def test_cancelled_error_propagates(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def _cancel(*_args: Any, **_kwargs: Any) -> Solution:
            raise asyncio.CancelledError()

        monkeypatch.setattr(
            registry,
            "_algorithms",
            {
                "rule_based": _FakeAlgo(
                    "rule_based",
                    lambda _inp: _make_solution(algorithm="rule_based", cost_eur=1.0),
                )
            },
        )
        service = AlgorithmComparisonService()
        monkeypatch.setattr(service, "_run_single_algorithm", _cancel)

        with pytest.raises(asyncio.CancelledError):
            await service.compare_algorithms(_make_problem_inputs(), ["rule_based"])


# ---------------------------------------------------------------------------
# 5. algorithm_metadata_seeder.py Hardening Tests
# ---------------------------------------------------------------------------


class TestAlgorithmMetadataSeederHardening:
    def test_definitions_defensive_copy_and_validation(self) -> None:
        _ensure_standalone_env()
        from app.services.algorithm_metadata_seeder import (
            CORE_ALGORITHMS,
            EXPERIMENTAL_ALGORITHMS,
            get_algorithm_metadata_definitions,
        )

        core_defs = get_algorithm_metadata_definitions(include_experimental=False)
        all_defs = get_algorithm_metadata_definitions(include_experimental=True)
        assert len(core_defs) == len(CORE_ALGORITHMS)
        assert len(all_defs) == len(CORE_ALGORITHMS) + len(EXPERIMENTAL_ALGORITHMS)

        # Mutate returned nested structures; module constants must remain intact
        core_defs[0]["xai_methods"].append("MUTATED")
        core_defs[0]["recommended_for"]["hacked"] = True
        assert "MUTATED" not in CORE_ALGORITHMS[0]["xai_methods"]
        assert "hacked" not in CORE_ALGORITHMS[0]["recommended_for"]

        with pytest.raises(ValueError, match="boolean"):
            get_algorithm_metadata_definitions(include_experimental=cast(Any, "yes"))

    @pytest.mark.asyncio
    async def test_seed_idempotent_updates_and_integrity_retry(self) -> None:
        _ensure_standalone_env()
        from app.services.algorithm_metadata_seeder import (
            CORE_ALGORITHMS,
            EXPERIMENTAL_ALGORITHMS,
            seed_algorithm_metadata,
        )

        session = _FakeMetadataSession()
        await seed_algorithm_metadata(cast(Any, session), include_experimental=False)
        assert len(session.rows) == len(CORE_ALGORITHMS)
        assert session.commit_count == 1

        # Mutate ORM instance nested containers; global constants stay untouched
        rb_row = session.rows["rule_based"]
        rb_row.xai_methods.append("TAMPERED")
        assert "TAMPERED" not in CORE_ALGORITHMS[0]["xai_methods"]

        # Re-seeding repairs drift without duplicating rows
        await seed_algorithm_metadata(cast(Any, session), include_experimental=False)
        assert len(session.rows) == len(CORE_ALGORITHMS)
        assert "TAMPERED" not in session.rows["rule_based"].xai_methods

        # Second clean re-run with experimental adds experimental without duplicates
        await seed_algorithm_metadata(cast(Any, session), include_experimental=True)
        assert len(session.rows) == len(CORE_ALGORITHMS) + len(EXPERIMENTAL_ALGORITHMS)

        # Concurrent IntegrityError triggers rollback and clean retry
        racy_session = _FakeMetadataSession(fail_first_commit=True)
        await seed_algorithm_metadata(
            cast(Any, racy_session), include_experimental=False
        )
        assert racy_session.rollback_count == 1
        assert racy_session.commit_count == 2
        assert len(racy_session.rows) == len(CORE_ALGORITHMS)

    @pytest.mark.asyncio
    async def test_get_recommended_algorithm_branches_and_validation(self) -> None:
        _ensure_standalone_env()
        from app.services.algorithm_metadata_seeder import get_recommended_algorithm

        fake_db = AsyncMock(spec=AsyncSession)

        assert (
            await get_recommended_algorithm(
                fake_db, building_count=3, optimality_priority="critical"
            )
            == "district_milp"
        )
        assert (
            await get_recommended_algorithm(
                fake_db, building_count=3, optimality_priority="high"
            )
            == "qmix"
        )
        assert (
            await get_recommended_algorithm(
                fake_db, building_count=1, speed_priority=" CRITICAL "
            )
            == "rule_based"
        )
        assert (
            await get_recommended_algorithm(
                fake_db, building_count=1, optimality_priority="critical"
            )
            == "milp"
        )
        assert (
            await get_recommended_algorithm(
                fake_db, building_count=1, has_battery=True, battery_kwh=12.0
            )
            == "sac"
        )
        assert (
            await get_recommended_algorithm(
                fake_db, building_count=1, has_battery=True, battery_kwh=5.0
            )
            == "ppo"
        )
        assert (
            await get_recommended_algorithm(
                fake_db, building_count=1, has_battery=False, speed_priority="low"
            )
            == "milp"
        )
        assert (
            await get_recommended_algorithm(
                fake_db, building_count=1, has_battery=False
            )
            == "sac"
        )

        # Invalid inputs rejected
        with pytest.raises(ValueError, match="building_count"):
            await get_recommended_algorithm(fake_db, building_count=0)
        with pytest.raises(ValueError, match="building_count"):
            await get_recommended_algorithm(fake_db, building_count=True)
        with pytest.raises(ValueError, match="battery_kwh"):
            await get_recommended_algorithm(
                fake_db, has_battery=True, battery_kwh=float("nan")
            )
        with pytest.raises(ValueError, match="battery_kwh"):
            await get_recommended_algorithm(fake_db, has_battery=True, battery_kwh=-1.0)
        with pytest.raises(ValueError, match="speed_priority"):
            await get_recommended_algorithm(fake_db, speed_priority="urgent")
        with pytest.raises(ValueError, match="optimality_priority"):
            await get_recommended_algorithm(fake_db, optimality_priority="max")
