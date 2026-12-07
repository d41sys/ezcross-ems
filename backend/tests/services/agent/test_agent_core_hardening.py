"""Hardening tests for core backend agent modules (Issue #301).

Covers security, concurrency, immutability, validation, and error-isolation edge
cases across:
- app.services.agent.contracts
- app.services.agent.state
- app.services.agent.tool_registry
- app.services.agent.ws_ticket
- app.services.agent.run_cancellation
"""

from __future__ import annotations

import asyncio
import json
import math
from dataclasses import dataclass
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from app.models.enums import (
    AgentConversationState,
    AgentRunState,
    ExperimentStatus,
    SpecialistTaskState,
)
from app.services.agent import run_cancellation, ws_ticket
from app.services.agent.contracts import (
    MAX_TEMPERATURE,
    VALID_AGENT_PROFILES,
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
from app.services.agent.state import (
    CONVERSATION_STATE_FOR_RUN,
    TERMINAL_PLAN_STATES,
    TERMINAL_RUN_STATES,
    TERMINAL_SPECIALIST_STATES,
    VALID_PLAN_TRANSITIONS,
    VALID_RUN_TRANSITIONS,
    VALID_SPECIALIST_TRANSITIONS,
    assert_plan_transition,
    assert_run_transition,
    assert_specialist_transition,
)
from app.services.agent.tool_registry import (
    PROFILE_TOOL_POLICY,
    TOOL_DEFINITIONS,
    ToolDefinition,
    ToolRegistry,
    get_tool_definition,
    is_tool_allowed,
    validate_tool_arguments,
)

# ── Helpers for deterministic ws_ticket & run_cancellation tests ─────────────


class FakeRedis:
    """In-memory async Redis double with atomic single-use GETDEL semantics."""

    def __init__(self) -> None:
        self.store: dict[str, str] = {}
        self.ttls: dict[str, int] = {}
        self.counts: dict[str, int] = {}
        self.getdel_calls: list[str] = []
        self.set_calls: list[tuple[str, int | None, bool]] = []
        self.expire_calls: list[tuple[str, int]] = []
        self.fail_nx_attempts: int = 0

    async def set(
        self,
        key: str,
        value: str,
        *,
        ex: int | None = None,
        nx: bool = False,
    ) -> bool:
        self.set_calls.append((key, ex, nx))
        if nx and self.fail_nx_attempts > 0:
            self.fail_nx_attempts -= 1
            return False
        if nx and key in self.store:
            return False
        self.store[key] = value
        if ex is not None:
            self.ttls[key] = ex
        return True

    async def getdel(self, key: str) -> str | None:
        self.getdel_calls.append(key)
        return self.store.pop(key, None)

    async def incr(self, key: str) -> int:
        val = self.counts.get(key, 0) + 1
        self.counts[key] = val
        return val

    async def ttl(self, key: str) -> int:
        return self.ttls.get(key, -1)

    async def expire(self, key: str, seconds: int) -> bool:
        self.expire_calls.append((key, seconds))
        self.ttls[key] = seconds
        return True


class _FakeResult:
    def __init__(
        self,
        *,
        scalar_one_val: Any = None,
        scalar_one_or_none_val: Any = None,
        scalars_list: list[Any] | None = None,
    ) -> None:
        self._scalar_one_val = scalar_one_val
        self._scalar_one_or_none_val = scalar_one_or_none_val
        self._scalars_list = scalars_list if scalars_list is not None else []

    def scalar_one(self) -> Any:
        return self._scalar_one_val

    def scalar_one_or_none(self) -> Any:
        return self._scalar_one_or_none_val

    def scalars(self) -> list[Any]:
        return list(self._scalars_list)


class FakeAsyncSession:
    """Deterministic AsyncSession double recording SQL, refreshes, and commits."""

    def __init__(self, results: list[_FakeResult] | None = None) -> None:
        self._results: list[_FakeResult] = list(results or [])
        self.executed_sql: list[str] = []
        self.refreshes: list[tuple[object, bool]] = []
        self.commits: int = 0

    async def refresh(self, instance: object, *, with_for_update: bool = False) -> None:
        self.refreshes.append((instance, with_for_update))

    async def execute(self, statement: Any) -> _FakeResult:
        self.executed_sql.append(str(statement))
        if not self._results:
            raise AssertionError(f"Unexpected DB execute: {statement}")
        return self._results.pop(0)

    async def commit(self) -> None:
        self.commits += 1


@dataclass
class _FakeRun:
    id: int = 10
    plan_id: int = 20
    status: Any = AgentRunState.QUEUED
    celery_task_id: str | None = "celery-task-10"
    cancellation_requested_at: datetime | None = None
    finished_at: datetime | None = None


@dataclass
class _FakeConversation:
    id: int = 5
    state: Any = AgentConversationState.RUNNING


@dataclass
class _FakeSpecialist:
    id: int
    status: Any = SpecialistTaskState.RUNNING
    finished_at: datetime | None = None


@dataclass
class _FakeExperiment:
    id: int
    status: Any = ExperimentStatus.QUEUED
    task_id: str | None = "exp-task-1"
    completed_at: datetime | None = None


# ── 1. contracts.py hardening tests ──────────────────────────────────────────


class TestContractsHardening:
    def test_message_delta_accepts_empty_and_whitespace_and_rejects_non_str(
        self,
    ) -> None:
        assert MessageDelta(text="").text == ""
        assert MessageDelta(text="   ").text == "   "
        assert MessageDelta(text="hello").text == "hello"
        with pytest.raises(TypeError, match="text must be a str"):
            MessageDelta(text=123)  # type: ignore[arg-type]

    def test_structured_output_validates_and_isolates_mutations(self) -> None:
        raw: dict[str, Any] = {"nested": {"items": [1, 2.5]}}
        event = StructuredOutput(value=raw)
        raw["nested"]["items"].append(999)
        assert event.value == {"nested": {"items": [1, 2.5]}}

        with pytest.raises(TypeError, match="value must be a dict"):
            StructuredOutput(value=["not", "a", "dict"])  # type: ignore[arg-type]
        with pytest.raises(TypeError, match="keys must be str"):
            StructuredOutput(value={1: "a"})  # type: ignore[dict-item]
        for bad_float in (math.nan, math.inf, -math.inf):
            with pytest.raises(ValueError, match="non-finite float"):
                StructuredOutput(value={"nested": [bad_float]})

    def test_tool_call_proposed_validation_and_copy_isolation(self) -> None:
        args: dict[str, Any] = {"algorithm_ids": ["tide"]}
        tc = ToolCallProposed(call_id="c1", name="run_experiment", arguments=args)
        args["algorithm_ids"].append("injected")
        assert tc.arguments == {"algorithm_ids": ["tide"]}

        with pytest.raises(ValueError, match="call_id must be a non-empty string"):
            ToolCallProposed(call_id="   ", name="run_experiment", arguments={})
        with pytest.raises(ValueError, match="control characters"):
            ToolCallProposed(call_id="c1\n", name="run_experiment", arguments={})
        with pytest.raises(ValueError, match="name must be a non-empty string"):
            ToolCallProposed(call_id="c1", name="", arguments={})
        with pytest.raises(ValueError, match="control characters"):
            ToolCallProposed(call_id="c1", name="run\x00exp", arguments={})
        with pytest.raises(TypeError, match="arguments must be a dict"):
            ToolCallProposed(
                call_id="c1",
                name="run_experiment",
                arguments=[],  # type: ignore[arg-type]
            )
        with pytest.raises(ValueError, match="non-finite float"):
            ToolCallProposed(
                call_id="c1", name="run_experiment", arguments={"x": float("nan")}
            )

    def test_usage_validation_and_total_tokens(self) -> None:
        u = Usage(input_tokens=0, output_tokens=15)
        assert u.total_tokens == 15

        with pytest.raises(ValueError, match="input_tokens must be >= 0"):
            Usage(input_tokens=-1, output_tokens=0)
        with pytest.raises(ValueError, match="output_tokens must be >= 0"):
            Usage(input_tokens=0, output_tokens=-5)
        with pytest.raises(TypeError, match="input_tokens must be an int"):
            Usage(input_tokens=True, output_tokens=1)
        with pytest.raises(TypeError, match="output_tokens must be an int"):
            Usage(input_tokens=1, output_tokens=1.5)  # type: ignore[arg-type]

    def test_completed_validation(self) -> None:
        assert Completed().provider_request_id is None
        assert Completed(provider_request_id="req-1").provider_request_id == "req-1"
        with pytest.raises(ValueError, match="provider_request_id"):
            Completed(provider_request_id="   ")
        with pytest.raises(ValueError, match="control characters"):
            Completed(provider_request_id="req\r\n1")
        with pytest.raises(TypeError, match="provider_request_id"):
            Completed(provider_request_id=42)  # type: ignore[arg-type]

    def test_reasoning_summary_validation(self) -> None:
        rs = ReasoningSummary(summary="Checked constraints.", duration_s=0)
        assert rs.duration_s == 0.0
        assert isinstance(rs.duration_s, float)
        assert ReasoningSummary(summary="Done").duration_s is None

        with pytest.raises(ValueError, match="summary must be a non-empty string"):
            ReasoningSummary(summary="   ")
        with pytest.raises(ValueError, match="duration_s must be >= 0.0"):
            ReasoningSummary(summary="ok", duration_s=-0.1)
        for bad in (math.nan, math.inf, -math.inf, 10**400, -(10**400)):
            with pytest.raises(ValueError, match="duration_s must be finite"):
                ReasoningSummary(summary="ok", duration_s=bad)
        with pytest.raises(TypeError, match="duration_s must be a number"):
            ReasoningSummary(summary="ok", duration_s=True)

    def test_gateway_error_validation(self) -> None:
        err = GatewayError(message="upstream timeout")
        assert err.code == "gateway_error"
        assert err.retryable is False

        with pytest.raises(ValueError, match="message must be a non-empty string"):
            GatewayError(message="  ")
        with pytest.raises(ValueError, match="code must be a non-empty string"):
            GatewayError(message="err", code="")
        with pytest.raises(ValueError, match="control characters"):
            GatewayError(message="err", code="bad\ncode")
        with pytest.raises(TypeError, match="retryable must be a bool"):
            GatewayError(
                message="err",
                retryable="false",  # type: ignore[arg-type]
            )

    def test_gateway_request_validation_and_isolation(self) -> None:
        messages = [{"role": "user", "content": "run forecast"}]
        context: dict[str, Any] = {"tags": ["a"]}
        tools: list[dict[str, Any]] = [{"name": "run_experiment"}]
        schema: dict[str, Any] = {"type": "object", "properties": {}}

        req = GatewayRequest(
            profile="lead",
            messages=messages,
            context=context,
            tools=tools,
            response_schema=schema,
            max_tokens=512,
            temperature=1,
            idempotency_key="idem-1",
        )
        assert isinstance(req.temperature, float)
        assert req.temperature == 1.0
        assert set(VALID_AGENT_PROFILES) == {
            "planner",
            "lead",
            "specialist",
            "evidence_summarizer",
        }

        # External mutations must not affect the frozen request.
        messages[0]["content"] = "mutated"
        context["tags"].append("mutated")
        tools[0]["name"] = "mutated"
        schema["extra"] = True
        assert req.messages == [{"role": "user", "content": "run forecast"}]
        assert req.context == {"tags": ["a"]}
        assert req.tools == [{"name": "run_experiment"}]
        assert req.response_schema == {"type": "object", "properties": {}}

    def test_gateway_request_rejects_invalid_fields(self) -> None:
        valid_msgs = [{"role": "user", "content": "hi"}]

        with pytest.raises(ValueError, match="Unknown agent profile"):
            GatewayRequest(profile="admin", messages=valid_msgs)
        with pytest.raises(ValueError, match="profile must be a non-empty"):
            GatewayRequest(profile=" ", messages=valid_msgs)
        with pytest.raises(ValueError, match="messages must be a non-empty list"):
            GatewayRequest(profile="lead", messages=[])
        with pytest.raises(TypeError, match=r"messages\[0\] must be a dict"):
            GatewayRequest(
                profile="lead",
                messages=["bad"],  # type: ignore[list-item]
            )
        with pytest.raises(ValueError, match="must contain 'role' and 'content'"):
            GatewayRequest(profile="lead", messages=[{"role": "user"}])
        with pytest.raises(ValueError, match=r"messages\[0\]\.role"):
            GatewayRequest(profile="lead", messages=[{"role": " ", "content": "x"}])
        with pytest.raises(TypeError, match=r"messages\[0\]\.content must be a str"):
            GatewayRequest(
                profile="lead",
                messages=[{"role": "user", "content": 123}],  # type: ignore[dict-item]
            )
        with pytest.raises(TypeError, match="str keys and str values"):
            GatewayRequest(
                profile="lead",
                messages=[{"role": "user", "content": "x", "extra": 5}],  # type: ignore[dict-item]
            )
        with pytest.raises(TypeError, match="tools must be a list or None"):
            GatewayRequest(
                profile="lead",
                messages=valid_msgs,
                tools="bad",  # type: ignore[arg-type]
            )
        with pytest.raises(ValueError, match="non-finite float"):
            GatewayRequest(
                profile="lead",
                messages=valid_msgs,
                response_schema={"threshold": math.inf},
            )
        with pytest.raises(ValueError, match="max_tokens must be >= 1"):
            GatewayRequest(profile="lead", messages=valid_msgs, max_tokens=0)
        with pytest.raises(TypeError, match="max_tokens must be an int"):
            GatewayRequest(profile="lead", messages=valid_msgs, max_tokens=True)
        with pytest.raises(ValueError, match="temperature must be >= 0.0"):
            GatewayRequest(profile="lead", messages=valid_msgs, temperature=-0.1)
        with pytest.raises(
            ValueError, match=f"temperature must be <= {MAX_TEMPERATURE}"
        ):
            GatewayRequest(profile="lead", messages=valid_msgs, temperature=2.5)
        for bad_temp in (math.nan, 10**400, -(10**400)):
            with pytest.raises(ValueError, match="temperature must be finite"):
                GatewayRequest(
                    profile="lead", messages=valid_msgs, temperature=bad_temp
                )
        with pytest.raises(TypeError, match="idempotency_key must be a str"):
            GatewayRequest(
                profile="lead",
                messages=valid_msgs,
                idempotency_key=123,  # type: ignore[arg-type]
            )
        with pytest.raises(ValueError, match="whitespace-only"):
            GatewayRequest(profile="lead", messages=valid_msgs, idempotency_key="   ")
        with pytest.raises(ValueError, match="control characters"):
            GatewayRequest(
                profile="lead", messages=valid_msgs, idempotency_key="key\n1"
            )

    @pytest.mark.asyncio
    async def test_agent_model_adapter_abc(self) -> None:
        with pytest.raises(TypeError):
            AgentModelAdapter()  # type: ignore[abstract]

        class _ConcreteAdapter(AgentModelAdapter):
            async def stream(self, request: GatewayRequest) -> list[GatewayEvent]:
                return [Completed(provider_request_id=request.idempotency_key or None)]

        adapter = _ConcreteAdapter()
        events = await adapter.stream(
            GatewayRequest(
                profile="planner",
                messages=[{"role": "user", "content": "hi"}],
                idempotency_key="req-42",
            )
        )
        assert events == [Completed(provider_request_id="req-42")]


# ── 2. state.py hardening tests ──────────────────────────────────────────────


class TestStateHardening:
    def test_conversation_state_map_is_immutable(self) -> None:
        assert CONVERSATION_STATE_FOR_RUN[AgentRunState.COMPLETED] == (
            AgentConversationState.COMPLETED
        )
        with pytest.raises(TypeError):
            CONVERSATION_STATE_FOR_RUN[AgentRunState.QUEUED] = (  # type: ignore[index]
                AgentConversationState.RUNNING
            )

    def test_terminal_states_have_no_outgoing_edges(self) -> None:
        assert all(src not in TERMINAL_PLAN_STATES for src, _ in VALID_PLAN_TRANSITIONS)
        assert all(src not in TERMINAL_RUN_STATES for src, _ in VALID_RUN_TRANSITIONS)
        assert all(
            src not in TERMINAL_SPECIALIST_STATES
            for src, _ in VALID_SPECIALIST_TRANSITIONS
        )

    def test_same_state_never_bypasses_invalid_or_cross_enum_values(self) -> None:
        # Garbage strings with current == target must fail instead of returning None.
        with pytest.raises(ValueError, match="Invalid plan state"):
            assert_plan_transition(
                "garbage",  # type: ignore[arg-type]
                "garbage",  # type: ignore[arg-type]
            )
        with pytest.raises(ValueError, match="Invalid run state"):
            assert_run_transition(
                "",  # type: ignore[arg-type]
                "",  # type: ignore[arg-type]
            )
        with pytest.raises(ValueError, match="Invalid specialist state"):
            assert_specialist_transition(
                "unknown",  # type: ignore[arg-type]
                "unknown",  # type: ignore[arg-type]
            )

        # None / non-str values with current == target must raise TypeError.
        with pytest.raises(TypeError, match="Expected AgentPlanState"):
            assert_plan_transition(None, None)  # type: ignore[arg-type]
        with pytest.raises(TypeError, match="Expected AgentRunState"):
            assert_run_transition(1, 1)  # type: ignore[arg-type]

        # Cross-enum StrEnum confusion (both have value "running") must raise TypeError.
        with pytest.raises(TypeError, match="Expected AgentRunState"):
            assert_run_transition(
                SpecialistTaskState.RUNNING,  # type: ignore[arg-type]
                SpecialistTaskState.RUNNING,  # type: ignore[arg-type]
            )
        with pytest.raises(TypeError, match="Expected SpecialistTaskState"):
            assert_specialist_transition(
                AgentRunState.RUNNING,  # type: ignore[arg-type]
                AgentRunState.COMPLETED,  # type: ignore[arg-type]
            )

    def test_valid_and_invalid_plain_string_states_behave_cleanly(self) -> None:
        assert_plan_transition(
            "collecting",  # type: ignore[arg-type]
            "valid",  # type: ignore[arg-type]
        )
        assert_run_transition(
            "queued",  # type: ignore[arg-type]
            "running",  # type: ignore[arg-type]
        )
        assert_specialist_transition(
            "pending",  # type: ignore[arg-type]
            "cancelled",  # type: ignore[arg-type]
        )

        # Invalid transition with raw string values must raise ValueError, not AttributeError.
        with pytest.raises(
            ValueError, match="Invalid plan transition: approved → valid"
        ):
            assert_plan_transition(
                "approved",  # type: ignore[arg-type]
                "valid",  # type: ignore[arg-type]
            )
        with pytest.raises(
            ValueError, match="Invalid run transition: queued → completed"
        ):
            assert_run_transition(
                "queued",  # type: ignore[arg-type]
                "completed",  # type: ignore[arg-type]
            )
        with pytest.raises(
            ValueError, match="Invalid specialist transition: failed → running"
        ):
            assert_specialist_transition(
                "failed",  # type: ignore[arg-type]
                "running",  # type: ignore[arg-type]
            )


# ── 3. tool_registry.py hardening tests ──────────────────────────────────────


class TestToolRegistryHardening:
    def test_global_maps_are_immutable_and_consistent(self) -> None:
        with pytest.raises(TypeError):
            TOOL_DEFINITIONS["evil"] = get_tool_definition("run_experiment")  # type: ignore[index]
        with pytest.raises(TypeError):
            PROFILE_TOOL_POLICY["specialist"] = frozenset({"run_experiment"})  # type: ignore[index]

        for profile, allowed_tools in PROFILE_TOOL_POLICY.items():
            for tool_name in allowed_tools:
                assert tool_name in TOOL_DEFINITIONS
                assert profile in TOOL_DEFINITIONS[tool_name].profiles
                assert is_tool_allowed(tool_name, profile)
        assert PROFILE_TOOL_POLICY["specialist"] == frozenset()

    def test_get_tool_definition_isolates_internal_schema(self) -> None:
        first = get_tool_definition("run_experiment")
        assert first is not None
        first.input_schema["required"].clear()
        first.input_schema["properties"]["service"]["enum"].append("pwned")

        second = get_tool_definition("run_experiment")
        assert second is not None
        assert second.input_schema["required"] == [
            "engine_id",
            "service",
            "algorithm_ids",
            "kpi_ids",
        ]
        assert second.input_schema["properties"]["service"]["enum"] == [
            "forecasting",
            "optimisation",
        ]

    def test_tool_definitions_snapshot_isolates_schema_across_all_access_paths(
        self,
    ) -> None:
        # __getitem__ returns an isolated copy on every access.
        first = TOOL_DEFINITIONS["run_experiment"]
        first.input_schema["required"].clear()
        first.input_schema["properties"]["service"]["enum"].append("mutated")

        second = TOOL_DEFINITIONS["run_experiment"]
        assert second.input_schema["required"] == [
            "engine_id",
            "service",
            "algorithm_ids",
            "kpi_ids",
        ]
        assert second.input_schema["properties"]["service"]["enum"] == [
            "forecasting",
            "optimisation",
        ]

        # .get(), .values(), and .items() also return isolated copies.
        got = TOOL_DEFINITIONS.get("run_experiment")
        assert got is not None
        got.input_schema["required"].clear()
        for defn in TOOL_DEFINITIONS.values():
            if defn.name == "run_experiment":
                defn.input_schema["required"].clear()
        for name, defn in TOOL_DEFINITIONS.items():
            if name == "run_experiment":
                defn.input_schema["required"].clear()

        assert TOOL_DEFINITIONS["run_experiment"].input_schema["required"] == [
            "engine_id",
            "service",
            "algorithm_ids",
            "kpi_ids",
        ]
        assert ["run_experiment"] not in TOOL_DEFINITIONS  # type: ignore[comparison-overlap]

    def test_lookup_and_allow_handle_malformed_or_unhashable_inputs(self) -> None:
        assert get_tool_definition("") is None
        assert get_tool_definition(None) is None  # type: ignore[arg-type]
        assert get_tool_definition(["run_experiment"]) is None  # type: ignore[arg-type]

        assert not is_tool_allowed("", "lead")
        assert not is_tool_allowed("run_experiment", "")
        assert not is_tool_allowed(["run_experiment"], "lead")  # type: ignore[arg-type]
        assert not is_tool_allowed("run_experiment", {})  # type: ignore[arg-type]

    def test_tool_definition_rejects_invalid_metadata_and_schemas(self) -> None:
        valid_schema: dict[str, Any] = {
            "type": "object",
            "properties": {"x": {"type": "string"}},
            "required": ["x"],
        }

        for bad_name in ("", "   ", "RunExp", "bad-name", "1abc", "a" * 65, "a\nb"):
            with pytest.raises(ValueError, match="Invalid tool name"):
                ToolDefinition(
                    name=bad_name,
                    description="desc",
                    input_schema=valid_schema,
                    authorization="auto_read",
                    profiles=frozenset({"lead"}),
                )

        with pytest.raises(ValueError, match="description"):
            ToolDefinition(
                name="valid_tool",
                description="   ",
                input_schema=valid_schema,
                authorization="auto_read",
                profiles=frozenset({"lead"}),
            )
        with pytest.raises(ValueError, match="Invalid tool authorization"):
            ToolDefinition(
                name="valid_tool",
                description="desc",
                input_schema=valid_schema,
                authorization="root",
                profiles=frozenset({"lead"}),
            )
        with pytest.raises(TypeError, match="profiles must be a frozenset"):
            ToolDefinition(
                name="valid_tool",
                description="desc",
                input_schema=valid_schema,
                authorization="auto_read",
                profiles={"lead"},  # type: ignore[arg-type]
            )
        with pytest.raises(ValueError, match="Invalid profile name"):
            ToolDefinition(
                name="valid_tool",
                description="desc",
                input_schema=valid_schema,
                authorization="auto_read",
                profiles=frozenset({"BAD PROFILE"}),
            )

        bad_schemas: list[Any] = [
            "not-a-dict",
            {"type": "string", "properties": {}},
            {"type": "object", "properties": "bad"},
            {"type": "object", "properties": {"": {"type": "string"}}},
            {"type": "object", "properties": {"x": "bad"}},
            {"type": "object", "properties": {"x": {"type": "bogus"}}},
            {"type": "object", "properties": {"x": {"type": []}}},
            {"type": "object", "properties": {"x": {"type": ["string", "string"]}}},
            {"type": "object", "properties": {"x": {"type": ["string", "bogus"]}}},
            {
                "type": "object",
                "properties": {"x": {"type": "array", "items": "bad"}},
            },
            {
                "type": "object",
                "properties": {"x": {"type": "array", "items": {"type": "nope"}}},
            },
            {
                "type": "object",
                "properties": {"x": {"type": "string"}},
                "required": "x",
            },
            {
                "type": "object",
                "properties": {"x": {"type": "string"}},
                "required": [""],
            },
            {
                "type": "object",
                "properties": {"x": {"type": "string"}},
                "required": ["missing_prop"],
            },
            {
                "type": "object",
                "properties": {"x": {"type": "string"}},
                "required": ["x", "x"],
            },
            {
                "type": "object",
                "properties": {"x": {"type": "number", "minimum": math.nan}},
            },
            {
                "type": "object",
                "properties": {"x": {"type": "string", "enum": []}},
            },
            {
                "type": "object",
                "properties": {"x": {"type": "string", "enum": "not-a-list"}},
            },
            {
                "type": "object",
                "properties": {"x": {"type": "string"}},
                "additionalProperties": "false",
            },
            {
                "type": "object",
                "properties": {"x": {"type": "string"}},
                "additionalProperties": 0,
            },
            {
                "type": "object",
                "properties": {
                    "matrix": {
                        "type": "array",
                        "items": {"type": "array", "items": "not-a-dict"},
                    }
                },
            },
            {
                "type": "object",
                "properties": {
                    "matrix": {
                        "type": "array",
                        "items": {"type": "array", "items": {"type": "bogus"}},
                    }
                },
            },
            {
                "type": "object",
                "properties": {
                    "tags": {
                        "type": "array",
                        "items": {"type": "string", "enum": []},
                    }
                },
            },
            {
                "type": "object",
                "properties": {
                    "cfg": {
                        "type": "object",
                        "additionalProperties": "no",
                    }
                },
            },
            {
                "type": "object",
                "properties": {
                    "cfg": {
                        "type": "object",
                        "properties": {"flag": {"type": "invalid"}},
                    }
                },
            },
            {
                "type": "object",
                "properties": {
                    "cfg": {
                        "type": "object",
                        "properties": {"flag": {"type": "boolean"}},
                        "required": ["missing"],
                    }
                },
            },
            {1: "non-str-key"},
        ]
        for bad_schema in bad_schemas:
            with pytest.raises((ValueError, TypeError)):
                ToolDefinition(
                    name="valid_tool",
                    description="desc",
                    input_schema=bad_schema,
                    authorization="auto_read",
                    profiles=frozenset({"lead"}),
                )

    def test_custom_registry_duplicate_rejection_and_listing(self) -> None:
        defn = ToolDefinition(
            name="inspect_site",
            description="Inspect a site.",
            input_schema={
                "type": "object",
                "properties": {
                    "site_id": {"type": "integer"},
                    "ratio": {"type": "number"},
                    "active": {"type": "boolean"},
                    "meta": {"type": "object"},
                },
                "required": ["site_id"],
            },
            authorization="auto_read",
            profiles=frozenset({"lead"}),
        )
        registry = ToolRegistry(known_profiles=frozenset({"specialist"}))
        registry.register(defn)

        with pytest.raises(ValueError, match="Duplicate tool name"):
            registry.register(defn)
        with pytest.raises(TypeError, match="Expected ToolDefinition"):
            registry.register("not-a-tool")  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="Invalid known profile"):
            ToolRegistry(known_profiles=frozenset({"INVALID"}))

        assert registry.require("inspect_site") == defn
        with pytest.raises(KeyError, match="Unknown tool"):
            registry.require("missing_tool")

        listed = registry.list_tools()
        assert len(listed) == 1
        listed[0].input_schema["required"].clear()
        assert registry.require("inspect_site").input_schema["required"] == ["site_id"]

        assert len(registry.list_tools_for_profile("lead")) == 1
        assert registry.list_tools_for_profile("specialist") == ()
        assert registry.list_tools_for_profile("") == ()
        assert not registry.is_allowed("inspect_site", "")
        assert registry.snapshot_profile_policy()["specialist"] == frozenset()

        # Flexible schema (additionalProperties omitted -> True) accepts valid args + extra.
        validated = registry.validate_arguments(
            "inspect_site",
            {
                "site_id": 7,
                "ratio": 0.75,
                "active": True,
                "meta": {"zone": "NL"},
                "extra_tag": "ok",
            },
        )
        assert validated["site_id"] == 7
        assert validated["extra_tag"] == "ok"

    def test_validate_tool_arguments_enforces_schema_and_types(self) -> None:
        valid = validate_tool_arguments(
            "run_experiment",
            {
                "environment_id": None,
                "engine_id": "highs",
                "service": "forecasting",
                "algorithm_ids": ["tide"],
                "kpi_ids": ["rmse"],
            },
        )
        assert valid["engine_id"] == "highs"
        assert valid["environment_id"] is None

        with pytest.raises(KeyError, match="Unknown tool"):
            validate_tool_arguments("unknown_tool", {})
        with pytest.raises(TypeError, match="arguments must be a mapping"):
            validate_tool_arguments("run_experiment", ["bad"])  # type: ignore[arg-type]
        with pytest.raises(TypeError, match="Argument key must be str"):
            validate_tool_arguments(
                "get_explanation_artifact",
                {"artifact_id": 1, 2: "bad"},  # type: ignore[dict-item]
            )
        with pytest.raises(ValueError, match="missing required argument"):
            validate_tool_arguments("run_experiment", {"engine_id": "highs"})
        with pytest.raises(ValueError, match="unexpected argument"):
            validate_tool_arguments(
                "get_explanation_artifact", {"artifact_id": 1, "extra": True}
            )
        # bool must NEVER satisfy integer schema!
        with pytest.raises(ValueError, match="expected type"):
            validate_tool_arguments("get_explanation_artifact", {"artifact_id": True})
        with pytest.raises(ValueError, match="not in allowed enum"):
            validate_tool_arguments(
                "run_experiment",
                {
                    "engine_id": "highs",
                    "service": "illegal_service",
                    "algorithm_ids": ["tide"],
                    "kpi_ids": ["rmse"],
                },
            )
        with pytest.raises(ValueError, match=r"arguments\.algorithm_ids\[0\]"):
            validate_tool_arguments(
                "run_experiment",
                {
                    "engine_id": "highs",
                    "service": "forecasting",
                    "algorithm_ids": [123],
                    "kpi_ids": ["rmse"],
                },
            )

    def test_enum_never_conflates_bool_with_int_and_number_handles_huge_int(
        self,
    ) -> None:
        registry = ToolRegistry(
            definitions=(
                ToolDefinition(
                    name="typed_tool",
                    description="Test JSON-aware enum, nested schemas, and huge ints.",
                    input_schema={
                        "type": "object",
                        "properties": {
                            "int_enum": {
                                "type": ["boolean", "integer"],
                                "enum": [1, 2],
                            },
                            "bool_enum": {
                                "type": ["boolean", "integer"],
                                "enum": [False],
                            },
                            "nested_enum": {
                                "type": "array",
                                "items": {"type": ["boolean", "integer"]},
                                "enum": [[1]],
                            },
                            "big_num": {"type": "number"},
                            "grid": {
                                "type": "array",
                                "items": {
                                    "type": "array",
                                    "items": {"type": "string", "enum": ["a", "b"]},
                                },
                            },
                        },
                        "additionalProperties": False,
                    },
                    authorization="auto_read",
                    profiles=frozenset({"lead"}),
                ),
            )
        )

        # Valid values including >308-digit int for "number" and nested 2D array.
        ok = registry.validate_arguments(
            "typed_tool",
            {
                "int_enum": 1,
                "bool_enum": False,
                "nested_enum": [1],
                "big_num": 10**400,
                "grid": [["a", "b"]],
            },
        )
        assert ok["big_num"] == 10**400

        # Negative huge int is also a valid JSON number (no OverflowError).
        ok_neg = registry.validate_arguments("typed_tool", {"big_num": -(10**400)})
        assert ok_neg["big_num"] == -(10**400)

        # bool must NOT match integer enum members and vice versa.
        with pytest.raises(ValueError, match="not in allowed enum"):
            registry.validate_arguments("typed_tool", {"int_enum": True})
        with pytest.raises(ValueError, match="not in allowed enum"):
            registry.validate_arguments("typed_tool", {"bool_enum": 0})
        with pytest.raises(ValueError, match="not in allowed enum"):
            registry.validate_arguments("typed_tool", {"nested_enum": [True]})
        # bool still rejected for "number" schema.
        with pytest.raises(ValueError, match="expected type"):
            registry.validate_arguments("typed_tool", {"big_num": True})
        # Deep nested items enum enforced.
        with pytest.raises(ValueError, match="not in allowed enum"):
            registry.validate_arguments("typed_tool", {"grid": [["a", "c"]]})


