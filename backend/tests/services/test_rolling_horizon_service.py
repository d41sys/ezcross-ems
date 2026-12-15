"""Unit tests for RollingHorizonStudyService helpers, unit conversion guardrails, and schemas."""

from __future__ import annotations

import math
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.models.asset import Asset
from app.models.enums import AssetType
from app.models.simulation import Simulation
from app.schemas.dispatch_studies import (
    IntradayBessConfig,
    IntradayRedispatchRequest,
    RollingBessConfig,
    RollingHorizonStudyRequest,
)
from app.services.rolling_horizon_service import (
    _canonicalize_json_numbers,
    _extract_simulation_series,
    hydrate_bess_for_intraday,
    hydrate_bess_for_rolling,
    rolling_bess_to_intraday_bess,
)


def _fake_asset(
    *,
    asset_type: AssetType,
    capacity_kw: float,
    storage_kwh: float | None = None,
    efficiency: float | None = 0.95,
) -> Asset:
    return cast(
        Asset,
        SimpleNamespace(
            asset_type=asset_type,
            capacity_kw=capacity_kw,
            storage_kwh=storage_kwh,
            efficiency=efficiency,
        ),
    )


def _fake_simulation(
    *,
    sim_id: int = 1,
    dispatch: Any = None,
    forecast_data: Any = None,
    pv_factor: float = 1.0,
) -> Simulation:
    return cast(
        Simulation,
        SimpleNamespace(
            id=sim_id,
            dispatch=dispatch,
            forecast_data=forecast_data,
            pv_factor=pv_factor,
        ),
    )


def test_rolling_bess_to_intraday_bess_converts_fraction_soc_to_kwh() -> None:
    """Guardrail: 0..1 fractional SoC must convert accurately to absolute kWh."""
    rolling = {
        "capacity_kwh": 200.0,
        "max_charge_kw": 50.0,
        "max_discharge_kw": 60.0,
        "min_soc": 0.15,
        "max_soc": 0.85,
        "initial_soc": 0.50,
        "charge_efficiency": 0.94,
        "discharge_efficiency": 0.92,
    }
    intraday = rolling_bess_to_intraday_bess(
        rolling, enforce_cyclic_soc=True, degradation_cost_eur_per_kwh=0.02
    )

    assert intraday["capacity_kwh"] == pytest.approx(200.0)
    assert intraday["max_charge_kw"] == pytest.approx(50.0)
    assert intraday["max_discharge_kw"] == pytest.approx(60.0)
    assert intraday["soc_min_kwh"] == pytest.approx(30.0)
    assert intraday["soc_max_kwh"] == pytest.approx(170.0)
    assert intraday["soc_init_kwh"] == pytest.approx(100.0)
    assert intraday["charge_efficiency"] == pytest.approx(0.94)
    assert intraday["discharge_efficiency"] == pytest.approx(0.92)
    assert intraday["enforce_cyclic_soc"] is True
    assert intraday["degradation_cost_eur_per_kwh"] == pytest.approx(0.02)
    # Fractional keys must not leak into intraday dict
    assert "min_soc" not in intraday
    assert "max_soc" not in intraday
    assert "initial_soc" not in intraday


def test_hydrate_bess_for_rolling_vs_intraday_aggregates_only_batteries() -> None:
    assets = [
        _fake_asset(asset_type=AssetType.SOLAR_PV, capacity_kw=120.0, storage_kwh=None),
        _fake_asset(
            asset_type=AssetType.BATTERY,
            capacity_kw=40.0,
            storage_kwh=100.0,
            efficiency=0.90,
        ),
        _fake_asset(
            asset_type=AssetType.BATTERY,
            capacity_kw=60.0,
            storage_kwh=300.0,
            efficiency=96.0,  # percentage form normalized to 0.96
        ),
    ]

    rolling_bess, rolling_note = hydrate_bess_for_rolling(assets, bess_factor=0.5)
    intraday_bess, intraday_note = hydrate_bess_for_intraday(assets, bess_factor=0.5)

    assert rolling_bess is not None
    assert intraday_bess is not None
    assert rolling_note is not None
    assert intraday_note is not None

    # Total capacity = (100 + 300) * 0.5 = 200 kWh; power = (40 + 60) * 0.5 = 50 kW
    # Weighted efficiency = (100 * 0.90 + 300 * 0.96) / 400 = 0.945
    assert rolling_bess["capacity_kwh"] == pytest.approx(200.0)
    assert rolling_bess["max_charge_kw"] == pytest.approx(50.0)
    assert rolling_bess["charge_efficiency"] == pytest.approx(0.945)
    assert rolling_bess["min_soc"] == pytest.approx(0.1)
    assert rolling_bess["max_soc"] == pytest.approx(0.9)
    assert rolling_bess["initial_soc"] == pytest.approx(0.5)

    # Intraday must express the exact same bounds in kWh
    assert intraday_bess["capacity_kwh"] == pytest.approx(200.0)
    assert intraday_bess["soc_min_kwh"] == pytest.approx(20.0)
    assert intraday_bess["soc_max_kwh"] == pytest.approx(180.0)
    assert intraday_bess["soc_init_kwh"] == pytest.approx(100.0)


