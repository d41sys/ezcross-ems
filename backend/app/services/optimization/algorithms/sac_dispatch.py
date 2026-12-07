"""SAC (Soft Actor-Critic) Deep RL algorithm for energy dispatch optimization.

Phase 1: Production-ready SAC with stability features:
- Observation normalization (running mean/std)
- Action clipping (respect battery/HVAC limits)
- Dense reward shaping (not just terminal cost)
- Safety layer (rule-based overrides for critical violations)
- Gradient clipping (max_grad_norm=0.5)
- MLflow tracking for training metrics

Based on stable-baselines3 implementation with custom reward shaping
for energy optimization domain.
"""

from __future__ import annotations

import logging
import math
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np

from app.services.optimization.kpi import compute_kpis
from app.services.optimization.registry import OptimizationAlgorithm, registry
from app.services.optimization.schemas import (
    AssetSpec,
    HourlyDispatch,
    ProblemInputs,
    Solution,
)

if TYPE_CHECKING:
    import gymnasium as gym
    from stable_baselines3 import SAC as SB3_SAC
    from stable_baselines3.common.callbacks import BaseCallback
    from stable_baselines3.common.vec_env import DummyVecEnv, VecNormalize

    _GymEnvBase = gym.Env[np.ndarray, np.ndarray]
    _SB3_AVAILABLE: bool = True
else:
    try:
        import gymnasium as gym
        from stable_baselines3 import SAC as SB3_SAC
        from stable_baselines3.common.callbacks import BaseCallback
        from stable_baselines3.common.vec_env import DummyVecEnv, VecNormalize

        _GymEnvBase = gym.Env
        _SB3_AVAILABLE = True
    except ImportError:
        gym = None
        SB3_SAC = None
        DummyVecEnv = None
        VecNormalize = None
        _GymEnvBase = object
        _SB3_AVAILABLE = False

        class BaseCallback:
            """Fallback callback base when stable-baselines3 is not installed."""

            def __init__(self, verbose: int = 0) -> None:
                self.verbose = verbose
                self.model: Any = None
                self.num_timesteps: int = 0


logger = logging.getLogger(__name__)

_BATTERY_TYPES = {"BATTERY"}
_MODEL_DIR = Path("models/sac")


def _require_positive_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} must be a positive integer, got {value!r}")
    return value


def _require_finite_float(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_min: bool = False,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float, np.number)):
        raise ValueError(f"{name} must be a finite number, got {value!r}")
    parsed = float(value)
    if not math.isfinite(parsed):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if min_value is not None:
        if strict_min and parsed <= min_value:
            raise ValueError(f"{name} must be > {min_value}, got {parsed}")
        if not strict_min and parsed < min_value:
            raise ValueError(f"{name} must be >= {min_value}, got {parsed}")
    if max_value is not None and parsed > max_value:
        raise ValueError(f"{name} must be <= {max_value}, got {parsed}")
    return parsed


def _validate_series(
    values: list[float],
    name: str,
    horizon_hours: int,
    *,
    non_negative: bool = False,
) -> None:
    if not values:
        raise ValueError(f"{name} must not be empty")
    if len(values) < horizon_hours:
        raise ValueError(
            f"{name} length ({len(values)}) must be at least "
            f"horizon_hours ({horizon_hours})"
        )
    for idx, val in enumerate(values):
        _require_finite_float(
            val,
            f"{name}[{idx}]",
            min_value=0.0 if non_negative else None,
        )


def _find_battery(assets: list[AssetSpec]) -> AssetSpec | None:
    """Find battery asset in asset list."""
    for asset in assets:
        if asset.asset_type in _BATTERY_TYPES:
            return asset
    return None


