"""Environment CRUD, file upload, run execution, and export endpoints."""

from __future__ import annotations

from fastapi import (
    APIRouter,
    Depends,
    File,
    Query,
    Response,
    UploadFile,
    status,
)
from fastapi.responses import StreamingResponse

from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.environment import (
    EnvironmentCopy,
    EnvironmentCreate,
    EnvironmentDetailResponse,
    EnvironmentFileListResponse,
    EnvironmentFileUploadResponse,
    EnvironmentListItem,
    EnvironmentResponse,
    EnvironmentUpdate,
)
from app.schemas.environment_run import (
    BatteryFlowsResponse,
    EnvironmentRunCreate,
    EnvironmentRunResponse,
)
from app.services.environment_endpoint_service import (
    EnvironmentEndpointService,
    get_environment_endpoint_service,
)

router = APIRouter(prefix="/environments", tags=["environments"])


@router.get("", response_model=list[EnvironmentListItem])
async def list_environments(
    response: Response,
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    service: EnvironmentEndpointService = Depends(get_environment_endpoint_service),
    current_user: User = Depends(get_current_user),
) -> list[EnvironmentListItem]:
    environments, total = await service.list_environments(
        current_user.id, skip=skip, limit=limit
    )
    response.headers["X-Total-Count"] = str(total)
    return environments


@router.post(
    "", response_model=EnvironmentResponse, status_code=status.HTTP_201_CREATED
)
async def create_environment_endpoint(
    payload: EnvironmentCreate,
    service: EnvironmentEndpointService = Depends(get_environment_endpoint_service),
    current_user: User = Depends(get_current_user),
) -> EnvironmentResponse:
    environment = await service.create_environment(current_user.id, payload)
    return EnvironmentResponse.model_validate(environment)


@router.post(
    "/{environment_id}/copy",
    response_model=EnvironmentResponse,
    status_code=status.HTTP_201_CREATED,
)
async def copy_environment_endpoint(
    environment_id: int,
    payload: EnvironmentCopy,
    service: EnvironmentEndpointService = Depends(get_environment_endpoint_service),
    current_user: User = Depends(get_current_user),
) -> EnvironmentResponse:
    """Copy an environment with its buildings, communities, assets and inputs."""
    environment = await service.copy_environment(
        environment_id, current_user.id, payload
    )
    return EnvironmentResponse.model_validate(environment)


@router.get("/{environment_id}", response_model=EnvironmentDetailResponse)
async def get_environment_endpoint(
    environment_id: int,
    service: EnvironmentEndpointService = Depends(get_environment_endpoint_service),
    current_user: User = Depends(get_current_user),
) -> EnvironmentDetailResponse:
    environment = await service.get_environment(environment_id, current_user.id)
    return EnvironmentDetailResponse.from_environment(environment)


@router.patch("/{environment_id}", response_model=EnvironmentResponse)
async def update_environment_endpoint(
    environment_id: int,
    payload: EnvironmentUpdate,
    service: EnvironmentEndpointService = Depends(get_environment_endpoint_service),
    current_user: User = Depends(get_current_user),
) -> EnvironmentResponse:
    updated = await service.update_environment(environment_id, current_user.id, payload)
    return EnvironmentResponse.model_validate(updated)


@router.delete("/{environment_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_environment_endpoint(
    environment_id: int,
    service: EnvironmentEndpointService = Depends(get_environment_endpoint_service),
    current_user: User = Depends(get_current_user),
) -> None:
    await service.delete_environment(environment_id, current_user.id)


@router.get("/{environment_id}/weather")
async def get_environment_weather(
    environment_id: int,
    service: EnvironmentEndpointService = Depends(get_environment_endpoint_service),
    current_user: User = Depends(get_current_user),
) -> dict[str, object]:
    return await service.get_environment_weather(environment_id, current_user.id)


@router.get("/{environment_id}/files", response_model=EnvironmentFileListResponse)
async def list_environment_files(
    environment_id: int,
    service: EnvironmentEndpointService = Depends(get_environment_endpoint_service),
    current_user: User = Depends(get_current_user),
) -> EnvironmentFileListResponse:
    """List all uploaded files tracked in environment.metadata_.uploaded_files."""
    uploaded_files = await service.list_environment_files(
        environment_id, current_user.id
    )
    return EnvironmentFileListResponse(files=uploaded_files)


