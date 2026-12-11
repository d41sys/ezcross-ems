"""Tests for ISO/IEC/IEEE 80005 port cold-ironing & EU FuelEU Maritime engine."""

from __future__ import annotations

import math
from typing import Any

import pytest

from app.services.calculations.port_cold_ironing import (
    calculate_auxiliary_diesel_emissions,
    calculate_ops_conversion_chain,
    evaluate_fueleu_maritime_call,
    simulate_port_cold_ironing,
)


def _base_berths() -> list[dict[str, Any]]:
    return [
        {
            "berth_id": "B1-HVSC-6.6",
            "ops_type": "hvsc_6_6kv",
            "max_power_kw": 7500.0,
            "grid_frequency_hz": 50,
            "transformer_efficiency": 0.98,
            "sfc_efficiency": 0.96,
            "standby_loss_kw": 15.0,
        },
        {
            "berth_id": "B2-HVSC-11",
            "ops_type": "hvsc_11kv",
            "max_power_kw": 12000.0,
            "grid_frequency_hz": 50,
            "transformer_efficiency": 0.985,
            "sfc_efficiency": 0.965,
            "standby_loss_kw": 20.0,
        },
        {
            "berth_id": "B3-LVSC",
            "ops_type": "lvsc",
            "max_power_kw": 1000.0,
            "grid_frequency_hz": 60,
            "transformer_efficiency": 0.975,
            "sfc_efficiency": 0.955,
            "standby_loss_kw": 5.0,
        },
        {
            "berth_id": "B4-NONE",
            "ops_type": "none",
            "max_power_kw": 0.0,
            "grid_frequency_hz": 50,
            "standby_loss_kw": 0.0,
        },
    ]


def _assert_all_conservation_identities(
    result: dict[str, Any],
    *,
    bess_capacity_kwh: float = 0.0,
    eta_charge: float = 0.95,
    eta_discharge: float = 0.95,
    soc_min: float = 0.0,
    soc_max: float = 1.0,
    substation_limit_kw: float | None = None,
    tol: float = 1e-9,
) -> None:
    es = result["energy_summary"]
    fin = result["financials"]
    em = result["emissions"]
    ts = result["timeseries"]
    step_hours = result["step_hours"]
    n_steps = result["horizon_steps"]

    # 1. Per-step electrical balance & mutual exclusion
    assert es["max_power_balance_residual_kw"] <= tol
    for t in range(n_steps):
        lhs = (
            ts["grid_import_kw"][t]
            - ts["grid_export_kw"][t]
            + ts["pv_kw"][t]
            + ts["bess_discharge_kw"][t]
        )
        rhs = (
            ts["ops_grid_draw_kw"][t]
            + ts["bess_charge_kw"][t]
            + ts["pv_curtailed_kw"][t]
        )
        scale = max(1.0, abs(lhs), abs(rhs))
        assert abs(lhs - rhs) <= tol * scale
        assert not (ts["bess_charge_kw"][t] > 0.0 and ts["bess_discharge_kw"][t] > 0.0)
        assert not (ts["grid_import_kw"][t] > 0.0 and ts["grid_export_kw"][t] > 0.0)
        if substation_limit_kw is not None:
            assert ts["grid_import_kw"][t] <= substation_limit_kw + tol * max(
                1.0, substation_limit_kw
            )
        if bess_capacity_kwh > 0.0:
            assert soc_min <= ts["bess_soc"][t] <= soc_max

    # 2. Horizon electrical balance
    h_lhs = (
        es["grid_import_kwh"]
        - es["grid_export_kwh"]
        + es["pv_generation_kwh"]
        + es["bess_discharge_kwh"]
    )
    h_rhs = es["ops_grid_draw_kwh"] + es["bess_charge_kwh"] + es["pv_curtailed_kwh"]
    assert abs(h_lhs - h_rhs) <= tol * max(1.0, abs(h_lhs), abs(h_rhs))

    # 3. BESS energy conservation
    assert es["bess_energy_conservation_residual_kwh"] <= tol * max(
        1.0, bess_capacity_kwh
    )
    if bess_capacity_kwh > 0.0:
        expected_delta = (
            math.fsum(
                ts["bess_charge_kw"][t] * eta_charge
                - ts["bess_discharge_kw"][t] / eta_discharge
                for t in range(n_steps)
            )
            * step_hours
        )
        actual_delta = (es["bess_soc_end"] - es["bess_soc_init"]) * bess_capacity_kwh
        assert abs(actual_delta - expected_delta) <= tol * max(1.0, bess_capacity_kwh)

    # 4. Vessel demand & unmet breakdown conservation
    assert abs(
        es["total_vessel_demand_kwh"] - (es["ops_delivered_kwh"] + es["aux_diesel_kwh"])
    ) <= tol * max(1.0, es["total_vessel_demand_kwh"])
    unmet_sum = math.fsum(
        [
            es["ops_unmet_berth_cap_kwh"],
            es["ops_unmet_feeder_limit_kwh"],
            es["ops_unmet_transition_kwh"],
            es["ops_unmet_not_ready_kwh"],
            es["ops_unmet_no_ops_berth_kwh"],
        ]
    )
    assert abs(es["aux_diesel_kwh"] - unmet_sum) <= tol * max(1.0, es["aux_diesel_kwh"])

    # 5. Conversion chain conservation
    assert abs(
        es["ops_grid_draw_kwh"]
        - (
            es["ops_delivered_kwh"]
            + es["ops_conversion_losses_kwh"]
            + es["ops_standby_losses_kwh"]
        )
    ) <= tol * max(1.0, es["ops_grid_draw_kwh"])

    # 6. Emissions & financial reconciliation
    assert abs(
        em["ops_total_co2_kg"] - (em["ops_diesel_co2_kg"] + em["ops_grid_co2_kg"])
    ) <= tol * max(1.0, em["ops_total_co2_kg"])
    assert abs(
        em["net_co2_avoided_kg"] - (em["baseline_co2_kg"] - em["ops_total_co2_kg"])
    ) <= tol * max(1.0, em["baseline_co2_kg"], em["ops_total_co2_kg"])
    assert abs(
        fin["baseline_total_cost_eur"]
        - (
            fin["baseline_diesel_fuel_cost_eur"]
            + fin["baseline_carbon_cost_eur"]
            + fin["baseline_fueleu_penalty_eur"]
        )
    ) <= tol * max(1.0, abs(fin["baseline_total_cost_eur"]))
    assert abs(
        fin["ops_total_cost_eur"]
        - (
            fin["ops_electricity_energy_cost_eur"]
            + fin["ops_demand_charge_eur"]
            + fin["ops_diesel_fuel_cost_eur"]
            + fin["ops_carbon_cost_eur"]
            + fin["ops_fueleu_penalty_eur"]
        )
    ) <= tol * max(1.0, abs(fin["ops_total_cost_eur"]))
    assert abs(
        fin["total_cost_savings_eur"]
        - (fin["baseline_total_cost_eur"] - fin["ops_total_cost_eur"])
    ) <= tol * max(
        1.0, abs(fin["baseline_total_cost_eur"]), abs(fin["ops_total_cost_eur"])
    )


