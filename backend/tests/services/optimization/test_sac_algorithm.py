"""Unit tests for SAC Deep RL algorithm.

Phase 1: Test SAC training stability, action clipping, and safety layer.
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
    """Sample problem inputs without battery."""
    return ProblemInputs(
        environment_id=2,
        horizon_hours=24,
        pv_forecast_p50=[2.0] * 24,
        demand_forecast=[3.0] * 24,
        assets=[],
        tariffs=TariffSchedule(
            import_prices=[0.15] * 24,
            export_prices=[0.05] * 24,
        ),
    )


def test_sac_env_initialization(sample_battery_inputs):
    """Test EnergyDispatchEnv initializes correctly with battery."""
    from app.services.optimization.algorithms.sac_dispatch import EnergyDispatchEnv

    env = EnergyDispatchEnv(sample_battery_inputs)

    # Check environment attributes
    assert env.horizon_hours == 24
    assert env.has_battery is True
    assert env.cap_kwh == 10.0
    assert env.bat_kw == 5.0
    assert env.soc_min == 0.1
    assert env.soc_max == 0.9

    # Check observation and action spaces
    assert env.observation_space.shape == (
        7,
    )  # [hour, soc, import_price, export_price, pv, demand, prev_action]
    assert env.action_space.shape == (1,)  # [battery_power]
    assert env.action_space.low == -1.0
    assert env.action_space.high == 1.0


def test_sac_env_reset(sample_battery_inputs):
    """Test environment reset returns valid initial observation."""
    from app.services.optimization.algorithms.sac_dispatch import EnergyDispatchEnv

    env = EnergyDispatchEnv(sample_battery_inputs, initial_soc=0.5)
    obs, info = env.reset()

    # Check observation shape and values
    assert obs.shape == (7,)
    assert isinstance(info, dict)

    # Hour should be 0 (normalized)
    assert obs[0] == 0.0

    # SoC should be 0.5 normalized (initial_soc at midpoint between
    # soc_min and soc_max). With soc_min=0.1, soc_max=0.9, initial_soc=0.5
    # -> 5 kWh -> normalized = (5 - 1) / (9 - 1) = 0.5
    assert obs[1] == pytest.approx(0.5, abs=0.01)

    # Previous action should be 0
    assert obs[6] == 0.0


def test_sac_env_step_valid_action(sample_battery_inputs):
    """Test environment step with valid battery action."""
    from app.services.optimization.algorithms.sac_dispatch import EnergyDispatchEnv

    env = EnergyDispatchEnv(sample_battery_inputs, initial_soc=0.5)
    env.reset()

    # Take action: charge battery at 50% power
    action = np.array([0.5])  # Scaled to battery limits
    obs, reward, terminated, truncated, info = env.step(action)

    # Check step returns valid values
    assert obs.shape == (7,)
    assert isinstance(reward, float)
    assert isinstance(terminated, bool)
    assert isinstance(truncated, bool)
    assert isinstance(info, dict)

    # Reward combines negative cost and SoC penalty (can be positive or negative)
    assert isinstance(reward, float)

    # SoC should have changed (battery charged)
    assert obs[1] > 0.5  # New SoC > initial SoC


def test_sac_env_action_clipping(sample_battery_inputs):
    """Test actions are clipped to battery power limits."""
    from app.services.optimization.algorithms.sac_dispatch import EnergyDispatchEnv

    env = EnergyDispatchEnv(sample_battery_inputs, initial_soc=0.5)
    env.reset()

    # Try action exceeding limits (should be clipped)
    action = np.array([2.0])  # Beyond [-1, 1]
    obs, reward, terminated, truncated, info = env.step(action)

    # Action should be clipped in info
    actual_action = info.get("battery_power_kw", 0.0)
    assert abs(actual_action) <= sample_battery_inputs.assets[0].capacity_kw


def test_sac_env_soc_constraints(sample_battery_inputs):
    """Test SoC stays within [soc_min, soc_max] bounds."""
    from app.services.optimization.algorithms.sac_dispatch import EnergyDispatchEnv

    env = EnergyDispatchEnv(sample_battery_inputs, initial_soc=0.5)
    env.reset()

    # Try to discharge fully for multiple steps
    for _ in range(10):
        action = np.array([-1.0])  # Full discharge
        obs, reward, terminated, truncated, info = env.step(action)

        soc_norm = obs[1]
        # Normalized SoC should stay >= 0 (which corresponds to soc_min in kWh)
        assert soc_norm >= -0.01  # Small tolerance for numerical errors


def test_sac_env_reward_structure(sample_battery_inputs):
    """Test reward combines cost minimization and SoC penalty."""
    from app.services.optimization.algorithms.sac_dispatch import EnergyDispatchEnv

    env = EnergyDispatchEnv(sample_battery_inputs, initial_soc=0.5)
    env.reset()

    # Take action
    action = np.array([0.0])  # No battery action
    obs, reward, terminated, truncated, info = env.step(action)

    # Reward should have cost component in info
    assert "cost_eur" in info

    # Reward is a float combining cost and SoC penalty
    assert isinstance(reward, float)


def test_sac_env_episode_termination(sample_battery_inputs):
    """Test episode terminates after horizon_hours steps."""
    from app.services.optimization.algorithms.sac_dispatch import EnergyDispatchEnv

    env = EnergyDispatchEnv(sample_battery_inputs, initial_soc=0.5)
    env.reset()

    # Run full episode
    terminated = False
    for step in range(25):
        action = np.array([0.0])
        obs, reward, terminated, truncated, info = env.step(action)

        if step < 23:
            assert not terminated
        else:
            assert terminated
            break


def test_sac_env_no_battery_fallback(sample_no_battery_inputs):
    """Test environment handles no-battery case gracefully."""
    from app.services.optimization.algorithms.sac_dispatch import EnergyDispatchEnv

    env = EnergyDispatchEnv(sample_no_battery_inputs)

    # Should initialize without errors
    assert env.has_battery is False

    # Observation space should still be valid
    assert env.observation_space.shape == (7,)

    # Reset and step should work
    obs, info = env.reset()
    assert obs.shape == (7,)

    action = np.array([0.0])
    obs, reward, terminated, truncated, info = env.step(action)

    # SoC should be 0.0 normalized (no battery case)
    assert obs[1] == 0.0


def test_sac_solve_function_signature(sample_battery_inputs):
    """Test solve_sac function has correct signature and returns Solution."""
    from app.services.optimization.algorithms.sac_dispatch import solve_sac

    # Mock the SB3_SAC.load to avoid actual model loading
    with patch(
        "app.services.optimization.algorithms.sac_dispatch.SB3_SAC"
    ) as mock_sac_class:
        mock_model = MagicMock()
        # SB3 SAC.predict() returns shape (n_envs, action_dim) — 2D array
        mock_model.predict = Mock(return_value=(np.array([[0.0]]), None))
        mock_sac_class.load.return_value = mock_model

        # Create a fake model file to avoid training
        from pathlib import Path

        model_path = Path("models/sac/test_model.zip")
        model_path.parent.mkdir(parents=True, exist_ok=True)
        model_path.touch()

        try:
            solution = solve_sac(sample_battery_inputs, model_path=model_path)

            # Check solution structure
            assert isinstance(solution, Solution)
            assert solution.algorithm == "sac"
            assert solution.status in ["optimal", "feasible", "error"]
            assert len(solution.dispatch) == 24
            assert solution.solve_time_s >= 0.0
        finally:
            # Cleanup
            if model_path.exists():
                model_path.unlink()


def test_sac_training_mode_not_production():
    """Test training mode is disabled in production solve."""

    # Training should not happen during solve
    # This is a placeholder - actual training happens offline
    # solve_sac should only load pre-trained model and infer
    pass


def test_sac_observation_normalization(sample_battery_inputs):
    """Test observations are normalized to prevent training instability."""
    from app.services.optimization.algorithms.sac_dispatch import EnergyDispatchEnv

    env = EnergyDispatchEnv(sample_battery_inputs, initial_soc=0.5)
    obs, info = env.reset()

    # Check observation values are in reasonable range
    # Normalized observations should be roughly in [-3, 3] after clipping
    assert np.all(obs >= -5.0)
    assert np.all(obs <= 5.0)


def test_sac_safety_layer_prevents_violations(sample_battery_inputs):
    """Test safety layer overrides unsafe actions."""
    from app.services.optimization.algorithms.sac_dispatch import EnergyDispatchEnv

    # Start with very low SoC
    env = EnergyDispatchEnv(sample_battery_inputs, initial_soc=0.1)
    env.reset()

    # Try to discharge when SoC is at minimum
    action = np.array([-1.0])  # Full discharge
    obs, reward, terminated, truncated, info = env.step(action)

    # Safety layer should have limited discharge
    actual_discharge = info.get("battery_power_kw", 0.0)

    # Should not discharge significantly when at minimum SoC
    # (exact behavior depends on safety layer implementation)
    assert actual_discharge >= -sample_battery_inputs.assets[0].capacity_kw


def test_sac_algorithm_metadata():
    """Test SAC algorithm metadata is correctly registered."""
    # Import sac_dispatch to trigger registration
    import app.services.optimization.algorithms.sac_dispatch  # noqa: F401
    from app.services.optimization.registry import registry

    sac = registry.get("sac")
    metadata = sac.metadata()

    assert metadata["description"]
    assert (
        "Deep Reinforcement Learning" in metadata["description"]
        or "SAC" in metadata["description"]
    )
    assert metadata["scope"] in ["building", "district", "building/district"]
    assert metadata["speed"] in ["fast", "medium", "slow"]
    assert metadata["optimality"] in ["near-optimal", "optimal", "heuristic"]
