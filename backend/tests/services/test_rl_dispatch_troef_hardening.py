"""Hardening tests for PPO/SAC dispatch wrappers and TROEF LEC/building services.

Covers:
- Finite numeric validation (NaN, Inf, bool rejection)
- Time-series length/emptiness and non-negativity guards
- Battery SoC, power, efficiency, and division-by-zero edge cases
- Path traversal and archive suffix validation on model & CSV paths
- Narrowed MLflow exception handling and non-finite metric skipping
- TROEF schema, building input mapper, and LEC runner edge cases
- Static hygiene (no sys.path mutations, no broad except Exception, no type: ignore)
"""

from __future__ import annotations

import ast
import math
import os
import secrets
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import numpy as np
import pytest
from pydantic import ValidationError

from app.services.optimization.algorithms import ppo_dispatch, sac_dispatch
from app.services.optimization.algorithms.ppo_dispatch import (
    MLflowPPOCallback,
    solve_ppo,
    train_ppo,
)
from app.services.optimization.algorithms.sac_dispatch import (
    EnergyDispatchEnv,
    MLflowCallback,
    solve_sac,
    train_sac,
    validate_model_path,
    validate_problem_inputs,
    vecnormalize_path_for,
)
from app.services.optimization.schemas import (
    AssetSpec,
    ProblemInputs,
    TariffSchedule,
)
from app.services.troef.building_inputs import (
    map_metadata_to_runtime,
    map_metadata_to_runtime_input,
)
from app.services.troef.schemas import TroefBuildingRuntimeInput


def _load_lec_runner() -> tuple[ModuleType, type[object]]:
    """Import lec_runner and AssetType safely under pytest --noconftest."""
    os.environ.setdefault(
        "DATABASE_URL", "postgresql+asyncpg://localhost:5432/digires_test"
    )
    os.environ.setdefault("SECRET_KEY", secrets.token_hex(32))
    from app.models.enums import AssetType
    from app.services.troef import lec_runner

    return lec_runner, AssetType


_BACKEND_ROOT = Path(__file__).resolve().parents[2]
_HARDENED_MODULES = [
    _BACKEND_ROOT / "app/services/optimization/algorithms/ppo_dispatch.py",
    _BACKEND_ROOT / "app/services/optimization/algorithms/sac_dispatch.py",
    _BACKEND_ROOT / "app/services/troef/building_inputs.py",
    _BACKEND_ROOT / "app/services/troef/lec_runner.py",
    _BACKEND_ROOT / "app/services/troef/schemas.py",
]


def _make_battery(**overrides: object) -> AssetSpec:
    defaults: dict[str, object] = {
        "asset_id": 1,
        "asset_type": "BATTERY",
        "capacity_kw": 5.0,
        "capacity_kwh": 10.0,
        "soc_min": 0.1,
        "soc_max": 0.9,
        "charge_efficiency": 0.95,
        "discharge_efficiency": 0.95,
    }
    defaults.update(overrides)
    return AssetSpec.model_construct(**defaults)


def _make_inputs(
    *,
    horizon_hours: int = 24,
    pv: list[float] | None = None,
    demand: list[float] | None = None,
    import_prices: list[float] | None = None,
    export_prices: list[float] | None = None,
    assets: list[AssetSpec] | None = None,
    grid_limit_kw: float = 50.0,
) -> ProblemInputs:
    tariffs = TariffSchedule.model_construct(
        import_prices=import_prices
        if import_prices is not None
        else [0.20] * horizon_hours,
        export_prices=export_prices
        if export_prices is not None
        else [0.05] * horizon_hours,
        step_minutes=60,
    )
    return ProblemInputs.model_construct(
        environment_id=1,
        horizon_hours=horizon_hours,
        step_minutes=60,
        pv_forecast_p50=pv if pv is not None else [2.0] * horizon_hours,
        demand_forecast=demand if demand is not None else [3.0] * horizon_hours,
        assets=[_make_battery()] if assets is None else assets,
        tariffs=tariffs,
        grid_limit_kw=grid_limit_kw,
    )


