"""Layer-conformance and unit tests for algorithm_comparison and rule_extraction.

Verifies:
1. AST layer conformance: zero SQLAlchemy imports, zero direct DB operations,
   and zero broad ``except Exception`` catches in both endpoint files (and zero
   broad ``except Exception`` catches in the extracted services).
2. Full service-layer unit coverage (ownership, status validation, error
   mapping, Redis degradation, KPI persistence, heuristic rule extraction).
3. FastAPI route contract parity (status codes, detail messages, response
   shapes, and ``Depends(get_db)`` override compatibility) under
   ``pytest --noconftest``.
"""

from __future__ import annotations

import ast
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from redis.exceptions import ConnectionError as RedisConnectionError

os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+asyncpg://digires:digires_dev@localhost:5432/digires_test",
)
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-unit-tests-only-32-chars")

from app.api.v1.endpoints import algorithm_comparison as algo_comp_endpoint  # noqa: E402
from app.api.v1.endpoints import rule_extraction as rule_extraction_endpoint  # noqa: E402
from app.core.database import get_db  # noqa: E402
from app.core.deps import get_current_user  # noqa: E402
from app.models.enums import SimulationStatus  # noqa: E402
from app.schemas.algorithm_comparison import (  # noqa: E402
    SimulationComparisonRequest,
    SimulationComparisonResponse,
)
from app.services import (  # noqa: E402
    algorithm_comparison_endpoint_service as algo_comp_service,
)
from app.services import rule_extraction_service  # noqa: E402
from app.services.algorithm_comparison_service import (  # noqa: E402
    AlgorithmComparisonService,
)
from app.services.counterfactual_service import CounterfactualService  # noqa: E402

BACKEND_ROOT = Path(__file__).resolve().parents[2]
ENDPOINT_FILES = [
    BACKEND_ROOT / "app/api/v1/endpoints/algorithm_comparison.py",
    BACKEND_ROOT / "app/api/v1/endpoints/rule_extraction.py",
]
SERVICE_FILES = [
    BACKEND_ROOT / "app/services/algorithm_comparison_endpoint_service.py",
    BACKEND_ROOT / "app/services/rule_extraction_service.py",
]