@router.post(
    "/{environment_id}/files/demand",
    response_model=EnvironmentFileUploadResponse,
)
async def upload_environment_demand_file(
    environment_id: int,
    file: UploadFile = File(..., description="Demand profile CSV file"),
    service: EnvironmentEndpointService = Depends(get_environment_endpoint_service),
    current_user: User = Depends(get_current_user),
) -> EnvironmentFileUploadResponse:
    return await service.upload_environment_file(
        environment_id,
        current_user.id,
        category="demand",
        upload=file,
    )


@router.post(
    "/{environment_id}/files/pv",
    response_model=EnvironmentFileUploadResponse,
)
async def upload_environment_pv_file(
    environment_id: int,
    file: UploadFile = File(..., description="PV production CSV file"),
    service: EnvironmentEndpointService = Depends(get_environment_endpoint_service),
    current_user: User = Depends(get_current_user),
) -> EnvironmentFileUploadResponse:
    return await service.upload_environment_file(
        environment_id,
        current_user.id,
        category="production",
        upload=file,
    )


@router.post(
    "/{environment_id}/files/building-parameters",
    response_model=EnvironmentFileUploadResponse,
)
async def upload_environment_building_parameters_file(
    environment_id: int,
    file: UploadFile = File(..., description="Building parameter CSV file"),
    service: EnvironmentEndpointService = Depends(get_environment_endpoint_service),
    current_user: User = Depends(get_current_user),
) -> EnvironmentFileUploadResponse:
    return await service.upload_environment_file(
        environment_id,
        current_user.id,
        category="building-parameter",
        upload=file,
    )


@router.post(
    "/{environment_id}/runs",
    response_model=EnvironmentRunResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_environment_run_endpoint(
    environment_id: int,
    payload: EnvironmentRunCreate,
    service: EnvironmentEndpointService = Depends(get_environment_endpoint_service),
    current_user: User = Depends(get_current_user),
) -> EnvironmentRunResponse:
    environment_run = await service.create_environment_run(
        environment_id, current_user.id, payload
    )
    return EnvironmentRunResponse.model_validate(environment_run)


@router.get(
    "/{environment_id}/runs",
    response_model=list[EnvironmentRunResponse],
)
async def list_environment_runs_endpoint(
    environment_id: int,
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=200, ge=1, le=200),
    service: EnvironmentEndpointService = Depends(get_environment_endpoint_service),
    current_user: User = Depends(get_current_user),
) -> list[EnvironmentRunResponse]:
    """List a page of the runs of an environment, newest first."""
    runs = await service.list_environment_runs(
        environment_id, current_user.id, skip=skip, limit=limit
    )
    return [EnvironmentRunResponse.model_validate(r) for r in runs]


@router.get(
    "/{environment_id}/runs/{run_id}",
    response_model=EnvironmentRunResponse,
)
async def get_environment_run_endpoint(
    environment_id: int,
    run_id: int,
    service: EnvironmentEndpointService = Depends(get_environment_endpoint_service),
    current_user: User = Depends(get_current_user),
) -> EnvironmentRunResponse:
    environment_run = await service.get_environment_run(
        environment_id, run_id, current_user.id
    )
    return EnvironmentRunResponse.model_validate(environment_run)


@router.get(
    "/{environment_id}/runs/{run_id}/battery-flows",
    response_model=BatteryFlowsResponse,
)
async def get_environment_run_battery_flows(
    environment_id: int,
    run_id: int,
    simulation_id: str = Query(min_length=1),
    service: EnvironmentEndpointService = Depends(get_environment_endpoint_service),
    current_user: User = Depends(get_current_user),
) -> BatteryFlowsResponse:
    """Split one simulation's battery power into PV, grid and demand directions."""
    return await service.get_run_battery_flows(
        environment_id, run_id, current_user.id, simulation_id
    )


@router.get(
    "/{environment_id}/runs/{run_id}/export",
)
async def export_environment_run(
    environment_id: int,
    run_id: int,
    format: str = Query(default="xlsx", pattern="^xlsx$"),
    service: EnvironmentEndpointService = Depends(get_environment_endpoint_service),
    current_user: User = Depends(get_current_user),
) -> StreamingResponse:
    """Export a completed environment run as an Excel file."""
    del format
    buf, filename = await service.export_environment_run_xlsx(
        environment_id, run_id, current_user.id
    )
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
