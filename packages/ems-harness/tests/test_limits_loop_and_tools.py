"""Tests for limit resolution, agent loop budgets/containment, tools, gates, and providers."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pytest

import ems_harness.loop as loop_mod
import ems_harness.tools as tools_mod
from ems_harness.demo import demo_tasks
from ems_harness.limits import UNBOUNDED_KW, resolve_limits
from ems_harness.loop import Budget, run_agent
from ems_harness.playbooks import PlaybookLibrary
from ems_harness.providers import ModelError, ModelTurn, OpenAICompatClient, ScriptedClient, ToolCall, Usage
from ems_harness.scenario import Battery, Constraint, Forecast, Scenario
from ems_harness.tools import Gate, HarnessConfig, Session, ToolSpec, dispatch_tool, toolset

TASKS = {t.id: t for t in demo_tasks()}


def _call(
    session: Session, name: str, args: dict[str, Any] | None = None, gate: Gate | None = None
) -> tuple[bool, dict[str, Any]]:
    res = dispatch_tool(session, gate or Gate(), name, json.dumps(args or {}))
    try:
        payload: dict[str, Any] = json.loads(res.content)
    except json.JSONDecodeError:
        payload = {"text": res.content}
    return res.ok, payload


# ── Limits resolution ─────────────────────────────────────────────────────────


def test_resolve_limits_tightening_ties_and_outage() -> None:
    sc = Scenario(
        site_id="lim-site",
        start=datetime(2026, 10, 12, 0, 0),
        step_minutes=60,
        battery=Battery(capacity_kwh=100.0, max_charge_kw=50.0, max_discharge_kw=40.0, initial_soc_frac=0.5),
        forecast=Forecast(
            demand_kw=(10.0,) * 6,
            pv_kw=(0.0,) * 6,
            import_price=(0.2,) * 6,
            export_price=(0.05,) * 6,
        ),
        constraints=(
            Constraint(id="imp.a", kind="import_cap_kw", value=80.0, start=0, end=4),
            Constraint(id="imp.b", kind="import_cap_kw", value=60.0, start=1, end=3),
            Constraint(id="imp.tie", kind="import_cap_kw", value=60.0, start=2, end=4),
            Constraint(id="exp.a", kind="export_cap_kw", value=30.0, start=0, end=2),
            Constraint(id="soc.min1", kind="soc_min_frac", value=0.2, start=0, end=4),
            Constraint(id="soc.min2", kind="soc_min_frac", value=0.35, start=2, end=4),
            Constraint(id="soc.max1", kind="soc_max_frac", value=0.8, start=0, end=3),
            Constraint(id="bat.out", kind="battery_outage", value=0.0, start=4, end=6),
            Constraint(id="term.a", kind="terminal_soc_min_frac", value=0.3),
            Constraint(id="term.b", kind="terminal_soc_min_frac", value=0.5),
            Constraint(id="term.tie", kind="terminal_soc_min_frac", value=0.5),
        ),
    )
    lim = resolve_limits(sc)
    assert lim.import_cap_kw[0] == 80.0 and lim.sources["import_cap_kw"][0] == ["imp.a"]
    assert lim.import_cap_kw[1] == 60.0 and lim.sources["import_cap_kw"][1] == ["imp.b"]
    assert lim.import_cap_kw[2] == 60.0 and lim.sources["import_cap_kw"][2] == ["imp.b", "imp.tie"]
    assert lim.import_cap_kw[5] == UNBOUNDED_KW and lim.sources["import_cap_kw"][5] == []
    assert lim.export_cap_kw[0] == 30.0 and lim.export_cap_kw[2] == UNBOUNDED_KW
    assert lim.soc_min_kwh[1] == pytest.approx(20.0) and lim.sources["soc_min_kwh"][1] == ["soc.min1"]
    assert lim.soc_min_kwh[2] == pytest.approx(35.0) and lim.sources["soc_min_kwh"][2] == ["soc.min2"]
    assert lim.soc_max_kwh[0] == pytest.approx(80.0) and lim.soc_max_kwh[4] == pytest.approx(100.0)
    assert np.all(lim.charge_max_kw[4:6] == 0.0) and np.all(lim.discharge_max_kw[4:6] == 0.0)
    assert lim.sources["charge_max_kw"][4] == ["bat.out"]
    assert lim.terminal_soc_min_kwh == pytest.approx(50.0)
    assert lim.terminal_soc_min_sources == ("term.b", "term.tie")


# ── Budget validation & agent loop ────────────────────────────────────────────


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_turns": 0},
        {"max_turns": -1},
        {"max_tokens": 0},
        {"max_seconds": 0.0},
        {"max_seconds": -5.0},
        {"max_seconds": float("nan")},
        {"max_seconds": float("inf")},
    ],
)
def test_budget_rejects_invalid_values(kwargs: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        Budget(**kwargs)


async def test_loop_final_answer_and_infeasible_and_already_decided(tmp_path: Path) -> None:
    task = TASKS["d4-export-request"]

    # Final answer (no tool calls)
    events: list[dict[str, Any]] = []
    trace_file = tmp_path / "trace.jsonl"
    res_final = await run_agent(
        Session.start(task.id, task.scenario),
        ScriptedClient([ModelTurn(text="Cannot sell surplus.", usage=Usage(input_tokens=-5, output_tokens=12))]),
        task.instruction,
        trace_path=trace_file,
        on_event=events.append,
    )
    assert res_final.stop_reason == "final_answer"
    assert res_final.final_text == "Cannot sell surplus."
    assert res_final.usage.input_tokens == 0  # negative usage clamped to 0
    assert res_final.usage.output_tokens == 12
    assert trace_file.is_file()
    assert events[-1]["kind"] == "stop"

    # Multiple tool calls in one turn where first closes the task -> second gets already_decided
    session = Session.start(task.id, task.scenario)
    two_calls = ModelTurn(
        tool_calls=(
            ToolCall("c1", "report_infeasible", '{"reason":"locked","blocking_constraints":["site.zero_export"]}'),
            ToolCall("c2", "read_scenario", "{}"),
        )
    )
    res_inf = await run_agent(session, ScriptedClient([two_calls]), task.instruction)
    assert res_inf.stop_reason == "infeasible_reported"
    assert res_inf.decision is not None and res_inf.decision.blocking == ("site.zero_export",)
    tool_events = [e for e in res_inf.trace if e["kind"] == "tool"]
    assert tool_events[0]["ok"] is True
    assert tool_events[1]["ok"] is False
    assert "already_decided" in tool_events[1]["result"]


async def test_loop_enforces_token_budget_and_time_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    task = TASKS["d1-dso-import-cap"]

    # Token budget stops after turn 1 when tokens exceed max_tokens
    client_tok = ScriptedClient(
        [
            ModelTurn(tool_calls=(ToolCall("c1", "read_scenario", "{}"),), usage=Usage(60, 50, 10)),
            ModelTurn(tool_calls=(ToolCall("c2", "read_scenario", "{}"),), usage=Usage(60, 50, 10)),
        ]
    )
    res_tok = await run_agent(
        Session.start(task.id, task.scenario),
        client_tok,
        task.instruction,
        budget=Budget(max_turns=5, max_tokens=100),
    )
    assert res_tok.stop_reason == "budget_tokens"
    assert res_tok.turns == 1

    # Time budget stops before calling model on turn 2
    ticks = iter([100.0, 100.0, 100.1, 100.2, 100.3, 200.0, 200.0, 200.0])
    monkeypatch.setattr(loop_mod.time, "monotonic", lambda: next(ticks, 200.0))
    client_time = ScriptedClient(
        [
            ModelTurn(tool_calls=(ToolCall("c1", "read_scenario", "{}"),)),
            ModelTurn(tool_calls=(ToolCall("c2", "read_scenario", "{}"),)),
        ]
    )
    res_time = await run_agent(
        Session.start(task.id, task.scenario),
        client_time,
        task.instruction,
        budget=Budget(max_turns=5, max_seconds=10.0),
    )
    assert res_time.stop_reason == "budget_time"
    assert res_time.turns == 1


async def test_loop_emits_advisories_and_contains_tool_errors(tmp_path: Path) -> None:
    task = TASKS["d1-dso-import-cap"]
    lib = PlaybookLibrary(tmp_path)
    lib.propose("cap guide", "DSO cap", "1. add cap", "d0", task.time - timedelta(days=1))
    lib.promote("cap-guide")

    # Gate approver raising RuntimeError must be contained as tool_error without crashing run_agent
    def exploding_approver(_name: str, _args: dict[str, Any]) -> bool:
        raise RuntimeError("approver unavailable")

    session = Session.start(task.id, task.scenario, library=lib)
    turns = [
        ModelTurn(tool_calls=(ToolCall("c1", "run_dispatch", "{}"),)),
        ModelTurn(tool_calls=(ToolCall("c2", "run_dispatch", "{}"),)),
        ModelTurn(tool_calls=(ToolCall("c3", "commit_schedule", '{"run_id":"run-2","rationale":"try"}'),)),
        ModelTurn(text="Stopping after gate error."),
    ]
    res = await run_agent(session, ScriptedClient(turns), task.instruction, gate=Gate(approver=exploding_approver))
    assert res.stop_reason == "final_answer"
    assert any(e["kind"] == "advisory" for e in res.trace)
    tool_events = [e for e in res.trace if e["kind"] == "tool"]
    assert tool_events[2]["ok"] is False
    assert "tool_error" in tool_events[2]["result"]


# ── Tool dispatch & handlers ──────────────────────────────────────────────────


def test_tools_full_surface_and_error_containment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    task = TASKS["d7-reserve-cancelled"]
    lib = PlaybookLibrary(tmp_path)
    lib.propose("evening guide", "evening reserve", "1. remove soft reserve", "d1", task.time - timedelta(days=1))
    lib.promote("evening-guide")

    session = Session.start(task.id, task.scenario, library=lib)
    names = {t.name for t in toolset(session)}
    assert {"read_playbook", "propose_playbook"} <= names

    # read_scenario renders active playbooks and constraints
    ok, sc_out = _call(session, "read_scenario")
    assert ok and "evening-guide" in sc_out["text"]

    # read_series valid & invalid empty/reversed window
    ok, ser_out = _call(session, "read_series", {"field": "demand_kw", "start": "00:00", "end": "01:00"})
    assert ok and len(ser_out["values"]) == 4
    ok, ser_err = _call(session, "read_series", {"field": "demand_kw", "start": "02:00", "end": "01:00"})
    assert not ok and ser_err["error"] == "bad_request"

    # edit_constraint rejects empty start string, NaN JSON, and succeeds on valid edit
    tag = session.store.current.constraint("ops.evening_reserve").tag
    ok, empty_start = _call(session, "edit_constraint", {"id": "ops.evening_reserve", "tag": tag, "start": ""})
    assert not ok and empty_start["error"] == "bad_request"

    raw_nan = dispatch_tool(session, Gate(), "edit_constraint", '{"id":"ops.evening_reserve","tag":"ABCD","value":NaN}')
    assert not raw_nan.ok and json.loads(raw_nan.content)["error"] == "invalid_arguments"

    ok, edited = _call(session, "edit_constraint", {"id": "ops.evening_reserve", "tag": tag, "value": 0.25})
    assert ok and "ops.evening_reserve#" in edited["updated"]

    # remove_constraint removes soft constraint
    new_tag = session.store.current.constraint("ops.evening_reserve").tag
    ok, removed = _call(session, "remove_constraint", {"id": "ops.evening_reserve", "tag": new_tag})
    assert ok and removed["removed"] == "ops.evening_reserve"

    # branch fork & switch
    ok, br1 = _call(session, "branch", {"op": "fork", "name": "alt_1"})
    assert ok and br1["active_branch"] == "alt_1"
    ok, br2 = _call(session, "branch", {"op": "switch", "name": "main"})
    assert ok and br2["active_branch"] == "main"

    # read_playbook list, read existing, read unknown
    ok, pb_list = _call(session, "read_playbook", {})
    assert ok and pb_list["playbooks"][0]["name"] == "evening-guide"
    ok, pb_doc = _call(session, "read_playbook", {"name": "evening-guide"})
    assert ok and "# evening-guide" in pb_doc["text"]
    ok, pb_miss = _call(session, "read_playbook", {"name": "no-such-book"})
    assert not ok and pb_miss["error"] == "unknown_playbook"

    # propose_playbook valid & whitespace rejected
    ok, prop_bad = _call(session, "propose_playbook", {"title": "   ", "when": "x", "procedure": "y"})
    assert not ok and prop_bad["error"] == "invalid_arguments"
    ok, prop_ok = _call(session, "propose_playbook", {"title": "New Rule", "when": "peak", "procedure": "1. cap"})
    assert ok and prop_ok["candidate"] == "new-rule"

    # run_dispatch + read_artifact + unknown_run + unsafe run_id
    ok, run_out = _call(session, "run_dispatch")
    assert ok and run_out["run_id"] == "run-1" and "binding" in run_out
    ok, art_out = _call(session, "read_artifact", {"run_id": "run-1", "field": "soc_kwh", "start": "00:00", "end": "01:00"})
    assert ok and len(art_out["values"]) == 4
    ok, art_miss = _call(session, "read_artifact", {"run_id": "run-99", "field": "soc_kwh"})
    assert not ok and art_miss["error"] == "unknown_run"
    ok, art_bad = _call(session, "read_artifact", {"run_id": "../evil", "field": "soc_kwh"})
    assert not ok and art_bad["error"] == "bad_request"

    # commit_schedule unknown_run & validation_failed path
    ok, com_miss = _call(session, "commit_schedule", {"run_id": "run-99", "rationale": "x"})
    assert not ok and com_miss["error"] == "unknown_run"

    # Force execute() to return a violation inside commit_schedule to verify validation_failed branch
    monkeypatch.setattr(
        tools_mod,
        "execute",
        lambda *_a, **_kw: type(
            "Exec",
            (),
            {
                "ok": False,
                "violations": (tools_mod.summarise_violations.__globals__["Violation"]("c.x", "import_cap_kw", 0, 5.0),),
            },
        )(),
    )
    res_vf = dispatch_tool(session, Gate(), "commit_schedule", '{"run_id":"run-1","rationale":"x"}')
    assert not res_vf.ok
    assert json.loads(res_vf.content)["error"] == "validation_failed"
    assert res_vf.advisories

    # Advisor-disabled ablation strips binding & advisories; no-library hides playbook tools
    no_adv_session = Session.start(task.id, task.scenario.model_copy(update={"constraints": ()}), HarnessConfig(advisor=False))
    ok, empty_sc = _call(no_adv_session, "read_scenario")
    assert ok and "(none)" in empty_sc["text"]
    ok, run_no_adv = _call(no_adv_session, "run_dispatch")
    assert ok and "binding" not in run_no_adv
    assert "propose_playbook" not in {t.name for t in toolset(no_adv_session)}
    res_disabled = tools_mod.h_propose_playbook(no_adv_session, tools_mod.ProposePlaybook(title="t", when="w", procedure="p"))
    assert not res_disabled.ok and json.loads(res_disabled.content)["error"] == "disabled"


def test_dispatch_tool_unknown_non_object_denied_and_handler_crash(monkeypatch: pytest.MonkeyPatch) -> None:
    task = TASKS["d1-dso-import-cap"]
    session = Session.start(task.id, task.scenario)

    # Unknown tool
    r1 = dispatch_tool(session, Gate(), "nonexistent_tool", "{}")
    assert not r1.ok and json.loads(r1.content)["error"] == "unknown_tool"

    # Non-object JSON arguments
    r2 = dispatch_tool(session, Gate(), "read_scenario", "[1, 2, 3]")
    assert not r2.ok and json.loads(r2.content)["error"] == "invalid_arguments"

    # Malformed JSON
    r3 = dispatch_tool(session, Gate(), "read_scenario", "{not-json")
    assert not r3.ok and json.loads(r3.content)["error"] == "invalid_arguments"

    # Gate deny override
    deny_gate = Gate(overrides={"read_scenario": "deny"})
    r4 = dispatch_tool(session, deny_gate, "read_scenario", "{}")
    assert not r4.ok and json.loads(r4.content)["error"] == "denied"

    # Unexpected exception raised by a handler is contained as tool_error
    def boom(_s: Session, _a: Any) -> Any:
        raise RuntimeError("solver crashed unexpectedly")

    bad_spec = ToolSpec("boom_tool", "crashes", tools_mod.NoArgs, boom)
    monkeypatch.setattr(tools_mod, "TOOLS", (*tools_mod.TOOLS, bad_spec))
    r5 = dispatch_tool(session, Gate(), "boom_tool", "{}")
    assert not r5.ok
    body = json.loads(r5.content)
    assert body["error"] == "tool_error"
    assert "RuntimeError" in body["message"]


def test_branch_name_validation_aligned_with_artifacts() -> None:
    task = TASKS["d1-dso-import-cap"]
    session = Session.start(task.id, task.scenario)

    # Leading underscore/hyphen and trailing newline are rejected up front at the branch tool boundary
    for bad_name in ("_alt", "-exp", "alt\n", "a" * 33):
        ok_fork, err_fork = _call(session, "branch", {"op": "fork", "name": bad_name})
        assert not ok_fork and err_fork["error"] == "invalid_arguments"
        ok_sw, err_sw = _call(session, "branch", {"op": "switch", "name": bad_name})
        assert not ok_sw and err_sw["error"] == "invalid_arguments"
        assert session.store.active == "main"

    # Alphanumeric-leading names with underscore/hyphen succeed in both branch and run_dispatch
    for good_name in ("alt_1", "exp-2"):
        ok_fork, br = _call(session, "branch", {"op": "fork", "name": good_name})
        assert ok_fork and br["active_branch"] == good_name
        ok_run, run_out = _call(session, "run_dispatch")
        assert ok_run and run_out["branch"] == good_name
        ok_sw, back = _call(session, "branch", {"op": "switch", "name": "main"})
        assert ok_sw and back["active_branch"] == "main"


# ── Providers (ScriptedClient & OpenAICompatClient with MockTransport) ───────


def test_openai_compat_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ("EMS_HARNESS_MODEL", "AGENT_MODEL", "EMS_HARNESS_BASE_URL", "EMS_HARNESS_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(var, raising=False)

    with pytest.raises(ModelError, match="EMS_HARNESS_MODEL"):
        OpenAICompatClient.from_env()

    monkeypatch.setenv("AGENT_MODEL", "gpt-test")
    monkeypatch.setenv("EMS_HARNESS_BASE_URL", "https://example.invalid/v1/")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    client = OpenAICompatClient.from_env()
    assert client.model == "gpt-test"
    assert client.base_url == "https://example.invalid/v1"
    assert client.api_key == "sk-test"


async def test_openai_compat_complete_success_and_error_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    orig_cls = httpx.AsyncClient

    def _patch_transport(handler: Any) -> None:
        transport = httpx.MockTransport(handler)
        monkeypatch.setattr(
            httpx,
            "AsyncClient",
            lambda *a, **kw: orig_cls(*a, transport=transport, **kw),
        )

    client = OpenAICompatClient(model="m1", base_url="https://mock.local/v1", api_key="k1")

    # 1. Valid response with tool calls and cached tokens
    _patch_transport(
        lambda req: httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": "Calling tool",
                            "tool_calls": [
                                {"id": "call-1", "function": {"name": "read_scenario", "arguments": "{}"}},
                            ],
                        }
                    }
                ],
                "usage": {
                    "prompt_tokens": 120,
                    "completion_tokens": 30,
                    "prompt_tokens_details": {"cached_tokens": 80},
                },
            },
        )
    )
    turn = await client.complete([{"role": "user", "content": "hi"}], [])
    assert turn.text == "Calling tool"
    assert len(turn.tool_calls) == 1 and turn.tool_calls[0].name == "read_scenario"
    assert turn.usage == Usage(120, 30, 80)

    # 2. HTTP status error
    _patch_transport(lambda _req: httpx.Response(429, text="rate limited"))
    with pytest.raises(ModelError, match="HTTP 429"):
        await client.complete([], [])

    # 3. Transport error
    def _raise_connect(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=req)

    _patch_transport(_raise_connect)
    with pytest.raises(ModelError, match="transport error"):
        await client.complete([], [])

    # 4. Invalid JSON body
    _patch_transport(lambda _req: httpx.Response(200, content=b"not-json"))
    with pytest.raises(ModelError, match="invalid JSON"):
        await client.complete([], [])

    # 5. Malformed payloads (empty choices, message=None, non-string content)
    for bad_payload in (
        {"choices": []},
        {"choices": [{"message": None}]},
        {"choices": [{"message": {"content": 123}}]},
        {"choices": [{"message": {"content": "ok"}}], "usage": {"prompt_tokens": "nan-int"}},
    ):
        _patch_transport(lambda _req, p=bad_payload: httpx.Response(200, json=p))
        with pytest.raises(ModelError, match="malformed completion payload"):
            await client.complete([], [])
