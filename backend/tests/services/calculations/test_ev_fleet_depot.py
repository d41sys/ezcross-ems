"""Tests for ISO 15118-20 / OCPP 2.0.1 smart EV fleet depot charging & V2G engine."""

from __future__ import annotations

import ast
import math
import random
from pathlib import Path
from typing import Any

import pytest

from app.services.calculations import ev_fleet_depot
from app.services.calculations.ev_fleet_depot import (
    _cc_cv_max_charge_power_kw,
    compute_ev_charging_envelope,
    evaluate_ev_fleet_depot,
    simulate_ev_fleet_depot,
)


def _reconstruct_ocpp_series(
    periods: list[dict[str, Any]],
    start_step: int,
    length: int,
) -> list[float]:
    """Expand run-length encoded OCPP 2.0.1 schedule periods back to per-step values."""
    series = [0.0] * length
    if not periods:
        return series
    for idx, period in enumerate(periods):
        seg_start = int(period["start_step"]) - start_step
        seg_end = (
            int(periods[idx + 1]["start_step"]) - start_step
            if idx + 1 < len(periods)
            else length
        )
        limit_kw = float(period["limit_kw"])
        for pos in range(seg_start, seg_end):
            series[pos] = limit_kw
    return series


def _make_session(
    session_id: str,
    *,
    arrival_step: int = 0,
    departure_step: int = 12,
    battery_capacity_kwh: float = 60.0,
    arrival_soc: float = 0.25,
    target_soc: float = 0.80,
    min_soc: float = 0.10,
    v2g_min_soc: float = 0.20,
    p_charge_max_kw: float = 11.0,
    p_v2g_max_kw: float = 0.0,
    eta_charge: float = 0.92,
    eta_discharge: float = 0.92,
    cc_cv_knee_soc: float = 0.80,
    cv_end_power_fraction: float = 0.15,
) -> dict[str, Any]:
    return {
        "session_id": session_id,
        "vehicle_id": f"veh-{session_id}",
        "arrival_step": arrival_step,
        "departure_step": departure_step,
        "battery_capacity_kwh": battery_capacity_kwh,
        "arrival_soc": arrival_soc,
        "target_soc": target_soc,
        "min_soc": min_soc,
        "v2g_min_soc": v2g_min_soc,
        "p_charge_max_kw": p_charge_max_kw,
        "p_v2g_max_kw": p_v2g_max_kw,
        "eta_charge": eta_charge,
        "eta_discharge": eta_discharge,
        "cc_cv_knee_soc": cc_cv_knee_soc,
        "cv_end_power_fraction": cv_end_power_fraction,
    }


# ---------------------------------------------------------------------------
# Module purity & static contract tests
# ---------------------------------------------------------------------------
def test_module_uses_only_allowed_stdlib_imports_and_no_bare_sum() -> None:
    module_path = Path(ev_fleet_depot.__file__)
    source = module_path.read_text(encoding="utf-8")
    tree = ast.parse(source)

    allowed_roots = {"__future__", "math", "typing", "collections"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] in allowed_roots
        elif isinstance(node, ast.ImportFrom):
            assert node.module is not None
            assert node.module.split(".")[0] in allowed_roots
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                assert node.func.id != "sum", "Bare sum() is banned; use math.fsum()"


# ---------------------------------------------------------------------------
# Analytical CC-CV taper & per-vehicle envelope tests
# ---------------------------------------------------------------------------
def test_cc_cv_taper_analytical_points() -> None:
    p_max = 50.0
    knee = 0.80
    end_frac = 0.15

    # Full constant-current power at or below knee
    assert _cc_cv_max_charge_power_kw(0.0, p_max, knee, end_frac) == pytest.approx(50.0)
    assert _cc_cv_max_charge_power_kw(0.5, p_max, knee, end_frac) == pytest.approx(50.0)
    assert _cc_cv_max_charge_power_kw(0.8, p_max, knee, end_frac) == pytest.approx(50.0)

    # Exact midpoint at soc = 0.90: (1.0 + 0.15) / 2 = 0.575 -> 28.75 kW
    assert _cc_cv_max_charge_power_kw(0.9, p_max, knee, end_frac) == pytest.approx(
        28.75, rel=1e-12
    )

    # Just below 1.0 approaches cv_end_power_fraction * p_max = 7.5 kW
    assert _cc_cv_max_charge_power_kw(
        0.999999999, p_max, knee, end_frac
    ) == pytest.approx(7.5, rel=1e-6)

    # At soc >= 1.0, accepted power is exactly 0.0
    assert _cc_cv_max_charge_power_kw(1.0, p_max, knee, end_frac) == 0.0
    assert _cc_cv_max_charge_power_kw(1.05, p_max, knee, end_frac) == 0.0


def test_compute_ev_charging_envelope_with_cc_cv_taper_and_slack() -> None:
    env = compute_ev_charging_envelope(
        {
            "battery_capacity_kwh": 60.0,
            "arrival_soc": 0.50,
            "target_soc": 0.95,
            "min_soc": 0.10,
            "v2g_min_soc": 0.20,
            "p_charge_max_kw": 22.0,
            "p_v2g_max_kw": 11.0,
            "eta_charge": 0.90,
            "eta_discharge": 0.90,
            "cc_cv_knee_soc": 0.80,
            "cv_end_power_fraction": 0.15,
            "arrival_step": 0,
            "departure_step": 10,
            "timestep_hours": 0.5,
        }
    )

    assert env["target_reachable"] is True
    assert env["connection_steps"] == 10
    assert env["connection_hours"] == pytest.approx(5.0)
    assert env["p_max_at_arrival_kw"] == pytest.approx(22.0)
    assert env["p_max_at_knee_kw"] == pytest.approx(22.0)
    assert env["p_max_at_cv_midpoint_kw"] == pytest.approx(22.0 * 0.575)
    assert env["p_max_at_full_kw"] == 0.0

    # Earliest trajectory always >= latest trajectory and both end at target_soc
    earliest = env["earliest_soc_trajectory"]
    latest = env["latest_soc_trajectory"]
    assert len(earliest) == 11
    assert len(latest) == 11
    assert earliest[0] == pytest.approx(0.50)
    assert latest[0] == pytest.approx(0.50)
    assert earliest[-1] == pytest.approx(0.95, abs=1e-9)
    assert latest[-1] == pytest.approx(0.95, abs=1e-9)
    for s_early, s_late in zip(earliest, latest, strict=True):
        assert s_early >= s_late - 1e-12

    # Required grid energy conservation
    expected_grid_kwh = (0.95 - 0.50) * 60.0 / 0.90
    assert env["min_required_grid_energy_kwh"] == pytest.approx(expected_grid_kwh)
    assert math.fsum(env["earliest_charge_power_kw"]) * 0.5 == pytest.approx(
        expected_grid_kwh, rel=1e-9
    )
    assert math.fsum(env["latest_charge_power_kw"]) * 0.5 == pytest.approx(
        expected_grid_kwh, rel=1e-9
    )
    assert env["laxity_steps"] == 10 - env["min_steps_to_target"]
    assert env["laxity_steps"] > 0
    assert env["v2g_available_energy_kwh"] == pytest.approx((0.50 - 0.20) * 60.0 * 0.90)