# ---------------------------------------------------------------------------
# 1. ISO/IEC/IEEE 80005-1/-3 Conversion Chain (SFC Engagement vs Bypass)
# ---------------------------------------------------------------------------
class TestOpsConversionChain:
    def test_sfc_bypass_when_frequencies_match_50hz(self) -> None:
        res = calculate_ops_conversion_chain(
            {
                "ops_type": "hvsc_6_6kv",
                "delivered_ops_kw": 2000.0,
                "grid_frequency_hz": 50,
                "vessel_frequency_hz": 50,
                "transformer_efficiency": 0.98,
                "sfc_efficiency": 0.96,
                "standby_loss_kw": 12.0,
            }
        )
        assert res["sfc_engaged"] is False
        assert res["conversion_efficiency"] == pytest.approx(0.98, rel=1e-12)
        expected_grid = 2000.0 / 0.98 + 12.0
        assert res["ops_grid_draw_kw"] == pytest.approx(expected_grid, rel=1e-12)
        assert res["delivered_ops_kw"] + res["conversion_loss_kw"] + res[
            "standby_loss_kw"
        ] == pytest.approx(res["ops_grid_draw_kw"], rel=1e-12)

    def test_sfc_engaged_when_50hz_grid_serves_60hz_vessel(self) -> None:
        res = calculate_ops_conversion_chain(
            {
                "ops_type": "hvsc_11kv",
                "delivered_ops_kw": 4000.0,
                "grid_frequency_hz": 50,
                "vessel_frequency_hz": 60,
                "transformer_efficiency": 0.98,
                "sfc_efficiency": 0.96,
                "standby_loss_kw": 20.0,
            }
        )
        assert res["sfc_engaged"] is True
        eta = 0.98 * 0.96
        assert res["conversion_efficiency"] == pytest.approx(eta, rel=1e-12)
        expected_grid = 4000.0 / eta + 20.0
        assert res["ops_grid_draw_kw"] == pytest.approx(expected_grid, rel=1e-12)
        assert res["conversion_loss_kw"] == pytest.approx(
            4000.0 / eta - 4000.0, rel=1e-12
        )

    def test_lvsc_60hz_to_50hz_and_zero_delivery_and_none_ops(self) -> None:
        res_lvsc = calculate_ops_conversion_chain(
            {
                "ops_type": "lvsc",
                "delivered_ops_kw": 500.0,
                "grid_frequency_hz": 60.0,
                "vessel_frequency_hz": 50.0,
                "transformer_efficiency": 0.97,
                "sfc_efficiency": 0.95,
                "standby_loss_kw": 4.0,
            }
        )
        assert res_lvsc["sfc_engaged"] is True
        assert res_lvsc["conversion_efficiency"] == pytest.approx(
            0.97 * 0.95, rel=1e-12
        )

        res_zero = calculate_ops_conversion_chain(
            {
                "ops_type": "lvsc",
                "delivered_ops_kw": 0.0,
                "grid_frequency_hz": 60,
                "vessel_frequency_hz": 60,
                "standby_loss_kw": 5.0,
            }
        )
        assert res_zero["ops_grid_draw_kw"] == 0.0
        assert res_zero["standby_loss_kw"] == 0.0

        res_none = calculate_ops_conversion_chain(
            {"ops_type": "none", "delivered_ops_kw": 0.0, "standby_loss_kw": 0.0}
        )
        assert res_none["conversion_efficiency"] == 0.0
        assert res_none["sfc_engaged"] is False


