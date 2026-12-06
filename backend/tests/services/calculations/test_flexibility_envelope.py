"""Comprehensive unit, invariant, and long-horizon tests for KER4/T3.3 flexibility_envelope."""

from __future__ import annotations

import ast
import math
import pathlib
import random
from typing import Any

import pytest

from app.services.calculations.flexibility_envelope import (
    SIGN_CONVENTION,
    _audit_asset_dispatch,
    _blend_to_feasible_dispatch,
    aggregate_flexibility_regions,
    build_der_flexibility_envelope,
    disaggregate_flexibility_dispatch,
    evaluate_flexibility_portfolio,
    probit,
)


def _scaled_close(a: float, b: float, scale: float = 1.0) -> bool:
    eff = max(abs(scale), abs(a), abs(b))
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=max(1e-12, 1e-9 * eff))


def _sample_inner_trajectory(
    region: dict[str, Any],
    rng: random.Random,
    *,
    use_stochastic: bool = False,
) -> list[float]:
    """Generate a guaranteed-feasible random trajectory inside the inner (or stochastic) envelope."""
    n = int(region["horizon"])
    dt = float(region["dt_hours"])
    p_min = region["p_stoch_min_kw"] if use_stochastic else region["p_inner_min_kw"]
    p_max = region["p_stoch_max_kw"] if use_stochastic else region["p_inner_max_kw"]
    e_min = region["e_stoch_min_kwh"] if use_stochastic else region["e_inner_min_kwh"]
    e_max = region["e_stoch_max_kwh"] if use_stochastic else region["e_inner_max_kwh"]
    p_center = region["p_center_kw"]
    d_r_up = region["delta_ramp_inner_up_kw"]
    d_r_dn = region["delta_ramp_inner_down_kw"]
    has_ramps = any(r is not None for r in d_r_up[1:]) or any(
        r is not None for r in d_r_dn[1:]
    )

    # Backward tighten cumulative energy corridor against per-step power bounds.
    ef_min = list(e_min)
    ef_max = list(e_max)
    for t in range(n - 2, -1, -1):
        ef_min[t] = max(ef_min[t], ef_min[t + 1] - p_max[t + 1] * dt)
        ef_max[t] = min(ef_max[t], ef_max[t + 1] - p_min[t + 1] * dt)
        if ef_min[t] > ef_max[t]:
            mid = 0.5 * (ef_min[t] + ef_max[t])
            ef_min[t] = mid
            ef_max[t] = mid

    # Draw trajectories that strictly satisfy power, cumulative energy, and ramp bounds.
    for attempt in range(40):
        traj: list[float] = []
        cum_e = 0.0
        prev_dp = 0.0
        ok = True
        # Shrink amplitude gently on retries if tight ramps create narrow corridors.
        shrink = 1.0 if not has_ramps else max(0.25, 1.0 - 0.03 * attempt)
        for t in range(n):
            lo = max(float(p_min[t]), (ef_min[t] - cum_e) / dt)
            hi = min(float(p_max[t]), (ef_max[t] - cum_e) / dt)
            if t > 0:
                if d_r_dn[t] is not None:
                    lo = max(lo, float(p_center[t]) + prev_dp - float(d_r_dn[t]))
                if d_r_up[t] is not None:
                    hi = min(hi, float(p_center[t]) + prev_dp + float(d_r_up[t]))
            if lo > hi + 1e-12:
                ok = False
                break
            if lo > hi:
                mid = 0.5 * (lo + hi)
                lo = mid
                hi = mid
            c_t = max(lo, min(hi, float(p_center[t])))
            lo_s = c_t - shrink * (c_t - lo)
            hi_s = c_t + shrink * (hi - c_t)
            u = rng.random()
            if u < 0.15:
                p_t = lo_s
            elif u < 0.30:
                p_t = hi_s
            else:
                p_t = lo_s + rng.random() * (hi_s - lo_s)
            traj.append(p_t)
            cum_e += p_t * dt
            prev_dp = p_t - float(p_center[t])
        if ok:
            return traj
    return [float(v) for v in p_center]


def _heterogeneous_24h_portfolio() -> list[dict[str, Any]]:
    """Build a realistic 24h 4-DER portfolio (BESS + EV_V2G + HEAT_PUMP_TCL + CURTAILABLE_PV)."""
    horizon = 24
    outdoor_temp = [
        4.0 + 5.0 * math.sin(math.pi * (t - 6) / 12.0) for t in range(horizon)
    ]
    pv_avail = [
        max(0.0, 18.0 * math.sin(math.pi * (t - 6) / 12.0)) if 6 <= t <= 18 else 0.0
        for t in range(horizon)
    ]
    return [
        {
            "asset_id": "bess_1",
            "asset_type": "BESS",
            "horizon": horizon,
            "dt_hours": 1.0,
            "p_charge_max_kw": 25.0,
            "p_discharge_max_kw": 25.0,
            "soc_min_kwh": 20.0,
            "soc_max_kwh": 180.0,
            "soc_initial_kwh": 100.0,
            "eta_charge": 0.95,
            "eta_discharge": 0.95,
            "sigma_kw": 0.5,
        },
        {
            "asset_id": "ev_v2g_1",
            "asset_type": "EV_V2G",
            "horizon": horizon,
            "dt_hours": 1.0,
            "p_charge_max_kw": 11.0,
            "p_v2g_max_kw": 7.0,
            "battery_capacity_kwh": 75.0,
            "soc_min_kwh": 10.0,
            "soc_initial_kwh": 25.0,
            "target_soc_kwh": 55.0,
            "arrival_step": 17,
            "departure_step": 24,
            "eta_charge": 0.94,
            "eta_discharge": 0.92,
            "sigma_kw": 0.4,
        },
        {
            "asset_id": "hp_tcl_1",
            "asset_type": "HEAT_PUMP_TCL",
            "horizon": horizon,
            "dt_hours": 1.0,
            "thermal_capacitance_kwh_per_c": 12.0,
            "thermal_conductance_kw_per_c": 0.45,
            "cop": 3.4,
            "p_elec_max_kw": 8.0,
            "outdoor_temp_c": outdoor_temp,
            "t_min_c": 19.5,
            "t_max_c": 22.5,
            "t_initial_c": 21.0,
            "sigma_kw": 0.3,
        },
        {
            "asset_id": "pv_1",
            "asset_type": "CURTAILABLE_PV",
            "horizon": horizon,
            "dt_hours": 1.0,
            "available_pv_kw": pv_avail,
            "sigma_kw": [0.05 * v for v in pv_avail],
        },
    ]


# ---------------------------------------------------------------------------
# 1. Purity & Static Standards Verification
# ---------------------------------------------------------------------------


def test_module_purity_stdlib_imports_and_no_bare_sum() -> None:
    """Ensure flexibility_envelope.py uses only allowed stdlib imports and zero bare sum()."""
    mod_path = (
        pathlib.Path(__file__).resolve().parents[3]
        / "app"
        / "services"
        / "calculations"
        / "flexibility_envelope.py"
    )
    source = mod_path.read_text(encoding="utf-8")
    tree = ast.parse(source)

    allowed_imports = {"__future__", "math", "typing", "collections"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name in allowed_imports, f"Forbidden import: {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            assert node.module in allowed_imports, (
                f"Forbidden from-import: {node.module}"
            )
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                assert node.func.id != "sum", "Bare sum() is forbidden; use math.fsum()"


# ---------------------------------------------------------------------------
# 2. Acklam Probit Tests
# ---------------------------------------------------------------------------


