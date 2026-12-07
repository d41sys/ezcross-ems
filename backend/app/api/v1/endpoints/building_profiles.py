"""Building demand and PV profile HTTP endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.enums import ProfileKind
from app.models.user import User
from app.schemas.comparison import BuildingProfileResponse, BuildingProfileSummary
from app.services import building_profile_service
from app.services.building_profile_service import BuildingProfileServiceError

router = APIRouter(tags=["building-profiles"])


def _to_http_error(exc: BuildingProfileServiceError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.detail)


async def _get_building_or_404(
    db: AsyncSession,
    building_id: int,
    user_id: int,
) -> object:
    """Thin adapter preserved for sibling endpoints (e.g. ``comparisons``)."""
    try:
        return await building_profile_service.get_owned_building(
            db, building_id=building_id, user_id=user_id
        )
    except BuildingProfileServiceError as exc:
        raise _to_http_error(exc) from exc


@router.post(
    "/buildings/{building_id}/profiles/demand",
    response_model=BuildingProfileResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_demand_profile(
    building_id: int,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> BuildingProfileResponse:
    try:
        return await building_profile_service.upload_profile(
            db,
            building_id=building_id,
            user_id=current_user.id,
            kind=ProfileKind.DEMAND,
            content_type=file.content_type,
            read_content=file.read,
        )
    except BuildingProfileServiceError as exc:
        raise _to_http_error(exc) from exc


@router.post(
    "/buildings/{building_id}/profiles/pv",
    response_model=BuildingProfileResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_pv_profile(
    building_id: int,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> BuildingProfileResponse:
    try:
        return await building_profile_service.upload_profile(
            db,
            building_id=building_id,
            user_id=current_user.id,
            kind=ProfileKind.PV,
            content_type=file.content_type,
            read_content=file.read,
        )
    except BuildingProfileServiceError as exc:
        raise _to_http_error(exc) from exc


@router.get(
    "/buildings/{building_id}/profiles",
    response_model=list[BuildingProfileSummary],
)
async def list_profiles(
    building_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[BuildingProfileSummary]:
    try:
        return await building_profile_service.list_profiles(
            db,
            building_id=building_id,
            user_id=current_user.id,
        )
    except BuildingProfileServiceError as exc:
        raise _to_http_error(exc) from exc


@router.delete(
    "/buildings/{building_id}/profiles/{kind}/{year}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_profile(
    building_id: int,
    kind: ProfileKind,
    year: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    try:
        await building_profile_service.delete_profile(
            db,
            building_id=building_id,
            user_id=current_user.id,
            kind=kind,
            year=year,
        )
    except BuildingProfileServiceError as exc:
        raise _to_http_error(exc) from exc
