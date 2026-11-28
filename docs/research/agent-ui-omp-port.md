# Agent drawer × omp collab-web: port plan

Status: plan, 2026-10-08, transport **option A** chosen (§g). Step "Approve UX fix" done. Corrections from the review (`agent-ui-omp-port-review.md`) applied below where they change the plan; remaining line-ref corrections listed there.
Sources: omp `/tmp/omp/packages/collab-web` and `/tmp/omp/packages/wire` (MIT © Mario Zechner / Stencil Labs; we adapt with attribution in file headers, no wholesale verbatim copy), our `frontend/components/agent/*`, `frontend/lib/api/agent.ts`, `frontend/hooks/use-agent-stream.ts`, `backend/app/services/agent/*`.
Companion: `docs/research/harness-architecture.md` §4 (design rule: match omp, differ only for EMS), §7 (tool envelope), §8 (`ezc-wire`, WS ticket, drawer).

---

## 0. Findings that change the plan

1. **Live events never reach the drawer.** `useAgentStream` exists (`frontend/hooks/use-agent-stream.ts:24`) but nothing calls it; the provider's `events` is only set by `reset`/`loadConversation` (`agent-provider.tsx:87,104`) and by stories (`agent.stories.tsx:95`). Tool cards (`agent-drawer.tsx` `toolCalls` from `events`) and specialist activity therefore only render in Storybook today.
2. **No streaming text, and no LLM in the chat turn.** `sendMessage` returns finished messages (`lib/api/agent.ts:48`). The Python chat reply is one of three hardcoded strings (`conversation_service.py:189-217`); the lead run uses `FakeAgentModelAdapter()  # TODO` (`backend/app/tasks/agent_task.py:55`); there is no agent SSE or ticket route in `endpoints/agent.py`, so `use-agent-stream.ts` targets a route that does not exist. Streaming therefore lands with the TS harness (`ezc-server`), not in Python (§g).
3. **No markdown.** Assistant prose renders as `whitespace-pre-wrap` plain text (`agent-transcript.tsx:91-93`). omp has a hardened Marked renderer that escapes raw HTML (`Markdown.tsx:60-67`) plus a streaming variant (`Markdown.tsx:196`).
4. **Run cancel is unwired.** `RunProgressCard` supports `onCancel` (`run-progress-card.tsx:11,25`) but the drawer passes only `run` (`agent-drawer.tsx`, `{run && <RunProgressCard run={run} />}`).
5. ~~Approve ignores card validity.~~ **Fixed 2026-10-08**: `plan-review-card.tsx` disables Approve and names the blocking fields (`aria-describedby`); stories `DrawerPlanPending`, `PlanApproveBlocked`; unit tests in `test/components/agent/plan-review-card.test.tsx`. Server rule stays authoritative (`plan_service.py:30-38`).

---

## (a) Module map: omp → ours

