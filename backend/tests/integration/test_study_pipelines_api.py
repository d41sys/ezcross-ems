"""Integration tests for /api/v1/study-pipelines endpoints against digires_test."""

from __future__ import annotations

import copy
import json

import pytest
from httpx import AsyncClient

from app.models.asset import Asset
from app.models.building import Building
from app.models.building_timeseries import BuildingTimeSeries
from app.models.enums import AssetType, BuildingType, Country, ProfileKind
from app.models.environment import Environment
from app.models.lec import LEC
from tests.conftest import TestSession


async def _register_and_login(
    client: AsyncClient, email: str, password: str = "testpassword123"
) -> tuple[str, int]:
    reg = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": password, "name": "Pipeline Test User"},
    )
    assert reg.status_code == 201, reg.text
    user_id = int(reg.json()["id"])
    login = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    )
    assert login.status_code == 200, login.text
    return str(login.json()["access_token"]), user_id


async def _seed_environment(
    *,
    user_id: int,
    name: str,
    with_timeseries: bool = True,
) -> int:
    async with TestSession() as session:
        env = Environment(
            name=name,
            country=Country.NL,
            latitude=51.45,
            longitude=5.49,
            user_id=user_id,
        )
        session.add(env)
        await session.flush()

        lec = LEC(
            name=f"{name} LEC",
            transformer_capacity_kw=450.0,
            environment_id=env.id,
        )
        session.add(lec)
        await session.flush()

        bldg = Building(
            name="Main Office",
            building_type=BuildingType.OFFICE,
            floor_area_m2=4000.0,
            environment_id=env.id,
            lec_id=lec.id,
        )
        session.add(bldg)
        await session.flush()

        session.add_all(
            [
                Asset(
                    name="Rooftop PV",
                    asset_type=AssetType.SOLAR_PV,
                    capacity_kw=220.0,
                    efficiency=0.96,
                    environment_id=env.id,
                    building_id=bldg.id,
                ),
                Asset(
                    name="Site BESS",
                    asset_type=AssetType.BATTERY,
                    capacity_kw=140.0,
                    storage_kwh=360.0,
                    efficiency=0.92,
                    environment_id=env.id,
                    building_id=bldg.id,
                ),
                Asset(
                    name="Campus Heat Pump",
                    asset_type=AssetType.HEAT_PUMP,
                    capacity_kw=45.0,
                    efficiency=3.3,
                    environment_id=env.id,
                    building_id=bldg.id,
                ),
            ]
        )

        if with_timeseries:
            demand_vals = [
                round(45.0 + 65.0 * (1.0 if 8 <= (h % 24) <= 18 else 0.2), 2)
                for h in range(72)
            ]
            pv_vals = [
                round(max(0.0, 160.0 * (1.0 - abs((h % 24) - 13) / 6.0)), 2)
                for h in range(72)
            ]
            session.add_all(
                [
                    BuildingTimeSeries(
                        building_id=bldg.id,
                        kind=ProfileKind.DEMAND,
                        year=2024,
                        cadence_minutes=60,
                        unit="kW",
                        values=demand_vals,
                        row_count=len(demand_vals),
                    ),
                    BuildingTimeSeries(
                        building_id=bldg.id,
                        kind=ProfileKind.PV,
                        year=2024,
                        cadence_minutes=60,
                        unit="kW",
                        values=pv_vals,
                        row_count=len(pv_vals),
                    ),
                ]
            )

        await session.commit()
        return int(env.id)


@pytest.mark.asyncio
async def test_study_pipeline_requires_authentication(client: AsyncClient) -> None:
    r1 = await client.post("/api/v1/study-pipelines/run", json={})
    r2 = await client.post(
        "/api/v1/study-pipelines/scorecard",
        json={"baseline": {}, "scenarios": [{"scenario_id": "s1", "pillars": {}}]},
    )
    r3 = await client.post(
        "/api/v1/study-pipelines/replay-verify",
        json={"study_package": {}},
    )
    assert r1.status_code == 401
    assert r2.status_code == 401
    assert r3.status_code == 401


@pytest.mark.asyncio
async def test_study_pipeline_hydrates_db_environment_and_enforces_tenant_isolation(
    client: AsyncClient,
) -> None:
    owner_token, owner_id = await _register_and_login(
        client, "pipeline-owner@example.com"
    )
    other_token, _ = await _register_and_login(client, "pipeline-other@example.com")
    env_ts_id = await _seed_environment(
        user_id=owner_id, name="Eindhoven Living Lab", with_timeseries=True
    )
    env_phys_id = await _seed_environment(
        user_id=owner_id, name="Eindhoven Physics Fallback", with_timeseries=False
    )

    # Owner hydrates environment with BuildingTimeSeries
    res_ts = await client.post(
        "/api/v1/study-pipelines/run",
        headers={"Authorization": f"Bearer {owner_token}"},
        json={"environment_id": env_ts_id, "horizon_hours": 48, "seed": 42},
    )
    assert res_ts.status_code == 200, res_ts.text
    body_ts = res_ts.json()
    assert body_ts["is_sample"] is False
    assert body_ts["site_validation"]["environment_id"] == env_ts_id
    assert body_ts["site_validation"]["overall_valid"] is True
    assert body_ts["profiles_summary"]["load_data_source"] == "database_timeseries"
    assert body_ts["profiles_summary"]["pv_data_source"] == "database_timeseries"
    assert body_ts["dispatch_comparison"]["all_invariants_ok"] is True

    # Owner hydrates environment without BuildingTimeSeries -> physics fallback
    res_phys = await client.post(
        "/api/v1/study-pipelines/run",
        headers={"Authorization": f"Bearer {owner_token}"},
        json={"environment_id": env_phys_id, "horizon_hours": 48, "seed": 42},
    )
    assert res_phys.status_code == 200, res_phys.text
    body_phys = res_phys.json()
    assert body_phys["is_sample"] is False
    assert (
        body_phys["profiles_summary"]["load_data_source"]
        == "database_assets_physics_profile"
    )
    assert body_phys["site_validation"]["overall_valid"] is True

    # Foreign user gets HTTP 404 (strict tenant isolation)
    foreign_res = await client.post(
        "/api/v1/study-pipelines/run",
        headers={"Authorization": f"Bearer {other_token}"},
        json={"environment_id": env_ts_id, "horizon_hours": 48},
    )
    assert foreign_res.status_code == 404