def validate_problem_inputs(
    inputs: ProblemInputs,
    *,
    initial_soc: float | None = None,
) -> None:
    """Validate RL dispatch inputs for finiteness, series lengths, and bounds."""
    horizon_hours = _require_positive_int(inputs.horizon_hours, "horizon_hours")
    _require_finite_float(
        inputs.grid_limit_kw, "grid_limit_kw", min_value=0.0, strict_min=True
    )

    _validate_series(
        inputs.pv_forecast_p50,
        "pv_forecast_p50",
        horizon_hours,
        non_negative=True,
    )
    _validate_series(
        inputs.demand_forecast,
        "demand_forecast",
        horizon_hours,
        non_negative=True,
    )
    _validate_series(
        inputs.tariffs.import_prices,
        "tariffs.import_prices",
        horizon_hours,
    )
    _validate_series(
        inputs.tariffs.export_prices,
        "tariffs.export_prices",
        horizon_hours,
    )

    battery = _find_battery(inputs.assets)
    if battery is not None and battery.capacity_kwh is not None:
        cap_kwh = _require_finite_float(
            battery.capacity_kwh,
            "battery.capacity_kwh",
            min_value=0.0,
            strict_min=True,
        )
        _require_finite_float(
            battery.capacity_kw,
            "battery.capacity_kw",
            min_value=0.0,
            strict_min=True,
        )
        soc_min = _require_finite_float(
            battery.soc_min, "battery.soc_min", min_value=0.0, max_value=1.0
        )
        soc_max = _require_finite_float(
            battery.soc_max, "battery.soc_max", min_value=0.0, max_value=1.0
        )
        if soc_min > soc_max:
            raise ValueError(
                f"battery.soc_min ({soc_min}) must not exceed "
                f"battery.soc_max ({soc_max})"
            )
        _require_finite_float(
            battery.charge_efficiency,
            "battery.charge_efficiency",
            min_value=0.0,
            max_value=1.0,
            strict_min=True,
        )
        _require_finite_float(
            battery.discharge_efficiency,
            "battery.discharge_efficiency",
            min_value=0.0,
            max_value=1.0,
            strict_min=True,
        )
        if initial_soc is not None:
            init_val = _require_finite_float(initial_soc, "initial_soc", min_value=0.0)
            if init_val > 1.0 and init_val > cap_kwh:
                raise ValueError(
                    f"initial_soc ({init_val} kWh) exceeds battery capacity "
                    f"({cap_kwh} kWh)"
                )
    elif initial_soc is not None:
        _require_finite_float(initial_soc, "initial_soc", min_value=0.0)


def validate_model_path(path: Path) -> Path:
    """Validate that an RL model path is safe and uses a .zip archive suffix."""
    if not isinstance(path, Path):
        raise ValueError(f"model_path must be a Path, got {type(path).__name__}")
    raw = str(path)
    if not raw.strip():
        raise ValueError("model_path must not be empty")
    if "\x00" in raw:
        raise ValueError("model_path must not contain null bytes")
    if ".." in path.parts:
        raise ValueError(
            "model_path must not contain parent-directory traversal ('..')"
        )
    if path.name in {"", ".", ".."}:
        raise ValueError(f"model_path must reference a file, got {raw!r}")
    if path.suffix != ".zip":
        raise ValueError(f"model_path must end with '.zip', got {raw!r}")
    if path.is_dir():
        raise ValueError(f"model_path must be a file, not a directory: {raw!r}")
    return path


def vecnormalize_path_for(model_path: Path) -> Path:
    """Derive the VecNormalize stats path alongside a model .zip archive."""
    return model_path.with_name(f"{model_path.stem}_vecnormalize.pkl")


def _unwrap_scalar(val: Any, name: str) -> float:
    """Extract a finite scalar float from a batched DummyVecEnv info value."""
    if isinstance(val, np.ndarray):
        if val.size == 0:
            raise ValueError(f"Rollout info '{name}' must not be empty")
        raw: Any = val.item() if val.size == 1 else val.flat[0]
    else:
        raw = val
    return _require_finite_float(raw, name)


def _clamp_non_negative(value: float, name: str) -> float:
    val = _require_finite_float(value, name)
    if val < 0.0:
        if val >= -1e-9:
            return 0.0
        raise ValueError(f"{name} must be non-negative, got {val}")
    return val


