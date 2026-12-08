"""Dataset-backed forecasting workflow inspired by the Innova notebook.

The notebook trains Darts models, then evaluates historical forecasts over a
held-out time window.  This module keeps the same data contract and split
semantics while using a deterministic seasonal-naive forecaster so the product
workflow remains stable without heavyweight training dependencies.
"""

from __future__ import annotations

import math
import re
import time
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pandas as pd

from ezcross_engine.forecasting.backtest import historical_forecasts
from ezcross_engine.forecasting.calendar_features import (
    DEFAULT_LATITUDE,
    DEFAULT_LONGITUDE,
    DEFAULT_TIMEZONE,
    calendar_covariates,
    computed_calendar_covariates,
)
from ezcross_engine.forecasting.catalog import (
    AUTO_MODEL_ID,
    default_lookback_days,
    get_model_spec,
    manifest_lookback_days,
    metric_higher_is_better,
    resolve_lookback_days,
    resolve_model_params,
)
from ezcross_engine.forecasting.catalog import (
    auto_candidates as catalog_auto_candidates,
)
from ezcross_engine.forecasting.forecasters import (
    ForecastContext,
    Forecaster,
    ForecastResult,
    build_forecaster,
)
from ezcross_engine.forecasting.inference_validation import validate_inference_config
from ezcross_engine.forecasting.issue_windows import IssueWindow, plan_issue_windows
from ezcross_engine.forecasting.metrics import (
    BOOTSTRAP_BLOCK_DAYS,
    baseline_comparison,
    point_metrics,
    probabilistic_metrics,
)
from ezcross_engine.forecasting.models import (
    ForecastModelRegistryError,
    LoadedForecastModel,
    load_forecast_model,
)

_DEFAULT_KPIS = ("mae", "rmse", "mape", "r2", "smape")
# Probabilistic scores are selectable but never default, so point-only runs
# keep returning exactly the five point KPIs.
_PROBABILISTIC_KPIS = ("pinball", "crps", "coverage", "wql")
_SUPPORTED_KPIS = set(_DEFAULT_KPIS) | set(_PROBABILISTIC_KPIS)
_HOURS_PER_DAY = 24
_MINUTES_PER_DAY = 24 * 60
# Columns that hold the commercial nomination or are derived from it (imbalance =
# realisation - nomination): a reference to score against, never a model input.
_REFERENCE_ONLY_MARKERS = ("nominatie", "onbalans")
_BASELINE_MARKER = "nominatie"
# A timestamp string that carries a UTC offset ("...T02:00:00+01:00", "... 02:00Z").
_OFFSET_TIMESTAMP = re.compile(
    r"\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?\s*(?:Z|[+-]\d{2}(?::?\d{2})?)$"
)


def _validated_zone(name: str, label: str) -> str:
    """``name`` when it is an IANA time zone, else a ``ValueError`` naming ``label``."""
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, TypeError) as exc:
        raise ValueError(f"{label} '{name}' is not an IANA time zone name") from exc
    return name


def _to_site_clock(
    values: pd.Series, site_tz: str | None, data_tz: str | None
) -> pd.Series:
    """Parse a time column; with ``site_tz`` set, return it as site-local aware timestamps.

    Without ``site_tz`` this is the plain ``pd.to_datetime`` the workflow always used
    (naive stays naive). With it:

    * strings that carry a UTC offset are read as absolute instants (mixed ``+01:00`` /
      ``+02:00`` included) and converted to ``site_tz``;
    * naive timestamps are read in ``data_tz`` (required: no silent default, a wrong
      clock would shift every issue time by 1-2 h) and converted to ``site_tz``.

    Must run before rows are grouped by timestamp, or the repeated autumn hour merges.
    """
    if site_tz is None:
        return _parse_timestamps(values, utc=False)
    if pd.api.types.is_datetime64_any_dtype(values):
        parsed = values
        aware = parsed.dt.tz is not None
    else:
        present = values.dropna().astype("string")
        marked = present.str.contains(_OFFSET_TIMESTAMP, regex=True)
        aware = bool(marked.any())
        if aware and not bool(marked.all()):
            raise ValueError(
                "The time column mixes timestamps with and without a UTC offset; "
                "write all of them with an offset, or none"
            )
        parsed = _parse_timestamps(values, utc=aware)
    if aware:
        return parsed.dt.tz_convert(site_tz)
    if data_tz is None:
        raise ValueError(
            "The time column has no UTC offset, so data_timezone is required with "
            f"timezone={site_tz} (e.g. data_timezone='UTC'): without it the issue "
            "time could be off by 1-2 h"
        )
    known = parsed.dropna()
    try:
        local = known.dt.tz_localize(data_tz, ambiguous="infer", nonexistent="raise")
    except ValueError as exc:
        raise ValueError(
            f"Timestamps are not valid wall-clock times in {data_tz} ({exc}); "
            "use data_timezone='UTC' or timestamps with a UTC offset"
        ) from exc
    return local.reindex(parsed.index).dt.tz_convert(site_tz)


def _parse_timestamps(values: pd.Series, *, utc: bool) -> pd.Series:
    """Parse a time column, keeping every ISO 8601 row.

    Pandas infers one strftime pattern from the first row and turns rows that
    deviate from it into NaT, so "2024-10-27" (a midnight row written without a
    time) or "02:00+01:00" (no seconds) silently vanish from an otherwise ISO
    column. ISO 8601 is parsed as such; only rows it cannot read fall back to
    the inferred pattern, so non-ISO columns parse as before.
    """
    parsed = pd.to_datetime(values, errors="coerce", utc=utc, format="ISO8601")
    unparsed = parsed.isna() & values.notna()
    if unparsed.any():
        parsed[unparsed] = pd.to_datetime(values[unparsed], errors="coerce", utc=utc)
    return parsed


def _resolution_label(minutes: int) -> str:
    if minutes == 60:
        return "1h"
    if minutes % 60 == 0:
        return f"{minutes // 60}h"
    return f"{minutes}min"


def _infer_rows_per_day(timestamps: pd.Series) -> int:
    """Infer data resolution so validation_days means calendar days."""
    ordered = timestamps.dropna().drop_duplicates().sort_values()
    if len(ordered) < 2:
        return _HOURS_PER_DAY
    deltas = ordered.diff().dropna()
    if deltas.empty:
        return _HOURS_PER_DAY
    step_seconds = deltas.median().total_seconds()
    if step_seconds <= 0:
        return _HOURS_PER_DAY
    return max(1, int(round(24 * 60 * 60 / step_seconds)))


def _format_time_label(timestamp: pd.Timestamp) -> str:
    return f"{timestamp.hour:02d}:{timestamp.minute:02d}"


def _quantile_key(level: float) -> str:
    """Stable string key for a quantile level, e.g. 0.1 -> '0.1'."""
    return f"{level:g}"


def _chart_point(row: dict[str, Any]) -> dict[str, Any]:
    """Build a lightweight chart point, carrying band keys when present."""
    point: dict[str, Any] = {
        "t": row["t"],
        "day": row["day"],
        "actual": row["actual"],
        "forecasted": row["forecasted"],
    }
    for alias in ("p10", "p90"):
        if alias in row:
            point[alias] = row[alias]
    return point


