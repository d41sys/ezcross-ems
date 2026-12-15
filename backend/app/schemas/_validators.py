"""Shared Pydantic v2 boundary and finiteness validators for request schemas."""

from __future__ import annotations

import math
from typing import Annotated, Any

from pydantic import AfterValidator, ConfigDict, Field

STRICT_REQUEST_CONFIG = ConfigDict(allow_inf_nan=False)


def _reject_blank_str(value: str) -> str:
    if not value.strip():
        raise ValueError("must not be empty or whitespace-only")
    return value


def _reject_non_finite_json_value(value: Any) -> Any:
    """Iteratively reject NaN/Inf floats anywhere inside a JSON value."""
    stack: list[Any] = [value]
    while stack:
        current = stack.pop()
        if isinstance(current, float):
            if not math.isfinite(current):
                raise ValueError(
                    "JSON values must be finite numbers (NaN/Inf are not allowed)"
                )
        elif isinstance(current, dict):
            stack.extend(current.values())
        elif isinstance(current, (list, tuple)):
            stack.extend(current)
    return value


def _reject_non_finite_json_mapping(value: dict[str, Any]) -> dict[str, Any]:
    """Iteratively reject NaN/Inf floats anywhere inside a JSON object."""
    _reject_non_finite_json_value(value)
    return value


NonBlankStr = Annotated[str, AfterValidator(_reject_blank_str)]
FiniteFloat = Annotated[float, Field(allow_inf_nan=False)]
NonNegativeFiniteFloat = Annotated[float, Field(ge=0.0, allow_inf_nan=False)]
FiniteJsonDict = Annotated[
    dict[str, Any], AfterValidator(_reject_non_finite_json_mapping)
]
FiniteJsonValue = Annotated[Any, AfterValidator(_reject_non_finite_json_value)]
