# ezc-core conformance map

Source: omp `can1357/oh-my-pi@2e5311b` `packages/agent/test/` —
`agent-loop.test.ts`, `agent.test.ts`, `prompt-tools-loop.test.ts`,
`queued-message-preparation.test.ts`, `continue-empty-transcript.test.ts`,
`agent-loop-trailing-finalize.test.ts`.

**Previous map was Pi-based** (`badlogic/pi-mono@ce950d7`, 49 keep / 15 drop) and is superseded.
Where omp and Pi differ, this map follows omp. Tests are rewritten against `@ezcross/ezc-*` types; no omp code is copied.

Result: **39 keep, 196 drop** (of 235 omp cases).

Drop codes:
- **P** — parallel / speculative tool execution (v1 sequential only)
- **C** — compaction / context-token accounting
- **X** — omp-only subsystem we do not build in v1:
  IRC, aside messages, harmony/DSML leak repair, owned tool-call dialects,
  soft tool requirement, telemetry/OTEL, proxy stream path, append-only context,
  pause gate, yield tool, deadline timer, intent tracing (`i` field),
  fallback tool resolution / unadvertised tool routing, Cursor exec bridging,
  queued-message claim/preparation machinery, live-steering interrupt watches,
  and other host-integration surfaces outside C1–C6
- **S** — shim / legacy compatibility

## 39 kept omp cases vs 54 suite tests

The keep list is **39 omp scenarios** (same titles). The suite runs **54 tests** because:

| Source | Count | Notes |
|---|---:|---|
| Kept omp scenarios (rewritten) | 39 | `agent-loop`, `agent` (subset), `continue-empty-transcript`, `agent-loop-trailing-finalize` |
| Agent class C5 surface | ~8 | subscribe/waitForIdle, queues, busy/prompt/continue throws — omp names these differently or folds into other files; still required by contract C5. Default-state, initial-state echo, state-mutator and sessionId-forwarding tests were removed as wiring checks |
| `validation.test.ts` | 3 | `validateToolArguments` coercion (`"24"`→24, optional null omit, parse sentinel) — AI-layer unit tests for C2 |
| Extra invariant checks | ~4 | Overlap with C1–C6 expressed as small focused cases (roles, lifecycle) |

Total 54 = rewritten keeps + Agent/C5/validation coverage that the omp keep titles alone do not enumerate as separate `it()` rows in the six source files.

## Summary by file

| File | Keep | Drop |
|---|---:|---:|
| `agent-loop.test.ts` | 28 | 128 |
| `agent.test.ts` | 4 | 44 |
| `prompt-tools-loop.test.ts` | 0 | 5 |
| `queued-message-preparation.test.ts` | 0 | 19 |
| `continue-empty-transcript.test.ts` | 3 | 0 |
| `agent-loop-trailing-finalize.test.ts` | 4 | 0 |

Drop breakdown: **P**=12, **S**=2, **X**=182

## agent-loop.test.ts (28 keep, 128 drop)