def _native_dataframe(
    df: pd.DataFrame,
    *,
    time_column: str,
    numeric_columns: list[str],
    required_columns: list[str],
) -> tuple[pd.DataFrame, int]:
    """Sort and de-duplicate inputs while preserving native cadence."""
    source_rows_per_day = _infer_rows_per_day(df[time_column])
    native = (
        df[[time_column, *numeric_columns]]
        .sort_values(time_column)
        .groupby(time_column, as_index=False)
        .mean(numeric_only=True)
        .dropna(subset=required_columns)
    )
    return native, source_rows_per_day


def _find_time_column(columns: list[str]) -> str | None:
    preferred = ("DateTime", "datetime", "timestamp", "time", "date")
    lower_lookup = {column.lower(): column for column in columns}
    for name in preferred:
        match = lower_lookup.get(name.lower())
        if match is not None:
            return match
    return next(
        (
            column
            for column in columns
            if any(part in column.lower() for part in ("date", "time", "timestamp"))
        ),
        None,
    )


def _numeric(values: pd.Series) -> pd.Series:
    """Numeric values; unparsable cells and ±inf are missing."""
    numeric = pd.to_numeric(values, errors="coerce")
    return numeric.where(numeric.abs() != math.inf)


def _coerce_numeric(df: pd.DataFrame, columns: list[str]) -> pd.DataFrame:
    next_df = df.copy()
    for column in columns:
        next_df[column] = _numeric(next_df[column])
    return next_df.dropna(subset=columns)


def _check_issued_leads(
    issued_leads: dict[str, float], span_hours: float, span: str
) -> None:
    """A value used ``span_hours`` after an issue time must already be published."""
    short_leads = {
        name: lead for name, lead in issued_leads.items() if lead < span_hours
    }
    if short_leads:
        raise ValueError(
            f"Issued forecast(s) {short_leads} (lead hours) were not available at the "
            f"issue time for a {span_hours:g} h {span}; use a forecast issued "
            "at least that long before its valid time"
        )


def _calculate_metrics(
    actual: list[float],
    forecasted: list[float],
) -> dict[str, float]:
    return point_metrics(actual, forecasted)


def _load_selected_models(
    *,
    selected_algorithms: list[str],
    model_selection: dict[str, str],
    target_role: str,
    resolution_minutes: int,
    horizon_steps: int,
    covariate_columns: list[str] | None = None,
) -> dict[str, LoadedForecastModel]:
    """Load and validate selected models against experiment config.

    Phase 2+: Uses validate_inference_config() to check compatibility and
    store validated runtime config with each loaded model.
    """
    loaded: dict[str, LoadedForecastModel] = {}
    selected_set = set(selected_algorithms)

    for algorithm_id, model_id in model_selection.items():
        if algorithm_id not in selected_set:
            continue

        try:
            model = load_forecast_model(model_id)
        except ForecastModelRegistryError as exc:
            raise ValueError(
                f"Selected model '{model_id}' for algorithm "
                f"'{algorithm_id}' could not be loaded: {exc}"
            ) from exc

        manifest = model.manifest

        # Basic checks (algorithm, target role)
        if manifest.algorithm_id != algorithm_id:
            raise ValueError(
                f"Selected model '{model_id}' is for algorithm "
                f"'{manifest.algorithm_id}', not '{algorithm_id}'"
            )
        if manifest.target_role != target_role:
            raise ValueError(
                f"Selected model '{model_id}' targets role "
                f"'{manifest.target_role}', not '{target_role}'"
            )

        # Phase 2: Validate experiment config against model constraints
        experiment_config = {
            "horizon_steps": horizon_steps,
            "resolution_minutes": resolution_minutes,
            "covariate_columns": covariate_columns or [],
        }

        # This will raise InferenceConfigError if validation fails
        validated_config = validate_inference_config(manifest, experiment_config)

        # Store validated config for inference (Phase 3)
        # Note: LoadedForecastModel is frozen, so we attach via a dict wrapper
        model_with_config = {
            "model": model,
            "validated_config": validated_config,
        }

        loaded[algorithm_id] = model_with_config  # type: ignore[assignment]

    return loaded  # type: ignore[return-value]


def _baseline_column(columns: Iterable[str], target_column: str) -> str | None:
    """The nomination column scored as the external baseline, if any."""
    return next(
        (
            column
            for column in columns
            if column != target_column and _BASELINE_MARKER in column.lower()
        ),
        None,
    )


def _baseline_values(
    df: pd.DataFrame, baseline_column: str | None
) -> list[float | None]:
    if baseline_column is None:
        return [None] * len(df)
    baseline_series = pd.to_numeric(df[baseline_column], errors="coerce")
    return [
        round(float(value), 4) if pd.notna(value) else None
        for value in baseline_series.tolist()
    ]


def _load_role_input(
    series_input: dict[str, Any],
    site_tz: str | None = None,
    data_tz: str | None = None,
) -> tuple[str, str, pd.DataFrame]:
    role = str(series_input.get("role") or "").strip()
    csv_path = series_input.get("csv_path") or series_input.get("path")
    time_column = str(series_input.get("time_column") or "").strip()
    value_column = str(series_input.get("value_column") or "").strip()
    if not role or not csv_path or not time_column or not value_column:
        raise ValueError(
            "time_series_inputs require role, csv_path, time_column, and value_column"
        )

    raw = pd.read_csv(Path(str(csv_path)))
    missing = [
        column for column in (time_column, value_column) if column not in raw.columns
    ]
    if missing:
        raise ValueError(
            f"Time-series input column(s) not found for role '{role}': {missing}"
        )
    frame = raw.loc[:, [time_column, value_column]].copy()
    frame[time_column] = _to_site_clock(frame[time_column], site_tz, data_tz)
    frame[value_column] = _numeric(frame[value_column])
    frame = frame.dropna(subset=[time_column, value_column])
    if frame.empty:
        raise ValueError(f"Time-series input for role '{role}' has no valid rows")
    frame = (
        frame.sort_values(time_column)
        .groupby(time_column, as_index=False)
        .mean(numeric_only=True)
        .rename(columns={time_column: "timestamp", value_column: role})
    )
    return role, value_column, frame


def _role_based_dataframe(
    time_series_inputs: list[dict[str, Any]],
    *,
    target_role: str,
    site_tz: str | None = None,
    data_tz: str | None = None,
) -> tuple[pd.DataFrame, list[str], str]:
    loaded = [
        _load_role_input(series_input, site_tz, data_tz)
        for series_input in time_series_inputs
    ]
    roles = [role for role, _, _ in loaded]
    if target_role not in roles:
        raise ValueError(f"target_role '{target_role}' not found in time_series_inputs")

    target_frame = next(frame for role, _, frame in loaded if role == target_role)
    merged = target_frame.set_index("timestamp")
    target_index = merged.index
    for role, _, frame in loaded:
        if role == target_role:
            continue
        aligned = frame.set_index("timestamp").reindex(target_index)
        if role == "price":
            aligned = aligned.ffill().bfill()
        if aligned[role].isna().any():
            raise ValueError(
                f"Time-series role '{role}' cannot align to target timestamps"
            )
        merged[role] = aligned[role]
    return merged.reset_index(), roles, target_role


