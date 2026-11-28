"""Tests for the selective control meta-controller (Phase C.8)."""

from app.services.optimization.selective_control import (
    _HIGH_UNCERTAINTY_THRESHOLD,
    _PRICE_SPIKE_THRESHOLD,
    recommend_algorithm,
)


class TestRecommendAlgorithm:
    def test_returns_dict_with_required_keys(self) -> None:
        result = recommend_algorithm(
            pv_p50=[1.0] * 24,
            pv_p90=[1.15] * 24,
            import_prices=[0.1] * 24,
        )
        assert "algorithm" in result
        assert "reason" in result

    def test_default_returns_milp(self) -> None:
        # Low uncertainty, no price spike → milp
        result = recommend_algorithm(
            pv_p50=[5.0] * 24,
            pv_p90=[5.75] * 24,  # ratio = 1.15 < 1.3
            import_prices=[0.1] * 24,  # max = 0.1 < 0.25
        )
        assert result["algorithm"] == "milp"

    def test_high_pv_uncertainty_returns_rule_based(self) -> None:
        # p90/p50 ratio > threshold → rule_based
        high_ratio = _HIGH_UNCERTAINTY_THRESHOLD + 0.1
        pv_p50 = [4.0] * 24
        pv_p90 = [p * high_ratio for p in pv_p50]
        result = recommend_algorithm(
            pv_p50=pv_p50,
            pv_p90=pv_p90,
            import_prices=[0.1] * 24,
        )
        assert result["algorithm"] == "rule_based"
        assert "uncertainty" in result["reason"].lower()

    def test_price_spike_returns_mpc(self) -> None:
        # max import price > threshold → mpc
        prices = [0.1] * 23 + [_PRICE_SPIKE_THRESHOLD + 0.05]
        result = recommend_algorithm(
            pv_p50=[5.0] * 24,
            pv_p90=[5.75] * 24,  # ratio 1.15 — no uncertainty trigger
            import_prices=prices,
        )
        assert result["algorithm"] == "mpc"
        assert (
            "price" in result["reason"].lower() or "spike" in result["reason"].lower()
        )

    def test_uncertainty_takes_priority_over_price_spike(self) -> None:
        # Both high uncertainty AND price spike → rule_based (uncertainty checked first)
        high_ratio = _HIGH_UNCERTAINTY_THRESHOLD + 0.2
        pv_p50 = [4.0] * 24
        pv_p90 = [p * high_ratio for p in pv_p50]
        prices = [_PRICE_SPIKE_THRESHOLD + 0.1] * 24
        result = recommend_algorithm(
            pv_p50=pv_p50,
            pv_p90=pv_p90,
            import_prices=prices,
        )
        assert result["algorithm"] == "rule_based"

    def test_zero_p50_hours_ignored(self) -> None:
        # Night hours have p50=0 — should not cause division by zero
        pv_p50 = [0.0] * 12 + [5.0] * 12
        pv_p90 = [0.0] * 12 + [5.75] * 12  # ratio 1.15 for daylight hours
        result = recommend_algorithm(
            pv_p50=pv_p50,
            pv_p90=pv_p90,
            import_prices=[0.1] * 24,
        )
        assert result["algorithm"] == "milp"

    def test_empty_inputs_returns_milp(self) -> None:
        result = recommend_algorithm(
            pv_p50=[],
            pv_p90=[],
            import_prices=[],
        )
        assert result["algorithm"] == "milp"

    def test_reason_is_nonempty_string(self) -> None:
        for prices in ([0.1] * 24, [0.3] * 24):
            result = recommend_algorithm(
                pv_p50=[5.0] * 24,
                pv_p90=[5.75] * 24,
                import_prices=prices,
            )
            assert isinstance(result["reason"], str)
            assert len(result["reason"]) > 10
