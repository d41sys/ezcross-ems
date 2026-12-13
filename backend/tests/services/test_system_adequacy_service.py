"""Unit and DB-hydration service tests for System Adequacy Studio."""

from __future__ import annotations

import math

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import Asset
from app.models.enums import AssetType, Country, EnvironmentType
from app.models.environment import Environment
from app.models.lec import LEC
from app.models.user import User
from app.schemas.system_adequacy import (
    AdequacyBessInput,
    ElccSynergyRequest,
    LdesDunkelflauteRequest,
    TelemetryIntegrityRequest,
    ThermalUnitInput,
    WindAirDensityInput,
    WindIec61400Request,
    WindJensenWakeInput,
    WindShearInput,
)
from app.services import system_adequacy_service
from app.services.system_adequacy_service import (
    SystemAdequacyNotFoundError,
    SystemAdequacyValidationError,
)


def _sample_elcc_profiles(
    horizon: int = 24,
) -> tuple[list[float], list[float], list[float]]:
    load_mw: list[float] = []
    pv_mw: list[float] = []
    wind_mw: list[float] = []
    for h in range(horizon):
        hour = h % 24
        # Evening peak around 18:00-20:00 pushing base 100 MW thermal fleet into positive LOLP
        load = 68.0 + 20.0 * math.sin(math.pi * max(0.0, (hour - 6.0) / 14.0))
        if 17 <= hour <= 21:
            load += 16.0
        load_mw.append(round(load, 3))
        pv = 24.0 * math.sin(math.pi * (hour - 6.0) / 12.0) if 6 <= hour <= 18 else 0.0
        pv_mw.append(round(max(0.0, pv), 3))
        wind = 14.0 + 8.0 * math.cos(2.0 * math.pi * (hour - 2.0) / 24.0)
        wind_mw.append(round(max(0.0, wind), 3))
    return load_mw, pv_mw, wind_mw


def _sample_dunkelflaute_series(horizon: int = 168) -> tuple[list[float], list[float]]:
    prices: list[float] = []
    net_load: list[float] = []
    for t in range(horizon):
        hour = t % 24
        # 48h Dunkelflaute stress window at hours 72..120
        is_dunkelflaute = 72 <= t < 120
        diurnal = 22.0 * math.sin(2.0 * math.pi * (hour - 6.0) / 24.0)
        price = (240.0 if is_dunkelflaute else 58.0) + diurnal
        prices.append(round(max(5.0, price), 2))
        load = (78.0 if is_dunkelflaute else 42.0) + 8.0 * math.sin(
            2.0 * math.pi * (hour - 8.0) / 24.0
        )
        net_load.append(round(max(10.0, load), 2))
    return prices, net_load


def _iec_power_curve() -> list[tuple[float, float]]:
    # Betz-compliant 3.0 MW turbine with D = 126 m (swept area ~12,469 m^2)
    return [
        (0.0, 0.0),
        (3.0, 0.0),
        (4.0, 120.0),
        (6.0, 480.0),
        (8.0, 1180.0),
        (10.0, 2250.0),
        (12.0, 3000.0),
        (25.0, 3000.0),
    ]


