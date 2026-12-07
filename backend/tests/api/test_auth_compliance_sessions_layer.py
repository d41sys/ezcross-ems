"""AST layer-conformance and unit tests for auth, compliance, and agent_sessions."""

from __future__ import annotations

import ast
import os
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy.exc import OperationalError

# Allow standalone `pytest --noconftest` runs without a local backend/.env file.
os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+asyncpg://digires:digires_dev@localhost:5432/digires_test",
)
os.environ.setdefault(
    "SECRET_KEY",
    "test-secret-key-for-unit-tests-only-32chars",
)

from app.api.v1.endpoints import agent_sessions as agent_sessions_endpoint  # noqa: E402
from app.api.v1.endpoints import auth as auth_endpoint  # noqa: E402
from app.api.v1.endpoints import compliance as compliance_endpoint  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.core.deps import get_current_user  # noqa: E402
from app.core.security import (  # noqa: E402
    hash_password,
    verify_password,
    verify_token,
)
from app.models.enums import Country, Role  # noqa: E402
from app.schemas.agent import (  # noqa: E402
    AppendEntriesRequest,
    AppendEntriesResponse,
    SessionEntryOut,
    SessionOutcomeOut,
    SessionSummary,
)
from app.schemas.auth import (  # noqa: E402
    ChangePasswordRequest,
    LoginRequest,
    RegisterRequest,
    UpdateProfileRequest,
)
from app.services.agent.session_audit_service import SessionNotFoundError  # noqa: E402
from app.services.agent_session_service import (  # noqa: E402
    AgentSessionService,
    get_agent_session_service,
)
from app.services.auth_service import AuthService, get_auth_service  # noqa: E402
from app.services.compliance_endpoint_service import (  # noqa: E402
    ComplianceEndpointService,
    get_compliance_endpoint_service,
)

BACKEND_ROOT = Path(__file__).resolve().parents[2]
ENDPOINT_DIR = BACKEND_ROOT / "app" / "api" / "v1" / "endpoints"
SERVICES_DIR = BACKEND_ROOT / "app" / "services"

TARGET_ENDPOINT_FILES = (
    ENDPOINT_DIR / "auth.py",
    ENDPOINT_DIR / "compliance.py",
    ENDPOINT_DIR / "agent_sessions.py",
)

FORBIDDEN_DB_ATTR_CALLS = frozenset(
    {
        "execute",
        "commit",
        "add",
        "refresh",
        "delete",
        "flush",
        "scalar",
        "scalars",
        "rollback",
    }
)


# ---------------------------------------------------------------------------
# 1. AST layer-conformance tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("endpoint_path", TARGET_ENDPOINT_FILES, ids=lambda p: p.name)
def test_endpoint_has_no_sqlalchemy_or_direct_db_calls(endpoint_path: Path) -> None:
    """Endpoints must contain zero SQLAlchemy imports or direct DB session calls."""
    source = endpoint_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(endpoint_path))

    sqlalchemy_imports: list[str] = []
    repository_imports: list[str] = []
    forbidden_calls: list[str] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "sqlalchemy" or alias.name.startswith("sqlalchemy."):
                    sqlalchemy_imports.append(
                        f"line {node.lineno}: import {alias.name}"
                    )
                if alias.name.startswith("app.repositories"):
                    repository_imports.append(
                        f"line {node.lineno}: import {alias.name}"
                    )
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if mod == "sqlalchemy" or mod.startswith("sqlalchemy."):
                sqlalchemy_imports.append(f"line {node.lineno}: from {mod} import ...")
            if mod.startswith("app.repositories"):
                repository_imports.append(f"line {node.lineno}: from {mod} import ...")
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id == "select":
                forbidden_calls.append(f"line {node.lineno}: select(...)")
            elif isinstance(func, ast.Attribute):
                if func.attr in FORBIDDEN_DB_ATTR_CALLS and (
                    isinstance(func.value, ast.Name) and func.value.id == "db"
                ):
                    forbidden_calls.append(
                        f"line {node.lineno}: {func.value.id}.{func.attr}(...)"
                    )

    assert not sqlalchemy_imports, (
        f"Forbidden SQLAlchemy imports in {endpoint_path.name}: {sqlalchemy_imports}"
    )
    assert not repository_imports, (
        f"Forbidden repository imports in {endpoint_path.name}: {repository_imports}"
    )
    assert not forbidden_calls, (
        f"Forbidden direct DB calls in {endpoint_path.name}: {forbidden_calls}"
    )


