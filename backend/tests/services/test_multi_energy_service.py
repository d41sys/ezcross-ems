"""Unit tests for multi_energy_service (unit conversions, baseline deltas, schema validation)."""

from __future__ import annotations

import math
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from app.schemas.multi_energy import (
    DistrictHeatingRequest,
    SectorCouplingRequest,
    ThermalFlexRequest,
)
from app.services.multi_energy_service import (
    evaluate_district_heating,
    evaluate_sector_coupling,
    evaluate_thermal_flex,
    hours_to_seconds,
    kw_or_series_to_w,
    kw_to_w,
    w_to_kw,
)


@pytest.fixture(autouse=True)
async def clean_db() -> None:  # type: ignore[override]
    """No-op override: pure service unit tests do not touch PostgreSQL."""


def test_explicit_unit_conversion_helpers() -> None:
    assert kw_to_w(12.5) == pytest.approx(12_500.0)
    assert w_to_kw(12_500.0) == pytest.approx(12.5)
    assert kw_or_series_to_w(2.0) == pytest.approx(2_000.0)
    assert kw_or_series_to_w([1.0, 2.5, 0.0]) == pytest.approx([1_000.0, 2_500.0, 0.0])
    assert hours_to_seconds(1.0) == pytest.approx(3_600.0)
    assert hours_to_seconds(0.25) == pytest.approx(900.0)


@pytest.mark.asyncio
async def test_thermal_flex_converts_kw_and_dt_hours_to_watts_and_dt_seconds() -> None:
    """Verify kW -> W and dt_hours -> dt_seconds conversions reach 5R1C accurately."""
    db = AsyncMock()
    req = ThermalFlexRequest(
        floor_area_m2=250.0,
        construction_class="heavy",
        t_m_init_c=21.0,
        t_out_c=[2.0] * 24,
        internal_gains_kw=1.5,
        solar_gains_kw=[0.5] * 24,
        dt_hours=0.5,
        comfort_category="II",
        t_heat_set_c=21.0,
        t_cool_set_c=25.0,
        max_heat_kw=15.0,
        max_cool_kw=10.0,
        preset_label="Sample Office Thermal Mass",
    )

    resp = await evaluate_thermal_flex(db=db, request=req, user_id=1)

    assert resp.data_source == "sample_preset"
    assert resp.is_sample is True
    assert resp.unit_conversions["dt_hours"] == pytest.approx(0.5)
    assert resp.unit_conversions["dt_seconds"] == pytest.approx(1_800.0)
    assert resp.unit_conversions["max_heat_kw"] == pytest.approx(15.0)
    assert resp.unit_conversions["max_heat_w"] == pytest.approx(15_000.0)
    assert resp.unit_conversions["max_cool_kw"] == pytest.approx(10.0)
    assert resp.unit_conversions["max_cool_w"] == pytest.approx(10_000.0)
    assert resp.thermal_flexibility["max_heat_w"] == pytest.approx(15_000.0)
    assert resp.thermal_flexibility["dt_seconds"] == pytest.approx(1_800.0)
    assert resp.baseline_delta.energy_balance_reconciled is True
    assert resp.baseline_delta.preheat_shift_kwh_th > 0.0
    assert resp.baseline_delta.coasting_hours > 0.0
    assert resp.series is not None
    # Verify HVAC series was converted back from W -> kW (never exceeding max_heat_kw)
    assert max(resp.series.hvac_power_kw) <= req.max_heat_kw + 1e-6
    assert max(resp.series.hvac_power_kw) > 0.1


@pytest.mark.asyncio
async def test_thermal_flex_kw_scaling_sanity_not_1000x_underpowered() -> None:
    """Confirm 10 kW max_heat_kw heats a 200 m^2 building at 2 °C outdoor to 100% comfort."""
    db = AsyncMock()
    req = ThermalFlexRequest(
        floor_area_m2=200.0,
        construction_class="medium",
        t_m_init_c=21.0,
        t_out_c=[2.0] * 12,
        dt_hours=1.0,
        t_heat_set_c=21.0,
        t_cool_set_c=25.0,
        max_heat_kw=10.0,
    )
    resp = await evaluate_thermal_flex(db=db, request=req, user_id=1)
    # If kW had mistakenly been passed as W (10 W instead of 10,000 W), indoor temp would collapse
    assert resp.baseline_delta.comfort_compliance_pct == pytest.approx(100.0)
    assert resp.baseline_delta.baseline_heating_kwh_th > 10.0


