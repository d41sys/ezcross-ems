"""Tests for rolling-horizon dispatch engine and reproducible DigiRES study KPIs."""

from __future__ import annotations

import ast
import math
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from app.services.calculations.rolling_horizon_dispatch import (
    build_study_manifest,
    compute_digires_baseline_delta_scorecard,
    run_rolling_horizon_dispatch,
)

_MODULE_PATH = (
    Path(__file__).resolve().parents[3]
    / "app"
    / "services"
    / "calculations"
    / "rolling_horizon_dispatch.py"
)

_FORBIDDEN_STDLIB_IO_MODULES = frozenset(
    {
        "http",
        "os",
        "pathlib",
        "shutil",
        "socket",
        "sqlite3",
        "subprocess",
        "tempfile",
        "urllib",
    }
)


def _build_annual_befo_payload(
    steps: int = 8760,
    *,
    start_day: int = 0,
) -> dict[str, Any]:
    """Build a realistic deterministic Befo zero-export dispatch case."""
    committed_schedule_kw: list[float] = []
    actual_load_kw: list[float] = []
    actual_pv_kw: list[float] = []
    forecast_load_kw: list[float] = []
    forecast_pv_kw: list[float] = []
    imbalance_price: list[float] = []

    for step in range(steps):
        hour_of_day = step % 24
        day_of_year = (start_day + step // 24) % 365

        # Seasonal PV envelope (peaks in summer around day 172)
        seasonal = 0.45 + 0.55 * math.sin(2.0 * math.pi * (day_of_year - 80) / 365.0)
        seasonal = max(0.15, seasonal)

        # Diurnal PV curve (168 kWp Befo-scale array)
        if 6 <= hour_of_day <= 19:
            diurnal = max(0.0, math.sin(math.pi * (hour_of_day - 6) / 13.0))
            pv_forecast = 168.0 * seasonal * diurnal
        else:
            pv_forecast = 0.0

        # Industrial daytime load profile (40-110 kW)
        load_forecast = 45.0 + (
            55.0
            if 7 <= hour_of_day <= 17
            else 10.0 * math.sin(hour_of_day / 3.0) + 10.0
        )

        # Deterministic actual-vs-forecast disturbances (cloud transients + load spikes)
        pv_error = (0.18 * math.sin(step * 0.71)) * pv_forecast
        load_error = 12.0 * math.cos(step * 0.37)

        pv_actual = max(0.0, pv_forecast + pv_error)
        load_actual = max(5.0, load_forecast + load_error)

        # Day-ahead committed net grid schedule (respects zero-export >= 0)
        committed = max(0.0, load_forecast - pv_forecast)

        # Peak evening imbalance price vs off-peak
        price = 220.0 if 17 <= hour_of_day <= 20 else 95.0

        committed_schedule_kw.append(committed)
        actual_load_kw.append(load_actual)
        actual_pv_kw.append(pv_actual)
        forecast_load_kw.append(load_forecast)
        forecast_pv_kw.append(pv_forecast)
        imbalance_price.append(price)

    return {
        "committed_schedule_kw": committed_schedule_kw,
        "actual_load_kw": actual_load_kw,
        "actual_pv_kw": actual_pv_kw,
        "forecast_load_kw": forecast_load_kw,
        "forecast_pv_kw": forecast_pv_kw,
        "timestep_minutes": 60,
        "lookahead_steps": 4,
        "bess": {
            "capacity_kwh": 100.0,
            "max_charge_kw": 50.0,
            "max_discharge_kw": 50.0,
            "min_soc": 0.1,
            "max_soc": 0.9,
            "initial_soc": 0.5,
            "charge_efficiency": 0.95,
            "discharge_efficiency": 0.95,
        },
        "grid_import_limit_kw": 160.0,
        "grid_export_limit_kw": 0.0,
        "imbalance_price_eur_per_mwh": imbalance_price,
        "retail_tariff_eur_per_mwh": 260.0,
        "co2_kg_per_kwh": 0.389,
    }


def test_module_is_pure_stdlib_only_via_ast() -> None:
    """Calculation module must import only pure stdlib modules (no DB/network/I/O)."""
    source = _MODULE_PATH.read_text(encoding="utf-8")
    tree = ast.parse(source)

    imported_roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported_roots.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "Relative imports are disallowed in pure module"
            assert node.module is not None
            imported_roots.add(node.module.split(".")[0])

    for root in imported_roots:
        assert root in sys.stdlib_module_names, f"Non-stdlib import detected: {root}"
        assert root not in _FORBIDDEN_STDLIB_IO_MODULES, (
            f"I/O or network stdlib module forbidden in pure calculation: {root}"
        )


def test_full_8760_step_annual_rolling_horizon_dispatch_invariants() -> None:
    """Full 8,760-step run enforces physics, zero-export, speed, and determinism."""
    payload = _build_annual_befo_payload(steps=8760)

    t0 = time.perf_counter()
    result_a = run_rolling_horizon_dispatch(payload)
    elapsed_s = time.perf_counter() - t0
    result_b = run_rolling_horizon_dispatch(payload)

    # Fast execution and exact determinism
    assert elapsed_s < 1.5, f"8,760-step dispatch too slow: {elapsed_s:.3f}s"
    assert result_a == result_b

    assert result_a["horizon_steps"] == 8760
    assert result_a["timestep_minutes"] == 60.0
    assert result_a["lookahead_steps"] == 4

    series = result_a["series"]
    summary = result_a["summary"]

    expected_series_keys = {
        "net_grid_kw",
        "bess_power_kw",
        "soc",
        "pv_curtailment_kw",
        "deviation_kw",
        "baseline_net_grid_kw",
        "baseline_deviation_kw",
    }
    assert expected_series_keys.issubset(series.keys())
    for key in expected_series_keys:
        assert len(series[key]) == 8760

    # Physical bounds at every single step
    bess = payload["bess"]
    assert summary["soc_violations"] == 0
    assert summary["zero_export_violations"] == 0
    assert summary["import_limit_violations"] == 0

    for t in range(8760):
        soc = series["soc"][t]
        p_bess = series["bess_power_kw"][t]
        p_curt = series["pv_curtailment_kw"][t]
        p_grid = series["net_grid_kw"][t]
        p_base = series["baseline_net_grid_kw"][t]

        assert bess["min_soc"] - 1e-9 <= soc <= bess["max_soc"] + 1e-9
        assert (
            -bess["max_charge_kw"] - 1e-9 <= p_bess <= bess["max_discharge_kw"] + 1e-9
        )
        assert -1e-9 <= p_curt <= payload["actual_pv_kw"][t] + 1e-9
        # Befo hard zero-export limit
        assert p_grid >= -1e-9
        # Power balance identity
        expected_grid = (
            payload["actual_load_kw"][t]
            - (payload["actual_pv_kw"][t] - p_curt)
            - p_bess
        )
        assert p_grid == pytest.approx(expected_grid, abs=1e-9)
        assert series["deviation_kw"][t] == pytest.approx(
            p_grid - payload["committed_schedule_kw"][t], abs=1e-9
        )
        assert p_base == pytest.approx(
            payload["actual_load_kw"][t] - payload["actual_pv_kw"][t], abs=1e-9
        )

    # Confirm baseline actually had export violations that controller prevented
    assert min(series["baseline_net_grid_kw"]) < -10.0

    # Round-trip efficiency energy conservation across all 8,760 steps
    assert summary["bess_energy_balance_error_kwh"] < 1e-9
    expected_delta_e = (
        summary["total_bess_charge_kwh"] * bess["charge_efficiency"]
        - summary["total_bess_discharge_kwh"] / bess["discharge_efficiency"]
    )
    actual_delta_e = (
        summary["final_bess_energy_kwh"] - summary["initial_bess_energy_kwh"]
    )
    assert actual_delta_e == pytest.approx(expected_delta_e, abs=1e-9)

    # Strict deviation and imbalance cost reduction vs uncontrolled baseline
    assert summary["deviation_reduction_pct"] > 0.0
    assert summary["imbalance_cost_eur"] < summary["baseline_imbalance_cost_eur"]
    assert summary["imbalance_cost_delta_eur"] == pytest.approx(
        summary["imbalance_cost_eur"] - summary["baseline_imbalance_cost_eur"],
        abs=1e-9,
    )
    assert summary["imbalance_cost_delta_eur"] < 0.0
    assert summary["self_consumption_pct"] > summary["baseline_self_consumption_pct"]
    assert summary["peak_import_kw"] <= summary["baseline_peak_import_kw"] + 1e-9
    assert summary["co2_kg"] == pytest.approx(
        summary["total_grid_import_kwh"] * payload["co2_kg_per_kwh"], abs=1e-9
    )
    # ADR 0003 separation present in summary
    assert "avoided_cost_eur" in summary
    assert "market_revenue_eur" in summary
    assert summary["market_revenue_eur"] == 0.0


def test_adr_0001_grid_centric_bess_directionality() -> None:
    """Verify ADR 0001: bess_power_kw > 0 is discharge (flex_up), < 0 is charge (flex_down)."""
    payload: dict[str, Any] = {
        # Step 0: load 100 vs committed 60 -> need flex_up (+40 kW discharge)
        # Step 1: load 20, pv 60 (net -40) vs committed 0 -> need flex_down (-40 kW charge)
        "committed_schedule_kw": [60.0, 0.0],
        "actual_load_kw": [100.0, 20.0],
        "actual_pv_kw": [0.0, 60.0],
        "timestep_minutes": 60,
        "lookahead_steps": 1,
        "bess": {
            "capacity_kwh": 200.0,
            "max_charge_kw": 50.0,
            "max_discharge_kw": 50.0,
            "min_soc": 0.1,
            "max_soc": 0.9,
            "initial_soc": 0.5,
            "charge_efficiency": 0.9,
            "discharge_efficiency": 0.9,
        },
    }
    res = run_rolling_horizon_dispatch(payload)
    series = res["series"]

    # Step 0: BESS discharges (+40 kW = flex_up), reducing net grid import from 100 to 60
    assert series["bess_power_kw"][0] == pytest.approx(40.0, abs=1e-9)
    assert series["net_grid_kw"][0] == pytest.approx(60.0, abs=1e-9)
    assert series["soc"][0] == pytest.approx((100.0 - 40.0 / 0.9) / 200.0, abs=1e-9)

    # Step 1: BESS charges (-40 kW = flex_down), increasing net grid from -40 to 0
    assert series["bess_power_kw"][1] == pytest.approx(-40.0, abs=1e-9)
    assert series["net_grid_kw"][1] == pytest.approx(0.0, abs=1e-9)
    expected_e1 = (100.0 - 40.0 / 0.9) + 40.0 * 0.9
    assert series["soc"][1] == pytest.approx(expected_e1 / 200.0, abs=1e-9)
    assert res["summary"]["deviation_reduction_pct"] == pytest.approx(100.0, abs=1e-9)
    assert res["summary"]["bess_energy_balance_error_kwh"] < 1e-9


def test_15_min_mtu_96_step_day_energy_integration() -> None:
    """15-minute MTU (96 steps/day) integrates power * 0.25 h for SoC and costs."""
    steps = 96
    committed = [30.0] * steps
    actual_load = [50.0 if i % 2 == 0 else 10.0 for i in range(steps)]
    actual_pv = [0.0 if i % 2 == 0 else 20.0 for i in range(steps)]

    payload: dict[str, Any] = {
        "committed_schedule_kw": committed,
        "actual_load_kw": actual_load,
        "actual_pv_kw": actual_pv,
        "timestep_minutes": 15,
        "lookahead_steps": 4,
        "bess": {
            "capacity_kwh": 100.0,
            "max_charge_kw": 40.0,
            "max_discharge_kw": 40.0,
            "min_soc": 0.1,
            "max_soc": 0.9,
            "initial_soc": 0.5,
            "charge_efficiency": 0.95,
            "discharge_efficiency": 0.95,
        },
        "imbalance_price_eur_per_mwh": 100.0,
        "retail_tariff_eur_per_mwh": 200.0,
        "co2_kg_per_kwh": 0.25,
    }
    res = run_rolling_horizon_dispatch(payload)
    summary = res["summary"]
    series = res["series"]

    assert res["horizon_steps"] == 96
    assert res["timestep_minutes"] == 15.0
    assert summary["total_load_kwh"] == pytest.approx(sum(actual_load) * 0.25, abs=1e-9)
    assert summary["total_pv_available_kwh"] == pytest.approx(
        sum(actual_pv) * 0.25, abs=1e-9
    )
    # First step discharges 20 kW for 0.25 h = 5 kWh electrical, 5 / 0.95 kWh internal
    assert series["bess_power_kw"][0] == pytest.approx(20.0, abs=1e-9)
    assert series["soc"][0] == pytest.approx(
        (50.0 - (20.0 * 0.25) / 0.95) / 100.0, abs=1e-9
    )
    assert summary["bess_energy_balance_error_kwh"] < 1e-9
    assert summary["soc_violations"] == 0
    assert summary["imbalance_cost_eur"] < summary["baseline_imbalance_cost_eur"]
    # Baseline deviation: |50 - 30| = 20 kW on 48 steps, |-10 - 30| = 40 kW on 48 steps
    expected_base_dev_kwh = (48 * 20.0 + 48 * 40.0) * 0.25
    assert summary["baseline_total_deviation_kwh"] == pytest.approx(
        expected_base_dev_kwh, abs=1e-9
    )
    assert summary["baseline_imbalance_cost_eur"] == pytest.approx(
        expected_base_dev_kwh * (100.0 / 1000.0), abs=1e-9
    )


def test_receding_horizon_lookahead_reserves_soc_for_higher_price_peak() -> None:
    """Lookahead H=4 reserves BESS energy for a high-imbalance-price spike vs H=1."""
    base_payload: dict[str, Any] = {
        "committed_schedule_kw": [20.0, 20.0, 20.0, 20.0],
        "actual_load_kw": [60.0, 20.0, 60.0, 20.0],
        "actual_pv_kw": [0.0, 0.0, 0.0, 0.0],
        "forecast_load_kw": [60.0, 20.0, 60.0, 20.0],
        "forecast_pv_kw": [0.0, 0.0, 0.0, 0.0],
        "timestep_minutes": 60,
        "bess": {
            # Usable energy = (0.5 - 0.1) * 100 = 40 kWh -> only enough for ~1 step of 40 kW!
            "capacity_kwh": 100.0,
            "max_charge_kw": 50.0,
            "max_discharge_kw": 50.0,
            "min_soc": 0.1,
            "max_soc": 0.9,
            "initial_soc": 0.5,
            "charge_efficiency": 1.0,
            "discharge_efficiency": 1.0,
        },
        # Step 2 has 10x higher imbalance penalty than step 0
        "imbalance_price_eur_per_mwh": [50.0, 50.0, 500.0, 50.0],
    }

    myopic = run_rolling_horizon_dispatch({**base_payload, "lookahead_steps": 1})
    receding = run_rolling_horizon_dispatch({**base_payload, "lookahead_steps": 4})

    # Myopic burns all 40 kWh at step 0 (50 EUR/MWh) and pays 500 EUR/MWh at step 2
    assert myopic["series"]["bess_power_kw"][0] == pytest.approx(40.0, abs=1e-9)
    assert myopic["series"]["bess_power_kw"][2] == pytest.approx(0.0, abs=1e-9)

    # Receding horizon saves the 40 kWh for step 2 (500 EUR/MWh)
    assert receding["series"]["bess_power_kw"][0] == pytest.approx(0.0, abs=1e-9)
    assert receding["series"]["bess_power_kw"][2] == pytest.approx(40.0, abs=1e-9)
    assert (
        receding["summary"]["imbalance_cost_eur"]
        < myopic["summary"]["imbalance_cost_eur"]
    )


def test_receding_horizon_lookahead_reserves_charge_headroom_for_high_price_surplus() -> (
    None
):
    """Lookahead reserves charge headroom for higher-priced future surplus."""
    base_payload: dict[str, Any] = {
        "committed_schedule_kw": [0.0, 0.0, 0.0],
        "actual_load_kw": [0.0, 0.0, 0.0],
        "actual_pv_kw": [40.0, 0.0, 40.0],
        "forecast_load_kw": [0.0, 0.0, 0.0],
        "forecast_pv_kw": [40.0, 0.0, 40.0],
        "timestep_minutes": 60,
        "bess": {
            # Headroom = (0.9 - 0.5) * 100 = 40 kWh -> room for 1 surplus step
            "capacity_kwh": 100.0,
            "max_charge_kw": 50.0,
            "max_discharge_kw": 50.0,
            "min_soc": 0.1,
            "max_soc": 0.9,
            "initial_soc": 0.5,
            "charge_efficiency": 1.0,
            "discharge_efficiency": 1.0,
        },
        # Step 0 has 0 imbalance price (no curtailment incentive), step 2 has 400 EUR/MWh
        "imbalance_price_eur_per_mwh": [0.0, 0.0, 400.0],
    }

    myopic = run_rolling_horizon_dispatch({**base_payload, "lookahead_steps": 1})
    receding = run_rolling_horizon_dispatch({**base_payload, "lookahead_steps": 3})

    assert myopic["series"]["bess_power_kw"][0] == pytest.approx(-40.0, abs=1e-9)
    assert receding["series"]["bess_power_kw"][0] == pytest.approx(0.0, abs=1e-9)
    assert receding["series"]["bess_power_kw"][2] == pytest.approx(-40.0, abs=1e-9)
    assert receding["summary"]["imbalance_cost_eur"] == pytest.approx(0.0, abs=1e-9)


def test_zero_export_and_import_limits_without_bess_and_with_curtailment() -> None:
    """Zero-export holds via PV curtailment even with zero BESS capacity."""
    payload: dict[str, Any] = {
        "committed_schedule_kw": [10.0, 10.0, 10.0],
        "actual_load_kw": [20.0, 15.0, 120.0],
        "actual_pv_kw": [80.0, 15.0, 10.0],
        "grid_export_limit_kw": 0.0,
        "grid_import_limit_kw": 100.0,
        "imbalance_price_eur_per_mwh": 100.0,
        "retail_tariff_eur_per_mwh": 250.0,
    }
    res = run_rolling_horizon_dispatch(payload)
    series = res["series"]
    summary = res["summary"]

    # Step 0: load 20, pv 80 -> uncontrolled -60 kW; curtailed 60 kW -> net_grid = 0.0
    assert series["pv_curtailment_kw"][0] == pytest.approx(60.0, abs=1e-9)
    assert series["net_grid_kw"][0] == pytest.approx(0.0, abs=1e-9)
    # Step 1: load 15, pv 15 -> net 0 < committed 10, retail 250 > imbalance 100 -> no wasteful curtailment
    assert series["pv_curtailment_kw"][1] == pytest.approx(0.0, abs=1e-9)
    assert series["net_grid_kw"][1] == pytest.approx(0.0, abs=1e-9)
    # Step 2: load 120, pv 10 -> 110 > import limit 100 with no BESS -> 1 import violation recorded
    assert summary["zero_export_violations"] == 0
    assert summary["import_limit_violations"] == 1
    assert summary["soc_violations"] == 0


def test_import_limit_overrides_lookahead_reservation() -> None:
    """Hard grid import cap forces BESS discharge even when future imbalance price is higher."""
    payload: dict[str, Any] = {
        "committed_schedule_kw": [100.0, 20.0],
        "actual_load_kw": [120.0, 60.0],
        "actual_pv_kw": [0.0, 0.0],
        "lookahead_steps": 2,
        "grid_import_limit_kw": 90.0,
        "bess": {
            "capacity_kwh": 100.0,
            "max_charge_kw": 50.0,
            "max_discharge_kw": 50.0,
            "min_soc": 0.1,
            "max_soc": 0.9,
            "initial_soc": 0.5,
            "charge_efficiency": 1.0,
            "discharge_efficiency": 1.0,
        },
        "imbalance_price_eur_per_mwh": [10.0, 500.0],
    }
    res = run_rolling_horizon_dispatch(payload)
    assert res["series"]["net_grid_kw"][0] == pytest.approx(90.0, abs=1e-9)
    assert res["series"]["bess_power_kw"][0] == pytest.approx(30.0, abs=1e-9)
    assert res["summary"]["import_limit_violations"] == 0


def test_build_study_manifest_key_order_invariance_and_sensitivity() -> None:
    """Canonical manifest hash is invariant to dict key order and sensitive to every field."""
    base_a: dict[str, Any] = {
        "site_config": {
            "site_name": "Befo Factory",
            "country": "NL",
            "assets": {"pv_kwp": 168.0, "bess": {"kwh": 100.0, "kw": 50.0}},
            "zero_export": True,
        },
        "dataset_version": "befo-2025.1",
        "dataset_hash": "a" * 64,
        "algorithm_id": "rolling_horizon_dispatch_v1",
        "algorithm_params": {"lookahead_steps": 4, "min_soc": 0.1, "offset": 0.0},
        "baseline_id": "uncontrolled_no_flex_v1",
        "seed": 42,
        "horizon_steps": 8760,
        "timestep_minutes": 60,
    }
    # Identical content with reversed key insertion orders and -0.0
    base_b: dict[str, Any] = {
        "timestep_minutes": 60.0,
        "horizon_steps": 8760,
        "seed": 42,
        "baseline_id": "uncontrolled_no_flex_v1",
        "algorithm_params": {"offset": -0.0, "min_soc": 0.1, "lookahead_steps": 4},
        "algorithm_id": "rolling_horizon_dispatch_v1",
        "dataset_hash": "a" * 64,
        "dataset_version": "befo-2025.1",
        "site_config": {
            "zero_export": True,
            "assets": {"bess": {"kw": 50.0, "kwh": 100.0}, "pv_kwp": 168.0},
            "country": "NL",
            "site_name": "Befo Factory",
        },
    }

    manifest_a = build_study_manifest(base_a)
    manifest_b = build_study_manifest(base_b)

    assert manifest_a == manifest_b
    assert manifest_a["manifest_version"] == "1.0.0"
    assert len(manifest_a["study_fingerprint_sha256"]) == 64
    assert len(manifest_a["site_hash"]) == 64
    assert len(manifest_a["algorithm_params_hash"]) == 64

    # Supplying precomputed site_hash matching site_config succeeds identically
    direct_site = {k: v for k, v in base_a.items() if k != "site_config"}
    direct_site["site_hash"] = manifest_a["site_hash"]
    assert (
        build_study_manifest(direct_site)["study_fingerprint_sha256"]
        == manifest_a["study_fingerprint_sha256"]
    )

    # Supplying both site_config and matching site_hash succeeds; mismatched raises
    assert (
        build_study_manifest({**base_a, "site_hash": manifest_a["site_hash"]})[
            "study_fingerprint_sha256"
        ]
        == manifest_a["study_fingerprint_sha256"]
    )
    with pytest.raises(ValueError, match="site_hash"):
        build_study_manifest({**base_a, "site_hash": "0" * 64})

    # Every meaningful mutation must produce a distinct fingerprint
    mutations: list[dict[str, Any]] = [
        {**base_a, "seed": 43},
        {**base_a, "dataset_version": "befo-2025.2"},
        {**base_a, "dataset_hash": "b" * 64},
        {**base_a, "algorithm_id": "milp_mpc_v2"},
        {**base_a, "algorithm_params": {"lookahead_steps": 8, "min_soc": 0.1}},
        {**base_a, "baseline_id": "conventional_vpp_v1"},
        {**base_a, "horizon_steps": 35040},
        {**base_a, "timestep_minutes": 15},
        {
            **base_a,
            "site_config": {
                **base_a["site_config"],
                "zero_export": False,
            },
        },
    ]
    fingerprints = {manifest_a["study_fingerprint_sha256"]}
    for mutated in mutations:
        fp = build_study_manifest(mutated)["study_fingerprint_sha256"]
        assert fp not in fingerprints
        fingerprints.add(fp)


def test_digires_scorecard_all_o1_to_o5_targets_and_adr_0003_separation() -> None:
    """Scorecard computes O1-O5 deltas and strictly separates market revenue vs avoided cost."""
    baseline = {
        "payback_time_years": 10.0,
        "market_revenue_eur": 5000.0,
        "avoided_cost_eur": 8000.0,
        "self_consumption_pct": 50.0,
        "self_sufficiency_pct": 40.0,
        "peak_demand_kw": 200.0,
        "grid_import_kwh": 100000.0,
        "co2_kg": 40000.0,
        "curtailment_kwh": 5000.0,
        "imbalance_cost_eur": 3000.0,
    }
    candidate = {
        "payback_time_years": 8.5,  # -15.0% <= -10.0% (O1 met)
        "market_revenue_eur": 6250.0,  # +25.0% >= +20.0% (O1/O4 met)
        "avoided_cost_eur": 9600.0,  # +20.0% (separate stream per ADR 0003)
        "self_consumption_pct": 57.5,  # +15.0% >= +10.0% (O5 met)
        "self_sufficiency_pct": 48.0,  # +20.0%
        "peak_demand_kw": 165.0,  # -17.5% <= -15.0% (O5 met)
        "grid_import_kwh": 88000.0,  # -12.0% <= -10.0% (O5 met)
        "co2_kg": 33000.0,  # -17.5% <= -15.0% (O3 met)
        "curtailment_kwh": 3000.0,  # -40.0%
        "imbalance_cost_eur": 1200.0,  # -60.0%
    }

    scorecard = compute_digires_baseline_delta_scorecard(
        {"candidate": candidate, "baseline": baseline}
    )

    assert scorecard["targets_evaluated_count"] == 6
    assert scorecard["targets_met_count"] == 6
    assert scorecard["all_evaluated_targets_met"] is True

    objectives = scorecard["objectives"]
    assert objectives["payback_time_delta_pct"]["delta_pct"] == pytest.approx(-15.0)
    assert objectives["payback_time_delta_pct"]["met"] is True
    assert objectives["faas_market_revenue_delta_pct"]["delta_pct"] == pytest.approx(
        25.0
    )
    assert objectives["faas_market_revenue_delta_pct"]["met"] is True
    assert objectives["self_consumption_delta_pct"]["delta_pct"] == pytest.approx(15.0)
    assert objectives["peak_demand_delta_pct"]["delta_pct"] == pytest.approx(-17.5)
    assert objectives["grid_import_delta_pct"]["delta_pct"] == pytest.approx(-12.0)
    assert objectives["co2_delta_pct"]["delta_pct"] == pytest.approx(-17.5)

    # ADR 0003: revenue streams explicitly separated
    streams = scorecard["revenue_streams"]
    assert streams["streams_separated"] is True
    assert streams["market_revenue_eur"]["delta_abs"] == pytest.approx(1250.0)
    assert streams["avoided_cost_eur"]["delta_abs"] == pytest.approx(1600.0)

    # Prove ADR 0003: massive avoided_cost_eur does NOT satisfy FaaS market revenue target
    avoided_only_candidate = {
        **candidate,
        "market_revenue_eur": 5000.0,  # 0% market revenue gain
        "avoided_cost_eur": 20000.0,  # +150% bill savings
    }
    adr_check = compute_digires_baseline_delta_scorecard(
        {"candidate": avoided_only_candidate, "baseline": baseline}
    )
    assert adr_check["objectives"]["faas_market_revenue_delta_pct"][
        "delta_pct"
    ] == pytest.approx(0.0)
    assert adr_check["objectives"]["faas_market_revenue_delta_pct"]["met"] is False
    assert adr_check["targets_met_count"] == 5
    assert adr_check["all_evaluated_targets_met"] is False

    # Custom target override
    strict_check = compute_digires_baseline_delta_scorecard(
        {
            "candidate": candidate,
            "baseline": baseline,
            "targets": {"co2_delta_pct": -25.0},
        }
    )
    assert strict_check["objectives"]["co2_delta_pct"]["met"] is False
    assert strict_check["targets_met_count"] == 5


def test_digires_scorecard_handles_zero_baseline_safely() -> None:
    """Zero baseline denominators return delta_pct=None and met=None without ZeroDivisionError."""
    baseline = {
        "payback_time_years": 0.0,
        "market_revenue_eur": 0.0,
        "avoided_cost_eur": 0.0,
        "self_consumption_pct": 50.0,
        "peak_demand_kw": 100.0,
        "grid_import_kwh": 0.0,
        "co2_kg": 1000.0,
    }
    candidate = {
        "payback_time_years": 8.0,
        "market_revenue_eur": 2500.0,
        "avoided_cost_eur": 1200.0,
        "self_consumption_pct": 60.0,  # +20% -> met
        "peak_demand_kw": 80.0,  # -20% -> met
        "grid_import_kwh": 0.0,
        "co2_kg": 900.0,  # -10% -> not met (needs <= -15%)
    }

    scorecard = compute_digires_baseline_delta_scorecard(
        {"candidate": candidate, "baseline": baseline}
    )

    assert scorecard["objectives"]["payback_time_delta_pct"]["delta_pct"] is None
    assert scorecard["objectives"]["payback_time_delta_pct"]["met"] is None
    assert scorecard["objectives"]["faas_market_revenue_delta_pct"]["delta_pct"] is None
    assert scorecard["objectives"]["faas_market_revenue_delta_pct"]["met"] is None
    assert scorecard["objectives"]["grid_import_delta_pct"]["delta_pct"] is None
    assert scorecard["objectives"]["grid_import_delta_pct"]["met"] is None

    assert scorecard["revenue_streams"]["market_revenue_eur"][
        "delta_abs"
    ] == pytest.approx(2500.0)
    assert scorecard["revenue_streams"]["market_revenue_eur"]["delta_pct"] is None
    assert scorecard["revenue_streams"]["avoided_cost_eur"][
        "delta_abs"
    ] == pytest.approx(1200.0)
    assert scorecard["revenue_streams"]["avoided_cost_eur"]["delta_pct"] is None

    assert scorecard["targets_evaluated_count"] == 3
    assert scorecard["targets_met_count"] == 2
    assert scorecard["all_evaluated_targets_met"] is False


def test_dispatch_summary_integrates_with_scorecard_aliases() -> None:
    """Dispatch summary outputs connect directly into the DigiRES baseline-delta scorecard."""
    dispatch_res = run_rolling_horizon_dispatch(
        _build_annual_befo_payload(steps=48, start_day=170)
    )
    s = dispatch_res["summary"]
    candidate_kpis = {
        "self_consumption_pct": s["self_consumption_pct"],
        "peak_import_kw": s["peak_import_kw"],
        "total_grid_import_kwh": s["total_grid_import_kwh"],
        "co2_kg": s["co2_kg"],
        "market_revenue_eur": s["market_revenue_eur"],
        "avoided_cost_eur": s["avoided_cost_eur"],
        "imbalance_cost_eur": s["imbalance_cost_eur"],
    }
    baseline_kpis = {
        "self_consumption_pct": s["baseline_self_consumption_pct"],
        "peak_import_kw": s["baseline_peak_import_kw"],
        "total_grid_import_kwh": s["baseline_grid_import_kwh"],
        "co2_kg": s["baseline_co2_kg"],
        "market_revenue_eur": 0.0,
        "avoided_cost_eur": s["baseline_avoided_cost_eur"],
        "imbalance_cost_eur": s["baseline_imbalance_cost_eur"],
    }
    scorecard = compute_digires_baseline_delta_scorecard(
        {"candidate": candidate_kpis, "baseline": baseline_kpis}
    )
    assert scorecard["metrics"]["imbalance_cost_eur"]["delta_abs"] < 0.0
    assert scorecard["objectives"]["self_consumption_delta_pct"]["delta_pct"] > 0.0


@pytest.mark.parametrize(
    "bad_payload",
    [
        # Empty horizon
        {"committed_schedule_kw": [], "actual_load_kw": [], "actual_pv_kw": []},
        # Mismatched series lengths
        {
            "committed_schedule_kw": [10.0, 20.0],
            "actual_load_kw": [10.0],
            "actual_pv_kw": [0.0, 0.0],
        },
        # Mismatched forecast length
        {
            "committed_schedule_kw": [10.0, 20.0],
            "actual_load_kw": [10.0, 20.0],
            "actual_pv_kw": [0.0, 0.0],
            "forecast_load_kw": [10.0],
        },
        # NaN in series
        {
            "committed_schedule_kw": [float("nan")],
            "actual_load_kw": [10.0],
            "actual_pv_kw": [0.0],
        },
        # Inf in series
        {
            "committed_schedule_kw": [10.0],
            "actual_load_kw": [float("inf")],
            "actual_pv_kw": [0.0],
        },
        # Boolean disguised as number in series
        {
            "committed_schedule_kw": [10.0],
            "actual_load_kw": [True],
            "actual_pv_kw": [0.0],
        },
        # Negative load
        {
            "committed_schedule_kw": [10.0],
            "actual_load_kw": [-1.0],
            "actual_pv_kw": [0.0],
        },
        # Negative PV
        {
            "committed_schedule_kw": [10.0],
            "actual_load_kw": [10.0],
            "actual_pv_kw": [-1.0],
        },
        # Negative BESS capacity
        {
            "committed_schedule_kw": [10.0],
            "actual_load_kw": [10.0],
            "actual_pv_kw": [0.0],
            "bess": {"capacity_kwh": -10.0},
        },
        # Invalid BESS efficiency (> 1)
        {
            "committed_schedule_kw": [10.0],
            "actual_load_kw": [10.0],
            "actual_pv_kw": [0.0],
            "bess": {"capacity_kwh": 10.0, "charge_efficiency": 1.1},
        },
        # Invalid BESS SoC bounds (initial_soc outside [min_soc, max_soc])
        {
            "committed_schedule_kw": [10.0],
            "actual_load_kw": [10.0],
            "actual_pv_kw": [0.0],
            "bess": {
                "capacity_kwh": 10.0,
                "min_soc": 0.2,
                "max_soc": 0.8,
                "initial_soc": 0.95,
            },
        },
        # Non-positive timestep_minutes
        {
            "committed_schedule_kw": [10.0],
            "actual_load_kw": [10.0],
            "actual_pv_kw": [0.0],
            "timestep_minutes": 0,
        },
        # Boolean lookahead_steps
        {
            "committed_schedule_kw": [10.0],
            "actual_load_kw": [10.0],
            "actual_pv_kw": [0.0],
            "lookahead_steps": True,
        },
        # Negative grid export limit
        {
            "committed_schedule_kw": [10.0],
            "actual_load_kw": [10.0],
            "actual_pv_kw": [0.0],
            "grid_export_limit_kw": -5.0,
        },
        # Negative imbalance price
        {
            "committed_schedule_kw": [10.0],
            "actual_load_kw": [10.0],
            "actual_pv_kw": [0.0],
            "imbalance_price_eur_per_mwh": -10.0,
        },
    ],
)
def test_dispatch_defensive_validation(bad_payload: dict[str, Any]) -> None:
    """Invalid dispatch inputs raise ValueError."""
    with pytest.raises(ValueError):
        run_rolling_horizon_dispatch(bad_payload)


@pytest.mark.parametrize(
    "bad_manifest",
    [
        # NaN inside nested site_config
        {
            "site_config": {"pv_kwp": float("nan")},
            "dataset_version": "v1",
            "dataset_hash": "abc",
            "algorithm_id": "rh",
            "baseline_id": "base",
            "seed": 1,
            "horizon_steps": 24,
            "timestep_minutes": 60,
        },
        # Inf inside algorithm_params
        {
            "site_hash": "abc",
            "dataset_version": "v1",
            "dataset_hash": "abc",
            "algorithm_id": "rh",
            "algorithm_params": {"weight": float("inf")},
            "baseline_id": "base",
            "seed": 1,
            "horizon_steps": 24,
            "timestep_minutes": 60,
        },
        # Boolean seed
        {
            "site_hash": "abc",
            "dataset_version": "v1",
            "dataset_hash": "abc",
            "algorithm_id": "rh",
            "baseline_id": "base",
            "seed": True,
            "horizon_steps": 24,
            "timestep_minutes": 60,
        },
        # Zero horizon_steps
        {
            "site_hash": "abc",
            "dataset_version": "v1",
            "dataset_hash": "abc",
            "algorithm_id": "rh",
            "baseline_id": "base",
            "seed": 1,
            "horizon_steps": 0,
            "timestep_minutes": 60,
        },
        # Missing both site_config and site_hash
        {
            "dataset_version": "v1",
            "dataset_hash": "abc",
            "algorithm_id": "rh",
            "baseline_id": "base",
            "seed": 1,
            "horizon_steps": 24,
            "timestep_minutes": 60,
        },
        # Empty dataset_version
        {
            "site_hash": "abc",
            "dataset_version": "   ",
            "dataset_hash": "abc",
            "algorithm_id": "rh",
            "baseline_id": "base",
            "seed": 1,
            "horizon_steps": 24,
            "timestep_minutes": 60,
        },
        # Non-string key inside site_config
        {
            "site_config": {1: "bad_key"},
            "dataset_version": "v1",
            "dataset_hash": "abc",
            "algorithm_id": "rh",
            "baseline_id": "base",
            "seed": 1,
            "horizon_steps": 24,
            "timestep_minutes": 60,
        },
        # Non-JSON-serializable value inside algorithm_params
        {
            "site_hash": "abc",
            "dataset_version": "v1",
            "dataset_hash": "abc",
            "algorithm_id": "rh",
            "algorithm_params": {"bad": object()},
            "baseline_id": "base",
            "seed": 1,
            "horizon_steps": 24,
            "timestep_minutes": 60,
        },
    ],
)
def test_study_manifest_defensive_validation(bad_manifest: dict[str, Any]) -> None:
    """Invalid manifest inputs raise ValueError."""
    with pytest.raises(ValueError):
        build_study_manifest(bad_manifest)


def test_import_side_curtailment_and_zero_load_pv_edge_cases() -> None:
    """Covers economic import-side curtailment and zero-load/zero-PV horizons."""
    # Imbalance penalty (500) > retail tariff (100): rational to curtail excess PV toward committed import
    curt_res = run_rolling_horizon_dispatch(
        {
            "committed_schedule_kw": [20.0],
            "actual_load_kw": [20.0],
            "actual_pv_kw": [10.0],
            "imbalance_price_eur_per_mwh": 500.0,
            "retail_tariff_eur_per_mwh": 100.0,
        }
    )
    assert curt_res["series"]["pv_curtailment_kw"][0] == pytest.approx(10.0, abs=1e-9)
    assert curt_res["series"]["net_grid_kw"][0] == pytest.approx(20.0, abs=1e-9)

    # Zero load and zero PV: no ZeroDivisionError in self-consumption or self-sufficiency
    zero_res = run_rolling_horizon_dispatch(
        {
            "committed_schedule_kw": [0.0, 0.0],
            "actual_load_kw": [0.0, 0.0],
            "actual_pv_kw": [0.0, 0.0],
        }
    )
    assert zero_res["summary"]["self_consumption_pct"] == 0.0
    assert zero_res["summary"]["self_sufficiency_pct"] == 0.0
    assert zero_res["summary"]["deviation_reduction_pct"] == 0.0


def test_scorecard_custom_kpi_and_none_values() -> None:
    """Scorecard preserves custom shared KPIs and ignores None optional entries."""
    sc = compute_digires_baseline_delta_scorecard(
        {
            "candidate": {"co2_kg": None, "custom_kpi": 120.0},
            "baseline": {"co2_kg": 100.0, "custom_kpi": 100.0},
        }
    )
    assert sc["objectives"]["co2_delta_pct"]["met"] is None
    assert sc["metrics"]["custom_kpi"]["delta_pct"] == pytest.approx(20.0)
    assert sc["targets_evaluated_count"] == 0
    assert sc["all_evaluated_targets_met"] is False


@pytest.mark.parametrize(
    "bad_scorecard",
    [
        # NaN in candidate KPI
        {"candidate": {"co2_kg": float("nan")}, "baseline": {"co2_kg": 100.0}},
        # Boolean in baseline KPI
        {"candidate": {"co2_kg": 80.0}, "baseline": {"co2_kg": True}},
        # Unknown target key
        {
            "candidate": {"co2_kg": 80.0},
            "baseline": {"co2_kg": 100.0},
            "targets": {"nonexistent_target_pct": -10.0},
        },
        # Non-finite target override
        {
            "candidate": {"co2_kg": 80.0},
            "baseline": {"co2_kg": 100.0},
            "targets": {"co2_delta_pct": float("-inf")},
        },
        # Missing baseline dict
        {"candidate": {"co2_kg": 80.0}},
    ],
)
def test_scorecard_defensive_validation(bad_scorecard: dict[str, Any]) -> None:
    """Invalid scorecard inputs raise ValueError."""
    with pytest.raises(ValueError):
        compute_digires_baseline_delta_scorecard(bad_scorecard)
