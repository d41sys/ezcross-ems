"""Cross-tenant IDOR hardening, clone re-verification, CSV sanitization, and
ExperimentCreate finiteness tests.
"""

from __future__ import annotations

import csv
import io
import uuid
from collections.abc import AsyncGenerator

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.endpoints.experiments import ExperimentCreate, _rows_to_csv
from app.core.database import get_db
from app.main import app
from app.models.building import Building
from app.models.dataset import Dataset
from app.models.enums import (
    BuildingType,
    DatasetCategory,
    ExperimentStatus,
    FileType,
    WorkspaceRole,
)
from app.models.environment import Environment
from app.models.experiment import Experiment
from app.models.lec import LEC
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMember
from app.services.engine_registry import list_engines
from app.services.experiment_runner import (
    _coupled_demand_values,
    _load_scoped_buildings,
)
from app.services.experiment_service import sanitize_csv_cell
from tests.conftest import TestSession


class _DummyTaskResult:
    id = "dummy-celery-task-id"


def _first_engine_id() -> str:
    return list_engines()[0].id


async def _register_client(prefix: str) -> tuple[AsyncClient, str]:
    """Register a fresh user and return an authenticated AsyncClient and email."""

    async def override_get_db() -> AsyncGenerator[AsyncSession, None]:
        async with TestSession() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    transport = ASGITransport(app=app)
    client = AsyncClient(transport=transport, base_url="http://test")
    email = f"{prefix}-{uuid.uuid4().hex[:8]}@example.com"
    resp = await client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": "testpassword123",
            "name": f"User {prefix}",
        },
    )
    assert resp.status_code == 201, f"Registration failed: {resp.text}"
    client.headers.update({"Authorization": f"Bearer {resp.json()['access_token']}"})
    return client, email


async def _get_user(db: AsyncSession, email: str) -> User:
    result = await db.execute(select(User).where(User.email == email))
    return result.scalar_one()


async def _create_env_building_lec(
    db: AsyncSession,
    owner: User,
    label: str,
) -> tuple[Environment, Building, LEC]:
    env = Environment(
        name=f"{label} Env",
        environment_type="LEC",
        country="NL",
        latitude=52.37,
        longitude=4.89,
        user_id=owner.id,
    )
    db.add(env)
    await db.flush()

    lec = LEC(
        name=f"{label} LEC",
        transformer_capacity_kw=500.0,
        environment_id=env.id,
    )
    db.add(lec)
    await db.flush()

    building = Building(
        environment_id=env.id,
        lec_id=lec.id,
        building_type=BuildingType.OFFICE,
        floor_area_m2=250.0,
        name=f"{label} Building",
    )
    db.add(building)
    await db.commit()
    await db.refresh(env)
    await db.refresh(lec)
    await db.refresh(building)
    return env, building, lec


