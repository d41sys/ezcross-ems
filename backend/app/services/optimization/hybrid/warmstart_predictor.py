"""XGBoost warm-start predictor for Hybrid MILP.

Phase 5: Use supervised learning to predict initial dispatch schedule,
then refine with MILP solver for near-optimal solutions in <30s.

Training data comes from SAC/PPO rollout trajectories (Phase 1-2).
"""

from __future__ import annotations

import importlib
import logging
import math
import numbers
import pickle
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

logger = logging.getLogger(__name__)

# Default model path
DEFAULT_MODEL_DIR = Path("models/warmstart")

_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")
_ACTION_NAMES = ("idle", "charge", "discharge")


def _clean_float(value: float, digits: int = 4) -> float:
    """Round a float and normalize ``-0.0`` to ``0.0``."""
    rounded = float(round(value, digits))
    return 0.0 if rounded == 0.0 else rounded


def _clean_power(value: float, max_power_kw: float) -> float:
    """Round a power like ``_clean_float`` without rounding it above ``max_power_kw``."""
    return min(_clean_float(value), max_power_kw)


def _validate_model_dir(model_dir: str | Path | None) -> Path:
    """Validate optional model directory path."""
    if model_dir is None:
        return DEFAULT_MODEL_DIR
    if not isinstance(model_dir, (str, Path)):
        raise ValueError(
            f"model_dir must be a str, Path, or None, got {type(model_dir).__name__}"
        )
    raw = str(model_dir)
    if _CONTROL_CHAR_RE.search(raw):
        raise ValueError("model_dir must not contain control characters")
    if not raw.strip():
        raise ValueError("model_dir must be a non-empty path")
    return Path(model_dir)


def _validate_finite_scalar(
    value: Any,
    field_name: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_min: bool = False,
) -> float:
    """Validate a finite numeric scalar (rejecting booleans, NaN, and ±Inf)."""
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        raise ValueError(
            f"{field_name} must be a finite number, got {type(value).__name__}"
        )
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{field_name} must be finite, got {value!r}")
    if min_value is not None:
        if strict_min and result <= min_value:
            raise ValueError(f"{field_name} must be > {min_value}, got {result}")
        if not strict_min and result < min_value:
            raise ValueError(f"{field_name} must be >= {min_value}, got {result}")
    if max_value is not None and result > max_value:
        raise ValueError(f"{field_name} must be <= {max_value}, got {result}")
    return 0.0 if result == 0.0 else result


def _validate_1d_array(
    values: Any,
    field_name: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
) -> NDArray[np.float64]:
    """Validate a non-empty 1-D array of finite non-bool numbers (defensive copy)."""
    if isinstance(values, (str, bytes, bytearray, Mapping)) or values is None:
        raise ValueError(
            f"{field_name} must be a 1-D numeric array, got {type(values).__name__}"
        )

    if isinstance(values, np.ndarray):
        if values.dtype == np.bool_:
            raise ValueError(f"{field_name} must not contain boolean values")
        if values.ndim != 1:
            raise ValueError(f"{field_name} must be 1-D, got {values.ndim}-D array")
        if values.dtype == object:
            for idx, item in enumerate(values.tolist()):
                if isinstance(item, bool) or not isinstance(item, numbers.Real):
                    raise ValueError(
                        f"{field_name}[{idx}] must be a finite number, "
                        f"got {type(item).__name__}"
                    )
        try:
            arr: NDArray[np.float64] = np.array(values, dtype=np.float64, copy=True)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{field_name} must contain numeric values") from exc
    elif isinstance(values, Sequence):
        cleaned: list[float] = []
        for idx, item in enumerate(values):
            cleaned.append(_validate_finite_scalar(item, f"{field_name}[{idx}]"))
        arr = np.array(cleaned, dtype=np.float64)
    else:
        raise ValueError(
            f"{field_name} must be a 1-D numeric array, got {type(values).__name__}"
        )

    if arr.size == 0:
        raise ValueError(f"{field_name} must not be empty")
    if not np.all(np.isfinite(arr)):
        raise ValueError(f"{field_name} must contain only finite values")
    if min_value is not None and bool(np.any(arr < min_value)):
        raise ValueError(f"{field_name} values must be >= {min_value}")
    if max_value is not None and bool(np.any(arr > max_value)):
        raise ValueError(f"{field_name} values must be <= {max_value}")
    return arr


def _validate_prediction_vector(
    raw: Any, field_name: str, expected_len: int
) -> NDArray[np.float64]:
    """Validate an ML model prediction output vector."""
    arr = _validate_1d_array(raw, field_name)
    if arr.shape[0] != expected_len:
        raise ValueError(
            f"{field_name} length must equal {expected_len}, got {arr.shape[0]}"
        )
    return arr