@pytest.mark.parametrize(
    "module_path",
    (ENDPOINT_DIR / "auth.py", SERVICES_DIR / "auth_service.py"),
    ids=lambda p: p.name,
)
def test_auth_modules_have_no_broad_except_exception(module_path: Path) -> None:
    """Auth endpoint and service must not use bare `except:` or `except Exception`."""
    tree = ast.parse(module_path.read_text(encoding="utf-8"), filename=str(module_path))
    broad_handlers: list[int] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler):
            if node.type is None:
                broad_handlers.append(node.lineno)
            elif isinstance(node.type, ast.Name) and node.type.id in {
                "Exception",
                "BaseException",
            }:
                broad_handlers.append(node.lineno)
    assert not broad_handlers, (
        f"Broad exception handler(s) found in {module_path.name} at lines {broad_handlers}"
    )


def test_endpoint_routers_preserve_exact_http_contracts() -> None:
    """All routes, HTTP methods, and status codes remain unchanged."""
    auth_routes = {
        (route.path, tuple(sorted(route.methods)), route.status_code)
        for route in auth_endpoint.router.routes
    }
    assert auth_routes == {
        ("/auth/register", ("POST",), 201),
        ("/auth/login", ("POST",), None),
        ("/auth/me", ("GET",), None),
        ("/auth/me", ("PATCH",), None),
        ("/auth/change-password", ("POST",), 204),
    }

    compliance_routes = {
        (route.path, tuple(sorted(route.methods)))
        for route in compliance_endpoint.router.routes
    }
    assert compliance_routes == {
        ("/simulations/{simulation_id}/compliance-report", ("GET",)),
        ("/simulations/{simulation_id}/compliance-checklist", ("GET",)),
    }

    session_routes = {
        (route.path, tuple(sorted(route.methods)))
        for route in agent_sessions_endpoint.router.routes
    }
    assert session_routes == {
        ("/agent/sessions", ("GET",)),
        ("/agent/sessions/{session_id}/entries", ("POST",)),
        ("/agent/sessions/{session_id}", ("GET",)),
        ("/agent/sessions/{session_id}/entries", ("GET",)),
    }


# ---------------------------------------------------------------------------
# Helpers for service unit tests
# ---------------------------------------------------------------------------


def _make_user(
    *,
    user_id: int = 7,
    email: str = "alice@example.com",
    name: str = "Alice",
    password: str = "password123",
    role: Role = Role.PROSUMER,
    country: Country = Country.NL,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=user_id,
        email=email,
        name=name,
        password_hash=hash_password(password),
        role=role,
        country=country,
    )


def _scalar_result(value: object) -> MagicMock:
    result = MagicMock()
    result.scalar_one_or_none.return_value = value
    return result


def _sample_append_request() -> AppendEntriesRequest:
    return AppendEntriesRequest(
        entries=[
            {
                "seq": 1,
                "entry": {
                    "type": "message",
                    "id": "sess-1:1",
                    "parentId": None,
                    "timestamp": "2026-10-28T09:00:01Z",
                    "message": {"role": "user", "content": "hello"},
                },
            }
        ]
    )


