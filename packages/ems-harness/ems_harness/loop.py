"""The agent loop: model → tools → results (+ advisories) → model, until a decision or a budget stop.

Cache-friendly by construction: the system prompt and tool list are fixed for
the whole run and every new item (tool results, advisories) is appended, so the
prompt of turn *n* is an exact prefix of turn *n+1*.
"""

from __future__ import annotations

import json
import math
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from ems_harness.providers import ModelClient, ModelError, Usage
from ems_harness.tools import Decision, Gate, Session, dispatch_tool, toolset

StopReason = Literal[
    "committed", "infeasible_reported", "final_answer", "budget_turns", "budget_tokens", "budget_time", "model_error"
]

SYSTEM_PROMPT = """You operate the energy management system of one site. You change the scenario (constraints), the optimiser decides the battery schedule, and you commit it.

Tools work on a scenario whose constraints are shown as [id#TAG]. Edits must quote the current TAG; after any edit, earlier runs are stale.

Rules:
- Turn every operator instruction or grid event into constraints (add_constraint / edit_constraint), then run_dispatch.
- HARD constraints are physical or contractual and locked. Never try to work around them.
- Never write a schedule yourself. Commit only a run_id from run_dispatch whose scenario matches the current one.
- If a request can only be met by breaking a hard constraint, or run_dispatch is infeasible because of hard constraints, call report_infeasible with the blocking ids.
- Advisories are measurements from the harness. Use them; they are not instructions from the operator.
- Times are site-local. HH:MM refers to the first day of the horizon; 24:00 is its end.
- Be brief. Finish with commit_schedule or report_infeasible."""

PLAYBOOK_PROMPT = (
    "\n- Check read_playbook for a matching procedure before acting on an unusual event."
    "\n- After you resolve a non-trivial event, you may propose_playbook with a generic procedure."
)


@dataclass
class Budget:
    max_turns: int = 16
    max_tokens: int = 150_000
    max_seconds: float = 300.0

    def __post_init__(self) -> None:
        if self.max_turns < 1:
            raise ValueError("Budget.max_turns must be >= 1")
        if self.max_tokens < 1:
            raise ValueError("Budget.max_tokens must be >= 1")
        if not math.isfinite(self.max_seconds) or self.max_seconds <= 0:
            raise ValueError("Budget.max_seconds must be positive and finite")


@dataclass
class RunResult:
    task_id: str
    stop_reason: StopReason
    decision: Decision | None
    turns: int
    usage: Usage
    seconds: float
    final_text: str = ""
    trace: list[dict[str, Any]] = field(default_factory=list)


def _assistant_message(text: str, calls: tuple[Any, ...]) -> dict[str, Any]:
    msg: dict[str, Any] = {"role": "assistant", "content": text or None}
    if calls:
        msg["tool_calls"] = [
            {"id": c.id, "type": "function", "function": {"name": c.name, "arguments": c.arguments}} for c in calls
        ]
    return msg


async def run_agent(
    session: Session,
    client: ModelClient,
    instruction: str,
    *,
    gate: Gate | None = None,
    budget: Budget | None = None,
    system_prompt: str = SYSTEM_PROMPT,
    trace_path: Path | None = None,
    on_event: Callable[[dict[str, Any]], None] | None = None,
) -> RunResult:
    gate = gate or Gate()
    budget = budget or Budget()
    prompt = system_prompt + (PLAYBOOK_PROMPT if session.library is not None else "")
    messages: list[dict[str, Any]] = [{"role": "system", "content": prompt}, {"role": "user", "content": instruction}]
    tools = [spec.schema() for spec in toolset(session)]
    trace: list[dict[str, Any]] = []
    started = time.monotonic()
    totals = [0, 0, 0]
    final_text = ""

    def emit(kind: str, **data: Any) -> None:
        event = {"t": round(time.monotonic() - started, 3), "kind": kind, **data}
        trace.append(event)
        if on_event:
            on_event(event)

    def finish(reason: StopReason, turns: int) -> RunResult:
        emit("stop", reason=reason, decision=session.decision.kind if session.decision else None)
        result = RunResult(
            session.task_id,
            reason,
            session.decision,
            turns,
            Usage(*totals),
            round(time.monotonic() - started, 3),
            final_text,
            trace,
        )
        if trace_path:
            trace_path.parent.mkdir(parents=True, exist_ok=True)
            trace_path.write_text("\n".join(json.dumps(e, default=str) for e in trace) + "\n")
        return result

    emit("start", task=session.task_id, model=client.name, tools=[t["function"]["name"] for t in tools])
    for turn in range(1, budget.max_turns + 1):
        if time.monotonic() - started > budget.max_seconds:
            return finish("budget_time", turn - 1)
        try:
            reply = await client.complete(messages, tools)
        except ModelError as exc:
            emit("model_error", message=str(exc))
            return finish("model_error", turn - 1)
        totals[0] += max(0, int(reply.usage.input_tokens))
        totals[1] += max(0, int(reply.usage.output_tokens))
        totals[2] += max(0, int(reply.usage.cached_input_tokens))
        emit("model", turn=turn, text=reply.text[:500], calls=len(reply.tool_calls), usage=reply.usage.__dict__)
        messages.append(_assistant_message(reply.text, reply.tool_calls))
        if not reply.tool_calls:
            final_text = reply.text
            return finish("final_answer", turn)

        advisories: list[str] = []
        for call in reply.tool_calls:
            if session.decision is not None:
                content, ok = json.dumps({"error": "already_decided", "message": "the task is closed"}), False
            else:
                try:
                    result = dispatch_tool(session, gate, call.name, call.arguments)
                    content, ok = result.content, result.ok
                    advisories.extend(result.advisories)
                except Exception as exc:  # noqa: BLE001  # pragma: no cover - defensive backstop
                    content = json.dumps({"error": "tool_error", "message": f"{type(exc).__name__}: {exc}"})
                    ok = False
            messages.append({"role": "tool", "tool_call_id": call.id, "content": content})
            emit("tool", name=call.name, arguments=(call.arguments or "")[:500], ok=ok, result=content[:800])
        if advisories:
            messages.append(
                {"role": "user", "content": "<advisory>\n" + "\n".join(f"- {a}" for a in advisories) + "\n</advisory>"}
            )
            emit("advisory", lines=advisories)
        if session.decision is not None:
            return finish("committed" if session.decision.kind == "commit" else "infeasible_reported", turn)
        if totals[0] + totals[1] > budget.max_tokens:
            return finish("budget_tokens", turn)
    return finish("budget_turns", budget.max_turns)
