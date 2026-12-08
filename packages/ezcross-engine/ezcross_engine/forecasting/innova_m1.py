"""Innova day-ahead M1, inference only: Korea TiDE checkpoints trained on 2024
(``model_A_hp2_L{L}[_shift][_w]_sSEED.pt``, no updates; default ``hp2_L96_w`` seed 43),
09:00 D-1 gate (protocol ``d1``), day-D prediction = mean of the ECMWF-18Z-driven and the ICON-``previous_day2``-driven
forecast. The app never trains.

Vendored from ioe-digires ``packages/ezcross-engine/ezcross_engine/forecasting/innova_m1.py`` (the user's own repo),
which vendors the Korea research code (source of truth; numerics and darts/torch calls are copied, only paths/IO
are adapted):

  Korea:~/tsresearch/experiments/fairwx_09am.py            mtime 2026-10-07 03:34:45 +0900
      VARS, CAL, H, SHIFT, CFGS['hp2_L96_w' / 'hp2_L96_shift_w' / lookback sweep], _setup
  Korea:~/tsresearch/experiments/fairwx_gate_safe_eval.py  mtime 2026-10-07 19:23:42 +0900
      weather_sources (ec18, d2icon), protocols (d1), predict
  Korea:~/tsresearch/models.py                              mtime 2026-09-09 13:28:32 +0900
      generate_torch_kwargs

Korea's monthly warm chain saves predictions only, never its updated models: only the 2024 checkpoints exist.

IO adaptations:
  * Frame and ECMWF 18Z runs come from ``innova_m1_data.inputs`` (local files), not from a Site API.
  * Checkpoints are read from ``model_dir``; the chosen combo must match a file (no silent fallback).
  * Only the d1 protocol and the two weather sources of the M1 mix are kept.
  * Inference runs on CPU (``accelerator``) instead of CUDA.
  * One checkpoint per run (``CheckpointChoice``); ioe-digires' multi-seed mean, ``CFG``, ``PROTOCOL``,
    ``checkpoint_options`` and ``apply_weather_aggregation`` are not carried over.
Gate checks (``assert_gate_safe``) fail the run instead of silently leaking.
"""

from __future__ import annotations

import os
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from ezcross_engine.forecasting.catalog import INNOVA_M1_TEST_PERIOD

VARS = [
    "temperature_2m",
    "relative_humidity_2m",
    "wind_speed_10m",
    "wind_gusts_10m",
    "shortwave_radiation",
    "cloud_cover",
    "precipitation",
]
CAL = [
    "cal_hour_sin",
    "cal_hour_cos",
    "cal_dow_sin",
    "cal_dow_cos",
    "cal_holiday_weekend",
]
TRAIN_START = pd.Timestamp("2024-01-01")
TRAIN_END = pd.Timestamp("2024-12-31 22:00")  # local-year bound in UTC
H = 40  # covariate window after the origin (09:00 D-1 .. 23:00 D incl. 25 h DST day)
SHIFT = 15  # 09:00 local D-1 -> 00:00 local D is always 15 h
LOOKBACK_HOURS = (48, 96, 168, 240)
OUTPUT_HOURS = (40, 25)  # 40 = shift 0; 25 = output_chunk_shift=SHIFT
DEFAULT_LOOKBACK_HOURS = 96
DEFAULT_OUTPUT_HOURS = 40
DEFAULT_WEIGHTED = True
DEFAULT_SEED = 43  # seed 43 matches Korea's reference predictions
FIRST_DAY = pd.Timestamp(INNOVA_M1_TEST_PERIOD[0])
LAST_DAY = pd.Timestamp(INNOVA_M1_TEST_PERIOD[1])
WEATHER_KEYS = ("ec18", "d2icon")
WEATHER_SOURCES = ("mix", *WEATHER_KEYS)
WEATHER_SOURCE_LABELS = {
    "mix": "mean of ECMWF 18Z D-2 and ICON 48 h",
    "ec18": "ECMWF 18Z D-2 only",
    "d2icon": "ICON 48 h only",
}
WEATHER_DAY_D = {
    "mix": (
        "mean of two forecasts: ECMWF IFS 18Z D-2 (18-station mean) and ICON-Seamless "
        "previous_day2"
    ),
    "ec18": "ECMWF IFS 18Z D-2 (18-station mean) only",
    "d2icon": "ICON-Seamless previous_day2 only",
}
MODEL_NAME = "Innova M1 TiDE"
NO_CHECKPOINT_REASON = "no Korea checkpoint"
_CKPT_RE = re.compile(
    r"^model_A_hp2_L(?P<L>\d+)(?P<shift>_shift)?(?P<w>_w)?_s(?P<seed>\d+)(?:\.pt(?:\.ckpt)?)?$"
)