@pytest.mark.asyncio
async def test_zero_export_preset_and_http_replay_verify_roundtrip(
    auth_client: AsyncClient,
) -> None:
    run_res = await auth_client.post(
        "/api/v1/study-pipelines/run",
        json={
            "sample_preset": "nl_congested_zero_export",
            "horizon_hours": 48,
            "seed": 123,
        },
    )
    assert run_res.status_code == 200, run_res.text
    payload = run_res.json()

    assert payload["is_sample"] is True
    assert payload["site_validation"]["grid_export_limit_kw"] == 0.0
    assert (
        payload["dispatch_comparison"]["baseline"]["summary"]["zero_export_violations"]
        == 0
    )
    for cand in payload["dispatch_comparison"]["candidates"]:
        assert cand["summary"]["zero_export_violations"] == 0

    # Round-trip study_package through raw JSON text (exact browser fetch behavior)
    study_pkg = json.loads(json.dumps(payload["study_package"]))
    verify_ok = await auth_client.post(
        "/api/v1/study-pipelines/replay-verify",
        json={"study_package": study_pkg},
    )
    assert verify_ok.status_code == 200, verify_ok.text
    v_body = verify_ok.json()
    assert v_body["signature_valid"] is True
    assert v_body["fingerprint_matches"] is True
    assert v_body["results_identical"] is True
    assert v_body["max_numeric_diff"] == 0.0

    # Tampered signature -> signature_valid=False
    verify_bad_sig = await auth_client.post(
        "/api/v1/study-pipelines/replay-verify",
        json={
            "study_package": study_pkg,
            "signature_hmac_sha256": "deadbeef" * 8,
        },
    )
    assert verify_bad_sig.status_code == 200
    assert verify_bad_sig.json()["signature_valid"] is False

    # Mutated parameter -> fingerprint_matches=False
    mutated_pkg = copy.deepcopy(study_pkg)
    mutated_pkg["replay_spec"]["grid_export_limit_kw"] = 100
    verify_mutated = await auth_client.post(
        "/api/v1/study-pipelines/replay-verify",
        json={"study_package": mutated_pkg},
    )
    assert verify_mutated.status_code == 200
    assert verify_mutated.json()["fingerprint_matches"] is False


@pytest.mark.asyncio
async def test_standalone_scorecard_and_strict_422_input_guards(
    auth_client: AsyncClient,
) -> None:
    # Standalone scorecard
    sc_res = await auth_client.post(
        "/api/v1/study-pipelines/scorecard",
        json={
            "baseline": {
                "electricity_markets": {
                    "energy_cost_eur": 50000.0,
                    "peak_demand_kw": 180.0,
                },
                "carbon_24_7_cfe": {"total_tco2e": 42.0, "hourly_cfe_24_7_pct": 30.0},
                "resilience_adequacy": {"islanded_autonomy_hours": 0.0},
                "finance": {"capex_eur": 0.0, "opex_eur_per_yr": 0.0},
            },
            "scenarios": [
                {
                    "scenario_id": "opt_a",
                    "pillars": {
                        "electricity_markets": {
                            "energy_cost_eur": 35000.0,
                            "peak_demand_kw": 135.0,
                        },
                        "carbon_24_7_cfe": {
                            "total_tco2e": 31.0,
                            "hourly_cfe_24_7_pct": 62.0,
                        },
                        "resilience_adequacy": {"islanded_autonomy_hours": 3.5},
                        "finance": {"capex_eur": 80000.0, "opex_eur_per_yr": 1200.0},
                    },
                }
            ],
        },
    )
    assert sc_res.status_code == 200, sc_res.text
    sc_body = sc_res.json()
    assert sc_body["scenario_count"] == 1
    assert sc_body["portfolio_summary"]["best_topsis_scenario_id"] == "opt_a"

    # Reject NaN / Infinity and unknown extra fields with 422
    nan_res = await auth_client.post(
        "/api/v1/study-pipelines/run",
        json={"sample_preset": "nl_office_pv_bess", "discount_rate": "NaN"},
    )
    assert nan_res.status_code == 422

    inf_res = await auth_client.post(
        "/api/v1/study-pipelines/run",
        json={"sample_preset": "nl_office_pv_bess", "grid_import_limit_kw": "Infinity"},
    )
    assert inf_res.status_code == 422

    extra_res = await auth_client.post(
        "/api/v1/study-pipelines/run",
        json={"sample_preset": "nl_office_pv_bess", "unexpected_field": 123},
    )
    assert extra_res.status_code == 422
