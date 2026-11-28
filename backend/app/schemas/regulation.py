"""Pydantic schemas for EU-law retrieval (ragkit)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class RegulationSearchRequest(BaseModel):
    """Query for ``POST /regulation/search``."""

    query: str = Field(..., min_length=1, max_length=2000)
    max_tokens: int | None = Field(
        None,
        ge=1000,
        le=32000,
        description="Token budget for the returned articles (ragkit default if omitted)",
    )


class RegulationSearchResponse(BaseModel):
    """Result of ``POST /regulation/search``: ragkit's ``SearchResult`` plus the coverage verdict."""

    query: str
    retriever: str
    articles: list[dict[str, Any]]
    estimated_tokens: int
    answerable_score: float | None = Field(
        None, description="Reader score (SQuAD2 span minus null) on the top chunks"
    )
    answerable_threshold: float | None = Field(
        None,
        description="Measured threshold of the retriever that ran; null if none was measured",
    )
    answerable: bool | None = Field(
        None,
        description="score >= threshold: whether the corpus likely answers the query; "
        "null when there is no threshold (e.g. the bm25 fallback)",
    )