@dataclass(frozen=True)
class CheckpointChoice:
    """One Korea 2024 checkpoint the app can load (filename stem without ``.pt``)."""

    lookback_hours: int
    output_hours: int  # 40 (shift 0) or 25 (shift=SHIFT)
    weighted: bool
    seed: int
    stem: str

    @property
    def shift(self) -> int:
        return SHIFT if self.output_hours == 25 else 0

    @property
    def cfg_name(self) -> str:
        """Korea CFGS key, e.g. ``hp2_L96_w`` or ``hp2_L96_shift``."""
        parts = [f"hp2_L{self.lookback_hours}"]
        if self.shift:
            parts.append("shift")
        if self.weighted:
            parts.append("w")
        return "_".join(parts)

    @property
    def filename(self) -> str:
        return f"{self.stem}.pt"

    @property
    def weather_aggregation(self) -> str:
        return "weighted" if self.weighted else "mean"


def parse_checkpoint_name(name: str) -> CheckpointChoice | None:
    """Parse ``model_A_hp2_L96_w_s43.pt`` / stem into a choice, or None when not a known M1 file."""
    stem = name
    if stem.endswith(".pt.ckpt"):
        stem = stem[: -len(".pt.ckpt")]
    elif stem.endswith(".pt"):
        stem = stem[: -len(".pt")]
    match = _CKPT_RE.match(name) or _CKPT_RE.match(stem + ".pt") or _CKPT_RE.match(stem)
    if match is None:
        return None
    lookback = int(match.group("L"))
    if lookback not in LOOKBACK_HOURS:
        return None
    shift_on = match.group("shift") is not None
    output_hours = (H - SHIFT) if shift_on else H
    if output_hours not in OUTPUT_HOURS:
        return None
    return CheckpointChoice(
        lookback_hours=lookback,
        output_hours=output_hours,
        weighted=match.group("w") is not None,
        seed=int(match.group("seed")),
        stem=stem,
    )


def list_checkpoints(model_dir: str | Path) -> list[CheckpointChoice]:
    """Installed Korea checkpoints under ``model_dir`` (``.pt`` present)."""
    root = Path(model_dir)
    if not root.is_dir():
        return []
    found: dict[tuple[int, int, bool, int], CheckpointChoice] = {}
    for path in root.iterdir():
        if not path.is_file():
            continue
        name = path.name
        # Darts TiDE needs the ``.pt`` weights *and* the ``.pt.ckpt`` companion; orphan either side
        # is not loadable for inference.
        if not name.endswith(".pt") or name.endswith(".pt.ckpt"):
            continue
        ckpt = root / f"{name}.ckpt"
        if not ckpt.is_file():
            continue
        choice = parse_checkpoint_name(name)
        if choice is None:
            continue
        found[
            (choice.lookback_hours, choice.output_hours, choice.weighted, choice.seed)
        ] = choice
    return sorted(
        found.values(),
        key=lambda c: (c.output_hours, c.lookback_hours, not c.weighted, c.seed),
    )


def resolve_checkpoint(
    model_dir: str | Path,
    *,
    lookback_hours: int = DEFAULT_LOOKBACK_HOURS,
    output_hours: int = DEFAULT_OUTPUT_HOURS,
    weighted: bool = DEFAULT_WEIGHTED,
    seed: int = DEFAULT_SEED,
) -> CheckpointChoice:
    """Exact combo → installed file. Raises ``FileNotFoundError`` when absent (no silent fallback)."""
    want = (
        int(lookback_hours),
        int(output_hours),
        bool(weighted),
        int(seed),
    )
    for choice in list_checkpoints(model_dir):
        if (
            choice.lookback_hours,
            choice.output_hours,
            choice.weighted,
            choice.seed,
        ) == want:
            return choice
    raise FileNotFoundError(
        f"{NO_CHECKPOINT_REASON}: L={lookback_hours} h, {output_hours} h output, "
        f"{'P4-weighted' if weighted else '35-station mean'} weather, seed {seed}"
    )


