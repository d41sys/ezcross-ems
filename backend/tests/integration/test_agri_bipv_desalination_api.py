"""Integration tests for /api/v1/agri-bipv-desalination endpoints against digires_test."""

from __future__ import annotations

import math
import uuid
from typing import Any

import pytest
from httpx import AsyncClient

from app.models.asset import Asset
from app.models.building import Building
from app.models.enums import AssetType, BuildingType, Country, EnvironmentType
from app.models.environment import Environment
from app.models.lec import LEC
from app.models.user import User
from app.models.workspace import Workspace
from app.services.calculations.bipv_smart_glazing import compute_solar_position
from tests.conftest import TestSession


def _agrivoltaics_payload(**overrides: Any) -> dict[str, Any]:
    epex: list[float] = []
    ghi: list[float] = []
    for t in range(48):
        h = t % 24
        ghi.append(
            round(880.0 * math.sin(math.pi * (h - 5.5) / 15.0), 1)
            if 6 <= h <= 20
            else 0.0
        )
        if 11 <= h <= 14:
            epex.append(-40.0)
        elif 18 <= h <= 21:
            epex.append(145.0)
        else:
            epex.append(62.0)
    data: dict[str, Any] = {
        "epex_price_eur_per_mwh": epex,
        "ghi_w_m2": ghi,
        "latitude_deg": 51.44,
        "start_day_of_year": 172,
        "dt_hours": 1.0,
        "crop_type": "berries",
        "land_area_ha": 2.5,
        "dc_capacity_kw": 850.0,
        "collector_width_m": 2.4,
        "row_pitch_m": 6.5,
        "hub_height_m": 3.2,
        "max_tilt_deg": 55.0,
        "fixed_tilt_deg": 25.0,
    }
    data.update(overrides)
    return data


def _bipv_payload(**overrides: Any) -> dict[str, Any]:
    hours = [float(h) + 0.5 for h in range(24)]
    sp = compute_solar_position(
        {"latitude_deg": 51.44, "day_of_year": 172, "solar_hour": hours}
    )
    zenith = [round(z, 2) for z in sp["solar_zenith_deg"]]
    az = [round(a, 2) for a in sp["solar_azimuth_deg"]]
    dni: list[float] = []
    dhi: list[float] = []
    out_temp: list[float] = []
    occ: list[float] = []
    imp_p: list[float] = []
    exp_p: list[float] = []
    for h in range(24):
        alt = 90.0 - zenith[h]
        if alt > 2.0:
            s = math.sin(math.radians(alt))
            dni.append(round(780.0 * (s**0.45), 1))
            dhi.append(round(115.0 * s + 25.0, 1))
        else:
            dni.append(0.0)
            dhi.append(0.0)
        out_temp.append(
            round(19.0 + 11.5 * math.sin(math.pi * max(0, h - 5) / 18.0), 1)
            if 5 <= h <= 23
            else 18.0
        )
        occ.append(1.0 if 8 <= h <= 18 else 0.0)
        p_imp = 0.34 if 13 <= h <= 20 else 0.18
        imp_p.append(p_imp)
        exp_p.append(round(p_imp * 0.35, 3))
    data: dict[str, Any] = {
        "dni_w_m2": dni,
        "dhi_w_m2": dhi,
        "solar_zenith_deg": zenith,
        "solar_azimuth_deg": az,
        "outdoor_temp_c": out_temp,
        "import_price_eur_per_kwh": imp_p,
        "export_price_eur_per_kwh": exp_p,
        "occupancy": occ,
        "internal_heat_gain_kw": [14.0 if 8 <= h <= 18 else 2.5 for h in range(24)],
        "base_electric_load_kw": [18.0 if 8 <= h <= 18 else 6.0 for h in range(24)],
        "facade_azimuth_deg": 205.0,
        "facade_tilt_deg": 90.0,
        "bipv_area_m2": 220.0,
        "bipv_efficiency_stc": 0.175,
        "window_area_m2": 140.0,
        "floor_area_m2": 900.0,
        "q_cool_max_kw": 75.0,
        "q_heat_max_kw": 55.0,
        "enforce_glare_limit": True,
        "glare_penalty_eur_per_klux_h": 0.4,
    }
    data.update(overrides)
    return data