# ── 4. ws_ticket.py hardening tests ──────────────────────────────────────────


class TestWsTicketHardening:
    @staticmethod
    def _install_fake_redis(
        monkeypatch: pytest.MonkeyPatch,
        fake_redis: FakeRedis,
        *,
        now: float = 1_700_000_000.0,
    ) -> list[float]:
        clock = [now]

        async def _get_redis() -> FakeRedis:
            return fake_redis

        monkeypatch.setattr(ws_ticket, "get_redis", _get_redis)
        monkeypatch.setattr(
            ws_ticket, "create_access_token", lambda uid: f"jwt-for-{uid}"
        )
        monkeypatch.setattr("app.services.agent.ws_ticket.time.time", lambda: clock[0])
        return clock

    @pytest.mark.asyncio
    async def test_issue_and_single_use_redeem_round_trip(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake_redis = FakeRedis()
        self._install_fake_redis(monkeypatch, fake_redis)

        ticket = await ws_ticket.issue_ws_ticket(
            user_id=42, email="  researcher@tue.nl  "
        )
        assert len(ticket) >= 32
        redeemed = await ws_ticket.redeem_ws_ticket(ticket, expected_user_id=42)
        assert redeemed == ws_ticket.RedeemedTicket(
            user_id=42, email="researcher@tue.nl", access_token="jwt-for-42"
        )

        # Replay fails atomically.
        with pytest.raises(ws_ticket.WsTicketError) as exc_info:
            await ws_ticket.redeem_ws_ticket(ticket)
        assert exc_info.value.code == "ticket_invalid"

    @pytest.mark.asyncio
    async def test_concurrent_redeem_race_allows_exactly_one_winner(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake_redis = FakeRedis()
        self._install_fake_redis(monkeypatch, fake_redis)
        ticket = await ws_ticket.issue_ws_ticket(user_id=7, email="u@tue.nl")

        results = await asyncio.gather(
            *(ws_ticket.redeem_ws_ticket(ticket) for _ in range(25)),
            return_exceptions=True,
        )
        successes = [r for r in results if isinstance(r, ws_ticket.RedeemedTicket)]
        failures = [r for r in results if isinstance(r, ws_ticket.WsTicketError)]
        assert len(successes) == 1
        assert successes[0].user_id == 7
        assert len(failures) == 24
        assert all(err.code == "ticket_invalid" for err in failures)

    @pytest.mark.asyncio
    async def test_collision_retry_and_exhaustion(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake_redis = FakeRedis()
        self._install_fake_redis(monkeypatch, fake_redis)

        fake_redis.fail_nx_attempts = 1
        ticket = await ws_ticket.issue_ws_ticket(user_id=1, email="a@tue.nl")
        assert ticket

        fake_redis.fail_nx_attempts = 2
        with pytest.raises(ws_ticket.WsTicketError) as exc_info:
            await ws_ticket.issue_ws_ticket(user_id=1, email="a@tue.nl")
        assert exc_info.value.code == "ticket_issue_failed"

    @pytest.mark.asyncio
    async def test_per_user_quota_and_missing_ttl_healing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake_redis = FakeRedis()
        self._install_fake_redis(monkeypatch, fake_redis)

        for idx in range(ws_ticket.MAX_TICKETS_PER_USER_WINDOW):
            if idx == 5:
                # Simulate missing TTL on quota key (e.g. process crash after INCR).
                fake_redis.ttls.pop(ws_ticket._quota_key(99), None)
            await ws_ticket.issue_ws_ticket(user_id=99, email="flood@tue.nl")

        assert len(fake_redis.expire_calls) == 2
        with pytest.raises(ws_ticket.WsTicketError) as exc_info:
            await ws_ticket.issue_ws_ticket(user_id=99, email="flood@tue.nl")
        assert exc_info.value.code == "ticket_rate_limited"

    @pytest.mark.asyncio
    async def test_issue_rejects_invalid_subject_and_ttl(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake_redis = FakeRedis()
        self._install_fake_redis(monkeypatch, fake_redis)

        for bad_uid in (0, -1, True, False, "1", None):
            with pytest.raises(ws_ticket.WsTicketError) as exc_info:
                await ws_ticket.issue_ws_ticket(
                    user_id=bad_uid,  # type: ignore[arg-type]
                    email="a@tue.nl",
                )
            assert exc_info.value.code == "ticket_invalid_subject"

        for bad_email in ("", "   ", "a\nb@tue.nl", "a\x00@tue.nl", "x" * 321, 123):
            with pytest.raises(ws_ticket.WsTicketError) as exc_info:
                await ws_ticket.issue_ws_ticket(
                    user_id=1,
                    email=bad_email,  # type: ignore[arg-type]
                )
            assert exc_info.value.code == "ticket_invalid_subject"

        for bad_ttl in (0, -10, True, ws_ticket.MAX_TICKET_TTL_SECONDS + 1, 10.5):
            with pytest.raises(ws_ticket.WsTicketError) as exc_info:
                await ws_ticket.issue_ws_ticket(
                    user_id=1,
                    email="a@tue.nl",
                    ttl_seconds=bad_ttl,  # type: ignore[arg-type]
                )
            assert exc_info.value.code == "ticket_invalid_ttl"

        assert fake_redis.set_calls == []

    @pytest.mark.asyncio
    async def test_redeem_rejects_malformed_tickets_before_hitting_redis(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake_redis = FakeRedis()
        self._install_fake_redis(monkeypatch, fake_redis)

        malformed: list[Any] = [
            "",
            "   ",
            "short-ticket",
            "a" * 257,
            "A" * 32 + " ",
            "A" * 32 + "\n",
            "A" * 32 + "*",
            "A" * 32 + ":inject",
            "A" * 32 + "/path",
            None,
            12345,
        ]
        for bad in malformed:
            with pytest.raises(ws_ticket.WsTicketError) as exc_info:
                await ws_ticket.redeem_ws_ticket(bad)
            assert exc_info.value.code == "ticket_invalid"

        assert fake_redis.getdel_calls == []

    @pytest.mark.asyncio
    async def test_redeem_rejects_corrupt_tampered_expired_and_mismatched_payloads(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake_redis = FakeRedis()
        clock = self._install_fake_redis(monkeypatch, fake_redis, now=1_700_000_000.0)
        valid_ticket = "A" * 43
        valid_hash = ws_ticket._hash_ticket(valid_ticket)

        corrupt_payloads: list[str] = [
            "not-json{",
            json.dumps(["not", "a", "dict"]),
            json.dumps(
                {
                    "user_id": True,
                    "email": "a@tue.nl",
                    "ticket_hash": valid_hash,
                    "exp": clock[0] + 60,
                }
            ),
            json.dumps(
                {
                    "user_id": 0,
                    "email": "a@tue.nl",
                    "ticket_hash": valid_hash,
                    "exp": clock[0] + 60,
                }
            ),
            json.dumps(
                {
                    "user_id": 1,
                    "email": None,
                    "ticket_hash": valid_hash,
                    "exp": clock[0] + 60,
                }
            ),
            json.dumps(
                {
                    "user_id": 1,
                    "email": "a@tue.nl",
                    "ticket_hash": "wrong-hash",
                    "exp": clock[0] + 60,
                }
            ),
            json.dumps(
                {
                    "user_id": 1,
                    "email": "a@tue.nl",
                    "ticket_hash": valid_hash,
                    "exp": True,
                }
            ),
            json.dumps(
                {
                    "user_id": 1,
                    "email": "a@tue.nl",
                    "ticket_hash": valid_hash,
                    "exp": "never",
                }
            ),
            json.dumps(
                {
                    "user_id": 1,
                    "email": "a@tue.nl",
                    "ticket_hash": "é" * 64,
                    "exp": clock[0] + 60,
                }
            ),
            json.dumps(
                {
                    "user_id": 1,
                    "email": "a@tue.nl",
                    "ticket_hash": "🔒",
                    "exp": clock[0] + 60,
                }
            ),
            json.dumps(
                {
                    "user_id": 1,
                    "email": "a@tue.nl",
                    "ticket_hash": valid_hash,
                    "exp": 10**400,
                }
            ),
            json.dumps(
                {
                    "user_id": 1,
                    "email": "a@tue.nl",
                    "ticket_hash": valid_hash,
                    "exp": -(10**400),
                }
            ),
            '{"user_id": 1, "email": "a@tue.nl", "ticket_hash": "'
            + valid_hash
            + '", "exp": NaN}',
        ]
        for raw in corrupt_payloads:
            fake_redis.store[ws_ticket._key(valid_ticket)] = raw
            with pytest.raises(ws_ticket.WsTicketError) as exc_info:
                await ws_ticket.redeem_ws_ticket(valid_ticket)
            assert exc_info.value.code == "ticket_corrupt"

        # Expired payload (Redis key survived past exp) is rejected deterministically.
        issued = await ws_ticket.issue_ws_ticket(
            user_id=5, email="exp@tue.nl", ttl_seconds=30
        )
        clock[0] += 31.0
        with pytest.raises(ws_ticket.WsTicketError) as exc_info:
            await ws_ticket.redeem_ws_ticket(issued)
        assert exc_info.value.code == "ticket_expired"

        # Expected user mismatch rejects and burns the ticket.
        clock[0] = 1_700_000_000.0
        bound = await ws_ticket.issue_ws_ticket(user_id=5, email="u5@tue.nl")
        with pytest.raises(ws_ticket.WsTicketError) as exc_info:
            await ws_ticket.redeem_ws_ticket(bound, expected_user_id=6)
        assert exc_info.value.code == "ticket_subject_mismatch"
        assert ws_ticket._key(bound) not in fake_redis.store

        # Invalid expected_user_id fails early without touching Redis.
        with pytest.raises(ws_ticket.WsTicketError) as exc_info:
            await ws_ticket.redeem_ws_ticket(valid_ticket, expected_user_id=0)
        assert exc_info.value.code == "ticket_invalid_subject"

        # RedeemedTicket dataclass guards empty access_token.
        with pytest.raises(ws_ticket.WsTicketError) as exc_info:
            ws_ticket.RedeemedTicket(user_id=1, email="a@tue.nl", access_token="   ")
        assert exc_info.value.code == "ticket_corrupt"


# ── 5. run_cancellation.py hardening tests ───────────────────────────────────


class TestRunCancellationHardening:
    @pytest.mark.asyncio
    async def test_null_run_and_invalid_run_id_rejected(self) -> None:
        db = FakeAsyncSession()
        with pytest.raises(ValueError, match="run must not be None"):
            await run_cancellation.request_run_cancellation(db, None)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="run must not be None"):
            await run_cancellation.cancel_requested(db, None)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="run must not be None"):
            await run_cancellation.finish_cancelled_run(db, None)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="run must not be None"):
            await run_cancellation.settle_conversation(db, None)  # type: ignore[arg-type]

        now = datetime.now(UTC)
        for bad_id in (0, -5, True, False, "1", None):
            with pytest.raises(ValueError, match="Invalid run_id"):
                await run_cancellation.cancel_active_specialists(
                    db,  # type: ignore[arg-type]
                    bad_id,  # type: ignore[arg-type]
                    now,
                )
            with pytest.raises(ValueError, match="Invalid run_id"):
                await run_cancellation.cancel_child_experiments(
                    db,  # type: ignore[arg-type]
                    bad_id,  # type: ignore[arg-type]
                )
            with pytest.raises(ValueError, match="Invalid run_id"):
                await run_cancellation.count_running_children(
                    db,  # type: ignore[arg-type]
                    bad_id,  # type: ignore[arg-type]
                )

    @pytest.mark.asyncio
    async def test_cancel_queued_run_locks_and_survives_revoke_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        revoked: list[str] = []

        def _failing_revoke(task_id: str) -> None:
            revoked.append(task_id)
            raise RuntimeError("broker down")

        monkeypatch.setattr(
            "app.services.agent.run_cancellation.celery_app.control.revoke",
            _failing_revoke,
        )

        run = _FakeRun(id=11, status=AgentRunState.QUEUED, celery_task_id="  task-11  ")
        specialist = _FakeSpecialist(id=101, status=SpecialistTaskState.PENDING)
        conv = _FakeConversation(id=5, state=AgentConversationState.RUNNING)
        db = FakeAsyncSession(
            results=[
                _FakeResult(scalars_list=[specialist]),  # cancel_active_specialists
                _FakeResult(scalars_list=[]),  # _child_experiment_ids
                _FakeResult(scalar_one_or_none_val=conv),  # settle conv lookup
                _FakeResult(scalar_one_val=0),  # settle other_active count
            ]
        )

        result: object = await run_cancellation.request_run_cancellation(
            db,  # type: ignore[arg-type]
            run,  # type: ignore[arg-type]
        )
        assert result is run
        assert revoked == ["task-11"]
        assert run.status == AgentRunState.CANCELLED
        assert run.cancellation_requested_at is not None
        assert run.finished_at is not None
        assert specialist.status == SpecialistTaskState.CANCELLED
        assert specialist.finished_at is not None
        assert conv.state == AgentConversationState.CANCELLED
        assert db.commits == 1
        assert db.refreshes == [(run, True)]
        # Verify specialist cancellation query uses deterministic lock ordering.
        assert "ORDER BY specialist_tasks.id" in db.executed_sql[0]
        assert "FOR UPDATE" in db.executed_sql[0]

    @pytest.mark.asyncio
    async def test_cancel_queued_run_skips_whitespace_task_id(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        revoked: list[str] = []
        monkeypatch.setattr(
            "app.services.agent.run_cancellation.celery_app.control.revoke",
            lambda tid: revoked.append(tid),
        )
        run = _FakeRun(id=12, status=AgentRunState.QUEUED, celery_task_id="   ")
        db = FakeAsyncSession(
            results=[
                _FakeResult(scalars_list=[]),  # specialists
                _FakeResult(scalars_list=[]),  # child experiment events
                _FakeResult(scalar_one_or_none_val=None),  # no conversation
            ]
        )
        await run_cancellation.request_run_cancellation(
            db,  # type: ignore[arg-type]
            run,  # type: ignore[arg-type]
        )
        assert revoked == []
        assert run.status == AgentRunState.CANCELLED

    @pytest.mark.asyncio
    async def test_cancel_running_and_terminal_runs_are_idempotent(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        revoked: list[str] = []
        monkeypatch.setattr(
            "app.services.agent.run_cancellation.celery_app.control.revoke",
            lambda tid: revoked.append(tid),
        )

        # Running run: first call sets cancellation_requested_at; second preserves it.
        running = _FakeRun(id=13, status=AgentRunState.RUNNING)
        db1 = FakeAsyncSession(results=[_FakeResult(scalars_list=[])])
        await run_cancellation.request_run_cancellation(
            db1,  # type: ignore[arg-type]
            running,  # type: ignore[arg-type]
        )
        first_ts = running.cancellation_requested_at
        assert first_ts is not None
        assert running.status == AgentRunState.RUNNING

        db2 = FakeAsyncSession(results=[_FakeResult(scalars_list=[])])
        await run_cancellation.request_run_cancellation(
            db2,  # type: ignore[arg-type]
            running,  # type: ignore[arg-type]
        )
        assert running.cancellation_requested_at == first_ts

        # Terminal run: heals RUNNING conversation and does not revoke.
        conv = _FakeConversation(id=9, state=AgentConversationState.RUNNING)
        completed = _FakeRun(id=14, status=AgentRunState.COMPLETED)
        db3 = FakeAsyncSession(
            results=[
                _FakeResult(scalar_one_or_none_val=conv),
                _FakeResult(scalar_one_val=0),
            ]
        )
        await run_cancellation.request_run_cancellation(
            db3,  # type: ignore[arg-type]
            completed,  # type: ignore[arg-type]
        )
        assert conv.state == AgentConversationState.COMPLETED
        assert completed.cancellation_requested_at is None
        assert revoked == []

    @pytest.mark.asyncio
    async def test_cancel_requested_and_finish_cancelled_run(self) -> None:
        active = _FakeRun(id=15, status=AgentRunState.RUNNING)
        db = FakeAsyncSession()
        assert not await run_cancellation.cancel_requested(
            db,  # type: ignore[arg-type]
            active,  # type: ignore[arg-type]
        )

        cancelled_str = _FakeRun(id=16, status="cancelled")
        assert await run_cancellation.cancel_requested(
            db,  # type: ignore[arg-type]
            cancelled_str,  # type: ignore[arg-type]
        )

        # finish_cancelled_run sets cancellation_requested_at even if previously None.
        db_finish = FakeAsyncSession(
            results=[
                _FakeResult(scalars_list=[]),  # specialists
                _FakeResult(scalars_list=[]),  # children
                _FakeResult(scalar_one_or_none_val=None),  # conversation
            ]
        )
        await run_cancellation.finish_cancelled_run(
            db_finish,  # type: ignore[arg-type]
            active,  # type: ignore[arg-type]
        )
        assert active.status == AgentRunState.CANCELLED
        assert active.cancellation_requested_at is not None
        assert active.finished_at is not None
        assert db_finish.commits == 1

        # Calling finish_cancelled_run on an already-terminal run is a safe no-op.
        conv = _FakeConversation(id=10, state=AgentConversationState.RUNNING)
        db_term = FakeAsyncSession(
            results=[
                _FakeResult(scalar_one_or_none_val=conv),
                _FakeResult(
                    scalar_one_val=1
                ),  # other active run exists -> stays RUNNING
            ]
        )
        await run_cancellation.finish_cancelled_run(
            db_term,  # type: ignore[arg-type]
            active,  # type: ignore[arg-type]
        )
        assert conv.state == AgentConversationState.RUNNING
        assert db_term.commits == 1

    @pytest.mark.asyncio
    async def test_child_experiments_skip_malformed_payloads_dedupe_and_lock(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        revoked: list[str] = []

        def _revoke(task_id: str) -> None:
            revoked.append(task_id)
            if task_id == "exp-fail":
                raise RuntimeError("revoke failure")

        monkeypatch.setattr(
            "app.services.agent.run_cancellation.celery_app.control.revoke", _revoke
        )

        # Mix of malformed payloads (bool True must NOT cancel experiment #1!) and valid duplicates.
        event_payloads: list[Any] = [
            None,
            ["not-a-dict"],
            {},
            {"experiment_id": True},
            {"experiment_id": False},
            {"experiment_id": 0},
            {"experiment_id": -7},
            {"experiment_id": 1.5},
            {"experiment_id": "not-an-int"},
            {"experiment_id": "0"},
            {"experiment_id": "²"},
            {"experiment_id": "①"},
            {"experiment_id": "١٢٣"},
            {"experiment_id": "9" * 5000},
            {"experiment_id": 101},
            {"experiment_id": "102"},
            {"experiment_id": 101},  # duplicate
        ]
        queued_exp = _FakeExperiment(id=101, status="queued", task_id="exp-fail")
        running_exp = _FakeExperiment(id=102, status="running", task_id="  ")
        db = FakeAsyncSession(
            results=[
                _FakeResult(scalars_list=event_payloads),
                _FakeResult(scalars_list=[queued_exp, running_exp]),
            ]
        )

        await run_cancellation.cancel_child_experiments(
            db,  # type: ignore[arg-type]
            run_id=55,
        )

        assert revoked == ["exp-fail"]
        assert queued_exp.status == ExperimentStatus.CANCELLED
        assert queued_exp.completed_at is not None
        assert running_exp.status == ExperimentStatus.CANCELLED
        assert running_exp.completed_at is None
        assert "ORDER BY experiments.id" in db.executed_sql[1]
        assert "FOR UPDATE" in db.executed_sql[1]

    def test_extract_experiment_id_rejects_unicode_and_oversized_digits(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level("WARNING", logger="app.services.agent.run_cancellation"):
            for bad_str in ("²", "①", "١٢٣", "9" * 5000):
                assert (
                    run_cancellation._extract_experiment_id(
                        {"experiment_id": bad_str}, run_id=77
                    )
                    is None
                )
        assert len(caplog.records) == 4
        assert all(
            "Skipping malformed experiment_id" in r.message for r in caplog.records
        )

    @pytest.mark.asyncio
    async def test_count_running_children_and_non_running_conversation(self) -> None:
        # No child events -> returns 0 without second query.
        db_empty = FakeAsyncSession(results=[_FakeResult(scalars_list=[])])
        assert (
            await run_cancellation.count_running_children(
                db_empty,  # type: ignore[arg-type]
                run_id=1,
            )
            == 0
        )

        # With valid child IDs -> returns scalar count.
        db_count = FakeAsyncSession(
            results=[
                _FakeResult(scalars_list=[{"experiment_id": 5}]),
                _FakeResult(scalar_one_val=2),
            ]
        )
        assert (
            await run_cancellation.count_running_children(
                db_count,  # type: ignore[arg-type]
                run_id=1,
            )
            == 2
        )

        # settle_conversation on non-RUNNING conversation leaves it untouched.
        conv = SimpleNamespace(id=3, state=AgentConversationState.ARCHIVED)
        db_conv = FakeAsyncSession(results=[_FakeResult(scalar_one_or_none_val=conv)])
        settled: object = await run_cancellation.settle_conversation(
            db_conv,  # type: ignore[arg-type]
            _FakeRun(status=AgentRunState.FAILED),  # type: ignore[arg-type]
        )
        assert settled is conv
        assert conv.state == AgentConversationState.ARCHIVED