def test_compute_ev_charging_envelope_unreachable_and_edge_cases() -> None:
    # Unreachable target: negative laxity and latest == earliest
    unreach = compute_ev_charging_envelope(
        {
            "battery_capacity_kwh": 100.0,
            "arrival_soc": 0.10,
            "target_soc": 0.95,
            "p_charge_max_kw": 11.0,
            "arrival_step": 2,
            "departure_step": 5,
            "timestep_hours": 1.0,
        }
    )
    assert unreach["target_reachable"] is False
    assert unreach["laxity_steps"] < 0
    assert unreach["max_achievable_soc"] < 0.95
    assert unreach["latest_soc_trajectory"] == unreach["earliest_soc_trajectory"]

    # Already above target SoC -> 0 steps needed, full laxity
    full = compute_ev_charging_envelope(
        {
            "battery_capacity_kwh": 50.0,
            "arrival_soc": 0.85,
            "target_soc": 0.80,
            "p_charge_max_kw": 11.0,
            "arrival_step": 0,
            "departure_step": 4,
        }
    )
    assert full["target_reachable"] is True
    assert full["min_steps_to_target"] == 0
    assert full["laxity_steps"] == 4
    assert full["min_required_grid_energy_kwh"] == 0.0
    assert all(p == 0.0 for p in full["earliest_charge_power_kw"])

    # No CV taper (cc_cv_knee_soc = 1.0 and cv_end_power_fraction = 1.0)
    flat_cc = compute_ev_charging_envelope(
        {
            "battery_capacity_kwh": 40.0,
            "arrival_soc": 0.80,
            "target_soc": 1.0,
            "p_charge_max_kw": 10.0,
            "eta_charge": 1.0,
            "cc_cv_knee_soc": 1.0,
            "cv_end_power_fraction": 1.0,
            "arrival_step": 0,
            "departure_step": 4,
            "timestep_hours": 0.5,
        }
    )
    assert flat_cc["target_reachable"] is True
    assert flat_cc["min_steps_to_target_exact"] == pytest.approx(1.6)

    # cv_end_power_fraction = 1.0 with knee < 1.0 (beta == 0 branch)
    flat_cv = compute_ev_charging_envelope(
        {
            "battery_capacity_kwh": 40.0,
            "arrival_soc": 0.85,
            "target_soc": 0.95,
            "p_charge_max_kw": 10.0,
            "eta_charge": 1.0,
            "cc_cv_knee_soc": 0.80,
            "cv_end_power_fraction": 1.0,
            "arrival_step": 0,
            "departure_step": 4,
            "timestep_hours": 0.5,
        }
    )
    assert flat_cv["target_reachable"] is True
    assert flat_cv["min_steps_to_target_exact"] == pytest.approx(0.8)

    # High C-rate step in CV region (alpha * beta >= 1 branch)
    fast_dc = compute_ev_charging_envelope(
        {
            "battery_capacity_kwh": 30.0,
            "arrival_soc": 0.82,
            "target_soc": 0.98,
            "p_charge_max_kw": 150.0,
            "eta_charge": 1.0,
            "cc_cv_knee_soc": 0.80,
            "cv_end_power_fraction": 0.20,
            "arrival_step": 0,
            "departure_step": 3,
            "timestep_hours": 1.0,
        }
    )
    assert fast_dc["target_reachable"] is True
    assert fast_dc["min_steps_to_target"] == 1


# ---------------------------------------------------------------------------
# Site transformer cap enforcement across all 4 strategies
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("strategy", ["uncontrolled", "edf", "llf", "price_v2g"])
def test_site_cap_never_exceeded_on_heavily_overloaded_depot(strategy: str) -> None:
    horizon = 16
    p_site_max = [80.0] * horizon
    base_load = [
        40.0,
        45.0,
        50.0,
        60.0,
        80.0,  # Zero available headroom at step 4
        55.0,
        30.0,
        20.0,
        15.0,
        15.0,
        20.0,
        25.0,
        35.0,
        40.0,
        30.0,
        20.0,
    ]
    prices = [
        0.35,
        0.40,
        0.45,
        0.50,
        0.55,
        0.35,
        0.15,
        0.10,
        0.08,
        0.08,
        0.10,
        0.12,
        0.20,
        0.25,
        0.20,
        0.15,
    ]
    # 10 vehicles * 22 kW = 220 kW aggregate demand vs <= 65 kW headroom
    sessions = [
        _make_session(
            f"ev-{i:02d}",
            arrival_step=0,
            departure_step=6 + (i % 10),
            battery_capacity_kwh=65.0,
            arrival_soc=0.35 if i % 2 == 0 else 0.20,
            target_soc=0.85,
            p_charge_max_kw=22.0,
            p_v2g_max_kw=11.0 if i % 2 == 0 else 0.0,
        )
        for i in range(10)
    ]

    res = simulate_ev_fleet_depot(
        {
            "horizon_steps": horizon,
            "timestep_hours": 1.0,
            "p_site_max_kw": p_site_max,
            "base_load_kw": base_load,
            "price_eur_per_kwh": prices,
            "strategy": strategy,
            "sessions": sessions,
        }
    )

    assert res["site_cap_respected"] is True
    assert res["energy_reconciled"] is True
    assert res["v2g_floor_respected"] is True
    for t in range(horizon):
        assert res["p_total_site_kw"][t] <= p_site_max[t] + 1e-9
    # At step 4, base_load == p_site_max -> net fleet power must be <= 0
    assert res["p_fleet_net_kw"][4] <= 1e-9


