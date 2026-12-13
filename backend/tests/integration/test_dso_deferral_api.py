"""Integration tests for /api/v1/dso-deferral/* endpoints."""

from __future__ import annotations

import uuid

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.database import get_db
from app.main import app
from tests.conftest import TestSession


def _substation_payload(environment_id: int | None = None) -> dict[str, object]:
    payload: dict[str, object] = {
        "transformers": [
            {"id": "T1", "rated_mva": 25.0, "impedance_pu": 0.10},
            {"id": "T2", "rated_mva": 25.0, "impedance_pu": 0.10},
        ],
        "load_mw": [
            15.0,
            14.5,
            14.0,
            14.0,
            15.0,
            17.0,
            20.0,
            24.0,
            26.0,
            26.5,
            25.5,
            25.0,
            24.5,
            25.0,
            27.0,
            29.5,
            32.5,
            34.0,
            34.5,
            32.5,
            29.0,
            24.5,
            20.0,
            17.0,
        ],
        "power_factor": 0.95,
        "ambient_temp_c": 22.0,
        "price_eur_per_mwh": [
            45.0,
            42.0,
            40.0,
            40.0,
            44.0,
            58.0,
            78.0,
            96.0,
            108.0,
            102.0,
            90.0,
            84.0,
            80.0,
            84.0,
            98.0,
            125.0,
            160.0,
            185.0,
            190.0,
            168.0,
            130.0,
            96.0,
            72.0,
            56.0,
        ],
        "bess": {
            "energy_capacity_mwh": 24.0,
            "max_power_mw": 8.0,
            "cyclic_soc": True,
        },
        "economics": {
            "upgrade_capex_eur": 6_000_000.0,
            "load_growth_cagr": 0.04,
            "planning_horizon_years": 12,
            "discount_rate": 0.06,
        },
        "include_timeseries": True,
    }
    if environment_id is not None:
        payload["environment_id"] = environment_id
    return payload


def _dlr_payload(environment_id: int | None = None) -> dict[str, object]:
    payload: dict[str, object] = {
        "conductor": "drake_795_acsr",
        "voltage_kv": 110.0,
        "ambient_temp_c": [8.0, 9.5, 11.0, 13.5, 15.0, 14.0, 11.5, 9.0],
        "wind_speed_m_per_s": [4.2, 5.0, 5.8, 5.4, 4.9, 6.2, 6.8, 5.1],
        "wind_angle_deg": [75.0, 80.0, 85.0, 70.0, 65.0, 80.0, 90.0, 75.0],
        "solar_irradiance_w_m2": [0.0, 80.0, 280.0, 520.0, 580.0, 340.0, 90.0, 0.0],
        "generation_mw": [210.0, 230.0, 245.0, 235.0, 225.0, 255.0, 265.0, 215.0],
        "timestep_hours": 1.0,
        "electricity_price_eur_per_mwh": 70.0,
        "co2_intensity_kg_per_mwh": 260.0,
    }
    if environment_id is not None:
        payload["environment_id"] = environment_id
    return payload


