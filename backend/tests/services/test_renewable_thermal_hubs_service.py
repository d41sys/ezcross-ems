"""Service-layer tests for Renewable District Thermal & Prosumer Hubs."""

from __future__ import annotations

import math

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_password
from app.models.enums import AssetType, Country, EnvironmentType, Role
from app.models.user import User
from app.repositories import asset as asset_repo
from app.repositories import environment as environment_repo
from app.schemas.renewable_thermal_hubs import (
    GeothermalAuxiliaryInput,
    GeothermalDoubletInput,
    GeothermalEconomicsInput,
    GeothermalOrcConfigInput,
    GeothermalOrcRequest,
    GeothermalTesInput,
    GeothermalTimeSeriesInput,
    GreenhouseBoilerInput,
    GreenhouseBufferInput,
    GreenhouseChpInput,
    GreenhouseCo2Input,
    GreenhouseEnvelopeInput,
    GreenhouseHeatPumpInput,
    GreenhouseHubRequest,
    GreenhouseLightingInput,
    PtesInput,
    SolarCollectorInput,
    SolarPtesBackupInput,
    SolarPtesEconomicsInput,
    SolarPtesHeatPumpInput,
    SolarPtesRequest,
    WteBiomassChpRequest,
)
from app.services.renewable_thermal_hubs_service import (
    EnvironmentNotFoundError,
    run_geothermal_orc_district,
    run_greenhouse_energy_hub,
    run_solar_thermal_ptes,
    run_wte_biomass_chp_hub,
)


def _build_solar_ptes_request(
    environment_id: int | None = None,
) -> SolarPtesRequest:
    horizon = 48
    poa = [
        max(0.0, 780.0 * math.sin(math.pi * ((h % 24) - 6) / 12.0))
        if 6 <= (h % 24) <= 18
        else 0.0
        for h in range(horizon)
    ]
    demand = [
        420.0 + 180.0 * math.cos(2.0 * math.pi * ((h % 24) - 20) / 24.0)
        for h in range(horizon)
    ]
    elec_price = [
        0.06 if (h % 24) in (1, 2, 3, 4, 12, 13, 14) else 0.22 for h in range(horizon)
    ]
    ambient = [
        10.0 + 6.0 * math.sin(2.0 * math.pi * ((h % 24) - 8) / 24.0)
        for h in range(horizon)
    ]
    return SolarPtesRequest(
        environment_id=environment_id,
        dt_hours=1.0,
        demand_kw=demand,
        electricity_price_eur_per_kwh=elec_price,
        fuel_price_eur_per_kwh=0.085,
        collector=SolarCollectorInput(
            collector_area_m2=6000.0,
            poa_irradiance_w_m2=poa,
            ambient_temp_c=ambient,
            mean_fluid_temp_c=60.0,
        ),
        ptes=PtesInput(
            volume_m3=25_000.0,
            depth_m=15.0,
            sidewall_slope_deg=30.0,
            n_layers=6,
            ptes_max_charge_kw=3000.0,
            ptes_max_discharge_kw=2000.0,
            initial_soc_fraction=0.40,
        ),
        heat_pump=SolarPtesHeatPumpInput(
            max_thermal_kw=600.0,
            source_temp_c=45.0,
            supply_temp_c=75.0,
        ),
        backup=SolarPtesBackupInput(max_power_kw=1200.0, efficiency=0.90),
        economics=SolarPtesEconomicsInput(project_lifetime_years=25),
    )