def _sample_report_dict(simulation_id: int = 42) -> dict[str, object]:
    now = datetime(2026, 10, 28, 9, 0, 0, tzinfo=UTC)
    return {
        "report_id": f"compliance-{simulation_id}-20261028",
        "generated_at": now.isoformat(),
        "simulation_id": simulation_id,
        "metadata": {
            "simulation_id": simulation_id,
            "algorithm": "MILP",
            "status": "COMPLETED",
            "created_at": now.isoformat(),
            "completed_at": now.isoformat(),
            "strategy_id": 10,
        },
        "algorithm_summary": {
            "algorithm_used": "MILP",
            "algorithm_type": "Mathematical Optimization",
            "objective": "Minimize electricity cost",
            "constraints_satisfied": True,
            "violations": 0,
            "total_cost_eur": 120.5,
            "solve_time_s": 0.8,
            "optimality_gap_pct": 0.0,
        },
        "shap_summary": {"available": False, "message": "No SHAP"},
        "extracted_rules": {"available": False, "message": "No rules"},
        "override_history": {
            "available": True,
            "total_overrides": 0,
            "overrides": [],
            "human_oversight_active": False,
        },
        "compliance_checklist": {
            "regulation": "EU AI Act (Regulation 2024/1689)",
            "risk_category": "High-risk AI system",
            "checks": [
                {
                    "requirement": "Technical documentation (Article 11)",
                    "status": "completed",
                    "details": "Provided",
                }
            ],
            "certification_status": "Self-assessed",
            "last_review_date": now.isoformat(),
        },
    }


# ---------------------------------------------------------------------------
# 2. AuthService unit tests & endpoint delegation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_auth_service_register_success() -> None:
    db = AsyncMock()
    created_user = _make_user(user_id=11, email="new@example.com", name="New User")
    payload = RegisterRequest(
        email="new@example.com", password="password123", name="New User"
    )

    with (
        patch(
            "app.services.auth_service.get_user_by_email",
            new_callable=AsyncMock,
            return_value=None,
        ) as mock_get,
        patch(
            "app.services.auth_service.create_user",
            new_callable=AsyncMock,
            return_value=created_user,
        ) as mock_create,
        patch(
            "app.services.auth_service.workspace_service.create_personal_workspace",
            new_callable=AsyncMock,
        ) as mock_ws,
    ):
        resp = await AuthService(db).register(payload)

    mock_get.assert_awaited_once_with(db, "new@example.com")
    mock_create.assert_awaited_once()
    args = mock_create.await_args.args
    assert args[0] is db
    assert args[1] == "new@example.com"
    assert verify_password("password123", args[2])
    assert args[3] == "New User"
    mock_ws.assert_awaited_once_with(db, 11, "New User")
    assert resp.id == 11
    assert resp.email == "new@example.com"
    assert resp.role == Role.PROSUMER.value
    assert resp.country == Country.NL.value
    assert verify_token(resp.access_token) == "11"


@pytest.mark.asyncio
async def test_auth_service_register_duplicate_email_raises_409() -> None:
    db = AsyncMock()
    existing = _make_user(email="dup@example.com")
    payload = RegisterRequest(
        email="dup@example.com", password="password123", name="Dup"
    )

    with patch(
        "app.services.auth_service.get_user_by_email",
        new_callable=AsyncMock,
        return_value=existing,
    ):
        with pytest.raises(HTTPException) as exc_info:
            await AuthService(db).register(payload)

    assert exc_info.value.status_code == 409
    assert exc_info.value.detail == "Email already registered"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "ws_error",
    [
        RuntimeError("DB connection failed"),
        OperationalError("INSERT ...", {}, Exception("connection lost")),
        OSError("socket timeout"),
        ValueError("invalid slug"),
        HTTPException(status_code=409, detail="Slug conflict"),
    ],
)
async def test_auth_service_register_handles_targeted_workspace_errors(
    ws_error: Exception,
) -> None:
    db = AsyncMock()
    created_user = _make_user(user_id=22, email="ws-err@example.com", name="WS User")
    payload = RegisterRequest(
        email="ws-err@example.com", password="password123", name="WS User"
    )

    with (
        patch(
            "app.services.auth_service.get_user_by_email",
            new_callable=AsyncMock,
            return_value=None,
        ),
        patch(
            "app.services.auth_service.create_user",
            new_callable=AsyncMock,
            return_value=created_user,
        ),
        patch(
            "app.api.v1.endpoints.auth.workspace_service.create_personal_workspace",
            new_callable=AsyncMock,
            side_effect=ws_error,
        ),
    ):
        resp = await AuthService(db).register(payload)

    assert resp.id == 22
    assert resp.email == "ws-err@example.com"
    assert verify_token(resp.access_token) == "22"