def _swro_payload(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "water_demand_m3": [
            220,
            200,
            190,
            195,
            210,
            260,
            340,
            410,
            440,
            430,
            410,
            395,
            385,
            375,
            380,
            400,
            440,
            480,
            510,
            470,
            410,
            350,
            290,
            240,
        ],
        "electricity_price_eur_per_kwh": [
            0.07,
            0.06,
            0.055,
            0.055,
            0.065,
            0.09,
            0.15,
            0.19,
            0.21,
            0.17,
            0.12,
            0.08,
            0.06,
            0.06,
            0.09,
            0.16,
            0.24,
            0.32,
            0.36,
            0.33,
            0.25,
            0.18,
            0.12,
            0.08,
        ],
        "pv_generation_kw": [
            0,
            0,
            0,
            0,
            0,
            30,
            180,
            420,
            720,
            980,
            1180,
            1300,
            1340,
            1280,
            1120,
            860,
            540,
            240,
            60,
            0,
            0,
            0,
            0,
            0,
        ],
        "tank_capacity_m3": 3600.0,
        "fire_reserve_m3": 600.0,
        "initial_tank_volume_m3": 1800.0,
        "terminal_volume_min_m3": 1800.0,
        "terminal_volume_max_m3": 3600.0,
        "membrane_physics": {
            "feed_salinity_g_per_l": 35.0,
            "feed_temperature_c": 22.0,
            "recovery_ratio": 0.45,
            "nominal_permeate_flow_m3_per_h": 650.0,
            "erd_efficiency": 0.96,
            "n_sec_bands": 3,
        },
        "plant_capex_eur": 8500000.0,
        "tank_capex_eur": 950000.0,
        "fixed_om_eur_per_year": 320000.0,
    }
    data.update(overrides)
    return data


async def _get_current_user_id(auth_client: AsyncClient) -> int:
    me_resp = await auth_client.get("/api/v1/auth/me")
    assert me_resp.status_code == 200
    return int(me_resp.json()["id"])


@pytest.mark.asyncio
async def test_unauthenticated_requests_rejected_401(client: AsyncClient) -> None:
    for path, payload in (
        ("/api/v1/agri-bipv-desalination/agrivoltaics", _agrivoltaics_payload()),
        ("/api/v1/agri-bipv-desalination/bipv-smart-glazing", _bipv_payload()),
        ("/api/v1/agri-bipv-desalination/swro-desalination", _swro_payload()),
    ):
        resp = await client.post(path, json=payload)
        assert resp.status_code == 401


@pytest.mark.asyncio
async def test_all_three_endpoints_happy_path(auth_client: AsyncClient) -> None:
    r_agri = await auth_client.post(
        "/api/v1/agri-bipv-desalination/agrivoltaics", json=_agrivoltaics_payload()
    )
    assert r_agri.status_code == 200, r_agri.text
    d_agri = r_agri.json()
    assert d_agri["comparison"]["strict_dominance_over_baselines"] is True
    assert d_agri["comparison"]["total_value_gain_vs_pv_only_eur"] > 0.0
    assert d_agri["hydrated_from_environment"] is None

    r_bipv = await auth_client.post(
        "/api/v1/agri-bipv-desalination/bipv-smart-glazing",
        json=_bipv_payload(
            additional_bipv_facades=[
                {
                    "facade_azimuth_deg": 90.0,
                    "facade_tilt_deg": 90.0,
                    "bipv_area_m2": 60.0,
                }
            ]
        ),
    )
    assert r_bipv.status_code == 200, r_bipv.text
    d_bipv = r_bipv.json()
    assert d_bipv["kpis"]["net_electricity_bill_savings_eur"] > 0.0
    assert d_bipv["diagnostics"]["dispatch_economics_parity_error_eur"] < 1e-6

    r_swro = await auth_client.post(
        "/api/v1/agri-bipv-desalination/swro-desalination", json=_swro_payload()
    )
    assert r_swro.status_code == 200, r_swro.text
    d_swro = r_swro.json()
    assert d_swro["economics"]["total_cost_savings_eur"] > 0.0
    assert d_swro["economics"]["lcow_reduction_eur_per_m3"] > 0.0
    assert d_swro["membrane_physics"]["brine_compliant"] is True