# ---------------------------------------------------------------------------
# EDF & LLF deadline superiority over uncontrolled charging
# ---------------------------------------------------------------------------
def test_edf_achieves_strictly_higher_fulfillment_than_uncontrolled() -> None:
    # 40 kW transformer shared by 2 urgent vans (leave at t=3) and 4 overnight vans (leave at t=12).
    # Each van needs 44 kWh / 0.92 ≈ 47.83 kWh? Use eta=1.0, cap=100, delta_soc=0.30 -> 30 kWh,
    # p_charge_max=15 kW -> needs 2 hours.
    # At t=0..2 (3 steps), 40 kW headroom = 120 kWh total:
    # - Uncontrolled splits 40 kW across 6 vans (6.67 kW each -> 20 kWh in 3h < 30 kWh -> BOTH urgent vans fail!)
    # - EDF gives 15 kW to each urgent van first -> both hit 30 kWh by t=2, then overnight vans charge t=2..11 -> 100%!
    sessions = [
        _make_session(
            "urgent-1",
            arrival_step=0,
            departure_step=3,
            battery_capacity_kwh=100.0,
            arrival_soc=0.20,
            target_soc=0.50,
            p_charge_max_kw=15.0,
            eta_charge=1.0,
        ),
        _make_session(
            "urgent-2",
            arrival_step=0,
            departure_step=3,
            battery_capacity_kwh=100.0,
            arrival_soc=0.20,
            target_soc=0.50,
            p_charge_max_kw=15.0,
            eta_charge=1.0,
        ),
    ] + [
        _make_session(
            f"overnight-{i}",
            arrival_step=0,
            departure_step=12,
            battery_capacity_kwh=100.0,
            arrival_soc=0.20,
            target_soc=0.50,
            p_charge_max_kw=15.0,
            eta_charge=1.0,
        )
        for i in range(4)
    ]

    study = evaluate_ev_fleet_depot(
        {
            "horizon_steps": 12,
            "timestep_hours": 1.0,
            "p_site_max_kw": 40.0,
            "base_load_kw": 0.0,
            "price_eur_per_kwh": 0.25,
            "strategy": "edf",
            "sessions": sessions,
        }
    )

    assert study["energy_reconciled"] is True
    assert study["site_cap_respected"] is True
    assert study["baseline"]["fully_charged_sessions"] == 4
    assert study["smart"]["fully_charged_sessions"] == 6
    assert (
        study["smart"]["departure_fulfillment_rate"]
        > study["baseline"]["departure_fulfillment_rate"]
    )
    assert study["fulfillment_gain_pct"] > 0.0
    assert study["unserved_energy_reduction_kwh"] > 0.0
    assert study["smart"]["total_unserved_kwh"] == pytest.approx(0.0, abs=1e-9)


def test_llf_beats_both_uncontrolled_and_edf_when_later_deadline_has_zero_laxity() -> (
    None
):
    # Single 10 kW transformer slot:
    # - ev-early: departs at t=3, needs 10 kWh (1 step at 10 kW) -> laxity = 2 steps.
    # - ev-tight: departs at t=4, needs 40 kWh (4 steps at 10 kW) -> laxity = 0 steps!
    # Wait: total needed is 50 kWh across 4 steps (max 40 kWh), so let's give 20 kW transformer
    # with 2 early-slack EVs + 1 tight-later EV:
    # - ev-early-a: departs t=3, needs 10 kWh, charger=10 kW (1 step needed, 2 steps slack)
    # - ev-early-b: departs t=3, needs 10 kWh, charger=10 kW (1 step needed, 2 steps slack)
    # - ev-tight:   departs t=4, needs 40 kWh, charger=10 kW (4 steps needed, 0 steps slack!)
    # Total energy = 60 kWh, transformer delivers 20 kW * 3 + 10 kW * 1 = 70 kWh!
    # - EDF gives t=0 to ev-early-a (10 kW) & ev-early-b (10 kW) -> ev-tight gets 0 kW at t=0 -> misses target by 10 kWh!
    # - LLF gives t=0 to ev-tight (laxity=0, 10 kW) + ev-early-a (10 kW); t=1 ev-tight (10) + ev-early-b (10);
    #   t=2 ev-tight (10); t=3 ev-tight (10) -> ALL 3 vehicles hit 100% target SoC!
    sessions = [
        _make_session(
            "ev-early-a",
            arrival_step=0,
            departure_step=3,
            battery_capacity_kwh=50.0,
            arrival_soc=0.40,
            target_soc=0.60,
            p_charge_max_kw=10.0,
            eta_charge=1.0,
        ),
        _make_session(
            "ev-early-b",
            arrival_step=0,
            departure_step=3,
            battery_capacity_kwh=50.0,
            arrival_soc=0.40,
            target_soc=0.60,
            p_charge_max_kw=10.0,
            eta_charge=1.0,
        ),
        _make_session(
            "ev-tight",
            arrival_step=0,
            departure_step=4,
            battery_capacity_kwh=100.0,
            arrival_soc=0.20,
            target_soc=0.60,
            p_charge_max_kw=10.0,
            eta_charge=1.0,
        ),
    ]
    base_cfg: dict[str, Any] = {
        "horizon_steps": 4,
        "timestep_hours": 1.0,
        "p_site_max_kw": 20.0,
        "base_load_kw": 0.0,
        "price_eur_per_kwh": 0.25,
        "sessions": sessions,
    }

    res_unc = simulate_ev_fleet_depot({**base_cfg, "strategy": "uncontrolled"})
    res_edf = simulate_ev_fleet_depot({**base_cfg, "strategy": "edf"})
    res_llf = simulate_ev_fleet_depot({**base_cfg, "strategy": "llf"})

    assert res_llf["energy_reconciled"] is True
    assert res_llf["site_cap_respected"] is True
    assert res_llf["fully_charged_sessions"] == 3
    assert res_llf["departure_fulfillment_rate"] == 1.0
    assert res_llf["total_unserved_kwh"] == pytest.approx(0.0, abs=1e-9)

    assert res_edf["fully_charged_sessions"] == 2
    assert res_llf["departure_fulfillment_rate"] > res_edf["departure_fulfillment_rate"]
    assert res_llf["departure_fulfillment_rate"] > res_unc["departure_fulfillment_rate"]
    assert res_llf["total_unserved_kwh"] < res_edf["total_unserved_kwh"]
    assert res_llf["total_unserved_kwh"] < res_unc["total_unserved_kwh"]


