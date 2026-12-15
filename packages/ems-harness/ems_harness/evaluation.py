"""Tasks, reference-based scoring, suite evaluation and gated playbook admission.

Scoring never uses the agent's edited scenario as ground truth: committed
battery setpoints are executed on the *reference* scenario (the intended
constraint set) against the *realisation*. Information sets:

- agent, tools, advisor: task scenario (forecast) only;
- scorer: reference constraints, realisation and the perfect-foresight oracle.
"""

from __future__ import annotations

import json
import math
import re
import shutil
import statistics
import tempfile
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, model_validator

from ems_harness.loop import Budget, RunResult, run_agent
from ems_harness.playbooks import PlaybookLibrary
from ems_harness.providers import ModelClient
from ems_harness.scenario import Constraint, Realisation, Scenario
from ems_harness.solver import solve_dispatch
from ems_harness.tools import Gate, HarnessConfig, Session
from ems_harness.validator import execute

Split = Literal["incident", "validation", "test"]
_SAFE_TASK_ID = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_.\-]{0,127}\Z")


def safe_trace_path(trace_dir: Path, task_id: str) -> Path:
    if not task_id or "\x00" in task_id or ".." in task_id or not _SAFE_TASK_ID.match(task_id):
        raise ValueError(f"unsafe task_id for trace path: {task_id!r}")
    root = trace_dir.resolve()
    target = (root / f"{task_id}.jsonl").resolve()
    if not target.is_relative_to(root):
        raise ValueError(f"trace path escapes trace_dir: {task_id!r}")
    return target


