"""Config parameter API endpoints.

GET  /config          — List params for a scope
PATCH /config/{key}  — Upsert a param (scope + scope_id in body)
DELETE /config/{key} — Delete a param, so the next lower scope applies

Authorization (enforced in ConfigService):
  - global scope      : any authenticated user (read), Role.ADMIN (write)
  - workspace scope   : workspace member (read), workspace ADMIN/OWNER (write)
  - environment scope : environment owner (read & write)
  - platform Role.ADMIN may read/write any existing workspace or environment
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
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
    - ``scope=workspace`` requires workspace membership.
    - ``scope=environment`` requires environment ownership.
    """
    rows = await ConfigService.list_params_for_user(
        db,
        current_user,
        scope=scope,
        scope_id=scope_id,
    )
    return [ConfigParameterRead.model_validate(r) for r in rows]


@router.patch("/{key:path}", response_model=ConfigParameterRead)
async def update_config_param(
    key: str,
    payload: ConfigParameterUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ConfigParameterRead:
    """Upsert a config parameter.

    Authorization rules (enforced in ConfigService):
    - ``scope=global``      → Role.ADMIN required
    - ``scope=workspace``   → ADMIN/OWNER workspace role required
    - ``scope=environment`` → environment ownership required
    """
    row = await ConfigService.set_param_for_user(
        db,
        current_user,
        key=key,
        value=payload.value_json,
        scope=payload.scope,
        scope_id=payload.scope_id,
        description=payload.description,
        keep_description="description" not in payload.model_fields_set,
    )
    return ConfigParameterRead.model_validate(row)


@router.delete("/{key:path}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_config_param(
    key: str,
    scope: str = Query(description="Scope: global | workspace | environment"),
    scope_id: int | None = Query(
        default=None, description="Scope ID (null for global)"
    ),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    """Delete a config parameter. Needs the same rights as changing it."""
    await ConfigService.delete_param_for_user(
        db, current_user, key=key, scope=scope, scope_id=scope_id
    )