def _build_clean_telemetry(
    n_steps: int = 48,
    *,
    inject_soc_drift_start: int | None = None,
    drift_kwh_per_step: float = 0.0,
) -> dict[str, object]:
    dt = 1.0
    eta_ch = 0.95
    eta_dis = 0.95
    e_init = 200.0
    p_load: list[float] = []
    p_pv: list[float] = []
    p_bess_ch: list[float] = []
    p_bess_dis: list[float] = []
    p_grid: list[float] = []
    e_bess: list[float] = []

    soc = e_init
    for t in range(n_steps):
        hour = t % 24
        load = 80.0 + 30.0 * math.sin(2.0 * math.pi * (hour - 7.0) / 24.0)
        pv = 110.0 * math.sin(math.pi * (hour - 6.0) / 12.0) if 6 <= hour <= 18 else 0.0
        ch = 25.0 if 10 <= hour <= 14 else 0.0
        dis = 20.0 if 18 <= hour <= 21 else 0.0
        # Exact KCL balance: p_grid + p_pv + p_bess_dis = p_load + p_bess_ch
        grid = load + ch - pv - dis
        soc = soc + dt * (eta_ch * ch - dis / eta_dis)

        reported_soc = soc
        if inject_soc_drift_start is not None and t >= inject_soc_drift_start:
            reported_soc = soc + drift_kwh_per_step * (t - inject_soc_drift_start + 1)

        p_load.append(round(load, 6))
        p_pv.append(round(pv, 6))
        p_bess_ch.append(round(ch, 6))
        p_bess_dis.append(round(dis, 6))
        p_grid.append(round(grid, 6))
        e_bess.append(round(reported_soc, 6))

    return {
        "p_grid_kw": p_grid,
        "p_load_kw": p_load,
        "p_pv_kw": p_pv,
        "p_bess_ch_kw": p_bess_ch,
        "p_bess_dis_kw": p_bess_dis,
        "e_bess_kwh": e_bess,
        "e_bess_init_kwh": e_init,
        "dt_hours": dt,
        "eta_ch": eta_ch,
        "eta_dis": eta_dis,
        "sigma_kcl_kw": 1.0,
        "sigma_soc_kwh": 1.0,
    }


async def _seed_user_and_environment(
    db: AsyncSession,
    *,
    email: str,
    country: Country = Country.BE,
    pv_kw: float = 2_500.0,
    bess_kw: float = 1_000.0,
    bess_kwh: float = 4_000.0,
    transformer_kw: float = 5_000.0,
) -> tuple[User, Environment]:
    user = User(email=email, password_hash="hashed-password", name="Adequacy Tester")
    db.add(user)
    await db.flush()

    env = Environment(
        name="Hydration Test District",
        environment_type=EnvironmentType.LEC,
        country=country,
        user_id=user.id,
    )
    db.add(env)
    await db.flush()

    db.add(
        Asset(
            name="District PV Array",
            asset_type=AssetType.SOLAR_PV,
            capacity_kw=pv_kw,
            environment_id=env.id,
        )
    )
    db.add(
        Asset(
            name="District BESS",
            asset_type=AssetType.BATTERY,
            capacity_kw=bess_kw,
            storage_kwh=bess_kwh,
            efficiency=0.95,
            environment_id=env.id,
        )
    )
    db.add(
        LEC(
            name="Main Substation LEC",
            transformer_capacity_kw=transformer_kw,
            environment_id=env.id,
        )
    )
    await db.commit()
    return user, env