FORBIDDEN_DB_METHODS = frozenset(
    {
        "execute",
        "commit",
        "add",
        "add_all",
        "refresh",
        "delete",
        "flush",
        "rollback",
        "scalars",
        "scalar",
        "scalar_one",
        "scalar_one_or_none",
    }
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _dispatch_rows(
    power_kw: list[float],
    *,
    soc_kwh: list[float] | None = None,
    pv_kw: list[float] | None = None,
) -> list[dict[str, Any]]:
    """HourlyDispatch rows as simulation_runner persists them (+ = charging)."""
    return [
        {
            "hour": h,
            "pv_kw": pv_kw[h] if pv_kw else 0.0,
            "battery_charge_kw": max(p, 0.0),
            "battery_discharge_kw": max(-p, 0.0),
            "grid_import_kw": 0.0,
            "grid_export_kw": 0.0,
            "battery_soc": soc_kwh[h] if soc_kwh else 0.0,
        }
        for h, p in enumerate(power_kw)
    ]


def _make_simulation(
    *,
    sim_id: int = 10,
    strategy_id: int = 20,
    status: SimulationStatus = SimulationStatus.COMPLETED,
    algorithm_used: str | None = "sac",
    horizon_hours: int = 24,
    dispatch: list[dict[str, Any]] | None = None,
    forecast_data: dict[str, Any] | None = None,
    kpis: dict[str, Any] | None = None,
    pv_factor: float = 1.0,
    power_contract_kw: float | None = 100.0,
) -> Any:
    return SimpleNamespace(
        id=sim_id,
        strategy_id=strategy_id,
        status=status,
        algorithm_used=algorithm_used,
        horizon_hours=horizon_hours,
        dispatch=dispatch,
        forecast_data=forecast_data,
        kpis=kpis,
        pv_factor=pv_factor,
        power_contract_kw=power_contract_kw,
    )


def _sample_comparison_payload(simulation_id: int = 10) -> dict[str, Any]:
    return {
        "algorithms": [
            {
                "name": "milp",
                "status": "optimal",
                "solve_time_s": 0.12,
                "cost_eur": 42.5,
                "grid_import_kwh": 100.0,
                "grid_export_kwh": 10.0,
                "self_consumption_pct": 75.0,
                "self_sufficiency_pct": 60.0,
                "peak_import_kw": 8.0,
                "violations": 0,
                "rank": 1,
                "metadata": {},
            },
            {
                "name": "rule_based",
                "status": "feasible",
                "solve_time_s": 0.01,
                "cost_eur": 50.0,
                "grid_import_kwh": 120.0,
                "grid_export_kwh": 5.0,
                "self_consumption_pct": 65.0,
                "self_sufficiency_pct": 50.0,
                "peak_import_kw": 9.5,
                "violations": 0,
                "rank": 2,
                "metadata": {},
            },
        ],
        "problem_summary": {
            "horizon_hours": 24,
            "num_assets": 1,
            "grid_limit_kw": 100.0,
        },
    }


def _patch_ownership_chain(
    monkeypatch: pytest.MonkeyPatch,
    module: Any,
    *,
    simulation: Any,
    strategy: Any = "DEFAULT",
    scenario: Any = "DEFAULT",
    environment: Any = "DEFAULT",
    owner_user_id: int = 1,
) -> None:
    if strategy == "DEFAULT":
        strategy = SimpleNamespace(id=20, scenario_id=30)
    if scenario == "DEFAULT":
        scenario = SimpleNamespace(id=30, environment_id=40)
    if environment == "DEFAULT":
        environment = SimpleNamespace(id=40, user_id=owner_user_id)

    monkeypatch.setattr(module, "get_simulation", AsyncMock(return_value=simulation))
    monkeypatch.setattr(module, "get_strategy", AsyncMock(return_value=strategy))
    monkeypatch.setattr(module, "get_scenario", AsyncMock(return_value=scenario))
    monkeypatch.setattr(module, "get_environment", AsyncMock(return_value=environment))


def _is_broad_exception_handler(handler: ast.ExceptHandler) -> bool:
    if handler.type is None:
        return True
    if isinstance(handler.type, ast.Name) and handler.type.id in {
        "Exception",
        "BaseException",
    }:
        return True
    if isinstance(handler.type, ast.Tuple):
        return any(
            isinstance(elt, ast.Name) and elt.id in {"Exception", "BaseException"}
            for elt in handler.type.elts
        )
    return False


# ---------------------------------------------------------------------------
# 1. AST Layer-Conformance Tests
# ---------------------------------------------------------------------------


class TestAstLayerConformance:
    """Enforce strict endpoint/service layer separation via AST inspection."""

    @pytest.mark.parametrize("endpoint_path", ENDPOINT_FILES, ids=lambda p: p.name)
    def test_no_sqlalchemy_imports_in_endpoints(self, endpoint_path: Path) -> None:
        tree = ast.parse(endpoint_path.read_text(encoding="utf-8"))
        sqlalchemy_imports: list[str] = []

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "sqlalchemy" or alias.name.startswith(
                        "sqlalchemy."
                    ):
                        sqlalchemy_imports.append(alias.name)
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                if module == "sqlalchemy" or module.startswith("sqlalchemy."):
                    sqlalchemy_imports.append(module)

        assert sqlalchemy_imports == [], (
            f"{endpoint_path.name} must not import SQLAlchemy: {sqlalchemy_imports}"
        )

    @pytest.mark.parametrize("endpoint_path", ENDPOINT_FILES, ids=lambda p: p.name)
    def test_no_direct_db_calls_or_select_in_endpoints(
        self, endpoint_path: Path
    ) -> None:
        tree = ast.parse(endpoint_path.read_text(encoding="utf-8"))
        violations: list[str] = []

        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if isinstance(func, ast.Name) and func.id == "select":
                violations.append(f"line {node.lineno}: select()")
            elif isinstance(func, ast.Attribute):
                if func.attr == "select" or func.attr in FORBIDDEN_DB_METHODS:
                    violations.append(f"line {node.lineno}: .{func.attr}()")

        assert violations == [], (
            f"{endpoint_path.name} must not execute direct DB calls: {violations}"
        )

    @pytest.mark.parametrize(
        "file_path",
        ENDPOINT_FILES + SERVICE_FILES,
        ids=lambda p: p.name,
    )
    def test_no_broad_except_exception(self, file_path: Path) -> None:
        tree = ast.parse(file_path.read_text(encoding="utf-8"))
        broad_catches = [
            f"line {node.lineno}"
            for node in ast.walk(tree)
            if isinstance(node, ast.ExceptHandler) and _is_broad_exception_handler(node)
        ]

        assert broad_catches == [], (
            f"{file_path.name} must not use broad except Exception/bare except: "
            f"{broad_catches}"
        )


# ---------------------------------------------------------------------------
# 2. Algorithm Comparison Service Unit Tests
# ---------------------------------------------------------------------------


class TestAlgorithmComparisonEndpointService:
    """Unit tests for algorithm_comparison_endpoint_service."""

    @pytest.mark.asyncio
    async def test_get_owned_simulation_success(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        sim = _make_simulation(sim_id=10)
        _patch_ownership_chain(
            monkeypatch, algo_comp_service, simulation=sim, owner_user_id=7
        )

        result = await algo_comp_service.get_owned_simulation(
            MagicMock(), simulation_id=10, user_id=7
        )

        assert result is sim

    @pytest.mark.asyncio
    async def test_get_owned_simulation_missing_simulation(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_ownership_chain(monkeypatch, algo_comp_service, simulation=None)

        with pytest.raises(
            algo_comp_service.SimulationNotFoundError,
            match="Simulation 99 not found",
        ):
            await algo_comp_service.get_owned_simulation(
                MagicMock(), simulation_id=99, user_id=1
            )

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("overrides",),
        [
            ({"strategy": None},),
            ({"scenario": None},),
            ({"environment": None},),
            ({"owner_user_id": 999},),
        ],
        ids=["missing-strategy", "missing-scenario", "missing-env", "other-user"],
    )
    async def test_get_owned_simulation_rejects_broken_or_unowned_chain(
        self,
        monkeypatch: pytest.MonkeyPatch,
        overrides: dict[str, Any],
    ) -> None:
        sim = _make_simulation(sim_id=10)
        _patch_ownership_chain(
            monkeypatch, algo_comp_service, simulation=sim, **overrides
        )

        with pytest.raises(
            algo_comp_service.SimulationNotFoundError,
            match=r"^Simulation not found$",
        ):
            await algo_comp_service.get_owned_simulation(
                MagicMock(), simulation_id=10, user_id=1
            )

    @pytest.mark.asyncio
    async def test_run_comparison_happy_path_caches_result(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        sim = _make_simulation(sim_id=10, status=SimulationStatus.COMPLETED)
        _patch_ownership_chain(
            monkeypatch, algo_comp_service, simulation=sim, owner_user_id=1
        )

        fake_problem_inputs = MagicMock()
        monkeypatch.setattr(
            CounterfactualService,
            "_reconstruct_problem_inputs",
            lambda _self, _sim: fake_problem_inputs,
        )
        compare_mock = AsyncMock(return_value=_sample_comparison_payload(10))
        monkeypatch.setattr(
            AlgorithmComparisonService,
            "compare_algorithms",
            compare_mock,
        )

        fake_redis = SimpleNamespace(set=AsyncMock(), get=AsyncMock())
        monkeypatch.setattr(
            algo_comp_service, "get_redis", AsyncMock(return_value=fake_redis)
        )

        request = SimulationComparisonRequest(
            algorithms=["rule_based", "milp"], timeout_seconds=30.0
        )
        response = await algo_comp_service.run_simulation_comparison(
            MagicMock(), simulation_id=10, user_id=1, request=request
        )

        assert response.simulation_id == 10
        assert len(response.algorithms) == 2
        assert response.problem_summary.horizon_hours == 24
        compare_mock.assert_awaited_once_with(
            problem_inputs=fake_problem_inputs,
            algorithm_names=["rule_based", "milp"],
            timeout_seconds=30.0,
        )
        fake_redis.set.assert_awaited_once()
        call_args = fake_redis.set.await_args
        assert call_args is not None
        assert call_args.args[0] == "algo-comparison:10"
        assert call_args.kwargs["ex"] == 3600

    @pytest.mark.asyncio
    async def test_run_comparison_rejects_non_completed_simulation(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        sim = _make_simulation(sim_id=10, status=SimulationStatus.PENDING)
        _patch_ownership_chain(
            monkeypatch, algo_comp_service, simulation=sim, owner_user_id=1
        )

        request = SimulationComparisonRequest(algorithms=["rule_based", "milp"])
        with pytest.raises(
            algo_comp_service.SimulationNotCompletedError,
            match="Simulation 10 is not completed",
        ):
            await algo_comp_service.run_simulation_comparison(
                MagicMock(), simulation_id=10, user_id=1, request=request
            )

    @pytest.mark.asyncio
    async def test_run_comparison_maps_unknown_algorithm_value_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        sim = _make_simulation(sim_id=10, status=SimulationStatus.COMPLETED)
        _patch_ownership_chain(
            monkeypatch, algo_comp_service, simulation=sim, owner_user_id=1
        )
        monkeypatch.setattr(
            CounterfactualService,
            "_reconstruct_problem_inputs",
            lambda _self, _sim: MagicMock(),
        )
        monkeypatch.setattr(
            AlgorithmComparisonService,
            "compare_algorithms",
            AsyncMock(side_effect=ValueError("Unknown algorithms: {'bogus'}")),
        )

        request = SimulationComparisonRequest(algorithms=["rule_based", "bogus"])
        with pytest.raises(
            algo_comp_service.InvalidAlgorithmSelectionError,
            match="Unknown algorithms",
        ):
            await algo_comp_service.run_simulation_comparison(
                MagicMock(), simulation_id=10, user_id=1, request=request
            )

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "exc",
        [RuntimeError("solver crash"), TimeoutError("timed out"), KeyError("bad key")],
        ids=["runtime-error", "timeout-error", "key-error"],
    )
    async def test_run_comparison_maps_execution_errors(
        self, monkeypatch: pytest.MonkeyPatch, exc: Exception
    ) -> None:
        sim = _make_simulation(sim_id=10, status=SimulationStatus.COMPLETED)
        _patch_ownership_chain(
            monkeypatch, algo_comp_service, simulation=sim, owner_user_id=1
        )
        monkeypatch.setattr(
            CounterfactualService,
            "_reconstruct_problem_inputs",
            lambda _self, _sim: MagicMock(),
        )
        monkeypatch.setattr(
            AlgorithmComparisonService,
            "compare_algorithms",
            AsyncMock(side_effect=exc),
        )

        request = SimulationComparisonRequest(algorithms=["rule_based", "milp"])
        with pytest.raises(
            algo_comp_service.ComparisonExecutionError,
            match="Failed to run algorithm comparison",
        ):
            await algo_comp_service.run_simulation_comparison(
                MagicMock(), simulation_id=10, user_id=1, request=request
            )

    @pytest.mark.asyncio
    async def test_run_comparison_maps_response_validation_error_to_500_domain_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        sim = _make_simulation(sim_id=10, status=SimulationStatus.COMPLETED)
        _patch_ownership_chain(
            monkeypatch, algo_comp_service, simulation=sim, owner_user_id=1
        )
        monkeypatch.setattr(
            CounterfactualService,
            "_reconstruct_problem_inputs",
            lambda _self, _sim: MagicMock(),
        )
        monkeypatch.setattr(
            AlgorithmComparisonService,
            "compare_algorithms",
            AsyncMock(return_value={"algorithms": "invalid", "problem_summary": {}}),
        )

        request = SimulationComparisonRequest(algorithms=["rule_based", "milp"])
        with pytest.raises(
            algo_comp_service.ComparisonExecutionError,
            match="Failed to run algorithm comparison",
        ):
            await algo_comp_service.run_simulation_comparison(
                MagicMock(), simulation_id=10, user_id=1, request=request
            )

    @pytest.mark.asyncio
    async def test_run_comparison_survives_redis_write_failure(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        sim = _make_simulation(sim_id=10, status=SimulationStatus.COMPLETED)
        _patch_ownership_chain(
            monkeypatch, algo_comp_service, simulation=sim, owner_user_id=1
        )
        monkeypatch.setattr(
            CounterfactualService,
            "_reconstruct_problem_inputs",
            lambda _self, _sim: MagicMock(),
        )
        monkeypatch.setattr(
            AlgorithmComparisonService,
            "compare_algorithms",
            AsyncMock(return_value=_sample_comparison_payload(10)),
        )
        fake_redis = SimpleNamespace(
            set=AsyncMock(side_effect=RedisConnectionError("redis down"))
        )
        monkeypatch.setattr(
            algo_comp_service, "get_redis", AsyncMock(return_value=fake_redis)
        )

        request = SimulationComparisonRequest(algorithms=["rule_based", "milp"])
        response = await algo_comp_service.run_simulation_comparison(
            MagicMock(), simulation_id=10, user_id=1, request=request
        )

        assert response.simulation_id == 10
        assert len(response.algorithms) == 2

    @pytest.mark.asyncio
    async def test_get_cached_comparison_hit(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        sim = _make_simulation(sim_id=10)
        _patch_ownership_chain(
            monkeypatch, algo_comp_service, simulation=sim, owner_user_id=1
        )
        expected = SimulationComparisonResponse(
            simulation_id=10, **_sample_comparison_payload(10)
        )
        fake_redis = SimpleNamespace(
            get=AsyncMock(return_value=expected.model_dump_json())
        )
        monkeypatch.setattr(
            algo_comp_service, "get_redis", AsyncMock(return_value=fake_redis)
        )

        result = await algo_comp_service.get_cached_simulation_comparison(
            MagicMock(), simulation_id=10, user_id=1
        )

        assert result == expected
        fake_redis.get.assert_awaited_once_with("algo-comparison:10")

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "redis_behavior",
        [
            {"return_value": None},
            {"side_effect": RedisConnectionError("redis unavailable")},
            {"side_effect": OSError("socket closed")},
            {"return_value": "{not-valid-json"},
        ],
        ids=["cache-miss", "redis-error", "os-error", "corrupted-json"],
    )
    async def test_get_cached_comparison_miss_and_degradation(
        self,
        monkeypatch: pytest.MonkeyPatch,
        redis_behavior: dict[str, Any],
    ) -> None:
        sim = _make_simulation(sim_id=10)
        _patch_ownership_chain(
            monkeypatch, algo_comp_service, simulation=sim, owner_user_id=1
        )
        fake_redis = SimpleNamespace(get=AsyncMock(**redis_behavior))
        monkeypatch.setattr(
            algo_comp_service, "get_redis", AsyncMock(return_value=fake_redis)
        )

        with pytest.raises(
            algo_comp_service.CachedComparisonNotFoundError,
            match="No cached comparison results for this simulation",
        ):
            await algo_comp_service.get_cached_simulation_comparison(
                MagicMock(), simulation_id=10, user_id=1
            )

    @pytest.mark.asyncio
    async def test_get_cached_comparison_checks_ownership_before_redis(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        sim = _make_simulation(sim_id=10)
        _patch_ownership_chain(
            monkeypatch, algo_comp_service, simulation=sim, owner_user_id=99
        )
        get_redis_mock = AsyncMock()
        monkeypatch.setattr(algo_comp_service, "get_redis", get_redis_mock)

        with pytest.raises(algo_comp_service.SimulationNotFoundError):
            await algo_comp_service.get_cached_simulation_comparison(
                MagicMock(), simulation_id=10, user_id=1
            )

        get_redis_mock.assert_not_awaited()


# ---------------------------------------------------------------------------
# 3. Rule Extraction Service Unit Tests
# ---------------------------------------------------------------------------


class TestRuleExtractionService:
    """Unit tests for rule_extraction_service."""

    def test_extract_rules_from_dispatch_empty_or_idle(self) -> None:
        assert rule_extraction_service.extract_rules_from_dispatch([]) == []
        assert (
            rule_extraction_service.extract_rules_from_dispatch(
                _dispatch_rows([0.0, 0.005, -0.005])
            )
            == []
        )

    def test_extract_rules_from_dispatch_derives_and_sorts_rules(self) -> None:
        # battery_soc is stored in kWh: with a 10 kWh battery these are
        # 0.20, 0.25, 0.85, 0.50 and 0.60 of capacity.
        dispatch = _dispatch_rows(
            [3.0, 2.5, -3.0, -2.0, 0.0],
            soc_kwh=[2.0, 2.5, 8.5, 5.0, 6.0],
            pv_kw=[2.0, 0.5, 0.0, 0.0, 0.0],
        )
        forecast_data = {
            "tariffs": {"import_prices": [0.10, 0.12, 0.40, 0.30, 0.20]},
            "assets": [{"asset_type": "BATTERY", "capacity_kwh": 10.0}],
        }

        rules = rule_extraction_service.extract_rules_from_dispatch(
            dispatch, forecast_data
        )

        assert len(rules) == 5
        confidences = [r.confidence for r in rules]
        assert confidences == sorted(confidences, reverse=True)
        by_condition = {r.condition: r for r in rules}
        assert by_condition["price > 0.25"].action == "discharge"
        assert by_condition["price > 0.25"].confidence == 1.0
        assert by_condition["price > 0.25"].samples == 2
        assert by_condition["price < 0.15"].action == "charge"
        assert by_condition["soc < 0.3"].confidence == 1.0
        assert by_condition["soc > 0.8"].confidence == 0.5
        assert by_condition["pv_generation > 1.0"].confidence == 0.5

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("overrides", "expected_exc", "expected_msg"),
        [
            (
                {"simulation": None},
                rule_extraction_service.RuleExtractionNotFoundError,
                "Simulation 10 not found",
            ),
            (
                {"strategy": None},
                rule_extraction_service.RuleExtractionNotFoundError,
                "Strategy not found",
            ),
            (
                {"scenario": None},
                rule_extraction_service.RuleExtractionNotFoundError,
                "Scenario not found",
            ),
            (
                {"environment": None},
                rule_extraction_service.RuleExtractionForbiddenError,
                "Forbidden",
            ),
            (
                {"owner_user_id": 999},
                rule_extraction_service.RuleExtractionForbiddenError,
                "Forbidden",
            ),
        ],
        ids=[
            "missing-sim",
            "missing-strategy",
            "missing-scenario",
            "missing-env",
            "other-user",
        ],
    )
    async def test_get_owned_simulation_for_rules_ownership_errors(
        self,
        monkeypatch: pytest.MonkeyPatch,
        overrides: dict[str, Any],
        expected_exc: type[Exception],
        expected_msg: str,
    ) -> None:
        sim = _make_simulation(sim_id=10)
        chain_kwargs: dict[str, Any] = {"simulation": sim}
        chain_kwargs.update(overrides)
        _patch_ownership_chain(monkeypatch, rule_extraction_service, **chain_kwargs)

        with pytest.raises(expected_exc, match=f"^{expected_msg}$"):
            await rule_extraction_service.get_owned_simulation_for_rules(
                MagicMock(), simulation_id=10, user_id=1
            )

    @pytest.mark.asyncio
    async def test_extract_and_store_persists_copy_of_kpis(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        original_kpis = {"total_cost": 125.5}
        sim = _make_simulation(
            sim_id=10,
            status=SimulationStatus.COMPLETED,
            algorithm_used="sac",
            dispatch=_dispatch_rows([3.0, 3.0, -3.0, -3.0]),
            forecast_data={"tariffs": {"import_prices": [0.05, 0.10, 0.35, 0.40]}},
            kpis=original_kpis,
        )
        _patch_ownership_chain(
            monkeypatch, rule_extraction_service, simulation=sim, owner_user_id=1
        )
        db = SimpleNamespace(commit=AsyncMock(), refresh=AsyncMock())

        response = await rule_extraction_service.extract_and_store_simulation_rules(
            db,  # type: ignore[arg-type]
            simulation_id=10,
            user_id=1,
        )

        assert response.simulation_id == 10
        assert response.algorithm == "sac"
        assert response.extraction_method == "dispatch_analysis"
        assert response.total_rules == 2
        assert sim.kpis is not original_kpis
        assert sim.kpis["total_cost"] == 125.5
        assert sim.kpis["rule_extraction_method"] == "dispatch_analysis"
        assert len(sim.kpis["extracted_rules"]) == 2
        db.commit.assert_awaited_once()
        db.refresh.assert_awaited_once_with(sim)

    @pytest.mark.asyncio
    async def test_extract_and_store_rejects_incomplete_simulation(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        sim = _make_simulation(sim_id=10, status=SimulationStatus.RUNNING)
        _patch_ownership_chain(
            monkeypatch, rule_extraction_service, simulation=sim, owner_user_id=1
        )
        db = SimpleNamespace(commit=AsyncMock(), refresh=AsyncMock())

        with pytest.raises(
            rule_extraction_service.SimulationNotCompletedForRulesError,
            match="Simulation must be COMPLETED before extracting rules",
        ):
            await rule_extraction_service.extract_and_store_simulation_rules(
                db,  # type: ignore[arg-type]
                simulation_id=10,
                user_id=1,
            )

        db.commit.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_get_stored_simulation_rules_reads_and_sanitizes(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        sim = _make_simulation(
            sim_id=10,
            algorithm_used=None,
            kpis={
                "extracted_rules": [
                    {
                        "condition": "price > 0.25",
                        "action": "discharge",
                        "confidence": 0.9,
                        "samples": 4,
                    },
                    "ignore-non-dict",
                ],
                "fidelity_score": 0.92,
                "rule_extraction_method": "model_distillation",
            },
        )
        _patch_ownership_chain(
            monkeypatch, rule_extraction_service, simulation=sim, owner_user_id=1
        )

        response = await rule_extraction_service.get_stored_simulation_rules(
            MagicMock(), simulation_id=10, user_id=1
        )

        assert response.simulation_id == 10
        assert response.algorithm == "unknown"
        assert response.total_rules == 1
        assert response.rules[0].condition == "price > 0.25"
        assert response.fidelity_score == 0.92
        assert response.extraction_method == "model_distillation"

    @pytest.mark.asyncio
    async def test_get_stored_simulation_rules_empty_kpis(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        sim = _make_simulation(sim_id=10, algorithm_used="ppo", kpis=None)
        _patch_ownership_chain(
            monkeypatch, rule_extraction_service, simulation=sim, owner_user_id=1
        )

        response = await rule_extraction_service.get_stored_simulation_rules(
            MagicMock(), simulation_id=10, user_id=1
        )

        assert response.simulation_id == 10
        assert response.algorithm == "ppo"
        assert response.rules == []
        assert response.total_rules == 0
        assert response.fidelity_score is None
        assert response.extraction_method == "dispatch_analysis"


# ---------------------------------------------------------------------------
# 4. FastAPI Route Contract Parity Tests
# ---------------------------------------------------------------------------


def _build_test_app(
    *, user_id: int = 1, fake_db: Any | None = None
) -> tuple[FastAPI, Any]:
    app = FastAPI()
    app.include_router(algo_comp_endpoint.router, prefix="/api/v1")
    app.include_router(rule_extraction_endpoint.router, prefix="/api/v1")

    db_session = fake_db or SimpleNamespace(commit=AsyncMock(), refresh=AsyncMock())

    async def _override_get_db() -> Any:
        yield db_session

    async def _override_get_current_user() -> Any:
        return SimpleNamespace(id=user_id, email="owner@example.com")

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_current_user] = _override_get_current_user
    return app, db_session


class TestEndpointRouteContracts:
    """Verify exact HTTP routes, status codes, and response shapes via FastAPI."""

    @pytest.mark.asyncio
    async def test_compare_routes_http_contracts(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        app, _ = _build_test_app(user_id=1)
        sim = _make_simulation(sim_id=10, status=SimulationStatus.COMPLETED)
        _patch_ownership_chain(
            monkeypatch, algo_comp_service, simulation=sim, owner_user_id=1
        )
        monkeypatch.setattr(
            CounterfactualService,
            "_reconstruct_problem_inputs",
            lambda _self, _sim: MagicMock(),
        )
        monkeypatch.setattr(
            AlgorithmComparisonService,
            "compare_algorithms",
            AsyncMock(return_value=_sample_comparison_payload(10)),
        )

        cache_store: dict[str, str] = {}

        async def _fake_set(key: str, val: str, ex: int | None = None) -> None:
            cache_store[key] = val

        async def _fake_get(key: str) -> str | None:
            return cache_store.get(key)

        fake_redis = SimpleNamespace(set=_fake_set, get=_fake_get)
        monkeypatch.setattr(
            algo_comp_service, "get_redis", AsyncMock(return_value=fake_redis)
        )

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            # GET before POST -> 404
            miss = await client.get("/api/v1/simulations/10/compare")
            assert miss.status_code == 404
            assert "no cached comparison" in miss.json()["detail"].lower()

            # POST -> 201
            created = await client.post(
                "/api/v1/simulations/10/compare",
                json={"algorithms": ["rule_based", "milp"], "timeout_seconds": 60.0},
            )
            assert created.status_code == 201
            assert created.json()["simulation_id"] == 10
            assert len(created.json()["algorithms"]) == 2

            # GET after POST -> 200
            hit = await client.get("/api/v1/simulations/10/compare")
            assert hit.status_code == 200
            assert hit.json() == created.json()

            # Runtime error -> 500
            monkeypatch.setattr(
                AlgorithmComparisonService,
                "compare_algorithms",
                AsyncMock(side_effect=RuntimeError("boom")),
            )
            err500 = await client.post(
                "/api/v1/simulations/10/compare",
                json={"algorithms": ["rule_based", "milp"]},
            )
            assert err500.status_code == 500
            assert err500.json()["detail"] == "Failed to run algorithm comparison"

            # Invalid algorithm -> 400
            monkeypatch.setattr(
                AlgorithmComparisonService,
                "compare_algorithms",
                AsyncMock(side_effect=ValueError("Unknown algorithms: {'bad'}")),
            )
            err400 = await client.post(
                "/api/v1/simulations/10/compare",
                json={"algorithms": ["rule_based", "bad"]},
            )
            assert err400.status_code == 400
            assert "unknown algorithms" in err400.json()["detail"].lower()

            # Other user -> 404 on both POST and GET
            _patch_ownership_chain(
                monkeypatch, algo_comp_service, simulation=sim, owner_user_id=999
            )
            other_post = await client.post(
                "/api/v1/simulations/10/compare",
                json={"algorithms": ["rule_based", "milp"]},
            )
            other_get = await client.get("/api/v1/simulations/10/compare")
            assert other_post.status_code == 404
            assert other_get.status_code == 404

    @pytest.mark.asyncio
    async def test_rule_extraction_routes_http_contracts(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        app, fake_db = _build_test_app(user_id=1)
        sim = _make_simulation(
            sim_id=10,
            status=SimulationStatus.COMPLETED,
            algorithm_used="sac",
            dispatch=_dispatch_rows([3.0, 3.0, -3.0, -3.0]),
            forecast_data={"tariffs": {"import_prices": [0.08, 0.09, 0.35, 0.40]}},
            kpis={"total_cost": 125.5},
        )
        _patch_ownership_chain(
            monkeypatch, rule_extraction_service, simulation=sim, owner_user_id=1
        )

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            # GET before POST -> 200 empty rules
            empty_get = await client.get("/api/v1/simulations/10/extracted-rules")
            assert empty_get.status_code == 200
            assert empty_get.json()["total_rules"] == 0
            assert empty_get.json()["rules"] == []

            # POST -> 200 extracted rules + persisted
            post_resp = await client.post("/api/v1/simulations/10/extract-rules")
            assert post_resp.status_code == 200
            post_data = post_resp.json()
            assert post_data["simulation_id"] == 10
            assert post_data["algorithm"] == "sac"
            assert post_data["total_rules"] == 2
            assert post_data["extraction_method"] == "dispatch_analysis"
            fake_db.commit.assert_awaited_once()

            # GET after POST -> 200 matching rules
            after_get = await client.get("/api/v1/simulations/10/extracted-rules")
            assert after_get.status_code == 200
            assert after_get.json()["rules"] == post_data["rules"]

            # Incomplete simulation -> 400
            sim.status = SimulationStatus.RUNNING
            incomplete_resp = await client.post("/api/v1/simulations/10/extract-rules")
            assert incomplete_resp.status_code == 400
            assert (
                incomplete_resp.json()["detail"]
                == "Simulation must be COMPLETED before extracting rules"
            )

            # Other user -> 403 on both POST and GET
            sim.status = SimulationStatus.COMPLETED
            _patch_ownership_chain(
                monkeypatch, rule_extraction_service, simulation=sim, owner_user_id=999
            )
            forbidden_post = await client.post("/api/v1/simulations/10/extract-rules")
            forbidden_get = await client.get("/api/v1/simulations/10/extracted-rules")
            assert forbidden_post.status_code == 403
            assert forbidden_post.json()["detail"] == "Forbidden"
            assert forbidden_get.status_code == 403
            assert forbidden_get.json()["detail"] == "Forbidden"

            # Missing simulation -> 404 on both POST and GET
            _patch_ownership_chain(
                monkeypatch, rule_extraction_service, simulation=None
            )
            not_found_post = await client.post(
                "/api/v1/simulations/99999/extract-rules"
            )
            not_found_get = await client.get(
                "/api/v1/simulations/99999/extracted-rules"
            )
            assert not_found_post.status_code == 404
            assert not_found_post.json()["detail"] == "Simulation 99999 not found"
            assert not_found_get.status_code == 404
            assert not_found_get.json()["detail"] == "Simulation 99999 not found"
