"""Async PostgreSQL integration tests for Issue #32: Explanations compute, store and show."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.main import app
from app.models.enums import (
    CounterfactualProposalState,
    ExperimentStatus,
    ExplanationArtifactStatus,
    WorkspaceRole,
)
from app.models.experiment import Experiment
from app.models.explanation_artifact import (
    CounterfactualProposal,
    ExplanationArtifact,
    ExplanationBlock,
)
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMember


async def _create_workspace(db: AsyncSession, owner: User) -> Workspace:
    ws = Workspace(
        name=f"Expl WS {uuid.uuid4().hex[:6]}",
        slug=f"expl-ws-{uuid.uuid4().hex[:8]}",
        owner_id=owner.id,
    )
    db.add(ws)
    await db.flush()
    db.add(
        WorkspaceMember(
            workspace_id=ws.id,
            user_id=owner.id,
            role=WorkspaceRole.OWNER,
        )
    )
    await db.flush()
    return ws


def _sample_forecast_results() -> dict[str, Any]:
    return {
        "forecastRows": [
            {
                "t": "D1 00:00",
                "timestamp": "2026-05-01T00:00:00Z",
                "hour": 0,
                "day": 0,
                "actual": 10.0,
                "forecasted": 11.0,
                "error": 1.0,
                "p10": 8.0,
                "p50": 11.0,
                "p90": 14.0,
                "temperature_2m": 10.0,
                "solar_irradiance": 0.0,
            },
            {
                "t": "D1 06:00",
                "timestamp": "2026-05-01T06:00:00Z",
                "hour": 6,
                "day": 0,
                "actual": 20.0,
                "forecasted": 19.0,
                "error": -1.0,
                "p10": 16.0,
                "p50": 19.0,
                "p90": 22.0,
                "temperature_2m": 15.0,
                "solar_irradiance": 200.0,
            },
            {
                "t": "D1 12:00",
                "timestamp": "2026-05-01T12:00:00Z",
                "hour": 12,
                "day": 0,
                "actual": 30.0,
                "forecasted": 31.0,
                "error": 1.0,
                "p10": 27.0,
                "p50": 31.0,
                "p90": 35.0,
                "temperature_2m": 20.0,
                "solar_irradiance": 650.0,
            },
            {
                "t": "D1 18:00",
                "timestamp": "2026-05-01T18:00:00Z",
                "hour": 18,
                "day": 0,
                "actual": 40.0,
                "forecasted": 39.0,
                "error": -1.0,
                "p10": 35.0,
                "p50": 39.0,
                "p90": 43.0,
                "temperature_2m": 25.0,
                "solar_irradiance": 150.0,
            },
        ],
        "forecastConfig": {
            "dataset": "nl_load_weather_2026",
            "modelId": "innova-tide-load-v1",
            "covariateColumns": ["temperature_2m", "solar_irradiance"],
        },
    }


async def _create_experiment(
    db: AsyncSession,
    owner: User,
    workspace: Workspace,
    *,
    service: str = "forecasting",
    target_column: str = "Realisatie [kWh]",
    results: dict[str, Any] | None = None,
    status: ExperimentStatus = ExperimentStatus.COMPLETED,
) -> Experiment:
    exp = Experiment(
        name=f"Run {uuid.uuid4().hex[:6]}",
        workspace_id=workspace.id,
        environment_id=None,
        engine_id="ezcross",
        service=service,
        created_by=owner.id,
        algorithm_ids=["tide"],
        kpi_ids=["mae", "rmse"],
        status=status,
        target_column=target_column,
        results=results if results is not None else _sample_forecast_results(),
    )
    db.add(exp)
    await db.commit()
    await db.refresh(exp)
    return exp


async def _register_foreign_client() -> AsyncClient:
    """Create a second authenticated AsyncClient for IDOR testing."""
    foreign = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    unique = uuid.uuid4().hex[:8]
    resp = await foreign.post(
        "/api/v1/auth/register",
        json={
            "email": f"foreign-{unique}@example.com",
            "password": "testpassword123",
            "name": "Foreign User",
        },
    )
    assert resp.status_code == 201, resp.text
    foreign.headers.update({"Authorization": f"Bearer {resp.json()['access_token']}"})
    return foreign


@pytest.mark.asyncio
async def test_compute_store_and_fetch_explanation_linked_to_run(
    auth_client: AsyncClient, db: AsyncSession
) -> None:
    """Computing an explanation persists artifact + blocks linked to experiment_id without mutating Experiment.status."""
    user = (await db.execute(select(User).limit(1))).scalar_one()
    ws = await _create_workspace(db, user)
    exp = await _create_experiment(db, user, ws)

    # 1. Trigger computation
    post_resp = await auth_client.post(f"/api/v1/experiments/{exp.id}/explanations")
    assert post_resp.status_code == 201
    created = post_resp.json()
    assert created["status"] == "ready"
    assert created["version"] == 1
    artifact_id = created["artifact_id"]

    # 2. Verify PostgreSQL persistence & grounding provenance + untouched Experiment.status
    artifact_row = (
        await db.execute(
            select(ExplanationArtifact).where(ExplanationArtifact.id == artifact_id)
        )
    ).scalar_one()
    assert artifact_row.experiment_id == exp.id
    assert artifact_row.owner_id == user.id
    assert artifact_row.workspace_id == ws.id
    assert artifact_row.status == ExplanationArtifactStatus.READY
    assert artifact_row.quality_summary is not None
    assert artifact_row.quality_summary["mae"]["value"] == 1.0
    assert artifact_row.quality_summary["coverage_p10_p90"]["value"] == 1.0
    assert artifact_row.provenance["experiment_id"] == exp.id
    assert artifact_row.provenance["grounding"]["epistemic_label"] == "model_behaviour"
    assert artifact_row.provenance["grounding"]["causal"] is False
    assert set(artifact_row.provenance["block_ids"]) == {
        "residuals",
        "uncertainty",
        "driver_ranking",
        "feature_time_attribution",
        "sensitivity",
    }

    block_rows = list(
        (
            await db.execute(
                select(ExplanationBlock).where(
                    ExplanationBlock.artifact_id == artifact_id
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(block_rows) == 5

    await db.refresh(exp)
    assert exp.status == ExperimentStatus.COMPLETED

    # 3. Fetch stored explanation via list, artifact, blocks list, and single-block APIs
    list_resp = await auth_client.get(f"/api/v1/experiments/{exp.id}/explanations")
    assert list_resp.status_code == 200
    listed = list_resp.json()
    assert len(listed) == 1
    assert listed[0]["id"] == artifact_id
    assert listed[0]["experiment_id"] == exp.id
    assert listed[0]["quality_summary"]["mae"]["value"] == 1.0

    get_resp = await auth_client.get(f"/api/v1/explanation-artifacts/{artifact_id}")
    assert get_resp.status_code == 200
    assert get_resp.json()["experiment_id"] == exp.id

    blocks_resp = await auth_client.get(
        f"/api/v1/explanation-artifacts/{artifact_id}/blocks"
    )
    assert blocks_resp.status_code == 200
    blocks = blocks_resp.json()
    assert len(blocks) == 5
    by_id = {b["block_id"]: b for b in blocks}
    assert by_id["driver_ranking"]["inline_payload"]["features"][0]["feature"] == (
        "temperature_2m"
    )
    assert by_id["driver_ranking"]["inline_payload"]["features"][0]["importance"] == 1.0

    single_resp = await auth_client.get(
        f"/api/v1/explanation-artifacts/{artifact_id}/blocks/driver_ranking"
    )
    assert single_resp.status_code == 200
    assert single_resp.json()["inline_payload"]["features"][0]["feature"] == (
        "temperature_2m"
    )


@pytest.mark.asyncio
async def test_idempotency_force_recompute_and_failed_recovery(
    auth_client: AsyncClient, db: AsyncSession
) -> None:
    """force=False is idempotent on ready artifacts, retries failed artifacts, and force=True bumps version."""
    user = (await db.execute(select(User).limit(1))).scalar_one()
    ws = await _create_workspace(db, user)
    exp = await _create_experiment(db, user, ws)

    # First generation -> v1
    r1 = await auth_client.post(
        f"/api/v1/experiments/{exp.id}/explanations", json={"force": False}
    )
    assert r1.status_code == 201
    v1 = r1.json()
    assert v1["version"] == 1

    # Second call with force=False -> exact same artifact & version
    r2 = await auth_client.post(
        f"/api/v1/experiments/{exp.id}/explanations", json={"force": False}
    )
    assert r2.status_code == 201
    v1_again = r2.json()
    assert v1_again["artifact_id"] == v1["artifact_id"]
    assert v1_again["version"] == 1

    # Force recompute -> v2 linked to the same run
    r3 = await auth_client.post(
        f"/api/v1/experiments/{exp.id}/explanations", json={"force": True}
    )
    assert r3.status_code == 201
    v2 = r3.json()
    assert v2["version"] == 2
    assert v2["artifact_id"] != v1["artifact_id"]

    # Mark v2 as failed directly in DB, then confirm force=False recovers to v3
    v2_row = (
        await db.execute(
            select(ExplanationArtifact).where(
                ExplanationArtifact.id == v2["artifact_id"]
            )
        )
    ).scalar_one()
    v2_row.status = ExplanationArtifactStatus.FAILED
    v2_row.error = "simulated transient failure"
    await db.commit()

    r4 = await auth_client.post(
        f"/api/v1/experiments/{exp.id}/explanations", json={"force": False}
    )
    assert r4.status_code == 201
    v3 = r4.json()
    assert v3["status"] == "ready"
    assert v3["version"] == 3

    # History is preserved newest-first
    listed = (
        await auth_client.get(f"/api/v1/experiments/{exp.id}/explanations")
    ).json()
    assert [a["version"] for a in listed] == [3, 2, 1]


@pytest.mark.asyncio
async def test_learned_control_explanation_persists_blocks(
    auth_client: AsyncClient, db: AsyncSession
) -> None:
    """Learned-control runs also compute and store deterministic evidence blocks."""
    user = (await db.execute(select(User).limit(1))).scalar_one()
    ws = await _create_workspace(db, user)
    exp = await _create_experiment(
        db,
        user,
        ws,
        service="learned_control",
        target_column="reward",
        results={
            "trajectory": {
                "states": [{"soc": 0.4}, {"soc": 0.6}],
                "actions": [{"charge_kw": 2.0}, {"charge_kw": -1.5}],
                "rewards": [-0.3, 0.5],
                "reward_components": {"energy_cost": -0.3, "peak_penalty": 0.5},
            }
        },
    )

    resp = await auth_client.post(f"/api/v1/experiments/{exp.id}/explanations")
    assert resp.status_code == 201
    artifact_id = resp.json()["artifact_id"]

    blocks = (
        await auth_client.get(f"/api/v1/explanation-artifacts/{artifact_id}/blocks")
    ).json()
    assert {b["block_id"] for b in blocks} == {"trajectory", "reward_decomposition"}


@pytest.mark.asyncio
async def test_cross_user_idor_rejected_for_explanations_and_counterfactuals(
    auth_client: AsyncClient, db: AsyncSession
) -> None:
    """Another authenticated user cannot generate, read, or run explanations/counterfactuals of someone else's run."""
    owner = (await db.execute(select(User).limit(1))).scalar_one()
    ws = await _create_workspace(db, owner)
    exp = await _create_experiment(db, owner, ws)

    # Owner generates an explanation and creates a counterfactual proposal
    gen_resp = await auth_client.post(f"/api/v1/experiments/{exp.id}/explanations")
    assert gen_resp.status_code == 201
    artifact_id = gen_resp.json()["artifact_id"]

    prop_resp = await auth_client.post(
        f"/api/v1/experiments/{exp.id}/counterfactual-proposals",
        json={
            "baseline_experiment_id": exp.id,
            "parameter_changes": {"battery_capacity": 20},
            "constraints": {"battery_capacity": {"min": 5, "max": 50}},
        },
    )
    assert prop_resp.status_code == 201
    proposal = prop_resp.json()

    foreign = await _register_foreign_client()
    try:
        assert (
            await foreign.post(f"/api/v1/experiments/{exp.id}/explanations")
        ).status_code == 404
        assert (
            await foreign.get(f"/api/v1/experiments/{exp.id}/explanations")
        ).status_code == 404
        assert (
            await foreign.get(f"/api/v1/explanation-artifacts/{artifact_id}")
        ).status_code == 404
        assert (
            await foreign.get(f"/api/v1/explanation-artifacts/{artifact_id}/blocks")
        ).status_code == 404
        assert (
            await foreign.get(
                f"/api/v1/explanation-artifacts/{artifact_id}/blocks/driver_ranking"
            )
        ).status_code == 404
        assert (
            await foreign.post(
                f"/api/v1/experiments/{exp.id}/counterfactual-proposals",
                json={
                    "baseline_experiment_id": exp.id,
                    "parameter_changes": {"battery_capacity": 25},
                },
            )
        ).status_code == 404
        assert (
            await foreign.post(
                f"/api/v1/counterfactual-proposals/{proposal['id']}/run",
                json={
                    "proposal_version": proposal["version"],
                    "proposal_hash": proposal["content_hash"],
                    "idempotency_key": f"idor-{uuid.uuid4().hex[:8]}",
                },
            )
        ).status_code == 404
    finally:
        await foreign.aclose()

    # Nothing can run a proposal yet: the owner is told so, and it stays as it is.
    owner_run = await auth_client.post(
        f"/api/v1/counterfactual-proposals/{proposal['id']}/run",
        json={
            "proposal_version": proposal["version"],
            "proposal_hash": proposal["content_hash"],
            "idempotency_key": f"owner-{uuid.uuid4().hex[:8]}",
        },
    )
    assert owner_run.status_code == 501
    stored = await db.get(CounterfactualProposal, proposal["id"])
    assert stored is not None
    assert stored.state == CounterfactualProposalState.PROPOSED
