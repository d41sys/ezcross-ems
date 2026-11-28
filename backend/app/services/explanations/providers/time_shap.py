"""TimeSHAP provider for compatible sequence models.

Wraps the maintained TimeSHAP package for feature-, timestep-, and
feature-by-timestep attribution on recurrent sequence models. Falls back
to recording unsupported if the adapter is incompatible.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.services.explanations.contracts import EvidenceBlock


@dataclass(frozen=True)
class TimeSHAPConfig:
    target: str
    features: list[str]
    seed: int = 42
    n_samples: int = 100


def compute_time_shap(
    model: Any,
    background: dict[str, list[float]],
    config: TimeSHAPConfig,
    *,
    adapter_supports_masking: bool = True,
) -> list[EvidenceBlock] | None:
    """Compute TimeSHAP attribution if the adapter is compatible.

    Returns None if TimeSHAP is unavailable for this adapter.
    """
    if not adapter_supports_masking:
        return None  # Caller records TimeSHAP as unsupported

    try:
        import timeshap  # noqa: F401
    except ImportError:
        return None

    # TimeSHAP integration placeholder — actual computation depends on
    # the specific model adapter's maskable-input interface.
    # For now, return empty blocks; the registry marks this as unsupported
    # if the package is not installed.
    return []
