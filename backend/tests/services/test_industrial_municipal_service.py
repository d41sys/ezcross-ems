"""Service-level tests for Industrial Process Decarbonization & Municipal Flex Studio."""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_password
from app.models.asset import Asset
from app.models.enums import AssetType, Country, EnvironmentType
from app.models.environment import Environment
from app.models.lec import LEC
from app.models.user import User
from app.schemas.industrial_municipal import (
    BiogasChpInput,
    CleanFuelBurnerInput,
    CompressedAirInput,
    ElectricBoilerInput,
    EtsCbamInput,
    FuelSwitchingEtsRequest,
    GasBoilerInput,
    HthpInput,
    IndustrialTesInput,
    MunicipalFeederInput,
    SteamAirFlexRequest,
    SteamHeaderInput,
    StreetLightingInput,
    SwapCabinetInput,
    UrbanPublicFlexRequest,
    WaterPumpingRequest,
    WaterPumpInput,
    WaterReservoirInput,
)
from app.services import industrial_municipal_service
from app.services.industrial_municipal_service import EnvironmentNotFoundError


def _sample_24h_elec_prices_kwh() -> list[float]:
    return [
        0.05,
        0.04,
        0.03,
        0.03,
        0.04,
        0.07,
        0.12,
        0.16,
        0.14,
        0.09,
        0.05,
        0.03,
        0.02,
        0.03,
        0.05,
        0.08,
        0.14,
        0.22,
        0.24,
        0.20,
        0.15,
        0.11,
        0.08,
        0.06,
    ]


def _sample_24h_elec_prices_mwh() -> list[float]:
    return [p * 1000.0 for p in _sample_24h_elec_prices_kwh()]


async def _create_user_and_env(
    db: AsyncSession,
    *,
    email: str,
    country: Country = Country.NL,
    latitude: float = 51.4416,
    longitude: float = 5.4697,
) -> tuple[User, Environment]:
    user = User(
        email=email,
        password_hash=hash_password("testpass123"),
        name="Test Industrial User",
    )
    db.add(user)
    await db.flush()

    env = Environment(
        name="Eindhoven Industrial Hub",
        environment_type=EnvironmentType.LEC,
        country=country,
        latitude=latitude,
        longitude=longitude,
        user_id=user.id,
    )
    db.add(env)
    await db.flush()
    return user, env


@pytest.mark.asyncio
async def test_fuel_switching_ets_dominance_and_conservation(db: AsyncSession) -> None:
    req = FuelSwitchingEtsRequest(
        dt_hours=1.0,
        heat_demand_kw_th=[1200.0] * 6 + [1800.0] * 12 + [1300.0] * 6,
        electricity_price_eur_per_kwh=_sample_24h_elec_prices_kwh(),
        gas_price_eur_per_kwh=0.055,
        eua_price_eur_per_tco2=90.0,
        gas_boiler=GasBoilerInput(max_th_kw=2500.0, eta_gas=0.90),
        electric_boiler=ElectricBoilerInput(max_th_kw=1200.0, eta_elec_boiler=0.99),
        hthp=HthpInput(max_th_kw=800.0, cop_hthp=3.0),
        clean_fuel_burner=CleanFuelBurnerInput(
            max_th_kw=600.0, clean_fuel_eur_per_kwh=0.11, fuel_name="biomethane"
        ),
        tes=IndustrialTesInput(
            capacity_kwh_th=4000.0,
            max_charge_kw_th=1000.0,
            max_discharge_kw_th=1000.0,
        ),
        ets_cbam=EtsCbamInput(
            year=2026,
            production_tonnes=25.0,
            benchmark_tco2_per_tonne=0.25,
            include_scope2_in_carbon_price=False,
        ),
    )

    resp = await industrial_municipal_service.run_fuel_switching_ets(db, 1, req)
    assert resp.hydrated_from_environment is None
    assert resp.comparison["dominance_satisfied"] is True
    assert resp.conservation["all_balanced"] is True
    assert resp.hybrid["total_cost_eur"] <= resp.baseline["total_cost_eur"] + 1e-6
    assert resp.comparison["total_cost_savings_eur"] > 0.0
    assert resp.timeseries is not None
    assert len(resp.timeseries["gas_heat_kw_th"]) == 24


