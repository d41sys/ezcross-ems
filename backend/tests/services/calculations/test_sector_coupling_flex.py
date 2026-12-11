"""Comprehensive tests for multi-energy sector-coupling physics and flexibility engine.

Covers:
1. AST purity (Python stdlib-only imports, zero I/O or framework dependencies).
2. EN 14511 / EN 14825 heat pump Carnot & Lorentz COP bounds, part-load degradation,
   zero/negative lift handling, and bin-weighted SCOP with bivalent backup.
3. Sensible thermal storage exact energy conservation (24h & 96-step 15-min MTU),
   standby losses, boundary clamping, and thermal flexibility headroom.
4. CHP cogeneration efficiency limits, turndown enforcement, power-to-heat ratio,
   and P2X electrolyser LHV/H2 mass conservation & standby dynamics.
5. ISO 15118-20 & OCPP 2.0.1 EV smart charging / V2G laxity, infeasibility,
   ramp-rate clipping, profile violations, and ADR 0001 sign conventions.
6. Unified 96-step cross-carrier integration (PV + BESS + HP + TES + CHP + P2X + EV)
   with exact conservation receipts and zero NaN/Inf leakage.
"""

from __future__ import annotations

import ast
import math
import sys
from pathlib import Path
from typing import Any

import pytest

from app.services.calculations.sector_coupling_flex import (
    compute_heat_pump_cop,
    compute_seasonal_cop,
    evaluate_ev_charging_sessions,
    evaluate_sector_coupling_flexibility,
    simulate_chp_unit,
    simulate_p2x_electrolyser,
    simulate_thermal_storage,
)

MODULE_PATH = (
    Path(__file__).resolve().parents[3]
    / "app"
    / "services"
    / "calculations"
    / "sector_coupling_flex.py"
)


def _assert_no_nan_or_inf(obj: Any, path: str = "root") -> None:
    """Recursively assert that no float anywhere in ``obj`` is NaN or Inf."""
    if isinstance(obj, float):
        assert math.isfinite(obj), f"Non-finite float at {path}: {obj!r}"
    elif isinstance(obj, dict):
        for k, v in obj.items():
            _assert_no_nan_or_inf(v, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            _assert_no_nan_or_inf(v, f"{path}[{i}]")


# ---------------------------------------------------------------------------
# 0. AST Purity Guard (stdlib-only imports, zero I/O)
# ---------------------------------------------------------------------------
class TestModulePurity:
    """Verify strict AGENTS.md stdlib-only purity on sector_coupling_flex.py."""

    def test_stdlib_only_imports(self) -> None:
        source = MODULE_PATH.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(MODULE_PATH))
        stdlib = set(sys.stdlib_module_names) | {"__future__"}
        forbidden_io = {
            "os",
            "sys",
            "pathlib",
            "io",
            "logging",
            "urllib",
            "http",
            "socket",
        }

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    assert top in stdlib, f"Non-stdlib import: {alias.name}"
                    assert top not in forbidden_io, f"Impure I/O import: {alias.name}"
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                top = module.split(".")[0]
                assert top in stdlib, f"Non-stdlib from-import: {module}"
                assert top not in forbidden_io, f"Impure I/O from-import: {module}"

        # No builtin open() or print() calls
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                assert node.func.id not in {"open", "print", "eval", "exec"}


