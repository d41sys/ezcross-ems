"""Which data a whole-site environment run reads: the site's own uploads, nothing else."""

from __future__ import annotations

import asyncio
import io
import json
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import update

from app.models.environment import Environment
from app.services import environment_file_storage
from app.services.troef import site_profiles
from tests.conftest import TestSession

HOURS = 8760
BUILDING_MODEL = "TROEF Building Model"

ROW = {
    "id": "1",
    "year": "2025",
    "pvFactor": "1",
    "batteryCapacity": "1",
    "batteryScale": "10",
    "batteryCycle": "1",
    "batteryUse": "100",
    "batteryRate": "5",
    "socMin": "10",
    "socMax": "90",
    "socLast": "50",
    "powerContract": "500",
    "chargeEff": "95",
    "dischargeEff": "95",
}


@pytest.fixture(autouse=True)
def _private_folders(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(environment_file_storage, "_STORAGE_ROOT", tmp_path / "files")
    monkeypatch.setattr(environment_file_storage, "_OLD_STORAGE_ROOT", tmp_path / "old")
    monkeypatch.setattr(site_profiles, "SAMPLE_DIR", tmp_path / "samples")


def year_csv(value: float, header: str | None = "value", hours: int = HOURS) -> bytes:
    lines = [header] if header else []
    return "\n".join([*lines, *([str(value)] * hours)]).encode()


async def create_site(
    client: AsyncClient, email: str
) -> tuple[dict[str, str], dict[str, Any]]:
    registered = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "password123", "name": "Planner"},
    )
    assert registered.status_code == 201, registered.text
    headers = {"Authorization": f"Bearer {registered.json()['access_token']}"}
    env = await client.post(
        "/api/v1/environments",
        json={"name": "Site", "environment_type": "BUILDING", "country": "NL"},
        headers=headers,
    )
    assert env.status_code == 201, env.text
    return headers, env.json()


