"""Standalone unit and AST hygiene tests for simulation_runner and environment_run_runner.

Runs cleanly with ``pytest --noconftest`` without requiring PostgreSQL or a local .env.
"""

from __future__ import annotations

import ast
import copy
import importlib
import os
import sys
import types
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import numpy as np
import pytest
from sqlalchemy.exc import OperationalError

_BACKEND_DIR = Path(__file__).resolve().parents[2]
_SIM_RUNNER_PATH = _BACKEND_DIR / "app" / "services" / "simulation_runner.py"
_ENV_RUNNER_PATH = _BACKEND_DIR / "app" / "services" / "environment_run_runner.py"


def _ensure_test_env() -> None:
    """Ensure Settings can load when running standalone via ``pytest --noconftest``."""
    os.environ.setdefault(
        "DATABASE_URL",
        "postgresql+asyncpg://digires:digires_dev@localhost:5432/digires_test",
    )
    os.environ.setdefault(
        "SECRET_KEY",
        "0" * 64,
    )


def _load_runners() -> tuple[ModuleType, ModuleType, ModuleType]:
    _ensure_test_env()
    sim_mod = importlib.import_module("app.services.simulation_runner")
    env_mod = importlib.import_module("app.services.environment_run_runner")
    enums_mod = importlib.import_module("app.models.enums")
    return sim_mod, env_mod, enums_mod


# ===========================================================================
# 1. AST & Static Hygiene Guarantees
# ===========================================================================


@pytest.mark.parametrize("path", [_SIM_RUNNER_PATH, _ENV_RUNNER_PATH])
def test_no_type_ignore_or_noqa_suppressions(path: Path) -> None:
    source = path.read_text(encoding="utf-8")
    assert "type: ignore" not in source, f"Found type: ignore in {path.name}"
    assert "noqa" not in source, f"Found noqa in {path.name}"


@pytest.mark.parametrize("path", [_SIM_RUNNER_PATH, _ENV_RUNNER_PATH])
def test_no_wildcard_sqlalchemy_imports_and_no_runtime_asserts(path: Path) -> None:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                assert alias.name != "*", (
                    f"Wildcard import from {node.module} in {path.name}"
                )
        assert not isinstance(node, ast.Assert), (
            f"Runtime assert found in production file {path.name}:{node.lineno}"
        )


