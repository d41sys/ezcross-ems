"""Service for managing Forecast Workbench tasks, profiling, execution, and schedules."""

from __future__ import annotations

import asyncio
import bisect
import csv
import hashlib
import io
import logging
import math
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, cast
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ezcross_engine.forecasting.calendar_features import (
    DEFAULT_LATITUDE,
    DEFAULT_LONGITUDE,
    computed_calendar_covariates,
)
from ezcross_engine.forecasting.catalog import (
    AUTO_MODEL_ID,
    DEFAULT_ENGINE_ID,
    INNOVA_M1_MODEL_ID,
    auto_candidates,
    default_lookback_days,
    find_pretrained_manifest,
    get_model_spec,
    manifest_required_covariates,
    model_availability,
    model_catalog,
    resolve_lookback_days,
    resolve_model_params,
)
from ezcross_engine.forecasting.issue_windows import issue_lead_hours
from ezcross_engine.registry import list_engines
from fastapi import HTTPException, status
from pydantic import ValidationError
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.dataset import Dataset
from app.models.enums import DatasetCategory, FileType
from app.models.experiment import Experiment
from app.models.experiment_schedule import ExperimentSchedule
from app.models.forecast_task import ForecastTask
from app.repositories.experiment_repository import (
    create_experiment,
)
from app.schemas.forecast_task import (
    DEFAULT_FEATURE_PACKS,
    DEFAULT_METRICS,
    DEFAULT_PRIMARY_METRIC,
    ForecastCrawlRequest,
    ForecastTaskCreate,
    ForecastTaskResponse,
    ForecastTaskUpdate,
    ForecastType,
    HistoricalCrawlRequest,
    IssuedCovariate,
    ProfileRequest,
    ScheduleRequest,
)
from app.services.calculations.forecast_eda import (
    calculate_forecast_eda,
    parse_finite_float,
    parse_wallclock_timestamp,
    resolve_forecast_columns,
)
from app.services.experiment_command_service import enqueue_experiment
from app.services.innova_m1_service import m1_paths
from app.services.library_service import UPLOAD_DIR, LibraryService
from app.services.time_of_day import with_time_of_day

logger = logging.getLogger(__name__)


def _forecast_type(task: ForecastTask) -> ForecastType:
    """Return the task's forecast type narrowed to its schema literal.

    The column is a plain string, but values are validated against
    ``ForecastType`` by the request schemas on every write.
    """
    return cast(ForecastType, task.forecast_type)


async def enrich_task_response(
    db: AsyncSession,
    task: ForecastTask,
) -> ForecastTaskResponse:
    """Attach latest experiment summary if present and return ForecastTaskResponse."""
    latest_exp_dict: dict[str, Any] | None = None
    if task.latest_experiment_id:
        stmt = select(Experiment).where(Experiment.id == task.latest_experiment_id)
        res = await db.execute(stmt)
        exp = res.scalar_one_or_none()
        if exp:
            latest_exp_dict = {
                "id": exp.id,
                "status": exp.status.value
                if hasattr(exp.status, "value")
                else str(exp.status),
                "results": exp.results,
                "completed_at": exp.completed_at.isoformat()
                if exp.completed_at
                else None,
                "started_at": exp.started_at.isoformat() if exp.started_at else None,
                "metrics": (exp.results or {}).get("metrics")
                if isinstance(exp.results, dict)
                else None,
                "valid_through": (exp.results or {}).get("valid_through")
                if isinstance(exp.results, dict)
                else None,
            }

    resp = ForecastTaskResponse.model_validate(task)
    resp.latest_experiment = latest_exp_dict
    return resp


async def list_forecast_tasks(
    db: AsyncSession,
    user_id: int,
    workspace_id: int | None = None,
) -> list[ForecastTask]:
    """List forecast tasks for user, optionally filtered by workspace."""
    stmt = select(ForecastTask).where(ForecastTask.owner_id == user_id)
    if workspace_id is not None:
        stmt = stmt.where(ForecastTask.workspace_id == workspace_id)
    stmt = stmt.order_by(ForecastTask.updated_at.desc())
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def get_forecast_task(
    db: AsyncSession,
    task_id: int,
    user_id: int,
) -> ForecastTask:
    """Get forecast task by ID, checking ownership."""
    stmt = select(ForecastTask).where(
        ForecastTask.id == task_id,
        ForecastTask.owner_id == user_id,
    )
    result = await db.execute(stmt)
    task = result.scalar_one_or_none()
    if task is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Forecast task not found",
        )
    return task


async def create_forecast_task(
    db: AsyncSession,
    user_id: int,
    data: ForecastTaskCreate,
) -> ForecastTask:
    """Create a new forecast task with type-safe defaults."""
    ft = data.forecast_type
    primary_metric = data.primary_metric or DEFAULT_PRIMARY_METRIC.get(ft, "rmse")
    metrics = data.metrics or DEFAULT_METRICS.get(ft, ["rmse", "mae"])
    feature_pack = data.feature_pack or (ft if data.use_multivariate else None)
    selected_covariates = data.selected_covariates or (
        DEFAULT_FEATURE_PACKS.get(ft, []) if data.use_multivariate else []
    )

    historical_source = dict(data.historical_source or {})
    if data.dataset_id is not None:
        provenance_block = await LibraryService.resolve_dataset_provenance_for_run(
            db,
            dataset_id=data.dataset_id,
            user_id=user_id,
            strict_missing=False,
        )
        if provenance_block and "dataset_provenance" in provenance_block:
            historical_source["dataset_provenance"] = provenance_block[
                "dataset_provenance"
            ]

    task = ForecastTask(
        workspace_id=data.workspace_id,
        owner_id=user_id,
        name=data.name.strip(),
        forecast_type=data.forecast_type,
        historical_source=historical_source,
        start_date=data.start_date,
        end_date=data.end_date,
        dataset_id=data.dataset_id,
        target_column=data.target_column,
        timestamp_column=data.timestamp_column,
        series_id_column=data.series_id_column,
        column_mappings=data.column_mappings or {},
        use_multivariate=data.use_multivariate,
        covariate_provider=data.covariate_provider,
        covariate_provider_config=data.covariate_provider_config or {},
        feature_pack=feature_pack,
        selected_covariates=selected_covariates,
        model_id=data.model_id or "auto",
        metrics=metrics,
        primary_metric=primary_metric,
        advanced_config=data.advanced_config
        or {
            "horizon_hours": 24,
            "quantiles": [0.1, 0.5, 0.9],
            "budget": "balanced",
            "pretrained_behavior": "zero_shot",
        },
        schedule_policy=data.schedule_policy,
    )

    db.add(task)
    await db.commit()
    await db.refresh(task)
    return task


