"""Integration tests for /api/v1/system-adequacy/* endpoints."""

from __future__ import annotations

import json
import math
import uuid

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app


def _elcc_payload(environment_id: int | None = None) -> dict[str, object]:
    load_mw = [
        70.0
        + 18.0 * math.sin(math.pi * max(0.0, (h - 6.0) / 14.0))
        + (16.0 if 17 <= h <= 21 else 0.0)
        for h in range(24)
    ]
    pv_mw = [
        max(0.0, 22.0 * math.sin(math.pi * (h - 6.0) / 12.0)) if 6 <= h <= 18 else 0.0
        for h in range(24)
    ]
    wind_mw = [
        max(0.0, 15.0 + 7.0 * math.cos(2.0 * math.pi * (h - 2.0) / 24.0))
        for h in range(24)
    ]
    payload: dict[str, object] = {
        "load_mw": [round(x, 3) for x in load_mw],
        "units": [
            {"capacity_mw": 35.0, "forced_outage_rate": 0.07, "name": "CCGT-A"},
            {"capacity_mw": 35.0, "forced_outage_rate": 0.07, "name": "CCGT-B"},
            {"capacity_mw": 30.0, "forced_outage_rate": 0.08, "name": "OCGT-C"},
        ],
        "pv_profile_mw": [round(x, 3) for x in pv_mw],
        "wind_profile_mw": [round(x, 3) for x in wind_mw],
        "bess": {"power_mw": 10.0, "energy_mwh": 40.0},
        "country_code": "NL",
    }
    if environment_id is not None:
        payload["environment_id"] = environment_id
    return payload


def _ldes_payload(
    technology: str = "phs",
    environment_id: int | None = None,
) -> dict[str, object]:
    prices = [
        round(
            max(
                8.0,
                (230.0 if 72 <= t < 120 else 55.0)
                + 20.0 * math.sin(2.0 * math.pi * ((t % 24) - 6.0) / 24.0),
            ),
            2,
        )
        for t in range(168)
    ]
    net_load = [
        round(
            (76.0 if 72 <= t < 120 else 40.0)
            + 7.0 * math.sin(2.0 * math.pi * ((t % 24) - 8.0) / 24.0),
            2,
        )
        for t in range(168)
    ]
    payload: dict[str, object] = {
        "technology": technology,
        "prices_eur_per_mwh": prices,
        "net_load_mw": net_load,
        "grid_import_limit_mw": 60.0,
        "voll_eur_per_mwh": 3000.0,
        "p_charge_max_mw": 25.0,
        "p_discharge_max_mw": 25.0,
        "compare_4h_bess": True,
        "include_timeseries": True,
    }
    if technology == "phs":
        payload.update(
            {"volume_max_m3": 1_200_000.0, "head_min_m": 180.0, "head_max_m": 220.0}
        )
    elif technology == "acaes":
        payload.update(
            {"cavern_volume_m3": 350_000.0, "p_min_bar": 40.0, "p_max_bar": 75.0}
        )
    else:
        payload.update({"energy_capacity_mwh": 400.0})
    if environment_id is not None:
        payload["environment_id"] = environment_id
    return payload


def _wind_payload(environment_id: int | None = None) -> dict[str, object]:
    payload: dict[str, object] = {
        "wind_speeds_m_s": [
            5.0,
            6.2,
            7.8,
            9.4,
            11.2,
            12.1,
            10.6,
            8.9,
            7.4,
            6.8,
            8.1,
            9.9,
            11.5,
            12.4,
            10.2,
            8.5,
        ],
        "power_curve": [
            [0.0, 0.0],
            [3.0, 0.0],
            [5.0, 260.0],
            [8.0, 1180.0],
            [11.0, 2650.0],
            [12.5, 3000.0],
            [25.0, 3000.0],
        ],
        "timestep_hours": 1.0,
        "turbine_count": 2,
        "rotor_diameter_m": 126.0,
        "jensen_wake": {
            "thrust_coefficient_ct": 0.8,
            "downwind_distances_m": [630.0],
            "terrain": "onshore",
        },
        "include_timeseries": True,
    }
    if environment_id is not None:
        payload["environment_id"] = environment_id
    return payload


