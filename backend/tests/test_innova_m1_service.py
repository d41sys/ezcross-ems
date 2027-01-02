"""Innova M1 (``innova_m1_tide``): run configuration, dataset binding, results and the January 2025 reference."""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta
from io import BytesIO
from pathlib import Path
from typing import Any

import pandas as pd
import pytest
from ezcross_engine.forecasting import innova_m1 as m1
from ezcross_engine.forecasting import innova_m1_data
from ezcross_engine.forecasting.catalog import INNOVA_M1_MODEL_ID
from ezcross_engine.forecasting.innova_m1_data import InnovaM1Paths
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.experiment import Experiment
from app.services import (
    experiment_runner,
    forecast_task_service,
    innova_m1_service,
    library_service,
)
from app.tasks.experiment_task import run_experiment_task


class _DummyResult:
    id = "celery-task-id"


# --- run configuration -----------------------------------------------------------------------------


def test_run_choice_defaults_to_koreas_reference_checkpoint() -> None:
    assert innova_m1_service.parse_run_choice(None) == {
        "lookback_hours": 96,
        "output_hours": 40,
        "weighted": True,
        "seed": 43,
    }


def test_run_choice_accepts_the_catalog_option_strings() -> None:
    choice = innova_m1_service.parse_run_choice(
        {
            "lookback_hours": "168",
            "output_hours": "25",
            "weather_aggregation": "mean",
            "seed": "46",
        }
    )
    assert choice == {
        "lookback_hours": 168,
        "output_hours": 25,
        "weighted": False,
        "seed": 46,
    }


@pytest.mark.parametrize(
    "raw",
    [
        {"lookback_hours": 100},
        {"lookback_hours": "ninety-six"},
        {"lookback_hours": 96.5},
        {"output_hours": 30},
        {"weather_aggregation": "median"},
        {"seed": True},
        {"seed": None, "output_hours": 41},
    ],
)
def test_run_choice_refuses_values_it_would_otherwise_have_to_replace(
    raw: dict[str, Any],
) -> None:
    with pytest.raises(ValueError, match="Innova M1"):
        innova_m1_service.parse_run_choice(raw)


def test_weather_source_defaults_to_mix_and_refuses_anything_else() -> None:
    assert innova_m1_service.parse_weather_source(None) == "mix"
    assert innova_m1_service.parse_weather_source("d2icon") == "d2icon"
    with pytest.raises(ValueError, match="weather_source"):
        innova_m1_service.parse_weather_source("observed")


def test_delivery_days_must_be_given_and_inside_the_scorable_period() -> None:
    assert innova_m1_service.check_test_range(date(2025, 1, 1), date(2025, 1, 31)) == (
        date(2025, 1, 1),
        date(2025, 1, 31),
    )
    with pytest.raises(ValueError, match="needs a test range"):
        innova_m1_service.check_test_range(None, None)
    with pytest.raises(ValueError, match="trained on 2024"):
        innova_m1_service.check_test_range(date(2024, 12, 31), date(2025, 1, 3))
    with pytest.raises(ValueError, match="trained on 2024"):
        innova_m1_service.check_test_range(date(2026, 8, 1), date(2026, 9, 1))


# --- dataset binding -------------------------------------------------------------------------------


def _portfolio_frame() -> pd.DataFrame:
    local = pd.date_range("2025-01-01", "2025-01-10 23:00", freq="h")
    load = 60_000 + 15_000 * pd.Series(
        [math.sin(2 * math.pi * t.hour / 24) for t in local]
    )
    return pd.DataFrame({"DateTime_local": local, "realisatie_kWh": load.to_numpy()})


def _dataset_csv(path: Path, values: pd.Series, local: pd.Series) -> Path:
    pd.DataFrame({"DateTime": local, "Realisatie [kWh]": values}).to_csv(
        path, index=False
    )
    return path


def _check(path: Path, frame: pd.DataFrame) -> None:
    innova_m1_service.check_dataset(
        frame,
        path,
        time_column="DateTime",
        target_column="Realisatie [kWh]",
        start=date(2025, 1, 2),
        end=date(2025, 1, 8),
    )