# ---------------------------------------------------------------------------
# price_v2g: Valley-filling, V2G peak shaving, arbitrage & floor protection
# ---------------------------------------------------------------------------
def test_price_v2g_lowers_net_cost_and_peak_load_while_honoring_v2g_floor() -> None:
    # 12-hour evening-to-morning depot window:
    # Steps 0..3: high evening base load (60 kW) and high TOU price (0.45 EUR/kWh)
    # Steps 4..11: low overnight base load (15 kW) and low TOU price (0.10 EUR/kWh)
    base_load = [60.0, 65.0, 60.0, 55.0, 15.0, 15.0, 15.0, 15.0, 15.0, 15.0, 15.0, 15.0]
    prices = [0.45, 0.50, 0.45, 0.40, 0.10, 0.08, 0.08, 0.08, 0.10, 0.10, 0.12, 0.12]
    sessions = [
        _make_session(
            f"fleet-{i}",
            arrival_step=0,
            departure_step=12,
            battery_capacity_kwh=60.0,
            arrival_soc=0.55,
            target_soc=0.80,
            min_soc=0.10,
            v2g_min_soc=0.25,
            p_charge_max_kw=11.0,
            p_v2g_max_kw=11.0,
            eta_charge=0.92,
            eta_discharge=0.92,
        )
        for i in range(4)
    ]

    study = evaluate_ev_fleet_depot(
        {
            "horizon_steps": 12,
            "timestep_hours": 1.0,
            "p_site_max_kw": 120.0,
            "base_load_kw": base_load,
            "price_eur_per_kwh": prices,
            "strategy": "price_v2g",
            "v2g_enabled": True,
            "sessions": sessions,
        }
    )
    v1g_only = simulate_ev_fleet_depot(
        {
            "horizon_steps": 12,
            "timestep_hours": 1.0,
            "p_site_max_kw": 120.0,
            "base_load_kw": base_load,
            "price_eur_per_kwh": prices,
            "strategy": "price_v2g",
            "v2g_enabled": False,
            "sessions": sessions,
        }
    )

    base = study["baseline"]
    smart = study["smart"]

    assert study["energy_reconciled"] is True
    assert study["site_cap_respected"] is True
    assert smart["v2g_floor_respected"] is True
    assert smart["departure_fulfillment_rate"] == 1.0
    assert smart["total_v2g_discharge_kwh"] > 0.0
    assert smart["v2g_revenue_eur"] > 0.0

    # Strictly beats uncontrolled on both peak load and net cost
    assert study["peak_reduction_kw"] > 0.0
    assert study["peak_reduction_pct"] > 0.0
    assert study["cost_savings_eur"] > 0.0
    assert study["cost_savings_pct"] > 0.0
    assert smart["peak_total_site_load_kw"] < base["peak_total_site_load_kw"]
    assert smart["net_charging_cost_eur"] < base["net_charging_cost_eur"]

    # V2G also beats V1G-only on both peak shaving (shaves below max base_load!) and net cost
    assert smart["peak_total_site_load_kw"] < v1g_only["peak_total_site_load_kw"]
    assert smart["peak_total_site_load_kw"] < max(base_load)
    assert smart["net_charging_cost_eur"] < v1g_only["net_charging_cost_eur"]

    # Every session respects v2g_min_soc and reaches target_soc
    for sess in smart["session_results"]:
        assert sess["target_met"] is True
        assert sess["min_observed_soc"] >= 0.25 - 1e-9
        assert sess["energy_reconciled"] is True


