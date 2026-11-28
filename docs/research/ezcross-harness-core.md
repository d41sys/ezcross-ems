# ezcross-harness core: reference study and comparison

Purpose: specify **ezcross-harness**, a from-scratch agent runtime for ezcross-ems, by studying the two reference harnesses it is compared against. Our names: `ezcross-core` (loop, transcript, tool execution), `ezcross-models` (provider layer), `ezcross-harness` (policy: approval, guards, budgets, energy tools). Reference names below are kept only as citations (MIT, © Mario Zechner).

Provenance:
- Pi = `badlogic/pi-mono` commit `ce950d7` (2026-10-08), `/tmp/pi`. The npm package used by the current prototype (`@earendil-works/pi-agent-core@1.1.0`) has the **same source**: `sourcesContent` in its `dist/*.js.map` equals `agent-loop.ts`, `agent.ts`, `types.ts` at this commit byte-for-byte.
- omp = `can1357/oh-my-pi` commit `2e5311b`, `/tmp/omp`.
- Line refs = definition start lines, from `grep -n` on the symbol.

## 1. Size: what "the core" is

| Part | File | Lines | Role |
|---|---|---|---|
| Loop | `packages/agent/src/agent-loop.ts` | 949 | the state machine: request → stream → tools → repeat |
| Stateful wrapper | `packages/agent/src/agent.ts` | 613 | holds transcript, queues, abort, listeners |
| Types/contracts | `packages/agent/src/types.ts` | 539 | hooks, events, tool interface |
| Proxy stream | `packages/agent/src/proxy.ts` | 393 | optional: stream through a server (skip) |
| Default stream | `packages/agent/src/stream-fn.ts` | 20 | global fallback `StreamFn` |
| **Total** | | **2,519** | |

The loop depends on `pi-ai` for: message types, `EventStream`, `normalizeContext`, tool-state replay, `validateToolArguments`. Those are ~1,200 lines (`types.ts` 893, `utils/event-stream.ts`, `utils/transcript.ts` 237, `utils/validation.ts` 350). Providers are the rest of pi-ai's 27,242 lines; one OpenAI-compatible provider is `api/openai-completions.ts` = 1,734 lines.

Pi ships conformance tests: `agent-loop.test.ts` (34 cases), `agent.test.ts` (30), `e2e.test.ts` (10).

## 2. Data model (pi-ai `types.ts`)

| Type | Lines | Shape |
|---|---|---|
| `Message` | 639 | `SystemMessage \| UserMessage \| AssistantMessage \| ToolResultMessage` |
| `SystemMessage` | 541-557 | `content`, `sections` (named, patchable), `toolsAdded`, `toolsRemoved` |
| `AssistantMessage` | 565-597 | content = text / thinking / toolCall blocks; `usage`, `stopReason`, `errorMessage` |
| `StopReason` | 469 | `pending · stop · length · toolUse · error · aborted · deferred` |
| `ToolResultMessage` | 620-637 | `toolCallId`, `content`, `details` (UI only), `isError` |
| `Usage` | 446-467 | tokens in/out/cache + cost |
| `AssistantMessageEvent` | 801-818 | `start` → `text_*`/`thinking_*`/`toolcall_*` → `done` or `error` |

Design point 1: **the system prompt and the tool list live inside the transcript** as system messages. Tool changes mid-session are appended as `toolsAdded`/`toolsRemoved` deltas; the current set is the replay of all deltas (`utils/transcript.ts:58 getCurrentTools`). Reason: the transcript alone replays exactly what the model saw.

Design point 2: `AgentMessage = Message | CustomAgentMessages[...]` (`agent/types.ts`, declaration merging). Apps can store UI-only messages; `convertToLlm` filters them before each request.

## 3. The loop (`agent-loop.ts`)

```mermaid
flowchart TD
  S([agent_start]) --> Q[drain steering queue]
  Q --> P[prepareNextTurn hook<br/>can swap context/model]
  P --> D[append pending msgs<br/>+ tool-delta system msg]
  D --> R[prepareRequest hook]
  R --> T[transformContext → convertToLlm → normalizeContext]
  T --> K[getApiKey per request]
  K --> ST[stream assistant message<br/>emit message_update per delta]
  ST -->|stopReason error/aborted| END([agent_end])
  ST --> TC{tool calls?}
  TC -->|stopReason length| FAIL[fail all calls:<br/>args may be truncated]
  TC -->|yes| EX[execute tools]
  FAIL --> FT
  EX --> FT[finishTurn hook → turn_end]
  TC -->|no| FT
  FT -->|end| END
  FT --> M{tool calls, or steering?}
  M -->|yes| P
  M -->|no| F{follow-up queue?}
  F -->|yes| P
  F -->|no| END
```

