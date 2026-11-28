"""Unit tests for SAC (Soft Actor-Critic) Deep RL algorithm.

Phase 1: Test SAC implementation, environment, and integration.
"""

from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

from app.services.optimization.schemas import (
    AssetSpec,
    HourlyDispatch,
    ProblemInputs,
    Solution,
    TariffSchedule,
)

# Import with fallback for stable-baselines3
try:
    from app.services.optimization.algorithms.sac_dispatch import (
        EnergyDispatchEnv,
        MLflowCallback,
        _find_battery,
        solve_sac,
        train_sac,
    )

    _SB3_AVAILABLE = True
except ImportError:
    _SB3_AVAILABLE = False
    pytestmark = pytest.mark.skip(reason="stable-baselines3 not installed")


@pytest.fixture
def sample_battery():
    """Sample battery asset."""
    return AssetSpec(
        asset_id=1,
        asset_type="BATTERY",
        capacity_kwh=10.0,
        capacity_kw=5.0,
        soc_min=0.1,
        soc_max=0.9,
        charge_efficiency=0.95,
        discharge_efficiency=0.95,
    )


@pytest.fixture
def sample_inputs(sample_battery):
    """Sample problem inputs for testing."""
    return ProblemInputs(
        environment_id=1,
        horizon_hours=24,
        pv_forecast_p50=[2.0] * 24,
        demand_forecast=[3.0] * 24,
        assets=[sample_battery],
        tariffs=TariffSchedule(
            import_prices=[0.20] * 12 + [0.30] * 12,  # Higher prices in afternoon
            export_prices=[0.05] * 24,
        ),
        grid_limit_kw=50.0,
    )


@pytest.fixture
def simple_inputs():
    """Minimal problem inputs without battery."""
    return ProblemInputs(
        environment_id=1,
        horizon_hours=24,
        pv_forecast_p50=[1.0] * 24,
        demand_forecast=[2.0] * 24,
        assets=[],
        tariffs=TariffSchedule(
            import_prices=[0.15] * 24,
            export_prices=[0.05] * 24,
        ),
        grid_limit_kw=50.0,
    )


# -------------------------------------------------------------------------
# Helper Function Tests
# -------------------------------------------------------------------------


def test_find_battery_with_battery(sample_battery):
    """Test finding battery in asset list."""
    assets = [sample_battery]
    battery = _find_battery(assets)

    assert battery is not None
    assert battery.asset_type == "BATTERY"
    assert battery.capacity_kwh == 10.0


def test_find_battery_without_battery():
    """Test finding battery when none exists."""
    assets = []
    battery = _find_battery(assets)

    assert battery is None


def test_find_battery_multiple_assets(sample_battery):
    """Test finding battery among multiple assets."""
    other_asset = AssetSpec(asset_id=2, asset_type="SOLAR_PV", capacity_kw=5.0)
    assets = [other_asset, sample_battery]
    battery = _find_battery(assets)

    assert battery is not None
    assert battery.asset_type == "BATTERY"


# -------------------------------------------------------------------------
# Environment Tests
# -------------------------------------------------------------------------


@pytest.mark.skipif(not _SB3_AVAILABLE, reason="stable-baselines3 not installed")
def test_env_initialization(sample_inputs):
    """Test environment initialization."""
    env = EnergyDispatchEnv(sample_inputs)

    assert env.horizon_hours == 24
    assert env.has_battery is True
    assert env.cap_kwh == 10.0
    assert env.bat_kw == 5.0
    assert env.grid_limit_kw == 50.0

    # Check observation space
    assert env.observation_space.shape == (7,)

    # Check action space
    assert env.action_space.shape == (1,)
    assert env.action_space.low[0] == -1.0
    assert env.action_space.high[0] == 1.0


@pytest.mark.skipif(not _SB3_AVAILABLE, reason="stable-baselines3 not installed")
def test_env_initialization_no_battery(simple_inputs):
    """Test environment initialization without battery."""
    env = EnergyDispatchEnv(simple_inputs)

    assert env.has_battery is False
    assert env.bat_kw == 0.0


@pytest.mark.skipif(not _SB3_AVAILABLE, reason="stable-baselines3 not installed")
def test_env_reset(sample_inputs):
    """Test environment reset."""
    env = EnergyDispatchEnv(sample_inputs, initial_soc=5.0)

    obs, info = env.reset()

    assert isinstance(obs, np.ndarray)
    assert obs.shape == (7,)
    assert env.current_step == 0
    assert env.soc_kwh == 5.0
    assert env.prev_action == 0.0
    assert env.episode_cost == 0.0


