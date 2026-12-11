"""Library endpoints: datasets, references, and simulation runs."""

import json
from typing import Annotated

from fastapi import (
    APIRouter,
    Depends,
    Form,
    HTTPException,
    Query,
    UploadFile,
    status,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user, get_current_workspace
from app.models.enums import DatasetCategory, FileType, ReferenceType, WorkspaceRole
from app.models.environment import Environment
from app.models.environment_run import EnvironmentRun
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMember
from app.repositories import dataset_repository, reference_repository
from app.schemas.library import (
    DatasetInspectRead,
    DatasetRead,
    DatasetReadWithPreview,
    DatasetVersionRead,
    ReferenceCreate,
    ReferenceRead,
    ReferenceSearchRequest,
    ReferenceSearchResponse,
    ReferenceUpdate,
    SimulationRunLibraryRead,
)
from app.services import reference_search_service, workspace_service
from app.services.library_service import MAX_FILE_SIZE, LibraryService

router = APIRouter(tags=["library"])

# Convenience alias ─ keeps parameter lines within 88 chars
CurrentWorkspace = Annotated[
    tuple[Workspace, WorkspaceMember], Depends(get_current_workspace)
]


# ── Datasets ──────────────────────────────────────────────────────────────────


@router.post(
    "/library/datasets",
    response_model=DatasetRead,
    status_code=status.HTTP_201_CREATED,
)
async def upload_dataset(
    workspace_and_member: CurrentWorkspace,
    file: UploadFile,
    name: str = Form(..., min_length=1, max_length=255),
    description: str | None = Form(default=None),
    file_type: FileType = Form(...),
    category: DatasetCategory = Form(...),
    tags: str = Form(default="[]"),  # JSON-encoded list of strings
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> DatasetRead:
    workspace, member = workspace_and_member
    workspace_service.check_permission(member, WorkspaceRole.MEMBER)

    content = await file.read()
    dataset = await LibraryService.upload_dataset(
        db,
        content=content,
        filename=file.filename,
        name=name,
        description=description,
        file_type=file_type,
        category=category,
        tags=LibraryService.parse_tags(tags),
        uploaded_by=current_user.id,
        workspace_id=workspace.id,
        validate_csv=False,
    )
    return DatasetRead.model_validate(dataset)


@router.get("/library/datasets", response_model=list[DatasetRead])
async def list_datasets(
    workspace_and_member: CurrentWorkspace,
    db: AsyncSession = Depends(get_db),
    search: str | None = Query(default=None),
    category: DatasetCategory | None = Query(default=None),
    tags: list[str] | None = Query(default=None),
) -> list[DatasetRead]:
    workspace, member = workspace_and_member
    workspace_service.check_permission(member, WorkspaceRole.VIEWER)

    datasets = await dataset_repository.list_for_workspace(
        db,
        workspace.id,
        category=category,
        search=search,
        tags=tags,
    )
    return [DatasetRead.model_validate(d) for d in datasets]


@router.get(
    "/library/datasets/{dataset_id}",
    response_model=DatasetReadWithPreview,
)
async def get_dataset(
    workspace_and_member: CurrentWorkspace,
    dataset_id: int,
    db: AsyncSession = Depends(get_db),
) -> DatasetReadWithPreview:
    workspace, member = workspace_and_member
    workspace_service.check_permission(member, WorkspaceRole.VIEWER)

    dataset = await dataset_repository.get_by_id(db, dataset_id)
    if dataset is None or dataset.workspace_id != workspace.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Dataset not found"
        )

    base = DatasetReadWithPreview.model_validate(dataset)

    if dataset.file_type == FileType.CSV:
        full_path = LibraryService.resolve_upload_path(dataset.file_path)
        columns, rows = LibraryService.read_csv_preview(full_path, max_rows=50)
        base.preview_columns = columns or None
        base.preview_rows = rows or None

    return base


@router.get(
    "/library/datasets/{dataset_id}/versions",
    response_model=list[DatasetVersionRead],
)
async def list_dataset_versions(
    workspace_and_member: CurrentWorkspace,
    dataset_id: int,
    db: AsyncSession = Depends(get_db),
) -> list[DatasetVersionRead]:
    workspace, member = workspace_and_member
    workspace_service.check_permission(member, WorkspaceRole.VIEWER)

    dataset = await dataset_repository.get_by_id(db, dataset_id)
    if dataset is None or dataset.workspace_id != workspace.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Dataset not found"
        )

    return await LibraryService.list_dataset_versions(db, dataset)