# ---------------------------------------------------------------------------
# 1. EN 14511 / EN 14825 Heat Pump Thermodynamics
# ---------------------------------------------------------------------------
class TestHeatPumpThermodynamics:
    """Test Carnot/Lorentz COP bounds, part-load degradation, and EN 14825 SCOP."""

    def test_carnot_cop_nominal_a7_w35(self) -> None:
        res = compute_heat_pump_cop(
            {
                "source_temp_c": 7.0,
                "sink_temp_c": 35.0,
                "quality_grade": 0.45,
                "part_load_ratio": 1.0,
            }
        )
        expected_carnot = (35.0 + 273.15) / 28.0
        assert res["cop_carnot"] == pytest.approx(expected_carnot, rel=1e-9)
        assert res["cop_lorentz"] == pytest.approx(expected_carnot, rel=1e-9)
        assert res["cop"] == pytest.approx(0.45 * expected_carnot, rel=1e-9)
        assert res["cop"] <= res["cop_carnot"]
        assert res["uses_lorentz"] is False
        assert res["zero_or_negative_lift"] is False
        _assert_no_nan_or_inf(res)

    def test_lorentz_cop_with_temperature_glide(self) -> None:
        res = compute_heat_pump_cop(
            {
                "source_temp_c": 10.0,
                "source_out_temp_c": 5.0,
                "sink_temp_c": 45.0,
                "sink_in_temp_c": 35.0,
                "quality_grade": 0.5,
            }
        )
        t_lm_src = (283.15 - 278.15) / math.log(283.15 / 278.15)
        t_lm_snk = (318.15 - 308.15) / math.log(318.15 / 308.15)
        expected_lorentz = t_lm_snk / (t_lm_snk - t_lm_src)
        assert res["uses_lorentz"] is True
        assert res["cop_lorentz"] == pytest.approx(expected_lorentz, rel=1e-9)
        assert res["cop_lorentz"] > res["cop_carnot"]  # Glide reduces mean lift
        assert res["cop"] == pytest.approx(0.5 * expected_lorentz, rel=1e-9)
        assert res["cop"] <= res["cop_lorentz"]

    def test_lorentz_equal_inlet_outlet_matches_carnot(self) -> None:
        res = compute_heat_pump_cop(
            {
                "source_temp_c": 7.0,
                "source_out_temp_c": 7.0,
                "sink_temp_c": 35.0,
                "sink_in_temp_c": 35.0,
            }
        )
        assert res["cop_lorentz"] == pytest.approx(res["cop_carnot"], rel=1e-9)

    def test_part_load_degradation_en14825_monotonic(self) -> None:
        full = compute_heat_pump_cop(
            {
                "source_temp_c": 2.0,
                "sink_temp_c": 45.0,
                "part_load_ratio": 1.0,
                "degradation_coeff": 0.25,
            }
        )
        half = compute_heat_pump_cop(
            {
                "source_temp_c": 2.0,
                "sink_temp_c": 45.0,
                "part_load_ratio": 0.5,
                "degradation_coeff": 0.25,
            }
        )
        ideal = compute_heat_pump_cop(
            {
                "source_temp_c": 2.0,
                "sink_temp_c": 45.0,
                "part_load_ratio": 0.5,
                "degradation_coeff": 0.0,
            }
        )
        # f_pl = CR / (C_d * (1 - CR) + CR) = 0.5 / (0.25 * 0.5 + 0.5) = 0.8
        assert half["part_load_factor"] == pytest.approx(0.8, rel=1e-9)
        assert half["cop"] == pytest.approx(full["cop"] * 0.8, rel=1e-9)
        assert ideal["part_load_factor"] == pytest.approx(1.0, rel=1e-9)
        assert ideal["cop"] == pytest.approx(full["cop"], rel=1e-9)

    @pytest.mark.parametrize(
        ("source_c", "sink_c"),
        [(20.0, 20.0), (25.0, 20.0), (40.0, 30.0)],
    )
    def test_zero_and_negative_lift_safe_without_inf(
        self, source_c: float, sink_c: float
    ) -> None:
        res = compute_heat_pump_cop(
            {
                "source_temp_c": source_c,
                "sink_temp_c": sink_c,
                "cop_min": 1.0,
                "cop_max": 7.5,
                "part_load_ratio": 1.0,
            }
        )
        assert res["zero_or_negative_lift"] is True
        assert res["cop_carnot"] is None
        assert res["cop"] == pytest.approx(7.5, rel=1e-9)
        _assert_no_nan_or_inf(res)

    def test_never_exceeds_thermodynamic_ceiling_even_if_cop_min_higher(self) -> None:
        # Extreme lift: source=-150 C (123.15 K), sink=50 C (323.15 K) -> Carnot = 1.61575
        res = compute_heat_pump_cop(
            {
                "source_temp_c": -150.0,
                "sink_temp_c": 50.0,
                "quality_grade": 1.0,
                "cop_min": 2.5,
                "cop_max": 8.0,
            }
        )
        assert res["cop_carnot"] == pytest.approx(323.15 / 200.0, rel=1e-9)
        assert res["cop"] <= res["cop_carnot"] + 1e-12
        assert res["cop"] == pytest.approx(res["cop_carnot"], rel=1e-9)

    def test_cop_full_load_clamped_to_cop_min_at_extreme_lift(self) -> None:
        # Extreme lift: source=-20 C (253.15 K), sink=75 C (348.15 K)
        # Carnot = 348.15 / 95.0 = 3.6647, quality_grade=0.25 -> raw=0.9162 < cop_min=1.0
        base_params = {
            "source_temp_c": -20.0,
            "sink_temp_c": 75.0,
            "quality_grade": 0.25,
            "cop_min": 1.0,
            "cop_max": 8.0,
            "degradation_coeff": 0.25,
        }
        full = compute_heat_pump_cop({**base_params, "part_load_ratio": 1.0})
        half = compute_heat_pump_cop({**base_params, "part_load_ratio": 0.5})

        assert full["cop_full_load"] == pytest.approx(1.0, rel=1e-9)
        assert full["cop"] == pytest.approx(full["cop_full_load"], rel=1e-9)
        assert full["cop"] <= full["cop_full_load"] + 1e-12
        assert half["cop_full_load"] == pytest.approx(1.0, rel=1e-9)
        assert half["cop"] <= half["cop_full_load"] + 1e-12
        assert full["cop_full_load"] <= full["cop_carnot"] + 1e-12

        # When thermodynamic ceiling itself is below cop_min, ceiling still dominates
        extreme = compute_heat_pump_cop(
            {
                "source_temp_c": -150.0,
                "sink_temp_c": 50.0,
                "quality_grade": 0.25,
                "cop_min": 2.5,
                "cop_max": 8.0,
                "part_load_ratio": 1.0,
            }
        )
        assert extreme["cop_full_load"] == pytest.approx(
            extreme["cop_carnot"], rel=1e-9
        )
        assert extreme["cop"] <= extreme["cop_full_load"] + 1e-12

    def test_seasonal_cop_parallel_bivalent_and_operation_limit(self) -> None:
        res = compute_seasonal_cop(
            {
                "rated_thermal_kw": 10.0,
                "sink_temp_c": 40.0,
                "source_out_temp_delta_c": 3.0,
                "sink_in_temp_delta_c": 5.0,
                "bivalent_temp_c": -5.0,
                "operation_limit_temp_c": -15.0,
                "bivalent_mode": "parallel",
                "bins": [
                    {"ambient_temp_c": 12.0, "hours": 500.0, "heating_load_kw": 4.0},
                    {"ambient_temp_c": 5.0, "hours": 800.0, "heating_load_kw": 7.0},
                    {
                        "ambient_temp_c": -2.0,
                        "hours": 400.0,
                        "heating_load_kw": 12.0,
                    },  # Exceeds rated 10 kW
                    {
                        "ambient_temp_c": -10.0,
                        "hours": 150.0,
                        "heating_load_kw": 11.0,
                    },  # Between T_ol & T_biv (50% cap)
                    {
                        "ambient_temp_c": -18.0,
                        "hours": 50.0,
                        "heating_load_kw": 13.0,
                    },  # Below T_ol -> 100% backup
                    {
                        "ambient_temp_c": 16.0,
                        "hours": 100.0,
                        "heating_load_kw": 0.0,
                    },  # Zero load bin
                ],
            }
        )
        _assert_no_nan_or_inf(res)
        assert res["total_hours"] == pytest.approx(2000.0)
        assert res["total_thermal_kwh"] == pytest.approx(
            res["total_hp_thermal_kwh"] + res["total_backup_thermal_kwh"], rel=1e-9
        )
        assert res["total_electric_kwh"] == pytest.approx(
            res["total_hp_electric_kwh"] + res["total_backup_electric_kwh"], rel=1e-9
        )
        # Backup electric heater has COP = 1.0
        assert res["total_backup_electric_kwh"] == pytest.approx(
            res["total_backup_thermal_kwh"], rel=1e-9
        )
        assert 1.0 < res["scop"] < res["scop_on"]
        assert 0.0 < res["backup_share"] < 1.0

        # Check specific bin behaviors
        b_exceed = res["bin_results"][2]
        assert b_exceed["hp_thermal_kw"] == pytest.approx(10.0)
        assert b_exceed["backup_thermal_kw"] == pytest.approx(2.0)

        b_par = res["bin_results"][3]
        assert b_par["hp_capacity_kw"] == pytest.approx(5.0)
        assert b_par["backup_thermal_kw"] == pytest.approx(6.0)

        b_ol = res["bin_results"][4]
        assert b_ol["hp_thermal_kw"] == 0.0
        assert b_ol["backup_thermal_kw"] == pytest.approx(13.0)
        assert b_ol["effective_cop"] == pytest.approx(1.0)

    def test_seasonal_cop_alternative_bivalent_and_declared_override(self) -> None:
        res = compute_seasonal_cop(
            {
                "rated_thermal_kw": 10.0,
                "bivalent_temp_c": -5.0,
                "operation_limit_temp_c": -15.0,
                "bivalent_mode": "alternative",
                "bins": [
                    {
                        "ambient_temp_c": 2.0,
                        "hours": 100.0,
                        "heating_load_kw": 8.0,
                        "declared_capacity_kw": 6.0,
                    },
                    {"ambient_temp_c": -6.0, "hours": 50.0, "heating_load_kw": 8.0},
                ],
            }
        )
        assert res["bin_results"][0]["hp_thermal_kw"] == pytest.approx(6.0)
        assert res["bin_results"][0]["backup_thermal_kw"] == pytest.approx(2.0)
        # Alternative mode turns HP off below bivalent temp
        assert res["bin_results"][1]["hp_thermal_kw"] == 0.0
        assert res["bin_results"][1]["backup_thermal_kw"] == pytest.approx(8.0)

    def test_seasonal_cop_zero_span_bivalent_and_all_zero_load(self) -> None:
        res = compute_seasonal_cop(
            {
                "rated_thermal_kw": 8.0,
                "bivalent_temp_c": -10.0,
                "operation_limit_temp_c": -10.0,
                "bins": [
                    {"ambient_temp_c": 10.0, "hours": 10.0, "heating_load_kw": 0.0}
                ],
            }
        )
        assert res["scop"] == 0.0
        assert res["scop_on"] == 0.0
        assert res["backup_share"] == 0.0