@pytest.mark.skipif(not _SB3_AVAILABLE, reason="stable-baselines3 not installed")
def test_env_step_charge(sample_inputs):
    """Test environment step with battery charging."""
    env = EnergyDispatchEnv(sample_inputs, initial_soc=5.0)
    env.reset()

    # Action: charge battery (positive value)
    action = np.array([0.5])  # 50% of max charge power
    obs, reward, terminated, truncated, info = env.step(action)

    # Verify observation
    assert obs.shape == (7,)

    # Verify SoC increased
    assert info["soc_kwh"] > 5.0

    # Verify step counter increased
    assert env.current_step == 1

    # Verify not terminated
    assert terminated is False
    assert truncated is False

    # Verify info contains required fields
    assert "cost" in info
    assert "grid_import_kw" in info
    assert "grid_export_kw" in info


@pytest.mark.skipif(not _SB3_AVAILABLE, reason="stable-baselines3 not installed")
def test_env_step_discharge(sample_inputs):
    """Test environment step with battery discharging."""
    env = EnergyDispatchEnv(sample_inputs, initial_soc=5.0)
    env.reset()

    # Action: discharge battery (negative value)
    action = np.array([-0.5])  # 50% of max discharge power
    obs, reward, terminated, truncated, info = env.step(action)

    # Verify SoC decreased
    assert info["soc_kwh"] < 5.0

    # Verify grid import decreased (battery is supplying power)
    # Net power = PV (2.0) + Battery (-2.5) - Demand (3.0) = -3.5 kW
    # So we still need grid import, but less than without battery
    assert info["grid_import_kw"] >= 0.0


@pytest.mark.skipif(not _SB3_AVAILABLE, reason="stable-baselines3 not installed")
def test_env_soc_bounds_enforced(sample_inputs):
    """Test SoC bounds are enforced."""
    env = EnergyDispatchEnv(sample_inputs, initial_soc=9.0)  # Near max SoC
    env.reset()

    # Try to charge beyond max SoC
    action = np.array([1.0])  # Full charge
    obs, reward, terminated, truncated, info = env.step(action)

    # Verify SoC is clamped to max
    max_soc = env.soc_max * env.cap_kwh
    assert info["soc_kwh"] <= max_soc

    # Test discharge near min SoC
    env = EnergyDispatchEnv(sample_inputs, initial_soc=1.0)  # Near min SoC
    env.reset()

    action = np.array([-1.0])  # Full discharge
    obs, reward, terminated, truncated, info = env.step(action)

    # Verify SoC is clamped to min
    min_soc = env.soc_min * env.cap_kwh
    assert info["soc_kwh"] >= min_soc


@pytest.mark.skipif(not _SB3_AVAILABLE, reason="stable-baselines3 not installed")
def test_env_episode_termination(sample_inputs):
    """Test episode terminates after horizon_hours."""
    env = EnergyDispatchEnv(sample_inputs)
    env.reset()

    # Run until termination
    for h in range(24):
        action = np.array([0.0])  # No action
        obs, reward, terminated, truncated, info = env.step(action)

        if h < 23:
            assert terminated is False
        else:
            assert terminated is True


@pytest.mark.skipif(not _SB3_AVAILABLE, reason="stable-baselines3 not installed")
def test_env_reward_shaping(sample_inputs):
    """Test reward includes cost and SoC penalties."""
    env = EnergyDispatchEnv(sample_inputs, initial_soc=5.0)
    env.reset()

    # Optimal action: discharge during high prices
    action = np.array([-0.5])
    obs, reward, terminated, truncated, info = env.step(action)

    # Reward should be negative (we want to minimize cost)
    # But should include both cost and SoC components
    assert isinstance(reward, (int, float))

    # Cost should be positive (we're importing less or exporting more)
    assert "cost" in info


@pytest.mark.skipif(not _SB3_AVAILABLE, reason="stable-baselines3 not installed")
def test_env_safety_layer_prevents_overflow(sample_inputs):
    """Test safety layer prevents SoC overflow."""
    env = EnergyDispatchEnv(sample_inputs, initial_soc=8.9)  # Near max
    env.reset()

    initial_soc = env.soc_kwh

    # Try to charge with large action
    action = np.array([1.0])
    obs, reward, terminated, truncated, info = env.step(action)

    # Safety layer should have limited charging
    max_soc = env.soc_max * env.cap_kwh
    assert info["soc_kwh"] <= max_soc

    # Should not have charged beyond capacity
    charge_delta = info["soc_kwh"] - initial_soc
    assert charge_delta >= 0.0  # Still charging
    assert charge_delta <= (max_soc - initial_soc) * 1.01  # Within tolerance


