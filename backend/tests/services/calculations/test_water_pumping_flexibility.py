"""Comprehensive tests for water/WWTP variable-speed pumping & biogas CHP flexibility."""

from __future__ import annotations

import math
import random
from typing import Any

import pytest

from app.services.calculations.water_pumping_flexibility import (
    calculate_pump_efficiency,
    calculate_pump_head_m,
    calculate_pump_power_kw,
    simulate_water_pumping_flexibility,
)


def _scaled_tol(scale: float, rel: float = 1e-9, abs_tol: float = 1e-12) -> float:
    return max(abs_tol, rel * abs(scale))


def _base_payload(
    *,
    horizon: int = 24,
    step_hours: float = 1.0,
    demand: list[float] | None = None,
    prices: list[float] | None = None,
    pump_overrides: dict[str, Any] | None = None,
    reservoir_overrides: dict[str, Any] | None = None,
    biogas: dict[str, Any] | None = None,
    **extra: Any,
) -> dict[str, Any]:
    pump: dict[str, Any] = {
        "h_static_m": 45.0,
        "k_friction_h2_per_m5": 5e-4,
        "q_max_m3_per_h": 200.0,
        "q_min_m3_per_h": 0.0,
        "q_bep_m3_per_h": 140.0,
        "eta_pump_bep": 0.82,
        "eta_pump_min": 0.45,
        "eff_drop_coeff": 0.35,
        "eta_vfd": 0.94,
    }
    if pump_overrides:
        pump.update(pump_overrides)

    reservoir: dict[str, Any] = {
        "capacity_m3": 2000.0,
        "v_min_m3": 200.0,
        "v_fire_reserve_m3": 600.0,
        "v_max_m3": 1900.0,
        "v_init_m3": 1100.0,
    }
    if reservoir_overrides:
        reservoir.update(reservoir_overrides)

    payload: dict[str, Any] = {
        "step_hours": step_hours,
        "water_demand_m3_per_h": demand if demand is not None else [100.0] * horizon,
        "electricity_price_eur_per_kwh": (
            prices
            if prices is not None
            else [0.05 if (h % 24) < 8 else 0.25 for h in range(horizon)]
        ),
        "pump": pump,
        "reservoir": reservoir,
    }
    if biogas is not None:
        payload["biogas"] = biogas
    payload.update(extra)
    return payload


# ---------------------------------------------------------------------------
# 1. Hydraulics & Variable-Speed Affinity Laws
# ---------------------------------------------------------------------------
class TestPumpHydraulics:
    def test_darcy_weisbach_head_exact(self) -> None:
        assert (
            calculate_pump_head_m(0.0, h_static_m=40.0, k_friction_h2_per_m5=1e-3)
            == 40.0
        )
        # H(100) = 40 + 0.001 * 100^2 = 50.0 m
        assert calculate_pump_head_m(
            100.0, h_static_m=40.0, k_friction_h2_per_m5=1e-3
        ) == pytest.approx(50.0, rel=1e-12)
        # Quadratic scaling: doubling Q quadruples friction head
        h1 = (
            calculate_pump_head_m(50.0, h_static_m=20.0, k_friction_h2_per_m5=2e-3)
            - 20.0
        )
        h2 = (
            calculate_pump_head_m(100.0, h_static_m=20.0, k_friction_h2_per_m5=2e-3)
            - 20.0
        )
        assert h2 == pytest.approx(4.0 * h1, rel=1e-12)

    def test_efficiency_curve_peaks_at_bep_and_clamps(self) -> None:
        eta_bep = calculate_pump_efficiency(
            120.0,
            q_bep_m3_per_h=120.0,
            eta_pump_bep=0.84,
            eta_pump_min=0.45,
            eff_drop_coeff=0.4,
        )
        assert eta_bep == pytest.approx(0.84, rel=1e-12)

        eta_low = calculate_pump_efficiency(
            60.0,
            q_bep_m3_per_h=120.0,
            eta_pump_bep=0.84,
            eta_pump_min=0.45,
            eff_drop_coeff=0.4,
        )
        eta_high = calculate_pump_efficiency(
            180.0,
            q_bep_m3_per_h=120.0,
            eta_pump_bep=0.84,
            eta_pump_min=0.45,
            eff_drop_coeff=0.4,
        )
        # Symmetric around BEP for equal |Q - Q_bep|
        assert eta_low == pytest.approx(eta_high, rel=1e-12)
        assert 0.45 < eta_low < 0.84

        # Extreme off-BEP clamps cleanly at eta_pump_min
        eta_clamped = calculate_pump_efficiency(
            500.0,
            q_bep_m3_per_h=100.0,
            eta_pump_bep=0.84,
            eta_pump_min=0.45,
            eff_drop_coeff=0.5,
        )
        assert eta_clamped == pytest.approx(0.45, rel=1e-12)

    def test_pump_power_exact_dimensional_formula_and_zero_flow(self) -> None:
        pump_cfg = {
            "h_static_m": 40.0,
            "k_friction_h2_per_m5": 1e-3,
            "q_max_m3_per_h": 400.0,
            "q_bep_m3_per_h": 360.0,
            "eta_pump_bep": 0.80,
            "eta_pump_min": 0.40,
            "eff_drop_coeff": 0.35,
            "eta_vfd": 0.95,
            "water_density_kg_per_m3": 1000.0,
        }
        assert calculate_pump_power_kw(0.0, pump_cfg) == 0.0

        # At Q = 360 m³/h = 0.1 m³/s, H = 40 + 0.001 * 360^2 = 169.6 m, eta_pump = 0.80
        expected_kw = (1000.0 * 9.80665 * 0.1 * 169.6 / 1000.0) / (0.80 * 0.95)
        assert calculate_pump_power_kw(360.0, pump_cfg) == pytest.approx(
            expected_kw, rel=1e-12
        )

        # Flow above q_max rejected
        with pytest.raises(ValueError, match="flow_m3_per_h"):
            calculate_pump_power_kw(401.0, pump_cfg)