def _valid_troef_runtime_kwargs(**overrides: object) -> dict[str, object]:
    data: dict[str, object] = {
        "environment_id": 1,
        "simulation_row_id": "row-1",
        "sim_year": 2024,
        "pv_factor": 1.0,
        "bat_factor": 1.0,
        "bat_cycle": 300,
        "soc_max": 0.9,
        "soc_min": 0.1,
        "soc_last": 0.5,
        "sim_power_use": 5.0,
        "sim_power_contract": 10.0,
        "bat_cap": 10.0,
        "bat_lim_rate": 5.0,
        "bat_ch_eff": 0.95,
        "bat_disch_eff": 0.95,
        "demand_csv_path": "/uploads/env/1/demand.csv",
        "pv_csv_path": "/uploads/env/1/pv.csv",
        "price_csv_path": "/uploads/env/1/price.csv",
        "hidden_fields": {},
    }
    data.update(overrides)
    return data


def _valid_topology_dict(**overrides: object) -> dict[str, object]:
    data: dict[str, object] = {
        "bus": 1,
        "name": "Bus 1",
        "ps_limit_kw": 20.0,
        "ph_limit_kw": 20.0,
        "soc_ini_pct": 50.0,
        "soc_max_pct": 90.0,
        "soc_min_pct": 10.0,
        "pess_limit_kw": 3.0,
        "battery_capacity_kwh": 10.0,
        "e_cycle": 1.0,
        "pess_ramp_kw": 3.0,
        "eff_ch_pct": 95.0,
        "eff_dis_pct": 95.0,
    }
    data.update(overrides)
    return data


# ---------------------------------------------------------------------------
# 1. Static hygiene checks across all 5 hardened modules
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("module_path", _HARDENED_MODULES)
def test_hardened_modules_have_no_sys_path_broad_except_or_ignores(
    module_path: Path,
) -> None:
    source = module_path.read_text(encoding="utf-8")
    assert "sys.path" not in source
    assert "# type: ignore" not in source
    assert "# noqa" not in source

    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler):
            if node.type is None:
                pytest.fail(f"Bare except in {module_path}")
            if isinstance(node.type, ast.Name) and node.type.id == "Exception":
                pytest.fail(f"Broad 'except Exception' in {module_path}")


def test_rl_modules_do_not_create_model_dirs_on_import(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    assert not (tmp_path / "models").exists()
    # Accessing module constants should not create directories
    assert sac_dispatch._MODEL_DIR == Path("models/sac")
    assert ppo_dispatch._MODEL_DIR == Path("models/ppo")
    assert not (tmp_path / "models").exists()


# ---------------------------------------------------------------------------
# 2. SAC & PPO input validation, path safety, and EnergyDispatchEnv hardening
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad_val", [math.nan, math.inf, -math.inf])
def test_validate_problem_inputs_rejects_non_finite_series_and_limits(
    bad_val: float,
) -> None:
    with pytest.raises(ValueError, match="grid_limit_kw"):
        validate_problem_inputs(_make_inputs(grid_limit_kw=bad_val))

    with pytest.raises(ValueError, match="pv_forecast_p50"):
        validate_problem_inputs(_make_inputs(pv=[1.0] * 23 + [bad_val]))

    with pytest.raises(ValueError, match="demand_forecast"):
        validate_problem_inputs(_make_inputs(demand=[bad_val] + [1.0] * 23))

    with pytest.raises(ValueError, match="import_prices"):
        validate_problem_inputs(_make_inputs(import_prices=[0.2] * 23 + [bad_val]))

    with pytest.raises(ValueError, match="export_prices"):
        validate_problem_inputs(_make_inputs(export_prices=[bad_val] + [0.05] * 23))


def test_validate_problem_inputs_rejects_empty_short_negative_and_bool() -> None:
    with pytest.raises(ValueError, match="must not be empty"):
        validate_problem_inputs(_make_inputs(pv=[]))

    with pytest.raises(ValueError, match="must be at least horizon_hours"):
        validate_problem_inputs(_make_inputs(horizon_hours=24, demand=[1.0] * 12))

    with pytest.raises(ValueError, match="pv_forecast_p50"):
        validate_problem_inputs(_make_inputs(pv=[-0.1] + [1.0] * 23))

    with pytest.raises(ValueError, match="demand_forecast"):
        validate_problem_inputs(_make_inputs(demand=[-1.0] + [1.0] * 23))

    with pytest.raises(ValueError, match="horizon_hours"):
        validate_problem_inputs(_make_inputs(horizon_hours=0, pv=[1.0], demand=[1.0]))

    # Negative day-ahead prices are valid in EU markets
    validate_problem_inputs(
        _make_inputs(import_prices=[-0.05] * 24, export_prices=[-0.02] * 24)
    )


def test_validate_problem_inputs_rejects_bad_battery_bounds_and_initial_soc() -> None:
    with pytest.raises(ValueError, match="soc_min"):
        validate_problem_inputs(
            _make_inputs(assets=[_make_battery(soc_min=0.8, soc_max=0.2)])
        )

    with pytest.raises(ValueError, match="capacity_kwh"):
        validate_problem_inputs(_make_inputs(assets=[_make_battery(capacity_kwh=0.0)]))

    with pytest.raises(ValueError, match="charge_efficiency"):
        validate_problem_inputs(
            _make_inputs(assets=[_make_battery(charge_efficiency=0.0)])
        )

    with pytest.raises(ValueError, match="discharge_efficiency"):
        validate_problem_inputs(
            _make_inputs(assets=[_make_battery(discharge_efficiency=1.2)])
        )

    with pytest.raises(ValueError, match="initial_soc"):
        validate_problem_inputs(_make_inputs(), initial_soc=-0.1)

    with pytest.raises(ValueError, match="initial_soc"):
        validate_problem_inputs(_make_inputs(), initial_soc=math.nan)

    with pytest.raises(ValueError, match="initial_soc"):
        validate_problem_inputs(_make_inputs(), initial_soc=True)  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="exceeds battery capacity"):
        validate_problem_inputs(_make_inputs(), initial_soc=15.0)