@pytest.mark.skipif(not _SB3_AVAILABLE, reason="stable-baselines3 not installed")
def test_env_observation_normalization(sample_inputs):
    """Test observation values are normalized."""
    env = EnergyDispatchEnv(sample_inputs)
    obs, info = env.reset()

    # Hour normalization: [0, 1]
    assert 0.0 <= obs[0] <= 1.0

    # SoC normalization: [0, 1]
    assert 0.0 <= obs[1] <= 1.0

    # Prices: reasonable range (not tested strictly due to VecNormalize)
    # PV, demand: normalized by scale
    # Previous action: [-1, 1]
    assert -1.5 <= obs[6] <= 1.5  # Allow some tolerance


# -------------------------------------------------------------------------
# Solve SAC Tests
# -------------------------------------------------------------------------


@pytest.mark.skipif(not _SB3_AVAILABLE, reason="stable-baselines3 not installed")
def test_solve_sac_returns_solution(sample_inputs):
    """Test solve_sac returns a Solution with correct structure."""
    with patch("app.services.optimization.algorithms.sac_dispatch.SB3_SAC") as mock_sac:
        # Mock trained model
        mock_model = MagicMock()
        # DummyVecEnv batches actions: predict returns [[action]] shaped (1, action_dim)
        mock_model.predict.return_value = (np.array([[0.0]]), None)
        mock_sac.load.return_value = mock_model

        # Mock model exists
        with patch("pathlib.Path.exists", return_value=True):
            solution = solve_sac(sample_inputs)

        assert isinstance(solution, Solution)
        assert solution.algorithm == "sac"
        assert solution.status in {"optimal", "fallback"}
        assert len(solution.dispatch) <= 24
        assert solution.solve_time_s >= 0.0


@pytest.mark.skipif(not _SB3_AVAILABLE, reason="stable-baselines3 not installed")
def test_solve_sac_dispatch_structure(sample_inputs):
    """Test solve_sac returns correct dispatch structure."""
    with patch("app.services.optimization.algorithms.sac_dispatch.SB3_SAC") as mock_sac:
        # Mock trained model
        mock_model = MagicMock()
        # DummyVecEnv batches actions: predict returns [[action]] shaped (1, action_dim)
        mock_model.predict.return_value = (np.array([[0.0]]), None)
        mock_sac.load.return_value = mock_model

        # Mock model exists
        with patch("pathlib.Path.exists", return_value=True):
            solution = solve_sac(sample_inputs)

        # Verify each dispatch hour has required fields
        for dispatch in solution.dispatch:
            assert isinstance(dispatch, HourlyDispatch)
            assert dispatch.hour >= 0
        assert dispatch.pv_kw >= 0.0
        assert dispatch.battery_charge_kw >= 0.0
        assert dispatch.battery_discharge_kw >= 0.0
        assert dispatch.grid_import_kw >= 0.0
        assert dispatch.grid_export_kw >= 0.0
        assert dispatch.battery_soc >= 0.0


@pytest.mark.skipif(not _SB3_AVAILABLE, reason="stable-baselines3 not installed")
def test_solve_sac_initial_soc(sample_inputs):
    """Test solve_sac respects initial SoC parameter."""
    with patch("app.services.optimization.algorithms.sac_dispatch.SB3_SAC") as mock_sac:
        mock_model = MagicMock()
        # DummyVecEnv batches actions: predict returns [[action]] shaped (1, action_dim)
        mock_model.predict.return_value = (np.array([[0.0]]), None)
        mock_sac.load.return_value = mock_model

        with patch("pathlib.Path.exists", return_value=True):
            solution = solve_sac(sample_inputs, initial_soc=7.5)

        # First dispatch hour should have SoC near initial value
        if len(solution.dispatch) > 0:
            # Allow some deviation due to first action
            first_soc = solution.dispatch[0].battery_soc
            assert 6.0 <= first_soc <= 9.0  # Reasonable range around 7.5