# ---------------------------------------------------------------------------
# 2. Fire-Reserve Invariant, q_min & Shortage Reporting
# ---------------------------------------------------------------------------
class TestReservoirAndFireReserve:
    def test_mandatory_fire_reserve_never_breached_under_extreme_spread(self) -> None:
        prices = [-0.50] * 4 + [5.00] * 16 + [-0.50] * 4
        payload = _base_payload(
            horizon=24,
            prices=prices,
            demand=[120.0] * 24,
            demand_charge_eur_per_kw=25.0,
            reservoir_overrides={
                "capacity_m3": 2000.0,
                "v_min_m3": 100.0,
                "v_fire_reserve_m3": 850.0,
                "v_max_m3": 1900.0,
                "v_init_m3": 1000.0,
            },
        )
        res = simulate_water_pumping_flexibility(payload)
        assert res["v_min_effective_m3"] == 850.0
        assert res["kpis"]["fire_reserve_respected"] is True
        assert res["kpis"]["cost_dominant"] is True

        v_flex = res["flexible"]["timeseries"]["reservoir_volume_m3"]
        v_base = res["baseline"]["timeseries"]["reservoir_volume_m3"]
        assert min(v_flex) >= 850.0 - _scaled_tol(2000.0)
        assert min(v_base) >= 850.0 - _scaled_tol(2000.0)
        assert max(v_flex) <= 1900.0 + _scaled_tol(2000.0)
        assert res["kpis"]["cost_savings_eur"] > 0.0

    def test_zero_usable_reservoir_matches_baseline_without_drift(self) -> None:
        payload = _base_payload(
            horizon=24,
            reservoir_overrides={
                "capacity_m3": 1000.0,
                "v_min_m3": 100.0,
                "v_fire_reserve_m3": 1000.0,
                "v_max_m3": 1000.0,
                "v_init_m3": 1000.0,
            },
        )
        res = simulate_water_pumping_flexibility(payload)
        assert res["kpis"]["fire_reserve_respected"] is True
        assert res["kpis"]["cost_dominant"] is True
        assert res["flexible"]["summary"]["total_cost_eur"] == pytest.approx(
            res["baseline"]["summary"]["total_cost_eur"], rel=1e-12
        )
        assert all(
            v == pytest.approx(1000.0, abs=1e-12)
            for v in res["flexible"]["timeseries"]["reservoir_volume_m3"]
        )

    def test_minimum_stable_pump_flow_enforced(self) -> None:
        q_min = 60.0
        payload = _base_payload(
            horizon=24,
            demand=[25.0 if h % 3 == 0 else 80.0 for h in range(24)],
            prices=[0.04 if h < 8 else 0.28 for h in range(24)],
            pump_overrides={"q_min_m3_per_h": q_min, "q_max_m3_per_h": 180.0},
            reservoir_overrides={
                "capacity_m3": 1500.0,
                "v_min_m3": 200.0,
                "v_fire_reserve_m3": 400.0,
                "v_max_m3": 1400.0,
                "v_init_m3": 800.0,
            },
        )
        res = simulate_water_pumping_flexibility(payload)
        assert res["kpis"]["fire_reserve_respected"] is True
        assert res["kpis"]["cost_dominant"] is True
        for q in res["flexible"]["timeseries"]["pump_flow_m3_per_h"]:
            assert q == 0.0 or (q >= q_min - 1e-9 and q <= 180.0 + 1e-9)

    def test_q_min_enforced_when_v_init_near_or_at_v_max(self) -> None:
        # Verifier Repro 1: v_max - v_init = 20 < q_min * dt = 80
        res1 = simulate_water_pumping_flexibility(
            _base_payload(
                horizon=12,
                step_hours=1.0,
                demand=[30.0] * 12,
                prices=[0.02] * 4 + [0.40] * 8,
                pump_overrides={"q_min_m3_per_h": 80.0, "q_max_m3_per_h": 200.0},
                reservoir_overrides={
                    "capacity_m3": 1000.0,
                    "v_min_m3": 100.0,
                    "v_fire_reserve_m3": 200.0,
                    "v_max_m3": 900.0,
                    "v_init_m3": 880.0,
                },
            )
        )
        assert res1["kpis"]["fire_reserve_respected"] is True
        assert res1["kpis"]["cost_dominant"] is True
        for q in res1["flexible"]["timeseries"]["pump_flow_m3_per_h"]:
            assert q == 0.0 or (q >= 80.0 - 1e-9 and q <= 200.0 + 1e-9)

        # Verifier Repro 2: v_init == v_max == 1000, q_min == 60
        res2 = simulate_water_pumping_flexibility(
            _base_payload(
                horizon=24,
                step_hours=1.0,
                demand=[30.0] * 24,
                prices=[0.05] * 8 + [0.30] * 16,
                pump_overrides={"q_min_m3_per_h": 60.0, "q_max_m3_per_h": 200.0},
                reservoir_overrides={
                    "capacity_m3": 1000.0,
                    "v_min_m3": 100.0,
                    "v_fire_reserve_m3": 200.0,
                    "v_max_m3": 1000.0,
                    "v_init_m3": 1000.0,
                },
            )
        )
        assert res2["kpis"]["fire_reserve_respected"] is True
        assert res2["kpis"]["cost_dominant"] is True
        for q in res2["flexible"]["timeseries"]["pump_flow_m3_per_h"]:
            assert q == 0.0 or (q >= 60.0 - 1e-9 and q <= 200.0 + 1e-9)

        # Degenerate tiny usable tank (< q_min * dt): graceful fallback without breaching fire reserve
        res_tiny = simulate_water_pumping_flexibility(
            _base_payload(
                horizon=6,
                step_hours=1.0,
                demand=[30.0] * 6,
                prices=[0.05, 0.30, 0.05, 0.30, 0.05, 0.30],
                pump_overrides={"q_min_m3_per_h": 80.0, "q_max_m3_per_h": 200.0},
                reservoir_overrides={
                    "capacity_m3": 500.0,
                    "v_min_m3": 100.0,
                    "v_fire_reserve_m3": 480.0,
                    "v_max_m3": 500.0,
                    "v_init_m3": 490.0,
                },
            )
        )
        assert res_tiny["kpis"]["fire_reserve_respected"] is True
        assert res_tiny["kpis"]["cost_dominant"] is True

    def test_infeasible_peak_demand_reports_unmet_water_explicitly(self) -> None:
        # Demand surges above q_max + available reservoir above fire reserve
        payload = _base_payload(
            horizon=6,
            demand=[100.0, 100.0, 500.0, 500.0, 100.0, 100.0],
            prices=[0.10] * 6,
            pump_overrides={"q_max_m3_per_h": 200.0},
            reservoir_overrides={
                "capacity_m3": 600.0,
                "v_min_m3": 100.0,
                "v_fire_reserve_m3": 300.0,
                "v_max_m3": 500.0,
                "v_init_m3": 400.0,
            },
        )
        res = simulate_water_pumping_flexibility(payload)
        assert res["kpis"]["fire_reserve_respected"] is True
        assert res["baseline"]["summary"]["unmet_water_m3"] > 0.0
        assert res["flexible"]["summary"]["unmet_water_m3"] > 0.0
        # Flexible pre-pumps before the surge, so it serves strictly more water than baseline
        assert (
            res["flexible"]["summary"]["total_water_served_m3"]
            > res["baseline"]["summary"]["total_water_served_m3"]
        )
        assert res["flexible"]["summary"]["reservoir_min_observed_m3"] >= 300.0 - 1e-9


