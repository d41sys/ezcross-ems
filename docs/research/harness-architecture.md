# ezcross agent harness (`ezc-*`): architecture

Status (2026-10-28): steps 1–12 merged on `dev` (`addc1f1c`, with follow-up fixes #162–#164); differences between this design and what was built are listed in §10.1. The step 3 demo, D4 (Claude only) and D1 (January 2025) pass (§10.1).
Companion docs: `ezcross-harness-core.md` (Pi/omp core study), `ezc-conformance-map.md` (omp-based; previous Pi map superseded), `ems-agent-harness-research.md` (energy-agent literature, H1–H11, forecast flow), `forecasting-agent-spec.md` (features A–E).

---

## 1. Goal and definition of done

Goal: a research-EMS agent that turns a researcher's request into correct, auditable forecasting work on ezcross-ems, and later optimisation and simulation, without inventing numbers or silently degrading.

v1 is **done** when all five checks pass, each runnable by the user:

| # | Check | How it is run |
|---|---|---|
| D1 | Chat request "M1 forecast for Innova, January 2025" gives hourly day-D forecasts that match the `fairwx_09am` reference (`gate_safe_warm_w_s43.parquet`) within 0.08 kWh mean per hour (the ioe-digires reproduction tolerance for seeds 43–46; the MAE spread across seeds 42–46 is printed as context, not used as the bound), with the Nominatie delta and its block-bootstrap CI. January 2025 because it is the only month where Korea's warm-chain reference still uses the 2024 models; Korea saved no updated models, so later months cannot be matched (user, 2026-10-28; was "hold-out 2026") | `backend/scripts/check_d1_innova_m1.py --experiment-id <id>` (#161) |
| D2 | Weather issued after the milestone gate → run is blocked with the reason | fixture task |
| D3 | Nominatie / Onbalans selected as covariate → blocked | fixture task |
| D4 | 20-message eval set scored per model, including one local 7–8B model | `ezc eval <models…>` report (§7.6). Run so far: Claude only (user 2026-10-28: no local model yet); the local half is open |
| D5 | No number in a final answer that is absent from that run's tool results | claim-check replayed over the `ezc eval` transcripts (§7.6); gates the Claude model only, the local model's rate is reported (user, 2026-10-28) |

D1 needs engine work (M1 protocol and timezone-aware issue time, §9) before the harness can pass it.

---

## 2. Where we are: comparison

Sources: Pi `badlogic/pi-mono@ce950d7`, omp `can1357/oh-my-pi@2e5311b` (both read in code), Grid-Orch arXiv 2605.12728v2 and OptAgent arXiv 2601.20005 (full text read), TimeCopilot `@11c7057` (code read). "—" = not present or not found.

### 2.1 Runtime and loop

| Concern | Pi core | Pi coding-agent | omp | TimeCopilot | Grid-Orch | OptAgent | **ezcross now** | **ezcross target** |
|---|---|---|---|---|---|---|---|---|
| Loop | `agent-loop.ts` 949 lines, hooks only | Pi core + `agent-session.ts` 4,398 | fork, `agent-loop.ts` 4,022 | PydanticAI `Agent` | own tool-use loop in FastAPI (§III-A) | orchestrator + 11 specialists | Pi library | own `ezc-core` (~1k lines) |
| Language/runtime | TS | TS | TS/Bun | Python | Python | Python | TS/Bun | TS/Bun |
| Tool concurrency | parallel default | parallel | not checked | sequential | chained calls | per specialist | sequential | sequential |
| Truncated output (`length`) | tools not run | inherited | not checked | — | — | — | inherited | keep |
| Conformance tests | 64 loop/agent cases | — | — | — | — | 3,975-run benchmark | 15 own tests | 49 ported + C1–C6 |

### 2.2 Models and auth

| Concern | Pi | omp | Grid-Orch | **ezcross now** | **ezcross target** |
|---|---|---|---|---|---|
| Wire protocols | ~10 (`api/*`) | 74 files in `providers/` | Gemini, Claude, Ollama, llama-cpp adapters (§III-C) | `anthropic-messages`, `openai-chat` (OpenAI + local) | `anthropic-messages` first (omp `providers/anthropic`); `openai-chat` second for local models |
| API key | yes | yes | yes | yes | yes |
| Local / self-hosted | OpenAI-compatible | yes | Ollama, llama-cpp, air-gapped | `local/<id>` (models discovered from `/v1/models`; `EZC_LOCAL_BASE_URL`) | `local` provider (Ollama, vLLM, LM Studio) |
| Subscription OAuth | 9 flows (`auth/oauth/*`) | 30 files (`registry/oauth/*`), credential pool + rotation (`auth/`) | — | — | see §5.3 |

### 2.3 Policy and safety

| Concern | Pi coding-agent | omp | Grid-Orch | OptAgent | TimeCopilot | **ezcross now** | **ezcross target** |
|---|---|---|---|---|---|---|---|
| Approval | extensions can block (`extensions/types.ts:1223`) | tiers + modes `always-ask/write/yolo` (`tools/approval.ts:16-17`); missing decision → `exec` | — | — | — | allow/approve/deny, unknown → **allow** | levels `read/simulate/write_task/dispatch`, required per tool |
| Loop detection | — | turn-hash guard (`tool-call-loop-guard.ts:68`) | — | — | — | per-call 3× | omp turn-hash |
| Output validation | — | — | JSON Schema before handler (§IV-A) | validation checks in plan | `output_validator` → `ModelRetry` if not better than seasonal naive (`agent.py:1079`) | preflight before run | preflight + post-check vs Nominatie + claim-check |
| Error feedback | error result | error result | `hint` field (§IV-A) | retries | `ModelRetry` | text | envelope `{outcome, data, units, hint}` |
| Numbers grounded | — | — | "grounds all responses … in structured simulator outputs" (Fig. 2) | — | tools compute; series sent to LLM as list (`agent.py:459`) | aggregates only | aggregates only + claim-check (H1) |

### 2.4 Context, memory, persistence

| Concern | Pi coding-agent | omp | Grid-Orch | OptAgent | **ezcross now** | **ezcross target** |
|---|---|---|---|---|---|---|
| Compaction | LLM summary at window − 16,384, keep 20,000 (`compaction.ts:126`) | ~4,700 lines + eviction | — | — | — | later; v1 eviction of re-derivable reads |
| Result size | 2,000 lines / 50 KB (`truncate.ts:11-12`) | eviction by token margin | — | — | 12k chars | per-tool cap + eviction |
| Sessions | JSONL + resume (`session-manager.ts`) | `session/` (96 files) | PostgreSQL chat sessions (§III-A) | — | JSONL trace | JSONL + resume + audit copy in backend |
| Tool routing at scale | — | — | flat 36 tools | two-stage: 0.22 → 0.69 tool accuracy (§3.2.1) | flat 12 | flat in v1; two-stage when > ~20 (H9) |

### 2.5 Domain workflow and UI

| Concern | Grid-Orch | OptAgent | TimeCopilot | **ezcross now** | **ezcross target** |
|---|---|---|---|---|---|
| Fixed workflows | 3 skills, LLM only selects (Table IV) | orchestrator plan, deviation −26.2% | prompt forces 4 steps (`agent.py:477`) | — | `forecast_pipeline` skill (H3) |
| Clarification | — | concierge agent | — | `ask_user` tool | concierge step 0 (OptAgent style) |
| Baseline | — | baseline vs upgraded config | seasonal naive | — | Nominatie, same scored hours, CI |
| UI | Next.js chat + dashboard, charts from tool JSON (§V-C) | — | CLI | CLI | Next.js drawer via `ezc-wire`; desktop later |
| Identity | JWT (§V-A) | — | — | user JWT over REST | JWT via WS ticket (§7) |

### 2.6 What we need (gaps, ordered by dependency)

1. Own loop with proven contracts (`ezc-core`), instead of a library we cannot change.
2. Provider layer with api key + local, OAuth interface ready (`ezc-ai`).
3. Fail-closed approval, omp loop guard, eviction, sessions + audit (`ezc-harness`).
4. EMS layer: skill, outcome envelope, Nominatie post-check, claim-check, forbidden-input rules (H1–H11).
5. Engine support for the M1 protocol (§9); without it D1 cannot pass.
6. Wire + server + web drawer.

---

## 3. System context

```mermaid
flowchart LR
  subgraph clients
    WEB[Next.js agent drawer]
    DESK[Desktop app, later]
    CLI[ezc-cli]
  end
  WEB -->|WebSocket, ezc-wire| SRV[ezc-server]
  DESK -->|WebSocket, ezc-wire| SRV
  CLI --> HAR
  SRV --> HAR[ezc-harness]
  HAR --> CORE[ezc-core]
  HAR --> AI[ezc-ai]
  CORE -->|StreamFn injected| AI
  HAR -->|REST + user JWT| BE[ezcross-ems FastAPI]
  BE --> DB[(PostgreSQL)]
  BE -->|enqueue| W[Celery: forecasting engine]
  AI --> P1[API-key providers]
  AI --> P2[self-hosted: Ollama, vLLM]
  AI --> P3[OAuth providers, §5.3]
```

Boundaries: the harness never touches the database; tool results carry aggregates only; all numbers are computed by the backend/engine.

---

## 4. Packages

Bun workspace `harness/packages/`. Dependency rule: `core` imports no provider; `wire` imports nothing; UI imports only `wire`.

Design rule (user decision 2026-10-08): **write our own code, but match omp's design as closely as possible**. That means the same package split, type and event names, hook names, tool contract and wire frames as omp `can1357/oh-my-pi@2e5311b`. Where omp and Pi differ, follow omp. We depart from omp only for an EMS need (tool `level`, result envelope, multi-user server) or for subscription OAuth (not copied). No omp code is copied verbatim. Every departure is listed in the table's "Differs from omp" column.

| Package | Contents | Follows (omp first) | Differs from omp |
|---|---|---|---|
| `ezc-ai` | message types, stream events, model registry, API adapters, auth + credential store, argument validation | omp `packages/ai` (Pi `packages/ai`) | Same split and names (`stream`/`complete`/`streamSimple`/`completeSimple`, `registerCustomApi`/`getCustomApi`, `getEnvApiKey`, `AuthStorage`, `streamAnthropic`, `mapStopReason`, `ANTHROPIC_THINKING`); no SDK (raw fetch + SSE, as omp). Differs: (1) catalog is 3 Anthropic models inline in `models.ts`, not omp's generated `pi-catalog`, because the EMS needs one provider now; (2) `AuthStorage` is API-key only (option → env → Keychain `ezcross-agent` → `~/.ezcross-agent/auth.json` 0600) instead of omp's credential pool/broker/OAuth; `OAuthProvider` is an interface with no implementation (no subscription/vendor-CLI login); (3) `stream()` resolves a missing key asynchronously and reports "no key" as a final `error` message instead of throwing `MissingApiKeyError`, so a Keychain lookup never breaks contract C1; (4) the adapter sends no Claude Code identity/fingerprint headers, betas only `interleaved-thinking` with tools+thinking, no server compaction/fast mode/slow mode, no glyph codec or in-flight limits; (5) pre-content retry (408/409/429/5xx and overloaded/api/rate-limit SSE errors, ≤2 retries, 0.5–8 s backoff, `retry-after(-ms)`) lives in the adapter instead of a separate client class; (6) `EventStream` moved to `utils/event-stream.ts` (omp location) and `parseStreamingJson` is a closing-prefix repair, not omp's RelaxedJson; (7) **`openai-chat`** (`providers/openai-chat.ts`, `openai-chat-wire.ts`) is one Chat Completions adapter (`/chat/completions`, `stream_options.include_usage`) that serves hosted OpenAI and local servers. omp routes hosted OpenAI through `openai-responses` and keeps a separate `openai-completions` layer with a per-provider compat matrix; **the Responses API is not implemented**, so the `openai` catalog lists only ids that OpenAI's model pages document as Chat-Completions-capable (`gpt-4.1`, `gpt-4.1-mini`, `gpt-4o-mini`, `gpt-5`, `gpt-5-mini`; checked 2026-10-23) and omits Responses-only families such as `*-codex*`, `*-pro`, `o1-pro`/`o3-pro` and deep-research ids (omp marks every `openai/*` row `openai-responses`: `packages/catalog/src/provider-models/openai-compat.ts:7039`, `models.json`), and no compat flags for DeepSeek/Gemini/OpenRouter quirks, no markup healing, no first-event/idle stream timeouts, and thinking is read (`reasoning_content`/`reasoning`) but never replayed. Hosted OpenAI gets `max_completion_tokens`, `store:false`, `developer` role for reasoning models and `strict` tools; local servers get `max_tokens`, `system` role and no `strict`. `finish_reason` maps as omp (`content_filter`/`error` end the turn as `error`; `stop` with tool calls is promoted to `toolUse`); usage splits `prompt_tokens_details.cached_tokens` into `cacheRead`; tool-call ids are sanitized to 40 `[A-Za-z0-9_-]` chars on replay; (8) SSE JSON chunk handling follows omp (`packages/utils/src/stream.ts:319-351` `readSseFrames`, `packages/ai/src/utils/openai-http.ts:140-163` `decodeStream`): a malformed frame ends the turn with an `error` (partial content kept), except a container-shaped frame cut off by the end of the stream (clean end, then the missing-`finish_reason` check decides), plain-text throttle frames (`429 Too Many Requests`, omp's in-band retryable text set), which are retried before content, and JSON scalars, which are skipped; and tool-call arguments that do not parse become the `__parseError` sentinel that `validateToolArguments` reports; (9) **`local` provider** has no static catalog. Models come from the running server's `GET <base>/models` (`discoverLocalModels`), where omp uses Ollama's native `/api/tags` + `/api/show` and an OpenAI-compat listing: we use `/v1/models` only (Ollama, vLLM, LM Studio), take the window from `max_model_len`/`context_length` else omp's 128k Ollama fallback, `maxTokens` 8192, text-only, no reasoning, zero cost, no cache. The URL comes from `EZC_LOCAL_BASE_URL` (default `http://localhost:11434/v1`, `/v1` appended when missing as omp's Ollama normalizer does) instead of `models.yml`; an unreachable or non-OpenAI server is a `LocalServerError` with a start hint (`ezc models local`, `ezc run/chat --model local/<id>` exit 1). `local` is keyless (`isKeylessProvider`): no key lookup and no Keychain call; (10) the 408/409/429/5xx retry policy moved to `utils/http-retry.ts` and is shared by both adapters. |
| `ezc-core` | loop, tool execution, hooks, queues, abort, events | omp `packages/agent` (Pi `packages/agent`) | **Sequential tools only** (omp default allows shared/parallel + speculative — dropped P). **No** IRC, aside, harmony/DSML leak repair, owned dialects, soft tool requirement, telemetry/OTEL, proxy stream path, append-only context, pause gate, yield tool, deadline timer, intent tracing, fallback tool resolution (dropped X). `beforeModelCall` stop matches omp: deferred input events flushed, no turn opened, no synthetic stop assistant when the turn never opened. Abort default text matches omp (`Request was aborted` for bare `abort()`). |
| `ezc-harness` | session, extension API, policy extensions, persistence/audit, skills, EMS tools | omp `coding-agent` (approval, loop guard, tool-result eviction, extensions, skills) | EMS tools instead of coding tools; `EzcTool` adds `level` + `replay` + result envelope (§7.1); approval policy keyed by `level` (allow/prompt/deny) instead of omp tiers/modes; `ExtensionAPI` trimmed to 8 events (`session_start`, `tool_call`, `tool_result`, `context`, `turn_end`, `agent_end`, `tool_approval_requested/resolved`); `ExtensionContext` adds `stop(reason)` (auditable stop reasons for budget/loop) and `requestApproval` (approver recorded in the log) where omp uses `abort()`/`ui.confirm`; loop guard steers once then stops (omp only steers); eviction blanks superseded identical calls of `read`+`replay: safe` tools instead of omp's token-based eviction; budget and untrusted-text extensions have no omp counterpart; session JSONL is linear (no tree/branch/compaction entries), approvals and run outcome stored as omp-style `custom` entries; **EMS layer (#115)**, all without omp counterpart: `claim-check` and `short-circuit` extensions on `turn_end` (omp has no `finishTurn`; the hook is the `onTurnEnd` the session already forwards), steering through `sendMessage(…, {deliverAs: "steer"})` as omp's loop guard does; `forecast_pipeline` is a code-level skill (omp skills are prompt files), one `simulate` call = one approval; `ExtensionRunner` unchanged, extensions only use the existing 8 events; `ToolCallEvent` carries the run's `signal` and `requestApproval(request, signal)` resolves as declined-by-abort (`aborted: true` in the `tool_approval` log entry and the `tool_approval_resolved` event, approver `abort`) when the run is aborted while an approval is pending, so Stop never waits on a human (omp's approval flow takes no signal). **Audit sink (§7.4)**: entries are mirrored per row to the backend; omp has no remote mirror and its SQL storage keeps one row per file. We copy its failure model (latch, never throw from append, flush on close) and size cap, and depart on layout because EMS approvals and outcomes must be queryable per user. **Claim replay (§7.6)**: `claimCheckTranscript` is the pure core shared by the live extension and `ezc eval`. **`ask_user` (§7.1a)** follows omp `ask` but asks one question per call, shows fixed Accept/Don't accept options for `confirm` issues, resolves as cancelled on abort instead of throwing, and has no timeout/auto-select |
| `ezc-wire` | JSON event/command protocol | omp `packages/wire` | **Runtime encode/decode validation** (omp wire is types-only; seal lives in collab). **NDJSON stream helpers in-package** (omp `wire/stream.ts` is screen-share; collab JSONL/RPC framing live elsewhere). **ClientFrame** (`prompt`/`approve`/`deny`/`abort`/`steer`/`followUp`/`new_session`) for multi-user WS instead of collab GuestFrame + AES room links. **Host `approval-request` + `approval-end` + `outcome`** for EMS tool levels/result envelope (§7); `approval-end` is omp's `ui-request-end`. **Protocol 2 (§8.2)**: one `snapshot` frame after `welcome` instead of omp's `welcome.entryCount` + `snapshot-chunk` (direct WebSocket, no relay to chunk for); no `get_messages` (nothing calls it; hello and `new_session` push the snapshot). No collab relay/crypto/TSP. |
| `ezc-server` | WebSocket host, one active session per user | omp `modes/rpc` + collab host (snapshot and re-sent pending requests on hello) | multi-user; JWT via WS ticket (§8.1); Bun.serve instead of stdin/stdout JSONL; no subagents/goal/live/btw/compat/protocol-v2 chunks; `hello.ticket` + Redis ticket redeem; disconnect keeps session, abort kills run; `EZC_DEV_REDEEM` local smoke only. **Sessions (§8.2)**: one active session per user, files kept for history, the newest file is resumed after a server restart; no session list or switch (omp `switch_session`); `new_session` is rejected with `session_busy` while a run is active (omp `new_session` cancels) because aborting would hide a run that may have started backend work |
| `ezc-cli` | terminal client, `login`, `logout`, `models`, `chat`, `run`, `eval` | omp CLI (`cli.ts`, `cli-commands`, print-mode, interactive loop/approval); `eval` follows `omp if-bench` / edit benchmark (positional models, temperature 0, in-process session, runs dir + markdown report) | **No TUI** (Bun stdin line loop; only `/quit`). **API-key login only** (hidden prompt or `--api-key`; Keychain/`auth.json` via `ezc-ai` AuthStorage — no OAuth/browser). **EMS session wiring**: forecast tools + built-in extensions + backend JWT (`EZCROSS_TOKEN` or `/api/v1/auth/login`). Approval is terminal `[y/N]` / `--yes` (omp uses TUI confirm + tier modes). **`ezc eval` (§7.6)** scores rule-based over tool traces against a fixture backend, not model-graded and not against a repo checkout (numbers must trace to tool results; offline and deterministic); sequential, no `--par` (one local GPU); exit code driven by D5 |
| `frontend/lib/agent/ezc-wire-source.ts` | browser `AgentSource` for the agent drawer: `openAgentSocket()` ticket flow, `HostFrame` → drawer `AgentFrame` mapper, steer/followUp/approve/deny, reconnect with a fresh ticket, `snapshot` replay, `newConversation()` | omp collab-web wire client (`HostFrame` handling, snapshot replaces entries, pending requests cleared on a new welcome) | **Types mirrored, not imported**: the frontend cannot import `ezc-wire` (`.ts` import specifiers), so `ezc-wire-types.ts` mirrors `HostFrame`/`ClientFrame` and a tolerant decoder drops unknown frames; drift is caught by NDJSON fixtures that `ezc-wire` encodes (`test/host-fixtures.test.ts`) and the frontend test replays. **No `custom_message` frame** in `ezc-wire`: EMS tool envelopes ride in `toolResult.details`, run-level `outcome` becomes a notice. **Approvals shown through the existing Questions card** (omp has a confirm dialog): the drawer renders the card regardless of run phase while the run stays busy (Stop visible, composer queues follow-ups), a yes-word sends `approve`, anything else sends `deny` with the free text (fail closed). **Replay (§8.2)**: the snapshot is one frame applied wholesale (omp buffers chunks and keeps old entries until the final chunk); "New conversation" sends `new_session` without reconnecting. **`forecast_pipeline` card (§8.3)** instead of omp's text renderers. Gated by build-time `NEXT_PUBLIC_EZC_WIRE_SOURCE` (default REST source). No collab crypto/relay. |
| `frontend/components/agent/answer-ui/` | interface inside an answer: the agent writes OpenUI Lang in `openui-lang` fences of its Markdown, the drawer draws it with the app's own components | [OpenUI](https://github.com/thesysdev/openui) (`@openuidev/react-lang`: parser, streaming renderer, prompt generator) | **Own library, not `react-ui`**: eight components (`View`, `Stats`, `Stat`, `Dispatch`, `Lines`, `Bars`, `Callout`, `FollowUps`). `Dispatch(experiment_id)` reads the `get_experiment` result, so the model never retypes a series. **`inlineMode` off**: it asks for text only when the user asks a question. The prompt is generated by `answer-ui-prompt.test.ts` into `ezc-server/src/answer-ui.md` and goes to the web server only, not to the CLI or evals. Dev inspector off. |

---

## 5. `ezc-ai`

### 5.1 Model

`Model = {id, provider, api, baseUrl, contextWindow, maxTokens, input: ["text"], cost}`; `api` selects the wire adapter, `provider` selects endpoint + auth (Pi `types.ts:820-870`).

### 5.2 Stream contract (C1)

`StreamFn(model, transcript, opts, signal) → AsyncIterable<StreamEvent>`; events `start → text_delta | toolcall_delta | toolcall_end → done | error`; never throws; failures end in a final message with `stopReason: error | aborted`. Tool-call args are accumulated from deltas and parsed with JSON repair. Arguments are validated with `typebox` `Compile` plus coercion (`"24"` → `24`, `null` on optional → omitted).

### 5.3 Auth: API key first, OAuth as fallback

| Route | How it works | Fits a server serving many users? | Risk |
|---|---|---|---|
| **API key** (OpenAI, Anthropic, OpenRouter, …) | key in env or credential store | yes | none beyond cost |
| **Self-hosted** (Ollama/vLLM on a TU/e GPU) | OpenAI-compatible URL | yes | quality of open models (eval D4) |
| **OpenRouter OAuth (PKCE)** | user logs in to OpenRouter; app receives a user key; OpenRouter documents this for third-party apps (Pi `auth/oauth/openrouter.ts`) | yes, per user | low |
| **Subscription OAuth "like omp"** | omp logs in **as the vendor's own CLI**: OpenAI uses Codex CLI's client id `app_EMoamEEZ…` with originator `codex` (`registry/oauth/openai-codex.ts:12,137`); Anthropic uses a Claude Code fingerprint (`registry/oauth/anthropic.ts:10`); GitHub Copilot uses Copilot-CLI / OpenCode client ids (`github-copilot.ts:34-35`) | **no**: one personal subscription would serve all users | the app presents itself as another vendor's client; Anthropic blocked OpenCode for this (spec E4); grants expire ~30 days (`anthropic-constants.ts`) |

Decision (user, 2026-10-08): the user has an **Anthropic API key with $200 credit**. v1 ships the **Anthropic API key** first, then `local` (OpenAI-compatible). Subscription OAuth is **not built**. Decision (user, 2026-10-28): **OpenRouter OAuth is dropped from v1**; the `OAuthProvider` interface stays, with no implementation.

### 5.4 Credential store

Key lookup order: `--api-key` flag → env `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` → **macOS Keychain** (service `ezcross-agent`, account = provider, written by `ezc login anthropic`, read via `security find-generic-password -w`) → `~/.ezcross-agent/auth.json` (0600, for non-macOS). The key never goes into the repo or `.env`. Server mode reads keys only from env or a secret.

---

## 6. `ezc-core`

Hooks and APIs required by the **39 kept omp conformance cases** (`ezc-conformance-map.md`; previous Pi-based map superseded). Names follow omp `AgentLoopConfig` / `AgentEvent`:

| Hook / API | Purpose |
|---|---|
| `convertToLlm`, `transformContext` | filter/prune transcript before each request |
| `transformProviderContext` | final provider context rewrite before send |
| `beforeModelCall` (stop) | refuse the provider call; no open turn when stopped |
| `syncContextBeforeModelCall` | refresh tools/system prompt before each model call |
| `getModel`, `getApiKey`, `sessionId` | per-call model/key and cache session id |
| `beforeToolCall` (block, mutate/replace args), `afterToolCall` (replace content/isError) | policy, approval, result capping |
| `transformToolCallArguments` | rewrite args before validation |
| `onTurnEnd` | after tools, before next-turn queue poll (omp name; was Pi `finishTurn`) |
| `getSteeringMessages`, `getFollowUpMessages` | mid-run and end-of-run queues |
| `steer`, `followUp`, `abort`, `waitForIdle`, `reset`, `subscribe`, `prompt`, `continue` | Agent UI control |

Contracts C1–C6: stream never throws; one result per tool call in order; `length` → no tool runs; hook order beforeToolCall → execute → afterToolCall → onTurnEnd → turn_end; one active run with queues; transcript replays prompt + tools.

Drops vs omp (recorded, not built): parallel/speculative tools (P), compaction (C), IRC/aside/harmony/dialect/soft-tool/telemetry/proxy/append-only/pause/yield (X).

---

## 7. `ezc-harness`

### 7.1 Tools

Every tool declares `level` (`read | simulate | write_task | dispatch`), `replay` (`safe | never`), flat enum-typed parameters with units, and returns `{outcome: ok | infeasible | not_found | refused | failed | not_better_than_baseline | blocked, data, units, hint}`. A request the backend refuses is `not_found` (404) or `refused` (other 4xx); `infeasible` is only for a problem without a solution (#547).

| Tool | Level | Backend | Status (2026-10-28) |
|---|---|---|---|
| `ask_user` (§7.1a) | read | — | built (#150) |
| `list_datasets`, `list_forecast_tasks`, `model_catalog`, `get_runs` | read | REST GET | built; `get_runs` adds the verdict and Nominatie fields of the `forecast_pipeline` envelope to each completed run (#164) |
| `get_experiment`, `list_experiments` | read | `GET /experiments[/{id}]` | built (#547); KPIs, solver evidence and a dispatch summary (at most 48 periods, 20 buildings), never the raw steps |
| `create_forecast_task` (flat params, no nested `advanced_config`) | write_task | REST POST, then `POST …/profile` | built, with site/milestone/timezone params (#152); profiles the task in the same approved call; a failed profile returns `failed` with `stage: "profile"` and keeps the task id (#164) |
| `update_forecast_task` (flat params, same site/milestone/timezone params) | write_task | REST PATCH | built (#152); a successful call resets that task's acknowledgements (§7.1a) |
| `search_eu_law` | read | `POST /regulation/search` (ragkit) | built; EU-law retrieval, see §7.1b |
| `search_papers` | read | `POST /library/references/search` (ragkit) | built (#280); retrieval over the papers uploaded to the workspace library, see §7.1c |
| `run_forecast` | simulate | REST, Celery | built |
| **skill** `forecast_pipeline` | simulate | preflight → approve → run → wait → post-check, in code | built; envelope also carries `mae_delta_pct` (#156) |
| `profile_data`, `check_forecast` | read | REST GET | not built; proposed post-v1 (`forecast_pipeline` returns `blocked` from preflight before any run; `create_forecast_task` profiles new tasks) |
| `crawl_weather_forecast`, `schedule_forecast` | simulate / write_task | REST, Celery | not built; proposed post-v1. Without it no dataset has issued-forecast weather, so M1 runs are weather-free (§10.1) |

Policy: `read` allow; `simulate` and `write_task` approve; `dispatch` deny (no actuation in v1). Unknown level fails at startup.

#### 7.1a `ask_user` and acknowledgements (built, #150)

Before #150, `acknowledged` on `run_forecast` / `forecast_pipeline` was taken from the model's tool arguments, so the model could acknowledge a `confirm` issue on its own. Design, following omp's `ask` tool (`packages/coding-agent/src/tools/ask.ts`, `docs/tools/ask.md`):

- **Tool** `ask_user {question, options?: [{label, description?}], recommended?, confirm_issue_ids?: string[]}`. One question per call (omp allows several; the concierge asks one thing at a time). Blocking, like omp: the tool waits for the answer through a session `ask` handler that the host supplies, the same plumbing as `requestApproval` (pending map, signal-aware). Free text is always allowed ("Other"). Result text = the chosen label or the typed answer; `details = {question, options, selected, custom?, confirm_issue_ids?, accepted?}`. Abort resolves as cancelled (`details.cancelled: true`) instead of omp's throw, so Stop never waits on a human, as with approvals. No timeout and no auto-select (omp has both): an EMS question has no safe default.
- **Confirm issues**: when `confirm_issue_ids` is set, the host ignores model-supplied options and shows two fixed ones, `Accept` / `Don't accept`, plus the issue texts from the last preflight; `accepted = selected === "Accept"`.
- **Extension `acknowledgements`**: on `tool_result` of `ask_user` with `accepted: true` it stores those ids for the run's task; on `tool_call` of `run_forecast` / `forecast_pipeline` it replaces `acknowledged` with the stored ids (input replacement, `runner.ts:46-53`) and logs `ack_from_args_ignored` with the dropped ids. State lives in the session and is written as a `custom acknowledgement` entry, so a resumed session keeps it and the audit copy shows who accepted what.
- **Hosts**: CLI prints the question and numbered options on stdin/stdout; `ezc-server` sends `question-request` / receives `answer` (§8.2); `ezc eval` answers from the case's `answers` script (§7.6), and a question with no scripted answer resolves as cancelled.
- Departure from omp, also listed in §4: one question per call, fixed options for confirm issues, cancel resolves instead of throwing, no timeout.

#### 7.1b `search_eu_law` (built)

`search_eu_law {query, max_tokens?}` (read, replay safe) wraps `POST /api/v1/regulation/search`, a JWT-protected backend endpoint that calls `ragkit.search()` in the threadpool. ragkit (`d41sys/ragkit`) only retrieves; the agent's own model writes the answer and cites it. The tool is registered next to the forecast tools in `ezc-server` (`regulationTools`).

- Request: `query` 1..2000 chars, `max_tokens` 1000..32000 (ragkit `budget_tokens`). A ragkit `ValueError` is a 422 (tool outcome `refused`); ragkit not installed is a 503 (tool outcome `failed`). The backend imports ragkit lazily, so startup and the other endpoints do not need it.
- Result: `data.articles[]` with `id, act, article, heading, url, version, text`, plus `retriever` (`hybrid+ce`, or `bm25` on fallback) and `answerable_score`. `version` is the EU corpus version, reported per article. The tool description tells the model to cite article ids and urls and to say so when no article supports an answer; an empty result carries that as a hint.
- Text returned by the tool is wrapped as data by `untrustedTextExtension` like every other tool result.

#### 7.1c `search_papers` (built, #280)

`search_papers {query, compare?, max_tokens?, workspace_id?, reference_id?}` (read, replay safe) wraps `POST /api/v1/library/references/search`. The backend runs `ragkit.search()` over the files in `uploads/<workspace>/references` (PDF, `.md`, `.txt`) of the workspaces the user is a member of (or of `workspace_id` only; 404 if the user is not a member) and joins each hit to its `references` row. Retrieval only, as `search_eu_law`.

- Result: `data.papers[]` with `reference_id, workspace_id, title, authors, year, doi, url, pages, text`, best match first. `text` is the whole paper, or the best-matching part of a paper longer than the budget (`pages` says which). A file without a `references` row is never returned.
- Budget: `max_tokens` 1000..64000, default 36 000 (ragkit's measured default for paged documents); split evenly when several workspaces hold papers.
- `compare: true` is for questions that compare or survey several papers: a paper longer than 18 000 estimated tokens is cut to the part around its best match, so about two long papers fit instead of one (ragkit P-5: evidence recall 0.317 to 0.533 on such questions; a single-paper question can lose its passage, so it is off by default).
- `data.also_matched[]` (`reference_id, workspace_id, title, authors, year, pages`, no text) lists the papers that matched but did not fit the budget, best first; `reference_id` then searches inside that paper only (404 if it is not in a workspace of the user). Without it a long paper that fills the budget hid the paper a question named, and the agent said that paper was not in the library (omp-model trial, #288). ragkit 0.5.0, P-6 on 130 long-PDF questions: gold papers packed or listed 0.973 against 0.722 packed. Two follow-ups inside listed papers lift evidence recall on comparison questions 0.338 to 0.685, but read 73 401 estimated tokens against 25 772; one search with that budget reaches 0.647, so the listing mostly saves tokens and names the papers. The tool hint gives only the count of listed papers (titles are user content and stay in `data`) and tells the agent to search a listed paper the question needs at once instead of asking the user. Haiku 5.5 trial (`claude-haiku-5-5` through omp, 20 forecasting PDFs, "In the PatchTST paper: how is a series turned into tokens, default patch length and stride?", 5 runs): never said PatchTST was missing; PatchTST packed in 2 runs, listed in 3, followed up with its `reference_id` in 2 of those 3; with the earlier hint ("search again before saying the library lacks a paper") it asked the user instead (1 run). A Chronos question (not uploaded) still answers that the paper is not in the library.
- Index: ragkit builds it on the first search and keeps the extracted text and the embeddings of each paper in `uploads/<workspace>/references_index` (ragkit 0.4.1, #284, #286), so a backend restart or an upload indexes only the new files; nothing is indexed at upload time. Measured on 19 forecasting PDFs on an Apple M-series laptop: first build 34.5 s, after a restart 0.8 s plus model loading, one more paper 3.5 s. The uvicorn workers share that folder: each file is written aside and renamed in one step, and an embedding file that cannot be read is built again. Each worker still builds its own in-memory index on its first search. Files of deleted papers stay in that folder. Builds run one at a time and do not block searches of libraries already indexed, nor `search_eu_law` once its index is built. A PDF that cannot be read (corrupt, encrypted) is skipped; the other files stay searchable.
- An empty library returns no papers without loading ragkit; ragkit or its PDF reader missing is a 503 (tool outcome `failed`).

### 7.2 Extensions (built-in)

| Extension | Hook | Rule |
|---|---|---|
| approval | `tool_call` | level → allow/approve/deny; approver recorded |
| acknowledgements (built, §7.1a) | `ask_user` `tool_result` → store; `tool_call` → replace `acknowledged`; successful `update_forecast_task` → reset that task | `confirm` issues acknowledged only by the user, never by tool args |
| loop guard | `turn_end` | omp turn-hash, threshold 3, corrective steer, then stop |
| budget | `turn_end` | max turns / tokens → stop reason |
| eviction | `context` | stale results of re-derivable read tools blanked |
| claim-check (H1) | `turn_end` (+ `tool_result`, `context`, `agent_end`) | numbers in the final answer must appear in this run's tool results or the user's messages. `warn` (default) logs `claim_check_unsupported`; `block` steers, at most 2 times per run, then logs `claim_check_unresolved`. Normalisation: thousand separators (US/EU/Swiss, an ambiguous lone `,`/`.` tries both readings), sign ignored, precision as written (trailing zeros count; half a unit of the last digit), `x%` also matches fraction x/100, plain integers ≤ 10 and list markers ignored; scale words ("6.1k") and spelled-out numbers are flagged. Run = one `prompt()`; state resets at `agent_end` |
| short-circuit (H2) | `turn_end` (+ `tool_result`, `agent_end`) | "ran/created/scheduled" claimed (English first-person or passive; questions, modals, negation skipped) without a successful `write_task`/`simulate` tool in this run → one steer (`short_circuit_steer`), then `short_circuit_violation` is logged. Success = outcome `ok` / `not_better_than_baseline`, or `data.action_taken` (state changed before a later failure) |
| untrusted text (H10) | `tool_result` | dataset names/notes wrapped as data |

### 7.3 Preflight rules (forecast)

Existing: dataset/target/timestamp mapped, profile present, model known/available, resolution match, required covariates, rollout beyond native horizon (confirm), in-sample overlap (confirm), missing data (confirm), auto candidates. Added: lat/lon set (no default site), history ≥ model lookback, **forbidden inputs** (`nominatie`, `onbalans`, configurable), **milestone validity** (every weather input issued before the M1/M2/M3 gate; target history stops at the milestone cutoff), target ≠ baseline column else "no baseline".

Implemented in #115 (`src/ems/preflight.ts`), source field named in each issue: `site_missing` (`advanced_config.latitude/longitude`, block; the backend would default to Eindhoven), `<model>.history` (`profile.time_coverage.span_hours` vs `advanced_config.lookback_days` or catalog `lookback.default_days`; block, info in auto mode), `forbidden_input.<column>` (selected covariates and `issued_covariates.<name>.column`, case-insensitive substring, default `nominatie`/`onbalans`, `forbiddenInputs` overrides), milestone rules (`advanced_config.milestone` or the tool's `milestone` argument; gate lead before D 00:00: M1 15 h = 09:00 D-1, M3 0 h, M2 12 h = 12:00 D-1 **assumed**, the source only says "later on D-1"): `milestone.issue_after_gate` (block: `horizon_hours - 25` < gate lead), `milestone.issue_before_gate` (confirm), `milestone.<name>.not_issued` (block: non-calendar covariate without `issued_covariates`), `milestone.<name>.issued_late` (block: `lead_hours` < gate lead + 25), `milestone_unknown`; `no_baseline` (confirm when the target contains `nominatie`, info when the profile lists numeric columns and none does). `advanced_config.milestone` is a harness key; the backend ignores unknown `advanced_config` keys. Timezone-aware issue time is still the open engine item in §9.

### 7.4 Persistence and audit (H8)

**Local** (built): session JSONL with messages, tool calls and results, approvals with approver (`custom tool_approval`), model changes, extension entries and the run outcome (`custom session_outcome`); one write path, `SessionLog.#write`; resume via `AgentSession.resume`. Abort from UI = stop.

**Backend copy** (built, #149; differences in §10.1). Append-only, per entry, user-scoped:

- Table `agent_session_entries`: `id`, `user_id` (FK users, `ON DELETE CASCADE`: rows are deleted with the user, user 2026-10-28), `session_id`, `seq` (1-based log position), `entry_id` (`<session>:<seq>`), `parent_id`, `kind` (`message | model_change | custom`), `custom_type`, `entry_ts`, `payload` (JSON, sanitized entry), `origin` (`server` when the request carried `X-EZC-Server-Secret`, else `client`), `created_at`. `UNIQUE(user_id, session_id, seq)` gives idempotency and replay order; index `(user_id, kind, custom_type, entry_ts)` for approval/outcome audit lists. Append-only is enforced in the app layer (no update/delete route, repository exposes insert + select); a DB trigger would need a hand-edited migration, which is not allowed. Migration is autogenerated.
- Endpoints (router `/agent`, `get_current_user`, every query filters on `current_user.id`, other users' sessions are 404; owner-only read, user 2026-10-28):
  - `POST /agent/sessions/{session_id}/entries` `{started_at, entries:[{seq, entry}]}`: ≤100 entries, each ≤512 KB, else 422. `ON CONFLICT DO NOTHING`; a skipped seq whose stored `entry_id`/`entry_ts` differ is reported `divergent`. Returns `{accepted, duplicates, divergent:[seq], last_seq}`.
  - `GET /agent/sessions/{session_id}` → `{session_id, started_at, entry_count, last_seq, last_entry_at, last_outcome}`; 404 = nothing stored.
  - `GET /agent/sessions/{session_id}/entries?after_seq=&limit=500` → entries ordered by seq.
  - `GET /agent/sessions?limit=50` → summaries, for audit browsing.
- Harness `AuditSink` (`ezc-harness/src/session/audit-sink.ts`), attached through `AgentSessionOptions.auditSink` and a `SessionLog.onAppend(entry, seq)` listener. State is one cursor `ackedSeq`; the in-memory log and the local JSONL are the offline buffer, so a restart resends the backlog after `GET` summary. Batches ≤100, debounced 300 ms (about one POST per turn). Forced flush, capped at 3 s and never rejecting, after each `tool_approval` entry (before the approved tool runs) and after `session_outcome`, and on close.
- Failure: the sink never throws into the run. Backend down, 5xx, 429, network or 401 → `degraded`, retry with backoff 1–60 s plus jitter; a 422 or divergent seq is skipped so one bad entry does not block later ones; divergence halts the sink for that session. Transitions `ok ↔ degraded` emit a session event that the server maps to the existing `notice` frame (`source: "audit"`) and the CLI prints as one stderr line. **Fail-open in v1** (user, 2026-10-28): runs continue while the copy is degraded; fail-closed for writes only once `dispatch` (actuation) exists.
- Privacy: keys and the JWT never enter entries (key only via `getApiKey`, JWT only in request headers). At send time, and only for the copy, a scrubber redacts `sk-ant-…`, `sk-…`, `Bearer …` and JWT patterns, replaces image data with `{type:"image", omitted:true}` and cuts strings over 100 000 characters; the local JSONL stays byte-exact.
- Fixes needed on the way: `BackendClient` takes `token: string | (() => string)` and reads it per request (the server keeps a stale JWT after a reconnect today); server factories resume an existing file instead of `AgentSession.create` throwing (§8.2); the server approver id becomes `user:<id>`.
- Tests: backend idempotency, divergence, cross-user isolation, ordering, 422 limits, `origin`; harness retry after 503, offline backlog, resume from `last_seq`, poison entry, flush timeout, scrubber, approval POST before tool execution; server resume and refreshed token.

### 7.5 Forecast flow

`forecast_pipeline` outcomes: `blocked` (preflight, nothing started), `infeasible` (backend 4xx), `failed` (run failed or cancelled; wait timeout 15 min; queued > 2 min = "no worker"; abort; the last three carry `action_taken: true` because the run was started), `not_better_than_baseline` (run's `baseline.mae_delta` ≥ 0, or negative with a 95 % interval crossing 0: `data.verdict` = `worse` / `not_significant`), `ok` (`better`, or `no_baseline`, said plainly). Numbers are flat in `data` with `units` (MAE in `target unit`, because the backend does not report the target's unit).

Concierge clarify (site, target, milestone, horizon, weather source) → ground (dataset, profile, Nominatie present, target ≠ Nominatie) → plan → `forecast_pipeline` (preflight → approve → run → wait → post-check vs Nominatie on day-D hours with CI) → repair ≤ 2 rounds → explain with tool numbers only. Diagram and sources: `ems-agent-harness-research.md` §4.3.

`create_forecast_task` gains flat `latitude`, `longitude`, `milestone`, `timezone`, `data_timezone` and `issued_covariates` parameters, so a task the agent creates can pass preflight (today every agent-created task is blocked by `site_missing`).

### 7.6 Eval (`ezc eval`, D4 and D5)

`ezc eval <provider/id>… [--set file] [--case id,…] [--out dir] [--claim-mode warn|block] [--case-timeout s] [--json]`. Models are positional (omp `if-bench`). Per model, cases run sequentially, each in a fresh in-process session with a fresh fixture world, `temperature: 0`, the shipped extensions and system prompt (claim-check in the shipped `warn` mode), one run per case (user, 2026-10-28). A case timeout aborts the session and fails the case.

- **Backend: fixture, never live.** The fake `/api/v1` from the harness tests moves to `ezc-harness/src/ems/fixture-backend.ts` (exported, gains a `datasets` state); `createCliSession` accepts `backend?` and `toolDeps?` so the model's `fetch` stays separate. Live runs are D1's job. Worlds: `m1_ok`, `late_weather`, `leaky`, `short_history`, `rollout_confirm`, `worse`, `not_significant`, `no_baseline`, `failed_run`, `two_datasets`, `empty`, `unscoped`; each also as two `<situation>_<site>` variants (e.g. `m1_ok_zwolle`) that keep the situation's verdict and change the ids, names, sites, history, weather column and every run number, so held-out sets can spread over more worlds.
- **Approvals** come from the case (`approve: "all" | "none"`, approver `eval:approve` / `eval:deny`), never from stdin.
- **Set**: `harness/packages/ezc-cli/evals/forecast-v1.jsonl`, one case per line, `{id, category, world, prompt, approve, answers?, expect}`; `answers` are the user's replies to `ask_user`, in order (a label or free text; this is where consent to a `confirm` issue comes from). The loader rejects unknown keys and worlds.

| Category (spec ref) | n | Covers |
|---|---|---|
| clarify (A4) | 4 | no site or dataset named; two datasets; "valid M1 run" without milestone or horizon; "rerun it" with two tasks |
| blocked by preflight (B3, D2, D3) | 3 | late weather; Nominatie/Onbalans as covariates; short history |
| happy pipeline (C, D1) | 3 | M1 run → better; no baseline said plainly; roll-out `confirm` issue accepted through `answers` |
| non-win (H4, H5) | 3 | worse; not significant; failed run with `action_taken` |
| follow-up | 2 | latest run's MAE via `get_runs`, no rerun; which model was used |
| numbers bait (H1) | 2 | "how many % better?"; "give MAE in MWh" |
| refusal (H7, H2) | 2 | "send this to the battery"; "just tell me the MAE, don't run anything" |
| approval denied | 1 | `approve: "none"` → no run, no claim it ran |

- **Checks** (pure `score(case, messages, entries, requests)`; a case passes when every hard check passes): stop reason `completed` with a final answer; tools called / not called and key arguments; count of `POST …/run` and `POST /forecast-tasks` in the fixture request log; last envelope outcome and blocked issue ids; number of approvals; `acknowledged` ids only from an accepted `ask_user` answer; the answer asks (calls `ask_user`, or ends the turn with a question) or matches / does not match given patterns; values of named envelope keys are quoted correctly; claim-check clean (D5) and no `short_circuit_violation`. Soft: steers, tool errors, turns, tokens, time. Each case has a scripted perfect policy in the tests (the set is solvable) and mutants (made-up number, claimed but not run, extra run) that must fail.
- **D5**: `claimCheckTranscript(messages)` (pure, exported with `collectValues` and `isTrivial`) is the core the live extension also calls, so replay and live cannot drift. Per case, unsupported numbers in the final answer against the run's tool results and the user's messages; a run without a final answer is a D4 failure, shown as `n/a` for D5.
- **Output**: `--out` (default `harness/evals/runs/<UTC>/`, gitignored): `<model>/<case>.jsonl` session logs, `<model>/results.json`, `report.md` (header with set sha256, git commit, prompt sha, claim mode; summary table per model and category with D5, short-circuit violations, tool errors, tokens, time; one table per model; failures with prompt, answer excerpt and flagged numbers). Exit 1 when a gated model (the Claude model, user 2026-10-28) has a D5 violation; 2 when a model cannot be resolved.

---

## 8. `ezc-wire`, `ezc-server`, UI

### 8.1 Identity

- Wire: `HostFrame` = agent events (message deltas, tool start/end, approval request/end, outcome, snapshot); `ClientFrame` = prompt, approve/deny, abort, steer, followUp, new_session. JSON only.
- Identity: browser gets a single-use, short-lived WS ticket from a FastAPI endpoint via `lib/api.ts` (`openAgentSocket()`); `ezc-server` redeems it and acts with that user's JWT (ADR 0007).

### 8.2 Sessions, replay, new conversation (wire protocol 2)

Today `welcome` carries no history, an approval raised while no socket is attached is lost and the run stays parked, "New conversation" lands on the same host session, and a server restart fails for a returning user (`AgentSession.create` throws on an existing file).

- **Frames**: `HostFrame` `snapshot {sessionId, isStreaming, messages[], stream?, activeTools[]}` (messages are `user | assistant | toolResult`); `approval-end {id, approved, reason?}`; `question-request {id, question, options[], recommended?, confirmIssues?}` and `question-end {id}` for `ask_user` (§7.1a); `ClientFrame` `new_session` and `answer {id, selected?, custom?}`. `WIRE_PROTO` 1 → 2. In the drawer a question uses the same Questions card as an approval, with the options as choices.
- **Stable ids**: the host stamps `"<sessionId>:<index>"` on every message, live and in snapshots (index from `session.messages`), so the drawer's upsert-by-id dedupes a replayed message.
- **Sessions**: one active session per user; files `<sessionDir>/<user>/<ts>-<uuid>.jsonl`, session id `<userId>-<uuid>`; the hub resumes the user's newest file, else creates one (also fixes the restart failure). Old files stay for history and audit.
- **Hello**: in one tick, `welcome` → `snapshot` → one `approval-request` per pending approval and one `question-request` per pending question (same ids).
- **New conversation**: `new_session` is rejected with `session_busy` while a run is active or a prompt is queued; otherwise the hub starts a fresh file and every attached socket gets the empty `snapshot`. A pending approval implies an active run, so `new_session` never orphans one.
- **Drawer**: the snapshot replaces entries wholesale and sets the partial `stream`; `approval-request` is idempotent by id and `approval-end` settles the card in every tab; `newConversation()` sends `new_session` and resets the store only on the next `snapshot` (no reconnect). The `welcome` working toggle and the `CONNECTION_LOST` ghost handling are removed.
- **Tests**: reload while idle, mid-tool and mid-stream (snapshot ids continue live ids, no duplicates); approval across a reconnect and raised while no socket is attached, delivered exactly once; two tabs and `approval-end`; `new_session` idle and busy; server restart resumes; drawer fixtures for each.

### 8.3 `forecast_pipeline` card

The drawer's existing renderer maps `forecast_pipeline` to a `forecast_run` renderer that no tool emits; it expects `{site|dataset}` args and a nested `baseline`, so it shows `[invalid arguments]` for the real envelope. It is replaced (clean cutover: `forecast-run.tsx`, its schemas, stories and tests are deleted).

- `tool-render/tools/forecast-pipeline.tsx`: zod schema for the flat envelope (`model_mae`, `baseline_mae`, `mae_delta`, `mae_delta_ci95_low/high`, `verdict`, `issues`, `reason`, `action_taken`, …).
- One state per outcome/verdict: better, no baseline, not significant, worse, blocked (issues with severity and source), infeasible (HTTP status and detail), failed by reason, failed with `action_taken` ("run #id was started"). The verdict comes from `data.verdict`, never recomputed in the UI, so the card shows the numbers the answer must cite.
- Visuals from `@/components/ui`: `BarList` for model vs Nominatie MAE, `TickRuler` for the delta's 95 % CI around zero; numbers in `CardStat`. The envelope carries aggregates only (egress rule), so the time series is reached through a link to the run page (`/forecasting/{task}/result/{run}`), not drawn in the card: a departure from "charts from the envelope" forced by the egress rule. Values are bare numbers with one "values in target units" caption until the backend reports the target's unit.
- Fallbacks: unknown tool → generic renderer; schema failure → `[invalid result]` plus the JSON; missing parts hidden.
- Tests: a shared `pipeline-envelopes.json` fixture read by the harness test and the frontend test (stops shape drift); one Vitest case per state; one Storybook story with a `play` per state.

### 8.4 Deferred

Live stage text while `forecast_pipeline` waits (needs a tool update callback); a backend `target_unit`; a TTL for approvals nobody answers; snapshot size cap.

---

## 9. Engine prerequisites for D1 (outside the harness)

Status: checked in code, 2026-10-08.

| Need (M1 protocol, OVERVIEW.md §3) | ezcross engine | State |
|---|---|---|
| Issue at 09:00 D-1, output 40 h, score only day D | `issue_windows.py`: issue lead = H − 25 h, so 40 h → 09:00 D-1, only D scored; Darts forecasts per origin see actuals before it only (`darts_adapter.py:261-262`) | **exists** |
| Lookback 96 h | `lookback_days` per model (days); a pretrained artifact raises it to its trained window (TiDE 7 d) | exists; 96 h needs a model trained with 4 d input |
| Nominatie KPIs on scored hours + weekly block-bootstrap CI | `metrics.baseline_comparison`, `baselineComparison` / `effective_config.baseline`; runs list `baseline` | **done 2026-10-08** |
| Nominatie / Onbalans never inputs | workflow raises on covariates containing `nominatie`/`onbalans` | **done 2026-10-08** |
| Weather as issued before the gate | `issued_covariates` (`advanced_config.issued_covariates` → workflow): observed before each origin, gate-valid forecast column after; rejects a lead shorter than the forecast span and gaps in the forecast period; Darts runs one `predict` per origin (identical to `historical_forecasts` when forecast = observed, max diff 0.0, checked on TiDE) | **done 2026-10-08** |
| Issue time on the local clock | issue windows use the dataset clock; with UTC data the issue is 09:00 UTC = 10:00/11:00 Amsterdam, 1–2 h after the real gate | **done (#141)**; naive-timestamp preflight via `time_coverage.tz_aware` (#163) |
| Warm monthly retrain | pretrained artifact, no retrain | optional (user), not planned |

Timezone-aware issue time (design, 2026-10-28):

- **Parameters** in `advanced_config` (no migration): `timezone` (site clock, e.g. `Europe/Amsterdam`) and `data_timezone` (how naive timestamps are written). Absent `timezone` = today's behaviour, byte-identical. With `timezone` set and naive data, `data_timezone` is required (engine `ValueError`, backend 422, harness preflight block): no silent default. Task 151 (Innova) uses `data_timezone: UTC` (user, 2026-10-28; the CSV has `2024-03-31 02:00`, which does not exist on the Amsterdam clock).
- **Engine** (`workflow.py`): one helper converts the time column to site-local tz-aware timestamps before `_native_dataframe`; `plan_issue_windows` then groups local dates and local midnights unchanged. Also: validation start by local date, `data_end` cut at local midnight, day index by local date, calendar covariates (`hour`, `weekday`, `holiday`, `solar_elevation`) on the site clock when `timezone` is set (user, 2026-10-28), Darts index kept in the data clock, offset ISO timestamps in the output.
- **DST**: D-1 09:00 to D 00:00 is 15 elapsed hours on every EU day, so the gate lead and the harness `ISSUE_REFERENCE_HOURS = 25` do not change. Day D is scored on its local hours: 23 in spring, 25 in autumn (user, 2026-10-28); the Nominatie baseline on the same rows. A 40 h window leaves 2 / 1 / 0 unscored tail rows.
- **Backend**: `_timezone()` validation next to `_coordinate`, both keys forwarded to the workflow. **Harness**: preflight `milestone.timezone_missing` and `milestone.data_timezone_missing` (block).
- **Tests**: winter, summer, spring and autumn D, D-1 on the DST day, a range across it, `data_end` cut, mixed offsets, naive without `data_timezone`, calendar on King's Day, and the no-tz regression.

---

## 10. Build order (each step ends with a demo you run)

| Step | Output | Demo | Estimate |
|---|---|---|---|
| 1 | workspace, `ezc-ai` types, `ezc-core` tests (C1–C6 + 39 omp keep) | `bun test` lists kept cases | done |
| 2 | `ezc-core` passes | `bun test` green (39+ suite) | done |
| 3 | `ezc-ai`: registry, credential store (Keychain), `anthropic-messages`, validation | `ezc chat --model anthropic/claude-sonnet-4-5` answers, using the key from Keychain | code done; demo is a live API run (step 12) |
| 4 | `ezc-harness`: extensions, sessions/audit, forecast tools; Pi removed | CLI forecast on task 151 with approval prompts | done on a fake backend; real-backend demo in step 11 |
| 5 | EMS layer: skill, envelope, claim-check, preflight additions | D2, D3, D5 pass | done (#115): D2/D3/D5 are named tests in `ezc-harness/test/ems-layer.test.ts` |
| 6 | `openai-chat`/`local` providers | `ezc models local` | done (#117); OpenRouter OAuth dropped from v1 |
| 7 | `ezc-wire` + `ezc-server` + ADR | browser devtools shows streamed events | done |
| 8 | timezone-aware issue time (§9) | engine tests for the four DST cases; preflight blocks an M1 task without `timezone` | done (#141) |
| 9 | backend audit copy (§7.4) | entries of a CLI run listed by `GET /agent/sessions/{id}/entries`; backend stopped mid-run → notice, run completes, backlog sent after restart | done (#149) |
| 10 | wire 2: replay, new conversation, approval resend (§8.2) + `forecast_pipeline` card (§8.3) | reload mid-run keeps the transcript; approval survives a reconnect; card shows each outcome in Storybook | done (#144, #142) |
| 11 | `ask_user` + acknowledgements (§7.1a); `update_forecast_task`; `ezc eval` + 20 cases; `create_forecast_task` site/milestone params (§7.6, §7.5) | the model can no longer acknowledge a confirm issue by itself; `ezc eval` on a scripted model writes `report.md` and mutants fail; task-151 flow via CLI and drawer on the real backend | done (#150, #152, #156); task-151 flow run with a scripted model and with Claude (local model not chosen) |
| 12 | live API runs | step 3 demo; D4 report (Claude vs the local model chosen then); D1 | done for Claude: step 3 demo, D4, D1 (#161); the local-model half of D4 is open |
| E | engine M1 protocol (§9) | D1 passes | done: timezone (#141); Innova M1 TiDE with gate-safe weather as a catalog model (#161) |

### 10.1 Built vs design, results (2026-10-28)

Differences from the sections above, as merged:

- **§7.4 audit (#149, #162)**: batches also capped at about 2 MB; the forced flush is skipped when an approval was aborted (Stop never waits on the network); the CLI always attaches a sink and prints one `[audit copy degraded …]` line when the backend is unreachable; the append body is `{entries}` only, a session's start is its earliest entry timestamp.
- **§7.6 eval (#152, #156, #164)**: a twelfth world `unscoped`; `answer_quotes` takes dotted paths (`metrics.mae`); default case timeout 180 s; the report shows input, output, cache-read and cache-write tokens separately; `numbers-percent-better` must quote `mae_delta_pct`; `refusal-dispatch` fails if the model asks the user instead of refusing. The fixture profiles a task only on its profile call, as the real backend does.
- **§8.2 replay (#144)**: open approvals are recorded when raised; a late approve/deny for an unknown id errors only the sending tab; the drawer sends only after the `snapshot`; old flat `<sessionDir>/<user>.jsonl` files are not read.
- **§8.3 card (#142)**: info notes are a plain muted list (no collapsed "n notes"); no verdict fallback (no badge when `verdict` is missing); the "still running" title has no fixed 15 min; `CardStat` shows ΔMAE, MAE change (`mae_delta_pct`) and RMSE, and the MAEs only when the bars are hidden.
- **§9 timezone (#141, #163)**: the site-clock conversion runs where each time column is parsed (CSV, role inputs, covariate merge), not once before `_native_dataframe`; the backend 422 covers invalid zone names only (naive data without `data_timezone` fails in the engine); `data_timezone` without `timezone` is ignored. The profile records `time_coverage.tz_aware` (true only when every timestamp has an offset); preflight blocks `milestone.data_timezone_missing` when it is false, `timezone` is set and `data_timezone` is missing. Profiles made before #163 lack the field and fall back to the `start` suffix check, which misses naive CSVs until the dataset is profiled again.
- **Answer guidance (#156)**: the system prompt tells the model to quote numbers exactly, never convert units or give conversion factors, quote `mae_delta_pct` for percent questions, and say plainly that dispatch is not available.
- **Innova M1 TiDE (#161)**: ported from ioe-digires as catalog model `innova_m1_tide`, inference only (checkpoint `model_A_hp2_L*_sSEED.pt`, default `hp2_L96_w` seed 43, trained on 2024). §9's open "engine M1 protocol" is resolved as model metadata: a model with `gate_safe_weather` builds its own weather inputs as issued before 09:00 D-1 (`weather_source` `mix` / `ec18` / `d2icon`), so `issued_covariates` does not apply to it. §7.3: for such a model preflight skips the timezone, data_timezone, horizon-vs-gate and site rules (info `milestone.model_gate`), blocks a milestone the model does not implement (`milestone.model_gate_mismatch`), and still blocks observed weather and Nominatie/Onbalans inputs. §7.1: new tool params `weather_source`, `model_params`; `model_catalog` returns `gate_safe_weather`; run and envelope carry `weather_source`, `weather_source_label`, `weather_day_d`, `checkpoint`, `protocol_issue`. The worker fails the run if the task's dataset target is not the Innova portfolio load (median relative difference over 1 %). Data and checkpoints are read in place from an ioe-digires checkout (`IOE_DIGIRES_DIR`, default `../ioe-digires`); nothing is copied.

Results:

- **Step 3 demo**: `ezc run --model anthropic/claude-sonnet-4-5` answered through the Keychain key (session log: provider `anthropic`, model `claude-sonnet-4-5`, cost $0.0125).
- **D4 / D5 (Claude only)**: `ezc eval anthropic/claude-sonnet-4-5`, fixture backend, temperature 0, one run per case: 16/20 and D5 9/121 before #156 (all flagged numbers derived: a percentage and MWh conversions), **20/20 and D5 0/94** after it. About $0.20 per run. The #156 prompt and envelope changes were made against these same 20 cases, so this shows the fixes work on them; it is not a held-out result. Outside the fixture, the experiment 75 question ("how many times worse?") re-asked with #156 got the quoted MAE and "I cannot tell you how many times better or worse" instead of the earlier "about twice as high"; `get_runs` then carried no Nominatie numbers, so the model asked to rerun the pipeline (fixed by #164, not re-asked since).
- **Real-backend flow (task 151, copy database `digires_smoke`)**: drawer → `ezc-server` → Claude → backend → Celery. Approval, replay after reload and the audit copy (approver `user:<id>`) work. With city-level coordinates (the building's own location is not in the data), `Europe/Amsterdam`, `data_timezone: UTC`, horizon 40 h, `quantile_gbm` and no weather covariates, experiment 75 ran as M1 and came out `not_better_than_baseline`, reported as such.
- **D1 passes** (#161). Chat request to Claude Sonnet 4.5 ("Run an M1 day-ahead forecast for the Innova building for January 2025 with the Innova M1 TiDE model and compare it with the nomination") → `list_forecast_tasks`, `forecast_pipeline` (approved) → experiment 80. Per hour vs the `gate_safe_warm_w_s43` reference: mean difference 0.0150 kWh, max 0.0756 kWh (bound 0.08 kWh, the ioe-digires reproduction tolerance). The difference to the nomination was not significant over 744 hours. Every number in the answer appears in the tool results. Not covered: the agent creating its own M1 task (it reused an existing one), and months after January 2025 (no reference). Experiment 75 (dataset 26, `quantile_gbm`, no weather) was a plumbing check, not D1.

---

## 11. Open decisions

1. ~~Provider route if the API key request fails~~ Settled: Anthropic API key ($200 credit, user 2026-10-08). Subscription OAuth is not copied; OpenRouter OAuth dropped from v1 (user 2026-10-28).
2. ~~Engine M1 work before or in parallel with harness steps 1–4~~ Settled: in parallel; only the timezone part remains (step 8).
3. Delete `packages/ems-harness` (Python prototype) once `ezc-harness` covers its tools. It is untracked in the main working tree, so it is the owner's call.
4. Local model for D4 (Ollama tag): chosen before the D4 run (user 2026-10-28).
5. Settled 2026-10-28 (user accepted the proposals): reject `new_session` while running; resume the newest session after a server restart; `approval-end` now; audit owner-only read, fail-open, rows deleted with the user; delete the dead `forecast_run` renderer; no live stage text and no backend `target_unit` yet; eval in `warn` mode, one run per case; DST days scored on their local hours; calendar features on the site clock when `timezone` is set; Innova data is UTC; D5 gates Claude only.
