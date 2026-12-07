"""Unit and mathematical-invariant tests for app.services.calculations.project_finance.

Pure-function tests: no DB, no HTTP, no external fixtures.
Verifies NPV, IRR, MIRR, payback, profitability index, annuity debt amortization,
DSCR/LLCR covenants, discounted LCOE, Tornado sensitivity ordering, strict input
validation, AST stdlib purity, and math.fsum numerical discipline.
"""

from __future__ import annotations

import ast
import inspect
import math
from typing import Any

import pytest

from app.services.calculations import project_finance
from app.services.calculations.project_finance import (
    compute_debt_schedule_and_dscr,
    compute_lcoe_and_sensitivity,
    compute_project_valuation,
    evaluate_project_finance,
)


def _reference_npv(cashflows: list[float], rate: float) -> float:
    return math.fsum(cf / ((1.0 + rate) ** t) for t, cf in enumerate(cashflows))


# ---------------------------------------------------------------------------
# AST stdlib purity & numerical discipline
# ---------------------------------------------------------------------------
class TestPurityAndDiscipline:
    def test_ast_stdlib_imports_only(self) -> None:
        """Module must import strictly from allowed Python stdlib modules."""
        source = inspect.getsource(project_finance)
        tree = ast.parse(source)
        allowed_roots = {"__future__", "math", "collections", "typing"}

        found_imports: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    found_imports.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom):
                assert node.level == 0, "Relative imports are disallowed"
                assert node.module is not None
                found_imports.add(node.module.split(".")[0])

        assert found_imports <= allowed_roots

    def test_no_bare_sum_calls_in_module(self) -> None:
        """All summations must use math.fsum — zero bare sum() calls allowed."""
        source = inspect.getsource(project_finance)
        tree = ast.parse(source)
        bare_sums = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "sum"
        ]
        assert bare_sums == []


