# Literature review: why ezcross-ems needs an AI agent, and how its base compares

Date: 2026-11-23. Review type: narrative/scoping (no systematic protocol, no new screening).
Inputs: the four source sweeps in `docs/research/sources/` (30 sources, 2023–2026), the synthesis in `ems-agent-harness-research.md`, the product survey in `ems-competitive-analysis.md`, and seven added references on reproducibility and research agents (§6, verified by search on 2026-11-23).

Verification levels used below: **checked** = read by hand (Grid-Orch, OptAgent, TimeCopilot, per `ems-agent-harness-research.md`); **sweep** = reported by a sub-agent sweep, not re-checked; **abstract** = confirmed from the paper's landing page only.

## 1. Research question

> Does a lab EMS for flexibility research need an LLM agent, and what does ezcross-ems already have compared with published energy agents and research agents?

- System: research EMS (simulation, forecasting, optimisation, research archive), no device control.
- Intervention: a tool-grounded LLM agent over the platform.
- Comparators: published energy agents (grid, building/HEMS, forecasting), research agents, commercial EMS.
- Outcomes: reproducibility, correctness of numbers, constraint safety, knowledge transfer.

## 2. Why the lab needs an agent

### 2.1 The problem is knowledge loss, not missing algorithms

- Energy research lags other fields in open data and code, which blocks reproduction and comparison of model results (Pfenninger et al., 2017) [R1].
- The lab shows the same pattern locally (`docs/problem-statement.md` §2): results stored as `.pkl` files without git, the same baselines in two codebases with different versions, a penalty configured in two places, parallel research folders with no shared environment.
- Consequence: the bottleneck is finding, rerunning and comparing past studies. An archive alone does not solve it, because a new PhD must still know what exists and how to rerun it. An agent is the interface that turns the archive into answers ("what has the lab done on RT battery dispatch?") and actions (rerun, fork, compare).

### 2.2 RL results need repeatable, multi-seed runs, which are tedious by hand

- Deep RL results vary strongly with random seeds and implementation details; single-run comparisons mislead (Henderson et al., 2018) [R2].
- With few runs, point estimates are unreliable; interval estimates (bootstrap CIs) are needed (Agarwal et al., 2021) [R3].
- This is why the problem statement defines *statistical* reproducibility (N seeds, mean ± CI). Running N seeds, collecting artifacts and computing CIs is procedural work an agent can drive through fixed tools, so the researcher does not skip it.

### 2.3 A plain LLM chatbot is not enough: numbers must come from tools

- LLMs in the electric energy sector are limited on domain-specific accuracy, numerical reasoning and safety; the authors call for domain tools and grounding (Majumder et al., 2024) [R4, abstract].
- A building EMS agent scored 74–97% on control, memory, scheduling and analysis queries but only 49% on cost estimation (He & Jazizadeh, 2025) [R7, abstract].
- EcoHome (five LLM backends vs a MILP oracle) reports fabricated schedules, failed commitments, and "reasoning-to-action failures" where the model explains a deadline correctly but commits an invalid schedule; low cost did not guarantee feasible behaviour. Agents still captured 96.7–98.0% of the oracle's savings over seven days, and the authors conclude every committed schedule must pass an independent deterministic feasibility validator (Jonah et al., 2026) [R8, abstract].
- Implication: the agent must be a **harness around solvers and simulators**, not a chat model with energy knowledge. Every published energy agent in the sweeps follows this design (§3).

### 2.4 Research agents show the loop works, but only with humans in it

- The AI Scientist automates idea → code → experiment → paper (Lu et al., 2024) [R5, abstract]. It targets autonomy, not reproducibility of an existing lab's archive.
- Agent Laboratory uses LLM agents as research *assistants*; the abstract reports that human feedback at each stage improves quality and that cost drops 84% compared with earlier autonomous methods (Schmidgall et al., 2025) [R6, abstract].
- Implication for ezcross: copilot, not autonomous scientist. The agent proposes and runs; the researcher approves and publishes to the archive.