@pytest.mark.asyncio
async def test_owned_environment_hydration_and_feasibility_guard(
    auth_client: AsyncClient,
) -> None:
    user_id = await _get_current_user_id(auth_client)
    async with TestSession() as session:
        env = Environment(
            name="Eindhoven Solar Campus",
            environment_type=EnvironmentType.LEC,
            country=Country.SE,
            latitude=59.33,
            longitude=18.07,
            user_id=user_id,
        )
        session.add(env)
        await session.flush()
        session.add(
            Asset(
                name="Campus PV Array",
                asset_type=AssetType.SOLAR_PV,
                capacity_kw=1200.0,
                environment_id=env.id,
            )
        )
        session.add(
            Building(
                name="Main Office",
                building_type=BuildingType.OFFICE,
                floor_area_m2=1100.0,
                environment_id=env.id,
            )
        )
        session.add(
            LEC(
                name="Undersized Feeder",
                transformer_capacity_kw=300.0,
                environment_id=env.id,
            )
        )
        await session.commit()
        env_id = env.id

    # 1. Agrivoltaics hydrates latitude + SOLAR_PV capacity
    r_agri = await auth_client.post(
        "/api/v1/agri-bipv-desalination/agrivoltaics",
        json=_agrivoltaics_payload(environment_id=env_id),
    )
    assert r_agri.status_code == 200, r_agri.text
    hyd_agri = r_agri.json()["hydrated_from_environment"]
    assert hyd_agri["environment_id"] == env_id
    assert hyd_agri["applied_fields"]["latitude_deg"] == pytest.approx(59.33)
    assert hyd_agri["applied_fields"]["dc_capacity_kw"] == pytest.approx(1200.0)

    # 2. BIPV hydrates country CO2 (SE=0.04), SOLAR_PV, and floor area
    r_bipv = await auth_client.post(
        "/api/v1/agri-bipv-desalination/bipv-smart-glazing",
        json=_bipv_payload(environment_id=env_id),
    )
    assert r_bipv.status_code == 200, r_bipv.text
    hyd_bipv = r_bipv.json()["hydrated_from_environment"]
    assert hyd_bipv["applied_fields"][
        "grid_carbon_intensity_kg_per_kwh"
    ] == pytest.approx(0.04)
    assert hyd_bipv["applied_fields"]["bipv_rated_kwp"] == pytest.approx(1200.0)
    assert hyd_bipv["applied_fields"]["floor_area_m2"] == pytest.approx(1100.0)

    # 3. SWRO hydrates country CO2 + scales PV, guards undersized 300 kW transformer
    r_swro = await auth_client.post(
        "/api/v1/agri-bipv-desalination/swro-desalination",
        json=_swro_payload(environment_id=env_id),
    )
    assert r_swro.status_code == 200, r_swro.text
    d_swro = r_swro.json()
    hyd_swro = d_swro["hydrated_from_environment"]
    assert hyd_swro["applied_fields"][
        "grid_emission_factor_kg_co2_per_kwh"
    ] == pytest.approx(0.04)
    assert hyd_swro["applied_fields"]["pv_generation_kw_peak_kw"] == pytest.approx(
        1200.0
    )
    assert "grid_import_cap_kw" not in hyd_swro["applied_fields"]
    assert any("below estimated SWRO peak demand" in n for n in hyd_swro["notes"])
    assert d_swro["dispatch"]["total_unserved_m3"] == pytest.approx(0.0, abs=1e-6)


