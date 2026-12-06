"""Physics advisor: deterministic, decision-time-only feedback injected after tool calls.

Information set: the scenario (forecast + constraints) and the agent's own runs.
The advisor never receives a :class:`~ems_harness.scenario.Realisation` or an
oracle, so its feedback cannot leak future information into the agent's decision.
"""

from __future__ import annotations

from dataclasses import dataclass

from ems_harness.artifacts import RunArtifact
from ems_harness.scenario import Scenario
from ems_harness.validator import Execution, summarise_violations


@dataclass(frozen=True)
class Advisor:
    max_lines: int = 4

    def after_run(self, run: RunArtifact, previous: RunArtifact | None) -> list[str]:
        d = run.dispatch
        if d.status == "infeasible":
            return [
                (
                    f"{run.run_id} is infeasible under the current constraints. Check which constraint makes it so; "
                    "if only a hard constraint blocks the request, call report_infeasible."
                )
            ]
        if d.status != "optimal":
            return []
        notes: list[str] = []
        if (
            previous is not None
            and previous.dispatch.status == "optimal"
            and previous.dispatch.objective_eur is not None
            and d.objective_eur is not None
        ):
            delta = d.objective_eur - previous.dispatch.objective_eur
            notes.append(f"Forecast cost {d.objective_eur:.2f} EUR ({delta:+.2f} vs {previous.run_id}).")
        curtailed = float(d.series["curtail_kw"].sum() * run.scenario.dt_hours)
        if curtailed > 0.5:
            notes.append(f"{curtailed:.1f} kWh PV curtailed to respect export limits.")
        return notes[: max(self.max_lines, 0)]

    def after_validation(self, scenario: Scenario, execution: Execution) -> list[str]:
        if execution.ok:
            return []
        groups = summarise_violations(scenario, execution.violations, limit=max(self.max_lines, 0))
        return [f"Violates {g['constraint']} ({g['kind']}) {g['window']}, max {g['max_amount']}." for g in groups]
