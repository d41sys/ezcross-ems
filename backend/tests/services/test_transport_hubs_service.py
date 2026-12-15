"""Service-layer unit tests for Transport Hubs Studio.

Covers:
- Direct invocation of all three pure calculation engines via ``transport_hubs_service``
- Non-zero baseline-delta savings and strict physics conservation checks
- Owned DB environment hydration with SOLAR_PV, BATTERY, and LEC assets
- Feasibility guards preventing small DB site capacities from creating artificial unmet demand
- Anti-IDOR rejection on missing, foreign, or workspace-revoked environments
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.models.enums import AssetType, Country
from app.schemas.transport_hubs import (
    AirportBessSpec,
    AirportEgseRequest,
    AirportEgseSessionSpec,
    AirportTurnaroundSpec,
    PortBerthSpec,
    PortBessSpec,
    PortColdIroningRequest,
    PortVesselCallSpec,
    RailRegenEssRequest,
)
from app.services import transport_hubs_service
from app.services.transport_hubs_service import EnvironmentNotFoundError

PRICES_24H: list[float] = [
    0.055,
    0.048,
    0.042,
    0.040,
    0.046,
    0.072,
    0.118,
    0.165,
    0.152,
    0.105,
    0.068,
    0.045,
    0.032,
    0.038,
    0.058,
    0.095,
    0.158,
    0.228,
    0.245,
    0.205,
    0.152,
    0.112,
    0.082,
    0.062,
]


def _port_request(
    *,
    environment_id: int | None = None,
    with_bess: bool = True,
) -> PortColdIroningRequest:
    bess = (
        PortBessSpec(
            capacity_kwh=2500.0,
            max_charge_kw=1200.0,
            max_discharge_kw=1200.0,
            soc_min=0.10,
            soc_max=0.90,
            soc_init=0.50,
            peak_shave_target_kw=2200.0,
        )
        if with_bess
        else None
    )
    return PortColdIroningRequest(
        environment_id=environment_id,
        horizon_steps=24,
        step_hours=1.0,
        substation_limit_kw=4000.0,
        berths=[
            PortBerthSpec(
                berth_id="B1",
                ops_type="hvsc_6_6kv",
                max_power_kw=3000.0,
                grid_frequency_hz=50,
            ),
            PortBerthSpec(
                berth_id="B2",
                ops_type="hvsc_11kv",
                max_power_kw=2500.0,
                grid_frequency_hz=50,
            ),
            PortBerthSpec(
                berth_id="B3",
                ops_type="none",
                max_power_kw=0.0,
                standby_loss_kw=0.0,
            ),
        ],
        vessel_calls=[
            PortVesselCallSpec(
                call_id="CONT-01",
                berth_id="B1",
                vessel_type="container",
                gross_tonnage=65000.0,
                arrival_step=2,
                departure_step=16,
                berth_load_kw=1800.0,
                vessel_frequency_hz=60,
                ops_ready=True,
                connect_steps=1,
                disconnect_steps=1,
            ),
            PortVesselCallSpec(
                call_id="FERRY-02",
                berth_id="B2",
                vessel_type="passenger",
                gross_tonnage=42000.0,
                arrival_step=6,
                departure_step=21,
                berth_load_kw=1400.0,
                vessel_frequency_hz=50,
                ops_ready=True,
                connect_steps=1,
                disconnect_steps=1,
            ),
            PortVesselCallSpec(
                call_id="BULK-03",
                berth_id="B3",
                vessel_type="bulk",
                gross_tonnage=18000.0,
                arrival_step=4,
                departure_step=12,
                berth_load_kw=450.0,
                vessel_frequency_hz=60,
                ops_ready=False,
            ),
        ],
        electricity_price_eur_per_kwh=PRICES_24H,
        demand_charge_eur_per_kw=12.0,
        diesel_price_eur_per_l=0.95,
        carbon_price_eur_per_tonne=85.0,
        bess=bess,
    )


def _airport_request(
    *,
    environment_id: int | None = None,
    with_bess: bool = True,
) -> AirportEgseRequest:
    bess = (
        AirportBessSpec(
            capacity_kwh=1200.0,
            p_charge_max_kw=450.0,
            p_discharge_max_kw=450.0,
            soc_min=0.10,
            soc_max=0.95,
            emergency_reserve_soc=0.20,
            soc_init=0.55,
            soc_terminal_min=0.40,
            soc_terminal_max=0.90,
            degradation_eur_per_kwh=0.015,
        )
        if with_bess
        else None
    )
    return AirportEgseRequest(
        environment_id=environment_id,
        import_prices_eur_per_kwh=PRICES_24H,
        export_price_ratio=0.75,
        dt_hours=1.0,
        ambient_temp_c=[
            12.0,
            11.0,
            11.0,
            10.5,
            11.0,
            12.5,
            15.0,
            18.0,
            21.0,
            23.5,
            25.5,
            27.0,
            28.0,
            28.5,
            27.5,
            26.0,
            24.0,
            21.5,
            19.0,
            17.0,
            15.5,
            14.5,
            13.5,
            12.5,
        ],
        terminal_base_load_kw=[220.0] * 6 + [380.0] * 12 + [260.0] * 6,
        turnarounds=[
            AirportTurnaroundSpec(
                flight_id="KL102",
                aircraft_class="narrow_body",
                t_arr=6,
                t_dep=9,
            ),
            AirportTurnaroundSpec(
                flight_id="KL408",
                aircraft_class="wide_body",
                t_arr=11,
                t_dep=15,
            ),
            AirportTurnaroundSpec(
                flight_id="EV09",
                aircraft_class="regional_electric",
                t_arr=15,
                t_dep=18,
                energy_kwh=260.0,
                p_max_kw=180.0,
            ),
        ],
        egse_sessions=[
            AirportEgseSessionSpec(
                session_id="TUG-01",
                equipment_type="pushback_tug",
                t_arr=5,
                t_dep=16,
                battery_capacity_kwh=180.0,
                soc_init=0.25,
                soc_target=0.90,
                p_charge_max_kw=60.0,
                v2g_enabled=True,
                p_discharge_max_kw=50.0,
            ),
            AirportEgseSessionSpec(
                session_id="BAG-02",
                equipment_type="baggage_tractor",
                t_arr=14,
                t_dep=23,
                battery_capacity_kwh=120.0,
                soc_init=0.20,
                soc_target=0.88,
                p_charge_max_kw=44.0,
                v2g_enabled=False,
            ),
        ],
        bess=bess,
        peak_demand_charge_eur_per_kw=14.0,
    )


def _rail_request(
    *,
    environment_id: int | None = None,
    capacity_kwh: float = 1500.0,
    p_ess_kw: float = 1000.0,
) -> RailRegenEssRequest:
    traction = [
        420.0,
        360.0,
        320.0,
        340.0,
        520.0,
        980.0,
        1650.0,
        2250.0,
        2150.0,
        1580.0,
        1320.0,
        1280.0,
        1350.0,
        1420.0,
        1580.0,
        1850.0,
        2320.0,
        2450.0,
        2050.0,
        1480.0,
        1120.0,
        880.0,
        680.0,
        520.0,
    ]
    regen = [
        140.0,
        120.0,
        105.0,
        115.0,
        190.0,
        380.0,
        620.0,
        840.0,
        790.0,
        580.0,
        490.0,
        470.0,
        500.0,
        530.0,
        600.0,
        710.0,
        880.0,
        920.0,
        760.0,
        540.0,
        410.0,
        310.0,
        230.0,
        175.0,
    ]
    return RailRegenEssRequest(
        environment_id=environment_id,
        traction_demand_kw=traction,
        regen_braking_kw=regen,
        import_price_eur_per_kwh=PRICES_24H,
        export_price_eur_per_kwh=0.03,
        receptivity_fraction=0.35,
        step_hours=1.0,
        nominal_voltage_v=1500.0,
        reversible_substation=False,
        capacity_kwh=capacity_kwh,
        p_charge_max_kw=p_ess_kw,
        p_discharge_max_kw=p_ess_kw,
        soc_min=0.10,
        soc_max=0.90,
        soc_init=0.50,
        enforce_terminal_soc=True,
        demand_charge_eur_per_kw=15.0,
    )


@pytest.mark.asyncio
async def test_port_cold_ironing_standalone_savings_and_conservation() -> None:
    db = MagicMock()
    res = await transport_hubs_service.run_port_cold_ironing(
        db, user_id=1, request=_port_request()
    )
    assert res.hydrated_from_environment is None
    assert res.energy_summary["ops_coverage_ratio"] > 0.7
    assert res.energy_summary["max_power_balance_residual_kw"] < 1e-6
    assert res.energy_summary["bess_energy_conservation_residual_kwh"] < 1e-6
    assert res.financials["total_cost_savings_eur"] > 0.0
    assert res.fueleu_maritime["avoided_penalty_eur"] > 0.0
    assert res.emissions["net_co2_avoided_kg"] > 0.0
    assert res.timeseries is not None


@pytest.mark.asyncio
async def test_airport_egse_standalone_savings() -> None:
    db = MagicMock()
    res = await transport_hubs_service.run_airport_egse(
        db, user_id=1, request=_airport_request()
    )
    assert res.hydrated_from_environment is None
    assert res.kpis["total_opex_savings_eur"] > 0.0
    assert res.kpis["peak_feeder_reduction_kw"] > 0.0
    assert res.kpis["avoided_apu_co2_kg"] > 0.0
    assert res.kpis["avoided_diesel_gse_co2_kg"] > 0.0
    assert res.flexible["total_cost_eur"] <= res.baseline["total_cost_eur"] + 1e-6


@pytest.mark.asyncio
async def test_rail_regen_ess_standalone_savings_and_conservation() -> None:
    db = MagicMock()
    res = await transport_hubs_service.run_rail_regen_ess(
        db, user_id=1, request=_rail_request()
    )
    assert res.hydrated_from_environment is None
    assert res.kpis["rheostatic_waste_avoided_kwh"] > 0.0
    assert res.kpis["total_cost_savings_eur"] > 0.0
    assert (
        res.kpis["braking_recovery_ratio_pct"]
        > res.kpis["baseline_braking_recovery_ratio_pct"]
    )
    for err_key, err_val in res.conservation.items():
        assert abs(float(err_val)) < 1e-6, f"{err_key} exceeded tolerance: {err_val}"


@pytest.mark.asyncio
async def test_hydration_applies_large_site_assets_and_guards_small_site(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = MagicMock()
    large_env = SimpleNamespace(
        id=42,
        name="Rotterdam Shore Hub",
        country=Country.SE,
        latitude=57.7,
        longitude=11.9,
        workspace_id=7,
    )
    large_assets = [
        SimpleNamespace(
            asset_type=AssetType.SOLAR_PV, capacity_kw=600.0, storage_kwh=None
        ),
        SimpleNamespace(
            asset_type=AssetType.BATTERY, capacity_kw=1500.0, storage_kwh=3500.0
        ),
    ]
    large_lecs = [SimpleNamespace(transformer_capacity_kw=5000.0)]

    monkeypatch.setattr(
        transport_hubs_service.environment_repo,
        "get_environment",
        AsyncMock(return_value=large_env),
    )
    monkeypatch.setattr(
        transport_hubs_service.workspace_repository,
        "get_member",
        AsyncMock(return_value=SimpleNamespace(id=1)),
    )
    monkeypatch.setattr(
        transport_hubs_service.asset_repo,
        "get_assets",
        AsyncMock(return_value=large_assets),
    )
    monkeypatch.setattr(
        transport_hubs_service.lec_repo,
        "get_lecs_by_environment",
        AsyncMock(return_value=large_lecs),
    )

    port_res = await transport_hubs_service.run_port_cold_ironing(
        db, user_id=10, request=_port_request(environment_id=42)
    )
    assert port_res.hydrated_from_environment is not None
    overrides = port_res.hydrated_from_environment["applied_overrides"]
    assert overrides["grid_co2_kg_per_kwh"] == 0.041
    assert overrides["pv_generation_peak_kw"] == 600.0
    assert overrides["substation_limit_kw"] == 5000.0
    assert overrides["bess.capacity_kwh"] == 3500.0

    # Now test a tiny residential environment: feasibility guards MUST preserve
    # scenario substation/BESS limits and record explanatory notes!
    small_assets = [
        SimpleNamespace(
            asset_type=AssetType.SOLAR_PV, capacity_kw=25.0, storage_kwh=None
        ),
        SimpleNamespace(
            asset_type=AssetType.BATTERY, capacity_kw=10.0, storage_kwh=20.0
        ),
    ]
    small_lecs = [SimpleNamespace(transformer_capacity_kw=100.0)]
    monkeypatch.setattr(
        transport_hubs_service.asset_repo,
        "get_assets",
        AsyncMock(return_value=small_assets),
    )
    monkeypatch.setattr(
        transport_hubs_service.lec_repo,
        "get_lecs_by_environment",
        AsyncMock(return_value=small_lecs),
    )

    guarded_port = await transport_hubs_service.run_port_cold_ironing(
        db, user_id=10, request=_port_request(environment_id=42)
    )
    assert guarded_port.substation_limit_kw == 4000.0
    assert guarded_port.hydrated_from_environment is not None
    assert (
        "substation_limit_kw"
        not in guarded_port.hydrated_from_environment["applied_overrides"]
    )
    assert any(
        "substation_limit_kw" in note
        for note in guarded_port.hydrated_from_environment["notes"]
    )
    assert any(
        "BESS sizing" in note
        for note in guarded_port.hydrated_from_environment["notes"]
    )

    guarded_airport = await transport_hubs_service.run_airport_egse(
        db, user_id=10, request=_airport_request(environment_id=42)
    )
    assert guarded_airport.hydrated_from_environment is not None
    assert (
        "feeder_import_limit_kw"
        not in guarded_airport.hydrated_from_environment["applied_overrides"]
    )
    assert guarded_airport.kpis["unserved_turnaround_energy_kwh"] == 0.0

    guarded_rail = await transport_hubs_service.run_rail_regen_ess(
        db, user_id=10, request=_rail_request(environment_id=42)
    )
    assert guarded_rail.hydrated_from_environment is not None
    assert (
        "substation_import_limit_kw"
        not in guarded_rail.hydrated_from_environment["applied_overrides"]
    )
    assert (
        "capacity_kwh"
        not in guarded_rail.hydrated_from_environment["applied_overrides"]
    )
    assert guarded_rail.kpis["rheostatic_waste_avoided_kwh"] > 0.0


@pytest.mark.asyncio
async def test_hydration_rejects_missing_or_revoked_workspace_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = MagicMock()
    monkeypatch.setattr(
        transport_hubs_service.environment_repo,
        "get_environment",
        AsyncMock(return_value=None),
    )
    with pytest.raises(EnvironmentNotFoundError):
        await transport_hubs_service.run_port_cold_ironing(
            db, user_id=1, request=_port_request(environment_id=9999)
        )

    # Environment owned by user, but workspace membership revoked -> 404 defense-in-depth
    revoked_env = SimpleNamespace(
        id=55,
        name="Revoked WS Hub",
        country=Country.NL,
        latitude=52.0,
        longitude=4.5,
        workspace_id=99,
    )
    monkeypatch.setattr(
        transport_hubs_service.environment_repo,
        "get_environment",
        AsyncMock(return_value=revoked_env),
    )
    monkeypatch.setattr(
        transport_hubs_service.workspace_repository,
        "get_member",
        AsyncMock(return_value=None),
    )
    with pytest.raises(EnvironmentNotFoundError):
        await transport_hubs_service.run_rail_regen_ess(
            db, user_id=1, request=_rail_request(environment_id=55)
        )
