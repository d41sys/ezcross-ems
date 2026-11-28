"""Tests for the experiment tool — approval/hash/idempotency."""

from __future__ import annotations

import pytest

from app.services.agent.tool_registry import (
    get_tool_definition,
    is_tool_allowed,
)


class TestToolRegistry:
    def test_run_experiment_is_registered(self) -> None:
        tool = get_tool_definition("run_experiment")
        assert tool is not None
        assert tool.authorization == "user_action"

    def test_run_experiment_in_lead_profile(self) -> None:
        assert is_tool_allowed("run_experiment", "lead")

    def test_run_experiment_not_in_specialist_profile(self) -> None:
        assert not is_tool_allowed("run_experiment", "specialist")

    def test_unknown_tool_rejected(self) -> None:
        assert get_tool_definition("drop_database") is None
        assert not is_tool_allowed("drop_database", "lead")

    def test_evidence_tools_in_evidence_summarizer(self) -> None:
        assert is_tool_allowed("get_explanation_artifact", "evidence_summarizer")
        assert is_tool_allowed("get_evidence_block", "evidence_summarizer")


class TestOrchestratorToolExecution:
    @pytest.mark.asyncio
    async def test_tool_exec_emits_real_args_and_result(self) -> None:
        from unittest.mock import AsyncMock, patch

        from app.services.agent.contracts import ToolCallProposed
        from app.services.agent.orchestrator import _execute_tool

        db = AsyncMock()
        tool_call = ToolCallProposed(
            call_id="call-123",
            name="run_experiment",
            arguments={
                "service": "forecasting",
                "engine_id": "highs",
                "algorithm_ids": ["tide"],
                "kpi_ids": ["rmse"],
            },
        )

        with (
            patch(
                "app.services.experiment_command_service.create_and_enqueue",
                new_callable=AsyncMock,
            ) as mock_create,
            patch(
                "app.services.agent.orchestrator.append_event",
                new_callable=AsyncMock,
            ) as mock_append,
        ):
            mock_create.return_value = {
                "id": 42,
                "task_id": "task-uuid-1",
                "status": "queued",
            }

            await _execute_tool(
                db, tool_call, run_id=1, conversation_id=1, user_id=1, workspace_id=1
            )

            # tool_exec event emitted
            exec_call = [
                c for c in mock_append.call_args_list if c.args[3] == "tool_exec"
            ]
            assert len(exec_call) == 1
            payload = exec_call[0].args[4]
            assert payload["tool"] == "run_experiment"
            assert payload["arguments"] == tool_call.arguments
            assert payload["result"] == {
                "id": 42,
                "task_id": "task-uuid-1",
                "status": "queued",
            }
            assert payload["success"] is True
            assert isinstance(payload["duration_s"], float)
            assert payload["duration_s"] >= 0

            # No fake file diff event emitted
            diff_calls = [
                c for c in mock_append.call_args_list if c.args[3] == "file_diff"
            ]
            assert len(diff_calls) == 0

    @pytest.mark.asyncio
    async def test_tool_failure_emits_safe_error_without_leak(self) -> None:
        from unittest.mock import AsyncMock, patch

        from app.services.agent.contracts import ToolCallProposed
        from app.services.agent.orchestrator import _execute_tool

        db = AsyncMock()
        tool_call = ToolCallProposed(
            call_id="call-456",
            name="run_experiment",
            arguments={"service": "forecasting"},
        )

        with (
            patch(
                "app.services.experiment_command_service.create_and_enqueue",
                new_callable=AsyncMock,
            ) as mock_create,
            patch(
                "app.services.agent.orchestrator.append_event",
                new_callable=AsyncMock,
            ) as mock_append,
        ):
            mock_create.side_effect = RuntimeError(
                "sensitive internal database connection string: postgresql://secret:pass@host/db"
            )

            await _execute_tool(
                db, tool_call, run_id=1, conversation_id=1, user_id=1, workspace_id=1
            )

            exec_calls = [
                c for c in mock_append.call_args_list if c.args[3] == "tool_exec"
            ]
            assert len(exec_calls) == 1
            payload = exec_calls[0].args[4]
            assert payload["success"] is False
            assert payload["error"] == "Tool execution failed"
            assert payload["error_code"] == "RuntimeError"
            # Ensure sensitive exception details are NEVER leaked into events
            assert "sensitive" not in str(payload)
            assert "secret" not in str(payload)