# ---------------------------------------------------------------------------
# 1. compute_project_valuation
# ---------------------------------------------------------------------------
class TestComputeProjectValuation:
    def test_exact_npv_irr_mirr_payback_and_pi_conventional(self) -> None:
        cashflows = [-100_000.0, 30_000.0, 35_000.0, 40_000.0, 45_000.0, 50_000.0]
        discount_rate = 0.07
        result = compute_project_valuation(
            {
                "cashflows_eur": cashflows,
                "discount_rate": discount_rate,
                "finance_rate": 0.05,
                "reinvestment_rate": 0.08,
            }
        )

        expected_npv = _reference_npv(cashflows, discount_rate)
        assert result["npv_eur"] == pytest.approx(expected_npv, rel=1e-12, abs=1e-12)
        assert result["npv_reconciled"] is True
        assert result["horizon_years"] == 5

        irr = result["irr"]
        assert irr is not None
        assert abs(_reference_npv(cashflows, irr)) < 1e-8

        # Independent MIRR calculation
        fv_pos = math.fsum(
            cf * ((1.0 + 0.08) ** (5 - t)) for t, cf in enumerate(cashflows) if cf > 0.0
        )
        pv_neg = -cashflows[0]
        expected_mirr = (fv_pos / pv_neg) ** (1.0 / 5.0) - 1.0
        assert result["mirr"] == pytest.approx(expected_mirr, rel=1e-12)

        # Simple payback: t0=-100k, t1=-70k, t2=-35k, t3=+5k => 2 + 35/40 = 2.875
        assert result["simple_payback_years"] == pytest.approx(2.875, rel=1e-12)
        assert result["discounted_payback_years"] is not None
        assert result["simple_payback_years"] <= result["discounted_payback_years"]

        expected_pi = result["pv_inflows_eur"] / result["pv_outflows_eur"]
        assert result["profitability_index"] == pytest.approx(expected_pi, rel=1e-12)
        assert result["benefit_cost_ratio"] == pytest.approx(expected_pi, rel=1e-12)
        assert result["profitability_index"] > 1.0

    @pytest.mark.parametrize(
        "cashflows",
        [
            [-100.0, 110.0],  # exact 10%
            [-100.0, 50.0, 50.0],  # exact 0%
            [-100.0, 50.0],  # exact -50%
            [-1.0, 11.0],  # exact upper boundary +1000% (10.0)
            [-100.0, 1.00005],  # near open lower bound (-0.99)
            [-250_000.0] + [32_000.0] * 15,  # 15-year annuity
            [-1_000_000.0] + [95_000.0] * 25 + [120_000.0],  # 26-year with residual
            [-1_000_000.0] + [120_000.0] * 60,  # long horizon triggers log-shift scan
        ],
    )
    def test_irr_residual_below_1e_8(self, cashflows: list[float]) -> None:
        result = compute_project_valuation(
            {"cashflows_eur": cashflows, "discount_rate": 0.05}
        )
        irr = result["irr"]
        assert irr is not None
        assert -0.99 < irr <= 10.0
        assert abs(_reference_npv(cashflows, irr)) < 1e-8

    def test_mirr_equals_irr_when_rates_match_irr(self) -> None:
        cashflows = [-120_000.0, 35_000.0, 42_000.0, 48_000.0, 55_000.0]
        base = compute_project_valuation(
            {"cashflows_eur": cashflows, "discount_rate": 0.06}
        )
        irr = base["irr"]
        assert irr is not None

        at_irr = compute_project_valuation(
            {
                "cashflows_eur": cashflows,
                "discount_rate": irr,
                "finance_rate": irr,
                "reinvestment_rate": irr,
            }
        )
        assert at_irr["mirr"] == pytest.approx(irr, rel=1e-9, abs=1e-9)
        assert abs(at_irr["npv_eur"]) < 1e-8

    @pytest.mark.parametrize(
        "cashflows",
        [
            [100.0, 50.0, 50.0],  # all positive
            [-100.0, -20.0, -10.0],  # all negative
            [0.0, 0.0, 0.0],  # all zero
            [-100.0, 230.0, -132.0],  # two real roots (0.10 and 0.20)
            [-100.0, 0.5],  # root -0.995 outside (-0.99, 10.0]
            [-100.0, 1.0],  # root -0.99 excluded by open lower bound
            [-1.0, 15.0],  # root 14.0 above 10.0
        ],
    )
    def test_irr_returns_none_when_no_unique_root_in_range(
        self, cashflows: list[float]
    ) -> None:
        result = compute_project_valuation(
            {"cashflows_eur": cashflows, "discount_rate": 0.05}
        )
        assert result["irr"] is None

    def test_all_positive_and_all_negative_edge_metrics(self) -> None:
        pos = compute_project_valuation(
            {"cashflows_eur": [50.0, 25.0, 25.0], "discount_rate": 0.05}
        )
        assert pos["irr"] is None
        assert pos["mirr"] is None
        assert pos["simple_payback_years"] == 0.0
        assert pos["discounted_payback_years"] == 0.0
        assert pos["profitability_index"] is None
        assert pos["benefit_cost_ratio"] is None

        neg = compute_project_valuation(
            {"cashflows_eur": [-100.0, -20.0, -10.0], "discount_rate": 0.05}
        )
        assert neg["irr"] is None
        assert neg["mirr"] is None
        assert neg["simple_payback_years"] is None
        assert neg["discounted_payback_years"] is None
        assert neg["profitability_index"] == 0.0
        assert neg["benefit_cost_ratio"] == 0.0

    @pytest.mark.parametrize("discount_rate", [0.01, 0.05, 0.08, 0.12])
    def test_simple_payback_leq_discounted_payback(self, discount_rate: float) -> None:
        cashflows = [-100_000.0] + [25_000.0] * 10
        result = compute_project_valuation(
            {"cashflows_eur": cashflows, "discount_rate": discount_rate}
        )
        simple_pb = result["simple_payback_years"]
        disc_pb = result["discounted_payback_years"]
        assert simple_pb is not None
        assert disc_pb is not None
        assert simple_pb == pytest.approx(4.0, rel=1e-12)
        assert simple_pb <= disc_pb

    def test_recovers_simple_but_never_discounted(self) -> None:
        # Simple cumulative hits +5 at year 2, discounted at 20% stays negative
        result = compute_project_valuation(
            {"cashflows_eur": [-100.0, 52.5, 52.5], "discount_rate": 0.20}
        )
        assert result["simple_payback_years"] is not None
        assert result["discounted_payback_years"] is None

    def test_zero_discount_rate_and_large_rate_underflow_safe(self) -> None:
        zero_r = compute_project_valuation(
            {"cashflows_eur": [-100.0, 60.0, 60.0], "discount_rate": 0.0}
        )
        assert zero_r["npv_eur"] == pytest.approx(20.0, rel=1e-12)
        assert zero_r["simple_payback_years"] == pytest.approx(
            zero_r["discounted_payback_years"], rel=1e-12
        )

        # Very large rate over long horizon: distant discount factors decay to 0 cleanly
        huge_r = compute_project_valuation(
            {"cashflows_eur": [-100.0] + [10.0] * 400, "discount_rate": 10.0}
        )
        assert math.isfinite(huge_r["npv_eur"])
        assert huge_r["discounted_cashflows_eur"][-1] == 0.0


