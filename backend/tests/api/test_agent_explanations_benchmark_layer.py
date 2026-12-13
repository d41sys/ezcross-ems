"""Layer-conformance, unit, and HTTP wiring tests for agent, explanations,
and benchmark_report endpoints/services (Issue #381 / TD-6A).

Run standalone without PostgreSQL via:
    pytest --noconftest tests/api/test_agent_explanations_benchmark_layer.py
"""

from __future__ import annotations

import ast
import importlib
import os
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.exc import SQLAlchemyError

BACKEND_ROOT = Path(__file__).resolve().parents[2]
AGENT_ENDPOINT_PATH = BACKEND_ROOT / "app" / "api" / "v1" / "endpoints" / "agent.py"
EXPLANATIONS_ENDPOINT_PATH = (
    BACKEND_ROOT / "app" / "api" / "v1" / "endpoints" / "explanations.py"
)
BENCHMARK_ENDPOINT_PATH = (
    BACKEND_ROOT / "app" / "api" / "v1" / "endpoints" / "benchmark_report.py"
)
AGENT_SERVICE_PATH = BACKEND_ROOT / "app" / "services" / "agent_endpoint_service.py"
EXPLANATIONS_SERVICE_PATH = (
    BACKEND_ROOT / "app" / "services" / "explanation_endpoint_service.py"
)
BENCHMARK_SERVICE_PATH = (
    BACKEND_ROOT / "app" / "services" / "benchmark_report_service.py"
)

_FORBIDDEN_DB_METHODS = frozenset(
    {"execute", "commit", "add", "refresh", "delete", "flush"}
)


def _ensure_settings_env() -> None:
    """Populate fallback env vars when running standalone with --noconftest."""
    os.environ.setdefault(
        "DATABASE_URL",
        "postgresql+asyncpg://digires:digires_dev@localhost:5432/digires_test",
    )
    os.environ.setdefault("SECRET_KEY", "unit-test-secret-key-at-least-32-chars")


def _load_modules() -> dict[str, Any]:
    _ensure_settings_env()
    return {
        "agent_ep": importlib.import_module("app.api.v1.endpoints.agent"),
        "exp_ep": importlib.import_module("app.api.v1.endpoints.explanations"),
        "bench_ep": importlib.import_module("app.api.v1.endpoints.benchmark_report"),
        "agent_svc": importlib.import_module("app.services.agent_endpoint_service"),
        "exp_svc": importlib.import_module("app.services.explanation_endpoint_service"),
        "bench_svc": importlib.import_module("app.services.benchmark_report_service"),
        "agent_schemas": importlib.import_module("app.schemas.agent"),
        "exp_schemas": importlib.import_module("app.schemas.explanation"),
        "deps": importlib.import_module("app.core.deps"),
    }


# ---------------------------------------------------------------------------
# AST Layer-Conformance & Hygiene Tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "endpoint_path",
    [AGENT_ENDPOINT_PATH, EXPLANATIONS_ENDPOINT_PATH, BENCHMARK_ENDPOINT_PATH],
    ids=["agent.py", "explanations.py", "benchmark_report.py"],
)
def test_endpoint_has_no_sqlalchemy_repo_orm_or_direct_db_calls(
    endpoint_path: Path,
) -> None:
    """Endpoint modules must not import SQLAlchemy, repositories, or domain ORM models."""
    source = endpoint_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(endpoint_path))

    sqlalchemy_imports: list[str] = []
    repo_imports: list[str] = []
    orm_model_imports: list[str] = []
    direct_db_calls: list[str] = []
    select_calls: list[str] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "sqlalchemy" or alias.name.startswith("sqlalchemy."):
                    sqlalchemy_imports.append(alias.name)
                if alias.name == "app.repositories" or alias.name.startswith(
                    "app.repositories."
                ):
                    repo_imports.append(alias.name)
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module == "sqlalchemy" or module.startswith("sqlalchemy."):
                sqlalchemy_imports.append(module)
            if module == "app.repositories" or module.startswith("app.repositories."):
                repo_imports.append(module)
            if module.startswith("app.models.") and module != "app.models.user":
                orm_model_imports.append(module)
            if module == "app.core.database":
                sqlalchemy_imports.append(module)
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id == "select":
                select_calls.append(f"line {node.lineno}: select(...)")
            elif isinstance(func, ast.Attribute):
                if func.attr == "select":
                    select_calls.append(f"line {node.lineno}: .{func.attr}(...)")
                if (
                    isinstance(func.value, ast.Name)
                    and func.value.id == "db"
                    and func.attr in _FORBIDDEN_DB_METHODS
                ):
                    direct_db_calls.append(f"line {node.lineno}: db.{func.attr}(...)")
                elif func.attr in {"execute", "commit", "refresh", "flush"}:
                    direct_db_calls.append(f"line {node.lineno}: .{func.attr}(...)")

    assert sqlalchemy_imports == [], (
        f"Forbidden SQLAlchemy/DB imports in {endpoint_path.name}: {sqlalchemy_imports}"
    )
    assert repo_imports == [], (
        f"Forbidden repository imports in {endpoint_path.name}: {repo_imports}"
    )
    assert orm_model_imports == [], (
        f"Forbidden domain ORM imports in {endpoint_path.name}: {orm_model_imports}"
    )
    assert select_calls == [], (
        f"Forbidden select() calls in {endpoint_path.name}: {select_calls}"
    )
    assert direct_db_calls == [], (
        f"Forbidden direct DB calls in {endpoint_path.name}: {direct_db_calls}"
    )


@pytest.mark.parametrize(
    "service_path",
    [AGENT_SERVICE_PATH, EXPLANATIONS_SERVICE_PATH, BENCHMARK_SERVICE_PATH],
    ids=[
        "agent_endpoint_service.py",
        "explanation_endpoint_service.py",
        "benchmark_report_service.py",
    ],
)
def test_services_do_not_import_api_layer(service_path: Path) -> None:
    """Service modules must never import from app.api.*."""
    source = service_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(service_path))

    api_imports: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "app.api" or alias.name.startswith("app.api."):
                    api_imports.append(alias.name)
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module == "app.api" or module.startswith("app.api."):
                api_imports.append(module)

    assert api_imports == [], f"Service {service_path.name} imported api: {api_imports}"


