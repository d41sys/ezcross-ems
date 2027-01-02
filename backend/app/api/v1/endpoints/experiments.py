"""Experiment endpoints for DigiRES.

Routes
------
POST   /experiments          201  create experiment + enqueue Celery task
GET    /experiments          200  list experiments for current user
GET    /experiments/{exp_id} 200  get single experiment
DELETE /experiments/{exp_id} 204  hard delete
PATCH  /experiments/{exp_id} 200  rename experiment

Scoped by created_by = current_user.id (same pattern as environments).
"""

from __future__ import annotations

import asyncio
import csv
import io
import json
import logging
from collections import Counter
from collections.abc import AsyncGenerator
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.enums import ExperimentStatus
from app.models.experiment import Experiment
from app.models.user import User
from app.repositories.experiment_repository import (
    create_experiment,
    delete_experiment,
    get_experiment,
    list_experiments,
    rename_experiment,
    update_experiment_status,
)
from app.schemas._validators import STRICT_REQUEST_CONFIG, FiniteJsonDict
from app.services.engine_registry import list_engines
from app.services.experiment_export import result_rows
from app.services.experiment_service import (
    build_model_comparison_payload,
    sanitize_csv_cell,
    validate_experiment_references,
)
from app.services.forecast_accuracy_service import ForecastAccuracyService
from app.services.library_service import LibraryService
from app.services.monitoring.forecast_drift import compute_drift_report
from app.services.run_limits import refuse_too_large_run
from app.tasks.experiment_task import run_experiment_task

logger = logging.getLogger(__name__)

router = APIRouter(tags=["experiments"])


# ---------------------------------------------------------------------------
# Pydantic schemas
# ---------------------------------------------------------------------------


class ExperimentRename(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)


class ExperimentTimeSeriesInput(BaseModel):
    role: str = Field(..., min_length=1, max_length=32)
    dataset_id: int = Field(..., ge=1)
    time_column: str = Field(..., min_length=1, max_length=255)
    value_column: str = Field(..., min_length=1, max_length=255)