def model_label(choice: CheckpointChoice) -> str:
    """Protocol wording for the checkpoint used, e.g. ``TiDE hp2_L96_w seed 43 (...)``."""
    return (
        f"TiDE {choice.cfg_name} seed {choice.seed} "
        "(Korea checkpoint trained on 2024, no updates)"
    )


def protocol_for(
    choice: CheckpointChoice | None = None, weather_source: str = "mix"
) -> dict[str, str]:
    """Day-ahead protocol text for the results card."""
    weighted = DEFAULT_WEIGHTED if choice is None else choice.weighted
    output_hours = DEFAULT_OUTPUT_HOURS if choice is None else choice.output_hours
    # Issue is always the 09:00 D-1 gate (load/weather cutoff). 25 h only shifts the
    # first forecast timestamp to 00:00 D (output_chunk_shift=15); it does not move the gate.
    issue = "09:00 Europe/Amsterdam on D-1"
    if output_hours == 25:
        scored = (
            "local hours of day D (23/24/25); 25 h output starts 00:00 D "
            "(output_chunk_shift=15 from the gate)"
        )
    else:
        scored = "local hours of day D (23/24/25); 40 h output from the gate"
    return {
        "issue": issue,
        "load_history": "all realisatie up to 09:00 local D-1 (last hour 08:00-09:00)",
        "weather_lookback": (
            "KNMI measured, 35 stations, P4 load-weighted"
            if weighted
            else "KNMI measured, 35-station mean"
        ),
        "weather_day_d": WEATHER_DAY_D.get(weather_source, WEATHER_DAY_D["mix"]),
        "scored": scored,
    }


FRAME_COLUMNS = (
    ["ts_utc", "DateTime_local", "realisatie_kWh", "nominatie_kWh"]
    + CAL
    + [f"obs_{v}" for v in VARS]
    + [f"d2_{v}" for v in VARS]
    + ["d2_issued_at"]
)


class GateLeakError(AssertionError):
    """An input that did not exist at 09:00 local D-1 reached a forecast for day D."""


# ── gate (fairwx_gate_safe_eval.protocols, d1) ───────────────────────────────────────────────────────────


def gate_utc(df: pd.DataFrame, day: pd.Timestamp) -> pd.Timestamp:
    """09:00 local D-1 as naive UTC (15 h before local midnight of D; never on a DST switch hour)."""
    return pd.Timestamp(
        df.loc[df["DateTime_local"] == day - pd.Timedelta(hours=SHIFT), "ts_utc"].iloc[
            0
        ]
    )


def day_hours(df: pd.DataFrame, day: pd.Timestamp) -> pd.Series:
    """UTC timestamps of the local hours of delivery day D (23, 24 or 25)."""
    return df.loc[df["DateTime_local"].dt.floor("D") == day, "ts_utc"]


# ── ECMWF 18Z runs (fairwx_gate_safe_eval.weather_sources) ───────────────────────────────────────────────


def ec18_runs(
    ec18: pd.DataFrame,
) -> dict[pd.Timestamp, tuple[pd.Timestamp, pd.DataFrame]]:
    """{run label (D-1 00:00): (issued_at UTC, raw run frame indexed ts_utc, columns VARS)}."""
    out = {}
    for run, g in ec18.groupby("run"):
        frame = g.set_index("ts_utc").reindex(columns=VARS)
        out[pd.Timestamp(run)] = (pd.Timestamp(g["issued_at"].max()), frame)
    return out


@dataclass
class DayInputs:
    """Everything the model sees for one delivery day."""

    day: pd.Timestamp
    gate: pd.Timestamp
    history_end: pd.Timestamp  # last realisatie hour (UTC)
    covariates: dict[
        str, pd.DataFrame
    ]  # weather key -> (L + H) x (VARS + CAL), unscaled
    issued_at: dict[
        str, pd.Timestamp
    ]  # weather key -> latest issue time of any forecast value used
    ec18_run: bool  # the ECMWF 18Z run of D-2 exists for this day
    icon_hours_from_ec18: int  # horizon hours whose ICON day2 value was issued after the gate (filled by ECMWF)


