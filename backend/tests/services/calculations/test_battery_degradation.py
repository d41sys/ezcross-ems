"""Unit and annual-horizon tests for ASTM E1049-85 battery degradation & LCOS engine."""

from __future__ import annotations

import ast
import math
import sys
from pathlib import Path
from typing import Any

import pytest

from app.services.calculations import battery_degradation as bd
from app.services.calculations.battery_degradation import (
    CHEMISTRY_DEFAULTS,
    GAS_CONSTANT_J_PER_MOL_K,
    compute_arrhenius_acceleration,
    compute_battery_aging,
    compute_wear_cost_and_lcos,
    count_rainflow_cycles,
    evaluate_battery_degradation,
)


# ---------------------------------------------------------------------------
# Helpers for synthetic annual SoC profiles
# ---------------------------------------------------------------------------
def _make_annual_soc_profile(steps: int, dt_hours: float) -> list[float]:
    """Generate a realistic deterministic annual BESS SoC profile in [0.05, 0.95]."""
    profile: list[float] = []
    for idx in range(steps):
        hour = idx * dt_hours
        daily = 0.32 * math.sin(2.0 * math.pi * hour / 24.0)
        intraday = 0.09 * math.sin(2.0 * math.pi * hour / 6.0 + 0.4)
        seasonal = 0.04 * math.cos(2.0 * math.pi * hour / 8760.0)
        soc = min(0.95, max(0.05, 0.50 + daily + intraday + seasonal))
        profile.append(soc)
    return profile


# ---------------------------------------------------------------------------
# 1. AST Stdlib Purity Guard
# ---------------------------------------------------------------------------
def test_module_imports_strictly_stdlib_only() -> None:
    """battery_degradation.py must import only pure Python stdlib modules (no DB/IO/3rd-party)."""
    module_path = Path(bd.__file__).resolve()
    tree = ast.parse(module_path.read_text(encoding="utf-8"))

    allowed_roots = {"__future__", "math", "collections", "typing"}
    imported_roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported_roots.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, (
                "Relative imports are forbidden in pure calc modules"
            )
            assert node.module is not None
            imported_roots.add(node.module.split(".")[0])

    assert imported_roots <= allowed_roots
    assert (imported_roots - {"__future__"}) <= sys.stdlib_module_names


# ---------------------------------------------------------------------------
# 2. ASTM E1049-85 Rainflow Cycle Counting
# ---------------------------------------------------------------------------
def test_rainflow_astm_e1049_85_published_benchmark() -> None:
    """Published ASTM E1049-85 Fig. 5 sequence [-2, 1, -3, 5, -1, 3, -4, 4, -2]."""
    raw = [-2.0, 1.0, -3.0, 5.0, -1.0, 3.0, -4.0, 4.0, -2.0]
    lo, hi = min(raw), max(raw)  # -4.0, 5.0 -> span = 9.0
    span = hi - lo
    soc_series = [(x - lo) / span for x in raw]

    result = count_rainflow_cycles({"soc_series": soc_series})

    assert result["method"] == "ASTM_E1049_85_4POINT"
    assert result["sample_count"] == 9
    assert result["turning_point_count"] == 9
    assert result["full_cycle_count"] == 1
    assert result["half_cycle_count"] == 6
    assert result["total_cycle_count"] == pytest.approx(4.0, rel=1e-12)
    assert result["excursion_reconciled"] is True

    full_cycles = [c for c in result["cycles"] if c["weight"] == 1.0]
    half_cycles = [c for c in result["cycles"] if c["weight"] == 0.5]

    assert len(full_cycles) == 1
    assert full_cycles[0]["dod"] == pytest.approx(4.0 / span, rel=1e-12)
    assert full_cycles[0]["mean_soc"] == pytest.approx((1.0 - lo) / span, rel=1e-12)
    assert full_cycles[0]["count"] == 1.0

    half_dods_scaled = sorted(round(c["dod"] * span, 9) for c in half_cycles)
    assert half_dods_scaled == [3.0, 4.0, 6.0, 8.0, 8.0, 9.0]
    assert all(c["count"] == 0.5 for c in half_cycles)

    # Total excursion = 3+4+8+6+4+7+8+6 = 46 -> EFC = (46 / 2) / 9 = 23 / 9
    assert result["equivalent_full_cycles"] == pytest.approx(23.0 / span, rel=1e-12)
    assert result["max_dod"] == pytest.approx(1.0, rel=1e-12)
    assert result["mean_dod"] == pytest.approx((23.0 / span) / 4.0, rel=1e-12)


