"""Standalone hardening & AST hygiene tests for TD-10B (Issue #398).

Covers:
- backend/app/services/agent/providers/openai_responses.py
- backend/app/services/agent/providers/fake.py
- backend/app/services/agent/tools/experiments.py
- backend/app/services/email_service.py
- backend/app/services/notification_service.py
- backend/app/services/experiment_service.py

Runs standalone under ``pytest --noconftest`` with no live DB, Redis, or network.
"""

from __future__ import annotations

import ast
import math
import os
import smtplib
import ssl
from email import message_from_string
from pathlib import Path
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, patch

os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+asyncpg://localhost:5432/digires_test",
)
os.environ.setdefault(
    "SECRET_KEY",
    "unit-test-secret-key-at-least-32-characters-long",
)

import httpx
import pytest
from sqlalchemy.exc import OperationalError

from app.core.config import settings
from app.services.agent.contracts import (
    Completed,
    GatewayEvent,
    GatewayRequest,
    MessageDelta,
    ReasoningSummary,
    ToolCallProposed,
    Usage,
)
from app.services.agent.providers.fake import FakeAgentModelAdapter
from app.services.agent.providers.openai_responses import (
    MAX_RESPONSE_BYTES,
    MAX_TOOL_CALLS,
    OpenAIResponsesAdapter,
)
from app.services.agent.tools.experiments import execute_experiment_tool
from app.services.email_service import send_invite_email
from app.services.experiment_service import (
    build_model_comparison_entry,
    build_model_comparison_payload,
    validate_metric_value,
)
from app.services.notification_service import NotificationService

BACKEND_ROOT = Path(__file__).resolve().parents[2]
TARGET_MODULES: tuple[Path, ...] = (
    BACKEND_ROOT / "app/services/agent/providers/openai_responses.py",
    BACKEND_ROOT / "app/services/agent/providers/fake.py",
    BACKEND_ROOT / "app/services/agent/tools/experiments.py",
    BACKEND_ROOT / "app/services/email_service.py",
    BACKEND_ROOT / "app/services/notification_service.py",
    BACKEND_ROOT / "app/services/experiment_service.py",
)

_DEFAULT_SMTP_ENV: dict[str, str] = {
    "SMTP_HOST": "smtp.example.com",
    "SMTP_PORT": "587",
    "SMTP_USER": "user@example.com",
    "SMTP_PASSWORD": "test-smtp-pass",
    "FROM_EMAIL": "noreply@example.com",
    "FRONTEND_URL": "https://app.digires.eu",
}


def _make_gateway_request(**overrides: Any) -> GatewayRequest:
    defaults: dict[str, Any] = {
        "profile": "planner",
        "messages": [{"role": "user", "content": "Run a forecast"}],
        "idempotency_key": "idem-1",
    }
    defaults.update(overrides)
    return GatewayRequest(**defaults)


def _compile_sql(stmt: Any) -> str:
    return str(stmt.compile(compile_kwargs={"literal_binds": True}))


# ---------------------------------------------------------------------------
# AST & Static Hygiene Checks
# ---------------------------------------------------------------------------


class TestAstAndStaticHygiene:
    @pytest.mark.parametrize("path", TARGET_MODULES, ids=lambda p: p.name)
    def test_no_type_ignore_or_noqa_suppressions(self, path: Path) -> None:
        source = path.read_text(encoding="utf-8")
        assert "# type: ignore" not in source
        assert "# noqa" not in source

    @pytest.mark.parametrize("path", TARGET_MODULES, ids=lambda p: p.name)
    def test_no_wildcard_imports(self, path: Path) -> None:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                assert all(alias.name != "*" for alias in node.names), (
                    f"Wildcard import in {path}"
                )

    @pytest.mark.parametrize("path", TARGET_MODULES, ids=lambda p: p.name)
    def test_all_functions_fully_typed(self, path: Path) -> None:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                assert node.returns is not None, (
                    f"Missing return annotation on {path.name}:{node.name}"
                )
                all_args = [
                    *node.args.posonlyargs,
                    *node.args.args,
                    *node.args.kwonlyargs,
                ]
                for arg in all_args:
                    if arg.arg in ("self", "cls"):
                        continue
                    assert arg.annotation is not None, (
                        f"Missing arg annotation for {arg.arg} on "
                        f"{path.name}:{node.name}"
                    )

    @pytest.mark.parametrize("path", TARGET_MODULES, ids=lambda p: p.name)
    def test_no_bare_or_broad_exception_handlers(self, path: Path) -> None:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ExceptHandler):
                assert node.type is not None, f"Bare except in {path.name}"
                if isinstance(node.type, ast.Name):
                    assert node.type.id not in {"Exception", "BaseException"}, (
                        f"Broad except {node.type.id} in {path.name}"
                    )