# ---------------------------------------------------------------------------
# 3. Friction-Head vs Price-Arbitrage Tradeoff, PV, Negative Prices & Demand Charges
# ---------------------------------------------------------------------------
class TestArbitrageFrictionPVAndPeakShaving:
    def test_flat_prices_with_high_friction_avoids_wasteful_pulsing(self) -> None:
        payload = _base_payload(
            horizon=24,
            demand=[90.0] * 24,
            prices=[0.18] * 24,
            pump_overrides={
                "h_static_m": 20.0,
                "k_friction_h2_per_m5": 5e-3,
                "q_max_m3_per_h": 200.0,
                "q_bep_m3_per_h": 90.0,
            },
        )
        res = simulate_water_pumping_flexibility(payload)
        assert res["kpis"]["cost_dominant"] is True
        assert res["flexible"]["summary"]["total_cost_eur"] <= (
            res["baseline"]["summary"]["total_cost_eur"] + 1e-9
        )
        # Specific energy should not worsen under flat prices
        assert res["flexible"]["summary"]["specific_energy_kwh_per_m3"] <= (
            res["baseline"]["summary"]["specific_energy_kwh_per_m3"] + 1e-6
        )

    def test_high_friction_dampens_arbitrage_flow_peak_vs_zero_friction(self) -> None:
        # Moderate price spread: zero friction pulses to q_max, very high friction smooths flow
        prices = [0.12 if h < 8 else 0.17 for h in range(24)]
        res_no_fric = simulate_water_pumping_flexibility(
            _base_payload(
                horizon=24,
                demand=[80.0] * 24,
                prices=prices,
                pump_overrides={
                    "h_static_m": 30.0,
                    "k_friction_h2_per_m5": 0.0,
                    "eff_drop_coeff": 0.0,
                    "q_max_m3_per_h": 200.0,
                },
            )
        )
        res_hi_fric = simulate_water_pumping_flexibility(
            _base_payload(
                horizon=24,
                demand=[80.0] * 24,
                prices=prices,
                pump_overrides={
                    "h_static_m": 30.0,
                    "k_friction_h2_per_m5": 4e-3,
                    "eff_drop_coeff": 0.35,
                    "q_max_m3_per_h": 200.0,
                    "q_bep_m3_per_h": 100.0,
                },
            )
        )
        max_q_no_fric = max(res_no_fric["flexible"]["timeseries"]["pump_flow_m3_per_h"])
        max_q_hi_fric = max(res_hi_fric["flexible"]["timeseries"]["pump_flow_m3_per_h"])
        assert max_q_no_fric > max_q_hi_fric
        assert res_no_fric["kpis"]["cost_savings_eur"] > 0.0
        assert res_hi_fric["kpis"]["cost_dominant"] is True

    def test_pv_surplus_absorption_and_negative_export_price_curtailment(self) -> None:
        # Sunny midday PV surplus with positive import price and negative export price at noon
        pv = [0.0] * 8 + [80.0] * 8 + [0.0] * 8
        prices = [0.22] * 24
        export_prices = [0.05] * 10 + [-0.08] * 4 + [0.05] * 10
        payload = _base_payload(
            horizon=24,
            demand=[80.0] * 24,
            prices=prices,
            export_price_eur_per_kwh=export_prices,
            pv_generation_kw=pv,
            pump_overrides={"k_friction_h2_per_m5": 2e-4, "q_max_m3_per_h": 220.0},
        )
        res = simulate_water_pumping_flexibility(payload)
        assert res["kpis"]["cost_dominant"] is True
        assert res["kpis"]["cost_savings_eur"] > 0.0
        assert (
            res["flexible"]["summary"]["pv_self_consumed_kwh"]
            > res["baseline"]["summary"]["pv_self_consumed_kwh"]
        )
        assert res["kpis"]["grid_import_reduction_kwh"] > 0.0
        assert res["kpis"]["co2_reduction_kg"] > 0.0
        # Zero export during negative export price hours (h = 10..13)
        for h in range(10, 14):
            assert res["flexible"]["timeseries"]["grid_export_kw"][h] == 0.0

    def test_negative_import_prices_fill_reservoir_and_reduce_cost(self) -> None:
        prices = [0.20] * 10 + [-0.15] * 4 + [0.20] * 10
        payload = _base_payload(
            horizon=24,
            demand=[80.0] * 24,
            prices=prices,
            pump_overrides={"k_friction_h2_per_m5": 1e-4, "q_max_m3_per_h": 240.0},
        )
        res = simulate_water_pumping_flexibility(payload)
        assert res["kpis"]["cost_dominant"] is True
        assert res["kpis"]["cost_savings_eur"] > 0.0
        # Negative-price hours pump much more than baseline
        neg_q_flex = math.fsum(
            res["flexible"]["timeseries"]["pump_flow_m3_per_h"][10:14]
        )
        neg_q_base = math.fsum(
            res["baseline"]["timeseries"]["pump_flow_m3_per_h"][10:14]
        )
        assert neg_q_flex > neg_q_base * 1.5

    def test_peak_demand_charge_shaving_single_and_multi_billing_period(self) -> None:
        # WWTP aeration (aux_load) peaks midday; flat electricity price + high demand charge
        aux = [30.0 if (h % 24) < 10 or (h % 24) >= 18 else 140.0 for h in range(48)]
        payload_single = _base_payload(
            horizon=48,
            demand=[100.0] * 48,
            prices=[0.15] * 48,
            aux_load_kw=aux,
            demand_charge_eur_per_kw=20.0,
        )
        res_single = simulate_water_pumping_flexibility(payload_single)
        assert res_single["kpis"]["cost_dominant"] is True
        assert res_single["kpis"]["peak_demand_reduction_kw"] > 5.0
        assert res_single["kpis"]["demand_charge_savings_eur"] > 0.0

        # Multi-billing-period test (2 periods of 24h each)
        payload_multi = dict(payload_single, billing_period_steps=24)
        res_multi = simulate_water_pumping_flexibility(payload_multi)
        assert res_multi["kpis"]["cost_dominant"] is True
        assert res_multi["kpis"]["demand_charge_savings_eur"] > 0.0


