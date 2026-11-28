"""Learned control explanation provider.

Emits state/action/reward trajectories, reward decomposition,
and constrained policy perturbation when the stored model adapter supports it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.services.explanations.contracts import EvidenceBlock


@dataclass(frozen=True)
class LearnedControlConfig:
    target: str
    has_model_adapter: bool = False


def compute_learned_control_evidence(
    trajectory: dict[str, Any],
    config: LearnedControlConfig,
) -> list[EvidenceBlock]:
    """Compute learned control evidence blocks."""
    blocks: list[EvidenceBlock] = []

    # State/action/reward trajectory
    blocks.append(
        EvidenceBlock(
            block_id="trajectory",
            kind="time_series",
            method="learned_control_native",
            method_version="1.0",
            target=config.target,
            units="mixed",
            scope="trajectory",
            inline_payload={
                "states": trajectory.get("states", []),
                "actions": trajectory.get("actions", []),
                "rewards": trajectory.get("rewards", []),
            },
        )
    )

    # Reward decomposition
    reward_components = trajectory.get("reward_components", {})
    blocks.append(
        EvidenceBlock(
            block_id="reward_decomposition",
            kind="reward_decomposition",
            method="learned_control_native",
            method_version="1.0",
            target=config.target,
            units="reward",
            scope="trajectory",
            inline_payload={"components": reward_components},
        )
    )

    return blocks