def test_a_dataset_carrying_the_innova_load_is_accepted(tmp_path: Path) -> None:
    frame = _portfolio_frame()
    # The uploaded series differs by sampling noise only (about 0.03 %).
    csv = _dataset_csv(
        tmp_path / "ok.csv",
        frame["realisatie_kWh"] * 1.0003,
        frame["DateTime_local"],
    )
    _check(csv, frame)


def test_a_dataset_of_another_building_is_refused(tmp_path: Path) -> None:
    frame = _portfolio_frame()
    csv = _dataset_csv(
        tmp_path / "other.csv", frame["realisatie_kWh"] * 0.4, frame["DateTime_local"]
    )
    with pytest.raises(ValueError, match="not the Innova portfolio load"):
        _check(csv, frame)


def test_a_dataset_on_the_wrong_clock_is_refused(tmp_path: Path) -> None:
    frame = _portfolio_frame()
    csv = _dataset_csv(
        tmp_path / "utc.csv",
        frame["realisatie_kWh"],
        frame["DateTime_local"] - pd.Timedelta(hours=1),
    )
    with pytest.raises(ValueError, match="not the Innova portfolio load"):
        _check(csv, frame)


def test_a_dataset_that_misses_the_test_days_is_refused(tmp_path: Path) -> None:
    frame = _portfolio_frame()
    head = frame[frame["DateTime_local"] < "2025-01-04"]
    csv = _dataset_csv(
        tmp_path / "short.csv", head["realisatie_kWh"], head["DateTime_local"]
    )
    with pytest.raises(ValueError, match="covers"):
        _check(csv, frame)


# --- results ---------------------------------------------------------------------------------------


def _synthetic_run(days: int = 14) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, Any]]:
    """A finished run on a made-up Innova series: model slightly better than Nominatie."""
    local = pd.date_range("2025-01-01", periods=days * 24, freq="h")
    ts = local - pd.Timedelta(hours=1)
    actual = pd.Series(
        [50_000 + 10_000 * math.sin(2 * math.pi * t.hour / 24) for t in local]
    )
    wobble = pd.Series([(-1) ** i * 400.0 for i in range(len(local))])
    out = pd.DataFrame(
        {
            "DateTime_local": local,
            "realisatie_kWh": actual.to_numpy(),
            "nominatie_kWh": (actual + 3 * wobble).to_numpy(),
            "d1_ec18": (actual + wobble).to_numpy(),
            "d1_d2icon": (actual - wobble).to_numpy(),
        },
        index=pd.Index(ts, name="ts_utc"),
    )
    out["d1_mix"] = (out["d1_ec18"] + out["d1_d2icon"]) / 2 + wobble.to_numpy() / 2
    # Each 40 h window: 15 hours before day D 00:00 (not scored) and the 24 scored hours.
    rows = []
    for day in pd.date_range("2025-01-01", periods=days, freq="D"):
        window = pd.date_range(day - pd.Timedelta(hours=15), periods=39, freq="h")
        for t in window:
            rows.append(
                {
                    "day": day,
                    "ts_utc": t - pd.Timedelta(hours=1),
                    "scored": bool(t >= day),
                    "d1_mix": 50_000.0,
                    "realisatie_kWh": 50_000.0,
                }
            )
    stats = {
        "ec18_days": days,
        "icon_hours_from_ec18": 0,
        "days": days,
        "inference_seconds": 1.0,
        "model_label": "TiDE hp2_L96_w seed 43 (Korea checkpoint trained on 2024, no updates)",
    }
    return out, pd.DataFrame(rows), stats


def _payload(weather_source: str = "mix") -> dict[str, Any]:
    out, horizon, stats = _synthetic_run()
    choice = m1.CheckpointChoice(96, 40, True, 43, "model_A_hp2_L96_w_s43")
    return innova_m1_service.results_payload(
        out,
        horizon,
        stats,
        2.0,
        choice=choice,
        weather_source=weather_source,
        primary_metric="mae",
    )