@pytest.mark.parametrize(
    "module_path",
    [
        AGENT_ENDPOINT_PATH,
        EXPLANATIONS_ENDPOINT_PATH,
        BENCHMARK_ENDPOINT_PATH,
        AGENT_SERVICE_PATH,
        EXPLANATIONS_SERVICE_PATH,
        BENCHMARK_SERVICE_PATH,
    ],
    ids=[
        "agent.py",
        "explanations.py",
        "benchmark_report.py",
        "agent_endpoint_service.py",
        "explanation_endpoint_service.py",
        "benchmark_report_service.py",
    ],
)
def test_modules_have_no_suppressions_or_broad_exception_handlers(
    module_path: Path,
) -> None:
    """Touched endpoints and new services must not use type:ignore, noqa, or broad except."""
    source = module_path.read_text(encoding="utf-8")
    assert "type: ignore" not in source, f"Found 'type: ignore' in {module_path.name}"
    assert "noqa" not in source, f"Found 'noqa' in {module_path.name}"

    tree = ast.parse(source, filename=str(module_path))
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
    assert broad_handlers == [], (
        f"Found broad exception handlers in {module_path.name} at lines {broad_handlers}"
    )


def test_router_routes_contract_preserved() -> None:
    """All HTTP routes and methods on agent, explanations, and benchmark_report routers stay intact."""
    mods = _load_modules()

    def _routes(router: Any) -> set[tuple[str, tuple[str, ...]]]:
        return {
            (route.path, tuple(sorted(route.methods or ())))
            for route in router.routes
            if hasattr(route, "path") and hasattr(route, "methods")
        }

    assert _routes(mods["agent_ep"].router) == {
        ("/agent/tools", ("GET",)),
        ("/agent/tools/{tool_name}/execute", ("POST",)),
        ("/agent/conversations", ("GET",)),
        ("/agent/conversations", ("POST",)),
        ("/agent/conversations/{conversation_id}", ("GET",)),
        ("/agent/conversations/{conversation_id}", ("PATCH",)),
        ("/agent/conversations/{conversation_id}", ("DELETE",)),
        ("/agent/conversations/{conversation_id}/messages", ("GET",)),
        ("/agent/conversations/{conversation_id}/messages", ("POST",)),
        ("/agent/conversations/{conversation_id}/plans", ("POST",)),
        ("/agent/conversations/{conversation_id}/plans/{plan_id}/approve", ("POST",)),
        ("/agent/conversations/{conversation_id}/runs/{run_id}/cancel", ("POST",)),
        ("/agent/ws-ticket", ("POST",)),
        ("/agent/ws-ticket/{ticket}/redeem", ("POST",)),
    }

    assert _routes(mods["exp_ep"].router) == {
        ("/simulations/{simulation_id}/explanations", ("POST",)),
        ("/simulations/{simulation_id}/explanations", ("GET",)),
        ("/simulations/{simulation_id}/explanations/summary", ("GET",)),
        ("/simulations/{simulation_id}/counterfactuals", ("POST",)),
        ("/simulations/{simulation_id}/counterfactuals", ("GET",)),
        ("/simulations/{simulation_id}/decisions/override", ("POST",)),
        ("/simulations/{simulation_id}/explain/{hour}", ("GET",)),
        ("/environments/{environment_id}/recommendation", ("GET",)),
    }

    assert _routes(mods["bench_ep"].router) == {
        ("/benchmark-report", ("POST",)),
        ("/benchmark-report/csv", ("POST",)),
        ("/benchmark-report/chart", ("POST",)),
        ("/benchmark-report/decode-link", ("POST",)),
    }


# ---------------------------------------------------------------------------
# Helpers for fake records
# ---------------------------------------------------------------------------


def _fake_user(user_id: int = 1, email: str = "tester@example.com") -> Any:
    return SimpleNamespace(id=user_id, email=email)


def _fake_conversation_resp(mods: dict[str, Any], conv_id: int = 10) -> Any:
    now = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
    return mods["agent_schemas"].ConversationResponse(
        id=conv_id,
        workspace_id=7,
        owner_id=1,
        title="Peak shaving",
        state="collecting",
        created_at=now,
        updated_at=now,
    )


def _fake_plan_resp(mods: dict[str, Any], plan_id: int = 20) -> Any:
    now = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
    return mods["agent_schemas"].PlanResponse(
        id=plan_id,
        conversation_id=10,
        version=1,
        state="proposed",
        content_hash="abc123def456",
        payload={
            "service": "forecasting",
            "algorithm_ids": ["tide"],
            "kpi_ids": ["rmse"],
        },
        created_at=now,
    )


def _fake_run_resp(mods: dict[str, Any], run_id: int = 30) -> Any:
    now = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
    return mods["agent_schemas"].RunResponse(
        id=run_id,
        plan_id=20,
        idempotency_key="plan-20-abc123def456",
        status="queued",
        created_at=now,
    )


def _fake_simulation(
    *,
    sim_id: int = 100,
    strategy_id: int = 10,
    status_value: str = "COMPLETED",
    algorithm_used: str | None = "sac",
    horizon_hours: int = 24,
) -> Any:
    return SimpleNamespace(
        id=sim_id,
        strategy_id=strategy_id,
        status=SimpleNamespace(value=status_value),
        algorithm_used=algorithm_used,
        horizon_hours=horizon_hours,
    )


def _fake_shap_model(sim_id: int = 100, exp_id: int = 55) -> Any:
    now = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
    return SimpleNamespace(
        id=exp_id,
        simulation_id=sim_id,
        algorithm="sac",
        state_hash="hash_123",
        feature_importance={
            "price": -0.45,
            "soc": 0.30,
            "pv_kw": -0.15,
            "demand_kw": 0.10,
        },
        top_features=["price", "soc", "pv_kw"],
        computation_time_s=2.4,
        shap_method="KernelExplainer",
        created_at=now,
        expires_at=None,
    )