class ExperimentCreate(BaseModel):
    model_config = STRICT_REQUEST_CONFIG

    name: str = ""
    environment_id: int | None = None
    engine_id: str
    service: str  # "optimisation" | "forecasting"
    dataset_id: int | None = None
    target_column: str | None = None
    baseline_column: str | None = None
    covariate_columns: list[str] = Field(default_factory=list)
    time_series_inputs: list[ExperimentTimeSeriesInput] = Field(default_factory=list)
    target_role: str | None = Field(default=None, min_length=1, max_length=32)
    algorithm_ids: list[str]
    kpi_ids: list[str]
    forecast_horizon_days: int = Field(default=60, ge=1, le=180)
    forecast_horizon_steps: int | None = Field(default=None, ge=1, le=35_040)
    validation_window_days: int | None = Field(default=None, ge=1, le=180)
    model_selection: dict[str, str] = Field(default_factory=dict)
    # Probabilistic + backtest + weather + coupling (all optional).
    quantile_levels: list[float] | None = Field(default=None)
    backtest_config: FiniteJsonDict | None = Field(default=None)
    weather_source: str | None = Field(default=None, max_length=32)
    latitude: float | None = Field(default=None, ge=-90.0, le=90.0)
    longitude: float | None = Field(default=None, ge=-180.0, le=180.0)
    forecast_source_experiment_id: int | None = Field(default=None, ge=1)
    robust_quantile: str | None = Field(default=None, max_length=16)
    metalearn_config: FiniteJsonDict | None = Field(default=None)
    optimization_scope: str | None = Field(default=None, max_length=32)
    building_ids: list[int] | None = Field(default=None)
    lec_id: int | None = Field(default=None)

    @field_validator("quantile_levels")
    @classmethod
    def validate_quantile_levels(cls, value: list[float] | None) -> list[float] | None:
        if value is None:
            return None
        if any(not 0.0 < level < 1.0 for level in value):
            raise ValueError("quantile_levels must be floats strictly between 0 and 1")
        return value

    @field_validator("model_selection")
    @classmethod
    def validate_model_selection(cls, value: dict[str, str]) -> dict[str, str]:
        for algorithm_id, model_id in value.items():
            if any(part in model_id for part in ("/", "\\", "..")):
                raise ValueError(
                    f"model_selection for {algorithm_id!r} must reference a "
                    "model ID, not a path"
                )
        return value

    @model_validator(mode="after")
    def validate_forecast_options(self) -> ExperimentCreate:
        if self.service != "forecasting":
            return self
        if not self.time_series_inputs and not self.dataset_id:
            raise ValueError("Forecasting experiments require a dataset_id")
        if not self.time_series_inputs and not self.target_column:
            raise ValueError("Forecasting experiments require a target_column")
        if self.target_column in self.covariate_columns:
            raise ValueError("target_column cannot also be a covariate")
        if self.time_series_inputs:
            roles = {item.role for item in self.time_series_inputs}
            target_role = self.target_role or "load"
            if target_role not in roles:
                raise ValueError("target_role must be present in time_series_inputs")
        return self

    @model_validator(mode="after")
    def validate_metalearn_config(self) -> ExperimentCreate:
        if self.engine_id != "metalearn":
            return self
        config = self.metalearn_config or {}
        if not config.get("dataset_name"):
            raise ValueError(
                "engine_id='metalearn' requires metalearn_config.dataset_name"
            )
        buildings = config.get("buildings")
        if not buildings:
            raise ValueError(
                "engine_id='metalearn' requires metalearn_config.buildings"
            )
        # Server-side capacity gate (mirror of the wizard's client-side
        # exceedsCapacity check): each selected building consumes one canned
        # Building_N profile positionally.
        from app.services.metalearn_aggregator_service import (
            list_metalearn_buildings,
        )

        try:
            capacity = len(list_metalearn_buildings(config["dataset_name"]))
        except ValueError:
            # Unknown dataset name — 404s with a clearer message when the
            # runner loads it; capacity check only applies to real datasets.
            return self
        if len(buildings) > capacity:
            raise ValueError(
                f"metalearn_config.buildings exceeds dataset capacity: "
                f"{len(buildings)} selected but dataset "
                f"{config['dataset_name']!r} only has {capacity} building "
                f"profiles"
            )
        # Explicit profile mapping (real name -> canned Building_N) from the
        # wizard's Step 4 dropdowns: validate membership on both sides.
        profile_map = config.get("profile_map")
        if profile_map:
            if not isinstance(profile_map, dict) or not all(
                isinstance(k, str) and isinstance(v, str)
                for k, v in profile_map.items()
            ):
                raise ValueError(
                    "metalearn_config.profile_map must map real building "
                    "names to dataset profile names (string -> string)"
                )
            unknown_real = sorted(set(profile_map) - set(buildings))
            if unknown_real:
                raise ValueError(
                    f"metalearn_config.profile_map references buildings not "
                    f"in metalearn_config.buildings: {unknown_real}"
                )
            canned = list_metalearn_buildings(config["dataset_name"])
            unknown_canned = sorted(set(profile_map.values()) - set(canned))
            if unknown_canned:
                raise ValueError(
                    f"metalearn_config.profile_map references unknown dataset "
                    f"profiles: {unknown_canned}"
                )
            duplicate_canned = sorted(
                value
                for value, count in Counter(profile_map.values()).items()
                if count > 1
            )
            if duplicate_canned:
                raise ValueError(
                    f"metalearn_config.profile_map assigns the same dataset "
                    f"profile to multiple buildings: {duplicate_canned}"
                )
        return self


