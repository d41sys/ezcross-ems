"""EU-law retrieval service wrapping the optional ``ragkit`` package."""

from __future__ import annotations

import importlib
from collections.abc import Callable
from typing import Any, Protocol, cast

from fastapi.concurrency import run_in_threadpool

from app.schemas.regulation import RegulationSearchRequest, RegulationSearchResponse


class RegulationServiceError(Exception):
    """Base domain error raised by EU-law regulation retrieval."""

    status_code: int = 500

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class RegulationUnavailableError(RegulationServiceError):
    """Raised when the optional ``ragkit`` retriever dependency is unavailable."""

    status_code = 503


class RegulationQueryError(RegulationServiceError):
    """Raised when ``ragkit`` rejects a search query or configuration."""

    status_code = 422


class _SearchResult(Protocol):
    def to_dict(self) -> dict[str, Any]: ...


def _load_ragkit_search() -> Callable[..., _SearchResult]:
    try:
        ragkit_module = importlib.import_module("ragkit")
    except ImportError as exc:
        raise RegulationUnavailableError(
            "EU-law search is not available: ragkit is not installed"
        ) from exc

    search_fn = getattr(ragkit_module, "search", None)
    if not callable(search_fn):
        raise RegulationUnavailableError(
            "EU-law search is not available: ragkit.search is unavailable"
        )
    return cast(Callable[..., _SearchResult], search_fn)


def compute_answerable(
    score: float | None,
    threshold: float | None,
) -> bool | None:
    """Return whether the reader score meets the retriever's coverage threshold."""
    if score is None or threshold is None:
        return None
    return score >= threshold


async def search_regulation(
    data: RegulationSearchRequest,
) -> RegulationSearchResponse:
    """Retrieve matching EU-law articles via ``ragkit.search`` off the event loop."""
    search_fn = _load_ragkit_search()
    kwargs: dict[str, Any] = {"answerable": True}
    if data.max_tokens is not None:
        kwargs["budget_tokens"] = data.max_tokens

    try:
        result = await run_in_threadpool(search_fn, data.query, **kwargs)
    except ValueError as exc:
        raise RegulationQueryError(str(exc)) from exc

    payload: dict[str, Any] = dict(result.to_dict())
    score = payload.get("answerable_score")
    threshold = payload.get("answerable_threshold")
    payload["answerable"] = compute_answerable(
        float(score) if score is not None else None,
        float(threshold) if threshold is not None else None,
    )
    return RegulationSearchResponse(**payload)