@router.get(
    "/library/datasets/{dataset_id}/inspect",
    response_model=DatasetInspectRead,
)
async def inspect_dataset(
    workspace_and_member: CurrentWorkspace,
    dataset_id: int,
    rows: int = Query(default=20, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
) -> DatasetInspectRead:
    workspace, member = workspace_and_member
    workspace_service.check_permission(member, WorkspaceRole.VIEWER)

    dataset = await dataset_repository.get_by_id(db, dataset_id)
    if dataset is None or dataset.workspace_id != workspace.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Dataset not found"
        )

    return await LibraryService.inspect_dataset(db, dataset, sample_rows=rows)


@router.delete(
    "/library/datasets/{dataset_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_dataset(
    workspace_and_member: CurrentWorkspace,
    dataset_id: int,
    force: bool = Query(default=False),
    db: AsyncSession = Depends(get_db),
) -> None:
    workspace, member = workspace_and_member
    workspace_service.check_permission(member, WorkspaceRole.MEMBER)

    dataset = await dataset_repository.get_by_id(db, dataset_id)
    if dataset is None or dataset.workspace_id != workspace.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Dataset not found"
        )

    await LibraryService.delete_dataset(db, dataset, force=force)


# ── References ────────────────────────────────────────────────────────────────


@router.post(
    "/library/references",
    response_model=ReferenceRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_reference(
    workspace_and_member: CurrentWorkspace,
    title: str = Form(..., min_length=1, max_length=500),
    ref_type: ReferenceType = Form(...),
    description: str | None = Form(default=None),
    url: str | None = Form(default=None),
    authors: str | None = Form(default=None),
    year: int | None = Form(default=None),
    doi: str | None = Form(default=None),
    tags: str = Form(default="[]"),
    file: UploadFile | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ReferenceRead:
    workspace, member = workspace_and_member
    workspace_service.check_permission(member, WorkspaceRole.MEMBER)

    try:
        parsed_tags: list[str] = json.loads(tags) if tags.strip() else []
        if not isinstance(parsed_tags, list):
            parsed_tags = []
    except (json.JSONDecodeError, ValueError):
        parsed_tags = []

    # Validate year range here (Form doesn't run Pydantic field validators)
    if year is not None and not (1900 <= year <= 2100):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="year must be between 1900 and 2100",
        )

    file_path: str | None = None
    if file is not None:
        content = await file.read()
        if len(content) > MAX_FILE_SIZE:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail="File exceeds the 50 MB upload limit",
            )
        dest_dir = LibraryService.get_reference_upload_path(workspace.id)
        relative_path, _ = await LibraryService.save_uploaded_file(
            file, dest_dir, content=content
        )
        file_path = relative_path

    data = ReferenceCreate(
        title=title,
        description=description,
        ref_type=ref_type,
        url=url,
        authors=authors,
        year=year,
        doi=doi,
        tags=parsed_tags,
    )

    reference = await reference_repository.create(
        db,
        workspace_id=workspace.id,
        data=data,
        created_by=current_user.id,
        file_path=file_path,
    )
    return ReferenceRead.model_validate(reference)


