"""Standalone hardening tests for innova_m1_service, metalearn_aggregator_service, and demo_seeder."""

from __future__ import annotations

import json
import math
import os
import secrets
from contextlib import asynccontextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Any

# Configure safe unit-test settings before importing app modules so the test
# suite runs cleanly under `unset DATABASE_URL && pytest --noconftest`.
os.environ.setdefault(
    "DATABASE_URL", "postgresql+asyncpg://localhost:5432/digires_test"
)
os.environ.setdefault("SECRET_KEY", secrets.token_hex(32))

import numpy as np
import pandas as pd
import pytest
from ezcross_engine.forecasting import innova_m1 as m1
from sqlalchemy.exc import IntegrityError

from app.core.security import verify_password
from app.models.asset import Asset
from app.models.building import Building
from app.models.environment import Environment
from app.models.user import User
from app.services import demo_seeder, innova_m1_service
from app.services import metalearn_aggregator_service as ml_svc
from app.services.experiment_export import result_rows

# ===========================================================================
# 1. innova_m1_service hardening tests
# ===========================================================================


@pytest.mark.parametrize(
    "raw",
    [
        {"lookback_hours": float("nan")},
        {"lookback_hours": float("inf")},
        {"lookback_hours": float("-inf")},
        {"lookback_hours": "nan"},
        {"lookback_hours": "inf"},
        {"lookback_hours": ""},
        {"lookback_hours": "   "},
        {"lookback_hours": True},
        {"output_hours": False},
        {"output_hours": float("nan")},
        {"seed": float("inf")},
        {"seed": "not-an-int"},
        {"weather_aggregation": 123},
        {"weather_aggregation": ["weighted"]},
    ],
)
def test_innova_parse_run_choice_rejects_non_finite_bool_and_invalid_types(
    raw: dict[str, Any],
) -> None:
    with pytest.raises(ValueError, match="Innova M1"):
        innova_m1_service.parse_run_choice(raw)


def test_innova_parse_run_choice_rejects_non_mapping_and_preserves_exact_large_int() -> (
    None
):
    with pytest.raises(ValueError, match="mapping"):
        innova_m1_service.parse_run_choice(["not", "a", "mapping"])  # type: ignore[arg-type]

    large_seed = 10**20 + 1
    parsed = innova_m1_service.parse_run_choice({"seed": large_seed})
    assert parsed["seed"] == large_seed


@pytest.mark.parametrize("bad_source", [["mix"], {"a": 1}, 123, True, "unknown"])
def test_innova_parse_weather_source_rejects_unhashable_and_invalid(
    bad_source: Any,
) -> None:
    with pytest.raises(ValueError, match="weather_source"):
        innova_m1_service.parse_weather_source(bad_source)


def test_innova_check_test_range_rejects_inverted_and_datetime() -> None:
    with pytest.raises(ValueError, match="on or before"):
        innova_m1_service.check_test_range(date(2025, 1, 10), date(2025, 1, 1))

    with pytest.raises(ValueError, match="calendar dates"):
        innova_m1_service.check_test_range(datetime(2025, 1, 1, 0, 0), date(2025, 1, 5))


def _make_portfolio_frame() -> pd.DataFrame:
    local = pd.date_range("2025-01-01", "2025-01-04 23:00", freq="h")
    load = 50_000.0 + 10_000.0 * np.sin(2.0 * np.pi * local.hour / 24.0)
    return pd.DataFrame({"DateTime_local": local, "realisatie_kWh": load})


def test_innova_check_dataset_rejects_all_nan_and_inf_targets(tmp_path: Path) -> None:
    frame = _make_portfolio_frame()

    nan_csv = tmp_path / "all_nan.csv"
    pd.DataFrame(
        {
            "DateTime": frame["DateTime_local"],
            "Realisatie [kWh]": ["not-a-number"] * len(frame),
        }
    ).to_csv(nan_csv, index=False)
    with pytest.raises(ValueError, match="covers 0"):
        innova_m1_service.check_dataset(
            frame,
            nan_csv,
            time_column="DateTime",
            target_column="Realisatie [kWh]",
            start=date(2025, 1, 1),
            end=date(2025, 1, 4),
        )

    inf_csv = tmp_path / "inf.csv"
    pd.DataFrame(
        {
            "DateTime": frame["DateTime_local"],
            "Realisatie [kWh]": [float("inf")] * len(frame),
        }
    ).to_csv(inf_csv, index=False)
    with pytest.raises(ValueError, match="covers 0"):
        innova_m1_service.check_dataset(
            frame,
            inf_csv,
            time_column="DateTime",
            target_column="Realisatie [kWh]",
            start=date(2025, 1, 1),
            end=date(2025, 1, 4),
        )


