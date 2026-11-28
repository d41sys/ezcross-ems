# How agent harnesses for energy systems differ from coding harnesses

Date: 2026-10-08. Input: four literature/repo sweeps (grid, buildings/HEMS, forecasting, safety/ops), 30 sources in total. Per-source notes: `docs/research/sources/research-*.md`.

Verification status: the sweeps were done by sub-agents that report having opened each URL. Checked by hand: **Grid-Orch** full paper (arXiv 2605.12728v2: Tables III–IV, §III–VII), **OptAgent** full PDF (arXiv 2601.20005: §2.1, §3.2.3–3.2.4, §4.1 lessons), TimeCopilot `agent.py:1079-1087`. Everything else is "per sub-agent, unchecked"; verify before quoting.

IDs here are **H1–H11** (harness changes), to avoid clashing with E1–E6 in `forecasting-agent-spec.md`.

## 1. Core difference

| | Coding harness (Pi, omp) | Energy harness (literature) |
|---|---|---|
| Agent acts on | files, shell | solvers, simulators, forecasting models, device/dispatch APIs |
| Ground truth | compiler, tests, exit code | physics and math: power balance, voltage/thermal limits, solver status, backtest vs baseline |
| Generic shell / code exec | central tool | avoided: "the LLM interacts with the simulator only through the 36 defined tools, never through arbitrary code execution" (Grid-Orch §III-A) |
| Numbers in the answer | from files the agent read | must come from tool outputs; "every numeric in the narrative maps to a field in a stored tool output object" (GridMind §3.2.1) |
| Undo | git | sandbox/digital twin before applying; rollback if a plan makes the state worse (Grid-Agent §IV-D) |
| Data | text files | long time series (8,760 h), large tables; never sent raw, only features/aggregates (HEMA, EnergyPlus-MCP, TimeCopilot) |
| Leakage | not a concept | lookahead: weather run publication time, meter latency (OpenSTEF `available_before`) |
| Regulation | none | EU AI Act Annex III(2) for safety components of electricity supply: human oversight + stop (Art. 14), lifetime logs (Art. 12) |

## 2. Recurring harness patterns (with sources)

| # | Pattern | Seen in |
|---|---|---|
| P1 | **Typed domain tools only** (capability firewall), often as MCP servers | Grid-Orch, X-GridAgent, PowerMCP, PyPSA-MCP, EnergyPlus-MCP, OptAgent |
| P2 | **Tools vs skills**: the LLM picks a deterministic multi-step workflow (e.g. PSO capacitor placement); the loop inside runs as code, not LLM turns | Grid-Orch §IV-B |
| P3 | **Three validation gates**: static pre-check → solve/simulate → post-check against constraints | Solver-Ready UC (pre-/post-solve, repair ≤ 5 iterations), PowerMCP `audit_network` / `validate_operating_point`, EnergyPlus-MCP `validate_idf` |
| P4 | **Infeasibility is a first-class result**, not an error to paper over: explicit report tool, stale results cleared | PyPSA-MCP `_build_infeasible_response`, EcoHome agent (infeasibility tool), X-GridAgent (explicit non-convergence report) |
| P5 | **Baseline hurdle**: a result is accepted only if it beats a trivial baseline | TimeCopilot (seasonal naive), EcoHome / TU Wien HEMS (MILP oracle as reference) |
| P6 | **Actionable tool errors**: error carries a hint ("load the circuit first") | Grid-Orch §IV-A, ETH MATPOWER agent (structured error report) |
| P7 | **Tool routing in two stages** when tools are many: route first, then load schemas | OptAgent: plan accuracy 0.22 with all 72 schemas vs 0.67 two-stage |
| P8 | **Human approval tiers**: reads autonomous, state changes need confirmation | HEMA (two-stage safety gate), Office-in-the-Loop (operator checks setpoints), GridMind (changes as session diffs) |
| P9 | **Retrieved worked examples** beat fine-tuning; zero-context tool lists fail | PowerChain (0% with names only), ETH (SFT ~52%) |
| P10 | **Untrusted text** (tickets, feeds) is an injection path | Li et al. 2024 (accuracy 93.8% → 43.4% under injection), TU Wien HEMS input filters |