Line numbers = function start (verified with grep).

| Step | Line | What happens |
|---|---|---|
| Entry | `agentLoop` 38, `runAgentLoop` 102 | returns an `EventStream`; appends prompts, emits `agent_start`, `turn_start` |
| Continue | `agentLoopContinue` 71, `runAgentLoopContinue` 128 | resume without a new prompt; refuses if last message is `assistant` |
| Outer/inner loop | `runLoop` 163 | inner: while tool calls or steering pending; outer: follow-ups |
| Next-turn prep | inside `runLoop` | `prepareNextTurn` may replace context, model, thinking level (compaction seam) |
| Tool delta | `declareToolChanges` 333 | diffs executable tools vs declared tools, inserts a system message |
| Per-request hook | inside `runLoop` | `prepareRequest` |
| Stream | `streamAssistantResponse` 381 | partial message pushed into context at `start`, replaced on each delta, finalized at `done`/`error` |
| Hard exit | inside `runLoop` | `error` or `aborted` ends the run immediately |
| Truncated output | 268, `failToolCallsFromTruncatedMessage` 478 | `stopReason: "length"` → every tool call returns an error, none run |
| Turn finish | inside `runLoop` | `finishTurn` may force `end` or one extra `continue` |
| Follow-up | 302 | after the agent would stop, follow-up queue starts another turn |

## 4. Tool execution

```mermaid
sequenceDiagram
  participant L as Loop
  participant H as beforeToolCall
  participant X as tool.execute
  participant A as afterToolCall
  L->>L: find tool by name (missing → error result)
  L->>L: prepareArguments (shim) → validateToolArguments (schema + coercion)
  L->>H: args validated
  H-->>L: {block, reason, terminate}?
  alt blocked
    L-->>L: error tool result
  else allowed
    L->>X: execute(id, args, signal, onUpdate)
    X-->>L: result (throw → error result)
    L->>A: result
    A-->>L: field-wise override
  end
  L->>L: toolResult message
```

| Rule | Line |
|---|---|
| Mode `parallel` by default; `sequential` if config says so or **any** call in the batch targets a tool with `executionMode: "sequential"` | `executeToolCalls` 508, `agent.ts:253` |
| Parallel: prepare sequentially (hooks run in order), execute concurrently, emit results in **source order** | `executeToolCallsParallel` 586 (sequential: 530) |
| Unknown tool / validation error / hook throws → error result, never crash | `prepareToolCall` 708 |
| Abort checked after `beforeToolCall` and between sequential calls | 708, 530 |
| Thrown error inside `execute` → error result; `onUpdate` calls after settle are ignored | `executePreparedToolCall` 821 |
| `afterToolCall` override is shallow, field by field; dropping `content` drops `structuredContent` | `finalizeExecutedToolCall` 859 |
| Batch `terminate` only if **every** result sets it | `shouldTerminateToolBatch` 690 |
| `runToolCall` exported so tools calling tools go through the same hooks | 811 |
| `replay: "never" \| "safe"` declared on the tool, not enforced by the loop | `types.ts` AgentTool |

## 5. Stateful `Agent` (`agent.ts`)

| Feature | Line | Behaviour |
|---|---|---|
| State | `createMutableAgentState` 82 | system prompt is derived from transcript; `tools`/`messages` setters copy arrays |
| Queues | `PendingMessageQueue` 143, `steer` 299, `followUp` 304 | `steer()` = inject after current turn; `followUp()` = inject when it would stop; mode `one-at-a-time` default |
| One run at a time | `prompt` 373 | `prompt()` while running throws |
| Abort | `abort` 341 | one `AbortController` per run |
| Continue | `continue` 384 | from assistant last: drains steering, then follow-up; else error |
| Failure | `handleRunFailure` 532 | any thrown error becomes a synthetic assistant message with `stopReason error/aborted` + events |
| Events → state | `processEvents` 565 | reducer: streaming message, pending tool ids, `errorMessage`; listeners awaited in order |
| `waitForIdle` | 350 | resolves after `agent_end` listeners settle |

Events (`types.ts` end): `agent_start/end`, `turn_start/end`, `message_start/update/end`, `tool_execution_start/update/end`.

## 6. Contracts the rewrite must keep

1. A stream function **never throws**; failures arrive as a final message with `stopReason: error|aborted` (`types.ts` StreamFn doc).
2. Every tool call gets exactly one tool result, in source order, even when blocked, unknown, invalid, aborted or truncated.
3. Truncated (`length`) responses never execute tools.
4. Hooks (`convertToLlm`, `transformContext`, `getApiKey`, queue getters) must not throw.
5. Transcript replay alone reproduces the prompt and tool set.
6. One active run per agent; steering/follow-up are queued, not concurrent.