@router.post("/library/references/search", response_model=ReferenceSearchResponse)
async def search_references(
    data: ReferenceSearchRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ReferenceSearchResponse:
    """Retrieve the uploaded papers that best match the query (the agent's tool).

    No workspace header: it searches the workspaces the user is a member of.
    """
    return await reference_search_service.search_references(db, current_user, data)


@router.get("/library/references", response_model=list[ReferenceRead])
async def list_references(
    workspace_and_member: CurrentWorkspace,
    db: AsyncSession = Depends(get_db),
    search: str | None = Query(default=None),
    ref_type: ReferenceType | None = Query(default=None),
    tags: list[str] | None = Query(default=None),
) -> list[ReferenceRead]:
    workspace, member = workspace_and_member
    workspace_service.check_permission(member, WorkspaceRole.VIEWER)

    references = await reference_repository.list_for_workspace(
        db,
        workspace.id,
        ref_type=ref_type,
        search=search,
        tags=tags,
    )
    return [ReferenceRead.model_validate(r) for r in references]


@router.get("/library/references/{reference_id}", response_model=ReferenceRead)
async def get_reference(
    workspace_and_member: CurrentWorkspace,
    reference_id: int,
    db: AsyncSession = Depends(get_db),
) -> ReferenceRead:
    workspace, member = workspace_and_member
    workspace_service.check_permission(member, WorkspaceRole.VIEWER)

    reference = await reference_repository.get_by_id(db, reference_id)
    if reference is None or reference.workspace_id != workspace.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Reference not found"
        )
    return ReferenceRead.model_validate(reference)


@router.patch("/library/references/{reference_id}", response_model=ReferenceRead)
async def update_reference(
    workspace_and_member: CurrentWorkspace,
    reference_id: int,
    payload: ReferenceUpdate,
    db: AsyncSession = Depends(get_db),
) -> ReferenceRead:
    workspace, member = workspace_and_member
    workspace_service.check_permission(member, WorkspaceRole.MEMBER)

    reference = await reference_repository.get_by_id(db, reference_id)
    if reference is None or reference.workspace_id != workspace.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Reference not found"
        )

    updated = await reference_repository.update(db, reference, payload)
    return ReferenceRead.model_validate(updated)


@router.delete(
    "/library/references/{reference_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_reference(
    workspace_and_member: CurrentWorkspace,
    reference_id: int,
    db: AsyncSession = Depends(get_db),
) -> None:
    workspace, member = workspace_and_member
    workspace_service.check_permission(member, WorkspaceRole.MEMBER)

    reference = await reference_repository.get_by_id(db, reference_id)
    if reference is None or reference.workspace_id != workspace.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Reference not found"
        )

    await reference_repository.delete(db, reference)


# ── Simulations library ───────────────────────────────────────────────────────


@router.get(
    "/library/simulations",
    response_model=list[SimulationRunLibraryRead],
)
async def list_simulation_runs(
    workspace_and_member: CurrentWorkspace,
    db: AsyncSession = Depends(get_db),
    search: str | None = Query(default=None, description="Filter by environment name"),
    algorithm: str | None = Query(default=None),
    tags: list[str] | None = Query(  # noqa: ARG001
        default=None,
        description="Reserved — not yet filterable (no tags field on runs)",
    ),
) -> list[SimulationRunLibraryRead]:
    """List all environment runs that belong to this workspace.

    Joins ``environment_runs → environments`` and filters by
    ``environments.workspace_id``.
    """
    workspace, member = workspace_and_member
    workspace_service.check_permission(member, WorkspaceRole.VIEWER)

    stmt = (
        select(EnvironmentRun, Environment.name.label("env_name"))
        .join(Environment, EnvironmentRun.environment_id == Environment.id)
        .where(Environment.workspace_id == workspace.id)
    )

    if search:
        stmt = stmt.where(Environment.name.ilike(f"%{search}%"))

    if algorithm:
        stmt = stmt.where(EnvironmentRun.algorithm.ilike(f"%{algorithm}%"))

    stmt = stmt.order_by(EnvironmentRun.created_at.desc())

    result = await db.execute(stmt)
    rows = result.all()

    output: list[SimulationRunLibraryRead] = []
    for run, env_name in rows:
        output.append(
            SimulationRunLibraryRead(
                id=run.id,
                environment_id=run.environment_id,
                environment_name=env_name,
                algorithm=run.algorithm,
                status=run.status,
                result_summary=run.result_summary,
                created_at=run.created_at,
                updated_at=run.updated_at,
            )
        )
    return output