def test_probit_known_quantiles_and_symmetry() -> None:
    """Verify Acklam probit accuracy (< 1e-9) on canonical quantiles and tail symmetry."""
    assert probit(0.5) == 0.0
    assert math.isclose(probit(0.90), 1.2815515655, rel_tol=0.0, abs_tol=1e-9)
    assert math.isclose(probit(0.95), 1.6448536269, rel_tol=0.0, abs_tol=1e-9)
    assert math.isclose(probit(0.99), 2.3263478740, rel_tol=0.0, abs_tol=1e-9)

    for p in (1e-6, 0.001, 0.01, 0.02424, 0.05, 0.25, 0.75, 0.97576, 0.999, 1.0 - 1e-6):
        z = probit(p)
        # Round-trip against exact stdlib erfc normal CDF.
        cdf_val = 0.5 * math.erfc(-z / math.sqrt(2.0))
        assert math.isclose(cdf_val, p, rel_tol=1e-12, abs_tol=1e-12)
        assert math.isclose(probit(1.0 - p), -z, rel_tol=1e-9, abs_tol=1e-9)
        if p > 0.5:
            assert probit(p) == -probit(1.0 - p)


@pytest.mark.parametrize(
    "bad_p", [0.0, 1.0, -0.1, 1.1, math.nan, math.inf, -math.inf, True, False, "0.95"]
)
def test_probit_rejects_invalid_inputs(bad_p: Any) -> None:
    with pytest.raises(ValueError):
        probit(bad_p)


# ---------------------------------------------------------------------------
# 3. Analytical Individual DER Envelope Tests
# ---------------------------------------------------------------------------


def test_bess_envelope_analytical_lossless_and_terminal_soc() -> None:
    """Verify exact BESS power bounds, cumulative energy bounds, and terminal tightening."""
    env = build_der_flexibility_envelope(
        {
            "asset_id": "bess_unit",
            "asset_type": "BESS",
            "horizon": 4,
            "dt_hours": 1.0,
            "p_charge_max_kw": 10.0,
            "p_discharge_max_kw": 8.0,
            "soc_min_kwh": 10.0,
            "soc_max_kwh": 50.0,
            "soc_initial_kwh": 30.0,
            "soc_final_min_kwh": 30.0,
            "soc_final_max_kwh": 40.0,
            "eta_charge": 1.0,
            "eta_discharge": 1.0,
        }
    )
    assert env["sign_convention"] == SIGN_CONVENTION
    assert env["feasible"] is True
    assert env["p_min_kw"] == [-8.0, -8.0, -8.0, -8.0]
    assert env["p_max_kw"] == [10.0, 10.0, 10.0, 10.0]

    # Backward from final_min=30 with max charge 10/step:
    # t=4: min=30 -> t=3: min=20 -> t=2: min=10 -> t=1: min=10 (fwd_min[1]=22).
    # Relative to soc_initial=30: e_min = [-8, -16, -10, 0]
    # Forward max: [40, 50, 50, 50], backward from final_max=40 with min -8/step:
    # t=4: max=40 -> t=3: max=48 -> t=2: max=50 -> t=1: max=40.
    # Relative to soc_initial=30: e_max = [10, 20, 18, 10]
    assert [
        _scaled_close(a, b)
        for a, b in zip(env["e_min_kwh"], [-8.0, -16.0, -10.0, 0.0], strict=True)
    ] == [True] * 4
    assert [
        _scaled_close(a, b)
        for a, b in zip(env["e_max_kwh"], [10.0, 20.0, 18.0, 10.0], strict=True)
    ] == [True] * 4
    assert _scaled_close(env["flex_volume_kwh"], 4 * 18.0)


