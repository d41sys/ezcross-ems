"""Service-layer tests for stochastic CVaR dispatch, grid-forming BESS, and FBMC coupling."""

from __future__ import annotations

import math

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_password
from app.models.asset import Asset
from app.models.enums import AssetType, Country, EnvironmentType
from app.models.environment import Environment
from app.models.lec import LEC
from app.models.user import User
from app.schemas.stochastic_stability import (
    ColocatedIbrInput,
    FbmcBidInput,
    FbmcCnecInput,
    FbmcPeriodInput,
    FbmcZonalRequest,
    FbmcZoneBidsInput,
    FrequencyEventInput,
    GridFormingBessRequest,
    StochasticBatteryConfig,
    StochasticCvarRequest,
    StochasticScenarioInput,
    WeakGridInput,
)
from app.services.stochastic_stability_service import (
    StochasticStabilityNotFoundError,
    StochasticStabilityValidationError,
    run_fbmc_zonal,
    run_grid_forming_bess,
    run_stochastic_cvar,
)


def _sample_stochastic_request(
    *,
    environment_id: int | None = None,
    include_battery: bool = True,
) -> StochasticCvarRequest:
    da_imp = [0.08, 0.09, 0.14, 0.24, 0.28, 0.22, 0.15, 0.10]
    da_exp = [0.06, 0.07, 0.11, 0.20, 0.24, 0.18, 0.12, 0.08]
    imb_def_calm = [0.12, 0.13, 0.20, 0.34, 0.38, 0.30, 0.22, 0.15]
    imb_sur_calm = [0.04, 0.05, 0.08, 0.14, 0.16, 0.12, 0.09, 0.06]
    imb_def_spike = [0.16, 0.18, 0.32, 0.65, 0.85, 0.55, 0.30, 0.18]
    imb_sur_spike = [0.02, 0.03, 0.05, 0.10, 0.12, 0.08, 0.06, 0.04]

    return StochasticCvarRequest(
        environment_id=environment_id,
        dt_hours=1.0,
        grid_import_limit_kw=None if environment_id is not None else 500.0,
        grid_export_limit_kw=None if environment_id is not None else 500.0,
        battery=(
            StochasticBatteryConfig(
                capacity_kwh=200.0,
                max_charge_kw=100.0,
                max_discharge_kw=100.0,
            )
            if include_battery
            else None
        ),
        da_import_price_eur_per_kwh=da_imp,
        da_export_price_eur_per_kwh=da_exp,
        scenarios=[
            StochasticScenarioInput(
                scenario_id="calm_sunny",
                probability=0.50,
                demand_kw=[45.0, 50.0, 65.0, 80.0, 85.0, 75.0, 60.0, 50.0],
                pv_kw=[0.0, 10.0, 45.0, 70.0, 60.0, 35.0, 10.0, 0.0],
                imb_deficit_price_eur_per_kwh=imb_def_calm,
                imb_surplus_price_eur_per_kwh=imb_sur_calm,
            ),
            StochasticScenarioInput(
                scenario_id="cloudy_moderate",
                probability=0.30,
                demand_kw=[55.0, 62.0, 85.0, 110.0, 115.0, 95.0, 75.0, 60.0],
                pv_kw=[0.0, 4.0, 18.0, 28.0, 22.0, 12.0, 4.0, 0.0],
                imb_deficit_price_eur_per_kwh=imb_def_calm,
                imb_surplus_price_eur_per_kwh=imb_sur_calm,
            ),
            StochasticScenarioInput(
                scenario_id="peak_price_spike",
                probability=0.20,
                demand_kw=[70.0, 85.0, 120.0, 165.0, 175.0, 140.0, 105.0, 80.0],
                pv_kw=[0.0, 2.0, 8.0, 12.0, 10.0, 5.0, 1.0, 0.0],
                imb_deficit_price_eur_per_kwh=imb_def_spike,
                imb_surplus_price_eur_per_kwh=imb_sur_spike,
            ),
        ],
        risk_aversion=0.50,
        cvar_alpha=0.80,
        include_pareto_frontier=True,
        pareto_lambdas=[0.0, 0.25, 0.5, 0.75, 1.0],
    )


