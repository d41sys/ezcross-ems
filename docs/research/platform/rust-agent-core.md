# R2. Integrating a Rust AI-agent core with ezcross-ems

Date: 2026-11-11. Scope: a Rust agent core (written by the owner) talking to Python FastAPI/Celery algorithms, the JS view layer (Next.js drawer) and the Rust desktop daemon/window (`emsd`/`emswin`).

Evidence labels: **[primary]** official docs/source read directly; **[secondary]** third-party or auto-generated summary (DeepWiki, blogs), not checked against code; **[repo]** read in this checkout; **[INFERENCE]** my reasoning, not observed; **[vendor]** vendor-reported claim. Crate versions/downloads were read from the crates.io API on 2026-11-11.

---

## 0. Answer in one paragraph

Build the core as a **separate Rust process `ezc-agent`** that (a) keeps the existing `ezc-wire` v2 frame semantics (prompt/steer/followUp/abort, approval-request, question-request, snapshot, outcome envelope) as its UI protocol, defined once in Rust and generated to TypeScript; (b) talks to the UI over **NDJSON on stdio** when it is a child of `emsd` and over **WebSocket with the ADR 0007 ticket handshake** for the web product; (c) reaches EMS capabilities through a **curated MCP server hosted by FastAPI** (Streamable HTTP, loopback, per-request JWT), with the **approval policy, claim-check and job orchestration owned by the Rust core, not by the server**; (d) models long Celery runs as **job-handle tools** now (start / status / cancel) and switches to the **MCP Tasks extension** when the Python side supports it; (e) keeps **JSONL sessions** (Codex-style: JSONL is truth, an optional SQLite index is a mirror). Do **not** embed the core via PyO3, napi-rs, WASM or Tauri commands. Do **not** adopt rig/swiftide's agent loop; use a thin provider crate (`genai`) behind your own trait. ACP is a worthwhile *adapter* later, not the core protocol. Estimated 12–15 weeks for one Rust developer, with a parity gate (existing fixtures + `ezc eval` 20/20 + D5 = 0) at every phase (§5).

---

## 1. How serious Rust agent cores are built (2025–2026)

### 1.1 OpenAI Codex CLI (`codex-rs`) — closest analogue for "core + many clients"

