"""Hardening, regression, and fuzz tests for optimization analytics services.

Covers Issue #217:
- backend/app/services/optimization/p2p_settlement.py
- backend/app/services/optimization/algorithm_ranking.py
- backend/app/services/optimization/pareto_frontier.py
"""

from __future__ import annotations

import json
import math
import random
from typing import Any

import pytest

from app.services.optimization.algorithm_ranking import (
    RankingCriteria,
    _normalize_scores,
    rank_algorithms,
)
from app.services.optimization.p2p_settlement import (
    LECEnergyState,
    _calculate_distance,
    calculate_p2p_price,
    compute_settlement,
    generate_p2p_report,
    match_p2p_transactions,
)
from app.services.optimization.pareto_frontier import (
    ParetoFrontier,
    ParetoPoint,
    _compute_utopia,
    _distance_to_utopia,
    _dominates,
    compute_pareto_frontier,
    get_trade_off_recommendations,
)

# ---------------------------------------------------------------------------
# 1. P2P Settlement Hardening
# ---------------------------------------------------------------------------


class TestP2PSettlementHardening:
    """Regression, validation, and fuzz tests for p2p_settlement.py."""

    def test_multi_buyer_cumulative_export_capacity_enforced(self) -> None:
        """Seller with max_export_kW=10 matched against 3 buyers cannot exceed 10 kWh."""
        lec_states = [
            LECEnergyState(
                lec_id=1, net_energy_kWh=30.0, max_export_kW=10.0, max_import_kW=10.0
            ),
            LECEnergyState(
                lec_id=2, net_energy_kWh=-10.0, max_export_kW=20.0, max_import_kW=20.0
            ),
            LECEnergyState(
                lec_id=3, net_energy_kWh=-10.0, max_export_kW=20.0, max_import_kW=20.0
            ),
            LECEnergyState(
                lec_id=4, net_energy_kWh=-10.0, max_export_kW=20.0, max_import_kW=20.0
            ),
        ]

        result = compute_settlement(lec_states, price_import=0.30, price_export=0.10)

        seller = result.lec_settlements[1]
        assert seller.p2p_export_kWh == pytest.approx(10.0, abs=1e-9)
        assert seller.p2p_export_kWh <= 10.0 + 1e-12
        assert seller.grid_export_kWh == pytest.approx(20.0, abs=1e-9)
        assert result.total_p2p_volume_kWh == pytest.approx(10.0, abs=1e-9)
        total_bought = math.fsum(
            s.p2p_import_kWh for s in result.lec_settlements.values()
        )
        assert total_bought == pytest.approx(seller.p2p_export_kWh, abs=1e-12)

    def test_multi_seller_cumulative_import_capacity_enforced(self) -> None:
        """Buyer with max_import_kW=10 matched against 3 sellers cannot exceed 10 kWh."""
        lec_states = [
            LECEnergyState(
                lec_id=1, net_energy_kWh=10.0, max_export_kW=20.0, max_import_kW=20.0
            ),
            LECEnergyState(
                lec_id=2, net_energy_kWh=10.0, max_export_kW=20.0, max_import_kW=20.0
            ),
            LECEnergyState(
                lec_id=3, net_energy_kWh=10.0, max_export_kW=20.0, max_import_kW=20.0
            ),
            LECEnergyState(
                lec_id=4, net_energy_kWh=-30.0, max_export_kW=20.0, max_import_kW=10.0
            ),
        ]

        result = compute_settlement(lec_states, price_import=0.30, price_export=0.10)

        buyer = result.lec_settlements[4]
        assert buyer.p2p_import_kWh == pytest.approx(10.0, abs=1e-9)
        assert buyer.p2p_import_kWh <= 10.0 + 1e-12
        assert buyer.grid_import_kWh == pytest.approx(20.0, abs=1e-9)
        total_sold = math.fsum(
            s.p2p_export_kWh for s in result.lec_settlements.values()
        )
        assert total_sold == pytest.approx(buyer.p2p_import_kWh, abs=1e-12)

    def test_zero_line_capacity_blocks_p2p_trading(self) -> None:
        """Zero line capacity prevents P2P trade and routes residual to grid."""
        lec_states = [
            LECEnergyState(
                lec_id=1, net_energy_kWh=8.0, max_export_kW=0.0, max_import_kW=10.0
            ),
            LECEnergyState(
                lec_id=2, net_energy_kWh=-8.0, max_export_kW=10.0, max_import_kW=10.0
            ),
        ]

        result = compute_settlement(lec_states, price_import=0.30, price_export=0.10)

        assert result.transactions == []
        assert result.total_p2p_volume_kWh == 0.0
        assert result.lec_settlements[1].grid_export_kWh == pytest.approx(8.0)
        assert result.lec_settlements[2].grid_import_kWh == pytest.approx(8.0)

    def test_p2p_price_clamped_for_long_distances(self) -> None:
        """Distance penalty never pushes P2P price above price_import."""
        for pref in ("buyer", "mid", "seller"):
            price = calculate_p2p_price(
                price_import=0.30,
                price_export=0.10,
                distance_km=500.0,
                preference=pref,
            )
            assert 0.10 <= price <= 0.30
            assert price == pytest.approx(0.30, abs=1e-12)

        extreme = calculate_p2p_price(
            price_import=0.30,
            price_export=0.10,
            distance_km=1e308,
            preference="seller",
        )
        assert math.isfinite(extreme)
        assert extreme == pytest.approx(0.30, abs=1e-12)

    def test_p2p_price_equal_and_negative_prices(self) -> None:
        """Handles equal prices and negative export spot prices cleanly."""
        equal_price = calculate_p2p_price(
            price_import=0.20, price_export=0.20, distance_km=50.0, preference="mid"
        )
        assert equal_price == pytest.approx(0.20, abs=1e-12)

        neg_price = calculate_p2p_price(
            price_import=0.05, price_export=-0.05, distance_km=500.0, preference="mid"
        )
        assert -0.05 <= neg_price <= 0.05

    def test_match_transactions_respects_price_bounds_with_distant_locations(
        self,
    ) -> None:
        """Distant LEC coordinates still yield P2P prices within [export, import]."""
        lec_states = [
            LECEnergyState(
                lec_id=1,
                net_energy_kWh=10.0,
                max_export_kW=10.0,
                max_import_kW=10.0,
                location=(0.0, 0.0),
            ),
            LECEnergyState(
                lec_id=2,
                net_energy_kWh=-10.0,
                max_export_kW=10.0,
                max_import_kW=10.0,
                location=(300.0, 400.0),
            ),
        ]
        txns = match_p2p_transactions(lec_states, price_import=0.30, price_export=0.10)
        assert len(txns) == 1
        assert 0.10 <= txns[0].price_per_kWh <= 0.30
        assert txns[0].price_per_kWh == pytest.approx(0.30, abs=1e-12)

    def test_calculate_distance_overflow_safe(self) -> None:
        """Distance uses math.hypot and handles large finite coordinates."""
        assert _calculate_distance(None, (1.0, 2.0)) == 0.0
        assert _calculate_distance((1.0, 2.0), None) == 0.0
        dist = _calculate_distance((0.0, 0.0), (3e200, 4e200))
        assert math.isfinite(dist)
        assert dist == pytest.approx(5e200, rel=1e-12)

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"price_import": 0.10, "price_export": 0.30},
            {"price_import": float("nan"), "price_export": 0.10},
            {"price_import": float("inf"), "price_export": 0.10},
            {"price_import": 0.30, "price_export": float("-inf")},
            {"price_import": True, "price_export": 0.10},
            {"price_import": 0.30, "price_export": False},
            {"price_import": 0.30, "price_export": 0.10, "distance_km": -1.0},
            {"price_import": 0.30, "price_export": 0.10, "distance_km": float("nan")},
            {"price_import": 0.30, "price_export": 0.10, "distance_km": True},
            {"price_import": 0.30, "price_export": 0.10, "preference": "invalid"},
            {"price_import": 0.30, "price_export": 0.10, "preference": 123},
        ],
    )
    def test_calculate_p2p_price_invalid_inputs_raise(
        self, kwargs: dict[str, Any]
    ) -> None:
        """Invalid prices, distances, or preferences raise ValueError."""
        with pytest.raises(ValueError):
            calculate_p2p_price(**kwargs)

    @pytest.mark.parametrize(
        "bad_states",
        [
            "not-a-list",
            ["not-a-state"],
            [
                LECEnergyState(1, 5.0, 10.0, 10.0),
                LECEnergyState(1, -5.0, 10.0, 10.0),
            ],
            [LECEnergyState(True, 5.0, 10.0, 10.0)],  # type: ignore[arg-type]
            [LECEnergyState(1, float("nan"), 10.0, 10.0)],
            [LECEnergyState(1, float("inf"), 10.0, 10.0)],
            [LECEnergyState(1, True, 10.0, 10.0)],  # type: ignore[arg-type]
            [LECEnergyState(1, 5.0, -1.0, 10.0)],
            [LECEnergyState(1, 5.0, 10.0, -1.0)],
            [LECEnergyState(1, 5.0, float("inf"), 10.0)],
            [LECEnergyState(1, 5.0, 10.0, False)],  # type: ignore[arg-type]
            [LECEnergyState(1, 5.0, 10.0, 10.0, location=(float("nan"), 0.0))],
            [LECEnergyState(1, 5.0, 10.0, 10.0, location=(0.0, True))],  # type: ignore[arg-type]
            [LECEnergyState(1, 5.0, 10.0, 10.0, location=(0.0,))],  # type: ignore[arg-type]
            [LECEnergyState(1, 5.0, 10.0, 10.0, location="ab")],  # type: ignore[arg-type]
        ],
    )
    def test_match_rejects_invalid_lec_states(self, bad_states: Any) -> None:
        """Malformed LEC states raise ValueError."""
        with pytest.raises(ValueError):
            match_p2p_transactions(bad_states, price_import=0.30, price_export=0.10)

    @pytest.mark.parametrize("bad_iter", [0, -5, True, False, 1.5, "10"])
    def test_match_rejects_invalid_max_iterations(self, bad_iter: Any) -> None:
        """Non-positive, boolean, or non-int max_iterations raises ValueError."""
        states = [
            LECEnergyState(1, 5.0, 10.0, 10.0),
            LECEnergyState(2, -5.0, 10.0, 10.0),
        ]
        with pytest.raises(ValueError):
            match_p2p_transactions(
                states, price_import=0.30, price_export=0.10, max_iterations=bad_iter
            )

    def test_zero_energy_and_empty_settlement_guard_division_by_zero(self) -> None:
        """Empty or zero-net-energy states produce finite 0.0 percentages and reports."""
        empty_res = compute_settlement([], price_import=0.30, price_export=0.10)
        assert empty_res.grid_dependency_reduced_pct == 0.0
        empty_report = generate_p2p_report(empty_res)
        assert empty_report["summary"]["avg_p2p_price_eur_per_kWh"] == 0.0

        zero_states = [
            LECEnergyState(1, 0.0, 10.0, 10.0),
            LECEnergyState(2, 0.0, 10.0, 10.0),
        ]
        zero_res = compute_settlement(zero_states, price_import=0.30, price_export=0.10)
        assert zero_res.grid_dependency_reduced_pct == 0.0
        assert zero_res.total_p2p_volume_kWh == 0.0
        json.dumps(generate_p2p_report(zero_res), allow_nan=False)

    def test_deterministic_tie_breaking_on_equal_magnitudes(self) -> None:
        """Input ordering does not alter transactions when magnitudes tie."""
        states_a = [
            LECEnergyState(1, 5.0, 10.0, 10.0),
            LECEnergyState(2, 5.0, 10.0, 10.0),
            LECEnergyState(3, -5.0, 10.0, 10.0),
            LECEnergyState(4, -5.0, 10.0, 10.0),
        ]
        states_b = list(reversed(states_a))

        txns_a = match_p2p_transactions(states_a, price_import=0.30, price_export=0.10)
        txns_b = match_p2p_transactions(states_b, price_import=0.30, price_export=0.10)

        assert [(t.seller_id, t.buyer_id, t.energy_kWh) for t in txns_a] == [
            (t.seller_id, t.buyer_id, t.energy_kWh) for t in txns_b
        ]

    def test_randomized_fuzz_conservation_and_line_limits(self) -> None:
        """Randomized trials verify conservation, line caps, and price rationality."""
        rng = random.Random(217)
        for _ in range(50):
            n_lecs = rng.randint(2, 12)
            price_export = rng.uniform(-0.05, 0.20)
            price_import = price_export + rng.uniform(0.0, 0.40)
            states = [
                LECEnergyState(
                    lec_id=i + 1,
                    net_energy_kWh=rng.uniform(-25.0, 25.0),
                    max_export_kW=rng.uniform(0.0, 15.0),
                    max_import_kW=rng.uniform(0.0, 15.0),
                    location=(
                        (rng.uniform(-500.0, 500.0), rng.uniform(-500.0, 500.0))
                        if rng.random() > 0.2
                        else None
                    ),
                )
                for i in range(n_lecs)
            ]

            res = compute_settlement(states, price_import, price_export)
            state_by_id = {s.lec_id: s for s in states}

            for lec_id, sett in res.lec_settlements.items():
                st = state_by_id[lec_id]
                assert sett.p2p_export_kWh <= st.max_export_kW + 1e-12
                assert sett.p2p_import_kWh <= st.max_import_kW + 1e-12
                assert math.isfinite(sett.net_balance_eur)

            total_exports = math.fsum(
                s.p2p_export_kWh for s in res.lec_settlements.values()
            )
            total_imports = math.fsum(
                s.p2p_import_kWh for s in res.lec_settlements.values()
            )
            assert total_exports == pytest.approx(total_imports, abs=1e-12)
            assert total_exports == pytest.approx(res.total_p2p_volume_kWh, abs=1e-12)

            for txn in res.transactions:
                assert price_export - 1e-12 <= txn.price_per_kWh <= price_import + 1e-12
                assert txn.energy_kWh > 0.0

            report = generate_p2p_report(res)
            json.dumps(report, allow_nan=False)


