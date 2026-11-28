"""Tests for the agent model gateway — fake adapter, retry, audit."""

from __future__ import annotations

import pytest

from app.services.agent.contracts import (
    Completed,
    GatewayRequest,
    MessageDelta,
    StructuredOutput,
    ToolCallProposed,
    Usage,
)
from app.services.agent.gateway import AgentModelGateway
from app.services.agent.providers.fake import FakeAgentModelAdapter


def _make_request(**overrides: object) -> GatewayRequest:
    defaults = {
        "profile": "planner",
        "messages": [{"role": "user", "content": "test"}],
        "idempotency_key": "test-key",
    }
    defaults.update(overrides)
    return GatewayRequest(**defaults)  # type: ignore[arg-type]


class TestFakeAdapter:
    @pytest.mark.asyncio
    async def test_returns_scripted_events(self) -> None:
        adapter = FakeAgentModelAdapter(
            events=[MessageDelta(text="hello"), Usage(input_tokens=5, output_tokens=3)]
        )
        events = await adapter.stream(_make_request())
        assert len(events) == 2
        assert isinstance(events[0], MessageDelta)
        assert events[0].text == "hello"

    @pytest.mark.asyncio
    async def test_tracks_call_count(self) -> None:
        adapter = FakeAgentModelAdapter(events=[Completed()])
        assert adapter.call_count == 0
        await adapter.stream(_make_request())
        assert adapter.call_count == 1
        await adapter.stream(_make_request())
        assert adapter.call_count == 2


class TestGateway:
    @pytest.mark.asyncio
    async def test_emits_all_event_types(self) -> None:
        adapter = FakeAgentModelAdapter(
            events=[
                MessageDelta(text="thinking..."),
                StructuredOutput(value={"action": "run"}),
                ToolCallProposed(call_id="c1", name="run_experiment", arguments={}),
                Usage(input_tokens=10, output_tokens=20),
                Completed(provider_request_id="req-1"),
            ]
        )
        gateway = AgentModelGateway(adapter=adapter)
        events = await gateway.stream(_make_request())

        assert len(events) == 5
        assert isinstance(events[0], MessageDelta)
        assert isinstance(events[1], StructuredOutput)
        assert isinstance(events[2], ToolCallProposed)
        assert isinstance(events[3], Usage)
        assert isinstance(events[4], Completed)

    @pytest.mark.asyncio
    async def test_records_audit_entry(self) -> None:
        adapter = FakeAgentModelAdapter(
            events=[
                Usage(input_tokens=1, output_tokens=1),
                Completed(provider_request_id="r1"),
            ]
        )
        gateway = AgentModelGateway(
            adapter=adapter, provider_name="fake", model_name="test-model"
        )
        await gateway.stream(_make_request())

        assert len(gateway.audit_log) == 1
        entry = gateway.audit_log[0]
        assert entry.provider == "fake"
        assert entry.model == "test-model"
        assert entry.profile == "planner"
        assert entry.request_id == "r1"
        assert entry.latency_ms >= 0
        assert entry.error is None

    @pytest.mark.asyncio
    async def test_retries_on_error(self) -> None:
        call_count = 0

        class FailOnceAdapter:
            async def stream(self, request: GatewayRequest):  # type: ignore[override]
                nonlocal call_count
                call_count += 1
                if call_count == 1:
                    raise ConnectionError("transient")
                return [Completed()]

        gateway = AgentModelGateway(adapter=FailOnceAdapter(), max_retries=2)  # type: ignore[arg-type]
        events = await gateway.stream(_make_request())

        assert call_count == 2
        assert isinstance(events[-1], Completed)
        assert len(gateway.audit_log) == 1
        assert gateway.audit_log[0].error is None

    @pytest.mark.asyncio
    async def test_exhausted_retries_returns_error_event(self) -> None:
        class AlwaysFailAdapter:
            async def stream(self, request: GatewayRequest):  # type: ignore[override]
                raise RuntimeError("permanent failure")

        gateway = AgentModelGateway(adapter=AlwaysFailAdapter(), max_retries=1)  # type: ignore[arg-type]
        events = await gateway.stream(_make_request())

        assert len(events) == 1
        assert events[0].message == "permanent failure"  # type: ignore[union-attr]
        assert gateway.audit_log[0].error == "permanent failure"


class TestOpenAIReasoningSummary:
    """The adapter requests and parses provider reasoning summaries; it never invents one."""

    @staticmethod
    async def _run(
        monkeypatch: pytest.MonkeyPatch, model: str, response: dict
    ) -> tuple[list, dict]:
        import httpx

        from app.core.config import settings
        from app.services.agent.providers.openai_responses import OpenAIResponsesAdapter

        monkeypatch.setattr(settings, "AGENT_PROVIDER", "openai")
        monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-test")
        monkeypatch.setattr(settings, "AGENT_MODEL", model)
        sent: dict = {}

        async def fake_post(self, url, headers=None, json=None):  # noqa: ANN001
            sent.update(json)
            return httpx.Response(
                200, json=response, request=httpx.Request("POST", url)
            )

        monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
        events = await OpenAIResponsesAdapter().stream(_make_request())
        return events, sent

    @pytest.mark.asyncio
    async def test_parses_provider_reasoning_summary(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.services.agent.contracts import ReasoningSummary

        response = {
            "id": "resp_1",
            "output": [
                {
                    "type": "reasoning",
                    "summary": [
                        {"type": "summary_text", "text": "Checked grid limit."}
                    ],
                }
            ],
            "choices": [{"message": {"content": "Done"}}],
        }
        events, sent = await self._run(monkeypatch, "o3-mini", response)

        # Chat Completions rejects a `reasoning` object; only returned summaries are read.
        assert "reasoning" not in sent
        summaries = [e for e in events if isinstance(e, ReasoningSummary)]
        assert len(summaries) == 1
        assert summaries[0].summary == "Checked grid limit."
        assert summaries[0].duration_s is not None and summaries[0].duration_s >= 0

    @pytest.mark.asyncio
    async def test_non_reasoning_model_emits_no_summary(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.services.agent.contracts import ReasoningSummary

        response = {"id": "resp_2", "choices": [{"message": {"content": "Hi"}}]}
        events, sent = await self._run(monkeypatch, "gpt-4o", response)

        assert "reasoning" not in sent
        assert not any(isinstance(e, ReasoningSummary) for e in events)

    @pytest.mark.asyncio
    async def test_raw_reasoning_content_is_never_surfaced(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.services.agent.contracts import ReasoningSummary

        response = {
            "id": "resp_3",
            "choices": [
                {
                    "message": {
                        "content": "Hi",
                        "reasoning_content": "hidden chain of thought",
                    }
                }
            ],
        }
        events, _ = await self._run(monkeypatch, "o3-mini", response)

        assert not any(isinstance(e, ReasoningSummary) for e in events)
