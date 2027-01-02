"""Application service backing the ``/environments`` API endpoints.

Encapsulates tenant ownership checks, repository orchestration, cache
invalidation, synchronous run execution, and Excel workbook export so that
``app.api.v1.endpoints.environments`` remains a thin HTTP adapter with zero
direct SQLAlchemy usage.
"""

from __future__ import annotations

import asyncio
import importlib
import io
import logging
from collections.abc import Sequence
from typing import Any, Protocol, cast

import numpy as np
from fastapi import Depends, HTTPException, UploadFile, status
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import invalidate
from app.core.database import get_db
from app.models.environment import Environment
from app.models.environment_run import EnvironmentRun
from app.repositories import environment as environment_repo
from app.repositories import environment_copy as environment_copy_repo
from app.repositories import environment_run as environment_run_repo
from app.repositories import simulation as simulation_repo
from app.schemas.environment import (
    EnvironmentCopy,
    EnvironmentCreate,
    EnvironmentFileUploadResponse,
    EnvironmentListItem,
    EnvironmentUpdate,
)
from app.schemas.environment_run import BatteryFlowsResponse, EnvironmentRunCreate
from app.services import environment_run_runner
from app.services.calculations.battery_flows import split_battery_flows
from app.services.calculations.outdoor_temperature import generate_temperature_profile
from app.services.environment_copy import renumber_metadata
from app.services.environment_file_storage import (
    StoredUploadKind,
    copy_environment_input_files,
    delete_environment_input_files,
    store_environment_input_file,
)
from app.services.troef.building_inputs import map_metadata_to_runtime_input

logger = logging.getLogger(__name__)

# The key of the metadata that only an upload writes.
_UPLOADS = "uploaded_files"

_RUNNER_EXECUTION_ERRORS = (
    RuntimeError,
    ValueError,
    LookupError,
    ArithmeticError,
    OSError,
    SQLAlchemyError,
)

_EXPORT_MONTHS: tuple[str, ...] = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)

_EXPORT_MONTHLY_HEADERS: list[str] = [
    "Simulation",
    "Month",
    "Demand (kWh)",
    "PV (kWh)",
    "Grid Import (kWh)",
    "Grid Export (kWh)",
    "Battery Charge (kWh)",
    "Battery Discharge (kWh)",
    "Mean SOC (%)",
]
_EXPORT_FLOWS = (
    "demand",
    "pv",
    "grid_import",
    "grid_export",
    "battery_charge",
    "battery_discharge",
)


class _WorksheetProtocol(Protocol):
    title: str

    def append(self, iterable: Sequence[object]) -> None: ...


class _WorkbookProtocol(Protocol):
    @property
    def active(self) -> _WorksheetProtocol | None: ...

    def create_sheet(self, title: str) -> _WorksheetProtocol: ...

    def save(self, filename: io.BytesIO) -> None: ...


def _new_workbook() -> _WorkbookProtocol:
    openpyxl_module = importlib.import_module("openpyxl")
    workbook_cls = openpyxl_module.Workbook
    return cast(_WorkbookProtocol, workbook_cls())


def _monthly_rows(series: dict[str, Any]) -> list[list[object]]:
    """The energy of each month of a stored run, which has a value per hour from 1 January."""
    hours = np.datetime64("2025-01-01T00", "h") + np.arange(len(series["demand"]))
    month_of_hour = hours.astype("datetime64[M]").astype(int) % 12

    def by_month(name: str) -> np.ndarray:
        values = np.asarray(series[name], dtype=float)
        return np.bincount(month_of_hour, weights=values, minlength=12)

    flows = [by_month(name) for name in _EXPORT_FLOWS]
    hours_in_month = np.bincount(month_of_hour, minlength=12)
    soc = by_month("soc") / np.maximum(hours_in_month, 1)
    # Old runs of a community have percents, the others have fractions.
    soc *= 1.0 if max(series["soc"], default=0.0) > 1.0 else 100.0
    return [
        [
            label,
            *(round(float(flow[month]), 2) for flow in flows),
            round(float(soc[month]), 1),
        ]
        for month, label in enumerate(_EXPORT_MONTHS)
        if hours_in_month[month]
    ]