def _fake_counterfactual_model(sim_id: int = 100, cf_id: int = 77) -> Any:
    now = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
    return SimpleNamespace(
        id=cf_id,
        simulation_id=sim_id,
        original_params={"battery_capacity": 10.0},
        counterfactual_params={"battery_capacity": 15.0},
        original_cost=100.0,
        counterfactual_cost=88.0,
        cost_delta=-12.0,
        cost_delta_pct=-12.0,
        kpi_deltas={"cost_eur": -12.0},
        created_at=now,
    )


def _fake_override_model(sim_id: int = 100, dec_id: int = 88) -> Any:
    now = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
    return SimpleNamespace(
        id=dec_id,
        simulation_id=sim_id,
        user_id=1,
        decision_type="manual_override",
        algorithm="human_override",
        input_data={},
        output_decision={"battery_max_charge_kw": 5.0},
        human_override=True,
        override_reason="Scheduled grid maintenance",
        override_by_user_id=1,
        decision_timestamp=now,
    )


# ---------------------------------------------------------------------------
# AgentEndpointService & AgentWsTicketService Unit Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_agent_service_workspace_not_found() -> None:
    mods = _load_modules()
    agent_svc = mods["agent_svc"]
    db = MagicMock()
    db.commit = AsyncMock()
    conv_svc = MagicMock()

    service = agent_svc.AgentEndpointService(db, conversation_service=conv_svc)
    with patch.object(
        agent_svc.workspace_repository, "list_for_user", AsyncMock(return_value=[])
    ):
        with pytest.raises(agent_svc.WorkspaceNotFoundError):
            await service.list_conversations(user_id=1)


@pytest.mark.asyncio
async def test_agent_service_conversation_crud_and_commits() -> None:
    mods = _load_modules()
    agent_svc = mods["agent_svc"]
    schemas = mods["agent_schemas"]

    db = MagicMock()
    db.commit = AsyncMock()
    conv_resp = _fake_conversation_resp(mods)
    conv_svc = MagicMock()
    conv_svc.list_conversations = AsyncMock(return_value=[conv_resp])
    conv_svc.create_conversation = AsyncMock(return_value=conv_resp)
    conv_svc.get_conversation = AsyncMock(side_effect=[conv_resp, None])
    conv_svc.update_conversation = AsyncMock(side_effect=[conv_resp, None])
    conv_svc.delete_conversation = AsyncMock(side_effect=[True, False])
    history_resp = schemas.ConversationHistoryResponse(
        conversation=conv_resp, messages=[], cards=[], plan=None, run=None
    )
    conv_svc.get_history = AsyncMock(side_effect=[history_resp, None])

    service = agent_svc.AgentEndpointService(db, conversation_service=conv_svc)
    with patch.object(
        agent_svc.workspace_repository,
        "list_for_user",
        AsyncMock(return_value=[SimpleNamespace(id=7)]),
    ):
        listed = await service.list_conversations(1, include_archived=True)
        assert listed == [conv_resp]
        conv_svc.list_conversations.assert_awaited_once_with(
            1, 7, include_archived=True
        )

        created = await service.create_conversation(
            1, schemas.ConversationCreate(title="Peak shaving")
        )
        assert created == conv_resp
        assert db.commit.await_count == 1

        assert await service.get_conversation(10, 1) == conv_resp
        with pytest.raises(agent_svc.ConversationNotFoundError):
            await service.get_conversation(999, 1)

        updated = await service.update_conversation(
            10, 1, schemas.ConversationUpdate(title="Updated")
        )
        assert updated == conv_resp
        assert db.commit.await_count == 2
        with pytest.raises(agent_svc.ConversationNotFoundError):
            await service.update_conversation(
                999, 1, schemas.ConversationUpdate(title="Missing")
            )
        assert db.commit.await_count == 2

        await service.delete_conversation(10, 1)
        assert db.commit.await_count == 3
        with pytest.raises(agent_svc.ConversationNotFoundError):
            await service.delete_conversation(999, 1)
        assert db.commit.await_count == 3

        assert await service.get_conversation_history(10, 1) == history_resp
        with pytest.raises(agent_svc.ConversationNotFoundError):
            await service.get_conversation_history(999, 1)


@pytest.mark.asyncio
async def test_agent_service_messages_plans_and_cancel_error_mapping() -> None:
    mods = _load_modules()
    agent_svc = mods["agent_svc"]
    schemas = mods["agent_schemas"]
    from app.services.agent.conversation_service import (
        ConversationTurn,
        PlanConflictError,
    )

    db = MagicMock()
    db.commit = AsyncMock()
    now = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
    conv_resp = _fake_conversation_resp(mods)
    plan_resp = _fake_plan_resp(mods)
    run_resp = _fake_run_resp(mods)
    msg_resp = schemas.MessageResponse(
        id=1,
        conversation_id=10,
        role="user",
        content="Run tide",
        message_type="text",
        entity_refs=[],
        citations=[],
        created_at=now,
    )
    card = schemas.InputCard(field="service", value="forecasting", status="confirmed")
    turn = ConversationTurn(
        conversation=conv_resp,
        messages=[msg_resp],
        cards=[card],
        plan=plan_resp,
        questions=["Which KPI?"],
    )

    conv_svc = MagicMock()
    conv_svc.send_message = AsyncMock(side_effect=[turn, ValueError("Not found")])
    conv_svc.create_plan = AsyncMock(
        side_effect=[plan_resp, ValueError("Missing required fields")]
    )
    approval_resp = schemas.PlanApprovalResponse(
        plan=plan_resp, run=run_resp, conversation=conv_resp
    )
    conv_svc.approve_plan = AsyncMock(
        side_effect=[
            approval_resp,
            PlanConflictError("Plan changed"),
            ValueError("Plan not found"),
            RuntimeError("Broker down"),
        ]
    )
    cancel_resp = schemas.RunCancelResponse(run=run_resp, conversation=conv_resp)
    conv_svc.cancel_run = AsyncMock(
        side_effect=[cancel_resp, LookupError("Run not found")]
    )

    service = agent_svc.AgentEndpointService(db, conversation_service=conv_svc)
    with patch.object(
        agent_svc.workspace_repository,
        "list_for_user",
        AsyncMock(return_value=[SimpleNamespace(id=7)]),
    ):
        sent = await service.send_message(10, 1, schemas.MessageCreate(content="Hi"))
        assert len(sent["messages"]) == 1
        assert sent["cards"][0]["field"] == "service"
        assert sent["questions"] == ["Which KPI?"]
        assert sent["plan"]["id"] == 20
        assert db.commit.await_count == 1

        with pytest.raises(agent_svc.ConversationNotFoundError):
            await service.send_message(999, 1, schemas.MessageCreate(content="Hi"))
        assert db.commit.await_count == 1

        created_plan = await service.create_plan(10, 1)
        assert created_plan.id == 20
        assert db.commit.await_count == 2
        with pytest.raises(agent_svc.AgentValidationError):
            await service.create_plan(10, 1)
        assert db.commit.await_count == 2

        approve_req = schemas.PlanApproveRequest(
            plan_version=1, plan_hash="abc123def456"
        )
        assert await service.approve_plan(10, 20, 1, approve_req) == approval_resp
        with pytest.raises(agent_svc.AgentPlanConflictError):
            await service.approve_plan(10, 20, 1, approve_req)
        with pytest.raises(agent_svc.AgentValidationError):
            await service.approve_plan(10, 20, 1, approve_req)
        with pytest.raises(agent_svc.AgentServiceUnavailableError):
            await service.approve_plan(10, 20, 1, approve_req)

        assert await service.cancel_run(10, 30, 1) == cancel_resp
        with pytest.raises(agent_svc.AgentRunNotFoundError):
            await service.cancel_run(10, 999, 1)