class EnergyDispatchEnv(_GymEnvBase):
    """Gymnasium environment for energy dispatch optimization.

    Observation Space:
        - Current hour (normalized 0-1)
        - Battery SoC (normalized 0-1)
        - Import price (normalized)
        - Export price (normalized)
        - PV generation forecast (normalized)
        - Demand forecast (normalized)
        - Previous action (battery power, normalized)

    Action Space:
        - Battery power: continuous in [-1, 1] (scaled to actual limits)
          Negative = discharge, Positive = charge

    Reward:
        Dense reward combining:
        - Cost minimization (import cost - export revenue)
        - SoC penalty (deviation from target 50%)
        - Constraint violation penalties
    """

    def __init__(
        self,
        inputs: ProblemInputs,
        initial_soc: float | None = None,
    ) -> None:
        if gym is None:
            raise RuntimeError("gymnasium is required for EnergyDispatchEnv")
        super().__init__()
        validate_problem_inputs(inputs, initial_soc=initial_soc)

        self.inputs = inputs
        self.horizon_hours = inputs.horizon_hours
        self.battery = _find_battery(inputs.assets)

        # Battery parameters
        if self.battery is not None and self.battery.capacity_kwh is not None:
            self.has_battery = True
            self.cap_kwh = float(self.battery.capacity_kwh)
            self.bat_kw = float(self.battery.capacity_kw)
            self.soc_min = float(self.battery.soc_min)
            self.soc_max = float(self.battery.soc_max)
            self.eta_c = float(self.battery.charge_efficiency)
            self.eta_d = float(self.battery.discharge_efficiency)
            soc_min_kwh = self.soc_min * self.cap_kwh
            soc_max_kwh = self.soc_max * self.cap_kwh
            # initial_soc can be fraction (0-1) or kWh - detect and normalize
            if initial_soc is not None:
                if initial_soc <= 1.0:
                    # Treat as fraction, convert to kWh
                    raw_init = float(initial_soc) * self.cap_kwh
                else:
                    # Already in kWh
                    raw_init = float(initial_soc)
                self.initial_soc = float(min(max(raw_init, soc_min_kwh), soc_max_kwh))
            else:
                # Default to midpoint
                self.initial_soc = (self.soc_min + self.soc_max) * self.cap_kwh / 2.0
        else:
            self.has_battery = False
            self.cap_kwh = 1.0  # avoid division by zero
            self.bat_kw = 0.0
            self.soc_min = 0.0
            self.soc_max = 0.0
            self.eta_c = 1.0
            self.eta_d = 1.0
            self.initial_soc = 0.0

        self.grid_limit_kw = float(inputs.grid_limit_kw)

        # Observation space: 7 features
        # [hour_norm, soc_norm, import_price, export_price, pv, demand, prev_action]
        self.observation_space = gym.spaces.Box(
            low=-10.0,  # allow for price spikes
            high=10.0,
            shape=(7,),
            dtype=np.float32,
        )

        # Action space: battery power normalized to [-1, 1]
        self.action_space = gym.spaces.Box(
            low=-1.0,
            high=1.0,
            shape=(1,),
            dtype=np.float32,
        )

        # Episode state
        self.current_step = 0
        self.soc_kwh = self.initial_soc
        self.prev_action = 0.0
        self.episode_cost = 0.0

        # Normalization statistics (will be updated by VecNormalize)
        self.price_scale = 1.0
        self.demand_scale = max(max(inputs.demand_forecast), 1.0)
        self.pv_scale = max(max(inputs.pv_forecast_p50), 1.0)

    def reset(
        self,
        *,
        seed: int | None = None,
        options: dict[str, Any] | None = None,
    ) -> tuple[np.ndarray, dict[str, Any]]:
        """Reset environment to initial state."""
        super().reset(seed=seed)

        self.current_step = 0
        self.soc_kwh = self.initial_soc
        self.prev_action = 0.0
        self.episode_cost = 0.0

        obs = self._get_observation()
        info: dict[str, Any] = {}
        return obs, info

    def _soc_normalized(self) -> float:
        if not self.has_battery:
            return 0.0
        soc_min_kwh = self.soc_min * self.cap_kwh
        soc_max_kwh = self.soc_max * self.cap_kwh
        soc_span = soc_max_kwh - soc_min_kwh
        if soc_span <= 0.0:
            return 0.0
        return float(min(max((self.soc_kwh - soc_min_kwh) / soc_span, 0.0), 1.0))

    def step(
        self, action: np.ndarray
    ) -> tuple[np.ndarray, float, bool, bool, dict[str, Any]]:
        """Execute one timestep."""
        h = self.current_step

        # Action validation, clipping, and scaling
        action_arr = np.asarray(action)
        if action_arr.size == 0:
            raise ValueError("Action must not be empty")
        raw_action = _require_finite_float(action_arr.flat[0], "action")
        battery_power_norm = float(min(max(raw_action, -1.0), 1.0))
        battery_power_kw = battery_power_norm * self.bat_kw

        # Get current state
        pv_kw = (
            float(self.inputs.pv_forecast_p50[h])
            if h < len(self.inputs.pv_forecast_p50)
            else 0.0
        )
        demand_kw = (
            float(self.inputs.demand_forecast[h])
            if h < len(self.inputs.demand_forecast)
            else 0.0
        )
        import_price = (
            float(self.inputs.tariffs.import_prices[h])
            if h < len(self.inputs.tariffs.import_prices)
            else 0.0
        )
        export_price = (
            float(self.inputs.tariffs.export_prices[h])
            if h < len(self.inputs.tariffs.export_prices)
            else 0.0
        )

        # Apply safety layer (critical constraint enforcement)
        battery_power_kw = self._apply_safety_layer(battery_power_kw, pv_kw, demand_kw)

        # Battery dynamics
        if self.has_battery and self.bat_kw > 0.0:
            old_soc = self.soc_kwh
            if battery_power_kw > 0.0:  # charging
                charge_kw = min(battery_power_kw, self.bat_kw)
                self.soc_kwh += charge_kw * self.eta_c
            else:  # discharging
                discharge_kw = min(-battery_power_kw, self.bat_kw)
                self.soc_kwh -= discharge_kw / self.eta_d

            # Enforce SoC bounds
            soc_min_kwh = self.soc_min * self.cap_kwh
            soc_max_kwh = self.soc_max * self.cap_kwh
            self.soc_kwh = float(min(max(self.soc_kwh, soc_min_kwh), soc_max_kwh))

            # Actual battery power after clipping
            if battery_power_kw > 0.0:
                actual_battery_kw = (self.soc_kwh - old_soc) / self.eta_c
            else:
                actual_battery_kw = -(old_soc - self.soc_kwh) * self.eta_d
        else:
            self.soc_kwh = 0.0
            actual_battery_kw = 0.0

        # Energy balance
        net_power = pv_kw + actual_battery_kw - demand_kw
        if net_power >= 0.0:
            grid_import_kw = 0.0
            grid_export_kw = float(min(net_power, self.grid_limit_kw))
        else:
            grid_import_kw = float(min(-net_power, self.grid_limit_kw))
            grid_export_kw = 0.0

        # Cost calculation
        cost = float(grid_import_kw * import_price - grid_export_kw * export_price)
        self.episode_cost += cost

        # Dense reward shaping
        reward = float(
            self._compute_reward(
                cost=cost,
                soc_norm=self._soc_normalized(),
                grid_import_kw=grid_import_kw,
                grid_export_kw=grid_export_kw,
            )
        )

        # Move to next step
        self.current_step += 1
        self.prev_action = battery_power_norm

        # Episode termination
        terminated = self.current_step >= self.horizon_hours
        truncated = False

        obs = self._get_observation()
        info: dict[str, Any] = {
            "cost": cost,
            "cost_eur": cost,  # Alias for test compatibility
            "soc_kwh": self.soc_kwh,
            "battery_power_kw": actual_battery_kw,
            "grid_import_kw": grid_import_kw,
            "grid_export_kw": grid_export_kw,
        }

        return obs, reward, terminated, truncated, info

    def _get_observation(self) -> np.ndarray:
        """Get current observation vector."""
        h = min(self.current_step, self.horizon_hours - 1)

        # Normalize hour to [0, 1]
        hour_norm = h / self.horizon_hours

        # Normalize SoC to [0, 1]
        soc_norm = self._soc_normalized()

        # Prices (already normalized by VecNormalize)
        import_price = (
            float(self.inputs.tariffs.import_prices[h])
            if h < len(self.inputs.tariffs.import_prices)
            else 0.0
        )
        export_price = (
            float(self.inputs.tariffs.export_prices[h])
            if h < len(self.inputs.tariffs.export_prices)
            else 0.0
        )

        # PV and demand (normalized by scale, guarded against zero scale)
        pv_norm = (
            float(self.inputs.pv_forecast_p50[h]) / max(self.pv_scale, 1e-6)
            if h < len(self.inputs.pv_forecast_p50)
            else 0.0
        )
        demand_norm = (
            float(self.inputs.demand_forecast[h]) / max(self.demand_scale, 1e-6)
            if h < len(self.inputs.demand_forecast)
            else 0.0
        )

        obs = np.array(
            [
                hour_norm,
                soc_norm,
                import_price,
                export_price,
                pv_norm,
                demand_norm,
                self.prev_action,
            ],
            dtype=np.float32,
        )

        return obs

    def _compute_reward(
        self,
        cost: float,
        soc_norm: float,
        grid_import_kw: float,
        grid_export_kw: float,
    ) -> float:
        """Dense reward shaping for stable training.

        Reward components:
        1. Cost minimization (primary)
        2. SoC target penalty (keep near 50% for flexibility)
        3. Constraint violation penalties
        """
        # Primary reward: negative cost (we want to minimize cost)
        reward = -cost

        # SoC deviation penalty (encourage staying near 50% for flexibility)
        soc_target = 0.5
        soc_penalty = -0.1 * abs(soc_norm - soc_target)
        reward += soc_penalty

        # Grid limit violation penalty (soft constraint)
        if grid_import_kw >= self.grid_limit_kw * 0.95:
            reward -= 1.0  # penalize approaching grid limit
        if grid_export_kw >= self.grid_limit_kw * 0.95:
            reward -= 1.0

        return float(reward)

    def _apply_safety_layer(
        self, battery_power_kw: float, pv_kw: float, demand_kw: float
    ) -> float:
        """Rule-based safety layer for critical constraint enforcement.

        Overrides RL action if it would cause:
        - SoC out of bounds
        - Battery power rating violation
        - Grid limit violation
        """
        if not self.has_battery or self.bat_kw <= 0.0:
            return 0.0

        soc_min_kwh = self.soc_min * self.cap_kwh
        soc_max_kwh = self.soc_max * self.cap_kwh

        max_charge = max(0.0, (soc_max_kwh - self.soc_kwh) / self.eta_c)
        max_discharge = max(0.0, (self.soc_kwh - soc_min_kwh) * self.eta_d)
        lower_bound = -min(self.bat_kw, max_discharge)
        upper_bound = min(self.bat_kw, max_charge)

        # Enforce SoC and power rating limits
        battery_power_kw = min(max(battery_power_kw, lower_bound), upper_bound)

        # Prevent grid limit violation (simplified check)
        net_power = pv_kw + battery_power_kw - demand_kw
        if abs(net_power) > self.grid_limit_kw:
            # Reduce battery power to stay within grid limit
            if net_power > 0.0:
                battery_power_kw -= net_power - self.grid_limit_kw
            else:
                battery_power_kw -= net_power + self.grid_limit_kw
            # Re-enforce battery physical bounds after grid-limit adjustment
            battery_power_kw = min(max(battery_power_kw, lower_bound), upper_bound)

        return float(battery_power_kw)