@pytest.mark.parametrize(
    "bad_path",
    [
        Path(""),
        Path("."),
        Path("../evil.zip"),
        Path("models/sac/../../etc/passwd.zip"),
        Path("models/sac/bad\x00.zip"),
        Path("models/sac/model.pkl"),
    ],
)
def test_validate_model_path_rejects_unsafe_paths(bad_path: Path) -> None:
    with pytest.raises(ValueError):
        validate_model_path(bad_path)


def test_validate_model_path_rejects_directory_and_preserves_zip_parent(
    tmp_path: Path,
) -> None:
    dir_with_zip_name = tmp_path / "dir.zip"
    dir_with_zip_name.mkdir()
    with pytest.raises(ValueError, match="directory"):
        validate_model_path(dir_with_zip_name)

    nested_model = tmp_path / "run.zip.dir" / "policy.zip"
    assert validate_model_path(nested_model) == nested_model
    assert vecnormalize_path_for(nested_model) == (
        tmp_path / "run.zip.dir" / "policy_vecnormalize.pkl"
    )


def test_env_handles_equal_soc_bounds_without_division_by_zero() -> None:
    inputs = _make_inputs(assets=[_make_battery(soc_min=0.5, soc_max=0.5)])
    env = EnergyDispatchEnv(inputs)
    obs, _ = env.reset()
    assert np.all(np.isfinite(obs))
    assert obs[1] == 0.0

    obs, reward, terminated, truncated, info = env.step(np.array([1.0]))
    assert np.all(np.isfinite(obs))
    assert math.isfinite(reward)
    assert terminated is False
    assert truncated is False
    assert info["battery_power_kw"] == 0.0
    assert info["soc_kwh"] == pytest.approx(5.0)


def test_env_step_rejects_non_finite_and_empty_actions() -> None:
    env = EnergyDispatchEnv(_make_inputs())
    env.reset()

    with pytest.raises(ValueError, match="must not be empty"):
        env.step(np.array([]))

    with pytest.raises(ValueError, match="finite"):
        env.step(np.array([np.nan]))

    with pytest.raises(ValueError, match="finite"):
        env.step(np.array([np.inf]))


def test_env_safety_layer_respects_no_battery_and_rated_power_under_overload() -> None:
    # No battery with huge demand exceeding grid_limit_kw: must NOT invent battery power
    no_bat_inputs = _make_inputs(
        pv=[0.0] * 24,
        demand=[200.0] * 24,
        assets=[],
        grid_limit_kw=20.0,
    )
    env_no_bat = EnergyDispatchEnv(no_bat_inputs)
    env_no_bat.reset()
    _obs, reward, _term, _trunc, info = env_no_bat.step(np.array([1.0]))
    assert info["battery_power_kw"] == 0.0
    assert info["soc_kwh"] == 0.0
    assert info["grid_import_kw"] == pytest.approx(20.0)
    assert math.isfinite(reward)

    # With battery under severe overload: battery power must still stay within [-bat_kw, bat_kw]
    bat_inputs = _make_inputs(
        pv=[0.0] * 24,
        demand=[200.0] * 24,
        assets=[_make_battery(capacity_kw=5.0, capacity_kwh=10.0)],
        grid_limit_kw=20.0,
    )
    env_bat = EnergyDispatchEnv(bat_inputs, initial_soc=5.0)
    env_bat.reset()
    _obs, _reward, _term, _trunc, info_bat = env_bat.step(np.array([1.0]))
    assert abs(info_bat["battery_power_kw"]) <= 5.0 + 1e-9
    assert 1.0 <= info_bat["soc_kwh"] <= 9.0