@pytest.mark.parametrize("path", [_SIM_RUNNER_PATH, _ENV_RUNNER_PATH])
def test_all_top_level_functions_have_complete_type_annotations(path: Path) -> None:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        assert node.returns is not None, (
            f"{path.name}:{node.name} missing return type annotation"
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
            assert arg.annotation is not None, (
                f"{path.name}:{node.name} arg {arg.arg!r} missing type annotation"
            )


def test_simulation_runner_has_no_silent_broad_exception_catches() -> None:
    tree = ast.parse(_SIM_RUNNER_PATH.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if not isinstance(node, ast.ExceptHandler):
            continue
        is_broad_exception = node.type is None or (
            isinstance(node.type, ast.Name) and node.type.id == "Exception"
        )
        if is_broad_exception:
            has_raise = any(isinstance(stmt, ast.Raise) for stmt in node.body)
            assert has_raise, (
                f"Broad except Exception at line {node.lineno} must re-raise"
            )


# ===========================================================================
# 2. simulation_runner.py Unit & Orchestration Hardening Tests
# ===========================================================================


def test_simulation_runner_format_error_message_bounds_and_fallback() -> None:
    sim_mod, _, _ = _load_runners()

    assert sim_mod._format_error_message(ValueError("")) == "ValueError"
    assert sim_mod._format_error_message(ValueError("   ")) == "ValueError"

    long_msg = "x" * 3000
    bounded = sim_mod._format_error_message(RuntimeError(long_msg))
    assert len(bounded) == 2000
    assert bounded.endswith("...")


def test_build_asset_specs_rejects_non_finite_and_invalid_bounds() -> None:
    sim_mod, _, enums_mod = _load_runners()
    AssetType = enums_mod.AssetType

    # NaN capacity_kw previously slipped past `<= 0.0`!
    nan_asset = SimpleNamespace(
        id=1, asset_type=AssetType.BATTERY, capacity_kw=float("nan"), storage_kwh=10.0
    )
    with pytest.raises(ValueError, match="must be finite"):
        sim_mod._build_asset_specs([nan_asset], bess_factor=1.0)

    inf_asset = SimpleNamespace(
        id=2, asset_type=AssetType.BATTERY, capacity_kw=10.0, storage_kwh=float("inf")
    )
    with pytest.raises(ValueError, match="must be finite"):
        sim_mod._build_asset_specs([inf_asset], bess_factor=1.0)

    # Non-finite or negative bess_factor
    valid_asset = SimpleNamespace(
        id=3, asset_type=AssetType.BATTERY, capacity_kw=10.0, storage_kwh=20.0
    )
    with pytest.raises(ValueError, match="bess_factor"):
        sim_mod._build_asset_specs([valid_asset], bess_factor=float("nan"))
    with pytest.raises(ValueError, match="bess_factor"):
        sim_mod._build_asset_specs([valid_asset], bess_factor=-0.5)

    # soc_min > soc_max
    with pytest.raises(ValueError, match="soc_min"):
        sim_mod._build_asset_specs(
            [valid_asset],
            bess_factor=1.0,
            asset_configs={3: {"assets.soc_min": 0.8, "assets.soc_max": 0.2}},
        )

    # Zero efficiency (division-by-zero risk)
    with pytest.raises(ValueError, match="charge_efficiency"):
        sim_mod._build_asset_specs(
            [valid_asset],
            bess_factor=1.0,
            asset_configs={3: {"assets.charge_efficiency": 0.0}},
        )

    # Unsupported asset_type
    bad_type = SimpleNamespace(
        id=4, asset_type="NUCLEAR_REACTOR", capacity_kw=10.0, storage_kwh=None
    )
    with pytest.raises(ValueError, match="Unsupported asset_type"):
        sim_mod._build_asset_specs([bad_type], bess_factor=1.0)

    # Bool rejected as numeric
    bool_asset = SimpleNamespace(
        id=5, asset_type=AssetType.SOLAR_PV, capacity_kw=True, storage_kwh=None
    )
    with pytest.raises(ValueError, match="bool"):
        sim_mod._build_asset_specs([bool_asset], bess_factor=1.0)


def test_build_asset_specs_preserves_zero_override_and_does_not_alias() -> None:
    sim_mod, _, enums_mod = _load_runners()
    AssetType = enums_mod.AssetType

    asset = SimpleNamespace(
        id=7, asset_type=AssetType.BATTERY, capacity_kw=5.0, storage_kwh=10.0
    )
    zero_cap = SimpleNamespace(
        id=8, asset_type=AssetType.SOLAR_PV, capacity_kw=0.0, storage_kwh=None
    )
    original_cfg = {7: {"assets.soc_min": 0.0, "assets.soc_max": 1.0}}
    snapshot = copy.deepcopy(original_cfg)

    specs = sim_mod._build_asset_specs(
        [asset, zero_cap], bess_factor=1.5, asset_configs=original_cfg
    )
    assert len(specs) == 1
    assert specs[0].asset_id == 7
    assert specs[0].capacity_kwh == pytest.approx(15.0)
    assert specs[0].soc_min == pytest.approx(0.0)
    assert original_cfg == snapshot


def test_build_tariff_schedule_validation_and_optional_module_handling() -> None:
    sim_mod, _, _ = _load_runners()

    with pytest.raises(ValueError, match="horizon_hours"):
        sim_mod._build_tariff_schedule("NL", 0)
    with pytest.raises(ValueError, match="horizon_hours"):
        sim_mod._build_tariff_schedule("NL", True)  # type: ignore[arg-type]

    # Default flat fallback when optional module is absent
    schedule = sim_mod._build_tariff_schedule("NL", 24)
    assert len(schedule.import_prices) == 24
    assert len(schedule.export_prices) == 24
    assert all(p == pytest.approx(0.25) for p in schedule.import_prices)

    # Optional module returning non-finite prices falls back cleanly
    bad_mod = types.ModuleType("app.services.calculations.tariffs")
    bad_mod.build_tariff_schedule = lambda country, h: {  # type: ignore[attr-defined]
        "import_prices": [float("nan")] * h,
        "export_prices": [0.05] * h,
    }
    with patch.dict(sys.modules, {"app.services.calculations.tariffs": bad_mod}):
        fallback = sim_mod._build_tariff_schedule("NL", 6)
        assert fallback.import_prices == [0.25] * 6

    # Optional module returning short valid list gets padded cleanly
    short_mod = types.ModuleType("app.services.calculations.tariffs")
    short_mod.build_tariff_schedule = lambda country, h: {  # type: ignore[attr-defined]
        "import_prices": [0.30, 0.35],
        "export_prices": [0.10],
    }
    with patch.dict(sys.modules, {"app.services.calculations.tariffs": short_mod}):
        padded = sim_mod._build_tariff_schedule("NL", 4)
        assert padded.import_prices == [0.30, 0.35, 0.25, 0.25]
        assert padded.export_prices == [0.10, 0.08, 0.08, 0.08]


def test_build_district_building_inputs_pads_short_pv_and_guards_equator_lat() -> None:
    sim_mod, _, enums_mod = _load_runners()
    AssetType = enums_mod.AssetType

    bld = SimpleNamespace(
        id=10,
        name="Equator HQ",
        building_type="OFFICE",
        floor_area_m2=200.0,
        latitude=0.0,
    )
    pv_asset = SimpleNamespace(
        id=11, building_id=10, asset_type=AssetType.SOLAR_PV, capacity_kw=5.0
    )
    zero_power_bat = SimpleNamespace(
        id=12,
        building_id=10,
        asset_type=AssetType.BATTERY,
        capacity_kw=0.0,
        storage_kwh=20.0,
    )

    captured_lat: list[float] = []

    def _fake_pv(**kwargs: Any) -> dict[str, Any]:
        captured_lat.append(kwargs["latitude"])
        return {"hourly_kwh_p50": [1.0, 2.0]}

    def _fake_demand(**kwargs: Any) -> dict[str, Any]:
        return {
            "hourly_electricity_kwh": [1.0] * 10,
            "hourly_heating_kwh": [0.5] * 10,
            "hourly_cooling_kwh": [0.0] * 10,
        }

    with (
        patch.object(sim_mod, "forecast_pv", side_effect=_fake_pv),
        patch.object(sim_mod, "forecast_demand_degree_day", side_effect=_fake_demand),
    ):
        result = sim_mod._build_district_building_inputs(
            buildings=[bld],
            all_assets=[pv_asset, zero_power_bat],
            asset_config_maps={},
            bess_factor=1.0,
            pv_p50=[0.5],  # shorter than horizon
            country="NL",
            hourly_temps=[15.0] * 10,
            horizon_hours=4,
        )

    assert captured_lat == [0.0], "Equator latitude 0.0 must not be replaced by 52.0"
    assert len(result) == 1
    assert result[0]["pv"] == [1.0, 2.0, 0.0, 0.0]
    assert result[0]["demand"] == [1.5, 1.5, 1.5, 1.5]
    assert result[0]["battery"] is None

    # No PV asset on building: even_pv must be padded to horizon_hours
    with patch.object(sim_mod, "forecast_demand_degree_day", side_effect=_fake_demand):
        result_no_pv = sim_mod._build_district_building_inputs(
            buildings=[bld],
            all_assets=[],
            asset_config_maps={},
            bess_factor=1.0,
            pv_p50=[2.0],  # shorter than horizon=4
            country="NL",
            hourly_temps=[15.0] * 10,
            horizon_hours=4,
        )
    assert result_no_pv[0]["pv"] == [2.0, 0.0, 0.0, 0.0]


@pytest.mark.asyncio
async def test_run_simulation_happy_path_and_audit_failure_isolation() -> None:
    sim_mod, _, enums_mod = _load_runners()
    AlgorithmType = enums_mod.AlgorithmType
    AssetType = enums_mod.AssetType
    SimulationScope = enums_mod.SimulationScope
    SimulationStatus = enums_mod.SimulationStatus
    schemas_mod = importlib.import_module("app.services.optimization.schemas")

    sim = SimpleNamespace(
        id=42,
        status=SimulationStatus.PENDING,
        strategy_id=7,
        horizon_hours=4,
        pv_factor=1.0,
        bess_factor=1.0,
        power_contract_kw=50.0,
    )
    strategy = SimpleNamespace(
        id=7,
        scenario_id=3,
        scope=SimulationScope.BUILDING,
        building_id=101,
        lec_id=None,
        algorithm=AlgorithmType.RULE_BASED,
        parameters={},
    )
    scenario_params = {"capex_eur": 1000.0, "discount_rate": 0.05}
    scenario = SimpleNamespace(id=3, environment_id=5, parameters=scenario_params)
    project = SimpleNamespace(
        id=5, user_id=9, workspace_id=1, country="NL", latitude=52.1
    )
    building = SimpleNamespace(
        id=101, name="Lab", building_type="OFFICE", floor_area_m2=150.0
    )
    asset = SimpleNamespace(
        id=201, building_id=101, asset_type=AssetType.SOLAR_PV, capacity_kw=5.0
    )

    fake_solution = schemas_mod.Solution(
        algorithm="rule_based",
        status="optimal",
        dispatch=[
            schemas_mod.HourlyDispatch(
                hour=h,
                pv_kw=1.0,
                battery_charge_kw=0.0,
                battery_discharge_kw=0.0,
                grid_import_kw=1.0,
                grid_export_kw=0.0,
                battery_soc=0.0,
            )
            for h in range(4)
        ],
        kpis=schemas_mod.KPIs(
            total_cost_eur=1.0,
            grid_import_kwh=4.0,
            grid_export_kwh=0.0,
            self_consumption_pct=100.0,
            self_sufficiency_pct=50.0,
            peak_import_kw=1.0,
        ),
        solve_time_s=0.05,
    )
    fake_solver = MagicMock()
    fake_solver.solve.return_value = fake_solution

    db = MagicMock()
    db.add = MagicMock()
    db.flush = AsyncMock(
        side_effect=OperationalError("INSERT", {}, Exception("audit db down"))
    )
    db.rollback = AsyncMock()

    status_calls: list[tuple[Any, Any]] = []

    async def _record_status(
        _db: Any, _sim: Any, status: Any, error_message: Any = None
    ) -> Any:
        status_calls.append((status, error_message))
        return _sim

    with (
        patch.object(
            sim_mod.simulation_repo, "get_simulation", AsyncMock(return_value=sim)
        ),
        patch.object(
            sim_mod.strategy_repo, "get_strategy", AsyncMock(return_value=strategy)
        ),
        patch.object(
            sim_mod.scenario_repo, "get_scenario", AsyncMock(return_value=scenario)
        ),
        patch.object(
            sim_mod.environment_repo,
            "get_environment",
            AsyncMock(return_value=project),
        ),
        patch.object(
            sim_mod.building_repo, "get_building", AsyncMock(return_value=building)
        ),
        patch.object(
            sim_mod.asset_repo,
            "get_assets_by_buildings",
            AsyncMock(return_value=[asset]),
        ),
        patch.object(
            sim_mod.ConfigService,
            "get_calculation_config",
            AsyncMock(return_value={}),
        ),
        patch.object(
            sim_mod.ConfigService, "get_scope_map", AsyncMock(return_value={})
        ),
        patch.object(
            sim_mod.simulation_repo,
            "update_simulation_status",
            AsyncMock(side_effect=_record_status),
        ),
        patch.object(
            sim_mod.simulation_repo, "update_simulation_progress", AsyncMock()
        ),
        patch.object(sim_mod.simulation_repo, "update_simulation_results", AsyncMock()),
        patch.object(sim_mod.registry, "auto_discover", MagicMock()),
        patch.object(sim_mod.registry, "get", MagicMock(return_value=fake_solver)),
    ):
        await sim_mod.run_simulation(42, db)

    assert status_calls == [
        (SimulationStatus.RUNNING, None),
        (SimulationStatus.COMPLETED, None),
    ]
    # Audit SQLAlchemyError triggers rollback without failing COMPLETED simulation
    db.rollback.assert_awaited_once()
    assert scenario_params == {"capex_eur": 1000.0, "discount_rate": 0.05}


async def _persisted_rule_based_run(pv_factor: float) -> SimpleNamespace:
    """Run the real simulation_runner and return the simulation as stored.

    Rule-based, one building with 40 kW PV (midday surplus charges the
    battery) and a 10 kWh battery, 24 h. Only
    the repositories are stubbed; dispatch, kpis and forecast_data are what
    the runner hands to ``update_simulation_results``.
    """
    sim_mod, _, enums_mod = _load_runners()
    AlgorithmType = enums_mod.AlgorithmType
    AssetType = enums_mod.AssetType
    SimulationScope = enums_mod.SimulationScope
    SimulationStatus = enums_mod.SimulationStatus
    sim = SimpleNamespace(
        id=42,
        status=SimulationStatus.PENDING,
        strategy_id=7,
        horizon_hours=24,
        pv_factor=pv_factor,
        bess_factor=1.0,
        power_contract_kw=50.0,
    )
    strategy = SimpleNamespace(
        id=7,
        scenario_id=3,
        scope=SimulationScope.BUILDING,
        building_id=101,
        lec_id=None,
        algorithm=AlgorithmType.RULE_BASED,
        parameters={},
    )
    scenario = SimpleNamespace(id=3, environment_id=5, parameters={})
    project = SimpleNamespace(
        id=5, user_id=9, workspace_id=1, country="NL", latitude=52.1
    )
    building = SimpleNamespace(
        id=101, name="Lab", building_type="OFFICE", floor_area_m2=150.0
    )
    assets = [
        SimpleNamespace(
            id=201, building_id=101, asset_type=AssetType.SOLAR_PV, capacity_kw=40.0
        ),
        SimpleNamespace(
            id=202,
            building_id=101,
            asset_type=AssetType.BATTERY,
            capacity_kw=5.0,
            storage_kwh=10.0,
        ),
    ]
    persist = AsyncMock()

    async def _status(_db: Any, _sim: Any, status: Any, error_message: Any = None):
        assert status != SimulationStatus.FAILED, error_message
        return _sim

    with (
        patch.object(
            sim_mod.simulation_repo, "get_simulation", AsyncMock(return_value=sim)
        ),
        patch.object(
            sim_mod.strategy_repo, "get_strategy", AsyncMock(return_value=strategy)
        ),
        patch.object(
            sim_mod.scenario_repo, "get_scenario", AsyncMock(return_value=scenario)
        ),
        patch.object(
            sim_mod.environment_repo,
            "get_environment",
            AsyncMock(return_value=project),
        ),
        patch.object(
            sim_mod.building_repo, "get_building", AsyncMock(return_value=building)
        ),
        patch.object(
            sim_mod.asset_repo,
            "get_assets_by_buildings",
            AsyncMock(return_value=assets),
        ),
        patch.object(
            sim_mod.ConfigService,
            "get_calculation_config",
            AsyncMock(return_value={}),
        ),
        patch.object(
            sim_mod.ConfigService, "get_scope_map", AsyncMock(return_value={})
        ),
        patch.object(
            sim_mod.simulation_repo,
            "update_simulation_status",
            AsyncMock(side_effect=_status),
        ),
        patch.object(
            sim_mod.simulation_repo, "update_simulation_progress", AsyncMock()
        ),
        patch.object(sim_mod.simulation_repo, "update_simulation_results", persist),
    ):
        await sim_mod.run_simulation(42, MagicMock(add=MagicMock(), flush=AsyncMock()))

    stored = persist.await_args.kwargs
    return SimpleNamespace(
        id=42,
        strategy_id=7,
        status=SimulationStatus.COMPLETED,
        algorithm_used=stored["algorithm_used"],
        horizon_hours=24,
        pv_factor=pv_factor,
        power_contract_kw=50.0,
        dispatch=stored["dispatch"],
        kpis=stored["kpis"],
        forecast_data=stored["forecast_data"],
        solve_time_s=stored["solve_time_s"],
    )


@pytest.mark.asyncio
async def test_counterfactual_runs_on_what_simulation_runner_persists() -> None:
    """Counterfactuals must work on a real run's stored dispatch and forecast."""
    cf_mod = importlib.import_module("app.services.counterfactual_service")
    # pv_factor != 1 so persisting scaled PV (scaled again on read) would show.
    completed = await _persisted_rule_based_run(pv_factor=0.5)
    assert isinstance(completed.dispatch, list)  # the runner's real shape

    created = AsyncMock()
    with (
        patch.object(cf_mod, "get_simulation", AsyncMock(return_value=completed)),
        patch.object(cf_mod, "create_counterfactual", created),
    ):
        # Same battery as the run: re-solving the reconstructed problem must
        # reproduce the run, which only holds if demand, PV, tariffs and assets
        # were persisted (missing series silently fall back to zeros/defaults).
        result = await cf_mod.CounterfactualService(
            MagicMock()
        ).generate_counterfactual(42, "battery_capacity", 10.0)

    stored_cost = completed.kpis["total_cost_eur"]  # KPI suite rounds to cents
    assert stored_cost > 0.0
    assert result["base_value"] == pytest.approx(10.0)
    assert created.await_args.kwargs["original_cost"] == pytest.approx(stored_cost)
    assert created.await_args.kwargs["counterfactual_cost"] == pytest.approx(
        stored_cost, abs=0.005
    )

    service = cf_mod.CounterfactualService(MagicMock())
    # A battery with storage_kwh=0 is a valid asset and must still reconstruct.
    zero_battery = copy.deepcopy(completed)
    for spec in zero_battery.forecast_data["assets"]:
        if spec["asset_type"] == "BATTERY":
            spec["capacity_kwh"] = 0.0
    rebuilt = service._reconstruct_problem_inputs(zero_battery)
    assert any(a.capacity_kwh == 0.0 for a in rebuilt.assets)

    # Runs stored before the inputs were persisted must fail loudly rather than
    # re-solve with zero demand and default assets.
    legacy = copy.deepcopy(completed)
    legacy.forecast_data = {
        k: v
        for k, v in legacy.forecast_data.items()
        if k not in {"demand", "pv", "tariffs", "assets"}
    }
    with pytest.raises(ValueError, match="no demand series; re-run"):
        service._reconstruct_problem_inputs(legacy)


def test_result_readers_agree_on_what_simulation_runner_persists() -> None:
    """Rule extraction, explanations and SHAP read a real run's stored result.

    Each reader used to look for keys or shapes the runner never writes and
    fell back to defaults: no rules, a flat 0.20 EUR/kWh price, and a 3 kW
    demand / zero-PV SHAP problem.
    """
    import asyncio

    cf_mod = importlib.import_module("app.services.counterfactual_service")
    rules_mod = importlib.import_module("app.services.rule_extraction_service")
    expl_mod = importlib.import_module("app.services.explanation.explanation_service")
    shap_mod = importlib.import_module("app.tasks.shap_task")
    completed = asyncio.run(_persisted_rule_based_run(pv_factor=0.5))
    forecast = completed.forecast_data
    import_prices = forecast["tariffs"]["import_prices"]

    # Counterfactuals re-solve the run (identity test above), so their
    # reconstruction is the reference problem.
    reference = cf_mod.CounterfactualService(MagicMock())._reconstruct_problem_inputs(
        completed
    )
    assert sum(reference.demand_forecast) > 0.0
    assert sum(reference.pv_forecast_p50) > 0.0

    shap_inputs = shap_mod._build_problem_inputs(
        strategy_id=completed.strategy_id,
        horizon_hours=completed.horizon_hours,
        forecast_data_raw=forecast,
        pv_factor=completed.pv_factor,
    )
    assert shap_inputs.demand_forecast == pytest.approx(reference.demand_forecast)
    assert shap_inputs.pv_forecast_p50 == pytest.approx(reference.pv_forecast_p50)
    assert shap_inputs.tariffs.import_prices == pytest.approx(
        reference.tariffs.import_prices
    )
    assert shap_inputs.tariffs.export_prices == pytest.approx(
        reference.tariffs.export_prices
    )

    explainer = expl_mod.ExplanationService(MagicMock())
    for hour in range(completed.horizon_hours):
        context = explainer._build_context(completed, hour)
        assert context.price == pytest.approx(import_prices[hour])
        assert context.demand_kw == pytest.approx(reference.demand_forecast[hour])

    # The run charges from PV surplus and discharges later, so rule
    # extraction must find rules in its rows.
    rows = completed.dispatch
    assert any(r["battery_charge_kw"] > 0.01 for r in rows)
    assert any(r["battery_discharge_kw"] > 0.01 for r in rows)
    rules = rules_mod.extract_rules_from_dispatch(rows, forecast)
    assert rules
    assert {r.action for r in rules} <= {"charge", "discharge"}


@pytest.mark.asyncio
async def test_run_simulation_failure_bounds_error_message_and_rolls_back_db_error() -> (
    None
):
    sim_mod, _, enums_mod = _load_runners()
    SimulationStatus = enums_mod.SimulationStatus

    sim = SimpleNamespace(
        id=99,
        status=SimulationStatus.PENDING,
        strategy_id=1,
        horizon_hours=24,
        pv_factor=1.0,
        bess_factor=1.0,
        power_contract_kw=10.0,
    )
    strategy = SimpleNamespace(id=1, scenario_id=2)
    db = MagicMock()
    db.rollback = AsyncMock()

    recorded: list[tuple[Any, str | None]] = []

    async def _record_status(
        _db: Any, _sim: Any, status: Any, error_message: str | None = None
    ) -> Any:
        recorded.append((status, error_message))
        return _sim

    huge_db_err = OperationalError("SELECT", {}, Exception("E" * 2500))

    with (
        patch.object(
            sim_mod.simulation_repo, "get_simulation", AsyncMock(return_value=sim)
        ),
        patch.object(
            sim_mod.strategy_repo, "get_strategy", AsyncMock(return_value=strategy)
        ),
        patch.object(
            sim_mod.scenario_repo,
            "get_scenario",
            AsyncMock(side_effect=huge_db_err),
        ),
        patch.object(
            sim_mod.simulation_repo,
            "update_simulation_status",
            AsyncMock(side_effect=_record_status),
        ),
        patch.object(
            sim_mod.simulation_repo, "update_simulation_progress", AsyncMock()
        ),
    ):
        with pytest.raises(OperationalError):
            await sim_mod.run_simulation(99, db)

    db.rollback.assert_awaited_once()
    assert len(recorded) == 2
    assert recorded[0] == (SimulationStatus.RUNNING, None)
    assert recorded[1][0] == SimulationStatus.FAILED
    assert recorded[1][1] is not None
    assert len(recorded[1][1]) == 2000
    assert recorded[1][1].endswith("...")


@pytest.mark.asyncio
async def test_run_simulation_rejects_nan_pv_factor_and_records_failed() -> None:
    sim_mod, _, enums_mod = _load_runners()
    SimulationStatus = enums_mod.SimulationStatus

    sim = SimpleNamespace(
        id=100,
        status=SimulationStatus.PENDING,
        strategy_id=1,
        horizon_hours=24,
        pv_factor=float("nan"),
        bess_factor=1.0,
        power_contract_kw=10.0,
    )
    strategy = SimpleNamespace(id=1, scenario_id=2)
    db = MagicMock()

    recorded: list[tuple[Any, str | None]] = []

    async def _record_status(
        _db: Any, _sim: Any, status: Any, error_message: str | None = None
    ) -> Any:
        recorded.append((status, error_message))
        return _sim

    with (
        patch.object(
            sim_mod.simulation_repo, "get_simulation", AsyncMock(return_value=sim)
        ),
        patch.object(
            sim_mod.strategy_repo, "get_strategy", AsyncMock(return_value=strategy)
        ),
        patch.object(
            sim_mod.simulation_repo,
            "update_simulation_status",
            AsyncMock(side_effect=_record_status),
        ),
        patch.object(
            sim_mod.simulation_repo, "update_simulation_progress", AsyncMock()
        ),
    ):
        with pytest.raises(ValueError, match="pv_factor"):
            await sim_mod.run_simulation(100, db)

    assert recorded[-1][0] == SimulationStatus.FAILED
    assert "pv_factor" in (recorded[-1][1] or "")


# ===========================================================================
# 3. environment_run_runner.py Unit & Orchestration Hardening Tests
# ===========================================================================


def test_env_runner_scope_and_id_coercion_rejects_booleans_and_non_positive() -> None:
    _, env_mod, _ = _load_runners()

    assert env_mod._coerce_int_id(True) is None
    assert env_mod._coerce_int_id(False) is None
    assert env_mod._coerce_int_id(1.5) is None
    assert env_mod._coerce_int_id("  ") is None
    assert env_mod._coerce_int_id("42") == 42
    assert env_mod._coerce_int_id(42) == 42

    with pytest.raises(ValueError, match="Run scope"):
        env_mod._run_scope({"scope": {"kind": "building", "id": True}})
    with pytest.raises(ValueError, match="Run scope"):
        env_mod._run_scope({"scope": {"kind": "building", "id": 0}})
    with pytest.raises(ValueError, match="Run scope"):
        env_mod._run_scope({"scope": {"kind": "building", "id": -5}})

    # Previously int(True) == 1 would silently match target_id=1!
    with pytest.raises(ValueError, match="targets building True"):
        env_mod._check_row_scope(
            {"scopeKind": "building", "scopeId": True},
            "building",
            1,
            "row-1",
            require=True,
        )

    with pytest.raises(ValueError, match="does not match lec_id"):
        env_mod._validate_community_scope(
            ("community", 1),
            {"lec_id": True},
            {},
            [],
        )


def test_read_hourly_csv_sanitizes_inf_nan_empty_and_preserves_numeric_and_timestamps(
    tmp_path: Path,
) -> None:
    _, env_mod, _ = _load_runners()

    # Single-column clean numeric CSV must NOT be misinterpreted as epoch timestamps
    clean_path = tmp_path / "clean.csv"
    clean_path.write_text("kw\n1.0\n2.0\n3.0\n4.0\n", encoding="utf-8")
    clean_loaded = env_mod._read_hourly_csv(clean_path.read_bytes())
    assert clean_loaded.shape == (8760,)
    assert list(clean_loaded[:5]) == [1.0, 2.0, 3.0, 4.0, 0.0]

    # CSV with inf, -inf, NaN, and short length
    csv_path = tmp_path / "dirty.csv"
    csv_path.write_text("value\n1.5\ninf\n-inf\nnan\n2.5\n", encoding="utf-8")
    loaded = env_mod._read_hourly_csv(csv_path.read_bytes())
    assert loaded.shape == (8760,)
    assert np.all(np.isfinite(loaded))
    assert list(loaded[:6]) == [1.5, 0.0, 0.0, 0.0, 2.5, 0.0]

    # Timestamped sub-hourly CSV resamples to hourly means
    ts_path = tmp_path / "subhourly.csv"
    ts_path.write_text(
        "timestamp,kw\n"
        "2025-01-01 00:00:00,2.0\n"
        "2025-01-01 00:30:00,4.0\n"
        "2025-01-01 01:00:00,6.0\n"
        "2025-01-01 01:30:00,8.0\n",
        encoding="utf-8",
    )
    ts_loaded = env_mod._read_hourly_csv(ts_path.read_bytes())
    assert ts_loaded.shape == (8760,)
    assert list(ts_loaded[:3]) == [3.0, 7.0, 0.0]

    # Empty CSV
    empty_path = tmp_path / "empty.csv"
    empty_path.write_text("value\n", encoding="utf-8")
    empty_loaded = env_mod._read_hourly_csv(empty_path.read_bytes())
    assert empty_loaded.shape == (8760,)
    assert float(np.sum(empty_loaded)) == 0.0


def test_normalise_fraction_and_price_series_guards() -> None:
    _, env_mod, _ = _load_runners()

    assert env_mod._normalise_fraction(90.0) == pytest.approx(0.9)
    assert env_mod._normalise_fraction(0.5) == pytest.approx(0.5)
    assert env_mod._normalise_fraction(0.0) == pytest.approx(0.0)
    assert env_mod._normalise_fraction(100.0) == pytest.approx(1.0)

    for bad in (float("nan"), float("inf"), -1.0, 101.0, True):
        with pytest.raises(ValueError):
            env_mod._normalise_fraction(bad)

    # No price file, or an empty one, gives the flat default without NaN or RuntimeWarning
    for missing in (None, np.array([], dtype=float)):
        flat_prices = env_mod._import_price_series(missing, 24)
        assert flat_prices.shape == (24,)
        assert np.allclose(flat_prices, env_mod.DEFAULT_IMPORT_PRICE_EUR_KWH)

    # Non-finite price series raises ValueError
    with pytest.raises(ValueError, match="non-finite"):
        env_mod._import_price_series(np.array([100.0, float("nan")]), 2)

    # EUR/MWh (>10) converted cleanly to EUR/kWh
    mwh_prices = env_mod._import_price_series(np.array([200.0, 300.0]), 2)
    assert np.allclose(mwh_prices, [0.2, 0.3])

    # Invalid horizon rejected
    with pytest.raises(ValueError, match="horizon"):
        env_mod._import_price_series(None, 0)


def test_build_engine_battery_guards_division_by_zero_and_invalid_soc() -> None:
    _, env_mod, _ = _load_runners()
    troef_schemas = importlib.import_module("app.services.troef.schemas")

    def _make_runtime(**overrides: Any) -> Any:
        base: dict[str, Any] = {
            "environment_id": 1,
            "simulation_row_id": "row-1",
            "sim_year": 2025,
            "pv_factor": 1.0,
            "bat_factor": 1.0,
            "bat_cycle": 1,
            "soc_max": 90.0,
            "soc_min": 10.0,
            "soc_last": 50.0,
            "sim_power_use": 100.0,
            "sim_power_contract": 10.0,
            "bat_cap": 10.0,
            "bat_lim_rate": 5.0,
            "bat_ch_eff": 0.95,
            "bat_disch_eff": 0.95,
            "hidden_fields": {},
        }
        base.update(overrides)
        return troef_schemas.TroefBuildingRuntimeInput(**base)

    # Zero battery capacity -> None
    assert env_mod._build_engine_battery(_make_runtime(bat_factor=0.0)) is None

    # Zero efficiency on active battery -> ValueError
    with pytest.raises(ValueError, match="bat_ch_eff"):
        env_mod._build_engine_battery(_make_runtime(bat_ch_eff=0.0))
    with pytest.raises(ValueError, match="bat_disch_eff"):
        env_mod._build_engine_battery(_make_runtime(bat_disch_eff=0.0))

    # soc_min > soc_max -> ValueError
    with pytest.raises(ValueError, match="soc_min"):
        env_mod._build_engine_battery(_make_runtime(soc_min=95.0, soc_max=10.0))

    # Non-finite bat_cap -> ValueError
    with pytest.raises(ValueError, match="bat_cap"):
        env_mod._build_engine_battery(_make_runtime(bat_cap=float("nan")))


@pytest.mark.asyncio
async def test_load_scoped_profiles_rejects_non_finite_and_copies() -> None:
    _, env_mod, enums_mod = _load_runners()
    ProfileKind = enums_mod.ProfileKind

    # Non-finite demand profile rejected
    bad_series = SimpleNamespace(values=[1.0] * 8759 + [float("nan")])
    with patch.object(
        env_mod.timeseries_repo,
        "get_building_timeseries",
        AsyncMock(return_value=bad_series),
    ):
        with pytest.raises(ValueError, match="non-finite"):
            await env_mod._load_scoped_profiles(MagicMock(), building_id=1, year=2025)

    # Valid profiles return independent copies
    demand_src = [3.0] * 8760
    pv_src = [1.0] * 8760

    async def _get_ts(_db: Any, *, building_id: int, kind: Any, year: int) -> Any:
        return SimpleNamespace(
            values=demand_src if kind == ProfileKind.DEMAND else pv_src
        )

    with patch.object(
        env_mod.timeseries_repo,
        "get_building_timeseries",
        AsyncMock(side_effect=_get_ts),
    ):
        d_arr, p_arr = await env_mod._load_scoped_profiles(
            MagicMock(), building_id=1, year=2025
        )
    d_arr[0] = 999.0
    assert demand_src[0] == 3.0
    assert p_arr.shape == (8760,)


def test_solve_single_row_guards_invalid_profiles_and_bad_kpi_type() -> None:
    _, env_mod, _ = _load_runners()

    row = {
        "id": "row-1",
        "year": "2025",
        "pvFactor": "1.0",
        "batteryCapacity": "1.0",
        "batteryScale": "10.0",
        "batteryCycle": "1",
        "batteryUse": "100",
        "batteryRate": "5.0",
        "socMin": "10.0",
        "socMax": "90.0",
        "socLast": "50.0",
        "powerContract": "25.0",
        "chargeEff": "95.0",
        "dischargeEff": "95.0",
    }
    metadata: dict[str, Any] = {"simulation_rows": [row]}

    # Short / empty profile rejected cleanly
    with pytest.raises(ValueError, match="8760 hourly values"):
        env_mod._solve_single_row(
            1,
            "row-1",
            row,
            metadata,
            (np.ones(24), np.ones(24)),
        )

    # Non-finite profile rejected
    bad_demand = np.ones(8760)
    bad_demand[10] = float("inf")
    with pytest.raises(ValueError, match="non-finite"):
        env_mod._solve_single_row(
            1,
            "row-1",
            row,
            metadata,
            (bad_demand, np.ones(8760)),
        )

    # Zero battery efficiency raises ValueError (no ZeroDivisionError); the
    # TROEF building-input mapper owns the efficiency range check.
    bad_eff_row = {**row, "dischargeEff": "0.0"}
    with pytest.raises(ValueError, match=r"dischargeEff' must be in \(0, 100\]"):
        env_mod._solve_single_row(
            1,
            "row-1",
            bad_eff_row,
            metadata,
            (np.ones(8760), np.ones(8760)),
        )

    # The runner still refuses zero efficiency from a mapper that let it through.
    real_map = env_mod.map_metadata_to_runtime_input
    with patch.object(
        env_mod,
        "map_metadata_to_runtime_input",
        lambda **kw: real_map(**kw).model_copy(update={"bat_disch_eff": 0.0}),
    ):
        with pytest.raises(ValueError, match="efficiencies must be > 0"):
            env_mod._solve_single_row(
                1,
                "row-1",
                row,
                metadata,
                (np.ones(8760), np.ones(8760)),
            )

    # Non-KpiResult raises TypeError (not AssertionError)
    with patch.object(env_mod, "compute_kpis", return_value={"not": "KpiResult"}):
        with pytest.raises(TypeError, match="KpiResult"):
            env_mod._solve_single_row(
                1,
                "row-1",
                row,
                metadata,
                (np.ones(8760), np.ones(8760)),
            )


def test_solve_single_row_applies_pv_factor_once() -> None:
    _, env_mod, _ = _load_runners()

    demand = np.tile(np.linspace(2.0, 6.0, 24), 365)
    pv = np.tile(np.concatenate([np.zeros(8), np.full(8, 4.0), np.zeros(8)]), 365)

    def _solve(pv_factor: str, pv_profile: np.ndarray) -> dict[str, Any]:
        row = {
            "id": "row-1",
            "year": "2025",
            "pvFactor": pv_factor,
            "batteryCapacity": "1.0",
            "batteryScale": "10.0",
            "batteryCycle": "2",
            "batteryUse": "100",
            "batteryRate": "3.0",
            "socMin": "10.0",
            "socMax": "90.0",
            "socLast": "50.0",
            "powerContract": "25.0",
            "chargeEff": "95.0",
            "dischargeEff": "95.0",
        }
        return env_mod._solve_single_row(
            1,
            "row-1",
            row,
            {"simulation_rows": [row]},
            (demand, pv_profile),
        )

    scaled = _solve("2.0", pv)
    doubled = _solve("1.0", pv * 2.0)
    series = {name: np.asarray(values) for name, values in scaled["series"].items()}
    for name, values in doubled["series"].items():
        np.testing.assert_array_equal(series[name], values, err_msg=name)
    assert scaled["kpis"] == doubled["kpis"]
    # Tells a run that carries the battery's charge over midnight from an older one.
    assert scaled["soc_start"] == 0.5
    assert series["battery_charge"].max() > 0.0
    assert series["grid_export"].max() > 0.0
    # Six stored series, each rounded to 2 decimals.
    np.testing.assert_allclose(
        series["pv"] + series["grid_import"] + series["battery_discharge"],
        series["demand"] + series["battery_charge"] + series["grid_export"],
        atol=0.031,
    )


def test_solve_single_row_ai_guards_empty_and_non_finite_contract() -> None:
    _, env_mod, _ = _load_runners()

    row = {
        "id": "row-ai",
        "year": "2025",
        "pvFactor": "1.0",
        "batteryCapacity": "0.0",
        "batteryScale": "0.0",
        "batteryCycle": "1",
        "batteryUse": "100",
        "batteryRate": "0.0",
        "socMin": "10.0",
        "socMax": "90.0",
        "socLast": "50.0",
        "powerContract": "nan",
        "chargeEff": "95.0",
        "dischargeEff": "95.0",
    }
    # The TROEF building-input mapper owns the finite check on powerContract.
    with pytest.raises(ValueError, match="powerContract' must be finite"):
        env_mod._solve_single_row_ai(
            1,
            "row-ai",
            row,
            {"simulation_rows": [row]},
            (np.ones(24), np.ones(24)),
            None,
        )

    # The runner still refuses a non-finite contract the mapper let through.
    real_map = env_mod.map_metadata_to_runtime_input
    finite_row = {**row, "powerContract": "10.0"}
    with patch.object(
        env_mod,
        "map_metadata_to_runtime_input",
        lambda **kw: real_map(**kw).model_copy(
            update={"sim_power_contract": float("nan")}
        ),
    ):
        with pytest.raises(ValueError, match="sim_power_contract"):
            env_mod._solve_single_row_ai(
                1,
                "row-ai",
                finite_row,
                {"simulation_rows": [finite_row]},
                (np.ones(24), np.ones(24)),
                None,
            )

    valid_row = {**row, "powerContract": "10.0"}
    with pytest.raises(ValueError, match="must not be empty"):
        env_mod._solve_single_row_ai(
            1,
            "row-ai",
            valid_row,
            {"simulation_rows": [valid_row]},
            (np.array([], dtype=float), np.array([], dtype=float)),
            None,
        )


@pytest.mark.asyncio
async def test_run_environment_run_failure_bounds_error_and_handles_bad_selected_ids() -> (
    None
):
    _, env_mod, enums_mod = _load_runners()
    SimulationStatus = enums_mod.SimulationStatus

    # Bare string selected_simulation_ids must fail instead of iterating characters
    run_bad_ids = SimpleNamespace(
        id=11,
        status=SimulationStatus.PENDING,
        environment_id=1,
        algorithm="TROEF Building Model",
        selected_simulation_ids="row-1",
        input_metadata_snapshot={"simulation_rows": [{"id": "row-1"}]},
    )
    recorded: list[tuple[Any, str | None]] = []

    async def _record_status(
        _db: Any, _run: Any, *, status: Any, error_message: str | None = None
    ) -> Any:
        recorded.append((status, error_message))
        return _run

    with (
        patch.object(
            env_mod.run_repo,
            "get_environment_run",
            AsyncMock(return_value=run_bad_ids),
        ),
        patch.object(
            env_mod.run_repo,
            "update_environment_run_status",
            AsyncMock(side_effect=_record_status),
        ),
    ):
        await env_mod.run_environment_run(11, MagicMock())

    assert recorded[0] == (SimulationStatus.RUNNING, None)
    assert recorded[1][0] == SimulationStatus.FAILED
    assert "selected_simulation_ids" in (recorded[1][1] or "")

    # Oversized SQLAlchemyError triggers rollback and bounds error_message to 2000
    recorded.clear()
    db = AsyncMock()
    run_valid = SimpleNamespace(
        id=12,
        status=SimulationStatus.PENDING,
        environment_id=1,
        algorithm="TROEF Building Model",
        selected_simulation_ids=["row-1"],
        input_metadata_snapshot={
            "scope": {"kind": "building", "id": 5},
            "simulation_rows": [{"id": "row-1"}],
        },
    )
    huge_err = OperationalError("SELECT", {}, Exception("Z" * 3000))
    with (
        patch.object(
            env_mod.run_repo,
            "get_environment_run",
            AsyncMock(return_value=run_valid),
        ),
        patch.object(
            env_mod.environment_repo,
            "lock_at_one_moment",
            AsyncMock(side_effect=huge_err),
        ),
        patch.object(
            env_mod.run_repo,
            "update_environment_run_status",
            AsyncMock(side_effect=_record_status),
        ),
    ):
        await env_mod.run_environment_run(12, db)

    db.rollback.assert_awaited_once()
    assert recorded[-1][0] == SimulationStatus.FAILED
    assert recorded[-1][1] is not None
    assert len(recorded[-1][1]) == 2000
    assert recorded[-1][1].endswith("...")


@pytest.mark.asyncio
async def test_run_environment_run_fails_when_no_selected_rows_match_and_no_aliasing() -> (
    None
):
    _, env_mod, enums_mod = _load_runners()
    SimulationStatus = enums_mod.SimulationStatus

    snapshot_dict: dict[str, Any] = {
        "simulation_rows": [{"id": "row-other", "pvFactor": "1.0"}]
    }
    before = copy.deepcopy(snapshot_dict)

    run = SimpleNamespace(
        id=13,
        status=SimulationStatus.PENDING,
        environment_id=1,
        algorithm="TROEF Building Model",
        selected_simulation_ids=["row-missing"],
        input_metadata_snapshot=snapshot_dict,
    )
    recorded: list[tuple[Any, str | None]] = []

    async def _record_status(
        _db: Any, _run: Any, *, status: Any, error_message: str | None = None
    ) -> Any:
        recorded.append((status, error_message))
        return _run

    with (
        patch.object(
            env_mod.run_repo, "get_environment_run", AsyncMock(return_value=run)
        ),
        patch.object(
            env_mod.run_repo,
            "update_environment_run_status",
            AsyncMock(side_effect=_record_status),
        ),
        patch.object(
            env_mod.environment_repo,
            "lock_at_one_moment",
            AsyncMock(return_value=SimpleNamespace(id=1, metadata_=None)),
        ),
    ):
        await env_mod.run_environment_run(13, AsyncMock())

    assert recorded[-1][0] == SimulationStatus.FAILED
    assert "No selected simulation rows matched" in (recorded[-1][1] or "")
    assert snapshot_dict == before