def test_innova_check_dataset_handles_zero_load_safely(tmp_path: Path) -> None:
    local = pd.date_range("2025-01-01", "2025-01-02 23:00", freq="h")
    frame = pd.DataFrame(
        {"DateTime_local": local, "realisatie_kWh": np.zeros(len(local))}
    )

    exact_zero_csv = tmp_path / "zero_match.csv"
    pd.DataFrame({"DateTime": local, "target": np.zeros(len(local))}).to_csv(
        exact_zero_csv, index=False
    )
    innova_m1_service.check_dataset(
        frame,
        exact_zero_csv,
        time_column="DateTime",
        target_column="target",
        start=date(2025, 1, 1),
        end=date(2025, 1, 2),
    )

    nonzero_csv = tmp_path / "zero_mismatch.csv"
    pd.DataFrame({"DateTime": local, "target": np.ones(len(local))}).to_csv(
        nonzero_csv, index=False
    )
    with pytest.raises(ValueError, match="not the Innova portfolio load"):
        innova_m1_service.check_dataset(
            frame,
            nonzero_csv,
            time_column="DateTime",
            target_column="target",
            start=date(2025, 1, 1),
            end=date(2025, 1, 2),
        )


def test_innova_check_dataset_rejects_bad_paths_columns_and_empty_reference(
    tmp_path: Path,
) -> None:
    frame = _make_portfolio_frame()

    with pytest.raises(FileNotFoundError):
        innova_m1_service.check_dataset(
            frame,
            tmp_path / "does_not_exist.csv",
            time_column="DateTime",
            target_column="Realisatie [kWh]",
            start=date(2025, 1, 1),
            end=date(2025, 1, 2),
        )

    csv = tmp_path / "valid.csv"
    pd.DataFrame(
        {"DateTime": frame["DateTime_local"], "Load": frame["realisatie_kWh"]}
    ).to_csv(csv, index=False)

    with pytest.raises(ValueError, match="distinct"):
        innova_m1_service.check_dataset(
            frame,
            csv,
            time_column="DateTime",
            target_column="DateTime",
            start=date(2025, 1, 1),
            end=date(2025, 1, 2),
        )

    with pytest.raises(ValueError, match="no hours"):
        innova_m1_service.check_dataset(
            frame,
            csv,
            time_column="DateTime",
            target_column="Load",
            start=date(2025, 2, 1),
            end=date(2025, 2, 2),
        )

    empty_csv = tmp_path / "empty.csv"
    empty_csv.write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match="could not read dataset CSV"):
        innova_m1_service.check_dataset(
            frame,
            empty_csv,
            time_column="DateTime",
            target_column="Load",
            start=date(2025, 1, 1),
            end=date(2025, 1, 2),
        )

    tz_csv = tmp_path / "tz_aware.csv"
    tz_times = frame["DateTime_local"].dt.tz_localize("UTC")
    pd.DataFrame({"DateTime": tz_times, "Load": frame["realisatie_kWh"]}).to_csv(
        tz_csv, index=False
    )
    with pytest.raises(ValueError, match="timezone-aware"):
        innova_m1_service.check_dataset(
            frame,
            tz_csv,
            time_column="DateTime",
            target_column="Load",
            start=date(2025, 1, 1),
            end=date(2025, 1, 2),
        )


def _synthetic_innova_frames(
    days: int = 2,
) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, Any]]:
    local = pd.date_range("2025-01-01", periods=days * 24, freq="h")
    ts = local - pd.Timedelta(hours=1)
    actual = np.full(len(local), 50_000.0)
    out = pd.DataFrame(
        {
            "DateTime_local": local,
            "realisatie_kWh": actual,
            "nominatie_kWh": actual + 500.0,
            "d1_ec18": actual + 100.0,
            "d1_d2icon": actual - 100.0,
            "d1_mix": actual + 50.0,
        },
        index=pd.Index(ts, name="ts_utc"),
    )
    horizon = pd.DataFrame(
        [
            {
                "day": pd.Timestamp("2025-01-01"),
                "ts_utc": ts[0],
                "scored": True,
                "d1_mix": 50_050.0,
                "realisatie_kWh": float("nan"),
            }
        ]
    )
    stats = {
        "ec18_days": days,
        "icon_hours_from_ec18": 0,
        "days": days,
        "inference_seconds": 0.5,
        "model_label": "TiDE test",
    }
    return out, horizon, stats