# ---------------------------------------------------------------------------
# 2. Sensible Thermal Storage Tank
# ---------------------------------------------------------------------------
class TestSensibleThermalStorage:
    """Test thermal capacity, standby losses, clamping, and exact energy closure."""

    def test_24h_hourly_exact_energy_conservation_and_cooling(self) -> None:
        charge_req = [8.0] * 6 + [0.0] * 12 + [4.0] * 6
        discharge_req = [0.0] * 8 + [6.0] * 8 + [0.0] * 8
        res = simulate_thermal_storage(
            {
                "volume_liters": 1000.0,
                "temp_min_c": 35.0,
                "temp_max_c": 75.0,
                "initial_temp_c": 55.0,
                "ambient_temp_c": 20.0,
                "ua_w_per_k": 5.0,
                "max_charge_kw": 10.0,
                "max_discharge_kw": 10.0,
                "charge_efficiency": 0.96,
                "discharge_efficiency": 0.95,
                "dt_hours": 1.0,
                "charge_request_kw": charge_req,
                "discharge_request_kw": discharge_req,
            }
        )
        expected_cap = 1000.0 * 4.186 * (75.0 - 35.0) / 3600.0
        assert res["capacity_kwh"] == pytest.approx(expected_cap, rel=1e-9)
        assert abs(res["balance_residual_kwh"]) < 1e-9
        assert res["max_step_residual_kwh"] < 1e-9
        assert res["energy_conserved"] is True
        assert res["total_loss_kwh"] > 0.0
        assert all(35.0 - 1e-9 <= temp <= 75.0 + 1e-9 for temp in res["temp_c"])
        assert all(0.0 <= h for h in res["charge_flex_headroom_kw"])
        assert all(0.0 <= h for h in res["discharge_flex_headroom_kw"])
        _assert_no_nan_or_inf(res)

    def test_96_step_15min_mtu_saturation_depletion_and_simultaneous(self) -> None:
        # 96 steps @ 15-min MTU: hit T_max saturation, simultaneous charge/discharge, and T_min depletion
        charge_req = [15.0] * 32 + [6.0] * 32 + [0.0] * 32
        discharge_req = [0.0] * 32 + [5.0] * 32 + [20.0] * 32
        res = simulate_thermal_storage(
            {
                "mass_kg": 500.0,
                "temp_min_c": 40.0,
                "temp_max_c": 65.0,
                "initial_temp_c": 50.0,
                "ambient_temp_c": [18.0] * 96,
                "ua_w_per_k": 3.0,
                "max_charge_kw": 12.0,
                "max_discharge_kw": 12.0,
                "dt_hours": 0.25,
                "charge_request_kw": charge_req,
                "discharge_request_kw": discharge_req,
            }
        )
        assert len(res["temp_c"]) == 96
        assert max(res["temp_c"]) == pytest.approx(65.0, abs=1e-6)
        assert min(res["temp_c"]) == pytest.approx(40.0, abs=1e-6)
        assert abs(res["balance_residual_kwh"]) < 1e-9
        assert res["energy_conserved"] is True

    def test_standby_cooling_monotonic_when_idle(self) -> None:
        res = simulate_thermal_storage(
            {
                "volume_liters": 300.0,
                "temp_min_c": 20.0,
                "temp_max_c": 80.0,
                "initial_temp_c": 70.0,
                "ambient_temp_c": 20.0,
                "ua_w_per_k": 10.0,
                "max_charge_kw": 5.0,
                "max_discharge_kw": 5.0,
                "dt_hours": 1.0,
                "charge_request_kw": [0.0] * 12,
                "discharge_request_kw": [0.0] * 12,
            }
        )
        # First step loss = 10 W/K * (70 - 20) K / 1000 = 0.5 kW
        assert res["standby_loss_kw"][0] == pytest.approx(0.5, rel=1e-9)
        for i in range(1, 12):
            assert res["temp_c"][i] < res["temp_c"][i - 1]
        assert abs(res["balance_residual_kwh"]) < 1e-9

    def test_simultaneous_charge_discharge_overflow_and_underflow_closure(self) -> None:
        # Force simultaneous overflow in step 0 and simultaneous underflow in step 1
        res = simulate_thermal_storage(
            {
                "volume_liters": 200.0,
                "temp_min_c": 40.0,
                "temp_max_c": 50.0,
                "initial_temp_c": 49.0,
                "ua_w_per_k": 1.0,
                "max_charge_kw": 20.0,
                "max_discharge_kw": 20.0,
                "dt_hours": 1.0,
                "charge_request_kw": [15.0, 1.0],
                "discharge_request_kw": [2.0, 20.0],
            }
        )
        assert res["temp_c"][0] == pytest.approx(50.0, abs=1e-6)
        assert res["temp_c"][1] == pytest.approx(40.0, abs=1e-6)
        assert abs(res["balance_residual_kwh"]) < 1e-9


# ---------------------------------------------------------------------------
# 3. CHP Cogeneration & P2X Electrolyser + H2 Buffer
# ---------------------------------------------------------------------------
class TestChpAndP2x:
    """Test CHP cogeneration constraints and P2X hydrogen mass conservation."""

    def test_chp_turndown_power_to_heat_and_adr0001_flex(self) -> None:
        res = simulate_chp_unit(
            {
                "rated_electric_kw": 100.0,
                "eta_el": 0.36,
                "eta_th": 0.48,
                "min_load_ratio": 0.4,
                "dt_hours": 0.25,
                "dispatch_electric_kw": [0.0, 20.0, 70.0, 120.0],
                "allow_shutdown": True,
            }
        )
        assert res["power_to_heat_ratio"] == pytest.approx(0.36 / 0.48, rel=1e-9)
        assert res["electric_kw"] == [0.0, 40.0, 70.0, 100.0]
        assert res["is_on"] == [False, True, True, True]
        assert res["turndown_clamped"] == [False, True, False, False]

        # Power-to-heat ratio holds on every active step
        for p_el, p_th in zip(res["electric_kw"], res["thermal_kw"], strict=True):
            if p_el > 0.0:
                assert p_el / p_th == pytest.approx(
                    res["power_to_heat_ratio"], rel=1e-9
                )

        # ADR 0001 flex: generator -> up = rated - p_el, down = p_el - p_min
        assert res["flex_up_kw"] == [0.0, 60.0, 30.0, 0.0]
        assert res["flex_down_kw"] == [0.0, 0.0, 30.0, 60.0]
        assert abs(res["fuel_balance_residual_kwh"]) < 1e-9
        assert res["energy_conserved"] is True
        _assert_no_nan_or_inf(res)

    def test_chp_no_shutdown_clamps_zero_to_min_load(self) -> None:
        res = simulate_chp_unit(
            {
                "rated_electric_kw": 50.0,
                "eta_el": 0.35,
                "eta_th": 0.50,
                "min_load_ratio": 0.5,
                "dispatch_electric_kw": [0.0, 30.0],
                "allow_shutdown": False,
            }
        )
        assert res["electric_kw"] == [25.0, 30.0]
        assert res["turndown_clamped"] == [True, False]

    def test_chp_rejects_efficiency_sum_over_unity(self) -> None:
        with pytest.raises(ValueError, match="eta_el \\+ eta_th"):
            simulate_chp_unit(
                {
                    "rated_electric_kw": 100.0,
                    "eta_el": 0.55,
                    "eta_th": 0.50,
                    "dispatch_electric_kw": [50.0],
                }
            )

    def test_p2x_electrolyser_lhv_mass_conservation_and_flex(self) -> None:
        res = simulate_p2x_electrolyser(
            {
                "rated_electric_kw": 200.0,
                "eta_el_to_h2": 0.65,
                "min_load_ratio": 0.2,
                "standby_kw": 5.0,
                "h2_storage_capacity_kg": 15.0,
                "initial_h2_kg": 5.0,
                "min_h2_kg": 1.0,
                "dt_hours": 1.0,
                "electric_input_request_kw": [0.0, 20.0, 150.0, 200.0, 200.0, 0.0],
                "h2_demand_kg": [0.5, 1.0, 1.5, 0.0, 0.0, 20.0],
            }
        )
        assert res["lhv_h2_kwh_per_kg"] == pytest.approx(33.33)
        # Step 0: standby (5 kW, 0 kg produced)
        assert res["is_active"][0] is False
        assert res["electric_input_kw"][0] == pytest.approx(5.0)
        assert res["h2_produced_kg"][0] == 0.0
        # Step 1: clamped up to min stack 40 kW
        assert res["stack_electric_kw"][1] == pytest.approx(40.0)
        assert res["h2_produced_kg"][1] == pytest.approx(40.0 * 0.65 / 33.33, rel=1e-9)
        # Step 2: 150 kW active -> ADR 0001 load flex_up > 0 (reduce load), flex_down > 0 (increase load)
        assert res["flex_up_kw"][2] > 0.0
        assert res["flex_down_kw"][2] > 0.0
        # Step 5: huge demand triggers shortfall while respecting min_h2_kg = 1.0
        assert res["h2_shortfall_kg"][5] > 0.0
        assert res["h2_inventory_kg"][5] == pytest.approx(1.0, abs=1e-9)
        # Exact H2 mass conservation
        assert abs(res["mass_balance_residual_kg"]) < 1e-9
        assert res["mass_conserved"] is True
        _assert_no_nan_or_inf(res)

    def test_p2x_full_tank_forces_standby_and_zero_downward_flex(self) -> None:
        res = simulate_p2x_electrolyser(
            {
                "rated_electric_kw": 100.0,
                "eta_el_to_h2": 0.70,
                "min_load_ratio": 0.25,
                "standby_kw": 2.0,
                "h2_storage_capacity_kg": 10.0,
                "initial_h2_kg": 10.0,
                "dt_hours": 1.0,
                "electric_input_request_kw": [80.0],
                "h2_demand_kg": [0.0],
            }
        )
        assert res["is_active"] == [False]
        assert res["electric_input_kw"] == [2.0]
        assert res["flex_down_kw"] == [0.0]
        assert res["mass_conserved"] is True


