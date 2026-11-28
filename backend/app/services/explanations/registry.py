"""Workload/model capability routing for explanation providers."""

from __future__ import annotations

from app.services.explanations.contracts import ProviderCapability

EXPLANATION_CAPABILITIES: dict[str, ProviderCapability] = {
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


def select_provider(
    workload: str, adapter_capabilities: set[str] | None = None
) -> str | None:
    """Select the best provider for the workload and adapter capabilities."""
    adapters = adapter_capabilities or set()

    if workload == "forecasting":
        if "maskable_inputs" in adapters:
            return "time_shap"
        return "temporal_perturbation"
    elif workload == "optimisation":
        return "optimization_native"
    elif workload == "learned_control":
        return "learned_control"
    return None