def test_rainflow_filters_collinear_and_flat_points() -> None:
    """Flat plateaus and monotonic intermediate points are stripped while conserving excursion."""
    soc = [0.2, 0.2, 0.4, 0.6, 0.8, 0.8, 0.5, 0.2, 0.2]
    result = count_rainflow_cycles({"soc_series": soc})

    assert result["turning_point_count"] == 3
    assert result["full_cycle_count"] == 0
    assert result["half_cycle_count"] == 2
    assert result["equivalent_full_cycles"] == pytest.approx(0.6, rel=1e-12)
    assert result["excursion_reconciled"] is True


def test_rainflow_constant_profile_zero_cycles() -> None:
    """Flat SoC series yields zero cycles and exact zero-excursion reconciliation."""
    result = count_rainflow_cycles({"soc_series": [0.5, 0.5, 0.5, 0.5]})

    assert result["cycles"] == []
    assert result["full_cycle_count"] == 0
    assert result["half_cycle_count"] == 0
    assert result["equivalent_full_cycles"] == 0.0
    assert result["max_dod"] == 0.0
    assert result["mean_dod"] == 0.0
    assert result["total_excursion"] == 0.0
    assert result["excursion_reconciled"] is True


def test_rainflow_two_point_monotonic_segment() -> None:
    """Two-point SoC series emits a single residual half-cycle."""
    result = count_rainflow_cycles({"soc_series": [0.1, 0.9]})

    assert result["full_cycle_count"] == 0
    assert result["half_cycle_count"] == 1
    assert result["equivalent_full_cycles"] == pytest.approx(0.4, rel=1e-12)
    assert result["excursion_reconciled"] is True


def test_rainflow_periodic_constant_amplitude_counts_full_cycles() -> None:
    """Repeated equal-amplitude BESS cycling extracts closed full cycles."""
    soc = [0.1, 0.9, 0.1, 0.9, 0.1, 0.9, 0.1]
    result = count_rainflow_cycles({"soc_series": soc})

    assert result["full_cycle_count"] == 2
    assert result["half_cycle_count"] == 2
    assert result["equivalent_full_cycles"] == pytest.approx(2.4, rel=1e-12)
    assert result["excursion_reconciled"] is True


def test_rainflow_8760_hourly_annual_profile_reconciles() -> None:
    """8,760-step hourly annual SoC profile reconciles excursion cleanly."""
    soc = _make_annual_soc_profile(8760, 1.0)
    result = count_rainflow_cycles({"soc_series": soc})

    assert result["sample_count"] == 8760
    assert result["full_cycle_count"] > 300
    assert result["equivalent_full_cycles"] > 100.0
    assert result["excursion_reconciled"] is True


def test_rainflow_35040_quarter_hour_annual_profile_reconciles() -> None:
    """35,040-step 15-min MTU annual SoC profile reconciles excursion cleanly."""
    soc = _make_annual_soc_profile(35040, 0.25)
    result = count_rainflow_cycles({"soc_series": soc})

    assert result["sample_count"] == 35040
    assert result["full_cycle_count"] > 300
    assert result["equivalent_full_cycles"] > 100.0
    assert result["excursion_reconciled"] is True


