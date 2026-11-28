"""Innova day-ahead M1 forecast runs (``innova_m1_tide``).

Ported from ioe-digires ``backend/app/services/innova_m1_service.py`` (the user's own repo). The engine
(``ezcross_engine.forecasting.innova_m1``, vendored from Korea via ioe-digires) re-applies the per-day 09:00 D-1
gate; inputs are read in place from the ioe-digires checkout (``IOE_DIGIRES_DIR``) instead of a Site API.

The Korea checkpoints trained on 2024 (``model_A_hp2_L{L}[_shift][_w]_sSEED.pt``) live in
``<IOE_DIGIRES_DIR>/backend/model-artifacts/innova-m1/initial``. A run pins one checkpoint combo (lookback, 40 h/25 h output,
weighted/mean weather, seed; default L=96, 40 h, weighted, seed 43). Inference only.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd
from ezcross_engine.forecasting import innova_m1 as m1
from ezcross_engine.forecasting import innova_m1_data
from ezcross_engine.forecasting.catalog import INNOVA_M1_MODEL_ID as MODEL_ID
from ezcross_engine.forecasting.metrics import (
    BOOTSTRAP_BLOCK_DAYS,
    baseline_comparison,
    point_metrics,
)

from app.core.config import settings

TZ = "Europe/Amsterdam"
GATE_LEAD_HOURS = (
    15  # 09:00 local D-1 is 15 h before D 00:00, for the 40 h and the 25 h checkpoints
)
BASELINE_COLUMN = "Nominatie [kWh]"
# The task's own dataset must carry the same Innova load: median relative difference allowed per hour.
DATASET_MATCH_TOLERANCE = 0.01


def m1_paths() -> innova_m1_data.InnovaM1Paths:
    """Checkpoint, data and reference locations inside the configured ``IOE_DIGIRES_DIR`` (read-only)."""
    return innova_m1_data.InnovaM1Paths.from_ioe_dir(settings.IOE_DIGIRES_DIR)


def _require_int(label: str, raw: Any) -> int:
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
        raise ValueError(f"Innova M1 {label} must be an integer, got {raw!r}")
    try:
        number = float(raw)
    except ValueError as exc:
        raise ValueError(f"Innova M1 {label} must be an integer, got {raw!r}") from exc
    if not number.is_integer():
        raise ValueError(f"Innova M1 {label} must be an integer, got {raw!r}")
    return int(number)


def parse_run_choice(raw: Mapping[str, Any] | None) -> dict[str, Any]:
    """Checkpoint combo from the task's M1 ``model_params``; absent keys take the Korea default.

    An *explicit* value outside the allowed options raises ``ValueError`` (the task path maps it to 422):
    a run never silently loads another checkpoint than the one asked for.
    """
    raw = raw or {}
    lookback_hours = (
        _require_int("lookback_hours", raw["lookback_hours"])
        if raw.get("lookback_hours") is not None
        else m1.DEFAULT_LOOKBACK_HOURS
    )
    if lookback_hours not in m1.LOOKBACK_HOURS:
        raise ValueError(
            f"Innova M1 lookback_hours must be one of {list(m1.LOOKBACK_HOURS)}, got {lookback_hours}"
        )
    output_hours = (
        _require_int("output_hours", raw["output_hours"])
        if raw.get("output_hours") is not None
        else m1.DEFAULT_OUTPUT_HOURS
    )
    if output_hours not in m1.OUTPUT_HOURS:
        raise ValueError(
            f"Innova M1 output_hours must be one of {list(m1.OUTPUT_HOURS)}, got {output_hours}"
        )
    aggregation = raw.get("weather_aggregation")
    if aggregation is None:
        weighted = m1.DEFAULT_WEIGHTED
    elif aggregation in ("weighted", "mean"):
        weighted = aggregation == "weighted"
    else:
        raise ValueError(
            f"Innova M1 weather_aggregation must be 'weighted' or 'mean', got {aggregation!r}"
        )
    seed = (
        _require_int("seed", raw["seed"])
        if raw.get("seed") is not None
        else m1.DEFAULT_SEED
    )
    return {
        "lookback_hours": lookback_hours,
        "output_hours": output_hours,
        "weighted": weighted,
        "seed": seed,
    }


def parse_weather_source(raw: Any) -> str:
    """Day-D weather the run delivers: ``mix`` (default), ``ec18`` or ``d2icon``; anything else is an error."""
    if raw is None:
        return "mix"
    if raw not in m1.WEATHER_SOURCES:
        raise ValueError(
            f"Innova M1 weather_source must be one of {list(m1.WEATHER_SOURCES)}, got {raw!r}"
        )
    return str(raw)


def resolve_checkpoint(raw: Mapping[str, Any] | None) -> m1.CheckpointChoice:
    """The installed checkpoint for the task's ``model_params``; ``ValueError`` / ``FileNotFoundError`` otherwise."""
    return m1.resolve_checkpoint(m1_paths().checkpoints, **parse_run_choice(raw))