def _harmonics_payload(environment_id: int | None = None) -> dict[str, object]:
    payload: dict[str, object] = {
        "p_kw": [700.0, 820.0, 940.0, 1000.0, 960.0, 880.0, 750.0, 670.0],
        "q_kvar": [440.0, 520.0, 600.0, 650.0, 600.0, 530.0, 450.0, 400.0],
        "v_ll_kv": 10.0,
        "s_sc_mva": 80.0,
        "step_hours": 1.0,
        "harmonic_spectrum_ratios": {"5": 0.14, "7": 0.09, "11": 0.05, "13": 0.03},
        "transformer_rated_kva": 1250.0,
        "reactive_penalty_eur_per_kvarh": 0.04,
        "energy_price_eur_per_kwh": 0.16,
        "apparent_demand_charge_eur_per_kva": 7.5,
        "cap_step_kvar": 100.0,
        "cap_num_steps": 4,
        "statcom_max_kvar": 250.0,
        "apf_max_current_a": 20.0,
        "apf_efficiency": 0.95,
    }
    if environment_id is not None:
        payload["environment_id"] = environment_id
    return payload


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("path", "payload"),
    [
        ("/api/v1/dso-deferral/substation-deferral", _substation_payload()),
        ("/api/v1/dso-deferral/dynamic-line-rating", _dlr_payload()),
        ("/api/v1/dso-deferral/power-quality-harmonics", _harmonics_payload()),
    ],
)
async def test_dso_deferral_endpoints_require_authentication(
    client: AsyncClient,
    path: str,
    payload: dict[str, object],
) -> None:
    resp = await client.post(path, json=payload)
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_dso_deferral_all_three_endpoints_happy_path(
    auth_client: AsyncClient,
) -> None:
    sub_resp = await auth_client.post(
        "/api/v1/dso-deferral/substation-deferral",
        json=_substation_payload(),
    )
    assert sub_resp.status_code == 200, sub_resp.text
    sub_body = sub_resp.json()
    assert sub_body["deferral"]["years_deferred"] >= 1
    assert sub_body["delta"]["year_0_peak_mw_reduction"] > 0.0
    assert sub_body["delta"]["year_0_n1_peak_hot_spot_reduction_c"] > 0.0
    assert sub_body["year_0_bess_timeseries"] is not None

    dlr_resp = await auth_client.post(
        "/api/v1/dso-deferral/dynamic-line-rating",
        json=_dlr_payload(),
    )
    assert dlr_resp.status_code == 200, dlr_resp.text
    dlr_body = dlr_resp.json()
    assert dlr_body["dlr_uplift_ratio"]["mean"] > 1.0
    assert dlr_body["curtailment_avoided_mwh"] > 0.0
    assert dlr_body["slr_conservation_error_mwh"] <= 1e-9
    assert dlr_body["dlr_conservation_error_mwh"] <= 1e-9

    pq_resp = await auth_client.post(
        "/api/v1/dso-deferral/power-quality-harmonics",
        json=_harmonics_payload(),
    )
    assert pq_resp.status_code == 200, pq_resp.text
    pq_body = pq_resp.json()
    assert pq_body["delta"]["total_cost_savings_eur"] > 0.0
    assert pq_body["delta"]["peak_tdd_reduction_pct"] > 0.0
    assert pq_body["delta"]["peak_thd_v_reduction_pct"] > 0.0
    assert pq_body["delta"]["peak_k_factor_reduction"] > 0.0


