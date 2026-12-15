"""ETSI GS CIM 009 NGSI-LD v1.8 interoperability & IoE Context Broker endpoints."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.ngsi_ld import (
    NgsiLdExportResponse,
    NgsiLdImportRequest,
    NgsiLdImportResponse,
    NgsiLdPushRequest,
    NgsiLdPushResponse,
    NgsiLdTemporalQueryRequest,
    NgsiLdTemporalQueryResponse,
    NgsiLdValidateRequest,
    NgsiLdValidationResponse,
)
from app.services import ngsi_ld_service

router = APIRouter(prefix="/ngsi-ld", tags=["ngsi-ld"])


@router.get(
    "/environments/{environment_id}/export",
    response_model=NgsiLdExportResponse,
)
async def export_environment_ngsi_ld(
    environment_id: Annotated[int, Path(ge=1)],
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Export an owned environment (buildings + assets) as an ETSI NGSI-LD v1.8 JSON-LD bundle."""
    return await ngsi_ld_service.export_environment(
        db, user=current_user, environment_id=environment_id
    )


@router.post(
    "/validate",
    response_model=NgsiLdValidationResponse,
)
async def validate_ngsi_ld_bundle_endpoint(
    payload: NgsiLdValidateRequest,
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Validate an ETSI GS CIM 009 NGSI-LD v1.8 JSON-LD bundle without persisting changes."""
    _ = current_user
    return ngsi_ld_service.validate_bundle(payload.bundle)


@router.post(
    "/import",
    response_model=NgsiLdImportResponse,
    status_code=status.HTTP_201_CREATED,
)
async def import_ngsi_ld_environment(
    payload: NgsiLdImportRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Validate and import an NGSI-LD JSON-LD bundle as a new persisted Environment."""
    return await ngsi_ld_service.import_environment(
        db,
        user=current_user,
        bundle=payload.bundle,
        workspace_id=payload.workspace_id,
        name_override=payload.name_override,
    )


@router.post(
    "/environments/{environment_id}/push",
    response_model=NgsiLdPushResponse,
)
async def push_environment_to_broker(
    environment_id: Annotated[int, Path(ge=1)],
    payload: NgsiLdPushRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Export an owned environment to NGSI-LD and upsert all entities to a Context Broker."""
    return await ngsi_ld_service.sync_environment_to_broker(
        db,
        user=current_user,
        environment_id=environment_id,
        broker_url=payload.broker_url,
        tenant=payload.tenant,
    )


@router.post(
    "/temporal/query",
    response_model=NgsiLdTemporalQueryResponse,
)
async def query_ngsi_ld_temporal(
    payload: NgsiLdTemporalQueryRequest,
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Query historical temporal telemetry from an NGSI-LD Context Broker."""
    return await ngsi_ld_service.query_broker_temporal(
        current_user,
        broker_url=payload.broker_url,
        entity_id=payload.entity_id,
        attribute=payload.attribute,
        start_date=payload.start_date,
        end_date=payload.end_date,
        tenant=payload.tenant,
    )