@pytest.mark.asyncio
async def test_auth_service_register_does_not_swallow_unexpected_errors() -> None:
    db = AsyncMock()
    created_user = _make_user(user_id=23, email="bug@example.com", name="Bug User")
    payload = RegisterRequest(
        email="bug@example.com", password="password123", name="Bug User"
    )

    with (
        patch(
            "app.services.auth_service.get_user_by_email",
            new_callable=AsyncMock,
            return_value=None,
        ),
        patch(
            "app.services.auth_service.create_user",
            new_callable=AsyncMock,
            return_value=created_user,
        ),
        patch(
            "app.services.auth_service.workspace_service.create_personal_workspace",
            new_callable=AsyncMock,
            side_effect=TypeError("unexpected programmer error"),
        ),
    ):
        with pytest.raises(TypeError, match="unexpected programmer error"):
            await AuthService(db).register(payload)


@pytest.mark.asyncio
async def test_auth_service_login_success_and_failures() -> None:
    db = AsyncMock()
    user = _make_user(user_id=5, email="login@example.com", password="correct-password")

    with patch(
        "app.services.auth_service.get_user_by_email",
        new_callable=AsyncMock,
        return_value=user,
    ):
        token_resp = await AuthService(db).login(
            LoginRequest(email="login@example.com", password="correct-password")
        )
        assert token_resp.token_type == "bearer"
        assert verify_token(token_resp.access_token) == "5"

        with pytest.raises(HTTPException) as bad_pw:
            await AuthService(db).login(
                LoginRequest(email="login@example.com", password="wrong-password")
            )
        assert bad_pw.value.status_code == 401
        assert bad_pw.value.detail == "Invalid credentials"

    with patch(
        "app.services.auth_service.get_user_by_email",
        new_callable=AsyncMock,
        return_value=None,
    ):
        with pytest.raises(HTTPException) as missing:
            await AuthService(db).login(
                LoginRequest(email="nobody@example.com", password="correct-password")
            )
        assert missing.value.status_code == 401
        assert missing.value.detail == "Invalid credentials"


@pytest.mark.asyncio
async def test_auth_service_profile_and_update() -> None:
    db = AsyncMock()
    user = _make_user(user_id=9, name="Old Name", country=Country.NL)

    profile = AuthService.get_profile(user)  # type: ignore[arg-type]
    assert profile.id == 9
    assert profile.name == "Old Name"
    assert profile.country == "NL"

    updated = await AuthService(db).update_profile(
        user,  # type: ignore[arg-type]
        UpdateProfileRequest(name="New Name", country="BE"),
    )
    assert user.name == "New Name"
    assert user.country == Country.BE
    assert updated.name == "New Name"
    assert updated.country == "BE"
    db.commit.assert_awaited_once()
    db.refresh.assert_awaited_once_with(user)


