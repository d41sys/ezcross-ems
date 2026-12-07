"""EU-law retrieval HTTP endpoint wrapping ``regulation_service``."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.regulation import RegulationSearchRequest, RegulationSearchResponse
from app.services import regulation_service
from app.services.regulation_service import RegulationServiceError

router = APIRouter(prefix="/regulation", tags=["regulation"])


@router.post("/search", response_model=RegulationSearchResponse)
async def search_regulation(
    data: RegulationSearchRequest,
    _user: User = Depends(get_current_user),
) -> RegulationSearchResponse:
    """Retrieve the EU-law articles that best match the query, with a coverage check.

    ``answerable`` is ragkit's reader signal against its measured threshold for the retriever that
    ran: ``False`` means the bundled corpus likely does not answer the query.
    """
    try:
        return await regulation_service.search_regulation(data)
    except RegulationServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
