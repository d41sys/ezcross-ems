"""Unit tests for rule extraction from RL policies (Phase 5)."""

import pytest

from app.services.optimization.rule_extractor import RuleExtractor


class TestRuleExtractor:
    """Tests for decision tree rule extraction."""

    def test_fit_simple_policy(self):
        """Test rule extraction from a simple policy."""

        # Simple policy: discharge if price > 0.5, charge if price < 0.2, else idle
        def simple_policy(state):
            price = state[0]  # First feature is price
            if price > 0.5:
                return 2  # discharge
            elif price < 0.2:
                return 1  # charge
            else:
                return 0  # idle

        extractor = RuleExtractor(max_depth=3)
        fidelity = extractor.fit_from_policy(simple_policy, n_samples=1000)

        # Should achieve high fidelity on simple policy
        assert fidelity > 0.85
        assert extractor.fidelity_score == fidelity

    def test_extract_rules_format(self):
        """Test that extracted rules have correct format."""

        def simple_policy(state):
            return 0  # Always idle

        extractor = RuleExtractor(max_depth=2)
        extractor.fit_from_policy(simple_policy, n_samples=500)

        rules = extractor.extract_rules()

        assert len(rules) > 0
        for rule in rules:
            assert "conditions" in rule
            assert "action" in rule
            assert "samples" in rule
            assert "confidence" in rule
            assert rule["action"] in ["idle", "charge", "discharge"]
            assert 0.0 <= rule["confidence"] <= 1.0

    def test_format_rules_as_text(self):
        """Test human-readable rule formatting."""

        def simple_policy(state):
            return 1 if state[0] < 0.3 else 2  # charge if price low, else discharge

        extractor = RuleExtractor(max_depth=2)
        extractor.fit_from_policy(simple_policy, n_samples=500)

        text = extractor.format_rules_as_text()

        assert "Extracted" in text
        assert "Fidelity score:" in text
        assert "IF" in text or "DEFAULT" in text
        assert "THEN" in text or "action" in text

    def test_feature_importance(self):
        """Test feature importance extraction."""

        # Policy that only uses price (first feature)
        def price_only_policy(state):
            return 2 if state[0] > 0.5 else 0

        extractor = RuleExtractor(max_depth=3)
        extractor.fit_from_policy(price_only_policy, n_samples=1000)

        importance = extractor.get_feature_importance()

        assert "price" in importance
        assert "soc" in importance
        # Price should be most important since policy only uses it
        assert importance["price"] > 0.5

    def test_summary(self):
        """Test summary statistics."""

        def simple_policy(state):
            return 0

        extractor = RuleExtractor(max_depth=2)
        extractor.fit_from_policy(simple_policy, n_samples=500)

        summary = extractor.summary()

        assert "num_rules" in summary
        assert "fidelity_score" in summary
        assert "max_depth" in summary
        assert "feature_importance" in summary
        assert "action_distribution" in summary
        assert summary["max_depth"] == 2

    def test_custom_state_bounds(self):
        """Test with custom state bounds."""

        def simple_policy(state):
            return 1  # Always charge

        custom_bounds = {
            "price": (0.0, 2.0),
            "soc": (0.0, 1.0),
            "pv_generation": (0.0, 50.0),
            "demand": (0.0, 100.0),
            "grid_price_threshold": (0.0, 1.0),
        }

        extractor = RuleExtractor(max_depth=3)
        fidelity = extractor.fit_from_policy(
            simple_policy,
            n_samples=500,
            state_bounds=custom_bounds,
        )

        assert fidelity > 0.9  # Should be nearly perfect for constant policy

    def test_high_fidelity_threshold(self):
        """Test that complex but learnable policies achieve >85% fidelity."""

        # Policy with two clear rules
        def two_rule_policy(state):
            price, soc = state[0], state[1]
            if price > 0.4 and soc > 0.6:
                return 2  # discharge at high price + high SOC
            elif price < 0.2 and soc < 0.4:
                return 1  # charge at low price + low SOC
            else:
                return 0  # idle otherwise

        extractor = RuleExtractor(max_depth=4)
        fidelity = extractor.fit_from_policy(two_rule_policy, n_samples=2000)

        # Should meet Phase 5 requirement: >85% fidelity
        assert fidelity > 0.85

    def test_rules_sorted_by_confidence(self):
        """Test that rules are sorted by confidence."""

        def simple_policy(state):
            return 2 if state[0] > 0.5 else 1

        extractor = RuleExtractor(max_depth=3)
        extractor.fit_from_policy(simple_policy, n_samples=1000)

        rules = extractor.extract_rules()

        # Check that confidence is non-increasing
        for i in range(len(rules) - 1):
            assert rules[i]["confidence"] >= rules[i + 1]["confidence"]

    def test_max_depth_constraint(self):
        """Test that max_depth constraint is respected."""

        def simple_policy(state):
            return 0

        for depth in [2, 3, 5]:
            extractor = RuleExtractor(max_depth=depth)
            extractor.fit_from_policy(simple_policy, n_samples=500)

            rules = extractor.extract_rules()

            # Each rule should have at most max_depth conditions
            for rule in rules:
                assert len(rule["conditions"]) <= depth

    def test_error_before_fitting(self):
        """Test that methods fail gracefully before fitting."""
        extractor = RuleExtractor()

        with pytest.raises(ValueError, match="No tree fitted"):
            extractor.extract_rules()

        with pytest.raises(ValueError, match="No tree fitted"):
            extractor.get_feature_importance()

    def test_summary_action_distribution(self):
        """Test action distribution in summary."""

        def mixed_policy(state):
            price = state[0]
            if price > 0.5:
                return 2  # discharge
            elif price < 0.2:
                return 1  # charge
            else:
                return 0  # idle

        extractor = RuleExtractor(max_depth=3)
        extractor.fit_from_policy(mixed_policy, n_samples=1000)

        summary = extractor.summary()

        assert "action_distribution" in summary
        assert sum(summary["action_distribution"].values()) > 0