def test_train_and_solve_rl_validate_timesteps_and_paths(tmp_path: Path) -> None:
    inputs = _make_inputs()

    with pytest.raises(ValueError, match="total_timesteps"):
        train_sac(inputs, total_timesteps=0, save_path=tmp_path / "m.zip")

    with pytest.raises(ValueError, match="total_timesteps"):
        train_ppo(inputs, total_timesteps=True, save_path=tmp_path / "m.zip")  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="parent-directory traversal"):
        solve_sac(inputs, model_path=Path("../escape.zip"))

    with pytest.raises(ValueError, match="parent-directory traversal"):
        solve_ppo(inputs, model_path=Path("../escape.zip"))


def test_solve_sac_and_ppo_happy_path_and_nan_action_rejection(tmp_path: Path) -> None:
    inputs = _make_inputs(horizon_hours=4)
    model_file = tmp_path / "policy.zip"
    model_file.write_bytes(b"stub")

    good_sac_model = MagicMock()
    good_sac_model.predict.return_value = (np.array([[0.25]]), None)
    with patch.object(sac_dispatch, "SB3_SAC") as mock_sac:
        mock_sac.load.return_value = good_sac_model
        sol = solve_sac(inputs, initial_soc=0.5, model_path=model_file)
    assert sol.algorithm == "sac"
    assert sol.status == "optimal"
    assert len(sol.dispatch) == 4
    assert all(math.isfinite(d.battery_soc) for d in sol.dispatch)

    good_ppo_model = MagicMock()
    good_ppo_model.predict.return_value = (np.array([0.25]), None)
    with patch.object(ppo_dispatch, "SB3_PPO") as mock_ppo:
        mock_ppo.load.return_value = good_ppo_model
        sol_ppo = solve_ppo(inputs, initial_soc=0.5, model_path=model_file)
    assert sol_ppo.algorithm == "ppo"
    assert sol_ppo.status == "optimal"
    assert len(sol_ppo.dispatch) == 4

    # Non-finite policy output must fail fast instead of propagating NaN
    nan_model = MagicMock()
    nan_model.predict.return_value = (np.array([np.nan]), None)
    with patch.object(ppo_dispatch, "SB3_PPO") as mock_ppo:
        mock_ppo.load.return_value = nan_model
        with pytest.raises(ValueError, match="finite"):
            solve_ppo(inputs, model_path=model_file)


def test_mlflow_callbacks_skip_non_finite_metrics_and_handle_mlflow_errors() -> None:
    class _FakeMlflowException(Exception):
        pass

    fake_mlflow = MagicMock()
    fake_mlflow.active_run.return_value = object()
    fake_mlflow_exceptions = SimpleNamespace(MlflowException=_FakeMlflowException)
    fake_modules = {
        "mlflow": fake_mlflow,
        "mlflow.exceptions": fake_mlflow_exceptions,
    }

    sac_cb = MLflowCallback()
    sac_cb.num_timesteps = 42
    sac_cb.model = SimpleNamespace(
        ep_info_buffer=[{"r": float("nan"), "l": 24}],
        logger=SimpleNamespace(
            name_to_value={
                "entropy": 0.12,
                "actor_loss": float("inf"),
                "critic_loss": 0.34,
            }
        ),
    )

    with patch.dict("sys.modules", fake_modules):
        sac_cb._on_rollout_end()

    logged_keys = [call.args[0] for call in fake_mlflow.log_metric.call_args_list]
    assert "train/ep_length" in logged_keys
    assert "train/entropy" in logged_keys
    assert "train/critic_loss" in logged_keys
    assert "train/ep_reward" not in logged_keys
    assert "train/actor_loss" not in logged_keys

    # PPO callback handles MlflowException and RuntimeError gracefully without raising
    ppo_cb = MLflowPPOCallback()
    ppo_cb.num_timesteps = 10
    ppo_cb.model = SimpleNamespace(
        ep_info_buffer=[{"r": -1.5, "l": 24}],
        logger=SimpleNamespace(name_to_value={"policy_loss": 0.1}),
    )
    for err in (_FakeMlflowException("mlflow unavailable"), RuntimeError("down")):
        fake_mlflow.log_metric.side_effect = err
        with patch.dict("sys.modules", fake_modules):
            ppo_cb._on_rollout_end()


