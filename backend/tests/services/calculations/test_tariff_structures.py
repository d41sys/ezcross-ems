"""Comprehensive unit and annual-horizon tests for European capacity tariffs & ToU billing."""

from __future__ import annotations

import ast
import math
import sys
from pathlib import Path
from typing import Any

import pytest

from app.services.calculations.tariff_structures import (
    compare_tariff_baseline_vs_controlled,
    compute_be_vreg_capacity_tariff,
    compute_dynamic_energy_bill,
    compute_nl_kwmax_and_saldering,
    compute_se_effektavgift_tariff,
)

_MODULE_PATH = (
    Path(__file__).resolve().parents[3]
    / "app"
    / "services"
    / "calculations"
    / "tariff_structures.py"
)

_MONTH_DAYS: tuple[int, ...] = (31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)


# ---------------------------------------------------------------------------
# Helpers for deterministic annual synthetic profiles
# ---------------------------------------------------------------------------


def _build_annual_profiles(
    steps_per_hour: int,
) -> tuple[list[float], list[float], list[float]]:
    """Build deterministic 8,760-step (1h) or 35,040-step (15-min) profiles.

    Returns ``(baseline_net_import_kw, controlled_net_import_kw, epex_prices)``
    where the controlled profile simulates a BESS shaving daytime/evening peaks
    and shifting load toward cheap off-peak hours while reducing exports slightly.
    """
    n_hours = 8760
    baseline: list[float] = []
    controlled: list[float] = []
    prices: list[float] = []

    for h in range(n_hours):
        hod = h % 24
        day = h // 24
        # Seasonal multiplier (higher in winter months, lower in summer)
        seasonal = 1.0 + 0.35 * math.cos(2.0 * math.pi * (day - 15) / 365.0)
        # Dynamic EPEX-like price (cheap night, expensive evening peak)
        if 17 <= hod <= 20:
            price = 0.32 + 0.04 * seasonal
        elif 11 <= hod <= 14:
            price = 0.08
        elif hod <= 5 or hod >= 22:
            price = 0.11
        else:
            price = 0.20

        # Baseline net load: solar export midday, sharp evening peak
        if 11 <= hod <= 14:
            base_kw = -3.0 * (1.2 - 0.3 * seasonal)
            ctrl_kw = -1.5 * (1.2 - 0.3 * seasonal)  # BESS absorbs part of PV surplus
        elif hod == 18:
            base_kw = 12.0 * seasonal
            ctrl_kw = 7.5 * seasonal  # BESS shaves evening peak
        elif hod == 19:
            base_kw = 10.0 * seasonal
            ctrl_kw = 6.5 * seasonal
        elif hod == 2:
            base_kw = 2.0
            ctrl_kw = 4.0  # BESS charges off-peak at low price
        else:
            base_kw = 3.0 * seasonal
            ctrl_kw = 3.0 * seasonal

        for _ in range(steps_per_hour):
            baseline.append(base_kw)
            controlled.append(ctrl_kw)
            prices.append(price)

    return baseline, controlled, prices


# ---------------------------------------------------------------------------
# 1. AST stdlib purity check
# ---------------------------------------------------------------------------


def test_module_ast_stdlib_purity() -> None:
    """Verify tariff_structures.py imports only allowed Python stdlib modules."""
    allowed_roots = {"__future__", "math", "collections", "typing"}
    source = _MODULE_PATH.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(_MODULE_PATH))

    imported_roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported_roots.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "Relative imports are forbidden"
            assert node.module is not None
            imported_roots.add(node.module.split(".")[0])

    assert imported_roots <= allowed_roots
    assert imported_roots <= (sys.stdlib_module_names | {"__future__"})


# ---------------------------------------------------------------------------
# 2. Belgium / Flanders VREG Capaciteitstarief
# ---------------------------------------------------------------------------


def test_be_vreg_enforces_2_5_kw_statutory_floor() -> None:
    """A 0.8 kW peak month is still billed at 2.5 kW; 6.0 kW is billed at 6.0 kW."""
    # Two months via explicit month_indices
    res_low = compute_be_vreg_capacity_tariff(
        {
            "import_kw": [0.4, 0.8, 0.5, 0.7],
            "month_indices": [1, 1, 2, 2],
            "capacity_rate_eur_per_kw_year": 48.0,
        }
    )
    assert res_low["months_covered"] == 2
    assert res_low["floor_binding_months"] == 2
    assert res_low["max_actual_peak_kw"] == pytest.approx(0.8)
    assert res_low["billed_peak_kw"] == pytest.approx(2.5)
    # 2 months out of 12: 2.5 * 48 * (2/12) = 20.0 EUR
    assert res_low["annual_capacity_cost_eur"] == pytest.approx(20.0)
    assert res_low["annualized_capacity_cost_eur"] == pytest.approx(120.0)
    assert res_low["reconciled"] is True

    res_high = compute_be_vreg_capacity_tariff(
        {
            "import_kw": [3.0, 6.0, 4.0, 5.0],
            "month_indices": [1, 1, 2, 2],
            "capacity_rate_eur_per_kw_year": 48.0,
        }
    )
    assert res_high["floor_binding_months"] == 0
    assert res_high["billed_peak_kw"] == pytest.approx(5.5)
    assert res_high["annual_capacity_cost_eur"] == pytest.approx(
        5.5 * 48.0 * 2.0 / 12.0
    )
    assert res_high["reconciled"] is True