# ---------------------------------------------------------------------------
# 4. WWTP Anaerobic Digester Biogas Gasometer & CHP Co-Dispatch
# ---------------------------------------------------------------------------
class TestBiogasGasometerAndCHP:
    def test_biogas_shifts_from_low_and_negative_prices_to_high_prices(self) -> None:
        prices = [-0.08] * 8 + [0.35] * 8 + [0.05] * 8
        biogas = {
            "inflow_nm3_per_h": [40.0] * 24,
            "gasometer_capacity_nm3": 800.0,
            "g_min_nm3": 50.0,
            "g_max_nm3": 750.0,
            "g_init_nm3": 300.0,
            "biogas_lhv_kwh_per_nm3": 6.0,
            "chp_eta_elec": 0.38,
            "chp_eta_th": 0.45,
            "chp_p_elec_max_kw": 250.0,
            "chp_var_om_eur_per_kwh": 0.01,
        }
        payload = _base_payload(
            horizon=24,
            demand=[100.0] * 24,
            prices=prices,
            aux_load_kw=[120.0] * 24,
            biogas=biogas,
        )
        res = simulate_water_pumping_flexibility(payload)
        assert res["biogas_enabled"] is True
        assert res["kpis"]["cost_dominant"] is True
        assert res["kpis"]["cost_savings_eur"] > 0.0

        # Flexible pauses CHP during negative-price hours and ramps up during peak-price hours
        chp_flex = res["flexible"]["timeseries"]["chp_elec_kw"]
        chp_base = res["baseline"]["timeseries"]["chp_elec_kw"]
        assert math.fsum(chp_flex[:8]) < math.fsum(chp_base[:8])
        assert math.fsum(chp_flex[8:16]) > math.fsum(chp_base[8:16])

        # Exact biogas mass conservation
        for branch in ("baseline", "flexible"):
            ts = res[branch]["timeseries"]
            sm = res[branch]["summary"]
            net_bio = math.fsum(
                (
                    40.0
                    - ts["biogas_chp_nm3_per_h"][t]
                    - ts["biogas_flared_nm3_per_h"][t]
                )
                for t in range(24)
            )
            assert (
                sm["gasometer_end_nm3"] - sm["gasometer_start_nm3"]
            ) == pytest.approx(net_bio, abs=_scaled_tol(800.0))
            assert sm["biogas_conservation_error_nm3"] <= _scaled_tol(800.0)
            assert min(ts["gasometer_volume_nm3"]) >= 50.0 - _scaled_tol(800.0)
            assert max(ts["gasometer_volume_nm3"]) <= 750.0 + _scaled_tol(800.0)
            # Thermal-to-electric ratio exact
            assert sm["chp_th_kwh"] == pytest.approx(
                sm["chp_elec_kwh"] * (0.45 / 0.38), rel=1e-12
            )

    def test_biogas_flaring_reduction_before_inflow_spike(self) -> None:
        # Inflow spikes above CHP capacity at hours 16..19 while gasometer starts near full
        inflow = [15.0] * 16 + [140.0] * 4 + [15.0] * 4
        biogas = {
            "inflow_nm3_per_h": inflow,
            "gasometer_capacity_nm3": 300.0,
            "g_min_nm3": 20.0,
            "g_max_nm3": 280.0,
            "g_init_nm3": 240.0,
            "biogas_lhv_kwh_per_nm3": 6.0,
            "chp_eta_elec": 0.40,
            "chp_eta_th": 0.40,
            "chp_p_elec_max_kw": 168.0,  # 70 Nm3/h max CHP
        }
        payload = _base_payload(
            horizon=24,
            demand=[120.0] * 24,
            prices=[0.20] * 24,
            aux_load_kw=[150.0] * 24,
            biogas=biogas,
        )
        res = simulate_water_pumping_flexibility(payload)
        assert res["kpis"]["cost_dominant"] is True
        assert res["baseline"]["summary"]["biogas_flared_nm3"] > 100.0
        assert res["kpis"]["flared_biogas_reduction_nm3"] > 100.0
        assert (
            res["flexible"]["summary"]["biogas_self_sufficiency_ratio"]
            > res["baseline"]["summary"]["biogas_self_sufficiency_ratio"]
        )
        # Causal safety flaring invariant: flaring only occurs when gasometer is at g_max
        for branch in ("baseline", "flexible"):
            fl = res[branch]["timeseries"]["biogas_flared_nm3_per_h"]
            gv = res[branch]["timeseries"]["gasometer_volume_nm3"]
            for t_idx, flare_rate in enumerate(fl):
                if flare_rate > 1e-9:
                    assert gv[t_idx + 1] == pytest.approx(280.0, abs=_scaled_tol(300.0))

    def test_biogas_causal_flaring_never_vents_stored_gas_before_spike(self) -> None:
        # Verifier repro: inflow spike at step 4 must NOT vent stored gas at steps 0..3
        payload = _base_payload(
            horizon=12,
            demand=[100.0] * 12,
            prices=[0.20] * 12,
            aux_load_kw=[100.0] * 12,
            pump_overrides={
                "h_static_m": 40.0,
                "k_friction_h2_per_m5": 1e-4,
                "q_max_m3_per_h": 200.0,
            },
            reservoir_overrides={
                "capacity_m3": 2000.0,
                "v_min_m3": 200.0,
                "v_fire_reserve_m3": 400.0,
                "v_max_m3": 1800.0,
                "v_init_m3": 1000.0,
            },
            biogas={
                "inflow_nm3_per_h": [10.0] * 4 + [450.0] + [10.0] * 7,
                "gasometer_capacity_nm3": 400.0,
                "g_min_nm3": 20.0,
                "g_max_nm3": 380.0,
                "g_init_nm3": 200.0,
                "chp_p_elec_max_kw": 150.0,
            },
        )
        res = simulate_water_pumping_flexibility(payload)
        assert res["kpis"]["cost_dominant"] is True
        for branch in ("baseline", "flexible"):
            fl = res[branch]["timeseries"]["biogas_flared_nm3_per_h"]
            gv = res[branch]["timeseries"]["gasometer_volume_nm3"]
            sm = res[branch]["summary"]
            # Zero venting before step 4's spike
            assert all(f <= 1e-12 for f in fl[:4])
            for t_idx, flare_rate in enumerate(fl):
                if flare_rate > 1e-9:
                    assert gv[t_idx + 1] == pytest.approx(380.0, abs=_scaled_tol(400.0))
            assert sm["biogas_conservation_error_nm3"] <= _scaled_tol(500.0)
            assert min(gv) >= 20.0 - _scaled_tol(400.0)
            assert max(gv) <= 380.0 + _scaled_tol(400.0)

    def test_grid_import_limit_enforced_jointly_by_pumping_and_biogas_chp(self) -> None:
        # Verifier repro: aux spike (150 kW) exceeds grid_import_limit_kw=120 kW;
        # biogas CHP must prioritize shaving the import limit before price arbitrage.
        payload = _base_payload(
            horizon=12,
            demand=[100.0] * 12,
            prices=[0.20] * 12,
            aux_load_kw=[20.0] * 4 + [150.0] * 4 + [20.0] * 4,
            demand_charge_eur_per_kw=0.0,
            grid_import_limit_kw=120.0,
            pump_overrides={
                "h_static_m": 40.0,
                "k_friction_h2_per_m5": 1e-4,
                "q_max_m3_per_h": 200.0,
            },
            reservoir_overrides={
                "capacity_m3": 2000.0,
                "v_min_m3": 200.0,
                "v_fire_reserve_m3": 400.0,
                "v_max_m3": 1800.0,
                "v_init_m3": 1000.0,
            },
            biogas={
                "inflow_nm3_per_h": [20.0] * 12,
                "gasometer_capacity_nm3": 600.0,
                "g_min_nm3": 50.0,
                "g_max_nm3": 550.0,
                "g_init_nm3": 300.0,
                "chp_p_elec_max_kw": 100.0,
            },
        )
        res = simulate_water_pumping_flexibility(payload)
        assert res["baseline"]["summary"]["peak_grid_import_kw"] <= 120.0 + 1e-9
        assert res["flexible"]["summary"]["peak_grid_import_kw"] <= 120.0 + 1e-9
        assert res["kpis"]["cost_dominant"] is True

    def test_polish_adjacent_pumping_preserves_grid_import_limit_and_savings(
        self,
    ) -> None:
        # Round-10 reproducer: nonlinear friction polishing must enforce grid_import_limit_kw
        # instead of pushing cheap-hour flow above the feeder cap and reverting to baseline.
        payload = {
            "step_hours": 1.0,
            "water_demand_m3_per_h": [50.0, 180.0, 50.0, 180.0],
            "electricity_price_eur_per_kwh": [0.05, 0.50, 0.05, 0.50],
            "demand_charge_eur_per_kw": 0.0,
            "grid_import_limit_kw": 30.0,
            "pump": {
                "h_static_m": 40.0,
                "k_friction_h2_per_m5": 1e-3,
                "q_max_m3_per_h": 200.0,
                "q_min_m3_per_h": 0.0,
            },
            "reservoir": {
                "capacity_m3": 2000.0,
                "v_min_m3": 200.0,
                "v_fire_reserve_m3": 600.0,
                "v_max_m3": 1900.0,
                "v_init_m3": 1100.0,
            },
        }
        res = simulate_water_pumping_flexibility(payload)
        assert res["baseline"]["summary"]["peak_grid_import_kw"] > 30.0
        assert res["flexible"]["summary"]["peak_grid_import_kw"] <= 30.0 + 1e-6
        assert res["kpis"]["cost_savings_eur"] > 25.0
        assert res["kpis"]["cost_dominant"] is True
        assert res["kpis"]["fire_reserve_respected"] is True

    def test_pump_q_min_projection_respects_grid_import_limit(self) -> None:
        # Discrete q_min projection must not push carry volume above grid_import_limit_kw.
        payload = _base_payload(
            horizon=4,
            demand=[85.0, 85.0, 85.0, 85.0],
            prices=[0.20, 0.05, 0.05, 0.50],
            demand_charge_eur_per_kw=0.0,
            grid_import_limit_kw=30.0,
            pump_overrides={"q_min_m3_per_h": 100.0},
        )
        res = simulate_water_pumping_flexibility(payload)
        assert res["baseline"]["summary"]["peak_grid_import_kw"] > 30.0
        assert res["flexible"]["summary"]["peak_grid_import_kw"] <= 30.0 + 1e-6
        assert res["kpis"]["cost_savings_eur"] > 5.0
        for q_val in res["flexible"]["timeseries"]["pump_flow_m3_per_h"]:
            assert q_val == 0.0 or q_val >= 100.0 - 1e-6

    def test_biogas_b_min_projection_preserves_grid_import_limit_shaving(
        self,
    ) -> None:
        # Small CHP import-limit shave (< 0.5 * b_min) must round up to b_min when feasible.
        payload = _base_payload(
            horizon=4,
            demand=[0.0] * 4,
            prices=[0.50, 0.01, 0.50, 0.50],
            aux_load_kw=[80.0, 125.0, 80.0, 80.0],
            demand_charge_eur_per_kw=0.0,
            grid_import_limit_kw=120.0,
            pump_overrides={"h_static_m": 40.0, "k_friction_h2_per_m5": 0.0},
            biogas={
                "inflow_nm3_per_h": [10.0] * 4,
                "gasometer_capacity_nm3": 600.0,
                "g_min_nm3": 50.0,
                "g_max_nm3": 550.0,
                "g_init_nm3": 300.0,
                "chp_p_elec_max_kw": 100.0,
                "chp_p_elec_min_kw": 40.0,
                "chp_var_om_eur_per_kwh": 0.05,
            },
        )
        res = simulate_water_pumping_flexibility(payload)
        assert res["flexible"]["summary"]["peak_grid_import_kw"] <= 120.0 + 1e-6
        assert res["kpis"]["cost_savings_eur"] > 2.0
        for ce in res["flexible"]["timeseries"]["chp_elec_kw"]:
            assert ce == 0.0 or ce >= 40.0 - 1e-6

    def test_biogas_chp_shaves_electrical_peak_and_respects_min_load_and_no_export(
        self,
    ) -> None:
        aux = [40.0] * 8 + [220.0] * 6 + [40.0] * 10
        biogas = {
            "inflow_nm3_per_h": [35.0] * 24,
            "gasometer_capacity_nm3": 900.0,
            "g_min_nm3": 50.0,
            "g_max_nm3": 850.0,
            "g_init_nm3": 400.0,
            "chp_p_elec_max_kw": 200.0,
            "chp_p_elec_min_kw": 40.0,
            "biogas_emission_factor_kg_per_kwh_elec": 0.05,
        }
        payload = _base_payload(
            horizon=24,
            demand=[90.0] * 24,
            prices=[0.18] * 24,
            aux_load_kw=aux,
            demand_charge_eur_per_kw=25.0,
            allow_grid_export=False,
            biogas=biogas,
        )
        res = simulate_water_pumping_flexibility(payload)
        assert res["kpis"]["cost_dominant"] is True
        assert res["kpis"]["peak_demand_reduction_kw"] > 20.0
        assert res["kpis"]["cost_savings_eur"] > 0.0
        assert all(g == 0.0 for g in res["flexible"]["timeseries"]["grid_export_kw"])
        # Active CHP respects chp_p_elec_min_kw
        for ce in res["flexible"]["timeseries"]["chp_elec_kw"]:
            assert ce == 0.0 or ce >= 40.0 - 1e-6

    def test_biogas_chp_min_load_never_liquidates_initial_gasometer_stock(self) -> None:
        # Round-2 verifier 4-step repro: rounding up to b_min must never end below g_target_end
        payload = _base_payload(
            horizon=4,
            step_hours=1.0,
            demand=[0.0] * 4,
            prices=[0.30, 0.30, 0.30, 0.10],
            export_price_eur_per_kwh=[0.01] * 4,
            allow_grid_export=True,
            aux_load_kw=[60.0, 60.0, 60.0, 10.0],
            biogas={
                "inflow_nm3_per_h": [20.0] * 4,
                "gasometer_capacity_nm3": 600.0,
                "g_min_nm3": 50.0,
                "g_max_nm3": 550.0,
                "g_init_nm3": 300.0,
                "chp_p_elec_max_kw": 200.0,
                "chp_p_elec_min_kw": 100.0,
                "chp_var_om_eur_per_kwh": 0.02,
            },
        )
        res = simulate_water_pumping_flexibility(payload)
        g_base_end = res["baseline"]["summary"]["gasometer_end_nm3"]
        g_flex_end = res["flexible"]["summary"]["gasometer_end_nm3"]
        g_target_end = min(300.0, g_base_end)
        g_tol = _scaled_tol(600.0)
        assert g_flex_end >= g_target_end - g_tol
        assert res["kpis"]["cost_dominant"] is True
        for ce in res["flexible"]["timeseries"]["chp_elec_kw"]:
            assert ce == 0.0 or ce >= 100.0 - 1e-6
        fl = res["flexible"]["timeseries"]["biogas_flared_nm3_per_h"]
        gv = res["flexible"]["timeseries"]["gasometer_volume_nm3"]
        for t_idx, flare_rate in enumerate(fl):
            if flare_rate > 1e-9:
                assert gv[t_idx + 1] == pytest.approx(550.0, abs=g_tol)