def test_bess_lossy_and_ramp_limits_and_explicit_baseline() -> None:
    """Verify lossy BESS inner scaling, ramp tightening from p_initial, and explicit baseline."""
    env = build_der_flexibility_envelope(
        {
            "asset_id": "bess_lossy",
            "asset_type": "bess",
            "horizon": 6,
            "dt_hours": 1.0,
            "p_charge_max_kw": 20.0,
            "p_discharge_max_kw": 20.0,
            "soc_min_kwh": 20.0,
            "soc_max_kwh": 80.0,
            "soc_initial_kwh": 50.0,
            "eta_charge": 0.9,
            "eta_discharge": 0.9,
            "ramp_up_kw_per_step": 10.0,
            "ramp_down_kw_per_step": 10.0,
            "p_initial_kw": 0.0,
            "p_baseline_kw": [0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
        }
    )
    # Step 0 must be tightened to [-10, +10] due to p_initial=0 and ramp=10.
    assert _scaled_close(env["p_min_kw"][0], -10.0)
    assert _scaled_close(env["p_max_kw"][0], 10.0)
    assert _scaled_close(env["p_max_kw"][1], 20.0)
    # Inner bounds must lie inside outer bounds everywhere.
    for t in range(6):
        assert (
            env["p_min_kw"][t]
            <= env["p_inner_min_kw"][t]
            <= env["p_inner_max_kw"][t]
            <= env["p_max_kw"][t]
        )
        assert (
            env["e_min_kwh"][t]
            <= env["e_inner_min_kwh"][t]
            <= env["e_inner_max_kwh"][t]
            <= env["e_max_kwh"][t]
        )
    assert env["p_baseline_kw"] == [0.0] * 6

    # Reject infeasible baselines (ramp, power, and energy/SoC violations).
    with pytest.raises(ValueError, match="ramp limits"):
        build_der_flexibility_envelope(
            {
                "asset_type": "BESS",
                "horizon": 3,
                "p_charge_max_kw": 20.0,
                "p_discharge_max_kw": 20.0,
                "soc_min_kwh": 0.0,
                "soc_max_kwh": 100.0,
                "soc_initial_kwh": 50.0,
                "ramp_up_kw_per_step": 5.0,
                "p_initial_kw": 0.0,
                "p_baseline_kw": [0.0, 6.0, 6.0],
            }
        )
    with pytest.raises(ValueError, match="power bounds"):
        build_der_flexibility_envelope(
            {
                "asset_type": "BESS",
                "horizon": 3,
                "p_charge_max_kw": 10.0,
                "p_discharge_max_kw": 10.0,
                "soc_min_kwh": 0.0,
                "soc_max_kwh": 100.0,
                "soc_initial_kwh": 50.0,
                "p_baseline_kw": [0.0, 15.0, 0.0],
            }
        )
    with pytest.raises(ValueError, match="energy/state bounds"):
        build_der_flexibility_envelope(
            {
                "asset_type": "BESS",
                "horizon": 3,
                "p_charge_max_kw": 20.0,
                "p_discharge_max_kw": 20.0,
                "soc_min_kwh": 40.0,
                "soc_max_kwh": 60.0,
                "soc_initial_kwh": 50.0,
                "p_baseline_kw": [10.0, 10.0, 10.0],
            }
        )


def test_lossy_bess_bisection_guarantees_zero_soc_violation() -> None:
    """High-power lossy BESS triggers rho < 1 bisection and stays strictly SoC-feasible."""
    lossy_spec = {
        "asset_id": "bess_high_loss",
        "asset_type": "BESS",
        "horizon": 24,
        "dt_hours": 1.0,
        "p_charge_max_kw": 40.0,
        "p_discharge_max_kw": 40.0,
        "soc_min_kwh": 20.0,
        "soc_max_kwh": 60.0,
        "soc_initial_kwh": 40.0,
        "eta_charge": 0.85,
        "eta_discharge": 0.85,
    }
    env = build_der_flexibility_envelope(lossy_spec)
    # Worst-case 24h loss at full 40 kW exceeds 20 kWh half-band, so inner power is tightened.
    assert env["p_inner_max_kw"][0] < env["p_max_kw"][0]
    assert env["p_inner_min_kw"][0] > env["p_min_kw"][0]

    region = aggregate_flexibility_regions({"envelopes": [env]})
    assert region["inner_subset_of_outer"] is True
    rng = random.Random(7)
    for _ in range(15):
        p_agg = _sample_inner_trajectory(region, rng)
        res = disaggregate_flexibility_dispatch({"region": region, "p_agg_kw": p_agg})
        assert res["all_assets_feasible"] is True
        assert res["disaggregation_reconciled"] is True
        assert res["max_energy_violation_kwh"] == 0.0


def test_ev_v2g_connected_mask_backward_departure_tightening_and_infeasibility() -> (
    None
):
    """Verify EV_V2G window enforcement, backward departure tightening, and unreachable target rejection."""
    connected = [False, False, True, True, True, True, False, False]
    env = build_der_flexibility_envelope(
        {
            "asset_id": "ev_commuter",
            "asset_type": "EV_V2G",
            "dt_hours": 1.0,
            "p_charge_max_kw": 10.0,
            "p_v2g_max_kw": 5.0,
            "soc_min_kwh": 10.0,
            "soc_max_kwh": 60.0,
            "arrival_soc_kwh": 20.0,
            "departure_soc_min_kwh": 45.0,
            "connected": connected,
            "eta_charge": 1.0,
            "eta_discharge": 1.0,
        }
    )
    assert env["horizon"] == 8
    # Disconnected steps have strictly 0 power bounds.
    for t in (0, 1, 6, 7):
        assert env["p_min_kw"][t] == 0.0
        assert env["p_max_kw"][t] == 0.0
    # Final energy bound must guarantee >= 25 kWh net charge (20 -> 45).
    assert _scaled_close(env["e_min_kwh"][5], 25.0)
    assert _scaled_close(env["e_min_kwh"][7], 25.0)
    # Backward tightening: at step 3 (2 connected steps left, max +20 kWh),
    # SoC after step 3 must be >= 25 kWh (e_min >= 5 kWh).
    assert _scaled_close(env["e_min_kwh"][3], 5.0)

    # Unidirectional EV (p_v2g_max_kw=0) with exact linear efficiency.
    uni_env = build_der_flexibility_envelope(
        {
            "asset_id": "ev_uni",
            "asset_type": "EV_V2G",
            "horizon": 6,
            "p_charge_max_kw": 10.0,
            "p_v2g_max_kw": 0.0,
            "battery_capacity_kwh": 50.0,
            "soc_initial_kwh": 10.0,
            "target_soc_kwh": 28.0,
            "arrival_step": 1,
            "departure_step": 5,
            "eta_charge": 0.9,
        }
    )
    assert all(p >= 0.0 for p in uni_env["p_min_kw"])
    # Needs 18 kWh internal SoC -> 18 / 0.9 = 20 kWh electrical minimum.
    assert _scaled_close(uni_env["e_min_kwh"][4], 20.0)
    assert _scaled_close(uni_env["e_inner_min_kwh"][4], 20.0)

    # Unreachable departure target raises ValueError.
    with pytest.raises(ValueError, match="unreachable"):
        build_der_flexibility_envelope(
            {
                "asset_id": "ev_impossible",
                "asset_type": "EV_V2G",
                "horizon": 6,
                "p_charge_max_kw": 10.0,
                "p_v2g_max_kw": 0.0,
                "battery_capacity_kwh": 80.0,
                "soc_initial_kwh": 10.0,
                "target_soc_kwh": 50.0,
                "arrival_step": 1,
                "departure_step": 4,  # max 30 kWh < 40 kWh needed
            }
        )


def test_heat_pump_tcl_rc_comfort_envelope_and_infeasibility() -> None:
    """Verify first-order ZOH RC thermal comfort mapping and extreme-weather infeasibility."""
    horizon = 12
    env = build_der_flexibility_envelope(
        {
            "asset_id": "hp_zone",
            "asset_type": "HEAT_PUMP_TCL",
            "dt_hours": 1.0,
            "thermal_capacitance_kwh_per_c": 10.0,
            "thermal_conductance_kw_per_c": 0.5,
            "cop": 3.0,
            "p_elec_max_kw": 6.0,
            "outdoor_temp_c": [5.0] * horizon,
            "t_min_c": 19.0,
            "t_max_c": 22.0,
            "t_initial_c": 20.5,
        }
    )
    assert env["horizon"] == horizon
    # At step 0, reachable band [19.74, 21.70] C centers at midpoint power 3.0 kW;
    # once interior corridor reaches full [19.0, 22.0] C, steady-state power equals G/COP*(20.5-5).
    p_eq = (0.5 / 3.0) * (20.5 - 5.0)
    assert _scaled_close(env["p_center_kw"][0], 3.0)
    assert _scaled_close(env["p_center_kw"][-1], p_eq)
    for t in range(horizon):
        assert 0.0 <= env["p_min_kw"][t] <= env["p_max_kw"][t] <= 6.0
        assert (
            env["e_min_kwh"][t]
            <= env["e_inner_min_kwh"][t]
            <= env["e_inner_max_kwh"][t]
            <= env["e_max_kwh"][t]
        )

    # Ramp-limited HP with explicit baseline validation.
    hp_ramped = build_der_flexibility_envelope(
        {
            "asset_id": "hp_ramp",
            "asset_type": "HEAT_PUMP_TCL",
            "thermal_capacitance_kwh_per_c": 10.0,
            "thermal_conductance_kw_per_c": 0.5,
            "cop": 3.0,
            "p_elec_max_kw": 6.0,
            "outdoor_temp_c": [5.0] * 6,
            "t_min_c": 19.0,
            "t_max_c": 22.0,
            "t_initial_c": 20.5,
            "ramp_up_kw_per_step": 2.0,
            "ramp_down_kw_per_step": 2.0,
            "p_initial_kw": p_eq,
            "p_baseline_kw": [p_eq] * 6,
        }
    )
    assert hp_ramped["feasible"] is True

    # Zero-width comfort band (t_min == t_max) is still feasible when equilibrium power fits.
    tight_env = build_der_flexibility_envelope(
        {
            "asset_id": "hp_tight",
            "asset_type": "HEAT_PUMP_TCL",
            "thermal_capacitance_kwh_per_c": 10.0,
            "thermal_conductance_kw_per_c": 0.5,
            "cop": 3.0,
            "p_elec_max_kw": 6.0,
            "outdoor_temp_c": [5.0] * 4,
            "t_min_c": 20.0,
            "t_max_c": 20.0,
            "t_initial_c": 20.0,
        }
    )
    assert _scaled_close(tight_env["flex_volume_kwh"], 0.0)

    # Extreme cold exceeding HP capacity raises ValueError.
    with pytest.raises(ValueError, match="unreachable"):
        build_der_flexibility_envelope(
            {
                "asset_id": "hp_frozen",
                "asset_type": "HEAT_PUMP_TCL",
                "thermal_capacitance_kwh_per_c": 5.0,
                "thermal_conductance_kw_per_c": 1.0,
                "cop": 2.0,
                "p_elec_max_kw": 2.0,  # max 4 kW thermal
                "outdoor_temp_c": [-30.0] * 6,
                "t_min_c": 19.0,
                "t_max_c": 22.0,
                "t_initial_c": 20.0,
            }
        )


def test_curtailable_pv_envelope_sign_convention() -> None:
    """Verify CURTAILABLE_PV negative export convention, cumulative bounds, and zero-PV day."""
    avail = [0.0, 5.0, 12.0, 8.0, 0.0]
    env = build_der_flexibility_envelope(
        {
            "asset_id": "pv_roof",
            "asset_type": "CURTAILABLE_PV",
            "dt_hours": 0.5,
            "available_pv_kw": avail,
        }
    )
    assert env["p_min_kw"] == [0.0, -5.0, -12.0, -8.0, 0.0]
    assert env["p_max_kw"] == [0.0, 0.0, 0.0, 0.0, 0.0]
    assert env["p_baseline_kw"] == [0.0, -5.0, -12.0, -8.0, 0.0]
    assert env["flex_up_kw"] == avail
    assert env["flex_down_kw"] == [0.0] * 5
    assert _scaled_close(env["e_min_kwh"][-1], -12.5)
    assert env["e_max_kwh"] == [0.0] * 5
    assert _scaled_close(env["flex_volume_kwh"], 12.5)

    # Ramp-limited PV with explicit baseline and ramp-projected default baseline.
    pv_ramp = build_der_flexibility_envelope(
        {
            "asset_id": "pv_ramped",
            "asset_type": "CURTAILABLE_PV",
            "available_pv_kw": [0.0, 10.0, 10.0, 0.0],
            "ramp_up_kw_per_step": 6.0,
            "ramp_down_kw_per_step": 6.0,
            "p_initial_kw": 0.0,
        }
    )
    assert _scaled_close(pv_ramp["p_min_kw"][1], -6.0)
    assert _scaled_close(pv_ramp["p_baseline_kw"][1], -6.0)
    pv_custom = build_der_flexibility_envelope(
        {
            "asset_id": "pv_custom",
            "asset_type": "CURTAILABLE_PV",
            "available_pv_kw": [0.0, 10.0, 10.0, 0.0],
            "p_baseline_kw": [0.0, -5.0, -5.0, 0.0],
        }
    )
    assert pv_custom["p_baseline_kw"] == [0.0, -5.0, -5.0, 0.0]


# ---------------------------------------------------------------------------
# 4. Aggregation: Outer Minkowski, Conservative Inner & Stochastic Tightening
# ---------------------------------------------------------------------------


def test_aggregation_outer_inner_subset_and_c_rate_counterexample() -> None:
    """Verify fast+slow BESS aggregation excludes the infeasible Minkowski sum corner."""
    fast_bess = {
        "asset_id": "fast_bess",
        "asset_type": "BESS",
        "horizon": 4,
        "p_charge_max_kw": 10.0,
        "p_discharge_max_kw": 10.0,
        "soc_min_kwh": 0.0,
        "soc_max_kwh": 20.0,
        "soc_initial_kwh": 10.0,
    }
    slow_bess = {
        "asset_id": "slow_bess",
        "asset_type": "BESS",
        "horizon": 4,
        "p_charge_max_kw": 1.0,
        "p_discharge_max_kw": 1.0,
        "soc_min_kwh": 0.0,
        "soc_max_kwh": 20.0,
        "soc_initial_kwh": 10.0,
    }
    region = aggregate_flexibility_regions({"ders": [fast_bess, slow_bess]})
    assert region["inner_subset_of_outer"] is True
    assert 0.0 < region["inner_to_outer_power_ratio"] <= 1.0
    assert 0.0 < region["inner_to_outer_energy_ratio"] <= 1.0
    # Exact outer sum: P in [-11, +11], E[1] max = 10 + 2 = 12 (actually slow_bess e_max[1]=2).
    assert _scaled_close(region["p_outer_max_kw"][0], 11.0)
    assert _scaled_close(region["e_outer_max_kwh"][1], 12.0)

    # Single lossless BESS achieves 100% inner-to-outer capture.
    single_region = aggregate_flexibility_regions({"ders": [fast_bess]})
    assert single_region["inner_subset_of_outer"] is True
    assert _scaled_close(single_region["inner_to_outer_power_ratio"], 1.0)
    assert _scaled_close(single_region["inner_to_outer_energy_ratio"], 1.0)


def test_stochastic_tightening_monotonicity_rss_and_infeasibility() -> None:
    """Verify RSS uncertainty aggregation, alpha & sigma monotonicity, and infeasibility detection."""
    ders = _heterogeneous_24h_portfolio()
    # Per-asset sigmas combine via RSS at step 0: sqrt(0.5^2 + 0.4^2 + 0.3^2 + 0^2) = sqrt(0.50).
    reg_90 = aggregate_flexibility_regions({"ders": ders, "alpha": 0.10})
    reg_95 = aggregate_flexibility_regions({"ders": ders, "confidence_level": 0.95})
    reg_99 = aggregate_flexibility_regions({"ders": ders, "alpha": 0.01})

    expected_sigma_0 = math.sqrt(0.5**2 + 0.4**2 + 0.3**2)
    assert _scaled_close(reg_95["sigma_kw"][0], expected_sigma_0)
    assert reg_90["stochastic_feasible"] is True
    assert reg_95["stochastic_feasible"] is True
    assert reg_99["stochastic_feasible"] is True

    # Strict monotonicity as alpha -> 0 (z_score increases -> bands tighten).
    assert reg_90["z_score"] < reg_95["z_score"] < reg_99["z_score"]
    assert (
        reg_90["stochastic_flex_volume_kwh"]
        > reg_95["stochastic_flex_volume_kwh"]
        > reg_99["stochastic_flex_volume_kwh"]
    )
    for t in range(24):
        assert (
            reg_90["p_stoch_min_kw"][t]
            <= reg_95["p_stoch_min_kw"][t]
            <= reg_99["p_stoch_min_kw"][t]
        )
        assert (
            reg_90["p_stoch_max_kw"][t]
            >= reg_95["p_stoch_max_kw"][t]
            >= reg_99["p_stoch_max_kw"][t]
        )
        assert (
            reg_95["p_inner_min_kw"][t]
            <= reg_95["p_stoch_min_kw"][t]
            <= reg_95["p_stoch_max_kw"][t]
            <= reg_95["p_inner_max_kw"][t]
        )

    # Monotonicity with increasing aggregate sigma_kw.
    reg_s0 = aggregate_flexibility_regions(
        {"ders": [ders[0]], "alpha": 0.05, "sigma_kw": 0.0}
    )
    reg_s2 = aggregate_flexibility_regions(
        {"ders": [ders[0]], "alpha": 0.05, "sigma_kw": 2.0}
    )
    reg_s5 = aggregate_flexibility_regions(
        {"ders": [ders[0]], "alpha": 0.05, "sigma_kw": 5.0}
    )
    assert (
        reg_s0["stochastic_flex_volume_kwh"]
        > reg_s2["stochastic_flex_volume_kwh"]
        > reg_s5["stochastic_flex_volume_kwh"]
    )

    # Excessive uncertainty causes stochastic_feasible == False.
    reg_infeas = aggregate_flexibility_regions(
        {"ders": ders, "alpha": 0.01, "sigma_kw": 100.0}
    )
    assert reg_infeas["stochastic_feasible"] is False
    assert reg_infeas["stochastic_to_inner_power_ratio"] == 0.0
    assert reg_infeas["stochastic_to_inner_energy_ratio"] == 0.0


# ---------------------------------------------------------------------------
# 5. Randomized Feasible Disaggregation & Infeasible Dispatch Graceful Handling
# ---------------------------------------------------------------------------


def test_randomized_inner_dispatches_zero_violations_heterogeneous_portfolio() -> None:
    """Prove ZERO physical violations across 30 randomized feasible trajectories in inner region."""
    ders = _heterogeneous_24h_portfolio()
    region = aggregate_flexibility_regions({"ders": ders, "alpha": 0.05})
    assert region["inner_subset_of_outer"] is True
    assert region["inner_flex_volume_kwh"] > 0.0

    rng = random.Random(42)
    for trial in range(30):
        use_stoch = trial % 3 == 0 and region["stochastic_feasible"]
        p_agg = _sample_inner_trajectory(region, rng, use_stochastic=use_stoch)
        res = disaggregate_flexibility_dispatch({"region": region, "p_agg_kw": p_agg})
        assert res["all_assets_feasible"] is True, (
            f"trial={trial} violations={res['asset_violations']}"
        )
        assert res["disaggregation_reconciled"] is True, (
            f"trial={trial} err={res['max_tracking_error_kw']}"
        )
        assert res["max_power_violation_kw"] == 0.0
        assert res["max_energy_violation_kwh"] == 0.0
        assert res["max_ramp_violation_kw"] == 0.0
        assert res["max_constraint_violation"] == 0.0
        assert res["method_used"] == "homothetic_exact"
        for t in range(24):
            total_t = math.fsum(
                res["dispatches"][aid][t] for aid in region["asset_ids"]
            )
            assert _scaled_close(total_t, p_agg[t], scale=max(1.0, abs(p_agg[t])))


def test_disjoint_ev_windows_and_ramp_limited_disaggregation() -> None:
    """Verify disjoint EV windows and ramp-limited portfolios disaggregate with zero violations."""
    ev_morning = {
        "asset_id": "ev_am",
        "asset_type": "EV_V2G",
        "horizon": 12,
        "p_charge_max_kw": 10.0,
        "p_v2g_max_kw": 5.0,
        "battery_capacity_kwh": 60.0,
        "soc_min_kwh": 10.0,
        "soc_initial_kwh": 20.0,
        "target_soc_kwh": 35.0,
        "arrival_step": 0,
        "departure_step": 6,
        "ramp_up_kw_per_step": 6.0,
        "ramp_down_kw_per_step": 6.0,
    }
    ev_evening = {
        "asset_id": "ev_pm",
        "asset_type": "EV_V2G",
        "horizon": 12,
        "p_charge_max_kw": 10.0,
        "p_v2g_max_kw": 5.0,
        "battery_capacity_kwh": 60.0,
        "soc_min_kwh": 10.0,
        "soc_initial_kwh": 20.0,
        "target_soc_kwh": 35.0,
        "arrival_step": 6,
        "departure_step": 12,
        "ramp_up_kw_per_step": 6.0,
        "ramp_down_kw_per_step": 6.0,
    }
    region = aggregate_flexibility_regions({"ders": [ev_morning, ev_evening]})
    assert region["inner_subset_of_outer"] is True
    assert region["allocation_policy"] == "time_varying_active_set"
    assert region["inner_flex_volume_kwh"] > 0.0

    rng = random.Random(101)
    for _ in range(15):
        p_agg = _sample_inner_trajectory(region, rng)
        res = disaggregate_flexibility_dispatch({"region": region, "p_agg_kw": p_agg})
        assert res["all_assets_feasible"] is True
        assert res["disaggregation_reconciled"] is True
        assert res["max_constraint_violation"] == 0.0
        # Verify EVs remain strictly 0 kW outside their connected windows.
        assert all(p == 0.0 for p in res["dispatches"]["ev_am"][6:])
        assert all(p == 0.0 for p in res["dispatches"]["ev_pm"][:6])


def test_infeasible_aggregate_dispatch_preserves_asset_feasibility_and_reports_error() -> (
    None
):
    """Infeasible p_agg_kw must never violate asset bounds and must report tracking error."""
    ders = _heterogeneous_24h_portfolio()
    # Demand +200 kW every hour — far above portfolio physical capacity.
    p_impossible = [200.0] * 24
    res = disaggregate_flexibility_dispatch({"ders": ders, "p_agg_kw": p_impossible})
    assert res["method_used"] == "feasible_projection"
    assert res["all_assets_feasible"] is True
    assert res["max_power_violation_kw"] == 0.0
    assert res["max_energy_violation_kwh"] == 0.0
    assert res["max_ramp_violation_kw"] == 0.0
    assert res["disaggregation_reconciled"] is False
    assert res["max_tracking_error_kw"] > 100.0
    assert res["unserved_flex_kwh"] > 2000.0

    # Also test downward impossible demand (-200 kW every hour).
    res_dn = disaggregate_flexibility_dispatch(
        {"ders": ders, "p_agg_kw": [-200.0] * 24}
    )
    assert res_dn["all_assets_feasible"] is True
    assert res_dn["disaggregation_reconciled"] is False
    assert res_dn["unserved_flex_kwh"] > 2000.0


def test_evaluate_flexibility_portfolio_end_to_end() -> None:
    """Verify evaluate_flexibility_portfolio runs aggregation + disaggregation and KPIs."""
    ders = _heterogeneous_24h_portfolio()
    out = evaluate_flexibility_portfolio(
        {"ders": ders, "alpha": 0.05, "sigma_kw": 0.25}
    )
    assert out["sign_convention"] == SIGN_CONVENTION
    assert out["horizon"] == 24
    assert out["n_ders"] == 4
    summary = out["summary"]
    assert summary["inner_subset_of_outer"] is True
    assert summary["stochastic_feasible"] is True
    assert summary["all_assets_feasible"] is True
    assert summary["disaggregation_reconciled"] is True
    assert summary["max_constraint_violation"] == 0.0
    assert _scaled_close(summary["unserved_flex_kwh"], 0.0)


# ---------------------------------------------------------------------------
# 6. 8,760h & 35,040-Step Full-Year Conservation & Scaling Tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("horizon", "dt_hours"),
    [
        (96, 0.25),
        (8760, 1.0),
        (35040, 0.25),
    ],
)
def test_long_horizon_conservation_and_scaling(horizon: int, dt_hours: float) -> None:
    """Verify O(N) scaling, inner <= outer, and exact energy conservation up to 35,040 steps."""
    steps_per_day = int(round(24.0 / dt_hours))
    outdoor = [
        10.0 + 6.0 * math.sin(2.0 * math.pi * (t % steps_per_day) / steps_per_day)
        for t in range(horizon)
    ]
    pv = [
        max(
            0.0,
            15.0
            * math.sin(
                math.pi
                * ((t % steps_per_day) - steps_per_day * 0.25)
                / (steps_per_day * 0.5)
            ),
        )
        if (steps_per_day * 0.25) <= (t % steps_per_day) <= (steps_per_day * 0.75)
        else 0.0
        for t in range(horizon)
    ]
    ders = [
        {
            "asset_id": "bess_yr",
            "asset_type": "BESS",
            "horizon": horizon,
            "dt_hours": dt_hours,
            "p_charge_max_kw": 50.0,
            "p_discharge_max_kw": 50.0,
            "soc_min_kwh": 20.0,
            "soc_max_kwh": 220.0,
            "soc_initial_kwh": 120.0,
            "eta_charge": 1.0,
            "eta_discharge": 1.0,
        },
        {
            "asset_id": "hp_yr",
            "asset_type": "HEAT_PUMP_TCL",
            "horizon": horizon,
            "dt_hours": dt_hours,
            "thermal_capacitance_kwh_per_c": 15.0,
            "thermal_conductance_kw_per_c": 0.4,
            "cop": 3.5,
            "p_elec_max_kw": 10.0,
            "outdoor_temp_c": outdoor,
            "t_min_c": 19.0,
            "t_max_c": 23.0,
            "t_initial_c": 21.0,
        },
        {
            "asset_id": "pv_yr",
            "asset_type": "CURTAILABLE_PV",
            "horizon": horizon,
            "dt_hours": dt_hours,
            "available_pv_kw": pv,
        },
    ]

    region = aggregate_flexibility_regions(
        {"ders": ders, "alpha": 0.05, "sigma_kw": 0.2}
    )
    assert region["horizon"] == horizon
    assert region["inner_subset_of_outer"] is True
    assert region["inner_flex_volume_kwh"] > 0.0

    # Sample a feasible trajectory inside the inner envelope and verify exact conservation.
    rng = random.Random(horizon)
    p_agg = _sample_inner_trajectory(region, rng)
    res = disaggregate_flexibility_dispatch({"region": region, "p_agg_kw": p_agg})
    assert res["all_assets_feasible"] is True
    assert res["disaggregation_reconciled"] is True
    assert res["max_constraint_violation"] == 0.0

    total_target_kwh = math.fsum(p * dt_hours for p in p_agg)
    total_achieved_kwh = math.fsum(
        math.fsum(res["dispatches"][aid][t] for aid in region["asset_ids"]) * dt_hours
        for t in range(horizon)
    )
    assert _scaled_close(
        total_achieved_kwh, total_target_kwh, scale=max(1.0, abs(total_target_kwh))
    )


