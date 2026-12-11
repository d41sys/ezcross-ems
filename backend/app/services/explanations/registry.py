"""Workload/model capability routing for explanation providers."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from types import MappingProxyType
from typing import Any

from app.services.explanations.contracts import ProviderCapability

_BUILTIN_CAPABILITIES: dict[str, ProviderCapability] = {
    "temporal_perturbation": ProviderCapability(
        workload="forecasting",
        required_evidence=frozenset(
            {"time_series", "residuals", "uncertainty", "baseline_contrast"}
        ),
        optional_evidence=frozenset({"feature_time_attribution"}),
        required_diagnostics=frozenset(
            {"faithfulness", "stability", "coverage", "baseline_sensitivity"}
        ),
    ),
    "time_shap": ProviderCapability(
        workload="forecasting_sequence",
        required_evidence=frozenset(
            {"feature_time_attribution", "driver_ranking", "residuals", "uncertainty"}
        ),
        optional_evidence=frozenset(),
        required_diagnostics=frozenset({"faithfulness", "stability", "coverage"}),
        adapter_check="maskable_inputs",
    ),
    "optimization_native": ProviderCapability(
        workload="optimisation",
        required_evidence=frozenset(
            {"objective_decomposition", "constraint_activity", "baseline_contrast"}
        ),
        optional_evidence=frozenset({"dual_values"}),
        required_diagnostics=frozenset(
            {"objective_reconstruction", "constraint_coverage", "feasibility"}
        ),
    ),
    "learned_control": ProviderCapability(
        workload="learned_control",
        required_evidence=frozenset(
            {"reward_decomposition", "state_action_trajectory", "policy_perturbation"}
        ),
        optional_evidence=frozenset(),
        required_diagnostics=frozenset({"policy_faithfulness", "rollout_validity"}),
    ),
}


_COMPATIBLE_ADAPTER_WORKLOADS: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {
        "forecasting": ("forecasting_sequence",),
    }
)


def _validate_provider_key(provider_id: Any) -> str:
    if not isinstance(provider_id, str):
        raise TypeError(f"provider_id must be a str, got {type(provider_id).__name__}.")
    if not provider_id.strip() or provider_id != provider_id.strip():
        raise ValueError(
            f"provider_id must be a non-empty string without surrounding whitespace: "
            f"{provider_id!r}."
        )
    return provider_id


def _normalize_adapter_capabilities(
    adapter_capabilities: Iterable[str] | None,
) -> frozenset[str]:
    if adapter_capabilities is None:
        return frozenset()
    if isinstance(
        adapter_capabilities, (str, bytes, bytearray, Mapping)
    ) or not isinstance(adapter_capabilities, Iterable):
        raise TypeError(
            "adapter_capabilities must be an iterable of capability names "
            f"(not str/bytes/mapping), got {type(adapter_capabilities).__name__}."
        )
    normalized: set[str] = set()
    for cap in adapter_capabilities:
        if not isinstance(cap, str):
            raise TypeError(
                f"adapter capability must be a str, got {type(cap).__name__}."
            )
        stripped = cap.strip()
        if not stripped:
            raise ValueError("adapter capability name must be non-empty.")
        normalized.add(stripped)
    return frozenset(normalized)


class ProviderRegistry:
    """Registry mapping explanation provider names to their capability contracts."""

    def __init__(self, initial: Mapping[str, ProviderCapability] | None = None) -> None:
        self._providers: dict[str, ProviderCapability] = {}
        if initial is not None:
            if not isinstance(initial, Mapping):
                raise TypeError(
                    f"initial capabilities must be a mapping, got {type(initial).__name__}."
                )
            for key, capability in initial.items():
                self.register(key, capability)

    @classmethod
    def default(cls) -> ProviderRegistry:
        """Create a fresh registry pre-populated with built-in providers."""
        return cls(_BUILTIN_CAPABILITIES)

    def register(self, provider_id: str, capability: ProviderCapability) -> None:
        """Register a provider capability; rejects empty, whitespace, or duplicate keys."""
        key = _validate_provider_key(provider_id)
        if not isinstance(capability, ProviderCapability):
            raise TypeError(
                f"capability must be a ProviderCapability, got {type(capability).__name__}."
            )
        if key in self._providers:
            raise ValueError(f"Provider '{key}' is already registered.")
        self._providers[key] = capability

    def get(self, provider_id: Any) -> ProviderCapability | None:
        """Look up a provider capability safely; returns None for invalid/unknown keys."""
        if not isinstance(provider_id, str) or not provider_id.strip():
            return None
        return self._providers.get(provider_id)

    def list_providers(self) -> list[str]:
        """Return a fresh list of registered provider IDs."""
        return list(self._providers.keys())

    def capabilities(self) -> dict[str, ProviderCapability]:
        """Return a fresh copy of registered provider capabilities."""
        return dict(self._providers)

    def select_provider(
        self,
        workload: Any,
        adapter_capabilities: Iterable[str] | None = None,
    ) -> str | None:
        """Select the best registered provider for the workload and adapter capabilities."""
        adapters = _normalize_adapter_capabilities(adapter_capabilities)

        if not isinstance(workload, str) or not workload.strip():
            return None

        # Prefer a provider whose workload and adapter_check match the request,
        # checking exact workload matches before compatible specialized sub-workloads
        # (e.g., "forecasting_sequence" providers such as TimeSHAP for "forecasting").
        candidate_workloads = (
            workload,
            *_COMPATIBLE_ADAPTER_WORKLOADS.get(workload, ()),
        )
        for candidate_workload in candidate_workloads:
            for name, capability in self._providers.items():
                if (
                    capability.workload == candidate_workload
                    and capability.adapter_check is not None
                    and capability.adapter_check in adapters
                ):
                    return name

        # Fall back to a provider for the exact workload requiring no special adapter check.
        for name, capability in self._providers.items():
            if capability.workload == workload and capability.adapter_check is None:
                return name

        return None


_DEFAULT_REGISTRY = ProviderRegistry.default()

EXPLANATION_CAPABILITIES: Mapping[str, ProviderCapability] = MappingProxyType(
    _DEFAULT_REGISTRY._providers
)


def get_provider_capability(provider_id: str) -> ProviderCapability | None:
    """Safely look up a built-in provider's capability contract."""
    return _DEFAULT_REGISTRY.get(provider_id)


def list_providers() -> list[str]:
    """Return a fresh list of built-in provider names."""
    return _DEFAULT_REGISTRY.list_providers()


def get_capabilities() -> dict[str, ProviderCapability]:
    """Return a fresh copy of the built-in provider capability map."""
    return _DEFAULT_REGISTRY.capabilities()


def select_provider(
    workload: str, adapter_capabilities: Iterable[str] | None = None
) -> str | None:
    """Select the best provider for the workload and adapter capabilities."""
    return _DEFAULT_REGISTRY.select_provider(workload, adapter_capabilities)