@pytest.mark.asyncio
async def test_auth_service_update_profile_invalid_country_raises_422() -> None:
    db = AsyncMock()
    user = _make_user(country=Country.NL)
    bad_payload = UpdateProfileRequest.model_construct(name=None, country="XX")

    with pytest.raises(HTTPException) as exc_info:
        await AuthService(db).update_profile(
            user,  # type: ignore[arg-type]
            bad_payload,
        )

    assert exc_info.value.status_code == 422
    assert "Invalid country: XX" in str(exc_info.value.detail)
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_auth_service_change_password() -> None:
    db = AsyncMock()
    user = _make_user(password="oldpassword")

    with pytest.raises(HTTPException) as wrong_exc:
        await AuthService(db).change_password(
            user,  # type: ignore[arg-type]
            ChangePasswordRequest(
                current_password="not-oldpassword", new_password="newpassword123"
            ),
        )
    assert wrong_exc.value.status_code == 400
    assert wrong_exc.value.detail == "Current password is incorrect"
    db.commit.assert_not_awaited()

    await AuthService(db).change_password(
        user,  # type: ignore[arg-type]
        ChangePasswordRequest(
            current_password="oldpassword", new_password="newpassword123"
        ),
    )
    assert verify_password("newpassword123", user.password_hash)
    db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_auth_endpoints_delegate_over_http() -> None:
    app = FastAPI()
    app.include_router(auth_endpoint.router, prefix="/api/v1")

    user = _make_user(user_id=15, email="http@example.com", name="HTTP User")
    mock_service = MagicMock(spec=AuthService)
    mock_service.register = AsyncMock(
        return_value={
            "id": 15,
            "email": "http@example.com",
            "name": "HTTP User",
            "role": Role.PROSUMER.value,
            "country": "NL",
            "access_token": "tok-reg",
        }
    )
    mock_service.login = AsyncMock(
        return_value={"access_token": "tok-login", "token_type": "bearer"}
    )
    mock_service.update_profile = AsyncMock(
        return_value={
            "id": 15,
            "email": "http@example.com",
            "name": "Updated",
            "role": Role.PROSUMER.value,
            "country": "SE",
        }
    )
    mock_service.change_password = AsyncMock(return_value=None)

    app.dependency_overrides[get_auth_service] = lambda: mock_service
    app.dependency_overrides[get_current_user] = lambda: user

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        reg_resp = await client.post(
            "/api/v1/auth/register",
            json={
                "email": "http@example.com",
                "password": "password123",
                "name": "HTTP User",
            },
        )
        assert reg_resp.status_code == 201
        assert reg_resp.json()["access_token"] == "tok-reg"

        login_resp = await client.post(
            "/api/v1/auth/login",
            json={"email": "http@example.com", "password": "password123"},
        )
        assert login_resp.status_code == 200
        assert login_resp.json()["access_token"] == "tok-login"

        me_resp = await client.get("/api/v1/auth/me")
        assert me_resp.status_code == 200
        assert me_resp.json()["email"] == "http@example.com"

        patch_resp = await client.patch(
            "/api/v1/auth/me", json={"name": "Updated", "country": "SE"}
        )
        assert patch_resp.status_code == 200
        assert patch_resp.json()["country"] == "SE"

        pw_resp = await client.post(
            "/api/v1/auth/change-password",
            json={"current_password": "password123", "new_password": "newpassword123"},
        )
        assert pw_resp.status_code == 204


