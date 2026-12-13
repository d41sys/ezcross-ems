"""AST layer-conformance, unit, and FastAPI wiring tests for Issue #383."""

from __future__ import annotations

import ast
import os
import smtplib
import sys
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

if TYPE_CHECKING:
    from app.models.enums import ProfileKind, WorkspaceRole
    from app.schemas.building import BuildingResponse
    from app.schemas.comparison import BuildingProfileResponse
    from app.schemas.regulation import RegulationSearchRequest
    from app.schemas.scenario import ScenarioResponse
    from app.schemas.workspace import WorkspaceCreate, WorkspaceRead

BACKEND_ROOT = Path(__file__).resolve().parents[2]
ENDPOINT_FILES = (
    BACKEND_ROOT / "app/api/v1/endpoints/workspaces.py",
    BACKEND_ROOT / "app/api/v1/endpoints/scenarios.py",
    BACKEND_ROOT / "app/api/v1/endpoints/regulation.py",
    BACKEND_ROOT / "app/api/v1/endpoints/buildings.py",
    BACKEND_ROOT / "app/api/v1/endpoints/building_profiles.py",
)
SERVICE_FILES = (
    BACKEND_ROOT / "app/services/workspace_endpoint_service.py",
    BACKEND_ROOT / "app/services/scenario_endpoint_service.py",
    BACKEND_ROOT / "app/services/regulation_service.py",
    BACKEND_ROOT / "app/services/building_endpoint_service.py",
    BACKEND_ROOT / "app/services/building_profile_service.py",
)
FORBIDDEN_SESSION_METHODS = frozenset(
    {"execute", "commit", "add", "delete", "refresh", "flush", "scalar", "scalars"}
)


@pytest.fixture(autouse=True, scope="module")
def _ensure_settings_env() -> None:
    os.environ.setdefault(
        "DATABASE_URL",
        "postgresql+asyncpg://digires:digires_dev@localhost:5432/digires_test",
    )
    os.environ.setdefault(
        "SECRET_KEY",
        "test-secret-key-for-unit-tests-only-32chars",
    )


def _fake_db() -> AsyncSession:
    return cast(AsyncSession, object())


def _parse_module(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _make_fake_user(
    user_id: int = 1,
    email: str = "owner@example.com",
    name: str | None = "Owner User",
) -> SimpleNamespace:
    return SimpleNamespace(id=user_id, email=email, name=name)


def _make_fake_workspace(
    workspace_id: int = 10,
    owner_id: int = 1,
    name: str = "Lab Workspace",
    slug: str = "lab-workspace",
) -> SimpleNamespace:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    return SimpleNamespace(
        id=workspace_id,
        name=name,
        slug=slug,
        description="Energy research",
        owner_id=owner_id,
        created_at=now,
        updated_at=now,
    )


def _make_fake_member(
    *,
    member_id: int = 100,
    workspace_id: int = 10,
    user_id: int = 1,
    role: WorkspaceRole | None = None,
) -> SimpleNamespace:
    from app.models.enums import WorkspaceRole

    return SimpleNamespace(
        id=member_id,
        workspace_id=workspace_id,
        user_id=user_id,
        role=role if role is not None else WorkspaceRole.OWNER,
        joined_at=datetime(2026, 1, 1, tzinfo=UTC),
    )


def _make_fake_invite(
    *,
    invite_id: int = 50,
    workspace_id: int = 10,
    email: str = "invitee@example.com",
    role: WorkspaceRole | None = None,
    token: str = "tok-abc",
) -> SimpleNamespace:
    from app.models.enums import InviteStatus, WorkspaceRole

    now = datetime(2026, 1, 1, tzinfo=UTC)
    return SimpleNamespace(
        id=invite_id,
        workspace_id=workspace_id,
        email=email,
        role=role if role is not None else WorkspaceRole.MEMBER,
        status=InviteStatus.PENDING,
        token=token,
        expires_at=now + timedelta(days=7),
        created_at=now,
    )


def _make_fake_building(
    *,
    building_id: int = 7,
    environment_id: int = 3,
    name: str = "Office A",
    is_energy_hub: bool = False,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=building_id,
        name=name,
        building_type="OFFICE",
        floor_area_m2=1000.0,
        num_floors=2,
        construction_year=2015,
        height_m=10.0,
        latitude=52.37,
        longitude=4.89,
        is_energy_hub=is_energy_hub,
        connected_to_network=False,
        heating_demand_kwh_m2_yr=50.0,
        cooling_demand_kwh_m2_yr=20.0,
        electricity_demand_kwh_m2_yr=80.0,
        environment_id=environment_id,
    )


def _make_fake_scenario(
    *,
    scenario_id: int = 21,
    environment_id: int = 3,
    name: str = "Baseline",
    strategy: str = "ScenarioStrategy.SELF_CONSUMPTION",
    parameters: dict[str, Any] | None = None,
    results: dict[str, Any] | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=scenario_id,
        name=name,
        strategy=strategy,
        parameters=parameters,
        results=results,
        environment_id=environment_id,
    )


def _make_hourly_csv(
    column_name: str,
    *,
    hours: int = 8760,
    year: int = 2023,
    delimiter: str = ",",
) -> bytes:
    start = datetime(year, 1, 1)
    lines = [delimiter.join(["timestamp", column_name])]
    for idx in range(hours):
        ts = start + timedelta(hours=idx)
        lines.append(
            delimiter.join([f"{ts:%Y-%m-%d %H:%M:%S}", f"{10.0 + idx % 5:.2f}"])
        )
    return "\n".join(lines).encode("utf-8")


# ── AST layer-conformance checks ────────────────────────────────────────────────


@pytest.mark.parametrize("endpoint_path", ENDPOINT_FILES, ids=lambda p: p.name)
def test_endpoint_has_no_repositories_cache_orm_or_db_mutations(
    endpoint_path: Path,
) -> None:
    tree = _parse_module(endpoint_path)
    allowed_model_imports = {("app.models.user", "User")}
    if endpoint_path.name == "building_profiles.py":
        allowed_model_imports.add(("app.models.enums", "ProfileKind"))

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith("app.repositories"), alias.name
                assert not alias.name.startswith("app.core.cache"), alias.name
                assert not alias.name.startswith("sqlalchemy"), alias.name
                assert not alias.name.startswith("app.models"), alias.name
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            assert not module.startswith("app.repositories"), module
            assert not module.startswith("app.core.cache"), module
            if module.startswith("sqlalchemy"):
                assert endpoint_path.name != "regulation.py", module
                assert module == "sqlalchemy.ext.asyncio", module
                imported = {alias.name for alias in node.names}
                assert imported == {"AsyncSession"}, imported
            if module.startswith("app.models"):
                for alias in node.names:
                    assert (module, alias.name) in allowed_model_imports, (
                        f"Unexpected model import {module}.{alias.name}"
                    )
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if isinstance(node.func.value, ast.Name) and node.func.value.id in {
                "db",
                "session",
            }:
                assert node.func.attr not in FORBIDDEN_SESSION_METHODS, (
                    f"Direct session call {node.func.value.id}.{node.func.attr}"
                )


@pytest.mark.parametrize(
    "source_path",
    (*ENDPOINT_FILES, *SERVICE_FILES),
    ids=lambda p: p.name,
)
def test_no_broad_except_or_lint_type_suppressions(source_path: Path) -> None:
    text = source_path.read_text(encoding="utf-8")
    assert "# type: ignore" not in text
    assert "# noqa" not in text

    tree = _parse_module(source_path)
    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler):
            assert node.type is not None, "Bare except is forbidden"
            if isinstance(node.type, ast.Name):
                assert node.type.id != "Exception", (
                    "Broad except Exception is forbidden"
                )