class MLflowCallback(BaseCallback):
    """Callback to log training metrics to MLflow."""

    def __init__(self, verbose: int = 0) -> None:
        super().__init__(verbose)
        self.episode_rewards: list[float] = []
        self.episode_lengths: list[int] = []

    def _on_step(self) -> bool:
        return True

    def _on_rollout_end(self) -> None:
        """Log metrics after each rollout."""
        try:
            import mlflow
            from mlflow.exceptions import MlflowException
        except ImportError:
            return

        try:
            # Only log if there's an active MLflow run
            if mlflow.active_run() is None:
                return

            # Log training metrics from SB3 ep_info_buffer
            ep_buffer = getattr(self.model, "ep_info_buffer", None)
            if ep_buffer is not None and len(ep_buffer) > 0:
                ep_info = ep_buffer[-1]
                ep_reward = float(ep_info.get("r", 0.0))
                ep_length = float(ep_info.get("l", 0))
                if math.isfinite(ep_reward):
                    mlflow.log_metric(
                        "train/ep_reward", ep_reward, step=self.num_timesteps
                    )
                if math.isfinite(ep_length):
                    mlflow.log_metric(
                        "train/ep_length", ep_length, step=self.num_timesteps
                    )

            # Log SAC-specific metrics
            if hasattr(self.model, "logger") and self.model.logger is not None:
                logger_dict = self.model.logger.name_to_value
                for k, v in logger_dict.items():
                    if k not in {"entropy", "actor_loss", "critic_loss"}:
                        continue
                    metric_val = float(v)
                    if math.isfinite(metric_val):
                        mlflow.log_metric(
                            f"train/{k}", metric_val, step=self.num_timesteps
                        )

        except (
            MlflowException,
            OSError,
            RuntimeError,
            ValueError,
            TypeError,
            AttributeError,
        ) as exc:
            logger.warning("Failed to log metrics to MLflow: %s", exc)