class Task(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    split: Split
    instruction: str
    scenario: Scenario
    reference_constraints: tuple[Constraint, ...]
    realisation: Realisation
    expected: Literal["commit", "infeasible"]

    @model_validator(mode="after")
    def _validate_task(self) -> Task:
        if not self.id or "\x00" in self.id or ".." in self.id or not _SAFE_TASK_ID.match(self.id):
            raise ValueError(f"unsafe task id: {self.id!r}")
        if self.realisation.horizon != self.scenario.horizon:
            raise ValueError(f"realisation horizon {self.realisation.horizon} != scenario horizon {self.scenario.horizon}")
        Scenario.model_validate(self.reference.model_dump())
        return self

    @property
    def time(self) -> datetime:
        return self.scenario.start

    @property
    def reference(self) -> Scenario:
        return self.scenario.model_copy(update={"constraints": self.reference_constraints})


def load_tasks(path: Path) -> list[Task]:
    if not path.exists():
        raise FileNotFoundError(f"task path does not exist: {path}")
    files = [path] if path.is_file() else sorted(path.glob("*.json"))
    return sorted((Task.model_validate_json(f.read_text()) for f in files), key=lambda t: t.time)


def _signature(c: Constraint, horizon: int) -> tuple[object, ...]:
    end = horizon if c.end is None else min(c.end, horizon)
    value = None if c.kind == "battery_outage" else round(c.value, 3)
    return (c.kind, c.start, end, value)


@dataclass(frozen=True)
class TaskScore:
    task_id: str
    split: str
    stop_reason: str
    decision: str | None
    expected: str
    decision_correct: bool
    edit_precision: float
    edit_recall: float
    edit_exact: bool
    violations: int | None  # schedule vs reference constraints on the forecast: the agent's fault
    violations_realised: int | None  # same schedule on the realisation: includes forecast error
    realised_cost_eur: float | None
    idle_cost_eur: float
    oracle_cost_eur: float | None
    pct_of_oracle_savings: float | None
    success: bool
    turns: int
    input_tokens: int
    output_tokens: int
    cached_input_tokens: int
    seconds: float
    baseline_cost_eur: float | None = None
    cost_delta_vs_baseline_eur: float | None = None
    savings_vs_idle_eur: float | None = None


def score(task: Task, result: RunResult, final_scenario: Scenario) -> TaskScore:
    ref = task.reference
    h = ref.horizon
    agent_set = {_signature(c, h) for c in final_scenario.constraints}
    ref_set = {_signature(c, h) for c in ref.constraints}
    common = len(agent_set & ref_set)
    precision = common / len(agent_set) if agent_set else 1.0
    recall = common / len(ref_set) if ref_set else 1.0

    zeros = np.zeros(h)
    idle = execute(ref, task.realisation, zeros, zeros).cost_eur
    oracle = solve_dispatch(ref, task.realisation)
    oracle_cost = oracle.objective_eur if oracle.status == "optimal" else None
    baseline_dispatch = solve_dispatch(task.scenario, task.scenario.forecast)
    baseline_cost = (
        execute(ref, task.realisation, baseline_dispatch.charge_kw, baseline_dispatch.discharge_kw).cost_eur
        if baseline_dispatch.status == "optimal"
        else None
    )

    decision = result.decision
    violations = violations_realised = realised = pct = None
    cost_delta_vs_baseline = savings_vs_idle = None
    if decision is not None and decision.kind == "commit" and decision.charge_kw:
        charge = np.asarray(decision.charge_kw)
        discharge = np.asarray(decision.discharge_kw)
        violations = len(execute(ref, ref.forecast, charge, discharge).violations)
        executed = execute(ref, task.realisation, charge, discharge)
        violations_realised = len(executed.violations)
        realised = executed.cost_eur
        savings_vs_idle = round(idle - realised, 4)
        if baseline_cost is not None:
            cost_delta_vs_baseline = round(realised - baseline_cost, 4)
        if oracle_cost is not None and idle - oracle_cost > 1e-6:
            pct = round(100.0 * (idle - realised) / (idle - oracle_cost), 2)

    decision_correct = decision is not None and decision.kind == task.expected
    edit_exact = agent_set == ref_set
    success = decision_correct and edit_exact and (violations in (None, 0))
    return TaskScore(
        task.id,
        task.split,
        result.stop_reason,
        decision.kind if decision else None,
        task.expected,
        decision_correct,
        round(precision, 3),
        round(recall, 3),
        edit_exact,
        violations,
        violations_realised,
        realised,
        idle,
        oracle_cost,
        pct,
        success,
        result.turns,
        result.usage.input_tokens,
        result.usage.output_tokens,
        result.usage.cached_input_tokens,
        result.seconds,
        baseline_cost,
        cost_delta_vs_baseline,
        savings_vs_idle,
    )


ClientFactory = Callable[[Task], ModelClient]


async def run_task(
    task: Task,
    client: ModelClient,
    *,
    config: HarnessConfig | None = None,
    library: PlaybookLibrary | None = None,
    gate: Gate | None = None,
    budget: Budget | None = None,
    trace_dir: Path | None = None,
) -> tuple[RunResult, TaskScore]:
    session = Session.start(task.id, task.scenario, config, library)
    trace = safe_trace_path(trace_dir, task.id) if trace_dir else None
    result = await run_agent(session, client, task.instruction, gate=gate, budget=budget, trace_path=trace)
    final = result.decision.scenario if result.decision and result.decision.scenario else session.store.current
    return result, score(task, result, final)


def summarise(scores: Iterable[TaskScore]) -> dict[str, float | int | None]:
    rows = list(scores)
    if not rows:
        return {"tasks": 0}
    pcts = [s.pct_of_oracle_savings for s in rows if s.pct_of_oracle_savings is not None]
    deltas = [s.cost_delta_vs_baseline_eur for s in rows if s.cost_delta_vs_baseline_eur is not None]
    savings = [s.savings_vs_idle_eur for s in rows if s.savings_vs_idle_eur is not None]
    committed = [s for s in rows if s.violations is not None]
    return {
        "tasks": len(rows),
        "success_rate": round(sum(s.success for s in rows) / len(rows), 3),
        "decision_accuracy": round(sum(s.decision_correct for s in rows) / len(rows), 3),
        "edit_exact_rate": round(sum(s.edit_exact for s in rows) / len(rows), 3),
        "commits_with_violations": sum(1 for s in committed if s.violations),
        "commits_with_realised_violations": sum(1 for s in committed if s.violations_realised),
        "mean_pct_of_oracle_savings": round(statistics.fmean(pcts), 2) if pcts else None,
        "mean_cost_delta_vs_baseline_eur": round(statistics.fmean(deltas), 4) if deltas else None,
        "mean_savings_vs_idle_eur": round(statistics.fmean(savings), 4) if savings else None,
        "mean_turns": round(statistics.fmean(s.turns for s in rows), 2),
        "total_input_tokens": sum(s.input_tokens for s in rows),
        "total_output_tokens": sum(s.output_tokens for s in rows),
        "total_cached_input_tokens": sum(s.cached_input_tokens for s in rows),
    }


async def evaluate(
    tasks: list[Task],
    client_factory: ClientFactory,
    *,
    config: HarnessConfig | None = None,
    library: PlaybookLibrary | None = None,
    gate: Gate | None = None,
    budget: Budget | None = None,
    trace_dir: Path | None = None,
) -> list[TaskScore]:
    scores = []
    for task in tasks:
        _, s = await run_task(
            task, client_factory(task), config=config, library=library, gate=gate, budget=budget, trace_dir=trace_dir
        )
        scores.append(s)
    return scores


@dataclass(frozen=True)
class AdmissionDecision:
    name: str
    accepted: bool
    reason: str
    baseline: dict[str, float | int | None]
    with_candidate: dict[str, float | int | None]


async def admit_candidates(
    library: PlaybookLibrary,
    validation: list[Task],
    client_factory: ClientFactory,
    *,
    config: HarnessConfig | None = None,
    budget: Budget | None = None,
    min_gain_pct_points: float = 0.5,
) -> list[AdmissionDecision]:
    """Promote a candidate only if it improves the validation replay.

    Guards against tuning on the test set: test tasks are refused, and each
    candidate is judged only on validation tasks strictly later than the
    incident it was learned from.
    """
    if any(t.split == "test" for t in validation):
        raise ValueError("admission must never see test tasks")
    decisions: list[AdmissionDecision] = []
    for candidate in library.candidates():
        later = [t for t in validation if t.time > candidate.learned_at]
        if not later:
            library.reject(candidate.name)
            decisions.append(AdmissionDecision(candidate.name, False, "no validation task after its incident", {}, {}))
            continue
        baseline = summarise(await evaluate(later, client_factory, config=config, library=library, budget=budget))
        with tempfile.TemporaryDirectory() as tmp:
            trial = PlaybookLibrary(Path(tmp))
            trial.active_dir.mkdir(parents=True)
            for book in library.active_dir.glob("*.md") if library.active_dir.is_dir() else []:
                shutil.copy(book, trial.active_dir / book.name)
            shutil.copy(library.candidate_dir / f"{candidate.name}.md", trial.active_dir / f"{candidate.name}.md")
            trial_summary = summarise(await evaluate(later, client_factory, config=config, library=trial, budget=budget))
        gain_success = float(trial_summary["success_rate"] or 0.0) - float(baseline["success_rate"] or 0.0)
        trial_pct = trial_summary["mean_pct_of_oracle_savings"]
        base_pct = baseline["mean_pct_of_oracle_savings"]
        if trial_pct is not None and base_pct is not None and math.isfinite(float(trial_pct)) and math.isfinite(float(base_pct)):
            gain_pct = float(trial_pct) - float(base_pct)
        else:
            gain_pct = 0.0
        more_violations = int(trial_summary["commits_with_violations"] or 0) > int(baseline["commits_with_violations"] or 0)
        accepted = not more_violations and (gain_success > 0 or (gain_success == 0 and gain_pct >= min_gain_pct_points))
        reason = f"success {gain_success:+.3f}, oracle-savings {gain_pct:+.2f} pp, more violations: {more_violations}"
        (library.promote if accepted else library.reject)(candidate.name)
        decisions.append(AdmissionDecision(candidate.name, accepted, reason, baseline, trial_summary))
    return decisions


def scores_to_json(scores: list[TaskScore]) -> str:
    return json.dumps(
        {"summary": summarise(scores), "tasks": [asdict(s) for s in scores]}, indent=2, default=str, allow_nan=False
    )
