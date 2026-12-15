"""Pure unit tests for online conformal calibration (ACI / EnbPI) on PV & load."""

from __future__ import annotations

import math

import pytest

from app.services.calculations.conformal_load_pv import (
    calibrate_online_conformal_load_pv,
    simulate_regime_shift_backtest,
)
from app.services.monitoring.forecast_drift import (
    drift_verdict,
    population_stability_index,
)


def _make_pv_series(n_steps: int = 120) -> dict[str, list[float]]:
    clear_sky: list[float] = []
    point: list[float] = []
    actual: list[float] = []
    for t in range(n_steps):
        hour = t % 24
        if 6 <= hour <= 18:
            solar = 40.0 * math.sin(math.pi * (hour - 6) / 12.0)
            cs = round(max(0.0, solar), 4)
            # Small deterministic cloud error during calibration, larger later
            cloud = 0.85 - 0.08 * math.sin(t * 0.7)
            fc = round(cs * 0.85, 4)
            act = round(max(0.0, min(cs, cs * cloud)), 4)
        else:
            cs = 0.0
            fc = 0.25 if hour == 2 else 0.0  # test nighttime clamping to exact 0.0
            act = 0.0
        clear_sky.append(cs)
        point.append(fc)
        actual.append(act)
    return {
        "actual_kw": actual,
        "point_forecast_kw": point,
        "clear_sky_kw": clear_sky,
    }


def _make_load_series(n_steps: int = 144) -> dict[str, list[float]]:
    point: list[float] = []
    actual: list[float] = []
    for t in range(n_steps):
        hour = t % 24
        base = 55.0 + 20.0 * math.sin(2.0 * math.pi * (hour - 7) / 24.0)
        err = 1.8 * math.sin(t * 1.3) + 0.9 * math.cos(t * 0.5)
        fc = round(max(0.0, base), 4)
        act = round(max(0.0, base + err), 4)
        point.append(fc)
        actual.append(act)
    return {"actual_kw": actual, "point_forecast_kw": point}


def test_pv_nighttime_exact_zero_collapse_and_physics_audit() -> None:
    series = _make_pv_series(120)
    res = calibrate_online_conformal_load_pv(
        {
            "series_kind": "pv",
            **series,
            "alpha": 0.10,
            "calibration_window": 48,
            "enbpi_window": 24,
        },
        psi_fn=population_stability_index,
        verdict_fn=drift_verdict,
    )

    audit = res["physics_audit"]
    assert audit["nighttime_steps_count"] > 0
    assert audit["nighttime_zero_collapse_ok"] is True
    assert audit["clear_sky_ceiling_ok"] is True
    assert audit["non_negative_ok"] is True
    assert audit["quantile_crossings_count"] == 0

    eval_cs = res["clear_sky_kw"]
    assert eval_cs is not None
    for strat_name in ("static_split", "online_aci", "drift_coupled_aci"):
        strat = res["strategies"][strat_name]
        lo = strat["series"]["lower_kw"]
        pt = strat["series"]["point_kw"]
        hi = strat["series"]["upper_kw"]
        for cs, l_v, p_v, u_v in zip(eval_cs, lo, pt, hi, strict=True):
            assert 0.0 <= l_v <= p_v <= u_v <= cs + 1e-12
            if cs <= 1e-12:
                assert l_v == 0.0
                assert p_v == 0.0
                assert u_v == 0.0
        assert strat["metrics"]["quantile_crossings_count"] == 0
        assert strat["metrics"]["inverted_interval_count"] == 0

    assert res["residual_drift_summary"]["verdict"] in ("stable", "warning", "drift")
    assert res["residual_drift_summary"]["reference_count"] > 0
    assert res["residual_drift_summary"]["current_count"] > 0


def test_regime_shift_drift_coupled_aci_beats_static_split_on_post_shift_metrics() -> (
    None
):
    series = _make_load_series(168)
    res = simulate_regime_shift_backtest(
        {
            "series_kind": "load",
            **series,
            "alpha": 0.10,
            "calibration_window": 48,
            "enbpi_window": 24,
            "gamma_base": 0.05,
            "gamma_drift_boost": 0.15,
            "shift_step": 72,
            "variance_multiplier": 3.5,
            "bias_shift_kw": 8.0,
            "imbalance_price_eur_per_kwh": 0.20,
        },
        psi_fn=population_stability_index,
        verdict_fn=drift_verdict,
    )

    static_post = res["post_shift"]["static_split"]
    drift_post = res["post_shift"]["drift_coupled_aci"]

    assert drift_post["post_shift_abs_ace"] < static_post["post_shift_abs_ace"]
    assert drift_post["post_shift_winkler"] < static_post["post_shift_winkler"]
    assert res["post_shift_deltas"]["post_shift_abs_ace_reduction"] > 0.0
    assert res["post_shift_deltas"]["post_shift_winkler_reduction"] > 0.0
    assert res["strategies"]["drift_coupled_aci"]["metrics"]["drift_boost_steps"] > 0
    assert res["physics_audit"]["non_negative_ok"] is True
    assert res["physics_audit"]["quantile_crossings_count"] == 0


def test_load_determinism_and_baseline_delta_keys() -> None:
    series = _make_load_series(96)
    payload = {
        "series_kind": "load",
        **series,
        "alpha": 0.10,
        "calibration_window": 36,
        "enbpi_window": 18,
    }
    first = calibrate_online_conformal_load_pv(payload)
    second = calibrate_online_conformal_load_pv(payload)
    assert first == second

    required_delta_keys = {
        "abs_ace_reduction",
        "winkler_reduction",
        "winkler_reduction_pct",
        "pinaw_delta",
        "max_miss_streak_reduction",
        "conservative_reserve_headroom_kw_delta",
        "imbalance_exposure_eur_delta",
        "imbalance_exposure_saved_eur",
    }
    assert required_delta_keys.issubset(first["deltas"].keys())


def test_validation_rejects_non_finite_negative_and_bad_windows() -> None:
    series = _make_load_series(48)

    with pytest.raises(ValueError, match="must be >= 0.0"):
        bad = list(series["actual_kw"])
        bad[0] = -1.0
        calibrate_online_conformal_load_pv(
            {
                "series_kind": "load",
                "actual_kw": bad,
                "point_forecast_kw": series["point_forecast_kw"],
            }
        )

    with pytest.raises(ValueError, match="must be finite"):
        bad = list(series["point_forecast_kw"])
        bad[5] = float("nan")
        calibrate_online_conformal_load_pv(
            {
                "series_kind": "load",
                "actual_kw": series["actual_kw"],
                "point_forecast_kw": bad,
            }
        )

    with pytest.raises(ValueError, match="calibration_window"):
        calibrate_online_conformal_load_pv(
            {
                "series_kind": "load",
                **series,
                "calibration_window": 48,
            }
        )

    with pytest.raises(ValueError, match="shift_step"):
        simulate_regime_shift_backtest(
            {
                "series_kind": "load",
                **series,
                "calibration_window": 24,
                "shift_step": 44,
            }
        )