def test_rainflow_irregular_pseudo_random_sequence_conserves_excursion() -> None:
    """Irregular non-periodic SoC sequence with spikes and plateaus conserves excursion."""
    state = 42
    soc: list[float] = []
    for idx in range(2000):
        if idx % 17 == 0 and soc:
            soc.append(soc[-1])  # plateau
            continue
        state = (1103515245 * state + 12345) & 0x7FFFFFFF
        soc.append(state / float(0x7FFFFFFF))

    result = count_rainflow_cycles({"soc_series": soc})
    assert result["full_cycle_count"] > 500
    assert result["excursion_reconciled"] is True
    assert all(
        0.0 <= c["dod"] <= 1.0 and 0.0 <= c["mean_soc"] <= 1.0 for c in result["cycles"]
    )


# ---------------------------------------------------------------------------
# 3. Arrhenius Thermal Acceleration
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("chemistry", ["LFP", "NMC", "NCA", "LTO"])
def test_arrhenius_monotonicity_and_reference_identity(chemistry: str) -> None:
    """Arrhenius factor equals 1.0 at T_ref=25 C and strictly increases with temperature."""
    cold = compute_arrhenius_acceleration(
        {"temperature_c": 10.0, "chemistry": chemistry}
    )
    ref = compute_arrhenius_acceleration(
        {"temperature_c": 25.0, "chemistry": chemistry}
    )
    hot = compute_arrhenius_acceleration(
        {"temperature_c": 45.0, "chemistry": chemistry}
    )

    assert ref["acceleration_factor"] == pytest.approx(1.0, rel=1e-12)
    assert ref["calendar_acceleration"] == pytest.approx(1.0, rel=1e-12)
    assert ref["cycle_acceleration"] == pytest.approx(1.0, rel=1e-12)
    assert (
        hot["acceleration_factor"]
        > ref["acceleration_factor"]
        > cold["acceleration_factor"]
        > 0.0
    )
    assert (
        hot["calendar_acceleration"]
        > ref["calendar_acceleration"]
        > cold["calendar_acceleration"]
        > 0.0
    )

    ea_cyc = CHEMISTRY_DEFAULTS[chemistry]["ea_cyc_j_per_mol"]
    expected_hot = math.exp(
        -(ea_cyc / GAS_CONSTANT_J_PER_MOL_K)
        * ((1.0 / (45.0 + 273.15)) - (1.0 / (25.0 + 273.15)))
    )
    assert hot["cycle_acceleration"] == pytest.approx(expected_hot, rel=1e-12)


def test_arrhenius_calendar_mode_and_custom_activation_energy() -> None:
    """Explicit mode='calendar' and explicit activation_energy_j_per_mol work as specified."""
    cal = compute_arrhenius_acceleration(
        {"temperature_c": 40.0, "chemistry": "nmc", "mode": "calendar"}
    )
    assert cal["chemistry"] == "NMC"
    assert cal["mode"] == "calendar"
    assert cal["acceleration_factor"] == pytest.approx(
        cal["calendar_acceleration"], rel=1e-12
    )

    custom = compute_arrhenius_acceleration(
        {
            "temperature_c": 35.0,
            "reference_temp_c": 20.0,
            "activation_energy_j_per_mol": 50_000.0,
        }
    )
    assert custom["mode"] == "custom"
    expected = math.exp(
        -(50_000.0 / GAS_CONSTANT_J_PER_MOL_K) * ((1.0 / 308.15) - (1.0 / 293.15))
    )
    assert custom["acceleration_factor"] == pytest.approx(expected, rel=1e-12)


# ---------------------------------------------------------------------------
# 4. Dual Calendar + Cycle Aging
# ---------------------------------------------------------------------------
def test_aging_chemistry_ordering_lfp_beats_nmc() -> None:
    """Under identical cycling and temperature, LTO < LFP < NMC < NCA degradation."""
    soc = _make_annual_soc_profile(720, 1.0)
    results = {
        chem: compute_battery_aging(
            {
                "soc_series": soc,
                "dt_hours": 1.0,
                "capacity_kwh": 200.0,
                "chemistry": chem,
                "ambient_temp_c": 25.0,
            }
        )
        for chem in ("LTO", "LFP", "NMC", "NCA")
    }

    assert (
        results["LTO"]["fade_cycle"]
        < results["LFP"]["fade_cycle"]
        < results["NMC"]["fade_cycle"]
        < results["NCA"]["fade_cycle"]
    )
    assert (
        results["LTO"]["total_fade"]
        < results["LFP"]["total_fade"]
        < results["NMC"]["total_fade"]
        < results["NCA"]["total_fade"]
    )
    assert results["LFP"]["eol_years"] > results["NMC"]["eol_years"]