async def update_forecast_task(
    db: AsyncSession,
    task_id: int,
    user_id: int,
    data: ForecastTaskUpdate,
) -> ForecastTask:
    """Update a forecast task, enforcing reset rules on type change and data change."""
    task = await get_forecast_task(db, task_id, user_id)

    # Detect forecast type change
    type_changed = (
        data.forecast_type is not None and data.forecast_type != task.forecast_type
    )

    # Detect dataset / date range change
    data_changed = (
        (data.dataset_id is not None and data.dataset_id != task.dataset_id)
        or (data.start_date is not None and data.start_date != task.start_date)
        or (data.end_date is not None and data.end_date != task.end_date)
    )

    if type_changed and data.forecast_type is not None:
        new_ft: ForecastType = data.forecast_type
        task.forecast_type = new_ft
        # Reset incompatible settings
        task.target_column = None
        task.primary_metric = DEFAULT_PRIMARY_METRIC.get(new_ft, "rmse")
        task.metrics = list(DEFAULT_METRICS.get(new_ft, ["rmse", "mae"]))
        task.feature_pack = new_ft if task.use_multivariate else None
        task.selected_covariates = (
            DEFAULT_FEATURE_PACKS.get(new_ft, []) if task.use_multivariate else []
        )
        task.eda_profile = None
        task.dataset_fingerprint = None

    if data_changed:
        task.eda_profile = None
        task.dataset_fingerprint = None

    # Apply other updates
    if data.name is not None:
        task.name = data.name.strip()
    if data.workspace_id is not None:
        task.workspace_id = data.workspace_id
    if data.historical_source is not None:
        task.historical_source = data.historical_source
    if data.start_date is not None:
        task.start_date = data.start_date
    if data.end_date is not None:
        task.end_date = data.end_date
    if data.dataset_id is not None:
        task.dataset_id = data.dataset_id
        provenance_block = await LibraryService.resolve_dataset_provenance_for_run(
            db,
            dataset_id=data.dataset_id,
            user_id=user_id,
            strict_missing=False,
        )
        if provenance_block and "dataset_provenance" in provenance_block:
            task.historical_source = {
                **(task.historical_source or {}),
                "dataset_provenance": provenance_block["dataset_provenance"],
            }
    if data.target_column is not None and not type_changed:
        task.target_column = data.target_column
    if data.timestamp_column is not None:
        task.timestamp_column = data.timestamp_column
    if data.series_id_column is not None:
        task.series_id_column = data.series_id_column
    if data.column_mappings is not None:
        task.column_mappings = data.column_mappings
    if data.use_multivariate is not None:
        task.use_multivariate = data.use_multivariate
        if not task.use_multivariate:
            task.covariate_provider = None
            task.feature_pack = None
            task.selected_covariates = []
        elif not task.selected_covariates:
            task.feature_pack = task.forecast_type
            task.selected_covariates = DEFAULT_FEATURE_PACKS.get(
                _forecast_type(task), []
            )
    if data.covariate_provider is not None:
        task.covariate_provider = data.covariate_provider
    if data.covariate_provider_config is not None:
        task.covariate_provider_config = data.covariate_provider_config
    if data.feature_pack is not None and not type_changed:
        task.feature_pack = data.feature_pack
    if data.selected_covariates is not None and not type_changed:
        task.selected_covariates = data.selected_covariates
    if data.model_id is not None:
        task.model_id = data.model_id
    if data.metrics is not None and not type_changed:
        task.metrics = list(data.metrics)
    if data.primary_metric is not None and not type_changed:
        task.primary_metric = data.primary_metric
    if data.advanced_config is not None:
        task.advanced_config = {**task.advanced_config, **data.advanced_config}
    if data.schedule_policy is not None:
        task.schedule_policy = data.schedule_policy

    await db.commit()
    await db.refresh(task)
    return task


async def delete_forecast_task(
    db: AsyncSession,
    task_id: int,
    user_id: int,
) -> None:
    """Delete a forecast task and its schedules."""
    task = await get_forecast_task(db, task_id, user_id)
    # Remove associated schedules
    await db.execute(
        delete(ExperimentSchedule).where(ExperimentSchedule.forecast_task_id == task.id)
    )
    await db.delete(task)
    await db.commit()


async def _load_rows_from_dataset(
    db: AsyncSession,
    dataset_id: int,
    user_id: int,
) -> list[dict[str, Any]]:
    """Load validated rows from an owned dataset CSV file."""
    stmt = select(Dataset).where(
        Dataset.id == dataset_id,
        Dataset.uploaded_by == user_id,
    )
    result = await db.execute(stmt)
    ds = result.scalar_one_or_none()
    if ds is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Dataset {dataset_id} not found",
        )

    upload_root = UPLOAD_DIR.resolve()
    file_path = (UPLOAD_DIR / ds.file_path).resolve()
    if (
        not file_path.is_relative_to(upload_root)
        or not file_path.exists()
        or not file_path.is_file()
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Dataset {dataset_id} file is unavailable",
        )

    def _read_csv_rows(path: Path) -> list[dict[str, Any]]:
        # Excel puts a byte order mark before the first column name.
        with open(path, encoding="utf-8-sig", errors="replace") as file:
            return [dict(row) for row in csv.DictReader(file)]

    try:
        rows = await asyncio.to_thread(_read_csv_rows, file_path)
    except OSError as exc:
        logger.exception("Unable to read dataset %s", dataset_id)
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Dataset {dataset_id} could not be read",
        ) from exc

    if not rows:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Dataset {dataset_id} contains no rows",
        )
    return rows