# ---------------------------------------------------------------------------
# 2. compute_debt_schedule_and_dscr
# ---------------------------------------------------------------------------
class TestComputeDebtScheduleAndDscr:
    def test_level_annuity_amortization_closure_and_dscr(self) -> None:
        cfads = [120_000.0] * 10
        result = compute_debt_schedule_and_dscr(
            {
                "capex_eur": 1_000_000.0,
                "debt_ratio": 0.70,
                "interest_rate": 0.05,
                "tenor_years": 10,
                "cfads_eur": cfads,
            }
        )

        assert result["loan_principal_eur"] == pytest.approx(700_000.0, rel=1e-12)
        assert result["equity_contribution_eur"] == pytest.approx(300_000.0, rel=1e-12)
        assert result["ending_balance_eur"] == 0.0
        assert result["principal_reconciled"] is True
        assert result["total_principal_eur"] == pytest.approx(700_000.0, rel=1e-12)
        assert len(result["schedule"]) == 10

        # Verify analytical level annuity formula
        r = 0.05
        expected_annuity = 700_000.0 * (r * (1.0 + r) ** 10) / ((1.0 + r) ** 10 - 1.0)
        assert result["annual_annuity_eur"] == pytest.approx(
            expected_annuity, rel=1e-12
        )
        for row in result["schedule"]:
            assert row["debt_service_eur"] == pytest.approx(expected_annuity, rel=1e-9)

        expected_dscr = 120_000.0 / expected_annuity
        assert result["min_dscr"] == pytest.approx(expected_dscr, rel=1e-9)
        assert result["avg_dscr"] == pytest.approx(expected_dscr, rel=1e-9)
        assert result["bankable"] is True

        # Analytical LLCR = PV(cfads at interest_rate) / loan_principal
        pv_cfads = math.fsum(120_000.0 / ((1.0 + r) ** t) for t in range(1, 11))
        assert result["llcr"] == pytest.approx(pv_cfads / 700_000.0, rel=1e-12)
        # Constant CFADS & level annuity => LLCR == DSCR!
        assert result["llcr"] == pytest.approx(expected_dscr, rel=1e-9)

    def test_zero_interest_rate_and_grace_period(self) -> None:
        result = compute_debt_schedule_and_dscr(
            {
                "capex_eur": 500_000.0,
                "debt_ratio": 0.60,
                "interest_rate": 0.0,
                "tenor_years": 6,
                "grace_years": 2,
                "cfads_eur": [90_000.0] * 6,
            }
        )
        assert result["loan_principal_eur"] == pytest.approx(300_000.0)
        assert result["amortization_years"] == 4
        assert result["total_interest_eur"] == 0.0
        assert result["ending_balance_eur"] == 0.0
        assert result["principal_reconciled"] is True
        # Grace years have zero debt service => dscr is None
        assert result["schedule"][0]["dscr"] is None
        assert result["schedule"][1]["dscr"] is None
        # Amortization years pay 300k / 4 = 75k => DSCR = 90k / 75k = 1.20
        assert result["schedule"][2]["principal_eur"] == pytest.approx(75_000.0)
        assert result["min_dscr"] == pytest.approx(1.20, rel=1e-12)
        assert result["bankable"] is True
        assert result["llcr"] == pytest.approx((90_000.0 * 6) / 300_000.0, rel=1e-12)

    def test_positive_interest_with_grace_period_and_covenant_breach(self) -> None:
        # Tight CFADS in year 3 breaches 1.25 covenant
        cfads = [50_000.0, 50_000.0, 95_000.0, 140_000.0, 140_000.0]
        result = compute_debt_schedule_and_dscr(
            {
                "capex_eur": 500_000.0,
                "debt_ratio": 0.80,
                "interest_rate": 0.06,
                "tenor_years": 5,
                "grace_years": 2,
                "cfads_eur": cfads,
                "min_dscr_covenant": 1.25,
            }
        )
        assert result["loan_principal_eur"] == pytest.approx(400_000.0)
        assert result["ending_balance_eur"] == 0.0
        assert result["principal_reconciled"] is True
        # Years 1-2: interest-only = 24,000, principal = 0
        for grace_idx in (0, 1):
            row = result["schedule"][grace_idx]
            assert row["principal_eur"] == 0.0
            assert row["interest_eur"] == pytest.approx(24_000.0)
            assert row["ending_balance_eur"] == pytest.approx(400_000.0)
            assert row["dscr"] == pytest.approx(50_000.0 / 24_000.0)
        assert result["min_dscr"] is not None
        assert result["min_dscr"] < 1.25
        assert result["bankable"] is False

    def test_zero_debt_ratio_clean_handling(self) -> None:
        result = compute_debt_schedule_and_dscr(
            {
                "capex_eur": 250_000.0,
                "debt_ratio": 0.0,
                "interest_rate": 0.05,
                "tenor_years": 5,
                "cfads_eur": [40_000.0] * 5,
            }
        )
        assert result["loan_principal_eur"] == 0.0
        assert result["equity_contribution_eur"] == pytest.approx(250_000.0)
        assert result["total_debt_service_eur"] == 0.0
        assert result["ending_balance_eur"] == 0.0
        assert result["principal_reconciled"] is True
        assert result["min_dscr"] is None
        assert result["avg_dscr"] is None
        assert result["llcr"] is None
        assert result["bankable"] is True
        assert all(row["dscr"] is None for row in result["schedule"])

    def test_single_year_tenor_and_longer_cfads(self) -> None:
        result = compute_debt_schedule_and_dscr(
            {
                "capex_eur": 100_000.0,
                "debt_ratio": 0.50,
                "interest_rate": 0.04,
                "tenor_years": 1,
                "cfads_eur": [70_000.0, 80_000.0, 90_000.0],
            }
        )
        assert len(result["schedule"]) == 1
        assert result["ending_balance_eur"] == 0.0
        assert result["principal_reconciled"] is True
        assert result["total_interest_eur"] == pytest.approx(2_000.0)
        assert result["total_debt_service_eur"] == pytest.approx(52_000.0)
        assert result["min_dscr"] == pytest.approx(70_000.0 / 52_000.0, rel=1e-12)

    def test_extreme_interest_rate_and_long_tenor_no_overflow(self) -> None:
        result = compute_debt_schedule_and_dscr(
            {
                "capex_eur": 100_000.0,
                "debt_ratio": 0.70,
                "interest_rate": 2.0,
                "tenor_years": 650,
                "cfads_eur": [200_000.0] * 650,
            }
        )
        assert result["loan_principal_eur"] == pytest.approx(70_000.0, rel=1e-12)
        assert result["annual_annuity_eur"] == pytest.approx(140_000.0, rel=1e-12)
        assert result["ending_balance_eur"] == 0.0
        assert len(result["schedule"]) == 650
        # Geometric sum of 200k / 3^t over t=1..650 converges to 200k / 2 = 100k
        assert result["llcr"] == pytest.approx(100_000.0 / 70_000.0, rel=1e-12)
        assert result["min_dscr"] is not None and math.isfinite(result["min_dscr"])
        assert result["avg_dscr"] is not None and math.isfinite(result["avg_dscr"])


