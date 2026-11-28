"""Innova portfolio data as the Korea day-ahead M1 pipeline reads it.

Vendored from ioe-digires ``tools/site-api-sim/innova_m1_data.py`` (the user's own repo), which vendors Korea:
~/tsresearch/experiments/fairwx_09am.py (mtime 2026-10-07 03:34:45 +0900): ``_station_files``, ``build_weather``
(weighted=True, the 35 KNMI stations with P4 load weights) and ``load_frame`` (incl. the repair of the partial
2024 SFTP days from data_with_avg_weather_openmeteo.csv), with the 2026 grid of
fairwx_gate_safe_eval.setup_year('2026') (GRID_END 2026-08-17 21:00, KNMI 2026 file included).

Adapted for ezcross-ems:
  * No Site API: ``inputs`` reads the local files and returns the engine frame and ECMWF runs directly. The
    Site API's per-forecast issue times are rebuilt here the same way it served them (``d2icon``), and
    ``innova_m1.day_inputs`` re-applies the 09:00 D-1 gate per delivery day.
  * Everything is read in place from the ioe-digires checkout (``IOE_DIGIRES_DIR``, default ``../ioe-digires``); see
    ``InnovaM1Paths``. ``root`` below is its ``tools/site-api-sim/data/innova_m1/data`` directory.
  * Only the 7 model variables are built; the leaky Historical Forecast (hf_*) and ICON previous_day1 columns are
    not exposed (d1 only fills where previous_day2 is missing, and such hours are marked as issued 24 h ahead).
  * ``icond2_runs``, ``extra_vars`` and the in-process tmp-parquet cache are not carried over (Chronos-2 / shadow
    models are out of scope); frames are cached per process.

Forecast issue times: ICON-Seamless previous_day2 is issued 48 h before the valid hour (24 h where it fell back
to day1); the ECMWF IFS 18Z run of D-2 (18-station mean) is published on Open-Meteo ~00:20 UTC D-1
(init + 6 h 20 min).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

from ezcross_engine.forecasting.innova_m1 import CAL, FRAME_COLUMNS, VARS

KNMI_MAP = {  # KNMI column -> (Open-Meteo name, factor)
    "temperature_c": ("temperature_2m", 1.0),
    "relative_humidity_pct": ("relative_humidity_2m", 1.0),
    "wind_speed_ms": ("wind_speed_10m", 1.0),
    "wind_gust_max_ms": ("wind_gusts_10m", 1.0),
    "global_radiation_j_cm2": ("shortwave_radiation", 10000 / 3600),
    "cloud_cover_octas": ("cloud_cover", 12.5),
    "precip_amount_mm": ("precipitation", 1.0),
}
TRAIN_START = pd.Timestamp("2024-01-01")
FC_START = pd.Timestamp("2024-02-01")  # prevruns start 2024-02-01
TRAIN_END = pd.Timestamp("2024-12-31 22:00")
GRID_END = pd.Timestamp("2026-08-17 21:00")
EC18_PUBLISH_LAG = pd.Timedelta(hours=6, minutes=20)


REQUIRED_FILES = (
    "portfolio_unified_2024_2026.parquet",
    "data_with_avg_weather_openmeteo.csv",
    "knmi_weather/knmi_all_stations_hourly_validated.parquet",
    "knmi_weather/knmi_all_stations_hourly_2026.parquet",
    "p4_station_load_weights.csv",
    "om_forecast_crawl/single_ecmwf18_18stn.parquet",
)
ICON_DIR = "om_forecast_crawl/prevruns_station_cache/icon_seamless"

IOE_DIGIRES_ENV = "IOE_DIGIRES_DIR"
_REPO_ROOT = Path(__file__).resolve().parents[4]


def default_ioe_digires_dir() -> Path:
    """The ioe-digires checkout: ``$IOE_DIGIRES_DIR``, else ``../ioe-digires`` next to the ezcross-ems repo."""
    configured = os.getenv(IOE_DIGIRES_ENV)
    if configured:
        return Path(configured)
    return (_REPO_ROOT.parent / "ioe-digires").resolve()


@dataclass(frozen=True)
class InnovaM1Paths:
    """Read-only Innova M1 inputs inside an ioe-digires checkout. The three are separate: that layout is not one root."""

    ioe_dir: Path
    checkpoints: Path  # model_A_hp2_*.pt(.ckpt), trained on 2024
    data: Path  # ``missing_files`` / ``inputs`` root
    reference: Path  # Korea's gate_safe_warm_w_s*.parquet, only for the D1 check

    @classmethod
    def from_ioe_dir(cls, ioe_dir: str | Path | None = None) -> InnovaM1Paths:
        base = Path(ioe_dir) if ioe_dir is not None else default_ioe_digires_dir()
        m1 = base / "tools/site-api-sim/data/innova_m1"
        return cls(
            ioe_dir=base,
            checkpoints=base / "backend/model-artifacts/innova-m1/initial",
            data=m1 / "data",
            reference=m1 / "reference",
        )


def missing_files(root: str | Path) -> list[str]:
    """Inputs under ``root`` (the ioe ``.../innova_m1/data`` directory) that are absent; empty when all exist."""
    base = Path(root)
    missing = [name for name in REQUIRED_FILES if not (base / name).is_file()]
    if not any((base / ICON_DIR).glob("*.parquet")):
        missing.append(f"{ICON_DIR}/*.parquet")
    return missing


def _station_files(root: Path) -> tuple[pd.DataFrame, list[str]]:
    k = pd.read_parquet(
        root / "knmi_weather/knmi_all_stations_hourly_validated.parquet"
    )
    k26 = root / "knmi_weather/knmi_all_stations_hourly_2026.parquet"
    if k26.exists():  # GRID_END is past 2026-01-02 23:00
        k = pd.concat([k, pd.read_parquet(k26)]).drop_duplicates(
            ["station_name", "time_utc"]
        )
    return k, [s.replace(" ", "_") for s in k["station_name"].unique()]


def build_weather(root: Path, *, weighted: bool = True) -> pd.DataFrame:
    """Hourly obs_/d2_ columns for VARS over the 35 KNMI stations, plus d2_fallback.

    ``weighted=True``: P4 load weights (Korea ``_w`` checkpoints). ``weighted=False``: plain mean
    (Korea unweighted checkpoints). Same stations and ICON issue/fallback rules either way.
    """
    k, names = _station_files(root)
    k = k.copy()
    k["cloud_cover_octas"] = k["cloud_cover_octas"].replace(
        9, np.nan
    )  # 9 = sky invisible
    k["ts_utc"] = (
        pd.to_datetime(k["time_utc"]).dt.tz_localize(None).astype("datetime64[ns]")
    )
    wmap = None
    if weighted:
        wt = pd.read_csv(root / "p4_station_load_weights.csv")
        wmap = wt.dropna(subset=["weight_knmi35"]).set_index("station_name")[
            "weight_knmi35"
        ]
        wmap = wmap / wmap.sum()

    def wagg(df: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
        """NaN-aware mean or load-weighted mean over stations."""
        if wmap is None:
            return df.groupby("ts_utc")[cols].mean()
        d = df.copy()
        d["_w"] = d["station_name"].map(wmap).astype(float)
        d = d.dropna(subset=["_w"])
        num = d[cols].multiply(d["_w"], axis=0)
        den = pd.DataFrame({c: d["_w"].where(d[c].notna(), 0.0) for c in cols})
        num["_t"], den["_t"] = d["ts_utc"], d["ts_utc"]
        return num.groupby("_t").sum().div(den.groupby("_t").sum().replace(0.0, np.nan))

    obs = wagg(k, list(KNMI_MAP))
    obs = pd.DataFrame({f"obs_{v}": obs[c] * f for c, (v, f) in KNMI_MAP.items()})
    fc = []
    name_of = {s.replace(" ", "_"): s for s in k["station_name"].unique()}
    for s in names:
        d = pd.read_parquet(root / f"{ICON_DIR}/{s}.parquet")
        cols = {}
        fallback = pd.Series(False, index=d.index)
        for v in VARS:
            d1 = d.get(f"{v}_previous_day1", pd.Series(np.nan, index=d.index))
            d2 = d.get(f"{v}_previous_day2", pd.Series(np.nan, index=d.index))
            fallback |= d2.isna() & d1.notna()
            cols[f"d2_{v}"] = d2.fillna(d1)
        fc.append(
            pd.DataFrame(
                {
                    "ts_utc": d["time"].astype("datetime64[ns]"),
                    "station_name": name_of.get(s, s.replace("_", " ")),
                    **cols,
                    "_fb": fallback.astype(float),
                }
            )
        )
    fc = pd.concat(fc)
    if wmap is None:
        fb = fc.groupby("ts_utc")["_fb"].max()
    else:
        fb = (
            fc.assign(_w=fc["station_name"].map(wmap))
            .dropna(subset=["_w"])
            .groupby("ts_utc")["_fb"]
            .max()
        )
    fc = wagg(fc, [f"d2_{v}" for v in VARS])
    fc["d2_fallback"] = fb.reindex(fc.index).fillna(0.0) > 0
    wx = (
        pd.DataFrame(
            index=pd.date_range(TRAIN_START, GRID_END, freq="h", name="ts_utc")
        )
        .join(obs)
        .join(fc)
    )
    wx["d2_fallback"] = wx["d2_fallback"].astype("boolean").fillna(False).astype(bool)
    assert (
        wx.loc[:TRAIN_END, [c for c in wx if c.startswith("obs_")]].notna().all().all()
    ), "obs NaN in 2024"
    assert wx.loc[FC_START:GRID_END, [f"d2_{v}" for v in VARS]].notna().all().all(), (
        "forecast NaN"
    )
    return wx.reset_index()


def load_frame(root: Path, *, weighted: bool = True) -> pd.DataFrame:
    u = pd.read_parquet(
        root / "portfolio_unified_2024_2026.parquet",
        columns=["ts_utc", "DateTime_local", "realisatie_kWh", "nominatie_kWh", *CAL],
    )
    u = u[u["ts_utc"] <= GRID_END].sort_values("ts_utc").reset_index(drop=True)
    # Partial snapshots in 2024: whole days logged at a fraction of the real load.
    # Replace them with the recorded CSV value. Test targets (2025 on) are never touched.
    csv = (
        pd.read_csv(
            root / "data_with_avg_weather_openmeteo.csv",
            usecols=["DateTime", "Realisatie [kWh]"],
            parse_dates=["DateTime"],
        )
        .drop_duplicates("DateTime")
        .set_index("DateTime")["Realisatie [kWh]"]
    )
    c = u["ts_utc"].map(csv)
    day = u["DateTime_local"].dt.floor("D")
    load_d, csv_d = u.groupby(day)["realisatie_kWh"].mean(), c.groupby(day).mean()
    bad = csv_d.index[
        (csv_d > 20000)
        & (load_d < 0.6 * csv_d)
        & (csv_d.index < pd.Timestamp("2025-01-01"))
    ]
    partial = day.isin(bad)
    u.loc[partial, "realisatie_kWh"] = c[partial]
    u["realisatie_repaired"] = partial
    out = u.merge(build_weather(root, weighted=weighted), on="ts_utc", how="left")
    out.attrs["partial_days_replaced"] = [str(d.date()) for d in bad]
    out.attrs["weighted"] = bool(weighted)
    return out


def ec18_runs(root: Path) -> pd.DataFrame:
    """ECMWF IFS 18Z D-2 runs: run label (D-1 00:00), init, issued_at (published), ts_utc, VARS."""
    e = pd.read_parquet(root / "om_forecast_crawl/single_ecmwf18_18stn.parquet")
    e["issued_at"] = e["init"] + EC18_PUBLISH_LAG
    return e[["run", "init", "issued_at", "ts_utc", *VARS]]


def d2_issued_at(frame: pd.DataFrame) -> pd.Series:
    """Issue time of each ICON previous_day2 hour (``d2icon`` of the Site API): 48 h before the valid hour,
    24 h where Korea filled the hole with previous_day1; NaT where the hour has no forecast at all."""
    lead = pd.to_timedelta(
        np.where(frame["d2_fallback"].fillna(False), 24, 48), unit="h"
    )
    issued = frame["ts_utc"] - lead
    return issued.where(frame[[f"d2_{v}" for v in VARS]].notna().any(axis=1))


@lru_cache(maxsize=4)
def _frame(root: str, weighted: bool) -> pd.DataFrame:
    frame = load_frame(Path(root), weighted=weighted)
    frame["d2_issued_at"] = d2_issued_at(frame)
    return frame[FRAME_COLUMNS].sort_values("ts_utc").reset_index(drop=True)


@lru_cache(maxsize=1)
def _ec18(root: str) -> pd.DataFrame:
    return ec18_runs(Path(root))


def inputs(
    root: str | Path, *, weighted: bool = True
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(frame, ec18) for ``innova_m1.run_backtest``: ``innova_m1.FRAME_COLUMNS`` over the whole grid, and the
    ECMWF 18Z runs with their publication time. Cached per process; do not mutate the returned frames."""
    key = str(Path(root).resolve())
    return _frame(key, bool(weighted)), _ec18(key)