# ---------------------------------------------------------------------------
# 7. Adversarial Boundary & Input Validation Tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_params",
    [
        "not_a_dict",
        {"asset_type": ""},
        {"asset_type": "WIND_TURBINE", "horizon": 4},
        {"asset_id": "", "asset_type": "BESS", "horizon": 4},
        {"asset_type": "BESS", "horizon": True},
        {"asset_type": "BESS", "horizon": 0},
        {"asset_type": "BESS", "horizon": 4, "dt_hours": 0.0},
        {"asset_type": "BESS", "horizon": 4, "dt_hours": math.nan},
        {
            "asset_type": "BESS",
            "horizon": 4,
            "p_charge_max_kw": -1.0,
            "p_discharge_max_kw": 5.0,
            "soc_max_kwh": 10.0,
            "soc_initial_kwh": 5.0,
        },
        {
            "asset_type": "BESS",
            "horizon": 4,
            "p_charge_max_kw": math.inf,
            "p_discharge_max_kw": 5.0,
            "soc_max_kwh": 10.0,
            "soc_initial_kwh": 5.0,
        },
        {
            "asset_type": "BESS",
            "horizon": 4,
            "p_charge_max_kw": 5.0,
            "p_discharge_max_kw": 5.0,
            "soc_min_kwh": 20.0,
            "soc_max_kwh": 10.0,
            "soc_initial_kwh": 15.0,
        },
        {
            "asset_type": "BESS",
            "horizon": 4,
            "p_charge_max_kw": 5.0,
            "p_discharge_max_kw": 5.0,
            "soc_min_kwh": 0.0,
            "soc_max_kwh": 10.0,
            "soc_initial_kwh": 5.0,
            "eta_charge": 0.0,
        },
        {
            "asset_type": "BESS",
            "horizon": 4,
            "p_charge_max_kw": 5.0,
            "p_discharge_max_kw": 5.0,
            "soc_min_kwh": 0.0,
            "soc_max_kwh": 10.0,
            "soc_initial_kwh": 5.0,
            "eta_discharge": 1.05,
        },
        {
            "asset_type": "EV_V2G",
            "horizon": 4,
            "p_charge_max_kw": 7.0,
            "battery_capacity_kwh": 40.0,
            "soc_initial_kwh": 10.0,
            "connected": [1, 0, 1, 1],
        },
        {
            "asset_type": "EV_V2G",
            "horizon": 4,
            "p_charge_max_kw": 7.0,
            "battery_capacity_kwh": 40.0,
            "soc_initial_kwh": 10.0,
        },
        {"asset_type": "CURTAILABLE_PV", "available_pv_kw": [-1.0, 2.0]},
        {"asset_type": "CURTAILABLE_PV", "available_pv_kw": []},
        {
            "asset_type": "HEAT_PUMP_TCL",
            "thermal_capacitance_kwh_per_c": 10.0,
            "thermal_conductance_kw_per_c": 0.5,
            "cop": 3.0,
            "p_elec_max_kw": 5.0,
            "outdoor_temp_c": [5.0, math.nan],
            "t_min_c": 19.0,
            "t_max_c": 22.0,
            "t_initial_c": 20.0,
        },
        {
            "asset_type": "HEAT_PUMP_TCL",
            "thermal_capacitance_kwh_per_c": 10.0,
            "thermal_conductance_kw_per_c": 0.5,
            "cop": 3.0,
            "p_elec_max_kw": 5.0,
            "outdoor_temp_c": [5.0],
            "t_min_c": 19.0,
            "t_max_c": 22.0,
            "t_initial_c": 25.0,
        },
    ],
)
def test_build_der_rejects_invalid_inputs(bad_params: Any) -> None:
    with pytest.raises(ValueError):
        build_der_flexibility_envelope(bad_params)