def _build_geothermal_orc_request(
    environment_id: int | None = None,
) -> GeothermalOrcRequest:
    horizon = 24
    demand = [
        9.0 + 3.5 * math.sin(2.0 * math.pi * (h - 5) / 24.0) for h in range(horizon)
    ]
    prices = [
        20.0 if h in (1, 2, 3, 4) else (135.0 if h in (17, 18, 19, 20) else 68.0)
        for h in range(horizon)
    ]
    ambient = [
        6.0 + 4.0 * math.sin(2.0 * math.pi * (h - 9) / 24.0) for h in range(horizon)
    ]
    return GeothermalOrcRequest(
        environment_id=environment_id,
        time_series=GeothermalTimeSeriesInput(
            heat_demand_mw_th=demand,
            electricity_price_eur_per_mwh=prices,
            ambient_temp_c=ambient,
            dt_hours=1.0,
            dh_supply_temp_c=82.0,
            dh_return_temp_c=48.0,
        ),
        doublet=GeothermalDoubletInput(
            production_temp_c=138.0,
            min_reinjection_temp_c=52.0,
            max_flow_rate_m3_h=220.0,
        ),
        orc=GeothermalOrcConfigInput(enabled=True, cogeneration_mode="parallel"),
        auxiliary=GeothermalAuxiliaryInput(boiler_max_mw_th=20.0, aux_hp_max_mw_th=6.0),
        tes=GeothermalTesInput(
            capacity_mwh_th=70.0,
            min_soc_mwh_th=5.0,
            initial_soc_mwh_th=30.0,
            max_charge_mw_th=12.0,
            max_discharge_mw_th=12.0,
        ),
        economics=GeothermalEconomicsInput(project_lifetime_years=30),
    )


def _build_wte_chp_request(
    environment_id: int | None = None,
) -> WteBiomassChpRequest:
    horizon = 24
    demand = [
        24.0 + 8.0 * math.cos(2.0 * math.pi * (h - 8) / 24.0) for h in range(horizon)
    ]
    prices = [
        -10.0 if h in (2, 3, 4) else (120.0 if h in (17, 18, 19) else 58.0)
        for h in range(horizon)
    ]
    return WteBiomassChpRequest(
        environment_id=environment_id,
        heat_demand_mw=demand,
        dt_hours=1.0,
        elec_price_eur_per_mwh=prices,
        ets_price_eur_per_tonne=80.0,
        dh_return_temp_c=44.0,
        dh_supply_temp_c=84.0,
        fuel_min_mw=15.0,
        fuel_max_mw=55.0,
        hp_max_thermal_mw=10.0,
        aux_boiler_max_mw=25.0,
        tes_capacity_mwh=100.0,
        tes_min_soc_mwh=10.0,
        tes_initial_soc_mwh=45.0,
        tes_max_charge_mw=20.0,
        tes_max_discharge_mw=20.0,
    )


def _build_greenhouse_request(
    environment_id: int | None = None,
) -> GreenhouseHubRequest:
    horizon = 48
    outdoor = [
        4.5 + 3.5 * math.sin(2.0 * math.pi * ((h % 24) - 9) / 24.0)
        for h in range(horizon)
    ]
    solar = [
        max(0.0, 420.0 * math.sin(math.pi * ((h % 24) - 7) / 10.0))
        if 7 <= (h % 24) <= 17
        else 0.0
        for h in range(horizon)
    ]
    elec_import = [
        0.05
        if (h % 24) in (1, 2, 3, 4, 13, 14)
        else (0.28 if (h % 24) in (17, 18, 19, 20) else 0.14)
        for h in range(horizon)
    ]
    elec_export = [round(p * 0.90, 4) for p in elec_import]
    return GreenhouseHubRequest(
        environment_id=environment_id,
        step_hours=1.0,
        outdoor_temp_c=outdoor,
        solar_irradiance_w_m2=solar,
        elec_price_eur_per_kwh=elec_import,
        elec_export_price_eur_per_kwh=elec_export,
        gas_price_eur_per_kwh=0.055,
        indoor_temp_setpoint_c=20.0,
        greenhouse=GreenhouseEnvelopeInput(floor_area_m2=10_000.0),
        lighting=GreenhouseLightingInput(led_max_kw=800.0, dli_target_mol_m2_day=16.0),
        chp=GreenhouseChpInput(p_elec_max_kw=900.0, eta_elec=0.42, eta_th=0.46),
        thermal_buffer=GreenhouseBufferInput(capacity_kwh_th=5000.0, soc_init=0.40),
        heat_pump=GreenhouseHeatPumpInput(max_th_kw=350.0),
        aux_boiler=GreenhouseBoilerInput(max_th_kw=2500.0),
        co2=GreenhouseCo2Input(pure_co2_eur_per_kg=0.28),
    )