async def profile_forecast_task(
    db: AsyncSession,
    task_id: int,
    user_id: int,
    req: ProfileRequest,
) -> dict[str, Any]:
    """Calculate and persist EDA profile for task."""
    task = await get_forecast_task(db, task_id, user_id)

    dataset_id = req.dataset_id or task.dataset_id
    if not dataset_id:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Cannot profile without a selected dataset or historical source",
        )

    requested_target = req.target_column or task.target_column
    requested_timestamp = req.timestamp_column or task.timestamp_column
    series_id_col = req.series_id_column or task.series_id_column

    rows = await _load_rows_from_dataset(db, dataset_id, user_id)

    profile = calculate_forecast_eda(
        data=rows,
        target_column=requested_target,
        timestamp_column=requested_timestamp,
        series_id_column=series_id_col,
    )
    target_col = profile["target_column"]
    timestamp_col = profile["timestamp_column"]

    # Compute deterministic fingerprint
    raw_fingerprint = f"{dataset_id}:{target_col}:{timestamp_col}:{len(rows)}:{profile.get('duration')}"
    fingerprint = hashlib.sha256(raw_fingerprint.encode()).hexdigest()[:16]

    task.eda_profile = profile
    task.dataset_fingerprint = fingerprint
    task.dataset_id = dataset_id
    if target_col:
        task.target_column = target_col
    if timestamp_col:
        task.timestamp_column = timestamp_col
    if series_id_col:
        task.series_id_column = series_id_col

    await db.commit()
    await db.refresh(task)
    return profile


async def get_forecast_series(
    db: AsyncSession,
    task_id: int,
    user_id: int,
    day: date | None = None,
) -> dict[str, Any]:
    """Return the task target at native resolution for one calendar day.

    Days are wall-clock dates as written in the data (no timezone shifting).
    ``day=None`` selects the last day with data.
    """
    task = await get_forecast_task(db, task_id, user_id)
    if not task.dataset_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Forecast task has no dataset",
        )

    rows = await _load_rows_from_dataset(db, task.dataset_id, user_id)
    target_col, timestamp_col, _ = resolve_forecast_columns(
        rows, task.target_column, task.timestamp_column, task.series_id_column
    )

    by_day: dict[date, list[tuple[datetime, float | None]]] = {}
    if timestamp_col is not None:
        for row in rows:
            ts = parse_wallclock_timestamp(row.get(timestamp_col))
            if ts is None:
                continue
            value = (
                parse_finite_float(row.get(target_col))
                if target_col is not None
                else None
            )
            by_day.setdefault(ts.date(), []).append((ts, value))
    if not by_day:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Dataset has no parseable timestamps",
        )

    days = sorted(by_day)
    selected = day or days[-1]
    idx = bisect.bisect_left(days, selected)
    has_selected = idx < len(days) and days[idx] == selected
    next_idx = idx + 1 if has_selected else idx
    # Stable wall-clock ordering keeps file order for repeated (e.g. DST) times.
    points = sorted(by_day.get(selected, []), key=lambda p: p[0].replace(tzinfo=None))
    return {
        "date": selected,
        "points": [
            {"timestamp": ts.isoformat(), "value": value} for ts, value in points
        ],
        "prev_date": days[idx - 1] if idx > 0 else None,
        "next_date": days[next_idx] if next_idx < len(days) else None,
        "first_date": days[0],
        "last_date": days[-1],
    }


_DEFAULT_NGSI_ATTRIBUTE_BY_FORECAST_TYPE: dict[str, str] = {
    "electric_demand": "activePower",
    "pv_generation": "powerGeneration",
    "market_price": "electricityPrice",
    "heat_demand": "heatingDemand",
}

_DATASET_CATEGORY_BY_FORECAST_TYPE: dict[str, DatasetCategory] = {
    "electric_demand": DatasetCategory.DEMAND,
    "heat_demand": DatasetCategory.DEMAND,
    "pv_generation": DatasetCategory.PV,
    "market_price": DatasetCategory.TARIFF,
}