@pytest.mark.asyncio
async def test_agent_ws_ticket_service_issue_and_redeem() -> None:
    mods = _load_modules()
    agent_svc = mods["agent_svc"]
    from app.services.agent.ws_ticket import RedeemedTicket, WsTicketError

    ws_service = agent_svc.AgentWsTicketService()

    with patch.object(
        agent_svc, "issue_ws_ticket", AsyncMock(return_value="opaque-ticket-1")
    ):
        issued = await ws_service.issue_ticket(user_id=5, email="a@b.com")
        assert issued.ticket == "opaque-ticket-1"
        assert issued.expires_in == 60

    with patch.object(
        agent_svc,
        "issue_ws_ticket",
        AsyncMock(side_effect=WsTicketError("Could not allocate ticket")),
    ):
        with pytest.raises(agent_svc.AgentServiceUnavailableError):
            await ws_service.issue_ticket(user_id=5, email="a@b.com")

    redeem_mock = AsyncMock(
        return_value=RedeemedTicket(user_id=5, email="a@b.com", access_token="jwt-1")
    )
    with (
        patch.object(agent_svc, "server_secret_matches", return_value=False),
        patch.object(agent_svc, "redeem_ws_ticket", redeem_mock),
    ):
        with pytest.raises(
            agent_svc.AgentUnauthorizedError, match="Invalid server secret"
        ):
            await ws_service.redeem_ticket("t1", server_secret="wrong")
        redeem_mock.assert_not_awaited()

    with (
        patch.object(agent_svc, "server_secret_matches", return_value=True),
        patch.object(agent_svc, "redeem_ws_ticket", redeem_mock),
    ):
        redeemed = await ws_service.redeem_ticket("t1", server_secret="good")
        assert redeemed.user_id == 5
        assert redeemed.access_token == "jwt-1"

    with (
        patch.object(agent_svc, "server_secret_matches", return_value=True),
        patch.object(
            agent_svc,
            "redeem_ws_ticket",
            AsyncMock(side_effect=WsTicketError("Ticket unknown")),
        ),
    ):
        with pytest.raises(agent_svc.AgentUnauthorizedError, match="Ticket unknown"):
            await ws_service.redeem_ticket("t1", server_secret="good")


# ---------------------------------------------------------------------------
# ExplanationEndpointService Unit Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "missing_stage",
    ["simulation", "strategy", "scenario", "environment", "owner_mismatch"],
)
async def test_explanation_service_ownership_idor_guard(missing_stage: str) -> None:
    mods = _load_modules()
    exp_svc = mods["exp_svc"]
    db = MagicMock()
    service = exp_svc.ExplanationEndpointService(db)

    sim = None if missing_stage == "simulation" else _fake_simulation()
    strategy = None if missing_stage == "strategy" else SimpleNamespace(scenario_id=20)
    scenario = (
        None if missing_stage == "scenario" else SimpleNamespace(environment_id=30)
    )
    env = (
        None
        if missing_stage == "environment"
        else SimpleNamespace(user_id=999 if missing_stage == "owner_mismatch" else 1)
    )

    with (
        patch.object(exp_svc, "get_simulation", AsyncMock(return_value=sim)),
        patch.object(exp_svc, "get_strategy", AsyncMock(return_value=strategy)),
        patch.object(exp_svc, "get_scenario", AsyncMock(return_value=scenario)),
        patch.object(exp_svc, "get_environment", AsyncMock(return_value=env)),
    ):
        with pytest.raises(
            exp_svc.SimulationNotFoundError, match="Simulation not found"
        ):
            await service.get_shap_explanation(simulation_id=100, user_id=1)


