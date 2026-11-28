"""Plan hashing and validation service.

Canonical JSON hashing ensures the exact plan payload is approved.
A card edit creates a new plan version; it never updates an approved plan.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from app.schemas.agent import PlanPayload


def hash_plan(payload: PlanPayload) -> str:
    """Return a SHA-256 hex digest of the canonical JSON serialization.

    The canonical form uses sorted keys and no extra whitespace so that
    semantically identical payloads produce identical hashes.
    """
    canonical = json.dumps(
        payload.model_dump(mode="json", exclude_none=False),
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def validate_plan_inputs(
    cards: list[dict[str, Any]],
    required_fields: list[str] | None = None,
) -> list[str]:
    """Return a list of missing/invalid field names.

    Checks:
    - Every required field has a confirmed card with a non-None value.
    - No card has status 'invalid' or 'unavailable'.
    """
    required = required_fields or [
        "service",
        "algorithm_ids",
        "kpi_ids",
    ]
    missing: list[str] = []

    by_field = {card["field"]: card for card in cards}
    for field in required:
        card = by_field.get(field)
        if card is None:
            missing.append(field)
            continue
        if card.get("status") in ("invalid", "unavailable"):
            missing.append(field)
            continue
        if card.get("value") is None:
            missing.append(field)
            continue
        # Special case: algorithm_ids and kpi_ids must be non-empty lists
        if field in ("algorithm_ids", "kpi_ids"):
            value = card["value"]
            if not isinstance(value, list) or len(value) == 0:
                missing.append(field)

    return missing