def test_price_v2g_surplus_soc_overload_relief_and_degradation_hurdle() -> None:
    # 1) Surplus SoC discharge (arrival_soc > target_soc) + building base-load overload relief
    # Step 0 has base_load = 110 kW > p_site_max = 100 kW; V2G discharges 10+ kW to protect transformer!
    res_overload = simulate_ev_fleet_depot(
        {
            "horizon_steps": 6,
            "timestep_hours": 1.0,
            "p_site_max_kw": 100.0,
            "base_load_kw": [110.0, 50.0, 20.0, 20.0, 20.0, 20.0],
            "price_eur_per_kwh": [0.30, 0.25, 0.10, 0.10, 0.10, 0.10],
            "export_price_eur_per_kwh": [0.30, 0.25, 0.10, 0.10, 0.10, 0.10],
            "strategy": "price_v2g",
            "v2g_enabled": True,
            "sessions": [
                _make_session(
                    "surplus-ev",
                    arrival_step=0,
                    departure_step=6,
                    battery_capacity_kwh=80.0,
                    arrival_soc=0.85,
                    target_soc=0.60,
                    v2g_min_soc=0.20,
                    p_charge_max_kw=22.0,
                    p_v2g_max_kw=22.0,
                )
            ],
        }
    )
    assert res_overload["site_cap_respected"] is True
    assert res_overload["energy_reconciled"] is True
    assert res_overload["p_total_site_kw"][0] <= 100.0 + 1e-9
    assert res_overload["session_results"][0]["target_met"] is True
    assert res_overload["v2g_revenue_eur"] > 0.0

    # 2) High degradation hurdle suppresses unprofitable V2G cycling on small spread,
    #    while explicit peak_shaving_target_kw still triggers peak shaving!
    res_hurdle = simulate_ev_fleet_depot(
        {
            "horizon_steps": 6,
            "timestep_hours": 1.0,
            "p_site_max_kw": 100.0,
            "base_load_kw": [70.0, 70.0, 20.0, 20.0, 20.0, 20.0],
            "price_eur_per_kwh": [0.25, 0.25, 0.20, 0.20, 0.20, 0.20],
            "strategy": "price_v2g",
            "v2g_enabled": True,
            "v2g_degradation_cost_eur_per_kwh": 0.50,
            "sessions": [
                _make_session(
                    "v2g-hurdle",
                    arrival_step=0,
                    departure_step=6,
                    battery_capacity_kwh=60.0,
                    arrival_soc=0.50,
                    target_soc=0.80,
                    v2g_min_soc=0.20,
                    p_charge_max_kw=11.0,
                    p_v2g_max_kw=11.0,
                )
            ],
        }
    )
    assert res_hurdle["total_v2g_discharge_kwh"] == 0.0

    res_shave = simulate_ev_fleet_depot(
        {
            "horizon_steps": 6,
            "timestep_hours": 1.0,
            "p_site_max_kw": 100.0,
            "base_load_kw": [70.0, 70.0, 20.0, 20.0, 20.0, 20.0],
            "price_eur_per_kwh": [0.25, 0.25, 0.20, 0.20, 0.20, 0.20],
            "strategy": "price_v2g",
            "v2g_enabled": True,
            "v2g_degradation_cost_eur_per_kwh": 0.50,
            "peak_shaving_target_kw": 60.0,
            "sessions": [
                _make_session(
                    "v2g-shave",
                    arrival_step=0,
                    departure_step=6,
                    battery_capacity_kwh=60.0,
                    arrival_soc=0.50,
                    target_soc=0.80,
                    v2g_min_soc=0.20,
                    p_charge_max_kw=11.0,
                    p_v2g_max_kw=11.0,
                )
            ],
        }
    )
    # With arrival_soc=0.50, v2g_min_soc=0.20, cap=60, eta_d=0.92, usable V2G energy is
    # (0.50 - 0.20) * 60 * 0.92 = 16.56 kWh: shaves step 0 by 10 kW (to 60 kW) and step 1
    # by remaining 6.56 kW (to 63.44 kW) without violating v2g_min_soc = 0.20!
    assert res_shave["total_v2g_discharge_kwh"] == pytest.approx(16.56, abs=1e-6)
    assert res_shave["p_total_site_kw"][0] == pytest.approx(60.0, abs=1e-6)
    assert res_shave["peak_total_site_load_kw"] == pytest.approx(63.44, abs=1e-6)
    assert res_shave["v2g_floor_respected"] is True
    assert res_shave["session_results"][0]["target_met"] is True
    assert res_shave["energy_reconciled"] is True

    # With arrival_soc=0.65 (usable V2G energy = 24.84 kWh >= 20 kWh needed), shaves both
    # peak hours cleanly down to the 60.0 kW target!
    res_shave_full = simulate_ev_fleet_depot(
        {
            "horizon_steps": 6,
            "timestep_hours": 1.0,
            "p_site_max_kw": 100.0,
            "base_load_kw": [70.0, 70.0, 20.0, 20.0, 20.0, 20.0],
            "price_eur_per_kwh": [0.25, 0.25, 0.20, 0.20, 0.20, 0.20],
            "strategy": "price_v2g",
            "v2g_enabled": True,
            "v2g_degradation_cost_eur_per_kwh": 0.50,
            "peak_shaving_target_kw": 60.0,
            "sessions": [
                _make_session(
                    "v2g-shave-full",
                    arrival_step=0,
                    departure_step=6,
                    battery_capacity_kwh=60.0,
                    arrival_soc=0.65,
                    target_soc=0.80,
                    v2g_min_soc=0.20,
                    p_charge_max_kw=11.0,
                    p_v2g_max_kw=11.0,
                )
            ],
        }
    )
    assert res_shave_full["peak_total_site_load_kw"] <= 60.0 + 1e-9
    assert res_shave_full["v2g_floor_respected"] is True
    assert res_shave_full["session_results"][0]["target_met"] is True
    assert res_shave_full["energy_reconciled"] is True


def test_price_v2g_high_target_above_cc_cv_knee_and_negative_prices() -> None:
    # Negative overnight prices + target_soc = 1.0 (tests CC-CV recharge ceiling at target=1.0)
    res = simulate_ev_fleet_depot(
        {
            "horizon_steps": 14,
            "timestep_hours": 1.0,
            "p_site_max_kw": 50.0,
            "base_load_kw": 10.0,
            "price_eur_per_kwh": [
                0.40,
                0.40,
                -0.05,
                -0.05,
                0.05,
                0.05,
                0.05,
                0.05,
                0.05,
                0.05,
                0.05,
                0.05,
                0.05,
                0.05,
            ],
            "strategy": "price_v2g",
            "v2g_enabled": True,
            "sessions": [
                _make_session(
                    "full-charge-ev",
                    arrival_step=0,
                    departure_step=14,
                    battery_capacity_kwh=40.0,
                    arrival_soc=0.50,
                    target_soc=1.0,
                    v2g_min_soc=0.20,
                    p_charge_max_kw=11.0,
                    p_v2g_max_kw=11.0,
                )
            ],
        }
    )
    assert res["energy_reconciled"] is True
    assert res["site_cap_respected"] is True
    assert res["v2g_floor_respected"] is True
    assert res["session_results"][0]["target_met"] is True
    assert res["v2g_revenue_eur"] > 0.0


def test_empty_depot_sessions() -> None:
    res = simulate_ev_fleet_depot(
        {
            "p_site_max_kw": [50.0, 50.0, 50.0],
            "base_load_kw": [10.0, 20.0, 15.0],
            "price_eur_per_kwh": 0.20,
            "strategy": "price_v2g",
            "sessions": [],
        }
    )
    assert res["horizon_steps"] == 3
    assert res["total_sessions"] == 0
    assert res["departure_fulfillment_rate"] == 1.0
    assert res["energy_reconciled"] is True
    assert res["site_cap_respected"] is True
    assert res["peak_fleet_load_kw"] == 0.0
    assert res["peak_total_site_load_kw"] == pytest.approx(20.0)


def test_price_v2g_partial_planned_step_preserves_tou_and_peak_target() -> None:
    """Regression: Phase D must not hijack partial planned steps when zero shortfall."""
    study = evaluate_ev_fleet_depot(
        {
            "horizon_steps": 2,
            "timestep_hours": 1.0,
            "p_site_max_kw": 100.0,
            "base_load_kw": [40.0, 0.0],
            "price_eur_per_kwh": [0.30, 0.05],
            "peak_shaving_target_kw": 45.0,
            "strategy": "price_v2g",
            "v2g_enabled": False,
            "sessions": [
                _make_session(
                    "partial-step-ev",
                    arrival_step=0,
                    departure_step=2,
                    battery_capacity_kwh=50.0,
                    arrival_soc=0.50,
                    target_soc=0.80,
                    p_charge_max_kw=10.0,
                    p_v2g_max_kw=0.0,
                    eta_charge=1.0,
                    eta_discharge=1.0,
                )
            ],
        }
    )

    smart = study["smart"]
    base = study["baseline"]
    assert smart["energy_reconciled"] is True
    assert smart["site_cap_respected"] is True
    assert smart["departure_fulfillment_rate"] == 1.0
    assert smart["p_fleet_net_kw"] == pytest.approx([5.0, 10.0], abs=1e-9)
    assert smart["net_charging_cost_eur"] == pytest.approx(2.00, abs=1e-9)
    assert smart["peak_total_site_load_kw"] == pytest.approx(45.0, abs=1e-9)
    assert base["net_charging_cost_eur"] == pytest.approx(3.25, abs=1e-9)
    assert base["peak_total_site_load_kw"] == pytest.approx(50.0, abs=1e-9)
    assert study["cost_savings_eur"] == pytest.approx(1.25, abs=1e-9)
    assert study["peak_reduction_kw"] == pytest.approx(5.0, abs=1e-9)