# ---------------------------------------------------------------------------
# 3. ComplianceEndpointService unit tests & endpoint delegation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_compliance_ownership_check_paths() -> None:
    sim = SimpleNamespace(id=42, strategy_id=10)
    strategy = SimpleNamespace(id=10, scenario_id=20)
    scenario = SimpleNamespace(id=20, environment_id=30)
    owned_env = SimpleNamespace(id=30, user_id=7)
    other_env = SimpleNamespace(id=30, user_id=999)

    # Owned simulation succeeds
    db_ok = AsyncMock()
    db_ok.execute.side_effect = [
        _scalar_result(sim),
        _scalar_result(strategy),
        _scalar_result(scenario),
        _scalar_result(owned_env),
    ]
    found = await ComplianceEndpointService(db_ok).get_owned_simulation_or_404(42, 7)
    assert found is sim

    # Missing simulation -> 404
    db_no_sim = AsyncMock()
    db_no_sim.execute.side_effect = [_scalar_result(None)]
    with pytest.raises(HTTPException) as e1:
        await ComplianceEndpointService(db_no_sim).get_owned_simulation_or_404(42, 7)
    assert e1.value.status_code == 404
    assert e1.value.detail == "Simulation 42 not found"

    # Missing strategy -> 404
    db_no_strat = AsyncMock()
    db_no_strat.execute.side_effect = [_scalar_result(sim), _scalar_result(None)]
    with pytest.raises(HTTPException) as e2:
        await ComplianceEndpointService(db_no_strat).get_owned_simulation_or_404(42, 7)
    assert e2.value.status_code == 404
    assert e2.value.detail == "Strategy not found"

    # Missing scenario -> 404
    db_no_scen = AsyncMock()
    db_no_scen.execute.side_effect = [
        _scalar_result(sim),
        _scalar_result(strategy),
        _scalar_result(None),
    ]
    with pytest.raises(HTTPException) as e3:
        await ComplianceEndpointService(db_no_scen).get_owned_simulation_or_404(42, 7)
    assert e3.value.status_code == 404
    assert e3.value.detail == "Scenario not found"

    # Missing environment -> 403
    db_no_env = AsyncMock()
    db_no_env.execute.side_effect = [
        _scalar_result(sim),
        _scalar_result(strategy),
        _scalar_result(scenario),
        _scalar_result(None),
    ]
    with pytest.raises(HTTPException) as e4:
        await ComplianceEndpointService(db_no_env).get_owned_simulation_or_404(42, 7)
    assert e4.value.status_code == 403
    assert e4.value.detail == "Forbidden"

    # Another tenant's environment -> 403
    db_other_user = AsyncMock()
    db_other_user.execute.side_effect = [
        _scalar_result(sim),
        _scalar_result(strategy),
        _scalar_result(scenario),
        _scalar_result(other_env),
    ]
    with pytest.raises(HTTPException) as e5:
        await ComplianceEndpointService(db_other_user).get_owned_simulation_or_404(
            42, 7
        )
    assert e5.value.status_code == 403
    assert e5.value.detail == "Forbidden"


@pytest.mark.asyncio
async def test_compliance_service_report_and_checklist() -> None:
    db = AsyncMock()
    sim = SimpleNamespace(id=42, strategy_id=10)
    strategy = SimpleNamespace(id=10, scenario_id=20)
    scenario = SimpleNamespace(id=20, environment_id=30)
    owned_env = SimpleNamespace(id=30, user_id=7)

    db.execute.side_effect = [
        _scalar_result(sim),
        _scalar_result(strategy),
        _scalar_result(scenario),
        _scalar_result(owned_env),
    ]

    mock_gen = MagicMock()
    mock_gen.generate_report = AsyncMock(return_value=_sample_report_dict(42))

    with patch(
        "app.services.compliance_endpoint_service.ComplianceReportGenerator",
        return_value=mock_gen,
    ):
        report = await ComplianceEndpointService(db).get_compliance_report(
            42,
            7,
            include_shap=False,
            include_rules=True,
            include_override_history=False,
        )

    assert report.simulation_id == 42
    assert report.algorithm_summary.algorithm_used == "MILP"
    mock_gen.generate_report.assert_awaited_once_with(
        simulation_id=42,
        include_shap=False,
        include_rules=True,
        include_override_history=False,
    )

    # ValueError from generator maps to 400
    db_incomplete = AsyncMock()
    db_incomplete.execute.side_effect = [
        _scalar_result(sim),
        _scalar_result(strategy),
        _scalar_result(scenario),
        _scalar_result(owned_env),
    ]
    mock_gen_err = MagicMock()
    mock_gen_err.generate_report = AsyncMock(
        side_effect=ValueError("Simulation 42 is not complete")
    )
    with patch(
        "app.services.compliance_endpoint_service.ComplianceReportGenerator",
        return_value=mock_gen_err,
    ):
        with pytest.raises(HTTPException) as err_exc:
            await ComplianceEndpointService(db_incomplete).get_compliance_report(42, 7)
    assert err_exc.value.status_code == 400
    assert err_exc.value.detail == "Simulation 42 is not complete"

    # Checklist delegates after ownership check
    db_chk = AsyncMock()
    db_chk.execute.side_effect = [
        _scalar_result(sim),
        _scalar_result(strategy),
        _scalar_result(scenario),
        _scalar_result(owned_env),
    ]
    checklist = await ComplianceEndpointService(db_chk).get_compliance_checklist(42, 7)
    assert checklist.regulation == "EU AI Act (Regulation 2024/1689)"
    assert len(checklist.checks) >= 1