| omp module | Our component | Verdict | Reason |
|---|---|---|---|
| `lib/client.ts` `GuestClient` + `GuestSnapshot` (`client.ts:50-76`, `subscribe/getSnapshot` `:204-214`) | `agent-provider.tsx` (12 `useState`s, `:52-60`) | **Replace** | One external store with immutable snapshot + rAF-coalesced commits (`client.ts:10-13`, `:95-100`) beats 12 setters and a hand-kept `useMemo` dep list (`agent-provider.tsx:127-170`). Socket/crypto/link parts (`client.ts:27-29`, `:177-200`) **drop**: transport moves behind `AgentSource` (§b). |
| `components/transcript/Transcript.tsx` (`:273-432`): entry rows, tool-result pairing `:287-296`, tail-lock `:36-44`, 100-row window `:269`, stream ghost `:399-410`, tail tools `:357-366`, thinking shimmer `:426-428` | `agent-drawer.tsx` log `<div role="log">` + `agent-transcript.tsx` `AgentTurn` | **Replace structure, keep look** | We have none of: windowing, scroll lock (we force-scroll on every change, `agent-drawer.tsx` "Keep the newest turn in view" effect), call/result pairing. Keep our Codex visual grammar (`agent-transcript.tsx:14-26`): user bubble, unboxed assistant prose, `Thought for Xs` row. |
| `Transcript.tsx` `ThinkingBlock` (`:67-79`) | `AgentTurn` reasoning row (`agent-transcript.tsx:52-60`) | **Keep ours** | Ours shows only the sanitised `reasoning_summary`, never raw reasoning (`agent-transcript.tsx:17-19`). EMS rule; omp shows raw thinking. |
| `Transcript.tsx` `AssistantBody` stop chip (`:150-163`) | `AgentTurn` `message_type==='error'` → `role="alert"` (`agent-transcript.tsx:44-50`) | **Merge** | Adopt omp's `stopReason` (`wire/index.ts:51`) chip; render with our `Badge`. |
| `Transcript.tsx` dividers (compaction/model change, `:234-260`) | — | **New, later** | Only when `ezc-*` emits these entries. |
| `transcript/Markdown.tsx` (`Markdown :89`, `StreamingMarkdown :196`, frozen-prefix `:159`) | none | **New** (`agent-markdown.tsx`) | Needs `marked` (not in `frontend/package.json`). Keep the escape-all-raw-HTML rule (`Markdown.tsx:63-67`) and safe-link rule (`:69-75`). Render code fences via our `CodeBlock` (`components/ui/index.ts:190`) instead of omp `<pre>`. Math (`math.ts:56`) **drop**. |
| `transcript/ToolCard.tsx` (`:19-34`) | `tool-exec-card.tsx` `parseToolExecEvent` (`:66-80`) | **Replace** | Same role: wire→renderer adapter. Ours keys off one `tool_exec` event; omp pairs `toolCall` block + `toolResult` + live `activeTools`. |
| `tool-render/ToolView.tsx` chrome (`:53-103`): status dot, name, summary, chevron, intent, partial tail | `ToolExecCard` row + `ToolCallList` (`tool-exec-card.tsx:12-30`, `:84+`) | **Merge** | Take omp's state machine `run/err/ok/pending` (`ToolView.tsx:71`) and partial tail (`:72,99`); render with our `Button variant="bare"`, `AgentStatusGlyph`, `Collapse`, `AgentChevron`. omp's raw `<button>` (`:77`) violates our UI rule. xdev dispatch (`:44-50`) **drop**. |
| `tool-render/types.ts` `ToolRenderer {Summary, Body}` (`types.ts:62-67`), `ToolRenderProps` (`:48-59`) | — | **Adopt as-is (rewritten)** | Contract is host-agnostic and tolerant of partial JSON (`types.ts:9-12`): matches our zod-whitelist stance (`tool-exec-card.tsx:52-64`). |
| `tool-render/registry.ts` (`:34-75`, fallback `:77-79`) | — | **New** | EMS keys, see §c. |
| `tool-render/generic.tsx` (`:29`) | `ToolExecCard` JSON body (`safeStringify` `tool-exec-card.tsx:31-38`) | **Keep ours as generic** | Ours already truncates at 4 kB and summarises args (`:41-53`). |
| `tool-render/parts.tsx` `Badge/Kv/Output/DiffBlock/Note/Row` (`parts.tsx:13-240`) | `@/components/ui` `Badge`, `CodeBlock`, `Alert`; `file-diff-card.tsx` | **Map, don't port** | Each part maps to a DS component (§e). `DiffBlock` (`parts.tsx:240`) → our `FileDiffCard` (hunk parser `file-diff-card.tsx:36`). |
| `tool-render/tools/*` (29 coding tools: `bash`, `edit`, `grep`…) | — | **Drop** | Coding-agent tools; we have none. Keep `ask.tsx` and `todo.tsx` as reference only. |
| `shell/Composer.tsx` (`:120-264`): IME guard `:38-63`, autosize, Enter-to-send, Stop, queued count `:224-229`, ask mode `:162-219` | `agent-composer.tsx` (`AgentComposer :30`, suggestions `:18`) | **Merge into ours** | Add IME guard, Stop (`sendAbort`), queued chip. omp's ask-mode (`select`/`editor`, `wire/index.ts:310-326`) becomes our **Open questions** + input cards (§d). |
| `agents/AgentsPanel.tsx` (`:82`) + `AgentDrawer.tsx` (`:16-243`, transcript polling `:44-83`) | `specialist-activity.tsx` (`parseSpecialistEvents :34`) | **Keep ours now, adopt later** | omp's is subagent list + per-agent transcript drawer, keyed by `AgentSnapshot` (`wire/index.ts:238`). Our specialists are the same concept from `specialist_*` events. Port when `ezc-wire` emits `agents`/`bus` frames. |
| `styles/tokens.css` (`:1-72`) | `frontend/app/globals.css` | **Map** | §e. |
| — | `plan-review-card.tsx`, `structured-input-cards.tsx`, `run-progress-card.tsx`, conversation history (`agent-drawer.tsx` `showThreads`), empty-state suggestions | **Keep (EMS)** | omp has no plan approval, typed inputs, run status, or thread list. §d. |

