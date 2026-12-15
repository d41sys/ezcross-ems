"""Service-layer tests for Heavy Industry & Offshore Hybrid Export Studio."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import Asset
from app.models.enums import AssetType, Country, EnvironmentType
from app.models.environment import Environment
from app.models.lec import LEC
from app.models.user import User
from app.models.workspace import Workspace
from app.schemas.heavy_industry_offshore import (
    KilnTmpPortfolioRequest,
    OffshoreHybridParkRequest,
    SmelterEafInterruptibleRequest,
)
from app.services.heavy_industry_offshore_service import (
    KW_TO_MW,
    EnvironmentNotFoundError,
    HeavyIndustryValidationError,
    run_kiln_tmp_portfolio,
    run_offshore_hybrid_park,
    run_smelter_eaf_interruptible,
)


def _sample_kiln_tmp_payload(**overrides: Any) -> dict[str, Any]:
    elec_24 = [
        38.0,
        32.0,
        26.0,
        22.0,
        24.0,
        34.0,
        62.0,
        96.0,
        118.0,
        108.0,
        86.0,
        68.0,
        58.0,
        52.0,
        64.0,
        88.0,
        125.0,
        148.0,
        142.0,
        118.0,
        92.0,
        74.0,
        56.0,
        44.0,
    ]
    data: dict[str, Any] = {
        "electricity_prices_eur_per_mwh": elec_24,
        "gas_prices_eur_per_mwh": 42.0,
        "dt_h": 1.0,
        "feeder_cap_mw": 46.0,
        "tmp": {
            "pulp_draw_adt_per_h": 11.0,
            "specific_energy_mwh_per_adt": 2.1,
            "min_refiner_load_mw": 12.0,
            "max_refiner_load_mw": 38.0,
            "standby_power_mw": 3.0,
            "chest_min_adt": 40.0,
            "chest_max_adt": 340.0,
            "chest_initial_adt": 160.0,
            "chest_terminal_min_adt": 155.0,
            "chest_terminal_max_adt": 220.0,
            "steam_recovery_mwh_th_per_mwh_e": 0.62,
            "steam_value_eur_per_mwh_th": 32.0,
        },
        "kiln": {
            "dry_mass_tonnes": 140.0,
            "initial_moisture": 0.36,
            "critical_moisture": 0.18,
            "equilibrium_moisture": 0.02,
            "target_final_moisture": 0.055,
            "electric_max_thermal_mw": 14.0,
            "electric_cop": 2.6,
            "gas_max_thermal_mw": 16.0,
            "gas_efficiency": 0.88,
            "max_product_temp_c": 160.0,
            "thermal_resistance_c_per_mw": 5.0,
            "baseline_fuel_mode": "gas_first",
        },
    }
    data.update(overrides)
    return data


def _sample_smelter_eaf_payload(**overrides: Any) -> dict[str, Any]:
    prices_24 = [
        -12.0,
        -8.0,
        14.0,
        22.0,
        30.0,
        48.0,
        82.0,
        115.0,
        134.0,
        118.0,
        92.0,
        74.0,
        58.0,
        52.0,
        68.0,
        96.0,
        138.0,
        165.0,
        152.0,
        124.0,
        94.0,
        72.0,
        46.0,
        28.0,
    ]
    event_mask = [False] * 16 + [True, True, True] + [False] * 5
    data: dict[str, Any] = {
        "smelter": {
            "potline": {
                "n_pots": 200,
                "nominal_power_mw": 285.0,
                "min_power_mw": 225.0,
                "max_power_mw": 320.0,
                "t_freeze_c": 940.0,
                "t_max_c": 980.0,
                "thermal_capacitance_mwh_per_c": 14.0,
                "heat_loss_ua_mw_per_c": 0.156,
                "ramp_rate_mw_per_min": 120.0,
            },
            "electricity_prices_eur_per_mwh": prices_24,
            "dt_hours": 1.0,
            "initial_bath_temp_c": 960.0,
            "thermal_reserve_margin_c": 3.0,
            "terminal_bath_temp_min_c": 958.0,
            "terminal_bath_temp_max_c": 966.0,
            "production_opportunity_cost_eur_per_mwh": 12.0,
            "overcurrent_wear_cost_eur_per_mwh": 8.0,
            "fcr_capacity_price_eur_per_mw_h": 14.0,
            "mfrr_up_capacity_price_eur_per_mw_h": 8.0,
            "mfrr_down_capacity_price_eur_per_mw_h": 5.0,
        },
        "eaf": {
            "electricity_prices_eur_per_mwh": prices_24,
            "dt_hours": 1.0,
            "tonnes_per_heat": 110.0,
            "target_heats": 6,
            "heat_modes": [
                {
                    "name": "fast_melt",
                    "power_profile_mw": [72.0, 92.0],
                    "overhead_eur": 0.0,
                },
                {
                    "name": "eco_melt",
                    "power_profile_mw": [54.0, 58.0, 52.0],
                    "overhead_eur": 350.0,
                },
            ],
            "min_turnaround_steps": 1,
            "idle_power_mw": 2.5,
            "base_site_load_mw": 8.0,
            "transformer_cap_mw": 110.0,
            "peak_demand_charge_eur_per_mw": 180.0,
            "interruptible_event_mask": event_mask,
            "event_power_cap_mw": 3.0,
            "event_payment_eur_per_mwh": 95.0,
            "interruptible_reserve_price_eur_per_mw_h": 6.5,
        },
    }
    data.update(overrides)
    return data


def _sample_offshore_payload(**overrides: Any) -> dict[str, Any]:
    wind_24 = [
        13.2,
        13.8,
        14.1,
        13.5,
        12.6,
        11.8,
        10.5,
        9.2,
        8.4,
        7.8,
        8.6,
        10.2,
        11.8,
        12.9,
        13.6,
        14.2,
        13.4,
        11.6,
        10.4,
        9.8,
        11.0,
        12.2,
        13.0,
        13.5,
    ]
    irr_24 = [
        0.0,
        0.0,
        0.0,
        0.0,
        0.0,
        45.0,
        180.0,
        360.0,
        540.0,
        690.0,
        780.0,
        820.0,
        790.0,
        710.0,
        580.0,
        410.0,
        220.0,
        75.0,
        10.0,
        0.0,
        0.0,
        0.0,
        0.0,
        0.0,
    ]
    spot_24 = [
        -15.0,
        -10.0,
        12.0,
        18.0,
        28.0,
        45.0,
        76.0,
        108.0,
        122.0,
        95.0,
        68.0,
        52.0,
        46.0,
        48.0,
        62.0,
        92.0,
        128.0,
        154.0,
        142.0,
        116.0,
        88.0,
        64.0,
        38.0,
        18.0,
    ]
    data: dict[str, Any] = {
        "generation": {
            "wind_speed_m_s": wind_24,
            "wind_rated_mw": 320.0,
            "fpv_dc_capacity_mw": 75.0,
            "fpv_ac_capacity_mw": 70.0,
            "irradiance_w_m2": irr_24,
            "ambient_temp_c": 14.0,
            "sea_surface_temp_c": 11.0,
            "significant_wave_height_m": 1.2,
        },
        "cable": {
            "technology": "hvac",
            "voltage_kv": 220.0,
            "cable_length_km": 65.0,
            "n_circuits": 1,
            "rated_current_a": 720.0,
            "resistance_ohm_per_km": 0.032,
            "capacitance_uf_per_km": 0.18,
            "reactive_compensation_fraction": 0.5,
            "export_pwl_segments": 8,
        },
        "spot_price_eur_per_mwh": spot_24,
        "dt_hours": 1.0,
        "electrolyser": {
            "location": "offshore",
            "max_power_mw": 110.0,
            "nominal_load_fraction": 0.85,
            "sec_nominal_kwh_per_kg": 51.0,
            "sec_overload_kwh_per_kg": 56.0,
            "h2_price_eur_per_kg": 4.4,
            "var_om_eur_per_kg": 0.22,
        },
        "bess": {
            "capacity_mwh": 160.0,
            "min_soc_mwh": 16.0,
            "max_soc_mwh": 152.0,
            "initial_soc_mwh": 64.0,
            "terminal_min_soc_mwh": 48.0,
            "terminal_max_soc_mwh": 152.0,
            "max_charge_mw": 60.0,
            "max_discharge_mw": 60.0,
            "charge_efficiency": 0.94,
            "discharge_efficiency": 0.94,
            "charge_degradation_eur_per_mwh": 1.5,
            "discharge_degradation_eur_per_mwh": 1.5,
        },
        "h2_buffer": {
            "capacity_kg": 18000.0,
            "min_inventory_kg": 1500.0,
            "max_inventory_kg": 17500.0,
            "initial_inventory_kg": 4000.0,
            "max_injection_kg_per_h": 2500.0,
            "max_withdrawal_kg_per_h": 2500.0,
            "h2_offtake_price_eur_per_kg": [4.2] * 12 + [4.9] * 8 + [4.3] * 4,
        },
        "economics": {
            "discount_rate": 0.07,
            "project_lifetime_years": 25,
            "fpv_capex_eur": 55_000_000.0,
            "bess_capex_eur": 48_000_000.0,
            "electrolyser_capex_eur": 115_000_000.0,
            "h2_buffer_capex_eur": 9_000_000.0,
            "electrolyser_fixed_om_eur_per_yr": 2_400_000.0,
            "bess_fixed_om_eur_per_yr": 750_000.0,
            "fpv_fixed_om_eur_per_yr": 950_000.0,
        },
    }
    data.update(overrides)
    return data


async def _create_user_and_env(
    db: AsyncSession,
    *,
    email: str,
    country: Country = Country.NL,
    transformer_kw: float | None = None,
    solar_pv_kw: float | None = None,
    battery_kw: float | None = None,
    battery_kwh: float | None = None,
    with_workspace_revoked: bool = False,
) -> tuple[User, Environment]:
    user = User(email=email, password_hash="hashed-test-password", name=email)
    db.add(user)
    await db.flush()

    workspace_id: int | None = None
    if with_workspace_revoked:
        ws = Workspace(name="Revoked WS", slug=f"ws-{user.id}", owner_id=user.id)
        db.add(ws)
        await db.flush()
        workspace_id = ws.id
        # Intentionally do NOT add WorkspaceMember for user (simulating revocation)

    env = Environment(
        name=f"Site {email}",
        environment_type=EnvironmentType.LEC,
        country=country,
        user_id=user.id,
        workspace_id=workspace_id,
    )
    db.add(env)
    await db.flush()

    if transformer_kw is not None:
        db.add(
            LEC(
                name="Primary Substation",
                transformer_capacity_kw=transformer_kw,
                environment_id=env.id,
            )
        )
    if solar_pv_kw is not None:
        db.add(
            Asset(
                name="Marine FPV Array",
                asset_type=AssetType.SOLAR_PV,
                capacity_kw=solar_pv_kw,
                environment_id=env.id,
            )
        )
    if battery_kw is not None:
        db.add(
            Asset(
                name="Platform BESS",
                asset_type=AssetType.BATTERY,
                capacity_kw=battery_kw,
                storage_kwh=battery_kwh,
                efficiency=0.93,
                environment_id=env.id,
            )
        )
    await db.commit()
    await db.refresh(env)
    return user, env


@pytest.mark.asyncio
async def test_kiln_tmp_service_baseline_savings_and_feasibility_guard(
    db: AsyncSession,
) -> None:
    req = KilnTmpPortfolioRequest.model_validate(_sample_kiln_tmp_payload())
    res = await run_kiln_tmp_portfolio(db, req, user_id=1)

    assert res.status == "optimal"
    assert res.hydrated_from_environment is None
    assert res.kpis["cost_savings_eur"] > 1000.0
    assert res.kpis["production_quota_met"] is True
    assert res.kpis["moisture_spec_met"] is True
    assert res.kpis["temp_safety_met"] is True
    assert res.kpis["feeder_cap_met"] is True

    # Small residential LEC (500 kW = 0.5 MW) must trigger feasibility guard & retain scenario cap
    owner, small_env = await _create_user_and_env(
        db, email="small-kiln@example.com", country=Country.SE, transformer_kw=500.0
    )
    req_small = KilnTmpPortfolioRequest.model_validate(
        _sample_kiln_tmp_payload(environment_id=small_env.id)
    )
    res_small = await run_kiln_tmp_portfolio(db, req_small, user_id=owner.id)
    assert res_small.hydrated_from_environment is not None
    assert res_small.hydrated_from_environment.kw_to_mw_factor == KW_TO_MW
    assert "feeder_cap_mw" not in res_small.hydrated_from_environment.applied_fields
    assert any(
        "retained scenario feeder capacity" in n.lower()
        for n in res_small.hydrated_from_environment.notes
    )
    assert res_small.kpis["cost_savings_eur"] > 0.0

    # Industrial-scale LEC (55,000 kW = 55.0 MW) hydrates feeder_cap_mw in MW
    owner2, big_env = await _create_user_and_env(
        db, email="big-kiln@example.com", country=Country.BE, transformer_kw=55_000.0
    )
    req_big = KilnTmpPortfolioRequest.model_validate(
        _sample_kiln_tmp_payload(environment_id=big_env.id)
    )
    res_big = await run_kiln_tmp_portfolio(db, req_big, user_id=owner2.id)
    assert res_big.hydrated_from_environment is not None
    assert res_big.hydrated_from_environment.applied_fields["feeder_cap_mw"] == 55.0
    assert (
        res_big.hydrated_from_environment.applied_fields[
            "grid_emission_factor_tco2_per_mwh"
        ]
        == 0.165
    )


@pytest.mark.asyncio
async def test_smelter_eaf_service_key_presence_safety_and_hydration(
    db: AsyncSession,
) -> None:
    # Verify target_tonnes XOR target_heats works without None-key trap
    payload_tonnes = _sample_smelter_eaf_payload()
    payload_tonnes["eaf"].pop("target_heats")
    payload_tonnes["eaf"]["target_tonnes"] = 550.0
    payload_tonnes["eaf"].pop("heat_modes")
    payload_tonnes["eaf"].pop("interruptible_event_mask")
    payload_tonnes["smelter"].pop("potline")

    req = SmelterEafInterruptibleRequest.model_validate(payload_tonnes)
    res = await run_smelter_eaf_interruptible(db, req, user_id=1)

    assert res.smelter is not None
    assert res.smelter_headroom is not None
    assert res.eaf is not None
    assert res.portfolio_kpis["net_cost_savings_eur"] > 0.0
    assert res.portfolio_kpis["max_dispatch_economics_parity_error_eur"] < 1e-6

    # Verify DB hydration with small vs large transformer
    owner, small_env = await _create_user_and_env(
        db, email="eaf-small@example.com", country=Country.NL, transformer_kw=2_000.0
    )
    req_small = SmelterEafInterruptibleRequest.model_validate(
        _sample_smelter_eaf_payload(environment_id=small_env.id)
    )
    res_small = await run_smelter_eaf_interruptible(db, req_small, user_id=owner.id)
    assert res_small.hydrated_from_environment is not None
    assert (
        "eaf.transformer_cap_mw"
        not in res_small.hydrated_from_environment.applied_fields
    )
    assert any(
        "retained scenario transformer capacity" in n.lower()
        for n in res_small.hydrated_from_environment.notes
    )

    owner2, big_env = await _create_user_and_env(
        db, email="eaf-big@example.com", country=Country.SE, transformer_kw=120_000.0
    )
    req_big = SmelterEafInterruptibleRequest.model_validate(
        _sample_smelter_eaf_payload(environment_id=big_env.id)
    )
    res_big = await run_smelter_eaf_interruptible(db, req_big, user_id=owner2.id)
    assert res_big.hydrated_from_environment is not None
    assert (
        res_big.hydrated_from_environment.applied_fields["eaf.transformer_cap_mw"]
        == 120.0
    )
    assert (
        res_big.hydrated_from_environment.applied_fields[
            "smelter.grid_carbon_intensity_kg_per_mwh"
        ]
        == 41.0
    )


@pytest.mark.asyncio
async def test_offshore_hybrid_service_savings_and_mw_hydration(
    db: AsyncSession,
) -> None:
    req = OffshoreHybridParkRequest.model_validate(_sample_offshore_payload())
    res = await run_offshore_hybrid_park(db, req, user_id=1)

    assert res.economics["net_revenue_gain_eur"] > 0.0
    assert res.economics["h2_production_tonnes"] > 0.0
    assert res.economics["baseline_dominance_verified"] is True
    assert res.h2_buffer_dispatch is not None

    owner, env = await _create_user_and_env(
        db,
        email="offshore-hyd@example.com",
        country=Country.NL,
        solar_pv_kw=40_000.0,
        battery_kw=30_000.0,
        battery_kwh=90_000.0,
        transformer_kw=250_000.0,
    )
    req_hyd = OffshoreHybridParkRequest.model_validate(
        _sample_offshore_payload(environment_id=env.id)
    )
    res_hyd = await run_offshore_hybrid_park(db, req_hyd, user_id=owner.id)
    assert res_hyd.hydrated_from_environment is not None
    assert res_hyd.hydrated_from_environment.kw_to_mw_factor == KW_TO_MW
    assert (
        res_hyd.hydrated_from_environment.applied_fields[
            "generation.fpv_dc_capacity_mw"
        ]
        == 40.0
    )
    assert res_hyd.hydrated_from_environment.applied_fields["bess.capacity_mwh"] == 90.0
    assert (
        res_hyd.hydrated_from_environment.applied_fields["bess.max_charge_mw"] == 30.0
    )
    assert res_hyd.economics["baseline_dominance_verified"] is True


@pytest.mark.asyncio
async def test_service_enforces_idor_and_workspace_revocation(
    db: AsyncSession,
) -> None:
    owner, env = await _create_user_and_env(
        db, email="owner-idor@example.com", transformer_kw=60_000.0
    )
    other = User(email="intruder@example.com", password_hash="x", name="Intruder")
    db.add(other)
    await db.commit()

    req = KilnTmpPortfolioRequest.model_validate(
        _sample_kiln_tmp_payload(environment_id=env.id)
    )
    with pytest.raises(EnvironmentNotFoundError):
        await run_kiln_tmp_portfolio(db, req, user_id=other.id)

    # Workspace membership revocation must also yield EnvironmentNotFoundError
    revoked_owner, revoked_env = await _create_user_and_env(
        db,
        email="revoked-ws@example.com",
        transformer_kw=60_000.0,
        with_workspace_revoked=True,
    )
    req_rev = KilnTmpPortfolioRequest.model_validate(
        _sample_kiln_tmp_payload(environment_id=revoked_env.id)
    )
    with pytest.raises(EnvironmentNotFoundError):
        await run_kiln_tmp_portfolio(db, req_rev, user_id=revoked_owner.id)

    # Engine infeasibility translates cleanly to HeavyIndustryValidationError
    bad_payload = _sample_kiln_tmp_payload(feeder_cap_mw=1.0)
    bad_req = KilnTmpPortfolioRequest.model_validate(bad_payload)
    with pytest.raises(HeavyIndustryValidationError):
        await run_kiln_tmp_portfolio(db, bad_req, user_id=owner.id)


def test_endpoint_has_no_repository_imports() -> None:
    """AST conformance check: endpoint must stay a thin adapter without repo imports."""
    endpoint_path = (
        Path(__file__).resolve().parents[2]
        / "app"
        / "api"
        / "v1"
        / "endpoints"
        / "heavy_industry_offshore.py"
    )
    tree = ast.parse(endpoint_path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            assert not node.module.startswith("app.repositories"), (
                f"Endpoint must not import repositories: {node.module}"
            )
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith("app.repositories"), (
                    f"Endpoint must not import repositories: {alias.name}"
                )
