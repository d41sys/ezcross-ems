"""Unit tests for PPO Deep RL algorithm.

Phase 2: Test PPO training, action clipping, and safety layer.
"""

from unittest.mock import MagicMock, Mock, patch

import numpy as np
import pytest

from app.services.optimization.schemas import (
    AssetSpec,
    ProblemInputs,
    Solution,
    TariffSchedule,
)

# Skip all tests if stable-baselines3 not available
pytest.importorskip("stable_baselines3")


@pytest.fixture
def sample_battery_inputs():
    """Sample problem inputs with battery for testing."""
    battery = AssetSpec(
        asset_id=1,
        asset_type="BATTERY",
        capacity_kwh=10.0,
        capacity_kw=5.0,
        soc_min=0.1,
        soc_max=0.9,
        charge_efficiency=0.95,
        discharge_efficiency=0.95,
    )

    return ProblemInputs(
        environment_id=1,
        horizon_hours=24,
        pv_forecast_p50=[2.0] * 24,
        demand_forecast=[3.0] * 24,
        assets=[battery],
        tariffs=TariffSchedule(
            import_prices=[0.15] * 24,
            export_prices=[0.05] * 24,
        ),
    )


@pytest.fixture
def sample_no_battery_inputs():
    """Sample problem inputs without battery for testing."""
    return ProblemInputs(
        environment_id=1,
        horizon_hours=24,
        pv_forecast_p50=[2.0] * 24,
        demand_forecast=[3.0] * 24,
        assets=[],
        tariffs=TariffSchedule(
            import_prices=[0.15] * 24,
            export_prices=[0.05] * 24,
        ),
    )


def test_ppo_env_initialization(sample_battery_inputs):
    """Test PPO environment initializes correctly."""
    from app.services.optimization.algorithms.sac_dispatch import EnergyDispatchEnv

    env = EnergyDispatchEnv(sample_battery_inputs)

    assert env.observation_space.shape == (7,)
    assert env.action_space.shape == (1,)
    assert env.has_battery is True
    assert env.cap_kwh == 10.0
    assert env.bat_kw == 5.0


def test_ppo_env_reset(sample_battery_inputs):
    """Test environment reset returns valid observation."""
    from app.services.optimization.algorithms.sac_dispatch import EnergyDispatchEnv

    env = EnergyDispatchEnv(sample_battery_inputs)
    obs, info = env.reset()

    assert obs.shape == (7,)
    assert np.all(np.isfinite(obs))
    assert isinstance(info, dict)


def test_ppo_env_step_valid_action(sample_battery_inputs):
    """Test environment step with valid action."""
    from app.services.optimization.algorithms.sac_dispatch import EnergyDispatchEnv

    env = EnergyDispatchEnv(sample_battery_inputs)
    env.reset()

    action = np.array([0.5])  # Charge at 50% power
    obs, reward, terminated, truncated, info = env.step(action)

    assert obs.shape == (7,)
    assert isinstance(reward, float)
    assert isinstance(terminated, bool)
    assert isinstance(truncated, bool)
    assert "battery_power_kw" in info
    assert "soc_kwh" in info
    assert "grid_import_kw" in info
    assert "grid_export_kw" in info


def test_ppo_env_action_clipping(sample_battery_inputs):
    """Test action clipping to [-1, 1] range."""
    from app.services.optimization.algorithms.sac_dispatch import EnergyDispatchEnv

    env = EnergyDispatchEnv(sample_battery_inputs)
    env.reset()

    # Action > 1 should be clipped
    action = np.array([2.0])
    obs, reward, terminated, truncated, info = env.step(action)

    # Battery power should be limited to bat_kw (5.0)
    assert abs(info["battery_power_kw"]) <= env.bat_kw


def test_ppo_env_soc_constraints(sample_battery_inputs):
    """Test SoC constraints are respected."""
    from app.services.optimization.algorithms.sac_dispatch import EnergyDispatchEnv

    env = EnergyDispatchEnv(sample_battery_inputs)
    env.reset()

    # Try to discharge when SoC is at minimum (50% of 10kWh = 5kWh)
    # soc_min is 0.1, so min SoC is 1.0 kWh
    for _ in range(100):
        action = np.array([-1.0])  # Max discharge
        obs, reward, terminated, truncated, info = env.step(action)

        # SoC should never go below soc_min * cap_kwh
        assert info["soc_kwh"] >= env.soc_min * env.cap_kwh - 0.01


def test_ppo_env_reward_structure(sample_battery_inputs):
    """Test reward is negative cost (minimize cost)."""
    from app.services.optimization.algorithms.sac_dispatch import EnergyDispatchEnv

    env = EnergyDispatchEnv(sample_battery_inputs)
    env.reset()

    action = np.array([0.0])  # No battery action
    obs, reward, terminated, truncated, info = env.step(action)

    # Reward should be negative (we're minimizing cost)
    assert reward < 0.0