# ---------------------------------------------------------------------------
# OpenAIResponsesAdapter Hardening
# ---------------------------------------------------------------------------


class TestOpenAIResponsesAdapterHardening:
    def _configure_openai(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(settings, "AGENT_PROVIDER", "openai")
        monkeypatch.setattr(settings, "OPENAI_API_KEY", "test-openai-key-123")
        monkeypatch.setattr(settings, "AGENT_MODEL", "gpt-4o-mini")
        monkeypatch.setattr(settings, "OPENAI_BASE_URL", "https://api.openai.com/v1")
        monkeypatch.setattr(settings, "AGENT_TIMEOUT_SECONDS", 30.0)

    def test_rejects_control_chars_in_api_key(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._configure_openai(monkeypatch)
        monkeypatch.setattr(settings, "OPENAI_API_KEY", "test-bad-key\r\nX-Injected: 1")
        with pytest.raises(ValueError, match="control characters"):
            OpenAIResponsesAdapter()

    @pytest.mark.parametrize(
        "bad_url",
        [
            "",
            "file:///etc/passwd",
            "javascript:alert(1)",
            "https://",
            "https://api.openai.com/v1\r\nX-Test: 1",
        ],
    )
    def test_rejects_invalid_base_url(
        self, monkeypatch: pytest.MonkeyPatch, bad_url: str
    ) -> None:
        self._configure_openai(monkeypatch)
        monkeypatch.setattr(settings, "OPENAI_BASE_URL", bad_url)
        with pytest.raises(ValueError, match="OPENAI_BASE_URL"):
            OpenAIResponsesAdapter()

    @pytest.mark.parametrize(
        "bad_timeout",
        [0.0, -5.0, float("nan"), float("inf"), 301.0, True],
    )
    def test_rejects_invalid_timeout(
        self, monkeypatch: pytest.MonkeyPatch, bad_timeout: Any
    ) -> None:
        self._configure_openai(monkeypatch)
        monkeypatch.setattr(settings, "AGENT_TIMEOUT_SECONDS", bad_timeout)
        with pytest.raises(ValueError, match="AGENT_TIMEOUT_SECONDS"):
            OpenAIResponsesAdapter()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("overrides", "error"),
        [
            ({"max_tokens": 0}, ValueError),
            ({"max_tokens": -10}, ValueError),
            # Bools are rejected as the wrong type by the GatewayRequest contract.
            ({"max_tokens": True}, TypeError),
            ({"max_tokens": 200_000}, ValueError),
            ({"temperature": float("nan")}, ValueError),
            ({"temperature": float("inf")}, ValueError),
            ({"temperature": -0.1}, ValueError),
            ({"temperature": 2.5}, ValueError),
            ({"temperature": True}, TypeError),
            ({"messages": []}, ValueError),
        ],
    )
    async def test_rejects_invalid_request_bounds(
        self,
        monkeypatch: pytest.MonkeyPatch,
        overrides: dict[str, Any],
        error: type[Exception],
    ) -> None:
        self._configure_openai(monkeypatch)
        adapter = OpenAIResponsesAdapter()
        with pytest.raises(error):
            await adapter.stream(_make_gateway_request(**overrides))
        # The adapter still rejects values that bypassed the contract.
        unvalidated = _make_gateway_request()
        for field, value in overrides.items():
            object.__setattr__(unvalidated, field, value)
        with pytest.raises(ValueError):
            await adapter.stream(unvalidated)

    @pytest.mark.asyncio
    async def test_rejects_oversized_response_payload(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._configure_openai(monkeypatch)
        oversized = b"x" * (MAX_RESPONSE_BYTES + 1)

        async def fake_post(
            self: httpx.AsyncClient,
            url: str,
            headers: dict[str, str] | None = None,
            json: dict[str, Any] | None = None,
        ) -> httpx.Response:
            return httpx.Response(
                200, content=oversized, request=httpx.Request("POST", url)
            )

        monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
        with pytest.raises(RuntimeError, match="exceeds maximum allowed size"):
            await OpenAIResponsesAdapter().stream(_make_gateway_request())

    @pytest.mark.asyncio
    async def test_rejects_invalid_json_and_non_dict_root(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._configure_openai(monkeypatch)

        async def fake_post_bad_json(
            self: httpx.AsyncClient,
            url: str,
            headers: dict[str, str] | None = None,
            json: dict[str, Any] | None = None,
        ) -> httpx.Response:
            return httpx.Response(
                200, content=b"{not-json", request=httpx.Request("POST", url)
            )

        monkeypatch.setattr(httpx.AsyncClient, "post", fake_post_bad_json)
        with pytest.raises(RuntimeError, match="invalid JSON"):
            await OpenAIResponsesAdapter().stream(_make_gateway_request())

        async def fake_post_list(
            self: httpx.AsyncClient,
            url: str,
            headers: dict[str, str] | None = None,
            json: dict[str, Any] | None = None,
        ) -> httpx.Response:
            return httpx.Response(
                200, json=["unexpected"], request=httpx.Request("POST", url)
            )

        monkeypatch.setattr(httpx.AsyncClient, "post", fake_post_list)
        with pytest.raises(RuntimeError, match="unexpected response structure"):
            await OpenAIResponsesAdapter().stream(_make_gateway_request())

    @pytest.mark.asyncio
    async def test_handles_malformed_choices_tool_calls_and_usage_safely(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._configure_openai(monkeypatch)
        monkeypatch.setattr(settings, "OPENAI_BASE_URL", "https://api.openai.com/v1/")
        captured_url: list[str] = []

        payload = {
            "id": 12345,
            "output": [
                {"type": "reasoning", "summary": [{"text": "Step 1"}, {"text": 99}]}
            ],
            "choices": [
                {
                    "message": {
                        "content": "Answer",
                        "tool_calls": [
                            "not-a-dict",
                            {"id": "c1", "function": {"name": "", "arguments": "{}"}},
                            {
                                "id": "c2",
                                "function": {
                                    "name": "run_experiment",
                                    "arguments": "[1,2]",
                                },
                            },
                            *[
                                {
                                    "id": f"tc-{idx}",
                                    "function": {
                                        "name": "run_experiment",
                                        "arguments": '{"a": 1}',
                                    },
                                }
                                for idx in range(MAX_TOOL_CALLS + 10)
                            ],
                        ],
                    }
                }
            ],
            "usage": {"prompt_tokens": -5, "completion_tokens": True},
        }

        async def fake_post(
            self: httpx.AsyncClient,
            url: str,
            headers: dict[str, str] | None = None,
            json: dict[str, Any] | None = None,
        ) -> httpx.Response:
            captured_url.append(url)
            return httpx.Response(200, json=payload, request=httpx.Request("POST", url))

        monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
        events = await OpenAIResponsesAdapter().stream(_make_gateway_request())

        assert captured_url == ["https://api.openai.com/v1/chat/completions"]
        assert any(
            isinstance(e, ReasoningSummary) and e.summary == "Step 1" for e in events
        )
        assert any(isinstance(e, MessageDelta) and e.text == "Answer" for e in events)
        tool_events = [e for e in events if isinstance(e, ToolCallProposed)]
        assert len(tool_events) <= MAX_TOOL_CALLS
        assert tool_events[0].call_id == "c2"
        assert tool_events[0].arguments == {}
        usage = next(e for e in events if isinstance(e, Usage))
        assert usage.input_tokens == 0
        assert usage.output_tokens == 0
        completed = next(e for e in events if isinstance(e, Completed))
        assert completed.provider_request_id is None

    @pytest.mark.asyncio
    async def test_handles_empty_choices_and_timeout_errors(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._configure_openai(monkeypatch)

        async def fake_post_empty(
            self: httpx.AsyncClient,
            url: str,
            headers: dict[str, str] | None = None,
            json: dict[str, Any] | None = None,
        ) -> httpx.Response:
            return httpx.Response(
                200,
                json={"id": "req-empty", "choices": [], "usage": None},
                request=httpx.Request("POST", url),
            )

        monkeypatch.setattr(httpx.AsyncClient, "post", fake_post_empty)
        events = await OpenAIResponsesAdapter().stream(_make_gateway_request())
        assert isinstance(events[-1], Completed)
        assert events[-1].provider_request_id == "req-empty"

        async def fake_post_timeout(
            self: httpx.AsyncClient,
            url: str,
            headers: dict[str, str] | None = None,
            json: dict[str, Any] | None = None,
        ) -> httpx.Response:
            raise httpx.ReadTimeout("timed out reading test-openai-key-123")

        monkeypatch.setattr(httpx.AsyncClient, "post", fake_post_timeout)
        with pytest.raises(RuntimeError, match="timed out") as exc_info:
            await OpenAIResponsesAdapter().stream(_make_gateway_request())
        assert "test-openai-key-123" not in str(exc_info.value)


# ---------------------------------------------------------------------------
# FakeAgentModelAdapter Hardening
# ---------------------------------------------------------------------------


class TestFakeAgentModelAdapterHardening:
    def test_rejects_invalid_event_types_and_max_calls(self) -> None:
        with pytest.raises(TypeError, match="Unsupported fake gateway event"):
            FakeAgentModelAdapter(events=cast(Any, ["not-an-event"]))

        for bad_cap in (0, -1, True):
            with pytest.raises(ValueError, match="max_calls"):
                FakeAgentModelAdapter(max_calls=bad_cap)

    @pytest.mark.asyncio
    async def test_defensive_copy_max_calls_and_request_tracking(self) -> None:
        source_events: list[GatewayEvent] = [
            MessageDelta(text="hi"),
            Completed(provider_request_id="r1"),
        ]
        adapter = FakeAgentModelAdapter(events=source_events, max_calls=1)
        source_events.clear()

        req = _make_gateway_request()
        returned = await adapter.stream(req)
        assert len(returned) == 2
        assert adapter.call_count == 1
        assert adapter.requests == (req,)

        with pytest.raises(RuntimeError, match="exhausted"):
            await adapter.stream(req)

        with pytest.raises(TypeError, match="GatewayRequest"):
            await FakeAgentModelAdapter().stream(cast(Any, "bad"))


# ---------------------------------------------------------------------------
# execute_experiment_tool Hardening
# ---------------------------------------------------------------------------


class TestExecuteExperimentToolHardening:
    @pytest.mark.asyncio
    async def test_valid_arguments_delegate_cleanly(self) -> None:
        mock_db = AsyncMock()
        expected = {"id": 9, "status": "queued", "task_id": "celery-9"}
        with patch(
            "app.services.agent.tools.experiments.create_and_enqueue",
            new=AsyncMock(return_value=expected),
        ) as mock_create:
            result = await execute_experiment_tool(
                mock_db,
                user_id=7,
                arguments={
                    "engine_id": " forecast_engine ",
                    "service": "forecasting",
                    "environment_id": 3,
                    "algorithm_ids": ["tide"],
                    "kpi_ids": ["smape"],
                    "forecast_horizon_days": 14,
                    "model_selection": {"tide": "tide_v1"},
                },
            )

        assert result == expected
        mock_create.assert_awaited_once_with(
            mock_db,
            created_by=7,
            environment_id=3,
            engine_id="forecast_engine",
            service="forecasting",
            algorithm_ids=["tide"],
            kpi_ids=["smape"],
            name="Agent Experiment",
            dataset_id=None,
            target_column=None,
            covariate_columns=[],
            forecast_horizon_days=14,
            model_selection={"tide": "tide_v1"},
        )

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("user_id", "arguments", "match"),
        [
            (0, {"engine_id": "e", "service": "forecasting"}, "user_id"),
            (True, {"engine_id": "e", "service": "forecasting"}, "user_id"),
            (1, {"service": "forecasting"}, "engine_id"),
            (1, {"engine_id": "e\r\nx", "service": "forecasting"}, "control"),
            (1, {"engine_id": "e", "service": "unknown"}, "service"),
            (
                1,
                {
                    "engine_id": "e",
                    "service": "forecasting",
                    "environment_id": 0,
                },
                "environment_id",
            ),
            (
                1,
                {
                    "engine_id": "e",
                    "service": "forecasting",
                    "forecast_horizon_days": 0,
                },
                "forecast_horizon_days",
            ),
            (
                1,
                {
                    "engine_id": "e",
                    "service": "forecasting",
                    "forecast_horizon_days": 181,
                },
                "forecast_horizon_days",
            ),
            (
                1,
                {
                    "engine_id": "e",
                    "service": "forecasting",
                    "forecast_horizon_days": float("nan"),
                },
                "forecast_horizon_days",
            ),
            (
                1,
                {
                    "engine_id": "e",
                    "service": "forecasting",
                    "forecast_horizon_days": True,
                },
                "forecast_horizon_days",
            ),
            (
                1,
                {
                    "engine_id": "e",
                    "service": "forecasting",
                    "algorithm_ids": "tide",
                },
                "algorithm_ids",
            ),
            (
                1,
                {
                    "engine_id": "e",
                    "service": "forecasting",
                    "model_selection": {"tide": "../../etc/passwd"},
                },
                "not a path",
            ),
        ],
    )
    async def test_rejects_invalid_arguments(
        self,
        user_id: Any,
        arguments: dict[str, Any],
        match: str,
    ) -> None:
        with pytest.raises(ValueError, match=match):
            await execute_experiment_tool(
                AsyncMock(),
                user_id=user_id,
                arguments=arguments,
            )


# ---------------------------------------------------------------------------
# email_service Hardening
# ---------------------------------------------------------------------------


class TestEmailServiceHardening:
    @pytest.mark.parametrize(
        "bad_email",
        [
            "bob@example.com\r\nBcc: attacker@evil.com",
            "bob@example.com\nCc: attacker@evil.com",
            "bob@example.com\x00evil",
            "not-an-email",
            "bob @example.com",
        ],
    )
    def test_rejects_header_injection_and_malformed_invitee_email(
        self, bad_email: str
    ) -> None:
        with (
            patch.dict("os.environ", _DEFAULT_SMTP_ENV, clear=True),
            patch("app.services.email_service.smtplib.SMTP") as mock_smtp,
            pytest.raises(ValueError, match="invitee_email"),
        ):
            send_invite_email(
                invitee_email=bad_email,
                inviter_name="Alice",
                workspace_name="Grid Lab",
                invite_token="valid-token-123",
            )
        mock_smtp.assert_not_called()

    def test_rejects_header_injection_in_from_email_and_smtp_host(self) -> None:
        bad_from_env = {
            **_DEFAULT_SMTP_ENV,
            "FROM_EMAIL": "noreply@example.com\r\nBcc: evil@example.com",
        }
        with (
            patch.dict("os.environ", bad_from_env, clear=True),
            patch("app.services.email_service.smtplib.SMTP") as mock_smtp,
            pytest.raises(ValueError, match="from_email"),
        ):
            send_invite_email(
                invitee_email="bob@example.com",
                inviter_name="Alice",
                workspace_name="Grid Lab",
                invite_token="valid-token-123",
            )
        mock_smtp.assert_not_called()

        bad_host_env = {**_DEFAULT_SMTP_ENV, "SMTP_HOST": "smtp.example.com\r\n"}
        with (
            patch.dict("os.environ", bad_host_env, clear=True),
            patch("app.services.email_service.smtplib.SMTP") as mock_smtp,
            pytest.raises(ValueError, match="SMTP_HOST"),
        ):
            send_invite_email(
                invitee_email="bob@example.com",
                inviter_name="Alice",
                workspace_name="Grid Lab",
                invite_token="valid-token-123",
            )
        mock_smtp.assert_not_called()

    @pytest.mark.parametrize(
        "bad_token",
        ["", "   ", "tok\r\nBcc:evil", "../admin", "a/b", "a\\b", "tok with space"],
    )
    def test_rejects_unsafe_invite_token(self, bad_token: str) -> None:
        with (
            patch.dict("os.environ", _DEFAULT_SMTP_ENV, clear=True),
            patch("app.services.email_service.smtplib.SMTP") as mock_smtp,
            pytest.raises(ValueError, match="invite_token"),
        ):
            send_invite_email(
                invitee_email="bob@example.com",
                inviter_name="Alice",
                workspace_name="Grid Lab",
                invite_token=bad_token,
            )
        mock_smtp.assert_not_called()

    def test_skips_frontend_url_with_crlf_or_missing_host(self) -> None:
        for bad_url in ("https://app.digires.eu\r\nX-Hdr: 1", "https://"):
            env = {**_DEFAULT_SMTP_ENV, "FRONTEND_URL": bad_url}
            with (
                patch.dict("os.environ", env, clear=True),
                patch("app.services.email_service.smtplib.SMTP") as mock_smtp,
            ):
                send_invite_email(
                    invitee_email="bob@example.com",
                    inviter_name="Alice",
                    workspace_name="Grid Lab",
                    invite_token="valid-token",
                )
            mock_smtp.assert_not_called()

    def test_bounds_smtp_port_timeout_and_enforces_tls_context(self) -> None:
        env = {
            **_DEFAULT_SMTP_ENV,
            "SMTP_PORT": "99999",
            "SMTP_TIMEOUT_SECONDS": "nan",
            "FRONTEND_URL": "https://app.digires.eu/",
        }
        mock_smtp_cls = MagicMock()
        mock_entered = mock_smtp_cls.return_value.__enter__.return_value

        with (
            patch.dict("os.environ", env, clear=True),
            patch("app.services.email_service.smtplib.SMTP", mock_smtp_cls),
        ):
            send_invite_email(
                invitee_email="bob@example.com",
                inviter_name="<b>Alice</b>",
                workspace_name="Lab\r\nInjected",
                invite_token="tok_123-abc",
            )

        mock_smtp_cls.assert_called_once_with("smtp.example.com", 587, timeout=15.0)
        starttls_kwargs = mock_entered.starttls.call_args.kwargs
        assert isinstance(starttls_kwargs["context"], ssl.SSLContext)
        raw_msg = mock_entered.sendmail.call_args[0][2]
        parsed = message_from_string(raw_msg)
        assert "\r" not in parsed["Subject"]
        assert "\n" not in parsed["Subject"]
        html_payload = next(
            p.get_payload(decode=True)
            for p in parsed.walk()
            if p.get_content_type() == "text/html"
        )
        assert isinstance(html_payload, bytes)
        html_part = html_payload.decode("utf-8")
        assert "&lt;b&gt;Alice&lt;/b&gt;" in html_part
        assert "https://app.digires.eu/invites/tok_123-abc/accept" in html_part

    def test_wraps_smtp_error_without_leaking_password(self) -> None:
        mock_smtp_cls = MagicMock()
        mock_smtp_cls.return_value.__enter__.return_value.login.side_effect = (
            smtplib.SMTPAuthenticationError(535, b"auth failed for test-smtp-pass")
        )
        with (
            patch.dict("os.environ", _DEFAULT_SMTP_ENV, clear=True),
            patch("app.services.email_service.smtplib.SMTP", mock_smtp_cls),
            pytest.raises(RuntimeError, match="SMTPAuthenticationError") as exc_info,
        ):
            send_invite_email(
                invitee_email="bob@example.com",
                inviter_name="Alice",
                workspace_name="Grid Lab",
                invite_token="tok123",
            )
        assert "test-smtp-pass" not in str(exc_info.value)


# ---------------------------------------------------------------------------
# NotificationService Hardening & Tenant/Workspace Isolation
# ---------------------------------------------------------------------------


class TestNotificationServiceHardening:
    @pytest.mark.asyncio
    async def test_workspace_isolation_enforced_across_queries_and_updates(
        self,
    ) -> None:
        executed_sql: list[str] = []

        async def fake_execute(stmt: Any) -> MagicMock:
            executed_sql.append(_compile_sql(stmt))
            result = MagicMock()
            result.scalars.return_value.all.return_value = []
            result.scalar_one.return_value = 3
            result.scalar_one_or_none.return_value = None
            return result

        session = AsyncMock()
        session.execute.side_effect = fake_execute

        await NotificationService.list_for_user(
            session, user_id=5, limit=10, unread_only=True, workspace_id=12
        )
        await NotificationService.count_unread(session, user_id=5, workspace_id=12)
        await NotificationService.get_for_user(
            session, user_id=5, notification_id=99, workspace_id=12
        )
        await NotificationService.set_read(
            session, user_id=5, notification_id=99, read=True, workspace_id=12
        )
        await NotificationService.mark_all_read(session, user_id=5, workspace_id=12)

        assert len(executed_sql) == 5
        for sql in executed_sql:
            assert "notifications.user_id = 5" in sql
            assert "notifications.workspace_id = 12" in sql

    @pytest.mark.asyncio
    async def test_rejects_invalid_ids_limit_href_and_control_chars(self) -> None:
        session = AsyncMock()

        with pytest.raises(ValueError, match="user_id"):
            await NotificationService.list_for_user(
                session, user_id=0, limit=10, unread_only=False
            )

        with pytest.raises(ValueError, match="workspace_id"):
            await NotificationService.count_unread(session, user_id=1, workspace_id=-2)

        for bad_limit in (0, -1, 101, True):
            with pytest.raises(ValueError, match="limit"):
                await NotificationService.list_for_user(
                    session, user_id=1, limit=bad_limit, unread_only=False
                )

        for bad_href in ("https://evil.com/phish", "//evil.com", "javascript:alert(1)"):
            with pytest.raises(ValueError, match="metadata.href"):
                await NotificationService.create(
                    session,
                    user_id=1,
                    workspace_id=1,
                    notification_type="experiment.completed",
                    title="Done",
                    body=None,
                    metadata={"href": bad_href},
                )

        with pytest.raises(ValueError, match="control characters"):
            await NotificationService.create(
                session,
                user_id=1,
                workspace_id=1,
                notification_type="experiment.completed",
                title="Bad\r\nTitle",
                body=None,
                metadata={},
            )

    @pytest.mark.asyncio
    async def test_rolls_back_on_sqlalchemy_error(self) -> None:
        session = AsyncMock()
        session.add = MagicMock()
        session.commit.side_effect = OperationalError("stmt", {}, Exception("db down"))

        with pytest.raises(OperationalError):
            await NotificationService.create(
                session,
                user_id=1,
                workspace_id=2,
                notification_type="experiment.completed",
                title="Experiment completed",
                body="Done",
                metadata={"experiment_id": 10},
            )
        session.rollback.assert_awaited_once()


# ---------------------------------------------------------------------------
# experiment_service Hardening
# ---------------------------------------------------------------------------


class TestExperimentServiceHardening:
    def test_default_payload_preserves_honest_tide_contract(self) -> None:
        payload = build_model_comparison_payload()
        assert payload == {
            "models": [
                {
                    "id": "tide",
                    "name": "TiDE",
                    "status": "available",
                    "metrics_available": False,
                    "smape": None,
                    "mae": None,
                    "rmse": None,
                    "r2": None,
                }
            ],
            "best_model": None,
            "dataset": "available_trained_models",
        }

    @pytest.mark.parametrize(
        "bad_val",
        [float("nan"), float("inf"), float("-inf"), True, False, "1.0"],
    )
    def test_validate_metric_value_rejects_non_finite_and_non_numeric(
        self, bad_val: Any
    ) -> None:
        with pytest.raises(ValueError):
            validate_metric_value("mae", bad_val, min_value=0.0)

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"smape": -0.1},
            {"smape": 200.1},
            {"mae": -1.0},
            {"rmse": -0.01},
            {"r2": 1.01},
            {"mae": 5.0, "rmse": 4.0},
        ],
    )
    def test_entry_rejects_out_of_bounds_or_inconsistent_metrics(
        self, kwargs: dict[str, Any]
    ) -> None:
        with pytest.raises(ValueError):
            build_model_comparison_entry(model_id="tide", name="TiDE", **kwargs)

    def test_selects_best_available_model_and_rejects_duplicates(self) -> None:
        payload = build_model_comparison_payload(
            dataset="benchmark_2026",
            measured_models=[
                {
                    "id": "unavailable_best",
                    "name": "Offline",
                    "status": "unavailable",
                    "smape": 1.0,
                    "mae": 0.5,
                    "rmse": 0.7,
                    "r2": 0.99,
                },
                {
                    "id": "tide",
                    "name": "TiDE",
                    "status": "available",
                    "smape": 8.5,
                    "mae": 1.2,
                    "rmse": 1.5,
                    "r2": 0.91,
                },
                {
                    "id": "lightgbm",
                    "name": "LightGBM",
                    "status": "available",
                    "smape": 6.2,
                    "mae": 1.0,
                    "rmse": 1.3,
                    "r2": 0.94,
                },
            ],
        )
        assert payload["best_model"] == "lightgbm"
        assert payload["dataset"] == "benchmark_2026"
        assert all(m["metrics_available"] is True for m in payload["models"])
        assert math.isclose(payload["models"][1]["smape"], 8.5)

        with pytest.raises(ValueError, match="Duplicate model id"):
            build_model_comparison_payload(
                measured_models=[
                    {"id": "tide", "name": "TiDE"},
                    {"id": "tide", "name": "TiDE duplicate"},
                ]
            )
