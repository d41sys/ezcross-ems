from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.user import User
from app.repositories.environment import get_environment
from app.schemas.sizing import SizingResponse
from app.services.sizing_service import NoBuildingsError, recommend_environment_sizing

router = APIRouter(prefix="/environments", tags=["sizing"])


@router.post("/{environment_id}/sizing/recommend", response_model=SizingResponse)
async def recommend_sizing(
    environment_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> SizingResponse:
    environment = await get_environment(db, environment_id)
    if environment is None or environment.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Environment not found"
        )
    try:
        return await recommend_environment_sizing(db, environment)
    except NoBuildingsError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