@pytest.mark.asyncio
async def test_explanation_service_shap_trigger_cache_get_and_summary() -> None:
    mods = _load_modules()
    exp_svc = mods["exp_svc"]
    schemas = mods["exp_schemas"]
    db = MagicMock()
    service = exp_svc.ExplanationEndpointService(db)

    pending_sim = _fake_simulation(status_value="PENDING")
    completed_sim = _fake_simulation(status_value="COMPLETED", algorithm_used=None)
    shap_row = _fake_shap_model()

    with patch.object(
        service,
        "_get_owned_simulation",
        AsyncMock(return_value=(pending_sim, MagicMock(), MagicMock())),
    ):
        with pytest.raises(exp_svc.SimulationNotCompletedError):
            await service.trigger_shap_computation(
                100, 1, schemas.ShapExplanationRequest(force_recompute=False)
            )

    delay_mock = MagicMock(return_value=SimpleNamespace(id="celery-shap-1"))
    with (
        patch.object(
            service,
            "_get_owned_simulation",
            AsyncMock(return_value=(completed_sim, MagicMock(), MagicMock())),
        ),
        patch.object(
            exp_svc, "get_latest_shap_explanation", AsyncMock(return_value=shap_row)
        ),
        patch.object(exp_svc.compute_shap_task, "delay", delay_mock),
    ):
        cached = await service.trigger_shap_computation(
            100, 1, schemas.ShapExplanationRequest(force_recompute=False)
        )
        assert cached["status"] == "CACHED"
        assert cached["explanation_id"] == 55
        delay_mock.assert_not_called()

        forced = await service.trigger_shap_computation(
            100, 1, schemas.ShapExplanationRequest(force_recompute=True)
        )
        assert forced["status"] == "PENDING"
        assert forced["task_id"] == "celery-shap-1"
        delay_mock.assert_called_once_with(
            simulation_id=100, algorithm="sac", force_recompute=True
        )

        got = await service.get_shap_explanation(100, 1)
        assert got.id == 55
        assert got.algorithm == "sac"

        summary = await service.get_shap_summary(100, 1)
        assert summary.num_hours_explained == 24
        assert [f.feature_name for f in summary.feature_summary] == [
            "price",
            "soc",
            "pv_kw",
            "demand_kw",
        ]
        assert summary.feature_summary[0].rank == 1
        assert summary.feature_summary[0].std_importance == pytest.approx(0.45 * 0.15)

    with (
        patch.object(
            service,
            "_get_owned_simulation",
            AsyncMock(return_value=(completed_sim, MagicMock(), MagicMock())),
        ),
        patch.object(
            exp_svc, "get_latest_shap_explanation", AsyncMock(return_value=None)
        ),
    ):
        with pytest.raises(exp_svc.ExplanationNotFoundError):
            await service.get_shap_explanation(100, 1)
        with pytest.raises(exp_svc.ExplanationNotFoundError):
            await service.get_shap_summary(100, 1)


@pytest.mark.asyncio
async def test_explanation_service_counterfactual_override_explain_and_recommend() -> (
    None
):
    mods = _load_modules()
    exp_svc = mods["exp_svc"]
    schemas = mods["exp_schemas"]
    db = MagicMock()
    service = exp_svc.ExplanationEndpointService(db)

    completed_sim = _fake_simulation(status_value="COMPLETED")
    cf_row = _fake_counterfactual_model()
    override_row = _fake_override_model()
    cf_req = schemas.CounterfactualRequest(parameter="battery_capacity", value=15.0)

    # Happy path counterfactual + list + override + explain_hour
    with (
        patch.object(
            service,
            "_get_owned_simulation",
            AsyncMock(return_value=(completed_sim, MagicMock(), MagicMock())),
        ),
        patch.object(exp_svc, "CounterfactualService") as cf_cls,
        patch.object(
            exp_svc,
            "get_counterfactuals_by_simulation",
            AsyncMock(return_value=[cf_row]),
        ),
        patch.object(
            exp_svc, "create_ai_decision_override", AsyncMock(return_value=override_row)
        ),
        patch.object(exp_svc, "ExplanationService") as nl_cls,
    ):
        cf_cls.return_value.generate_counterfactual = AsyncMock(return_value={})
        generated = await service.generate_counterfactual(100, 1, cf_req)
        assert generated.id == 77

        listed = await service.list_counterfactuals(100, 1)
        assert len(listed) == 1 and listed[0].id == 77

        overridden = await service.override_ai_decision(
            100,
            1,
            schemas.AIDecisionOverrideRequest(
                override_reason="Scheduled grid maintenance",
                new_parameters={"battery_max_charge_kw": 5.0},
            ),
        )
        assert overridden.human_override is True

        nl_cls.return_value.explain_hour = AsyncMock(
            return_value={
                "simulation_id": 100,
                "hour": 5,
                "level": "simple",
                "explanation": "Battery charged during low price.",
                "template_used": "battery_charge_low_price",
                "used_fallback": False,
                "context": None,
            }
        )
        hourly = await service.explain_hour(100, 1, hour=5, level="simple")
        assert hourly.hour == 5
        assert hourly.used_fallback is False

    # Counterfactual error paths: ValueError, operational error, missing persisted row
    with (
        patch.object(
            service,
            "_get_owned_simulation",
            AsyncMock(return_value=(completed_sim, MagicMock(), MagicMock())),
        ),
        patch.object(exp_svc, "CounterfactualService") as cf_cls,
    ):
        cf_cls.return_value.generate_counterfactual = AsyncMock(
            side_effect=ValueError("Unknown parameter")
        )
        with pytest.raises(
            exp_svc.ExplanationValidationError, match="Unknown parameter"
        ):
            await service.generate_counterfactual(100, 1, cf_req)

        cf_cls.return_value.generate_counterfactual = AsyncMock(
            side_effect=SQLAlchemyError("internal db host 10.0.0.1")
        )
        with pytest.raises(
            exp_svc.CounterfactualGenerationError,
            match="Failed to generate counterfactual analysis",
        ) as exc_info:
            await service.generate_counterfactual(100, 1, cf_req)
        assert "10.0.0.1" not in str(exc_info.value)

    with (
        patch.object(
            service,
            "_get_owned_simulation",
            AsyncMock(return_value=(completed_sim, MagicMock(), MagicMock())),
        ),
        patch.object(exp_svc, "CounterfactualService") as cf_cls,
        patch.object(
            exp_svc, "get_counterfactuals_by_simulation", AsyncMock(return_value=[])
        ),
    ):
        cf_cls.return_value.generate_counterfactual = AsyncMock(return_value={})
        with pytest.raises(
            exp_svc.CounterfactualGenerationError,
            match="Counterfactual generated but not found in database",
        ):
            await service.generate_counterfactual(100, 1, cf_req)

    # explain_hour ValueError -> ExplanationValidationError
    with (
        patch.object(
            service,
            "_get_owned_simulation",
            AsyncMock(return_value=(completed_sim, MagicMock(), MagicMock())),
        ),
        patch.object(exp_svc, "ExplanationService") as nl_cls,
    ):
        nl_cls.return_value.explain_hour = AsyncMock(
            side_effect=ValueError("Hour 999 out of range")
        )
        with pytest.raises(exp_svc.ExplanationValidationError, match="out of range"):
            await service.explain_hour(100, 1, hour=999, level="simple")

    # Algorithm recommendation: 404, 403, and 200
    with patch.object(exp_svc, "get_environment", AsyncMock(return_value=None)):
        with pytest.raises(exp_svc.EnvironmentNotFoundError):
            await service.get_algorithm_recommendation(42, user_id=1)

    foreign_env = SimpleNamespace(
        user_id=99, environment_type=SimpleNamespace(value="BUILDING")
    )
    with patch.object(exp_svc, "get_environment", AsyncMock(return_value=foreign_env)):
        with pytest.raises(exp_svc.EnvironmentForbiddenError):
            await service.get_algorithm_recommendation(42, user_id=1)

    owned_env = SimpleNamespace(
        user_id=1, environment_type=SimpleNamespace(value="LEC")
    )
    assets = [
        SimpleNamespace(
            asset_type=SimpleNamespace(value="BATTERY"),
            capacity_kw=5.0,
            storage_kwh=13.5,
        ),
        SimpleNamespace(
            asset_type=SimpleNamespace(value="SOLAR_PV"),
            capacity_kw=8.0,
            storage_kwh=None,
        ),
        SimpleNamespace(
            asset_type=SimpleNamespace(value="HEAT_PUMP"),
            capacity_kw=4.0,
            storage_kwh=None,
        ),
    ]
    buildings = [SimpleNamespace(id=1), SimpleNamespace(id=2)]
    with (
        patch.object(exp_svc, "get_environment", AsyncMock(return_value=owned_env)),
        patch.object(exp_svc, "get_assets", AsyncMock(return_value=assets)),
        patch.object(exp_svc, "get_buildings", AsyncMock(return_value=buildings)),
    ):
        rec = await service.get_algorithm_recommendation(
            42, user_id=1, horizon_hours=48, speed_preference=0.2
        )
        assert rec.environment_id == 42
        assert rec.scenario_summary["scope"] == "LEC"
        assert rec.scenario_summary["num_buildings"] == 2
        assert rec.scenario_summary["battery_capacity_kwh"] == 13.5
        assert rec.scenario_summary["pv_capacity_kw"] == 8.0
        assert len(rec.recommendations) >= 1