async def _create_user(
    db: AsyncSession, email: str, country: Country = Country.NL
) -> User:
    user = User(
        email=email,
        password_hash=hash_password("testpassword123"),
        name="Thermal Test User",
        role=Role.PROSUMER,
        country=country,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user


async def test_solar_ptes_service_and_db_hydration(db: AsyncSession) -> None:
    user = await _create_user(db, "solar-ptes-svc@example.com", Country.SE)
    env = await environment_repo.create_environment(
        db,
        user.id,
        name="Nordic Solar District",
        environment_type=EnvironmentType.LEC,
        country=Country.SE,
    )
    await asset_repo.create_asset(
        db,
        env.id,
        name="Collector Field",
        asset_type=AssetType.SOLAR_THERMAL,
        capacity_kw=4200.0,
    )
    await asset_repo.create_asset(
        db,
        env.id,
        name="Booster HP",
        asset_type=AssetType.HEAT_PUMP,
        capacity_kw=750.0,
    )
    await asset_repo.create_asset(
        db,
        env.id,
        name="Peak Boiler",
        asset_type=AssetType.BOILER,
        capacity_kw=1600.0,
    )

    resp = await run_solar_thermal_ptes(
        db, user.id, _build_solar_ptes_request(environment_id=env.id)
    )
    assert resp.kpis["opex_savings_eur"] >= -1e-6
    assert resp.kpis["max_bus_balance_error_kwh"] < 1e-6
    assert resp.kpis["storage_balance_error_kwh"] < 1e-6
    assert resp.dispatch["total_ptes_charged_kwh"] > 0.0
    assert resp.hydrated_from_environment is not None
    overrides = resp.hydrated_from_environment["applied_overrides"]
    assert overrides["collector.max_collector_power_kw"]["value"] == pytest.approx(
        4200.0
    )
    assert overrides["heat_pump.max_thermal_kw"]["value"] == pytest.approx(750.0)
    assert overrides["backup.max_power_kw"]["value"] == pytest.approx(1600.0)
    assert overrides["economics.grid_emission_factor_kg_per_kwh"][
        "value"
    ] == pytest.approx(0.04)


async def test_geothermal_orc_service_hydrates_kw_to_mw(db: AsyncSession) -> None:
    user = await _create_user(db, "geo-orc-svc@example.com", Country.BE)
    env = await environment_repo.create_environment(
        db,
        user.id,
        name="Campine Geothermal Hub",
        environment_type=EnvironmentType.LEC,
        country=Country.BE,
    )
    await asset_repo.create_asset(
        db,
        env.id,
        name="Backup Boiler",
        asset_type=AssetType.BOILER,
        capacity_kw=18_500.0,
    )
    await asset_repo.create_asset(
        db,
        env.id,
        name="District HP",
        asset_type=AssetType.HEAT_PUMP,
        capacity_kw=5_500.0,
    )

    resp = await run_geothermal_orc_district(
        db, user.id, _build_geothermal_orc_request(environment_id=env.id)
    )
    assert resp.kpis["net_savings_eur"] >= -1e-6
    assert resp.kpis["dispatch_economics_parity_error_eur"] < 1e-6
    assert resp.hydrated_from_environment is not None
    assert (
        resp.hydrated_from_environment["unit_conversions"]["kw_to_mw_divisor"] == 1000.0
    )
    overrides = resp.hydrated_from_environment["applied_overrides"]
    assert overrides["auxiliary.boiler_max_mw_th"]["source_kw"] == pytest.approx(
        18_500.0
    )
    assert overrides["auxiliary.boiler_max_mw_th"]["value"] == pytest.approx(18.5)
    assert overrides["auxiliary.aux_hp_max_mw_th"]["source_kw"] == pytest.approx(
        5_500.0
    )
    assert overrides["auxiliary.aux_hp_max_mw_th"]["value"] == pytest.approx(5.5)
    assert overrides["economics.grid_emission_factor_tco2_per_mwh_e"][
        "value"
    ] == pytest.approx(0.17)


async def test_wte_biomass_chp_service_hydrates_kw_to_mw(db: AsyncSession) -> None:
    user = await _create_user(db, "wte-chp-svc@example.com", Country.SE)
    env = await environment_repo.create_environment(
        db,
        user.id,
        name="Nordic Biomass CHP",
        environment_type=EnvironmentType.LEC,
        country=Country.SE,
    )
    await asset_repo.create_asset(
        db,
        env.id,
        name="Biomass CHP",
        asset_type=AssetType.CHP,
        capacity_kw=52_000.0,
    )
    await asset_repo.create_asset(
        db,
        env.id,
        name="Flue-Gas HP",
        asset_type=AssetType.HEAT_PUMP,
        capacity_kw=9_000.0,
    )
    await asset_repo.create_asset(
        db,
        env.id,
        name="Aux Boiler",
        asset_type=AssetType.BOILER,
        capacity_kw=22_000.0,
    )

    resp = await run_wte_biomass_chp_hub(
        db, user.id, _build_wte_chp_request(environment_id=env.id)
    )
    assert resp.solver_diagnostics["dp_vs_economics_gap_eur"] < 1e-5
    assert resp.solver_diagnostics["max_heat_balance_error_mw"] < 1e-6
    assert (
        resp.economics["net_operating_cost_eur"]
        <= resp.baseline_economics["net_operating_cost_eur"] + 1e-5
    )
    assert resp.hydrated_from_environment is not None
    overrides = resp.hydrated_from_environment["applied_overrides"]
    assert overrides["fuel_max_mw"]["value"] == pytest.approx(52.0)
    assert overrides["hp_max_thermal_mw"]["value"] == pytest.approx(9.0)
    assert overrides["aux_boiler_max_mw"]["value"] == pytest.approx(22.0)


async def test_greenhouse_hub_service_and_db_hydration(db: AsyncSession) -> None:
    user = await _create_user(db, "greenhouse-svc@example.com", Country.NL)
    env = await environment_repo.create_environment(
        db,
        user.id,
        name="Westland Tomato Hub",
        environment_type=EnvironmentType.BUILDING,
        country=Country.NL,
    )
    await asset_repo.create_asset(
        db,
        env.id,
        name="Greenhouse CHP",
        asset_type=AssetType.CHP,
        capacity_kw=1100.0,
    )
    await asset_repo.create_asset(
        db,
        env.id,
        name="Greenhouse HP",
        asset_type=AssetType.HEAT_PUMP,
        capacity_kw=450.0,
    )
    await asset_repo.create_asset(
        db,
        env.id,
        name="Greenhouse Boiler",
        asset_type=AssetType.BOILER,
        capacity_kw=3000.0,
    )

    resp = await run_greenhouse_energy_hub(
        db, user.id, _build_greenhouse_request(environment_id=env.id)
    )
    assert resp.conservation["all_balanced"] is True
    assert resp.deltas["net_cost_savings_eur"] >= -1e-6
    assert resp.hydrated_from_environment is not None
    overrides = resp.hydrated_from_environment["applied_overrides"]
    assert overrides["chp.p_elec_max_kw"]["value"] == pytest.approx(1100.0)
    assert overrides["heat_pump.max_th_kw"]["value"] == pytest.approx(450.0)
    assert overrides["aux_boiler.max_th_kw"]["value"] == pytest.approx(3000.0)
    assert overrides["grid_co2_kg_per_kwh"]["value"] == pytest.approx(0.33)


async def test_foreign_or_missing_environment_raises_not_found(
    db: AsyncSession,
) -> None:
    owner = await _create_user(db, "owner-thermal@example.com")
    other = await _create_user(db, "other-thermal@example.com")
    env = await environment_repo.create_environment(
        db,
        owner.id,
        name="Private Thermal Hub",
        environment_type=EnvironmentType.LEC,
        country=Country.NL,
    )

    with pytest.raises(EnvironmentNotFoundError):
        await run_solar_thermal_ptes(
            db, other.id, _build_solar_ptes_request(environment_id=env.id)
        )

    with pytest.raises(EnvironmentNotFoundError):
        await run_geothermal_orc_district(
            db, owner.id, _build_geothermal_orc_request(environment_id=999_999)
        )