def check_test_range(start: date | None, end: date | None) -> tuple[date, date]:
    """The delivery days of a run: required, and inside the days the 2024 checkpoints can be scored on."""
    if start is None or end is None:
        raise ValueError("Innova M1 needs a test range (test_start and test_end)")
    if start < m1.FIRST_DAY.date() or end > m1.LAST_DAY.date():
        raise ValueError(
            f"Innova M1 delivery days must lie in {m1.FIRST_DAY.date()}..{m1.LAST_DAY.date()} "
            "(models trained on 2024)"
        )
    return start, end


def check_dataset(
    frame: pd.DataFrame,
    dataset_path: str | Path,
    *,
    time_column: str,
    target_column: str,
    start: date,
    end: date,
) -> None:
    """Fail unless the task's dataset carries the Innova load the checkpoints are scored on.

    M1 reads its inputs from the installed Innova files, not from the dataset; without this check a task bound
    to another building would silently report Innova scores. The dataset's target must match the portfolio
    realisatie on the test days (dataset timestamps are the local clock, like ``DateTime_local``).
    """
    data = pd.read_csv(dataset_path, usecols=[time_column, target_column])
    data[time_column] = pd.to_datetime(data[time_column], errors="coerce")
    data = data.dropna().drop_duplicates(time_column).set_index(time_column)
    days = frame["DateTime_local"].dt.floor("D")
    wanted = frame[(days >= pd.Timestamp(start)) & (days <= pd.Timestamp(end))]
    wanted = wanted.drop_duplicates("DateTime_local").set_index("DateTime_local")
    joined = wanted[["realisatie_kWh"]].join(data[target_column], how="inner")
    if len(joined) < 0.9 * len(wanted):
        raise ValueError(
            f"Dataset column '{target_column}' covers {len(joined)} of the {len(wanted)} hours of "
            f"{start}..{end}: Innova M1 forecasts the Innova portfolio load, scored on its own hours"
        )
    target = pd.to_numeric(joined[target_column], errors="coerce")
    relative = (joined["realisatie_kWh"] - target).abs() / joined[
        "realisatie_kWh"
    ].abs()
    if float(relative.median()) > DATASET_MATCH_TOLERANCE:
        raise ValueError(
            f"Dataset column '{target_column}' is not the Innova portfolio load on {start}..{end} "
            f"(median difference {float(relative.median()):.1%}, local clock): "
            "Innova M1 only forecasts that series"
        )


def _local_iso(ts_utc: pd.Series) -> list[str]:
    return [
        t.isoformat()
        for t in pd.DatetimeIndex(ts_utc).tz_localize("UTC").tz_convert(TZ)
    ]


def _rounded(metrics: Mapping[str, float]) -> dict[str, float]:
    return {k: round(float(v), 4) for k, v in metrics.items()}


def _forecast_windows(horizon: pd.DataFrame) -> list[dict[str, Any]]:
    """One issued forecast per delivery day: output window from the checkpoint, day-D hours scored."""
    stamps = _local_iso(horizon["ts_utc"])
    windows: dict[pd.Timestamp, dict[str, Any]] = {}
    for i, r in enumerate(horizon.itertuples(index=False)):
        day = pd.Timestamp(r.day)
        w = windows.get(day)
        if w is None:
            gate_local = (day - pd.Timedelta(hours=GATE_LEAD_HOURS)).tz_localize(TZ)
            w = windows[day] = {
                "day": str(day.date()),
                "issued_at": gate_local.isoformat(),
                "horizon_hours": int((horizon["day"] == r.day).sum()),
                "rows": [],
            }
        actual = r.realisatie_kWh
        w["rows"].append(
            {
                "timestamp": stamps[i],
                "forecasted": round(float(r.d1_mix), 2),
                "p10": None,
                "p90": None,
                "actual": None if pd.isna(actual) else round(float(actual), 2),
                "scored": bool(r.scored),
            }
        )
    return list(windows.values())