# ---------------------------------------------------------------------------
# 2. Multi-Berth Scheduling, Transitions, Berth Caps & Feeder Limits
# ---------------------------------------------------------------------------
class TestMultiBerthPhysics:
    def test_sfc_bypass_vs_engaged_and_back_to_back_calls(self) -> None:
        result = simulate_port_cold_ironing(
            {
                "horizon_steps": 12,
                "step_hours": 1.0,
                "substation_limit_kw": 15000.0,
                "berths": _base_berths(),
                "vessel_calls": [
                    {
                        "call_id": "C-50HZ",
                        "berth_id": "B1-HVSC-6.6",
                        "vessel_type": "container",
                        "gross_tonnage": 35000.0,
                        "arrival_step": 0,
                        "departure_step": 6,
                        "berth_load_kw": 2000.0,
                        "vessel_frequency_hz": 50,
                        "ops_ready": True,
                        "connect_steps": 1,
                        "disconnect_steps": 1,
                    },
                    {
                        # Back-to-back on same berth (arrival == prev departure)
                        "call_id": "C-60HZ",
                        "berth_id": "B1-HVSC-6.6",
                        "vessel_type": "container",
                        "gross_tonnage": 42000.0,
                        "arrival_step": 6,
                        "departure_step": 12,
                        "berth_load_kw": 2000.0,
                        "vessel_frequency_hz": 60,
                        "ops_ready": True,
                        "connect_steps": 1,
                        "disconnect_steps": 1,
                    },
                ],
            }
        )
        c50, c60 = result["call_results"]
        assert c50["sfc_engaged"] is False
        assert c60["sfc_engaged"] is True
        assert c50["conversion_efficiency"] == pytest.approx(0.98, rel=1e-12)
        assert c60["conversion_efficiency"] == pytest.approx(0.98 * 0.96, rel=1e-12)
        # 4 OPS hoteling hours + 2 transition hours each
        assert c50["ops_delivered_kwh"] == pytest.approx(8000.0, rel=1e-12)
        assert c50["aux_diesel_kwh"] == pytest.approx(4000.0, rel=1e-12)
        assert c50["unmet_reasons"] == [
            "connection_transition",
            "disconnection_transition",
        ]
        # 60 Hz vessel draws strictly more grid energy than 50 Hz vessel for same delivery
        assert c60["ops_grid_draw_kwh"] > c50["ops_grid_draw_kwh"]
        assert c60["ops_grid_draw_kwh"] == pytest.approx(
            4.0 * (2000.0 / (0.98 * 0.96) + 15.0), rel=1e-12
        )
        # Transition steps are allowed -> zero FuelEU non-compliance
        assert c50["fueleu_non_compliant_hours"] == 0.0
        assert c50["fueleu_allowed_transition_hours"] == pytest.approx(2.0)
        assert c50["fueleu_compliant_hours"] == pytest.approx(4.0)
        assert c50["fueleu_penalty_eur"] == 0.0
        assert c60["fueleu_penalty_eur"] == 0.0

        b1_summary = next(
            b for b in result["berth_summaries"] if b["berth_id"] == "B1-HVSC-6.6"
        )
        assert b1_summary["call_count"] == 2
        assert b1_summary["occupied_hours"] == pytest.approx(12.0)
        assert b1_summary["utilization_ratio"] == pytest.approx(1.0)
        assert b1_summary["sfc_engaged_hours"] == pytest.approx(4.0)
        _assert_all_conservation_identities(result, substation_limit_kw=15000.0)

    def test_berth_no_ops_not_ready_and_berth_power_cap(self) -> None:
        result = simulate_port_cold_ironing(
            {
                "horizon_steps": 6,
                "step_hours": 1.0,
                "substation_limit_kw": 20000.0,
                "berths": _base_berths(),
                "vessel_calls": [
                    {
                        "call_id": "NO-OPS-BERTH",
                        "berth_id": "B4-NONE",
                        "vessel_type": "container",
                        "gross_tonnage": 15000.0,
                        "arrival_step": 0,
                        "departure_step": 4,
                        "berth_load_kw": 1500.0,
                        "vessel_frequency_hz": 60,
                        "ops_ready": True,
                    },
                    {
                        "call_id": "NOT-READY",
                        "berth_id": "B1-HVSC-6.6",
                        "vessel_type": "passenger",
                        "gross_tonnage": 25000.0,
                        "arrival_step": 0,
                        "departure_step": 3,
                        "berth_load_kw": 3000.0,
                        "vessel_frequency_hz": 60,
                        "ops_ready": False,
                    },
                    {
                        # Exceeds B3-LVSC 1000 kW rating -> 1000 kW OPS + 500 kW diesel
                        "call_id": "BERTH-CAPPED",
                        "berth_id": "B3-LVSC",
                        "vessel_type": "passenger",
                        "gross_tonnage": 8000.0,
                        "arrival_step": 0,
                        "departure_step": 4,
                        "berth_load_kw": 1500.0,
                        "vessel_frequency_hz": 60,
                        "ops_ready": True,
                    },
                ],
            }
        )
        c_none, c_not_ready, c_capped = result["call_results"]
        assert c_none["ops_delivered_kwh"] == 0.0
        assert c_none["unmet_reasons"] == ["berth_no_ops"]
        assert c_none["fueleu_non_compliant_hours"] == pytest.approx(4.0)
        assert c_none["fueleu_penalty_eur"] == pytest.approx(1.50 * 1500.0 * 4.0)

        assert c_not_ready["ops_delivered_kwh"] == 0.0
        assert c_not_ready["unmet_reasons"] == ["vessel_not_ops_ready"]
        assert c_not_ready["fueleu_non_compliant_hours"] == pytest.approx(3.0)
        assert c_not_ready["fueleu_penalty_eur"] == pytest.approx(1.50 * 3000.0 * 3.0)

        assert c_capped["ops_delivered_kwh"] == pytest.approx(4000.0)
        assert c_capped["aux_diesel_kwh"] == pytest.approx(2000.0)
        assert c_capped["unmet_reasons"] == ["berth_capacity_limit"]
        # 2/3 covered => 1/3 non-compliant hours = 4/3 hours
        assert c_capped["fueleu_non_compliant_hours"] == pytest.approx(4.0 / 3.0)
        assert c_capped["fueleu_penalty_eur"] == pytest.approx(
            1.50 * 1500.0 * (4.0 / 3.0)
        )
        _assert_all_conservation_identities(result, substation_limit_kw=20000.0)

    def test_feeder_limit_prioritizes_fueleu_in_scope_and_drops_sub_standby(
        self,
    ) -> None:
        result = simulate_port_cold_ironing(
            {
                "horizon_steps": 4,
                "step_hours": 1.0,
                "substation_limit_kw": 5000.0,
                "berths": [
                    {
                        "berth_id": "B1",
                        "ops_type": "hvsc_6_6kv",
                        "max_power_kw": 6000.0,
                        "grid_frequency_hz": 50,
                        "transformer_efficiency": 1.0,
                        "sfc_efficiency": 1.0,
                        "standby_loss_kw": 0.0,
                    },
                    {
                        "berth_id": "B2",
                        "ops_type": "hvsc_6_6kv",
                        "max_power_kw": 6000.0,
                        "grid_frequency_hz": 50,
                        "transformer_efficiency": 1.0,
                        "sfc_efficiency": 1.0,
                        "standby_loss_kw": 500.0,
                    },
                ],
                "vessel_calls": [
                    {
                        # FuelEU in-scope container takes priority (4800 kW of 5000 kW)
                        "call_id": "IN-SCOPE",
                        "berth_id": "B1",
                        "vessel_type": "container",
                        "gross_tonnage": 30000.0,
                        "arrival_step": 0,
                        "departure_step": 4,
                        "berth_load_kw": 4800.0,
                        "vessel_frequency_hz": 50,
                        "ops_ready": True,
                    },
                    {
                        # Exempt tanker gets remaining 200 kW <= 500 kW standby -> dropped to 0
                        "call_id": "EXEMPT-TANKER",
                        "berth_id": "B2",
                        "vessel_type": "tanker",
                        "gross_tonnage": 40000.0,
                        "arrival_step": 0,
                        "departure_step": 4,
                        "berth_load_kw": 3000.0,
                        "vessel_frequency_hz": 50,
                        "ops_ready": True,
                    },
                ],
            }
        )
        c_in, c_ex = result["call_results"]
        assert c_in["ops_delivered_kwh"] == pytest.approx(4800.0 * 4.0)
        assert c_in["fueleu_penalty_eur"] == 0.0
        assert c_ex["ops_delivered_kwh"] == 0.0
        assert c_ex["aux_diesel_kwh"] == pytest.approx(3000.0 * 4.0)
        assert c_ex["unmet_reasons"] == ["substation_feeder_limit"]
        assert c_ex["fueleu_in_scope"] is False
        _assert_all_conservation_identities(result, substation_limit_kw=5000.0)

    def test_feeder_constrained_same_tier_proportional_and_drop_standby(self) -> None:
        # Two in-scope vessels competing for constrained 3000 kW feeder;
        # one has huge standby so proportional share <= standby -> released to the other!
        result = simulate_port_cold_ironing(
            {
                "horizon_steps": 3,
                "step_hours": 1.0,
                "substation_limit_kw": 3000.0,
                "berths": [
                    {
                        "berth_id": "B1",
                        "ops_type": "hvsc_11kv",
                        "max_power_kw": 5000.0,
                        "grid_frequency_hz": 50,
                        "transformer_efficiency": 1.0,
                        "sfc_efficiency": 1.0,
                        "standby_loss_kw": 0.0,
                    },
                    {
                        "berth_id": "B2",
                        "ops_type": "hvsc_11kv",
                        "max_power_kw": 5000.0,
                        "grid_frequency_hz": 50,
                        "transformer_efficiency": 1.0,
                        "sfc_efficiency": 1.0,
                        "standby_loss_kw": 2000.0,
                    },
                ],
                "vessel_calls": [
                    {
                        "call_id": "C1",
                        "berth_id": "B1",
                        "vessel_type": "container",
                        "gross_tonnage": 20000.0,
                        "arrival_step": 0,
                        "departure_step": 3,
                        "berth_load_kw": 4000.0,
                        "vessel_frequency_hz": 50,
                        "ops_ready": True,
                    },
                    {
                        "call_id": "C2",
                        "berth_id": "B2",
                        "vessel_type": "passenger",
                        "gross_tonnage": 20000.0,
                        "arrival_step": 0,
                        "departure_step": 3,
                        "berth_load_kw": 100.0,
                        "vessel_frequency_hz": 50,
                        "ops_ready": True,
                    },
                ],
            }
        )
        c1, c2 = result["call_results"]
        # C2 share = 3000 * (2100 / 6100) ~= 1032.8 kW <= 2000 kW standby -> dropped!
        # C1 then gets all 3000 kW!
        assert c2["ops_delivered_kwh"] == 0.0
        assert c1["ops_delivered_kwh"] == pytest.approx(3000.0 * 3.0)
        assert result["energy_summary"]["ops_unmet_feeder_limit_kwh"] == pytest.approx(
            (1000.0 + 100.0) * 3.0
        )
        _assert_all_conservation_identities(result, substation_limit_kw=3000.0)

    def test_zero_load_call_empty_calls_and_omit_timeseries(self) -> None:
        empty = simulate_port_cold_ironing(
            {
                "horizon_steps": 4,
                "step_hours": 1.0,
                "substation_limit_kw": 2000.0,
                "berths": [],
                "vessel_calls": [],
                "include_timeseries": False,
            }
        )
        assert "timeseries" not in empty
        assert empty["energy_summary"]["total_vessel_demand_kwh"] == 0.0
        assert empty["energy_summary"]["ops_coverage_ratio"] == 0.0
        assert empty["fueleu_maritime"]["total_calls"] == 0

        zero_load = simulate_port_cold_ironing(
            {
                "horizon_steps": 4,
                "step_hours": 1.0,
                "substation_limit_kw": 2000.0,
                "berths": _base_berths()[:1],
                "vessel_calls": [
                    {
                        "call_id": "ZERO-LOAD",
                        "berth_id": "B1-HVSC-6.6",
                        "vessel_type": "container",
                        "gross_tonnage": 10000.0,
                        "arrival_step": 0,
                        "departure_step": 4,
                        "berth_load_kw": 0.0,
                        "vessel_frequency_hz": 50,
                        "ops_ready": True,
                    }
                ],
            }
        )
        c0 = zero_load["call_results"][0]
        assert c0["ops_coverage_ratio"] == 1.0
        assert c0["fueleu_non_compliant_hours"] == 0.0
        assert c0["fueleu_penalty_eur"] == 0.0
        _assert_all_conservation_identities(zero_load, substation_limit_kw=2000.0)


