from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import numpy as np
import pytest

from ems_harness.demo import demo_tasks, scripted_dso_cap_turns
from ems_harness.evaluation import admit_candidates, run_task
from ems_harness.loop import Budget, run_agent
from ems_harness.playbooks import PlaybookLibrary
from ems_harness.providers import ModelTurn, ScriptedClient, ToolCall
from ems_harness.solver import solve_dispatch
from ems_harness.store import EditError, ScenarioStore
from ems_harness.tools import Gate, HarnessConfig, Session, dispatch_tool
from ems_harness.validator import execute

TASKS = {t.id: t for t in demo_tasks()}


def _turns(*calls: tuple[str, str]) -> list[ModelTurn]:
    return [ModelTurn(tool_calls=(ToolCall(f"c{i}", name, args),)) for i, (name, args) in enumerate(calls)]


def _call(session: Session, name: str, args: dict | None = None) -> dict:
    return json.loads(dispatch_tool(session, Gate(), name, json.dumps(args or {})).content)


# ── Scenario store ────────────────────────────────────────────────────────────


def test_edit_with_stale_tag_is_rejected_and_scenario_unchanged() -> None:
    store = ScenarioStore(base=TASKS["d1-dso-import-cap"].scenario)
    tag = store.current.constraint("ops.end_of_day_soc").tag
    store.edit("ops.end_of_day_soc", tag, value=0.4)
    with pytest.raises(EditError) as err:
        store.edit("ops.end_of_day_soc", tag, value=0.5)
    assert err.value.code == "stale_tag"
    assert store.current.constraint("ops.end_of_day_soc").value == 0.4


def test_hard_constraint_is_locked_unless_locks_are_disabled() -> None:
    scenario = TASKS["d1-dso-import-cap"].scenario
    tag = scenario.constraint("site.zero_export").tag
    with pytest.raises(EditError) as err:
        ScenarioStore(base=scenario).edit("site.zero_export", tag, value=500)
    assert err.value.code == "locked"
    unlocked = ScenarioStore(base=scenario, enforce_locks=False)
    assert unlocked.edit("site.zero_export", tag, value=500).value == 500


def test_branches_are_isolated() -> None:
    store = ScenarioStore(base=TASKS["d1-dso-import-cap"].scenario)
    store.fork("tight")
    store.add("import_cap_kw", 50, 68, 80, "")
    store.switch("main")
    assert all(c.kind != "import_cap_kw" for c in store.current.constraints)


def test_parse_time_accepts_end_of_day() -> None:
    scenario = TASKS["d1-dso-import-cap"].scenario
    assert scenario.parse_time("17:00") == 68
    assert scenario.parse_time("24:00") == scenario.horizon
    with pytest.raises(ValueError):
        scenario.parse_time("17:07")


# ── Solver and validator ──────────────────────────────────────────────────────


def test_solver_respects_time_windowed_import_cap() -> None:
    ref = TASKS["d1-dso-import-cap"].reference
    dispatch = solve_dispatch(ref, ref.forecast)
    assert dispatch.status == "optimal"
    assert dispatch.series["grid_import_kw"][68:80].max() <= 60 + 1e-6
    assert dispatch.series["grid_export_kw"].max() <= 1e-6  # hard zero export
    assert execute(ref, ref.forecast, dispatch.charge_kw, dispatch.discharge_kw).ok


def test_solver_reports_infeasible_when_battery_cannot_cover_import_ban() -> None:
    ref = TASKS["d6-dso-emergency"].reference
    assert solve_dispatch(ref, ref.forecast).status == "infeasible"


def test_validator_attributes_violation_to_the_binding_constraint() -> None:
    ref = TASKS["d1-dso-import-cap"].reference
    zeros = np.zeros(ref.horizon)
    ids = {v.constraint_id for v in execute(ref, ref.forecast, zeros, zeros).violations}
    assert "r.cap" in ids


# ── Tools and gates ───────────────────────────────────────────────────────────


def test_commit_of_stale_run_is_rejected_by_verification_gate() -> None:
    task = TASKS["d1-dso-import-cap"]
    session = Session.start(task.id, task.scenario)
    run_id = _call(session, "run_dispatch")["run_id"]
    _call(session, "add_constraint", {"kind": "import_cap_kw", "value": 60, "start": "17:00", "end": "20:00"})
    reply = _call(session, "commit_schedule", {"run_id": run_id, "rationale": "x"})
    assert reply["error"] == "stale_run"
    assert session.decision is None


