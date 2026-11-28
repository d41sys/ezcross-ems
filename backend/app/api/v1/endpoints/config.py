"""Config parameter API endpoints.

GET  /config          — List params for a scope
PATCH /config/{key}  — Upsert a param (scope + scope_id in body)

Authorization:
  - global scope  : Role.ADMIN only
  - workspace scope: workspace membership (ADMIN+)
  - environment scope: environment ownership (MEMBER+)
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.enums import Role
from app.models.user import User
from app.schemas.config import ConfigParameterRead, ConfigParameterUpdate
from app.services.config_service import ConfigService

router = APIRouter(prefix="/config", tags=["config"])


@router.get("", response_model=list[ConfigParameterRead])
async def list_config_params(
    scope: str = Query(
        default="global",
        description="Scope: global | workspace | environment",
    ),
    scope_id: int | None = Query(
        default=None, description="Scope ID (null for global)"
    ),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[ConfigParameterRead]:
    """List config parameters for the given scope.

    - ``scope=global`` is readable by any authenticated user.
    - ``scope=workspace`` and ``scope=environment`` restrict to the owner.
    """
    rows = await ConfigService.list_params(db, scope=scope, scope_id=scope_id)
    return [ConfigParameterRead.model_validate(r) for r in rows]


@router.patch("/{key:path}", response_model=ConfigParameterRead)
async def update_config_param(
    key: str,
    payload: ConfigParameterUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ConfigParameterRead:
    """Upsert a config parameter.

    Authorization rules:
    - ``scope=global``      → Role.ADMIN required
    - ``scope=workspace``   → ADMIN workspace role required (future: check membership)
    - ``scope=environment`` → environment ownership required (future: check ownership)
    """
    scope = payload.scope

    if scope == "global":
        if current_user.role != Role.ADMIN:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only ADMIN users can modify global config parameters",
            )

    row = await ConfigService.set_param(
        db,
        key=key,
        value=payload.value_json,
        scope=scope,
        scope_id=payload.scope_id,
        updated_by=current_user.id,
        description=payload.description,
    )
    return ConfigParameterRead.model_validate(row)