# ---------------------------------------------------------------------------
# 3. Shore-Side BESS Peak Shaving, Feeder Support, PV & Conservation
# ---------------------------------------------------------------------------
class TestShoreSideBessAndPv:
    def test_bess_supports_feeder_above_substation_limit_and_recharges_off_peak(
        self,
    ) -> None:
        berth = {
            "berth_id": "B1",
            "ops_type": "hvsc_11kv",
            "max_power_kw": 6000.0,
            "grid_frequency_hz": 50,
            "transformer_efficiency": 1.0,
            "sfc_efficiency": 1.0,
            "standby_loss_kw": 0.0,
        }
        calls = [
            {
                "call_id": "PEAK-CRUISE",
                "berth_id": "B1",
                "vessel_type": "passenger",
                "gross_tonnage": 90000.0,
                "arrival_step": 8,
                "departure_step": 12,
                "berth_load_kw": 5000.0,
                "vessel_frequency_hz": 50,
                "ops_ready": True,
            }
        ]
        prices = [0.08 if (t < 8 or t >= 16) else 0.30 for t in range(24)]

        no_bess = simulate_port_cold_ironing(
            {
                "horizon_steps": 24,
                "step_hours": 1.0,
                "substation_limit_kw": 4000.0,
                "berths": [berth],
                "vessel_calls": calls,
                "electricity_price_eur_per_kwh": prices,
                "demand_charge_eur_per_kw": 15.0,
            }
        )
        # Without BESS, 1000 kW * 4h = 4000 kWh is curtailed to diesel!
        assert no_bess["energy_summary"]["ops_unmet_feeder_limit_kwh"] == pytest.approx(
            4000.0
        )
        assert no_bess["fueleu_maritime"]["ops_scenario_penalty_eur"] > 0.0

        bess_cfg = {
            "capacity_kwh": 9000.0,
            "max_charge_kw": 1500.0,
            "max_discharge_kw": 1500.0,
            "eta_charge": 0.95,
            "eta_discharge": 0.95,
            "soc_min": 0.1,
            "soc_max": 0.9,
            "soc_init": 0.8,
            "peak_shave_target_kw": 3500.0,
        }
        with_bess = simulate_port_cold_ironing(
            {
                "horizon_steps": 24,
                "step_hours": 1.0,
                "substation_limit_kw": 4000.0,
                "berths": [berth],
                "vessel_calls": calls,
                "bess": bess_cfg,
                "electricity_price_eur_per_kwh": prices,
                "demand_charge_eur_per_kw": 15.0,
            }
        )
        es = with_bess["energy_summary"]
        # BESS eliminates feeder curtailment AND shaves peak below 4000 kW down to ~3500 kW
        assert es["ops_unmet_feeder_limit_kwh"] == pytest.approx(0.0, abs=1e-9)
        assert with_bess["fueleu_maritime"]["ops_scenario_penalty_eur"] == 0.0
        assert es["peak_grid_import_kw"] <= 3500.0 + 1e-9
        assert es["peak_demand_reduction_kw"] == pytest.approx(1500.0, abs=1e-6)
        assert es["bess_discharge_kwh"] > 0.0
        assert es["bess_charge_kwh"] > 0.0
        assert with_bess["financials"][
            "peak_demand_charge_savings_vs_unshaved_eur"
        ] == pytest.approx(1500.0 * 15.0, abs=1e-6)
        _assert_all_conservation_identities(
            with_bess,
            bess_capacity_kwh=9000.0,
            eta_charge=0.95,
            eta_discharge=0.95,
            soc_min=0.1,
            soc_max=0.9,
            substation_limit_kw=4000.0,
        )

    def test_auto_derived_peak_shave_target_pv_surplus_export_curtail_and_price_arbitrage(
        self,
    ) -> None:
        # PV surplus midday charges BESS first, exports up to export_limit_kw, curtails rest
        pv = [0.0] * 24
        for t in range(10, 15):
            pv[t] = 3000.0
        prices = [
            0.05 if t < 8 else (0.40 if 18 <= t < 21 else 0.15) for t in range(24)
        ]

        res_export = simulate_port_cold_ironing(
            {
                "horizon_steps": 24,
                "step_hours": 1.0,
                "substation_limit_kw": 4000.0,
                "allow_grid_export": True,
                "export_limit_kw": 1000.0,
                "pv_generation_kw": pv,
                "electricity_price_eur_per_kwh": prices,
                "export_price_eur_per_kwh": 0.06,
                "berths": [
                    {
                        "berth_id": "B1",
                        "ops_type": "hvsc_6_6kv",
                        "max_power_kw": 5000.0,
                        "grid_frequency_hz": 50,
                        "transformer_efficiency": 1.0,
                        "sfc_efficiency": 1.0,
                    }
                ],
                "vessel_calls": [
                    {
                        "call_id": "EVENING-VESSEL",
                        "berth_id": "B1",
                        "vessel_type": "container",
                        "gross_tonnage": 18000.0,
                        "arrival_step": 17,
                        "departure_step": 22,
                        "berth_load_kw": 2500.0,
                        "vessel_frequency_hz": 50,
                        "ops_ready": True,
                    }
                ],
                "bess": {
                    "capacity_kwh": 2000.0,
                    "max_charge_kw": 1000.0,
                    "max_discharge_kw": 1000.0,
                    "eta_charge": 0.95,
                    "eta_discharge": 0.95,
                    "soc_min": 0.1,
                    "soc_max": 0.9,
                    "soc_init": 0.5,
                    "discharge_price_threshold_eur_per_kwh": 0.35,
                },
            }
        )
        assert res_export["effective_peak_shave_target_kw"] is not None
        assert res_export["energy_summary"]["grid_export_kwh"] > 0.0
        assert res_export["energy_summary"]["pv_curtailed_kwh"] > 0.0
        assert max(res_export["timeseries"]["grid_export_kw"]) <= 1000.0 + 1e-9
        # Discharged during high-price steps 18-20
        assert any(
            res_export["timeseries"]["bess_discharge_kw"][t] > 0.0
            for t in range(18, 21)
        )
        _assert_all_conservation_identities(
            res_export,
            bess_capacity_kwh=2000.0,
            eta_charge=0.95,
            eta_discharge=0.95,
            soc_min=0.1,
            soc_max=0.9,
            substation_limit_kw=4000.0,
        )

        # With allow_grid_export=False, all excess PV beyond BESS charge is curtailed
        res_no_export = simulate_port_cold_ironing(
            {
                "horizon_steps": 24,
                "step_hours": 1.0,
                "substation_limit_kw": 4000.0,
                "allow_grid_export": False,
                "pv_generation_kw": pv,
                "berths": [
                    {
                        "berth_id": "B1",
                        "ops_type": "hvsc_6_6kv",
                        "max_power_kw": 5000.0,
                    }
                ],
                "vessel_calls": [],
                "bess": {
                    "capacity_kwh": 1000.0,
                    "max_charge_kw": 500.0,
                    "max_discharge_kw": 500.0,
                    "soc_min": 0.1,
                    "soc_max": 0.9,
                    "soc_init": 0.5,
                },
            }
        )
        assert res_no_export["energy_summary"]["grid_export_kwh"] == 0.0
        assert res_no_export["energy_summary"]["pv_curtailed_kwh"] > 0.0
        _assert_all_conservation_identities(
            res_no_export,
            bess_capacity_kwh=1000.0,
            soc_min=0.1,
            soc_max=0.9,
            substation_limit_kw=4000.0,
        )

    def test_zero_usable_soc_window_and_odd_horizon_grid_charge(self) -> None:
        # soc_min == soc_max == soc_init (zero usable energy) + odd horizon_steps (5)
        res = simulate_port_cold_ironing(
            {
                "horizon_steps": 5,
                "step_hours": 1.0,
                "substation_limit_kw": 3000.0,
                "electricity_price_eur_per_kwh": [0.10, 0.12, 0.20, 0.25, 0.15],
                "berths": [
                    {
                        "berth_id": "B1",
                        "ops_type": "hvsc_6_6kv",
                        "max_power_kw": 4000.0,
                    }
                ],
                "vessel_calls": [
                    {
                        "call_id": "C1",
                        "berth_id": "B1",
                        "vessel_type": "container",
                        "gross_tonnage": 15000.0,
                        "arrival_step": 0,
                        "departure_step": 5,
                        "berth_load_kw": 2000.0,
                        "vessel_frequency_hz": 50,
                        "ops_ready": True,
                    }
                ],
                "bess": {
                    "capacity_kwh": 2000.0,
                    "max_charge_kw": 500.0,
                    "max_discharge_kw": 500.0,
                    "soc_min": 0.5,
                    "soc_max": 0.5,
                    "soc_init": 0.5,
                },
            }
        )
        assert res["energy_summary"]["bess_charge_kwh"] == 0.0
        assert res["energy_summary"]["bess_discharge_kwh"] == 0.0
        _assert_all_conservation_identities(
            res,
            bess_capacity_kwh=2000.0,
            soc_min=0.5,
            soc_max=0.5,
            substation_limit_kw=3000.0,
        )

    def test_auto_peak_shave_target_respects_forward_soc_recharge_ceiling(
        self,
    ) -> None:
        # Regression test: idle hours before vessel arrival must NOT assume
        # instantaneous recharge to soc_max ignoring charge_ceiling_kw,
        # max_charge_kw, eta_charge, PV surplus, or charge_price_limit.
        berth = {
            "berth_id": "B1",
            "ops_type": "hvsc_6_6kv",
            "max_power_kw": 2000.0,
            "grid_frequency_hz": 50,
            "transformer_efficiency": 1.0,
            "sfc_efficiency": 1.0,
            "standby_loss_kw": 0.0,
        }
        calls = [
            {
                "call_id": "C1",
                "berth_id": "B1",
                "vessel_type": "container",
                "gross_tonnage": 20000.0,
                "arrival_step": 6,
                "departure_step": 9,
                "berth_load_kw": 1000.0,
                "vessel_frequency_hz": 50,
                "ops_ready": True,
            }
        ]
        default_bess = {
            "capacity_kwh": 4000.0,
            "max_charge_kw": 1000.0,
            "max_discharge_kw": 1200.0,
        }

        # 1. Flat prices, default BESS (soc_min=0.1, soc_max=0.9, soc_init=0.5, eta=0.95):
        # 6 pre-charge hours at charge_ceiling=T + initial 1600 kWh stored must cover
        # 3 discharge hours of (1000 - T) / 0.95 => T = (3000/0.95 - 1600) / (6*0.95 + 3/0.95)
        expected_flat = (3.0 * 1000.0 / 0.95 - 1600.0) / (6.0 * 0.95 + 3.0 / 0.95)
        res_flat = simulate_port_cold_ironing(
            {
                "horizon_steps": 24,
                "step_hours": 1.0,
                "substation_limit_kw": 2000.0,
                "berths": [berth],
                "vessel_calls": calls,
                "bess": default_bess,
            }
        )
        es_flat = res_flat["energy_summary"]
        assert res_flat["effective_peak_shave_target_kw"] == pytest.approx(
            expected_flat, abs=1e-5
        )
        assert es_flat["peak_grid_import_kw"] <= 250.0 + 1e-6
        assert es_flat["peak_grid_import_kw"] == pytest.approx(expected_flat, abs=1e-5)
        assert es_flat["peak_demand_reduction_kw"] >= 750.0 - 1e-6
        assert es_flat["peak_demand_reduction_kw"] == pytest.approx(
            1000.0 - expected_flat, abs=1e-5
        )
        _assert_all_conservation_identities(
            res_flat,
            bess_capacity_kwh=4000.0,
            eta_charge=0.95,
            eta_discharge=0.95,
            soc_min=0.1,
            soc_max=0.9,
            substation_limit_kw=2000.0,
        )

        # 2. TOU prices allowing grid charge only on 4 pre-arrival hours (t=0..3):
        # median=0.20 => only t<4 and t>=16 qualify for grid charging.
        tou_prices = [0.08 if (t < 4 or t >= 16) else 0.30 for t in range(24)]
        expected_tou = (3.0 * 1000.0 / 0.95 - 1600.0) / (4.0 * 0.95 + 3.0 / 0.95)
        res_tou = simulate_port_cold_ironing(
            {
                "horizon_steps": 24,
                "step_hours": 1.0,
                "substation_limit_kw": 2000.0,
                "electricity_price_eur_per_kwh": tou_prices,
                "berths": [berth],
                "vessel_calls": calls,
                "bess": default_bess,
            }
        )
        es_tou = res_tou["energy_summary"]
        assert res_tou["effective_peak_shave_target_kw"] > 200.0
        assert res_tou["effective_peak_shave_target_kw"] == pytest.approx(
            expected_tou, abs=1e-5
        )
        assert es_tou["peak_grid_import_kw"] <= 250.0 + 1e-6
        assert es_tou["peak_grid_import_kw"] == pytest.approx(expected_tou, abs=1e-5)
        assert es_tou["peak_demand_reduction_kw"] >= 750.0 - 1e-6
        _assert_all_conservation_identities(
            res_tou,
            bess_capacity_kwh=4000.0,
            eta_charge=0.95,
            eta_discharge=0.95,
            soc_min=0.1,
            soc_max=0.9,
            substation_limit_kw=2000.0,
        )

        # 3. PV surplus pre-charges BESS to soc_max before arrival -> 0 kW target is truly feasible
        pv_pre = [1000.0 if t < 4 else 0.0 for t in range(24)]
        res_pv = simulate_port_cold_ironing(
            {
                "horizon_steps": 24,
                "step_hours": 1.0,
                "substation_limit_kw": 2000.0,
                "pv_generation_kw": pv_pre,
                "berths": [berth],
                "vessel_calls": calls,
                "bess": default_bess,
            }
        )
        assert res_pv["effective_peak_shave_target_kw"] == pytest.approx(0.0, abs=1e-9)
        assert res_pv["energy_summary"]["peak_grid_import_kw"] == pytest.approx(
            0.0, abs=1e-9
        )
        assert res_pv["energy_summary"]["peak_demand_reduction_kw"] == pytest.approx(
            1000.0, abs=1e-9
        )
        _assert_all_conservation_identities(
            res_pv,
            bess_capacity_kwh=4000.0,
            eta_charge=0.95,
            eta_discharge=0.95,
            soc_min=0.1,
            soc_max=0.9,
            substation_limit_kw=2000.0,
        )

        # 4. Discharge-only BESS (max_charge_kw=0) cannot recharge during idle hours
        expected_dis_only = 1000.0 - (1600.0 * 0.95) / 3.0
        res_dis_only = simulate_port_cold_ironing(
            {
                "horizon_steps": 24,
                "step_hours": 1.0,
                "substation_limit_kw": 2000.0,
                "berths": [berth],
                "vessel_calls": calls,
                "bess": {
                    "capacity_kwh": 4000.0,
                    "max_charge_kw": 0.0,
                    "max_discharge_kw": 1200.0,
                },
            }
        )
        assert res_dis_only["effective_peak_shave_target_kw"] == pytest.approx(
            expected_dis_only, abs=1e-5
        )
        assert res_dis_only["energy_summary"]["peak_grid_import_kw"] == pytest.approx(
            expected_dis_only, abs=1e-5
        )
        _assert_all_conservation_identities(
            res_dis_only,
            bess_capacity_kwh=4000.0,
            eta_charge=0.95,
            eta_discharge=0.95,
            soc_min=0.1,
            soc_max=0.9,
            substation_limit_kw=2000.0,
        )


