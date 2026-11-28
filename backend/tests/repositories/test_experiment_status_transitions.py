"""Tests for experiment status transition validation."""

import pytest

from app.models.enums import ExperimentStatus
from app.repositories.experiment_repository import validate_status_transition


def test_validate_status_transition_queued_to_running():
    """QUEUED → RUNNING is valid."""
    validate_status_transition(ExperimentStatus.QUEUED, ExperimentStatus.RUNNING)


def test_validate_status_transition_running_to_completed():
    """RUNNING → COMPLETED is valid."""
    validate_status_transition(ExperimentStatus.RUNNING, ExperimentStatus.COMPLETED)


def test_validate_status_transition_running_to_failed():
    """RUNNING → FAILED is valid."""
    validate_status_transition(ExperimentStatus.RUNNING, ExperimentStatus.FAILED)


def test_validate_status_transition_running_to_cancelled():
    """RUNNING → CANCELLED is valid."""
    validate_status_transition(ExperimentStatus.RUNNING, ExperimentStatus.CANCELLED)


def test_validate_status_transition_queued_to_cancelled():
    """QUEUED → CANCELLED is valid."""
    validate_status_transition(ExperimentStatus.QUEUED, ExperimentStatus.CANCELLED)


def test_validate_status_transition_queued_to_failed():
    """QUEUED → FAILED is valid (for pre-flight failures)."""
    validate_status_transition(ExperimentStatus.QUEUED, ExperimentStatus.FAILED)


def test_validate_status_transition_same_status():
    """Same status → same status is always valid (no-op)."""
    validate_status_transition(ExperimentStatus.QUEUED, ExperimentStatus.QUEUED)
    validate_status_transition(ExperimentStatus.RUNNING, ExperimentStatus.RUNNING)
    validate_status_transition(ExperimentStatus.COMPLETED, ExperimentStatus.COMPLETED)
    validate_status_transition(ExperimentStatus.FAILED, ExperimentStatus.FAILED)
    validate_status_transition(ExperimentStatus.CANCELLED, ExperimentStatus.CANCELLED)


def test_validate_status_transition_queued_to_completed_invalid():
    """QUEUED → COMPLETED is invalid (must go through RUNNING)."""
    with pytest.raises(ValueError) as exc_info:
        validate_status_transition(ExperimentStatus.QUEUED, ExperimentStatus.COMPLETED)

    assert "Invalid status transition: queued → completed" in str(exc_info.value)
    assert "failed" in str(exc_info.value) and "running" in str(exc_info.value)


def test_validate_status_transition_completed_is_terminal():
    """COMPLETED is terminal - no transitions allowed."""
    with pytest.raises(ValueError) as exc_info:
        validate_status_transition(ExperimentStatus.COMPLETED, ExperimentStatus.RUNNING)

    assert "Invalid status transition: completed → running" in str(exc_info.value)
    assert "none (terminal state)" in str(exc_info.value)


def test_validate_status_transition_failed_is_terminal():
    """FAILED is terminal - no transitions allowed."""
    with pytest.raises(ValueError) as exc_info:
        validate_status_transition(ExperimentStatus.FAILED, ExperimentStatus.QUEUED)

    assert "Invalid status transition: failed → queued" in str(exc_info.value)
    assert "none (terminal state)" in str(exc_info.value)


def test_validate_status_transition_completed_to_running_invalid():
    """COMPLETED → RUNNING is invalid (terminal state)."""
    with pytest.raises(ValueError) as exc_info:
        validate_status_transition(ExperimentStatus.COMPLETED, ExperimentStatus.RUNNING)

    assert "Invalid status transition: completed → running" in str(exc_info.value)


def test_validate_status_transition_cancelled_is_terminal():
    """CANCELLED is terminal - no transitions allowed."""
    with pytest.raises(ValueError) as exc_info:
        validate_status_transition(ExperimentStatus.CANCELLED, ExperimentStatus.RUNNING)

    assert "Invalid status transition: cancelled → running" in str(exc_info.value)
    assert "none (terminal state)" in str(exc_info.value)