async def crawl_historical_data(
    db: AsyncSession,
    task_id: int,
    user_id: int,
    req: HistoricalCrawlRequest,
) -> dict[str, Any]:
    """Ingest historical telemetry from an ETSI GS CIM 009 NGSI-LD Context Broker."""
    task = await get_forecast_task(db, task_id, user_id)

    if req.start_date >= req.end_date:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="start_date must be strictly before end_date",
        )

    raw_broker_url = (
        req.broker_url or settings.NGSI_LD_BROKER_URL or settings.IOE_BASE_URL
    )
    if not raw_broker_url:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Historical IoE/NGSI-LD ingestion is unavailable: no NGSI-LD Context "
                "Broker URL is configured (provide broker_url or set NGSI_LD_BROKER_URL). "
                "No forecast data was generated."
            ),
        )

    from app.services.ioe.ngsi_ld_client import (
        NgsiLdConfigError,
        NgsiLdError,
        broker_auth_token,
        fetch_temporal_timeseries,
        validate_broker_url,
    )

    try:
        broker_url = validate_broker_url(raw_broker_url)
    except NgsiLdConfigError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc

    entity_id = req.entity_id or req.endpoint
    attribute = req.attribute or _DEFAULT_NGSI_ATTRIBUTE_BY_FORECAST_TYPE.get(
        task.forecast_type, "activePower"
    )
    tenant = req.tenant if req.tenant is not None else settings.NGSI_LD_TENANT

    try:
        observations = await asyncio.to_thread(
            fetch_temporal_timeseries,
            broker_url,
            entity_id=entity_id,
            attribute=attribute,
            start_iso=req.start_date,
            end_iso=req.end_date,
            tenant=tenant,
            auth_token=broker_auth_token(broker_url),
        )
    except NgsiLdConfigError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    except NgsiLdError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc

    if not observations:
        return {
            "status": "empty",
            "provider": req.provider,
            "broker_url": broker_url,
            "entity_id": entity_id,
            "attribute": attribute,
            "tenant": tenant,
            "dataset_id": None,
            "point_count": 0,
            "coverage": {"start": None, "end": None},
            "eda_profile": None,
        }

    csv_buf = io.StringIO()
    writer = csv.writer(csv_buf, lineterminator="\n")
    writer.writerow(["timestamp", attribute])
    for ts_iso, val in observations:
        writer.writerow([ts_iso, f"{val:.6f}"])
    csv_bytes = csv_buf.getvalue().encode("utf-8")

    safe_entity_slug = "".join(
        ch if ch.isalnum() or ch in {"-", "_"} else "_" for ch in entity_id
    )[:64]
    filename = f"ngsi_ld_{safe_entity_slug}_{attribute}.csv"
    rel_path, _full_path, content_hash, _dedup = (
        LibraryService.save_content_addressed_blob(
            csv_bytes,
            filename=filename,
            file_type=FileType.CSV,
            workspace_id=task.workspace_id,
            user_id=user_id,
        )
    )

    category = _DATASET_CATEGORY_BY_FORECAST_TYPE.get(
        task.forecast_type, DatasetCategory.OTHER
    )
    dataset = Dataset(
        workspace_id=task.workspace_id,
        name=f"NGSI-LD {entity_id} ({attribute})"[:255],
        description=(
            f"Ingested {len(observations)} observations from {broker_url} "
            f"[{req.start_date} .. {req.end_date}]"
        ),
        file_type=FileType.CSV,
        category=category,
        file_path=rel_path,
        file_size_bytes=len(csv_bytes),
        row_count=len(observations),
        metadata_={
            "content_hash": content_hash,
            "source": "ngsi-ld",
            "broker_url": broker_url,
            "entity_id": entity_id,
            "attribute": attribute,
            "tenant": tenant,
            "start_date": req.start_date,
            "end_date": req.end_date,
        },
        tags=["ngsi-ld", "ioe"],
        uploaded_by=user_id,
    )
    db.add(dataset)
    await db.flush()

    rows = [{"timestamp": ts_iso, attribute: str(val)} for ts_iso, val in observations]
    eda_profile: dict[str, Any] | None = None
    if len(rows) >= 2:
        eda_profile = calculate_forecast_eda(
            data=rows,
            target_column=attribute,
            timestamp_column="timestamp",
        )
        raw_fingerprint = (
            f"{dataset.id}:{attribute}:timestamp:{len(rows)}:"
            f"{eda_profile.get('duration')}"
        )
        task.dataset_fingerprint = hashlib.sha256(raw_fingerprint.encode()).hexdigest()[
            :16
        ]
        task.eda_profile = eda_profile

    task.dataset_id = dataset.id
    task.target_column = attribute
    task.timestamp_column = "timestamp"
    task.start_date = req.start_date
    task.end_date = req.end_date
    task.historical_source = {
        "kind": "api",
        "provider": req.provider,
        "endpoint": entity_id,
        "broker_url": broker_url,
        "entity_id": entity_id,
        "attribute": attribute,
        "tenant": tenant,
        "dataset_id": dataset.id,
        "start_date": req.start_date,
        "end_date": req.end_date,
    }

    await db.commit()
    await db.refresh(task)

    return {
        "status": "ingested",
        "provider": req.provider,
        "broker_url": broker_url,
        "entity_id": entity_id,
        "attribute": attribute,
        "tenant": tenant,
        "dataset_id": dataset.id,
        "point_count": len(observations),
        "coverage": {
            "start": observations[0][0],
            "end": observations[-1][0],
        },
        "eda_profile": eda_profile,
    }


async def crawl_forecast_data(
    db: AsyncSession,
    task_id: int,
    user_id: int,
    req: ForecastCrawlRequest,
) -> dict[str, Any]:
    """Crawl known-future weather covariates from the provider and summarise what came back."""
    task = await get_forecast_task(db, task_id, user_id)

    if req.latitude is None or req.longitude is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Latitude and longitude are required for Open-Meteo coverage",
        )

    from app.services.weather.open_meteo import (
        WEATHER_VARIABLES,
        OpenMeteoError,
        fetch_weather_covariates,
    )

    requested = req.features if req.features is not None else list(WEATHER_VARIABLES)
    weather_features = [
        feature for feature in requested if feature in WEATHER_VARIABLES
    ]
    unsupported = [feature for feature in requested if feature not in WEATHER_VARIABLES]
    base = {
        "provider": req.provider,
        "model": req.model,
        "horizon_hours": req.horizon_hours,
        "latitude": req.latitude,
        "longitude": req.longitude,
        "features": requested,
        "unsupported_features": unsupported,
        "recommended_features": DEFAULT_FEATURE_PACKS.get(_forecast_type(task), []),
    }
    if not weather_features:
        return {
            **base,
            "covered": False,
            "valid_through": None,
            "available_features": [],
            "rows": 0,
            "start": None,
            "end": None,
            "summary": [],
            "reason": "No requested covariate has provider-backed future coverage",
        }

    now = datetime.now(UTC)
    horizon_end = now + timedelta(hours=req.horizon_hours)
    try:
        series = fetch_weather_covariates(
            latitude=req.latitude,
            longitude=req.longitude,
            start=now,
            end=horizon_end,
            roles=weather_features,
            future=True,
            # Open-Meteo days start at 00:00 UTC today, so the horizon needs the hours already gone too.
            forecast_days=max(1, (now.hour + req.horizon_hours + 23) // 24),
            model=req.model,
        )
    except OpenMeteoError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Open-Meteo request failed: {exc}",
        ) from exc

    # As far as all of them reach.
    timestamps = min(
        (item.timestamps for item in series.values()),
        key=lambda times: times[-1] if times else "",
    )
    summary = []
    for role, item in series.items():
        values = item.values
        summary.append(
            {
                "feature": role,
                "variable": item.variable,
                "min": round(min(values), 3) if values else None,
                "mean": round(sum(values) / len(values), 3) if values else None,
                "max": round(max(values), 3) if values else None,
            }
        )
    return {
        **base,
        "covered": bool(timestamps)
        and datetime.fromisoformat(timestamps[-1]).replace(tzinfo=UTC)
        >= horizon_end.replace(minute=0, second=0, microsecond=0),
        "valid_through": timestamps[-1] if timestamps else None,
        "available_features": weather_features,
        "rows": len(timestamps),
        "start": timestamps[0] if timestamps else None,
        "end": timestamps[-1] if timestamps else None,
        "summary": summary,
    }