def test_aggregate_and_disaggregate_reject_adversarial_inputs() -> None:
    """Verify strict validation across aggregation, disaggregation, and portfolio endpoints."""
    valid_pv = {
        "asset_id": "pv_a",
        "asset_type": "CURTAILABLE_PV",
        "available_pv_kw": [0.0, 5.0, 5.0, 0.0],
    }
    valid_pv_diff_h = {
        "asset_id": "pv_b",
        "asset_type": "CURTAILABLE_PV",
        "available_pv_kw": [0.0, 5.0],
    }
    valid_pv_diff_dt = {
        "asset_id": "pv_c",
        "asset_type": "CURTAILABLE_PV",
        "dt_hours": 0.5,
        "available_pv_kw": [0.0, 5.0, 5.0, 0.0],
    }

    # Empty ders, duplicate IDs, mismatched horizon / dt_hours.
    with pytest.raises(ValueError):
        aggregate_flexibility_regions({"ders": []})
    with pytest.raises(ValueError, match="Duplicate"):
        aggregate_flexibility_regions({"ders": [valid_pv, dict(valid_pv)]})
    with pytest.raises(ValueError, match="horizon"):
        aggregate_flexibility_regions({"ders": [valid_pv, valid_pv_diff_h]})
    with pytest.raises(ValueError, match="dt_hours"):
        aggregate_flexibility_regions({"ders": [valid_pv, valid_pv_diff_dt]})

    # Invalid alpha / confidence_level / sigma.
    for bad_alpha in (0.0, -0.05, 0.5, 0.9, math.nan, math.inf, True):
        with pytest.raises(ValueError):
            aggregate_flexibility_regions({"ders": [valid_pv], "alpha": bad_alpha})
    with pytest.raises(ValueError, match="Inconsistent"):
        aggregate_flexibility_regions(
            {"ders": [valid_pv], "alpha": 0.05, "confidence_level": 0.90}
        )
    with pytest.raises(ValueError):
        aggregate_flexibility_regions({"ders": [valid_pv], "sigma_kw": -1.0})
    with pytest.raises(ValueError):
        aggregate_flexibility_regions(
            {"ders": [valid_pv], "sigma_e_kwh": [0.0, -0.1, 0.0, 0.0]}
        )

    # Zero-flexibility PV portfolio edge case.
    zero_pv = {
        "asset_id": "pv_zero",
        "asset_type": "CURTAILABLE_PV",
        "available_pv_kw": [0.0, 0.0, 0.0, 0.0],
    }
    zero_out = evaluate_flexibility_portfolio(
        {"ders": [zero_pv], "p_agg_kw": [0.0, 0.0, 0.0, 0.0]}
    )
    assert zero_out["region"]["inner_to_outer_power_ratio"] == 1.0
    assert zero_out["disaggregation"]["disaggregation_reconciled"] is True

    # Invalid disaggregation inputs.
    with pytest.raises(ValueError):
        disaggregate_flexibility_dispatch(
            {"ders": [valid_pv], "p_agg_kw": [0.0, math.nan, 0.0, 0.0]}
        )
    with pytest.raises(ValueError):
        disaggregate_flexibility_dispatch({"ders": [valid_pv], "p_agg_kw": [0.0, 0.0]})
    with pytest.raises(ValueError):
        disaggregate_flexibility_dispatch(
            {"region": {"bad": True}, "p_agg_kw": [0.0, 0.0, 0.0, 0.0]}
        )

    # Non-dict params & invalid series/int types across public entrypoints.
    with pytest.raises(ValueError):
        aggregate_flexibility_regions("bad")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        disaggregate_flexibility_dispatch("bad")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        evaluate_flexibility_portfolio("bad")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        aggregate_flexibility_regions({"ders": ["not_a_dict"]})
    with pytest.raises(ValueError):
        build_der_flexibility_envelope(
            {"asset_type": "CURTAILABLE_PV", "available_pv_kw": "not_a_list"}
        )
    with pytest.raises(ValueError):
        build_der_flexibility_envelope(
            {
                "asset_type": "EV_V2G",
                "horizon": 4,
                "p_charge_max_kw": 7.0,
                "battery_capacity_kwh": 40.0,
                "soc_initial_kwh": 10.0,
                "arrival_step": 0,
                "departure_step": 10,  # > horizon
            }
        )
    with pytest.raises(ValueError):
        build_der_flexibility_envelope(
            {
                "asset_type": "EV_V2G",
                "horizon": 4,
                "p_charge_max_kw": 7.0,
                "battery_capacity_kwh": 40.0,
                "soc_initial_kwh": 10.0,
                "connected": [True, False],  # wrong length
            }
        )
    with pytest.raises(ValueError, match="Infeasible power/ramp bounds"):
        build_der_flexibility_envelope(
            {
                "asset_type": "HEAT_PUMP_TCL",
                "thermal_capacitance_kwh_per_c": 10.0,
                "thermal_conductance_kw_per_c": 0.5,
                "cop": 3.0,
                "p_elec_min_kw": 5.0,
                "p_elec_max_kw": 6.0,
                "outdoor_temp_c": [5.0, 5.0],
                "t_min_c": 15.0,
                "t_max_c": 30.0,
                "t_initial_c": 20.0,
                "ramp_up_kw_per_step": 1.0,
                "p_initial_kw": 0.0,  # cannot reach p_elec_min=5.0
            }
        )


