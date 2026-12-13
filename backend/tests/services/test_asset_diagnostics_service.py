"""Unit tests for Asset Diagnostics schemas and service layer."""

from __future__ import annotations

import math
from typing import Any
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from app.schemas.asset_diagnostics import (
    BessThermalRequest,
    PvIec61724Request,
    SecondLifeModuleInput,
    SecondLifeRacksRequest,
)
from app.services.asset_diagnostics_service import (
    AssetDiagnosticsError,
    run_bess_thermal_diagnostics,
    run_pv_iec61724_diagnostics,
    run_second_life_bess_racks,
)


@pytest.fixture(autouse=True)
async def clean_db() -> None:  # type: ignore[override]
    """No-op override: service unit tests do not require DB truncation."""


@pytest.mark.asyncio
async def test_second_life_racks_bengtsfors_preset_unlocks_capacity_and_kkt_savings() -> (
    None
):
    db = AsyncMock()
    res = await run_second_life_bess_racks(
        db,
        SecondLifeRacksRequest(preset="bengtsfors_3500kwh"),
        user_id=1,
    )

    assert res.is_sample_data is True
    assert res.preset_used == "bengtsfors_3500kwh"
    assert (
        res.binning["binned_usable_capacity_kwh"]
        > res.binning["unsorted_usable_capacity_kwh"]
    )
    assert res.binning["unlocked_capacity_kwh"] > 0.0
    assert res.binning["rejected_module_count"] == 2
    assert (
        res.rack_sharing["total_optimal_ohmic_loss_kwh"]
        <= res.rack_sharing["total_naive_ohmic_loss_kwh"] + 1e-9
    )
    assert res.economics["viable"] is True
    assert res.summary["num_racks"] == 10


@pytest.mark.asyncio
async def test_second_life_racks_strict_min_soh_threshold_rejects_equal_modules() -> (
    None
):
    db = AsyncMock()
    req = SecondLifeRacksRequest(
        modules=[
            SecondLifeModuleInput(
                module_id=f"m-{i}",
                nominal_capacity_kwh=50.0,
                soh=0.60,
                internal_resistance_ohm=0.05,
                nominal_voltage_v=400.0,
            )
            for i in range(4)
        ],
        modules_per_string=2,
        min_soh_threshold=0.60,
    )
    with pytest.raises(AssetDiagnosticsError) as exc_info:
        await run_second_life_bess_racks(db, req, user_id=1)
    assert exc_info.value.status_code == 422


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "preset",
    ["summer_peak_lfp", "hot_continental_nmc", "nordic_winter_lfp"],
)
async def test_bess_thermal_presets_dominate_or_match_baseline_and_return_pareto(
    preset: Any,
) -> None:
    db = AsyncMock()
    req = BessThermalRequest(
        preset=preset,
        chemistry="nmc_622" if preset == "hot_continental_nmc" else "lfp",
        include_setpoint_tradeoff=True,
    )
    res = await run_bess_thermal_diagnostics(db, req, user_id=1)

    assert res.is_sample_data is True
    assert res.preset_used == preset
    assert (
        res.optimized["total_tms_and_deg_cost_eur"]
        <= res.baseline["total_tms_and_deg_cost_eur"] + 1e-6
    )
    assert res.comparison["net_savings_eur"] >= -1e-6
    assert res.setpoint_tradeoff is not None
    assert len(res.setpoint_tradeoff["setpoints"]) == 5
    assert "best_static_setpoint_c" in res.setpoint_tradeoff


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("preset", "expected_diagnosis"),
    [
        ("healthy_clear_sky", "normal"),
        ("soiling_drift", "soiling_drift"),
        ("inverter_clipping", "inverter_clipping"),
        ("string_outage", "string_outage"),
    ],
)
async def test_pv_iec61724_presets_pass_reconciliation_and_diagnose_faults(
    preset: Any,
    expected_diagnosis: str,
) -> None:
    db = AsyncMock()
    res = await run_pv_iec61724_diagnostics(
        db,
        PvIec61724Request(preset=preset),
        user_id=1,
    )

    assert res.is_sample_data is True
    assert res.reconciliation["all_checks_passed"] is True
    assert res.diagnostics["primary_diagnosis"] == expected_diagnosis
    if preset == "inverter_clipping":
        assert res.clipping is not None
        assert res.clipping["clipping_loss_kwh"] > 0.0
        assert res.clipping["clipped_intervals"] >= 1


@pytest.mark.asyncio
async def test_pv_iec61724_custom_ac_energy_defaults_ambient_temp_cleanly() -> None:
    db = AsyncMock()
    poa = [0.0, 250.0, 650.0, 900.0, 600.0, 200.0, 0.0, 0.0]
    ac_kwh = [0.0, 20.0, 51.0, 70.0, 47.0, 16.0, 0.0, 0.0]
    res = await run_pv_iec61724_diagnostics(
        db,
        PvIec61724Request(
            poa_irradiance_w_m2=poa,
            ac_energy_kwh=ac_kwh,
            p0_kwp=100.0,
            dt_hours=1.0,
        ),
        user_id=1,
    )

    assert res.is_sample_data is False
    assert res.reconciliation["all_checks_passed"] is True
    assert res.iec61724["ac_energy_kwh_total"] == pytest.approx(sum(ac_kwh))


def test_request_schemas_forbid_nan_inf_extra_fields_and_booleans() -> None:
    with pytest.raises(ValidationError):
        SecondLifeRacksRequest(min_soh_threshold=math.nan)

    with pytest.raises(ValidationError):
        SecondLifeRacksRequest.model_validate({"unexpected_field": 1})

    with pytest.raises(ValidationError):
        BessThermalRequest(prices_eur_per_mwh=[50.0, math.inf, 60.0, 70.0])

    with pytest.raises(ValidationError):
        BessThermalRequest.model_validate({"dt_hours": True})

    with pytest.raises(ValidationError):
        PvIec61724Request(
            poa_irradiance_w_m2=[100.0, 200.0, 300.0, 400.0],
            ac_power_kw=[10.0, 20.0, 30.0, 40.0],
            ac_energy_kwh=[10.0, 20.0, 30.0, 40.0],
            p0_kwp=50.0,
        )