def _test_range(advanced_config: dict[str, Any]) -> tuple[date | None, date | None]:
    """``advanced_config.test_start`` / ``test_end`` as dates; both or neither, start <= end."""
    try:
        start = date.fromisoformat(str(advanced_config["test_start"])[:10])
        end = date.fromisoformat(str(advanced_config["test_end"])[:10])
    except (KeyError, TypeError, ValueError):
        return None, None
    if end < start:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Cannot run forecast: the test range ends before it starts",
        )
    return start, end


def _bounded_int(raw: Any, *, default: int, low: int, high: int) -> int:
    """Coerce an advanced_config value to an int within ``[low, high]``."""
    try:
        value = int(round(float(raw)))
    except (TypeError, ValueError):
        value = default
    return max(low, min(high, value))


def _coordinate(raw: Any, default: float) -> float:
    """A finite advanced_config latitude/longitude, else the default site."""
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return default
    return value if math.isfinite(value) else default


def _timezone(raw: Any, label: str) -> str | None:
    """An advanced_config IANA zone name (``timezone`` / ``data_timezone``), else ``None``.

    Absent or empty means "not set"; an unknown name is a 422, never a silent fallback:
    a wrong clock would move the issue time by hours.
    """
    if raw is None or raw == "":
        return None
    try:
        if not isinstance(raw, str):
            raise TypeError(raw)
        ZoneInfo(raw)
    except (TypeError, ValueError, ZoneInfoNotFoundError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Cannot run forecast: {label} '{raw}' is not an IANA time zone name",
        ) from exc
    return raw


def _quantile_levels(raw: Any) -> list[float]:
    levels: set[float] = set()
    for item in raw if isinstance(raw, list) else []:
        try:
            level = round(float(item), 4)
        except (TypeError, ValueError):
            continue
        if 0.0 < level < 1.0:
            levels.add(level)
    return sorted(levels) or [0.1, 0.5, 0.9]


def _model_params_by_id(raw: Any, model_ids: list[str]) -> dict[str, dict[str, Any]]:
    """Validate ``advanced_config.model_params`` for every model that will run.

    Accepts params keyed by model id (``{"ets": {...}}``) or, for a single
    explicit model, a flat dict of that model's params.
    """
    source = raw if isinstance(raw, dict) else {}
    keyed = any(
        get_model_spec(key) is not None and isinstance(value, dict)
        for key, value in source.items()
    )
    params: dict[str, dict[str, Any]] = {}
    for model_id in model_ids:
        if keyed:
            entry = source.get(model_id)
            model_raw = entry if isinstance(entry, dict) else {}
        else:
            model_raw = source if len(model_ids) == 1 else {}
        params[model_id] = resolve_model_params(model_id, model_raw)
    return params


def _innova_m1_settings(
    advanced_config: dict[str, Any],
    test_start: date | None,
    test_end: date | None,
) -> dict[str, Any]:
    """Checkpoint, weather source and test range of an Innova M1 run; 422 for anything it cannot run exactly.

    ``advanced_config.model_params`` (keyed by model id or flat) picks the checkpoint
    (lookback_hours, output_hours, weather_aggregation, seed) and ``advanced_config.weather_source``
    the day-D weather (mix, ec18 or d2icon). Absent keys take Korea's default; an unknown value or a
    checkpoint that is not installed is refused, never replaced.
    """
    from app.services import innova_m1_service as m1svc

    raw = advanced_config.get("model_params")
    nested = raw.get(INNOVA_M1_MODEL_ID) if isinstance(raw, dict) else None
    params = nested if isinstance(nested, dict) else raw
    try:
        m1svc.check_test_range(test_start, test_end)
        choice = m1svc.resolve_checkpoint(params if isinstance(params, dict) else None)
        weather_source = m1svc.parse_weather_source(
            advanced_config.get("weather_source")
        )
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Cannot run forecast: {exc}",
        ) from exc
    return {
        "model_params": {
            "lookback_hours": choice.lookback_hours,
            "output_hours": choice.output_hours,
            "weather_aggregation": choice.weather_aggregation,
            "seed": choice.seed,
        },
        "weather_source": weather_source,
        "checkpoint": choice.filename,
        "gate_lead_hours": m1svc.GATE_LEAD_HOURS,
    }