@pytest.mark.asyncio
async def test_dso_deferral_owned_hydration_and_foreign_environment_404(
    auth_client: AsyncClient,
) -> None:
    # Create owned LEC environment with 2 LECs and a BATTERY asset
    env_resp = await auth_client.post(
        "/api/v1/environments",
        json={
            "name": "Owned DSO Substation",
            "environment_type": "LEC",
            "country": "NL",
        },
    )
    assert env_resp.status_code == 201, env_resp.text
    env_id = int(env_resp.json()["id"])

    for lec_name in ("Bay 1", "Bay 2"):
        lec_resp = await auth_client.post(
            f"/api/v1/environments/{env_id}/lecs",
            json={"name": lec_name, "transformer_capacity_kw": 25_000.0},
        )
        assert lec_resp.status_code == 201, lec_resp.text

    bldg_resp = await auth_client.post(
        f"/api/v1/environments/{env_id}/buildings",
        json={
            "name": "Substation Compound",
            "building_type": "WAREHOUSE",
            "floor_area_m2": 400.0,
        },
    )
    assert bldg_resp.status_code == 201, bldg_resp.text
    bldg_id = int(bldg_resp.json()["id"])

    asset_resp = await auth_client.post(
        "/api/v1/assets",
        json={
            "name": "Substation BESS",
            "asset_type": "BATTERY",
            "capacity_kw": 6_000.0,
            "storage_kwh": 18_000.0,
            "efficiency": 0.95,
            "building_id": bldg_id,
        },
    )
    assert asset_resp.status_code == 201, asset_resp.text

    # Hydrate transformers + BESS directly from owned environment
    hydrated_sub = await auth_client.post(
        "/api/v1/dso-deferral/substation-deferral",
        json={
            "environment_id": env_id,
            "load_mw": _substation_payload()["load_mw"],
            "economics": _substation_payload()["economics"],
        },
    )
    assert hydrated_sub.status_code == 200, hydrated_sub.text
    prov = hydrated_sub.json()["hydrated_from_environment"]
    assert prov["environment_id"] == env_id
    assert prov["total_lec_transformer_mva"] == pytest.approx(50.0)
    assert prov["total_battery_power_mw"] == pytest.approx(6.0)
    assert prov["total_battery_energy_mwh"] == pytest.approx(18.0)
    assert prov["hydrated_fields"] == ["transformers", "bess"]

    # Non-existent environment returns 404 across all 3 endpoints
    for path, body in (
        ("/api/v1/dso-deferral/substation-deferral", _substation_payload(999_999)),
        ("/api/v1/dso-deferral/dynamic-line-rating", _dlr_payload(999_999)),
        ("/api/v1/dso-deferral/power-quality-harmonics", _harmonics_payload(999_999)),
    ):
        missing = await auth_client.post(path, json=body)
        assert missing.status_code == 404, f"{path}: {missing.text}"

    # Second distinct user trying to access owner's environment_id receives 404
    async def override_get_db():  # type: ignore[no-untyped-def]
        async with TestSession() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as second_client:
        reg = await second_client.post(
            "/api/v1/auth/register",
            json={
                "email": f"foreign-{uuid.uuid4().hex[:8]}@example.com",
                "password": "testpassword123",
                "name": "Foreign User",
            },
        )
        assert reg.status_code == 201
        headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
        for path, body in (
            ("/api/v1/dso-deferral/substation-deferral", _substation_payload(env_id)),
            ("/api/v1/dso-deferral/dynamic-line-rating", _dlr_payload(env_id)),
            (
                "/api/v1/dso-deferral/power-quality-harmonics",
                _harmonics_payload(env_id),
            ),
        ):
            foreign = await second_client.post(path, json=body, headers=headers)
            assert foreign.status_code == 404, f"{path}: {foreign.text}"


@pytest.mark.asyncio
@pytest.mark.parametrize("bad_token", ["NaN", "Infinity", "-Infinity"])
async def test_raw_non_finite_json_returns_422_not_500(
    auth_client: AsyncClient,
    bad_token: str,
) -> None:
    raw_bodies = [
        (
            "/api/v1/dso-deferral/substation-deferral",
            (
                '{"transformers":[{"id":"T1","rated_mva":25.0}],'
                f'"load_mw":[{bad_token},10.0,12.0,11.0],'
                '"bess":{"energy_capacity_mwh":4.0,"max_power_mw":2.0},'
                '"economics":{"upgrade_capex_eur":1000000.0}}'
            ).encode(),
        ),
        (
            "/api/v1/dso-deferral/dynamic-line-rating",
            (
                '{"conductor":"drake_795_acsr","voltage_kv":110.0,'
                f'"ambient_temp_c":[{bad_token},10.0,12.0,11.0],'
                '"wind_speed_m_per_s":[4.0,5.0,5.0,4.0],'
                '"generation_mw":[100.0,120.0,130.0,110.0]}'
            ).encode(),
        ),
        (
            "/api/v1/dso-deferral/power-quality-harmonics",
            (
                f'{{"p_kw":[{bad_token},500.0,600.0,550.0],'
                '"q_kvar":[200.0,220.0,250.0,210.0],'
                '"v_ll_kv":10.0,"s_sc_mva":80.0}'
            ).encode(),
        ),
    ]
    for path, raw_body in raw_bodies:
        resp = await auth_client.post(
            path,
            content=raw_body,
            headers={"Content-Type": "application/json"},
        )
        assert resp.status_code == 422, (
            f"{path} with {bad_token}: {resp.status_code} {resp.text}"
        )
