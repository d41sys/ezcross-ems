"""Integration tests for /api/v1/ev-depot/* endpoints against PostgreSQL."""

from __future__ import annotations

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import create_access_token, hash_password
from app.models.asset import Asset
from app.models.enums import AssetType, Country, EnvironmentType
from app.models.environment import Environment
from app.models.lec import LEC
from app.models.user import User


async def _get_auth_user(db: AsyncSession, auth_client: AsyncClient) -> User:
    email = getattr(auth_client, "_test_user_email")
    result = await db.execute(select(User).where(User.email == email))
    return result.scalar_one()


async def _seed_depot_environment(
    db: AsyncSession,
    *,
    user_id: int,
    name: str = "Depot Integration Site",
    transformer_kw: float = 150.0,
    charger_powers: list[float] | None = None,
    battery_kwh: float = 400.0,
    battery_kw: float = 200.0,
) -> Environment:
    env = Environment(
        name=name,
        environment_type=EnvironmentType.LEC,
        country=Country.NL,
        latitude=51.44,
        longitude=5.47,
        user_id=user_id,
    )
    db.add(env)
    await db.flush()

    db.add(
        LEC(
            name=f"{name} Transformer",
            transformer_capacity_kw=transformer_kw,
            environment_id=env.id,
        )
    )
    for idx, kw in enumerate(charger_powers or [22.0, 22.0, 22.0, 22.0]):
        db.add(
            Asset(
                name=f"EV Charger {idx + 1}",
                asset_type=AssetType.EV_CHARGER,
                capacity_kw=kw,
                environment_id=env.id,
            )
        )
    if battery_kwh > 0.0:
        db.add(
            Asset(
                name="Depot BESS Booster",
                asset_type=AssetType.BATTERY,
                capacity_kw=battery_kw,
                storage_kwh=battery_kwh,
                efficiency=0.95,
                environment_id=env.id,
            )
        )
    await db.commit()
    await db.refresh(env)
    return env


@pytest.mark.asyncio
async def test_ev_depot_endpoints_require_authentication(client: AsyncClient) -> None:
    sim_resp = await client.post("/api/v1/ev-depot/simulate", json={})
    afir_resp = await client.post("/api/v1/ev-depot/afir-booster-sizing", json={})
    assert sim_resp.status_code == 401
    assert afir_resp.status_code == 401


@pytest.mark.asyncio
async def test_simulate_ev_depot_with_db_environment_hydration(
    auth_client: AsyncClient,
    db: AsyncSession,
) -> None:
    user = await _get_auth_user(db, auth_client)
    env = await _seed_depot_environment(
        db,
        user_id=user.id,
        transformer_kw=90.0,
        charger_powers=[22.0, 22.0, 22.0, 22.0],
    )

    prices = [
        0.10,
        0.10,
        0.10,
        0.12,
        0.15,
        0.20,
        0.24,
        0.28,
        0.46,
        0.50,
        0.48,
        0.42,
        0.20,
        0.12,
        0.10,
        0.10,
    ]
    payload = {
        "environment_id": env.id,
        "horizon_steps": 16,
        "timestep_hours": 1.0,
        "strategy": "price_v2g",
        "v2g_enabled": True,
        "base_load_kw": [20.0] * 8 + [45.0, 50.0, 48.0, 40.0, 20.0, 15.0, 15.0, 15.0],
        "price_eur_per_kwh": prices,
        "v2g_degradation_cost_eur_per_kwh": 0.02,
        "sessions": [
            {
                "session_id": f"van-{i}",
                "battery_capacity_kwh": 64.0,
                "arrival_soc": 0.50,
                "target_soc": 0.85,
                "v2g_min_soc": 0.25,
                "p_v2g_max_kw": 11.0,
                "arrival_step": 6,
                "departure_step": 16,
            }
            for i in range(4)
        ],
    }

    resp = await auth_client.post("/api/v1/ev-depot/simulate", json=payload)
    assert resp.status_code == 200, resp.text
    data = resp.json()

    assert data["hydration"]["environment_id"] == env.id
    assert data["hydration"]["ev_charger_count"] == 4
    assert data["hydration"]["lec_transformer_capacity_kw"] == pytest.approx(90.0)
    assert data["p_site_max_kw"] == [90.0] * 16
    assert data["energy_reconciled"] is True
    assert data["site_cap_respected"] is True
    assert data["smart"]["total_v2g_discharge_kwh"] > 0.0
    assert data["comparison"]["cost_savings_eur"] > 0.0
    assert len(data["smart"]["session_results"]) == 4
    assert data["smart"]["ocpp_charging_profile"]["charging_rate_unit"] == "kW"