async def create_forecast_run(
    db: AsyncSession,
    task_id: int,
    user_id: int,
    *,
    source_schedule_id: int | None = None,
) -> Experiment:
    """Validate task configuration and create an executable forecasting Experiment.

    Translates the task's model choice and ``advanced_config`` (engine,
    horizon, validation window, per-model params, lookback, rolling backtest,
    quantiles) into experiment columns plus ``forecast_run_config``, which the
    runner forwards to the engine workflow.
    """
    task = await get_forecast_task(db, task_id, user_id)

    if not task.dataset_id:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Cannot run forecast: Historical dataset is required",
        )
    if not task.target_column:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Cannot run forecast: Target column mapping is required",
        )
    if not task.timestamp_column:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Cannot run forecast: Timestamp column mapping is required",
        )

    dataset = await db.get(Dataset, task.dataset_id)
    if dataset is None or dataset.uploaded_by != user_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Dataset not found",
        )
    dataset_columns = [
        str(column) for column in (dataset.metadata_ or {}).get("columns") or []
    ]
    for label, column in (
        ("Target", task.target_column),
        ("Timestamp", task.timestamp_column),
    ):
        if dataset_columns and column not in dataset_columns:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Cannot run forecast: {label} column '{column}' is not in the dataset",
            )
    requested_covariates = list(task.selected_covariates or [])
    # Calendar covariates the dataset lacks are computed by the engine from the timestamps.
    computed_covariates = (
        computed_calendar_covariates(requested_covariates, dataset_columns)
        if dataset_columns
        else []
    )
    covariates = [
        column
        for column in requested_covariates
        if (
            not dataset_columns
            or column in dataset_columns
            or column in computed_covariates
        )
        and column not in (task.target_column, task.timestamp_column)
    ]

    advanced_config = dict(task.advanced_config or {})
    engine_id = str(advanced_config.get("engine_id") or DEFAULT_ENGINE_ID)
    if (
        engine_id not in {engine.id for engine in list_engines()}
        or engine_id != DEFAULT_ENGINE_ID
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Cannot run forecast: engine '{engine_id}' does not support forecasting",
        )

    model_id = task.model_id or AUTO_MODEL_ID
    spec = get_model_spec(model_id)
    if spec is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Cannot run forecast: unknown model '{model_id}'",
        )
    availability = model_availability(
        model_id, task.forecast_type, innova_m1_paths=m1_paths()
    )
    if not availability.available:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Cannot run forecast: {spec.name} is unavailable ({availability.reason})",
        )

    horizon_hours = _bounded_int(
        advanced_config.get("horizon_hours"), default=24, low=1, high=24 * 14
    )
    horizon_days = max(1, (horizon_hours + 23) // 24)
    validation_days = _bounded_int(
        advanced_config.get("validation_days"), default=horizon_days, low=1, high=365
    )
    # A chosen test range (inclusive dates) overrides the trailing validation window: the data is cut
    # after its last day and its length becomes the validation window; training is everything before.
    test_start, test_end = _test_range(advanced_config)
    data_end: str | None = None
    if test_start and test_end:
        validation_days = (test_end - test_start).days + 1
        data_end = (test_end + timedelta(days=1)).isoformat()
    m1_settings: dict[str, Any] | None = None
    if model_id == INNOVA_M1_MODEL_ID:
        # The checkpoint fixes the window (40 h or 25 h) and the 09:00 D-1 gate; the run scores whole days.
        m1_settings = _innova_m1_settings(advanced_config, test_start, test_end)
        horizon_hours = m1_settings["model_params"]["output_hours"]
        horizon_days = max(1, (horizon_hours + 23) // 24)
    windows = (
        0
        if m1_settings
        else _bounded_int(
            advanced_config.get("rolling_backtest_windows"), default=0, low=0, high=60
        )
    )
    stride_hours = _bounded_int(
        advanced_config.get("rolling_stride"),
        default=horizon_hours,
        low=1,
        high=24 * 30,
    )
    quantiles = _quantile_levels(advanced_config.get("quantiles", [0.1, 0.5, 0.9]))
    primary_metric = task.primary_metric or DEFAULT_PRIMARY_METRIC.get(
        _forecast_type(task), "rmse"
    )
    kpi_ids = list(
        task.metrics or DEFAULT_METRICS.get(_forecast_type(task), ["rmse", "mae"])
    )

    is_auto = model_id == AUTO_MODEL_ID
    run_ids = (
        auto_candidates(task.forecast_type, innova_m1_paths=m1_paths())
        if is_auto
        else [model_id]
    )
    if is_auto and isinstance(advanced_config.get("auto_candidates"), list):
        # The user narrowed the tournament; keep catalog order, drop anything not runnable here.
        chosen = {str(item) for item in advanced_config["auto_candidates"]}
        run_ids = [run_id for run_id in run_ids if run_id in chosen]
        if not run_ids:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Cannot run forecast: pick at least one available auto candidate",
            )
    # Pretrained artifacts: bind each to its registry model and adopt the
    # artifact's target role (the workflow checks manifest role == target).
    # An artifact only runs on the covariates it was trained on; the user picks
    # them in the workbench, so a run without them is rejected, never patched.
    target_role = task.forecast_type
    model_selection: dict[str, str] = {}
    for run_id in list(run_ids):
        run_spec = get_model_spec(run_id)
        if run_spec is None or not run_spec.pretrained:
            continue
        manifest = find_pretrained_manifest(run_id, task.forecast_type)
        if manifest is None:
            run_ids.remove(run_id)
            continue
        if model_selection and manifest.target_role != target_role:
            # One run has one target role; skip artifacts trained on another.
            run_ids.remove(run_id)
            continue
        missing = [
            c for c in manifest_required_covariates(manifest) if c not in covariates
        ]
        if missing:
            if is_auto:
                run_ids.remove(run_id)
                continue
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    f"Cannot run forecast: {spec.name} needs the covariates it was "
                    f"trained on; select {', '.join(missing)}"
                ),
            )
        model_selection[run_id] = manifest.model_id
        target_role = manifest.target_role
    if not run_ids:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Cannot run forecast: no candidate model can run on this dataset",
        )

    params_by_model = _model_params_by_id(advanced_config.get("model_params"), run_ids)
    if m1_settings is not None:
        # Strictly validated above: the generic resolver would clamp an unknown option to its default.
        params_by_model[model_id] = m1_settings["model_params"]
    # Lookback is per model: an explicit model may set `lookback_days`; everything else uses the
    # catalog default.
    lookback_by_model: dict[str, int | None] = {
        run_id: resolve_lookback_days(run_id, advanced_config.get("lookback_days"))
        if not is_auto and "lookback_days" in advanced_config
        else default_lookback_days(run_id)
        for run_id in run_ids
    }
    site_timezone = _timezone(advanced_config.get("timezone"), "timezone")
    data_timezone = _timezone(advanced_config.get("data_timezone"), "data_timezone")
    dataset_provenance = LibraryService.build_dataset_provenance(dataset)
    forecast_run_config: dict[str, Any] = {
        "engine_id": engine_id,
        "dataset_provenance": dataset_provenance,
        "dataset_version": dataset_provenance["version"],
        "dataset_content_hash": dataset_provenance["content_hash"],
        "requested_model_id": model_id,
        "model_params": params_by_model,
        "lookback_days": lookback_by_model,
        "horizon_hours": horizon_hours,
        "issue_lead_hours": (
            m1_settings["gate_lead_hours"]
            if m1_settings
            else issue_lead_hours(horizon_hours)
        ),
        "validation_days": validation_days,
        "auto_candidates": run_ids if is_auto else None,
        "primary_metric": primary_metric,
        "rolling_backtest_windows": windows,
        "rolling_stride_hours": stride_hours,
        "time_column": task.timestamp_column,
        "test_start": test_start.isoformat() if test_start else None,
        "test_end": test_end.isoformat() if test_end else None,
        "data_end": data_end,
        "computed_covariates": computed_covariates,
        "latitude": _coordinate(advanced_config.get("latitude"), DEFAULT_LATITUDE),
        "longitude": _coordinate(advanced_config.get("longitude"), DEFAULT_LONGITUDE),
        "timezone": site_timezone,
        "data_timezone": data_timezone,
        "ignored_covariates": [c for c in requested_covariates if c not in covariates],
        "issued_covariates": _issued_covariates(
            advanced_config.get("issued_covariates"), covariates
        ),
    }
    if m1_settings is not None:
        # The model brings its own gate-safe weather: selected covariates are not inputs of this run.
        forecast_run_config.update(
            {
                "weather_source": m1_settings["weather_source"],
                "checkpoint": m1_settings["checkpoint"],
                "ignored_covariates": requested_covariates,
                "issued_covariates": None,
            }
        )
    backtest_config = (
        {
            "windows": windows,
            "stride_hours": stride_hours,
            "horizon_hours": horizon_hours,
        }
        if windows
        else None
    )

    exp = await create_experiment(
        db,
        created_by=user_id,
        environment_id=None,
        name=f"{task.name} - {spec.name}",
        engine_id=engine_id,
        service="forecasting",
        dataset_id=task.dataset_id,
        target_column=task.target_column,
        baseline_column=None,
        covariate_columns=[] if m1_settings else covariates,
        algorithm_ids=[model_id],
        kpi_ids=kpi_ids,
        target_role=target_role,
        workspace_id=task.workspace_id,
        forecast_horizon_days=horizon_days,
        forecast_horizon_steps=horizon_hours,
        validation_window_days=validation_days,
        model_selection=model_selection,
        quantile_levels=quantiles,
        backtest_config=backtest_config,
        forecast_task_id=task.id,
        forecast_type=task.forecast_type,
        forecast_run_config=forecast_run_config,
        source_schedule_id=source_schedule_id,
    )
    task.latest_experiment_id = exp.id
    await db.commit()
    await db.refresh(exp)
    return exp


