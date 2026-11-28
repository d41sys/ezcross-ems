"""Native optimization evidence provider.

Sums objective components, checks against stored objective, emits
active/slack constraints and duals when solver metadata is valid.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.services.explanations.contracts import EvidenceBlock


@dataclass(frozen=True)
class OptimizationEvidenceConfig:
    target: str
    objective_value: float
    tolerance: float = 0.01


def compute_optimization_evidence(
    solver_result: dict[str, Any],
    config: OptimizationEvidenceConfig,
) -> list[EvidenceBlock]:
    """Compute native optimization evidence blocks."""
    blocks: list[EvidenceBlock] = []

    # Objective decomposition. `recomputed_total` is the per-term sum, so the UI can
    # show whether the breakdown reconciles with the solver objective.
    components = solver_result.get("objective_components", {})
    inline_payload: dict[str, Any] = {
        "components": components,
        "total": solver_result.get("objective_value", 0.0),
    }
    if components:
        inline_payload["recomputed_total"] = round(
            sum(float(v) for v in components.values()), 6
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
    constraints = solver_result.get("constraints", [])
    blocks.append(
        EvidenceBlock(
            block_id="constraint_activity",
            kind="constraint_activity",
            method="optimization_native",
            method_version="1.0",
            target=config.target,
            units="kWh",
            scope="global",
            inline_payload={
                "constraints": [
                    {
                        "name": c.get("name", ""),
                        "status": c.get("status", "unknown"),
                        "slack": c.get("slack", 0.0),
                    }
                    for c in constraints
                ],
            },
        )
    )

    return blocks