# ---------------------------------------------------------------------------
# BenchmarkReportService Unit Tests
# ---------------------------------------------------------------------------


def test_benchmark_report_service_paths_and_error_isolation() -> None:
    mods = _load_modules()
    bench_svc = mods["bench_svc"]

    sample_results = [
        {"name": "MILP", "status": "optimal", "cost_eur": 10.5, "solve_time_s": 1.2},
        {"name": "SAC", "status": "optimal", "cost_eur": 11.1, "solve_time_s": 0.05},
    ]
    service = bench_svc.BenchmarkReportService()
    meta = service.generate_report_metadata(sample_results, "/experiments/compare")
    assert meta["best_algorithm"] == "MILP"
    assert meta["csv_available"] is True

    csv_payload = service.generate_csv_export(sample_results, "/experiments/compare")
    assert csv_payload.media_type == "text/csv"
    assert "MILP" in csv_payload.content

    decoded = service.decode_link(meta["shareable_url"])
    assert decoded["valid"] is True
    assert decoded["algorithms"] == ["MILP", "SAC"]

    with pytest.raises(bench_svc.InvalidShareableLinkError):
        service.decode_link("https://example.com?foo=bar")

    # Chart unavailable when report.chart_png is None
    no_chart_report = SimpleNamespace(
        csv_content="algorithm\nMILP\n",
        chart_png=None,
        shareable_url="/experiments/compare?x=1",
        to_dict=lambda: {"results_count": 1},
    )
    no_chart_svc = bench_svc.BenchmarkReportService(
        report_generator=lambda _res, _url: no_chart_report
    )
    with pytest.raises(bench_svc.BenchmarkChartUnavailableError):
        no_chart_svc.generate_chart_export(sample_results, "/experiments/compare")

    # ValueError -> BenchmarkReportValidationError
    def _raise_val(_res: list[dict[str, Any]], _url: str) -> Any:
        raise ValueError("No comparison results provided")

    val_svc = bench_svc.BenchmarkReportService(report_generator=_raise_val)
    with pytest.raises(bench_svc.BenchmarkReportValidationError, match="No comparison"):
        val_svc.generate_report_metadata(sample_results, "/experiments/compare")

    # RuntimeError with internal secret -> BenchmarkReportGenerationError without leaking secret
    secret = "db password leaked 10.0.0.5"

    def _raise_runtime(_res: list[dict[str, Any]], _url: str) -> Any:
        raise RuntimeError(secret)

    err_svc = bench_svc.BenchmarkReportService(report_generator=_raise_runtime)
    for fn, expected_msg in (
        (err_svc.generate_report_metadata, "Benchmark report generation failed"),
        (err_svc.generate_csv_export, "CSV generation failed"),
        (err_svc.generate_chart_export, "Chart generation failed"),
    ):
        with pytest.raises(
            bench_svc.BenchmarkReportGenerationError, match=expected_msg
        ) as exc_info:
            fn(sample_results, "/experiments/compare")
        assert secret not in str(exc_info.value)