def test_aging_thermal_and_time_series_temperature_jensen() -> None:
    """Aging increases with temperature; oscillating temp exceeds mean-temp acceleration."""
    soc = [0.1, 0.9, 0.1, 0.9, 0.1, 0.9]
    base = {
        "soc_series": soc,
        "dt_hours": 1.0,
        "capacity_kwh": 100.0,
        "chemistry": "NMC",
    }

    cold = compute_battery_aging({**base, "ambient_temp_c": 10.0})
    ref = compute_battery_aging({**base, "ambient_temp_c": 25.0})
    hot = compute_battery_aging({**base, "ambient_temp_c": 45.0})

    assert hot["fade_calendar"] > ref["fade_calendar"] > cold["fade_calendar"] > 0.0
    assert hot["fade_cycle"] > ref["fade_cycle"] > cold["fade_cycle"] > 0.0

    # Oscillating 5 C / 45 C (mean = 25 C) accelerates strictly more than constant 25 C
    osc_len_n = compute_battery_aging(
        {**base, "ambient_temp_c": [5.0, 45.0, 5.0, 45.0, 5.0, 45.0]}
    )
    assert osc_len_n["mean_temp_c"] == pytest.approx(25.0, rel=1e-12)
    assert osc_len_n["calendar_arrhenius_factor"] > ref["calendar_arrhenius_factor"]
    assert osc_len_n["fade_cycle"] > ref["fade_cycle"]

    # Length N - 1 temperature series is also supported
    osc_len_n_minus_1 = compute_battery_aging(
        {**base, "ambient_temp_c": [25.0] * (len(soc) - 1)}
    )
    assert osc_len_n_minus_1["total_fade"] == pytest.approx(
        ref["total_fade"], rel=1e-12
    )


def test_aging_dod_nonlinearity_crate_and_mean_soc_stress() -> None:
    """Deep cycling, higher C-rate, and higher storage SoC each accelerate degradation."""
    # Same EFC = 0.8: 1 cycle at 0.8 DoD vs 2 cycles at 0.4 DoD
    deep_soc = [0.1, 0.9, 0.1]
    shallow_soc = [0.3, 0.7, 0.3, 0.7, 0.3]
    deep = compute_battery_aging(
        {
            "soc_series": deep_soc,
            "dt_hours": 1.0,
            "capacity_kwh": 100.0,
            "chemistry": "LFP",
        }
    )
    shallow = compute_battery_aging(
        {
            "soc_series": shallow_soc,
            "dt_hours": 1.0,
            "capacity_kwh": 100.0,
            "chemistry": "LFP",
        }
    )
    assert deep["rainflow"]["equivalent_full_cycles"] == pytest.approx(
        shallow["rainflow"]["equivalent_full_cycles"], rel=1e-12
    )
    assert deep["fade_cycle"] > shallow["fade_cycle"]

    # Higher C-rate (shorter dt_hours for same SoC step) increases cycle fade
    fast = compute_battery_aging(
        {
            "soc_series": deep_soc,
            "dt_hours": 0.25,
            "capacity_kwh": 100.0,
            "chemistry": "LFP",
        }
    )
    slow = compute_battery_aging(
        {
            "soc_series": deep_soc,
            "dt_hours": 2.0,
            "capacity_kwh": 100.0,
            "chemistry": "LFP",
        }
    )
    assert fast["mean_active_c_rate"] > slow["mean_active_c_rate"]
    assert fast["fade_cycle"] > slow["fade_cycle"]

    # High storage SoC accelerates calendar aging relative to low storage SoC
    high_soc = compute_battery_aging(
        {
            "soc_series": [0.9, 0.9, 0.9],
            "dt_hours": 1.0,
            "capacity_kwh": 100.0,
            "horizon_years": 1.0,
        }
    )
    low_soc = compute_battery_aging(
        {
            "soc_series": [0.1, 0.1, 0.1],
            "dt_hours": 1.0,
            "capacity_kwh": 100.0,
            "horizon_years": 1.0,
        }
    )
    assert high_soc["fade_calendar"] > low_soc["fade_calendar"]


