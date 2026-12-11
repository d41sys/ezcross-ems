"""Learned control explanation provider.

Emits state/action/reward trajectories, reward decomposition,
and constrained policy perturbation when the stored model adapter supports it.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from app.services.explanations.contracts import EvidenceBlock

logger = logging.getLogger(__name__)


def _validate_finite_float(value: object, field_name: str) -> float:
    """Validate and convert a real finite float, rejecting bool/NaN/Inf."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(
            f"{field_name} must be a finite number, got {type(value).__name__}"
        )
    parsed = float(value)
    if not math.isfinite(parsed):
        raise ValueError(f"{field_name} must be finite, got {value!r}")
    return parsed


def _clone_and_validate_nested(value: object, field_name: str) -> object:
    """Deep-copy trajectory elements and reject non-finite floats."""
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    if isinstance(value, int | float):
        parsed = float(value)
        if not math.isfinite(parsed):
            raise ValueError(f"{field_name} contains non-finite value {value!r}")
        return value
    if isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray):
        return [
            _clone_and_validate_nested(item, f"{field_name}[{idx}]")
            for idx, item in enumerate(value)
        ]
    if isinstance(value, Mapping):
        cleaned: dict[str, object] = {}
        for k, v in value.items():
            if not isinstance(k, str):
                raise ValueError(
                    f"{field_name} keys must be strings, got {type(k).__name__}"
                )
            cleaned[k] = _clone_and_validate_nested(v, f"{field_name}.{k}")
        return cleaned
    raise ValueError(
        f"{field_name} contains unsupported element type {type(value).__name__}"
    )


def _extract_sequence(trajectory: Mapping[str, Any], key: str) -> list[object]:
    """Extract an optional sequence from trajectory, rejecting non-sequences."""
    raw = trajectory.get(key, [])
    if raw is None:
        return []
    if isinstance(raw, str | bytes | bytearray) or not isinstance(raw, Sequence):
        raise ValueError(f"{key} must be a sequence, got {type(raw).__name__}")
    return list(raw)


def _validate_length_alignment(
    states: Sequence[object],
    actions: Sequence[object],
    rewards: Sequence[object],
) -> None:
    """Ensure non-empty trajectory series have compatible lengths.

    Accepts equal lengths for (states, actions, rewards) as well as the standard
    RL terminal-state convention where len(states) == len(actions) + 1.
    """
    n_states = len(states)
    n_actions = len(actions)
    n_rewards = len(rewards)

    if n_actions > 0 and n_rewards > 0 and n_actions != n_rewards:
        raise ValueError(
            f"Trajectory length mismatch: actions ({n_actions}) != rewards ({n_rewards})"
        )

    step_count = n_actions or n_rewards
    if n_states > 0 and step_count > 0 and n_states not in (step_count, step_count + 1):
        raise ValueError(
            f"Trajectory length mismatch: states ({n_states}) incompatible with "
            f"actions/rewards ({step_count})"
        )


def _validate_reward_components(
    raw_components: object,
) -> dict[str, float | list[float]]:
    """Validate and copy reward decomposition components."""
    if raw_components is None:
        return {}
    if not isinstance(raw_components, Mapping):
        raise ValueError(
            f"reward_components must be a mapping, got {type(raw_components).__name__}"
        )

    cleaned: dict[str, float | list[float]] = {}
    for key, val in raw_components.items():
        if not isinstance(key, str) or not key.strip():
            raise ValueError("reward_components keys must be non-empty strings")
        if isinstance(val, Sequence) and not isinstance(val, str | bytes | bytearray):
            cleaned[key] = [
                _validate_finite_float(item, f"reward_components.{key}[{idx}]")
                for idx, item in enumerate(val)
            ]
        else:
            cleaned[key] = _validate_finite_float(val, f"reward_components.{key}")
    return cleaned


@dataclass(frozen=True)
class LearnedControlConfig:
    target: str
    has_model_adapter: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.target, str) or not self.target.strip():
            raise ValueError("target must be a non-empty string")
        if not isinstance(self.has_model_adapter, bool):
            raise ValueError(
                "has_model_adapter must be a bool, "
                f"got {type(self.has_model_adapter).__name__}"
            )


def compute_learned_control_evidence(
    trajectory: Mapping[str, Any],
    config: LearnedControlConfig,
) -> list[EvidenceBlock]:
    """Compute learned control evidence blocks."""
    if not isinstance(trajectory, Mapping):
        raise TypeError(
            f"trajectory must be a mapping, got {type(trajectory).__name__}"
        )
    if not isinstance(config, LearnedControlConfig):
        raise TypeError(
            f"config must be a LearnedControlConfig, got {type(config).__name__}"
        )

    raw_states = _extract_sequence(trajectory, "states")
    raw_actions = _extract_sequence(trajectory, "actions")
    raw_rewards = _extract_sequence(trajectory, "rewards")

    _validate_length_alignment(raw_states, raw_actions, raw_rewards)

    states = [
        _clone_and_validate_nested(item, f"states[{idx}]")
        for idx, item in enumerate(raw_states)
    ]
    actions = [
        _clone_and_validate_nested(item, f"actions[{idx}]")
        for idx, item in enumerate(raw_actions)
    ]
    rewards = [
        _validate_finite_float(item, f"rewards[{idx}]")
        for idx, item in enumerate(raw_rewards)
    ]
    reward_components = _validate_reward_components(
        trajectory.get("reward_components", {})
    )

    if not states and not actions and not rewards:
        logger.debug(
            "Empty learned control trajectory for target=%s",
            config.target,
        )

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
                "states": states,
                "actions": actions,
                "rewards": rewards,
            },
        )
    )

    # Reward decomposition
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