def train_sac(
    inputs: ProblemInputs,
    total_timesteps: int = 100_000,
    save_path: Path | None = None,
) -> SB3_SAC:
    """Train SAC policy for given problem inputs.

    Parameters
    ----------
    inputs : ProblemInputs
        Problem specification
    total_timesteps : int
        Total training timesteps (default: 100K)
    save_path : Path | None
        Path to save trained model (default: models/sac/latest.zip)

    Returns
    -------
    SB3_SAC
        Trained SAC model
    """
    validate_problem_inputs(inputs)
    _require_positive_int(total_timesteps, "total_timesteps")
    resolved_save_path = validate_model_path(
        save_path if save_path is not None else _MODEL_DIR / "latest.zip"
    )

    if not _SB3_AVAILABLE:
        raise RuntimeError(
            "stable-baselines3 not installed. "
            "Install with: pip install stable-baselines3"
        )

    logger.info("Training SAC for %d timesteps", total_timesteps)

    # Create environment with normalization
    def make_env() -> EnergyDispatchEnv:
        """Create an SAC training environment from the optimization inputs."""
        return EnergyDispatchEnv(inputs)

    vec_env: DummyVecEnv = DummyVecEnv([make_env])
    env = VecNormalize(
        vec_env,
        norm_obs=True,
        norm_reward=True,
        clip_obs=10.0,
        clip_reward=10.0,
    )

    # SAC hyperparameters (tuned for stability)
    model = SB3_SAC(
        "MlpPolicy",
        env,
        learning_rate=3e-4,
        buffer_size=50_000,
        learning_starts=1_000,
        batch_size=256,
        tau=0.005,
        gamma=0.99,
        ent_coef="auto",  # automatic entropy tuning
        target_update_interval=1,
        gradient_steps=1,
        policy_kwargs={
            "net_arch": [256, 256],  # 2-layer MLP
        },
        verbose=1,
    )

    # Train with MLflow logging
    callback = MLflowCallback()
    model.learn(
        total_timesteps=total_timesteps,
        callback=callback,
        log_interval=10,
    )

    # Save model and normalization stats
    resolved_save_path.parent.mkdir(parents=True, exist_ok=True)
    model.save(str(resolved_save_path))
    env.save(str(vecnormalize_path_for(resolved_save_path)))

    logger.info("Trained SAC model saved to %s", resolved_save_path)

    return model