@pytest.mark.asyncio
async def test_steam_air_flex_coupled_conservation_and_savings(
    db: AsyncSession,
) -> None:
    req = SteamAirFlexRequest(
        dt_hours=1.0,
        electricity_prices_eur_per_mwh=_sample_24h_elec_prices_mwh(),
        grid_emission_factor_kg_per_kwh=0.35,
        compressed_air=CompressedAirInput(
            demand_nm3_per_min=[14.0] * 6 + [22.0] * 12 + [15.0] * 6,
            tank_volume_m3=30.0,
            p_min_bar_g=6.0,
            p_max_bar_g=8.0,
            rated_power_kw=180.0,
            rated_flow_nm3_per_min=32.0,
            compressor_type="vsd",
            leak_rate_ref_nm3_per_min=1.2,
        ),
        steam_header=SteamHeaderInput(
            steam_demand_kw_th=[1200.0] * 6 + [2000.0] * 12 + [1400.0] * 6,
            gas_price_eur_per_mwh=52.0,
            p_eb_max_kw_th=1500.0,
            p_gb_max_kw_th=2500.0,
            ets_carbon_price_eur_per_tco2=85.0,
            accumulator_volume_m3=40.0,
            p_steam_min_bar=5.0,
            p_steam_max_bar=15.0,
            baseline_mode="gas_only",
        ),
    )

    resp = await industrial_municipal_service.run_steam_air_flex(db, 1, req)
    assert resp.mode == "coupled"
    assert resp.status == "optimal"
    assert resp.plant_summary["cost_savings_eur"] >= -1e-6
    assert resp.compressed_air is not None
    assert resp.steam_header is not None
    assert (
        resp.compressed_air["conservation"]["flexible_air_volume_balance_error_nm3"]
        < 1e-6
    )
    assert (
        resp.steam_header["conservation"]["flexible_header_energy_balance_error_kwh_th"]
        < 1e-6
    )
    assert (
        resp.steam_header["conservation"]["flexible_accumulator_balance_error_kwh_th"]
        < 1e-6
    )


@pytest.mark.asyncio
async def test_water_pumping_fire_reserve_and_biogas_chp(db: AsyncSession) -> None:
    req = WaterPumpingRequest(
        step_hours=1.0,
        water_demand_m3_per_h=[140.0] * 6 + [260.0] * 12 + [180.0] * 6,
        electricity_price_eur_per_kwh=_sample_24h_elec_prices_kwh(),
        demand_charge_eur_per_kw=6.0,
        pump=WaterPumpInput(
            h_static_m=42.0,
            k_friction_h2_per_m5=0.00018,
            q_max_m3_per_h=420.0,
            q_bep_m3_per_h=310.0,
        ),
        reservoir=WaterReservoirInput(
            capacity_m3=3500.0,
            v_min_m3=500.0,
            v_fire_reserve_m3=1000.0,
            v_max_m3=3300.0,
            v_init_m3=2000.0,
        ),
        biogas=BiogasChpInput(
            inflow_nm3_per_h=[85.0] * 24,
            gasometer_capacity_nm3=1200.0,
            chp_eta_elec=0.38,
            chp_eta_th=0.45,
            chp_p_elec_max_kw=250.0,
        ),
    )

    resp = await industrial_municipal_service.run_water_pumping(db, 1, req)
    assert resp.biogas_enabled is True
    assert resp.v_min_effective_m3 == 1000.0
    assert resp.kpis["fire_reserve_respected"] is True
    assert resp.kpis["cost_dominant"] is True
    assert resp.kpis["cost_savings_eur"] >= -1e-6


@pytest.mark.asyncio
async def test_urban_public_flex_en13201_and_feeder_compliance(
    db: AsyncSession,
) -> None:
    traffic = [
        0.15,
        0.10,
        0.08,
        0.08,
        0.12,
        0.25,
        0.55,
        0.85,
        0.90,
        0.70,
        0.60,
        0.65,
        0.70,
        0.68,
        0.65,
        0.75,
        0.90,
        0.95,
        0.80,
        0.60,
        0.45,
        0.35,
        0.25,
        0.18,
    ]
    swaps = [
        1.0,
        0.5,
        0.5,
        0.5,
        1.0,
        2.0,
        4.0,
        7.0,
        8.0,
        5.0,
        4.0,
        5.0,
        6.0,
        5.0,
        5.0,
        6.0,
        9.0,
        10.0,
        8.0,
        6.0,
        4.0,
        3.0,
        2.0,
        1.5,
    ]
    pv = (
        [0.0] * 6
        + [2.0, 6.0, 11.0, 15.0, 18.0, 20.0, 20.0, 18.0, 14.0, 9.0, 4.0, 1.0]
        + [0.0] * 6
    )

    req = UrbanPublicFlexRequest(
        dt_hours=1.0,
        import_price_eur_kwh=_sample_24h_elec_prices_kwh(),
        co2_intensity_kg_per_kwh=0.389,
        street_lighting=StreetLightingInput(
            num_luminaires=400,
            rated_power_w=90.0,
            nominal_class="M3",
            min_safety_class="M5",
            traffic_index=traffic,
            latitude_deg=51.4416,
            longitude_deg=5.4697,
            day_of_year=15,
            dr_price_threshold_eur_kwh=0.14,
        ),
        swap_cabinet=SwapCabinetInput(
            num_bays=24,
            pack_capacity_kwh=1.5,
            slot_charge_rate_kw=0.75,
            swap_demand_packs=swaps,
            min_reserve_packs=4.0,
            initial_ready_packs=16.0,
        ),
        feeder=MunicipalFeederInput(
            import_cap_kw=50.0,
            pv_generation_kw=pv,
            export_price_eur_kwh=0.015,
        ),
    )

    resp = await industrial_municipal_service.run_urban_public_flex(db, 1, req)
    assert resp.kpis["en13201_safety_compliance_rate"] == 1.0
    assert resp.kpis["feeder_import_cap_compliance_rate"] == 1.0
    assert resp.kpis["cost_savings_eur"] >= -1e-6
    assert (
        resp.kpis["total_municipal_cost_savings_eur"]
        >= resp.kpis["cost_savings_eur"] - 1e-6
    )


