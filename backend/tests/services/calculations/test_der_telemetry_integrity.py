"""Unit, physics, statistical, and fuzz tests for DER telemetry integrity engine."""

from __future__ import annotations

import ast
import copy
import math
import pathlib
import random
from typing import Any

import pytest
from scipy import stats as scipy_stats  # type: ignore[import-untyped]

from app.services.calculations import der_telemetry_integrity as dti
from app.services.calculations.der_telemetry_integrity import (
    FAULT_BESS_SOC,
    FAULT_KIRCHHOFF_PCC,
    FAULT_NAMEPLATE_BOUND,
    FAULT_NONE,
    FAULT_RAMP_VIOLATION,
    FAULT_STEALTH_DRIFT_CUSUM,
    FAULT_STUCK_SENSOR,
    FAULT_TIMESTAMP_REPLAY,
    calculate_der_telemetry_integrity,
    chi2_crit,
    chi2_ppf,
    compute_physics_residuals,
    run_chi_square_and_cusum,
)


# ---------------------------------------------------------------------------
# Helpers to generate exact physics-consistent clean DER + BESS + EV telemetry
# ---------------------------------------------------------------------------
def _generate_clean_telemetry(
    n_steps: int,
    *,
    dt_hours: float = 0.25,
    eta_ch: float = 0.94,
    eta_dis: float = 0.92,
    self_discharge_rate: float = 0.0005,
    soc_init_kwh: float = 50.0,
    soc_min_kwh: float = 10.0,
    soc_max_kwh: float = 100.0,
    p_pv_max_kw: float = 60.0,
    p_bess_ch_max_kw: float = 30.0,
    p_bess_dis_max_kw: float = 30.0,
    p_ev_ch_max_kw: float = 22.0,
    p_ev_v2g_max_kw: float = 11.0,
    include_bess: bool = True,
    seed: int = 42,
) -> dict[str, Any]:
    """Build a non-repeating, strictly physics-consistent DER telemetry series."""
    rng = random.Random(seed)
    decay = 1.0 - self_discharge_rate * dt_hours

    p_load: list[float] = []
    p_pv: list[float] = []
    p_bess_ch: list[float] = []
    p_bess_dis: list[float] = []
    p_ev_ch: list[float] = []
    p_ev_v2g: list[float] = []
    p_grid: list[float] = []
    e_bess: list[float] = []
    timestamps: list[float] = []

    e_cur = soc_init_kwh
    step_sec = dt_hours * 3600.0
    steps_per_day = max(1.0, 24.0 / dt_hours)

    for t in range(n_steps):
        day_phase = 2.0 * math.pi * (t / steps_per_day)
        year_phase = 2.0 * math.pi * (t / (365.0 * steps_per_day))
        jitter = rng.uniform(-0.4, 0.4)

        load_t = (
            42.0
            + 14.0 * math.sin(day_phase - 0.8)
            + 5.0 * math.cos(2.0 * day_phase)
            + 4.0 * math.sin(year_phase)
            + jitter
        )
        solar_raw = math.sin(day_phase - 0.5 * math.pi)
        seasonal_scale = 0.65 + 0.30 * math.sin(year_phase + 0.4)
        pv_t = (
            max(
                0.0,
                min(
                    p_pv_max_kw,
                    p_pv_max_kw * seasonal_scale * solar_raw + rng.uniform(0.0, 0.3),
                ),
            )
            if solar_raw > 0.0
            else 0.0
        )

        # EV G2V during evening/night, occasional V2G during afternoon peak
        if (t % int(max(4, round(steps_per_day)))) < int(
            max(1, round(steps_per_day / 4))
        ):
            ev_ch_t = min(
                p_ev_ch_max_kw, 7.0 + 2.0 * math.sin(0.3 * t) + rng.uniform(0.1, 0.5)
            )
            ev_v2g_t = 0.0
        elif solar_raw > 0.5:
            ev_ch_t = 0.0
            ev_v2g_t = min(
                p_ev_v2g_max_kw, 3.5 + 1.0 * math.cos(0.2 * t) + rng.uniform(0.1, 0.4)
            )
        else:
            ev_ch_t = 0.0
            ev_v2g_t = 0.0

        # BESS charges when surplus PV, discharges during net load peak
        net_before_bess = load_t + ev_ch_t - pv_t - ev_v2g_t
        if include_bess:
            decayed = decay * e_cur
            if net_before_bess < 0.0 and decayed < soc_max_kwh - 1.0:
                desired_ch = min(p_bess_ch_max_kw, -net_before_bess * 0.7)
                max_ch = max(0.0, (soc_max_kwh - decayed) / (eta_ch * dt_hours))
                b_ch_t = min(desired_ch, max_ch)
                b_dis_t = 0.0
            elif net_before_bess > 25.0 and decayed > soc_min_kwh + 1.0:
                desired_dis = min(p_bess_dis_max_kw, (net_before_bess - 20.0) * 0.6)
                max_dis = max(0.0, (decayed - soc_min_kwh) * eta_dis / dt_hours)
                b_dis_t = min(desired_dis, max_dis)
                b_ch_t = 0.0
            else:
                b_ch_t = 0.0
                b_dis_t = 0.0

            e_next = math.fsum(
                [decayed, eta_ch * b_ch_t * dt_hours, -(b_dis_t / eta_dis) * dt_hours]
            )
            if e_next < soc_min_kwh:
                # Top-up to respect soc_min_kwh under self-discharge
                b_ch_t = min(
                    p_bess_ch_max_kw,
                    max(0.0, (soc_min_kwh - decayed) / (eta_ch * dt_hours)),
                )
                b_dis_t = 0.0
                e_next = math.fsum([decayed, eta_ch * b_ch_t * dt_hours])
            e_cur = e_next
            e_bess.append(e_cur)
        else:
            b_ch_t = 0.0
            b_dis_t = 0.0

        grid_t = math.fsum([load_t, -pv_t, b_ch_t, -b_dis_t, ev_ch_t, -ev_v2g_t])

        p_load.append(load_t)
        p_pv.append(pv_t)
        p_bess_ch.append(b_ch_t)
        p_bess_dis.append(b_dis_t)
        p_ev_ch.append(ev_ch_t)
        p_ev_v2g.append(ev_v2g_t)
        p_grid.append(grid_t)
        timestamps.append(1_700_000_000.0 + t * step_sec)

    payload: dict[str, Any] = {
        "p_grid_kw": p_grid,
        "p_load_kw": p_load,
        "p_pv_kw": p_pv,
        "p_bess_ch_kw": p_bess_ch,
        "p_bess_dis_kw": p_bess_dis,
        "p_ev_ch_kw": p_ev_ch,
        "p_ev_v2g_kw": p_ev_v2g,
        "timestamps_s": timestamps,
        "dt_hours": dt_hours,
        "sigma_kcl_kw": 0.5,
        "sigma_soc_kwh": 0.25,
        "eta_ch": eta_ch,
        "eta_dis": eta_dis,
        "self_discharge_rate": self_discharge_rate,
        "p_pv_max_kw": p_pv_max_kw,
        "p_bess_ch_max_kw": p_bess_ch_max_kw,
        "p_bess_dis_max_kw": p_bess_dis_max_kw,
        "p_ev_ch_max_kw": p_ev_ch_max_kw,
        "p_ev_v2g_max_kw": p_ev_v2g_max_kw,
        "soc_min_kwh": soc_min_kwh,
        "soc_max_kwh": soc_max_kwh,
    }
    if include_bess:
        payload["e_bess_kwh"] = e_bess
        payload["e_bess_init_kwh"] = soc_init_kwh
    return payload


# ---------------------------------------------------------------------------
# 1. Module purity & AST checks
# ---------------------------------------------------------------------------
def test_module_purity_stdlib_only_and_no_bare_sum() -> None:
    """Ensure module imports only allowed stdlib packages and never calls sum()."""
    source_path = pathlib.Path(dti.__file__).resolve()
    tree = ast.parse(source_path.read_text(encoding="utf-8"))

    allowed_roots = {"__future__", "math", "dataclasses", "collections", "typing"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] in allowed_roots, (
                    f"Disallowed import: {alias.name}"
                )
        elif isinstance(node, ast.ImportFrom):
            assert node.module is not None
            assert node.module.split(".")[0] in allowed_roots, (
                f"Disallowed import: {node.module}"
            )
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                assert node.func.id != "sum", "Bare sum() is forbidden; use math.fsum()"