# ---------------------------------------------------------------------------
# 4. ISO 15118-20 & OCPP 2.0.1 EV Smart Charging & V2G Flexibility
# ---------------------------------------------------------------------------
class TestEvSmartChargingAndV2g:
    """Test laxity, infeasibility, ramp clipping, OCPP violations, and V1G/V2G ADR 0001."""

    def test_temporal_laxity_and_infeasible_deadline_detection(self) -> None:
        res = evaluate_ev_charging_sessions(
            {
                "horizon_steps": 16,
                "dt_hours": 0.25,  # 4h total horizon
                "sessions": [
                    {
                        "session_id": "feasible_v1g",
                        "arrival_step": 0,
                        "departure_step": 16,  # 4.0 h dwell
                        "battery_capacity_kwh": 60.0,
                        "initial_soc": 0.4,
                        "target_soc": 0.7,  # 18 kWh req
                        "max_charge_kw": 11.0,
                        "max_discharge_kw": 0.0,
                        "charge_efficiency": 0.9,  # 18 / (11 * 0.9) = 1.818h -> laxity = 2.182h
                    },
                    {
                        "session_id": "infeasible_rush",
                        "arrival_step": 4,
                        "departure_step": 8,  # 1.0 h dwell
                        "battery_capacity_kwh": 80.0,
                        "initial_soc": 0.2,
                        "target_soc": 0.8,  # 48 kWh req, max deliverable = 11 * 0.9 = 9.9 kWh
                        "max_charge_kw": 11.0,
                        "max_discharge_kw": 0.0,
                        "charge_efficiency": 0.9,
                    },
                ],
            }
        )
        s_ok, s_bad = res["sessions"]
        assert s_ok["infeasible"] is False
        assert s_ok["laxity_hours"] == pytest.approx(
            4.0 - 18.0 / (11.0 * 0.9), rel=1e-9
        )
        assert s_ok["shortfall_kwh"] == 0.0

        assert s_bad["infeasible"] is True
        assert s_bad["laxity_hours"] < 0.0
        assert s_bad["shortfall_kwh"] == pytest.approx(48.0 - 9.9, rel=1e-9)
        assert res["infeasible_session_ids"] == ["infeasible_rush"]
        _assert_no_nan_or_inf(res)

    def test_v1g_vs_v2g_adr0001_flexibility_bounds(self) -> None:
        # Both sessions arrive at 50% SoC, target 50% SoC (plenty of laxity), idle baseline 0 kW
        res = evaluate_ev_charging_sessions(
            {
                "horizon_steps": 8,
                "dt_hours": 0.5,
                "sessions": [
                    {
                        "session_id": "v1g_only",
                        "arrival_step": 0,
                        "departure_step": 8,
                        "battery_capacity_kwh": 60.0,
                        "initial_soc": 0.5,
                        "target_soc": 0.5,
                        "min_soc": 0.2,
                        "max_charge_kw": 11.0,
                        "max_discharge_kw": 0.0,
                        "proposed_profile_kw": [6.0] * 8,
                    },
                    {
                        "session_id": "v2g_bidir",
                        "arrival_step": 0,
                        "departure_step": 8,
                        "battery_capacity_kwh": 60.0,
                        "initial_soc": 0.5,
                        "target_soc": 0.5,
                        "min_soc": 0.2,
                        "max_charge_kw": 11.0,
                        "max_discharge_kw": 10.0,
                        "proposed_profile_kw": [6.0] * 8,
                    },
                ],
            }
        )
        s_v1g, s_v2g = res["sessions"]
        # V1G charging at 6 kW -> can throttle to 0 kW (flex_up = 6 kW) or accelerate to 11 kW (flex_down = 5 kW)
        assert s_v1g["flex_up_kw"][0] == pytest.approx(6.0, rel=1e-6)
        assert s_v1g["flex_down_kw"][0] == pytest.approx(5.0, rel=1e-6)
        # V2G charging at 6 kW -> can drop to -10 kW V2G discharge -> flex_up = 16 kW!
        assert s_v2g["flex_up_kw"][0] == pytest.approx(16.0, rel=1e-6)
        assert s_v2g["flex_down_kw"][0] == pytest.approx(5.0, rel=1e-6)
        assert res["flex_up_kw"][0] == pytest.approx(22.0, rel=1e-6)
        assert res["flex_down_kw"][0] == pytest.approx(10.0, rel=1e-6)

    def test_ocpp_schedule_limit_ramp_clipping_and_profile_violations(self) -> None:
        res = evaluate_ev_charging_sessions(
            {
                "horizon_steps": 6,
                "dt_hours": 0.25,
                "schedule_limit_kw": [10.0, 10.0, 10.0, 8.0, 8.0, 8.0],
                "v2g_export_limit_kw": 5.0,
                "sessions": [
                    {
                        "session_id": "ev_violator",
                        "arrival_step": 1,
                        "departure_step": 5,
                        "battery_capacity_kwh": 50.0,
                        "initial_soc": 0.5,
                        "target_soc": 0.6,
                        "min_soc": 0.2,
                        "max_charge_kw": 11.0,
                        "max_discharge_kw": 7.0,
                        "ramp_rate_kw_per_step": 4.0,
                        # Full-horizon profile deliberately triggering all violation classes:
                        # step 0: outside window; step 1: 12 > max_ch & > schedule & > ramp;
                        # step 2: -8 < -max_dis & < -v2g_limit & ramp jump
                        "proposed_profile_kw": [2.0, 12.0, -8.0, 9.0, 4.0, 0.0],
                    },
                    {
                        "session_id": "ev_peer",
                        "arrival_step": 1,
                        "departure_step": 5,
                        "battery_capacity_kwh": 50.0,
                        "initial_soc": 0.5,
                        "target_soc": 0.6,
                        "max_charge_kw": 11.0,
                        "max_discharge_kw": 0.0,
                        # Dwell-length proposed profile
                        "proposed_profile_kw": [6.0, 6.0, 6.0, 6.0],
                    },
                ],
            }
        )
        assert res["has_violations"] is True
        reasons = {v["reason"] for v in res["violations"]}
        assert all(
            v["code"] == "WARNING_EVPowerProfileViolation" for v in res["violations"]
        )
        assert {
            "outside_session_window",
            "exceeds_max_charge_kw",
            "exceeds_max_discharge_kw",
            "exceeds_ocpp_schedule_limit",
            "exceeds_v2g_export_limit",
            "exceeds_ramp_rate",
            "aggregate_exceeds_ocpp_schedule_limit",
        }.issubset(reasons)

        # Executed aggregate charging strictly obeys OCPP schedule_limit_kw
        limits = [10.0, 10.0, 10.0, 8.0, 8.0, 8.0]
        for t in range(6):
            assert res["aggregate_charge_kw"][t] <= limits[t] + 1e-9
            assert res["aggregate_v2g_discharge_kw"][t] <= 5.0 + 1e-9

        # Executed ramp rate respected for ev_violator within active steps
        exec_v = res["sessions"][0]["executed_profile_kw"]
        assert exec_v[0] == 0.0
        assert abs(exec_v[1] - 0.0) <= 4.0 + 1e-9
        assert abs(exec_v[2] - exec_v[1]) <= 4.0 + 1e-9

    def test_empty_sessions_returns_zeros(self) -> None:
        res = evaluate_ev_charging_sessions(
            {"horizon_steps": 4, "dt_hours": 0.25, "sessions": []}
        )
        assert res["aggregate_charge_kw"] == [0.0] * 4
        assert res["flex_up_kw"] == [0.0] * 4
        assert res["flex_down_kw"] == [0.0] * 4
        assert res["has_violations"] is False

    def test_v2g_aggregate_export_scaling_and_ramp_soc_precedence(self) -> None:
        # Two V2G sessions discharging simultaneously exceeding station v2g_export_limit_kw
        res = evaluate_ev_charging_sessions(
            {
                "horizon_steps": 4,
                "dt_hours": 0.5,
                "v2g_export_limit_kw": 6.0,
                "sessions": [
                    {
                        "session_id": "v2g_a",
                        "arrival_step": 0,
                        "departure_step": 4,
                        "battery_capacity_kwh": 20.0,
                        "initial_soc": 0.22,
                        "target_soc": 0.2,
                        "min_soc": 0.2,
                        "max_charge_kw": 10.0,
                        "max_discharge_kw": 10.0,
                        "ramp_rate_kw_per_step": 5.0,
                        "proposed_profile_kw": [-5.0, -5.0, -5.0, -5.0],
                    },
                    {
                        "session_id": "v2g_b",
                        "arrival_step": 0,
                        "departure_step": 4,
                        "battery_capacity_kwh": 60.0,
                        "initial_soc": 0.8,
                        "target_soc": 0.5,
                        "min_soc": 0.2,
                        "max_charge_kw": 10.0,
                        "max_discharge_kw": 10.0,
                        "proposed_profile_kw": [-5.0, -5.0, -5.0, -5.0],
                    },
                ],
            }
        )
        assert all(v <= 6.0 + 1e-9 for v in res["aggregate_v2g_discharge_kw"])
        # v2g_a cannot drop below min_soc = 0.2
        assert all(soc >= 0.2 - 1e-9 for soc in res["sessions"][0]["soc_trace"])