# ---------------------------------------------------------------------------
# 3. TROEF schema hardening (schemas.py)
# ---------------------------------------------------------------------------


def test_troef_schema_accepts_fraction_and_percentage_soc_conventions() -> None:
    frac = TroefBuildingRuntimeInput(**_valid_troef_runtime_kwargs())
    assert frac.soc_min == 0.1
    assert frac.soc_max == 0.9

    pct = TroefBuildingRuntimeInput(
        **_valid_troef_runtime_kwargs(soc_min=0.0, soc_max=90.0, soc_last=50.0)
    )
    assert pct.soc_max == 90.0


@pytest.mark.parametrize(
    "overrides",
    [
        {"environment_id": 0},
        {"environment_id": True},
        {"sim_year": 1800},
        {"sim_year": True},
        {"bat_cycle": -1},
        {"bat_cycle": False},
        {"pv_factor": math.nan},
        {"pv_factor": math.inf},
        {"pv_factor": -0.5},
        {"pv_factor": True},
        {"soc_min": 0.8, "soc_max": 0.2},
        {"soc_max": 105.0},
        {"soc_last": -1.0},
        {"bat_ch_eff": 0.0},
        {"bat_ch_eff": 1.5},
        {"bat_disch_eff": -0.9},
        {"bat_disch_eff": math.nan},
        {"demand_csv_path": ""},
        {"demand_csv_path": "../../etc/passwd"},
        {"pv_csv_path": "/uploads/bad\x00.csv"},
        {"price_csv_path": "   "},
    ],
)
def test_troef_schema_rejects_invalid_bounds_non_finite_bool_and_traversal(
    overrides: dict[str, object],
) -> None:
    with pytest.raises(ValidationError):
        TroefBuildingRuntimeInput(**_valid_troef_runtime_kwargs(**overrides))


# ---------------------------------------------------------------------------
# 4. TROEF building_inputs mapper hardening
# ---------------------------------------------------------------------------


def test_map_metadata_to_runtime_input_happy_path_and_blank_defaults() -> None:
    result = map_metadata_to_runtime_input(
        environment_id=7,
        simulation_row={
            "id": "sim-1",
            "year": "2025",
            "pvFactor": "",
            "chargeEff": "92.0",
            "dischargeEff": "90.0",
            "socMin": "10.0",
            "socMax": "90.0",
            "socLast": "50.0",
        },
        metadata={
            "building_info": {"weatherAddress": "Eindhoven"},
            "asset_files": {
                "electricity_demand_csv": {"path": "/uploads/env/7/demand.csv"},
                "pv_generation_csv": {"path": "   "},
            },
        },
    )
    assert result.environment_id == 7
    assert result.pv_factor == 0.0
    assert result.bat_ch_eff == pytest.approx(0.92)
    assert result.bat_disch_eff == pytest.approx(0.90)
    assert result.demand_csv_path == "/uploads/env/7/demand.csv"
    assert result.pv_csv_path.endswith("pv_kw.csv")


@pytest.mark.parametrize(
    "bad_row",
    [
        {"id": "r1", "pvFactor": float("nan")},
        {"id": "r1", "pvFactor": "inf"},
        {"id": "r1", "pvFactor": True},
        {"id": "r1", "pvFactor": "not-a-number"},
        {"id": "r1", "year": 2025.5},
        {"id": "r1", "year": True},
        {"id": "r1", "chargeEff": 0.0},
        {"id": "r1", "dischargeEff": 120.0},
        {"id": "r1", "socMin": 80.0, "socMax": 20.0},
    ],
)
def test_map_metadata_to_runtime_input_rejects_malformed_row_values(
    bad_row: dict[str, object],
) -> None:
    with pytest.raises(ValueError):
        map_metadata_to_runtime_input(
            environment_id=1,
            simulation_row=bad_row,
            metadata={},
        )