def day_inputs(
    df: pd.DataFrame,
    day: pd.Timestamp,
    ec: dict[pd.Timestamp, tuple[pd.Timestamp, pd.DataFrame]],
    *,
    lookback_hours: int = DEFAULT_LOOKBACK_HOURS,
) -> DayInputs:
    """Observed weather before the gate, forecast weather from the gate on (fairwx_gate_safe_eval.predict.covs).

    Korea's ``weather_sources``: ec18 = the 18Z run of D-2 with missing hours/variables from ICON d2; d2icon =
    ICON previous_day2. Only values issued by the gate are visible here: ICON hours issued after it (Korea fills
    missing day2 values with previous_day1, issued 24 h ahead) are taken from the ECMWF run instead.
    """
    L = int(lookback_hours)
    base = df.set_index("ts_utc")
    obs = base[[f"obs_{v}" for v in VARS] + CAL].set_axis(VARS + CAL, axis=1)
    g = gate_utc(df, day)
    idx = pd.date_range(
        g - pd.Timedelta(hours=L), g + pd.Timedelta(hours=H - 1), freq="h"
    )
    fut = idx[idx >= g]
    d2_issue = base.loc[fut, "d2_issued_at"]
    visible = d2_issue <= g
    icon = (
        base.loc[fut, [f"d2_{v}" for v in VARS]]
        .set_axis(VARS, axis=1)
        .where(visible, axis=0)
    )
    run = ec.get(day - pd.Timedelta(days=1))
    if run is not None and run[0] <= g:
        ecmwf = run[1].reindex(fut)
        frames = {"ec18": ecmwf.fillna(icon), "d2icon": icon.fillna(ecmwf)}
        ec_issue: pd.Timestamp | None = run[0]
    else:  # no run crawled for D-2 18Z: both members are ICON (Korea: missing run -> d2)
        frames = {"ec18": icon, "d2icon": icon}
        ec_issue = None
    icon_issue = d2_issue[visible].max()  # NaT: no ICON hour was issued by the gate
    covs, issued = {}, {}
    for key in WEATHER_KEYS:
        w = obs.loc[idx].copy()
        w.loc[fut, VARS] = frames[key].values
        if w.isna().any().any():
            raise ValueError(
                f"{day.date()}: no forecast issued by the gate for some horizon hours"
            )
        covs[key] = w
        issued[key] = max(
            t for t in (icon_issue, ec_issue) if t is not None and not pd.isna(t)
        )
    return DayInputs(
        day,
        g,
        g - pd.Timedelta(hours=1),
        covs,
        issued,
        ec_issue is not None,
        int((~visible).sum()),
    )


def assert_gate_safe(inp: DayInputs) -> None:
    """Load history ends with the 08:00-09:00 local D-1 hour; no weather forecast issued after the gate."""
    if inp.history_end >= inp.gate:
        raise GateLeakError(
            f"{inp.day.date()}: realisatie at {inp.history_end} is not before the gate {inp.gate}"
        )
    for key, t in inp.issued_at.items():
        if t > inp.gate:
            raise GateLeakError(
                f"{inp.day.date()}: {key} issued {t} after the gate {inp.gate}"
            )


# ── darts setup (fairwx_09am._setup) ──────────────────────────────────────────────────────────────────


@dataclass
class Setup:
    y: Any  # scaled realisatie TimeSeries
    ysc: Any
    csc: Any  # covariate scaler (observed weather + calendar, fit on 2024)


def setup(df: pd.DataFrame) -> Setup:
    from darts import TimeSeries
    from darts.dataprocessing.transformers import Scaler

    def ts(cols: str | list[str], a: pd.Timestamp, b: pd.Timestamp) -> Any:
        sub = df[(df.ts_utc >= a) & (df.ts_utc <= b)]
        return TimeSeries.from_dataframe(
            sub, time_col="ts_utc", value_cols=cols, freq="h"
        ).astype(np.float32)

    y = ts("realisatie_kWh", TRAIN_START, df.ts_utc.max())
    ysc = Scaler().fit(y.slice(TRAIN_START, TRAIN_END))
    obs = ts([f"obs_{v}" for v in VARS] + CAL, TRAIN_START, TRAIN_END)
    csc = Scaler().fit(obs)  # one scaler, 2024 only
    return Setup(ysc.transform(y), ysc, csc)