# ---------------------------------------------------------------------------
# 5. Unified 96-Step Multi-Energy Cross-Carrier Coordinator
# ---------------------------------------------------------------------------
class TestSectorCouplingCoordinator:
    """Full 96-step (24h @ 15-min MTU) cross-carrier integration & conservation tests."""

    def test_96_step_full_sector_coupling_conservation_and_adr0001(self) -> None:
        steps = 96
        dt = 0.25
        pv = [
            max(0.0, 40.0 * math.sin(math.pi * (t - 24) / 48.0))
            if 24 <= t <= 72
            else 0.0
            for t in range(steps)
        ]
        base_el = [
            15.0 + 5.0 * math.sin(2.0 * math.pi * t / steps) for t in range(steps)
        ]
        th_demand = [
            22.0 + 8.0 * math.cos(2.0 * math.pi * t / steps) for t in range(steps)
        ]
        ambient = [
            2.0 + 5.0 * math.sin(2.0 * math.pi * (t - 28) / steps) for t in range(steps)
        ]
        # Make a brief cold snap below bivalent temp (-5 C) and below operation limit (-12 C)
        ambient[4] = -8.0
        ambient[5] = -14.0

        bess_dispatch = [
            -10.0 if 36 <= t < 56 else (8.0 if 72 <= t < 88 else 0.0)
            for t in range(steps)
        ]
        chp_dispatch = [20.0 if t < 24 or t >= 76 else 0.0 for t in range(steps)]
        p2x_req = [25.0 if 32 <= t < 64 else 0.0 for t in range(steps)]
        h2_demand = [0.05] * steps

        res = evaluate_sector_coupling_flexibility(
            {
                "horizon_steps": steps,
                "dt_hours": dt,
                "base_electric_load_kw": base_el,
                "thermal_demand_kw": th_demand,
                "pv_generation_kw": pv,
                "bess": {
                    "capacity_kwh": 100.0,
                    "initial_soc": 0.5,
                    "min_soc": 0.1,
                    "max_soc": 0.9,
                    "max_charge_kw": 25.0,
                    "max_discharge_kw": 25.0,
                    "dispatch_kw": bess_dispatch,
                },
                "heat_pump": {
                    "rated_thermal_kw": 25.0,
                    "source_temp_c": ambient,
                    "sink_temp_c": 45.0,
                    "source_out_temp_delta_c": 3.0,
                    "sink_in_temp_delta_c": 5.0,
                    "bivalent_temp_c": -5.0,
                    "operation_limit_temp_c": -12.0,
                },
                "thermal_storage": {
                    "volume_liters": 2000.0,
                    "temp_min_c": 40.0,
                    "temp_max_c": 70.0,
                    "initial_temp_c": 55.0,
                    "ambient_temp_c": 18.0,
                    "ua_w_per_k": 4.0,
                    "max_charge_kw": 20.0,
                    "max_discharge_kw": 20.0,
                },
                "chp": {
                    "rated_electric_kw": 30.0,
                    "eta_el": 0.35,
                    "eta_th": 0.50,
                    "min_load_ratio": 0.4,
                    "dispatch_electric_kw": chp_dispatch,
                },
                "p2x": {
                    "rated_electric_kw": 40.0,
                    "eta_el_to_h2": 0.65,
                    "min_load_ratio": 0.2,
                    "standby_kw": 1.0,
                    "h2_storage_capacity_kg": 30.0,
                    "initial_h2_kg": 5.0,
                    "min_h2_kg": 0.5,
                    "electric_input_request_kw": p2x_req,
                    "h2_demand_kg": h2_demand,
                },
                "ev": {
                    "schedule_limit_kw": 22.0,
                    "v2g_export_limit_kw": 15.0,
                    "sessions": [
                        {
                            "session_id": "commuter_v1g",
                            "arrival_step": 32,
                            "departure_step": 68,
                            "battery_capacity_kwh": 60.0,
                            "initial_soc": 0.35,
                            "target_soc": 0.80,
                            "max_charge_kw": 11.0,
                            "max_discharge_kw": 0.0,
                        },
                        {
                            "session_id": "fleet_v2g",
                            "arrival_step": 0,
                            "departure_step": 96,
                            "battery_capacity_kwh": 75.0,
                            "initial_soc": 0.60,
                            "target_soc": 0.65,
                            "min_soc": 0.20,
                            "max_charge_kw": 11.0,
                            "max_discharge_kw": 10.0,
                        },
                    ],
                },
            }
        )

        _assert_no_nan_or_inf(res)
        cons = res["energy_conservation"]
        assert cons["all_conserved"] is True
        assert abs(cons["electric_residual_kwh"]) < 1e-9
        assert abs(cons["thermal_residual_kwh"]) < 1e-9
        assert abs(cons["tes_residual_kwh"]) < 1e-9
        assert abs(cons["bess_residual_kwh"]) < 1e-9
        assert abs(cons["chp_fuel_residual_kwh"]) < 1e-9
        assert abs(cons["h2_mass_residual_kg"]) < 1e-9

        # Non-negative ADR 0001 flexibility envelopes equal sum of asset contributions
        for t in range(steps):
            assert res["flex_up_kw"][t] >= 0.0
            assert res["flex_down_kw"][t] >= 0.0
            sum_up = sum(
                asset["flex_up_kw"][t] for asset in res["flex_by_asset"].values()
            )
            sum_down = sum(
                asset["flex_down_kw"][t] for asset in res["flex_by_asset"].values()
            )
            assert res["flex_up_kw"][t] == pytest.approx(sum_up, rel=1e-9, abs=1e-9)
            assert res["flex_down_kw"][t] == pytest.approx(sum_down, rel=1e-9, abs=1e-9)

        kpis = res["summary_kpis"]
        assert kpis["total_pv_kwh"] > 0.0
        assert kpis["total_h2_produced_kg"] > 0.0
        assert 0.0 <= kpis["self_consumption_ratio"] <= 1.0
        assert kpis["peak_flex_up_kw"] > 0.0
        assert kpis["peak_flex_down_kw"] > 0.0

    def test_coordinator_minimal_and_unbacked_hp_without_tes(self) -> None:
        res = evaluate_sector_coupling_flexibility(
            {
                "horizon_steps": 4,
                "dt_hours": 1.0,
                "base_electric_load_kw": 5.0,
                "thermal_demand_kw": 10.0,
                "heat_pump": {
                    "rated_thermal_kw": 15.0,
                    "source_temp_c": 5.0,
                    "sink_temp_c": 40.0,
                    "thermal_dispatch_kw": [8.0, 8.0, 8.0, 8.0],
                },
            }
        )
        assert res["energy_conservation"]["all_conserved"] is True
        # Without TES, HP can still modulate its own electrical load directly
        assert all(v > 0.0 for v in res["flex_by_asset"]["heat_pump"]["flex_up_kw"])
        assert all(v > 0.0 for v in res["flex_by_asset"]["heat_pump"]["flex_down_kw"])
        assert res["summary_kpis"]["total_thermal_deficit_kwh"] == pytest.approx(8.0)

    def test_coordinator_empty_optional_subsystems(self) -> None:
        res = evaluate_sector_coupling_flexibility(
            {"horizon_steps": 4, "dt_hours": 1.0}
        )
        assert res["energy_conservation"]["all_conserved"] is True
        assert res["summary_kpis"]["self_consumption_ratio"] == 0.0
        assert res["flex_up_kw"] == [0.0] * 4
        assert res["flex_down_kw"] == [0.0] * 4

    def test_hp_flex_exact_en14825_part_load_electrical_delta(self) -> None:
        cop_base = {
            "source_temp_c": 7.0,
            "sink_temp_c": 35.0,
            "quality_grade": 0.45,
            "degradation_coeff": 0.25,
            "cop_min": 1.0,
            "cop_max": 8.0,
        }
        rated_th = 20.0
        cop_fl = float(
            compute_heat_pump_cop({**cop_base, "part_load_ratio": 1.0})["cop"]
        )
        p_el_max = rated_th / cop_fl

        # 1. Unbacked HP at low part-load (CR=0.1 -> CR=1.0): exact delta prevents +33% overestimate
        res_unbacked = evaluate_sector_coupling_flexibility(
            {
                "horizon_steps": 1,
                "dt_hours": 1.0,
                "thermal_demand_kw": [2.0],
                "heat_pump": {
                    "rated_thermal_kw": rated_th,
                    "source_temp_c": 7.0,
                    "sink_temp_c": 35.0,
                    "quality_grade": 0.45,
                    "degradation_coeff": 0.25,
                    "cop_min": 1.0,
                    "cop_max": 8.0,
                    "thermal_dispatch_kw": [2.0],
                },
            }
        )
        hp_el_low = res_unbacked["subsystems"]["heat_pump"]["electric_kw"][0]
        hp_down_unbacked = res_unbacked["flex_by_asset"]["heat_pump"]["flex_down_kw"][0]
        expected_down_unbacked = p_el_max - hp_el_low
        assert hp_down_unbacked == pytest.approx(expected_down_unbacked, rel=1e-9)
        assert hp_el_low + hp_down_unbacked <= p_el_max + 1e-12
        # Confirm naive (cap - q) / cop_fl would overestimate by ~33.3%
        naive_down = (rated_th - 2.0) / cop_fl
        assert naive_down > hp_down_unbacked * 1.3

        # 2. TES-backed HP: partial upward turndown (CR=0.5 -> 0.3) and partial ramp-up (0.5 -> 0.8)
        cop_05 = float(
            compute_heat_pump_cop({**cop_base, "part_load_ratio": 0.5})["cop"]
        )
        cop_08 = float(
            compute_heat_pump_cop({**cop_base, "part_load_ratio": 0.8})["cop"]
        )
        cop_03 = float(
            compute_heat_pump_cop({**cop_base, "part_load_ratio": 0.3})["cop"]
        )
        p_el_05 = 10.0 / cop_05
        p_el_08 = 16.0 / cop_08
        p_el_03 = 6.0 / cop_03

        res_partial = evaluate_sector_coupling_flexibility(
            {
                "horizon_steps": 2,
                "dt_hours": 1.0,
                "thermal_demand_kw": [10.0, 0.0],
                "heat_pump": {
                    "rated_thermal_kw": rated_th,
                    "source_temp_c": 7.0,
                    "sink_temp_c": 35.0,
                    "quality_grade": 0.45,
                    "degradation_coeff": 0.25,
                    "cop_min": 1.0,
                    "cop_max": 8.0,
                    "thermal_dispatch_kw": [10.0, 0.0],
                },
                "thermal_storage": {
                    "volume_liters": 5000.0,
                    "temp_min_c": 35.0,
                    "temp_max_c": 75.0,
                    "initial_temp_c": 55.0,
                    "ambient_temp_c": 20.0,
                    "ua_w_per_k": 0.0,
                    "max_charge_kw": 6.0,
                    "max_discharge_kw": 4.0,
                },
            }
        )
        hp_el_partial = res_partial["subsystems"]["heat_pump"]["electric_kw"]
        hp_up_partial = res_partial["flex_by_asset"]["heat_pump"]["flex_up_kw"]
        hp_down_partial = res_partial["flex_by_asset"]["heat_pump"]["flex_down_kw"]

        # Step 0: partial turndown (10 -> 6 kW) & partial ramp-up (10 -> 16 kW)
        assert hp_el_partial[0] == pytest.approx(p_el_05, rel=1e-9)
        assert hp_up_partial[0] == pytest.approx(p_el_05 - p_el_03, rel=1e-9)
        assert (
            hp_up_partial[0] < 4.0 / cop_05
        )  # strictly less than constant-COP approximation
        assert hp_down_partial[0] == pytest.approx(p_el_08 - p_el_05, rel=1e-9)
        assert hp_el_partial[0] + hp_down_partial[0] <= p_el_max + 1e-12

        # Step 1: cold start from 0 kW to 6 kW (CR=0.3) includes cycling overhead
        assert hp_el_partial[1] == 0.0
        assert hp_up_partial[1] == 0.0
        assert hp_down_partial[1] == pytest.approx(p_el_03, rel=1e-9)
        assert hp_down_partial[1] <= p_el_max + 1e-12

        # 3. TES-backed HP full shutdown (tes_dis_headroom >= hp_th_kw) recovers 100% of hp_el_kw
        res_full_off = evaluate_sector_coupling_flexibility(
            {
                "horizon_steps": 1,
                "dt_hours": 1.0,
                "thermal_demand_kw": [10.0],
                "heat_pump": {
                    "rated_thermal_kw": rated_th,
                    "source_temp_c": 7.0,
                    "sink_temp_c": 35.0,
                    "quality_grade": 0.45,
                    "degradation_coeff": 0.25,
                    "cop_min": 1.0,
                    "cop_max": 8.0,
                    "thermal_dispatch_kw": [10.0],
                },
                "thermal_storage": {
                    "volume_liters": 5000.0,
                    "temp_min_c": 35.0,
                    "temp_max_c": 75.0,
                    "initial_temp_c": 55.0,
                    "ambient_temp_c": 20.0,
                    "ua_w_per_k": 0.0,
                    "max_charge_kw": 20.0,
                    "max_discharge_kw": 15.0,
                },
            }
        )
        assert res_full_off["flex_by_asset"]["heat_pump"]["flex_up_kw"][
            0
        ] == pytest.approx(p_el_05, rel=1e-9)
        assert res_full_off["flex_by_asset"]["heat_pump"]["flex_down_kw"][
            0
        ] == pytest.approx(p_el_max - p_el_05, rel=1e-9)