def test_innova_results_payload_hardening_guards() -> None:
    out, horizon, stats = _synthetic_innova_frames()
    choice = m1.CheckpointChoice(96, 40, True, 43, "model_A_hp2_L96_w_s43")

    # Happy path with NaN actual in horizon (becomes None) and tz-aware ts_utc
    payload = innova_m1_service.results_payload(
        out,
        horizon,
        stats,
        1.25,
        choice=choice,
        weather_source="mix",
        primary_metric="mae",
    )
    assert payload["forecastWindows"][0]["rows"][0]["actual"] is None
    assert payload["durationSec"] == 1.2

    # Empty out frame rejected cleanly (no IndexError)
    with pytest.raises(ValueError, match="no forecast rows"):
        innova_m1_service.results_payload(
            out.iloc[0:0],
            horizon,
            stats,
            1.0,
            choice=choice,
            weather_source="mix",
            primary_metric="mae",
        )

    # Non-finite / negative / bool duration_sec rejected
    for bad_dur in (float("nan"), float("inf"), -0.1, True):
        with pytest.raises(ValueError, match="duration_sec"):
            innova_m1_service.results_payload(
                out,
                horizon,
                stats,
                bad_dur,  # type: ignore[arg-type]
                choice=choice,
                weather_source="mix",
                primary_metric="mae",
            )

    # Non-finite forecast value rejected before leaking into JSON/metrics
    bad_out = out.copy()
    bad_out.iloc[0, bad_out.columns.get_loc("d1_mix")] = float("nan")
    with pytest.raises(ValueError, match="d1_mix"):
        innova_m1_service.results_payload(
            bad_out,
            horizon,
            stats,
            1.0,
            choice=choice,
            weather_source="mix",
            primary_metric="mae",
        )

    # Infinite actual in horizon rejected (NaN -> None is ok, Inf is not!)
    bad_horizon = horizon.copy()
    bad_horizon.loc[0, "realisatie_kWh"] = float("inf")
    with pytest.raises(ValueError, match="horizon actual"):
        innova_m1_service.results_payload(
            out,
            bad_horizon,
            stats,
            1.0,
            choice=choice,
            weather_source="mix",
            primary_metric="mae",
        )


def test_innova_local_iso_accepts_tz_aware_and_rejects_nat() -> None:
    aware = pd.Series(pd.date_range("2025-01-01", periods=2, freq="h", tz="UTC"))
    stamps = innova_m1_service._local_iso(aware)
    assert stamps[0] == "2025-01-01T01:00:00+01:00"

    with pytest.raises(ValueError, match="NaT"):
        innova_m1_service._local_iso(pd.Series([pd.NaT]))


def test_innova_rounded_rejects_non_finite_and_bool() -> None:
    with pytest.raises(ValueError, match="finite"):
        innova_m1_service._rounded({"mae": float("nan")})
    with pytest.raises(ValueError, match="finite"):
        innova_m1_service._rounded({"mae": True})  # type: ignore[dict-item]


def test_innova_timed_run_uses_monotonic(monkeypatch: pytest.MonkeyPatch) -> None:
    out, horizon, stats = _synthetic_innova_frames()
    choice = m1.CheckpointChoice(96, 40, True, 43, "model_A_hp2_L96_w_s43")
    ticks = iter([100.0, 102.36])
    monkeypatch.setattr(innova_m1_service.time, "monotonic", lambda: next(ticks))
    monkeypatch.setattr(
        innova_m1_service,
        "run",
        lambda *_a, **_kw: (out, horizon, stats),
    )

    payload = innova_m1_service.timed_run(
        date(2025, 1, 1),
        date(2025, 1, 2),
        choice,
        lambda _: None,
        weather_source="mix",
        primary_metric="mae",
    )
    assert payload["durationSec"] == 2.4


# ===========================================================================
# 2. metalearn_aggregator_service hardening tests
# ===========================================================================


