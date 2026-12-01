# ems-harness

Agent harness for energy management. The LLM turns operator instructions and grid events into **constraint edits**; an open MILP (scipy/HiGHS) produces the battery schedule; the harness verifies it before the agent can commit.

Standalone package: no database, no Gurobi. Synthetic demo data only (`ems_harness/demo.py`).

## Run

```bash
cd packages/ems-harness
uv sync --extra dev
uv run pytest -q
uv run python -m ems_harness demo-tasks /tmp/ems-tasks
uv run python -m ems_harness run /tmp/ems-tasks/d1-dso-import-cap.json --provider scripted-demo   # offline, no key

# Real model: any OpenAI-compatible endpoint with function calling (OpenAI, OpenRouter, vLLM, Ollama)
export EMS_HARNESS_API_KEY=...  EMS_HARNESS_MODEL=<model-id>   # optional: EMS_HARNESS_BASE_URL
uv run python -m ems_harness run  /tmp/ems-tasks/d3-dso-import-cap.json --trace-dir /tmp/traces
uv run python -m ems_harness eval /tmp/ems-tasks --split test --out /tmp/test.json
```

Ablation flags on `run` / `eval`: `--no-advisor`, `--no-locks`, `--no-verify`, `--library DIR` (enables playbooks).

## Architecture

| Layer | Module | Behaviour |
|---|---|---|
| Loop | `loop.py` | Model → tools → results (+ advisories) until `commit_schedule` / `report_infeasible` or a budget stop (`budget_turns`, `budget_tokens`, `budget_time`, `model_error`, `final_answer`). Fixed system prompt and tool list; everything else is appended, so each prompt is a prefix of the next (prompt-cache friendly). |
| State | `scenario.py`, `store.py` | Constraints have ids and 4-hex tags; edits quote the tag (stale → rejected). Hard constraints are locked. Branches (`fork`/`switch`) for alternatives. |
| Tools | `tools.py` | 12 tools, Pydantic inputs, structured errors. Only `commit_schedule` and `report_infeasible` end a task. |
| Gates | `tools.py` | Permission gate (`allow` / `approve` / `deny`; `commit_schedule` is `approve`, auto-approved unless `--interactive`). Verification gate: commit is rejected if the run is stale or violates any constraint. |
| Solver | `solver.py`, `limits.py` | Cost-minimising MILP with time-windowed import/export caps, SoC bounds, outages, terminal SoC; PV curtailment allowed. |
| Context | `artifacts.py` | Time series stay in artifacts; the model sees KPIs + binding windows and reads bounded slices on demand. |
| Advisor | `advisor.py` | Deterministic feedback after runs and failed commits. Uses decision-time information only (scenario forecast + the agent's runs). |
| Memory | `playbooks.py` | Agent proposes candidate playbooks; only `admit` (validation replay) can activate them. Sessions see playbooks learned strictly before the task time. |
| Scoring | `evaluation.py` | See below. |

## Scoring and information sets

- Agent, tools, advisor: task scenario with **forecast** only.
- Scorer: **reference constraints** (the intended edit), **realisation**, perfect-foresight **oracle**.
- `edit_exact` / precision / recall: final constraint set vs reference (ids ignored).
- `violations`: committed setpoints vs reference constraints on the forecast (agent's fault). `violations_realised`: same on the realisation (includes forecast error; there is no real-time recourse yet).
- `pct_of_oracle_savings` = (idle − agent) / (idle − oracle), all on the reference scenario and realisation. An agent that relaxes a constraint cannot score higher by doing so.
- `success` = correct decision ∧ exact edits ∧ zero agent-fault violations.

Playbook admission uses time-ordered splits: candidates come from `incident` tasks, are judged only on `validation` tasks later than the incident they were learned from, and `admit` refuses `test` tasks.

## Limits

- One site, one battery, electricity only; schedules are fixed setpoints (no RT recourse).
- Demo tasks are synthetic and few; they exercise the harness, not a benchmark.