@pytest.mark.asyncio
async def test_db_hydration_direct_kw_and_idor_guard(db: AsyncSession) -> None:
    owner, env = await _create_user_and_env(
        db,
        email="owner-hyd@example.com",
        country=Country.SE,
        latitude=59.3293,
        longitude=18.0686,
    )
    other, _ = await _create_user_and_env(
        db, email="other-hyd@example.com", country=Country.NL
    )

    db.add_all(
        [
            Asset(
                name="Plant Boiler",
                asset_type=AssetType.BOILER,
                capacity_kw=3200.0,
                environment_id=env.id,
            ),
            Asset(
                name="Plant HT-HP",
                asset_type=AssetType.HEAT_PUMP,
                capacity_kw=950.0,
                environment_id=env.id,
            ),
            Asset(
                name="WWTP Biogas CHP",
                asset_type=AssetType.CHP,
                capacity_kw=320.0,
                environment_id=env.id,
            ),
            Asset(
                name="Site Roof PV",
                asset_type=AssetType.SOLAR_PV,
                capacity_kw=150.0,
                environment_id=env.id,
            ),
            LEC(
                name="Industrial Feeder",
                transformer_capacity_kw=2500.0,
                environment_id=env.id,
            ),
        ]
    )
    await db.commit()

    # 1. Fuel switching hydration in direct kW + SE grid CO2 (0.041)
    fuel_req = FuelSwitchingEtsRequest(
        environment_id=env.id,
        dt_hours=1.0,
        heat_demand_kw_th=[1200.0] * 12,
        electricity_price_eur_per_kwh=[0.05] * 6 + [0.15] * 6,
        gas_price_eur_per_kwh=0.06,
        gas_boiler=GasBoilerInput(max_th_kw=1500.0),
    )
    fuel_resp = await industrial_municipal_service.run_fuel_switching_ets(
        db, owner.id, fuel_req
    )
    assert fuel_resp.hydrated_from_environment is not None
    overrides = fuel_resp.hydrated_from_environment["applied_overrides"]
    assert overrides["gas_boiler.max_th_kw"] == 3200.0
    assert overrides["hthp.max_th_kw"] == 950.0
    assert overrides["pv_generation_peak_kw"] == 150.0
    assert overrides["grid_import_limit_kw"] == 2500.0
    assert overrides["grid_co2_kg_per_kwh"] == 0.041

    # 2. Urban hydration picks up Stockholm lat/lon & SE CO2
    urban_req = UrbanPublicFlexRequest(
        environment_id=env.id,
        dt_hours=1.0,
        import_price_eur_kwh=[0.05] * 12,
        street_lighting=StreetLightingInput(num_luminaires=100, rated_power_w=80.0),
        swap_cabinet=SwapCabinetInput(num_bays=12, swap_demand_packs=2.0),
    )
    urban_resp = await industrial_municipal_service.run_urban_public_flex(
        db, owner.id, urban_req
    )
    assert urban_resp.hydrated_from_environment is not None
    u_ov = urban_resp.hydrated_from_environment["applied_overrides"]
    assert u_ov["street_lighting.latitude_deg"] == pytest.approx(59.3293)
    assert u_ov["street_lighting.longitude_deg"] == pytest.approx(18.0686)
    assert u_ov["co2_intensity_kg_per_kwh"] == 0.041
    assert u_ov["feeder.pv_generation_peak_kw"] == 150.0

    # 3. Anti-IDOR: foreign user MUST receive EnvironmentNotFoundError
    with pytest.raises(EnvironmentNotFoundError):
        await industrial_municipal_service.run_fuel_switching_ets(
            db, other.id, fuel_req
        )

    # 4. Missing environment_id MUST receive EnvironmentNotFoundError
    missing_req = fuel_req.model_copy(update={"environment_id": 999999})
    with pytest.raises(EnvironmentNotFoundError):
        await industrial_municipal_service.run_fuel_switching_ets(
            db, owner.id, missing_req
        )


