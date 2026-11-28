"""EU-law retrieval for the agent: a thin wrapper around ``ragkit.search``.

ragkit only retrieves articles; the caller writes and cites the answer. It is an
optional dependency, imported lazily so startup and other endpoints do not need it.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.concurrency import run_in_threadpool

from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.regulation import RegulationSearchRequest, RegulationSearchResponse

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
        import ragkit  # type: ignore[import-untyped]
    except ImportError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="EU-law search is not available: ragkit is not installed",
        ) from exc

    kwargs: dict[str, Any] = {"answerable": True}
    if data.max_tokens is not None:
        kwargs["budget_tokens"] = data.max_tokens
    try:
        # ragkit is synchronous and CPU-bound; keep it off the event loop.
        result = await run_in_threadpool(ragkit.search, data.query, **kwargs)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    payload: dict[str, Any] = result.to_dict()
    score, threshold = (
        payload.get("answerable_score"),
        payload.get("answerable_threshold"),
    )
    payload["answerable"] = (
        None if score is None or threshold is None else score >= threshold
    )
    return RegulationSearchResponse(**payload)