## 3. Failure modes specific to energy agents

| Failure | Source | What a harness can do |
|---|---|---|
| Says "I scheduled it" without calling the tool (conversational short-circuit) | EcoHome (arXiv 2607.04569) | at turn end, flag action claims with no matching successful write-tool result |
| Silently relaxes a constraint (ignores power cap) | EcoHome | constraints checked by code after the tool, not by the model |
| Fabricates a schedule when infeasible | EcoHome, PyPSA-MCP | explicit infeasible outcome; no numbers from stale results |
| Code/solve runs but answers the wrong question ("non-execution bug") | ETH MATPOWER agent | post-checks against the user's spec (horizon, target, units) |
| Small/mid models skip required steps or refuse a needed action | Grid-Agent (GPT-4.1-nano 44%), OptAgent (4B worse than 1.7B), TU Wien HEMS (GPT-OSS-120B 0% multi-appliance) | eval per model before allowing it; fixed workflows (skills) for small models |
| Early plan error cascades (all-or-nothing) | OptAgent (50% >70% acc, 46% <30%) | preflight + plan check before expensive steps |
| Cost/tariff arithmetic wrong | He & Jazizadeh (cost accuracy 49%) | arithmetic only in tools |

## 4. What this changes in our design

Applies = **now** (REST, forecasting, simulation, no device connectivity) or **actuation** (only if real dispatch is ever added).

| Change | Pattern | Applies | Effect on `ezc-*` |
|---|---|---|---|
| H1 Numbers only from tool results; final answer checked: each number must appear in a tool result of this run | P1, GridMind | now | `ezc-harness` extension `claim-check` (warn first, block later) |
| H2 Short-circuit check: answer claims run/scheduled/created but no write tool succeeded → corrective steer | EcoHome | now | extension on `finishTurn` |
| H3 Skills: fixed workflows as one tool (`forecast_pipeline`: profile → check → run → wait → evaluate) | P2 | now | tool kind `skill`; atomic tools stay available |
| H4 Outcome types: compute tools return `ok \| infeasible \| failed \| not_better_than_baseline` + hint | P4–P6 | now | shared result schema; backend already gives `fallback_reason` |
| H5 Baseline hurdle: compare with the **day-ahead nomination** on the same window (Innova); no extra seasonal-naive run | P5, user decision | now | engine already emits per-row `baseline`; KPI location open (§4.3) |
| H6 Leakage: weather inputs available before forecast issue time | OpenSTEF | now | needs backend field (§5) |
| H7 Autonomy levels per tool: `read`, `simulate`, `write_task`, `dispatch` | P8 | now (`dispatch` only with actuation) | replaces `allow/approve/deny`; policy maps level → allow/approve |
| H8 Audit log: prompts, tool calls, approvals + approver, model id; append-only; stop = abort | Art. 12/14 as good practice | now (cheap); mandatory only with actuation | session JSONL + backend copy |
| H9 Two-stage tool routing once tools > ~20 | P7, OptAgent | later | keep v1 tool count small |
| H10 Untrusted text (dataset names, notes) wrapped as data | P10 | now | `<data>` blocks; never in system prompt |
| H11 Eval per model incl. local 7–8B before enabling it | failure table | now | eval set (spec E3) per model |
| — Runtime safety shield, digital-twin rollback before dispatch, real-time deadlines | Grid-Agent, Malik 2026, InstructMPC | actuation | not designed now |

Whether ezcross-ems falls under EU AI Act Annex III(2) is a legal question: it is a research EMS that does not dispatch real assets today, so it is most likely not a "safety component" [INFERENCE]. H7/H8 are adopted voluntarily because they cost little.

### 4.1 Lessons from the two large tool sets (checked by hand)