# ---------------------------------------------------------------------------
# 4. EU FuelEU Maritime (2023/1805) Compliance & Art. 23 Penalty
# ---------------------------------------------------------------------------
class TestFuelEuMaritimeCompliance:
    def test_scope_exemptions_and_art23_penalty(self) -> None:
        # Container >= 5000 GT, >= 2h -> in scope
        in_scope = evaluate_fueleu_maritime_call(
            {
                "vessel_type": "container",
                "gross_tonnage": 5000.0,
                "berth_duration_hours": 2.0,
                "berth_load_kw": 1200.0,
                "non_compliant_hours": 1.25,
                "compliant_hours": 0.75,
            }
        )
        assert in_scope["fueleu_in_scope"] is True
        assert in_scope["exemption_reasons"] == []
        assert in_scope["fueleu_penalty_eur"] == pytest.approx(1.50 * 1200.0 * 1.25)
        assert in_scope["baseline_fueleu_penalty_eur"] == pytest.approx(
            1.50 * 1200.0 * 2.0
        )

        # Round-up Art. 23(5) whole-hour mode
        in_scope_ceil = evaluate_fueleu_maritime_call(
            {
                "vessel_type": "passenger",
                "gross_tonnage": 60000.0,
                "berth_duration_hours": 5.5,
                "berth_load_kw": 4000.0,
                "non_compliant_hours": 1.25,
                "compliant_hours": 4.25,
                "round_up_non_compliant_hours": True,
            }
        )
        assert in_scope_ceil["fueleu_penalty_eur"] == pytest.approx(1.50 * 4000.0 * 2.0)
        assert in_scope_ceil["baseline_fueleu_penalty_eur"] == pytest.approx(
            1.50 * 4000.0 * 6.0
        )

        # Exempt by vessel type (roro), GT (< 5000), and stay (< 2h)
        exempt_all = evaluate_fueleu_maritime_call(
            {
                "vessel_type": "roro",
                "gross_tonnage": 4999.0,
                "berth_duration_hours": 1.75,
                "berth_load_kw": 1000.0,
                "non_compliant_hours": 1.75,
            }
        )
        assert exempt_all["fueleu_in_scope"] is False
        assert exempt_all["exemption_reasons"] == [
            "vessel_type_exempt",
            "below_gross_tonnage_threshold",
            "stay_below_minimum_hours_threshold",
        ]
        assert exempt_all["fueleu_penalty_eur"] == 0.0
        assert exempt_all["baseline_fueleu_penalty_eur"] == 0.0