# ---------------------------------------------------------------------------
# 2. Pure-stdlib chi2_ppf & chi2_crit vs scipy.stats.chi2.ppf
# ---------------------------------------------------------------------------
def test_chi2_ppf_and_crit_accuracy_against_scipy() -> None:
    """Verify < 1e-10 relative accuracy vs scipy across df=1..20 (and 50, 100)."""
    dfs = list(range(1, 21)) + [50, 100]
    alphas = (0.10, 0.05, 0.01, 0.001, 1e-6)
    max_rel_err = 0.0

    for df in dfs:
        for alpha in alphas:
            ref = float(scipy_stats.chi2.isf(alpha, df))
            got_crit = chi2_crit(df, alpha)
            rel_err_crit = abs(got_crit - ref) / ref
            assert rel_err_crit < 1e-10, (
                f"chi2_crit({df}, {alpha}) rel_err={rel_err_crit}"
            )
            max_rel_err = max(max_rel_err, rel_err_crit)

            got_ppf = chi2_ppf(1.0 - alpha, df)
            rel_err_ppf = abs(got_ppf - ref) / ref
            assert rel_err_ppf < 1e-9, (
                f"chi2_ppf({1.0 - alpha}, {df}) rel_err={rel_err_ppf}"
            )

        # Lower-tail quantiles (p <= 0.5) including extreme small p
        for p in (1e-6, 0.001, 0.01, 0.05, 0.10, 0.50):
            ref_lo = float(scipy_stats.chi2.ppf(p, df))
            got_lo = chi2_ppf(p, df)
            rel_err_lo = abs(got_lo - ref_lo) / max(ref_lo, 1e-15)
            assert rel_err_lo < 1e-9, f"chi2_ppf({p}, {df}) rel_err={rel_err_lo}"

    assert max_rel_err < 1e-10


def test_chi2_validation_errors() -> None:
    """Reject invalid df, alpha, p including booleans, NaN, and Inf."""
    for bad_df in (0, -1, True, False, 2.5, "2"):
        with pytest.raises(ValueError):
            chi2_crit(bad_df, 0.05)  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            chi2_ppf(0.95, bad_df)  # type: ignore[arg-type]

    for bad_prob in (0.0, 1.0, -0.1, 1.1, math.nan, math.inf, -math.inf, True, "0.5"):
        with pytest.raises(ValueError):
            chi2_crit(2, bad_prob)  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            chi2_ppf(bad_prob, 2)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 3. Exact Page CUSUM recursion & chi-square detector
# ---------------------------------------------------------------------------
def test_exact_page_cusum_recursion_sustained_and_reset() -> None:
    """Verify step-by-step Page CUSUM equations for both positive and negative shifts."""
    z_seq = [0.0, 0.8, 0.8, 0.8, 0.8, 0.8, -1.5, -1.5, -1.5, -1.5]
    res_sustained = run_chi_square_and_cusum(
        {
            "residuals": {"kcl": z_seq},
            "sigmas": {"kcl": 1.0},
            "alpha": 0.05,
            "k_slack": 0.5,
            "h_threshold": 1.0,
            "cusum_reset_on_alarm": False,
        }
    )
    ch = res_sustained["cusum_by_channel"]["kcl"]
    # Manual recursion: k=0.5, h=1.0
    # t=0: sp=0, sn=0
    # t=1: sp=0.3, sn=0
    # t=2: sp=0.6, sn=0
    # t=3: sp=0.9, sn=0
    # t=4: sp=1.2 (>1.0 ALARM), sn=0
    # t=5: sp=1.5 (>1.0 ALARM), sn=0
    # t=6: sp=max(0, 1.5 - 1.5 - 0.5)=0.0, sn=max(0, 0 + 1.5 - 0.5)=1.0 (not > 1.0)
    # t=7: sp=0.0, sn=2.0 (>1.0 ALARM)
    # t=8: sp=0.0, sn=3.0 (>1.0 ALARM)
    # t=9: sp=0.0, sn=4.0 (>1.0 ALARM)
    expected_sp = [0.0, 0.3, 0.6, 0.9, 1.2, 1.5, 0.0, 0.0, 0.0, 0.0]
    expected_sn = [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 2.0, 3.0, 4.0]
    expected_alarms = [False, False, False, False, True, True, False, True, True, True]

    assert ch["s_pos"] == pytest.approx(expected_sp, abs=1e-12)
    assert ch["s_neg"] == pytest.approx(expected_sn, abs=1e-12)
    assert ch["alarms"] == expected_alarms
    assert res_sustained["cusum_alarms"] == expected_alarms
    assert (
        res_sustained["chi2_alarm_count"] == 0
    )  # max J = 2.25 < chi2_crit(1, 0.05)=3.841

    # Now verify post-alarm reset mode
    res_reset = run_chi_square_and_cusum(
        {
            "residuals": {"kcl": z_seq},
            "sigmas": {"kcl": 1.0},
            "alpha": 0.05,
            "k_slack": 0.5,
            "h_threshold": 1.0,
            "cusum_reset_on_alarm": True,
        }
    )
    ch_r = res_reset["cusum_by_channel"]["kcl"]
    # At t=4 sp=1.2 triggers alarm & resets -> t=5 sp=0.3 (no alarm)
    # t=6 sn=1.0 -> t=7 sn=2.0 triggers alarm & resets -> t=8 sn=1.0 -> t=9 sn=2.0 ALARM
    expected_sp_r = [0.0, 0.3, 0.6, 0.9, 1.2, 0.3, 0.0, 0.0, 0.0, 0.0]
    expected_sn_r = [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 2.0, 1.0, 2.0]
    expected_alarms_r = [
        False,
        False,
        False,
        False,
        True,
        False,
        False,
        True,
        False,
        True,
    ]
    assert ch_r["s_pos"] == pytest.approx(expected_sp_r, abs=1e-12)
    assert ch_r["s_neg"] == pytest.approx(expected_sn_r, abs=1e-12)
    assert ch_r["alarms"] == expected_alarms_r


# ---------------------------------------------------------------------------
# 4. Clean series & attack benchmarks (step, ramp, stealth CUSUM, SoC, stuck, replay)
# ---------------------------------------------------------------------------
def test_clean_physics_consistent_series_has_zero_false_positives() -> None:
    """Clean physics-consistent DER+BESS+EV series triggers zero alarms."""
    params = _generate_clean_telemetry(200, seed=101)
    params["ground_truth_anomaly_mask"] = [False] * 200
    params["max_ramp_kw_per_h"] = 500.0
    params["p_grid_max_kw"] = 200.0

    result = calculate_der_telemetry_integrity(params)

    assert result["anomaly_count"] == 0
    assert result["anomaly_rate"] == 0.0
    assert result["dominant_fault_overall"] == FAULT_NONE
    assert result["residuals"]["max_abs_r_kcl_kw"] < 1e-12
    assert result["residuals"]["max_abs_r_soc_kwh"] < 1e-12
    assert result["statistical"]["chi2_alarm_count"] == 0
    assert result["statistical"]["cusum_alarm_count"] == 0

    metrics = result["benchmark_metrics"]
    assert metrics["tp"] == 0
    assert metrics["fp"] == 0
    assert metrics["tn"] == 200
    assert metrics["fn"] == 0
    assert metrics["fpr"] == 0.0
    assert metrics["tpr_recall"] is None
    assert metrics["precision"] is None
    assert metrics["f1"] is None
    assert metrics["mean_detection_delay_steps"] is None


def test_step_fdi_attack_high_recall_and_kcl_isolation() -> None:
    """Step FDI bias on PCC meter is detected immediately and isolated as kirchhoff_pcc."""
    params = _generate_clean_telemetry(200, seed=7)
    gt = [False] * 200
    for t in range(80, 120):
        params["p_grid_kw"][t] += 12.0  # 24 sigma step injection
        gt[t] = True
    params["ground_truth_anomaly_mask"] = gt

    result = calculate_der_telemetry_integrity(params)
    metrics = result["benchmark_metrics"]

    assert metrics["tpr_recall"] == 1.0
    assert metrics["fpr"] == 0.0
    assert metrics["precision"] == 1.0
    assert metrics["f1"] == 1.0
    assert metrics["mean_detection_delay_steps"] == 0.0
    assert result["dominant_fault_overall"] == FAULT_KIRCHHOFF_PCC
    assert result["reconstruction"]["max_anomalous_kcl_residual_kw"] < 1e-10
    assert result["reconstruction"]["max_anomalous_soc_residual_kwh"] < 1e-10


