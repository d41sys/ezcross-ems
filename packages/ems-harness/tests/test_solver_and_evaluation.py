"""Tests for MILP solver invariants, physics advisor, evaluation scoring, and playbooks."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from pydantic import ValidationError

import ems_harness.solver as solver_mod
from ems_harness.advisor import Advisor
from ems_harness.artifacts import ArtifactStore
from ems_harness.demo import demo_tasks, scripted_dso_cap_turns, write_demo_tasks
from ems_harness.evaluation import (
    Task,
    admit_candidates,
    evaluate,
    load_tasks,
    score,
    scores_to_json,
    summarise,
)
from ems_harness.loop import RunResult
from ems_harness.playbooks import Playbook, PlaybookLibrary
from ems_harness.providers import ModelTurn, ScriptedClient, ToolCall, Usage
from ems_harness.scenario import Battery, Constraint, Forecast, Realisation, Scenario
from ems_harness.solver import Dispatch, solve_dispatch
from ems_harness.tools import Decision
from ems_harness.validator import execute

TASKS = {t.id: t for t in demo_tasks()}


def _scenario(
    *,
    demand: tuple[float, ...],
    pv: tuple[float, ...],
    import_price: tuple[float, ...],
    export_price: tuple[float, ...],
    constraints: tuple[Constraint, ...] = (),
    battery: Battery | None = None,
    step_minutes: int = 60,
) -> Scenario:
    return Scenario(
        site_id="opt-site",
        start=datetime(2026, 10, 12, 0, 0),
        step_minutes=step_minutes,
        battery=battery or Battery(capacity_kwh=100.0, max_charge_kw=50.0, max_discharge_kw=50.0, initial_soc_frac=0.5),
        forecast=Forecast(demand_kw=demand, pv_kw=pv, import_price=import_price, export_price=export_price),
        constraints=constraints,
    )


# ── Solver invariants & edge cases ────────────────────────────────────────────


def test_solver_conserves_energy_and_soc_and_beats_idle_on_arbitrage() -> None:
    sc = _scenario(
        demand=(40.0, 40.0, 40.0, 40.0),
        pv=(0.0, 0.0, 0.0, 0.0),
        import_price=(0.05, 0.05, 0.50, 0.50),
        export_price=(0.02, 0.02, 0.05, 0.05),
        constraints=(
            Constraint(id="bat.min", kind="soc_min_frac", value=0.1, hard=True),
            Constraint(id="bat.max", kind="soc_max_frac", value=0.95, hard=True),
            Constraint(id="ops.end", kind="terminal_soc_min_frac", value=0.2),
        ),
    )
    d = solve_dispatch(sc, sc.forecast)
    assert d.status == "optimal"
    assert d.objective_eur is not None

    # Energy balance per step: gi - ge - c + d - pc == demand - pv
    bal = d.series["grid_import_kw"] - d.series["grid_export_kw"] - d.charge_kw + d.discharge_kw - d.series["curtail_kw"]
    assert np.allclose(bal, np.asarray(sc.forecast.demand_kw) - np.asarray(sc.forecast.pv_kw), atol=1e-5)

    # Mutual exclusion: charge and discharge never simultaneously positive
    assert np.all(np.minimum(d.charge_kw, d.discharge_kw) <= 1e-6)

    # SoC dynamics conservation
    bat = sc.battery
    soc_expected = np.zeros(sc.horizon)
    level = bat.initial_soc_frac * bat.capacity_kwh
    for t in range(sc.horizon):
        level += bat.charge_efficiency * sc.dt_hours * d.charge_kw[t] - sc.dt_hours * d.discharge_kw[t] / bat.discharge_efficiency
        soc_expected[t] = level
    assert np.allclose(d.series["soc_kwh"], soc_expected, atol=1e-4)
    assert d.series["soc_kwh"][-1] >= 0.2 * bat.capacity_kwh - 1e-4

    # Validator agrees with solver and arbitrage is strictly cheaper than idle
    checked = execute(sc, sc.forecast, d.charge_kw, d.discharge_kw)
    assert checked.ok
    assert checked.cost_eur == pytest.approx(d.objective_eur, abs=1e-3)
    idle = execute(sc, sc.forecast, np.zeros(sc.horizon), np.zeros(sc.horizon))
    assert d.objective_eur < idle.cost_eur


def test_solver_prevents_simultaneous_import_and_export_under_inverted_prices() -> None:
    # export_price > import_price at steps 0 and 1: without grid-direction binaries a naive LP
    # would simultaneously import and export up to the grid caps for unbounded free profit.
    sc = _scenario(
        demand=(20.0, 10.0, 30.0, 30.0),
        pv=(0.0, 50.0, 0.0, 0.0),
        import_price=(0.10, 0.10, 0.25, 0.25),
        export_price=(0.30, 0.30, 0.05, 0.05),
        constraints=(
            Constraint(id="grid.imp", kind="import_cap_kw", value=100.0),
            Constraint(id="grid.exp", kind="export_cap_kw", value=100.0),
        ),
    )
    d = solve_dispatch(sc, sc.forecast)
    assert d.status == "optimal"
    assert np.all(np.minimum(d.series["grid_import_kw"], d.series["grid_export_kw"]) <= 1e-6)
    checked = execute(sc, sc.forecast, d.charge_kw, d.discharge_kw)
    assert checked.ok
    assert checked.cost_eur == pytest.approx(d.objective_eur or 0.0, abs=1e-3)


def test_solver_enforces_battery_outage_and_pv_curtailment() -> None:
    sc = _scenario(
        demand=(10.0, 10.0, 10.0, 10.0),
        pv=(100.0, 100.0, 0.0, 0.0),
        import_price=(0.2, 0.2, 0.3, 0.3),
        export_price=(0.05, 0.05, 0.05, 0.05),
        constraints=(
            Constraint(id="site.zero_export", kind="export_cap_kw", value=0.0, hard=True),
            Constraint(id="ops.outage", kind="battery_outage", value=0.0, start=0, end=2),
        ),
    )
    d = solve_dispatch(sc, sc.forecast)
    assert d.status == "optimal"
    assert np.allclose(d.charge_kw[:2], 0.0, atol=1e-6)
    assert np.allclose(d.discharge_kw[:2], 0.0, atol=1e-6)
    assert d.series["curtail_kw"][:2].sum() > 100.0
    assert execute(sc, sc.forecast, d.charge_kw, d.discharge_kw).ok


def test_solver_error_and_infeasible_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    sc = _scenario(
        demand=(20.0, 20.0),
        pv=(0.0, 0.0),
        import_price=(0.2, 0.2),
        export_price=(0.05, 0.05),
    )
    # Invalid time_limit_s
    for bad_tl in (0.0, -5.0, float("nan"), float("inf")):
        d = solve_dispatch(sc, sc.forecast, time_limit_s=bad_tl)
        assert d.status == "error"

    # Series horizon mismatch
    wrong_h = Forecast(demand_kw=(10.0,), pv_kw=(0.0,), import_price=(0.2,), export_price=(0.05,))
    assert solve_dispatch(sc, wrong_h).status == "error"

    # Non-finite series via model_construct
    bad_series = Forecast.model_construct(
        demand_kw=(10.0, float("nan")),
        pv_kw=(0.0, 0.0),
        import_price=(0.2, 0.2),
        export_price=(0.05, 0.05),
    )
    assert solve_dispatch(sc, bad_series).status == "error"

    # Conflicting SoC bounds caught before MILP
    conflict_sc = _scenario(
        demand=(20.0, 20.0),
        pv=(0.0, 0.0),
        import_price=(0.2, 0.2),
        export_price=(0.05, 0.05),
        constraints=(
            Constraint(id="c.min", kind="soc_min_frac", value=0.8),
            Constraint(id="c.max", kind="soc_max_frac", value=0.4),
        ),
    )
    d_conf = solve_dispatch(conflict_sc, conflict_sc.forecast)
    assert d_conf.status == "infeasible"
    assert "conflict" in d_conf.message

    # Non-optimal HiGHS status (e.g. status=1 time limit reached) returns error, not optimal
    monkeypatch.setattr(solver_mod, "milp", lambda **_kw: SimpleNamespace(status=1, message="time limit", x=np.zeros(14)))
    d_err = solve_dispatch(sc, sc.forecast)
    assert d_err.status == "error"
    assert "HiGHS status 1" in d_err.message


# ── Advisor ───────────────────────────────────────────────────────────────────


def test_advisor_after_run_and_after_validation() -> None:
    sc = TASKS["d1-dso-import-cap"].scenario
    store = ArtifactStore()
    adv = Advisor(max_lines=4)

    inf_run = store.put("main", sc, Dispatch("infeasible", "cannot satisfy"))
    assert "infeasible" in adv.after_run(inf_run, None)[0]

    err_run = store.put("main", sc, Dispatch("error", "boom"))
    assert adv.after_run(err_run, None) == []

    curtail_sc = _scenario(
        demand=(10.0, 10.0),
        pv=(100.0, 100.0),
        import_price=(0.2, 0.2),
        export_price=(0.05, 0.05),
        constraints=(
            Constraint(id="site.zero_export", kind="export_cap_kw", value=0.0, hard=True),
            Constraint(id="ops.outage", kind="battery_outage", value=0.0, start=0, end=2),
        ),
    )
    d1 = solve_dispatch(curtail_sc, curtail_sc.forecast)
    r1 = store.put("main", curtail_sc, d1)
    r2 = store.put("main", curtail_sc, d1)
    notes = adv.after_run(r2, r1)
    assert any("Forecast cost" in n for n in notes)
    assert any("PV curtailed" in n for n in notes)

    # max_lines <= 0 returns empty list (never negative slice)
    assert Advisor(max_lines=0).after_run(r2, r1) == []
    assert Advisor(max_lines=-1).after_run(r2, r1) == []

    # after_validation: ok vs violations
    ok_exec = execute(curtail_sc, curtail_sc.forecast, d1.charge_kw, d1.discharge_kw)
    assert adv.after_validation(curtail_sc, ok_exec) == []

    bad_exec = execute(TASKS["d1-dso-import-cap"].reference, sc.forecast, np.zeros(sc.horizon), np.zeros(sc.horizon))
    v_notes = adv.after_validation(TASKS["d1-dso-import-cap"].reference, bad_exec)
    assert v_notes and "Violates" in v_notes[0]
    assert Advisor(max_lines=-2).after_validation(TASKS["d1-dso-import-cap"].reference, bad_exec) == []


# ── Evaluation, scoring, and playbook admission ───────────────────────────────


def test_task_validation_and_load_tasks(tmp_path: Path) -> None:
    base = TASKS["d1-dso-import-cap"]

    for bad_id in ("", "../escape", "bad/id", "bad\x00id", "id\n", "a..b"):
        with pytest.raises(ValidationError):
            Task.model_validate({**base.model_dump(), "id": bad_id})

    # Realisation horizon mismatch
    short_real = Realisation(demand_kw=(1.0,), pv_kw=(0.0,), import_price=(0.1,), export_price=(0.05,))
    with pytest.raises(ValidationError, match="realisation horizon"):
        Task.model_validate({**base.model_dump(), "realisation": short_real.model_dump()})

    # Duplicate reference constraint id
    dup_ref = (base.scenario.constraints[0], base.scenario.constraints[0])
    with pytest.raises(ValidationError, match="unique"):
        Task.model_validate({**base.model_dump(), "reference_constraints": [c.model_dump() for c in dup_ref]})

    # load_tasks errors and success (single file & directory sorted by time)
    with pytest.raises(FileNotFoundError):
        load_tasks(tmp_path / "does-not-exist.json")

    paths = write_demo_tasks(tmp_path / "tasks")
    assert len(paths) == 7
    single = load_tasks(paths[0])
    assert len(single) == 1 and single[0].id == "d1-dso-import-cap"
    loaded_all = load_tasks(tmp_path / "tasks")
    assert [t.time for t in loaded_all] == sorted(t.time for t in loaded_all)


def test_summarise_and_scores_to_json_without_nan() -> None:
    assert summarise([]) == {"tasks": 0}
    raw_empty = scores_to_json([])
    parsed_empty = json.loads(raw_empty)
    assert parsed_empty == {"summary": {"tasks": 0}, "tasks": []}

    # Infeasible task scored cleanly produces None for pct_of_oracle_savings (strict JSON)
    inf_task = TASKS["d4-export-request"]
    res = RunResult(
        task_id=inf_task.id,
        stop_reason="infeasible_reported",
        decision=Decision("infeasible", "hard zero export", scenario=inf_task.scenario, blocking=("site.zero_export",)),
        turns=1,
        usage=Usage(10, 5, 0),
        seconds=0.1,
    )
    sc_row = score(inf_task, res, inf_task.scenario)
    assert sc_row.success
    assert sc_row.pct_of_oracle_savings is None
    summary = summarise([sc_row])
    assert summary["mean_pct_of_oracle_savings"] is None
    payload = json.loads(scores_to_json([sc_row]))
    assert payload["summary"]["mean_pct_of_oracle_savings"] is None
    assert payload["summary"]["success_rate"] == 1.0


async def test_evaluate_runs_tasks_and_writes_traces(tmp_path: Path) -> None:
    task = TASKS["d1-dso-import-cap"]
    trace_dir = tmp_path / "traces"
    rows = await evaluate([task], lambda _t: ScriptedClient(scripted_dso_cap_turns()), trace_dir=trace_dir)
    assert len(rows) == 1
    assert rows[0].success
    trace_file = trace_dir / f"{task.id}.jsonl"
    assert trace_file.is_file()
    events = [json.loads(line) for line in trace_file.read_text().splitlines()]
    assert events[0]["kind"] == "start"
    assert events[-1]["kind"] == "stop"


async def test_admit_candidates_promotes_improving_and_rejects_regressing_playbook(tmp_path: Path) -> None:
    lib = PlaybookLibrary(tmp_path)
    val_task = TASKS["d3-dso-import-cap"]
    t_before = val_task.time - timedelta(days=1)

    # Seed an already-active playbook so the copy-active-books path is also exercised
    lib.propose("existing guide", "always", "1. read scenario", "d1", t_before)
    lib.promote("existing-guide")

    # Propose a candidate that helps the scripted model solve d3 only when the candidate is active
    lib.propose("dso congestion", "DSO congestion notice", "1. add import_cap_kw\n2. run_dispatch\n3. commit", "d1", t_before)

    class PlaybookAwareClient:
        name = "pb-aware"

        def __init__(self, task: Task) -> None:
            self.task = task
            self.step = 0
            self.has_candidate = False

        async def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> ModelTurn:
            if self.step == 0:
                self.step += 1
                return ModelTurn(tool_calls=(ToolCall("c1", "read_scenario", "{}"),))
            if self.step == 1:
                self.step += 1
                # Check whether the candidate playbook appeared in read_scenario output
                self.has_candidate = any("dso-congestion" in str(m.get("content", "")) for m in messages)
                if self.has_candidate:
                    args = '{"kind":"import_cap_kw","value":70,"start":"16:30","end":"19:30","note":"dso"}'
                    return ModelTurn(tool_calls=(ToolCall("c2", "add_constraint", args),))
                return ModelTurn(tool_calls=(ToolCall("c2", "run_dispatch", "{}"),))
            if self.step == 2 and self.has_candidate:
                self.step += 1
                return ModelTurn(tool_calls=(ToolCall("c3", "run_dispatch", "{}"),))
            return ModelTurn(
                tool_calls=(ToolCall("c4", "commit_schedule", '{"run_id":"run-1","rationale":"done"}'),),
            )

    decisions = await admit_candidates(lib, [val_task], lambda t: PlaybookAwareClient(t))
    assert len(decisions) == 1
    assert decisions[0].accepted is True
    assert [b.name for b in lib.active()] == ["dso-congestion", "existing-guide"]
    assert lib.candidates() == []

    # Now propose a no-op candidate on an infeasible validation task (mean_pct_of_oracle_savings is None)
    val_inf = TASKS["d4-export-request"]
    lib.propose("noop book", "export request", "1. report infeasible", "d2", t_before)

    def _always_infeasible(_t: Task) -> ScriptedClient:
        return ScriptedClient(
            [
                ModelTurn(
                    tool_calls=(
                        ToolCall(
                            "i1", "report_infeasible", '{"reason":"hard export","blocking_constraints":["site.zero_export"]}'
                        ),
                    )
                )
            ]
        )

    decisions2 = await admit_candidates(lib, [val_inf], _always_infeasible)
    assert len(decisions2) == 1
    assert decisions2[0].accepted is False
    assert lib.candidates() == []


def test_playbook_render_parse_and_path_traversal_guards(tmp_path: Path) -> None:
    t0 = datetime(2026, 10, 12, 8, 0)
    book = Playbook(
        name="dso-cap",
        when="DSO cap\ninjected: yes",
        procedure="1. add constraint\n2. run dispatch",
        learned_from="d1\r\nname: evil",
        learned_at=t0,
    )
    rendered = book.render()
    parsed = Playbook.parse(rendered)
    assert parsed.name == "dso-cap"
    assert "\n" not in parsed.when
    assert "\n" not in parsed.learned_from
    assert parsed.procedure == "1. add constraint\n2. run dispatch"
    assert parsed.learned_at == t0

    with pytest.raises(ValueError, match="front matter"):
        Playbook.parse("no front matter here")

    with pytest.raises(ValueError, match="missing 'learned_at'"):
        Playbook.parse("---\nname: ok-name\nwhen: trigger\n---\nbody\n")

    with pytest.raises(ValueError, match="unsafe playbook name"):
        Playbook.parse("---\nname: ../escape\nwhen: trigger\nlearned_at: 2026-10-12T08:00:00\n---\nbody\n")

    lib = PlaybookLibrary(tmp_path)
    for bad_name in ("", "../escape", "a/b", "bad\x00name", "ok-name\n", "UPPER"):
        with pytest.raises(ValueError, match="unsafe playbook name"):
            lib.promote(bad_name)
        with pytest.raises(ValueError, match="unsafe playbook name"):
            lib.reject(bad_name)

    # Title with only punctuation falls back cleanly to "playbook"
    fallback = lib.propose("!!!", "when", "1. step", "d1", t0)
    assert fallback.name == "playbook"
    lib.reject("playbook")
    assert lib.candidates() == []