def _telemetry_payload(
    *,
    inject_drift: bool = False,
    environment_id: int | None = None,
) -> dict[str, object]:
    n = 36
    eta = 0.95
    soc = 150.0
    p_load: list[float] = []
    p_pv: list[float] = []
    p_ch: list[float] = []
    p_dis: list[float] = []
    p_grid: list[float] = []
    e_bess: list[float] = []
    for t in range(n):
        h = t % 24
        load = 60.0 + 18.0 * math.sin(2.0 * math.pi * (h - 7.0) / 24.0)
        pv = 75.0 * math.sin(math.pi * (h - 6.0) / 12.0) if 6 <= h <= 18 else 0.0
        ch = 15.0 if 10 <= h <= 14 else 0.0
        dis = 15.0 if 18 <= h <= 21 else 0.0
        grid = load + ch - pv - dis
        soc = soc + (eta * ch - dis / eta)
        rep_soc = soc + (1.7 * (t - 15) if inject_drift and t >= 16 else 0.0)
        p_load.append(round(load, 6))
        p_pv.append(round(pv, 6))
        p_ch.append(round(ch, 6))
        p_dis.append(round(dis, 6))
        p_grid.append(round(grid, 6))
        e_bess.append(round(rep_soc, 6))

    payload: dict[str, object] = {
        "p_grid_kw": p_grid,
        "p_load_kw": p_load,
        "p_pv_kw": p_pv,
        "p_bess_ch_kw": p_ch,
        "p_bess_dis_kw": p_dis,
        "e_bess_kwh": e_bess,
        "e_bess_init_kwh": 150.0,
        "dt_hours": 1.0,
        "eta_ch": eta,
        "eta_dis": eta,
        "sigma_kcl_kw": 1.0,
        "sigma_soc_kwh": 1.0,
        "k_slack": 0.5,
        "h_threshold": 4.5,
    }
    if environment_id is not None:
        payload["environment_id"] = environment_id
    return payload


@pytest.mark.asyncio
async def test_endpoints_require_authentication(client: AsyncClient) -> None:
    for path, payload in (
        ("/api/v1/system-adequacy/elcc-synergy", _elcc_payload()),
        ("/api/v1/system-adequacy/ldes-dunkelflaute", _ldes_payload()),
        ("/api/v1/system-adequacy/wind-iec61400", _wind_payload()),
        ("/api/v1/system-adequacy/telemetry-integrity", _telemetry_payload()),
    ):
        resp = await client.post(path, json=payload)
        assert resp.status_code == 401, f"{path} expected 401, got {resp.status_code}"


@pytest.mark.asyncio
async def test_all_four_endpoints_happy_path_and_owned_env_hydration(
    auth_client: AsyncClient,
    environment_id: int,
) -> None:
    # Seed assets + LEC inside the owned environment
    pv_resp = await auth_client.post(
        f"/api/v1/environments/{environment_id}/assets",
        json={"name": "PV-1", "asset_type": "SOLAR_PV", "capacity_kw": 2000.0},
    )
    assert pv_resp.status_code == 201
    bess_resp = await auth_client.post(
        f"/api/v1/environments/{environment_id}/assets",
        json={
            "name": "BESS-1",
            "asset_type": "BATTERY",
            "capacity_kw": 1000.0,
            "storage_kwh": 4000.0,
        },
    )
    assert bess_resp.status_code == 201
    lec_resp = await auth_client.post(
        f"/api/v1/environments/{environment_id}/lecs",
        json={"name": "Main LEC", "transformer_capacity_kw": 4000.0},
    )
    assert lec_resp.status_code == 201

    # 1. ELCC Synergy with owned environment hydration
    elcc_resp = await auth_client.post(
        "/api/v1/system-adequacy/elcc-synergy",
        json=_elcc_payload(environment_id=environment_id),
    )
    assert elcc_resp.status_code == 200, elcc_resp.text
    elcc = elcc_resp.json()
    assert elcc["portfolio_elcc_mw"] > 0.0
    assert elcc["hydrated_from_environment"]["environment_id"] == environment_id
    assert math.isclose(elcc["hydrated_from_environment"]["solar_pv_mw"], 2.0)
    assert math.isclose(elcc["hydrated_from_environment"]["battery_energy_mwh"], 4.0)

    # 2. LDES Dunkelflaute across phs, flow, acaes
    for tech in ("phs", "flow", "acaes"):
        ldes_resp = await auth_client.post(
            "/api/v1/system-adequacy/ldes-dunkelflaute",
            json=_ldes_payload(technology=tech, environment_id=environment_id),
        )
        assert ldes_resp.status_code == 200, ldes_resp.text
        ldes = ldes_resp.json()
        assert ldes["technology"] == tech
        assert abs(ldes["global_energy_balance_error_mwh"]) < 1e-6
        assert ldes["bess_4h_benchmark"] is not None

    # 3. Wind IEC 61400 with transformer curtailment hydrated in kW
    wind_resp = await auth_client.post(
        "/api/v1/system-adequacy/wind-iec61400",
        json=_wind_payload(environment_id=environment_id),
    )
    assert wind_resp.status_code == 200, wind_resp.text
    wind = wind_resp.json()
    assert wind["all_reconciled"] is True
    assert wind["betz_compliant"] is True
    assert len(wind["gross_power_kw_series"]) == 16
    assert "curtailment_limit_kw" in wind["hydrated_from_environment"]["applied_fields"]

    # 4. Telemetry integrity: clean (0 alarms) vs stealth drift (CUSUM alarm)
    clean_resp = await auth_client.post(
        "/api/v1/system-adequacy/telemetry-integrity",
        json=_telemetry_payload(inject_drift=False, environment_id=environment_id),
    )
    assert clean_resp.status_code == 200, clean_resp.text
    assert clean_resp.json()["anomaly_count"] == 0

    drift_resp = await auth_client.post(
        "/api/v1/system-adequacy/telemetry-integrity",
        json=_telemetry_payload(inject_drift=True),
    )
    assert drift_resp.status_code == 200, drift_resp.text
    drift = drift_resp.json()
    assert drift["anomaly_count"] > 0
    assert any(drift["statistical"]["cusum_alarms"])