# ---------------------------------------------------------------------------
# 6. Strict Input Validation (NaN, Inf, Type & Domain Guards)
# ---------------------------------------------------------------------------
class TestInputValidation:
    """Verify strict ValueError guards against NaN, Inf, bool, and invalid domains."""

    @pytest.mark.parametrize(
        "bad_val", [float("nan"), float("inf"), float("-inf"), True, "10"]
    )
    def test_heat_pump_rejects_non_finite_and_invalid_types(self, bad_val: Any) -> None:
        with pytest.raises(ValueError):
            compute_heat_pump_cop({"source_temp_c": bad_val, "sink_temp_c": 35.0})

    def test_heat_pump_validation_errors(self) -> None:
        with pytest.raises(ValueError, match="Missing required parameter"):
            compute_heat_pump_cop({"source_temp_c": 5.0})
        with pytest.raises(ValueError, match="absolute zero"):
            compute_heat_pump_cop({"source_temp_c": -273.15, "sink_temp_c": 35.0})
        with pytest.raises(ValueError, match="quality_grade"):
            compute_heat_pump_cop(
                {"source_temp_c": 5.0, "sink_temp_c": 35.0, "quality_grade": 0.0}
            )
        with pytest.raises(ValueError, match="part_load_ratio"):
            compute_heat_pump_cop(
                {"source_temp_c": 5.0, "sink_temp_c": 35.0, "part_load_ratio": 1.2}
            )
        with pytest.raises(ValueError, match="cop_max"):
            compute_heat_pump_cop(
                {
                    "source_temp_c": 5.0,
                    "sink_temp_c": 35.0,
                    "cop_min": 5.0,
                    "cop_max": 3.0,
                }
            )

    def test_seasonal_cop_validation_errors(self) -> None:
        with pytest.raises(ValueError, match="bins"):
            compute_seasonal_cop({"bins": [], "rated_thermal_kw": 10.0})
        with pytest.raises(ValueError, match="bivalent_mode"):
            compute_seasonal_cop(
                {
                    "bins": [
                        {"ambient_temp_c": 5.0, "hours": 10.0, "heating_load_kw": 4.0}
                    ],
                    "rated_thermal_kw": 10.0,
                    "bivalent_mode": "invalid",
                }
            )
        with pytest.raises(ValueError, match="operation_limit_temp_c"):
            compute_seasonal_cop(
                {
                    "bins": [
                        {"ambient_temp_c": 5.0, "hours": 10.0, "heating_load_kw": 4.0}
                    ],
                    "rated_thermal_kw": 10.0,
                    "bivalent_temp_c": -10.0,
                    "operation_limit_temp_c": -5.0,
                }
            )
        with pytest.raises(ValueError, match="cop_max"):
            compute_seasonal_cop(
                {
                    "bins": [
                        {"ambient_temp_c": 5.0, "hours": 10.0, "heating_load_kw": 4.0}
                    ],
                    "rated_thermal_kw": 10.0,
                    "cop_min": 4.0,
                    "cop_max": 2.0,
                }
            )
        with pytest.raises(ValueError, match="must be a mapping"):
            compute_seasonal_cop({"bins": ["not_a_dict"], "rated_thermal_kw": 10.0})

    def test_thermal_storage_validation_errors(self) -> None:
        base = {
            "volume_liters": 500.0,
            "temp_min_c": 30.0,
            "temp_max_c": 70.0,
            "initial_temp_c": 50.0,
            "max_charge_kw": 10.0,
            "max_discharge_kw": 10.0,
            "charge_request_kw": [5.0],
            "discharge_request_kw": [0.0],
        }
        with pytest.raises(ValueError, match="volume_liters"):
            bad = dict(base)
            bad.pop("volume_liters")
            simulate_thermal_storage(bad)
        with pytest.raises(ValueError, match="temp_max_c"):
            simulate_thermal_storage({**base, "temp_max_c": 30.0})
        with pytest.raises(ValueError, match="initial_temp_c"):
            simulate_thermal_storage({**base, "initial_temp_c": 75.0})
        with pytest.raises(ValueError, match="length"):
            simulate_thermal_storage({**base, "discharge_request_kw": [0.0, 0.0]})
        with pytest.raises(ValueError, match=">= 0"):
            simulate_thermal_storage({**base, "charge_request_kw": [-1.0]})
        with pytest.raises(ValueError, match="sequence"):
            simulate_thermal_storage({**base, "charge_request_kw": "bad"})

    def test_chp_and_p2x_validation_errors(self) -> None:
        with pytest.raises(ValueError, match="allow_shutdown"):
            simulate_chp_unit(
                {
                    "rated_electric_kw": 50.0,
                    "eta_el": 0.3,
                    "eta_th": 0.5,
                    "dispatch_electric_kw": [20.0],
                    "allow_shutdown": "yes",
                }
            )
        with pytest.raises(ValueError, match="standby_kw"):
            simulate_p2x_electrolyser(
                {
                    "rated_electric_kw": 50.0,
                    "eta_el_to_h2": 0.6,
                    "standby_kw": 60.0,
                    "h2_storage_capacity_kg": 10.0,
                    "electric_input_request_kw": [10.0],
                    "h2_demand_kg": [0.0],
                }
            )
        with pytest.raises(ValueError, match="min_h2_kg"):
            simulate_p2x_electrolyser(
                {
                    "rated_electric_kw": 50.0,
                    "eta_el_to_h2": 0.6,
                    "h2_storage_capacity_kg": 10.0,
                    "min_h2_kg": 12.0,
                    "electric_input_request_kw": [10.0],
                    "h2_demand_kg": [0.0],
                }
            )
        with pytest.raises(ValueError, match="initial_h2_kg"):
            simulate_p2x_electrolyser(
                {
                    "rated_electric_kw": 50.0,
                    "eta_el_to_h2": 0.6,
                    "h2_storage_capacity_kg": 10.0,
                    "min_h2_kg": 2.0,
                    "initial_h2_kg": 1.0,
                    "electric_input_request_kw": [10.0],
                    "h2_demand_kg": [0.0],
                }
            )

    def test_ev_and_coordinator_validation_errors(self) -> None:
        with pytest.raises(ValueError, match="horizon_steps"):
            evaluate_ev_charging_sessions({"horizon_steps": 0, "sessions": []})
        with pytest.raises(ValueError, match="integer"):
            evaluate_ev_charging_sessions({"horizon_steps": True, "sessions": []})
        with pytest.raises(ValueError, match="sessions"):
            evaluate_ev_charging_sessions({"horizon_steps": 4, "sessions": "bad"})
        with pytest.raises(ValueError, match="arrival_step"):
            evaluate_ev_charging_sessions(
                {
                    "horizon_steps": 4,
                    "sessions": [
                        {
                            "arrival_step": 3,
                            "departure_step": 2,
                            "battery_capacity_kwh": 50.0,
                            "initial_soc": 0.5,
                            "target_soc": 0.8,
                            "max_charge_kw": 11.0,
                        }
                    ],
                }
            )
        with pytest.raises(ValueError, match="min_soc"):
            evaluate_ev_charging_sessions(
                {
                    "horizon_steps": 4,
                    "sessions": [
                        {
                            "arrival_step": 0,
                            "departure_step": 4,
                            "battery_capacity_kwh": 50.0,
                            "initial_soc": 0.5,
                            "target_soc": 0.8,
                            "min_soc": 0.9,
                            "max_soc": 0.8,
                            "max_charge_kw": 11.0,
                        }
                    ],
                }
            )
        with pytest.raises(ValueError, match="target_soc"):
            evaluate_ev_charging_sessions(
                {
                    "horizon_steps": 4,
                    "sessions": [
                        {
                            "arrival_step": 0,
                            "departure_step": 4,
                            "battery_capacity_kwh": 50.0,
                            "initial_soc": 0.5,
                            "target_soc": 0.95,
                            "max_soc": 0.9,
                            "max_charge_kw": 11.0,
                        }
                    ],
                }
            )
        with pytest.raises(ValueError, match="initial_soc"):
            evaluate_ev_charging_sessions(
                {
                    "horizon_steps": 4,
                    "sessions": [
                        {
                            "arrival_step": 0,
                            "departure_step": 4,
                            "battery_capacity_kwh": 50.0,
                            "initial_soc": 0.95,
                            "target_soc": 0.8,
                            "max_soc": 0.9,
                            "max_charge_kw": 11.0,
                        }
                    ],
                }
            )
        with pytest.raises(ValueError, match="proposed_profile_kw"):
            evaluate_ev_charging_sessions(
                {
                    "horizon_steps": 4,
                    "sessions": [
                        {
                            "arrival_step": 0,
                            "departure_step": 3,
                            "battery_capacity_kwh": 50.0,
                            "initial_soc": 0.5,
                            "target_soc": 0.8,
                            "max_charge_kw": 11.0,
                            "proposed_profile_kw": [5.0, 5.0],
                        }
                    ],
                }
            )
        with pytest.raises(ValueError, match="horizon_steps"):
            evaluate_sector_coupling_flexibility({"horizon_steps": 0})
        with pytest.raises(ValueError, match="bess.min_soc"):
            evaluate_sector_coupling_flexibility(
                {
                    "horizon_steps": 2,
                    "bess": {
                        "capacity_kwh": 50.0,
                        "min_soc": 0.9,
                        "max_soc": 0.5,
                        "max_charge_kw": 10.0,
                        "max_discharge_kw": 10.0,
                    },
                }
            )
        with pytest.raises(ValueError, match="bess.initial_soc"):
            evaluate_sector_coupling_flexibility(
                {
                    "horizon_steps": 2,
                    "bess": {
                        "capacity_kwh": 50.0,
                        "min_soc": 0.2,
                        "max_soc": 0.8,
                        "initial_soc": 0.95,
                        "max_charge_kw": 10.0,
                        "max_discharge_kw": 10.0,
                    },
                }
            )
        with pytest.raises(ValueError, match="operation_limit_temp_c"):
            evaluate_sector_coupling_flexibility(
                {
                    "horizon_steps": 2,
                    "heat_pump": {
                        "rated_thermal_kw": 10.0,
                        "source_temp_c": 5.0,
                        "bivalent_temp_c": -10.0,
                        "operation_limit_temp_c": -5.0,
                    },
                }
            )
        with pytest.raises(ValueError, match="must equal horizon_steps"):
            evaluate_sector_coupling_flexibility(
                {
                    "horizon_steps": 2,
                    "chp": {
                        "rated_electric_kw": 50.0,
                        "eta_el": 0.35,
                        "eta_th": 0.50,
                        "dispatch_electric_kw": [10.0],
                    },
                }
            )
        with pytest.raises(ValueError, match="must equal horizon_steps"):
            evaluate_sector_coupling_flexibility(
                {
                    "horizon_steps": 2,
                    "p2x": {
                        "rated_electric_kw": 50.0,
                        "eta_el_to_h2": 0.65,
                        "h2_storage_capacity_kg": 10.0,
                        "electric_input_request_kw": [10.0],
                        "h2_demand_kg": [0.0],
                    },
                }
            )
        with pytest.raises(ValueError, match="must equal horizon_steps"):
            evaluate_sector_coupling_flexibility(
                {
                    "horizon_steps": 2,
                    "thermal_storage": {
                        "volume_liters": 500.0,
                        "temp_min_c": 30.0,
                        "temp_max_c": 70.0,
                        "initial_temp_c": 50.0,
                        "max_charge_kw": 10.0,
                        "max_discharge_kw": 10.0,
                        "charge_request_kw": [1.0],
                        "discharge_request_kw": [0.0],
                    },
                }
            )