def _sample_gfm_request(
    *,
    environment_id: int | None = None,
    explicit_sizing: bool = True,
) -> GridFormingBessRequest:
    prices = [
        42.0,
        35.0,
        30.0,
        28.0,
        32.0,
        48.0,
        75.0,
        110.0,
        125.0,
        95.0,
        70.0,
        55.0,
        45.0,
        40.0,
        52.0,
        85.0,
        130.0,
        155.0,
        140.0,
        115.0,
        88.0,
        65.0,
        50.0,
        44.0,
    ]
    return GridFormingBessRequest(
        environment_id=environment_id,
        prices_eur_per_mwh=prices,
        dt_hours=1.0,
        p_rated_mw=10.0 if explicit_sizing else None,
        e_capacity_mwh=20.0 if explicit_sizing else None,
        h_vsm_s=6.0,
        p_headroom_mw=3.0 if explicit_sizing else None,
        soc_min=0.10,
        soc_max=0.90,
        soc_init=0.50,
        soc_reserve_lo=0.10,
        soc_reserve_hi=0.10,
        gfm_tariff_eur_per_mw_h=14.0,
        gfm_tariff_eur_per_mvas_h=1.8,
        include_timeseries=True,
        frequency_event=FrequencyEventInput(
            delta_p_mw=-12.0,
            s_sys_mva=80.0,
            h_sys_s=2.0,
            dt_s=0.02,
            duration_s=8.0,
            include_timeseries=True,
        ),
        weak_grid=WeakGridInput(
            s_sc_mva=15.0,
            v_poc_kv=20.0,
            x_over_r_ratio=5.0,
            colocated_ibrs=[ColocatedIbrInput(p_mw=6.0, interaction_factor=0.6)],
        ),
    )


def _sample_fbmc_request(*, environment_id: int | None = None) -> FbmcZonalRequest:
    # Constrained CNEC: F_max=500, F_ref=260, FRM=40 => raw RAM=200 MW < 350 MW (70% MinRAM).
    # Omitting ram_mw lets the engine derive RAM cleanly without consistency mismatch.
    cnecs = [
        FbmcCnecInput(
            cnec_id="CNEC_DE_NL_1",
            ptdf={"DE": 0.6, "NL": -0.3, "BE": -0.3},
            f_max_mw=500.0,
            f_ref_mw=260.0,
            frm_mw=40.0,
            fav_mw=0.0,
        ),
        FbmcCnecInput(
            cnec_id="CNEC_NL_BE_1",
            ptdf={"DE": 0.2, "NL": 0.4, "BE": -0.6},
            f_max_mw=400.0,
            f_ref_mw=120.0,
            frm_mw=30.0,
            fav_mw=0.0,
        ),
    ]
    periods = []
    for hour in range(4):
        de_wind_mw = 650.0 + hour * 40.0
        periods.append(
            FbmcPeriodInput(
                period_id=f"H{hour:02d}",
                zonal_bids={
                    "DE": FbmcZoneBidsInput(
                        supply=[
                            FbmcBidInput(price_eur_mwh=20.0, quantity_mw=de_wind_mw),
                            FbmcBidInput(price_eur_mwh=55.0, quantity_mw=400.0),
                        ],
                        demand=[
                            FbmcBidInput(price_eur_mwh=180.0, quantity_mw=300.0),
                        ],
                    ),
                    "NL": FbmcZoneBidsInput(
                        supply=[
                            FbmcBidInput(price_eur_mwh=75.0, quantity_mw=250.0),
                            FbmcBidInput(price_eur_mwh=120.0, quantity_mw=300.0),
                        ],
                        demand=[
                            FbmcBidInput(price_eur_mwh=200.0, quantity_mw=420.0),
                        ],
                    ),
                    "BE": FbmcZoneBidsInput(
                        supply=[
                            FbmcBidInput(price_eur_mwh=90.0, quantity_mw=200.0),
                            FbmcBidInput(price_eur_mwh=145.0, quantity_mw=350.0),
                        ],
                        demand=[
                            FbmcBidInput(price_eur_mwh=210.0, quantity_mw=380.0),
                        ],
                    ),
                },
            )
        )
    return FbmcZonalRequest(
        environment_id=environment_id,
        zones=["DE", "NL", "BE"],
        cnecs=cnecs,
        periods=periods,
        mtu_hours=1.0,
        minram_fraction=0.70,
        include_period_details=True,
    )


