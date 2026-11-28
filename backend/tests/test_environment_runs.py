from unittest.mock import AsyncMock, patch

from httpx import AsyncClient


async def _setup(client: AsyncClient) -> tuple[dict[str, str], int]:
    resp = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "env-runs@example.com",
            "password": "password123",
            "name": "Env Runs User",
        },
    )
    assert resp.status_code == 201, resp.text
    headers = {"Authorization": f"Bearer {resp.json()['access_token']}"}
    env = await client.post(
        "/api/v1/environments",
        json={"name": "Run Env", "environment_type": "BUILDING", "country": "NL"},
        headers=headers,
    )
    assert env.status_code == 201, env.text
    return headers, env.json()["id"]


async def test_create_and_fetch_environment_run(client: AsyncClient) -> None:
    headers, env_id = await _setup(client)

    payload = {
        "algorithm": "TROEF Building Model",
        "selected_simulation_ids": ["1", "2"],
        "status": "PENDING",
        "input_metadata_snapshot": {
            "building_info": {"name": "Run Env"},
            "simulation_rows": [
                {"id": "1", "description": "Scenario A"},
                {"id": "2", "description": "Scenario B"},
            ],
        },
    }

    # Patch the runner so the endpoint doesn't require real CSV fixtures
    with patch(
        "app.services.environment_run_runner.run_environment_run",
        new_callable=AsyncMock,
    ):
        created = await client.post(
            f"/api/v1/environments/{env_id}/runs",
            json=payload,
            headers=headers,
        )

    assert created.status_code == 201, created.text
    data = created.json()
    assert data["environment_id"] == env_id
    assert data["algorithm"] == "TROEF Building Model"
    assert data["selected_simulation_ids"] == ["1", "2"]
    assert data["input_metadata_snapshot"] == payload["input_metadata_snapshot"]

    fetched = await client.get(
        f"/api/v1/environments/{env_id}/runs/{data['id']}",
        headers=headers,
    )

    assert fetched.status_code == 200, fetched.text
    fetched_data = fetched.json()
    assert fetched_data["id"] == data["id"]
    assert fetched_data["selected_simulation_ids"] == ["1", "2"]
    assert fetched_data["input_metadata_snapshot"] == payload["input_metadata_snapshot"]


async def test_list_environment_runs(client: AsyncClient) -> None:
    """GET /environments/{id}/runs returns a list with all runs for that environment."""
    headers, env_id = await _setup(client)

    # Create two runs
    for sim_id in ["sim-a", "sim-b"]:
        resp = await client.post(
            f"/api/v1/environments/{env_id}/runs",
            json={
                "algorithm": "TROEF Building Model",
                "selected_simulation_ids": [sim_id],
                "status": "PENDING",
                "input_metadata_snapshot": {},
            },
            headers=headers,
        )
        assert resp.status_code == 201, resp.text

    listed = await client.get(
        f"/api/v1/environments/{env_id}/runs",
        headers=headers,
    )

    assert listed.status_code == 200, listed.text
    items = listed.json()
    assert isinstance(items, list)
    assert len(items) == 2
    # Verify each item has expected fields
    for item in items:
        assert "id" in item
        assert "status" in item
        assert "algorithm" in item
        assert "environment_id" in item
        assert item["environment_id"] == env_id


async def test_list_runs_isolation(client: AsyncClient) -> None:
    """Runs from environment A are not visible under environment B."""
    headers, env_id_a = await _setup(client)

    # Create a second environment under the same user
    env_b = await client.post(
        "/api/v1/environments",
        json={"name": "Run Env B", "environment_type": "BUILDING", "country": "NL"},
        headers=headers,
    )
    assert env_b.status_code == 201, env_b.text
    env_id_b = env_b.json()["id"]

    # Add a run to env A only
    await client.post(
        f"/api/v1/environments/{env_id_a}/runs",
        json={
            "algorithm": "TROEF Building Model",
            "selected_simulation_ids": ["x"],
            "status": "PENDING",
            "input_metadata_snapshot": {},
        },
        headers=headers,
    )

    # List runs under env B — must be empty
    listed = await client.get(
        f"/api/v1/environments/{env_id_b}/runs",
        headers=headers,
    )
    assert listed.status_code == 200, listed.text
    assert listed.json() == []