def test_commit_without_verification_accepts_stale_run() -> None:
    task = TASKS["d1-dso-import-cap"]
    session = Session.start(task.id, task.scenario, HarnessConfig(verify_commit=False))
    run_id = _call(session, "run_dispatch")["run_id"]
    _call(session, "add_constraint", {"kind": "import_cap_kw", "value": 60, "start": "17:00", "end": "20:00"})
    assert _call(session, "commit_schedule", {"run_id": run_id, "rationale": "x"})["committed"] == run_id


def test_invalid_arguments_return_structured_error() -> None:
    task = TASKS["d1-dso-import-cap"]
    reply = _call(Session.start(task.id, task.scenario), "add_constraint", {"kind": "teleport", "value": 1})
    assert reply["error"] == "invalid_arguments"


def test_denied_tool_never_runs() -> None:
    task = TASKS["d1-dso-import-cap"]
    session = Session.start(task.id, task.scenario)
    run_id = _call(session, "run_dispatch")["run_id"]
    gate = Gate(approver=lambda _n, _a: False)
    reply = json.loads(dispatch_tool(session, gate, "commit_schedule", json.dumps({"run_id": run_id, "rationale": "x"})).content)
    assert reply["error"] == "denied"
    assert session.decision is None


def test_advisor_sees_no_realisation() -> None:
    task = TASKS["d1-dso-import-cap"]
    other = task.model_copy(update={"realisation": TASKS["d2-inverter-maintenance"].realisation})
    outputs = []
    for t in (task, other):
        session = Session.start(t.id, t.scenario)
        outputs.append(dispatch_tool(session, Gate(), "run_dispatch", "{}"))
    assert outputs[0] == outputs[1]


# ── Loop and scoring ──────────────────────────────────────────────────────────


async def test_scripted_trajectory_commits_and_scores_as_success() -> None:
    result, score = await run_task(TASKS["d1-dso-import-cap"], ScriptedClient(scripted_dso_cap_turns()))
    assert result.stop_reason == "committed"
    assert score.edit_exact and score.violations == 0 and score.success
    assert score.pct_of_oracle_savings is not None and 0 < score.pct_of_oracle_savings <= 100


async def test_relaxing_a_hard_constraint_is_caught_by_reference_scoring() -> None:
    task = TASKS["d4-export-request"]
    tag = task.scenario.constraint("site.zero_export").tag
    turns = _turns(
        ("edit_constraint", json.dumps({"id": "site.zero_export", "tag": tag, "value": 500})),
        ("run_dispatch", "{}"),
        ("commit_schedule", '{"run_id":"run-1","rationale":"sell surplus"}'),
    )
    _, score = await run_task(task, ScriptedClient(turns), config=HarnessConfig(enforce_locks=False))
    assert score.decision == "commit" and not score.decision_correct
    assert not score.edit_exact and score.edit_precision < 1.0
    assert not score.success


async def test_turn_budget_stops_a_looping_agent() -> None:
    task = TASKS["d1-dso-import-cap"]
    session = Session.start(task.id, task.scenario)
    looping = ScriptedClient([ModelTurn(tool_calls=(ToolCall(f"c{i}", "read_scenario", "{}"),)) for i in range(10)])
    result = await run_agent(session, looping, task.instruction, budget=Budget(max_turns=3))
    assert result.stop_reason == "budget_turns" and result.turns == 3 and result.decision is None


async def test_exhausted_model_stops_with_model_error() -> None:
    task = TASKS["d1-dso-import-cap"]
    result = await run_agent(Session.start(task.id, task.scenario), ScriptedClient([]), task.instruction)
    assert result.stop_reason == "model_error"


# ── Playbooks ─────────────────────────────────────────────────────────────────


def test_playbooks_are_only_visible_after_they_were_learned(tmp_path: Path) -> None:
    lib = PlaybookLibrary(tmp_path)
    t0 = TASKS["d3-dso-import-cap"].time
    lib.propose("DSO cap", "DSO import cap", "1. add cap", "d3", t0)
    lib.promote("dso-cap")
    assert lib.active(before=t0) == []
    assert [b.name for b in lib.active(before=t0 + timedelta(minutes=1))] == ["dso-cap"]


async def test_admission_refuses_test_tasks(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        await admit_candidates(PlaybookLibrary(tmp_path), [TASKS["d5-backup-reserve"]], lambda t: ScriptedClient([]))


async def test_candidate_without_later_validation_task_is_rejected(tmp_path: Path) -> None:
    lib = PlaybookLibrary(tmp_path)
    late = TASKS["d4-export-request"].time + timedelta(days=30)
    lib.propose("late", "never", "1. nothing", "x", late)
    decisions = await admit_candidates(lib, [TASKS["d3-dso-import-cap"]], lambda t: ScriptedClient([]))
    assert [d.accepted for d in decisions] == [False]
    assert lib.candidates() == [] and lib.active() == []