---

## (b) Client state model + `AgentSource`

### Store (adapted from `client.ts:50-76`)

New `frontend/lib/agent/store.ts` (client-only). One class, `subscribe/getSnapshot` consumed by `useSyncExternalStore` (pattern: `client.ts:204-214`). Immutable snapshot, new reference per commit; high-rate frames coalesced to one commit per animation frame (`client.ts:95-100`, `scheduleFrame :88-93`).

```ts
// Shapes follow omp GuestSnapshot; EMS fields marked.
interface AgentSnapshot {
  phase: 'idle' | 'connecting' | 'live' | 'reconnecting' | 'ended'   // omp ConnectionPhase (+idle: no conversation yet)
  conversation: AgentConversation | null                          // EMS (omp: header)
  entries: readonly AgentEntry[]                                  // omp entries: user/assistant/toolResult/custom
  stream: AssistantMessage | null; streamDone: boolean            // omp stream ghost
  activeTools: ReadonlyMap<string, ActiveTool>                    // omp ActiveTool (client.ts:33-40)
  working: boolean                                                // omp agent_start..agent_end
  queuedCount: number                                             // omp SessionState.queuedMessageCount
  notices: readonly Notice[]                                      // omp, cap 50 (client.ts:42-47, :78)
  // EMS-only
  cards: readonly InputCard[]; plan: AgentPlan | null; run: AgentRun | null
  questions: readonly string[] | null
  specialists: ReadonlyMap<string, SpecialistEntry>
}
```

Reducer = `apply(frame: AgentFrame)` with omp event names verbatim (`client.ts:521-593`, `wire/index.ts:181-195`): `message_start|update|end`, `tool_execution_start|update|end`, `agent_start|end`, `notice`. EMS frames added as one `{t:'ems', …}` union: `cards`, `plan`, `run`, `questions`, `specialist`. Local UI state (`isOpen`, `draft`) stays in a small React context, out of the store.

### `AgentSource` (transport seam)

```ts
interface AgentSource {
  connect(conversationId: number | null, emit: (f: AgentFrame) => void): () => void
  prompt(text: string): Promise<void>           // omp GuestFrame 'prompt' (wire/index.ts:340)
  abort(): Promise<void>                        // omp 'abort' (:342)
  answer(question: string, text: string): Promise<void>  // omp 'ui-response' (:341)
  updateInput(field: string, value: unknown): Promise<void>  // EMS
  approvePlan(plan: Pick<AgentPlan,'id'|'version'|'content_hash'>): Promise<void>  // EMS; harness §8 approve/deny
  cancelRun(runId: number): Promise<void>       // EMS
}
```