def test_be_vreg_12_month_exact_average_hourly_and_quarter_hourly() -> None:
    """Verify exact 12-month rolling average with mixed floor-binding months on 8,760 and 35,040 steps."""
    monthly_targets = [
        1.2,  # floor -> 2.5
        2.0,  # floor -> 2.5
        2.5,  # at floor -> 2.5 (not strictly below)
        3.5,
        4.0,
        1.8,  # floor -> 2.5
        0.9,  # floor -> 2.5
        5.5,
        6.0,
        4.5,
        3.0,
        7.0,
    ]
    expected_billed = [max(p, 2.5) for p in monthly_targets]
    expected_avg = math.fsum(expected_billed) / 12.0
    rate = 42.0

    for steps_per_hour, dt_hours in [(1, 1.0), (4, 0.25)]:
        series: list[float] = []
        for days, peak in zip(_MONTH_DAYS, monthly_targets, strict=True):
            steps_in_month = days * 24 * steps_per_hour
            month_vals = [0.5] * steps_in_month
            month_vals[steps_in_month // 2] = peak
            series.extend(month_vals)

        res = compute_be_vreg_capacity_tariff(
            {
                "import_kw": series,
                "dt_hours": dt_hours,
                "capacity_rate_eur_per_kw_year": rate,
            }
        )
        assert res["months_covered"] == 12
        assert res["proration_factor"] == pytest.approx(1.0)
        assert res["floor_binding_months"] == 4
        assert res["billed_peak_kw"] == pytest.approx(expected_avg, rel=1e-12)
        assert res["annual_capacity_cost_eur"] == pytest.approx(
            expected_avg * rate, rel=1e-12
        )
        assert res["monthly_breakdown"][-1]["rolling_12m_avg_peak_kw"] == pytest.approx(
            expected_avg, rel=1e-12
        )
        assert math.fsum(res["monthly_costs_eur"]) == pytest.approx(
            res["annual_capacity_cost_eur"], rel=1e-12
        )
        assert res["reconciled"] is True


def test_be_vreg_net_import_and_sub_quarter_hour_aggregation() -> None:
    """Negative exports in net_import_kw clamp to 0; 5-min data averages to 15-min blocks."""
    # 6 intervals of 5 minutes (dt_hours = 1/12) -> 2 quarter-hour blocks:
    # Block 0: avg(12, 0, 0) = 4.0 kW; Block 1: avg(-5->0, 3, 3) = 2.0 kW -> peak = 4.0 kW
    res = compute_be_vreg_capacity_tariff(
        {
            "net_import_kw": [12.0, 0.0, 0.0, -5.0, 3.0, 3.0],
            "dt_hours": 1.0 / 12.0,
            "month_indices": [1, 1, 1, 1, 1, 1],
            "capacity_rate_eur_per_kw_year": 36.0,
        }
    )
    assert res["max_actual_peak_kw"] == pytest.approx(4.0)
    assert res["billed_peak_kw"] == pytest.approx(4.0)
    assert res["annual_capacity_cost_eur"] == pytest.approx(4.0 * 36.0 / 12.0)
    assert res["reconciled"] is True


def test_be_vreg_non_divisor_dt_month_fallback() -> None:
    """Exercise fallback calendar month mapping when dt_hours does not divide 24 evenly."""
    res = compute_be_vreg_capacity_tariff(
        {
            "import_kw": [3.0] * 10,
            "dt_hours": 0.7,
            "capacity_rate_eur_per_kw_year": 40.0,
        }
    )
    assert res["months_covered"] == 1
    assert res["billed_peak_kw"] == pytest.approx(3.0)
    assert res["reconciled"] is True


# ---------------------------------------------------------------------------
# 3. Sweden Effektavgift (Top-K Peak Hours + Nighttime Weighting + Distinct Days)
# ---------------------------------------------------------------------------


def test_se_effektavgift_distinct_days_toggle() -> None:
    """Verify distinct_days=True allows at most 1 peak per day vs distinct_days=False."""
    # 3 days (72 hours) in month 1:
    # Day 0 has three huge peaks: 10, 9, 8 kW (hours 10, 11, 12)
    # Day 1 has one peak: 6 kW (hour 10 -> idx 34)
    # Day 2 has one peak: 5 kW (hour 10 -> idx 58)
    import_kw = [1.0] * 72
    import_kw[10] = 10.0
    import_kw[11] = 9.0
    import_kw[12] = 8.0
    import_kw[24 + 10] = 6.0
    import_kw[48 + 10] = 5.0

    res_distinct = compute_se_effektavgift_tariff(
        {
            "import_kw": import_kw,
            "top_k": 3,
            "distinct_days": True,
            "off_peak_weight": 1.0,
            "capacity_rate_eur_per_kw_month": 8.0,
        }
    )
    # Top-3 across distinct days: 10, 6, 5 -> avg 7.0 kW -> 56.0 EUR
    assert res_distinct["monthly_billed_peak_kw"] == [pytest.approx(7.0)]
    assert res_distinct["total_capacity_cost_eur"] == pytest.approx(56.0)
    assert res_distinct["monthly_breakdown"][0]["selected_day_indices"] == [0, 1, 2]
    assert res_distinct["reconciled"] is True

    res_any_hour = compute_se_effektavgift_tariff(
        {
            "import_kw": import_kw,
            "top_k": 3,
            "distinct_days": False,
            "off_peak_weight": 1.0,
            "capacity_rate_eur_per_kw_month": 8.0,
        }
    )
    # Top-3 any hours: 10, 9, 8 -> avg 9.0 kW -> 72.0 EUR
    assert res_any_hour["monthly_billed_peak_kw"] == [pytest.approx(9.0)]
    assert res_any_hour["total_capacity_cost_eur"] == pytest.approx(72.0)
    assert res_any_hour["monthly_breakdown"][0]["selected_day_indices"] == [0, 0, 0]
    assert res_any_hour["reconciled"] is True


def test_se_effektavgift_nighttime_weighting_and_subhourly_aggregation() -> None:
    """Verify 15-min to hourly averaging and 0.5x nighttime weighting (22:00-06:00)."""
    # 4 days * 24 hours * 4 quarter-hours = 384 steps
    # Day 0, hour 23 (off-peak): [16, 16, 16, 16] -> 16 kW raw * 0.5 = 8.0 kW weighted
    # Day 1, hour 14 (daytime): [20, 0, 0, 0] -> 5.0 kW hourly avg * 1.0 = 5.0 kW
    # Day 2, hour 18 (daytime): [7, 7, 7, 7] -> 7.0 kW * 1.0 = 7.0 kW
    # Day 3, hour 2 (off-peak): [12, 12, 12, 12] -> 12 kW raw * 0.5 = 6.0 kW weighted
    n_hours = 96
    import_kw = [1.0] * (n_hours * 4)

    def _set_hour(h: int, vals: list[float]) -> None:
        import_kw[h * 4 : (h + 1) * 4] = vals

    _set_hour(23, [16.0, 16.0, 16.0, 16.0])
    _set_hour(24 + 14, [20.0, 0.0, 0.0, 0.0])
    _set_hour(48 + 18, [7.0, 7.0, 7.0, 7.0])
    _set_hour(72 + 2, [12.0, 12.0, 12.0, 12.0])

    res = compute_se_effektavgift_tariff(
        {
            "import_kw": import_kw,
            "dt_hours": 0.25,
            "top_k": 3,
            "distinct_days": True,
            "off_peak_weight": 0.5,
            "capacity_rate_eur_per_kw_month": 10.0,
        }
    )
    # Daily weighted peaks: Day0=8.0, Day1=5.0, Day2=7.0, Day3=6.0 -> top-3 = [8.0, 7.0, 6.0] -> avg 7.0 kW
    assert res["hours_evaluated"] == n_hours
    assert res["monthly_billed_peak_kw"] == [pytest.approx(7.0)]
    assert res["monthly_costs_eur"] == [pytest.approx(70.0)]
    assert res["total_capacity_cost_eur"] == pytest.approx(70.0)
    assert res["monthly_breakdown"][0]["selected_weighted_peaks_kw"] == pytest.approx(
        [8.0, 7.0, 6.0]
    )
    assert res["reconciled"] is True


def test_se_effektavgift_explicit_index_arrays_and_floor() -> None:
    """Verify explicit month_indices, day_indices, hour_of_day at both input & hourly lengths."""
    # 8 quarter-hour steps = 2 hours across 2 months
    res = compute_se_effektavgift_tariff(
        {
            "import_kw": [2.0] * 8,
            "dt_hours": 0.25,
            "month_indices": [1, 1, 1, 1, 2, 2, 2, 2],
            "day_indices": [0, 0, 0, 0, 1, 1, 1, 1],
            "hour_of_day": [12, 12, 12, 12, 23, 23, 23, 23],
            "off_peak_weight": 0.5,
            "min_billing_peak_kw": 1.5,
            "capacity_rate_eur_per_kw_month": 6.0,
        }
    )
    # Month 1: 2.0 kW -> billed 2.0; Month 2: 2.0 * 0.5 = 1.0 -> floor 1.5
    assert res["monthly_billed_peak_kw"] == pytest.approx([2.0, 1.5])
    assert res["total_capacity_cost_eur"] == pytest.approx(3.5 * 6.0)

    # Hourly-length explicit arrays also accepted
    res_hourly_idx = compute_se_effektavgift_tariff(
        {
            "import_kw": [2.0] * 8,
            "dt_hours": 0.25,
            "month_indices": [1, 2],
            "day_indices": [0, 1],
            "hour_of_day": [12, 23],
            "off_peak_weight": 0.5,
            "min_billing_peak_kw": 1.5,
            "capacity_rate_eur_per_kw_month": 6.0,
        }
    )
    assert res_hourly_idx["total_capacity_cost_eur"] == pytest.approx(
        res["total_capacity_cost_eur"]
    )


# ---------------------------------------------------------------------------
# 4. Netherlands ACM/Netbeheer kWmax + Salderingsregeling Phase-Out
# ---------------------------------------------------------------------------


def test_nl_kwmax_overshoot_annual_and_monthly_modes() -> None:
    """Verify contracted capacity fee and overshoot penalty under annual and monthly modes."""
    # Within contracted capacity -> zero overshoot
    res_ok = compute_nl_kwmax_and_saldering(
        {
            "import_kw": [4.0, 8.0, 10.0, 6.0],
            "dt_hours": 1.0,
            "fraction_of_year": 0.5,
            "contracted_kw": 10.0,
            "capacity_rate_eur_per_kw_year": 40.0,
            "overshoot_rate_eur_per_kw": 30.0,
            "import_price_eur_per_kwh": 0.25,
            "energy_tax_eur_per_kwh": 0.10,
        }
    )
    assert res_ok["contracted_capacity_cost_eur"] == pytest.approx(200.0)
    assert res_ok["overshoot_kw"] == pytest.approx(0.0)
    assert res_ok["overshoot_penalty_eur"] == pytest.approx(0.0)
    assert res_ok["total_capacity_cost_eur"] == pytest.approx(200.0)
    assert res_ok["reconciled"] is True

    # Annual overshoot: peak 14 kW vs contracted 10 kW -> 4 kW * 30 = 120 EUR
    res_annual = compute_nl_kwmax_and_saldering(
        {
            "import_kw": [14.0, 5.0, 12.0, 5.0],
            "month_indices": [1, 1, 2, 2],
            "fraction_of_year": 1.0,
            "contracted_kw": 10.0,
            "capacity_rate_eur_per_kw_year": 40.0,
            "overshoot_rate_eur_per_kw": 30.0,
            "overshoot_mode": "annual",
        }
    )
    assert res_annual["overshoot_kw"] == pytest.approx(4.0)
    assert res_annual["overshoot_penalty_eur"] == pytest.approx(120.0)
    assert res_annual["total_capacity_cost_eur"] == pytest.approx(520.0)
    assert res_annual["reconciled"] is True

    # Monthly overshoot: Month 1 peak=14 (overshoot 4 kW), Month 2 peak=12 (overshoot 2 kW) -> 6 kW * 30 = 180 EUR
    res_monthly = compute_nl_kwmax_and_saldering(
        {
            "import_kw": [5.0, 14.0, 5.0, 12.0],
            "month_indices": [1, 1, 2, 2],
            "fraction_of_year": 1.0,
            "contracted_kw": 10.0,
            "capacity_rate_eur_per_kw_year": 40.0,
            "overshoot_rate_eur_per_kw": 30.0,
            "overshoot_mode": "monthly",
        }
    )
    assert res_monthly["monthly_overshoots_kw"] == pytest.approx([4.0, 2.0])
    assert res_monthly["overshoot_kw"] == pytest.approx(6.0)
    assert res_monthly["overshoot_penalty_eur"] == pytest.approx(180.0)
    assert res_monthly["total_capacity_cost_eur"] == pytest.approx(580.0)
    assert res_monthly["reconciled"] is True


def test_nl_saldering_net_exporter_credits_surplus_at_feed_in() -> None:
    """When export exceeds import under full saldering, import nets to 0 and surplus earns feed-in."""
    # Import = 400 kWh, Export = 700 kWh -> netted = 400, billable_import = 0, unnetted_export = 300
    res = compute_nl_kwmax_and_saldering(
        {
            "net_import_kw": [4.0] * 100 + [-7.0] * 100,
            "fraction_of_year": 1.0,
            "contracted_kw": 10.0,
            "capacity_rate_eur_per_kw_year": 38.0,
            "import_price_eur_per_kwh": 0.25,
            "energy_tax_eur_per_kwh": 0.13,
            "saldering_ratio": 1.0,
            "feed_in_eur_per_kwh": 0.08,
            "terugleverkosten_eur_per_kwh": 0.01,
            "terugleverkosten_basis": "total_export",
        }
    )
    assert res["netted_kwh"] == pytest.approx(400.0)
    assert res["billable_import_kwh"] == pytest.approx(0.0)
    assert res["unnetted_export_kwh"] == pytest.approx(300.0)
    assert res["net_import_energy_cost_eur"] == pytest.approx(0.0)
    assert res["net_energy_tax_eur"] == pytest.approx(0.0)
    # Unnetted export credit = 300 * 0.08 = 24 EUR; terugleverkosten = 700 * 0.01 = 7 EUR -> net rev = 17 EUR
    assert res["net_export_revenue_eur"] == pytest.approx(17.0)
    assert res["total_nl_cost_eur"] == pytest.approx(380.0 - 17.0)
    assert res["reconciled"] is True


def test_nl_saldering_ratio_sweep_strictly_increases_bill_and_terugleverkosten() -> (
    None
):
    """Sweeping saldering_ratio 1.0 -> 0.5 -> 0.0 strictly increases bill when feed-in < retail+tax."""
    # Import = 1000 kWh, Export = 600 kWh
    net_import_kw = [10.0] * 100 + [-6.0] * 100
    common: dict[str, Any] = {
        "net_import_kw": net_import_kw,
        "dt_hours": 1.0,
        "fraction_of_year": 1.0,
        "contracted_kw": 10.0,
        "capacity_rate_eur_per_kw_year": 38.0,
        "overshoot_rate_eur_per_kw": 25.0,
        "import_price_eur_per_kwh": 0.25,
        "energy_tax_eur_per_kwh": 0.13,
        "feed_in_eur_per_kwh": 0.07,
        "terugleverkosten_eur_per_kwh": 0.02,
        "terugleverkosten_basis": "total_export",
    }

    r_100 = compute_nl_kwmax_and_saldering({**common, "saldering_ratio": 1.0})
    r_050 = compute_nl_kwmax_and_saldering({**common, "saldering_ratio": 0.5})
    r_000 = compute_nl_kwmax_and_saldering({**common, "saldering_ratio": 0.0})

    # Strict monotonicity across saldering phase-out
    assert (
        r_100["total_nl_cost_eur"]
        < r_050["total_nl_cost_eur"]
        < r_000["total_nl_cost_eur"]
    )

    # Check exact closed-form numbers:
    # Capacity = 10 * 38 = 380 EUR
    # Terugleverkosten (total_export basis) = 600 * 0.02 = 12 EUR in all 3 cases
    # At ratio=1.0: netted=600, billable_import=400, unnetted_export=0
    #   net_energy_tax = 400 * (0.25 + 0.13) + 12 = 152 + 12 = 164 -> total = 544 EUR
    assert r_100["netted_kwh"] == pytest.approx(600.0)
    assert r_100["terugleverkosten_eur"] == pytest.approx(12.0)
    assert r_100["total_nl_cost_eur"] == pytest.approx(544.0)

    # At ratio=0.5: netted=300, billable_import=700, unnetted_export=300
    #   net = 700*0.38 - 300*0.07 + 12 = 266 - 21 + 12 = 257 -> total = 637 EUR
    assert r_050["netted_kwh"] == pytest.approx(300.0)
    assert r_050["total_nl_cost_eur"] == pytest.approx(637.0)

    # At ratio=0.0: netted=0, billable_import=1000, unnetted_export=600
    #   net = 1000*0.38 - 600*0.07 + 12 = 380 - 42 + 12 = 350 -> total = 730 EUR
    assert r_000["netted_kwh"] == pytest.approx(0.0)
    assert r_000["total_nl_cost_eur"] == pytest.approx(730.0)

    assert r_100["reconciled"] and r_050["reconciled"] and r_000["reconciled"]

    # Unnetted export basis for terugleverkosten charges 0 when 100% netted
    r_unnetted = compute_nl_kwmax_and_saldering(
        {**common, "saldering_ratio": 1.0, "terugleverkosten_basis": "unnetted_export"}
    )
    assert r_unnetted["terugleverkosten_kwh"] == pytest.approx(0.0)
    assert r_unnetted["terugleverkosten_eur"] == pytest.approx(0.0)
    assert r_unnetted["total_nl_cost_eur"] == pytest.approx(532.0)


def test_nl_zero_import_or_export_and_equivalence_with_dynamic_bill() -> None:
    """Zero-import / zero-export handle cleanly; ratio=0, fee=0 matches dynamic bill."""
    res_export_only = compute_nl_kwmax_and_saldering(
        {
            "net_import_kw": [-5.0, -5.0],
            "import_price_eur_per_kwh": 0.25,
            "feed_in_eur_per_kwh": 0.08,
            "saldering_ratio": 1.0,
        }
    )
    assert res_export_only["total_import_kwh"] == pytest.approx(0.0)
    assert res_export_only["weighted_import_price_eur_per_kwh"] == pytest.approx(0.0)
    assert res_export_only["unnetted_export_credit_eur"] == pytest.approx(0.8)
    assert res_export_only["reconciled"] is True

    # Equivalence with compute_dynamic_energy_bill when saldering_ratio == 0 and fee == 0
    net_kw = [4.0, -2.0, 6.0, -3.0]
    nl_res = compute_nl_kwmax_and_saldering(
        {
            "net_import_kw": net_kw,
            "import_price_eur_per_kwh": [0.20, 0.22, 0.30, 0.18],
            "feed_in_eur_per_kwh": [0.06, 0.07, 0.05, 0.08],
            "energy_tax_eur_per_kwh": 0.12,
            "saldering_ratio": 0.0,
            "terugleverkosten_eur_per_kwh": 0.0,
        }
    )
    dyn_res = compute_dynamic_energy_bill(
        {
            "net_import_kw": net_kw,
            "import_price_eur_per_kwh": [0.20, 0.22, 0.30, 0.18],
            "export_price_eur_per_kwh": [0.06, 0.07, 0.05, 0.08],
            "energy_tax_eur_per_kwh": 0.12,
            "capacity_peak_cost_eur": nl_res["total_capacity_cost_eur"],
            "vat_rate": 0.0,
        }
    )
    assert nl_res["total_nl_cost_eur"] == pytest.approx(
        dyn_res["total_bill_eur"], rel=1e-12
    )


# ---------------------------------------------------------------------------
# 5. Dynamic Spot / ToU Energy Bill
# ---------------------------------------------------------------------------


def test_dynamic_energy_bill_spot_prices_vat_and_reconciliation() -> None:
    """Dynamic bill handles negative EPEX spot prices, VAT, fixed fee, and reconciles exactly."""
    # 24h profile: 12h import, 12h export including negative spot price hour
    net_kw = [2.0] * 12 + [-1.5] * 12
    import_prices = [-0.05] + [0.20] * 11 + [0.10] * 12
    export_prices = [0.08] * 24

    res = compute_dynamic_energy_bill(
        {
            "net_import_kw": net_kw,
            "dt_hours": 1.0,
            "import_price_eur_per_kwh": import_prices,
            "export_price_eur_per_kwh": export_prices,
            "energy_tax_eur_per_kwh": 0.10,
            "fixed_daily_fee_eur": 0.80,
            "capacity_peak_cost_eur": 3.50,
            "vat_rate": 0.21,
        }
    )
    expected_energy = 2.0 * (-0.05) + 11 * 2.0 * 0.20  # -0.10 + 4.40 = 4.30
    expected_export_rev = 12 * 1.5 * 0.08  # 1.44
    expected_tax = 24.0 * 0.10  # 2.40
    expected_fixed = 0.80 * 1.0
    expected_subtotal = (
        expected_energy + 3.50 + expected_fixed + expected_tax - expected_export_rev
    )
    expected_total = expected_subtotal * 1.21

    assert res["energy_cost_eur"] == pytest.approx(expected_energy)
    assert res["export_revenue_eur"] == pytest.approx(expected_export_rev)
    assert res["tax_levy_eur"] == pytest.approx(expected_tax)
    assert res["fixed_cost_eur"] == pytest.approx(expected_fixed)
    assert res["subtotal_eur"] == pytest.approx(expected_subtotal)
    assert res["total_bill_eur"] == pytest.approx(expected_total)
    assert res["reconciliation"]["all_reconciled"] is True


def test_dynamic_energy_bill_separate_import_export_and_zero_import() -> None:
    """Explicit import_kw / export_kw works and zero-import avoids division by zero."""
    res = compute_dynamic_energy_bill(
        {
            "import_kw": [0.0, 0.0],
            "export_kw": [2.0, 3.0],
            "import_price_eur_per_kwh": 0.25,
            "export_price_eur_per_kwh": 0.05,
        }
    )
    assert res["total_import_kwh"] == pytest.approx(0.0)
    assert res["total_export_kwh"] == pytest.approx(5.0)
    assert res["effective_import_rate_eur_per_kwh"] == pytest.approx(0.0)
    assert res["total_bill_eur"] == pytest.approx(-0.25)
    assert res["reconciliation"]["all_reconciled"] is True


# ---------------------------------------------------------------------------
# 6. Unified Baseline-vs-Controlled Orchestrator (8,760h & 35,040 15-min)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("country", ["NL", "BE", "SE"])
@pytest.mark.parametrize("steps_per_hour,dt_hours", [(1, 1.0), (4, 0.25)])
def test_compare_baseline_vs_controlled_annual_horizons(
    country: str,
    steps_per_hour: int,
    dt_hours: float,
) -> None:
    """Verify BESS peak-shaving & ToU savings across NL/BE/SE on 8,760 and 35,040 steps."""
    baseline, controlled, epex_prices = _build_annual_profiles(steps_per_hour)
    expected_steps = 8760 * steps_per_hour
    assert len(baseline) == expected_steps

    tariff_params: dict[str, Any] = {
        "import_price_eur_per_kwh": epex_prices,
        "export_price_eur_per_kwh": 0.06,
    }
    if country == "NL":
        tariff_params.update(
            {
                "contracted_kw": 10.0,
                "overshoot_rate_eur_per_kw": 35.0,
                "saldering_ratio": 0.0,
                "terugleverkosten_eur_per_kwh": 0.015,
            }
        )

    res = compare_tariff_baseline_vs_controlled(
        {
            "country": country.lower(),  # verify case normalization
            "baseline_net_import_kw": baseline,
            "controlled_net_import_kw": controlled,
            "dt_hours": dt_hours,
            "tariff_params": tariff_params,
        }
    )

    assert res["country"] == country
    assert res["steps"] == expected_steps
    assert res["peak_demand_reduction_kw"] > 0.0
    assert res["peak_demand_reduction_pct"] > 0.0
    assert res["capacity_charge_savings_eur"] > 0.0
    assert res["total_net_savings_eur"] > 0.0
    assert res["reconciliation"]["baseline_reconciled"] is True
    assert res["reconciliation"]["controlled_reconciled"] is True
    assert res["reconciliation"]["savings_subtotal_reconciled"] is True
    assert res["reconciliation"]["savings_total_reconciled"] is True
    assert res["reconciliation"]["all_reconciled"] is True


def test_compare_identical_profiles_zero_savings_and_fraction_override() -> None:
    """Identical baseline and controlled profiles yield exact 0.0 savings."""
    profile = [4.0, 6.0, -2.0, 5.0] * 6
    res = compare_tariff_baseline_vs_controlled(
        {
            "country": "NL",
            "baseline_net_import_kw": profile,
            "controlled_net_import_kw": profile,
            "tariff_params": {"fraction_of_year": 0.25},
        }
    )
    assert res["peak_demand_reduction_kw"] == pytest.approx(0.0)
    assert res["capacity_charge_savings_eur"] == pytest.approx(0.0)
    assert res["energy_arbitrage_savings_eur"] == pytest.approx(0.0)
    assert res["total_net_savings_eur"] == pytest.approx(0.0)
    assert res["reconciliation"]["all_reconciled"] is True


def test_multi_year_24_month_capacity_billing_be_se_and_nl() -> None:
    """2-year (17,520h) profiles bill all 24 chronological months without month-key collisions."""
    year1_be = [3.0] * 8760
    year2_be = [6.0] * 8760
    series_2yr = year1_be + year2_be
    be_rate = 48.0

    be_res = compute_be_vreg_capacity_tariff(
        {
            "import_kw": series_2yr,
            "dt_hours": 1.0,
            "capacity_rate_eur_per_kw_year": be_rate,
        }
    )
    assert be_res["months_covered"] == 24
    assert be_res["proration_factor"] == pytest.approx(2.0)
    assert [row["month"] for row in be_res["monthly_breakdown"]] == list(
        range(1, 13)
    ) * 2
    assert [row["billed_peak_kw"] for row in be_res["monthly_breakdown"][:12]] == (
        pytest.approx([3.0] * 12)
    )
    assert [row["billed_peak_kw"] for row in be_res["monthly_breakdown"][12:]] == (
        pytest.approx([6.0] * 12)
    )
    assert be_res["billed_peak_kw"] == pytest.approx(4.5)
    assert be_res["annual_capacity_cost_eur"] == pytest.approx(
        (12 * 3.0 + 12 * 6.0) * (be_rate / 12.0)
    )
    assert be_res["reconciled"] is True

    se_rate = 7.0
    se_res = compute_se_effektavgift_tariff(
        {
            "import_kw": series_2yr,
            "dt_hours": 1.0,
            "top_k": 3,
            "distinct_days": True,
            "off_peak_weight": 1.0,
            "capacity_rate_eur_per_kw_month": se_rate,
        }
    )
    assert se_res["months_covered"] == 24
    assert len(se_res["monthly_billed_peak_kw"]) == 24
    assert se_res["monthly_billed_peak_kw"][:12] == pytest.approx([3.0] * 12)
    assert se_res["monthly_billed_peak_kw"][12:] == pytest.approx([6.0] * 12)
    assert se_res["total_capacity_cost_eur"] == pytest.approx(
        (12 * 3.0 + 12 * 6.0) * se_rate
    )
    assert se_res["reconciled"] is True

    # NL monthly overshoot across 2 years: Jan Yr1 spikes to 12 kW (+2), Jan Yr2 spikes to 15 kW (+5)
    nl_series = [5.0] * 17520
    nl_series[10] = 12.0  # Year 1 January
    nl_series[8760 + 10] = 15.0  # Year 2 January
    nl_res = compute_nl_kwmax_and_saldering(
        {
            "import_kw": nl_series,
            "dt_hours": 1.0,
            "contracted_kw": 10.0,
            "overshoot_rate_eur_per_kw": 25.0,
            "overshoot_mode": "monthly",
        }
    )
    assert len(nl_res["monthly_overshoots_kw"]) == 24
    assert nl_res["monthly_overshoots_kw"][0] == pytest.approx(2.0)
    assert nl_res["monthly_overshoots_kw"][12] == pytest.approx(5.0)
    assert nl_res["overshoot_kw"] == pytest.approx(7.0)
    assert nl_res["overshoot_penalty_eur"] == pytest.approx(175.0)
    assert nl_res["reconciled"] is True


def test_leap_year_366_day_dec31_spike_stays_in_december() -> None:
    """366-day leap-year profiles (8,784h & 35,136 15-min) map Dec 31 to month 12, not Jan."""
    leap_hourly = [3.0] * 8784
    leap_hourly[365 * 24 + 12] = 12.0  # Dec 31 12:00 (day index 365)

    be_res = compute_be_vreg_capacity_tariff(
        {
            "import_kw": leap_hourly,
            "dt_hours": 1.0,
            "capacity_rate_eur_per_kw_year": 48.0,
        }
    )
    assert be_res["months_covered"] == 12
    assert [row["month"] for row in be_res["monthly_breakdown"]] == list(range(1, 13))
    assert be_res["monthly_breakdown"][0]["actual_peak_kw"] == pytest.approx(3.0)
    assert be_res["monthly_breakdown"][11]["actual_peak_kw"] == pytest.approx(12.0)
    assert be_res["reconciled"] is True

    # 366-day 15-min series (35,136 steps) defaults to dt_hours=0.25 and keeps Dec 31 in Dec
    leap_15m = [3.0] * 35136
    leap_15m[365 * 96 + 48] = 12.0
    be_15m_res = compute_be_vreg_capacity_tariff(
        {
            "import_kw": leap_15m,
            "capacity_rate_eur_per_kw_year": 48.0,
        }
    )
    assert be_15m_res["months_covered"] == 12
    assert be_15m_res["monthly_breakdown"][0]["actual_peak_kw"] == pytest.approx(3.0)
    assert be_15m_res["monthly_breakdown"][11]["actual_peak_kw"] == pytest.approx(12.0)
    assert be_15m_res["reconciled"] is True

    se_res = compute_se_effektavgift_tariff(
        {
            "import_kw": leap_hourly,
            "dt_hours": 1.0,
            "top_k": 1,
            "off_peak_weight": 1.0,
            "capacity_rate_eur_per_kw_month": 7.0,
        }
    )
    assert se_res["months_covered"] == 12
    assert se_res["monthly_billed_peak_kw"][0] == pytest.approx(3.0)
    assert se_res["monthly_billed_peak_kw"][11] == pytest.approx(12.0)
    assert se_res["reconciled"] is True

    nl_res = compute_nl_kwmax_and_saldering(
        {
            "import_kw": leap_hourly,
            "dt_hours": 1.0,
            "contracted_kw": 10.0,
            "overshoot_rate_eur_per_kw": 25.0,
            "overshoot_mode": "monthly",
        }
    )
    assert len(nl_res["monthly_overshoots_kw"]) == 12
    assert nl_res["monthly_overshoots_kw"][0] == pytest.approx(0.0)
    assert nl_res["monthly_overshoots_kw"][11] == pytest.approx(2.0)
    assert nl_res["reconciled"] is True


def test_be_vreg_rolling_12m_window_advances_across_13_plus_months() -> None:
    """BE VREG 12-month rolling window drops Year 1 months once horizon exceeds 12 months."""
    # 15 consecutive billing periods: Yr1 Jan=10.0, Yr1 Feb..Dec=4.0, Yr2 Jan=4.0, Yr2 Feb=16.0, Yr2 Mar=4.0
    period_peaks = [10.0] + [4.0] * 11 + [4.0, 16.0, 4.0]
    month_indices = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 1, 2, 3]
    res = compute_be_vreg_capacity_tariff(
        {
            "import_kw": period_peaks,
            "month_indices": month_indices,
            "capacity_rate_eur_per_kw_year": 48.0,
        }
    )
    assert res["months_covered"] == 15
    assert res["proration_factor"] == pytest.approx(15.0 / 12.0)
    # Index 11 (Yr1 Dec): [10.0] + [4.0]*11 -> 54 / 12 = 4.5 kW
    assert res["monthly_breakdown"][11]["rolling_12m_avg_peak_kw"] == pytest.approx(4.5)
    # Index 12 (Yr2 Jan, 13th month): Yr1 Jan (10.0) drops out -> [4.0]*12 -> 4.0 kW
    assert res["monthly_breakdown"][12]["rolling_12m_avg_peak_kw"] == pytest.approx(4.0)
    # Index 13 (Yr2 Feb, 14th month): [4.0]*11 + [16.0] -> 60 / 12 = 5.0 kW
    assert res["monthly_breakdown"][13]["rolling_12m_avg_peak_kw"] == pytest.approx(5.0)
    # Index 14 (Yr2 Mar, 15th month): [4.0]*10 + [16.0, 4.0] -> 60 / 12 = 5.0 kW
    assert res["monthly_breakdown"][14]["rolling_12m_avg_peak_kw"] == pytest.approx(5.0)
    assert res["reconciled"] is True