# ---------------------------------------------------------------------------
# 2. Algorithm Ranking Hardening
# ---------------------------------------------------------------------------


class TestAlgorithmRankingHardening:
    """Regression, validation, and normalization tests for algorithm_ranking.py."""

    def test_missing_none_and_inf_metrics_do_not_produce_nan(self) -> None:
        """Missing, None, and +inf metrics score 0.0 while finite entries normalize."""
        results = [
            {
                "algorithm": "MILP",
                "cost_eur": 40.0,
                "solve_time_s": 2.0,
                "violations": 0,
            },
            {
                "algorithm": "SAC",
                "cost_eur": 50.0,
                "solve_time_s": None,
                "violations": 2,
            },
            {"algorithm": "PPO", "solve_time_s": 0.5, "violations": float("inf")},
            {
                "algorithm": "QMIX",
                "cost_eur": float("inf"),
                "solve_time_s": float("inf"),
            },
        ]

        res = rank_algorithms(results)
        by_algo = {s.algorithm: s for s in res.scores}

        assert by_algo["MILP"].cost_score == pytest.approx(1.0)
        assert by_algo["SAC"].cost_score == pytest.approx(0.0)
        assert by_algo["PPO"].cost_score == 0.0
        assert by_algo["QMIX"].cost_score == 0.0

        assert by_algo["PPO"].speed_score == pytest.approx(1.0)
        assert by_algo["MILP"].speed_score == pytest.approx(0.0)
        assert by_algo["SAC"].speed_score == 0.0
        assert by_algo["QMIX"].speed_score == 0.0

        assert by_algo["MILP"].reliability_score == pytest.approx(1.0)
        assert by_algo["SAC"].reliability_score == pytest.approx(0.0)
        assert by_algo["PPO"].reliability_score == 0.0
        assert by_algo["QMIX"].reliability_score == 0.0

        for s in res.scores:
            assert math.isfinite(s.total_score)
            assert 0.0 <= s.total_score <= 1.0

        serialized = res.to_dict()
        json.dumps(serialized, allow_nan=False)

    def test_normalize_scores_edge_cases(self) -> None:
        """Edge cases: all missing/+inf, single unique finite, extreme finite range."""
        assert _normalize_scores([None, float("inf")], lower_is_better=True) == [
            0.0,
            0.0,
        ]
        assert _normalize_scores(
            [10.0, 10.0, None, float("inf")], lower_is_better=True
        ) == [1.0, 1.0, 0.0, 0.0]

        extreme_low = _normalize_scores(
            [-1e308, 0.0, 1e308, None], lower_is_better=True
        )
        assert extreme_low == pytest.approx([1.0, 0.5, 0.0, 0.0], abs=1e-9)

        extreme_high = _normalize_scores(
            [-1e308, 0.0, 1e308, None], lower_is_better=False
        )
        assert extreme_high == pytest.approx([0.0, 0.5, 1.0, 0.0], abs=1e-9)

        # lower_is_better=False with None gets 0.0
        assert _normalize_scores([10.0, 30.0, None], lower_is_better=False) == [
            0.0,
            1.0,
            0.0,
        ]

    @pytest.mark.parametrize(
        ("values", "lower_is_better"),
        [
            ([10.0, float("nan")], True),
            ([10.0, float("-inf")], True),
            ([10.0, float("inf")], False),
            ([10.0, float("-inf")], False),
            ([10.0, True], True),
            ([10.0, "20"], True),
        ],
    )
    def test_normalize_scores_rejects_invalid_values(
        self, values: list[Any], lower_is_better: bool
    ) -> None:
        """NaN, -inf, +inf (when higher is better), bool, and non-numbers raise."""
        with pytest.raises(ValueError):
            _normalize_scores(values, lower_is_better=lower_is_better)

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"cost_weight": -0.1},
            {"speed_weight": float("nan")},
            {"reliability_weight": float("inf")},
            {"explainability_weight": True},
            {
                "cost_weight": 0.0,
                "speed_weight": 0.0,
                "reliability_weight": 0.0,
                "explainability_weight": 0.0,
            },
        ],
    )
    def test_ranking_criteria_invalid_weights_raise(
        self, kwargs: dict[str, Any]
    ) -> None:
        """Invalid RankingCriteria weights raise ValueError."""
        with pytest.raises(ValueError):
            RankingCriteria(**kwargs)

    def test_ranking_criteria_from_dict_rejects_non_dict(self) -> None:
        """RankingCriteria.from_dict rejects non-dict inputs."""
        with pytest.raises(ValueError):
            RankingCriteria.from_dict(["bad"])  # type: ignore[arg-type]

    def test_unnormalized_weights_are_normalized_in_rank_algorithms(self) -> None:
        """Positive unnormalized weights normalize cleanly so scores stay in [0, 1]."""
        criteria = RankingCriteria(
            cost_weight=2.0,
            speed_weight=2.0,
            reliability_weight=0.0,
            explainability_weight=0.0,
        )
        results = [
            {"algorithm": "A", "cost_eur": 10.0, "solve_time_s": 1.0, "violations": 0},
            {"algorithm": "B", "cost_eur": 20.0, "solve_time_s": 5.0, "violations": 0},
        ]
        res = rank_algorithms(results, criteria=criteria)
        assert res.criteria.cost_weight == pytest.approx(0.5)
        assert res.criteria.speed_weight == pytest.approx(0.5)
        assert res.criteria.reliability_weight == 0.0
        assert res.criteria.explainability_weight == 0.0
        assert res.scores[0].total_score == pytest.approx(1.0)
        assert res.scores[1].total_score == pytest.approx(0.0)
        assert set(res.scoring_explanation.keys()) == {"cost", "speed"}

    def test_rank_algorithms_rejects_mutated_invalid_criteria_and_bad_args(
        self,
    ) -> None:
        """Mutated criteria, non-criteria, bad results, and bad custom_explainability raise."""
        valid = [
            {"algorithm": "A", "cost_eur": 10.0, "solve_time_s": 1.0, "violations": 0}
        ]
        mutated = RankingCriteria()
        mutated.cost_weight = -1.0
        with pytest.raises(ValueError):
            rank_algorithms(valid, criteria=mutated)

        with pytest.raises(ValueError):
            rank_algorithms(valid, criteria={"cost_weight": 1.0})  # type: ignore[arg-type]

        with pytest.raises(ValueError):
            rank_algorithms("not-a-list")  # type: ignore[arg-type]

        with pytest.raises(ValueError):
            rank_algorithms(["not-a-dict"])  # type: ignore[list-item]

        with pytest.raises(ValueError):
            rank_algorithms([{"algorithm": "  ", "cost_eur": 1.0}])

        with pytest.raises(ValueError):
            rank_algorithms(valid, custom_explainability="bad")  # type: ignore[arg-type]

        with pytest.raises(ValueError):
            rank_algorithms(valid, custom_explainability={"": 0.5})

        for bad_score in (-0.01, 1.01, float("nan"), float("inf"), True):
            with pytest.raises(ValueError):
                rank_algorithms(
                    valid,
                    custom_explainability={"A": bad_score},  # type: ignore[dict-item]
                )

    def test_custom_explainability_case_insensitive_and_fallback_name(self) -> None:
        """Custom explainability matches case-insensitively and omitted names fall back."""
        results = [
            {
                "algorithm": "SAC",
                "cost_eur": 10.0,
                "solve_time_s": 1.0,
                "violations": 0,
            },
            {"cost_eur": 10.0, "solve_time_s": 1.0, "violations": 0},
        ]
        res = rank_algorithms(results, custom_explainability={"SAC": 0.95})
        by_algo = {s.algorithm: s for s in res.scores}
        assert by_algo["SAC"].explainability_score == pytest.approx(0.95)
        assert by_algo["algo_1"].explainability_score == pytest.approx(0.5)

    def test_deterministic_tie_breaking_by_algorithm_name(self) -> None:
        """Identical scores always sort alphabetically regardless of input order."""
        items = [
            {
                "algorithm": "Zeta",
                "cost_eur": 10.0,
                "solve_time_s": 1.0,
                "violations": 0,
            },
            {
                "algorithm": "Alpha",
                "cost_eur": 10.0,
                "solve_time_s": 1.0,
                "violations": 0,
            },
            {
                "algorithm": "Mid",
                "cost_eur": 10.0,
                "solve_time_s": 1.0,
                "violations": 0,
            },
        ]
        res1 = rank_algorithms(items)
        res2 = rank_algorithms(list(reversed(items)))
        expected = ["Alpha", "Mid", "Zeta"]
        assert [s.algorithm for s in res1.scores] == expected
        assert [s.algorithm for s in res2.scores] == expected
        assert res1.best_algorithm == "Alpha"