def trainer_kwargs(accelerator: str) -> dict[str, Any]:
    """Trainer kwargs for predict (models.generate_torch_kwargs without callbacks/logger)."""
    return {
        "accelerator": accelerator,
        "devices": 1,
        "callbacks": [],
        "enable_progress_bar": False,
        "enable_model_summary": False,
        "logger": False,
        "enable_checkpointing": False,
    }


def load_model(path: Path, accelerator: str) -> Any:
    import torch
    from darts.models import TiDEModel

    # Korea pins 4 threads. A host that fixed OpenMP itself (the macOS Celery worker shares one libomp
    # between LightGBM and torch with OMP_NUM_THREADS=1) keeps its setting: resizing the pool there segfaults.
    if "OMP_NUM_THREADS" not in os.environ:
        torch.set_num_threads(4)
    return TiDEModel.load(
        str(path),
        pl_trainer_kwargs=trainer_kwargs(accelerator),
        map_location="cpu",
        weights_only=False,
    )


# ── prediction (fairwx_gate_safe_eval.predict, protocol d1) ─────────────────────────────────────────────


def predict_days(
    model: Any,
    df: pd.DataFrame,
    st: Setup,
    inputs: Sequence[DayInputs],
    *,
    output_hours: int = DEFAULT_OUTPUT_HOURS,
) -> pd.DataFrame:
    """-> forecast of every input: columns day, ts_utc, d1_ec18, d1_d2icon, scored.

    ``output_hours`` 40 = full gate→end-of-D window (Korea shift=0); 25 = day-D window only
    (``output_chunk_shift=15``, ``n=model.output_chunk_length``). ``scored`` marks the local hours of day D.
    """
    from darts import TimeSeries

    cols = ["day", "ts_utc", *[f"d1_{k}" for k in WEATHER_KEYS], "scored"]
    if not inputs:
        return pd.DataFrame(columns=cols)
    for inp in inputs:
        assert_gate_safe(inp)
    if output_hours == 25:
        n, shift = H - SHIFT, SHIFT
    elif output_hours == 40:
        n, shift = H, 0
    else:
        raise ValueError(
            f"output_hours must be one of {OUTPUT_HOURS}, got {output_hours}"
        )
    hists = [st.y.slice(TRAIN_START, inp.history_end) for inp in inputs]
    frames = []
    for inp in inputs:
        start = inp.gate + pd.Timedelta(hours=shift)
        frames.append(
            pd.DataFrame(
                {
                    "day": inp.day,
                    "ts_utc": pd.date_range(start, periods=n, freq="h"),
                }
            )
        )
    for key in WEATHER_KEYS:
        covs = [
            st.csc.transform(
                TimeSeries.from_times_and_values(
                    inp.covariates[key].index,
                    inp.covariates[key].values.astype(np.float32),
                )
            )
            for inp in inputs
        ]
        fcs = model.predict(n=n, series=hists, future_covariates=covs, verbose=False)
        for frame, fc in zip(frames, fcs, strict=True):
            values = st.ysc.inverse_transform(fc).values().ravel()
            if len(values) != len(frame):
                raise ValueError(
                    f"model returned {len(values)} steps, expected {len(frame)} "
                    f"(output_hours={output_hours}, n={n}, shift={shift})"
                )
            # Align on the frame's intended timestamps (gate or gate+shift).
            frame[f"d1_{key}"] = values
    for frame, inp in zip(frames, inputs, strict=True):
        frame["scored"] = frame["ts_utc"].isin(day_hours(df, inp.day))
    return pd.concat(frames, ignore_index=True)[cols]


# ── inference with the 2024 models (Korea checkpoints, no updates) ─────────────────────────────────────