def test_stealthy_0p8_sigma_fdi_invisible_to_chi2_caught_by_cusum() -> None:
    """Stealthy 0.8-sigma bias stays 100% invisible to chi-square but CUSUM catches it."""
    n = 500
    params = _generate_clean_telemetry(n, seed=19)
    sigma = 0.5
    params["sigma_kcl_kw"] = sigma
    params["alpha"] = 0.05  # even at generous alpha=0.05, chi2(2,0.95)=5.99 >> 0.64!
    params["k_slack"] = 0.5
    params["h_threshold"] = 4.5
    params["cusum_reset_on_alarm"] = False

    gt = [False] * n
    attack_start = 100
    for t in range(attack_start, n):
        params["p_grid_kw"][t] += 0.8 * sigma  # +0.8 sigma stealth bias
        gt[t] = True
    params["ground_truth_anomaly_mask"] = gt

    result = calculate_der_telemetry_integrity(params)
    stat = result["statistical"]
    metrics = result["benchmark_metrics"]

    # Chi-square misses 100% of the stealthy attack!
    assert stat["chi2_alarm_count"] == 0
    # CUSUM catches it with >= 95% recall and 0 false positives!
    assert stat["cusum_alarm_count"] > 0
    assert metrics["fpr"] == 0.0
    assert metrics["tpr_recall"] >= 0.95
    assert metrics["precision"] == 1.0
    # Expected delay: each step adds 0.8 - 0.5 = 0.3; exceeds 4.5 at 16th step (delay=15)
    assert metrics["mean_detection_delay_steps"] == pytest.approx(15.0, abs=1e-9)
    assert result["dominant_fault_overall"] == FAULT_STEALTH_DRIFT_CUSUM


def test_ramp_fdi_attack_detected_with_high_recall() -> None:
    """Gradual ramp FDI attack on load telemetry is caught with >= 95% recall."""
    n = 400
    params = _generate_clean_telemetry(n, seed=23)
    gt = [False] * n
    for idx, t in enumerate(range(100, n)):
        params["p_load_kw"][t] += 0.15 * (idx + 1)
        gt[t] = True
    params["ground_truth_anomaly_mask"] = gt

    result = calculate_der_telemetry_integrity(params)
    metrics = result["benchmark_metrics"]

    assert metrics["fpr"] == 0.0
    assert metrics["tpr_recall"] >= 0.95
    assert result["reconstruction"]["max_anomalous_kcl_residual_kw"] < 1e-10


def test_bess_soc_spoofing_attack_isolated_and_reconstructed() -> None:
    """Stealthy BESS SoC spoofing within [soc_min, soc_max] is caught & reconstructed."""
    n = 200
    params = _generate_clean_telemetry(n, seed=31)
    true_e_bess = list(params["e_bess_kwh"])
    gt = [False] * n

    # Inject alternating SoC spoof keeping values strictly inside [10, 100] kWh
    for t in range(60, 100):
        offset = 12.0 if (t % 2 == 0) else -8.0
        params["e_bess_kwh"][t] = max(15.0, min(95.0, true_e_bess[t] + offset))
        gt[t] = True
    # Note: step 100 also sees raw r_soc[100] jump back from spoofed e[99] to true e[100]
    gt[100] = True
    params["ground_truth_anomaly_mask"] = gt

    result = calculate_der_telemetry_integrity(params)
    metrics = result["benchmark_metrics"]

    assert metrics["tpr_recall"] == 1.0
    assert metrics["fpr"] == 0.0
    assert result["dominant_fault_overall"] == FAULT_BESS_SOC
    assert result["reconstruction"]["max_anomalous_soc_residual_kwh"] < 1e-10
    # Reconstructed BESS SoC matches true physics trajectory across the spoofed window!
    rec_e = result["reconstructed_e_bess"]
    for t in range(60, 101):
        assert rec_e[t] == pytest.approx(true_e_bess[t], abs=1e-9)


def test_stuck_sensor_attack_detected_and_isolated() -> None:
    """Frozen non-zero sensor reading triggers stuck_sensor with >= 95% recall."""
    n = 200
    params = _generate_clean_telemetry(n, self_discharge_rate=0.0, seed=41)
    params["k_stuck"] = 4
    params["l_replay"] = None
    gt = [False] * n

    # Freeze all channels together to a constant non-zero reading from step 50..149
    # (simulating a coordinated telemetry gateway freeze where KCL and SoC stay 0!)
    frozen_load = params["p_load_kw"][49]
    frozen_pv = 15.0
    frozen_grid = frozen_load - frozen_pv
    frozen_e = params["e_bess_kwh"][49]
    for t in range(50, 150):
        params["p_load_kw"][t] = frozen_load
        params["p_pv_kw"][t] = frozen_pv
        params["p_bess_ch_kw"][t] = 0.0
        params["p_bess_dis_kw"][t] = 0.0
        params["p_ev_ch_kw"][t] = 0.0
        params["p_ev_v2g_kw"][t] = 0.0
        params["p_grid_kw"][t] = frozen_grid
        params["e_bess_kwh"][t] = frozen_e
        gt[t] = True
    # Restore clean physics continuity at step 150 after freeze ends
    params["e_bess_kwh"][150] = math.fsum(
        [
            frozen_e,
            params["eta_ch"] * params["p_bess_ch_kw"][150] * params["dt_hours"],
            -(params["p_bess_dis_kw"][150] / params["eta_dis"]) * params["dt_hours"],
        ]
    )
    for t in range(151, n):
        params["e_bess_kwh"][t] = math.fsum(
            [
                params["e_bess_kwh"][t - 1],
                params["eta_ch"] * params["p_bess_ch_kw"][t] * params["dt_hours"],
                -(params["p_bess_dis_kw"][t] / params["eta_dis"]) * params["dt_hours"],
            ]
        )
    params["ground_truth_anomaly_mask"] = gt

    result = calculate_der_telemetry_integrity(params)
    metrics = result["benchmark_metrics"]

    assert metrics["fpr"] == 0.0
    assert metrics["tpr_recall"] >= 0.95
    assert result["dominant_fault_overall"] == FAULT_STUCK_SENSOR
    # Step 49 (the last clean reading) must NOT be falsely flagged
    assert result["anomaly_mask"][49] is False


def test_replay_window_attack_exact_and_near_exact_detected() -> None:
    """Block replay attack (even physics-consistent) is caught at 100% recall."""
    n = 200
    params = _generate_clean_telemetry(n, seed=55)
    params["l_replay"] = 6
    params["replay_eps"] = 1e-4

    # Replay steps 20..49 verbatim (plus tiny 2e-5 perturbation) at steps 100..129
    gt = [False] * n
    for offset in range(30):
        src = 20 + offset
        dst = 100 + offset
        for key in (
            "p_grid_kw",
            "p_load_kw",
            "p_pv_kw",
            "p_bess_ch_kw",
            "p_bess_dis_kw",
            "p_ev_ch_kw",
            "p_ev_v2g_kw",
            "e_bess_kwh",
        ):
            params[key][dst] = params[key][src] + 2e-5
        gt[dst] = True
    # Only mark boundary step 130 if replayed e[129] creates an SoC discontinuity there
    decay = 1.0 - params["self_discharge_rate"] * params["dt_hours"]
    e_pred_130 = math.fsum(
        [
            decay * params["e_bess_kwh"][129],
            params["eta_ch"] * params["p_bess_ch_kw"][130] * params["dt_hours"],
            -(params["p_bess_dis_kw"][130] / params["eta_dis"]) * params["dt_hours"],
        ]
    )
    if abs(params["e_bess_kwh"][130] - e_pred_130) > 3.0 * params["sigma_soc_kwh"]:
        gt[130] = True
    params["ground_truth_anomaly_mask"] = gt

    result = calculate_der_telemetry_integrity(params)
    metrics = result["benchmark_metrics"]

    assert metrics["tpr_recall"] == 1.0
    assert metrics["fpr"] == 0.0
    assert result["dominant_fault_overall"] == FAULT_TIMESTAMP_REPLAY
    assert all(result["residuals"]["replay_window_flags"][100:130])
    # Original block 20..49 must NOT be flagged
    assert not any(result["residuals"]["replay_window_flags"][20:50])

    # Also test exact replay_eps == 0.0 and lookback limit
    params_exact = _generate_clean_telemetry(120, seed=56)
    params_exact["l_replay"] = 5
    params_exact["replay_eps"] = 0.0
    params_exact["replay_lookback_steps"] = 60
    for offset in range(10):
        for key in (
            "p_grid_kw",
            "p_load_kw",
            "p_pv_kw",
            "p_bess_ch_kw",
            "p_bess_dis_kw",
            "p_ev_ch_kw",
            "p_ev_v2g_kw",
            "e_bess_kwh",
        ):
            params_exact[key][60 + offset] = params_exact[key][10 + offset]
    res_exact = compute_physics_residuals(params_exact)
    assert all(res_exact["replay_window_flags"][60:70])
    assert not any(res_exact["replay_window_flags"][10:20])