def test_compare_net_exporter_savings_pct_sign_matches_savings_direction() -> None:
    """Positive revenue gain for a net-exporting prosumer yields positive total_net_savings_pct."""
    # Baseline exports 10 kW at low price (0.10 EUR/kWh); controlled shifts export to high price (0.20 EUR/kWh)
    baseline = [-10.0, 0.0] * 12
    controlled = [0.0, -10.0] * 12
    export_prices = [0.10, 0.20] * 12
    params: dict[str, Any] = {
        "import_price_eur_per_kwh": 0.25,
        "export_price_eur_per_kwh": export_prices,
        "energy_tax_eur_per_kwh": 0.0,
        "fixed_daily_fee_eur": 0.0,
        "min_billing_peak_kw": 0.0,
        "capacity_rate_eur_per_kw_year": 0.0,
        "vat_rate": 0.0,
    }

    res_gain = compare_tariff_baseline_vs_controlled(
        {
            "country": "BE",
            "baseline_net_import_kw": baseline,
            "controlled_net_import_kw": controlled,
            "dt_hours": 1.0,
            "tariff_params": params,
        }
    )
    # Baseline bill = -12.0 EUR, controlled bill = -24.0 EUR -> savings = +12.0 EUR (+100%)
    assert res_gain["baseline_bill"]["total_bill_eur"] == pytest.approx(-12.0)
    assert res_gain["controlled_bill"]["total_bill_eur"] == pytest.approx(-24.0)
    assert res_gain["total_net_savings_eur"] == pytest.approx(12.0)
    assert res_gain["total_net_savings_pct"] > 0.0
    assert res_gain["total_net_savings_pct"] == pytest.approx(100.0)
    assert res_gain["reconciliation"]["all_reconciled"] is True

    # Reverse direction: losing export revenue yields negative total_net_savings_pct
    res_loss = compare_tariff_baseline_vs_controlled(
        {
            "country": "BE",
            "baseline_net_import_kw": controlled,
            "controlled_net_import_kw": baseline,
            "dt_hours": 1.0,
            "tariff_params": params,
        }
    )
    assert res_loss["baseline_bill"]["total_bill_eur"] == pytest.approx(-24.0)
    assert res_loss["total_net_savings_eur"] == pytest.approx(-12.0)
    assert res_loss["total_net_savings_pct"] == pytest.approx(-50.0)
    assert res_loss["reconciliation"]["all_reconciled"] is True