@pytest.mark.parametrize(
    "bad_name",
    [
        "",
        ".",
        "..",
        "../outside",
        "../../etc",
        "/etc/passwd",
        "nested/path",
        "nested\\path",
        "bad\x00name",
    ],
)
def test_metalearn_rejects_path_traversal_dataset_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad_name: str
) -> None:
    monkeypatch.setattr(ml_svc, "METALEARN_DATA_ROOT", tmp_path)
    with pytest.raises(ValueError, match="Invalid MetaLearn dataset name"):
        ml_svc.list_metalearn_buildings(bad_name)


def test_metalearn_rejects_symlink_escape_and_skips_corrupt_schema(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_root = tmp_path / "datasets"
    data_root.mkdir()
    outside = tmp_path / "outside_dataset"
    outside.mkdir()
    (outside / "schema.json").write_text(
        json.dumps({"buildings": {"Building_1": {"type": "metalearn.Building"}}}),
        encoding="utf-8",
    )

    escape_link = data_root / "escape"
    escape_link.symlink_to(outside)

    valid_dir = data_root / "valid_ds"
    valid_dir.mkdir()
    (valid_dir / "schema.json").write_text(
        json.dumps({"buildings": {"Building_1": {"type": "metalearn.Building"}}}),
        encoding="utf-8",
    )

    corrupt_dir = data_root / "corrupt_ds"
    corrupt_dir.mkdir()
    (corrupt_dir / "schema.json").write_text("{not-json", encoding="utf-8")

    monkeypatch.setattr(ml_svc, "METALEARN_DATA_ROOT", data_root)

    # Symlink escaping root is excluded from listings and rejected on direct load
    assert "escape" not in ml_svc.list_metalearn_datasets()
    with pytest.raises(ValueError, match="Invalid MetaLearn dataset name"):
        ml_svc.list_metalearn_buildings("escape")

    # Corrupt JSON raises ValueError directly, but does not break summaries listing
    with pytest.raises(ValueError, match="Invalid MetaLearn schema"):
        ml_svc.list_metalearn_buildings("corrupt_ds")

    summaries = ml_svc.list_metalearn_dataset_summaries()
    assert summaries == [{"name": "valid_ds", "building_count": 1}]


def test_metalearn_schema_helpers_handle_malformed_structures() -> None:
    assert ml_svc._usable_building_names({"buildings": None}) == []
    assert ml_svc._usable_building_names({"buildings": ["Building_1"]}) == []
    assert (
        ml_svc._is_dataset_compatible({"reward_function": None, "buildings": None})
        is False
    )
    assert (
        ml_svc._is_dataset_compatible(
            {"reward_function": None, "buildings": {"Building_1": {"type": "ok"}}}
        )
        is True
    )


def test_metalearn_relabel_schema_buildings_hardening() -> None:
    schema = {
        "buildings": {
            "Building_main": {"energy_simulation": "building_main.csv"},
            "Building_1": {"energy_simulation": "building_1.csv"},
            "Building_2": {"energy_simulation": "building_2.csv"},
            "Building_3": {"energy_simulation": "building_3.csv"},
        }
    }

    # Partial profile_map assigns unmapped buildings cleanly without eager pop bug
    relabeled = ml_svc._relabel_schema_buildings(
        schema,
        ["Alpha", "Beta", "Gamma"],
        profile_map={"Beta": "Building_1"},
    )
    assert relabeled["buildings"]["Alpha"]["energy_simulation"] == "building_2.csv"
    assert relabeled["buildings"]["Beta"]["energy_simulation"] == "building_1.csv"
    assert relabeled["buildings"]["Gamma"]["energy_simulation"] == "building_3.csv"

    # Empty, duplicate, or blank building names rejected
    with pytest.raises(ValueError, match="non-empty list"):
        ml_svc._relabel_schema_buildings(schema, [])
    with pytest.raises(ValueError, match="unique"):
        ml_svc._relabel_schema_buildings(schema, ["Alpha", "Alpha"])
    with pytest.raises(ValueError, match="non-empty strings"):
        ml_svc._relabel_schema_buildings(schema, ["  "])

    # Duplicate profile assignment rejected
    with pytest.raises(ValueError, match="same dataset profile"):
        ml_svc._relabel_schema_buildings(
            schema,
            ["Alpha", "Beta"],
            profile_map={"Alpha": "Building_1", "Beta": "Building_1"},
        )

    # Building_main cannot be selected through profile_map
    with pytest.raises(ValueError, match="unknown dataset profile"):
        ml_svc._relabel_schema_buildings(
            schema,
            ["Alpha"],
            profile_map={"Alpha": "Building_main"},
        )


def test_metalearn_dt_hours_and_label_reject_zero_negative_and_bool() -> None:
    for bad in (0, -900, True, False):
        with pytest.raises(ValueError, match="seconds_per_time_step"):
            ml_svc._dt_hours(bad)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="seconds_per_time_step"):
            ml_svc._time_step_label(1, bad)  # type: ignore[arg-type]

    assert ml_svc._dt_hours(900) == 0.25
    assert ml_svc._time_step_label(1, 900) == "00:15"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_episodes": 0},
        {"max_episodes": -2},
        {"max_episodes": True},
        {"episode_time_steps": 0},
        {"seconds_per_time_step": 0},
        {"grid_nominal_power": 0.0},
        {"grid_nominal_power": float("nan")},
        {"time_limit": float("inf")},
        {"time_limit": -5.0},
        {"mip_gap": -0.01},
        {"mip_gap": float("nan")},
        {"simulation_start_time_step": 10, "simulation_end_time_step": 5},
        {"random_seed": True},
        {"random_seed": -1},
    ],
)
def test_metalearn_run_validates_numeric_parameters_before_execution(
    kwargs: dict[str, Any],
) -> None:
    with pytest.raises(ValueError):
        ml_svc.run_metalearn_aggregator(
            dataset_name="metalearn_data_15",
            buildings=["Office A"],
            **kwargs,
        )