# ---------------------------------------------------------------------------
# 1-5: Cross-tenant IDOR & existence-oracle tests on POST /api/v1/experiments
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_create_experiment_rejects_foreign_building_id_with_uniform_404(
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """User B cannot target User A's building_id from User B's own environment."""
    enqueued: list[int] = []
    monkeypatch.setattr(
        "app.api.v1.endpoints.experiments.run_experiment_task.delay",
        lambda exp_id: enqueued.append(exp_id) or _DummyTaskResult(),
    )

    client_a, email_a = await _register_client("idor-a")
    client_b, email_b = await _register_client("idor-b")
    try:
        user_a = await _get_user(db, email_a)
        user_b = await _get_user(db, email_b)
        _, bld_a, _ = await _create_env_building_lec(db, user_a, "TenantA")
        env_b, bld_b, _ = await _create_env_building_lec(db, user_b, "TenantB")

        # 1. Pure foreign building_id with own environment_id
        resp_foreign = await client_b.post(
            "/api/v1/experiments",
            json={
                "name": "Cross-tenant building IDOR",
                "environment_id": env_b.id,
                "engine_id": _first_engine_id(),
                "service": "optimisation",
                "algorithm_ids": ["rule_based"],
                "kpi_ids": ["self_suff"],
                "optimization_scope": "building",
                "building_ids": [bld_a.id],
            },
        )
        assert resp_foreign.status_code == 404, resp_foreign.text

        # Nonexistent building_id returns identical 404 detail (no existence oracle)
        resp_missing = await client_b.post(
            "/api/v1/experiments",
            json={
                "name": "Missing building",
                "environment_id": env_b.id,
                "engine_id": _first_engine_id(),
                "service": "optimisation",
                "algorithm_ids": ["rule_based"],
                "kpi_ids": ["self_suff"],
                "optimization_scope": "building",
                "building_ids": [999_999],
            },
        )
        assert resp_missing.status_code == 404, resp_missing.text
        assert resp_foreign.json()["detail"] == resp_missing.json()["detail"]

        # 2. Mixed owned + foreign building_ids
        resp_mixed = await client_b.post(
            "/api/v1/experiments",
            json={
                "name": "Mixed owned+foreign buildings",
                "environment_id": env_b.id,
                "engine_id": _first_engine_id(),
                "service": "optimisation",
                "algorithm_ids": ["rule_based"],
                "kpi_ids": ["self_suff"],
                "optimization_scope": "building",
                "building_ids": [bld_b.id, bld_a.id],
            },
        )
        assert resp_mixed.status_code == 404, resp_mixed.text

        # 3. environment_id=None with foreign building_id
        resp_no_env = await client_b.post(
            "/api/v1/experiments",
            json={
                "name": "No-env foreign building",
                "environment_id": None,
                "engine_id": _first_engine_id(),
                "service": "optimisation",
                "algorithm_ids": ["rule_based"],
                "kpi_ids": ["self_suff"],
                "optimization_scope": "building",
                "building_ids": [bld_a.id],
            },
        )
        assert resp_no_env.status_code == 404, resp_no_env.text
        assert enqueued == []
    finally:
        await client_a.aclose()
        await client_b.aclose()


@pytest.mark.asyncio
async def test_create_experiment_rejects_foreign_lec_id_with_uniform_404(
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """User B cannot target User A's lec_id (with or without environment_id)."""
    enqueued: list[int] = []
    monkeypatch.setattr(
        "app.api.v1.endpoints.experiments.run_experiment_task.delay",
        lambda exp_id: enqueued.append(exp_id) or _DummyTaskResult(),
    )

    client_a, email_a = await _register_client("lec-a")
    client_b, email_b = await _register_client("lec-b")
    try:
        user_a = await _get_user(db, email_a)
        user_b = await _get_user(db, email_b)
        _, _, lec_a = await _create_env_building_lec(db, user_a, "LecA")
        env_b, _, _ = await _create_env_building_lec(db, user_b, "LecB")

        resp_foreign = await client_b.post(
            "/api/v1/experiments",
            json={
                "name": "Cross-tenant LEC IDOR",
                "environment_id": env_b.id,
                "engine_id": _first_engine_id(),
                "service": "optimisation",
                "algorithm_ids": ["rule_based"],
                "kpi_ids": ["self_suff"],
                "optimization_scope": "lec",
                "lec_id": lec_a.id,
            },
        )
        assert resp_foreign.status_code == 404, resp_foreign.text

        resp_missing = await client_b.post(
            "/api/v1/experiments",
            json={
                "name": "Nonexistent LEC",
                "environment_id": env_b.id,
                "engine_id": _first_engine_id(),
                "service": "optimisation",
                "algorithm_ids": ["rule_based"],
                "kpi_ids": ["self_suff"],
                "optimization_scope": "lec",
                "lec_id": 999_999,
            },
        )
        assert resp_missing.status_code == 404, resp_missing.text
        assert resp_foreign.json()["detail"] == resp_missing.json()["detail"]

        resp_no_env = await client_b.post(
            "/api/v1/experiments",
            json={
                "name": "No-env foreign LEC",
                "environment_id": None,
                "engine_id": _first_engine_id(),
                "service": "optimisation",
                "algorithm_ids": ["rule_based"],
                "kpi_ids": ["self_suff"],
                "optimization_scope": "lec",
                "lec_id": lec_a.id,
            },
        )
        assert resp_no_env.status_code == 404, resp_no_env.text
        assert enqueued == []
    finally:
        await client_a.aclose()
        await client_b.aclose()


@pytest.mark.asyncio
async def test_create_experiment_rejects_foreign_forecast_source_without_oracle(
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Foreign forecast_source_experiment_id returns the exact same 404 as missing."""
    monkeypatch.setattr(
        "app.api.v1.endpoints.experiments.run_experiment_task.delay",
        lambda _id: _DummyTaskResult(),
    )

    client_a, email_a = await _register_client("fc-a")
    client_b, email_b = await _register_client("fc-b")
    try:
        user_a = await _get_user(db, email_a)
        user_b = await _get_user(db, email_b)
        env_a, _, _ = await _create_env_building_lec(db, user_a, "FcA")
        env_b, _, _ = await _create_env_building_lec(db, user_b, "FcB")

        src_resp = await client_a.post(
            "/api/v1/experiments",
            json={
                "name": "User A Forecast Source",
                "environment_id": env_a.id,
                "engine_id": _first_engine_id(),
                "service": "optimisation",
                "algorithm_ids": ["rule_based"],
                "kpi_ids": ["self_suff"],
            },
        )
        assert src_resp.status_code == 201, src_resp.text
        user_a_exp_id = src_resp.json()["id"]

        resp_foreign = await client_b.post(
            "/api/v1/experiments",
            json={
                "name": "Coupled with foreign forecast",
                "environment_id": env_b.id,
                "engine_id": _first_engine_id(),
                "service": "optimisation",
                "algorithm_ids": ["rule_based"],
                "kpi_ids": ["self_suff"],
                "forecast_source_experiment_id": user_a_exp_id,
            },
        )
        assert resp_foreign.status_code == 404, resp_foreign.text

        resp_missing = await client_b.post(
            "/api/v1/experiments",
            json={
                "name": "Coupled with nonexistent forecast",
                "environment_id": env_b.id,
                "engine_id": _first_engine_id(),
                "service": "optimisation",
                "algorithm_ids": ["rule_based"],
                "kpi_ids": ["self_suff"],
                "forecast_source_experiment_id": 999_999,
            },
        )
        assert resp_missing.status_code == 404, resp_missing.text
        assert resp_foreign.json()["detail"] == resp_missing.json()["detail"]
    finally:
        await client_a.aclose()
        await client_b.aclose()


# ---------------------------------------------------------------------------
# 6: Clone re-verification (deleted building / deleted forecast / revoked dataset)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_clone_revalidates_deleted_building_and_does_not_enqueue(
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cloning fails with 404 (without enqueuing) after target building is deleted."""
    enqueued: list[int] = []
    monkeypatch.setattr(
        "app.api.v1.endpoints.experiments.run_experiment_task.delay",
        lambda exp_id: enqueued.append(exp_id) or _DummyTaskResult(),
    )

    client_a, email_a = await _register_client("clone-bld")
    try:
        user_a = await _get_user(db, email_a)
        env_a, bld_a, _ = await _create_env_building_lec(db, user_a, "CloneBld")

        create_resp = await client_a.post(
            "/api/v1/experiments",
            json={
                "name": "Target building run",
                "environment_id": env_a.id,
                "engine_id": _first_engine_id(),
                "service": "optimisation",
                "algorithm_ids": ["rule_based"],
                "kpi_ids": ["self_suff"],
                "optimization_scope": "building",
                "building_ids": [bld_a.id],
            },
        )
        assert create_resp.status_code == 201, create_resp.text
        exp_id = create_resp.json()["id"]
        assert len(enqueued) == 1

        # Delete the targeted building so the source experiment's reference is stale.
        await db.execute(delete(Building).where(Building.id == bld_a.id))
        await db.commit()

        clone_resp = await client_a.post(f"/api/v1/experiments/{exp_id}/clone")
        assert clone_resp.status_code == 404, clone_resp.text
        assert len(enqueued) == 1
    finally:
        await client_a.aclose()


@pytest.mark.asyncio
async def test_clone_revalidates_deleted_forecast_source_and_does_not_enqueue(
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cloning fails with 404 (without enqueuing) after forecast_source_experiment_id is deleted."""
    enqueued: list[int] = []
    monkeypatch.setattr(
        "app.api.v1.endpoints.experiments.run_experiment_task.delay",
        lambda exp_id: enqueued.append(exp_id) or _DummyTaskResult(),
    )

    client_a, email_a = await _register_client("clone-fc")
    try:
        user_a = await _get_user(db, email_a)
        env_a, _, _ = await _create_env_building_lec(db, user_a, "CloneFc")

        src_resp = await client_a.post(
            "/api/v1/experiments",
            json={
                "name": "Source forecast",
                "environment_id": env_a.id,
                "engine_id": _first_engine_id(),
                "service": "optimisation",
                "algorithm_ids": ["rule_based"],
                "kpi_ids": ["self_suff"],
            },
        )
        assert src_resp.status_code == 201, src_resp.text
        src_exp_id = src_resp.json()["id"]

        coupled_resp = await client_a.post(
            "/api/v1/experiments",
            json={
                "name": "Coupled optimisation",
                "environment_id": env_a.id,
                "engine_id": _first_engine_id(),
                "service": "optimisation",
                "algorithm_ids": ["rule_based"],
                "kpi_ids": ["self_suff"],
                "forecast_source_experiment_id": src_exp_id,
            },
        )
        assert coupled_resp.status_code == 201, coupled_resp.text
        coupled_exp_id = coupled_resp.json()["id"]
        assert len(enqueued) == 2

        await db.execute(delete(Experiment).where(Experiment.id == src_exp_id))
        await db.commit()

        clone_resp = await client_a.post(f"/api/v1/experiments/{coupled_exp_id}/clone")
        assert clone_resp.status_code == 404, clone_resp.text
        assert len(enqueued) == 2
    finally:
        await client_a.aclose()


@pytest.mark.asyncio
async def test_clone_revalidates_revoked_workspace_dataset_access(
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cloning rejects a run whose workspace dataset access has been revoked."""
    enqueued: list[int] = []
    monkeypatch.setattr(
        "app.api.v1.endpoints.experiments.run_experiment_task.delay",
        lambda exp_id: enqueued.append(exp_id) or _DummyTaskResult(),
    )

    client_a, email_a = await _register_client("clone-ds-a")
    client_b, email_b = await _register_client("clone-ds-b")
    try:
        user_a = await _get_user(db, email_a)
        user_b = await _get_user(db, email_b)

        ws = Workspace(
            name="Shared Research WS",
            slug=f"ws-{uuid.uuid4().hex[:8]}",
            owner_id=user_b.id,
        )
        db.add(ws)
        await db.flush()
        db.add_all(
            [
                WorkspaceMember(
                    workspace_id=ws.id,
                    user_id=user_b.id,
                    role=WorkspaceRole.OWNER,
                ),
                WorkspaceMember(
                    workspace_id=ws.id,
                    user_id=user_a.id,
                    role=WorkspaceRole.VIEWER,
                ),
            ]
        )
        dataset = Dataset(
            workspace_id=ws.id,
            name="Workspace Load CSV",
            file_type=FileType.CSV,
            category=DatasetCategory.DEMAND,
            file_path="uploads/shared_load.csv",
            file_size_bytes=128,
            uploaded_by=user_b.id,
            tags=[],
        )
        db.add(dataset)
        await db.commit()
        await db.refresh(dataset)

        # User A legitimately creates a forecasting experiment while a workspace member.
        create_resp = await client_a.post(
            "/api/v1/experiments",
            json={
                "name": "Forecast using workspace dataset",
                "engine_id": _first_engine_id(),
                "service": "forecasting",
                "dataset_id": dataset.id,
                "target_column": "load_kw",
                "algorithm_ids": ["tide"],
                "kpi_ids": ["mae"],
            },
        )
        assert create_resp.status_code == 201, create_resp.text
        exp_id = create_resp.json()["id"]
        assert len(enqueued) == 1

        # Revoke User A's membership in the shared workspace.
        await db.execute(
            delete(WorkspaceMember).where(
                WorkspaceMember.workspace_id == ws.id,
                WorkspaceMember.user_id == user_a.id,
            )
        )
        await db.commit()

        # Cloning must now fail with 403 and must NOT enqueue a Celery task.
        clone_resp = await client_a.post(f"/api/v1/experiments/{exp_id}/clone")
        assert clone_resp.status_code == 403, clone_resp.text
        assert len(enqueued) == 1
    finally:
        await client_a.aclose()
        await client_b.aclose()


# ---------------------------------------------------------------------------
# 7: Worker defense-in-depth checks in experiment_runner.py
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_runner_rejects_tampered_foreign_building_lec_and_forecast_source(
    db: AsyncSession,
) -> None:
    """Runner defense-in-depth blocks tampered DB rows referencing another tenant."""
    client_a, email_a = await _register_client("runner-a")
    client_b, email_b = await _register_client("runner-b")
    try:
        user_a = await _get_user(db, email_a)
        user_b = await _get_user(db, email_b)
        env_a, bld_a, lec_a = await _create_env_building_lec(db, user_a, "RunA")
        env_b, _, _ = await _create_env_building_lec(db, user_b, "RunB")

        tampered_bld_exp = Experiment(
            name="Tampered building scope",
            created_by=user_b.id,
            environment_id=env_b.id,
            engine_id="ezcross",
            service="optimisation",
            algorithm_ids=["rule_based"],
            kpi_ids=["self_suff"],
            optimization_scope="building",
            building_ids=[bld_a.id],
            status=ExperimentStatus.QUEUED,
        )
        db.add(tampered_bld_exp)

        tampered_lec_exp = Experiment(
            name="Tampered LEC scope",
            created_by=user_b.id,
            environment_id=env_b.id,
            engine_id="ezcross",
            service="optimisation",
            algorithm_ids=["rule_based"],
            kpi_ids=["self_suff"],
            optimization_scope="lec",
            lec_id=lec_a.id,
            status=ExperimentStatus.QUEUED,
        )
        db.add(tampered_lec_exp)

        user_a_exp = Experiment(
            name="User A Forecast",
            created_by=user_a.id,
            environment_id=env_a.id,
            engine_id="ezcross",
            service="forecasting",
            algorithm_ids=["tide"],
            kpi_ids=["mae"],
            status=ExperimentStatus.COMPLETED,
            results={"forecastRows": [{"forecasted": 10.0}]},
        )
        db.add(user_a_exp)
        await db.commit()
        await db.refresh(tampered_bld_exp)
        await db.refresh(tampered_lec_exp)
        await db.refresh(user_a_exp)

        with pytest.raises(ValueError, match="do not belong to environment"):
            await _load_scoped_buildings(db, tampered_bld_exp)

        with pytest.raises(ValueError, match="LEC .* not found in environment"):
            await _load_scoped_buildings(db, tampered_lec_exp)

        tampered_fc_foreign = Experiment(
            name="Tampered foreign forecast source",
            created_by=user_b.id,
            environment_id=env_b.id,
            engine_id="ezcross",
            service="optimisation",
            algorithm_ids=["rule_based"],
            kpi_ids=["self_suff"],
            forecast_source_experiment_id=user_a_exp.id,
            status=ExperimentStatus.QUEUED,
        )
        tampered_fc_missing = Experiment(
            name="Tampered missing forecast source",
            created_by=user_b.id,
            environment_id=env_b.id,
            engine_id="ezcross",
            service="optimisation",
            algorithm_ids=["rule_based"],
            kpi_ids=["self_suff"],
            forecast_source_experiment_id=999_999,
            status=ExperimentStatus.QUEUED,
        )

        with pytest.raises(ValueError) as exc_foreign:
            await _coupled_demand_values(db, tampered_fc_foreign)
        with pytest.raises(ValueError) as exc_missing:
            await _coupled_demand_values(db, tampered_fc_missing)

        assert str(exc_foreign.value) == "Forecast source experiment not found"
        assert str(exc_foreign.value) == str(exc_missing.value)
    finally:
        await client_a.aclose()
        await client_b.aclose()


# ---------------------------------------------------------------------------
# 8: OWASP CWE-1236 CSV formula sanitization (unit + export endpoint)
# ---------------------------------------------------------------------------


def test_sanitize_csv_cell_and_rows_to_csv_neutralize_formulas() -> None:
    """Dangerous CSV formulas & headers are prefixed with '; numerics stay intact."""
    assert sanitize_csv_cell("=CMD|' /C calc'!A0") == "'=CMD|' /C calc'!A0"
    assert sanitize_csv_cell("+1+1") == "'+1+1"
    assert sanitize_csv_cell("-1+1") == "'-1+1"
    assert sanitize_csv_cell("@SUM(A1:A2)") == "'@SUM(A1:A2)"
    assert sanitize_csv_cell("\t=2+2") == "'\t=2+2"
    assert sanitize_csv_cell("\r=2+2") == "'\r=2+2"
    assert sanitize_csv_cell("  =HYPERLINK(1)") == "'  =HYPERLINK(1)"
    # Plain finite signed numbers & numeric primitives preserved
    assert sanitize_csv_cell(-12.5) == -12.5
    assert sanitize_csv_cell("-12.5") == "-12.5"
    assert sanitize_csv_cell("+42") == "+42"
    assert sanitize_csv_cell(42) == 42
    assert sanitize_csv_cell(True) is True
    assert sanitize_csv_cell("normal_label") == "normal_label"

    csv_text = _rows_to_csv(
        [
            {
                "=EVIL_HDR": "=CMD|' /C calc'!A0",
                "plus_formula": "+1+1",
                "at_formula": "@SUM(A1:A2)",
                "tab_formula": "\t=2+2",
                "float_neg": -12.5,
                "str_neg": "-12.5",
                "nested": {"ignored": True},
            }
        ]
    )
    parsed = list(csv.reader(io.StringIO(csv_text)))
    assert len(parsed) == 2
    assert parsed[0] == [
        "'=EVIL_HDR",
        "plus_formula",
        "at_formula",
        "tab_formula",
        "float_neg",
        "str_neg",
    ]
    assert parsed[1] == [
        "'=CMD|' /C calc'!A0",
        "'+1+1",
        "'@SUM(A1:A2)",
        "'\t=2+2",
        "-12.5",
        "-12.5",
    ]


@pytest.mark.asyncio
async def test_export_experiment_csv_neutralizes_formula_injection(
    auth_client: AsyncClient,
    environment_id: int,
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GET /api/v1/experiments/{id}/export?format=csv neutralizes formula cells."""
    monkeypatch.setattr(
        "app.api.v1.endpoints.experiments.run_experiment_task.delay",
        lambda _id: _DummyTaskResult(),
    )
    resp = await auth_client.post(
        "/api/v1/experiments",
        json={
            "name": "Formula export run",
            "environment_id": environment_id,
            "engine_id": _first_engine_id(),
            "service": "optimisation",
            "algorithm_ids": ["rule_based"],
            "kpi_ids": ["self_suff"],
        },
    )
    assert resp.status_code == 201, resp.text
    exp_id = resp.json()["id"]

    res = await db.execute(select(Experiment).where(Experiment.id == exp_id))
    exp = res.scalar_one()
    exp.results = {
        "dataframeRows": [
            {
                "label": "=CMD|' /C calc'!A0",
                "plus": "+1+1",
                "at": "@SUM(A1:A2)",
                "tab": "\t=2+2",
                "delta_kw": -12.5,
                "delta_str": "-12.5",
            }
        ]
    }
    await db.commit()

    csv_resp = await auth_client.get(f"/api/v1/experiments/{exp_id}/export?format=csv")
    assert csv_resp.status_code == 200, csv_resp.text
    parsed = list(csv.reader(io.StringIO(csv_resp.text)))
    assert len(parsed) == 2
    row = dict(zip(parsed[0], parsed[1], strict=True))
    assert row["label"] == "'=CMD|' /C calc'!A0"
    assert row["plus"] == "'+1+1"
    assert row["at"] == "'@SUM(A1:A2)"
    assert row["tab"] == "'\t=2+2"
    assert row["delta_kw"] == "-12.5"
    assert row["delta_str"] == "-12.5"


# ---------------------------------------------------------------------------
# 9: ExperimentCreate rejects NaN / Infinity floats (unit + HTTP 422)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_fields",
    [
        {"latitude": float("nan")},
        {"latitude": float("inf")},
        {"longitude": float("-inf")},
        {"quantile_levels": [0.5, float("nan")]},
        {"backtest_config": {"folds": 3, "step": float("nan")}},
        {"backtest_config": {"nested": {"weights": [1.0, float("inf")]}}},
        {"metalearn_config": {"dataset_name": "ds", "alpha": float("-inf")}},
    ],
)
def test_experiment_create_model_rejects_non_finite_floats(
    bad_fields: dict[str, object],
) -> None:
    """ExperimentCreate rejects NaN/Inf in scalars, quantile_levels, and JSON dicts."""
    payload: dict[str, object] = {
        "name": "Finite check",
        "engine_id": "ezcross",
        "service": "optimisation",
        "algorithm_ids": ["rule_based"],
        "kpi_ids": ["self_suff"],
        **bad_fields,
    }
    with pytest.raises(ValidationError):
        ExperimentCreate.model_validate(payload)


@pytest.mark.parametrize(
    "raw_json",
    [
        '{"name":"NaN lat","engine_id":"ezcross","service":"optimisation","algorithm_ids":["rule_based"],"kpi_ids":["self_suff"],"latitude":NaN}',
        '{"name":"Inf quantile","engine_id":"ezcross","service":"optimisation","algorithm_ids":["rule_based"],"kpi_ids":["self_suff"],"quantile_levels":[0.5,Infinity]}',
        '{"name":"NaN backtest","engine_id":"ezcross","service":"optimisation","algorithm_ids":["rule_based"],"kpi_ids":["self_suff"],"backtest_config":{"lr":NaN}}',
        '{"name":"Inf metalearn","engine_id":"ezcross","service":"optimisation","algorithm_ids":["rule_based"],"kpi_ids":["self_suff"],"metalearn_config":{"threshold":-Infinity}}',
    ],
)
def test_experiment_create_model_validate_json_rejects_non_finite_tokens(
    raw_json: str,
) -> None:
    """ExperimentCreate.model_validate_json rejects raw NaN / Infinity tokens."""
    with pytest.raises(ValidationError):
        ExperimentCreate.model_validate_json(raw_json)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload",
    [
        {
            "name": "NaN lat string",
            "engine_id": "ezcross",
            "service": "optimisation",
            "algorithm_ids": ["rule_based"],
            "kpi_ids": ["self_suff"],
            "latitude": "NaN",
        },
        {
            "name": "Inf lon string",
            "engine_id": "ezcross",
            "service": "optimisation",
            "algorithm_ids": ["rule_based"],
            "kpi_ids": ["self_suff"],
            "longitude": "Infinity",
        },
        {
            "name": "Inf quantile string",
            "engine_id": "ezcross",
            "service": "optimisation",
            "algorithm_ids": ["rule_based"],
            "kpi_ids": ["self_suff"],
            "quantile_levels": [0.5, "-Infinity"],
        },
    ],
)
async def test_create_experiment_endpoint_returns_422_for_non_finite_json(
    auth_client: AsyncClient,
    payload: dict[str, object],
) -> None:
    """HTTP POST /api/v1/experiments returns 422 for non-finite numeric payloads."""
    resp = await auth_client.post("/api/v1/experiments", json=payload)
    assert resp.status_code == 422, resp.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "raw_bytes",
    [
        b'{"name":"NaN lat","engine_id":"ezcross","service":"optimisation","algorithm_ids":["rule_based"],"kpi_ids":["self_suff"],"latitude":NaN}',
        b'{"name":"Inf quantile","engine_id":"ezcross","service":"optimisation","algorithm_ids":["rule_based"],"kpi_ids":["self_suff"],"quantile_levels":[0.5,Infinity]}',
        b'{"name":"NaN backtest","engine_id":"ezcross","service":"optimisation","algorithm_ids":["rule_based"],"kpi_ids":["self_suff"],"backtest_config":{"lr":NaN}}',
        b'{"name":"Inf metalearn","engine_id":"ezcross","service":"optimisation","algorithm_ids":["rule_based"],"kpi_ids":["self_suff"],"metalearn_config":{"threshold":-Infinity}}',
    ],
)
async def test_create_experiment_endpoint_returns_422_for_raw_unquoted_non_finite_json(
    auth_client: AsyncClient,
    raw_bytes: bytes,
) -> None:
    """Raw unquoted NaN/Infinity/-Infinity JSON returns 422 with valid JSON (never 500)."""
    resp = await auth_client.post(
        "/api/v1/experiments",
        content=raw_bytes,
        headers={"Content-Type": "application/json"},
    )
    assert resp.status_code == 422, resp.text
    body = resp.json()
    assert isinstance(body.get("detail"), list)
    assert body["detail"]