async def upload(
    client: AsyncClient,
    headers: dict[str, str],
    env_id: int,
    kind: str,
    content: bytes,
) -> dict[str, str]:
    response = await client.post(
        f"/api/v1/environments/{env_id}/files/{kind}",
        files={"file": (f"my-{kind}.csv", io.BytesIO(content), "text/csv")},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return dict(response.json())


async def run_site(
    client: AsyncClient,
    headers: dict[str, str],
    env_id: int,
    *,
    algorithm: str = BUILDING_MODEL,
    asset_files: dict[str, Any] | None = None,
) -> dict[str, Any]:
    response = await client.post(
        f"/api/v1/environments/{env_id}/runs",
        json={
            "algorithm": algorithm,
            "selected_simulation_ids": ["1"],
            "input_metadata_snapshot": {
                "asset_files": asset_files or {},
                "simulation_rows": [ROW],
            },
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return dict(response.json())


@pytest.mark.parametrize("algorithm", [BUILDING_MODEL, "ai_dispatch"])
async def test_run_uses_the_files_uploaded_for_the_site(
    client: AsyncClient, algorithm: str
) -> None:
    headers, env = await create_site(client, "uploads@example.com")
    # No header row: the first line is the first hour, not a title.
    await upload(client, headers, env["id"], "demand", year_csv(123, header=None))
    await upload(client, headers, env["id"], "pv", year_csv(7))

    run = await run_site(client, headers, env["id"], algorithm=algorithm)

    assert run["status"] == "COMPLETED", run["error_message"]
    result = run["result_summary"]["1"]
    assert result["series"]["demand"] == [123] * HOURS
    assert result["series"]["pv"] == [7] * HOURS
    assert result["inputs"] == {
        "demand": {"source": "upload", "file": "my-demand.csv"},
        "pv": {"source": "upload", "file": "my-pv.csv"},
    }


async def test_files_uploaded_at_the_same_time_are_all_kept(
    client: AsyncClient,
) -> None:
    for attempt in range(5):
        # A new site each time: it starts without records.
        headers, env = await create_site(client, f"parallel-{attempt}@example.com")
        # The building parameters are a third writer of the same record list.
        await asyncio.gather(
            upload(client, headers, env["id"], "demand", year_csv(100 + attempt)),
            upload(client, headers, env["id"], "pv", year_csv(1 + attempt)),
            upload(client, headers, env["id"], "building-parameters", b"a,b\n1,2\n"),
        )
        listed = await client.get(
            f"/api/v1/environments/{env['id']}/files", headers=headers
        )
        assert sorted(entry["category"] for entry in listed.json()["files"]) == [
            "building-parameter",
            "demand",
            "production",
        ]

    run = await run_site(client, headers, env["id"])
    assert run["status"] == "COMPLETED", run["error_message"]
    series = run["result_summary"]["1"]["series"]
    assert series["demand"] == [104] * HOURS
    assert series["pv"] == [5] * HOURS


async def test_saving_the_metadata_keeps_the_uploaded_files(
    client: AsyncClient,
) -> None:
    headers, env = await create_site(client, "saved@example.com")
    url = f"/api/v1/environments/{env['id']}"
    await upload(client, headers, env["id"], "demand", year_csv(123))
    await upload(client, headers, env["id"], "pv", year_csv(7))

    # A page that was opened before the uploads does not know of them.
    for metadata in ({"note": "a"}, {"note": "b", "uploaded_files": []}):
        saved = await client.patch(url, json={"metadata": metadata}, headers=headers)
        assert saved.status_code == 200, saved.text
        assert saved.json()["metadata"]["note"] == metadata["note"]
        files = (await client.get(f"{url}/files", headers=headers)).json()["files"]
        assert {entry["category"] for entry in files} == {"demand", "production"}


@pytest.mark.parametrize("key", ["path", "filePath"])
async def test_run_never_opens_a_path_sent_by_the_client(
    client: AsyncClient, tmp_path: Path, key: str
) -> None:
    owner, owner_env = await create_site(client, "owner@example.com")
    foreign = await upload(client, owner, owner_env["id"], "demand", year_csv(77))
    headers, env = await create_site(client, "other@example.com")
    entry = {"fileName": "demand.csv", key: foreign["filePath"]}
    asset_files = {
        "electricity_demand_csv": entry,
        "pv_generation_csv": entry,
        "day_ahead_price_csv": entry,
    }
    records = [
        {**foreign, "category": category}
        for category in ("demand", "production", "price")
    ]

    async def save_metadata(metadata: dict[str, Any]) -> None:
        response = await client.patch(
            f"/api/v1/environments/{env['id']}",
            json={"metadata": metadata},
            headers=headers,
        )
        assert response.status_code == 200, response.text

    await save_metadata({"asset_files": asset_files})
    run = await run_site(client, headers, env["id"], asset_files=asset_files)
    assert run["status"] == "FAILED"
    assert run["error_message"] == (
        "This site has no demand file; upload one, or run a single building"
    )

    # Only an upload writes the upload records.
    await save_metadata({"asset_files": asset_files, "uploaded_files": records})
    run = await run_site(client, headers, env["id"], asset_files=asset_files)
    assert run["status"] == "FAILED"
    assert "no demand file" in run["error_message"]

    # The path in a record does not lead to a file either.
    async with TestSession() as db:
        await db.execute(
            update(Environment)
            .where(Environment.id == env["id"])
            .values(metadata_={"uploaded_files": records})
        )
        await db.commit()
    run = await run_site(client, headers, env["id"], asset_files=asset_files)
    assert run["status"] == "FAILED"
    assert "no longer on the server" in run["error_message"]
    assert str(tmp_path) not in run["error_message"]

    async with TestSession() as db:
        await db.execute(
            update(Environment).where(Environment.id == env["id"]).values(metadata_={})
        )
        await db.commit()
    await save_metadata({"asset_files": asset_files})
    await upload(client, headers, env["id"], "demand", year_csv(123))
    for algorithm in (BUILDING_MODEL, "ai_dispatch"):
        run = await run_site(
            client, headers, env["id"], algorithm=algorithm, asset_files=asset_files
        )
        assert run["status"] == "COMPLETED", run["error_message"]
        series = run["result_summary"]["1"]["series"]
        assert series["demand"] == [123] * HOURS
        assert series["pv"] == [0] * HOURS
        assert run["result_summary"]["1"]["inputs"]["pv"] == {"source": "none"}


async def test_run_stops_when_the_uploaded_file_is_not_one_full_year(
    client: AsyncClient,
) -> None:
    headers, env = await create_site(client, "short@example.com")
    await upload(client, headers, env["id"], "demand", year_csv(5, hours=HOURS - 1))

    run = await run_site(client, headers, env["id"])

    assert run["status"] == "FAILED"
    assert run["error_message"].startswith("my-demand.csv has 8759 rows")


async def test_sample_data_runs_only_on_the_demo_site_and_is_marked(
    client: AsyncClient, tmp_path: Path
) -> None:
    samples = tmp_path / "samples"
    seeded = {
        "electricity_demand_csv": {"name": "demand_kw.csv", "kind": "demand"},
        "pv_generation_csv": {"name": "pv_kw.csv", "kind": "production"},
    }

    async def site_with_sample(email: str) -> tuple[dict[str, str], int]:
        headers, env = await create_site(client, email)
        await client.patch(
            f"/api/v1/environments/{env['id']}",
            json={"metadata": {"asset_files": seeded}},
            headers=headers,
        )
        return headers, env["id"]

    demo, demo_env = await site_with_sample(site_profiles.DEMO_ACCOUNT_EMAIL)
    missing = await run_site(client, demo, demo_env, asset_files=seeded)
    assert missing["status"] == "FAILED"
    assert "sample" in missing["error_message"]
    assert str(tmp_path) not in json.dumps(missing)

    samples.mkdir()
    (samples / "demand_kw.csv").write_bytes(year_csv(8, "demand_kw"))
    (samples / "pv_kw.csv").write_bytes(year_csv(2, "pv_kw"))

    run = await run_site(client, demo, demo_env, asset_files=seeded)
    assert run["status"] == "COMPLETED", run["error_message"]
    assert run["result_summary"]["1"]["series"]["demand"] == [8] * HOURS
    assert run["result_summary"]["1"]["inputs"] == {
        "demand": {"source": "sample", "file": "demand_kw.csv"},
        "pv": {"source": "sample", "file": "pv_kw.csv"},
    }

    other, other_env = await site_with_sample("planner@example.com")
    run = await run_site(client, other, other_env, asset_files=seeded)
    assert run["status"] == "FAILED"
    assert "no demand file" in run["error_message"]