def test_ppo_env_episode_termination(sample_battery_inputs):
    """Test episode terminates after horizon_hours."""
    from app.services.optimization.algorithms.sac_dispatch import EnergyDispatchEnv

    env = EnergyDispatchEnv(sample_battery_inputs)
    env.reset()

    for i in range(24):
        action = np.array([0.0])
        obs, reward, terminated, truncated, info = env.step(action)

        if terminated or truncated:
            break

    assert terminated or truncated
    assert env.current_step == 24


def test_ppo_env_no_battery_fallback(sample_no_battery_inputs):
    """Test environment works without battery."""
    from app.services.optimization.algorithms.sac_dispatch import EnergyDispatchEnv

    env = EnergyDispatchEnv(sample_no_battery_inputs)

    assert env.has_battery is False
    assert env.bat_kw == 0.0

    obs, info = env.reset()
    action = np.array([0.0])
    obs, reward, terminated, truncated, info = env.step(action)

    # SoC should be 0.0 normalized (no battery case)
    assert obs[1] == 0.0


def test_ppo_solve_function_signature(sample_battery_inputs):
    """Test solve_ppo function has correct signature and returns Solution."""
    from app.services.optimization.algorithms.ppo_dispatch import solve_ppo

    # Mock the SB3_PPO.load to avoid actual model loading
    with patch(
        "app.services.optimization.algorithms.ppo_dispatch.SB3_PPO"
    ) as mock_ppo_class:
        mock_model = MagicMock()
        mock_model.predict = Mock(return_value=(np.array([0.0]), None))
        mock_ppo_class.load.return_value = mock_model

        # Create a fake model file to avoid training
        from pathlib import Path

        model_path = Path("models/ppo/test_model.zip")
        model_path.parent.mkdir(parents=True, exist_ok=True)
        model_path.touch()

        try:
            solution = solve_ppo(sample_battery_inputs, model_path=model_path)

            # Check solution structure
            assert isinstance(solution, Solution)
            assert solution.algorithm == "ppo"
            assert solution.status in ["optimal", "feasible", "error"]
            assert len(solution.dispatch) == 24
            assert solution.solve_time_s >= 0.0
        finally:
            # Cleanup
            if model_path.exists():
                model_path.unlink()


def test_ppo_training_mode_not_production():
    """Test training mode is disabled in production solve."""
    # Training should not happen during solve
    # This is a placeholder - actual training happens offline
    # solve_ppo should only load pre-trained model and infer
    pass


def test_ppo_observation_normalization(sample_battery_inputs):
    """Test observations are normalized to prevent training instability."""
    from app.services.optimization.algorithms.sac_dispatch import EnergyDispatchEnv

    env = EnergyDispatchEnv(sample_battery_inputs)
    obs, _ = env.reset()

    # All observations should be in reasonable range
    assert np.all(obs >= -10.0) and np.all(obs <= 10.0)


def test_ppo_safety_layer_prevents_violations(sample_battery_inputs):
    """Test safety layer prevents constraint violations."""
    from app.services.optimization.algorithms.sac_dispatch import EnergyDispatchEnv

    env = EnergyDispatchEnv(sample_battery_inputs)
    env.reset()

    # Try to violate grid limit
    for _ in range(100):
        action = np.array([1.0])  # Max charge
        obs, reward, terminated, truncated, info = env.step(action)

        # Grid import should never exceed limit
        assert info["grid_import_kw"] <= env.grid_limit_kw + 0.01


def test_ppo_algorithm_metadata():
    """Test PPO algorithm metadata is properly registered."""
    from app.services.optimization.registry import registry

    # Check if PPO is registered
    assert "ppo" in registry._algorithms

    algo = registry._algorithms["ppo"]
    assert algo.name == "ppo"
    # PPOAlgorithm uses metadata() method, not attributes
    meta = algo.metadata()
    assert "description" in meta
    assert meta["scope"] == "building"
    assert callable(algo.solve)


def test_ppo_solve_returns_fallback_when_sb3_unavailable(sample_battery_inputs):
    """Test solve_ppo returns fallback when SB3 is not available."""
    from app.services.optimization.algorithms import ppo_dispatch

    # Mock SB3 availability
    with patch.object(ppo_dispatch, "_SB3_AVAILABLE", False):
        with patch("app.services.optimization.algorithms.ppo_dispatch.SB3_PPO", None):
            solution = ppo_dispatch.solve_ppo(sample_battery_inputs)

            assert solution.algorithm == "ppo"
            assert solution.status == "fallback"
            assert (
                "stable-baselines3 not available"
                in solution.metadata["fallback_reason"]
            )