# ---------------------------------------------------------------------------
# 5. Emissions Avoidance, Financials & CalculationConfig Integration
# ---------------------------------------------------------------------------
class TestEmissionsFinancialsAndConfig:
    def test_diesel_emissions_and_config_override_with_negative_prices(self) -> None:
        em = calculate_auxiliary_diesel_emissions({"aux_diesel_kwh": 1000.0})
        assert em["fuel_kg"] == pytest.approx(215.0)
        assert em["fuel_l"] == pytest.approx(215.0 / 0.85)
        assert em["fuel_thermal_mwh"] == pytest.approx(215.0 * 11.86 / 1000.0)
        assert em["co2_kg"] == pytest.approx(215.0 * 3.206)
        assert em["nox_kg"] == pytest.approx(11.0)
        assert em["sox_kg"] == pytest.approx(0.43)
        assert em["pm25_kg"] == pytest.approx(0.30)

        config = {
            "tariffs": {"flat_import_eur_kwh": 0.12, "flat_export_eur_kwh": 0.04},
            "kpi": {"emission_factor": {"SE": 0.013, "EU": 0.295}},
            "constants": {"hours_per_year": 8760.0},
        }
        res_se = simulate_port_cold_ironing(
            {
                "horizon_steps": 10,
                "step_hours": 1.0,
                "country": "SE",
                "substation_limit_kw": 10000.0,
                "berths": _base_berths()[:1],
                "vessel_calls": [
                    {
                        "call_id": "SWEDISH-BOX",
                        "berth_id": "B1-HVSC-6.6",
                        "vessel_type": "container",
                        "gross_tonnage": 30000.0,
                        "arrival_step": 0,
                        "departure_step": 10,
                        "berth_load_kw": 2000.0,
                        "vessel_frequency_hz": 50,
                        "ops_ready": True,
                    }
                ],
            },
            config=config,  # type: ignore[arg-type]
        )
        # Clean Swedish grid achieves >97% net CO2 reduction!
        assert (
            res_se["emissions"]["net_co2_avoided_kg"]
            > 0.97 * res_se["emissions"]["baseline_co2_kg"]
        )
        assert res_se["emissions"]["avoided_nox_kg"] == pytest.approx(
            res_se["emissions"]["baseline_nox_kg"]
        )
        assert res_se["financials"]["total_cost_savings_eur"] > 0.0
        assert res_se["financials"]["annualized_savings_eur"] == pytest.approx(
            res_se["financials"]["total_cost_savings_eur"] * (8760.0 / 10.0)
        )
        _assert_all_conservation_identities(res_se, substation_limit_kw=10000.0)

        # Fallback to EU emission factor in config when unknown country given,
        # and negative electricity prices accepted
        res_neg = simulate_port_cold_ironing(
            {
                "horizon_steps": 4,
                "step_hours": 1.0,
                "country": "XX",
                "substation_limit_kw": 5000.0,
                "electricity_price_eur_per_kwh": [-0.05, -0.02, 0.10, 0.10],
                "berths": _base_berths()[:1],
                "vessel_calls": [
                    {
                        "call_id": "NEG-PRICE",
                        "berth_id": "B1-HVSC-6.6",
                        "vessel_type": "container",
                        "gross_tonnage": 10000.0,
                        "arrival_step": 0,
                        "departure_step": 2,
                        "berth_load_kw": 1000.0,
                        "vessel_frequency_hz": 50,
                        "ops_ready": True,
                    }
                ],
            },
            config=config,  # type: ignore[arg-type]
        )
        assert res_neg["financials"]["ops_electricity_energy_cost_eur"] < 0.0
        _assert_all_conservation_identities(res_neg, substation_limit_kw=5000.0)


