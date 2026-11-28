"""Tests for SHAP explainer service.

Phase 1: Unit tests for SHAP computation and caching.
"""

from unittest.mock import AsyncMock, Mock, patch

import numpy as np
import pytest

from app.services.cache_service import CacheService
from app.services.optimization.schemas import (
    HourlyDispatch,
    ProblemInputs,
    Solution,
    TariffSchedule,
)
from app.services.shap_explainer import ShapExplainerService


@pytest.fixture
def mock_cache_service():
    """Mock cache service for testing."""
    cache = Mock(spec=CacheService)
    cache.get_shap_explanation = AsyncMock(return_value=None)
    cache.set_shap_explanation = AsyncMock(return_value=True)
    return cache


@pytest.fixture
def sample_inputs():
    """Sample problem inputs for testing."""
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


@pytest.fixture
def sample_solution():
    """Sample solution for testing."""
    from app.services.optimization.schemas import KPIs

    dispatch = [
        HourlyDispatch(
            hour=h,
            pv_kw=2.0,
            battery_charge_kw=0.0,
            battery_discharge_kw=0.0,
            grid_import_kw=1.0,
            grid_export_kw=0.0,
            battery_soc=5.0,
        )
        for h in range(24)
    ]

    return Solution(
        algorithm="sac",
        status="optimal",
        dispatch=dispatch,
        kpis=KPIs(
            total_cost_eur=10.0,
            grid_import_kwh=24.0,
            grid_export_kwh=0.0,
            self_consumption_pct=50.0,
            self_sufficiency_pct=50.0,
            peak_import_kw=1.0,
        ),
        solve_time_s=0.5,
    )


@pytest.mark.asyncio
async def test_compute_state_hash(mock_cache_service, sample_inputs):
    """Test state hash computation for caching."""
    service = ShapExplainerService(mock_cache_service)

    hash1 = service._compute_state_hash(sample_inputs, hour=0)
    hash2 = service._compute_state_hash(sample_inputs, hour=0)
    hash3 = service._compute_state_hash(sample_inputs, hour=1)

    # Same inputs and hour should produce same hash
    assert hash1 == hash2

    # Different hour should produce different hash
    assert hash1 != hash3

    # Hash should be 16 characters (8 bytes hex)
    assert len(hash1) == 16


@pytest.mark.asyncio
async def test_extract_observation(mock_cache_service, sample_inputs, sample_solution):
    """Test observation extraction for RL environment."""
    service = ShapExplainerService(mock_cache_service)

    obs = service._extract_observation(sample_inputs, soc_kwh=5.0, hour=0)

    # Should return normalized observation vector
    assert isinstance(obs, np.ndarray)
    assert obs.shape == (5,)  # [hour, pv, demand, soc, price]

    # Values should be clipped to [-3, 3]
    assert np.all(obs >= -3.0)
    assert np.all(obs <= 3.0)


@pytest.mark.asyncio
async def test_aggregate_temporal(mock_cache_service):
    """Test temporal aggregation of SHAP values."""
    from app.services.shap_explainer import HourlyShapExplanation

    service = ShapExplainerService(mock_cache_service)

    # Create sample HourlyShapExplanation instances
    explanations = []
    for h in range(24):
        explanations.append(
            HourlyShapExplanation(
                algorithm="sac",
                hour=h,
                feature_names=["hour", "pv_kw", "demand_kw", "soc", "price"],
                feature_values=[float(h), 2.0, 3.0, 0.5, 0.15],
                shap_values=[0.1, 0.3, -0.2, 0.4, -0.5],
                base_value=0.0,
            )
        )

    aggregated = service.aggregate_temporal(explanations, period="daily")

    # Should return dict of feature → mean absolute SHAP value
    assert "price" in aggregated
    assert "soc" in aggregated
    assert "pv_kw" in aggregated

    # Price has highest absolute importance in sample data
    assert aggregated["price"] == pytest.approx(0.5, abs=0.01)


