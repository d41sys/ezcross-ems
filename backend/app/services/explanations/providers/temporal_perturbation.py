"""Model-agnostic temporal perturbation provider for forecasting.

Accepts a frozen inference adapter, target, baseline sequence, selected
horizon, mask strategy, and deterministic seed. Returns timestep, feature,
and feature-by-timestep deltas. Must not read DB or mutate input arrays.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final

import numpy as np
from numpy.typing import ArrayLike

from app.services.explanations.contracts import EvidenceBlock

logger = logging.getLogger(__name__)

VALID_MASK_STRATEGIES: Final[frozenset[str]] = frozenset({"zero", "mean", "median"})

type PredictionOutput = ArrayLike
type InferenceFn = Callable[[dict[str, list[float]]], PredictionOutput]


def _require_finite_float(value: object, field_name: str) -> float:
    """Validate and coerce a real finite float, rejecting bool/NaN/Inf."""
    if isinstance(value, bool) or not isinstance(value, int | float | np.number):
        raise ValueError(
            f"{field_name} must be a finite number, got {type(value).__name__}"
        )
    parsed = float(value)
    if not math.isfinite(parsed):
        raise ValueError(f"{field_name} must be finite, got {value!r}")
    return parsed


def _finite_prediction_mean(prediction: object, label: str) -> float:
    """Extract a finite scalar mean from an inference_fn output."""
    if isinstance(prediction, bool):
        raise ValueError(f"{label} prediction must be numeric, got bool")
    arr = np.asarray(prediction, dtype=np.float64)
    if arr.size == 0:
        raise ValueError(f"{label} prediction must not be empty")
    if not bool(np.all(np.isfinite(arr))):
        raise ValueError(f"{label} prediction contains non-finite values")
    mean_val = float(np.mean(arr))
    if not math.isfinite(mean_val):
        raise ValueError(f"{label} prediction mean is non-finite")
    return mean_val


def _validate_baseline(
    baseline: Mapping[str, Sequence[float]], features: Sequence[str]
) -> tuple[dict[str, list[float]], int]:
    """Validate and deep-copy baseline feature series, checking length alignment."""
    if not isinstance(baseline, Mapping):
        raise TypeError(f"baseline must be a mapping, got {type(baseline).__name__}")

    missing = [f for f in features if f not in baseline]
    if missing:
        raise ValueError(f"baseline missing required features: {missing}")

    clean_baseline: dict[str, list[float]] = {}
    for key, series in baseline.items():
        if not isinstance(key, str):
            raise ValueError(
                f"baseline feature names must be strings, got {type(key).__name__}"
            )
        if isinstance(series, str | bytes | bytearray) or not isinstance(
            series, Sequence
        ):
            raise ValueError(
                f"baseline[{key!r}] must be a sequence, got {type(series).__name__}"
            )
        clean_baseline[key] = [
            _require_finite_float(val, f"baseline[{key!r}][{idx}]")
            for idx, val in enumerate(series)
        ]

    feature_lengths = {f: len(clean_baseline[f]) for f in features}
    unique_lengths = set(feature_lengths.values())
    if len(unique_lengths) > 1:
        raise ValueError(
            f"Mismatched feature series lengths in baseline: {feature_lengths}"
        )

    n_timesteps = next(iter(unique_lengths))
    return clean_baseline, n_timesteps


@dataclass(frozen=True)
class TemporalPerturbationConfig:
    target: str
    features: list[str]
    mask_strategy: str = "zero"
    seed: int = 42
    sample_count: int = 100

    def __post_init__(self) -> None:
        if not isinstance(self.target, str) or not self.target.strip():
            raise ValueError("target must be a non-empty string")
        if isinstance(self.features, str | bytes | bytearray) or not isinstance(
            self.features, Sequence
        ):
            raise ValueError("features must be a non-empty sequence of strings")
        if len(self.features) == 0:
            raise ValueError("features must not be empty")
        seen: set[str] = set()
        for feat in self.features:
            if not isinstance(feat, str) or not feat.strip():
                raise ValueError("each feature name must be a non-empty string")
            if feat in seen:
                raise ValueError(f"duplicate feature name: {feat!r}")
            seen.add(feat)
        if self.mask_strategy not in VALID_MASK_STRATEGIES:
            raise ValueError(
                f"Unsupported mask_strategy {self.mask_strategy!r}; "
                f"expected one of {sorted(VALID_MASK_STRATEGIES)}"
            )
        if isinstance(self.seed, bool) or not isinstance(self.seed, int):
            raise ValueError(f"seed must be an integer, got {type(self.seed).__name__}")
        if self.seed < 0:
            raise ValueError(f"seed must be non-negative, got {self.seed}")
        if isinstance(self.sample_count, bool) or not isinstance(
            self.sample_count, int
        ):
            raise ValueError(
                "sample_count must be an integer, "
                f"got {type(self.sample_count).__name__}"
            )
        if self.sample_count <= 0:
            raise ValueError(f"sample_count must be positive, got {self.sample_count}")


def compute_temporal_perturbation(
    inference_fn: InferenceFn,
    baseline: Mapping[str, Sequence[float]],
    config: TemporalPerturbationConfig,
) -> list[EvidenceBlock]:
    """Compute temporal perturbation evidence blocks.

    Args:
        inference_fn: Callable that takes a feature dict and returns predictions.
        baseline: Baseline feature values keyed by feature name.
        config: Perturbation configuration.
    """
    if not callable(inference_fn):
        raise TypeError("inference_fn must be callable")
    if not isinstance(config, TemporalPerturbationConfig):
        raise TypeError(
            f"config must be a TemporalPerturbationConfig, got {type(config).__name__}"
        )

    features = list(config.features)
    clean_baseline, n_timesteps = _validate_baseline(baseline, features)

    if n_timesteps == 0:
        logger.debug(
            "Empty baseline time series for target=%s; returning zero attributions",
            config.target,
        )
        return [
            EvidenceBlock(
                block_id="driver_ranking",
                kind="driver_ranking",
                method="temporal_perturbation",
                method_version="1.0",
                target=config.target,
                units="delta",
                scope="global",
                inline_payload={
                    "features": [{"feature": f, "importance": 0.0} for f in features],
                },
                provenance={
                    "mask_strategy": config.mask_strategy,
                    "sample_count": config.sample_count,
                    "seed": config.seed,
                },
            ),
            EvidenceBlock(
                block_id="feature_time_attribution",
                kind="feature_time_attribution",
                method="temporal_perturbation",
                method_version="1.0",
                target=config.target,
                units="delta",
                scope="global",
                inline_payload={
                    "features": list(features),
                    "timesteps": [],
                },
            ),
        ]

    # Precompute mask replacement value per feature without mutating inputs.
    mask_values: dict[str, float] = {}
    for feat in features:
        if config.mask_strategy == "zero":
            mask_values[feat] = 0.0
        elif config.mask_strategy == "mean":
            mask_values[feat] = float(np.mean(clean_baseline[feat]))
        else:  # median
            mask_values[feat] = float(np.median(clean_baseline[feat]))

    baseline_snapshot = {k: list(v) for k, v in clean_baseline.items()}
    baseline_mean = _finite_prediction_mean(inference_fn(baseline_snapshot), "baseline")

    rng = np.random.RandomState(config.seed)
    n_features = len(features)
    ts_sums = np.zeros((n_timesteps, n_features), dtype=np.float64)
    ts_counts = np.zeros((n_timesteps, n_features), dtype=np.float64)
    feature_totals: dict[str, float] = {f: 0.0 for f in features}

    for _ in range(config.sample_count):
        feat_idx = int(rng.randint(0, n_features))
        feature = features[feat_idx]
        timestep = int(rng.randint(0, n_timesteps))

        perturbed = {k: list(v) for k, v in clean_baseline.items()}
        perturbed[feature][timestep] = mask_values[feature]

        perturbed_mean = _finite_prediction_mean(inference_fn(perturbed), "perturbed")
        delta = abs(baseline_mean - perturbed_mean)

        ts_sums[timestep, feat_idx] += delta
        ts_counts[timestep, feat_idx] += 1.0
        feature_totals[feature] += delta

    # Driver ranking block (deterministic tie-breaking by feature name)
    sorted_features = sorted(feature_totals.items(), key=lambda x: (-x[1], x[0]))
    blocks: list[EvidenceBlock] = [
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
                "seed": config.seed,
            },
        )
    ]

    # Time series attribution block: mean delta per (timestep, feature)
    safe_counts = np.where(ts_counts > 0.0, ts_counts, 1.0)
    ts_attr = ts_sums / safe_counts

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
                "features": list(features),
                "timesteps": ts_attr.tolist(),
            },
        )
    )

    return blocks
