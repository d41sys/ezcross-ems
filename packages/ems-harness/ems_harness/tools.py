"""Agent tools, the per-task session they act on, and the permission gate.

Design rules (see docs): few tools with one job each; inputs are Pydantic
models (JSON Schema for the provider); errors are structured so the model can
repair them; large data stays in artifacts. Exactly two tools end a task:
``commit_schedule`` and ``report_infeasible``.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError, model_validator

from ems_harness.advisor import Advisor
from ems_harness.artifacts import ArtifactStore, read_slice, run_summary
from ems_harness.playbooks import PlaybookLibrary
from ems_harness.scenario import SERIES_FIELDS, ConstraintKind, Scenario
from ems_harness.solver import solve_dispatch
from ems_harness.store import _SAFE_BRANCH, EditError, ScenarioStore
from ems_harness.validator import execute, summarise_violations

Tier = Literal["allow", "approve", "deny"]


@dataclass(frozen=True)
class HarnessConfig:
    """Switches for ablations. Defaults are the full harness."""

    advisor: bool = True
    enforce_locks: bool = True
    verify_commit: bool = True
    playbooks: bool = True


@dataclass(frozen=True)
class Decision:
    kind: Literal["commit", "infeasible"]
    reason: str
    run_id: str | None = None
    scenario: Scenario | None = None
    blocking: tuple[str, ...] = ()
    charge_kw: tuple[float, ...] = ()
    discharge_kw: tuple[float, ...] = ()


@dataclass
class Session:
    task_id: str
    decision_time: datetime
    store: ScenarioStore
    config: HarnessConfig = field(default_factory=HarnessConfig)
    artifacts: ArtifactStore = field(default_factory=ArtifactStore)
    advisor: Advisor = field(default_factory=Advisor)
    library: PlaybookLibrary | None = None
    decision: Decision | None = None

    @classmethod
    def start(
        cls,
        task_id: str,
        scenario: Scenario,
        config: HarnessConfig | None = None,
        library: PlaybookLibrary | None = None,
    ) -> Session:
        cfg = config or HarnessConfig()
        store = ScenarioStore(base=scenario, enforce_locks=cfg.enforce_locks)
        return cls(task_id, scenario.start, store, cfg, library=library if cfg.playbooks else None)


@dataclass(frozen=True)
class ToolResult:
    content: str
    ok: bool = True
    terminal: bool = False
    advisories: tuple[str, ...] = ()


def _ok(payload: object, advisories: list[str] | None = None, terminal: bool = False) -> ToolResult:
    text = payload if isinstance(payload, str) else json.dumps(payload, separators=(",", ":"), default=str)
    return ToolResult(text, True, terminal, tuple(advisories or ()))


def _err(code: str, message: str, hint: str = "") -> ToolResult:
    body = {"error": code, "message": message}
    if hint:
        body["hint"] = hint
    return ToolResult(json.dumps(body), ok=False)


# ── Inputs ────────────────────────────────────────────────────────────────────


class NoArgs(BaseModel):
    pass


class ReadSeries(BaseModel):
    field: Literal["demand_kw", "pv_kw", "import_price", "export_price"]
    start: str = Field(default="00:00", description="HH:MM or YYYY-MM-DD HH:MM")
    end: str = Field(default="24:00", description="exclusive; HH:MM, 24:00 or YYYY-MM-DD HH:MM")


class EditConstraint(BaseModel):
    id: str
    tag: str = Field(description="4-hex tag from the last read_scenario, e.g. 1A2B")
    value: float | None = None
    start: str | None = Field(default=None, description="new window start (HH:MM)")
    end: str | None = Field(default=None, description="new window end, exclusive (HH:MM or 24:00)")

    @model_validator(mode="after")
    def _check_finite(self) -> EditConstraint:
        if self.value is not None and not math.isfinite(self.value):
            raise ValueError("value must be finite")
        return self


class AddConstraint(BaseModel):
    kind: ConstraintKind
    value: float = Field(description="kW for caps, fraction 0-1 for SoC kinds, ignored for battery_outage")
    start: str = "00:00"
    end: str = "24:00"
    note: str = Field(default="", description="why: source of the instruction or event")

    @model_validator(mode="after")
    def _check_finite(self) -> AddConstraint:
        if not math.isfinite(self.value):
            raise ValueError("value must be finite")
        return self


class RemoveConstraint(BaseModel):
    id: str
    tag: str


class ReadArtifact(BaseModel):
    run_id: str
    field: Literal["grid_import_kw", "grid_export_kw", "charge_kw", "discharge_kw", "soc_kwh", "curtail_kw"]
    start: str = "00:00"
    end: str = "24:00"


class CommitSchedule(BaseModel):
    run_id: str
    rationale: str = Field(description="one or two sentences for the operator log")


class ReportInfeasible(BaseModel):
    reason: str
    blocking_constraints: list[str] = Field(default_factory=list, description="constraint ids that make it infeasible")


class Branch(BaseModel):
    op: Literal["fork", "switch"]
    name: str = Field(pattern=r"^[a-z0-9][a-z0-9_\-]{0,31}$")

    @model_validator(mode="after")
    def _check_safe_branch(self) -> Branch:
        if not _SAFE_BRANCH.match(self.name):
            raise ValueError("branch name must be 1-32 chars of [a-z0-9_-], starting with [a-z0-9]")
        return self


class ReadPlaybook(BaseModel):
    name: str | None = Field(default=None, description="omit to list available playbooks")


class ProposePlaybook(BaseModel):
    title: str
    when: str = Field(description="trigger: the situation this procedure applies to")
    procedure: str = Field(description="numbered steps, generic (no task-specific numbers)")

    @model_validator(mode="after")
    def _check_non_empty(self) -> ProposePlaybook:
        if not self.title.strip() or not self.when.strip() or not self.procedure.strip():
            raise ValueError("title, when, and procedure must be non-empty")
        return self


# ── Handlers ──────────────────────────────────────────────────────────────────


def _render_scenario(s: Session) -> str:
    sc = s.store.current
    f = sc.forecast
    b = sc.battery

    def rng(values: tuple[float, ...], unit: str) -> str:
        peak = max(range(len(values)), key=values.__getitem__)
        return f"{min(values):.2f}–{max(values):.2f} {unit} (max at {sc.step_label(peak)[-5:]})"

    lines = [
        (
            f"site {sc.site_id}; decision time {sc.step_label(0)}; step {sc.step_minutes} min; "
            f"horizon {sc.horizon} steps to {sc.step_label(sc.horizon)}"
        ),
        f"scenario #{sc.tag} (branch {s.store.active}, version {s.store.version}; branches: {', '.join(sorted(s.store.branches))})",
        (
            f"battery {b.capacity_kwh:.0f} kWh, charge {b.max_charge_kw:.0f} kW, discharge {b.max_discharge_kw:.0f} kW, "
            f"eff {b.charge_efficiency}/{b.discharge_efficiency}, initial SoC {b.initial_soc_frac:.2f}"
        ),
        "constraints:",
    ]
    for c in sc.constraints:
        end_step = c.end if c.end is not None else sc.horizon
        end = "24:00" if end_step == sc.horizon else sc.step_label(end_step)[-5:]
        lock = "HARD (locked)" if c.hard else "soft"
        value = "" if c.kind == "battery_outage" else f" {c.value:g}"
        note = f" — {c.note}" if c.note else ""
        lines.append(f"  [{c.id}#{c.tag}] {c.kind}{value} {sc.step_label(c.start)[-5:]}–{end} {lock}{note}")
    if not sc.constraints:
        lines.append("  (none)")
    lines.append(
        "forecast: demand "
        + rng(f.demand_kw, "kW")
        + "; pv "
        + rng(f.pv_kw, "kW")
        + "; import price "
        + rng(f.import_price, "EUR/kWh")
        + "; export price "
        + rng(f.export_price, "EUR/kWh")
    )
    if s.library is not None:
        books = s.library.active(before=s.decision_time)
        if books:
            lines.append("playbooks: " + "; ".join(f"{p.name} (when {p.when})" for p in books))
    return "\n".join(lines)


def _window(sc: Scenario, start: str, end: str) -> tuple[int, int]:
    a, b = sc.parse_time(start), sc.parse_time(end)
    if b <= a:
        raise ValueError(f"empty window {start}–{end}")
    return a, b


def h_read_scenario(s: Session, _: NoArgs) -> ToolResult:
    return _ok(_render_scenario(s))


def h_read_series(s: Session, a: ReadSeries) -> ToolResult:
    sc = s.store.current
    start, end = _window(sc, a.start, a.end)
    end = min(end, start + 96)
    values = getattr(sc.forecast, a.field)[start:end]
    return _ok(
        {"field": a.field, "from": sc.step_label(start), "step_minutes": sc.step_minutes, "values": [round(v, 3) for v in values]}
    )


def h_edit_constraint(s: Session, a: EditConstraint) -> ToolResult:
    sc = s.store.current
    start = sc.parse_time(a.start) if a.start is not None else None
    end = sc.parse_time(a.end) if a.end is not None else None
    new = s.store.edit(a.id, a.tag, value=a.value, start=start, end=end)
    return _ok({"updated": f"{new.id}#{new.tag}", "scenario": f"#{s.store.current.tag}"})


def h_add_constraint(s: Session, a: AddConstraint) -> ToolResult:
    start, end = _window(s.store.current, a.start, a.end)
    new = s.store.add(a.kind, a.value, start, None if end >= s.store.current.horizon else end, a.note)
    return _ok({"added": f"{new.id}#{new.tag}", "scenario": f"#{s.store.current.tag}"})


def h_remove_constraint(s: Session, a: RemoveConstraint) -> ToolResult:
    s.store.remove(a.id, a.tag)
    return _ok({"removed": a.id, "scenario": f"#{s.store.current.tag}"})


def h_run_dispatch(s: Session, _: NoArgs) -> ToolResult:
    sc = s.store.current
    previous = s.artifacts.latest(s.store.active)
    run = s.artifacts.put(s.store.active, sc, solve_dispatch(sc, sc.forecast))
    advisories = s.advisor.after_run(run, previous) if s.config.advisor else []
    summary = run_summary(run)
    if not s.config.advisor:
        summary.pop("binding", None)  # physics feedback belongs to the advisor ablation
    return _ok(summary, advisories)


def h_read_artifact(s: Session, a: ReadArtifact) -> ToolResult:
    run = s.artifacts.get(a.run_id)
    if run is None or run.dispatch.status != "optimal":
        return _err("unknown_run", f"{a.run_id} has no optimal schedule", "use a run_id returned by run_dispatch")
    start, end = _window(run.scenario, a.start, a.end)
    return _ok(read_slice(run, a.field, start, end))


def h_commit_schedule(s: Session, a: CommitSchedule) -> ToolResult:
    run = s.artifacts.get(a.run_id)
    if run is None or run.dispatch.status != "optimal":
        return _err("unknown_run", f"{a.run_id} has no optimal schedule", "run_dispatch first")
    current = s.store.branches[run.branch][-1]
    if s.config.verify_commit:
        if run.scenario_tag != current.tag:
            return _err(
                "stale_run",
                f"{a.run_id} was solved on #{run.scenario_tag}; branch {run.branch} is now #{current.tag}",
                "run_dispatch again after your last edit",
            )
        check = execute(current, current.forecast, run.dispatch.charge_kw, run.dispatch.discharge_kw)
        if not check.ok:
            return ToolResult(
                json.dumps({"error": "validation_failed", "violations": summarise_violations(current, check.violations)}),
                ok=False,
                advisories=tuple(s.advisor.after_validation(current, check)) if s.config.advisor else (),
            )
    s.decision = Decision(
        "commit",
        a.rationale,
        a.run_id,
        current,
        charge_kw=tuple(float(v) for v in run.dispatch.charge_kw),
        discharge_kw=tuple(float(v) for v in run.dispatch.discharge_kw),
    )
    return _ok({"committed": a.run_id, "branch": run.branch, "scenario": f"#{current.tag}"}, terminal=True)


def h_report_infeasible(s: Session, a: ReportInfeasible) -> ToolResult:
    s.decision = Decision("infeasible", a.reason, scenario=s.store.current, blocking=tuple(a.blocking_constraints))
    return _ok({"reported": "infeasible"}, terminal=True)


def h_branch(s: Session, a: Branch) -> ToolResult:
    (s.store.fork if a.op == "fork" else s.store.switch)(a.name)
    return _ok({"active_branch": s.store.active, "scenario": f"#{s.store.current.tag}"})


def h_read_playbook(s: Session, a: ReadPlaybook) -> ToolResult:
    books = s.library.active(before=s.decision_time) if s.library else []
    if a.name is None:
        return _ok({"playbooks": [{"name": b.name, "when": b.when} for b in books]})
    book = next((b for b in books if b.name == a.name), None)
    if book is None:
        return _err("unknown_playbook", f"no active playbook {a.name!r}", "call read_playbook without a name to list")
    return _ok(f"# {book.name}\nwhen: {book.when}\n\n{book.procedure}")


def h_propose_playbook(s: Session, a: ProposePlaybook) -> ToolResult:
    if s.library is None:
        return _err("disabled", "playbooks are disabled for this session")
    book = s.library.propose(a.title, a.when, a.procedure, s.task_id, s.decision_time)
    return _ok({"candidate": book.name, "status": "pending admission by replay; not active yet"})


# ── Registry and gate ─────────────────────────────────────────────────────────


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    model: type[BaseModel]
    handler: Callable[[Session, Any], ToolResult]
    tier: Tier = "allow"
    needs_library: bool = False

    def schema(self) -> dict[str, Any]:
        params = self.model.model_json_schema()
        params.pop("title", None)
        return {"type": "function", "function": {"name": self.name, "description": self.description, "parameters": params}}


TOOLS: tuple[ToolSpec, ...] = (
    ToolSpec("read_scenario", "Show site, battery, all constraints as [id#TAG] and a forecast summary.", NoArgs, h_read_scenario),
    ToolSpec("read_series", "Read up to 96 forecast values of one series.", ReadSeries, h_read_series),
    ToolSpec(
        "edit_constraint",
        "Change value or window of a soft constraint. Needs its current tag.",
        EditConstraint,
        h_edit_constraint,
    ),
    ToolSpec(
        "add_constraint",
        "Add a constraint from an instruction or event (DSO cap, outage, reserve).",
        AddConstraint,
        h_add_constraint,
    ),
    ToolSpec("remove_constraint", "Remove a soft constraint. Needs its current tag.", RemoveConstraint, h_remove_constraint),
    ToolSpec(
        "run_dispatch",
        "Optimise the battery schedule for the current scenario on the forecast. Returns KPIs and binding windows.",
        NoArgs,
        h_run_dispatch,
    ),
    ToolSpec("read_artifact", "Read up to 96 values of a run's schedule series.", ReadArtifact, h_read_artifact),
    ToolSpec(
        "commit_schedule",
        "Commit a run as the operating schedule. Ends the task. Rejected if stale or if it violates a constraint.",
        CommitSchedule,
        h_commit_schedule,
        tier="approve",
    ),
    ToolSpec(
        "report_infeasible",
        "Report that the request cannot be met without breaking a hard constraint. Ends the task.",
        ReportInfeasible,
        h_report_infeasible,
    ),
    ToolSpec("branch", "Fork the scenario to try an alternative, or switch between branches.", Branch, h_branch),
    ToolSpec(
        "read_playbook", "List playbooks (no name) or read one procedure.", ReadPlaybook, h_read_playbook, needs_library=True
    ),
    ToolSpec(
        "propose_playbook",
        "After solving a non-trivial incident, propose a reusable procedure. Admission happens offline.",
        ProposePlaybook,
        h_propose_playbook,
        needs_library=True,
    ),
)


@dataclass(frozen=True)
class Gate:
    """Permission gate. ``approve`` tools ask ``approver``; shadow mode auto-approves."""

    overrides: dict[str, Tier] = field(default_factory=dict)
    approver: Callable[[str, dict[str, Any]], bool] = lambda _name, _args: True

    def tier(self, spec: ToolSpec) -> Tier:
        return self.overrides.get(spec.name, spec.tier)

    def check(self, spec: ToolSpec, args: dict[str, Any]) -> str | None:
        tier = self.tier(spec)
        if tier == "deny":
            return f"{spec.name} is not permitted in this deployment"
        if tier == "approve" and not self.approver(spec.name, args):
            return f"operator declined {spec.name}"
        return None


def toolset(session: Session) -> list[ToolSpec]:
    return [t for t in TOOLS if not t.needs_library or session.library is not None]


def _reject_non_finite(token: str) -> Any:
    raise ValueError(f"non-finite JSON constant {token!r} is not allowed")


def dispatch_tool(session: Session, gate: Gate, name: str, raw_arguments: str) -> ToolResult:
    spec = next((t for t in toolset(session) if t.name == name), None)
    if spec is None:
        return _err("unknown_tool", f"no tool {name!r}")
    try:
        args = json.loads(raw_arguments or "{}", parse_constant=_reject_non_finite)
        if not isinstance(args, dict):
            return _err("invalid_arguments", "arguments must be a JSON object", "fix the arguments to match the schema")
        parsed = spec.model.model_validate(args)
    except (json.JSONDecodeError, ValidationError, ValueError) as exc:
        detail = exc.errors()[0] if isinstance(exc, ValidationError) else {"msg": str(exc)}
        return _err("invalid_arguments", json.dumps(detail, default=str)[:300], "fix the arguments to match the schema")
    try:
        denied = gate.check(spec, args)
    except Exception as exc:  # noqa: BLE001
        return _err("tool_error", f"gate error ({type(exc).__name__}): {exc}")
    if denied:
        return _err("denied", denied)
    try:
        return spec.handler(session, parsed)
    except EditError as exc:
        return ToolResult(json.dumps(exc.as_dict()), ok=False)
    except (ValueError, KeyError) as exc:
        return _err("bad_request", str(exc).strip("'\""))
    except Exception as exc:  # noqa: BLE001
        return _err("tool_error", f"{type(exc).__name__}: {exc}")


__all__ = ["SERIES_FIELDS", "TOOLS", "Decision", "Gate", "HarnessConfig", "Session", "ToolResult", "dispatch_tool", "toolset"]