@pytest.mark.asyncio
async def test_compliance_endpoints_delegate_over_http() -> None:
    app = FastAPI()
    app.include_router(compliance_endpoint.router, prefix="/api/v1")

    user = _make_user(user_id=7)
    mock_service = MagicMock(spec=ComplianceEndpointService)
    mock_service.get_compliance_report = AsyncMock(return_value=_sample_report_dict(42))
    mock_service.get_compliance_checklist = AsyncMock(
        return_value={
            "regulation": "EU AI Act (Regulation 2024/1689)",
            "risk_category": "High-risk AI system",
            "checks": [],
            "certification_status": "Self-assessed",
            "last_review_date": None,
        }
    )

    app.dependency_overrides[get_compliance_endpoint_service] = lambda: mock_service
    app.dependency_overrides[get_current_user] = lambda: user

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        rep = await client.get(
            "/api/v1/simulations/42/compliance-report",
            params={"include_shap": "false", "include_rules": "true"},
        )
        assert rep.status_code == 200
        assert rep.json()["simulation_id"] == 42

        chk = await client.get("/api/v1/simulations/42/compliance-checklist")
        assert chk.status_code == 200
        assert chk.json()["regulation"] == "EU AI Act (Regulation 2024/1689)"

    mock_service.get_compliance_report.assert_awaited_once_with(
        simulation_id=42,
        user_id=7,
        include_shap=False,
        include_rules=True,
        include_override_history=True,
    )
    mock_service.get_compliance_checklist.assert_awaited_once_with(
        simulation_id=42,
        user_id=7,
    )


# ---------------------------------------------------------------------------
# 4. AgentSessionService unit tests & endpoint delegation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_agent_session_service_append_commits_and_checks_server_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "EZC_SERVER_SECRET", "shared-secret-value")
    db = AsyncMock()
    audit = MagicMock()
    expected = AppendEntriesResponse(accepted=1, duplicates=0, divergent=[], last_seq=1)
    audit.append = AsyncMock(return_value=expected)
    payload = _sample_append_request()
    svc = AgentSessionService(db, audit_service=audit)

    # Without secret -> from_server=False
    res1 = await svc.append_entries(7, "sess-1", payload, server_secret=None)
    assert res1 == expected
    audit.append.assert_awaited_with(7, "sess-1", payload, from_server=False)
    assert db.commit.await_count == 1

    # With matching secret -> from_server=True
    res2 = await svc.append_entries(
        7, "sess-1", payload, server_secret="shared-secret-value"
    )
    assert res2 == expected
    audit.append.assert_awaited_with(7, "sess-1", payload, from_server=True)
    assert db.commit.await_count == 2

    # Empty configured secret never grants server origin
    monkeypatch.setattr(settings, "EZC_SERVER_SECRET", "")
    await svc.append_entries(7, "sess-1", payload, server_secret="")
    audit.append.assert_awaited_with(7, "sess-1", payload, from_server=False)