def run_forecasting_workflow(
    *,
    csv_path: str | Path | None = None,
    target_column: str = "",
    covariate_columns: list[str] | None = None,
    validation_days: int = 60,
    validation_window_days: int | None = None,
    forecast_horizon_steps: int | None = None,
    algorithm_ids: list[str] | None = None,
    kpi_ids: list[str] | None = None,
    time_column: str | None = None,
    time_series_inputs: list[dict[str, Any]] | None = None,
    target_role: str = "load",
    model_selection: dict[str, str] | None = None,
    quantile_levels: tuple[float, ...] | list[float] | None = None,
    backtest: dict[str, Any] | None = None,
    model_params: dict[str, dict[str, Any]] | None = None,
    lookback_days: dict[str, int | None] | None = None,
    forecast_horizon_hours: int | None = None,
    auto_candidates: list[str] | None = None,
    primary_metric: str | None = None,
    data_end: str | None = None,
    latitude: float | None = None,
    longitude: float | None = None,
    issued_covariates: dict[str, dict[str, Any]] | None = None,
    timezone: str | None = None,
    data_timezone: str | None = None,
    log_callback: Any = None,
) -> dict[str, Any]:
    """Run a stable notebook-shaped forecast over a selected dataset CSV.

    Model configuration:
        algorithm_ids: First id is the model to run; ``"auto"`` runs a
            validation-window tournament over ``auto_candidates`` (default:
            every available catalog model) and keeps the best by
            ``primary_metric``.
        model_params: Per-model parameters keyed by algorithm id; validated
            and clamped against the catalog spec.
        lookback_days: Per-model training window in days keyed by algorithm
            id. A present ``None`` means all history; a missing key uses the
            catalog default.
        forecast_horizon_hours: Horizon in hours (converted to rows at the
            dataset resolution); overrides ``forecast_horizon_steps``.

    Scoring follows operational issue times (see ``issue_windows``): a
    horizon of a day or more is issued once per validation day D, lead hours
    before D 00:00, and scored only on D. ``forecastRows`` holds the scored
    rows (one per validation timestamp); ``forecastWindows`` every issued
    forecast with its unscored lead/tail rows.

    Covariates named ``hour``/``weekday``/``holiday``/``solar_elevation``
    that the dataset lacks are computed from the timestamps (solar position
    at ``latitude``/``longitude``, default Eindhoven).

    Issue time on the site clock: with ``timezone`` (IANA, e.g. ``Europe/Amsterdam``)
    the time column becomes site-local timestamps before anything else. Issue
    windows, the validation start, the ``data_end`` cut and the day index then follow
    local dates (a DST day has 23 or 25 scored rows), calendar covariates use the
    local wall clock, and output timestamps carry their offset. Naive timestamps
    need ``data_timezone`` (how they were written, e.g. ``UTC``); offset timestamps
    do not. Without ``timezone`` nothing changes and ``data_timezone`` is ignored.

    Weather as issued: ``issued_covariates`` maps a covariate (observed, used
    for training and before each issue time) to ``{"column": <forecast
    column>, "lead_hours": <hours the forecast was available before its valid
    time>}``. From each issue time on, the forecast column replaces the
    observed one. A lead shorter than the forecast span is rejected: some
    scored hours would use a forecast published after the issue time.
    """
    import logging
    logger = logging.getLogger(__name__)

    def _log(msg: str) -> None:
        logger.info(msg)
        if log_callback is not None and callable(log_callback):
            log_callback(msg)

    _log(f"[Workflow] Starting forecasting workflow")
    site_tz = _validated_zone(timezone, "timezone") if timezone else None
    data_tz = (
        _validated_zone(data_timezone, "data_timezone")
        if site_tz and data_timezone
        else None
    )
    _log(f"[Workflow] Parameters: validation_days={validation_days}, forecast_horizon_steps={forecast_horizon_steps}")
    _log(f"[Workflow] Target: {target_column or target_role}, Covariates: {covariate_columns or []}")
    _log(f"[Workflow] Algorithms: {algorithm_ids or ['seasonal_naive']}")

    path = Path(csv_path) if csv_path is not None else None
    quantile_levels = tuple(
        sorted({round(float(level), 4) for level in (quantile_levels or ())})
    )
    requested_covariates = list(covariate_columns or [])
    if target_column and target_column in requested_covariates:
        raise ValueError("target_column cannot also be a covariate")
    reference_only = [
        column
        for column in requested_covariates
        if any(marker in column.lower() for marker in _REFERENCE_ONLY_MARKERS)
    ]
    if reference_only:
        raise ValueError(
            f"Covariate column(s) {reference_only} hold the nomination or are derived "
            "from it; they are a scoring reference only and cannot be model inputs"
        )
    target_role = target_role or "load"
    # Calendar covariates the data does not provide are computed once the rows are final.
    original_covariates = list(requested_covariates)
    computed_covariates: list[str] = []
    issued_specs = dict(issued_covariates or {})
    unknown_issued = [name for name in issued_specs if name not in requested_covariates]
    if unknown_issued:
        raise ValueError(
            f"issued_covariates {unknown_issued} are not among the covariate columns"
        )
    if issued_specs and time_series_inputs:
        raise ValueError("issued_covariates need a dataset CSV, not role-based inputs")
    issued_columns: dict[str, str] = {}
    issued_leads: dict[str, float] = {}
    for name, spec in issued_specs.items():
        column = spec.get("column") if isinstance(spec, dict) else None
        lead = spec.get("lead_hours") if isinstance(spec, dict) else None
        if not isinstance(column, str) or not isinstance(lead, (int, float)):
            raise ValueError(
                f"issued_covariates['{name}'] needs a 'column' and numeric 'lead_hours'"
            )
        issued_columns[name] = column
        issued_leads[name] = float(lead)

    if time_series_inputs:
        _log(f"[Data] Loading {len(time_series_inputs)} role-based time series inputs")
        df, series_roles, target_column = _role_based_dataframe(
            time_series_inputs,
            target_role=target_role,
            site_tz=site_tz,
            data_tz=data_tz,
        )
        resolved_time_column = "timestamp"

        # Merge covariates from series_roles with explicitly requested covariate_columns
        role_covariates = [role for role in series_roles if role != target_role]

        # If covariate_columns was explicitly provided, load them from the CSV
        if requested_covariates and csv_path is not None and Path(csv_path).exists():
            _log(f"[Data] Loading {len(requested_covariates)} covariate column(s) from dataset CSV")
            raw_csv = pd.read_csv(Path(csv_path))
            computed_covariates = computed_calendar_covariates(
                requested_covariates, raw_csv.columns
            )

            # Find available covariates in the CSV
            available_covariates = [col for col in requested_covariates if col in raw_csv.columns]
            missing_covariates = [
                col
                for col in requested_covariates
                if col not in raw_csv.columns and col not in computed_covariates
            ]

            if missing_covariates:
                _log(f"[Data] Warning: Covariate column(s) not found in CSV: {missing_covariates}")

            if available_covariates:
                # Load time column from CSV
                csv_time_col = time_column or _find_time_column(list(raw_csv.columns))
                if csv_time_col and csv_time_col in raw_csv.columns:
                    covariate_df = raw_csv[[csv_time_col, *available_covariates]].copy()
                    covariate_df[csv_time_col] = _to_site_clock(
                        covariate_df[csv_time_col], site_tz, data_tz
                    )
                    covariate_df = covariate_df.dropna(subset=[csv_time_col]).rename(columns={csv_time_col: "timestamp"})
                    for column in available_covariates:
                        covariate_df[column] = _numeric(covariate_df[column])

                    # Merge covariates into the main dataframe
                    df = df.merge(covariate_df, on="timestamp", how="left")
                    unaligned = [c for c in available_covariates if df[c].isna().any()]
                    if unaligned:
                        raise ValueError(
                            f"Dataset covariate column(s) {unaligned} cannot align to "
                            "target timestamps"
                        )

                    # Update requested_covariates to include loaded ones (preserve order)
                    requested_covariates = role_covariates + [
                        c for c in available_covariates if c not in role_covariates
                    ]
                    _log(f"[Data] Merged {len(available_covariates)} covariate(s) from dataset CSV")
                else:
                    _log(f"[Data] Warning: Could not find time column in CSV to merge covariates")
                    requested_covariates = role_covariates
            else:
                requested_covariates = role_covariates
        else:
            computed_covariates = computed_calendar_covariates(requested_covariates, series_roles)
            requested_covariates = role_covariates

        numeric_columns = [target_column, *requested_covariates]
        required_numeric_columns = [target_column]
        path_name = "role-based inputs"
        _log(f"[Data] Loaded roles: {series_roles}, target: {target_column}, covariates: {requested_covariates}")
    else:
        if path is None or not path.exists():
            raise FileNotFoundError(f"Dataset file not found: {path}")
        raw = pd.read_csv(path)
        if target_column not in raw.columns:
            raise ValueError(f"Target column '{target_column}' not found in dataset")

        resolved_time_column = time_column or _find_time_column(list(raw.columns))
        if resolved_time_column is None or resolved_time_column not in raw.columns:
            raise ValueError("Dataset must include a date/time column")

        computed_covariates = computed_calendar_covariates(requested_covariates, raw.columns)
        requested_covariates = [
            column for column in requested_covariates if column not in computed_covariates
        ]
        missing_covariates = [
            column for column in requested_covariates if column not in raw.columns
        ]
        if missing_covariates:
            raise ValueError(f"Covariate column(s) not found: {missing_covariates}")

        missing_issued = [c for c in issued_columns.values() if c not in raw.columns]
        if missing_issued:
            raise ValueError(f"Issued forecast column(s) not found: {missing_issued}")
        needed_columns = [resolved_time_column, target_column, *requested_covariates]
        extra_columns = [
            column
            for column in raw.columns
            if column not in needed_columns
            and (
                _BASELINE_MARKER in column.lower()
                or column in issued_columns.values()
            )
        ]
        df = raw.loc[:, needed_columns + extra_columns].copy()
        df[resolved_time_column] = _to_site_clock(
            df[resolved_time_column], site_tz, data_tz
        )
        df = df.dropna(subset=[resolved_time_column]).sort_values(resolved_time_column)
        required_numeric_columns = [target_column, *requested_covariates]
        optional_numeric_columns = [
            column
            for column in df.columns
            if column
            not in [resolved_time_column, target_column, *requested_covariates]
        ]
        df = _coerce_numeric(df, required_numeric_columns)
        for column in optional_numeric_columns:
            df[column] = _numeric(df[column])
        numeric_columns = [
            target_column,
            *requested_covariates,
            *optional_numeric_columns,
        ]
        series_roles = [target_role, *requested_covariates]
        path_name = path.name

    if df.empty:
        raise ValueError("Dataset has no valid rows after parsing target/covariates")

    _log(f"[Data] Aligning to native cadence")
    df, source_rows_per_day = _native_dataframe(
        df,
        time_column=resolved_time_column,
        numeric_columns=numeric_columns,
        required_columns=required_numeric_columns,
    )
    if df.empty:
        raise ValueError("Dataset has no valid rows after native cadence alignment")

    if data_end:
        # A test range that ends before the data does: drop everything after it, so the validation
        # window (the trailing rows) is exactly the chosen test range and training is everything before.
        # In site-clock mode the frame is site-local, so a date cutoff lands on local
        # midnight; otherwise it is read in the data's own clock.
        cutoff = pd.Timestamp(data_end)
        stamps = df[resolved_time_column]
        if getattr(stamps.dt, "tz", None) is not None and cutoff.tzinfo is None:
            cutoff = cutoff.tz_localize(
                stamps.dt.tz, ambiguous=False, nonexistent="shift_forward"
            )
        df = df[stamps < cutoff].reset_index(drop=True)
        _log(f"[Data] Test range ends before {data_end}: {len(df)} rows kept")
        if df.empty:
            raise ValueError(f"Dataset has no rows before the test end {data_end}")

    rows_per_day = source_rows_per_day
    resolution_minutes = max(1, int(round(_MINUTES_PER_DAY / rows_per_day)))
    resolution = _resolution_label(resolution_minutes)
    requested_validation_days = max(int(validation_window_days or validation_days), 1)
    if site_tz is not None:
        # Whole local days, so a DST day (23/25 rows) neither leaks nor loses an hour.
        wall = df[resolved_time_column].dt.tz_localize(None)
        first_day = wall.iloc[-1].normalize() - timedelta(
            days=requested_validation_days - 1
        )
        validation_rows = int((wall >= first_day).sum())
    else:
        validation_rows = requested_validation_days * rows_per_day
    _log(f"[Data] Dataset shape: {len(df)} rows, {rows_per_day} rows/day, resolution: {resolution}")
    _log(f"[Data] Validation window: {requested_validation_days} days = {validation_rows} rows")
    if validation_rows <= 0:
        raise ValueError("Dataset must contain at least two rows for forecasting")
    if len(df) <= validation_rows:
        raise ValueError(
            "Dataset is too short for the requested validation period: "
            f"requested {requested_validation_days} day(s) "
            f"({validation_rows} validation rows at {rows_per_day} rows/day), "
            f"but only {len(df)} valid row(s) are available. "
            "Choose a shorter validation period or upload a longer dataset."
        )
    train_rows = len(df) - validation_rows
    if train_rows < rows_per_day:
        raise ValueError(
            "Dataset must contain at least one full training day before the "
            "validation period: "
            f"requested {requested_validation_days} validation day(s) and "
            f"found {train_rows} training row(s), with {rows_per_day} rows/day."
        )

    if forecast_horizon_hours:
        requested_horizon_steps = _hours_to_rows(forecast_horizon_hours, rows_per_day)
    else:
        requested_horizon_steps = int(forecast_horizon_steps or rows_per_day)
    timestamps: list[pd.Timestamp] = df[resolved_time_column].tolist()
    windows, lead_rows = plan_issue_windows(
        timestamps,
        train_rows=train_rows,
        horizon_rows=requested_horizon_steps,
        rows_per_day=rows_per_day,
    )
    horizon_hours = _rows_to_hours(requested_horizon_steps, rows_per_day)
    issue_lead_hours = _rows_to_hours(lead_rows, rows_per_day)
    schedule = tuple((window.origin, window.steps) for window in windows)
    schedule_rows = sum(steps for _, steps in schedule)
    # Models fit only on rows before the first issue time.
    fit_rows = windows[0].origin
    schedule_end = max(origin + steps for origin, steps in schedule)
    extension_rows = max(0, schedule_end - len(df))
    row_step = pd.Timedelta(days=1) / rows_per_day
    row_timestamps = timestamps + [
        timestamps[-1] + row_step * offset for offset in range(1, extension_rows + 1)
    ]
    _log(
        f"[Issue] {len(windows)} forecast(s) of {horizon_hours} h, issued "
        f"{issue_lead_hours} h before each scored day; first issued at "
        f"{timestamps[fit_rows].isoformat()}"
    )
    # A value used at row origin+k must have been published by the issue time,
    # so its forecast lead must cover the whole forecast span.
    row_hours = _HOURS_PER_DAY / rows_per_day
    span_hours = (max(steps for _, steps in schedule) - 1) * row_hours
    _check_issued_leads(issued_leads, span_hours, "forecast span")

    computed_arrays: dict[str, tuple[float, ...]] = {}
    if computed_covariates:
        site_latitude = DEFAULT_LATITUDE if latitude is None else float(latitude)
        site_longitude = DEFAULT_LONGITUDE if longitude is None else float(longitude)
        computed_arrays, holiday_source = calendar_covariates(
            row_timestamps,
            computed_covariates,
            latitude=site_latitude,
            longitude=site_longitude,
            timezone=site_tz or DEFAULT_TIMEZONE,
        )
        for name, series in computed_arrays.items():
            df[name] = list(series[: len(df)])
        _log(
            f"[Data] Computed calendar covariate(s) {computed_covariates} from timestamps "
            f"(site {site_latitude}, {site_longitude}"
            + (f"; holidays from the {holiday_source}" if holiday_source else "")
            + ")"
        )
    present_covariates = {*requested_covariates, *computed_covariates}
    requested_covariates = [
        column for column in original_covariates if column in present_covariates
    ] + [column for column in requested_covariates if column not in original_covariates]

    values = [float(value) for value in df[target_column].tolist()]
    actual_values = values[train_rows:]
    validation_df = df.iloc[train_rows:].copy()
    baseline_column = _baseline_column(validation_df.columns, target_column)
    baselines = _baseline_values(validation_df, baseline_column)

    requested_algorithms = list(algorithm_ids or ["seasonal_naive"])
    requested_model_id = requested_algorithms[0]
    is_auto = requested_model_id == AUTO_MODEL_ID
    model_selection = model_selection or {}
    model_params = model_params or {}
    if is_auto:
        run_ids = _auto_candidate_ids(
            auto_candidates, target_role=target_role, model_selection=model_selection
        )
        if not run_ids:
            raise ValueError("No forecasting model is available for the auto tournament")
        _log(f"[Model] Auto tournament candidates: {run_ids}")
    else:
        run_ids = [requested_model_id]
    _log(f"[Model] Selected algorithms: {requested_algorithms}")
    _log(f"[Model] Requested forecast horizon: {requested_horizon_steps} steps ({requested_horizon_steps * resolution_minutes} minutes)")
    _log(f"[Model] Model selection: {model_selection}")
    loaded_models = _load_selected_models(
        selected_algorithms=run_ids if is_auto else requested_algorithms,
        model_selection=model_selection,
        target_role=target_role,
        resolution_minutes=resolution_minutes,
        horizon_steps=requested_horizon_steps,
        covariate_columns=requested_covariates,
    )
    _log(f"[Model] Loaded {len(loaded_models)} model(s)")

    quantile_tuple = tuple(quantile_levels) if quantile_levels else ()
    values_tuple = tuple(values)
    first_stamp = df.iloc[0][resolved_time_column]
    # The Darts index stays in the data clock (a fixed-offset index would feed its
    # datetime encoders the wrong hour in summer).
    start_timestamp = (
        first_stamp.tz_convert(data_tz or "UTC").tz_localize(None).isoformat()
        if site_tz is not None
        else first_stamp.isoformat()
    )
    if extension_rows:
        _log(
            f"[Issue] The last forecast runs {extension_rows} row(s) past the data; dataset "
            "covariates hold their last value there (calendar covariates are computed)"
        )

    def _schedule_covariate(column: str) -> tuple[float, ...]:
        """Covariate over every scheduled row, including rows past the data end."""
        if column in computed_arrays:
            return computed_arrays[column]
        series = tuple(float(value) for value in df[column].tolist())
        return series + series[-1:] * extension_rows

    def _schedule_issued(name: str) -> tuple[float, ...]:
        """As-issued forecast for a covariate over every scheduled row."""
        column = issued_columns[name]
        series = tuple(float(value) for value in df[column].tolist())
        series = series + series[-1:] * extension_rows
        gaps = [row for row in range(fit_rows, schedule_end) if math.isnan(series[row])]
        if gaps:
            raise ValueError(
                f"Issued forecast column '{column}' has {len(gaps)} empty row(s) in "
                f"the forecast period (first at row {gaps[0]}); fill or shorten the "
                "test range"
            )
        return series

    def _run_candidate(algorithm_id: str) -> _CandidateRun:
        started = time.perf_counter()
        wrapper = loaded_models.get(algorithm_id)
        loaded: LoadedForecastModel | None = None
        horizon_steps = requested_horizon_steps
        candidate_covariates = list(requested_covariates)
        if wrapper is not None:
            loaded = wrapper["model"]  # type: ignore[index]
            validated_config = wrapper["validated_config"]  # type: ignore[index]
            # Phase 2: Use validated horizon (may differ from experiment request)
            validated_horizon = validated_config["horizon_steps"]
            if validated_horizon != horizon_steps:
                _log(
                    f"[Model] Validated horizon {validated_horizon} steps "
                    f"(experiment requested {horizon_steps})"
                )
            horizon_steps = validated_horizon
            _log(f"[Model] Forecast horizon: {horizon_steps} steps ({horizon_steps * resolution_minutes} minutes)")
            _log(f"[Inference] Using pre-trained model: {loaded.manifest.model_name} v{loaded.manifest.model_version}")
            _log(f"[Inference] Model artifact SHA256: {loaded.manifest.artifact_sha256[:12]}...")
            _log(f"[Inference] Model target role: {loaded.manifest.target_role}")
            # Phase 3: Use validated covariates (may be subset of requested)
            validated_covariates = validated_config["covariate_columns"]
            if set(validated_covariates) != set(requested_covariates):
                _log(
                    f"[Model] Validated covariates: {len(validated_covariates)} of {len(requested_covariates)} requested"
                )
            candidate_covariates = list(validated_covariates)
        else:
            _log(f"[Inference] Using baseline forecaster: {algorithm_id}")

        # A pre-trained model can declare covariates (e.g. weather features)
        # that the uploaded dataset does not contain. Drop those instead of
        # KeyError-ing on df[column]; the darts adapter tolerates missing
        # covariates and falls back to seasonal-naive if strictly needed.
        missing = [c for c in candidate_covariates if c not in df.columns]
        if missing:
            _log(
                f"[Inference] Model covariate(s) absent from dataset, skipping: "
                f"{missing}"
            )
        candidate_covariates = [c for c in candidate_covariates if c in df.columns]
        # Order is critical: it must match the order used during model training.
        covariate_arrays = {
            column: _schedule_covariate(column) for column in candidate_covariates
        }
        issued_arrays = {
            column: _schedule_issued(column)
            for column in candidate_covariates
            if column in issued_columns
        }
        if issued_arrays:
            _log(
                "[Inference] Weather as issued: "
                + ", ".join(f"{c} ← {issued_columns[c]}" for c in issued_arrays)
            )
        _log(f"[Inference] Covariate columns provided (ordered): {list(covariate_arrays.keys())}")
        if loaded is not None and hasattr(loaded.manifest, "feature_columns"):
            covariate_order = tuple(loaded.manifest.feature_columns)
            _log(f"[Inference] Using model manifest covariate order: {covariate_order}")
        else:
            covariate_order = tuple(candidate_covariates)
            _log(f"[Inference] Using requested covariate order: {covariate_order}")

        params = resolve_model_params(algorithm_id, model_params.get(algorithm_id))
        explicit_lookback = lookback_days is not None and algorithm_id in lookback_days
        if explicit_lookback:
            lookback = resolve_lookback_days(algorithm_id, lookback_days[algorithm_id])
        else:
            lookback = default_lookback_days(algorithm_id)
        # An artifact needs at least its trained input window; a longer (or all-history)
        # lookback is kept, a shorter or missing one is raised to that window.
        fixed_lookback = manifest_lookback_days(loaded.manifest) if loaded is not None else None
        too_short = (
            lookback is not None
            and fixed_lookback is not None
            and lookback < fixed_lookback
        )
        unset = lookback is None and not explicit_lookback
        if fixed_lookback is not None and (too_short or unset):
            if explicit_lookback:
                _log(
                    f"[Model] The {algorithm_id} artifact needs a {fixed_lookback}-day "
                    f"input window; the requested {lookback}-day lookback is raised "
                    "to it"
                )
            lookback = fixed_lookback
        lookback_rows = lookback * rows_per_day if lookback else None

        forecaster = build_forecaster(
            algorithm_id,
            loaded_model=loaded,
            want_quantiles=bool(quantile_levels),
        )
        context = ForecastContext(
            values=values_tuple,
            train_rows=fit_rows,
            rows_per_day=rows_per_day,
            horizon=schedule_rows,
            resolution_minutes=resolution_minutes,
            model_horizon_steps=horizon_steps,
            covariates=covariate_arrays,
            quantile_levels=quantile_tuple,
            covariate_order=covariate_order,
            start_timestamp=start_timestamp,
            params=params,
            lookback_rows=lookback_rows,
            windows=schedule,
            issued_covariates=issued_arrays,
        )
        _log(
            f"[Inference] Context: fit_rows={fit_rows}, issue_windows={len(schedule)}, "
            f"forecast_rows={schedule_rows}, validation_rows={len(actual_values)}, "
            f"model_horizon_steps={horizon_steps}, params={params}, lookback_days={lookback}"
        )
        _log(f"[Inference] Running forecaster: {forecaster.name}")
        result = forecaster.predict(context)
        _log(f"[Inference] Generated {len(result.point)} forecast points")
        if len(result.point) != schedule_rows:
            raise ValueError(
                f"{forecaster.name} produced {len(result.point)} forecast rows for "
                f"{schedule_rows} scheduled rows"
            )

        ran_model_id = algorithm_id
        fallback_reason: str | None = None
        if result.fallback_triggered:
            ran_model_id = "seasonal_naive"
            fallback_reason = result.fallback_reason or "Model fell back to seasonal-naive"
        elif loaded is None and forecaster.name != algorithm_id:
            ran_model_id = forecaster.name
            fallback_reason = (
                f"No trained '{algorithm_id}' model artifact was selected; "
                f"ran {forecaster.name} instead."
            )
        if fallback_reason:
            _log(
                f"[Inference] WARNING: fell back to baseline forecaster "
                f"(reason: {fallback_reason}); the selected model did NOT run"
            )
        if result.quantiles:
            _log(f"[Inference] Generated quantile bands: {list(result.quantiles.keys())}")

        # Only the rows of each issue window that fall on its day are scored.
        scored_point, scored_quantiles = _scored_forecast(result, windows, train_rows)
        full_metrics = _calculate_metrics(actual_values, scored_point)
        if scored_quantiles:
            full_metrics.update(probabilistic_metrics(actual_values, scored_quantiles))
        return _CandidateRun(
            algorithm_id=algorithm_id,
            ran_model_id=ran_model_id,
            forecaster=forecaster,
            result=result,
            scored_point=scored_point,
            scored_quantiles=scored_quantiles,
            loaded=loaded,
            horizon_steps=horizon_steps,
            covariates=candidate_covariates,
            covariate_arrays=covariate_arrays,
            issued_arrays=issued_arrays,
            params=result.effective_params or params,
            input_params=params,
            lookback_days=lookback,
            lookback_rows=lookback_rows,
            fallback_reason=fallback_reason,
            full_metrics=full_metrics,
            duration_sec=round(time.perf_counter() - started, 3),
        )

    runs: dict[str, _CandidateRun] = {}
    failures: dict[str, str] = {}
    for algorithm_id in run_ids:
        if not is_auto:
            runs[algorithm_id] = _run_candidate(algorithm_id)
            continue
        try:
            runs[algorithm_id] = _run_candidate(algorithm_id)
        except Exception as exc:  # noqa: BLE001 — one bad candidate must not sink auto
            failures[algorithm_id] = str(exc) or exc.__class__.__name__
            _log(f"[Auto] Candidate {algorithm_id} failed: {failures[algorithm_id]}")
    if not runs:
        raise ValueError(
            "Every auto tournament candidate failed: "
            + "; ".join(f"{key}: {error}" for key, error in failures.items())
        )

    ranking_metric = _ranking_metric(primary_metric, kpi_ids, runs.values())
    higher_is_better = metric_higher_is_better(ranking_metric)
    # Stable sort: ties keep candidate order.
    ranked = sorted(
        runs.values(),
        key=lambda run: (
            -run.full_metrics[ranking_metric]
            if higher_is_better
            else run.full_metrics[ranking_metric]
        ),
    )
    chosen = ranked[0]
    if is_auto:
        _log(
            f"[Auto] Winner: {chosen.algorithm_id} "
            f"({ranking_metric}={chosen.full_metrics[ranking_metric]})"
        )
    forecaster = chosen.forecaster
    primary_algorithm = chosen.algorithm_id
    primary_model = chosen.loaded
    horizon_steps = chosen.horizon_steps
    requested_covariates = chosen.covariates
    forecasted_values = chosen.scored_point
    quantile_bands = chosen.scored_quantiles or {}

    def _selected_metrics(full_metrics: dict[str, float]) -> dict[str, float]:
        selected = [
            kpi
            for kpi in (kpi_ids or list(_DEFAULT_KPIS))
            if kpi in _SUPPORTED_KPIS and kpi in full_metrics
        ]
        if not selected:
            selected = list(_DEFAULT_KPIS)
        return {kpi: full_metrics[kpi] for kpi in selected}

    metrics = _selected_metrics(chosen.full_metrics)
    _log(f"[Metrics] Calculated metrics: {metrics}")
    comparison = baseline_comparison(
        actual_values,
        forecasted_values,
        baselines,
        block_rows=BOOTSTRAP_BLOCK_DAYS * rows_per_day,
    )
    if comparison is not None:
        comparison["column"] = baseline_column
        _log(
            f"[Baseline] {baseline_column}: MAE {comparison['baseline']['mae']} "
            f"vs model {comparison['model']['mae']}, delta {comparison['mae_delta']} "
            f"(95% CI {comparison['mae_delta_ci95']}, "
            f"{'significant' if comparison['significant'] else 'not significant'})"
        )

    forecast_rows: list[dict[str, Any]] = []
    update_time = datetime.now(UTC).isoformat()
    as_of = update_time
    model_name = _baseline_model_name(forecaster.name)
    model_version = 1
    model_id: str | None = None
    artifact_sha256: str | None = None
    if primary_model is not None:
        model_name = primary_model.manifest.model_name
        model_version = primary_model.manifest.model_version
        model_id = primary_model.manifest.model_id
        artifact_sha256 = primary_model.manifest.artifact_sha256
    if site_tz is not None:
        local_days = validation_df[resolved_time_column].dt.tz_localize(None).dt.normalize()
        day_numbers = [int(code) + 1 for code in pd.factorize(local_days)[0]]
    else:
        day_numbers = [(i // rows_per_day) + 1 for i in range(len(validation_df))]
    for offset, (_, row) in enumerate(validation_df.iterrows()):
        timestamp = row[resolved_time_column]
        actual = round(float(actual_values[offset]), 4)
        forecasted = round(float(forecasted_values[offset]), 4)
        row_data: dict[str, Any] = {
            "timestamp": timestamp.isoformat(),
            "validTime": timestamp.isoformat(),
            "t": f"D{day_numbers[offset]} {_format_time_label(timestamp)}",
            "day": day_numbers[offset],
            "hour": int(timestamp.hour),
            "actual": actual,
            "forecasted": forecasted,
            "forecast": forecasted,
            "error": round(forecasted - actual, 4),
            "absoluteError": round(abs(forecasted - actual), 4),
            "targetRole": target_role,
            "modelName": model_name,
            "modelVersion": model_version,
            "modelId": model_id,
            "algorithmId": primary_algorithm,
            "updateTime": update_time,
            "asOf": as_of,
        }
        if baselines[offset] is not None:
            row_data["baseline"] = baselines[offset]
        if quantile_bands:
            row_data["quantiles"] = {
                _quantile_key(level): band[offset]
                for level, band in quantile_bands.items()
            }
            for alias, level in (("p10", 0.1), ("p50", 0.5), ("p90", 0.9)):
                if level in quantile_bands:
                    row_data[alias] = quantile_bands[level][offset]
        for column in requested_covariates:
            row_data[column] = round(float(row[column]), 4)
        forecast_rows.append(row_data)

    per_algorithm: dict[str, dict[str, Any]] = {}
    for algorithm_id in run_ids if is_auto else requested_algorithms:
        if algorithm_id in failures:
            per_algorithm[algorithm_id] = {
                "status": "failed",
                "error": failures[algorithm_id],
                "updateTime": update_time,
            }
            continue
        # Non-primary ids of a legacy multi-algorithm request are not run;
        # they mirror the primary run as before.
        run = runs.get(algorithm_id)
        source = run or chosen
        manifest = source.loaded.manifest if source.loaded is not None else None
        per_algorithm[algorithm_id] = {
            "status": "completed",
            "model": manifest.model_id
            if manifest is not None
            else "seasonal-naive-24h"
            if source.forecaster.name == "seasonal_naive"
            else _baseline_model_name(source.forecaster.name),
            "modelName": manifest.model_name
            if manifest is not None
            else _baseline_model_name(source.forecaster.name),
            "modelVersion": manifest.model_version if manifest is not None else 1,
            "modelId": manifest.model_id
            if manifest is not None
            else model_selection.get(algorithm_id),
            "artifactSha256": manifest.artifact_sha256
            if manifest is not None
            else None,
            "horizon": f"{source.horizon_steps} steps",
            "resolution": resolution,
            "targetColumn": target_column,
            "targetRole": target_role,
            "covariateColumns": source.covariates,
            "updateTime": update_time,
            "kpis": _selected_metrics(source.full_metrics),
            "params": source.params,
            "lookbackDays": source.lookback_days,
        }
        if run is not None:
            # True means the selected model did NOT run and metrics come
            # from the baseline it fell back to.
            per_algorithm[algorithm_id]["inferenceFallback"] = (
                run.fallback_reason is not None
            )
            if run.fallback_reason:
                per_algorithm[algorithm_id]["inferenceFallbackReason"] = (
                    run.fallback_reason
                )

    output: dict[str, Any] = {
        "metrics": metrics,
        "chartData": [
            _chart_point(row)
            for row in forecast_rows
        ],
        "forecastRows": forecast_rows,
        "forecastWindows": _forecast_windows(
            windows,
            chosen.result,
            row_timestamps=row_timestamps,
            values=values,
            horizon_hours=horizon_hours,
        ),
        "rawOutput": (
            "Dataset-backed forecasting completed with notebook-style time split "
            f"({train_rows} train rows, {validation_rows} validation rows). "
            f"Model: {model_name}"
            + (" (auto tournament winner)." if is_auto else ".")
        ),
        "forecastConfig": {
            "dataset": path_name,
            "timeColumn": resolved_time_column,
            "targetColumn": target_column,
            "covariateColumns": requested_covariates,
            "validationDays": int(requested_validation_days),
            "validationWindowDays": int(requested_validation_days),
            "rowsPerDay": int(rows_per_day),
            "sourceRowsPerDay": int(source_rows_per_day),
            "resolution": resolution,
            "resolutionMinutes": int(resolution_minutes),
            "forecastHorizonSteps": int(horizon_steps),
            "forecastHorizonMinutes": int(horizon_steps * resolution_minutes),
            "forecastHorizonLabel": (
                f"{horizon_steps} steps at {resolution.replace('min', ' min')}"
            ),
            "issueLeadHours": issue_lead_hours,
            "computedCovariates": computed_covariates,
            "issuedCovariates": issued_specs,
            "modelType": forecaster.name,
            "modelId": model_id,
            "modelName": model_name,
            "modelVersion": model_version,
            "algorithmId": primary_algorithm,
            "requestedModelId": requested_model_id,
            "modelParams": chosen.params,
            "lookbackDays": chosen.lookback_days,
            "artifactSha256": artifact_sha256,
            "targetRole": target_role,
            "seriesRoles": series_roles,
            "quantileLevels": [float(level) for level in quantile_levels],
            "updateTime": update_time,
            "asOf": as_of,
        },
        "split": {
            "mode": "time",
            "trainRows": int(train_rows),
            "validationRows": int(validation_rows),
            "trainStart": df.iloc[0][resolved_time_column].isoformat(),
            "trainEnd": df.iloc[train_rows - 1][resolved_time_column].isoformat(),
            "validationStart": validation_df.iloc[0][resolved_time_column].isoformat(),
            "validationEnd": validation_df.iloc[-1][resolved_time_column].isoformat(),
        },
        "perAlgorithm": per_algorithm,
        "baselineComparison": comparison,
    }

    backtest_summary: dict[str, Any] | None = None
    if backtest is not None:
        backtest_timestamps = [ts.isoformat() for ts in timestamps]
        backtest_horizon = (
            _hours_to_rows(backtest["horizon_hours"], rows_per_day)
            if backtest.get("horizon_hours")
            else int(backtest.get("horizon") or horizon_steps)
        )
        backtest_stride = (
            _hours_to_rows(backtest["stride_hours"], rows_per_day)
            if backtest.get("stride_hours")
            else int(backtest.get("stride") or rows_per_day)
        )
        backtest_windows = int(backtest["windows"]) if backtest.get("windows") else None
        _check_issued_leads(
            issued_leads, (backtest_horizon - 1) * row_hours, "backtest fold"
        )
        _log(
            f"[Backtest] {backtest_windows or 'forward'} window(s), horizon "
            f"{backtest_horizon} rows, stride {backtest_stride} rows"
        )
        output["backtest"] = historical_forecasts(
            forecaster=forecaster,
            values=values,
            rows_per_day=rows_per_day,
            resolution_minutes=resolution_minutes,
            horizon=backtest_horizon,
            stride=backtest_stride,
            start=backtest.get("start"),
            model_horizon_steps=horizon_steps,
            quantile_levels=quantile_levels,
            timestamps=backtest_timestamps,
            windows=backtest_windows,
            params=chosen.input_params,
            lookback_rows=chosen.lookback_rows,
            covariates=chosen.covariate_arrays,
            issued_covariates=chosen.issued_arrays,
        )
        backtest_summary = {
            "windows": output["backtest"]["folds"],
            "requested_windows": backtest_windows,
            "horizon_rows": backtest_horizon,
            "stride_rows": backtest_stride,
        }

    output["effective_config"] = {
        "requested_model_id": requested_model_id,
        "chosen_model_id": chosen.ran_model_id,
        "candidate_model_id": chosen.algorithm_id,
        "model_params": chosen.params,
        "lookback_days": chosen.lookback_days,
        "fallback_reason": chosen.fallback_reason,
        "primary_metric": ranking_metric,
        "horizon_steps": int(horizon_steps),
        "horizon_hours": horizon_hours,
        "issue_lead_hours": issue_lead_hours,
        "computed_covariates": computed_covariates,
        "issued_covariates": issued_specs,
        "validation_days": int(requested_validation_days),
        "quantile_levels": [float(level) for level in quantile_levels],
        "scores": chosen.full_metrics,
        "backtest": backtest_summary,
        "baseline": comparison,
    }
    if site_tz is not None:
        output["effective_config"]["timezone"] = site_tz
        output["effective_config"]["data_timezone"] = data_tz
    if is_auto:
        output["model_selection_report"] = _selection_report(
            run_ids=run_ids,
            runs=runs,
            failures=failures,
            ranked=ranked,
            ranking_metric=ranking_metric,
            requested_metric=primary_metric,
        )

    return output


def _hours_to_rows(hours: float, rows_per_day: int) -> int:
    """Convert a duration in hours to rows at the dataset resolution."""
    return max(1, int(round(float(hours) * rows_per_day / _HOURS_PER_DAY)))


def _rows_to_hours(rows: int, rows_per_day: int) -> int | float:
    """Duration of ``rows`` in hours; an int when whole."""
    hours = rows * _HOURS_PER_DAY / rows_per_day
    return int(hours) if float(hours).is_integer() else round(hours, 4)


def _scored_forecast(
    result: ForecastResult,
    windows: list[IssueWindow],
    first_scored_row: int,
) -> tuple[list[float], dict[float, list[float]] | None]:
    """Scored rows of every issue window, one value per validation row in order."""
    point: list[float] = []
    quantiles = {level: [] for level in result.quantiles} if result.quantiles else None
    offset = 0
    next_row = first_scored_row
    for window in windows:
        if window.scored_start != next_row:
            raise ValueError("Issue windows must score consecutive validation rows")
        start = offset + window.scored_start - window.origin
        end = offset + window.scored_end - window.origin
        point.extend(result.point[start:end])
        if quantiles is not None:
            for level, band in quantiles.items():
                band.extend(result.quantiles[level][start:end])  # type: ignore[index]
        offset += window.steps
        next_row = window.scored_end
    return point, quantiles


def _forecast_windows(
    windows: list[IssueWindow],
    result: ForecastResult,
    *,
    row_timestamps: list[pd.Timestamp],
    values: list[float],
    horizon_hours: int | float,
) -> list[dict[str, Any]]:
    """Every issued forecast with all its rows; only rows on its day are scored."""
    bands = result.quantiles or {}
    lower, upper = bands.get(0.1), bands.get(0.9)
    payload: list[dict[str, Any]] = []
    offset = 0
    for window in windows:
        rows: list[dict[str, Any]] = []
        for step in range(window.steps):
            row = window.origin + step
            index = offset + step
            rows.append(
                {
                    "timestamp": row_timestamps[row].isoformat(),
                    "forecasted": result.point[index],
                    "p10": lower[index] if lower is not None else None,
                    "p90": upper[index] if upper is not None else None,
                    "actual": round(values[row], 4) if row < len(values) else None,
                    "scored": window.scored_start <= row < window.scored_end,
                }
            )
        payload.append(
            {
                "day": window.day.isoformat(),
                "issued_at": row_timestamps[window.origin].isoformat(),
                "horizon_hours": horizon_hours,
                "rows": rows,
            }
        )
        offset += window.steps
    return payload


def _baseline_model_name(forecaster_name: str) -> str:
    """Display name of a fit-on-history forecaster, e.g. ``seasonal-naive``."""
    return forecaster_name.replace("_", "-")


@dataclass
class _CandidateRun:
    """One model's forecast over the validation window."""

    algorithm_id: str
    ran_model_id: str
    forecaster: Forecaster
    result: ForecastResult
    scored_point: list[float]
    scored_quantiles: dict[float, list[float]] | None
    loaded: LoadedForecastModel | None
    horizon_steps: int
    covariates: list[str]
    covariate_arrays: dict[str, tuple[float, ...]]
    issued_arrays: dict[str, tuple[float, ...]]
    params: dict[str, Any]
    input_params: dict[str, Any]
    lookback_days: int | None
    lookback_rows: int | None
    fallback_reason: str | None
    full_metrics: dict[str, float]
    duration_sec: float


def _auto_candidate_ids(
    requested: list[str] | None,
    *,
    target_role: str,
    model_selection: dict[str, str],
) -> list[str]:
    """Tournament candidates: explicit list, else every available catalog model.

    Pretrained candidates only take part when a registry artifact was
    selected for them; without one they would silently run seasonal-naive.
    """
    ids = requested if requested is not None else catalog_auto_candidates(target_role)
    unique: list[str] = []
    for model_id in ids:
        spec = get_model_spec(model_id)
        if model_id == AUTO_MODEL_ID or model_id in unique or spec is None:
            continue
        if spec.pretrained and model_id not in model_selection:
            continue
        unique.append(model_id)
    return unique


def _ranking_metric(
    primary_metric: str | None,
    kpi_ids: list[str] | None,
    runs: Iterable[_CandidateRun],
) -> str:
    """Metric used to rank candidates; must exist for every completed run."""
    completed = list(runs)
    for metric in (primary_metric, *(kpi_ids or []), "rmse"):
        if (
            metric
            and metric != "coverage"
            and all(metric in run.full_metrics for run in completed)
        ):
            return metric
    return "rmse"


def _selection_report(
    *,
    run_ids: list[str],
    runs: dict[str, _CandidateRun],
    failures: dict[str, str],
    ranked: list[_CandidateRun],
    ranking_metric: str,
    requested_metric: str | None,
) -> dict[str, Any]:
    """Auditable record of every tournament candidate and the winner."""
    ranks = {run.algorithm_id: index + 1 for index, run in enumerate(ranked)}
    candidates: list[dict[str, Any]] = []
    for model_id in run_ids:
        run = runs.get(model_id)
        if run is None:
            candidates.append(
                {
                    "model_id": model_id,
                    "status": "failed",
                    "error": failures.get(model_id),
                    "score": None,
                    "rank": None,
                }
            )
            continue
        candidates.append(
            {
                "model_id": model_id,
                "ran_model_id": run.ran_model_id,
                "status": "completed",
                "score": run.full_metrics[ranking_metric],
                "rank": ranks[model_id],
                "metrics": run.full_metrics,
                "params": run.params,
                "lookback_days": run.lookback_days,
                "fallback_reason": run.fallback_reason,
                "duration_sec": run.duration_sec,
            }
        )
    winner = ranked[0]
    return {
        "primary_metric": ranking_metric,
        "requested_primary_metric": requested_metric,
        "higher_is_better": metric_higher_is_better(ranking_metric),
        "winner": winner.algorithm_id,
        "chosen_model_id": winner.ran_model_id,
        "candidates": candidates,
    }
