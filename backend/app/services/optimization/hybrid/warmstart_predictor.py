"""XGBoost warm-start predictor for Hybrid MILP.

Phase 5: Use supervised learning to predict initial dispatch schedule,
then refine with MILP solver for near-optimal solutions in <30s.

Training data comes from SAC/PPO rollout trajectories (Phase 1-2).
"""

from __future__ import annotations

import logging
import pickle
from pathlib import Path
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)

# Default model path
DEFAULT_MODEL_DIR = Path("models/warmstart")


class XGBoostWarmStart:
    """XGBoost-based warm-start predictor for MILP optimization.

    Predicts initial battery dispatch schedule (charge/discharge/idle)
    based on price, SOC, PV generation, and demand profiles.
    Uses a classifier for discrete actions and regressors for power levels.
    """

    def __init__(self, model_dir: str | Path | None = None):
        """Initialize warm-start predictor.

        Args:
            model_dir: Directory containing saved XGBoost models
        """
        self.model_dir = Path(model_dir) if model_dir else DEFAULT_MODEL_DIR
        self.action_classifier = None  # XGBClassifier for action type
        self.charge_regressor = None  # XGBRegressor for charge power
        self.discharge_regressor = None  # XGBRegressor for discharge power
        self._loaded = False

    def load(self) -> bool:
        """Load saved models from disk.

        Returns:
            True if all models loaded successfully, False otherwise
        """
        try:
            import xgboost as xgb  # noqa: F401

            classifier_path = self.model_dir / "action_classifier.pkl"
            charge_path = self.model_dir / "charge_regressor.pkl"
            discharge_path = self.model_dir / "discharge_regressor.pkl"

            if all(p.exists() for p in [classifier_path, charge_path, discharge_path]):
                with open(classifier_path, "rb") as f:
                    self.action_classifier = pickle.load(f)
                with open(charge_path, "rb") as f:
                    self.charge_regressor = pickle.load(f)
                with open(discharge_path, "rb") as f:
                    self.discharge_regressor = pickle.load(f)
                self._loaded = True
                logger.info("Loaded warm-start models from %s", self.model_dir)
                return True
            else:
                logger.warning("Warm-start model files not found in %s", self.model_dir)
                return False
        except ImportError:
            logger.warning("XGBoost not installed, warm-start unavailable")
            return False
        except Exception as e:
            logger.error("Failed to load warm-start models: %s", e)
            return False

    def predict_actions(
        self,
        prices: np.ndarray,
        soc: np.ndarray,
        pv: np.ndarray,
        demand: np.ndarray,
        soc_min: float = 0.1,
        soc_max: float = 0.9,
        capacity_kwh: float = 10.0,
        max_power_kw: float = 5.0,
    ) -> list[dict[str, Any]]:
        """Predict battery dispatch schedule for optimization horizon.

        Args:
            prices: Hourly electricity prices (EUR/kWh), shape (T,)
            soc: State of charge trajectory, shape (T,)
            pv: PV generation forecast, shape (T,)
            demand: Demand forecast, shape (T,)
            soc_min: Minimum SOC constraint
            soc_max: Maximum SOC constraint
            capacity_kwh: Battery capacity in kWh
            max_power_kw: Maximum charge/discharge power

        Returns:
            List of hourly dispatch predictions with action, charge_kw, discharge_kw
        """
        if not self._loaded:
            # Fallback: simple rule-based warm-start
            return self._rule_based_warmstart(
                prices, soc, pv, demand, soc_min, soc_max, capacity_kwh, max_power_kw
            )

        # Build feature matrix
        features = self._build_features(prices, soc, pv, demand)

        # Predict actions (0=idle, 1=charge, 2=discharge)
        if self.action_classifier is not None:
            actions = self.action_classifier.predict(features)
        else:
            # Should not reach here due to _loaded check, but mypy needs this
            return self._rule_based_warmstart(
                prices, soc, pv, demand, soc_min, soc_max, capacity_kwh, max_power_kw
            )

        # Predict power levels for charge/discharge actions
        if self.charge_regressor is not None and self.discharge_regressor is not None:
            charge_power = np.maximum(0, self.charge_regressor.predict(features))
            discharge_power = np.maximum(0, self.discharge_regressor.predict(features))
        else:
            # Should not reach here, but provide safe fallback
            return self._rule_based_warmstart(
                prices, soc, pv, demand, soc_min, soc_max, capacity_kwh, max_power_kw
            )

        # Clip to physical limits
        charge_power = np.clip(charge_power, 0, max_power_kw)
        discharge_power = np.clip(discharge_power, 0, max_power_kw)

        # Enforce SOC constraints
        dispatch = []
        for t in range(len(prices)):
            soc_t = soc[t]
            action = int(actions[t])

            # Check SOC limits
            # Can't charge at max SOC or discharge at min SOC
            if (action == 1 and soc_t >= soc_max) or (action == 2 and soc_t <= soc_min):
                action = 0

            # Clip power by SOC constraints
            if action == 1:
                max_charge = min(max_power_kw, (soc_max - soc_t) * capacity_kwh)
                charge_kw = min(charge_power[t], max_charge)
                discharge_kw = 0.0
            elif action == 2:
                max_discharge = min(max_power_kw, (soc_t - soc_min) * capacity_kwh)
                discharge_kw = min(discharge_power[t], max_discharge)
                charge_kw = 0.0
            else:
                charge_kw = 0.0
                discharge_kw = 0.0

            dispatch.append(
                {
                    "action": ["idle", "charge", "discharge"][action],
                    "charge_kw": round(charge_kw, 4),
                    "discharge_kw": round(discharge_kw, 4),
                    "soc": round(soc_t, 4),
                }
            )

        return dispatch

    def _build_features(
        self,
        prices: np.ndarray,
        soc: np.ndarray,
        pv: np.ndarray,
        demand: np.ndarray,
    ) -> np.ndarray:
        """Build feature matrix for XGBoost prediction.

        Features:
        - Current price
        - Current SOC
        - Current PV generation
        - Current demand
        - Price relative to average
        - PV/demand ratio
        - Time of day (sin/cos encoding)
        """
        T = len(prices)
        avg_price = np.mean(prices)

        features = np.zeros((T, 8))
        features[:, 0] = prices
        features[:, 1] = soc
        features[:, 2] = pv
        features[:, 3] = demand
        features[:, 4] = prices - avg_price  # Price deviation

        # PV/demand ratio (handle division by zero)
        features[:, 5] = np.where(demand > 0, pv / demand, 0.0)

        # Time of day encoding (cyclical)
        hours = np.arange(T) % 24
        features[:, 6] = np.sin(2 * np.pi * hours / 24)
        features[:, 7] = np.cos(2 * np.pi * hours / 24)

        return features

    def _rule_based_warmstart(
        self,
        prices: np.ndarray,
        soc: np.ndarray,
        pv: np.ndarray,
        demand: np.ndarray,
        soc_min: float,
        soc_max: float,
        capacity_kwh: float,
        max_power_kw: float,
    ) -> list[dict[str, Any]]:
        """Rule-based fallback for warm-start when XGBoost is unavailable.

        Simple greedy heuristic:
        - Charge when price < average AND SOC < max
        - Discharge when price > average AND SOC > min
        - Idle otherwise
        """
        avg_price = np.mean(prices)
        price_std = np.std(prices) if len(prices) > 1 else 0.0
        # Adaptive thresholds: use relative deviation when prices vary
        if price_std > 1e-6:
            low_price_threshold = avg_price - 0.5 * price_std
            high_price_threshold = avg_price + 0.5 * price_std
        else:
            # Uniform prices: use absolute heuristic thresholds
            # Typical EU electricity: 0.10-0.35 EUR/kWh
            low_price_threshold = avg_price * 0.99  # marginally below avg
            high_price_threshold = avg_price * 1.01  # marginally above avg

        dispatch = []
        for t in range(len(prices)):
            price = prices[t]
            soc_t = soc[t]

            # Discharge first if price is high (more valuable action)
            if price >= high_price_threshold and soc_t > soc_min + 1e-6:
                max_discharge = min(max_power_kw, (soc_t - soc_min) * capacity_kwh)
                discharge_kw = min(max_power_kw, max_discharge)
                action = "discharge"
            # Charge if price is low and SOC has room
            elif price <= low_price_threshold and soc_t < soc_max - 1e-6:
                max_charge = min(max_power_kw, (soc_max - soc_t) * capacity_kwh)
                charge_kw = min(max_power_kw, max_charge)
                action = "charge"
            else:
                charge_kw = 0.0
                discharge_kw = 0.0
                action = "idle"

            dispatch.append(
                {
                    "action": action,
                    "charge_kw": round(charge_kw if action == "charge" else 0.0, 4),
                    "discharge_kw": round(
                        discharge_kw if action == "discharge" else 0.0, 4
                    ),
                    "soc": round(soc_t, 4),
                }
            )

        return dispatch


def get_warmstart_predictor(model_dir: str | None = None) -> XGBoostWarmStart:
    """Get a warm-start predictor, loading models if available."""
    predictor = XGBoostWarmStart(model_dir)
    predictor.load()
    return predictor