def test_price_v2g_four_step_arbitrage_strictly_beats_v1g() -> None:
    """Regression: V2G partial recharge at t=1 must not displace cheap t=3 energy."""
    base_cfg: dict[str, Any] = {
        "horizon_steps": 4,
        "timestep_hours": 1.0,
        "p_site_max_kw": 100.0,
        "base_load_kw": 0.0,
        "price_eur_per_kwh": [0.50, 0.40, 0.05, 0.05],
        "strategy": "price_v2g",
        "sessions": [
            _make_session(
                "arb-4step-ev",
                arrival_step=0,
                departure_step=4,
                battery_capacity_kwh=60.0,
                arrival_soc=0.30,
                target_soc=0.60,
                min_soc=0.10,
                v2g_min_soc=0.25,
                p_charge_max_kw=10.0,
                p_v2g_max_kw=10.0,
                eta_charge=0.92,
                eta_discharge=0.92,
            )
        ],
    }

    v1g = simulate_ev_fleet_depot({**base_cfg, "v2g_enabled": False})
    v2g = simulate_ev_fleet_depot({**base_cfg, "v2g_enabled": True})

    assert v1g["energy_reconciled"] is True
    assert v2g["energy_reconciled"] is True
    assert v2g["site_cap_respected"] is True
    assert v2g["v2g_floor_respected"] is True
    assert v1g["departure_fulfillment_rate"] == 1.0
    assert v2g["departure_fulfillment_rate"] == 1.0
    assert v2g["total_v2g_discharge_kwh"] > 0.0
    assert v1g["net_charging_cost_eur"] == pytest.approx(18.0 / 0.92 * 0.05, abs=1e-6)
    assert v2g["net_charging_cost_eur"] < v1g["net_charging_cost_eur"] - 0.20


def test_randomized_uncongested_v2g_never_costs_more_than_v1g() -> None:
    """Invariant: across 50 randomized uncongested depots, V2G net_cost <= V1G net_cost."""
    rng = random.Random(186)
    for trial in range(50):
        horizon = rng.randint(4, 16)
        dt = rng.choice([0.5, 1.0])
        prices = [round(rng.uniform(0.04, 0.55), 3) for _ in range(horizon)]
        n_ev = rng.randint(1, 4)
        sessions: list[dict[str, Any]] = []
        for idx in range(n_ev):
            arr = rng.randint(0, max(0, horizon - 3))
            dep = rng.randint(arr + 2, horizon)
            v2g_min = round(rng.uniform(0.15, 0.30), 2)
            arr_soc = round(rng.uniform(v2g_min, 0.70), 2)
            tgt_soc = round(rng.uniform(max(arr_soc, 0.45), 0.95), 2)
            sessions.append(
                _make_session(
                    f"t{trial}-ev{idx}",
                    arrival_step=arr,
                    departure_step=dep,
                    battery_capacity_kwh=round(rng.uniform(40.0, 90.0), 1),
                    arrival_soc=arr_soc,
                    target_soc=tgt_soc,
                    min_soc=0.10,
                    v2g_min_soc=v2g_min,
                    p_charge_max_kw=round(rng.uniform(7.4, 22.0), 1),
                    p_v2g_max_kw=round(rng.uniform(5.0, 15.0), 1),
                    eta_charge=round(rng.uniform(0.88, 0.96), 2),
                    eta_discharge=round(rng.uniform(0.88, 0.96), 2),
                )
            )

        base_cfg: dict[str, Any] = {
            "horizon_steps": horizon,
            "timestep_hours": dt,
            "p_site_max_kw": 500.0,
            "base_load_kw": 0.0,
            "price_eur_per_kwh": prices,
            "strategy": "price_v2g",
            "sessions": sessions,
        }
        v1g = simulate_ev_fleet_depot({**base_cfg, "v2g_enabled": False})
        v2g = simulate_ev_fleet_depot({**base_cfg, "v2g_enabled": True})

        assert v1g["energy_reconciled"] is True
        assert v2g["energy_reconciled"] is True
        assert v2g["site_cap_respected"] is True
        assert v2g["v2g_floor_respected"] is True
        assert (
            v2g["departure_fulfillment_rate"]
            >= v1g["departure_fulfillment_rate"] - 1e-9
        )
        assert v2g["net_charging_cost_eur"] <= v1g["net_charging_cost_eur"] + 1e-6


# ---------------------------------------------------------------------------
# OCPP 2.0.1 ChargingProfile schedule contract tests
# ---------------------------------------------------------------------------
def test_ocpp_201_charging_schedule_periods_contract() -> None:
    res = simulate_ev_fleet_depot(
        {
            "horizon_steps": 8,
            "timestep_hours": 0.25,
            "p_site_max_kw": 50.0,
            "base_load_kw": [25.0, 25.0, 10.0, 10.0, 10.0, 10.0, 10.0, 10.0],
            "price_eur_per_kwh": [0.40, 0.40, 0.10, 0.10, 0.10, 0.10, 0.10, 0.10],
            "strategy": "price_v2g",
            "sessions": [
                _make_session(
                    "ocpp-ev-1",
                    arrival_step=0,
                    departure_step=8,
                    battery_capacity_kwh=50.0,
                    arrival_soc=0.50,
                    target_soc=0.65,
                    p_charge_max_kw=22.0,
                    p_v2g_max_kw=11.0,
                )
            ],
        }
    )

    profile = res["ocpp_charging_profile"]
    assert profile["profile_purpose"] == "ChargingStationMaxProfile"
    assert profile["charging_rate_unit"] == "kW"
    assert profile["timestep_seconds"] == 900
    assert profile["charging_schedule_periods"] == res["charging_schedule_periods"]

    periods = profile["charging_schedule_periods"]
    assert len(periods) >= 1
    assert periods[0]["start_step"] == 0
    assert periods[0]["start_period_seconds"] == 0
    for i in range(1, len(periods)):
        assert periods[i]["start_step"] > periods[i - 1]["start_step"]
        assert periods[i]["start_period_seconds"] == periods[i]["start_step"] * 900
        # Run-length compressed: adjacent periods must differ
        assert not math.isclose(
            periods[i]["limit_kw"], periods[i - 1]["limit_kw"], abs_tol=1e-9
        )

    reconstructed = _reconstruct_ocpp_series(periods, 0, 8)
    for rec, actual in zip(reconstructed, res["p_fleet_net_kw"], strict=True):
        assert rec == pytest.approx(actual, abs=1e-9)

    sess_periods = res["session_results"][0]["charging_schedule_periods"]
    assert len(sess_periods) >= 1
    assert sess_periods[0]["start_step"] == 0