# ---------------------------------------------------------------------------
# 3. compute_lcoe_and_sensitivity
# ---------------------------------------------------------------------------
class TestComputeLcoeAndSensitivity:
    def test_lcoe_exact_analytical_match_zero_and_positive_discount(self) -> None:
        # Zero discount rate, zero degradation/escalation/residual
        zero_res = compute_lcoe_and_sensitivity(
            {
                "capex_eur": 100_000.0,
                "annual_opex_eur": 2_000.0,
                "annual_energy_kwh": 100_000.0,  # 100 MWh/yr
                "annual_revenue_eur": 18_000.0,
                "lifetime_years": 20,
                "discount_rate": 0.0,
            }
        )
        # (100k + 20 * 2k) / (20 * 100 MWh) = 140_000 / 2_000 = 70 EUR/MWh
        assert zero_res["lcoe_eur_per_mwh"] == pytest.approx(70.0, rel=1e-12)
        assert zero_res["lcoe_eur_per_kwh"] == pytest.approx(0.070, rel=1e-12)

        # Positive discount rate via closed-form annuity factor (and MWh alias)
        r = 0.06
        n = 20
        pv_factor = (1.0 - (1.0 + r) ** (-n)) / r
        expected_lcoe = (100_000.0 + 2_000.0 * pv_factor) / (100.0 * pv_factor)
        pos_res = compute_lcoe_and_sensitivity(
            {
                "capex_eur": 100_000.0,
                "annual_opex_eur": 2_000.0,
                "annual_energy_mwh": 100.0,
                "annual_revenue_eur": 18_000.0,
                "lifetime_years": n,
                "discount_rate": r,
            }
        )
        assert pos_res["lcoe_eur_per_mwh"] == pytest.approx(expected_lcoe, rel=1e-12)

    def test_lcoe_degradation_escalation_and_residual_directionality(self) -> None:
        base_payload: dict[str, Any] = {
            "capex_eur": 500_000.0,
            "annual_opex_eur": 10_000.0,
            "annual_energy_kwh": 600_000.0,
            "annual_revenue_eur": 80_000.0,
            "lifetime_years": 20,
            "discount_rate": 0.06,
        }
        base = compute_lcoe_and_sensitivity(base_payload)
        with_deg = compute_lcoe_and_sensitivity(
            {**base_payload, "degradation_rate": 0.01}
        )
        with_esc = compute_lcoe_and_sensitivity(
            {**base_payload, "escalation_rate": 0.02}
        )
        with_res = compute_lcoe_and_sensitivity(
            {**base_payload, "residual_value_eur": 50_000.0}
        )

        assert with_deg["lcoe_eur_per_mwh"] > base["lcoe_eur_per_mwh"]
        assert with_esc["lcoe_eur_per_mwh"] > base["lcoe_eur_per_mwh"]
        assert with_res["lcoe_eur_per_mwh"] < base["lcoe_eur_per_mwh"]

    def test_tornado_sensitivity_strict_descending_order_and_signs(self) -> None:
        result = compute_lcoe_and_sensitivity(
            {
                "capex_eur": 400_000.0,
                "annual_opex_eur": 12_000.0,
                "annual_energy_kwh": 500_000.0,
                "annual_revenue_eur": 75_000.0,
                "lifetime_years": 20,
                "discount_rate": 0.06,
                "degradation_rate": 0.015,
                "escalation_rate": 0.02,
                "swing_pct": 20.0,
            }
        )
        tornado = result["tornado"]
        assert len(tornado) == 5
        assert {row["driver"] for row in tornado} == {
            "capex_eur",
            "discount_rate",
            "annual_revenue_eur",
            "annual_opex_eur",
            "degradation_rate",
        }

        swings = [abs(row["high_npv"] - row["low_npv"]) for row in tornado]
        for idx, row in enumerate(tornado):
            assert row["npv_swing_eur"] == pytest.approx(swings[idx], rel=1e-12)
        # Strictly descending for this non-degenerate project
        assert all(swings[i] > swings[i + 1] for i in range(len(swings) - 1))

        by_driver = {row["driver"]: row for row in tornado}
        # Revenue ↑ => NPV ↑; CAPEX/OPEX/degradation/discount_rate ↑ => NPV ↓
        assert (
            by_driver["annual_revenue_eur"]["high_npv"]
            > by_driver["annual_revenue_eur"]["low_npv"]
        )
        assert by_driver["capex_eur"]["high_npv"] < by_driver["capex_eur"]["low_npv"]
        assert (
            by_driver["annual_opex_eur"]["high_npv"]
            < by_driver["annual_opex_eur"]["low_npv"]
        )
        assert (
            by_driver["degradation_rate"]["high_npv"]
            < by_driver["degradation_rate"]["low_npv"]
        )
        assert (
            by_driver["discount_rate"]["high_npv"]
            < by_driver["discount_rate"]["low_npv"]
        )

        # Wider swing produces strictly larger NPV spreads
        wider = compute_lcoe_and_sensitivity(
            {
                "capex_eur": 400_000.0,
                "annual_opex_eur": 12_000.0,
                "annual_energy_kwh": 500_000.0,
                "annual_revenue_eur": 75_000.0,
                "lifetime_years": 20,
                "discount_rate": 0.06,
                "degradation_rate": 0.015,
                "escalation_rate": 0.02,
                "swing_pct": 30.0,
            }
        )
        assert wider["tornado"][0]["npv_swing_eur"] > tornado[0]["npv_swing_eur"]

    def test_tornado_with_negative_discount_rate(self) -> None:
        result = compute_lcoe_and_sensitivity(
            {
                "capex_eur": 100_000.0,
                "annual_opex_eur": 2_000.0,
                "annual_energy_kwh": 100_000.0,
                "annual_revenue_eur": 15_000.0,
                "lifetime_years": 10,
                "discount_rate": -0.02,
                "degradation_rate": 0.005,
            }
        )
        dr_row = next(r for r in result["tornado"] if r["driver"] == "discount_rate")
        assert (
            -0.99 <= dr_row["low_value"] <= dr_row["base_value"] <= dr_row["high_value"]
        )

    @pytest.mark.parametrize(
        ("discount_rate", "lifetime_years"),
        [(-0.995, 10), (-1.0 + 1e-12, 5)],
    )
    def test_tornado_with_deep_negative_discount_rate_ordering(
        self, discount_rate: float, lifetime_years: int
    ) -> None:
        result = compute_lcoe_and_sensitivity(
            {
                "capex_eur": 100_000.0,
                "annual_opex_eur": 2_000.0,
                "annual_energy_kwh": 100_000.0,
                "annual_revenue_eur": 15_000.0,
                "lifetime_years": lifetime_years,
                "discount_rate": discount_rate,
                "degradation_rate": 0.005,
            }
        )
        dr_row = next(r for r in result["tornado"] if r["driver"] == "discount_rate")
        assert (
            -1.0 < dr_row["low_value"] <= dr_row["base_value"] <= dr_row["high_value"]
        )
        assert math.isfinite(dr_row["low_npv"])
        assert math.isfinite(dr_row["base_npv"])
        assert math.isfinite(dr_row["high_npv"])
        assert dr_row["high_npv"] < dr_row["base_npv"] <= dr_row["low_npv"]

    def test_lcoe_extreme_positive_discount_rate_long_lifetime_no_overflow(
        self,
    ) -> None:
        result = compute_lcoe_and_sensitivity(
            {
                "capex_eur": 100_000.0,
                "annual_opex_eur": 2_000.0,
                "annual_energy_kwh": 100_000.0,
                "residual_value_eur": 50_000.0,
                "lifetime_years": 400,
                "discount_rate": 10.0,
            }
        )
        assert math.isfinite(result["lcoe_eur_per_mwh"])
        assert result["pv_residual_eur"] == 0.0
        # Geometric sum of 1 / 11^t over t=1..400 converges to 1 / 10 = 0.1
        expected_lcoe = (100_000.0 + 2_000.0 * 0.1) / (100.0 * 0.1)
        assert result["lcoe_eur_per_mwh"] == pytest.approx(expected_lcoe, rel=1e-12)