@pytest.mark.asyncio
async def test_fuel_switching_hydration_guards_small_boiler_and_transformer(
    db: AsyncSession,
) -> None:
    """Small residential/LEC boiler & transformer must not break industrial feasibility."""
    owner, env = await _create_user_and_env(
        db,
        email="small-lec-guard@example.com",
        country=Country.NL,
    )
    db.add_all(
        [
            Asset(
                name="Small Building Boiler",
                asset_type=AssetType.BOILER,
                capacity_kw=20.0,
                environment_id=env.id,
            ),
            Asset(
                name="Roof PV",
                asset_type=AssetType.SOLAR_PV,
                capacity_kw=133.0,
                environment_id=env.id,
            ),
            LEC(
                name="LEC Template Feeder",
                transformer_capacity_kw=220.0,
                environment_id=env.id,
            ),
        ]
    )
    await db.commit()

    req = FuelSwitchingEtsRequest(
        environment_id=env.id,
        dt_hours=1.0,
        heat_demand_kw_th=[
            1150.0,
            1100.0,
            1080.0,
            1100.0,
            1220.0,
            1450.0,
            1750.0,
            1950.0,
            2000.0,
            1920.0,
            1880.0,
            1850.0,
            1820.0,
            1860.0,
            1900.0,
            1940.0,
            1880.0,
            1760.0,
            1600.0,
            1480.0,
            1380.0,
            1300.0,
            1240.0,
            1180.0,
        ],
        electricity_price_eur_per_kwh=_sample_24h_elec_prices_kwh(),
        gas_price_eur_per_kwh=0.055,
        eua_price_eur_per_tco2=90.0,
        gas_boiler=GasBoilerInput(max_th_kw=2400.0, eta_gas=0.90),
        electric_boiler=ElectricBoilerInput(max_th_kw=1200.0, eta_elec_boiler=0.99),
        hthp=HthpInput(max_th_kw=900.0, cop_hthp=3.0),
        clean_fuel_burner=CleanFuelBurnerInput(
            max_th_kw=600.0, clean_fuel_eur_per_kwh=0.11, fuel_name="biomethane"
        ),
        tes=IndustrialTesInput(
            capacity_kwh_th=4000.0,
            max_charge_kw_th=1000.0,
            max_discharge_kw_th=1000.0,
        ),
        ets_cbam=EtsCbamInput(
            year=2026,
            production_tonnes=25.0,
            benchmark_tco2_per_tonne=0.25,
            include_scope2_in_carbon_price=False,
        ),
    )

    resp = await industrial_municipal_service.run_fuel_switching_ets(db, owner.id, req)
    assert resp.hydrated_from_environment is not None
    overrides = resp.hydrated_from_environment["applied_overrides"]
    notes = resp.hydrated_from_environment["notes"]

    # Undersized boiler & transformer must NOT be applied as destructive overrides
    assert "gas_boiler.max_th_kw" not in overrides
    assert "grid_import_limit_kw" not in overrides
    # Compatible metadata overrides (grid CO2 & PV) still apply
    assert overrides["grid_co2_kg_per_kwh"] == 0.389
    assert overrides["pv_generation_peak_kw"] == 133.0
    # Transparent notes explain both guards
    assert any(
        "BOILER capacity" in note and "gas_boiler.max_th_kw" in note for note in notes
    )
    assert any(
        "LEC transformer" in note and "grid_import_limit_kw" in note for note in notes
    )
    # Feasibility & positive savings preserved
    assert resp.baseline["unmet_heat_kwh_th"] == pytest.approx(0.0, abs=1e-9)
    assert resp.hybrid["unmet_heat_kwh_th"] == pytest.approx(0.0, abs=1e-9)
    assert resp.comparison["dominance_satisfied"] is True
    assert resp.comparison["total_cost_savings_eur"] > 0.0
    assert resp.comparison["avoided_scope1_tco2"] > 0.0
    assert resp.conservation["all_balanced"] is True