async def _create_user_and_env(
    db: AsyncSession,
    email: str,
    *,
    battery_kw: float = 500.0,
    battery_kwh: float = 1000.0,
    transformer_kw: float = 800.0,
) -> tuple[User, Environment]:
    user = User(
        email=email,
        password_hash=hash_password("testpassword123"),
        name="Test Operator",
    )
    db.add(user)
    await db.flush()

    env = Environment(
        user_id=user.id,
        name="Eindhoven Microgrid",
        environment_type=EnvironmentType.LEC,
        country=Country.NL,
    )
    db.add(env)
    await db.flush()

    db.add(
        Asset(
            name="Community BESS",
            asset_type=AssetType.BATTERY,
            capacity_kw=battery_kw,
            storage_kwh=battery_kwh,
            efficiency=0.94,
            environment_id=env.id,
        )
    )
    db.add(
        LEC(
            name="Main Feeder LEC",
            transformer_capacity_kw=transformer_kw,
            environment_id=env.id,
        )
    )
    await db.commit()
    return user, env


@pytest.mark.asyncio
async def test_run_stochastic_cvar_physics_and_pareto(db: AsyncSession) -> None:
    req = _sample_stochastic_request()
    res = await run_stochastic_cvar(db, user_id=1, request=req)

    assert res.status == "optimal"
    assert res.hydrated_from_environment is None
    assert res.stochastic_value["evpi_eur"] >= -1e-9
    assert res.stochastic_value["vss_eur"] >= -1e-9
    assert res.risk_comparison["cvar_reduction_eur"] >= -1e-9
    assert res.risk_comparison["expected_cost_premium_eur"] >= -1e-9
    assert res.pareto_frontier is not None
    assert res.pareto_frontier["is_expected_cost_monotone"] is True
    assert res.pareto_frontier["is_cvar_monotone"] is True
    assert len(res.pareto_frontier["points"]) == 5


@pytest.mark.asyncio
async def test_run_stochastic_cvar_hydrates_kw_kwh_from_owned_env(
    db: AsyncSession,
) -> None:
    user, env = await _create_user_and_env(
        db,
        "stoch-owner@example.com",
        battery_kw=250.0,
        battery_kwh=500.0,
        transformer_kw=600.0,
    )
    req = _sample_stochastic_request(environment_id=int(env.id), include_battery=False)
    res = await run_stochastic_cvar(db, user_id=int(user.id), request=req)

    assert res.hydrated_from_environment is not None
    assert res.hydrated_from_environment.environment_id == int(env.id)
    assert "battery" in res.hydrated_from_environment.hydrated_fields
    assert "grid_import_limit_kw" in res.hydrated_from_environment.hydrated_fields
    assert res.hydrated_from_environment.total_battery_power_kw == pytest.approx(250.0)
    assert res.hydrated_from_environment.total_battery_energy_kwh == pytest.approx(
        500.0
    )
    assert res.hydrated_from_environment.transformer_capacity_kw == pytest.approx(600.0)


