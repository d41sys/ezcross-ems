"""Pydantic schemas for EU-law retrieval (ragkit)."""

from __future__ import annotations

import math
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


def _reject_bool(value: Any) -> Any:
    if isinstance(value, bool):
        raise ValueError("Boolean value is not allowed for numeric fields")
    return value


def _require_non_blank(value: str) -> str:
    if not value.strip():
        raise ValueError("Value must not be empty or whitespace-only")
    return value


def _validate_finite_payload(value: Any) -> Any:
    """Iteratively reject NaN/±Inf floats anywhere inside arbitrary payloads."""
    if value is None:
        return value
    stack: list[Any] = [value]
    seen: set[int] = set()
    while stack:
        current = stack.pop()
        if isinstance(current, float):
            if not math.isfinite(current):
                raise ValueError(
                    "Payload must not contain NaN or infinite float values"
                )
        elif isinstance(current, dict):
            obj_id = id(current)
            if obj_id in seen:
                continue
            seen.add(obj_id)
            stack.extend(current.keys())
            stack.extend(current.values())
        elif isinstance(current, (list, tuple, set, frozenset)):
            obj_id = id(current)
            if obj_id in seen:
                continue
            seen.add(obj_id)
            stack.extend(current)
    return value


class RegulationSearchRequest(BaseModel):
    """Query for ``POST /regulation/search``."""

    model_config = ConfigDict(allow_inf_nan=False)

    query: str = Field(..., min_length=1, max_length=2000)
    max_tokens: int | None = Field(
        None,
        ge=1000,
        le=32000,
        description="Token budget for the returned articles (ragkit default if omitted)",
    )

    @field_validator("query")
    @classmethod
    def _non_blank_query(cls, value: str) -> str:
        return _require_non_blank(value)

    @field_validator("max_tokens", mode="before")
    @classmethod
    def _no_bool_max_tokens(cls, value: Any) -> Any:
        return _reject_bool(value)


class RegulationSearchResponse(BaseModel):
    """Result of ``POST /regulation/search``: ragkit's ``SearchResult`` plus the coverage verdict."""

    model_config = ConfigDict(allow_inf_nan=False)

    query: str = Field(min_length=1)
    retriever: str = Field(min_length=1)
    articles: list[dict[str, Any]]
    estimated_tokens: int = Field(ge=0)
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

    @field_validator("query", "retriever")
    @classmethod
    def _non_blank_strings(cls, value: str) -> str:
        return _require_non_blank(value)

    @field_validator(
        "estimated_tokens",
        "answerable_score",
        "answerable_threshold",
        mode="before",
    )
    @classmethod
    def _no_bool_numbers(cls, value: Any) -> Any:
        return _reject_bool(value)

    @field_validator("articles")
    @classmethod
    def _finite_articles(cls, value: list[dict[str, Any]]) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = _validate_finite_payload(value)
        return result
