# Forecasting Agent v1: feature spec (grounded)

Status: draft for review, 2026-10-08. Every feature cites the source it is taken from.
Scope: forecasting only. Optimisation is out of scope for v1.

## Reference implementation
**TimeCopilot** (Garza & Rosillo, arXiv 2509.00616; accepted at the NeurIPS 2025 BERTs workshop per its README; MIT; repo `TimeCopilot/timecopilot`, read at commit `11c7057`, 2026-09-29). Pieces reused as design, read from source:

| TimeCopilot piece | Source | What it does |
|---|---|---|
| Parameter parser agent | `timecopilot/utils/experiment_handler.py:36-69` | Separate LLM call with a typed output (`DatasetParams`: `freq`, `h`, `seasonality`) that extracts parameters from the query; missing → `None` |
| Explicit args override the parser | `experiment_handler.py:128-134` | User-provided values win over LLM-extracted ones |
| Defaults when absent | `experiment_handler.py:115-117` | freq inferred from data, seasonality from freq, `h = 2 × seasonality` |
| Fixed 4-step workflow, all steps required | `timecopilot/agent.py:458-537` | features → cross-validation → forecast → anomalies |
| Baseline gate | `agent.py:113-115, 498` | Output must state `is_better_than_seasonal_naive` |
| Tool rejects unknown names with the allowed list | `agent.py:951-955, 987-991` (`ModelRetry`) | Model retries with a valid choice |
| Typed final output | `agent.py:89-136` (`ForecastAgentOutput`) | Selected model, comparison, reason, forecast analysis, query answer |
| Rerun vs answer-from-results router | `agent.py:1103-1192` | Separate boolean LLM call decides whether to recompute or answer from stored results |

## Repo facts the agent builds on
| Fact | Source |
|---|---|
| Forecast task lifecycle: create / update / profile / crawl history + weather / run / schedule / list runs | `backend/app/services/forecast_task_service.py` (`create_forecast_task` L140, `profile_forecast_task` L342, `crawl_historical_data` L452, `crawl_forecast_data` L475, `run_forecast_task` L638, `schedule_forecast_task` L992) |
| Model catalogue: pretrained TiDE/LSTM/GRU/XGBoost need a registry artifact; `auto` runs a validation tournament | `packages/ezcross-engine/ezcross_engine/forecasting/catalog.py:9-12` |
| Pretrained id without artifact silently falls back to seasonal-naive | `ezcross_engine/forecasting/forecasters/__init__.py:15` |
| Artifact resolution: `EZCROSS_MODEL_DIR` or `./model-artifacts`; manifest + sha256 checked | `ezcross_engine/forecasting/models/__init__.py:96-105, 192-250` |
| TiDE artifact present locally (gitignored): `backend/model-artifacts/innova-tide-load-v1/` | `model.json`: target_role `load`, 60-min resolution, input 168 / output 24 steps, 6 required weather covariates, trained 2024-01-01 → 2025-06-30 |
| Existing clarify-question flow | `backend/app/services/agent/input_service.py` (`InputCollector.collect`), `frontend/components/agent/structured-input-cards.tsx` |
| Existing agent chat UI | `frontend/components/agent/` (drawer, composer, transcript, tool-exec-card, plan-review-card, run-progress-card) |

## Features

### A. Understand the request
| # | Feature | Grounding |
|---|---|---|
| A1 | Route the message: new forecast · rerun/compare models · question about existing results · schedule | TimeCopilot rerun router (`agent.py:1150-1171`), extended with "schedule" because `schedule_forecast_task` exists |
| A2 | Extract typed parameters: environment/dataset, target, horizon, resolution, models, date range | TimeCopilot `DatasetParams` (`experiment_handler.py:27-33`), extended with the fields `ForecastTaskCreate` needs |
| A3 | Values the user stated explicitly win over the extraction | `experiment_handler.py:128-134` |
| A4 | Missing required field with no safe default → ask via structured card; ambiguous match (several environments/datasets) → list candidates and ask | Repo `InputCollector` + `structured-input-cards`. TimeCopilot instead defaults silently (`:115-117`); deliberately changed because a wrong environment/target gives a confidently wrong forecast |
| A5 | Fields with a safe default (horizon from model manifest, resolution from dataset) use it and say so | TimeCopilot defaults (`:115-117`); TiDE manifest `horizon_steps` |

### B. Pre-flight checks
| # | Feature | Grounding |
|---|---|---|
| B1 | Profile the data: columns, coverage, resolution | `profile_forecast_task` |
| B2 | Resolve the model artifact before running; report model id, version and sha. If a pretrained id has no artifact: stop and ask, never fall back silently | Fallback at `forecasters/__init__.py:15`; resolution at `models/__init__.py:192-250` |
| B3 | Check model constraints against data: resolution (TiDE: 60 min only), history ≥ input chunk (168 h), required covariates present | TiDE `model.json` `inference_constraints`; `inference_validation.py` |
| B4 | Missing covariates → propose `crawl_forecast_data` / `crawl_historical_data` | `forecast_task_service.py:452, 475` |
| B5 | Data at 15 min but model is 60 min → state "resample 15→60 (mean)" and ask before doing it; never pass it through silently | `model.v2.json` `inference_constraints.min/max_resolution_minutes = 60`; Innova data is 15-min (`packages/metalearn/data/datasets/metalearn_data_15`) |
| B6 | Horizon > 24 steps → label as autoregressive rollout of the 24-step model | `output_chunk_length = 24`, `max_horizon_steps = null` |
| B7 | Weather covariates must cover input window + horizon; missing → crawl is a hard prerequisite | `required_covariates` (6 fields) |
| B8 | Model path: set `EZCROSS_MODEL_DIR`; default is `cwd/model-artifacts`, which only resolves when started from `backend/`. Artifact dir is gitignored (exists on this machine only) | `forecasting/models/__init__.py:96-101`; `.gitignore` |