# ---------------------------------------------------------------------------
# Annual 8,760h and 35,040-step (15-min) exact conservation & scaling tests
# ---------------------------------------------------------------------------
def test_annual_8760h_exact_conservation_and_savings() -> None:
    horizon = 8760
    # Repeating daily profile: evening peak hours 17..20, cheap overnight 0..5 & 22..23
    base_load = [
        70.0 if 17 <= (t % 24) <= 20 else (20.0 if (t % 24) <= 6 else 35.0)
        for t in range(horizon)
    ]
    prices = [
        0.42 if 17 <= (t % 24) <= 20 else (0.10 if (t % 24) <= 6 else 0.22)
        for t in range(horizon)
    ]

    # 364 overnight depot cycles * 2 EVs = 728 sessions across the year
    sessions: list[dict[str, Any]] = []
    for day in range(364):
        arr = day * 24 + 17
        dep = (day + 1) * 24 + 6
        for v in range(2):
            sessions.append(
                _make_session(
                    f"d{day:03d}-v{v}",
                    arrival_step=arr,
                    departure_step=dep,
                    battery_capacity_kwh=60.0,
                    arrival_soc=0.50,
                    target_soc=0.80,
                    v2g_min_soc=0.25,
                    p_charge_max_kw=11.0,
                    p_v2g_max_kw=11.0,
                )
            )

    study = evaluate_ev_fleet_depot(
        {
            "horizon_steps": horizon,
            "timestep_hours": 1.0,
            "p_site_max_kw": 120.0,
            "base_load_kw": base_load,
            "price_eur_per_kwh": prices,
            "strategy": "price_v2g",
            "v2g_enabled": True,
            "sessions": sessions,
        }
    )

    assert study["horizon_steps"] == 8760
    assert study["energy_reconciled"] is True
    assert study["site_cap_respected"] is True
    assert study["smart"]["v2g_floor_respected"] is True
    assert study["smart"]["departure_fulfillment_rate"] == 1.0
    assert study["peak_reduction_kw"] > 0.0
    assert study["cost_savings_eur"] > 0.0
    assert study["smart"]["fleet_energy_balance_error_kwh"] < 1e-6


def test_annual_35040_15min_exact_conservation() -> None:
    horizon = 35040
    # 15-minute intervals: 96 steps/day; peak 17:00-20:00 -> slots 68..79; off-peak 00:00-06:00 -> slots 0..23
    base_load = [
        65.0 if 68 <= (t % 96) < 80 else (18.0 if (t % 96) < 24 else 30.0)
        for t in range(horizon)
    ]
    prices = [
        0.44 if 68 <= (t % 96) < 80 else (0.09 if (t % 96) < 24 else 0.20)
        for t in range(horizon)
    ]

    # 364 daily overnight sessions (52 steps = 13h each) + 1 long multi-week session
    sessions: list[dict[str, Any]] = [
        _make_session(
            f"q-d{day:03d}",
            arrival_step=day * 96 + 68,
            departure_step=(day + 1) * 96 + 24,
            battery_capacity_kwh=64.0,
            arrival_soc=0.50,
            target_soc=0.85,
            v2g_min_soc=0.25,
            p_charge_max_kw=11.0,
            p_v2g_max_kw=11.0,
        )
        for day in range(364)
    ]
    # Add a stationary 1,000-step session to exercise bounded lookahead on long stays
    sessions.append(
        _make_session(
            "stationary-long",
            arrival_step=0,
            departure_step=1000,
            battery_capacity_kwh=80.0,
            arrival_soc=0.60,
            target_soc=0.80,
            v2g_min_soc=0.20,
            p_charge_max_kw=11.0,
            p_v2g_max_kw=11.0,
        )
    )

    res = simulate_ev_fleet_depot(
        {
            "horizon_steps": horizon,
            "timestep_hours": 0.25,
            "p_site_max_kw": 110.0,
            "base_load_kw": base_load,
            "price_eur_per_kwh": prices,
            "strategy": "price_v2g",
            "v2g_enabled": True,
            "sessions": sessions,
        }
    )

    assert res["horizon_steps"] == 35040
    assert res["energy_reconciled"] is True
    assert res["site_cap_respected"] is True
    assert res["v2g_floor_respected"] is True
    assert res["departure_fulfillment_rate"] == 1.0
    assert res["total_v2g_discharge_kwh"] > 0.0
    assert res["fleet_energy_balance_error_kwh"] < 1e-6