def test_map_metadata_mappers_reject_path_traversal_and_bad_containers() -> None:
    with pytest.raises(ValueError, match="parent-directory traversal"):
        map_metadata_to_runtime_input(
            environment_id=1,
            simulation_row={"id": "r1"},
            metadata={
                "asset_files": {
                    "electricity_demand_csv": {"path": "/uploads/../../etc/passwd"}
                }
            },
        )

    with pytest.raises(ValueError, match="mapping"):
        map_metadata_to_runtime_input(
            environment_id=1,
            simulation_row={"id": "r1"},
            metadata={"building_info": ["not", "a", "dict"]},
        )

    with pytest.raises(ValueError, match="parent-directory traversal"):
        map_metadata_to_runtime(
            metadata={
                "simulation_rows": [{"id": "row-1"}],
                "asset_files": {"pv_generation_csv": {"filePath": "../secrets/pv.csv"}},
            },
            simulation_row_id="row-1",
            environment_id=1,
        )

    with pytest.raises(ValueError, match="finite"):
        map_metadata_to_runtime(
            metadata={"simulation_rows": [{"id": "row-1", "batSocInit": float("nan")}]},
            simulation_row_id="row-1",
            environment_id=1,
        )

    with pytest.raises(ValueError, match="list"):
        map_metadata_to_runtime(
            metadata={"simulation_rows": "invalid"},
            simulation_row_id="row-1",
            environment_id=1,
        )


# ---------------------------------------------------------------------------
# 5. TROEF lec_runner hardening
# ---------------------------------------------------------------------------


def test_lec_scalar_and_series_coercion_rejects_bool_non_finite_and_bad_items() -> None:
    lec_runner, _ = _load_lec_runner()

    assert lec_runner._as_float(None, 1.5) == 1.5
    assert lec_runner._as_float("  ", 1.5) == 1.5
    assert lec_runner._as_int("4", 1) == 4

    for bad in (True, False, math.nan, math.inf, "nan", "abc"):
        with pytest.raises(ValueError):
            lec_runner._as_float(bad, 0.0, field_name="x")

    for bad_int in (True, 1.5, math.nan, "2.3"):
        with pytest.raises(ValueError):
            lec_runner._as_int(bad_int, 0, field_name="n")

    assert lec_runner._series([1.0, 2.0], 4) == [1.0, 2.0, 0.0, 0.0]

    with pytest.raises(ValueError, match="positive integer"):
        lec_runner._series([1.0], 0)

    with pytest.raises(ValueError, match="must be a list"):
        lec_runner._series("not-a-list", 4)

    # Must NOT silently drop bad elements and shift remaining timesteps
    with pytest.raises(ValueError):
        lec_runner._series([1.0, "bad", 2.0], 3)

    with pytest.raises(ValueError):
        lec_runner._series([1.0, True], 2)

    with pytest.raises(ValueError):
        lec_runner._series([1.0, math.nan], 2)

    with pytest.raises(ValueError):
        lec_runner._series([-0.5, 1.0], 2, non_negative=True)


@pytest.mark.parametrize(
    "overrides",
    [
        {"bus": 0},
        {"bus": True},
        {"ps_limit_kw": -1.0},
        {"ph_limit_kw": math.inf},
        {"soc_min_pct": 80.0, "soc_max_pct": 20.0},
        {"soc_min_pct": 20.0, "soc_max_pct": 80.0, "soc_ini_pct": 10.0},
        {"soc_max_pct": 110.0},
        {"eff_ch_pct": 0.0},
        {"eff_ch_pct": 105.0},
        {"eff_dis_pct": -5.0},
        {"battery_capacity_kwh": -10.0},
    ],
)
def test_lec_topology_row_rejects_invalid_bounds(
    overrides: dict[str, object],
) -> None:
    lec_runner, _ = _load_lec_runner()
    with pytest.raises(ValueError):
        lec_runner._topology_row(_valid_topology_dict(**overrides))


def test_lec_topology_from_map_rejects_non_dict_entries() -> None:
    lec_runner, _ = _load_lec_runner()
    with pytest.raises(ValueError, match="mapping"):
        lec_runner._topology_from_map({"Group": ["not-a-row"]}, "Group")