def test_aliases_explicit_sigma_e_between_inner_outer_and_auditor_detection() -> None:
    """Cover envelopes alias, matching alpha+confidence_level, explicit sigma_e, and auditor."""
    bess = build_der_flexibility_envelope(
        {
            "asset_id": "b1",
            "asset_type": "BESS",
            "horizon": 4,
            "p_charge_max_kw": 10.0,
            "p_discharge_max_kw": 10.0,
            "soc_min_kwh": 0.0,
            "soc_max_kwh": 40.0,
            "soc_initial_kwh": 20.0,
            "ramp_up_kw_per_step": 8.0,
            "ramp_down_kw_per_step": 8.0,
            "p_initial_kw": 0.0,
        }
    )
    hp = build_der_flexibility_envelope(
        {
            "asset_id": "hp1",
            "asset_type": "HEAT_PUMP_TCL",
            "thermal_capacitance_kwh_per_c": 10.0,
            "thermal_conductance_kw_per_c": 0.5,
            "cop": 3.0,
            "p_elec_max_kw": 6.0,
            "outdoor_temp_c": [5.0] * 4,
            "t_min_c": 19.0,
            "t_max_c": 22.0,
            "t_initial_c": 20.5,
        }
    )
    out = evaluate_flexibility_portfolio(
        {
            "envelopes": [bess, hp],
            "alpha": 0.05,
            "confidence_level": 0.95,
            "sigma_kw": [0.2, 0.2, 0.2, 0.2],
            "sigma_e_kwh": [0.2, 0.3, 0.4, 0.5],
        }
    )
    assert out["region"]["sigma_e_kwh"] == [0.2, 0.3, 0.4, 0.5]
    assert out["summary"]["disaggregation_reconciled"] is True

    # Feasible target between inner and outer triggers Stage 2 feasible_projection and still reconciles.
    fast_b = {
        "asset_id": "fast",
        "asset_type": "BESS",
        "horizon": 4,
        "p_charge_max_kw": 10.0,
        "p_discharge_max_kw": 10.0,
        "soc_min_kwh": 0.0,
        "soc_max_kwh": 20.0,
        "soc_initial_kwh": 10.0,
    }
    slow_b = {
        "asset_id": "slow",
        "asset_type": "BESS",
        "horizon": 4,
        "p_charge_max_kw": 1.0,
        "p_discharge_max_kw": 1.0,
        "soc_min_kwh": 0.0,
        "soc_max_kwh": 20.0,
        "soc_initial_kwh": 10.0,
    }
    # At step 0: +11 kW (fast=+10, slow=+1), steps 1..3: +1 kW (fast=0, slow=+1) -> feasible overall!
    res_proj = disaggregate_flexibility_dispatch(
        {"ders": [fast_b, slow_b], "p_agg_kw": [11.0, 1.0, 1.0, 1.0]}
    )
    assert res_proj["method_used"] == "feasible_projection"
    assert res_proj["all_assets_feasible"] is True
    assert res_proj["disaggregation_reconciled"] is True

    # Directly verify _audit_asset_dispatch detects synthetic power, ramp, SoC, and thermal violations.
    _, v_bess = _audit_asset_dispatch(bess, [9.0, -5.0, -15.0, -15.0])
    assert v_bess["max_power_violation_kw"] > 0.0
    assert v_bess["max_ramp_violation_kw"] > 0.0
    assert v_bess["max_energy_violation_kwh"] > 0.0

    _, v_hp_lo = _audit_asset_dispatch(hp, [-1.0, 0.0, 0.0, 0.0])
    assert v_hp_lo["max_power_violation_kw"] > 0.0
    assert v_hp_lo["max_energy_violation_kwh"] > 0.0
    _, v_hp_hi = _audit_asset_dispatch(hp, [6.0, 6.0, 6.0, 6.0])
    assert v_hp_hi["max_energy_violation_kwh"] > 0.0