## 7. What Pi core does NOT do (the harness must)
Read from the code above: no approval UI, no loop detection, no budgets, no agent-level retry (the loop only forwards `maxRetryDelayMs` to the provider, `agent.ts:226`; whether providers retry was not checked), no compaction (only the `prepareNextTurn`/`transformContext` hooks), no persistence, no subagents, no result size cap.

## 8. Rewrite scope options

| Option | Rewrite | Approx. lines | Keep |
|---|---|---|---|
| A. Loop only | agent-loop + Agent + types + EventStream + transcript + validation | ~2,500 | pi-ai providers |
| B. Loop + one provider | A + OpenAI-compatible chat-completions streaming (covers OpenAI, OpenRouter, Ollama, vLLM) | ~2,500 + ~800 [INFERENCE: subset of the 1,734-line file without cache-control/reasoning variants] | nothing |
| C. Everything | B + Anthropic, Google, OAuth flows | ~10k+ | nothing |

Verification for any option: port Pi's 64 loop/agent test cases as the conformance suite before writing harness features.

## 9. Comparison: Pi vs omp vs ezcross-harness

Pi core = `packages/agent` (library with hooks). Pi harness = `packages/coding-agent/src` (102,254 lines), the real Pi product. omp = coding harness built on a fork of the Pi core. ezcross "now" = prototype in `harness/` (still on the Pi library); "target" = the rewrite. "Not found" = grep over the source found nothing, not proof of absence.

| Concern | Pi core | Pi harness (coding-agent) | omp harness | ezcross now | ezcross target |
|---|---|---|---|---|---|
| Domain | general library | coding agent: bash, read, edit, write, grep, find, ls (`core/tools/`) | coding agent (30 + 3 hidden tools, `builtin-names.ts`) | energy forecasting (12 REST tools) | same; optimisation later |
| Loop size | `agent-loop.ts` 949 lines | uses Pi core; session wrapper `core/agent-session.ts` 4,398 lines | `agent-loop.ts` 4,022 lines | library | ~1,000 lines, own code |
| Approval | none; `beforeToolCall` hook only | no built-in gate; extensions can block a call (`core/extensions/types.ts:1223` "Fired before a tool executes. Can block.", applied in `runner.ts:1252`) | `tools/approval.ts` (387 lines): missing decision → tier `exec` (comment line 191); per-tool user override; renamed tools keep only `deny`/`prompt` (219-230) | `Gate`: unknown tool → **allow** (fail-open) | unknown → approve; startup assert every tool has a tier |
| Loop detection | none | not found | `ToolCallLoopGuard` (`ai/src/utils/tool-call-loop-guard.ts:68`): hash of the whole turn's calls, canonical args, configurable threshold, exempt tools, result summary | per-call name+args 3× → steer, then abort | port omp's turn-hash + result summary |
| Context size | hooks only (`transformContext`, `prepareNextTurn`) | LLM-summary compaction `core/compaction/compaction.ts` (1,119 lines): compact when tokens > window − 16,384, keep last 20,000 tokens (`DEFAULT_COMPACTION_SETTINGS` 126); tool output capped 2,000 lines / 50 KB (`core/tools/truncate.ts:11-12`) | compaction (~4,700 lines) + advisor eviction (`advisor/tool-result-eviction.ts:59`) of stale `read/grep/glob`, cut chosen by saved − cache-rewrite tokens | truncate each result at 12k chars | per-result cap + eviction of re-derivable reads (`list_*`, `get_runs`); compaction after v1 |
| Tool concurrency | parallel default (`agent.ts:253`) | no override found | not checked | sequential | sequential; writes `replay: "never"` |
| Truncated output (`length`) | all tool calls failed (`agent-loop.ts:268`) | inherited | not checked | inherited | keep |
| Persistence | none | JSONL sessions, resume (`core/session-manager.ts`, 2,013 lines; file name line 1080) | `session/` (96 files) | JSONL trace only | JSONL transcript + resume |
| Subagents | none | experimental only (`experimental/durable/subagent.ts`) | `task` tool | none | none in v1 |
| Domain safety | none | none for energy | none for energy | preflight: resolution, covariates, horizon, in-sample, no silent fallback | + lat/lon, history length, harness-held acknowledgements |
| Data egress | n/a | n/a | n/a | aggregates only | same |
| Identity | n/a | local user | local user | user JWT over REST | same |

What is energy-specific (not in Pi or omp): the preflight rules, "no silent model fallback", run outcome reporting (model used, fallback reason), approval on actions that start compute or write tasks, aggregates-only results.

Correction to `harness-architecture.md`: the prototype's result cap is plain truncation, not omp's eviction (omp evicts whole stale results by token margin); "simplified port" overstated it.