def test_metalearn_run_uses_last_solved_episode_when_trailing_episode_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ds_dir = tmp_path / "mini_ds"
    ds_dir.mkdir()
    (ds_dir / "schema.json").write_text(
        json.dumps({"buildings": {"Building_1": {"type": "metalearn.Building"}}}),
        encoding="utf-8",
    )
    monkeypatch.setattr(ml_svc, "METALEARN_DATA_ROOT", tmp_path)

    class _FakeStorage:
        capacity = 10.0
        depth_of_discharge = 0.8

    class _FakeBuilding:
        name = "Office A"
        electrical_storage = _FakeStorage()

    class _FakeEnv:
        get_max_episodes = 2
        buildings = [_FakeBuilding()]

        def __init__(self, *_a: Any, **_kw: Any) -> None:
            pass

        def reset(self) -> None:
            pass

    class _SolvedResult:
        solved = True
        status_name = "OPTIMAL"
        objective = 1.5
        mip_gap = 0.0
        variables = {
            "aggregator_grid": {
                "energy_import": np.array([1.0, 2.0]),
                "energy_export": np.array([0.0, 0.5]),
            },
            "buildings": {
                "Office A": {
                    "grid": {
                        "energy_import": np.array([1.0, 2.0]),
                        "energy_export": np.array([0.0, 0.5]),
                    },
                    "electrical_storage": {"soe": np.array([4.0, 6.0])},
                    "prosumer_buy_electricity_pricing": np.array([0.30, 0.30]),
                    "prosumer_sell_electricity_pricing": np.array([0.10, 0.10]),
                    "day_ahead_electricity_pricing": np.array([0.20, 0.20]),
                }
            },
        }

    class _FailedResult:
        solved = False
        status_name = "INFEASIBLE"
        objective = None
        mip_gap = None
        variables: dict[str, Any] = {}

    episode_df = pd.DataFrame(
        [
            {
                "level": "aggregator",
                "time_step": 0,
                "aggregator_energy_import": 1.0,
                "aggregator_energy_export": 0.0,
                "building_name": None,
                "solar_generation": np.nan,
                "non_shiftable_load_electricity_consumption": np.nan,
                "day_ahead_electricity_pricing": 0.20,
                "day_ahead_electrical_storage_soc": np.nan,
                "energy_import": np.nan,
                "energy_export": np.nan,
                "electrical_storage_charge": np.nan,
                "electrical_storage_discharge": np.nan,
            },
            {
                "level": "building",
                "time_step": 0,
                "aggregator_energy_import": np.nan,
                "aggregator_energy_export": np.nan,
                "building_name": "Office A",
                "solar_generation": 0.5,
                "non_shiftable_load_electricity_consumption": 1.5,
                "day_ahead_electricity_pricing": 0.20,
                "day_ahead_electrical_storage_soc": 0.5,
                "energy_import": 1.0,
                "energy_export": 0.0,
                "electrical_storage_charge": 0.0,
                "electrical_storage_discharge": 0.0,
            },
        ]
    )

    call_count = 0

    class _FakeAgent:
        def __init__(self, _env: Any, settings: Any) -> None:
            self.episode_info = episode_df

        def predict(self, mode: str) -> dict[str, Any]:
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                return {"aggregator": _SolvedResult()}
            return {"aggregator": _FailedResult()}

    monkeypatch.setattr(ml_svc, "MetaLearnEnv", _FakeEnv)
    monkeypatch.setattr(ml_svc, "DayAheadAgent", _FakeAgent)

    payload = ml_svc.run_metalearn_aggregator(
        dataset_name="mini_ds",
        buildings=["Office A"],
        max_episodes=2,
    )
    assert payload["solverStatus"]["status_name"] == "OPTIMAL"
    assert payload["solverStatus"]["objective"] == 1.5
    assert "1 failed" in payload["rawOutput"]
    assert (
        payload["perAlgorithm"]["metalearn_gurobi_aggregator"]["status"] == "feasible"
    )
    assert payload["solverEvidence"]["objective_decomposition"]["total"] == 1.5