class XGBoostWarmStart:
    """XGBoost-based warm-start predictor for MILP optimization.

    Predicts initial battery dispatch schedule (charge/discharge/idle)
    based on price, SOC, PV generation, and demand profiles.
    Uses a classifier for discrete actions and regressors for power levels.
    """

    def __init__(self, model_dir: str | Path | None = None) -> None:
        """Initialize warm-start predictor.

        Args:
            model_dir: Directory containing saved XGBoost models
        """
        self.model_dir: Path = _validate_model_dir(model_dir)
        self.action_classifier: Any = None  # XGBClassifier for action type
        self.charge_regressor: Any = None  # XGBRegressor for charge power
        self.discharge_regressor: Any = None  # XGBRegressor for discharge power
        self._loaded: bool = False

    def load(self) -> bool:
        """Load saved models from disk.

        Returns:
            True if all models loaded successfully, False otherwise
        """
        try:
            importlib.import_module("xgboost")

            classifier_path = self.model_dir / "action_classifier.pkl"
            charge_path = self.model_dir / "charge_regressor.pkl"
            discharge_path = self.model_dir / "discharge_regressor.pkl"

            if not all(
                p.is_file() for p in (classifier_path, charge_path, discharge_path)
            ):
                logger.warning("Warm-start model files not found in %s", self.model_dir)
                self._reset_models()
                return False

            with open(classifier_path, "rb") as f:
                action_classifier = pickle.load(f)
            with open(charge_path, "rb") as f:
                charge_regressor = pickle.load(f)
            with open(discharge_path, "rb") as f:
                discharge_regressor = pickle.load(f)

            for model_name, model in (
                ("action_classifier", action_classifier),
                ("charge_regressor", charge_regressor),
                ("discharge_regressor", discharge_regressor),
            ):
                if not callable(getattr(model, "predict", None)):
                    raise ValueError(f"Loaded {model_name} has no callable predict()")

            self.action_classifier = action_classifier
            self.charge_regressor = charge_regressor
            self.discharge_regressor = discharge_regressor
            self._loaded = True
            logger.info("Loaded warm-start models from %s", self.model_dir)
            return True
        except ImportError:
            logger.warning("XGBoost not installed, warm-start unavailable")
            self._reset_models()
            return False
        except Exception as e:
            logger.error("Failed to load warm-start models: %s", e)
            self._reset_models()
            return False

    def _reset_models(self) -> None:
        self.action_classifier = None
        self.charge_regressor = None
        self.discharge_regressor = None
        self._loaded = False

    def predict_actions(
        self,
        prices: NDArray[Any] | Sequence[float],
        soc: NDArray[Any] | Sequence[float],
        pv: NDArray[Any] | Sequence[float],
        demand: NDArray[Any] | Sequence[float],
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
        valid_soc_min = _validate_finite_scalar(
            soc_min, "soc_min", min_value=0.0, max_value=1.0
        )
        valid_soc_max = _validate_finite_scalar(
            soc_max, "soc_max", min_value=0.0, max_value=1.0
        )
        if valid_soc_min > valid_soc_max:
            raise ValueError(
                f"soc_min ({valid_soc_min}) must be <= soc_max ({valid_soc_max})"
            )
        valid_capacity = _validate_finite_scalar(
            capacity_kwh, "capacity_kwh", min_value=0.0, strict_min=True
        )
        valid_max_power = _validate_finite_scalar(
            max_power_kw, "max_power_kw", min_value=0.0, strict_min=True
        )

        prices_arr = _validate_1d_array(prices, "prices")
        soc_arr = _validate_1d_array(soc, "soc", min_value=0.0, max_value=1.0)
        pv_arr = _validate_1d_array(pv, "pv", min_value=0.0)
        demand_arr = _validate_1d_array(demand, "demand", min_value=0.0)

        horizon = prices_arr.shape[0]
        if not (soc_arr.shape[0] == pv_arr.shape[0] == demand_arr.shape[0] == horizon):
            raise ValueError(
                "Input arrays must have identical lengths: "
                f"prices={horizon}, soc={soc_arr.shape[0]}, "
                f"pv={pv_arr.shape[0]}, demand={demand_arr.shape[0]}"
            )

        if (
            not self._loaded
            or self.action_classifier is None
            or self.charge_regressor is None
            or self.discharge_regressor is None
        ):
            return self._rule_based_warmstart(
                prices_arr,
                soc_arr,
                pv_arr,
                demand_arr,
                valid_soc_min,
                valid_soc_max,
                valid_capacity,
                valid_max_power,
            )

        # Build feature matrix
        features = self._build_features(prices_arr, soc_arr, pv_arr, demand_arr)

        # Predict actions (0=idle, 1=charge, 2=discharge) and validate strictly
        actions_raw = _validate_prediction_vector(
            self.action_classifier.predict(features),
            "action_classifier.predict",
            horizon,
        )
        charge_raw = _validate_prediction_vector(
            self.charge_regressor.predict(features),
            "charge_regressor.predict",
            horizon,
        )
        discharge_raw = _validate_prediction_vector(
            self.discharge_regressor.predict(features),
            "discharge_regressor.predict",
            horizon,
        )

        # Clamp predicted power levels to physical limits [0, max_power_kw]
        charge_power = np.clip(charge_raw, 0.0, valid_max_power)
        discharge_power = np.clip(discharge_raw, 0.0, valid_max_power)

        # Enforce SOC constraints
        dispatch: list[dict[str, Any]] = []
        for t in range(horizon):
            soc_t = float(np.clip(soc_arr[t], valid_soc_min, valid_soc_max))
            action_val = float(actions_raw[t])
            if not action_val.is_integer() or int(action_val) not in (0, 1, 2):
                raise ValueError(
                    f"action_classifier.predict[{t}] must be 0, 1, or 2, "
                    f"got {action_val!r}"
                )
            action = int(action_val)

            # Can't charge at max SOC or discharge at min SOC
            if (action == 1 and soc_t >= valid_soc_max) or (
                action == 2 and soc_t <= valid_soc_min
            ):
                action = 0

            # Clip power by SOC headroom constraints
            if action == 1:
                max_charge = min(
                    valid_max_power,
                    max(0.0, (valid_soc_max - soc_t) * valid_capacity),
                )
                charge_kw = min(float(charge_power[t]), max_charge)
                discharge_kw = 0.0
                if charge_kw <= 0.0:
                    action = 0
            elif action == 2:
                max_discharge = min(
                    valid_max_power,
                    max(0.0, (soc_t - valid_soc_min) * valid_capacity),
                )
                discharge_kw = min(float(discharge_power[t]), max_discharge)
                charge_kw = 0.0
                if discharge_kw <= 0.0:
                    action = 0
            else:
                charge_kw = 0.0
                discharge_kw = 0.0

            dispatch.append(
                {
                    "action": _ACTION_NAMES[action],
                    "charge_kw": _clean_power(charge_kw, valid_max_power),
                    "discharge_kw": _clean_power(discharge_kw, valid_max_power),
                    "soc": _clean_float(soc_t),
                }
            )

        return dispatch

    def _build_features(
        self,
        prices: NDArray[np.float64],
        soc: NDArray[np.float64],
        pv: NDArray[np.float64],
        demand: NDArray[np.float64],
    ) -> NDArray[np.float64]:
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
        avg_price = float(np.mean(prices))

        features: NDArray[np.float64] = np.zeros((T, 8), dtype=np.float64)
        features[:, 0] = prices
        features[:, 1] = soc
        features[:, 2] = pv
        features[:, 3] = demand
        features[:, 4] = prices - avg_price  # Price deviation

        # PV/demand ratio without divide-by-zero RuntimeWarning
        features[:, 5] = np.divide(
            pv,
            demand,
            out=np.zeros(T, dtype=np.float64),
            where=demand > 0.0,
        )

        # Time of day encoding (cyclical)
        hours = np.arange(T, dtype=np.float64) % 24.0
        features[:, 6] = np.sin(2.0 * np.pi * hours / 24.0)
        features[:, 7] = np.cos(2.0 * np.pi * hours / 24.0)

        return features

    def _rule_based_warmstart(
        self,
        prices: NDArray[np.float64],
        soc: NDArray[np.float64],
        pv: NDArray[np.float64],
        demand: NDArray[np.float64],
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
        avg_price = float(np.mean(prices))
        price_std = float(np.std(prices)) if len(prices) > 1 else 0.0
        # Adaptive thresholds: use relative deviation when prices vary.
        # For uniform prices (including zero or negative prices), use a symmetric
        # positive margin around avg_price so the battery idles cleanly.
        if price_std > 1e-6:
            low_price_threshold = avg_price - 0.5 * price_std
            high_price_threshold = avg_price + 0.5 * price_std
        else:
            margin = max(abs(avg_price) * 0.01, 1e-6)
            low_price_threshold = avg_price - margin
            high_price_threshold = avg_price + margin

        dispatch: list[dict[str, Any]] = []
        for t in range(len(prices)):
            price = float(prices[t])
            soc_t = float(np.clip(soc[t], soc_min, soc_max))

            # Discharge first if price is high (more valuable action)
            if price >= high_price_threshold and soc_t > soc_min + 1e-6:
                discharge_kw = min(
                    max_power_kw, max(0.0, (soc_t - soc_min) * capacity_kwh)
                )
                charge_kw = 0.0
                action = "discharge"
            # Charge if price is low and SOC has room
            elif price <= low_price_threshold and soc_t < soc_max - 1e-6:
                charge_kw = min(
                    max_power_kw, max(0.0, (soc_max - soc_t) * capacity_kwh)
                )
                discharge_kw = 0.0
                action = "charge"
            else:
                charge_kw = 0.0
                discharge_kw = 0.0
                action = "idle"

            dispatch.append(
                {
                    "action": action,
                    "charge_kw": _clean_power(charge_kw, max_power_kw),
                    "discharge_kw": _clean_power(discharge_kw, max_power_kw),
                    "soc": _clean_float(soc_t),
                }
            )

        return dispatch


def get_warmstart_predictor(model_dir: str | Path | None = None) -> XGBoostWarmStart:
    """Get a warm-start predictor, loading models if available."""
    predictor = XGBoostWarmStart(model_dir)
    predictor.load()
    return predictor