def test_lec_profile_from_metadata_defaults_and_validation() -> None:
    lec_runner, _ = _load_lec_runner()
    # Omitted prices/co2 should preserve build_lec_profile non-zero defaults
    profile = lec_runner._profile_from_metadata(
        {
            "lec_profile": {
                "horizon_hours": 3,
                "demand_by_bus": [[2.0, 3.0, 4.0]],
                "pv_by_bus": [[1.0, 1.0, 1.0]],
            }
        }
    )
    assert profile is not None
    assert profile.prices_eur_kwh == [0.22, 0.22, 0.22]
    assert profile.co2_factor_kg_kwh == [0.389, 0.389, 0.389]

    with pytest.raises(ValueError, match="must not be empty"):
        lec_runner._profile_from_metadata(
            {"lec_profile": {"demand_by_bus": [], "pv_by_bus": []}}
        )

    with pytest.raises(ValueError, match="must match"):
        lec_runner._profile_from_metadata(
            {
                "lec_profile": {
                    "horizon_hours": 2,
                    "demand_by_bus": [[1.0, 1.0], [2.0, 2.0]],
                    "pv_by_bus": [[0.5, 0.5]],
                }
            }
        )

    with pytest.raises(ValueError, match="horizon_hours"):
        lec_runner._profile_from_metadata(
            {
                "lec_profile": {
                    "horizon_hours": 0,
                    "demand_by_bus": [[1.0]],
                    "pv_by_bus": [[0.0]],
                }
            }
        )


@pytest.mark.asyncio
async def test_execute_lec_run_happy_path_and_invalid_config_rejection() -> None:
    lec_runner, _ = _load_lec_runner()
    fake_db = MagicMock()
    fake_lec = SimpleNamespace(id=5, environment_id=10, topologies={})

    base_metadata = {
        "lec_id": 5,
        "sim_year": 2024,
        "topologies": {"Group": [_valid_topology_dict()]},
        "lec_profile": {
            "horizon_hours": 4,
            "building_ids": [1],
            "building_names": ["B1"],
            "demand_by_bus": [[4.0, 5.0, 2.0, 3.0]],
            "pv_by_bus": [[0.0, 2.0, 6.0, 1.0]],
            "prices_eur_kwh": [0.2] * 4,
            "co2_factor_kg_kwh": [0.4] * 4,
        },
        "simulation_rows": [
            {
                "id": "lec-row-1",
                "network": "Group",
                "pvScale": "1.0",
                "pdScale": "1.0",
                "ecScale": "1.0",
                "psLimitScale": "1.0",
                "pessLimitScale": "1.0",
                "pessRampScale": "1.0",
                "ratioBessUsed": "1.0",
            }
        ],
    }

    run = SimpleNamespace(
        environment_id=10,
        selected_simulation_ids=["lec-row-1"],
        input_metadata_snapshot=base_metadata,
    )

    with patch(
        "app.services.troef.lec_runner.lec_repo.get_lec",
        new_callable=AsyncMock,
        return_value=fake_lec,
    ):
        result = await lec_runner.execute_lec_run(run, fake_db)

    assert "lec-row-1" in result
    assert len(result["lec-row-1"]["series"]["soc"]) == 4
    assert all(math.isfinite(v) for v in result["lec-row-1"]["series"]["net_load"])

    # Bool lec_id must be rejected
    bad_lec_id_run = SimpleNamespace(
        environment_id=10,
        selected_simulation_ids=["lec-row-1"],
        input_metadata_snapshot={**base_metadata, "lec_id": True},
    )
    with pytest.raises(ValueError, match="lec_id"):
        await lec_runner.execute_lec_run(bad_lec_id_run, fake_db)

    # Non-dict topologies metadata must be rejected
    bad_topo_run = SimpleNamespace(
        environment_id=10,
        selected_simulation_ids=["lec-row-1"],
        input_metadata_snapshot={**base_metadata, "topologies": "invalid"},
    )
    with patch(
        "app.services.troef.lec_runner.lec_repo.get_lec",
        new_callable=AsyncMock,
        return_value=fake_lec,
    ):
        with pytest.raises(ValueError, match="topologies"):
            await lec_runner.execute_lec_run(bad_topo_run, fake_db)

    # Negative scale factor must be rejected
    bad_scale_meta = {
        **base_metadata,
        "simulation_rows": [{"id": "lec-row-1", "network": "Group", "pvScale": -1.0}],
    }
    bad_scale_run = SimpleNamespace(
        environment_id=10,
        selected_simulation_ids=["lec-row-1"],
        input_metadata_snapshot=bad_scale_meta,
    )
    with patch(
        "app.services.troef.lec_runner.lec_repo.get_lec",
        new_callable=AsyncMock,
        return_value=fake_lec,
    ):
        with pytest.raises(ValueError, match="pvScale"):
            await lec_runner.execute_lec_run(bad_scale_run, fake_db)

    # ratioBessUsed > 1.0 must be rejected
    bad_ratio_meta = {
        **base_metadata,
        "simulation_rows": [
            {"id": "lec-row-1", "network": "Group", "ratioBessUsed": 1.5}
        ],
    }
    bad_ratio_run = SimpleNamespace(
        environment_id=10,
        selected_simulation_ids=["lec-row-1"],
        input_metadata_snapshot=bad_ratio_meta,
    )
    with patch(
        "app.services.troef.lec_runner.lec_repo.get_lec",
        new_callable=AsyncMock,
        return_value=fake_lec,
    ):
        with pytest.raises(ValueError, match="ratioBessUsed"):
            await lec_runner.execute_lec_run(bad_ratio_run, fake_db)


