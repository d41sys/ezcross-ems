import io
import logging

from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Query,
    Response,
    UploadFile,
    status,
)
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import invalidate
from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.user import User
from app.repositories.environment import (
    count_environments,
    create_environment,
    delete_environment,
    get_environment,
    get_environments,
    update_environment,
)
from app.repositories.environment_run import (
    create_environment_run,
    get_environment_run,
    list_environment_runs,
)
from app.schemas.environment import (
    EnvironmentCreate,
    EnvironmentDetailResponse,
    EnvironmentFileListResponse,
    EnvironmentFileUploadResponse,
    EnvironmentResponse,
    EnvironmentUpdate,
)
from app.schemas.environment_run import EnvironmentRunCreate, EnvironmentRunResponse
from app.services.calculations.outdoor_temperature import generate_temperature_profile
from app.services.environment_file_storage import store_environment_input_file
from app.services.environment_run_runner import run_environment_run

router = APIRouter(prefix="/environments", tags=["environments"])
logger = logging.getLogger(__name__)


@router.get("", response_model=list[EnvironmentResponse])
async def list_environments(
    response: Response,
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[EnvironmentResponse]:
    environments = await get_environments(db, current_user.id, skip=skip, limit=limit)
    total = await count_environments(db, current_user.id)
    response.headers["X-Total-Count"] = str(total)
    return [EnvironmentResponse.model_validate(e) for e in environments]


@router.post(
    "", response_model=EnvironmentResponse, status_code=status.HTTP_201_CREATED
)
async def create_environment_endpoint(
    payload: EnvironmentCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> EnvironmentResponse:
    environment = await create_environment(
        db,
        user_id=current_user.id,
        name=payload.name,
        description=payload.description,
        environment_type=payload.environment_type,
        country=payload.country,
        latitude=payload.latitude,
        longitude=payload.longitude,
    )
    weather = generate_temperature_profile(environment.country.value)
    environment.weather_data = {"hourly_temperatures": weather}
    await db.commit()
    await db.refresh(environment)
    return EnvironmentResponse.model_validate(environment)


@router.get("/{environment_id}", response_model=EnvironmentDetailResponse)
async def get_environment_endpoint(
    environment_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> EnvironmentDetailResponse:
    environment = await get_environment(db, environment_id)
    if environment is None or environment.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Environment not found"
        )
    return EnvironmentDetailResponse.from_environment(environment)


@router.patch("/{environment_id}", response_model=EnvironmentResponse)
async def update_environment_endpoint(
    environment_id: int,
    payload: EnvironmentUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> EnvironmentResponse:
    environment = await get_environment(db, environment_id)
    if environment is None or environment.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Environment not found"
        )
    updated = await update_environment(
        db, environment, **payload.model_dump(exclude_none=True)
    )
    await invalidate("environment_summary")
    return EnvironmentResponse.model_validate(updated)


@router.delete("/{environment_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_environment_endpoint(
    environment_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    environment = await get_environment(db, environment_id)
    if environment is None or environment.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Environment not found"
        )
    await delete_environment(db, environment)
    await invalidate("environment_summary")


@router.get("/{environment_id}/weather")
async def get_environment_weather(
    environment_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, object]:
    environment = await get_environment(db, environment_id)
    if environment is None or environment.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Environment not found"
        )
    return environment.weather_data or {}


@router.get("/{environment_id}/files", response_model=EnvironmentFileListResponse)
async def list_environment_files(
    environment_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> EnvironmentFileListResponse:
    """List all uploaded files tracked in environment.metadata_.uploaded_files"""
    environment = await get_environment(db, environment_id)
    if environment is None or environment.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Environment not found"
        )

    metadata = environment.metadata_ or {}
    uploaded_files = metadata.get("uploaded_files", [])

    return EnvironmentFileListResponse(files=uploaded_files)


@router.post(
    "/{environment_id}/files/demand",
    response_model=EnvironmentFileUploadResponse,
)
async def upload_environment_demand_file(
    environment_id: int,
    file: UploadFile = File(..., description="Demand profile CSV file"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> EnvironmentFileUploadResponse:
    environment = await get_environment(db, environment_id)
    if environment is None or environment.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Environment not found"
        )
    stored = await store_environment_input_file(
        environment_id=environment_id,
        category="demand",
        upload=file,
        db=db,
    )
    return EnvironmentFileUploadResponse(**stored)


@router.post(
    "/{environment_id}/files/pv",
    response_model=EnvironmentFileUploadResponse,
)
async def upload_environment_pv_file(
    environment_id: int,
    file: UploadFile = File(..., description="PV production CSV file"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> EnvironmentFileUploadResponse:
    environment = await get_environment(db, environment_id)
    if environment is None or environment.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Environment not found"
        )
    stored = await store_environment_input_file(
        environment_id=environment_id,
        category="production",
        upload=file,
        db=db,
    )
    return EnvironmentFileUploadResponse(**stored)


@router.post(
    "/{environment_id}/files/building-parameters",
    response_model=EnvironmentFileUploadResponse,
)
async def upload_environment_building_parameters_file(
    environment_id: int,
    file: UploadFile = File(..., description="Building parameter CSV file"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> EnvironmentFileUploadResponse:
    environment = await get_environment(db, environment_id)
    if environment is None or environment.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Environment not found"
        )
    stored = await store_environment_input_file(
        environment_id=environment_id,
        category="building-parameter",
        upload=file,
        db=db,
    )
    return EnvironmentFileUploadResponse(**stored)


@router.post(
    "/{environment_id}/runs",
    response_model=EnvironmentRunResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_environment_run_endpoint(
    environment_id: int,
    payload: EnvironmentRunCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> EnvironmentRunResponse:
    environment = await get_environment(db, environment_id)
    if environment is None or environment.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Environment not found"
        )
    environment_run = await create_environment_run(
        db,
        environment_id=environment_id,
        algorithm=payload.algorithm,
        selected_simulation_ids=payload.selected_simulation_ids,
        input_metadata_snapshot=payload.input_metadata_snapshot,
        status=payload.status,
    )

    # Run synchronously so the response always contains result_summary.
    # The frontend receives completed results in the same HTTP call — no polling needed.
    try:
        await run_environment_run(environment_run.id, db)
    except Exception:
        logger.exception("Environment run %d failed", environment_run.id)
    # Always refresh from DB to return the actual persisted state
    # (RUNNING/COMPLETED/FAILED with error_message if the runner handled it).
    refreshed = await get_environment_run(db, environment_run.id)
    if refreshed is not None:
        environment_run = refreshed

    return EnvironmentRunResponse.model_validate(environment_run)


@router.get(
    "/{environment_id}/runs",
    response_model=list[EnvironmentRunResponse],
)
async def list_environment_runs_endpoint(
    environment_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[EnvironmentRunResponse]:
    """List all runs for an environment, newest first."""
    environment = await get_environment(db, environment_id)
    if environment is None or environment.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Environment not found"
        )
    runs = await list_environment_runs(db, environment_id)
    return [EnvironmentRunResponse.model_validate(r) for r in runs]


@router.get(
    "/{environment_id}/runs/{run_id}",
    response_model=EnvironmentRunResponse,
)
async def get_environment_run_endpoint(
    environment_id: int,
    run_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> EnvironmentRunResponse:
    environment = await get_environment(db, environment_id)
    if environment is None or environment.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Environment not found"
        )
    environment_run = await get_environment_run(db, run_id)
    if environment_run is None or environment_run.environment_id != environment_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Environment run not found",
        )
    return EnvironmentRunResponse.model_validate(environment_run)


@router.get(
    "/{environment_id}/runs/{run_id}/export",
)
async def export_environment_run(
    environment_id: int,
    run_id: int,
    format: str = Query(default="xlsx", pattern="^xlsx$"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> StreamingResponse:
    """Export a completed environment run as an Excel file."""
    environment = await get_environment(db, environment_id)
    if environment is None or environment.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Environment not found"
        )
    environment_run = await get_environment_run(db, run_id)
    if environment_run is None or environment_run.environment_id != environment_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Environment run not found",
        )

    from openpyxl import Workbook  # type: ignore[import-untyped] # noqa: PLC0415

    wb = Workbook()

    # ── Sheet 1: KPIs ────────────────────────────────────────────────────────
    ws_kpis = wb.active
    ws_kpis.title = "KPIs"
    ws_kpis.append(["KPI", "Value"])

    result_summary = environment_run.result_summary or {}
    by_sim = result_summary.get("by_simulation_id", {})
    # Flatten KPIs across all simulations
    kpi_rows: list[tuple[str, float | str]] = []
    if by_sim:
        for sim_id, sim_data in by_sim.items():
            kpis = sim_data.get("kpis", {}) if isinstance(sim_data, dict) else {}
            for key, val in kpis.items():
                kpi_rows.append((f"{sim_id}/{key}", val))
    if not kpi_rows:
        # Fallback: dump top-level keys
        for key, val in result_summary.items():
            if isinstance(val, (int, float, str)):
                kpi_rows.append((key, val))

    for label, value in kpi_rows:
        ws_kpis.append([label, value])

    # ── Sheet 2: Monthly Series ──────────────────────────────────────────────
    ws_monthly = wb.create_sheet("Monthly Series")
    months = [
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
    ]
    headers = [
        "Month",
        "Demand",
        "PV",
        "Grid Import",
        "Grid Export",
        "Battery",
        "SOC",
        "Cost",
    ]
    ws_monthly.append(headers)

    # Try to extract monthly series from result_summary
    from typing import Any

    monthly: list[dict[str, Any]] = []
    if by_sim:
        first_sim: dict[str, Any] = next(iter(by_sim.values()), {})
        if isinstance(first_sim, dict):
            monthly = first_sim.get("monthly_series", [])

    for i, month in enumerate(months):
        row_data = monthly[i] if i < len(monthly) else {}
        ws_monthly.append(
            [
                month,
                row_data.get("demand", 0),
                row_data.get("pv", 0),
                row_data.get("grid_import", 0),
                row_data.get("grid_export", 0),
                row_data.get("battery", 0),
                row_data.get("soc", 0),
                row_data.get("cost", 0),
            ]
        )

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)

    filename = f"run_{run_id}_export.xlsx"
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
