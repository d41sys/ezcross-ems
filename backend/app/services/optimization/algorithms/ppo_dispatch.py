"""PPO (Proximal Policy Optimization) Deep RL for energy dispatch.

Phase 2: Production-ready PPO with stability features:
- Same observation normalization as SAC
- Same action clipping and safety layer
- Clipped objective (prevent destructive policy updates)
- Better for discrete actions (on/off controls)
- MLflow tracking for training metrics
- Same Gymnasium environment as SAC (EnergyDispatchEnv)

PPO advantages over SAC:
- More stable training (clipped surrogate objective)
- Better for discrete/hybrid action spaces
- Simpler hyperparameter tuning
- Lower memory footprint (single policy network)
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any

from app.services.optimization.algorithms.sac_dispatch import (
    EnergyDispatchEnv,
)
from app.services.optimization.kpi import compute_kpis
from app.services.optimization.registry import OptimizationAlgorithm, registry
from app.services.optimization.schemas import (
    HourlyDispatch,
    ProblemInputs,
    Solution,
)

try:
    from stable_baselines3 import PPO as SB3_PPO
    from stable_baselines3.common.callbacks import BaseCallback
    from stable_baselines3.common.vec_env import DummyVecEnv, VecNormalize

    _SB3_AVAILABLE = True
except ImportError:
    _SB3_AVAILABLE = False
    BaseCallback = object  # type: ignore[assignment,misc]  # keeps module importable without SB3

logger = logging.getLogger(__name__)

_BATTERY_TYPES = {"BATTERY"}
_MODEL_DIR = Path("models/ppo")
_MODEL_DIR.mkdir(parents=True, exist_ok=True)


class MLflowPPOCallback(BaseCallback):  # type: ignore[misc]  # BaseCallback is Any when the optional "rl" extra is absent
    """Callback to log PPO training metrics to MLflow."""

    def __init__(self, verbose: int = 0):
        super().__init__(verbose)
        self.episode_rewards: list[float] = []
        self.episode_lengths: list[int] = []

    def _on_step(self) -> bool:
        return True

    def _on_rollout_end(self) -> None:
        """Log metrics after each rollout."""
        try:
            import mlflow

            # Only log if there's an active MLflow run
            if mlflow.active_run() is None:
                return

            # Log training metrics from SB3 ep_info_buffer
            ep_buffer = getattr(self.model, "ep_info_buffer", None)
            if ep_buffer is not None and len(ep_buffer) > 0:
                ep_info = ep_buffer[-1]
                ep_reward = float(ep_info.get("r", 0.0))
                ep_length = float(ep_info.get("l", 0))
                mlflow.log_metric("train/ep_reward", ep_reward, step=self.num_timesteps)
                mlflow.log_metric("train/ep_length", ep_length, step=self.num_timesteps)

            # Log PPO-specific metrics
            if hasattr(self.model, "logger") and self.model.logger is not None:
                logger_dict = self.model.logger.name_to_value
                ppo_metrics = {
                    f"train/{k}": float(v)
                    for k, v in logger_dict.items()
                    if k
                    in {"policy_loss", "value_loss", "entropy_loss", "clip_fraction"}
                }
                for key, value in ppo_metrics.items():
                    mlflow.log_metric(key, value, step=self.num_timesteps)

        except Exception as e:
            logger.warning(f"Failed to log metrics to MLflow: {e}")


def train_ppo(
    inputs: ProblemInputs,
    total_timesteps: int = 100_000,
    save_path: Path | None = None,
) -> SB3_PPO:
    """Train PPO policy for given problem inputs.

    Parameters
    ----------
    inputs : ProblemInputs
        Problem specification
    total_timesteps : int
        Number of training timesteps (default: 100K for building-scale)
    save_path : Path | None
        Path to save trained model. If None, uses default.

    Returns
    -------
    SB3_PPO
        Trained PPO model
    """
    if not _SB3_AVAILABLE:
        raise RuntimeError("stable-baselines3 is required for PPO training")

    if save_path is None:
        save_path = _MODEL_DIR / "latest.zip"

    # Create training environment
    def make_env() -> EnergyDispatchEnv:
        """Create a PPO training environment from the optimization inputs."""
        return EnergyDispatchEnv(inputs)

    vec_env: DummyVecEnv = DummyVecEnv([make_env])
    env = VecNormalize(vec_env, norm_obs=True, norm_reward=True, clip_obs=10.0)

    # PPO hyperparameters (stable defaults for energy optimization)
    # Key differences from SAC:
    # - clip_range: 0.2 (clipped surrogate objective for stability)
    # - n_steps: 2048 (larger batches for stable gradient estimates)
    # - n_epochs: 10 (multiple passes per batch)
    model = SB3_PPO(
        "MlpPolicy",
        env,
        verbose=1,
        learning_rate=3e-4,
        n_steps=2048,
        batch_size=64,
        n_epochs=10,
        gamma=0.99,
        gae_lambda=0.95,
        clip_range=0.2,
        ent_coef=0.01,
        vf_coef=0.5,
        max_grad_norm=0.5,
        policy_kwargs=dict(
            net_arch=dict(pi=[256, 128], vf=[256, 128]),
        ),
        tensorboard_log=str(_MODEL_DIR / "tensorboard"),
    )

    # Add MLflow callback
    callback = MLflowPPOCallback()

    logger.info(f"Training PPO for {total_timesteps} timesteps...")
    model.learn(total_timesteps=total_timesteps, callback=callback)

    # Save model and normalization stats
    save_path.parent.mkdir(parents=True, exist_ok=True)
    model.save(str(save_path))
    env.save(str(save_path).replace(".zip", "_vecnormalize.pkl"))

    logger.info(f"Trained PPO model saved to {save_path}")

    return model


def solve_ppo(
    inputs: ProblemInputs,
    initial_soc: float | None = None,
    model_path: Path | None = None,
) -> Solution:
    """Solve dispatch problem using trained PPO policy.

    Parameters
    ----------
    inputs : ProblemInputs
        Problem specification
    initial_soc : float | None
        Initial battery SoC (kWh). If None, uses battery midpoint.
    model_path : Path | None
        Path to trained model. If None, uses latest model or trains new one.

    Returns
    -------
    Solution
        Dispatch solution with hourly actions
    """
    if not _SB3_AVAILABLE:
        logger.warning("stable-baselines3 not available, falling back to rule-based")
        from app.services.optimization.algorithms.rule_based import solve_rule_based

        sol = solve_rule_based(inputs)
        return Solution(
            algorithm="ppo",
            status="fallback",
            dispatch=sol.dispatch,
            kpis=sol.kpis,
            solve_time_s=sol.solve_time_s,
            metadata={"fallback_reason": "stable-baselines3 not available"},
        )

    t0 = time.perf_counter()

    # Load or train model
    if model_path is None:
        model_path = _MODEL_DIR / "latest.zip"

    if not model_path.exists():
        logger.info("No trained model found, training new PPO policy")
        model = train_ppo(inputs, total_timesteps=50_000, save_path=model_path)
    else:
        logger.info(f"Loading PPO model from {model_path}")
        model = SB3_PPO.load(str(model_path))

    # Create environment for rollout
    env = EnergyDispatchEnv(inputs, initial_soc=initial_soc)

    # Rollout policy
    hourly_dispatch: list[HourlyDispatch] = []
    obs, _ = env.reset()

    for h in range(inputs.horizon_hours):
        # Predict action (deterministic inference)
        action, _ = model.predict(obs, deterministic=True)
        obs, reward, terminated, truncated, info = env.step(action)

        # Extract dispatch values
        pv_kw = inputs.pv_forecast_p50[h] if h < len(inputs.pv_forecast_p50) else 0.0
        inputs.demand_forecast[h] if h < len(inputs.demand_forecast) else 0.0

        hourly_dispatch.append(
            HourlyDispatch(
                hour=h,
                pv_kw=pv_kw,
                battery_charge_kw=max(0.0, info["battery_power_kw"]),
                battery_discharge_kw=max(0.0, -info["battery_power_kw"]),
                grid_import_kw=info["grid_import_kw"],
                grid_export_kw=info["grid_export_kw"],
                battery_soc=info["soc_kwh"],
            )
        )

        if terminated or truncated:
            break

    solve_time_s = time.perf_counter() - t0

    # Compute KPIs
    kpis = compute_kpis(hourly_dispatch, inputs.tariffs, inputs.pv_forecast_p50)

    return Solution(
        algorithm="ppo",
        status="optimal",
        dispatch=hourly_dispatch,
        kpis=kpis,
        solve_time_s=solve_time_s,
        metadata={
            "model_path": str(model_path),
            "horizon_hours": inputs.horizon_hours,
            "initial_soc": initial_soc,
        },
    )


class PPOAlgorithm(OptimizationAlgorithm):
    """Proximal Policy Optimization Deep RL dispatcher."""

    @property
    def name(self) -> str:
        """Unique identifier for the PPO algorithm in the registry."""
        return "ppo"

    def solve(self, inputs: ProblemInputs) -> Solution:
        """Run PPO inference to produce a dispatch schedule."""
        return solve_ppo(inputs)

    def metadata(self) -> dict[str, Any]:
        """Return algorithm capabilities, requirements, and stability features."""
        return {
            "description": (
                "Proximal Policy Optimization (PPO) Deep RL algorithm "
                "with clipped objective. Better for discrete actions."
            ),
            "supports_battery": True,
            "scope": "building",
            "speed": "fast",
            "optimality": "near-optimal",
            "solve_complexity": "O(n) — linear in horizon (inference only)",
            "typical_solve_time_ms": 10,
            "requires_training": True,
            "algorithm_type": "deep_rl",
            "stability_features": [
                "clipped_objective",
                "observation_normalization",
                "action_clipping",
                "reward_shaping",
            ],
        }


# Module-level instance used by auto_discover() and registration
_ALGORITHM: OptimizationAlgorithm = PPOAlgorithm()

# Register on the module-level singleton (idempotent: only runs on first import)
if _SB3_AVAILABLE:
    registry.register(_ALGORITHM)