# ---------------------------------------------------------------------------
# 3. Pareto Frontier Hardening
# ---------------------------------------------------------------------------


class TestParetoFrontierHardening:
    """Regression, validation, defensive-copy, and fuzz tests for pareto_frontier.py."""

    @pytest.mark.parametrize(
        "bad_val",
        [float("nan"), float("inf"), float("-inf"), True, False, "10.0", None],
    )
    def test_rejects_non_finite_bool_and_non_numeric_objectives(
        self, bad_val: Any
    ) -> None:
        """NaN, Inf, -Inf, bool, and non-numeric objectives raise ValueError."""
        results = [
            {
                "algorithm": "A",
                "objectives": {"cost_eur": bad_val, "solve_time_s": 1.0},
            },
            {"algorithm": "B", "objectives": {"cost_eur": 10.0, "solve_time_s": 2.0}},
        ]
        with pytest.raises(ValueError):
            compute_pareto_frontier(results)

    def test_dominates_rejects_nan_and_bool(self) -> None:
        """Direct _dominates calls reject NaN and bool values."""
        with pytest.raises(ValueError):
            _dominates({"cost": float("nan")}, {"cost": 1.0}, {"cost": False}, ["cost"])
        with pytest.raises(ValueError):
            _dominates({"cost": True}, {"cost": 1.0}, {"cost": False}, ["cost"])

    @pytest.mark.parametrize(
        ("results", "objectives", "is_max"),
        [
            ("not-a-list", None, None),
            (
                [
                    {
                        "algorithm": "A",
                        "objectives": {"cost_eur": 1.0, "solve_time_s": 1.0},
                    },
                    {
                        "algorithm": "B",
                        "objectives": {"cost_eur": 2.0, "solve_time_s": 2.0},
                    },
                ],
                [],
                None,
            ),
            (
                [
                    {
                        "algorithm": "A",
                        "objectives": {"cost_eur": 1.0, "solve_time_s": 1.0},
                    },
                    {
                        "algorithm": "B",
                        "objectives": {"cost_eur": 2.0, "solve_time_s": 2.0},
                    },
                ],
                ["cost_eur", ""],
                None,
            ),
            (
                [
                    {
                        "algorithm": "A",
                        "objectives": {"cost_eur": 1.0, "solve_time_s": 1.0},
                    },
                    {
                        "algorithm": "B",
                        "objectives": {"cost_eur": 2.0, "solve_time_s": 2.0},
                    },
                ],
                ["cost_eur", "cost_eur"],
                None,
            ),
            (
                [
                    {
                        "algorithm": "A",
                        "objectives": {"cost_eur": 1.0, "solve_time_s": 1.0},
                    },
                    {
                        "algorithm": "B",
                        "objectives": {"cost_eur": 2.0, "solve_time_s": 2.0},
                    },
                ],
                None,
                "not-a-dict",
            ),
            (
                [
                    {
                        "algorithm": "A",
                        "objectives": {"cost_eur": 1.0, "solve_time_s": 1.0},
                    },
                    {
                        "algorithm": "B",
                        "objectives": {"cost_eur": 2.0, "solve_time_s": 2.0},
                    },
                ],
                None,
                {"": False},
            ),
            (
                [
                    {
                        "algorithm": "A",
                        "objectives": {"cost_eur": 1.0, "solve_time_s": 1.0},
                    },
                    {
                        "algorithm": "B",
                        "objectives": {"cost_eur": 2.0, "solve_time_s": 2.0},
                    },
                ],
                None,
                {"cost_eur": 1},
            ),
            (
                [
                    "not-a-dict",
                    {
                        "algorithm": "B",
                        "objectives": {"cost_eur": 2.0, "solve_time_s": 2.0},
                    },
                ],
                None,
                None,
            ),
            (
                [
                    {"objectives": {"cost_eur": 1.0, "solve_time_s": 1.0}},
                    {
                        "algorithm": "B",
                        "objectives": {"cost_eur": 2.0, "solve_time_s": 2.0},
                    },
                ],
                None,
                None,
            ),
            (
                [
                    {
                        "algorithm": "  ",
                        "objectives": {"cost_eur": 1.0, "solve_time_s": 1.0},
                    },
                    {
                        "algorithm": "B",
                        "objectives": {"cost_eur": 2.0, "solve_time_s": 2.0},
                    },
                ],
                None,
                None,
            ),
            (
                [
                    {"algorithm": "A", "objectives": "bad"},
                    {
                        "algorithm": "B",
                        "objectives": {"cost_eur": 2.0, "solve_time_s": 2.0},
                    },
                ],
                None,
                None,
            ),
            (
                [
                    {
                        "algorithm": "A",
                        "objectives": {"cost_eur": 1.0, "solve_time_s": 1.0},
                        "metadata": "bad",
                    },
                    {
                        "algorithm": "B",
                        "objectives": {"cost_eur": 2.0, "solve_time_s": 2.0},
                    },
                ],
                None,
                None,
            ),
        ],
    )
    def test_validation_rejects_malformed_inputs(
        self, results: Any, objectives: Any, is_max: Any
    ) -> None:
        """Malformed inputs, objectives, is_maximization, or metadata raise ValueError."""
        with pytest.raises(ValueError):
            compute_pareto_frontier(
                results, objectives=objectives, is_maximization=is_max
            )

    def test_defensive_copy_isolates_frontier_from_mutations(self) -> None:
        """Mutating caller inputs or serialized outputs does not corrupt ParetoFrontier."""
        obj_a = {"cost_eur": 10.0, "solve_time_s": 2.0, "extra": 999.0}
        meta_a = {"nested": [1, 2]}
        results = [
            {"algorithm": "A", "objectives": obj_a, "metadata": meta_a},
            {"algorithm": "B", "objectives": {"cost_eur": 20.0, "solve_time_s": 1.0}},
        ]

        frontier = compute_pareto_frontier(results)

        # Mutate caller objects
        obj_a["cost_eur"] = -999.0
        meta_a["nested"].append(3)

        pt_a = next(p for p in frontier.non_dominated if p.algorithm == "A")
        assert pt_a.objectives == {"cost_eur": 10.0, "solve_time_s": 2.0}
        assert pt_a.metadata == {"nested": [1, 2]}

        # Mutate returned to_dict() and recommendations
        as_dict = frontier.to_dict()
        as_dict["non_dominated"][0]["objectives"]["cost_eur"] = 12345.0
        as_dict["objectives"].append("injected")
        recs = get_trade_off_recommendations(frontier)
        recs["best_cost_eur"]["all_objectives"]["cost_eur"] = 54321.0

        assert pt_a.objectives["cost_eur"] == 10.0
        assert frontier.objectives == ["cost_eur", "solve_time_s"]

    def test_identical_points_zero_range_and_deterministic_ties(self) -> None:
        """Identical points produce 0.0 utopia distance and deterministic tie-breaking."""
        results = [
            {
                "algorithm": "Zeta",
                "objectives": {"cost_eur": 10.0, "solve_time_s": 5.0},
            },
            {
                "algorithm": "Alpha",
                "objectives": {"cost_eur": 10.0, "solve_time_s": 5.0},
            },
        ]
        frontier = compute_pareto_frontier(results)
        assert len(frontier.non_dominated) == 2
        assert len(frontier.dominated) == 0

        recs = get_trade_off_recommendations(frontier)
        assert recs["best_cost_eur"]["algorithm"] == "Alpha"
        assert recs["best_solve_time_s"]["algorithm"] == "Alpha"
        assert recs["most_balanced"]["algorithm"] == "Alpha"
        json.dumps(recs, allow_nan=False)

    def test_distance_to_utopia_mixed_and_extreme_ranges(self) -> None:
        """Utopia distance handles maximization, minimization, and huge finite ranges."""
        pts = [
            ParetoPoint("A", {"cost": -1e308, "quality": 1e308}, {}),
            ParetoPoint("B", {"cost": 1e308, "quality": -1e308}, {}),
        ]
        objs = ["cost", "quality"]
        is_max = {"cost": False, "quality": True}
        utopia = _compute_utopia(pts, objs, is_max)
        assert utopia == {"cost": -1e308, "quality": 1e308}
        d_a = _distance_to_utopia(pts[0], utopia, pts, objs, is_max)
        d_b = _distance_to_utopia(pts[1], utopia, pts, objs, is_max)
        assert d_a == pytest.approx(0.0, abs=1e-12)
        assert math.isfinite(d_b)
        assert d_b == pytest.approx(math.sqrt(2.0), rel=1e-12)

    def test_recommendations_with_maximization_and_missing_point_objective(
        self,
    ) -> None:
        """Recommendations handle maximization ties and partial manual frontier points."""
        frontier = ParetoFrontier(
            non_dominated=[
                ParetoPoint("B", {"score": 0.9}, {}),
                ParetoPoint("A", {"score": 0.9}, {}),
            ],
            dominated=[],
            objectives=["score", "missing_obj"],
            is_maximization={"score": True, "missing_obj": False},
        )
        recs = get_trade_off_recommendations(frontier)
        assert recs["best_score"]["algorithm"] == "A"
        assert "best_missing_obj" not in recs
        assert "most_balanced" not in recs

    def test_later_point_evicts_earlier_dominated_points(self) -> None:
        """A superior later point moves previously non-dominated points to dominated."""
        results = [
            {
                "algorithm": "slow_expensive",
                "objectives": {"cost_eur": 100.0, "solve_time_s": 10.0},
            },
            {
                "algorithm": "medium",
                "objectives": {"cost_eur": 80.0, "solve_time_s": 8.0},
            },
            {
                "algorithm": "dominant",
                "objectives": {"cost_eur": 50.0, "solve_time_s": 2.0},
            },
        ]
        frontier = compute_pareto_frontier(results)
        assert [p.algorithm for p in frontier.non_dominated] == ["dominant"]
        assert {p.algorithm for p in frontier.dominated} == {"slow_expensive", "medium"}

    def test_randomized_fuzz_dominance_invariants(self) -> None:
        """Randomized trials verify exact Pareto dominance partition and JSON safety."""
        rng = random.Random(217)
        for _ in range(50):
            n_algos = rng.randint(2, 15)
            n_objs = rng.randint(1, 4)
            objectives = [f"obj_{j}" for j in range(n_objs)]
            is_max = {obj: rng.choice([True, False]) for obj in objectives}
            results = [
                {
                    "algorithm": f"algo_{i}",
                    "objectives": {
                        obj: rng.uniform(-100.0, 100.0) for obj in objectives
                    },
                    "metadata": {"run": i},
                }
                for i in range(n_algos)
            ]

            frontier = compute_pareto_frontier(
                results, objectives=objectives, is_maximization=is_max
            )

            all_pts = frontier.non_dominated + frontier.dominated
            assert len(all_pts) == n_algos

            # No non-dominated point is dominated by any point
            for nd in frontier.non_dominated:
                for other in all_pts:
                    assert not _dominates(
                        other.objectives, nd.objectives, is_max, objectives
                    )

            # Every dominated point is dominated by at least one non-dominated point
            for dom in frontier.dominated:
                assert any(
                    _dominates(nd.objectives, dom.objectives, is_max, objectives)
                    for nd in frontier.non_dominated
                )

            json.dumps(frontier.to_dict(), allow_nan=False)
            json.dumps(get_trade_off_recommendations(frontier), allow_nan=False)
