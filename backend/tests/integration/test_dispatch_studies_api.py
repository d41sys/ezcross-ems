"""Integration tests for /api/v1/dispatch-studies endpoints against digires_test."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.models.asset import Asset
from app.models.building import Building
from app.models.building_timeseries import BuildingTimeSeries
from app.models.enums import (
    AlgorithmType,
    AssetType,
    BuildingType,
    Country,
    EnvironmentType,
    ProfileKind,
    ScenarioStrategy,
    SimulationScope,
    SimulationStatus,
)
from app.models.environment import Environment
from app.models.scenario import Scenario
from app.models.simulation import Simulation
from app.models.strategy import Strategy
from app.models.user import User
from tests.conftest import TestSession


async def _register_user_headers(
    client: AsyncClient, prefix: str = "dispatch"
) -> tuple[dict[str, str], int]:
    unique = uuid.uuid4().hex[:8]
    email = f"{prefix}-{unique}@example.com"
    resp = await client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": "testpassword123",
            "name": f"User {unique}",
        },
    )
    assert resp.status_code == 201, resp.text
    token = resp.json()["access_token"]
    async with TestSession() as session:
        user = (
            await session.execute(select(User).where(User.email == email))
        ).scalar_one()
        return {"Authorization": f"Bearer {token}"}, user.id


async def _seed_environment_and_simulation(
    user_id: int,
    *,
    with_dispatch: bool = True,
    with_timeseries: bool = False,
) -> tuple[int, int]:
    async with TestSession() as session:
        env = Environment(
            name="Eindhoven Flex Testbed",
            description="Test district for rolling-horizon studies",
            environment_type=EnvironmentType.LEC,
            country=Country.NL,
            latitude=51.4486,
            longitude=5.4907,
            user_id=user_id,
        )
        session.add(env)
        await session.flush()

        building = Building(
            name="Vertigo Hub",
            building_type=BuildingType.OFFICE,
            floor_area_m2=4500.0,
            is_energy_hub=True,
            connected_to_network=True,
            environment_id=env.id,
        )
        session.add(building)
        await session.flush()

        pv_asset = Asset(
            name="Roof PV Array",
            asset_type=AssetType.SOLAR_PV,
            capacity_kw=60.0,
            storage_kwh=None,
            efficiency=0.21,
            environment_id=env.id,
            building_id=building.id,
        )
        bess_asset = Asset(
            name="District BESS",
            asset_type=AssetType.BATTERY,
            capacity_kw=50.0,
            storage_kwh=200.0,
            efficiency=0.95,
            environment_id=env.id,
            building_id=building.id,
        )
        session.add_all([pv_asset, bess_asset])

        if with_timeseries:
            session.add_all(
                [
                    BuildingTimeSeries(
                        building_id=building.id,
                        kind=ProfileKind.DEMAND,
                        year=2025,
                        cadence_minutes=60,
                        unit="kW",
                        values=[22.0, 24.0, 30.0, 28.0, 35.0, 32.0],
                        row_count=6,
                    ),
                    BuildingTimeSeries(
                        building_id=building.id,
                        kind=ProfileKind.PV,
                        year=2025,
                        cadence_minutes=60,
                        unit="kW",
                        values=[0.0, 12.0, 40.0, 45.0, 18.0, 2.0],
                        row_count=6,
                    ),
                ]
            )

        scenario = Scenario(
            name="DA Baseline Scenario",
            strategy=ScenarioStrategy.BALANCED,
            parameters={"capex_eur": 85000.0},
            environment_id=env.id,
        )
        session.add(scenario)
        await session.flush()

        strategy = Strategy(
            name="MILP Day-Ahead",
            scenario_id=scenario.id,
            scope=SimulationScope.NETWORK,
            algorithm=AlgorithmType.MILP,
            parameters={},
        )
        session.add(strategy)
        await session.flush()

        dispatch_rows: list[dict[str, Any]] | None
        if with_dispatch:
            dispatch_rows = [
                {
                    "hour": 0,
                    "pv_kw": 0.0,
                    "battery_charge_kw": 0.0,
                    "battery_discharge_kw": 0.0,
                    "grid_import_kw": 20.0,
                    "grid_export_kw": 0.0,
                    "battery_soc": 0.5,
                },
                {
                    "hour": 1,
                    "pv_kw": 10.0,
                    "battery_charge_kw": 0.0,
                    "battery_discharge_kw": 0.0,
                    "grid_import_kw": 12.0,
                    "grid_export_kw": 0.0,
                    "battery_soc": 0.5,
                },
                {
                    "hour": 2,
                    "pv_kw": 42.0,
                    "battery_charge_kw": 10.0,
                    "battery_discharge_kw": 0.0,
                    "grid_import_kw": 0.0,
                    "grid_export_kw": 6.0,
                    "battery_soc": 0.55,
                },
                {
                    "hour": 3,
                    "pv_kw": 48.0,
                    "battery_charge_kw": 15.0,
                    "battery_discharge_kw": 0.0,
                    "grid_import_kw": 0.0,
                    "grid_export_kw": 8.0,
                    "battery_soc": 0.62,
                },
                {
                    "hour": 4,
                    "pv_kw": 15.0,
                    "battery_charge_kw": 0.0,
                    "battery_discharge_kw": 12.0,
                    "grid_import_kw": 14.0,
                    "grid_export_kw": 0.0,
                    "battery_soc": 0.56,
                },
                {
                    "hour": 5,
                    "pv_kw": 2.0,
                    "battery_charge_kw": 0.0,
                    "battery_discharge_kw": 10.0,
                    "grid_import_kw": 20.0,
                    "grid_export_kw": 0.0,
                    "battery_soc": 0.51,
                },
            ]
        else:
            dispatch_rows = []

        sim = Simulation(
            strategy_id=strategy.id,
            status=SimulationStatus.COMPLETED,
            algorithm_used="MILP",
            horizon_hours=6,
            pv_factor=1.0,
            bess_factor=1.0,
            dispatch=dispatch_rows,
            forecast_data={
                "demand": [20.0, 22.0, 26.0, 25.0, 41.0, 32.0],
                "pv": [0.0, 10.0, 42.0, 48.0, 15.0, 2.0],
                "tariffs": {
                    "import_prices": [0.18, 0.20, 0.22, 0.22, 0.34, 0.30],
                    "export_prices": [0.06, 0.06, 0.07, 0.07, 0.08, 0.08],
                },
            },
        )
        session.add(sim)
        await session.commit()
        return env.id, sim.id


def _direct_rolling_payload(*, is_sample_preset: bool = False) -> dict[str, Any]:
    return {
        "committed_schedule_kw": [20.0, 15.0, -5.0, -10.0, 25.0, 30.0],
        "actual_load_kw": [24.0, 18.0, 20.0, 16.0, 42.0, 36.0],
        "actual_pv_kw": [0.0, 8.0, 44.0, 46.0, 10.0, 0.0],
        "forecast_load_kw": [20.0, 17.0, 21.0, 18.0, 38.0, 33.0],
        "forecast_pv_kw": [0.0, 9.0, 38.0, 42.0, 14.0, 1.0],
        "timestep_minutes": 60.0,
        "lookahead_steps": 3,
        "bess": {
            "capacity_kwh": 120.0,
            "max_charge_kw": 40.0,
            "max_discharge_kw": 40.0,
            "min_soc": 0.1,
            "max_soc": 0.9,
            "initial_soc": 0.5,
            "charge_efficiency": 0.95,
            "discharge_efficiency": 0.95,
        },
        "grid_import_limit_kw": 38.0,
        "grid_export_limit_kw": 0.0,
        "imbalance_price_eur_per_mwh": [110.0, 110.0, 140.0, 140.0, 220.0, 180.0],
        "retail_tariff_eur_per_mwh": 260.0,
        "co2_kg_per_kwh": 0.25,
        "baseline_label": "uncontrolled_baseline",
        "is_sample_preset": is_sample_preset,
        "seed": 42,
    }


def _direct_intraday_payload() -> dict[str, Any]:
    return {
        "da_demand_forecast_kw": [20.0, 22.0, 24.0, 28.0, 35.0, 30.0],
        "da_pv_forecast_kw": [0.0, 8.0, 30.0, 36.0, 12.0, 2.0],
        "id_demand_forecast_kw": [22.0, 25.0, 26.0, 26.0, 42.0, 34.0],
        "id_pv_forecast_kw": [0.0, 6.0, 20.0, 44.0, 8.0, 1.0],
        "actual_demand_kw": [23.0, 26.0, 25.0, 27.0, 44.0, 35.0],
        "actual_pv_kw": [0.0, 5.0, 18.0, 45.0, 7.0, 0.0],
        "da_import_price_eur_per_kwh": [0.16, 0.18, 0.15, 0.14, 0.28, 0.24],
        "da_export_price_eur_per_kwh": [0.07, 0.07, 0.06, 0.06, 0.09, 0.08],
        "imb_deficit_price_eur_per_kwh": [0.32, 0.35, 0.30, 0.28, 0.55, 0.45],
        "imb_surplus_price_eur_per_kwh": [0.03, 0.03, 0.02, 0.02, 0.05, 0.04],
        "id_ask_price_eur_per_kwh": [0.21, 0.22, 0.20, 0.18, 0.34, 0.29],
        "id_bid_price_eur_per_kwh": [0.12, 0.13, 0.11, 0.10, 0.20, 0.17],
        "id_liquidity_limit_kw": 30.0,
        "id_fee_eur_per_kwh": 0.002,
        "bess": {
            "capacity_kwh": 100.0,
            "max_charge_kw": 35.0,
            "max_discharge_kw": 35.0,
            "charge_efficiency": 0.95,
            "discharge_efficiency": 0.95,
            "soc_min_kwh": 10.0,
            "soc_max_kwh": 90.0,
            "soc_init_kwh": 50.0,
            "enforce_cyclic_soc": False,
            "degradation_cost_eur_per_kwh": 0.01,
        },
        "dt_hours": 1.0,
        "voll_eur_per_kwh": 10.0,
        "order_book_probe": {
            "requested_kw": 12.0,
            "dt_hours": 1.0,
            "ask_tiers": [
                {"price_eur_per_kwh": 0.20, "volume_kw": 8.0},
                {"price_eur_per_kwh": 0.24, "volume_kw": 10.0},
            ],
            "bid_tiers": [
                {"price_eur_per_kwh": 0.15, "volume_kw": 10.0},
            ],
            "id_fee_eur_per_kwh": 0.002,
            "gate_open": True,
        },
    }


@pytest.mark.asyncio
async def test_dispatch_studies_require_authentication(client: AsyncClient) -> None:
    r1 = await client.post(
        "/api/v1/dispatch-studies/rolling-horizon", json=_direct_rolling_payload()
    )
    r2 = await client.post(
        "/api/v1/dispatch-studies/intraday-redispatch", json=_direct_intraday_payload()
    )
    r3 = await client.post(
        "/api/v1/dispatch-studies/study-manifest",
        json={
            "site_config": {"name": "demo"},
            "dataset_version": "v1",
            "dataset_hash": "abc",
            "algorithm_id": "rh",
            "baseline_id": "base",
            "seed": 1,
            "horizon_steps": 24,
            "timestep_minutes": 60.0,
        },
    )
    assert r1.status_code == 401
    assert r2.status_code == 401
    assert r3.status_code == 401


@pytest.mark.asyncio
async def test_rolling_horizon_direct_mode_scorecard_and_deterministic_manifest(
    client: AsyncClient,
) -> None:
    headers, _ = await _register_user_headers(client, "rh-direct")
    payload = _direct_rolling_payload(is_sample_preset=True)

    resp1 = await client.post(
        "/api/v1/dispatch-studies/rolling-horizon", headers=headers, json=payload
    )
    resp2 = await client.post(
        "/api/v1/dispatch-studies/rolling-horizon", headers=headers, json=payload
    )

    assert resp1.status_code == 200, resp1.text
    assert resp2.status_code == 200, resp2.text
    data1 = resp1.json()
    data2 = resp2.json()

    assert data1["data_source"] == "sample_preset"
    assert data1["horizon_steps"] == 6
    assert data1["summary"]["zero_export_violations"] == 0
    assert data1["summary"]["soc_violations"] == 0
    assert data1["summary"]["deviation_reduction_pct"] > 0.0
    assert data1["scorecard"]["revenue_streams"]["streams_separated"] is True
    assert "avoided_cost_eur" in data1["scorecard"]["revenue_streams"]
    assert "market_revenue_eur" in data1["scorecard"]["revenue_streams"]

    sha1 = data1["manifest"]["study_fingerprint_sha256"]
    sha2 = data2["manifest"]["study_fingerprint_sha256"]
    assert len(sha1) == 64
    assert sha1 == sha2

    # Re-hashing via /study-manifest with returned algorithm_params must match SHA-256 identically
    rehash_resp = await client.post(
        "/api/v1/dispatch-studies/study-manifest",
        headers=headers,
        json={
            "site_hash": data1["manifest"]["site_hash"],
            "dataset_version": data1["manifest"]["dataset_version"],
            "dataset_hash": data1["manifest"]["dataset_hash"],
            "algorithm_id": data1["manifest"]["algorithm_id"],
            "algorithm_params": data1["algorithm_params"],
            "baseline_id": data1["manifest"]["baseline_id"],
            "seed": data1["manifest"]["seed"],
            "horizon_steps": data1["manifest"]["horizon_steps"],
            "timestep_minutes": data1["manifest"]["timestep_minutes"],
        },
    )
    assert rehash_resp.status_code == 200, rehash_resp.text
    rehash_data = rehash_resp.json()
    assert (
        rehash_data["algorithm_params_hash"]
        == data1["manifest"]["algorithm_params_hash"]
    )
    assert rehash_data["study_fingerprint_sha256"] == sha1

    # Browser JSON.stringify turns integral floats (120.0, 40.0, 0.0) into JSON integers (120, 40, 0)
    js_roundtrip_params = {
        "lookahead_steps": 3,
        "bess": {
            "capacity_kwh": 120,
            "max_charge_kw": 40,
            "max_discharge_kw": 40,
            "min_soc": 0.1,
            "max_soc": 0.9,
            "initial_soc": 0.5,
            "charge_efficiency": 0.95,
            "discharge_efficiency": 0.95,
        },
        "grid_import_limit_kw": 38,
        "grid_export_limit_kw": 0,
        "co2_kg_per_kwh": 0.25,
    }
    js_rehash_resp = await client.post(
        "/api/v1/dispatch-studies/study-manifest",
        headers=headers,
        json={
            "site_hash": data1["manifest"]["site_hash"],
            "dataset_version": data1["manifest"]["dataset_version"],
            "dataset_hash": data1["manifest"]["dataset_hash"],
            "algorithm_id": data1["manifest"]["algorithm_id"],
            "algorithm_params": js_roundtrip_params,
            "baseline_id": data1["manifest"]["baseline_id"],
            "seed": data1["manifest"]["seed"],
            "horizon_steps": data1["manifest"]["horizon_steps"],
            "timestep_minutes": 60,
        },
    )
    assert js_rehash_resp.status_code == 200, js_rehash_resp.text
    assert (
        js_rehash_resp.json()["algorithm_params_hash"]
        == data1["manifest"]["algorithm_params_hash"]
    )
    assert js_rehash_resp.json()["study_fingerprint_sha256"] == sha1

    # Mutating seed must change SHA-256 fingerprint
    mutated = {**payload, "seed": 99}
    resp3 = await client.post(
        "/api/v1/dispatch-studies/rolling-horizon", headers=headers, json=mutated
    )
    assert resp3.status_code == 200
    assert resp3.json()["manifest"]["study_fingerprint_sha256"] != sha1


@pytest.mark.asyncio
async def test_rolling_horizon_simulation_hydration_refuses_empty_and_enforces_ownership(
    client: AsyncClient,
) -> None:
    owner_headers, owner_id = await _register_user_headers(client, "rh-owner")
    other_headers, _ = await _register_user_headers(client, "rh-other")

    env_id, sim_id = await _seed_environment_and_simulation(
        owner_id, with_dispatch=True
    )
    _, empty_sim_id = await _seed_environment_and_simulation(
        owner_id, with_dispatch=False
    )

    # Real DB simulation hydration with explicit forecast perturbation
    resp = await client.post(
        "/api/v1/dispatch-studies/rolling-horizon",
        headers=owner_headers,
        json={
            "simulation_id": sim_id,
            "load_error_pct": 12.5,
            "pv_error_pct": -15.0,
            "lookahead_steps": 3,
            "grid_export_limit_kw": 0.0,
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["data_source"] == "database_simulation"
    assert body["environment_id"] == env_id
    assert body["simulation_id"] == sim_id
    assert body["horizon_steps"] == 6
    assert any("BATTERY" in note for note in body["hydration_notes"])
    assert any("load_error_pct=+12.5%" in note for note in body["hydration_notes"])
    assert body["summary"]["zero_export_violations"] == 0

    # Empty dispatch MUST be refused with 422 (never fabricate zeros)
    empty_resp = await client.post(
        "/api/v1/dispatch-studies/rolling-horizon",
        headers=owner_headers,
        json={"simulation_id": empty_sim_id},
    )
    assert empty_resp.status_code == 422

    # Foreign user MUST get 404 on simulation_id and environment_id
    foreign_sim = await client.post(
        "/api/v1/dispatch-studies/rolling-horizon",
        headers=other_headers,
        json={"simulation_id": sim_id},
    )
    assert foreign_sim.status_code == 404

    foreign_env = await client.post(
        "/api/v1/dispatch-studies/rolling-horizon",
        headers=other_headers,
        json={
            "environment_id": env_id,
            "committed_schedule_kw": [10.0, 10.0],
            "actual_load_kw": [12.0, 11.0],
            "actual_pv_kw": [0.0, 2.0],
        },
    )
    assert foreign_env.status_code == 404


@pytest.mark.asyncio
async def test_rolling_horizon_environment_hydration_with_building_timeseries(
    client: AsyncClient,
) -> None:
    headers, user_id = await _register_user_headers(client, "rh-envts")
    env_id, _ = await _seed_environment_and_simulation(
        user_id, with_dispatch=False, with_timeseries=True
    )

    resp = await client.post(
        "/api/v1/dispatch-studies/rolling-horizon",
        headers=headers,
        json={
            "environment_id": env_id,
            "committed_schedule_kw": [20.0, 10.0, -5.0, -10.0, 18.0, 28.0],
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["data_source"] == "database_environment_with_user_series"
    assert data["environment_id"] == env_id
    assert data["horizon_steps"] == 6
    assert any("BuildingTimeSeries" in n for n in data["hydration_notes"])

    # Missing committed_schedule_kw in env-only mode -> 422
    bad = await client.post(
        "/api/v1/dispatch-studies/rolling-horizon",
        headers=headers,
        json={"environment_id": env_id},
    )
    assert bad.status_code == 422


@pytest.mark.asyncio
async def test_intraday_redispatch_direct_and_db_simulation_hydration(
    client: AsyncClient,
) -> None:
    owner_headers, owner_id = await _register_user_headers(client, "id-owner")
    other_headers, _ = await _register_user_headers(client, "id-other")
    env_id, sim_id = await _seed_environment_and_simulation(
        owner_id, with_dispatch=True
    )

    # 1. Direct payload + order-book clearing probe
    direct_resp = await client.post(
        "/api/v1/dispatch-studies/intraday-redispatch",
        headers=owner_headers,
        json=_direct_intraday_payload(),
    )
    assert direct_resp.status_code == 200, direct_resp.text
    direct_data = direct_resp.json()
    assert direct_data["data_source"] == "user_supplied"
    assert direct_data["horizon_steps"] == 6
    benchmarks = direct_data["benchmarks"]
    assert (
        benchmarks["id_and_rt_redispatch"]["total_cost_eur"]
        <= benchmarks["hold_da_baseline"]["total_cost_eur"] + 1e-6
    )
    assert (
        benchmarks["perfect_foresight_oracle"]["total_cost_eur"]
        <= benchmarks["id_and_rt_redispatch"]["total_cost_eur"] + 1e-6
    )
    assert direct_data["order_book_clearing"] is not None
    assert direct_data["order_book_clearing"]["filled_buy_kw"] == pytest.approx(12.0)

    # 2. DB simulation hydration (BESS auto-hydrated & converted to kWh!)
    sim_resp = await client.post(
        "/api/v1/dispatch-studies/intraday-redispatch",
        headers=owner_headers,
        json={
            "simulation_id": sim_id,
            "id_demand_forecast_kw": [21.0, 24.0, 27.0, 27.0, 44.0, 35.0],
            "id_pv_forecast_kw": [0.0, 8.0, 34.0, 40.0, 12.0, 1.0],
            "actual_demand_kw": [22.0, 25.0, 28.0, 28.0, 45.0, 36.0],
            "actual_pv_kw": [0.0, 7.0, 32.0, 38.0, 11.0, 0.0],
            "imb_deficit_price_eur_per_kwh": [0.34, 0.36, 0.35, 0.35, 0.52, 0.48],
            "imb_surplus_price_eur_per_kwh": [0.04, 0.04, 0.03, 0.03, 0.06, 0.05],
            "id_ask_price_eur_per_kwh": [0.22, 0.24, 0.25, 0.25, 0.38, 0.34],
            "id_bid_price_eur_per_kwh": [0.12, 0.13, 0.12, 0.12, 0.22, 0.18],
            "id_liquidity_limit_kw": 25.0,
        },
    )
    assert sim_resp.status_code == 200, sim_resp.text
    sim_data = sim_resp.json()
    assert sim_data["data_source"] == "database_simulation"
    assert sim_data["environment_id"] == env_id
    assert sim_data["simulation_id"] == sim_id
    # Initial SoC of 200 kWh BESS at 50% must be 100.0 kWh (proves kWh conversion, not 0.5)
    assert sim_data["stage3_realtime"]["bess_soc_kwh"][0] == pytest.approx(100.0)

    # 3. Tenant isolation: foreign user gets 404
    foreign = await client.post(
        "/api/v1/dispatch-studies/intraday-redispatch",
        headers=other_headers,
        json={"simulation_id": sim_id},
    )
    assert foreign.status_code == 404


@pytest.mark.asyncio
async def test_study_manifest_environment_hydration_and_tenant_isolation(
    client: AsyncClient,
) -> None:
    owner_headers, owner_id = await _register_user_headers(client, "manifest-owner")
    other_headers, _ = await _register_user_headers(client, "manifest-other")
    env_id, _ = await _seed_environment_and_simulation(owner_id, with_dispatch=False)

    req_body = {
        "environment_id": env_id,
        "dataset_version": "digires-2026.1",
        "dataset_hash": "a" * 64,
        "algorithm_id": "rolling_horizon_dispatch_v1",
        "algorithm_params": {"lookahead_steps": 4, "bess_eta": 0.95},
        "baseline_id": "uncontrolled_baseline",
        "seed": 42,
        "horizon_steps": 24,
        "timestep_minutes": 60.0,
    }
    r1 = await client.post(
        "/api/v1/dispatch-studies/study-manifest", headers=owner_headers, json=req_body
    )
    r2 = await client.post(
        "/api/v1/dispatch-studies/study-manifest", headers=owner_headers, json=req_body
    )
    assert r1.status_code == 200, r1.text
    assert r2.status_code == 200, r2.text
    sha1 = r1.json()["study_fingerprint_sha256"]
    assert len(sha1) == 64
    assert sha1 == r2.json()["study_fingerprint_sha256"]

    # Mutating DB assets in the environment must change site_hash & study_fingerprint_sha256
    async with TestSession() as session:
        session.add(
            Asset(
                name="Expansion PV",
                asset_type=AssetType.SOLAR_PV,
                capacity_kw=25.0,
                environment_id=env_id,
            )
        )
        await session.commit()

    r3 = await client.post(
        "/api/v1/dispatch-studies/study-manifest", headers=owner_headers, json=req_body
    )
    assert r3.status_code == 200
    assert r3.json()["site_hash"] != r1.json()["site_hash"]
    assert r3.json()["study_fingerprint_sha256"] != sha1

    # Foreign user & non-existent ID must return 404
    r_foreign = await client.post(
        "/api/v1/dispatch-studies/study-manifest", headers=other_headers, json=req_body
    )
    assert r_foreign.status_code == 404

    r_missing = await client.post(
        "/api/v1/dispatch-studies/study-manifest",
        headers=owner_headers,
        json={**req_body, "environment_id": 999999},
    )
    assert r_missing.status_code == 404
