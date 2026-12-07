"""Versioned scenario store with hash-anchored edits, locked hard constraints and branches.

Edits must quote the tag the agent last read (optimistic concurrency, as in
hashline editing). A stale tag, a locked constraint or an invalid window is
rejected with a structured :class:`EditError` the model can act on.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from pydantic import ValidationError

from ems_harness.scenario import Constraint, ConstraintKind, Scenario

_SAFE_BRANCH = re.compile(r"\A[a-z0-9][a-z0-9_\-]{0,31}\Z")
_BRANCH_HINT = "use 1-32 chars of [a-z0-9_-], starting with [a-z0-9]"
_SAFE_CONSTRAINT_ID = re.compile(r"\A[a-z0-9][a-z0-9_.\-]{0,63}\Z")


class EditError(Exception):
    def __init__(self, code: str, message: str, hint: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint

    def as_dict(self) -> dict[str, str]:
        out = {"error": self.code, "message": self.message}
        if self.hint:
            out["hint"] = self.hint
        return out


@dataclass
class ScenarioStore:
    """Holds the scenario history per branch. ``main`` starts from the task scenario."""

    base: Scenario
    branches: dict[str, list[Scenario]] = field(default_factory=dict)
    active: str = "main"
    enforce_locks: bool = True
    _agent_seq: int = 0

    def __post_init__(self) -> None:
        if not _SAFE_BRANCH.match(self.active):
            raise EditError("invalid_branch", f"invalid branch name {self.active!r}", _BRANCH_HINT)
        self.branches.setdefault(self.active, [self.base])

    @property
    def current(self) -> Scenario:
        return self.branches[self.active][-1]

    @property
    def version(self) -> int:
        return len(self.branches[self.active]) - 1

    def _commit(self, constraints: tuple[Constraint, ...]) -> Scenario:
        try:
            scenario = self.current.model_copy(update={"constraints": constraints})
            scenario = Scenario.model_validate(scenario.model_dump())
        except ValidationError as exc:
            raise EditError("invalid_scenario", str(exc.errors()[0]["msg"])) from exc
        self.branches[self.active].append(scenario)
        return scenario

    def _require(self, constraint_id: str, tag: str) -> Constraint:
        if not constraint_id or "\x00" in constraint_id or ".." in constraint_id or not _SAFE_CONSTRAINT_ID.match(constraint_id):
            raise EditError("invalid_constraint_id", f"unsafe constraint id {constraint_id!r}", "call read_scenario")
        found = self.current.constraint(constraint_id)
        if found is None:
            raise EditError("unknown_constraint", f"no constraint {constraint_id!r}", "call read_scenario")
        if found.tag != tag.upper():
            raise EditError(
                "stale_tag",
                f"{constraint_id} is #{found.tag}, you sent #{tag}",
                "re-read the scenario and retry with the current tag",
            )
        if found.hard and self.enforce_locks:
            raise EditError(
                "locked",
                f"{constraint_id} is a hard constraint and cannot be changed",
                "plan within it, or call report_infeasible if the request requires breaking it",
            )
        return found

    def edit(
        self,
        constraint_id: str,
        tag: str,
        *,
        value: float | None = None,
        start: int | None = None,
        end: int | None = None,
    ) -> Constraint:
        old = self._require(constraint_id, tag)
        updates: dict[str, object] = {}
        if value is not None:
            updates["value"] = value
        if start is not None:
            updates["start"] = start
        if end is not None:
            updates["end"] = end
        if not updates:
            raise EditError("empty_edit", "nothing to change", "pass value, start or end")
        try:
            new = Constraint.model_validate({**old.model_dump(), **updates})
        except ValidationError as exc:
            raise EditError("invalid_scenario", str(exc.errors()[0]["msg"])) from exc
        constraints = tuple(new if c.id == constraint_id else c for c in self.current.constraints)
        self._commit(constraints)
        return new

    def add(self, kind: ConstraintKind, value: float, start: int, end: int | None, note: str) -> Constraint:
        existing_ids = {c.id for c in self.current.constraints}
        seq = self._agent_seq + 1
        while f"agent.{kind}.{seq}" in existing_ids:
            seq += 1
        try:
            new = Constraint(id=f"agent.{kind}.{seq}", kind=kind, value=value, start=start, end=end, note=note)
        except ValidationError as exc:
            raise EditError("invalid_scenario", str(exc.errors()[0]["msg"])) from exc
        self._commit((*self.current.constraints, new))
        self._agent_seq = seq
        return new

    def remove(self, constraint_id: str, tag: str) -> None:
        self._require(constraint_id, tag)
        self._commit(tuple(c for c in self.current.constraints if c.id != constraint_id))

    def fork(self, name: str) -> None:
        if not name or "\x00" in name or not _SAFE_BRANCH.match(name):
            raise EditError("invalid_branch", f"invalid branch name {name!r}", _BRANCH_HINT)
        if name in self.branches:
            raise EditError("branch_exists", f"branch {name!r} exists", "use branch op='switch'")
        self.branches[name] = [self.current]
        self.active = name

    def switch(self, name: str) -> None:
        if not name or "\x00" in name or not _SAFE_BRANCH.match(name):
            raise EditError("invalid_branch", f"invalid branch name {name!r}", _BRANCH_HINT)
        if name not in self.branches:
            raise EditError("unknown_branch", f"no branch {name!r}", f"branches: {sorted(self.branches)}")
        self.active = name