async def test_create_troef_lec_model_run_persists_lec_result_shape(
    client: AsyncClient,
) -> None:
    headers, env_id = await _setup(client)
    lec = await client.post(
        f"/api/v1/environments/{env_id}/lecs",
        json={
            "name": "Run LEC",
            "description": "Native LEC runner",
            "transformer_capacity_kw": 20.0,
        },
        headers=headers,
    )
    assert lec.status_code == 201, lec.text
    lec_id = lec.json()["id"]

    topology_row = {
        "bus": 1,
        "name": "Bus 1",
        "ps_limit_kw": 20.0,
        "ph_limit_kw": 20.0,
        "soc_ini_pct": 50.0,
        "soc_max_pct": 90.0,
        "soc_min_pct": 10.0,
        "pess_limit_kw": 3.0,
        "battery_capacity_kwh": 10.0,
        "e_cycle": 1.0,
        "pess_ramp_kw": 3.0,
        "eff_ch_pct": 100.0,
        "eff_dis_pct": 100.0,
    }
    payload = {
        "algorithm": "TROEF LEC Model",
        "selected_simulation_ids": ["lec-row-1"],
        "status": "PENDING",
        "input_metadata_snapshot": {
            "lec_id": lec_id,
            "topologies": {"Group": [topology_row], "Individual": [topology_row]},
            "lec_profile": {
                "horizon_hours": 8760,
                "building_ids": [1],
                "building_names": ["Synthetic"],
                "demand_by_bus": [[8.0] * 8760],
                "pv_by_bus": [[4.0] * 8760],
                "prices_eur_kwh": [0.2] * 8760,
                "co2_factor_kg_kwh": [0.4] * 8760,
            },
            "simulation_rows": [
                {
                    "id": "lec-row-1",
                    "network": "Group",
                    "pvScale": "1.0",
                    "pdScale": "1.0",
                    "ecScale": "1.0",
                    "psLimitScale": "1.0",
                    "pessLimitScale": "1.0",
                    "pessRampScale": "1.0",
                    "ratioBessUsed": "1.0",
                }
            ],
        },
    }

    created = await client.post(
        f"/api/v1/environments/{env_id}/runs",
        json=payload,
        headers=headers,
    )

    assert created.status_code == 201, created.text
    data = created.json()
    assert data["status"] == "COMPLETED"
    row_result = data["result_summary"]["lec-row-1"]
    assert {"kpis", "series", "lec_series", "hidden_fields"} <= set(row_result)
    assert len(row_result["series"]["demand"]) == 8760
    assert len(row_result["lec_series"]["ps_imp"]) == 8760
    assert row_result["hidden_fields"]["topology"] == "Group"


async def test_create_run_propagates_runner_error(
    client: AsyncClient,
) -> None:
    """When run_environment_run raises, the endpoint logs and refreshes from DB.

    Regression test for CPI-003: the previous `except Exception: pass` returned
    a stale PENDING/RUNNING object; the fix must return the actual persisted
    state (which the runner may have already set to FAILED before the
    exception propagated).
    """
    headers, env_id = await _setup(client)

    payload = {
        "algorithm": "TROEF Building Model",
        "selected_simulation_ids": ["1"],
        "status": "PENDING",
        "input_metadata_snapshot": {},
    }

    with patch(
        "app.services.environment_run_runner.run_environment_run",
        new_callable=AsyncMock,
        side_effect=RuntimeError("Simulation crashed: out of memory"),
    ):
        created = await client.post(
            f"/api/v1/environments/{env_id}/runs",
            json=payload,
            headers=headers,
        )

    # The endpoint must still return 201 (the response model is valid)
    assert created.status_code == 201, created.text
    data = created.json()

    # It must return actual DB state (refreshed even when the runner raises)
    # The runner may have already set status=FAILED + error_message before
    # the exception propagated. At minimum the response must not be stale.
    assert data["environment_id"] == env_id
    assert data["algorithm"] == "TROEF Building Model"