@pytest.mark.asyncio
async def test_afir_booster_sizing_with_db_hydration(
    auth_client: AsyncClient,
    db: AsyncSession,
) -> None:
    user = await _get_auth_user(db, auth_client)
    env = await _seed_depot_environment(
        db,
        user_id=user.id,
        name="Corridor EV Hub",
        transformer_kw=400.0,
        charger_powers=[300.0, 300.0],
        battery_kwh=500.0,
        battery_kw=250.0,
    )

    payload = {
        "environment_id": env.id,
        "charging_demand_kw": [
            100.0,
            120.0,
            180.0,
            320.0,
            560.0,
            620.0,
            480.0,
            260.0,
            180.0,
            140.0,
            110.0,
            90.0,
        ],
        "dt_hours": 1.0,
        "spot_price_eur_per_kwh": [
            0.10,
            0.11,
            0.14,
            0.22,
            0.34,
            0.38,
            0.30,
            0.22,
            0.18,
            0.15,
            0.12,
            0.10,
        ],
        "peak_demand_charge_eur_per_kw": 10.0,
        "auto_size_bess": True,
        "corridor_tier": "ten_t_core",
        "milestone_year": 2027,
        "evaluate_ldv": True,
        "evaluate_hdv": False,
    }

    resp = await auth_client.post("/api/v1/ev-depot/afir-booster-sizing", json=payload)
    assert resp.status_code == 200, resp.text
    data = resp.json()

    assert data["hydration"]["environment_id"] == env.id
    assert data["hydration"]["ev_charger_count"] == 2
    assert data["bess_sizing"]["feasible"] is True
    assert data["bess_sizing"]["min_bess_power_kw"] == pytest.approx(220.0)
    assert data["baseline_delta"]["unserved_energy_avoided_kwh"] > 0.0
    assert data["baseline_delta"]["booster_unserved_kwh"] == pytest.approx(
        0.0, abs=1e-6
    )
    assert data["baseline_delta"]["afir_compliant_without_booster"] is False
    assert data["baseline_delta"]["afir_compliant_with_booster"] is True
    assert data["baseline_delta"]["afir_unlocked_by_booster"] is True


@pytest.mark.asyncio
async def test_foreign_environment_returns_404_on_both_endpoints(
    auth_client: AsyncClient,
    db: AsyncSession,
) -> None:
    other_user = User(
        email="other-depot-owner@example.com",
        password_hash=hash_password("otherpassword123"),
        name="Other Owner",
    )
    db.add(other_user)
    await db.flush()
    other_env = await _seed_depot_environment(
        db,
        user_id=other_user.id,
        name="Foreign Secret Depot",
        transformer_kw=250.0,
    )
    # Sanity check: other_user exists & can mint a token, while auth_client cannot access other_env
    assert create_access_token(str(other_user.id))

    sim_resp = await auth_client.post(
        "/api/v1/ev-depot/simulate",
        json={
            "environment_id": other_env.id,
            "horizon_steps": 8,
            "p_site_max_kw": 100.0,
            "sessions": [
                {
                    "session_id": "s1",
                    "battery_capacity_kwh": 60.0,
                    "arrival_soc": 0.3,
                    "target_soc": 0.8,
                    "p_charge_max_kw": 11.0,
                    "arrival_step": 0,
                    "departure_step": 8,
                }
            ],
        },
    )
    assert sim_resp.status_code == 404

    afir_resp = await auth_client.post(
        "/api/v1/ev-depot/afir-booster-sizing",
        json={
            "environment_id": other_env.id,
            "charging_demand_kw": [100.0, 200.0, 300.0, 150.0],
            "dt_hours": 1.0,
            "grid_import_cap_kw": 250.0,
            "spot_price_eur_per_kwh": 0.2,
        },
    )
    assert afir_resp.status_code == 404

    missing_resp = await auth_client.post(
        "/api/v1/ev-depot/simulate",
        json={
            "environment_id": 999999,
            "horizon_steps": 8,
            "p_site_max_kw": 100.0,
            "sessions": [
                {
                    "session_id": "s1",
                    "battery_capacity_kwh": 60.0,
                    "arrival_soc": 0.3,
                    "target_soc": 0.8,
                    "p_charge_max_kw": 11.0,
                    "arrival_step": 0,
                    "departure_step": 8,
                }
            ],
        },
    )
    assert missing_resp.status_code == 404


@pytest.mark.asyncio
async def test_invalid_payloads_return_422(auth_client: AsyncClient) -> None:
    bad_session_key = await auth_client.post(
        "/api/v1/ev-depot/simulate",
        json={
            "horizon_steps": 8,
            "p_site_max_kw": 80.0,
            "sessions": [
                {
                    "session_id": "s1",
                    "battery_capacity_kwh": 60.0,
                    "initial_soc": 0.3,
                    "target_soc": 0.8,
                    "p_charge_max_kw": 11.0,
                    "arrival_step": 0,
                    "departure_step": 8,
                }
            ],
        },
    )
    assert bad_session_key.status_code == 422

    bad_window = await auth_client.post(
        "/api/v1/ev-depot/simulate",
        json={
            "horizon_steps": 8,
            "p_site_max_kw": 80.0,
            "sessions": [
                {
                    "session_id": "s1",
                    "battery_capacity_kwh": 60.0,
                    "arrival_soc": 0.3,
                    "target_soc": 0.8,
                    "p_charge_max_kw": 11.0,
                    "arrival_step": 6,
                    "departure_step": 4,
                }
            ],
        },
    )
    assert bad_window.status_code == 422