@pytest.mark.asyncio
async def test_foreign_environment_returns_404_on_all_endpoints(
    auth_client: AsyncClient,
    environment_id: int,
) -> None:
    # Register an independent second user with their own token
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as second_client:
        uid = uuid.uuid4().hex[:8]
        reg = await second_client.post(
            "/api/v1/auth/register",
            json={
                "email": f"intruder-{uid}@example.com",
                "password": "testpassword123",
                "name": "Second User",
            },
        )
        assert reg.status_code == 201
        headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}

        for path, payload in (
            ("/api/v1/system-adequacy/elcc-synergy", _elcc_payload(environment_id)),
            (
                "/api/v1/system-adequacy/ldes-dunkelflaute",
                _ldes_payload("phs", environment_id),
            ),
            ("/api/v1/system-adequacy/wind-iec61400", _wind_payload(environment_id)),
            (
                "/api/v1/system-adequacy/telemetry-integrity",
                _telemetry_payload(environment_id=environment_id),
            ),
        ):
            resp = await second_client.post(path, json=payload, headers=headers)
            assert resp.status_code == 404, (
                f"{path} leaked foreign environment with status {resp.status_code}"
            )


@pytest.mark.asyncio
async def test_strict_json_rejects_raw_nan_infinity_and_extra_fields_with_422(
    auth_client: AsyncClient,
) -> None:
    # Raw unquoted JSON NaN / Infinity / -Infinity MUST return HTTP 422 (never 500)
    raw_nan_bodies = (
        (
            "/api/v1/system-adequacy/elcc-synergy",
            b'{"load_mw": [80.0, NaN, 90.0, 85.0], "units": [{"capacity_mw": 100.0, "forced_outage_rate": 0.05}]}',
        ),
        (
            "/api/v1/system-adequacy/ldes-dunkelflaute",
            b'{"technology": "flow", "prices_eur_per_mwh": [50.0, Infinity, 60.0, 55.0], "p_charge_max_mw": 10.0, "p_discharge_max_mw": 10.0, "energy_capacity_mwh": 100.0}',
        ),
        (
            "/api/v1/system-adequacy/wind-iec61400",
            b'{"wind_speeds_m_s": [5.0, -Infinity, 7.0, 8.0], "power_curve": [[0.0, 0.0], [10.0, 1000.0]]}',
        ),
        (
            "/api/v1/system-adequacy/telemetry-integrity",
            b'{"p_grid_kw": [10.0, NaN, 12.0, 11.0], "p_load_kw": [10.0, 11.0, 12.0, 11.0]}',
        ),
    )
    for path, raw_body in raw_nan_bodies:
        resp = await auth_client.post(
            path,
            content=raw_body,
            headers={"Content-Type": "application/json"},
        )
        assert resp.status_code == 422, (
            f"{path} expected 422 on non-finite JSON, got {resp.status_code}: {resp.text}"
        )

    # Extra unknown JSON fields forbidden (extra="forbid") -> 422
    extra_elcc = dict(_elcc_payload())
    extra_elcc["unexpected_extra_key"] = 123
    assert (
        await auth_client.post("/api/v1/system-adequacy/elcc-synergy", json=extra_elcc)
    ).status_code == 422

    # Wind dt_hours typo rejected with 422 (must be timestep_hours)
    bad_wind = dict(_wind_payload())
    bad_wind["dt_hours"] = 1.0
    assert (
        await auth_client.post("/api/v1/system-adequacy/wind-iec61400", json=bad_wind)
    ).status_code == 422

    # Telemetry e_bess_init_kwh without e_bess_kwh rejected with 422
    bad_tel = {
        "p_grid_kw": [10.0, 12.0, 11.0, 9.0],
        "p_load_kw": [10.0, 12.0, 11.0, 9.0],
        "e_bess_init_kwh": 50.0,
    }
    assert (
        await auth_client.post(
            "/api/v1/system-adequacy/telemetry-integrity",
            content=json.dumps(bad_tel),
            headers={"Content-Type": "application/json"},
        )
    ).status_code == 422

    # LDES grid_import_limit_mw without net_load_mw rejected with 422
    bad_ldes = _ldes_payload("flow")
    bad_ldes.pop("net_load_mw")
    assert (
        await auth_client.post(
            "/api/v1/system-adequacy/ldes-dunkelflaute", json=bad_ldes
        )
    ).status_code == 422