@pytest.mark.asyncio
async def test_get_top_features(mock_cache_service):
    """Test top feature extraction."""
    from app.services.shap_explainer import HourlyShapExplanation

    service = ShapExplainerService(mock_cache_service)

    # Create sample HourlyShapExplanation instance
    exp = HourlyShapExplanation(
        algorithm="sac",
        hour=0,
        feature_names=["hour", "pv_kw", "demand_kw", "soc", "price"],
        feature_values=[0.0, 2.0, 3.0, 0.5, 0.15],
        shap_values=[0.1, 0.3, -0.2, 0.4, -0.5],
        base_value=0.0,
    )
    explanations = [exp]

    top_features = service.get_top_features(explanations, top_k=3)

    # Should return top 3 features sorted by absolute importance
    assert len(top_features) == 3
    assert top_features[0][0] == "price"  # Highest importance
    assert top_features[1][0] == "soc"
    assert top_features[2][0] == "pv_kw"


@pytest.mark.asyncio
async def test_cache_hit(mock_cache_service, sample_inputs, sample_solution):
    """Test SHAP computation uses cache when available."""
    service = ShapExplainerService(mock_cache_service)

    # Set up cache hit
    cached_data = {
        "feature_values": [0.0, 2.0, 3.0, 0.5, 0.15],
        "shap_values": [0.1, 0.3, -0.2, 0.4, -0.5],
        "base_value": 0.0,
    }
    mock_cache_service.get_shap_explanation = AsyncMock(return_value=cached_data)

    # Mock SAC model
    mock_model = Mock()

    explanation = await service.explain_hour(
        model=mock_model,
        inputs=sample_inputs,
        solution=sample_solution,
        hour=0,
        use_cache=True,
    )

    # Should use cached values
    assert explanation.shap_values == cached_data["shap_values"]
    assert explanation.base_value == cached_data["base_value"]

    # Should have called cache.get_shap_explanation
    mock_cache_service.get_shap_explanation.assert_called_once()


@pytest.mark.asyncio
async def test_cache_miss_stores_result(
    mock_cache_service, sample_inputs, sample_solution
):
    """Test SHAP computation stores result in cache on cache miss."""
    service = ShapExplainerService(mock_cache_service)

    # Set up cache miss
    mock_cache_service.get_shap_explanation = AsyncMock(return_value=None)
    mock_cache_service.set_shap_explanation = AsyncMock(return_value=True)

    # Mock SAC model and SHAP computation
    # DeepExplainer requires TensorFlow which may not be installed,
    # so mock it to raise an error to trigger the KernelExplainer fallback
    with (
        patch(
            "app.services.shap_explainer.shap.DeepExplainer",
            side_effect=ValueError("No TensorFlow"),
        ),
        patch(
            "app.services.shap_explainer.shap.KernelExplainer"
        ) as mock_explainer_class,
    ):
        mock_explainer = Mock()
        mock_explainer.shap_values = Mock(
            return_value=np.array([[0.1, 0.3, -0.2, 0.4, -0.5]])
        )
        mock_explainer.expected_value = 0.0
        mock_explainer_class.return_value = mock_explainer

        mock_model = Mock()
        mock_model.predict = Mock(return_value=(np.array([0.5]), None))

        await service.explain_hour(
            model=mock_model,
            inputs=sample_inputs,
            solution=sample_solution,
            hour=0,
            use_cache=True,
        )

        # Should have called cache.set_shap_explanation to store result
        mock_cache_service.set_shap_explanation.assert_called_once()

        # Verify stored data structure
        call_args = mock_cache_service.set_shap_explanation.call_args
        cache_key = call_args[0][0]
        cache_data = call_args[0][1]

        assert len(cache_key) == 16  # state hash is 16 chars
        assert "feature_values" in cache_data
        assert "shap_values" in cache_data
        assert "base_value" in cache_data
