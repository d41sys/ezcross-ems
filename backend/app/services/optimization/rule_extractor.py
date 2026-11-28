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


class RuleExtractor:
    """Extract interpretable rules from trained RL policies.

    Uses Decision Tree approximation to distill complex policies
    into human-readable IF-THEN rules.
    """

    def __init__(self, max_depth: int = MAX_TREE_DEPTH):
        """Initialize rule extractor.

        Args:
            max_depth: Maximum tree depth for readability (default 5)
        """
        self.max_depth = max_depth
        self._tree: Any = None
        self._fidelity_score = 0.0
        self._action_labels = {0: "idle", 1: "charge", 2: "discharge"}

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
            Fidelity score (R² between tree and policy)
        """
        try:
            from sklearn.tree import (
                DecisionTreeClassifier,
            )
        except ImportError:
            raise ImportError(
                "scikit-learn is required for rule extraction. "
                "Install with: pip install scikit-learn"
            )

        # Default bounds for energy system features
        if state_bounds is None:
            state_bounds = {
                "price": (0.0, 1.0),
                "soc": (0.0, 1.0),
                "pv_generation": (0.0, 20.0),
                "demand": (0.0, 50.0),
                "grid_price_threshold": (0.1, 0.5),
            }

        # Generate random samples
        X = np.random.uniform(
            low=[bounds[0] for bounds in state_bounds.values()],
            high=[bounds[1] for bounds in state_bounds.values()],
            size=(n_samples, len(state_bounds)),
        )

        # Get policy actions
        y = np.array([policy_fn(x) for x in X])

        # Fit decision tree
        self._tree = DecisionTreeClassifier(
            max_depth=self.max_depth,
            random_state=42,
            min_samples_leaf=50,
        )
        self._tree.fit(X, y)

        # Calculate fidelity score
        y_pred = self._tree.predict(X)
        self._fidelity_score = np.mean(y_pred == y)

        logger.info(
            "Rule extraction complete: max_depth=%d fidelity=%.3f samples=%d",
            self.max_depth,
            self._fidelity_score,
            n_samples,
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
                leaf_samples = tree.n_node_samples[node_id]
                action_idx = int(np.argmax(tree.value[node_id]))
                action = self._action_labels.get(action_idx, "unknown")

                rules.append(
                    {
                        "conditions": conditions.copy(),
                        "action": action,
                        "samples": int(leaf_samples),
                        "confidence": float(
                            tree.value[node_id][0][action_idx] / leaf_samples
                        ),
                    }
                )
                return

            # Internal node - get split feature and threshold
            feature_idx = tree.feature[node_id]
            threshold = tree.threshold[node_id]
            feature_name = (
                FEATURE_NAMES[feature_idx]
                if feature_idx < len(FEATURE_NAMES)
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
            for name, importance in zip(FEATURE_NAMES, importances, strict=False)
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
