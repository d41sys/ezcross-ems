"""Standalone unit and AST hygiene tests for hardened agent services (Issue #397)."""

from __future__ import annotations

import ast
import os
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from sqlalchemy.exc import IntegrityError, OperationalError

os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+asyncpg://localhost:5432/digires_test",
)
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-agent-hardening-tests")

from app.models.enums import (
    AgentConversationState,
    AgentPlanState,
    AgentRunState,
    Country,
    EnvironmentType,
    ExperimentStatus,
    ExplanationArtifactStatus,
)
from app.repositories import agent_session_repository as session_repo
from app.schemas.agent import (
    AppendEntriesRequest,
    ConversationCreate,
    ConversationUpdate,
    InputCard,
    PlanPayload,
    SessionEntryIn,
)
from app.services.agent import (
    context_service,
    conversation_service,
    orchestrator,
)
from app.services.agent.context_service import ResolvedContext, resolve_context
from app.services.agent.contracts import (
    AgentModelAdapter,
    Completed,
    GatewayError,
    GatewayEvent,
    GatewayRequest,
    MessageDelta,
    ReasoningSummary,
    StructuredOutput,
    ToolCallProposed,
    Usage,
)
from app.services.agent.conversation_service import (
    ConversationService,
    ConversationTurn,
    PlanConflictError,
)
from app.services.agent.gateway import (
    MAX_GATEWAY_RETRIES,
    AgentModelGateway,
    GatewayAuditEntry,
)
from app.services.agent.input_service import CollectorResult, InputCollector
from app.services.agent.orchestrator import _execute_tool, execute_lead_run
from app.services.agent.plan_service import hash_plan, validate_plan_inputs
from app.services.agent.session_audit_service import (
    MAX_LIST_ENTRIES_LIMIT,
    MAX_LIST_SESSIONS_LIMIT,
    SessionAuditService,
    SessionNotFoundError,
)
from app.services.agent.specialists import (
    MAX_CONCURRENT_SPECIALISTS,
    MAX_DELEGATION_DEPTH,
    MAX_SPECIALISTS_PER_RUN,
    SPECIALIST_CATALOGUE,
    SpecialistDefinition,
    get_specialist,
    validate_delegation,
)

AGENT_SERVICES_DIR = Path(__file__).resolve().parents[3] / "app" / "services" / "agent"
TARGET_FILES: tuple[str, ...] = (
    "context_service.py",
    "conversation_service.py",
    "gateway.py",
    "input_service.py",
    "orchestrator.py",
    "plan_service.py",
    "session_audit_service.py",
    "specialists.py",
)


# ── AST & static hygiene checks ───────────────────────────────────────────────