def test_aging_zero_cycling_zero_fade_and_already_eol_edge_cases() -> None:
    """Zero-cycling, zero-fade, already-at-EoL, and extreme-fade clamping behave cleanly."""
    # 1. Pure calendar aging (zero cycling)
    pure_cal = compute_battery_aging(
        {
            "soc_series": [0.5, 0.5, 0.5, 0.5],
            "dt_hours": 1.0,
            "capacity_kwh": 100.0,
            "chemistry": "LFP",
            "horizon_years": 1.0,
        }
    )
    assert pure_cal["fade_cycle"] == 0.0
    assert pure_cal["energy_throughput_kwh"] == 0.0
    assert pure_cal["fade_calendar"] == pytest.approx(
        CHEMISTRY_DEFAULTS["LFP"]["k_cal_per_year"], rel=1e-12
    )
    assert pure_cal["eol_years"] == pytest.approx(
        0.20 / CHEMISTRY_DEFAULTS["LFP"]["k_cal_per_year"], rel=1e-12
    )
    assert pure_cal["throughput_reconciled"] is True
    assert pure_cal["fade_reconciled"] is True

    # 2. Zero fade -> eol_years is None, resistance factor == 1.0
    zero_fade = compute_battery_aging(
        {
            "soc_series": [0.2, 0.8, 0.2],
            "dt_hours": 1.0,
            "capacity_kwh": 100.0,
            "chemistry": "LFP",
            "chemistry_overrides": {"k_cal_per_year": 0.0, "k_cyc_per_efc": 0.0},
        }
    )
    assert zero_fade["is_reference_chemistry_preset"] is False
    assert zero_fade["total_fade"] == 0.0
    assert zero_fade["final_soh"] == 1.0
    assert zero_fade["eol_years"] is None
    assert zero_fade["internal_resistance_factor"] == 1.0

    # 3. Initial SoH already <= eol_soh -> eol_years == 0.0
    already_eol = compute_battery_aging(
        {
            "soc_series": [0.5, 0.5],
            "dt_hours": 1.0,
            "capacity_kwh": 100.0,
            "initial_soh": 0.78,
            "eol_soh": 0.80,
        }
    )
    assert already_eol["eol_years"] == 0.0

    # 4. Extreme fade clamps final_soh at 0.0 without negative values
    extreme = compute_battery_aging(
        {
            "soc_series": [0.5, 0.5],
            "dt_hours": 1.0,
            "capacity_kwh": 100.0,
            "horizon_years": 200.0,
            "ambient_temp_c": 60.0,
        }
    )
    assert extreme["final_soh"] == 0.0
    assert extreme["effective_fade"] == pytest.approx(1.0, rel=1e-12)