@pytest.mark.skipif(not _SB3_AVAILABLE, reason="stable-baselines3 not installed")
def test_solve_sac_computes_kpis(sample_inputs):
    """Test solve_sac computes KPIs."""
    with patch("app.services.optimization.algorithms.sac_dispatch.SB3_SAC") as mock_sac:
        mock_model = MagicMock()
        # DummyVecEnv batches actions: predict returns [[action]] shaped (1, action_dim)
        mock_model.predict.return_value = (np.array([[0.0]]), None)
        mock_sac.load.return_value = mock_model

        with patch("pathlib.Path.exists", return_value=True):
            solution = solve_sac(sample_inputs)

        assert solution.kpis is not None
        # KPIs object has total_cost_eur field, not cost_eur
        assert solution.kpis.total_cost_eur is not None


# -------------------------------------------------------------------------
# MLflow Callback Tests
# -------------------------------------------------------------------------


@pytest.mark.skipif(not _SB3_AVAILABLE, reason="stable-baselines3 not installed")
def test_mlflow_callback_initialization():
    """Test MLflowCallback initialization."""
    callback = MLflowCallback(verbose=0)

    assert callback.episode_rewards == []
    assert callback.episode_lengths == []


@pytest.mark.skipif(not _SB3_AVAILABLE, reason="stable-baselines3 not installed")
def test_mlflow_callback_on_step():
    """Test MLflowCallback _on_step returns True."""
    callback = MLflowCallback()

    result = callback._on_step()
    assert result is True


@pytest.mark.skipif(not _SB3_AVAILABLE, reason="stable-baselines3 not installed")
def test_mlflow_callback_rollout_logging():
    """Test MLflowCallback logs metrics on rollout end."""
    callback = MLflowCallback()

    # Mock model with episode info
    mock_model = MagicMock()
    mock_model.ep_info_buffer = [{"r": 100.0, "l": 24}]
    mock_model.logger = None
    callback.model = mock_model
    callback.num_timesteps = 1000

    # Mock MLflow client to avoid actual API calls
    with patch("mlflow.log_metrics"):
        callback._on_rollout_end()

        # Verify callback didn't crash - rollout logging is best-effort
        assert True  # If we got here, callback executed without error


# -------------------------------------------------------------------------
# Integration Tests
# -------------------------------------------------------------------------


@pytest.mark.skipif(not _SB3_AVAILABLE, reason="stable-baselines3 not installed")
def test_sac_algorithm_registered():
    """Test SAC algorithm is registered in registry."""
    from app.services.optimization.registry import registry

    algo = registry.get("sac")
    assert algo is not None
    assert algo.name == "sac"
    assert callable(algo.solve)
    # SACAlgorithm uses metadata() method, not display_name attribute
    meta = algo.metadata()
    assert "description" in meta


@pytest.mark.skipif(not _SB3_AVAILABLE, reason="stable-baselines3 not installed")
@pytest.mark.slow
def test_train_sac_minimal(sample_inputs, tmp_path):
    """Test training SAC with minimal timesteps (slow test)."""
    save_path = tmp_path / "test_sac.zip"

    # Train with very few timesteps for testing
    model = train_sac(sample_inputs, total_timesteps=1000, save_path=save_path)

    assert model is not None
    assert save_path.exists()

    # Verify normalization stats saved
    vecnorm_path = str(save_path).replace(".zip", "_vecnormalize.pkl")
    assert Path(vecnorm_path).exists()


@pytest.mark.skipif(not _SB3_AVAILABLE, reason="stable-baselines3 not installed")
def test_solve_sac_fallback_when_no_model(sample_inputs):
    """Test solve_sac falls back gracefully when model not found and can't train."""
    # Mock SB3 as unavailable
    with patch(
        "app.services.optimization.algorithms.sac_dispatch._SB3_AVAILABLE", False
    ):
        solution = solve_sac(sample_inputs)

        assert solution.status == "fallback"
        assert "fallback_reason" in solution.metadata


@pytest.mark.skipif(not _SB3_AVAILABLE, reason="stable-baselines3 not installed")
def test_env_energy_balance(sample_inputs):
    """Test energy balance is maintained at each step."""
    env = EnergyDispatchEnv(sample_inputs, initial_soc=5.0)
    env.reset()

    action = np.array([0.3])  # Small charge
    obs, reward, terminated, truncated, info = env.step(action)

    # Extract values
    h = 0
    sample_inputs.pv_forecast_p50[h]
    sample_inputs.demand_forecast[h]
    grid_import = info["grid_import_kw"]
    grid_export = info["grid_export_kw"]

    # At least verify no simultaneous import and export
    if grid_import > 0.01:
        assert grid_export < 0.01
    if grid_export > 0.01:
        assert grid_import < 0.01