# ---------------------------------------------------------------------------
# 4. evaluate_project_finance (unified orchestrator)
# ---------------------------------------------------------------------------
class TestEvaluateProjectFinance:
    def test_full_orchestrator_with_debt_and_lcoe_reconciles(self) -> None:
        result = evaluate_project_finance(
            {
                "capex_eur": 1_200_000.0,
                "energy_savings_eur": 140_000.0,
                "faas_revenue_eur": 60_000.0,
                "annual_opex_eur": 25_000.0,
                "lifetime_years": 15,
                "discount_rate": 0.07,
                "degradation_rate": 0.01,
                "escalation_rate": 0.02,
                "residual_value_eur": 80_000.0,
                "annual_energy_kwh": 1_500_000.0,
                "debt_ratio": 0.65,
                "interest_rate": 0.045,
                "tenor_years": 10,
                "grace_years": 1,
                "swing_pct": 20.0,
            }
        )

        assert result["inputs"]["annual_revenue_eur"] == pytest.approx(200_000.0)
        assert len(result["cashflows_eur"]) == 16
        assert result["cashflows_eur"][0] == -1_200_000.0
        assert result["valuation"]["npv_eur"] > 0.0
        assert result["valuation"]["irr"] is not None
        assert result["debt"] is not None
        assert result["debt"]["ending_balance_eur"] == 0.0
        assert result["debt"]["principal_reconciled"] is True
        assert result["debt"]["bankable"] is True
        assert result["lcoe_and_sensitivity"]["lcoe_eur_per_mwh"] is not None

        receipt = result["reconciliation"]
        assert receipt["cashflow_reconciled"] is True
        assert receipt["npv_pv_identity_reconciled"] is True
        assert receipt["npv_valuation_vs_sensitivity_reconciled"] is True
        assert receipt["irr_reconciled"] is True
        assert receipt["irr_residual_eur"] < 1e-8
        assert receipt["debt_principal_reconciled"] is True
        assert receipt["all_checks_passed"] is True

    def test_orchestrator_without_debt_or_energy_output(self) -> None:
        result = evaluate_project_finance(
            {
                "capex_eur": 300_000.0,
                "annual_revenue_eur": 60_000.0,
                "annual_opex_eur": 8_000.0,
                "lifetime_years": 10,
                "discount_rate": 0.06,
            }
        )
        assert result["debt"] is None
        assert result["lcoe_and_sensitivity"]["lcoe_eur_per_mwh"] is None
        assert len(result["lcoe_and_sensitivity"]["tornado"]) == 5
        assert result["reconciliation"]["all_checks_passed"] is True

    def test_orchestrator_zero_debt_without_interest_and_mwh_alias(self) -> None:
        result = evaluate_project_finance(
            {
                "capex_eur": 200_000.0,
                "faas_revenue_eur": 45_000.0,
                "annual_opex_eur": 5_000.0,
                "lifetime_years": 8,
                "discount_rate": 0.05,
                "debt_ratio": 0.0,
                "annual_energy_mwh": 250.0,
            }
        )
        assert result["inputs"]["energy_savings_eur"] == 0.0
        assert result["inputs"]["annual_energy_kwh"] == pytest.approx(250_000.0)
        assert result["debt"] is not None
        assert result["debt"]["interest_rate"] == 0.0
        assert result["debt"]["tenor_years"] == 8
        assert result["lcoe_and_sensitivity"]["lcoe_eur_per_mwh"] is not None
        assert result["reconciliation"]["all_checks_passed"] is True