**Grid-Orch** (36 tools, 11 categories, 3 skills; ORNL, arXiv 2605.12728v2):
- Three rules shared by all tools (§IV-A): typed JSON Schema with plain-English description per parameter, validated before the handler runs; uniform JSON envelope with **explicit units**; on failure a **hint** field with recovery advice ("load the circuit first").
- Tools vs skills (Table IV): tool = 1 call, LLM extracts arguments; skill = 5–50+ calls, deterministic Python, **LLM only selects it**. Reason given: leaving the sequencing to the LLM "would introduce non-determinism, risking incorrect tool ordering or missed steps" (§IV-B).
- The frontend picks the chart from the typed tool JSON; the LLM grounds its text on the same JSON (§V-C, Alg. 1).
- Same stack as ours: Next.js + FastAPI + PostgreSQL + JWT, Ollama/llama-cpp for local (§V-A, §III-C). Local Llama 3.1 8B completed all four 123-bus workflows, 8.3–15.6 s vs cloud 4.2–9.1 s (Table V).
- Own limitation: as the tool catalog grows, overlapping descriptions reduce selection accuracy (§VII-B).

**OptAgent** (72 tools, 11 specialist agents; Syracuse/PNNL, arXiv 2601.20005):
- All 72 schemas in one prompt: tool-selection accuracy 0.22; two-stage (route on names only, then load schemas of chosen tools): 0.69; plan accuracy 0.22 → 0.67; orchestrator tokens −16% (§3.2.1).
- All-or-nothing: 50.0% of runs > 70% accuracy, 46.1% < 30%, 3.8% in between; early planning errors cascade (§3.2.3).
- Multi-tool argument mapping, not multi-agent coordination, is the main bottleneck (§3.2.3).
- Bigger is not always better: 4B had more complete failures than 1.7B (49.3% vs 45.2%); mid-size models "mean well but do harm" (§3.2.2).
- When a specialist deviates from the plan, accuracy drops 26.2%; dropping a planned tool is the worst (−39.1%) (§3.2.4).
- Lesson 4, agent-native tools: nested dicts, optional fields and complex config objects caused failures "even when the agent's intent is correct"; fix by flattening, atomic tools, enums, validated defaults, docs written for the LLM, and redesign from tool-failure logs (§4.1.4).
- Lesson 5: ambiguous requests cause early routing errors; use structured request templates and clarification loops (§4.1.5).

What we take: H3 (skills), H4 + units + hint envelope, flat enum-typed tool parameters (our `update_forecast_task.advanced_config` is a nested dict today → split it), two-stage routing deferred to H9, per-model eval H11 including small local models, clarification via `ask_user` before planning.

### 4.2 Baselines and use cases across sources

Runtime = the harness computes the baseline on every request and acts on it. Eval = the baseline appears only in the paper's experiments.

| System | Use case | Baseline | Runtime or eval | Checked |
|---|---|---|---|---|
| TimeCopilot | pick + run a forecast model for any series | seasonal naive always added to the candidates (`agent.py:456-457`); output rejected via `ModelRetry` if not better (`:1084`) | **runtime** | by hand |
| OpenSTEF v4 (`d14fa68`) | operational short-term load forecasting (Alliander) | `BaseCaseForecaster`: repeat last week, 14-day fallback (`openstef-models/.../base_case_forecaster.py`); `BenchmarkComparisonPipeline` compares runs | model is available; no automatic per-forecast comparison found by grep | by hand |
| DCATS (Visa) | choose training data for forecasting models | best-so-far validation MAE; stop when no proposal beats it | runtime | per sub-agent |
| FLAIRR-TS (Google) | LLM forecaster with prompt refinement | best prompt so far (`P_best`) as fallback | runtime | per sub-agent |
| Grid-Orch | DER interconnection screening, 24 h QSTS voltage study, capacitor placement (§VI) | results compared with direct OpenDSS scripting | eval | by hand |
| OptAgent | effect of HVAC/battery/control upgrades on energy, cost, comfort, flexibility (abstract, §2.3) | baseline building config vs upgraded config | the scenario comparison **is** the use case | by hand |
| TU Wien HEMS | schedule washing machine, dishwasher, EV on day-ahead prices | MILP cost optimum | eval | per sub-agent |
| EcoHome (Coventry) | appliance + battery scheduling on Octopus Agile prices | MILP (PuLP/CBC) oracle savings | eval | per sub-agent |
| Office-in-the-Loop (Mitsubishi) | HVAC setpoints in a real office | pre-deployment energy and comfort | eval | per sub-agent |
| MSRA LLM control | HVAC control in BEAR simulator | PPO and MPC | eval | per sub-agent |