@pytest.mark.asyncio
async def test_sector_coupling_computes_uncoupled_vs_coupled_baseline_delta() -> None:
    db = AsyncMock()
    req = SectorCouplingRequest(
        horizon_steps=24,
        dt_hours=1.0,
        base_electric_load_kw=40.0,
        thermal_demand_kw=60.0,
        pv_generation_kw=[
            0.0,
            0.0,
            0.0,
            0.0,
            0.0,
            0.0,
            5.0,
            15.0,
            30.0,
            50.0,
            65.0,
            75.0,
            80.0,
            75.0,
            60.0,
            45.0,
            25.0,
            10.0,
            2.0,
            0.0,
            0.0,
            0.0,
            0.0,
            0.0,
        ],
        bess={
            "capacity_kwh": 200.0,
            "max_charge_kw": 50.0,
            "max_discharge_kw": 50.0,
            "initial_soc": 0.5,
            "dispatch_kw": 0.0,
        },
        heat_pump={
            "rated_thermal_kw": 80.0,
            "source_temp_c": 4.0,
            "sink_temp_c": 45.0,
        },
        thermal_storage={
            "volume_liters": 5_000.0,
            "temp_min_c": 35.0,
            "temp_max_c": 75.0,
            "initial_temp_c": 55.0,
            "max_charge_kw": 60.0,
            "max_discharge_kw": 60.0,
        },
        chp={
            "rated_electric_kw": 30.0,
            "eta_el": 0.35,
            "eta_th": 0.50,
            "dispatch_electric_kw": 18.0,  # scalar expanded by service
        },
        p2x={
            "rated_electric_kw": 40.0,
            "eta_el_to_h2": 0.65,
            "h2_storage_capacity_kg": 50.0,
            "electric_input_request_kw": 15.0,  # scalar expanded by service
            "h2_demand_kg": 0.2,  # scalar expanded by service
        },
    )

    resp = await evaluate_sector_coupling(db=db, request=req, user_id=1)

    assert resp.data_source == "user_input"
    assert resp.is_sample is False
    assert set(resp.active_subsystems) == {
        "bess",
        "heat_pump",
        "thermal_storage",
        "chp",
        "p2x",
    }
    assert resp.baseline_delta.energy_conserved is True
    assert resp.baseline_delta.uncoupled_thermal_deficit_kwh == pytest.approx(
        60.0 * 24.0
    )
    assert (
        resp.baseline_delta.coupled_thermal_deficit_kwh
        < resp.baseline_delta.uncoupled_thermal_deficit_kwh
    )
    assert resp.baseline_delta.thermal_served_gain_kwh > 0.0
    assert resp.baseline_delta.peak_flex_up_kw > 0.0
    assert resp.baseline_delta.peak_flex_down_kw > 0.0
    assert resp.baseline_delta.total_flex_up_kwh > 0.0
    assert resp.baseline_delta.total_flex_down_kwh > 0.0
    assert resp.baseline_delta.grid_import_delta_kwh == pytest.approx(
        resp.baseline_delta.coupled_grid_import_kwh
        - resp.baseline_delta.uncoupled_grid_import_kwh
    )


@pytest.mark.asyncio
async def test_district_heating_5gdhc_and_4gdh_vs_3gdh_baseline_delta() -> None:
    db = AsyncMock()
    base_kwargs = {
        "nodes": [
            {"id": "plant", "type": "source"},
            {"id": "j1", "type": "junction"},
            {"id": "sub_a", "type": "substation"},
            {"id": "sub_b", "type": "substation"},
        ],
        "segments": [
            {
                "id": "trunk",
                "from_node": "plant",
                "to_node": "j1",
                "length_m": 400.0,
                "inner_diameter_m": 0.15,
            },
            {
                "id": "branch_a",
                "from_node": "j1",
                "to_node": "sub_a",
                "length_m": 250.0,
                "inner_diameter_m": 0.10,
            },
            {
                "id": "branch_b",
                "from_node": "j1",
                "to_node": "sub_b",
                "length_m": 200.0,
                "inner_diameter_m": 0.10,
            },
        ],
        "substation_demands_kw": {
            "sub_a": [120.0] * 24,
            "sub_b": [90.0] * 24,
        },
        "ground_temp_c": 10.0,
        "compare_3gdh_baseline": True,
        "baseline_supply_temp_c": 80.0,
        "baseline_return_temp_c": 50.0,
    }

    resp_4gdh = await evaluate_district_heating(
        db=db,
        request=DistrictHeatingRequest(
            **base_kwargs,
            supply_temp_c=55.0,
            return_temp_c=30.0,
        ),
        user_id=1,
    )
    resp_5gdhc = await evaluate_district_heating(
        db=db,
        request=DistrictHeatingRequest(
            **base_kwargs,
            supply_temp_c=25.0,
            return_temp_c=15.0,
        ),
        user_id=1,
    )

    assert resp_4gdh.energy_reconciled is True
    assert resp_4gdh.baseline_delta.network_generation == "4GDH"
    assert resp_4gdh.baseline_delta.baseline_generation == "3GDH"
    assert resp_4gdh.baseline_delta.heat_loss_reduction_kwh > 0.0
    assert resp_4gdh.baseline_delta.heat_loss_reduction_pct > 25.0
    assert resp_4gdh.baseline_delta.thermal_efficiency_delta_pct > 0.0

    assert resp_5gdhc.energy_reconciled is True
    assert resp_5gdhc.baseline_delta.network_generation == "5GDHC"
    assert (
        resp_5gdhc.baseline_delta.candidate_heat_loss_kwh
        < resp_4gdh.baseline_delta.candidate_heat_loss_kwh
    )
    assert (
        resp_5gdhc.baseline_delta.heat_loss_reduction_pct
        > resp_4gdh.baseline_delta.heat_loss_reduction_pct
    )


def test_schemas_forbid_extra_fields_and_non_finite_values() -> None:
    with pytest.raises(ValidationError):
        ThermalFlexRequest(
            floor_area_m2=100.0,
            t_out_c=[5.0],
            unknown_field=123,  # type: ignore[call-arg]
        )

    with pytest.raises(ValidationError):
        ThermalFlexRequest(
            floor_area_m2=math.nan,
            t_out_c=[5.0],
        )

    with pytest.raises(ValidationError):
        SectorCouplingRequest(
            horizon_steps=4,
            dt_hours=math.inf,
        )

    with pytest.raises(ValidationError):
        DistrictHeatingRequest(
            nodes=[
                {"id": "s", "type": "source"},
                {"id": "b", "type": "substation"},
            ],
            segments=[
                {
                    "id": "p1",
                    "from_node": "s",
                    "to_node": "b",
                    "length_m": 100.0,
                    "inner_diameter_m": 0.1,
                }
            ],
            substation_demands_kw={"b": [50.0]},
            compare_3gdh_baseline=True,
            baseline_supply_temp_c=40.0,
            baseline_return_temp_c=50.0,
        )