def validate_days(days: pd.DatetimeIndex) -> None:
    if len(days) == 0:
        raise ValueError("no delivery days")
    if days.min() < FIRST_DAY or days.max() > LAST_DAY:
        raise ValueError(
            f"delivery days must lie in {FIRST_DAY.date()}..{LAST_DAY.date()} "
            "(models trained on 2024; data grid ends 2026-08-17)"
        )


_MODELS: dict[tuple[str, str], Any] = {}


def cached_model(path: Path, accelerator: str) -> Any:
    """Load a checkpoint once per process (inference only: the model is never fitted here)."""
    key = (str(path.resolve()), accelerator)
    if key not in _MODELS:
        _MODELS[key] = load_model(path, accelerator)
    return _MODELS[key]


def member_forecast(full: pd.DataFrame, weather_source: str) -> pd.Series:
    """The delivered forecast from the two day-D weather members: their mean, or one member alone."""
    if weather_source == "mix":
        return (full["d1_ec18"] + full["d1_d2icon"]) / 2
    if weather_source in WEATHER_KEYS:
        return full[f"d1_{weather_source}"]
    raise ValueError(
        f"weather_source must be one of {WEATHER_SOURCES}, got {weather_source!r}"
    )


def run_backtest(
    df: pd.DataFrame,
    ec18: pd.DataFrame,
    days: Sequence[pd.Timestamp],
    model_dir: Path,
    choice: CheckpointChoice,
    accelerator: str = "cpu",
    log: Callable[[str], None] = print,
    weather_source: str = "mix",
) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, Any]]:
    """Forecast delivery days with one pinned 2024 checkpoint (inference only).

    -> (per-hour scores of the delivery days, every forecast's full output window, stats). The scores frame is
    indexed by ``ts_utc`` with ``DateTime_local``, ``realisatie_kWh``, ``nominatie_kWh``, ``d1_ec18``,
    ``d1_d2icon`` and ``d1_mix`` (the delivered forecast: the mix, or the one member ``weather_source`` names).
    """
    if weather_source not in WEATHER_SOURCES:
        raise ValueError(
            f"weather_source must be one of {WEATHER_SOURCES}, got {weather_source!r}"
        )
    days = pd.DatetimeIndex(sorted(pd.Timestamp(d).normalize() for d in days))
    validate_days(days)
    df = df.sort_values("ts_utc").reset_index(drop=True)
    st = setup(df)
    ec = ec18_runs(ec18)
    inputs = [day_inputs(df, d, ec, lookback_hours=choice.lookback_hours) for d in days]
    out = df.set_index("ts_utc").loc[
        df.loc[df.DateTime_local.dt.floor("D").isin(days), "ts_utc"],
        ["DateTime_local", "realisatie_kWh", "nominatie_kWh"],
    ]
    t0 = time.time()
    model = cached_model(model_dir / choice.filename, accelerator)
    full = predict_days(model, df, st, inputs, output_hours=choice.output_hours)
    full["d1_mix"] = member_forecast(full, weather_source)
    pred = full[full["scored"]].set_index("ts_utc")
    for k in (*WEATHER_KEYS, "mix"):
        out[f"d1_{k}"] = pred[f"d1_{k}"].reindex(out.index)
    if out[[c for c in out if c.startswith("d1_")]].isna().any().any():
        raise ValueError("missing predictions")
    mae = float((out["d1_mix"] - out.realisatie_kWh).abs().mean())
    log(
        f"{choice.cfg_name} seed {choice.seed}: MAE {mae:.0f} "
        f"({WEATHER_SOURCE_LABELS[weather_source]})"
    )
    stats: dict[str, Any] = {
        "ec18_days": int(sum(inp.ec18_run for inp in inputs)),
        "icon_hours_from_ec18": int(sum(inp.icon_hours_from_ec18 for inp in inputs)),
        "days": len(days),
        "inference_seconds": round(time.time() - t0, 1),
        "checkpoint": choice.filename,
        "cfg_name": choice.cfg_name,
        "lookback_hours": choice.lookback_hours,
        "output_hours": choice.output_hours,
        "weighted": choice.weighted,
        "seed": choice.seed,
        "model_label": model_label(choice),
    }
    horizon = full[["day", "ts_utc", "scored", "d1_mix"]].merge(
        df[["ts_utc", "realisatie_kWh"]], on="ts_utc", how="left"
    )
    return out, horizon, stats
