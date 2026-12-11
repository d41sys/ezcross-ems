"""Command line: write demo tasks, run one task, evaluate a split, admit playbooks."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from ems_harness.demo import scripted_dso_cap_turns, write_demo_tasks
from ems_harness.evaluation import Task, admit_candidates, evaluate, load_tasks, safe_trace_path, score, scores_to_json
from ems_harness.loop import Budget, run_agent
from ems_harness.playbooks import PlaybookLibrary
from ems_harness.providers import ModelClient, ModelError, OpenAICompatClient, ScriptedClient
from ems_harness.tools import Gate, HarnessConfig, Session


def _client(args: argparse.Namespace, task: Task) -> ModelClient:
    if args.provider == "scripted-demo":
        if task.id != "d1-dso-import-cap":
            raise ValueError("scripted-demo only has a script for task d1-dso-import-cap")
        return ScriptedClient(scripted_dso_cap_turns())
    client = OpenAICompatClient.from_env(args.model)
    if args.base_url:
        client.base_url = args.base_url.rstrip("/")
    return client


def _config(args: argparse.Namespace) -> HarnessConfig:
    return HarnessConfig(
        advisor=not args.no_advisor,
        enforce_locks=not args.no_locks,
        verify_commit=not args.no_verify,
        playbooks=args.library is not None,
    )


def _gate(args: argparse.Namespace) -> Gate:
    if not args.interactive:
        return Gate()

    def ask(name: str, payload: dict[str, Any]) -> bool:
        reply = input(f"approve {name} {json.dumps(payload)}? [y/N] ")
        return reply.strip().lower() == "y"

    return Gate(approver=ask)


def _print_event(event: dict[str, Any]) -> None:
    kind = event["kind"]
    if kind == "tool":
        mark = "ok " if event["ok"] else "ERR"
        print(f"  [{mark}] {event['name']}({event['arguments']}) -> {event['result'][:240]}")
    elif kind == "advisory":
        for line in event["lines"]:
            print(f"  [advisor] {line}")
    elif kind == "model" and event["text"]:
        print(f"  [model] {event['text'][:240]}")
    elif kind in ("stop", "model_error"):
        print(f"  [{kind}] {json.dumps({k: v for k, v in event.items() if k not in ('t', 'kind')})}")


def _add_common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--provider", choices=["openai", "scripted-demo"], default="openai")
    p.add_argument("--model", help="model id (default: EMS_HARNESS_MODEL or AGENT_MODEL)")
    p.add_argument("--base-url", help="OpenAI-compatible endpoint (default: EMS_HARNESS_BASE_URL or OpenAI)")
    p.add_argument("--library", type=Path, help="playbook library directory (enables playbooks)")
    p.add_argument("--no-advisor", action="store_true")
    p.add_argument("--no-locks", action="store_true")
    p.add_argument("--no-verify", action="store_true", help="commit without staleness/validation gate")
    p.add_argument("--max-turns", type=int, default=16)
    p.add_argument("--trace-dir", type=Path)
    p.add_argument("--interactive", action="store_true", help="ask before approve-tier tools")


async def _main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="ems-harness")
    sub = parser.add_subparsers(dest="command", required=True)
    demo = sub.add_parser("demo-tasks", help="write the synthetic demo tasks")
    demo.add_argument("out", type=Path)
    run = sub.add_parser("run", help="run one task and score it")
    run.add_argument("task", type=Path)
    _add_common(run)
    ev = sub.add_parser("eval", help="evaluate all tasks of one split")
    ev.add_argument("tasks", type=Path)
    ev.add_argument("--split", choices=["incident", "validation", "test"], required=True)
    ev.add_argument("--out", type=Path)
    _add_common(ev)
    ad = sub.add_parser("admit", help="admit or reject candidate playbooks on the validation split")
    ad.add_argument("tasks", type=Path)
    _add_common(ad)
    args = parser.parse_args(argv)

    try:
        if args.command == "demo-tasks":
            for path in write_demo_tasks(args.out):
                print(path)
            return 0

        library = PlaybookLibrary(args.library) if args.library else None
        budget = Budget(max_turns=args.max_turns)
        if args.command == "run":
            loaded = load_tasks(args.task)
            if not loaded:
                print(f"error: no tasks found in {args.task}", file=sys.stderr)
                return 1
            task = loaded[0]
            print(f"task {task.id} ({task.split}): {task.instruction}")
            session = Session.start(task.id, task.scenario, _config(args), library)
            trace = safe_trace_path(args.trace_dir, task.id) if args.trace_dir else None
            result = await run_agent(
                session,
                _client(args, task),
                task.instruction,
                gate=_gate(args),
                budget=budget,
                trace_path=trace,
                on_event=_print_event,
            )
            final = result.decision.scenario if result.decision and result.decision.scenario else session.store.current
            print(json.dumps(asdict(score(task, result, final)), indent=1, default=str))
            return 0

        tasks = load_tasks(args.tasks)
        if args.command == "eval":
            chosen = [t for t in tasks if t.split == args.split]
            scores = await evaluate(
                chosen,
                lambda t: _client(args, t),
                config=_config(args),
                library=library,
                gate=_gate(args),
                budget=budget,
                trace_dir=args.trace_dir,
            )
            text = scores_to_json(scores)
            if args.out:
                args.out.parent.mkdir(parents=True, exist_ok=True)
                args.out.write_text(text)
            print(text)
            return 0

        if library is None:
            print("error: admit needs --library", file=sys.stderr)
            return 1
        validation = [t for t in tasks if t.split == "validation"]
        for d in await admit_candidates(library, validation, lambda t: _client(args, t), config=_config(args), budget=budget):
            print(json.dumps(asdict(d), default=str))
        return 0
    except (FileNotFoundError, ModelError, ValueError, ValidationError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


def main(argv: list[str] | None = None) -> None:
    sys.exit(asyncio.run(_main(sys.argv[1:] if argv is None else argv)))