# ---------------------------------------------------------------------------
# 6. 8,760-Hour & 35,040-Step (15-min) Zero-Drift Conservation & Determinism
# ---------------------------------------------------------------------------
class TestAnnualZeroDriftConservation:
    def test_8760h_annual_simulation_zero_drift_and_deterministic(self) -> None:
        horizon = 8760
        berths = [
            {
                "berth_id": "B1",
                "ops_type": "hvsc_6_6kv",
                "max_power_kw": 6000.0,
                "grid_frequency_hz": 50,
                "transformer_efficiency": 0.98,
                "sfc_efficiency": 0.96,
                "standby_loss_kw": 12.0,
            },
            {
                "berth_id": "B2",
                "ops_type": "hvsc_11kv",
                "max_power_kw": 10000.0,
                "grid_frequency_hz": 50,
                "transformer_efficiency": 0.985,
                "sfc_efficiency": 0.965,
                "standby_loss_kw": 18.0,
            },
        ]
        calls: list[dict[str, Any]] = []
        for day in range(365):
            base = day * 24
            calls.append(
                {
                    "call_id": f"CONT-{day}",
                    "berth_id": "B1",
                    "vessel_type": "container",
                    "gross_tonnage": 40000.0,
                    "arrival_step": base + 6,
                    "departure_step": base + 18,
                    "berth_load_kw": 2800.0,
                    "vessel_frequency_hz": 60 if day % 2 == 0 else 50,
                    "ops_ready": True,
                    "connect_steps": 1,
                    "disconnect_steps": 1,
                }
            )
            if day % 2 == 0:
                calls.append(
                    {
                        "call_id": f"CRUISE-{day}",
                        "berth_id": "B2",
                        "vessel_type": "passenger",
                        "gross_tonnage": 85000.0,
                        "arrival_step": base + 8,
                        "departure_step": base + 16,
                        "berth_load_kw": 5200.0,
                        "vessel_frequency_hz": 60,
                        "ops_ready": True,
                        "connect_steps": 1,
                        "disconnect_steps": 1,
                    }
                )

        pv = [
            max(0.0, 2200.0 * math.sin(math.pi * ((h % 24) - 6) / 12.0))
            if 6 <= (h % 24) <= 18
            else 0.0
            for h in range(horizon)
        ]
        prices = [0.09 if (h % 24) < 7 else 0.22 for h in range(horizon)]

        payload: dict[str, Any] = {
            "horizon_steps": horizon,
            "step_hours": 1.0,
            "substation_limit_kw": 7500.0,
            "berths": berths,
            "vessel_calls": calls,
            "pv_generation_kw": pv,
            "electricity_price_eur_per_kwh": prices,
            "bess": {
                "capacity_kwh": 8000.0,
                "max_charge_kw": 2500.0,
                "max_discharge_kw": 2500.0,
                "eta_charge": 0.94,
                "eta_discharge": 0.94,
                "soc_min": 0.10,
                "soc_max": 0.90,
                "soc_init": 0.50,
            },
        }

        res1 = simulate_port_cold_ironing(payload)
        res2 = simulate_port_cold_ironing(payload)
        assert res1["energy_summary"] == res2["energy_summary"]
        assert res1["fueleu_maritime"] == res2["fueleu_maritime"]
        assert res1["financials"] == res2["financials"]

        assert res1["horizon_hours"] == pytest.approx(8760.0)
        assert res1["energy_summary"]["bess_equivalent_full_cycles"] > 10.0
        _assert_all_conservation_identities(
            res1,
            bess_capacity_kwh=8000.0,
            eta_charge=0.94,
            eta_discharge=0.94,
            soc_min=0.10,
            soc_max=0.90,
            substation_limit_kw=7500.0,
            tol=1e-9,
        )

    def test_35040_step_15min_annual_simulation_zero_drift(self) -> None:
        horizon = 35040
        berths = [
            {
                "berth_id": "B1",
                "ops_type": "hvsc_6_6kv",
                "max_power_kw": 5000.0,
                "grid_frequency_hz": 50,
                "transformer_efficiency": 0.98,
                "sfc_efficiency": 0.96,
                "standby_loss_kw": 10.0,
            }
        ]
        calls: list[dict[str, Any]] = [
            {
                "call_id": f"Q-{day}",
                "berth_id": "B1",
                "vessel_type": "container",
                "gross_tonnage": 25000.0,
                "arrival_step": day * 96 + 24,
                "departure_step": day * 96 + 64,
                "berth_load_kw": 3500.0,
                "vessel_frequency_hz": 60,
                "ops_ready": True,
                "connect_steps": 2,
                "disconnect_steps": 2,
            }
            for day in range(365)
        ]
        pv = [
            1500.0 * math.sin(math.pi * ((step % 96) - 24) / 48.0)
            if 24 <= (step % 96) <= 72
            else 0.0
            for step in range(horizon)
        ]
        prices = [0.08 if (step % 96) < 24 else 0.24 for step in range(horizon)]

        res = simulate_port_cold_ironing(
            {
                "horizon_steps": horizon,
                "step_hours": 0.25,
                "substation_limit_kw": 3200.0,
                "berths": berths,
                "vessel_calls": calls,
                "pv_generation_kw": pv,
                "electricity_price_eur_per_kwh": prices,
                "bess": {
                    "capacity_kwh": 4000.0,
                    "max_charge_kw": 1500.0,
                    "max_discharge_kw": 1500.0,
                    "eta_charge": 0.95,
                    "eta_discharge": 0.93,
                    "soc_min": 0.15,
                    "soc_max": 0.85,
                    "soc_init": 0.60,
                    "peak_shave_target_kw": 2600.0,
                },
            }
        )
        assert res["horizon_hours"] == pytest.approx(8760.0)
        assert res["energy_summary"]["bess_equivalent_full_cycles"] > 50.0
        _assert_all_conservation_identities(
            res,
            bess_capacity_kwh=4000.0,
            eta_charge=0.95,
            eta_discharge=0.93,
            soc_min=0.15,
            soc_max=0.85,
            substation_limit_kw=3200.0,
            tol=1e-9,
        )


