"""Errors every kind of run can end with."""

from __future__ import annotations


class RunStoppedError(RuntimeError):
    """The worker was killed during a run, and Celery handed the same run out again."""

    def __init__(self) -> None:
        super().__init__("The run was stopped before it finished. Start it again.")