| Impl | Files | Mapping |
|---|---|---|
| `restSource` (now) | `frontend/lib/agent/rest-source.ts`; calls only `lib/api/agent.ts` | Request/response only, no SSE. `prompt` → `sendMessage` (`agent.ts:48`); synthesise `agent_start` → `message_end` per returned message → `ems:cards/plan/questions` → `agent_end`. `approvePlan` → `agent.ts:77`. `updateInput` → today's text send. `cancelRun` → new Python endpoint (step P1). `abort` → not offered (Stop hidden). Delete `hooks/use-agent-stream.ts` and `getStreamTicket` (dead: no backend route). |
| `ezcWireSource` (flag `NEXT_PUBLIC_EZC_WIRE_SOURCE=1`) | `frontend/lib/agent/ezc-wire-source.ts`, `ezc-wire-types.ts` | WS via `openAgentSocket()` ticket (harness §8). `HostFrame`s map onto the existing `AgentFrame`s, so the reducer and store shape are unchanged; types are mirrored (the frontend cannot import `ezc-wire`) and fixture-guarded. The host stamps stable ids `<sessionId>:<index>` on every message (live and in snapshots); the mapper only invents one for a host that sends none. Tool envelopes ride in `toolResult.details` (no `custom_message` frame). Approvals surface as a Questions card (answer → `approve`/`deny`). Streaming (`message_update`) and `abort` come from here. Replay: `snapshot` frame on every hello and after `new_session`. **Differs from omp:** one `snapshot` frame (messages, partial `stream`, `activeTools`) instead of `welcome.entryCount` + `snapshot-chunk{entries,final}` (direct WS, no relay, no chunking); `new_session` is rejected with `session_busy` while a run is active or a prompt is queued, where omp's RPC `new_session` cancels the run; one active session per user (no `switch_session`), old log files stay for audit. Other departures: `docs/research/harness-architecture.md` §4. |
| `fixtureSource` | `frontend/components/agent/__fixtures__/source.ts` | Replays a frame script with delays, including streamed `message_update`s; drives every story. Replaces `Seed` setters (`agent.stories.tsx:84`). |

Delete after cutover: `AgentContextValue` setters (`agent-provider.tsx:8-45`), `useSendAgentMessage` (`:192-238`), `sendLock`, `hooks/use-agent-stream.ts`.

---

## (c) Tool-render registry for EMS

Contract = omp `ToolRenderer {Summary, Body}` (`types.ts:62-67`). Chrome = merged `ToolView` (§a). Files: `frontend/components/agent/tool-render/{types.ts,registry.ts,tool-view.tsx,generic.tsx,tools/*.tsx}`. Every renderer parses `args`/`result.details` with zod and renders "invalid arg" on mismatch (omp `InvalidArg` `parts.tsx:232`; our zod precedent `tool-exec-card.tsx:56`).

| Key (tool name) | Summary | Body reuses | Source of tool |
|---|---|---|---|
| `run_experiment` | `service · algos[n]` + run id | `RunProgressCard` (`run-progress-card.tsx:23`) | `backend/app/services/agent/tool_registry.py:28` |
| `forecast_pipeline` | `task #id · milestone · model` + outcome chip | outcome card per state: `BarList` model vs Nominatie MAE, `TickRuler` for the ΔMAE 95 % CI around 0, `CardStat`s; link to the run page (the envelope has aggregates only); verdict from `data.verdict` | harness §7.5, §8.3 |
| `dataset_inspect` | `dataset · rows · resolution` | `Table` + `Kv`→`<dl>` grid as in `plan-review-card.tsx` | harness §7.3 grounding |
| `plan_propose` | `v{n} · hash` | `PlanReviewCard` (`plan-review-card.tsx:36`) | `createPlan` (`lib/api/agent.ts:63`) |
| `collect_inputs` | `confirmed/total` | `StructuredInputCards` (`structured-input-cards.tsx:82`) | `input_service.py:48` |
| `plan_diff` / any `details.diff` | `+a −d` | `FileDiffCard` (`file-diff-card.tsx:9`) | today `plan.diff` (`agent-drawer.tsx` `plan?.diff`) |
| `get_explanation_artifact`, `get_evidence_block` | artifact title | `Markdown` + `CodeBlock` | `tool_registry.py:76` |
| `*` fallback | `key=value` digest | current `ToolExecCard` body | `tool-exec-card.tsx:41` |

Result envelope (harness §7.1: `outcome ok|infeasible|failed|not_better_than_baseline|blocked`) maps to the status dot: `ok`→done, `blocked|infeasible`→warning, `failed`→failed, `not_better_than_baseline`→warning + chip. `ToolRenderHost` (`types.ts:41-46`) gains `openRun(id)` / `openExperiment(id)` for drill-down links (omp `AgentLink` precedent `parts.tsx:274`).