# ---------------------------------------------------------------------------
# FastAPI HTTP Wiring Tests (standalone, zero DB required)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_agent_http_wiring_and_error_status_codes() -> None:
    mods = _load_modules()
    agent_ep = mods["agent_ep"]
    agent_svc = mods["agent_svc"]
    schemas = mods["agent_schemas"]
    deps = mods["deps"]

    app = FastAPI()
    app.include_router(agent_ep.router, prefix="/api/v1")

    conv_resp = _fake_conversation_resp(mods)
    plan_resp = _fake_plan_resp(mods)
    run_resp = _fake_run_resp(mods)

    fake_service = MagicMock()
    fake_service.list_conversations = AsyncMock(return_value=[conv_resp])
    fake_service.create_conversation = AsyncMock(return_value=conv_resp)
    fake_service.get_conversation = AsyncMock(
        side_effect=[
            conv_resp,
            agent_svc.ConversationNotFoundError("Conversation not found"),
        ]
    )
    fake_service.update_conversation = AsyncMock(return_value=conv_resp)
    fake_service.delete_conversation = AsyncMock(return_value=None)
    fake_service.get_conversation_history = AsyncMock(
        return_value=schemas.ConversationHistoryResponse(
            conversation=conv_resp, messages=[], cards=[], plan=None, run=None
        )
    )
    fake_service.send_message = AsyncMock(
        return_value={"messages": [], "cards": [], "questions": None, "plan": None}
    )
    fake_service.create_plan = AsyncMock(
        side_effect=[plan_resp, agent_svc.AgentValidationError("Incomplete inputs")]
    )
    fake_service.approve_plan = AsyncMock(
        side_effect=[
            schemas.PlanApprovalResponse(
                plan=plan_resp, run=run_resp, conversation=conv_resp
            ),
            agent_svc.AgentPlanConflictError("Stale hash"),
            agent_svc.AgentServiceUnavailableError("Broker down"),
        ]
    )
    fake_service.cancel_run = AsyncMock(
        side_effect=[
            schemas.RunCancelResponse(run=run_resp, conversation=conv_resp),
            agent_svc.AgentRunNotFoundError("Run not found"),
        ]
    )

    fake_ws = MagicMock()
    fake_ws.issue_ticket = AsyncMock(
        return_value=schemas.WsTicketResponse(ticket="tok-123", expires_in=60)
    )
    fake_ws.redeem_ticket = AsyncMock(
        side_effect=[
            schemas.WsTicketRedeemResponse(
                user_id=1, email="tester@example.com", access_token="jwt-abc"
            ),
            agent_svc.AgentUnauthorizedError("Invalid server secret"),
        ]
    )

    app.dependency_overrides[deps.get_current_user] = lambda: _fake_user()
    app.dependency_overrides[agent_svc.get_agent_endpoint_service] = lambda: (
        fake_service
    )
    app.dependency_overrides[agent_svc.get_agent_ws_ticket_service] = lambda: fake_ws

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        assert (await client.get("/api/v1/agent/conversations")).status_code == 200
        assert (
            await client.post("/api/v1/agent/conversations", json={"title": "T"})
        ).status_code == 201
        assert (await client.get("/api/v1/agent/conversations/10")).status_code == 200
        assert (await client.get("/api/v1/agent/conversations/999")).status_code == 404
        assert (
            await client.patch("/api/v1/agent/conversations/10", json={"title": "U"})
        ).status_code == 200
        assert (
            await client.delete("/api/v1/agent/conversations/10")
        ).status_code == 204
        assert (
            await client.get("/api/v1/agent/conversations/10/messages")
        ).status_code == 200
        assert (
            await client.post(
                "/api/v1/agent/conversations/10/messages", json={"content": "hello"}
            )
        ).status_code == 201
        assert (
            await client.post("/api/v1/agent/conversations/10/plans")
        ).status_code == 201
        assert (
            await client.post("/api/v1/agent/conversations/10/plans")
        ).status_code == 422

        approve_body = {"plan_version": 1, "plan_hash": "abc123def456"}
        assert (
            await client.post(
                "/api/v1/agent/conversations/10/plans/20/approve", json=approve_body
            )
        ).status_code == 200
        assert (
            await client.post(
                "/api/v1/agent/conversations/10/plans/20/approve", json=approve_body
            )
        ).status_code == 409
        assert (
            await client.post(
                "/api/v1/agent/conversations/10/plans/20/approve", json=approve_body
            )
        ).status_code == 503

        assert (
            await client.post("/api/v1/agent/conversations/10/runs/30/cancel")
        ).status_code == 202
        assert (
            await client.post("/api/v1/agent/conversations/10/runs/99/cancel")
        ).status_code == 404

        issue_resp = await client.post("/api/v1/agent/ws-ticket")
        assert issue_resp.status_code == 201
        assert issue_resp.json() == {"ticket": "tok-123", "expires_in": 60}

        redeem_ok = await client.post(
            "/api/v1/agent/ws-ticket/tok-123/redeem",
            headers={"X-EZC-Server-Secret": "s"},
        )
        assert redeem_ok.status_code == 200
        assert redeem_ok.json()["access_token"] == "jwt-abc"

        redeem_bad = await client.post("/api/v1/agent/ws-ticket/tok-123/redeem")
        assert redeem_bad.status_code == 401


