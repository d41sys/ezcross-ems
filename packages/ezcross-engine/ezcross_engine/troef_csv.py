"""Helpers for reading and writing TROEF-compatible yearly result CSVs."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd  # type: ignore[import-untyped]
import xarray as xr

from ezcross_engine.results import Solution

TROEF_CSV_COLUMNS: tuple[str, ...] = (
    "Timestamp",
    "B_ch_est",
    "B_dis_est",
    "B_status",
    "SOC",
    "P_imp",
    "P_exp",
    "Pex_status",
    "PV_Production",
    "Total_Demand",
    "Thermal_Demand",
)

_NON_NEGATIVE_CSV_COLUMNS: tuple[str, ...] = (
    "B_ch_est",
    "B_dis_est",
    "P_imp",
    "P_exp",
    "PV_Production",
    "Total_Demand",
    "Thermal_Demand",
)
_STATUS_CSV_COLUMNS: tuple[str, ...] = ("B_status", "Pex_status")
_TOLERANCE = 1e-6


def _validate_array(
    raw: object,
    name: str,
    expected_len: int,
    *,
    allow_bool: bool = False,
    min_value: float | None = None,
    max_value: float | None = None,
) -> np.ndarray[Any, np.dtype[np.float64]]:
    arr_raw = np.asarray(raw)
    if arr_raw.ndim != 1:
        raise ValueError(
            f"Sequence '{name}' must be 1-dimensional, got {arr_raw.ndim}D"
        )
    if len(arr_raw) != expected_len:
        raise ValueError(
            f"Sequence '{name}' length ({len(arr_raw)}) does not match "
            f"time coordinate length ({expected_len})"
        )
    if not allow_bool and (
        arr_raw.dtype == np.bool_
        or (arr_raw.dtype == object and any(isinstance(v, bool) for v in arr_raw))
    ):
        raise ValueError(f"Sequence '{name}' must be numeric, not boolean")
    try:
        arr: np.ndarray[Any, np.dtype[np.float64]] = arr_raw.astype(np.float64)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Sequence '{name}' could not be converted to float") from exc
    if not np.all(np.isfinite(arr)):
        raise ValueError(f"Sequence '{name}' contains non-finite values (NaN or Inf)")
    if min_value is not None and arr.size > 0 and float(arr.min()) < min_value:
        raise ValueError(
            f"Sequence '{name}' has value below minimum {min_value}: {float(arr.min())}"
        )
    if max_value is not None and arr.size > 0 and float(arr.max()) > max_value:
        raise ValueError(
            f"Sequence '{name}' has value above maximum {max_value}: {float(arr.max())}"
        )
    return arr


def _extract_sequence(
    sequences: xr.Dataset,
    name: str,
    expected_len: int,
    *,
    allow_bool: bool = False,
    min_value: float | None = None,
    max_value: float | None = None,
) -> np.ndarray[Any, np.dtype[np.float64]]:
    if name not in sequences:
        raise ValueError(f"Missing required solution sequence: '{name}'")
    return _validate_array(
        sequences[name].values,
        name,
        expected_len,
        allow_bool=allow_bool,
        min_value=min_value,
        max_value=max_value,
    )


def _validate_capacity(raw_capacity: object) -> float:
    if isinstance(raw_capacity, (bool, np.bool_)):
        raise ValueError("battery_capacity_kwh must be numeric, not bool")
    if not isinstance(raw_capacity, (int, float, str, np.integer, np.floating)):
        raise ValueError(f"battery_capacity_kwh must be numeric, got {raw_capacity!r}")
    try:
        capacity = float(raw_capacity)
    except ValueError as exc:
        raise ValueError(
            f"battery_capacity_kwh must be numeric, got {raw_capacity!r}"
        ) from exc
    if not math.isfinite(capacity):
        raise ValueError(f"battery_capacity_kwh must be finite, got {raw_capacity!r}")
    if capacity < 0.0:
        raise ValueError(f"battery_capacity_kwh must be non-negative, got {capacity}")
    return capacity


def _validate_csv_path(
    path: str | Path,
    *,
    base_dir: str | Path | None = None,
    must_exist: bool = False,
) -> Path:
    if not isinstance(path, (str, Path)):
        raise TypeError("CSV path must be a str or Path")
    raw = str(path)
    if not raw.strip():
        raise ValueError("CSV path must not be empty")
    if "\x00" in raw or "\n" in raw or "\r" in raw:
        raise ValueError("CSV path contains forbidden control characters")

    target = Path(path)
    if ".." in target.parts:
        raise ValueError("Path traversal ('..') is not allowed in CSV path")

    if base_dir is not None:
        if not isinstance(base_dir, (str, Path)):
            raise TypeError("base_dir must be a str or Path")
        base_raw = str(base_dir)
        if (
            not base_raw.strip()
            or "\x00" in base_raw
            or "\n" in base_raw
            or "\r" in base_raw
        ):
            raise ValueError("Invalid base_dir")
        base_resolved = Path(base_dir).resolve()
        candidate = target if target.is_absolute() else base_resolved / target
        if candidate.is_symlink():
            raise ValueError("Symlink CSV paths are not allowed")
        resolved = candidate.resolve()
        if not resolved.is_relative_to(base_resolved):
            raise ValueError("CSV path escapes base_dir")
        target = resolved

    if target.is_symlink():
        raise ValueError("Symlink CSV paths are not allowed")
    if target.exists() and target.is_dir():
        raise ValueError(f"CSV path points to a directory: {target}")

    if must_exist:
        if not target.exists():
            raise FileNotFoundError(f"CSV file not found: {target}")
        if not target.is_file():
            raise ValueError(f"CSV path must be a regular file: {target}")
    elif not target.parent.is_dir():
        raise FileNotFoundError(
            f"Parent directory does not exist for CSV path: {target.parent}"
        )
    return target


def build_troef_result_dataframe(solution: Solution) -> pd.DataFrame:
    """Convert an engine solution into TROEF's hourly result schema."""
    sequences = solution.sequences
    if "time" not in sequences.coords:
        raise ValueError("Solution sequences must include a 'time' coordinate")

    try:
        parsed_times = pd.to_datetime(sequences.coords["time"].values, errors="raise")
    except (TypeError, ValueError) as exc:
        raise ValueError(
            "Solution 'time' coordinate contains invalid timestamps"
        ) from exc
    if parsed_times.isna().any():
        raise ValueError("Solution 'time' coordinate contains NaT timestamps")

    timestamps = parsed_times.strftime("%Y-%m-%d %H:%M")
    n_steps = len(timestamps)

    battery_charge = _extract_sequence(
        sequences, "battery_charge_kw", n_steps, min_value=-_TOLERANCE
    )
    battery_discharge = _extract_sequence(
        sequences, "battery_discharge_kw", n_steps, min_value=-_TOLERANCE
    )
    grid_import = _extract_sequence(
        sequences, "grid_import_kw", n_steps, min_value=-_TOLERANCE
    )
    grid_export = _extract_sequence(
        sequences, "grid_export_kw", n_steps, min_value=-_TOLERANCE
    )
    pv = _extract_sequence(sequences, "pv_kw", n_steps, min_value=-_TOLERANCE)
    demand = _extract_sequence(sequences, "demand_kw", n_steps, min_value=-_TOLERANCE)
    if "thermal_demand_kw" in sequences:
        thermal = _extract_sequence(
            sequences, "thermal_demand_kw", n_steps, min_value=-_TOLERANCE
        )
    else:
        thermal = np.zeros(n_steps, dtype=np.float64)

    if "soc_fraction" in sequences:
        soc = _extract_sequence(
            sequences,
            "soc_fraction",
            n_steps,
            min_value=-_TOLERANCE,
            max_value=1.0 + _TOLERANCE,
        )
    else:
        capacity = _validate_capacity(
            solution.metadata.extra_info.get("battery_capacity_kwh", 0.0)
        )
        soc_kwh = _extract_sequence(
            sequences, "soc_kwh", n_steps, min_value=-_TOLERANCE
        )
        if capacity > 0.0:
            soc = _validate_array(
                soc_kwh / capacity,
                "soc_fraction",
                n_steps,
                min_value=-_TOLERANCE,
                max_value=1.0 + _TOLERANCE,
            )
        else:
            soc = np.full(n_steps, 0.5, dtype=np.float64)

    if "battery_status" in sequences:
        battery_status = _extract_sequence(
            sequences,
            "battery_status",
            n_steps,
            allow_bool=True,
            min_value=-_TOLERANCE,
            max_value=1.0 + _TOLERANCE,
        )
    else:
        battery_status = (battery_discharge > 1e-9).astype(np.float64)

    if "power_exchange_status" in sequences:
        pex_status = _extract_sequence(
            sequences,
            "power_exchange_status",
            n_steps,
            allow_bool=True,
            min_value=-_TOLERANCE,
            max_value=1.0 + _TOLERANCE,
        )
    else:
        pex_status = (grid_import >= grid_export - 1e-9).astype(np.float64)

    return pd.DataFrame(
        {
            "Timestamp": timestamps,
            "B_ch_est": battery_charge,
            "B_dis_est": battery_discharge,
            "B_status": battery_status,
            "SOC": soc,
            "P_imp": grid_import,
            "P_exp": grid_export,
            "Pex_status": pex_status,
            "PV_Production": pv,
            "Total_Demand": demand,
            "Thermal_Demand": thermal,
        }
    )