# ---------------------------------------------------------------------------
# 8. Verifier Regression Tests (Defects 1, 2, 3)
# ---------------------------------------------------------------------------


def test_regression_defect1_lossy_cycling_bess_outer_and_inner_full_length() -> None:
    """Lossy cycling BESS (p_initial=-20, terminal=40) must have valid outer e_max and full-length inner bounds."""
    env = build_der_flexibility_envelope(
        {
            "asset_id": "bess_edge",
            "asset_type": "BESS",
            "horizon": 12,
            "dt_hours": 1.0,
            "p_charge_max_kw": 20.0,
            "p_discharge_max_kw": 20.0,
            "soc_min_kwh": 0.0,
            "soc_max_kwh": 40.0,
            "soc_initial_kwh": 35.0,
            "soc_final_min_kwh": 40.0,
            "soc_final_max_kwh": 40.0,
            "eta_charge": 0.80,
            "eta_discharge": 0.80,
            "ramp_up_kw_per_step": 10.0,
            "ramp_down_kw_per_step": 10.0,
            "p_initial_kw": -20.0,
        }
    )
    assert len(env["e_inner_min_kwh"]) == 12
    assert len(env["e_inner_max_kwh"]) == 12
    # Center trajectory cumulative energy must lie strictly within outer [e_min, e_max].
    cum_center = 0.0
    for t in range(12):
        cum_center += env["p_center_kw"][t]
        assert env["e_min_kwh"][t] - 1e-9 <= cum_center <= env["e_max_kwh"][t] + 1e-9

    region = aggregate_flexibility_regions({"ders": [env]})
    assert region["inner_subset_of_outer"] is True
    assert len(region["e_inner_min_kwh"]) == 12
    assert len(region["e_inner_max_kwh"]) == 12

    res = disaggregate_flexibility_dispatch(
        {"region": region, "p_agg_kw": region["p_center_kw"]}
    )
    assert res["all_assets_feasible"] is True
    assert res["disaggregation_reconciled"] is True
    assert res["max_constraint_violation"] == 0.0