@pytest.mark.asyncio
async def test_explanations_http_wiring_and_error_status_codes() -> None:
    mods = _load_modules()
    exp_ep = mods["exp_ep"]
    exp_svc = mods["exp_svc"]
    schemas = mods["exp_schemas"]
    deps = mods["deps"]

    app = FastAPI()
    app.include_router(exp_ep.router, prefix="/api/v1")

    shap_resp = schemas.ShapExplanationResponse.model_validate(_fake_shap_model())
    cf_resp = schemas.CounterfactualResponse.model_validate(
        _fake_counterfactual_model()
    )
    override_resp = schemas.AIDecisionResponse.model_validate(_fake_override_model())
    now = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
    summary_resp = schemas.ShapSummaryResponse(
        simulation_id=100,
        algorithm="sac",
        feature_summary=[
            schemas.FeatureImportanceSummary(
                feature_name="price",
                mean_importance=0.45,
                std_importance=0.0675,
                rank=1,
            )
        ],
        num_hours_explained=24,
        total_computation_time_s=2.4,
        created_at=now,
    )
    hourly_resp = schemas.HourlyExplanationResponse(
        simulation_id=100,
        hour=3,
        level="simple",
        explanation="Discharged during peak.",
        template_used="battery_discharge_high_price",
        used_fallback=False,
        context=None,
    )
    rec_resp = schemas.ScenarioRecommendationResponse(
        environment_id=42,
        recommendations=[],
        scenario_summary={"scope": "BUILDING", "num_buildings": 1},
    )

    fake_service = MagicMock()
    fake_service.trigger_shap_computation = AsyncMock(
        side_effect=[
            {
                "task_id": "t1",
                "simulation_id": 100,
                "status": "PENDING",
                "message": "ok",
            },
            exp_svc.SimulationNotCompletedError("Simulation must be completed."),
        ]
    )
    fake_service.get_shap_explanation = AsyncMock(
        side_effect=[shap_resp, exp_svc.ExplanationNotFoundError("No SHAP found")]
    )
    fake_service.get_shap_summary = AsyncMock(return_value=summary_resp)
    fake_service.generate_counterfactual = AsyncMock(
        side_effect=[
            cf_resp,
            exp_svc.CounterfactualGenerationError(
                "Failed to generate counterfactual analysis"
            ),
        ]
    )
    fake_service.list_counterfactuals = AsyncMock(return_value=[cf_resp])
    fake_service.override_ai_decision = AsyncMock(return_value=override_resp)
    fake_service.explain_hour = AsyncMock(
        side_effect=[
            hourly_resp,
            exp_svc.ExplanationValidationError("Hour out of range"),
        ]
    )
    fake_service.get_algorithm_recommendation = AsyncMock(
        side_effect=[
            rec_resp,
            exp_svc.EnvironmentForbiddenError(
                "Not authorized to access this environment"
            ),
            exp_svc.EnvironmentNotFoundError("Environment 99 not found"),
        ]
    )

    app.dependency_overrides[deps.get_current_user] = lambda: _fake_user()
    app.dependency_overrides[exp_svc.get_explanation_endpoint_service] = lambda: (
        fake_service
    )

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        assert (
            await client.post(
                "/api/v1/simulations/100/explanations", json={"force_recompute": False}
            )
        ).status_code == 201
        assert (
            await client.post(
                "/api/v1/simulations/100/explanations", json={"force_recompute": False}
            )
        ).status_code == 400
        assert (
            await client.get("/api/v1/simulations/100/explanations")
        ).status_code == 200
        assert (
            await client.get("/api/v1/simulations/100/explanations")
        ).status_code == 404
        assert (
            await client.get("/api/v1/simulations/100/explanations/summary")
        ).status_code == 200

        cf_body = {"parameter": "battery_capacity", "value": 15.0}
        assert (
            await client.post("/api/v1/simulations/100/counterfactuals", json=cf_body)
        ).status_code == 201
        assert (
            await client.post("/api/v1/simulations/100/counterfactuals", json=cf_body)
        ).status_code == 500
        assert (
            await client.get("/api/v1/simulations/100/counterfactuals")
        ).status_code == 200

        assert (
            await client.post(
                "/api/v1/simulations/100/decisions/override",
                json={"override_reason": "Maintenance", "new_parameters": {"x": 1}},
            )
        ).status_code == 201

        assert (
            await client.get("/api/v1/simulations/100/explain/3")
        ).status_code == 200
        assert (
            await client.get("/api/v1/simulations/100/explain/999")
        ).status_code == 400

        assert (
            await client.get("/api/v1/environments/42/recommendation")
        ).status_code == 200
        assert (
            await client.get("/api/v1/environments/42/recommendation")
        ).status_code == 403
        assert (
            await client.get("/api/v1/environments/99/recommendation")
        ).status_code == 404


@pytest.mark.asyncio
async def test_benchmark_report_http_wiring_and_error_leakage_regression() -> None:
    mods = _load_modules()
    bench_ep = mods["bench_ep"]
    deps = mods["deps"]

    app = FastAPI()
    app.include_router(bench_ep.router, prefix="/api/v1")
    app.dependency_overrides[deps.get_current_user] = lambda: _fake_user()

    valid_body = {
        "algorithm_results": [
            {
                "name": "MILP",
                "status": "optimal",
                "cost_eur": 10.5,
                "solve_time_s": 1.2,
            },
            {
                "name": "SAC",
                "status": "optimal",
                "cost_eur": 11.2,
                "solve_time_s": 0.05,
            },
        ]
    }
    secret = "database connection refused at 10.0.0.5:5432"

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        # Happy paths
        rep = await client.post("/api/v1/benchmark-report", json=valid_body)
        assert rep.status_code == 200
        shareable_url = rep.json()["shareable_url"]

        csv_resp = await client.post("/api/v1/benchmark-report/csv", json=valid_body)
        assert csv_resp.status_code == 200
        assert csv_resp.headers["content-type"].startswith("text/csv")
        assert (
            "attachment; filename=benchmark-report.csv"
            in csv_resp.headers["content-disposition"]
        )

        dec_ok = await client.post(
            "/api/v1/benchmark-report/decode-link", json={"url": shareable_url}
        )
        assert dec_ok.status_code == 200
        assert dec_ok.json()["valid"] is True

        dec_bad = await client.post(
            "/api/v1/benchmark-report/decode-link",
            json={"url": "http://example.com?foo=bar"},
        )
        assert dec_bad.status_code == 400

        # Chart happy path & unavailable (400) via fake report
        fake_chart_report = SimpleNamespace(
            csv_content="",
            chart_png=b"\x89PNG\r\n\x1a\nfake",
            shareable_url="",
            to_dict=lambda: {},
        )
        with patch.object(
            bench_ep, "generate_benchmark_report", return_value=fake_chart_report
        ):
            chart_ok = await client.post(
                "/api/v1/benchmark-report/chart", json=valid_body
            )
            assert chart_ok.status_code == 200
            assert chart_ok.headers["content-type"] == "image/png"
            assert chart_ok.content.startswith(b"\x89PNG")

        fake_no_chart = SimpleNamespace(
            csv_content="", chart_png=None, shareable_url="", to_dict=lambda: {}
        )
        with patch.object(
            bench_ep, "generate_benchmark_report", return_value=fake_no_chart
        ):
            chart_missing = await client.post(
                "/api/v1/benchmark-report/chart", json=valid_body
            )
            assert chart_missing.status_code == 400

        # CPI-012 regression: patching module-level generate_benchmark_report
        # must return exact 500 messages and never leak internal exception text.
        with patch(
            "app.api.v1.endpoints.benchmark_report.generate_benchmark_report",
            side_effect=RuntimeError(secret),
        ):
            for path, expected_detail in (
                ("/api/v1/benchmark-report", "Benchmark report generation failed"),
                ("/api/v1/benchmark-report/csv", "CSV generation failed"),
                ("/api/v1/benchmark-report/chart", "Chart generation failed"),
            ):
                err_resp = await client.post(path, json=valid_body)
                assert err_resp.status_code == 500
                assert secret not in err_resp.text
                assert err_resp.json()["detail"] == expected_detail
