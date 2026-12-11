"""Plan hashing and validation service.

Canonical JSON hashing ensures the exact plan payload is approved.
A card edit creates a new plan version; it never updates an approved plan.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping, Sequence
from typing import Any, Final

from app.schemas.agent import PlanPayload

DEFAULT_REQUIRED_FIELDS: Final[tuple[str, ...]] = (
    "service",
    "algorithm_ids",
    "kpi_ids",
)
_VALID_SERVICES: Final[frozenset[str]] = frozenset({"forecasting", "optimisation"})
_NON_EMPTY_STRING_LIST_FIELDS: Final[frozenset[str]] = frozenset(
    {"algorithm_ids", "kpi_ids"}
)


def _assert_finite_values(value: Any, path: str = "payload") -> None:
    if isinstance(value, bool):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"Non-finite numeric value at {path}")
        return
    if isinstance(value, Mapping):
        for key, item in value.items():
            _assert_finite_values(item, f"{path}.{key}")
        return
    if isinstance(value, (list, tuple)):
        for idx, item in enumerate(value):
            _assert_finite_values(item, f"{path}[{idx}]")


def _is_valid_value_for_field(field: str, value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, float) and not math.isfinite(value):
        return False
    if field == "service":
        return isinstance(value, str) and value in _VALID_SERVICES
    if field in _NON_EMPTY_STRING_LIST_FIELDS:
        return (
            isinstance(value, list)
            and len(value) > 0
            and all(isinstance(item, str) and bool(item.strip()) for item in value)
        )
    if isinstance(value, str):
        return bool(value.strip())
    return True


def hash_plan(payload: PlanPayload) -> str:
    """Return a SHA-256 hex digest of the canonical JSON serialization.

    The canonical form uses sorted keys and no extra whitespace so that
    semantically identical payloads produce identical hashes. Rejects
    non-finite numeric values anywhere in the payload.
    """
    if not isinstance(payload, PlanPayload):
        raise TypeError("payload must be a PlanPayload instance")
    _assert_finite_values(payload.model_dump(mode="python", exclude_none=False))
    canonical = json.dumps(
        payload.model_dump(mode="json", exclude_none=False),
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def validate_plan_inputs(
    cards: Sequence[Mapping[str, Any]],
    required_fields: Sequence[str] | None = None,
) -> list[str]:
    """Return a list of missing/invalid field names.

    Checks:
    - Every required field has a confirmed card with a valid non-None value.
    - No card with status other than 'confirmed' satisfies a required field.
    """
    required: Sequence[str] = (
        DEFAULT_REQUIRED_FIELDS if required_fields is None else required_fields
    )
    by_field: dict[str, Mapping[str, Any]] = {}
    for card in cards:
        if not isinstance(card, Mapping):
            continue
        raw_field = card.get("field")
        if isinstance(raw_field, str) and raw_field.strip():
            by_field[raw_field.strip()] = card

    missing: list[str] = []
    seen: set[str] = set()
    for field in required:
        if not isinstance(field, str) or not field.strip():
            continue
        normalized = field.strip()
        if normalized in seen:
            continue
        seen.add(normalized)

        matched_card = by_field.get(normalized)
        if matched_card is None:
            missing.append(normalized)
            continue
        if matched_card.get("status") != "confirmed":
            missing.append(normalized)
            continue
        if not _is_valid_value_for_field(normalized, matched_card.get("value")):
            missing.append(normalized)

    return missing