def test_regression_defect2_stage2_infeasible_targets_on_ramp_limited_bess_and_hp() -> (
    None
):
    """Stage 2 projection must preserve 0.0 hardware violations on extreme infeasible targets with ramps."""
    bess_ramped = {
        "asset_id": "bess_ramp_proj",
        "asset_type": "BESS",
        "horizon": 12,
        "dt_hours": 1.0,
        "p_charge_max_kw": 20.0,
        "p_discharge_max_kw": 20.0,
        "soc_min_kwh": 0.0,
        "soc_max_kwh": 100.0,
        "soc_initial_kwh": 50.0,
        "soc_final_min_kwh": 55.0,
        "soc_final_max_kwh": 60.0,
        "eta_charge": 0.92,
        "eta_discharge": 0.90,
        "ramp_up_kw_per_step": 4.0,
        "ramp_down_kw_per_step": 4.0,
        "p_initial_kw": 0.0,
    }
    for extreme_target in ([-100.0] * 12, [100.0] * 12):
        res = disaggregate_flexibility_dispatch(
            {"ders": [bess_ramped], "p_agg_kw": extreme_target}
        )
        assert res["all_assets_feasible"] is True
        assert res["max_power_violation_kw"] == 0.0
        assert res["max_energy_violation_kwh"] == 0.0
        assert res["max_ramp_violation_kw"] == 0.0
        assert res["disaggregation_reconciled"] is False

    hp_ramped = {
        "asset_id": "hp_ramp_proj",
        "asset_type": "HEAT_PUMP_TCL",
        "horizon": 12,
        "dt_hours": 1.0,
        "thermal_capacitance_kwh_per_c": 10.0,
        "thermal_conductance_kw_per_c": 0.5,
        "cop": 3.0,
        "p_elec_max_kw": 8.0,
        "outdoor_temp_c": [2.0] * 12,
        "t_min_c": 19.5,
        "t_max_c": 22.5,
        "t_initial_c": 21.0,
        "ramp_up_kw_per_step": 1.0,
        "ramp_down_kw_per_step": 1.0,
        "p_initial_kw": 3.0,
    }
    for extreme_hp_target in ([0.0] * 12, [20.0] * 12):
        res_hp = disaggregate_flexibility_dispatch(
            {"ders": [hp_ramped], "p_agg_kw": extreme_hp_target}
        )
        assert res_hp["all_assets_feasible"] is True
        assert res_hp["max_power_violation_kw"] == 0.0
        assert res_hp["max_energy_violation_kwh"] == 0.0
        assert res_hp["max_ramp_violation_kw"] == 0.0
        assert res_hp["disaggregation_reconciled"] is False


def test_regression_defect3_ramp_constrained_bess_and_ev_feasible_specs() -> None:
    """Trivially feasible ramp-constrained BESS and EV_V2G specs must build, aggregate, and disaggregate."""
    bess_spec = {
        "asset_id": "bess_ramp_ok",
        "asset_type": "BESS",
        "horizon": 12,
        "dt_hours": 1.0,
        "p_charge_max_kw": 20.0,
        "p_discharge_max_kw": 20.0,
        "soc_min_kwh": 0.0,
        "soc_max_kwh": 100.0,
        "soc_initial_kwh": 50.0,
        "soc_final_min_kwh": 55.0,
        "soc_final_max_kwh": 60.0,
        "eta_charge": 0.92,
        "eta_discharge": 0.90,
        "ramp_up_kw_per_step": 4.0,
        "ramp_down_kw_per_step": 4.0,
        "p_initial_kw": 0.0,
    }
    ev_spec = {
        "asset_id": "ev_ramp_ok",
        "asset_type": "EV_V2G",
        "horizon": 10,
        "dt_hours": 1.0,
        "arrival_step": 1,
        "departure_step": 8,
        "p_charge_max_kw": 11.0,
        "p_v2g_max_kw": 11.0,
        "battery_capacity_kwh": 60.0,
        "soc_min_kwh": 5.0,
        "soc_initial_kwh": 20.0,
        "target_soc_kwh": 45.0,
        "eta_charge": 0.92,
        "eta_discharge": 0.92,
        "ramp_up_kw_per_step": 2.0,
        "ramp_down_kw_per_step": 2.0,
        "p_initial_kw": 0.0,
    }
    for spec in (bess_spec, ev_spec):
        env = build_der_flexibility_envelope(spec)
        assert env["feasible"] is True
        _, v_center = _audit_asset_dispatch(env, env["p_center_kw"])
        assert v_center["max_power_violation_kw"] == 0.0
        assert v_center["max_energy_violation_kwh"] == 0.0
        assert v_center["max_ramp_violation_kw"] == 0.0

        reg = aggregate_flexibility_regions({"ders": [env]})
        assert reg["inner_subset_of_outer"] is True
        rng = random.Random(314)
        for _ in range(10):
            p_agg = _sample_inner_trajectory(reg, rng)
            res = disaggregate_flexibility_dispatch({"region": reg, "p_agg_kw": p_agg})
            assert res["all_assets_feasible"] is True
            assert res["disaggregation_reconciled"] is True
            assert res["max_constraint_violation"] == 0.0

        # Extreme infeasible pulls on EV must also keep all_assets_feasible == True.
        h_n = int(env["horizon"])
        for pull in ([-50.0] * h_n, [50.0] * h_n):
            res_ext = disaggregate_flexibility_dispatch(
                {"region": reg, "p_agg_kw": pull}
            )
            assert res_ext["all_assets_feasible"] is True
            assert res_ext["max_constraint_violation"] == 0.0

    # Genuinely ramp-infeasible terminal target must still raise ValueError.
    with pytest.raises(ValueError, match="unreachable"):
        build_der_flexibility_envelope(
            {
                "asset_id": "ev_ramp_impossible",
                "asset_type": "EV_V2G",
                "horizon": 10,
                "dt_hours": 1.0,
                "arrival_step": 1,
                "departure_step": 8,
                "p_charge_max_kw": 11.0,
                "p_v2g_max_kw": 11.0,
                "battery_capacity_kwh": 60.0,
                "soc_min_kwh": 5.0,
                "soc_initial_kwh": 20.0,
                "target_soc_kwh": 55.0,  # max ramp-feasible final SoC is ~49.44 < 55
                "eta_charge": 0.92,
                "eta_discharge": 0.92,
                "ramp_up_kw_per_step": 2.0,
                "ramp_down_kw_per_step": 2.0,
                "p_initial_kw": 0.0,
            }
        )

    # One-sided ramps (ramp_up only / ramp_down only) and convex safety blend helper.
    bess_env = build_der_flexibility_envelope(bess_spec)
    blended_p, _, blended_viol = _blend_to_feasible_dispatch(bess_env, [100.0] * 12)
    assert len(blended_p) == 12
    assert max(blended_viol.values()) == 0.0

    for one_sided in (
        {"ramp_up_kw_per_step": 3.0},
        {"ramp_down_kw_per_step": 3.0},
    ):
        hp_one = build_der_flexibility_envelope(
            {
                "asset_id": "hp_one_sided",
                "asset_type": "HEAT_PUMP_TCL",
                "horizon": 8,
                "thermal_capacitance_kwh_per_c": 10.0,
                "thermal_conductance_kw_per_c": 0.5,
                "cop": 3.0,
                "p_elec_max_kw": 8.0,
                "outdoor_temp_c": [3.0] * 8,
                "t_min_c": 19.5,
                "t_max_c": 22.5,
                "t_initial_c": 21.0,
                "p_initial_kw": 3.0,
                **one_sided,
            }
        )
        res_one = disaggregate_flexibility_dispatch(
            {"ders": [hp_one], "p_agg_kw": [20.0] * 8}
        )
        assert res_one["all_assets_feasible"] is True
        assert res_one["max_constraint_violation"] == 0.0
