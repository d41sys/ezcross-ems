"""Service-layer unit and DB-hydration tests for DSO deferral, DLR, and harmonics."""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_password
from app.models.enums import AssetType, Country, EnvironmentType
from app.models.user import User
from app.repositories.asset import create_asset
from app.repositories.environment import create_environment
from app.repositories.lec import create_lec
from app.schemas.dso_deferral import (
    BessSpecInput,
    DynamicLineRatingRequest,
    PowerQualityHarmonicsRequest,
    SubstationDeferralRequest,
    SubstationEconomicsInput,
    TransformerSpecInput,
)
from app.schemas.lec import LECCreate
from app.services.dso_deferral_service import (
    DsoDeferralNotFoundError,
    DsoDeferralValidationError,
    run_dynamic_line_rating,
    run_power_quality_harmonics,
    run_substation_deferral,
)


async def _create_test_user(db: AsyncSession, email: str) -> User:
    user = User(
        email=email,
        password_hash=hash_password("testpass123"),
        name="DSO Planner",
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user


def _sample_substation_load_mw() -> list[float]:
    return [
        15.0,
        14.2,
        13.8,
        13.5,
        14.0,
        15.8,
        18.5,
        22.0,
        25.0,
        26.2,
        25.8,
        25.0,
        24.5,
        24.8,
        26.0,
        28.5,
        31.5,
        33.8,
        34.5,
        33.2,
        30.0,
        26.0,
        21.0,
        17.5,
    ]


@pytest.mark.asyncio
async def test_substation_deferral_physical_invariants(db: AsyncSession) -> None:
    user = await _create_test_user(db, "dso-sub@example.com")
    req = SubstationDeferralRequest(
        transformers=[
            TransformerSpecInput(id="T1", rated_mva=25.0, impedance_pu=0.10),
            TransformerSpecInput(id="T2", rated_mva=25.0, impedance_pu=0.10),
        ],
        load_mw=_sample_substation_load_mw(),
        power_factor=0.95,
        ambient_temp_c=22.0,
        price_eur_per_mwh=[
            45.0,
            40.0,
            38.0,
            38.0,
            42.0,
            55.0,
            75.0,
            95.0,
            110.0,
            100.0,
            88.0,
            82.0,
            78.0,
            80.0,
            92.0,
            120.0,
            155.0,
            185.0,
            195.0,
            170.0,
            130.0,
            95.0,
            70.0,
            55.0,
        ],
        bess=BessSpecInput(
            energy_capacity_mwh=24.0,
            max_power_mw=8.0,
            cyclic_soc=True,
        ),
        economics=SubstationEconomicsInput(
            upgrade_capex_eur=6_500_000.0,
            load_growth_cagr=0.04,
            planning_horizon_years=15,
            discount_rate=0.06,
        ),
        include_timeseries=True,
    )

    res = await run_substation_deferral(db, user.id, req)

    assert res.configuration["transformer_count"] == 2
    assert res.configuration["compliance_mode"] == "n_minus_1"
    assert res.deferral["years_deferred"] >= 1
    assert res.delta["year_0_peak_mw_reduction"] > 0.0
    assert res.delta["year_0_n1_peak_hot_spot_reduction_c"] is not None
    assert res.delta["year_0_n1_peak_hot_spot_reduction_c"] > 0.0
    assert len(res.yearly_projection) == 16
    assert res.year_0_bess_timeseries is not None
    assert len(res.year_0_bess_timeseries["net_grid_mw"]) == 24
    assert res.hydrated_from_environment is None


@pytest.mark.asyncio
async def test_substation_deferral_hydrates_owned_environment_with_kw_to_mw_conversion(
    db: AsyncSession,
) -> None:
    owner = await _create_test_user(db, "owner-sub@example.com")
    other = await _create_test_user(db, "other-sub@example.com")

    env = await create_environment(
        db,
        owner.id,
        name="Congested MV Substation",
        environment_type=EnvironmentType.LEC,
        country=Country.NL,
    )
    await create_lec(
        db,
        env.id,
        LECCreate(name="Feeder North", transformer_capacity_kw=25_000.0),
    )
    await create_lec(
        db,
        env.id,
        LECCreate(name="Feeder South", transformer_capacity_kw=25_000.0),
    )
    await create_asset(
        db,
        env.id,
        name="Substation BESS",
        asset_type=AssetType.BATTERY,
        capacity_kw=6_000.0,
        storage_kwh=18_000.0,
        efficiency=0.95,
    )

    req = SubstationDeferralRequest(
        environment_id=env.id,
        load_mw=_sample_substation_load_mw(),
        economics=SubstationEconomicsInput(
            upgrade_capex_eur=5_000_000.0,
            load_growth_cagr=0.04,
            planning_horizon_years=10,
            discount_rate=0.06,
        ),
    )

    res = await run_substation_deferral(db, owner.id, req)

    assert res.hydrated_from_environment is not None
    prov = res.hydrated_from_environment
    assert prov.environment_id == env.id
    assert prov.lec_count == 2
    assert prov.total_lec_transformer_mva == pytest.approx(50.0)
    assert prov.battery_count == 1
    assert prov.total_battery_power_mw == pytest.approx(6.0)
    assert prov.total_battery_energy_mwh == pytest.approx(18.0)
    assert prov.hydrated_fields == ["transformers", "bess"]
    assert res.configuration["transformer_count"] == 2
    assert res.configuration["compliance_mode"] == "n_minus_1"

    # Foreign user MUST receive 404 (DsoDeferralNotFoundError)
    with pytest.raises(DsoDeferralNotFoundError):
        await run_substation_deferral(db, other.id, req)


@pytest.mark.asyncio
async def test_substation_deferral_single_tx_n_minus_1_raises_validation_error(
    db: AsyncSession,
) -> None:
    owner = await _create_test_user(db, "single-tx@example.com")
    env = await create_environment(
        db,
        owner.id,
        name="Single TX Substation",
        environment_type=EnvironmentType.LEC,
        country=Country.SE,
    )
    await create_lec(
        db,
        env.id,
        LECCreate(name="Sole Transformer", transformer_capacity_kw=20_000.0),
    )
    await create_asset(
        db,
        env.id,
        name="Site BESS",
        asset_type=AssetType.BATTERY,
        capacity_kw=2_000.0,
        storage_kwh=6_000.0,
    )

    req = SubstationDeferralRequest(
        environment_id=env.id,
        load_mw=[10.0, 12.0, 14.0, 11.0],
        compliance_mode="n_minus_1",
        economics=SubstationEconomicsInput(upgrade_capex_eur=3_000_000.0),
    )
    with pytest.raises(DsoDeferralValidationError, match="at least 2 transformers"):
        await run_substation_deferral(db, owner.id, req)


@pytest.mark.asyncio
async def test_dynamic_line_rating_physics_and_parameter_wiring(
    db: AsyncSession,
) -> None:
    user = await _create_test_user(db, "dlr-user@example.com")
    base_req = DynamicLineRatingRequest(
        conductor="drake_795_acsr",
        voltage_kv=110.0,
        ambient_temp_c=[8.0, 9.0, 11.0, 14.0, 16.0, 15.0, 12.0, 9.0],
        wind_speed_m_per_s=[4.5, 5.2, 6.0, 5.5, 4.8, 6.5, 7.2, 5.0],
        wind_angle_deg=[75.0, 80.0, 85.0, 70.0, 65.0, 80.0, 90.0, 75.0],
        solar_irradiance_w_m2=[0.0, 50.0, 250.0, 550.0, 600.0, 350.0, 100.0, 0.0],
        generation_mw=[210.0, 235.0, 250.0, 240.0, 225.0, 260.0, 275.0, 220.0],
        timestep_hours=1.0,
        electricity_price_eur_per_mwh=72.0,
        co2_intensity_kg_per_mwh=280.0,
    )

    res_110 = await run_dynamic_line_rating(db, user.id, base_req)
    assert res_110.dlr_uplift_ratio["mean"] > 1.0
    assert res_110.curtailment_avoided_mwh > 0.0
    assert res_110.redispatch_cost_saved_eur > 0.0
    assert res_110.co2_avoided_tco2 > 0.0
    assert res_110.slr_conservation_error_mwh <= 1e-9
    assert res_110.dlr_conservation_error_mwh <= 1e-9
    assert res_110.timeseries is not None
    assert len(res_110.timeseries["p_dlr_mw"]) == 8

    # Verify voltage_kv maps to engine's voltage_ll_kv (220 kV doubles p_slr_mw)
    res_220 = await run_dynamic_line_rating(
        db,
        user.id,
        base_req.model_copy(update={"voltage_kv": 220.0}),
    )
    assert res_220.p_slr_mw == pytest.approx(res_110.p_slr_mw * 2.0, rel=1e-6)

    # Verify solar_irradiance_w_m2 maps to engine's q_solar_w_per_m2
    res_high_sun = await run_dynamic_line_rating(
        db,
        user.id,
        base_req.model_copy(update={"solar_irradiance_w_m2": [1000.0] * 8}),
    )
    assert res_high_sun.dlr_uplift_ratio["mean"] < res_110.dlr_uplift_ratio["mean"]


@pytest.mark.asyncio
async def test_power_quality_harmonics_compensation_and_db_hydration(
    db: AsyncSession,
) -> None:
    owner = await _create_test_user(db, "pq-owner@example.com")
    other = await _create_test_user(db, "pq-other@example.com")
    env = await create_environment(
        db,
        owner.id,
        name="Industrial MV Feeder",
        environment_type=EnvironmentType.LEC,
        country=Country.BE,
    )
    await create_lec(
        db,
        env.id,
        LECCreate(name="MV Substation", transformer_capacity_kw=1250.0),
    )

    req = PowerQualityHarmonicsRequest(
        environment_id=env.id,
        p_kw=[720.0, 850.0, 960.0, 1020.0, 980.0, 890.0, 760.0, 680.0],
        q_kvar=[460.0, 540.0, 620.0, 660.0, 610.0, 550.0, 470.0, 410.0],
        v_ll_kv=10.0,
        s_sc_mva=80.0,
        step_hours=1.0,
        harmonic_spectrum_ratios={5: 0.14, 7: 0.09, 11: 0.05, 13: 0.03},
        reactive_penalty_eur_per_kvarh=0.045,
        energy_price_eur_per_kwh=0.16,
        apparent_demand_charge_eur_per_kva=8.0,
        cap_step_kvar=100.0,
        cap_num_steps=4,
        statcom_max_kvar=250.0,
        apf_max_current_a=20.0,
        apf_efficiency=0.95,
    )

    res = await run_power_quality_harmonics(db, owner.id, req)

    assert res.hydrated_from_environment is not None
    assert res.hydrated_from_environment.hydrated_fields == ["transformer_rated_kva"]
    assert res.baseline["transformer"]["rated_kva"] == pytest.approx(1250.0)
    assert res.mitigation["apf_active"] is True
    assert res.mitigation["reactive_active"] is True
    assert res.delta["total_cost_savings_eur"] > 0.0
    assert res.delta["reactive_penalty_savings_eur"] > 0.0
    assert res.delta["peak_tdd_reduction_pct"] > 0.0
    assert res.delta["peak_thd_v_reduction_pct"] > 0.0
    assert res.delta["peak_k_factor_reduction"] > 0.0
    assert res.reconciliation["reactive_power_balance_max_err_kvar"] <= 1e-6
    assert res.reconciliation["apf_capacity_max_violation_a"] <= 1e-6

    with pytest.raises(DsoDeferralNotFoundError):
        await run_power_quality_harmonics(db, other.id, req)
