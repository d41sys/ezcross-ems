"""SHAP (SHapley Additive exPlanations) explainer service for XAI.

Phase 1 — Production-ready SHAP with performance optimizations:
  - Redis caching by state hash (TTL 24h)
  - Background Celery computation
  - DeepExplainer for neural networks (SAC/PPO policy networks)
  - KernelExplainer as model-agnostic fallback
  - Temporal aggregation (hourly → daily summaries)
  - Automatic feature importance extraction

SHAP provides model-agnostic explanations by computing Shapley values
for each feature's contribution to the prediction.

Performance Notes:
  - DeepExplainer: ~10x faster than KernelExplainer for PyTorch models
  - KernelExplainer: ~5-15s per explanation (model-agnostic but slow)
  - Cached results: <50ms for repeat queries (24h TTL)
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass
from typing import Any

import numpy as np
import shap

from app.services.cache_service import CacheService
from app.services.optimization.schemas import ProblemInputs, Solution

# Check for PyTorch availability (needed for DeepExplainer)
try:
    import torch

    _TORCH_AVAILABLE = True
except ImportError:
    _TORCH_AVAILABLE = False

# Check for stable-baselines3 availability (needed for SAC model type hints)
try:
    from stable_baselines3 import SAC as _SAC_TYPE

    _SB3_AVAILABLE = True
except ImportError:
    _SB3_AVAILABLE = False
    _SAC_TYPE = None  # type: ignore[assignment,misc]

logger = logging.getLogger(__name__)


@dataclass
class HourlyShapExplanation:
    """Transient dataclass for hourly SHAP explanation (not persisted)."""

    algorithm: str
    hour: int
    feature_names: list[str]
    feature_values: list[float]
    shap_values: list[float]
    base_value: float


class ShapExplainerService:
    """Service for computing and caching SHAP explanations."""

    def __init__(self, cache_service: CacheService):
        self.cache = cache_service
        self._explainers: dict[str, Any] = {}

    def _compute_state_hash(self, inputs: ProblemInputs, hour: int) -> str:
        """Compute deterministic hash of problem state for caching.

        Hash includes:
        - PV forecast, demand forecast, tariffs
        - Battery parameters
        - Hour index

        This allows cache hits for identical scenarios.
        """
        state_dict = {
            "pv": inputs.pv_forecast_p50[hour]
            if hour < len(inputs.pv_forecast_p50)
            else 0.0,
            "demand": inputs.demand_forecast[hour]
            if hour < len(inputs.demand_forecast)
            else 0.0,
            "import_price": inputs.tariffs.import_prices[hour]
            if hour < len(inputs.tariffs.import_prices)
            else 0.15,
            "export_price": inputs.tariffs.export_prices[hour]
            if hour < len(inputs.tariffs.export_prices)
            else 0.05,
            "battery_capacity": inputs.assets[0].capacity_kwh
            if inputs.assets
            else None,
            "hour": hour,
        }

        state_str = json.dumps(state_dict, sort_keys=True)
        return hashlib.sha256(state_str.encode()).hexdigest()[:16]

    def _extract_observation(
        self, inputs: ProblemInputs, soc_kwh: float, hour: int
    ) -> np.ndarray:
        """Extract observation vector matching the RL environment.

        Must match BatteryDispatchEnv observation structure:
        [hour_norm, pv_norm, demand_norm, soc_norm, price_norm]
        """
        pv_kw = (
            inputs.pv_forecast_p50[hour] if hour < len(inputs.pv_forecast_p50) else 0.0
        )
        demand_kw = (
            inputs.demand_forecast[hour] if hour < len(inputs.demand_forecast) else 0.0
        )
        import_price = (
            inputs.tariffs.import_prices[hour]
            if hour < len(inputs.tariffs.import_prices)
            else 0.15
        )

        # Battery SoC normalization
        battery = inputs.assets[0] if inputs.assets else None
        soc_norm = 0.5
        if battery and battery.capacity_kwh:
            soc_norm = soc_kwh / battery.capacity_kwh

        # Normalize observation (same as BatteryDispatchEnv)
        obs_mean = np.array([12.0, 2.0, 3.0, 0.5, 0.15], dtype=np.float32)
        obs_std = np.array([6.93, 3.0, 2.0, 0.2, 0.1], dtype=np.float32)

        obs_raw = np.array(
            [hour, pv_kw, demand_kw, soc_norm, import_price], dtype=np.float32
        )
        obs_norm = (obs_raw - obs_mean) / (obs_std + 1e-8)

        return np.clip(obs_norm, -3.0, 3.0)

    async def explain_hour(
        self,
        model: Any,
        inputs: ProblemInputs,
        solution: Solution,
        hour: int,
        use_cache: bool = True,
    ) -> HourlyShapExplanation:
        """Compute SHAP explanation for a single hour.

        Args:
            model: Trained RL model (SAC, PPO, or similar with .predict())
            inputs: Problem specification
            solution: Algorithm solution (for SoC state)
            hour: Hour index to explain
            use_cache: Whether to use Redis cache

        Returns:
            HourlyShapExplanation with feature importance values
        """
        # Check cache first
        if use_cache:
            state_hash = self._compute_state_hash(inputs, hour)

            cached = await self.cache.get_shap_explanation(state_hash)
            if cached is not None:
                # Parse cached SHAP values
                return HourlyShapExplanation(
                    algorithm="sac",
                    hour=hour,
                    feature_names=["hour", "pv_kw", "demand_kw", "soc", "price"],
                    feature_values=cached.get("feature_values", []),
                    shap_values=cached.get("shap_values", []),
                    base_value=cached.get("base_value", 0.0),
                )

        # Extract observation for this hour
        soc_kwh = (
            solution.dispatch[hour].battery_soc
            if hour < len(solution.dispatch)
            else 0.0
        )
        obs = self._extract_observation(inputs, soc_kwh, hour)

        # Feature names
        feature_names = ["hour", "pv_kw", "demand_kw", "soc", "price"]

        # Try DeepExplainer first (faster for PyTorch models),
        # fallback to KernelExplainer
        shap_values: np.ndarray
        base_value: float

        if _TORCH_AVAILABLE and hasattr(model, "policy"):
            try:
                # Use DeepExplainer for PyTorch neural networks (~10x faster)
                background = torch.FloatTensor(
                    np.random.randn(50, 5).astype(np.float32) * 0.5
                )

                # Wrap the model's policy for SHAP
                policy = model.policy

                def model_predict_pytorch(x: torch.Tensor) -> torch.Tensor:
                    """PyTorch wrapper for policy network prediction."""
                    with torch.no_grad():
                        # Get features from policy's features extractor
                        features = policy.features_extractor(x)
                        q_values = policy.q_net(features)
                        return q_values  # type: ignore[no-any-return]

                explainer = shap.DeepExplainer(model_predict_pytorch, background)
                shap_values = explainer.shap_values(
                    torch.FloatTensor(obs.reshape(1, -1))
                )
                base_value = (
                    float(explainer.expected_value[0])
                    if hasattr(explainer.expected_value, "__len__")
                    else float(explainer.expected_value)
                )

                # DeepExplainer may return list of arrays (one per output)
                if isinstance(shap_values, list):
                    shap_values_arr: np.ndarray = shap_values[0]
                else:
                    shap_values_arr = shap_values
                shap_values_arr = shap_values_arr.reshape(-1)

            except (ValueError, RuntimeError) as e:
                # Fallback to KernelExplainer if DeepExplainer fails
                logger.debug(
                    f"DeepExplainer failed ({e}), falling back to KernelExplainer"
                )

                kernel_background = np.random.randn(10, 5).astype(np.float32) * 0.5

                def model_predict_kernel(x: np.ndarray) -> np.ndarray:
                    """Wrapper for KernelExplainer fallback."""
                    actions, _ = model.predict(x, deterministic=True)
                    return np.asarray(actions)

                explainer = shap.KernelExplainer(
                    model_predict_kernel, kernel_background
                )
                shap_values_arr = explainer.shap_values(obs.reshape(1, -1))
                base_value = explainer.expected_value
                if isinstance(base_value, np.ndarray):
                    base_value = float(base_value[0])
        else:
            # KernelExplainer for non-PyTorch models
            kernel_background = np.random.randn(10, 5).astype(np.float32) * 0.5

            def model_predict(x: np.ndarray) -> np.ndarray:
                """Wrapper for SAC model prediction."""
                actions, _ = model.predict(x, deterministic=True)
                return np.asarray(actions)

            explainer = shap.KernelExplainer(model_predict, kernel_background)
            shap_values_arr = explainer.shap_values(obs.reshape(1, -1))
            base_value = explainer.expected_value
            if isinstance(base_value, np.ndarray):
                base_value = float(base_value[0])

        # Create explanation object
        explanation = HourlyShapExplanation(
            algorithm="sac",
            hour=hour,
            feature_names=feature_names,
            feature_values=obs.tolist(),
            shap_values=shap_values_arr.tolist(),
            base_value=float(base_value),
        )

        # Cache result
        if use_cache:
            cache_data = {
                "feature_values": explanation.feature_values,
                "shap_values": explanation.shap_values,
                "base_value": explanation.base_value,
            }
            state_hash = self._compute_state_hash(inputs, hour)
            # 24h default TTL
            await self.cache.set_shap_explanation(state_hash, cache_data)

        return explanation

    async def explain_solution(
        self,
        model: Any,
        inputs: ProblemInputs,
        solution: Solution,
        hours: list[int] | None = None,
    ) -> list[HourlyShapExplanation]:
        """Compute SHAP explanations for multiple hours.

        Args:
            model: Trained RL model (SAC, PPO, or similar with .predict())
            inputs: Problem specification
            solution: Algorithm solution
            hours: List of hours to explain (default: all hours)

        Returns:
            List of HourlyShapExplanation objects
        """
        if hours is None:
            hours = list(
                range(min(24, inputs.horizon_hours))
            )  # Default: first 24 hours

        explanations = []
        for h in hours:
            exp = await self.explain_hour(model, inputs, solution, h, use_cache=True)
            explanations.append(exp)

        return explanations

    def aggregate_temporal(
        self,
        explanations: list[HourlyShapExplanation],
        period: str = "daily",
    ) -> dict[str, float]:
        """Aggregate SHAP values over time (hourly → daily).

        Args:
            explanations: List of hourly SHAP explanations
            period: Aggregation period ("daily", "hourly")

        Returns:
            Dictionary of feature name → average absolute SHAP value
        """
        if not explanations:
            return {}

        # Extract feature_importance dicts from explanations
        # (feature_names + shap_values → dict[feature_name, |shap_value|])
        all_features: set[str] = set()
        feature_importance_maps: list[dict[str, float]] = []
        for exp in explanations:
            abs_values = [abs(v) for v in exp.shap_values]
            fi = dict(zip(exp.feature_names, abs_values, strict=False))
            feature_importance_maps.append(fi)
            all_features.update(fi.keys())

        # Compute mean absolute SHAP values
        aggregated: dict[str, float] = {}
        for feature in all_features:
            values = [fi.get(feature, 0.0) for fi in feature_importance_maps]
            aggregated[feature] = float(np.mean(values))

        return aggregated

    def get_top_features(
        self,
        explanations: list[HourlyShapExplanation],
        top_k: int = 3,
    ) -> list[tuple[str, float]]:
        """Get top-k most important features across all explanations.

        Args:
            explanations: List of hourly SHAP explanations
            top_k: Number of top features to return

        Returns:
            List of (feature_name, importance_score) tuples
        """
        aggregated = self.aggregate_temporal(explanations)

        # Sort by absolute importance
        sorted_features = sorted(
            aggregated.items(),
            key=lambda x: abs(x[1]),
            reverse=True,
        )

        return sorted_features[:top_k]