def test_metalearn_extract_solver_evidence_rejects_empty_and_non_finite() -> None:
    class _BadResult:
        objective = 1.0
        variables = {
            "aggregator_grid": {
                "energy_import": np.array([]),
                "energy_export": np.array([0.0]),
            },
            "buildings": {
                "B1": {
                    "grid": {
                        "energy_import": np.array([1.0]),
                        "energy_export": np.array([0.0]),
                    },
                    "electrical_storage": {"soe": np.array([2.0])},
                    "prosumer_buy_electricity_pricing": np.array([0.3]),
                    "prosumer_sell_electricity_pricing": np.array([0.1]),
                    "day_ahead_electricity_pricing": np.array([0.2]),
                }
            },
        }

    with pytest.raises(ValueError, match="must not be empty"):
        ml_svc._extract_solver_evidence(
            aggregator_result=_BadResult(),
            building_bounds={"B1": {"min_soe": 1.0, "max_soe": 5.0}},
            aggregator_grid_max_energy=10.0,
            objectives=[1.0],
        )

    _BadResult.variables["aggregator_grid"]["energy_import"] = np.array([float("nan")])
    with pytest.raises(ValueError, match="non-finite"):
        ml_svc._extract_solver_evidence(
            aggregator_result=_BadResult(),
            building_bounds={"B1": {"min_soe": 1.0, "max_soe": 5.0}},
            aggregator_grid_max_energy=10.0,
            objectives=[1.0],
        )


def test_metalearn_build_experiment_results_sanitizes_non_finite_values() -> None:
    class _FakeSettings:
        prosumer_retail_import_price = 0.05
        prosumer_retail_export_price = 0.02

    df = pd.DataFrame(
        [
            {
                "level": "aggregator",
                "time_step": 0,
                "aggregator_energy_import": float("nan"),
                "aggregator_energy_export": float("inf"),
                "building_name": None,
                "solar_generation": np.nan,
                "non_shiftable_load_electricity_consumption": np.nan,
                "day_ahead_electricity_pricing": float("inf"),
                "day_ahead_electrical_storage_soc": np.nan,
                "energy_import": np.nan,
                "energy_export": np.nan,
                "electrical_storage_charge": np.nan,
                "electrical_storage_discharge": np.nan,
            },
            {
                "level": "building",
                "time_step": 0,
                "aggregator_energy_import": np.nan,
                "aggregator_energy_export": np.nan,
                "building_name": "Office A",
                "solar_generation": float("nan"),
                "non_shiftable_load_electricity_consumption": 2.0,
                "day_ahead_electricity_pricing": float("nan"),
                "day_ahead_electrical_storage_soc": float("inf"),
                "energy_import": 2.0,
                "energy_export": float("-inf"),
                "electrical_storage_charge": float("nan"),
                "electrical_storage_discharge": 0.0,
            },
        ]
    )

    payload = ml_svc._build_experiment_results(
        df,
        objectives=[2.5],
        errors=[],
        buildings=["Office A"],
        seconds_per_time_step=900,
        agent_settings=_FakeSettings(),  # type: ignore[arg-type]
    )

    # Every emitted metric and chart float must be strictly JSON-finite
    for key, val in payload["metrics"].items():
        assert math.isfinite(val), f"Non-finite metric {key}={val!r}"
    for point in payload["aggregatorChartData"]:
        for key, val in point.items():
            if isinstance(val, float):
                assert math.isfinite(val), f"Non-finite agg chart {key}={val!r}"
    row = payload["buildingChartData"]["Office A"][0]
    assert row["soc"] is None  # Inf SoC mapped to None instead of JSON Infinity!
    assert math.isfinite(row["netLoad"])

    # It has no hours in the columns of the aggregator's file.
    assert result_rows(payload) == payload["chartData"]