### C. Run
| # | Feature | Grounding |
|---|---|---|
| C1 | Create or update the ForecastTask, then require approval before running | Write actions behind approval: existing plan-review flow (`plan-review-card`) |
| C2 | Run through `run_forecast_task` (real service, not a demo generator) | `forecast_task_service.py:638` |
| C3 | Compare models when asked or when no model given (`auto` tournament) | `catalog.py:12`; TimeCopilot cross-validation step (`agent.py:486-499`) |

### D. Results
| # | Feature | Grounding |
|---|---|---|
| D1 | Typed result: model actually used, metrics, comparison, better-than-seasonal-naive flag, reason; metrics on a window inside 2024-01-01 → 2025-06-30 are labelled in-sample | TimeCopilot `ForecastAgentOutput` (`agent.py:89-136`); `training_config.trained_from/trained_to` |
| D2 | Answer follow-up questions from stored results without rerunning | TimeCopilot query agent + router (`agent.py:554-600, 1165-1171`) |
| D3 | Schedule recurring runs on request | `schedule_forecast_task` |

### E. Harness
| # | Feature | Grounding |
|---|---|---|
| E1 | Tools reject invalid names with the allowed list so the model can retry | TimeCopilot `ModelRetry` (`agent.py:951-955`) |
| E2 | Bounded loop, stop reasons, event trace into `AgentEvent` | Existing `AgentEvent` model; harness loop already in `packages/ems-harness/ems_harness/loop.py` |
| E3 | Evaluation set: ~20 user messages, each labelled with intent, expected fields and expected clarifying question | None in TimeCopilot (it reports GIFT-Eval forecast accuracy, not request understanding). Needed to measure A1-A4 |
| E4 | Provider: official API key or a local OpenAI-compatible server; never reuse subscription OAuth tokens of other tools | Harness Problem post (Anthropic blocked OpenCode's subscription access) |
| E5 | Identity: tools call the REST API with the user's JWT, so backend ownership/workspace checks apply; no direct DB access | `forecast_tasks.py` endpoints all depend on `get_current_user` |
| E6 | Data egress: tool results carry metadata and aggregates only, never raw series (results are sent to the model provider) | Capstone plan item "data use permission" still open |

**Implementation decision (2026-10-08):** TypeScript harness in `harness/` on the Pi agent core (`@earendil-works/pi-agent-core` + `pi-ai` 1.1.0, MIT) used as libraries; omp designs ported (approval gate, loop guard, result cap, ask). See `harness/README.md`.

## Harness reference: omp (oh-my-pi)
Read at `can1357/oh-my-pi` commit `2e5311b` (2026-10-07). Non-test source lines per package: coding-agent 493,563 · tui 174,689 · ai 130,060 · agent 20,684 (`agent-loop.ts` 4,022; `compaction/` ≈4,700) · others < 50k each. Built-in tools: 30 registered + 3 hidden (`coding-agent/src/tools/builtin-names.ts`); `ai/src/providers/` has 74 `.ts` files (providers + helpers). TimeCopilot total: 6,874; Pi (`badlogic/pi-mono` `ce950d7`): agent 2,768 (`agent-loop.ts` 949), ai 31,307, coding-agent 102,254.

| omp subsystem | Source | Use in the forecasting agent |
|---|---|---|
| Agent loop: steering, abort, tool-call pairing, provider normalisation | `packages/agent/src/agent-loop.ts` (4,022 lines), `agent.ts` | Loop design for E2 |
| Append-only context (prompt-cache prefix) | `packages/agent/src/append-only-context.ts` | Keep system prompt + tools fixed |
| Advisor with loop guard and tool-result eviction | `packages/coding-agent/src/advisor/` (`loop-guard.ts`, `tool-result-eviction.ts`, `watchdog.ts`) | Detect repeated identical tool calls; evict large results |
| Ask tool (clarifying question) | `coding-agent/src/tools/ask.ts` | A4 |
| Approval gate | `coding-agent/src/tools/approval.ts`, `session/acp-permission-gate.ts` | C1 |
| Session persistence / artifacts | `coding-agent/src/session/` (`agent-storage.ts`, `artifacts.ts`) | Resume conversations; large outputs by reference |
| Provider auth, incl. OAuth | `packages/ai/src/auth/oauth.ts`, `auth/rotation.ts` | Not copied (E4) |
| Not relevant | `tui/`, `lsp/`, `dap/`, `tools/ast-edit.ts`, `gh-*` | — |

## Not in v1
Optimisation; anomaly detection (TimeCopilot step 4); foundation models (Chronos/TimesFM); new UI page.

## Open questions
1. Is `innova-tide-load-v1` (60-min, load, trained to 2025-06-30) the TiDE model meant, or is there a newer one (e.g. "Innova TiDE Load v3" referenced in `seed_agent_demo.py:163`)?
2. Which environment/dataset holds the real data the model was trained on?
3. Integrate into `backend/app/services/agent/` (recommended) or keep standalone?