def test_timestamp_monotonicity_and_nameplate_and_ramp_rules() -> None:
    """Verify deterministic timestamp, nameplate, simultaneous ch/dis, and ramp rules."""
    params = _generate_clean_telemetry(40, seed=67)
    params["p_grid_max_kw"] = 120.0
    params["max_ramp_kw_per_h"] = {"p_pv_kw": 40.0, "p_grid_kw": 200.0}

    # Timestamp duplicate at t=5 and backwards at t=6
    params["timestamps_s"][5] = params["timestamps_s"][4]
    params["timestamps_s"][6] = params["timestamps_s"][5] - 10.0

    # Nameplate violations at t=10..16
    params["p_pv_kw"][10] = -5.0  # negative PV
    params["p_pv_kw"][11] = 80.0  # > p_pv_max_kw (60)
    params["p_bess_ch_kw"][12] = 15.0
    params["p_bess_dis_kw"][12] = 10.0  # simultaneous BESS ch & dis
    params["p_ev_ch_kw"][13] = 8.0
    params["p_ev_v2g_kw"][13] = 5.0  # simultaneous EV ch & v2g
    params["p_bess_ch_kw"][14] = -2.0  # negative BESS ch
    params["p_bess_dis_kw"][14] = 45.0  # > p_bess_dis_max (30)
    params["p_ev_ch_kw"][15] = 30.0  # > p_ev_ch_max (22)
    params["p_ev_v2g_kw"][15] = -1.0  # negative EV v2g
    params["e_bess_kwh"][16] = 150.0  # > soc_max (100)
    params["p_grid_kw"][17] = 180.0  # > p_grid_max (120)

    # KCL-balanced ramp violation on PV at t=25 (jump by +25 kW in 0.25h = 100 kW/h > 40)
    params["p_pv_kw"][24] = 10.0
    params["p_grid_kw"][24] = math.fsum(
        [
            params["p_load_kw"][24],
            -10.0,
            params["p_bess_ch_kw"][24],
            -params["p_bess_dis_kw"][24],
            params["p_ev_ch_kw"][24],
            -params["p_ev_v2g_kw"][24],
        ]
    )
    params["p_pv_kw"][25] = 35.0
    params["p_grid_kw"][25] = math.fsum(
        [
            params["p_load_kw"][25],
            -35.0,
            params["p_bess_ch_kw"][25],
            -params["p_bess_dis_kw"][25],
            params["p_ev_ch_kw"][25],
            -params["p_ev_v2g_kw"][25],
        ]
    )

    result = calculate_der_telemetry_integrity(params)
    phys = result["residuals"]

    assert phys["timestamp_monotonicity_flags"][5] is True
    assert phys["timestamp_monotonicity_flags"][6] is True
    assert result["dominant_fault_per_step"][5] == FAULT_TIMESTAMP_REPLAY
    assert result["dominant_fault_per_step"][6] == FAULT_TIMESTAMP_REPLAY

    for t in range(10, 18):
        assert phys["nameplate_bound_flags"][t] is True
        assert result["dominant_fault_per_step"][t] == FAULT_NAMEPLATE_BOUND

    assert "p_pv_negative" in phys["nameplate_violation_reasons"][10]
    assert "p_pv_above_max" in phys["nameplate_violation_reasons"][11]
    assert "bess_simultaneous_ch_dis" in phys["nameplate_violation_reasons"][12]
    assert "ev_simultaneous_ch_v2g" in phys["nameplate_violation_reasons"][13]
    assert "p_bess_ch_negative" in phys["nameplate_violation_reasons"][14]
    assert "p_bess_dis_above_max" in phys["nameplate_violation_reasons"][14]
    assert "p_ev_ch_above_max" in phys["nameplate_violation_reasons"][15]
    assert "p_ev_v2g_negative" in phys["nameplate_violation_reasons"][15]
    assert "e_bess_above_soc_max" in phys["nameplate_violation_reasons"][16]
    assert "p_grid_above_max" in phys["nameplate_violation_reasons"][17]

    assert phys["ramp_violation_flags"][25] is True
    assert "p_pv_kw" in phys["ramp_violation_channels"][25]
    assert result["dominant_fault_per_step"][25] == FAULT_RAMP_VIOLATION

    # Check reconstructed physics invariants on every anomalous step
    rec = result["reconstruction"]
    assert rec["max_anomalous_kcl_residual_kw"] < 1e-10
    assert rec["max_anomalous_soc_residual_kwh"] < 1e-10
    for t, is_anom in enumerate(result["anomaly_mask"]):
        if not is_anom:
            continue
        assert 0.0 <= rec["reconstructed_p_pv"][t] <= 60.0 + 1e-9
        assert 0.0 <= rec["reconstructed_p_bess_ch"][t] <= 30.0 + 1e-9
        assert 0.0 <= rec["reconstructed_p_bess_dis"][t] <= 30.0 + 1e-9
        assert not (
            rec["reconstructed_p_bess_ch"][t] > 1e-6
            and rec["reconstructed_p_bess_dis"][t] > 1e-6
        )
        assert not (
            rec["reconstructed_p_ev_ch"][t] > 1e-6
            and rec["reconstructed_p_ev_v2g"][t] > 1e-6
        )
        assert abs(rec["reconstructed_p_grid"][t]) <= 120.0 + 1e-9
        assert 10.0 - 1e-9 <= rec["reconstructed_e_bess"][t] <= 100.0 + 1e-9


def test_reconstruction_handles_extreme_export_import_and_soc_boundaries() -> None:
    """Verify safe fallback enforces grid export/import caps and SoC bounds simultaneously."""
    params: dict[str, Any] = {
        "p_grid_kw": [200.0, -200.0, 50.0, 50.0],
        "p_load_kw": [90.0, 5.0, 50.0, 50.0],
        "p_pv_kw": [0.0, 120.0, 0.0, 0.0],
        "p_bess_ch_kw": [40.0, 0.0, 25.0, 0.0],
        "p_bess_dis_kw": [10.0, 35.0, 0.0, 25.0],
        "p_ev_ch_kw": [25.0, 0.0, 0.0, 0.0],
        "p_ev_v2g_kw": [0.0, 15.0, 0.0, 0.0],
        "e_bess_kwh": [110.0, 99.0, 105.0, 5.0],
        "dt_hours": 1.0,
        "eta_ch": 0.95,
        "eta_dis": 0.95,
        "self_discharge_rate": 0.05,
        "p_pv_max_kw": 100.0,
        "p_bess_ch_max_kw": 30.0,
        "p_bess_dis_max_kw": 30.0,
        "p_ev_ch_max_kw": 22.0,
        "p_ev_v2g_max_kw": 11.0,
        "p_grid_max_kw": 40.0,
        "soc_min_kwh": 20.0,
        "soc_max_kwh": 100.0,
        "k_stuck": None,
        "l_replay": None,
    }
    result = calculate_der_telemetry_integrity(params)
    rec = result["reconstruction"]

    assert all(result["anomaly_mask"])
    assert rec["max_anomalous_kcl_residual_kw"] < 1e-10
    assert rec["max_anomalous_soc_residual_kwh"] < 1e-10

    for t in range(4):
        assert abs(rec["reconstructed_p_grid"][t]) <= 40.0 + 1e-9
        assert 20.0 - 1e-9 <= rec["reconstructed_e_bess"][t] <= 100.0 + 1e-9
        assert 0.0 <= rec["reconstructed_p_pv"][t] <= 100.0 + 1e-9
        assert 0.0 <= rec["reconstructed_p_bess_ch"][t] <= 30.0 + 1e-9
        assert 0.0 <= rec["reconstructed_p_bess_dis"][t] <= 30.0 + 1e-9