# ===========================================================================
# 3. demo_seeder hardening tests
# ===========================================================================


class _ScalarResult:
    def __init__(self, value: Any) -> None:
        self._value = value

    def scalar_one_or_none(self) -> Any:
        return self._value


class _FakeAsyncSession:
    """In-memory async session stub for standalone idempotency & rollback tests."""

    def __init__(self) -> None:
        self.users: list[User] = []
        self.environments: list[Environment] = []
        self.buildings: list[Building] = []
        self.assets: list[Asset] = []
        self._next_id = 1
        self.committed = 0
        self.rolled_back = 0
        self.delete_count = 0
        self.fail_first_user_flush_with_integrity = False

    def add(self, obj: Any) -> None:
        if getattr(obj, "id", None) is None:
            obj.id = self._next_id
            self._next_id += 1
        if isinstance(obj, User):
            self.users.append(obj)
        elif isinstance(obj, Environment):
            self.environments.append(obj)
        elif isinstance(obj, Building):
            self.buildings.append(obj)
        elif isinstance(obj, Asset):
            self.assets.append(obj)

    @asynccontextmanager
    async def begin_nested(self) -> Any:
        snapshot_users = list(self.users)
        try:
            yield
        except Exception:
            self.users = snapshot_users
            raise

    async def flush(self) -> None:
        if self.fail_first_user_flush_with_integrity and self.users:
            self.fail_first_user_flush_with_integrity = False
            # Simulate a concurrent worker inserting the demo user first
            existing = User(
                id=999,
                email=demo_seeder._DEMO_USER_EMAIL,
                password_hash="existing-hash",
                name=demo_seeder._DEMO_USER_NAME,
            )
            raise _InjectExistingUserIntegrityError(existing)

    async def commit(self) -> None:
        self.committed += 1

    async def rollback(self) -> None:
        self.rolled_back += 1

    async def execute(self, stmt: Any) -> _ScalarResult:
        sql = str(stmt)
        if sql.startswith("DELETE FROM assets"):
            self.delete_count += 1
            compiled = stmt.compile()
            env_id = next(iter(compiled.params.values()))
            self.assets = [a for a in self.assets if a.environment_id != env_id]
            return _ScalarResult(None)

        compiled = stmt.compile()
        params = list(compiled.params.values())
        if "FROM users" in sql:
            email = params[0]
            match = next((u for u in self.users if u.email == email), None)
            return _ScalarResult(match)
        if "FROM environments" in sql:
            name, user_id = params[0], params[1]
            matches = sorted(
                (
                    e
                    for e in self.environments
                    if e.name == name and e.user_id == user_id
                ),
                key=lambda e: e.id,
            )
            return _ScalarResult(matches[0] if matches else None)
        if "FROM buildings" in sql:
            env_id = params[0]
            if "buildings.name =" in sql:
                bname = params[1]
                matches = sorted(
                    (
                        b
                        for b in self.buildings
                        if b.environment_id == env_id and b.name == bname
                    ),
                    key=lambda b: b.id,
                )
            else:
                matches = sorted(
                    (b for b in self.buildings if b.environment_id == env_id),
                    key=lambda b: b.id,
                )
            return _ScalarResult(matches[0] if matches else None)
        raise AssertionError(f"Unexpected statement: {sql}")


class _InjectExistingUserIntegrityError(IntegrityError):
    def __init__(self, existing: User) -> None:
        super().__init__("INSERT INTO users", {}, Exception("duplicate key"))
        self.existing = existing