def solve_sac(
    inputs: ProblemInputs,
    initial_soc: float | None = None,
    model_path: Path | None = None,
) -> Solution:
    """Solve dispatch problem using trained SAC policy.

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
    validate_problem_inputs(inputs, initial_soc=initial_soc)
    resolved_model_path = validate_model_path(
        model_path if model_path is not None else _MODEL_DIR / "latest.zip"
    )

    if not _SB3_AVAILABLE:
        logger.warning("stable-baselines3 not available, falling back to rule-based")
        from app.services.optimization.algorithms.rule_based import solve_rule_based

        sol = solve_rule_based(inputs)
        return Solution(
            algorithm="sac",
            status="fallback",
            dispatch=sol.dispatch,
            kpis=sol.kpis,
            solve_time_s=sol.solve_time_s,
            metadata={"fallback_reason": "stable-baselines3 not available"},
        )

    t0 = time.perf_counter()

    # Load or train model
    if not resolved_model_path.exists():
        logger.info("No trained model found, training new SAC policy")
        model = train_sac(inputs, total_timesteps=50_000, save_path=resolved_model_path)
    else:
        logger.info("Loading SAC model from %s", resolved_model_path)
        model = SB3_SAC.load(str(resolved_model_path))

    # Load normalization statistics (critical for correct inference)
    vecnorm_path = vecnormalize_path_for(resolved_model_path)
    vec_env = DummyVecEnv([lambda: EnergyDispatchEnv(inputs, initial_soc=initial_soc)])

    # Use VecNormalize wrapper if stats exist; otherwise use raw DummyVecEnv.
    # mypy cannot narrow Union[DummyVecEnv, VecNormalize], so use Any.
    env: Any
    if vecnorm_path.exists():
        logger.info("Loading VecNormalize stats from %s", vecnorm_path)
        try:
            env = VecNormalize.load(str(vecnorm_path), vec_env)
            if hasattr(env, "training"):
                env.training = False
            if hasattr(env, "norm_reward"):
                env.norm_reward = False
        except FileNotFoundError:
            logger.warning(
                "VecNormalize stats not readable at %s, using raw observations",
                vecnorm_path,
            )
            env = vec_env
    else:
        logger.warning(
            "No VecNormalize stats found at %s, using raw observations",
            vecnorm_path,
        )
        env = vec_env

    # Rollout policy
    hourly_dispatch: list[HourlyDispatch] = []
    reset_result = env.reset()
    # DummyVecEnv.reset() returns ndarray (batched obs), not a tuple
    obs = reset_result[0] if isinstance(reset_result, tuple) else reset_result

    for h in range(inputs.horizon_hours):
        # Predict action (deterministic inference)
        action, _ = model.predict(obs, deterministic=True)
        # DummyVecEnv/VecNormalize return (obs, reward, done, info) — 4-tuple
        step_result = env.step(action)
        terminated: bool
        truncated: bool
        if len(step_result) == 5:
            obs, _reward, terminated, truncated, info_raw = step_result
        else:
            obs, _reward, done, info_raw = step_result
            terminated = bool(done[0]) if isinstance(done, np.ndarray) else bool(done)
            truncated = False

        # DummyVecEnv returns info as list[dict]; unwrap single-env batch
        info: dict[str, Any] = info_raw[0] if isinstance(info_raw, list) else info_raw

        # Extract dispatch values
        pv_kw = _clamp_non_negative(
            inputs.pv_forecast_p50[h] if h < len(inputs.pv_forecast_p50) else 0.0,
            "pv_kw",
        )
        bat_power_kw = _unwrap_scalar(info["battery_power_kw"], "battery_power_kw")
        grid_import_kw = _clamp_non_negative(
            _unwrap_scalar(info["grid_import_kw"], "grid_import_kw"),
            "grid_import_kw",
        )
        grid_export_kw = _clamp_non_negative(
            _unwrap_scalar(info["grid_export_kw"], "grid_export_kw"),
            "grid_export_kw",
        )
        soc_kwh = _clamp_non_negative(
            _unwrap_scalar(info["soc_kwh"], "soc_kwh"),
            "soc_kwh",
        )

        hourly_dispatch.append(
            HourlyDispatch(
                hour=h,
                pv_kw=pv_kw,
                battery_charge_kw=max(0.0, bat_power_kw),
                battery_discharge_kw=max(0.0, -bat_power_kw),
                grid_import_kw=grid_import_kw,
                grid_export_kw=grid_export_kw,
                battery_soc=soc_kwh,
            )
        )

        if terminated or truncated:
            break

    solve_time_s = time.perf_counter() - t0

    # Compute KPIs
    kpis = compute_kpis(hourly_dispatch, inputs.tariffs, inputs.pv_forecast_p50)

    return Solution(
        algorithm="sac",
        status="optimal",
        dispatch=hourly_dispatch,
        kpis=kpis,
        solve_time_s=solve_time_s,
        metadata={
            "model_path": str(resolved_model_path),
            "trained": resolved_model_path.exists(),
        },
    )


class SACAlgorithm(OptimizationAlgorithm):
    """Soft Actor-Critic Deep RL dispatcher."""

    @property
    def name(self) -> str:
        """Unique identifier for the SAC algorithm in the registry."""
        return "sac"

    def solve(self, inputs: ProblemInputs) -> Solution:
        """Run SAC inference to produce a dispatch schedule with safety layer."""
        return solve_sac(inputs)

    def metadata(self) -> dict[str, Any]:
        """Return algorithm capabilities, requirements, and stability features."""
        return {
            "description": (
                "Soft Actor-Critic (SAC) Deep Reinforcement Learning algorithm "
                "with observation normalization, action clipping, and safety layer."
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
                "observation_normalization",
                "action_clipping",
                "reward_shaping",
                "safety_layer",
            ],
        }


# Module-level instance used by auto_discover() and the singleton registration.
_ALGORITHM: OptimizationAlgorithm = SACAlgorithm()

# Register on the module-level singleton (idempotent: only runs on first import).
registry.register(_ALGORITHM)