def test_extract_simulation_series_refuses_empty_or_none_dispatch() -> None:
    """Never invent zeros when a Simulation has no stored dispatch series."""
    for empty_dispatch in (None, []):
        sim = _fake_simulation(sim_id=7, dispatch=empty_dispatch)
        with pytest.raises(HTTPException) as exc_info:
            _extract_simulation_series(sim)
        assert exc_info.value.status_code == 422
        assert "no stored dispatch" in str(exc_info.value.detail).lower()


def test_extract_simulation_series_computes_net_schedule_and_pv_scaling() -> None:
    sim = _fake_simulation(
        sim_id=12,
        pv_factor=0.8,
        dispatch=[
            {"hour": 0, "grid_import_kw": 12.0, "grid_export_kw": 0.0, "pv_kw": 0.0},
            {"hour": 1, "grid_import_kw": 0.0, "grid_export_kw": 5.5, "pv_kw": 16.0},
        ],
        forecast_data={
            "demand": [12.0, 10.5],
            "pv": [0.0, 20.0],
            "tariffs": {
                "import_prices": [0.22, 0.30],
                "export_prices": [0.08, 0.08],
            },
        },
    )
    committed, demand, pv, imp_prices, exp_prices = _extract_simulation_series(sim)

    assert committed == pytest.approx([12.0, -5.5])
    assert demand == pytest.approx([12.0, 10.5])
    assert pv == pytest.approx([0.0, 16.0])
    assert imp_prices == pytest.approx([0.22, 0.30])
    assert exp_prices == pytest.approx([0.08, 0.08])


def test_schema_guardrails_reject_invalid_soc_extra_fields_and_non_finite() -> None:
    with pytest.raises(ValidationError):
        RollingBessConfig(
            capacity_kwh=100.0,
            max_charge_kw=25.0,
            max_discharge_kw=25.0,
            min_soc=0.8,
            max_soc=0.2,
            initial_soc=0.5,
        )

    with pytest.raises(ValidationError):
        IntradayBessConfig(
            capacity_kwh=100.0,
            max_charge_kw=25.0,
            max_discharge_kw=25.0,
            soc_min_kwh=120.0,
        )

    with pytest.raises(ValidationError):
        IntradayBessConfig(
            capacity_kwh=100.0,
            max_charge_kw=25.0,
            max_discharge_kw=25.0,
            enforce_cyclic_soc=True,
            terminal_soc_min_kwh=50.0,
        )

    with pytest.raises(ValidationError):
        RollingHorizonStudyRequest.model_validate(
            {
                "committed_schedule_kw": [10.0],
                "actual_load_kw": [math.nan],
                "actual_pv_kw": [0.0],
            }
        )

    with pytest.raises(ValidationError):
        IntradayRedispatchRequest.model_validate({"unknown_extra_field": 123})


def test_canonicalize_json_numbers_matches_js_json_stringify_for_integral_floats() -> (
    None
):
    """Integral floats (160.0) must normalize to ints (160) without touching bools or fractions."""
    from app.services.calculations.rolling_horizon_dispatch import build_study_manifest

    py_params = {
        "lookahead_steps": 4,
        "bess": {
            "capacity_kwh": 160.0,
            "max_charge_kw": 50.0,
            "charge_efficiency": 0.95,
            "enabled": True,
        },
        "grid_export_limit_kw": 0.0,
        "steps": [1.0, 2.5, False],
    }
    js_params = {
        "lookahead_steps": 4,
        "bess": {
            "capacity_kwh": 160,
            "max_charge_kw": 50,
            "charge_efficiency": 0.95,
            "enabled": True,
        },
        "grid_export_limit_kw": 0,
        "steps": [1, 2.5, False],
    }

    norm_py = _canonicalize_json_numbers(py_params)
    norm_js = _canonicalize_json_numbers(js_params)
    assert norm_py == norm_js
    assert type(norm_py["bess"]["capacity_kwh"]) is int
    assert type(norm_py["bess"]["enabled"]) is bool
    assert type(norm_py["bess"]["charge_efficiency"]) is float

    m_py = build_study_manifest(
        {
            "site_config": _canonicalize_json_numbers({"cap": 160.0}),
            "dataset_version": "v1",
            "dataset_hash": "a" * 64,
            "algorithm_id": "rolling_horizon_dispatch_v1",
            "algorithm_params": norm_py,
            "baseline_id": "uncontrolled_baseline",
            "seed": 42,
            "horizon_steps": 24,
            "timestep_minutes": 60.0,
        }
    )
    m_js = build_study_manifest(
        {
            "site_config": _canonicalize_json_numbers({"cap": 160}),
            "dataset_version": "v1",
            "dataset_hash": "a" * 64,
            "algorithm_id": "rolling_horizon_dispatch_v1",
            "algorithm_params": norm_js,
            "baseline_id": "uncontrolled_baseline",
            "seed": 42,
            "horizon_steps": 24,
            "timestep_minutes": 60.0,
        }
    )
    assert m_py["site_hash"] == m_js["site_hash"]
    assert m_py["algorithm_params_hash"] == m_js["algorithm_params_hash"]
    assert m_py["study_fingerprint_sha256"] == m_js["study_fingerprint_sha256"]