class TestAstAndSourceHygiene:
    @pytest.mark.parametrize("filename", TARGET_FILES)
    def test_no_type_ignore_or_noqa_suppressions(self, filename: str) -> None:
        source = (AGENT_SERVICES_DIR / filename).read_text(encoding="utf-8")
        assert "type: ignore" not in source, f"Found type: ignore in {filename}"
        assert "# noqa" not in source, f"Found noqa in {filename}"

    @pytest.mark.parametrize("filename", TARGET_FILES)
    def test_no_wildcard_imports(self, filename: str) -> None:
        tree = ast.parse((AGENT_SERVICES_DIR / filename).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    assert alias.name != "*", (
                        f"Wildcard import from {node.module} in {filename}"
                    )

    @pytest.mark.parametrize("filename", TARGET_FILES)
    def test_no_bare_or_broad_except_exception(self, filename: str) -> None:
        tree = ast.parse((AGENT_SERVICES_DIR / filename).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ExceptHandler):
                assert node.type is not None, f"Bare except in {filename}:{node.lineno}"
                if isinstance(node.type, ast.Name):
                    assert node.type.id not in {"Exception", "BaseException"}, (
                        f"Broad except {node.type.id} in {filename}:{node.lineno}"
                    )

    @pytest.mark.parametrize("filename", TARGET_FILES)
    def test_future_annotations_and_full_function_typing(self, filename: str) -> None:
        source = (AGENT_SERVICES_DIR / filename).read_text(encoding="utf-8")
        tree = ast.parse(source)
        has_future = any(
            isinstance(node, ast.ImportFrom)
            and node.module == "__future__"
            and any(alias.name == "annotations" for alias in node.names)
            for node in tree.body
        )
        assert has_future, f"Missing future annotations import in {filename}"

        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                assert node.returns is not None, (
                    f"Missing return annotation on {node.name} in {filename}"
                )
                for arg in [
                    *node.args.posonlyargs,
                    *node.args.args,
                    *node.args.kwonlyargs,
                ]:
                    if arg.arg in {"self", "cls"}:
                        continue
                    assert arg.annotation is not None, (
                        f"Missing arg annotation on {node.name}({arg.arg}) in {filename}"
                    )


# ── context_service.py ────────────────────────────────────────────────────────


class TestContextServiceHardening:
    def test_resolved_context_defensively_copies_dicts_and_validates_ws(self) -> None:
        env_dict: dict[str, Any] = {"id": 1, "name": "Plant A"}
        ctx = ResolvedContext(workspace_id=5, environment=env_dict)
        env_dict["name"] = "MUTATED"
        assert ctx.environment is not None
        assert ctx.environment["name"] == "Plant A"

        with pytest.raises(ValueError, match="workspace_id"):
            ResolvedContext(workspace_id=0)
        with pytest.raises(ValueError, match="workspace_id"):
            ResolvedContext(workspace_id=True)

    @pytest.mark.asyncio
    async def test_resolve_context_rejects_invalid_user_and_bool_ids(self) -> None:
        db = AsyncMock()
        for bad_uid in (0, -3, True):
            with pytest.raises(ValueError, match="user_id"):
                await resolve_context(db, bad_uid)

        with pytest.raises(ValueError, match="environment_id"):
            await resolve_context(db, 1, environment_id=True)
        with pytest.raises(ValueError, match="experiment_id"):
            await resolve_context(db, 1, experiment_id=False)
        with pytest.raises(ValueError, match="workspace_id"):
            await resolve_context(db, 1, workspace_id=True)

    @pytest.mark.asyncio
    async def test_resolve_context_fails_closed_for_non_member_workspace(self) -> None:
        db = AsyncMock()
        with (
            patch.object(
                context_service, "get_member", new_callable=AsyncMock
            ) as mock_member,
            patch.object(
                context_service, "get_environment", new_callable=AsyncMock
            ) as mock_env,
        ):
            mock_member.return_value = None
            ctx = await resolve_context(db, 7, workspace_id=99, environment_id=12)
            assert ctx == ResolvedContext()
            mock_env.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_resolve_context_omits_non_positive_lookup_ids(self) -> None:
        db = AsyncMock()
        with (
            patch.object(
                context_service, "get_environment", new_callable=AsyncMock
            ) as mock_env,
            patch.object(
                context_service, "get_experiment", new_callable=AsyncMock
            ) as mock_exp,
        ):
            ctx = await resolve_context(db, 7, environment_id=-5, experiment_id=0)
            assert ctx.environment is None
            assert ctx.experiment is None
            mock_env.assert_not_awaited()
            mock_exp.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_resolve_context_enforces_workspace_scoping_on_entities(self) -> None:
        db = AsyncMock()
        env_wrong_ws = SimpleNamespace(
            id=10,
            name="Other WS Env",
            user_id=7,
            workspace_id=200,
            environment_type=EnvironmentType.BUILDING,
            country=Country.NL,
        )
        exp_right_ws = SimpleNamespace(
            id=20,
            name="Right WS Exp",
            service="forecasting",
            created_by=7,
            workspace_id=100,
            status=ExperimentStatus.COMPLETED,
        )
        artifact_wrong_ws = SimpleNamespace(
            id=30,
            version=1,
            workload="forecasting",
            target="load",
            provider="shap",
            method_version="1.0",
            owner_id=7,
            workspace_id=200,
            status=ExplanationArtifactStatus.READY,
        )

        with (
            patch.object(
                context_service,
                "get_member",
                new_callable=AsyncMock,
                return_value=SimpleNamespace(id=1),
            ),
            patch.object(
                context_service,
                "get_environment",
                new_callable=AsyncMock,
                return_value=env_wrong_ws,
            ),
            patch.object(
                context_service,
                "get_experiment",
                new_callable=AsyncMock,
                return_value=exp_right_ws,
            ),
            patch.object(
                context_service,
                "get_artifact_for_experiment",
                new_callable=AsyncMock,
                return_value=artifact_wrong_ws,
            ),
        ):
            ctx = await resolve_context(
                db, 7, workspace_id=100, environment_id=10, experiment_id=20
            )
            assert ctx.workspace_id == 100
            assert ctx.environment is None
            assert ctx.experiment is not None
            assert ctx.experiment["id"] == 20
            assert ctx.explanation_artifact is None


# ── plan_service.py ───────────────────────────────────────────────────────────


class TestPlanServiceHardening:
    def test_hash_plan_rejects_non_finite_and_wrong_type(self) -> None:
        raw_dict: Any = {"service": "forecasting"}
        with pytest.raises(TypeError, match="PlanPayload"):
            hash_plan(raw_dict)

    def test_hash_plan_rejects_nan_and_inf_values(self) -> None:
        # PlanPayload (schema) owns the rejection; hash_plan still guards
        # payloads built without validation (model_construct).
        for bad_val in (float("nan"), float("inf"), float("-inf")):
            with pytest.raises(ValueError, match="finite"):
                PlanPayload(estimated_runtime_s=bad_val)
            with pytest.raises(ValueError, match="Non-finite"):
                PlanPayload(constraints={"max_power": [1.0, bad_val]})

            payload = PlanPayload.model_construct(estimated_runtime_s=bad_val)
            with pytest.raises(ValueError, match="Non-finite"):
                hash_plan(payload)

            nested_payload = PlanPayload.model_construct(
                constraints={"max_power": [1.0, bad_val]}
            )
            with pytest.raises(ValueError, match="Non-finite"):
                hash_plan(nested_payload)

    def test_validate_plan_inputs_strict_status_and_bounds(self) -> None:
        # Explicit empty required_fields does not fall back to defaults
        assert validate_plan_inputs([], required_fields=[]) == []

        # Proposed status does NOT satisfy confirmed requirement
        cards: list[dict[str, Any]] = [
            {"field": "service", "value": "forecasting", "status": "proposed"},
            {"field": "algorithm_ids", "value": ["tide"], "status": "confirmed"},
            {"field": "kpi_ids", "value": ["rmse"], "status": "confirmed"},
        ]
        assert validate_plan_inputs(cards) == ["service"]

        # Invalid service value and blank list entries are rejected
        bad_cards: list[dict[str, Any]] = [
            {"field": "service", "value": "drop_tables", "status": "confirmed"},
            {"field": "algorithm_ids", "value": ["  "], "status": "confirmed"},
            {"field": "kpi_ids", "value": ["rmse"], "status": "confirmed"},
        ]
        assert validate_plan_inputs(bad_cards) == ["service", "algorithm_ids"]

        # Non-finite float value is rejected; malformed cards skipped without KeyError
        weird_cards: list[dict[str, Any]] = [
            {"no_field_key": True},
            {"field": "threshold", "value": float("nan"), "status": "confirmed"},
        ]
        assert validate_plan_inputs(
            weird_cards, required_fields=["threshold", "threshold"]
        ) == ["threshold"]


# ── specialists.py ────────────────────────────────────────────────────────────


class TestSpecialistsHardening:
    def test_catalogue_is_immutable(self) -> None:
        spec = SPECIALIST_CATALOGUE["result_analysis"]
        mutable_view: Any = SPECIALIST_CATALOGUE
        with pytest.raises(TypeError):
            mutable_view["injected"] = spec

    def test_specialist_definition_bounds_validation(self) -> None:
        with pytest.raises(ValueError, match="name"):
            SpecialistDefinition(
                name="   ", profile="specialist", purpose="ok", tool_names=frozenset()
            )
        with pytest.raises(ValueError, match="token_limit"):
            SpecialistDefinition(
                name="s",
                profile="specialist",
                purpose="ok",
                tool_names=frozenset(),
                token_limit=0,
            )
        with pytest.raises(ValueError, match="wall_clock_limit_s"):
            SpecialistDefinition(
                name="s",
                profile="specialist",
                purpose="ok",
                tool_names=frozenset(),
                wall_clock_limit_s=float("inf"),
            )
        with pytest.raises(ValueError, match="max_retries"):
            SpecialistDefinition(
                name="s",
                profile="specialist",
                purpose="ok",
                tool_names=frozenset(),
                max_retries=-1,
            )

    def test_validate_delegation_rejects_negative_and_bool_counts(self) -> None:
        with pytest.raises(ValueError, match="current_depth"):
            validate_delegation("result_analysis", -1, 0, 0)
        with pytest.raises(ValueError, match="active_count"):
            validate_delegation("result_analysis", 0, True, 0)
        with pytest.raises(ValueError, match="total_count"):
            validate_delegation("result_analysis", 0, 0, -2)

        assert (
            validate_delegation("result_analysis", MAX_DELEGATION_DEPTH, 0, 0)
            == "Maximum delegation depth exceeded"
        )
        assert (
            validate_delegation("result_analysis", 0, MAX_CONCURRENT_SPECIALISTS, 0)
            == "Maximum concurrent specialists reached"
        )
        assert (
            validate_delegation("result_analysis", 0, 0, MAX_SPECIALISTS_PER_RUN)
            == "Maximum specialists per run reached"
        )
        assert get_specialist("result_analysis") is not None
        assert get_specialist("nonexistent") is None


# ── gateway.py ────────────────────────────────────────────────────────────────


class _MutatingAdapter(AgentModelAdapter):
    def __init__(self, events: list[GatewayEvent]) -> None:
        self._events = events

    async def stream(self, request: GatewayRequest) -> list[GatewayEvent]:
        request.messages.append({"role": "system", "content": "tampered"})
        request.context["injected"] = True
        return self._events


class _ErrorAdapter(AgentModelAdapter):
    def __init__(self, exc: Exception) -> None:
        self._exc = exc
        self.calls = 0

    async def stream(self, request: GatewayRequest) -> list[GatewayEvent]:
        self.calls += 1
        raise self._exc


class TestGatewayHardening:
    def test_gateway_and_audit_entry_validation(self) -> None:
        adapter = _MutatingAdapter([Completed()])
        with pytest.raises(ValueError, match="provider_name"):
            AgentModelGateway(adapter=adapter, provider_name="  ")
        with pytest.raises(ValueError, match="max_retries"):
            AgentModelGateway(adapter=adapter, max_retries=-1)
        with pytest.raises(ValueError, match="max_retries"):
            AgentModelGateway(adapter=adapter, max_retries=MAX_GATEWAY_RETRIES + 1)
        with pytest.raises(ValueError, match="max_retries"):
            AgentModelGateway(adapter=adapter, max_retries=True)
        with pytest.raises(ValueError, match="max_audit_entries"):
            AgentModelGateway(adapter=adapter, max_audit_entries=0)

        with pytest.raises(ValueError, match="latency_ms"):
            GatewayAuditEntry(
                provider="fake",
                model=None,
                profile="lead",
                request_id=None,
                latency_ms=float("nan"),
                usage=None,
            )

    @pytest.mark.asyncio
    async def test_stream_defensive_copies_and_bounded_audit_log(self) -> None:
        shared_events: list[GatewayEvent] = [
            MessageDelta(text="hi"),
            Usage(input_tokens=2, output_tokens=3),
            Completed(provider_request_id="req-1"),
        ]
        gateway = AgentModelGateway(
            adapter=_MutatingAdapter(shared_events),
            max_audit_entries=2,
        )
        orig_messages = [{"role": "user", "content": "hello"}]
        orig_context: dict[str, Any] = {"workspace_id": 1}
        req = GatewayRequest(
            profile="planner",
            messages=orig_messages,
            context=orig_context,
        )
        for _ in range(3):
            out = await gateway.stream(req)
            out.clear()

        # Caller request and adapter event list were never mutated
        assert len(orig_messages) == 1
        assert "injected" not in orig_context
        assert len(shared_events) == 3
        # Audit log bounded to max_audit_entries=2
        assert len(gateway.audit_log) == 2

    @pytest.mark.asyncio
    async def test_stream_validates_request_and_narrows_exceptions(self) -> None:
        gateway = AgentModelGateway(adapter=_MutatingAdapter([Completed()]))
        msgs = [{"role": "user", "content": "hi"}]
        # The GatewayRequest contract rejects these at construction; stream()
        # still rejects requests that bypassed it.
        for field, bad in (
            ("profile", ""),
            ("max_tokens", 0),
            ("temperature", float("nan")),
        ):
            with pytest.raises(ValueError, match=field):
                GatewayRequest(**{"profile": "lead", "messages": msgs, field: bad})
            unvalidated = GatewayRequest(profile="lead", messages=msgs)
            object.__setattr__(unvalidated, field, bad)
            with pytest.raises(ValueError, match=f"request.{field}"):
                await gateway.stream(unvalidated)

        # Expected transport error is retried and returned as GatewayError
        http_adapter = _ErrorAdapter(httpx.ConnectError("network down"))
        gw_http = AgentModelGateway(adapter=http_adapter, max_retries=1)
        events = await gw_http.stream(GatewayRequest(profile="lead", messages=msgs))
        assert http_adapter.calls == 2
        assert len(events) == 1
        assert isinstance(events[0], GatewayError)
        assert "network down" in events[0].message

        # Programming errors (e.g. ZeroDivisionError) are NOT silently swallowed
        bug_adapter = _ErrorAdapter(ZeroDivisionError("internal bug"))
        gw_bug = AgentModelGateway(adapter=bug_adapter, max_retries=1)
        with pytest.raises(ZeroDivisionError, match="internal bug"):
            await gw_bug.stream(GatewayRequest(profile="lead", messages=msgs))


# ── input_service.py ──────────────────────────────────────────────────────────


class TestInputServiceHardening:
    @pytest.mark.asyncio
    async def test_untrusted_structured_output_sanitization_and_defensive_copy(
        self,
    ) -> None:
        collector = InputCollector()
        existing_algs = ["tide"]
        confirmed = (
            InputCard(field="algorithm_ids", value=existing_algs, status="confirmed"),
        )
        # The StructuredOutput contract owns non-finite rejection; the collector
        # still drops non-finite values from outputs built without validation.
        with pytest.raises(ValueError, match="non-finite"):
            StructuredOutput(value={"bad_float": float("nan")})
        unvalidated = StructuredOutput(value={})
        object.__setattr__(
            unvalidated,
            "value",
            {
                "": "blank-key",
                "x" * 200: "too-long-key",
                "bad_float": float("nan"),
                "kpi_ids": ["rmse"],
            },
        )
        events: list[GatewayEvent] = [unvalidated]
        result = await collector.collect(
            message="Please run optimization",
            confirmed_cards=confirmed,
            authorized_context=ResolvedContext(environment={"id": 5}),
            gateway_events=events,
        )
        by_field = {c.field: c for c in result.cards}
        assert by_field["service"].value == "optimisation"
        assert by_field["service"].status == "confirmed"
        assert by_field["environment_id"].value == 5
        assert by_field["environment_id"].label == ""
        assert by_field["kpi_ids"].status == "proposed"
        assert "" not in by_field
        assert "bad_float" not in by_field

        # Proposed kpi_ids does NOT mark plan_ready
        assert result.plan_ready is False
        # Mutating returned card does not mutate original confirmed card list
        by_field["algorithm_ids"].value.append("nhits")
        assert existing_algs == ["tide"]

    @pytest.mark.asyncio
    async def test_ambiguous_service_message_is_not_guessed(self) -> None:
        collector = InputCollector()
        result = await collector.collect(
            message="Should we run forecasting or optimisation?",
            confirmed_cards=(),
            authorized_context=ResolvedContext(),
        )
        assert not any(c.field == "service" for c in result.cards)
        assert result.questions == [
            "Should I run a forecasting or optimisation experiment?"
        ]

    def test_collector_result_defensive_copy(self) -> None:
        cards = [InputCard(field="service", value="forecasting", status="confirmed")]
        questions = ["Q1"]
        res = CollectorResult(cards=cards, questions=questions, plan_ready=False)
        cards.clear()
        questions.clear()
        assert len(res.cards) == 1
        assert res.questions == ["Q1"]


# ── orchestrator.py ───────────────────────────────────────────────────────────


class TestOrchestratorHardening:
    @pytest.mark.asyncio
    async def test_execute_tool_blocks_reserved_tenant_kwargs(self) -> None:
        db = AsyncMock()
        tool_call = ToolCallProposed(
            call_id="call-spoof",
            name="run_experiment",
            arguments={
                "created_by": 999,
                "workspace_id": 999,
                "service": "forecasting",
            },
        )
        with (
            patch(
                "app.services.experiment_command_service.create_and_enqueue",
                new_callable=AsyncMock,
            ) as mock_create,
            patch.object(
                orchestrator, "append_event", new_callable=AsyncMock
            ) as mock_append,
        ):
            await _execute_tool(
                db, tool_call, run_id=1, conversation_id=2, user_id=3, workspace_id=4
            )
            mock_create.assert_not_awaited()
            exec_events = [
                c.args[4]
                for c in mock_append.call_args_list
                if c.args[3] == "tool_exec"
            ]
            assert len(exec_events) == 1
            assert exec_events[0]["success"] is False
            assert exec_events[0]["error_code"] == "ValueError"

    @pytest.mark.asyncio
    async def test_execute_tool_enforces_workspace_on_explanation_artifact(
        self,
    ) -> None:
        db = AsyncMock()
        foreign_artifact = SimpleNamespace(
            id=11,
            workspace_id=999,
            status=ExplanationArtifactStatus.READY,
        )
        tool_call = ToolCallProposed(
            call_id="call-art",
            name="get_explanation_artifact",
            arguments={"artifact_id": 11},
        )
        with (
            patch(
                "app.repositories.explanation_artifact_repository.get_artifact",
                new_callable=AsyncMock,
                return_value=foreign_artifact,
            ),
            patch.object(
                orchestrator, "append_event", new_callable=AsyncMock
            ) as mock_append,
        ):
            await _execute_tool(
                db, tool_call, run_id=1, conversation_id=2, user_id=3, workspace_id=4
            )
            exec_events = [
                c.args[4]
                for c in mock_append.call_args_list
                if c.args[3] == "tool_exec"
            ]
            assert len(exec_events) == 1
            assert exec_events[0]["success"] is True
            assert exec_events[0]["result"]["found"] is False
            assert exec_events[0]["result"]["status"] is None

    @pytest.mark.asyncio
    async def test_execute_tool_rejects_bool_artifact_id_and_handles_unimplemented(
        self,
    ) -> None:
        db = AsyncMock()
        with patch.object(
            orchestrator, "append_event", new_callable=AsyncMock
        ) as mock_append:
            await _execute_tool(
                db,
                ToolCallProposed(
                    call_id="c-bool",
                    name="get_explanation_artifact",
                    arguments={"artifact_id": True},
                ),
                run_id=1,
                conversation_id=2,
                user_id=3,
                workspace_id=4,
            )
            await _execute_tool(
                db,
                ToolCallProposed(
                    call_id="c-unimpl",
                    name="get_evidence_block",
                    arguments={"artifact_id": 1, "block_id": "b1"},
                ),
                run_id=1,
                conversation_id=2,
                user_id=3,
                workspace_id=4,
            )
            exec_events = [
                c.args[4]
                for c in mock_append.call_args_list
                if c.args[3] == "tool_exec"
            ]
            assert len(exec_events) == 2
            assert exec_events[0]["error_code"] == "ValueError"
            assert exec_events[1]["error_code"] == "NotImplementedError"

    @pytest.mark.asyncio
    async def test_execute_lead_run_records_gateway_error_and_validates_ids(
        self,
    ) -> None:
        db = AsyncMock()
        gateway = AgentModelGateway(
            adapter=_ErrorAdapter(ConnectionError("upstream down")), max_retries=0
        )
        with pytest.raises(ValueError, match="run_id"):
            await execute_lead_run(db, 0, 1, gateway, {}, user_id=1, workspace_id=1)

        running_run = SimpleNamespace(id=1, status=AgentRunState.RUNNING)
        with (
            patch.object(
                orchestrator,
                "get_run",
                new_callable=AsyncMock,
                return_value=running_run,
            ),
            patch.object(
                orchestrator, "append_event", new_callable=AsyncMock
            ) as mock_append,
        ):
            await execute_lead_run(
                db,
                run_id=1,
                conversation_id=2,
                gateway=gateway,
                plan_payload={"objective": "Test"},
                user_id=3,
                workspace_id=4,
            )
            error_events = [
                c.args[4] for c in mock_append.call_args_list if c.args[3] == "error"
            ]
            assert len(error_events) == 1
            assert error_events[0]["message"] == "Model gateway error"


# ── session_audit_service.py ──────────────────────────────────────────────────


def _make_audit_request(
    seq: int = 1, extra_data: dict[str, Any] | None = None
) -> AppendEntriesRequest:
    entry: dict[str, Any] = {
        "type": "message",
        "id": f"sess:{seq}",
        "parentId": None,
        "timestamp": "2026-10-28T09:00:01Z",
        "message": {"role": "user", "content": "hello"},
    }
    if extra_data is not None:
        entry["extra"] = extra_data
    return AppendEntriesRequest(entries=[SessionEntryIn(seq=seq, entry=entry)])


class TestSessionAuditServiceHardening:
    @pytest.mark.asyncio
    async def test_input_and_bounds_validation(self) -> None:
        svc = SessionAuditService(AsyncMock())
        req = _make_audit_request()

        with pytest.raises(ValueError, match="user_id"):
            await svc.append(0, "s1", req, from_server=False)
        with pytest.raises(ValueError, match="session_id"):
            await svc.append(1, "   ", req, from_server=False)
        with pytest.raises(ValueError, match="session_id"):
            await svc.append(1, "bad\x00id", req, from_server=False)
        with pytest.raises(ValueError, match="session_id"):
            await svc.append(1, "a" * 129, req, from_server=False)
        with pytest.raises(ValueError, match="after_seq"):
            await svc.list_entries(1, "s1", after_seq=-1, limit=10)
        with pytest.raises(ValueError, match="limit"):
            await svc.list_entries(
                1, "s1", after_seq=0, limit=MAX_LIST_ENTRIES_LIMIT + 1
            )
        with pytest.raises(ValueError, match="limit"):
            await svc.list_sessions(1, limit=MAX_LIST_SESSIONS_LIMIT + 1)

    @pytest.mark.asyncio
    async def test_append_rejects_non_finite_and_deep_copies_payload(self) -> None:
        svc = SessionAuditService(AsyncMock())
        bad_entry = SessionEntryIn.model_construct(
            seq=1,
            entry={
                "type": "message",
                "id": "e1",
                "parentId": None,
                "timestamp": "2026-10-28T09:00:01Z",
                "metric": float("nan"),
            },
        )
        bad_req = AppendEntriesRequest.model_construct(entries=[bad_entry])
        with pytest.raises(ValueError, match="Non-finite"):
            await svc.append(1, "s1", bad_req, from_server=False)

        req = _make_audit_request(extra_data={"nested": [1, 2]})
        captured_rows: list[session_repo.EntryRow] = []

        async def _fake_append(
            db: Any,
            user_id: int,
            session_id: str,
            rows: Any,
            origin: str,
        ) -> session_repo.AppendResult:
            captured_rows.extend(rows)
            return session_repo.AppendResult(accepted=1, duplicates=0, divergent=[2])

        with (
            patch.object(session_repo, "append_entries", side_effect=_fake_append),
            patch.object(
                session_repo,
                "get_last_seq",
                new_callable=AsyncMock,
                return_value=2,
            ),
        ):
            resp = await svc.append(1, "s1", req, from_server=True)
            req.entries[0].entry["extra"]["nested"].append(999)
            assert captured_rows[0].payload["extra"]["nested"] == [1, 2]
            assert resp.divergent == [2]
            assert resp.last_seq == 2

    @pytest.mark.asyncio
    async def test_list_sessions_short_circuits_and_list_entries_deep_copies(
        self,
    ) -> None:
        svc = SessionAuditService(AsyncMock())
        with (
            patch.object(
                session_repo,
                "list_stats",
                new_callable=AsyncMock,
                return_value=[],
            ),
            patch.object(
                session_repo,
                "get_last_outcomes",
                new_callable=AsyncMock,
            ) as mock_outcomes,
        ):
            assert await svc.list_sessions(1, limit=10) == []
            mock_outcomes.assert_not_awaited()

        stored_payload: dict[str, Any] = {"type": "message", "nested": {"k": "v"}}
        fake_row = SimpleNamespace(
            seq=1,
            kind="message",
            custom_type=None,
            entry_ts=datetime(2026, 10, 28, 9, 0, tzinfo=UTC),
            origin="client",
            payload=stored_payload,
        )
        with patch.object(
            session_repo,
            "list_entries",
            new_callable=AsyncMock,
            return_value=[fake_row],
        ):
            entries = await svc.list_entries(1, "s1", after_seq=0, limit=10)
            entries[0].entry["nested"]["k"] = "mutated"
            assert stored_payload["nested"]["k"] == "v"

        with (
            patch.object(
                session_repo,
                "get_stats",
                new_callable=AsyncMock,
                return_value=None,
            ),
        ):
            with pytest.raises(SessionNotFoundError):
                await svc.get_summary(1, "missing-session")


# ── conversation_service.py ───────────────────────────────────────────────────


class TestConversationServiceHardening:
    @pytest.mark.asyncio
    async def test_lookup_bounds_and_title_validation(self) -> None:
        svc = ConversationService(AsyncMock())
        assert await svc.get_conversation(0, user_id=1, workspace_id=1) is None
        assert await svc.delete_conversation(-1, user_id=1, workspace_id=1) is False
        assert await svc.get_history(0, user_id=1, workspace_id=1) is None

        with pytest.raises(ValueError, match="limit"):
            await svc.list_conversations(user_id=1, workspace_id=1, limit=201)
        with pytest.raises(ValueError, match="blank"):
            await svc.update_conversation(
                1,
                user_id=1,
                workspace_id=1,
                payload=ConversationUpdate(title="   "),
            )

        now = datetime.now(UTC)
        fake_conv = SimpleNamespace(
            id=1,
            workspace_id=2,
            owner_id=3,
            title="New conversation",
            state=AgentConversationState.COLLECTING,
            created_at=now,
            updated_at=now,
        )
        with patch.object(
            conversation_service,
            "create_conversation",
            new_callable=AsyncMock,
            return_value=fake_conv,
        ) as mock_create:
            # ConversationCreate owns blank-title rejection; the service still
            # falls back to the default for unvalidated payloads.
            with pytest.raises(ValueError, match="blank"):
                ConversationCreate(title="   ")
            resp = await svc.create_conversation(
                user_id=3,
                workspace_id=2,
                payload=ConversationCreate.model_construct(title="   "),
            )
            assert resp.title == "New conversation"
            assert mock_create.call_args.args[3] == "New conversation"

    @pytest.mark.asyncio
    async def test_send_message_rejects_cross_workspace_and_sanitizes_reasoning(
        self,
    ) -> None:
        svc = ConversationService(AsyncMock())
        with pytest.raises(ValueError, match="empty"):
            await svc.send_message(1, "   ", user_id=1, workspace_id=1)

        with pytest.raises(ValueError, match="Context workspace"):
            await svc.send_message(
                1,
                "Run forecasting",
                user_id=1,
                workspace_id=10,
                context=ResolvedContext(workspace_id=99),
            )

        now = datetime.now(UTC)
        archived_conv = SimpleNamespace(
            id=1,
            workspace_id=10,
            owner_id=1,
            title="Archived",
            state=AgentConversationState.ARCHIVED,
            created_at=now,
            updated_at=now,
        )
        with patch.object(
            conversation_service,
            "get_conversation",
            new_callable=AsyncMock,
            return_value=archived_conv,
        ):
            with pytest.raises(ValueError, match="archived"):
                await svc.send_message(1, "hello", user_id=1, workspace_id=10)

        active_conv = SimpleNamespace(
            id=1,
            workspace_id=10,
            owner_id=1,
            title="Active",
            state=AgentConversationState.COLLECTING,
            created_at=now,
            updated_at=now,
        )
        with (
            patch.object(
                conversation_service,
                "get_conversation",
                new_callable=AsyncMock,
                return_value=active_conv,
            ),
            patch.object(
                conversation_service, "append_message", new_callable=AsyncMock
            ) as mock_append,
            patch.object(
                conversation_service,
                "list_inputs",
                new_callable=AsyncMock,
                return_value=[],
            ),
            patch.object(conversation_service, "upsert_input", new_callable=AsyncMock),
            patch.object(
                conversation_service,
                "list_messages",
                new_callable=AsyncMock,
                return_value=[],
            ),
            patch.object(
                conversation_service,
                "get_current_plan",
                new_callable=AsyncMock,
                return_value=None,
            ),
        ):
            # ReasoningSummary owns non-finite duration rejection; send_message
            # still drops a non-finite duration from unvalidated events.
            with pytest.raises(ValueError, match="finite"):
                ReasoningSummary(summary="Valid step", duration_s=float("nan"))
            unvalidated = ReasoningSummary(summary="Valid step", duration_s=1.5)
            object.__setattr__(unvalidated, "duration_s", float("nan"))
            turn = await svc.send_message(
                1,
                "Run forecasting",
                user_id=1,
                workspace_id=10,
                context=ResolvedContext(workspace_id=10),
                gateway_events=[unvalidated],
            )
            assert isinstance(turn, ConversationTurn)
            assistant_call = mock_append.call_args_list[-1]
            assert assistant_call.kwargs["reasoning_summary"] == "Valid step"
            assert assistant_call.kwargs["reasoning_duration_s"] is None

    @pytest.mark.asyncio
    async def test_approve_plan_concurrent_integrity_error_is_idempotent(self) -> None:
        now = datetime.now(UTC)
        db = AsyncMock()
        db.commit = AsyncMock(
            side_effect=[
                IntegrityError("INSERT", {}, Exception("duplicate key")),
            ]
        )
        db.rollback = AsyncMock()
        db.refresh = AsyncMock()

        conv = SimpleNamespace(
            id=1,
            workspace_id=10,
            owner_id=2,
            title="T",
            state=AgentConversationState.RUNNING,
            created_at=now,
            updated_at=now,
        )
        plan = SimpleNamespace(
            id=5,
            conversation_id=1,
            version=1,
            content_hash="abc123",
            payload={"service": "forecasting"},
            state=AgentPlanState.PROPOSED,
            approved_by=None,
            approved_at=None,
            created_at=now,
        )
        approved_plan = SimpleNamespace(
            id=5,
            conversation_id=1,
            version=1,
            content_hash="abc123",
            payload={"service": "forecasting"},
            state=AgentPlanState.APPROVED,
            approved_by=2,
            approved_at=now,
            created_at=now,
        )
        existing_run = SimpleNamespace(
            id=99,
            plan_id=5,
            status=AgentRunState.QUEUED,
            idempotency_key="plan-5-abc123",
            cancellation_requested_at=None,
            finished_at=None,
            running_children=0,
            created_at=now,
        )

        svc = ConversationService(db)
        with (
            patch.object(
                conversation_service,
                "get_conversation",
                new_callable=AsyncMock,
                return_value=conv,
            ),
            patch.object(
                conversation_service,
                "get_plan_by_id",
                new_callable=AsyncMock,
                side_effect=[plan, approved_plan],
            ),
            patch.object(
                conversation_service,
                "get_current_plan",
                new_callable=AsyncMock,
                return_value=plan,
            ),
            patch.object(
                conversation_service,
                "repo_approve_plan",
                new_callable=AsyncMock,
                return_value=approved_plan,
            ),
            patch.object(
                conversation_service,
                "get_run_by_idempotency",
                new_callable=AsyncMock,
                side_effect=[None, existing_run],
            ),
            patch.object(
                conversation_service,
                "create_run",
                new_callable=AsyncMock,
                return_value=existing_run,
            ),
            patch(
                "app.services.agent.conversation_service.run_lead_agent.delay"
            ) as mock_delay,
        ):
            resp = await svc.approve_plan(
                conversation_id=1,
                plan_id=5,
                user_id=2,
                workspace_id=10,
                plan_version=1,
                plan_hash="abc123",
            )
            assert resp.run.id == 99
            db.rollback.assert_awaited_once()
            mock_delay.assert_not_called()

    @pytest.mark.asyncio
    async def test_approve_plan_hash_conflict_and_broker_failure_resilience(
        self,
    ) -> None:
        now = datetime.now(UTC)
        db = AsyncMock()
        db.commit = AsyncMock(
            side_effect=[
                None,
                OperationalError("COMMIT", {}, Exception("db blip")),
            ]
        )
        conv = SimpleNamespace(
            id=1,
            workspace_id=10,
            owner_id=2,
            title="T",
            state=AgentConversationState.COLLECTING,
            created_at=now,
            updated_at=now,
        )
        plan = SimpleNamespace(
            id=5,
            conversation_id=1,
            version=1,
            content_hash="expected-hash",
            payload={"service": "forecasting"},
            state=AgentPlanState.PROPOSED,
            approved_by=None,
            approved_at=None,
            created_at=now,
        )
        run = MagicMock(
            id=42,
            plan_id=5,
            status=AgentRunState.QUEUED,
            idempotency_key="plan-5-expected-hash",
            celery_task_id=None,
            error_summary=None,
        )

        svc = ConversationService(db)
        with (
            patch.object(
                conversation_service,
                "get_conversation",
                new_callable=AsyncMock,
                return_value=conv,
            ),
            patch.object(
                conversation_service,
                "get_plan_by_id",
                new_callable=AsyncMock,
                return_value=plan,
            ),
            patch.object(
                conversation_service,
                "get_current_plan",
                new_callable=AsyncMock,
                return_value=plan,
            ),
        ):
            with pytest.raises(PlanConflictError):
                await svc.approve_plan(1, 5, 2, 10, 1, "wrong-hash")

        with (
            patch.object(
                conversation_service,
                "get_conversation",
                new_callable=AsyncMock,
                return_value=conv,
            ),
            patch.object(
                conversation_service,
                "get_plan_by_id",
                new_callable=AsyncMock,
                return_value=plan,
            ),
            patch.object(
                conversation_service,
                "get_current_plan",
                new_callable=AsyncMock,
                return_value=plan,
            ),
            patch.object(
                conversation_service,
                "repo_approve_plan",
                new_callable=AsyncMock,
                return_value=plan,
            ),
            patch.object(
                conversation_service,
                "get_run_by_idempotency",
                new_callable=AsyncMock,
                return_value=None,
            ),
            patch.object(
                conversation_service,
                "create_run",
                new_callable=AsyncMock,
                return_value=run,
            ),
            patch(
                "app.services.agent.conversation_service.run_lead_agent.delay",
                side_effect=ConnectionError("redis down"),
            ),
        ):
            with pytest.raises(RuntimeError, match="Failed to enqueue agent run"):
                await svc.approve_plan(1, 5, 2, 10, 1, "expected-hash")
            assert run.status == AgentRunState.FAILED
            assert conv.state == AgentConversationState.FAILED

    @pytest.mark.asyncio
    async def test_cancel_run_rejects_non_positive_ids(self) -> None:
        svc = ConversationService(AsyncMock())
        with pytest.raises(LookupError):
            await svc.cancel_run(0, 1, user_id=1, workspace_id=1)
        with pytest.raises(LookupError):
            await svc.cancel_run(1, -2, user_id=1, workspace_id=1)