async def run_forecast_task(db: AsyncSession, task_id: int, user_id: int) -> Experiment:
    """Run a forecast task as it is set now."""
    exp = await create_forecast_run(db, task_id, user_id)
    return await enqueue_experiment(db, exp)


def get_model_catalog(forecast_type: str) -> dict[str, Any]:
    """Forecast model catalog (contract C) with live availability probes."""
    return model_catalog(forecast_type, innova_m1_paths=m1_paths())


def _model_label(model_id: str) -> str:
    spec = get_model_spec(model_id)
    return spec.name if spec is not None else model_id


_RUN_METRIC_KEYS = ("mae", "rmse", "smape", "wql")


def _run_summary(exp: Experiment) -> dict[str, Any]:
    """Contract-E runs-list item for one forecast-task experiment."""
    results = exp.results if isinstance(exp.results, dict) else {}
    effective = results.get("effective_config") or {}
    run_config = exp.forecast_run_config or {}
    requested = str(
        effective.get("requested_model_id")
        or run_config.get("requested_model_id")
        or (exp.algorithm_ids[0] if exp.algorithm_ids else AUTO_MODEL_ID)
    )
    chosen = effective.get("chosen_model_id")
    label = _model_label(requested)
    if requested == AUTO_MODEL_ID and chosen:
        label = f"{label} → {_model_label(str(chosen))}"

    # What sets this run apart from another run of the same model ("Daily (24 h) · 90 d").
    settings_model = str(chosen or requested)
    spec = get_model_spec(settings_model)
    params = effective.get("model_params") or {}
    parts: list[str] = []
    for param in spec.params if spec else ():
        value = params.get(param.key)
        if value is None:
            continue
        option = dict(param.options or ()).get(str(value))
        parts.append(option or f"{param.label} {value}")
    lookback = effective.get("lookback_days")
    if isinstance(lookback, (int, float)):
        parts.append(f"{int(lookback)} d lookback")

    scores = effective.get("scores") or results.get("metrics") or {}
    metrics = {
        key: float(scores[key])
        for key in _RUN_METRIC_KEYS
        if isinstance(scores.get(key), (int, float))
    }
    return {
        "experiment_id": exp.id,
        "name": exp.name,
        "status": exp.status.value if hasattr(exp.status, "value") else str(exp.status),
        "progress_pct": exp.progress_pct,
        "created_at": exp.created_at,
        "completed_at": exp.completed_at,
        "duration_sec": exp.duration_sec,
        "error_message": exp.error_message,
        "model_id": requested,
        "model_label": label,
        "chosen_model_id": chosen,
        "fallback_reason": effective.get("fallback_reason"),
        "primary_metric": effective.get("primary_metric")
        or run_config.get("primary_metric"),
        "metrics": metrics or None,
        "settings": " · ".join(parts) or None,
        "forecast_type": exp.forecast_type,
        # Runs are only rankable against runs scored on the same data, target and windows.
        "dataset_id": exp.dataset_id,
        "target_column": exp.target_column,
        # The run's own setting is exact and present before the run completes.
        "horizon_hours": run_config.get(
            "horizon_hours", effective.get("horizon_hours")
        ),
        "issue_lead_hours": effective.get(
            "issue_lead_hours", run_config.get("issue_lead_hours")
        ),
        "validation_days": effective.get("validation_days")
        or exp.validation_window_days,
        "test_start": run_config.get("test_start"),
        "test_end": run_config.get("test_end"),
        "baseline": _baseline_summary(effective.get("baseline")),
        "protocol": results.get("protocol"),
    }