# ---------------------------------------------------------------------------
# 7. Strict Input Validation
# ---------------------------------------------------------------------------
class TestStrictValidation:
    @pytest.mark.parametrize(
        "bad_payload",
        [
            "not-a-dict",
            {"horizon_steps": 0, "substation_limit_kw": 1000.0},
            {"horizon_steps": True, "substation_limit_kw": 1000.0},
            {"horizon_steps": 4, "step_hours": 0.0, "substation_limit_kw": 1000.0},
            {"horizon_steps": 4, "step_hours": -1.0, "substation_limit_kw": 1000.0},
            {
                "horizon_steps": 4,
                "step_hours": float("nan"),
                "substation_limit_kw": 1000.0,
            },
            {
                "horizon_steps": 4,
                "step_hours": float("inf"),
                "substation_limit_kw": 1000.0,
            },
            {"horizon_steps": 4, "step_hours": True, "substation_limit_kw": 1000.0},
            {"horizon_steps": 4},  # missing substation_limit_kw
            {"horizon_steps": 4, "substation_limit_kw": -10.0},
            {"horizon_steps": 4, "substation_limit_kw": False},
            {"horizon_steps": 4, "substation_limit_kw": 1000.0, "berths": "bad"},
            {"horizon_steps": 4, "substation_limit_kw": 1000.0, "berths": ["bad"]},
            {
                "horizon_steps": 4,
                "substation_limit_kw": 1000.0,
                "berths": [{"berth_id": "", "ops_type": "lvsc", "max_power_kw": 500.0}],
            },
            {
                "horizon_steps": 4,
                "substation_limit_kw": 1000.0,
                "berths": [
                    {"berth_id": "B1", "ops_type": "lvsc", "max_power_kw": 500.0},
                    {"berth_id": "B1", "ops_type": "lvsc", "max_power_kw": 500.0},
                ],
            },
            {
                "horizon_steps": 4,
                "substation_limit_kw": 1000.0,
                "berths": [
                    {"berth_id": "B1", "ops_type": "hvsc_20kv", "max_power_kw": 500.0}
                ],
            },
            {
                "horizon_steps": 4,
                "substation_limit_kw": 1000.0,
                "berths": [
                    {"berth_id": "B1", "ops_type": "none", "max_power_kw": 100.0}
                ],
            },
            {
                "horizon_steps": 4,
                "substation_limit_kw": 1000.0,
                "berths": [
                    {"berth_id": "B1", "ops_type": "none", "standby_loss_kw": 5.0}
                ],
            },
            {
                "horizon_steps": 4,
                "substation_limit_kw": 1000.0,
                "berths": [
                    {"berth_id": "B1", "ops_type": "lvsc"}
                ],  # missing max_power_kw
            },
            {
                "horizon_steps": 4,
                "substation_limit_kw": 1000.0,
                "berths": [
                    {
                        "berth_id": "B1",
                        "ops_type": "lvsc",
                        "max_power_kw": 500.0,
                        "grid_frequency_hz": 55,
                    }
                ],
            },
            {
                "horizon_steps": 4,
                "substation_limit_kw": 1000.0,
                "berths": [
                    {
                        "berth_id": "B1",
                        "ops_type": "lvsc",
                        "max_power_kw": 500.0,
                        "transformer_efficiency": 0.0,
                    }
                ],
            },
            {
                "horizon_steps": 4,
                "substation_limit_kw": 1000.0,
                "berths": [
                    {
                        "berth_id": "B1",
                        "ops_type": "lvsc",
                        "max_power_kw": 500.0,
                        "sfc_efficiency": 1.05,
                    }
                ],
            },
            {
                "horizon_steps": 4,
                "substation_limit_kw": 1000.0,
                "berths": [],
                "pv_generation_kw": [0.0, 0.0],  # wrong length
            },
            {
                "horizon_steps": 4,
                "substation_limit_kw": 1000.0,
                "berths": [],
                "pv_generation_kw": [0.0, -1.0, 0.0, 0.0],
            },
            {
                "horizon_steps": 4,
                "substation_limit_kw": 1000.0,
                "berths": [],
                "pv_generation_kw": "bad",
            },
            {
                "horizon_steps": 4,
                "substation_limit_kw": 1000.0,
                "berths": [],
                "bess": "bad",
            },
            {
                "horizon_steps": 4,
                "substation_limit_kw": 1000.0,
                "berths": [],
                "bess": {
                    "capacity_kwh": 1000.0,
                    "soc_min": 0.6,
                    "soc_init": 0.5,
                    "soc_max": 0.9,
                },
            },
            {
                "horizon_steps": 4,
                "substation_limit_kw": 1000.0,
                "berths": [],
                "bess": {
                    "capacity_kwh": 1000.0,
                    "soc_min": 0.1,
                    "soc_init": 0.95,
                    "soc_max": 0.9,
                },
            },
            {
                "horizon_steps": 4,
                "substation_limit_kw": 1000.0,
                "berths": [],
                "bess": {"capacity_kwh": 1000.0, "eta_charge": 0.0},
            },
            {
                "horizon_steps": 4,
                "substation_limit_kw": 1000.0,
                "berths": [],
                "bess": {"capacity_kwh": 1000.0, "peak_shave_target_kw": -5.0},
            },
            {
                "horizon_steps": 4,
                "substation_limit_kw": 1000.0,
                "berths": [],
                "allow_grid_export": 1,
            },
        ],
    )
    def test_invalid_top_level_berth_and_bess_inputs(self, bad_payload: Any) -> None:
        with pytest.raises(ValueError):
            simulate_port_cold_ironing(bad_payload)

    def test_vessel_call_overlap_and_validation_errors(self) -> None:
        berths = _base_berths()[:1]

        # Overlapping calls on same berth
        with pytest.raises(ValueError, match="Overlapping vessel calls"):
            simulate_port_cold_ironing(
                {
                    "horizon_steps": 10,
                    "substation_limit_kw": 5000.0,
                    "berths": berths,
                    "vessel_calls": [
                        {
                            "call_id": "A",
                            "berth_id": "B1-HVSC-6.6",
                            "vessel_type": "container",
                            "gross_tonnage": 10000.0,
                            "arrival_step": 0,
                            "departure_step": 5,
                            "berth_load_kw": 1000.0,
                        },
                        {
                            "call_id": "B",
                            "berth_id": "B1-HVSC-6.6",
                            "vessel_type": "container",
                            "gross_tonnage": 10000.0,
                            "arrival_step": 4,
                            "departure_step": 8,
                            "berth_load_kw": 1000.0,
                        },
                    ],
                }
            )

        bad_calls_cases: list[Any] = [
            "not-a-list",
            ["not-a-dict"],
            [
                {
                    "call_id": "DUP",
                    "berth_id": "B1-HVSC-6.6",
                    "vessel_type": "container",
                    "gross_tonnage": 10000.0,
                    "arrival_step": 0,
                    "departure_step": 2,
                    "berth_load_kw": 1000.0,
                },
                {
                    "call_id": "DUP",
                    "berth_id": "B1-HVSC-6.6",
                    "vessel_type": "container",
                    "gross_tonnage": 10000.0,
                    "arrival_step": 3,
                    "departure_step": 5,
                    "berth_load_kw": 1000.0,
                },
            ],
            [
                {
                    "call_id": "UNKNOWN-BERTH",
                    "berth_id": "NOPE",
                    "vessel_type": "container",
                    "gross_tonnage": 10000.0,
                    "arrival_step": 0,
                    "departure_step": 2,
                    "berth_load_kw": 1000.0,
                }
            ],
            [
                {
                    "call_id": "BAD-TYPE",
                    "berth_id": "B1-HVSC-6.6",
                    "vessel_type": "submarine",
                    "gross_tonnage": 10000.0,
                    "arrival_step": 0,
                    "departure_step": 2,
                    "berth_load_kw": 1000.0,
                }
            ],
            [
                {
                    "call_id": "BAD-ORDER",
                    "berth_id": "B1-HVSC-6.6",
                    "vessel_type": "container",
                    "gross_tonnage": 10000.0,
                    "arrival_step": 4,
                    "departure_step": 4,
                    "berth_load_kw": 1000.0,
                }
            ],
            [
                {
                    "call_id": "OUT-OF-HORIZON",
                    "berth_id": "B1-HVSC-6.6",
                    "vessel_type": "container",
                    "gross_tonnage": 10000.0,
                    "arrival_step": 2,
                    "departure_step": 11,
                    "berth_load_kw": 1000.0,
                }
            ],
            [
                {
                    "call_id": "BAD-TRANSITION",
                    "berth_id": "B1-HVSC-6.6",
                    "vessel_type": "container",
                    "gross_tonnage": 10000.0,
                    "arrival_step": 0,
                    "departure_step": 3,
                    "berth_load_kw": 1000.0,
                    "connect_steps": 2,
                    "disconnect_steps": 2,
                }
            ],
            [
                {
                    "call_id": "BAD-OPS-READY",
                    "berth_id": "B1-HVSC-6.6",
                    "vessel_type": "container",
                    "gross_tonnage": 10000.0,
                    "arrival_step": 0,
                    "departure_step": 3,
                    "berth_load_kw": 1000.0,
                    "ops_ready": "yes",
                }
            ],
        ]
        for bad_calls in bad_calls_cases:
            with pytest.raises(ValueError):
                simulate_port_cold_ironing(
                    {
                        "horizon_steps": 10,
                        "substation_limit_kw": 5000.0,
                        "berths": berths,
                        "vessel_calls": bad_calls,
                    }
                )

    def test_sub_calculator_validation_errors(self) -> None:
        with pytest.raises(ValueError):
            calculate_ops_conversion_chain("bad")  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            calculate_ops_conversion_chain({"ops_type": "invalid"})
        with pytest.raises(ValueError):
            calculate_ops_conversion_chain(
                {"ops_type": "none", "delivered_ops_kw": 100.0}
            )
        with pytest.raises(ValueError):
            calculate_ops_conversion_chain(
                {"ops_type": "none", "delivered_ops_kw": 0.0, "standby_loss_kw": 5.0}
            )
        with pytest.raises(ValueError):
            evaluate_fueleu_maritime_call("bad")  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            evaluate_fueleu_maritime_call(
                {
                    "vessel_type": "bad",
                    "gross_tonnage": 10000.0,
                    "berth_duration_hours": 3.0,
                }
            )
        with pytest.raises(ValueError):
            evaluate_fueleu_maritime_call(
                {
                    "vessel_type": "container",
                    "gross_tonnage": 10000.0,
                    "berth_duration_hours": 3.0,
                    "compliant_hours": 2.0,
                    "non_compliant_hours": 2.0,
                }
            )
        with pytest.raises(ValueError):
            calculate_auxiliary_diesel_emissions("bad")  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            calculate_auxiliary_diesel_emissions({"aux_diesel_kwh": -1.0})
