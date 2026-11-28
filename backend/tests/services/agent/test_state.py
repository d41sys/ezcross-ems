"""Tests for agent state transition maps."""

from __future__ import annotations

import pytest

from app.models.enums import AgentPlanState, AgentRunState, SpecialistTaskState
from app.services.agent.state import (
    assert_plan_transition,
    assert_run_transition,
    assert_specialist_transition,
)


class TestPlanTransitions:
    def test_collecting_to_valid(self) -> None:
        assert_plan_transition(AgentPlanState.COLLECTING, AgentPlanState.VALID)

    def test_valid_to_proposed(self) -> None:
        assert_plan_transition(AgentPlanState.VALID, AgentPlanState.PROPOSED)

    def test_proposed_to_approved(self) -> None:
        assert_plan_transition(AgentPlanState.PROPOSED, AgentPlanState.APPROVED)

    def test_proposed_to_superseded(self) -> None:
        assert_plan_transition(AgentPlanState.PROPOSED, AgentPlanState.SUPERSEDED)

    def test_approved_to_revoked(self) -> None:
        assert_plan_transition(AgentPlanState.APPROVED, AgentPlanState.REVOKED)

    def test_collecting_to_superseded(self) -> None:
        assert_plan_transition(AgentPlanState.COLLECTING, AgentPlanState.SUPERSEDED)

    def test_same_state_is_noop(self) -> None:
        assert_plan_transition(AgentPlanState.COLLECTING, AgentPlanState.COLLECTING)

    def test_approved_to_proposed_rejects(self) -> None:
        with pytest.raises(ValueError, match="Invalid plan transition"):
            assert_plan_transition(AgentPlanState.APPROVED, AgentPlanState.PROPOSED)

    def test_revoked_to_anything_rejects(self) -> None:
        with pytest.raises(ValueError, match="Invalid plan transition"):
            assert_plan_transition(AgentPlanState.REVOKED, AgentPlanState.APPROVED)


class TestRunTransitions:
    def test_queued_to_running(self) -> None:
        assert_run_transition(AgentRunState.QUEUED, AgentRunState.RUNNING)

    def test_running_to_completed(self) -> None:
        assert_run_transition(AgentRunState.RUNNING, AgentRunState.COMPLETED)

    def test_running_to_failed(self) -> None:
        assert_run_transition(AgentRunState.RUNNING, AgentRunState.FAILED)

    def test_running_to_cancelled(self) -> None:
        assert_run_transition(AgentRunState.RUNNING, AgentRunState.CANCELLED)

    def test_queued_to_cancelled(self) -> None:
        assert_run_transition(AgentRunState.QUEUED, AgentRunState.CANCELLED)

    def test_same_state_is_noop(self) -> None:
        assert_run_transition(AgentRunState.RUNNING, AgentRunState.RUNNING)

    def test_completed_to_running_rejects(self) -> None:
        with pytest.raises(ValueError, match="Invalid run transition"):
            assert_run_transition(AgentRunState.COMPLETED, AgentRunState.RUNNING)

    def test_completed_to_failed_rejects(self) -> None:
        with pytest.raises(ValueError, match="Invalid run transition"):
            assert_run_transition(AgentRunState.COMPLETED, AgentRunState.FAILED)


class TestSpecialistTransitions:
    def test_pending_to_running(self) -> None:
        assert_specialist_transition(
            SpecialistTaskState.PENDING, SpecialistTaskState.RUNNING
        )

    def test_running_to_retrying(self) -> None:
        assert_specialist_transition(
            SpecialistTaskState.RUNNING, SpecialistTaskState.RETRYING
        )

    def test_retrying_to_running(self) -> None:
        assert_specialist_transition(
            SpecialistTaskState.RETRYING, SpecialistTaskState.RUNNING
        )

    def test_running_to_completed(self) -> None:
        assert_specialist_transition(
            SpecialistTaskState.RUNNING, SpecialistTaskState.COMPLETED
        )

    def test_completed_to_consumed(self) -> None:
        assert_specialist_transition(
            SpecialistTaskState.COMPLETED, SpecialistTaskState.CONSUMED
        )

    def test_same_state_is_noop(self) -> None:
        assert_specialist_transition(
            SpecialistTaskState.RUNNING, SpecialistTaskState.RUNNING
        )

    def test_pending_to_completed_rejects(self) -> None:
        with pytest.raises(ValueError, match="Invalid specialist transition"):
            assert_specialist_transition(
                SpecialistTaskState.PENDING, SpecialistTaskState.COMPLETED
            )

    def test_consumed_to_running_rejects(self) -> None:
        with pytest.raises(ValueError, match="Invalid specialist transition"):
            assert_specialist_transition(
                SpecialistTaskState.CONSUMED, SpecialistTaskState.RUNNING
            )
