"""Native optimization evidence provider.

Sums objective components, checks against stored objective, emits
active/slack constraints and duals when solver metadata is valid.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from app.services.explanations.contracts import EvidenceBlock

logger = logging.getLogger(__name__)


def _require_finite_float(value: object, field_name: str) -> float:
    """Validate and coerce a real finite float, rejecting bool/NaN/Inf."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(
            f"{field_name} must be a finite number, got {type(value).__name__}"
        )
    parsed = float(value)
    if not math.isfinite(parsed):
        raise ValueError(f"{field_name} must be finite, got {value!r}")
    return parsed


@dataclass(frozen=True)
class OptimizationEvidenceConfig:
    target: str
    objective_value: float
    tolerance: float = 0.01

    def __post_init__(self) -> None:
        if not isinstance(self.target, str) or not self.target.strip():
            raise ValueError("target must be a non-empty string")
        _require_finite_float(self.objective_value, "objective_value")
        tol = _require_finite_float(self.tolerance, "tolerance")
        if tol < 0.0:
            raise ValueError(f"tolerance must be non-negative, got {tol}")


def compute_optimization_evidence(
    solver_result: Mapping[str, Any],
    config: OptimizationEvidenceConfig,
) -> list[EvidenceBlock]:
    """Compute native optimization evidence blocks."""
    if not isinstance(solver_result, Mapping):
        raise TypeError(
            f"solver_result must be a mapping, got {type(solver_result).__name__}"
        )
    if not isinstance(config, OptimizationEvidenceConfig):
        raise TypeError(
            f"config must be an OptimizationEvidenceConfig, got {type(config).__name__}"
        )

    blocks: list[EvidenceBlock] = []

    # Objective decomposition. `recomputed_total` is the per-term sum, so the UI can
    # show whether the breakdown reconciles with the solver objective.
    raw_components = solver_result.get("objective_components", {})
    if raw_components is None:
        raw_components = {}
    if not isinstance(raw_components, Mapping):
        raise ValueError(
            "objective_components must be a mapping, "
            f"got {type(raw_components).__name__}"
        )

    components: dict[str, float] = {}
    for key, val in raw_components.items():
        if not isinstance(key, str) or not key.strip():
            raise ValueError("objective_components keys must be non-empty strings")
        components[key] = _require_finite_float(val, f"objective_components.{key}")

    raw_total = solver_result.get("objective_value", 0.0)
    total = (
        0.0
        if raw_total is None
        else _require_finite_float(raw_total, "objective_value")
    )

    inline_payload: dict[str, Any] = {
        "components": components,
        "total": total,
    }
    if components:
        raw_sum = math.fsum(components.values())
        if not math.isfinite(raw_sum):
            raise ValueError("objective_components sum overflowed to non-finite value")
        recomputed_total = round(raw_sum, 6)
        inline_payload["recomputed_total"] = recomputed_total
        drift = abs(recomputed_total - total)
        if drift > config.tolerance:
            logger.warning(
                "Objective decomposition drift exceeds tolerance: "
                "target=%s recomputed=%.6f reported=%.6f drift=%.6f tol=%.6f",
                config.target,
                recomputed_total,
                total,
                drift,
                config.tolerance,
            )

    blocks.append(
        EvidenceBlock(
            block_id="objective_decomposition",
            kind="objective_decomposition",
            method="optimization_native",
            method_version="1.0",
            target=config.target,
            units="EUR",
            scope="global",
            inline_payload=inline_payload,
        )
    )

    # Constraint activity
    raw_constraints = solver_result.get("constraints", [])
    if raw_constraints is None:
        raw_constraints = []
    if isinstance(raw_constraints, str | bytes | bytearray) or not isinstance(
        raw_constraints, Sequence
    ):
        raise ValueError(
            f"constraints must be a sequence, got {type(raw_constraints).__name__}"
        )

    parsed_constraints: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_constraints):
        if not isinstance(item, Mapping):
            raise ValueError(
                f"constraints[{idx}] must be a mapping, got {type(item).__name__}"
            )
        raw_name = item.get("name", "")
        raw_status = item.get("status", "unknown")
        raw_slack = item.get("slack", 0.0)
        slack = (
            0.0
            if raw_slack is None
            else _require_finite_float(raw_slack, f"constraints[{idx}].slack")
        )
        parsed_constraints.append(
            {
                "name": "" if raw_name is None else str(raw_name),
                "status": "unknown" if raw_status is None else str(raw_status),
                "slack": slack,
            }
        )

    blocks.append(
        EvidenceBlock(
            block_id="constraint_activity",
            kind="constraint_activity",
            method="optimization_native",
            method_version="1.0",
            target=config.target,
            units="kWh",
            scope="global",
            inline_payload={"constraints": parsed_constraints},
        )
    )

    return blocks