### 2.5 Summary of the argument

| Need (problem statement) | Evidence | What the agent contributes |
|---|---|---|
| Find past studies | [R1], local signs §2.1 | Query the archive and knowledge base in plain language |
| Exact and statistical reproducibility | [R2], [R3] | Drive multi-seed runs and CIs through fixed tools |
| Correct numbers | [R4], EcoHome, He & Jazizadeh | Numbers only from tool results, checked in code |
| Onboard new PhDs | problem statement worked example | Learn → reproduce → fork → compare → archive in one session |
| Keep researcher in control | [R6] | Approval on state-changing tools |

## 3. What the literature agrees on

Recurring design patterns from 30 sources (`ems-agent-harness-research.md` §2):

| # | Pattern | Main sources |
|---|---|---|
| P1 | Typed domain tools only; no arbitrary code execution | Grid-Orch (checked), GridMind, PowerMCP, PyPSA-MCP, EnergyPlus-MCP, OptAgent (checked) |
| P2 | Skills: deterministic multi-step workflows the LLM only selects | Grid-Orch §IV-B (checked) |
| P3 | Pre-check → solve → post-check against constraints | Solver-Ready UC, PowerMCP, EnergyPlus-MCP |
| P4 | Infeasibility is a result, not an error | PyPSA-MCP, EcoHome, X-GridAgent |
| P5 | Baseline hurdle at runtime | TimeCopilot (checked) |
| P6 | Tool errors carry recovery hints | Grid-Orch (checked), ETH MATPOWER agent |
| P7 | Two-stage tool routing for large tool sets | OptAgent: tool selection 0.22 → 0.69 (checked) |
| P8 | Reads autonomous, writes need approval | HEMA, Office-in-the-Loop, GridMind |
| P9 | Small models need per-model evaluation | Grid-Agent, OptAgent, TU Wien HEMS |
| P10 | Untrusted text is an injection path | Li et al. 2024 [R9, abstract: bad-data injection validated on real grid data]; 93.8% → 43.4% accuracy under injection [sweep, unchecked] |

No study lets the LLM produce the numbers, and all fix the order of critical steps in code or a hard prompt rule.

## 4. How the ezcross base compares

### 4.1 What exists in the repo today

| Component | Location | Content |
|---|---|---|
| Agent harness (TypeScript) | `harness/packages/ezc-*` | Agent loop, sessions (JSONL audit), Anthropic / OpenAI / local OpenAI-compatible models |
| Agent tools | `ezc-harness/src/ems/` | 10 tools: `ask_user`, `list_datasets`, `model_catalog`, `list_forecast_tasks`, `create_forecast_task`, `update_forecast_task`, `run_forecast`, `get_runs`, `forecast_pipeline` (skill), `search_eu_law` |
| Guards | `ezc-harness/src/extensions/builtin/` | `claim-check` (numbers must appear in tool results), `short-circuit`, `approval`, `budget`, `loop-guard`, `untrusted-text`, `tool-result-eviction` |
| Agent eval | `ezc-cli` `ezc eval` | 20-case forecasting set, fixture backend, rule-based scoring, per-model reports; scripted floors 0/20, 1/20 and ceiling 20/20 |
| Multi-user host | `ezc-server` (ADR 0007) | WebSocket, ticket handshake, one session per user |
| Constraint-editing EMS agent (Python) | `packages/ems-harness` | LLM edits constraints; open MILP (HiGHS) solves; commit rejected if stale or violating; tagged edits, branches, advisor, playbooks admitted only by validation replay on time-ordered splits; scored against a perfect-foresight oracle; ablation flags |
| Backend agent services | `backend/app/services/agent/` | Orchestrator, bounded specialists (one level deep), plan service, session audit |

### 4.2 Pattern coverage: ezcross vs published agents

Y = implemented or reported; P = partial; — = not found in the sources read (for GridMind and EcoHome these are unchecked sweeps), which is not evidence of absence.