@pytest.mark.asyncio
async def test_agent_session_service_crud_and_tenant_404_mapping() -> None:
    now = datetime(2026, 10, 28, 9, 0, 0, tzinfo=UTC)
    summary = SessionSummary(
        session_id="sess-1",
        started_at=now,
        entry_count=2,
        last_seq=2,
        last_entry_at=now,
        last_outcome=SessionOutcomeOut(seq=2, entry_ts=now, data={"reason": "stop"}),
    )
    entry = SessionEntryOut(
        seq=1,
        kind="message",
        custom_type=None,
        entry_ts=now,
        origin="client",
        entry={"type": "message", "id": "sess-1:1"},
    )

    db = AsyncMock()
    audit = MagicMock()
    audit.list_sessions = AsyncMock(return_value=[summary])
    audit.get_summary = AsyncMock(return_value=summary)
    audit.list_entries = AsyncMock(return_value=[entry])

    svc = AgentSessionService(db, audit_service=audit)

    assert await svc.list_sessions(7, 25) == [summary]
    audit.list_sessions.assert_awaited_once_with(7, 25)

    assert await svc.get_session(7, "sess-1") == summary
    audit.get_summary.assert_awaited_once_with(7, "sess-1")

    assert await svc.list_session_entries(7, "sess-1", 0, 100) == [entry]
    audit.list_entries.assert_awaited_once_with(7, "sess-1", 0, 100)

    # Tenant isolation / missing session maps SessionNotFoundError -> 404
    audit.get_summary = AsyncMock(side_effect=SessionNotFoundError("sess-1"))
    with pytest.raises(HTTPException) as get_404:
        await svc.get_session(999, "sess-1")
    assert get_404.value.status_code == 404
    assert get_404.value.detail == "Session not found"

    audit.list_entries = AsyncMock(side_effect=SessionNotFoundError("sess-1"))
    with pytest.raises(HTTPException) as list_404:
        await svc.list_session_entries(999, "sess-1", 0, 50)
    assert list_404.value.status_code == 404
    assert list_404.value.detail == "Session not found"


@pytest.mark.asyncio
async def test_agent_sessions_endpoints_delegate_over_http() -> None:
    app = FastAPI()
    app.include_router(agent_sessions_endpoint.router, prefix="/api/v1")

    now = datetime(2026, 10, 28, 9, 0, 0, tzinfo=UTC)
    user = _make_user(user_id=7)
    summary = SessionSummary(
        session_id="sess-1",
        started_at=now,
        entry_count=1,
        last_seq=1,
        last_entry_at=now,
        last_outcome=None,
    )
    entry = SessionEntryOut(
        seq=1,
        kind="message",
        custom_type=None,
        entry_ts=now,
        origin="server",
        entry={"type": "message", "id": "sess-1:1"},
    )
    append_resp = AppendEntriesResponse(
        accepted=1, duplicates=0, divergent=[], last_seq=1
    )

    mock_service = MagicMock(spec=AgentSessionService)
    mock_service.list_sessions = AsyncMock(return_value=[summary])
    mock_service.append_entries = AsyncMock(return_value=append_resp)
    mock_service.get_session = AsyncMock(return_value=summary)
    mock_service.list_session_entries = AsyncMock(return_value=[entry])

    app.dependency_overrides[get_agent_session_service] = lambda: mock_service
    app.dependency_overrides[get_current_user] = lambda: user

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        listed = await client.get("/api/v1/agent/sessions", params={"limit": 10})
        assert listed.status_code == 200
        assert [s["session_id"] for s in listed.json()] == ["sess-1"]

        appended = await client.post(
            "/api/v1/agent/sessions/sess-1/entries",
            json=_sample_append_request().model_dump(),
            headers={"X-EZC-Server-Secret": "my-secret"},
        )
        assert appended.status_code == 200
        assert appended.json()["accepted"] == 1

        got = await client.get("/api/v1/agent/sessions/sess-1")
        assert got.status_code == 200
        assert got.json()["session_id"] == "sess-1"

        entries = await client.get(
            "/api/v1/agent/sessions/sess-1/entries",
            params={"after_seq": 0, "limit": 20},
        )
        assert entries.status_code == 200
        assert entries.json()[0]["origin"] == "server"

        # Append-only guarantee: PUT/PATCH/DELETE remain 405
        for method in ("put", "patch", "delete"):
            resp = await client.request(
                method, "/api/v1/agent/sessions/sess-1/entries", json={}
            )
            assert resp.status_code == 405

    mock_service.list_sessions.assert_awaited_once_with(7, 10)
    mock_service.append_entries.assert_awaited_once()
    assert mock_service.append_entries.await_args.kwargs == {
        "server_secret": "my-secret"
    }
    mock_service.get_session.assert_awaited_once_with(7, "sess-1")
    mock_service.list_session_entries.assert_awaited_once_with(7, "sess-1", 0, 20)