@pytest.mark.asyncio
async def test_elcc_synergy_and_mw_mwh_db_hydration(db: AsyncSession) -> None:
    user, env = await _seed_user_and_environment(
        db,
        email="elcc-owner@example.com",
        country=Country.BE,
        pv_kw=2_500.0,
        bess_kw=1_000.0,
        bess_kwh=4_000.0,
        transformer_kw=5_000.0,
    )
    other = User(email="elcc-other@example.com", password_hash="x", name="Other")
    db.add(other)
    await db.commit()

    load_mw, pv_mw, wind_mw = _sample_elcc_profiles(24)
    units = [
        ThermalUnitInput(capacity_mw=35.0, forced_outage_rate=0.07, name="CCGT-1"),
        ThermalUnitInput(capacity_mw=35.0, forced_outage_rate=0.07, name="CCGT-2"),
        ThermalUnitInput(capacity_mw=30.0, forced_outage_rate=0.08, name="OCGT-1"),
    ]

    # Direct call with duration_hours-only BESS specification
    direct_req = ElccSynergyRequest(
        load_mw=load_mw,
        units=units,
        pv_profile_mw=pv_mw,
        wind_profile_mw=wind_mw,
        bess=AdequacyBessInput(power_mw=12.0, duration_hours=4.0),
        country_code="NL",
    )
    direct_res = await system_adequacy_service.run_elcc_synergy(
        db, user_id=user.id, request=direct_req
    )
    assert direct_res.portfolio_elcc_mw > 0.0
    assert set(direct_res.standalone_elcc_mw.keys()) == {"pv", "wind", "bess"}
    assert math.isclose(
        direct_res.synergy_bonus_mw,
        direct_res.portfolio_elcc_mw - direct_res.sum_standalone_elcc_mw,
        rel_tol=1e-9,
        abs_tol=1e-9,
    )
    assert direct_res.lole_reduction_hours >= 0.0
    assert direct_res.eens_reduction_mwh >= 0.0
    assert direct_res.hydrated_from_environment is None

    # DB-hydrated call omitting pv_profile_mw, bess, and country_code -> kW/kWh divided by 1000.0
    hydrated_req = ElccSynergyRequest(
        environment_id=env.id,
        load_mw=load_mw,
        units=units,
        wind_profile_mw=wind_mw,
    )
    hydrated_res = await system_adequacy_service.run_elcc_synergy(
        db, user_id=user.id, request=hydrated_req
    )
    meta = hydrated_res.hydrated_from_environment
    assert meta is not None
    assert meta.environment_id == env.id
    assert math.isclose(meta.solar_pv_mw, 2.5, rel_tol=1e-9)
    assert math.isclose(meta.battery_power_mw, 1.0, rel_tol=1e-9)
    assert math.isclose(meta.battery_energy_mwh, 4.0, rel_tol=1e-9)
    assert math.isclose(meta.transformer_capacity_mw or 0.0, 5.0, rel_tol=1e-9)
    assert "pv_profile_mw" in meta.applied_fields
    assert "bess" in meta.applied_fields
    assert "country_code" in meta.applied_fields
    assert math.isclose(hydrated_res.standalone_nameplate_mw["pv"], 2.5, rel_tol=1e-9)
    assert math.isclose(hydrated_res.standalone_nameplate_mw["bess"], 1.0, rel_tol=1e-9)
    assert hydrated_res.baseline_adequacy["country_code"] == "BE"

    # IDOR check: foreign user gets 404
    with pytest.raises(SystemAdequacyNotFoundError):
        await system_adequacy_service.run_elcc_synergy(
            db, user_id=other.id, request=hydrated_req
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("tech", "extra_kwargs"),
    [
        (
            "phs",
            {"volume_max_m3": 1_200_000.0, "head_min_m": 180.0, "head_max_m": 220.0},
        ),
        (
            "flow",
            {"energy_capacity_mwh": 400.0, "eta_charge": 0.85, "eta_discharge": 0.85},
        ),
        (
            "acaes",
            {"cavern_volume_m3": 350_000.0, "p_min_bar": 40.0, "p_max_bar": 75.0},
        ),
    ],
)
async def test_ldes_dunkelflaute_archetypes_and_benchmark(
    db: AsyncSession,
    tech: str,
    extra_kwargs: dict[str, float],
) -> None:
    prices, net_load = _sample_dunkelflaute_series(168)
    req = LdesDunkelflauteRequest(
        technology=tech,  # type: ignore[arg-type]
        prices_eur_per_mwh=prices,
        net_load_mw=net_load,
        grid_import_limit_mw=60.0,
        voll_eur_per_mwh=3_000.0,
        p_charge_max_mw=25.0,
        p_discharge_max_mw=25.0,
        compare_4h_bess=True,
        include_timeseries=True,
        **extra_kwargs,
    )
    res = await system_adequacy_service.run_ldes_dunkelflaute(
        db, user_id=1, request=req
    )
    assert res.technology == tech
    assert abs(res.global_energy_balance_error_mwh) < 1e-6
    assert abs(res.max_step_energy_balance_error_mwh) < 1e-6
    assert res.bess_4h_benchmark is not None
    assert res.cost_savings_vs_no_storage_eur >= 0.0
    assert res.timeseries is not None
    assert len(res.timeseries["soc_mwh"]) == 168