# ── Workspace endpoint service unit tests ───────────────────────────────────────


async def test_workspace_service_create_and_get_include_member_count(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.repositories import workspace_repository
    from app.schemas.workspace import WorkspaceCreate
    from app.services import workspace_endpoint_service, workspace_service

    ws = _make_fake_workspace()
    members = [_make_fake_member(), _make_fake_member(member_id=101, user_id=2)]

    async def fake_create(
        db: AsyncSession, user_id: int, data: WorkspaceCreate
    ) -> SimpleNamespace:
        return ws

    async def fake_get_or_404(
        db: AsyncSession, workspace_id: int, user_id: int
    ) -> SimpleNamespace:
        return ws

    async def fake_list_members(
        db: AsyncSession, workspace_id: int
    ) -> list[SimpleNamespace]:
        return members

    monkeypatch.setattr(workspace_service, "create_workspace", fake_create)
    monkeypatch.setattr(workspace_service, "get_workspace_or_404", fake_get_or_404)
    monkeypatch.setattr(workspace_repository, "list_members", fake_list_members)

    dummy_db = _fake_db()
    created = await workspace_endpoint_service.create_workspace(
        dummy_db, user_id=1, payload=WorkspaceCreate(name="Lab Workspace")
    )
    assert created.member_count == 2
    assert created.slug == "lab-workspace"

    fetched = await workspace_endpoint_service.get_workspace(
        dummy_db, workspace_id=10, user_id=1
    )
    assert fetched.member_count == 2


async def test_workspace_service_missing_member_raises_403(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.repositories import workspace_repository
    from app.schemas.workspace import WorkspaceUpdate
    from app.services import workspace_endpoint_service, workspace_service

    async def fake_get_or_404(
        db: AsyncSession, workspace_id: int, user_id: int
    ) -> SimpleNamespace:
        return _make_fake_workspace()

    async def fake_get_member(
        db: AsyncSession, workspace_id: int, user_id: int
    ) -> None:
        return None

    monkeypatch.setattr(workspace_service, "get_workspace_or_404", fake_get_or_404)
    monkeypatch.setattr(workspace_repository, "get_member", fake_get_member)

    with pytest.raises(workspace_endpoint_service.WorkspaceMembershipError) as exc_info:
        await workspace_endpoint_service.update_workspace(
            _fake_db(),
            workspace_id=10,
            user_id=99,
            payload=WorkspaceUpdate(name="Renamed"),
        )
    assert exc_info.value.status_code == 403


async def test_workspace_service_member_role_and_remove_owner_checks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.models.enums import WorkspaceRole
    from app.repositories import workspace_repository
    from app.schemas.workspace import WorkspaceMemberUpdate
    from app.services import workspace_endpoint_service, workspace_service

    acting = _make_fake_member(user_id=1, role=WorkspaceRole.OWNER)
    target = _make_fake_member(member_id=102, user_id=2, role=WorkspaceRole.OWNER)
    owner_checks: list[int] = []
    removed: list[int] = []

    async def fake_get_or_404(
        db: AsyncSession, workspace_id: int, user_id: int
    ) -> SimpleNamespace:
        return _make_fake_workspace()

    async def fake_get_member(
        db: AsyncSession, workspace_id: int, user_id: int
    ) -> SimpleNamespace | None:
        return {1: acting, 2: target}.get(user_id)

    async def fake_ensure_owner(
        db: AsyncSession,
        workspace_id: int,
        acting_member: Any,
        target_member: Any,
    ) -> None:
        owner_checks.append(target_member.user_id)

    async def fake_update_role(
        db: AsyncSession, member: Any, role: WorkspaceRole
    ) -> SimpleNamespace:
        return _make_fake_member(member_id=member.id, user_id=member.user_id, role=role)

    async def fake_get_user(db: AsyncSession, user_id: int) -> SimpleNamespace:
        return _make_fake_user(user_id=user_id, email="two@example.com", name="Two")

    async def fake_remove(db: AsyncSession, member: Any) -> None:
        removed.append(member.user_id)

    monkeypatch.setattr(workspace_service, "get_workspace_or_404", fake_get_or_404)
    monkeypatch.setattr(workspace_repository, "get_member", fake_get_member)
    monkeypatch.setattr(
        workspace_service, "ensure_owner_can_be_changed", fake_ensure_owner
    )
    monkeypatch.setattr(workspace_repository, "update_member_role", fake_update_role)
    monkeypatch.setattr(workspace_endpoint_service, "get_user_by_id", fake_get_user)
    monkeypatch.setattr(workspace_repository, "remove_member", fake_remove)

    updated = await workspace_endpoint_service.update_member_role(
        _fake_db(),
        workspace_id=10,
        acting_user_id=1,
        target_user_id=2,
        payload=WorkspaceMemberUpdate(role=WorkspaceRole.ADMIN),
    )
    assert updated.role == WorkspaceRole.ADMIN
    assert updated.user_email == "two@example.com"
    assert owner_checks == [2]

    await workspace_endpoint_service.remove_member(
        _fake_db(), workspace_id=10, acting_user_id=1, target_user_id=2
    )
    assert owner_checks == [2, 2]
    assert removed == [2]

    with pytest.raises(
        workspace_endpoint_service.WorkspaceResourceNotFoundError
    ) as missing_exc:
        await workspace_endpoint_service.remove_member(
            _fake_db(), workspace_id=10, acting_user_id=1, target_user_id=999
        )
    assert missing_exc.value.status_code == 404

    # Only an OWNER may promote someone to OWNER; an ADMIN cannot escalate (#445).
    acting.role = WorkspaceRole.ADMIN
    target.role = WorkspaceRole.MEMBER
    with pytest.raises(workspace_endpoint_service.WorkspaceMembershipError) as esc_exc:
        await workspace_endpoint_service.update_member_role(
            _fake_db(),
            workspace_id=10,
            acting_user_id=1,
            target_user_id=2,
            payload=WorkspaceMemberUpdate(role=WorkspaceRole.OWNER),
        )
    assert esc_exc.value.status_code == 403


@pytest.mark.parametrize(
    ("smtp_host", "smtp_error"),
    [
        # Delivery failure: send_invite_email wraps it in RuntimeError (#446).
        ("smtp.example.com", True),
        # Bad SMTP config: send_invite_email raises ValueError (#446).
        ("bad host", False),
    ],
    ids=["smtp-delivery-failure", "invalid-smtp-config"],
)
async def test_workspace_service_resend_invite_handles_smtp_and_idor(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    smtp_host: str,
    smtp_error: bool,
) -> None:
    from app.models.enums import WorkspaceRole
    from app.repositories import workspace_repository
    from app.services import workspace_endpoint_service, workspace_service

    acting = _make_fake_member(user_id=1, role=WorkspaceRole.ADMIN)
    own_invite = _make_fake_invite(invite_id=50, workspace_id=10)
    other_invite = _make_fake_invite(invite_id=51, workspace_id=99)

    async def fake_get_or_404(
        db: AsyncSession, workspace_id: int, user_id: int
    ) -> SimpleNamespace:
        return _make_fake_workspace(workspace_id=workspace_id)

    async def fake_get_member(
        db: AsyncSession, workspace_id: int, user_id: int
    ) -> SimpleNamespace:
        return acting

    async def fake_get_invite(
        db: AsyncSession, invite_id: int
    ) -> SimpleNamespace | None:
        return {50: own_invite, 51: other_invite}.get(invite_id)

    def fake_smtp(*args: Any, **kwargs: Any) -> None:
        raise smtplib.SMTPConnectError(421, b"SMTP down")

    from app.services import email_service

    # Exercise the real send_invite_email so the test tracks what it raises.
    monkeypatch.setenv("SMTP_HOST", smtp_host)
    monkeypatch.setenv("SMTP_USER", "mailer@example.com")
    monkeypatch.setenv("SMTP_PASSWORD", "secret")
    monkeypatch.setenv("FROM_EMAIL", "mailer@example.com")
    monkeypatch.setenv("FRONTEND_URL", "http://localhost:3000")
    if smtp_error:
        monkeypatch.setattr(email_service.smtplib, "SMTP", fake_smtp)
    monkeypatch.setattr(workspace_service, "get_workspace_or_404", fake_get_or_404)
    monkeypatch.setattr(workspace_repository, "get_member", fake_get_member)
    monkeypatch.setattr(workspace_repository, "get_invite_by_id", fake_get_invite)

    with caplog.at_level("WARNING"):
        result = await workspace_endpoint_service.resend_invite(
            _fake_db(),
            workspace_id=10,
            invite_id=50,
            user_id=1,
            inviter_name="Owner User",
        )
    assert result.id == 50
    assert "Failed to resend invite email" in caplog.text

    with pytest.raises(
        workspace_endpoint_service.WorkspaceResourceNotFoundError
    ) as idor_exc:
        await workspace_endpoint_service.resend_invite(
            _fake_db(),
            workspace_id=10,
            invite_id=51,
            user_id=1,
            inviter_name="Owner User",
        )
    assert idor_exc.value.status_code == 404


async def test_workspace_service_only_owner_can_invite_as_owner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.models.enums import WorkspaceRole
    from app.repositories import workspace_repository
    from app.schemas.workspace import WorkspaceInviteCreate
    from app.services import workspace_endpoint_service, workspace_service

    acting = _make_fake_member(user_id=1, role=WorkspaceRole.ADMIN)
    created: list[WorkspaceRole] = []

    async def fake_get_or_404(
        db: AsyncSession, workspace_id: int, user_id: int
    ) -> SimpleNamespace:
        return _make_fake_workspace(workspace_id=workspace_id)

    async def fake_get_member(
        db: AsyncSession, workspace_id: int, user_id: int
    ) -> SimpleNamespace:
        return acting

    async def fake_invite_member(
        db: AsyncSession,
        workspace: SimpleNamespace,
        invited_by_user_id: int,
        data: WorkspaceInviteCreate,
        inviter_name: str,
    ) -> SimpleNamespace:
        created.append(data.role)
        return _make_fake_invite(role=data.role)

    monkeypatch.setattr(workspace_service, "get_workspace_or_404", fake_get_or_404)
    monkeypatch.setattr(workspace_repository, "get_member", fake_get_member)
    monkeypatch.setattr(workspace_service, "invite_member", fake_invite_member)

    async def invite(role: WorkspaceRole) -> object:
        return await workspace_endpoint_service.send_invite(
            _fake_db(),
            workspace_id=10,
            user_id=1,
            inviter_name="Admin User",
            payload=WorkspaceInviteCreate(email="new@example.com", role=role),
        )

    # An ADMIN inviting as OWNER would escalate on accept; same rule as
    # update_member_role (#447).
    with pytest.raises(workspace_endpoint_service.WorkspaceMembershipError) as exc:
        await invite(WorkspaceRole.OWNER)
    assert exc.value.status_code == 403
    assert created == []

    await invite(WorkspaceRole.ADMIN)
    acting.role = WorkspaceRole.OWNER
    await invite(WorkspaceRole.OWNER)
    assert created == [WorkspaceRole.ADMIN, WorkspaceRole.OWNER]


async def test_accept_invite_rechecks_that_owner_invites_come_from_an_owner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An OWNER invite sent before the send-time check (#451), or by an owner
    demoted since, must not grant OWNER when accepted."""
    from app.models.enums import InviteStatus, WorkspaceRole
    from app.repositories import workspace_repository
    from app.services import workspace_service

    inviter = _make_fake_member(user_id=1, role=WorkspaceRole.ADMIN)
    invite = _make_fake_invite(email="new@example.com", role=WorkspaceRole.OWNER)
    invite.invited_by = 1
    invite.expires_at = datetime.now(UTC) + timedelta(days=1)
    granted: list[WorkspaceRole] = []

    async def fake_get_invite(db: AsyncSession, token: str) -> SimpleNamespace:
        return invite

    async def fake_get_member(
        db: AsyncSession, workspace_id: int, user_id: int
    ) -> SimpleNamespace | None:
        return inviter if user_id == inviter.user_id else None

    async def fake_add_member(
        db: AsyncSession, workspace_id: int, user_id: int, role: WorkspaceRole
    ) -> SimpleNamespace:
        granted.append(role)
        return _make_fake_member(user_id=user_id, role=role)

    async def fake_update_status(
        db: AsyncSession, inv: SimpleNamespace, new_status: InviteStatus
    ) -> None:
        inv.status = new_status

    monkeypatch.setattr(workspace_repository, "get_invite_by_token", fake_get_invite)
    monkeypatch.setattr(workspace_repository, "get_member", fake_get_member)
    monkeypatch.setattr(workspace_repository, "add_member", fake_add_member)
    monkeypatch.setattr(
        workspace_repository, "update_invite_status", fake_update_status
    )

    async def accept() -> object:
        return await workspace_service.accept_invite(
            _fake_db(), "tok-abc", 2, "new@example.com"
        )

    with pytest.raises(HTTPException) as exc:
        await accept()
    assert exc.value.status_code == 403
    assert granted == []
    assert invite.status == InviteStatus.PENDING

    inviter.role = WorkspaceRole.OWNER
    await accept()
    assert granted == [WorkspaceRole.OWNER]
    assert invite.status == InviteStatus.ACCEPTED


# ── Scenario endpoint service unit tests ────────────────────────────────────────


def test_parse_scenario_ids_validation() -> None:
    from app.services import scenario_endpoint_service

    assert scenario_endpoint_service.parse_scenario_ids("1, 2 ,3") == [1, 2, 3]
    with pytest.raises(scenario_endpoint_service.ScenarioValidationError) as exc_bad:
        scenario_endpoint_service.parse_scenario_ids("1,abc")
    assert exc_bad.value.status_code == 422

    with pytest.raises(scenario_endpoint_service.ScenarioValidationError) as exc_empty:
        scenario_endpoint_service.parse_scenario_ids(" , ")
    assert exc_empty.value.status_code == 422


async def test_scenario_service_ownership_and_compare_guards(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.repositories import scenario as scenario_repo
    from app.schemas.scenario import ScenarioCreate, ScenarioParameters
    from app.services import scenario_endpoint_service

    env = SimpleNamespace(id=3, user_id=1)
    kpis = {
        "annual_revenue_eur": 1200.0,
        "self_consumption_rate": 65.0,
        "peak_reduction_pct": 12.0,
        "co2_reduction_kg": 400.0,
        "risk_score": 0.2,
    }
    s_ok = _make_fake_scenario(scenario_id=1, environment_id=3, results=kpis)
    s_other_env = _make_fake_scenario(scenario_id=2, environment_id=9, results=kpis)
    s_no_results = _make_fake_scenario(scenario_id=3, environment_id=3, results=None)
    invalidated: list[str] = []

    async def fake_get_env(db: AsyncSession, eid: int) -> SimpleNamespace | None:
        return env if eid == 3 else None

    async def fake_get_scenario(db: AsyncSession, sid: int) -> SimpleNamespace | None:
        return {1: s_ok, 2: s_other_env, 3: s_no_results}.get(sid)

    async def fake_get_scenarios_by_ids(
        db: AsyncSession, scenario_ids: list[int]
    ) -> list[SimpleNamespace]:
        mapping = {1: s_ok, 2: s_other_env, 3: s_no_results}
        return [mapping[sid] for sid in dict.fromkeys(scenario_ids) if sid in mapping]

    async def fake_create_scenario(db: AsyncSession, **kwargs: Any) -> SimpleNamespace:
        return _make_fake_scenario(
            scenario_id=10,
            environment_id=kwargs["environment_id"],
            name=kwargs["name"],
            strategy=kwargs["strategy"],
            parameters=kwargs["parameters"],
        )

    async def fake_invalidate(key: str) -> None:
        invalidated.append(key)

    monkeypatch.setattr(scenario_endpoint_service, "get_environment", fake_get_env)
    monkeypatch.setattr(scenario_repo, "get_scenario", fake_get_scenario)
    monkeypatch.setattr(
        scenario_repo, "get_scenarios_by_ids", fake_get_scenarios_by_ids
    )
    monkeypatch.setattr(scenario_repo, "create_scenario", fake_create_scenario)
    monkeypatch.setattr(scenario_endpoint_service, "invalidate", fake_invalidate)

    with pytest.raises(scenario_endpoint_service.ScenarioNotFoundError):
        await scenario_endpoint_service.get_owned_environment(
            _fake_db(), environment_id=999, user_id=1
        )
    with pytest.raises(scenario_endpoint_service.ScenarioForbiddenError):
        await scenario_endpoint_service.get_owned_environment(
            _fake_db(), environment_id=3, user_id=2
        )

    created = await scenario_endpoint_service.create_scenario(
        _fake_db(),
        environment_id=3,
        user_id=1,
        scenario_in=ScenarioCreate(
            name="Balanced",
            strategy="BALANCED",
            parameters=ScenarioParameters(horizon_hours=48),
        ),
    )
    assert created.strategy == "BALANCED"
    assert invalidated == ["environment_summary"]

    compared = await scenario_endpoint_service.compare_scenarios(
        _fake_db(), environment_id=3, user_id=1, ids="1"
    )
    assert len(compared.scenarios) == 1
    assert compared.scenarios[0].kpis.annual_revenue_eur == 1200.0

    with pytest.raises(scenario_endpoint_service.ScenarioForbiddenError):
        await scenario_endpoint_service.compare_scenarios(
            _fake_db(), environment_id=3, user_id=1, ids="2"
        )
    with pytest.raises(scenario_endpoint_service.ScenarioValidationError):
        await scenario_endpoint_service.compare_scenarios(
            _fake_db(), environment_id=3, user_id=1, ids="3"
        )
    with pytest.raises(scenario_endpoint_service.ScenarioNotFoundError):
        await scenario_endpoint_service.compare_scenarios(
            _fake_db(), environment_id=3, user_id=1, ids="999"
        )


# ── Regulation service unit tests ───────────────────────────────────────────────


async def test_regulation_service_success_errors_and_missing_dependency(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.schemas.regulation import RegulationSearchRequest
    from app.services import regulation_service

    calls: list[dict[str, Any]] = []

    def fake_search(query: str, **kwargs: Any) -> SimpleNamespace:
        calls.append({"query": query, **kwargs})
        if query == "bad":
            raise ValueError("bad retriever")
        return SimpleNamespace(
            to_dict=lambda: {
                "query": query,
                "retriever": "hybrid+ce",
                "articles": [{"id": "art16"}],
                "estimated_tokens": 25,
                "answerable_score": 1.2 if query != "low" else -2.0,
                "answerable_threshold": None if query == "bm25" else -0.5,
            }
        )

    module = ModuleType("ragkit")
    setattr(module, "search", fake_search)
    monkeypatch.setitem(sys.modules, "ragkit", module)

    ok = await regulation_service.search_regulation(
        RegulationSearchRequest(query="congestion", max_tokens=2000)
    )
    assert ok.answerable is True
    assert calls[-1] == {
        "query": "congestion",
        "answerable": True,
        "budget_tokens": 2000,
    }

    low = await regulation_service.search_regulation(
        RegulationSearchRequest(query="low", max_tokens=None)
    )
    assert low.answerable is False

    bm25 = await regulation_service.search_regulation(
        RegulationSearchRequest(query="bm25", max_tokens=None)
    )
    assert bm25.answerable is None

    with pytest.raises(regulation_service.RegulationQueryError) as exc_bad:
        await regulation_service.search_regulation(
            RegulationSearchRequest(query="bad", max_tokens=None)
        )
    assert exc_bad.value.status_code == 422

    monkeypatch.setitem(sys.modules, "ragkit", None)
    with pytest.raises(regulation_service.RegulationUnavailableError) as exc_missing:
        await regulation_service.search_regulation(
            RegulationSearchRequest(query="congestion", max_tokens=None)
        )
    assert exc_missing.value.status_code == 503


# ── Building endpoint service unit tests ────────────────────────────────────────


async def test_building_service_idor_hub_toggle_and_parameters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.repositories import building as building_repo
    from app.schemas.building import BuildingUpdate
    from app.schemas.config import ScopedParameters
    from app.services import building_endpoint_service
    from app.services.config_service import ConfigService

    env = SimpleNamespace(id=3, user_id=1)
    bld = _make_fake_building(building_id=7, environment_id=3, is_energy_hub=False)
    hub_calls: list[int] = []
    invalidated: list[str] = []
    stored_params: dict[str, Any] = {}

    async def fake_get_env(db: AsyncSession, eid: int) -> SimpleNamespace | None:
        return env if eid == 3 else None

    async def fake_get_building(db: AsyncSession, bid: int) -> SimpleNamespace | None:
        return bld if bid == 7 else None

    async def fake_update_building(
        db: AsyncSession, building: SimpleNamespace, **kwargs: Any
    ) -> SimpleNamespace:
        for k, v in kwargs.items():
            setattr(building, k, v)
        return building

    async def fake_set_energy_hub(db: AsyncSession, bid: int) -> SimpleNamespace:
        hub_calls.append(bid)
        bld.is_energy_hub = True
        return bld

    async def fake_invalidate(key: str) -> None:
        invalidated.append(key)

    async def fake_set_many(
        db: AsyncSession,
        *,
        scope: str,
        scope_id: int,
        parameters: dict[str, Any],
        updated_by: int,
    ) -> None:
        stored_params.update(parameters)

    async def fake_get_scope_map(
        db: AsyncSession, *, scope: str, scope_id: int
    ) -> dict[str, Any]:
        return dict(stored_params)

    monkeypatch.setattr(building_endpoint_service, "get_environment", fake_get_env)
    monkeypatch.setattr(building_repo, "get_building", fake_get_building)
    monkeypatch.setattr(building_repo, "update_building", fake_update_building)
    monkeypatch.setattr(building_repo, "set_energy_hub", fake_set_energy_hub)
    monkeypatch.setattr(building_endpoint_service, "invalidate", fake_invalidate)
    monkeypatch.setattr(ConfigService, "set_many", fake_set_many)
    monkeypatch.setattr(ConfigService, "get_scope_map", fake_get_scope_map)

    with pytest.raises(building_endpoint_service.BuildingNotFoundError):
        await building_endpoint_service.get_building(
            _fake_db(), building_id=7, user_id=2
        )

    updated = await building_endpoint_service.update_building(
        _fake_db(),
        building_id=7,
        user_id=1,
        payload=BuildingUpdate(name="Hub Building", is_energy_hub=True),
    )
    assert updated.name == "Hub Building"
    assert updated.is_energy_hub is True
    assert hub_calls == [7]

    params = await building_endpoint_service.update_building_parameters(
        _fake_db(),
        building_id=7,
        user_id=1,
        payload=ScopedParameters(parameters={"building.setpoint_c": 21.5}),
    )
    assert params.parameters == {"building.setpoint_c": 21.5}
    assert invalidated == ["environment_summary", "environment_summary"]


# ── Building profile service unit tests ─────────────────────────────────────────


async def test_building_profile_service_validation_and_short_circuit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.models.enums import ProfileKind
    from app.services import building_endpoint_service, building_profile_service

    read_called = False

    async def fail_if_read() -> bytes:
        nonlocal read_called
        read_called = True
        return b""

    async def fake_missing_building(
        db: AsyncSession, *, building_id: int, user_id: int
    ) -> SimpleNamespace:
        raise building_endpoint_service.BuildingNotFoundError("Building not found")

    monkeypatch.setattr(
        building_endpoint_service,
        "get_owned_building",
        fake_missing_building,
    )

    with pytest.raises(building_profile_service.BuildingProfileNotFoundError):
        await building_profile_service.upload_profile(
            _fake_db(),
            building_id=7,
            user_id=2,
            kind=ProfileKind.DEMAND,
            content_type="text/csv",
            read_content=fail_if_read,
        )
    assert read_called is False

    async def fake_owned_building(
        db: AsyncSession, *, building_id: int, user_id: int
    ) -> SimpleNamespace:
        return _make_fake_building()

    monkeypatch.setattr(
        building_endpoint_service,
        "get_owned_building",
        fake_owned_building,
    )

    with pytest.raises(building_profile_service.UnsupportedProfileFileTypeError):
        await building_profile_service.upload_profile(
            _fake_db(),
            building_id=7,
            user_id=1,
            kind=ProfileKind.DEMAND,
            content_type="application/pdf",
            read_content=fail_if_read,
        )
    assert read_called is False

    csv_bytes = _make_hourly_csv("demand_kw", hours=8760, year=2022, delimiter=";")

    async def read_valid_csv() -> bytes:
        return csv_bytes

    async def fake_upsert(
        db: AsyncSession,
        *,
        building_id: int,
        kind: ProfileKind,
        year: int,
        values: list[float],
    ) -> SimpleNamespace:
        return SimpleNamespace(
            kind=kind, year=year, row_count=len(values), values=values
        )

    monkeypatch.setattr(
        building_profile_service, "upsert_building_timeseries", fake_upsert
    )

    uploaded = await building_profile_service.upload_profile(
        _fake_db(),
        building_id=7,
        user_id=1,
        kind=ProfileKind.DEMAND,
        content_type="text/csv",
        read_content=read_valid_csv,
    )
    assert uploaded.kind == ProfileKind.DEMAND
    assert uploaded.year == 2022
    assert uploaded.row_count == 8760
    assert len(uploaded.preview) == 24


def test_building_profile_infer_year_errors() -> None:
    from app.services import building_profile_service

    with pytest.raises(building_profile_service.InvalidProfileDataError):
        building_profile_service.infer_profile_year(b"\xff\xfe\x00")
    with pytest.raises(building_profile_service.InvalidProfileDataError):
        building_profile_service.infer_profile_year(b"header,val\nfoo,1.0\n")


# ── FastAPI HTTP wiring tests ───────────────────────────────────────────────────


def _build_test_app() -> FastAPI:
    from app.api.v1.endpoints import building_profiles as building_profiles_endpoint
    from app.api.v1.endpoints import buildings as buildings_endpoint
    from app.api.v1.endpoints import regulation as regulation_endpoint
    from app.api.v1.endpoints import scenarios as scenarios_endpoint
    from app.api.v1.endpoints import workspaces as workspaces_endpoint
    from app.core.database import get_db
    from app.core.deps import get_current_user

    app = FastAPI()
    app.include_router(workspaces_endpoint.router, prefix="/api/v1")
    app.include_router(scenarios_endpoint.router, prefix="/api/v1")
    app.include_router(regulation_endpoint.router, prefix="/api/v1")
    app.include_router(buildings_endpoint.router, prefix="/api/v1")
    app.include_router(building_profiles_endpoint.router, prefix="/api/v1")

    async def override_db() -> Any:
        yield object()

    async def override_user() -> SimpleNamespace:
        return _make_fake_user()

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = override_user
    return app


async def test_http_wiring_all_five_endpoints(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.schemas.building import BuildingResponse
    from app.schemas.comparison import BuildingProfileResponse
    from app.schemas.scenario import ScenarioResponse
    from app.schemas.workspace import WorkspaceRead
    from app.services import (
        building_endpoint_service,
        building_profile_service,
        regulation_service,
        scenario_endpoint_service,
        workspace_endpoint_service,
    )

    app = _build_test_app()
    ws = _make_fake_workspace()
    bld = _make_fake_building()

    async def fake_list_workspaces(
        db: AsyncSession, *, user_id: int
    ) -> list[WorkspaceRead]:
        return [WorkspaceRead.model_validate({**ws.__dict__, "member_count": 1})]

    async def fake_revoke_missing(
        db: AsyncSession, *, workspace_id: int, invite_id: int, user_id: int
    ) -> None:
        raise workspace_endpoint_service.WorkspaceResourceNotFoundError(
            "Invite not found"
        )

    async def fake_list_scenarios(
        db: AsyncSession,
        *,
        environment_id: int,
        user_id: int,
        skip: int,
        limit: int,
    ) -> tuple[list[ScenarioResponse], int]:
        return [
            ScenarioResponse(
                id=21,
                name="Baseline",
                strategy="SELF_CONSUMPTION",
                parameters=None,
                results=None,
                environment_id=environment_id,
            )
        ], 7

    async def fake_list_buildings(
        db: AsyncSession,
        *,
        environment_id: int,
        user_id: int,
        skip: int,
        limit: int,
    ) -> tuple[list[BuildingResponse], int]:
        return [BuildingResponse.model_validate(bld)], 3

    async def fake_search_reg(data: RegulationSearchRequest) -> Any:
        raise regulation_service.RegulationUnavailableError(
            "EU-law search is not available: ragkit is not installed"
        )

    async def fake_delete_profile(
        db: AsyncSession,
        *,
        building_id: int,
        user_id: int,
        kind: ProfileKind,
        year: int,
    ) -> None:
        if year == 1999:
            raise building_profile_service.BuildingProfileNotFoundError(
                "Profile not found"
            )

    async def fake_upload_profile(
        db: AsyncSession,
        *,
        building_id: int,
        user_id: int,
        kind: ProfileKind,
        content_type: str | None,
        read_content: Any,
    ) -> BuildingProfileResponse:
        return BuildingProfileResponse(
            kind=kind, year=2024, row_count=8760, preview=[1.0] * 24
        )

    monkeypatch.setattr(
        workspace_endpoint_service, "list_workspaces", fake_list_workspaces
    )
    monkeypatch.setattr(
        workspace_endpoint_service, "revoke_invite", fake_revoke_missing
    )
    monkeypatch.setattr(
        scenario_endpoint_service, "list_scenarios", fake_list_scenarios
    )
    monkeypatch.setattr(
        building_endpoint_service, "list_buildings", fake_list_buildings
    )
    monkeypatch.setattr(regulation_service, "search_regulation", fake_search_reg)
    monkeypatch.setattr(building_profile_service, "delete_profile", fake_delete_profile)
    monkeypatch.setattr(building_profile_service, "upload_profile", fake_upload_profile)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        ws_resp = await client.get("/api/v1/workspaces")
        assert ws_resp.status_code == 200
        assert ws_resp.json()[0]["slug"] == "lab-workspace"

        revoke_resp = await client.delete("/api/v1/workspaces/10/invites/999")
        assert revoke_resp.status_code == 404
        assert revoke_resp.json()["detail"] == "Invite not found"

        scn_resp = await client.get("/api/v1/environments/3/scenarios")
        assert scn_resp.status_code == 200
        assert scn_resp.headers["X-Total-Count"] == "7"
        assert scn_resp.json()[0]["strategy"] == "SELF_CONSUMPTION"

        bld_resp = await client.get("/api/v1/environments/3/buildings")
        assert bld_resp.status_code == 200
        assert bld_resp.headers["X-Total-Count"] == "3"
        assert bld_resp.json()[0]["name"] == "Office A"

        reg_resp = await client.post(
            "/api/v1/regulation/search", json={"query": "grid tariff"}
        )
        assert reg_resp.status_code == 503
        assert "ragkit is not installed" in reg_resp.json()["detail"]

        upload_resp = await client.post(
            "/api/v1/buildings/7/profiles/pv",
            files={"file": ("pv.csv", BytesIO(b"timestamp,pv_kw\n"), "text/csv")},
        )
        assert upload_resp.status_code == 201
        assert upload_resp.json()["kind"] == "pv"

        del_ok = await client.delete("/api/v1/buildings/7/profiles/demand/2024")
        assert del_ok.status_code == 204

        del_404 = await client.delete("/api/v1/buildings/7/profiles/demand/1999")
        assert del_404.status_code == 404


async def test_building_profiles_compat_helper_translates_not_found(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.api.v1.endpoints import building_profiles as building_profiles_endpoint
    from app.services import building_profile_service

    async def fake_missing(
        db: AsyncSession, *, building_id: int, user_id: int
    ) -> SimpleNamespace:
        raise building_profile_service.BuildingProfileNotFoundError(
            "Building not found"
        )

    monkeypatch.setattr(building_profile_service, "get_owned_building", fake_missing)

    with pytest.raises(HTTPException) as exc_info:
        await building_profiles_endpoint._get_building_or_404(_fake_db(), 7, 2)
    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "Building not found"