# ---------------------------------------------------------------------------
# 5. >= 150 Randomized Adversarial Dominance & Conservation Fuzz Trials
# ---------------------------------------------------------------------------
class TestRandomizedFuzzDominanceAndConservation:
    def test_180_randomized_adversarial_scenarios(self) -> None:
        rng = random.Random(221)

        for trial in range(180):
            horizon = rng.choice([8, 16, 24, 48, 72])
            step_hours = rng.choice([0.25, 0.5, 1.0])

            q_max = rng.uniform(60.0, 400.0)
            use_q_min = rng.random() < 0.25
            q_min = rng.uniform(0.1, 0.3) * q_max if use_q_min else 0.0

            # Well-posed demand (servable by pump)
            demand = [rng.uniform(0.0, 0.85 * q_max) for _ in range(horizon)]

            # Include negative prices, wild spreads, flat prices
            mode = trial % 5
            if mode == 0:
                prices = [rng.uniform(-0.25, 0.45) for _ in range(horizon)]
            elif mode == 1:
                p_flat = rng.uniform(0.05, 0.30)
                prices = [p_flat] * horizon
            elif mode == 2:
                prices = [rng.uniform(-0.15, -0.01) for _ in range(horizon)]
            else:
                prices = [
                    rng.uniform(0.01, 0.10) if (t % 8) < 3 else rng.uniform(0.20, 0.60)
                    for t in range(horizon)
                ]

            has_export = rng.random() < 0.6
            export_prices = (
                [p - rng.uniform(0.0, 0.08) for p in prices] if has_export else None
            )
            allow_export = rng.random() < 0.75
            exp_limit = rng.uniform(20.0, 250.0) if rng.random() < 0.35 else None
            imp_limit = rng.uniform(150.0, 500.0) if rng.random() < 0.25 else None

            pv = (
                [max(0.0, rng.uniform(-20.0, 150.0)) for _ in range(horizon)]
                if rng.random() < 0.65
                else None
            )
            aux = (
                [rng.uniform(0.0, 120.0) for _ in range(horizon)]
                if rng.random() < 0.65
                else None
            )

            demand_charge = rng.uniform(5.0, 30.0) if rng.random() < 0.5 else 0.0
            billing_steps = (
                rng.choice([8, 12, 24])
                if (demand_charge > 0.0 and rng.random() < 0.4)
                else None
            )

            # Mix small (500 m³) and huge (500,000 m³) reservoirs
            cap_m3 = rng.choice([500.0, 2500.0, 25000.0, 500_000.0])
            v_min = rng.uniform(0.0, 0.25) * cap_m3
            v_fire = rng.uniform(0.0, 0.45) * cap_m3
            v_min_eff = max(v_min, v_fire)
            v_max = rng.uniform(v_min_eff, cap_m3)
            # Ensure usable tank >= q_min * dt when q_min > 0 so discrete mode is clean
            if q_min > 0.0 and v_max - v_min_eff < q_min * step_hours:
                v_max = min(cap_m3, v_min_eff + q_min * step_hours + 1.0)
                if v_max > cap_m3:
                    v_min = 0.0
                    v_fire = 0.0
                    v_min_eff = 0.0
                    v_max = cap_m3
            v_init = rng.uniform(v_min_eff, v_max)

            k_fric = rng.choice([0.0, 1e-4, 8e-4, 3e-3])
            pump_cfg: dict[str, Any] = {
                "h_static_m": rng.uniform(10.0, 90.0),
                "k_friction_h2_per_m5": k_fric,
                "q_max_m3_per_h": q_max,
                "q_min_m3_per_h": q_min,
                "q_bep_m3_per_h": rng.uniform(0.5, 0.9) * q_max,
                "eta_pump_bep": rng.uniform(0.70, 0.88),
                "eta_pump_min": rng.uniform(0.35, 0.65),
                "eff_drop_coeff": rng.choice([0.0, 0.25, 0.45]),
                "eta_vfd": rng.uniform(0.88, 0.97),
            }

            biogas_cfg: dict[str, Any] | None = None
            if rng.random() < 0.6:
                g_cap = rng.choice([0.0, 300.0, 1500.0, 20000.0])
                g_min = rng.uniform(0.0, 0.2) * g_cap
                g_max = rng.uniform(g_min, g_cap)
                g_init = rng.uniform(g_min, g_max)
                p_chp_max = rng.uniform(20.0, 260.0)
                p_chp_min = (
                    rng.uniform(0.0, 0.25) * p_chp_max if rng.random() < 0.25 else 0.0
                )
                biogas_cfg = {
                    "inflow_nm3_per_h": [
                        rng.uniform(0.0, 90.0) for _ in range(horizon)
                    ],
                    "gasometer_capacity_nm3": g_cap,
                    "g_min_nm3": g_min,
                    "g_max_nm3": g_max,
                    "g_init_nm3": g_init,
                    "biogas_lhv_kwh_per_nm3": rng.uniform(5.2, 6.8),
                    "chp_eta_elec": rng.uniform(0.32, 0.44),
                    "chp_eta_th": rng.uniform(0.35, 0.48),
                    "chp_p_elec_max_kw": p_chp_max,
                    "chp_p_elec_min_kw": p_chp_min,
                    "chp_var_om_eur_per_kwh": rng.uniform(0.0, 0.03),
                }

            payload: dict[str, Any] = {
                "step_hours": step_hours,
                "water_demand_m3_per_h": demand,
                "electricity_price_eur_per_kwh": prices,
                "export_price_eur_per_kwh": export_prices,
                "pv_generation_kw": pv,
                "aux_load_kw": aux,
                "demand_charge_eur_per_kw": demand_charge,
                "billing_period_steps": billing_steps,
                "allow_grid_export": allow_export,
                "grid_export_limit_kw": exp_limit,
                "grid_import_limit_kw": imp_limit,
                "pump": pump_cfg,
                "reservoir": {
                    "capacity_m3": cap_m3,
                    "v_min_m3": v_min,
                    "v_fire_reserve_m3": v_fire,
                    "v_max_m3": v_max,
                    "v_init_m3": v_init,
                },
                "biogas": biogas_cfg,
            }

            res = simulate_water_pumping_flexibility(payload)
            base_s = res["baseline"]["summary"]
            flex_s = res["flexible"]["summary"]

            # 1. Exact total-cost dominance (all well-posed scenarios where baseline respects imp_limit)
            base_imp_excess = (
                math.fsum(
                    (g - imp_limit) * step_hours
                    for g in res["baseline"]["timeseries"]["grid_import_kw"]
                    if g > imp_limit + _scaled_tol(max(imp_limit, 1.0))
                )
                if imp_limit is not None
                else 0.0
            )
            flex_imp_excess = (
                math.fsum(
                    (g - imp_limit) * step_hours
                    for g in res["flexible"]["timeseries"]["grid_import_kw"]
                    if g > imp_limit + _scaled_tol(max(imp_limit, 1.0))
                )
                if imp_limit is not None
                else 0.0
            )
            assert flex_imp_excess <= base_imp_excess + 1e-9

            cost_scale = max(
                abs(base_s["total_cost_eur"]), abs(flex_s["total_cost_eur"]), 1.0
            )
            if base_imp_excess <= 1e-9:
                assert flex_s["total_cost_eur"] <= base_s[
                    "total_cost_eur"
                ] + _scaled_tol(cost_scale), (
                    f"trial {trial} broke dominance: flex={flex_s['total_cost_eur']} > base={base_s['total_cost_eur']}"
                )
                assert res["kpis"]["cost_dominant"] is True

            # 2. Fire-reserve & reservoir bounds never breached
            vol_tol = _scaled_tol(cap_m3)
            assert res["kpis"]["fire_reserve_respected"] is True
            assert flex_s["reservoir_min_observed_m3"] >= v_min_eff - vol_tol
            assert flex_s["reservoir_max_observed_m3"] <= v_max + vol_tol

            # 3. Exact multi-carrier conservation & causal biogas flaring
            for branch_name in ("baseline", "flexible"):
                branch_summary = res[branch_name]["summary"]
                branch_ts = res[branch_name]["timeseries"]
                elec_scale = max(
                    branch_summary["peak_grid_import_kw"],
                    branch_summary["total_elec_load_kwh"]
                    / max(horizon * step_hours, 1.0),
                    1.0,
                )
                assert branch_summary["max_elec_balance_error_kw"] <= _scaled_tol(
                    elec_scale
                )
                assert branch_summary["reservoir_conservation_error_m3"] <= _scaled_tol(
                    max(cap_m3, branch_summary["total_water_pumped_m3"])
                )
                if biogas_cfg is not None:
                    bio_scale = max(
                        biogas_cfg["gasometer_capacity_nm3"],
                        branch_summary["biogas_inflow_nm3"],
                        1.0,
                    )
                    assert branch_summary[
                        "biogas_conservation_error_nm3"
                    ] <= _scaled_tol(bio_scale)
                    g_max_val = biogas_cfg["g_max_nm3"]
                    g_tol = _scaled_tol(max(biogas_cfg["gasometer_capacity_nm3"], 1.0))
                    fl_ts = branch_ts["biogas_flared_nm3_per_h"]
                    gv_ts = branch_ts["gasometer_volume_nm3"]
                    for t_idx, flare_rate in enumerate(fl_ts):
                        if flare_rate > 1e-9:
                            assert gv_ts[t_idx + 1] == pytest.approx(
                                g_max_val, abs=g_tol
                            )
                for val in branch_summary.values():
                    assert math.isfinite(val)

    def test_250_randomized_q_min_fuzz_zero_violations(self) -> None:
        rng = random.Random(22102)
        for trial in range(250):
            horizon = rng.choice([8, 12, 16, 24, 36])
            step_hours = rng.choice([0.25, 0.5, 1.0])
            q_max = rng.uniform(100.0, 300.0)
            q_min = rng.uniform(0.15, 0.55) * q_max
            demand = [rng.uniform(0.0, 0.75 * q_max) for _ in range(horizon)]
            prices = [rng.uniform(-0.10, 0.50) for _ in range(horizon)]

            cap_m3 = rng.uniform(max(500.0, 4.0 * q_min * step_hours), 5000.0)
            v_fire = rng.uniform(0.1, 0.35) * cap_m3
            v_max = rng.uniform(v_fire + 1.5 * q_min * step_hours, cap_m3)
            # Bias v_init close to v_max (including exact v_max) to stress terminal discrete gap
            if trial % 3 == 0:
                v_init = v_max
            elif trial % 3 == 1:
                v_init = rng.uniform(max(v_fire, v_max - q_min * step_hours), v_max)
            else:
                v_init = rng.uniform(v_fire, v_max)

            payload = _base_payload(
                horizon=horizon,
                step_hours=step_hours,
                demand=demand,
                prices=prices,
                demand_charge_eur_per_kw=rng.choice([0.0, 10.0]),
                pump_overrides={
                    "h_static_m": rng.uniform(20.0, 70.0),
                    "k_friction_h2_per_m5": rng.choice([0.0, 2e-4, 1e-3]),
                    "q_min_m3_per_h": q_min,
                    "q_max_m3_per_h": q_max,
                    "q_bep_m3_per_h": 0.75 * q_max,
                },
                reservoir_overrides={
                    "capacity_m3": cap_m3,
                    "v_min_m3": 0.0,
                    "v_fire_reserve_m3": v_fire,
                    "v_max_m3": v_max,
                    "v_init_m3": v_init,
                },
            )
            res = simulate_water_pumping_flexibility(payload)
            q_tol = _scaled_tol(q_min)
            base_viols = [
                q
                for q in res["baseline"]["timeseries"]["pump_flow_m3_per_h"]
                if 1e-12 < q < q_min - q_tol
            ]
            flex_viols = [
                q
                for q in res["flexible"]["timeseries"]["pump_flow_m3_per_h"]
                if 1e-12 < q < q_min - q_tol
            ]
            assert len(flex_viols) <= len(base_viols), (
                f"trial {trial}: flex had q_min violations {flex_viols} vs base {base_viols}"
            )
            if not base_viols:
                assert not flex_viols
            assert res["kpis"]["fire_reserve_respected"] is True
            assert res["kpis"]["cost_dominant"] is True

    def test_150_randomized_chp_p_min_terminal_stock_and_causal_flare_fuzz(
        self,
    ) -> None:
        rng = random.Random(22103)
        for trial in range(150):
            horizon = rng.choice([4, 8, 12, 24, 36])
            step_hours = rng.choice([0.25, 0.5, 1.0])
            prices = [rng.uniform(-0.10, 0.45) for _ in range(horizon)]
            export_prices = [rng.uniform(-0.05, 0.15) for _ in range(horizon)]
            allow_export = rng.random() < 0.7
            demand = [rng.uniform(0.0, 120.0) for _ in range(horizon)]
            aux = [rng.uniform(0.0, 140.0) for _ in range(horizon)]

            g_cap = rng.uniform(250.0, 2000.0)
            g_min = rng.uniform(0.0, 0.2) * g_cap
            g_max = rng.uniform(g_min + 100.0, g_cap)
            g_init = rng.uniform(g_min, g_max)
            p_chp_max = rng.uniform(80.0, 250.0)
            p_chp_min = rng.uniform(0.2, 0.65) * p_chp_max
            inflow = [rng.uniform(0.0, 75.0) for _ in range(horizon)]

            payload = _base_payload(
                horizon=horizon,
                step_hours=step_hours,
                demand=demand,
                prices=prices,
                export_price_eur_per_kwh=export_prices,
                allow_grid_export=allow_export,
                aux_load_kw=aux,
                demand_charge_eur_per_kw=rng.choice([0.0, 15.0]),
                biogas={
                    "inflow_nm3_per_h": inflow,
                    "gasometer_capacity_nm3": g_cap,
                    "g_min_nm3": g_min,
                    "g_max_nm3": g_max,
                    "g_init_nm3": g_init,
                    "biogas_lhv_kwh_per_nm3": rng.uniform(5.5, 6.5),
                    "chp_eta_elec": rng.uniform(0.35, 0.42),
                    "chp_eta_th": rng.uniform(0.38, 0.45),
                    "chp_p_elec_max_kw": p_chp_max,
                    "chp_p_elec_min_kw": p_chp_min,
                    "chp_var_om_eur_per_kwh": rng.uniform(0.0, 0.03),
                },
            )
            res = simulate_water_pumping_flexibility(payload)
            g_tol = _scaled_tol(max(g_cap, 1.0))
            g_base_end = res["baseline"]["summary"]["gasometer_end_nm3"]
            g_flex_end = res["flexible"]["summary"]["gasometer_end_nm3"]
            g_target_end = max(g_min, min(g_init, g_base_end))
            assert g_flex_end >= g_target_end - g_tol, (
                f"trial {trial}: g_flex_end={g_flex_end} < g_target_end={g_target_end}"
            )
            assert res["kpis"]["cost_dominant"] is True
            assert res["flexible"]["summary"]["biogas_conservation_error_nm3"] <= g_tol
            fl = res["flexible"]["timeseries"]["biogas_flared_nm3_per_h"]
            gv = res["flexible"]["timeseries"]["gasometer_volume_nm3"]
            for t_idx, flare_rate in enumerate(fl):
                if flare_rate > 1e-9:
                    assert gv[t_idx + 1] == pytest.approx(g_max, abs=g_tol)
            for ce in res["flexible"]["timeseries"]["chp_elec_kw"]:
                assert ce == 0.0 or ce >= p_chp_min - 1e-6