@pytest.mark.asyncio
async def test_run_grid_forming_bess_physics_and_mw_mwh_hydration(
    db: AsyncSession,
) -> None:
    user, env = await _create_user_and_env(
        db, "gfm-owner@example.com", battery_kw=1500.0, battery_kwh=3000.0
    )

    # Standalone physics & frequency / weak-grid check
    standalone = await run_grid_forming_bess(
        db, user_id=int(user.id), request=_sample_gfm_request()
    )
    assert (
        standalone.min_guaranteed_power_headroom_mw >= standalone.p_headroom_mw - 1e-6
    )
    assert standalone.timeseries is not None
    assert standalone.frequency_event_comparison is not None
    assert standalone.frequency_event_comparison["gfm_dominates_rocof"] is True
    assert (
        standalone.frequency_event_comparison["gfm"]["rocof_500ms_abs_hz_per_s"]
        < standalone.frequency_event_comparison["gfl"]["rocof_500ms_abs_hz_per_s"]
    )
    assert standalone.weak_grid_screening is not None
    assert standalone.weak_grid_screening["scr"] == pytest.approx(15.0 / 10.0)
    assert standalone.gfm_power_service_revenue_eur == pytest.approx(3.0 * 14.0 * 24.0)
    assert standalone.gfm_inertia_service_revenue_eur == pytest.approx(
        60.0 * 1.8 * 24.0
    )

    # DB hydration strictly converts kW/kWh -> MW/MWh by dividing by 1000.0
    hydrated = await run_grid_forming_bess(
        db,
        user_id=int(user.id),
        request=_sample_gfm_request(environment_id=int(env.id), explicit_sizing=False),
    )
    assert hydrated.p_rated_mw == pytest.approx(1.5)
    assert hydrated.e_capacity_mwh == pytest.approx(3.0)
    assert hydrated.min_guaranteed_power_headroom_mw >= hydrated.p_headroom_mw - 1e-6
    assert hydrated.hydrated_from_environment is not None
    assert "p_rated_mw" in hydrated.hydrated_from_environment.hydrated_fields
    assert "e_capacity_mwh" in hydrated.hydrated_from_environment.hydrated_fields


@pytest.mark.asyncio
async def test_run_fbmc_zonal_minram_welfare_dominance(db: AsyncSession) -> None:
    user, env = await _create_user_and_env(db, "fbmc-owner@example.com")
    res = await run_fbmc_zonal(
        db,
        user_id=int(user.id),
        request=_sample_fbmc_request(environment_id=int(env.id)),
    )

    iso_w = float(res.isolated_kpis["total_welfare_eur"])
    fbmc_w = float(res.fbmc_kpis["total_welfare_eur"])
    minram_w = float(res.minram70_kpis["total_welfare_eur"])
    assert math.isfinite(iso_w) and math.isfinite(fbmc_w) and math.isfinite(minram_w)
    assert minram_w >= fbmc_w - 1e-6
    assert fbmc_w >= iso_w - 1e-6
    assert res.baseline_deltas["minram70_vs_fbmc_welfare_gain_eur"] > 0.0
    assert res.minram_compliance["non_compliant_cnec_observations"] > 0
    assert res.hydrated_from_environment is not None
    assert res.hydrated_from_environment.country == "NL"


@pytest.mark.asyncio
async def test_foreign_environment_rejected_with_not_found(db: AsyncSession) -> None:
    owner, env = await _create_user_and_env(db, "real-owner@example.com")
    intruder = User(
        email="other-user@example.com",
        password_hash=hash_password("testpassword123"),
        name="Other User",
    )
    db.add(intruder)
    await db.commit()
    assert int(intruder.id) != int(owner.id)

    with pytest.raises(StochasticStabilityNotFoundError):
        await run_stochastic_cvar(
            db, int(intruder.id), _sample_stochastic_request(environment_id=int(env.id))
        )
    with pytest.raises(StochasticStabilityNotFoundError):
        await run_grid_forming_bess(
            db, int(intruder.id), _sample_gfm_request(environment_id=int(env.id))
        )
    with pytest.raises(StochasticStabilityNotFoundError):
        await run_fbmc_zonal(
            db, int(intruder.id), _sample_fbmc_request(environment_id=int(env.id))
        )


@pytest.mark.asyncio
async def test_fbmc_mismatched_explicit_ram_raises_validation_error(
    db: AsyncSession,
) -> None:
    req = _sample_fbmc_request()
    req.cnecs[0].ram_mw = 999.0  # Does not match 500 - 260 - 40 + 0 = 200
    with pytest.raises(StochasticStabilityValidationError):
        await run_fbmc_zonal(db, user_id=1, request=req)