Pattern: only forecasting agents check a baseline **at runtime** (TimeCopilot, and best-so-far loops in DCATS/FLAIRR-TS). Scheduling/control agents use an optimiser oracle only to evaluate the agent in the paper. For ezcross: the forecast baseline (H5) belongs at runtime; for optimisation the oracle is the optimiser itself, so the agent should call it rather than schedule by reasoning.

### 4.3 Workflow of each study, and the flow ezcross should follow

| Study | Flow (in order) | Who fixes the order | Checked |
|---|---|---|---|
| TimeCopilot | features → cross-validate several models incl. seasonal naive → pick lowest MASE → forecast → anomaly detection; output validator retries if not better than seasonal naive | system prompt "MUST complete all four steps … in order" (`agent.py:477-516`) + validator (`:1079`) | by hand |
| Grid-Orch (DER screening, §VI-B) | modify circuit → power flow → all bus voltages → violation-analysis skill → chart + grounded text | LLM for atomic chains; skill code for optimisation | by hand |
| OptAgent | concierge clarifies goal → orchestrator routes on tool names → loads schemas of chosen tools → plan with params, expected outputs, validation checks → specialists execute → compare baseline vs upgraded config → synthesis | orchestrator plan; specialists should not deviate (−26.2% when they do) | by hand |
| Solver-ready UC (USC/BNL) | extract parameters → pre-solve validation → build MILP → solve → post-solve feasibility → diagnose + repair, max 5 rounds | fixed pipeline | per sub-agent |
| Grid-Agent (Toronto) | detect violations → plan by priority (reconfigure → battery → curtail) → execute in sandbox → validate → roll back if worse → summarise | fixed agent roles | per sub-agent |
| Last-Mile (Trip.com) | numeric model makes base forecast → agent edits only via checked operations, history immutable → reflection when actuals arrive, stored as memory | fixed workspace rules | per sub-agent |
| HEMA (Arizona) | classify intent (4 votes) → discover devices/limits → explain action → user confirms → act | fixed gates | per sub-agent |

Common skeleton: **clarify → ground in data facts → plan → pre-check → deterministic execution → post-check against baseline/constraints → repair or report → explain with tool numbers → learn from actuals later.** No study lets the LLM produce the numbers; all of them fix the order of the critical steps in code or a hard prompt rule.

Note: TimeCopilot sends the series to the LLM "as a list of numbers" (`agent.py:459-460`); ezcross keeps aggregates-only (spec E6).

Proposed ezcross forecasting flow. The start follows **OptAgent** (concierge clarifies the goal, then the orchestrator plans on tool names before loading schemas); the `forecast_pipeline` skill fixes steps 3–6; the LLM handles 0–2 and 7.

```mermaid
flowchart TD
  C[0 Clarify, OptAgent concierge: site, target, horizon,<br/>issue time / protocol, weather source] --> G[1 Ground: dataset, profile, target ≠ Nominatie?, Nominatie present?]
  G --> P[2 Plan, OptAgent two-stage: route on tool names, then schemas]
  P --> PF[3 Preflight: resolution, covariates, lat/lon, history, in-sample,<br/>Nominatie not an input, target-lag cutoff for the protocol]
  PF -->|block| C
  PF --> A[4 Approve + run<br/>Celery job]
  A --> W[5 Wait: queued too long → 'no worker']
  W --> PC[6 Post-check: model actually used, fallback,<br/>KPIs vs Nominatie on the same scored steps]
  PC -->|failed / worse than Nominatie| R[Repair: propose another model or auto,<br/>max 2 rounds, user approves]
  R --> PF
  PC --> E[7 Explain: numbers from tool results only;<br/>state protocol + weather source; say plainly if worse than Nominatie]
  E -.-> L[8 Later: actuals arrive → compare → playbook note]
```