@pytest.mark.asyncio
async def test_foreign_and_revoked_workspace_environment_return_404(
    auth_client: AsyncClient,
) -> None:
    user_id = await _get_current_user_id(auth_client)
    async with TestSession() as session:
        other_user = User(
            email=f"other-{uuid.uuid4().hex[:8]}@example.com",
            password_hash="not-a-real-login-hash",
            name="Other User",
        )
        session.add(other_user)
        await session.flush()

        foreign_env = Environment(
            name="Foreign Environment",
            environment_type=EnvironmentType.LEC,
            country=Country.NL,
            user_id=other_user.id,
        )
        session.add(foreign_env)

        ws = Workspace(
            name="Revoked WS",
            slug=f"revoked-ws-{uuid.uuid4().hex[:8]}",
            owner_id=other_user.id,
        )
        session.add(ws)
        await session.flush()

        revoked_env = Environment(
            name="Owned Env In Revoked WS",
            environment_type=EnvironmentType.LEC,
            country=Country.NL,
            user_id=user_id,
            workspace_id=ws.id,
        )
        session.add(revoked_env)
        await session.commit()
        foreign_id = foreign_env.id
        revoked_id = revoked_env.id

    for path, factory in (
        ("/api/v1/agri-bipv-desalination/agrivoltaics", _agrivoltaics_payload),
        ("/api/v1/agri-bipv-desalination/bipv-smart-glazing", _bipv_payload),
        ("/api/v1/agri-bipv-desalination/swro-desalination", _swro_payload),
    ):
        assert (
            await auth_client.post(path, json=factory(environment_id=foreign_id))
        ).status_code == 404
        assert (
            await auth_client.post(path, json=factory(environment_id=revoked_id))
        ).status_code == 404
        assert (
            await auth_client.post(path, json=factory(environment_id=999999))
        ).status_code == 404


@pytest.mark.asyncio
async def test_strict_json_non_finite_and_extra_fields_and_domain_traps_422(
    auth_client: AsyncClient,
) -> None:
    # 1. Raw JSON NaN / Infinity / -Infinity rejected with 422 (never 500)
    for literal in ("NaN", "Infinity", "-Infinity"):
        raw = f'{{"tank_capacity_m3": {literal}, "water_demand_m3": [10,10,10,10], "electricity_price_eur_per_kwh": [0.1,0.1,0.1,0.1]}}'
        resp = await auth_client.post(
            "/api/v1/agri-bipv-desalination/swro-desalination",
            content=raw.encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        assert resp.status_code == 422
        assert "Non-finite JSON constant" in resp.json()["detail"]

    # 2. Extra unknown field -> 422
    r_extra = await auth_client.post(
        "/api/v1/agri-bipv-desalination/agrivoltaics",
        json=_agrivoltaics_payload(unexpected_extra_param=123),
    )
    assert r_extra.status_code == 422

    # 3. Domain physics traps -> 422
    assert (
        await auth_client.post(
            "/api/v1/agri-bipv-desalination/agrivoltaics",
            json=_agrivoltaics_payload(row_pitch_m=5.0, gcr=0.8),
        )
    ).status_code == 422

    assert (
        await auth_client.post(
            "/api/v1/agri-bipv-desalination/bipv-smart-glazing",
            json=_bipv_payload(export_price_eur_per_kwh=0.95),
        )
    ).status_code == 422

    assert (
        await auth_client.post(
            "/api/v1/agri-bipv-desalination/swro-desalination",
            json=_swro_payload(
                retention_per_hour=0.999, evaporation_loss_per_hour=0.001
            ),
        )
    ).status_code == 422

    assert (
        await auth_client.post(
            "/api/v1/agri-bipv-desalination/swro-desalination",
            json=_swro_payload(
                membrane_physics={
                    "recovery_ratio": 0.20,
                    "nominal_permeate_flow_m3_per_h": 500.0,
                }
            ),
        )
    ).status_code == 422
