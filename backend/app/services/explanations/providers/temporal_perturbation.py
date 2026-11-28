"""Model-agnostic temporal perturbation provider for forecasting.

Accepts a frozen inference adapter, target, baseline sequence, selected
horizon, mask strategy, and deterministic seed. Returns timestep, feature,
and feature-by-timestep deltas. Must not read DB or mutate input arrays.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from app.services.explanations.contracts import EvidenceBlock


@dataclass(frozen=True)
class TemporalPerturbationConfig:
    target: str
    features: list[str]
    mask_strategy: str = "zero"
    seed: int = 42
    sample_count: int = 100


def compute_temporal_perturbation(
    inference_fn: Any,
    baseline: dict[str, list[float]],
    config: TemporalPerturbationConfig,
) -> list[EvidenceBlock]:
    """Compute temporal perturbation evidence blocks.

    Args:
        inference_fn: Callable that takes a feature dict and returns predictions.
        baseline: Baseline feature values keyed by feature name.
        config: Perturbation configuration.
    """
    rng = np.random.RandomState(config.seed)
    blocks: list[EvidenceBlock] = []

    # Feature importance by timestep
    timestep_importance: dict[int, dict[str, float]] = {}
    feature_totals: dict[str, float] = {f: 0.0 for f in config.features}

    for _ in range(config.sample_count):
        feature = rng.choice(config.features)
        timestep = rng.randint(0, len(baseline.get(config.features[0], [0])))
        # Perturb one feature at one timestep
        perturbed = {k: list(v) for k, v in baseline.items()}
        perturbed[feature][timestep] = 0.0  # zero-out mask

        baseline_pred = inference_fn(baseline)
        perturbed_pred = inference_fn(perturbed)

        delta = abs(float(np.mean(baseline_pred)) - float(np.mean(perturbed_pred)))

        if timestep not in timestep_importance:
            timestep_importance[timestep] = {}
        timestep_importance[timestep][feature] = (
            timestep_importance[timestep].get(feature, 0.0) + delta
        )
        feature_totals[feature] += delta

    # Driver ranking block
    sorted_features = sorted(feature_totals.items(), key=lambda x: -x[1])
    blocks.append(
        EvidenceBlock(
            block_id="driver_ranking",
            kind="driver_ranking",
            method="temporal_perturbation",
            method_version="1.0",
            target=config.target,
            units="delta",
            scope="global",
            inline_payload={
                "features": [
                    {"feature": f, "importance": round(v / config.sample_count, 6)}
                    for f, v in sorted_features
                ],
            },
            provenance={
                "mask_strategy": config.mask_strategy,
                "sample_count": config.sample_count,
            },
        )
    )

    # Time series attribution block
    max_timesteps = max((len(v) for v in baseline.values()), default=0)
    ts_attr = np.zeros((max_timesteps, len(config.features)))
    counts = np.zeros((max_timesteps, len(config.features)))
    for t, feats in timestep_importance.items():
        for fi, f in enumerate(config.features):
            ts_attr[t, fi] = feats.get(f, 0.0)
            counts[t, fi] = 1.0
    counts[counts == 0] = 1.0
    ts_attr = ts_attr / counts

    blocks.append(
        EvidenceBlock(
            block_id="feature_time_attribution",
            kind="feature_time_attribution",
            method="temporal_perturbation",
            method_version="1.0",
            target=config.target,
            units="delta",
            scope="global",
            inline_payload={
                "features": config.features,
                "timesteps": ts_attr.tolist(),
            },
        )
    )

    return blocks