def build_environment_run_workbook_bytes(result_summary: dict[str, Any]) -> io.BytesIO:
    """Render an environment run's ``result_summary`` into an XLSX byte buffer."""
    wb = _new_workbook()

    ws_kpis = wb.active
    if ws_kpis is None:
        ws_kpis = wb.create_sheet("KPIs")
    else:
        ws_kpis.title = "KPIs"
    ws_kpis.append(["KPI", "Value"])

    # Runs are stored by the id of their simulation. Old ones have one more level.
    stored = result_summary.get("by_simulation_id", result_summary)
    results = {
        sim_id: result
        for sim_id, result in (stored.items() if isinstance(stored, dict) else ())
        if isinstance(result, dict)
    }
    for sim_id, result in results.items():
        kpis = result.get("kpis")
        for key, value in kpis.items() if isinstance(kpis, dict) else ():
            ws_kpis.append([f"{sim_id}/{key}", value])
    for key, value in result_summary.items():
        if isinstance(value, (int, float, str)):
            ws_kpis.append([key, value])

    ws_monthly = wb.create_sheet("Monthly Series")
    ws_monthly.append(_EXPORT_MONTHLY_HEADERS)
    for sim_id, result in results.items():
        series = result.get("series")
        if isinstance(series, dict):
            for row in _monthly_rows(series):
                ws_monthly.append([sim_id, *row])

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def build_run_battery_flows(
    run: EnvironmentRun, simulation_id: str
) -> BatteryFlowsResponse | None:
    """Split the battery power of one stored simulation; None when it has no result."""
    result = (run.result_summary or {}).get(simulation_id)
    if not isinstance(result, dict) or not isinstance(result.get("series"), dict):
        return None
    if "lec_series" in result:
        # Several batteries, stored as one sum and without their capacities.
        return BatteryFlowsResponse(flows=None, reason="community", failed_hours=0)

    metadata = run.input_metadata_snapshot or {}
    rows = metadata.get("simulation_rows")
    row = next(
        (
            row
            for row in (rows if isinstance(rows, list) else [])
            if isinstance(row, dict) and str(row.get("id")) == simulation_id
        ),
        None,
    )
    if row is None:
        return BatteryFlowsResponse(flows=None, reason="incomplete", failed_hours=0)
    try:
        runtime = map_metadata_to_runtime_input(
            environment_id=run.environment_id, simulation_row=row, metadata=metadata
        )
    except ValueError:
        # Settings an older version accepted.
        return BatteryFlowsResponse(flows=None, reason="incomplete", failed_hours=0)
    hidden_fields = result.get("hidden_fields") or {}
    return BatteryFlowsResponse.model_validate(
        split_battery_flows(
            result["series"],
            capacity_kwh=runtime.bat_cap * runtime.bat_factor,
            charge_efficiency=runtime.bat_ch_eff,
            discharge_efficiency=runtime.bat_disch_eff,
            soc_unit=(
                "kwh" if hidden_fields.get("algorithm") == "ai_dispatch" else "fraction"
            ),
            soc_start=result.get("soc_start"),
        )
    )


