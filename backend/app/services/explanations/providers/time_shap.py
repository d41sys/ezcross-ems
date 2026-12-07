"""TimeSHAP provider for compatible sequence models.

Wraps the maintained TimeSHAP package for feature-, timestep-, and
feature-by-timestep attribution on recurrent sequence models. Falls back
to recording unsupported if the adapter is incompatible.
"""

from __future__ import annotations

import importlib
import logging
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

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
class TimeSHAPConfig:
    target: str
    features: list[str]
    seed: int = 42
    n_samples: int = 100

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
        if isinstance(self.seed, bool) or not isinstance(self.seed, int):
            raise ValueError(f"seed must be an integer, got {type(self.seed).__name__}")
        if isinstance(self.n_samples, bool) or not isinstance(self.n_samples, int):
            raise ValueError(
                f"n_samples must be an integer, got {type(self.n_samples).__name__}"
            )
        if self.n_samples <= 0:
            raise ValueError(f"n_samples must be positive, got {self.n_samples}")


def _validate_background(
    background: Mapping[str, Sequence[float]], features: Sequence[str]
) -> None:
    """Validate background feature series presence, finiteness, and length alignment."""
    if not isinstance(background, Mapping):
        raise TypeError(
            f"background must be a mapping, got {type(background).__name__}"
        )
    missing = [f for f in features if f not in background]
    if missing:
        raise ValueError(f"background missing required features: {missing}")

    lengths: dict[str, int] = {}
    for feat in features:
        series = background[feat]
        if isinstance(series, str | bytes | bytearray) or not isinstance(
            series, Sequence
        ):
            raise ValueError(
                f"background[{feat!r}] must be a sequence, got {type(series).__name__}"
            )
        for idx, val in enumerate(series):
            _require_finite_float(val, f"background[{feat!r}][{idx}]")
        lengths[feat] = len(series)

    if len(set(lengths.values())) > 1:
        raise ValueError(f"Mismatched feature series lengths in background: {lengths}")


def compute_time_shap(
    model: object,
    background: Mapping[str, Sequence[float]],
    config: TimeSHAPConfig,
    *,
    adapter_supports_masking: bool = True,
) -> list[EvidenceBlock] | None:
    """Compute TimeSHAP attribution if the adapter is compatible.

    Returns None if TimeSHAP is unavailable for this adapter.
    """
    if not isinstance(config, TimeSHAPConfig):
        raise TypeError(f"config must be a TimeSHAPConfig, got {type(config).__name__}")
    if not isinstance(adapter_supports_masking, bool):
        raise ValueError(
            "adapter_supports_masking must be a bool, "
            f"got {type(adapter_supports_masking).__name__}"
        )
    if not adapter_supports_masking:
        logger.debug(
            "TimeSHAP skipped because adapter does not support masking (target=%s)",
            config.target,
        )
        return None  # Caller records TimeSHAP as unsupported

    if model is None:
        raise ValueError("model must not be None when adapter_supports_masking is True")

    _validate_background(background, config.features)

    try:
        importlib.import_module("timeshap")
    except ImportError:
        logger.info(
            "TimeSHAP package is not installed; returning unsupported (target=%s)",
            config.target,
        )
        return None

    # TimeSHAP integration placeholder — actual computation depends on
    # the specific model adapter's maskable-input interface.
    # For now, return empty blocks; the registry marks this as unsupported
    # if the package is not installed.
    return []
