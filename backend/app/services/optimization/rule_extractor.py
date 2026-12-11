"""Rule extraction from trained RL policies using Decision Trees.

Phase 5: Distill complex RL policies into human-readable IF-THEN rules.
Supports both SAC and PPO trained policies.

Features extracted:
- Price (current hour)
- State of Charge (SOC)
- PV generation
- Demand
- Grid price threshold

Rules format:
- IF price > 0.25 AND soc > 0.8 THEN action = discharge
- IF price < 0.15 AND soc < 0.3 THEN action = charge
"""

from __future__ import annotations

import logging
import math
import numbers
from collections.abc import Callable
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)

# Maximum depth for interpretability
MAX_TREE_DEPTH = 5

# Feature names for rule extraction
FEATURE_NAMES = [
    "price",
    "soc",
    "pv_generation",
    "demand",
    "grid_price_threshold",
]

_VALID_FEATURE_NAMES = frozenset(FEATURE_NAMES)

_DEFAULT_STATE_BOUNDS: dict[str, tuple[float, float]] = {
    "price": (0.0, 1.0),
    "soc": (0.0, 1.0),
    "pv_generation": (0.0, 20.0),
    "demand": (0.0, 50.0),
    "grid_price_threshold": (0.1, 0.5),
}


def _validate_positive_int(value: Any, name: str) -> int:
    """Validate that value is a non-boolean integer >= 1."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name} must be an integer >= 1, got {value!r}")
    return value


def _validate_finite_float(value: Any, name: str) -> float:
    """Validate that value is a finite non-boolean real number."""
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        raise ValueError(f"{name} must be a finite number, got {type(value).__name__}")
    fval = float(value)
    if not math.isfinite(fval):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return fval


def _validate_state_bounds(
    state_bounds: dict[str, tuple[float, float]],
) -> dict[str, tuple[float, float]]:
    """Validate state_bounds maps known feature names to finite (low, high) pairs."""
    if not isinstance(state_bounds, dict) or not state_bounds:
        raise ValueError("state_bounds must be a non-empty dictionary")

    validated: dict[str, tuple[float, float]] = {}
    for feature_name, bounds in state_bounds.items():
        if (
            not isinstance(feature_name, str)
            or feature_name not in _VALID_FEATURE_NAMES
        ):
            raise ValueError(
                f"Unknown feature in state_bounds: {feature_name!r}; "
                f"expected one of {FEATURE_NAMES}"
            )
        if (
            isinstance(bounds, (str, bytes))
            or not isinstance(bounds, (tuple, list))
            or len(bounds) != 2
        ):
            raise ValueError(
                f"state_bounds[{feature_name!r}] must be a (low, high) pair"
            )
        low = _validate_finite_float(bounds[0], f"state_bounds[{feature_name!r}][0]")
        high = _validate_finite_float(bounds[1], f"state_bounds[{feature_name!r}][1]")
        if low >= high:
            raise ValueError(
                f"state_bounds[{feature_name!r}] requires low < high, "
                f"got ({low}, {high})"
            )
        if not math.isfinite(high - low):
            raise ValueError(
                f"state_bounds[{feature_name!r}] span overflows finite float"
            )
        validated[feature_name] = (low, high)
    return validated


def _validate_rules(rules: Any) -> list[dict[str, Any]]:
    """Validate externally supplied rule dicts before formatting."""
    if not isinstance(rules, list):
        raise ValueError("rules must be a list of rule dicts")

    validated: list[dict[str, Any]] = []
    for idx, rule in enumerate(rules):
        if not isinstance(rule, dict):
            raise ValueError(f"rules[{idx}] must be a dict")
        for key in ("conditions", "action", "confidence", "samples"):
            if key not in rule:
                raise ValueError(f"rules[{idx}] is missing required key {key!r}")
        conditions = rule["conditions"]
        if not isinstance(conditions, list):
            raise ValueError(f"rules[{idx}]['conditions'] must be a list")
        for c_idx, cond in enumerate(conditions):
            if not isinstance(cond, dict):
                raise ValueError(f"rules[{idx}]['conditions'][{c_idx}] must be a dict")
            for c_key in ("feature", "operator", "value"):
                if c_key not in cond:
                    raise ValueError(
                        f"rules[{idx}]['conditions'][{c_idx}] missing key {c_key!r}"
                    )
            _validate_finite_float(
                cond["value"], f"rules[{idx}]['conditions'][{c_idx}]['value']"
            )
        if not isinstance(rule["action"], str):
            raise ValueError(f"rules[{idx}]['action'] must be a string")
        _validate_finite_float(rule["confidence"], f"rules[{idx}]['confidence']")
        samples = rule["samples"]
        if isinstance(samples, bool) or not isinstance(samples, int) or samples < 0:
            raise ValueError(
                f"rules[{idx}]['samples'] must be an integer >= 0, got {samples!r}"
            )
        validated.append(rule)
    return validated


class RuleExtractor:
    """Extract interpretable rules from trained RL policies.

    Uses Decision Tree approximation to distill complex policies
    into human-readable IF-THEN rules.
    """

    def __init__(self, max_depth: int = MAX_TREE_DEPTH):
        """Initialize rule extractor.

        Args:
            max_depth: Maximum tree depth for readability (default 5)

        Raises:
            ValueError: If max_depth is not an integer >= 1.
        """
        self.max_depth = _validate_positive_int(max_depth, "max_depth")
        self._tree: Any = None
        self._fidelity_score = 0.0
        self._action_labels = {0: "idle", 1: "charge", 2: "discharge"}
        self._feature_names: list[str] = list(FEATURE_NAMES)

    def fit_from_policy(
        self,
        policy_fn: Callable[[np.ndarray], int],
        n_samples: int = 10000,
        state_bounds: dict[str, tuple[float, float]] | None = None,
    ) -> float:
        """Fit a decision tree to approximate the RL policy.

        Args:
            policy_fn: Function that takes state vector and returns action
            n_samples: Number of random samples for training
            state_bounds: Dictionary of feature name -> (min, max) bounds

        Returns:
            Fidelity score (agreement ratio between tree and policy)

        Raises:
            ValueError: If policy_fn is not callable, n_samples < 1,
                state_bounds is malformed, or policy_fn returns non-integer actions.
        """
        if not callable(policy_fn):
            raise ValueError("policy_fn must be callable")
        validated_samples = _validate_positive_int(n_samples, "n_samples")

        validated_bounds = (
            dict(_DEFAULT_STATE_BOUNDS)
            if state_bounds is None
            else _validate_state_bounds(state_bounds)
        )

        try:
            from sklearn.tree import (
                DecisionTreeClassifier,
            )
        except ImportError:
            raise ImportError(
                "scikit-learn is required for rule extraction. "
                "Install with: pip install scikit-learn"
            )

        # Generate random samples
        X = np.random.uniform(
            low=[bounds[0] for bounds in validated_bounds.values()],
            high=[bounds[1] for bounds in validated_bounds.values()],
            size=(validated_samples, len(validated_bounds)),
        )

        # Get and validate policy actions
        actions: list[int] = []
        for x in X:
            action = policy_fn(x)
            if isinstance(action, bool) or not isinstance(action, (int, np.integer)):
                raise ValueError(
                    "policy_fn must return an integer action, "
                    f"got {type(action).__name__}"
                )
            actions.append(int(action))
        y = np.array(actions, dtype=int)

        # Fit decision tree
        tree = DecisionTreeClassifier(
            max_depth=self.max_depth,
            random_state=42,
            min_samples_leaf=50,
        )
        tree.fit(X, y)

        # Calculate fidelity score
        y_pred = tree.predict(X)
        fidelity = float(np.mean(y_pred == y))

        self._tree = tree
        self._feature_names = list(validated_bounds.keys())
        self._fidelity_score = fidelity

        logger.info(
            "Rule extraction complete: max_depth=%d fidelity=%.3f samples=%d",
            self.max_depth,
            self._fidelity_score,
            validated_samples,
        )

        return self._fidelity_score

    def extract_rules(self) -> list[dict[str, Any]]:
        """Extract human-readable rules from fitted decision tree.

        Returns:
            List of rules, each with conditions and action
        """
        if self._tree is None:
            raise ValueError("No tree fitted. Call fit_from_policy() first.")

        rules: list[dict[str, Any]] = []

        def _extract_from_tree(
            tree: Any,
            node_id: int = 0,
            conditions: list[dict[str, Any]] | None = None,
        ) -> None:
            """Recursively extract rules from tree nodes."""
            if conditions is None:
                conditions = []

            # Check if leaf node
            if tree.children_left[node_id] == tree.children_right[node_id]:
                # Leaf node - get predicted action
                leaf_samples = int(tree.n_node_samples[node_id])
                val_row = tree.value[node_id][0]
                action_col = int(np.argmax(val_row))
                action_class = int(self._tree.classes_[action_col])
                action = self._action_labels.get(action_class, "unknown")
                val_sum = float(np.sum(val_row))
                confidence = (
                    float(val_row[action_col] / val_sum) if val_sum > 0.0 else 0.0
                )

                rules.append(
                    {
                        "conditions": conditions.copy(),
                        "action": action,
                        "samples": leaf_samples,
                        "confidence": confidence,
                    }
                )
                return

            # Internal node - get split feature and threshold
            feature_idx = tree.feature[node_id]
            threshold = tree.threshold[node_id]
            feature_name = (
                self._feature_names[feature_idx]
                if 0 <= feature_idx < len(self._feature_names)
                else f"feature_{feature_idx}"
            )

            # Left branch (<= threshold)
            left_conditions = conditions + [
                {
                    "feature": feature_name,
                    "operator": "<=",
                    "value": round(float(threshold), 4),
                }
            ]
            _extract_from_tree(tree, tree.children_left[node_id], left_conditions)

            # Right branch (> threshold)
            right_conditions = conditions + [
                {
                    "feature": feature_name,
                    "operator": ">",
                    "value": round(float(threshold), 4),
                }
            ]
            _extract_from_tree(tree, tree.children_right[node_id], right_conditions)

        _extract_from_tree(self._tree.tree_)

        # Sort rules by confidence (descending)
        rules.sort(key=lambda r: r["confidence"], reverse=True)

        return rules

    def format_rules_as_text(self, rules: list[dict[str, Any]] | None = None) -> str:
        """Format rules as human-readable text.

        Args:
            rules: List of rules (extracted if None)

        Returns:
            Formatted text representation of rules
        """
        if rules is None:
            rules = self.extract_rules()
        else:
            rules = _validate_rules(rules)

        lines = []
        lines.append(f"Extracted {len(rules)} rules from RL policy")
        lines.append(f"Fidelity score: {self._fidelity_score:.1%}")
        lines.append("=" * 60)

        for i, rule in enumerate(rules, 1):
            conditions = rule["conditions"]
            action = rule["action"]
            confidence = rule["confidence"]
            samples = rule["samples"]

            if conditions:
                condition_strs = []
                for cond in conditions:
                    condition_strs.append(
                        f"{cond['feature']} {cond['operator']} {cond['value']}"
                    )
                conditions_text = " AND ".join(condition_strs)
                lines.append(
                    f"Rule {i}: IF {conditions_text} THEN {action} "
                    f"(confidence: {confidence:.1%}, samples: {samples})"
                )
            else:
                lines.append(
                    f"Rule {i}: DEFAULT action = {action} "
                    f"(confidence: {confidence:.1%}, samples: {samples})"
                )

        lines.append("=" * 60)
        return "\n".join(lines)

    def get_feature_importance(self) -> dict[str, float]:
        """Get feature importance from the fitted tree.

        Returns:
            Dictionary mapping feature names to importance scores
        """
        if self._tree is None:
            raise ValueError("No tree fitted. Call fit_from_policy() first.")

        importances = self._tree.feature_importances_

        return {
            name: float(importance)
            for name, importance in zip(self._feature_names, importances, strict=False)
        }

    @property
    def fidelity_score(self) -> float:
        """Fidelity score (R² between tree and policy)."""
        return self._fidelity_score

    def summary(self) -> dict[str, Any]:
        """Get summary of extracted rules."""
        rules: list[dict[str, Any]] = (
            self.extract_rules() if self._tree is not None else []
        )

        return {
            "num_rules": len(rules),
            "fidelity_score": self._fidelity_score,
            "max_depth": self.max_depth,
            "feature_importance": self.get_feature_importance() if self._tree else {},
            "action_distribution": self._get_action_distribution(rules),
        }

    def _get_action_distribution(self, rules: list[dict[str, Any]]) -> dict[str, int]:
        """Count actions across all rules."""
        dist: dict[str, int] = {}
        for rule in rules:
            action = rule["action"]
            dist[action] = dist.get(action, 0) + 1
        return dist