# ---------------------------------------------------------------------------
# 5. Marginal Cycling Wear Cost & Discounted LCOS
# ---------------------------------------------------------------------------
def test_wear_cost_and_lcos_exact_analytical_values() -> None:
    """Verify marginal wear cost and undiscounted/discounted LCOS against closed-form math."""
    res = compute_wear_cost_and_lcos(
        {
            "capex_eur": 30_000.0,
            "replacement_cost_eur": 30_000.0,
            "fade_cycle": 0.04,
            "energy_throughput_kwh": 100_000.0,
            "annual_discharged_kwh": 100_000.0,
            "annual_opex_eur": 500.0,
            "charging_price_eur_per_mwh": 40.0,
            "round_trip_efficiency": 0.80,
            "discount_rate": 0.0,
            "project_life_years": 10,
            "annual_fade_rate": 0.0,
            "eol_soh": 0.80,
            "residual_value_eur": 3_000.0,
        }
    )

    # Wear cost: 30,000 * (0.04 / 0.20) / 100,000 = 0.06 EUR/kWh = 60 EUR/MWh
    assert res["marginal_wear_cost_eur_per_kwh"] == pytest.approx(0.06, rel=1e-12)
    assert res["marginal_wear_cost_eur_per_mwh"] == pytest.approx(60.0, rel=1e-12)

    # Undiscounted LCOS over 10 yrs:
    # CAPEX=30,000, OPEX=5,000, Charging=(100 MWh/yr / 0.80)*40*10=50,000, Residual=-3,000 -> 82,000
    # Discharged=1,000 MWh -> 82.0 EUR/MWh
    assert res["discounted_total_cost_eur"] == pytest.approx(82_000.0, rel=1e-12)
    assert res["discounted_discharged_mwh"] == pytest.approx(1_000.0, rel=1e-12)
    assert res["lcos_eur_per_mwh"] == pytest.approx(82.0, rel=1e-12)
    assert res["lcos_eur_per_kwh"] == pytest.approx(0.082, rel=1e-12)
    assert res["lcos_reconciled"] is True


def test_wear_cost_and_lcos_monotonicity_and_fractional_eol() -> None:
    """LCOS increases strictly with CAPEX, discount rate, and shallower usable lifetime."""
    base: dict[str, Any] = {
        "capex_eur": 40_000.0,
        "fade_cycle": 0.02,
        "energy_throughput_kwh": 50_000.0,
        "annual_opex_eur": 400.0,
        "charging_price_eur_per_mwh": 30.0,
        "discount_rate": 0.06,
        "project_life_years": 15,
        "annual_fade_rate": 0.015,
        "eol_soh": 0.80,
        "residual_value_eur": 2_000.0,
    }
    ref = compute_wear_cost_and_lcos(base)
    higher_capex = compute_wear_cost_and_lcos({**base, "capex_eur": 60_000.0})
    higher_rate = compute_wear_cost_and_lcos({**base, "discount_rate": 0.10})
    shorter_life = compute_wear_cost_and_lcos({**base, "project_life_years": 8})
    faster_fade = compute_wear_cost_and_lcos({**base, "annual_fade_rate": 0.025})
    higher_residual = compute_wear_cost_and_lcos(
        {**base, "residual_value_eur": 8_000.0}
    )

    # Fractional eol_years = 0.20 / 0.015 = 13.333... < 15 -> fractional last year included
    assert ref["effective_life_years"] == pytest.approx(0.20 / 0.015, rel=1e-12)
    assert len(ref["yearly_cashflows"]) == 14  # 13 full + 1 fractional
    assert ref["lcos_reconciled"] is True

    assert higher_capex["lcos_eur_per_mwh"] > ref["lcos_eur_per_mwh"]
    assert higher_rate["lcos_eur_per_mwh"] > ref["lcos_eur_per_mwh"]
    assert shorter_life["lcos_eur_per_mwh"] > ref["lcos_eur_per_mwh"]
    assert faster_fade["lcos_eur_per_mwh"] > ref["lcos_eur_per_mwh"]
    assert higher_residual["lcos_eur_per_mwh"] < ref["lcos_eur_per_mwh"]