def test_results_report_the_nominatie_delta_with_its_block_bootstrap_ci() -> None:
    results = _payload()

    baseline = results["effective_config"]["baseline"]
    assert baseline == results["baselineComparison"]
    assert baseline["rows"] == 14 * 24
    assert baseline["model"]["mae"] < baseline["baseline"]["mae"]
    assert baseline["mae_delta"] == pytest.approx(
        baseline["model"]["mae"] - baseline["baseline"]["mae"], abs=1e-3
    )
    low, high = baseline["mae_delta_ci95"]
    assert low <= baseline["mae_delta"] <= high
    assert baseline["block_rows"] == 7 * 24
    assert baseline["column"] == "Nominatie [kWh]"
    # The runs list reads the same dict: the harness' post-check sees the delta and the CI.
    summary = forecast_task_service._baseline_summary(baseline)
    assert summary is not None
    assert tuple(summary["mae_delta_ci95"]) == (low, high)


def test_results_name_the_weather_source_checkpoint_and_gate() -> None:
    results = _payload("ec18")

    protocol = results["protocol"]
    assert protocol["weather_source"] == "ec18"
    assert protocol["checkpoint"] == "model_A_hp2_L96_w_s43.pt"
    assert protocol["issue"] == "09:00 Europe/Amsterdam on D-1"
    assert "ECMWF" in protocol["weather_day_d"]
    assert results["effective_config"]["issue_lead_hours"] == 15
    assert results["effective_config"]["model_params"]["seed"] == 43


def test_results_rows_are_local_hours_of_the_delivery_days_with_their_issue_time() -> (
    None
):
    results = _payload()

    rows = results["forecastRows"]
    assert len(rows) == 14 * 24
    assert rows[0]["timestamp"] == "2025-01-01T00:00:00+01:00"
    assert rows[0]["issuedAt"] == "2024-12-31T09:00:00+01:00"
    windows = results["forecastWindows"]
    assert len(windows) == 14
    assert windows[0]["issued_at"] == "2024-12-31T09:00:00+01:00"
    assert sum(r["scored"] for r in windows[0]["rows"]) == 24
    assert len(windows[0]["rows"]) == 39


def test_run_summary_carries_the_protocol_for_the_harness() -> None:
    exp = Experiment(
        id=1,
        name="m1",
        status="completed",
        forecast_run_config={"horizon_hours": 40},
        algorithm_ids=[INNOVA_M1_MODEL_ID],
        results=_payload("d2icon"),
    )
    summary = forecast_task_service._run_summary(exp)
    assert summary["protocol"]["weather_source"] == "d2icon"
    assert summary["protocol"]["checkpoint"].endswith(".pt")
    assert summary["baseline"] is not None


# --- task API --------------------------------------------------------------------------------------


@pytest.fixture
def m1_registry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """ioe-digires checkout with M1 checkpoints and data files in place (contents are never loaded here)."""
    ioe = tmp_path / "ioe-digires"
    paths = InnovaM1Paths.from_ioe_dir(ioe)
    paths.checkpoints.mkdir(parents=True)
    for name in (
        "model_A_hp2_L96_w_s43.pt",
        "model_A_hp2_L96_shift_w_s42.pt",
    ):
        (paths.checkpoints / name).write_bytes(b"w")
        (paths.checkpoints / f"{name}.ckpt").write_bytes(b"c")
    for name in (
        *innova_m1_data.REQUIRED_FILES,
        f"{innova_m1_data.ICON_DIR}/x.parquet",
    ):
        target = paths.data / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"x")
    monkeypatch.setattr(settings, "IOE_DIGIRES_DIR", ioe)
    return ioe


@pytest.fixture
def upload_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(library_service, "UPLOAD_DIR", tmp_path)
    monkeypatch.setattr(forecast_task_service, "UPLOAD_DIR", tmp_path)
    monkeypatch.setattr(experiment_runner, "UPLOAD_DIR", tmp_path)
    return tmp_path