| # | Case | Decision |
|---|---|---|
| 1 | should emit events with AgentMessage types | keep |
| 2 | ends gracefully without a provider call after the deadline | drop X |
| 3 | returns detailed telemetry when awaiting detailed() directly | drop X |
| 4 | re-samples when an assistant turn ends with a pause_turn stop | drop X |
| 5 | caps consecutive pause_turn continuations | drop X |
| 6 | tells the model its tool call failed when a turn ends with leaked DSML markup | drop X |
| 7 | keeps prose that follows a removed DSML call | drop X |
| 8 | ends a leaked call whose closers never arrived at the next blank line | drop X |
| 9 | stops nudging after repeated DSML leaks | drop X |
| 10 | does not treat DSML quoted in a code fence as a leaked tool call | drop X |
| 11 | leaves DSML in a non-DeepSeek model's prose untouched | drop X |
| 12 | retries when harmony leakage reaches the committed assistant message (openai-codex) | drop X |
| 13 | does not hard-abort a codex tool call whose argument legitimately carries the marker | drop X |
| 14 | keeps a schema-owned `i` argument for the tool under intent tracing | drop X |
| 15 | still derives intent for a tool that owns `i` as an argument | drop X |
| 16 | dispatches a tool call appended by transformAssistantMessage on a stop turn | drop X |
| 17 | emits an aborted assistant message when cancellation happens before provider events | keep |
| 18 | does not wait for provider iterator cleanup when aborting a stalled response | keep |
| 19 | surfaces a custom abort reason on the synthesized aborted message | keep |
| 20 | should apply transformContext before convertToLlm | keep |
| 21 | provides tool call batch context | keep |
| 22 | surfaces validation error for malformed JSON parse sentinels without leaking __rawJson | keep |
| 23 | reports malformed JSON to the model instead of running a lenient tool with empty args | keep |
| 24 | runs completed tool calls after a transient stream_read_error | keep |
| 25 | runs completed tool calls after an Anthropic stream envelope truncation error | drop X |
| 26 | runs completed tool calls after a transient stream JSON parse error | drop X |
| 27 | recovers only completed calls when a stream parse error interrupts the next call | drop X |
| 28 | does not recover a wrapped refusal after dropping an incomplete sibling | drop X |
| 29 | does not recover a mixed known and unknown completed tool turn | drop X |
| 30 | does not recover content-only transient stream parse errors | drop X |
| 31 | does not recover ordinary transient errors or terminal stops quoting parse diagnostics | drop X |
| 32 | labels the synthetic tool result for a provider-error turn as not-executed and preserves the upstream error | keep |
| 33 | recovers completed custom-wire tool calls after stream_read_error | drop X |
| 34 | routes unadvertised tool calls through resolveFallbackTool | drop X |
| 35 | records fallback-resolved alias calls under the resolved tool's name | drop X |
| 36 | hands resolveFallbackTool the request's advertised snapshot | drop X |
| 37 | suggests the intended tool when a miss shares its trailing segment | drop X |
| 38 | suggests a mounted device the advertised set does not contain | drop X |
| 39 | ranks the distinctive tail ahead of tools sharing only the generic one | drop X |
| 40 | injects and strips intent when intent tracing is enabled | drop X |
| 41 | normalizes trailing periods from intent at extraction site | drop X |
| 42 | rejects a tool call whose intent field carries the payload instead of a label | drop X |
| 43 | runs shared tools in parallel and records results in call order | drop P |
| 44 | runs each sibling under a reused tool-call id with its own arguments and pairs its own result | drop P |
| 45 | runs each sibling under a never-materialized tool-call id with its own arguments and pairs its own result | drop P |
| 46 | mints whitespace-only tool-call ids like never-materialized ones and keeps them on provider replay | drop X |
| 47 | pairs a Harmony-recovered call with its result under one minted id across message snapshots | drop X |
| 48 | mints never-materialized tool-call ids uniquely across assistant turns of one run | drop X |
| 49 | mints never-materialized tool-call ids uniquely across runs of one session | drop X |
| 50 | keeps reused-id `_dup` re-keys unique across assistant turns | drop X |
| 51 | keeps a toolCallId-keyed session-history map collision-free across turns | drop X |
| 52 | resolves function-form concurrency per call | drop X |
| 53 | drops incomplete tool calls when assistant aborts before toolcall_end | keep |
| 54 | drops incomplete tool calls on labeled user interrupts | drop X |
| 55 | should skip remaining interruptible waits when steering is queued | drop X |
| 56 | runs already-emitted non-interruptible tools when steering is queued and injects the steer after the batch (#10439) | drop X |
| 57 | should skip remaining interruptible waits with system advisory wording when advisor steering is queued | drop X |
| 58 | drains queued steering by aborting an interruptible tool mid-wait | drop X |
| 59 | aborts an interruptible wait on queued steering in wait mode without soft-signalling other tools | drop X |
| 60 | distinguishes an in-flight abort from a never-executed steering skip | drop X |
| 61 | keeps a completed error result instead of clobbering it into skipped when a steer aborts the signal (#4752) | drop X |
| 62 | drains queued IRC interrupts by aborting an interruptible tool mid-wait | drop X |
| 63 | cuts an interruptible wait short when a background completion is queued | drop X |
| 64 | leaves the cooperative steering signal down for a queued background completion | drop X |
| 65 | still raises the cooperative steering signal when a user steers after a background completion | drop X |
| 66 | keeps legacy steering queued until the injection boundary when no non-consuming peek exists | drop S |
| 67 | does not abort a non-interruptible foreground tool when only IRC is queued | drop X |
| 68 | runs a queued non-interruptible tool after an IRC interrupt aborts an earlier wait (#7493) | drop X |
| 69 | does not abort a tool when its interruptibility resolver rejects the call | drop X |
| 70 | leaves steering queued when the run is aborted while interrupted tools settle | drop X |
| 71 | injects nothing when steering is retracted between the interrupt and the boundary | drop X |
| 72 | injects aside messages at the step boundary without interrupting tools | drop X |
| 73 | commits initial aside messages when they enter the live context | drop X |
| 74 | discards a drained aside when the deadline expires before insertion | drop X |
| 75 | isolates discard hooks when a later aside thunk fails | drop X |
| 76 | fails the stream instead of hanging when an initial aside commit hook throws | drop X |
| 77 | surfaces the original error when a discard hook throws in the loop's finally | drop X |
| 78 | evaluates aside thunks at injection and skips ones that return null | drop X |
| 79 | refreshes tools and system prompt between same-turn model calls | keep |
| 80 | recovers from provider whitespace loop recovery without duplicating assistant messages | drop X |
| 81 | wakes on a steering event instead of polling for it | drop X |
| 82 | does not miss steering queued between the state check and subscription | drop X |
| 83 | completes cleanly when canceling a rejecting wait after queued steering | drop X |
| 84 | does not hang teardown when the steering wait ignores its signal | drop X |
| 85 | uses the IRC timer without polling the steering queue | drop X |
| 86 | does not hang teardown when the steering check ignores cancellation | drop X |
| 87 | stops watching after a steering subscription rejects | drop X |
| 88 | preserves completed results and later tools when a steering callback throws | drop X |
| 89 | gates the provider-bound context before opening the initial turn | keep |
| 90 | balances the synthetic error turn when the gate throws | keep |
| 91 | stops before the provider call and closes the open turn | keep |
| 92 | returns a hard tool choice when the gate stops before serving it | drop X |
| 93 | discards a deferred tool choice when its tool is no longer active | drop X |
| 94 | clears a deferred tool choice when the agent resets | drop X |
| 95 | clears a deferred tool choice with all queued session state | drop X |
| 96 | leaves tool-choice rejection to a concurrent abort | drop X |
| 97 | passes the run abort signal to agent pre-model hooks | drop X |
| 98 | opens an error turn before accepted inputs when a tool-choice rejection hook throws | drop X |
| 99 | does not return a hard tool choice already served before a later gate stop | drop X |
| 100 | gates a soft reminder once in the final provider context | drop X |
| 101 | retains a soft reminder escalation when a gate stops the forced call | drop X |
| 102 | clears retained soft-requirement state with all queued session state | drop X |
| 103 | closes an open Harmony retry turn when the gate stops the retry | drop X |
| 104 | closes an open Harmony retry turn when abort lands inside the retry gate | drop X |
| 105 | proceeds when the gate returns undefined | keep |
| 106 | copies a tool-declared useless flag onto the emitted tool result message | drop X |
| 107 | drops the useless flag when the tool also reports an error | drop X |
| 108 | should throw when context has no messages | keep |
| 109 | should continue from existing context without emitting user message events | keep |
| 110 | should allow custom message types as last message (caller responsibility) | drop S |
| 111 | blocks tool execution when beforeToolCall returns block | keep |
| 112 | passes beforeToolCall args mutations into tool.execute without revalidation | keep |
| 113 | applies beforeToolCall args replacement to execution, events, and the assistant message | keep |
| 114 | injects prepared and tool-reported context after parallel results in assistant call order | drop P |
| 115 | injects identical context from a batch once, at its first position | drop X |
| 116 | hands the host tool context to the tool untouched and routes its sink through ToolCallContext | drop X |
| 117 | drops beforeToolCall context when the call fails but keeps context the tool reported | drop X |
| 118 | delivers additionalContext when replaying an unpaired tool tail | drop X |
| 119 | does not inject beforeToolCall context from blocked calls | drop X |
| 120 | does not inject beforeToolCall context from steering-skipped calls | drop X |
| 121 | resolves functional concurrency from beforeToolCall-revised args | drop X |
| 122 | rejects a beforeToolCall args replacement that fails schema validation | keep |
| 123 | afterToolCall overrides content and isError on the emitted tool result | keep |
| 124 | fails closed when afterToolCall returns malformed computer provider metadata | drop X |
| 125 | runs afterToolCall for a completed result even when the run aborts before the hook | keep |
| 126 | stops after a post-tool hook marks the completed result terminal | keep |
| 127 | runs onTurnEnd for a terminal-yield turn without a spent abort signal | keep |
| 128 | preserves an external abort boundary when a completed tool ignores cancellation | drop X |
| 129 | surfaces afterToolCall errors as a tool error result | keep |
| 130 | runs onBeforeYield before polling follow-up messages | drop X |
| 131 | skips tool calls when the assistant turn was truncated by max_tokens (stop_reason: length) and tells the model to chunk | keep |
| 132 | fills whitespace-only error tool results so Anthropic does not 400 | drop X |
| 133 | aborts pending tool calls instead of running them when the deadline is crossed during the request | drop X |
| 134 | does not dequeue follow-up messages when the deadline is crossed during onBeforeYield | drop X |
| 135 | aborts the in-flight provider request when the deadline timer fires | drop X |
| 136 | deep-clones tool-call arguments into message_update snapshots, copying only own enumerable properties | drop X |
| 137 | isolates snapshots from providers that mutate streaming arguments in place | drop X |
| 138 | shares one immutable snapshot between message and assistantMessageEvent.partial on message_update | drop X |
| 139 | rebuilds snapshots incrementally across interleaved finalized and streaming blocks | drop X |
| 140 | skips execute for a toolCall block marked as already run by Cursor's exec channel | drop X |
| 141 | still runs a normal, unmarked toolCall block in the same turn | drop X |
| 142 | opens, updates, and finalizes a stream policy before final call admission | drop P |
| 143 | reconciles streamed calls when the provider iterator ends without a final event | drop X |
| 144 | invalidates failed descendants without discarding independent siblings | drop X |
| 145 | shares maxInFlight across dependency-aware child operations | drop P |
| 146 | normalizes non-positive maxInFlight values so admitted work cannot deadlock | drop P |
| 147 | keeps the session-scoped host open when a turn coordinator closes | drop X |
| 148 | does not invoke beforeToolCall for a truncated tool turn | drop X |
| 149 | discards blocked and preparation-failed calls before releasing host-deferred work | drop P |
| 150 | normalizes malformed speculative results before persisting them | drop P |
| 151 | discards host-deferred work when beforeToolCall mutates validated arguments in place | drop P |
| 152 | reconciles host-deferred candidates with the transformed execution arguments | drop P |
| 153 | falls back from a structured error returned by direct speculative execution | drop P |
| 154 | does not attach a coordinator whose final calls were discarded | drop X |
| 155 | discards stream sessions whose final arguments changed | drop X |
| 156 | does not attach a coordinator after its close begins | drop X |

## agent.test.ts (4 keep, 44 drop)

| # | Case | Decision |
|---|---|---|
| 1 | classifies agent-authored steering as a parent steering message | drop X |
| 2 | classifies user-attributed custom steering as a queued user message | drop X |
| 3 | continue() re-executes a trailing assistant's unpaired tool calls before the next model call | keep |
| 4 | classifies one-at-a-time steering from the next queued mixed source | drop X |
| 5 | removes duplicate queued-message hooks independently | drop X |
| 6 | continue() leaves queued messages owned when its signal is already aborted | drop X |
| 7 | keeps follow-up ownership when the deadline expires during a dequeue hook | drop X |
| 8 | keeps queued work when continue() reaches its deadline inside a dequeue hook | drop X |
| 9 | claims an abortable busy state while continue() awaits dequeue hooks | drop X |
| 10 | does not clear a successor prompt after continue() releases idle waiters | drop X |
| 11 | resolves a predecessor idle waiter when agent_end starts a successor | drop X |
| 12 | classifies an in-flight continuation cancellation as aborted | drop X |
| 13 | emits an aborted assistant boundary when context transformation rejects after tool cancellation | drop X |
| 14 | continue() should process queued follow-up messages after an assistant turn | keep |
| 15 | continue() should keep one-at-a-time steering semantics from assistant tail | drop X |
| 16 | delivers a steer that lands at the yield boundary instead of stranding it | drop X |
| 17 | keeps Anthropic refusal errors out of the next provider context | drop X |
| 18 | prompt() emits assistant error lifecycle for Anthropic output-blocked stream errors before assistant start | drop X |
| 19 | prompt() emits assistant error lifecycle for provider stream failures | keep |
| 20 | pairs tool calls from failed partial streams with synthetic tool results | drop X |
| 21 | drops incomplete tool calls when a partial stream fails before toolcall_end | drop X |
| 22 | preserves buffered Cursor results when a partial stream fails | drop X |
| 23 | persists the transformed payload when the stream fails mid-transform | drop X |
| 24 | buffers a Cursor result even with neither exec handlers nor a transformer | drop X |
| 25 | injects Cursor-carried passive context after the buffered results on success and provider error | drop X |
| 26 | sends passive tool context with the default LLM conversion | drop X |
| 27 | keeps the reserved result when the transformer rejects | drop X |
| 28 | keeps the latest Cursor result observable while a transform delays the assistant drain | drop X |
| 29 | exposes buffered Cursor results until the assistant drain empties them | drop X |
| 30 | prompt() finalizes an existing assistant stream for Anthropic output-blocked stream errors | drop X |
| 31 | prompt() refreshes tools and system prompt between same-turn model calls | keep |
| 32 | prompt() drops stale forced toolChoice after same-turn tool refresh | drop X |
| 33 | drops queued forced toolChoice when the queued tool is not active | drop X |
| 34 | re-reads thinking level for each model call within a run | drop X |
| 35 | re-reads disableReasoning for each model call within a run | drop X |
| 36 | forwards distinct provider session id and prompt cache key to the stream | drop X |
| 37 | forwards the live cwd from cwdResolver to the stream, overriding the static cwd | drop X |
| 38 | falls back to the static cwd when cwdResolver returns undefined | drop X |
| 39 | re-reads cwd from cwdResolver for each model call within a run (a /move mid-run is seen) | drop X |
| 40 | metadataForProvider resolves dynamic value at every call when a resolver is installed | drop X |
| 41 | clears any installed resolver when assigning the plain setter | drop X |
| 42 | metadataForProvider returns undefined from the resolver even when a static value is set | drop X |
| 43 | reverts to the plain-setter value when the resolver is cleared via setMetadataResolver(undefined) | drop X |
| 44 | appendMessage mutates the existing messages array in place | drop X |
| 45 | popMessage mutates in place and clears streamMessage when popping it | drop X |
| 46 | clearMessages and reset preserve array/Set identity | drop X |
| 47 | replaceMessages still snapshots the input (callers may keep mutating their array) | drop X |
| 48 | constructor snapshots caller-owned mutable initial state collections | drop X |

## prompt-tools-loop.test.ts (0 keep, 5 drop)

| # | Case | Decision |
|---|---|---|
| 1 | executes <tool_call> text, strips native tools from the wire, and re-encodes history as text | drop X |
| 2 | prunes native tool descriptions from the wire when pruneToolDescriptions is set | drop X |
| 3 | keeps in-band tool descriptions for owned dialects even when pruneToolDescriptions is set | drop X |
| 4 | executes Hermes/Qwen JSON tool calls when that dialect is selected | drop X |
| 5 | uses PI_DIALECT=minimax when config.dialect is unset | drop X |

## queued-message-preparation.test.ts (0 keep, 19 drop)

| # | Case | Decision |
|---|---|---|
| 1 | prepares a fresh opening steering batch after independent gates and appends context exactly once | drop X |
| 2 | prepares idle follow-up batches separately in one-at-a-time mode | drop X |
| 3 | prepares live steering and follow-up delivery, but not the ordinary prompt | drop X |
| 4 | restores an aborted idle claim ahead of new enqueues without committing stale context | drop X |
| 5 | restores a live claim on preparation failure and preserves it for the next run | drop X |
| 6 | clearing a claimed steering queue aborts preparation and never resurrects it | drop X |
| 7 | queue replacement promotes a claimed follow-up without allowing its stale commit | drop X |
| 8 | single-queue replacement cancels the live claim it filtered a message out of | drop X |
| 9 | LIFO editor restoration removes claimed originals and preserves the rest of the batch | drop X |
| 10 | reset cancels a live preparation without contaminating a successor prompt | drop X |
| 11 | preserves handlerless delivery, undefined preparations, and successful empty additions | drop X |
| 12 | does not prepare a steering peek until the running tool reaches its delivery boundary | drop X |
| 13 | does not prepare a batch cleared by a before-dequeue gate | drop X |
| 14 | aborting live follow-up preparation leaves the original for a later response | drop X |
| 15 | ${clear} cancels a pending follow-up with the correct cross-queue scope | drop X |
| 16 | a cancelled commit retains originals and unwinds instead of immediately preparing them again | drop X |
| 17 | a throwing synchronous commit restores the idle claim rather than losing user work | drop X |
| 18 | prepares fresh follow-ups and later idle steering without replaying prior batches | drop X |
| 19 | withdrawn batches stay out of the aborted run but a later run records them | drop X |

## continue-empty-transcript.test.ts (3 keep, 0 drop)

| # | Case | Decision |
|---|---|---|
| 1 | runs a queued steer as the opening turn and drains the queue | keep |
| 2 | runs a queued follow-up as the opening turn and drains the queue | keep |
| 3 | still throws when the transcript is empty and nothing is queued | keep |

## agent-loop-trailing-finalize.test.ts (4 keep, 0 drop)

| # | Case | Decision |
|---|---|---|
| 1 | emits message_start and message_end for a zero-event trailing turn | keep |
| 2 | keeps the zero-event trailing turn in the provider-replay context | keep |
| 3 | dispatches completed tool calls like the done/error-event path | keep |
| 4 | drops a tool call that never finished streaming instead of dispatching it | keep |

## Invariants covered by kept cases (C1–C6)

| Id | Invariant |
|---|---|
| C1 | Stream failures never throw out of the loop; end in assistant `error`/`aborted` + full lifecycle |
| C2 | Exactly one tool result per tool call, source order; validation/block/errors become error results |
| C3 | `stopReason: length` → no tool executes |
| C4 | Hook order: beforeToolCall → execute → afterToolCall → onTurnEnd → turn_end |
| C5 | One active run; steer/follow-up queues; prompt/continue while running throws |
| C6 | Transcript replays prompt + tool results |

## ezc-core suite layout

Kept omp scenarios are rewritten under `harness/packages/ezc-core/test/`:

- `agent-loop.test.ts` — loop, hooks, gate, recovery, length
- `agent.test.ts` — Agent class, queues, abort, busy, sessionId (includes C5 surface also covered by omp Agent cases under other names)
- `continue-empty-transcript.test.ts`
- `agent-loop-trailing-finalize.test.ts`
- `validation.test.ts` — `validateToolArguments` coercion