@pytest.mark.asyncio
async def test_demo_seeder_preserves_credentials_and_is_idempotent() -> None:
    db = _FakeAsyncSession()

    await demo_seeder.update_demo_configs(db)  # type: ignore[arg-type]
    assert len(db.users) == 1
    assert db.users[0].email == "demo@digires.eu"
    assert verify_password("demo1234", db.users[0].password_hash)
    assert len(db.environments) == len(demo_seeder.DEMO_SITE_CONFIGS)
    assert len(db.buildings) == len(demo_seeder.DEMO_SITE_CONFIGS)
    initial_asset_count = len(db.assets)
    assert initial_asset_count == 9
    assert db.committed == 1
    assert db.rolled_back == 0

    # Running again must update in-place with zero duplicates
    await demo_seeder.update_demo_configs(db)  # type: ignore[arg-type]
    assert len(db.users) == 1
    assert len(db.environments) == len(demo_seeder.DEMO_SITE_CONFIGS)
    assert len(db.buildings) == len(demo_seeder.DEMO_SITE_CONFIGS)
    assert len(db.assets) == initial_asset_count
    assert db.committed == 2

    # Individual households are also idempotent
    first = await demo_seeder.seed_individual_households(db)  # type: ignore[arg-type]
    second = await demo_seeder.seed_individual_households(db)  # type: ignore[arg-type]
    assert first == second
    assert len(first) == 3
    assert len(db.environments) == len(demo_seeder.DEMO_SITE_CONFIGS) + 3


@pytest.mark.asyncio
async def test_demo_seeder_recovers_from_concurrent_user_creation_integrity_error() -> (
    None
):
    class _RaceSession(_FakeAsyncSession):
        @asynccontextmanager
        async def begin_nested(self) -> Any:
            snapshot_users = list(self.users)
            try:
                yield
            except _InjectExistingUserIntegrityError as exc:
                self.users = snapshot_users + [exc.existing]
                raise

    db = _RaceSession()
    db.fail_first_user_flush_with_integrity = True

    user = await demo_seeder._get_or_create_demo_user(db)  # type: ignore[arg-type]
    assert user.id == 999
    assert user.email == "demo@digires.eu"


@pytest.mark.asyncio
async def test_demo_seeder_replace_assets_validates_before_delete_and_allows_none_storage() -> (
    None
):
    db = _FakeAsyncSession()
    created = await demo_seeder._replace_assets(
        db,  # type: ignore[arg-type]
        environment_id=1,
        building_id=1,
        asset_cfgs=[
            {
                "name": "PV",
                "asset_type": "SOLAR_PV",
                "capacity_kw": 10.0,
                "capacity_kwh": None,
            }
        ],
    )
    assert len(created) == 1
    assert created[0].storage_kwh is None
    assert db.delete_count == 1

    # Invalid asset config must raise BEFORE deleting existing assets
    with pytest.raises(ValueError, match="capacity_kw"):
        await demo_seeder._replace_assets(
            db,  # type: ignore[arg-type]
            environment_id=1,
            building_id=1,
            asset_cfgs=[
                {"name": "Valid", "asset_type": "SOLAR_PV", "capacity_kw": 5.0},
                {
                    "name": "Broken",
                    "asset_type": "SOLAR_PV",
                    "capacity_kw": float("nan"),
                },
            ],
        )
    assert db.delete_count == 1  # Existing assets were NOT deleted!
    assert len(db.assets) == 1


@pytest.mark.asyncio
async def test_demo_seeder_rolls_back_on_commit_error() -> None:
    class _FailingCommitSession(_FakeAsyncSession):
        async def commit(self) -> None:
            raise RuntimeError("simulated DB commit failure")

    db = _FailingCommitSession()
    with pytest.raises(RuntimeError, match="simulated DB commit failure"):
        await demo_seeder.update_demo_configs(db)  # type: ignore[arg-type]
    assert db.rolled_back == 1


@pytest.mark.parametrize(
    "mutator",
    [
        lambda c: c.update({"latitude": float("nan")}),
        lambda c: c.update({"latitude": 91.0}),
        lambda c: c.update({"longitude": float("inf")}),
        lambda c: c.update({"longitude": -181.0}),
        lambda c: c.update({"name": "   "}),
        lambda c: c["building"].update({"floor_area_m2": 0.0}),
        lambda c: c["building"].update({"floor_area_m2": True}),
        lambda c: c["building"].update({"num_floors": 0}),
        lambda c: c["building"].update({"num_floors": True}),
        lambda c: c["building"].update({"construction_year": 1500}),
        lambda c: c["assets"][0].update({"capacity_kw": -1.0}),
        lambda c: c["assets"][0].update({"capacity_kwh": float("inf")}),
    ],
)
def test_demo_seeder_validate_site_config_rejects_bad_values(mutator: Any) -> None:
    sample = json.loads(json.dumps(demo_seeder.DEMO_SITE_CONFIGS["innova"]))
    mutator(sample)
    with pytest.raises(ValueError):
        demo_seeder._validate_site_config(sample)