class ExperimentOut(BaseModel):
    id: int
    name: str
    workspace_id: int | None
    environment_id: int | None
    engine_id: str
    service: str
    dataset_id: int | None
    dataset_provenance: dict[str, Any] | None = None
    target_column: str | None
    baseline_column: str | None
    covariate_columns: list[str]
    time_series_inputs: list[dict[str, Any]]
    target_role: str | None
    forecast_type: str | None
    forecast_sources: dict[str, Any] | None
    algorithm_ids: list[str]
    kpi_ids: list[str]
    building_ids: list[int]
    forecast_horizon_days: int
    forecast_horizon_steps: int | None
    validation_window_days: int | None
    model_selection: dict[str, str]
    weather_source: str | None
    forecast_source_experiment_id: int | None
    forecast_task_id: int | None
    robust_quantile: str | None
    metalearn_config: dict[str, Any] | None
    parent_id: int | None
    status: str
    progress_pct: int | None

    results: dict[str, Any] | None = None
    error_message: str | None
    task_id: str | None
    logs: list[str] = Field(default_factory=list)
    created_at: str
    started_at: str | None
    completed_at: str | None
    duration_sec: float | None
    optimization_scope: str | None
    lec_id: int | None

    model_config = ConfigDict(from_attributes=True)

    @classmethod
    def from_orm_model(cls, exp: object) -> ExperimentOut:
        from app.models.experiment import Experiment as ExperimentModel

        assert isinstance(exp, ExperimentModel)
        run_cfg = (
            exp.forecast_run_config if isinstance(exp.forecast_run_config, dict) else {}
        )
        res_dict = exp.results if isinstance(exp.results, dict) else {}
        dataset_provenance = run_cfg.get("dataset_provenance") or res_dict.get(
            "dataset_provenance"
        )
        return cls(
            id=exp.id,
            name=exp.name,
            workspace_id=exp.workspace_id,
            environment_id=exp.environment_id,
            engine_id=exp.engine_id,
            service=exp.service,
            dataset_id=exp.dataset_id,
            dataset_provenance=(
                dataset_provenance if isinstance(dataset_provenance, dict) else None
            ),
            target_column=exp.target_column,
            baseline_column=exp.baseline_column,
            covariate_columns=list(exp.covariate_columns),
            time_series_inputs=list(exp.time_series_inputs),
            target_role=exp.target_role,
            algorithm_ids=list(exp.algorithm_ids),
            kpi_ids=list(exp.kpi_ids),
            building_ids=list(exp.building_ids),
            forecast_horizon_days=int(exp.forecast_horizon_days or 1),
            forecast_horizon_steps=exp.forecast_horizon_steps,
            validation_window_days=exp.validation_window_days,
            model_selection=dict(exp.model_selection),
            forecast_type=exp.forecast_type,
            forecast_sources=exp.forecast_sources,
            weather_source=exp.weather_source,
            forecast_source_experiment_id=exp.forecast_source_experiment_id,
            forecast_task_id=exp.forecast_task_id,
            robust_quantile=exp.robust_quantile,
            metalearn_config=(
                json.loads(exp.metalearn_config)
                if isinstance(exp.metalearn_config, str)
                else exp.metalearn_config
            ),
            parent_id=exp.parent_id,
            status=(
                exp.status.value
                if isinstance(exp.status, ExperimentStatus)
                else str(exp.status)
            ),
            progress_pct=exp.progress_pct,
            logs=list(exp.logs),
            results=exp.results,
            error_message=exp.error_message,
            task_id=exp.task_id,
            created_at=exp.created_at.isoformat(),
            started_at=exp.started_at.isoformat() if exp.started_at else None,
            completed_at=exp.completed_at.isoformat() if exp.completed_at else None,
            duration_sec=exp.duration_sec,
            optimization_scope=exp.optimization_scope,
            lec_id=exp.lec_id,
        )


LARGE_RESULT_FIELDS: set[str] = {
    "chartData",
    "forecastRows",
    "forecastWindows",
    "aggregatorChartData",
    "buildingChartData",
    "dataframeRows",
}


def _strip_large_result_fields(results: dict[str, Any] | None) -> dict[str, Any] | None:
    """Return results dict without large time-series result blobs."""
    if not results or not isinstance(results, dict):
        return None
    return {k: v for k, v in results.items() if k not in LARGE_RESULT_FIELDS}