Interactive cards (plan, inputs) **also** stay pinned at the bottom of the log while actionable (today's position, `agent-drawer.tsx` after messages): the transcript copy is history, the pinned copy is the control.

---

## (d) What we keep that omp lacks

1. **Plan approval gate.** `PlanReviewCard` with version + hash (`plan-review-card.tsx:66-68`), stale-safe approve (`lib/api/agent.ts:76`). omp's only gate is `ask` select (`wire/index.ts:310`).
   - **UX fix:** compute `blocking = cards.filter(c => c.status === 'invalid' || c.status === 'unavailable')`. If non-empty: render Approve `disabled`, and in the footer a `Text tone="warning"` reason "Fix 2 inputs: grid_limit_kw (invalid), weather (unavailable)". Server stays authoritative (`plan_service.py:30-38`). Story: `PlanApproveBlockedInvalid`.
2. **Structured input cards** with option/multi/inline editors (`structured-input-cards.tsx:164,191,235`) and status tones (`:76-79`). omp has free-text `editor` only (`Composer.tsx:84-118`).
3. **Open questions** wizard (`questions-card.tsx` `QuestionsCard`, modelled on Claude Code's AskUserQuestion and omp's ask flow `tool-render/tools/ask.tsx`, `Composer.tsx:162-219`). `AgentBlock` "Questions" with `n/N answered` and a DS `Tabs` strip: `Q1…Qn` (check glyph when answered, full question as tooltip) plus a final **Review** tab; arrow keys and WAI-ARIA tab roles come from `Tabs`. Question panel: question text and one `Input` (focused on navigation); Enter = Next, the last question goes to Review. Footer: **Back** (hidden on Q1), **Skip** (marks skipped, goes next), **Next**. Review lists every question with its answer or "Skipped"; a row jumps back to its tab. Review footer: **Back**, **Dismiss** (local), **Send answers** (disabled with no answer, loading while sending). Submit goes through provider `answer` → `AgentSource.answer(pairs)`; each source picks the message format (`lib/agent/questions.ts`). Default `formatAnswers` keeps `Q:`/`A:` pairs for model-backed sources (`ezcWireSource`); `restSource` sends `formatAnswersOnly` (answers, one per line) because the Python keyword extractor read `forecasting` from an echoed question when the answer was `optimisation` (live check 2026-10-09). Success collapses the card to a muted answered summary until the next `questions` frame; failure stays on Review with inline `Text tone="danger"`. The composer is never prefilled. Stories: `DrawerAnswerQuestion`, `QuestionsCardStates`. Map omp `ui-request` onto it when the harness sends one.
4. **Run progress** status line (`run-progress-card.tsx:23-59`); wire `onCancel` once an endpoint exists (finding 4).
5. **Conversation history + new chat** (`agent-drawer.tsx` `showThreads`, `listConversations` `lib/api/agent.ts:30`); omp joins one session by link.
6. **Reasoning hygiene**: summary only, never raw thinking (`agent-transcript.tsx:17-19`); specialist payload whitelist incl. hostile-shape tests (`frontend/test/components/agent/specialist-activity.test.tsx:23-31`).

---

## (e) Styling: omp tokens → our tokens

Rule: no new CSS file, no raw colors, no raw `<button>/<input>/<textarea>`; Tailwind classes on `@/components/ui` with our CSS vars (as in `agent-primitives.tsx:20-27`). omp's dark-black/cyan-pink palette is **not** imported; we keep our green accent.

| omp token (`tokens.css`) | Ours (`app/globals.css`) |
|---|---|
| `--bg`, `--panel` (`:9-10`) | `--surface-bg` (`:257`, dark `:449`) |
| `--bg-raised`, `--bg-overlay` (`:11,13`) | `--surface-subtle` (`:286`), `--surface-overlay` (`:290`) |
| `--bg-inset` (`:12`) | `--surface-subtle` (code/diff wells via `CodeBlock`) |
| `--hover`, `--selected` (`:15-16`) | `--surface-hover` (`:289`); selected = `--surface-hover` + `text-default` (as `agent-drawer.tsx` thread list) |
| `--fg`, `--fg-muted`, `--fg-faint` (`:19-21`) | `--text-default`, `--text-soft`, `--text-muted` (`:291-293`) |
| `--accent`, `--accent-muted` (`:26,28`) | `--accent-text` (`:269`), `--accent-solid` (`:316`) |
| `--ok/--warn/--err` (`:41-44`) | `--success-*` (`:321-324`), `--warning-*` (`:341-344`), `--danger-*` (`:389-392`) |
| `--border`, `--border-strong` (`:47-48`) | `--border-subtle`/`--border-default` (`:294-295`), `--border-strong` (`:320`) |
| `--ring`, `--ring-soft` (`:51-52`) | `--focus-ring`, `--focus-ring-soft` (`:309-310`) |
| `--font-ui`, `--font-mono` (`:55-56`) | `--font-sans` (`:93`), `--font-mono` (`:95`) |
| `--radius-sm/…/xl` 6/8/12/16 (`:59-62`) | `--radius-sm/md/lg/xl` 8/10/14/18 (`:102-105`) |
| `--ease-out` (`:65`) | `--ease-out-soft` (`:407`), `AGENT_MOTION` (`agent-primitives.tsx:7`) |
| `--shadow-overlay` (`:68`) | `shadow-float` (`:175`) |

Element mapping: omp `tv-card` → `AgentBlock` (`agent-primitives.tsx:52`); `tv-head` raw button → `Button variant="bare"`; `tv-status`/`tv-spin` → `AgentStatusGlyph` / `Spinner`; `tv-badge` → `Badge`; `tv-kv` → `<dl>` with `Text` as in `plan-review-card.tsx:96-109`; `tv-note` → `Alert`; `sh-composer-input` textarea → `Textarea` (`ui/index.ts:18`); `tr-shimmer` → `AgentThinking` (`agent-transcript.tsx:105`). Markdown HTML output is the one place we emit tags from a renderer: style it via a scoped `prose`-like class on a `Text as="div"` wrapper, not raw elements in JSX.

---

## (f) Build order (each step ends in a Storybook demo)

| # | Output | Demo / check | Days |
|---|---|---|---|
| ✅ | Plan Approve UX fix (§d.1) | `PlanApproveBlocked`, unit test | done |
| ✅ F1 | `lib/agent/{frames,store,source,use-agent-store}.ts` + `fixtureSource`; 19 store tests | `StoreReplay` (15 frames) | done |
| ✅ F2 | Drawer on `useAgentStore`; provider setters + `useSendAgentMessage` deleted; `lib/agent/rest-source.ts` (REST only, `{abort:false, stream:false}`); stories seeded through frames; expand toggle ~720 px | all `Drawer*` stories unchanged; `DrawerExpanded` | done |
| ✅ F3 | `agent-markdown.tsx` (`marked`, all raw HTML escaped, safe links, images as links, escaped `<pre><code>` so streaming output stays byte-identical); 18 tests incl. 13-case XSS corpus | `MarkdownHostile`, `MarkdownTable` | done |
| ✅ F4 | Transcript: entries, call/result pairing, tail lock, 100-row window, stream ghost, stop chip. Streaming polish: paced reveal (`lib/agent/smooth-text.ts`, each burst drains linearly in ~350 ms, hand-off so `message_end` does not snap), inline caret at the end of the last block or list item, unfinished Markdown healed mid-stream (`lib/agent/heal-markdown.ts`), reduced-motion shows text immediately | `DrawerStreaming` (bursty fixture), `DrawerLongSession`, `DrawerStopReason`, `DrawerToolPaired` | done |
| ✅ F5 | `components/agent/tool-render/` (`types`, `registry`, `tool-view`, `generic`, `outcome`, `parts`, `tools/{run-experiment,plan-propose,collect-inputs,plan-diff}`): merged `ToolView` chrome (glyph, summary, outcome chip, duration, partial tail, intent) drives paired calls, running tools and unpaired results; envelope outcome → tone; zod `[invalid …]` markers; `ToolExecCard` deleted; read-only `StructuredInputCards` | `ToolRunning`, `ToolError`, `ToolRunExperiment`, `ToolOutcomes`, `ToolUnknownFallback`, `ToolInvalidArgs`, `ToolEmsRenderers`; 14 unit tests | done |
| ✅ F6 | Composer (omp `Composer.tsx`): IME guard `lib/agent/composer.ts` (`isComposing`, keyCode 229, WebKit post-`compositionend` Enter), autosized `Textarea` (2→8 rows, then scroll), Stop only when `capabilities.abort` (else disabled send, "Waiting for the agent"), Enter while working queues follow-ups as removable `N queued` chips, provider drains FIFO after `agent_end`, store `queuedCount` synced | `ComposerStop`, `ComposerIme`, `ComposerQueued`; 6 helper + 4 composer tests | done |
| ✅ P1 | Python cancel run: `POST /agent/conversations/{id}/runs/{run_id}/cancel` → 202 `{run}` (`endpoints/agent.py`, logic in `services/agent/run_cancellation.py`, ownership via `get_conversation` + run belongs to the conversation, else 404; agent endpoints have no rate limiter, none added). Migration `5a2a3fe7dd81` (autogenerate, isolated worktree) adds `AgentRun.celery_task_id`, stored at enqueue; merged with optimization targeting via `883bbcb5e590`. Queued → `celery_app.control.revoke(task_id)` (never `terminate=True`) + CANCELLED + `finished_at`; running → `cancellation_requested_at`, lead task (`tasks/agent_task.py::execute_lead_run`) checks it before every tool call / child experiment enqueue and before completing, then CANCELLED and stops, cascading to unfinished specialist tasks; terminal → unchanged (idempotent); worker start/completion re-read the run `FOR UPDATE`. Child experiments (linked by the run's `experiment_created` events): still QUEUED → revoked + `ExperimentStatus.CANCELLED`; already RUNNING → flipped to CANCELLED and stop cooperatively at runner checkpoints (`experiment_runner.py`: task start pre-cancelled skip, stage boundaries, per-algorithm checkpoints, never overwrite CANCELLED with FAILED/COMPLETED, partial results preserved, `RUNNING->CANCELLED` transition allowed in `experiment_repository.py`), counted in `run.running_children` as "still finishing current step" and shown in drawer as "N experiments stop after the current step". `ExperimentStatus.CANCELLED` added to `_TERMINAL_STATUSES` in `endpoints/experiments.py`. Frontend: `cancelRun` in `lib/agent/rest-source.ts`, drawer `RunProgressCard onCancel`, "Cancelling…" while the run winds down; `cancelled` in `ExperimentStatus` TS type, status counts, results polling stop | `tests/integration/test_agent_run_cancel.py`, `tests/services/test_experiment_runner_cancellation.py`, `tests/repositories/test_experiment_status_transitions.py`; `rest-source`/`run-progress-card` unit tests | done |
| ✅ F7 | `restSource` (REST only) + `onCancel` wired to P1 ("Cancelling… stops after the current algorithm"). **Done 2026-10-09**: while the conversation's run is `queued`/`running` (incl. cancellation requested), `restSource` polls `getConversation` + `getConversationHistory` every 2 s, 10 s after 1 min; pauses on `document.hidden` (resumes on `visibilitychange`), stops on terminal run, conversation switch or disconnect; emits `ems:run`, `ems:conversation` and new assistant messages (dedupe by id). No polling when idle. Store `message_end` upserts by id. Deleted `hooks/use-agent-stream.ts` and `getStreamTicket` | `DrawerRunPolling` (mockApi sequence queued → running → completed); unit tests in `test/lib/agent/rest-source.test.ts` (fake timers) and `store.test.ts` | 1.5 |
| ✅ F8 | EMS renderers `forecast_pipeline` (outcome card, §8.3 of the harness architecture), `dataset_inspect` (columns Table), `get_explanation_artifact` / `get_evidence_block` (AgentMarkdown + evidence list) | `Features/Agent/Tool renderers/forecast_pipeline` stories (one per state), `ToolDatasetInspect`, `ToolExplanationArtifact`, `ToolEvidenceBlock`; 35 unit tests | done |
| ✅ F9 | Specialists → omp `AgentsPanel` shape (`components/agent/agents-panel.tsx`, store `SpecialistSnapshot` list, whitelisted payload fold, in-drawer detail view, hostile-shape tests ported) | `SpecialistPanel` | done |
| ✅ F10 | Playwright e2e on local stack (`e2e/agent.spec.ts`: login demo, open drawer, prompt question turn, answer optimisation via Questions card, verify user bubble & service input card, no duplicate assistant rows, reload + restore from history, no console key warnings; note on approve/cancel needing DB access) + Storybook interaction tests in CI (`.github/workflows/ci.yml`) | `E2E_BASE_URL=http://localhost:3005 pnpm exec playwright test e2e/agent.spec.ts` (passed 2/2) | done |
| ✅ F11 | `ezcWireSource` (`lib/agent/ezc-wire-source.ts`, `ezc-wire-types.ts`, wire protocol 2): streaming + abort live over `openAgentSocket()`; `HostFrame` → `AgentFrame` mapper (host ids `<sessionId>:<index>`, thinking stripped, run-level `outcome` as notice); steer/followUp/approve/deny; approvals render as the Questions card while the run stays busy (Stop visible, composer queues follow-ups), answer → `approve`/`deny`, `approval-end` settles the card in every tab; reconnect with a fresh ticket (1 s doubling to 15 s, 6 tries); **reload and reconnect replay the transcript**: on every hello the host sends `welcome` → `snapshot` → one `approval-request` per open approval, the snapshot replaces the store's entries wholesale (partial `stream`, running tools, working flag), a repeated approval is idempotent by id; **New conversation** sends `new_session` (no reconnect), the host starts a fresh log file and every attached tab gets the empty snapshot, `session_busy` while a run is active; selected by build-time `NEXT_PUBLIC_EZC_WIRE_SOURCE=1`, `restSource` stays the default. Drift guard: NDJSON fixtures encoded by `ezc-wire` (`test/host-fixtures.test.ts`: `host-frames`, `host-replay`, `client-frames`), replayed by `test/lib/agent/ezc-wire-source.test.ts` + `test/components/agent/ezc-wire-approval.test.tsx` + `ezc-wire-replay.test.tsx`; host side `ezc-server/test/replay.test.ts` (reload idle / mid-tool / mid-stream, approval across reconnect and with no socket attached, two tabs, `new_session` idle and busy, server restart). **Acceptance "tokens grow, reload resumes, Stop → `aborted`" met** | live smoke with a scripted host (no model key); Playwright e2e against a real model not run | done |

Total ≈ 20.5 days (F1–F10 + P1 = 19; F11 1.5 when unblocked). F3, F6 and P1 have no dependencies and can run alongside F1–F2. Streaming and abort cost nothing extra in Python: they land once, in `ezc-core`/`ezc-server` (harness §10 steps 1–3 and 7).

Cost comparison (review, `agent-ui-omp-port-review.md`): option B (stream + abort + LLM turn in Python: Celery + Redis Streams + fetch-SSE) ≈ 27.5 days, of which ≈ 13 backend days are replaced when `ezc-server` lands. Option A avoids that.

Per step: add MIT attribution header to every file adapted from collab-web (`// Adapted from oh-my-pi collab-web <path> (MIT, © Mario Zechner / Stencil Labs)`) and a `THIRD_PARTY_NOTICES` entry. Update `agent.stories.tsx` and `frontend/test/components/agent/*` in the same step.

---

## (g) Decisions (user, 2026-10-08)

1. **Abort / cancel run: yes.** Cancel run in Python now (runs stay on Celery, step P1). Abort the agent turn comes with `ezc-server` (F11), because the Python chat turn has no model call to abort.
2. **Streaming: yes, option A** (user, after review): streaming via `ezc-wire` (F11), not a Python rewrite. Stories exercise streaming through `fixtureSource` from F1 on.
3. **Markdown: `marked`**, escape all raw HTML, safe links only.
4. **Drawer width: yes**, expand toggle to ~720 px.
5. **Store: hand-written** omp-shape store with rAF coalescing (recommended option, user "có").

Quality bar (user): as professional as possible.