# ---------------------------------------------------------------------------
# Adversarial & boundary input validation tests
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "bad_params",
    [
        "not-a-dict",
        {
            "battery_capacity_kwh": math.nan,
            "arrival_soc": 0.2,
            "target_soc": 0.8,
            "p_charge_max_kw": 11.0,
            "arrival_step": 0,
            "departure_step": 4,
        },
        {
            "battery_capacity_kwh": math.inf,
            "arrival_soc": 0.2,
            "target_soc": 0.8,
            "p_charge_max_kw": 11.0,
            "arrival_step": 0,
            "departure_step": 4,
        },
        {
            "battery_capacity_kwh": -50.0,
            "arrival_soc": 0.2,
            "target_soc": 0.8,
            "p_charge_max_kw": 11.0,
            "arrival_step": 0,
            "departure_step": 4,
        },
        {
            "battery_capacity_kwh": True,
            "arrival_soc": 0.2,
            "target_soc": 0.8,
            "p_charge_max_kw": 11.0,
            "arrival_step": 0,
            "departure_step": 4,
        },
        {
            "battery_capacity_kwh": 50.0,
            "arrival_soc": -0.1,
            "target_soc": 0.8,
            "p_charge_max_kw": 11.0,
            "arrival_step": 0,
            "departure_step": 4,
        },
        {
            "battery_capacity_kwh": 50.0,
            "arrival_soc": 0.2,
            "target_soc": 1.1,
            "p_charge_max_kw": 11.0,
            "arrival_step": 0,
            "departure_step": 4,
        },
        {
            "battery_capacity_kwh": 50.0,
            "arrival_soc": 0.2,
            "target_soc": 0.8,
            "min_soc": 0.3,
            "v2g_min_soc": 0.2,
            "p_charge_max_kw": 11.0,
            "arrival_step": 0,
            "departure_step": 4,
        },
        {
            "battery_capacity_kwh": 50.0,
            "arrival_soc": 0.2,
            "target_soc": 0.8,
            "p_charge_max_kw": 0.0,
            "arrival_step": 0,
            "departure_step": 4,
        },
        {
            "battery_capacity_kwh": 50.0,
            "arrival_soc": 0.2,
            "target_soc": 0.8,
            "p_charge_max_kw": 11.0,
            "p_v2g_max_kw": -1.0,
            "arrival_step": 0,
            "departure_step": 4,
        },
        {
            "battery_capacity_kwh": 50.0,
            "arrival_soc": 0.2,
            "target_soc": 0.8,
            "p_charge_max_kw": 11.0,
            "eta_charge": 0.0,
            "arrival_step": 0,
            "departure_step": 4,
        },
        {
            "battery_capacity_kwh": 50.0,
            "arrival_soc": 0.2,
            "target_soc": 0.8,
            "p_charge_max_kw": 11.0,
            "eta_discharge": 1.05,
            "arrival_step": 0,
            "departure_step": 4,
        },
        {
            "battery_capacity_kwh": 50.0,
            "arrival_soc": 0.2,
            "target_soc": 0.8,
            "p_charge_max_kw": 11.0,
            "cc_cv_knee_soc": 0.0,
            "arrival_step": 0,
            "departure_step": 4,
        },
        {
            "battery_capacity_kwh": 50.0,
            "arrival_soc": 0.2,
            "target_soc": 0.8,
            "p_charge_max_kw": 11.0,
            "cv_end_power_fraction": 0.0,
            "arrival_step": 0,
            "departure_step": 4,
        },
        {
            "battery_capacity_kwh": 50.0,
            "arrival_soc": 0.2,
            "target_soc": 0.8,
            "p_charge_max_kw": 11.0,
            "arrival_step": -1,
            "departure_step": 4,
        },
        {
            "battery_capacity_kwh": 50.0,
            "arrival_soc": 0.2,
            "target_soc": 0.8,
            "p_charge_max_kw": 11.0,
            "arrival_step": 4,
            "departure_step": 4,
        },
        {
            "battery_capacity_kwh": 50.0,
            "arrival_soc": 0.2,
            "target_soc": 0.8,
            "p_charge_max_kw": 11.0,
            "arrival_step": True,
            "departure_step": 4,
        },
        {
            "battery_capacity_kwh": 50.0,
            "arrival_soc": 0.2,
            "target_soc": 0.8,
            "p_charge_max_kw": 11.0,
            "arrival_step": 0,
            "departure_step": 4,
            "timestep_hours": 0.0,
        },
    ],
)
def test_compute_ev_charging_envelope_rejects_invalid_inputs(bad_params: Any) -> None:
    with pytest.raises(ValueError):
        compute_ev_charging_envelope(bad_params)


@pytest.mark.parametrize(
    "bad_depot",
    [
        "not-a-dict",
        {"p_site_max_kw": 50.0, "sessions": []},  # missing horizon_steps with scalars
        {"horizon_steps": 0, "p_site_max_kw": 50.0, "sessions": []},
        {"horizon_steps": True, "p_site_max_kw": 50.0, "sessions": []},
        {"p_site_max_kw": [], "sessions": []},
        {"horizon_steps": 4, "sessions": []},  # missing p_site_max_kw
        {"horizon_steps": 4, "p_site_max_kw": -10.0, "sessions": []},
        {
            "horizon_steps": 4,
            "p_site_max_kw": [50.0, 50.0],
            "sessions": [],
        },  # length mismatch
        {
            "horizon_steps": 4,
            "p_site_max_kw": [50.0, math.nan, 50.0, 50.0],
            "sessions": [],
        },
        {
            "horizon_steps": 4,
            "p_site_max_kw": 50.0,
            "base_load_kw": -5.0,
            "sessions": [],
        },
        {
            "horizon_steps": 4,
            "p_site_max_kw": 50.0,
            "price_eur_per_kwh": [0.1, math.inf, 0.1, 0.1],
            "sessions": [],
        },
        {
            "horizon_steps": 4,
            "p_site_max_kw": 50.0,
            "strategy": "unknown",
            "sessions": [],
        },
        {
            "horizon_steps": 4,
            "p_site_max_kw": 50.0,
            "v2g_enabled": "yes",
            "sessions": [],
        },
        {"horizon_steps": 4, "p_site_max_kw": 50.0, "sessions": "not-a-list"},
        {
            "horizon_steps": 4,
            "p_site_max_kw": 50.0,
            "sessions": [_make_session("  ", departure_step=4)],
        },
        {
            "horizon_steps": 4,
            "p_site_max_kw": 50.0,
            "sessions": [
                _make_session("dup", departure_step=4),
                _make_session("dup", departure_step=4),
            ],
        },
        {
            "horizon_steps": 4,
            "p_site_max_kw": 50.0,
            "sessions": [_make_session("oob", arrival_step=0, departure_step=5)],
        },
    ],
)
def test_simulate_ev_fleet_depot_rejects_invalid_inputs(bad_depot: Any) -> None:
    with pytest.raises(ValueError):
        simulate_ev_fleet_depot(bad_depot)


def test_evaluate_ev_fleet_depot_rejects_uncontrolled_as_smart_strategy() -> None:
    with pytest.raises(ValueError, match="evaluate_ev_fleet_depot"):
        evaluate_ev_fleet_depot(
            {
                "horizon_steps": 4,
                "p_site_max_kw": 50.0,
                "strategy": "uncontrolled",
                "sessions": [],
            }
        )