class ExperimentSummaryOut(ExperimentOut):
    """Summary representation of an experiment for list endpoints.

    Excludes large result blobs (chartData, forecastRows, forecastWindows,
    aggregatorChartData, buildingChartData, dataframeRows) to minimize payload
    size and latency. Detail endpoints return the full ExperimentOut.
    """

    @classmethod
    def from_orm_model(cls, exp: object) -> ExperimentSummaryOut:
        from app.models.experiment import Experiment as ExperimentModel

        assert isinstance(exp, ExperimentModel)
        run_cfg = (
            exp.forecast_run_config if isinstance(exp.forecast_run_config, dict) else {}
        )
        res_dict = exp.results if isinstance(exp.results, dict) else {}
        dataset_provenance = run_cfg.get("dataset_provenance") or res_dict.get(
            "dataset_provenance"
        )
        return cls(
            id=exp.id,
            name=exp.name,
            workspace_id=exp.workspace_id,
            environment_id=exp.environment_id,
            engine_id=exp.engine_id,
            service=exp.service,
            dataset_id=exp.dataset_id,
            dataset_provenance=(
                dataset_provenance if isinstance(dataset_provenance, dict) else None
            ),
            target_column=exp.target_column,
            baseline_column=exp.baseline_column,
            covariate_columns=list(exp.covariate_columns),
            time_series_inputs=list(exp.time_series_inputs),
            target_role=exp.target_role,
            algorithm_ids=list(exp.algorithm_ids),
            kpi_ids=list(exp.kpi_ids),
            building_ids=list(exp.building_ids),
            forecast_horizon_days=int(exp.forecast_horizon_days or 1),
            forecast_horizon_steps=exp.forecast_horizon_steps,
            validation_window_days=exp.validation_window_days,
            model_selection=dict(exp.model_selection),
            forecast_type=exp.forecast_type,
            forecast_sources=exp.forecast_sources,
            weather_source=exp.weather_source,
            forecast_source_experiment_id=exp.forecast_source_experiment_id,
            forecast_task_id=exp.forecast_task_id,
            robust_quantile=exp.robust_quantile,
            metalearn_config=(
                json.loads(exp.metalearn_config)
                if isinstance(exp.metalearn_config, str)
                else exp.metalearn_config
            ),
            parent_id=exp.parent_id,
            status=(
                exp.status.value
                if isinstance(exp.status, ExperimentStatus)
                else str(exp.status)
            ),
            progress_pct=exp.progress_pct,
            logs=list(exp.logs),
            results=_strip_large_result_fields(exp.results),
            error_message=exp.error_message,
            task_id=exp.task_id,
            created_at=exp.created_at.isoformat(),
            started_at=exp.started_at.isoformat() if exp.started_at else None,
            completed_at=exp.completed_at.isoformat() if exp.completed_at else None,
            duration_sec=exp.duration_sec,
            optimization_scope=exp.optimization_scope,
            lec_id=exp.lec_id,
        )


class ForecastAccuracyPoint(BaseModel):
    date: str
    smape: float | None
    mae: float | None
    count: int


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _valid_engine_ids() -> set[str]:
    return {e.id for e in list_engines()} | {"metalearn"}