def results_payload(
    out: pd.DataFrame,
    horizon: pd.DataFrame,
    stats: dict[str, Any],
    duration_sec: float,
    *,
    choice: m1.CheckpointChoice,
    weather_source: str,
    primary_metric: str,
) -> dict[str, Any]:
    """Experiment results in the forecasting results contract plus the M1 protocol.

    ``baselineComparison`` / ``effective_config.baseline`` come from the engine's ``baseline_comparison``
    (Nominatie scored on the same hours, weekly moving-block bootstrap), like every other forecast run.
    """
    out = out.reset_index()
    actual, pred, nom = out["realisatie_kWh"], out["d1_mix"], out["nominatie_kWh"]
    scores = _rounded(point_metrics(actual.tolist(), pred.tolist()))
    metrics = {k: scores[k] for k in ("mae", "rmse", "smape") if k in scores}
    comparison = baseline_comparison(
        actual.tolist(),
        pred.tolist(),
        nom.tolist(),
        block_rows=BOOTSTRAP_BLOCK_DAYS * 24,
    )
    if comparison is not None:
        comparison["column"] = BASELINE_COLUMN
    stamps = _local_iso(out["ts_utc"])
    first_day = out["DateTime_local"].dt.floor("D").iloc[0]
    output_hours = choice.output_hours
    rows = []
    for i, r in out.iterrows():
        f, a = round(float(r["d1_mix"]), 2), round(float(r["realisatie_kWh"]), 2)
        local = r["DateTime_local"]
        gate_local = local.floor("D") - pd.Timedelta(hours=GATE_LEAD_HOURS)
        rows.append(
            {
                "timestamp": stamps[i],
                "validTime": stamps[i],
                "t": local.strftime("%a %d %b %H:00"),
                "day": int((local.floor("D") - first_day).days) + 1,
                "hour": int(local.hour),
                "actual": a,
                "forecasted": f,
                "forecast": f,
                "error": round(f - a, 2),
                "absoluteError": round(abs(f - a), 2),
                "baseline": round(float(r["nominatie_kWh"]), 2),
                "forecast_ec18": round(float(r["d1_ec18"]), 2),
                "forecast_d2icon": round(float(r["d1_d2icon"]), 2),
                "issuedAt": gate_local.tz_localize(TZ).isoformat(),
                "targetRole": "electric_demand",
                "modelName": m1.MODEL_NAME,
                "modelId": MODEL_ID,
                "algorithmId": MODEL_ID,
            }
        )
    days = out["DateTime_local"].dt.floor("D")
    choice_params = {
        "lookback_hours": choice.lookback_hours,
        "output_hours": output_hours,
        "weather_aggregation": choice.weather_aggregation,
        "seed": choice.seed,
    }
    # Names what the run used, so a result (and the agent's answer) can cite the weather source and checkpoint.
    protocol = m1.protocol_for(choice, weather_source=weather_source)
    protocol.update(
        {
            "weather_source": weather_source,
            "weather_source_label": m1.WEATHER_SOURCE_LABELS[weather_source],
            "gate_safe_weather": "supplied by the model: every forecast member issued before 09:00 D-1",
            "model": stats["model_label"],
            "checkpoint": choice.filename,
            "cfg_name": choice.cfg_name,
            "ec18_days": stats["ec18_days"],
            "days": stats["days"],
            "icon_hours_from_ec18": stats["icon_hours_from_ec18"],
        }
    )
    horizon_label = (
        "00:00 D to 00:00 D+1 (day D scored)"
        if output_hours == 25
        else "09:00 D-1 to 24:00 D (day D scored)"
    )
    return {
        "metrics": metrics,
        "chartData": [
            {k: row[k] for k in ("t", "day", "actual", "forecasted")} for row in rows
        ],
        "forecastRows": rows,
        "forecastWindows": _forecast_windows(horizon),
        "rawOutput": (
            f"{m1.MODEL_NAME}: {days.nunique()} delivery days "
            f"({days.min().date()} to {days.max().date()}), {len(out)} hours, "
            f"{stats['model_label']}, day-D weather {m1.WEATHER_SOURCE_LABELS[weather_source]}, "
            f"inference {stats['inference_seconds']} s."
        ),
        "protocol": protocol,
        "forecastConfig": {
            "dataset": "innova_portfolio",
            "timeColumn": "timestamp",
            "targetColumn": "realisatie_kWh",
            "covariateColumns": [f"obs_{v}" for v in m1.VARS],
            "validationDays": int(days.nunique()),
            "validationWindowDays": int(days.nunique()),
            "rowsPerDay": 24,
            "sourceRowsPerDay": 24,
            "resolution": "60min",
            "resolutionMinutes": 60,
            "forecastHorizonSteps": output_hours,
            "forecastHorizonMinutes": output_hours * 60,
            "forecastHorizonLabel": horizon_label,
            "issueLeadHours": GATE_LEAD_HOURS,
            "modelType": "tide",
            "modelId": MODEL_ID,
            "modelName": m1.MODEL_NAME,
            "modelVersion": 1,
            "algorithmId": MODEL_ID,
            "requestedModelId": MODEL_ID,
            "targetRole": "electric_demand",
            "quantileLevels": [],
            "weatherSource": weather_source,
            "checkpoint": choice.filename,
            "modelParams": choice_params,
        },
        "split": {
            "mode": "time",
            "trainStart": "2024-01-01T00:00:00",
            "trainEnd": "2024-12-31T23:00:00 (Korea checkpoints, no updates)",
            "validationStart": stamps[0],
            "validationEnd": stamps[-1],
        },
        "perAlgorithm": {
            MODEL_ID: {
                "status": "completed",
                "model": MODEL_ID,
                "modelName": m1.MODEL_NAME,
                "modelVersion": 1,
                "modelId": MODEL_ID,
                "horizon": f"{output_hours} steps",
                "resolution": "60min",
                "targetColumn": "realisatie_kWh",
                "targetRole": "electric_demand",
                "kpis": metrics,
                "params": choice_params,
                "inferenceFallback": False,
            }
        },
        "baselineComparison": comparison,
        "effective_config": {
            "requested_model_id": MODEL_ID,
            "chosen_model_id": MODEL_ID,
            "candidate_model_id": MODEL_ID,
            "model_params": choice_params,
            "fallback_reason": None,
            "primary_metric": primary_metric,
            "horizon_steps": output_hours,
            "horizon_hours": output_hours,
            "issue_lead_hours": GATE_LEAD_HOURS,
            "validation_days": int(days.nunique()),
            "scores": scores,
            "baseline": comparison,
            "weather_source": weather_source,
            "checkpoint": choice.filename,
        },
        "durationSec": round(duration_sec, 1),
    }