@pytest.mark.asyncio
async def test_wind_iec61400_reconciliation_betz_and_kw_hydration(
    db: AsyncSession,
) -> None:
    user, env = await _seed_user_and_environment(
        db,
        email="wind-owner@example.com",
        transformer_kw=4_500.0,
    )
    wind_speeds = [
        4.5,
        5.2,
        6.8,
        7.5,
        8.9,
        10.4,
        11.8,
        12.6,
        11.2,
        9.8,
        8.4,
        7.1,
        6.3,
        5.8,
        6.9,
        8.2,
        9.6,
        11.1,
        12.2,
        10.7,
        9.1,
        7.6,
        6.4,
        5.5,
    ]
    req = WindIec61400Request(
        environment_id=env.id,
        wind_speeds_m_s=wind_speeds,
        power_curve=_iec_power_curve(),
        timestep_hours=1.0,
        turbine_count=2,
        rotor_diameter_m=126.0,
        shear=WindShearInput(
            method="power_law",
            reference_height_m=50.0,
            hub_height_m=100.0,
            shear_exponent=0.14,
        ),
        air_density=WindAirDensityInput(
            regulation_type="pitch_regulated",
            temperature_c=10.0,
            altitude_m=20.0,
        ),
        jensen_wake=WindJensenWakeInput(
            thrust_coefficient_ct=0.8,
            downwind_distances_m=[630.0],
            terrain="onshore",
        ),
        include_timeseries=True,
    )
    res = await system_adequacy_service.run_wind_iec61400(
        db, user_id=user.id, request=req
    )
    assert res.all_reconciled is True
    assert abs(res.reconciliation_error_kwh) < 1e-6
    assert res.betz_compliant is True
    assert res.net_energy_kwh > 0.0
    assert res.curtailed_energy_kwh > 0.0
    assert res.gross_power_kw_series is not None
    assert len(res.gross_power_kw_series) == len(wind_speeds)
    assert res.hydrated_from_environment is not None
    assert "curtailment_limit_kw" in res.hydrated_from_environment.applied_fields
    assert math.isclose(res.max_net_power_kw, 4_500.0, rel_tol=1e-6)


@pytest.mark.asyncio
async def test_telemetry_integrity_clean_vs_stealth_drift_and_hydration(
    db: AsyncSession,
) -> None:
    user, env = await _seed_user_and_environment(
        db,
        email="telemetry-owner@example.com",
        pv_kw=200.0,
        bess_kw=80.0,
        bess_kwh=400.0,
        transformer_kw=250.0,
    )

    clean_payload = _build_clean_telemetry(48)
    clean_req = TelemetryIntegrityRequest(
        environment_id=env.id,
        **clean_payload,  # type: ignore[arg-type]
    )
    clean_res = await system_adequacy_service.run_telemetry_integrity(
        db, user_id=user.id, request=clean_req
    )
    assert clean_res.anomaly_count == 0
    assert clean_res.dominant_fault_overall == "none"
    assert clean_res.hydrated_from_environment is not None
    assert "p_pv_max_kw" in clean_res.hydrated_from_environment.applied_fields
    assert "soc_max_kwh" in clean_res.hydrated_from_environment.applied_fields

    # Injected subtle SoC stealth drift (+1.6 kWh/step from step 20 onward)
    drift_payload = _build_clean_telemetry(
        48,
        inject_soc_drift_start=20,
        drift_kwh_per_step=1.6,
    )
    drift_req = TelemetryIntegrityRequest(
        **drift_payload,  # type: ignore[arg-type]
        k_slack=0.5,
        h_threshold=4.5,
    )
    drift_res = await system_adequacy_service.run_telemetry_integrity(
        db, user_id=user.id, request=drift_req
    )
    assert drift_res.anomaly_count > 0
    assert any(drift_res.statistical["cusum_alarms"])
    assert drift_res.reconstructed_e_bess is not None
    assert len(drift_res.reconstructed_e_bess) == 48


@pytest.mark.asyncio
async def test_elcc_zero_base_risk_surfaces_422_validation_error(
    db: AsyncSession,
) -> None:
    # Oversized 100% reliable thermal fleet with no target_lole_hours -> ValueError -> 422
    req = ElccSynergyRequest(
        load_mw=[10.0, 12.0, 11.0, 9.0],
        units=[ThermalUnitInput(capacity_mw=500.0, forced_outage_rate=0.0)],
        pv_profile_mw=[0.0, 5.0, 4.0, 0.0],
        wind_profile_mw=[3.0, 3.0, 3.0, 3.0],
    )
    with pytest.raises(SystemAdequacyValidationError):
        await system_adequacy_service.run_elcc_synergy(db, user_id=1, request=req)