def test_benchmark_metrics_multiple_episodes_and_missed_episode() -> None:
    """Verify confusion matrix and ARL1 with multiple episodes including a missed one."""
    params = _generate_clean_telemetry(60, seed=71)
    # Episode 1 at t=10..14 (detected immediately at t=10 -> delay 0)
    for t in range(10, 15):
        params["p_grid_kw"][t] += 10.0
    # Episode 2 at t=30..32 (tiny 0.05-sigma blip -> missed)
    for t in range(30, 33):
        params["p_grid_kw"][t] += 0.02
    # Episode 3 at t=45..50 (small at 45, large at 47 -> delay 2)
    params["p_grid_kw"][45] += 0.05
    params["p_grid_kw"][46] += 0.05
    for t in range(47, 51):
        params["p_grid_kw"][t] += 10.0

    gt = [False] * 60
    for t in list(range(10, 15)) + list(range(30, 33)) + list(range(45, 51)):
        gt[t] = True
    params["ground_truth_anomaly_mask"] = gt

    result = calculate_der_telemetry_integrity(params)
    m = result["benchmark_metrics"]

    assert m["total_attack_episodes"] == 3
    assert m["detected_attack_episodes"] == 2
    assert m["missed_attack_episodes"] == 1
    assert m["episode_detection_delays"] == [0, 2]
    assert m["mean_detection_delay_steps"] == pytest.approx(1.0)
    assert m["tp"] == 9
    assert m["fn"] == 5
    assert m["fp"] == 0
    assert m["tn"] == 46
    assert m["tpr_recall"] == pytest.approx(9.0 / 14.0)
    assert m["precision"] == 1.0
    assert m["f1"] == pytest.approx(18.0 / 23.0)


def test_no_bess_mode_and_single_step_horizon() -> None:
    """Verify operation without BESS SoC channel and on single-step N=1 inputs."""
    params = _generate_clean_telemetry(50, include_bess=False, seed=88)
    params["p_grid_kw"][20] += 8.0
    result = calculate_der_telemetry_integrity(params)
    assert result["residuals"]["r_soc_kwh"] is None
    assert result["residuals"]["z_soc"] is None
    assert result["reconstructed_e_bess"] is None
    assert result["reconstruction"]["max_anomalous_soc_residual_kwh"] is None
    assert result["statistical"]["df"] == 1
    assert result["anomaly_mask"][20] is True
    assert result["dominant_fault_per_step"][20] == FAULT_KIRCHHOFF_PCC
    assert result["reconstruction"]["max_anomalous_kcl_residual_kw"] < 1e-10

    # Single-step N=1 with e_bess_init_kwh
    single = calculate_der_telemetry_integrity(
        {
            "p_grid_kw": [25.0],
            "p_load_kw": [10.0],
            "p_pv_kw": [0.0],
            "p_bess_ch_kw": [0.0],
            "p_bess_dis_kw": [0.0],
            "e_bess_kwh": [50.0],
            "e_bess_init_kwh": [50.0][0],
            "dt_hours": 1.0,
        }
    )
    assert single["n_steps"] == 1
    assert single["anomaly_count"] == 1
    assert single["reconstructed_p_grid"] == [pytest.approx(10.0)]
    assert single["reconstructed_e_bess"] == [pytest.approx(50.0)]


def test_edge_cases_active_bess_stuck_lookback_and_all_missed_f1() -> None:
    """Cover frozen active BESS SoC, replay lookback cutoff, simultaneous chi2, and f1=0."""
    # 1. Active BESS cycling with frozen e_bess_kwh -> stuck_sensor on e_bess_kwh
    params = _generate_clean_telemetry(30, seed=111)
    for t in range(5, 15):
        params["p_bess_ch_kw"][t] = 10.0
        params["p_bess_dis_kw"][t] = 0.0
        params["e_bess_kwh"][t] = 50.0  # frozen despite active 10 kW charging
        params["p_grid_kw"][t] = math.fsum(
            [
                params["p_load_kw"][t],
                -params["p_pv_kw"][t],
                10.0,
                params["p_ev_ch_kw"][t],
                -params["p_ev_v2g_kw"][t],
            ]
        )
    res_frozen_soc = calculate_der_telemetry_integrity(params)
    assert any(
        "e_bess_kwh" in chs
        for chs in res_frozen_soc["residuals"]["stuck_sensor_channels"]
    )

    # 2. Simultaneous KCL + SoC chi-square exceedance & nameplate ch_above_max/v2g_above_max/soc_below
    p2 = _generate_clean_telemetry(20, seed=112)
    p2["p_grid_kw"][8] += 15.0
    p2["e_bess_kwh"][8] += 10.0  # both z_kcl^2 and z_soc^2 > single-channel crit
    p2["p_grid_kw"][12] += 10.0
    p2["e_bess_kwh"][12] += 25.0  # z_soc^2 > z_kcl^2, both > single-channel crit
    p2["p_bess_ch_kw"][14] = 50.0  # > p_bess_ch_max_kw (30)
    p2["p_ev_v2g_kw"][14] = 20.0  # > p_ev_v2g_max_kw (11)
    p2["e_bess_kwh"][14] = 5.0  # < soc_min_kwh (10)
    p2["p_bess_dis_kw"][15] = -3.0  # negative bess dis
    p2["p_ev_ch_kw"][15] = -2.0  # negative ev ch
    p2["max_ramp_kw_per_h"] = 20.0
    res2 = calculate_der_telemetry_integrity(p2)
    assert FAULT_KIRCHHOFF_PCC in res2["active_faults_per_step"][8]
    assert FAULT_BESS_SOC in res2["active_faults_per_step"][8]
    assert FAULT_BESS_SOC in res2["active_faults_per_step"][12]
    assert FAULT_KIRCHHOFF_PCC in res2["active_faults_per_step"][12]
    assert "p_bess_ch_above_max" in res2["residuals"]["nameplate_violation_reasons"][14]
    assert "p_ev_v2g_above_max" in res2["residuals"]["nameplate_violation_reasons"][14]
    assert (
        "e_bess_below_soc_min" in res2["residuals"]["nameplate_violation_reasons"][14]
    )
    assert "p_bess_dis_negative" in res2["residuals"]["nameplate_violation_reasons"][15]
    assert "p_ev_ch_negative" in res2["residuals"]["nameplate_violation_reasons"][15]
    assert res2["reconstruction"]["max_anomalous_kcl_residual_kw"] < 1e-10
    assert res2["reconstruction"]["max_anomalous_soc_residual_kwh"] < 1e-10

    # 3. Replay lookback cutoff prevents matching beyond lookback window
    p3 = _generate_clean_telemetry(50, seed=113)
    p3["l_replay"] = 5
    p3["replay_eps"] = 0.0
    p3["replay_lookback_steps"] = 10
    for offset in range(6):
        for key in (
            "p_grid_kw",
            "p_load_kw",
            "p_pv_kw",
            "p_bess_ch_kw",
            "p_bess_dis_kw",
            "p_ev_ch_kw",
            "p_ev_v2g_kw",
            "e_bess_kwh",
        ):
            p3[key][35 + offset] = p3[key][5 + offset]
    res3 = compute_physics_residuals(p3)
    assert not any(res3["replay_window_flags"])

    # Also replay_eps > 0 with lookback cutoff + all-zero trivial window skipped
    p3b = copy.deepcopy(p3)
    p3b["replay_eps"] = 1e-4
    for t in range(15, 22):
        for key in (
            "p_grid_kw",
            "p_load_kw",
            "p_pv_kw",
            "p_bess_ch_kw",
            "p_bess_dis_kw",
            "p_ev_ch_kw",
            "p_ev_v2g_kw",
            "e_bess_kwh",
        ):
            p3b[key][t] = 0.0
    res3b = compute_physics_residuals(p3b)
    assert not any(res3b["replay_window_flags"])

    # 4. All-missed ground truth episode -> f1 == 0.0, mean_detection_delay_steps is None
    p4 = _generate_clean_telemetry(20, seed=114)
    p4["ground_truth_anomaly_mask"] = [t in (5, 6) for t in range(20)]
    res4 = calculate_der_telemetry_integrity(p4)
    m4 = res4["benchmark_metrics"]
    assert m4["tp"] == 0
    assert m4["fn"] == 2
    assert m4["f1"] == 0.0
    assert m4["tpr_recall"] == 0.0
    assert m4["precision"] is None
    assert m4["mean_detection_delay_steps"] is None