def test_wear_cost_and_lcos_zero_throughput_and_eol_zero() -> None:
    """Zero throughput or zero remaining EoL life returns None instead of NaN/Inf."""
    zero_tp = compute_wear_cost_and_lcos(
        {
            "replacement_cost_eur": 25_000.0,
            "fade_cycle": 0.0,
            "energy_throughput_kwh": 0.0,
        }
    )
    assert zero_tp["capex_eur"] == 25_000.0
    assert zero_tp["marginal_wear_cost_eur_per_kwh"] is None
    assert zero_tp["marginal_wear_cost_eur_per_mwh"] is None
    assert zero_tp["lcos_eur_per_mwh"] is None
    assert zero_tp["lcos_eur_per_kwh"] is None
    assert zero_tp["lcos_reconciled"] is True

    already_eol = compute_wear_cost_and_lcos(
        {
            "capex_eur": 25_000.0,
            "fade_cycle": 0.01,
            "energy_throughput_kwh": 10_000.0,
            "initial_soh": 0.79,
            "eol_soh": 0.80,
        }
    )
    assert already_eol["effective_life_years"] == 0.0
    assert already_eol["lcos_eur_per_mwh"] is None
    assert already_eol["marginal_wear_cost_eur_per_kwh"] is not None

    explicit_none_eol = compute_wear_cost_and_lcos(
        {
            "capex_eur": 20_000.0,
            "fade_cycle": 0.0,
            "energy_throughput_kwh": 10_000.0,
            "eol_years": None,
            "project_life_years": 12,
        }
    )
    assert explicit_none_eol["effective_life_years"] == 12.0


# ---------------------------------------------------------------------------
# 6. Unified Orchestrator
# ---------------------------------------------------------------------------
def test_evaluate_battery_degradation_8760_end_to_end() -> None:
    """End-to-end annual 8,760-step run produces reconciled audit receipt and monotonic SoH."""
    soc = _make_annual_soc_profile(8760, 1.0)
    result = evaluate_battery_degradation(
        {
            "soc_series": soc,
            "dt_hours": 1.0,
            "capacity_kwh": 500.0,
            "chemistry": "LFP",
            "ambient_temp_c": 25.0,
            "capex_eur_per_kwh": 280.0,
            "annual_opex_eur": 2_500.0,
            "charging_price_eur_per_mwh": 50.0,
            "discount_rate": 0.06,
            "project_life_years": 15,
            "residual_value_eur": 10_000.0,
        }
    )

    receipt = result["audit_receipt"]
    assert receipt["all_checks_reconciled"] is True
    assert receipt["excursion_reconciled"] is True
    assert receipt["throughput_reconciled"] is True
    assert receipt["fade_reconciled"] is True
    assert receipt["lcos_reconciled"] is True
    assert receipt["is_reference_chemistry_preset"] is True
    assert receipt["uses_reference_capex_default"] is False

    traj = result["soh_trajectory"]
    assert len(traj) == 16
    assert traj[0]["year"] == 0
    assert traj[0]["soh"] == 1.0
    for idx in range(1, len(traj)):
        assert 0.0 <= traj[idx]["soh"] < traj[idx - 1]["soh"]
        assert (
            traj[idx]["internal_resistance_factor"]
            >= traj[idx - 1]["internal_resistance_factor"]
        )

    summary = result["summary"]
    assert 0.0 < summary["final_soh"] < 1.0
    assert summary["eol_years"] is not None and summary["eol_years"] > 1.0
    assert summary["marginal_wear_cost_eur_per_kwh"] > 0.0
    assert summary["lcos_eur_per_mwh"] > 0.0


def test_evaluate_battery_degradation_35040_default_capex_and_pure_calendar() -> None:
    """35,040-step run with default CAPEX and zero-cycling pure calendar run both reconcile."""
    soc_15m = _make_annual_soc_profile(35040, 0.25)
    res_15m = evaluate_battery_degradation(
        {
            "soc_series": soc_15m,
            "dt_hours": 0.25,
            "capacity_kwh": 250.0,
            "chemistry": "NMC",
            "annual_discharged_kwh": 80_000.0,
        }
    )
    assert res_15m["audit_receipt"]["all_checks_reconciled"] is True
    assert res_15m["audit_receipt"]["uses_reference_capex_default"] is True
    assert res_15m["economics"]["capex_eur"] == pytest.approx(250.0 * 300.0, rel=1e-12)

    # Pure calendar zero-cycling orchestrator run
    pure_cal = evaluate_battery_degradation(
        {
            "soc_series": [0.5, 0.5, 0.5, 0.5],
            "dt_hours": 1.0,
            "capacity_kwh": 100.0,
            "capex_eur": 30_000.0,
        }
    )
    assert pure_cal["summary"]["fade_cycle"] == 0.0
    assert pure_cal["summary"]["marginal_wear_cost_eur_per_kwh"] is None
    assert pure_cal["summary"]["lcos_eur_per_mwh"] is None
    assert pure_cal["audit_receipt"]["all_checks_reconciled"] is True