def run(
    start: date,
    end: date,
    choice: m1.CheckpointChoice,
    log: Callable[[str], None],
    *,
    weather_source: str = "mix",
    accelerator: str = "cpu",
) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, Any]]:
    """Forecast delivery days start..end (inclusive) with one Korea 2024 checkpoint, inference only.

    Inputs are the installed Innova files; the engine applies the 09:00 D-1 gate to every day and fails the
    run if anything issued later would reach a forecast.
    """
    frame, ec18 = innova_m1_data.inputs(m1_paths().data, weighted=choice.weighted)
    days = pd.date_range(pd.Timestamp(start), pd.Timestamp(end), freq="D")
    return m1.run_backtest(
        frame,
        ec18,
        days,
        m1_paths().checkpoints,
        choice,
        accelerator=accelerator,
        log=log,
        weather_source=weather_source,
    )


def timed_run(
    start: date,
    end: date,
    choice: m1.CheckpointChoice,
    log: Callable[[str], None],
    *,
    weather_source: str,
    primary_metric: str,
) -> dict[str, Any]:
    """``run`` plus the results payload, with the wall time of both."""
    t0 = time.time()
    out, horizon, stats = run(start, end, choice, log, weather_source=weather_source)
    return results_payload(
        out,
        horizon,
        stats,
        time.time() - t0,
        choice=choice,
        weather_source=weather_source,
        primary_metric=primary_metric,
    )