def _issued_covariates(
    raw: Any, covariates: list[str]
) -> dict[str, dict[str, Any]] | None:
    """Validated ``advanced_config.issued_covariates`` (weather as issued) or None."""
    if not raw:
        return None
    if not isinstance(raw, dict):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="issued_covariates must map a covariate to {column, lead_hours}",
        )
    try:
        specs = {
            str(name): IssuedCovariate.model_validate(spec).model_dump()
            for name, spec in raw.items()
        }
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Invalid issued_covariates: {exc.errors()[0]['msg']}",
        ) from exc
    unknown = [name for name in specs if name not in covariates]
    if unknown:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"issued_covariates {unknown} are not selected covariates",
        )
    return specs


def _baseline_summary(comparison: Any) -> dict[str, Any] | None:
    """Flatten the engine's baseline comparison for the runs list."""
    if not isinstance(comparison, dict):
        return None
    return {
        "column": comparison.get("column"),
        "rows": comparison["rows"],
        "model_mae": comparison["model"]["mae"],
        "baseline_mae": comparison["baseline"]["mae"],
        "mae_delta": comparison["mae_delta"],
        "mae_delta_ci95": comparison["mae_delta_ci95"],
        "significant": comparison["significant"],
    }


async def list_forecast_task_runs(
    db: AsyncSession,
    task_id: int,
    user_id: int,
) -> list[dict[str, Any]]:
    """Every experiment run for a task, newest first (contract E)."""
    task = await get_forecast_task(db, task_id, user_id)
    result = await db.execute(
        select(Experiment)
        .where(
            Experiment.forecast_task_id == task.id,
            Experiment.created_by == user_id,
        )
        .order_by(Experiment.created_at.desc(), Experiment.id.desc())
    )
    return [_run_summary(exp) for exp in result.scalars().all()]


async def schedule_forecast_task(
    db: AsyncSession,
    task_id: int,
    user_id: int,
    req: ScheduleRequest,
) -> ExperimentSchedule:
    """Create or update recurrence schedule for a forecast task."""
    task = await get_forecast_task(db, task_id, user_id)

    # Compute next run time
    try:
        zone = ZoneInfo(req.timezone)
    except Exception:
        zone = ZoneInfo("UTC")

    try:
        first_run = datetime.fromisoformat(req.first_run_at.replace("Z", "+00:00"))
        if first_run.tzinfo is None:
            first_run = first_run.replace(tzinfo=zone)
    except Exception:
        first_run = datetime.now(zone) + timedelta(minutes=5)

    interval_sec = req.repeat_every_days * 86400 if req.repeat_every_days else None

    # Check for existing schedule
    stmt = select(ExperimentSchedule).where(
        ExperimentSchedule.forecast_task_id == task.id
    )
    result = await db.execute(stmt)
    schedule = result.scalar_one_or_none()

    if schedule is None:
        schedule = ExperimentSchedule(
            owner_id=user_id,
            name=f"Schedule: {task.name}",
            forecast_task_id=task.id,
            timezone=zone.key,
            template_config=with_time_of_day(
                {
                    "service": "forecasting",
                    "forecast_task_id": task.id,
                    "name": f"{task.name} (Scheduled)",
                },
                first_run,
                interval_sec,
                zone,
            ),
            interval_seconds=interval_sec,
            next_run_at=first_run.astimezone(UTC),
            enabled=True,
        )
        db.add(schedule)
    else:
        schedule.name = f"Schedule: {task.name}"
        schedule.timezone = zone.key
        schedule.interval_seconds = interval_sec
        schedule.next_run_at = first_run.astimezone(UTC)
        schedule.template_config = with_time_of_day(
            schedule.template_config, first_run, interval_sec, zone
        )
        schedule.enabled = True

    task.schedule_policy = {
        "mode": "schedule",
        "firstRunAt": req.first_run_at,
        "timezone": zone.key,
        "repeatEveryDays": req.repeat_every_days,
    }
    await db.commit()
    await db.refresh(schedule)
    await db.refresh(task)
    return schedule


async def delete_forecast_task_schedule(
    db: AsyncSession,
    task_id: int,
    user_id: int,
) -> None:
    """Delete the schedule attached to a forecast task."""
    task = await get_forecast_task(db, task_id, user_id)
    await db.execute(
        delete(ExperimentSchedule).where(ExperimentSchedule.forecast_task_id == task.id)
    )
    task.schedule_policy = None
    await db.commit()
    await db.refresh(task)