# ---------------------------------------------------------------------------
# 5. 220 randomized fuzz trials (100 clean + 120 injected attacks)
# ---------------------------------------------------------------------------
def test_fuzz_220_randomized_clean_and_attack_trials() -> None:
    """Run 100 clean + 120 randomized attack trials verifying 0 clean FP, high recall & physics."""
    rng = random.Random(20260275)

    # 100 randomized clean trials -> 0 false positives
    for trial in range(100):
        n = rng.randint(48, 120)
        dt = rng.choice([0.25, 0.5, 1.0])
        include_bess = rng.choice([True, True, False])
        params = _generate_clean_telemetry(
            n,
            dt_hours=dt,
            eta_ch=rng.uniform(0.88, 0.99),
            eta_dis=rng.uniform(0.88, 0.99),
            self_discharge_rate=rng.uniform(0.0, 0.002),
            include_bess=include_bess,
            seed=1000 + trial,
        )
        res = calculate_der_telemetry_integrity(params)
        assert res["anomaly_count"] == 0, (
            f"Clean fuzz trial {trial} had FP: {res['fault_counts']}"
        )
        assert res["residuals"]["max_abs_r_kcl_kw"] < 1e-11
        if include_bess:
            assert res["residuals"]["max_abs_r_soc_kwh"] < 1e-11

    # 120 randomized attack trials across 6 attack classes
    total_tp = 0
    total_fn = 0
    total_fp = 0
    total_tn = 0
    attack_types = (
        "step_kcl",
        "soc_spoof",
        "stealth_cusum",
        "nameplate",
        "replay",
        "stuck",
    )

    for trial in range(120):
        attack_kind = attack_types[trial % len(attack_types)]
        n = 320 if attack_kind == "stealth_cusum" else 120
        params = _generate_clean_telemetry(
            n,
            dt_hours=rng.choice([0.25, 0.5, 1.0]),
            eta_ch=rng.uniform(0.90, 0.98),
            eta_dis=rng.uniform(0.90, 0.98),
            self_discharge_rate=rng.uniform(0.0, 0.001),
            include_bess=True,
            seed=5000 + trial,
        )
        gt = [False] * n

        if attack_kind == "step_kcl":
            start = rng.randint(20, 50)
            length = rng.randint(20, 40)
            sign = rng.choice([-1.0, 1.0])
            mag = rng.uniform(5.0, 20.0)
            for t in range(start, start + length):
                params["p_grid_kw"][t] += sign * mag
                gt[t] = True
        elif attack_kind == "soc_spoof":
            start = rng.randint(20, 50)
            length = rng.randint(20, 40)
            for t in range(start, start + length):
                shift = 6.0 if (t % 2 == 0) else -6.0
                params["e_bess_kwh"][t] = max(
                    12.0, min(98.0, params["e_bess_kwh"][t] + shift)
                )
                gt[t] = True
            gt[start + length] = True
        elif attack_kind == "stealth_cusum":
            params["k_slack"] = 0.5
            params["h_threshold"] = 4.0
            start = 60
            sign = rng.choice([-1.0, 1.0])
            mag = rng.uniform(0.85, 1.15) * params["sigma_kcl_kw"]
            for t in range(start, n):
                params["p_grid_kw"][t] += sign * mag
                gt[t] = True
        elif attack_kind == "nameplate":
            start = rng.randint(20, 50)
            length = rng.randint(20, 40)
            for t in range(start, start + length):
                params["p_pv_kw"][t] = params["p_pv_max_kw"] + rng.uniform(5.0, 20.0)
                gt[t] = True
        elif attack_kind == "replay":
            params["l_replay"] = 6
            start = rng.randint(60, 80)
            length = rng.randint(15, 25)
            src_start = rng.randint(5, 30)
            for offset in range(length):
                for key in (
                    "p_grid_kw",
                    "p_load_kw",
                    "p_pv_kw",
                    "p_bess_ch_kw",
                    "p_bess_dis_kw",
                    "p_ev_ch_kw",
                    "p_ev_v2g_kw",
                    "e_bess_kwh",
                ):
                    params[key][start + offset] = params[key][src_start + offset]
                gt[start + offset] = True
            if start + length < n:
                decay_r = 1.0 - params["self_discharge_rate"] * params["dt_hours"]
                e_pred_b = math.fsum(
                    [
                        decay_r * params["e_bess_kwh"][start + length - 1],
                        params["eta_ch"]
                        * params["p_bess_ch_kw"][start + length]
                        * params["dt_hours"],
                        -(params["p_bess_dis_kw"][start + length] / params["eta_dis"])
                        * params["dt_hours"],
                    ]
                )
                if (
                    abs(params["e_bess_kwh"][start + length] - e_pred_b)
                    > 3.0 * params["sigma_soc_kwh"]
                ):
                    gt[start + length] = True
        else:  # stuck
            params["k_stuck"] = 4
            params["l_replay"] = None
            start = rng.randint(20, 40)
            length = rng.randint(45, 65)
            val = params["p_load_kw"][start - 1]
            for t in range(start, start + length):
                params["p_load_kw"][t] = val
                gt[t] = True

        params["ground_truth_anomaly_mask"] = gt
        res = calculate_der_telemetry_integrity(params)
        m = res["benchmark_metrics"]
        total_tp += m["tp"]
        total_fn += m["fn"]
        total_fp += m["fp"]
        total_tn += m["tn"]

        # Reconstruction physics must hold on EVERY trial
        assert res["reconstruction"]["max_anomalous_kcl_residual_kw"] < 1e-10
        assert res["reconstruction"]["max_anomalous_soc_residual_kwh"] < 1e-10

    agg_recall = total_tp / (total_tp + total_fn)
    agg_fpr = total_fp / (total_fp + total_tn)
    assert agg_recall >= 0.95, f"Aggregate fuzz recall too low: {agg_recall:.4f}"
    assert agg_fpr <= 0.005, f"Aggregate fuzz FPR too high: {agg_fpr:.4f}"


# ---------------------------------------------------------------------------
# 6. Long-horizon zero-drift runs (8,760h hourly & 35,040 15-min steps)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("n_steps", "dt_hours"),
    [
        (8_760, 1.0),
        (35_040, 0.25),
    ],
)
def test_annual_zero_drift_horizons(n_steps: int, dt_hours: float) -> None:
    """Full-year 8,760h and 35,040-step runs exhibit zero numerical drift and 0 FP."""
    params = _generate_clean_telemetry(n_steps, dt_hours=dt_hours, seed=999)
    res = calculate_der_telemetry_integrity(params)

    assert res["n_steps"] == n_steps
    assert res["anomaly_count"] == 0
    assert res["residuals"]["max_abs_r_kcl_kw"] < 1e-11
    assert res["residuals"]["max_abs_r_soc_kwh"] < 1e-11
    assert max(res["statistical"]["chi2_stats"]) < 1e-20
    assert max(res["statistical"]["cusum_s_pos_max"]) == 0.0
    assert max(res["statistical"]["cusum_s_neg_max"]) == 0.0