| | GridMind | Grid-Orch | OptAgent | TimeCopilot | EcoHome | **ezcross (`ezc-*` + `ems-harness`)** |
|---|---|---|---|---|---|---|
| Domain | transmission OPF / N-1 | distribution simulation | building operations | general forecasting | home scheduling | forecasting + battery dispatch, research archive (planned) |
| P1 typed tools only | Y | Y (36) | Y (72) | Y | Y | **Y** (10 + 12) |
| P2 skills | — | Y | P (plans) | P (fixed prompt order) | — | **Y** `forecast_pipeline` |
| Numbers checked **in code** | P (prompt rule + physics checks) | P (grounded on JSON) | — | — | — | **Y** `claim-check` |
| Short-circuit detection | — | — | — | — | reports the failure | **Y** `short-circuit` |
| P3/P4 verify + infeasible outcome | Y | P | P | — | Y | **Y** in `ems-harness` (verify gate, `report_infeasible`) |
| P5 baseline / oracle | eval only | eval only | baseline vs upgraded config | **runtime** | eval only (MILP oracle) | **runtime** for forecasting (nomination; KPI location open), **oracle score** in `ems-harness` |
| P8 approval tiers | session diffs | — | — | — | — | **Y** approval extension + `commit_schedule` approve |
| P9 per-model eval incl. local | Y (cloud) | Y (Llama 3.1 8B) | Y (1.7B–4B) | — | Y | **Y** `ezc eval`, local models |
| P10 untrusted-text guard | — | — | — | — | — | **Y** `untrusted-text` |
| Learned memory with leakage control | diff log | — | — | — | — | **Y** playbooks, time-ordered admission |

Sources: `ems-agent-harness-research.md` §2–4 and `sources/`. Grid-Orch, OptAgent, TimeCopilot checked; GridMind, EcoHome from sweeps.

### 4.3 Against commercial EMS

From `ems-competitive-analysis.md` §4: operational vendors (Siemens DEMS, GridBeyond, gridX, Kiwigrid) lead on markets, device integration and fleets; none of the ten products publishes its methods, and none documents an agent over a research archive. ezcross does not compete on device control (out of scope, ADR 0006) and is behind on market bidding and alarms.

### 4.4 Where ezcross is ahead

1. **Numeric grounding and short-circuit checks enforced in code.** Among the five systems in §4.2, numeric grounding is a prompt rule (GridMind; its physics checks are in code) and the short-circuit failure is only reported (EcoHome). Untrusted-text filtering is not unique to ezcross: TU Wien HEMS reports input filters [sweep].
2. **Agent evaluation built into the product**: per-model eval with scripted floors and ceiling; `ems-harness` scores constraint edits against a reference and savings against a perfect-foresight oracle, so relaxing a constraint cannot raise the score.
3. **Leakage-aware memory**: playbooks can only be admitted on validation tasks later than the incident they came from. No reviewed energy agent reports this.
4. **Research framing**: the target use (archive, reproduce, fork, compare) is not covered by any reviewed energy agent; the research agents [R5, R6] do not address reproducing an existing lab's archive.

### 4.5 Where ezcross is behind or unproven

1. **Archive tools do not exist yet**: build environment, run/fork study, compare runs, query knowledge base are missing (`problem-statement.md` §2 gap table). The core justification in §2.1 is not yet implemented.
2. **Tool coverage is forecasting-only** in `ezc-*`; dispatch lives in the standalone `ems-harness` (one site, one battery, no real-time recourse, synthetic tasks).
3. **No published evaluation**: the 20-case forecasting set and the `ems-harness` demo tasks exercise the harness; they are not a benchmark. Grid-Orch, GridMind and OptAgent report results on IEEE test systems or larger task sets.
4. **Two-stage routing (P7) not built**; fine at 10 tools, needed above about 20 (OptAgent).
5. **Two agent stacks** (Bun `ezc-*` and Python `backend/app/services/agent/`) overlap; the literature systems each have one.

## 5. Gaps a paper could claim

