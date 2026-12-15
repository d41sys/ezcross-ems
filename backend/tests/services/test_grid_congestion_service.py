"""Unit tests for GridCongestionService orchestration and baseline-delta calculations."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.schemas.grid_congestion import (
    CablePoolingStudyRequest,
    FeederHostingStudyRequest,
    GopacsAtr85StudyRequest,
)
from app.services.grid_congestion_service import GridCongestionService


@pytest.fixture(autouse=True)
async def clean_db() -> None:  # type: ignore[override]
    """No-op override: service unit tests mock DB calls and run purely in memory."""


def _sample_feeder_request(
    *, volt_var_enabled: bool = True
) -> FeederHostingStudyRequest:
    return FeederHostingStudyRequest(
        feeder={
            "v_nom_kv": 0.4,
            "v_slack_pu": 1.02,
            "v_min_pu": 0.90,
            "v_max_pu": 1.10,
            "s_rated_kva": 400.0,
            "buses": [
                {"id": "SUB", "is_slack": True},
                {"id": "B1", "p_load_kw": 12.0, "q_load_kvar": 3.0},
                {"id": "B2", "p_load_kw": 10.0, "q_load_kvar": 2.5},
                {"id": "B3", "p_load_kw": 8.0, "q_load_kvar": 2.0},
            ],
            "branches": [
                {
                    "id": "L1",
                    "from_bus": "SUB",
                    "to_bus": "B1",
                    "r_ohm_per_km": 0.206,
                    "x_ohm_per_km": 0.080,
                    "length_km": 0.18,
                    "i_max_a": 270.0,
                },
                {
                    "id": "L2",
                    "from_bus": "B1",
                    "to_bus": "B2",
                    "r_ohm_per_km": 0.320,
                    "x_ohm_per_km": 0.082,
                    "length_km": 0.22,
                    "i_max_a": 210.0,
                },
                {
                    "id": "L3",
                    "from_bus": "B2",
                    "to_bus": "B3",
                    "r_ohm_per_km": 0.320,
                    "x_ohm_per_km": 0.082,
                    "length_km": 0.24,
                    "i_max_a": 190.0,
                },
            ],
        },
        profiles={
            "bus_loads_kw": {
                "B1": [15.0, 12.0, 10.0, 12.0, 22.0, 28.0],
                "B2": [12.0, 10.0, 8.0, 10.0, 18.0, 24.0],
                "B3": [10.0, 8.0, 6.0, 8.0, 15.0, 20.0],
            },
            "bus_pv_kw": {
                "B1": [0.0, 25.0, 55.0, 45.0, 10.0, 0.0],
                "B2": [0.0, 30.0, 65.0, 50.0, 12.0, 0.0],
                "B3": [0.0, 35.0, 80.0, 60.0, 15.0, 0.0],
            },
        },
        dt_hours=1.0,
        volt_var_enabled=volt_var_enabled,
        ev_power_factor=0.98,
        include_timeseries=True,
    )


def _sample_gopacs_request() -> GopacsAtr85StudyRequest:
    return GopacsAtr85StudyRequest(
        congested_zone_id="NL-LV-EAST",
        mtu_hours=0.25,
        max_spread_eur_per_mwh=80.0,
        art13_compensation_eur_per_mwh=140.0,
        timestep_hours=1.0,
        non_firm_hour_budget_fraction=0.15,
        idcons_mtus=[
            {
                "mtu_id": "12:00",
                "congestion_direction": "over_injection",
                "required_relief_mw": 4.0,
                "orders": [
                    {
                        "order_id": "IN-B1",
                        "zone_id": "NL-LV-EAST",
                        "side": "buy",
                        "volume_mw": 2.5,
                        "price_eur_per_mwh": 35.0,
                    },
                    {
                        "order_id": "IN-B2",
                        "zone_id": "NL-LV-EAST",
                        "side": "buy",
                        "volume_mw": 1.5,
                        "price_eur_per_mwh": 25.0,
                    },
                    {
                        "order_id": "OUT-S1",
                        "zone_id": "NL-NORTH",
                        "side": "sell",
                        "volume_mw": 5.0,
                        "price_eur_per_mwh": 55.0,
                    },
                ],
            },
            {
                "mtu_id": "12:15",
                "congestion_direction": "over_injection",
                "required_relief_mw": 4.0,
                "orders": [
                    {
                        "order_id": "IN-B3",
                        "zone_id": "NL-LV-EAST",
                        "side": "buy",
                        "volume_mw": 2.0,
                        "price_eur_per_mwh": 30.0,
                    },
                    {
                        "order_id": "OUT-S2",
                        "zone_id": "NL-WEST",
                        "side": "sell",
                        "volume_mw": 3.0,
                        "price_eur_per_mwh": 60.0,
                    },
                ],
            },
        ],
        flexible_connections=[
            {
                "site_id": "SOLAR-PARK-A",
                "baseline_net_kw": [
                    0.0,
                    0.0,
                    0.0,
                    0.0,
                    -200.0,
                    -500.0,
                    -900.0,
                    -1000.0,
                    -950.0,
                    -600.0,
                    -250.0,
                    0.0,
                    0.0,
                    0.0,
                    0.0,
                    0.0,
                    0.0,
                    0.0,
                    0.0,
                    0.0,
                ],
                "p_export_limit_kw": [
                    1000.0,
                    1000.0,
                    1000.0,
                    1000.0,
                    1000.0,
                    1000.0,
                    600.0,
                    600.0,
                    600.0,
                    1000.0,
                    1000.0,
                    1000.0,
                    1000.0,
                    1000.0,
                    1000.0,
                    1000.0,
                    1000.0,
                    1000.0,
                    1000.0,
                    1000.0,
                ],
                "p_firm_export_kw": 500.0,
            }
        ],
    )


def _sample_cable_pooling_request() -> CablePoolingStudyRequest:
    return CablePoolingStudyRequest(
        pv_dc_kw=[0.0, 0.0, 180.0, 520.0, 780.0, 820.0, 620.0, 260.0, 40.0, 0.0],
        wind_ac_kw=[
            320.0,
            280.0,
            220.0,
            200.0,
            250.0,
            240.0,
            260.0,
            340.0,
            410.0,
            380.0,
        ],
        pv_inverter_ac_max_kw=650.0,
        grid_export_limit_kw=500.0,
        export_price_eur_per_kwh=[
            0.07,
            0.06,
            0.05,
            0.02,
            -0.04,
            -0.05,
            0.04,
            0.11,
            0.14,
            0.12,
        ],
        step_hours=1.0,
        bess_coupling="dc",
        bess_energy_kwh=1200.0,
        bess_power_kw=400.0,
        grid_expansion_capex_eur_per_kw=350.0,
        pv_installed_kwp=850.0,
        wind_installed_kw=450.0,
    )


@pytest.mark.asyncio
async def test_feeder_hosting_service_computes_volt_var_baseline_delta() -> None:
    service = GridCongestionService(db=AsyncMock())
    response = await service.run_feeder_hosting_study(
        _sample_feeder_request(), user_id=1
    )

    assert response.environment_context.data_source == "user_input"
    assert response.baseline_study.energy_reconciled is True
    assert response.active_study.energy_reconciled is True
    assert response.baseline_delta.energy_reconciled is True
    assert response.baseline_delta.v_max_reduction_pu > 0.0
    assert response.baseline_delta.pv_hosting_uplift_kw > 0.0
    assert response.baseline_delta.pv_hosting_uplift_pct > 0.0
    assert response.hosting_capacity.volt_var_enabled is True
    assert "B3" in response.hosting_capacity.buses
    assert response.active_study.timeseries is not None
    assert len(response.active_study.timeseries) == 6


@pytest.mark.asyncio
async def test_feeder_hosting_service_rejects_cyclic_topology_with_422() -> None:
    service = GridCongestionService(db=AsyncMock())
    req = _sample_feeder_request()
    req.feeder.branches.append(
        type(req.feeder.branches[0])(
            id="L_CYCLE",
            from_bus="B3",
            to_bus="SUB",
            r_ohm=0.1,
            x_ohm=0.05,
        )
    )
    with pytest.raises(HTTPException) as exc_info:
        await service.run_feeder_hosting_study(req, user_id=1)
    assert exc_info.value.status_code == 422


@pytest.mark.asyncio
async def test_gopacs_atr85_service_computes_art13_savings_delta() -> None:
    service = GridCongestionService(db=AsyncMock())
    response = await service.run_gopacs_atr85_study(_sample_gopacs_request(), user_id=1)

    assert response.all_reconciled is True
    assert response.all_sites_atr85_compliant is True
    assert response.max_abs_system_imbalance_mw == pytest.approx(0.0, abs=1e-12)
    assert response.baseline_delta.market_relief_mwh > 0.0
    assert response.baseline_delta.contractual_atr85_relief_mwh > 0.0
    assert response.baseline_delta.art13_mandatory_relief_mwh > 0.0
    assert (
        response.baseline_delta.art13_only_baseline_cost_eur
        > response.baseline_delta.actual_total_dso_cost_eur
    )
    assert response.baseline_delta.dso_cost_vs_art13_only_savings_eur > 0.0
    assert response.baseline_delta.dso_cost_savings_pct > 0.0


@pytest.mark.asyncio
async def test_cable_pooling_service_computes_curtailment_recovery_delta() -> None:
    service = GridCongestionService(db=AsyncMock())
    response = await service.run_cable_pooling_study(
        _sample_cable_pooling_request(), user_id=1
    )

    assert response.baseline_delta.all_conserved is True
    assert response.baseline_delta.recovered_curtailment_mwh > 0.0
    assert response.baseline_delta.recovered_curtailment_pct > 0.0
    assert response.baseline_delta.curtailment_rate_delta_pct < 0.0
    assert response.baseline_delta.net_revenue_delta_eur > 0.0
    assert response.baseline_delta.deferred_grid_capex_eur > 0.0
    assert response.timeseries is not None
    assert len(response.timeseries.grid_export_kw) == 10


@pytest.mark.asyncio
async def test_cable_pooling_service_requires_export_limit_without_environment() -> (
    None
):
    service = GridCongestionService(db=AsyncMock())
    req = _sample_cable_pooling_request()
    req.grid_export_limit_kw = None
    with pytest.raises(HTTPException) as exc_info:
        await service.run_cable_pooling_study(req, user_id=1)
    assert exc_info.value.status_code == 422


def test_schemas_forbid_extra_fields_and_non_finite_values() -> None:
    with pytest.raises(ValidationError):
        GopacsAtr85StudyRequest(
            idcons_mtus=[],
            flexible_connections=[],
        )

    with pytest.raises(ValidationError):
        CablePoolingStudyRequest(
            pv_dc_kw=[float("nan")],
            grid_export_limit_kw=100.0,
            export_price_eur_per_kwh=0.1,
        )

    with pytest.raises(ValidationError):
        CablePoolingStudyRequest.model_validate(
            {
                "pv_dc_kw": [100.0],
                "grid_export_limit_kw": 100.0,
                "export_price_eur_per_kwh": 0.1,
                "unexpected_extra": True,
            }
        )