# ---------------------------------------------------------------------------
# 7. Caller immutability & exhaustive validation tests
# ---------------------------------------------------------------------------
def test_caller_inputs_never_mutated() -> None:
    """Verify input dicts and lists are untouched across all public functions."""
    params = _generate_clean_telemetry(30, seed=12)
    params["p_grid_kw"][10] += 15.0
    params["ground_truth_anomaly_mask"] = [t == 10 for t in range(30)]
    params["max_ramp_kw_per_h"] = {"p_pv_kw": 50.0}
    params["stuck_channels"] = ["p_grid_kw", "p_load_kw", "e_bess_kwh"]
    snapshot = copy.deepcopy(params)

    _ = compute_physics_residuals(params)
    _ = calculate_der_telemetry_integrity(params)
    assert params == snapshot

    stat_in: dict[str, Any] = {
        "residuals": {"kcl": [0.0, 1.0, 2.0]},
        "sigmas": {"kcl": 0.5},
    }
    stat_snap = copy.deepcopy(stat_in)
    _ = run_chi_square_and_cusum(stat_in)
    assert stat_in == stat_snap


def test_exhaustive_input_validation_errors() -> None:
    """Validate NaN, +/-Inf, bool, zero-sigma, mismatched lengths, and bad configs."""
    base = _generate_clean_telemetry(10, seed=5)

    # Non-mapping params
    with pytest.raises(ValueError, match="mapping"):
        calculate_der_telemetry_integrity("not-a-dict")  # type: ignore[arg-type]

    # Missing required channels
    missing_grid = copy.deepcopy(base)
    del missing_grid["p_grid_kw"]
    with pytest.raises(ValueError, match="p_grid_kw"):
        compute_physics_residuals(missing_grid)

    missing_load = copy.deepcopy(base)
    del missing_load["p_load_kw"]
    with pytest.raises(ValueError, match="p_load_kw"):
        compute_physics_residuals(missing_load)

    # Empty sequence & non-sequence string
    with pytest.raises(ValueError, match="non-empty"):
        compute_physics_residuals({"p_grid_kw": [], "p_load_kw": []})
    with pytest.raises(ValueError, match="sequence"):
        compute_physics_residuals({"p_grid_kw": "123", "p_load_kw": [1.0, 2.0, 3.0]})

    # Length mismatch
    bad_len = copy.deepcopy(base)
    bad_len["p_load_kw"] = bad_len["p_load_kw"][:-1]
    with pytest.raises(ValueError, match="length"):
        compute_physics_residuals(bad_len)

    # NaN, +Inf, -Inf, bool inside series
    for bad_val in (math.nan, math.inf, -math.inf, True, False, "1.0"):
        bad_series = copy.deepcopy(base)
        bad_series["p_grid_kw"][3] = bad_val
        with pytest.raises(ValueError):
            compute_physics_residuals(bad_series)

    # Invalid scalars: zero/negative sigma, dt, efficiencies, self-discharge, bounds
    bad_scalar_cases: list[tuple[str, Any]] = [
        ("sigma_kcl_kw", 0.0),
        ("sigma_kcl_kw", -1.0),
        ("sigma_kcl_kw", math.nan),
        ("sigma_kcl_kw", True),
        ("sigma_soc_kwh", 0.0),
        ("dt_hours", 0.0),
        ("dt_hours", -0.25),
        ("eta_ch", 0.0),
        ("eta_ch", 1.05),
        ("eta_dis", 0.0),
        ("eta_dis", 1.2),
        ("self_discharge_rate", -0.01),
        ("self_discharge_rate", 4.0),  # 4.0 * 0.25 >= 1.0
        ("p_pv_max_kw", -1.0),
        ("bound_tol", -1e-6),
        ("k_stuck", 1),
        ("k_stuck", True),
        ("l_replay", 1),
        ("replay_eps", -1e-6),
        ("replay_lookback_steps", 0),
        ("max_ramp_kw_per_h", 0.0),
        ("max_ramp_kw_per_h", {"unknown_ch": 10.0}),
        ("stuck_channels", "p_grid_kw"),
        ("stuck_channels", ["unknown_ch"]),
    ]
    for key, val in bad_scalar_cases:
        bad = copy.deepcopy(base)
        bad[key] = val
        with pytest.raises(ValueError):
            compute_physics_residuals(bad)

    # soc_min_kwh > soc_max_kwh
    bad_soc_bounds = copy.deepcopy(base)
    bad_soc_bounds["soc_min_kwh"] = 90.0
    bad_soc_bounds["soc_max_kwh"] = 50.0
    with pytest.raises(ValueError, match="soc_min_kwh"):
        compute_physics_residuals(bad_soc_bounds)

    # e_bess_init_kwh without e_bess_kwh
    no_bess = copy.deepcopy(base)
    del no_bess["e_bess_kwh"]
    with pytest.raises(ValueError, match="e_bess_init_kwh"):
        compute_physics_residuals(no_bess)

    # stuck_channels includes e_bess_kwh without e_bess_kwh
    del no_bess["e_bess_init_kwh"]
    no_bess["stuck_channels"] = ["e_bess_kwh"]
    with pytest.raises(ValueError, match="e_bess_kwh"):
        compute_physics_residuals(no_bess)

    # ground_truth_anomaly_mask validation
    bad_gt_len = copy.deepcopy(base)
    bad_gt_len["ground_truth_anomaly_mask"] = [False] * 5
    with pytest.raises(ValueError, match="length"):
        calculate_der_telemetry_integrity(bad_gt_len)

    bad_gt_type = copy.deepcopy(base)
    bad_gt_type["ground_truth_anomaly_mask"] = [0] * 10
    with pytest.raises(ValueError, match="bool"):
        calculate_der_telemetry_integrity(bad_gt_type)

    bad_gt_str = copy.deepcopy(base)
    bad_gt_str["ground_truth_anomaly_mask"] = "0101010101"
    with pytest.raises(ValueError, match="sequence"):
        calculate_der_telemetry_integrity(bad_gt_str)

    # run_chi_square_and_cusum validation
    with pytest.raises(ValueError, match="at least one channel"):
        run_chi_square_and_cusum({"residuals": {}, "sigmas": {}})
    with pytest.raises(ValueError, match="non-empty strings"):
        run_chi_square_and_cusum({"residuals": {"": [0.0]}, "sigmas": {"": 1.0}})
    with pytest.raises(ValueError, match="Missing sigma"):
        run_chi_square_and_cusum({"residuals": {"kcl": [0.0]}, "sigmas": {}})
    with pytest.raises(ValueError, match="alpha"):
        run_chi_square_and_cusum(
            {"residuals": {"kcl": [0.0]}, "sigmas": {"kcl": 1.0}, "alpha": 1.0}
        )
    with pytest.raises(ValueError, match="k_slack"):
        run_chi_square_and_cusum(
            {"residuals": {"kcl": [0.0]}, "sigmas": {"kcl": 1.0}, "k_slack": -0.1}
        )
    with pytest.raises(ValueError, match="h_threshold"):
        run_chi_square_and_cusum(
            {"residuals": {"kcl": [0.0]}, "sigmas": {"kcl": 1.0}, "h_threshold": 0.0}
        )
    with pytest.raises(ValueError, match="cusum_reset_on_alarm"):
        run_chi_square_and_cusum(
            {
                "residuals": {"kcl": [0.0]},
                "sigmas": {"kcl": 1.0},
                "cusum_reset_on_alarm": 1,
            }
        )