async def _get_experiment_or_404(
    db: AsyncSession,
    experiment_id: int,
    user_id: int,
) -> Experiment:
    exp = await get_experiment(db, experiment_id)
    if exp is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Experiment not found",
        )
    if exp.created_by != user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to access this experiment",
        )
    return exp


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@router.post(
    "/experiments",
    response_model=ExperimentOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_experiment_endpoint(
    payload: ExperimentCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ExperimentOut:
    """Create a new experiment row and enqueue the Celery task."""
    if payload.engine_id not in _valid_engine_ids():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Unknown engine_id '{payload.engine_id}'. "
            f"Valid values: {sorted(_valid_engine_ids())}",
        )
    # Validate optimization targeting fields (mutually exclusive)
    if payload.optimization_scope == "building":
        if not payload.building_ids:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="building_ids is required when optimization_scope is 'building'",
            )
        if payload.lec_id is not None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="lec_id must be None when optimization_scope is 'building'",
            )
    elif payload.optimization_scope == "lec":
        if payload.lec_id is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="lec_id is required when optimization_scope is 'lec'",
            )
        if payload.building_ids:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="building_ids must be empty when optimization_scope is 'lec'",
            )
    elif payload.optimization_scope is None or payload.optimization_scope == "all":
        if payload.building_ids:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="building_ids must be empty when "
                "optimization_scope is not 'building'",
            )
        if payload.lec_id is not None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="lec_id must be None when optimization_scope is not 'lec'",
            )
    else:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Invalid optimization_scope "
            f"'{payload.optimization_scope}'. Must be 'building', 'lec', or 'all'",
        )

    await validate_experiment_references(
        db,
        user_id=current_user.id,
        environment_id=payload.environment_id,
        optimization_scope=payload.optimization_scope,
        building_ids=payload.building_ids,
        lec_id=payload.lec_id,
        forecast_source_experiment_id=payload.forecast_source_experiment_id,
    )
    try:
        await refuse_too_large_run(
            db,
            engine_id=payload.engine_id,
            service=payload.service,
            environment_id=payload.environment_id,
            optimization_scope=payload.optimization_scope,
            building_ids=payload.building_ids,
            lec_id=payload.lec_id,
            algorithm_ids=payload.algorithm_ids,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc

    # Resolve the user's primary workspace so explanation artifacts and
    # other workspace-scoped rows don't FK-fail on a NULL workspace_id.
    from app.repositories.workspace_repository import list_for_user

    user_workspaces = await list_for_user(db, current_user.id)
    workspace_id = user_workspaces[0].id if user_workspaces else None

    ts_inputs_payload = [item.model_dump() for item in payload.time_series_inputs]
    provenance_cfg = await LibraryService.resolve_dataset_provenance_for_run(
        db,
        dataset_id=payload.dataset_id,
        time_series_inputs=ts_inputs_payload,
        user_id=current_user.id,
        strict_missing=False,
    )

    exp = await create_experiment(
        db,
        created_by=current_user.id,
        workspace_id=workspace_id,
        environment_id=payload.environment_id,
        name=payload.name,
        engine_id=payload.engine_id,
        service=payload.service,
        dataset_id=payload.dataset_id,
        target_column=payload.target_column,
        baseline_column=payload.baseline_column,
        covariate_columns=payload.covariate_columns,
        algorithm_ids=payload.algorithm_ids,
        kpi_ids=payload.kpi_ids,
        time_series_inputs=ts_inputs_payload,
        target_role=payload.target_role,
        forecast_horizon_days=payload.forecast_horizon_days,
        forecast_horizon_steps=payload.forecast_horizon_steps,
        validation_window_days=payload.validation_window_days,
        model_selection=payload.model_selection,
        quantile_levels=payload.quantile_levels,
        backtest_config=payload.backtest_config,
        weather_source=payload.weather_source,
        latitude=payload.latitude,
        longitude=payload.longitude,
        forecast_source_experiment_id=payload.forecast_source_experiment_id,
        robust_quantile=payload.robust_quantile,
        metalearn_config=payload.metalearn_config,
        optimization_scope=payload.optimization_scope,
        building_ids=payload.building_ids,
        lec_id=payload.lec_id,
        forecast_run_config=provenance_cfg,
    )

    result = run_experiment_task.delay(exp.id)
    exp = await update_experiment_status(
        db,
        exp,
        ExperimentStatus.QUEUED,
        task_id=str(result.id),
    )

    logger.info("Experiment %d created and enqueued (user %d)", exp.id, current_user.id)
    return ExperimentOut.from_orm_model(exp)


class MetaLearnDatasetSummary(BaseModel):
    """MetaLearn dataset with its usable building-profile count."""

    name: str
    building_count: int


@router.get(
    "/metalearn/datasets", response_model=list[MetaLearnDatasetSummary] | list[str]
)
async def list_metalearn_datasets_endpoint(
    legacy: bool = Query(False, description="Legacy string-list shape"),
    current_user: User = Depends(get_current_user),
) -> list[MetaLearnDatasetSummary] | list[str]:
    """List MetaLearn dataset folder names for the wizard.

    Returns ``[{name, building_count}]`` by default; ``?legacy=true`` keeps
    the pre-restructure ``["<name>", ...]`` shape for in-branch callers that
    have not migrated yet.
    """
    from app.services.metalearn_aggregator_service import (
        list_metalearn_dataset_summaries,
    )

    summaries = list_metalearn_dataset_summaries()
    if legacy:
        return [s["name"] for s in summaries]
    return [MetaLearnDatasetSummary.model_validate(s) for s in summaries]


@router.get("/metalearn/datasets/{dataset_name}/buildings", response_model=list[str])
async def list_metalearn_buildings_endpoint(
    dataset_name: str,
    current_user: User = Depends(get_current_user),
) -> list[str]:
    """List building names declared in a MetaLearn dataset's schema.json."""
    from app.services.metalearn_aggregator_service import list_metalearn_buildings

    try:
        return list_metalearn_buildings(dataset_name)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc


@router.get(
    "/experiments",
    response_model=list[ExperimentSummaryOut],
)
async def list_experiments_endpoint(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
) -> list[ExperimentSummaryOut]:
    """Return all experiments created by the current user (summary schema without large result blobs)."""
    experiments = await list_experiments(
        db, created_by=current_user.id, skip=skip, limit=limit
    )
    return [ExperimentSummaryOut.from_orm_model(e) for e in experiments]


@router.get(
    "/experiments/{experiment_id}/accuracy",
    response_model=list[ForecastAccuracyPoint],
)
async def get_experiment_accuracy_endpoint(
    experiment_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    days: int = Query(default=30, ge=1, le=365),
    model_id: str | None = Query(default=None, max_length=100),
) -> list[ForecastAccuracyPoint]:
    """Return daily, owner-scoped forecast accuracy metrics."""
    await _get_experiment_or_404(db, experiment_id, current_user.id)
    series = await ForecastAccuracyService(db).get_accuracy_time_series(
        experiment_id=experiment_id,
        days=days,
        model_id=model_id,
    )
    return [ForecastAccuracyPoint.model_validate(point) for point in series]


@router.get(
    "/experiments/{experiment_id}/results",
    response_model=dict[str, Any],
)
async def get_experiment_results_endpoint(
    experiment_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Return the stored result payload for a completed experiment.

    Raises 409 when the experiment exists but has no results yet (still
    running or failed without a payload) so the client can distinguish
    "not ready" from a genuinely missing experiment.
    """
    exp = await _get_experiment_or_404(db, experiment_id, current_user.id)
    if exp.results is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Experiment results are not available yet",
        )
    return exp.results


@router.get(
    "/experiments/{experiment_id}",
    response_model=ExperimentOut,
)
async def get_experiment_endpoint(
    experiment_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ExperimentOut:
    """Return a single experiment by ID."""
    exp = await _get_experiment_or_404(db, experiment_id, current_user.id)
    return ExperimentOut.from_orm_model(exp)


@router.delete(
    "/experiments/{experiment_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_experiment_endpoint(
    experiment_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    """Hard-delete an experiment row."""
    exp = await _get_experiment_or_404(db, experiment_id, current_user.id)
    await delete_experiment(db, exp)
    logger.info("Experiment %d deleted (user %d)", experiment_id, current_user.id)


@router.patch(
    "/experiments/{experiment_id}",
    response_model=ExperimentOut,
)
async def rename_experiment_endpoint(
    experiment_id: int,
    payload: ExperimentRename,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ExperimentOut:
    """Rename an experiment."""
    exp = await _get_experiment_or_404(db, experiment_id, current_user.id)
    exp = await rename_experiment(db, exp, payload.name)
    logger.info(
        "Experiment %d renamed to '%s' (user %d)",
        experiment_id,
        payload.name,
        current_user.id,
    )
    return ExperimentOut.from_orm_model(exp)


@router.post(
    "/experiments/{experiment_id}/clone",
    response_model=ExperimentOut,
    status_code=status.HTTP_201_CREATED,
)
async def clone_experiment_endpoint(
    experiment_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ExperimentOut:
    """Duplicate an experiment's configuration into a new queued run."""
    from app.models.experiment import Experiment as ExperimentModel

    source = await _get_experiment_or_404(db, experiment_id, current_user.id)
    assert isinstance(source, ExperimentModel)

    await validate_experiment_references(
        db,
        user_id=current_user.id,
        environment_id=source.environment_id,
        optimization_scope=source.optimization_scope,
        building_ids=source.building_ids,
        lec_id=source.lec_id,
        forecast_source_experiment_id=source.forecast_source_experiment_id,
    )
    try:
        await refuse_too_large_run(
            db,
            engine_id=source.engine_id,
            service=source.service,
            environment_id=source.environment_id,
            optimization_scope=source.optimization_scope,
            building_ids=source.building_ids,
            lec_id=source.lec_id,
            algorithm_ids=source.algorithm_ids,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    provenance_cfg = await LibraryService.resolve_dataset_provenance_for_run(
        db,
        dataset_id=source.dataset_id,
        time_series_inputs=list(source.time_series_inputs or []),
        user_id=current_user.id,
        strict_missing=False,
    )
    forecast_run_config = (
        dict(source.forecast_run_config) if source.forecast_run_config else None
    )
    if provenance_cfg:
        forecast_run_config = {**(forecast_run_config or {}), **provenance_cfg}

    clone = await create_experiment(
        db,
        created_by=current_user.id,
        environment_id=source.environment_id,
        name=f"{source.name} (copy)",
        engine_id=source.engine_id,
        service=source.service,
        dataset_id=source.dataset_id,
        target_column=source.target_column,
        baseline_column=source.baseline_column,
        covariate_columns=list(source.covariate_columns),
        algorithm_ids=list(source.algorithm_ids),
        kpi_ids=list(source.kpi_ids),
        building_ids=list(source.building_ids),
        time_series_inputs=list(source.time_series_inputs),
        target_role=source.target_role,
        workspace_id=source.workspace_id,
        forecast_horizon_days=source.forecast_horizon_days,
        forecast_horizon_steps=source.forecast_horizon_steps,
        validation_window_days=source.validation_window_days,
        model_selection=dict(source.model_selection),
        quantile_levels=source.quantile_levels,
        backtest_config=source.backtest_config,
        weather_source=source.weather_source,
        latitude=source.latitude,
        longitude=source.longitude,
        forecast_source_experiment_id=source.forecast_source_experiment_id,
        robust_quantile=source.robust_quantile,
        optimization_scope=source.optimization_scope,
        lec_id=source.lec_id,
        metalearn_config=dict(source.metalearn_config)
        if source.metalearn_config
        else None,
        forecast_run_config=forecast_run_config,
        parent_id=source.id,
    )

    result = run_experiment_task.delay(clone.id)
    clone = await update_experiment_status(
        db, clone, ExperimentStatus.QUEUED, task_id=str(result.id)
    )
    logger.info(
        "Experiment %d cloned to %d (user %d)",
        experiment_id,
        clone.id,
        current_user.id,
    )
    return ExperimentOut.from_orm_model(clone)


@router.get("/experiments/{experiment_id}/export")
async def export_experiment_results_endpoint(
    experiment_id: int,
    export_format: str = Query(default="json", alias="format"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Response:
    """Export an experiment's results as JSON or flattened CSV."""
    from app.models.experiment import Experiment as ExperimentModel

    exp = await _get_experiment_or_404(db, experiment_id, current_user.id)
    assert isinstance(exp, ExperimentModel)
    results = exp.results or {}
    fmt = export_format.lower()

    if fmt == "json":
        return Response(
            content=json.dumps(results, indent=2, default=str),
            media_type="application/json",
            headers={
                "Content-Disposition": (
                    f'attachment; filename="experiment-{experiment_id}-results.json"'
                )
            },
        )
    if fmt == "csv":
        csv_text = _rows_to_csv(result_rows(results))
        return Response(
            content=csv_text,
            media_type="text/csv",
            headers={
                "Content-Disposition": (
                    f'attachment; filename="experiment-{experiment_id}-results.csv"'
                )
            },
        )
    raise HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail="format must be 'json' or 'csv'",
    )


def _rows_to_csv(rows: list[dict[str, Any]]) -> str:
    """Flatten a list of result rows into CSV text (scalar columns only)."""
    scalar_rows = [
        {k: v for k, v in row.items() if isinstance(v, str | int | float | bool)}
        for row in rows
        if isinstance(row, dict)
    ]
    if not scalar_rows:
        return ""
    columns: list[str] = []
    for row in scalar_rows:
        for key in row:
            if key not in columns:
                columns.append(key)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([sanitize_csv_cell(col) for col in columns])
    for row in scalar_rows:
        writer.writerow([sanitize_csv_cell(row.get(col, "")) for col in columns])
    return buffer.getvalue()


# ---------------------------------------------------------------------------
# Drift monitoring
# ---------------------------------------------------------------------------


@router.get("/experiments/{experiment_id}/drift")
async def get_experiment_drift(
    experiment_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Return a drift + accuracy-trend report for a completed forecasting experiment.

    Computes PSI on residuals, accuracy trend from previous runs, and a drift
    verdict. All values are derived from stored results — nothing is stored.
    """
    from app.models.experiment import Experiment as ExperimentModel

    exp = await _get_experiment_or_404(db, experiment_id, current_user.id)
    assert isinstance(exp, ExperimentModel)

    if exp.service != "forecasting":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Drift analysis is only available for forecasting experiments.",
        )

    # Gather previous completed forecasting experiments by this user for the trend.
    previous = await list_experiments(db, created_by=current_user.id, skip=0, limit=200)
    historical = [
        {
            "id": p.id,
            "created_at": p.created_at.isoformat() if p.created_at else None,
            "results": p.results,
        }
        for p in previous
        if p.id != experiment_id
        and p.service == "forecasting"
        and p.results is not None
        and p.algorithm_ids == exp.algorithm_ids
    ]

    target = {
        "id": exp.id,
        "created_at": exp.created_at.isoformat() if exp.created_at else None,
        "results": exp.results,
    }
    return compute_drift_report(target, historical)


# ---------------------------------------------------------------------------
# SSE progress stream
# ---------------------------------------------------------------------------

_TERMINAL_STATUSES = frozenset(
    {ExperimentStatus.COMPLETED, ExperimentStatus.FAILED, ExperimentStatus.CANCELLED}
)
_SSE_POLL_SECONDS = 1.5
_SSE_MAX_TICKS = 7200  # 3 h ceiling at 1.5 s/tick
_SSE_HEARTBEAT_INTERVAL = 20  # Send keep-alive every 30s (20 * 1.5s)


async def _sse_generator(
    db: AsyncSession,
    experiment_id: int,
    user_id: int,
) -> AsyncGenerator[str, None]:
    """Yield SSE events until the experiment reaches a terminal status."""
    last_progress: int | None = None
    last_heartbeat = 0
    ticks = 0

    while ticks < _SSE_MAX_TICKS:
        exp = await get_experiment(db, experiment_id)
        if exp is None or exp.created_by != user_id:
            yield 'event: error\ndata: {"detail": "not found"}\n\n'
            return

        current_status = (
            exp.status.value
            if isinstance(exp.status, ExperimentStatus)
            else str(exp.status)
        )
        current_progress = exp.progress_pct
        last_log = exp.logs[-1] if exp.logs else None

        # Only emit when something changed (reduces noise).
        if current_progress != last_progress or ticks == 0:
            payload = json.dumps(
                {
                    "status": current_status,
                    "progress_pct": current_progress,
                    "log": last_log,
                },
                default=str,
            )
            yield f"data: {payload}\n\n"
            last_progress = current_progress
            last_heartbeat = ticks

        if exp.status in _TERMINAL_STATUSES:
            # Send a final event so the client knows to fetch the full result.
            final = json.dumps({"status": current_status, "done": True})
            yield f"event: done\ndata: {final}\n\n"
            return

        # Send heartbeat keep-alive comment every 30 seconds to prevent timeout
        if ticks - last_heartbeat >= _SSE_HEARTBEAT_INTERVAL:
            yield ": keep-alive\n\n"
            last_heartbeat = ticks

        await asyncio.sleep(_SSE_POLL_SECONDS)
        ticks += 1

    yield 'event: timeout\ndata: {"detail": "stream timed out"}\n\n'


@router.get("/experiments/{experiment_id}/stream")
async def stream_experiment_progress(
    experiment_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> StreamingResponse:
    """Server-Sent Events stream for live experiment progress.

    Emits ``data`` events with ``{status, progress_pct, log}`` until the
    experiment reaches a terminal status, then emits a ``done`` event.
    The client should do a final ``GET /experiments/{id}`` after receiving
    ``done`` to load the complete results.

    Note: Set ``X-Accel-Buffering: no`` in Nginx/proxy config to prevent
    response buffering.
    """
    # Quick ownership check before starting the stream.
    exp = await get_experiment(db, experiment_id)
    if exp is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Experiment not found"
        )
    if exp.created_by != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")

    return StreamingResponse(
        _sse_generator(db, experiment_id, current_user.id),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


# -------------------------------------------------------------------------
# Model Comparison Endpoint (Performance-Optimized)
# -------------------------------------------------------------------------


class ModelComparisonResponse(BaseModel):
    """Model comparison response with metrics for all models."""

    model_config = ConfigDict(from_attributes=True)

    models: list[dict[str, Any]] = Field(description="List of model comparison results")
    best_model: str | None = Field(
        default=None,
        description="ID of the best model when measured metrics are available",
    )
    dataset: str = Field(description="Dataset used for comparison")
    comparison_time_ms: float = Field(
        description="Time taken for comparison in milliseconds"
    )


@router.get("/experiments/models/comparison")
async def get_model_comparison(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ModelComparisonResponse:
    """
    Return available forecasting models without fabricated benchmark metrics.

    Real benchmark comparison can be added when measured metrics are stored for
    each trained model. Until then, the response explicitly marks metrics as
    unavailable instead of returning placeholder evidence.
    """
    import time

    start_time = time.time()
    comparison_data = build_model_comparison_payload()
    elapsed_ms = (time.time() - start_time) * 1000

    return ModelComparisonResponse(
        models=comparison_data["models"],
        best_model=comparison_data["best_model"],
        dataset=comparison_data["dataset"],
        comparison_time_ms=round(elapsed_ms, 2),
    )