# ---------------------------------------------------------------------------
# 6. Full-Year 8,760h and 35,040-Step Zero-Drift Runs (Small & Large Reservoirs)
# ---------------------------------------------------------------------------
class TestFullYearZeroDrift:
    def test_8760h_small_500m3_reservoir_with_biogas_zero_drift(self) -> None:
        n = 8760
        demand = [
            40.0 + 25.0 * math.sin(2.0 * math.pi * (h % 24) / 24.0) for h in range(n)
        ]
        prices = [
            -0.03
            if (h % 24) in (13, 14) and (h % 168) < 48
            else 0.14 + 0.10 * math.sin(2.0 * math.pi * (h % 24) / 24.0)
            for h in range(n)
        ]
        pv = [
            max(0.0, 50.0 * math.sin(math.pi * ((h % 24) - 6) / 12.0))
            if 6 <= (h % 24) <= 18
            else 0.0
            for h in range(n)
        ]
        inflow = [
            20.0 + 5.0 * math.cos(2.0 * math.pi * (h % 24) / 24.0) for h in range(n)
        ]

        payload = _base_payload(
            horizon=n,
            step_hours=1.0,
            demand=demand,
            prices=prices,
            pv_generation_kw=pv,
            aux_load_kw=[30.0] * n,
            pump_overrides={
                "h_static_m": 40.0,
                "k_friction_h2_per_m5": 5e-4,
                "q_max_m3_per_h": 120.0,
                "q_bep_m3_per_h": 80.0,
            },
            reservoir_overrides={
                "capacity_m3": 500.0,
                "v_min_m3": 50.0,
                "v_fire_reserve_m3": 150.0,
                "v_max_m3": 480.0,
                "v_init_m3": 300.0,
            },
            biogas={
                "inflow_nm3_per_h": inflow,
                "gasometer_capacity_nm3": 400.0,
                "g_min_nm3": 20.0,
                "g_max_nm3": 380.0,
                "g_init_nm3": 200.0,
                "chp_p_elec_max_kw": 120.0,
            },
        )
        res = simulate_water_pumping_flexibility(payload)
        assert res["horizon_steps"] == 8760
        assert res["kpis"]["fire_reserve_respected"] is True
        assert res["kpis"]["cost_dominant"] is True
        assert res["kpis"]["cost_savings_eur"] > 0.0

        flex_s = res["flexible"]["summary"]
        assert flex_s["reservoir_conservation_error_m3"] <= _scaled_tol(
            flex_s["total_water_pumped_m3"]
        )
        assert flex_s["biogas_conservation_error_nm3"] <= _scaled_tol(
            flex_s["biogas_inflow_nm3"]
        )
        assert flex_s["max_elec_balance_error_kw"] <= _scaled_tol(
            max(flex_s["peak_grid_import_kw"], 1.0)
        )

    def test_35040_step_15min_large_500000m3_reservoir_zero_drift(self) -> None:
        n = 35_040
        dt = 0.25
        # 15-min diurnal water demand & EPEX prices over a full year
        demand = [
            800.0 + 350.0 * math.sin(2.0 * math.pi * (t % 96) / 96.0) for t in range(n)
        ]
        prices = [
            0.12 + 0.09 * math.cos(2.0 * math.pi * (t % 96) / 96.0) for t in range(n)
        ]

        payload = _base_payload(
            horizon=n,
            step_hours=dt,
            demand=demand,
            prices=prices,
            pump_overrides={
                "h_static_m": 55.0,
                "k_friction_h2_per_m5": 0.0,
                "eff_drop_coeff": 0.0,
                "q_max_m3_per_h": 2000.0,
                "q_bep_m3_per_h": 1500.0,
            },
            reservoir_overrides={
                "capacity_m3": 500_000.0,
                "v_min_m3": 50_000.0,
                "v_fire_reserve_m3": 120_000.0,
                "v_max_m3": 480_000.0,
                "v_init_m3": 300_000.0,
            },
        )
        res = simulate_water_pumping_flexibility(payload)
        assert res["horizon_steps"] == 35_040
        assert res["kpis"]["fire_reserve_respected"] is True
        assert res["kpis"]["cost_dominant"] is True
        assert res["kpis"]["cost_savings_eur"] > 0.0

        flex_s = res["flexible"]["summary"]
        base_s = res["baseline"]["summary"]
        assert flex_s["reservoir_min_observed_m3"] >= 120_000.0 - _scaled_tol(500_000.0)
        assert flex_s["reservoir_max_observed_m3"] <= 480_000.0 + _scaled_tol(500_000.0)
        assert flex_s["reservoir_conservation_error_m3"] <= _scaled_tol(
            max(500_000.0, flex_s["total_water_pumped_m3"])
        )
        assert base_s["reservoir_conservation_error_m3"] <= _scaled_tol(
            max(500_000.0, base_s["total_water_pumped_m3"])
        )
        assert flex_s["max_elec_balance_error_kw"] <= _scaled_tol(
            max(flex_s["peak_grid_import_kw"], 1.0)
        )