@pytest.mark.asyncio
async def test_profile_from_database_preserves_equator_latitude_and_validates_series() -> (
    None
):
    lec_runner, asset_type_cls = _load_lec_runner()
    profile_kind_cls = lec_runner.ProfileKind
    fake_db = MagicMock()
    env_equator = SimpleNamespace(country="NL", latitude=0.0)
    building = SimpleNamespace(
        id=1,
        name="Equator HQ",
        building_type="OFFICE",
        floor_area_m2=100.0,
    )
    demand_ts = SimpleNamespace(values=[2.0] * 8760)
    pv_asset = SimpleNamespace(
        id=10, building_id=1, asset_type=asset_type_cls.SOLAR_PV, capacity_kw=5.0
    )

    captured_lat: list[float] = []

    def _fake_forecast_pv(
        *, capacity_kw: float, latitude: float, country: str
    ) -> dict[str, list[float]]:
        captured_lat.append(latitude)
        return {"hourly_kwh_p50": [1.0] * 8760}

    with (
        patch(
            "app.services.troef.lec_runner.environment_repo.get_environment",
            new_callable=AsyncMock,
            return_value=env_equator,
        ),
        patch(
            "app.services.troef.lec_runner.lec_repo.get_lec_building_ids",
            new_callable=AsyncMock,
            return_value=[1],
        ),
        patch(
            "app.services.troef.lec_runner.building_repo.get_buildings_by_ids",
            new_callable=AsyncMock,
            return_value=[building],
        ),
        patch(
            "app.services.troef.lec_runner.timeseries_repo.get_buildings_timeseries_batch",
            new_callable=AsyncMock,
            return_value={(1, profile_kind_cls.DEMAND): demand_ts},
        ),
        patch(
            "app.services.troef.lec_runner.asset_repo.get_assets_by_buildings",
            new_callable=AsyncMock,
            return_value=[pv_asset],
        ),
        patch(
            "app.services.troef.lec_runner.forecast_pv",
            side_effect=_fake_forecast_pv,
        ),
    ):
        profile = await lec_runner._profile_from_database(
            fake_db, environment_id=1, lec_id=2, year=2024
        )

    assert captured_lat == [0.0]
    assert len(profile.demand_by_bus[0]) == 8760

    # Invalid latitude must raise ValueError
    with patch(
        "app.services.troef.lec_runner.environment_repo.get_environment",
        new_callable=AsyncMock,
        return_value=SimpleNamespace(country="NL", latitude=120.0),
    ):
        with pytest.raises(ValueError, match="latitude"):
            await lec_runner._profile_from_database(
                fake_db, environment_id=1, lec_id=2, year=2024
            )

    # Corrupted NaN DB timeseries must raise ValueError
    with (
        patch(
            "app.services.troef.lec_runner.environment_repo.get_environment",
            new_callable=AsyncMock,
            return_value=env_equator,
        ),
        patch(
            "app.services.troef.lec_runner.lec_repo.get_lec_building_ids",
            new_callable=AsyncMock,
            return_value=[1],
        ),
        patch(
            "app.services.troef.lec_runner.building_repo.get_buildings_by_ids",
            new_callable=AsyncMock,
            return_value=[building],
        ),
        patch(
            "app.services.troef.lec_runner.timeseries_repo.get_buildings_timeseries_batch",
            new_callable=AsyncMock,
            return_value={
                (1, profile_kind_cls.DEMAND): SimpleNamespace(
                    values=[float("nan")] * 10
                )
            },
        ),
        patch(
            "app.services.troef.lec_runner.asset_repo.get_assets_by_buildings",
            new_callable=AsyncMock,
            return_value=[],
        ),
    ):
        with pytest.raises(ValueError, match="finite"):
            await lec_runner._profile_from_database(
                fake_db, environment_id=1, lec_id=2, year=2024
            )