Baseline decision (2026-10-08, user): for Innova data the baseline is the **day-ahead nomination** (`Nominatie [kWh]`), scored against the realisation (`Realisatie [kWh]`), not seasonal naive. Rules, taken from the Korea research repo `tiendat/tsresearch` (`idea-stage/docs/research_contract.md`, `HANDOFF.md`, `experiments/unified_val_h36_comparison.py`):
- Score Nominatie with the **same metric function on the same delivery hours** as the model: `cm(Realisatie, Nominatie)` → MAE, RMSE, sMAPE, Corr (`unified_val_h36_comparison.py:65-75`).
- Nominatie is an **external reference only**: never an input covariate, never a residual base (`HANDOFF.md:13`, contract §1). The same applies to `Onbalans Vol [kWh]`, which is derived from Realisatie and Nominatie [INFERENCE from the name; formula unchecked]: preflight blocks any covariate on a configured forbidden list (`nominatie`, `onbalans`).
- ~~12:00 D-1 / H = 36 h protocol~~ — **superseded** by the 09:00 D-1 M1 protocol below (OVERVIEW.md, 28/09/2026). The older numbers used realised-weather oracle inputs and are not the current reference.
- If the task's target **is** Nominatie (some seeded tasks do this: `backend/app/seed_forecasting_real.py:267, :295`), there is no baseline; report "no baseline".

In ezcross the engine already writes Nominatie per forecast row as `baseline` (`_baseline_values`, `workflow.py:223-238`, `:887-888`) and excludes it from the target; baseline KPIs are not computed there (not found).

Correction (2026-10-08): the earlier comparison used the wrong data and the superseded 12:00 D-1 contract. The current reference is the research repo's `OVERVIEW.md` (written 2026-09-28). Facts from that file:
- **Run milestones** (Innova, 28/09/2026): M1 submit 09:00 D-1 (all backtests); M2 re-runs later on D-1 (not submitted, not backtested); M3 intraday 00:00 D (not backtested) (§0).
- **M1 protocol**: lookback 96 h (portfolio + KNMI observed up to 08:00 D-1); future 09:00 D-1 → 24:00 D from weather forecasts **issued before the gate**; output 40 h; score the 24 h of day D; 5-seed ensemble; weekly block-bootstrap CI (§3).
- **Splits**: train 2024; validation H1 2025; walk-forward 2025 (month m picks config from months < m); hold-out 2026; shadow from 09/2026 decides replacing Nominatie (§3).
- **Result**: figures are not published here; they stay with the data owner.
- Weather validity matters: ECMWF 00Z D-1 arrives 08:45–09:35, after the summer gate, so older reports using it were optimistic (§2.1, §6.1).

Consequences for the harness flow: step 0 must fix the **milestone** (M1/M2/M3); preflight must check every weather input was **issued before the gate** of that milestone (this is H6) and that target history stops at the milestone's data cutoff; post-check compares with Nominatie on **day D hours only**, reports a **block-bootstrap CI**, and says "not significant" when the CI crosses 0. The ezcross engine today has none of: issue-time-aware weather, 40 h output scored on 24 h, warm monthly retrain, bootstrap CI (gaps to confirm in code).

## 5. Open questions
1. Does the backend record when each weather forecast run was issued (needed for H6)?
2. Baseline for H5 = nomination (§4.3). Still open: where nomination KPIs are computed, and what to use for datasets without a nomination column (report "no baseline" rather than invent one).
3. Optimisation (battery dispatch) tools: infeasible outcome and slack reporting must come from the optimiser; confirm what the existing optimisation service returns.