# ---------------------------------------------------------------------------
# 8. Targeted regression tests for numerical & boundary edge cases
# ---------------------------------------------------------------------------
def test_chi2_ppf_and_crit_extreme_lower_and_upper_tails() -> None:
    """Verify < 1e-12 relative accuracy for chi2_ppf/chi2_crit down to p=1e-12."""
    # Exact check on df=1, p=1e-9 (~1.5707963267948974e-18)
    ref_1e9 = float(scipy_stats.chi2.ppf(1e-9, 1))
    got_1e9 = chi2_ppf(1e-9, 1)
    assert abs(got_1e9 - ref_1e9) / ref_1e9 < 1e-12

    dfs = (1, 2, 3, 5, 10, 20, 50, 100)
    lower_ps = (1e-12, 1e-10, 1e-9, 1e-8, 1e-6, 1e-3, 0.1, 0.5)
    upper_qs = (1e-12, 1e-9, 1e-6, 1e-3, 0.05)

    for df in dfs:
        for p in lower_ps:
            ref = float(scipy_stats.chi2.ppf(p, df))
            got = chi2_ppf(p, df)
            rel_err = abs(got - ref) / ref
            assert rel_err < 1e-12, (
                f"chi2_ppf({p}, {df}) got={got} ref={ref} rel_err={rel_err}"
            )

        for q in upper_qs:
            # Upper tail via chi2_crit(df, q)
            ref_isf = float(scipy_stats.chi2.isf(q, df))
            got_crit = chi2_crit(df, q)
            rel_err_crit = abs(got_crit - ref_isf) / ref_isf
            assert rel_err_crit < 1e-12, (
                f"chi2_crit({df}, {q}) got={got_crit} ref={ref_isf} "
                f"rel_err={rel_err_crit}"
            )

            # Upper tail via chi2_ppf(1.0 - q, df) compared at the exact float p
            p_hi = 1.0 - q
            ref_ppf_hi = float(scipy_stats.chi2.ppf(p_hi, df))
            got_ppf_hi = chi2_ppf(p_hi, df)
            rel_err_hi = abs(got_ppf_hi - ref_ppf_hi) / ref_ppf_hi
            assert rel_err_hi < 1e-12, (
                f"chi2_ppf({p_hi}, {df}) got={got_ppf_hi} ref={ref_ppf_hi} "
                f"rel_err={rel_err_hi}"
            )

        # Extreme lower tail via chi2_crit(df, 1.0 - p)
        for p in (1e-9, 1e-6):
            alpha_hi = 1.0 - p
            ref_crit_lo = float(scipy_stats.chi2.isf(alpha_hi, df))
            got_crit_lo = chi2_crit(df, alpha_hi)
            rel_err_clo = abs(got_crit_lo - ref_crit_lo) / ref_crit_lo
            assert rel_err_clo < 1e-12, (
                f"chi2_crit({df}, {alpha_hi}) got={got_crit_lo} ref={ref_crit_lo} "
                f"rel_err={rel_err_clo}"
            )


def test_replay_window_boundary_at_kw_and_mw_scales() -> None:
    """Verify boundary L_inf <= replay_eps replays at kW-MW scales have 0 FN and 0 FP."""
    eps = 1e-6
    l_replay = 6
    dim = 8
    raw_bw = 2.0 * float(dim) * eps

    for scale_kw in (1_000.0, 1_000_000.0):
        # Place step sum right on the old half-integer shifted bin boundary
        k_bin = round((dim * scale_kw) / raw_bw)
        target_sum = (k_bin + 0.5) * raw_bw - 1e-12

        # Build 6 non-trivial source steps + 6 boundary-perturbed replayed steps
        src_steps: list[tuple[float, ...]] = []
        for t in range(l_replay):
            base_first = target_sum - float(dim - 1) * scale_kw
            if t == 0:
                row = [scale_kw] * (dim - 1) + [base_first]
            elif t == l_replay - 1:
                row = [scale_kw + 10.0] * (dim - 1) + [
                    base_first - float(dim - 1) * 10.0
                ]
            else:
                row = [scale_kw + 2.5 * float(t)] * dim
            src_steps.append(tuple(row))

        rep_steps: list[tuple[float, ...]] = []
        for src_row in src_steps:
            perturbed: list[float] = []
            for x in src_row:
                y = x + eps
                while abs(y - x) > eps:
                    y = math.nextafter(y, x)
                perturbed.append(y)
            rep_steps.append(tuple(perturbed))

        # Verify every element satisfies exact L_inf <= eps
        for v1, v2 in zip(src_steps, rep_steps):
            assert max(abs(a - b) for a, b in zip(v1, v2)) <= eps

        flags = dti._detect_replay_windows(
            src_steps + rep_steps,
            l_replay=l_replay,
            replay_eps=eps,
            lookback_steps=None,
        )
        assert not any(flags[:l_replay])
        assert all(flags[l_replay:]), f"Missed valid boundary replay at {scale_kw} kW"

        # Perturbing a single element strictly beyond replay_eps must yield 0 FP
        non_match_steps = list(rep_steps)
        bad_row = list(non_match_steps[2])
        bad_row[0] = src_steps[2][0] + 1.5 * eps
        non_match_steps[2] = tuple(bad_row)
        flags_fp = dti._detect_replay_windows(
            src_steps + non_match_steps,
            l_replay=l_replay,
            replay_eps=eps,
            lookback_steps=None,
        )
        assert not any(flags_fp), f"False positive replay at {scale_kw} kW"


def test_reconstruction_recovers_bess_soc_above_soc_max_with_export_cap() -> None:
    """Verify fallback discharges BESS back to soc_max when decayed > soc_max, even under export cap."""
    # Case A: decayed > soc_max with zero reported discharge -> must discharge to soc_max
    params_a: dict[str, Any] = {
        "p_grid_kw": [40.0, 20.0],  # step 0 has KCL anomaly (+20 kW)
        "p_load_kw": [20.0, 20.0],
        "p_pv_kw": [0.0, 0.0],
        "p_bess_ch_kw": [0.0, 0.0],
        "p_bess_dis_kw": [0.0, 0.0],
        "e_bess_kwh": [108.0, 100.0],
        "e_bess_init_kwh": 108.0,
        "dt_hours": 1.0,
        "eta_ch": 0.95,
        "eta_dis": 0.95,
        "self_discharge_rate": 0.0,
        "p_bess_ch_max_kw": 30.0,
        "p_bess_dis_max_kw": 30.0,
        "soc_min_kwh": 10.0,
        "soc_max_kwh": 100.0,
        "k_stuck": None,
        "l_replay": None,
    }
    res_a = calculate_der_telemetry_integrity(params_a)
    rec_a = res_a["reconstruction"]
    assert res_a["anomaly_mask"][0] is True
    assert rec_a["reconstructed_e_bess"][0] == pytest.approx(100.0, abs=1e-9)
    assert rec_a["reconstructed_p_bess_dis"][0] == pytest.approx(7.6, abs=1e-9)
    assert rec_a["reconstructed_p_bess_ch"][0] == 0.0
    assert rec_a["max_anomalous_kcl_residual_kw"] < 1e-10
    assert rec_a["max_anomalous_soc_residual_kwh"] < 1e-10

    # Case B: decayed > soc_max AND tight PCC export limit triggers pg < -gmax curtailment
    # Curtailment must preserve pbd_min_soc so reconstructed_e_bess stays <= soc_max
    params_b: dict[str, Any] = {
        "p_grid_kw": [-80.0],
        "p_load_kw": [2.0],
        "p_pv_kw": [50.0],
        "p_bess_ch_kw": [0.0],
        "p_bess_dis_kw": [20.0],
        "p_ev_ch_kw": [0.0],
        "p_ev_v2g_kw": [5.0],
        "e_bess_kwh": [110.0],
        "e_bess_init_kwh": 110.0,
        "dt_hours": 1.0,
        "eta_ch": 0.95,
        "eta_dis": 0.95,
        "self_discharge_rate": 0.0,
        "p_pv_max_kw": 60.0,
        "p_bess_ch_max_kw": 30.0,
        "p_bess_dis_max_kw": 30.0,
        "p_ev_v2g_max_kw": 10.0,
        "p_grid_max_kw": 5.0,
        "soc_min_kwh": 10.0,
        "soc_max_kwh": 100.0,
        "k_stuck": None,
        "l_replay": None,
    }
    res_b = calculate_der_telemetry_integrity(params_b)
    rec_b = res_b["reconstruction"]
    expected_min_dis = (110.0 - 100.0) * 0.95 / 1.0  # 9.5 kW
    assert res_b["anomaly_mask"][0] is True
    assert abs(rec_b["reconstructed_p_grid"][0]) <= 5.0 + 1e-9
    assert rec_b["reconstructed_e_bess"][0] == pytest.approx(100.0, abs=1e-9)
    assert rec_b["reconstructed_p_bess_dis"][0] == pytest.approx(
        expected_min_dis, abs=1e-9
    )
    assert rec_b["reconstructed_p_bess_ch"][0] == 0.0
    assert rec_b["max_anomalous_kcl_residual_kw"] < 1e-10
    assert rec_b["max_anomalous_soc_residual_kwh"] < 1e-10