# ---------------------------------------------------------------------------
# 7. Strict NaN / Inf / bool / negative / domain validation tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_val", [float("nan"), float("inf"), float("-inf"), True, False, "1.0"]
)
def test_rejects_nan_inf_bool_and_non_numeric_inputs(bad_val: Any) -> None:
    """All functions strictly reject NaN, Inf, bool, and non-numeric scalars/elements."""
    with pytest.raises(ValueError):
        compute_be_vreg_capacity_tariff({"import_kw": [bad_val]})
    with pytest.raises(ValueError):
        compute_be_vreg_capacity_tariff({"import_kw": [1.0], "dt_hours": bad_val})
    with pytest.raises(ValueError):
        compute_se_effektavgift_tariff({"import_kw": [1.0], "off_peak_weight": bad_val})
    with pytest.raises(ValueError):
        compute_nl_kwmax_and_saldering({"import_kw": [1.0], "saldering_ratio": bad_val})
    with pytest.raises(ValueError):
        compute_dynamic_energy_bill(
            {"net_import_kw": [1.0], "import_price_eur_per_kwh": bad_val}
        )


def test_rejects_negative_and_domain_violations() -> None:
    """Reject negative non-negative params, invalid enums, lengths, and non-dicts."""
    # Non-dict payloads
    with pytest.raises(ValueError):
        compute_be_vreg_capacity_tariff("not-a-dict")  # type: ignore[arg-type]

    # Missing required series / keys
    with pytest.raises(ValueError):
        compute_be_vreg_capacity_tariff({})
    with pytest.raises(ValueError):
        compute_nl_kwmax_and_saldering({})
    with pytest.raises(ValueError):
        compute_dynamic_energy_bill({"net_import_kw": [1.0]})

    # Empty / string-as-sequence / negative import_kw
    with pytest.raises(ValueError):
        compute_be_vreg_capacity_tariff({"import_kw": []})
    with pytest.raises(ValueError):
        compute_be_vreg_capacity_tariff({"import_kw": "1234"})
    with pytest.raises(ValueError):
        compute_be_vreg_capacity_tariff({"import_kw": [-1.0]})
    with pytest.raises(ValueError):
        compute_be_vreg_capacity_tariff({"import_kw": [1.0], "dt_hours": 0.0})
    with pytest.raises(ValueError):
        compute_be_vreg_capacity_tariff({"import_kw": [1.0], "dt_hours": -0.5})
    with pytest.raises(ValueError):
        compute_be_vreg_capacity_tariff(
            {"import_kw": [1.0, 2.0], "month_indices": [1, 13]}
        )
    with pytest.raises(ValueError):
        compute_be_vreg_capacity_tariff(
            {"import_kw": [1.0, 2.0], "month_indices": [1, True]}
        )
    with pytest.raises(ValueError):
        compute_be_vreg_capacity_tariff(
            {"import_kw": [1.0, 2.0], "month_indices": "12"}
        )
    with pytest.raises(ValueError):
        compute_be_vreg_capacity_tariff({"import_kw": [1.0, 2.0], "month_indices": []})
    with pytest.raises(ValueError):
        compute_be_vreg_capacity_tariff({"import_kw": [1.0, 2.0], "month_indices": [1]})
    # Sub-15-min non-divisor and non-multiple
    with pytest.raises(ValueError):
        compute_be_vreg_capacity_tariff({"import_kw": [1.0, 2.0], "dt_hours": 0.1})
    with pytest.raises(ValueError):
        compute_be_vreg_capacity_tariff(
            {"import_kw": [1.0, 2.0], "dt_hours": 1.0 / 12.0}
        )

    # SE-specific validation
    with pytest.raises(ValueError):
        compute_se_effektavgift_tariff({"import_kw": [1.0], "dt_hours": 2.0})
    with pytest.raises(ValueError):
        compute_se_effektavgift_tariff({"import_kw": [1.0, 2.0], "dt_hours": 0.3})
    with pytest.raises(ValueError):
        compute_se_effektavgift_tariff({"import_kw": [1.0, 2.0], "dt_hours": 0.25})
    with pytest.raises(ValueError):
        compute_se_effektavgift_tariff({"import_kw": [1.0], "top_k": 0})
    with pytest.raises(ValueError):
        compute_se_effektavgift_tariff({"import_kw": [1.0], "top_k": True})
    with pytest.raises(ValueError):
        compute_se_effektavgift_tariff({"import_kw": [1.0], "distinct_days": 1})
    with pytest.raises(ValueError):
        compute_se_effektavgift_tariff({"import_kw": [1.0], "off_peak_hours": "22"})
    with pytest.raises(ValueError):
        compute_se_effektavgift_tariff({"import_kw": [1.0], "off_peak_hours": [24]})
    with pytest.raises(ValueError):
        compute_se_effektavgift_tariff(
            {"import_kw": [1.0] * 4, "dt_hours": 0.25, "month_indices": [1, 2]}
        )
    with pytest.raises(ValueError):
        compute_se_effektavgift_tariff(
            {"import_kw": [1.0] * 4, "dt_hours": 0.25, "day_indices": [0, 1]}
        )
    with pytest.raises(ValueError):
        compute_se_effektavgift_tariff(
            {"import_kw": [1.0] * 4, "dt_hours": 0.25, "hour_of_day": [0, 1]}
        )

    # NL-specific validation
    with pytest.raises(ValueError):
        compute_nl_kwmax_and_saldering({"import_kw": [1.0], "saldering_ratio": 1.1})
    with pytest.raises(ValueError):
        compute_nl_kwmax_and_saldering({"import_kw": [1.0], "saldering_ratio": -0.1})
    with pytest.raises(ValueError):
        compute_nl_kwmax_and_saldering({"import_kw": [1.0], "overshoot_mode": "weekly"})
    with pytest.raises(ValueError):
        compute_nl_kwmax_and_saldering(
            {"import_kw": [1.0], "terugleverkosten_basis": "net_import"}
        )
    with pytest.raises(ValueError):
        compute_nl_kwmax_and_saldering({"import_kw": [1.0, 2.0], "export_kw": [0.5]})

    # Dynamic bill validation
    with pytest.raises(ValueError):
        compute_dynamic_energy_bill(
            {
                "net_import_kw": [1.0, 2.0],
                "import_price_eur_per_kwh": [0.2],
            }
        )
    with pytest.raises(ValueError):
        compute_dynamic_energy_bill(
            {
                "net_import_kw": [1.0],
                "import_price_eur_per_kwh": 0.2,
                "vat_rate": -0.05,
            }
        )

    # Orchestrator validation
    with pytest.raises(ValueError):
        compare_tariff_baseline_vs_controlled(
            {
                "country": 123,
                "baseline_net_import_kw": [1.0],
                "controlled_net_import_kw": [1.0],
            }
        )
    with pytest.raises(ValueError):
        compare_tariff_baseline_vs_controlled(
            {
                "country": "DE",
                "baseline_net_import_kw": [1.0],
                "controlled_net_import_kw": [1.0],
            }
        )
    with pytest.raises(ValueError):
        compare_tariff_baseline_vs_controlled(
            {
                "country": "NL",
                "controlled_net_import_kw": [1.0],
            }
        )
    with pytest.raises(ValueError):
        compare_tariff_baseline_vs_controlled(
            {
                "country": "NL",
                "baseline_net_import_kw": [1.0],
            }
        )
    with pytest.raises(ValueError):
        compare_tariff_baseline_vs_controlled(
            {
                "country": "NL",
                "baseline_net_import_kw": [1.0, 2.0],
                "controlled_net_import_kw": [1.0],
            }
        )
    with pytest.raises(ValueError):
        compare_tariff_baseline_vs_controlled(
            {
                "country": "NL",
                "baseline_net_import_kw": [1.0],
                "controlled_net_import_kw": [1.0],
                "tariff_params": "invalid",
            }
        )