# ---------------------------------------------------------------------------
# 7. Strict Input & Domain Validation
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "bad_soc",
    [
        [],
        [0.5],
        [-0.01, 0.5],
        [0.5, 1.01],
        [0.5, float("nan")],
        [0.5, float("inf")],
        [0.5, float("-inf")],
        [True, 0.5],
        [0.5, False],
        "0.5,0.6",
        123,
    ],
)
def test_rainflow_rejects_invalid_soc_series(bad_soc: Any) -> None:
    """count_rainflow_cycles rejects NaN, Inf, bool, out-of-range, short, or non-sequence SoC."""
    with pytest.raises(ValueError):
        count_rainflow_cycles({"soc_series": bad_soc})


def test_validation_errors_across_all_entrypoints() -> None:
    """Verify strict ValueError guards across all 5 public entrypoints."""
    # Non-mapping & missing required keys
    with pytest.raises(ValueError):
        count_rainflow_cycles("not-a-dict")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        count_rainflow_cycles({})
    with pytest.raises(ValueError):
        compute_arrhenius_acceleration({})
    with pytest.raises(ValueError):
        compute_battery_aging({"soc_series": [0.2, 0.8]})
    with pytest.raises(ValueError):
        compute_wear_cost_and_lcos({"capex_eur": 1000.0})
    with pytest.raises(ValueError):
        compute_wear_cost_and_lcos({"fade_cycle": 0.01, "energy_throughput_kwh": 100.0})

    # Arrhenius bounds & invalid options
    for bad_payload in (
        {"temperature_c": -273.15},
        {"temperature_c": -300.0},
        {"temperature_c": 250.0},
        {"temperature_c": True},
        {"temperature_c": float("nan")},
        {"temperature_c": 25.0, "chemistry": "UNKNOWN"},
        {"temperature_c": 25.0, "chemistry": 123},
        {"temperature_c": 25.0, "mode": "invalid"},
        {"temperature_c": 25.0, "mode": 123},
        {"temperature_c": 25.0, "activation_energy_j_per_mol": -10.0},
        {
            "temperature_c": 199.0,
            "reference_temp_c": -270.0,
            "activation_energy_j_per_mol": 1e9,
        },
    ):
        with pytest.raises(ValueError):
            compute_arrhenius_acceleration(bad_payload)

    # Aging overrides & temperature series length mismatch
    base_aging = {"soc_series": [0.2, 0.8, 0.2], "dt_hours": 1.0, "capacity_kwh": 100.0}
    for bad_aging in (
        {**base_aging, "dt_hours": 0.0},
        {**base_aging, "capacity_kwh": -10.0},
        {**base_aging, "initial_soh": 1.1},
        {**base_aging, "eol_soh": 1.0},
        {**base_aging, "ambient_temp_c": [25.0]},
        {**base_aging, "chemistry_overrides": {"not_a_param": 1.0}},
        {**base_aging, "chemistry_overrides": {"dod_exponent_beta": 0.0}},
    ):
        with pytest.raises(ValueError):
            compute_battery_aging(bad_aging)

    # Economics int/bool/bounds validation
    base_econ = {
        "capex_eur": 10_000.0,
        "fade_cycle": 0.01,
        "energy_throughput_kwh": 5_000.0,
    }
    for bad_econ in (
        {**base_econ, "project_life_years": 0},
        {**base_econ, "project_life_years": True},
        {**base_econ, "project_life_years": 10.5},
        {**base_econ, "round_trip_efficiency": 0.0},
        {**base_econ, "round_trip_efficiency": 1.05},
        {**base_econ, "discount_rate": -0.01},
        {**base_econ, "eol_years": -1.0},
    ):
        with pytest.raises(ValueError):
            compute_wear_cost_and_lcos(bad_econ)