@pytest.fixture
def queued_runs(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    queued: list[int] = []

    def _delay(experiment_id: int) -> _DummyResult:
        queued.append(experiment_id)
        return _DummyResult()

    monkeypatch.setattr(run_experiment_task, "delay", _delay)
    return queued


def _csv_bytes() -> bytes:
    start = datetime(2025, 1, 1)
    lines = ["DateTime,Realisatie [kWh],Nominatie [kWh],temp_c"]
    for i in range(10 * 24):
        ts = start + timedelta(hours=i)
        load = 60_000 + 15_000 * math.sin(2 * math.pi * (i % 24) / 24)
        lines.append(f"{ts:%Y-%m-%d %H:%M:%S},{load:.1f},{load * 1.02:.1f},5")
    return "\n".join(lines).encode()


async def _create_task(
    client: AsyncClient,
    advanced_config: dict[str, Any],
    covariates: list[str] | None = None,
    forecast_type: str = "electric_demand",
) -> int:
    workspaces = await client.get("/api/v1/workspaces")
    workspace_id = workspaces.json()[0]["id"]
    upload = await client.post(
        "/api/v1/library/datasets",
        headers={"X-Workspace-ID": str(workspace_id)},
        data={"name": "Innova CSV", "file_type": "CSV", "category": "DEMAND"},
        files={"file": ("innova.csv", BytesIO(_csv_bytes()), "text/csv")},
    )
    assert upload.status_code == 201, upload.text
    task = await client.post(
        "/api/v1/forecast-tasks",
        json={
            "name": "Innova M1",
            "forecast_type": forecast_type,
            "dataset_id": upload.json()["id"],
            "target_column": "Realisatie [kWh]",
            "timestamp_column": "DateTime",
            "selected_covariates": covariates or [],
            "model_id": INNOVA_M1_MODEL_ID,
            "advanced_config": advanced_config,
        },
    )
    assert task.status_code == 201, task.text
    return task.json()["id"]


RANGE = {"test_start": "2025-01-03", "test_end": "2025-01-05"}


@pytest.mark.asyncio
async def test_catalog_offers_m1_only_where_it_can_run(
    auth_client: AsyncClient, m1_registry: Path
) -> None:
    resp = await auth_client.get(
        "/api/v1/forecast-tasks/model-catalog",
        params={"forecast_type": "electric_demand"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    models = {m["id"]: m for m in body["models"]}
    entry = models[INNOVA_M1_MODEL_ID]
    assert entry["available"] is True
    assert {
        (c["lookback_hours"], c["output_hours"], c["seed"])
        for c in entry["checkpoints"]
    } == {
        (96, 40, 43),
        (96, 25, 42),
    }
    assert entry["gate_safe_weather"]["milestone"] == "M1"
    assert INNOVA_M1_MODEL_ID not in body["auto"]["candidates"]


@pytest.mark.asyncio
async def test_catalog_says_why_m1_is_unavailable_without_its_files(
    auth_client: AsyncClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "IOE_DIGIRES_DIR", tmp_path)
    resp = await auth_client.get(
        "/api/v1/forecast-tasks/model-catalog",
        params={"forecast_type": "electric_demand"},
    )
    entry = next(m for m in resp.json()["models"] if m["id"] == INNOVA_M1_MODEL_ID)
    assert entry["available"] is False
    assert str(tmp_path) in entry["unavailable_reason"]
    assert "IOE_DIGIRES_DIR" in entry["unavailable_reason"]


@pytest.mark.asyncio
async def test_run_pins_checkpoint_weather_source_and_gate_on_the_experiment(
    auth_client: AsyncClient,
    db: AsyncSession,
    m1_registry: Path,
    upload_dir: Path,
    queued_runs: list[int],
) -> None:
    task_id = await _create_task(
        auth_client,
        {
            **RANGE,
            "weather_source": "ec18",
            "model_params": {
                INNOVA_M1_MODEL_ID: {"output_hours": 25, "seed": 42},
            },
            "timezone": "UTC",
        },
        covariates=["temp_c"],
    )

    run = await auth_client.post(f"/api/v1/forecast-tasks/{task_id}/run")

    assert run.status_code == 200, run.text
    exp = await db.get(Experiment, run.json()["experiment_id"])
    assert exp is not None
    config = exp.forecast_run_config
    assert exp.algorithm_ids == [INNOVA_M1_MODEL_ID]
    assert (config["horizon_hours"], config["issue_lead_hours"]) == (25, 15)
    assert config["weather_source"] == "ec18"
    assert config["checkpoint"] == "model_A_hp2_L96_shift_w_s42.pt"
    assert config["model_params"][INNOVA_M1_MODEL_ID] == {
        "lookback_hours": 96,
        "output_hours": 25,
        "weather_aggregation": "weighted",
        "seed": 42,
    }
    assert exp.validation_window_days == 3
    # The model brings its own weather: the selected covariate is reported, not an input.
    assert exp.covariate_columns == []
    assert config["ignored_covariates"] == ["temp_c"]
    assert config["issued_covariates"] is None
    assert queued_runs == [exp.id]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("advanced_config", "detail"),
    [
        ({}, "test range"),
        ({"test_start": "2024-12-30", "test_end": "2025-01-02"}, "trained on 2024"),
        ({**RANGE, "weather_source": "observed"}, "weather_source"),
        ({**RANGE, "model_params": {"lookback_hours": 100}}, "lookback_hours"),
        ({**RANGE, "model_params": {"output_hours": "30"}}, "output_hours"),
        ({**RANGE, "model_params": {"seed": 99}}, "seed 99"),
        ({**RANGE, "model_params": {"weather_aggregation": "mean"}}, "35-station"),
    ],
)
async def test_run_refuses_what_it_cannot_run_exactly(
    auth_client: AsyncClient,
    m1_registry: Path,
    upload_dir: Path,
    queued_runs: list[int],
    advanced_config: dict[str, Any],
    detail: str,
) -> None:
    task_id = await _create_task(auth_client, advanced_config)

    run = await auth_client.post(f"/api/v1/forecast-tasks/{task_id}/run")

    assert run.status_code == 422, run.text
    assert detail in run.json()["detail"]
    assert queued_runs == []


@pytest.mark.asyncio
async def test_run_is_refused_without_the_installed_files(
    auth_client: AsyncClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    upload_dir: Path,
    queued_runs: list[int],
) -> None:
    monkeypatch.setattr(settings, "IOE_DIGIRES_DIR", tmp_path / "empty")
    task_id = await _create_task(auth_client, RANGE)

    run = await auth_client.post(f"/api/v1/forecast-tasks/{task_id}/run")

    assert run.status_code == 422
    assert "unavailable" in run.json()["detail"]
    assert queued_runs == []


# --- January 2025 against Korea's reference (needs the 500 MB local install) -------------------------

LOCAL = InnovaM1Paths.from_ioe_dir(settings.IOE_DIGIRES_DIR)
REFERENCE = LOCAL.reference / "gate_safe_warm_w_s43.parquet"
INSTALLED = (
    not innova_m1_data.missing_files(LOCAL.data)
    and bool(m1.list_checkpoints(LOCAL.checkpoints))
    and REFERENCE.is_file()
)


@pytest.mark.skipif(
    not INSTALLED,
    reason=f"Innova M1 inputs not found under IOE_DIGIRES_DIR ({LOCAL.ioe_dir})",
)
@pytest.mark.slow
def test_first_january_days_match_koreas_seed_43_reference() -> None:
    choice = innova_m1_service.resolve_checkpoint({})

    out, _, _ = innova_m1_service.run(
        date(2025, 1, 1), date(2025, 1, 3), choice, lambda _: None
    )

    reference = pd.read_parquet(REFERENCE).reindex(out.index)
    korea = (reference["d1_ec18"] + reference["d1_d2icon"]) / 2
    assert len(out) == 72
    assert (out["d1_mix"] - korea).abs().max() < 0.08