- Cargo workspace of ~70 crates; core engine `codex-core` is a reusable library, entry points (`codex-tui`, `codex-exec`, `codex-app-server`) sit on top **[secondary: https://codex.danielvaughan.com/2026/03/28/codex-rs-rust-rewrite-architecture/]**. The rewrite from TypeScript to Rust (now ~96% Rust) was motivated by zero-dependency install, native sandbox bindings, no GC pauses and "a wire protocol that lets TypeScript, Python and other languages extend the agent" (maintainer quote, same article).
- **Core loop = submission/event queues**: clients send `Op` (`UserTurn`, `Interrupt`, `Shutdown`), core emits `EventMsg` (`TurnStarted`, `AgentMessageDelta`, `ExecCommandBegin/End`, …). The TUI and IDE bridge are pure event consumers (same article **[secondary]**). `codex exec` was later re-routed through an `InProcessAppServerClient` so every client uses the same path (PR #14005, cited there **[secondary]**).
- **App-server** exposes the core to IDEs over **JSON-RPC 2.0**; the README shows stdio ("local stdio desktop sessions"), in-process, and WebSocket peers, versioned `experimentalApi` opt-ins, idempotent thread APIs (`thread/list` with cursors, `thread/readState/update` with revision tokens that reject stale writes), typed error `data` (`{reason:"serverShuttingDown"}`), and approval requests with `accept | decline | cancel` and replay of pending approvals when a client reconnects **[primary: https://raw.githubusercontent.com/openai/codex/main/codex-rs/app-server/README.md]**. TypeScript schemas are generated from the Rust protocol types **[secondary, same article]**.
- **Tool layer / approval / sandbox**: `ToolOrchestrator::run` does (1) approval requirement (`Skip | Forbidden | NeedsApproval | NeedsHumanApproval`, with an optional automated "guardian" reviewer), (2) first attempt under a selected sandbox, (3) on sandbox denial a *retry that needs a fresh approval* ("escalating a sandboxed attempt requires a fresh review of the retry") **[primary: https://github.com/openai/codex/blob/main/codex-rs/core/src/tools/orchestrator.rs]**. Sandboxes: macOS Seatbelt (`sandbox-exec`), Linux Landlock+seccomp, Windows restricted token; applied to the whole spawned process tree **[secondary, article above]**.
- **Persistence**: append-only **JSONL "rollouts"** under `~/.codex/sessions/YYYY/MM/DD/rollout-<ts>-<uuid>.jsonl`, written by a background `RolloutRecorder` over an mpsc channel; old files zstd-compressed and re-materialised on append; a **SQLite state DB mirrors metadata** for listing/search **[secondary: https://deepwiki.com/openai/codex/3.5.2-rollout-persistence-and-replay]** (title of a third-party deck: "JSONL Is the Truth, SQLite Is the Mirror").
- MCP: Codex is both an MCP client and an MCP server (`codex-mcp-server`) **[secondary]**.

Takeaways for EMS: queue-based Op/Event core; one protocol for every client; approval is a *router stage*, not a tool detail; approvals are replayable to reconnecting clients; JSONL as the durable log.

### 1.2 Goose (Block) — closest analogue for "MCP as the tool boundary"

- Three parts: interface, agent, extensions; **every extension is an MCP server** and tools are MCP tools **[primary: https://github.com/block/goose/blob/main/documentation/docs/goose-architecture/goose-architecture.md]**. Errors (bad JSON, missing tool) are returned to the model as tool responses, not thrown (same doc).
- Tool pipeline (per DeepWiki, generated from source at commit `ce004f7`): `Agent::reply` loop → parse provider tool calls → coerce string args to schema types → categorise frontend/backend → **`ToolInspectionManager`** (prompt-injection scanner, `PermissionManager` with AlwaysAllow/AskBefore/NeverAllow persisted in `permission.yaml`, repetition monitor) → approval via `action_required` message → dispatch through `ExtensionManager` → progress notifications streamed beside the final `CallToolResult` **[secondary: https://deepwiki.com/block/goose/4.1.3-tool-execution-pipeline]**.
- Sessions: SQLite (`sessions.db`, sqlx, schema version 13), IDs, fork/copy, `SessionType` incl. SubAgent/Scheduled/Acp **[secondary: https://deepwiki.com/block/goose/4.3-session-management]**.
- **Protocol history**: Goose first had `goosed` (custom REST + SSE for its Electron app). In 2026 it moved to **ACP (JSON-RPC 2.0) over stdio/HTTP/WebSocket**, and the issue closed on Jul 9 2026 with "acp is now the way vs goosed" **[primary: https://github.com/aaif-goose/goose/issues/6642]**; `goose acp` serves editors, and Goose can also *consume* other agents as ACP providers **[primary: goose-architecture.md above]**. ACP's `request_permission` is mapped to Goose's approval modes **[secondary: https://deepwiki.com/block/goose/3.4-agent-communication-protocol-(acp)]**.

Takeaways: MCP-as-extension works at scale in Rust (`rmcp` is Goose's dependency, same DeepWiki page); a desktop app can share one agent protocol with CLI/TUI; permissions are a persisted per-tool table (our `LEVEL_POLICY`).

### 1.3 Zed's native agent

- `crates/agent`: `NativeAgent` owns `Session`s = `Thread` (conversation logic, tool set, retry with exponential backoff, auto-compaction only for models ≥ 80k context) + `AcpThread` (protocol-facing entity). Tools implement an `AgentTool` trait; `SandboxedTerminalTool` wraps shell in an OS sandbox described by a `SandboxWrap` (writable paths, network, protected paths); sub-agents capped at depth 1; an `ActionLog` records edits so users can reject/undo **[secondary: https://deepwiki.com/zed-industries/zed/8.4-native-agent-and-thread-management]**.
- The same UI talks to *external* agents through ACP (§2.2). So Zed's UI never calls its own agent differently from a third-party one.

Takeaway: keep the UI-facing session entity separate from the loop entity; make rejection/undo first-class (for EMS: "cancel queued run", "discard draft task").

### 1.4 Libraries: rig, swiftide, genai

| Library | Version / maturity | What it gives | Fit for EMS |
|---|---|---|---|
| **rig** (`rig-core` 0.46.0, 2026-10-31; ~4.3M downloads; 9.1k stars; MIT) | Pre-1.0: "Releases contain breaking changes" **[primary: https://github.com/0xPlaygrounds/rig]** | 20+ providers, agent builder with typed hooks, tool registry, serializable `AgentRun`, `rig-memory` (compaction, save/resume/fork, SQLite/Postgres stores), `rig-cassette` (record/replay of effects), browser-WASM target, optional MCP-client and ACP plugins; also a Bevy-ECS terminal coding agent | Good *reference* (cassette replay is a nice test idea); too opinionated and churny to own the loop. |
| **swiftide** (0.34) | Agents with `ApprovalRequired` wrapper, `StopReason::FeedbackRequired`, resume with `run()`; documented gotcha: if the same completion also calls another tool, the approved call never runs **[primary: https://swiftide.rs/agents/human-in-the-loop/]** | Shows a minimal HITL design; the gotcha is a design warning for parallel tool calls with approvals. | Reference only. |
| **genai** (0.7.3, 2026-11-03; ~596k downloads) | Native-protocol multi-provider client (Anthropic, OpenAI, Gemini, Ollama, custom OpenAI-compatible endpoints), preserves signed thinking blocks across tool turns, schema sanitisation, OTel GenAI semconv behind a feature **[primary: https://github.com/jeremychone/rust-genai]** | Covers `ezc-ai` (2.4k LOC: Anthropic, `openai-chat`, local Ollama/vLLM). Focus is "ergonomics over depth". | **Use behind your own `ModelClient` trait.** |
| async-openai 0.43.0 | OpenAI-only, complete API | Only if OpenAI-specific features are needed | Skip. |

### 1.5 omp / Tern-style daemons

`ezc-*` is explicitly derived from omp's package split (`harness/README.md`, ADR 0007/0008 **[repo]**). The rebuilt `emsd` already hosts `omp --mode rpc` workers via a versioned Unix-socket protocol with idempotent prompts (`clientNonce` ledger), dialog relay, drain-and-upgrade and crash restore (`desktop/PROTOCOL.md` **[repo]**). I found no public primary source describing Tern's internals: *insufficient data*, so I rely on the repo copy only.

### 1.6 What the five designs agree on (and EMS should copy)

1. Core is a **headless state machine** with a queue-like Op/Event interface; UIs are consumers (Codex, Zed's `AcpThread`, existing `ezc-wire`).
2. **Approval is a stage between "model proposed a call" and "tool runs"**, keyed by tool metadata and persisted decision; reconnecting clients get pending approvals replayed (Codex README; existing `snapshot`/`approval-request` re-send in ADR 0007).
3. **Tool failures go back to the model as results** with hints, not as process errors (Goose; existing `OutcomeEnvelope.hint`).
4. **Append-only log first**, index second (Codex; existing JSONL + backend audit copy).
5. **Cancellation is cooperative and visible** (ACP: client must answer pending permission requests with `cancelled`; existing `emsd` abort dismisses dialogs first).

---

## 2. Integration boundaries and trade-offs

### 2.1 (a) MCP for tools exposed by FastAPI / the algorithm engine

State of the spec **[primary: https://blog.modelcontextprotocol.io/posts/2026-07-28/ and https://modelcontextprotocol.io/specification/2026-07-28/changelog]**:
- Spec `2026-07-28` is **stateless** (no `initialize`, no `Mcp-Session-Id`; every request carries version/capabilities in `_meta`); `server/discover` for capabilities; list results carry `ttlMs`/`cacheScope`; deterministic tool order is a SHOULD (helps prompt caching).
- **Tasks moved to an official extension** `io.modelcontextprotocol/tasks` (poll via `tasks/get`, `tasks/update` for input, cooperative `tasks/cancel`, durable `taskId`) **[primary: https://modelcontextprotocol.io/extensions/tasks/overview.md]**.
- Server-initiated elicitation/sampling replaced by **Multi Round-Trip Requests** (`input_required` result → client retries with `inputResponses`) **[primary: changelog above]**; Roots, Sampling, Logging deprecated.
- Spec text: clients **MUST** treat tool annotations as untrusted unless the server is trusted; there **SHOULD** be a human in the loop with ability to deny invocations; `structuredContent` + `outputSchema` (JSON Schema 2020-12) exist for typed results **[primary: https://modelcontextprotocol.io/specification/2026-07-28/server/tools.md]**.

SDK status:
- **Rust**: `rmcp` 3.9.0 (2026-11-05, ~47.7M downloads, 4.1k stars) implements `2026-07-28` with backwards compatibility to `2025-11-25`, including Tasks (`TaskManager`), caching, MRTR, stateless HTTP **[primary: https://github.com/modelcontextprotocol/rust-sdk]**. The July release blog still called the Rust SDK "beta"; the current README says "stable". [INFERENCE: pin and re-read its changelog before depending on Tasks.]
- **Python**: official SDK v2.0.0 exists, but **SEP-2663 Tasks is not implemented there yet** (tracking issue #2806 still open in Oct 2026, with a June 2026 maintainer comment that it may ship as a standalone package) **[primary: https://github.com/modelcontextprotocol/python-sdk/issues/2806]**. FastMCP 3 implements background tasks per the *older* SEP-1686 via Docket (Redis or in-memory backend) **[primary: https://gofastmcp.com/docs/v3/servers/tasks]**; a commenter on #2806 reports a "working runtime on its v4 beta line" **[secondary: same issue]**, and the MCP blog quotes FastMCP 4.0 as shipping tasks and stateless interactivity **[vendor]**. [INFERENCE: do not make the product depend on Python-side Tasks in the first release.]
- **Generation from OpenAPI**: FastMCP can build an MCP server from OpenAPI (`from_openapi`, route maps, `EXCLUDE`), but its own docs say curated servers give "significantly better performance" than auto-converted ones and recommend this only for bootstrapping **[primary: https://gofastmcp.com/docs/v3/integrations/openapi]**. The repo's own research reports tool-routing accuracy falling from 0.67 to 0.22 when all 72 schemas were loaded (OptAgent) **[repo, secondary: docs/research/ems-agent-harness-research.md P7]**.

Where MCP helps here: tools live next to the services/auth/Pydantic models in Python; the Rust core stays generic (adding a tool needs no Rust release); other MCP hosts (Claude Desktop, Codex, researchers' scripts) can use the same EMS tools; the schema is machine-checkable (`tools/list` golden file).
Where it hurts: spec churn (the 2026-07-28 revision was breaking); an extra hop; annotations are untrusted so the *core* must still own the safety classification; Python Tasks gap.

### 2.2 (b) ACP between core and UI

- ACP = JSON-RPC 2.0, editor↔coding-agent, spec version `1`; Rust crates `agent-client-protocol` (5.2.0, 2026-11-10; powers Zed's external agents) and `agent-client-protocol-schema`; official TS (`@agentclientprotocol/sdk`), Python, Kotlin, Java SDKs; Apache-2.0 **[primary: https://github.com/agentclientprotocol/agent-client-protocol/ and https://agentclientprotocol.com/libraries/rust]**.
- Methods used by Goose: `initialize`, `session/new`, `session/load` (history replay as notifications), `session/prompt`, `session/cancel`; agent→client `session/request_permission` with options `allow_once | allow_always | reject_once | reject_always`; `session/update` carries message chunks, `tool_call`/`tool_call_update` with `kind` (`read|edit|delete|move|search|execute|think|fetch|switch_mode|other`) and `status` **[primary: https://agentclientprotocol.com/protocol/v1/tool-calls.md; https://github.com/aaif-goose/goose/issues/6642]**.
- Spec security text worth copying: the *agent* owns remembered decisions and their scope; clients must not auto-approve on `title`/option `name` alone; agents should re-request if the command or resolved target changes; unknown outcomes are not approval (tool-calls page above).
- Fit for EMS: strong overlap with `ezc-wire` (approval ↔ `request_permission`, `snapshot` ↔ `session/load`, `event` ↔ `session/update`). Gaps: no native home for `ask_user` with a recommended option and pre-flight `confirmIssues`, for the EMS `OutcomeEnvelope {outcome,data,units,hint}`, or for `claim-check` notices (would go in `_meta`/custom methods; Goose uses `_goose/unstable/*` custom requests); tool `kind` vocabulary is code-editor shaped (no `simulate`/`forecast`); browser transport (Streamable HTTP/WebSocket for ACP) is still being standardised (Goose's issue links ACP PR #721). Cost of switching now: rewrite `frontend/lib/agent/ezc-wire-source.ts` + its replay tests and the `emsd` bridge for no immediate user benefit, since both UIs are ours. [INFERENCE]
- **Verdict**: keep `ezc-wire` as the product protocol; write a ≈1-week ACP *adapter* later if you want Zed/JetBrains or third-party UIs to drive the EMS agent.

### 2.3 (c) JSON-RPC / NDJSON over stdio, Unix socket, WebSocket

| Transport | Use in this architecture | Notes |
|---|---|---|
| **NDJSON on stdio** | `emsd` ⇄ `ezc-agent` child; CLI/eval ⇄ `ezc-agent` | Same style as ACP/MCP stdio and `omp --mode rpc` (already supervised by `emsd`); no port, no ticket; parent death closes stdin → clean shutdown (PROTOCOL.md describes OMP shutting down when stdin is lost **[repo]**). |
| **WebSocket** | Web product: browser → `ezc-agent` | Keep ADR 0007: single-use Redis ticket, `hello{proto,ticket}`, one session per user. Rust side: tokio + axum/tungstenite. |
| **Unix socket** | `emsd` ⇄ `emswin` (exists); optionally `ezc-agent` listening for a second local client | Peer-uid check already implemented in `emsd`. |
| **HTTP(S) loopback** | `ezc-agent` → FastAPI `/mcp` and REST | Per-request `Authorization: Bearer <user JWT>`. |

Frame style: `ezc-wire` uses tagged frames (`t`), not JSON-RPC envelopes. JSON-RPC gives request ids and typed errors (`-32600/-32602`, `data.reason`), which Codex's app-server relies on. [INFERENCE] Do not change the envelope during the port; if/when you add ACP, introduce it as `proto: 3` with a JSON-RPC envelope in one place.

### 2.4 (d) In-process bindings

| Option | Versions | Latency | Crash isolation | Lock-in | Testability | Verdict for EMS |
|---|---|---|---|---|---|---|
| **Separate process + protocol** (recommended) | — | stdio/loopback ≈ sub-ms to ms [INFERENCE]; negligible vs. LLM 1–30 s and Celery minutes | Best: agent OOM/panic cannot kill `emsd`, FastAPI or Postgres | None; any client language | Best: replay NDJSON fixtures, mock servers | **Use** |
| **Rust core as library inside `emsd`** (Codex-exec style) | — | ~0 | Weak: `emsd` is the supervisor of Postgres/Redis/FastAPI/Celery; a core panic or runaway context takes down supervision. Codex's in-process app-server serves a TUI, not a supervisor | Rust-only embedding | Good | Reject for `emsd`; fine for `ezc-agent`'s own test binary |
| **PyO3 + maturin** (Rust ⇄ Python) | PyO3 0.30.1 (2026-10-14; ~302M downloads) **[crates.io]** | µs | Worst: native crash/GIL stall inside the 1.8 GB PyTorch venv (ADR 0008 fact **[repo]**) kills both; two async runtimes | Ties Rust build to CPython ABI/wheels | OK | Only for *pure* Rust helpers used from Python (e.g. claim-number extraction in eval scripts). Not as the agent boundary |
| **napi-rs** (Rust ⇄ Node) | napi 3.16.2 (2026-11-11); v3 adds WASM target **[primary: https://napi.rs/blog/announce-v3]** | µs | Weak: agent lifetime = Node process (Next/Bun) | Node ABI | OK | Reject: agent must outlive a page/server restart (ADR 0007 rationale) |
| **wasm-bindgen / WASM in browser** | rig advertises a browser WASM target for its agent runtime **[primary: rig README]** | ~0 | Browser tab dies = run dies | Browser sandbox | Fair | Reject: ADR 0007 already rejected a browser-held loop (keys, long runs, approvals) |
| **Tauri 2 commands/events/channels** | tauri 2.12.5 **[crates.io]**; JSON-RPC-like IPC between webview and Rust core, commands must be JSON-serialisable **[primary: https://v2.tauri.app/concept/inter-process-communication/]** | µs | Same process as UI | Tauri shell | Good | **Not an agent boundary.** It would replace `emswin`'s webview IPC if ADR 0008 ever changed to Tauri; `ezc-agent` would remain a child process. |

**Rule of thumb**: boundary latency is irrelevant for an agent (LLM and Celery dominate); choose by **crash isolation, protocol stability and testability**. [INFERENCE]

---

## 3. How the agent calls EMS capabilities safely

### 3.1 Typed tool schemas (single source of truth)

- Backend is FastAPI ≥ 0.162 and Pydantic ≥ 2.14 (`backend/pyproject.toml` **[repo]**); Pydantic emits JSON Schema 2020-12-compatible schemas, which is MCP's default dialect (`$schema` absent ⇒ 2020-12 per spec **[primary: tools.md]**).
- Define each agent-facing tool as a **curated Python function with Pydantic input and output models**, mounted as `/mcp`; reuse the same service layer as the REST endpoints. Reason: auto-converted OpenAPI tools are not recommended by FastMCP's own docs, and the existing 8 harness tools are already hand-curated with flat params (`forecast-tools.ts` **[repo]**).
- Return `structuredContent` conforming to `outputSchema` plus a text fallback (spec SHOULD) **[primary: tools.md]**. The Rust core validates **both** arguments (before sending) and results (before the model sees them) with a JSON-Schema validator crate; schema violations become `outcome:"error"` envelopes with a hint. Goose coerces string-typed args against `input_schema` before dispatch **[secondary]**; do the same, then validate.
- Provider-specific "strict" schema rules differ; genai 0.7 sanitises schemas per adapter **[primary: genai README]**, so keep Pydantic schemas plain (no exotic keywords).
- **Contract tests**: snapshot `tools/list` (stable order, per spec SHOULD) as a golden JSON in the Python repo; the Rust repo pins a `tool-policy.toml` (`name → level, approval, result-kind`) and **fails session start if `tools/list` contains a tool without a policy entry or a changed schema hash** (mirrors today's `approvalExtension` `session_start` check "Tools with unknown authority level" **[repo]**).
- The Rust-side policy table is authoritative; MCP `annotations` (readOnlyHint etc.) are only used as a *consistency check*, because the spec says clients must treat them as untrusted unless the server is trusted.

### 3.2 Approval for state-changing tools

Keep the existing ladder (`harness/.../approval.ts` **[repo]**): `read → allow`, `simulate → prompt`, `write_task → prompt`, `dispatch → deny` in v1. Additions from the Rust designs:

1. **Approval is bound to the exact arguments.** Core stores `(toolCallId, tool, canonical-args hash, approver, time)` in the session log; if the args at execution differ, re-request (ACP: "request again if the command or resolved target changes").
2. **Two-phase tools for expensive/irreversible work**: `plan_*` returns a preview (cost estimate, preflight issues, `confirmation_token = HMAC(user, tool, args, expiry)`), `execute_*(token)` is rejected by the backend unless the token matches. This removes the approve-then-mutate gap and prompt-injection edits after approval. The backend already has `AgentPlan`/`plan_service.py` and a `run_experiment` tool marked `authorization="user_action"` "requires explicit plan approval" (`backend/app/services/agent/tool_registry.py` **[repo]**), so the token can ride on that table. [INFERENCE: design proposal]
3. **Server-initiated confirmation** (MRTR `input_required` / elicitation) is mapped by the core onto the existing `approval-request` / `question-request` frames, so the UI needs no new component.
4. **Remembered decisions** (`allow_always`) belong to the core, scoped to `(tool, workspace)` and never to `simulate`/`write_task` with different args; default is `allow_once` (ACP guidance).
5. **Parallel tool calls + approval**: decide explicitly. Either execute approval-gated calls strictly one at a time, or park the whole assistant message until every gated call is resolved. Swiftide documents what goes wrong otherwise (approved call silently never runs) **[primary: swiftide HITL page]**.
6. **Untrusted text** (dataset names, ticket text, tool output) stays in the existing `untrusted-text` extension; Goose also ships a pattern/ML prompt-injection scanner in its inspection pipeline **[secondary]** — keep it as a pre-dispatch inspector slot.

Sandboxing: EMS tools are typed capabilities, not shell/file access, so Codex-style OS sandboxing (Seatbelt/Landlock) is **not needed in v1** (repo research P1 "capability firewall": agent talks to simulators only through defined tools **[repo]**). Hardening for `ezc-agent` itself, if wanted: egress allow-list (LLM provider hosts + loopback), no filesystem access outside its data dir; Seatbelt profile on macOS is optional work [INFERENCE]. If a Python-analysis tool is ever added, run it in a separate sandboxed process (Codex/Zed pattern), never inside the core.

### 3.3 Deterministic numbers: the agent quotes, tools compute

Repo evidence: the 20-case offline eval first failed D5 on 9 of 121 numbers, all **computed by the model** (a percentage, and MAE converted to MWh), and passed 0 of 94 after tools gained those computations (project memory, 2026-10-29 **[repo-derived memory; unverified here]**). Keep the mechanisms and port them 1:1:

- `claim-check` (every number in a final answer must appear in a tool result or the user message; warn-then-block), `short-circuit` (claims of "scheduled/created" without a successful write tool), `loop-guard`, `budget`, `tool-result-eviction`, `acknowledgements` already exist as extensions in `ezc-harness/src/extensions/builtin/` **[repo]**.
- Move arithmetic into tools: percentage deltas, unit conversion, KPI comparison vs. the Nominatie baseline, all returned with `units`. The tool result envelope `{outcome: ok|infeasible|failed|not_better_than_baseline, data, units, hint}` maps to MCP `structuredContent` (+ `outputSchema`).
- Never put an 8,760-step series into model context: return aggregates and an artifact reference; the UI loads the series from REST (repo research: "never sent raw, only features/aggregates") **[repo]**.
- Stronger option [INFERENCE]: let the model reference numbers by slot (`{{run_42.mae}}`) and have the core substitute values from stored tool results before display — makes D5 structural instead of checked. Costs prompt/UX design; evaluate after parity.

### 3.4 Long-running Celery jobs as async tool calls, with progress and cancellation

Facts **[repo]**: Celery tasks `experiment.run`, `simulation.run`, `comparison.run`, `environment_run.execute`, `shap.compute_explanation`; `task_track_started=True`, **`result_expires=3600`** (`tasks/celery_app.py`) → do **not** use the Celery result backend as the job record; use the domain row (Experiment/AgentRun status). Cancellation semantics are already coded in `services/agent/run_cancellation.py`: a queued run is revoked at the broker and cancelled; a running run only gets `cancellation_requested_at` and is stopped at the next checkpoint; **already-RUNNING child experiments finish** and are counted for the UI. The current TS harness polls with `waitForRun` (5 s, abortable) and bounded `get_runs` waits.

Recommended pattern (works today, no MCP Tasks needed):

```
start_run(args, idempotency_key=toolCallId) -> {job_id, status:"queued", poll_after_ms, cancellable}
get_job(job_id)    -> {status, progress:{pct,message}, result_ref?, outcome?}     # reads Experiment row
cancel_job(job_id) -> {status:"cancel_requested"|"cancelled", note:"running child jobs will finish"}
```

- The **Rust core owns the wait loop** as a built-in "job tool runner": it calls `start_*`, polls `get_job` with backoff honouring `poll_after_ms`, emits `tool_execution_update` events (already in `AgentEvent`) with progress, and returns one final `tool_result` to the model. The model does not poll and cannot burn tokens waiting (the same motivation as the production data point in python-sdk #2806: 30% of calls exceeded 60 s and clients had stopped listening **[secondary]**).
- **Cancellation**: each tool call gets a tokio `CancellationToken` derived from the session's abort; on abort the runner stops polling, calls `cancel_job` when `cancellable`, writes an `aborted` entry and tells the model/user honestly that a running job may finish (language from `run_cancellation.py`). `emsd` already dismisses open approvals as `cancelled` before forwarding `abort` (PROTOCOL.md **[repo]**); the core must treat a cancelled approval as a denial.
- **Idempotency**: pass `toolCallId` as an idempotency key to every state-changing tool so a crash/replay does not enqueue a second run (same idea as `emsd`'s `clientNonce` ledger; marks calls without a recorded result as `interrupted`, as `open_bot.interruptedTools` does **[repo]**). The core must write `tool_execution_start` **before** requesting approval (OMP behaviour recorded in PROTOCOL.md) so a kill during approval is visible.
- **Upgrade path**: when the Python server supports the Tasks extension (FastMCP 4 or SDK v2 with SEP-2663), the same `JobTool` abstraction swaps its implementation to `tools/call` → `CreateTaskResult` → `tasks/get`/`tasks/update`/`tasks/cancel`; `rmcp` already has the client side (README **[primary]**). Persist `taskId` in the session log (spec: "store task IDs durably so polling can resume after a client crash").

---

## 4. Migration from Bun `ezc-server` + `ezc-wire` to a Rust core

### 4.1 What exists today **[repo]**

| Package | Source LOC (tests) | Role |
|---|---|---|
| `ezc-wire` | 1.4k (0.6k) | Frame types + runtime codec; `WIRE_PROTO = 2`; fixtures `host-replay.ndjson`, `client-frames.ndjson`, `host-frames.ndjson` |
| `ezc-ai` | 2.4k (1.4k) | Anthropic + `openai-chat` stream adapters, `AuthStorage` (env → Keychain `ezcross-agent` → `auth.json`) |
| `ezc-core` | 1.8k (1.9k) | Agent loop (`agent-loop.ts` 1,030 lines), steer/followUp |
| `ezc-harness` | 4.0k (3.1k) | Session + JSONL log + backend audit sink, 8 extensions, 8 EMS tools, preflight, `ask_user` |
| `ezc-server` | 1.3k (1.3k) | `Bun.serve` WS host, ticket redeem, per-user session |
| `ezc-cli` | 2.5k (1.2k) | `chat`/`run`/`eval`; `ezc eval` = 20 cases, fixture backend, D4/D5 report |
| Frontend | `lib/agent/ezc-wire-source.ts`, hand-mirrored `ezc-wire-types.ts` | Next drawer client |
| Desktop | `emsd` 3.6k, `emswin` 6.1k, `proto` 0.5k Rust | Daemon/window; currently bridges `ezc-wire` WebSocket frames into daemon dialogs (ADR 0008) |

Also present: a **second, Python-side agent** in `backend/app/services/agent/` (orchestrator, gateway, specialists, plan service, run cancellation, tool registry; ~1.8k LOC) — a lead-run state machine in Celery. ADR 0007 rejected "agent loop inside FastAPI", yet this module exists. **Decision needed from the owner** (§7): my default is to keep its *state tables, plan approval and cancellation semantics* (they are the backend record of agent runs) and retire its LLM gateway/orchestrator loop at cutover to avoid two loops.

### 4.2 Keep / replace

| Keep (semantics and artifacts) | Replace | Delete at cutover (clean, no shims) |
|---|---|---|
| `ezc-wire` v2 frame set, tags, `WIRE_PROTO`, idempotent-prompt/snapshot/approval-replay behaviour | TS implementation of codec → Rust `ezc-protocol` crate (serde + schemars; TS types **generated**, replacing hand-mirrored `ezc-wire-types.ts`; Codex does this **[secondary]**) | `harness/packages/ezc-core`, `ezc-ai`, `ezc-harness`, `ezc-server`, `ezc-wire` |
| Approval ladder `read/simulate/write_task/dispatch`, `ask_user` + preflight gates, extensions list, outcome envelope | Loop, model client, extensions, tools → Rust (`ezc-core`, `ezc-model`, `ezc-tools`) | Bun runtime from the desktop bundle (ADR 0008 lists "Bun for `ezc-server`") and from `docker-compose.yml` |
| JSONL session format incl. `<sessionId>:<index>` ids; backend append-only audit copy | JSONL writer/reader in Rust (byte-compatible; old sessions must resume) | `emsd`'s WebSocket+ticket bridge to a local `ezc-server` (replaced by a stdio child) |
| ADR 0007 ticket handshake for the web host | WS host in Rust | Python lead-run LLM gateway (if owner agrees) |
| `ezc eval` runner, 20-case set, D4/D5 gates, `fakeBackend` worlds | Keep as **dev-only Bun client** that drives the Rust binary over stdio (no need to port 2.5k LOC CLI); fixture backend becomes a small mock MCP/REST server | — |
| Frontend `ezc-wire-source.ts` and its replay tests | Only the type import changes | `rest-source.ts` if unused after cutover (verify) |

Shared Rust types are a real gain: `emsd`/`emswin`/`proto` can depend on `ezc-protocol` directly instead of forwarding "OMP frames unchanged" and re-parsing JSON.

### 4.3 Incremental path (strangler, one variable at a time)

1. **Freeze the contract before writing the loop.** The existing NDJSON fixtures, session JSONL samples and the 20 eval cases become the acceptance suite for the Rust host (characterization tests).
2. Ship `ezc-protocol` first; the frontend gets generated types; fixtures pass in both languages.
3. Build the Rust core with a `ToolProvider` trait and two implementations: `RestTools` (port of the 8 existing tools, same REST calls) so behaviour is comparable 1:1 with TS; then `McpTools` (rmcp). Do **not** change protocol, loop, and tool transport simultaneously.
4. Run the Rust host on a different port behind a flag (`EZC_HOST=rust`) in docker-compose and as an opt-in in `emsd`; compare eval reports TS vs Rust.
5. Move new capabilities (optimisation, simulation, reports) to MCP tools first; migrate the 8 forecast tools to MCP when job tools and contract tests are green.
6. Cut over `emsd` to the stdio child, delete the Bun stack, write ADR 0009 superseding the relevant parts of ADR 0007/0008.

---

## 5. Recommendation

### 5.1 Architecture

```mermaid
flowchart LR
  subgraph Clients
    WEB["Next.js drawer<br/>ezc-wire-source.ts"]
    WIN["emswin<br/>native chat + dialogs"]
    EVAL["ezc eval / CLI<br/>Bun, dev only"]
    ACPC["Optional ACP clients<br/>Zed, JetBrains"]
  end

  subgraph Daemon["emsd - supervisor, Rust"]
    SUP["supervises children<br/>launchd, drain, restore"]
  end

  subgraph Agent["ezc-agent - Rust, separate process"]
    HOST["ezc-host<br/>stdio NDJSON + WS + ticket redeem"]
    CORE["ezc-core<br/>Op/Event loop, steer, followUp, abort"]
    POL["policy + approvals<br/>tool-policy.toml, args-hash binding"]
    EXT["extensions<br/>claim-check, short-circuit, loop-guard, budget"]
    JOB["job tool runner<br/>poll, progress, cancel, idempotency"]
    MODEL["ezc-model<br/>ModelClient trait over genai"]
    STORE["ezc-session<br/>JSONL log + audit sink"]
    ACPAD["ACP adapter<br/>later, optional"]
  end

  subgraph Backend["Python backend"]
    MCP["FastAPI /mcp curated server<br/>Pydantic in/out schemas"]
    API["FastAPI REST + services"]
    CEL["Celery workers<br/>experiment, simulation, comparison"]
    PG[("PostgreSQL + Redis")]
  end

  LLM["LLM providers<br/>Anthropic, OpenAI, local Ollama"]

  WEB -- "WS + ticket, ezc-wire v2" --> HOST
  WIN -- "Unix socket, daemon protocol" --> SUP
  SUP -- "spawns, stdio NDJSON, ezc-wire v2" --> HOST
  EVAL -- "stdio" --> HOST
  ACPC -. "ACP JSON-RPC" .-> ACPAD
  HOST --> CORE
  ACPAD --> CORE
  CORE --> POL --> EXT --> JOB
  CORE --> MODEL --> LLM
  CORE --> STORE
  JOB -- "MCP Streamable HTTP, JWT per request" --> MCP
  JOB -. "REST during parity phase" .-> API
  MCP --> API
  API --> PG
  API -- "enqueue" --> CEL --> PG
  STORE -- "append-only audit copy" --> API
  SUP -- "supervises" --> API
  SUP --> CEL
```

Long-running tool call with approval and cancel:

```mermaid
sequenceDiagram
  participant UI as Drawer or emswin
  participant Core as ezc-agent
  participant MCP as FastAPI /mcp
  participant Cel as Celery + DB row
  UI->>Core: prompt
  Core->>Core: model proposes run_forecast(args)
  Core->>Core: log tool_execution_start, policy = simulate -> prompt
  Core-->>UI: approval-request(id, args, level)
  UI->>Core: approve(id)
  Core->>MCP: start_run(args, idempotency_key=toolCallId)
  MCP->>Cel: enqueue experiment.run
  MCP-->>Core: job_id, status queued, poll_after_ms
  loop until terminal
    Core->>MCP: get_job(job_id)
    MCP-->>Core: status, progress
    Core-->>UI: tool_execution_update(progress)
  end
  opt user presses Stop
    UI->>Core: abort
    Core->>MCP: cancel_job(job_id)
    MCP-->>Core: cancel_requested, running children will finish
    Core-->>UI: outcome aborted + honest note
  end
  MCP-->>Core: outcome ok + structuredContent + units
  Core->>Core: validate outputSchema, claim-check inputs
  Core-->>UI: assistant text quoting tool numbers only
```

### 5.2 Ranked options

| Rank | Option | Why | Main cost |
|---|---|---|---|
| **1** | Out-of-process `ezc-agent`; `ezc-wire` v2 UI protocol (Rust-defined, TS-generated); curated FastAPI MCP server + core-owned policy; job-handle tools → MCP Tasks later; JSONL sessions | Crash isolation for `emsd`; one core for web + desktop; removes Bun from bundle; tools reusable by other MCP hosts; every piece is testable against existing fixtures | Two small contracts to maintain (wire, tool-policy); MCP spec churn |
| 2 | Same, but tools via typed REST client only (progenitor 0.16.0 from FastAPI OpenAPI) | Fewer moving parts; compile-time types; no Python Tasks gap | Every new tool needs a Rust change; no reuse by other MCP clients; tool metadata hand-written twice |
| 3 | ACP as the primary UI protocol | Ecosystem clients, shared schema/SDKs | Rewrite frontend source + `emsd` bridge; EMS-specific frames need `_meta`/custom methods; web transport not settled |
| 4 | Rust core inside `emsd` as a library | No IPC | `emsd` is the supervisor; core crash = whole stack |
| 5 | PyO3 / napi-rs / WASM embedding | µs calls | Lowest isolation, ABI/packaging lock-in, browser or Node lifetime coupling |

Option 2 is a legitimate fallback if MCP's Python/Tasks story stalls; the `ToolProvider` trait in §4.3 keeps both open.

### 5.3 Proposed crates

`ezc-protocol` (serde + schemars + TS generation; fixtures) · `ezc-model` (`ModelClient`, genai adapter, scripted test model, keychain-backed auth) · `ezc-core` (loop, Op/Event, tool router, extension hooks) · `ezc-tools` (rmcp client manager, REST tools, job runner, `ask_user`) · `ezc-session` (JSONL + audit sink; optional SQLite index later) · `ezc-host` (stdio + WS hosts, ticket redeem, per-user registry) · `ezc-agent` (binary). Add `ezc-acp` only when wanted.

### 5.4 Phased plan (single Rust developer; estimates are mine **[INFERENCE]** from LOC above ≈ 11k TS source lines to port plus ≈ 8k test lines to translate; Python MCP work can run in parallel by someone else)

| Phase | Weeks | Deliverable | Exit gate |
|---|---|---|---|
| P0 Contract freeze | 1–1.5 | Fixtures/eval cases cataloged as acceptance suite; `tool-policy.toml` v0; Python `/mcp` skeleton with 3 read tools, JWT auth, golden `tools/list` | Skeleton callable from `rmcp` example client |
| P1 `ezc-protocol` | 1–1.5 | Rust frame types + tolerant codec; generated TS replaces `ezc-wire-types.ts` | `host-frames.ndjson` / `client-frames.ndjson` round-trip in Rust; frontend replay tests green |
| P2 Core loop + model | 2.5–3 | `ezc-core` (steer, followUp, abort, retry/backoff, context budget), `ModelClient` (genai) + scripted model, JSONL session read/write | Ported `agent-loop`/`agent` tests (≈1.2k lines of cases) pass; TS-written session JSONL resumes |
| P3 Tools + extensions | 2.5–3 | `RestTools` (8 tools), preflight, `ask_user`, approval ladder with args-hash binding, claim-check, short-circuit, loop-guard, budget, eviction, untrusted-text, acknowledgements | Extension and `ems-layer` test cases ported (≈3k lines) green |
| P4 Host | 1.5 | stdio + WS hosts, ticket redeem, per-user session, audit sink to backend | `ezc-server` host/replay tests (≈1.2k lines) green against Rust |
| P5 Eval parity | 1–1.5 | `ezc eval` (Bun) drives `ezc-agent` over stdio against a mock backend | **20/20 pass and D5 = 0 violations with Claude** (same gate as TS) |
| P6 MCP + jobs | 2 | `McpTools`, job runner (poll/progress/cancel/idempotency), MRTR→approval mapping, output-schema validation; Python tools for optimisation/simulation/reports; golden-schema CI | Same eval passes with forecast tools via MCP; cancel test: queued run revoked, running run flagged |
| P7 Desktop integration | 1 | `emsd` spawns `ezc-agent` over stdio, passes/refreshes JWT (additive `credentials` frame), restore/interrupted-tools recovery, drops Bun | `emsd` restart mid-run shows interrupted tool, no duplicate run |
| P8 Cutover | 1 | Delete TS stack and WS bridge; ADR 0009; docs/changelog; decide Python orchestrator | CI green; docker-compose and desktop bundle without Bun |
| **Total** | **≈ 13–16** (12 if parts parallelised) | | |

Optional later: ACP adapter (~1 wk), SQLite session index for the sidebar (~0.5–1 wk), Seatbelt profile for `ezc-agent` (~1 wk), MCP Tasks swap (~1 wk once Python supports it), number-slot rendering (~1–2 wk).

### 5.5 Risks and mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| MCP spec/SDK churn (2026-07-28 was breaking; `rmcp` "beta" in July, "stable" in README now) | Rework in client/server | Pin versions; isolate behind `ToolProvider`; keep `RestTools` as fallback; read changelog at each bump |
| Python MCP Tasks gap (python-sdk #2806 open; FastMCP 4 beta) | Long jobs blocked | Job-handle tools do not need Tasks; DB row is the job record |
| Tool metadata trust (annotations untrusted per spec) | Server could mislabel a write as read | Core-owned `tool-policy.toml`; fail session start on unknown tool or schema-hash change |
| Behaviour drift in the port (extensions, preflight, claim-check subtleties) | Regressions in D5 | Port tests first; gate each phase on the same fixtures and `ezc eval`; keep TS stack runnable until P8 |
| Parallel tool calls + approvals (swiftide gotcha) | Approved call never executes or runs twice | Explicit design in P2: gated calls serialised or message parked; test both |
| Stale/expired JWT in long sessions | Tool calls 401 mid-run | `TokenProvider` trait read per request (current TS fix); `credentials` frame from `emsd`; web path re-redeem on reconnect |
| Crash between approval and execution | Duplicate or lost run | Idempotency key = `toolCallId`; `tool_execution_start` logged pre-approval; interrupted-tools recovery |
| Session-format incompatibility | Lost audit trail | Versioned header line; compat tests with TS-written files; backend audit copy continues |
| Provider-crate limits (genai "ergonomics over depth") | Missing provider features | Own `ModelClient` trait; port `ezc-ai` adapters (≈1k LOC) as fallback |
| Two agents in repo (Python orchestrator + Bun harness) | Divergent approval/audit behaviour | Owner decision in §7; single run/audit tables as system of record |
| Rust effort on a pre-1.0 ecosystem | Schedule | Ship P5 early as a go/no-go checkpoint; fall back to TS host if parity fails |

---

## 6. Python/Celery-side requirements (so the Rust core can stay generic)

1. Mount a curated `/mcp` (Streamable HTTP, stateless) in FastAPI; auth = the same bearer JWT, checked per request; `tools/list` may vary with caller's scopes (allowed by spec) and must be deterministically ordered.
2. ≈15–25 agent tools, grouped by capability (datasets, forecast tasks, runs, optimisation, simulation, reports); add a routing step only if the set grows beyond ~20 (repo research H9, OptAgent numbers **[repo, secondary]**).
3. Every state-changing tool accepts `idempotency_key`; returns an `OutcomeEnvelope`; all numeric results carry `units`.
4. Job tools read the domain row, never the Celery result backend (TTL 3600 s).
5. `cancel_job` reuses `request_run_cancellation` semantics and says what could not be cancelled.
6. Two-phase `plan_*`/`execute_*` for runs above a cost threshold, tied to the existing plan-approval table.
7. CI: golden `tools/list` snapshot; contract tests that call each tool with fixture data and validate `outputSchema`.

---

## 7. Open questions for the owner (with my default)

1. Retire the Python lead-run orchestrator/LLM gateway at cutover, keeping run/plan/audit tables? *Default: yes.*
2. Should the EMS MCP server be reachable by external MCP clients (Claude Desktop, Codex)? *Default: loopback-only on desktop; authenticated remote exposure is a separate security review.*
3. Is the web product expected to keep the Bun `ezc-server` until the Rust host passes P5? *Default: yes.*
4. Do you want Zed/JetBrains to drive the EMS agent (ACP adapter)? *Default: not now.*

---

## Sources

- https://github.com/openai/codex/blob/main/codex-rs/core/src/tools/orchestrator.rs — Codex tool orchestrator: approval → sandbox attempt → retry needs fresh review (primary).
- https://raw.githubusercontent.com/openai/codex/main/codex-rs/app-server/README.md — Codex app-server JSON-RPC API, approvals, reconnect replay, stdio/WebSocket/in-process peers (primary).
- https://codex.danielvaughan.com/2026/03/28/codex-rs-rust-rewrite-architecture/ — third-party overview of codex-rs crates, Op/Event model, sandboxes (secondary).
- https://deepwiki.com/openai/codex/3.5.2-rollout-persistence-and-replay — Codex JSONL rollouts + SQLite state mirror (secondary).
- https://github.com/block/goose/blob/main/documentation/docs/goose-architecture/goose-architecture.md — Goose interface/agent/extension model, MCP, ACP server and ACP providers (primary).
- https://github.com/aaif-goose/goose/issues/6642 — goosed → ACP-over-HTTP project, closed Jul 2026 (primary).
- https://deepwiki.com/block/goose/4.1.3-tool-execution-pipeline — Goose tool inspection, permission manager, approval flow (secondary).
- https://deepwiki.com/block/goose/4.3-session-management — Goose SQLite sessions (secondary).
- https://deepwiki.com/block/goose/3.4-agent-communication-protocol-(acp) — Goose ACP server details (secondary).
- https://deepwiki.com/zed-industries/zed/8.4-native-agent-and-thread-management — Zed native agent, sandboxed terminal, subagent depth (secondary).
- https://agentclientprotocol.com/protocol/v1/tool-calls.md — ACP tool calls, `request_permission`, security guidance (primary).
- https://github.com/agentclientprotocol/agent-client-protocol/ — ACP repo, protocol v1, SDK list (primary).
- https://agentclientprotocol.com/libraries/rust — Rust `agent-client-protocol` crate, used by Zed (primary).
- https://github.com/modelcontextprotocol/rust-sdk — `rmcp` README: 2026-07-28 support, Tasks, caching, stateless HTTP (primary).
- https://blog.modelcontextprotocol.io/posts/2026-07-28/ — MCP 2026-07-28 release announcement; SDK status (primary).
- https://modelcontextprotocol.io/specification/2026-07-28/changelog — spec changes: stateless, MRTR, Tasks extension, deprecations (primary).
- https://modelcontextprotocol.io/specification/2026-07-28/server/tools.md — tools spec: annotations untrusted, outputSchema, structuredContent, human in the loop (primary).
- https://modelcontextprotocol.io/extensions/tasks/overview.md — MCP Tasks extension lifecycle and client/server obligations (primary).
- https://github.com/modelcontextprotocol/python-sdk/issues/2806 — Python SDK has no SEP-2663 Tasks yet; production latency data point (primary/secondary).
- https://gofastmcp.com/docs/v3/servers/tasks — FastMCP 3 background tasks (SEP-1686, Docket, Redis) (primary).
- https://gofastmcp.com/docs/v3/integrations/openapi — FastMCP OpenAPI generation; recommends curated over auto-converted (primary).
- https://github.com/0xPlaygrounds/rig — rig 0.46.0 crates, pre-1.0 warning, WASM, memory, cassette, MCP/ACP plugins (primary).
- https://swiftide.rs/agents/human-in-the-loop/ — swiftide `ApprovalRequired`, `StopReason::FeedbackRequired`, gotchas (primary).
- https://github.com/jeremychone/rust-genai — genai 0.7 providers, schema sanitising, OTel (primary).
- https://crates.io/crates/rmcp, /genai, /rig-core, /agent-client-protocol, /async-openai, /progenitor, /pyo3, /napi, /tauri (queried via crates.io API 2026-11-11) — versions and download counts (primary).
- https://napi.rs/blog/announce-v3 — napi-rs v3: WASM target, safer ThreadsafeFunction (primary).
- https://v2.tauri.app/concept/inter-process-communication/ — Tauri events/commands IPC (primary).
- https://pyo3.rs/main/changelog — PyO3 0.30.0 (2026-10-13) release notes (primary).
- Repo: `harness/README.md`, `harness/packages/ezc-wire/src/types.ts`, `harness/packages/ezc-harness/src/{ems,extensions}`, `docs/adr/0007-ezc-server-agent-host.md`, `docs/adr/0008-desktop-app-native-daemon-hybrid-window.md`, `desktop/PROTOCOL.md`, `backend/app/services/agent/{tool_registry,run_cancellation,orchestrator}.py`, `backend/app/tasks/celery_app.py`, `backend/pyproject.toml`, `docs/research/ems-agent-harness-research.md`, `docs/research/harness-architecture.md`.