# ---------------------------------------------------------------------------
# 7. Strict Validation & Degenerate Edge Cases
# ---------------------------------------------------------------------------
class TestValidationAndEdgeCases:
    def test_zero_demand_and_time_varying_emission_factor(self) -> None:
        payload = _base_payload(
            horizon=6,
            demand=[0.0] * 6,
            prices=[0.15] * 6,
            grid_emission_factor_kg_per_kwh=[0.2, 0.3, 0.4, 0.5, 0.3, 0.2],
        )
        res = simulate_water_pumping_flexibility(payload)
        assert res["flexible"]["summary"]["specific_energy_kwh_per_m3"] == 0.0
        assert res["flexible"]["summary"]["biogas_self_sufficiency_ratio"] == 0.0
        assert res["flexible"]["summary"]["total_cost_eur"] == 0.0
        assert res["kpis"]["cost_savings_pct"] == 0.0
        assert res["kpis"]["peak_demand_reduction_pct"] == 0.0

    @pytest.mark.parametrize(
        "bad_value",
        [math.nan, math.inf, -math.inf, True, False, "10.0", None],
    )
    def test_rejects_nan_inf_bool_and_non_numeric(self, bad_value: Any) -> None:
        with pytest.raises(ValueError):
            calculate_pump_head_m(bad_value, h_static_m=30.0)
        with pytest.raises(ValueError):
            simulate_water_pumping_flexibility(_base_payload(step_hours=bad_value))

    def test_rejects_invalid_payload_and_series_shapes(self) -> None:
        with pytest.raises(ValueError, match="payload"):
            simulate_water_pumping_flexibility("not-a-dict")  # type: ignore[arg-type]

        with pytest.raises(ValueError, match="empty"):
            simulate_water_pumping_flexibility(_base_payload(demand=[], prices=[]))

        with pytest.raises(ValueError, match="sequence"):
            simulate_water_pumping_flexibility(
                _base_payload(demand="1234", prices=[0.1] * 4)  # type: ignore[arg-type]
            )

        with pytest.raises(ValueError, match="length"):
            simulate_water_pumping_flexibility(
                _base_payload(demand=[10.0] * 4, prices=[0.1] * 3)
            )

        with pytest.raises(ValueError, match="billing_period_steps"):
            simulate_water_pumping_flexibility(_base_payload(billing_period_steps=0))

        with pytest.raises(ValueError, match="billing_period_steps"):
            simulate_water_pumping_flexibility(_base_payload(billing_period_steps=True))

        with pytest.raises(ValueError, match="allow_grid_export"):
            simulate_water_pumping_flexibility(_base_payload(allow_grid_export=1))

    def test_rejects_invalid_pump_reservoir_and_biogas_bounds(self) -> None:
        # Invalid pump specs
        with pytest.raises(ValueError, match="pump"):
            simulate_water_pumping_flexibility(
                {
                    "step_hours": 1.0,
                    "water_demand_m3_per_h": [1.0],
                    "electricity_price_eur_per_kwh": [0.1],
                    "pump": "bad",
                    "reservoir": {"capacity_m3": 100.0},
                }
            )
        with pytest.raises(ValueError, match="q_min_m3_per_h"):
            simulate_water_pumping_flexibility(
                _base_payload(
                    pump_overrides={"q_min_m3_per_h": 250.0, "q_max_m3_per_h": 200.0}
                )
            )
        with pytest.raises(ValueError, match="eta_pump_min"):
            simulate_water_pumping_flexibility(
                _base_payload(
                    pump_overrides={"eta_pump_bep": 0.70, "eta_pump_min": 0.80}
                )
            )

        # Invalid reservoir / fire reserve bounds
        with pytest.raises(ValueError, match="reservoir"):
            simulate_water_pumping_flexibility(
                {
                    "step_hours": 1.0,
                    "water_demand_m3_per_h": [1.0],
                    "electricity_price_eur_per_kwh": [0.1],
                    "pump": {"h_static_m": 10.0, "q_max_m3_per_h": 10.0},
                    "reservoir": None,
                }
            )
        with pytest.raises(ValueError, match="v_max_m3"):
            simulate_water_pumping_flexibility(
                _base_payload(
                    reservoir_overrides={
                        "capacity_m3": 1000.0,
                        "v_fire_reserve_m3": 800.0,
                        "v_max_m3": 700.0,
                        "v_init_m3": 700.0,
                    }
                )
            )
        with pytest.raises(ValueError, match="v_init_m3"):
            simulate_water_pumping_flexibility(
                _base_payload(
                    reservoir_overrides={
                        "capacity_m3": 1000.0,
                        "v_fire_reserve_m3": 600.0,
                        "v_max_m3": 900.0,
                        "v_init_m3": 500.0,
                    }
                )
            )

        # Invalid biogas specs
        with pytest.raises(ValueError, match="biogas"):
            simulate_water_pumping_flexibility(_base_payload(biogas="bad"))  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="chp_eta_elec"):
            simulate_water_pumping_flexibility(
                _base_payload(
                    horizon=4,
                    biogas={
                        "inflow_nm3_per_h": [10.0] * 4,
                        "gasometer_capacity_nm3": 100.0,
                        "chp_eta_elec": 0.6,
                        "chp_eta_th": 0.5,
                        "chp_p_elec_max_kw": 50.0,
                    },
                )
            )
        with pytest.raises(ValueError, match="chp_p_elec_min_kw"):
            simulate_water_pumping_flexibility(
                _base_payload(
                    horizon=4,
                    biogas={
                        "inflow_nm3_per_h": [10.0] * 4,
                        "gasometer_capacity_nm3": 100.0,
                        "chp_p_elec_max_kw": 50.0,
                        "chp_p_elec_min_kw": 60.0,
                    },
                )
            )