# ---------------------------------------------------------------------------
# 5. Strict NaN / Inf / bool / domain validation
# ---------------------------------------------------------------------------
class TestValidationErrors:
    @pytest.mark.parametrize(
        "bad_value", [float("nan"), float("inf"), float("-inf"), True, False, "5"]
    )
    def test_valuation_rejects_bad_numeric_values(self, bad_value: Any) -> None:
        with pytest.raises(ValueError):
            compute_project_valuation(
                {"cashflows_eur": [-100.0, 50.0], "discount_rate": bad_value}
            )
        with pytest.raises(ValueError):
            compute_project_valuation(
                {"cashflows_eur": [-100.0, bad_value], "discount_rate": 0.05}
            )

    def test_valuation_domain_and_structure_errors(self) -> None:
        with pytest.raises(ValueError):
            compute_project_valuation("not-a-dict")  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            compute_project_valuation({"discount_rate": 0.05})
        with pytest.raises(ValueError):
            compute_project_valuation({"cashflows_eur": [-100.0, 50.0]})
        with pytest.raises(ValueError):
            compute_project_valuation({"cashflows_eur": "123", "discount_rate": 0.05})
        with pytest.raises(ValueError):
            compute_project_valuation(
                {"cashflows_eur": [-100.0], "discount_rate": 0.05}
            )
        with pytest.raises(ValueError):
            compute_project_valuation(
                {"cashflows_eur": [-100.0, 50.0], "discount_rate": -1.0}
            )
        with pytest.raises(ValueError):
            compute_project_valuation(
                {
                    "cashflows_eur": [-100.0, 50.0],
                    "discount_rate": 0.05,
                    "finance_rate": -1.5,
                }
            )
        with pytest.raises(ValueError):
            compute_project_valuation(
                {
                    "cashflows_eur": [-100.0, 50.0],
                    "discount_rate": 0.05,
                    "reinvestment_rate": -1.0,
                }
            )
        # Extreme negative discount rate over long horizon triggers underflow guard
        with pytest.raises(ValueError):
            compute_project_valuation(
                {"cashflows_eur": [-100.0] + [10.0] * 400, "discount_rate": -0.99}
            )

    def test_debt_validation_errors(self) -> None:
        base: dict[str, Any] = {
            "capex_eur": 100_000.0,
            "debt_ratio": 0.7,
            "interest_rate": 0.05,
            "tenor_years": 5,
            "cfads_eur": [30_000.0] * 5,
        }
        with pytest.raises(ValueError):
            compute_debt_schedule_and_dscr({"capex_eur": 100_000.0})
        with pytest.raises(ValueError):
            compute_debt_schedule_and_dscr({**base, "capex_eur": -1.0})
        with pytest.raises(ValueError):
            compute_debt_schedule_and_dscr({**base, "debt_ratio": 1.1})
        with pytest.raises(ValueError):
            compute_debt_schedule_and_dscr({**base, "interest_rate": -0.01})
        with pytest.raises(ValueError):
            compute_debt_schedule_and_dscr({**base, "tenor_years": True})
        with pytest.raises(ValueError):
            compute_debt_schedule_and_dscr({**base, "tenor_years": 5.0})
        with pytest.raises(ValueError):
            compute_debt_schedule_and_dscr({**base, "grace_years": 5})
        with pytest.raises(ValueError):
            compute_debt_schedule_and_dscr({**base, "grace_years": -1})
        with pytest.raises(ValueError):
            compute_debt_schedule_and_dscr({**base, "cfads_eur": [30_000.0] * 4})
        with pytest.raises(ValueError):
            compute_debt_schedule_and_dscr({**base, "min_dscr_covenant": 0.0})

    def test_lcoe_and_orchestrator_validation_errors(self) -> None:
        lcoe_base: dict[str, Any] = {
            "capex_eur": 100_000.0,
            "annual_opex_eur": 2_000.0,
            "annual_energy_kwh": 100_000.0,
            "lifetime_years": 10,
            "discount_rate": 0.05,
        }
        with pytest.raises(ValueError):
            compute_lcoe_and_sensitivity({"capex_eur": 100_000.0})
        with pytest.raises(ValueError):
            compute_lcoe_and_sensitivity(
                {k: v for k, v in lcoe_base.items() if k != "annual_energy_kwh"}
            )
        with pytest.raises(ValueError):
            compute_lcoe_and_sensitivity({**lcoe_base, "annual_energy_kwh": 0.0})
        with pytest.raises(ValueError):
            compute_lcoe_and_sensitivity({**lcoe_base, "degradation_rate": 1.0})
        with pytest.raises(ValueError):
            compute_lcoe_and_sensitivity({**lcoe_base, "swing_pct": 0.0})
        with pytest.raises(ValueError):
            compute_lcoe_and_sensitivity({**lcoe_base, "swing_pct": 100.0})
        # Extreme negative discount rate over long lifetime raises ValueError, not ZeroDivisionError
        with pytest.raises(ValueError):
            compute_lcoe_and_sensitivity(
                {**lcoe_base, "discount_rate": -0.99, "lifetime_years": 400}
            )
        # Extreme positive discount rate driving PV energy to 0.0 raises ValueError, not ZeroDivisionError
        with pytest.raises(ValueError):
            compute_lcoe_and_sensitivity(
                {**lcoe_base, "discount_rate": 1e305, "lifetime_years": 5}
            )

        eval_base: dict[str, Any] = {
            "capex_eur": 100_000.0,
            "annual_revenue_eur": 20_000.0,
            "annual_opex_eur": 2_000.0,
            "lifetime_years": 10,
            "discount_rate": 0.05,
        }
        with pytest.raises(ValueError):
            evaluate_project_finance({"capex_eur": 100_000.0})
        with pytest.raises(ValueError):
            evaluate_project_finance({**eval_base, "energy_savings_eur": 10_000.0})
        with pytest.raises(ValueError):
            evaluate_project_finance(
                {k: v for k, v in eval_base.items() if k != "annual_revenue_eur"}
            )
        with pytest.raises(ValueError):
            evaluate_project_finance({**eval_base, "debt_ratio": 0.5})