def write_troef_result_csv(
    solution: Solution,
    path: str | Path,
    *,
    base_dir: str | Path | None = None,
) -> pd.DataFrame:
    """Write a TROEF-compatible yearly result CSV and return the dataframe."""
    target = _validate_csv_path(path, base_dir=base_dir, must_exist=False)
    frame = build_troef_result_dataframe(solution)
    frame.to_csv(target, index=False)
    return frame


def read_troef_result_csv(
    path: str | Path,
    *,
    base_dir: str | Path | None = None,
) -> pd.DataFrame:
    """Safely read and validate a TROEF-compatible yearly result CSV."""
    target = _validate_csv_path(path, base_dir=base_dir, must_exist=True)
    try:
        frame = pd.read_csv(target, dtype={"Timestamp": str})
    except (
        pd.errors.EmptyDataError,
        pd.errors.ParserError,
        UnicodeDecodeError,
        ValueError,
    ) as exc:
        raise ValueError(f"Failed to parse TROEF CSV '{target}': {exc}") from exc

    missing = [col for col in TROEF_CSV_COLUMNS if col not in frame.columns]
    if missing:
        raise ValueError(f"TROEF CSV is missing required columns: {', '.join(missing)}")

    parsed_ts = pd.to_datetime(
        frame["Timestamp"], format="%Y-%m-%d %H:%M", errors="coerce"
    )
    if parsed_ts.isna().any():
        raise ValueError("TROEF CSV contains malformed or missing Timestamp values")

    n_rows = len(frame)
    validated_data: dict[str, Any] = {
        "Timestamp": parsed_ts.dt.strftime("%Y-%m-%d %H:%M")
    }
    for col in _NON_NEGATIVE_CSV_COLUMNS:
        if frame[col].dtype == np.bool_:
            raise ValueError(f"TROEF CSV column '{col}' must be numeric, not boolean")
        numeric = pd.to_numeric(frame[col], errors="coerce").to_numpy(dtype=np.float64)
        validated_data[col] = _validate_array(
            numeric, col, n_rows, min_value=-_TOLERANCE
        )
    for col in _STATUS_CSV_COLUMNS:
        if frame[col].dtype == np.bool_:
            raise ValueError(f"TROEF CSV column '{col}' must be numeric, not boolean")
        numeric = pd.to_numeric(frame[col], errors="coerce").to_numpy(dtype=np.float64)
        validated_data[col] = _validate_array(
            numeric,
            col,
            n_rows,
            min_value=-_TOLERANCE,
            max_value=1.0 + _TOLERANCE,
        )
    if frame["SOC"].dtype == np.bool_:
        raise ValueError("TROEF CSV column 'SOC' must be numeric, not boolean")
    soc_numeric = pd.to_numeric(frame["SOC"], errors="coerce").to_numpy(
        dtype=np.float64
    )
    validated_data["SOC"] = _validate_array(
        soc_numeric,
        "SOC",
        n_rows,
        min_value=-_TOLERANCE,
        max_value=1.0 + _TOLERANCE,
    )

    return pd.DataFrame(validated_data, columns=list(TROEF_CSV_COLUMNS))