| Gap | Supported by | ezcross status |
|---|---|---|
| Agent over a reproducible research archive for energy flexibility | No reviewed source covers it (§4.4) | Design agreed (ADR 0014); tools missing |
| Constraint-editing agent scored against an oracle with leakage-controlled memory | Oracles are eval-only in EcoHome / TU Wien HEMS | Implemented in `ems-harness`, synthetic tasks only |
| Code-enforced numeric grounding, measured per model | Failure reported by EcoHome, He & Jazizadeh | Implemented (`claim-check`, D5 invariant in eval) |
| Multi-market DA → RT benchmark as the agent's test bed | CityLearn has no market products; Grid2Op is TSO topology (`paper-a-benchmark-plan.md`) | Deferred (Paper A) |

Confidence: **medium**. The "no one does X" claims rest on 30 sources from four targeted sweeps, not a systematic search; a systematic search (arXiv, IEEE Xplore, Scopus) is needed before writing them in a paper.

## 6. References

Added in this review (verified by search 2026-11-23):

- [R1] Pfenninger, S., DeCarolis, J., Hirth, L., Quoilin, S., Staffell, I. (2017). The importance of open data and software: Is energy research lagging behind? *Energy Policy* 101, 211–215. https://doi.org/10.1016/j.enpol.2016.11.046
- [R2] Henderson, P. et al. (2018). Deep Reinforcement Learning that Matters. *AAAI*. https://arxiv.org/abs/1709.06560 [not re-verified this session]
- [R3] Agarwal, R. et al. (2021). Deep Reinforcement Learning at the Edge of the Statistical Precipice. *NeurIPS*. https://arxiv.org/abs/2108.13264 [not re-verified this session]
- [R4] Majumder, S. et al. (2024). Exploring the capabilities and limitations of large language models in the electric energy sector. *Joule* 8(6), 1544–1549. https://arxiv.org/abs/2403.09125
- [R5] Lu, C. et al. (2024). The AI Scientist: Towards Fully Automated Open-Ended Scientific Discovery. arXiv preprint. https://arxiv.org/abs/2408.06292
- [R6] Schmidgall, S. et al. (2025). Agent Laboratory: Using LLM Agents as Research Assistants. *Findings of EMNLP 2025*. https://aclanthology.org/2025.findings-emnlp.320
- [R7] He, T., Jazizadeh, F. (2025). Context-aware LLM-based AI Agents for Human-centered Energy Management Systems in Smart Buildings. arXiv preprint. https://arxiv.org/abs/2512.25055
- [R8] Jonah, S., Moses, Q., Babatunde, A., Ajao-Olarinoye, M., Bammeke, D. (2026). LLMs for Agentic Home Energy Management (EcoHome). arXiv preprint, v2. https://arxiv.org/abs/2607.04569
- [R9] Li, J., Yang, Y., Sun, J. (2024). Risks of Practicing Large Language Models in Smart Grid: Threat Modeling and Validation. arXiv preprint, v3. https://arxiv.org/abs/2405.06237

Energy-agent sources (full tables with URLs and what was opened):

- Grid / power systems: GridMind, Solver-Ready UC, Grid-Orch, Grid-Agent, ETH MATPOWER agent, X-GridAgent, PowerChain — `sources/research-grid-agents.md`
- Buildings / HEMS: OptAgent, EnergyPlus-MCP, TU Wien HEMS, He & Jazizadeh, Office-in-the-Loop, MSRA LLM control, Zhang et al. BEM agent, HEMA — `sources/research-building-agents.md`
- Forecasting: TimeCopilot, OpenSTEF, FLAIRR-TS, Last-Mile (Trip.com), EcoHome, Manjunath & Pruefer review, TimeART, DCATS — `sources/research-forecast-agents.md`
- Safety / regulation: EU AI Act, PowerMCP, PyPSA-MCP, EnergyPlus-MCP, InstructMPC, Grid-Agent, Malik 2026, Li et al. 2024 — `sources/research-safety-agents.md`

Most of these are arXiv preprints (2025–2026), not peer-reviewed; label them as preprints when citing.
