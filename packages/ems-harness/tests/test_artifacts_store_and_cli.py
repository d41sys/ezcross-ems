"""Tests for artifact storage/slicing, path-traversal guards, ScenarioStore, and CLI."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

from ems_harness import cli
from ems_harness.artifacts import (
    MAX_SLICE,
    ArtifactStore,
    _windows,
    binding_windows,
    read_slice,
    run_summary,
    validate_artifact_id,
)
from ems_harness.demo import demo_tasks
from ems_harness.evaluation import safe_trace_path
from ems_harness.playbooks import PlaybookLibrary
from ems_harness.scenario import Battery, Constraint, Forecast, Scenario
from ems_harness.solver import Dispatch, solve_dispatch
from ems_harness.store import EditError, ScenarioStore

TASKS = {t.id: t for t in demo_tasks()}


# ── Artifacts & path-safety ───────────────────────────────────────────────────


@pytest.mark.parametrize(
    "bad_id",
    ["", "../secret", "a/b", "a\\b", "bad\x00id", "a..b", "-leading", "run-1\n", "x" * 65],
)
def test_validate_artifact_id_rejects_unsafe_values(bad_id: str) -> None:
    with pytest.raises(ValueError, match="unsafe"):
        validate_artifact_id(bad_id, "run_id")


@pytest.mark.parametrize("bad_task_id", ["", "../escape", "a/b", "a\\b", "t\x001", "t..1", "task\n"])
def test_safe_trace_path_rejects_traversal(tmp_path: Path, bad_task_id: str) -> None:
    with pytest.raises(ValueError, match="unsafe task_id"):
        safe_trace_path(tmp_path, bad_task_id)


def test_safe_trace_path_resolves_inside_root(tmp_path: Path) -> None:
    p = safe_trace_path(tmp_path, "d1-dso-import-cap")
    assert p == (tmp_path / "d1-dso-import-cap.jsonl").resolve()


def test_artifact_store_provenance_isolation_and_read_slice() -> None:
    sc = TASKS["d1-dso-import-cap"].scenario
    d_opt = solve_dispatch(sc, sc.forecast)
    d_inf = Dispatch("infeasible", "blocked")

    store = ArtifactStore()
    r1 = store.put("main", sc, d_opt)
    r2 = store.put("alt", sc, d_inf)
    r3 = store.put("main", sc, d_opt)

    assert (r1.run_id, r2.run_id, r3.run_id) == ("run-1", "run-2", "run-3")
    assert store.get("run-1") == r1
    assert store.get("run-99") is None
    assert store.latest("main") == r3
    assert store.latest("alt") == r2
    assert store.latest("empty_branch") is None

    with pytest.raises(ValueError, match="unsafe branch"):
        store.put("../bad", sc, d_opt)
    with pytest.raises(ValueError, match="unsafe run_id"):
        store.get("../bad")
    with pytest.raises(ValueError, match="unsafe branch"):
        store.latest("../bad")

    # run_summary for both optimal and infeasible
    s_opt = run_summary(r1)
    assert s_opt["status"] == "optimal" and s_opt["branch"] == "main" and s_opt["scenario_tag"] == sc.tag
    s_inf = run_summary(r2)
    assert s_inf == {"run_id": "run-2", "status": "infeasible", "message": "blocked", "scenario_tag": sc.tag}

    # read_slice valid, clamped, unknown field, invalid window
    sl = read_slice(r1, "soc_kwh", 0, 8)
    assert sl["run_id"] == "run-1" and len(sl["values"]) == 8  # type: ignore[arg-type]
    clamped = read_slice(r1, "soc_kwh", 0, 500)
    assert len(clamped["values"]) == min(MAX_SLICE, sc.horizon)  # type: ignore[arg-type]

    with pytest.raises(KeyError):
        read_slice(r1, "not_a_field", 0, 4)
    for bad_start, bad_end in ((-1, 4), (sc.horizon, sc.horizon + 1), (4, 4), (6, 2)):
        with pytest.raises(ValueError, match="invalid slice window"):
            read_slice(r1, "soc_kwh", bad_start, bad_end)


def test_binding_windows_handles_trailing_open_span() -> None:
    assert _windows(np.array([False, True, True])) == [(1, 3)]
    sc = Scenario(
        site_id="bind-site",
        start=datetime(2026, 10, 12, 0, 0),
        step_minutes=60,
        battery=Battery(capacity_kwh=100.0, max_charge_kw=50.0, max_discharge_kw=50.0, initial_soc_frac=0.5),
        forecast=Forecast(
            demand_kw=(50.0, 50.0, 50.0),
            pv_kw=(0.0, 0.0, 0.0),
            import_price=(0.2, 0.2, 0.2),
            export_price=(0.05, 0.05, 0.05),
        ),
        constraints=(Constraint(id="c.imp", kind="import_cap_kw", value=50.0),),
    )
    series = {
        "grid_import_kw": np.array([10.0, 50.0, 50.0]),
        "grid_export_kw": np.array([0.0, 0.0, 0.0]),
        "curtail_kw": np.array([0.0, 0.0, 0.0]),
        "soc_kwh": np.array([50.0, 50.0, 100.0]),
    }
    lines = binding_windows(sc, series)
    assert any("grid import at cap" in line and "c.imp" in line for line in lines)
    assert any("SoC at maximum" in line and "battery limits" in line for line in lines)


# ── ScenarioStore persistence, branches & validation ──────────────────────────


def test_scenario_store_validation_collision_and_branch_isolation() -> None:
    base = TASKS["d7-reserve-cancelled"].scenario
    # Invalid initial branch name (including leading underscore/hyphen disallowed by artifact ids)
    for bad_init_name in ("../bad", "_alt", "-exp"):
        with pytest.raises(EditError) as bad_init:
            ScenarioStore(base=base, active=bad_init_name)
        assert bad_init.value.code == "invalid_branch"
        assert "[a-z0-9]" in bad_init.value.as_dict()["hint"]

    # EditError without hint omits "hint" key
    assert "hint" not in EditError("code", "msg").as_dict()

    # Pre-seed agent.import_cap_kw.1 to verify add() skips colliding ids
    pre = base.model_copy(
        update={
            "constraints": (*base.constraints, Constraint(id="agent.import_cap_kw.1", kind="import_cap_kw", value=90.0)),
        }
    )
    store = ScenarioStore(base=pre)
    assert store.version == 0

    added = store.add("import_cap_kw", 75.0, 0, 10, "avoid collision")
    assert added.id == "agent.import_cap_kw.2"
    assert store.version == 1

    # Invalid add() fails without advancing _agent_seq or history
    seq_before = store._agent_seq
    ver_before = store.version
    with pytest.raises(EditError) as bad_add:
        store.add("import_cap_kw", -10.0, 0, 10, "negative")
    assert bad_add.value.code == "invalid_scenario"
    assert store._agent_seq == seq_before and store.version == ver_before

    # Out-of-horizon add() caught by Scenario commit validation
    with pytest.raises(EditError) as bad_commit:
        store.add("import_cap_kw", 50.0, 200, 210, "past horizon")
    assert bad_commit.value.code == "invalid_scenario"

    # edit() errors: unsafe id, unknown id, empty edit, invalid value, valid start/end update
    for bad_cid in ("", "../bad", "bad\x00id", "bad..id", "ops.end_of_day_soc\n"):
        with pytest.raises(EditError) as err_cid:
            store.edit(bad_cid, "ABCD", value=0.5)
        assert err_cid.value.code == "invalid_constraint_id"

    with pytest.raises(EditError) as err_unk:
        store.edit("ops.missing", "ABCD", value=0.5)
    assert err_unk.value.code == "unknown_constraint"

    res_tag = store.current.constraint("ops.evening_reserve").tag
    with pytest.raises(EditError) as err_empty:
        store.edit("ops.evening_reserve", res_tag)
    assert err_empty.value.code == "empty_edit"

    with pytest.raises(EditError) as err_val:
        store.edit("ops.evening_reserve", res_tag, value=2.5)
    assert err_val.value.code == "invalid_scenario"

    updated = store.edit("ops.evening_reserve", res_tag, start=64, end=80)
    assert (updated.start, updated.end) == (64, 80)

    # remove() soft constraint
    store.remove("ops.evening_reserve", updated.tag)
    assert store.current.constraint("ops.evening_reserve") is None

    # fork & switch errors and branch isolation
    for bad_branch in ("", "../bad", "UPPER", "bad\x00b", "main\n", "_alt", "-exp", "a" * 33):
        with pytest.raises(EditError) as err_fb:
            store.fork(bad_branch)
        assert err_fb.value.code == "invalid_branch"
        assert "starting with [a-z0-9]" in err_fb.value.hint
        with pytest.raises(EditError) as err_sb:
            store.switch(bad_branch)
        assert err_sb.value.code == "invalid_branch"
        assert "starting with [a-z0-9]" in err_sb.value.hint

    with pytest.raises(EditError) as err_exists:
        store.fork("main")
    assert err_exists.value.code == "branch_exists"

    with pytest.raises(EditError) as err_no_br:
        store.switch("ghost")
    assert err_no_br.value.code == "unknown_branch"

    store.fork("exp_1")
    store.add("soc_min_frac", 0.2, 0, 8, "branch only")
    assert len(store.current.constraints) > len(store.branches["main"][-1].constraints)
    store.switch("main")
    assert store.active == "main"


# ── CLI subcommands & error exit codes ────────────────────────────────────────


async def test_cli_demo_tasks_run_eval_and_admit(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    tasks_dir = tmp_path / "demo_tasks"

    # 1. demo-tasks
    rc = await cli._main(["demo-tasks", str(tasks_dir)])
    assert rc == 0
    written = sorted(tasks_dir.glob("*.json"))
    assert len(written) == 7

    # 2. run with scripted-demo and trace-dir
    trace_dir = tmp_path / "traces"
    rc = await cli._main(
        ["run", str(tasks_dir / "d1-dso-import-cap.json"), "--provider", "scripted-demo", "--trace-dir", str(trace_dir)]
    )
    assert rc == 0
    out = capsys.readouterr().out
    assert "d1-dso-import-cap" in out
    assert (trace_dir / "d1-dso-import-cap.jsonl").is_file()

    # 3. eval on incident split containing only d1 (so scripted-demo works for the whole split)
    eval_dir = tmp_path / "eval_only_d1"
    eval_dir.mkdir()
    (eval_dir / "d1-dso-import-cap.json").write_text((tasks_dir / "d1-dso-import-cap.json").read_text())
    out_json = tmp_path / "nested" / "scores.json"
    rc = await cli._main(["eval", str(eval_dir), "--split", "incident", "--provider", "scripted-demo", "--out", str(out_json)])
    assert rc == 0
    payload = json.loads(out_json.read_text())
    assert payload["summary"]["tasks"] == 1
    assert payload["summary"]["success_rate"] == 1.0

    # 4. admit without --library returns exit code 1
    rc = await cli._main(["admit", str(tasks_dir), "--provider", "scripted-demo"])
    assert rc == 1
    assert "admit needs --library" in capsys.readouterr().err

    # 5. admit with --library and a late candidate playbook rejects it cleanly (exit 0)
    lib_dir = tmp_path / "playbooks"
    lib = PlaybookLibrary(lib_dir)
    lib.propose("future book", "later", "1. noop", "d4", TASKS["d4-export-request"].time + timedelta(days=30))
    rc = await cli._main(["admit", str(tasks_dir), "--library", str(lib_dir), "--provider", "scripted-demo"])
    assert rc == 0
    admit_out = capsys.readouterr().out.strip().splitlines()[-1]
    assert json.loads(admit_out)["accepted"] is False


async def test_cli_error_exit_codes_interactive_and_helpers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    tasks_dir = tmp_path / "demo_tasks"
    await cli._main(["demo-tasks", str(tasks_dir)])
    capsys.readouterr()

    # Missing task file -> exit 1
    assert await cli._main(["run", str(tmp_path / "missing.json"), "--provider", "scripted-demo"]) == 1

    # Empty task directory -> exit 1
    empty_dir = tmp_path / "empty_dir"
    empty_dir.mkdir()
    assert await cli._main(["run", str(empty_dir), "--provider", "scripted-demo"]) == 1
    assert "no tasks found" in capsys.readouterr().err

    # Unsupported task for scripted-demo -> exit 1
    unknown_task = TASKS["d1-dso-import-cap"].model_copy(update={"id": "custom-unknown-task"})
    unknown_path = tasks_dir / "custom-unknown-task.json"
    unknown_path.write_text(unknown_task.model_dump_json(indent=1))
    assert await cli._main(["run", str(unknown_path), "--provider", "scripted-demo"]) == 1
    assert "scripted-demo only has scripts" in capsys.readouterr().err

    # Invalid --max-turns 0 -> exit 1
    assert (
        await cli._main(["run", str(tasks_dir / "d1-dso-import-cap.json"), "--provider", "scripted-demo", "--max-turns", "0"])
        == 1
    )

    # Interactive gate + openai base_url wiring
    monkeypatch.setattr("builtins.input", lambda _prompt: "y")
    rc = await cli._main(
        [
            "run",
            str(tasks_dir / "d1-dso-import-cap.json"),
            "--provider",
            "scripted-demo",
            "--interactive",
            "--no-advisor",
            "--no-locks",
            "--no-verify",
        ]
    )
    assert rc == 0

    # OpenAI provider wiring via _client with --base-url
    monkeypatch.setenv("EMS_HARNESS_MODEL", "test-model")
    ns = type("Args", (), {"provider": "openai", "model": None, "base_url": "https://example.invalid/v1/"})()
    client = cli._client(ns, TASKS["d1-dso-import-cap"])  # type: ignore[arg-type]
    assert client.base_url == "https://example.invalid/v1"  # type: ignore[attr-defined]

    # _print_event covers model text, advisory, tool ok/err, stop/model_error
    cli._print_event({"kind": "model", "text": "thinking"})
    cli._print_event({"kind": "advisory", "lines": ["note 1"]})
    cli._print_event({"kind": "tool", "ok": False, "name": "x", "arguments": "{}", "result": "err"})
    cli._print_event({"kind": "model_error", "t": 0.1, "message": "failed"})
    printed = capsys.readouterr().out
    assert "[model] thinking" in printed
    assert "[advisor] note 1" in printed
    assert "[ERR]" in printed
    assert "[model_error]" in printed


def test_cli_main_exits_with_status_code(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as ok_exit:
        cli.main(["demo-tasks", str(tmp_path / "out2")])
    assert ok_exit.value.code == 0

    with pytest.raises(SystemExit) as err_exit:
        cli.main(["run", str(tmp_path / "does_not_exist.json"), "--provider", "scripted-demo"])
    assert err_exit.value.code == 1