class EnvironmentEndpointService:
    """Service orchestrating environment CRUD, uploads, runs, and exports."""

    def __init__(self, db: AsyncSession) -> None:
        self._db = db

    async def _get_owned_environment_or_404(
        self,
        environment_id: int,
        user_id: int,
        *,
        for_update: bool = False,
    ) -> Environment:
        environment = await environment_repo.get_environment(
            self._db, environment_id, for_update=for_update
        )
        if environment is None or environment.user_id != user_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Environment not found",
            )
        return environment

    async def _get_owned_run_or_404(
        self,
        environment_id: int,
        run_id: int,
        user_id: int,
    ) -> EnvironmentRun:
        await self._get_owned_environment_or_404(environment_id, user_id)
        environment_run = await environment_run_repo.get_environment_run(
            self._db, run_id
        )
        if environment_run is None or environment_run.environment_id != environment_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Environment run not found",
            )
        return environment_run

    async def list_environments(
        self,
        user_id: int,
        *,
        skip: int = 0,
        limit: int = 50,
    ) -> tuple[list[EnvironmentListItem], int]:
        environments = await environment_repo.get_environments(
            self._db, user_id, skip=skip, limit=limit
        )
        experiments = await simulation_repo.count_simulations_by_environment(
            self._db, [environment.id for environment in environments]
        )
        total = await environment_repo.count_environments(self._db, user_id)
        items = [
            EnvironmentListItem.from_environment(e, experiments.get(e.id, 0))
            for e in environments
        ]
        return items, total

    async def create_environment(
        self,
        user_id: int,
        payload: EnvironmentCreate,
    ) -> Environment:
        weather = generate_temperature_profile(payload.country)
        return await environment_repo.create_environment(
            self._db,
            user_id=user_id,
            name=payload.name,
            description=payload.description,
            environment_type=payload.environment_type,
            country=payload.country,
            latitude=payload.latitude,
            longitude=payload.longitude,
            weather_data={"hourly_temperatures": weather},
        )

    async def get_environment(
        self,
        environment_id: int,
        user_id: int,
    ) -> Environment:
        return await self._get_owned_environment_or_404(environment_id, user_id)

    async def update_environment(
        self,
        environment_id: int,
        user_id: int,
        payload: EnvironmentUpdate,
    ) -> Environment:
        # Uploads take the same lock: what they write to the metadata is kept below.
        environment = await self._get_owned_environment_or_404(
            environment_id, user_id, for_update=True
        )
        fields = payload.model_dump(exclude_none=True)
        if "metadata" in fields:
            # The list of uploaded files is of the server.
            metadata = {k: v for k, v in fields["metadata"].items() if k != _UPLOADS}
            stored = environment.metadata_ or {}
            if _UPLOADS in stored:
                metadata[_UPLOADS] = stored[_UPLOADS]
            fields["metadata"] = metadata
        updated = await environment_repo.update_environment(
            self._db, environment, **fields
        )
        await invalidate("environment_summary")
        return updated

    async def copy_environment(
        self,
        environment_id: int,
        user_id: int,
        payload: EnvironmentCopy,
    ) -> Environment:
        """Copy an environment with its site and inputs, or leave nothing behind."""
        # Uploads take the same lock, so the files match the metadata that lists them.
        source = await environment_repo.lock_at_one_moment(
            self._db, environment_id, user_id=user_id
        )
        if source is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Environment not found",
            )
        environment, buildings, lecs = await environment_copy_repo.copy_environment(
            self._db, source, name=payload.name
        )
        copy_id = environment.id
        saved = False
        try:
            files = await asyncio.to_thread(
                copy_environment_input_files, source, copy_id
            )
            if source.metadata_ is not None:
                environment.metadata_ = renumber_metadata(
                    source.metadata_, buildings=buildings, lecs=lecs, files=files
                )
            await self._db.commit()
            saved = True
        finally:
            if not saved:
                await asyncio.to_thread(delete_environment_input_files, copy_id)
        await self._db.refresh(environment)
        await invalidate("environment_summary")
        return environment

    async def delete_environment(
        self,
        environment_id: int,
        user_id: int,
    ) -> None:
        environment = await self._get_owned_environment_or_404(environment_id, user_id)
        await environment_repo.delete_environment(self._db, environment)
        await invalidate("environment_summary")

    async def get_environment_weather(
        self,
        environment_id: int,
        user_id: int,
    ) -> dict[str, object]:
        environment = await self._get_owned_environment_or_404(environment_id, user_id)
        return dict(environment.weather_data) if environment.weather_data else {}

    async def list_environment_files(
        self,
        environment_id: int,
        user_id: int,
    ) -> list[EnvironmentFileUploadResponse]:
        environment = await self._get_owned_environment_or_404(environment_id, user_id)
        metadata = environment.metadata_ or {}
        uploaded_files = metadata.get("uploaded_files", [])
        if not isinstance(uploaded_files, list):
            return []
        return [
            EnvironmentFileUploadResponse.model_validate(item)
            for item in uploaded_files
        ]

    async def upload_environment_file(
        self,
        environment_id: int,
        user_id: int,
        *,
        category: StoredUploadKind,
        upload: UploadFile,
    ) -> EnvironmentFileUploadResponse:
        await self._get_owned_environment_or_404(environment_id, user_id)
        stored = await store_environment_input_file(
            environment_id=environment_id,
            category=category,
            upload=upload,
            db=self._db,
        )
        return EnvironmentFileUploadResponse(**stored)

    async def create_environment_run(
        self,
        environment_id: int,
        user_id: int,
        payload: EnvironmentRunCreate,
    ) -> EnvironmentRun:
        await self._get_owned_environment_or_404(environment_id, user_id)
        environment_run = await environment_run_repo.create_environment_run(
            self._db,
            environment_id=environment_id,
            algorithm=payload.algorithm,
            selected_simulation_ids=payload.selected_simulation_ids,
            input_metadata_snapshot=payload.input_metadata_snapshot,
        )

        # Run synchronously so the response always contains result_summary.
        try:
            await environment_run_runner.run_environment_run(
                environment_run.id, self._db
            )
        except _RUNNER_EXECUTION_ERRORS:
            logger.exception("Environment run %d failed", environment_run.id)

        # Always refresh from DB to return the actual persisted state
        # (RUNNING/COMPLETED/FAILED with error_message if the runner handled it).
        refreshed = await environment_run_repo.get_environment_run(
            self._db, environment_run.id
        )
        if refreshed is not None:
            environment_run = refreshed
        return environment_run

    async def list_environment_runs(
        self,
        environment_id: int,
        user_id: int,
        *,
        skip: int,
        limit: int,
    ) -> list[EnvironmentRun]:
        await self._get_owned_environment_or_404(environment_id, user_id)
        return await environment_run_repo.list_environment_runs(
            self._db, environment_id, skip=skip, limit=limit
        )

    async def get_environment_run(
        self,
        environment_id: int,
        run_id: int,
        user_id: int,
    ) -> EnvironmentRun:
        return await self._get_owned_run_or_404(environment_id, run_id, user_id)

    async def get_run_battery_flows(
        self,
        environment_id: int,
        run_id: int,
        user_id: int,
        simulation_id: str,
    ) -> BatteryFlowsResponse:
        run = await self._get_owned_run_or_404(environment_id, run_id, user_id)
        flows = build_run_battery_flows(run, simulation_id)
        if flows is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="The run has no result for this simulation",
            )
        return flows

    async def export_environment_run_xlsx(
        self,
        environment_id: int,
        run_id: int,
        user_id: int,
    ) -> tuple[io.BytesIO, str]:
        environment_run = await self._get_owned_run_or_404(
            environment_id, run_id, user_id
        )
        buf = build_environment_run_workbook_bytes(environment_run.result_summary or {})
        return buf, f"run_{run_id}_export.xlsx"


def get_environment_endpoint_service(
    db: AsyncSession = Depends(get_db),
) -> EnvironmentEndpointService:
    """FastAPI dependency returning a request-scoped environment endpoint service."""
    return EnvironmentEndpointService(db)
